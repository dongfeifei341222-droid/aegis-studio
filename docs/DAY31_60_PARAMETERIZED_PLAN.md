# 第 31～60 天：工程级参数化特征系统实施计划

修订日期：2026-10-12

这 30 天的目标不是增加几个按钮，而是把当前“已验证的通用几何 DAG”升级为可编辑、可重算、可追溯、可恢复的参数化特征系统。用户应能创建草图、添加约束、生成实体特征，修改上游尺寸后只重算受影响的后代，失败时定位到具体特征和引用，并能撤销、重做、抑制和回滚。

当前基础：

- 已有 `schemaVersion=2.0`、白名单操作 DAG、参数表达式、OCCT B-Rep、同进程节点 LRU 缓存和每特征状态。
- 已有 box、cylinder、polygon_extrude、revolve_profile、union、cut、intersect、transform、fillet、chamfer、shell、linear_pattern、circular_pattern。
- 尚未有稳定的草图实体 ID、约束求解结果、设计级拉伸/旋转/孔向导/镜像特征、稳定面边顶点引用、拓扑名称恢复和事务式回滚。
- 当前计划暂停 EXE 和安装包工作；31～60 天只投入参数化内核、文档协议、编辑器交互和验收夹具。

## 目标架构

### 1. 设计文档分层

保留现有低层 DAG 作为兼容执行层，同时增加参数化设计层：

```text
DesignDocument
├── parameters                 # 用户可编辑源参数
├── expressions                # 有界派生表达式
├── sketches[]                 # 2D 几何、约束、求解结果
├── features[]                 # 设计级特征树，顺序稳定
├── references[]               # 面/边/顶点引用及恢复记录
├── configurations[]           # 第 31～60 天只预留，不做多配置 UI
├── history[]                  # 事务命令、撤销/重做元数据
└── outputFeatureId
```

设计级特征编译为现有内核可执行的低层操作。编译结果必须携带 `sourceFeatureId`，因此用户看到的是设计级特征，内核诊断仍能落到实际操作节点。

### 2. 稳定 ID 规则

- `documentId`：创建时生成，保存和重开不变。
- `featureId`：特征第一次创建时生成的 UUID，改名、移动参数、重排显示顺序不改变；复制特征必须生成新 ID。
- `sketchId`、`entityId`、`constraintId`、`referenceId`：同样不可因重算改变。
- `executionNodeId`：每次编译可重新生成，用于本次内核执行；不可被 UI 或保存文件当作稳定引用。
- ID 不由数组下标、标签文本、几何哈希单独推导。几何哈希只能作为恢复引用的辅助证据。
- 删除后不复用旧 ID；撤销删除时恢复原 ID；复制后新对象拥有新的 ID，并在历史中记录 `copiedFrom`。

### 3. 草图数据契约

首版只做平面草图，不做自由曲线和三维草图：

```json
{
  "id": "sketch-uuid",
  "support": {"kind": "plane", "plane": "XY", "offset": 0},
  "entities": [
    {"id": "e1", "kind": "line", "construction": false,
     "geometry": {"start": [0, 0], "end": [60, 0]}},
    {"id": "e2", "kind": "circle", "geometry": {"center": [0, 0], "radius": 8}}
  ],
  "constraints": [
    {"id": "c1", "kind": "horizontal", "entities": ["e1"]},
    {"id": "c2", "kind": "distance", "entities": ["e1"], "value": "$width"}
  ],
  "solver": {"status": "solved", "degreesOfFreedom": 0,
             "residual": 0.000001, "iterations": 7}
}
```

第一阶段允许的实体：line、arc、circle、construction line、point。第一阶段允许的约束：coincident、horizontal、vertical、parallel、perpendicular、tangent、equal、distance、horizontalDistance、verticalDistance、radius、diameter、angle、symmetry、pointOnObject、lock/fix。每种约束都必须有字段范围、依赖实体数、错误码和最小测试例。

### 4. 引用和拓扑恢复契约

所有设计级面、边、顶点引用均保存以下信息：

```json
{
  "id": "ref-uuid",
  "ownerFeatureId": "fillet-uuid",
  "kind": "edge",
  "sourceFeatureId": "extrude-uuid",
  "persistentKey": "edge:sha256:...",
  "geometrySignature": {
    "curve": "line|circle|arc|bspline",
    "lengthMm": 40,
    "radiusMm": null,
    "direction": [1, 0, 0],
    "midpointMm": [0, 20, 8],
    "adjacentFaces": ["face-key-a", "face-key-b"]
  },
  "lineage": [{"featureId": "extrude-uuid", "kind": "generated"}],
  "resolution": {"status": "resolved", "confidence": 1.0}
}
```

