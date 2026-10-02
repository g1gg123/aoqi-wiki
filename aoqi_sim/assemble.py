"""自动装配：按技能描述与 raceId 给单位挂上词条插件和专属处理器，并列出未建模的子句与词条。"""
import re

from .skills import entry_refs, parse_param, split_clauses

_HITS = re.compile(r"\[免疫\]（持续(\d+)次受击）")


def _attach(unit, item):
    if item not in unit["plugins"]:
        unit["plugins"].append(item)


def assemble_unit(unit, legend_desc, entry_ids, handler_races):
    unit.setdefault("plugins", [])
    unit.setdefault("handlers", [])
    clauses, entries = [], []
    for kind, label in (("normal", "普攻"), ("ultimate", "超杀")):
        clauses += ["%s：%s" % (label, c) for c in unit["skills"][kind].get("clauses") or []]
    handled = unit.get("race_id") in handler_races
    if handled:
        unit["handlers"] = ["handler:%d" % unit["race_id"]]
    for clause in split_clauses(legend_desc):
        if not clause.startswith("拥有"):
            if not handled:
                clauses.append("天命：" + clause)
            continue
        if "免疫气势降低" in clause and "词条:免疫气势降低" in entry_ids:
            _attach(unit, "词条:免疫气势降低")
        for name, arg in entry_refs(clause):
            pid = "词条:" + name
            if pid not in entry_ids:
                entries.append(name)
                continue
            if name == "免疫":
                m = _HITS.search(clause)
                if m is None:
                    entries.append(name)
                    continue
                _attach(unit, {"id": pid, "params": {"hits": int(m.group(1))}})
            elif arg is not None:
                value = parse_param(arg)
                if value is None:
                    entries.append("%s·%s" % (name, arg))
                    continue
                _attach(unit, {"id": pid, "params": {"value": value}})
            else:
                _attach(unit, pid)
    return {"clauses": clauses, "entries": entries}
