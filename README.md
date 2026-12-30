<div align="center">

<img src="icon_256.png" width="96" height="96" alt="Bubble Dock Logo" />

# Bubble Dock

**Windows 桌面液态悬浮收纳气泡**  
*A lightweight floating liquid-bubble dock for organizing Windows desktop shortcuts.*

[![Release](https://img.shields.io/github/v/release/Tylan-0110/BubbleDock?color=3B82F6&label=Release)](https://github.com/Tylan-0110/BubbleDock/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D4?logo=windows&logoColor=white)](https://github.com/Tylan-0110/BubbleDock/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.13%20%2B%20PySide6-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-22C55E)](LICENSE)

[**简体中文**](#简体中文) · [**English**](#english) · [**下载安装包 / Download**](https://github.com/Tylan-0110/BubbleDock/releases/latest)

</div>

---

<div align="center">

| 收起态 · Collapsed | 展开态 · Expanded |
| :---: | :---: |
| <img src="assets/demo_collapsed.png" width="240" alt="Collapsed Bubble" /> | <img src="assets/demo_expanded.png" width="420" alt="Expanded Bubble" /> |

</div>

---

## 简体中文

> 收起时是一颗轻轻呼吸的半透明水珠，点击后流体展开成收纳面板。  
> **不改任务栏 · 不动壁纸 · 无账号 · 无遥测 · 纯本地存储。**

### 核心亮点

| 模块 | 功能说明 |
| :--- | :--- |
| **液态气泡外观** | 超椭圆流体轮廓与呼吸动效；支持 **5 种形状**（圆角矩形、长方形、正方形、圆形、椭圆形）、**8 套配色**、**5 档透明度**（25%–80%） |
| **多气泡管理** | 右键可新建 / 删除气泡、重命名（最多 3 个汉字或 6 个英文字母）、自由切换外观 |
| **安全收纳，原件不动** | 支持拖入或右键「添加文件…」收纳 `.lnk`、`.url`、`.exe`、文件夹与普通文件；`.exe`、文件夹和普通文件只在气泡内创建带正确工作目录的快捷方式，**原文件原地保留** |
| **绝不丢图标** | 拖出气泡、右键「移出气泡」、删除气泡或卸载软件时，快捷方式都会自动**放回桌面** |
| **拖拽整理** | 支持「自动排列」（紧凑对齐）与「自由排列」（留空位、互换位置），每个气泡最多 12 个入口 |
| **高清图标与容错** | 调用 Windows Shell `SHIL_JUMBO` 提取 256px 大图标并缩至 96px，支持 Microsoft Store 应用包内 Logo；失效快捷方式设有 **10 分钟宽限期**，防止软件更新时误删 |
| **轻巧省心** | 窗口置顶（弹出菜单/对话框时自动让位）；收起态自动降频至 **10fps** 省 CPU；全局开机自启；多显示器拖动支持 |
| **更新通道** | 内置 GitHub Releases 更新检查（直连跳转，无 API 限流），支持右键/托盘手动检查与可选的启动静默提醒 |

### 快速开始

1. 前往 [**Releases**](https://github.com/Tylan-0110/BubbleDock/releases/latest) 下载最新的 **`BubbleDockSetup.exe`**。
2. 双击运行安装（免管理员权限，默认创建桌面与开始菜单入口）。
3. 将常用快捷方式、软件或文件拖入气泡即可使用；右键气泡或系统托盘可调整外观与设置。

> **安装提示**：本程序未购买商业代码签名证书。首次运行时如出现 Windows SmartScreen 蓝色提示框「Windows 已保护你的电脑」，点击 **「更多信息 → 仍要运行」** 即可。  
> **升级提示**：直接运行新版安装包覆盖安装即可，气泡位置、外观与收纳图标全部自动保留。

### 数据与隐私

所有数据纯本地保存于 `%APPDATA%\BubbleDock\`：

- `config.json`：气泡外观、位置、收纳项、全局开机自启与更新提醒开关
- `items\`：收纳的快捷方式文件
- `bubble.log`：滚动运行日志

- **开机自启**：仅在开启时写入当前用户的 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`。
- **联网说明**：仅在检查更新时只读请求 GitHub Releases 跳转地址（不上传任何用户数据）；可在系统托盘取消勾选「启动时检查更新」保持完全离线。

### 从源码运行与打包

```powershell
# 运行源码
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py

# 使用 PyInstaller 打包（--onedir）
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --clean BubbleDock.spec
```

安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php) 后编译 `BubbleDock.iss`，即可在 `dist\` 目录生成 `BubbleDockSetup.exe`。

### 已知限制

- 仅支持 Windows 10 / 11 64 位。
- 不同缩放比例（如 100% 与 125% 混用）的多显示器场景尚未深度测试。

---

## English

> Collapses into a softly breathing translucent water droplet; clicks open into a fluid floating dock panel.  
> **No taskbar tweaks · No wallpaper changes · No accounts · No telemetry · Local-first.**

### Key Features

| Category | Details |
| :--- | :--- |
| **Liquid Aesthetics** | Superellipse fluid contour with subtle breathing motion; **5 shapes** (rounded rect, wide rect, square, circle, ellipse), **8 color themes**, and **5 opacity levels** (25%–80%) |
| **Multi-Bubble Support** | Create/delete bubbles, rename (up to 3 CJK chars or 6 ASCII chars), and customize each bubble independently |
| **Safe Shortcut Storage** | Drag & drop or use *Add files…* for `.lnk`, `.url`, `.exe`, folders, and files; `.exe`, folders, and regular files create shortcuts with proper working directories while leaving **originals untouched** |
| **Zero Lost Shortcuts** | Dragging out, right-clicking *Remove*, deleting a bubble, or uninstalling automatically **restores shortcuts back to the Desktop** |
| **Flexible Arrangement** | Switch between *Auto arrange* (compact) and *Free arrange* (keep empty slots, swap positions); up to 12 items per bubble |
| **Crisp Icons & Safety** | Extracts 256px icons via Windows Shell `SHIL_JUMBO` (scaled to 96px) plus Microsoft Store package logos; **10-minute grace period** prevents accidental pruning during app updates |
| **Desktop Friendly** | Always-on-top that yields to menus/dialogs; idle droplet throttles to **10fps**; global autostart toggle; multi-monitor drag support |
| **Built-in Updater** | Lightweight GitHub Releases redirect check (no API rate limits) via context menu/tray, with optional silent startup notification |

### Quick Start

1. Download the latest **`BubbleDockSetup.exe`** from [**Releases**](https://github.com/Tylan-0110/BubbleDock/releases/latest).
2. Run the installer (no administrator privileges required).
3. Drag desktop shortcuts, apps, or files straight into the bubble; right-click the bubble or tray icon to customize.

> **SmartScreen Note**: This project is not commercially code-signed. If Windows SmartScreen appears on first launch, click **More info → Run anyway**.  
> **Upgrading**: Just run the newer installer over the existing copy—all bubbles, positions, and shortcuts are preserved automatically.

### Data & Privacy

All data is stored locally under `%APPDATA%\BubbleDock\`:

- `config.json` — bubble layouts, appearance, items, autostart, and update preferences
- `items\` — stored shortcut files
- `bubble.log` — rotating runtime log

- **Autostart**: writes only to the current user's `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` when enabled.
- **Network**: read-only GitHub Releases redirect check when checking for updates (zero user data sent). Uncheck *Check for updates on startup* in the system tray to stay completely offline.

### Build from Source

```powershell
# Run from source
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py

# Bundle with PyInstaller (--onedir)
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --clean BubbleDock.spec
```

Compile `BubbleDock.iss` with [Inno Setup 6](https://jrsoftware.org/isinfo.php) to produce `dist\BubbleDockSetup.exe`.

### Known Limitations

- Windows 10 / 11 (64-bit) only.
- Mixed-DPI multi-monitor setups (e.g. 100% + 125%) have not been extensively tested yet.

---

<div align="center">

## 许可证 · License

Released under the [MIT License](LICENSE) · Copyright © 2026 [Tylan-0110](https://github.com/Tylan-0110)

</div>
