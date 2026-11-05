# OrchMesh 协作关系设计

按用户指定的 **baoyu-design** 流程制作的可交互设计探索；原型不调用模型或 MCP。

2026-11-06：用户已选定“关系地图”。主应用的协作关系视图已按此方向实现，使用真实调用数据；此目录保留原型和其他探索方案供参考。

## 设计依据

- 设计范围：智能体之间的任务委派，以及智能体实际调用的 MCP。
- 保留项目的浅色背景、Geist、中文系统字体、Lucide 图标和真实 OrchMesh 品牌。
- 节点形状不预设为圆形。身份、关系、状态与选中四种信息各司其职。
- 关系地图、分层关系、调用路径探索三种不同阅读方式，可并排比较。
- “记录示例”使用已有 2026-11-05 高德助手任务的数据：两个智能体、一个 MCP、14 次工具调用、7 个工具。
- “复杂协作”与状态切换明确属于演示，不代表历史中真实发生的任务。

## 文件与来源

- `index.html`：原型入口。
- `app.jsx` / `data.jsx` / `styles.css`：交互、场景与样式。
- `design-canvas.jsx`：上游 baoyu-design 的设计画布 scaffold，保留原文件。
- `assets/orchmesh-mark.svg`：来自项目 `apps/web/public/brand/orchmesh-mark.svg`。
- `assets/geist-latin.woff2`：项目现有 @fontsource-variable/geist 字体。
- `assets/icons.svg`：从项目现有 lucide-react 导出的原版图标（ISC）。
- 设计流程：[JimLiu/baoyu-design](https://github.com/JimLiu/baoyu-design/tree/9c5253c002820d8dd4c9c31e9c8ca04b529a3e34/archive/baoyu-design)，版本 `9c5253c002820d8dd4c9c31e9c8ca04b529a3e34`。上游原版技能已归档；本次按用户指定使用原版方法与 Codex reference。上游混合许可说明保留在 `UPSTREAM-NOTICE.md`。

## 查看

从项目根目录启动 `python3 -m http.server 4311 --bind 127.0.0.1 --directory designs`，再打开 `http://localhost:4311/orchmesh-relations/index.html`。React 与 Babel 使用上游要求的固定 CDN 版本及 SRI 校验。
