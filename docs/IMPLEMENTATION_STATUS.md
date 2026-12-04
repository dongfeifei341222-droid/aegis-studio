# 实现状态与证据

更新：2026-10-13。当前为自动生成 CAD Alpha；第 31～40 天参数化底座和草图约束阶段已完成，C 阶段已接入“草图→拉伸实体”第一条真实 B-Rep 闭环，完整 31～60 天特征系统仍未完成。

第 31～60 天的工程级参数化特征实施计划见 [DAY31_60_PARAMETERIZED_PLAN.md](DAY31_60_PARAMETERIZED_PLAN.md)。A、B 阶段底座和草图工作台已经进入代码、测试和浏览器验收；设计级实体特征、稳定拓扑引用和增量实体重算仍未完成，不应按现有生成式 DAG 的操作数量宣称完整特征系统已实现。

A 阶段（第 31～35 天）的代码和证据见 [PARAMETRIC_A_ACCEPTANCE.md](PARAMETRIC_A_ACCEPTANCE.md)。参数化文档、特征注册、编译来源 ID、依赖脏传播、缓存版本、事务和统一诊断已经实现；设计级实体特征和拓扑引用恢复仍未实现。

B 阶段（第 36～40 天）的代码和证据见 [PARAMETRIC_B_ACCEPTANCE.md](PARAMETRIC_B_ACCEPTANCE.md)。草图实体、16 类基础约束、参数绑定、数值求解、纯编辑 API、闭合轮廓自交诊断和最小工作台交互已经实现；C 阶段已完成草图到拉伸实体的第一条编译与执行闭环，后续实体特征仍待实现。

| 能力 | 状态 | 证据 |
|---|---|---|
| v2通用白名单特征DAG、真实B-Rep与同源文件 | 已实现／本地验证 | backend/generative_schema.py、generative_engine.py；tests/test_generative_kernel.py |
| C阶段草图→拉伸实体 | 已实现／后端与前端闭环 | `sketch.extrude`、`POST /api/parametric/build`（返回同源网格）、草图工作台“生成拉伸实体”；tests/parametric/test_c_stage_extrude.py |
| 参数引用与安全派生关系 | 已实现／本地验证 | 参数AST循环/除零/非法操作校验；板宽、板厚、阶梯轴联动回归 |
| 有限本地描述动态组合图 | 已实现／本地验证 | tests/test_generative_planner.py；未知要求与缺尺寸阻断 |
| 正视轮廓＋尺寸→平面CAD | 已实现／本地验证 | planner图像测试；同描述不同轮廓产生不同体积，内部孔保留 |
| DeepSeek Flash图文→JSON计划 | 已完成受控图文样例及宽厚联动验收；批量语义评测仍不足 | `reports/deepseek-parametric-live.json`；原/变更设计和STEP；圆柱面与截面测量 |
| 一次内核反馈修复 | 已实现；实际修复试点仍失败且正确阻断导出 | `reports/deepseek-repair-live.json`；保守操作减少门、取消旧响应和修复假设显示回归 |
| 本机模型连接面板 | 已实现 | 密钥仅进程内、不回显、不存设计；tests/test_generated_api.py |
| 进程作业、取消/超时/监控/恢复 | 已实现／测试验证 | backend/jobs.py；tests/test_jobs.py；HTTP实际spawn回归 |
| 生成、编辑、undo/redo、保存打开 | 已实现／前端回归与浏览器验收 | tests/frontend_generated_regression.cjs；reports/generated-browser-verification.md |
| 零件目录、每件特征树与独立编辑状态 | 已实现／前端回归与双零件浏览器验收 | 53项前端回归；reports/parts-catalog-verification.md；目录为页面会话内存，单件文件独立保存 |
| 50个非模板操作图发布门 | 通过固定样本门 | reports/generated-release.json/md；10类组合、导出回读及缓存重建 |
| 10,000非法输入拒绝、零内核调用 | 通过固定种子schema门 | generated-release报告；50个正例对照；非持续几何fuzz |
| 源码ZIP、SBOM、许可证证据、SHA | 已生成 | dist/release-summary.json、release-manifest.json、SBOM.cdx.json；NOTICE.md |
| 图文评测运行器与语义探针 | 已实现／4例真实DeepSeek运行 | scripts/evaluate_generation.py；reports/generation-evaluation-live.json；4/4通过，工程师签核0/4 |
| Windows便携EXE与NSIS安装包 | 已编译／隔离自检与安装卸载通过 | dist/windows/AegisStudio/AegisStudio.exe；dist/windows/AegisStudio-0.3.0-setup.exe；reports/frozen-selftest-v2.json |
| 并发与长稳运行器 | 已实现／短并发验收通过；24小时运行中 | scripts/soak_jobs.py；reports/concurrency-smoke.json；reports/soak-24h.json |
| v1模板兼容 | 保留／回归验证 | 旧schema/API/30几何golden与前端legacy回归 |

全量测试数量以 reports/junit-final.xml 为准。Windows真实符号链接测试如被跳过，模拟保护回归不能替代真实权限环境验收。

最近完整后端回归为491通过、1跳过；新增零件目录后前端13旧流程＋40生成/目录流程通过。真实DeepSeek生成8步参数化L板计划：原包络100×100×20，修改源宽120/板厚10后包络120×100×22，凸台保持距右边20并跟随顶面，孔仍贯穿；原/变更STEP几何检查通过，浏览器实际修改保存再下载也通过。只验了两个源参数变更，不代表全部参数关系。另一次旧失败图自动修复后仍因CUT_NO_EFFECT失败且无导出；普通照片、复杂语义及自动修复正确率还需真实评测。详情见浏览器报告。

性能报告只测同进程内核及已加载运行时；实际job含新进程和加载成本，AI请求另有网络延迟。STEP回读来自同OCCT家族，非SolidWorks独立验收。取消和资源上限采用监控＋终止，未实现OS硬配额。

## 商用前仍须完成

1. 继续完成真实图片＋文字评测（至少30例），并实测认证/余额/限流/网络错误、失败/人工补充率与成本统计。
2. 校核计划是否忠实于原始需求；有效实体不等于正确设计，更不等于可制造。隐藏结构、孔轴方向、尺寸矛盾和精密齿形需要工程复核。
3. 独立CAD导入和测量矩阵、长期运行稳定性、端到端性能和真实并发指标。
4. 参数范围与制造约束进一步覆盖、稳定拓扑引用、草图约束、STEP导入，以及按市场确定的编辑能力。
5. Windows 两台干净机器、升级/断电恢复、签名、打包内核的许可证义务核对；至少10位目标工程师完成商业试点。当前隔离目录安装→EXE自检→卸载已通过，用户文件保留；尚非干净机器或签名证据。

目前未创建Git提交、未发布在线服务、未完成商业放行。源码分发包不含虚拟环境、生成文件、密钥、用户图像或运行记录。

同步兼容/API构建无作业watchdog；UI主流程/api/jobs使用隔离。CUT_NO_EFFECT现在阻断不相交/相切的无作用切除，真实失败文档复验status=error、mesh为空、files为空。此检查仍不能代替全部需求特征的几何核对。

用户指定的持久配置现已实现：启动自动读项目.env，限16KiB/UTF8、仅四模型变量、环境优先、不执行脚本/插值，不覆盖用户文件。私密.env被Git、public_path和release排除；.env.example随源码包分发。相关配置/接口71项专项通过。
