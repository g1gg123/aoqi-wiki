# -*- coding: utf-8 -*-
"""胜负预测基准的纯函数：把战报胜负与「不看战报的独立模拟」对照。

输入都是普通字典（一场战报、一份战斗输入、一段引擎日志），本模块不读写文件、
不起子进程；随机种子、引擎实例都由调用方准备（见 tools/winrate_benchmark.py）。

单位编号一律写成 ``"%d:%s" % (team_id, fighter_id)``，与引擎输入里的 ``uid`` 一致。
"""
import statistics

WHITEBOARD_RACE = 166645              # 白板精英的种族编号：输入里出现就归「白板」组
DIVERGE_THRESHOLD = 0.15              # 阵营生命比例差超过它就算「这一回合开始偏离」


def _uid_of(item):
    """战报或日志条目 → 单位编号；缺 team_id / fighter_id（玩家层、代表事件）时返回 None。"""
    if not isinstance(item, dict):
        return None
    team = item.get("team_id")
    fighter = item.get("fighter_id")
    if team is None or fighter is None:
        return None
    return "%d:%s" % (team, fighter)


def select_battle(inspection, number=1):
    """从检查结果里取第 number 场战报（从 1 数起）；没有 battles 键时整个文件就是一场。

    序号越界时取最后一场，战报列表为空时报错。
    """
    if not isinstance(inspection, dict) or "battles" not in inspection:
        return inspection
    battles = inspection.get("battles") or []
    if not battles:
        raise ValueError("检查结果里没有战报")
    position = max(1, int(number or 1))
    return battles[min(position, len(battles)) - 1]


def reported_outcome(battle):
    """战报的胜负与回合数。

    winner：reported_winner 为 0/1 时照抄，其他值（含 -1、None）为 None，此时 draw = (原值 == -1)。
    rounds：kind == "skill" 的行动里最大的 reported_round_number（都没有时为 0）。
    """
    battle = battle or {}
    raw = battle.get("reported_winner")
    winner = raw if raw in (0, 1) else None
    rounds = 0
    for action in battle.get("actions") or []:
        if not isinstance(action, dict) or action.get("kind") != "skill":
            continue
        number = action.get("reported_round_number")
        if isinstance(number, int) and number > rounds:
            rounds = number
    return {"winner": winner, "draw": raw == -1, "raw_win": raw, "rounds": rounds}


def group_of(inp):
    """任一单位 race_id == WHITEBOARD_RACE → "白板"，否则 "对打"。"""
    for unit in (inp or {}).get("units") or []:
        if not isinstance(unit, dict):
            continue
        try:
            if int(unit.get("race_id")) == WHITEBOARD_RACE:
                return "白板"
        except (TypeError, ValueError):
            continue
    return "对打"


def max_hp_of(inp):
    """{uid: 开战生命上限}：优先 initial["max_hp"]，其次 initial["hp"]，再次 panel["生命"]。"""
    limits = {}
    for unit in (inp or {}).get("units") or []:
        if not isinstance(unit, dict):
            continue
        uid = unit.get("uid")
        if not uid:
            continue
        initial = unit.get("initial") or {}
        limit = initial.get("max_hp")
        if limit is None:
            limit = initial.get("hp")
        if limit is None:
            limit = (unit.get("panel") or {}).get("生命")
        if limit is not None:
            limits[uid] = limit
    return limits


def _apply_report_hp(current, item):
    """战报条目带 fighter_id 且 reported_hp 不为 None 时，更新该单位的当前生命。"""
    uid = _uid_of(item)
    if uid is None:
        return
    hp = item.get("reported_hp")
    if hp is None:
        return
    current[uid] = hp


def report_hp_curve(battle):
    """{大回合号: {uid: 生命}}：第 0 回合 = fighters 的 hp，之后按 actions 顺序扫描。

    每个大回合号记录「扫描到该回合最后一条行动之后」的快照（没出现过的单位沿用上一回合）。
    只记录 fighters 里出现过的单位，以及后来在行动里出现的单位（开战后登场的，从首次出现起记录）。
    """
    current = {}
    for item in (battle or {}).get("fighters") or []:
        uid = _uid_of(item)
        if uid is None:
            continue
        hp = item.get("hp") if isinstance(item, dict) else None
        if hp is not None:
            current[uid] = hp
    curves = {0: dict(current)}
    round_no = 0
    for action in (battle or {}).get("actions") or []:
        if not isinstance(action, dict):
            continue
        number = action.get("reported_round_number")
        if isinstance(number, int) and number != round_no:
            if round_no != 0:                        # 第 0 回合固定是 fighters 的开战生命
                curves[round_no] = dict(current)
            round_no = number
        _apply_report_hp(current, action.get("source"))
        for target in action.get("targets") or []:
            _apply_report_hp(current, target)
    curves[round_no] = dict(current)
    return curves


