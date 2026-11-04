"""Exercise PostgreSQL row locks and publication rollback in a disposable schema.

Run: uv run --directory apps/server python ../../scripts/acceptance/skill_review.py
No model calls. Existing accounts, catalog and histories are never modified.
"""

import asyncio
import json
import tempfile
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from orchmesh.accounts import UserCreate, create_account
from orchmesh.config import Settings
from orchmesh.main import create_app
from orchmesh.storage import Base, Database, Skill, SkillPublication, SkillSubmission

PASSWORD = "local-concurrency-acceptance-only-20261104"


async def main():
    original = Settings()
    parent = Database(original)
    if parent.engine.dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL is required for this acceptance")
    schema = "skill_review_acceptance_" + uuid.uuid4().hex[:12]
    async with parent.engine.begin() as c:
        await c.execute(text(f'CREATE SCHEMA "{schema}"'))
    report = {"kind": "postgresql-concurrency", "checks": []}
    try:
        with tempfile.TemporaryDirectory() as temporary:
            url = make_url(original.database_url)
            settings = original.model_copy(update={
                "database_dsn": SecretStr(url.set(query={**url.query, "options": "-csearch_path=" + schema}).render_as_string(hide_password=False)),
                "data_dir": Path(temporary),
            })
            app = create_app(settings)
            db = app.state.db
            async with db.engine.begin() as c:
                await c.run_sync(Base.metadata.create_all)
            for index in (1, 2):
                async with db.sessions() as s:
                    user = await create_account(s, UserCreate(email=f"review-{index}@example.com", password=PASSWORD))
                    user.is_superuser = index == 1
                    await s.commit()
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as reviewer, httpx.AsyncClient(transport=transport, base_url="http://test") as author:
                for index, client in enumerate((reviewer, author), 1):
                    login = await client.post("/api/login/access-token", data={"username": f"review-{index}@example.com", "password": PASSWORD})
                    client.headers["Authorization"] = "Bearer " + login.json()["access_token"]

                async def draft(client, name):
                    r = await client.post("/api/skill-authoring/drafts", json={"content": f"---\nname: {name}\ndescription: Isolated concurrency acceptance\n---\nPROOF", "request_id": str(uuid.uuid4())})
                    assert r.status_code == 200, r.text
                    return r.json()

                async def submit(client, value):
                    r = await client.post(f"/api/skill-authoring/drafts/{value['id']}/submit", json={"version": value["version"], "request_id": str(uuid.uuid4())})
                    assert r.status_code == 200, r.text
                    return r.json()

                value = await draft(author, "concurrency-proof")
                submitted = await asyncio.gather(*(submit(author, value) for _ in range(8)))
                assert len({s["id"] for s in submitted}) == 1
                report["checks"].append("8 concurrent submissions return one pending snapshot")
                route = f"/api/skill-authoring/submissions/{submitted[0]['id']}/review"
                approvals = await asyncio.gather(*(reviewer.post(route, json={"decision": "approve"}) for _ in range(8)))
                assert {r.status_code for r in approvals} == {200}
                assert len({r.json()["published_skill_id"] for r in approvals}) == 1
                async with db.sessions() as s:
                    assert await s.scalar(select(func.count()).select_from(Skill)) == 1
                    assert await s.scalar(select(func.count()).select_from(SkillPublication)) == 1
                report["checks"].append("8 concurrent approvals publish once and return one catalog identity")

                edits = await asyncio.gather(*(author.put(f"/api/skill-authoring/drafts/{value['id']}/file", json={"version": 1, "path": "references/proof.md", "content": f"revision {i}"}) for i in (1, 2)))
                assert sorted(r.status_code for r in edits) == [200, 409]
                report["checks"].append("concurrent stale edits cannot replace each other")

                same = await asyncio.gather(draft(author, "same-name-proof"), draft(reviewer, "same-name-proof"))
                submits = await asyncio.gather(*(submit(client, item) for client, item in zip((author, reviewer), same)))
                competing = await asyncio.gather(*(reviewer.post(f"/api/skill-authoring/submissions/{item['id']}/review", json={"decision": "approve"}) for item in submits))
                assert sorted(r.status_code for r in competing) == [200, 409]
                report["checks"].append("simultaneous same-name approvals cannot overwrite another author")

                retry_draft = await draft(author, "rollback-proof")
                retry = await submit(author, retry_draft)
                retry_route = f"/api/skill-authoring/submissions/{retry['id']}/review"
                with patch("orchmesh.platform.skill_authoring.publish_revision", new=AsyncMock(side_effect=RuntimeError("injected persistence failure"))):
                    failed = await reviewer.post(retry_route, json={"decision": "approve"})
                    assert failed.status_code == 500
                async with db.sessions() as s:
                    assert (await s.get(SkillSubmission, retry["id"])).status == "pending"
                    assert await s.scalar(select(Skill).where(Skill.name == "rollback-proof")) is None
                retried = await reviewer.post(retry_route, json={"decision": "approve"})
                assert retried.status_code == 200, retried.text
                report["checks"].append("failure after catalog flush rolls back publication and review; retry succeeds once")

                race_draft = await draft(author, "withdraw-race-proof")
                race = await submit(author, race_draft)
                results = await asyncio.gather(author.post(f"/api/skill-authoring/submissions/{race['id']}/withdraw"), reviewer.post(f"/api/skill-authoring/submissions/{race['id']}/review", json={"decision": "approve"}))
                assert sorted(r.status_code for r in results) == [200, 409]
                async with db.sessions() as s:
                    state = (await s.get(SkillSubmission, race["id"])).status
                    public = await s.scalar(select(Skill).where(Skill.name == "withdraw-race-proof"))
                    assert (state == "approved") == (public is not None)
                report["checks"].append("withdrawal versus approval is serialized into one valid terminal result")
            await db.engine.dispose()
    finally:
        async with parent.engine.begin() as c:
            await c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await parent.engine.dispose()
    destination = original.data_dir / "acceptance/skill-review-20261104/postgres-concurrency.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


asyncio.run(main())
