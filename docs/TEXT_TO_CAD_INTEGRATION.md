# text-to-cad（cadgen）× Aegis Studio 结合方案

> 目标：让 Aegis Studio 用上 [earthtojake/text-to-cad](https://github.com/earthtojake/text-to-cad) 的能力，
> 而不是替换掉现有的 CadQuery 生成链。
> 本文所有数字均为本机实测（Windows 11 / Python 3.12.2 + CadQuery 2.8.0 / cadgen 0.7.26 / OCP 7.9）。

## 0. 结论

两者不是同类替换，而是两种建模范式：Aegis 是**声明式操作图**（14 个白名单算子，模型输出是数据），
text-to-cad 是**脚本式建模**（模型输出是可执行 Python，build123d + `@step`）。

最稳的结合是分层，按风险从低到高：

| 层 | 做什么 | 改动 | 建议 |
| --- | --- | --- | --- |
| L0 验收层 | 把“尺寸回验 / 拓扑健康 / 孔位”变成每次构建都跑的检查 | 新增 `backend/geometry_checks.py` + 1 处调用 | **已完成**，见 §2.L0 |
| L1 知识层 | 把 skills 里的建模/DFM/制图规则喂进规划提示词 | 只改 `backend/model_provider.py:_system_prompt()` | 先做，1 天 |
| L2 产线层 | cadgen 作为 STEP 后处理子进程（体检 / GLB / 3MF / 后续 DXF、工程图） | 新增 bridge + 1~2 个 API | **本次已跑通**，2~3 天 |
| L3 脚本后端 | build123d 脚本作为第二种建模 API（**不是第二内核**，详见 §2.L3） | 新执行路径或新算子 | 先评估"加算子"是否更划算 |
| L4 协议层 | `cadgen mcp` 与外部 agent 互操作 | 新进程 | 探索 |

**本次已完成**：L0 验收层 `backend/geometry_checks.py`（每次构建后自动量 6 项，27~30 ms）+
L2 的桥接层 `scripts/cadgen_bridge.py` + `scripts/setup_cadgen.ps1`，
并用 Aegis 自己导出的 STEP 验证了跨栈互通（温态 1.0~1.8 s）。

## 1. 两套系统的差异

| 维度 | Aegis Studio | text-to-cad / cadgen |
| --- | --- | --- |
| 模型表示 | `schemaVersion 2.0` 操作图（box/cylinder/polygon_extrude/revolve/union/cut/intersect/transform/fillet/chamfer/shell/pattern/thread） | Python 脚本（`from cadgen import build123d as bd`，`@step` 只声明不执行） |
| 执行方式 | 进程内 CadQuery 逐节点执行 + `_shape_cache`（键含 executorVersion） | 独立子进程 + 固定 Python 3.13 环境 |
| 安全模型 | 模型输出是**数据**，永不可执行 | 模型输出是**代码**（`if __name__ == "__main__"` 才构建） |
| 尺寸上限 | `EXTENT_LIMIT`：bbox 任一边 > 2000 mm 直接报错 | 无（实测 4400 mm 车架正常） |
| 主要产物 | mesh / STEP / STL + 边签名（供选边编辑） | STEP 为主，另有 STL / GLB / 3MF / DXF / URDF / SDF |
| 几何校验 | `validate()`：单实体、体积、bbox、`cadBoundsMm`；**已加** `geometry_checks.verify()` 做尺寸/孔位/壁厚/拓扑回验 | `step compile` + store gate + `doctor` |
| 运行环境 | CadQuery 2.8.0 + `cadquery-ocp` 7.9.3.1.1 / Python 3.12.2（`.venv`） | build123d 0.11.1 + `cadquery-ocp-novtk` 7.9.3.1.1 / Python 3.13（621 MB） |
| 交互面 | Web 视口、参数面板、选边编辑、作业队列 | CLI、skills、cadgen viewer、MCP |

关键点：**两者是同一个几何内核**。Aegis 的 CadQuery 和 cadgen 的 build123d 都是 OCCT 的 Python 绑定（OCP），
版本同为 **7.9.3.1.1**，差别只是打包变体：Aegis 用 `cadquery-ocp`（带 VTK），cadgen 用 `cadquery-ocp-novtk`（不带 VTK）。
所以：

- STEP 往返语义完全一致，不存在"内核翻译"损耗；
- "第二内核"这个说法不成立——它不会给出独立的几何判据，OCCT 的 bug 两边同时存在；
- 但两个 venv 各自带一份 OCP 的 DLL，**仍必须进程隔离**，不能把两份 OCP 装进同一个解释器。

## 2. 五个结合点

### L0 验收层：把“建模对不对”变成可测量的检查（已完成）

text-to-cad 里真正值得吸收的不是 build123d，而是它那套**验收纪律**：

- “Verify the specified dimensions against saved geometry using Python measurements,
  or explicitly report those not verified.”（`cad/references/cad-brief.md`）
- “计算失败不等于通过，未测的关系没有结论。”（`cad/references/inspection-and-validation.md`）
- “视觉疑虑必须转成显式几何检查后才能声称解决。”（同上）

Aegis 原来的验收只到 `backend/kernel/cadquery_occt.py:336` 的 `validate()`：
`valid` / `solidCount` / `volumeMm3` / `bboxMm` / `cadBoundsMm` / `edges`。
也就是说**只回答“能不能建出一个有效实体”，不回答“尺寸对不对、孔在不在位、有没有薄壁、有没有破面”**。

新增 `backend/geometry_checks.py`（纯函数，进程内 CadQuery/OCP，不依赖 cadgen 子进程），
`verify(document, shape)` 每次构建跑 6 项：

| 检查 | 判据 | 能测出的典型问题 |
| --- | --- | --- |
| `solid` 有效单实体 | `isValid` + `Solids()==1` + `Volume()>0` | 多实体、空体、无效 BRep |
| `envelope` 包络尺寸 | 由操作图推导**标称包络**，实测超出即 fail，小于只报 unverified | 单位错、基元尺寸错、拉伸方向错、零件做大了 |
| `holes` 孔径与数量 | 标称孔（cut 工具子树里的 cylinder）vs 实体圆边半径统计 | 孔径错（Ø8 画成 Ø6.6）、漏孔、多孔 |
| `holePositions` 孔位 | 标称孔心 vs 圆边 `arcCenter()`，位置容差 0.05 mm | 阵列间距错、孔打偏、坐标错 |
| `wall` 壁厚/最小间距 | 声明了 `shell` 时必须 ≥ 声明厚度（容差 0.05 mm）；未声明报 unverified | 抽壳过薄、加强筋贴太近 |
| `topology` 拓扑闭合 | 自由边数必须为 0（`TopExp.MapShapesAndAncestors` 数每边相邻面） | 断开的壳、丢面、非流形 |

语义上刻意区分三态：`pass` / `fail` / `unverified`。**只有 fail 才算问题**，
测不到就如实报 unverified（例如文档没声明壁厚、切除工具含圆形阵列），不制造假阳性——
这一条直接来自 text-to-cad 的“不编造默认值”原则。

实测（`tmp/demo_verify.py`，120×80×10 板 + Ø40 中心孔 + 4×Ø6.6 角孔）：

```json
{"status":"pass","passed":5,"failed":0,"unverified":1,
 "checks":[{"id":"envelope","status":"pass","detail":"实测包络与标称包络一致（容差 ±0.01 mm）"},
           {"id":"holePositions","status":"pass","detail":"5 个标称孔的孔径与位置均一致"},
           {"id":"wall","status":"unverified","detail":"文档未声明壁厚，未做面间距测量；如需复核请显式给出壁厚"}]}
```

同一实体、把文档改成“Ø8 角孔、50 mm 间距”（模型没重画）后立刻变成：

```text
holes         fail  孔径/孔数不符：Ø8 需要 4 处，实测圆形边仅 0 条；另有未声明的圆边直径 [6.6]
holePositions fail  孔位不符：Ø8 @(-48,-32) 未找到对应圆边; Ø8 @(2,-32) …（共 4 处）
→ 发现 2 项不符，1 项未测
```

接入点只有一处：`backend/generative_engine.py` 的 `build_generated()`，
在 `adapter.validate(shape)` 之后调用 `verify_dimensions(..., known_valid=final_info["valid"])`
（复用已经算过的 BRepCheck），结果进响应的 `dimensionChecks` 与 `stats.timings.dimensionCheckMs`。
构建失败**不阻断**——先观察误报率，再决定是否在导出 STEP 前加硬门槛。

成本：该零件 `verify` 中位 **30.4 ms**（全新 BRepCheck）/**26.7 ms**（复用合法性结果）；
真实 `/api/build` 一次：`dimensionCheckMs` 38.3 ms，同一响应里 `meshMs` 85.1 ms、`exportMs` 56.4 ms
——**验收开销比网格化还小**。壁厚测量只在声明了 `shell` 时才做（面距是 O(n²)，已用 600 对面上限保护）。

尚未覆盖（后续路线图）：间隙/干涉（`BRepExtrema_DistShapeShape` + 布尔交体量）、
质量属性（`mass_properties`）、拔模角/刀具可达性（DFM）、以及**修复后“应保持不变项”的前后对比**。

### L1 知识层：技能文本进提示词

`backend/model_provider.py:63` 的 `_system_prompt()` 是唯一稳定的知识注入点（中文系统提示 + JSON 操作图契约）。
可以把 `C:\Users\win\.dsh\skills\cad\references\` 里的设计规则压缩成 1~2 段附加说明，例如：

- 孔：孔径取标准钻头序列，孔口倒角 0.5×45°，盲孔深度 ≤ 3×D；
- 壁厚：注塑 1.5~3 mm，机加工最小 0.8 mm；
- 圆角：内圆角 ≥ 刀具半径，外圆角先大后小；
- 单位：所有尺寸 mm，角度 deg，坐标系 Z 向上。

收益是规划质量（少出无效几何、少触发本地 DSL 校验失败重试），风险几乎为零，不影响现有链路。

### L2 产线层：cadgen 作为 STEP 后处理（已跑通）

cadgen 不参与建模，只吃 Aegis 已经产出的 `backend/exports/<buildId>.step`：

| 能力 | 命令 | 价值 |
| --- | --- | --- |
| STEP 体检 | `cadgen step compile <step>` | 跨进程读回判据：文件能否被"另一个 OCP 打包变体"完整读回并可缓存（不是独立内核） |
| GLB 导出 | `cadgen glb build <step> <out.glb>` | Web/mobile 端渲染、three.js 直接吃 |
| 3MF 导出 | `cadgen 3mf build ...` | 3D 打印切片（保留颜色/材料语义） |
| STL 导出 | `cadgen stl build ...` | 与现有 STL 互相对照（不同的网格化实现） |
| DXF 展开 | `dxf` skill | 钣金件展开图（需先有曲面展开语义） |
| 工程图 | `engineering-drawing` skill | 三视图 / 剖视 / 尺寸标注 → SVG/PDF |
| DFM 检查 | `dfm` / `dfm-check` skill | 壁厚、深孔、刀具可达性报告 |

### L3 脚本后端：同一内核下的第二种建模 API

先纠正一个容易搞错的点：**这不是"第二内核"**。cadgen 的 `build123d` 底下就是 OCCT（`cadquery-ocp-novtk` 7.9.3.1.1），
和 Aegis 的 CadQuery 用的是同一版本、同一 B-Rep 实现。换过去得到的是"另一种写模型的 API 和另一种执行方式"，
不是"另一套几何判定"。

那 L3 真正的价值只剩两条，而且都有更便宜的替代：

| 想要的 | 用 cadgen 脚本后端 | 更便宜的替代 |
| --- | --- | --- |
| 操作图表达不了的形状（放样 / 扫掠 / 变截面 / 螺旋） | LLM 写 build123d 脚本，cadgen 执行 | **在 `generative_engine.py` 里加 3~5 个算子**（loft/sweep/offset/loft_between_sections），同一 OCCT，同一套缓存、边签名、参数面板 |
| 突破 `EXTENT_LIMIT` 2000 mm | 天然无限制 | 把 2000 改成可配置上限（前面加个"大件模式"开关），十分钟的事 |

也就是说：**真正卡住你的是操作图算子不够、上限太死，不是内核不够**。加算子比引入第二条执行栈划算得多：
不引入代码执行风险、不需要维护两套几何真源、选边编辑和参数化面板继续可用。

只有当"操作图 + 加算子"仍然覆盖不了用户的自然语言需求（例如需要真正的自由曲面拟合、网格反求、
或者需要 G-code / URDF 这类 cadgen 生态自带的下游格式）时，才值得上脚本后端：

`backend/kernel/base.py` 的 `KernelAdapter` 契约确实留了口子（`shape` 故意是 `Any`）：

```python
class CadgenAdapter(KernelAdapter):
    name = "cadgen"

    @property
    def available(self) -> bool: ...        # 探测 scripts/cadgen_bridge.py doctor

    @property
    def versions(self) -> dict[str, str]: ...  # cadgen / python / OCP

    def build(self, template: str, model: dict, actions=None) -> KernelResult:
        # 1. 把 document 渲染成 build123d 脚本（模板化，不调用 LLM）
        # 2. 子进程跑 cadgen，产出 STEP
        # 3. bd.import_step 读回 shape（在 cadgen venv 内完成，返回 STEP 路径 + 摘要）
        ...

    def validate(self, shape) -> dict[str, Any]: ...   # 复用 CadQuery import_step + 统计
    def tessellate(self, shape) -> dict[str, Any]: ... # 复用现有 mesh 管线
    def export(self, shape, path, format) -> Path: ...
```

三个硬约束（不解决就不要上 L3）：

1. **单实体**：`build_generated()` 要求最终 single valid solid；cadgen 的脚本天然允许多实体，需要显式 union + 校验。
2. **边签名**：Aegis 的选边编辑依赖 `topology_edges(shape)` 的边签名（sha256(curve, 端点, 长度)），
   cadgen 的 mesh 不带这个结构，必须从 B-Rep 重新算。
3. **`EXTENT_LIMIT` 2000 mm**：L3 存在的理由之一是突破它，但这也意味着前端 bbox/相机/网格精度都要跟着放宽。

### L4 协议层：MCP

`cadgen mcp` 能把 CAD 能力以 MCP 暴露给 agent 宿主（Claude/Cursor 等）。
反向思路：Aegis 也可以把自己的 `/api/build` 包一层 MCP，让外部 agent 直接驱动 Aegis。
两者不冲突，属于"让工具互相调用"的长期路线。

### L5 装配与干涉（已完成）

`backend/assembly.py` + `POST /api/assembly/build` + `GET /api/assembly/export/{buildId}`。
每个 body 可以是一份完整的 v2.0 文档加一个 placement（先绕原点按 X→Y→Z 旋转、再平移），
各自走 `execute_graph` → 校验 → 网格化，然后两两做布尔交求**干涉体积**（`intersect().Volume()`），
`CONTACT_VOLUME_TOLERANCE_MM3 = 0.01` 让“面接触”不算干涉。装配体本身可导出 STEP/STL
（`cq.Compound.makeCompound`，因为内核 `adapter.export` 只接受单实体）。

实测三件装配（底板 + 凸台 + 螺钉通孔柱）：`assemblyBBoxMm.size = [420, 80, 50]`，
凸台下移 5 mm 后 `interferences = [{"a":"plate","b":"boss","volumeMm3":3534.292}]`——
正好是 π·15²·5，说明干涉量是**精确布尔体积**而不是包围盒重叠。
`tests/test_assembly.py` 8 例覆盖：分离/重叠/面接触/旋转先于平移/重复 id/非法文档整体失败/装配 STEP 含 2 实体/单件体积一致。

### L6 概念模式：放样 + 多实体 + 自动修复（已跑通）

车模这类需求过不了 Aegis 的两道坎：`MAX_EXTENT = 2000 mm`（真车 4700 mm 直接越界）
和“形状只有 box/cylinder/polygon/revolve”。已做两件事：

1. **`loft` 算子**（`sections` 2–16 个等点数闭合多边形 + 严格递增的 `levels`）：
   走 `cq.Wire.makePolygon` → `cq.Solid.makeLoft(ruled=False)` → 单一有效实体校验，
   失败报 `LOFT_FAILED` 并给“补中间截面/检查绕向”的建议；schema 校验点数一致、坐标 ±2000、levels 单调；
   包络回验（`geometry_checks`）已能覆盖 loft 件；规划提示词也加了用法与“概念模式”指令
   （模糊需求按公开比例建模、写 assumptions、warnings 标注“比例概念模型”）。
2. **概念车实测**（`tmp/concept_car.py`）：1:10 比例（470 mm 长）+ 5 层 8 点截面 loft 车身
   + 4 个 Ø70 车轮，`union` 成整车：`validate` 通过、`volume 10 636 143 mm³`、
   `bbox 197.9 × 477.3 × 168.7`、2228 三角形、547 ms、STEP 可导出。

已知待决策：loft 的 B 样条曲面会在截面之间**外插**（实测负 y 方向比截面包络多出约 3.6 mm），
所以“标称包络”对放样件只能算近似——已把包络判据改成“含 loft 时报 unverified 并说明外插”，避免误报 fail。

3. **概念模式（规划侧）**：`_is_concept_plan()` 判断“全部尺寸都是 assumed + 有 assumptions/warnings”的 plan
   视为概念模型：保留文档、把追问降级成 `规划器提示：…` 写进 warnings，不再因为没给工程尺寸就拒绝建模。
   提示词同时加入 0.01–2000 mm 的硬限制与“整车按 1:10（车长 470）/1:12（392）缩放并给 modelScale”的指令。
4. **多实体回落（几何侧）**：车模天然是装配体（4 个车轮不与车身相交），强求单实体必然失败。
   `build_generated(..., multi_body=True)` 允许返回 `parts[]`（逐实体 `tessellate`）并按 compound 导出 STEP/STL；
   验收层同步放宽：`solid` 判“有效多实体”、`envelope` 报 unverified（标称包络只对单件有意义）。
5. **概念流程**（`backend/concept.py`）：`concept_build(prompt)` = 规划 → 构建（单实体失败自动转多实体）
   → 若验收层报 fail 或内核报错，把诊断裁成修复协议字段后回灌 `repair_with_provider`，最多 `attempts` 轮；
   返回 `{status, result, plan, trace}`，`trace` 记录每轮 build 的 status/codes/失败检查，失败可解释。

概念车实测（`POST /api/concept/build`，prompt「给我设计个特斯拉的车模，能看出是辆轿车就行」）：
HTTP 200、一轮成功、`solidCount=1`、`bbox 470.0 × 211.0 × 92.0`、`volume 4 112 414 mm³`、
`buildMs 950.6`、STEP 可导出；验收层同时抓到一个**真缺陷**：`topology fail（2 条自由边，实体未闭合）`
——而 `adapter.validate()` 报 `valid=True`，说明六项检查确实比内核合法性强。

## 3. 已验证的实测数据

测试对象：`backend\exports\000c54591540.step`（Aegis 自己导出的法兰，27 KB）。

| 操作 | 通道 | 冷态 | 温态 | 产物 |
| --- | --- | --- | --- | --- |
| STEP 体检 | `.venv` python → bridge → cadgen.exe | — | **1.05 s** | store 内缓存 |
| STEP → GLB | 同上 | — | **1.17 s** | 6 036 B |
| STEP → STL | 同上 | 24.8 s（首次编译） | **1.8 s** | 7 484 B |
| STEP → PNG | uvx（全局环境） | 31.5 s | 5.77 s | 97 KB |

说明：
- **冷态 25 s 主要花在 store 首次编译**（把 OCP 几何固化成对象图），只发生一次；
  生产上用 `jobs.JobManager` 异步跑，前端轮询即可。
- **PNG 快照不纳入本方案**：`snapshot` 依赖 playwright 浏览器，装在本项目 venv 下会挂起（几分钟无输出）；
  uvx 全局环境可用，但作为服务依赖太脆。预览继续用 Aegis 自己的视口。
- 桥接层实测通过 Aegis 自己的 `.venv\Scripts\python.exe` 调用成功，不需要改 Aegis 的 Python 环境。

## 4. 落地文件

| 文件 | 作用 | 状态 |
| --- | --- | --- |
| `backend/geometry_checks.py` | L0 验收层：`verify()` 6 项尺寸/拓扑检查，纯进程内 OCP，无外部依赖 | **已接入** `generative_engine.build_generated()` |
| `tests/test_geometry_checks.py` | 9 个单元用例（pass/篡改后 fail/unverified 三态） | 全绿 |
| `backend/assembly.py` | L5 装配：placement 变换 + 成对干涉体积 + 装配体 STEP/STL 导出 | 已接入 `/api/assembly/build` |
| `tests/test_assembly.py` | 8 个用例（分离/重叠/面接触/旋转顺序/非法输入/装配导出） | 全绿 |
| `tests/test_loft.py` | 6 个用例（锥形实体/点数不一致/levels 非单调/参数引用/验收覆盖/cut 掏空） | 全绿 |
| `tmp/concept_car.py` | 概念车演示：1:10 loft 车身 + 四轮 + 验收 | 可运行 |
| `scripts/setup_cadgen.ps1` | 用 uv 在 `data/cadgen/venv` 装固定版本 cadgen（幂等，18 s，621 MB） | 已跑通 |
| `scripts/cadgen_bridge.py` | 纯标准库桥接：`validate` / `stl` / `glb` / `3mf` / `doctor`，全部 JSON 输出 | 已跑通 |
| `data/cadgen/store`、`data/cadgen/state` | 项目内隔离的 store 与状态，不碰 `%LOCALAPPDATA%` | 已 `.gitignore` |

后端接线（示例，未改动现有代码）：

```python
# backend/cadgen_analysis.py
from scripts.cadgen_bridge import validate_step, export_mesh, BridgeError

def analyze_export(step_path: str) -> dict:
    try:
        return validate_step(step_path)
    except BridgeError as exc:
        return exc.as_dict()
```

```python
# backend/main.py
@app.post("/api/analysis/step/{build_id}")
def analyze_step(build_id: str):
    path = EXPORT_DIR / f"{build_id}.step"       # 复用 jobs.EXPORT_PATTERN 校验
    return analyze_export(str(path))

@app.get("/api/export/{build_id}/glb")
def export_glb(build_id: str):
    out = EXPORT_DIR / f"{build_id}.glb"
    export_mesh(EXPORT_DIR / f"{build_id}.step", out, format="glb")
    return FileResponse(out, media_type="model/gltf-binary")
```

## 5. 风险与决策点

| 风险 | 说明 | 对策 |
| --- | --- | --- |
| 几何双真源 | 同一零件存在 Aegis B-Rep 与 cadgen 重新编译的对象 | cadgen 只读 STEP、只做后处理，不回写 document；L3 才需要面对 |
| 执行生成代码 | L3 意味着跑 LLM 写的 Python | 仅在 L3 启用；独立进程、无网络、超时、输入只读 |
| 依赖体积 | 621 MB venv + 首次 18 s 安装 | 安装放安装脚本，不放进仓库；`data/` 加 `.gitignore` |
| 冷启动 25 s | store 首次编译 | 走 jobs 异步；或首次构建后常驻一个 warm daemon |
| daemon 残留 | 本机曾出现 8 个 `cadgen.daemon` 进程（旧实验遗留） | bridge 强制 `CADGEN_DAEMON=0`，state/store 项目内隔离 |
| 遥测默认开 | cadgen 默认上传匿名使用统计 | `uvx cadgen telemetry off`（一次性） |
| 模型脚本编码 | cadgen 用 `read_text()` + `ast.parse`，非 ASCII 或 BOM 会解析失败 | 只影响 L3 的脚本模式；生成脚本必须纯 ASCII、无 BOM |

## 6. 路线图

1. **第 0 步（已完成）**：L0 验收层上线——每次构建后量 6 项（实体/包络/孔径/孔位/壁厚/拓扑），
   结果随构建返回；先用一周观察误报率，再决定是否在导出前设硬门槛。
2. **第 1 步（今天可做）**：L2 上线两个只读端点（STEP 体检、GLB 导出），前端加一个"导出 GLB"按钮；
   用 `jobs.JobManager` 包住，避免 25 s 冷启动卡住请求。
3. **第 2 步**：接入 `dfm` 与 `engineering-drawing` 技能，产出"可制造性报告"和"三视图 SVG"，挂在结果页。
4. **第 3 步**：把验收层补到"关系级"——多零件间隙/干涉（`BRepExtrema_DistShapeShape`、
   布尔交体量）、质量属性（按材料密度算 kg / 质心 / 惯量）、修复前后"应保持不变项"的前后比对。
5. **第 4 步**：先做"加算子"（loft / sweep / offset + 可配置尺寸上限），成本远低于第二条执行栈。
   只有当真实需求仍覆盖不了时，才评估 L3 脚本后端；届时用同一 document 两条路径各建一次，
   比对体积/bbox/边数（同一 OCCT，差异应只来自建模方式，不该有几何语义差异），再决定是否切流。

## 7. 运维

```powershell
# 首次准备（一次性，约 18 s / 621 MB）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup_cadgen.ps1

# 体检 / 导出
python scripts\cadgen_bridge.py validate  backend\exports\<buildId>.step
python scripts\cadgen_bridge.py glb       backend\exports\<buildId>.step out.glb
python scripts\cadgen_bridge.py doctor

# 关闭遥测
uvx cadgen telemetry off

# 卸载
Remove-Item -Recurse -Force data\cadgen
```

排错顺序：`doctor` → `validate` 单个 STEP → 看 `data/cadgen/store` 是否在增长 → 再查后端接线。
