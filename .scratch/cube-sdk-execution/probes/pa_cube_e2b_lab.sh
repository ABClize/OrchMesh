#!/usr/bin/env bash
# One-off protocol experiment on Ubuntu 26.04 amd64 with KVM. Use a dedicated dev machine.
# Downloads packages to an isolated directory. Does not install services or modify host networking.
set -euo pipefail
[[ $(uname -m) == x86_64 && -w /dev/kvm && $EUID != 0 ]] || {
    echo "Requires an unprivileged amd64 user with KVM access" >&2
    exit 1
}
for name in uv python3 gh curl skopeo apt dpkg-deb busybox cpio; do
    command -v "$name" >/dev/null || { echo "Missing $name" >&2; exit 1; }
done
probe="$(realpath "$(dirname "$0")/pa_cube_e2b.py")"
lab="$(mktemp -d /tmp/orchmesh-cube-probe.XXXXXXXX)"
vm_pid=""
cleanup() {
    if [[ -n $vm_pid ]]; then
        kill -TERM "$vm_pid" 2>/dev/null || true
        wait "$vm_pid" || true
    fi
    rm -rf -- "$lab"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
cd "$lab"

uv venv -q --python 3.12 env
uv pip install --link-mode=copy --quiet --python env/bin/python --only-binary :all: \
    'pydantic-ai-harness[e2b]==0.82.0' 'pydantic-ai-slim==2.82.0' 'e2b==2.68.0' 'cubesandbox==0.9.0'

gh release download v0.9.0 --repo TencentCloud/CubeSandbox \
    --pattern 'cube-sandbox-one-click-v0.9.0-amd64.tar.gz' -O cube.tgz
echo '76b92dd3c25c74fd89e9d464ae432a2059e461cbb211f8557609e306c5dd2d34  cube.tgz' | sha256sum --check -
tar xOzf cube.tgz cube-sandbox-one-click-v0.9.0-amd64/assets/package/sandbox-package.tar.gz >package.tgz
tar xzf package.tgz --strip-components=3 sandbox-package/CubeAPI/bin/cube-api
mkdir CubeProxy
tar xzf package.tgz --strip-components=3 -C CubeProxy sandbox-package/cubeproxy/build-context/lua
./cube-api --version

# No Docker daemon. Use the official rootfs, adding a minimal init and ripgrep.
skopeo --override-arch amd64 copy --src-no-creds \
    docker://ghcr.io/tencentcloud/cubesandbox-base:2026.16 dir:cubebase
echo '127ca10b571c9790f8f08794fa91196edca86baba69acc86ff9995589bda68aa  cubebase/manifest.json' | sha256sum --check -
mkdir debs machine root
(
    cd debs
    apt download libnginx-mod-http-lua nginx libnginx-mod-http-ndk lua-resty-core lua-resty-lrucache \
        libluajit-5.1-2 qemu-system-x86 qemu-system-common qemu-system-data seabios libslirp0 libfdt1 \
        libaio1t64 libpmem1 liburing2 "linux-image-$(uname -r)" librdmacm1t64 libndctl6 libdaxctl1
    for i in *.deb; do dpkg-deb -x "$i" ../machine; done
)
python3 -c 'import json;print(*(v["digest"][7:] for v in json.load(open("cubebase/manifest.json"))["layers"]),sep="\n")' >layers
while read -r h; do
    echo "$h  cubebase/$h" | sha256sum --check -
    tar -xzf "cubebase/$h" -C root --no-same-owner --exclude='dev/*'
done <layers
cp /usr/bin/busybox root/busybox
gh release download 16.0.0 --repo BurntSushi/ripgrep --pattern 'ripgrep-16.0.0-x86_64-unknown-linux-musl.tar.gz' -O rg.tgz
echo '54268ab4643c00a290a29b0086066d64b3f56236dd805ec64629a86f9bd29fd0  rg.tgz' | sha256sum --check -
tar xOf rg.tgz ripgrep-16.0.0-x86_64-unknown-linux-musl/rg >root/usr/bin/rg
chmod +x root/usr/bin/rg
mkdir -p root/{sys,proc,dev,workspace,run,tmp}
cat >root/init <<'SH'
#!/bin/bash
export PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LANG=C.UTF-8
/busybox mount -t devtmpfs devtmpfs /dev
/busybox mount -t proc proc /proc
/busybox mount -t sysfs sysfs /sys
/busybox mount -t cgroup2 cgroup2 /sys/fs/cgroup
mkdir -p /dev/pts /dev/shm
/busybox mount -t devpts devpts /dev/pts
/busybox ip link set lo up
/busybox ip link set eth0 up
/busybox ip addr add 10.0.2.15/24 dev eth0
/busybox ip addr
chmod 1777 /tmp
chown -R 1000:1000 /workspace /home/user
/usr/bin/envd -version
/usr/bin/envd -commit
/usr/bin/rg --version|head -1
cd /workspace
export ENVD_LOG_FILE=-
/usr/local/bin/cube-entrypoint.sh
/busybox poweroff -f
SH
chmod +x root/init
(cd root; find . -print0|cpio --quiet --null -o -H newc --owner=0:0|gzip -1 >../init.gz)
ls -lh init.gz

VM_PORT="$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')"
LD_LIBRARY_PATH="$PWD/machine/usr/lib/x86_64-linux-gnu" \
    machine/usr/bin/qemu-system-x86_64 -L "$PWD/machine/usr/share/qemu" \
    -bios "$PWD/machine/usr/share/seabios/bios-256k.bin" -accel kvm -machine pc -cpu host \
    -nodefaults -display none -no-reboot -serial file:vm-boot.log -smp 2 -m 1200M \
    -kernel "machine/boot/vmlinuz-$(uname -r)" -initrd init.gz \
    -append "console=ttyS0 rdinit=/init net.ifnames=0 panic=1 quiet" \
    -netdev "user,id=nonet,restrict=on,hostfwd=tcp:127.0.0.1:$VM_PORT-10.0.2.15:49983" \
    -device virtio-net-pci,netdev=nonet,romfile= -pidfile vm.pid &
vm_pid=$!
for _ in {1..120}; do
    if curl --noproxy '*' -fs --max-time 1 "http://127.0.0.1:$VM_PORT/health"; then
        grep -E '0\.5\.13|b8ca332|ripgrep|started envd' vm-boot.log
        env -i HOME="$lab" PATH="/usr/bin:/bin" LANG=C.UTF-8 NO_PROXY=127.0.0.1 \
            PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1 \
            env/bin/python -u "$probe" "$lab" "$VM_PORT"
        exit 0
    fi
    kill -0 "$vm_pid" 2>/dev/null || break
    sleep .15
done
tail -25 vm-boot.log >&2
exit 1