恢复顺序固定为：OCCT 操作历史 `Modified/Generated/IsDeleted` → 稳定 lineage → 几何签名候选 → 邻接面和方向约束 → 唯一性判断。零候选、多候选、低置信度都必须失败并提示用户重新选择；禁止静默选“第一个面”或按数组下标恢复。

### 5. 增量重算契约

每个特征保存：`inputFeatureIds`、`inputReferenceIds`、`parameterDependencies`、`compiledHash`、`solverVersion`、`kernelVersion`、`dirtyReason`。修改参数后：

1. 找到直接依赖参数的特征。
2. 沿特征和引用边向后代传播 dirty。
3. 未受影响且哈希、内核版本、引用解析版本均未变化的上游节点复用 B-Rep 快照。
4. 先求解受影响草图，再执行受影响实体特征。
5. 任何节点失败时保留最后一个成功节点的形状和全量诊断；不得拿旧最终实体冒充新参数结果。

首版允许同一进程内缓存 B-Rep；跨进程 job 仍需通过序列化缓存或完整重算，不能把内存对象传入 worker。

### 6. 事务、抑制和回滚

- 每次用户确认的特征编辑是一个事务：`begin → validate → solve → compile → execute → commit`。
- 失败事务只写错误和诊断，不覆盖上一次成功结果。
- 撤销回到上一个已提交设计文档；重做只允许重放已验证的命令。
- 抑制特征不执行，但其下游若仍引用它必须明确显示“被抑制依赖”，不能自动跳过。
- 回滚特征把输出切换到指定历史节点，同时保留后续特征为“待重建/依赖缺失”；恢复后重新执行后代。
- 新编辑发生后清空 redo 分支，旧的下载链接和导出文件立即失效。

## 30 天逐日任务

### 阶段 A：协议和测试基座（第 31～35 天）

| 天数 | 当天必须完成 | 代码/文档产物 | 当天验收标准 |
|---|---|---|---|
| 31 | 冻结参数化文档 v2.1 草案；定义 DesignDocument、Sketch、Feature、Reference、Diagnostic、Transaction 类型 | `schemas/aegis-parametric-v2.1.schema.json`、迁移说明、示例文档 | 旧 v2 DAG 可读；未知字段、重复 ID、错误引用、非有限数在几何执行前拒绝；所有新对象都有稳定 ID |
| 32 | 建立 feature registry 和编译边界；设计级特征映射到低层执行节点 | `backend/parametric/registry.py`、编译器接口、操作码表 | 每个特征能报告 `sourceFeatureId`；低层兼容文档输出不丢 ID；注册未知特征得到明确诊断 |
| 33 | 建立依赖图、dirty propagation 和缓存 key | `backend/parametric/dependency.py`、增量状态模型 | 修改一个源参数只标记直接使用它的特征及后代；无关节点命中缓存；缓存 key 包含 solver/kernel/reference 版本 |
| 34 | 建立事务、命令、撤销/重做数据结构 | `backend/parametric/transactions.py`、命令日志格式 | 成功事务可 undo/redo；失败事务不改变上一次结果；新编辑后 redo 被清空；保存重开后历史元数据不破坏文档 |
| 35 | 建立统一错误合同和测试夹具 | `backend/parametric/diagnostics.py`、`tests/parametric/fixtures/` | 每个错误至少含 `code、featureId、operation、phase、field/reference、suggestion、recoverable`；随机异常不能泄露完整输入、图片或密钥 |

### 阶段 B：草图和基础约束（第 36～40 天）

