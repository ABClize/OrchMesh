"""Exercise PostgreSQL row locks and publication rollback in a disposable schema.

Run: uv run --directory apps/server python ../../scripts/acceptance/skill_review.py
No model calls. Existing accounts, catalog and histories are never modified.
"""

import asyncio
import json
import secrets
import tempfile
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from postgres import connect, database
from sqlalchemy import func, select

from orchmesh.accounts import UserCreate, create_account
from orchmesh.config import Settings
from orchmesh.main import create_app
from orchmesh.storage import Base, Skill, SkillPublication, SkillSubmission

PASSWORD = secrets.token_urlsafe(20)


async def main(url, data):
    report = {"kind": "postgresql-concurrency", "checks": []}
    settings = Settings(
        _env_file=None,
        ORCHMESH_DATABASE_URL=url.replace("postgresql://", "postgresql+psycopg://"),
        data_dir=data,
    )
    app = create_app(settings)
    db = app.state.db
    async with db.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    for index in (1, 2):
        async with db.sessions() as s:
            user = await create_account(
                s, UserCreate(email=f"review-{index}@example.com", password=PASSWORD)
            )
            user.is_superuser = index == 1
            await s.commit()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as reviewer,
        httpx.AsyncClient(transport=transport, base_url="http://test") as author,
    ):
        for index, client in enumerate((reviewer, author), 1):
            login = await client.post(
                "/api/login/access-token",
                data={"username": f"review-{index}@example.com", "password": PASSWORD},
            )
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]

        async def draft(client, name):
            r = await client.post(
                "/api/skill-authoring/drafts",
                json={
                    "content": (
                        f"---\nname: {name}\n"
                        "description: Isolated concurrency acceptance\n---\nPROOF"
                    ),
                    "request_id": str(uuid.uuid4()),
                },
            )
            assert r.status_code == 200, r.text
            return r.json()

        async def submit(client, value):
            r = await client.post(
                f"/api/skill-authoring/drafts/{value['id']}/submit",
                json={"version": value["version"], "request_id": str(uuid.uuid4())},
            )
            assert r.status_code == 200, r.text
            return r.json()

        value = await draft(author, "concurrency-proof")
        submitted = await asyncio.gather(*(submit(author, value) for _ in range(8)))
        assert len({s["id"] for s in submitted}) == 1
        report["checks"].append("8 concurrent submissions return one pending snapshot")
        route = f"/api/skill-authoring/submissions/{submitted[0]['id']}/review"
        approvals = await asyncio.gather(
            *(reviewer.post(route, json={"decision": "approve"}) for _ in range(8))
        )
        assert {r.status_code for r in approvals} == {200}
        assert len({r.json()["published_skill_id"] for r in approvals}) == 1
        async with db.sessions() as s:
            assert await s.scalar(select(func.count()).select_from(Skill)) == 1
            assert (
                await s.scalar(select(func.count()).select_from(SkillPublication)) == 1
            )
        report["checks"].append(
            "8 concurrent approvals publish once and return one catalog identity"
        )

        edits = await asyncio.gather(
            *(
                author.put(
                    f"/api/skill-authoring/drafts/{value['id']}/file",
                    json={
                        "version": 1,
                        "path": "references/proof.md",
                        "content": f"revision {i}",
                    },
                )
                for i in (1, 2)
            )
        )
        assert sorted(r.status_code for r in edits) == [200, 409]
        report["checks"].append("concurrent stale edits cannot replace each other")

        same = await asyncio.gather(
            draft(author, "same-name-proof"), draft(reviewer, "same-name-proof")
        )
        submits = await asyncio.gather(
            *(submit(client, item) for client, item in zip((author, reviewer), same))
        )
        competing = await asyncio.gather(
            *(
                reviewer.post(
                    f"/api/skill-authoring/submissions/{item['id']}/review",
                    json={"decision": "approve"},
                )
                for item in submits
            )
        )
        assert sorted(r.status_code for r in competing) == [200, 409]
        report["checks"].append(
            "simultaneous same-name approvals cannot overwrite another author"
        )

        retry_draft = await draft(author, "rollback-proof")
        retry = await submit(author, retry_draft)
        retry_route = f"/api/skill-authoring/submissions/{retry['id']}/review"
        with patch(
            "orchmesh.platform.skill_authoring.publish_revision",
            new=AsyncMock(side_effect=RuntimeError("injected persistence failure")),
        ):
            failed = await reviewer.post(retry_route, json={"decision": "approve"})
            assert failed.status_code == 500
        async with db.sessions() as s:
            assert (await s.get(SkillSubmission, retry["id"])).status == "pending"
            assert (
                await s.scalar(select(Skill).where(Skill.name == "rollback-proof"))
                is None
            )
        retried = await reviewer.post(retry_route, json={"decision": "approve"})
        assert retried.status_code == 200, retried.text
        report["checks"].append(
            "publication and review roll back together, retry succeeds once"
        )

        race_draft = await draft(author, "withdraw-race-proof")
        race = await submit(author, race_draft)
        results = await asyncio.gather(
            author.post(f"/api/skill-authoring/submissions/{race['id']}/withdraw"),
            reviewer.post(
                f"/api/skill-authoring/submissions/{race['id']}/review",
                json={"decision": "approve"},
            ),
        )
        assert sorted(r.status_code for r in results) == [200, 409]
        async with db.sessions() as s:
            state = (await s.get(SkillSubmission, race["id"])).status
            public = await s.scalar(
                select(Skill).where(Skill.name == "withdraw-race-proof")
            )
            assert (state == "approved") == (public is not None)
        report["checks"].append(
            "withdrawal versus approval is serialized into one valid terminal result"
        )
    await db.engine.dispose()
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    with database() as pg, tempfile.TemporaryDirectory() as tmp:
        url, conn = connect(*pg)
        conn.close()
        asyncio.run(main(url, Path(tmp)))
