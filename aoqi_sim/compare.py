"""对照模式：把战报判定注入引擎，再逐条比较模拟与战报，找出第一处差异。

受检项（checked_fields）：出手者、技能、每次出手的全部直接伤害目标与数值，按记录顺序逐项比较。
尚未比较（unchecked_fields）：大回合号与本方回合序号、气势、护盾、死亡、状态与增益，以及没有伤害字段的目标记录。
"""
from .model import uid_of

CHECKED_FIELDS = ["出手者", "技能", "全部直接伤害目标（按记录顺序）", "全部直接伤害数值"]
UNCHECKED_FIELDS = ["大回合号与本方回合序号", "气势", "护盾状态", "死亡", "状态与增益", "没有伤害字段的目标记录"]


def _total(v):
    """战报伤害字段：单个数值，或多段伤害的逗号分隔列表（如 "0,0,-410313,-423982"），取合计。"""
    return sum(float(x) for x in str(v).split(",") if x.strip()) if v not in (None, "") else 0.0


def report_actions(battle):
    """战报中的精灵出手（不含虚拟代表事件）及其直接伤害（att_hps + att_shps）。"""
    out = []
    for a in battle.get("actions") or []:
        src = a.get("source")
        if a.get("kind") != "skill" or not src:
            continue
        hits = []
        for t in a.get("targets") or []:
            tn = (t.get("raw") or {}).get("tn") or {}
            if "att_hps" not in tn and "att_shps" not in tn:
                continue
            value = -(_total(tn.get("att_hps")) + _total(tn.get("att_shps")))
            hits.append({"target": uid_of(t["team_id"], t["fighter_id"]), "value": int(round(value)),
                         "critical": bool(t.get("critical")), "block": bool(t.get("block"))})
        out.append({"index": a.get("index"), "actor": uid_of(src["team_id"], src["fighter_id"]),
                    "skill_id": a.get("skill_id"), "round": a.get("reported_round_number"),
                    "turn": a.get("reported_player_round_number"), "from_queue": bool(a.get("from_normal_queue")),
                    "hits": hits})
    return out


def injected_judgements(battle):
    out, counts = {}, {}
    for act in report_actions(battle):
        for h in act["hits"]:
            key = (act["actor"], h["target"])
            counts[key] = counts.get(key, 0) + 1
            out[key + (counts[key],)] = {"critical": h["critical"], "block": h["block"]}
    return out


def regular_sequence(battle):
    """全部常规出手（战报 fbs 为 true）的（大回合、本方回合序号、阵营、出手者）。

    pr 是每方累计回合序号，不是双方共用的小回合；额外出手不计入。
    """
    return [(a["round"], a["turn"], int(a["actor"].split(":")[0]), a["actor"])
            for a in report_actions(battle) if a["from_queue"]]


def _sim_actions(log):
    """模拟日志 → 出手列表。end 为这次出手的最后一条日志序号（下一次出手之前），用于判断差异前是否已有「不支持」。"""
    out, cur = [], None
    for e in log:
        if e["type"] == "出手":
            if cur is not None:
                cur["end"] = e["seq"] - 1
            cur = {"seq": e["seq"], "end": e["seq"], "actor": e["actor"], "skill_id": e["skill_id"], "hits": []}
            out.append(cur)
        elif (e["type"] == "伤害" and cur is not None and e["actor"] == cur["actor"]
              and e["source"] == "技能 %s" % cur["skill_id"]):
            cur["hits"].append({"target": e["target"], "value": e["value"], "seq": e["seq"]})
    if cur is not None and log:
        cur["end"] = log[-1]["seq"]
    return out


def compare(result, battle):
    sim, real = _sim_actions(result["log"]), report_actions(battle)
    unsupported = [e for e in result["log"] if e["type"] == "不支持"]
    first = None
    for i in range(min(len(sim), len(real))):
        s, r = sim[i], real[i]
        diff = None
        if s["actor"] != r["actor"]:
            diff = ("规则偏差", "出手者不同")
        elif s["skill_id"] != r["skill_id"]:
            diff = ("规则偏差", "技能不同")
        elif [h["target"] for h in s["hits"]] != [h["target"] for h in r["hits"]]:
            diff = ("规则偏差", "目标不同")
        elif any(a["value"] != b["value"] for a, b in zip(s["hits"], r["hits"])):
            diff = ("数值偏差", "伤害不同")
        if diff:
            first = {"action": i + 1, "category": diff[0], "detail": diff[1], "simulated": s, "reported": r}
            break
    if first is None and len(sim) != len(real):
        i = min(len(sim), len(real))
        first = {"action": i + 1, "category": "规则偏差",
                 "detail": "出手次数不同（模拟 %d，战报 %d）" % (len(sim), len(real)),
                 "simulated": sim[i] if i < len(sim) else None, "reported": real[i] if i < len(real) else None}
    if first is not None:
        limit = first["simulated"]["end"] if first["simulated"] else float("inf")
        before = [u for u in unsupported if u["seq"] <= limit]
        if before:
            first["detail"] = "%s；此前已有未实现的机制：%s" % (first["detail"], before[0]["message"])
            first["category"] = "不支持"
    return {"status": "equal_observations" if first is None else "diverged", "first_difference": first,
            "simulated_actions": len(sim), "reported_actions": len(real),
            "first_unsupported": unsupported[0] if unsupported else None,
            "checked_fields": list(CHECKED_FIELDS), "unchecked_fields": list(UNCHECKED_FIELDS)}
