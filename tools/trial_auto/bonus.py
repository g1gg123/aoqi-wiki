# -*- coding: utf-8 -*-
"""精灵试用「特殊加成」：读面板、按实验勾选并核对（2026-10-26 M0 校准，2026-11-27 同步 27 项）。

主界面左右阵各有「加成设置」，点开是「特殊加成」面板：共 27 项（14 行×2 列，末行仅第 1 列有
「溯灵强化」；名单顺序直接对齐官方 `petusetrialv2` 的 `PUTContentsUpdate.TEAM_BUFF`），
**点名字切换勾选、可多选、关面板即生效**，导入阵型代码不带它；战报里也看不出勾了哪几项，
所以只能靠「勾完逐项读回核对」来保证批次声明与游戏一致。

实测要点：
- 面板每次打开都回到列表顶部，一屏完整露出 6 行（第 1～6 行）；
- 后台滚轮/拖动都滚不动列表（游戏只认真实鼠标），需要下半部分时短暂切前台用真实滚轮
  （用户 2026-10-26 同意）；滚动不按整行对齐，所以行位置一律在截图里现场定位；
- 一行完整露出时，按钮左边缘那一列底色连续 25 像素；只露半截的行点了无效，跳过；
- 勾选框没勾是一整块黑，勾上后有黄色对勾；
- 按钮文字用灰度模板（`trial_bonus_labels.json`）做归一化相关，整列按「名单里连续的几项」
  联合解码（列表顺序固定），单行认错也不会整体错；个别赛季新增项（如 2026-11-27 的
  「繁花成阵」）尚未采集模板时，自动按同列其余已知行联合定位，不阻断跑批；
- 主界面一栏最多显示 4 条已勾加成（深色框高 38、间距 48），「当前无加成」框只有 24 高。

本模块的像素函数只读 `get(x, y) -> (r, g, b)`（内容坐标），勾选流程只经注入的 `ui` 操作界面，
都可以用合成数据测试。
"""
import json
import os
import time

# 2026-11-27 官方 `petusetrialv2~2026112734379379.swf` (`PUTContentsUpdate.TEAM_BUFF`) 精确顺序：
# 共 27 项，2 列排版（第 14 行仅第 1 列有「溯灵强化」，第 2 列为空 None）。
BONUS_ROWS = (
    ("环境变换", "战意强化"),
    ("繁花成阵", "强敌限制"),
    ("格挡阵之力", "物攻阵之力"),
    ("物防阵之力", "超攻阵之力"),
    ("暴击阵之力", "闪避阵之力"),
    ("命中阵之力", "魔攻阵之力"),
    ("智慧阵之力", "奇迹阵之力"),
    ("神速强化", "专职强化"),
    ("神盾专精", "同属干扰"),
    ("多职协同", "无序有序"),
    ("固伤降低", "七彩炫目"),
    ("职业专攻", "免疫强化"),
    ("女性强化", "同属强化"),
    ("溯灵强化", None),
)
BONUS_COLUMNS = tuple(
    tuple(row[col] for row in BONUS_ROWS if row[col] is not None)
    for col in (0, 1)
)
BONUS_NAMES = tuple(name for row in BONUS_ROWS for name in row if name is not None)
TOP_PAGE = frozenset(name for row in BONUS_ROWS[:6] for name in row if name is not None)   # 打开即完整露出的 12 项

SIDES = ("left", "right")
OPEN_BUTTON = {"left": (103, 395), "right": (872, 395)}   # 主界面「加成设置」
PANEL_CLOSE = (818, 58)                                    # 面板右上角关闭（关即生效）
LABEL_CLICK_X = (535, 703)                                 # 两列按钮的点击横坐标
WHEEL_POINT = (610, 320)                                   # 真实滚轮时鼠标放在列表中间