def _sim_event_hp(event):
    """引擎日志事件 → (单位编号, 之后生命)；不改变单位生命的事件返回 None。

    伤害、回血、死亡三种之外，还纳入复生（hp）、同步（hp，只出现在重放）、
    「生命上限提升」（after 是 (生命, 生命上限)，取前一项）。
    """
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    if kind == "伤害":
        return event.get("target"), event.get("hp_after")
    if kind == "回血":
        return event.get("unit"), event.get("after")
    if kind == "死亡":
        return event.get("unit"), 0
    if kind in ("复生", "同步"):
        return event.get("unit"), event.get("hp")
    if kind == "效果" and event.get("effect") == "献祭生命":
        return event.get("unit"), event.get("after")
    if kind == "效果" and event.get("effect") == "生命上限提升":
        after = event.get("after")
        if isinstance(after, (list, tuple)) and after:
            return event.get("unit"), after[0]
    return None


def sim_hp_curve(log, initial_hp):
    """{大回合号: {uid: 生命}}，格式与 report_hp_curve 相同；第 0 回合 = initial_hp。

    按日志顺序扫描，用事件的 "round" 字段分回合，每个回合记录该回合最后一个事件之后的快照。
    """
    current = dict(initial_hp or {})
    curves = {0: dict(current)}
    round_no = 0
    for event in log or []:
        if not isinstance(event, dict):
            continue
        number = event.get("round")
        if isinstance(number, int) and number != round_no:
            if round_no != 0:                        # 第 0 回合固定是开战生命，开战事件并入下一回合
                curves[round_no] = dict(current)
            round_no = number
        change = _sim_event_hp(event)
        if change is None:
            continue
        uid, hp = change
        if uid is None or hp is None:
            continue
        current[uid] = hp
    curves[round_no] = dict(current)
    return curves


def team_ratio(snapshot, max_hp, team):
    """该阵营在快照与上限表里都有的单位：sum(max(生命, 0)) / sum(上限)；没有可算的单位时 None。"""
    prefix = "%d:" % team
    current = 0
    total = 0
    for uid, hp in (snapshot or {}).items():
        if not isinstance(uid, str) or not uid.startswith(prefix):
            continue
        limit = (max_hp or {}).get(uid)
        if limit is None or not isinstance(hp, (int, float)):
            continue
        current += max(hp, 0)
        total += limit
    if total <= 0:
        return None
    return current / float(total)


def _snapshot_at(curve, number):
    """曲线上该回合的快照；没有这个回合时沿用它之前最后一个回合的（比它短就是它的最后一回合）。"""
    if number in curve:
        return curve[number]
    earlier = [key for key in curve if key <= number]
    if not earlier:
        return None
    return curve[max(earlier)]


def divergence_round(report_curve, sim_curves, max_hp, threshold=DIVERGE_THRESHOLD):
    """从第 1 个大回合起找第一处「战报与模拟中位数差超过阈值」的回合。

    上限是「战报最后一个大回合」与「所有模拟曲线最后一个大回合的最大值」中较小者；
    每回合对阵营 0、1 分别算战报 team_ratio 与各模拟 team_ratio 的中位数，比值为 None 的阵营跳过。
    -> {"round", "team", "report", "sim_median"}；一直没超过返回 None。
    """
    report_curve = report_curve or {}
    curves = [curve for curve in (sim_curves or []) if curve]
    if not report_curve or not curves:
        return None
    last = min(max(report_curve), max(max(curve) for curve in curves))
    for number in range(1, last + 1):
        report_snapshot = _snapshot_at(report_curve, number)
        if report_snapshot is None:
            continue
        sim_snapshots = [_snapshot_at(curve, number) for curve in curves]
        for team in (0, 1):
            report_value = team_ratio(report_snapshot, max_hp, team)
            if report_value is None:
                continue
            values = [team_ratio(snapshot, max_hp, team) for snapshot in sim_snapshots]
            values = [value for value in values if value is not None]
            if not values:
                continue
            median = statistics.median(values)
            if abs(report_value - median) > threshold:
                return {"round": number, "team": team, "report": report_value, "sim_median": median}
    return None


def _median(values):
    return statistics.median(values) if values else None


