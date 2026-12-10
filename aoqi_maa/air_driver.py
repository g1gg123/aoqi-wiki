# -*- coding: utf-8 -*-
"""Air奥奇纯后台底库：窗口发现/自愈、双后端截屏、后台点击、WM_CHAR 输码。

红线（见 docs/superpowers/specs/2026-12-10-air奥奇-maa-agent后台自动对战-design.md）：
- 只针对 Air奥奇传说（Aoqi.RustHost + Ruffle），顶层窗口 960x600 含顶部 40px 工具栏，
  舞台标准尺寸 960x560，坐标系一律是舞台坐标；
- 全程只用 PostMessage 投递消息：**绝不**把窗口切前台、绝不移动物理鼠标、
  绝不读写系统剪贴板；窗口最小化时只抛 AirWindowMinimizedError，绝不偷偷恢复；
- 所有 Win32 调用收在可注入后端 Win32Backend 里，单测用假后端完全离线运行。

截屏双后端：
- printwindow：PrintWindow(top, dc, PW_RENDERFULLCONTENT=2) 整窗抓像素后按偏移裁剪；
- maa_framepool：借 MaaFramework 原生 Win32Controller 的 FramePool（WGC）截屏通道，
  只取截图、不用其输入通道，再按偏移裁出 960x560；
- auto：优先 printwindow（实测 10/10 零黑屏、28.9ms/帧、原生尺寸），
  仅当 printwindow 异常或返回全黑帧时回退 maa_framepool。FramePool 帧
  经 set_screenshot_use_raw_size(True) 尽量取原始尺寸，避免默认缩放。 
"""
import ctypes
import ctypes.wintypes as wt
import random
import struct
import time

import numpy as np

VIEWPORT_W = 960
VIEWPORT_H = 560
VIEWPORT = (VIEWPORT_W, VIEWPORT_H)

PW_RENDERFULLCONTENT = 2
OFFSCREEN_COORD_THRESHOLD = -16000

# 被排除的主窗口类（弹窗/老板键/结算窗绝不当游戏主窗）。
IGNORED_WINDOW_CLASSES = frozenset(
    {"Aoqi.Dialog", "Aoqi.BossKeyDialog", "Aoqi.BattleCompletion"}
)
# 渲染子窗口优先类名（小写比较）。
PREFERRED_CHILD_CLASS = "aoqi.rusthost"
# Maa 截屏后端名（与 screencap 的 backend 参数取值一致）。
BACKEND_PRINTWINDOW = "printwindow"
BACKEND_MAA_FRAMEPOOL = "maa_framepool"
BACKEND_AUTO = "auto"
SCREEN_BACKENDS = (BACKEND_PRINTWINDOW, BACKEND_MAA_FRAMEPOOL, BACKEND_AUTO)

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_ACTIVATE = 0x0006
WA_ACTIVE = 1
WM_SETFOCUS = 0x0007
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
VK_BACK = 0x08
VK_DELETE = 0x2E

# WM_CHAR 逐字间隔：实测 5ms/字会堵死 Ruffle 主线程，15ms/字是安全值。
WM_CHAR_INTERVAL = 0.015
# 退格/删除键的扫描码（Set 1）。
SCAN_BACK = 0x0E
SCAN_DELETE = 0x53

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0


class AirDriverError(Exception):
    """底库通用错误（找不到窗口、截屏失败、句柄失效等）。"""


class AirWindowMinimizedError(AirDriverError):
    """Air奥奇窗口被最小化：结构化告知上层，绝不偷偷拉起窗口。"""


# --------------------------------------------------------------------- 工具
def _compact(text):
    return "".join(str(text or "").split()).lower()


def is_black_frame(frame):
    """全黑帧检测：全 0 或方差极低（且均值极低）判黑。

    空帧、形状不对都判黑（True），让 auto 模式回退到另一后端。
    """
    if frame is None:
        return True
    arr = np.asarray(frame)
    if arr.size == 0:
        return True
    if float(arr.max()) == 0.0:
        return True
    # 战斗动画是纯色画面时方差也可能低，所以再要求均值极低才判黑，
    # 避免把正常纯色帧误判成黑屏。
    return float(arr.mean()) < 1.0 and float(arr.std()) < 1.0


