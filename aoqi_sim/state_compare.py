# -*- coding: utf-8 -*-
"""状态持续时间对照：给 ``state_timeline.compare`` 的行补分类并汇总。

只放纯函数：不读写文件、不联网。命令行入口见 ``tools/state_compare_all.py``。

分类口径
--------
``classify_row`` 的 ``category`` 依次判断（先把「只在一边」的情况分出去）：

- ``只在模拟``：战报没有这个区间、引擎有。
- ``只在战报-目标同记录阵亡`` / ``只在战报-其他``：战报有、引擎没有；前者的判定是
  「战报区间的开始纪录号在 ``report_tl["deaths"]`` 里」（``state_timeline.report_timeline``
  输出的「该单位生命变成 0 的记录」）。拿不到阵亡信息时一律归后者。
- ``一边未结束``：两边都有区间，但恰好一边的结束位置是 None（另一边不是）。
- 两边结束记录号都在时：``引擎早结束``（引擎结束 < 战报结束）、``引擎晚结束``
  （引擎结束 > 战报结束）、否则比较开始记号——相同是 ``一致``，不同（含一边没有开始记号）
  是 ``结束相同开始不同``。
- 两边都还没结束（结束位置都是 None）时同样比较开始记号：相同 ``一致``，不同
  ``结束相同开始不同``。

``round_boundary`` 的判定（``classify_row`` 文档字符串里同样写明）：引擎区间带结束位置，
且 ``end_reason`` 为 ``"到期"``，且结束位置的大回合号与开始位置的大回合号不同 →
``True``（到期发生在新的大回合开始时）；两处大回合号都拿得到但原因不是到期、
或大回合号相同 → ``False``；没有引擎区间、没有结束位置或大回合号拿不到 → ``None``。
"""
from .state_timeline import BATTLE_START, _as_int, _record_of, _start_mark

# 分类的全部取值（顺序固定，汇总里每个都出现）
CATEGORIES = ("一致", "结束相同开始不同", "引擎早结束", "引擎晚结束", "一边未结束",
              "只在战报-目标同记录阵亡", "只在战报-其他", "只在模拟")

# 持续时间按「计法|剩余次数」计数；没有持续时间时记在这个键下
NO_DURATION = "无持续时间"

# 每个 category 最多留几个例子
EXAMPLE_LIMIT = 5


# ------------------------------------------------------------------ 小工具
def _start_record(position):
    """开始位置的记录号：开战按 0 算；没有位置或记录号不是整数时 None。"""
    mark = _start_mark(position)
    if mark == BATTLE_START:
        return 0
    if isinstance(mark, int) and not isinstance(mark, bool):
        return mark
    return None


def _end_record(position):
    """结束位置的记录号；没有位置或记录号不是整数时 None。"""
    record = _record_of(position)
    return record if isinstance(record, int) and not isinstance(record, bool) else None


def _delta(end, start):
    """``end − start``；一端是 None 时 None。"""
    if end is None or start is None:
        return None
    return end - start


def _duration_of(sim_interval):
    """引擎区间的持续时间副本；没有区间或没有持续时间时 None。"""
    if not isinstance(sim_interval, dict):
        return None
    duration = sim_interval.get("duration")
    if not isinstance(duration, dict):
        return None
    unit = duration.get("unit")
    left = _as_int(duration.get("left"))
    if not isinstance(unit, str) or not unit or left is None:
        return None
    return {"unit": unit, "left": left}


def _round_of(position):
    """位置的大回合号；拿不到时 None。"""
    if not isinstance(position, dict):
        return None
    return _as_int(position.get("round"))


def _round_boundary(sim_interval):
    """引擎区间是否在「新的大回合开始」时到期（判定见模块文档字符串）。"""
    if not isinstance(sim_interval, dict) or not isinstance(sim_interval.get("end"), dict):
        return None
    start_round = _round_of(sim_interval.get("start"))
    end_round = _round_of(sim_interval.get("end"))
    if start_round is None or end_round is None:
        return None
    return bool(sim_interval.get("end_reason") == "到期" and end_round != start_round)


def _death_start(report_tl, unit, report_interval):
    """战报区间的开始记录号是否是该单位的阵亡记录（拿不到阵亡信息时 False）。"""
    if not isinstance(report_interval, dict):
        return False
    record = _start_record(report_interval.get("start"))
    if record is None:
        return False
    deaths = (report_tl or {}).get("deaths")
    if not isinstance(deaths, dict):
        return False
    records = deaths.get(unit) or []
    if not isinstance(records, (list, tuple, set)):
        return False
    for item in records:
        number = _as_int(item)
        if number is not None and number == record:
            return True
    return False


def _category(row, report_interval, sim_interval, report_tl):
    """按模块文档字符串的顺序给出分类。"""
    if sim_interval is None:
        if _death_start(report_tl, (row or {}).get("unit"), report_interval):
            return "只在战报-目标同记录阵亡"
        return "只在战报-其他"
    if report_interval is None:
        return "只在模拟"
    report_end = _end_record(report_interval.get("end"))
    sim_end = _end_record(sim_interval.get("end"))
    if (report_end is None) != (sim_end is None):
        return "一边未结束"
    if report_end is not None:
        delta = sim_end - report_end
        if delta < 0:
            return "引擎早结束"
        if delta > 0:
            return "引擎晚结束"
    # 结束相同（或都还没结束）：看开始记号
    if _start_record(report_interval.get("start")) == _start_record(sim_interval.get("start")):
        return "一致"
    return "结束相同开始不同"


