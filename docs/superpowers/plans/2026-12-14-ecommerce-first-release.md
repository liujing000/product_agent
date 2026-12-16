# 电商首版 Implementation Plan

> 按用户授权直接在本会话实现并验证。

**Goal:** 将首页聚焦三个电商创作场景，补充商品资料与实图输入。
**Architecture:** 复用阶段引擎；ui 声明驱动首页；电商场景继承设定 Agent 沿用实图。
**Tech Stack:** Python / FastAPI / YAML / Next.js / TypeScript。
**Spec:** [设计](../specs/2026-12-14-ecommerce-design.md)

## Global Constraints

- 简体中文，黑色/中性色；不硬编码产品品牌；不提交密钥。
- 不修改共享 Agent 和默认提示词；占位符只能使用默认模板已有字段。
- 保留旧场景 id 和历史回退。

## Review Focus

- 浏览器缓存仍选择已隐藏的场景：切回可见默认场景。
- 商品图片上传后清理临时目录：项目仍可使用持久副本。
- 外部路径、非图片、损坏图片：创建项目拒绝。
- 人物排在商品之前或没有商品：不把实图错误绑定到人物。
- 文案修订与详情拆分：保持图片数量、事实和脚本解析格式。

## Task 1：场景与首页

- [x] 新增 product_detail，调整两个电商包名称、顺序、文案与提示词；其余设 ui.hidden。
- [x] HomePage 仅将可见场景用于选择，保留全量列表识别历史记录；新增声明式资料表单。
- [x] 设置默认 product_poster，保留 legacy short_film 回退；调整副标题及无关快捷导航。
- [x] 场景测试检查三入口、默认值和图片/视频阶段要求。

## Task 2：实图优先

- [x] ProjectStartRequest / 前端增加 reference_image；通用 API 校验并持久化。
- [x] 电商自定义 CharacterDesignerAgent 绑定 species=商品 的素材，已有版本和用户介入不覆盖。
- [x] 测试临时文件清理、错误文件和路径、正确商品绑定与历史版本保留。

## Task 3：验收与启动

- [x] 更新 docs/scenarios.md、README.md 和配置示例。
- [x] 后端全套 pytest；前端 tsc / build，必要时 Webpack 补充验证。
- [x] 重启本地服务，验证三个入口、旧会话和新增详情图文案；说明图像视频仍需密钥。


## 验收记录

- 原先的7个电商测试先失败，实图输入与场景实现后通过；额外加入老会话默认迁移的回归测试并先复现失败、再修复。
- 后端全套测试、前端 TypeScript、场景选择与资料拼接的 Node 断言通过。
- `npm run build` 因本机 Turbopack 子进程端口权限失败；`npx next build --webpack` 成功。
- 官方 dev.sh 已重启；首页与设置页HTTP 200；场景接口显示三个可见入口、默认 product_poster、无加载错误。
- 新增 product_detail 用现有 DeepSeek 实际生成了1组5场文案，按概览、卖点、细节、规格、场景排序，已保存演示会话。
- Chrome 自动操作连接不可用，未完成浏览器视觉与点击验收。图片和视频服务密钥尚未配置，未声称完成真实图像或视频生成。
- 本地配置仅更新新建默认、副标题和文本模型（使用已有 DeepSeek）；现有密钥保留，不提交。
