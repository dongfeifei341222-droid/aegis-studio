# Aegis Studio 0.3：描述与参考图生成 CAD

输入文字，或上传一张图片并补充尺寸，生成可编辑的建模操作图；确认计划后，由 CadQuery 2.8.0 / OCCT 7.9.3.1 构建真实 B-Rep，预览、质量属性和 STEP/STL 均来自同一个实体。主流程使用 schemaVersion 2.0，自由组合白名单操作，不选择预设模板。

这是本地 Alpha。DeepSeek 已通过本机 `.env` 接入，完成受控图片＋明确描述 → 参数化操作图 → STEP，并核对两孔、凸台、倒角和包络；总宽100→120、板厚8→10的几何联动也通过。自然描述及一次自动修复试点仍出现错误，实际成功率和其他参数关系需逐例核对。单张普通照片不能可靠确定隐藏结构或全部制造尺寸，任意复杂零件能力尚未验收。

左侧为零件目录，每个零件下面显示可收起的特征树。「新建零件」添加工作项，「打开设计」加入已有零件；点击零件切换模型，点击特征切换到所属零件并打开属性。参数、参考图、描述、待确认计划、撤销/重做历史和已构建模型按零件保留。切换时会取消尚未完成的生成/构建，迟到响应不会覆盖其他零件；切回待构建零件后点击目录顶部「重新构建」。目录目前保存在本次页面内存，刷新前请逐个保存；「保存设计」保存当前零件，不保存整个目录。

## GitHub 标准件库

左侧点击「标准件库」，按名称、ISO/DIN 编号或轴承型号（如 608）搜索，选择系列、规格、长度和螺纹表达后「插入为新零件」。已有零件保留；新件包含可编辑参数与特征树，使用同一 OCCT 内核生成和导出 STEP/STL，不调用云模型。当前内置 24 个系列、391 条尺寸规格、1728 种规格与长度组合，包括六角头、内六角、沉头、圆头、带法兰、一字槽、紧定螺钉，普通/加厚/薄/方/法兰螺母、4 类垫圈和 5 类轴承包络。轴承只有内径、外径和总宽的装配包络，不包含滚动体、滚道和分体结构，体积不能当成真实轴承质量。

