# -*- coding: utf-8 -*-
"""精灵试用界面坐标、状态探针与「回到摆阵主界面」（2026-10-26 M0 真机校准）。

约定：
- 坐标一律是 My 登录器 CEF 客户区坐标（左上角 0,0，视口 960×560），与
  `tools/arena_rank/ui.py` 同口径，来自真机截图校准；
- 状态探针（`STATE_PROBES`）是「像素指纹」：键为状态名，值为
  `[[x, y, [r, g, b], 容差, 块大小], ...]`，取以 (x, y) 为中心、块大小×块大小的平均色比较
  （与 `arena_rank.ui.block_color` 同算法），存在本目录的 `trial_state_probes.json`；
- 判定门槛默认「最多错 1 个点」：M0 交叉验证时按「命中 4 点即算」会把导入框误判成导入失败。

真机流程（M0 实测）：
  精灵试用主界面 →（左/右）布阵 → 布阵页「导入」→ 导入框 → 逐字输完代码后游戏**自动**
  弹出预览框（非法代码自动弹「阵型代码有误，导入失败」）→ 预览框「确定导入」→ 回布阵页 →
  关布阵页回主界面 → 开始战斗 → VS 加载 → 战斗 → 「战斗结束」框 → 结算面板 → 主界面。
- 后台 Ctrl+V 粘不进去（游戏只收到「v」），逐字 WM_CHAR 可以；
- 大厅进精灵试用要**悬停**「战术」再点菜单，后台悬停消息无效，所以不做大厅路径：每批由用户
  手动开到精灵试用再启动，界面退到大厅就停批（用户 2026-10-26 决定）；
- 底栏「战术」打开的是账号真实布阵（百变阵），探针不会把它认成试用布阵页。

热更新后界面会变（参照竞技场多次重校的经验），这时重新校准坐标与探针即可。
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import time

from tools.arena_rank import ui as arena_ui
from tools.arena_rank import win32 as arena_win32

VIEWPORT = (960, 560)
PLACEHOLDER = (0, 0)

# ---------------------------------------------------------------- 坐标常量（M0 实测）
LEFT_LINEUP = (103, 474)        # 主界面左阵「布阵」
RIGHT_LINEUP = (870, 474)       # 主界面右阵「布阵」
LINEUP_IMPORT = (338, 520)      # 布阵页底部「导入」（2026-12-04 新增「截图配阵」后右移 +27px）
LINEUP_CLOSE = (907, 22)        # 布阵页右上角关闭
IMPORT_FIELD = (478, 293)       # 导入框输入位（点一下获得焦点）
IMPORT_SUBMIT = (479, 378)      # 导入框「导入阵型」（输完通常自动提交，只作兜底）
IMPORT_DIALOG_CLOSE = (655, 168)  # 导入框关闭
IMPORT_CONFIRM = (660, 522)     # 预览框「确定导入」
PREVIEW_CLOSE = (918, 32)       # 预览框关闭（不导入）
IMPORT_FAILED_OK = (479, 375)   # 「阵型代码有误，导入失败」的「确定」
START_BATTLE = (477, 503)       # 主界面「开始战斗」
BATTLE_END_OK = (411, 333)      # 「战斗结束」框的「确定」
RESULT_OK = (480, 470)          # 结算面板「确定」
BONUS_PANEL_CLOSE = (818, 58)   # 「特殊加成」面板关闭（关即生效，见 bonus.py）
# 战斗中右下角「跳过」，M2 现场校准（**可选功能**：占位不影响 calibration_missing，
# 只有给了 --skip-battle 时 run_batch.py 才拒绝启动）
BATTLE_SKIP = (936, 541)        # 战斗中右下角「跳过」（M2 2026-10-26 按两张实机截图换算客户区）

# ---------------------------------------------------------------- 状态名
STATE_TRIAL_SETUP = "trial_setup"              # 精灵试用摆阵主界面
STATE_LINEUP = "trial_lineup"                  # 布阵页（左右阵共用）
STATE_IMPORT_DIALOG = "trial_import_dialog"    # 导入框已弹出
STATE_IMPORT_PREVIEW = "trial_import_preview"  # 预览框（「导入后将覆盖当前的试用左阵-N」）
STATE_IMPORT_FAILED = "trial_import_failed"    # 「阵型代码有误，导入失败」提示框
STATE_BATTLE_RUNNING = "trial_battle_running"  # 战斗中（右下角暂停/极简/x2/跳过按钮）
STATE_BATTLE_END = "trial_battle_end"          # 「战斗结束」确定/取消框
STATE_RESULT = "trial_result"                  # 结算面板
STATE_HALL = "trial_hall"                      # 大厅（底栏）：退到这里就停批
STATE_BONUS_PANEL = "trial_bonus_panel"        # 「加成设置」打开的「特殊加成」面板

REQUIRED_STATES = (
    STATE_TRIAL_SETUP,
    STATE_LINEUP,
    STATE_IMPORT_DIALOG,
    STATE_IMPORT_PREVIEW,
    STATE_IMPORT_FAILED,
    STATE_BATTLE_RUNNING,
    STATE_BATTLE_END,
    STATE_RESULT,
    STATE_HALL,
    STATE_BONUS_PANEL,
)

_COORDINATE_NAMES = (
    "LEFT_LINEUP",
    "RIGHT_LINEUP",
    "LINEUP_IMPORT",
    "LINEUP_CLOSE",
    "IMPORT_FIELD",
    "IMPORT_SUBMIT",
    "IMPORT_DIALOG_CLOSE",
    "IMPORT_CONFIRM",
    "PREVIEW_CLOSE",
    "IMPORT_FAILED_OK",
    "START_BATTLE",
    "BATTLE_END_OK",
    "RESULT_OK",
    "BATTLE_SKIP",
)

_COORDINATE_LABELS = {
    "LEFT_LINEUP": "左阵布阵",
    "RIGHT_LINEUP": "右阵布阵",
    "LINEUP_IMPORT": "布阵页导入",
    "LINEUP_CLOSE": "布阵页关闭",
    "IMPORT_FIELD": "导入框输入位",
    "IMPORT_SUBMIT": "导入框导入阵型",
    "IMPORT_DIALOG_CLOSE": "导入框关闭",
    "IMPORT_CONFIRM": "预览框确定导入",
    "PREVIEW_CLOSE": "预览框关闭",
    "IMPORT_FAILED_OK": "导入失败确定",
    "START_BATTLE": "开始战斗按钮",
    "BATTLE_END_OK": "战斗结束确定",
    "RESULT_OK": "结算面板确定",
    "BATTLE_SKIP": "战斗中跳过按钮",
}

# 可选坐标：还没校准也不阻塞跑批（用到它的开关会在入口处自己拒绝启动）
_OPTIONAL_COORDINATES = ("BATTLE_SKIP",)

_STATE_LABELS = {
    STATE_TRIAL_SETUP: "摆阵主界面",
    STATE_LINEUP: "布阵页",
    STATE_IMPORT_DIALOG: "导入框弹出",
    STATE_IMPORT_PREVIEW: "导入预览框",
    STATE_IMPORT_FAILED: "导入失败弹窗",
    STATE_BATTLE_RUNNING: "战斗中",
    STATE_BATTLE_END: "战斗结束框",
    STATE_RESULT: "结算面板",
    STATE_HALL: "大厅",
    STATE_BONUS_PANEL: "特殊加成面板",
}

STATE_PROBES = {}
"""状态名 → 像素指纹列表 `[(x, y, (r, g, b), 容差, 块大小), ...]`；缺文件时为空。"""

DEFAULT_TOLERANCE = 36
DEFAULT_BLOCK = 1


def _parse_point(item):
    x, y, color = int(item[0]), int(item[1]), tuple(int(value) for value in item[2])
    tolerance = int(item[3]) if len(item) > 3 else DEFAULT_TOLERANCE
    size = int(item[4]) if len(item) > 4 else DEFAULT_BLOCK
    return (x, y, color, tolerance, size)


def load_state_probes(path=None):
    """读 `trial_state_probes.json`（缺文件/格式不对就当没校准，不抛异常）。"""
    global STATE_PROBES
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "trial_state_probes.json")
    try:
        with open(path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        STATE_PROBES = dict((str(state), [_parse_point(point) for point in points])
                            for state, points in raw.items())
    except (OSError, ValueError, TypeError, AttributeError, IndexError):
        STATE_PROBES = {}
    return STATE_PROBES


load_state_probes()


def calibration_missing():
    """还没校准的项目（中文说明列表）；空列表表示可以真机跑批。

    `_OPTIONAL_COORDINATES` 里的坐标（如战斗中「跳过」）是可选功能，占位不算未校准；
    用到它的开关由入口自己拒绝（`run_batch.py --skip-battle`）。
    """
    missing = []
    for name in _COORDINATE_NAMES:
        if name in _OPTIONAL_COORDINATES:
            continue
        if globals().get(name) == PLACEHOLDER:
            missing.append("坐标：%s（%s）" % (_COORDINATE_LABELS.get(name, name), name))
    for state in REQUIRED_STATES:
        if not STATE_PROBES.get(state):
            missing.append("探针：%s（%s）" % (_STATE_LABELS.get(state, state), state))
    return missing


def is_calibrated():
    """坐标与必需探针都校准了吗（未校准不要真机跑批）。"""
    return not calibration_missing()


def state_label(state):
    return _STATE_LABELS.get(state, state)


def require_trial_viewport(size):
    """校验客户区尺寸与实测坐标一致（直接复用 `arena_rank.ui.require_viewport`）。"""
    arena_ui.require_viewport(size, VIEWPORT)


# ---------------------------------------------------------------- 探针匹配
_user32 = ctypes.windll.user32


def _content_offset(hwnd):
    """窗口像素 → 游戏 960×560 内容坐标的偏移（窗口边框 + 标题栏 + 顶部工具栏）。"""
    return arena_ui._content_offset(hwnd)  # noqa: SLF001 统一由 arena_ui 计算视口偏移


def probe_hits(state, pixels, offset):
    """返回 `(命中点数, 有效点数, 总点数)`；探针没校准返回 None。"""
    probes = STATE_PROBES.get(state)
    if not probes:
        return None
    hits = valid = 0
    for x, y, color, tolerance, size in probes:
        got = arena_ui.block_color(pixels, x, y, size, offset)
        if got is None:
            continue
        valid += 1
        if sum(abs(a - b) for a, b in zip(got, color)) <= tolerance:
            hits += 1
    return hits, valid, len(probes)


def match_state(hwnd, state, pixels=None, required=None, offset=None):
    """用像素指纹判断当前界面是否为目标状态；探针没校准返回 None。

    `required` 缺省为「总点数 − 1」（最多错 1 个点）；出界的点算没命中。
    """
    if not STATE_PROBES.get(state):
        return None
    if pixels is None:
        pixels = arena_ui.render_pixels(hwnd)
    if offset is None:
        offset = _content_offset(hwnd)
    hits, _valid, total = probe_hits(state, pixels, offset)
    if required is None:
        required = max(total - 1, 1)
    return hits >= min(required, total)


def current_state(hwnd, states=REQUIRED_STATES, pixels=None, offset=None):
    """在给定状态里找当前界面（只取一次像素）；都不像返回 None。"""
    if pixels is None:
        pixels = arena_ui.render_pixels(hwnd)
    if offset is None:
        offset = _content_offset(hwnd)
    for state in states:
        if match_state(hwnd, state, pixels=pixels, offset=offset):
            return state
    return None


def wait_for_state(hwnd, state, timeout=20.0, poll=0.45, log=None):
    """轮询等待界面变为 state；返回 (是否成功, 用时秒)。

    探针未校准时 `match_state` 返回 None，这里会一直等到超时（返回 False）。
    """
    found, elapsed = wait_for_any(hwnd, (state,), timeout=timeout, poll=poll, log=log)
    return found is not None, elapsed


def wait_for_any(hwnd, states, timeout=20.0, poll=0.45, log=None):
    """轮询等待界面变为 states 之一；返回 (命中的状态或 None, 用时秒)。"""
    start = time.time()
    while time.time() - start < timeout:
        try:
            found = current_state(hwnd, states)
        except arena_ui.UiError:
            found = None
        if found is not None:
            elapsed = time.time() - start
            if log and elapsed > 1.0:
                log("    界面已就绪（%s，等待 %.1fs）" % (state_label(found), elapsed))
            return found, elapsed
        time.sleep(poll)
    return None, time.time() - start


# ---------------------------------------------------------------- 回到摆阵主界面
class LeftTrial(Exception):
    """界面退到了大厅（不做大厅路径，必须停批让用户手动开回精灵试用）。"""


# 每个状态下「往主界面退一步」的点击
_BACK_STEPS = {
    STATE_BATTLE_END: BATTLE_END_OK,
    STATE_RESULT: RESULT_OK,
    STATE_IMPORT_FAILED: IMPORT_FAILED_OK,
    STATE_IMPORT_PREVIEW: PREVIEW_CLOSE,
    STATE_IMPORT_DIALOG: IMPORT_DIALOG_CLOSE,
    STATE_LINEUP: LINEUP_CLOSE,
    STATE_BONUS_PANEL: BONUS_PANEL_CLOSE,
}

RETURN_TIMEOUT = 300.0   # 战斗中要等它打完（实测一场约 30 秒，长战斗留余量）
PARK_CURSOR = (20, 20)   # 点完弹窗后移开光标，避免悬停高亮影响按钮探针
STUCK_FOREGROUND_AFTER = 4
STUCK_STEP_RETRIES = 8
UNKNOWN_LOG_INTERVAL = 15.0


def _reactivate_clicker(hwnd, clicker):
    """连续点击弹窗未关闭时刷新子窗口目标并补发后台激活。"""
    if getattr(clicker, "foreground", True):
        return
    if isinstance(hwnd, int) and not isinstance(hwnd, bool) and hasattr(clicker, "target"):
        refreshed = arena_ui.find_cef_target(hwnd)
        if refreshed:
            clicker.target = refreshed
    if hasattr(clicker, "target") and clicker.target:
        arena_ui.background_activate(clicker.target)


def _foreground_click_once(hwnd, step, log=None):
    """后台点击连续无效时的短暂切前台点击兜底，点完尽量还原原前台窗口。"""
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.GetForegroundWindow.restype = wt.HWND
    u32.SetForegroundWindow.argtypes = [wt.HWND]
    u32.SetForegroundWindow.restype = wt.BOOL
    previous = u32.GetForegroundWindow()
    try:
        if not arena_win32.force_foreground(hwnd):
            return False
        cx, cy = arena_ui.game_to_client(hwnd, step[0], step[1])
        arena_win32.click_client(hwnd, cx, cy)
        return True
    except Exception as exc:  # noqa: BLE001 切前台兜底失败不中断既有重试
        if log:
            log("    回主界面：切前台兜底点击失败：%s" % exc)
        return False
    finally:
        if previous and previous != hwnd:
            try:
                u32.SetForegroundWindow(previous)
            except Exception:  # noqa: BLE001 还原前台失败只忽略
                pass


def return_to_setup(hwnd, clicker, timeout=RETURN_TIMEOUT, poll=0.6, settle=1.5,
                    log=None, sleep=None):
    """按当前界面逐步退回精灵试用摆阵主界面。

    返回 True 表示已在主界面；超时或同一弹窗连续点击无响应返回 False；
    界面退到大厅抛 `LeftTrial`。战斗中、VS 加载等不认识的界面只等待、不盲点。
    `sleep(秒)` 可注入（支持 ESC 中止）。
    """
    pause = sleep or time.sleep
    start = time.time()
    last = None
    same_step_state = None
    same_step_clicks = 0
    unknown_since = None
    next_unknown_log = UNKNOWN_LOG_INTERVAL
    while time.time() - start < timeout:
        if isinstance(hwnd, int) and not isinstance(hwnd, bool) and arena_win32.is_minimized(hwnd):
            if not arena_ui.wait_until_restored(hwnd, log=log):
                return False
        try:
            state = current_state(hwnd)
        except arena_ui.UiError:
            state = None
        if state == STATE_TRIAL_SETUP:
            return True
        if state == STATE_HALL:
            # M2 实测（2026-10-26）：点「开始战斗」后的 VS 加载过渡会有约 0.5 秒被认成大厅，
            # 所以要连续两次轮询都是大厅才判定真的退到了大厅
            if last == STATE_HALL:
                raise LeftTrial("游戏界面退到了大厅：本工具不做大厅路径，请手动开回精灵试用后重跑")
            last = state
            pause(poll)
            continue
        if state is None:
            now = time.time()
            if unknown_since is None:
                unknown_since = now
            elif log and now - unknown_since >= next_unknown_log:
                log("    回主界面：等待界面切换中（已 %.0fs）…" % (now - unknown_since))
                next_unknown_log += UNKNOWN_LOG_INTERVAL
            last = None
            pause(poll)
            continue
        unknown_since = None
        next_unknown_log = UNKNOWN_LOG_INTERVAL
        if state != last and log:
            log("    回主界面：当前是%s" % state_label(state))
        last = state
        step = _BACK_STEPS.get(state)
        if step is None:
            same_step_state = None
            same_step_clicks = 0
            pause(poll)
            continue
        if state != same_step_state:
            same_step_state = state
            same_step_clicks = 0
        same_step_clicks += 1
        if same_step_clicks > STUCK_STEP_RETRIES:
            if log:
                log("    回主界面：连续 %d 次点击%s仍未退出，停止等待。"
                    % (STUCK_STEP_RETRIES, state_label(state)))
            return False
        move_fn = getattr(clicker, "move", None)
        if same_step_clicks >= 2:
            if log:
                log("    回主界面：仍在%s，第 %d 次重试点击"
                    % (state_label(state), same_step_clicks))
            if callable(move_fn):
                move_fn(*PARK_CURSOR)
                pause(0.05)
            _reactivate_clicker(hwnd, clicker)
        if (same_step_clicks >= STUCK_FOREGROUND_AFTER
                and isinstance(hwnd, int) and not isinstance(hwnd, bool)
                and not getattr(clicker, "foreground", False)
                and not arena_win32.is_minimized(hwnd)):
            if log:
                log("    回主界面：后台点击%s连续 %d 次未生效，尝试短暂切前台点一次"
                    % (state_label(state), same_step_clicks - 1))
            if not _foreground_click_once(hwnd, step, log=log):
                clicker.click(*step)
        else:
            clicker.click(*step)
        if callable(move_fn):
            move_fn(*PARK_CURSOR)
        pause(max(settle, 2.3) if same_step_clicks >= 2 else settle)
    return False


def recover_after_abort(hwnd, clicker=None, log=print, timeout=60.0, foreground=False):
    """停批/异常后的清场：退回精灵试用摆阵主界面；返回是否已清场。

    退到大厅、超时或出错都返回 False 并记日志（不盲点，避免把游戏留在更奇怪的位置）。
    """
    if clicker is None:
        target = arena_ui.find_cef_target(hwnd)
        clicker = (
            arena_ui.Clicker(target, top=hwnd, foreground=True)
            if foreground
            else arena_ui.Clicker(target, top=hwnd)
        )
    try:
        if return_to_setup(hwnd, clicker, timeout=timeout, log=log):
            log("清场完成：已回到精灵试用摆阵主界面。")
            return True
        log("清场超时：没能回到精灵试用摆阵主界面，请人工确认游戏界面。")
    except LeftTrial as exc:
        log("清场：%s" % exc)
    except Exception as exc:  # noqa: BLE001 清场失败只记日志
        log("清场异常：%s: %s" % (type(exc).__name__, exc))
    return False
