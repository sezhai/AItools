"""MyOCR - 零依赖单脚本在线视觉模型截屏识别工具（纯标准库 tkinter + Win32 ctypes）。

依赖：无（仅需 Windows 自带组件与 Python 标准库，无需 PySide6 / requests / Pillow）。
默认快捷键：Ctrl+Shift+O。
配置文件：自动生成于同目录 myocr_config.json（自动兼容旧版 myocr_api_config.json）。
"""

import base64
import ctypes
from ctypes import wintypes
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import queue
import re
import struct
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

# ── 常量定义 ───────────────────────────────────────────────────
SCRIPT_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = SCRIPT_DIR / "myocr_config.json"
LEGACY_CONFIG_PATH = SCRIPT_DIR / "myocr_api_config.json"

APP_NAME = "MyOCR"
APP_ICON_DLL = "shell32.dll"
APP_ICON_INDEX = 245  # Win32 0-based 索引 245（对应 AutoHotkey 1-based 编号 246 的 [□] 图标）
INSTANCE_MUTEX_NAME = "Local\\MyOCR_SingleInstance_Mutex"
TRAY_WINDOW_CLASS = "MyOCR_TrayWindow"

HOTKEY_ID = 2
HOTKEY_VK = ord("O")  # 0x4F；如需修改可换其他虚拟键码（如 VK_F4=0x73、VK_F5=0x74）
HOTKEY_LABEL = "Ctrl+Shift+O"

MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

ERROR_ALREADY_EXISTS = 183
LCMAP_SIMPLIFIED_CHINESE = 0x02000000
LCMAP_TRADITIONAL_CHINESE = 0x04000000
LCID_ZH_CN = 0x0804

# Win32 消息与菜单/托盘/GDI 常量
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_SETICON = 0x0080
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_HOTKEY = 0x0312
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_SHOW_BALLOON = WM_APP + 2
WM_TRAY_QUIT = WM_APP + 3
WM_UPDATE_TIP = WM_APP + 4
WM_TRIGGER_SNIP = WM_APP + 5  # 0x8005：供 AHK 等外部启动器直接触发截屏，免 Send 热键竞态

ICON_SMALL = 0
ICON_BIG = 1
MONITOR_DEFAULTTONEAREST = 2
HWND_TOPMOST = ctypes.c_void_p(-1)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001
NIIF_WARNING = 0x00000002

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

MF_STRING = 0x0000
MF_CHECKED = 0x0008
MF_POPUP = 0x0010
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
BI_RGB = 0
DIB_RGB_COLORS = 0

ID_SNIP = 1001
ID_SHOW = 1002
ID_SETTINGS = 1003
ID_EXIT = 1004
ID_MODE_BASE = 1100

MODES: dict[str, tuple[str, str]] = {
    "ocr": (
        "常规 OCR",
        "请准确识别并原样输出图片中的所有文字，保留原有换行格式，不要添加解释或多余前后缀。",
    ),
    "table": (
        "表格提取",
        "请将图片中的表格识别并输出为 Markdown 表格，不要添加多余解释。",
    ),
    "formula": (
        "数学公式",
        "请将图片中的数学公式识别并输出为 LaTeX 格式，不要添加多余解释。",
    ),
    "chart": (
        "图表解析",
        "请解析图片中的图表内容，提取关键数据、坐标轴与结论。",
    ),
}
MODE_KEYS = list(MODES.keys())

BAIDU_PARSER_SUBMIT_URL = "https://aip.baidubce.com/rest/2.0/brain/online/v2/paddle-vl-parser/task"
BAIDU_PARSER_QUERY_URL = "https://aip.baidubce.com/rest/2.0/brain/online/v2/paddle-vl-parser/task/query"
AISTUDIO_JOB_URL = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
AISTUDIO_DEFAULT_MODEL = "PaddleOCR-VL-1.8"
PROVIDERS = ("openai", "aistudio_parser", "baidu_parser")

TRANSLATE_SYSTEM_PROMPT = (
    "你是专业学术翻译助手。请将用户提供的外文准确翻译为自然、严谨的简体中文。"
    "严格保留原有段落换行、Markdown 表格结构、LaTeX 数学公式、代码、数字与专有名词缩写；"
    "若夹杂少量简体中文请保持原样。仅输出译文，不要添加任何解释、注释或前后缀。"
)

DEFAULT_CONFIG: dict = {
    "provider": "openai",  # "openai" | "aistudio_parser" | "baidu_parser"
    "api_base_url": "",
    "api_model": "",
    "openai_api_key": "",
    "baidu_api_key": "",
    "aistudio_api_key": "",
    "aistudio_model": AISTUDIO_DEFAULT_MODEL,
    "openai_use_proxy": True,
    "baidu_use_proxy": False,
    "aistudio_use_proxy": False,
    "trans_base_url": "",
    "trans_model": "",
    "trans_api_key": "",
    "trans_use_proxy": True,
    "timeout": 60,
}

# ── Win32 64 位安全 ctypes 声明 ────────────────────────────────
if sys.platform != "win32":
    raise SystemExit("MyOCR 零依赖版仅支持 Windows。")

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

def _bind(dll, name: str, argtypes: list, restype):
    fn = getattr(dll, name)
    fn.argtypes = argtypes
    fn.restype = restype
    return fn


_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_GDI32 = ctypes.WinDLL("gdi32", use_last_error=True)
_SHELL32 = ctypes.WinDLL("shell32", use_last_error=True)