尺寸表来自 [Gumyr / cq_warehouse](https://github.com/gumyr/cq_warehouse)，Apache-2.0，固定提交 `daa46507ecc429c0e2dce11d9d5ffd09b12a42af`。完整来源、集成边界和验收见 [标准件库说明](docs/STANDARD_PARTS_LIBRARY.md)。网页螺钉默认生成近似真实外螺纹，可主动切换为简化光杆；已有标准件光杆可在右侧点击「生成真实外螺纹」，保留当前尺寸和特征。螺母目前只有公称直径光孔包络，没有真实内螺纹。开源表部分采用极限尺寸，模型省略部分加工细节，未认证标准符合性；任意改参后需要重新核对。

## 安装与启动

Windows + CPython 3.12：

```powershell
C:\python\python.exe -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip check
```

双击 `start_aegis.cmd`，或运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start_aegis.ps1 -NoPause
```

工作台：<http://127.0.0.1:4173/index.html>。服务：<http://127.0.0.1:8000/api/health>。手动启动分别使用：

```powershell
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
.venv\Scripts\python.exe scripts\serve_frontend.py
```

前端服务器仅公开工作台资产。不要用开放整个项目目录的 http.server 替代，也不要直接双击 HTML。

## 使用 DeepSeek

推荐在项目根目录 `.env` 填写 `DEEPSEEK_API_KEY`，保留 `DEEPSEEK_MODEL=deepseek-flash`，然后双击 `restart_aegis.cmd`。服务启动自动读取白名单设置；重启后仍会加载，已有系统环境变量优先。已在本机实际重启验证。`.env` 不进入 Git 或源码包，前端服务器也不公开该文件；`.env.example` 是无密钥示例。

选择「DeepSeek AI」后，可以提交图片＋描述。图片会发往 DeepSeek；本地轮廓模式不上传给外部模型。当前官方文档中 Flash 支持视觉，`deepseek-v4-pro` 不支持图片。参考：[视觉文档](https://api-docs.deepseek.com/guides/vision)。

也可点击「连接模型」临时覆盖本次服务进程的设置；密码框提交后清空，重启后恢复 `.env` 配置。接口和设计文件不会回显或保存密钥。连接设置不验证账户或余额，实际生成时报告认证、限流、超时或格式错误。密钥留在本机配置文件中。

## 生成与编辑

1. 输入描述，可选「添加参考图」上传 PNG/JPEG/WebP（最大 8 MiB）。
2. 点击「生成计划」，检查尺寸来源、假设和操作步骤。缺关键尺寸时先补充，再生成。
3. 点击「构建实体」。等待实体几何校验通过后查看模型、保存或导出。
4. 修改右侧主尺寸后自动重建，安全派生关系会重算孔坐标、切孔高度和凸台位置。固定采样轮廓的部分参数只读，修改描述后重新生成。
5. 保存为 `.aegis.json`，再次打开会由服务验证和重建。STEP/STL 是几何交换文件；Aegis JSON 保存参数与操作历史。
6. 构建期间可取消。失败、取消或超时不提供成功文件。

首次执行远程 AI 计划遇到几何失败时，工作台会将原始图片、描述和内核诊断反馈给模型，自动修复一次并重新构建。切除、倒角等受保护操作数量减少会阻断替换；这个保守检查不能保证同数量特征的尺寸和位置正确。修复后的假设和警告保留在属性检查器，实体几何有效仍需核对原需求。手动改参数、打开文件和本地轮廓生成不触发远程修复。

鼠标拖动旋转、滚轮缩放、右键平移；支持正视、俯视、适配视图和 Ctrl+Z / Ctrl+Y / Ctrl+S。高级「编辑建模步骤」提交 JSON 数据，服务验证后执行，不运行模型生成的代码。

示例：

```text
生成铝制底板：140×90×12 mm，中央 Ø32 通孔，四角 Ø6 通孔，孔中心距板边 12 mm。顶面中央增加 Ø50、高 18 mm 的圆柱凸台，中央孔贯穿凸台。
生成三段阶梯轴：下段 Ø40×25 mm，中段 Ø24×80 mm，上段 Ø18×20 mm，同轴。
按这张正视轮廓图生成平面零件：总宽100 mm、总高100 mm、厚8 mm，保留图中的内孔。
```

本地文字解析只能识别有限形状与特征。复杂描述使用模型规划；即使模型给出计划，仍须通过白名单和几何校验，不支持的结构不能被静默省略。

## 验证与交付

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q --junitxml=reports/junit-final.xml
node tests\frontend_regression.cjs
node tests\frontend_generated_regression.cjs
.venv\Scripts\python.exe scripts\verify_generated_release.py
.venv\Scripts\python.exe scripts\build_release.py
```

通用几何发布门覆盖 50 个操作图、STEP/STL 回读、缓存重复构建，以及 10,000 个非法输入与正例对照。详细证据和性能口径见 [reports/generated-release.md](reports/generated-release.md)。回读使用同一 OCCT 家族，不等同第三方 CAD 兼容性验收。内核同进程性能不等同 AI＋异步进程的端到端延迟。

本机真实图文成果：[可编辑设计](reports/deepseek-parametric-l-part.aegis.json)、[STEP](reports/deepseek-parametric-l-part.step)、[实际调用与改参记录](reports/deepseek-parametric-live.json)。浏览器修改后的 [设计文件](reports/deepseek-parametric-ui-edited.aegis.json) 与 [STEP](reports/deepseek-parametric-ui-edited.step) 为120×100×22 mm。这些验收成果保留在本机reports，不包含在源码分发包中。

`dist/aegis-studio-0.3.0.zip` 为源码分发包，附 SBOM、依赖许可证和 SHA-256；需要安装 Python 和依赖，不是 EXE。Windows Alpha 便携目录和安装包已由 `scripts/build_desktop.py` 生成：`dist/windows/AegisStudio/AegisStudio.exe`、`dist/windows/AegisStudio-0.3.0-setup.exe`。冻结程序的自检命令见 [docs/DESKTOP.md](docs/DESKTOP.md)。当前安装包未签名，独立 CAD、干净机器、升级和商业试点仍是放行条件。

真实图文评测使用 [docs/EVALUATION.md](docs/EVALUATION.md) 与 `scripts/evaluate_generation.py`；现有 4 例记录在 `reports/generation-evaluation-live.json`，不是 30 例工程师真值集。

支持边界：[SCOPE.md](SCOPE.md)。实现状态：[docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md)。参数化 A 阶段验收：[docs/PARAMETRIC_A_ACCEPTANCE.md](docs/PARAMETRIC_A_ACCEPTANCE.md)。参数化 B 阶段验收：[docs/PARAMETRIC_B_ACCEPTANCE.md](docs/PARAMETRIC_B_ACCEPTANCE.md)。修订后的逐日任务：[DAY01_30_EXECUTION_PLAN.md](DAY01_30_EXECUTION_PLAN.md)。验收门：[QA_ACCEPTANCE_DAYS_1_30.md](QA_ACCEPTANCE_DAYS_1_30.md)。

下一阶段参数化特征系统计划：[docs/DAY31_60_PARAMETERIZED_PLAN.md](docs/DAY31_60_PARAMETERIZED_PLAN.md)。该阶段优先实现草图约束、设计级特征、增量重算、稳定拓扑引用和事务恢复，暂不把安装包作为开发目标。

旧 schemaVersion 1.0 模板保留用于文件兼容和回归；它们不代表 v2 自动生成的能力上限。
