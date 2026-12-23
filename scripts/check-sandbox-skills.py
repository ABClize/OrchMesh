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
from orchmesh.platform.sandboxes import stage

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
assert run('node', '-p', '6 * 7') == '42'
pathlib.Path('/tmp/check.cc').write_text('int main() {return 0;}')
for directory in ('/workspace', '/tmp'):
    run('g++', '/tmp/check.cc', '-o', directory + '/check')
    run(directory + '/check')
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
        key = "orch-skill-" + uuid.uuid4().hex
        root = Path(temp).resolve() / "grants" / key

        settings = Settings(
            _env_file=None,
            data_dir=Path(temp),
            sandbox_dependency_hosts=[],
            sandbox_image_dir=args.image or image_path(Settings()),
        )
        stage(
            root, [("skill-creator", bundles()["skill-creator"]["files"])], [], None, 0
        )
        config = policy(settings)
        boxes = Boxes(settings)
        try:
            box = await boxes.acquire(key, None, root, config)
            result = await box.workspace.run(["python3", "-I", "-c", PROBE], timeout=60)
            if result.exit_code:
                raise RuntimeError(result.stderr)
            print(json.loads(result.stdout))
        except BaseException:
            await boxes.stop(key, None, {"policy": config})
            raise
        finally:
            await boxes.shutdown()
        reopened = Boxes(settings)
        next_key = key + "-next"
        try:
            resumed = await reopened.acquire(key, box.id, root, config, box.process)
            assert resumed.process == box.process
            check = await resumed.workspace.run(["cat", "/workspace/probe"], timeout=20)
            assert check.exit_code == 0 and check.stdout == "before shutdown"
            proof = await reopened.stop(key, resumed.id, {"process": resumed.process})
            assert proof and proof["removed"] and proof["exited"]
            next_root = root.parent / next_key
            for folder in ("skills", "inputs", "seed"):
                (next_root / folder).mkdir(parents=True)
            other = await reopened.acquire(next_key, None, next_root, config)
            check = await other.workspace.run(
                ["test", "!", "-e", "/workspace/probe"], timeout=20
            )
            assert check.exit_code == 0
            proof = await reopened.stop(next_key, None, {})
            assert proof and proof["removed"] and proof["exited"]
        finally:
            await reopened.shutdown()
        print("PASS resumed gVisor instance and isolated fresh workspace")


if __name__ == "__main__":
    asyncio.run(main())
