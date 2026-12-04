# 产品方向：AI 版 SolidWorks（最小可行形态）

> 由 2026-10-22 的需求访谈确定。受众：小团队 / 独立设计师，方案阶段的概念模型；
> 输入：一句话 + 一张图或草图，尺寸靠图比例；对标：AI 版 SolidWorks。
> 本文是取舍依据，不是功能介绍；功能状态见 `docs/TEXT_TO_CAD_INTEGRATION.md`。

## 1. 一句话定义

**说一句话、给一张图，得到一棵可编辑的特征树、一个能导出的模型、一份能自查的报告。**

SolidWorks 的骨架是“特征树 + 草图 + 参数 + 装配 + 工程图”。AI 版不是把 SolidWorks
重写一遍，而是把其中最贵的两个环节自动化：**从意图到特征树**、**从特征树到可交付文件**；
同时保留专业人员要的三个确定性：可编辑、可核对、可导出。

## 2. 四条承诺与当前落点

| 承诺 | 用户能感觉到的东西 | 现状 |
| --- | --- | --- |
| 一句话出能用的 CAD | 输入一句话/一张图，出特征树与 3D | 概念模式已通（`/api/concept/build` + 前端「一句话概念模型」按钮），plan→build→验收回灌→自修复；规划器反问尺寸时会自动重试一次 |
| 不用懂 CAD | 不需要报尺寸，假设会写清楚 | 未给尺寸时按公开比例建模，assumptions/warnings 明示；尺寸硬限 2000 mm 已给缩放指引 |
| 直接交付生产 | STEP/STL/GLB/3MF、图纸、工艺报告 | STEP/STL/GLB/3MF 四项均已可下载（媒体类型正确，实测 19108/13484/10636/3870 字节）；图纸、BOM、工艺报告未做 |
| 多零件装在一起 | 装配、干涉、爆炸图 | `/api/assembly/build` 已支持放置与精确干涉体积；配合（mate）与爆炸图未做 |

## 3. 三条“可核对”底线（这是和玩具生成器的分界）

1. **尺寸回验**：每个构建跑六项检查（实体/包络/孔径/孔位/壁厚/拓扑），三态 pass/fail/unverified，
   测不到就写 unverified，不假装通过。成本 27–38 ms。
2. **失败可解释**：多实体报哪几个实体、在哪、多大；切除无效果报 CUT_NO_EFFECT；
   规划被拒时落盘可复查；概念流程失败返回 trace（每轮做了什么）。
3. **不偷偷降级**：螺纹失败不换光杆、圆角失败不丢圆角、装配失败不合并成单件——
   宁可报错，也不返回一个“看起来对”的错模型。

## 4. 与“AI 版 SolidWorks”的差距清单（按演示可见度排序）

| 差距 | 为什么影响交付 | 计划 |
| --- | --- | --- |
| 工作台看不到验收结果、没有装配树与干涉项 | 客户看不到“它怎么知道自己对”，演示说服力弱 | 第 4 段：把六项检查/装配/干涉接进页面 |
| 输入侧没有“一句话 + 图”的一体入口 | 现在的概念入口只有 API，UI 仍走旧的生成流程 | 第 4 段同批 |
| 导出按钮只有 STEP/STL | 交付物不全（GLB 给展示、3MF 给打印） | 第 3 段：UI 加 GLB/3MF 下载 |
| 装配没有配合（mate）与爆炸图 | 只能摆位置，不能表达“同轴/贴合/距离” | 第 5 段 |
| 没有工程图（三视图/剖视/标注） | 工厂要图纸才能下单 | 第 3 段之后：SVG/PDF 三视图 |
| 曲面能力弱（无 sweep/offset/变截面放样） | 复杂外形做不出 | 第 2 段：补 3–5 个算子 |
| 交互重：报错是字符串，参数面板无引导 | 非专业用户卡住 | 第 4 段：错误分级 + 建议动作 |

## 5. 五段路线（每段都以“可演示”为完成标准）

