"""灵初本体精灵的自动装配状态与未建模排行（不读取文件或访问网络）。"""
import re

from .assemble import UNMODELED_ENTRIES, assemble_unit
from .assemble import sibling_handler_race
from .carry_runtime import almighty_item_support
from .psychic_runtime import psychic_gaps
from .skills import parse_skill


def clause_pattern(clause):
    """去掉技能前缀、词条参数与数字，保留子句的短句型。"""
    text = re.sub(r"^(普攻：|超杀：|天命：)", "", clause, count=1)
    text = re.sub(r"\[[^\]]+\]", "[E]", text)
    text = re.sub(r"\d+(\.\d+)?%?", "N", text)
    text = re.sub(r"（[^）]*）", "", text)
    return re.split(r"[，,]", text, maxsplit=1)[0][:14].strip()


def _almighty_of(race, almighty, group_of):
    """该灵初本体在 AlmightyConfigXML 里的记录（本体优先，其次归到本体的皮肤记录）。"""
    if not almighty:
        return None, None
    for key in (race, str(race)):
        meta = almighty.get(key)
        if isinstance(meta, dict):
            return key, meta
    for key, meta in almighty.items():
        try:
            candidate = int(key)
        except (TypeError, ValueError):
            continue
        if group_of.get(candidate) == race and isinstance(meta, dict):
            return key, meta
    return None, None


def spirit_status(spirit, entry_ids, handler_races, group_of, texts_of=None, audit_handlers=False,
                  almighty=None, sources=None):
    """用匹配的实战 raceId 装配，保留本体信息与未建模内容。

    audit_handlers：把处理器单位里既没被处理器覆盖、也没被翻译的可执行天命子句收进
    `handler_unaudited`（只列出，不计入建模状态）。almighty：AlmightyConfigXML 表，给出时把龙尊
    专属技能的支持情况收进 `almighty`（同样单独一栏统计）。sources：官方资源装配结果，给出时一并
    装配通灵技与通灵形态技能（普通形态技能的普攻/超杀子句，第 2 批 A）。
    """
    race = int(spirit["race_id"])
    matches = [r for r in handler_races if r == race or group_of.get(r) == race]
    handler = min(matches) if matches else None
    handler_reason = None
    if handler is None and texts_of is not None:
        base = group_of.get(race, race)
        handler = sibling_handler_race(race, base, handler_races, texts_of,
                                       lambda candidate: group_of.get(candidate, candidate))
        if handler is not None:
            handler_reason = "同本体技能原文一致"
    descriptions = {s["category"]: s.get("desc") or "" for s in spirit.get("skills") or []}
    unit = {"uid": "0:%d" % race, "race_id": handler if handler is not None else race,
            "skills": {"normal": parse_skill(descriptions.get("普通技", "")),
                       "ultimate": parse_skill(descriptions.get("超杀技", ""))}}
    psychic_notes = None
    if sources is not None:
        # 通灵形态技能的普攻/超杀子句也要装配（assemble_unit 读 unit["psychic"]["form"]）
        pet = (sources.get("dictionary") or {}).get(str(race)) or {}
        if isinstance(pet, dict) and pet.get("psychicsSkillNo") not in (None, "", 0, "0"):
            from .inputs import _attach_psychic
            unit["race_id"] = race
            psychic_notes = _attach_psychic(sources, unit, pet)
    audit = [] if audit_handlers else None
    unmodeled = assemble_unit(unit, descriptions.get("神运技", ""), entry_ids, handler_races,
                              audit_handlers=audit)
    if psychic_notes is not None:
        unmodeled["clauses"].extend(psychic_notes)
    elif descriptions.get("通灵技"):               # 通灵技由通用通灵管理器负责，列出解析不了或未实现的规则
        unmodeled["clauses"].extend(psychic_gaps(descriptions["通灵技"])[1])
    plugins = unit["plugins"]
    if not unmodeled["clauses"] and not unmodeled["entries"]:
        state = "已覆盖"
    elif handler is not None or any((p if isinstance(p, str) else p["id"]) != "词条:灵初被动"
                                    for p in plugins):
        state = "部分"
    else:
        state = "未建模"
    result = {"race_id": race, "name": spirit.get("name", ""), "quality": spirit.get("quality", ""),
              "handler_race_id": handler, "plugins": plugins, "clauses": unmodeled["clauses"],
              "entries": unmodeled["entries"], "state": state}
    if handler_reason:
        result["handler_reason"] = handler_reason
    if audit_handlers:
        result["handler_unaudited"] = list(audit or ())
    almighty_race, meta = _almighty_of(race, almighty, group_of)
    if meta is not None:
        item = almighty_item_support(meta)
        item["race_id"] = almighty_race
        result["almighty"] = item
    return result


def _audited_clauses(spirits):
    """处理器覆盖未审计清单：只列有未审计子句的处理器单位。"""
    rows = []
    for spirit in spirits:
        clauses = spirit.get("handler_unaudited") or []
        if not clauses:
            continue
        rows.append({"race_id": spirit["race_id"], "name": spirit["name"],
                     "handler_race_id": spirit["handler_race_id"], "clauses": list(clauses)})
    return rows


def _almighty_rows(spirits):
    """龙尊专属技能单独一栏：每条 Almighty 记录逐句给出支持状态。"""
    return [{"race_id": spirit["race_id"], "name": spirit["name"],
             "almighty_race_id": spirit["almighty"]["race_id"],
             "items": [dict(item) for item in spirit["almighty"]["items"]]}
            for spirit in spirits if spirit.get("almighty")]


