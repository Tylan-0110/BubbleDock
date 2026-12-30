# Bubble Dock

一个常驻 Windows 桌面的**液态收纳气泡**——收起时是一颗半透明水珠，点击后流体展开成气泡面板，用来收纳常用应用、文件和文件夹的快捷方式。

不改任务栏、不动壁纸、无账号、无遥测、无后台服务。

![Bubble Dock 演示](assets/demo_expanded.png)

## 预览

| 收起态（水珠） | 展开态（面板） |
| :---: | :---: |
| ![收起态](assets/demo_collapsed.png) | ![展开态](assets/demo_expanded.png) |

## 主要功能

- **液态气泡外观**：收起为轻微呼吸的半透明水珠，点击后流体展开；支持 5 种形状（圆角矩形、长方形、正方形、圆形、椭圆形）、8 套配色、5 档透明度（25%–80%）。
- **多气泡与自定义**：右键可新建/删除气泡、重命名（最多 3 个汉字或 6 个英文字母）、切换颜色/透明度/形状。
- **收纳不丢原件**：
  - 拖入或右键「添加文件…」收纳快捷方式、`.exe`、文件夹和普通文件；
  - `.lnk` / `.url` 直接搬进气泡；`.exe`、文件夹和普通文件只在气泡里创建带正确工作目录的快捷方式，**原件留在原地不动**；
  - 拖出气泡、右键「移出气泡」、删除气泡或卸载程序时，快捷方式都会自动**放回桌面**。
- **拖拽整理**：支持「自动排列」（紧凑对齐）与「自由排列」（可留空位、交换位置），每个气泡最多收纳 12 个入口。
- **桌面集成**：
  - 窗口置顶（弹出菜单/对话框时自动让位，不会挡住弹窗）；
  - 全局开机自启开关（系统托盘与右键菜单同步）；
  - **更新检查与提醒**：支持右键/托盘手动「检查更新」，也可在启动 10 秒后后台静默查询 GitHub Releases 并在托盘弹窗提醒（托盘内可随时关闭「启动时检查更新」）；
  - 系统托盘：打开 / 隐藏 / 开机自启 / 启动时检查更新 / 检查更新 / 退出；
  - 多显示器支持，收起态自动降频到 10fps 以节省 CPU。
- **高清图标与容错**：调用 Windows Shell `SHIL_JUMBO` 提取 256px 大图标并缩至 96px，支持 Microsoft Store 应用包内 logo；失效快捷方式设有 10 分钟宽限期，防止软件更新时误删。

## 数据存储

纯本地保存，安装版数据位于 `%APPDATA%\BubbleDock\`：

- `config.json`：气泡外观、位置、收纳项与全局开机自启设置
- `items\`：收纳的快捷方式文件
- `bubble.log`：滚动运行日志

仅在开启「开机自启」时写入当前用户的 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`。仅在检查更新时只读访问 GitHub Releases API（不上传任何用户数据），可在系统托盘取消勾选「启动时检查更新」保持完全离线。

## 直接安装使用

前往本仓库的 **Releases** 页面下载 `BubbleDockSetup.exe`（Windows 10 / 11 64 位，免管理员权限）。

> **提示**：程序未做商业代码签名，首次运行时 Windows SmartScreen 可能提示「Windows 已保护你的电脑」，点击「更多信息 → 仍要运行」即可。

## 从源码运行

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

## 自行打包

```powershell
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller --noconfirm --clean BubbleDock.spec
```

安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php) 后编译 `BubbleDock.iss`，即可在 `dist\` 目录生成 `BubbleDockSetup.exe`。

## 已知限制

- 仅支持 Windows 10 / 11 64 位。
- 不同缩放比例（如 100% 与 125% 混用）的多显示器场景尚未深度测试。

## 许可证

[MIT License](LICENSE)
