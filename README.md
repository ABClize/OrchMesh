<p align="center">
  <img src="apps/web/public/brand/orchmesh-mark.svg" alt="OrchMesh" width="120" height="120" />
</p>

<h1 align="center">OrchMesh</h1>

<p align="center"><strong>A workspace for agents. A network for collaboration.</strong></p>

**OrchMesh** 是一个开源、自托管的多用户智能体平台。用自然语言创建智能体，让它们分工协作，在浏览器里完成工作。

和助手聊天、上传文件、编写代码，也可以把常做的工作交给专门的智能体。创建好的智能体和技能可以分享给其他用户，聊天记录和工作文件则留在各自的账号中。

<p align="center">
  <a href="#-功能">功能</a> ·
  <a href="#-界面预览">界面预览</a> ·
  <a href="#-快速开始">快速开始</a> ·
  <a href="#-日常使用">日常使用</a> ·
  <a href="#-开发">开发</a>
</p>

## ✨ 功能

- **创建智能体**：告诉助手它要做什么，编辑生成的草稿，试运行后发布。
- **协作完成任务**：智能体可以寻找协作者、分配子任务。你可以查看分工、进度和结果。
- **处理文件**：上传材料，让智能体读取、分析或运行代码，在对话中预览和下载成品。
- **使用技能**：导入现有 Skill，或让助手帮你编写。自己的技能可以在聊天中使用，通过审核后可分享给其他人。
- **连接工具**：添加 MCP 服务，让智能体使用外部工具。
- **保留上下文**：保存聊天、个人记忆和工作文件，方便下次继续。关闭浏览器后，正在执行的任务仍会运行。

## 🖼️ 界面预览

以下为早期版本的布局示例。当前版把问题、单次审批、待核实的操作和停止进度放在同一个任务详情里。

**智能体协作**

查看参与任务的智能体、它们之间的分工，以及每个子任务的详情。

![OrchMesh 智能体协作关系与子任务详情](docs/images/agent-collaboration.png)

**执行时间线**

展开任务，查看模型、技能和工具的调用过程。

![OrchMesh 任务执行时间线](docs/images/execution-timeline.png)

## 🚀 快速开始

本分支使用 Pydantic AI、DBOS 和 PostgreSQL。需要执行代码时，独立执行进程通过 Docker 为每项任务启动 gVisor 沙盒。部署见[单机 Compose](deploy/README.md)。业务容器不接触 Docker 套接字。

**已有数据请先看[升级和回退步骤](docs/development/task-runtime-v2.md)**。启动服务会自动迁移数据库。V1 对话会变为只读，创建分支可以接着使用获授权的文件，新模型从空上下文开始。

