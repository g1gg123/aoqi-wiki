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


# ================================================================ 6. sweep / sweep_all / rank_capture Air 加固


def test_sweep_make_clicker_passes_top_and_falls_back_for_stubs(monkeypatch):
    from tools.arena_rank import sweep

    seen = []

    class _FullClicker(object):
        def __init__(self, target, top=None, foreground=False):
            seen.append((target, top, foreground))

    monkeypatch.setattr(sweep.ui, "Clicker", _FullClicker)
    sweep._make_clicker(20, top=10)
    sweep._make_clicker(20, top=10, foreground=True)
    assert seen == [(20, 10, False), (20, 10, True)]

    stub_seen = []

    class _StubClicker(object):
        def __init__(self, target):
            stub_seen.append(target)

    monkeypatch.setattr(sweep.ui, "Clicker", _StubClicker)
    sweep._make_clicker(20, top=10)
    assert stub_seen == [20]


def test_sweep_click_step_reactivates_and_foreground_fallbacks_on_last_retry(monkeypatch):
    from tools.arena_rank import sweep

    reactivations = []
    fg_clicks = []
    bg_clicks = []

    class _DummyClicker(object):
        foreground = False
        target = 20

        def click(self, x, y):
            bg_clicks.append((x, y))

    monkeypatch.setattr(sweep.ui, "wait_until_restored", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep.ui, "sleep", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep.ui, "save_current", lambda *_a, **_kw: "debug.bmp")
    monkeypatch.setattr(sweep, "_dismiss_unexpected", lambda *_a, **_kw: False)
    monkeypatch.setattr(sweep, "_reactivate_clicker", lambda hwnd, clicker: reactivations.append((hwnd, clicker.target)))

    def fake_fg_click(hwnd, x, y, log=None):
        fg_clicks.append((hwnd, x, y))
        return True

    monkeypatch.setattr(sweep, "_foreground_click_once", fake_fg_click)
    # 前 4 次失败，第 5 次（最后一次重试，走前台兜底）成功
    calls = {"n": 0}

    def fake_wait(hwnd, state, timeout=20.0, log=None):
        calls["n"] += 1
        return (calls["n"] >= 9, 0.1)

    monkeypatch.setattr(sweep.ui, "wait_for_state", fake_wait)

    step = {"kind": "click", "x": 764, "y": 60, "wait": 0.1,
            "note": "关闭第 1 名守阵弹窗", "expect": "arena_detail",
            "timeout": 2.0, "retry": True, "retry_mode": "wait"}
    ok, _elapsed = sweep._do_click_step(_DummyClicker(), 100, step, lambda _m: None)
    assert ok is True
    assert len(reactivations) == 4
    assert fg_clicks == [(100, 764, 60)]
    assert len(bg_clicks) == 4


def test_sweep_turn_page_reactivates_and_foreground_fallbacks(monkeypatch):
    from tools.arena_rank import sweep

    reactivations = []
    fg_clicks = []
    bg_clicks = []

    class _DummyClicker(object):
        foreground = False
        target = 20

        def click(self, x, y):
            bg_clicks.append((x, y))

    monkeypatch.setattr(sweep.ui, "wait_until_restored", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep.ui, "sleep", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep.ui, "wait_for_state", lambda *_a, **_kw: (True, 0.1))
    monkeypatch.setattr(sweep, "_reactivate_clicker", lambda hwnd, clicker: reactivations.append(hwnd))
    monkeypatch.setattr(sweep, "_foreground_click_once",
                        lambda hwnd, x, y, log=None: fg_clicks.append((hwnd, x, y)) or True)

    sigs = iter([(1, 1, 1), (1, 1, 1), (1, 1, 1), (9, 9, 9)])
    monkeypatch.setattr(sweep.ui, "page_signature", lambda *_a, **_kw: next(sigs))

    step = {"kind": "page", "x": 553, "y": 506, "wait": 0.5,
            "note": "下一页", "expect": "paiwei_rank", "indicator": (470, 488, 560, 520)}
    assert sweep._turn_page(_DummyClicker(), 100, step, lambda _m: None) is True
    assert reactivations == [100, 100]
    assert len(bg_clicks) == 2
    assert fg_clicks == [(100, 543, 506)]


