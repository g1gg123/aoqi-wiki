# -*- coding: utf-8 -*-
"""模拟战斗逐步记录整理模块（纯函数）。

把引擎事件日志整理成「一方一个完整回合」的战斗记录。
只读 inp 与 result['log']/result['final']，不读取、不导入引擎内部对象，不修改入参。
"""
from collections import defaultdict
import copy
import re


GIVER_EVENT_TYPES = frozenset((
    "状态", "状态结束", "灵盾", "灵盾减少", "回血", "气势", "伤害", "变身", "伴生",
))


def build_records(inp, result):
    """把引擎事件日志整理成「一方一个完整回合」的战斗记录。

    inp：引擎输入（只读 units 的名称、格子与 initial 开战值；缺字段时记 note 不报错）。
    result：Engine.run() 的结果（只读 log，可选 final 用于对账）。
    返回 {"records": [...], "units": {...}, "notes": [...]}；字段名与 protocol_diagnostics.records 对齐，
    前端可复用同一套渲染。
    """
    notes = []
    log = list(result.get("log") or [])
    units_list = inp.get("units") or []
    units_map = {u["uid"]: dict(u) for u in units_list if isinstance(u, dict) and "uid" in u}
    unit_team_map = {u["uid"]: u.get("team") for u in units_list if isinstance(u, dict) and "uid" in u}

    # 1. 检查 initial 与建账
    has_initial = bool(units_list and all(isinstance(u, dict) and u.get("initial") is not None for u in units_list))
    if not has_initial:
        notes.append("缺少开战值，快照为空")
        ledger = None
    else:
        ledger = {}
        for u in units_list:
            uid = u["uid"]
            init = u.get("initial") or {}
            ledger[uid] = {
                "hp": init.get("hp", 0),
                "max_hp": init.get("max_hp", init.get("hp", 0)),
                "shield": init.get("shield", 0),
                "vigour": init.get("vigour", 0),
            }

    # 2. 检查标记与给予者
    has_markers = any(e.get("type") == "完整回合开始" for e in log)
    has_giver = any("giver" in e for e in log if e.get("type") in GIVER_EVENT_TYPES)
    if not has_markers:
        notes.append("旧日志：完整回合边界近似")
    if not has_giver:
        notes.append("旧日志：没有给予者记录")

    segment_missing_flag = [False]

    if has_markers:
        raw_records = _split_with_markers(log, unit_team_map, notes)
    else:
        raw_records = _split_legacy(log, unit_team_map, notes)

    # 3. 整理每条记录的步骤、效果项、账本更新与快照
    processed_records = []
    current_ledger = copy.deepcopy(ledger) if ledger is not None else None

    for idx, raw_rec in enumerate(raw_records):
        proc_rec = _process_record(
            raw_rec, idx, current_ledger, unit_team_map, segment_missing_flag
        )
        processed_records.append(proc_rec)

    # 最后一条记录（end，没有则最后一条）的 snapshot 写全部单位
    if processed_records and current_ledger is not None:
        last_rec = None
        for r in reversed(processed_records):
            if r["kind"] == "end":
                last_rec = r
                break
        if last_rec is None:
            last_rec = processed_records[-1]
        last_rec["snapshot"] = {u: dict(current_ledger[u]) for u in sorted(current_ledger.keys())}

    if segment_missing_flag[0]:
        notes.append("段号缺失，按事件顺序编号")

    return {
        "records": _clean_ints(processed_records),
        "units": _clean_ints(units_map),
        "notes": notes,
    }


def _int_if_whole(val):
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return val


