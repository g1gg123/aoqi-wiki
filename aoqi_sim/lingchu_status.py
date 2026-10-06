"""灵初本体精灵的自动装配状态与未建模排行（不读取文件或访问网络）。"""
import re

from .assemble import UNMODELED_ENTRIES, assemble_unit
from .assemble import sibling_handler_race
from .psychic_runtime import psychic_gaps
from .skills import parse_skill


def clause_pattern(clause):
    """去掉技能前缀、词条参数与数字，保留子句的短句型。"""
    text = re.sub(r"^(普攻：|超杀：|天命：)", "", clause, count=1)
    text = re.sub(r"\[[^\]]+\]", "[E]", text)
    text = re.sub(r"\d+(\.\d+)?%?", "N", text)
    text = re.sub(r"（[^）]*）", "", text)
    return re.split(r"[，,]", text, maxsplit=1)[0][:14].strip()


def spirit_status(spirit, entry_ids, handler_races, group_of, texts_of=None):
    """用匹配的实战 raceId 装配，保留本体信息与未建模内容。"""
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
    unit = {"race_id": handler if handler is not None else race,
            "skills": {"normal": parse_skill(descriptions.get("普通技", "")),
                       "ultimate": parse_skill(descriptions.get("超杀技", ""))}}
    unmodeled = assemble_unit(unit, descriptions.get("神运技", ""), entry_ids, handler_races)
    if descriptions.get("通灵技"):                 # 通灵技由通用通灵管理器负责，列出解析不了或未实现的规则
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
    return result


def lingchu_status(lingchu, entry_ids, handler_races, group_of):
    """逐只装配并统计未建模句型、词条涉及的精灵数。"""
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

    spirits = sorted((spirit_status(s, entry_ids, handler_races, group_of, texts_by_race.get)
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
    return {"count": len(spirits), "states": states, "spirits": spirits,
            "clause_patterns": sorted(patterns.values(), key=lambda x: (-x["spirits"], -x["clauses"], x["pattern"])),
            "entries": sorted(entries.values(), key=lambda x: (-x["spirits"], x["name"]))}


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