1. **可信底座（已完成）**：六项验收层 + 多实体/装配 + 干涉体积 + 概念流程自修复。
2. **形状能力**：`sweep`（沿路径扫掠）、`offset_face`/`thicken`、变截面 loft（多截面不同点数用桥接）、
   以及 `helix`（弹簧/螺纹外观）。完成标准：能做出“手柄/机箱/支架类”的过渡与扫掠件。
3. **交付物**：GLB/3MF 按钮、三视图 SVG（正/俯/左 + 简单尺寸标注）、物料清单（BOM，装配体）。
4. **工作台**：一句话+图入口、六项验收面板（红/黄/绿）、装配树与干涉列表、错误分级与建议动作。
5. **装配语义**：配合类型（贴合/同轴/距离/角度）、爆炸图、装配级验收（干涉=0、间隙≥x）。

## 6. 明确不做（第一版）

- 不做完整草图约束求解器的重写（现有 `backend/parametric/sketch_solver.py` 够用）。
- 不做云端协同/版本管理。
- 不做制造级公差与 GD&T。
- 不追求“任意照片 → 精确复刻”，图片只用于比例与结构参考（写进 assumptions）。

## 7. 演示脚本（销售用）

1. 打开工作台，输入“一个 120×80 的安装板，四角 M6 孔，中间 Ø40 沉孔”，得到特征树 + 验收全绿。
2. 把板厚从 10 改到 6，孔位与沉孔跟着动（参数联动），验收仍通过。
3. 上传一张手绘草图，加一句“做成这个样子”，得到概念模型（多实体时按装配返回）。
4. 同一个页面导 STEP（给工厂）、GLB（给客户看）、3MF（给打印）。
5. 故意把孔径改成 Ø8 但模型没重画——验收面板红色标出“孔径不符”，演示“它会自己核对”。

## 8. 进度（2026-10-22 · goal 第 2 轮）

已完成并可演示：

- **工作台「验收」面板**：构建后按六项检查显示绿/红/黄，未测项写明原因（`index.html` 的 `renderAcceptance`）。
- **一句话概念模型按钮**：直接调 `/api/concept/build`；不填尺寸时按公开比例假设，规划器反问尺寸会自动重试一次，
  失败把 trace 末条错误写进界面（`requestConcept`）。
- **GLB / 3MF 真正可下载**：后端 `/api/export/{id}` 与 `/api/assembly/export/{id}` 支持四种格式并给正确媒体类型；
  前端构建默认请求全部格式，`buildResult.files` 自动生成下载链接。
- **错误分级**：诊断按 code 追加可执行动作（`FINAL_MULTI_SOLID`→改用装配/概念模式，`CUT_NO_EFFECT`→查刀具，
  `EXTENT_LIMIT`→按比例缩放，`LOFT_FAILED`→截面点数/绕向一致…）。
- **后端能力**：`loft` 算子、概念模式接受、多实体回落（`multi_body`）、装配与干涉体积、六项验收、规划失败落盘。
- **测试**：全量 891 passed / 1 skipped（新增 mesh_export 6 例、concept_flow 8 例、multi_body 3 例、assembly 8 例）。

下一轮（第 3 轮）要做的：装配树与干涉列表进面板 → 三视图 SVG → 装配 BOM。

## 9. 进度（2026-10-22 · goal 第 3 轮）

- **拓扑愈合（`backend/repair.py`）**：`ShapeFix_Shape` 只用来收口，不自作主张——
  修补后必须“自由边归零 + 有效单实体 + 体积变化 ≤0.5%”，三条全过才采用并把变化写进 warnings；
  否则保留原实体并写明原因，验收继续如实报自由边。实测：闭合实体 `attempted=False`；
  开口面修补后仍 4 条自由边 → `changed=False`、理由“保留原实体”。
