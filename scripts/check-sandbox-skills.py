"""Offline smoke test of built-in Skill scripts in the configured task image.

Run: uv run --directory apps/server python ../../scripts/check-sandbox-skills.py
"""

import argparse
import asyncio
import json
import tempfile
import uuid
from pathlib import Path

from orchmesh.config import Settings
from orchmesh.platform.boxes import Boxes, image_path, policy
from orchmesh.platform.builtin_skills import bundles
from orchmesh.platform.skills import unpack

PROBE = r"""
import json, pathlib, subprocess, sys, zipfile

root = pathlib.Path('/skills/skill-creator')
def run(*args):
    result = subprocess.run(args, cwd=root, text=True,
                            capture_output=True, timeout=30)
    if result.returncode:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(result.returncode)
    return result.stdout.strip()

run('python', '-c', 'import sys; assert sys.version_info.major == 3')
run('python3', '-m', 'scripts.quick_validate', str(root))
run('python3', '-m', 'scripts.package_skill', str(root), '/tmp/dist')
package = pathlib.Path('/tmp/dist/skill-creator.skill')
with zipfile.ZipFile(package) as archive:
    assert archive.testzip() is None
    assert archive.read('skill-creator/SKILL.md') == (root / 'SKILL.md').read_bytes()
    assert 'skill-creator/scripts/quick_validate.py' in archive.namelist()
try:
    (root / '.write-probe').write_text('must remain read-only')
except OSError:
    pass
else:
    raise AssertionError('Skill package unexpectedly writable')
run('python3', '-m', 'venv', '/tmp/skill-venv')
pip = run('/tmp/skill-venv/bin/python', '-m', 'pip', '--version')
pathlib.Path('/workspace/probe').write_text('before shutdown')
print(json.dumps({'validate': 'passed', 'package': 'passed',
                  'skill_read_only': True, 'venv_pip': pip,
                  'package_bytes': package.stat().st_size}))
"""


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orchmesh-skill-check-") as temp:
        root = Path(temp) / "grants"
        root.mkdir(mode=0o700)
        settings = Settings(
            _env_file=None,
            data_dir=Path(temp),
            sandbox_dependency_hosts=[],
            sandbox_image_dir=args.image or image_path(Settings()),
        )
        for name in ("skills", "inputs", "seed"):
            (root / name).mkdir()
        unpack(bundles()["skill-creator"]["files"], root / "skills" / "skill-creator")
        config = policy(settings)
        boxes = Boxes(settings)
        key = "orchmesh-skill-check-" + uuid.uuid4().hex
        try:
            box = await boxes.acquire(key, None, root, config)
            result = await box.workspace.run(["python3", "-I", "-c", PROBE], timeout=60)
            if result.exit_code:
                raise RuntimeError(result.stderr)
            print(json.loads(result.stdout))
        finally:
            await boxes.shutdown()
        other = Boxes(settings.model_copy(update={"data_dir": Path(temp) / "other"}))
        try:
            other.runtime()
        except RuntimeError as exc:
            assert "requires a new process" in str(exc)
        else:
            raise AssertionError("Changing home must not reuse the first VM directory")
        # A later worker in this process can recover the stopped disk and
        # still create another VM. An SDK runtime shutdown would break both.
        reopened = Boxes(settings)
        next_key = key + "-next"
        try:
            info = await reopened.runtime().get_info(key)
            assert info.state.status == "stopped" and info.state.pid is None
            resumed = await reopened.acquire(key, box.id, root, config)
            assert resumed.id == box.id
            check = await resumed.workspace.run(["cat", "/workspace/probe"], timeout=20)
            assert check.exit_code == 0 and check.stdout == "before shutdown"
            proof = await reopened.stop(key, resumed.id, {"process": resumed.process})
            assert proof and proof["removed"] and proof["exited"]
            next_box = await reopened.acquire(next_key, None, root, config)
            check = await next_box.workspace.run(
                ["test", "!", "-e", "/workspace/probe"], timeout=20
            )
            assert check.exit_code == 0
            proof = await reopened.stop(next_key, None, {})
            assert proof and proof["removed"] and proof["exited"]
        finally:
            await reopened.shutdown()
        print("PASS same BoxLite disk and a new VM after local shutdown")


if __name__ == "__main__":
    asyncio.run(main())