| 天数 | 当天必须完成 | 代码/文档产物 | 当天验收标准 |
|---|---|---|---|
| 36 | 2D 草图实体模型：line、arc、circle、construction、point；实体增删改和 ID 持久化 | `backend/parametric/sketch_model.py`、草图 JSON 样例 | 100 个实体的保存/重开 ID 完全一致；复制实体只生成新 ID；几何越界、自交和退化输入有字段级错误 |
| 37 | 接入约束求解器；先支持 coincident、horizontal、vertical、distance、radius、diameter | `backend/parametric/sketch_solver.py`、求解状态结构 | 矩形、圆孔、同心圆 10 个样例全部收敛；过约束、欠约束、无解分别返回不同状态；残差和迭代数可追溯 |
| 38 | 加入 parallel、perpendicular、tangent、equal、angle、symmetry、pointOnObject | 约束 registry、约束错误码、求解回归 | 每种约束至少 3 个正例和 2 个负例；修改一个尺寸后所有依赖几何同步变化；不能通过删除约束来掩盖无解 |
| 39 | 草图引用参数和单位显示；建立几何—参数—约束依赖 | 参数绑定、只读派生项、单位诊断 | `$width` 等参数改动导致草图重新求解；派生值不可直接编辑；尺寸单位统一为 mm，缺失单位按协议拒绝 |
| 40 | 草图编辑器最小交互：选择实体、显示约束、拖动点、添加/删除约束、欠约束标记 | 前端 sketch panel、键盘焦点和可访问性回归 | 浏览器可创建矩形和圆孔草图；约束状态可见；失败约束不清除用户几何；保存/撤销/重做覆盖草图编辑 |

### 阶段 C：设计级实体特征（第 41～46 天）

实施进度：第 41 天已落地 `sketch.extrude` 第一条闭环。当前支持 XY 平面闭合直线轮廓、圆形内孔、长度/对称长度参数、真实 OCCT B-Rep 执行、参数重算和失败事务保留上一有效结果。圆弧轮廓、旋转、凸台、切除、孔向导仍按下列顺序开发。

| 天数 | 当天必须完成 | 代码/文档产物 | 当天验收标准 |
|---|---|---|---|
| 41 | 草图→拉伸特征：长度、方向、对称、两侧、终止条件先做 dimension | `sketch.extrude`、草图面域提取、编译器 | 已完成第一版：矩形、圆孔轮廓可生成单实体；长度参数修改可重建；开放轮廓、越界孔和不支持圆弧明确失败 |
| 42 | 草图→旋转特征：轴线、角度、对称角；禁止轴线穿越非法区域 | `RevolveFeature`、轴线引用 | 轴对称台阶轴、法兰、旋转槽通过体积和包络检查；角度 0、超过 360、轴线缺失均在执行前拒绝 |
| 43 | 凸台和切除特征：基于草图的 add/remove material；贯穿、盲深、到面终止先做有限集合 | `PadFeature`、`PocketFeature`、终止条件 | 凸台与切除都保留独立 feature ID；盲槽深度和贯穿孔改变时体积、材料探针正确；无效切除报告具体特征 |
| 44 | 圆角和倒角升级为引用驱动；从方向选择器迁移到面/边引用 | `FilletFeature`、`ChamferFeature`、引用解析适配器 | 选定边改变半径后仅当前及后代重算；边被上游切除时明确 `REFERENCE_LOST`，不换成另一个边 |
| 45 | 抽壳升级为面引用和厚度参数；加入最小壁厚检查 | `ShellFeature`、制造诊断 | 顶面/底面删除由面引用决定；厚度过大、壳体自交、多个候选面均给出具体建议；失败保留上一次有效实体 |
| 46 | 设计级孔向导：简单孔、沉头、沉孔、螺纹标注先做几何近似；螺纹实体暂不做 | `HoleFeature`、孔规格 schema | 孔径、深度、方向、位置、终止条件可编辑；孔位置引用草图点；“需要真实螺纹”明确拒绝，不能输出无螺纹模型后宣称完成 |

### 阶段 D：阵列、镜像和拓扑历史（第 47～52 天）

| 天数 | 当天必须完成 | 代码/文档产物 | 当天验收标准 |
|---|---|---|---|
| 47 | 线性阵列和圆周阵列升级为设计级特征；阵列元素保持来源 ID | `LinearPatternFeature`、`CircularPatternFeature` | 数量、间距、方向、角度修改只重算阵列及后代；阵列数量边界和相交失败可定位；来源孔仍能编辑 |
| 48 | 镜像特征：基准面、平面法向、源特征范围 | `MirrorFeature`、基准面 schema | 对称孔、凸台和切除通过；源特征被抑制或基准面失效时失败并指出依赖；不复制稳定 ID |
| 49 | OCCT 操作历史采集：Generated、Modified、IsDeleted；建立 lineage 图 | `backend/parametric/topology_history.py` | 对 box→cut、sketch→extrude、fillet、pattern 至少保存历史映射；删除和修改的面边顶点有可审查记录 |
| 50 | 几何签名和候选匹配：曲线、长度、半径、方向、中点、邻接面 | `topology_signature.py`、候选评分器 | 参数修改后同一逻辑边 95% 以上恢复；0 候选、多候选、低置信度不静默通过；报告候选及拒绝原因 |
| 51 | 稳定拓扑引用 API：面、边、顶点选择、恢复和锁定 | `/api/references/resolve`、引用状态 UI | 10 个参数修改场景中引用恢复 9/10 以上；低于阈值返回 `REFERENCE_AMBIGUOUS`；用户可重新选择并保存新的 referenceId |
| 52 | 特征树与引用可视化：来源、下游、失败节点、引用丢失标记 | 左侧特征树、引用面/边高亮 | 点击特征能看到输入、引用、下游影响；失败节点只显示真实状态；抑制节点和失效引用不会被显示为成功 |

