"""Win32 side of the overlay window: styles, focus, opacity and global shortcuts.

Documented window styles and RegisterHotKey only: no hooks, no injection, and nothing done to the game's process.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

# Win32 Extended Window Styles
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

# Layered window attributes
LWA_ALPHA = 0x00000002

# DWM attributes (Windows 11 rounded corners)
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DEFAULT = 0
DWMWCP_ROUND = 2

# SetWindowPos constants
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

# ShowWindow commands
SW_SHOWNOACTIVATE = 4

# Messages & return values
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1
WM_HOTKEY = 0x0312

# RegisterHotKey modifiers
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_SPECIAL_VK: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PGUP": 0x21,
    "PAGEUP": 0x21,
    "PGDN": 0x22,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "OEM_3": 0xC0,
    "`": 0xC0,
}
for _i in range(1, 25):
    _SPECIAL_VK[f"F{_i}"] = 0x6F + _i


def is_windows() -> bool:
    return sys.platform == "win32"


if is_windows():
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _LONG_PTR = ctypes.c_ssize_t

    _GetWindowLongPtr = getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW)
    _GetWindowLongPtr.argtypes = (wintypes.HWND, ctypes.c_int)
    _GetWindowLongPtr.restype = _LONG_PTR

    _SetWindowLongPtr = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
    _SetWindowLongPtr.argtypes = (wintypes.HWND, ctypes.c_int, _LONG_PTR)
    _SetWindowLongPtr.restype = _LONG_PTR

    _user32.SetWindowPos.argtypes = (
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    )
    _user32.SetWindowPos.restype = wintypes.BOOL

    _user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.ShowWindow.restype = wintypes.BOOL

    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND

    _user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    _user32.SetForegroundWindow.restype = wintypes.BOOL

    _user32.IsWindow.argtypes = (wintypes.HWND,)
    _user32.IsWindow.restype = wintypes.BOOL

    _user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    _user32.IsWindowVisible.restype = wintypes.BOOL

    _user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = (_WNDENUMPROC, wintypes.LPARAM)
    _user32.EnumWindows.restype = wintypes.BOOL

    _user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
    _user32.RegisterHotKey.restype = wintypes.BOOL

    _user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.UnregisterHotKey.restype = wintypes.BOOL

    _user32.SetLayeredWindowAttributes.argtypes = (
        wintypes.HWND,
        wintypes.COLORREF,
        wintypes.BYTE,
        wintypes.DWORD,
    )
    _user32.SetLayeredWindowAttributes.restype = wintypes.BOOL

    try:
        _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        _dwmapi.DwmSetWindowAttribute.argtypes = (
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except OSError:  # pragma: no cover
        _dwmapi = None

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GetCurrentProcess.argtypes = ()
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.SetPriorityClass.restype = wintypes.BOOL
else:
    _user32 = None  # pragma: no cover
    _dwmapi = None
    _kernel32 = None


NORMAL_PRIORITY_CLASS = 0x00000020
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def set_self_below_normal_priority(enabled: bool) -> bool:
    """Lower (or restore) ONLY this overlay process priority — never touches LMU."""
    if not is_windows() or _kernel32 is None:
        return False
    prio = BELOW_NORMAL_PRIORITY_CLASS if enabled else NORMAL_PRIORITY_CLASS
    return bool(_kernel32.SetPriorityClass(_kernel32.GetCurrentProcess(), prio))


def get_ex_style(hwnd: int) -> int:
    if not is_windows() or not hwnd:
        return 0
    return int(_GetWindowLongPtr(wintypes.HWND(hwnd), GWL_EXSTYLE))


def set_layered_alpha(hwnd: int, opacity_0_1: float) -> bool:
    """Set uniform hardware window alpha via ``SetLayeredWindowAttributes``."""
    if not is_windows() or not hwnd:
        return False
    alpha = max(0, min(255, int(round(float(opacity_0_1) * 255.0))))
    return bool(_user32.SetLayeredWindowAttributes(wintypes.HWND(hwnd), 0, alpha, LWA_ALPHA))


def set_dwm_rounded_corners(hwnd: int, rounded: bool = True) -> bool:
    """Ask Windows 11 DWM to round (or restore) window corners without per-pixel layered bitmaps."""
    if not is_windows() or not hwnd or _dwmapi is None:
        return False
    pref = ctypes.c_int(DWMWCP_ROUND if rounded else DWMWCP_DEFAULT)
    hr = _dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(pref),
        ctypes.sizeof(pref),
    )
    return int(hr) == 0


def apply_overlay_styles(hwnd: int, *, click_through: bool) -> int:
    """Set the extended styles in place, without recreating the window; returns the resulting style.

    Driving: clicks go through and the window can never take the focus. Editing: it takes clicks.
    """
    if not is_windows() or not hwnd:
        return 0
    h = wintypes.HWND(hwnd)
    ex = int(_GetWindowLongPtr(h, GWL_EXSTYLE)) | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TOPMOST
    if click_through:
        ex |= WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
    else:
        ex &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
    _SetWindowLongPtr(h, GWL_EXSTYLE, ex)
    _user32.SetWindowPos(h, wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0,
                         SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED)
    return int(_GetWindowLongPtr(h, GWL_EXSTYLE))


def show_without_activating(hwnd: int) -> None:
    """Reveal the window without stealing foreground focus."""
    if not is_windows() or not hwnd:
        return
    h = wintypes.HWND(hwnd)
    _user32.ShowWindow(h, SW_SHOWNOACTIVATE)
    _user32.SetWindowPos(h, wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def ensure_topmost_if_needed(hwnd: int) -> bool:
    """Re-assert HWND_TOPMOST without activation ONLY if the flag was lost."""
    if not is_windows() or not hwnd:
        return False
    ex = get_ex_style(hwnd)
    if ex & WS_EX_TOPMOST:
        return False
    _user32.SetWindowPos(
        wintypes.HWND(hwnd),
        wintypes.HWND(HWND_TOPMOST),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )
    return True


def get_foreground_hwnd() -> int:
    if not is_windows():
        return 0
    return int(_user32.GetForegroundWindow() or 0)


def get_hwnd_pid(hwnd: int) -> int:
    if not is_windows() or not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def restore_foreground_hwnd(hwnd: int) -> bool:
    """Restore foreground focus to ``hwnd`` if it is still a valid window."""
    if not is_windows() or not hwnd:
        return False
    h = wintypes.HWND(hwnd)
    if not _user32.IsWindow(h):
        return False
    return bool(_user32.SetForegroundWindow(h))


def let_others_take_focus() -> None:
    """Windows lets Stintoryx's main window come to the front only if the focused process (this one) allows it."""
    if is_windows():
        _user32.AllowSetForegroundWindow(wintypes.DWORD(0xFFFFFFFF))       # ASFW_ANY


