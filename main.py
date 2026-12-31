# -*- coding: utf-8 -*-
"""Bubble Dock 桌面液态收纳气泡。
不碰任务栏、不碰桌面图标；仅在开启「开机自启」时写入当前用户的 HKCU Run 键。"""
import os
import re
import sys
import json
import math
import time
import shlex
import shutil
import winreg
import logging
import ctypes
import threading
import webbrowser
import urllib.request
import urllib.error
import urllib.parse
from ctypes import wintypes
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import (
    Qt, QRect, QRectF, QPointF, QPoint, QPropertyAnimation, Property,
    QEasingCurve, QTimer, QFileInfo, QStandardPaths, Signal, QObject,
)
from PySide6.QtGui import (
    QPainter, QPainterPath, QColor, QPen, QRadialGradient, QPolygonF,
    QIcon, QRegion, QFont, QFontMetrics, QCursor, QPixmap, QImage,
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QFileIconProvider, QMenu, QInputDialog, QLineEdit,
    QMessageBox, QFileDialog, QSystemTrayIcon,
)

if getattr(sys, "frozen", False):
    # 安装版：程序目录只读，配置和收纳的图标放用户数据目录
    BASE = os.path.dirname(os.path.abspath(sys.executable))
    DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "BubbleDock")
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
    DATA_DIR = BASE
os.makedirs(DATA_DIR, exist_ok=True)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
ITEMS_DIR = os.path.join(DATA_DIR, "items")
DESKTOP_DIR = (
    QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
    or os.path.join(os.path.expanduser("~"), "Desktop")
)


def resource_path(name):
    """程序自带资源（icon.ico 等）：打包后在 _MEIPASS，开发时在程序目录。"""
    if getattr(sys, "frozen", False):
        p = os.path.join(getattr(sys, "_MEIPASS", BASE), name)
        if os.path.exists(p):
            return p
    return os.path.join(BASE, name)

_POISON_VARS = ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "NODE_PATH")
# 清理会污染子进程的 Electron/Node 变量：若带着 ELECTRON_RUN_AS_NODE=1 启动，
# os.startfile 打开的 Electron 应用会以 Node 模式立即退出（表现为"点了没反应"）
for _k in _POISON_VARS:
    os.environ.pop(_k, None)


def _read_reg_env(root, subkey):
    """读取注册表环境变量键，返回 {小写键名: (原始键名, 值, 类型)}。"""
    out = {}
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as k:
            i = 0
            while True:
                try:
                    name, val, rtype = winreg.EnumValue(k, i)
                    i += 1
                except OSError:
                    break
                if isinstance(val, str) and rtype in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                    out[name.lower()] = (name, val, rtype)
    except OSError:
        pass
    return out


def _merge_path(sys_val, user_val):
    """按 Windows 规则合并系统与用户 PATH（去空项、保留顺序、不区分大小写去重）。"""
    seen = set()
    parts = []
    for raw in (sys_val, user_val):
        if not raw:
            continue
        for item in raw.split(";"):
            s = item.strip()
            if not s:
                continue
            key = os.path.normcase(os.path.normpath(s))
            if key not in seen:
                seen.add(key)
                parts.append(s)
    return ";".join(parts)


def refresh_process_env():
    """启动外部程序前从注册表同步最新环境变量，避免 Bubble Dock 长驻导致子进程继承旧环境。"""
    try:
        sys_env = _read_reg_env(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        )
        user_env = _read_reg_env(winreg.HKEY_CURRENT_USER, r"Environment")
        poison_low = {p.lower() for p in _POISON_VARS}
        set_env = ctypes.windll.kernel32.SetEnvironmentVariableW

        # 1) 先同步非 PATH 的系统变量，再同步用户变量（用户变量覆盖同名系统变量）
        merged = {}
        for source in (sys_env, user_env):
            for lk, (name, val, rtype) in source.items():
                if lk == "path" or lk in poison_low:
                    continue
                merged[lk] = (name, val, rtype)

        # 第一遍先写入，第二遍展开 REG_EXPAND_SZ，避免引用顺序问题
        for lk, (name, val, rtype) in merged.items():
            if rtype == winreg.REG_SZ:
                os.environ[name] = val
                set_env(name, val)
        for lk, (name, val, rtype) in merged.items():
            if rtype == winreg.REG_EXPAND_SZ:
                expanded = os.path.expandvars(val)
                os.environ[name] = expanded
                set_env(name, expanded)

        # 2) 合并 PATH（系统在前，用户在后）
        sp = sys_env.get("path")
        up = user_env.get("path")
        sp_val = os.path.expandvars(sp[1]) if sp else ""
        up_val = os.path.expandvars(up[1]) if up else ""
        merged_path = _merge_path(sp_val, up_val)
        if merged_path:
            os.environ["PATH"] = merged_path
            set_env("PATH", merged_path)

        # 3) 再次确保会污染 Electron 应用的变量保持清空
        for pk in _POISON_VARS:
            os.environ.pop(pk, None)
            set_env(pk, None)
    except Exception as e:
        LOG.warning("refresh env fail: %r", e)


FONT_FAMILY = "Microsoft YaHei UI"
APP_VERSION = "1.2.2"
GITHUB_REPO = "Tylan-0110/BubbleDock"
UPDATE_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
UPDATE_LATEST_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"

_WINDOWS = []
_MUTEX = None
_UPDATE_CHECKER = None

LOG = logging.getLogger("bubble")
LOG.setLevel(logging.INFO)

# 64 位下 SetWindowPos 的 HWND 必须按指针传，否则 -1/-2 会被截断成无效句柄
_USER32 = ctypes.windll.user32
_USER32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
_USER32.DestroyIcon.argtypes = [wintypes.HICON]

_SHELL32 = ctypes.windll.shell32
_SHELL32.SHGetFileInfoW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
]
_SHELL32.SHGetFileInfoW.restype = ctypes.c_void_p
_SHELL32.SHGetImageList.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_SHELL32.SHGetImageList.restype = ctypes.c_long

_AUMID_RE = re.compile(r"([A-Za-z0-9._-]+_[a-z0-9]{13}![A-Za-z0-9._-]+)")
_EXE_RE = re.compile(r'([A-Za-z]:\\[^\x00-\x1f"<>|?*:]{1,260}?\.exe)', re.IGNORECASE)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8),
    ]


class _SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", wintypes.HICON),
        ("iIcon", ctypes.c_int),
        ("dwAttributes", wintypes.DWORD),
        ("szDisplayName", wintypes.WCHAR * 260),
        ("szTypeName", wintypes.WCHAR * 80),
    ]


def _hex_guid(s):
    g = _GUID()
    p = s.split("-")
    g.Data1 = int(p[0], 16)
    g.Data2 = int(p[1], 16)
    g.Data3 = int(p[2], 16)
    raw = bytes.fromhex(p[3] + p[4])
    for i in range(8):
        g.Data4[i] = raw[i]
    return g


def _com_call(obj, idx, restype, argtypes, *args):
    vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vt[idx])
    return fn(obj, *args)