- **三视图 SVG（`backend/views.py`）**：B-Rep 边逐条离散（直线 2 点、曲线 24 点）后正交投影，
  出一张 1180×460 的图框：主视图 / 俯视图 / 左视图 + 整体包络尺寸 + 说明“未做隐藏线消除”。
  接入构建导出后，`export` 支持 `svg`，`/api/export/{id}?format=svg` 返回 `image/svg+xml`。
  实测 120×80×10 四孔板：15 424 字节、72 条 polyline、标注 `120 × 10` / `120 × 80` / `80 × 10`。
- **导出白名单**扩到 `mesh/step/stl/glb/3mf/svg`：`backend/dsl.py`、`backend/main.py`、
  `backend/jobs.py`、前端三处默认导出列表同步；`max_length` 6。

下一轮：装配树与干涉列表进面板 → 装配 BOM → sweep/扫掠形状。

## 10. 进度（2026-10-22 · goal 第 4 轮）

- **装配 BOM（`backend/bom.py`）**：`resolve_density()` 收录 steel/stainless/aluminum/brass/abs/pla/nylon/petg
  八种密度（kg/mm³）；未收录材料回落到 steel 并在 `notes` 里写明“按 steel 估算”，不静默冒充。
  `bom_rows()` 逐件输出 `item/id/name/material/density/volumeMm3/massKg/bboxMm/placement`；
  `bom_summary()` 给件数、总体积、总质量与按材料分组的质量；`render_bom_csv()` 出带表头与“合计”行的 CSV，
  含逗号/引号的名称按 CSV 规则加引号。
- **接入装配**：`build_assembly(bodies, exports, materials=None)` 在结果里新增 `bom`（rows/summary/notes/csv）；
  `AssemblyRequest` 增 `materials: dict[str, str]`，路由透传。实测两件 20×20×10：`totalVolumeMm3=8000`、
  `aluminum` 件 `massKg=4000×2.70e-6`、CSV 四行（表头 + 2 件 + 合计）。
- 测试：`tests/test_bom.py` 5 例全绿（材料质量、未知材料回落、汇总与 CSV、逗号名称转义、装配结果内嵌 BOM）。

下一轮：装配入口（把当前零件 “加入装配” + 放置参数 + 干涉列表）→ 三视图尺寸链 → sweep/扫掠。

## 11. 进度（2026-10-22 · goal 第 5 轮）

- **装配工作台（`index.html`）**：验收面板下方新增“装配”区——放置 X/Y/Z（mm）、材料下拉
  （钢/铝/不锈钢/黄铜/ABS/PLA/尼龙/PETG）、“加入当前零件”“计算装配 / 干涉”“清空”三个按钮；
  加入后显示装配树（`序号. 名称 · 材料 · @(x, y, z) mm`）。
- **装配结果**：调 `POST /api/assembly/build`（带 `materials` 与 `export:["mesh","step"]`），
  显示“N 件、包络 A × B × C mm、几件计入 BOM”、干涉逐条（`a ↔ b：体积 mm³`，无干涉时写明体积容差）、
  BOM 逐行（件号 / 材料 / 体积 / 质量）与合计行；材料未收录时把 `notes` 原样显示，不隐藏假设。
- **测试**：新增 `tests/test_workbench_ui.py`（4 例，`smoke`）锁住前端契约——概念入口 `#conceptBtn` + `'/api/concept/build'`、
  验收面板三态、装配区控件与 `'/api/assembly/build'` + `renderAssemblyResult`、错误码动作映射；
  `node --check` 通过（3 个 script 块拼接后语法正确），既有 `node tests/frontend_regression.cjs` **13/13 passed** 无回归。

下一轮：三视图尺寸链（孔位/外形标注）→ 装配配合（贴合/同轴）→ sweep/offset 形状能力。

## 12. 进度（2026-10-22 · goal 第 6 轮）

- **三视图尺寸链（`backend/views.py`）**：每格视图现在带真正的尺寸线——
  `_dimension_line()` 画尺寸线 + 两端 45° 箭头 + 数值（横排文字居中、竖排文字贴线），
  主视图标宽/高、俯视图标宽/深、左视图标深/高，取代原来“页脚一行 `120 × 80`”的做法。
