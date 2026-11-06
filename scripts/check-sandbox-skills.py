"""Offline smoke test of built-in Skill scripts in the configured task image.

Run: uv run --directory apps/server python ../../scripts/check-sandbox-skills.py
"""

import argparse
import json
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from orchmesh.config import Settings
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
print(json.dumps({'validate': 'passed', 'package': 'passed',
                  'skill_read_only': True, 'venv_pip': pip,
                  'package_bytes': package.stat().st_size}))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default=Settings().dsh_image)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orchmesh-skill-check-") as temp:
        skill = Path(temp) / "skill-creator"
        unpack(bundles()["skill-creator"]["files"], skill)
        name = "orchmesh-skill-check-" + uuid.uuid4().hex
        try:
            result = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--name",
                    name,
                    "--pull=never",
                    "--network",
                    "none",
                    "--user",
                    "node",
                    "--memory",
                    "256m",
                    "--pids-limit",
                    "64",
                    "--mount",
                    f"type=bind,src={skill},dst=/skills/skill-creator,readonly",
                    "--entrypoint",
                    "python3",
                    args.image,
                    "-I",
                    "-c",
                    PROBE,
                ],
                text=True,
                capture_output=True,
                timeout=60,
            )
        finally:
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=10
            )
        if result.returncode:
            sys.stderr.write(result.stdout + result.stderr)
            raise SystemExit(result.returncode)
        print(json.dumps(json.loads(result.stdout), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