def test_sweep_all_logs_window_and_saves_tag_on_lobby_check(monkeypatch, capsys):
    from tools.arena_rank import sweep_all

    captured = {}

    def fake_gate(hwnd, state, **kwargs):
        captured.update(kwargs)
        return False

    monkeypatch.setattr(sweep_all.capture, "is_admin", lambda: True)
    monkeypatch.setattr(sweep_all.win32, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(sweep_all.win32, "find_window", lambda title=None: 500)
    monkeypatch.setattr(sweep_all.win32, "window_title", lambda hwnd: "Air奥奇传说")
    monkeypatch.setattr(sweep_all.win32, "client_size", lambda hwnd: (960, 600))
    monkeypatch.setattr(sweep_all.ui, "wait_until_restored", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep_all.ui, "viewport_size", lambda hwnd: (960, 560))
    monkeypatch.setattr(sweep_all.ui, "find_cef_target", lambda hwnd: 503)
    monkeypatch.setattr(sweep_all.ui, "require_viewport", lambda size: None)
    monkeypatch.setattr(sweep_all.ui, "require_state", fake_gate)

    assert sweep_all.main(["--title", "Air奥奇传说", "--foreground"]) == 2
    out = capsys.readouterr().out
    assert "Air奥奇传说" in out
    assert "目标=503" in out
    assert "游戏视口 960x560" in out
    assert captured.get("save_tag") == "not-lobby"


def test_rank_capture_check_prints_target_and_offset(monkeypatch, capsys):
    from tools.arena_rank import rank_capture

    monkeypatch.setattr(rank_capture.capture, "is_admin", lambda: False)
    monkeypatch.setattr(rank_capture.win32, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(rank_capture.win32, "find_window", lambda title=None: 500)
    monkeypatch.setattr(rank_capture.win32, "window_title", lambda hwnd: "Air奥奇传说")
    monkeypatch.setattr(rank_capture.win32, "client_size", lambda hwnd: (960, 600))
    monkeypatch.setattr(rank_capture.ui, "viewport_size", lambda hwnd: (960, 560))
    monkeypatch.setattr(rank_capture.ui, "find_cef_target", lambda hwnd: 503)
    monkeypatch.setattr(rank_capture.ui, "viewport_client_offset", lambda hwnd: (0, 40))
    monkeypatch.setattr(rank_capture.ui, "probe_state", lambda hwnd, state: (10, 11, 5))

    assert rank_capture.do_check("Air奥奇传说") == 0
    out = capsys.readouterr().out
    assert "Air奥奇传说" in out
    assert "目标=503" in out
    assert "舞台偏移 (0, 40)" in out
    assert "大厅指纹：命中 10/11（需要 5）" in out


def test_sweep_all_caps_remaining_arena_zones_instead_of_skipping(monkeypatch, tmp_path):
    """第 1 个战区检测到「更多排名」翻页重复 bug 时，后续 5 个战区改为只抓前 14 名，不再整区跳过。"""
    import json
    from tools.arena_rank import sweep, sweep_all

    monkeypatch.setattr(sweep_all.capture, "is_admin", lambda: True)
    monkeypatch.setattr(sweep_all.win32, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(sweep_all.win32, "find_window", lambda title=None: 500)
    monkeypatch.setattr(sweep_all.win32, "window_title", lambda hwnd: "Air奥奇传说")
    monkeypatch.setattr(sweep_all.win32, "client_size", lambda hwnd: (960, 600))
    monkeypatch.setattr(sweep_all.ui, "wait_until_restored", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep_all.ui, "viewport_size", lambda hwnd: (960, 560))
    monkeypatch.setattr(sweep_all.ui, "find_cef_target", lambda hwnd: 503)
    monkeypatch.setattr(sweep_all.ui, "require_viewport", lambda size: None)
    monkeypatch.setattr(sweep_all.ui, "require_state", lambda *_a, **_kw: True)
    monkeypatch.setattr(sweep_all.ui, "wait_for_state", lambda *_a, **_kw: (True, 0.0))
    monkeypatch.setattr(sweep_all.time, "sleep", lambda *_a: None)

    seen = []

    def fake_run_one(job, out_dir, ports, raw_dir=None, assume_lobby=False, shot_dir=None,
                     title=None, foreground=False, click_top=None):
        seen.append((job["name"], job["mode"], job["top"], click_top))
        # 第一个战区返回 36 条重复守阵（模拟翻页 bug），其余返回 0
        dups = 36 if len(seen) == 1 else 0
        return ("p.pcapng", "d.json", 0, dups)

    monkeypatch.setattr(sweep_all, "run_one", fake_run_one)

    code = sweep_all.main(["--out", str(tmp_path), "--start-delay", "0"])
    assert code == 0
    # 7 个任务全部执行，没有整区跳过
    assert len(seen) == 7
    assert seen[0] == ("竞技场-经典-战区1", "arena", 50, None)
    for item in seen[1:6]:
        assert item[1] == "arena" and item[2] == 50 and item[3] == sweep.ARENA_CLICKABLE_MAX_RANK
    assert seen[6] == ("排位赛-传说榜前100", "paiwei", 100, None)

    summary = json.loads((tmp_path / "sweep-all-summary.json").read_text(encoding="utf-8"))
    assert len(summary) == 7
    assert all(not item.get("skipped") for item in summary)
    assert all(item.get("capped_top") == sweep.ARENA_CLICKABLE_MAX_RANK for item in summary[1:6])


# ================================================================ 7. mem_capture Air 内存与标题透传


def test_mem_capture_collector_keeps_large_root_pid_and_refreshes_children(monkeypatch):
    from tools.arena_rank import mem_capture

    root_pid = 5000
    child_pid = 5001
    descendants = [root_pid]
    sizes = {root_pid: 1300 * 1048576, child_pid: 80 * 1048576}

    monkeypatch.setattr(mem_capture, "list_descendant_pids", lambda _pid: list(descendants))
    monkeypatch.setattr(mem_capture, "_open_process", lambda pid: int(pid) if pid in sizes else 0)
    monkeypatch.setattr(mem_capture.kernel32, "CloseHandle", lambda _h: 1)
    monkeypatch.setattr(mem_capture, "iter_readable_regions",
                        lambda handle, _w=True: [(0x400000, sizes[handle])])
    monkeypatch.setattr(mem_capture, "read_region", lambda _h, _b, _s: None)

    collector = mem_capture.MemoryFrameCollector(root_pid, log=None)
    assert collector.max_pid_writable_mb == 1024
    assert collector.max_region_mb == 16.0
    assert collector.pids == [root_pid]
    assert collector.hot_only_pids == {root_pid}

    # 登录后新增子进程：full=True 时自动发现
    descendants.append(child_pid)
    collector.scan_once(full=True)
    assert child_pid in collector.pids


def test_mem_capture_main_passes_title_to_find_window_pid(monkeypatch):
    from tools.arena_rank import mem_capture

    seen = []
    monkeypatch.setattr(mem_capture, "find_window_pid",
                        lambda title=None: seen.append(title) or None)
    assert mem_capture.main(["--title", "Air奥奇传说", "--seconds", "0.1"]) == 2
    assert seen == ["Air奥奇传说"]
