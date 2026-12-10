# -*- coding: utf-8 -*-
"""MaaFramework CustomController 实现：AirCustomController。

按 maafw 6.0.0（发行包 MaaFw，Python 导入名 maa）实测签名实现：
- import 名是 maa（from maa.controller import CustomController），
  pip 包名 maafw 只是发行名，import maafw 会 ModuleNotFoundError；
- CustomController 的抽象方法：connect/connected/request_uuid/get_features/
  start_app/stop_app/screencap/click/swipe/touch_down/touch_move/touch_up/
  click_key/input_text/key_down/key_up（scroll/relative_move/shell/inactive/
  get_custom_info 有默认实现）；
- screencap() 必须返回 numpy.ndarray（BGR）。本实现返回标准 960x560 BGR，
  并保证返回数组的内存布局可被 Maa ImageBuffer 接受（连续 uint8 三通道）。

写操作入口先过 SafetyGuard：observe 档、急停、熔断、消费暂停时直接拒绝
（GuardBlockedError 不向 C 回调层泄漏：click/input_text 返回 False 记拒绝原因，
 Maa 侧表现为动作失败；需要细节时读 last_guard_rejection）。
截屏（读操作）走驱动，窗口最小化时返回全黑结构帧并记 last_error，
避免 C 回调异常打印刷屏，同时上层可通过 driver 状态感知最小化。
"""
import hashlib

from aoqi_maa.air_driver import (
    AirDriver,
    AirWindowMinimizedError,
    VIEWPORT_H,
    VIEWPORT_W,
)
from aoqi_maa.guard import GuardBlockedError, PermissionMode

try:
    from maa.controller import CustomController
except Exception:  # maafw 未安装时仍可 import 本模块供单测/静态检查
    CustomController = object


class AirCustomController(CustomController):
    """把 AirDriver（纯后台底库）挂到 MaaFramework 管线上的控制器。"""

    def __init__(self, driver=None, guard=None, screencap_backend="auto",
                 click_jitter_px=0):
        super().__init__()
        self.driver = driver if driver is not None else AirDriver()
        self.guard = guard
        self.screencap_backend = screencap_backend
        self.click_jitter_px = click_jitter_px
        self._connected = False
        self._uuid = "aoqi-maa-agent-session"
        self.last_error = ""
        self.last_guard_rejection = ""

    @staticmethod
    def _make_uuid(top_hwnd):
        digest = hashlib.sha1(("aoqi-maa:%s" % (top_hwnd,)).encode("utf-8")).hexdigest()[:12]
        return "aoqi-%s" % digest

    def connect(self):
        """绑定 Air奥奇窗口并校验未最小化；失败返回 False 并记 last_error。"""
        try:
            top = self.driver.bind()
        except AirWindowMinimizedError as exc:
            self._connected = False
            self.last_error = str(exc)
            return False
        except Exception as exc:
            self._connected = False
            self.last_error = str(exc)
            return False
        if self.driver.backend.is_minimized(top):
            self._connected = False
            self.last_error = "Air奥奇窗口已最小化，请手动还原到后台后再连接"
            return False
        self._connected = True
        self._uuid = self._make_uuid(top)
        return True

    def connected(self):
        return bool(self._connected)

    def request_uuid(self):
        return self._uuid

    def get_features(self):
        return super().get_features()

    def start_app(self, intent):
        return False

    def stop_app(self, intent):
        return False

    def screencap(self):
        """返回 960x560 BGR ndarray。最小化时返回结构化全黑帧（不抛裸异常）。

        入口先过护栏（读操作也查）：observe/paused/tripped 时
        guard.check_operation('screencap') 放行照常截屏；STOPPED
        （内存急停或 STOP 哨兵存在）时立即拦截、不调底层截屏，
        返回全黑帧并记 last_guard_rejection（含 stopped）。
        """
        import numpy as np

        if not self._guard_check("screencap"):
            return _black_frame()
        try:
            frame = self.driver.screencap(self.screencap_backend)
            self.last_error = ""
            arr = np.ascontiguousarray(frame, dtype=np.uint8)
            if arr.shape != (VIEWPORT_H, VIEWPORT_W, 3):
                self.last_error = "截屏形状异常：%r" % (arr.shape,)
            return arr
        except AirWindowMinimizedError as exc:
            self.last_error = str(exc)
            return _black_frame()
        except Exception as exc:
            self.last_error = str(exc)
            return _black_frame()

    def _guard_check(self, operation):
        if self.guard is None:
            return True
        try:
            self.guard.check_operation(operation)
            self.last_guard_rejection = ""
            return True
        except GuardBlockedError as exc:
            self.last_guard_rejection = "%s: %s" % (exc.reason_code, exc.message)
            return False

    def click(self, x, y):
        if not self._guard_check("click"):
            return False
        try:
            return bool(self.driver.click(int(x), int(y), jitter_px=self.click_jitter_px))
        except AirWindowMinimizedError as exc:
            self.last_error = str(exc)
            return False
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def click_read_only(self, x, y):
        """只读查看专用点击（view_defend）：observe 档也放行「查看/关闭」，
        但绝不放开口子让普通 click() 在 observe 下写操作。
        本方法只服务 ArenaFlow 扫守阵（点查看 + 点关闭 ×），入口先过
        guard.check_operation("view_defend")（READ_OPS，paused/tripped 时仍放行，
        仅 STOPPED 急停拦截），再委托驱动纯后台点击。
        """
        if not self._guard_check("view_defend"):
            return False
        try:
            return bool(self.driver.click(int(x), int(y), jitter_px=self.click_jitter_px))
        except AirWindowMinimizedError as exc:
            self.last_error = str(exc)
            return False
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def input_text(self, text):
        """Maa input_text：逐字 WM_CHAR 纯后台输入（15ms/字，不碰剪贴板）。"""
        if not self._guard_check("input_text"):
            return False
        try:
            _top, target = self.driver._ensure_target()
            self.driver.type_text(target, text)
            return True
        except AirWindowMinimizedError as exc:
            self.last_error = str(exc)
            return False
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def input_formation_code(self, field_xy, code, *, clear_backspaces=0):
        """显式导码入口：后台点输入框 + 清空残留 + 逐字输入（仍过护栏）。"""
        if not self._guard_check("import_formation"):
            return False
        try:
            return bool(
                self.driver.input_formation_code(
                    field_xy, code, clear_backspaces=clear_backspaces
                )
            )
        except AirWindowMinimizedError as exc:
            self.last_error = str(exc)
            return False
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def swipe(self, x1, y1, x2, y2, duration):
        return False

    def touch_down(self, contact, x, y, pressure):
        return False

    def touch_move(self, contact, x, y, pressure):
        return False

    def touch_up(self, contact):
        return False

    def click_key(self, keycode):
        return False

    def key_down(self, keycode):
        return False

    def key_up(self, keycode):
        return False

    def inactive(self):
        self._connected = False
        return True


def _black_frame():
    import numpy as np

    return np.zeros((VIEWPORT_H, VIEWPORT_W, 3), dtype=np.uint8)