**从备份还原时**，请在服务关闭期间执行 [`orchmesh finalize-restore`](docs/development/task-runtime-v2.md#离线还原后重置-mcp-授权)，避免恢复备份后已经撤销的 MCP 权限。普通重启和原库故障接管保留授权，无需执行。

准备 Python 3.12、uv、Node.js 24.x（见 [`.node-version`](.node-version)）、npm、Docker Compose、Buildx 和模型服务密钥。先按[安装指南](docs/development/gvisor-install.md)在 Linux Docker 或 Mac 的 OrbStack 引擎注册 `runsc`，使用非 root 账号运行。systrap 无需 KVM。纯聊天或查阅绑定的 Skill 不启动沙盒。

**1. 安装**

```bash
git clone --branch research --single-branch https://github.com/ABClize/OrchMesh.git
cd OrchMesh
make setup
```

`make setup` 会安装锁定依赖、生成私有 `.env`、启动本地 PostgreSQL 并构建沙盒镜像。要用外部 PostgreSQL，请先从 [`.env.example`](.env.example) 创建 `.env` 并填写 `ORCHMESH_DATABASE_URL`。

**2. 配置模型和账号**

打开项目根目录的 `.env`，填入自己的管理员账号和模型配置。

```dotenv
ORCHMESH_BOOTSTRAP_ADMIN_EMAIL=you@example.com
ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD='use-a-unique-long-password'
ORCHMESH_MODEL_BASE_URL=https://your-provider.example/v1
ORCHMESH_MODEL_API_KEY='your-model-key'
ORCHMESH_MODEL_ID=your-model-id
```

管理员密码至少 12 位。模型地址填写 API 基址，不包含 `/chat/completions` 或 `/responses`。默认使用 Chat Completions 接口；如果模型使用 Responses 接口，添加 `ORCHMESH_MODEL_API=openai-responses`。

**3. 开始使用**

```bash
make run
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，使用刚才配置的管理员账号登录。

可以上传一份 Markdown 文档，试试下面的请求。

> 阅读这份文档，整理出要点，保存成一份 Markdown 摘要供我下载。

接着在同一对话里让助手修改摘要，检查上一轮的文件是否能继续用。也可以试试创建智能体。

> 帮我创建一个文档校对助手，检查错别字和语句不通顺的地方，尽量保留原来的表达。

## 💬 日常使用

**创建与分享**

在默认对话里说“帮我建一个报价助手，东区 10 元，西区 20 元，没写地区先问我”。保存后就能在聊天里完成后续操作。

1. 在草稿卡查看指令与资源。点「对话修改」，输入“只把东区改成 12 元”。新稿默认不开代码执行、网页访问或委派，按需添加。
2. 在最新卡片里填入“订单 B 怎么报价”，点「试运行」。它会在独立对话里处理样例。就在卡片上回答“东区”，检查结果是否为 12 元。改稿后需要重新试运行。
3. 说“发布这个助手”，或直接点「核对发布」。选择一次成功试运行，核对公开资料、所需 MCP 工具和任务复用范围。只有作者点击「确认发布」后，其他用户才可使用这次试跑的版本。

「智能体库 → 我的智能体」也可以手动编辑、试运行和发布。修改草稿不会改变线上版本。

发布新版后，正在处理的任务继续使用原版。旧对话可选择同意新版沿用历史和文件，或另开不读写个人记忆的空白对话。下架会保留草稿，重新上线前需要再次试运行。

Skill 保存到「我的技能」，可以继续修改，也可以提交管理员审核后共享。

**调用技能与连接工具**

在聊天输入框中输入 `/` 选择技能。在侧栏 MCP 页面添加服务地址，测试连接后，为主助手启用，或绑定给指定智能体。

使用别人的智能体时，可以在智能体广场或对话中打开「管理 MCP 授权」。核对工具清单后，点「授权此版本」。直接对话和委派都会用你的账号。名称、地址、传输方式、加载方式和检测到的工具目录都要匹配。换版后需要重新授权，原入口也可以撤权。如果第一次发送因缺少授权而被拒绝，完成授权后请手动重发保留的草稿。

Streamable HTTP 和 SSE 连接都默认加载全部工具。工具较多时，在「编辑」中选择「按需加载」。平台仍会读取获授权的清单，模型先搜索，随后只接收匹配工具的定义。小型服务多出的一轮搜索可能增加总用量，见[真实模型对照](docs/development/task-runtime-v2.md)。内网 MCP 服务需要管理员明确允许其来源。

**回答问题和批准操作**

主助手和子助手的待办都会出现在对话中，可以离开页面，稍后再回来处理。普通问题默认保留 24 小时。回答问题只补充信息。调用外部 MCP 工具默认还需单独批准，请核对主机、工具和参数后选择「允许这一次」或「拒绝」。拒绝时可以说明理由，例如“只准备草稿”。

共享任务中途提问时，默认只沿原委派链交付成果。勾选允许共享后，已加入和以后加入的获授权协作者都可能看到写进成果的回答。保留默认选择，或在拒绝审批时附上理由，会停止向其他分支共享相关成果。

批准默认从发起申请时起有效 15 分钟。如果同批还有其他问题，请在期限内一起处理。过期后这次操作不会执行，助手可以继续其他工作。管理员可为已核实的工具[配置免审](docs/development/task-runtime-v2.md#v215-人工介入验收)。

**继续工作和处理故障**

在对话的「添加附件」中，勾选**本次可转交给协作者的文件**。例如只选报价单，主助手就不能把底价表的文件编号交给协作者。每次发送成功后清空选择。主助手仍可读取对话文件，平台无法阻止它复述已经读到的内容。不要把主助手也不该看的材料上传到这个对话。

同一对话的新任务可以继续使用最近成功保存的 `/workspace` 文件。子任务各有工作区，无法把收到的文件编号再传给下一层。只有明确领取的成果能带回来。本次工作中新领取且允许转交的成果可供下一步协作使用。正式交付的下载文件独立保存。持久等待会释放沙盒，临时进程不会随文件恢复。

撤销智能体的 MCP 授权、删除个人 MCP 连接或管理员停用公共技能时，可勾选「紧急撤权，同时停止相关任务」。勾选后会停止受影响的整组任务。页面显示请求数量，实际退出情况可在运行诊断中查看。详见[回收与离线盘点](docs/development/task-runtime-v2.md#紧急撤权与沙盒回收)。

如果操作发出后丢失了回执，先检查外部系统的实际记录，再处理“待核实”提示。知悉后可以继续工作，结果未知的提醒会保留到真实回执抵达。停止针对原任务及其创建的子任务，收到停止请求后还要等待环境退出。停止无法撤回已发出的外部请求。

对支持[按操作号查证](docs/development/task-runtime-v2.md#配置-mcp-回执查证)的 MCP 服务，管理员可启用只读核对。找不到原记录时，平台不会自动补发。命令报错前可能已经改过文件，重跑前请先检查实际结果。

**查看任务进展**

在聊天顶部打开「详情」→「执行过程」→「任务时间线」。这里可以查看本次请求的协作任务，找到正在等你回答的智能体。点击一条工具调用，可以直接查看那次调用的输入和结果。

管理员可以打开「管理后台 → [运行诊断](docs/development/task-runtime-v2.md#管理员运行诊断)」，按任务编号核对待办、DBOS 工作流、操作回执和沙盒退出情况。查看诊断不会重发请求或中止任务。

**切换模型**

管理员在「模型设置」中添加、编辑和测试模型，保存后即可在新任务中使用。在「提示词设置」中可以调整助手的默认指令。更多选项见 [`.env.example`](.env.example)。

**添加用户**

平台不开放自助注册。可用管理命令为同事创建账号。

```bash
uv run --directory apps/server orchmesh create-user friend@example.com
```

OrchMesh 面向个人或小型可信团队，按单机、单业务进程部署。沙盒默认断网。管理员可按域名放行 HTTPS 依赖源。网页和 MCP 由平台独立请求。发布智能体不会把作者的 MCP 账号分享给使用者。请按最小权限配置各自的连接。

## 🛠️ 开发

继续 V2 重构前，先看[当前进度、剩余待办与 macOS 兼容性评估](docs/development/runtime-refactor-handoff.md)。

```bash
make dev      # 启动前后端开发服务
make check    # 检查代码风格、类型和 API 定义
make test     # 构建并运行测试
make test-platform-recovery  # 临时数据库、事务、协作与故障恢复
make test-sandbox             # gVisor 沙盒、退出证明与跨任务文件
make test-restore             # 离线还原、MCP 重新授权与新沙盒续用文件
make test-live-access         # 双账号授权与委派隔离，产生真实模型用量
make benchmark-reuse          # 自主复用与共享边界对照，产生真实模型用量
make benchmark-history        # 52 轮模拟对话的 DBOS 存储量
```

开发模式访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)。修改 API 后，运行 `./scripts/generate-api.sh` 更新前端类型。

按 Ctrl+C 停止应用。数据库独立运行，需要时用 `docker compose stop db` 停止。

开发前请阅读[当前架构](docs/architecture/agent-platform-v2.md)、[术语表](GLOSSARY.md)和[运行与验收记录](docs/development/task-runtime-v2.md)。[真实模型协作对照](docs/development/live-reuse-20261222.md)记录了任务发现、复用和私有回答的实测表现。
