# -*- coding: utf-8 -*-
"""状态时间线：把战报检查结果或引擎日志整理成「每个单位、每个状态的出现与消失」。

只放纯函数：不读写文件、不联网。命令行入口见 ``tools/state_timeline.py``。

两种来源
--------
- :func:`report_timeline`：战报检查结果里的一场战报（``battle-inspection.json`` 的
  ``battles[i]``）。状态用 buffId 作键：显示串 ``bd_bfs``/``ad_bfs`` 决定出现与清除，
  初始 ``bfs`` 是开战时就有的状态（第 0 条记录、第 0 大回合）。
- :func:`sim_timeline`：引擎日志事件列表（``replay.json`` 的 ``log``）。引擎没有 buffId，
  状态用名称作键；只有 ``outcome == "added"`` 算出现，其他 outcome 进区间的 ``refresh``。

:func:`compare` 把两边按状态名称对齐；默认把战报侧「同一条记录清除又重挂」的相邻区间
并成一段（``merge_reshow=False`` 关掉）：大回合类状态每个大回合开始时先清除再重挂，不并
起来会被当成多次提前清除。:func:`render_text` / :func:`render_compare` 只负责把人读的
文本拼出来，同样是纯函数。

区间
----
每个（主体, 状态）维护若干区间::

    {"start": 位置或 None, "end": 位置或 None,
     "refresh": [位置…], "effects": [数值效果…],
     "rounds_elapsed": int 或 None, "team_turns_elapsed": {"0": …, "1": …} 或 None,
     "records_elapsed": int 或 None,
     "duration": {"unit": …, "left": …} 或 None, "end_reason": str 或 None}

``duration`` 是出现那一刻引擎记录的持续时间（战报侧没有这个信息，恒为 None）；
``end_reason`` 是关闭区间的引擎事件给的移除原因（``"到期"`` 表示持续时间递减到期），
战报侧同样恒为 None。

位置记 ``record``（战报记录号）、``round``（大回合）、``team_turns``（双方已发生的完整
回合数）、``phase``（结算前/结算后）、``changeset``（批次号）；引擎侧再加 ``seq``。
区间关闭后算三个经过量；``end`` 为 None（或 ``start`` 为 None）时三个都是 None。

主体编号
--------
单位写 ``"<队>:<单位 id>"``，玩家层写 ``"<队>:玩家层"``，与查看器的诊断口径一致。
"""
import re

# 同一条记录内的处理顺序：「结算前」在「结算后」之前，其他或缺失排最后
_PHASE_RANK = {"结算前": 0, "结算后": 1}
_PHASE_UNKNOWN_RANK = len(_PHASE_RANK)

PLAYER_LAYER = "玩家层"

# compare 的四种结论（顺序固定，汇总里四个键都出现）
VERDICTS = ("一致", "不同", "只在战报", "只在模拟")


