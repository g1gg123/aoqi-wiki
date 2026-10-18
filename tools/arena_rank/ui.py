# -*- coding: utf-8 -*-
"""后台点击引擎与界面坐标常量（2026-10-17 实测，960×560 视口）。

关键结论（已实测）：My 登录器 = Qt 窗口 + CEF 子窗口（Chrome_WidgetWin_0，960×560）。
向 CEF 浏览器窗口 PostMessage WM_MOUSEMOVE/WM_LBUTTONDOWN/WM_LBUTTONUP 即可点击，
**不需要窗口在前台**，也不移动真实鼠标；被其他窗口完全遮挡时依然有效。

坐标全部是 CEF 客户区坐标（左上角 0,0，与内嵌画面像素一一对应），
来自 `tmp/arena-survey/flow/*.png` 的实测截图。
"""
import ctypes
import ctypes.wintypes as wt
import os
import struct
import time

try:
    from . import win32
except ImportError:  # 直接当脚本运行
    import win32  # type: ignore

user32 = ctypes.windll.user32
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202

VK_ESCAPE = 0x1B


class UiError(Exception):
    pass


# ---------------------------------------------------------------- 坐标常量
# 主页（大厅）
LOBBY_WEEKLY_ARENA = (40, 237)        # 左侧「每周竞技」图标
FLYOUT_ARENA = (117, 224)             # 展开菜单「竞技场」（热更新后实测）
FLYOUT_PAIWEI = (192, 224)            # 展开菜单「排位赛」（热更新后实测）

# 竞技场（2026-10-17 晚游戏热更新后的新界面坐标，实测截图校准）
ARENA_TAB_CLASSIC = (72, 33)          # 「经典竞技场」页签
ARENA_TAB_LEGEND = (158, 33)          # 「传奇竞技场」页签
ARENA_RANK_BUTTON = (96, 516)         # 底部「排行榜」
ARENA_LEAVE = (912, 42)               # 右上「离开」
ARENA_DETAIL_BUTTONS = [(287, 508), (515, 508), (743, 508)]  # 三个战区的「详细榜单」
ARENA_RANK_CLOSE = (915, 39)          # 排行榜面板关闭（2026-10-18 实机校准：X 在面板右上角）
ARENA_DETAIL_CLOSE = (872, 30)        # 详细榜单关闭（同上：面板更大、X 更靠上）
ARENA_TOP1_DEFEND = (205, 500)        # 第 1 名「查看守阵」（左侧大图，实测按钮中心）
ARENA_TOP_DEFEND_CELLS = [(608, 214), (845, 214), (608, 423), (845, 423)]  # 第 2~5 名
ARENA_MORE_RANK = (845, 499)          # 「更多排名」（实测按钮中心）
ARENA_DEFEND_CLOSE = (764, 60)        # 守阵详情弹窗关闭
# 通用：误点玩家名片弹出的「查看他人信息」面板（右上角关闭），扫榜时自动关掉
PLAYER_INFO_CLOSE = (930, 25)
# 「更多排名」页：9 格（3×3），页码 1/11，前 5 名之后的第 6~14 名
ARENA_GRID_XS = [217, 492, 768]
ARENA_GRID_YS = [135, 275, 415]
ARENA_PAGE_FIRST = (353, 500)
ARENA_PAGE_PREV = (374, 500)
ARENA_PAGE_NEXT = (489, 500)
ARENA_PAGE_LAST = (520, 500)
ARENA_PAGE_INDICATOR = (380, 490, 450, 515)   # 页码「x/11」区域，用于校验翻页是否生效

# 排位赛（2026-10-17 晚热更新后实测校准）
PAIWEI_OPEN_RANK = (798, 279)         # 主面板右侧「查看排行榜」
PAIWEI_RANK_CLOSE = (912, 40)         # 传说榜关闭
PAIWEI_MAIN_CLOSE = (912, 40)         # 排位赛主面板关闭
PAIWEI_DEFEND_CLOSE = (890, 47)       # 守阵（防御之力）弹窗关闭
PAIWEI_DEFEND_BUTTONS = [(780, y) for y in (170, 245, 320, 395)]  # 每页 4 行的「守」
PAIWEI_PAGE_FIRST = (445, 506)
PAIWEI_PAGE_PREV = (485, 506)
PAIWEI_PAGE_NEXT = (553, 506)
PAIWEI_PAGE_LAST = (579, 506)
PAIWEI_PAGE_INDICATOR = (470, 488, 560, 520)  # 页码「x/500」区域

VIEWPORT = (960, 560)


