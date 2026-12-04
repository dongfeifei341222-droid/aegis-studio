# 螺丝生成卡住修复验收

日期：2026-10-16。

本地规划器原先不识别螺丝，自动模式又可能等待远程规划。现已增加受限的简单螺丝快速路径，返回 cylinder / polygon_extrude / union 通用参数图；附图与附加结构仍留给模型服务。所有缺省尺寸作为建模假设展示，名称与警告明确标记无真实螺纹。用户明确指定云服务时保留其选择。

界面新增取消生成；等待 10 秒后显示等待时限。取消后立即释放按钮，并通过请求序号防止迟到计划重新打开。超时保留错误与重试入口。

实测证据：

- 真实 HTTP `/api/generate/plan` 自动模式约 71 ms；`/api/build` 构建并导出 STEP 成功，见 `screw-live-verification.json`。
- 真实 Edge/Playwright 从输入、确认构建、特征树到下载 STEP 完整通过；计划约 62 ms，无页面异常，见 `screw-browser-verification.json`、`screw-browser.png`。
- 下载的 `screw-browser.step` 经 CadQuery 重新读取有效，1 个实体，体积 2790.956685 mm³。回读仍使用 OCCT，不代表其他 CAD 的独立兼容性验证。
- 参数修改后核对几何体积、头部宽度、总长及单一实体；无效尺寸、真实螺纹请求、复杂头型均有阻断测试。
- 全量 pytest：731 passed，1 skipped（此 Windows 账户不能创建目录符号链接）。
- 前端生成 43/43、草图 14/14、基础回归 13/13，包括取消、超时和迟到结果保护。

复验浏览器：安装了 Playwright 的 Node 环境运行 `node scripts/verify_screw_generation.cjs`，前后端需在 4173/8000 运行。

这是无真实螺纹的几何简化模型验收，不代表真实螺纹、标准紧固件认证或任意螺丝照片还原已完成。