def shell_large_icon(path):
    """用系统图像列表（SHIL_JUMBO）取快捷方式的大图标（256px），缩到不超过 96px；
    取不到返回 None。不放大：拿到的源图小于 96 就原样返回。"""
    try:
        shfi = _SHFILEINFOW()
        if not _SHELL32.SHGetFileInfoW(path, 0, ctypes.byref(shfi), ctypes.sizeof(shfi), 0x4000):
            return None
        iid = _hex_guid("46EB5926-582E-4017-9FDF-E8998DAA0950")  # IID_IImageList
        piml = ctypes.c_void_p()
        hr = _SHELL32.SHGetImageList(4, ctypes.byref(iid), ctypes.byref(piml))  # SHIL_JUMBO = 4
        if hr != 0 or not piml:
            return None
        hicon = ctypes.c_void_p()
        try:
            hr = _com_call(
                piml, 10, ctypes.c_long,  # IImageList::GetIcon
                [ctypes.c_int, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)],
                shfi.iIcon, 0x1, ctypes.byref(hicon),  # ILD_TRANSPARENT
            )
            if hr != 0 or not hicon.value:
                return None
            img = QImage.fromHICON(int(hicon.value))
            if img.isNull():
                return None
            if img.width() > 96 or img.height() > 96:
                img = img.scaled(96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            return QPixmap.fromImage(img)
        finally:
            if hicon.value:
                _USER32.DestroyIcon(wintypes.HICON(hicon.value))
            _com_call(piml, 2, ctypes.c_ulong, [])  # Release
    except Exception as e:
        LOG.warning("shell icon fail %s: %r", path, e)
        return None


def is_item_dead(lnk_path, package_root):
    """判断收纳项是否已失效：商店快捷方式看包目录，普通 .lnk 走 COM 解析目标，
    普通文件看文件本身。解析不出目标时返回 False（不动它，宁可保留）。"""
    if not lnk_path or not os.path.exists(lnk_path):
        return True
    ext = os.path.splitext(lnk_path)[1].lower()
    if ext != ".lnk":
        return False
    try:
        raw = open(lnk_path, "rb").read()
    except Exception:
        return False
    s = raw.decode("utf-16-le", errors="ignore")
    m = _AUMID_RE.search(s)
    if m:
        pfn = m.group(1).split("!")[0]
        return package_root(pfn) is None
    tgt = resolve_shortcut_target(lnk_path)
    if tgt and re.match(r"^[A-Za-z]:\\", tgt):
        try:
            return not os.path.exists(tgt)
        except Exception:
            return False
    return False


def resolve_shortcut_target(path):
    """解析 .lnk 指向的目标 exe 路径；失败返回空字符串。"""
    try:
        ole32 = ctypes.windll.ole32
        clsid = _hex_guid("00021401-0000-0000-C000-000000000046")
        iid_sl = _hex_guid("000214F9-0000-0000-C000-000000000046")
        iid_pf = _hex_guid("0000010b-0000-0000-C000-000000000046")
        ole32.CoInitializeEx(None, 2)  # 已初始化会返回 S_FALSE，忽略
        psl = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, 0x1, ctypes.byref(iid_sl), ctypes.byref(psl)
        )
        if hr != 0 or not psl.value:
            return ""
        ppf = ctypes.c_void_p()
        hr = _com_call(
            psl, 0, ctypes.c_long,
            [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.addressof(iid_pf), ctypes.byref(ppf),
        )
        if hr != 0 or not ppf.value:
            _com_call(psl, 2, ctypes.c_ulong, [])
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        try:
            _com_call(ppf, 5, ctypes.c_long, [ctypes.c_wchar_p, ctypes.c_uint32], path, 0)
            _com_call(
                psl, 3, ctypes.c_long,
                [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint],
                buf, 1024, None, 0,
            )
        finally:
            _com_call(ppf, 2, ctypes.c_ulong, [])
            _com_call(psl, 2, ctypes.c_ulong, [])
        return buf.value
    except Exception:
        return ""


def make_shortcut(target, lnk_path):
    """用 IShellLinkW 创建快捷方式（纯 ctypes，不依赖 pywin32）。"""
    try:
        ole32 = ctypes.windll.ole32
        clsid = _hex_guid("00021401-0000-0000-C000-000000000046")
        iid_sl = _hex_guid("000214F9-0000-0000-C000-000000000046")
        iid_pf = _hex_guid("0000010b-0000-0000-C000-000000000046")

        ole32.CoInitialize(None)
        psl = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, 0x1, ctypes.byref(iid_sl), ctypes.byref(psl)
        )
        if hr != 0 or not psl:
            LOG.error("make_shortcut CoCreateInstance hr=%s", hr)
            return False
        try:
            _com_call(psl, 20, ctypes.c_long, [ctypes.c_wchar_p, ctypes.c_uint32], target, 0)
            work_dir = target if os.path.isdir(target) else os.path.dirname(target)
            if work_dir:
                # IShellLinkW::SetWorkingDirectory (vtable index 9)，避免便携软件/游戏找不到相对路径配置
                _com_call(psl, 9, ctypes.c_long, [ctypes.c_wchar_p], work_dir)
            ppf = ctypes.c_void_p()
            hr = _com_call(
                psl, 0, ctypes.c_long,
                [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.addressof(iid_pf), ctypes.byref(ppf),
            )
            if hr != 0 or not ppf:
                LOG.error("make_shortcut QI IPersistFile hr=%s", hr)
                return False
            try:
                hr = _com_call(ppf, 6, ctypes.c_long, [ctypes.c_wchar_p, wintypes.BOOL], lnk_path, 1)
                if hr != 0:
                    LOG.error("make_shortcut Save hr=%s", hr)
                return hr == 0
            finally:
                _com_call(ppf, 2, ctypes.c_ulong, [])
        finally:
            _com_call(psl, 2, ctypes.c_ulong, [])
    except Exception as e:
        LOG.error("make_shortcut fail: %r", e)
        return False


def setup_logging():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        h = RotatingFileHandler(
            os.path.join(DATA_DIR, "bubble.log"),
            maxBytes=512 * 1024, backupCount=1, encoding="utf-8",
        )
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        LOG.addHandler(h)
    except Exception:
        pass
    return LOG

# 液态气泡配色：bright(内芯亮部) / mid(主体) / edge(边缘暗部) / rim(轮廓光)
COLOR_PALETTES = {
    "blue": {"bright": (96, 150, 255), "mid": (50, 98, 240), "edge": (16, 30, 96), "rim": (150, 190, 255)},
    "teal": {"bright": (74, 236, 222), "mid": (26, 160, 166), "edge": (8, 60, 72), "rim": (156, 246, 238)},
    "purple": {"bright": (178, 132, 255), "mid": (108, 68, 230), "edge": (38, 20, 104), "rim": (212, 184, 255)},
    "pink": {"bright": (255, 138, 210), "mid": (210, 58, 154), "edge": (88, 16, 68), "rim": (255, 196, 234)},
    "amber": {"bright": (255, 208, 108), "mid": (220, 146, 30), "edge": (92, 50, 8), "rim": (255, 228, 176)},
    "green": {"bright": (112, 240, 144), "mid": (40, 166, 90), "edge": (10, 62, 34), "rim": (174, 255, 198)},
    "red": {"bright": (255, 126, 122), "mid": (210, 56, 62), "edge": (86, 18, 24), "rim": (255, 176, 172)},
    "gray": {"bright": (186, 200, 222), "mid": (112, 124, 146), "edge": (36, 42, 56), "rim": (218, 228, 242)},
}
COLOR_LABELS = {
    "blue": "蓝", "teal": "青", "purple": "紫", "pink": "粉",
    "amber": "琥珀", "green": "绿", "red": "红", "gray": "灰",
}
OPACITY_STEPS = (25, 35, 50, 65, 80)

# 形状: (显示名, 窗口宽, 窗口高, 面板宽, 面板高, 超椭圆指数 n, (网格列, 行))
# n=2 正圆/椭圆，越大越方
SHAPES = {
    "rounded": ("圆角矩形", 380, 320, 360, 300, 3.6, (4, 3)),
    "rect": ("长方形", 540, 240, 520, 220, 9.0, (6, 2)),
    "square": ("正方形", 380, 380, 360, 360, 3.6, (4, 3)),
    "circle": ("圆形", 440, 440, 420, 420, 2.0, (4, 3)),
    "ellipse": ("椭圆形", 480, 360, 460, 340, 2.0, (4, 3)),
}
# 轮廓光振荡帧间隔（毫秒）：展开态 25fps，收起态降频到 10fps 省 CPU
WOBBLE_MS = 40
WOBBLE_IDLE_MS = 100
# 快捷方式目标连续失联这么久才自动移除：应用更新/重装时 exe 会短暂消失，不能一发现就删图标
PRUNE_GRACE_S = 600


def _display_units(text):
    """估算显示宽度：非 ASCII（中文等）计 2，ASCII 计 1。"""
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _clamp_title(text):
    """最多 3 个汉字（6 个显示单位），兼容 Game / Work 等短英文名。"""
    s = (text or "").strip()
    out = []
    units = 0
    for ch in s:
        w = 2 if ord(ch) > 127 else 1
        if units + w > 6:
            break
        out.append(ch)
        units += w
    return "".join(out)


def default_autostart():
    return bool(getattr(sys, "frozen", False))


def get_autostart(cfg):
    """全局开机自启状态；兼容旧版写在每个气泡里的字段。"""
    if "autostart" in cfg:
        return bool(cfg["autostart"])
    legacy = [bool(b["autostart"]) for b in cfg.get("bubbles", []) if "autostart" in b]
    if legacy:
        return any(legacy)
    return default_autostart()


def get_auto_update(cfg):
    """是否允许启动时静默检查更新（默认开启，可在托盘菜单关闭）。"""
    return bool(cfg.get("auto_update", True))


def parse_version(tag):
    """把 'v1.2.0' / '1.2.1' 解析成整数元组用于比较；非法返回 None。"""
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", str(tag or ""))
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer_version(remote_tag, local_ver=APP_VERSION):
    rv = parse_version(remote_tag)
    lv = parse_version(local_ver)
    if rv is None or lv is None:
        return False
    return rv > lv


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_latest_release(timeout=15.0):
    """查询 GitHub Releases 最新版本（只读，不上传任何用户数据）。

    优先用网页 302 跳转（releases/latest -> releases/tag/vX.Y.Z）：
    不走 api.github.com，不会因为共享代理 IP 触发每小时 60 次的 403 限流。
    """
    req = urllib.request.Request(
        UPDATE_LATEST_URL,
        headers={"User-Agent": f"BubbleDock/{APP_VERSION}"},
        method="HEAD",
    )
    opener = urllib.request.build_opener(_NoRedirect)
    location = ""
    try:
        with opener.open(req, timeout=timeout) as resp:
            location = resp.geturl() or ""
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            location = e.headers.get("Location") or ""
        elif e.code == 404:
            return None
        else:
            raise

    m = re.search(r"/releases/tag/([^/?#]+)", location)
    if not m:
        return None
    tag = urllib.parse.unquote(m.group(1)).strip()
    release_url = f"https://github.com/{GITHUB_REPO}/releases/tag/{m.group(1)}"
    notes = ""
    # 若确实有更新，再尝试顺手拉取更新说明；即使 403/失败也不影响提示更新
    if is_newer_version(tag):
        try:
            api_req = urllib.request.Request(
                UPDATE_API_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": f"BubbleDock/{APP_VERSION}",
                },
            )
            with urllib.request.urlopen(api_req, timeout=6.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            notes = str(data.get("body") or "").strip()
        except Exception:
            pass
    return {
        "tag": tag,
        "url": release_url,
        "download_url": release_url,
        "notes": notes,
    }


def save_cfg_dict(cfg):
    try:
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except Exception as e:
        LOG.error("save cfg fail: %r", e)


class UpdateChecker(QObject):
    """后台线程检查 GitHub Releases；结果通过 Qt 信号回到主线程弹窗或托盘提醒。"""
    finished = Signal(bool, object, str)  # manual, release_dict_or_None, error_str

    def __init__(self, app, cfg):
        super().__init__(app)
        self.app = app
        self.cfg = cfg
        self._busy = False
        self._latest_url = RELEASES_PAGE_URL
        self.finished.connect(self._on_result)

    def check(self, manual=False):
        if self._busy:
            return
        self._busy = True

        def worker():
            try:
                info = fetch_latest_release()
                self.finished.emit(manual, info, "")
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    # 仓库尚无 Release，视为无更新
                    self.finished.emit(manual, None, "")
                else:
                    self.finished.emit(manual, None, f"HTTP {e.code}")
            except Exception as e:
                self.finished.emit(manual, None, str(e))

        threading.Thread(target=worker, daemon=True).start()

    def open_latest(self):
        try:
            webbrowser.open(self._latest_url or RELEASES_PAGE_URL)
        except Exception as e:
            LOG.error("open update url fail: %r", e)

    def _on_result(self, manual, info, err):
        self._busy = False
        if err:
            LOG.info("update check failed (manual=%s): %s", manual, err)
            if manual:
                self._show_info(
                    "检查更新",
                    "暂时无法连接到更新服务器（网络受限或超时）。",
                    "你可以稍后再试，或直接打开 GitHub Releases 页面查看。",
                    open_url=RELEASES_PAGE_URL,
                    open_label="打开下载页",
                )
            return
        if not info or not info.get("tag"):
            if manual:
                self._show_info("检查更新", f"当前已是最新版本（v{APP_VERSION}）。")
            return
        tag = info["tag"]
        if not is_newer_version(tag):
            LOG.info("update check: up to date (%s vs v%s)", tag, APP_VERSION)
            if manual:
                self._show_info("检查更新", f"当前已是最新版本（v{APP_VERSION}）。")
            return

        LOG.info("update available: %s (current v%s)", tag, APP_VERSION)
        self._latest_url = info.get("url") or RELEASES_PAGE_URL
        if manual:
            notes = (info.get("notes") or "").strip()
            if len(notes) > 400:
                notes = notes[:400].rstrip() + "…"
            detail = f"最新版本：{tag}（当前：v{APP_VERSION}）"
            if notes:
                detail += f"\n\n更新内容：\n{notes}"
            detail += "\n\n覆盖安装即可，气泡位置与收纳图标会自动保留。"
            self._show_info(
                "发现新版本",
                f"Bubble Dock 有新版本 {tag}！",
                detail,
                open_url=self._latest_url,
                open_label="前往下载",
            )
        else:
            tray_obj = getattr(self.app, "_tray", None)
            if tray_obj is not None:
                try:
                    tray_obj.tray.showMessage(
                        f"Bubble Dock 发现新版本 {tag}",
                        f"当前版本 v{APP_VERSION}，点击此通知或右键托盘「检查更新」即可下载。",
                        QSystemTrayIcon.Information,
                        8000,
                    )
                except Exception as e:
                    LOG.warning("tray notify fail: %r", e)

    def _show_info(self, title, text, detail="", open_url="", open_label="前往下载"):
        parent = _WINDOWS[0] if _WINDOWS else None
        box = QMessageBox(parent)
        box.setWindowTitle(title)
        box.setText(text)
        if detail:
            box.setInformativeText(detail)
        box.setWindowFlags(box.windowFlags() | Qt.WindowStaysOnTopHint)
        btn_open = box.addButton(open_label, QMessageBox.AcceptRole) if open_url else None
        btn_close = box.addButton("关闭", QMessageBox.RejectRole)
        box.setDefaultButton(btn_open or btn_close)
        if parent is not None:
            with parent._popup():
                box.exec()
        else:
            box.exec()
        if btn_open is not None and box.clickedButton() is btn_open:
            try:
                webbrowser.open(open_url)
            except Exception as e:
                LOG.error("open update url fail: %r", e)


def apply_autostart(on):
    """全局写入/删除 HKCU Run 开机自启键。"""
    try:
        if getattr(sys, "frozen", False):
            cmd = '"%s"' % sys.executable
        else:
            pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            cmd = '"%s" "%s"' % (pyw, os.path.abspath(__file__))
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE,
        ) as k:
            if on:
                winreg.SetValueEx(k, "BubbleDock", 0, winreg.REG_SZ, cmd)
                LOG.info("autostart on: %s", cmd)
            else:
                try:
                    winreg.DeleteValue(k, "BubbleDock")
                    LOG.info("autostart off")
                except OSError:
                    LOG.info("autostart off (no key)")
    except Exception as e:
        LOG.error("autostart fail: %r", e)