def _mean(values):
    return sum(values) / float(len(values)) if values else None


def summarize_case(name, group, outcome, sims, report_curve, max_hp):
    """一场的汇总：胜方一致率、预测胜方、回合差、结束时原因、不支持机制与血量偏离。

    sims 每项 {"seed", "winner", "reason", "rounds", "unsupported": [消息, …], "curve", "error"}；
    error 不为 None 的种子不参与统计，只计入 "errors"；"error_messages" 是它们的去重计数
    （[[原因, 次数], …]，多的在前），"all_failed" 表示所有种子都出错（这场没跑出结果）。
    """
    outcome = outcome or {}
    sims = list(sims or [])
    valid = [item for item in sims if item.get("error") is None]
    errors = len(sims) - len(valid)
    winners = [item.get("winner") for item in valid]
    reported_winner = outcome.get("winner")

    p_reported = None
    if reported_winner in (0, 1) and valid:
        hits = sum(1 for winner in winners if winner == reported_winner)
        p_reported = hits / float(len(valid))

    counts = {}
    for winner in winners:
        if winner in (0, 1):
            counts[winner] = counts.get(winner, 0) + 1
    predicted_winner = min(counts, key=lambda team: (-counts[team], team)) if counts else None

    sim_rounds_median = _median([item.get("rounds") for item in valid
                                 if isinstance(item.get("rounds"), int)])
    reported_rounds = outcome.get("rounds") or 0
    rounds_diff = None if sim_rounds_median is None else sim_rounds_median - reported_rounds

    reasons = {}
    for item in valid:
        reason = item.get("reason")
        if reason is None:
            continue
        reasons[reason] = reasons.get(reason, 0) + 1

    unsupported = {}
    for item in sims:
        for message in item.get("unsupported") or []:
            unsupported[message] = unsupported.get(message, 0) + 1
    top = sorted(unsupported.items(), key=lambda pair: (-pair[1], pair[0]))[:5]

    failures = {}
    for item in sims:
        message = item.get("error")
        if message:
            failures[message] = failures.get(message, 0) + 1
    error_messages = sorted(failures.items(), key=lambda pair: (-pair[1], pair[0]))

    return {"name": name, "group": group,
            "reported_winner": reported_winner,
            "draw": bool(outcome.get("draw")),
            "reported_rounds": reported_rounds,
            "seeds": len(sims),
            "errors": errors,
            "all_failed": bool(sims) and errors == len(sims),
            "error_messages": [[message, count] for message, count in error_messages],
            "p_reported": p_reported,
            "predicted_winner": predicted_winner,
            "correct": None if p_reported is None else p_reported > 0.5,
            "brier": None if p_reported is None else (1 - p_reported) ** 2,
            "sim_rounds_median": sim_rounds_median,
            "rounds_diff": rounds_diff,
            "reasons": reasons,
            "unsupported_top": [[message, count] for message, count in top],
            "unsupported_count": len(unsupported),
            "divergence": divergence_round(report_curve, [item.get("curve") for item in valid], max_hp)}


def case_error_text(case):
    """出错场次的「原因」：整场子进程没跑起来时用那句话，否则列出出错种子的去重原因。

    最多列 3 条，多出来的写「另有 N 条」。
    """
    case = case or {}
    if case.get("error"):
        return str(case["error"])
    messages = [pair for pair in case.get("error_messages") or [] if pair and pair[0]]
    if not messages:
        return "未记录原因"
    parts = ["%s×%d" % (message, count) for message, count in messages[:3]]
    if len(messages) > 3:
        parts.append("另有 %d 条" % (len(messages) - 3))
    return "；".join(parts)


def aggregate(cases):
    """按 group 汇总，另加 "全部"：场数、计分场数、判对、准确率、平均 Brier、平均大回合差。

    "error_cases" 是所有种子都出错的场次（或整场子进程失败，带 "error" 字段）的场数，
    "error_seeds" 是出错种子数合计；两者都不参与准确率与 Brier。
    """
    cases = list(cases or [])
    order = []
    groups = {}
    for case in cases:
        group = case.get("group")
        if group not in groups:
            groups[group] = []
            order.append(group)
        groups[group].append(case)
    groups["全部"] = cases
    order.append("全部")
    summary = {}
    for group in order:
        items = groups[group]
        scored = [case for case in items if case.get("correct") is not None]
        correct = sum(1 for case in scored if case.get("correct"))
        briers = [case.get("brier") for case in items if case.get("brier") is not None]
        diffs = [abs(case.get("rounds_diff")) for case in items if case.get("rounds_diff") is not None]
        failed = [case for case in items if case.get("error") or case.get("all_failed")]
        summary[group] = {"cases": len(items), "scored": len(scored), "correct": correct,
                          "accuracy": None if not scored else correct / float(len(scored)),
                          "brier_mean": _mean(briers),
                          "rounds_diff_abs_mean": _mean(diffs),
                          "error_cases": len(failed),
                          "error_seeds": sum(case.get("errors") or 0 for case in items)}
    return summary