# ------------------------------------------------------------------ 小工具
def _as_int(value):
    """整数（或整数取值的浮点）→ int；bool、None、字符串等一律 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _to_int(value):
    """整数、整数取值浮点或十进制字符串 → int；其他（含空串）→ None。"""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return _as_int(value)


def _formatted(value):
    """文本里的缺失值写成「?」。"""
    return "?" if value is None else str(value)


def _number_text(value):
    """经过量里的数字：None 写「?」。"""
    return "?" if value is None else str(value)


def _note(warnings, message):
    """同一句结构性问题只记一次，避免刷屏；事件级警告不走这里。"""
    if message not in warnings:
        warnings.append(message)


def _subject(team_id, fighter_id):
    """主体编号：单位为 ``"<队>:<单位>"``，玩家层为 ``"<队>:玩家层"``。"""
    team = _formatted(team_id)
    if fighter_id is None:
        return "%s:%s" % (team, PLAYER_LAYER)
    return "%s:%s" % (team, fighter_id)


def _default_unit_name(key):
    """玩家层主体的默认名字；单位没有默认名（用记录里的 name）。"""
    team, _, fighter = key.partition(":")
    if fighter == PLAYER_LAYER:
        return "队伍%s玩家层" % team
    return None


def _team_side(key):
    """主体编号所属阵营：以「1:」开头的算敌方，其余按己方（队伍 0）处理。"""
    team, _, _rest = key.partition(":")
    return 1 if team == "1" else 0


def _phase_rank(phase):
    return _PHASE_RANK.get(phase, _PHASE_UNKNOWN_RANK)


def _changeset_rank(changeset):
    """批次号排序键：整数升序，None（含非整数）排最后。"""
    number = _to_int(changeset)
    if number is None:
        return (1, 0)
    return (0, number)


def _catalog_name(catalog, buff_id):
    """从官方状态表取名称：查不到（含名称不是非空字符串）写 None。"""
    if not isinstance(catalog, dict):
        return None
    entry = catalog.get(str(buff_id))
    if not isinstance(entry, dict):
        # 也接受整数键的状态表，免得调用方多转一次
        entry = catalog.get(buff_id)
    if not isinstance(entry, dict):
        return None
    name = entry.get("name")
    if isinstance(name, str) and name:
        return name
    return None


def _buff_id_list(value):
    """开战状态字段 → buffId 列表；支持逗号分隔字符串与整数列表，坏项跳过。"""
    if value is None:
        return []
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = [value]
    buff_ids = []
    for item in items:
        number = _to_int(item)
        if number is not None:
            buff_ids.append(number)
    return buff_ids


def _initial_buff_ids(fighter):
    """开战状态：优先 ``raw["bfs"]``，没有时退回已解析的 ``initial_buff_ids``。"""
    raw = fighter.get("raw")
    if isinstance(raw, dict) and "bfs" in raw:
        return _buff_id_list(raw.get("bfs"))
    return _buff_id_list(fighter.get("initial_buff_ids"))


# ------------------------------------------------------------------ 区间与位置
def _new_interval(start):
    """新建一个区间；三个经过量等关闭时再算。

    ``duration``（出现时的持续时间）与 ``end_reason``（关闭原因）两边都有这两个键，
    战报侧拿不到，恒为 None。
    """
    return {"start": start, "end": None, "refresh": [], "effects": [],
            "rounds_elapsed": None, "team_turns_elapsed": None, "records_elapsed": None,
            "duration": None, "end_reason": None}


def _last_open(status):
    """该状态最后一个还没关闭（``end`` 为 None）的区间；没有时返回 None。"""
    for interval in reversed(status["intervals"]):
        if interval["end"] is None:
            return interval
    return None


def _delta(end, start, key):
    """``end[key] − start[key]``；一端缺失或不是整数时 None。"""
    if not isinstance(end, dict) or not isinstance(start, dict):
        return None
    right = _to_int(end.get(key))
    left = _to_int(start.get(key))
    if right is None or left is None:
        return None
    return right - left


def _team_delta(end, start):
    """双方完整回合数的增量；一端缺失时 None。"""
    if not isinstance(end, dict) or not isinstance(start, dict):
        return None
    end_turns = end.get("team_turns") or {}
    start_turns = start.get("team_turns") or {}
    return {"0": _delta(end_turns, start_turns, "0"),
            "1": _delta(end_turns, start_turns, "1")}


def _close_interval(interval, end, end_reason=None):
    """关闭区间并算经过量；``start`` 为 None 时算不了，三个都留 None。"""
    interval["end"] = end
    interval["end_reason"] = end_reason
    start = interval["start"]
    interval["rounds_elapsed"] = _delta(end, start, "round")
    interval["team_turns_elapsed"] = _team_delta(end, start)
    interval["records_elapsed"] = _delta(end, start, "record")


def _duration_copy(value):
    """日志事件里的持续时间 → ``{"unit": …, "left": …}`` 副本；形状不对或没有时 None。"""
    if not isinstance(value, dict):
        return None
    unit = value.get("unit")
    left = _as_int(value.get("left"))
    if not isinstance(unit, str) or not unit or left is None:
        return None
    return {"unit": unit, "left": left}


def _initial_position():
    """开战状态的位置：第 0 条记录、第 0 大回合，双方完整回合数都是 0。"""
    return {"record": 0, "round": 0, "team_turns": {"0": 0, "1": 0},
            "phase": "开战", "changeset": None}


def _position(record, battle_round, team_turns, phase, changeset):
    return {"record": record, "round": battle_round,
            "team_turns": {"0": team_turns[0], "1": team_turns[1]},
            "phase": phase, "changeset": changeset}


def _sim_position(event, team_turns, current_round):
    """引擎日志事件的位置：record 可能为 None，另带 seq；phase/changeset 没有对应值。"""
    battle_round = _as_int(event.get("round"))
    return {"record": event.get("record"),
            "round": current_round if battle_round is None else battle_round,
            "team_turns": {"0": team_turns[0], "1": team_turns[1]},
            "phase": None, "changeset": None, "seq": event.get("seq")}


def _appear(status, position):
    """出现：没有打开的区间就新开；已有打开的只追加一次重复出现。"""
    interval = _last_open(status)
    if interval is None:
        status["intervals"].append(_new_interval(position))
    else:
        interval["refresh"].append(position)


def _clear(status, position, warnings, label, buff_id):
    """清除：关闭打开的区间；没有打开的区间时新开一个没有开始的区间并记警告。"""
    interval = _last_open(status)
    if interval is not None:
        _close_interval(interval, position)
        return
    interval = _new_interval(None)
    _close_interval(interval, position)
    status["intervals"].append(interval)
    warnings.append("「%s」的状态 %s 在第 %s 条清除，但之前没有出现记录"
                    % (label, buff_id, _formatted(position.get("record"))))


# ------------------------------------------------------------------ 主体与状态
def _unit_for(units, key, name=None, race_id=None):
    """取（必要时新建）主体；名称与种族只补空，不覆盖已有值。"""
    unit = units.get(key)
    if unit is None:
        unit = {"name": name if name is not None else _default_unit_name(key),
                "race_id": race_id, "statuses": [], "unattributed_effects": []}
        units[key] = unit
    else:
        if unit["name"] is None and name is not None:
            unit["name"] = name
        if unit["race_id"] is None and race_id is not None:
            unit["race_id"] = race_id
    return unit


def _status_of(unit, buff_id, catalog):
    """按 buffId 取（必要时新建）状态；名称从官方状态表来。"""
    for status in unit["statuses"]:
        if status["buff_id"] == buff_id:
            return status
    status = {"buff_id": buff_id, "name": _catalog_name(catalog, buff_id), "intervals": []}
    unit["statuses"].append(status)
    return status


def _status_by_name(unit, name):
    """按名称取（必要时新建）状态；引擎日志没有 buffId，buff_id 恒为 None。"""
    for status in unit["statuses"]:
        if status["name"] == name:
            return status
    status = {"buff_id": None, "name": name, "intervals": []}
    unit["statuses"].append(status)
    return status


def _first_start_record(status):
    """排序键：第一个区间的开始记录号，没有开始记录（None）当 −1。"""
    intervals = status.get("intervals") or []
    if not intervals:
        return -1
    start = intervals[0].get("start")
    if not isinstance(start, dict):
        return -1
    record = _to_int(start.get("record"))
    return -1 if record is None else record


def _sort_statuses(statuses):
    """状态按第一个区间的开始记录号排序；稳定排序保留先来后到。"""
    statuses.sort(key=_first_start_record)


# ------------------------------------------------------------------ 战报一侧
def _display_groups(action):
    """来源与各目标的显示串分组，按出现顺序拼起来。"""
    groups = []
    for group in action.get("display_buffs") or []:
        if isinstance(group, dict):
            groups.append(group)
    for target in action.get("targets") or []:
        if not isinstance(target, dict):
            continue
        for group in target.get("display_buffs") or []:
            if isinstance(group, dict):
                groups.append(group)
    return groups


def _all_effects(action):
    """来源与各目标的数值效果，按出现顺序拼起来。"""
    effects = []
    source = action.get("source")
    if isinstance(source, dict):
        effects.extend(item for item in source.get("buffer_effects") or []
                       if isinstance(item, dict))
    for target in action.get("targets") or []:
        if not isinstance(target, dict):
            continue
        effects.extend(item for item in target.get("buffer_effects") or []
                       if isinstance(item, dict))
    return effects


def _apply_display_item(units, item, phase, index, battle_round, team_turns, catalog, warnings):
    """处理一条显示串：出现开区间/重复出现，清除关区间。"""
    key = _subject(item.get("team_id"), item.get("fighter_id"))
    unit = _unit_for(units, key)
    label = unit.get("name") or key
    buff_id = _to_int(item.get("buff_id"))
    if buff_id is None:
        warnings.append("「%s」的第 %s 条状态显示串缺少 buffId，已跳过"
                        % (label, _formatted(index)))
        return
    status = _status_of(unit, buff_id, catalog)
    position = _position(index, battle_round, team_turns, phase, item.get("changeset"))
    display_type = _to_int(item.get("display_type"))
    if display_type == 1:
        _appear(status, position)
    elif display_type == 0:
        _clear(status, position, warnings, label, buff_id)
    else:
        warnings.append("「%s」的状态 %d 在第 %s 条的显示类型 %r 无法识别，已跳过"
                        % (label, buff_id, _formatted(index), item.get("display_type")))


def _apply_effect(units, effect, index, catalog):
    """处理一条数值效果：挂到当时打开的区间；没有来源（-1/None）记进无来源效果。"""
    key = _subject(effect.get("team_id"), effect.get("fighter_id"))
    unit = _unit_for(units, key)
    buff_id = _to_int(effect.get("buff_id"))
    entry = {"record": index, "kind": effect.get("kind"), "value": effect.get("value"),
             "phase": effect.get("phase"), "changeset": effect.get("changeset")}
    if buff_id is None or buff_id == -1:
        unit["unattributed_effects"].append(entry)
        return
    status = _status_of(unit, buff_id, catalog)
    interval = _last_open(status)
    if interval is None and status["intervals"]:
        interval = status["intervals"][-1]
    if interval is None:
        interval = _new_interval(None)
        status["intervals"].append(interval)
    interval["effects"].append(entry)


def _dead_units(action):
    """一条行动记录里生命变成 0 的目标（``reported_hp`` 为空时退回 ``raw.tn.ahp``）。

    只看 ``kind == "fighter"`` 且有 ``fighter_id`` 的目标：玩家层（``representer``）的
    ``ahp`` 恒为 0，不是阵亡。
    """
    keys = []
    for target in action.get("targets") or []:
        if not isinstance(target, dict):
            continue
        if target.get("kind") not in (None, "fighter"):
            continue
        if target.get("fighter_id") is None:
            continue
        hp = _to_int(target.get("reported_hp"))
        if hp is None:
            raw = target.get("raw")
            if isinstance(raw, dict) and isinstance(raw.get("tn"), dict):
                hp = _to_int(raw["tn"].get("ahp"))
        if hp != 0:
            continue
        key = _subject(target.get("team_id"), target.get("fighter_id"))
        if key not in keys:
            keys.append(key)
    return keys


def report_timeline(battle, catalog=None):
    """一场战报的检查结果 → 状态时间线。

    ``battle`` 是 ``battle-inspection.json`` 的 ``battles[i]``；``catalog`` 是
    ``{buffId: {"name": …}}``（``_data/buffer_catalog.json`` 的格式），不给时名称写 None。

    返回值另有 ``deaths``：``{主体编号: [记录号…]}``，是该单位生命变成 0 的记录
    （``L3-1`` 起用来区分「只在战报」里同一记录阵亡的那一类；拿不到生命字段时不记）。
    """
    if not isinstance(battle, dict):
        raise ValueError("战报应为对象（battles[i]）")

    units = {}
    deaths = {}
    warnings = []
    turn_marks = []

    fighters = [item for item in battle.get("fighters") or [] if isinstance(item, dict)]
    for fighter in fighters:
        key = _subject(fighter.get("team_id"), fighter.get("fighter_id"))
        unit = _unit_for(units, key, name=fighter.get("name"), race_id=fighter.get("race_id"))
        for buff_id in _initial_buff_ids(fighter):
            _appear(_status_of(unit, buff_id, catalog), _initial_position())

    team_turns = {0: 0, 1: 0}
    for order, action in enumerate(battle.get("actions") or [], 1):
        if not isinstance(action, dict):
            continue
        index = _to_int(action.get("index"))
        if index is None:
            index = order
            warnings.append("第 %d 条行动记录缺少 index，按位置记为 %d" % (order, order))
        battle_round = _as_int(action.get("reported_round_number"))
        for key in _dead_units(action):
            records = deaths.setdefault(key, [])
            if not records or records[-1] != index:
                records.append(index)
        # 先更新完整回合计数，再处理这条记录里的显示串
        if action.get("kind") == "skill":
            source = action.get("source")
            if isinstance(source, dict):
                team = _as_int(source.get("team_id"))
                player_round = _to_int(action.get("reported_player_round_number"))
                if team in team_turns and player_round is not None:
                    team_turns[team] = max(team_turns[team], player_round)

        items = []
        for group in _display_groups(action):
            phase = group.get("phase")
            for item in group.get("items") or []:
                if isinstance(item, dict):
                    items.append((phase, item))
        # 同一记录内：先 phase（结算前 → 结算后），同一阶段按批次号升序，None 排最后
        items.sort(key=lambda pair: (_phase_rank(pair[0]),
                                     _changeset_rank(pair[1].get("changeset"))))
        for phase, item in items:
            _apply_display_item(units, item, phase, index, battle_round, team_turns,
                                catalog, warnings)
        for effect in _all_effects(action):
            _apply_effect(units, effect, index, catalog)
        turn_marks.append({"record": index, "round": battle_round,
                           "team_turns": {"0": team_turns[0], "1": team_turns[1]}})

    for unit in units.values():
        _sort_statuses(unit["statuses"])
    return {"source": "report", "units": units, "deaths": deaths, "turn_marks": turn_marks,
            "warnings": warnings}


# ------------------------------------------------------------------ 引擎一侧
def _sim_appear(status, position, entry, duration=None):
    """引擎侧出现：没有打开的区间就新开（记下持续时间）；重复出现只追加到 refresh（带 outcome）。"""
    interval = _last_open(status)
    if interval is None:
        interval = _new_interval(position)
        interval["duration"] = duration
        status["intervals"].append(interval)
    else:
        interval["refresh"].append(entry)


def _sim_refresh(status, entry):
    """合并/被免疫等 outcome：有打开区间就并进去；没有就单开一个没有开始的容器。"""
    interval = _last_open(status)
    if interval is None:
        interval = _new_interval(None)
        status["intervals"].append(interval)
    interval["refresh"].append(entry)


def _sim_clear(status, position, warnings, unit_key, name, end_reason=None):
    """引擎侧状态结束：关闭打开的区间（记下结束原因）；没有打开的记警告并留一个只有结束的区间。"""
    interval = _last_open(status)
    if interval is not None:
        _close_interval(interval, position, end_reason)
        return
    interval = _new_interval(None)
    _close_interval(interval, position, end_reason)
    status["intervals"].append(interval)
    warnings.append("「%s」的状态「%s」在第 %s 条结束，但之前没有出现记录"
                    % (unit_key, name, _formatted(position.get("record"))))


def sim_timeline(log):
    """引擎日志事件列表 → 状态时间线（状态用名称作键，buff_id 为 None）。"""
    if not isinstance(log, list):
        raise ValueError("引擎日志应为事件列表")

    units = {}
    warnings = []
    turn_marks = []
    team_turns = {0: 0, 1: 0}
    current_round = 0
    for event in log:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "大回合开始":
            battle_round = _as_int(event.get("round"))
            if battle_round is not None:
                current_round = battle_round
            continue
        if kind == "完整回合开始":
            team = _as_int(event.get("team"))
            count = _as_int(event.get("team_turn"))
            if team in team_turns and count is not None:
                team_turns[team] = count
            battle_round = _as_int(event.get("round"))
            turn_marks.append({"record": event.get("record"),
                               "round": current_round if battle_round is None else battle_round,
                               "team_turns": {"0": team_turns[0], "1": team_turns[1]}})
            continue
        if kind not in ("状态", "状态结束"):
            continue
        unit_key = event.get("unit")
        name = event.get("name")
        if not isinstance(unit_key, str) or not unit_key or not isinstance(name, str) or not name:
            _note(warnings, "日志里有一条状态事件缺少 unit 或 name，已跳过")
            continue
        unit = _unit_for(units, unit_key)
        status = _status_by_name(unit, name)
        position = _sim_position(event, team_turns, current_round)
        if kind == "状态":
            outcome = event.get("outcome")
            entry = dict(position, outcome=outcome)
            if outcome == "added":
                _sim_appear(status, position, entry,
                            duration=_duration_copy(event.get("duration")))
            else:
                _sim_refresh(status, entry)
        else:
            reason = event.get("reason")
            _sim_clear(status, position, warnings, unit_key, name,
                       end_reason=reason if isinstance(reason, str) and reason else None)

    for unit in units.values():
        _sort_statuses(unit["statuses"])
    return {"source": "sim", "units": units, "turn_marks": turn_marks,
            "warnings": warnings}


# ------------------------------------------------------------------ 对照
def _record_of(position):
    """位置里的记录号；位置缺失时为 None。"""
    if not isinstance(position, dict):
        return None
    return position.get("record")


# 开战位置在对照里的统一记号：战报 record 0 + phase「开战」，引擎 record None + 第 0 大回合
BATTLE_START = "开战"


def _start_mark(position):
    """区间开始的对照记号：开战时就有的状态两边都记成「开战」，其余取记录号。"""
    if not isinstance(position, dict):
        return None
    if position.get("phase") == BATTLE_START:
        return BATTLE_START
    if position.get("record") is None and _as_int(position.get("round")) == 0:
        return BATTLE_START
    return position.get("record")


def _span_records(interval):
    """区间的 (开始记号, end.record)；开战时就有记「开战」，没有出现记录/还开着的一端为 None。"""
    return (_start_mark(interval.get("start")), _record_of(interval.get("end")))


def _verdict(report_interval, sim_interval):
    if sim_interval is None:
        return "只在战报"
    if report_interval is None:
        return "只在模拟"
    if _span_records(report_interval) == _span_records(sim_interval):
        return "一致"
    return "不同"


# 官方状态名的通用前缀：去掉后再按第一个「-」截断（后面是「计数」「可叠加」等实现说明）
_OFFICIAL_PREFIXES = ("灵初通用-", "通用-", "神运用-")
_TRAILING_NOTE = re.compile(r"[（(][^（()）]*[)）]$")
# 官方名省略了间隔号的状态
_DOT_NAMES = {"集中横向": "集中·横向", "集中纵向": "集中·纵向", "集中全体": "集中·全体"}


def _reverse_report_ids():
    from .status import REPORT_BUFF_IDS
    return {buff_id: name for name, buff_id in REPORT_BUFF_IDS.items()}


def normalize_status_name(name, buff_id=None, aliases=None):
    """战报侧状态名 → 引擎侧名称，供 :func:`compare` 对齐。

    优先级：``aliases``（buffId → 名称）> ``report_buff_names.BUFF_ENGINE_NAMES`` >
    ``status.REPORT_BUFF_IDS`` 的反查 > 按官方名去前缀。
    去前缀：有「通用-」「灵初通用-」「神运用-」前缀时去掉，再取第一个「-」之前的部分；
    末尾的括号说明一律去掉；「集中横向/纵向/全体」补间隔号。名称为空且没有别名时返回 None。
    """
    buff = _as_int(buff_id) if not isinstance(buff_id, str) else _to_int(buff_id)
    if buff is not None:
        if aliases and buff in aliases:
            return aliases[buff]
        from .report_buff_names import BUFF_ENGINE_NAMES
        if buff in BUFF_ENGINE_NAMES:
            return BUFF_ENGINE_NAMES[buff]
        reverse = _reverse_report_ids()
        if buff in reverse:
            return reverse[buff]
    if not isinstance(name, str) or not name:
        return None
    text = name.strip()
    for prefix in _OFFICIAL_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].split("-", 1)[0]
            break
    text = _TRAILING_NOTE.sub("", text).strip()
    text = _DOT_NAMES.get(text, text)
    return text or None


def _start_order(interval):
    mark = _start_mark(interval.get("start"))
    if mark == BATTLE_START:
        return -1
    return mark if isinstance(mark, int) else float("inf")


def _intervals_by_name(unit, skip_unnamed=False, key=None):
    """主体 → ({对齐名: [区间…]}, 跳过数, {对齐名: [原始 (buffId, 名称)…]})。

    ``key(status)`` 给出对齐名（默认取 ``name``）；同一对齐名下的区间按开始位置排序合并。
    """
    grouped = {}
    origins = {}
    skipped = 0
    for status in unit.get("statuses") or []:
        name = key(status) if key else status.get("name")
        if not isinstance(name, str) or not name:
            if skip_unnamed:
                skipped += 1
            continue
        grouped.setdefault(name, []).extend(status.get("intervals") or [])
        origin = (status.get("buff_id"), status.get("name"))
        if origin not in origins.setdefault(name, []):
            origins[name].append(origin)
    for name in grouped:
        grouped[name].sort(key=_start_order)
    return grouped, skipped, origins


def _reshown_record(previous, following):
    """前一段的结束与后一段的开始是同一条记录（都是整数）时返回该记录号，否则 None。"""
    if not isinstance(previous, dict) or not isinstance(following, dict):
        return None
    end_record = _as_int(_record_of(previous.get("end")))
    start_record = _as_int(_record_of(following.get("start")))
    if end_record is None or start_record is None or end_record != start_record:
        return None
    return end_record


def _merge_group(group):
    """把首尾相接的一组区间合成一个新字典；只有一段时原样返回。"""
    if len(group) == 1:
        return group[0]
    first = group[0]
    last = group[-1]
    refresh = []
    effects = []
    reshown = []
    for index, interval in enumerate(group):
        refresh.extend(interval.get("refresh") or [])
        effects.extend(interval.get("effects") or [])
        if index:
            position = interval.get("start")
            reshown.append(position)
            refresh.append(position)
    merged = _new_interval(first.get("start"))
    merged["refresh"] = refresh
    merged["effects"] = effects
    merged["reshown"] = reshown
    merged["duration"] = last.get("duration")
    _close_interval(merged, last.get("end"), last.get("end_reason"))
    return merged


def merge_reshown(intervals):
    """把「前一段结束、后一段在同一条记录又开始」的相邻区间并成一段。

    战报里「大回合移除」类状态在每个大回合开始时先清除、又在同一条记录里重新挂上，一场
    持续会被拆成多段（例如 ``#2→#11``、``#11→#20``、``#20→#29``）。这里按「前一段的
    ``end["record"]`` == 后一段的 ``start["record"]``，两者都是整数」合并，可以连续合并
    多段。输入是已经按开始位置排好序的区间列表（:func:`_intervals_by_name` 的结果）。

    不修改输入：要合并的生成新字典（键与 :func:`_new_interval` 相同，另加 ``reshown``），
    不合并的原样放回去。「重挂位置」（后一段的 ``start``）按顺序记进 ``reshown``，同时插进
    ``refresh`` 的对应位置；三个经过量按新的开始/结束重新算（与 :func:`_close_interval` 同法）。
    """
    merged = []
    group = []
    for interval in intervals or []:
        if group and _reshown_record(group[-1], interval) is not None:
            group.append(interval)
            continue
        if group:
            merged.append(_merge_group(group))
        group = [interval]
    if group:
        merged.append(_merge_group(group))
    return merged


def compare(report_tl, sim_tl, aliases=None, normalize=True, merge_reshow=True):
    """战报时间线与引擎时间线按状态名称对齐，逐个区间比较开始/结束记录号。

    ``normalize`` 为真时战报侧名称先经 :func:`normalize_status_name`（``aliases`` 是
    buffId → 引擎名称的显式对照）；为假时按原名对齐。开战时就有的状态两边都记作「开战」。
    ``merge_reshow`` 为真时（默认），战报侧每个对齐名下的区间先经 :func:`merge_reshown`
    合并「同一条记录清除又重挂」的相邻段（引擎侧不合并），合并掉的段数记进
    ``summary["merged_reshown"]``；为假时不合并，该值是 0。
    对齐名为 None 的战报状态跳过并计入 ``skipped_unnamed``。区间序号 ``index`` 从 0 数起；
    每行另带 ``report_origins``（战报侧原始 [buffId, 名称] 列表）。
    """
    report_units = (report_tl or {}).get("units") or {}
    sim_units = (sim_tl or {}).get("units") or {}
    aliases = {_to_int(k) if isinstance(k, str) else k: v
               for k, v in (aliases or {}).items()}
    report_key = None
    if normalize:
        def report_key(status):
            return normalize_status_name(status.get("name"), status.get("buff_id"), aliases)
    rows = []
    counts = {verdict: 0 for verdict in VERDICTS}
    skipped_unnamed = 0

    order = list(report_units.keys())
    order.extend(key for key in sim_units if key not in report_units)
    merged_reshown = 0
    for key in order:
        report_by_name, skipped, origins = _intervals_by_name(
            report_units.get(key) or {}, skip_unnamed=True, key=report_key)
        skipped_unnamed += skipped
        if merge_reshow:
            for name in report_by_name:
                before = len(report_by_name[name])
                report_by_name[name] = merge_reshown(report_by_name[name])
                merged_reshown += before - len(report_by_name[name])
        sim_by_name, _, _ = _intervals_by_name(sim_units.get(key) or {})
        names = list(report_by_name.keys())
        names.extend(name for name in sim_by_name if name not in report_by_name)
        for name in names:
            report_intervals = report_by_name.get(name) or []
            sim_intervals = sim_by_name.get(name) or []
            total = max(len(report_intervals), len(sim_intervals))
            for index in range(total):
                report_interval = report_intervals[index] if index < len(report_intervals) else None
                sim_interval = sim_intervals[index] if index < len(sim_intervals) else None
                verdict = _verdict(report_interval, sim_interval)
                counts[verdict] += 1
                rows.append({"unit": key, "name": name, "index": index,
                             "report": report_interval, "sim": sim_interval,
                             "verdict": verdict,
                             "report_origins": [list(item) for item in origins.get(name, [])]})
    return {"rows": rows, "summary": {"counts": counts, "skipped_unnamed": skipped_unnamed,
                                      "merged_reshown": merged_reshown}}


# ------------------------------------------------------------------ 文本
def _pos_text(position):
    if not isinstance(position, dict):
        return "#?(R?)"
    return "#%s(R%s)" % (_formatted(position.get("record")),
                         _formatted(position.get("round")))


def _interval_span(interval):
    """对照文本里的「#开始 → #结束」；没有开始/结束的一端写文字。"""
    if not isinstance(interval, dict):
        return "无"
    mark = _start_mark(interval.get("start"))
    left = BATTLE_START if mark == BATTLE_START else "#%s" % _formatted(mark)
    if interval.get("start") is None:
        left = "无出现"
    if interval.get("end") is None:
        right = "战斗结束"
    else:
        right = "#%s" % _formatted(_record_of(interval.get("end")))
    return "%s → %s" % (left, right)


