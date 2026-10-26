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

    def __init__(self, target, top=None):
        self.target = target
        # 给了顶层窗口时，目标子窗口失效就按顶层窗口重新找（2026-10-26 跑批：
        # 中途点击与输入全部无效、5 分钟回不了主界面，换新句柄后一次就退回）
        self.top = top
        background_activate(target)

    def refresh(self):
        """目标子窗口已失效时重新找 CEF 窗口；返回当前目标。"""
        if self.top and not user32.IsWindow(self.target):
            self.target = find_cef_target(self.top)
            background_activate(self.target)
        return self.target

    def click(self, x, y, settle=0.03):
        if not (0 <= x < VIEWPORT[0] and 0 <= y < VIEWPORT[1]):
            raise UiError("点击坐标 (%d,%d) 超出 960×560 视口" % (x, y))
        self.refresh()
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


# 界面指纹（状态探针）。
#
# 探针点格式：`[x, y, [r, g, b], 容差, size]`，坐标是「内容坐标」（960×560 客户区），
# 容差与 size 可省（默认 36 / 1）。判定时取以 (x, y) 为中心、size×size 块的**平均色**
# 再比颜色：按钮上的红点、角标、文字这类局部变化会被平均掉，比单像素稳得多；
# size=1 时与原单像素算法逐字等价。
#
# 2026-10-24：大厅指纹原来全挑在顶部活动横幅上（y≈16），活动一换就判不出大厅。
# 现在只挑「常驻区」（底部按钮栏、左侧功能栏），见 calibrate_states.py。
# 文件格式 v2 见 parse_state_probes；旧格式（顶层直接是状态 → 点列表）仍按原规则解读。
STATE_PROBES = {}     # 兼容视图：状态 → 探针点列表（与 STATE_SPECS 里的 points 相同）
STATE_SPECS = {}      # 状态 → {"required": 命中门槛, "points": [(x, y, (r,g,b), 容差, size)]}

DEFAULT_TOLERANCE = 36
DEFAULT_BLOCK = 1


def _parse_point(item):
    """把一个探针点归一成 `(x, y, (r, g, b), 容差, size)`；格式不对抛 ValueError。"""
    if not isinstance(item, (list, tuple)) or len(item) < 3:
        raise ValueError("探针点格式不对：%r" % (item,))
    x, y = int(item[0]), int(item[1])
    color = item[2]
    if not isinstance(color, (list, tuple)) or len(color) != 3:
        raise ValueError("探针点颜色格式不对：%r" % (color,))
    tolerance = int(item[3]) if len(item) > 3 and item[3] is not None else DEFAULT_TOLERANCE
    size = int(item[4]) if len(item) > 4 and item[4] is not None else DEFAULT_BLOCK
    if size < 1:
        raise ValueError("探针点的 size 必须 >= 1：%r" % (size,))
    return (x, y, (int(color[0]), int(color[1]), int(color[2])), tolerance, size)