def lingchu_status(lingchu, entry_ids, handler_races, group_of, almighty=None, sources=None):
    """逐只装配并统计未建模句型、词条涉及的精灵数。

    额外给出两栏（不改「已覆盖/部分/未建模」的统计口径）：
    `handler_unaudited`（处理器覆盖未审计）与 `almighty`（龙尊专属技能支持情况）。
    sources（官方资源装配结果）给出时一并装配通灵形态技能的子句（第 2 批 A）。
    """
    texts_by_race = {}
    for spirit in lingchu.get("spirits") or []:
        descriptions = {item.get("category"): item.get("desc") or ""
                       for item in spirit.get("skills") or [] if isinstance(item, dict)}
        texts = (descriptions.get("神运技"), descriptions.get("普通技"), descriptions.get("超杀技"))
        try:
            race = int(spirit["race_id"])
        except (KeyError, TypeError, ValueError):
            continue
        texts_by_race[race] = texts if all(isinstance(text, str) and text for text in texts) else None

    spirits = sorted((spirit_status(s, entry_ids, handler_races, group_of, texts_by_race.get,
                                   audit_handlers=True, almighty=almighty, sources=sources)
                      for s in lingchu.get("spirits") or []), key=lambda s: s["race_id"])
    states = {"已覆盖": 0, "部分": 0, "未建模": 0}
    patterns, entries = {}, {}
    for spirit in spirits:
        states[spirit["state"]] += 1
        seen = set()
        for clause in spirit["clauses"]:
            pattern = clause_pattern(clause)
            item = patterns.setdefault(pattern, {"pattern": pattern, "spirits": 0, "clauses": 0,
                                                 "example": clause})
            item["clauses"] += 1
            if pattern not in seen:
                item["spirits"] += 1
                seen.add(pattern)
        for name in set(spirit["entries"]):
            item = entries.setdefault(name, {"name": name, "spirits": 0})
            item["spirits"] += 1
    for item in entries.values():
        reason = UNMODELED_ENTRIES.get(item["name"])
        if reason:
            item["reason"] = reason
    report = {"count": len(spirits), "states": states, "spirits": spirits,
              "clause_patterns": sorted(patterns.values(), key=lambda x: (-x["spirits"], -x["clauses"], x["pattern"])),
              "entries": sorted(entries.values(), key=lambda x: (-x["spirits"], x["name"]))}
    audited = _audited_clauses(spirits)
    if audited:
        report["handler_unaudited"] = audited
    almighty_rows = _almighty_rows(spirits)
    if almighty_rows:
        report["almighty"] = almighty_rows
    return report


def _audited_text(report):
    """处理器覆盖未审计一栏的文本（只列出，不改总体建模状态）。"""
    lines = ["", "处理器覆盖未审计（只列出，不计入「已覆盖/部分/未建模」）"]
    for row in report.get("handler_unaudited") or []:
        lines.append("race%d %s（处理器 race%s）：%d 句"
                     % (row["race_id"], row["name"], row["handler_race_id"], len(row["clauses"])))
        lines += ["  未审计：" + clause for clause in row["clauses"]]
    return lines


def _almighty_text(report):
    """龙尊专属技能一栏的文本（单独统计，不改总体建模状态）。"""
    rows = report.get("almighty") or []
    if not rows:
        return []
    lines = ["", "龙尊专属技能（单独统计，不改总体建模状态）"]
    totals = {}
    for row in rows:
        parts = []
        for item in row["items"]:
            state = "已覆盖" if item["supported"] else "未覆盖"
            totals.setdefault(item["label"], {}).setdefault(state, 0)
            totals[item["label"]][state] += 1
            parts.append("%s %s%s" % (item["label"], state,
                                      "" if item["supported"] else "（%s）" % item["reason"]))
        lines.append("race%d %s（Almighty #%s）：%s"
                     % (row["race_id"], row["name"], row["almighty_race_id"], "；".join(parts)))
    for label in ("超级英雄技", "召唤技", "通灵技", "龙形态配置"):
        counts = totals.get(label) or {}
        lines.append("汇总：%s 已覆盖 %d 只、未覆盖 %d 只"
                     % (label, counts.get("已覆盖", 0), counts.get("未覆盖", 0)))
    return lines


def status_text(report):
    """生成中文状态清单，句型排行仅展示前 40 项。"""
    states = report["states"]
    lines = ["总数：%d；已覆盖：%d；部分：%d；未建模：%d" % (
        report["count"], states["已覆盖"], states["部分"], states["未建模"]),
        "", "未建模子句句型（前 40）"]
    for item in report["clause_patterns"][:40]:
        lines.append("%d %d %s ｜ %s" % (item["spirits"], item["clauses"], item["pattern"], item["example"]))
    lines += ["", "未建模词条"]
    for item in report["entries"]:
        reason = item.get("reason")
        suffix = "（未建模原因：%s）" % reason if reason else ""
        lines.append("%d %s%s" % (item["spirits"], item["name"], suffix))
    lines += _audited_text(report)
    lines += _almighty_text(report)
    lines += ["", "逐只建模状态"]
    for spirit in report["spirits"]:
        handler = spirit["handler_race_id"]
        handler_text = ("（处理器（同本体原文一致：%s））" % handler
                        if spirit.get("handler_reason") == "同本体技能原文一致"
                        else "（处理器 race%d）" % handler if handler is not None else "")
        lines.append("race%d %s [%s]%s" % (spirit["race_id"], spirit["name"], spirit["state"],
                                          handler_text))
        lines += ["  子句：" + x for x in spirit["clauses"]] + ["  词条：" + x for x in spirit["entries"]]
    return "\n".join(lines) + "\n"