- **孔位标注**：`geometry_checks.hole_instances(document)` 把文档声明的圆柱切除
  （含 `linear_pattern` 展开）解析成 `{diameterMm, x, y}`，去重后送进图纸。
  俯视图为每个孔画红色中心十字 + `Ø6.6`，并从孔心引出虚线到两条尺寸链，
  标注“距最小角点”的 X / Y（上限 8 处，超出时写明“孔位标注仅显示前 8 处”）。
- **契约**：`render_three_views(shape, *, title, scale_note, units, holes=None)`；
  不传 `holes` 时仍是纯线框 + 整体尺寸，页脚写“尺寸为整体包络”；
  传了就在页脚说明“孔位为文档声明的圆柱切除（相对最小角点）”——量不到的不画。
- **接入**：`build_generated` 的 `svg` 导出改为
  `render_three_views(shape, title=document.name, holes=hole_instances(document.model_dump(mode="json")))`。

### 实测

- 用例（`tests/test_views.py` 7 例）：三视图分组与尺寸数值、孔位标注（两个 Ø6.6 + 坐标 15/105/70）、
  8 处上限与提示语、无孔时保持纯线框、`build_generated(..., exports=("mesh","svg"))` 产物含 `Ø6.6`、
  愈合两例（闭合不尝试 / 开口不冒充成功）。
- HTTP（`tmp/api_svg_dim.py`）：`status ok`，`GET /api/export/<id>?format=svg` →
  **`image/svg+xml`、23 432 字节**，`Ø6.6` 4 处，尺寸数值序列
  `120, 10, 15, 10, 105, 10, 15, 70, 105, 70, 120, 80, 80, 10`（整体 + 每孔 X/Y）。

下一轮：装配配合（贴合/同轴/距离）→ sweep/offset → 装配级验收（干涉=0、间隙阈值）。

## 13. 进度（2026-10-22 · goal 第 7 轮）

### 装配配合（`backend/assembly.py`）

四种配合，语义写死在代码里，不靠猜：

| kind | 做什么 | 怎么验证 |
| --- | --- | --- |
| `coincident` 贴合 | b 贴到 a 的 `axis` 正方向面，另两轴居中 | 实测 `b.min[axis] - a.max[axis]` 与 0 差 ≤ 0.05 mm |
| `distance` 距离 | b 与 a 沿 `axis` 留 value 间隙 | 同上，目标值 = value |
| `concentric` 同轴 | b 与 a 在垂直于 `axis` 的两轴上对中 | 实测轴线偏心 ≤ 0.05 mm |
| `angle` 角度 | 把 b 绕 `axis` 的放置角度设为 value | **报 unverified**：只记录放置角，未从几何反解 |

- 新增 `MATE_TOLERANCE_MM = 0.05`、`Mate` 模型（`kind/a/b/axis/value`）、
  `_rotate_point` / `_rotated_bounds` / `_placed_bounds`（把包络按先旋转后平移搬到装配坐标）、
  `_derive_placements`（按顺序求解 b 的放置，后一条配合覆盖前一条）、`_check_mates`（放置后实测）。
- 配合只推导“被指名的 b”，未参与配合的零件保持原始放置；返回里每个零件带 `placementDerived` 标记。
- 配合引用了不存在的零件/同一零件 → `ASSEMBLY_INVALID`，整体 recipe 报错，不返回半成品。

### 装配级验收（`acceptance`）

- `interferenceFree` / `interferenceCount`：沿用 `intersect().Volume()`，容差 0.01 mm³。
- `matesOk` / `failedMates`：只要有 fail 的配合就列出 id。
- `clearanceMm`（阈值，可为 `None`）/ `minClearanceMm`（实测最近距离，`BRepExtrema_DistShapeShape`）/
  `clearanceOk`；某对零件贴死时间隙为 0，会被判不满足阈值——这是真实结论，不美化成“接触即通过”。
- 汇总 `status`：任一干涉 / 任一配合 fail / `clearanceOk is False` → `fail`，否则 `pass`。

