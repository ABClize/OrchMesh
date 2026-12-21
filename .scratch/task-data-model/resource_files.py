"""File delegation and branches with synthetic accounts, real BoxLite, script model."""

import asyncio
import json
import os
import secrets
import tempfile
from pathlib import Path

from context_service import (
    api,
    call,
    connect,
    database,
    dump,
    model_server,
    publish,
    register,
    sign_in,
    tool_names,
)


class Routes:
    relay: str
    worker: str
    shared: str
    spare: str

    def __init__(self):
        self.evidence = {}

    def __call__(self, user, seen, body):
        assert "NOT_SELECTED_BYTES" not in dump(body)
        if user == "TRIAL":
            return {"content": "READY"}
        if "FORK_CHECK" in user or "NEXT_CHECK" in user:
            self.evidence[user.split()[-1]] = dump(body)
            return {"content": "CHECKED"}
        if user == "READER":
            if "read_file" not in seen:
                self.evidence["reader"] = dump(body)
                return call(
                    "read_file", "read", path=f"/inputs/{self.shared}/share.txt"
                )
            if "list" not in seen:
                return call("list", "run_command", command="ls -R /inputs")
            self.evidence["content"] = seen["read_file"]
            self.evidence["directory"] = seen["list"]
            return {"content": "RECEIVED"}
        assert user in ("ROOT", "RELAY")
        if user == "RELAY" and "bad" not in seen:
            self.evidence["relay"] = dump(body)
            assert "read" not in tool_names(body)
            return call(
                "bad",
                "start_agent_task",
                agent_id=self.worker,
                task="READER",
                work_key="excluded",
                input_ids=[self.spare],
            )
        if user == "RELAY":
            self.evidence["disallowed"] = seen["bad"]
        if "submit" not in seen:
            return call(
                "submit",
                "start_agent_task",
                agent_id=self.relay if user == "ROOT" else self.worker,
                task="RELAY" if user == "ROOT" else "READER",
                input_ids=[self.shared],
                work_key=user + "-job",
            )
        target = json.loads(seen["submit"])["task_id"]
        if "wait" not in seen:
            return call("wait", "wait_for_tasks", task_ids=[target])
        if "collect" not in seen:
            return call("collect", "get_task_result", task_id=target)
        assert json.loads(seen["collect"])["result"] == "RECEIVED"
        return {"content": "RECEIVED"}


def upload(user, cid, name):
    payload = b"FILE_BYTES" if name == "share.txt" else b"NOT_SELECTED_BYTES"
    r = user.client.post(
        f"conversations/{cid}/inputs",
        files={"file": (name, payload, "text/plain")},
    )
    r.raise_for_status()
    return r.json()["id"]


if __name__ == "__main__":
    sc = Routes()
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(sc) as model,
    ):
        dsn, db = connect(*pg)
        env = {
            "ORCHMESH_SANDBOX_IMAGE_DIR": os.environ["ORCHMESH_SANDBOX_IMAGE_DIR"],
            "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
        }
        password = secrets.token_urlsafe(24)
        with (
            db,
            api(
                Path(folder), model, secrets.token_urlsafe(24), dsn, overrides=env
            ) as author,
        ):
            asyncio.run(register(dsn, password))
            sc.relay = publish(
                author,
                "collab",
                {
                    "name": "Relay",
                    "instructions": "Delegate the job",
                    "tools": ["collaboration"],
                },
            )
            sc.worker = publish(
                author,
                "read",
                {
                    "name": "Read",
                    "instructions": "Read selected file",
                    "tools": ["execution"],
                },
            )
            with sign_in(author, password) as user:
                cid = user("conversations", agent_id=sc.relay)["id"]
                sc.shared = upload(user, cid, "share.txt")
                sc.spare = upload(user, cid, "private.txt")
                query = {"path": f"@artifacts/{sc.shared}/share.txt"}
                assert (
                    user.client.get("workspace/file", params=query).content
                    == b"FILE_BYTES"
                )
                assert (
                    author.client.get("workspace/file", params=query).status_code == 404
                )
                assert (
                    author.client.get(f"conversations/{cid}/inputs").status_code == 404
                )
                print("PASS owner reads, publisher cannot download or list")
                _, root = user.start("ROOT", "root", cid)
                assert user.wait(cid, root, seconds=65)["result"] == "RECEIVED"
                assert len(user.tasks(cid)) == 3
                e = sc.evidence
                for field in ("relay", "reader", "directory"):
                    assert "share.txt" in e[field] and "private.txt" not in e[field]
                assert "FILE_BYTES" in e["content"]
                assert "AGENT_UNAVAILABLE" in e["disallowed"]
                print("PASS relay without read. VM got selected file only")
                upload(user, cid, "later.txt")
                branch = user(f"conversations/{cid}/fork", source_task_id=root)["id"]
                assert (
                    user.wait(*user.start("FORK_CHECK", "fork", branch))["result"]
                    == "CHECKED"
                )
                assert (
                    user.wait(*user.start("NEXT_CHECK", "later", cid))["result"]
                    == "CHECKED"
                )
                assert all(
                    "share.txt" in e[k] and "private.txt" in e[k]
                    for k in ("FORK_CHECK", "NEXT_CHECK")
                )
                assert (
                    "later.txt" in e["NEXT_CHECK"]
                    and "later.txt" not in e["FORK_CHECK"]
                )
                print("PASS branch retains original uploads only")
