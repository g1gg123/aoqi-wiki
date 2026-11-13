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

**兜底（主人 2026-11-13 指示，2026-11-13 落地）**：界面态「切不到」——面板打不开
（`STEP_OPEN_PANEL`）、方案页签点了没变蓝（`STEP_SCHEME_TAB`）、养成页签状态不对
（`STEP_PRESET_TAB`）——不再中断整批。默认（`strict=False`）时记一条中文警告（哪侧、
哪格、哪一步、读到的像素判定），然后**当作已切成「超完美」**继续跑下一格与下一场；
报告里逐格留痕（`fallback_slots`），由 `runner` 汇总进 `manifest.cultivation_fallbacks`。
`strict=True`（命令行 `--cultivation-strict` 或批次 `cultivation_strict`）时逐位退回
2026-11-13 之前的严格行为：抛同样的中文 `CultivationError`、判本场失败、停批（且**不点关闭**）。
进不了布阵页、关不掉面板/布阵页、参数非法等**不是**「切不到养成」，兜底不接管。

兜底时**一律先关一次面板**（t4 F1，2026-11-13 第二轮）：读不出状态也可能是面板真的开着，
养成方案面板是模态的，会吃掉后续格子的点击（那样后面几格会「报告成功」而游戏里其实没切）。
关不掉就按硬失败抛与既有同型的错误，不继续往下跑。警告前缀固定 `FALLBACK_PREFIX`
（「养成兜底：」），日志与 manifest 都靠它 grep 兜底记录。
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

# ---------------------------------------------------------------- 兜底（主人 2026-11-13 指示）
# 界面上「切不到」的两种情况（面板打不开、页签点了状态不对）不再中断整批：记一条中文警告
# （哪侧、哪格、哪一步、读到的像素判定）留痕，然后**当作已切成「超完美」**继续跑下一格/下一场。
# 只有这两类界面态判定走兜底；进不了布阵页、关不掉面板/布阵页、参数非法等仍是硬失败。
FALLBACK_PRESET = "超完美"
# 警告前缀：主人与日志都靠这五个字 grep 兜底记录（t4 F4 要求被测试锁住，不许随手改）
FALLBACK_PREFIX = "养成兜底："
STEP_OPEN_PANEL = "打开养成方案面板"
STEP_SCHEME_TAB = "点方案页签"
STEP_PRESET_TAB = "点养成页签"
# 每步失败时给人看的一句话（警告里写「哪一步」时用，比步骤名更直白）
STEP_PROBLEMS = {
    STEP_OPEN_PANEL: "面板打不开",
    STEP_SCHEME_TAB: "方案页签没变蓝",
    STEP_PRESET_TAB: "养成页签状态不对",
}


class CultivationError(Exception):
    """养成方案没能按声明设好（消息简体中文，写明哪侧、哪格、哪一步）。

    兜底留痕时还要能说清「哪一步」与「读到的像素判定」，所以额外带三个可选属性：

    - `state`：失败那一刻读到的面板状态（`read_panel` 的返回结构或 None）；
    - `step`：失败发生在哪一步（`STEP_OPEN_PANEL`/`STEP_SCHEME_TAB`/`STEP_PRESET_TAB`）；
    - `tail`：消息里「哪侧哪格：」之后的那半句（严格模式的报错原文就是它）。

    严格模式抛出的消息文字与 2026-11-13 之前**逐位相同**（同样由这三段拼出）。
    """

    def __init__(self, message, state=None, step=None, tail=None):
        Exception.__init__(self, message)
        self.state = state
        self.step = step
        self.tail = tail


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


class StepError(CultivationError):
    """「切不到养成」的三步之一失败（面板打不开 / 方案页签没变蓝 / 养成页签状态不对）。

    是 `CultivationError` 的子类：严格模式直接抛出它，消息与 2026-11-13 之前**逐位相同**
    （`str()` 就是那句话），所以运行期仍然按「设置养成方案失败」判本场失败、照旧停批；
    默认模式由 `apply_cultivation` 接住，记警告后按「超完美」继续。
    """


def _raise_step(label, slot, tail, state, step):
    """按既有消息格式抛 `StepError`，并带上「哪一步」与该处读到的状态。

    消息文字 = 「<侧> <格> 号格：」+ `tail`，与 2026-11-13 之前逐位相同；多出来的
    `state`/`step`/`tail` 三个属性只给兜底逻辑拼警告用。
    """
    message = "%s %d 号格：%s" % (label, slot, tail)
    raise StepError(message, state=state, step=step, tail=tail)


def _configure_slot(ui, side, slot, race, preset, scheme, clicked, log, label):
    """把一格切到「方案 `scheme` + 养成页签 `preset`」，返回打开面板时读到的状态三项。

    三步都成功才返回；「切不到」（面板打不开、方案页签没变蓝、养成页签状态不对）抛
    `StepError` 给调用方决定是兜底还是严格失败。
    """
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
    return state, scheme_before, preset_before


