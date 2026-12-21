"""A later text-only answer must not lose a previously sealed BoxLite snapshot."""

import secrets
import sys
import tempfile
from pathlib import Path

from human_service import (
    answer,
    api,
    ask,
    call,
    connect,
    database,
    docker,
    items,
    model_server,
    submit,
)
from sandbox_recovery import guest


def one(row) -> dict:
    assert isinstance(row, dict)
    return row


def checked_guest(db, tid) -> dict:
    row = guest(db, tid)
    assert isinstance(row, dict)
    return row


def scenario(user, seen, body):
    if "NEW_TASK" in user:
        if "readback" not in seen:
            return call("readback", "read", path="route.txt")
        return {"content": "FOUND" if "saved-route" in seen["readback"] else "LOST"}
    if "save" not in seen:
        return call("save", "write", path="route.txt", content="saved-route")
    if "city" not in seen:
        return ask("city")
    return {"content": "TEXT_ONLY"}


def main():
    secret = secrets.token_urlsafe(24)
    settings = {
        "ORCHMESH_SANDBOX_IMAGE_DIR": str(Path(sys.argv[1]).resolve(strict=True)),
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
    }
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(scenario) as model,
    ):
        dsn, db = connect(*pg)
        data = Path(folder)
        with db, api(data, model, secret, dsn, overrides=settings) as app:
            cid, tid = app.start("SAVE", "save")
            q = items(app, cid, tid)["city"]
            first = checked_guest(db, tid)
            assert first["checkpoint_ref"]
            saved = db.execute(
                "SELECT payload FROM pending_action WHERE task_id=%s", (tid,)
            ).fetchone()
            saved = one(saved)
            assert "state" not in saved["payload"]
        docker("kill", pg[0])
        docker("start", pg[0])
        dsn, db = connect(*pg)
        with db, api(data, model, secret, dsn, overrides=settings) as app:
            assert submit(app, tid, q, answer("city")) == 200
            assert app.wait(cid, tid)["result"] == "TEXT_ONLY"
            assert checked_guest(db, tid)["instance_id"] == first["instance_id"]
            resolution = db.execute(
                "SELECT resolution FROM task WHERE id=%s", (tid,)
            ).fetchone()
            resolution = one(resolution)
            assert resolution["resolution"]["checkpoint"] == first["checkpoint_ref"]
            _, next_id = app.start("NEW_TASK", "read", cid)
            assert app.wait(cid, next_id)["result"] == "FOUND"
            assert checked_guest(db, next_id)["instance_id"] != first["instance_id"]
            assert vars(model)["actions"] == [
                "save",
                "city",
                "TEXT_ONLY",
                "readback",
                "FOUND",
            ]
            print("PASS no pause state, no post-answer VM, next Task read file")


if __name__ == "__main__":
    main()