def parse_state_probes(raw):
    """把 state_probes.json 的内容归一成 `(specs, flat)`。

    支持两种格式：
    - v2：`{"version": 2, "offset": [...], "states": {状态: {"required": n, "points": [...]}}}`
    - 旧格式：顶层直接是 `{状态: [点...]}`，点按单像素解读、门槛沿用 `min(4, 点数)`。

    坏点（长度/颜色不对）跳过，不让一个点把整份文件废掉。
    """
    specs = {}
    flat = {}
    if not isinstance(raw, dict):
        return specs, flat
    if raw.get("version") == 2 and isinstance(raw.get("states"), dict):
        source = raw["states"]
        legacy = False
    else:
        source = raw
        legacy = True
    for state, value in source.items():
        if legacy:
            items = value if isinstance(value, (list, tuple)) else []
            required = min(4, len(items))
        else:
            if not isinstance(value, dict):
                continue
            items = value.get("points") or []
            required = value.get("required")
        points = []
        for item in items:
            try:
                points.append(_parse_point(item))
            except (TypeError, ValueError):
                continue
        if not points:
            continue
        if not isinstance(required, int) or required < 1:
            required = max(3, len(points) // 2)
        specs[str(state)] = {"required": required, "points": points,
                             "groups": _parse_groups(value, points, required, legacy)}
        flat[str(state)] = points
    return specs, flat


def _parse_groups(value, points, required, legacy):
    """解析「按常驻区分组」的门槛，返回 `[(门槛, 点数), ...]`；没有就整体当一组。

    分组的用处：竞技场等子页面可能只有大厅的底部栏而没有左侧栏，
    只卡总命中容易误判成大厅；分组后每个常驻区都得投到票。
    """
    whole = [(min(required, len(points)), len(points))]
    if legacy or not isinstance(value, dict):
        return whole
    raw_groups = value.get("groups")
    if not isinstance(raw_groups, (list, tuple)) or not raw_groups:
        return whole
    parsed = []
    consumed = 0
    for item in raw_groups:
        if not isinstance(item, dict):
            continue
        count = item.get("count")
        need = item.get("required")
        if not isinstance(count, int) or count < 1 or consumed >= len(points):
            continue
        count = min(count, len(points) - consumed)
        if not isinstance(need, int) or need < 1:
            need = max(1, count // 2)
        parsed.append((min(need, count), count))
        consumed += count
    if not parsed:
        return whole
    if consumed < len(points):                 # 文件里漏写的尾巴并进最后一组
        last_need, last_count = parsed[-1]
        parsed[-1] = (last_need, last_count + len(points) - consumed)
    return parsed


def _load_state_probes(path=None):
    """读 `state_probes.json`（缺文件/格式不对就当没校准，不抛异常）。"""
    global STATE_PROBES, STATE_SPECS
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "state_probes.json")
    try:
        import json
        with open(path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        STATE_SPECS, STATE_PROBES = parse_state_probes(raw)
    except (OSError, ValueError):
        STATE_PROBES, STATE_SPECS = {}, {}


_load_state_probes()


def render_pixels(hwnd):
    """取窗口像素，返回 (宽, 高, BGRA bytes)。"""
    return _printwindow_bits(hwnd)


def block_color(pixels, x, y, size=DEFAULT_BLOCK, offset=(0, 0)):
    """取内容坐标 (x, y) 为中心、size×size 块的平均色；块有任何部分出界返回 None。

    `pixels` 是 `(宽, 高, BGRA 自上而下字节)`；`offset` 是内容坐标 → 窗口像素的偏移。
    """
    width, height, bits = pixels
    span = max(int(size), 1)
    border = span // 2 if span > 1 else 0
    left = int(x + offset[0]) - border
    top = int(y + offset[1]) - border
    right = left + span
    bottom = top + span
    if left < 0 or top < 0 or right > width or bottom > height:
        return None
    if span == 1:
        index = (top * width + left) * 4
        return (bits[index + 2], bits[index + 1], bits[index])
    total_red = total_green = total_blue = 0
    for row in range(top, bottom):
        base = row * width
        for column in range(left, right):
            index = (base + column) * 4
            total_blue += bits[index]
            total_green += bits[index + 1]
            total_red += bits[index + 2]
    count = span * span
    return (total_red // count, total_green // count, total_blue // count)


def _probe_groups(spec, pixels, offset):
    """按「常驻区分组」逐组算命中，返回 `[(命中, 有效点, 门槛, 点数), ...]`。"""
    results = []
    index = 0
    for required, count in (spec.get("groups") or [(spec["required"], len(spec["points"]))]):
        chunk = spec["points"][index:index + count]
        index += count
        hits = 0
        total = 0
        for point in chunk:
            x, y, color, tolerance, size = point
            value = block_color(pixels, x, y, size, offset)
            if value is None:
                continue
            total += 1
            diff = (abs(value[0] - color[0]) + abs(value[1] - color[1])
                    + abs(value[2] - color[2]))
            if diff <= tolerance:
                hits += 1
        results.append((hits, total, int(required), count))
    return results


def _probe_hits(hwnd, state, pixels=None, offset=None):
    """算某状态的指纹命中；返回 `(命中数, 有效点数, 门槛)`；没配置指纹返回 `(0, 0, 0)`。"""
    spec = STATE_SPECS.get(state)
    if not spec or not spec["points"]:
        return 0, 0, 0
    if pixels is None:
        pixels = render_pixels(hwnd)
    if offset is None:
        offset = _content_offset(hwnd)
    groups = _probe_groups(spec, pixels, offset)
    hits = sum(item[0] for item in groups)
    total = sum(item[1] for item in groups)
    return hits, total, int(spec["required"])


def probe_state(hwnd, state, pixels=None, offset=None):
    """诊断用：返回 `(命中数, 有效点数, 门槛)`，超时时打印出来就知道是没切过去还是指纹过期。"""
    return _probe_hits(hwnd, state, pixels=pixels, offset=offset)


def probe_groups(hwnd, state, pixels=None, offset=None):
    """诊断用：分组命中详情 `[(命中, 有效点, 门槛, 点数), ...]`（没配置指纹时为空）。"""
    spec = STATE_SPECS.get(state)
    if not spec or not spec["points"]:
        return []
    if pixels is None:
        pixels = render_pixels(hwnd)
    if offset is None:
        offset = _content_offset(hwnd)
    return _probe_groups(spec, pixels, offset)


def match_state(hwnd, state, pixels=None, required=None, offset=None):
    """用指纹判断当前界面是否为目标状态；`pixels` 可复用同一次截图。

    没有该状态的指纹时返回 `None`（调用方会一直等到超时）；`required=None` 用文件里的门槛。
    有分组的按「每组都要够票」判定，避免子页面只命中某一类常驻区就被当成大厅。
    """
    spec = STATE_SPECS.get(state)
    if not spec or not spec["points"]:
        return None
    if pixels is None:
        pixels = render_pixels(hwnd)
    if offset is None:
        offset = _content_offset(hwnd)
    groups = _probe_groups(spec, pixels, offset)
    if required is not None:                   # 显式门槛：按总数判定（旧调用口径）
        hits = sum(item[0] for item in groups)
        return hits >= min(required, len(spec["points"]))
    valid_groups = 0
    for hits, total, need, count in groups:
        if total <= 0:                          # 整组越界（窗口尺寸变了）：不因此判失败
            continue
        valid_groups += 1
        if hits < min(need, count):
            return False
    # 全部组都越界时没有证据判定为目标界面，必须失败关闭，不能当作匹配成功
    return valid_groups > 0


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


def require_state(hwnd, state, timeout=3.0, log=print, assume=False, save_tag=None):
    """等界面切到 state；失败时把指纹命中情况说清楚。返回是否继续。

    `assume=True`（命令行 `--assume-lobby`）：确认就在这个界面时只告警、继续跑——
    后面每一步点击都会做状态校验，真点错会立刻中止并清场，不会闷头乱点。
    """
    ready, _elapsed = wait_for_state(hwnd, state, timeout=timeout, log=None)
    if ready:
        return True
    if save_tag:
        try:
            save_current(hwnd, save_tag)
        except Exception:  # noqa: BLE001 截图失败不影响判断
            pass
    hits, total, need = probe_state(hwnd, state)
    if need <= 0:
        log("没有「%s」的界面指纹：请先跑 tools/arena_rank/calibrate_states.py %s 校准。"
            % (state, state))
    else:
        log("没识别到「%s」界面：指纹命中 %d/%d（需要 %d）。" % (state, hits, total, need))
        try:
            groups = probe_groups(hwnd, state)
        except Exception:  # noqa: BLE001 诊断失败不影响判断
            groups = []
        if len(groups) > 1:
            log("    分区：" + "、".join("%d/%d（需 %d）" % (item[0], item[1], item[2])
                                        for item in groups))
    if not assume:
        log("如确认游戏就在这个界面，可加 --assume-lobby 继续（后面每步仍会校验界面），"
            "或跑 calibrate_states.py 重新校准指纹。")
        return False
    log("已按 --assume-lobby 继续（当作当前就在「%s」）。" % state)
    return True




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
