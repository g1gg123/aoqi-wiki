"""自动装配：按技能描述、raceId 与养成编码给单位挂上词条插件、专属处理器、养成插件和子句翻译插件，
并列出未建模的子句与词条。"""
import re

from .clauses import translate_partial
from .skills import PARAM_SCALE, entry_refs, parse_param, split_clauses

_HITS = re.compile(r"\[免疫\]（持续(\d+)次受击）")
_DRAGON = "[龙尊觉醒]"


def _attach(unit, item):
    if item not in unit["plugins"]:
        unit["plugins"].append(item)


def assemble_unit(unit, legend_desc, entry_ids, handler_races, progression_items_list=()):
    """天命技 + 词条库 + 养成插件清单 → 就地挂插件、处理器与标签，返回未建模的子句与词条。

    progression_items_list 是调用方按背包星神/星灵/元魂编码查好的插件项（字符串或
    {"id", "params"}，只含已建模的），重复项只挂一次。
    """
    unit.setdefault("plugins", [])
    unit.setdefault("handlers", [])
    unit.setdefault("tags", [])
    if _DRAGON in (legend_desc or "") and "龙尊" not in unit["tags"]:
        unit["tags"].append("龙尊")
    for item in progression_items_list:
        _attach(unit, item)
    clauses, entries, translated = [], [], []
    handled = unit.get("race_id") in handler_races
    if handled:
        unit["handlers"] = ["handler:%d" % unit["race_id"]]

    def take(label, source, n, clause):
        """能翻译的子句挂内联插件；有专属处理器的单位不翻译（处理器可能已实现同一句，避免重复生效）。"""
        if not handled:
            pid = "子句:%s:%s:%d" % (unit.get("race_id"), source, n)
            plugin, rest = translate_partial(clause, source, pid)
            if plugin is not None:
                translated.append({"id": pid, "plugin": plugin})
                clauses.extend("%s：%s（部分未翻译）" % (label, x) for x in rest)
                return
        clauses.append("%s：%s" % (label, clause))

    for kind, label in (("normal", "普攻"), ("ultimate", "超杀")):
        for n, c in enumerate(unit["skills"][kind].get("clauses") or [], 1):
            take(label, kind, n, c)
    for entry in (unit.get("skill_book") or {}).values():
        for n, clause in enumerate(entry.get("clauses") or [], 1):
            if not handled:
                pid = "子句:%s:%s:%d" % (unit.get("race_id"), entry["id"], n)
                plugin, rest = translate_partial(clause, entry.get("kind_hint") or "normal", pid,
                                                 skill_id=entry["id"])
                if plugin is not None:
                    translated.append({"id": pid, "plugin": plugin})
                    clauses.extend("技能%s：%s（部分未翻译）" % (entry["id"], x) for x in rest)
                    continue
            clauses.append("技能%s：%s" % (entry["id"], clause))
    for n, clause in enumerate(split_clauses(legend_desc), 1):
        if not clause.startswith("拥有"):
            if not handled:
                take("天命", "legend", n, clause)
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
                _attach(unit, {"id": pid, "params": {"value": value * PARAM_SCALE.get(name, 1)}})
            else:
                _attach(unit, pid)
    for item in translated:                      # 子句插件排在词条插件之后，同一时机先结算常驻词条
        _attach(unit, item)
    return {"clauses": clauses, "entries": entries}
