# -*- coding: utf-8 -*-
"""Air奥奇传说 与 My奥奇传说Pro 双端兼容层单元测试（不依赖真实桌面解屏）。"""
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _bgra_frame(width, height, fill_rgb=(0, 0, 0), patch_box=None, patch_rgb=(120, 80, 40)):
    """构造 32 位 BGRA 自上而下测试像素帧。"""
    b, g, r = fill_rgb[2], fill_rgb[1], fill_rgb[0]
    row = bytes([b, g, r, 255]) * width
    buf = bytearray(row * height)
    if patch_box is not None:
        pb, pg, pr = patch_rgb[2], patch_rgb[1], patch_rgb[0]
        x0, y0, x1, y1 = patch_box
        for y in range(max(0, y0), min(height, y1)):
            for x in range(max(0, x0), min(width, x1)):
                idx = (y * width + x) * 4
                buf[idx:idx + 4] = bytes((pb, pg, pr, 255))
    return width, height, bytes(buf)


# ================================================================ 1. 窗口查找与过滤


def test_find_window_auto_detects_air_and_ignores_dialog(monkeypatch):
    from tools.arena_rank import win32

    windows = [
        (101, "Air奥奇传说 · 客户端没有响应", "Aoqi.Dialog"),
        (102, "air-aoqi", "CabinetWClass"),
        (103, "Air奥奇传说", "Aoqi.RustHost"),
    ]
    sizes = {101: (540, 252), 102: (800, 600), 103: (960, 600)}
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    monkeypatch.setattr(win32, "list_windows", lambda part="": [
        item for item in windows if not part or part.lower() in item[1].lower()
    ])
    monkeypatch.setattr(win32, "client_size", lambda hwnd: sizes[hwnd])

    assert win32.find_window() == 103


def test_find_window_prefers_my_aoqi_then_explicit_air(monkeypatch):
    from tools.arena_rank import win32

    windows = [
        (201, "Air奥奇传说", "Aoqi.RustHost"),
        (202, "My奥奇传说Pro 3.5.0", "Chrome_WidgetWin_1"),
    ]
    sizes = {201: (960, 600), 202: (960, 560)}
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    monkeypatch.setattr(win32, "list_windows", lambda part="": [
        item for item in windows if not part or part.lower() in item[1].lower()
    ])
    monkeypatch.setattr(win32, "client_size", lambda hwnd: sizes[hwnd])

    assert win32.find_window() == 202
    assert win32.find_window("Air奥奇传说") == 201

    monkeypatch.setenv("AOQI_WINDOW_TITLE", "Air奥奇传说")
    assert win32.find_window() == 201


# ================================================================ 2. 渲染子窗口与掉帧句柄切换


def test_find_cef_target_skips_offscreen_webview_and_picks_ruffle(monkeypatch):
    from tools.arena_rank import ui

    children = {
        300: [301, 302, 303, 304],
    }
    meta = {
        # 顶部 40px 工具栏
        301: {"vis": True, "rect": (100, 100, 960, 40), "cls": "Aoqi.RustHost", "title": "功能面板"},
        # 960x560 游戏主容器
        302: {"vis": True, "rect": (100, 140, 960, 560), "cls": "Aoqi.RustHost", "title": ""},
        # Ruffle 游戏窗口（正在屏幕内）
        303: {"vis": True, "rect": (100, 140, 960, 560), "cls": "Aoqi.RustHost", "title": "Ruffle"},
        # 停放到屏幕外的 WebView2，注意 IsWindowVisible 仍是 True
        304: {"vis": True, "rect": (-31586, -32302, 960, 560), "cls": "Chrome_WidgetWin_0", "title": "Chrome Legacy Window"},
    }

    monkeypatch.setattr(ui, "_enum_child_windows", lambda top: list(children.get(top, ())))
    monkeypatch.setattr(ui, "_window_rect", lambda h: meta[h]["rect"])
    monkeypatch.setattr(ui, "_class_name", lambda h: meta[h]["cls"])
    monkeypatch.setattr(ui, "_window_title", lambda h: meta[h]["title"])

    class _User32(object):
        def IsWindowVisible(self, h):
            return meta[h]["vis"]

    monkeypatch.setattr(ui, "user32", _User32())
    assert ui.find_cef_target(300) == 303

    # 登录态切回在屏 WebView2 时，优先选在屏的 Chrome_WidgetWin_0
    meta[304]["rect"] = (100, 140, 960, 560)
    assert ui.find_cef_target(300) == 304


