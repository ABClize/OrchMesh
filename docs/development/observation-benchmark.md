# 协作图与任务详情订阅实测

2026-12-23，在 Mac mini（ARM64）对比 `80ca0ab` 和本轮[订阅改动](../../apps/server/src/orchmesh/platform/observation.py)。单 FastAPI 服务进程，OrbStack 运行独立 PostgreSQL 16.10，真实 DBOS 和本地 HTTP 脚本模型。浏览器使用同一版前端生产构建。全程无付费模型、外部账号和沙盒。

## 查询量与到达时间

[测量脚本](../../scripts/acceptance/observation_cost.py)模拟同一账号的 6 个观察者，每人看同一任务的协作图与详情。空闲阶段遵循[前端策略](../../apps/web/src/features/observation/hooks.ts)，任务完成后关闭长连接，每 3 秒读一次协作图。另一会话运行时暂停模型，全部连接就绪后等待半秒再计时。放行模型后产生一道问题，保持待答，断开全部订阅并同时重连，最后从独立 HTTP 客户端回答一次。

统计 `pg_stat_statements` 中应用库的 SELECT、WITH、INSERT、UPDATE、DELETE 调用差值，包含后台工作，未扣掉服务空载值。计数连接在 `postgres` 库，事务控制、连接初始化命令和监测查询不计入。持续阶段采样 6 秒。建连阶段按请求发起至全部收到首个状态帧的短窗口统计，按每批 SQL 数比较。这个负载只测协作图和详情，聊天订阅、首次读取历史的 GET 等其他页面开销另计。

| 阶段 | 观察流数 | 原 SQL/s | 新 SQL/s | 原批次 SQL | 新批次 SQL | 原到达 ms | 新到达 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 无观察者 | 0 | 14.7 | 14.7 | 88 | 88 | — | — |
| 空闲，两轮共 12 次 GET | 0 | 28.7 | 24.7 | 174 | 150 | 26 / 36 | 26 / 35 |
| 打开订阅 | 6 图 + 6 详情 | 2532.8 | 1720.2 | 216 | 108 | 70 / 76 | 51 / 55 |
| 运行中 | 6 图 + 6 详情 | 165.6 | 99.6 | 994 | 598 | — | — |
| 等待回答 | 6 图 + 6 详情 | 205.1 | 122.6 | 1231 | 736 | 599 / 675 | 561 / 592 |
| 集中重连 | 6 图 + 6 详情 | 2645.3 | 2369.1 | 281 | 147 | 93 / 103 | 47 / 56 |
| 回答至完成 | 6 图 + 6 详情 | — | — | — | — | 1002 / 1035 | 1002 / 1016 |

到达时间为 12 个样本的中位数 / 最大值。空闲测单次 GET，打开和重连测首帧，等待测放行模型至首个待答状态，完成测发起回答至首个成功状态。打开和重连的瞬时速率取自 62～106 毫秒的窗口，不能用于推算吞吐上限。详情重连携带服务端返回的 `Last-Event-ID`。逐个核对 6 份完整的历史序列与 `GET /history` 完全相同，游标连续、无重放，重连后仍只有一道待答题，答复后全部收到终态和 `done`。

**结论**　同样的 12 条订阅，运行和待答阶段的 SQL 调用均减少约 40%，集中重连每批少 134 次。另一轮同样负载，运行从 165.9 降到 99.6 次/秒，等待从 202.0 降到 124.1 次/秒。保留 1 秒轮询和逐次复核权限。单机短任务的测量无法推算长会话、大量 MCP 调用、多任务树或 ECS 容量。

- 订阅前检查归属时只读取会话所有者，省去整图预读。读取任务时关联取回单值的输入和版本，避免额外往返。
- 同次详情快照和历史分页共用一个 PostgreSQL 可重复读事务。无临时预览时只读一遍消息。有预览时单独读取持久记录，草稿不会推进续传游标。
- 每轮重新获取有效账号与当前角色。账号失效结束订阅，管理员降权失去对象访问权或另一窗口删除会话时终止该流，后续越权访问返回 404。无跨请求缓存，等待推送时释放数据库连接。

