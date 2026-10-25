# -*- coding: utf-8 -*-
"""精灵试用界面坐标与状态探针（**占位，待真机校准**）。

约定：
- 坐标一律是 My 登录器 CEF 客户区坐标（左上角 0,0，视口 960×560），与
  `tools/arena_rank/ui.py` 同口径，来自真机截图校准；
- 本文件里的坐标**全部是 `(0, 0)` 占位**（`PLACEHOLDER`），真机校准时逐项替换并去掉
  `# TODO 真机校准` 注释。**不要编造真实坐标**：坐标错了会盲点到别的界面；
- 状态探针（`STATE_PROBES`）是「像素指纹」：键为状态名，值为
  `[(x, y, (r, g, b), 容差), ...]`，与 `arena_rank/state_probes.json` 格式相同；
  校准后写到本目录的 `trial_state_probes.json`，由 `load_state_probes()` 读取；
- 校准未完成时 `is_calibrated()` 返回 False，`run_batch.py` 会拒绝真机跑批并列出缺项。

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

# ---------------------------------------------------------------- 坐标常量
# TODO 真机校准：以下全部是占位值，校准后换成真实客户区坐标。
TACTIC_ENTRY = PLACEHOLDER           # 大厅「战术」入口
TRIAL_ENTRY = PLACEHOLDER            # 「战术」菜单里的「精灵试用」
MY_IMPORT_ENTRY = PLACEHOLDER        # 我方「导入代码」入口
OPPONENT_TAB = PLACEHOLDER           # 我方/对手侧切换页签（切到对手侧）
OPPONENT_IMPORT_ENTRY = PLACEHOLDER  # 对手「导入代码」入口
IMPORT_FIELD = PLACEHOLDER           # 导入框输入位（点一下让输入框获得焦点）
IMPORT_CONFIRM = PLACEHOLDER         # 导入框的「确认」按钮
START_BATTLE = PLACEHOLDER           # 「开始战斗」按钮

# ---------------------------------------------------------------- 状态名
# TODO 真机校准：探针像素指纹写到 trial_state_probes.json。
STATE_TRIAL_SETUP = "trial_setup"              # 精灵试用摆阵初始态
STATE_IMPORT_DIALOG = "trial_import_dialog"    # 导入框已弹出
STATE_LINEUP_FILLED = "trial_lineup_filled"    # 阵型区已填充（导入成功）
STATE_IMPORT_FAILED = "trial_import_failed"    # 「阵型代码有误/已过期」提示框
STATE_BATTLE_RUNNING = "trial_battle_running"  # 已进入战斗

REQUIRED_STATES = (
    STATE_TRIAL_SETUP,
    STATE_IMPORT_DIALOG,
    STATE_LINEUP_FILLED,
    STATE_IMPORT_FAILED,
    STATE_BATTLE_RUNNING,
)

_COORDINATE_NAMES = (
    "TACTIC_ENTRY",
    "TRIAL_ENTRY",
    "MY_IMPORT_ENTRY",
    "OPPONENT_TAB",
    "OPPONENT_IMPORT_ENTRY",
    "IMPORT_FIELD",
    "IMPORT_CONFIRM",
    "START_BATTLE",
)

_COORDINATE_LABELS = {
    "TACTIC_ENTRY": "战术入口",
    "TRIAL_ENTRY": "精灵试用入口",
    "MY_IMPORT_ENTRY": "我方导入入口",
    "OPPONENT_TAB": "对手侧页签",
    "OPPONENT_IMPORT_ENTRY": "对手导入入口",
    "IMPORT_FIELD": "导入框输入位",
    "IMPORT_CONFIRM": "导入确认按钮",
    "START_BATTLE": "开始战斗按钮",
}

_STATE_LABELS = {
    STATE_TRIAL_SETUP: "摆阵初始态",
    STATE_IMPORT_DIALOG: "导入框弹出",
    STATE_LINEUP_FILLED: "阵型区已填充",
    STATE_IMPORT_FAILED: "导入失败弹窗",
    STATE_BATTLE_RUNNING: "进入战斗",
}

STATE_PROBES = {}
"""状态名 → 像素指纹列表。真机校准前为空（`match_state` 一律返回 None）。"""


def load_state_probes(path=None):
    """读 `trial_state_probes.json`（缺文件/格式不对就当没校准，不抛异常）。"""
    global STATE_PROBES
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "trial_state_probes.json")
    try:
        with open(path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        STATE_PROBES = dict((str(state), [tuple(point) for point in points])
                            for state, points in raw.items())
    except (OSError, ValueError, TypeError, AttributeError):
        STATE_PROBES = {}
    return STATE_PROBES


load_state_probes()


def calibration_missing():
    """还没校准的项目（中文说明列表）；空列表表示可以真机跑批。"""
    missing = []
    for name in _COORDINATE_NAMES:
        if globals().get(name) == PLACEHOLDER:
            missing.append("坐标：%s（%s）" % (_COORDINATE_LABELS.get(name, name), name))
    for state in REQUIRED_STATES:
        if not STATE_PROBES.get(state):
            missing.append("探针：%s（%s）" % (_STATE_LABELS.get(state, state), state))
    return missing


def is_calibrated():
    """坐标与必需探针都校准了吗（未校准不要真机跑批）。"""
    return not calibration_missing()


def require_trial_viewport(size):
    """校验客户区尺寸与实测坐标一致（直接复用 `arena_rank.ui.require_viewport`）。"""
    arena_ui.require_viewport(size, VIEWPORT)


# ---------------------------------------------------------------- 探针匹配
_user32 = ctypes.windll.user32


def _content_offset(hwnd):
    """窗口像素 → CEF 内容坐标的偏移（窗口边框 + 标题栏）。"""
    rect = wt.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    client_x, client_y = arena_win32.client_to_screen(hwnd, 0, 0)
    return client_x - rect.left, client_y - rect.top


def match_state(hwnd, state, pixels=None, required=4):
    """用像素指纹判断当前界面是否为目标状态；探针没校准返回 None。

    算法与 `arena_rank.ui.match_state` 一致，只是读本模块的 `STATE_PROBES`。
    """
    probes = STATE_PROBES.get(state)
    if not probes:
        return None
    if pixels is None:
        pixels = arena_ui.render_pixels(hwnd)
    width, height, bits = pixels
    offset_x, offset_y = _content_offset(hwnd)
    hits = 0
    for point in probes:
        x, y = int(point[0]), int(point[1])
        color = point[2]
        tolerance = point[3] if len(point) > 3 else 36
        window_x, window_y = int(x + offset_x), int(y + offset_y)
        if not (0 <= window_x < width and 0 <= window_y < height):
            continue
        index = (window_y * width + window_x) * 4
        red, green, blue = bits[index + 2], bits[index + 1], bits[index]
        if abs(red - color[0]) + abs(green - color[1]) + abs(blue - color[2]) <= tolerance:
            hits += 1
    return hits >= min(required, len(probes))


def wait_for_state(hwnd, state, timeout=20.0, poll=0.45, log=None):
    """轮询等待界面变为 state；返回 (是否成功, 用时秒)。

    探针未校准时 `match_state` 返回 None，这里会一直等到超时（返回 False）。
    """
    start = time.time()
    while time.time() - start < timeout:
        try:
            if match_state(hwnd, state):
                elapsed = time.time() - start
                if log and elapsed > 1.0:
                    log("    界面已就绪（%s，等待 %.1fs）" % (state, elapsed))
                return True, elapsed
        except arena_ui.UiError:
            pass
        time.sleep(poll)
    return False, time.time() - start


def recover_after_abort(hwnd=None, log=print):
    """中止/异常后的清场（**占位**，真机校准后再补具体序列）。

    TODO 真机校准：按当前界面依次尝试「关导入失败弹窗 → 退出战斗/结果页 → 回大厅」，
    参照 `arena_rank/sweep.recover_after_abort`。现阶段只记日志、不盲点，避免把游戏
    留在更奇怪的位置。返回是否已清场（当前恒为 False）。
    """
    log("清场：本工具的清场序列还没校准（TODO），请人工确认游戏界面。")
    return False
