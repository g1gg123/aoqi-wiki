# -*- coding: utf-8 -*-
"""把阵型代码填进游戏输入框（三档策略）。

三档都在本模块实现，最终默认用哪档由 M1 真机 spike 实测定档（规格 §4.3）：

- `post_ctrl_v`（档 a，纯后台）：设剪贴板 → 后台点输入框 → 向 CEF 窗口
  `PostMessage` 组合键 Ctrl+V；
- `wm_char`（档 b，纯后台逐字）：后台点输入框 → 逐字符 `PostMessage WM_CHAR`；
- `foreground_ctrl_v`（档 c，短暂切前台兜底）：设剪贴板 → 切前台 → 前台点输入框 →
  `SendInput` 发 Ctrl+V → 尽量还原前台/置顶状态。

所有 OS 调用集中在本模块；其余模块只依赖 `import_code` 的统一接口，便于用假依赖
测试编排。**注意**：`import_code` 只负责「把文本投递进去」，是否真的导入成功要由
上层用界面状态校验（见 `runner.Deps.import_ok`），不能盲信粘贴动作。
"""
import ctypes
import ctypes.wintypes as wt
import time

VIEWPORT = (960, 560)

VK_CONTROL = 0x11
VK_A = 0x41
VK_V = 0x56
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
GMEM_ZEROINIT = 0x0040
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

STRATEGY_POST_CTRL_V = "post_ctrl_v"
STRATEGY_WM_CHAR = "wm_char"
STRATEGY_FOREGROUND_CTRL_V = "foreground_ctrl_v"
STRATEGIES = (STRATEGY_POST_CTRL_V, STRATEGY_WM_CHAR, STRATEGY_FOREGROUND_CTRL_V)

# 扫描码（Set 1）：Ctrl 左键 0x1D、A 键 0x1E、V 键 0x2F
SCAN_CONTROL = 0x1D
SCAN_A = 0x1E
SCAN_V = 0x2F

# `wm_char` 逐字节流：2026-11-29 实测 5ms/字会把 Air奥奇（Ruffle）的主线程堵死，
# 这里放宽到 15ms/字；只在用户显式指定 wm_char（My奥奇 CEF）或自动选择回退时使用。
WM_CHAR_INTERVAL = 0.015


class PasteError(Exception):
    """填代码失败（消息简体中文，供上层写 manifest / 日志）。"""


# ---------------------------------------------------------------- ctypes 结构
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUT_UNION)]


_CTYPES_READY = False


def _user32():
    return ctypes.windll.user32


def _kernel32():
    return ctypes.windll.kernel32


def _prepare_ctypes():
    """给 ctypes 函数补 argtypes/restype（64 位下句柄不声明会被截断）。"""
    global _CTYPES_READY
    if _CTYPES_READY:
        return
    user32 = _user32()
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wt.UINT
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wt.HWND
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    kernel32 = _kernel32()
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
    kernel32.GlobalFree.restype = wt.HGLOBAL
    _CTYPES_READY = True


def _log(log, message):
    if log is not None:
        log(message)


# ---------------------------------------------------------------- 剪贴板
def set_clipboard_text(text):
    """把文本写进 Windows 剪贴板（CF_UNICODETEXT）；失败抛 `PasteError`。

    只接受 `str`；空字符串也是合法操作（会清空剪贴板），但调用方一般不会这么用。
    """
    if not isinstance(text, str):
        raise PasteError("剪贴板内容必须是字符串（实际是%s）" % type(text).__name__)
    _prepare_ctypes()
    user32, kernel32 = _user32(), _kernel32()

    opened = False
    for _attempt in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        raise PasteError("打开 Windows 剪贴板失败（可能被其他程序占用，请稍后重试）")

    handle = None
    try:
        if not user32.EmptyClipboard():
            raise PasteError("清空 Windows 剪贴板失败")
        buffer = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(buffer)
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, size)
        if not handle:
            raise PasteError("为剪贴板分配内存失败（文本可能太长）")
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise PasteError("锁定剪贴板内存失败")
        try:
            ctypes.memmove(pointer, buffer, size)
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            raise PasteError("写入 Windows 剪贴板失败")
        # 成功后内存归系统所有，不能再 GlobalFree
        handle = None
    finally:
        if handle:
            kernel32.GlobalFree(handle)
        user32.CloseClipboard()


