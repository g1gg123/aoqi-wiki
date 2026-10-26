# -*- coding: utf-8 -*-
"""精灵试用「养成方案」切换（2026-10-26 真机校准）。

背景：试用精灵的养成不固定——导入代码后，每只精灵用的是游戏里「养成方案」面板当前
选中的方案，可能是账号养成或用户改过的方案，不是我们实现的模板 3「超完美」。生命与
模板 3 一样，按开战生命识别不出来，所以只能开打前显式切一遍。

真机界面（客户区坐标，视口 960×560）：

- 布阵页（`ui_trial.STATE_LINEUP`）左右阵布局相同，每张精灵卡右下角有一个「配」字，
  点它打开「养成方案」面板；
- 「配」按格子编号 `slot`（0～8，阵型代码的 `p`）定位：列 `c = 2 - slot // 3`、
  行 `r = slot % 3`，`x = (264, 379, 492)[c]`、`y = (195, 309, 424)[r]`；
- 面板方案页签 1～6（`y = 103`，`x = (344, 425, 506, 588, 669, 749)`），选中的是**蓝色**
  （实测选中 150,183,223、未选中约 191,182,153，按 `B - R >= 40` 判定）；
- 养成页签（`y = 146`）：至尊 `x = 539`、完美 `x = 623`、超完美 `x = 707`，选中的是**金色**
  （实测 151,118,40 或 175,142,50、未选中约 150,144,146、左边「基础方案」深色标题约
  110,93,61，按 `R - B >= 60` 判定，深色标题不会被认成金色）；
- 面板右上角关闭 `(817, 37)`；点页签**立即生效**，不需要确认。

只切该侧代码里**有卡**的精灵（角色 `main` / `link`）：`attach`（`ar=2` 的同格附属）没有
单独的卡，白板精英（`aoqi_sim.engine.WHITEBOARD_RACES`）没有养成模板，都跳过。

本模块的坐标与颜色判定都是纯函数，界面操作只经注入的 `ui` 对象（见
`apply_cultivation`），可以用合成像素与假界面测试。截图约滞后 2 秒，真机实现的
`ui.read()` 负责在点击后等够 `run_batch.SCREEN_LAG` 再读像素（与 `bonus.py` 同口径）。
"""
from aoqi_sim.engine import WHITEBOARD_RACES
from tools.arena_rank import ui as arena_ui

SIDES = ("left", "right")
# 养成页签（面板第二行）：名称就是游戏里的页签名，顺序按界面从左到右
CULTIVATION_NAMES = ("至尊", "完美", "超完美")
# 养成方案页签 1～6（面板第一行）；6 = 没改过的超完美（实测 8 颗星神、2 个星轮，与模板 3 一致）
SCHEME_NUMBERS = (1, 2, 3, 4, 5, 6)
DEFAULT_SCHEME = 6

# ---------------------------------------------------------------- 坐标常量（内容坐标）
PEP_POINT_X = (264, 379, 492)      # 列 2/1/0：slot 0 在最右列
PEP_POINT_Y = (195, 309, 424)      # 行 0/1/2
SCHEME_TAB_Y = 103
SCHEME_TAB_X = (344, 425, 506, 588, 669, 749)
PRESET_TAB_Y = 146
PRESET_TAB_X = {"至尊": 539, "完美": 623, "超完美": 707}
PANEL_CLOSE = (817, 37)

# ---------------------------------------------------------------- 颜色判定
COLOR_BLOCK = 5            # 取 5×5 平均色（与 arena_rank.ui.block_color 同算法）
SCHEME_BLUE_MARGIN = 40    # 方案页签：B - R >= 40 算选中
PRESET_GOLD_MARGIN = 60    # 养成页签：R - B >= 60 算选中

OPEN_RETRIES = 1           # 点「配」打不开面板时重试几次
CONFIRM_RETRIES = 1        # 方案/养成页签点了没变时重试几次


class CultivationError(Exception):
    """养成方案没能按声明设好（消息简体中文，写明哪侧、哪格、哪一步）。"""


def side_label(side):
    """`left`/`right` → 「左阵」/「右阵」。"""
    return "左阵" if side == "left" else "右阵"


def is_scheme_number(value):
    """是否是合法的养成方案号（1～6 的整数；布尔与 1.0 这类浮点都不算）。"""
    return (isinstance(value, int) and not isinstance(value, bool)
            and value in SCHEME_NUMBERS)


