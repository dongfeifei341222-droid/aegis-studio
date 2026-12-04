# Windows 桌面 Alpha

便携目录包含 AegisStudio.exe、Python、CadQuery/OCCT 和浏览器页面。启动需要 Microsoft Edge WebView2；Windows 10/11 通常已有该运行时。首次启动在 `%LOCALAPPDATA%\AegisStudio` 创建空 `.env` 示例；填写 DeepSeek Key 后重启应用。开发项目的 `.env` 不会复制进 EXE 或安装包。

双击 `AegisStudio.exe` 打开桌面工作台。每个实例持有自己的临时本地端口，关闭窗口会停止它启动的服务和计算作业。源码工作台可同时使用固定的4173/8000端口。桌面资产目录只读，导出、作业记录和配置放在用户数据目录。目录与特征树目前仍为页面会话内存，请保存每个零件。

安装包仅安装到当前用户，不需要管理员权限。卸载仅删除交付文件和快捷方式，保留 `%LOCALAPPDATA%\AegisStudio` 用户数据。未知文件留在安装目录，不递归删除。更新前关闭应用，备份设计文件；跨版本迁移、断电升级恢复尚未验收。请勿将开发者本机安装通过视为两台干净机器验收。

冻结内核验收可在命令行运行：

```powershell
.\AegisStudio.exe --self-test C:\Temp\aegis-selftest.json
```

该检查使用临时数据目录，执行真实 HTTP→隔离进程→带凹槽实体→STEP/STL 下载→OCCT STEP测量；不调用 AI，不读取用户 Key。它不代替窗口交互或独立CAD导入验收。

此版本未签名，为本地 Alpha 测试产物。第三方通知和 SBOM 随目录提供；OCCT 动态库保留为独立 DLL。商业二进制分发、源代码提供/替换库义务、应用许可证和签名仍需完成核对。