### 界面

- 装配区新增：配合类型（贴合/同轴/距离/角度）、基准件、装配件、轴向、值、最小间隙、添加/清除配合，
  配合列表逐条显示；`runAssembly` 把 `mates` 与 `clearanceMm` 一起提交。
- 结果区在干涉列表后追加“配合检查 N 条”（通过/不通过/未测 + detail）与
  “装配验收：通过/不通过 · 干涉 n 处 · 最小间隙 x / 阈值 y · 配合未通过：…”一行。

### 实测

- 单元格测试 `tests/test_mates.py` 7 例：贴合落座 + 两轴居中、距离 12.5 间隙、同轴把 77/-55 的凸台拉回原点、
  后一条配合推翻前一条 → 前者 fail 且 `acceptance.status=fail`、角度配合报 unverified、
  间隙阈值 3 mm 对重叠件判 `clearanceOk=false`、引用缺失零件报 `ASSEMBLY_INVALID`。
- HTTP（`tmp/api_mates.py`）：底板 100×80×10（铝）+ 凸台 40×30×20（钢），贴合 + 15° 角度 +
  阈值 0.5 mm → `mates=[('coincident','pass',0.0),('angle','unverified',None)]`，
  `acceptance={interferenceFree:true, matesOk:true, minClearanceMm:0.0, clearanceOk:false, status:'fail'}`，
  凸台 `z-min=10.0`、`placementDerived=true`，BOM 合计 0.4044 kg。
- 前端：`node --check` 三个 script 块全通过，`node tests/frontend_regression.cjs` 13/13。

下一轮：sweep/扫掠 + offset/thicken → 变截面 loft → 爆炸图。

## 14. 进度（2026-10-22 · goal 第 8 轮）

### 新增两个形状算子

| 算子 | 参数 | 用途 | 失败方式 |
| --- | --- | --- | --- |
| `sweep` 扫掠 | `profile`（3–512 点二维闭合截面）+ `path`（2–64 点三维折线）+ `position` | 管路、扶手、导轨、线槽、边框、密封条 | 截面不垂直/路径自交/急弯 → `SWEEP_FAILED`，建议改 loft 或拆段 |
| `offset` 偏置 | `distance`（mm，正=外扩、负=内缩，绝对值 0.01–2000）+ 1 个输入实体 | 配合间隙、等壁厚、装配让位、打印补偿 | 内缩到消失/自交 → `OFFSET_FAILED`，建议减小距离或改 `shell` |

- 校验（`backend/generative_schema.py`）：`profile` 复用闭合多边形校验（自交、重复点、±2000 限制）；
  `path` 要求 2–64 点、坐标 ±2000、**相邻点不重合**；`offset` 的 `distance` 单独放宽到“绝对值”区间，
  且必须是 1 个输入，否则在 schema 阶段就拒绝。
- 执行（`backend/generative_engine.py`）：`cq.Solid.sweep(profile_wire, [], path_wire, makeSolid=True,
  isFrenet=False, transitionMode="right")`——**必须先试这个组合**：`isFrenet=True` 在直角折线上会返回
  `isValid()=False` 的实体（体积还是对的，属于“看着像、实际无效”，验收层会拦），
  `transitionMode="transformed"` 同样无效；斜接（right）模式下 90° 拐角合法。
- 偏置走 `BRepOffsetAPI_MakeOffsetShape().PerformByJoin(shape, distance, 1e-5, BRepOffset_Skin,
  False, False, GeomAbs_Arc)`；`Shape.cast` 在空结果上会抛异常，必须和 `IsDone()` 一起包进 try，
  否则报“无法识别 KernelError”的通用错误而不是 `OFFSET_FAILED`。
- 包络：`_feature_bounds` 里 sweep 用“路径包围盒 + 截面最大半径”做保守上限（只服务 2000 mm 守卫），
  offset 用“父包络 + |distance|”。**验收层的 `envelope` 对 sweep 仍报 unverified**，不假装量过。

