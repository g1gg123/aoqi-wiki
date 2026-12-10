# -*- coding: utf-8 -*-
"""aoqi_maa.air_driver 单测：全程假后端，不依赖真实窗口。"""
import os
import struct

import numpy as np
import pytest

import aoqi_maa.air_driver as drv
from aoqi_maa.air_driver import (
    AirDriver,
    AirDriverError,
    AirWindowMinimizedError,
    is_black_frame,
)

TOP = 101
CHILD = 202


class FakeBackend(object):
    """可编程假 Win32 后端：窗口表、子窗口表与消息记录都可控。"""

    def __init__(self, top_size=(960, 600)):
        self.top_size = top_size
        self.tops = [(TOP, "Air奥奇传说", "Aoqi.RustHost")]
        self.children = [CHILD]
        self.titles = {TOP: "Air奥奇传说", CHILD: "Ruffle"}
        self.classes = {TOP: "Aoqi.RustHost", CHILD: "Aoqi.RustHost"}
        self.rects = {TOP: (100, 100, 1000, 640), CHILD: (100, 140, 960, 560)}
        self.client_sizes = {TOP: top_size, CHILD: (960, 560)}
        self.visible = {TOP: True, CHILD: True}
        self.windows = {TOP, CHILD, 303}
        self.minimized = False
        self.messages = []
        self.frame_bgra = None  # (w, h, bytes)；None 时现生成测试帧

    def list_top_windows(self):
        return list(self.tops)

    def enum_children(self, top_hwnd):
        return list(self.children)

    def window_title(self, hwnd):
        return self.titles.get(hwnd, "")

    def window_class(self, hwnd):
        return self.classes.get(hwnd, "")

    def window_rect(self, hwnd):
        return self.rects[hwnd]

    def client_size(self, hwnd):
        return self.client_sizes[hwnd]

    def client_to_screen(self, hwnd, x, y):
        # 顶层客户区原点屏幕位置 (100,100)；子窗口 (100,140)（差 40px 工具栏）。
        if hwnd == CHILD:
            return 100 + x, 140 + y
        ox, oy = self.child_screen_origin(top_hwnd=hwnd)
        return ox + x, oy + y

    def child_screen_origin(self, top_hwnd=None):
        return 100, 100

    def is_window(self, hwnd):
        return hwnd in self.windows

    def is_visible(self, hwnd):
        return bool(self.visible.get(hwnd, False))

    def is_minimized(self, hwnd):
        return bool(self.minimized and hwnd == TOP)

    def post_message(self, hwnd, msg, wparam, lparam):
        self.messages.append((hwnd, msg, wparam, lparam))
        return True

    def printwindow_bgra(self, hwnd):
        if self.frame_bgra is not None:
            return self.frame_bgra
        # 1000x640 整窗 BGRA（窗口像素口径）：顶部 40 行工具栏纯白，
        # 舞台行写可识别的渐变（B=列//4, G=行//4, R=128），裁剪后可核对偏移。
        w, h = 1000, 640
        arr = np.zeros((h, w, 4), dtype=np.uint8)
        arr[:, :, 3] = 255
        arr[:40, :, 0] = 255
        arr[:40, :, 1] = 255
        arr[:40, :, 2] = 255
        cols = (np.arange(w) // 4).astype(np.uint8)
        for row in range(40, h):
            arr[row, :, 0] = cols
            arr[row, :, 1] = (row - 40) // 4
        arr[40:, :, 2] = 128
        return w, h, arr.tobytes()

    def foreground_window(self):
        return 999

    def cursor_pos(self):
        return (5, 6)

    def clipboard_sequence(self):
        return 7


def make_driver(backend=None, maa_capture=None):
    backend = backend or FakeBackend()
    sleeps = []
    d = AirDriver(backend=backend, maa_capture=maa_capture,
                  sleep_fn=sleeps.append, random_fn=lambda: 0.5)
    d.bind()
    return d, backend, sleeps


# ---------------------------------------------------------------- 窗口发现
def test_find_top_window_matches_air_title_and_rusthost():
    d, _b, _s = make_driver()
    assert d.find_top_window() == TOP
    assert d.top_hwnd == TOP
    assert d.target_hwnd == CHILD


def test_find_top_window_excludes_dialog_classes():
    b = FakeBackend()
    b.tops = [(301, "Air奥奇传说", "Aoqi.Dialog"),
              (302, "提示", "Aoqi.BossKeyDialog"),
              (TOP, "Air奥奇传说", "Aoqi.RustHost")]
    b.client_sizes.update({301: (200, 120), 302: (200, 120)})
    d, _bb, _s = make_driver(backend=b)
    assert d.top_hwnd == TOP


def test_find_top_window_none_when_absent():
    b = FakeBackend()
    b.tops = [(401, "记事本", "Notepad")]
    d = AirDriver(backend=b, sleep_fn=lambda _t: None)
    assert d.find_top_window() is None
    with pytest.raises(AirDriverError):
        d.bind()


def test_find_render_target_prefers_ruffle_stage_window():
    b = FakeBackend()
    # 多两个干扰子窗：功能面板（标题功能面板）与离屏窗（-31586）。
    extra_panel, extra_off = 303, 304
    b.children = [extra_panel, extra_off, CHILD]
    b.titles.update({extra_panel: "功能面板", extra_off: "Ruffle"})
    b.classes.update({extra_panel: "Aoqi.RustHost", extra_off: "Aoqi.RustHost"})
    b.rects.update({extra_panel: (100, 140, 960, 560),
                    extra_off: (-31586, -31586, 960, 560)})
    b.client_sizes.update({extra_panel: (960, 560), extra_off: (960, 560)})
    b.visible.update({extra_panel: True, extra_off: True})
    b.windows.update({extra_panel, extra_off})
    d, _b, _s = make_driver(backend=b)
    assert d.target_hwnd == CHILD


def test_viewport_offset_air_toolbar_40():
    d, _b, _s = make_driver()
    assert d.viewport_offset(TOP) == (0, 40)


def test_viewport_offset_stage_sized_top_is_zero():
    b = FakeBackend(top_size=(960, 560))
    d, _b, _s = make_driver(backend=b)
    assert d.viewport_offset(TOP) == (0, 0)


# ---------------------------------------------------------------- 自愈
def test_click_rebinds_when_child_moved_offscreen():
    d, b, _s = make_driver()
    assert d.target_hwnd == CHILD
    # Air 切页把旧子窗移走：矩形变离屏坐标，校验应失败并重绑到当前可用窗。
    b.rects[CHILD] = (-31586, -31586, 960, 560)
    kids = list(b.children)
    d.click(10, 10)
    # 重绑时枚举不到可用子窗会退回顶层窗；点击消息应发给顶层窗而非已失效子窗。
    assert d.target_hwnd == TOP
    assert all(m[0] == TOP for m in b.messages)


def test_click_rebinds_after_child_destroyed():
    d, b, _s = make_driver()
    b.windows.discard(CHILD)
    d.click(5, 5)
    assert d.target_hwnd == TOP


# ---------------------------------------------------------------- 最小化红线
def test_minimized_click_raises_structured_error_and_posts_nothing():
    d, b, _s = make_driver()
    b.minimized = True
    with pytest.raises(AirWindowMinimizedError):
        d.click(10, 10)
    assert b.messages == []


def test_minimized_screencap_raises_structured_error():
    d, b, _s = make_driver()
    b.minimized = True
    with pytest.raises(AirWindowMinimizedError):
        d.screencap("printwindow")


# ---------------------------------------------------------------- 截屏
def test_screencap_printwindow_shape_and_crop_offset():
    d, _b, _s = make_driver()
    frame = d.screencap("printwindow")
    assert frame.shape == (560, 960, 3)
    assert frame.dtype == np.uint8
    # 舞台第 0 行对应整窗第 40 行：G = (40-40)//4 = 0；B = 列//4。
    assert int(frame[0, 0, 1]) == 0
    assert int(frame[0, 8, 0]) == 2
    assert int(frame[1, 8, 2]) == 128


def test_screencap_maa_backend_crops_too():
    class FakeMaa(object):
        def capture(self, top_hwnd):
            arr = np.zeros((640, 1000, 3), dtype=np.uint8)
            arr[40:, 0:960, :] = (10, 20, 30)
            return arr

    d, _b, _s = make_driver(maa_capture=FakeMaa())
    frame = d.screencap("maa_framepool")
    assert frame.shape == (560, 960, 3)
    assert tuple(int(v) for v in frame[0, 0]) == (10, 20, 30)


def test_screencap_auto_prefers_printwindow_then_falls_back_to_maa():
    # 真机实测：printwindow 10/10 零黑屏、28.9ms/帧、原生尺寸，auto 优先它；
    # 仅当 printwindow 异常或全黑时才回退 maa_framepool。
    class OkMaa(object):
        def __init__(self):
            self.calls = 0

        def capture(self, top_hwnd):
            self.calls += 1
            return np.full((600, 960, 3), 90, np.uint8)

    maa = OkMaa()
    ok = drv.AirDriver(backend=FakeBackend(), sleep_fn=lambda _t: None, maa_capture=maa)
    ok.bind()
    ok.screencap("auto")
    assert ok.last_backend_used == "printwindow"
    assert maa.calls == 0  # printwindow 正常时绝不碰 FramePool

    # printwindow 全黑（假后端返回全 0 BGRA）→ 回退 maa_framepool。
    b2 = FakeBackend()
    b2.frame_bgra = (1000, 640, bytes(1000 * 640 * 4))
    maa2 = OkMaa()
    d2 = drv.AirDriver(backend=b2, sleep_fn=lambda _t: None, maa_capture=maa2)
    d2.bind()
    d2.screencap("auto")
    assert d2.last_backend_used == "maa_framepool"
    assert maa2.calls == 1

    # printwindow 抛错 → 回退 maa_framepool。
    b3 = FakeBackend()
    def _boom(hwnd):
        raise RuntimeError("PrintWindow 不可用")
    b3.printwindow_bgra = _boom
    maa3 = OkMaa()
    d3 = drv.AirDriver(backend=b3, sleep_fn=lambda _t: None, maa_capture=maa3)
    d3.bind()
    frame = d3.screencap("auto")
    assert d3.last_backend_used == "maa_framepool"
    assert frame.shape == (560, 960, 3)


def test_screencap_rejects_unknown_backend():
    d, _b, _s = make_driver()
    with pytest.raises(ValueError):
        d.screencap("dxgi")


def test_is_black_frame_rules():
    assert is_black_frame(None)
    assert is_black_frame(np.zeros((10, 10, 3), np.uint8))
    assert not is_black_frame(np.full((10, 10, 3), 200, np.uint8))
    noisy = np.random.default_rng(0).integers(0, 255, (20, 20, 3), dtype=np.uint8)
    assert not is_black_frame(noisy)


# ---------------------------------------------------------------- 点击
def test_click_sequence_and_clipping():
    d, b, _s = make_driver()
    assert d.click(5000, -20)
    msgs = b.messages
    assert [m[1] for m in msgs] == [
        drv.WM_ACTIVATE, drv.WM_SETFOCUS, drv.WM_MOUSEMOVE,
        drv.WM_LBUTTONDOWN, drv.WM_LBUTTONUP,
    ]
    assert all(m[0] == CHILD for m in msgs)
    # 坐标裁剪到 [0,959]x[0,559]，lParam 低 16 位为 x、高 16 位为 y。
    move = msgs[2][3]
    assert move & 0xFFFF == 959
    assert (move >> 16) & 0xFFFF == 0
    assert msgs[0][2] == drv.WA_ACTIVE  # WM_ACTIVATE 的 WA_ACTIVE


def test_click_jitter_stays_in_bounds_with_fixed_random():
    d, b, _s = make_driver()
    d.click(2, 2, jitter_px=2)  # random 恒 0.5 → 抖动为 0，结果仍在界内
    move = b.messages[2][3]
    assert (move & 0xFFFF, (move >> 16) & 0xFFFF) == (2, 2)


def test_click_rejects_bad_jitter():
    d, _b, _s = make_driver()
    with pytest.raises(ValueError):
        d.click(1, 1, jitter_px=-1)


# ---------------------------------------------------------------- 输码
def test_input_formation_code_wm_char_sequence():
    d, b, sleeps = make_driver()
    assert d.input_formation_code((100, 50), "AQ".encode().decode(), char_interval=0.015)
    chars = [m for m in b.messages if m[1] == drv.WM_CHAR]
    assert [chr(m[2]) for m in chars] == ["A", "Q"]
    assert all(m[0] == CHILD for m in chars)
    assert all(m[3] == 0 for m in chars)
    # 每字间隔应在假时钟里出现。
    assert sleeps.count(0.015) >= 2


def test_input_formation_code_clear_sends_back_and_delete_only():
    d, b, _s = make_driver()
    d.input_formation_code((10, 10), "A", char_interval=0, clear_backspaces=2)
    keys = [(m[1], m[2]) for m in b.messages if m[1] in (drv.WM_KEYDOWN, drv.WM_KEYUP)]
    assert (drv.WM_KEYDOWN, drv.VK_BACK) in keys
    assert (drv.WM_KEYDOWN, drv.VK_DELETE) in keys
    assert (drv.WM_KEYUP, drv.VK_BACK) in keys
    assert len([k for k in keys if k == (drv.WM_KEYDOWN, drv.VK_BACK)]) == 2
    # 绝不发 Ctrl+A：VK_CONTROL 不应出现在键消息里。
    assert all(w != 0x11 for (_m, w) in keys)


def test_input_formation_code_rejects_empty_and_surrogate_range():
    d, _b, _s = make_driver()
    with pytest.raises(ValueError):
        d.input_formation_code((1, 1), "")
    with pytest.raises(Exception):
        d.input_formation_code((1, 1), "\U0001F600")


def test_type_text_injects_chars_without_click():
    d, b, _s = make_driver()
    d.type_text(CHILD, "hi", char_interval=0)
    assert [m[1] for m in b.messages] == [drv.WM_CHAR, drv.WM_CHAR]
    assert [chr(m[2]) for m in b.messages] == ["h", "i"]



# ---------------------------------------------------------------- 边框偏移裁剪
def _bordered_backend():
    """带标题栏/边框的假窗口：整窗 976x631，客户区 960x600，非客户区偏移 (8, 31)。"""
    b = FakeBackend(top_size=(960, 600))
    # 窗口矩形左上角 (100,100)；客户区原点屏幕坐标 (108,131) → nc=(8,31)。
    b.rects[TOP] = (100, 100, 976, 631)
    b.rects[CHILD] = (108, 171, 960, 560)  # 客户区原点 + (0,40) 工具栏
    def _cts(hwnd, x, y):
        if hwnd == CHILD:
            return 108 + x, 171 + y
        return 108 + x, 131 + y
    b.client_to_screen = _cts
    return b


def test_crop_whole_window_frame_adds_nonclient_offset():
    b = _bordered_backend()
    d, _bb, _s = make_driver(backend=b)
    assert d.viewport_offset(TOP) == (0, 40)
    # 整窗帧 976x631：用坐标编码像素（B=x//4, G=y//4），裁剪起点应为 (8, 71)。
    arr = np.zeros((631, 976, 3), dtype=np.uint8)
    arr[:, :, 0] = (np.arange(976) // 4).astype(np.uint8)
    for row in range(631):
        arr[row, :, 1] = row // 4
    frame = d._crop_viewport(TOP, arr)
    assert frame.shape == (560, 960, 3)
    # 起点 (8,71)：左上像素 B=8//4=2, G=71//4=17；右下 (967,630)：B=241, G=157。
    assert int(frame[0, 0, 0]) == 2 and int(frame[0, 0, 1]) == 17
    assert int(frame[-1, -1, 0]) == 241 and int(frame[-1, -1, 1]) == 157


def test_crop_client_only_frame_uses_viewport_offset_directly():
    b = _bordered_backend()
    d, _bb, _s = make_driver(backend=b)
    # 纯客户区帧 960x600：起点应为 (0,40)，不叠加非客户区偏移。
    arr = np.zeros((600, 960, 3), dtype=np.uint8)
    for row in range(600):
        arr[row, :, 1] = row // 4
    frame = d._crop_viewport(TOP, arr)
    assert frame.shape == (560, 960, 3)
    assert int(frame[0, 0, 1]) == 10  # 第 40 行 // 4
    assert int(frame[-1, 0, 1]) == 149  # 第 599 行 // 4


def test_crop_exact_stage_frame_no_offset():
    d, _b, _s = make_driver()
    arr = np.full((560, 960, 3), 77, dtype=np.uint8)
    frame = d._crop_viewport(TOP, arr)
    assert frame.shape == (560, 960, 3)
    assert int(frame[0, 0, 0]) == 77


def test_crop_rejects_unknown_frame_size():
    d, _b, _s = make_driver()
    with pytest.raises(AirDriverError):
        d._crop_viewport(TOP, np.zeros((300, 400, 3), dtype=np.uint8))


# ---------------------------------------------------------------- FramePool 连接缓存
class _FakeJob(object):
    def __init__(self, succeeded=True, result=None):
        self.succeeded = succeeded
        self.failed = not succeeded
        self._result = result

    def wait(self):
        return self

    def get(self, wait=False):
        return self._result


class _FakeWin32Controller(object):
    def __init__(self, hwnd, connect_ok=True, frame=None):
        self.hwnd = hwnd
        self.connect_ok = connect_ok
        self.frame = frame if frame is not None else np.full((631, 976, 3), 55, np.uint8)
        self.connected_calls = 0
        self.screencap_calls = 0
        self._connected = False

    def post_connection(self):
        self.connected_calls += 1
        self._connected = self.connect_ok
        return _FakeJob(succeeded=self.connect_ok)

    @property
    def connected(self):
        return self._connected

    def post_screencap(self):
        self.screencap_calls += 1
        if not self._connected:
            raise RuntimeError("Failed to get cached image.")
        return _FakeJob(succeeded=True, result=self.frame)


def _make_capture_class():
    return drv._MaaFramePoolCapture


def test_framepool_connects_once_and_reuses_cache():
    made = []
    def factory(hwnd):
        ctrl = _FakeWin32Controller(hwnd)
        made.append(ctrl)
        return ctrl
    cap = _make_capture_class()(controller_factory=factory)
    f1 = cap.capture(TOP)
    f2 = cap.capture(TOP)
    assert f1.shape == (631, 976, 3) and f2.shape == (631, 976, 3)
    assert len(made) == 1  # 同句柄只建一个控制器，WGC 会话复用
    assert made[0].connected_calls == 1
    assert made[0].screencap_calls == 2
    cap.close(TOP)
    f3 = cap.capture(TOP)
    assert f3.shape == (631, 976, 3)
    assert len(made) == 2  # close 后下次截屏重连


def test_framepool_clears_cache_on_screencap_failure():
    made = []
    state = {"fail_first_capture": True}
    def factory(hwnd):
        ctrl = _FakeWin32Controller(hwnd)
        if state["fail_first_capture"]:
            def boom():
                raise RuntimeError("screencap boom")
            ctrl.post_screencap = boom
            state["fail_first_capture"] = False
        made.append(ctrl)
        return ctrl
    cap = _make_capture_class()(controller_factory=factory)
    with pytest.raises(RuntimeError):
        cap.capture(TOP)
    # 失败后缓存已清：再次截屏应新建控制器并成功
    frame = cap.capture(TOP)
    assert frame.shape == (631, 976, 3)
    assert len(made) == 2



def test_framepool_enables_raw_size_before_connect():
    made = []
    class RawCtrl(_FakeWin32Controller):
        def __init__(self, hwnd):
            super().__init__(hwnd)
            self.raw_calls = []
            self.order = []

        def set_screenshot_use_raw_size(self, enable):
            self.raw_calls.append(enable)
            self.order.append("raw")
            return True

        def post_connection(self):
            self.order.append("connect")
            return super().post_connection()

    def factory(hwnd):
        ctrl = RawCtrl(hwnd)
        made.append(ctrl)
        return ctrl
    cap = _make_capture_class()(controller_factory=factory)
    cap.capture(TOP)
    assert made[0].raw_calls == [True]
    assert made[0].order == ["raw", "connect"]
    assert cap.last_raw_size_ok is True
    cap.capture(TOP)
    assert made[0].raw_calls == [True]


def test_framepool_connect_failure_raises_and_caches_nothing():
    def factory(hwnd):
        return _FakeWin32Controller(hwnd, connect_ok=False)
    cap = _make_capture_class()(controller_factory=factory)
    with pytest.raises(AirDriverError):
        cap.capture(TOP)
    assert cap._cache == {}

# ---------------------------------------------------------------- 源码红线扫描
FORBIDDEN = (
    "SetForegroundWindow",
    "BringWindowToTop",
    "SendInput",
    "OpenClipboard",
    "SetClipboardData",
    "ShowWindow",
    "keybd_event",
    "mouse_event",
)


def test_source_has_no_foreground_or_clipboard_apis():
    here = os.path.dirname(os.path.abspath(drv.__file__))
    pkg = os.path.dirname(here)  # aoqi-wiki 根
    scanned = 0
    for root, _dirs, files in os.walk(here):
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            scanned += 1
            for bad in FORBIDDEN:
                assert bad not in text, "%s 包含禁用调用 %s" % (os.path.relpath(path, pkg), bad)
    # tactics_import 新增后 aoqi_maa/ 至少 14 个 .py，全部纳入静态红线扫描（新增文件自动覆盖）。
    assert scanned >= 14
