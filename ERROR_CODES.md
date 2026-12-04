# API、内核与模型错误码

客户端按code处理，不按中文文本。输入校验通常HTTP422；合法图在内核失败时status:error且files/mesh为空；job需读state。

| 码 | 含义 | 恢复 |
|---|---|---|
| DSL_INVALID | 字段/操作/AST/引用/范围非法 | 修正命名字段或步骤 |
| PARAM_OUT_OF_RANGE | v1模板尺寸或制造约束错误 | 修改尺寸关系 |
| ENGINE_UNAVAILABLE | 内核不可用 | 安装requirements并检查health |
| OPERATION_FAILED / FILLET_FAILED / CHAMFER_FAILED / SHELL_FAILED | 具体几何操作失败 | 检查featureId及几何关系 |
| FINAL_MULTI_SOLID / INVALID_SOLID | 无效、空或最终不连通 | 修复相交、融合、切除 |
| CUT_NO_EFFECT | 刀具未实际删除材料 | 检查孔中心是否位于材料内、轴向和贯穿深度 |
| EXTENT_LIMIT | 工程包络/坐标超限 | 缩小尺寸 |
| BUILD_FAILED / EXPORT_FAILED | 构建或写文件失败 | 检查服务日志与环境 |
| JOB_CANCELLED / JOB_TIMEOUT / JOB_INTERRUPTED | 取消、超时、重启中断 | 可重新提交，原任务不发布文件 |
| WORKER_CRASH / WORKER_RESULT_INVALID | 子进程异常或输出不合合同 | 保存文档，查看诊断 |
| JOB_MEMORY_LIMIT / JOB_CPU_LIMIT | 监控发现子进程超预算 | 减小复杂度；非OS硬沙箱 |
| JOB_QUEUE_FULL / EXPORT_QUOTA_EXCEEDED | 队列或文件容量满 | 稍后重试／审查清理导出 |
| JOB_NOT_FOUND / UNSAFE_JOB_PATH | 任务不存在或路径不安全 | 只使用服务发出的ID |
| INPUT_TOO_LARGE | 实际API请求>12MiB | 压缩图片 |
| MODEL_UNAVAILABLE / MODEL_NO_VISION | 未配置或模型不支持图片 | 本机连接DeepSeek Flash |
| MODEL_AUTH_FAILED / MODEL_RATE_LIMIT | 认证、额度或限流 | 检查本机账户配置 |
| MODEL_TIMEOUT / MODEL_REQUEST_FAILED | 网络/提供商失败 | 检查网络，稍后重试 |
| MODEL_OUTPUT_INVALID | 输出两次未通过完整计划校验 | 补充明确尺寸或简化需求 |
| REPAIR_INPUT_INVALID | 旧 v2 图、诊断字段或反馈大小未通过修复输入校验 | 使用完整有效文档；诊断最多 16 条、只含约定字段；拆分过大的需求 |
| REPAIR_FEATURE_LOSS | 修复计划减少了活动切除、圆角、倒角、抽壳或阵列操作，HTTP422拒绝替换 | 重新生成并检查完整步骤；当前不能自动确认原需求已保留 |

v2 featureId为短标识符，v1为UUID，全局错误可为空。每个内核诊断含code/severity/featureId/operation/message/suggestion；参数校验尽量含field。队列和规划错误有相应HTTP状态，不应假定所有失败均200。

同步兼容/api/build没有作业监控；主流程使用/api/jobs的状态、取消与发布控制。几何成功不代表AI对原需求的理解正确，需另核对计划与尺寸。

几何反馈修复的减少门逐类比较未抑制的 `cut/fillet/chamfer/shell/linear_pattern/circular_pattern` 节点数，忽略名称和标签。它可能拒绝用更少操作表达的等价几何；数量相同也不能证明孔数、位置、显式尺寸或全部需求正确。工作台每个新远程计划首次执行最多自动修复一次，仍失败则停止；JSON/schema 格式校正最多额外请求一次，与几何重试次数分别计数。