_bind(_KERNEL32, "GetModuleHandleW", [wintypes.LPCWSTR], wintypes.HMODULE)
_bind(_KERNEL32, "CreateMutexW", [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE)
_bind(_KERNEL32, "CloseHandle", [wintypes.HANDLE], wintypes.BOOL)
_bind(_KERNEL32, "LCMapStringW", [wintypes.LCID, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)
_bind(_KERNEL32, "GlobalAlloc", [wintypes.UINT, ctypes.c_size_t], wintypes.HGLOBAL)
_bind(_KERNEL32, "GlobalLock", [wintypes.HGLOBAL], wintypes.LPVOID)
_bind(_KERNEL32, "GlobalUnlock", [wintypes.HGLOBAL], wintypes.BOOL)
_bind(_KERNEL32, "GlobalFree", [wintypes.HGLOBAL], wintypes.HGLOBAL)

_bind(_USER32, "MessageBoxW", [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT], ctypes.c_int)
_bind(_USER32, "SetProcessDpiAwarenessContext", [ctypes.c_void_p], wintypes.BOOL)
_bind(_USER32, "SetProcessDPIAware", [], wintypes.BOOL)
_bind(_USER32, "GetSystemMetrics", [ctypes.c_int], ctypes.c_int)
_bind(_USER32, "GetCursorPos", [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL)
_bind(_USER32, "MonitorFromPoint", [wintypes.POINT, wintypes.DWORD], wintypes.HMONITOR)
_bind(_USER32, "GetDC", [wintypes.HWND], wintypes.HDC)
_bind(_USER32, "ReleaseDC", [wintypes.HWND, wintypes.HDC], ctypes.c_int)
_bind(_USER32, "GetParent", [wintypes.HWND], wintypes.HWND)
_bind(_USER32, "SendMessageW", [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], LRESULT)
_bind(_USER32, "PostMessageW", [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL)
_bind(_USER32, "DefWindowProcW", [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], LRESULT)
_bind(_USER32, "CreateWindowExW", [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID], wintypes.HWND)
_bind(_USER32, "DestroyWindow", [wintypes.HWND], wintypes.BOOL)
_bind(_USER32, "SetWindowPos", [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT], wintypes.BOOL)
_bind(_USER32, "GetMessageW", [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT], wintypes.BOOL)
_bind(_USER32, "TranslateMessage", [ctypes.POINTER(wintypes.MSG)], wintypes.BOOL)
_bind(_USER32, "DispatchMessageW", [ctypes.POINTER(wintypes.MSG)], LRESULT)
_bind(_USER32, "PostQuitMessage", [ctypes.c_int], None)
_bind(_USER32, "SetForegroundWindow", [wintypes.HWND], wintypes.BOOL)
_bind(_USER32, "CreatePopupMenu", [], wintypes.HMENU)
_bind(_USER32, "AppendMenuW", [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR], wintypes.BOOL)
_bind(_USER32, "TrackPopupMenu", [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.LPVOID], wintypes.BOOL)
_bind(_USER32, "DestroyMenu", [wintypes.HMENU], wintypes.BOOL)
_bind(_USER32, "RegisterHotKey", [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT], wintypes.BOOL)
_bind(_USER32, "UnregisterHotKey", [wintypes.HWND, ctypes.c_int], wintypes.BOOL)
_bind(_USER32, "DestroyIcon", [wintypes.HICON], wintypes.BOOL)
_bind(_USER32, "OpenClipboard", [wintypes.HWND], wintypes.BOOL)
_bind(_USER32, "EmptyClipboard", [], wintypes.BOOL)
_bind(_USER32, "SetClipboardData", [wintypes.UINT, wintypes.HANDLE], wintypes.HANDLE)
_bind(_USER32, "CloseClipboard", [], wintypes.BOOL)

_bind(_GDI32, "CreateCompatibleDC", [wintypes.HDC], wintypes.HDC)
_bind(_GDI32, "CreateCompatibleBitmap", [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP)
_bind(_GDI32, "SelectObject", [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ)
_bind(_GDI32, "BitBlt", [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD], wintypes.BOOL)
_bind(_GDI32, "DeleteObject", [wintypes.HGDIOBJ], wintypes.BOOL)
_bind(_GDI32, "DeleteDC", [wintypes.HDC], wintypes.BOOL)

_bind(_SHELL32, "ExtractIconExW", [wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.HICON), wintypes.UINT], wintypes.UINT)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_ubyte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


_bind(_USER32, "RegisterClassExW", [ctypes.POINTER(WNDCLASSEXW)], wintypes.ATOM)
_bind(_USER32, "GetMonitorInfoW", [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)], wintypes.BOOL)
_bind(_GDI32, "GetDIBits", [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(BITMAPINFO), wintypes.UINT], ctypes.c_int)
_bind(_SHELL32, "Shell_NotifyIconW", [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)], wintypes.BOOL)


def _enable_dpi_awareness() -> None:
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if _USER32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _USER32.SetProcessDPIAware()
        except Exception:
            pass


def _msgbox(text: str, title: str = APP_NAME, flags: int = 0x40) -> None:
    _USER32.MessageBoxW(None, text, title, flags)


def _set_clipboard_win32(text: str) -> None:
    """使用 Win32 原生剪贴板写入 Unicode 文本（退出程序后内容仍保留，且规避 Tk 剪贴板缺陷）。"""
    opened = False
    for _ in range(5):
        if _USER32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.01)
    if not opened:
        raise OSError(ctypes.get_last_error(), "无法打开剪贴板（可能正被其他程序占用）")

    hmem = None
    try:
        if not _USER32.EmptyClipboard():
            raise OSError(ctypes.get_last_error(), "清空剪贴板失败")
        if not text:
            return
        data = (text + "\x00").encode("utf-16-le")
        hmem = _KERNEL32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            raise MemoryError("GlobalAlloc 分配剪贴板内存失败")
        ptr = _KERNEL32.GlobalLock(hmem)
        if not ptr:
            raise OSError(ctypes.get_last_error(), "GlobalLock 失败")
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            _KERNEL32.GlobalUnlock(hmem)
        if not _USER32.SetClipboardData(CF_UNICODETEXT, hmem):
            raise OSError(ctypes.get_last_error(), "SetClipboardData 失败")
        hmem = None  # 所有权已移交系统，禁止 GlobalFree
    finally:
        if hmem:
            _KERNEL32.GlobalFree(hmem)
        _USER32.CloseClipboard()


def _extract_icons() -> tuple[int, int]:
    large = (wintypes.HICON * 1)()
    small = (wintypes.HICON * 1)()
    try:
        _SHELL32.ExtractIconExW(APP_ICON_DLL, APP_ICON_INDEX, large, small, 1)
    except Exception:
        return 0, 0
    return int(large[0] or 0), int(small[0] or 0)


def _destroy_icon(handle: int) -> None:
    if handle:
        try:
            _USER32.DestroyIcon(handle)
        except Exception:
            pass


def _apply_window_icon(widget: tk.Misc, hicon_big: int, hicon_small: int) -> None:
    if not (hicon_big or hicon_small):
        return
    try:
        widget.update_idletasks()
        hwnd = _USER32.GetParent(widget.winfo_id()) or widget.winfo_id()
        if hicon_big:
            _USER32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
        if hicon_small:
            _USER32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
    except Exception:
        pass


def _get_cursor_monitor_rect() -> tuple[int, int, int, int]:
    pt = wintypes.POINT()
    _USER32.GetCursorPos(ctypes.byref(pt))
    hmon = _USER32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if _USER32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcMonitor
        return r.left, r.top, r.right, r.bottom
    return 0, 0, _USER32.GetSystemMetrics(0), _USER32.GetSystemMetrics(1)


# ── 纯标准库 GDI 抓屏并编码为 PNG ──────────────────────────────
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def capture_region_png(x: int, y: int, width: int, height: int) -> bytes:
    """使用 Win32 GDI BitBlt 抓取屏幕物理像素区域，纯 Python 编码为 PNG bytes。"""
    screen_dc = _USER32.GetDC(None)
    if not screen_dc:
        raise OSError("GetDC(None) 失败")
    mem_dc = 0
    hbmp = 0
    old_obj = 0
    try:
        mem_dc = _GDI32.CreateCompatibleDC(screen_dc)
        hbmp = _GDI32.CreateCompatibleBitmap(screen_dc, width, height)
        if not mem_dc or not hbmp:
            raise OSError("创建兼容位图失败")
        old_obj = _GDI32.SelectObject(mem_dc, hbmp)
        if not _GDI32.BitBlt(mem_dc, 0, 0, width, height, screen_dc, x, y, SRCCOPY | CAPTUREBLT):
            raise OSError(ctypes.get_last_error(), "BitBlt 抓屏失败")

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # 负值表示自顶向下扫描行
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        raw_size = width * height * 4
        bgra = (ctypes.c_ubyte * raw_size)()
        lines = _GDI32.GetDIBits(mem_dc, hbmp, 0, height, bgra, ctypes.byref(bmi), DIB_RGB_COLORS)
        if lines != height:
            raise OSError("GetDIBits 读取像素失败")
    finally:
        if old_obj and mem_dc:
            _GDI32.SelectObject(mem_dc, old_obj)
        if hbmp:
            _GDI32.DeleteObject(hbmp)
        if mem_dc:
            _GDI32.DeleteDC(mem_dc)
        _USER32.ReleaseDC(None, screen_dc)

    # 零拷贝 memoryview：BGRA → PNG filter(0) + RGB 行
    mv = memoryview(bgra).cast("B")
    stride_in = width * 4
    rgb_buf = bytearray(width * 3)
    scanlines = bytearray()
    for row in range(height):
        start = row * stride_in
        chunk = mv[start : start + stride_in]
        rgb_buf[0::3] = chunk[2::4]
        rgb_buf[1::3] = chunk[1::4]
        rgb_buf[2::3] = chunk[0::4]
        scanlines.append(0)
        scanlines.extend(rgb_buf)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    compressed = zlib.compress(bytes(scanlines), level=1)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


# ── 配置读写 ───────────────────────────────────────────────────
def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    target = path
    if not target.is_file() and path == CONFIG_PATH and LEGACY_CONFIG_PATH.is_file():
        target = LEGACY_CONFIG_PATH
    if target.is_file():
        with target.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            cfg.update(raw)
    return cfg


def save_config(cfg: dict, path: Path = CONFIG_PATH) -> None:
    """原子写入配置：先写同目录临时文件再 os.replace，避免写入中断损坏原文件。"""
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _to_int(val, default: int) -> int:
    try:
        if val in (None, ""):
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


# ── 文本处理工具 ───────────────────────────────────────────────
class _HtmlTableTextParser(HTMLParser):
    """将 HTML <table> 提取为按行排列的纯文本（自动反转义字符实体）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._cur_row: list[str] | None = None
        self._cur_cell: list[str] | None = None

    def _flush_cell(self) -> None:
        if self._cur_cell is not None:
            cell = re.sub(r"\s+", " ", "".join(self._cur_cell)).strip()
            if self._cur_row is None:
                self._cur_row = []
            if cell:
                self._cur_row.append(cell)
            self._cur_cell = None

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._cur_row:
            self.rows.append(self._cur_row)
        self._cur_row = None

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t == "tr":
            self._flush_row()
            self._cur_row = []
        elif t in ("td", "th"):
            self._flush_cell()
            self._cur_cell = []
        elif t == "br" and self._cur_cell is not None:
            self._cur_cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th"):
            self._flush_cell()
        elif t == "tr":
            self._flush_row()

    def handle_data(self, data: str) -> None:
        if self._cur_cell is not None:
            self._cur_cell.append(data)

    def get_text(self) -> str:
        self._flush_row()
        return "\n".join(" ".join(row) for row in self.rows)


def _strip_parser_markup(text: str) -> str:
    """将百度文档解析输出中的 HTML 注释/图片占位/居中容器与 <table> 转为纯文本，保留普通内容。"""
    cleaned = text
    lower = cleaned.lower()
    if "<!--" in cleaned:
        cleaned = re.sub(r"<!--.*?-->", "", cleaned, flags=re.DOTALL)
    if "<img" in lower or "![" in cleaned:
        # 剥离仅包裹 <img> 的容器标签、独立 <img> 标签与 Markdown 图片占位符
        cleaned = re.sub(
            r"<(div|center|p|span)\b[^>]*>\s*(?:<img\b[^>]*>\s*)+</\1>",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"<img\b[^>]*>", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", cleaned)
    if "<table" in cleaned.lower():
        def _replace(match: re.Match) -> str:
            parser = _HtmlTableTextParser()
            parser.feed(match.group(0))
            parser.close()
            return parser.get_text()

        cleaned = re.sub(
            r"<table\b[^>]*>.*?</table>",
            _replace,
            cleaned,
            flags=re.IGNORECASE | re.DOTALL,
        )
    # 剥离带 style 属性的居中/排版包装标签（如 <div style="text-align: center;">标题</div>）
    if "style=" in cleaned.lower():
        cleaned = re.sub(
            r"<(div|center|p)\b[^>]*\bstyle\s*=[^>]*>(.*?)</\1>",
            r"\2",
            cleaned,
            flags=re.IGNORECASE | re.DOTALL,
        )
    if cleaned != text:
        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        cleaned = cleaned.strip()
    return cleaned


def _format_parser_output(text: str, mode: str, provider: str) -> str:
    """百度飞桨/千帆的常规 OCR 模式自动剥离误判的 HTML 表格与图片占位标签；其他模式保留原始结构。"""
    if provider in ("baidu_parser", "aistudio_parser") and mode == "ocr":
        return _strip_parser_markup(text)
    return text


def strip_whitespace_and_newlines(text: str) -> str:
    """清除换行与多余空格：缝合英文断词连字符，保留英文/数字单词间单空格，移除中文及中英间空白。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    stitched = re.sub(r"([A-Za-z])-[ \t]*\n[ \t]*([a-z])", r"\1\2", normalized)
    collapsed = re.sub(r"\s+", " ", stitched).strip()
    return re.sub(
        r"(?<![\x21-\x7E]) | (?![\x21-\x7E])|(?<=[(\[]) | (?=[,.;:!?)\]])",
        "",
        collapsed,
    )


def _lcmap_zh(text: str, flags: int) -> str:
    if not text:
        return text
    size = _KERNEL32.LCMapStringW(LCID_ZH_CN, flags, text, -1, None, 0)
    if size == 0:
        raise OSError(ctypes.get_last_error(), "LCMapStringW 长度计算失败")
    buf = ctypes.create_unicode_buffer(size)
    if _KERNEL32.LCMapStringW(LCID_ZH_CN, flags, text, -1, buf, size) == 0:
        raise OSError(ctypes.get_last_error(), "LCMapStringW 转换失败")
    return buf.value


def toggle_simplified_traditional(text: str) -> tuple[str, str]:
    if not text:
        return text, ""
    simp = _lcmap_zh(text, LCMAP_SIMPLIFIED_CHINESE)
    trad = _lcmap_zh(text, LCMAP_TRADITIONAL_CHINESE)
    diff_to_simp = sum(a != b for a, b in zip(text, simp))
    diff_to_trad = sum(a != b for a, b in zip(text, trad))
    if diff_to_simp > diff_to_trad:
        return simp, "已转为简体"
    if diff_to_trad > 0:
        return trad, "已转为繁体"
    return text, "无可转换的简繁字符"


# ── OpenAI 兼容在线视觉 API 客户端 ─────────────────────────────
def build_chat_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if re.search(r"/v\d+(?:beta|alpha)?(?:/openai)?$", url):
        return f"{url}/chat/completions"
    return f"{url}/v1/chat/completions"


def is_primarily_chinese(text: str) -> bool:
    """粗略判断文本是否主要为中文（避免误跳过日文/韩文或中英混排短句）。"""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    kana_hangul = len(re.findall(r"[\u3040-\u30ff\uac00-\ud7af]", text))
    if kana_hangul >= 2:
        return False
    latin_other = len(re.findall(r"[A-Za-z\u00c0-\u024f\u0400-\u04ff\u0370-\u03ff]", text))
    total = cjk + latin_other + kana_hangul
    return total > 0 and cjk >= 2 and (cjk / total) >= 0.70


def _http_open_text(opener, req: urllib.request.Request, timeout: float, extract_err=None) -> str:
    """统一执行 HTTP 请求并读取文本，将 HTTPError 转为简洁中文异常信息。"""
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raw_err = ""
        try:
            raw_err = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        detail = extract_err(raw_err) if extract_err else raw_err[:200].strip()
        raise RuntimeError(f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code}: {e.reason}") from None


def _extract_openai_error(raw_err: str) -> str:
    try:
        err_obj = json.loads(raw_err).get("error")
        if isinstance(err_obj, dict):
            return str(err_obj.get("message") or "")
        if err_obj:
            return str(err_obj)
    except Exception:
        pass
    return raw_err[:200].strip()


def _post_openai_chat(
    base_url: str,
    api_key: str,
    payload: dict,
    timeout: int = 60,
    use_proxy: bool = True,
) -> str:
    headers = {"Content-Type": "application/json", "Connection": "close"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(
        build_chat_url(base_url),
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    opener = _make_opener(use_proxy)
    raw = _http_open_text(opener, req, timeout, _extract_openai_error)

    try:
        data = json.loads(raw)
    except Exception:
        raise ValueError(f"服务端返回非 JSON 响应：{raw[:200].strip()}") from None
    choices = data.get("choices") or []
    if not choices:
        raise ValueError(f"服务端未返回 choices：{data}")
    content = choices[0].get("message", {}).get("content")
    if isinstance(content, list):
        parts = [
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("text") is not None
        ]
        return "".join(parts).strip()
    return str(content or "").strip()


def call_vision_api(
    base_url: str,
    model: str,
    api_key: str,
    image_bytes: bytes,
    mode: str = "ocr",
    timeout: int = 60,
    use_proxy: bool = True,
    max_tokens: int = 4096,
) -> str:
    _, prompt = MODES.get(mode, MODES["ocr"])
    b64_img = base64.b64encode(image_bytes).decode("ascii")

    payload = {
        "model": model.strip(),
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64_img}"},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    return _post_openai_chat(base_url, api_key, payload, timeout=timeout, use_proxy=use_proxy)


def resolve_translate_cfg(cfg: dict) -> tuple[str, str, str, bool, bool]:
    """解析翻译接口配置（独立配置优先，三项均留空时复用 OpenAI 兼容 OCR 配置）。

    返回：(base_url, model, api_key, use_proxy, is_fallback)
    """
    t_url = str(cfg.get("trans_base_url", "")).strip()
    t_model = str(cfg.get("trans_model", "")).strip()
    t_key = str(cfg.get("trans_api_key", "")).strip()
    t_proxy = bool(cfg.get("trans_use_proxy", True))
    if t_url or t_model or t_key:
        return t_url, t_model, t_key, t_proxy, False
    return (
        str(cfg.get("api_base_url", "")).strip(),
        str(cfg.get("api_model", "")).strip(),
        get_provider_api_key(cfg, "openai"),
        get_provider_use_proxy(cfg, "openai"),
        True,
    )


def call_translate_api(
    base_url: str,
    model: str,
    api_key: str,
    text: str,
    timeout: int = 60,
    use_proxy: bool = True,
    max_tokens: int = 4096,
) -> str:
    payload = {
        "model": model.strip(),
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": TRANSLATE_SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
    }
    return _post_openai_chat(base_url, api_key, payload, timeout=timeout, use_proxy=use_proxy)


def _normalize_provider(val: str | None) -> str:
    return val if val in PROVIDERS else "openai"


def is_cfg_ready(cfg: dict) -> bool:
    provider = _normalize_provider(cfg.get("provider"))
    if provider == "baidu_parser":
        return bool(get_provider_api_key(cfg, "baidu_parser"))
    if provider == "aistudio_parser":
        model = str(cfg.get("aistudio_model", AISTUDIO_DEFAULT_MODEL)).strip()
        return bool(get_provider_api_key(cfg, "aistudio_parser") and model)
    return bool(str(cfg.get("api_base_url", "")).strip() and str(cfg.get("api_model", "")).strip())


def cfg_display_name(cfg: dict) -> str:
    provider = _normalize_provider(cfg.get("provider"))
    if provider == "baidu_parser":
        return "百度千帆 PaddleOCR-VL 1.8"
    if provider == "aistudio_parser":
        model = str(cfg.get("aistudio_model", AISTUDIO_DEFAULT_MODEL)).strip() or AISTUDIO_DEFAULT_MODEL
        return f"百度飞桨 {model}"
    return str(cfg.get("api_model", "")).strip() or "OpenAI 兼容"


def get_provider_api_key(cfg: dict, provider: str | None = None) -> str:
    """读取指定协议的独立 API Key，兼容旧版单一 api_key 字段。"""
    target = _normalize_provider(provider or cfg.get("provider"))
    if target == "aistudio_parser":
        return str(cfg.get("aistudio_api_key", "")).strip()
    if target == "baidu_parser":
        key = str(cfg.get("baidu_api_key", "")).strip()
        if key:
            return key
        legacy = str(cfg.get("api_key", "")).strip()
        return legacy if (cfg.get("provider") == "baidu_parser" or legacy.startswith("bce-v3/")) else ""
    key = str(cfg.get("openai_api_key", "")).strip()
    if key:
        return key
    legacy = str(cfg.get("api_key", "")).strip()
    return legacy if (cfg.get("provider") != "baidu_parser" and not legacy.startswith("bce-v3/")) else ""


def get_provider_use_proxy(cfg: dict, provider: str | None = None) -> bool:
    """读取指定协议的独立代理开关（默认 OpenAI 走代理、百度与 AI Studio 直连），兼容旧版 use_proxy。"""
    target = _normalize_provider(provider or cfg.get("provider"))
    field_map = {
        "openai": "openai_use_proxy",
        "baidu_parser": "baidu_use_proxy",
        "aistudio_parser": "aistudio_use_proxy",
    }
    field = field_map[target]
    if field in cfg:
        return bool(cfg[field])
    if "use_proxy" in cfg and target == _normalize_provider(cfg.get("provider")) and target != "aistudio_parser":
        return bool(cfg["use_proxy"])
    return target == "openai"


def _make_opener(use_proxy: bool):
    return (
        urllib.request.build_opener()
        if use_proxy
        else urllib.request.build_opener(urllib.request.ProxyHandler({}))
    )


def _baidu_post_form(opener, url: str, api_key: str, fields: dict[str, str], timeout: float) -> dict:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Bearer {api_key.strip()}",
            "Connection": "close",
        },
        method="POST",
    )
    raw = _http_open_text(opener, req, timeout)

    try:
        payload = json.loads(raw)
    except Exception:
        raise ValueError(f"百度接口返回非 JSON 响应：{raw[:200].strip()}") from None
    if "error_code" not in payload and payload.get("detail"):
        raise RuntimeError(f"请求参数校验失败：{payload.get('detail')}")
    if payload.get("error_code") not in (None, 0):
        raise RuntimeError(
            f"error_code={payload.get('error_code')}，{payload.get('error_msg', '')}"
        )
    return payload


def call_baidu_paddle_vl_parser(
    api_key: str,
    image_bytes: bytes,
    mode: str = "ocr",
    timeout: int = 60,
    use_proxy: bool = False,
    status_cb=None,
    is_cancelled=None,
) -> str | None:
    """调用百度千帆 PaddleOCR-VL 1.8 异步文档解析接口（提交 → 渐进轮询 → 下载 Markdown）。"""
    key = api_key.strip()
    if not key:
        raise ValueError("请先填写百度千帆 API Key（bce-v3/...）")

    opener = _make_opener(use_proxy)
    deadline = time.monotonic() + max(10, timeout)

    submit_fields = {
        "file_name": "snip.png",
        "file_data": base64.b64encode(image_bytes).decode("ascii"),
    }
    if mode == "chart":
        submit_fields["analysis_chart"] = "true"

    if is_cancelled and is_cancelled():
        return None
    if status_cb:
        status_cb("正在提交百度千帆任务...")
    submit_payload = _baidu_post_form(opener, BAIDU_PARSER_SUBMIT_URL, key, submit_fields, min(30, timeout))
    task_id = str((submit_payload.get("result") or {}).get("task_id") or "").strip()
    if not task_id:
        raise ValueError(f"提交成功但未返回 task_id：{submit_payload}")

    attempt = 0
    while True:
        if is_cancelled and is_cancelled():
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"等待百度解析结果超时（{timeout}s），task_id={task_id}")
        interval = 0.8 if attempt < 5 else 1.5
        time.sleep(min(interval, max(0.2, remaining)))
        attempt += 1

        if is_cancelled and is_cancelled():
            return None
        req_timeout = max(5.0, min(20.0, deadline - time.monotonic()))
        query_payload = _baidu_post_form(
            opener, BAIDU_PARSER_QUERY_URL, key, {"task_id": task_id}, req_timeout
        )
        res = query_payload.get("result") or {}
        status = str(res.get("status") or res.get("task_status") or "").lower()

        if status == "success":
            if is_cancelled and is_cancelled():
                return None
            md_url = str(res.get("markdown_url") or "").strip()
            if not md_url:
                raise ValueError(f"解析完成但未返回 markdown_url：{res}")
            if status_cb:
                status_cb("正在下载解析结果...")
            md_req = urllib.request.Request(md_url, headers={"Connection": "close"}, method="GET")
            try:
                with opener.open(md_req, timeout=max(5.0, min(30.0, deadline - time.monotonic()))) as md_resp:
                    return md_resp.read().decode("utf-8", errors="replace").strip()
            except urllib.error.HTTPError as e:
                raise RuntimeError(f"下载解析结果失败：HTTP {e.code} {e.reason}") from None

        if status == "failed":
            raise RuntimeError(f"百度解析失败：{res.get('task_error') or '未知错误'}")

        if status_cb:
            desc = "排队中" if status == "pending" else "解析中"
            status_cb(f"百度千帆{desc}...")


def _build_multipart_form(
    fields: dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str = "image/png",
) -> tuple[bytes, str]:
    """纯标准库构造 multipart/form-data 请求体。"""
    boundary = f"----MyOCRBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _aistudio_read_json(opener, req: urllib.request.Request, timeout: float) -> dict:
    raw = _http_open_text(opener, req, timeout)

    try:
        payload = json.loads(raw)
    except Exception:
        raise ValueError(f"百度飞桨返回非 JSON 响应：{raw[:200].strip()}") from None
    code = payload.get("code")
    if code not in (None, 0):
        raise RuntimeError(f"code={code}，{payload.get('msg') or payload.get('message') or ''}")
    return payload


def _extract_aistudio_jsonl_markdown(jsonl_text: str) -> str:
    texts: list[str] = []
    for line in jsonl_text.splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        result = item.get("result") or {}
        for res in result.get("layoutParsingResults") or []:
            md_text = ((res.get("markdown") or {}).get("text") or "").strip()
            if md_text:
                texts.append(md_text)
    return "\n\n".join(texts).strip()


def call_aistudio_paddle_vl_parser(
    api_key: str,
    image_bytes: bytes,
    model: str = AISTUDIO_DEFAULT_MODEL,
    mode: str = "ocr",
    timeout: int = 60,
    use_proxy: bool = False,
    status_cb=None,
    is_cancelled=None,
) -> str | None:
    """调用百度飞桨（AI Studio）托管 PaddleOCR-VL 异步解析接口（提交 → 渐进轮询 → 解析 JSONL/Markdown）。"""
    token = api_key.strip()
    if not token:
        raise ValueError("请先填写百度飞桨访问令牌")
    model_name = model.strip() or AISTUDIO_DEFAULT_MODEL

    opener = _make_opener(use_proxy)
    deadline = time.monotonic() + max(10, timeout)

    optional_payload = {
        "useDocOrientationClassify": False,
        "useDocUnwarping": False,
        "useChartRecognition": mode == "chart",
    }
    body, content_type = _build_multipart_form(
        {
            "model": model_name,
            "optionalPayload": json.dumps(optional_payload),
        },
        file_field="file",
        filename="snip.png",
        file_bytes=image_bytes,
        content_type="image/png",
    )

    if is_cancelled and is_cancelled():
        return None
    if status_cb:
        status_cb(f"正在提交百度飞桨 {model_name} 任务...")

    submit_req = urllib.request.Request(
        AISTUDIO_JOB_URL,
        data=body,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": content_type,
            "Connection": "close",
        },
        method="POST",
    )
    submit_payload = _aistudio_read_json(opener, submit_req, min(30, timeout))
    job_id = str((submit_payload.get("data") or {}).get("jobId") or "").strip()
    if not job_id:
        raise ValueError(f"提交成功但未返回 jobId：{submit_payload}")

    attempt = 0
    while True:
        if is_cancelled and is_cancelled():
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"等待百度飞桨解析结果超时（{timeout}s），jobId={job_id}")
        interval = 1.0 if attempt < 5 else 2.0
        time.sleep(min(interval, max(0.2, remaining)))
        attempt += 1

        if is_cancelled and is_cancelled():
            return None
        poll_req = urllib.request.Request(
            f"{AISTUDIO_JOB_URL}/{urllib.parse.quote(job_id, safe='')}",
            headers={
                "Authorization": f"bearer {token}",
                "Connection": "close",
            },
            method="GET",
        )
        poll_payload = _aistudio_read_json(
            opener, poll_req, max(5.0, min(20.0, deadline - time.monotonic()))
        )
        data = poll_payload.get("data") or {}
        state = str(data.get("state") or "").lower()

        if state == "done":
            if is_cancelled and is_cancelled():
                return None
            result_url = data.get("resultUrl") or {}
            jsonl_url = str(result_url.get("jsonUrl") or "").strip()
            md_url = str(result_url.get("markdownUrl") or "").strip()
            if not jsonl_url and not md_url:
                raise ValueError(f"解析完成但未返回结果链接：{data}")
            if status_cb:
                status_cb("正在下载百度飞桨解析结果...")
            target_url = jsonl_url or md_url
            res_req = urllib.request.Request(target_url, headers={"Connection": "close"}, method="GET")
            try:
                with opener.open(res_req, timeout=max(5.0, min(30.0, deadline - time.monotonic()))) as res_resp:
                    text_body = res_resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                raise RuntimeError(f"下载解析结果失败：HTTP {e.code} {e.reason}") from None
            if jsonl_url:
                return _extract_aistudio_jsonl_markdown(text_body)
            return text_body.strip()

        if state == "failed":
            raise RuntimeError(f"百度飞桨解析失败：{data.get('errorMsg') or '未知错误'}")

        if status_cb:
            if state == "running":
                prog = data.get("extractProgress") or {}
                total = prog.get("totalPages")
                extracted = prog.get("extractedPages")
                if total is not None and extracted is not None:
                    status_cb(f"百度飞桨解析中（{extracted}/{total}）...")
                else:
                    status_cb("百度飞桨解析中...")
            else:
                status_cb("百度飞桨排队中...")