def _decode_bgra(bits, width, height):
    """32 位 BGRA 自上而下字节流 → BGR ndarray：(height, width, 3) uint8。"""
    arr = np.frombuffer(bits, dtype=np.uint8)
    expected = width * height * 4
    if arr.size < expected:
        raise AirDriverError("截屏像素不足：需要 %d 字节，实际 %d" % (expected, arr.size))
    arr = arr[:expected].reshape(height, width, 4)
    return np.ascontiguousarray(arr[:, :, :3])


def _key_lparam(scan_code, key_up=False):
    """WM_KEYDOWN/WM_KEYUP 的 lParam：重复次数 1 + 扫描码 + 状态位（口径同 paste.py）。"""
    value = 1 | ((int(scan_code) & 0xFF) << 16)
    if key_up:
        value |= 0xC0000000
    return value


# --------------------------------------------------------------------- 后端
class Win32Backend(object):
    """Win32 后端接口。真实实现走 ctypes；单测注入假后端即可完全离线。

    约定返回形状（与真实 Win32 一一对应）：
    - list_top_windows() -> [(hwnd, title, class_name), ...]（仅可见顶层窗）
    - enum_children(top_hwnd) -> [hwnd, ...]
    - window_title(hwnd) -> str; window_class(hwnd) -> str
    - window_rect(hwnd) -> (left, top, width, height)（屏幕坐标，GetWindowRect 口径）
    - client_size(hwnd) -> (width, height)（GetClientRect 口径）
    - client_to_screen(hwnd, x, y) -> (sx, sy)
    - is_window(hwnd) -> bool; is_visible(hwnd) -> bool; is_minimized(hwnd) -> bool
    - post_message(hwnd, msg, wparam, lparam) -> bool（PostMessageW）
    - printwindow_bgra(hwnd) -> (width, height, bgra_bytes 自上而下)
    - foreground_window() -> hwnd（仅供 PoC 对照监测，驱动自身从不调用它抢焦点）
    - cursor_pos() -> (x, y); clipboard_sequence() -> int（同样仅供 PoC 监测）
    """

    def _u(self):
        return ctypes.windll.user32

    def _g(self):
        return ctypes.windll.gdi32

    def list_top_windows(self):
        user32 = self._u()
        result = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            result.append((hwnd, title, cls.value))
            return True

        user32.EnumWindows(_cb, 0)
        return result

    def enum_children(self, top_hwnd):
        user32 = self._u()
        found = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _cb(hwnd, _lparam):
            found.append(hwnd)
            return True

        user32.EnumChildWindows(top_hwnd, _cb, 0)
        return found

    def window_title(self, hwnd):
        user32 = self._u()
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def window_class(self, hwnd):
        user32 = self._u()
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        return cls.value

    def window_rect(self, hwnd):
        user32 = self._u()
        rect = wt.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise AirDriverError("GetWindowRect 失败（句柄 %r）" % (hwnd,))
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top

    def client_size(self, hwnd):
        user32 = self._u()
        rect = wt.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            raise AirDriverError("GetClientRect 失败（句柄 %r）" % (hwnd,))
        return rect.right - rect.left, rect.bottom - rect.top

    def client_to_screen(self, hwnd, x, y):
        user32 = self._u()
        point = wt.POINT(int(x), int(y))
        if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
            raise AirDriverError("ClientToScreen 失败（句柄 %r）" % (hwnd,))
        return point.x, point.y

    def is_window(self, hwnd):
        return bool(self._u().IsWindow(hwnd)) if hwnd else False

    def is_visible(self, hwnd):
        return bool(self._u().IsWindowVisible(hwnd)) if hwnd else False

    def is_minimized(self, hwnd):
        return bool(self._u().IsIconic(hwnd)) if hwnd else False

    def post_message(self, hwnd, msg, wparam, lparam):
        user32 = self._u()
        user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        user32.PostMessageW.restype = wt.BOOL
        return bool(user32.PostMessageW(hwnd, msg, wparam, lparam))

    def printwindow_bgra(self, hwnd):
        """PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT) 整窗像素 → (宽, 高, BGRA)。"""
        user32 = self._u()
        gdi32 = self._g()
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        width, height = self.window_rect(hwnd)[2], self.window_rect(hwnd)[3]
        if width <= 0 or height <= 0:
            raise AirDriverError("窗口尺寸异常：%dx%d" % (width, height))
        hwnd_dc = user32.GetWindowDC(hwnd)
        mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
        old = gdi32.SelectObject(mem_dc, bitmap)
        try:
            if not user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT):
                raise AirDriverError("PrintWindow 失败")
            header = struct.pack(
                "<IiiHHIIiiII", 40, width, -height, 1, 32, 0,
                width * height * 4, 0, 0, 0, 0,
            )
            buf = ctypes.create_string_buffer(width * height * 4)
            if not gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf, header, DIB_RGB_COLORS):
                raise AirDriverError("GetDIBits 失败")
            return width, height, buf.raw
        finally:
            gdi32.SelectObject(mem_dc, old)
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(hwnd, hwnd_dc)

    def foreground_window(self):
        return self._u().GetForegroundWindow()

    def cursor_pos(self):
        point = wt.POINT()
        if not self._u().GetCursorPos(ctypes.byref(point)):
            return (0, 0)
        return point.x, point.y

    def clipboard_sequence(self):
        try:
            return int(self._u().GetClipboardSequenceNumber())
        except Exception:
            return 0


