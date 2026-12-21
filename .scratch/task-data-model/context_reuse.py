"""Compare visibility before joining, after joining and after collecting a result."""

import json
import secrets
import tempfile
from pathlib import Path

from context_service import (
    PARENT,
    api,
    call,
    connect,
    database,
    dump,
    model_server,
    publish,
    until,
)

ANSWER = "MARK_LATE_ANSWER"
QUESTION = "MARK_QUESTION"
GOAL = "SAME_LOOKUP"
LABEL = "lookup-job"


class Reuse:
    a: str
    b: str
    c: str

    def __init__(self, echo):
        self.echo = echo
        self.results = {}

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if user == "ROOT":
            for who in ("A", "B"):
                if who not in seen:
                    return call(
                        who,
                        "start_agent_task",
                        agent_id=self.a if who == "A" else self.b,
                        task=who,
                        work_key="delegate-" + who,
                    )
                target = json.loads(seen[who])["task_id"]
                if "wait" + who not in seen:
                    return call("wait" + who, "wait_for_tasks", task_ids=[target])
                assert "succeeded" in seen["wait" + who]
            assert ANSWER not in dump(body)
            return {"content": "DONE"}
        if user == GOAL:
            if "city" not in seen:
                return call(
                    "city",
                    "ask_user_question",
                    questions=[
                        {
                            "header": "city",
                            "question": QUESTION,
                            "options": [{"label": "East"}, {"label": "West"}],
                        }
                    ],
                )
            assert ANSWER in seen["city"]
            return {"content": "PUBLIC_TOTAL" + (ANSWER if self.echo else "")}
        assert user in ("A", "B")
        if user == "B":
            if "list" not in seen:
                return call("list", "list_agent_tasks")
            row = next(
                t for t in json.loads(seen["list"])["tasks"] if t["work_key"] == LABEL
            )
            assert row["status"] == "succeeded"
            assert GOAL not in seen["list"] and QUESTION not in seen["list"]
            if "deny" not in seen:
                return call("deny", "get_task_result", task_id=row["task_id"])
            assert "TASK_UNAVAILABLE" in seen["deny"]
        if "collect" not in seen:
            assert ANSWER not in dump(body) and "PUBLIC_TOTAL" not in dump(body)
        if "submit" not in seen:
            return call(
                "submit", "start_agent_task", agent_id=self.c, task=GOAL, work_key=LABEL
            )
        row = json.loads(seen["submit"])
        assert row["reused"] == (user == "B")
        target = row["task_id"]
        if "wait" not in seen:
            return call("wait", "wait_for_tasks", task_ids=[target])
        if "collect" not in seen:
            return call("collect", "get_task_result", task_id=target)
        self.results[user] = json.loads(seen["collect"])["result"]
        assert QUESTION not in dump(body)
        return {"content": "ACK"}


if __name__ == "__main__":
    for echo in (False, True):
        sc = Reuse(echo)
        with (
            database() as pg,
            tempfile.TemporaryDirectory() as folder,
            model_server(sc) as model,
        ):
            dsn, db = connect(*pg)
            with db, api(Path(folder), model, secrets.token_urlsafe(24), dsn) as app:
                sc.a = publish(app, "a", {**PARENT, "name": "Analyst A"})
                sc.b = publish(app, "b", {**PARENT, "name": "Analyst B"})
                sc.c = publish(app, "c", {**PARENT, "name": "Lookup", "tools": []})
                cid, root = app.start("ROOT", "test", agent_id=sc.a)
                t = until(
                    lambda cid=cid: next(
                        (t for t in app.tasks(cid) if t["questions"]), None
                    ),
                    "question",
                )
                q = t["questions"][0]
                app(
                    f"tasks/{t['id']}/answers",
                    pause_id=q["pauseId"],
                    call_id=q["callId"],
                    answer={"answers": [{"id": "city", "custom": ANSWER}]},
                )
                assert app.wait(cid, root)["result"] == "DONE"
                assert len(app.tasks(cid)) == 4
                assert sc.results == dict.fromkeys(
                    ("A", "B"), "PUBLIC_TOTAL" + (ANSWER if echo else "")
                )
                print(
                    "PASS denied before joining. Answer delivered to both =",
                    echo,
                )
