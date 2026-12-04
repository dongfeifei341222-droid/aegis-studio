# 自动生成工作台浏览器验收

日期：2026-10-12。实际Codex浏览器，127.0.0.1工作台＋真实本地CAD服务。有限DOM回归不能替代本文实际交互；图像为本次自行生成的测试素材，不含用户私密图纸。

## 已实测通过

| 流程 | 输入与结果 | 证据 |
|---|---|---|
| 自由描述生成 | 板140×90×12、中心Ø32、四孔Ø6、距边12、凸台Ø50×18，11操作节点；有效单实体161.06cm³ | jobs实际执行，STEP链接与特征树 |
| 参数联动 | 宽161、厚18，凸台保持顶面起始；单实体265.17cm³，主尺寸UI实际修改 | edited-holeplate.aegis.json/step；内核联动测试证明孔距与贯穿 |
| 撤销 | 厚18撤回12，依赖关系与主参数同步 | 浏览器属性与job状态 |
| 保存重开 | 下载v2设计，撤销后再打开保存文件恢复厚18、宽161、有效实体与新STEP | 真正filechooser上传、JSON/STEP下载 |
| 轮廓图片+描述 | 自生成400×400 L图含内孔，描述总宽100/高100/厚8；3步骤polygon/cut，有效实体49.99cm³、328三角面 | reference-l-profile.png |
| 更换图片 | 相同文字换无孔较薄横臂轮廓；1步骤，实体41.65cm³、20三角面 | reference-l-profile-variant.png；图片真实改变几何 |
| 取消 | 立即重建→取消，显示构建已取消、网格/体积/成功文件清空；再生成恢复 | UI实际cancel；生命周期测试验证进程终止与无发布 |
| 尺度锁定 | 轮廓宽高只读并提示修改描述重新生成，厚度可编辑 | UI与持久化回归 |
| 错误清理 | provider失败→local成功残留错误已修；本地图误报未参与已修 | frontend generated regression专项 |

## DeepSeek真实图文与参数联动

项目根目录 `.env` 持久配置已实际重启验证。配置接口仅显示模型与available，不回显密钥。下面的计划来自真实DeepSeek Flash图文请求，未手工修改模型返回的特征图。

受控输入：测试图只含L形平面外形和大孔；文字给总宽100、总高100、双臂40、厚8，明确统一坐标；Ø18孔中心(20,80)，凸台Ø24×12中心(80,20)，Ø8同心贯穿孔，6条底板竖直棱倒角1。凸台、小孔和倒角来自文字，未冒充图像观察。

真实模型一次规划返回8步骤，轮廓点使用 `$totalWidth/$totalHeight/$verticalArmWidth/$horizontalArmHeight` 引用。原实体单连通有效，包络100×100×20，体积53571.6104mm³。`scripts/verify_reference_l_part.py` 从STEP回读核对L缺口、两臂、孔径/孔位/贯穿、凸台直径/位置/高度、6倒角面和解析体积，全部通过。

只修改源totalWidth=120、baseThickness=10，未修改任何feature：包络变为120×100×22，体积73758.1414mm³；凸台中心变为(100,20)，底面从z8跟随到z10，凸台孔贯穿0～22；大孔中心仍为(20,80)，贯穿0～10。STEP圆柱面、截面采样、解析体积独立核对通过。工作台真实打开原设计、修改这两个源尺寸、保存和下载，得到相同几何。成功后输入区自动折叠，完整模型可见。

| 证据 | 文件 |
|---|---|
| 原图文生成可编辑设计与STEP/STL | deepseek-parametric-l-part.aegis.json / .step / .stl |
| 仅源尺寸修改后的设计与STEP/STL | deepseek-parametric-l-variant.aegis.json / .step / .stl |
| 真实调用及参数引用 | deepseek-parametric-live.json |
| 原几何核对 | deepseek-parametric-original-geometry.json |
| 尺寸变更后几何核对 | deepseek-parametric-variant-geometry.json |
| 浏览器实际改参、保存与下载 | deepseek-parametric-ui-edited.aegis.json / .step；deepseek-parametric-ui-geometry.json；generated-workbench.png |

这是明确坐标与尺度的一例，不能代表任意照片理解或总体成功率。只对总宽和板厚变更做了独立几何核对，其他源尺寸关系没有全部验收。STEP回读仍使用同一OCCT家族，不是独立CAD兼容性验收。

可复验浏览器下载结果：`.venv\Scripts\python.exe scripts/verify_reference_l_part.py reports/deepseek-parametric-ui-edited.step --width 120 --thickness 10 --report reports/deepseek-parametric-ui-geometry.json`。该脚本从文件读取实际几何，不依赖模型自述的尺寸或有效标志。

## 必须保留的失败证据

自然描述试点出现过二维点格式、派生坐标及观察幻觉错误。早期5步骤L板图把凹角切除box尺寸/中心写错，圆孔工具不与材料相交；`deepseek-semantic-failure.aegis.json` 保留该失败。内核新增CUT_NO_EFFECT后，同图明确失败、mesh和files均为空。

一次真实几何反馈测试：旧5节点失败图→CUT_NO_EFFECT→一次 `/api/generate/repair` 返回10节点→新job仍CUT_NO_EFFECT，未发布文件。记录为 `deepseek-repair-live.json` 和 `deepseek-repair-returned.aegis.json`；未手改图或无限重试。这证明了反馈链路和失败阻断，不是自动修复成功。修复保留原图原描述，受保护活动操作数减少会拒绝替换；同数量特征仍可能错位，需需求复核。

另一个先前几何正确的计划将轮廓点写成常量，改总宽只移动凸台，不改变外形；`deepseek-l-part.aegis.json` 仅通过初始几何，未通过外形尺寸联动验收。后续上述参数化计划来自新的真实重规划，没有把旧图人工补成成功。

## 自动化证据边界

后端最终全量491通过、1跳过（Windows真实目录符号链接权限），1 Starlette弃用警告；报告junit-final.xml。前端legacy13＋generated31通过；最后提供商/修复专项65通过。50图/10k非法schema门是固定样本，非50次模型生成。无第三方CAD导入、30真实照片评测、10工程师商业试点、24小时长稳或EXE放行证据。

Impeccable布局扫描缺解析依赖，使用降级检查；它不是完整无障碍或对比度证明。最终截图为generated-workbench.png。源码ZIP不含密钥、用户图片、虚拟环境或生成结果。

最终打包检查发现旧排除表缺少backend/runtime，已补充统一大小写无关的私密目录排除；发现阶段与ZIP复验阶段共同应用该表。tests/test_release_privacy.py模拟运行后作业请求/结果/状态文件，确认不会进入源码包。旧包未对外发布，已由重新核验的新包替换。