def _mix_colors(c1, c2, k):
    return (
        int(c1[0] + (c2[0] - c1[0]) * k),
        int(c1[1] + (c2[1] - c1[1]) * k),
        int(c1[2] + (c2[2] - c1[2]) * k),
    )


def _menu_action(menu_or_sub, label, data=None, checked=None):
    act = menu_or_sub.addAction(label)
    if data is not None:
        act.setData(data)
    if checked is not None:
        act.setCheckable(True)
        act.setChecked(checked)
    return act


def unique_path(d, name):
    base, ext = os.path.splitext(name)
    dst = os.path.join(d, name)
    i = 1
    while os.path.exists(dst):
        dst = os.path.join(d, "%s (%d)%s" % (base, i, ext))
        i += 1
    return dst


def move_to_desktop(path):
    # 把 items 里的 .lnk 放回桌面（原文件夹/原文件/原 exe 都不动）
    try:
        if path and os.path.exists(path):
            os.makedirs(DESKTOP_DIR, exist_ok=True)
            dst = unique_path(DESKTOP_DIR, os.path.basename(path))
            shutil.move(path, dst)
            LOG.info("move to desktop: %s -> %s", os.path.basename(path), dst)
    except Exception as e:
        LOG.error("move to desktop fail: %r", e)


class Ghost(QWidget):
    """拖动图标时跟随鼠标的独立小窗，能飘到气泡外面。"""
    SIZE = 56

    def __init__(self):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.resize(self.SIZE, self.SIZE)
        self._pix = None

    def set_pix(self, pix):
        self._pix = pix
        self.update()

    def paintEvent(self, event):
        if self._pix is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setOpacity(0.94)
        p.drawPixmap(QRectF(0, 0, self.SIZE, self.SIZE), self._pix, QRectF(self._pix.rect()))
        p.end()


def screen_geom_for(cx, cy):
    # 多屏：返回包含 (cx, cy) 的屏幕可用区域；不在任何屏幕内时取最近的屏幕
    scr = QApplication.screenAt(QPoint(int(cx), int(cy)))
    if scr is None:
        best, bestd = None, None
        for s in QApplication.screens():
            g = s.availableGeometry()
            dx = max(g.left() - cx, 0, cx - g.right())
            dy = max(g.top() - cy, 0, cy - g.bottom())
            d = dx * dx + dy * dy
            if bestd is None or d < bestd:
                bestd, best = d, s
        scr = best or QApplication.primaryScreen()
    return scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)


class Toast(QWidget):
    """小提示气泡：短文字，1.5 秒后自动消失，不抢焦点、不挡鼠标。"""
    H = 46

    def __init__(self):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.text = ""
        self.color = "blue"
        self._font = QFont(FONT_FAMILY, 10)
        self._font.setBold(True)
        self._fm = QFontMetrics(self._font)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def flash(self, text, gpos, color="blue"):
        self.text = text
        self.color = color if color in COLOR_PALETTES else "blue"
        w = max(92, self._fm.horizontalAdvance(text) + 40)
        self.resize(w, self.H)
        scr = screen_geom_for(gpos.x(), gpos.y())
        x = gpos.x() + 16
        y = gpos.y() + 18
        if x + w > scr.right() - 4:
            x = gpos.x() - w - 16
        if y + self.H > scr.bottom() - 4:
            y = gpos.y() - self.H - 18
        x = max(scr.left() + 4, min(x, scr.right() - w - 3))
        y = max(scr.top() + 4, min(y, scr.bottom() - self.H - 3))
        self.move(x, y)
        self.show()
        self.raise_()
        self.update()
        self._timer.start(1500)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)
        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        pal = COLOR_PALETTES.get(self.color, COLOR_PALETTES["blue"])
        edge, mid, rim = pal["edge"], pal["mid"], pal["rim"]
        rg = QRadialGradient(QPointF(self.width() * 0.34, self.height() * 0.30), max(self.width(), self.height()) * 0.85)
        rg.setColorAt(0.0, QColor(mid[0], mid[1], mid[2], 236))
        rg.setColorAt(0.6, QColor(edge[0], edge[1], edge[2], 240))
        rg.setColorAt(1.0, QColor(edge[0], edge[1], edge[2], 242))
        p.fillPath(path, rg)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(rim[0], rim[1], rim[2], 180), 1.4))
        p.drawPath(path)
        p.setFont(self._font)
        p.setPen(QColor(0, 0, 0, 110))
        p.drawText(rect.translated(0, 1.2), Qt.AlignCenter, self.text)
        p.setPen(QColor(242, 247, 255, 245))
        p.drawText(rect, Qt.AlignCenter, self.text)
        p.end()


_TOAST = None


def flash_toast(text, gpos, color="blue"):
    global _TOAST
    try:
        if _TOAST is None:
            _TOAST = Toast()
        _TOAST.flash(text, gpos, color)
    except Exception as e:
        LOG.error("toast fail: %r", e)