def run_online_ocr(
    cfg: dict,
    image_bytes: bytes,
    mode: str = "ocr",
    status_cb=None,
    is_cancelled=None,
) -> str | None:
    timeout = _to_int(cfg.get("timeout"), 60)
    provider = _normalize_provider(cfg.get("provider"))
    if provider == "baidu_parser":
        return call_baidu_paddle_vl_parser(
            get_provider_api_key(cfg, "baidu_parser"),
            image_bytes,
            mode=mode,
            timeout=timeout,
            use_proxy=get_provider_use_proxy(cfg, "baidu_parser"),
            status_cb=status_cb,
            is_cancelled=is_cancelled,
        )
    if provider == "aistudio_parser":
        return call_aistudio_paddle_vl_parser(
            get_provider_api_key(cfg, "aistudio_parser"),
            image_bytes,
            model=str(cfg.get("aistudio_model", AISTUDIO_DEFAULT_MODEL)),
            mode=mode,
            timeout=timeout,
            use_proxy=get_provider_use_proxy(cfg, "aistudio_parser"),
            status_cb=status_cb,
            is_cancelled=is_cancelled,
        )
    return call_vision_api(
        cfg.get("api_base_url", ""),
        cfg.get("api_model", ""),
        get_provider_api_key(cfg, "openai"),
        image_bytes,
        mode=mode,
        timeout=timeout,
        use_proxy=get_provider_use_proxy(cfg, "openai"),
    )


