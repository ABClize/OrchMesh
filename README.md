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

**智能体协作**

查看参与任务的智能体、它们之间的分工，以及每个子任务的详情。

![OrchMesh 智能体协作关系与子任务详情](docs/images/agent-collaboration.png)

**执行时间线**

展开任务，查看模型、技能和工具的调用过程。

![OrchMesh 任务执行时间线](docs/images/execution-timeline.png)

## 🚀 快速开始

需要 Linux、Python 3.12、uv、Node.js 24.22.3 或更高的 24.x 版本（推荐 24.24.0）、npm、Docker Compose 和 OpenSSH 客户端，以及模型服务的 API 地址和密钥。

**1. 安装**

```bash
git clone https://github.com/ABClize/OrchMesh.git
cd OrchMesh
make setup
```

`make setup` 会安装依赖、启动数据库、构建代码执行环境，并生成 `.env`。

**2. 配置模型和账号**

打开项目根目录的 `.env`，填写：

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

可以先上传一份 Markdown 文档，试着问：

> 阅读这份文档，整理出要点，保存成一份 Markdown 摘要供我下载。

也可以让助手帮你创建智能体：

> 帮我创建一个文档校对助手，检查错别字和语句不通顺的地方，尽量保留原来的表达。

## 💬 日常使用

**创建与分享**

在对话中描述需求，让助手创建智能体或 Skill。智能体可以编辑草稿、试运行，再发布给其他用户使用；Skill 保存到「我的技能」，可以继续修改，也可以提交管理员审核后共享。

**调用技能与连接工具**

在聊天输入框中输入 `/` 选择技能。在侧栏 MCP 页面添加服务地址，测试连接后，为主助手启用，或绑定给指定智能体。

Streamable HTTP 连接默认加载全部工具。工具较多时，可在「编辑」中选择「按需加载」。助手会先看到目录，需要时再获取工具参数。「测试连接」仍显示完整工具列表。

**查看任务进展**

在聊天顶部打开「详情」→「执行过程」→「任务时间线」。这里可以查看本次请求的协作任务，找到正在等你回答的智能体。点击一条工具调用，可以直接查看那次调用的输入和结果。

**切换模型**

管理员在「模型设置」中添加、编辑和测试模型，保存后即可在新任务中使用。在「提示词设置」中可以调整助手的默认指令。更多选项见 [`.env.example`](.env.example)。

**添加用户**

平台不开放自助注册。为朋友或同事创建账号：

```bash
uv run --directory apps/server orchmesh create-user friend@example.com
```

OrchMesh 适合个人或少量可信用户共同使用。执行环境可以运行代码和访问网络，请只向可信用户开放。

## 🛠️ 开发

```bash
make dev      # 启动前后端开发服务
make check    # 检查代码风格、类型和 API 定义
make test     # 构建并运行测试
```

开发模式访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)。修改 API 后，运行 `./scripts/generate-api.sh` 更新前端类型。

按 Ctrl+C 停止应用。数据库独立运行，需要时用 `docker compose stop db` 停止。
