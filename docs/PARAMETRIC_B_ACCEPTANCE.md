# 参数化特征系统 B 阶段验收

更新日期：2026-10-13

B 阶段完成第 36～40 天的草图基础能力：平面草图实体、约束数据合同、参数绑定、数值求解、草图编辑 API、独立工作区文件和可操作工作台。实体特征已进入 C 阶段，B 阶段草图边界保持独立。

## 已交付

| 范围 | 产物 | 状态 |
|---|---|---|
| 草图实体 | `line`、`arc`、`circle`、`point`、construction 标记 | 已实现；前端可创建、复制、删除、切换辅助几何 |
| 稳定身份 | 草图、实体、约束均使用持久 UUID | 已实现 |
| 几何校验 | 退化线、退化圆弧、非有限数、越界坐标、重复 ID、错误实体引用、闭合边界自交诊断 | 已实现；开放辅助线和 construction 几何不误报 |
| 约束 | coincident、horizontal、vertical、parallel、perpendicular、tangent、equal、distance、horizontalDistance、verticalDistance、radius、diameter、angle、symmetry、pointOnObject、fix | 已实现；选择器数量、实体类型和尺寸单位在求解前严格校验 |
| 参数绑定 | 草图坐标和尺寸可引用 `$parameter` 及受限派生表达式 | 已实现 |
| 求解器 | 数值副本求解，不修改原始草图；输出 residual、iterations、DOF、solverVersion；边界和绑定参数受约束 | 已实现 |
| 状态 | solved、under_constrained、over_constrained、inconsistent、failed | 已实现并区分诊断 |
| 纯编辑 | 添加/修改/删除实体、复制实体、切换 construction、添加/删除约束、移动点 | 已实现；编辑失败不修改源草图 |
| API | `/api/parametric/sketch/validate`、`/solve`、`/edit`、`/workspace/validate`、`/workspace/solve` | 已实现 |
| 独立工作区 | `sketch-1.0` 保存/打开、稳定 ID、参数和 solver 审计状态 | 已实现；不伪造实体输出 |
| 前端 | 画布点选/拖拽、直线/圆/圆弧/点/矩形、约束编辑、参数绑定、求解、撤销/重做、保存/打开 | 已实现最小可用工作台 |

## 验收证据

- `tests/parametric/`：184 项参数化测试全部通过；全量后端回归：700 passed、1 skipped。
- 前端回归：基础 13/13、生成式和目录 40/40、草图工作台 14/14。
- 证据：`reports/junit-parametric-b-final.xml`、`reports/frontend-regression.json`、`reports/frontend-generated-regression.json`、`reports/frontend-sketch-regression.json`。
- 新增覆盖四类实体的三组约束样例、每类约束的错误引用和错误数量、100 实体保存重开、参数绑定保存重开、失败求解原几何保留、异步迟到响应、草图分件历史隔离和 hostile 文本安全。
- 新增边界覆盖：闭合轮廓自交定位到实体 ID、开放交叉辅助线不误报、construction 线不参与轮廓检查、16 类约束选择器一一对应、角度/对称/相切/点在线几何语义、参数变更后的重新求解。
- 浏览器实测：矩形画布、端点拖拽、圆、半径约束、求解状态、保存下载和重开后稳定 ID 均可见。
- 原始草图在求解失败时保持不变；保存的 `solver.status` 只作为审计信息，实体特征编译不会信任伪造的 solved 状态。
- A 阶段完整回归仍通过；B 阶段没有改变 v2.0 生成式接口和现有 OCCT 输出。

## 当前边界

- 求解器是平面 2D 数值求解器，不支持自由曲线、三维草图和装配约束。
- `coincident` 等端点选择提供稳定 `subElements`，省略时使用明确的线段端点约定；不按数组下标持久化引用。
- 草图还不能直接编译成实体特征。草图→拉伸、旋转、凸台、切除和孔向导属于 C 阶段。
- 前端约束图标和完整几何捕捉提示仍可继续完善；当前提供约束下拉编辑、失败约束标记、键盘方向微调和 Esc 取消拖拽。