### 阶段 E：重算、事务和工程恢复（第 53～57 天）

| 天数 | 当天必须完成 | 代码/文档产物 | 当天验收标准 |
|---|---|---|---|
| 53 | 完整增量执行器：草图求解→引用恢复→实体特征→导出 | `backend/parametric/recompute.py` | 20 节点模型改一个源尺寸时，只重算受影响节点；记录每节点 dirty reason、cache hit、耗时；结果与全量重算一致 |
| 54 | 失败事务和最后有效状态 | 事务快照、失败恢复 API | 圆角失败、孔切除无效、约束无解、引用丢失四类失败均不发布伪文件；可查看最后有效实体和修复建议 |
| 55 | 撤销/重做覆盖特征、参数、草图、抑制和引用重选 | `history` API、浏览器回归 | 连续 50 次编辑后 undo/redo 文档哈希和几何体积一致；失败命令可撤销；新编辑清空 redo；重开后 ID 不变 |
| 56 | 抑制、恢复和回滚 | `suppressFeature`、`rollbackToFeature` | 抑制上游特征时下游状态变为 `blocked` 或 `suppressed-dependent`；回滚到中间特征可预览；恢复后后代按依赖顺序重算 |
| 57 | 多零件目录与参数化特征树整合 | parts catalog 与新文档协议迁移 | 两个零件分别编辑草图、抑制和回滚不会串状态；切换零件取消旧请求；每件零件特征 ID、引用、历史独立保存 |

### 阶段 F：系统验收和收口（第 58～60 天）

| 天数 | 当天必须完成 | 代码/文档产物 | 当天验收标准 |
|---|---|---|---|
| 58 | 建立 20 个参数化金样：板件、L 支架、法兰、阶梯轴、壳体、孔阵列、镜像件 | `tests/parametric/golden/`、真值表 | 每个金样包含设计文档、期望特征树、关键引用、包络、体积和材料探针；全量重算全部通过 |
| 59 | 故障和性能门：无解、过约束、引用丢失、阵列自交、抽壳失败、并发编辑 | `reports/parametric-day59.json`、性能脚本 | 100 个编辑变更中增量结果与全量结果一致；P95 增量重算 ≤ 全量的 45%；失败诊断 100% 指向特征或约束；无旧响应覆盖新文档 |
| 60 | 发布候选审查，不做安装包 | `docs/PARAMETRIC_ACCEPTANCE_DAYS_31_60.md`、实现状态更新 | 20 金样、全部事务回归、稳定 ID、引用恢复、失败诊断和性能证据齐全；未通过项逐项列出；没有通过“能生成实体”冒充工程级完成 |

## 约束求解器实施细节

1. 先保留用户原始几何和约束，再生成求解副本；求解失败不能破坏原始草图。
2. 约束图要先做静态检查：实体存在、约束参数有限、禁止自引用、约束数量和求解变量有上限。
3. 求解器输出必须包含 `status=solved|under_constrained|over_constrained|inconsistent|failed`、残差、迭代次数、失败约束 ID 和建议。
4. “欠约束”是可用状态但不能伪装为完全约束；“过约束”和“无解”阻止实体特征执行。
5. 约束修改使用事务；拖动交互只更新预览副本，用户确认后才写入设计文档。
6. 对称、相切和等长等约束必须在单位归一化后求解，显示值仍保留用户输入的参数绑定。

## 拓扑命名和引用恢复实施细节

