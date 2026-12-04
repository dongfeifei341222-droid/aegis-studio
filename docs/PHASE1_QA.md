# Day 1–5 QA 基线与复现

本阶段只建立可追溯的起步质量门，覆盖三个模板的 **10 个合法初始金样** 和默认支架 **10 次重复构建**。它不是 Day 30 放行，也不是商业发布认证。

随后将几何回归集扩展到 **30 个合法金样（支架、法兰轴、壳体各 10 个）**，另有 **27 个预期失败样例**。扩大的是模板几何与交换文件的验证范围；Day 6–10 的逐项任务清单尚未完成独立审计，不能仅凭该几何报告把整段计划标为完成。

## 环境

- CPython 3.12.2（使用项目 `.venv`，系统 Python 3.14 不用于 CAD 服务）。
- CadQuery 2.8.0 / cadquery-ocp 7.9.3.1.1。
- 生产直接依赖：`requirements.txt`；测试工具：`requirements-dev.txt`。
- 当前完整冻结环境：`requirements.lock`；重建环境使用 `python -m pip install -r requirements.lock`。

## 已保留的旧版事实

原型重构前，通过 FastAPI TestClient 记录了三种模板的 plan、build、STEP、STL 和独立 STEP 回读。固定证据位于：

- `reports/legacy_baseline.json`
- `reports/legacy_baseline.md`

旧版三个默认模板都返回 `status=ok` 并成功导出。但旧版 `stats` 只有三角数、顶点数和单位，不能证明实体有效性；视口 mesh 来自手工拼接，与真实 B-Rep 分离；圆角异常被吞掉，响应中的 action 也不代表逐特征执行。这些成功响应不能作为 Alpha 验收通过的证据。

## 新版检测范围

每个金样固定输入参数、预期实体数、工程尺寸和允许误差，不固定易变的三角网格字节。测试要求：

1. `status=ok`、`engine=cadquery-occt`。
2. `stats` 包含 `valid`、`solidCount`、`volumeMm3`、`bboxMm`、`viewportBBoxMm`、`outerEnvelopeVolumeMm3`、`buildMs`；外包络体积必须等于同一 B-Rep 包围盒的 x/y/z 长度乘积，各模板阶段有非负 `elapsedMs`。
3. 返回可保存的 `document` 与结构化 `diagnostics`。
4. 模型为一个有效实体，体积大于零，网格无 NaN/Infinity、索引有效。
5. STEP 回读实体有效、实体数不变；体积相对误差 ≤0.1%；各轴长度误差 ≤0.05 mm。
6. mesh 的实测包围盒与 `viewportBBoxMm` 的每轴误差 ≤0.10 mm；与 B-Rep 转换后的每轴误差 ≤0.10 mm。圆柱等曲面离散后的顶点不一定恰落在解析曲面的极值点，按 0.10 mm 的线性离散容差检查。
7. 同一支架连续 10 次构建的有效性、实体数、体积和包围盒一致；不比较 buildId 和耗时。

无加强筋、无圆角的支架还使用独立解析式检查绝对体积：`120×80×8 + 8×80×90 − 4×π×4²×8 = 132791.504561 mm³`，允许误差 0.05 mm³。这可检测只在包围盒上正确但孔未被真正切除的假成功。

坐标约定：B-Rep 为 Z-up；视口 mesh 为 Y-up。点转换为 `(x, z, -y)`，所以包围盒长度从 `(x,y,z)` 转为 `(x,z,y)`。