# ── 单实例锁 ───────────────────────────────────────────────────
class SingleInstanceGuard:
    def __init__(self, name: str = INSTANCE_MUTEX_NAME):
        self.name = name
        self._handle = None

    def acquire(self) -> bool:
        ctypes.set_last_error(0)
        handle = _KERNEL32.CreateMutexW(None, False, self.name)
        err = ctypes.get_last_error()
        if not handle:
            return True
        self._handle = handle
        if err == ERROR_ALREADY_EXISTS:
            self.release()
            return False
        return True

    def release(self) -> None:
        if self._handle:
            try:
                _KERNEL32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


# ── Win32 托盘 + 全局快捷键后台消息泵 ──────────────────────────
class Win32TrayThread:
    def __init__(self, event_queue: "queue.Queue[tuple]", hicon_small: int, get_mode):
        self.event_queue = event_queue
        self.hicon_small = hicon_small
        self.get_mode = get_mode
        self.hwnd = 0
        self.hotkey_ok = False
        self._ready = threading.Event()
        self._balloon_queue: "queue.Queue[tuple[str, str, int]]" = queue.Queue()
        self._tip = f"{APP_NAME}（{HOTKEY_LABEL}）"
        self._wndproc_ref = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> bool:
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self.hotkey_ok

    def notify(self, title: str, message: str, icon_flag: int = NIIF_INFO) -> None:
        self._balloon_queue.put((title, message, icon_flag))
        if self.hwnd:
            _USER32.PostMessageW(self.hwnd, WM_SHOW_BALLOON, 0, 0)

    def set_tip(self, tip: str) -> None:
        self._tip = tip[:127]
        if self.hwnd:
            _USER32.PostMessageW(self.hwnd, WM_UPDATE_TIP, 0, 0)

    def stop(self) -> None:
        if self.hwnd:
            _USER32.PostMessageW(self.hwnd, WM_TRAY_QUIT, 0, 0)
        self._thread.join(timeout=2.0)

    def _show_menu(self, hwnd: int) -> None:
        menu = _USER32.CreatePopupMenu()
        mode_menu = _USER32.CreatePopupMenu()
        mode_attached = False
        try:
            active_mode = self.get_mode()
            for idx, key in enumerate(MODE_KEYS):
                flags = MF_STRING | (MF_CHECKED if key == active_mode else 0)
                _USER32.AppendMenuW(mode_menu, flags, ID_MODE_BASE + idx, MODES[key][0])

            _USER32.AppendMenuW(menu, MF_STRING, ID_SNIP, "截屏识别")
            _USER32.AppendMenuW(menu, MF_STRING, ID_SHOW, "显示窗口")
            if _USER32.AppendMenuW(menu, MF_POPUP, mode_menu, "默认模式"):
                mode_attached = True
            _USER32.AppendMenuW(menu, MF_STRING, ID_SETTINGS, "API 设置")
            _USER32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _USER32.AppendMenuW(menu, MF_STRING, ID_EXIT, "退出")

            pt = wintypes.POINT()
            _USER32.GetCursorPos(ctypes.byref(pt))
            _USER32.SetForegroundWindow(hwnd)
            cmd = _USER32.TrackPopupMenu(
                menu,
                TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            _USER32.PostMessageW(hwnd, WM_NULL, 0, 0)
            self._handle_cmd(int(cmd))
        finally:
            # 挂载为子菜单后所有权归父菜单 menu，仅在挂载失败时单独释放 mode_menu
            if not mode_attached and mode_menu:
                _USER32.DestroyMenu(mode_menu)
            if menu:
                _USER32.DestroyMenu(menu)

    def _handle_cmd(self, cmd: int) -> None:
        if cmd == ID_SNIP:
            self.event_queue.put(("snip",))
        elif cmd == ID_SHOW:
            self.event_queue.put(("show",))
        elif cmd == ID_SETTINGS:
            self.event_queue.put(("settings",))
        elif cmd == ID_EXIT:
            self.event_queue.put(("exit",))
        elif ID_MODE_BASE <= cmd < ID_MODE_BASE + len(MODE_KEYS):
            self.event_queue.put(("mode", MODE_KEYS[cmd - ID_MODE_BASE]))

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            if lparam == WM_LBUTTONDBLCLK:
                self.event_queue.put(("show",))
            elif lparam == WM_RBUTTONUP:
                self._show_menu(hwnd)
            return 0
        if msg == WM_HOTKEY and wparam == HOTKEY_ID:
            self.event_queue.put(("snip",))
            return 0
        if msg == WM_TRIGGER_SNIP:
            self.event_queue.put(("snip",))
            return 0
        if msg == WM_SHOW_BALLOON:
            try:
                while True:
                    title, message, flag = self._balloon_queue.get_nowait()
                    nid = NOTIFYICONDATAW()
                    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                    nid.hWnd = hwnd
                    nid.uID = 1
                    nid.uFlags = NIF_INFO
                    nid.szInfoTitle = title[:63]
                    nid.szInfo = message[:255]
                    nid.dwInfoFlags = flag
                    _SHELL32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            except queue.Empty:
                pass
            return 0
        if msg == WM_UPDATE_TIP:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_TIP
            nid.szTip = self._tip[:127]
            _SHELL32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            return 0
        if msg == WM_TRAY_QUIT:
            # 在窗口销毁前移除热键与托盘图标，避免 hwnd 失效后残留幽灵图标
            self._cleanup_tray(hwnd)
            _USER32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._cleanup_tray(hwnd)
            _USER32.PostQuitMessage(0)
            return 0
        return _USER32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _cleanup_tray(self, hwnd: int) -> None:
        if getattr(self, "_cleaned", False):
            return
        self._cleaned = True
        if self.hotkey_ok:
            try:
                _USER32.UnregisterHotKey(hwnd, HOTKEY_ID)
            except Exception:
                pass
            self.hotkey_ok = False
        try:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            _SHELL32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass

    def _run(self) -> None:
        self._cleaned = False
        hinst = _KERNEL32.GetModuleHandleW(None)
        class_name = TRAY_WINDOW_CLASS
        self._wndproc_ref = WNDPROC(self._wndproc)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        _USER32.RegisterClassExW(ctypes.byref(wc))

        hwnd = _USER32.CreateWindowExW(0, class_name, APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
        self.hwnd = hwnd

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self.hicon_small
        nid.szTip = self._tip[:127]
        _SHELL32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        self.hotkey_ok = bool(_USER32.RegisterHotKey(hwnd, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, HOTKEY_VK))
        self._ready.set()

        msg = wintypes.MSG()
        while _USER32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _USER32.TranslateMessage(ctypes.byref(msg))
            _USER32.DispatchMessageW(ctypes.byref(msg))

        self.hwnd = 0


# ── Tkinter 界面 ───────────────────────────────────────────────
class SnipOverlay:
    """半透明全屏遮罩框选（松手关闭遮罩后立即用 GDI 抓取清晰原图）。"""

    def __init__(self, root: tk.Tk, on_captured, on_closed):
        self.root = root
        self.on_captured = on_captured
        self.on_closed = on_closed

        left, top, right, bottom = _get_cursor_monitor_rect()
        self.left, self.top = left, top
        self.width, self.height = right - left, bottom - top

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.30)
        self.win.configure(bg="black", cursor="crosshair")
        # 先以 +0+0 创建再由 Win32 SetWindowPos 精确放置，规避副屏负坐标触发 TclError
        self.win.geometry(f"{self.width}x{self.height}+0+0")
        self.win.update_idletasks()
        hwnd = _USER32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        _USER32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            self.left,
            self.top,
            self.width,
            self.height,
            SWP_SHOWWINDOW | SWP_NOACTIVATE,
        )

        self.canvas = tk.Canvas(
            self.win,
            bg="black",
            highlightthickness=0,
            cursor="crosshair",
        )
        self.canvas.pack(fill="both", expand=True)

        self.origin: tuple[int, int] | None = None
        self.rect_id: int | None = None
        self._closed = False
        self._destroyed = False

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda _e: self.cancel())
        self.win.bind("<Escape>", lambda _e: self.cancel())
        self.win.focus_force()

    def _on_press(self, event) -> None:
        self.origin = (event.x, event.y)
        if self.rect_id is not None:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="#00AEFF", width=2
        )

    def _on_drag(self, event) -> None:
        if self.origin is not None and self.rect_id is not None:
            self.canvas.coords(self.rect_id, self.origin[0], self.origin[1], event.x, event.y)

    def _on_release(self, event) -> None:
        if self.origin is None or self._closed:
            return
        x1, y1 = self.origin
        x2, y2 = event.x, event.y
        lx = max(0, min(x1, x2))
        ly = max(0, min(y1, y2))
        rx = min(self.width, max(x1, x2))
        by = min(self.height, max(y1, y2))
        self.origin = None
        if rx - lx < 5 or by - ly < 5:
            self._destroy()
            return
        # 先置位 _closed 再 withdraw/update，防止 60ms 窗口内按 Esc 触发二次回调与误抓屏
        self._closed = True
        self.win.withdraw()
        self.root.update()
        time.sleep(0.06)
        self._destroy()
        self.on_captured(self.left + lx, self.top + ly, rx - lx, by - ly)

    def cancel(self) -> None:
        if not self._closed:
            self._destroy()

    def _destroy(self) -> None:
        if self._destroyed:
            return
        self._closed = True
        self._destroyed = True
        try:
            self.win.destroy()
        except Exception:
            pass
        self.on_closed()