- 不把 OCCT 的临时 TShape 地址、边数组序号或三角网格索引当持久 ID。
- 对每个版本保存 `shapeHash`、特征 lineage、几何签名和操作历史摘要。
- 引用恢复必须可解释：返回命中的旧 key、新 key、匹配方法、候选分数、阈值和是否发生降级。
- 一个引用出现两个相同候选时必须阻断，并显示“请重新选择面/边”；自动随机选择会造成参数化模型悄悄变形。
- 当上游特征被删除或抑制时，所有下游引用进入 `lost` 或 `blocked`，导出按钮禁用。
- 在稳定引用尚未实现的操作上，UI 不提供“选择任意面/边”的假入口；只显示已经支持的引用类型。

## 失败诊断标准

每个失败至少包含：

```json
{
  "code": "REFERENCE_AMBIGUOUS",
  "featureId": "fillet-uuid",
  "featureIndex": 7,
  "operation": "fillet",
  "phase": "reference-resolve",
  "field": "references[0]",
  "referenceId": "ref-uuid",
  "message": "目标边在参数修改后对应两个候选",
  "suggestion": "重新选择目标边，或增加方向/相邻面约束",
  "recoverable": true,
  "candidates": ["edge-key-a", "edge-key-b"]
}
```

禁止只返回“构建失败”、只返回 Python/OCCT 原文、或在没有特征 ID 的情况下让 UI 猜测失败位置。建议文本应针对字段、约束或引用给出下一步操作。

## 必须自动化的测试分层

### 单元测试

- ID 生成、复制、撤销恢复、文档迁移。
- 每个约束的参数范围、实体依赖和求解状态。
- dirty propagation、缓存 key、拓扑签名和候选评分。
- 诊断脱敏、字段路径和错误码稳定性。

### 内核集成测试

- 草图拉伸、旋转、凸台、切除、孔向导、圆角、倒角、抽壳、线性/圆周阵列、镜像。
- 参数修改后增量结果与清空缓存全量结果比较：包络误差 ≤ 0.01 mm，体积相对误差 ≤ 1e-7（测试样本内）。
- 20 金样的 STEP/STL/网格、特征状态和拓扑引用检查。

### 交互回归

- 约束编辑、拖动预览、确认/取消事务、失败恢复、抑制、回滚、undo/redo。
- 快速连续编辑和迟到响应；旧作业不得覆盖新文档。
- 键盘操作、错误焦点、特征树选择和引用高亮。

### 故障注入

- 约束求解超时、OCCT 布尔失败、引用零候选/多候选、worker 崩溃、导出失败、浏览器断线。
- 每种故障都要验证：状态准确、没有成功文件、上一版本可恢复、诊断可操作。

## 第 60 天的放行门

只有以下条件全部有报告，才能把这阶段标为“工程级参数化 Alpha”：

1. 20 个参数化金样全量重算通过，且每个有可编辑草图和特征树。
2. 约束求解四种状态可区分，过约束/无解不会进入实体执行。
3. 设计级特征覆盖拉伸、旋转、凸台、切除、孔向导、圆角、倒角、抽壳、线性阵列、圆周阵列和镜像。
4. 100 次参数编辑中，增量结果与全量结果一致，且记录受影响节点和缓存命中。
5. 50 次 undo/redo、抑制和回滚回归通过，稳定 ID 在保存重开后不变。
6. 关键面、边、顶点引用在规定样例中恢复；歧义和丢失引用全部阻断并给出建议。
7. 每个失败都有具体 `featureId` 或 `constraintId`，不能只报通用失败。
8. 文档、API、前端行为和测试证据一致；未实现的自由曲面、装配、工程图、真实螺纹和任意拓扑选择继续明确标注边界。

## 不纳入第 31～60 天

- 不做安装包、签名、自动升级、商业试点和独立 CAD 兼容验收。
- 不把增加预设模板当作参数化系统进展。
- 不在没有拓扑引用恢复的情况下开放任意面/边选择。
- 不把有效 B-Rep、同源 OCCT 回读或单次成功模型当成工程级正确性证明。
- 不把“螺纹标注”宣称为真实螺纹实体；不支持的自由曲面、装配和工程图继续返回明确澄清。

## 每日工作节奏

每天结束必须留下四类证据：

1. 代码或 schema 变更。
2. 至少一个新增正例和一个新增失败例。
3. 自动化测试结果和失败日志摘要。
4. 文档中的“已完成／部分／阻塞”更新。

每 5 天做一次阶段评审；如果稳定 ID、草图求解或拓扑恢复未通过，不得把后续 UI 美化或安装工作当作替代完成项。
