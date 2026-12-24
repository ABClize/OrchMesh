# 在 Docker 引擎上安装 gVisor

OrchMesh 只给任务和按需创建的 HTTPS 转发容器指定 `--runtime runsc`。应用、执行服务和数据库继续沿用原来的 Docker 默认运行时。[systrap](https://gvisor.dev/docs/architecture_guide/platforms/#systrap) 使用 Linux 的 seccomp 机制，无需 KVM。Mac 上的 Linux 内核由 OrbStack 提供。

在仓库根目录运行下列命令。先检查目标引擎和运行中的服务，给共享机器安排维护窗口。部署需要本机 Linux 引擎、cgroup v2、Docker Buildx、Python 3、curl、tar 和 bzip2。启用依赖域名白名单还要求引擎支持 [internal bridge 的 isolated 模式](https://docs.docker.com/engine/network/port-publishing/#gateway-modes)。

```sh
docker context show
docker info --format '{{.OSType}}/{{.Architecture}} cgroup={{.CgroupVersion}} default={{.DefaultRuntime}}'
docker ps
```

[安装脚本](../../scripts/install-gvisor.sh)按引擎架构选择 `x86_64` 或 `aarch64`，从 [gVisor 官方发行目录](https://gvisor.dev/docs/user_guide/install/)下载固定版本 `20261221.0` 的 `gvisor.tar.bz2`，与脚本内对应的 SHA-512 比对后，将完整发行包安装在引擎内的 `/usr/local/bin/orchmesh-gvisor`。请保留 `runsc` 旁的 `gvisor-bin/` 及其他文件。

## Linux

适用于由 systemd 管理的本机 rootful Docker，使用 `/var/run/docker.sock` 和 `/etc/docker/daemon.json`。确认当前客户端连接同一台引擎。自定义配置路径或远程引擎请由管理员在目标主机合并下方配置。

```sh
sudo ./scripts/install-gvisor.sh linux
```

脚本将原配置备份到 `/etc/docker/before-runsc-*`，在临时文件上执行 `dockerd --validate`，然后写入配置并请求 [Docker 重载](https://docs.docker.com/reference/cli/dockerd/#configuration-reload-behavior)。重载失败会中止，不会自动重启服务。

## macOS 与 OrbStack

使用日常开发账号，确认当前 context 为 `orbstack`。保存 Docker 配置时 OrbStack 可能重启引擎，先确认可以中断已有服务。

```sh
orb version
docker --context orbstack info --format '{{.OSType}}/{{.Architecture}}'
./scripts/install-gvisor.sh orbstack
```

脚本用固定摘要的临时容器把文件写入 OrbStack 的 Linux 安装目录。它只挂载这个目录，禁用网络并在完成后删除容器。脚本通过 [`orb config docker`](https://docs.orbstack.dev/docker/) 合并配置，原配置备份在 `~/.config/orchmesh/before-runsc-*`。重置 OrbStack 或更换引擎后，请重新检查运行时并构建本地镜像。

## 检查与验收

两种安装方式都只增加下面的 `runtimes.runsc` 配置，保留其他设置和默认运行时。配置相同会跳过写入，已有不同的运行时配置或安装文件会导致脚本中止。

```json
{
  "runtimes": {
    "runsc": {
      "path": "/usr/local/bin/orchmesh-gvisor/runsc",
      "runtimeArgs": ["--platform=systrap"]
    }
  }
}
```

用非 root 账号检查默认运行时仍与安装前一致，`runsc` 的路径和参数与上方相符。以下验收在开发或测试机执行，需要 uv。构建会更新当前数据目录的镜像清单，生产部署请按[部署手册](../../deploy/README.md)指定独立数据目录。

```sh
docker info --format '{{.DefaultRuntime}} {{with index .Runtimes "runsc"}}{{.Path}} {{.Args}}{{end}}'
uv sync --directory apps/server --locked
uv run --directory apps/server --locked orchmesh build-image
docker run --rm --pull never --runtime runsc --network none --cap-drop ALL \
  --read-only --user 10001:10001 --security-opt no-new-privileges \
  orchmesh-sandbox:local uname -r
./scripts/acceptance/sandbox.sh
```

`uname -r` 应包含 `gvisor`。CI 的 `recovery` 作业使用同一台 Linux 引擎安装和验收。公网测试需手动执行 `uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_network.py`，它分别只放行 PyPI 或 npm，读取公开元数据并验证另一站被拒绝、任务接管和资源回收。

若本机 DNS 返回代理的虚拟 IP，转发服务会拒绝非公网地址。可为这次测试指定可信的 DNS JSON 解析服务，例如 `ORCHMESH_PUBLIC_DNS_URL=https://dns.alidns.com/resolve uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_network.py`。该服务会收到待解析的域名。域名白名单只检查 TLS 握手的明文 SNI 并固定上游公网 IPv4 和 443 端口，无法检查加密后的请求路径、请求头或上传内容。

## 回退与升级

先暂停派发并排空使用 `runsc` 的任务及转发容器。对照脚本输出的备份，仅撤回本次新增的 `runtimes.runsc`，保留其他服务的设置。Linux 上编辑 `/etc/docker/daemon.json` 后执行 `sudo dockerd --validate --config-file /etc/docker/daemon.json && sudo systemctl reload docker`。Mac 上使用 `orb config docker`。确认默认运行时正常、引擎不再引用旧目录后，才可移走旧目录。升级时先核对两个架构的官方校验值并同步更新脚本，再重新安装和验收。缺少 `runsc` 时请暂停任务，避免降低隔离要求。
