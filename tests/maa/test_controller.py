# -*- coding: utf-8 -*-
"""aoqi_maa.controller 单测：假驱动 + 真护栏；maafw 缺失时控制器基类退化为 object，
此时仍验证 click/input 委托与护栏拦截语义。"""
import numpy as np
import pytest

from aoqi_maa.controller import AirCustomController
from aoqi_maa.guard import GuardState, PermissionMode, SafetyGuard


class FakeDriver(object):
    def __init__(self, minimized=False):
        self.minimized = minimized
        self.clicks = []
        self.typed = []
        self.imported = []
        self.target_hwnd = 202
        self.top_hwnd = 101
        self.backend = self

    def bind(self):
        return self.top_hwnd

    def is_minimized(self, hwnd):
        return self.minimized

    def screencap(self, backend="auto"):
        from aoqi_maa.air_driver import AirWindowMinimizedError

        if self.minimized:
            raise AirWindowMinimizedError("已最小化（假驱动）")
        frame = np.arange(560 * 960 * 3, dtype=np.uint32).astype(np.uint8).reshape(560, 960, 3)
        return np.ascontiguousarray(frame)

    def click(self, x, y, jitter_px=0):
        self.clicks.append((x, y, jitter_px))
        return True

    def _ensure_target(self):
        return self.top_hwnd, self.target_hwnd

    def type_text(self, target_hwnd, text, **kw):
        self.typed.append((target_hwnd, text))
        return True

    def input_formation_code(self, field_xy, code, **kw):
        self.imported.append((field_xy, code))
        return True


def make_controller(guard=None, driver=None):
    return AirCustomController(driver=driver or FakeDriver(), guard=guard)


def test_connect_and_uuid():
    driver = FakeDriver()
    c = make_controller(driver=driver)
    assert c.connect() is True
    assert c.connected() is True
    uuid1 = c.request_uuid()
    assert uuid1.startswith("aoqi-")
    assert c.connect() is True
    assert c.request_uuid() == uuid1  # 同一窗口稳定标识


def test_connect_fails_when_minimized():
    c = make_controller(driver=FakeDriver(minimized=True))
    assert c.connect() is False
    assert "最小化" in c.last_error


def test_screencap_returns_standard_bgr_frame():
    c = make_controller()
    frame = c.screencap()
    assert isinstance(frame, np.ndarray)
    assert frame.shape == (560, 960, 3)
    assert frame.dtype == np.uint8


def test_screencap_minimized_returns_black_frame_not_raise():
    c = make_controller(driver=FakeDriver(minimized=True))
    frame = c.screencap()
    assert frame.shape == (560, 960, 3)
    assert int(frame.max()) == 0
    assert "最小化" in c.last_error


def test_click_delegates_to_driver_when_guard_allows():
    driver = FakeDriver()
    guard = SafetyGuard(mode=PermissionMode.SEMI_AUTO, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    assert c.click(12, 34) is True
    assert driver.clicks == [(12, 34, 0)]


def test_click_blocked_in_observe_mode():
    driver = FakeDriver()
    guard = SafetyGuard(mode=PermissionMode.OBSERVE, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    assert c.click(1, 2) is False
    assert driver.clicks == []
    assert "observe_mode" in c.last_guard_rejection


def test_input_text_blocked_after_blacklist_hit_and_resume_allows():
    driver = FakeDriver()
    guard = SafetyGuard(mode=PermissionMode.SEMI_AUTO, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    assert guard.check_ocr_texts(["确认购买"]) is True
    assert guard.state is GuardState.PAUSED_NEEDS_HUMAN
    assert c.input_text("AQ") is False
    assert driver.typed == []
    guard.resume()
    assert c.input_text("AQ") is True
    assert driver.typed == [(202, "AQ")]


def test_input_formation_code_goes_through_guard():
    driver = FakeDriver()
    guard = SafetyGuard(mode=PermissionMode.SEMI_AUTO, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    assert c.input_formation_code((5, 6), "AQCODE") is True
    assert driver.imported == [((5, 6), "AQCODE")]
    guard.stop()
    assert c.input_formation_code((5, 6), "AQCODE") is False
    assert len(driver.imported) == 1


def test_stop_app_and_unsupported_actions_return_false():
    c = make_controller()
    assert c.start_app("x") is False
    assert c.stop_app("x") is False
    assert c.swipe(0, 0, 1, 1, 100) is False
    assert c.touch_down(0, 1, 1, 0) is False
    assert c.click_key(4) is False



# ---------------------------------------------------------------- 截屏急停护栏
def _counting_driver():
    driver = FakeDriver()
    calls = {"n": 0}
    orig = driver.screencap
    def counting(backend="auto"):
        calls["n"] += 1
        return orig(backend)
    driver.screencap = counting
    return driver, calls


def test_screencap_blocked_when_memory_stopped():
    driver, calls = _counting_driver()
    guard = SafetyGuard(mode=PermissionMode.SEMI_AUTO, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    guard.stop()
    assert guard.state is GuardState.STOPPED
    frame = c.screencap()
    assert frame.shape == (560, 960, 3)
    assert int(frame.max()) == 0  # 拦截返回全黑帧
    assert calls["n"] == 0  # 绝不调用底层截屏
    assert "stopped" in c.last_guard_rejection


def test_screencap_blocked_when_stop_file_exists(tmp_path):
    driver, calls = _counting_driver()
    stop = tmp_path / "STOP"
    guard = SafetyGuard(mode=PermissionMode.SEMI_AUTO, stop_file=str(stop))
    c = make_controller(guard=guard, driver=driver)
    stop.write_text("stop", encoding="utf-8")
    frame = c.screencap()
    assert int(frame.max()) == 0
    assert calls["n"] == 0
    assert "stopped" in c.last_guard_rejection
    stop.unlink()
    frame2 = c.screencap()
    assert int(frame2.max()) > 0
    assert calls["n"] == 1


def test_screencap_allowed_in_observe_mode():
    driver, calls = _counting_driver()
    guard = SafetyGuard(mode=PermissionMode.OBSERVE, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    frame = c.screencap()
    assert int(frame.max()) > 0
    assert calls["n"] == 1
    assert c.last_guard_rejection == ""


def test_screencap_allowed_when_paused_needs_human():
    driver, calls = _counting_driver()
    guard = SafetyGuard(mode=PermissionMode.SEMI_AUTO, stop_file=None)
    c = make_controller(guard=guard, driver=driver)
    assert guard.check_ocr_texts(["确认购买钻石"]) is True
    assert guard.state is GuardState.PAUSED_NEEDS_HUMAN
    frame = c.screencap()
    assert int(frame.max()) > 0  # paused 只拦写操作，读照常放行
    assert calls["n"] == 1


def test_screencap_allowed_when_tripped():
    driver, calls = _counting_driver()
    guard = SafetyGuard(mode=PermissionMode.FULL_AUTO, stop_file=None, max_consecutive_losses=1)
    c = make_controller(guard=guard, driver=driver)
    guard.record_battle_result(False)
    assert guard.state is GuardState.TRIPPED
    frame = c.screencap()
    assert int(frame.max()) > 0
    assert calls["n"] == 1


def test_guard_none_allows_writes():
    driver = FakeDriver()
    c = make_controller(guard=None, driver=driver)
    assert c.click(3, 4) is True
    assert c.input_text("AB") is True