## 命令

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check_env.ps1
.venv\Scripts\python.exe -m pytest -q --junitxml=reports\junit-phase1.xml
.venv\Scripts\python.exe scripts\baseline.py --output reports\baseline
.venv\Scripts\python.exe scripts\verify_phase1.py --output reports\phase1
.venv\Scripts\python.exe scripts\verify_geometry.py --output reports\geometry-day06-10
.venv\Scripts\python.exe -m pytest -q tests\test_geometry_regression.py --junitxml=reports\junit-geometry.xml
```

`baseline.py` 捕获当前 API，默认输出 `reports/baseline.json` 和 `.md`，不覆盖旧版记录。`verify_phase1.py` 输出 `reports/phase1.json`、`.md`；任何检查失败则退出码为 1，报告为 **NO-GO**。

`verify_phase1.py` 只选择标记为 `phase1-initial` 的原始 10 件，避免历史验收的样本量被扩展静默改变。`verify_geometry.py` 运行全部 30 件及 27 个负例，输出扩展报告；`geometryGate=PASS` 与 `wholeDay06To10=INCOMPLETE` 分开记录。

测试和脚本直接调用 TestClient，不重启、不修改正在运行的服务。测试生成 STEP/STL 属于质量证据，可定期清理 `backend/exports` 中测试产物；用户设计文件不能随之删除。

## 导出文件保留策略

服务生成的 STEP/STL 和对应临时文件保留 **7 天**。当前采用人工维护，不在构建请求、启动流程或后台任务中自动删除。

```powershell
# 只列出清理候选，不修改文件
.venv\Scripts\python.exe scripts\prune_exports.py
# 审阅列表后显式应用；只操作固定 backend/exports 内服务生成的文件
.venv\Scripts\python.exe scripts\prune_exports.py --apply
```

CLI 不接受目录覆盖。只处理服务的 `12hex.step/stl`、`12hex.partial.step/stl`、`.12hex[-|.partial-]8hex.tmp.step/stl`，并且只扫描导出目录的直接子文件；近期文件、符号链接、Windows junction、未知名称、文件夹和用户设计 JSON 始终保护。路径与类型在删除前再检查。`tests/test_exports_policy.py` 在临时目录验证到期/近期/临时/非服务名/链接和伪造外部路径保护。

## 起步阶段的限制

- 30 个金样扩展了模板合法边界，尚未覆盖 50–100 个商业回归模型。
- 尚不以该报告承诺完整 FeatureGraph 执行、稳定拓扑命名、10000 次 fuzz、10 路并发或真实第三方 CAD 兼容性。
- 若导出协议未明确设定并验证，不得宣称为 STEP AP242；本阶段只验证标准 STEP 能被 OCCT 回读。
- FreeCAD、SolidWorks、Onshape 的独立导入验收后续单独记录，不能以同一个 OCCT writer/importer 回读替代。

## 当前已知风险记录

| 风险 | 状态 | 处理方式 |
| --- | --- | --- |
| 旧版手工 preview 与 B-Rep 不一致 | 旧版已证实 | 新版要求统一 tessellation 与尺寸对比 |
| 圆角吞异常 | 旧版已证实 | 新版必须返回结构化错误，禁止假成功 |
| FeatureGraph 仍为模板计划 | 后续能力 | 日志/响应明确模板执行，禁止声称全量逐特征内核 |
| TestClient 的 httpx 适配弃用提示 | 非阻断 | 当前版本可运行；后续维护固定兼容版本 |
| 系统 Python 3.14 与 CadQuery 运行环境不同 | 已隔离 | 所有命令使用 `.venv\Scripts\python.exe` |

## 扩展几何回归的工程证据

| 类别 | 样例覆盖 | 独立检查 |
| --- | --- | --- |
| 支架 10 件 | 0/1/2/4 孔、0–4 根加强筋、内角 R2/R3、8:1 底板比例 | 材料/孔中心/每根筋上部探针、无筋支架解析体积、圆角填充体积 |
| 法兰轴 10 件 | 每端 0/1/4/6/8/12/16 孔、短轴和 35:1 长轴、600 mm 键槽 | 两端每孔的空隙探针、轴心材料、键槽中段必须为空 |
| 壳体 10 件 | 2/4/5/6/8/15/30 mm 壁厚、R0/R0.5/R2/R3、扁宽/窄高 | 底面材料、内腔顶部空隙、侧壁材料、四个安装孔空隙 |

每个金样的 `.json` 中写出有目的的输入和工程不变量。实体不能只靠 `valid=true` 通过：所有孔、键槽和内腔还必须在预先指定的坐标处正确区分材料与空隙。该检查对 STEP 回读实体执行，因此能发现真实切除未发生或导出丢失特征。

网格还检查每个三角形面积大于 `1e-12 mm²`，并以闭合有向三角形求和独立计算体积，与 B-Rep 体积相对差要求 ≤0.5%。STL 使用标准库 `struct` 解析二进制三角形，检查头部计数与字节长度、有限坐标、法向与顶点绕序、非退化三角形、包围盒和体积。这里的 STL 结果是**文件格式与三角几何检查**，不代表经独立 CAD 软件导入验证。

26 个参数负例覆盖尺寸上下界、NaN/Infinity、非整数计数、非法孔数、孔越界/相交、键槽冲突、法兰厚度、内腔消失和 1.5 mm 壁厚。另一个真实内核负例使用 `gearbox: width=160, depth=120, height=80, wallThicknessBox=15, radius=3, holeDiameter=10`；它通过参数校验后在圆角阶段失败。测试要求返回 `FILLET_FAILED`、`featureId`、`operation=fillet` 和修复建议，并且不返回假网格、不留下 STEP/STL 文件。

合法数字越界、非整数计数和几何关系冲突使用 `PARAM_OUT_OF_RANGE`，必须定位到 `model.xxx` 字段、正确操作和该模板稳定的 `featureId`。NaN/Infinity、非法类型、未知操作/字段和文档依赖错误仍使用 `DSL_INVALID`，不得用几何错误掩盖输入协议问题。

## 当前验证范围与后续能力

- 当前没有 `chamfer` 内核操作，不能把倒角计入覆盖；`mirror` 和数组操作仍不能任意重排执行。
- 轮廓固定为模板的矩形或圆形，不能用本次结果声称任意草图轮廓、自由曲面和约束求解已经可用。
- 任意 FeatureGraph 属于后续阶段。已有文档依赖字段，内核仍按三个固定模板的阶段执行，不能声明任意特征图、抑制、回滚和增量重算已经完成；它不作为本次几何回归通过的前置门。
- 壁厚最低规则已单列验证：1.5 mm 壳体必须返回 `HTTP 422, PARAM_OUT_OF_RANGE` 并定位 `shell` 特征；2 mm 薄壁金样必须成功。其他加工制造规则仍需要分别定义和验证。
- 独立第三方 CAD 导入、随机合法域成功率、性能 P95 与资源压力仍需后续验证，不以本次有限金样结果推断完成。
- Day 6–10 的完整状态仍为未审计完成；本报告证明 30 件几何/交换文件、27 个负例、包围盒/外包络体积/阶段耗时字段以及最低壳体壁厚规则的明确范围。