def _number(value):
    """Markdown 里的数字：None 写「—」，整数照写，小数保留 2 位。"""
    if value is None:
        return "—"
    if isinstance(value, int):
        return str(value)
    return "%.2f" % value


def _team(value):
    return "—" if value is None else str(value)


def _winner_cell(case):
    if case.get("draw"):
        return "平局"
    return _team(case.get("reported_winner"))


def _divergence_cell(case):
    """逐场表的「偏离大回合」：开始偏离的大回合号，一直没偏离写「无」。"""
    item = case.get("divergence")
    return "无" if not item else str(item["round"])


def _case_order(case):
    """逐场表排序：分组（对打在前）→ correct（判错在前，平局居中）→ 名称。"""
    group_rank = 0 if case.get("group") == "对打" else 1
    correct = case.get("correct")
    correct_rank = 0 if correct is False else (2 if correct else 1)
    return (group_rank, correct_rank, case.get("name") or "")


def report_markdown(summary):
    """中文 Markdown：先汇总表，再逐场表，最后列出有血量偏离的场次。"""
    if isinstance(summary, dict):
        cases = list(summary.get("cases") or [])
        groups = summary.get("aggregate")
    else:                                            # 容错：直接给一批场次时自己汇总
        cases = list(summary or [])
        groups = None
    if not groups:
        groups = aggregate(cases)

    lines = ["# 胜负预测基准", "", "## 汇总", "",
             "| 分组 | 场数 | 计分场数 | 判对 | 准确率 | 平均 Brier | 平均大回合差 | 出错场次 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for group, row in groups.items():
        lines.append("| %s | %d | %d | %d | %s | %s | %s | %d |" % (
            group, row["cases"], row["scored"], row["correct"], _number(row["accuracy"]),
            _number(row["brier_mean"]), _number(row["rounds_diff_abs_mean"]),
            row.get("error_cases") or 0))

    lines.extend(["", "## 逐场", "",
                  "| 场次 | 分组 | 战报胜方 | 预测胜方 | P(战报胜方) | 战报大回合 | 模拟大回合中位 | "
                  "偏离大回合 | 不支持条数 | 出错种子数 |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for case in sorted(cases, key=_case_order):
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %d | %d |" % (
            case.get("name") or "", case.get("group") or "—", _winner_cell(case),
            _team(case.get("predicted_winner")), _number(case.get("p_reported")),
            _number(case.get("reported_rounds")), _number(case.get("sim_rounds_median")),
            _divergence_cell(case), case.get("unsupported_count") or 0,
            case.get("errors") or 0))

    failed = [case for case in sorted(cases, key=_case_order)
              if case.get("error") or case.get("errors")]
    lines.extend(["", "## 出错场次", ""])
    if not failed:
        lines.append("全部场次都没有出错种子。")
    else:
        lines.append("「出错种子」是没跑完的种子数（不参与准确率与 Brier）；整场子进程失败时种子数全部计入。")
        lines.append("")
        lines.append("| 场次 | 分组 | 出错种子 | 原因 |")
        lines.append("| --- | --- | ---: | --- |")
        for case in failed:
            lines.append("| %s | %s | %d/%d | %s |" % (
                case.get("name") or "", case.get("group") or "—",
                case.get("errors") or 0, case.get("seeds") or 0,
                case_error_text(case).replace("|", "/")))

    diverged = [case for case in sorted(cases, key=_case_order) if case.get("divergence")]
    lines.extend(["", "## 血量偏离", ""])
    if not diverged:
        lines.append("全部场次在可比的大回合内，双方生命比例与战报的差都没有超过阈值。")
    else:
        lines.append("| 场次 | 分组 | 开始偏离的大回合 | 阵营 | 战报生命比例 | 模拟中位 |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: |")
        for case in diverged:
            item = case["divergence"]
            lines.append("| %s | %s | %d | %d | %s | %s |" % (
                case.get("name") or "", case.get("group") or "—", item["round"], item["team"],
                _number(item["report"]), _number(item["sim_median"])))
    lines.append("")
    return "\n".join(lines)