# ------------------------------------------------------------------ 分类
def classify_row(row, report_tl=None, sim_tl=None):
    """在 ``state_timeline.compare`` 的一行上补持续时间与分类，返回新字典（不改原行）。

    追加的键：

    - ``sim_duration``：引擎区间的 ``duration``（``{"unit": …, "left": …}`` 副本；没有引擎区间时 None）。
    - ``end_delta``：两边都有结束记录号时 = 引擎结束记录 − 战报结束记录，否则 None。
    - ``start_delta``：同理；开始记号是「开战」时按 0 算，一边拿不到开始记号时 None。
    - ``category``：取值见模块文档字符串。
    - ``round_boundary``：**判定**——引擎区间有结束位置、``end_reason == "到期"``、且结束位置
      的大回合号与开始位置的大回合号不同时为 True（即到期落在新的大回合开始）；两处大回合号
      都拿得到但原因不是「到期」或大回合号相同为 False；缺少引擎区间/结束位置/大回合号时 None。

    ``report_tl`` 用来查 ``deaths``（战报里生命变成 0 的记录），``sim_tl`` 目前只保留参数位。
    """
    source = dict(row or {})
    report_interval = source.get("report")
    sim_interval = source.get("sim")
    result = dict(source)
    result["sim_duration"] = _duration_of(sim_interval)
    result["end_delta"] = _delta(
        _end_record((sim_interval or {}).get("end")) if isinstance(sim_interval, dict) else None,
        _end_record((report_interval or {}).get("end")) if isinstance(report_interval, dict) else None)
    result["start_delta"] = _delta(
        _start_record((sim_interval or {}).get("start")) if isinstance(sim_interval, dict) else None,
        _start_record((report_interval or {}).get("start")) if isinstance(report_interval, dict) else None)
    result["category"] = _category(source, report_interval, sim_interval, report_tl)
    result["round_boundary"] = _round_boundary(sim_interval)
    return result


# ------------------------------------------------------------------ 汇总
def _duration_key(sim_duration):
    """持续时间 → 汇总用的键：``"完整回合|2"``，没有持续时间时 ``"无持续时间"``。"""
    if not isinstance(sim_duration, dict):
        return NO_DURATION
    unit = sim_duration.get("unit")
    left = _as_int(sim_duration.get("left"))
    if not isinstance(unit, str) or not unit or left is None:
        return NO_DURATION
    return "%s|%d" % (unit, left)


def _duration_unit(sim_duration):
    """持续时间 → 计法（不带剩余次数）：``"完整回合"``；没有持续时间时 ``"无持续时间"``。"""
    if not isinstance(sim_duration, dict):
        return NO_DURATION
    unit = sim_duration.get("unit")
    left = _as_int(sim_duration.get("left"))
    if not isinstance(unit, str) or not unit or left is None:
        return NO_DURATION
    return unit


def _example(case, row):
    """一个例子：``{case, unit, report: [开始, 结束], sim: [开始, 结束]}``。"""
    report_interval = row.get("report")
    sim_interval = row.get("sim")
    return {"case": case, "unit": row.get("unit"),
            "report": _span(report_interval), "sim": _span(sim_interval)}


def _span(interval):
    """区间的「开始记号、结束记录号」；「开战」原样写，缺的一端 None。"""
    if not isinstance(interval, dict):
        return [None, None]
    return [_start_mark(interval.get("start")), _end_record(interval.get("end"))]


def _empty_categories():
    return {category: 0 for category in CATEGORIES}


def summarize(case_rows):
    """``{场次名: [classify_row 的结果…]}`` → 按状态名与按持续计法的汇总（可直接 json.dump）。

    返回::

        {"cases": 场次数, "rows": 区间行数, "categories": [全部取值],
         "by_status": {状态名: {"count": 行数,
                                "categories": {category: 计数},
                                "durations": {"计法|剩余": 计数, "无持续时间": 计数},
                                "examples": {category: [最多 5 个例子…]}}},
         "by_duration_unit": {"大回合"/…/"无持续时间": {"count": 行数, "categories": {…}}},
         "example_limit": 5}

    例子形如 ``{case, unit, report: [开始, 结束], sim: [开始, 结束]}``，每个 category 最多
    ``EXAMPLE_LIMIT`` 个，按场次遍历顺序取先出现的。
    """
    by_status = {}
    by_duration_unit = {}
    total = 0
    for case, rows in (case_rows or {}).items():
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            total += 1
            name = row.get("name")
            if not isinstance(name, str) or not name:
                name = "（名称未知）"
            entry = by_status.get(name)
            if entry is None:
                entry = by_status[name] = {"count": 0, "categories": _empty_categories(),
                                           "durations": {}, "examples": {}}
            entry["count"] += 1
            category = row.get("category")
            if category in CATEGORIES:
                entry["categories"][category] += 1
                examples = entry["examples"].setdefault(category, [])
                if len(examples) < EXAMPLE_LIMIT:
                    examples.append(_example(case, row))
            key = _duration_key(row.get("sim_duration"))
            entry["durations"][key] = entry["durations"].get(key, 0) + 1
            unit = _duration_unit(row.get("sim_duration"))
            group = by_duration_unit.get(unit)
            if group is None:
                group = by_duration_unit[unit] = {"count": 0, "categories": _empty_categories()}
            group["count"] += 1
            if category in CATEGORIES:
                group["categories"][category] += 1
    return {"cases": len(case_rows or {}), "rows": total,
            "categories": list(CATEGORIES), "by_status": by_status,
            "by_duration_unit": by_duration_unit, "example_limit": EXAMPLE_LIMIT}
