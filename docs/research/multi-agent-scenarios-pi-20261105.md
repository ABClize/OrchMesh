# OrchMesh 首场景选型：独立补盲调研（2026-11-05）

## 结论先行
- **首做「选题调研＋内容交付」；第二「产品／竞品研究」；旅游作为受限试点，不先做全链路预订。**这是个人开发成本与当前平台边界下的判断，不是市场需求验证结果。
- 旅游并非完全没有国内供给：找到飞猪官方 **FlyAI Skill＋CLI**，覆盖国内酒店、火车、机票与景点查询，是本轮最值得后续实测的发现。[S1][S2]
- 但「有官方 Skill」不等于「OrchMesh 已可直接接入远程 MCP」；没有验证其独立 MCP 地址、签名鉴权、额度、商业许可与实际库存。
- 若坚持旅游优先，限定为「单城市 2–3 日、已订交通酒店、用户触发的途中局部重规划」，避免把拿不到的库存包装成能力。

## 证据与操作边界
- 已读本地 `docs/api/chat-capabilities.md`：支持远程 Streamable HTTP／legacy SSE；不支持 stdio／MCP OAuth；用户启用连接在每个任务启动时自动加载。
- 因而不能声称各 Agent 有独立工具权限；角色提示词、Skill 元数据中的隔离字段均不构成平台强制隔离。
- 仅检索、读取网页和 GitHub 文档／源码；未安装插件、注册、改配置、跑业务服务、发布、联系第三方或开子代理。
- **未实连任何旅游业务 MCP／酒店／火车票 API**，也未完成订购；下文「可用候选」指有一手实现与合理适配路径，不代表已验收可用。
- 网页原文与源码读取成功不同于业务接口成功；所有示例价格、示例车次和估算预算均不视为真实库存。

## 三个场景对照（定性工程判断，非实测评分）
| 场景 | 多智能体可见价值 | 个人开发主要障碍 | 首版交付与排序 |
| --- | --- | --- | --- |
| 选题调研＋内容交付 | 独立检索、反证、编辑与引用审查，产物可以逐项验收 | 搜索质量、版权、引文与正文一致性 | 证据表＋选题取舍＋稿件，首选；不含自动发布 |
| 产品／竞品研究 | 按竞争者并行搜集，再统一维度、核对差异 | 定价地区差异、登录墙、更新频率，不能凭网页推断私有经营指标 | 带日期／地区／版本的比较矩阵，第二；适合共用研究底座 |
| 国内 2–3 日短途旅游 | 偏好探索、时间空间约束检查、异常后的局部修订 | 房态／余票／闭园预约时效，账号与实时位置，错误现实成本高 | 先做咨询与重规划，第三；不承诺库存、支付与退改 |
- 内容与竞品研究的共同优势：可以直接利用 A2A 主／子任务及 `start_agent_task`、`wait_for_tasks`、`get_task_result`，无须先解决交易供应链接入。
- 旅游吸引力更直观，但一次「搜索→拼行程」不必然需要多 Agent；若只显示多个角色名，价值很容易退化为串行提示词包装。