class _MaaFramePoolCapture(object):
    """借 MaaFramework Win32Controller 的 FramePool(WGC) 通道截帧（带连接缓存）。

    maafw 6.0.0 实测（无真实游戏窗时用桌面句柄验证）：
    - Win32Controller(hWnd, screencap_method, mouse_method, keyboard_method)；
    - 不先调用 post_connection().wait() 直接 post_screencap()，原生层报
      screencap_ is null，job.get(wait=True) 抛 RuntimeError(空缓存图)；
    - post_connection() -> Job，wait() -> Job（带 succeeded 属性）；
    - post_screencap() -> JobWithResult，wait() -> JobWithResult 且 get() 取帧，
      job.get(wait=True) 在 6.0.0 下同样合法（内部先 wait 再取值）。
    因此本类按句柄缓存已连接的控制器（避免每帧重建 WGC 会话），
    截图失败/空帧时清掉该句柄缓存下次重连；close() 可主动清理。
    只取截图、不用它的任何输入方法（两路输入都传 Null）。
    maafw 未安装/无窗口时构造或截图都会抛错，由 auto 模式回退。
    """

    def __init__(self, controller_factory=None):
        self._factory = controller_factory
        self._Win32Controller = None
        self._FramePool = None
        self._Null = None
        self._last_raw_size_ok = None
        if controller_factory is None:
            self._ensure_mappings()
        self._cache = {}

    def _ensure_mappings(self):
        if self._Win32Controller is None:
            from maa.controller import Win32Controller
            from maa.define import MaaWin32ScreencapMethodEnum, MaaWin32InputMethodEnum

            self._Win32Controller = Win32Controller
            self._FramePool = int(MaaWin32ScreencapMethodEnum.FramePool)
            self._Null = int(MaaWin32InputMethodEnum.Null)
        return self._Win32Controller, self._FramePool, self._Null

    def _new_controller(self, top_hwnd):
        if self._factory is not None:
            return self._factory(top_hwnd)
        cls, frame_pool, null = self._ensure_mappings()
        return cls(top_hwnd, frame_pool, null, null)

    def _get_connected(self, top_hwnd):
        cached = self._cache.get(top_hwnd)
        if cached is not None:
            return cached
        ctrl = self._new_controller(top_hwnd)
        # maafw 6.0.0 实测：Controller.set_screenshot_use_raw_size(enable)->bool
        # 存在。不开启时 FramePool 默认把 976x639 整窗帧缩放到 1152x720，
        # 与整窗/客户区都对不齐而被拒裁；连接前启用尽量取原始尺寸。
        raw_ok = None
        try:
            setter = getattr(ctrl, "set_screenshot_use_raw_size", None)
            if callable(setter):
                raw_ok = bool(setter(True))
        except Exception:
            raw_ok = False
        self._last_raw_size_ok = raw_ok
        job = ctrl.post_connection()
        waited = job.wait() if hasattr(job, "wait") else job
        succeeded = getattr(waited, "succeeded", None)
        connected = getattr(ctrl, "connected", None)
        if callable(connected):
            connected = connected()
        if succeeded is False or connected is False:
            self._cache.pop(top_hwnd, None)
            raise AirDriverError(
                "Maa Win32Controller 连接失败（句柄 %r, connected=%r）" % (top_hwnd, connected)
            )
        self._cache[top_hwnd] = ctrl
        return ctrl

    @property
    def last_raw_size_ok(self):
        """最近一次连接时 set_screenshot_use_raw_size(True) 的返回（None=未调）。"""
        return self._last_raw_size_ok

    def capture(self, top_hwnd):
        """FramePool 截取整窗 → BGR ndarray（原始尺寸，未裁剪）。"""
        try:
            ctrl = self._get_connected(top_hwnd)
            job = ctrl.post_screencap()
            waited = job.wait() if hasattr(job, "wait") else job
            failed = getattr(waited, "failed", None)
            if failed is True:
                raise AirDriverError("Maa FramePool 截屏任务失败（句柄 %r）" % (top_hwnd,))
            img = waited.get() if hasattr(waited, "get") else None
            if img is None:
                raise AirDriverError("Maa FramePool 截屏返回空帧")
            arr = np.asarray(img)
            if arr.size == 0:
                raise AirDriverError("Maa FramePool 截屏返回空帧")
            return arr
        except Exception:
            self._cache.pop(top_hwnd, None)
            raise

    def close(self, top_hwnd=None):
        """清理缓存引用：给句柄只清该句柄，不给清全部（下次截屏会重连）。"""
        if top_hwnd is None:
            self._cache.clear()
        else:
            self._cache.pop(top_hwnd, None)