### 实测

- `tests/test_sweep_offset.py` 8 例全绿：L 形扫掠（10×4 截面 + 40 mm 两段）体积 **3200 mm³ 精确**、
  包络 45×4×45、`isValid()=True`；`position` 平移生效；路径重合点被拒（“相邻点不能重合”）；
  包络不伪造；外扩 1 mm → 10592.68 mm³、内缩 1 mm → 5832 mm³；内缩 6 mm 报 `OFFSET_FAILED`；
  `distance=0` 被 schema 拒；二输入被 schema 拒。
- `tests/parametric/test_api.py` 的契约条数 15 → 17（新增 `legacy.sweep`、`legacy.offset`），
  `tests/parametric` 189 passed。
- 提示词（`backend/model_provider.py`）补三段：sweep 的适用场景与“急弯改 loft”，
  offset 的适用场景与“内缩消失会报 OFFSET_FAILED”，以及两者对 2000 mm 限制的说明。

### 孔位/孔径判据在同一轮收紧

- 圆柱只切缺口时（U 形缺口、边缘切边）留下的是**开口圆弧**，不是闭合圆。两处检查现在都只认
  `edge.IsClosed()` 的闭合圆边：
  - `holes`：标称孔缺失且实体上没有任何闭合圆边 → **unverified**（“判断为缺口/切边而非孔，孔径未测”）；
    只有“存在闭合圆边但直径不对/数量不够”才 fail。
  - `holePositions`：`absent`（没有该直径圆边）报 unverified，`wrong`（圆边在、位置不符）才 fail。
- 实测：板边圆柱（x=50）→ `holes=unverified, holePositions=unverified`、`openCircularArcs=2`；
  板内通孔（x=0）→ 两项均 pass、`circleRadii={"10.000":2}`；HTTP `/api/build` 返回同样结论。
- `tests/test_geometry_checks.py` 现 **12 例**（新增缺口 / 通孔两例）。

下一轮：变截面 loft（截面点数不同时的过渡规则）→ 爆炸图 → 修复前后比对。

## 15. 进度（2026-10-22 · goal 第 9 轮：爆炸视图）

### 爆炸是视图状态，不是几何状态

`POST /api/assembly/build` 新增两个字段：

| 字段 | 含义 |
| --- | --- |
| `explode` | 爆炸距离（mm，0–2000，缺省 null 表示不爆炸） |
| `explodeMode` | `radial`（缺省，沿“零件中心→装配中心”反方向）/ `x` / `y` / `z`（沿该轴正负方向） |

返回新增 `explodeMm`、`explodeMode`、`explodeVectors`（每个零件实际位移，mm）。
**关键约束**：爆炸只影响 SVG 视图，`interferences`、`mates`、`acceptance`、`assemblyBBoxMm`
全部仍在**装配状态**下计算——所以爆炸图不会把“装在一起会撞”的事实藏起来，
测试里直接把爆炸前后的 `interferences`/`acceptance`/`assemblyBBoxMm` 断言为完全相等。

### 与三视图共用一套绘制

爆炸视图没有单独写画布，而是把各零件按位移向量平移后重新组成 `Compound`，交给已有的
`render_three_views()`：因此它自动获得尺寸链、视图分组和 `image/svg+xml` 类型；
标题变“爆炸视图”，页脚注明“爆炸距离 N mm，按 <方向> 方向分离；几何与干涉仍在装配状态下计算”。

### 实测

- `tests/test_explode.py` 6 例全绿：上下叠放两板 `explode=25` → `lower[2] < 0 < upper[2]` 且相距 50 mm；
  爆炸前后干涉/验收/包络完全一致；`explodeMode="z"` 时向量只沿 z；SVG 含“爆炸视图”与“爆炸距离 30 mm”；
  无爆炸时 `explodeVectors == {}`；`explode=-5` 被拒；工作台确实提交 `explode`/`explodeMode` 并请求 svg。
