# 单机 Docker 部署

用 [`./deploy/compose`](compose) 在一台 Linux 主机上启动应用和沙盒执行服务。默认同时启动 PostgreSQL，也可接入已有的 PostgreSQL。Mac 上可用 OrbStack 的 Linux 引擎做相同验证。业务容器使用 `runc`，任务按需使用 `runsc`（gVisor 的 `systrap` 平台），无需 KVM。首次配置或更换引擎时，先按 [gVisor 安装手册](../docs/development/gvisor-install.md) 核对运行时。

| 服务 | 权限和数据 |
| --- | --- |
| `app` | 运行迁移、FastAPI 和 DBOS，提供编译好的页面、Git 和 Skill 导入工具。持有业务配置和数据，镜像清单只读，无 Docker CLI 和 Docker socket。 |
| `runner` | 只从私有 Unix socket 接收沙盒操作。挂载 Docker socket、可写的 `grants/` 和只读的 `images/`，独立使用一个网络。仅传入必要的沙盒策略，未传入业务环境文件。 |
| `db`（仅内置库） | 无宿主端口，数据库保存在项目专用命名卷。首次初始化创建普通登录角色 `orchmesh` 并赋予本库所有权，`postgres` 禁用密码登录，保留容器内本地维护。 |

**把 runner 当作主机管理组件保护。** [Docker 引擎管理权限](https://docs.docker.com/engine/security/#docker-daemon-attack-surface)足以创建容器和挂载主机目录。限制谁能修改或运行 runner。它与 app 通过 `/run/orchmesh/runner.sock` 通信，目录由 Linux 引擎的临时卷提供，权限为 `0700`，socket 为 `0600`。app 只读挂载该卷。任务只挂载本次授权目录，默认禁网。

## 首次启动

在仓库根目录，以非 root 部署账号执行。需要本机 Docker Engine、Buildx、[Docker Compose 2.23.1 或更新版本](https://docs.docker.com/reference/compose-file/configs/)（支持内联 `configs.content`）、uv 和 OpenSSL。引擎须已注册 `runsc`，使用同一架构构建和运行。先核对当前目标，再进行构建。

```sh
docker context show
docker info --format '{{.OSType}}/{{.Architecture}} {{.DefaultRuntime}} {{if .Runtimes.runsc}}runsc{{end}}'
docker compose version
```

确认输出有 `linux` 和 `runsc`，部署账号的 UID、主组 GID 都非零。在仓库根目录执行下列命令并输入初始管理员邮箱。

```sh
./deploy/compose init
```

首次初始化在 `~/.config/orchmesh/production.env` 生成数据库密码和初始管理员密码，数据放在 `~/.local/share/orchmesh`。它用临时 PostgreSQL 镜像中的 `stat` 读取 Linux 引擎内 Docker socket 的组号。已有配置会保留。缺少配置但发现默认生产卷或数据目录的 `jwt-secret` 时停止，请找回原配置。自定义部署也应沿用原数据库密码。

自定义配置文件时，在当前终端设置 `export ORCHMESH_ENV_FILE="/绝对路径/production.env"`。所有生产命令和备份都使用这份文件。入口统一设置 [Compose 插值](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/)和应用配置，忽略终端导出的其他 `ORCHMESH_*` 和 `COMPOSE_*` 变量。不要直接调用 `docker compose -f deploy/compose.yaml`。配置文件只写生产设置，避免依赖终端变量或把密钥放在 `grants/` 和 `images/` 下。

自定义数据目录时用部署账号创建目录和其中的 `grants/`（权限 `0700`），在文件中设置无逗号、无符号链接的绝对路径。Docker 从宿主解析任务挂载，app、runner 与宿主使用相同路径和 UID/GID。使用自定义 Docker socket 时，手动设置 `ORCHMESH_DOCKER_SOCKET` 和对应的 `ORCHMESH_DOCKER_GID`。模型、依赖域名和并发等选项见[配置说明](../docs/development/task-runtime-v2.md#配置说明)。

### 选择数据库

- **内置库**。保留生成的 `ORCHMESH_DB_PASSWORD`，留空或省略 `ORCHMESH_DATABASE_URL`。应用等 `db` 健康后连接 `db:5432`，密码按原值填写，应用负责 URL 编码。
- **外部库**。将 `ORCHMESH_DB_PASSWORD` 一行替换为 `ORCHMESH_DATABASE_URL='postgresql+psycopg://user:password@db.example.org:5432/orchmesh'`。把用户名和密码中的特殊字符做 URL 编码，例如 `@` 写作 `%40`。确保应用容器能连接目标库，按供应商要求配置 TLS，账号能创建表和 DBOS 所需的 schema。非空 URL 优先，Compose 只启动 `app`、`runner`，不创建数据库卷或执行内置库初始化 SQL。

**切换地址不会迁移数据。** 已有部署需先排空任务、[备份](#生产备份与恢复)并用原配置执行 `./deploy/compose down` 保留数据卷。迁移并核对目标数据库、业务数据目录和密钥后再启动新配置。

### 检查并启动

先核对服务列表。内置库应有 `db`、`app` 和 `runner`，外部库应只有 `app` 和 `runner`。避免将包含密钥的完整 `config` 输出到日志。

```sh
./deploy/compose config --services
./deploy/compose build-image
./deploy/compose up --build -d --wait
./deploy/compose ps
curl -fsS http://127.0.0.1:8000/api/ready
```

`build-image` 会在当前 Docker 引擎构建沙盒镜像，将清单写到生产配置指定的数据目录。`up --wait` 等待应用的 `/api/ready` 返回成功。若返回 503，先执行 `./deploy/compose logs --tail=50 app runner` 排查。

仅发布本机回环地址，改过端口时相应调整请求。对外提供服务时在前面配置 HTTPS 反向代理，允许 SSE 流式返回。用配置文件中的初始账号登录后，妥善保存密码并删掉文件中的两个 `ORCHMESH_BOOTSTRAP_ADMIN_*` 值，再执行 `./deploy/compose up -d --wait`。现有账户和密码会保留。

## 验证与维护

所有服务健康后，在应用里验证执行通道。下面的命令无需模型，会新建一个带唯一名称的临时沙盒，检查内核、文件写入与权限，在工作区编译并运行 C++，然后确认退出和删除。

```sh
./deploy/compose probe
```

[探针](probe.py)在 app 容器中执行。它会检查 Docker socket 隔离和任务用户身份，通过 runner 创建沙盒。成功时输出 gVisor 内核版本和两行 `ok`。

- `runner` 不健康时，用 `./deploy/compose logs --tail=50 runner` 核对 socket 组号、数据目录权限、`images/current/runtime.json` 和引擎的 `runsc` 注册。更换引擎后需先确认旧沙盒已退出，再在新引擎上用原数据路径重建沙盒镜像。
- 需要下载依赖时按最小范围设置 `ORCHMESH_SANDBOX_DEPENDENCY_HOSTS`。若系统 DNS 返回非公网地址，runner 会拒绝放行。可显式设置可信的 `ORCHMESH_PUBLIC_DNS_URL`，所查域名会发给该解析服务。runner 必须能直连解析服务，不会继承 app 的代理凭据。更新策略后先排空旧沙盒，再重建两个服务。
- 跨版本升级先排空任务和沙盒，按下方步骤停写并备份。旧版 BoxLite 绑定需在原环境中完成回收。按[运行手册](../docs/development/task-runtime-v2.md)切换，避免多个实例并发迁移。更新时沿用原配置执行 `./deploy/compose build-image`，再执行 `./deploy/compose up --build -d --wait` 并复测。
- 临时停机使用 `./deploy/compose stop`。内置数据库保存在项目卷内，`down -v` 会删除该卷。内置库维护可执行 `./deploy/compose exec db psql -U postgres orchmesh`。初始化 SQL 只用于空卷，仅改环境文件不会轮换已有数据库密码。

## 生产备份与恢复

**先排空任务，使用原生产配置停掉应用和 runner，保持数据库运行。** 在仓库根目录执行。备份目录须在仓库和数据目录之外，且尚未创建。

```sh
./deploy/compose stop app runner
backup="$HOME/orchmesh-production-$(date +%Y%m%d-%H%M%S)"
./deploy/backup production "$backup"
```

- 内置库通过生产 Compose 的 `db` 导出 `platform.dump`。脚本另将生产配置和实际数据目录保存为 `local.tar`，包含原密钥。检查 `SHA256SUMS`，只在确认备份可用后继续升级。
- 外部库请在同一次停写期间先用供应商快照或受控的 `pg_dump` 完成全库备份，再把上面最后一行换成 `./deploy/backup production "$backup" --files-only`。标有 `FILES_ONLY` 的目录缺少数据库，须与对应快照一起保管。
- 还原请按[离线恢复步骤](../docs/development/task-runtime-v2.md#切换与回退)在隔离空库上操作。归档中的 `.env` 要还原到生产配置路径，`.data` 要还原到 `ORCHMESH_DATA_DIR`。启动前执行[重置 MCP 授权](../docs/development/task-runtime-v2.md#离线还原后重置-mcp-授权)。
