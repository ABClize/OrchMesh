# 单机 Docker 部署

[compose.yaml](compose.yaml) 在一台 Linux 主机上启动一个应用、一个沙盒执行服务和一个独立 PostgreSQL。Mac 上可用 OrbStack 的 Linux 引擎做相同验证。业务容器使用 `runc`，任务按需使用 `runsc`（gVisor 的 `systrap` 平台），无需 KVM。首次配置或更换引擎时，先按 [gVisor 安装手册](../docs/development/gvisor-install.md) 核对运行时。

| 服务 | 权限和数据 |
| --- | --- |
| `app` | 运行迁移、FastAPI 和 DBOS，提供编译好的页面、Git 和 Skill 导入工具。持有业务配置和数据，镜像清单只读，无 Docker CLI 和 Docker socket。 |
| `runner` | 只从私有 Unix socket 接收沙盒操作。挂载 Docker socket、可写的 `grants/` 和只读的 `images/`，独立使用一个网络。仅传入必要的沙盒策略，未传入业务环境文件。 |
| `db` | 无宿主端口，数据库保存在项目专用命名卷。首次初始化创建普通登录角色 `orchmesh` 并赋予本库所有权，`postgres` 禁用密码登录，保留容器内本地维护。 |

**把 runner 当作主机管理组件保护。** [Docker 引擎管理权限](https://docs.docker.com/engine/security/#docker-daemon-attack-surface)足以创建容器和挂载主机目录。限制谁能修改或运行 runner。它与 app 通过 `/run/orchmesh/runner.sock` 通信，目录由 Linux 引擎的临时卷提供，权限为 `0700`，socket 为 `0600`。app 只读挂载该卷。任务只挂载本次授权目录，默认禁网。

## 首次启动

在仓库根目录，以非 root 部署账号执行。需要本机 Docker Engine、Buildx、[Docker Compose 2.23.1 或更新版本](https://docs.docker.com/reference/compose-file/configs/)（支持内联 `configs.content`）、uv 和 OpenSSL。引擎须已注册 `runsc`，使用同一架构构建和运行。先核对当前目标，再进行构建。

```sh
docker context show
docker info --format '{{.OSType}}/{{.Architecture}} {{.DefaultRuntime}} {{if .Runtimes.runsc}}runsc{{end}}'
docker compose version
```

下例创建独立于开发环境的目录和配置。先确认输出有 `linux` 和 `runsc`，部署账号的 UID、主组 GID 都非零。数据目录必须由该账号拥有，使用无逗号、无符号链接的宿主绝对路径。Docker 在宿主侧解析任务挂载，因此 app、runner 与宿主使用同一路径和同一组 UID/GID。

```sh
umask 077
export ORCHMESH_ENV_FILE="$HOME/.config/orchmesh/production.env"
mkdir -p "$(dirname "$ORCHMESH_ENV_FILE")" "$HOME/.local/share/orchmesh/grants"
export ORCHMESH_DATA_DIR="$(cd "$HOME/.local/share/orchmesh" && pwd -P)"

# 从 Linux 引擎视角读取 socket 的组号，Mac 宿主上的组号可能不同。
docker_gid=$(docker run --rm --network none --entrypoint stat \
  --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock,readonly \
  postgres:16.10 -c %g /var/run/docker.sock)
printf '初始管理员邮箱 > '
read -r admin_email
(
  set -C
  cat > "$ORCHMESH_ENV_FILE" <<EOF
ORCHMESH_UID=$(id -u)
ORCHMESH_GID=$(id -g)
ORCHMESH_DOCKER_GID=$docker_gid
ORCHMESH_DATA_DIR=$ORCHMESH_DATA_DIR
ORCHMESH_DB_PASSWORD=$(openssl rand -hex 32)
ORCHMESH_BOOTSTRAP_ADMIN_EMAIL=$admin_email
ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD=$(openssl rand -hex 24)
ORCHMESH_PORT=8000
EOF
)
uv run --directory apps/server --locked orchmesh build-image
```

配置文件已经存在时保留原文件。重新部署请核对其中的路径和组号，沿用原数据库密码。若使用自定义 Docker socket，同步调整上面的源路径及配置中的 `ORCHMESH_DOCKER_SOCKET`。数据库密码会拼入连接 URL，请使用生成的十六进制值。模型、依赖域名和并发等配置可参考 [.env.example](../.env.example)。不要把业务环境文件放进授权目录或镜像清单目录。

新终端重新设置配置路径并定义下面的函数。它让 Compose 变量和 app 使用同一个配置文件。避免在共享日志中输出完整的 `config`。

```sh
export ORCHMESH_ENV_FILE="$HOME/.config/orchmesh/production.env"
orchmesh_compose() {
  docker compose --env-file "$ORCHMESH_ENV_FILE" -f deploy/compose.yaml "$@"
}
orchmesh_compose config --quiet
orchmesh_compose up --build -d --wait
orchmesh_compose ps
curl -fsS http://127.0.0.1:8000/api/health
```

仅发布本机回环地址，改过端口时相应调整请求。对外提供服务时在前面配置 HTTPS 反向代理，允许 SSE 流式返回。用配置文件中的初始账号登录后，妥善保存密码并删掉文件中的两个 `ORCHMESH_BOOTSTRAP_ADMIN_*` 值，再执行 `orchmesh_compose up -d --wait`。现有账户和密码会保留。

## 验证与维护

三个服务健康后，在应用里验证执行通道。下面的命令无需模型，会新建一个带唯一名称的临时沙盒，检查内核、文件写入与权限，在工作区编译并运行 C++，然后确认退出和删除。

```sh
orchmesh_compose exec -T app python - <<'PY'
import asyncio
import shutil
import uuid
from pathlib import Path
from orchmesh.config import Settings
from orchmesh.platform.boxes import Boxes, policy
from orchmesh.platform.sandboxes import stage

async def check():
    settings = Settings()
    assert settings.sandbox_socket.is_socket() and not Path("/var/run/docker.sock").exists()
    boxes = Boxes(settings)
    name = "orch-probe-" + uuid.uuid4().hex
    root = settings.data_dir / "grants" / name
    config = policy(settings)
    stage(root, [], [], None, 0)
    attached = None
    try:
        attached = await boxes.acquire(name, None, root, config)
        result = await attached.workspace.run(["sh", "-ec", """
            test ! -e /var/run/docker.sock
            test "$PWD" = /workspace
            uname -r
            echo '#include <cstdio>' > probe.cpp
            echo 'int main() { std::puts("ok"); }' >> probe.cpp
            g++ probe.cpp -o probe
            ./probe
            cp probe /tmp/probe
            /tmp/probe
        """], timeout=30)
        assert result.exit_code == 0 and "gvisor" in result.stdout and result.stdout.endswith("ok\nok\n"), result
        print(result.stdout)
    finally:
        proof = await boxes.stop(name, attached.id if attached else None, {
            "policy": config, "process": attached.process if attached else None
        })
        await boxes.shutdown()
        assert proof and proof["removed"] and (not attached or proof["exited"])
        shutil.rmtree(root)

asyncio.run(check())
PY
```

- `runner` 不健康时，用 `orchmesh_compose logs --tail=50 runner` 核对 socket 组号、数据目录权限、`images/current/runtime.json` 和引擎的 `runsc` 注册。更换引擎后需先确认旧沙盒已退出，再在新引擎上用原数据路径重建沙盒镜像。
- 需要下载依赖时按最小范围设置 `ORCHMESH_SANDBOX_DEPENDENCY_HOSTS`。若系统 DNS 返回非公网地址，runner 会拒绝放行。可显式设置可信的 `ORCHMESH_PUBLIC_DNS_URL`，所查域名会发给该解析服务。runner 必须能直连解析服务，不会继承 app 的代理凭据。更新策略后先排空旧沙盒，再重建两个服务。
- 跨版本升级先排空任务和沙盒，停掉旧实例，备份数据库、完整数据目录（含 `jwt-secret`）及配置。旧版 BoxLite 绑定需在原环境中完成回收。按[运行手册](../docs/development/task-runtime-v2.md)切换，避免多个实例并发迁移。更新时用原 `ORCHMESH_DATA_DIR` 重新执行 `build-image`，再执行 `orchmesh_compose up --build -d --wait` 并复测。
- 临时停机使用 `orchmesh_compose stop`。数据库保存在项目卷内，`down -v` 会删除数据库。数据库维护可执行 `orchmesh_compose exec db psql -U postgres orchmesh`。初始化 SQL 只用于空卷，仅改环境文件不会轮换已有数据库密码。