# ---------------------------------------------------------------- 坐标（纯函数）
def slot_point(slot):
    """格子编号 → 该格「配」字按钮的点击坐标。"""
    if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot <= 8:
        raise ValueError("格子编号必须是 0–8 的整数（实际是 %r）" % (slot,))
    column = 2 - slot // 3
    row = slot % 3
    return (PEP_POINT_X[column], PEP_POINT_Y[row])


def scheme_point(number):
    """养成方案页签 → 点击坐标（方案号 1～6 的整数；布尔与 1.0 这类浮点都不算）。"""
    if not is_scheme_number(number):
        raise ValueError("养成方案号必须是 1–6 的整数（实际是 %r）" % (number,))
    return (SCHEME_TAB_X[number - 1], SCHEME_TAB_Y)


def preset_point(name):
    """养成页签名称 → 点击坐标（至尊/完美/超完美）。"""
    if name not in PRESET_TAB_X:
        raise ValueError("养成页签必须是 %s 之一（实际是 %r）"
                         % ("、".join(CULTIVATION_NAMES), name))
    return (PRESET_TAB_X[name], PRESET_TAB_Y)


# ---------------------------------------------------------------- 像素（纯函数）
def _color(pixels, x, y, offset=(0, 0)):
    """取内容坐标 (x, y) 的 5×5 平均色；出界返回 None。"""
    return arena_ui.block_color(pixels, x, y, COLOR_BLOCK, offset)


def is_scheme_selected(pixels, number, offset=(0, 0)):
    """该方案页签是否是蓝色（选中）。"""
    color = _color(pixels, *scheme_point(number), offset=offset)
    if color is None:
        return False
    return color[2] - color[0] >= SCHEME_BLUE_MARGIN


def is_preset_selected(pixels, name, offset=(0, 0)):
    """该养成页签是否是金色（选中）；深色标题「基础方案」不会命中。"""
    color = _color(pixels, *preset_point(name), offset=offset)
    if color is None:
        return False
    return color[0] - color[2] >= PRESET_GOLD_MARGIN


def read_schemes(pixels, offset=(0, 0)):
    """6 个方案页签的选中状态 `[bool, ...]`（下标 0 = 方案 1）。"""
    return [is_scheme_selected(pixels, number, offset=offset) for number in SCHEME_NUMBERS]


def read_presets(pixels, offset=(0, 0)):
    """3 个养成页签的选中状态 `{名称: bool}`。"""
    return dict((name, is_preset_selected(pixels, name, offset=offset))
                for name in CULTIVATION_NAMES)


def read_panel(pixels, offset=(0, 0)):
    """读养成方案面板的当前状态。

    返回 `{"scheme", "preset", "schemes", "presets"}`：

    - `schemes`：6 个方案页签的布尔列表；
    - `scheme`：蓝色的方案号（1～6），**恰好 1 个蓝色**时才算，其余情况为 None
      （「恰好 1 个蓝色」正是面板已打开的判据）；
    - `presets`：3 个养成页签的布尔映射；
    - `preset`: 金色的养成页签名，恰好 1 个金色时才算，否则 None。
    """
    schemes = read_schemes(pixels, offset=offset)
    presets = read_presets(pixels, offset=offset)
    blue = [number for number, selected in zip(SCHEME_NUMBERS, schemes) if selected]
    gold = [name for name in CULTIVATION_NAMES if presets[name]]
    return {"scheme": blue[0] if len(blue) == 1 else None,
            "preset": gold[0] if len(gold) == 1 else None,
            "schemes": schemes, "presets": presets}


# ---------------------------------------------------------------- 批次字段（纯函数）
def _type_name(value):
    """中文类型名（只用在报错里）。"""
    if isinstance(value, bool):
        return "布尔值"
    if isinstance(value, int):
        return "整数"
    if isinstance(value, float):
        return "小数"
    if isinstance(value, str):
        return "字符串"
    if isinstance(value, list):
        return "数组"
    if value is None:
        return "空值"
    if isinstance(value, dict):
        return "对象"
    return type(value).__name__


def _name_of(value, where):
    """一个养成名称：两端空白会去掉，必须是 至尊/完美/超完美 之一。"""
    if not isinstance(value, str) or value.strip() not in CULTIVATION_NAMES:
        raise ValueError("%s 的「%s」不是养成页签名称（可选：%s）"
                         % (where, value, "、".join(CULTIVATION_NAMES)))
    return value.strip()


