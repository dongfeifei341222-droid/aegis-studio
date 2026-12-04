# 自动生成CAD验收门

日期：2026-10-12。与修订DAY01_30_EXECUTION_PLAN对应，测试通过只覆盖实际样本。

| 门 | 必测 | 通过标准 | 当前证据／未完成 |
|---|---|---|---|
| G1通用图 | 13操作、依赖、范围、最终单实体 | 无template/model；非法图在执行前拒绝 | schema/kernel测试 |
| G2联动 | 宽/厚/距边/阶梯段长修改 | 孔边距/凸台Z/刀具贯穿/累计位置同步；保存重开不丢 | AST与planner联动测试 |
| G3本地图像 | 两轮廓同描述、孔洞、缺尺度/多主体 | 图片改变真实模型；缺尺度不构建 | planner图像测试＋浏览器 |
| G4远程模型 | 真实DeepSeek图文、遗漏检查、错误注入 | 图片实际影响计划；未知尺寸提问；关键需求无遗漏 | 4例图文运行器通过（盲槽、阶梯轴、四孔凸台、轮廓；4/4），工程师签核0/4；认证/限流/超时真实故障和30例待补 |
| G5几何文件 | 50操作图cold/warm；STEP/STL回读 | 50/50单实体；mesh包络<0.1mm/体积<1%；协议实测 | generated-release |
| G6UI与恢复 | 生成/修改/undo/save/reopen/cancel | 无旧结果覆盖、失败无成功导出、关系持久化 | frontend＋jobs＋浏览器 |
| G7输入防护 | 10k非法schema＋50正例；图像/body限额 | 零崩溃、非法零kernel调用；正例接受 | 固定seed门通过；非持续几何fuzz |
| G8隔离与配额 | timeout/crash/取消/重启/CPU/RSS/export | 状态准确、进程树终止、无暂存外泄、下一job正常 | lifecycle测试；监控非硬沙箱 |
| G9独立兼容 | 50STEP在两款独立CAD | 单位/形状/尺寸/体积符合阈值 | 待独立验收 |
| G10商用 | 30真实图文、10工程师、24h长稳、EXE安装 | 关键缺陷0，明确成本/性能与许可证 | EXE冻结自检、NSIS安装卸载、4批10客户端并发已通过；24h运行中；真实样本/工程师/独立CAD/签名未通过 |

## 必须保留的报告口径

- 同进程warm/cold内核不含网络、排队和spawn；端到端另测。
- `tolerance=.01`为文档元数据，网格实际设置/误差独立记录。
- STEP AP214由writer/文件确认；不能宣称AP242或SolidWorks兼容而无证据。
- 正确几何与需求忠实度分别评分；图像中不可见特征必须补充或作为假设。
- JSON验证fuzz、生命周期fixture、浏览器交互和真实模型评测分别计数。
- 跳过项与测试环境限制保留，不算通过；SBOM不替代二进制分发许可审查。
- 无真实密钥不宣称远程生成已验证；源码ZIP不算EXE、商用放行或部署。

执行命令见README。报告源为reports/junit-final.xml、generated-release.json/md、generated-browser-verification.md；release文件SHA由dist/release-manifest.json和zip.sha256核验。
