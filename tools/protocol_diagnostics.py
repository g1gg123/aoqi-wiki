# -*- coding: utf-8 -*-
"""离线分类差异清单、技能归属索引、面板公式差异清单与配置快照（规格 A/B/C/E 的交付物）。

用法：
    python tools/protocol_diagnostics.py --battleconfig <battleconfig SWF 路径> \
        --dictionary <图鉴 JSON 路径> --out <输出目录> [--snapshot <快照 JSON 路径>]

产物：
1. 技能分类差异：技能号、旧分类（技能号首位启发式）、官方分类（SkillDescConfigXML）、来源与兜底原因，
   以及技能归属（候选 raceId、是否在图鉴、依据、是否多个图鉴关联）；
2. 技能归属索引（`skill-ownership-index.json`）：技能号、原分类、候选 raceId、依据、执行者/借用来源；
3. 面板公式差异：`.survey/面板公式.md` 的直译 vs `aoqi_client/panel.py`，含覆盖缺口与未确认项；
4. 可选 `--snapshot`：本项目实际消费的两张表的配置快照（配合 `tools/config_diff.py diff` 使用）。

只读输入，结果写到 `--out`。缺资源或解析失败时明确报错，不静默当作官方分类已生效。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aoqi_client import snapshot as snapshot_mod  # noqa: E402
from aoqi_client.extract import ExtractError, extract_skill_desc, extract_skill_execute  # noqa: E402
from aoqi_client.panel_check import (BASIC_ATTRIBUTES, DIFFERENCE_NOTES, LEDGER,  # noqa: E402
                                     isolate, official_panel)
from aoqi_client.protocol import (AUTO_CHESS_NOTE, dictionary_skill_index, legacy_kind_hint,  # noqa: E402
                                  resolve_skill_kind, skill_class_name, skill_ownership,
                                  skill_ownership_index)

# 技能分类差异清单里保留的最大行数（完整清单写到 JSON）
MAX_ROWS = 500
# 技能快照里的表名（与 tools/config_diff.py 的 snapshot 子命令一致）
SNAPSHOT_TABLES = ("SkillDescConfigXML", "SkillExecuteXML")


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


def skill_class_diff(table, dictionary, fields=("norSkillNo", "ultSkillNo"), index=None):
    """技能分类差异清单（含技能归属）。

    对每只精灵的每个技能位给出：技能号、旧分类、官方分类、来源与兜底原因，以及归属信息
    （候选 raceId、是否在图鉴、依据、是否多个图鉴关联）。归属只说明编号属于谁，
    **不证明技能可用或触发条件**；执行者种族不是归属证据（这里没有执行者上下文）。
    `index` 可传入 `protocol.dictionary_skill_index` 的结果，避免逐行重扫图鉴。
    """
    index = index if index is not None else dictionary_skill_index(dictionary)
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
            owner = skill_ownership(skill_id, table, dictionary,
                                    associations=index.get(str(skill_id)) or [])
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
                         "conflict": conflict, "fallback_reason": reason,
                         "candidate_race_id": owner["candidate_race_id"],
                         "candidates": owner["candidates"], "owned": owner["owned"],
                         "ownership_source": owner["source"], "ownership_basis": owner["basis"],
                         "associations": owner["associations"], "ambiguous_owner": owner["ambiguous"],
                         "executor_race": owner["executor_race"]})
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


def render_text(classification, panel, table_size, ownership_rows=None):
    lines = ["协议诊断离线清单（只读官方缓存生成）", ""]
    lines.append("一、技能分类差异（官方 SkillDescConfigXML，共 %d 行）" % table_size)
    lines.append("技能号 | 旧分类 | 官方类别 | 官方分类 | 最终类别 | 来源 | 兜底原因 | 归属候选 | 归属依据")
    for row in classification[:MAX_ROWS]:
        lines.append("%s | %s | %s | %s | %s | %s | %s | %s | %s" % (
            row["skill_id"], row["legacy_kind"] or "—", row["official_base_type"] or "—",
            row["official_class"] or "—", row["resolved_kind"] or "—", row["kind_source"],
            row["fallback_reason"] or "—",
            ("多个：%s" % "、".join(map(str, row["candidates"]))) if row["ambiguous_owner"]
            else (row["candidate_race_id"] if row["candidate_race_id"] is not None else "—"),
            row["ownership_basis"] or "—"))
    if len(classification) > MAX_ROWS:
        lines.append("…… 其余 %d 行见 JSON" % (len(classification) - MAX_ROWS))
    if ownership_rows:
        ambiguous = [r for r in ownership_rows if r["ambiguous"]]
        lines.append("")
        lines.append("二、技能归属索引（图鉴技能位共 %d 个技能号；同一技能号多个关联 %d 个）"
                     % (len(ownership_rows), len(ambiguous)))
        for row in ownership_rows[:MAX_ROWS]:
            if not row["ambiguous"] and row["candidate_race_id"] is not None:
                continue
            lines.append("%s | %s | 候选 %s | %s | %s" % (
                row["skill_id"], row["kind"] or "未确定",
                "、".join(map(str, row["candidates"])) or "无",
                row["source"] or "无依据", row["note"] or "—"))
        lines.append("自走棋：%s" % AUTO_CHESS_NOTE)
    lines.append("")
    lines.append("三、面板公式差异（`.survey/面板公式.md` 直译 vs aoqi_client/panel.py）")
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
    parser = argparse.ArgumentParser(description="离线协议诊断清单（技能分类/归属索引 + 面板公式）")
    parser.add_argument("--battleconfig", required=True, help="battleconfig SWF 路径（只读）")
    parser.add_argument("--dictionary", help="图鉴 JSON 路径（可选，用于技能号归属清单）")
    parser.add_argument("--out", required=True, help="输出目录")
    parser.add_argument("--snapshot", help="可选：把 SkillDescConfigXML/SkillExecuteXML 写成配置快照 JSON")
    parser.add_argument("--snapshot-all-tables", action="store_true",
                        help="快照额外收录 EntryConfigXML 与 BufferDescConfigXML")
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
    index = dictionary_skill_index(dictionary)
    rows = skill_class_diff(table, dictionary, index=index)
    summary = classification_summary(rows, table)
    ownership_rows = skill_ownership_index(table, dictionary) if dictionary else []
    panel = panel_formula_report()

    os.makedirs(args.out, exist_ok=True)
    class_json = os.path.join(args.out, "skill-classification.json")
    class_md = os.path.join(args.out, "skill-classification.md")
    panel_json = os.path.join(args.out, "panel-formula-diff.json")
    panel_md = os.path.join(args.out, "panel-formula-diff.md")
    ownership_json = os.path.join(args.out, "skill-ownership-index.json")
    with open(class_json, "w", encoding="utf-8") as stream:
        json.dump({"summary": summary, "rows": rows,
                   "source": {"file": os.path.abspath(args.battleconfig),
                              "skill_class_rows": len(table),
                              "skill_execute_rows": len(execute or {})}},
                  stream, ensure_ascii=False, indent=2)
    with open(class_md, "w", encoding="utf-8") as stream:
        stream.write(render_text(rows, panel, len(table), ownership_rows))
    with open(ownership_json, "w", encoding="utf-8") as stream:
        json.dump({"summary": {"total": len(ownership_rows),
                               "ambiguous": sum(1 for r in ownership_rows if r["ambiguous"]),
                               "owned": sum(1 for r in ownership_rows if r["owned"])},
                   "context_note": AUTO_CHESS_NOTE, "rows": ownership_rows},
                  stream, ensure_ascii=False, indent=2)
    with open(panel_json, "w", encoding="utf-8") as stream:
        json.dump(panel, stream, ensure_ascii=False, indent=2)
    with open(panel_md, "w", encoding="utf-8") as stream:
        stream.write("".join("    " + line + "\n" if line.startswith("    ") else line + "\n"
                             for line in render_text(rows, panel, len(table), ownership_rows).splitlines()))
    if args.snapshot:
        from tools.config_diff import build_snapshot_from_swf
        snap = build_snapshot_from_swf(args.battleconfig, "protocol_diagnostics",
                                       args.snapshot_all_tables)
        with open(args.snapshot, "w", encoding="utf-8") as stream:
            json.dump(snap, stream, ensure_ascii=False, indent=1, sort_keys=True)
        print("配置快照：%s" % args.snapshot)
    print("技能分类行数 %d（官方表 %d 行）：%s" % (len(rows), len(table), class_json))
    print("技能归属索引 %d 个技能号（多关联 %d）：%s" % (
        len(ownership_rows), sum(1 for r in ownership_rows if r["ambiguous"]), ownership_json))
    print("面板公式差异用例 %d 组：%s" % (len(panel["cases"]), panel_json))
    print("分类摘要：%s" % json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
