# OrchMesh 品牌图标

图标保留初版的 OM 融合与柔和折带：外环是 O，中间的带状结构是 M。蓝紫到青色的过渡沿用项目的协作配色。图标背景透明，在浅色、深色界面使用同一份图形，不再叠加旧的黑白底板。

最终图形以 SVG 为唯一源文件。轮廓、上下两个留白和折带高光都由左半边定义，再通过 `translate(100 0) scale(-1 1)` 镜像生成右半边，保证左右几何一致。颜色保留从蓝紫到青色的水平渐变。

## 资源

| 文件 | 用途 |
| --- | --- |
| [品牌图标 SVG](../../apps/web/public/brand/orchmesh-mark.svg) | 唯一矢量源文件，侧栏、登录页、浏览器标签页和 README 共用 |
| [品牌图标 PNG](../../apps/web/public/brand/orchmesh-mark.png) | 512 × 512，需要位图时使用 |
| [初版概念图](orchmesh-mark-source.png) | 1254 × 1254，保留用户认可的 OM 设计来源；非发布图标 |
| [favicon.png](../../apps/web/public/favicon.png) | 64 × 64，浏览器标签页 |
| [favicon.ico](../../apps/web/public/favicon.ico) | 内含 16、32、48 像素版本 |
| [apple-touch-icon.png](../../apps/web/public/apple-touch-icon.png) | 180 × 180，添加到主屏幕时使用 |

发布用 PNG 与 ICO 从最终 SVG 导出，保留透明通道，不依赖外部图床。界面通过 `BrandMark` 共用图标；名称旁的装饰图片使用空 `alt`，独立展示时提供 OrchMesh 文本替代。

## 验证

已在本机浏览器查看深色、浅色和 375px 手机侧栏效果，并恢复原深色桌面布局。SVG 的轮廓裁剪、留白、折带和高光均验证为同源路径的水平镜像。源码检查、类型检查和正式构建通过；原有大于 500 kB 的构建分块提示仍存在。截图保存在忽略目录 `.data/design/orchmesh-brand-20261103/`。

## 生成说明

2026-11-03，使用内置 imagegen 探索 OM 初版，提示词见下文。用户随后明确要求保留初版 OM 创意与折带层次，并保证左右对称；最终以矢量路径重建并镜像，替代无法精确控制几何的生成位图。最终 SVG 是发布资源的权威来源。

> Use case: logo-brand. Create one final original brand icon for OrchMesh, a self-hosted AI agent collaboration platform. A distinctive compact geometric woven-mesh emblem: three continuous rounded ribbons interlock into an open angular O with a subtle M-shaped negative space, conveying independent agents working together. Bold, exceptionally simple silhouette with large clean negative spaces; legible at 20px and 16px. Flat vector-like artwork, crisp smooth edges, uniform rounded ribbon thickness. Palette: luminous periwinkle blue #7C8CFF transitioning softly to cyan-teal #42D9C8 across the symbol; attractive with high contrast on both near-black and white UI. Center a single symbol inside a square canvas with a modest 10 percent transparent margin. Truly transparent background, no enclosing app tile or background shape, no shadow, no glow, no texture, no 3D, no wordmark, no letters or text, no mockup, no multiple options, no decorative dots, no thin network lines. Avoid the OpenAI/ChatGPT six-loop flower, generic atom, robot, stacked layers, or stock icon. Deliver one clean production-ready standalone icon.