## 真实页面

Ego Lite 打开一份已完成的会话并展开详情。另一个 HTTP 客户端在同一会话发起新任务，脚本模型等 6 秒后提问。仅将测试标签页模拟离线，等详情显示连接中断再恢复，由另一个客户端回答。以下为每版各一次的 DOM 实测，单位为毫秒。空闲检查和活动轮询各自的时间点会改变结果，单次读数只能验证交互链路。

| 起点与详情页可见变化 | 原版 | 改后 |
| --- | ---: | ---: |
| 启动请求返回至显示新任务执行中 | 1518 | 123 |
| 模型开始返回问题至状态显示等待你的回答 | 386 | 1010 |
| 模型开始返回问题至显示问题与选项 | 556 | 1088 |
| 标签页联网至断线提示消失且包含 East | 1533 | 1539 |
| 回答接口返回至待答表单消失 | 288 | 590 |
| 回答接口返回至出现 ANSWERED | 544 | 318 |
| 回答接口返回至状态显示已完成 | 701 | 484 |

任务状态、执行记录和表单可能先后更新。两版均跟随新请求，重连没有重发问题，最终详情显示一次 ANSWERED，无待提交表单。页面时间取自同机浏览器的 `Date.now()` 和脚本的毫秒时间戳，不包括屏幕实际绘制延迟。

## 复测

在仓库根目录，使用项目已安装的 Python 和前端依赖。确认 Docker 指向本地测试环境。脚本仅在新建的临时容器启用 `pg_stat_statements` 并重启该容器，退出时销毁。对照组由 Git 导出，不切换工作区。

```bash
docker context show
docker info --format '{{.OSType}}/{{.Architecture}}'
baseline=$(mktemp -d)
git archive 80ca0ab apps/server scripts | tar -x -C "$baseline"
uv run --no-sync --directory apps/server python -u ../../scripts/acceptance/observation_cost.py --checkout "$baseline"
uv run --no-sync --directory apps/server python -u ../../scripts/acceptance/observation_cost.py
```

若要复测页面，先执行 `npm --prefix apps/web run build`。旧版对照用 `mkdir -p "$baseline/apps/web" && cp -R apps/web/dist "$baseline/apps/web/"` 复制同一构建。给上面两条 Python 命令各追加 `--browser`，依次指定一次性密码，使用终端输出的本地地址和测试账号登录。按提示打开「QA 观察」的详情，启用以下 DOM 记录，再按回车发起请求。使用开发者工具只切换该页的离线状态，恢复网络后再按回车回答，核对详情后结束进程。对照与现版分开操作。

```js
const panel = document.querySelector("#conversation-details")
let previous
const monitor = new MutationObserver(() => {
  const state = [
    panel.querySelector('[aria-label="当前请求"] p')?.textContent,
    panel.querySelector(".conversation-details-meta .observation-status")?.innerText,
    panel.querySelector(".request-feedback")?.innerText.includes("East"),
    panel.innerText.includes("连接中断"),
    document.body.innerText.includes("ANSWERED")
  ]
  if (JSON.stringify(state) === previous) return
  previous = JSON.stringify(state)
  console.log(Date.now(), state)
})
monitor.observe(document.body, {subtree: true, childList: true, attributes: true, characterData: true})
```

将日志时间分别减去脚本打印的 `ACCEPTED`、`ASK`、`RECEIVED`。重连从浏览器恢复联网计时。完成两次测试后可删除本次生成的临时对照目录。其余回归使用以下命令。

```bash
uv run --no-sync --directory apps/server pytest -q tests/test_observation.py tests/test_auth_lifetime.py tests/test_chat_provenance.py tests/test_chat_questions.py tests/test_mcp_observation.py
npm --prefix apps/web test -- src/features/observation src/features/chat
```

本轮上述后端 20 项、前端 321 项通过。覆盖登录失效、管理员降权、跨窗口删除、草稿游标、历史去重和旧请求不覆盖新任务。