def _mk_lparam(x, y):
    return (int(y) << 16) | (int(x) & 0xFFFF)


def find_cef_target(top_hwnd):
    """找 CEF 浏览器窗口（Chrome_WidgetWin_0）；没有就退回顶层窗口。"""
    stack = [top_hwnd]
    found = []
    while stack:
        current = stack.pop()

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _callback(hwnd, _lparam):
            found.append(hwnd)
            return True

        user32.EnumChildWindows(current, _callback, 0)
        for child in found:
            cls = _class_name(child).lower()
            if cls.startswith("chrome_widgetwin"):
                return child
    return top_hwnd


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def game_window(title=None):
    win32.enable_dpi_awareness()
    hwnd = win32.find_window(title or win32.default_game_title())
    target = find_cef_target(hwnd)
    width, height = win32.client_size(hwnd)
    return hwnd, target, (width, height)


def require_viewport(size, expected=VIEWPORT):
    if abs(size[0] - expected[0]) > 2 or abs(size[1] - expected[1]) > 2:
        raise UiError(
            "游戏窗口客户区是 %dx%d，与实测坐标的 %dx%d 不一致。"
            "请把登录器窗口恢复到 960×560 内容区（或重新跑 calibrate.py 校准坐标）。"
            % (size[0], size[1], expected[0], expected[1]))


WM_ACTIVATE = 0x0006
WM_SETFOCUS = 0x0007
WA_ACTIVE = 1


def background_activate(target):
    """让 CEF 窗口以为自己处于激活状态（只发消息，不改变系统前台窗口）。

    实测：游戏窗口在后台（被别的窗口挡住、没有焦点）时，单纯 PostMessage 鼠标消息
    不会被 CEF 处理；先补一条 WM_ACTIVATE(WA_ACTIVE) + WM_SETFOCUS 后，
    后台点击就能正常生效，而且不会把游戏窗口弹到前台。
    """
    user32.PostMessageW(target, WM_ACTIVATE, WA_ACTIVE, 0)
    user32.PostMessageW(target, WM_SETFOCUS, 0, 0)


class Clicker(object):
    """后台点击器：向 CEF 窗口投递鼠标消息，不抢前台、不动真实鼠标。"""

    def __init__(self, target):
        self.target = target
        background_activate(target)

    def click(self, x, y, settle=0.03):
        if not (0 <= x < VIEWPORT[0] and 0 <= y < VIEWPORT[1]):
            raise UiError("点击坐标 (%d,%d) 超出 960×560 视口" % (x, y))
        lparam = _mk_lparam(x, y)
        user32.PostMessageW(self.target, WM_MOUSEMOVE, 0, lparam)
        time.sleep(settle)
        user32.PostMessageW(self.target, WM_LBUTTONDOWN, 0x0001, lparam)
        time.sleep(0.02)
        user32.PostMessageW(self.target, WM_LBUTTONUP, 0, lparam)

    def move(self, x, y):
        user32.PostMessageW(self.target, WM_MOUSEMOVE, 0, _mk_lparam(x, y))


def _printwindow_bits(hwnd):
    """PrintWindow 取窗口像素，返回 (宽, 高, BGRA 自上而下字节)。"""
    win32.enable_dpi_awareness()
    rect = _window_rect(hwnd)
    width, height = rect[2], rect[3]
    if width <= 0 or height <= 0:
        raise UiError("窗口尺寸异常")
    gdi32 = ctypes.windll.gdi32
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        if not user32.PrintWindow(hwnd, mem_dc, 2):
            raise UiError("PrintWindow 失败")
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0,
                             width * height * 4, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(width * height * 4)
        if not gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf, header, 0):
            raise UiError("GetDIBits 失败")
        return width, height, buf.raw
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def capture_printwindow(hwnd, path):
    """PrintWindow(PW_RENDERFULLCONTENT) 截整个窗口（被遮挡也可用）。"""
    width, height, bits = _printwindow_bits(hwnd)
    win32._write_bmp(path, width, height, bits)  # noqa: SLF001 复用写 BMP
    return path


def _content_offset(hwnd):
    """窗口像素 → CEF 内容坐标的偏移（窗口边框 + 标题栏）。"""
    left, top, _width, _height = _window_rect(hwnd)
    cx, cy = win32.client_to_screen(hwnd, 0, 0)
    return cx - left, cy - top


STATE_PROBES = {}


