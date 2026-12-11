"""Windows Win32 API helpers via `ctypes` (safe no-ops on macOS/Linux)."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import sys

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

# Win32 Extended Window Style constants
GWL_EXSTYLE = -20
WS_EX_DLGMODALFRAME = 0x00000001
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

# SetWindowPos flags
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

# SetWindowDisplayAffinity constants (Win10 2004+ / Win11)
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

D2R_WINDOW_TITLES = (
    "Diablo II: Resurrected",
    "暗黑破壞神 II：獄火重生",
    "暗黑破壞神II：獄火重生",
    "暗黑破壞神 II: 獄火重生",
    "暗黑破坏神II：重制版",
    "暗黑破坏神 II：重制版",
    "暗黑破坏神II: 重制版",
)
D2R_WINDOW_CLASSES = ("OsWindow",)
D2R_TITLE_KEYWORDS = ("diablo", "暗黑", "디아블로", "ディアブロ")


def apply_overlay_win32_styles(hwnd: int, exclude_from_capture: bool = True) -> None:
    """Apply click-through, non-activating, topmost extended styles to a Win32 HWND.

    Guarantees that showing/updating the PySide6 overlay NEVER steals focus from
    Diablo II: Resurrected, NEVER interrupts controller input, NEVER intercepts
    mouse clicks, and (on Win10 2004+/Win11) is invisible to screenshots.
    """
    if not IS_WINDOWS or not hwnd:
        return

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        is_64bit = ctypes.sizeof(ctypes.c_void_p) == 8

        if is_64bit and hasattr(user32, "GetWindowLongPtrW"):
            get_window_long = user32.GetWindowLongPtrW
            set_window_long = user32.SetWindowLongPtrW
            long_ptr_t = ctypes.c_ssize_t
        else:
            get_window_long = user32.GetWindowLongW
            set_window_long = user32.SetWindowLongW
            long_ptr_t = ctypes.c_long

        get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_window_long.restype = long_ptr_t

        set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, long_ptr_t]
        set_window_long.restype = long_ptr_t

        ex_style = get_window_long(hwnd, GWL_EXSTYLE)
        target_bits = (
            WS_EX_LAYERED
            | WS_EX_TRANSPARENT
            | WS_EX_NOACTIVATE
            | WS_EX_TOPMOST
            | WS_EX_TOOLWINDOW
        )
        new_style = ex_style | target_bits
        if new_style != ex_style:
            set_window_long(hwnd, GWL_EXSTYLE, new_style)

        # Commit frame/style updates and reinforce TOPMOST without activating.
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.SetWindowPos(
            hwnd,
            wintypes.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )

        # Exclude overlay from future BitBlt / DXGI Desktop Duplication screenshots
        # so re-triggering while the card is visible never captures our own card.
        if exclude_from_capture and hasattr(user32, "SetWindowDisplayAffinity"):
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)

    except Exception as exc:
        logger.warning("Failed to apply Win32 extended styles to HWND %s: %s", hwnd, exc)


@dataclass(slots=True, frozen=True)
class D2RWindowState:
    """Snapshot of D2R client window geometry, minimization, and foreground focus state."""

    platform_supported: bool
    window_found: bool
    is_minimized: bool
    is_foreground_or_own: bool
    fg_hwnd_nonzero: bool
    client_rect: tuple[int, int, int, int] | None


def query_d2r_window_state() -> D2RWindowState:
    """Query D2R HWND existence, minimized state, foreground focus, and client rect independently of ammo data."""
    if not IS_WINDOWS:
        return D2RWindowState(
            platform_supported=False,
            window_found=True,
            is_minimized=False,
            is_foreground_or_own=True,
            fg_hwnd_nonzero=True,
            client_rect=None,
        )

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        target_hwnd: int | None = None
        for cls_name in D2R_WINDOW_CLASSES:
            for title in D2R_WINDOW_TITLES:
                hwnd = user32.FindWindowW(cls_name, title)
                if hwnd:
                    target_hwnd = int(hwnd)
                    break
            if target_hwnd:
                break

        if not target_hwnd:
            for title in D2R_WINDOW_TITLES:
                hwnd = user32.FindWindowW(None, title)
                if hwnd:
                    target_hwnd = int(hwnd)
                    break

        # Locale-independent User32 fallback for Blizzard Prism Engine ("OsWindow")
        if not target_hwnd and hasattr(user32, "GetWindowTextW"):
            user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetWindowTextW.restype = ctypes.c_int
            for cls_name in D2R_WINDOW_CLASSES:
                hwnd = user32.FindWindowW(cls_name, None)
                if hwnd:
                    title_buf = ctypes.create_unicode_buffer(256)
                    user32.GetWindowTextW(hwnd, title_buf, 256)
                    t_low = title_buf.value.lower()
                    if any(kw in t_low for kw in D2R_TITLE_KEYWORDS):
                        target_hwnd = int(hwnd)
                        break

        if not target_hwnd:
            return D2RWindowState(
                platform_supported=True,
                window_found=False,
                is_minimized=False,
                is_foreground_or_own=False,
                fg_hwnd_nonzero=True,
                client_rect=None,
            )

        is_visible = bool(user32.IsWindowVisible(wintypes.HWND(target_hwnd)))
        is_minimized = (not is_visible) or bool(user32.IsIconic(wintypes.HWND(target_hwnd)))

        fg_hwnd_raw = user32.GetForegroundWindow()
        fg_hwnd = int(fg_hwnd_raw) if fg_hwnd_raw else 0
        fg_nonzero = fg_hwnd != 0
        is_fg_or_own = False
        if fg_hwnd:
            if fg_hwnd == target_hwnd:
                is_fg_or_own = True
            else:
                d2r_pid = wintypes.DWORD(0)
                fg_pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(wintypes.HWND(target_hwnd), ctypes.byref(d2r_pid))
                user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), ctypes.byref(fg_pid))
                if int(fg_pid.value) in {int(d2r_pid.value), os.getpid()} and int(fg_pid.value) != 0:
                    is_fg_or_own = True

        if is_minimized:
            return D2RWindowState(
                platform_supported=True,
                window_found=True,
                is_minimized=True,
                is_foreground_or_own=is_fg_or_own,
                fg_hwnd_nonzero=fg_nonzero,
                client_rect=None,
            )

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        client_rect = RECT()
        top_left = POINT(0, 0)
        rect_tuple: tuple[int, int, int, int] | None = None
        if user32.GetClientRect(wintypes.HWND(target_hwnd), ctypes.byref(client_rect)) and user32.ClientToScreen(
            wintypes.HWND(target_hwnd), ctypes.byref(top_left)
        ):
            width = int(client_rect.right - client_rect.left)
            height = int(client_rect.bottom - client_rect.top)
            if width >= 320 and height >= 240:
                rect_tuple = (int(top_left.x), int(top_left.y), width, height)

        return D2RWindowState(
            platform_supported=True,
            window_found=True,
            is_minimized=False,
            is_foreground_or_own=is_fg_or_own,
            fg_hwnd_nonzero=fg_nonzero,
            client_rect=rect_tuple,
        )
    except Exception as exc:
        logger.debug("D2R window state query skipped: %s", exc)
        return D2RWindowState(
            platform_supported=False,
            window_found=True,
            is_minimized=False,
            is_foreground_or_own=True,
            fg_hwnd_nonzero=True,
            client_rect=None,
        )


def find_d2r_client_rect() -> tuple[int, int, int, int] | None:
    """Locate visible, non-minimized D2R window client area `(left, top, width, height)` in physical pixels."""
    if not IS_WINDOWS:
        return None

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL

        target_hwnd: int | None = None

        # Fast path: Blizzard Prism Engine class ("OsWindow") + known titles
        for cls_name in D2R_WINDOW_CLASSES:
            for title in D2R_WINDOW_TITLES:
                hwnd = user32.FindWindowW(cls_name, title)
                if hwnd and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
                    target_hwnd = int(hwnd)
                    break
            if target_hwnd:
                break

        # Fallback path: title-only search
        if not target_hwnd:
            for title in D2R_WINDOW_TITLES:
                hwnd = user32.FindWindowW(None, title)
                if hwnd and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
                    target_hwnd = int(hwnd)
                    break

        if not target_hwnd:
            return None

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        client_rect = RECT()
        top_left = POINT(0, 0)
        if not user32.GetClientRect(wintypes.HWND(target_hwnd), ctypes.byref(client_rect)):
            return None
        if not user32.ClientToScreen(wintypes.HWND(target_hwnd), ctypes.byref(top_left)):
            return None

        width = int(client_rect.right - client_rect.left)
        height = int(client_rect.bottom - client_rect.top)
        if width < 320 or height < 240:
            return None

        return (int(top_left.x), int(top_left.y), width, height)
    except Exception as exc:
        logger.debug("D2R window rect lookup skipped: %s", exc)
        return None