# 面板列表区（内容坐标）
_COLUMNS = (
    {"scan": 476, "label": (480, 592), "box": (443, 470)},
    {"scan": 642, "label": (647, 759), "box": (609, 636)},
)
LIST_TOP, LIST_BOTTOM = 186, 438
ROW_HEIGHT = 25
PATCH_W, PATCH_H = 56, 10
SHIFTS = tuple((dx, dy) for dy in (-2, -1, 0, 1, 2) for dx in (-1, 0, 1))
MIN_ROW_SCORE = 0.80       # 解码后已模板化每行得分下限（兼容 My奥奇 Flash 与 Air奥奇 Ruffle 渲染）
MIN_DECODE_MARGIN = 0.10   # 最佳起点比次佳起点的平均得分至少高出多少
ROW_ALIGN_TOLERANCE = 2    # 左右两列同一行按钮顶边 y 允许的像素抖动（兼容 Ruffle 抗锯齿）
MAX_MISSING_TEMPLATES_PER_COL = 3   # 单列允许缺失模板的新增项上限（超出视为模板文件残缺）
CHECK_YELLOW_MIN = 40      # 勾选框区域黄色像素多于此数视为已勾（实测已勾 >100、未勾 0）

# 主界面已勾加成栏
MAIN_ENTRY_X = {"left": 36, "right": 819}
MAIN_ENTRY_Y = (165, 365)
MAIN_ENTRY_MIN_RUN = 34
MAIN_COUNT_LIMIT = 4       # 一栏最多显示 4 条：数到 4 时无法确定有没有更多

SCROLL_STEPS = (3, 10)     # 真实滚轮：先到中段（第 7 行完整露出），再到底
VERIFY_READS = 3           # 点完后最多重读几次确认（只重读、不重点）


class BonusError(Exception):
    """特殊加成没能按声明设好或读不出来（消息简体中文）。"""


# ---------------------------------------------------------------- 像素
def make_getter(pixels, offset=(0, 0)):
    """`(宽, 高, BGRA 自上而下字节)` + 内容坐标偏移 → `get(x, y) -> (r, g, b)`。"""
    width, height, bits = pixels
    offset_x, offset_y = offset

    def get(x, y):
        wx, wy = int(x + offset_x), int(y + offset_y)
        if not (0 <= wx < width and 0 <= wy < height):
            return (0, 0, 0)
        index = (wy * width + wx) * 4
        return (bits[index + 2], bits[index + 1], bits[index])

    return get


def _is_button(color):
    red, green, blue = color
    return 80 < red < 170 and 60 < green < 140 and 30 < blue < 100 and red > blue + 30


def find_rows(get, col):
    """某一列完整露出的行（按钮顶边 y，自上而下）；只露半截的行不算。"""
    x = _COLUMNS[col]["scan"]
    tops = []
    start = None
    for y in range(LIST_TOP, LIST_BOTTOM + 2):
        if y <= LIST_BOTTOM and _is_button(get(x, y)):
            if start is None:
                start = y
            continue
        if start is not None and y - start >= ROW_HEIGHT - 1 and start > LIST_TOP:
            tops.append(start)
        start = None
    return tops


def is_checked(get, col, top):
    """该行勾选框里有没有黄色对勾。"""
    x0, x1 = _COLUMNS[col]["box"]
    yellow = 0
    for y in range(top - 6, top + 24):
        for x in range(x0, x1):
            red, green, blue = get(x, y)
            if red > 170 and green > 150 and blue < 110:
                yellow += 1
    return yellow > CHECK_YELLOW_MIN


def _patch(get, col, top, dx=0, dy=0):
    """标签文字区灰度（2×2 平均缩小到 56×10）。"""
    x0, x1 = _COLUMNS[col]["label"]
    values = []
    for y in range(top + 3 + dy, top + 23 + dy, 2):
        for x in range(x0 + dx, x1 + dx, 2):
            total = 0
            for ox, oy in ((0, 0), (1, 0), (0, 1), (1, 1)):
                red, green, blue = get(x + ox, y + oy)
                total += red + green + blue
            values.append(total / 12.0)
    return values