class Bubble(QWidget):
    PAD = 10
    CELL_W, CELL_H = 80, 78
    PEARL_R = 33

    def __init__(self, cfg, bubble):
        super().__init__()
        self.cfg = cfg
        self.bubble = bubble
        self.title = self.bubble.get("title", "AI")
        self.items = self.bubble.get("items", [])
        self._progress = 0.0
        self.expanded = False
        # 展开方向：第 1 位 l/r = 面板在气泡左/右，第 2 位 u/d = 面板在气泡上/下。
        # 收起态固定 "lu"（面板向左上、水珠在窗口右下），展开时按屏幕空间临时切换。
        self._dir = "lu"
        self._load_shape()
        self._dragging = False
        self._masked = False
        self._drag_item = -1
        self._item_dragging = False
        self._drop_slot = -1
        self._hover_idx = -1
        self._pressed_idx = -1
        self._popup_open = False
        self._last_launch_idx = -1
        self._last_launch_time = 0.0
        self.topmost = bool(self.bubble.get("topmost", True))
        self.autostart = get_autostart(self.cfg)

        self.setWindowTitle("Bubble Dock")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.W, self.H)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        self._icon_cache = {}
        self._rebuild_icons()
        self.name_font = QFont(FONT_FAMILY, 8)
        self.title_font = QFont(FONT_FAMILY, 11)
        self.title_font.setWeight(QFont.DemiBold)
        self.small_font = QFont(FONT_FAMILY, 8)
        self._fm = QFontMetrics(self.name_font)

        self._anim = QPropertyAnimation(self, b"progress", self)
        self._anim.finished.connect(self._on_anim_finished)
        self._pos_anim = QPropertyAnimation(self, b"pos", self)
        self._pos_anim.setDuration(200)
        self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._ghost = Ghost()

        # 液态轮廓：持续缓慢形变（收起态 10fps 省 CPU，展开态 25fps 丝滑）
        self._phase0 = (time.monotonic() * 0.9 + (id(self) % 7)) % 6.283
        self._wob_timer = QTimer(self)
        self._wob_timer.timeout.connect(self._on_wobble)
        self._wob_timer.start(WOBBLE_IDLE_MS)

        self._was_down = False
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._poll_click)
        self._poll.start(60)

        self._bottom_timer = QTimer(self)
        self._bottom_timer.timeout.connect(self._apply_zorder)
        self._bottom_timer.start(2500)
        QTimer.singleShot(300, self._apply_zorder)

        self._prune_timer = QTimer(self)
        self._prune_timer.timeout.connect(self._prune_dead_items)
        self._prune_timer.timeout.connect(self._upgrade_lowres_icons)
        self._prune_timer.start(30000)
        self._dead_since = {}

        self._restore_pos()
        self._ensure_items_home()
        self._prune_dead_items()
        self._apply_mask()

    # ---------- 图标 ----------
    def _load_icon(self, path):
        # 按路径缓存，避免同一图标反复走 Shell 大图标/商店读包。
        # 低清兜底图标（32px）不缓存：应用更新期间系统取不到大图，过一会儿要能自动换成高清。
        key = os.path.normcase(os.path.abspath(path)) if path else ""
        if key:
            cached = self._icon_cache.get(key)
            if cached is not None:
                return cached
        pix, hi = self._load_icon_raw(path)
        if key and hi:
            self._icon_cache[key] = pix
        return pix

    def _load_icon_raw(self, path):
        # 返回 (QPixmap, 是否高清>=64px)。商店应用（MSIX）快捷方式要从包目录拿 logo；
        # 普通 .lnk/.url 用系统 SHIL_JUMBO 图像列表拿 256px 大图缩到 96；
        # 都取不到才退回系统 32×32，由定时器在应用更新完后自动替换成高清。
        name = os.path.basename(path) if path else ""
        try:
            if path and os.path.exists(path):
                if path.lower().endswith(".lnk"):
                    pix = self._store_app_icon(path)
                    if pix is not None and not pix.isNull():
                        LOG.info("icon store %s %dx%d", name, pix.width(), pix.height())
                        return pix, max(pix.width(), pix.height()) >= 64
                if path.lower().endswith((".lnk", ".url")):
                    pix = shell_large_icon(path)
                    if (pix is None or pix.isNull()) and path.lower().endswith(".lnk"):
                        # 某些系统状态下对 .lnk 本身取不到大图，解析出目标 exe 再取一次
                        tgt = resolve_shortcut_target(path)
                        if tgt and os.path.exists(tgt) and os.path.normcase(tgt) != os.path.normcase(path):
                            pix = shell_large_icon(tgt)
                    if pix is not None and not pix.isNull():
                        LOG.info("icon shell %s %dx%d", name, pix.width(), pix.height())
                        return pix, max(pix.width(), pix.height()) >= 64
                ic = QFileIconProvider().icon(QFileInfo(path))
                if not ic.isNull():
                    pix = ic.pixmap(96, 96)
                    LOG.info("icon file %s %dx%d", name, pix.width(), pix.height())
                    return pix, max(pix.width(), pix.height()) >= 64
                LOG.warning("icon empty %s", name)
        except Exception as e:
            LOG.error("icon error %s: %r", name, e)
        ic0 = QFileIconProvider().icon(QFileInfo("C:/Windows/System32/shell32.dll"))
        if not ic0.isNull():
            # 系统兜底图标不算高清，不写缓存，等下次复查重试真实图标
            return ic0.pixmap(96, 96), False
        return QPixmap(96, 96), False

    def _upgrade_lowres_icons(self):
        # 更新期间取图标失败会拿到 32px 兜底图；每 30 秒复查一次，目标恢复后自动换回高清
        changed = False
        for i, it in enumerate(self.items):
            if i >= len(self._pix):
                break
            cur = self._pix[i]
            if cur.isNull() or max(cur.width(), cur.height()) < 64:
                new = self._load_icon(it.get("path", ""))
                if not new.isNull() and (cur.isNull() or max(new.width(), new.height()) >= 64):
                    if cur.isNull() or new.cacheKey() != cur.cacheKey():
                        self._pix[i] = new
                        changed = True
                        LOG.info("icon upgraded %s %dx%d", it.get("name"), new.width(), new.height())
        if changed:
            self.update()

    def _store_app_icon(self, lnk_path):
        try:
            raw = open(lnk_path, "rb").read()
        except Exception as e:
            LOG.warning("store app read lnk fail: %r", e)
            return None
        s = raw.decode("utf-16-le", errors="ignore")
        # AUMID 形如 OpenAI.Codex_2p2nqsd0c76g0!App
        m = _AUMID_RE.search(s)
        if not m:
            return None
        pfn = m.group(1).split("!")[0]
        root = self._package_root(pfn)
        if not root:
            LOG.warning("store app package root not found: %s", pfn)
            return None
        for rel in (
            r"assets\Square44x44Logo.png",
            r"assets\Square150x150Logo.png",
            r"assets\Square44x44Logo.scale-200.png",
            r"assets\Square150x150Logo.scale-200.png",
        ):
            p = os.path.join(root, rel)
            if os.path.exists(p):
                pix = QPixmap(p)
                if not pix.isNull():
                    return pix.scaled(96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                LOG.warning("store app png load fail: %s", p)
        LOG.warning("store app logo not found: %s", pfn)
        return None

    def _package_root(self, pfn):
        # pfn 形如 OpenAI.Codex_2p2nqsd0c76g0；注册表键名是 名称_版本_架构__发布者ID
        name, _, pub = pfn.rpartition("_")
        if not name or not pub:
            return None
        repo = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, repo) as k:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                        i += 1
                    except OSError:
                        break
                    if not (sub.startswith(name + "_") and sub.endswith("_" + pub)):
                        continue
                    try:
                        with winreg.OpenKey(k, sub) as sk:
                            val, _ = winreg.QueryValueEx(sk, "PackageRootFolder")
                            if val and os.path.isdir(val):
                                return val
                    except OSError:
                        pass
        except OSError:
            pass
        return None

    def _item_dead_now(self, it):
        src = it.get("src")
        if src:
            # 气泡里自建的快捷方式（exe/文件夹/普通文件）：直接看原件和快捷方式是否还在
            return not os.path.exists(src) or not os.path.exists(it.get("path", ""))
        return is_item_dead(it.get("path", ""), self._package_root)

    def _prune_dead_items(self):
        # 应用卸载后快捷方式会失效，自动从气泡移除。
        # 但更新/重装期间 exe 或商店包会短暂消失，必须连续失联 PRUNE_GRACE_S 才移除，否则更新一次就丢图标。
        if self._item_dragging or self._dragging:
            return
        now = time.monotonic()
        dead = []
        for it in self.items:
            ikey = os.path.normcase(os.path.abspath(it.get("path", ""))) if it.get("path") else str(id(it))
            if self._item_dead_now(it):
                if ikey not in self._dead_since:
                    self._dead_since[ikey] = now
                    LOG.info("item missing, wait %ds before prune: %s", PRUNE_GRACE_S, it.get("name"))
                elif now - self._dead_since[ikey] >= PRUNE_GRACE_S:
                    dead.append((ikey, it))
            else:
                if ikey in self._dead_since:
                    LOG.info("item back: %s", it.get("name"))
                    self._dead_since.pop(ikey, None)
        if not dead:
            return
        for ikey, it in dead:
            LOG.info("prune dead item: %s", it.get("name"))
            self._dead_since.pop(ikey, None)
        dead_ids = {id(it) for _, it in dead}
        if len(self._pix) == len(self.items):
            keep = [i for i, it in enumerate(self.items) if id(it) not in dead_ids]
            self.items[:] = [self.items[i] for i in keep]
            self._pix[:] = [self._pix[i] for i in keep]
        else:
            self.items[:] = [it for it in self.items if id(it) not in dead_ids]
            self._rebuild_icons()
        self._hover_idx = -1
        self._pressed_idx = -1
        self._save_cfg()
        self.update()

    # ---------- 位置 ----------
    def _load_shape(self):
        key = self.bubble.get("shape", "rounded")
        if key not in SHAPES:
            key = "rounded"
        self.shape_key = key
        _, W, H, pw, ph, n, grid = SHAPES[key]
        self.W, self.H = W, H
        self.panel_w, self.panel_h = pw, ph
        self.panel_n = n
        self.cols, self.rows = grid
        self._update_grid()

    def _update_grid(self):
        self.grid_x = (self.panel_w - self.cols * self.CELL_W) // 2
        self.grid_y = (self.panel_h - self.rows * self.CELL_H) // 2 + 18

    def _apply_shape(self, key):
        if key not in SHAPES or key == self.shape_key:
            return
        LOG.info("shape -> %s", key)
        ax, ay = self._anchor()
        self.bubble["shape"] = key
        self._load_shape()
        self.setFixedSize(self.W, self.H)
        if not self.expanded:
            self._dir = "lu"
        else:
            self._dir = self._choose_dir(ax, ay)
        lx, ly = self._pearl_local()
        nx, ny = ax - lx, ay - ly
        if not self.expanded:
            nx, ny = self._clamp_pearl(nx, ny)
        self.move(int(round(nx)), int(round(ny)))
        self._masked = False
        self._apply_mask()
        self._save_cfg()
        self.update()

    def _restore_pos(self):
        if "x" in self.bubble and "y" in self.bubble:
            x = int(self.bubble["x"])
            y = int(self.bubble["y"])
        else:
            scr = QApplication.primaryScreen()
            g = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
            x = g.right() - self.W - 24
            y = g.bottom() - self.H - 40
        x, y = self._clamp_pearl(x, y)
        self.move(x, y)

    # ---------- 锚点 / 展开方向 ----------
    def _pearl_local(self, d=None):
        """水珠中心在当前窗口内的坐标。面板在左 → 水珠偏右，面板在上 → 水珠偏下。"""
        d = d or self._dir
        lx = 48 if d[0] == "r" else self.W - 48
        ly = 48 if d[1] == "d" else self.H - 48
        return lx, ly

    def _anchor(self):
        """水珠中心的屏幕坐标 —— 气泡的锚点，展开/收起都必须保持它不动。"""
        lx, ly = self._pearl_local()
        return self.x() + lx, self.y() + ly

    def _choose_dir(self, ax, ay):
        """按锚点在屏幕当前位置挑展开方向：往空间大的一侧展开，面板不出屏、锚点不动。"""
        scr = screen_geom_for(ax, ay)
        need_x = self.W - 48 - self.PAD
        need_y = self.H - 48 - self.PAD
        lroom = ax - scr.left()
        rroom = scr.right() - ax
        uroom = ay - scr.top()
        droom = scr.bottom() - ay

        def pick(a, b, need, ka, kb):
            # a: 打开到 ka 方向需要的空间，b: 打开到 kb 方向需要的空间
            if a >= need and b >= need:
                return ka if a >= b else kb
            if a >= need:
                return ka
            if b >= need:
                return kb
            return ka if a >= b else kb

        h = pick(lroom, rroom, need_x, "l", "r")
        v = pick(uroom, droom, need_y, "u", "d")
        return h + v

    def _clamp(self, x, y):
        # 整个窗口（面板）完整留在它当前所在/重叠最多的那块屏幕内，不跨屏乱跳
        best, besta = None, -1
        for s in QApplication.screens():
            g = s.availableGeometry()
            ix = max(0, min(x + self.W, g.right() + 1) - max(x, g.left()))
            iy = max(0, min(y + self.H, g.bottom() + 1) - max(y, g.top()))
            area = ix * iy
            if area > besta:
                besta, best = area, g
        if best is None:
            best = screen_geom_for(x + self.W // 2, y + self.H // 2)
        x = max(best.left(), min(x, best.right() - self.W + 1))
        y = max(best.top(), min(y, best.bottom() - self.H + 1))
        return x, y

    def _clamp_pearl(self, x, y):
        # 收起态只保证水珠留在它所在的屏幕内，窗口可以部分出屏——水珠能拖到任意一块屏幕的任意位置
        lx, ly = self._pearl_local()
        cx = x + lx
        cy = y + ly
        # 多留 6px 边距：展开成面板时，面板的透明边光晕不会被屏幕边缘切掉
        r = self.PEARL_R + 6
        scr = screen_geom_for(cx, cy)
        cx = max(scr.left() + r, min(cx, scr.right() - r))
        cy = max(scr.top() + r, min(cy, scr.bottom() - r))
        return cx - lx, cy - ly

    def _save_cfg(self):
        # 配置里的 x/y 永远按收起态 "lu"（水珠在窗口右下）存，展开时临时换的窗口位置不落盘
        ax, ay = self._anchor()
        self.bubble["x"] = int(round(ax - (self.W - 48)))
        self.bubble["y"] = int(round(ay - (self.H - 48)))
        save_cfg_dict(self.cfg)

    def _rebuild_icons(self):
        self._pix = [self._load_icon(it["path"]) for it in self.items]

    def _ensure_items_home(self):
        # 把 config 里还指向桌面（或别处）的 .lnk 搬进气泡自己的 items 目录
        os.makedirs(ITEMS_DIR, exist_ok=True)
        changed = False
        items_root = os.path.abspath(ITEMS_DIR).lower()
        for it in self.items:
            p = it.get("path", "")
            if not p or not os.path.exists(p):
                continue
            try:
                if os.path.dirname(os.path.abspath(p)).lower() == items_root:
                    continue
            except Exception:
                pass
            try:
                dst = unique_path(ITEMS_DIR, os.path.basename(p))
                shutil.move(p, dst)
                it["path"] = dst
                changed = True
            except Exception:
                pass
        if changed:
            self._save_cfg()

    # ---------- 动画属性 ----------
    def get_progress(self):
        return self._progress

    def set_progress(self, v):
        self._progress = float(v)
        self._apply_mask()
        self.update()

    progress = Property(float, get_progress, set_progress)

    def _on_wobble(self):
        if not self.isVisible() or self._dragging or self._item_dragging:
            return
        self.update()

    def _apply_mask(self):
        # 收起态只让水珠圆形区域可点，避免大透明框挡住桌面
        need = (not self.expanded) and self._progress < 0.06
        if need and not self._masked:
            r = self.PEARL_R + 8
            cx, cy = self._pearl_local()
            self.setMask(QRegion(QRect(cx - r, cy - r, r * 2, r * 2), QRegion.Ellipse))
            self._masked = True
        elif not need and self._masked:
            self.clearMask()
            self._masked = False

    def _on_anim_finished(self):
        if not self.expanded:
            self._progress = 0.0
            # 收起后把窗口摆回默认朝向，但水珠的屏幕位置（锚点）保持不动
            if self._dir != "lu":
                ax, ay = self._anchor()
                self._dir = "lu"
                self.move(int(round(ax - (self.W - 48))), int(round(ay - (self.H - 48))))
            # 收起动画末尾可能已按旧方向打过遮罩；换朝向后必须强制重打，否则遮罩留在旧水珠位置→看不见
            self._masked = False
            self._apply_mask()
            self._wob_timer.setInterval(WOBBLE_IDLE_MS)
            self.update()
        else:
            self._wob_timer.setInterval(WOBBLE_MS)
        self._poll.start(60)

    def _set_expanded(self, on):
        self.expanded = on
        self._anim.stop()
        self._poll.stop()
        self._wob_timer.setInterval(WOBBLE_MS)
        if on:
            self.clearMask()
            self._masked = False
            # 水珠停在屏幕边缘时不再挪窗口（以前挪窗口会把水珠物理位置带跑）：
            # 锚点不动，按周围空间选展开方向，窗口反向平移，让面板朝屏内打开。
            ax, ay = self._anchor()
            self._dir = self._choose_dir(ax, ay)
            lx, ly = self._pearl_local()
            nx, ny = int(round(ax - lx)), int(round(ay - ly))
            if (nx, ny) != (self.x(), self.y()):
                self._pos_anim.stop()
                self.move(nx, ny)
        self._anim.setStartValue(self._progress)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.setDuration(300 if on else 180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic if on else QEasingCurve.InCubic)
        self._anim.start()

    # ---------- 绘制（液态气泡外观，参考 bubble_fluid_preview.gif） ----------
    @staticmethod
    def _super_r(th, a, b, n):
        c, s = math.cos(th), math.sin(th)
        den = (abs(c) / a) ** n + (abs(s) / b) ** n
        return 1.0 / (den ** (1.0 / n)) if den > 0 else 0.0

    def _fluid_path(self, cx, cy, a, b, n, phase, t):
        """液态轮廓：超椭圆基准 + 三组低频正弦形变，缓慢流动。"""
        wob = (2.2 + 1.4 * t) / max(1.0, min(a, b))
        count = 64 if max(a, b) < 80 else 104
        pts = []
        for i in range(count):
            th = 2.0 * math.pi * i / count
            c, s = math.cos(th), math.sin(th)
            r = self._super_r(th, a, b, n)
            k = 1.0 + wob * (
                0.32
                + 0.46 * math.sin(2.0 * th + phase * 0.85)
                + 0.30 * math.sin(3.0 * th - phase * 1.20 + 1.7)
                + 0.16 * math.sin(5.0 * th + phase * 0.60 + 0.6)
            )
            pts.append(QPointF(cx + r * k * c, cy + r * k * s))
        path = QPainterPath()
        path.addPolygon(QPolygonF(pts))
        path.closeSubpath()
        return path

    def _draw_text(self, painter, rect, flags, text, color, shadow, dy=1.2):
        # 先画一层深色投影再画亮字，保证在亮蓝芯上依然清晰
        painter.setPen(QColor(*shadow))
        painter.drawText(rect.translated(0, dy), flags, text)
        painter.setPen(QColor(*color))
        painter.drawText(rect, flags, text)

    def paintEvent(self, event):
        p = self._progress
        t = max(0.0, min(1.0, p))
        over = max(0.0, p - 1.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # 形态：收起的水珠 <-> 展开的面板（中心/半径按进度插值）
        cx0, cy0 = self._pearl_local()
        r0 = self.PEARL_R
        px, py, pw, ph = self.PAD, self.PAD, self.panel_w, self.panel_h
        x = (cx0 - r0) + (px - (cx0 - r0)) * t
        y = (cy0 - r0) + (py - (cy0 - r0)) * t
        w = (r0 * 2) + (pw - r0 * 2) * t
        h = (r0 * 2) + (ph - r0 * 2) * t
        rect = QRectF(x, y, w, h)
        cx, cy = x + w / 2.0, y + h / 2.0
        a, b = w / 2.0, h / 2.0
        n = 2.0 + (self.panel_n - 2.0) * t

        phase = self._phase0 + time.monotonic() * 1.15
        # 轮廓指数随相位轻微"呼吸"（圆 ↔ 略方），加上周向形变，像液体表面张力
        n_live = n * (1.0 + 0.09 * math.sin(phase * 0.55 + 0.4))
        path = self._fluid_path(cx, cy, a, b, n_live, phase, t)

        op = float(self.bubble.get("opacity", 0.35))
        a_op = max(0.12, min(0.95, op))
        pal = COLOR_PALETTES.get(self.bubble.get("color", "blue"), COLOR_PALETTES["blue"])
        bright, mid, edge, rim = pal["bright"], pal["mid"], pal["edge"], pal["rim"]
        deep = (int(edge[0] * 0.55), int(edge[1] * 0.55), int(edge[2] * 0.55))
        alpha = int(a_op * 255)

        # 1) 外发光：轮廓光晕（落在窗口透明边距内）
        painter.setBrush(Qt.NoBrush)
        glow = int(255 * (0.08 + 0.20 * a_op))
        painter.setPen(QPen(QColor(rim[0], rim[1], rim[2], int(glow * 0.7)), 11.0))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(rim[0], rim[1], rim[2], glow), 4.0))
        painter.drawPath(path)

        # 2) 主体：径向渐变（内芯亮 → 中层 → 边缘深），整体 alpha 受透明度设置控制
        rg = QRadialGradient(QPointF(cx - a * 0.05, cy - b * 0.10), max(a, b) * 0.98)
        stops = (
            (0.00, bright, 1.00),
            (0.24, _mix_colors(bright, mid, 0.55), 1.00),
            (0.46, mid, 0.99),
            (0.66, _mix_colors(mid, edge, 0.45), 0.97),
            (0.82, _mix_colors(mid, edge, 0.74), 0.95),
            (0.93, _mix_colors(edge, deep, 0.30), 0.93),
            (1.00, deep, 0.90),
        )
        for pos, col, f in stops:
            rg.setColorAt(pos, QColor(col[0], col[1], col[2], int(alpha * f)))
        painter.fillPath(path, rg)

        # 3) 内缘：贴边的一圈柔光 + 细亮线（做出液体厚度感）
        painter.save()
        painter.setClipPath(path)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(rim[0], rim[1], rim[2], int(255 * (0.10 + 0.20 * a_op))), 14.0))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(*_mix_colors(rim, (255, 255, 255), 0.25), int(255 * (0.30 + 0.35 * a_op))), 3.0))
        painter.drawPath(path)
        painter.restore()

        # 4) 轮廓线：细而亮的边
        rim_light = _mix_colors(rim, (255, 255, 255), 0.35)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(rim_light[0], rim_light[1], rim_light[2], int(255 * (0.55 + 0.40 * a_op))), 1.5))
        painter.drawPath(path)

        # 5) 镜面高光：左上方的小椭圆反光 + 柔圈（展开时挪到左上边缘，不压图标）
        gth = math.radians(235.0)
        gr = self._super_r(gth, a, b, n_live)
        gf = 0.70 + 0.15 * t
        gx = cx + math.cos(gth) * gr * gf
        gy = cy + math.sin(gth) * gr * gf
        mm = min(a, b)
        grx = max(4.0, mm * (0.126 - 0.026 * t))
        gry = grx * 0.66
        h_a = min(1.0, 0.50 + 0.62 * a_op)
        painter.save()
        painter.translate(gx, gy)
        painter.rotate(-22.0 + 3.0 * math.sin(phase * 0.8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, int(255 * 0.10 * h_a)))
        painter.drawEllipse(QPointF(0, 0), grx * 1.75, gry * 1.85)
        painter.setBrush(QColor(255, 255, 255, int(255 * h_a)))
        painter.drawEllipse(QPointF(0, 0), grx, gry)
        painter.restore()

        # 6) 收起态：水珠中心的标题（粗体 + 投影）
        if t < 0.62:
            a_text = (0.62 - t) / 0.62
            painter.setOpacity(a_text)
            f = QFont(FONT_FAMILY)
            f.setBold(True)
            f.setPointSize(11 if _display_units(self.title) <= 4 else 8)
            painter.setFont(f)
            self._draw_text(
                painter, rect, Qt.AlignCenter, self.title,
                (242, 247, 255, 240), (4, 10, 34, 150), dy=1.6,
            )
            painter.setOpacity(1.0)

        # 7) 展开态：标题、数量、图标网格
        if t > 0.30:
            oa = min(1.0, (t - 0.30) / 0.30)
            painter.save()
            painter.setClipPath(path)
            painter.translate(px, py)

            painter.setOpacity(oa)
            painter.setFont(self.title_font)
            self._draw_text(
                painter, QRectF(0, 6, pw, 24), Qt.AlignHCenter | Qt.AlignVCenter,
                self.title, (240, 246, 255, 240), (4, 10, 34, 140),
            )

            painter.setFont(self.small_font)
            self._draw_text(
                painter, QRectF(0, 28, pw, 18), Qt.AlignHCenter | Qt.AlignVCenter,
                "%d 个应用" % len(self.items), (208, 224, 250, 200), (4, 10, 34, 120),
            )

            for i, it in enumerate(self.items):
                slot = self._slot_of(i)
                r, c = divmod(slot, self.cols)
                cell_x = self.grid_x + c * self.CELL_W
                cell_y = self.grid_y + r * self.CELL_H
                ia = max(0.0, min(1.0, (t - 0.30 - i * 0.012) / 0.28))

                is_hover = (i == self._hover_idx and self._drag_item < 0)
                is_pressed = (i == self._pressed_idx)
                is_src = (self._item_dragging and i == self._drag_item)
                is_drop = (self._item_dragging and slot == self._drop_slot and i != self._drag_item)

                if is_hover or is_pressed:
                    painter.setOpacity(oa)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(255, 255, 255, 76 if is_pressed else 40))
                    painter.drawRoundedRect(QRectF(cell_x + 4, cell_y + 2, self.CELL_W - 8, 74), 10, 10)
                    painter.setBrush(Qt.NoBrush)

                if is_drop:
                    painter.setOpacity(oa)
                    painter.setPen(QPen(QColor(255, 255, 255, 150), 1.4, Qt.DashLine))
                    painter.setBrush(QColor(255, 255, 255, 22))
                    painter.drawRoundedRect(QRectF(cell_x + 4, cell_y + 2, self.CELL_W - 8, 74), 10, 10)
                    painter.setBrush(Qt.NoBrush)

                painter.setOpacity(oa * ia * (0.28 if is_src else 1.0))

                scale = 1.0
                if is_pressed:
                    scale = 0.92
                elif is_hover:
                    scale = 1.07
                sz = 44.0 * (0.86 + 0.14 * t + over * 0.25) * scale
                ir = QRectF(
                    cell_x + (self.CELL_W - sz) / 2,
                    cell_y + 6 + (44 - sz) / 2,
                    sz, sz,
                )
                pix = self._pix[i] if i < len(self._pix) else None
                if pix is not None and not pix.isNull():
                    painter.drawPixmap(ir, pix, QRectF(pix.rect()))

                painter.setFont(self.name_font)
                txt = self._wrap_name(it.get("name", ""), self.CELL_W - 4)
                self._draw_text(
                    painter, QRectF(cell_x, cell_y + 52, self.CELL_W, 26),
                    Qt.AlignHCenter | Qt.AlignTop, txt,
                    (232, 240, 252, 235), (4, 10, 30, 165),
                )

            painter.setOpacity(1.0)
            painter.restore()

        painter.end()

    def _wrap_name(self, name, max_w):
        fm = self._fm
        if fm.horizontalAdvance(name) <= max_w:
            return name
        parts = name.split()
        if len(parts) > 1:
            for i in range(1, len(parts)):
                l1 = " ".join(parts[:i])
                l2 = " ".join(parts[i:])
                if fm.horizontalAdvance(l1) <= max_w and fm.horizontalAdvance(l2) <= max_w:
                    return l1 + "\n" + l2
        return fm.elidedText(name, Qt.ElideRight, max_w)

    # ---------- 交互 ----------
    def _slot_of(self, i):
        if self.bubble.get("arrange", "auto") == "free":
            try:
                return int(self.items[i].get("slot", i))
            except Exception:
                return i
        return i

    def _item_at_slot(self, slot):
        if slot is None or slot < 0:
            return None
        for i in range(len(self.items)):
            if self._slot_of(i) == slot:
                return i
        return None

    def _hit_slot(self, pos):
        if not self.expanded:
            return None
        x = pos.x() - self.PAD - self.grid_x
        y = pos.y() - self.PAD - self.grid_y
        if x < 0 or y < 0:
            return None
        c = int(x // self.CELL_W)
        r = int(y // self.CELL_H)
        if 0 <= c < self.cols and 0 <= r < self.rows:
            return r * self.cols + c
        return None

    def _hit_cell(self, pos):
        slot = self._hit_slot(pos)
        if slot is None:
            return None
        return self._item_at_slot(slot)

    def _nearest_slot(self, pos):
        if not self.expanded:
            return -1
        x = pos.x() - self.PAD - self.grid_x
        y = pos.y() - self.PAD - self.grid_y
        c = max(0, min(self.cols - 1, int(x // self.CELL_W)))
        r = max(0, min(self.rows - 1, int(y // self.CELL_H)))
        return r * self.cols + c

    def _launch(self, idx):
        now = time.time()
        if idx == self._last_launch_idx and now - self._last_launch_time < 0.5:
            return
        self._last_launch_idx = idx
        self._last_launch_time = now
        path = self.items[idx].get("path", "")
        if path and os.path.exists(path):
            try:
                refresh_process_env()
                os.startfile(path)
                LOG.info("launch %s", os.path.basename(path))
            except Exception as e:
                LOG.error("launch fail %s: %r", path, e)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._win_pos = self.pos()
            self._dragging = False
            self._drag_item = -1
            self._item_dragging = False
            self._drop_slot = -1
            self._pressed_idx = -1
            if self.expanded:
                idx = self._hit_cell(event.position().toPoint())
                if idx is not None:
                    self._drag_item = idx
                    self._pressed_idx = idx
                    self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if event.buttons() & Qt.LeftButton:
            d = event.globalPosition().toPoint() - self._press_global
            moved = abs(d.x()) > 8 or abs(d.y()) > 8
            if self._drag_item >= 0:
                if moved:
                    self._item_dragging = True
                    self._drop_slot = self._hit_slot(pos) if self.expanded else -1
                    self._hover_idx = -1
                    if 0 <= self._drag_item < len(self._pix):
                        self._ghost.set_pix(self._pix[self._drag_item])
                        g = QCursor.pos()
                        half = self._ghost.SIZE // 2
                        self._ghost.move(g.x() - half, g.y() - half)
                        if not self._ghost.isVisible():
                            self._ghost.show()
                    self.update()
            else:
                if moved:
                    self._dragging = True
                if self._dragging:
                    nx, ny = self._clamp_pearl(self._win_pos.x() + d.x(), self._win_pos.y() + d.y())
                    self.move(nx, ny)
        else:
            if self.expanded and not self._item_dragging:
                idx = self._hit_cell(pos)
                if idx != self._hover_idx:
                    self._hover_idx = idx
                    self.update()
        event.accept()

    def leaveEvent(self, event):
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def _poll_click(self):
        # 全局轮询：点气泡外面任何地方就收回
        down = bool(_USER32.GetAsyncKeyState(0x01) & 0x8000)
        if self._popup_open:
            self._was_down = down
            return
        if down and not self._was_down and self.expanded:
            pos = QCursor.pos()
            if not self.rect().contains(self.mapFromGlobal(pos)):
                self._set_expanded(False)
        self._was_down = down

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        d = event.globalPosition().toPoint() - self._press_global
        dist = max(abs(d.x()), abs(d.y()))
        if self._item_dragging:
            src, dst = self._drag_item, self._drop_slot
            self._drag_item = -1
            self._item_dragging = False
            self._drop_slot = -1
            self._pressed_idx = -1
            self._ghost.hide()
            pos = event.position().toPoint()
            in_window = self.rect().contains(pos)
            if not in_window and 0 <= src < len(self.items):
                # 拖出气泡 = 把 .lnk 搬回桌面；只删对应的图标缓存，不重载其它图标
                move_to_desktop(self.items[src].get("path", ""))
                del self.items[src]
                if 0 <= src < len(self._pix):
                    del self._pix[src]
                self._hover_idx = -1
                self._save_cfg()
            elif 0 <= src < len(self.items):
                if dst < 0 and in_window:
                    dst = self._nearest_slot(pos)
                src_slot = self._slot_of(src)
                is_free = self.bubble.get("arrange", "auto") == "free"
                if dst >= 0 and dst != src_slot:
                    if is_free:
                        other = self._item_at_slot(dst)
                        if other is not None and other != src:
                            self.items[other]["slot"] = src_slot
                        self.items[src]["slot"] = dst
                    else:
                        it = self.items.pop(src)
                        self.items.insert(min(dst, len(self.items)), it)
                        if 0 <= src < len(self._pix):
                            px = self._pix.pop(src)
                            self._pix.insert(min(dst, len(self._pix)), px)
                    self._save_cfg()
                elif dst == src_slot and dist < 12:
                    self._launch(src)
            self.update()
            return
        pressed = self._pressed_idx
        self._drag_item = -1
        self._pressed_idx = -1
        if self._dragging:
            self._dragging = False
            self._save_cfg()
            self.update()
            return
        pos = event.position().toPoint()
        if self.expanded:
            idx = self._hit_cell(pos)
            if idx is not None:
                if idx == pressed:
                    self._launch(idx)
            else:
                self._set_expanded(False)
            self.update()
        else:
            self._set_expanded(True)

    def contextMenuEvent(self, event):
        idx = self._hit_cell(event.pos()) if self.expanded else None
        if idx is not None:
            self._show_menu(idx, event.globalPos())
            return
        self._show_bubble_menu(event.globalPos())

    def _exec_menu(self, menu, gpos):
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowStaysOnTopHint)
        with self._popup():
            return menu.exec(gpos)

    def _show_bubble_menu(self, gpos):
        menu = QMenu(self)
        menu.addAction("重命名…")

        color_menu = menu.addMenu("颜色")
        cur_color = self.bubble.get("color", "blue")
        for key, label in COLOR_LABELS.items():
            _menu_action(color_menu, label, ("color", key), key == cur_color)

        op_menu = menu.addMenu("透明度")
        cur_op = float(self.bubble.get("opacity", 0.35))
        for pct in OPACITY_STEPS:
            _menu_action(op_menu, "%d%%" % pct, ("opacity", pct / 100.0), abs(cur_op - pct / 100.0) < 0.02)

        shape_menu = menu.addMenu("形状")
        for key, vals in SHAPES.items():
            _menu_action(shape_menu, vals[0], ("shape", key), key == self.shape_key)

        menu.addSeparator()
        if self.expanded:
            cur_arr = self.bubble.get("arrange", "auto")
            _menu_action(menu, "自动排列", checked=cur_arr != "free")
            _menu_action(menu, "自由排列", checked=cur_arr == "free")
            menu.addAction("收起")
        menu.addSeparator()
        _menu_action(menu, "窗口置顶", checked=self.topmost)
        _menu_action(menu, "开机自启", checked=self.autostart)
        menu.addAction("检查更新")
        menu.addSeparator()
        menu.addAction("添加文件…")
        menu.addAction("新建气泡")
        menu.addAction("删除气泡")

        chosen = self._exec_menu(menu, gpos)
        if chosen is None:
            return
        data = chosen.data()
        text = chosen.text()
        LOG.info("menu bubble -> %s %s", text, data)
        if text == "重命名…":
            self._rename_dialog()
        elif data and data[0] == "color":
            self.bubble["color"] = data[1]
            self._save_cfg()
            self.update()
        elif data and data[0] == "opacity":
            self.bubble["opacity"] = data[1]
            self._save_cfg()
            self.update()
        elif data and data[0] == "shape":
            self._apply_shape(data[1])
        elif text == "自动排列":
            self._auto_arrange()
        elif text == "自由排列":
            self._free_arrange()
        elif text == "窗口置顶":
            self._set_topmost(not self.topmost)
        elif text == "开机自启":
            self._set_autostart(not self.autostart)
        elif text == "检查更新":
            if _UPDATE_CHECKER is not None:
                _UPDATE_CHECKER.check(manual=True)
        elif text == "添加文件…":
            self._add_files_dialog()
        elif text == "新建气泡":
            self._new_bubble()
        elif text == "删除气泡":
            self._delete_bubble()
        elif text == "收起":
            self._set_expanded(False)

    def _rename_dialog(self):
        dlg = QInputDialog(self)
        dlg.setWindowTitle("重命名气泡")
        dlg.setLabelText("名称（最多 3 个汉字或 6 个英文字母）")
        dlg.setTextValue(self.title)
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowStaysOnTopHint)
        le = dlg.findChild(QLineEdit)
        if le is not None:
            le.setMaxLength(6)
        with self._popup():
            ok = dlg.exec()
        if ok:
            t = _clamp_title(dlg.textValue())
            if t:
                self.title = t
                self.bubble["title"] = t
                LOG.info("rename -> %s", t)
                self._save_cfg()
                self.update()

    def _auto_arrange(self):
        # 自动排列：清掉自由位置，按顺序紧凑排满网格
        LOG.info("arrange -> auto")
        self.bubble["arrange"] = "auto"
        for it in self.items:
            it.pop("slot", None)
        self._save_cfg()
        self.update()

    def _free_arrange(self):
        # 自由排列：每个图标保留自己的格子位置，可留空
        LOG.info("arrange -> free")
        for i, it in enumerate(self.items):
            it.setdefault("slot", i)
        self.bubble["arrange"] = "free"
        self._save_cfg()
        self.update()

    def _flash_full(self):
        LOG.info("bubble full: %d/%d", len(self.items), self.cols * self.rows)
        flash_toast("气泡满了", QCursor.pos(), self.bubble.get("color", "blue"))

    def _append_item(self, item):
        # 自由排列模式下，新加入的项自动找空位
        if self.bubble.get("arrange", "auto") == "free":
            used = {self._slot_of(i) for i in range(len(self.items))}
            for s in range(self.cols * self.rows):
                if s not in used:
                    item["slot"] = s
                    break
        self.items.append(item)
        self._pix.append(QPixmap())  # 占位，新图标由 _load_pending_icons 延后加载

    def _load_pending_icons(self):
        if len(self._pix) != len(self.items):
            self._rebuild_icons()
            self.update()
            return
        changed = False
        for i, it in enumerate(self.items):
            if self._pix[i].isNull():
                self._pix[i] = self._load_icon(it.get("path", ""))
                changed = True
        if changed:
            self.update()

    def _has_item(self, p):
        # 去重：按路径本身或建快捷方式时的原目标（src）比对
        pl = os.path.normcase(os.path.abspath(p))
        for it in self.items:
            ip = it.get("path", "")
            if ip and os.path.normcase(os.path.abspath(ip)) == pl:
                return True
            src = it.get("src", "")
            if src and os.path.normcase(os.path.abspath(src)) == pl:
                return True
        return False

    def _ingest_one(self, p):
        """把外部路径收进气泡：.lnk/.url 搬家进 items；
        .exe / 文件夹 / 普通文件 只在 items 里建指向它的 .lnk，原件原地不动。
        返回新 item 字典，失败返回 None。"""
        try:
            p = os.path.abspath(p)
            if not os.path.exists(p):
                return None
            orig = os.path.basename(p)
            os.makedirs(ITEMS_DIR, exist_ok=True)
            ext = os.path.splitext(orig)[1].lower()
            if ext in (".lnk", ".url"):
                dst = unique_path(ITEMS_DIR, orig)
                shutil.move(p, dst)
                LOG.info("item move in: %s", orig)
                return {"name": os.path.splitext(orig)[0], "path": dst}
            if os.path.isdir(p):
                name = orig
                lnk_base = orig + ".lnk"
            elif ext == ".exe":
                name = os.path.splitext(orig)[0]
                lnk_base = name + ".lnk"
            else:
                name = os.path.splitext(orig)[0]
                lnk_base = orig + ".lnk"
            lnk = unique_path(ITEMS_DIR, lnk_base)
            if not make_shortcut(p, lnk):
                LOG.error("item shortcut fail: %s", p)
                return None
            LOG.info("item shortcut in: %s -> %s", orig, os.path.basename(lnk))
            return {"name": name, "path": lnk, "src": p}
        except Exception as e:
            LOG.error("ingest fail %s: %r", p, e)
            return None

    def _ingest_paths(self, paths):
        """拖拽和「添加文件…」共用的入口。"""
        cand = []
        for p in paths:
            if not p or not os.path.exists(p):
                continue
            if self._has_item(p):
                continue
            cand.append(p)
        cap = self.cols * self.rows
        free = max(0, cap - len(self.items))
        over = len(cand) > free
        added = 0
        for p in cand[:free]:
            item = self._ingest_one(p)
            if item is None:
                continue
            self._append_item(item)
            added += 1
        if over:
            self._flash_full()
        if added:
            self._save_cfg()
            self.update()
            QTimer.singleShot(0, self._load_pending_icons)
        return added

    def _add_files_dialog(self):
        # 右键菜单「添加文件…」：选文件进气泡，规则和拖拽一致
        if len(self.items) >= self.cols * self.rows:
            self._flash_full()
            return
        start_dir = DESKTOP_DIR if os.path.isdir(DESKTOP_DIR) else os.path.expanduser("~")
        with self._popup():
            files, _ = QFileDialog.getOpenFileNames(self, "添加到气泡", start_dir, "所有文件 (*.*)")
        if not files:
            return
        self._ingest_paths(files)

    def _new_bubble(self):
        n = len(self.cfg["bubbles"]) + 1
        ax, ay = self._anchor()
        nb = {
            "id": "b%d" % int(time.time() * 1000),
            "title": "气泡%d" % n,
            "color": self.bubble.get("color", "blue"),
            "opacity": float(self.bubble.get("opacity", 0.35)),
            "shape": self.shape_key,
            "arrange": "auto",
            "topmost": self.topmost,
            "x": int(round(ax - (self.W - 48))) - 60,
            "y": int(round(ay - (self.H - 48))) - 60,
            "items": [],
        }
        self.cfg["bubbles"].append(nb)
        self._save_cfg()
        LOG.info("new bubble id=%s title=%s total=%d", nb["id"], nb["title"], len(self.cfg["bubbles"]))
        spawn_bubble(self.cfg, nb)

    def _delete_bubble(self):
        # 气泡里有图标时先确认：删除后图标自动回到桌面
        if self.items:
            box = QMessageBox(self)
            box.setWindowTitle("删除气泡")
            box.setText("这个气泡里还有 %d 个应用。" % len(self.items))
            msg = "删除后这些应用图标会自动回到桌面。确定删除吗？"
            if len(self.cfg["bubbles"]) == 1:
                msg += "\n这是最后一个气泡，删除后 Bubble Dock 将退出。"
            box.setInformativeText(msg)
            btn_yes = box.addButton("删除", QMessageBox.AcceptRole)
            btn_cancel = box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(btn_cancel)
            box.setWindowFlags(box.windowFlags() | Qt.WindowStaysOnTopHint)
            with self._popup():
                box.exec()
            if box.clickedButton() is not btn_yes:
                return
        # 把里面的图标搬回桌面（文件不丢）
        for it in self.items:
            move_to_desktop(it.get("path", ""))
        try:
            self.cfg["bubbles"].remove(self.bubble)
        except ValueError:
            pass
        self._save_cfg()
        if self in _WINDOWS:
            _WINDOWS.remove(self)
        try:
            self._ghost.close()
        except Exception:
            pass
        self.close()
        LOG.info("delete bubble id=%s total=%d", self.bubble.get("id", "?"), len(self.cfg["bubbles"]))
        if not self.cfg["bubbles"]:
            LOG.info("last bubble deleted, quit app")
            QApplication.quit()

    def _show_menu(self, idx, gpos):
        menu = QMenu(self)
        menu.addAction("打开")
        menu.addAction("移出气泡")
        chosen = self._exec_menu(menu, gpos)
        if chosen is None:
            return
        LOG.info("menu item -> %s", chosen.text())
        if chosen.text() == "移出气泡":
            if 0 <= idx < len(self.items):
                # 和拖出气泡保持一致：把快捷方式放回桌面（原件不动），绝不遗留在 items 目录里
                move_to_desktop(self.items[idx].get("path", ""))
                del self.items[idx]
                if 0 <= idx < len(self._pix):
                    del self._pix[idx]
                self._hover_idx = -1
                self._pressed_idx = -1
                self._save_cfg()
                self.update()
        elif chosen.text() == "打开":
            self._launch(idx)

    # ---------- 从桌面拖图标进来 ----------
    def dragEnterEvent(self, event):
        # 快捷方式、.exe、文档、普通文件、文件夹都能收：
        # .lnk/.url 搬家进 items，其余在 items 里建快捷方式指向原件（原件不动）
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls()]
            if any(p and os.path.exists(p) for p in paths):
                event.setDropAction(Qt.LinkAction)
                event.accept()
                return
        event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.LinkAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls()]
        if paths:
            self._ingest_paths(paths)
        event.setDropAction(Qt.LinkAction)
        event.accept()

    def _raw_zorder(self, on_top):
        # 置顶（HWND_TOPMOST=-1）或普通层级（HWND_NOTOPMOST=-2）
        # 注意：HWND 在 64 位下要按指针传，否则 -1 会被截断成无效句柄
        try:
            after = -1 if on_top else -2
            _USER32.SetWindowPos(wintypes.HWND(int(self.winId())), wintypes.HWND(after),
                                 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except Exception as e:
            LOG.error("zorder fail: %r", e)

    @contextmanager
    def _popup(self):
        # 菜单/对话框期间：暂停 2.5s 置顶刷新和点外收回，并临时让出置顶，弹窗才不会被气泡压住
        self._popup_open = True
        try:
            if self.topmost:
                self._raw_zorder(False)
            yield
        finally:
            self._popup_open = False
            if self.topmost:
                self._apply_zorder()

    def _apply_zorder(self):
        if self._popup_open:
            return
        self._raw_zorder(self.topmost)

    def _set_topmost(self, on):
        self.topmost = on
        self.bubble["topmost"] = on
        LOG.info("topmost -> %s", on)
        self._apply_zorder()
        self._save_cfg()

    def _set_autostart(self, on):
        on = bool(on)
        self.cfg["autostart"] = on
        for b in self.cfg.get("bubbles", []):
            b.pop("autostart", None)
        for w in _WINDOWS:
            w.autostart = on
        self.autostart = on
        apply_autostart(on)
        self._save_cfg()

    # ---------- 预览截图 ----------
    def _shot(self, name):
        try:
            scr = self.screen() or QApplication.primaryScreen()
            pix = scr.grabWindow(0, self.x(), self.y(), self.W, self.H)
            pix.save(os.path.join(BASE, name))
        except Exception:
            pass


class Tray:
    """系统托盘：右键 打开 / 隐藏 / 开机自启 / 退出。"""

    def __init__(self, app, cfg):
        self.app = app
        self.cfg = cfg
        icon = QIcon(resource_path("icon.ico"))
        self.tray = QSystemTrayIcon(icon, app)
        self.tray.setToolTip(f"Bubble Dock v{APP_VERSION}")
        self.menu = QMenu()
        self.a_open = self.menu.addAction("打开")
        self.a_hide = self.menu.addAction("隐藏")
        self.menu.addSeparator()
        self.a_auto = self.menu.addAction("开机自启")
        self.a_auto.setCheckable(True)
        self.a_upd_auto = self.menu.addAction("启动时检查更新")
        self.a_upd_auto.setCheckable(True)
        self.a_upd_now = self.menu.addAction("检查更新")
        self.menu.addSeparator()
        self.a_quit = self.menu.addAction("退出")
        self.menu.aboutToShow.connect(self._sync)
        self.a_open.triggered.connect(self.show_all)
        self.a_hide.triggered.connect(self.hide_all)
        self.a_auto.triggered.connect(self.set_autostart)
        self.a_upd_auto.triggered.connect(self.set_auto_update)
        self.a_upd_now.triggered.connect(self.check_updates)
        self.a_quit.triggered.connect(self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_activated)
        self.tray.messageClicked.connect(self._on_message_clicked)
        self.tray.show()
        LOG.info("tray ready")

    def _sync(self):
        self.a_auto.setChecked(any(w.autostart for w in _WINDOWS))
        self.a_upd_auto.setChecked(get_auto_update(self.cfg))

    def set_auto_update(self, on):
        self.cfg["auto_update"] = bool(on)
        save_cfg_dict(self.cfg)
        LOG.info("auto_update -> %s", bool(on))

    def check_updates(self):
        if _UPDATE_CHECKER is not None:
            _UPDATE_CHECKER.check(manual=True)

    def _on_message_clicked(self):
        if _UPDATE_CHECKER is not None:
            _UPDATE_CHECKER.open_latest()

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_all()

    def show_all(self):
        for w in _WINDOWS:
            if not w.isVisible():
                w.show()
            w._apply_zorder()
        LOG.info("tray open")

    def hide_all(self):
        for w in _WINDOWS:
            w.hide()
        LOG.info("tray hide")

    def set_autostart(self, on):
        on = bool(on)
        if _WINDOWS:
            _WINDOWS[0]._set_autostart(on)
        else:
            apply_autostart(on)
        LOG.info("tray autostart %s", on)

    def quit(self):
        LOG.info("tray quit")
        for w in _WINDOWS:
            try:
                w._save_cfg()
                w._ghost.close()
                w.hide()
            except Exception:
                pass
        self.tray.hide()
        self.app.quit()


def spawn_bubble(cfg, bubble):
    w = Bubble(cfg, bubble)
    w.show()
    _WINDOWS.append(w)
    return w


def _autostart_matches_current(val):
    """判断注册表 Run 键命令行是否指向当前程序（兼容打包版与开发态带参数命令行）。"""
    try:
        tokens = [t.strip('"') for t in shlex.split(str(val).strip(), posix=False)]
    except ValueError:
        tokens = [str(val).strip().strip('"')]
    if not tokens:
        return False
    if getattr(sys, "frozen", False):
        cur = os.path.normcase(os.path.abspath(sys.executable))
        return os.path.normcase(os.path.abspath(tokens[0])) == cur
    cur_script = os.path.normcase(os.path.abspath(__file__))
    return any(
        os.path.normcase(os.path.abspath(t)) == cur_script
        for t in tokens
        if t.lower().endswith(".py")
    )


def clear_autostart_key():
    """卸载（--restore）时清理开机自启键；仅当键值指向当前程序才删，避免误删别的安装。"""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
        ) as k:
            try:
                val, _ = winreg.QueryValueEx(k, "BubbleDock")
            except OSError:
                return
            if not _autostart_matches_current(val):
                LOG.info("autostart key points elsewhere, keep: %s", val)
                return
            winreg.DeleteValue(k, "BubbleDock")
            LOG.info("autostart key removed")
    except Exception as e:
        LOG.error("clear autostart fail: %r", e)


def load_cfg():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {"bubbles": []}
    if not isinstance(cfg, dict) or not cfg.get("bubbles"):
        cfg = {
            "autostart": default_autostart(),
            "auto_update": True,
            "bubbles": [
                {
                    "id": "ai",
                    "title": "AI",
                    "color": "blue",
                    "opacity": 0.35,
                    "shape": "rounded",
                    "arrange": "auto",
                    "items": [],
                }
            ],
        }
    else:
        # 迁移旧版每气泡 autostart 到全局字段
        cfg["autostart"] = get_autostart(cfg)
        cfg.setdefault("auto_update", True)
        for b in cfg["bubbles"]:
            b.pop("autostart", None)
    return cfg


def restore_items_to_desktop():
    """卸载前调用：把气泡里收纳的 .lnk 全部搬回桌面。"""
    for b in load_cfg().get("bubbles", []):
        for it in b.get("items", []):
            move_to_desktop(it.get("path", ""))


def main():
    setup_logging()
    if "--restore" in sys.argv:
        LOG.info("restore items to desktop")
        restore_items_to_desktop()
        clear_autostart_key()
        return
    # 单实例：已经开着一个就直接退出（句柄存模块全局，避免提前回收）
    global _MUTEX
    _MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, "BubbleDock_SingleInstance")
    if ctypes.windll.kernel32.GetLastError() == 183:
        LOG.info("another instance running, exit")
        return
    LOG.info(
        "start version=%s frozen=%s base=%s data=%s",
        APP_VERSION, bool(getattr(sys, "frozen", False)), BASE, DATA_DIR,
    )
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    icon_path = resource_path("icon.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))
    cfg = load_cfg()
    apply_autostart(cfg["autostart"])
    for b in cfg["bubbles"]:
        spawn_bubble(cfg, b)

    global _UPDATE_CHECKER
    _UPDATE_CHECKER = UpdateChecker(app, cfg)

    if QSystemTrayIcon.isSystemTrayAvailable():
        try:
            app._tray = Tray(app, cfg)
        except Exception as e:
            LOG.error("tray init fail: %r", e)
    else:
        LOG.warning("system tray unavailable")

    if "--preview" not in sys.argv and get_auto_update(cfg):
        # 启动 10 秒后后台静默检查一次新版本，不拖慢启动；失败默默跳过
        QTimer.singleShot(10000, lambda: _UPDATE_CHECKER.check(manual=False))

    if "--preview" in sys.argv and _WINDOWS:
        w = _WINDOWS[0]
        QTimer.singleShot(600, lambda: w._shot("_preview_collapsed.png"))
        QTimer.singleShot(900, lambda: w._set_expanded(True))
        QTimer.singleShot(1500, lambda: (setattr(w, "_hover_idx", 2), w.update()))
        QTimer.singleShot(1900, lambda: w._shot("_preview_open.png"))
        QTimer.singleShot(2200, lambda: os._exit(0))

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