def find_window_by_process_names(names: tuple[str, ...]) -> int:
    """Find the first visible top-level HWND belonging to any process name in ``names``."""
    if not is_windows() or not names:
        return 0
    targets = {n.lower() for n in names}
    try:
        import psutil

        matching_pids: set[int] = set()
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pname = (proc.info["name"] or "").lower()
                if pname in targets:
                    matching_pids.add(int(proc.info["pid"]))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if not matching_pids:
            return 0
    except Exception:
        return 0

    found: list[int] = []

    def _enum_cb(hwnd, _lparam) -> bool:
        if not hwnd or not _user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) in matching_pids:
            found.append(int(hwnd))
            return False
        return True

    cb = _WNDENUMPROC(_enum_cb)
    _user32.EnumWindows(cb, 0)
    return found[0] if found else 0


def read_msg_id(message) -> int:
    """Extract Win32 ``MSG.message`` from Qt's ``nativeEvent`` message pointer."""
    if not is_windows() or message is None:
        return 0
    try:
        addr = int(message)
        msg = wintypes.MSG.from_address(addr)
        return int(msg.message)
    except Exception:
        return 0


def parse_hotkey(spec: str) -> tuple[int, int] | None:
    """Parse strings like ``'Ctrl+Alt+O'`` into ``(win32_mods, vk_code)``."""
    if not isinstance(spec, str) or not spec.strip():
        return None
    parts = [p.strip().upper() for p in spec.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    vk: int | None = None
    for part in parts:
        if part in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif part == "ALT":
            mods |= MOD_ALT
        elif part == "SHIFT":
            mods |= MOD_SHIFT
        elif part in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        elif vk is None:
            if part in _SPECIAL_VK:
                vk = _SPECIAL_VK[part]
            elif len(part) == 1 and ("A" <= part <= "Z" or "0" <= part <= "9"):
                vk = ord(part)
            else:
                return None
        else:
            return None
    if vk is None or not (mods & ~MOD_SHIFT or 0x70 <= vk <= 0x87):   # or no program could type that letter
        return None
    return (mods | MOD_NOREPEAT), vk


class _HotkeyNativeFilter(QAbstractNativeEventFilter):
    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        if not is_windows():
            return False, 0
        try:
            if bytes(event_type) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                return False, 0
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self._callback(int(msg.wParam))
                return True, 0
        except Exception:
            pass
        return False, 0


class GlobalHotkeyManager(QObject):
    """Hook-free global hotkey manager backed by Win32 ``RegisterHotKey``."""

    triggered = Signal(int)

    def __init__(self, app) -> None:
        super().__init__(app)
        self._registered: dict[int, str] = {}
        self._filter = _HotkeyNativeFilter(self._on_hotkey)
        app.installNativeEventFilter(self._filter)

    def _on_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id in self._registered:
            self.triggered.emit(hotkey_id)

    def register(self, hotkey_id: int, spec: str) -> str:
        """'ok', 'invalid' or 'in_use' (another program already has it)."""
        self.unregister(hotkey_id)
        parsed = parse_hotkey(spec)
        if parsed is None:
            return 'invalid'
        if not is_windows() or not _user32.RegisterHotKey(None, int(hotkey_id), *parsed):
            return 'in_use'
        self._registered[int(hotkey_id)] = spec
        return 'ok'

    def unregister(self, hotkey_id: int) -> None:
        hid = int(hotkey_id)
        if hid in self._registered:
            if is_windows():
                _user32.UnregisterHotKey(None, hid)
            self._registered.pop(hid, None)

    def unregister_all(self) -> None:
        for hid in list(self._registered):
            self.unregister(hid)