# ---------------------------------------------------------------- 输入框坐标 / 点击器
def _validate_point(point):
    """校验输入框坐标（960×560 客户区内的两个整数）。"""
    try:
        x, y = point
    except (TypeError, ValueError):
        raise PasteError("输入框坐标必须是 (x, y) 两个整数（实际是 %r）" % (point,))
    if (isinstance(x, bool) or isinstance(y, bool)
            or not isinstance(x, int) or not isinstance(y, int)):
        raise PasteError("输入框坐标必须是整数（实际是 %r）" % (point,))
    if not (0 <= x < VIEWPORT[0] and 0 <= y < VIEWPORT[1]):
        raise PasteError("输入框坐标 (%d,%d) 不在 %dx%d 客户区内"
                         % (x, y, VIEWPORT[0], VIEWPORT[1]))
    return int(x), int(y)


def _make_clicker(target_hwnd):
    """没有传 clicker 时按后台点击器的默认实现创建（`arena_rank.ui.Clicker`）。"""
    if not target_hwnd:
        raise PasteError("后台粘贴需要游戏窗口句柄（target_hwnd）")
    try:
        from tools.arena_rank.ui import Clicker
    except ImportError:  # 直接以 tools 目录为 sys.path 运行时
        from arena_rank.ui import Clicker  # type: ignore
    return Clicker(target_hwnd)


def _click_field(clicker, field_xy):
    """点输入框；把点击器抛的异常统一包成 `PasteError`（上层只认这一种失败）。"""
    try:
        clicker.click(*field_xy)
    except Exception as exc:  # noqa: BLE001 arena_rank.ui.UiError 等
        raise PasteError("点击输入框失败：%s" % exc)


# ---------------------------------------------------------------- 后台消息
def _post_message(hwnd, message, wparam, lparam):
    if not _user32().PostMessageW(hwnd, message, wparam, lparam):
        raise PasteError("向游戏窗口投递消息失败（窗口可能已关闭或句柄无效）")


def _key_lparam(scan_code, key_up=False):
    """`WM_KEYDOWN`/`WM_KEYUP` 的 lParam：重复次数 1 + 扫描码 + 松开/先前状态位。"""
    value = 1 | ((int(scan_code) & 0xFF) << 16)
    if key_up:
        value |= 0xC0000000
    return value


def _background_ctrl_v(target_hwnd, field_xy, text, clicker):
    """档 a：设剪贴板 → 后台点输入框 → 后台 PostMessage Ctrl+V。"""
    set_clipboard_text(text)
    time.sleep(0.05)
    _click_field(clicker, field_xy)
    time.sleep(0.15)
    _post_message(target_hwnd, WM_KEYDOWN, VK_CONTROL, _key_lparam(SCAN_CONTROL))
    time.sleep(0.03)
    _post_message(target_hwnd, WM_KEYDOWN, VK_V, _key_lparam(SCAN_V))
    time.sleep(0.03)
    _post_message(target_hwnd, WM_KEYUP, VK_V, _key_lparam(SCAN_V, key_up=True))
    time.sleep(0.03)
    _post_message(target_hwnd, WM_KEYUP, VK_CONTROL, _key_lparam(SCAN_CONTROL, key_up=True))
    time.sleep(0.15)


def _background_typing(target_hwnd, field_xy, text, clicker):
    """档 b：后台点输入框 → 逐字符 PostMessage WM_CHAR。"""
    _click_field(clicker, field_xy)
    time.sleep(0.15)
    for char in text:
        code = ord(char)
        if code > 0xFFFF:
            raise PasteError("阵型代码里有超出一个 UTF-16 单元的字符，无法用 WM_CHAR 逐字输入")
        _post_message(target_hwnd, WM_CHAR, code, 0)  # 任务说明规定 lParam 填 0
        time.sleep(WM_CHAR_INTERVAL)
    time.sleep(0.15)


# ---------------------------------------------------------------- 前台兜底
def _send_key_event(vk, scan_code, key_up=False):
    event = INPUT()
    event.type = INPUT_KEYBOARD
    event.ki = KEYBDINPUT(vk, scan_code, KEYEVENTF_KEYUP if key_up else 0, 0, None)
    sent = _user32().SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))
    if sent != 1:
        raise PasteError("发送键盘事件失败（SendInput 返回 %r，可能前台已切换）" % (sent,))


def _send_ctrl_key(vk, scan_code):
    """发一次 Ctrl+<键>；中途失败也要补 keyup，避免把 Ctrl 留在按下状态。"""
    _prepare_ctypes()
    ctrl_down = False
    key_down = False
    try:
        _send_key_event(VK_CONTROL, SCAN_CONTROL)
        ctrl_down = True
        time.sleep(0.02)
        _send_key_event(vk, scan_code)
        key_down = True
        time.sleep(0.02)
    finally:
        if key_down:
            try:
                _send_key_event(vk, scan_code, key_up=True)
            except PasteError:
                pass
        if ctrl_down:
            try:
                _send_key_event(VK_CONTROL, SCAN_CONTROL, key_up=True)
            except PasteError:
                pass
    time.sleep(0.05)


