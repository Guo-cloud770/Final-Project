# 潮汐模拟盘 · 非公开安装指南

解压完整的 Tide-Private-Installers.zip，保留同一目录下的 `static` 和 `packages` 文件夹，双击 **安装中心.html**。也可直接从 packages 文件夹选择目标电脑的安装包。Windows 版使用原生 Qt 窗口。macOS 和 Linux 包仍使用本机网页界面。只需传输选中的文件，切勿附带个人数据目录。安装包未做商业代码签名或 macOS 公证，系统可能提示核实来源。

## Windows x64

双击 `Tide-Windows-x64.exe` 或 `Tide-Windows-x64-Classroom.exe`，按提示为当前用户安装。桌面和开始菜单的 **潮汐模拟盘** 启动原生 Qt 客户端，无需浏览器、WebView 或 8765 服务。程序在 `%LOCALAPPDATA%\TidePaperDesktop\Tide.exe`，数据在相邻的 `local` 目录。关闭窗口会停止本客户端的行情刷新、撮合和自动交易。按 Ctrl+K 搜索，F5 刷新，Esc 返回，Ctrl+1 至 Ctrl+4 切换页面。

旧网页服务的目录 `%LOCALAPPDATA%\TidePaper` 与原生客户端相互独立。安装器会更新经校验的旧快捷方式，保留旧版数据，不自动迁移。已打开的旧窗口不会随升级切换。旧服务可在原终端按 Ctrl+C 停止。请勿同时使用不同版本操作同一数据库。

更新时关闭原生客户端后重跑安装包。卸载时移除桌面及开始菜单中的客户端快捷方式和安装目录内的 Tide.exe。保留 local 与 Tide.install.json 即可保留账户并支持重新安装。课堂签名不具有公共信任，不要关闭电脑安全防护。

## macOS

在苹果菜单的「关于本机」查看芯片。Apple 芯片选择 `Tide-macOS-Apple-Silicon.tar.gz`，Intel 芯片选择 `Tide-macOS-Intel.tar.gz`。解压后打开 PaperTrade 文件夹，双击 `platform/install.command`，完成后从用户的「应用程序」打开潮汐模拟盘。

- 直接启动可用 `platform/start.command`。退出后可双击 `platform/uninstall.command` 卸载，账户会保留。
- 程序位于 `~/Library/Application Support/TidePaper/program`，账户位于其相邻的 accounts 文件夹。

## Linux

面向带有桌面环境的 glibc 发行版。用 `uname -m` 查看架构。x86_64 选择 `Tide-Linux-x64.tar.gz`，aarch64 选择 `Tide-Linux-arm64.tar.gz`。在目标电脑上解压，保留符号链接和执行权限。在 PaperTrade 目录打开终端，执行以下命令，然后从应用列表启动潮汐模拟盘。

```sh
sh platform/install.sh
```

- 直接启动用 `sh platform/start.sh`，卸载用 `sh platform/uninstall.sh`。账户会保留。
- 默认程序目录为 `~/.local/share/tide-paper/program`，账户位于相邻的 accounts 文件夹。若设置绝对路径 XDG_DATA_HOME，则改用其下的 tide-paper 目录。
- macOS 和 Linux 均可使用同一发行包重新安装程序以更新。请先退出旧版。自带运行环境不可用时，启动脚本会检查本机是否有包含 SQLite、SSL 和 scrypt 的 Python 3.11 或更新版本。

## 本机网页与浏览器安装

运行可选的 `python app.py --open` 后，浏览器访问 [模拟盘](http://127.0.0.1:8765/)。页面顶栏的下载按钮可进入[本机安装中心](http://127.0.0.1:8765/install)。桌面安装版未附带其他系统的安装文件，如需跨电脑安装请保留原始合集。

浏览器支持网页应用安装时，可以选择「安装网页应用」或使用浏览器的安装菜单。安装后的网页入口提供独立窗口，仍需电脑运行本机模拟盘服务。电脑重启后请先启动桌面程序。网页应用仅缓存服务中断提示页。退出服务将暂停行情更新、后台撮合和自动交易，浏览器关闭本身不会停止服务。安装包不设开机自启。

本项目不发布公网网址，不开放局域网端口。模拟资金、账户和持仓保存在当前电脑中，其他设备无法自动同步。同一电脑上能访问本地文件的其他用户仍可能读取这些文件。程序会通过互联网请求公开行情。用户另行启用的模型、短信或邮件服务会收到相应请求。演示短信弹窗仅在 Windows 版本启用。

## 开发者重建

在完整源码目录，使用 64 位 Windows Python，先在虚拟环境运行 `python -m pip install -r requirements-desktop.txt`。再执行 `python build_windows.py`。按 runtime-lock.json 所列官方 URL 准备 CPython 可移植运行环境及 licenses 子目录，运行 `python build_release.py --runtimes <存放目录>`。程序校验原包和许可文件 SHA-256，再构建四份 tar.gz、静态安装页和合集。已有全部系统安装包时，可单独用 `python build_release.py` 更新静态页和合集。各平台文件摘要见 `packages/SHA256SUMS`。

macOS 与 Linux 包保留 [Python Build Standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) 原始运行文件及许可说明，附加许可证在 `runtime/python/licenses`。
# 个人行情与通用安装包

普通 Windows 桌面包和跨平台安装合集均可直接查看公开报价。个人长桥授权由每台电脑的当前系统用户自行管理，不随软件发送。各设备从同一份公开行情快照开始，联网后独立刷新，没有共享资金或行情转发服务。

使用 `python build_windows.py --classroom --personal` 可为已获授权的个人 Windows 账户单独构建 `Tide-Personal-Local-Only.zip`，仅供本人在同一 Windows 用户环境下重装。它包含构建时可核验的部分市场样本和最多九张分时图，使用该用户的 Windows DPAPI 加密。每只证券保留原始报价时间。断网时显示个人快照或公开快照，不能按快照撮合。不嵌入授权令牌、个人投资组合或自选列表。标准安装包请使用 `python build_windows.py --classroom` 构建，两类输出分目录存储。

