# 试过哪一版，最后发了哪一版

2026-12-21 · [发布与版本设计](agent-publication-20261221.md) · [独立的 AgentSpec 实验](agent-publication-spec-20261221.md)

**实际跑了三份互相独立的服务。** 同一份稿试两次，再并发确认同一条试跑两次。现有服务中该助手有 4 条版本记录，两个发布响应还返回不同的版本编号。候选原型只有 1 条，线上编号等于两次试跑的版本编号，两项 Task 各自保留。

## 实验范围

- 对照组是 `b1f4b5f2c13c865261e9ebaed457e81fde42eecf` 的干净导出。每组独立启动 FastAPI、DBOS、Harness 会话存储和临时 PostgreSQL 16.10，使用一个测试管理员作为作者，另一个普通账号作为使用者。每组都执行迁移。Docker 仅启动测试数据库。
- [候选原型](../../.scratch/task-data-model/agent-promotion.diff)增加一个可空候选指针，修改试跑受理、网页和工具存稿、发布校验、作者归档，增加按预期版本下架的实验接口。沿用现有 `draft:` 前缀，发布请求临时使用 `confirm` 和 `trial_task_id`。原型保留现有发布响应，未改网页。
- [AgentSpec 对照](../../.scratch/task-data-model/agent-run-spec.diff)只把每轮的 `instructions=turn.instructions` 改为 `spec={"instructions": turn.instructions}`，其余和原版一致。两份补丁分别应用，不叠加。
- [脚本](../../.scratch/task-data-model/agent_publication_service.py)经真实 HTTP 接口操作，直接查数据库中的版本编号和行数，并检查送往模型的请求。模型是本机[固定响应的 HTTP 服务](../../scripts/acceptance/harness.py#L32-L76)。测试调用了提问、委派和等待工具，未调用付费模型、外部 MCP、沙盒命令或浏览器。两个窗口代表两个不同时间点的请求，未模拟网页点击。

## 发布一致性

| 实验 | 原版 | 候选原型 |
| --- | --- | --- |
| [两次试跑后并发确认两次](../../.scratch/task-data-model/agent_publication_service.py#L269-L296) | 试跑写 2 行，发布又写 2 行。线上 ID 与试跑 ID 不同 | 2 个 Task 引用同一版本。两次发布均返回 200 和相同 ID |
| [甲打开旧确认框，乙改稿并完成新试跑，甲点击确认](../../.scratch/task-data-model/agent_publication_service.py#L297-L320) | 200，发布了乙试过的新版 | 409，确认乙的新试跑后才切换 |
| 同一助手经过上述 V1、V2 流程 | 共 7 行，包括过期页面发布和正常发布 | 共 2 行，分别对应两份内容 |
| 另一个用户尝试发布 | 404 | 404 |
| 同一作者用普通正式任务、另一助手试跑或不存在的任务当发布依据 | 无选择试跑的请求字段 | 均为 409，普通任务即使使用相同版本并成功也无效 |
| [改稿后在上一次试跑对话继续发新请求](../../.scratch/task-data-model/agent_publication_service.py#L198-L222) | 202，模型输入同时含上次样例和新指令。这次成功可以发布 | 409，模型未收到混合输入。另开试跑后可以发布 |
| [归档后再发一次发布请求](../../.scratch/task-data-model/agent_publication_service.py#L352-L365) | 200，仍然隐藏，新任务 404 | 409，仍然隐藏，新任务 404 |

行数只计算当前助手在 `agent_version` 表的记录，不能推算吞吐量。原型通过行锁和候选 ID 处理本组竞争。它还不能识别所有过期编辑，特别是旧页面覆盖草稿和管理员与作者同时修改。

## 资源及指令

| 操作 | 原版 | 候选原型 |
| --- | --- | --- |
| 绑定只允许手动触发的 Skill，普通提问试跑成功，删掉这个绑定，拿旧结果发布 | 200，错误放行 | 409 |
| 新建绑定相同 Skill 的助手，菜单选择并传入 `/manual-rate`，试跑成功后发布 | 409，错误拒绝 | 200 |
| 同一助手只在文字里输入 `/manual-rate`，再试跑并发布 | 200 | 200 |
| 不改助手草稿，单独改知识正文 | 旧试跑 409，新试跑 200 | 同左 |
| 指令包含字面量 `{{example}}` | 成功，模型收到原文 | 同左 |

[手动 Skill 样例](../../.scratch/task-data-model/agent_publication_service.py#L121-L152)使用 `disable-model-invocation: true`。原型比较的是完整候选内容，另查本次启用的 Skill 是否属于候选。它没有证明每个可选工具都被实际调用过。

[第三组](../../.scratch/task-data-model/agent_publication_service.py#L154-L195)的字面量任务按预期失败。服务日志显示 `_resolve_spec → _validate_spec → _import_pydantic_handlebars → ImportError`，模型没有收到这条请求。普通指令及其余原版断言均通过。[离线脚本](../../.scratch/task-data-model/agent_spec_probe.py)又用 FunctionModel 验证两种调用方式、资源字段丢失、模板解释和能力合并。缺失依赖的结果针对当前锁定环境。

## 旧对话、重启和下架

[恢复实验](../../.scratch/task-data-model/agent_publication_service.py#L297-L348)让普通用户上传 `prior.txt` 并启动 V1。用户尚未回答问题时，作者将助手更新到带执行能力的 V2。先强制结束 API 进程，再停止并启动临时数据库，重新启动服务并登录。三组结果一致。

1. 原问题和问题编号仍在，用户答题后 V1 完成。模型请求保留 V1 的指令，工具集中没有 `run_command`。
2. V1 父任务明确请求已过期的协作者版本，工具返回 409。省略版本后成功创建 V2 子任务。其模型请求没有旧文件名。
3. 在原对话和从原任务创建的分支各提一个新问题，都用 V2。两次请求都含之前的答案、文件名和新工具 `run_command`。没有读取文件正文，也未执行命令。

[下架实验](../../.scratch/task-data-model/agent_publication_service.py#L223-L267)使用另一个助手，在有待答问题时停止向新任务提供服务。

- 原版调用归档。线上指针仍在，广场已隐藏。相同请求重发返回原 Task，回答原问题后能正常完成，新请求返回 404。
- 原型调用普通下架。带错误预期版本返回 409。正确下架后线上指针为空，旧试跑不能重新上线。重复请求、回答原问题、新请求分别得到与原版相同的结果。
- 原型重新试跑并确认后生成新版本。旧页面按之前的版本号下架收到 409，同一对话可以再次开始新任务。

本组测试没有把下架和数据库崩溃同时注入。普通下架允许在途任务完成，敏感资源紧急撤权还须单独验收。

## 复现

在安装了锁定开发依赖的仓库根目录运行。需本机 Docker 可启动 `postgres:16.10`。脚本使用[本地账号辅助函数](../../.scratch/task-data-model/context_service.py)及[提问与答题辅助函数](../../.scratch/task-data-model/resource_revocation.py)。每份副本在独立临时目录，清理范围仅限本次生成的数据。

```bash
set -euo pipefail
repo="$PWD"
py="$repo/apps/server/.venv/bin/python"
probes="$repo/.scratch/task-data-model"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
"$py" -B "$probes/agent_spec_probe.py"
for variant in base promote via-spec
do
  mkdir "$tmp/$variant"
  git archive b1f4b5f2c13c865261e9ebaed457e81fde42eecf apps/server scripts/acceptance |
    tar -xC "$tmp/$variant"
  (
    cd "$tmp/$variant"
    flags=()
    if [ "$variant" = promote ]
    then
      git apply "$probes/agent-promotion.diff"
      flags=(--promote)
    elif [ "$variant" = via-spec ]
    then
      git apply "$probes/agent-run-spec.diff"
      flags=(--via-spec)
    fi
    PYTHONPATH="$PWD/apps/server/src" "$py" -Bu "$probes/agent_publication_service.py" "${flags[@]}"
  )
done
```

## 验证边界

- 原版另跑了 `tests/test_{agent_authoring,agent_discovery,agent_mcp,platform,admin_agent_deletion,task_admission,capabilities,skill_authoring,skill_installations,conversation_management,task_coordination}.py`，共 58 项通过，1 条来自 FastAPI 遥测依赖的弃用警告。这个数字只属于原版。
- 两个研究脚本通过 Ruff 检查、格式检查和 Pyright。两份补丁分别在干净导出上验证可应用，目标文件与实验副本逐字节相同。
- 实验补丁无法直接供当前前端使用。未实现完整并发修订、持久发布回执、管理员批量路径、权限变化确认、全部资源的修订锁、模拟与真实账号隔离及旧版恢复界面。未对原型跑全量项目测试。正式改造还需更新接口类型、浏览器验收及实际授权和模型测试。
