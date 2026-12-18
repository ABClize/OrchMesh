"""Observe recovery with no, stale and matching replies on separate temporary DSH sessions.

Use the existing deterministic integration fixture. Change only the observation after
its interrupted writer exits, in a temporary copy. Runtime code is unmodified.
"""

import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "apps/server/tests/fixtures/native_session_probe.mjs"
RUNTIME = ROOT / "apps/runtime"
OBSERVE = """
  const which = process.env.PROBE_ANSWER;
  const answer = which === 'none' ? null : {
    call_id: which === 'current' ? 'question-call' : 'older-call',
    answer: {answers: [{id: 'format', selected: ['Markdown']}]},
  };
  const model = new Model();
  // Test-only comparison against the active question in this synthetic session.
  const accepted = which === 'filtered' && answer.call_id !== 'question-call' ? null : answer;
  const trial = await run({...config, answer:accepted}, model);
  const types = trial.messages.filter(m => m.role === 'user').map(m=>m.source.kind);
  console.log(JSON.stringify({
    which, phase:trial.result.phase, reason:trial.result.reason,
    questions:trial.result.questions.map(q => q.callId),
    calls:model.requests.length, types,
  }));
"""


def main():
    import os

    source = FIXTURE.read_text()
    start = source.index(
        "  const before = new Model();",
        source.index("async function questionPolicyRecovery()"),
    )
    end = source.index("\n}\n", start)
    source = source[:start] + OBSERVE + source[end:]
    # Keep each run well inside the same deadline. No real provider.
    source = source.replace("questionTimeoutSeconds: 3,", "questionTimeoutSeconds: 60,")
    with tempfile.TemporaryDirectory(prefix="om-reply-") as tmp:
        probe = Path(tmp) / "probe.mjs"
        probe.write_text(source)
        for which in ("none", "stale", "filtered", "current"):
            run = subprocess.run(
                [
                    "node",
                    str(probe),
                    str(RUNTIME),
                    str(Path(tmp) / which),
                    "question-policy-recovery",
                ],
                cwd=RUNTIME,
                env={"PATH": os.environ["PATH"], "HOME": tmp, "PROBE_ANSWER": which},
                check=True,
                capture_output=True,
                text=True,
                timeout=25,
            )
            observation, result = map(json.loads, run.stdout.splitlines())
            assert result["passed"] and observation["which"] == which
            print(observation)
            if which == "current":
                assert (
                    observation["phase"] == "completed"
                    and "user-question-reply" in observation["types"]
                )
            else:
                assert observation["questions"] == ["question-call"]
                assert "user-question-reply" not in observation["types"]
            if which in ("none", "filtered"):
                assert observation["calls"] == 0
            if which == "stale":
                assert observation["calls"] == 1
                assert "orchmesh-continuation" in observation["types"]


if __name__ == "__main__":
    main()
