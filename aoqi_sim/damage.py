"""伤害计算（减法模型，待验证）与战报对照。

候选模型（docs/research/2026-10-02-shenyunsiling-controlled-notes.md）：
    非暴击伤害 = 技能倍率 × (1 + 其他伤害提升 − 其他受伤减少) × (有效攻击 − 有效防御)
               × (1 + 攻方英雄技伤害提升) × (1 − 受击方英雄技受伤减少)
已确认的部分：防御按减法计入（两组独立改动斜率一致）、其他增减伤按加法合并。未确认的部分：
攻击系数与防御系数相同、取整方式、暴击（实测约为 2 倍减常数）、格挡（约减半）。
因此本模块只对「未暴击、未格挡、未免疫」的直接伤害给出预测，暴击只报告与 2 倍预测的比值。

对照方式：
- 双方面板都已知：直接预测。
- 一方未知（如服务器端配置的关卡敌人）：用该单位第一次干净事件反推其有效攻击或防御（标为
  calibrate），之后的事件用反推值预测。预测误差检验公式在不同目标/攻击者之间是否成立。
- 伤害类型（物/魔）按攻方面板中较高的超攻判断；攻方面板未知时按图鉴种族值判断，再不行就
  同时保留两种假设。
"""
import re

KINDS = {"物": ("超物攻", "超物防"), "魔": ("超魔攻", "超魔防")}
_MULT = re.compile(r"造成(\d+(?:\.\d+)?)%(?:攻击)?伤害")


def skill_multiplier(desc):
    """技能说明中第一个「造成 x% 伤害」的倍率；没有或说明里含「合计」时返回 None（不纳入对照）。"""
    text = desc or ""
    m = _MULT.search(text)
    if not m or "合计" in text:
        return None
    return float(m.group(1)) / 100


def damage(attack, defense, multiplier, damage_up=0.0, damage_taken_down=0.0):
    """其他增减伤按加法括号计算的非暴击伤害（未取整）。"""
    return multiplier * (1 + damage_up - damage_taken_down) * (attack - defense)


def attack_kind(stats):
    """按较高的超攻判断物/魔；stats 为 None 或两者相等时返回 None。"""
    if not stats:
        return None
    pa, ma = stats.get("超物攻", 0), stats.get("超魔攻", 0)
    if pa == ma:
        return None
    return "物" if pa > ma else "魔"


def clone_attack_kind(source_spec):
    """被克隆者的攻击类型：按其面板较高的超攻；没有面板时按图鉴职业十位（2 物理、3 魔法）。"""
    kind = attack_kind((source_spec or {}).get("panel"))
    if kind is not None:
        return kind
    tens = str((source_spec or {}).get("job") or "").split("-")[-1].split(",")[0][:1]
    return {"2": "物", "3": "魔"}.get(tens)


def extract_events(battle):
    """战报中的直接伤害记录：每个目标一条，伤害 = −(att_hps + att_shps)。"""
    out = []
    for a in battle.get("actions") or []:
        src = a.get("source")
        if a.get("kind") != "skill" or not src:
            continue
        for t in a.get("targets") or []:
            tn = (t.get("raw") or {}).get("tn") or {}
            if "att_hps" not in tn and "att_shps" not in tn:
                continue
            hp_damage = _sum_num(tn.get("att_hps"))
            shield_damage = _sum_num(tn.get("att_shps"))
            if ((tn.get("att_hps") not in (None, "") and hp_damage is None)
                    or (tn.get("att_shps") not in (None, "") and shield_damage is None)):
                continue
            value = -((hp_damage or 0) + (shield_damage or 0))
            capped = None
            if (hp_damage == 0 and shield_damage not in (None, 0) and _num(tn.get("ashp")) == 0):
                capped = "灵盾破碎无溢出"
            # 击杀时战报记录的是完整伤害（17 场竞技场配对：215 次击杀中 213 次记录扣血大于挨打前生命），
            # 不是剩余生命，所以不再按「击杀截断」跳过；只有灵盾破碎无溢出才是下限。
            out.append({"index": a.get("index"), "round": a.get("reported_round_number"),
                        "skill_id": a.get("skill_id"),
                        "attacker": (src.get("team_id"), src.get("fighter_id")),
                        "target": (t.get("team_id"), t.get("fighter_id")),
                        "critical": bool(t.get("critical")), "block": bool(t.get("block")),
                        "immunity": bool(t.get("immunity")), "actual": value, "capped": capped})
    return out


def _sum_num(value):
    """把逗号分隔的数值逐项相加；缺失或任一项无效时返回 None。"""
    if value is None or value == "":
        return None
    try:
        return sum(float(part.strip()) for part in str(value).split(","))
    except (TypeError, ValueError):
        return None