## 国内工具与 Skill：找到什么、缺什么
| 候选与证据 | 一手已确认 | OrchMesh 适配与未确认项 |
| --- | --- | --- |
| 飞猪 FlyAI [S1][S2] | 官网指向 `alibaba-flyai/flyai-skill`；官方 README／Skill 有酒店、火车、机票、POI 命令，文档称基础试用不需 API Key | 当前公开使用链为 Skill→Node CLI→飞猪 MCP；未证明可把 CLI 当远程 MCP 地址，也未确认 OrchMesh 可执行其 Bash／Node 依赖 |
| 社区 `drfccv/mcp-server-12306` [S3][S4] | 提供余票／票价／换乘查询，文档有 Streamable HTTP `/mcp`，无需 stdio 才能运行 | 协议形态适配，但需另行获准部署、加鉴权与实测；不是铁路官方发布的 MCP，也不是获授权的稳定开放 API |
| 小红书 `xpzouying/xiaohongshu-mcp` [S5] | README 有搜索、笔记详情、登录、发布和互动工具；支持 HTTP `/mcp`，示例标明 `streamableHttp` | 可作为自托管候选，必须登录、维护浏览器／Cookie；不可把本机 localhost 当成 OrchMesh 可达的远程地址 |
| 中文 `travel-agent-skill` [S6] | 中文需求澄清、预算、行程、HTML 攻略模板；实际依赖 `WebSearch`／`AskUserQuestion` | 可借鉴流程，不能直接照搬工具名；没有独立酒店／车票数据供应，Skill 不会自动创造实时数据能力 |
| 和风天气官方 API [S7] | 经纬度逐小时预报、降水概率等字段，文档说明 JWT／API Host 与署名字段 | 是 REST 数据 API，不是此次已确认的远程 MCP；后续需受控封装，不能直接把 REST URL 填入 MCP 表单 |

### 酒店：有官方查询入口，不等于已拿到可订房态
- FlyAI `search-hotel` 明确支持目的地、入住／离店日期、星级、床型、附近 POI、每晚价格上限。[S2]
- 返回示例包含 `name`、`price`、经纬度、`detailUrl` 等；官方 Skill 要求展示预订链接和平台提示。[S2]
- **示例中的 ¥618 是文档样例，不是此次查询结果**；该示例未给出完整房型库存、含税规则、取消条款、入住人数和锁价保障。
- 官网与 README 的「实时库存／可预订」是供应方能力声明；需后续对明确日期、人数、房型做业务查询，再人工打开链接核对总价和退改，才可验收。
- 酒店搜索的「起价」不能直接成为全程预算；没有按晚、按房、按人数和费用口径复核时必须标为估算。
- 携程官方开放平台此次只能读取到联盟推广、拉客下单、分成结算等内容，未取得库存 API 合同；不能据此断言个人可直接接入酒店实时房态。[S8]
- 搜索出现的 CSDN「item_get_hotel／个人注册后开通」及 OTA 代理营销文章未追到官方合同，**不纳入已确认能力**。

### 国内交通：查询、库存、运行状态是三回事
- 12306 官方帮助原文：互联网预售期为 **15 天（含当日）**、分地区错时售票，且可能临时调整；超预售期不能将空结果解释为售罄。[S9]
- 社区 MCP 源码访问 `kyfw.12306.cn` 的 `leftTicket/queryI`、票价与换乘等网页接口，证明其数据路径不是纯 mock，但不证明官方授权、稳定性或当前可用性。[S4]
- 该项目 README 同时写 MIT 和「严禁任何商业用途」免责声明，授权表述冲突应澄清；源码还有 `verify=False`，生产前须审查 TLS 与错误处理。[S3][S4]
- FlyAI 官方文档另有 `search-train` 的日期、站点、席别、价格及排序参数；可优先作为正规供给候选，仍未实测余票语义与跳转结果。[S1]
- 列车时刻／余票不等于晚点运行状态；高德 POI／路线不等于城际可售车票；航空实际运行与票价核验交由其他研究员，本文不重复背书。
- 首版最稳妥做法：用户给定已订往返车次／酒店，平台只围绕不可改时间窗安排市内行程；查票失败可输出官方查询入口，不生成「有票」结论。

## 小红书内容与官方事实必须分层
- 小红书适合发现风格、拍照点、口味、近期排队体验和候选地点；点赞／收藏、作者表述都不是开放时间、预约资格、票价和安全状态的官方证明。
- 每条事实建议带 `source_url / source_type / published_at / retrieved_at / effective_date / status`，明确「个人体验／官方公告／平台报价／估算」。
- 景区／博物馆预约与闭园查经营主体官网／官方公告；交通规则查运营方；天气查预报；库存查供应方。找不到原文就标「待确认」，不让多 Agent 投票消除不确定性。
- 小红书 MCP 是社区浏览器自动化实现，源码许可证不等于平台数据授权；还需要用户账号、Cookie 托管、风控、采集条款与内容版权评估。[S5]
- 更关键：该 MCP 同时暴露发布、评论和删除 Cookie 等工具；在用户启用连接会自动加载的现状下，**不能靠“研究 Agent 只读”提示词防止越权**。
- 旅游与内容首版均不宜直接启用此混合读写服务；后续应选择真正只读的服务面。此次未做适配，未登录或采集任何小红书笔记。
- 小红书官方开放平台原文未取到：页面依赖 JavaScript，配置的 DeepSeek fetch 回退返回 404；因此不声称官方提供或禁止通用笔记搜索 API。

