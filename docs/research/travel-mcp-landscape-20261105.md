# 旅游 MCP 选型核查：国内旅行优先

核查日期：2026-11-05。范围：7 个候选、官方产品文档及项目作者仓库。
本次只读取公开资料与本地接入文档；未注册、安装、充值、读取真实凭据或连接配置，也未执行 MCP 握手和业务调用。
下文“可接入”指文档中的协议和鉴权与平台匹配，不代表已经通过 OrchMesh 实连验收。

## 建议先选的组合

**首选：高德官方 MCP + 飞常准官方 Tripmatch MCP，做国内 2–4 天行程的方案比较与可行性核验。**
高德负责景点、餐饮和住宿区域的地点检索、天气、每日交通与地图交付；Tripmatch 补齐跨城机票、火车余票和空铁中转。
先把产物定义为带来源和查询时间的可执行行程、交通备选及预算估算；付款和出票由用户在正式渠道完成。
如暂不申请飞常准账号，第一版可缩为“城市内周末游”，只接高德；跨城价格标明待核验，仍可展示多智能体协作。

| 候选 | 来源归属 | 国内旅行价值 | 与当前平台匹配度 | 首版位置 |
| --- | --- | --- | --- | --- |
| 高德地图 MCP / Skills | 高德官方 | POI、路线、天气、专属地图 | 远程 HTTP 匹配；Skill 另需运行环境核验 | 地图主源 |
| 百度地图 MCP | 百度官方 | POI 详情、路线、天气、马克地图 | 远程 HTTP / 旧 SSE 匹配 | 地图备选，先不与高德全量重复接入 |
| 12306-mcp | Joooook 社区项目，非国铁官方 | 直达/中转余票、车站和经停信息 | 自托管 HTTP 后匹配；npx/stdio 不能直接填入平台 | 第二阶段备选 |
| 飞常准 / VariFlight MCP | 飞常准官方，多套入口 | 国内航班票价、动态、火车余票、空铁中转 | API key + 远程 HTTP 匹配 | Tripmatch 为跨城主源 |
| 航旅纵横 | 产品与企业能力官方；公开 MCP 未核实 | 官方有航班数据、行程与订票产品 | 未确认公开 MCP 地址、协议和凭据路径 | 暂不列入可接清单 |
| Kiwi.com Flight Search | Kiwi 官方、Alpic 合作托管 | 国际机票补充；国内覆盖未证明 | 官方 HTTP 配置与平台方向匹配，待实连 | 出境版本再选 |
| Amadeus Discover MCP | Amadeus 官方 | 目的地与活动推荐，国内供给未核实 | HTTP 匹配；2 小时 OAuth token 刷新不匹配现有自动化能力 | 暂缓 |

## OrchMesh 的实际边界

本地依据：[聊天指定技能与 MCP](../api/chat-capabilities.md)。
平台支持远程 Streamable HTTP、旧 HTTP+SSE、Bearer token 和自定义 headers；不支持本地 stdio、宿主命令或 OAuth 登录/自动续期。
“测试连接”只发现工具，不调用业务工具；任务启动时自动加载该用户已启用的连接。
因此首版无需把地图 npm 包或 stdio 桥接器塞入聊天容器；优先直接连接供应商远程地址。
Skill 与 MCP 是两层：Skill 规定调研步骤、协作输出和核验标准，MCP 提供实时数据；安装 Skill 不等于自动拥有地图或订票权限。

## 1. 高德官方 MCP 与官方 Skills