def _load_state_probes():
    global STATE_PROBES
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state_probes.json")
    try:
        import json
        with open(path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        STATE_PROBES = dict((state, [tuple(point) for point in points])
                            for state, points in raw.items())
    except (OSError, ValueError):
        STATE_PROBES = {}


_load_state_probes()


def render_pixels(hwnd):
    """取窗口像素，返回 (宽, 高, BGRA bytes)。"""
    return _printwindow_bits(hwnd)


def match_state(hwnd, state, pixels=None, required=4):
    """用指纹像素判断当前界面是否为目标状态；pixels 可复用同一次截图。"""
    probes = STATE_PROBES.get(state)
    if not probes:
        return None
    if pixels is None:
        pixels = render_pixels(hwnd)
    width, height, bits = pixels
    offset_x, offset_y = _content_offset(hwnd)
    hits = 0
    for point in probes:
        x, y, color, tolerance = point[0], point[1], point[2], point[3] if len(point) > 3 else 36
        wx, wy = int(x + offset_x), int(y + offset_y)
        if not (0 <= wx < width and 0 <= wy < height):
            continue
        index = (wy * width + wx) * 4
        red, green, blue = bits[index + 2], bits[index + 1], bits[index]
        diff = abs(red - color[0]) + abs(green - color[1]) + abs(blue - color[2])
        if diff <= tolerance:
            hits += 1
    return hits >= min(required, len(probes))


def wait_for_state(hwnd, state, timeout=20.0, poll=0.45, log=None):
    """轮询等待界面变为 state；返回 (是否成功, 用时秒)。超时返回 (False, timeout)。"""
    start = time.time()
    while time.time() - start < timeout:
        try:
            if match_state(hwnd, state):
                elapsed = time.time() - start
                if log and elapsed > 1.0:
                    log("    界面已就绪（%s，等待 %.1fs）" % (state, elapsed))
                return True, elapsed
        except UiError:
            pass
        time.sleep(poll)
    return False, time.time() - start



def page_signature(hwnd, region):
    """取页码区域的像素签名（用于判断翻页是否真的生效）。region 是内容坐标 (l,t,r,b)。"""
    width, height, bits = render_pixels(hwnd)
    offset_x, offset_y = _content_offset(hwnd)
    left, top, right, bottom = region
    values = []
    for y in range(int(top), int(bottom), 2):
        for x in range(int(left), int(right), 2):
            wx, wy = int(x + offset_x), int(y + offset_y)
            if 0 <= wx < width and 0 <= wy < height:
                index = (wy * width + wx) * 4
                values.extend((bits[index], bits[index + 1], bits[index + 2]))
    return tuple(values)

def wait_until_restored(hwnd, timeout=600.0, log=None):
    """窗口被最小化时暂停等待恢复（最小化会让 CEF/Flash 停止处理输入）。

    返回 True 表示窗口当前/恢复后可继续；False 表示 ESC 中止或等待超时。
    """
    if not win32.is_minimized(hwnd):
        return True
    start = time.time()
    warned = False
    restored = False
    while win32.is_minimized(hwnd):
        if not warned and log:
            log("    检测到窗口被最小化：已暂停，等待恢复窗口（最小化时游戏不响应点击）……")
            warned = True
        if not restored and time.time() - start > 5.0:
            # 5 秒还没恢复：非激活方式恢复窗口（不抢焦点，不影响用户当前工作）
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            restored = True
            if log:
                log("    已用非激活方式恢复窗口（不抢前台）。")
        if escape_pressed():
            if log:
                log("    检测到 ESC，中止。")
            return False
        if time.time() - start > timeout:
            if log:
                log("    等待窗口恢复超时（%.0f 秒）。" % timeout)
            return False
        time.sleep(0.5)
    if warned and log:
        log("    窗口已恢复，继续。")
    return True


def save_current(hwnd, state_or_tag, directory="tmp/arena-rank-debug"):
    """保存当前窗口截图，便于超时排查（最小化时不存，避免存到标题栏碎片）。"""
    try:
        if win32.is_minimized(hwnd):
            return None
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "%s-%s.bmp" % (state_or_tag, time.strftime("%H%M%S")))
        capture_printwindow(hwnd, path)
        return path
    except (OSError, UiError):
        return None


def _window_rect(hwnd):
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def escape_pressed():
    return bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)


def sleep(seconds, log=None, abort_check=True):
    """可被 ESC 中止的等待；返回 False 表示被中止。"""
    end = time.time() + max(seconds, 0.0)
    while time.time() < end:
        if abort_check and escape_pressed():
            if log:
                log("检测到 ESC，中止。")
            return False
        time.sleep(min(0.05, max(end - time.time(), 0.0)))
    return True