def parse_cultivation(value, where="cultivation"):
    """批次里的 `cultivation` 声明 → `{"left": 名或 None, "right": 名或 None}`。

    - 缺省或 `None`：两侧都不动（返回两个 None，行为与不写完全一致）；
    - 字符串 `"超完美"`/`"完美"`/`"至尊"`：左右两阵都设成这一种；
    - 对象 `{"left": …, "right": …}`：分别设，值可以是名称或 None，键只能是 left/right；
    - 其他值抛 `ValueError`（中文，带上 `where`，由批次解析包成 `BatchError`）。
    """
    if value is None:
        return {"left": None, "right": None}
    if isinstance(value, str):
        name = _name_of(value, where)
        return {"left": name, "right": name}
    if not isinstance(value, dict):
        raise ValueError("%s 必须是养成名称、{\"left\": …, \"right\": …} 对象或 null（实际是%s：%r）"
                         % (where, _type_name(value), value))
    unknown = [str(key) for key in value if key not in SIDES]
    if unknown:
        raise ValueError("%s 有未知键 %s（只能是 left / right）" % (where, "、".join(unknown)))
    parsed = {}
    for side in SIDES:
        item = value.get(side)
        parsed[side] = None if item is None else _name_of(item, "%s.%s" % (where, side))
    return parsed


def setting_text(cultivation, scheme=DEFAULT_SCHEME):
    """一条实验的养成设定 → 「左阵 超完美、右阵 不动（方案 6）」。"""
    declared = cultivation if isinstance(cultivation, dict) else {}
    left = declared.get("left") or "不动"
    right = declared.get("right") or "不动"
    return "左阵 %s、右阵 %s（方案 %d）" % (left, right, scheme)


# ---------------------------------------------------------------- 要切哪些精灵（纯函数）
def slots_to_configure(code):
    """该侧阵型代码里需要切养成的格子：`[(slot, raceId), ...]`（按格子升序）。

    - 角色 `main`（主精灵）与 `link`（`ar=1` 的契约/召唤精灵，占自己的格子）都要切；
    - `attach`（`ar=2` 的同格附属）没有单独的卡，跳过；
    - 白板精英（raceId 在 `WHITEBOARD_RACES`）没有养成模板，跳过；
    - 同一个格子只切一次；代码不合法时返回空列表（交给运行期预检失败）。
    """
    # 迟到导入：batch 也要用本模块的养成名称，顶层互相 import 会成环
    from .batch import visible_lineup

    targets = {}
    for slot, race, role in visible_lineup(code):
        if role not in ("main", "link"):
            continue
        if race in WHITEBOARD_RACES:
            continue
        targets.setdefault(slot, race)
    return sorted(targets.items())


# ---------------------------------------------------------------- 切换流程
def _state_scheme(state):
    return state.get("scheme") if isinstance(state, dict) else None


def _state_preset(state):
    return state.get("preset") if isinstance(state, dict) else None


def _preset_confirmed(state, preset):
    """目标养成页签是金色，并且其余两个都不是金色。"""
    if not isinstance(state, dict):
        return False
    presets = state.get("presets") or {}
    if not presets.get(preset):
        return False
    return not any(selected for name, selected in presets.items() if name != preset)


def _open_panel(ui, side, slot, clicked):
    """点「配」打开养成方案面板并读回状态；打不开时重点 1 次，仍不行抛错。"""
    label = side_label(side)
    point = slot_point(slot)
    for _attempt in range(OPEN_RETRIES + 1):
        ui.click(*point)
        clicked.append("配")
        state = ui.read()
        if _state_scheme(state) is not None:
            return state
    raise CultivationError(
        "%s %d 号格：点了 %d 次「配」都没打开养成方案面板"
        "（6 个方案页签里蓝色不是恰好 1 个）"
        % (label, slot, OPEN_RETRIES + 1))


def _ensure_scheme(ui, side, slot, scheme, clicked):
    """点方案页签并确认已变蓝；确认失败重点 1 次，仍不行抛错。"""
    label = side_label(side)
    point = scheme_point(scheme)
    state = None
    for _attempt in range(CONFIRM_RETRIES + 1):
        ui.click(*point)
        clicked.append("方案%d" % scheme)
        state = ui.read()
        if _state_scheme(state) == scheme:
            return state
    raise CultivationError(
        "%s %d 号格：点方案 %d 后该页签没有变蓝（重新点了 %d 次仍失败）"
        % (label, slot, scheme, CONFIRM_RETRIES + 1))