def _open_panel(ui, side, slot, clicked):
    """点「配」打开养成方案面板并读回状态；打不开时重点 1 次，仍不行抛错。"""
    label = side_label(side)
    point = slot_point(slot)
    state = None
    for _attempt in range(OPEN_RETRIES + 1):
        ui.click(*point)
        clicked.append("配")
        state = ui.read()
        if _state_scheme(state) is not None:
            return state
    _raise_step(label, slot,
                "点了 %d 次「配」都没打开养成方案面板（6 个方案页签里蓝色不是恰好 1 个）"
                % (OPEN_RETRIES + 1),
                state, STEP_OPEN_PANEL)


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
    _raise_step(label, slot,
                "点方案 %d 后该页签没有变蓝（重新点了 %d 次仍失败）"
                % (scheme, CONFIRM_RETRIES + 1),
                state, STEP_SCHEME_TAB)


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
    _raise_step(label, slot,
                "点「%s」后养成页签状态不对（应为金色且其余两个不是金色；重新点了 %d 次仍失败）"
                % (preset, CONFIRM_RETRIES + 1),
                state, STEP_PRESET_TAB)


# ---------------------------------------------------------------- 兜底留痕（纯函数）
def panel_decision(state):
    """把一帧面板状态压成一条中文像素判定（警告与日志共用，便于事后追溯）。

    `state` 不是 `read_panel` 的形状时（截图失败、没注入）一律写「读不到」。
    """
    data = state if isinstance(state, dict) else {}
    schemes = data.get("schemes")
    if isinstance(schemes, (list, tuple)) and len(schemes) == len(SCHEME_NUMBERS):
        blue = ["%d" % number for number, selected in zip(SCHEME_NUMBERS, schemes) if selected]
        blue_text = "、".join(blue) if blue else "无"
    else:
        blue_text = "读不到"
    presets = data.get("presets")
    if isinstance(presets, dict):
        gold = [name for name in CULTIVATION_NAMES if presets.get(name)]
        gold_text = "、".join(gold) if gold else "无"
    else:
        gold_text = "读不到"
    scheme = data.get("scheme")
    preset = data.get("preset")
    return ("蓝色方案页签 %s；金色养成页签 %s；方案判定 %s；养成判定 %s"
            % (blue_text, gold_text, scheme if scheme is not None else "无", preset or "无"))


def fallback_preset(preset):
    """兜底时实际按哪种养成继续：一律「超完美」（主人 2026-11-13 口径）。

    `preset` 只是声明值，兜底不看它——声明的哪怕是「至尊」，切不到也按「超完美」跑完。
    """
    return FALLBACK_PRESET


def fallback_summary(side, preset, entries):
    """同一场同一侧的兜底汇总（日志里每侧只记这一条，逐格明细在 `fallback_slots`）。

    写清哪侧、哪几格、每格哪一步、读到的像素判定，避免一次跑批刷出几十行警告。
    """
    label = side_label(side)
    parts = []
    for item in entries or []:
        parts.append("%d 号格（%s；像素判定：%s）"
                     % (item.get("slot"), step_problem(item.get("step")),
                        item.get("decision") or "读不到"))
    return ("%s%s共 %d 格切不到（声明「%s」，按「%s」继续）：%s"
            % (FALLBACK_PREFIX, label, len(parts), preset, fallback_preset(preset),
               "；".join(parts)))


def step_problem(step):
    """「哪一步」的中文说明（认不出就给原始值）。"""
    return STEP_PROBLEMS.get(step, step or "切换养成")


def fallback_warning(side, slot, step, preset, error, state=None, total=None):
    """单格兜底留痕：写清哪侧、哪格、哪一步、读到的像素判定（进 manifest 逐格明细）。

    `state` 缺省用 `error.state`（失败那一刻读到的面板状态）；`error` 可以是异常，
    也可以是一段说明文字。`total` 给了就带上「第 i/N 格」，便于事后定位。
    """
    label = side_label(side)
    detail = getattr(error, "tail", None) or str(error)
    where = "%s %d 号格" % (label, slot)
    if isinstance(total, tuple) and len(total) == 2:
        where += "（第 %d/%d 格）" % total
    return ("%s%s %s（声明「%s」）：%s；按「%s」继续"
            "（像素判定：%s）"
            % (FALLBACK_PREFIX, where, step_problem(step), preset, detail,
               fallback_preset(preset),
               panel_decision(state if state is not None else getattr(error, "state", None))))