## 开源 multi-agent 案例：可复用编排，不可借用库存承诺
- **Datawhale Hello-Agents 第 13 章**：源码建立景点、天气、酒店、规划四个 `SimpleAgent`，然后依次 `.run()`，是可读的中文教学多角色案例。[S10]
- 酒店 Agent 实际使用高德 `maps_text_search`，规划 Prompt 还包含酒店价格与预算样例；能借鉴角色与结构化产物，不能据此宣称已接酒店可售库存。
- **Yangjon1/trip_agent**：当前生效源码是 LangGraph 景点检索后 fan-out 天气／酒店／餐饮，再汇合生成计划；旧 agents 目录 README 明确未使用。[S11]
- 其 `_hotel_price()` 固定返回 300／600／1000，市内交通固定 30／80／200；酒店来自 POI，其他费用也有估算，源码直接说明它不是实时报价产品。[S11]
- 两例都没有在本轮证据中证明「途中事件触发→冻结已订段→仅修复受影响段→用户确认」的完整生产流程；不把 demo 当上线可行性证明。

## 途中局部重规划：旅游里更有说服力的多 Agent 用法
- 示例只是待测用例：14:00 下雨、室外项目取消，17:30 已预约项目和 20:00 已订返程不可动；位置由用户主动提供，不预设后台定位或主动推送能力。
- 主 Agent 冻结已完成／已付费／预约锚点；子任务 A 查雨时段与室内候选，B 查路程和时间窗，C 独立检查预约规则、预算与信息冲突。
- 父任务使用已有三组任务工具收集结果，只提交「受影响区间的替换段＋差异＋证据＋不可确认项」，用户确认后再形成新版行程；不改订单、不付款、不自动退票。
- 子任务可以并行，但要限轮次／时长；多角色都看到同一 MCP 时，不能将角色分工作为安全边界。
- 要证明多 Agent 价值，和「单 Agent＋相同工具／信息预算」对比：硬约束违例率、无依据事实数、无关行程改动数、用户采纳率、端到端延迟与成本。
- 天气实时性、景区关闭公告、预约可用性不足时应返回候选和核实步骤；绝不能因多个 Agent 一致就声称可入园。

## 最小落地顺序与决策闸门
1. 先交付研究内容闭环：澄清目标→并行证据任务→反证审查→引用稿件；产物固定 Skill 版本，保留每项来源与未知项，不自动发布。
2. 在同底座增加竞品研究 Skill：按官网文档／价格页／变更记录整理矩阵，拒绝编造用户量、收入和未公开指标。
3. 旅游先做人工给定已订段的单城试点；允许估算但显式标识，未接库存时不输出「可订」徽章。
4. 后续经用户另行授权再测 FlyAI：CLI 运行依赖、实际查询、无 Key 范围、独立远程 MCP 地址、静态头／签名机制、额度与许可；有 OAuth 或动态签名需求则不能假设现有 MCP 表单可直接满足。
5. 仅当日期化酒店／车票结果可核查、工具服务面只读、降级提示可验收且局部修复优于单 Agent，才将旅游提升为首发方向。

