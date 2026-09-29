# Installation / 安装与接入

## Ubuntu package (recommended)

Download `sessionglow_0.2.0_amd64.deb` and `SHA256SUMS` from the [v0.2.0 release](https://github.com/YidaHao/SessionGlow/releases/tag/v0.2.0):

```bash
sha256sum -c SHA256SUMS
sudo apt install ./sessionglow_0.2.0_amd64.deb
sessionglow
```

The package installs `/usr/bin/sessionglow`, an application-menu entry, and its runtime at `/usr/share/sessionglow`. Apt resolves the system Python/PyQt5 dependencies. The first normal launch registers a plugin entry for the current user; `--demo`, `--render` and `--no-plugin-install` do not register it. **Restart your actual OpenCode terminal or server after installation or upgrade.**

Registration can also be done explicitly, without opening a window:

```bash
sessionglow --install-plugin
```

The user-owned entry is `~/.config/opencode/plugins/sessionglow.js`, or `$XDG_CONFIG_HOME/opencode/plugins/sessionglow.js` when configured. Only entries managed by SessionGlow are replaced. The package never changes `opencode.json`, scans other users' home directories or enables autostart.

### Upgrade / uninstall

Close the panel, then install the new release:

```bash
sudo apt install ./sessionglow_X.Y.Z_amd64.deb
sessionglow
```

Restart the actual OpenCode process to reload plugin code. Before uninstalling:

```bash
sessionglow --uninstall-plugin
sudo apt remove sessionglow
```

Restart OpenCode. Your settings and history remain at `~/.config/sessionglow/` and `~/.local/state/sessionglow/`. If the package was removed first, the managed plugin safely returns no hooks while its source is missing; remove the remaining `sessionglow.js` entry manually. `apt purge` does not delete user-owned settings either.

### Migrate from source

Close the old panel and remove its per-user launcher to avoid shadowing the system launcher:

```bash
# From the old source checkout, before opening the packaged app
/usr/bin/python3 install.py --uninstall
sessionglow
```

The packaged first launch recreates the plugin entry with its installed path. Session history and settings are shared. Do not alternate source and packaged normal launches unintentionally: whichever explicitly registers the plugin last determines its source path.

### Supported release target

v0.2.0 targets Ubuntu 22.04 / GNOME / X11 / amd64 and adds OpenCode v2 support while retaining v1. AppImage is deferred pending portable runtime and lifecycle verification. Qt/Python are system dependencies and retain their respective licenses; MIT applies to SessionGlow's own code.

## 推荐：通过 Debian 软件包安装

从 Release 下载 `.deb` 和校验文件后，按上面的命令验证并用 `apt install` 安装。首次正常打开面板会自动为当前用户注册插件，然后需重启实际使用的 OpenCode。`sessionglow --demo` 可预览效果，`sessionglow --install-plugin` 可单独注册插件。

升级使用 `sudo apt install ./sessionglow_X.Y.Z_amd64.deb`。卸载前运行 `sessionglow --uninstall-plugin`，再 `sudo apt remove sessionglow`。设置与历史会保留；先删包时，残留受管入口会安全返回空结果，可手动删除。源码迁移前运行原仓库的 `install.py --uninstall`，避免旧的用户启动项覆盖系统启动项。

以下为源码安装与各类 OpenCode 接入的详细说明；软件包用户可直接跳到“根据 OpenCode 启动方式接入”。

SessionGlow 分为两个部分：Ubuntu 桌面上的悬浮面板，以及运行在 OpenCode 进程中的插件。插件把真实会话状态发给面板；仅打开面板不会自动发现其他进程里的任务。

已验证：Ubuntu 22.04.5、GNOME/X11、Python 3.10、PyQt5；v1 接入在 OpenCode 1.18.31/1.18.33 验证，当前源码的 v2 接入在 OpenCode 2.0.19 + OpenChamber 2.0.3 验证。无需编译或安装 npm 依赖。

## OpenCode 2 / OpenChamber 2

OpenCode 2 使用 `id + setup(ctx)` 插件定义、服务器级事件订阅及 `/api/*` 接口；v1 使用 `server()`/旧 hooks。这是实现接口变化，不能只把配置中的 `plugin` 改为 `plugins` 就让旧插件兼容。

v0.2.0 入口同时提供两种实现（v1 对象入口要求 OpenCode ≥ 1.18.29）。软件包升级后执行 `sessionglow --install-plugin`；源码更新后执行：

```bash
# 在 SessionGlow 仓库根目录
./run.sh --install-plugin
```

它更新当前用户的受管 `sessionglow.js`，不改写 OpenChamber 自动生成的 `opencode.managed.json`，也不禁用其他插件。原先直接 re-export 源码的本机入口仍可用；早期安装器生成的“只调用函数”的入口需要更新。

OpenCode 2 会监视配置/插件目录，本机已验证可热加载双版本入口。等几秒后检查 `http://127.0.0.1:8790/health` 的 `sources`。没有出现实际后台来源时，等待任务空闲后重启它；v1 仍需完整重启。不要在运行中的任务上强制重启服务。

**先分清两套二进制**：本机终端 `opencode --version` 是 1.18.33，而 OpenChamber 用 `/home/ch3cooh/.opencode/bin/opencode` 2.0.19。v2 服务的 `/api/info` 返回实际版本；有认证时使用原服务的认证配置，不能仅凭 PATH 中的版本判断。OpenChamber 2 当前管理动态端口，具体值仍以面板来源或进程为准。

v2 新建的空会话会显示灰色待机灯，并按创建时间进入列表；发起任务后按任务时间排序。v2 适配器处理 `session.execution.*`、`permission.*` 和 `form.*`，只认领所属目录的会话。启动时回填该目录最近 32 个会话的元数据，优先用插件本地保存的任务开始时间；初次接入的旧会话没有记录时以创建时间排序。v2 历史/活动/表单回填使用同一服务的 loopback API，需服务以明确的非零 `--port` 启动（OpenChamber 管理后台符合此条件）；没有显式端口时仍订阅实时事件，但不承诺历史回填。

此支持包含在 v0.2.0 `.deb` 中。v0.1.0 的插件不能用于 OpenCode 2，需升级软件包或源码；首次打开新版包会更新受管插件入口，仍需核对实际 OpenCode 进程是否已重载。

## 1. 源码安装：准备依赖

```bash
sudo apt install python3-pyqt5
```

当前机器已安装。启动器使用 `/usr/bin/python3`，不受 Conda 或虚拟环境切换影响。OpenCode 需要能在终端通过 `opencode --version` 运行。

## 2. 安装插件和应用菜单入口

在仓库根目录执行：

```bash
/usr/bin/python3 install.py
```

当前仓库位置是 `~/Workspace/SessionGlow`，也可以使用完整路径：

```bash
/usr/bin/python3 ~/Workspace/SessionGlow/install.py
```

安装内容：

| 文件 | 用途 |
| --- | --- |
| `~/.config/opencode/plugins/sessionglow.js` | OpenCode 全局插件入口，引用仓库里的 `plugin/sessionglow.mjs` |
| `~/.local/share/applications/sessionglow.desktop` | Ubuntu 应用菜单入口 |

不需要 `sudo`。安装器保留现有 `opencode.json` 和其他插件。仓库移动后，重新运行安装器可更新受管入口中的绝对路径；如果已有入口是用户自定义代码或符号链接，安装器会提示检查，不会直接覆盖。

从此前的 WindowRag 切换时使用：

```bash
/usr/bin/python3 ~/Workspace/SessionGlow/install.py --replace-windowrag
```

旧入口会改名为 `windowrag.js.disabled`。同时从旧程序的托盘退出 WindowRag。

## 3. 打开面板

```bash
~/Workspace/SessionGlow/run.sh
```

或在 Ubuntu 应用菜单搜索 **SessionGlow**。只运行一个真实面板即可；重复启动会报告 8790 端口占用。先看效果可以运行 `run.sh --demo`，但演示模式不接收真实会话。

## 4. 根据 OpenCode 启动方式接入

### 终端直接运行 OpenCode

安装插件后，退出并重新启动 OpenCode。在你原来的项目目录运行：

```bash
opencode -c
```

`-c` 继续最近的会话。面板无需跟着重启。发起任务后相应灯管应变为蓝色。

### 独立服务：`opencode serve --port 4096`

插件必须加载在 **服务端进程** 中。仅刷新浏览器、重启客户端或在另一个终端启动 OpenCode，不会更新这个已运行的服务。

等待该服务上的任务结束，在运行它的终端按 Ctrl+C，然后按原配置重新启动：

```bash
opencode serve --hostname 127.0.0.1 --port 4096
```

如果原服务使用 `OPENCODE_SERVER_PASSWORD`、`OPENCODE_SERVER_USERNAME` 或其他配置环境变量，重新启动时沿用它们。由 systemd 等进程管理器运行的服务，应通过原管理器重启，保留原有配置。

OpenCode 按项目目录初始化插件。在客户端打开你要看的项目/会话后，插件会回填近期会话并开始上报。面板默认只列最近发起任务的 5 个主会话。

### OpenChamber 自动管理的 OpenCode

OpenChamber 可以自行启动一个使用动态端口的 OpenCode 服务。**它不一定连接你另开的 4096 服务。** 安装插件后，等待任务结束，通过 OpenChamber 自身重启其管理的后台：

```bash
openchamber status
openchamber restart --port 3000
```

`3000` 是 OpenChamber 网页端口，不是 OpenCode API 端口；如果你的网页使用其他端口，请替换。刷新页面并打开对应项目。重启后自动管理的 OpenCode API 端口可能变化。

如果 OpenChamber 连接的是外部服务，重启 OpenChamber 通常只重连，并不会重启外部 OpenCode。此时还需按上一节重新启动对应服务。

### 明确让 OpenChamber 使用已有的 4096 服务

先运行外部服务，再用以下环境启动 OpenChamber：

```bash
# 终端一：使用你原有的 OpenCode 配置和认证环境
opencode serve --hostname 127.0.0.1 --port 4096

# 终端二：同样沿用外部服务的认证环境
OPENCODE_HOST=http://127.0.0.1:4096 OPENCODE_SKIP_START=1 \
  openchamber serve --port 3000
```

如果 3000 上已经有 OpenChamber，先等待任务结束并用 `openchamber stop --port 3000` 停止，再按上面的方式启动。独立服务开启密码时，OpenChamber 启动环境中的用户名/密码也必须与它一致；不要将密码写入仓库或文档。

以上参数已核对本机 `openchamber --help`。不同版本可先检查帮助中的 `OPENCODE_HOST`、`OPENCODE_PORT` 和 `OPENCODE_SKIP_START`。

## 5. 验证连接和实际来源

```bash
curl -s http://127.0.0.1:8790/health | /usr/bin/python3 -m json.tool
```

检查返回值：

- `connections`：有效的项目插件连接数量。一个服务可初始化多个项目，所以它不等于服务数或会话数。
- `sources`：各连接的 `endpoint`、`pid`、`directory`、`session_count` 和心跳时间。
- `sessions`：面板当前显示的主会话、状态、项目目录和连接情况。
- `max_sessions`：当前显示数量上限。

例如 `sources[].endpoint` 为 `127.0.0.1:4096`，才证明有来自这个服务的插件连接。动态端口的地址也会在这里显示。旧版本插件的来源字段可能为空，完整重启对应 OpenCode 后更新。

桌面面板与插件必须属于同一个本机用户环境，且插件发送端口一致。服务若运行在其他用户、容器或远程机器中，不会使用本用户的 `~/.config/opencode/plugins/`；本版本默认只覆盖本机接入。

## 自定义面板端口

OpenCode API 端口和 SessionGlow 接收端口是不同概念。默认前者可能是 4096，后者固定为 8790。

```bash
# 面板
~/Workspace/SessionGlow/run.sh --port 8791

# OpenCode 终端
SESSIONGLOW_PORT=8791 opencode

# 或 OpenCode 服务，API 仍使用 4096
SESSIONGLOW_PORT=8791 opencode serve --hostname 127.0.0.1 --port 4096
```

由 OpenChamber 自动启动的服务需从 OpenChamber 启动环境继承 `SESSIONGLOW_PORT`。

## 更新与卸载

只改灯管绘制：退出并重新打开 SessionGlow 即可。

修改插件：v1 需完整重启对应的 OpenCode 服务或终端。v2 支持受监视文件自动重载，先用 `/health` 核实；若依赖文件不在监视范围，仍需在任务结束后重启实际服务。仅刷新网页或调用 v1 的 `/instance/dispose` 不能保证重载。

源码安装的用户先从面板菜单退出，再在原仓库运行：

```bash
/usr/bin/python3 install.py --uninstall
```

这会移除受管插件以及指向当前仓库的用户启动项；自定义入口不会被删除。再重启 OpenCode。仓库、`~/.config/sessionglow/` 配置和 `~/.local/state/sessionglow/` 历史摘要会保留，按需自行清理。程序默认不会设置开机自启。软件包用户请使用本文顶部的 `sessionglow --uninstall-plugin` 与 `apt remove` 流程。

下一步：[日常使用与排查](USAGE.md)。