def test_clicker_refresh_when_target_moves_offscreen(monkeypatch):
    from tools.arena_rank import ui

    monkeypatch.setattr(ui, "background_activate", lambda _h: None)
    monkeypatch.setattr(ui, "find_cef_target", lambda top: 402)
    rects = {401: (-31586, -32302, 960, 560), 402: (100, 140, 960, 560)}
    monkeypatch.setattr(ui, "_window_rect", lambda h: rects[h])
    posted = []

    class _User32(object):
        def IsWindow(self, h):
            return h in (401, 402)

        def IsWindowVisible(self, h):
            return True

        def GetWindowRect(self, h, _ptr):
            return 1

        def PostMessageW(self, h, *_args):
            posted.append(h)
            return 1

    monkeypatch.setattr(ui, "user32", _User32())
    clicker = ui.Clicker(401, top=400)
    clicker.click(50, 60, settle=0)
    assert clicker.target == 402
    assert posted and set(posted) == {402}


# ================================================================ 3. 视口偏移（Air 960x600 -> 960x560 +0,+40）


def test_air_viewport_offset_and_content_offset(monkeypatch):
    from tools.arena_rank import ui, win32
    from tools.trial_auto import ui_trial

    monkeypatch.setattr(ui, "find_cef_target", lambda hwnd: 502 if hwnd == 500 else 602)
    sizes = {500: (960, 600), 502: (960, 560), 600: (960, 560), 602: (960, 560)}
    screen0 = {500: (100, 200), 502: (100, 240), 600: (300, 300), 602: (300, 300)}
    win_rects = {500: (92, 169, 976, 639), 600: (292, 269, 976, 599)}

    monkeypatch.setattr(win32, "client_size", lambda h: sizes[h])
    monkeypatch.setattr(win32, "client_to_screen", lambda h, x, y: (screen0[h][0] + x, screen0[h][1] + y))
    monkeypatch.setattr(ui, "_window_rect", lambda h: win_rects[h])

    # Air奥奇：顶层 960x600，舞台偏移 (0, 40)，有效视口 960x560，窗内偏移 (8, 71)
    assert ui.viewport_client_offset(500) == (0, 40)
    assert ui.viewport_size(500) == (960, 560)
    assert ui.game_to_client(500, 120, 80) == (120, 120)
    assert ui.game_to_screen(500, 120, 80) == (220, 320)
    assert ui._content_offset(500) == (8, 71)
    assert ui_trial._content_offset(500) == (8, 71)

    # My奥奇：顶层 960x560，偏移 (0, 0)，窗内偏移 (8, 31)
    assert ui.viewport_client_offset(600) == (0, 0)
    assert ui.viewport_size(600) == (960, 560)
    assert ui.game_to_client(600, 120, 80) == (120, 80)
    assert ui._content_offset(600) == (8, 31)
    assert ui_trial._content_offset(600) == (8, 31)


def test_foreground_click_paste_and_wheel_use_viewport_offset(monkeypatch):
    from tools.arena_rank import ui, win32
    from tools.trial_auto import bonus, paste

    monkeypatch.setattr(ui, "viewport_client_offset", lambda h: (0, 40) if h == 700 else (0, 0))
    monkeypatch.setattr(win32, "client_to_screen", lambda h, x, y: (1000 + x, 200 + y))
    clicks = []
    monkeypatch.setattr(win32, "click_client", lambda h, x, y, settle=0.05: clicks.append((h, x, y)))

    # Clicker foreground=True 自动加 +40
    clicker = ui.Clicker(701, top=700, foreground=True)
    clicker.click(300, 150, settle=0)
    assert clicks[-1] == (700, 300, 190)

    # paste._foreground_ctrl_v 自动加 +40
    monkeypatch.setattr(paste, "_prepare_ctypes", lambda: None)
    monkeypatch.setattr(paste, "set_clipboard_text", lambda _t: None)
    monkeypatch.setattr(paste, "_send_ctrl_v", lambda: None)
    monkeypatch.setattr(paste, "_restore_foreground", lambda *_a, **_kw: None)
    monkeypatch.setattr(win32, "force_foreground", lambda h: True)

    class _PasteU32(object):
        def GetForegroundWindow(self):
            return 999

    monkeypatch.setattr(paste, "_user32", lambda: _PasteU32())
    paste._foreground_ctrl_v(701, (210, 110), "ABC", top_hwnd=700)
    assert clicks[-1] == (700, 210, 150)

    # bonus.foreground_wheel 屏幕坐标使用 game_to_screen（加 +40）
    import ctypes
    moved = []

    class _FakeUser32(object):
        def __init__(self):
            class _Fn(object):
                restype = None
                argtypes = None
            self.GetForegroundWindow = lambda: 999
            self.SetForegroundWindow = lambda h: True
            self.GetCursorPos = lambda ptr: True
            self.SetCursorPos = lambda x, y: moved.append((x, y)) or True
            self.mouse_event = lambda *a: None

    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: _FakeUser32())
    bonus.foreground_wheel(700, (400, 100), notches=1, settle=0)
    assert moved[0] == (1400, 340)


