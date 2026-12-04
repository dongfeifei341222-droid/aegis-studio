# 参数化特征系统 A 阶段验收

更新日期：2026-10-12

A 阶段完成了第 31～35 天的工程底座：参数化文档协议、稳定对象 ID、特征注册与编译边界、依赖图和脏传播、版本化缓存键、原子事务、撤销/重做、v2.0 迁移，以及统一诊断合同。没有继续 EXE、安装包或发布工作。

## 已交付

| 范围 | 产物 | 状态 |
|---|---|---|
| v2.1 文档模型 | `backend/parametric/model.py`、`schemas/aegis-parametric-v2.1.schema.json` | 已实现 |
| 稳定 ID | document、feature、sketch、entity、constraint、reference、transaction UUID | 已实现 |
| Feature Registry | `backend/parametric/registry.py` | 已实现；13 个现有 v2.0 操作以 `legacy.*` 注册 |
| 编译边界 | `backend/parametric/compiler.py` | 已实现；每个执行节点带 `sourceFeatureId`，`executionNodeId` 只属于本次编译 |
| 依赖图 | `backend/parametric/dependency.py` | 已实现；输入特征、草图、引用和参数表达式依赖均可向后传播 |
| 增量缓存合同 | `backend/parametric/dependency.py`、`execution.py` | 已实现；参数、父节点、solver、kernel、reference resolver、compiler 版本全部参与 key |
| 事务与历史 | `backend/parametric/transactions.py` | 已实现；begin/validate/commit/rollback/undo/redo、冲突保护、失败不覆盖上一有效实体 |
| v2.0 兼容 | `backend/parametric/migration.py` | 已实现；迁移保留 `legacyNodeId`，可无损导回 v2.0（尚无草图/引用） |
| API | `backend/parametric/api.py`、`backend/main.py` | 已实现；contract、validate、migrate、export-v2、compile、changes |
| 诊断脱敏 | `backend/parametric/diagnostics.py` | 已实现；固定错误码、阶段、字段、特征/引用 ID、建议和 recoverable，拒绝回显输入和密钥 |

## 验收证据

- `tests/parametric/`：72 项 A 阶段测试全部通过。
- 全量后端回归：551 passed、1 skipped；跳过项是当前 Windows 账户不具备目录符号链接权限。
- `reports/junit-parametric-a.xml`：全量回归结果。
- `reports/junit-parametric-a.xml` 中包含稳定 ID、迁移往返、脏传播、缓存版本失效、事务故障恢复、并发冲突、API 和诊断脱敏证据。
- 真实 CadQuery/OCCT 事务样例：修改参数后重新执行实体；撤销/重做恢复对应体积和包络；无效切除返回 `CUT_NO_EFFECT`，旧实体和文档保持不变。

## 明确未完成

A 阶段没有宣称工程特征已经全部完成。以下工作属于后续阶段：

- 草图约束求解器和拖动编辑；当前草图数据可持久化，但带草图的编译会返回 `SKETCH_UNSUPPORTED`。
- 拉伸、旋转、凸台、切除、孔向导等设计级特征编译器；当前只有 `legacy.*` 兼容降低层。
- 稳定面/边/顶点拓扑命名、OCCT `Generated/Modified/IsDeleted` 历史采集和引用恢复。
- 跨进程 B-Rep 快照持久化、多配置、完整回滚预览和前端参数化编辑器。

因此当前状态是“参数化工程底座 Alpha”，不是完整的 SolidWorks 级特征系统。