- 能力：地点搜索/详情、地理编码、步行/骑行/驾车/公交路线、距离、天气；可输出专属地图、导航和打车唤端链接。[官方能力表](https://lbs.amap.com/api/mcp-server/summary)
- 接入：当前官方推荐 Streamable HTTP，地址为 `https://mcp.amap.com/mcp?key=<WEB_SERVICE_KEY>`；同时提供 Node.js I/O。当前快速接入页未列旧 SSE，不把历史 `/sse` 示例当作已确认的当前首选。[快速接入](https://lbs.amap.com/api/mcp-server/gettingstarted)
- 门槛：申请开发者账号、创建应用并选择“Web 服务”Key。[创建应用和 Key](https://lbs.amap.com/api/mcp-server/create-project-and-key)
- 费用：基础服务有账号级月配额及 QPS；个人认证表中基础 LBS 为 15 万次/月，基础搜索和天气各 5,000 次/月。基础搜索标价 30 元/万次。这是底层基础服务价格，不能推导为“一次 MCP 调用固定多少钱”。[基础服务计费](https://lbs.amap.com/pages/base_service_price)
- 使用门槛：官方配额表区分非商业目的免费配额与技术服务许可用户；许可公开套餐为基础版 5 万元/年、高级版 10 万元/年。不能在未确认用途时直接认定本项目必须购买，应先按实际用途确认适用许可。[服务升级](https://lbs.amap.com/upgrade)
- 预订边界：导航、打车、专属地图工具返回唤端链接；“可在 App 订票”不等于 MCP 完成下单、付款或出票。[官方输入输出](https://lbs.amap.com/api/mcp-server/summary)
- 选型：国内地图主源，首版只需其查询与路线能力；专属地图可作为交付增强。

高德确有官方 Skill，不只是社区同名包：`amap-lbs-skill` 覆盖 POI、路线、旅游规划和地图链接，`amap-jsapi-skill` 面向前端地图开发。
官方页面提供 ClawHub 链接和 ZIP；LBS Skill 依赖 Node.js、axios、`AMAP_WEBSERVICE_KEY`，JSAPI Skill 另有 Web Key 与安全密钥要求。
其旅游规划脚本会搜索兴趣点并顺序算路，适合作为参考；尚未检查 ZIP 内容、许可证、OrchMesh 技能包格式及沙箱依赖，不能宣称可直接导入运行。
首版建议自建简短的旅行协作 Skill，直接调用已接好的 MCP；如需复用官方包，再独立做内容和运行环境验收。[官方 Skills 文档与下载入口](https://lbs.amap.com/api/skill/ready-to-use/summary)

## 2. 百度地图官方 MCP

- 能力：地点检索和详情（部分 POI 有评分、营业时间等）、批量距离/耗时、四类路线、天气、坐标转换、马克地图及 App 调起。[功能介绍](https://lbsyun.baidu.com/docs/ai?title=mcpserver%2Fintroduction)
- 接入：Streamable HTTP 为 `https://mcp.map.baidu.com/mcp?ak=<AK>`；旧 SSE 为 `https://mcp.map.baidu.com/sse?ak=<AK>`；也有 Python/Node.js stdio，但本项目应选远程方式。[快速开始](https://lbsyun.baidu.com/docs/ai?title=mcpserver%2Fquickstart)
- 门槛：注册百度地图开发者账号并创建服务器端 AK；无须依赖 OrchMesh OAuth。[官方配置](https://lbsyun.baidu.com/docs/ai?title=mcpserver%2Fquickstart)
- 费用：非商业用途可申请一定免费配额，商业用途须付费授权；配额购买与商用许可不是一回事。本轮未找到可直接套用的 MCP 专项单价，按控制台服务配额确认。[服务条款第 2.3 条](https://lbsyun.baidu.com/docs/pcsa?title=law%2Fopen%2Flaw)、[配额 FAQ](https://lbsyun.baidu.com/index.php?title=%E6%A8%A1%E6%9D%BF%3AFAQ-quota)
- 预订边界：马克地图和调起工具帮助交付地图、进入 App；公开工具表不能证明 MCP 可购买景区门票、酒店或车票。
- 选型：高德的替代项；百度地点详情和批量算路值得单独对照验收。首版先选一家，避免重复查点、坐标混用和工具选择负担。

## 3. 12306 社区 MCP：Joooook/12306-mcp

- 归属：这是作者维护的 MIT 社区项目，**不是中国铁路 12306 官方发布或承诺 SLA 的 MCP**。README 明确定位为学习用途的购票信息搜索服务器。[作者仓库](https://github.com/Joooook/12306-mcp)
- 能力：查询/筛选车票、经停站、中转；当前源码的中转工具注明仅前十条，不应描述为穷尽全国最优中转。[README](https://github.com/Joooook/12306-mcp)、[工具源码](https://github.com/Joooook/12306-mcp/blob/main/src/index.ts)
- 传输：支持默认 stdio，也可用 `--port` 启动 HTTP；源码调用 `startSseAndStreamableHttpMcpServer`，声明同时提供 SSE / Streamable HTTP。[启动源码](https://github.com/Joooook/12306-mcp/blob/main/src/index.ts)
- 平台适配：需要先把服务作为独立、可达的 HTTP 服务部署，再把其地址加入 OrchMesh；不能直接使用 README 的 `npx` 命令配置。
- 鉴权/费用：README 未要求 12306 账号或付费 API key；开源许可不等于上游免费商用授权、稳定接口或免费托管。部署成本与入口鉴权由部署者承担。
- 上游风险：代码请求 `kyfw.12306.cn`、`search.12306.cn` 的查询接口并解析返回；返回结构、访问控制、日期窗口和限流可能影响查询，不能替代铁路官方最终余票结果。[数据访问源码](https://github.com/Joooook/12306-mcp/blob/main/src/index.ts)
- 预订边界：已列功能是查询，没有登录、锁票、支付、退改签的已证实工具。
- 补充：作者另有 [12306-skill](https://github.com/Joooook/12306-skill)，也属于社区项目；本轮未审阅其脚本及运行依赖，暂不推荐直接导入。
- 选型：第二阶段作为铁路查询补充；不为第一轮演示引入新的托管运维门槛。

## 4. 飞常准 / VariFlight 官方 MCP：须区分两套入口

**开发者 AI Open Platform：优先选用，能力、鉴权和单价最清晰。**

- Aviation 地址：`https://ai.variflight.com/servers/aviation/mcp`；9 个工具覆盖航班动态、中转、舒适度、实时位置、机场天气和票价。[Aviation 文档](https://ai.variflight.com/docs/aviation)
- Tripmatch 地址：`https://ai.variflight.com/servers/tripmatch/mcp`；9 个工具补齐国内火车时刻/余票、车站搜索和飞机+火车组合，兼有航班/票价/机场天气。[Tripmatch 文档](https://ai.variflight.com/docs/tripmatch)
- 两者均有远程 Streamable HTTP 与官方 npm stdio；远程支持 `X-API-Key`（另支持 `X-VARIFLIGHT-KEY` 或 URL 参数），也可 OAuth。OrchMesh 应用自定义 header，不依赖 OAuth。[接入说明](https://ai.variflight.com/docs/aviation)
- 门槛/费用：注册后创建 API key，新账号公开赠 ¥50 体验额度；按工具计费，1 credit = ¥0.01。Tripmatch 车站搜索 ¥0.05、机场天气 ¥0.10、火车余票/票价查询/空铁中转各 ¥0.25、航班列表或单班动态 ¥0.50/次。[官方工具价格表](https://ai.variflight.com/docs/tripmatch)
- 分页每页算一次调用；协议发现及日期工具免费、失败调用不计费。大列表可使用 `limit`、`detail=summary` 或远程地址 `?profile=compact` 控制结果体积。[分页与计费说明](https://ai.variflight.com/docs/aviation)
- 预订边界：上述开发者工具表提供数据和组合方案，未列锁票、创建订单、支付或出票工具。
- 选型：先接 Tripmatch，覆盖首版跨城需要；只有确需实时飞机位置或纯航空中转等差异能力时再加 Aviation，避免重复发现和重复计费。

**个人飞常准 MCP：官方另一入口，不能与开发者套餐混写。**

- `https://cmcp.variflight.com/` 公布 36 个工具，含个人历史/未来行程、关注航班、降价监控、航线票价、火车和空铁中转。[官网](https://cmcp.variflight.com/)、[36 工具文档](https://cmcp.variflight.com/tools/)
- 登录授权后生成 MCP key；远程地址 `https://c-gw.variflight.com/chat_message/mcp/api`，使用 `Authorization: Bearer <MCP_KEY>`，官网标注 Streamable；`/legacy` 是特定客户端兼容地址，不能仅凭名字断言它是旧 SSE。[接入配置](https://cmcp.variflight.com/)
- 本轮未在公开页面确认这一入口的独立单价、限额、个人行程授权范围或企业使用条款；不得把开发者平台的 ¥50 体验额/单价套到这里。
- `followFlight`、`unfollowFlight`、`monitorFlightPrice` 会改变关注或提醒状态，不能把整套 36 工具都描述为只读；首版无需接入个人行程。

## 5. 航旅纵横：有官方数据业务，未核实公开 MCP

官网证实有航班动态、行程管理、订机票/酒店/火车票、AI 行程助手，以及面向行业的航班动态数据能力。[航旅纵横官网](https://www.umetrip.com.cn/)
但本轮在官方公开页面与域名检索中，未确认可公开注册的 MCP endpoint、工具清单、Streamable HTTP / SSE / stdio 配置、鉴权及价格。
因此只能列为需要商务/开发者资料进一步确认的候选，不能因第三方文章出现“航旅纵横 MCP”就宣称已有可直接接入的官方服务。
App 能订票、企业能提供数据，都不构成 MCP 已开放该能力的证据。

## 6. Kiwi.com 官方 Flight Search

- 来源：Kiwi 官方公告确认与 Alpic 合作发布、托管 MCP；Alpic 的公开仓库提供官方安装说明。[Kiwi 公告](https://media.kiwi.com/company-news/kiwi-com-releases-mcp-server-prototype/)、[官方安装仓库](https://github.com/alpic-ai/kiwi-mcp-server-public)
- 能力：公开说明只有 `search-flight`，可按单程/往返、城市/机场、日期、±3 天弹性、人数和舱等找航班；每个结果带 booking link。[工具说明](https://github.com/alpic-ai/kiwi-mcp-server-public)
- 接入：`https://mcp.kiwi.com`，官方示例使用远程 HTTP（含 `--transport http`）；示例无 API key 或 OAuth 字段。未找到其公开 legacy SSE / 本地原生 stdio 服务承诺。[接入示例](https://github.com/alpic-ai/kiwi-mcp-server-public)
- 费用/国内适用性：Kiwi 当前官方说明称 Connector 免费、预订跳转不加价，但没有在该说明中给出生产调用限额或 SLA，也没有证明中国国内航司覆盖；应验收具体国内航线、币种、支付与售后路径后再用于国内选型。[官方 Connector 说明](https://www.kiwi.com/stories/kiwi-mcp-connector/)
- 预订边界：文案称“search and book”，但公开的单一工具返回预订链接，不能据此承诺 Agent 已支付出票。
- 选型：国际机票原型可考虑；国内首版优先供应覆盖与人民币单价明确的飞常准。

## 7. Amadeus Discover MCP

- 已公开的 MCP 只有 `getRecommendedActivities` 和 `getRecommendedDestinations`，分别做活动与目的地推荐；不能将 Amadeus 全套航旅 API 的能力套给它。[MCP Introduction](https://docs.amadeus-discover.com/mcp/Introduction.html)
- 活动工具按位置/条件选择后台推荐接口；目的地工具按兴趣、旅客类型、价格与地域等筛选。中国本地供给与中文质量尚未核验。[活动工具](https://docs.amadeus-discover.com/mcp/Tool_GetRecommendedActivities.html)、[目的地工具](https://docs.amadeus-discover.com/mcp/Tool_GetRecommendedDestinations.html)
- 接入：生产为 `https://api.amadeus-discover.com/mcp`，UAT 为 `https://api-uat.amadeus-discover.com/mcp`，官方明确使用 Streamable HTTP。[First steps](https://docs.amadeus-discover.com/mcp/First%20steps.html)
- 鉴权：由 Amadeus Discover 提供 `client_id/client_secret`，通过 OAuth2 `client_credentials` 换 access token；token 有效期 2 小时，过期须重新获取或刷新。[鉴权流程](https://docs.amadeus-discover.com/mcp/First%20steps.html)
- 平台适配：外部获取 token 后手填可用于短时验证；当前 OrchMesh 不提供该 OAuth 换取/续期流程，不能视作长期免维护的直接接入。
- 费用/预订：本轮 MCP 文档未见自助免费额度或公开单价；MCP 工具未提供预订。Discover 的独立 Quick Connect REST 文档有 booking flow，但那是另一条集成路线。[REST 文档](https://docs.amadeus-discover.com/consumer/index.html)
- 选型：出境目的地/活动推荐的后续扩展，国内首版暂缓。

## 落地顺序与验收重点

1. 先用一个地图源完成“杭州/苏州 3 日自由行”之类的小样本，交付景点排序、住宿区域、交通耗时、雨天备选和地图链接。
2. 再以飞常准 Tripmatch 加入某出发城市的跨城交通比较；查询只做有限候选，避免每个 Agent 重复扫同一路线和日期。
3. 只有主源不能满足实际案例时，再加百度、社区 12306 或国际工具；新增服务必须证明提供了不同能力。
4. 验收时分开记录：工具发现成功、真实查询成功、真实模型正确选工具、协作汇总正确、最终方案可执行；本报告不代表其中任何一项已通过。

建议验收问题：相对日期与中国时区是否正确；火车站/机场与市区接驳是否算入；车票价格/余票是否带查询时间；营业时间和预约是否注明证据；中转间隔是否留余量；不可查询项是否明确缺口。
不要把远期天气当确定预报，也不要把 POI 搜到的酒店/餐厅“参考价格”写成指定日期的可订房价/席位。
地图 Key/AK 官方示例位于 URL 查询参数；当前平台配置整体加密存储，但会把完整 URL 回传给连接所有者，header 凭据则不回传。配置和报告截图应保留占位符，避免把 URL 中的密钥当作普通地址分享。
这一接入差异依据本地 [MCP 管理实现](../../apps/server/src/orchmesh/platform/mcp.py)；本次没有查看任何真实连接。飞常准可直接使用平台现有的加密 header 字段。
多工具同协议并不保证无缝可用：上述远程服务仍需用当前锁定的 DSH/MCP 客户端验证协商、工具 schema、超时与结果体积。

## 飞猪 FlyAI 补充

独立 Pi 调研另找到了飞猪官方 [FlyAI Skill 与 CLI](https://github.com/alibaba-flyai/flyai-skill)。官方 README 提供酒店、火车、机票和景点查询命令，声称基础试用无须 Key，结果带预订跳转链接。当前公开使用链是 Skill → Node CLI → 飞猪服务；本轮尚未确认可直接填入 OrchMesh 的独立远程 MCP 地址、运行依赖、真实报价、配额和许可。它应列为下一轮国内住宿查询的优先实测候选，不能因其名为 Skill 就认为当前已完成平台接入。详见 [Pi 补盲报告](multi-agent-scenarios-pi-20261105.md)。

## 仍待确认的事项

- 高德/百度：实际账号可用配额、商业用途授权、MCP 调用如何映射底层计费，及真实路线/地图链接交付质量。
- 飞常准：申请账号后所获套餐/体验额度、具体路线的数据字段与新鲜度；个人 36 工具入口的定价和授权范围另查。
- 12306 社区服务：固定版本、HTTP 部署与鉴权、上游查询稳定性；不将开源项目视作官方采购接口。
- Kiwi / Amadeus：国内实际覆盖、中文与币种、商业条款、限额；Amadeus 还需设计 token 生命周期。
- 本轮没有发现可据此承诺国内酒店实时库存、门票预约和全程自动出票的统一免费 MCP；首版对此只交付查询证据或正式渠道入口。
