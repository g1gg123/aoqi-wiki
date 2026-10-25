# -*- coding: utf-8 -*-
"""防睡眠与锁屏检测（ctypes 封装；非 Windows 或调用异常时安全降级）。

跑批期间用 `SetThreadExecutionState` 阻止系统睡眠与关屏，结束或停批时恢复；
每场开始前用 `desktop_locked` 检测桌面是否已锁定——锁屏后后台点击与前台粘贴都不可靠，
检测到锁定就停批（修复规格 4.3/4.4 的「防锁屏与睡眠」）。

本机不是 Windows、或系统调用抛异常时，一律按「未锁定 / 设置失败」处理并只记一次提示，
不让电源策略影响跑批本身。
"""
import ctypes
import sys

# SetThreadExecutionState 常量（Windows API）
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
# OpenInputDesktop 的访问权限：DESKTOP_SWITCHDESKTOP（SwitchDesktop 探测锁屏需要它）
DESKTOP_SWITCHDESKTOP = 0x0100

_logged = set()


def _log_once(message):
    """同一条降级说明只记一次（避免每场都刷屏）。"""
    if message in _logged:
        return
    _logged.add(message)
    try:
        print("提示：%s" % message)
    except UnicodeEncodeError:
        pass


def _is_windows():
    return sys.platform.startswith("win")


def keep_awake():
    """跑批期间阻止系统睡眠与关屏；返回是否设置成功。"""
    if not _is_windows():
        _log_once("本机不是 Windows，防睡眠设置跳过。")
        return False
    try:
        result = ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    except Exception as exc:  # noqa: BLE001 防睡眠失败不该影响跑批
        _log_once("设置防睡眠失败（%s: %s），请人工确认系统不会睡眠。"
                  % (type(exc).__name__, exc))
        return False
    if not result:
        _log_once("设置防睡眠失败（SetThreadExecutionState 返回 0），请人工确认系统不会睡眠。")
        return False
    return True


def allow_sleep():
    """恢复系统默认的睡眠策略（结束或停批时调用）；返回是否设置成功。"""
    if not _is_windows():
        return False
    try:
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS))
    except Exception:  # noqa: BLE001 恢复失败只影响退出后的电源策略，不抛给上层
        return False


def desktop_locked():
    """桌面是否已锁定：`OpenInputDesktop` 失败或 `SwitchDesktop` 返回 0 视为锁定。

    非 Windows 或调用异常时返回 `False`（按未锁定处理）并只记一次提示。
    """
    if not _is_windows():
        _log_once("本机不是 Windows，不做锁屏检测（按未锁定处理）。")
        return False
    try:
        # 自建 user32 实例，不改共享的 ctypes.windll.user32 的函数签名
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.OpenInputDesktop.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
        user32.SwitchDesktop.restype = ctypes.c_bool
        user32.SwitchDesktop.argtypes = [ctypes.c_void_p]
        user32.CloseDesktop.restype = ctypes.c_bool
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        handle = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not handle:
            return True
        try:
            return not bool(user32.SwitchDesktop(handle))
        finally:
            user32.CloseDesktop(handle)
    except Exception as exc:  # noqa: BLE001 检测失败按未锁定处理，只提示一次
        _log_once("锁屏检测失败（%s: %s），按未锁定处理。" % (type(exc).__name__, exc))
        return False
