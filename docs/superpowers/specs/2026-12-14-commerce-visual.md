# 电商工作台视觉改版

用户选择：A 的布局 + B 的质感。保留三个真实创作入口，使用中性色、清晰的两栏输入、适度留白与商品摄影，不添加无后端支持的商品库或批量任务导航。

- 首页：顶部工作台导航、编辑式标题与商品示意图、三入口卡片、商品资料和创作要求并排、需求示例与最近创作。
- 交互：实图本地预览与拖入上传；逐步创作为主操作；保留模型配置、文档上传、一键生成与历史管理。
- 自适应：900px以下资料上下排列；640px以下入口和历史卡片单列；窄屏侧栏默认收起，展开时有可关闭遮罩。
- 原始图像：frontend/public/ui/commerce-still-life.png。仅作首页视觉示意，标注示例，不作为用户商品参考。
- 图像由内置 imagegen 工具生成。使用 next/image 按显示尺寸优化加载。

## 素材生成提示词（原文）

Use case: photorealistic-natural. Asset type: editorial product photograph for an ecommerce content creation workspace. Create a beautiful minimal studio still life, landscape 3:2 composition: one unbranded off-white matte ceramic mug with simple curved handle on a pale stone rectangular plinth. Soft side daylight from upper right, delicate long shadows on an almost-white light warm gray wall and table, tactile ceramic and limestone grain, quiet sophisticated commercial photography, extremely restrained composition. Mug located slightly right of center, lots of clean empty wall upper left. Neutral white and gray colors, natural soft warm lighting only. Realistic product proportions, no typography, no logos, no graphics, no people, no plants, no interface, no watermark. This is a decorative sample photo, not an uploaded real merchant product.

## 验证

后端全套36项测试、TypeScript检查和默认Turbopack生产构建通过；首页与静态示意图HTTP 200。Chrome自动控制连接不可用，未完成浏览器截图和真实点击验收。
