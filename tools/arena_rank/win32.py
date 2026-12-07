# -*- coding: utf-8 -*-
"""Win32 窗口操作：定位窗口、客户区坐标点击、截图、取光标位置。

全部用 ctypes + 标准库实现，不引入额外依赖；只支持 Windows。
坐标约定：所有 x/y 都是**客户区坐标**（窗口内容左上角为 0,0），
与截图里的像素位置一一对应，不受窗口在屏幕上的位置影响。
"""
import ctypes
import ctypes.wintypes as wt
import os
import struct
import time

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_MOVE = 0x0001
INPUT_MOUSE = 0
SW_RESTORE = 9
VK_ESCAPE = 0x1B

DEFAULT_GAME_TITLES = ("My奥奇传说Pro", "Air奥奇传说", "My奥奇")
IGNORED_WINDOW_CLASSES = frozenset({"Aoqi.Dialog", "Aoqi.BossKeyDialog", "Aoqi.BattleCompletion"})
PREFERRED_WINDOW_CLASSES = frozenset({"Aoqi.RustHost"})


def _title_matches(title, pattern):
    if not title or not pattern:
        return False
    if pattern.lower() in title.lower():
        return True
    compact_pattern = "".join(pattern.split()).lower()
    return bool(compact_pattern) and compact_pattern in "".join(title.split()).lower()


class Win32Error(Exception):
    pass


def enable_dpi_awareness():
    """让本进程按物理像素取坐标（否则 125%/150% 缩放下坐标会漂）。"""
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def list_windows(title_part=""):
    """枚举可见顶层窗口，返回 [(hwnd, 标题, 类名)]；title_part 为空返回全部。"""
    result = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
        if title_part and not _title_matches(title, title_part):
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        result.append((hwnd, title, cls.value))
        return True

    user32.EnumWindows(_callback, 0)
    return result


def _rank_window_candidate(item):
    """为候选窗口排序：游戏标准尺寸（960x560 / 960x600）优先，其次大窗口、宿主类与短标题。"""
    hwnd, title = item[0], item[1]
    cls = item[2] if len(item) >= 3 else ""
    try:
        width, height = client_size(hwnd)
    except Win32Error:
        width, height = 0, 0
    is_game_size = (width, height) in ((960, 560), (960, 600))
    is_large = width >= 900 and height >= 500
    is_preferred_class = cls in PREFERRED_WINDOW_CLASSES
    return (0 if is_game_size else 1, 0 if is_large else 1,
            0 if is_preferred_class else 1, len(title))


def find_window(title_part=None):
    """按标题子串找窗口，返回 hwnd；找不到抛 Win32Error。title_part 缺省自动识别 My/Air 奥奇窗口。"""
    title_parts = (title_part,) if title_part else default_game_titles()
    for part in title_parts:
        matches = [
            item for item in list_windows(part)
            if item[1] and (len(item) < 3 or item[2] not in IGNORED_WINDOW_CLASSES)
        ]
        if matches:
            matches.sort(key=_rank_window_candidate)
            return matches[0][0]
    wanted = " / ".join(repr(p) for p in title_parts)
    raise Win32Error("没有找到标题包含 %s 的可见窗口；当前窗口：%s"
                     % (wanted, "、".join(t or "<无标题>" for _h, t, _c in list_windows())))


def window_title(hwnd):
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def window_class(hwnd):
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    return cls.value


def window_rect(hwnd):
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise Win32Error("GetWindowRect 失败")
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def client_size(hwnd):
    rect = wt.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        raise Win32Error("GetClientRect 失败")
    return rect.right - rect.left, rect.bottom - rect.top


def client_to_screen(hwnd, x, y):
    point = wt.POINT(int(x), int(y))
    if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
        raise Win32Error("ClientToScreen 失败")
    return point.x, point.y


def cursor_client_pos(hwnd):
    point = wt.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise Win32Error("GetCursorPos 失败")
    if not user32.ScreenToClient(hwnd, ctypes.byref(point)):
        raise Win32Error("ScreenToClient 失败")
    return point.x, point.y


def is_foreground(hwnd):
    return user32.GetForegroundWindow() == hwnd


def force_foreground(hwnd):
    """更强制地把窗口切到前台（AttachThreadInput + ALT 键技巧），返回是否成功。"""
    kernel32 = ctypes.windll.kernel32
    current_tid = kernel32.GetCurrentThreadId()
    foreground = user32.GetForegroundWindow()
    foreground_tid = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached = []
    for thread_id in (foreground_tid, target_tid):
        if thread_id and thread_id != current_tid:
            if user32.AttachThreadInput(current_tid, thread_id, True):
                attached.append(thread_id)
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    for thread_id in attached:
        user32.AttachThreadInput(current_tid, thread_id, False)
    time.sleep(0.2)
    return user32.GetForegroundWindow() == hwnd


def set_topmost(hwnd, topmost=True):
    """把窗口设为置顶/取消置顶（不抢焦点，避免被其它窗口遮挡）。"""
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    user32.SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST,
                        0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    return True


