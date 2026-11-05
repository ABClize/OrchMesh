# 关系布局验收

启动项目开发服务后打开 `http://localhost:5173/qa/relations/`。此 HTML 不属于生产构建入口。

直接复用 `AgentRelations`、`RelationMapDetails` 和主应用样式。场景均为内存中的合成数据，不创建真实任务，不调用模型或 MCP，不修改用户偏好。

- 7 节点：4 个智能体、3 个 MCP，包含并行分支和共享 MCP。
- 8 节点：5 个智能体、3 个 MCP，12 条关系，包含多层协作、双向调用、自身调用、共享 MCP 和失败状态。
- 切换窄面板、浅色/深色；验证缩放、恢复全图、键盘滚动和节点/连线详情。详情直接展示内容，不跳转任务；合成场景没有原始日志时明确提示未记录。

确定性检查：`npm --prefix apps/web test -- src/features/observation/graphLayout.test.ts src/features/observation/relationMapScale.test.tsx`。