def _send_ctrl_a():
    """Ctrl+A 全选输入框内容（空输入框上无副作用）。"""
    _send_ctrl_key(VK_A, SCAN_A)


def _send_ctrl_v():
    """先 Ctrl+A 全选，再 Ctrl+V 覆盖。

    2026-11-29 主人实跑：导入失败重试时输入框里可能还留着上一次的残留代码，
    直接 Ctrl+V 会把新代码拼在旧内容后面，游戏判「阵型代码有误」。先全选再粘贴
    可以保证覆盖整个旧内容；空输入框上按 Ctrl+A 无副作用。
    """
    _send_ctrl_a()
    time.sleep(0.02)
    _send_ctrl_key(VK_V, SCAN_V)
    time.sleep(0.1)


def _restore_foreground(game_hwnd, previous_hwnd, log=None):
    """尽量把置顶/前台状态还原；失败只记日志、不抛异常。返回是否完全还原。"""
    try:
        from tools.arena_rank import win32
        win32.set_topmost(game_hwnd, False)
    except Exception as exc:  # noqa: BLE001 还原失败不影响导入结果
        _log(log, "还原窗口置顶状态失败：%s" % exc)
    if not previous_hwnd or previous_hwnd == game_hwnd:
        return True
    try:
        if not _user32().SetForegroundWindow(previous_hwnd):
            _log(log, "没能把前台还原回原来的窗口（不影响导入，可手动切回）")
            return False
    except Exception as exc:  # noqa: BLE001 同上
        _log(log, "还原前台失败：%s" % exc)
        return False
    return True


def _foreground_ctrl_v(target_hwnd, field_xy, text, top_hwnd, log=None):
    """档 c：设剪贴板 → 切前台 → 前台点输入框 → SendInput Ctrl+V → 尽量还原。"""
    from tools.arena_rank import ui as arena_ui
    from tools.arena_rank import win32

    game_hwnd = top_hwnd or target_hwnd
    if not game_hwnd:
        raise PasteError("前台粘贴需要游戏窗口句柄（top_hwnd/target_hwnd）")
    _prepare_ctypes()
    set_clipboard_text(text)
    time.sleep(0.05)
    previous_hwnd = _user32().GetForegroundWindow()
    if not win32.force_foreground(game_hwnd):
        raise PasteError("把游戏窗口切到前台失败，已取消粘贴"
                         "（避免把剪贴板内容粘到别的窗口）")
    try:
        try:
            cx, cy = arena_ui.game_to_client(game_hwnd, field_xy[0], field_xy[1])
            win32.click_client(game_hwnd, cx, cy)
        except Exception as exc:  # noqa: BLE001 win32.Win32Error 等
            raise PasteError("前台点击输入框失败：%s" % exc)
        time.sleep(0.15)
        _send_ctrl_v()
        time.sleep(0.2)
    finally:
        _restore_foreground(game_hwnd, previous_hwnd, log=log)


# ---------------------------------------------------------------- 统一入口
def import_code(target_hwnd, field_xy, text, strategy, top_hwnd=None, clicker=None, log=None):
    """把一串阵型代码填进游戏输入框（不含点「确认」）。

    参数：
    - `target_hwnd`：CEF 浏览器子窗口句柄（后台点击 / PostMessage 的目标）；
    - `field_xy`：输入框在 960×560 客户区里的坐标；
    - `text`：要填入的阵型代码；
    - `strategy`：`post_ctrl_v` / `wm_char` / `foreground_ctrl_v`；
    - `top_hwnd`：游戏顶层窗口（档 c 切前台用；缺省用 `target_hwnd`）；
    - `clicker`：`arena_rank.ui.Clicker` 实例（档 a/b 用；缺省自动创建）；
    - `log`：可选日志函数。

    返回 True 表示消息/按键都已投递；**是否真的导入成功由上层界面校验**。
    失败抛 `PasteError`（中文原因）。
    """
    if not isinstance(text, str) or not text:
        raise PasteError("要填入的阵型代码不能为空")
    if strategy not in STRATEGIES:
        raise PasteError("未知的粘贴策略 %r（只支持 %s）"
                         % (strategy, " / ".join(STRATEGIES)))
    field_xy = _validate_point(field_xy)
    if strategy == STRATEGY_FOREGROUND_CTRL_V:
        _foreground_ctrl_v(target_hwnd, field_xy, text, top_hwnd, log=log)
    elif strategy == STRATEGY_POST_CTRL_V:
        _background_ctrl_v(target_hwnd, field_xy, text, clicker or _make_clicker(target_hwnd))
    else:
        _background_typing(target_hwnd, field_xy, text, clicker or _make_clicker(target_hwnd))
    return True
