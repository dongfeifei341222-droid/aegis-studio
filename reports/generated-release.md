# Generated Feature Graph Release Gate

本报告验证 v2 通用特征图的几何执行闭环。样例是固定的 10 类组合，共 50 个非模板文档，不是 50 次真实 AI 生成；每个文档都由 OCCT B-Rep 生成网格并导出 STEP/STL。STEP 用同一 CadQuery/OCCT 家族回读，不能替代 SolidWorks、FreeCAD 或 Onshape 的独立互操作验收。

| Gate | Result |
| --- | --- |
| 通用文档样例 | 50/50 |
| 冷构建 P50/P95 | 83.9 / 152.5 ms |
| 热缓存 P50/P95 | 55.6 / 102.2 ms |
| schema fuzz | 10000 次，接受 0，拒绝 10000，崩溃 0 |
| schema 正例对照 | 50 个有效文档均接受，内核调用 0 次（已插桩） |
| STEP 包络/体积阈值 | ≤0.01 mm / 1e-8 |
| 网格包络阈值 | ≤0.10 mm |
| 网格/STL 实体体积误差阈值 | ≤0.5% |
| 热缓存一致性 | 50 次网格哈希与冷构建一致 |
| 进程 RSS 采样最大值 | 363.0 MiB（每 50 ms 采样整个验证进程） |

## 组合覆盖

box、cylinder、stepped shaft union、revolve profile/ring、pocket boolean、asymmetric concave bracket、open shell、transform boolean、linear pattern、circular pattern。

## 证据边界

- 构建、网格、质量属性、STEP 和 STL 都来自同一个最终 B-Rep。
- 几何参数只接受有限数字或 `$parameter` 引用，派生关系另由白名单 AST 验证；模糊验证 10000 个固定种子变异，拒绝未知操作、循环、孤立特征、非法 ID、NaN、文本公式和越界值，且不进入几何内核。有效 AST 与联动另外由参数测试覆盖。
- 同进程冷/热内核计时使用已加载的运行时，不含模型网络、排队或新作业进程启动成本；不能当作用户端到端延迟。
- 这份报告不宣称任意自由曲面、装配、工程图、商业发布或跨 CAD 软件互操作已经完成。
- 作业隔离、取消、超时和资源监控由 `backend/jobs.py` 的独立发布门另行验证。