def _clean_ints(obj):
    """递归将 dict/list 中值为整数的浮点数转为 int。"""
    if isinstance(obj, dict):
        return {k: _clean_ints(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_ints(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_clean_ints(v) for v in obj)
    return _int_if_whole(obj)


def _fmt_val(val):
    v = _int_if_whole(val)
    return "" if v is None else str(v)


def _format_skill(skill_kind, skill_id, skill_names=None):
    """格式化技能串：普攻「技能名」(技能号) 或 普攻 技能号。"""
    kind_text = "普攻" if skill_kind == "normal" else ("超杀" if skill_kind == "ultimate" else (skill_kind or ""))
    if not skill_id:
        return kind_text or ""
    name = (skill_names or {}).get(skill_id) or (skill_names or {}).get(str(skill_id))
    if name:
        if kind_text:
            return "%s「%s」(%s)" % (kind_text, name, skill_id)
        return "「%s」(%s)" % (name, skill_id)
    if kind_text:
        return "%s %s" % (kind_text, skill_id)
    return str(skill_id)


def _source_label(source, skill_names=None):
    """统一来源显示转换，清理内部标识与英文。"""
    if source is None:
        return ""
    s = str(source).strip()
    if not s or s == "None":
        return ""

    # 前缀处理：去掉「插件 」前缀
    if s.startswith("插件 "):
        s = s[3:].strip()
    elif s.startswith("插件:"):
        s = s[3:].strip()

    # 1. 词条:X -> [X]
    if s.startswith("词条:"):
        name = s[3:].strip()
        return "[%s]" % name

    # 元素技:N -> 元素技 N
    if s.startswith("元素技:"):
        return "元素技 %s" % s[4:].strip()

    # 2. 奇迹:X -> 奇迹「X」
    if s.startswith("奇迹:"):
        name = s[3:].strip()
        return "奇迹「%s」" % name

    # 3. 子句:raceId:kind:index -> 超杀子句 / 普攻子句 / 天命子句 等
    if s.startswith("子句:") or "子句:" in s:
        parts = s.split(":")
        if len(parts) >= 3:
            kind = parts[2].lower()
            if "ultimate" in kind:
                return "超杀子句"
            elif "normal" in kind:
                return "普攻子句"
            elif "legend" in kind or "destiny" in kind or "天命" in kind:
                return "天命子句"
            elif kind.isdigit():
                if kind.startswith("2"):
                    return "超杀子句"
                elif kind.startswith("1"):
                    return "普攻子句"
                else:
                    return "技能子句"
            else:
                zh_only = re.sub(r"[a-zA-Z0-9_-]+", "", kind)
                return (zh_only + "子句") if zh_only else "技能子句"
        else:
            if "ultimate" in s:
                return "超杀子句"
            elif "normal" in s:
                return "普攻子句"
            elif "legend" in s or "destiny" in s or "天命" in s:
                return "天命子句"
            else:
                zh_only = re.sub(r"[a-zA-Z0-9_:\-]+", "", s)
                return (zh_only + "子句") if zh_only else "技能子句"

    # 4. 技能 207272 / 普攻 107042
    m_skill = re.match(r"^技能\s*(\d+)$", s)
    if m_skill:
        sk_id_str = m_skill.group(1)
        prefix = "超杀" if sk_id_str.startswith("2") else ("普攻" if sk_id_str.startswith("1") else "技能")
        name = None
        if skill_names:
            name = skill_names.get(int(sk_id_str)) or skill_names.get(sk_id_str)
        if name:
            return "%s「%s」" % (prefix, name)
        return "%s %s" % (prefix, sk_id_str)

    # 纯技能号（6位及以上以1或2开头）
    if re.match(r"^[12]\d{5,}$", s):
        prefix = "超杀" if s.startswith("2") else "普攻"
        name = None
        if skill_names:
            name = skill_names.get(int(s)) or skill_names.get(s)
        if name:
            return "%s「%s」" % (prefix, name)
        return "%s %s" % (prefix, s)

    # 5. 其它去掉「插件 」前缀后原样显示（替换可能残留的英文）
    s = s.replace("ultimate", "超杀").replace("normal", "普攻")
    if s == "None":
        return ""
    return s


def _format_segment(seg, is_single=False, skill_names=None, name_of=None):
    """格式化单段受击结算内容。"""
    parts = []
    if seg.get("power_ignored"):
        parts.append("[终湮灵力]无视免疫")

    if seg.get("immune"):
        if seg.get("immune_via") == "免疫之力兑换":
            cost = seg.get("immune_cost")
            if cost is not None:
                parts.append("免疫（免疫之力兑换，格挡之力 −%d）" % abs(_int_if_whole(cost)))
            else:
                parts.append("免疫（免疫之力兑换）")
        else:
            src_info = seg.get("immune_status_source")
            giver = None
            source = None
            if isinstance(src_info, dict):
                giver = src_info.get("giver")
                source = src_info.get("source")
            elif isinstance(src_info, str):
                source = src_info

            src_lbl = _source_label(source, skill_names) if source else ""
            if giver and giver != "None":
                giver_name = name_of(giver) if name_of else str(giver)
                if src_lbl:
                    from_clause = "，来自 %s〔%s〕" % (giver_name, src_lbl)
                else:
                    from_clause = "，来自 %s" % giver_name
            elif src_lbl:
                from_clause = "，来自〔%s〕" % src_lbl
            else:
                from_clause = ""
            parts.append("免疫（已有[免疫]%s）" % from_clause)
    elif seg.get("nullified"):
        parts.append("免伤")

    if seg.get("immune_exhausted"):
        parts.append("[免疫]用完")

    for pool in seg.get("shared_pool") or []:
        rem = pool.get("remaining")
        if rem is not None:
            parts.append("共享次数剩余 %d" % _int_if_whole(rem))

    if seg.get("dodge"):
        parts.append("闪避")
    else:
        dmg_str = _fmt_dmg(seg, is_single)
        parts.append(dmg_str)

    return "　".join(parts) if parts else "生命不变"


def _update_ledger_event(ledger, e):
    """根据单个引擎事件就地更新账本。"""
    if ledger is None:
        return
    etype = e.get("type")
    if etype == "伤害":
        target = e.get("target")
        if target in ledger:
            if e.get("hp_after") is not None:
                ledger[target]["hp"] = _int_if_whole(e["hp_after"])
    elif etype in ("灵盾", "灵盾减少"):
        u = e.get("unit")
        if u in ledger and e.get("after") is not None:
            ledger[u]["shield"] = _int_if_whole(e["after"])
    elif etype == "回血":
        u = e.get("unit")
        if u in ledger and e.get("after") is not None:
            ledger[u]["hp"] = _int_if_whole(e["after"])
    elif etype == "气势":
        u = e.get("unit")
        if u in ledger and e.get("after") is not None:
            ledger[u]["vigour"] = _int_if_whole(e["after"])
    elif etype == "伴生":
        u = e.get("unit")
        if u and u not in ledger:
            ledger[u] = {"hp": 0, "max_hp": None, "shield": 0, "vigour": 0}
    elif etype == "死亡":
        u = e.get("unit")
        if u in ledger:
            ledger[u]["hp"] = 0
            ledger[u]["shield"] = 0


def _split_with_markers(log, unit_team_map, notes):
    """带边界标记的日志切分。"""
    has_battle_end = any(e.get("type") in ("战斗结束", "结束", "战斗应结束") for e in log)
    records = []
    i = 0
    n = len(log)

    # 1. 开战前结算（start）：第一个大回合开始之前的事件
    start_events = []
    while i < n and log[i].get("type") != "大回合开始":
        start_events.append(log[i])
        i += 1
    if start_events:
        records.append({
            "kind": "start",
            "round": None,
            "team": None,
            "team_turn": None,
            "opener": None,
            "opener_source": None,
            "events": start_events,
        })

    # 主循环扫描大回合与完整回合
    while i < n:
        e = log[i]
        etype = e.get("type")

        if etype == "大回合开始":
            round_num = e.get("round")
            round_begin_events = [e]
            i += 1
            while i < n and log[i].get("type") not in ("完整回合开始", "大回合结束", "战斗结束", "结束", "战斗应结束"):
                round_begin_events.append(log[i])
                i += 1
            records.append({
                "kind": "round_begin",
                "round": round_num,
                "team": None,
                "team_turn": None,
                "opener": None,
                "opener_source": None,
                "events": round_begin_events,
            })
            continue

        if etype == "完整回合开始":
            turn_start_ev = e
            round_num = e.get("round")
            team = e.get("team")
            team_turn = e.get("team_turn")
            opener = e.get("opener")
            opener_source = e.get("opener_source")
            turn_events = [e]
            i += 1

            turn_ended = False
            while i < n:
                cur = log[i]
                cur_type = cur.get("type")
                if cur_type == "完整回合结束" and cur.get("team") == team:
                    turn_events.append(cur)
                    i += 1
                    turn_ended = True
                    break
                if cur_type in ("战斗结束", "结束", "战斗应结束", "大回合结束", "大回合开始", "完整回合开始"):
                    break
                turn_events.append(cur)
                i += 1

            if not turn_ended and not has_battle_end:
                notes.append("最后一条记录没有完整回合结束标记，按已收集内容封口")

            records.append({
                "kind": "turn",
                "round": round_num,
                "team": team,
                "team_turn": team_turn,
                "opener": opener,
                "opener_source": opener_source,
                "events": turn_events,
            })

            # 回合结束后的悬空事件：在下一个 turn、round_end、round_begin、end 之间
            pending_events = []
            while i < n and log[i].get("type") not in ("完整回合开始", "大回合开始", "大回合结束", "战斗结束", "结束", "战斗应结束"):
                pending_events.append(log[i])
                i += 1

            if pending_events:
                # 判断悬空事件是否并入下一个完整回合（同方结算，如通灵后立即出手）
                if i < n and log[i].get("type") == "完整回合开始":
                    next_team = log[i].get("team")
                    if next_team == team or any(ev.get("type") == "通灵" and ev.get("team") == next_team for ev in pending_events):
                        # 并入下一个 turn 的头部
                        records.append({
                            "kind": "_merge_into_next_turn",
                            "events": pending_events,
                        })
                        continue
                records.append({
                    "kind": "between",
                    "round": round_num,
                    "team": None,
                    "team_turn": None,
                    "opener": None,
                    "opener_source": None,
                    "events": pending_events,
                })
            continue

        if etype == "大回合结束":
            round_num = e.get("round")
            round_end_events = [e]
            i += 1
            while i < n and log[i].get("type") not in ("大回合开始", "完整回合开始", "战斗结束", "结束", "战斗应结束"):
                round_end_events.append(log[i])
                i += 1
            records.append({
                "kind": "round_end",
                "round": round_num,
                "team": None,
                "team_turn": None,
                "opener": None,
                "opener_source": None,
                "events": round_end_events,
            })
            continue

        if etype in ("战斗结束", "结束", "战斗应结束"):
            end_events = [e]
            round_num = e.get("round")
            i += 1
            while i < n:
                end_events.append(log[i])
                i += 1
            records.append({
                "kind": "end",
                "round": round_num,
                "team": None,
                "team_turn": None,
                "opener": None,
                "opener_source": None,
                "events": end_events,
            })
            continue

        # 其余未归类事件
        records.append({
            "kind": "between",
            "round": e.get("round"),
            "team": None,
            "team_turn": None,
            "opener": None,
            "opener_source": None,
            "events": [e],
        })
        i += 1

    # 处理 _merge_into_next_turn：将事件前置到紧随其后的 turn 记录事件列表前面
    final_records = []
    carry_events = []
    for r in records:
        if r["kind"] == "_merge_into_next_turn":
            carry_events.extend(r["events"])
        elif r["kind"] == "turn":
            if carry_events:
                r["events"] = carry_events + r["events"]
                carry_events = []
            final_records.append(r)
        else:
            if carry_events:
                final_records.append({
                    "kind": "between",
                    "round": r.get("round"),
                    "team": None,
                    "team_turn": None,
                    "opener": None,
                    "opener_source": None,
                    "events": carry_events,
                })
                carry_events = []
            final_records.append(r)

    if carry_events:
        final_records.append({
            "kind": "between",
            "round": None,
            "team": None,
            "team_turn": None,
            "opener": None,
            "opener_source": None,
            "events": carry_events,
        })

    return final_records


def _split_legacy(log, unit_team_map, notes):
    """旧日志（无标记）降级切分。"""
    records = []
    n = len(log)
    i = 0
    team_turns = {0: 0, 1: 0}

    # 1. 开战到第一个大回合前
    start_events = []
    while i < n and log[i].get("type") != "大回合开始" and log[i].get("type") != "出手":
        start_events.append(log[i])
        i += 1
    if start_events:
        records.append({
            "kind": "start",
            "round": None,
            "team": None,
            "team_turn": None,
            "opener": None,
            "opener_source": None,
            "events": start_events,
        })

    current_round = None

    while i < n:
        e = log[i]
        etype = e.get("type")

        if etype == "大回合开始":
            current_round = e.get("round")
            round_begin_events = [e]
            i += 1
            while i < n and log[i].get("type") not in ("出手", "大回合结束", "战斗结束", "结束", "战斗应结束"):
                round_begin_events.append(log[i])
                i += 1
            records.append({
                "kind": "round_begin",
                "round": current_round,
                "team": None,
                "team_turn": None,
                "opener": None,
                "opener_source": None,
                "events": round_begin_events,
            })
            continue

        if etype == "大回合结束":
            round_end_events = [e]
            i += 1
            while i < n and log[i].get("type") not in ("大回合开始", "出手", "战斗结束", "结束", "战斗应结束"):
                round_end_events.append(log[i])
                i += 1
            records.append({
                "kind": "round_end",
                "round": current_round,
                "team": None,
                "team_turn": None,
                "opener": None,
                "opener_source": None,
                "events": round_end_events,
            })
            continue

        if etype in ("战斗结束", "结束", "战斗应结束"):
            end_events = [e]
            i += 1
            while i < n:
                end_events.append(log[i])
                i += 1
            records.append({
                "kind": "end",
                "round": current_round,
                "team": None,
                "team_turn": None,
                "opener": None,
                "opener_source": None,
                "events": end_events,
            })
            continue

        if etype == "出手":
            actor = e.get("actor")
            team = unit_team_map.get(actor, 0 if str(actor).startswith("0:") else 1)
            team_turns[team] = team_turns.get(team, 0) + 1
            team_turn = team_turns[team]
            opener = "regular" if e.get("from_queue") else "额外完整回合（近似）"
            round_num = e.get("round") or current_round

            turn_events = [e]
            i += 1
            while i < n:
                cur = log[i]
                cur_type = cur.get("type")
                if cur_type in ("大回合开始", "大回合结束", "战斗结束", "结束", "战斗应结束"):
                    break
                if cur_type == "出手":
                    cur_actor = cur.get("actor")
                    cur_team = unit_team_map.get(cur_actor, 0 if str(cur_actor).startswith("0:") else 1)
                    # 同一方且非常规出手（from_queue 假）归入同一完整回合（如连携）
                    if cur_team == team and not cur.get("from_queue"):
                        turn_events.append(cur)
                        i += 1
                        continue
                    else:
                        break
                turn_events.append(cur)
                i += 1

            records.append({
                "kind": "turn",
                "round": round_num,
                "team": team,
                "team_turn": team_turn,
                "opener": opener,
                "opener_source": None,
                "events": turn_events,
            })
            continue

        # 其他散落事件
        records.append({
            "kind": "between",
            "round": current_round,
            "team": None,
            "team_turn": None,
            "opener": None,
            "opener_source": None,
            "events": [e],
        })
        i += 1

    return records


def _process_record(raw_rec, index, current_ledger, unit_team_map, segment_missing_flag):
    """整理单个记录：解析 steps、pre_effects、post_effects、effects、attack、快照。"""
    events = raw_rec.get("events") or []
    kind = raw_rec.get("kind")
    seq_from = events[0].get("seq") if events else None
    seq_to = events[-1].get("seq") if events else None

    unsupported = [
        {"message": e.get("message"), "source": e.get("source")}
        for e in events if e.get("type") == "不支持"
    ]

    record = {
        "index": index,
        "kind": kind,
        "round": raw_rec.get("round"),
        "team": raw_rec.get("team"),
        "team_turn": raw_rec.get("team_turn"),
        "opener": raw_rec.get("opener"),
        "opener_source": raw_rec.get("opener_source"),
        "seq_from": seq_from,
        "seq_to": seq_to,
        "snapshot": None,
        "unsupported": unsupported,
    }

    if kind != "turn":
        # 非 turn 记录：全部事件转为 effects
        effects = []
        for e in events:
            _update_ledger_event(current_ledger, e)
            eff = _event_to_effect(e)
            if eff:
                effects.append(eff)
        record["effects"] = _merge_effects(effects)
        if current_ledger is not None:
            involved = _collect_involved_uids(record)
            if involved:
                record["snapshot"] = {u: dict(current_ledger[u]) for u in sorted(involved) if u in current_ledger}
        return record

    # turn 记录：拆分为 pre_effects, steps, post_effects
    # 过滤掉边界标记事件
    pre_evs = []
    post_evs = []
    step_buckets = []  # list of (act_event, [sub_events], end_event)

    # 寻找所有的出手段
    step_indices = [idx for idx, e in enumerate(events) if e.get("type") == "出手"]

    if not step_indices:
        # 没有出手（例如被跳过完整回合）
        for e in events:
            _update_ledger_event(current_ledger, e)
            if e.get("type") in ("完整回合开始", "完整回合结束"):
                continue
            eff = _event_to_effect(e)
            if eff:
                pre_evs.append(eff)
        record["pre_effects"] = _merge_effects(pre_evs)
        record["steps"] = []
        record["post_effects"] = []
        record["immune_count"] = 0
        if current_ledger is not None:
            involved = _collect_involved_uids(record)
            if involved:
                record["snapshot"] = {u: dict(current_ledger[u]) for u in sorted(involved) if u in current_ledger}
        return record

    # 有出手
    first_act_idx = step_indices[0]
    for e in events[:first_act_idx]:
        _update_ledger_event(current_ledger, e)
        if e.get("type") in ("完整回合开始", "完整回合结束"):
            continue
        eff = _event_to_effect(e)
        if eff:
            pre_evs.append(eff)

    carried_to_next_step = []
    for s_idx, act_idx in enumerate(step_indices):
        act_ev = events[act_idx]
        next_boundary = step_indices[s_idx + 1] if s_idx + 1 < len(step_indices) else len(events)
        sub_events = events[act_idx + 1:next_boundary]

        # 找到出手结束标记（如果有）
        hand_end_ev = None
        filtered_sub = []
        after_end_events = []
        has_ended = False

        for se in sub_events:
            if se.get("type") == "出手结束" and se.get("actor") == act_ev.get("actor"):
                hand_end_ev = se
                has_ended = True
            elif se.get("type") == "完整回合结束":
                post_evs.append(se)
            elif has_ended:
                after_end_events.append(se)
            else:
                filtered_sub.append(se)

        step_events = carried_to_next_step + filtered_sub
        carried_to_next_step = []

        if s_idx + 1 < len(step_indices):
            carried_to_next_step = after_end_events
        else:
            post_evs.extend(after_end_events)

        step_buckets.append((act_ev, step_events, hand_end_ev))

    if carried_to_next_step:
        post_evs.extend(carried_to_next_step)

    # 整理各 step
    steps = []
    total_immune_count = 0

    for s_idx, (act_ev, sub_evs, hand_end_ev) in enumerate(step_buckets):
        step_obj, step_imm_cnt = _process_step(
            s_idx + 1, act_ev, sub_evs, hand_end_ev, current_ledger, unit_team_map, segment_missing_flag
        )
        steps.append(step_obj)
        total_immune_count += step_imm_cnt

    # 整理 post_effects
    post_effects = []
    for pe in post_evs:
        _update_ledger_event(current_ledger, pe)
        if pe.get("type") in ("完整回合开始", "完整回合结束"):
            continue
        eff = _event_to_effect(pe)
        if eff:
            post_effects.append(eff)

    record["pre_effects"] = _merge_effects(pre_evs)
    record["steps"] = steps
    record["post_effects"] = _merge_effects(post_effects)
    record["immune_count"] = total_immune_count

    if current_ledger is not None:
        involved = _collect_involved_uids(record)
        record["snapshot"] = {u: dict(current_ledger[u]) for u in involved if u in current_ledger}

    return record


def _process_step(step_num, act_ev, sub_evs, hand_end_ev, current_ledger, unit_team_map, segment_missing_flag):
    """整理完整回合内的一次出手（step）。"""
    actor = act_ev.get("actor")
    skill_id = act_ev.get("skill_id")
    skill_kind = act_ev.get("kind")
    from_queue = act_ev.get("from_queue")
    extra = act_ev.get("extra")
    team = unit_team_map.get(actor)

    seq_from = act_ev.get("seq")
    if sub_evs and sub_evs[0].get("seq") is not None and (seq_from is None or sub_evs[0]["seq"] < seq_from):
        seq_from = sub_evs[0]["seq"]
    seq_to = hand_end_ev.get("seq") if hand_end_ev else (sub_evs[-1].get("seq") if sub_evs else seq_from)

    # 检查哪些事件是攻击事件（伤害、闪避）
    attack_events = []
    for se in sub_evs:
        if se.get("type") == "伤害" and se.get("damage_type") != "毁灭":
            attack_events.append(se)
        elif se.get("type") == "效果" and se.get("effect") == "闪避":
            attack_events.append(se)

    first_hit_seq = attack_events[0].get("seq") if attack_events else None
    last_hit_seq = attack_events[-1].get("seq") if attack_events else None

    # 计算攻击受击开始的 seq（受击计数与受击触发在伤害事件发出之前）
    strike_start_seq = first_hit_seq
    if first_hit_seq is not None:
        for se in sub_evs:
            s_seq = se.get("seq")
            if s_seq is not None and s_seq < first_hit_seq:
                if se.get("source") == "受击" or (se.get("giver") is not None and se.get("giver") != actor):
                    if strike_start_seq is None or s_seq < strike_start_seq:
                        strike_start_seq = s_seq

    # 免疫之力兑换的三条事件与吸收灵盾过滤
    # 待并入兑换事件：效果/免疫之力、计数/格挡之力、状态/[免疫]
    ignored_seqs = set()
    shield_absorbed_amounts = defaultdict(int)

    for ae in attack_events:
        if ae.get("type") == "伤害":
            shield_absorbed_amounts[(ae.get("target"), ae.get("shield_damage", 0))] += 1

    # 扫描免疫兑换事件组合
    for i, se in enumerate(sub_evs):
        stype = se.get("type")
        if stype == "效果" and se.get("effect") == "免疫之力":
            ignored_seqs.add(se.get("seq"))
            unit = se.get("unit")
            for j in range(max(0, i - 4), min(len(sub_evs), i + 5)):
                nxt = sub_evs[j]
                if nxt.get("unit") == unit:
                    if nxt.get("type") == "计数" and nxt.get("name") == "格挡之力":
                        ignored_seqs.add(nxt.get("seq"))
                    elif nxt.get("type") in ("状态", "状态结束") and nxt.get("name") == "免疫":
                        ignored_seqs.add(nxt.get("seq"))
        elif stype == "计数" and se.get("name") == "格挡之力" and se.get("source") == "免疫之力":
            ignored_seqs.add(se.get("seq"))
        elif stype == "状态" and se.get("name") == "免疫" and se.get("source") == "免疫之力":
            ignored_seqs.add(se.get("seq"))
        elif stype == "状态结束" and se.get("name") == "免疫":
            unit = se.get("unit")
            if any((ae.get("target") or ae.get("unit")) == unit and ae.get("immune") for ae in attack_events):
                ignored_seqs.add(se.get("seq"))
                for ae in reversed(attack_events):
                    if (ae.get("target") or ae.get("unit")) == unit and ae.get("immune"):
                        if ae.get("seq", 0) <= se.get("seq", 0):
                            ae["immune_exhausted"] = True
                            break

    actor_vigour_deltas = []
    step_effects = []
    immune_count = 0

    # 依次处理 sub_events
    for se in sub_evs:
        _update_ledger_event(current_ledger, se)

        if se.get("seq") in ignored_seqs:
            continue

        # 出手本身的气势结算（actor 获得的气势，source in ("出手", "超杀")）
        if se.get("type") == "气势" and se.get("unit") == actor and se.get("source") in ("出手", "超杀"):
            if extra != "异灵超杀":
                delta = se.get("after", 0) - se.get("before", 0)
                if delta != 0:
                    actor_vigour_deltas.append(delta)
            continue

        # 被攻击吸收的灵盾减少已在 attack 里，不重复列
        if se.get("type") == "灵盾减少":
            target = se.get("unit")
            amount = se.get("amount") or se.get("value")
            if shield_absorbed_amounts.get((target, amount), 0) > 0:
                shield_absorbed_amounts[(target, amount)] -= 1
                continue

        # 命中或闪避事件不进 effects
        if se in attack_events:
            continue

        eff = _event_to_effect(se)
        if eff:
            # 判定 phase
            if not attack_events:
                eff["phase"] = "before"
            else:
                seq = se.get("seq")
                if seq is not None and strike_start_seq is not None and seq < strike_start_seq:
                    eff["phase"] = "before"
                elif seq is not None and last_hit_seq is not None and seq > last_hit_seq:
                    eff["phase"] = "after"
                else:
                    eff["phase"] = "during"
            step_effects.append(eff)

    # 异灵超杀不消耗异灵自身的气势（规格第二节 A2）
    if extra == "异灵超杀" and current_ledger and actor in current_ledger and act_ev.get("vigour") is not None:
        current_ledger[actor]["vigour"] = act_ev["vigour"]

    # 组装 attack 结构
    attack = None
    if attack_events:
        targets_dict = {}
        target_order = []
        target_seg_counts = defaultdict(int)

        for ae in attack_events:
            target_uid = ae.get("target") if ae.get("type") == "伤害" else ae.get("unit")
            if target_uid not in targets_dict:
                targets_dict[target_uid] = {
                    "uid": target_uid,
                    "dodge": False,
                    "segments": [],
                    "counter": [],
                    "path": None,
                    "critical": False,
                    "block": False,
                    "immune": False,
                    "immunity": False,
                    "nullified": False,
                    "power_ignored": False,
                    "killed": False,
                    "immune_via": None,
                    "immune_cost": None,
                    "immune_status_source": None,
                    "final_hp": None,
                }
                target_order.append(target_uid)

            tgt = targets_dict[target_uid]
            target_seg_counts[target_uid] += 1
            cur_seg_idx = target_seg_counts[target_uid]

            seg_num = ae.get("segment")
            if seg_num is None:
                seg_num = cur_seg_idx
                segment_missing_flag[0] = True

            if ae.get("type") == "效果" and ae.get("effect") == "闪避":
                tgt["dodge"] = True
                seg = {
                    "hp": 0,
                    "shield": 0,
                    "segment": seg_num,
                    "dodge": True,
                    "immune": bool(ae.get("immune")),
                    "immune_via": ae.get("immune_via"),
                    "immune_cost": ae.get("immune_cost"),
                    "immune_status_source": ae.get("immune_status_source"),
                    "nullified": bool(ae.get("nullified")),
                    "power_ignored": bool(ae.get("power_ignored")),
                    "shared_pool": ae.get("shared_pool") or [],
                    "immune_exhausted": bool(ae.get("immune_exhausted")),
                }
                if ae.get("immune"):
                    tgt["immune"] = True
                    tgt["immunity"] = True
                if ae.get("immune_via"):
                    tgt["immune_via"] = ae.get("immune_via")
                if ae.get("immune_cost") is not None:
                    tgt["immune_cost"] = ae.get("immune_cost")
                if ae.get("immune_status_source"):
                    tgt["immune_status_source"] = ae.get("immune_status_source")
                if ae.get("nullified"):
                    tgt["nullified"] = True
                if ae.get("power_ignored"):
                    tgt["power_ignored"] = True
                if ae.get("immune_exhausted"):
                    tgt["immune_exhausted"] = True
                tgt["segments"].append(seg)

            else:
                hp_dmg = ae.get("hp_damage", 0)
                sh_dmg = ae.get("shield_damage", 0)
                is_imm = bool(ae.get("immune"))
                if is_imm:
                    tgt["immune"] = True
                    tgt["immunity"] = True
                if ae.get("critical"):
                    tgt["critical"] = True
                if ae.get("block"):
                    tgt["block"] = True
                if ae.get("nullified"):
                    tgt["nullified"] = True
                if ae.get("power_ignored"):
                    tgt["power_ignored"] = True
                if ae.get("immune_via"):
                    tgt["immune_via"] = ae.get("immune_via")
                if ae.get("immune_cost") is not None:
                    tgt["immune_cost"] = ae.get("immune_cost")
                if ae.get("immune_status_source"):
                    tgt["immune_status_source"] = ae.get("immune_status_source")
                if ae.get("immune_exhausted"):
                    tgt["immune_exhausted"] = True
                if ae.get("hp_after") is not None:
                    tgt["final_hp"] = ae.get("hp_after")

                seg = {
                    "hp": -hp_dmg if hp_dmg else 0,
                    "shield": -sh_dmg if sh_dmg else 0,
                    "segment": seg_num,
                    "immune": is_imm,
                    "immune_via": ae.get("immune_via"),
                    "immune_cost": ae.get("immune_cost"),
                    "immune_status_source": ae.get("immune_status_source"),
                    "nullified": bool(ae.get("nullified")),
                    "power_ignored": bool(ae.get("power_ignored")),
                    "shared_pool": ae.get("shared_pool") or [],
                    "immune_exhausted": bool(ae.get("immune_exhausted")),
                }
                tgt["segments"].append(seg)

        targets_list = []
        for tuid in target_order:
            t = targets_dict[tuid]
            tot_hp = sum(s["hp"] for s in t["segments"] if s.get("hp") is not None)
            tot_shield = sum(s["shield"] for s in t["segments"] if s.get("shield") is not None)
            fin_hp = t["final_hp"] if t["final_hp"] is not None else (
                current_ledger[tuid]["hp"] if current_ledger and tuid in current_ledger else None
            )
            fin_shield = current_ledger[tuid]["shield"] if current_ledger and tuid in current_ledger else None
            fin_vigour = current_ledger[tuid]["vigour"] if current_ledger and tuid in current_ledger else None
            killed = bool(fin_hp == 0)
            if killed:
                t["killed"] = True

            flags = {
                "critical": t["critical"],
                "block": t["block"],
                "immunity": t["immunity"],
                "immune": t["immune"],
                "nullified": t["nullified"],
                "power_ignored": t["power_ignored"],
                "dodge": t["dodge"],
                "killed": t["killed"],
                "counter": False,
            }

            if t["immune"]:
                immune_count += 1

            target_entry = {
                "uid": tuid,
                "flags": flags,
                "dodge": t["dodge"],
                "segments": t["segments"],
                "counter": t["counter"],
                "total_hp": tot_hp,
                "total_shield": tot_shield,
                "final_hp": fin_hp,
                "final_shield": fin_shield,
                "final_vigour": fin_vigour,
                "killed": killed,
                "immune_via": t["immune_via"],
                "immune_cost": t["immune_cost"],
                "immune_status_source": t["immune_status_source"],
                "immune_exhausted": bool(t.get("immune_exhausted")),
                "nullified": t["nullified"],
                "power_ignored": t["power_ignored"],
                "path": None,
            }
            targets_list.append(target_entry)

        attack = {
            "actor": actor,
            "actor_vigour": actor_vigour_deltas,
            "actor_final": {
                "hp": current_ledger[actor]["hp"] if current_ledger and actor in current_ledger else None,
                "vigour": current_ledger[actor]["vigour"] if current_ledger and actor in current_ledger else None,
            },
            "targets": targets_list,
            "bystanders": 0,
        }

    merged_step_effects = _merge_effects(step_effects)

    step_obj = {
        "step": step_num,
        "unit": actor,
        "skill_id": skill_id,
        "skill_kind": skill_kind,
        "from_queue": from_queue,
        "extra": extra,
        "team": team,
        "path": None,
        "kind": "skill",
        "seq_from": seq_from,
        "seq_to": seq_to,
        "attack": attack,
        "effects": merged_step_effects,
    }

    return step_obj, immune_count


def _event_to_effect(e):
    """把原始引擎事件转换为结构化效果项字典。

    `复生份消耗`（2026-11-08 第十六轮 B）：引擎在 `_apply_damage` 消耗一份[死亡复生]后补的日志
    事件，效果项 = {type, unit, name: 死亡复生, remaining, hp_rate, source}。`remaining` 是消耗后
    状态簿里[死亡复生]的**实例数**（每次死亡只消耗一份，`StatusBook.consume_instance` 把 charges−1、
    >0 时实例仍留着）。一个实例带多个 charges（「获得 2 次[死亡复生]」）时「真份数」是 charges
    合计：95 场真实回归 55 次消耗的两种口径逐条相等（发放 129 条，其中 charges=2 的 6 条从未与其
    他份同场并存），所以本字段可直接当「还剩几份」用；若以后有实例带多 charges 与另一份并存，
    请换算成 charges 合计再看。缺 `remaining` 的手写事件原样保留 None，文本层写「?」不冒充 0。
    """
    etype = e.get("type")
    if not etype:
        return None

    # 1. 状态相关
    if etype == "状态":
        outcome = e.get("outcome")
        if outcome == "immune":
            return {
                "type": "免疫",
                "unit": e.get("unit"),
                "what": e.get("name"),
                "rule": e.get("by") or e.get("source"),
                "giver": e.get("giver"),
                "source": e.get("source"),
                "note": None,
            }
        return {
            "type": "状态获得",
            "unit": e.get("unit"),
            "name": e.get("name"),
            "giver": e.get("giver"),
            "source": e.get("source"),
            "duration": e.get("duration"),
            "stacks": e.get("stacks"),
            "charges": e.get("charges"),
            "merged": False,
        }

    if etype == "状态结束":
        return {
            "type": "状态清除",
            "unit": e.get("unit"),
            "name": e.get("name"),
            "giver": e.get("giver"),
            "source": e.get("source"),
            "merged": False,
        }

    # 2. 灵盾
    if etype == "灵盾":
        return {
            "type": "灵盾",
            "unit": e.get("unit"),
            "value": e.get("value"),
            "after": e.get("after"),
            "giver": e.get("giver"),
            "source": e.get("source"),
        }

    if etype == "灵盾减少":
        return {
            "type": "灵盾减少",
            "unit": e.get("unit"),
            "value": e.get("amount") or e.get("value"),
            "amount": e.get("amount") or e.get("value"),
            "after": e.get("after"),
            "giver": e.get("giver"),
            "source": e.get("source"),
        }

    # 3. 回血与气势
    if etype == "回血":
        before = e.get("before", 0)
        after = e.get("after", 0)
        if before == after:
            # 回血 0（满血或被疗愈衰减抵消）不输出
            return None
        return {
            "type": "回血",
            "unit": e.get("unit"),
            "before": before,
            "after": after,
            "value": after - before,
            "revived": bool(before == 0 and after > 0),
            "giver": e.get("giver"),
        }

    if etype == "气势":
        before = e.get("before", 0)
        after = e.get("after", 0)
        if before == after:
            return None
        return {
            "type": "气势",
            "unit": e.get("unit"),
            "before": before,
            "after": after,
            "delta": after - before,
            "giver": e.get("giver"),
            "source": e.get("source"),
        }

    # 4. 伤害（毁灭伤害）
    if etype == "伤害" and e.get("damage_type") == "毁灭":
        return {
            "type": "毁灭伤害",
            "unit": e.get("target"),
            "value": e.get("value"),
            "hp": e.get("hp_damage"),
            "shield": e.get("shield_damage"),
            "giver": e.get("giver") or e.get("actor"),
            "source": e.get("source"),
        }

    # 5. 阵营资源
    if etype == "阵营资源":
        before = e.get("before", 0)
        after = e.get("after", 0)
        if before == after:
            return None
        return {
            "type": "阵营资源",
            "team": e.get("team"),
            "resource": e.get("resource"),
            "before": before,
            "after": after,
            "delta": after - before,
        }

    # 6. 非伤害类免疫事件
    if etype == "免疫":
        what = e.get("what")
        rule = e.get("source")
        note = "仍按时递减" if (what == "无法行动" or "无法行动" in str(rule)) else None
        return {
            "type": "免疫",
            "unit": e.get("unit"),
            "what": what,
            "rule": rule,
            "giver": e.get("giver"),
            "source": rule,
            "note": note,
        }

    # 7. 变身、伴生、死亡、通灵
    if etype == "变身":
        return {
            "type": "变身",
            "unit": e.get("unit"),
            "race_id": e.get("race_id"),
            "name": e.get("name"),
            "giver": e.get("giver"),
            "source": e.get("source"),
        }

    if etype == "伴生":
        return {
            "type": "伴生",
            "unit": e.get("unit"),
            "slot": e.get("slot"),
            "kind": e.get("kind"),
            "owner": e.get("owner"),
            "giver": e.get("giver"),
            "source": e.get("source"),
        }

    if etype == "死亡":
        return {
            "type": "死亡",
            "unit": e.get("unit"),
            "by": e.get("by"),
            "giver": e.get("giver"),
        }

    if etype == "复生份消耗":
        # [死亡复生]按份保存，被消耗的那一份没有「状态结束」事件；事件里的 remaining 是消耗后
        # 剩余的份数，直接写进效果项，records.json 就能复原「还剩几份」（第十六轮 B，只加日志）。
        return {
            "type": "复生份消耗",
            "unit": e.get("unit"),
            "name": "死亡复生",
            "remaining": _int_if_whole(e.get("remaining")),
            "hp_rate": e.get("hp_rate"),
            "source": e.get("source"),
        }

    if etype == "通灵":
        return {
            "type": "通灵",
            "unit": e.get("unit"),
            "name": e.get("name"),
            "team": e.get("team"),
            "giver": e.get("giver"),
            "source": e.get("name"),
        }

    if etype == "跳过出手":
        return {
            "type": "跳过出手",
            "unit": e.get("unit"),
            "reason": e.get("reason"),
            "giver": e.get("giver"),
        }

    if etype == "计数":
        before = _int_if_whole(e.get("before"))
        after = _int_if_whole(e.get("after"))
        delta = None
        if before is not None and after is not None:
            delta = after - before
        elif e.get("delta") is not None:
            delta = _int_if_whole(e.get("delta"))
        return {
            "type": "计数",
            "unit": e.get("unit"),
            "name": e.get("name"),
            "before": before,
            "after": after,
            "delta": delta,
            "giver": e.get("giver"),
            "source": e.get("source"),
        }

    return None


def _merge_effects(effects):
    """合并同 phase、同 giver、同 source、同名的状态获得/清除。"""
    if not effects:
        return []

    # 按 key 聚合状态获得项
    groups = defaultdict(list)
    out = []

    for eff in effects:
        etype = eff.get("type")
        if etype in ("状态获得", "状态清除"):
            key = (etype, eff.get("phase"), eff.get("giver"), eff.get("source"), eff.get("name"))
            groups[key].append(eff)
        else:
            out.append(eff)

    for key, items in groups.items():
        if len(items) > 1:
            merged_item = {
                "type": key[0],
                "phase": key[1],
                "giver": key[2],
                "source": key[3],
                "name": key[4],
                "merged": True,
                "units": [it["unit"] for it in items],
                "targets": [it["unit"] for it in items],
                "items": items,
            }
            out.append(merged_item)
        else:
            out.append(items[0])

    return out


def _collect_involved_uids(record):
    """收集记录涉及的全部单位编号（用于快照）。"""
    uids = set()
    for s in record.get("steps") or []:
        if s.get("unit"):
            uids.add(s["unit"])
        if s.get("attack"):
            for t in s["attack"].get("targets") or []:
                if t.get("uid"):
                    uids.add(t["uid"])
        for eff in s.get("effects") or []:
            if eff.get("unit"):
                uids.add(eff["unit"])
            for u in eff.get("units") or []:
                uids.add(u)
    for eff in (record.get("pre_effects") or []) + (record.get("post_effects") or []) + (record.get("effects") or []):
        if eff.get("unit"):
            uids.add(eff["unit"])
        for u in eff.get("units") or []:
            uids.add(u)
    return uids


def _fmt_dmg(s, is_single=False):
    """段伤害格式化（与 diagnostics.js 保持一致）。"""
    parts = []
    shield_val = s.get("shield")
    if shield_val is not None and shield_val != 0:
        parts.append("灵盾吸收 %d" % abs(shield_val))
    hp_val = s.get("hp")
    if hp_val is not None:
        if hp_val == 0:
            if is_single or not parts:
                parts.append("生命不变")
        elif hp_val < 0:
            parts.append("生命 −%d" % abs(hp_val))
        else:
            parts.append("生命 +%d" % hp_val)
    vg_val = s.get("vigour")
    if vg_val is not None:
        parts.append("气势 %s%d" % ("−" if vg_val < 0 else "+", abs(vg_val)))
    if not parts:
        return "生命不变"
    return "，".join(parts) if is_single and len(parts) > 1 else "、".join(parts)


def _fmt_total(t):
    """目标合计伤害格式化。"""
    parts = []
    tot_hp = t.get("total_hp")
    if tot_hp not in (0, None):
        parts.append("生命 %s%d" % ("−" if tot_hp < 0 else "+", abs(tot_hp)))
    tot_shield = t.get("total_shield")
    if tot_shield not in (0, None):
        parts.append("灵盾吸收 %d" % abs(tot_shield))
    if not parts:
        parts.append("生命不变")
    return "、".join(parts)


def records_text(built, names=None, skill_names=None, show_counts=False):
    """记录 → 文本（命令行与贴给人的版本）。
    names：{uid: 名称}，缺省用 uid。
    skill_names：{技能号: 名称}，缺省按 普攻/超杀 技能号 输出。
    show_counts：是否输出计数项，默认 False（隐藏）。
    """
    names = dict(names or {})
    units_info = built.get("units") or {}

    def name_of(uid):
        if uid is None:
            return "系统"
        if uid in names:
            return names[uid]
        if uid in units_info and units_info[uid].get("name"):
            return units_info[uid]["name"]
        return str(uid)

    lines = []

    # 顶部说明
    notes = built.get("notes") or []
    if notes:
        lines.append("说明：%s" % "；".join(notes))

    for rec in built.get("records") or []:
        kind = rec.get("kind")

        if kind == "turn":
            round_str = "大回合 %s" % rec.get("round") if rec.get("round") is not None else ""
            team_str = "左阵" if rec.get("team") == 0 else ("右阵" if rec.get("team") == 1 else "队伍 %s" % rec.get("team"))
            opener_raw = rec.get("opener")
            opener_str = "常规" if (opener_raw == "regular" or not opener_raw or opener_raw == "None") else opener_raw
            title_parts = ["%s　%s第 %s 个完整回合（%s）" % (round_str, team_str, rec.get("team_turn"), opener_str)]

            # 步骤摘要
            steps = rec.get("steps") or []
            if steps:
                first_s = steps[0]
                actor_label = name_of(first_s.get("unit"))
                skill_id = first_s.get("skill_id")
                skill_kind = first_s.get("skill_kind")
                sk_str = _format_skill(skill_kind, skill_id, skill_names)
                target_count = len(first_s.get("attack", {}).get("targets", [])) if first_s.get("attack") else 0
                step_sum = "%s %s" % (actor_label, sk_str)
                if target_count > 0:
                    step_sum += " → %d 目标" % target_count
                if len(steps) > 1:
                    step_sum += "，＋连携 %d 次" % (len(steps) - 1)
                title_parts.append(step_sum)

            imm_cnt = rec.get("immune_count") or 0
            if imm_cnt > 0:
                title_parts.append("免疫 %d" % imm_cnt)

            lines.append("　".join(title_parts))

            # pre_effects
            for eff in rec.get("pre_effects") or []:
                if eff.get("type") == "计数" and not show_counts:
                    continue
                eff_text = _format_effect_line(eff, name_of, skill_names)
                if eff_text:
                    lines.append("  [完整回合开始前] " + eff_text)

            # steps
            for s in steps:
                actor_label = name_of(s.get("unit"))
                skill_id = s.get("skill_id")
                skill_kind = s.get("skill_kind")
                sk_str = _format_skill(skill_kind, skill_id, skill_names)
                lines.append("  %d. %s %s" % (s.get("step"), actor_label, sk_str))

                att = s.get("attack")
                if att:
                    targets = att.get("targets") or []
                    head_parts = ["    攻击：%s → %d 位目标" % (actor_label, len(targets))]
                    if att.get("actor_vigour"):
                        v_strs = [("−%d" % abs(v) if v < 0 else "+%d" % v) for v in att["actor_vigour"] if v != 0]
                        if v_strs:
                            head_parts.append("自身气势 " + "、".join(v_strs))
                    if att.get("actor_final"):
                        fin_parts = []
                        if att["actor_final"].get("hp") is not None:
                            fin_parts.append("生命 %s" % _fmt_val(att["actor_final"]["hp"]))
                        if att["actor_final"].get("vigour") is not None:
                            fin_parts.append("气势 %s" % _fmt_val(att["actor_final"]["vigour"]))
                        if fin_parts:
                            head_parts.append("结算后" + "、".join(fin_parts))
                    lines.append("；".join(head_parts))

                    for t in targets:
                        t_name = name_of(t.get("uid"))
                        flags = t.get("flags") or {}
                        tags = []
                        if flags.get("critical"): tags.append("〔暴击〕")
                        if flags.get("block"): tags.append("〔格挡〕")
                        if flags.get("counter"): tags.append("〔反击〕")
                        if t.get("killed"): tags.append("〔击杀〕")
                        tag_str = "".join(tags)

                        segments = t.get("segments") or []
                        if len(segments) <= 1:
                            seg = dict(segments[0]) if segments else {"dodge": t.get("dodge"), "hp": 0, "shield": 0}
                            if not segments:
                                for k in ("immune", "immune_via", "immune_cost", "immune_status_source", "nullified", "power_ignored", "shared_pool", "immune_exhausted"):
                                    if t.get(k) is not None:
                                        seg[k] = t[k]
                            seg_content = _format_segment(seg, is_single=True, skill_names=skill_names, name_of=name_of)
                            s_line = "      → %s%s　%s" % (t_name, tag_str, seg_content)
                            if t.get("final_hp") is not None:
                                s_line += "；结算后生命 %s" % _fmt_val(t["final_hp"])
                            lines.append(s_line)
                        else:
                            lines.append("      → %s%s受到 %d 段攻击：" % (t_name, tag_str, len(segments)))
                            for idx, seg in enumerate(segments):
                                seg_content = _format_segment(seg, is_single=False, skill_names=skill_names, name_of=name_of)
                                lines.append("          第 %d 段 %s" % (idx + 1, seg_content))
                            tot_line = "          合计 %s" % _fmt_total(t)
                            if t.get("final_hp") is not None:
                                tot_line += "；结算后生命 %s" % _fmt_val(t["final_hp"])
                            lines.append(tot_line)

                # step effects
                for eff in s.get("effects") or []:
                    if eff.get("type") == "计数" and not show_counts:
                        continue
                    phase_map = {"before": "出手前", "during": "攻击中", "after": "出手后"}
                    phase_label = phase_map.get(eff.get("phase"), "攻击中")
                    eff_text = _format_effect_line(eff, name_of, skill_names)
                    if eff_text:
                        lines.append("    [%s] %s" % (phase_label, eff_text))

            # post_effects
            for eff in rec.get("post_effects") or []:
                if eff.get("type") == "计数" and not show_counts:
                    continue
                eff_text = _format_effect_line(eff, name_of, skill_names)
                if eff_text:
                    lines.append("  [完整回合结束后] " + eff_text)

        else:
            # 非 turn 记录
            if kind == "start":
                title = "开战结算"
            elif kind == "round_begin":
                title = "大回合 %s 开始" % rec.get("round")
            elif kind == "round_end":
                title = "大回合 %s 结束" % rec.get("round")
            elif kind == "end":
                title = "战斗结束"
            else:
                title = "完整回合间结算"
            lines.append(title)
            for eff in rec.get("effects") or []:
                if eff.get("type") == "计数" and not show_counts:
                    continue
                eff_text = _format_effect_line(eff, name_of, skill_names)
                if eff_text:
                    lines.append("  " + eff_text)

        # 快照（所有类型记录如果含有 snapshot 则输出）
        if rec.get("snapshot"):
            lines.append("  结算后快照：")
            for suid in sorted(rec["snapshot"].keys()):
                snap = rec["snapshot"][suid]
                hp_str = "%s/%s" % (_fmt_val(snap.get("hp")), _fmt_val(snap.get("max_hp"))) if snap.get("max_hp") is not None else _fmt_val(snap.get("hp"))
                lines.append("    %s：生命 %s　灵盾 %s　气势 %s" % (
                    name_of(suid), hp_str, _fmt_val(snap.get("shield", 0)), _fmt_val(snap.get("vigour", 0))
                ))

        for un in rec.get("unsupported") or []:
            un_source = _source_label(un.get("source"), skill_names)
            src_str = ("（%s）" % un_source) if un_source else ""
            lines.append("  不支持：%s%s" % (un.get("message"), src_str))

        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _format_effect_line(eff, name_of, skill_names=None):
    """格式化单条效果项文本。"""
    etype = eff.get("type")
    giver = name_of(eff.get("giver"))

    if etype == "状态获得":
        src_label = _source_label(eff.get("source"), skill_names)
        # 来源就是该状态自身的词条时（「获得 [灵初被动]（[灵初被动]）」）省略括号
        if src_label == "[%s]" % eff.get("name"):
            src_label = ""
        src_str = ("（%s）" % src_label) if src_label else ""
        if eff.get("merged"):
            targets = "、".join(name_of(u) for u in eff.get("units") or [])
            return "%s → %s（%d 位）获得 [%s]%s" % (
                giver, targets, len(eff.get("units") or []), eff.get("name"), src_str
            )
        target = name_of(eff.get("unit"))
        return "%s → %s 获得 [%s]%s" % (giver, target, eff.get("name"), src_str)

    if etype == "状态清除":
        src_label = _source_label(eff.get("source"), skill_names)
        # 来源就是该状态自身的词条时（「获得 [灵初被动]（[灵初被动]）」）省略括号
        if src_label == "[%s]" % eff.get("name"):
            src_label = ""
        src_str = ("（%s）" % src_label) if src_label else ""
        if eff.get("merged"):
            targets = "、".join(name_of(u) for u in eff.get("units") or [])
            return "%s → %s（%d 位）清除 [%s]%s" % (
                giver, targets, len(eff.get("units") or []), eff.get("name"), src_str
            )
        target = name_of(eff.get("unit"))
        return "%s → %s 清除 [%s]%s" % (giver, target, eff.get("name"), src_str)

    if etype == "灵盾":
        target = name_of(eff.get("unit"))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("，%s" % src_label) if src_label else ""
        return "%s → %s 获得灵盾 %s（剩余 %s%s）" % (
            giver, target, _fmt_val(eff.get("value")), _fmt_val(eff.get("after")), src_str
        )

    if etype == "灵盾减少":
        target = name_of(eff.get("unit"))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("，%s" % src_label) if src_label else ""
        return "%s → %s 灵盾减少 %s（剩余 %s%s）" % (
            giver, target, _fmt_val(eff.get("value")), _fmt_val(eff.get("after")), src_str
        )

    if etype == "回血":
        target = name_of(eff.get("unit"))
        verb = "复活并回血" if eff.get("revived") else "回血"
        return "%s → %s %s %s（%s → %s）" % (
            giver, target, verb, _fmt_val(eff.get("value")), _fmt_val(eff.get("before")), _fmt_val(eff.get("after"))
        )

    if etype == "气势":
        delta = _int_if_whole(eff.get("delta", 0))
        if delta == 0:
            return ""
        target = name_of(eff.get("unit"))
        delta_str = "+%d" % delta if delta > 0 else ("−%d" % abs(delta))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("，%s" % src_label) if src_label else ""
        return "%s → %s 气势 %s（%s → %s%s）" % (
            giver, target, delta_str, _fmt_val(eff.get("before")), _fmt_val(eff.get("after")), src_str
        )

    if etype == "毁灭伤害":
        target = name_of(eff.get("unit"))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("（%s）" % src_label) if src_label else ""
        return "%s → %s 毁灭伤害 %s%s" % (giver, target, _fmt_val(eff.get("value")), src_str)

    if etype == "阵营资源":
        delta = _int_if_whole(eff.get("delta", 0))
        if delta == 0:
            return ""
        delta_str = "+%d" % delta if delta > 0 else ("−%d" % abs(delta))
        team_name = "左阵" if eff.get("team") == 0 else ("右阵" if eff.get("team") == 1 else "队伍 %s" % eff.get("team"))
        return "%s 阵营资源「%s」%s（%s → %s）" % (
            team_name, eff.get("resource"), delta_str, _fmt_val(eff.get("before")), _fmt_val(eff.get("after"))
        )

    if etype == "免疫":
        target = name_of(eff.get("unit"))
        rule_label = _source_label(eff.get("rule"), skill_names)
        note = eff.get("note")
        parts = []
        if rule_label:
            parts.append(rule_label)
        if note and note != "None":
            parts.append(note)
        detail = ("（%s）" % "，".join(parts)) if parts else ""
        return "%s [%s] 被免疫%s" % (target, eff.get("what"), detail)

    if etype == "变身":
        target = name_of(eff.get("unit"))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("（%s）" % src_label) if src_label else ""
        return "%s 变身%s" % (target, src_str)

    if etype == "伴生":
        target = name_of(eff.get("unit"))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("（%s）" % src_label) if src_label else ""
        return "%s 伴生登场%s" % (target, src_str)

    if etype == "死亡":
        target = name_of(eff.get("unit"))
        by = name_of(eff.get("by"))
        return "%s 被 %s 击倒" % (target, by)

    if etype == "复生份消耗":
        target = name_of(eff.get("unit"))
        remaining = eff.get("remaining")
        # 手写事件可能缺 remaining：写「?」表示日志里没有，不拿 0 冒充
        remaining_text = "?" if remaining is None else str(_int_if_whole(remaining))
        src_label = _source_label(eff.get("source"), skill_names)
        src_str = ("（%s）" % src_label) if src_label else ""
        return "%s 复生份消耗（剩 %s 份）%s" % (target, remaining_text, src_str)

    if etype == "通灵":
        target = name_of(eff.get("unit"))
        name = eff.get("name") or eff.get("source")
        src_label = _source_label(name, skill_names) if name and name != "None" else ""
        src_str = ("（%s）" % src_label) if src_label else ""
        return "%s 达成通灵%s" % (target, src_str)

    if etype == "跳过出手":
        target = name_of(eff.get("unit"))
        return "%s 被控制跳过出手" % target

    if etype == "计数":
        target = name_of(eff.get("unit"))
        name = eff.get("name")
        before = _fmt_val(eff.get("before"))
        after = _fmt_val(eff.get("after"))
        delta = eff.get("delta")
        src_label = _source_label(eff.get("source"), skill_names)
        source_str = ("，%s" % src_label) if src_label else ""
        if delta is not None and isinstance(delta, (int, float)):
            delta_val = _int_if_whole(delta)
            delta_str = "+%d" % delta_val if delta_val > 0 else ("−%d" % abs(delta_val) if delta_val < 0 else "0")
        else:
            delta_str = str(delta) if (delta is not None and delta != "None") else ""

        if before != "" and after != "":
            change_part = "%s → %s" % (before, after)
            if delta_str and source_str:
                change_part += "（%s%s）" % (delta_str, source_str)
            elif delta_str:
                change_part += "（%s）" % delta_str
            elif source_str:
                change_part += "（%s）" % src_label
        elif delta_str:
            change_part = "%s（当前 %s%s）" % (delta_str, after, source_str)
        else:
            change_part = "当前 %s%s" % (after, source_str)

        return "%s 计数「%s」%s" % (target, name, change_part)

    return "%s 效果 %s" % (giver, eff.get("type"))
