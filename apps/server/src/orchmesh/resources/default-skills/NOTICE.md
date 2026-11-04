# 默认技能来源

`skill-creator-ca45fc49.json` 是 Anthropic 官方 [skill-creator](https://github.com/anthropics/skills/tree/ca45fc496a3436251f191354091d557da31c15b5/skills/skill-creator) 的不可变导入包。

- 来源：`anthropics/skills`
- 上游 commit：`ca45fc496a3436251f191354091d557da31c15b5`
- 获取：项目锁定的 skills CLI 1.7.4，明确选择 `skill-creator`，复制到隔离的管理目录。
- 格式：使用现有 `pack` 保存原始文件字节、官方 DSH 文件系统解析器生成元数据，与普通技能导入一致。
- 许可：Apache-2.0，原始 `LICENSE.txt` 包含在文件包中，旁边的 `skill-creator.LICENSE.txt` 也保留原文。

未改写上游说明或脚本，未安装、执行脚本的额外依赖。部分评测脚本使用 Claude CLI，不代表 OrchMesh 默认执行镜像具备这些能力。

该资源由一次性数据库迁移导入；不要覆盖这个带版本的文件。未来变更应导入新的快照，并由管理员明确更新绑定。普通库操作可修改、停用或删除已导入条目，服务重启不会重新初始化它。