def _num(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def check_events(events, units, multipliers, team_rates):
    """逐条对照。

    units: {(队, 单位ID): {"stats": 四项超属性或 None, "kind": "物"/"魔"/None, "name": 名称}}
    multipliers: {技能ID: 倍率或 None}
    team_rates: {队: {"damage_up": x, "damage_taken_down": y}}（英雄技）
    返回 (行列表, 汇总)。
    """
    inferred_atk = {}   # (单位, 类型) → 反推的有效攻击
    inferred_def = {}   # (单位, 类型) → 反推的有效防御
    rows = []
    for ev in events:
        row = dict(ev)
        a_unit, t_unit = units.get(ev["attacker"]) or {}, units.get(ev["target"]) or {}
        row["attacker_name"], row["target_name"] = a_unit.get("name"), t_unit.get("name")
        m = multipliers.get(str(ev["skill_id"]))
        row["multiplier"] = m
        skip = _skip_reason(ev, m)
        if skip:
            row["status"] = "skipped"
            row["reason"] = skip
            rows.append(row)
            continue
        up = (team_rates.get(ev["attacker"][0]) or {}).get("damage_up") or 0.0
        down = (team_rates.get(ev["target"][0]) or {}).get("damage_taken_down") or 0.0
        # 英雄技的伤害提升与受伤减少是独立乘区。
        factor = m * (1 + up) * (1 - down)
        kinds = [a_unit.get("kind")] if a_unit.get("kind") else ["物", "魔"]
        row["kind_assumed"] = kinds[0] if len(kinds) == 1 else "未定"
        best = None
        for kind in kinds:
            res = _one(ev, kind, factor, a_unit, t_unit, inferred_atk, inferred_def)
            if best is None or _better(res, best):
                best = res
        row.update(best)
        rows.append(row)
    return rows, _summary(rows)


def _skip_reason(ev, m):
    if ev.get("capped") is not None:
        return "%s（只能当下限）" % ev["capped"]
    if m is None:
        return "技能倍率未知或为合计伤害"
    if ev["immunity"]:
        return "免疫"
    if ev["block"]:
        return "格挡（规则未定）"
    if ev["actual"] <= 0:
        return "伤害为 0"
    return None


def _one(ev, kind, factor, a_unit, t_unit, inferred_atk, inferred_def):
    akey, dkey = KINDS[kind]
    a_id, t_id = ev["attacker"], ev["target"]
    atk = (a_unit.get("stats") or {}).get(akey)
    if atk is None:
        atk = inferred_atk.get((a_id, kind))
    dfn = (t_unit.get("stats") or {}).get(dkey)
    if dfn is None:
        dfn = inferred_def.get((t_id, kind))
    crit = 2 if ev["critical"] else 1
    if atk is not None and dfn is not None:
        pred = crit * damage(atk, dfn, factor)
        return {"status": "critical_ratio" if ev["critical"] else "predicted", "kind": kind,
                "attack": atk, "defense": dfn, "predicted": pred,
                "ratio": ev["actual"] / pred if pred else None}
    if ev["critical"]:
        return {"status": "unknown", "kind": kind, "reason": "暴击事件不用于反推"}
    if atk is None and dfn is not None:
        inferred_atk[(a_id, kind)] = dfn + ev["actual"] / factor
        return {"status": "calibrate", "kind": kind, "defense": dfn,
                "attack": inferred_atk[(a_id, kind)], "reason": "反推攻方有效攻击"}
    if dfn is None and atk is not None:
        inferred_def[(t_id, kind)] = atk - ev["actual"] / factor
        return {"status": "calibrate", "kind": kind, "attack": atk,
                "defense": inferred_def[(t_id, kind)], "reason": "反推守方有效防御"}
    return {"status": "unknown", "kind": kind, "reason": "双方面板都未知"}


def _better(res, best):
    order = {"predicted": 0, "critical_ratio": 1, "calibrate": 2, "unknown": 3}
    if order[res["status"]] != order[best["status"]]:
        return order[res["status"]] < order[best["status"]]
    if res.get("ratio") is not None and best.get("ratio") is not None:
        return abs(res["ratio"] - 1) < abs(best["ratio"] - 1)
    return False


def _summary(rows):
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    ratios = sorted(r["ratio"] for r in rows if r["status"] == "predicted" and r.get("ratio"))
    out = {"counts": counts, "predicted": len(ratios)}
    if ratios:
        out["within_0_1pct"] = sum(1 for x in ratios if abs(x - 1) <= 0.001)
        out["within_1pct"] = sum(1 for x in ratios if abs(x - 1) <= 0.01)
        out["ratio_median"] = ratios[len(ratios) // 2]
        out["ratio_min"], out["ratio_max"] = ratios[0], ratios[-1]
    return out
