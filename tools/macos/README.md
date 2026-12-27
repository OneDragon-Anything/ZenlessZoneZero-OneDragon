# 🍎 macOS 云·绝区零一条龙

在 Apple Silicon Mac 上用桌面界面配置和运行日常，也可以通过本机 HTTP / MCP 服务提交任务。运行时请保持 Mac 已解锁，云游戏使用前台键鼠，会移动系统鼠标。

## 🚀 安装

1. 准备 Apple Silicon Mac（依赖要求 macOS 14 或更高，实测 26.0.1），打开国服「云·绝区零」，登录并确认能用简体中文进入游戏。
2. 在终端运行 `xcrun --find clang`。如果找不到编译器，运行 `xcode-select --install` 并等安装完成。
3. 在终端执行以下命令。安装需要访问 GitHub Releases、conda-forge 和 PyPI。请选择长期保留、路径无空格的项目目录。

```sh
mkdir -p ~/Developer && cd ~/Developer
git clone --branch feat/cloud-client-macos-v2 https://github.com/alibaba-miji/ZenlessZoneZero-OneDragon.git
cd ZenlessZoneZero-OneDragon
tools/macos/setup.sh
tools/macos/onedragon gui
```

安装脚本会创建项目专用的 Conda 环境 `.install/macos/env`、校验四组识别模型，并将「绝区零一条龙」安装到「应用程序」。下载中断可重跑安装命令。需要保留另一份安装时，用 `tools/macos/setup.sh --app-dir "$HOME/Applications/OneDragon"` 指定独立的应用目录，更新和开发测试时沿用同一参数。以后可直接从 Finder 打开。

<details>
<summary>浏览器能访问 GitHub，终端下载超时</summary>

如果已配置 macOS 手动 HTTPS 代理，在同一终端执行以下命令，然后重试下载。只使用自动代理脚本（PAC）的网络，请向网络管理员取得终端可用的代理地址。

```sh
export https_proxy="$(/usr/bin/python3 -c 'from urllib.request import getproxies_macosx_sysconf as p; print(p().get("https", ""))')"
export HTTPS_PROXY="$https_proxy"
export no_proxy="localhost,127.0.0.1,::1${no_proxy:+,$no_proxy}${NO_PROXY:+,$NO_PROXY}"
export NO_PROXY="$no_proxy"
```

</details>

## 🎮 授权与首次运行

1. 打开一条龙的 **设置 → 游戏设置 → 当前桌面应用的系统权限**。在 macOS **系统设置 → 隐私与安全性** 里，为「绝区零一条龙」开启 **辅助功能**（键鼠）和 **屏幕与系统音频录制**（识别画面）。使用全局快捷键时还需开启 **输入监控**。
2. 如果系统列表里找不到应用，在项目目录执行 `open -R "$(cat .install/macos/gui-path)"`，将 Finder 选中的应用添加到对应权限列表。按系统提示重开应用，回到游戏设置点「刷新」。首次截图若弹出录制确认，点允许后继续任务。
3. 在 **一条龙 → 每日抽签** 的任务卡点「运行」，用它验证入场、识别和操作。要运行整组日常，勾选所需任务后点「开始」。

macOS 使用 CPU 识别画面。**资源** 页可以更新模型，代码更新请按下方「更新与卸载」操作。

## 🛠️ 本机服务（可选）

从项目目录执行。首次运行 `doctor` 时，如提示缺少权限，给启动服务的终端开启对应权限并重开终端。

```sh
tools/macos/onedragon doctor
tools/macos/onedragon start
tools/macos/onedragon status
```

| 用途 | 命令或地址 |
| --- | --- |
| 执行当前启用的日常 | `tools/macos/onedragon one-dragon` |
| 列出任务 / 单独运行每日抽签 | `tools/macos/onedragon apps` / `tools/macos/onedragon run daily_signin` |
| 停止当前任务 / 关闭服务 | `tools/macos/onedragon cancel` / `tools/macos/onedragon stop` |
| MCP（Streamable HTTP） | `http://127.0.0.1:23001/mcp` |

桌面和服务共用账号，等当前任务结束后再切换入口。桌面和服务日志分别在 `.install/macos/gui.log` 和 `.install/macos/server.log`。[HTTP 与 MCP 接口](../../docs/develop/zzz/backend/README.md)

## 🧪 开发测试（可选）

在项目根目录检出配套测试并运行完整回归。

```sh
tools/macos/setup.sh --dev
git clone --branch feat/cloud-client-macos-v2 https://github.com/alibaba-miji/zzz-od-test.git zzz-od-test
git -C zzz-od-test switch --detach 5ab29a17647900d38257aa0df194b93fb4414928
tools/macos/onedragon test -q
```

## 🧹 更新与卸载

- **从旧分支迁移**　原 `feat/macos-cloud-client` 或 `feat/cloud-client-macos` 用户先退出桌面应用、停止服务，备份 `config/` 和自定义画面。工作区干净后执行 `git fetch origin`、`git switch feat/cloud-client-macos-v2`、`tools/macos/setup.sh`。如编辑过旧版内置云画面，请对照 `src/zzz_od/cloud/screen_info/` 合入自己的修改。
- **更新**　退出桌面应用、关闭服务，备份 `config/` 和自定义资源。在项目目录执行 `git pull --ff-only`、`tools/macos/setup.sh`，再重新打开。
- **卸载**　退出应用、关闭服务。用 `cat .install/macos/gui-path` 和 `dirname "$(readlink .install/macos/qt-plugins)"` 查到应用与本项目的 Qt 缓存，将这两项和项目中的 `.install/macos/` 移到废纸篓即可删除运行环境。若也要移除模型和源码，备份 `config/` 和自定义资源后再删除项目目录。
