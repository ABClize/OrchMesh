#!/usr/bin/env bash
# Register runsc alongside the existing default runtime. See docs/development/gvisor-install.md.
set -euo pipefail
umask 022
version=20261221.0
target=/usr/local/bin/orchmesh-gvisor

case "${1:-}" in
  linux)
    [[ $(uname -s) == Linux && $EUID == 0 ]] || { echo 'Run on Linux with sudo.' >&2; exit 1; }
    unset DOCKER_CONTEXT DOCKER_HOST
    engine=(docker --host unix:///var/run/docker.sock)
    ;;
  orbstack)
    [[ $(uname -s) == Darwin && $EUID != 0 && $(docker context show) == orbstack ]] ||
      { echo 'Run on macOS as the OrbStack user, with the orbstack context active.' >&2; exit 1; }
    engine=(docker --context orbstack)
    ;;
  *) echo 'Usage: scripts/install-gvisor.sh linux|orbstack' >&2; exit 2 ;;
esac
arch=$("${engine[@]}" info --format '{{.OSType}}/{{.Architecture}}')
default=$("${engine[@]}" info --format '{{.DefaultRuntime}}')
case "$arch" in
  linux/x86_64) sha=65c0f20ad32e048f78b9cd93f9802a2fb6d6ba22cc1e2cd9036efd5b091c2605775bcb8d666ec7157335969bd829e7e4b8509f51ab0cb53ef2265becf8f92f2c ;;
  linux/aarch64) sha=f8c2cb8dfd305162577ea301d88d0b3d8f393eb19ea9e6f849b4bf6a43fd9c101e2ea6e47f5cbb857c9f6550c905fe5c11d815cd14ce7ce88a59327e2e8ea9a6 ;;
  *) echo "Unsupported engine: $arch" >&2; exit 1 ;;
esac
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-time 180 \
  "https://storage.googleapis.com/gvisor/releases/release/$version/${arch#linux/}/gvisor.tar.bz2" \
  -o "$scratch/gvisor.tar.bz2"
(
  cd "$scratch"
  if command -v sha512sum >/dev/null; then
    echo "$sha  gvisor.tar.bz2" | sha512sum -c -
  else
    echo "$sha  gvisor.tar.bz2" | shasum -a 512 -c -
  fi
  mkdir runtime
  tar -xjf gvisor.tar.bz2 -C runtime
  chmod -R a+rX runtime
)

# Also used as OrbStack's editor. Refuse to replace another runsc installation.
cat > "$scratch/merge" <<'PY'
#!/usr/bin/env python3
import json, os, sys, tempfile
from pathlib import Path
path = Path(sys.argv[1])
if path.is_symlink():
    raise SystemExit("Refusing a symlinked daemon configuration")
before = path.read_bytes() if path.exists() else b"{}"
config = json.loads(before)
runtimes = config.setdefault("runtimes", {})
runtime = {"path": "/usr/local/bin/orchmesh-gvisor/runsc", "runtimeArgs": ["--platform=systrap"]}
if "runsc" in runtimes:
    if runtimes["runsc"] != runtime:
        raise SystemExit("Conflicting runsc configuration. Inspect the existing installation.")
    sys.exit()
runtimes["runsc"] = runtime
with tempfile.NamedTemporaryFile(dir=os.environ["BACKUPS"], prefix="before-runsc-", delete=False) as backup:
    backup.write(before)
    print("Previous Docker configuration:", backup.name)
path.write_text(json.dumps(config, indent=2) + "\n")
PY
chmod 700 "$scratch/merge"

if [[ $1 == linux ]]; then
  config=/etc/docker/daemon.json
  [[ ! -L $config && ! -L $target ]] || { echo 'Unexpected symlink' >&2; exit 1; }
  mkdir -p /etc/docker
  export BACKUPS=/etc/docker
  if [[ -e $config ]]; then cp -p "$config" "$scratch/daemon.json"; fi
  "$scratch/merge" "$scratch/daemon.json"
  dockerd --validate --config-file "$scratch/daemon.json"
  if [[ -e $target ]]; then
    diff -qr "$scratch/runtime" "$target"
  else
    cp -R "$scratch/runtime" "$target"
  fi
  if ! cmp -s "$scratch/daemon.json" "$config"; then
    install -m 600 "$scratch/daemon.json" "$config"
  fi
  systemctl reload docker
else
  # Use the pinned multi-arch base of deploy/sandbox.Dockerfile. The only
  # writable host mount is the runtime's directory inside OrbStack Linux.
  base=node:24.24.0-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202
  COPYFILE_DISABLE=1 tar -cf - -C "$scratch/runtime" . |
    "${engine[@]}" run --rm -i --network none --cap-drop ALL --read-only \
      --security-opt no-new-privileges --tmpfs /incoming:rw,size=512m \
      -v "$target:/install" --entrypoint sh "$base" -ec '
        tar --no-same-owner -xf - -C /incoming
        if find /install -mindepth 1 -print -quit | grep -q .; then
          diff -qr /incoming /install
        else
          cp -R /incoming/. /install/
        fi'
  export BACKUPS="$HOME/.config/orchmesh"
  mkdir -p "$BACKUPS"
  EDITOR="$scratch/merge" orb config docker
fi

# A reload may be asynchronous. Verify both the registration and the default.
for _ in {1..30}; do
  actual=$("${engine[@]}" info --format '{{.DefaultRuntime}} {{with index .Runtimes "runsc"}}{{.Path}} {{.Args}}{{end}}' 2>/dev/null || true)
  if [[ "$actual" == "$default $target/runsc [--platform=systrap]" ]]; then
    echo "Registered runsc $version (systrap) for $arch. Default: $default"
    exit 0
  fi
  sleep 1
done
echo 'Docker did not load the expected runtime. Inspect Docker logs and the previous configuration.' >&2
exit 1