- HTTP 实测（120×80×10 底板 + 40×40×20 凸台，`explode=30`）：`explodeVectors={"lower":[0,0,-30],"upper":[0,0,30]}`、
  `interferences=[]`、`acceptance.status="pass"`、`GET …?format=svg` 返回 `image/svg+xml` 10 868 字节、
  72 条 polyline、标题含“爆炸视图”。
- 工作台：装配区新增“爆炸距离 / 爆炸方向”两个控件；结果区多一行“爆炸视图（SVG）”下载链接；
  `node --check` 通过、`node tests/frontend_regression.cjs` 13/13。

## 16. 进度（2026-10-22 · goal 第 10 轮）：变截面放样

### 为什么需要

之前的 `loft` 要求所有截面点数相同，等于把“圆接到方”“瓶身到瓶口”这类过渡挡在门外——而概念建模最常画的就是这种东西。
现在每层截面可以自由点数（3–128），执行器按周长重采样到统一点数后再放样。

### 重采样规则（`backend/generative_engine.py:_resample_closed`）

- 目标点数 `min(max(各层最大点数, 12), 128)`——圆给 24 点、矩形给 4 点，最终都变成 24 点。
- 点数足够时按**边长配额**分配，每条边至少 1 点，**保留原顶点**：
  正方形 4 点 → 16 点时四角仍在、周长仍是 280 mm（纯等弧长采样会切角，只剩 271.9 mm，这是初版踩的坑）。
- 点数不足时退化为等弧长采样，保证仍能闭合。
- 截面退化为一点时报 `LOFT_FAILED`，提示改尺寸或检查坐标。

### 语义与提示词

- `operation_contract().semantics["loft"]` 改为：sections may have different point counts (each is resampled along its perimeter to a common count)。
- 规划提示词：各层点数可不同（圆用 16–32 点、方用 4 点即可），相邻跨度太大时补中间截面。

### 实测

- `tests/test_loft.py` 8 例全绿，其中：
  - Ø60 圆 → 90×40 → 80×36 三段放样：`status ok`、单实体、`bboxMm.z=60`（该例 levels 为 0/30/60）；
  - 重采样：16 点全部落在正方形边上、周长 280.0、首点与原顶点重合；
  - 退化截面（三点重合）在进入内核前就被 schema 拒绝。
- HTTP 实测（`tmp/api_variable_loft.py`，Ø60 圆 → 90×40 → 80×36，levels 0/40/90）：
  `HTTP 200`、`status ok`、单实体、`bbox {x:93.3, y:60.0, z:90.0}`、`volume 301 523.4 mm³`；
  六项检查 `solid pass / topology pass`，`envelope` 报 unverified（含放样，曲面外插），
  `timings {featureGraphMs:51.3, validationMs:26.4, dimensionCheckMs:137.6, meshMs:71.9, exportMs:115.9}`，
  `files` 含 step 与 svg（88 716 字节、`image/svg+xml`）。

### 已知限制

- 平滑放样过尖角会外插（本例 x 从 90 涨到 93.3），所以包络检查对含放样的文档只报 unverified，不冒充精确。
- 中间层不做 C1 连续性控制，`ruled=True`（直纹）尚未作为参数开放。

下一轮：修复前后“应保持不变项”比对 → 缓存预热与耗时可见。

## 17. 进度（2026-10-22 · goal 第 11 轮）：修复前后“应保持不变项”

### 要解决的问题

自动修复最大的风险不是修不好，而是**悄悄改好了别的东西**：为了消掉两条自由边，把壁厚从 3 mm 改成 2.6 mm，构建依然“成功”。
这一轮实现的不是新几何，而是**把“没变”变成可以看的一句话**。

### 实现（`backend/regression.py`）