def _ensure_preset(ui, side, slot, preset, clicked):
    """点养成页签并确认已变金（且其余两个不是金色）；失败重点 1 次，仍不行抛错。"""
    label = side_label(side)
    point = preset_point(preset)
    state = None
    for _attempt in range(CONFIRM_RETRIES + 1):
        ui.click(*point)
        clicked.append(preset)
        state = ui.read()
        if _preset_confirmed(state, preset):
            return state
    raise CultivationError(
        "%s %d 号格：点「%s」后养成页签状态不对"
        "（应为金色且其余两个不是金色；重新点了 %d 次仍失败）"
        % (label, slot, preset, CONFIRM_RETRIES + 1))


def apply_cultivation(ui, side, code, preset, scheme, log=None):
    """把该侧每只有卡的精灵切成「方案 `scheme` + 养成页签 `preset`」。

    `ui` 要提供（真机实现见 `run_batch.CultivationUi`，测试里用假界面）：

    - `enter_lineup(side)`：主界面点该侧「布阵」并等到布阵页，返回是否到位；
    - `click(x, y)`：点一次界面（后台点击）；
    - `read()`：读当前养成方案面板状态（同 `read_panel` 的返回结构），点击后的截图
      滞后由实现自己补足；
    - `close_panel()`：点面板关闭并等到回到布阵页，返回是否到位；
    - `close_lineup()`：点布阵页关闭并等到回到摆阵主界面，返回是否到位。

    `preset` 为 None 时直接返回、一下都不点（报告按规格只有 `side`/`preset`/`slots` 三项）。
    其余情况的报告：

        {"side", "preset", "scheme",
         "slots": [{"slot", "race", "scheme_before", "preset_before", "clicked"}, ...]}

    `scheme_before` 是打开面板时蓝色的方案号，`preset_before` 是打开时金色的养成页签名
    （没有就是 None），`clicked` 是这一格实际点过的动作（「配」/「方案N」/页签名/「关闭」）。
    失败抛 `CultivationError`（中文，写明哪侧、哪格、哪一步）。
    """
    log = log or (lambda _message: None)
    if preset is None:
        # 规格 A4 第 1 步：未声明养成时不碰界面，返回只含 side/preset/slots 的报告
        return {"side": side, "preset": None, "slots": []}
    if not is_scheme_number(scheme):
        raise CultivationError("养成方案号 %r 不合法：只能是 1–6 的整数" % (scheme,))
    if preset not in CULTIVATION_NAMES:
        raise CultivationError("养成页签「%s」不合法：只能是 %s"
                               % (preset, "、".join(CULTIVATION_NAMES)))
    report = {"side": side, "preset": preset, "scheme": scheme, "slots": []}
    label = side_label(side)
    targets = slots_to_configure(code)
    log("%s：开始切换养成（%s，方案 %d，共 %d 只）"
        % (label, preset, scheme, len(targets)))
    if not ui.enter_lineup(side):
        raise CultivationError("%s：点「布阵」后没有进入布阵页" % label)
    for slot, race in targets:
        clicked = []
        state = _open_panel(ui, side, slot, clicked)
        scheme_before = _state_scheme(state)
        preset_before = _state_preset(state)
        log("  %s %d 号格（race %d）：当前方案 %s、养成 %s"
            % (label, slot, race, scheme_before, preset_before or "无"))
        current = state
        if scheme_before != scheme:
            # 每个方案各有自己的养成页签：切方案后要按切换后读到的状态判断，不能沿用打开时的
            current = _ensure_scheme(ui, side, slot, scheme, clicked)
        if not _preset_confirmed(current, preset):
            _ensure_preset(ui, side, slot, preset, clicked)
        if not ui.close_panel():
            raise CultivationError("%s %d 号格：关闭养成方案面板后没有回到布阵页"
                                   % (label, slot))
        clicked.append("关闭")
        report["slots"].append({"slot": slot, "race": race,
                                "scheme_before": scheme_before,
                                "preset_before": preset_before,
                                "clicked": clicked})
    if not ui.close_lineup():
        raise CultivationError("%s：关闭布阵页后没有回到摆阵主界面" % label)
    return report