## DeepSeek 搜索记录（已停止继续搜索）
- 实际调用 `web_search` 共 4 批、**10 个定向查询**；工具每批均返回 `Providers used: deepseek` 或 `Provider: deepseek`，搜索成功；其中一个携程站内词无结果。
- 批 1：`中国 酒店 开放平台 API 携程 同程 实时 房态 价格 合作 接入 官方`；`12306 官方 API 开放平台 MCP 火车票 查询 中国 github`；`国内 中文 旅游 agent skill 旅行规划 MCP Github`。
- 批 2：`飞猪 flyai github 官方 MCP Streamable HTTP 酒店`；`site.open.ctrip.com 酒店 API 合作 接入`；`小红书 开放平台 搜索 笔记 API xiaohongshu mcp github login`。
- 批 3：`site:github.com flyai fly-ai SKILL.md open.fly.ai`；`site:open.ctrip.com 酒店 分销 联盟 合作`（无结果）；`site:dev.qweather.com MCP server 旅游 天气 streamable http`。
- 批 4：`site:12306.cn 预售期 15天 起售时间`。检索之后用 `gh api` 读取作者仓库，以网页原文／源码复核；未读取、打印或修改本地密钥与配置，未更换凭据。

## 一手证据索引（仓库关键证据固定本轮 commit）
- [S1] [FlyAI 官网](https://open.fly.ai/)；[官方仓库 README](https://github.com/alibaba-flyai/flyai-skill/blob/7a05a82fa0bda1c92e86230b07d375ed56ea90cb/README.md)：官网安装命令和仓库对应，实际获取原文。
- [S2] [官方 Skill](https://github.com/alibaba-flyai/flyai-skill/blob/7a05a82fa0bda1c92e86230b07d375ed56ea90cb/skills/flyai/SKILL.md)；[酒店参数与示例](https://github.com/alibaba-flyai/flyai-skill/blob/7a05a82fa0bda1c92e86230b07d375ed56ea90cb/skills/flyai/references/search-hotel.md)。
- [S3] [12306 社区 MCP README](https://github.com/drfccv/mcp-server-12306/blob/413e3cb04fb3b1c365b5db50ba5a194f32cbb353/README.md)：传输、工具及非商业免责声明。
- [S4] [票务源码](https://github.com/drfccv/mcp-server-12306/blob/413e3cb04fb3b1c365b5db50ba5a194f32cbb353/src/mcp_12306/services/ticket_service.py)：接口常量与 `verify=False`。
- [S5] [小红书社区 MCP README](https://github.com/xpzouying/xiaohongshu-mcp/blob/539d296f5623ab1a359065d8dc74dccfb237b05a/README.md)：登录、HTTP MCP 与读写工具列表；[官方平台](https://open.xiaohongshu.com/)原文抓取失败。
- [S6] [中文旅行 Skill 原文](https://github.com/davepoon/buildwithclaude/blob/82ce2112b080810c6b72939201d6a53876116e12/plugins/travel-agent-skill/skills/travel-agent-skill/SKILL.md)：流程、外部工具依赖和时效局限。
- [S7] [和风逐小时预报官方文档](https://dev.qweather.com/en/docs/api/weather/weather-hourly-forecast/)：完整原文已取，未调用天气 API。
- [S8] [携程官方开放平台](https://open.ctrip.com/)：只取到推广分成说明，未取到实时库存 API 文档。
- [S9] [12306 官方预售期问答](https://help.12306.cn/cms/answer/h5/001531826595438842083440b580b2e0)：完整原文已取，非仅搜索摘要。
- [S10] [Hello-Agents 旅行规划源码](https://github.com/datawhalechina/hello-agents/blob/36f583c233ea5cee4537ef93455702b55053af18/code/chapter13/helloagents-trip-planner/backend/app/agents/trip_planner_agent.py)：四 Agent、串行调用、POI 酒店与预算样例。
- [S11] [trip_agent 图与预算源码](https://github.com/Yangjon1/trip_agent/blob/3fc9a26de0c96889946c4cb8d6019834f026d28e/backend/app/services/trip_graph.py)；[README](https://github.com/Yangjon1/trip_agent/blob/3fc9a26de0c96889946c4cb8d6019834f026d28e/README.md)：实际节点与固定估算。
