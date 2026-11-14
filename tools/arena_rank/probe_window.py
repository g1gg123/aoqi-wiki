# -*- coding: utf-8 -*-
"""探测 My 登录器窗口结构，验证「后台投递鼠标消息」是否可行。

用法（普通权限）：
    python tools/arena_rank/probe_window.py tree            # 打印进程窗口树
    python tools/arena_rank/probe_window.py shot --out x.bmp
    python tools/arena_rank/probe_window.py hover --x 400 --y 300 --out tmp/hover
    python tools/arena_rank/probe_window.py click --x 400 --y 300 --out tmp/click
    python tools/arena_rank/probe_window.py diff a.bmp b.bmp

后台点击的原理：SendInput 只能点「屏幕上最前面的窗口」，而后台模式改为
向 CEF 的渲染子窗口（Chrome_RenderWidgetHostHWND 一类）PostMessage：
WM_MOUSEMOVE → WM_LBUTTONDOWN → WM_LBUTTONUP，不抢前台、不移动鼠标。
本工具只做无副作用的探测：hover 测试只发 WM_MOUSEMOVE，click 前可用 --dry-run。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from arena_rank import win32
except ImportError:
    import win32  # type: ignore

user32 = ctypes.windll.user32
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEACTIVATE = 0x0021
WM_ACTIVATE = 0x0006
WM_SETFOCUS = 0x0007
WM_PRINT = 0x0317
WM_PRINTCLIENT = 0x0318
PRF_CLIENT = 0x00000004
PRF_CHILDREN = 0x00000010
PRF_ERASEBKGND = 0x00000008
PRF_NONCLIENT = 0x00000002


def _mk_lparam(x, y):
    return (int(y) << 16) | (int(x) & 0xFFFF)


def window_process_id(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_rect(hwnd):
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def window_text(hwnd):
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def list_child_windows(parent):
    result = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _callback(hwnd, _lparam):
        result.append(hwnd)
        user32.EnumChildWindows(hwnd, _callback, 0)
        return True

    for child in _iter_direct_children(parent):
        result.append(child)
    return result


def _iter_direct_children(parent):
    children = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _callback(hwnd, _lparam):
        children.append(hwnd)
        return True

    user32.EnumChildWindows(parent, _callback, 0)
    return children


def print_tree(hwnd, depth=0, max_depth=6):
    if depth > max_depth:
        return
    parent = user32.GetParent(hwnd)
    rect = window_rect(hwnd)
    visible = bool(user32.IsWindowVisible(hwnd))
    enabled = bool(user32.IsWindowEnabled(hwnd))
    cls = class_name(hwnd)
    title = window_text(hwnd)
    pid = window_process_id(hwnd)
    indent = "  " * depth
    print("%s%s %r pid=%d 可见=%s 可用=%s 位置=(%d,%d) 大小=%dx%d"
          % (indent, cls, title[:40], pid, visible, enabled, rect[0], rect[1], rect[2], rect[3]))


def find_candidates(hwnd):
    """在窗口树里找最可能的 CEF 渲染窗口（接收鼠标消息的目标）。"""
    candidates = []
    stack = [hwnd]
    while stack:
        current = stack.pop()
        for child in _iter_direct_children(current):
            stack.append(child)
            cls = class_name(child).lower()
            if ("renderwidget" in cls or "chrome_widgetwin" in cls
                    or "intermediated3d" in cls or "renderer" in cls):
                candidates.append(child)
    return candidates


def _import_ui():
    try:
        from tools.arena_rank import ui
        return ui
    except ImportError:
        try:
            from arena_rank import ui
            return ui
        except ImportError:
            import ui  # type: ignore
            return ui


def find_browser_window(hwnd):
    """找前景可见的游戏渲染子窗口（CEF 或 Ruffle）；屏蔽移到屏外 (-31586) 的停放窗口。"""
    ui = _import_ui()

    stack = [hwnd]
    widget_wins = []
    while stack:
        current = stack.pop()
        for child in _iter_direct_children(current):
            stack.append(child)
            if not user32.IsWindowVisible(child):
                continue
            left, top, width, height = window_rect(child)
            if left <= ui.OFFSCREEN_COORD_THRESHOLD or top <= ui.OFFSCREEN_COORD_THRESHOLD:
                continue
            if width < 100 or height < 100:
                continue
            cls = class_name(child).lower()
            title = window_text(child).strip().lower()
            if cls.startswith("chrome_widgetwin") or title == "ruffle":
                widget_wins.append(child)
    best = ui.find_cef_target(hwnd)
    if best != hwnd:
        return best, widget_wins
    if widget_wins:
        return widget_wins[0], widget_wins
    return hwnd, []


def post_move(hwnd, x, y):
    user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, _mk_lparam(x, y))


def post_click(hwnd, x, y, hold_ms=30):
    lparam = _mk_lparam(x, y)
    post_move(hwnd, x, y)
    time.sleep(0.05)
    user32.PostMessageW(hwnd, WM_LBUTTONDOWN, 0x0001, lparam)
    time.sleep(hold_ms / 1000.0)
    user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam)


def capture_printwindow(hwnd, path):
    """用 PrintWindow(PW_RENDERFULLCONTENT) 截窗口，窗口被遮挡也能尝试。"""
    rect = window_rect(hwnd)
    width, height = rect[2], rect[3]
    if width <= 0 or height <= 0:
        raise win32.Win32Error("窗口尺寸异常")
    user32.SetProcessDPIAware()
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = ctypes.windll.gdi32.CreateCompatibleDC(hwnd_dc)
    bitmap = ctypes.windll.gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old = ctypes.windll.gdi32.SelectObject(mem_dc, bitmap)
    try:
        # PW_RENDERFULLCONTENT = 2
        ok = user32.PrintWindow(hwnd, mem_dc, 2)
        if not ok:
            raise win32.Win32Error("PrintWindow 失败")
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0,
                             width * height * 4, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(width * height * 4)
        if not ctypes.windll.gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf, header, 0):
            raise win32.Win32Error("GetDIBits 失败")
        win32._write_bmp(path, width, height, buf.raw)  # noqa: SLF001 原型工具复用
        return path
    finally:
        ctypes.windll.gdi32.SelectObject(mem_dc, old)
        ctypes.windll.gdi32.DeleteObject(bitmap)
        ctypes.windll.gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def read_bmp_pixels(path):
    """读 32 位 BMP，返回 (宽, 高, bytes BGRA 自上而下)。兼容上下两种行序。"""
    with open(path, "rb") as stream:
        data = stream.read()
    if data[:2] != b"BM":
        raise ValueError("不是 BMP：%s" % path)
    width = struct.unpack_from("<i", data, 18)[0]
    height = struct.unpack_from("<i", data, 22)[0]
    bpp = struct.unpack_from("<H", data, 28)[0]
    if bpp != 32:
        raise ValueError("只支持 32 位 BMP")
    offset = struct.unpack_from("<I", data, 10)[0]
    pixels = data[offset:offset + width * abs(height) * 4]
    if len(pixels) != width * abs(height) * 4:
        raise ValueError("BMP 像素数据不完整")
    if height > 0:  # 正高度 = 自下而上，翻成自上而下
        rows = [pixels[y * width * 4:(y + 1) * width * 4] for y in range(height)]
        pixels = b"".join(reversed(rows))
    return width, abs(height), pixels


def diff_bmp(path_a, path_b, threshold=8):
    """比较两张 BMP，返回差异像素数与差异边界。"""
    width_a, height_a, pixels_a = read_bmp_pixels(path_a)
    width_b, height_b, pixels_b = read_bmp_pixels(path_b)
    if (width_a, height_a) != (width_b, height_b):
        return {"error": "尺寸不同：%dx%d vs %dx%d" % (width_a, height_a, width_b, height_b)}
    changed = 0
    min_x, min_y, max_x, max_y = width_a, height_a, -1, -1
    for index in range(0, len(pixels_a), 4):
        blue, green, red = pixels_a[index], pixels_a[index + 1], pixels_a[index + 2]
        blue_b, green_b, red_b = pixels_b[index], pixels_b[index + 1], pixels_b[index + 2]
        if (abs(blue - blue_b) + abs(green - green_b) + abs(red - red_b)) > threshold:
            changed += 1
            pixel = index // 4
            x, y = pixel % width_a, pixel // width_a
            min_x, min_y = min(min_x, x), min(min_y, y)
            max_x, max_y = max(max_x, x), max(max_y, y)
    return {"changed": changed, "total": width_a * height_a,
            "ratio": changed / float(width_a * height_a),
            "bbox": None if max_x < 0 else (min_x, min_y, max_x, max_y)}


def cmd_tree(args):
    ui = _import_ui()

    win32.enable_dpi_awareness()
    hwnd = win32.find_window(args.title)
    print("顶层窗口（游戏视口=%s，客户区偏移=%s）："
          % (ui.viewport_size(hwnd), ui.viewport_client_offset(hwnd)))
    print_tree(hwnd)
    candidates = find_candidates(hwnd)
    print("\n候选输入窗口（渲染子窗口）：")
    for candidate in candidates:
        print_tree(candidate, depth=1)
    browser, all_widget = find_browser_window(hwnd)
    print("\n首选渲染窗口：hwnd=%s class=%s；可见在屏候选共 %d 个"
          % (browser, class_name(browser), len(all_widget)))
    return 0


def _attach(args):
    ui = _import_ui()

    win32.enable_dpi_awareness()
    hwnd = win32.find_window(args.title)
    print("顶层窗口：%r class=%s 客户区=%s 游戏视口=%s"
          % (window_text(hwnd), class_name(hwnd), win32.client_size(hwnd), ui.viewport_size(hwnd)))
    return hwnd


def cmd_shot(args):
    hwnd = _attach(args)
    out = args.out or "tmp/arena-rank-probe.bmp"
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    if args.printwindow:
        capture_printwindow(hwnd, out)
    else:
        win32.screenshot(hwnd, out)
    print("截图 → %s" % out)
    return 0


def cmd_hover(args):
    hwnd = _attach(args)
    browser, widgets = find_browser_window(hwnd)
    target = widgets[0] if widgets else browser
    print("后台投递目标：hwnd=%s class=%s" % (target, class_name(target)))
    out_dir = args.out or "tmp/hover"
    os.makedirs(out_dir, exist_ok=True)
    before = os.path.join(out_dir, "before.bmp")
    after = os.path.join(out_dir, "after.bmp")
    if args.printwindow:
        capture_printwindow(target, before)
    else:
        win32.screenshot(hwnd, before)
    post_move(target, args.x, args.y)
    time.sleep(args.wait)
    if args.printwindow:
        capture_printwindow(target, after)
    else:
        win32.screenshot(hwnd, after)
    result = diff_bmp(before, after)
    print("WM_MOUSEMOVE 后台投递后画面差异：%s" % result)
    return 0


def cmd_click(args):
    hwnd = _attach(args)
    browser, widgets = find_browser_window(hwnd)
    target = widgets[0] if widgets else browser
    print("后台投递目标：hwnd=%s class=%s；点击 (%d,%d)"
          % (target, class_name(target), args.x, args.y))
    if args.dry_run:
        print("dry-run：不发送消息。")
        return 0
    out_dir = args.out or "tmp/click"
    os.makedirs(out_dir, exist_ok=True)
    before = os.path.join(out_dir, "before.bmp")
    after = os.path.join(out_dir, "after.bmp")
    if args.printwindow:
        capture_printwindow(target, before)
    else:
        win32.screenshot(hwnd, before)
    post_click(target, args.x, args.y)
    time.sleep(args.wait)
    if args.printwindow:
        capture_printwindow(target, after)
    else:
        win32.screenshot(hwnd, after)
    print("WM_LBUTTONDOWN/UP 后台投递后画面差异：%s" % diff_bmp(before, after))
    return 0


def cmd_diff(args):
    print(diff_bmp(args.a, args.b))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="探测登录器窗口结构 / 验证后台点击")
    parser.add_argument("--title", default=None)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("tree")
    shot = sub.add_parser("shot")
    shot.add_argument("--out", default=None)
    shot.add_argument("--printwindow", action="store_true")
    hover = sub.add_parser("hover")
    hover.add_argument("--x", type=int, required=True)
    hover.add_argument("--y", type=int, required=True)
    hover.add_argument("--wait", type=float, default=0.6)
    hover.add_argument("--out", default=None)
    hover.add_argument("--printwindow", action="store_true")
    click = sub.add_parser("click")
    click.add_argument("--x", type=int, required=True)
    click.add_argument("--y", type=int, required=True)
    click.add_argument("--wait", type=float, default=1.2)
    click.add_argument("--out", default=None)
    click.add_argument("--printwindow", action="store_true")
    click.add_argument("--dry-run", action="store_true")
    diff = sub.add_parser("diff")
    diff.add_argument("a")
    diff.add_argument("b")
    args = parser.parse_args(argv)
    handlers = {"tree": cmd_tree, "shot": cmd_shot, "hover": cmd_hover,
                "click": cmd_click, "diff": cmd_diff}
    return handlers[args.action](args)


if __name__ == "__main__":
    sys.exit(main())