# --------------------------------------------------------------------- 驱动
class AirDriver(object):
    """Air奥奇纯后台驱动。

    backend：Win32Backend 或同形状假后端（单测注入）。
    maa_capture：可选 FramePool 截屏对象（capture(top_hwnd)->ndarray），
        缺省时首次需要 maa_framepool 后端才惰性构造。
    sleep_fn / random_fn：可注入，单测里替换成假时钟与固定随机数。
    """

    def __init__(self, backend=None, maa_capture=None, sleep_fn=None, random_fn=None):
        self.backend = backend if backend is not None else Win32Backend()
        self._maa_capture = maa_capture
        self._sleep = sleep_fn if sleep_fn is not None else time.sleep
        self._random = random_fn if random_fn is not None else random.random
        self.top_hwnd = None
        self.target_hwnd = None
        self._last_backend_used = None

    # ------------------------------------------------------------ 窗口发现
    def find_top_window(self):
        """找可见顶层 Air奥奇窗口：标题含 Air奥奇 或类名 Aoqi.RustHost，
        排除弹窗类。找不到返回 None（不抛）。"""
        candidates = []
        for hwnd, title, cls in self.backend.list_top_windows():
            if cls in IGNORED_WINDOW_CLASSES:
                continue
            if "Air奥奇" in (title or "") or _compact(title).startswith("air") and "奥奇" in (title or ""):
                candidates.append((hwnd, title, cls))
            elif cls == "Aoqi.RustHost":
                candidates.append((hwnd, title, cls))
        if not candidates:
            return None
        # 排序：类名命中且尺寸接近 960x600 优先，其次窗口大者优先（口径同既有排行）。
        def _rank(item):
            hwnd, _t, cls = item
            try:
                w, h = self.backend.client_size(hwnd)
            except Exception:
                w, h = 0, 0
            std = abs(w - 960) <= 4 and abs(h - 600) <= 4
            large = w >= 900 and h >= 500
            return (0 if std else 1, 0 if (cls == "Aoqi.RustHost") else 1,
                    0 if large else 1, -w * h)

        candidates.sort(key=_rank)
        return candidates[0][0]

    def _child_rank(self, hwnd):
        """子窗口候选打分（越小越优先），不合适返回 None。

        优先：可见、非离屏（left/top > -16000）、非功能面板，
        且 (title.lower()=='ruffle' 或 960x560 的 Aoqi.RustHost)。
        """
        try:
            if not self.backend.is_visible(hwnd):
                return None
            left, top, width, height = self.backend.window_rect(hwnd)
        except Exception:
            return None
        if left <= OFFSCREEN_COORD_THRESHOLD or top <= OFFSCREEN_COORD_THRESHOLD:
            return None
        if width < 100 or height < 100:
            return None
        title = (self.backend.window_title(hwnd) or "").strip()
        cls = (self.backend.window_class(hwnd) or "").lower()
        if title == "功能面板":
            return None
        is_stage = abs(width - VIEWPORT_W) <= 2 and abs(height - VIEWPORT_H) <= 2
        if title.lower() == "ruffle":
            return (0, 0 if is_stage else 1)
        if cls == "chrome_widgetwin_0" or cls.startswith("chrome_widgetwin"):
            return (1, 0 if is_stage else 1)
        if cls == PREFERRED_CHILD_CLASS and is_stage:
            return (2, 0)
        return None

    def find_render_target(self, top_hwnd):
        """在顶层窗下找渲染子窗口；找不到退回顶层窗本身（点击时加偏移兜底）。"""
        best = None
        for index, child in enumerate(self.backend.enum_children(top_hwnd)):
            rank = self._child_rank(child)
            if rank is None:
                continue
            key = (rank, index)
            if best is None or key < best[0]:
                best = (key, child)
        return best[1] if best is not None else top_hwnd

    def viewport_offset(self, top_hwnd):
        """960x560 舞台左上角相对顶层客户区 (0,0) 的偏移。

        Air 顶层 960x600 时优先按子窗口屏幕位置差算（应为 (0,40)）；
        子窗口不可得时退回固定 40px 工具栏口径；顶层本身就是 960x560 时为 (0,0)。
        """
        try:
            width, height = self.backend.client_size(top_hwnd)
        except Exception:
            return (0, 40)
        if abs(width - VIEWPORT_W) <= 2 and abs(height - VIEWPORT_H) <= 2:
            return (0, 0)
        target = self.find_render_target(top_hwnd)
        if target and target != top_hwnd:
            try:
                tw, th = self.backend.client_size(target)
                if abs(tw - VIEWPORT_W) <= 2 and abs(th - VIEWPORT_H) <= 2:
                    hx, hy = self.backend.client_to_screen(top_hwnd, 0, 0)
                    tx, ty = self.backend.client_to_screen(target, 0, 0)
                    dx, dy = tx - hx, ty - hy
                    if 0 <= dx <= width and 0 <= dy <= height:
                        return (dx, dy)
            except Exception:
                pass
        if abs(width - VIEWPORT_W) <= 2 and VIEWPORT_H < height <= VIEWPORT_H + 80:
            return (0, height - VIEWPORT_H)
        return (0, 40) if height > VIEWPORT_H else (0, 0)

    # ------------------------------------------------------------ 绑定与自愈
    def _is_target_usable(self, target_hwnd, top_hwnd):
        """目标子窗口是否仍可投递：存活 + 可见 + 未移至离屏坐标（-31586）。"""
        if not target_hwnd or not self.backend.is_window(target_hwnd):
            return False
        if top_hwnd and target_hwnd != top_hwnd:
            if not self.backend.is_visible(target_hwnd):
                return False
            try:
                left, top, width, height = self.backend.window_rect(target_hwnd)
            except Exception:
                return False
            if width > 0 and height > 0 and (
                left <= OFFSCREEN_COORD_THRESHOLD or top <= OFFSCREEN_COORD_THRESHOLD
            ):
                return False
        return True

    def bind(self):
        """发现顶层窗 + 渲染子窗并缓存。未最小化校验在每次写操作前做。"""
        top = self.find_top_window()
        if top is None:
            raise AirDriverError("没有找到可见的 Air奥奇传说窗口（标题含 Air奥奇 或类名 Aoqi.RustHost）")
        self.top_hwnd = top
        self.target_hwnd = self.find_render_target(top)
        return top

    def ensure_bound(self):
        if self.top_hwnd is None or not self.backend.is_window(self.top_hwnd):
            self.bind()
        return self.top_hwnd

    def _ensure_target(self):
        """操作前自愈：最小化直接抛错；子窗口失效自动重绑。返回 (top, target)。"""
        top = self.ensure_bound()
        if self.backend.is_minimized(top):
            raise AirWindowMinimizedError(
                "Air奥奇窗口已最小化（句柄 %r）：请手动还原窗口到后台，本驱动绝不自动拉起" % (top,)
            )
        if self.target_hwnd is None or not self._is_target_usable(self.target_hwnd, top):
            self.target_hwnd = self.find_render_target(top)
            if not self._is_target_usable(self.target_hwnd, top):
                # 退回顶层窗投递（find_render_target 已退回 top 时 _is_target_usable 为真，
                # 走到这里说明连顶层窗都不可用）。
                if self.target_hwnd != top:
                    self.target_hwnd = top
        return top, self.target_hwnd

    # ------------------------------------------------------------ 截屏
    def _get_maa_capture(self):
        if self._maa_capture is None:
            self._maa_capture = _MaaFramePoolCapture()
        return self._maa_capture

    def _crop_viewport(self, top, full_bgr):
        """按帧尺寸来源选裁剪起点，统一裁出 960x560 舞台。

        viewport_offset 返回相对客户区 (0,0) 的偏移 (ox, oy)；而 PrintWindow 与
        整窗 FramePool 返回的是 GetWindowRect 尺寸（含非客户区边框/标题栏）。
        三种帧尺寸分别处理：
        a) 帧宽高近似 window_rect(top)（整窗像素）：叠加非客户区偏移
           (nc_x, nc_y) = 客户区原点屏幕坐标 - 窗口矩形左上角，起点 (nc_x+ox, nc_y+oy)；
        b) 帧宽高近似 client_size(top)（纯客户区像素）：起点 (ox, oy)；
        c) 帧已正好 960x560：起点 (0, 0)。
        """
        ox, oy = self.viewport_offset(top)
        arr = np.asarray(full_bgr)
        if arr.ndim == 3 and arr.shape[2] == 4:
            arr = arr[:, :, :3]
        if arr.ndim != 3 or arr.shape[2] != 3:
            raise AirDriverError("截屏帧通道异常：形状 %r" % (arr.shape,))
        height, width = arr.shape[0], arr.shape[1]
        # c) 已是标准舞台帧：不再套任何偏移。
        if width == VIEWPORT_W and height == VIEWPORT_H:
            sx, sy = 0, 0
        else:
            try:
                win_left, win_top, win_w, win_h = self.backend.window_rect(top)
                cli_w, cli_h = self.backend.client_size(top)
            except Exception as exc:
                raise AirDriverError("读取窗口尺寸失败，无法裁剪：%s" % (exc,))
            same_as_window = abs(width - win_w) <= 2 and abs(height - win_h) <= 2
            same_as_client = abs(width - cli_w) <= 2 and abs(height - cli_h) <= 2
            if same_as_window and not same_as_client:
                # a) 整窗像素：先把客户区原点换算回整窗像素坐标。
                try:
                    client_sx, client_sy = self.backend.client_to_screen(top, 0, 0)
                except Exception as exc:
                    raise AirDriverError("客户区原点换算失败：%s" % (exc,))
                nc_x, nc_y = client_sx - win_left, client_sy - win_top
                sx, sy = nc_x + ox, nc_y + oy
            elif same_as_client:
                # b) 纯客户区像素：直接用客户区偏移。
                sx, sy = ox, oy
            elif same_as_window:
                # 边框退化为 0 时整窗与客户区同尺寸，按客户区口径即可。
                sx, sy = ox, oy
            else:
                raise AirDriverError(
                    "截屏尺寸 %dx%d 与窗口整窗 %dx%d、客户区 %dx%d 都对不齐，拒绝盲裁"
                    % (width, height, win_w, win_h, cli_w, cli_h)
                )
        if sx < 0 or sy < 0 or sx + VIEWPORT_W > width or sy + VIEWPORT_H > height:
            raise AirDriverError(
                "截屏尺寸不足：%dx%d，裁剪起点 (%d,%d) 无法容纳 %dx%d"
                % (width, height, sx, sy, VIEWPORT_W, VIEWPORT_H),
            )
        cropped = arr[sy:sy + VIEWPORT_H, sx:sx + VIEWPORT_W]
        if cropped.shape != (VIEWPORT_H, VIEWPORT_W, 3):
            raise AirDriverError("裁剪后尺寸异常：%r" % (cropped.shape,))
        return np.ascontiguousarray(cropped, dtype=np.uint8)

    def _screencap_printwindow(self, top):
        width, height, bits = self.backend.printwindow_bgra(top)
        full = _decode_bgra(bits, width, height)
        return self._crop_viewport(top, full)

    def _screencap_maa(self, top):
        full = self._get_maa_capture().capture(top)
        return self._crop_viewport(top, full)

    def screencap(self, backend=BACKEND_AUTO):
        """截屏 → 960x560 BGR ndarray。最小化抛 AirWindowMinimizedError。"""
        if backend not in SCREEN_BACKENDS:
            raise ValueError("未知截屏后端 %r，可选：%s" % (backend, list(SCREEN_BACKENDS)))
        top = self.ensure_bound()
        if self.backend.is_minimized(top):
            raise AirWindowMinimizedError(
                "Air奥奇窗口已最小化（句柄 %r）：无法截屏，请手动还原窗口到后台" % (top,)
            )
        if backend == BACKEND_PRINTWINDOW:
            frame = self._screencap_printwindow(top)
            self._last_backend_used = BACKEND_PRINTWINDOW
            return frame
        if backend == BACKEND_MAA_FRAMEPOOL:
            frame = self._screencap_maa(top)
            self._last_backend_used = BACKEND_MAA_FRAMEPOOL
            return frame
        # auto：优先 PrintWindow（真机实测 10/10 零黑屏、28.9ms/帧、原生尺寸）；
        # 仅当 printwindow 异常或全黑帧时回退 maa_framepool(WGC)。
        frame = None
        try:
            frame = self._screencap_printwindow(top)
            if not is_black_frame(frame):
                self._last_backend_used = BACKEND_PRINTWINDOW
                return frame
        except Exception:
            frame = None
        frame = self._screencap_maa(top)
        if is_black_frame(frame):
            # 两个后端都黑：把 PrintWindow 的黑帧结果如实报出由上层处理，
            # 这里仍返回 FramePool 帧（上层 is_black 判定可感知），不静默吞掉。
            self._last_backend_used = BACKEND_MAA_FRAMEPOOL
            return frame
        self._last_backend_used = BACKEND_MAA_FRAMEPOOL
        return frame

    @property
    def last_backend_used(self):
        return self._last_backend_used

    # ------------------------------------------------------------ 点击
    def _stage_to_target_lparam(self, top, target, x, y):
        """舞台坐标 → 投递给目标子窗口的 lParam。
        目标是渲染子窗口时坐标原点即舞台左上角；退回顶层窗时要加 viewport 偏移。"""
        if target == top:
            ox, oy = self.viewport_offset(top)
            return int(x) + ox, int(y) + oy
        return int(x), int(y)

    def click(self, x, y, jitter_px=0):
        """纯后台点击：假激活 → MOUSEMOVE → LBUTTONDOWN → LBUTTONUP。

        坐标先裁剪到舞台范围；jitter_px>0 时在安全范围内加随机抖动；
        时间抖动固定小睡（down/up 间 20ms），单测注入 sleep_fn 后为假时钟。
        """
        if isinstance(jitter_px, bool) or not isinstance(jitter_px, int) or jitter_px < 0:
            raise ValueError("jitter_px 必须是非负整数")
        cx = min(max(int(x), 0), VIEWPORT_W - 1)
        cy = min(max(int(y), 0), VIEWPORT_H - 1)
        if jitter_px:
            cx += int(round((self._random() * 2 - 1) * jitter_px))
            cy += int(round((self._random() * 2 - 1) * jitter_px))
            cx = min(max(cx, 0), VIEWPORT_W - 1)
            cy = min(max(cy, 0), VIEWPORT_H - 1)
        top, target = self._ensure_target()
        px, py = self._stage_to_target_lparam(top, target, cx, cy)
        lparam = (py << 16) | (px & 0xFFFF)
        self.backend.post_message(target, WM_ACTIVATE, WA_ACTIVE, 0)
        self.backend.post_message(target, WM_SETFOCUS, 0, 0)
        self.backend.post_message(target, WM_MOUSEMOVE, 0, lparam)
        self._sleep(0.03)
        self.backend.post_message(target, WM_LBUTTONDOWN, 0x0001, lparam)
        self._sleep(0.02)
        self.backend.post_message(target, WM_LBUTTONUP, 0, lparam)
        return True

    # ------------------------------------------------------------ 键盘输入
    def type_text(self, target_hwnd, text, *, char_interval=WM_CHAR_INTERVAL):
        """向已聚焦的渲染子窗口逐字 WM_CHAR 输入（不点击、不碰剪贴板）。"""
        if not isinstance(text, str):
            raise ValueError("输入文本必须是字符串")
        for ch in text:
            if ord(ch) > 0xFFFF:
                raise AirDriverError("文本含超出 UTF-16 范围的字符 %r" % (ch,))
        for ch in text:
            self.backend.post_message(target_hwnd, WM_CHAR, ord(ch), 0)
            if char_interval:
                self._sleep(char_interval)
        return True

    def _post_key(self, target, vk, scan_code):
        self.backend.post_message(target, WM_KEYDOWN, vk, _key_lparam(scan_code))
        self.backend.post_message(target, WM_KEYUP, vk, _key_lparam(scan_code, key_up=True))

    def input_formation_code(self, field_xy, code, *, char_interval=WM_CHAR_INTERVAL,
                             clear_backspaces=0):
        """后台点输入框后逐字 WM_CHAR 输入阵型代码（不碰剪贴板）。

        clear_backspaces>0 时先发退格+删除清空残留（纯后台键消息，
        绝不发 Ctrl+A 全选）。逐字间隔默认 15ms 防堵 Ruffle 主线程。
        """
        if not isinstance(code, str) or not code:
            raise ValueError("阵型代码必须是非空字符串")
        if clear_backspaces < 0:
            raise ValueError("clear_backspaces 不能为负数")
        for ch in code:
            if ord(ch) > 0xFFFF:
                raise AirDriverError("阵型代码含超出 UTF-16 范围的字符 %r" % (ch,))
        top, target = self._ensure_target()
        fx, fy = field_xy
        self.click(fx, fy)
        # 点击后目标可能已重绑，重新取当前目标再发键（_ensure_target 幂等）。
        _top2, target = self._ensure_target()
        self._sleep(0.15)
        for _i in range(int(clear_backspaces)):
            self._post_key(target, VK_BACK, SCAN_BACK)
            self._post_key(target, VK_DELETE, SCAN_DELETE)
            self._sleep(0.01)
        for ch in code:
            self.backend.post_message(target, WM_CHAR, ord(ch), 0)
            if char_interval:
                self._sleep(char_interval)
        self._sleep(0.15)
        return True
