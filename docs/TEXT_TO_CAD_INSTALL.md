# text-to-cad 安装与使用说明

来源：[earthtojake/text-to-cad](https://github.com/earthtojake/text-to-cad)（MIT）。按官方 README 的"Ask your agent"方式装到本机 DSH，本文件记录实际落地结果与踩坑。

安装日期：2026-08-20 ｜ 状态：已完成并验证

## 装了什么（用户级，不在本仓库内）

| 组件 | 位置 | 版本 |
| --- | --- | --- |
| uv / uvx | `C:\Users\win\.local\bin\uv.exe`、`uvx.exe` | 0.13.4 |
| cadgen（CAD 内核命令行） | 由 uvx 按需解析，缓存于 `%LOCALAPPDATA%\uv` | 0.7.26 |
| 托管 Python | `%LOCALAPPDATA%\uv\cache\archive-v0\...` | CPython 3.13.16 |
| 12 个技能 | `C:\Users\win\.dsh\skills\` | latest 分支，85 个文件 |
| CAD 构建守护进程 | `%USERPROFILE%\.local\bin` 触发的 uv 环境 | 按需启动 |

技能清单：`bambu-labs`、`cad`、`dfam-check`、`dfm`、`dxf`、`engineering-drawing`、`gcode`、`sdf`、`sendcutsend`、`srdf`、`step-parts`、`urdf`。

已把 `%USERPROFILE%\.local\bin` 追加到用户 PATH（原来没有），新开终端后 `uv --version`、`uvx --version` 可直接用。

没有改动本仓库的 Python 环境：Aegis 仍用 `.venv`（Python 3.14），cadgen 用 uv 托管的 3.13，两者互不干扰。

## 验证结果

```powershell
uvx --no-config --managed-python --python 3.13 --from cadgen==0.7.26 cadgen doctor <技能目录>
```

实测：cadgen 0.7.26；python 3.13.16；CAD 内核 OK（OCP 3.0 导入成功，未被 Windows Smart App Control 拦截）；daemon `7a61b1004838`。

建模冒烟测试（工作区临时目录内）：

```python
from __future__ import annotations
from cadgen import build123d as bd
from cadgen import step

@step
def bracket() -> bd.Shape:
    back = bd.Box(60, 4, 40).located(bd.Location((0, 36, 0)))
    base = bd.Box(60, 40, 4).located(bd.Location((0, 20, 2)))
    return (base + back).clean()

if __name__ == "__main__":
    bracket()
```

`uvx ... python src/bracket.py` → `built src/bracket.step`（44204 字节，约 1.8s，ISO-10303-21 / AP214）。验证完已删除临时目录。

## 日常用法（DSH 内）

技能从用户级目录自动加载（provider rank 400），直接说出需求即可，例如"用 text-to-cad 的 cad 技能把这台设备的外壳建模成 STEP"。也可以显式调用 `skill cad`。

模型契约（来自技能 references/step-generation.md）：

- 模型是普通 Python 脚本：`from cadgen import build123d as bd` + `from cadgen import step`；
- `@step` 装饰器只**声明**输出，不执行；只有 `if __name__ == "__main__": bracket()` 才真正构建；
- 模型函数不得带参数，默认输出同目录/stem 同名 `.step`，可用 `@step(out="STEP/x.step")` 指定；
- **`from __future__ import annotations` 必须是首行**（否则 `-> bd.Shape` 在导入时求值，会提前触发 "the CAD kernel was imported before ..." 报错）；
- 运行：`uvx --no-config --managed-python --python 3.13 --from cadgen==0.7.26 python src/bracket.py`；
- 导出/渲染：`cadgen stl build STEP/x.step STL/x.stl`、`cadgen step snapshot STEP/x.step tmp/review.png`。

## 踩坑记录（再次安装时直接照此避坑）

1. **网络**：本机 `github.com:443` 不可直连（clone 超时），`raw.githubusercontent.com` 被重置。可用 `api.github.com`、`codeload.github.com`；依赖一律走 PyPI。git 需 `-c http.sslBackend=openssl` 才能握手。
2. **模型文件不能带 UTF-8 BOM，也不要写非 ASCII 字符**：cadgen 用 `read_text()` + `ast.parse` 解析模型，BOM 会让首行 `from __future__` 报 `SyntaxError`；源码里有中文注释（UTF-8 编码）时同样报 `RuntimeError: Failed to parse src/xxx.py`——因为按本地代码页解码后已经不成 Python 语法。注释用英文，中文需求留在对话里。用 PowerShell 写文件时务必 `[System.IO.File]::WriteAllText($p, $code, [System.Text.UTF8Encoding]::new($false))`。
3. **沙箱下的 WinError 5**：若 DSH 处于 workspace-write 沙箱，cadgen 在输出目录建暂存目录（`TemporaryDirectory(..., dir=输出目录)`，内部 `os.mkdir(..., 0o700)`）与最后的 `os.replace` 都会 `[WinError 5] 拒绝访问`。这是沙箱 ACL 限制，不是安装问题；需在 danger-full-access 下运行（当前会话已是）。
4. **`cadgen doctor` 退出码 1**：若传入的技能目录没有 README 里的 pin（`pin none found (no SKILL.md to check)`），doctor 以 1 退出，但版本/内核检查仍通过，不影响使用。
5. **遥测默认开启**：cadgen 默认上报使用统计/崩溃报告（`sharing on`）。关闭：`uvx ... cadgen telemetry off`；查看：`cadgen telemetry status`。本机当前保持默认（开启）。

## 卸载

```powershell
Remove-Item "$env:USERPROFILE\.local\bin\uv.exe","$env:USERPROFILE\.local\bin\uvx.exe"
Remove-Item "$env:USERPROFILE\.dsh\skills" -Recurse
uv cache clean; uv python uninstall 3.13
Remove-Item "$env:LOCALAPPDATA\cadgen-state" -Recurse   # 状态与缓存
```

并从用户 PATH 中删去 `%USERPROFILE%\.local\bin`。