def apply_cultivation(ui, side, code, preset, scheme, log=None, strict=False):
    """把该侧每只有卡的精灵切成「方案 `scheme` + 养成页签 `preset`」。

    `ui` 要提供（真机实现见 `run_batch.CultivationUi`，测试里用假界面）：

    - `enter_lineup(side)`：主界面点该侧「布阵」并等到布阵页，返回是否到位；
    - `click(x, y)`：点一次界面（后台点击）；
    - `read()`：读当前养成方案面板状态（同 `read_panel` 的返回结构），点击后的截图
      滞后由实现自己补足；
    - `close_panel()`：点面板关闭并等到回到布阵页，返回是否到位；
    - `close_lineup()`：点布阵页关闭并等到回到摆阵主界面，返回是否到位。

    `preset` 为 None 时直接返回、一下都不点（报告按规格只有 `side`/`preset`/`slots` 三项）。
    其余情况的报告（未走兜底时 `fallback` 为 False、`fallback_slots` 为空，其余键与之前一致）：

        {"side", "preset", "scheme", "fallback", "fallback_slots",
         "slots": [{"slot", "race", "scheme_before", "preset_before", "clicked"}, ...]}

    `scheme_before` 是打开面板时蓝色的方案号，`preset_before` 是打开时金色的养成页签名
    （没有就是 None），`clicked` 是这一格实际点过的动作（「配」/「方案N」/页签名/「关闭」）。

    **兜底（主人 2026-11-13 指示）**：`strict=False`（默认）时，「面板打不开」「页签点了状态
    不对」这两类界面态判定不再中断整批——记一条中文警告（哪侧、哪格、哪一步、读到的像素判定）
    后按「超完美」继续这一格与后续格子，报告里那一格的 `fallback` 写明留痕内容。进不了布阵页、
    关不掉面板/布阵页、参数非法等仍然抛 `CultivationError`（这类不是「切不到养成」）。
    `strict=True` 时行为与 2026-11-13 之前**逐位一致**：任何一步设不好都抛同样的中文失败原因。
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
    fallback = fallback_preset(preset)
    report = {"side": side, "preset": preset, "scheme": scheme, "slots": [],
              "fallback": False, "fallback_slots": []}
    label = side_label(side)
    targets = slots_to_configure(code)
    log("%s：开始切换养成（%s，方案 %d，共 %d 只）"
        % (label, preset, scheme, len(targets)))
    if not ui.enter_lineup(side):
        raise CultivationError("%s：点「布阵」后没有进入布阵页" % label)
    for position, (slot, race) in enumerate(targets, 1):
        clicked = []
        try:
            state, scheme_before, preset_before = _configure_slot(
                ui, side, slot, race, preset, scheme, clicked, log, label)
        except StepError as exc:
            # StepError 只有本模块的「切不到」三步会抛（参数非法与关面板/关布阵页都是
            # 直接 CultivationError），所以这里不必再按 step 二次判断
            if strict:
                # 严格模式：抛与 2026-11-13 之前完全同型的 CultivationError（消息逐位相同）
                raise CultivationError(str(exc), state=exc.state, step=exc.step,
                                       tail=exc.tail)
            # 兜底：这一格按「超完美」继续。**先无条件关一次面板**（t4 F1，2026-11-13）：
            # 「读不出状态」（scheme_before 为 None）也可能是面板真的开着、只是像素没读对；
            # 模态面板会吃掉后续格子的点击，让后面几格记「成功」而游戏里其实没切。
            # 所以不管读没读到状态都关一次并等回布阵页，关不掉按硬失败（与既有同型）。
            scheme_before = _state_scheme(exc.state)
            preset_before = _state_preset(exc.state)
            warning = fallback_warning(side, slot, exc.step, preset, exc,
                                       state=exc.state, total=(position, len(targets)))
            report["fallback"] = True
            report["fallback_slots"].append({"slot": slot, "race": race,
                                             "step": exc.step,
                                             "preset": fallback,
                                             "reason": str(exc),
                                             "decision": panel_decision(exc.state),
                                             "warning": warning})
            if not ui.close_panel():
                raise CultivationError("%s %d 号格：关闭养成方案面板后没有回到布阵页"
                                       % (label, slot))
            clicked.append("关闭")
            report["slots"].append({"slot": slot, "race": race,
                                    "scheme_before": scheme_before,
                                    "preset_before": preset_before,
                                    "clicked": clicked,
                                    "fallback": True,
                                    "fallback_step": exc.step,
                                    "fallback_preset": fallback})
            continue
        if not ui.close_panel():
            raise CultivationError("%s %d 号格：关闭养成方案面板后没有回到布阵页"
                                   % (label, slot))
        clicked.append("关闭")
        report["slots"].append({"slot": slot, "race": race,
                                "scheme_before": scheme_before,
                                "preset_before": preset_before,
                                "clicked": clicked})
    if report["fallback_slots"]:
        # 同一场同一侧只记一条汇总（不刷屏）；逐格明细进报告的 fallback_slots，
        # 由 runner 汇总进 manifest.cultivation_fallbacks，事后可逐格追溯
        log("警告：" + fallback_summary(side, preset, report["fallback_slots"]))
    if not ui.close_lineup():
        raise CultivationError("%s：关闭布阵页后没有回到摆阵主界面" % label)
    return report
