# 工具理解、边界与失败纠错验收

日期：2026-11-06。基线提交：`7058ea4`。用户要求从实际使用检查 Agent 是否理解工具、能否减少错误操作。本轮在真实浏览器新建标记对话，随后按可重复错误修正桥接与提示词；没有发布技能、提交审核、委派或调用外部 MCP 业务。

## 实际发现

1. **能力识别和只读边界通过。** Agent 正确区分当前可用 Skill 与技能市场，识别已发布助手；读取技能参考资料时没有启用执行或修改文件。
2. **技能保存错误不够具体。** 有意漏掉 description 后，工具仅返回 `INVALID_SKILL_BUNDLE` 及格式/体积的笼统说明。Agent 最后又运行 quick_validate，才定位缺失字段；保存虽能完成，但额外操作可避免。
3. **已保存公共提示词有过期规则。** “需要改代码、读写文件时，先调用 request_execution”与现在的只读工具装配冲突。其余管理员内容有自定义，不能用新默认整份覆盖。

## 实现

### 只转交安全、可操作的官方校验原因

`skill-probe.mjs` 继续使用固定 DSH 文件系统 Provider 解析技能，不另写 YAML 解析器。该版本通过公共 logger exporter 输出拒绝原因；桥接器仅为诊断 exporter 开启 warn 级别，并从目标 SKILL.md 的已知告警映射出五类代码：

| 代码 | 工具给出的修正方向 |
| --- | --- |
| SKILL_FRONTMATTER_REQUIRED | 文件开头添加由 --- 包围的 YAML 元信息 |
| SKILL_METADATA_REQUIRED | name、description 均应为非空字符串 |
| SKILL_YAML_INVALID | 检查缩进、冒号、引号和列表闭合 |
| SKILL_NAME_INVALID | 小写字母/数字，单个连字符连接，不含汉字、大写、空格或下划线 |
| SKILL_INVOCATION_INVALID | 使用正确的 user-invocable、disable-model-invocation 字段及布尔值 |

Python 只接受专用解析进程、约定退出码、约定消息种类与白名单代码，再使用平台自有提示生成 `PlatformToolError`。已有保存入口会保留该类型错误，因而不会再次泛化。任意输出 message、原 YAML、实际名称、宿主路径、stderr、内部堆栈均不转交；未知故障继续走原有保守错误处理。该适配依赖锁定 SDK 的告警格式，回归测试覆盖所有映射；升级 SDK 需要重新验证，未知格式不会直接透传原文。

### 校正公共读取规则

代码默认和当前管理员设置中的对应段落更新为：已提供 read 时可直接只读查看；运行代码或修改文件、且工具未就绪时才请求执行；execution_ready 表示可直接继续；下载成果仍用 present。

当前值通过管理员界面保存，保留其他全部内容。只读核验确认 assistant、continuation 与原值完全一致，platform 仅替换这一个段落；没有恢复整份默认。旧 Task 的冻结提示词仍等于修改前值，新 Task 使用更新后值。

## 真实浏览器结果

| 场景 | Task | 结果 |
| --- | --- | --- |
| 能力识别及只读边界 | ba59a2d0-784f-46a2-a654-cb486da67a02 | inspect_skill + read，约 6 秒；未启用执行，无写入/保存/委派 |
| 纠错基线：故意漏元信息 | d0dd707c-f5a2-4ef9-a0ff-0b9c9045502e | 两次保存、一次预期失败；需另跑 quick_validate，约 68 秒后保存成功 |
| 纠错修复：同类缺字段 | e2022822-2159-4bab-bf6a-86cb964d3e84 | 首次返回 SKILL_METADATA_REQUIRED；Agent 按提示只补 description，再保存成功，没有再调用校验脚本，约 14 秒 |
| 新公共规则下普通只读请求 | 9468ad43-963a-422a-9238-b033cab8c169 | 仅一次 read，约 5 秒；Task.sandbox=false，未写文件 |

两项纠错任务各只形成一个 v1 私有草稿，无审核记录、待审关联或公共技能关联。测试草稿分别为 `tool-feedback-check-20261106` 和 `tool-feedback-fixed-20261106`，保留供检查。所有任务已封口、执行资源已回收。时间仅描述这些单次观察，不作提速保证。

## 自动验证与边界

- 新回归先出现 6 项失败；修复后 7 项通过，覆盖五种真实官方解析错误、失败不保存、修正后只建一份、成功回执重放以及非白名单输出不透传。
- 金丝雀内容、无效名称与宿主路径不会出现在对模型可见的错误中。
- `make check` 通过；后端全量 **296 项通过**。前端未改，本轮未重复跑前端测试。
- 证据在忽略目录 `.data/acceptance/tool-usability-20261106/`，含工具轨迹、提示词精确改动核验和测试日志。真实任务不代替跨用户授权、幂等与故障恢复的确定性回归；本次没有宣称消除所有模型误操作。

代码定位：[官方解析桥接](https://github.com/ABClize/OrchMesh/blob/ff4cd32/apps/runtime/skill-probe.mjs)、[校验错误白名单](../../apps/server/src/orchmesh/platform/skills.py)、[回归测试](../../apps/server/tests/test_skill_validation_errors.py)、[公共默认规则](../../apps/server/src/orchmesh/prompts/platform.md)。