def _status_label(buff_id, name):
    """状态行的前缀：有编号有名称写「编号 名称」，缺谁写谁。"""
    if isinstance(name, str) and name and buff_id is not None:
        return "%s %s" % (buff_id, name)
    if isinstance(name, str) and name:
        return name
    if buff_id is not None:
        return "%s（名称未知）" % buff_id
    return "（未知状态）"


def _interval_text(interval, side):
    """一个区间的描述：出现 → 清除（或战斗结束仍在）、重复次数、经过量、数值次数。"""
    start = interval.get("start")
    end = interval.get("end")
    if start is None and end is None:
        text = "没有出现/清除记录"
    elif start is None:
        text = "%s 清除（之前没有出现记录）" % _pos_text(end)
    elif end is None:
        text = "%s 出现 → 战斗结束仍在" % _pos_text(start)
    else:
        text = "%s 出现 → %s 清除" % (_pos_text(start), _pos_text(end))
    refresh = interval.get("refresh") or []
    if refresh:
        text += "（期间重复出现 %d 次）" % len(refresh)
    rounds = interval.get("rounds_elapsed")
    turns = interval.get("team_turns_elapsed")
    if rounds is not None and isinstance(turns, dict):
        own, other = ("0", "1") if side == 0 else ("1", "0")
        text += "，经过 %s 大回合，己方 %s/敌方 %s 完整回合" % (
            _number_text(rounds), _number_text(turns.get(own)),
            _number_text(turns.get(other)))
    effects = interval.get("effects") or []
    if effects:
        text += "；数值 %d 次" % len(effects)
    return text


