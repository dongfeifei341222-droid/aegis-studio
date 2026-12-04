# 自动生成验收

`scripts/evaluate_generation.py` 输入每件零件的描述、可选图片和独立几何期望，通过真实本地 HTTP 调用模型规划、隔离内核作业、STEP/STL 下载和测量。每例立即保存进度，最多一次可选内核反馈修复，无限重试不允许。报告不包含 Key、原图、base64 或完整描述；生成的操作图和几何单独保存在本机报告目录，属于用户数据。

样例清单格式：

```json
{"cases":[{"id":"plate-001","prompt":"单位mm，生成60×40×8的居中底板。顶面中央开20×12、深4的矩形盲槽。","source":{"kind":"synthetic-text","rights":"project-authored"},"engineerApproved":false,"expected":{"bboxMm":{"x":60,"y":40,"z":8},"volumeMm3":18240,"materialProbes":[{"point":[0,0,6],"inside":false},{"point":[0,0,2],"inside":true}]}}]}
```

`image` 是相对清单的 PNG/JPEG/WebP 路径。真实样例须记录 `source.kind`（real-photo/real-drawing/real-contour）、来源、授权、工程师与核对日期，确认后设置 `engineerApproved:true`。合成样例即使全过也不能算作30例真实用户验收。

```powershell
.venv\Scripts\python.exe scripts\evaluate_generation.py reports\evaluation-cases.json --provider deepseek --repair --output reports\generation-evaluation.json
```

报告包括整个闭环、规划、排队、进程启动与监控开销、特征计算/验证/网格/导出、下载时间和全部模型调用的 token（包括格式校正与一次几何修复）。无返回 usage 的调用保留 `complete:false`；未配置日期明确的价格表时不虚构费用。P95 只描述当前样本，少量样例不能代表生产用户性能。

关键尺寸与材料探针检查可捕捉错孔、盲槽深度和台阶遗漏；不能覆盖全部语义。STEP回读仍使用OCCT同家族，不算两款独立CAD验收。
