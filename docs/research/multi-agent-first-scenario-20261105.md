# OrchMesh 首个多智能体协作场景：国内短途旅行规划

调研日期：2026-11-05。结论属于产品选型建议；本轮没有安装外部 Skill、添加 MCP、调用旅游付费业务接口或修改应用代码。在线目录统计仅是检索时的近似快照，不代表质量或真实使用人数。

## 1. 推荐与范围

建议把 **国内单城市或相邻城市的 2–3 日旅行规划，以及用户改变条件后的局部重规划** 做成首个面向用户的协作样板。主要交付每日时间表、真实地点与导航链接、预算区间、预约提醒、雨天备选，以及每项时效信息的来源。

这个排序以「让人直观看懂 OrchMesh 的协作价值」为目标。Pi 的独立调研按个人开发成本和日常使用频率，建议先做「选题调研＋内容交付」；这个判断也合理。若目标变成最快形成低外部依赖的日常工具，应采用 Pi 的排序。旅游建议先做受限样板，再根据真实数据覆盖、成本和使用反馈决定是否做正式产品。

示例输入：

> 从上海出发去杭州玩三天，两个人，总预算 3000 元，不自驾，喜欢自然和美食，每天不要走太多。住宿还没定。

第二轮用于展示协作价值：

> 第二天下雨，同行人走累了，保留已经预约的项目，调整当天剩下的行程。

以上只是验收任务设定，没有在本轮查询该行程的实际天气、车票或住宿价格。

首版建议做到「查资料 → 形成可行行程 → 独立检查 → 按变化修订」。住宿先给区域与候选、价格区间及查询入口；没有适用的库存接口时明确标为估算或待查。机票、酒店、景点的实际下单由用户在供应商页面完成。

### 候选场景对比

下表是依据本轮资料和当前仓库能力作出的产品判断，并非市场需求量的统计结果。

| 场景 | 多智能体的实际分工 | 数据和接入难点 | 作为第一场景的判断 |
| --- | --- | --- | --- |
| 国内短途旅行 | 地点体验、交通住宿并行研究，汇总后独立检查地理、时间、预算冲突 | 地图数据入口清楚，营业/预约与住宿报价仍需补证 | **首选面向用户的样板**：容易理解，也能展示条件改变后的协作 |
| 产品/技术选型与竞品研究 | 按产品或主题并行取证，统一标准比较，独立核查 | 通用搜索和网页读取即可起步，但部分商业数据不公开 | 第二个复用场景；若只为自己高频使用，也可优先于旅游 |
| 选题研究与内容交付 | 资料收集、写作、事实检查、图文交付 | 文本交付简单，图片与发布渠道增加接入工作 | 适合后续扩展；先证明分工带来事实或交付质量提升 |

