# 默认技能来源

`skill-creator-ca45fc49.json` 是 Anthropic 官方 [skill-creator](https://github.com/anthropics/skills/tree/ca45fc496a3436251f191354091d557da31c15b5/skills/skill-creator) 的不可变导入包。

- 来源：`anthropics/skills`
- 上游 commit：`ca45fc496a3436251f191354091d557da31c15b5`
- 获取：项目锁定的 skills CLI 1.7.4，明确选择 `skill-creator`，复制到隔离的管理目录。
- 初次导入时使用 `pack` 保存原始文件字节，由 DSH 解析器生成元数据。V2 保留此不可变包。新导入改用 Pydantic AI Harness 校验说明文件。
- 许可：Apache-2.0，原始 `LICENSE.txt` 包含在文件包中，旁边的 `skill-creator.LICENSE.txt` 也保留原文。

未改写上游说明或脚本，未安装、执行脚本的额外依赖。部分评测脚本使用 Claude CLI，不代表 OrchMesh 默认执行镜像具备这些能力。

`agent-creator-v1.json` 至 `agent-creator-v5.json` 是 OrchMesh 自有的智能体创建流程，使用相同文件包格式保存完整 SKILL.md。当前内置清单使用 v5；历史版本保留供迁移和既有任务使用。v5 在精简的职责、工具和草稿保存说明中，明确新建默认开启代码执行、访问网页，调用其他智能体按需选择；保留用户明确关闭工具的选择及已有智能体设置。通用工作说明、工具用法由平台统一提供。新智能体用一句话说明自己负责哪类工作，以及接主智能体交来的任务、完成后交回结果的关系。

两个资源都随 Python 安装包分发，由 `platform/builtin_skills.py` 的清单管理。应用启动时校验资源摘要，补齐缺失的目录、发布快照和账号默认入口；保持已有目录 ID 与历史版本。它们标记为系统内置，包含管理员在内均不能通过应用修改、停用、删除或移除，不依赖运行时下载或宿主机全局 Skill。

不要覆盖这些带版本的文件。更新内置内容时新增版本文件并更新内置清单，随应用升级；新任务使用升级后的版本，已有任务和智能体绑定继续保留各自冻结的快照。