class ApiSettingsDialog:
    def __init__(self, root: tk.Tk, current_cfg: dict, icons: tuple[int, int], on_saved, on_closed):
        self.original_cfg = dict(current_cfg)
        self.on_saved = on_saved
        self.on_closed = on_closed

        self.win = tk.Toplevel(root)
        self.win.title(f"{APP_NAME} - API 设置")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        _apply_window_icon(self.win, icons[0], icons[1])

        outer = ttk.Frame(self.win, padding=12)
        outer.pack(fill="both", expand=True)

        group = ttk.LabelFrame(outer, text="在线 OCR 接口配置", padding=10)
        group.pack(fill="x")
        group.columnconfigure(1, weight=1)

        ttk.Label(group, text="接口协议：").grid(row=0, column=0, sticky="w", pady=4)
        prov_frame = ttk.Frame(group)
        prov_frame.grid(row=0, column=1, sticky="w", pady=4)
        init_provider = _normalize_provider(current_cfg.get("provider"))
        self._keys = {
            "openai": get_provider_api_key(current_cfg, "openai"),
            "baidu_parser": get_provider_api_key(current_cfg, "baidu_parser"),
            "aistudio_parser": get_provider_api_key(current_cfg, "aistudio_parser"),
        }
        self._proxies = {
            "openai": get_provider_use_proxy(current_cfg, "openai"),
            "baidu_parser": get_provider_use_proxy(current_cfg, "baidu_parser"),
            "aistudio_parser": get_provider_use_proxy(current_cfg, "aistudio_parser"),
        }
        self._models = {
            "openai": str(current_cfg.get("api_model", "")),
            "aistudio_parser": str(current_cfg.get("aistudio_model", AISTUDIO_DEFAULT_MODEL)).strip() or AISTUDIO_DEFAULT_MODEL,
        }
        self._active_provider = init_provider
        self.provider_var = tk.StringVar(value=init_provider)
        ttk.Radiobutton(
            prov_frame,
            text="OpenAI 兼容",
            value="openai",
            variable=self.provider_var,
            command=self._sync_provider_ui,
        ).pack(side="left", padx=(0, 10))
        ttk.Radiobutton(
            prov_frame,
            text="百度飞桨",
            value="aistudio_parser",
            variable=self.provider_var,
            command=self._sync_provider_ui,
        ).pack(side="left", padx=(0, 10))
        ttk.Radiobutton(
            prov_frame,
            text="百度千帆",
            value="baidu_parser",
            variable=self.provider_var,
            command=self._sync_provider_ui,
        ).pack(side="left")

        self.url_label = ttk.Label(group, text="接口地址：")
        self.url_label.grid(row=1, column=0, sticky="w", pady=4)
        self.url_var = tk.StringVar(value=str(current_cfg.get("api_base_url", "")))
        self.url_entry = ttk.Entry(group, textvariable=self.url_var)
        self.url_entry.grid(row=1, column=1, sticky="ew", pady=4)

        self.model_label = ttk.Label(group, text="模型名称：")
        self.model_label.grid(row=2, column=0, sticky="w", pady=4)
        self.model_var = tk.StringVar(value=self._models.get(init_provider, ""))
        self.model_entry = ttk.Entry(group, textvariable=self.model_var)
        self.model_entry.grid(row=2, column=1, sticky="ew", pady=4)

        self.key_label = ttk.Label(group, text="API Key：")
        self.key_label.grid(row=3, column=0, sticky="w", pady=4)
        key_frame = ttk.Frame(group)
        key_frame.grid(row=3, column=1, sticky="ew", pady=4)
        key_frame.columnconfigure(0, weight=1)
        self.key_var = tk.StringVar(value=self._keys[init_provider])
        self.key_entry = ttk.Entry(key_frame, textvariable=self.key_var, show="*")
        self.key_entry.grid(row=0, column=0, sticky="ew")
        self._show_key = False
        self.toggle_btn = ttk.Button(key_frame, text="显示", width=6, command=self._toggle_key)
        self.toggle_btn.grid(row=0, column=1, padx=(6, 0))

        ttk.Label(group, text="请求超时：").grid(row=4, column=0, sticky="w", pady=4)
        timeout_frame = ttk.Frame(group)
        timeout_frame.grid(row=4, column=1, sticky="w", pady=4)
        self.timeout_var = tk.StringVar(value=str(_to_int(current_cfg.get("timeout"), 60)))
        ttk.Spinbox(timeout_frame, from_=5, to=600, width=10, textvariable=self.timeout_var).pack(side="left")
        ttk.Label(timeout_frame, text=" 秒").pack(side="left")

        ttk.Label(group, text="网络选项：").grid(row=5, column=0, sticky="w", pady=4)
        self.proxy_var = tk.BooleanVar(value=self._proxies[init_provider])
        ttk.Checkbutton(group, text="允许走系统代理", variable=self.proxy_var).grid(row=5, column=1, sticky="w", pady=4)

        trans_group = ttk.LabelFrame(outer, text="外文翻译接口（OpenAI 兼容，留空复用上方 OpenAI 配置）", padding=10)
        trans_group.pack(fill="x", pady=(10, 0))
        trans_group.columnconfigure(1, weight=1)

        ttk.Label(trans_group, text="接口地址：").grid(row=0, column=0, sticky="w", pady=3)
        self.trans_url_var = tk.StringVar(value=str(current_cfg.get("trans_base_url", "")))
        ttk.Entry(trans_group, textvariable=self.trans_url_var).grid(row=0, column=1, sticky="ew", pady=3)

        ttk.Label(trans_group, text="模型名称：").grid(row=1, column=0, sticky="w", pady=3)
        self.trans_model_var = tk.StringVar(value=str(current_cfg.get("trans_model", "")))
        ttk.Entry(trans_group, textvariable=self.trans_model_var).grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(trans_group, text="API Key：").grid(row=2, column=0, sticky="w", pady=3)
        tkey_frame = ttk.Frame(trans_group)
        tkey_frame.grid(row=2, column=1, sticky="ew", pady=3)
        tkey_frame.columnconfigure(0, weight=1)
        self.trans_key_var = tk.StringVar(value=str(current_cfg.get("trans_api_key", "")))
        self.trans_key_entry = ttk.Entry(tkey_frame, textvariable=self.trans_key_var, show="*")
        self.trans_key_entry.grid(row=0, column=0, sticky="ew")
        self._show_trans_key = False
        self.trans_toggle_btn = ttk.Button(tkey_frame, text="显示", width=6, command=self._toggle_trans_key)
        self.trans_toggle_btn.grid(row=0, column=1, padx=(6, 0))

        ttk.Label(trans_group, text="网络选项：").grid(row=3, column=0, sticky="w", pady=3)
        self.trans_proxy_var = tk.BooleanVar(value=bool(current_cfg.get("trans_use_proxy", True)))
        ttk.Checkbutton(trans_group, text="允许走系统代理", variable=self.trans_proxy_var).grid(row=3, column=1, sticky="w", pady=3)

        self.hint_label = ttk.Label(outer, foreground="#666666", wraplength=520)
        self.hint_label.pack(fill="x", pady=(8, 6))

        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(4, 0))
        ttk.Button(btn_row, text="取消", width=9, command=self.close).pack(side="right")
        save_btn = ttk.Button(btn_row, text="保存", width=9, command=self._on_save)
        save_btn.pack(side="right", padx=(0, 8))
        self.win.bind("<Return>", lambda _e: self._on_save())
        self.win.bind("<Escape>", lambda _e: self.close())
        self._sync_provider_ui()
        self.win.lift()
        self.win.focus_force()

    def _sync_provider_ui(self) -> None:
        new_provider = _normalize_provider(self.provider_var.get())
        if new_provider != self._active_provider:
            # 切换协议时分别保存/切换各自的 API Key、代理开关与模型名，避免互相覆盖
            self._keys[self._active_provider] = self.key_var.get().strip()
            self._proxies[self._active_provider] = bool(self.proxy_var.get())
            if self._active_provider in self._models:
                self._models[self._active_provider] = self.model_var.get().strip()
            self._active_provider = new_provider
            self.key_var.set(self._keys.get(new_provider, ""))
            self.proxy_var.set(self._proxies.get(new_provider, new_provider == "openai"))
            if new_provider in self._models:
                self.model_var.set(self._models[new_provider])

        if new_provider == "baidu_parser":
            self.url_label.grid_remove()
            self.url_entry.grid_remove()
            self.model_label.grid_remove()
            self.model_entry.grid_remove()
            self.key_label.configure(text="API Key：")
            self.hint_label.configure(
                text=(
                    f"说明：使用百度千帆异步 PaddleOCR-VL 1.8 解析接口（仅需 bce-v3/... API Key，建议取消勾选代理）；"
                    f"各协议凭证独立保存于 {CONFIG_PATH.name}，快捷键 {HOTKEY_LABEL}。"
                )
            )
        elif new_provider == "aistudio_parser":
            self.url_label.grid_remove()
            self.url_entry.grid_remove()
            self.model_label.grid()
            self.model_entry.grid()
            self.key_label.configure(text="访问令牌：")
            self.hint_label.configure(
                text=(
                    f"说明：使用百度飞桨托管接口（{AISTUDIO_JOB_URL}），填写访问令牌（建议取消勾选代理）；"
                    f"各协议凭证独立保存于 {CONFIG_PATH.name}，快捷键 {HOTKEY_LABEL}。"
                )
            )
        else:
            self.url_label.grid()
            self.url_entry.grid()
            self.model_label.grid()
            self.model_entry.grid()
            self.key_label.configure(text="API Key：")
            self.hint_label.configure(
                text=f"说明：各协议凭证独立明文保存在同目录 {CONFIG_PATH.name}；快捷键 {HOTKEY_LABEL}。"
            )
        # 按实际 DPI 缩放后的内容需求动态设置尺寸与最小尺寸，避免底部按钮被裁切
        self.win.update_idletasks()
        req_w = self.win.winfo_reqwidth()
        req_h = self.win.winfo_reqheight()
        self.win.minsize(max(520, req_w), req_h)
        self.win.geometry(f"{max(580, req_w + 24)}x{req_h + 12}")

    def _toggle_key(self) -> None:
        self._show_key = not self._show_key
        self.key_entry.configure(show="" if self._show_key else "*")
        self.toggle_btn.configure(text="隐藏" if self._show_key else "显示")

    def _toggle_trans_key(self) -> None:
        self._show_trans_key = not self._show_trans_key
        self.trans_key_entry.configure(show="" if self._show_trans_key else "*")
        self.trans_toggle_btn.configure(text="隐藏" if self._show_trans_key else "显示")

    def _on_save(self) -> None:
        provider = _normalize_provider(self.provider_var.get())
        self._keys[self._active_provider] = self.key_var.get().strip()
        self._proxies[self._active_provider] = bool(self.proxy_var.get())
        if self._active_provider in self._models:
            self._models[self._active_provider] = self.model_var.get().strip()
        url = self.url_var.get().strip()
        openai_model = self._models["openai"].strip()
        aistudio_model = self._models["aistudio_parser"].strip() or AISTUDIO_DEFAULT_MODEL
        api_key = self._keys.get(provider, "")
        trans_url = self.trans_url_var.get().strip()
        trans_model = self.trans_model_var.get().strip()
        trans_key = self.trans_key_var.get().strip()
        trans_proxy = bool(self.trans_proxy_var.get())

        if provider == "baidu_parser":
            if not api_key:
                messagebox.showwarning("参数校验失败", "请填写百度千帆 API Key（bce-v3/...）。", parent=self.win)
                return
        elif provider == "aistudio_parser":
            if not api_key:
                messagebox.showwarning("参数校验失败", "请填写百度飞桨访问令牌。", parent=self.win)
                return
        else:
            if not url or not (url.startswith("http://") or url.startswith("https://")):
                messagebox.showwarning("参数校验失败", "请输入有效的接口地址（以 http:// 或 https:// 开头）。", parent=self.win)
                return
            if not openai_model:
                messagebox.showwarning("参数校验失败", "模型名称不能为空。", parent=self.win)
                return

        if trans_url or trans_model or trans_key:
            if not trans_url or not (trans_url.startswith("http://") or trans_url.startswith("https://")):
                messagebox.showwarning("参数校验失败", "请输入有效的翻译接口地址（以 http:// 或 https:// 开头），或三项全部留空。", parent=self.win)
                return
            if not trans_model:
                messagebox.showwarning("参数校验失败", "请填写翻译模型名称，或将翻译三项全部留空。", parent=self.win)
                return

        timeout = max(5, min(600, _to_int(self.timeout_var.get(), 60)))

        cfg = dict(self.original_cfg)
        cfg.pop("api_key", None)
        cfg.pop("use_proxy", None)
        cfg.update(
            {
                "provider": provider,
                "api_base_url": url,
                "api_model": openai_model,
                "aistudio_model": aistudio_model,
                "openai_api_key": self._keys["openai"],
                "baidu_api_key": self._keys["baidu_parser"],
                "aistudio_api_key": self._keys["aistudio_parser"],
                "openai_use_proxy": self._proxies["openai"],
                "baidu_use_proxy": self._proxies["baidu_parser"],
                "aistudio_use_proxy": self._proxies["aistudio_parser"],
                "trans_base_url": trans_url,
                "trans_model": trans_model,
                "trans_api_key": trans_key,
                "trans_use_proxy": trans_proxy,
                "timeout": timeout,
            }
        )
        try:
            save_config(cfg)
        except Exception as e:
            messagebox.showerror("保存失败", f"无法写入配置文件：\n{e}", parent=self.win)
            return
        self.on_saved(cfg)
        self.close()

    def focus(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def close(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass
        self.on_closed()


class ResultWindow:
    def __init__(self, root: tk.Tk, event_queue: "queue.Queue[tuple]", get_cfg, icons: tuple[int, int]):
        self.root = root
        self.event_queue = event_queue
        self._get_cfg = get_cfg
        self.last_image: bytes | None = None
        self._parser_cache: tuple[str, str, bytes, bool, str] | None = None  # (provider, model_key, img_bytes, with_chart, text)
        self._active_mode: str | None = None
        self._request_id = 0
        self._trans_req_id = 0
        self._translating = False
        self._translate_pair: tuple[str, str] | None = None  # (source_text, translated_text)
        self._trans_cache: tuple[tuple[str, str], str, str] | None = None  # ((url, model), src_text, translated_text)
        self._mode_buttons: dict[str, tk.Button] = {}

        self.win = tk.Toplevel(root)
        self.refresh_title()
        self.win.attributes("-topmost", True)
        self.win.minsize(440, 300)
        self.win.geometry("580x410")
        self.win.configure(bg="#F3F3F3")
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        self.win.bind("<Escape>", lambda _e: self.hide())
        self.win.withdraw()
        _apply_window_icon(self.win, icons[0], icons[1])

        container = tk.Frame(self.win, bg="#F3F3F3", padx=10, pady=10)
        container.pack(fill="both", expand=True)
        container.rowconfigure(1, weight=1)
        container.columnconfigure(0, weight=1)

        # 顶部 4 等宽模式按钮
        mode_bar = tk.Frame(container, bg="#F3F3F3")
        mode_bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        for i, key in enumerate(MODE_KEYS):
            mode_bar.columnconfigure(i, weight=1, uniform="top")
            btn = tk.Button(
                mode_bar,
                text=MODES[key][0],
                relief="solid",
                bd=1,
                font=("Microsoft YaHei UI", 9),
                cursor="hand2",
                pady=4,
                command=lambda m=key: self.recognize(self.last_image, m),
            )
            btn.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 4 if i < 3 else 0))
            self._mode_buttons[key] = btn
        self._style_mode_buttons(None)

        # 中部编辑框
        editor_frame = tk.Frame(container, bg="#CCCCCC", bd=1, relief="solid")
        editor_frame.grid(row=1, column=0, sticky="nsew")
        editor_frame.rowconfigure(0, weight=1)
        editor_frame.columnconfigure(0, weight=1)

        self.editor = tk.Text(
            editor_frame,
            wrap="word",
            font=("Microsoft YaHei UI", 10),
            relief="flat",
            bd=0,
            padx=6,
            pady=6,
            undo=True,
        )
        scroll = ttk.Scrollbar(editor_frame, orient="vertical", command=self.editor.yview)
        self.editor.configure(yscrollcommand=scroll.set)
        self.editor.bind("<<Modified>>", self._on_editor_modified)
        self.editor.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        # 底部 4 等宽快捷按钮（与顶部 4 模式按钮对齐）
        tool_bar = tk.Frame(container, bg="#F3F3F3")
        tool_bar.grid(row=2, column=0, sticky="ew", pady=(8, 6))
        actions = [
            ("清除格式", self.clear_formatting),
            ("繁简互转", self.toggle_zh_script),
            ("外文翻译", self.translate_text),
            ("复制全文", self.copy_text),
        ]
        self._translate_btn: tk.Button | None = None
        for i, (label, cmd) in enumerate(actions):
            tool_bar.columnconfigure(i, weight=1, uniform="bot")
            btn = tk.Button(
                tool_bar,
                text=label,
                bg="#FFFFFF",
                fg="#1F1F1F",
                activebackground="#E8E8E8",
                relief="solid",
                bd=1,
                font=("Microsoft YaHei UI", 9),
                cursor="hand2",
                pady=4,
                command=cmd,
            )
            btn.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 4 if i < 3 else 0))
            if label == "外文翻译":
                self._translate_btn = btn

        # 底行：左自动复制，右状态提示
        bottom = tk.Frame(container, bg="#F3F3F3")
        bottom.grid(row=3, column=0, sticky="ew")
        self.auto_copy_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            bottom,
            text="识别后自动复制",
            variable=self.auto_copy_var,
            bg="#F3F3F3",
            activebackground="#F3F3F3",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left")

        self.status_label = tk.Label(bottom, text="就绪", bg="#F3F3F3", fg="#666666", font=("Microsoft YaHei UI", 9))
        self.status_label.pack(side="right")

    def _style_mode_buttons(self, active: str | None) -> None:
        for key, btn in self._mode_buttons.items():
            if active is not None and key == active:
                btn.configure(bg="#E5F3FF", fg="#004E8C", activebackground="#CCE8FF", highlightbackground="#0078D4")
            else:
                btn.configure(bg="#FFFFFF", fg="#1F1F1F", activebackground="#E8E8E8")

    def _set_status(self, text: str, is_error: bool = False) -> None:
        self.status_label.configure(text=text, fg="#C62828" if is_error else "#666666")

    def refresh_title(self) -> None:
        cfg = self._get_cfg()
        if is_cfg_ready(cfg):
            self.win.title(f"{APP_NAME} - {cfg_display_name(cfg)}")
        else:
            self.win.title(f"{APP_NAME} - 未配置")

    def _get_text(self) -> str:
        return self.editor.get("1.0", "end-1c")

    def _set_text(self, text: str) -> None:
        self.editor.delete("1.0", "end")
        if text:
            self.editor.insert("1.0", text)

    def _set_clipboard(self, text: str) -> bool:
        try:
            _set_clipboard_win32(text)
            return True
        except Exception as e:
            self._set_status(f"复制剪贴板失败：{e}", is_error=True)
            return False

    def is_visible(self) -> bool:
        try:
            return self.win.state() != "withdrawn"
        except Exception:
            return False

    def show(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def hide(self) -> None:
        self.win.withdraw()

    def set_topmost(self, enabled: bool) -> None:
        self.win.attributes("-topmost", enabled)

    def _on_editor_modified(self, _event=None) -> None:
        if not self.editor.edit_modified():
            return
        self.editor.edit_modified(False)
        if self._translate_pair is not None and not self._translating:
            if self._get_text() != self._translate_pair[1]:
                self._translate_pair = None
                if self._translate_btn is not None:
                    self._translate_btn.configure(text="外文翻译")

    def _reset_translate_state(self, clear_cache: bool = True) -> None:
        self._trans_req_id += 1
        self._translating = False
        self._translate_pair = None
        if clear_cache:
            self._trans_cache = None
        if self._translate_btn is not None:
            self._translate_btn.configure(text="外文翻译", state="normal")

    def recognize(self, img_bytes: bytes | None, mode: str = "ocr") -> None:
        if not img_bytes:
            self._style_mode_buttons(self._active_mode)
            self._set_status(f"暂无截图，请先按 {HOTKEY_LABEL} 框选区域")
            return
        cfg = self._get_cfg()
        if not is_cfg_ready(cfg):
            self._style_mode_buttons(self._active_mode)
            self._set_status("请先在托盘「API 设置」中完善接口配置", is_error=True)
            self.show()
            return
        if mode not in MODES:
            mode = "ocr"

        provider = _normalize_provider(cfg.get("provider"))
        is_async_parser = provider in ("baidu_parser", "aistudio_parser")
        model_key = (
            (str(cfg.get("aistudio_model", AISTUDIO_DEFAULT_MODEL)).strip() or AISTUDIO_DEFAULT_MODEL)
            if provider == "aistudio_parser"
            else "paddle-vl-parser"
        )
        want_chart = mode == "chart"
        if is_async_parser and self._parser_cache is not None:
            cached_prov, cached_model, cached_img, cached_chart, cached_text = self._parser_cache
            if (
                cached_prov == provider
                and cached_model == model_key
                and img_bytes is cached_img
                and (not want_chart or cached_chart)
            ):
                # 递增 _request_id 立即作废在途请求，防止旧异步返回后覆写当前复用结果
                self._request_id += 1
                self._reset_translate_state()
                self._active_mode = mode
                self._style_mode_buttons(mode)
                display_text = _format_parser_output(cached_text, mode, provider)
                self._set_text(display_text)
                self.editor.edit_reset()
                msg = (
                    "未识别到文字（仅含图片/图标）"
                    if (cached_text.strip() and not display_text)
                    else "已复用当前解析结果（避免重复提交）"
                )
                self._set_status(msg)
                if self.auto_copy_var.get() and display_text:
                    self._set_clipboard(display_text)
                self.show()
                return

        if img_bytes is not self.last_image or not is_async_parser or (
            self._parser_cache is not None and self._parser_cache[:2] != (provider, model_key)
        ):
            self._parser_cache = None

        self.last_image = img_bytes
        self._active_mode = mode
        self._request_id += 1
        self._reset_translate_state()
        req_id = self._request_id
        self._style_mode_buttons(mode)
        self._set_status(f"正在使用 [{MODES[mode][0]}] 模式识别...")
        self._set_text("")
        self.show()

        def worker() -> None:
            t0 = time.monotonic()
            try:
                text = run_online_ocr(
                    cfg,
                    img_bytes,
                    mode=mode,
                    status_cb=lambda msg: self.event_queue.put(("ocr_status", req_id, msg)),
                    is_cancelled=lambda: req_id != self._request_id,
                )
                if text is None:
                    return
                # 缓存条目随事件回传主线程写入，避免子线程与主线程竞态覆写
                cache_entry = (provider, model_key, img_bytes, want_chart, text) if is_async_parser else None
                self.event_queue.put(("ocr_ok", req_id, text, time.monotonic() - t0, cache_entry))
            except Exception as e:
                self.event_queue.put(("ocr_err", req_id, str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def on_ocr_status(self, req_id: int, msg: str) -> None:
        if req_id != self._request_id:
            return
        self._set_status(msg)

    def on_ocr_ok(self, req_id: int, text: str, elapsed: float, parser_cache_entry=None) -> None:
        if req_id != self._request_id:
            return
        if parser_cache_entry is not None:
            self._parser_cache = parser_cache_entry
        provider = parser_cache_entry[0] if parser_cache_entry is not None else "openai"
        display_text = _format_parser_output(text, self._active_mode or "ocr", provider)
        if text.strip() and not display_text:
            self._set_status(f"未识别到文字（仅含图片/图标，{elapsed:.2f}s）")
        else:
            self._set_status(f"识别完成（{elapsed:.2f}s）")
        self._set_text(display_text)
        self.editor.edit_reset()
        if self.auto_copy_var.get() and display_text:
            self._set_clipboard(display_text)

    def on_ocr_err(self, req_id: int, err: str) -> None:
        if req_id != self._request_id:
            return
        self._set_status(f"识别失败：{err}", is_error=True)

    def clear_formatting(self) -> None:
        text = self._get_text()
        if not text:
            return
        self._reset_translate_state()
        updated = strip_whitespace_and_newlines(text)
        self._set_text(updated)
        self._set_status("已清除格式")
        if self.auto_copy_var.get() and updated:
            self._set_clipboard(updated)

    def toggle_zh_script(self) -> None:
        text = self._get_text()
        if not text:
            return
        try:
            updated, msg = toggle_simplified_traditional(text)
        except Exception as e:
            self._set_status(f"处理失败：{e}", is_error=True)
            return
        self._set_status(msg)
        if updated != text:
            self._reset_translate_state()
            self._set_text(updated)
            if self.auto_copy_var.get():
                self._set_clipboard(updated)

    def translate_text(self) -> None:
        if self._translating:
            return
        text = self._get_text()
        if not text.strip():
            return
        # 若当前正是上次翻译结果，点击「恢复原文」一键切回（保留译文缓存）
        if self._translate_pair is not None and text == self._translate_pair[1]:
            src_text = self._translate_pair[0]
            self._reset_translate_state(clear_cache=False)
            self.editor.edit_separator()
            self._set_text(src_text)
            self.editor.edit_modified(False)
            self._set_status("已恢复原文")
            if self.auto_copy_var.get() and src_text:
                self._set_clipboard(src_text)
            return

        if is_primarily_chinese(text):
            self._reset_translate_state()
            self._set_status("当前内容主要为中文，无需翻译")
            return

        cfg = self._get_cfg()
        t_url, t_model, t_key, t_proxy, is_fallback = resolve_translate_cfg(cfg)
        if not t_url or not t_model:
            tip = (
                "请先在「API 设置」中配置翻译接口或 OpenAI 兼容接口"
                if is_fallback
                else "请完整填写翻译接口地址与模型名称"
            )
            self._set_status(tip, is_error=True)
            return

        cfg_key = (build_chat_url(t_url), t_model)
        if self._trans_cache is not None:
            cached_key, cached_src, cached_trans = self._trans_cache
            if cached_key == cfg_key and text == cached_src:
                self._trans_req_id += 1
                self.editor.edit_separator()
                self._set_text(cached_trans)
                self._translate_pair = (cached_src, cached_trans)
                self.editor.edit_modified(False)
                if self._translate_btn is not None:
                    self._translate_btn.configure(text="恢复原文", state="normal")
                self._set_status("已复用当前译文（避免重复提交）")
                if self.auto_copy_var.get() and cached_trans:
                    self._set_clipboard(cached_trans)
                return

        timeout = _to_int(cfg.get("timeout"), 60)
        self._trans_req_id += 1
        req_id = self._trans_req_id
        self._translating = True
        self._translate_pair = None
        if self._translate_btn is not None:
            self._translate_btn.configure(text="翻译中...", state="disabled")
        self._set_status("正在翻译为简体中文...")

        def worker() -> None:
            t0 = time.monotonic()
            try:
                translated = call_translate_api(
                    t_url, t_model, t_key, text, timeout=timeout, use_proxy=t_proxy
                )
                self.event_queue.put(("trans_ok", req_id, text, translated, time.monotonic() - t0, cfg_key))
            except Exception as e:
                self.event_queue.put(("trans_err", req_id, str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def on_trans_ok(self, req_id: int, src_text: str, translated: str, elapsed: float, cfg_key=None) -> None:
        if req_id != self._trans_req_id:
            return
        if self._get_text() != src_text:
            self._reset_translate_state()
            self._set_status("文本已变动，已放弃本次译文")
            return
        if not translated:
            self._reset_translate_state()
            self._set_status("翻译失败：服务端返回空内容", is_error=True)
            return
        self._translating = False
        self.editor.edit_separator()
        self._set_text(translated)
        self._translate_pair = (src_text, translated)
        self.editor.edit_modified(False)
        if cfg_key is not None:
            self._trans_cache = (cfg_key, src_text, translated)
        if self._translate_btn is not None:
            self._translate_btn.configure(text="恢复原文", state="normal")
        self._set_status(f"翻译完成（{elapsed:.2f}s）")
        if self.auto_copy_var.get():
            self._set_clipboard(translated)

    def on_trans_err(self, req_id: int, err: str) -> None:
        if req_id != self._trans_req_id:
            return
        self._reset_translate_state()
        self._set_status(f"翻译失败：{err}", is_error=True)

    def copy_text(self) -> None:
        text = self._get_text()
        if not text:
            self._set_status("无内容可复制")
            return
        if self._set_clipboard(text):
            self._set_status("已复制全文")


# ── 主程序 ─────────────────────────────────────────────────────
def main() -> int:
    _enable_dpi_awareness()

    guard = SingleInstanceGuard()
    if not guard.acquire():
        _msgbox(f"{APP_NAME} 已在运行中。\n请查看系统托盘图标，或按 {HOTKEY_LABEL} 开始截屏。")
        return 0

    try:
        cfg_data = load_config()
    except Exception as e:
        _msgbox(f"无法读取 {CONFIG_PATH}：\n{e}", f"{APP_NAME} 配置错误", 0x10)
        guard.release()
        return 1

    root = tk.Tk()
    root.withdraw()

    hicon_big, hicon_small = _extract_icons()
    icons = (hicon_big, hicon_small)
    event_queue: "queue.Queue[tuple]" = queue.Queue()
    state = {
        "cfg": cfg_data,
        "mode": "ocr",
        "overlay": None,
        "settings": None,
        "exiting": False,
    }

    result_win = ResultWindow(root, event_queue, lambda: state["cfg"], icons)
    tray = Win32TrayThread(event_queue, hicon_small or hicon_big, lambda: state["mode"])

    def sync_backend_label() -> None:
        result_win.refresh_title()
        cfg = state["cfg"]
        if is_cfg_ready(cfg):
            tray.set_tip(f"{APP_NAME} · {cfg_display_name(cfg)}（{HOTKEY_LABEL}）")
        else:
            tray.set_tip(f"{APP_NAME} · 未配置（{HOTKEY_LABEL}）")

    sync_backend_label()
    hotkey_ok = tray.start()

    def open_settings() -> None:
        if state["settings"] is not None:
            state["settings"].focus()
            return
        if result_win.is_visible():
            result_win.set_topmost(False)

        def on_saved(new_cfg: dict) -> None:
            state["cfg"] = new_cfg
            sync_backend_label()
            tray.notify(APP_NAME, f"已保存，使用：{cfg_display_name(new_cfg)}", NIIF_INFO)

        def on_closed() -> None:
            state["settings"] = None
            if state["exiting"]:
                return
            result_win.set_topmost(True)
            if result_win.is_visible():
                result_win.show()

        state["settings"] = ApiSettingsDialog(root, state["cfg"], icons, on_saved, on_closed)

    def start_snip() -> None:
        if state["overlay"] is not None:
            return
        if not is_cfg_ready(state["cfg"]):
            tray.notify(APP_NAME, "请先完善 API 设置", NIIF_WARNING)
            open_settings()
            return

        def on_captured(x: int, y: int, w: int, h: int) -> None:
            try:
                png = capture_region_png(x, y, w, h)
            except Exception as e:
                result_win._set_status(f"截屏失败：{e}", is_error=True)
                result_win.show()
                return
            result_win.recognize(png, state["mode"])

        state["overlay"] = SnipOverlay(
            root,
            on_captured,
            lambda: state.__setitem__("overlay", None),
        )

    def shutdown() -> None:
        if state["exiting"]:
            return
        state["exiting"] = True
        if state["overlay"] is not None:
            state["overlay"].cancel()
        if state["settings"] is not None:
            state["settings"].close()
        tray.stop()
        _destroy_icon(hicon_big)
        _destroy_icon(hicon_small)
        guard.release()
        root.quit()
        root.destroy()

    def pump_events() -> None:
        try:
            while True:
                evt = event_queue.get_nowait()
                kind = evt[0]
                if kind == "snip":
                    start_snip()
                elif kind == "show":
                    result_win.show()
                elif kind == "settings":
                    open_settings()
                elif kind == "mode":
                    state["mode"] = evt[1]
                elif kind == "ocr_status":
                    result_win.on_ocr_status(evt[1], evt[2])
                elif kind == "ocr_ok":
                    result_win.on_ocr_ok(evt[1], evt[2], evt[3], evt[4] if len(evt) > 4 else None)
                elif kind == "ocr_err":
                    result_win.on_ocr_err(evt[1], evt[2])
                elif kind == "trans_ok":
                    result_win.on_trans_ok(
                        evt[1], evt[2], evt[3], evt[4], evt[5] if len(evt) > 5 else None
                    )
                elif kind == "trans_err":
                    result_win.on_trans_err(evt[1], evt[2])
                elif kind == "exit":
                    shutdown()
                    return
        except queue.Empty:
            pass
        if not state["exiting"]:
            root.after(40, pump_events)

    if not hotkey_ok:
        tray.notify("快捷键冲突", f"{HOTKEY_LABEL} 已被其他软件占用", NIIF_WARNING)

    if not is_cfg_ready(state["cfg"]):
        tray.notify(APP_NAME, "首次使用请先配置在线 API 参数", NIIF_INFO)
        root.after(150, open_settings)
    else:
        tray.notify(APP_NAME, f"已就绪（{cfg_display_name(state['cfg'])}），按 {HOTKEY_LABEL} 开始识别", NIIF_INFO)

    root.after(40, pump_events)
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        _msgbox(traceback.format_exc(), f"{APP_NAME} 启动失败", 0x10)
        sys.exit(1)