旅游适合多智能体的部分是**独立信息来源的研究与约束冲突的解决**。单点问天气、找一家餐厅、查一段路线通常用单 Agent 更合适。Anthropic 的官方实践也把宽度优先、可独立探索的研究视为适用任务，同时强调多 Agent 的 token 成本较高、强依赖任务不一定适合。[官方实践](https://www.anthropic.com/research/multi-agent-research-system)

## 2. 找到的 Skill：哪些能复用

本轮先查看 skills.sh，再实际执行 `npx --yes skills find travel`，随后读取候选的官方文档或源仓库。没有执行 `skills add`。远端 Skill 内容在这里仅作为调研资料，不是本次会话的执行指令。

| 候选 | 已核实的内容 | 采用建议 |
| --- | --- | --- |
| 高德官方 `amap-lbs-skill` | POI、周边、四种交通方式路径规划、旅游规划和地图链接；依赖 Node.js、axios、Web Service Key | **优先借鉴领域流程**，实时数据先走官方 MCP；原包的本地配置持久化和脚本调用不能直接假设适合任务级沙盒 |
| 高德官方 `amap-jsapi-skill` | 高德 JS API 地图开发、标记、路线、图层、交互 | 在确实需要嵌入网页地图时使用；首轮以地图外链交付即可 |
| 飞猪官方 FlyAI `flyai` | 官方仓库提供酒店、火车、机票、景点等查询命令，Node CLI 调用飞猪服务，README 声明可无 Key 试用并返回预订跳转链接 | **优先做国内酒店供给的下一轮实测**；当前公开使用链是 Skill＋CLI，尚未确认可直接填入 OrchMesh 的独立远程 MCP 接法 |
| `ailabs-393/ai-labs-claude-skills` 的 `travel-planner` | 收集偏好、目的地研究、逐日行程、预算和打包清单；包含 `travel_db.py` 等本地脚本约定 | 可参考需求表与交付结构；私人偏好应适配 OrchMesh 的归属与存储，不另建用户共享数据库 |
| `revfactory/harness-100` 的 `travel-planner` | 四角色协作，配套 `route-optimizer`、`budget-calculator`；使用 Claude 风格的 SendMessage、TaskCreate 与共享 `_workspace` | **只借鉴分工和检查表**；不能原样作为 OrchMesh 的 A2A 编排执行 |
| `skywain/trip-planner-skill` | 源码要求价格/营业时间附来源和查询日期，支持天气等变化后的局部重排，生成页面与 KML | 可参考证据与修订规则；小样本社区项目，未运行其脚本，不能把 README 承诺当验收结果 |
| PriceWin `pricewin-hotel-search` | 纯文档 Skill，依赖其托管 Streamable HTTP MCP；源码明确后端闭源，搜索后异步轮询 | 作为酒店报价的实验候选；先做中国城市覆盖、税费口径和日期匹配验收，不作为首版唯一数据来源 |

一手来源：

- [高德官方 Skill 功能、依赖与 ZIP 下载](https://lbs.amap.com/api/skill/ready-to-use/summary)
- [FlyAI 官方仓库 README](https://github.com/alibaba-flyai/flyai-skill/blob/7a05a82fa0bda1c92e86230b07d375ed56ea90cb/README.md)、[Skill 源文件](https://github.com/alibaba-flyai/flyai-skill/blob/7a05a82fa0bda1c92e86230b07d375ed56ea90cb/skills/flyai/SKILL.md)
- [ailabs travel-planner 源文件](https://github.com/ailabs-393/ai-labs-claude-skills/blob/main/packages/skills/travel-planner/SKILL.md)
- [harness-100 travel-planner 源文件](https://github.com/revfactory/harness-100/blob/main/en/76-travel-planner/.claude/skills/travel-planner/skill.md)
- [skywain trip-planner 源文件](https://github.com/skywain/trip-planner-skill/blob/main/SKILL.md)
- [PriceWin hotel-search 源文件](https://github.com/Price-Win/pricewin-skills-hub/blob/main/skills/pricewin-hotel-search/SKILL.md)

### 热度与来源复核

- 飞猪 FlyAI 仓库本轮返回 1285 stars、MIT，最后推送 2026-11-02；官方来源比单独目录排名更有参考价值。其 skills.sh 页面本轮未成功读取，不编造安装量。[仓库元数据](https://api.github.com/repos/alibaba-flyai/flyai-skill)
- ailabs 的旅行 Skill 在检索时约 4.1K installs；其仓库 GitHub API 返回 463 stars、MIT，最后代码推送日期为 2025-11-11。可作结构参考，时效数据仍需工具取得。[目录](https://skills.sh/ailabs-393/ai-labs-claude-skills/travel-planner)、[仓库元数据](https://api.github.com/repos/ailabs-393/ai-labs-claude-skills)
- harness-100 仓库有 1318 stars，但旅行 Skill 目录显示约 17 installs，不能据仓库热度推断该场景已经充分验证。[目录](https://skills.sh/revfactory/harness-100/travel-planner)、[仓库元数据](https://api.github.com/repos/revfactory/harness-100)
- PriceWin 的 hotel-deal-finder 检索显示约 19.5K installs，但仓库 API 只返回 2 stars。该 Skill 是本地浏览器脚本方案，与依赖托管 MCP 的 hotel-search 不同；本轮没有测试其抓取效果。[仓库元数据](https://api.github.com/repos/Price-Win/pricewin-skills-hub)、[hotel-deal-finder 源文件](https://github.com/Price-Win/pricewin-skills-hub/blob/main/skills/pricewin-hotel-deal-finder/SKILL.md)
- skywain 仓库返回 48 stars，应视作待验证参考，而非成熟供应商。[仓库元数据](https://api.github.com/repos/skywain/trip-planner-skill)
- `lijigang/ljg-skills@ljg-travel` 仍出现在 CLI 搜索中，但读取默认分支的该路径返回 404，当前 `skills/` 列表也没有此目录；本轮不把它列为可直接安装的推荐项。[当前目录](https://github.com/lijigang/ljg-skills/tree/master/skills)

Skill 负责方法、输入和输出约定；真实天气、地点、耗时、报价需要 MCP 或 API。装一个旅行 Skill 不等于接通了旅行数据。

若随后决定试用 FlyAI，可参考官方安装命令；这只是本机编码代理的安装方式，**不代表已经导入 OrchMesh 的技能目录或任务沙盒**：

```bash
npx skills add alibaba-flyai/flyai-skill --skill flyai
npm install -g @fly-ai/flyai-cli
```

本轮没有运行这两条安装命令。OrchMesh 内应按现有私有草稿、文件包检查、试运行和发布流程接入经适配的 Skill；需要 CLI 时，应在获准的任务沙盒中准备固定依赖，不能让 Agent 使用宿主 Shell。[本地 Skill 契约](../api/skill-catalog.md)

## 3. MCP 与搜索组合

旅游专用服务的详细地址、鉴权、价格与适配结论见 [旅游 MCP 调研附录](travel-mcp-landscape-20261105.md)。建议按下列顺序试接，而不是同时启用大量重复工具。

1. **基础组合：高德官方 MCP + 一个能返回来源的搜索入口。** 地点、路线与天气走高德；景区营业、预约、临时公告和用户偏好研究走搜索及原网页。
2. **需要跨城交通后：增加飞常准官方 Tripmatch。** 先验证真实日期的铁路/航班查询、费用和适用范围。
3. **需要住宿实时报价后：优先实测 FlyAI，再评估其他酒店源。** FlyAI 的官方酒店参数含入住/离店日期，但源码文档中的示例价格不是本次真实报价；酒店 POI、酒店候选与某日某房型可订报价须分别表达。CLI 适配也需要单独的沙盒与依赖验收。
4. 国际路线再评估 Google Maps、Kiwi、Amadeus Discover；国内首版不需要为这些服务提前扩展 OAuth 或引入另一套运行框架。

### 通用搜索与网页读取候选

| 来源 | 官方核实的接法 | 对当前 OrchMesh 的意义 |
| --- | --- | --- |
| Pi 已配置的 DeepSeek Web Search | 用户已说明在 Pi 中配置；独立 Pi 本轮负责实际搜索验证 | 可帮助本次调研；配置不会自动进入 OrchMesh。仓库已有独立的 `ORCHMESH_SEARCH_*` 配置入口，需另行验证应用接入 |
| Exa 官方 MCP | `https://mcp.exa.ai/mcp`；限流无 Key 体验，或 `x-api-key` 请求头；有 search 与 fetch | **适合做低接入成本对照实验**，中文旅游召回与国内可达性仍待实测 |
| Tavily 官方 MCP | 远程 HTTP；文档提供 `?tavilyApiKey=<KEY>` 接法，也有 OAuth | 可用 API Key 模式匹配当前平台；不要选择尚未实现的 OAuth 路径 |
| Firecrawl 官方 MCP | `https://mcp.firecrawl.dev/v2/mcp` + Bearer API Key；另有 OAuth 地址 | 当官方网页正文难以读取时补充；首版不必与多个搜索服务一起全量开启 |

来源：[Exa 官方文档](https://exa.ai/docs/get-started/exa-mcp)、[Tavily 官方文档](https://docs.tavily.com/documentation/mcp)、[Firecrawl 官方文档](https://docs.firecrawl.dev/mcp-server)。这些是文档兼容性判断，未在 OrchMesh 中连接测试；无 Key 额度不等于生产免费或有服务保证。

Google 官方还直接给出了 `travel-concierge` 的 Skill 示例，说明如何用真实地点、天气、路线工具支持旅行规划；可参考其流程，无须移植 ADK。[Google 官方示例](https://developers.google.com/maps/architecture/grounding-with-maps-mcp)

### 成本会影响场景排序

高德公开表把非商业目的免费配额与技术服务许可用户分开，技术服务许可基础版列价 **5 万元/年**，另有按调用量购买的服务。这个价目不能直接推断成 OrchMesh 某次 MCP 调用的价格，也不能在未确认用途时断言本项目必须购买；但足以说明「个人能免费试」不能作为商业化成本依据。若目标是尽快低成本对外运营，先确认地图供应商的实际许可路径，再决定是否让旅游成为正式首发。[高德官方价格与许可说明](https://lbs.amap.com/upgrade)

跨城交通的公开单价较明确：飞常准 Tripmatch 的火车余票、票价查询、空铁中转各列 ¥0.25/次，新账号列有 ¥50 试用额度。实际任务会调用多少次仍要跑样本测量，不预先估算完整行程的成本。[飞常准官方文档](https://ai.variflight.com/docs/tripmatch)

## 4. 推荐的协作结构

先做 **1 个总规划师 + 3 个专长 Agent**。总规划师持有需求与最终方案，两个研究 Agent 并行取证，校验员在草案形成后检查；预算算术交给确定性计算，不为简单加法单独引入一个 Agent。

| 角色 | 输入与责任 | 应返回的成果 |
| --- | --- | --- |
| 旅行总规划师 | 澄清必要信息、固定预算与节奏、分工、整合、处理冲突、回答用户 | 完整行程、权衡说明、修订记录 |
| 城市体验研究员 | 景点/餐饮候选、兴趣匹配、营业和预约、晴雨替换、步行强度 | 有来源的地点候选、限制、可替换项目 |
| 交通住宿研究员 | 用户已知到达/离开时刻、跨城交通、住宿区域与候选、报价证据 | 到离约束、路线耗时、住宿建议、成本范围 |
| 行程校验员 | 读取需求、证据与总规划师草案；独立检查有问题的关键事实 | 时间重叠、闭馆/预约冲突、步行或交通超限、预算超限及修正建议 |

```mermaid
flowchart TD
  U[用户需求与必要追问] --> P[总规划师分工]
  P --> A[城市体验研究]
  P --> B[交通住宿研究]
  A --> S[总规划师形成草案]
  B --> S
  S --> V[独立可行性检查]
  V --> R[总规划师修订并交付]
  R --> O[每日行程 / 预算 / 地图链接 / 备选]
```

这里的节点表示工作阶段；分工与收集复用已有 `start_agent_task`、`wait_for_tasks`、`get_task_result`。不把图另做成一套 workflow 引擎，不移植 Claude Code 的 TaskCreate/SendMessage，也不引入第二个 agent loop。[现有架构](../architecture/agent-platform-v1.md)

首轮在产品和提示词中采用该分工，但**当前没有按 Agent 配置 MCP 权限的功能**。仓库 `task_mcps()` 按用户取全部已启用 MCP，`engine.py` 在每个任务准备阶段加载。因此职责描述只是分工，不是工具隔离保证；需保留这种现有语义。若未来有明确的隔离需求，再单独设计权限能力。[当前能力契约](../api/chat-capabilities.md)、[实现](../../apps/server/src/orchmesh/platform/mcp.py)、[任务准备](https://github.com/ABClize/OrchMesh/blob/87f6d01/apps/server/src/orchmesh/platform/engine.py)

### 协作输入与证据约定

各研究任务只接收与其相关的约束和成果引用，不复制所有聊天、其他研究员的完整历史。成果至少包含：

```json
{
  "subject": "某个地点、交通方案或报价",
  "value": "核实到的事实或候选建议",
  "source_url": "原始网页或数据来源",
  "provider": "工具供应商或网站",
  "checked_at": "带时区的查询时刻",
  "valid_for": "适用的日期、人数、房型或路线条件",
  "status": "verified | estimated | unknown",
  "constraints": [],
  "reason": "采用该候选的原因"
}
```

这是拟定的交付格式，不代表外部 MCP 原生返回该结构。地图工具给的数据不自动证明场馆官网的特殊闭馆安排；一个 reviewer 重复赞同原结果也不等于二次核验。关键事实存在冲突时记录来源差异，查不到就标为待核实。

## 5. 用户实际得到什么

一份主方案即可，分工细节通过已有协作观察入口查看：

- 每日时间表：活动、停留、相邻路段耗时、休息和用餐；保留合理交通缓冲。
- 每个地点的地图或导航链接，来源于实际返回的地点信息。
- 预算明细：区分每人/全团、每晚/全程、准确查询/估算区间、是否含往返交通。
- 需要预约和未验证事项清单；不把推荐写成已经预订。
- 雨天或体力不足备选，并说明哪些已预约的固定项目必须保留。
- 用户改变条件后给出新版本及变更说明，只重查受影响事实；跨请求复用旧方案时显式传入本人可访问的成果，不能依赖跨根任务读取协作记录。

先用现有 Markdown/HTML 成果与外链交付；地图展示有明确需求后再接 JS API。方案数据可先保存为有归属的 JSON 成果快照，不急于新增「旅行订单」或「行程管理」业务表。[成果与任务边界](../architecture/agent-platform-v1.md)、[观察能力](../api/multi-agent-observation.md)

## 6. 以三个可验收阶段落地

### 阶段 A：接通数据，验证最小闭环

- 在明确的测试账号中连接高德与一个搜索入口；先用内置连接测试读取工具列表，再跑真实查询。
- 选一个熟悉的城市，验证真实 POI、三段路线、可查询日期的天气、一个官网预约/营业信息。
- 先让一个 Agent 输出完整行程，形成质量、耗时与 token 基线；没有实时酒店价也可以完成此阶段。
- 明确记录配额、实际请求费用、中文召回、连接超时与返回格式，避免在选型时凭空承诺单次成本。

### 阶段 B：把协作做成可复用样板

- 按现有平台流程创建/试运行/发布专长 Agent 和适配后的 Skill；先在测试范围验收。
- 跑两项并行研究、草案、独立校验、最终修订；用户只需发一条旅行需求。
- 形成固定格式的行程和证据成果。复用 DBOS、DSH、A2A 与现有任务观察，不新增调度或恢复系统。
- 对同一组需求比较单 Agent 与协作结果，记录事实错误、约束遗漏、总耗时、token、用户修改轮数。协作应证明可观察的收益，不能只增加角色和文本。

### 阶段 C：展示条件改变后的协作

- 覆盖下雨、错过交通、预算变少、体力下降四种变化，保持已确定的项目和原始需求。
- 先增补确实需要的交通数据源，再判断实时住宿报价是否值得接入。
- 把同一套「并行取证 → 合成 → 检查 → 修订」复用于技术选型/竞品研究，作为第二个场景。

### 第一批验收样例与判据

准备 8 个样例：普通三日游、老人/儿童慢节奏、明确不自驾、必须预约场馆、连续降雨、预算下调、交通到达变更、外部工具失败。以上是计划中的验收，本轮尚未执行。

验收重点：关键时效事实都有来源或明确缺失标记；没有过期日期、时间重叠或明显不可行换乘；人数与费用口径一致；能在失败时交付可解释的部分方案；改计划保留固定项目。与单 Agent 基线同场比较后，再根据真实质量和成本决定何时默认开启协作。

## 7. 本轮证据边界

- 当前平台适配边界由本机源码和契约核查；没有仅依赖历史记忆。
- 外部 Skills 已检索并读取上述候选源文件/官方文档，未安装、运行或完成安全验收。
- MCP 的协议、鉴权、功能与公开价格按官方资料核实；尚未在 OrchMesh 实连业务查询，不把「协议匹配」写成「接入已成功」。
- Pi 的独立研究与 DeepSeek 搜索执行结果见 [Pi 调研附录](multi-agent-scenarios-pi-20261105.md)；旅游专用 MCP 见 [MCP 附录](travel-mcp-landscape-20261105.md)。