def _unit_header(key, unit):
    """主体段标题：玩家层的默认名不重复写，单位写「编号 名称」。"""
    name = unit.get("name")
    if not name or name == _default_unit_name(key):
        return key
    return "%s %s" % (key, name)


def _matches(status, only):
    """``only`` 给出时，名称或 buffId 包含它才输出。"""
    if not only:
        return True
    name = status.get("name")
    if isinstance(name, str) and only in name:
        return True
    buff_id = status.get("buff_id")
    return buff_id is not None and only in str(buff_id)


def render_text(timeline, only=None):
    """时间线 → 人读的文本：每个主体一段，每个状态一行（多个区间用「；」连起来）。"""
    lines = []
    for key, unit in ((timeline or {}).get("units") or {}).items():
        side = _team_side(key)
        status_lines = []
        for status in unit.get("statuses") or []:
            if not _matches(status, only):
                continue
            intervals = status.get("intervals") or []
            if not intervals:
                continue
            texts = [_interval_text(interval, side) for interval in intervals]
            status_lines.append("%s：%s" % (
                _status_label(status.get("buff_id"), status.get("name")), "；".join(texts)))
        if not status_lines:
            continue
        lines.append(_unit_header(key, unit))
        lines.extend("  " + text for text in status_lines)
    return "\n".join(lines)


def _reshown_text(interval):
    """合并过的战报区间后面加「（重挂 2 次：#11、#20）」；没合并过时空串。"""
    if not isinstance(interval, dict):
        return ""
    reshown = interval.get("reshown") or []
    if not reshown:
        return ""
    marks = "、".join("#%s" % _formatted(_record_of(position)) for position in reshown)
    return "（重挂 %d 次：%s）" % (len(reshown), marks)


def render_compare(result):
    """对照结果 → 每行一个对齐结果（compare.txt）。"""
    lines = []
    for row in (result or {}).get("rows") or []:
        lines.append("%s %s 第 %d 个区间：%s ｜ 战报 %s%s ｜ 模拟 %s" % (
            row.get("unit"), row.get("name"), row.get("index", 0) + 1, row.get("verdict"),
            _interval_span(row.get("report")), _reshown_text(row.get("report")),
            _interval_span(row.get("sim"))))
    return "\n".join(lines)