def focus_window(hwnd):
    """把窗口带到前台；返回是否成功（前台锁可能让 SetForegroundWindow 失败）。"""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)
    if not is_foreground(hwnd):
        # 常见兜底：先点一下标题栏区域再取前台
        user32.BringWindowToTop(hwnd)
        time.sleep(0.1)
    return is_foreground(hwnd)



def is_minimized(hwnd):
    """窗口是否被最小化（最小化时 CEF/Flash 会停止处理输入，点击会落空）。"""
    return bool(user32.IsIconic(hwnd))

def get_async_key_state(vk):
    return user32.GetAsyncKeyState(vk) & 0x8000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", INPUT_UNION)]


def _send_mouse(flags, sx, sy):
    """按屏幕绝对坐标发送鼠标事件。"""
    # 多显示器：用虚拟桌面范围归一化到 0..65535
    vx = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)
    vw = user32.GetSystemMetrics(78)
    vh = user32.GetSystemMetrics(79)
    if vw <= 0 or vh <= 0:
        vw, vh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    nx = int(round((sx - vx) * 65535.0 / max(vw - 1, 1)))
    ny = int(round((sy - vy) * 65535.0 / max(vh - 1, 1)))
    event = INPUT()
    event.type = INPUT_MOUSE
    event.mi = MOUSEINPUT(nx, ny, 0, flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE, 0, None)
    user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))


def click_client(hwnd, x, y, settle=0.05):
    """在窗口客户区坐标 (x, y) 处点一下左键。"""
    sx, sy = client_to_screen(hwnd, x, y)
    if not is_foreground(hwnd) and not focus_window(hwnd) and not force_foreground(hwnd):
        raise Win32Error("无法把游戏窗口切到前台（可能被其他窗口/系统弹窗挡住）")
    _send_mouse(MOUSEEVENTF_MOVE, sx, sy)
    time.sleep(settle)
    _send_mouse(MOUSEEVENTF_LEFTDOWN, sx, sy)
    time.sleep(0.02)
    _send_mouse(MOUSEEVENTF_LEFTUP, sx, sy)
    time.sleep(settle)


def move_cursor_client(hwnd, x, y):
    sx, sy = client_to_screen(hwnd, x, y)
    _send_mouse(MOUSEEVENTF_MOVE, sx, sy)


def screenshot(hwnd, path):
    """截取窗口在屏幕上的可见区域，写成 BMP（不依赖 PIL）。

    先试 PrintWindow（不被遮挡也能截），失败或全黑时退回屏幕 BitBlt。
    """
    width, height = client_size(hwnd)
    if width <= 0 or height <= 0:
        raise Win32Error("窗口客户区尺寸异常：%dx%d" % (width, height))
    bits = _capture_bmp_bits(hwnd, width, height)
    _write_bmp(path, width, height, bits)
    return path


def _capture_screen_rect_bits(left, top, width, height):
    screen_dc = user32.GetDC(None)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        ok = gdi32.BitBlt(mem_dc, 0, 0, width, height, screen_dc, int(left), int(top), SRCCOPY)
        if not ok:
            raise Win32Error("BitBlt 截图失败")
        # biHeight 传负值，让 GetDIBits 直接给自上而下（top-down）的行
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0,
                             width * height * 4, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(width * height * 4)
        if not gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf, header, DIB_RGB_COLORS):
            raise Win32Error("GetDIBits 失败")
        return buf.raw
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)


def capture_window_bits(hwnd):
    """通过屏幕 BitBlt 截取整窗矩形，返回 (width, height, bgra_bytes)（PrintWindow 黑屏时的兜底）。"""
    left, top, width, height = window_rect(hwnd)
    if width <= 0 or height <= 0:
        raise Win32Error("窗口尺寸异常：%dx%d" % (width, height))
    return width, height, _capture_screen_rect_bits(left, top, width, height)


def _capture_bmp_bits(hwnd, width, height):
    ox, oy = client_to_screen(hwnd, 0, 0)
    return _capture_screen_rect_bits(ox, oy, width, height)


def _write_bmp(path, width, height, bits):
    """写 32 位 BMP（BGRA，自上而下：biHeight 为负）。"""
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, len(bits), 0, 0, 0, 0)
    size = 14 + len(header) + len(bits)
    file_header = struct.pack("<2sIHHI", b"BM", size, 0, 0, 54)
    with open(path, "wb") as stream:
        stream.write(file_header)
        stream.write(header)
        stream.write(bits)


def wait_key(vk, message, timeout=60.0, poll=0.05):
    """等一个按键（边沿触发）；超时返回 False。"""
    start = time.time()
    while time.time() - start < timeout:
        if get_async_key_state(vk):
            while get_async_key_state(vk):
                time.sleep(0.03)
            return True
        time.sleep(poll)
    return False


def default_game_titles():
    """按优先级返回默认游戏窗口标题关键字列表（可用 AOQI_WINDOW_TITLE 覆盖）。"""
    env_title = os.environ.get("AOQI_WINDOW_TITLE", "").strip()
    if env_title:
        return (env_title,)
    return DEFAULT_GAME_TITLES


def default_game_title():
    return os.environ.get("AOQI_WINDOW_TITLE", "My奥奇传说Pro")