- `snapshot(result)` 从一次构建结果里抽可比数值：`volumeMm3`、`bboxMm{x,y,z}`、`solidCount`、`freeEdges`、`holeDiameters`（来自验收层的 `measurements.circleRadii`）。
- `compare_invariants(before, after, *, volume_tolerance_pct=1.0, bbox_tolerance_mm=0.05)`：
  逐项输出 `{id,label,before,after,delta,status}`，`status ∈ kept|changed`；
  汇总 `status ∈ kept|changed|unknown`（两边没有可比数值时是 unknown，不冒充“没变”）。
  判据：体积相对变化 ≤1%、包络每轴 ≤0.05 mm、实体数相等、自由边不增加、孔径分布不变。
- `describe(report)` 生成一句中文，例如“修复改变了 2 项应保持不变的值：体积 1000 → 1200（+20.00%）；包络 x 100 → 100.5（+0.500 mm）”。

### 接入概念流程（`backend/concept.py`）

- 每轮构建成功时存一份 `snapshot`；发生修复后再构建成功时，与上一份比对，结果写入 `trace` 的 `{"stage":"regression","status":…,"summary":…}`，
  并在 `result.warnings` 追加该句；`concept_build` 的返回体新增 `"regression"`（含 `changes` 明细）。
- 只在“确实修复过”时比对——首轮就通过的构建不会出现这条记录，避免噪音。

### 实测

- `tests/test_regression.py` 8 例全绿：快照字段、完全相同 → kept、体积 +2% → changed 且 delta `+2.00%`、+0.5% → kept、
  包络 +0.5 mm → changed（`+0.500 mm`）、自由边 0→2 与孔数 4→2 同时报、失败构建 → unknown、
  以及概念流程里“首轮验收失败 → 修复后体积 +20%”会写进 warnings 且 trace 有 regression 段。
- 前端：`requestConcept()` 成功分支把 `regression.summary` 追加到状态栏，`changed` 时同时显示在错误行（黄色语气）；
  `node --check` 通过、`node tests/frontend_regression.cjs` 13/13。

### 边界

- 比对的是**数值不变量**，不是几何同构：形状可以从圆变成方而体积恰好不变；这类变化要靠三视图对照人工确认。
- 容差是设计决策（1% / 0.05 mm）：钣金、注塑件若需要更严，应按项目改写而不是全局收紧。

## 18. 进度（2026-10-22 · goal 第 12 轮）：缓存计数与耗时可见

### 为什么要做

“慢”是问卷里被全选的痛点之一，但此前只有后端的 `stats.timings`，界面上看不到；缓存命中也只体现在单个特征的 `cacheHit` 上，
无法回答“第二次改一个参数重建，到底省了多少”。

### 实现

- `backend/generative_engine.py`：新增模块级 `_cache_hits` / `_cache_misses`（`execute_graph` 内 `global` 声明后递增），
  `generated_cache_info()` 返回 `{entries, maxEntries, hits, misses, lookups, hitRate}`，`clear_generated_cache()` 清零计数。
- `backend/main.py`：`GET /api/cache` 返回上述信息；`POST /api/cache/clear` 清空并返回新状态。
- 前端：验收面板下新增 `#buildTimings` 行，`renderTimings(result)` 把
  `stats.timings` 渲染成“特征图 12 ms · 校验 8 ms · 自检 38 ms · 网格 85 ms · 导出 56 ms”，
  并在 `stats.cacheHits>0` 时追加“缓存命中 N 个特征”；构建清空或失败时该行自动清空。

### 实测

- 同一文档连续构建两次：第一次 `cacheHits=0`，第二次 `cacheHits=3`（板、孔、切割全部命中），
  `GET /api/cache` 返回 `hits=3 misses=3 entries=3 hitRate=0.5`。
- 只改一个参数（`w: 60→80`）：`misses=5 hits=1` —— 只有不依赖该参数的孔仍命中，切割因父哈希变化而重算，符合预期。
- 测试 `tests/test_cache.py` 3 例全绿（含端点读写与清零）。

### 说明

- 命中率是**进程内**的：重启后端即归零，不做持久化（跨重启的缓存属于下一阶段的磁盘缓存）。
- 缓存键包含算子参数、父哈希、内核版本与 `executorVersion`，因此升级内核会自动失效，不会读到旧几何。