def _normalize(values):
    mean = sum(values) / float(len(values))
    centered = [value - mean for value in values]
    spread = (sum(value * value for value in centered) / len(centered)) ** 0.5 or 1.0
    return [value / spread for value in centered]


def _left_half(values):
    half = PATCH_W // 2
    return [values[row * PATCH_W + col] for row in range(PATCH_H) for col in range(half)]


def _corr(a, b):
    return sum(x * y for x, y in zip(a, b)) / float(len(a))


def load_templates(path=None, require_all=False):
    """读文字模板 → `{名字: (整段归一化, 左半段归一化)}`；文件损坏或缺失过多抛 `BonusError`。

    默认 `require_all=False`：允许个别赛季新增项（如「繁花成阵」）尚未采样模板——解码时
    靠同列其余已知行联合定位即可准确认出该行位置；但已存在的键若长度/类型损坏仍一律报错，
    单列缺超过 `MAX_MISSING_TEMPLATES_PER_COL` 项也视为模板残缺报错。
    传入 `require_all=True` 时要求 `BONUS_NAMES` 全量齐备。
    """
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trial_bonus_labels.json")
    try:
        with open(path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
    except (OSError, ValueError) as exc:
        raise BonusError("读不了特殊加成文字模板 %s：%s" % (path, exc))
    if not isinstance(raw, dict):
        raise BonusError("特殊加成文字模板格式不对（应为 JSON 对象）：%s" % path)
    templates = {}
    missing = []
    for name in BONUS_NAMES:
        if name not in raw:
            missing.append(name)
            continue
        values = raw.get(name)
        if not isinstance(values, list) or len(values) != PATCH_W * PATCH_H:
            raise BonusError("特殊加成文字模板缺少或损坏：%s" % name)
        templates[name] = (_normalize(values), _normalize(_left_half(values)))
    if require_all and missing:
        raise BonusError("特殊加成文字模板缺少或损坏：%s" % "、".join(missing))
    for col in (0, 1):
        col_missing = [name for name in BONUS_COLUMNS[col] if name not in templates]
        if len(col_missing) > MAX_MISSING_TEMPLATES_PER_COL:
            raise BonusError("特殊加成文字模板第 %d 列缺失过多（缺 %d 项：%s）"
                             % (col + 1, len(col_missing), "、".join(col_missing)))
    return templates


def _row_scores(get, col, top, templates):
    """该行与本列已有模板的名字得分（整段与左半段相关各半，取 15 个偏移里的最高）。"""
    patches = []
    for dx, dy in SHIFTS:
        values = _patch(get, col, top, dx, dy)
        patches.append((_normalize(values), _normalize(_left_half(values))))
    scores = {}
    for name in BONUS_COLUMNS[col]:
        tpl = templates.get(name)
        if tpl is None:
            continue
        full_t, left_t = tpl
        scores[name] = max(0.5 * _corr(full_p, full_t) + 0.5 * _corr(left_p, left_t)
                           for full_p, left_p in patches)
    return scores


def _decode_column(get, col, tops, templates):
    """按「名单里连续的几项」联合解码一列；返回 (起始行号, 每行得分列表，未采模板项为 None)。"""
    names = BONUS_COLUMNS[col]
    if len(tops) > len(names):
        raise BonusError("特殊加成面板第 %d 列露出 %d 行，超过已知 %d 项（可能是热更新新增了更多条目）"
                         % (col + 1, len(tops), len(names)))
    rows = [_row_scores(get, col, top, templates) for top in tops]
    min_scored = min(len(tops), max(2, len(tops) - MAX_MISSING_TEMPLATES_PER_COL))
    candidates = []
    for start in range(0, len(names) - len(tops) + 1):
        per_row = [rows[i].get(names[start + i]) for i in range(len(tops))]
        scored = [score for score in per_row if score is not None]
        if len(scored) < min_scored:
            continue
        candidates.append((sum(scored) / float(len(scored)), start, per_row, scored))
    if not candidates:
        raise BonusError("特殊加成面板第 %d 列缺少足够文字模板，无法解码" % (col + 1))
    candidates.sort(key=lambda item: -item[0])
    best_avg, best_start, per_row, scored = candidates[0]
    if len(candidates) > 1 and best_avg - candidates[1][0] < MIN_DECODE_MARGIN:
        raise BonusError("特殊加成面板第 %d 列认不准（最佳与次佳起点只差 %.3f）"
                         % (col + 1, best_avg - candidates[1][0]))
    worst = min(scored)
    if worst < MIN_ROW_SCORE:
        raise BonusError("特殊加成面板第 %d 列有一行文字对不上模板（得分 %.3f，可能是热更新改了"
                         "列表，请重新校准）" % (col + 1, worst))
    return best_start, per_row


def _columns_aligned(start_0, tops_0, start_1, tops_1):
    """两列是否对齐：起点相同，且逐行 y 差 ≤ `ROW_ALIGN_TOLERANCE`。

    支持奇数总项（如 27 项：第 1 列 14 项、第 2 列 13 项）：滚到底部时第 1 列比第 2 列
    多露最后 1 行，只要前 `len(tops_1)` 行对齐且第 1 列恰好触底就视为合法对齐。
    """
    if start_0 != start_1:
        return False
    if len(tops_0) == len(tops_1):
        pair_count = len(tops_0)
    elif (len(BONUS_COLUMNS[0]) == len(BONUS_COLUMNS[1]) + 1
          and len(tops_0) == len(tops_1) + 1
          and start_0 + len(tops_0) == len(BONUS_COLUMNS[0])):
        pair_count = len(tops_1)
    else:
        return False
    return all(abs(tops_0[i] - tops_1[i]) <= ROW_ALIGN_TOLERANCE for i in range(pair_count))


def read_panel(get, templates):
    """读当前露出的整行：`[{"name", "col", "top", "checked", "score"}]`。读不出抛 `BonusError`。"""
    result = []
    starts = []
    for col in (0, 1):
        tops = find_rows(get, col)
        if not tops:
            raise BonusError("特殊加成面板第 %d 列没有找到完整露出的行（面板没打开或界面变了）"
                             % (col + 1))
        start, scores = _decode_column(get, col, tops, templates)
        starts.append((start, tuple(tops)))
        for index, top in enumerate(tops):
            result.append({"name": BONUS_COLUMNS[col][start + index], "col": col, "top": top,
                           "checked": is_checked(get, col, top), "score": scores[index]})
    if not _columns_aligned(starts[0][0], starts[0][1], starts[1][0], starts[1][1]):
        raise BonusError("特殊加成面板两列对不齐（第 1 列从第 %d 行起 %d 行、第 2 列从第 %d 行起 %d 行）"
                         % (starts[0][0] + 1, len(starts[0][1]),
                            starts[1][0] + 1, len(starts[1][1])))
    return result


def sample_panel_templates(get, templates=None, start_row=None):
    """从当前特殊加成面板画面采样所有可见整行的灰度模板 → `{名称: [560 个整数灰度]}`。

    `start_row` 为 None 时，先用 `read_panel(get, templates)` 解码出当前起始行，再逐行采样；
    传入整数 `start_row` 时直接按 `BONUS_ROWS[start_row:]` 对齐采样（用于全量重采/换客户端字体）。
    """
    sampled = {}
    if start_row is None:
        if templates is None:
            templates = load_templates()
        rows = read_panel(get, templates)
        for row in rows:
            values = _patch(get, row["col"], row["top"])
            sampled[row["name"]] = [int(round(v)) for v in values]
        return sampled
    tops_by_col = [find_rows(get, col) for col in (0, 1)]
    if not tops_by_col[0] or not tops_by_col[1]:
        raise BonusError("特殊加成面板没有找到完整露出的行，无法采样模板")
    if not _columns_aligned(start_row, tops_by_col[0], start_row, tops_by_col[1]):
        raise BonusError("特殊加成面板两列不对齐，无法按第 %d 行起点采样模板" % (start_row + 1))
    for col in (0, 1):
        names = BONUS_COLUMNS[col]
        for index, top in enumerate(tops_by_col[col]):
            row_idx = start_row + index
            if row_idx >= len(names):
                raise BonusError("采样越界：第 %d 列第 %d 行超出已知列表" % (col + 1, row_idx + 1))
            values = _patch(get, col, top)
            sampled[names[row_idx]] = [int(round(v)) for v in values]
    return sampled


def click_point(row):
    """某一行按钮的点击位置（点名字即切换勾选）。"""
    return (LABEL_CLICK_X[row["col"]], row["top"] + ROW_HEIGHT // 2)


def main_count(get, side):
    """主界面该侧已勾加成的条数（0～4；4 表示「至少 4 条」）。"""
    x = MAIN_ENTRY_X[side]
    count = 0
    start = None
    for y in range(MAIN_ENTRY_Y[0], MAIN_ENTRY_Y[1] + 2):
        dark = y <= MAIN_ENTRY_Y[1] and sum(get(x, y)) < 200
        if dark:
            if start is None:
                start = y
            continue
        if start is not None and y - start >= MAIN_ENTRY_MIN_RUN:
            count += 1
        start = None
    return min(count, MAIN_COUNT_LIMIT)


# ---------------------------------------------------------------- 勾选流程
def parse_bonus(value, where="bonus"):
    """批次里的 `bonus` 声明 → `{"left": [...], "right": [...]}`（缺省两侧都不勾）。"""
    if value is None:
        return {"left": [], "right": []}
    if not isinstance(value, dict):
        raise ValueError("%s 必须是 JSON 对象（形如 {\"left\": [...], \"right\": [...]}）" % where)
    unknown = [key for key in value if key not in SIDES]
    if unknown:
        raise ValueError("%s 有未知键 %s（只能是 left / right）" % (where, "、".join(unknown)))
    parsed = {}
    for side in SIDES:
        names = value.get(side, [])
        if names is None:
            names = []
        if not isinstance(names, list):
            raise ValueError("%s.%s 必须是加成名称列表" % (where, side))
        seen = []
        for name in names:
            if not isinstance(name, str) or name.strip() not in BONUS_NAMES:
                raise ValueError("%s.%s 里的「%s」不是特殊加成面板里的名称（可选：%s）"
                                 % (where, side, name, "、".join(BONUS_NAMES)))
            name = name.strip()
            if name in seen:
                raise ValueError("%s.%s 里「%s」重复" % (where, side, name))
            seen.append(name)
        parsed[side] = seen
    return parsed


def apply_bonus(ui, side, desired, log=None, settle=0.6):
    """把该侧特殊加成设成恰好 `desired`，并逐项读回核对；返回报告 dict，失败抛 `BonusError`。

    `ui` 要提供：`open(side)`（打开面板，返回是否到位）、`close()`（关面板回主界面，返回是否
    到位）、`read()`（读当前露出的整行，同 `read_panel`）、`count(side)`（主界面条数）、
    `click(x, y)`、`scroll(notches)`（**真实滚轮**，正数向下；会短暂切前台）、`sleep(秒)`。

    流程：
    1. 目标为空且主界面 0 条 → 不打开面板；
    2. 打开面板（顶部 12 项）逐项对齐勾选并读回核对；目标都在顶部且少于 4 项时，关面板数
       主界面条数，等于目标数即完成（没勾下半部分的项）——全程不切前台；
    3. 否则用真实滚轮到中段、到底，每段都对齐并核对，26 项全部见过后关面板。
    """
    log = log or (lambda _message: None)
    want = list(desired or [])
    target = set(want)
    for name in want:
        if name not in BONUS_NAMES:
            raise BonusError("未知的特殊加成：%s" % name)
    report = {"side": side, "desired": want, "verified": None, "foreground_scrolls": 0,
              "states": {}}
    if not target and ui.count(side) == 0:
        report["verified"] = "count"
        return report

    def sync_visible():
        rows = ui.read()
        toggles = [row for row in rows if row["checked"] != (row["name"] in target)]
        for row in toggles:
            ui.click(*click_point(row))
            ui.sleep(settle)
        wrong = []
        for attempt in range(VERIFY_READS if toggles else 1):
            if toggles:
                if attempt:
                    ui.sleep(settle)   # 只重读、不重点：截图有滞后，可能还是点击前的画面
                rows = ui.read()
            wrong = [row for row in rows if row["checked"] != (row["name"] in target)]
            if not wrong:
                break
        if wrong:
            row = wrong[0]
            raise BonusError("特殊加成「%s」点了之后状态仍不对（应%s勾选）"
                             % (row["name"], "" if row["name"] in target else "不"))
        for row in rows:
            report["states"][row["name"]] = row["checked"]
        return rows

    def open_panel():
        if not ui.open(side):
            raise BonusError("%s「加成设置」面板没有打开" % _side_label(side))

    def close_panel():
        if not ui.close():
            raise BonusError("关闭特殊加成面板后没有回到摆阵主界面")

    open_panel()
    sync_visible()
    if len(target) < MAIN_COUNT_LIMIT and target <= set(report["states"]):
        close_panel()
        shown = ui.count(side)
        if shown == len(target):
            report["verified"] = "count"
            return report
        log("%s主界面显示 %d 条加成、目标 %d 条：下半部分还有勾选，切前台滚动检查"
            % (_side_label(side), shown, len(target)))
        open_panel()
        sync_visible()
    for notches in SCROLL_STEPS:
        log("%s特殊加成：短暂切前台用真实滚轮滚动列表（%d 格）" % (_side_label(side), notches))
        ui.scroll(notches)
        report["foreground_scrolls"] += 1
        ui.sleep(settle)
        sync_visible()
    missing = [name for name in BONUS_NAMES if name not in report["states"]]
    if missing:
        raise BonusError("滚动后仍有特殊加成没看到：%s" % "、".join(missing))
    close_panel()
    if len(target) < MAIN_COUNT_LIMIT:
        shown = ui.count(side)
        if shown != len(target):
            raise BonusError("%s主界面显示 %d 条加成，与目标 %d 条不符"
                             % (_side_label(side), shown, len(target)))
    report["verified"] = "full"
    return report


def _side_label(side):
    return "左阵" if side == "left" else "右阵"


# ---------------------------------------------------------------- 真实滚轮（切前台）
FOREGROUND_TRIES = 3
def foreground_wheel(hwnd, client_xy, notches, log=None, settle=0.6):
    """短暂把游戏切到前台，鼠标移到 `client_xy` 用真实滚轮滚 `notches` 格（正数向下），
    然后把鼠标位置与原前台窗口还原。切不到前台抛 `BonusError`（不在别的窗口上滚）。"""
    import ctypes
    import ctypes.wintypes as wt

    from tools.arena_rank import ui as arena_ui
    from tools.arena_rank import win32

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wt.HWND
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    point = wt.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    previous = user32.GetForegroundWindow()
    try:
        # 2026-10-26 big-2-qc2：偶发一次切前台失败就丢了整场，改成隔 0.5 秒再试，共 3 次
        for _attempt in range(FOREGROUND_TRIES):
            if win32.force_foreground(hwnd):
                break
            time.sleep(0.5)
        else:
            raise BonusError("没能把游戏窗口切到前台，取消滚动（避免滚到别的窗口）")
        screen_x, screen_y = arena_ui.game_to_screen(hwnd, client_xy[0], client_xy[1])
        user32.SetCursorPos(screen_x, screen_y)
        time.sleep(0.15)
        delta = -120 if notches > 0 else 120
        for _ in range(abs(int(notches))):
            user32.mouse_event(0x0800, 0, 0, ctypes.c_uint32(delta).value, 0)
            time.sleep(0.12)
        time.sleep(settle)
    finally:
        user32.SetCursorPos(point.x, point.y)
        if previous and previous != hwnd:
            if not user32.SetForegroundWindow(previous) and log:
                log("没能把前台还原回原来的窗口（可手动切回）")