# ================================================================ 4. PrintWindow 黑屏回退 BitBlt


def test_render_pixels_fallbacks_to_bitblt_when_viewport_black(monkeypatch):
    from tools.arena_rank import ui, win32

    black_frame = _bgra_frame(976, 639, fill_rgb=(0, 0, 0))
    bitblt_frame = _bgra_frame(976, 639, fill_rgb=(0, 0, 0),
                               patch_box=(100, 100, 800, 500), patch_rgb=(30, 90, 180))

    monkeypatch.setattr(ui, "_printwindow_bits", lambda h: black_frame)
    monkeypatch.setattr(ui, "_content_offset", lambda h: (8, 71))
    monkeypatch.setattr(win32, "is_minimized", lambda h: False)
    monkeypatch.setattr(win32, "capture_window_bits", lambda h: bitblt_frame)

    class _U32(object):
        def IsWindowVisible(self, h):
            return True

    monkeypatch.setattr(ui, "user32", _U32())
    assert ui.render_pixels(800) == bitblt_frame

    # 窗口最小化时不回退 BitBlt
    monkeypatch.setattr(win32, "is_minimized", lambda h: True)
    assert ui.render_pixels(800) == black_frame


def test_render_pixels_keeps_printwindow_when_non_black(monkeypatch):
    from tools.arena_rank import ui, win32

    normal = _bgra_frame(976, 599, fill_rgb=(0, 0, 0),
                         patch_box=(120, 80, 500, 480), patch_rgb=(10, 20, 30))
    called = []
    monkeypatch.setattr(ui, "_printwindow_bits", lambda h: normal)
    monkeypatch.setattr(ui, "_content_offset", lambda h: (8, 31))
    monkeypatch.setattr(win32, "capture_window_bits", lambda h: called.append(h) or normal)

    assert ui.render_pixels(801) == normal
    assert called == []


# ================================================================ 5. 下游工具与启动器发现


def test_mem_capture_find_window_pid_uses_win32_find_window(monkeypatch):
    import ctypes
    from tools.arena_rank import mem_capture, win32

    monkeypatch.setattr(win32, "find_window", lambda part=None: 909)

    class _U32(object):
        def GetWindowThreadProcessId(self, hwnd, pid_ptr):
            assert hwnd == 909
            ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.wintypes.DWORD))[0] = 4321
            return 1

    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: _U32())
    assert mem_capture.find_window_pid() == 4321

    monkeypatch.setattr(win32, "find_window", lambda part=None: (_ for _ in ()).throw(win32.Win32Error("none")))
    assert mem_capture.find_window_pid() is None


def test_mem_auto_find_exe_supports_my_and_air(tmp_path):
    from tools.arena_rank import mem_auto

    air_dir = tmp_path / "air"
    air_dir.mkdir()
    air_exe = air_dir / "Air奥奇传说.exe"
    air_exe.write_bytes(b"MZ")
    assert mem_auto._find_exe(str(air_dir)) == (str(air_dir), str(air_exe))

    my_dir = tmp_path / "my"
    my_dir.mkdir()
    my_exe = my_dir / "My奥奇传说Pro 3.5.0.exe"
    my_exe.write_bytes(b"MZ")
    assert mem_auto._find_exe(str(my_dir)) == (str(my_dir), str(my_exe))


def test_run_batch_build_deps_passes_foreground_flag(monkeypatch):
    from tools.trial_auto import run_batch

    created = []

    class _FakeClicker(object):
        def __init__(self, target, top=None, foreground=False):
            created.append((target, top, foreground))

    monkeypatch.setattr(run_batch.ui, "Clicker", _FakeClicker)
    _deps, _cleanup = run_batch._build_deps(
        10, 20, "tmp/out", "wm_char", lambda _m: None, {}, foreground=True,
    )
    assert created == [(20, 10, True)]

    created.clear()
    _deps2, _cleanup2 = run_batch._build_deps(
        10, 20, "tmp/out", "wm_char", lambda _m: None, {},
    )
    assert created == [(20, 10, False)]
