# -*- coding: utf-8 -*-
"""离线分类差异清单与面板公式差异清单（规格 D1、F 的交付物）。

用法：
    python tools/protocol_diagnostics.py --battleconfig <battleconfig SWF 路径> \
        --dictionary <图鉴 JSON 路径> --out <输出目录>

两份清单：
1. 技能分类差异：技能号、旧分类（技能号首位启发式）、官方分类（SkillDescConfigXML）、来源与兜底原因；
2. 面板公式差异：`.survey/面板公式.md` 的直译 vs `aoqi_client/panel.py`，含覆盖缺口与未确认项。

只读输入，结果写到 `--out`。缺资源或解析失败时明确报错，不静默当作官方分类已生效。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aoqi_client.extract import ExtractError, extract_skill_desc, extract_skill_execute  # noqa: E402
from aoqi_client.panel_check import (BASIC_ATTRIBUTES, DIFFERENCE_NOTES, LEDGER,  # noqa: E402
                                     isolate, official_panel)
from aoqi_client.protocol import (legacy_kind_hint, resolve_skill_kind, skill_class_name)  # noqa: E402

# 技能分类差异清单里保留的最大行数（完整清单写到 JSON）
MAX_ROWS = 500


def _read_swf(path):
    with open(path, "rb") as stream:
        return stream.read()


def load_dictionary(path):
    """图鉴 JSON：{raceId: 记录}；记录里用 norSkillNo/ultSkillNo 等字段给技能号。"""
    if not path:
        return {}
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if isinstance(data, dict) and isinstance(data.get("dictionary"), dict):
        data = data["dictionary"]
    return {str(k): v for k, v in (data or {}).items() if isinstance(v, dict)}


def skill_class_diff(table, dictionary, fields=("norSkillNo", "ultSkillNo")):
    """技能分类差异清单。

    对每只精灵的每个技能位给出：技能号、旧分类、官方分类、来源与兜底原因。
    官方表里没有该技能号时来源写「缺表兜底」；官方类别不是普攻/超杀基类时写「不冒充攻击骨架」。
    """
    rows = []
    for race_id, pet in sorted(dictionary.items()):
        for field in fields:
            raw_id = pet.get(field)
            if raw_id in (None, "", 0, "0"):
                continue
            try:
                skill_id = int(str(raw_id).split(",")[0])
            except (TypeError, ValueError):
                continue
            official = table.get(str(skill_id))
            legacy = legacy_kind_hint(skill_id)
            kind, source, conflict = resolve_skill_kind(skill_id, official, legacy)
            reason = None
            if official is None:
                reason = "官方分类表里没有该技能号，按技能号首位启发式兜底"
            elif kind is None:
                reason = "官方类别不是普攻/超杀基类，不冒充攻击骨架"
            rows.append({"race_id": int(race_id) if str(race_id).isdigit() else race_id,
                         "field": field, "skill_id": skill_id,
                         "legacy_kind": legacy,
                         "official_base_type": (official or {}).get("skillBaseType"),
                         "official_class": skill_class_name(official),
                         "official_attack_type": (official or {}).get("attackType"),
                         "official_skill_type": (official or {}).get("skillType"),
                         "official_ft": (official or {}).get("ft"),
                         "official_boss_skill": (official or {}).get("bossSkill"),
                         "resolved_kind": kind, "kind_source": source,
                         "conflict": conflict, "fallback_reason": reason})
    return rows


def classification_summary(rows, table):
    counts = {"total": len(rows), "official": 0, "missing": 0, "non_attack": 0, "conflict": 0}
    by_base = {}
    for row in rows:
        if row["official_base_type"] is None:
            counts["missing"] += 1
        else:
            counts["official"] += 1
            by_base[row["official_base_type"]] = by_base.get(row["official_base_type"], 0) + 1
        if row["official_base_type"] is not None and row["resolved_kind"] is None:
            counts["non_attack"] += 1
        if row["conflict"]:
            counts["conflict"] += 1
    counts["official_table_rows"] = len(table)
    counts["by_base_type"] = by_base
    return counts


# 面板公式差异用的一组固定输入（两个独立来源的对照，不代表游戏里的真实配装）
PANEL_CASES = (
    {"name": "L=100 手算用例", "level": 100, "growth": 1.0,
     "stats": {"生命种族": 1000, "速度种族": 1000, "超物攻种族": 1000, "超物防种族": 1000,
               "超魔攻种族": 0, "超魔防种族": 0, "物攻种族": 1000, "物防种族": 1000,
               "魔攻种族": 1000, "魔防种族": 1000},
     "gifts": {"生命": 100, "速度": 100, "超物攻": 100, "超物防": 100, "超魔攻": 0, "超魔防": 0,
               "物攻": 100, "物防": 100, "魔攻": 100, "魔防": 100},
     "equip": {"生命": 5000, "速度": 400, "超物攻": 6000, "超物防": 7000, "超魔攻": 0,
               "超魔防": 0, "物攻": 1000, "物防": 2000, "魔攻": 3000, "魔防": 4000},
     "props": {"生命": 8000, "生命率": 0.20, "速度": 300, "速度率": 0.10,
               "超物攻": 9000, "超物攻率": 0.30, "超物防": 10000, "超物防率": 0.25,
               "超魔攻": 0, "超魔攻率": 0.0, "超魔防": 0, "超魔防率": 0.0,
               "全属性率": 0.10, "强化之力": 120, "强化之力装备": 60,
               "抵抗之力": 80, "抵抗之力装备": 40}},
)


def panel_formula_report(cases=PANEL_CASES):
    """面板公式差异摘要：每个用例给出四种口径的逐字段差异与未确认项。"""
    out = {"ledger": [{"field": field, "impl_field": impl, "official_formula": formula}
                      for field, impl, formula in LEDGER],
           "uncovered_fields": list(BASIC_ATTRIBUTES),
           "difference_notes": dict(DIFFERENCE_NOTES),
           "cases": []}
    for case in cases:
        variants = isolate(case)
        out["cases"].append({
            "case": case["name"],
            "official_shorthand": official_panel(case["level"], case["growth"], case["stats"],
                                                 case["gifts"], case["equip"], case["props"],
                                                 source="constants", variants={"all_rate": True}),
            "official_bytecode": official_panel(case["level"], case["growth"], case["stats"],
                                                case["gifts"], case["equip"], case["props"],
                                                variants={"all_rate": True}),
            "variants": {name: {"formula_differences": item["formula_differences"],
                                "rounding_only": item["rounding_only"],
                                "uncovered": item["uncovered"],
                                "rows": item["rows"]}
                         for name, item in variants.items()},
        })
    out["unconfirmed"] = [
        "客户端字节码里没有显式 floor（convert_d 之后没有取整指令），取整方式未确认",
        "面板展示口径与服务端战斗口径是否一致无证据（客户端只用于展示）",
        "`.survey/面板公式.md` 的速查表把个体系数写成 0.18、超攻 L 项写成 20，"
        "与同一文件的逐块指令序列（系数×3、pushbyte 30）矛盾；实现用的是速查表口径",
    ]
    return out


def render_text(classification, panel, table_size):
    lines = ["协议诊断离线清单（只读官方缓存生成）", ""]
    lines.append("一、技能分类差异（官方 SkillDescConfigXML，共 %d 行）" % table_size)
    lines.append("技能号 | 旧分类 | 官方类别 | 官方分类 | 最终类别 | 来源 | 兜底原因")
    for row in classification[:MAX_ROWS]:
        lines.append("%s | %s | %s | %s | %s | %s | %s" % (
            row["skill_id"], row["legacy_kind"] or "—", row["official_base_type"] or "—",
            row["official_class"] or "—", row["resolved_kind"] or "—", row["kind_source"],
            row["fallback_reason"] or "—"))
    if len(classification) > MAX_ROWS:
        lines.append("…… 其余 %d 行见 JSON" % (len(classification) - MAX_ROWS))
    lines.append("")
    lines.append("二、面板公式差异（`.survey/面板公式.md` 直译 vs aoqi_client/panel.py）")
    for case in panel["cases"]:
        lines.append("用例：%s" % case["case"])
        for name, item in case["variants"].items():
            lines.append("  %s：公式级差异 %s；覆盖缺口 %s" % (
                name, item["formula_differences"] or "无", item["uncovered"] or "无"))
        lines.append("  逐字段：")
        for row in case["variants"]["速查表简写 + 全属性率"]["rows"]:
            lines.append("    %s：官方 %r（取整 %r） / 实现 %r → %s（%s）" % (
                row["field"], row["official"], row["official_floor"], row["impl"],
                row["difference"], DIFFERENCE_NOTES[row["difference"]]))
    lines.append("")
    lines.append("未确认项：")
    lines.extend("  - %s" % item for item in panel["unconfirmed"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="离线协议诊断清单（技能分类 + 面板公式）")
    parser.add_argument("--battleconfig", required=True, help="battleconfig SWF 路径（只读）")
    parser.add_argument("--dictionary", help="图鉴 JSON 路径（可选，用于技能号归属清单）")
    parser.add_argument("--out", required=True, help="输出目录")
    args = parser.parse_args()

    data = _read_swf(args.battleconfig)
    try:
        table = extract_skill_desc(data)
    except ExtractError as e:
        raise SystemExit("官方技能分类表提取失败：%s" % e)
    try:
        execute = extract_skill_execute(data)
    except ExtractError as e:
        execute = None
        print("警告：技能执行返回码表未提取（%s）" % e)
    dictionary = load_dictionary(args.dictionary)
    rows = skill_class_diff(table, dictionary)
    summary = classification_summary(rows, table)
    panel = panel_formula_report()

    os.makedirs(args.out, exist_ok=True)
    class_json = os.path.join(args.out, "skill-classification.json")
    class_md = os.path.join(args.out, "skill-classification.md")
    panel_json = os.path.join(args.out, "panel-formula-diff.json")
    panel_md = os.path.join(args.out, "panel-formula-diff.md")
    with open(class_json, "w", encoding="utf-8") as stream:
        json.dump({"summary": summary, "rows": rows,
                   "source": {"file": os.path.abspath(args.battleconfig),
                              "skill_class_rows": len(table),
                              "skill_execute_rows": len(execute or {})}},
                  stream, ensure_ascii=False, indent=2)
    with open(class_md, "w", encoding="utf-8") as stream:
        stream.write(render_text(rows, panel, len(table)))
    with open(panel_json, "w", encoding="utf-8") as stream:
        json.dump(panel, stream, ensure_ascii=False, indent=2)
    with open(panel_md, "w", encoding="utf-8") as stream:
        stream.write("".join("    " + line + "\n" if line.startswith("    ") else line + "\n"
                             for line in render_text(rows, panel, len(table)).splitlines()))
    print("技能分类行数 %d（官方表 %d 行）：%s" % (len(rows), len(table), class_json))
    print("面板公式差异用例 %d 组：%s" % (len(panel["cases"]), panel_json))
    print("分类摘要：%s" % json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
