# -*- coding: utf-8 -*-
"""从原始战报 `br` 重新映射检查结果（重跑回归前的一步）。

为什么需要它：`output/battle/*/battle-inspection.json` 是当时代码的映射产物，字段名与规范化
结果会随协议实现变化。回归应该用**每场战报自己的原始 `br`** 重新映射，避免旧固定产物掩盖差异。

用法：
    python tools/remap_inspections.py --cases <用例 JSON> --out <输出目录> [--cases-out <新用例 JSON>]
                                      [--skill-execute <battleconfig.swf>]

用例 JSON 为 `[{"name", "input", "inspection", "battle"}, …]`（与 `tools/trial_regress_cases.py`
的 CASES 同构）。原始战报只读，本工具不改它们，结果与新的用例清单都写到 `--out`。
`--skill-execute` 可选：传 battleconfig SWF 就把 SkillExecuteXML 小表带进映射结果，
让后续 replay 能解释 `ses`（不传时只保留原码，行为与以前一致）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aoqi_client.battle_report import inspect_messages  # noqa: E402
from aoqi_client.extract import ExtractError, extract_skill_execute  # noqa: E402


def load_cases(path):
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if isinstance(data, dict):
        data = data.get("cases") or []
    cases = []
    for item in data:
        if isinstance(item, (list, tuple)) and len(item) >= 4:
            cases.append({"name": item[0], "input": item[1], "inspection": item[2], "battle": item[3]})
        elif isinstance(item, dict):
            cases.append({"name": item["name"], "input": item.get("input"),
                          "inspection": item["inspection"], "battle": int(item.get("battle") or 1)})
        else:
            raise ValueError("用例项无效：%r" % (item,))
    return cases


def remap_inspection(path, skill_execute=None):
    """一份 battle-inspection.json → 用每场原始 br 重新映射的 battles 列表。"""
    with open(path, encoding="utf-8-sig") as stream:
        original = json.load(stream)
    battles = []
    for index, battle in enumerate(original.get("battles") or [], 1):
        raw = battle.get("raw")
        if not isinstance(raw, dict) or "or" not in raw or "fr" not in raw:
            raise ValueError("%s 第 %d 场没有可用的原始 br，无法重新映射" % (path, index))
        mapped = inspect_messages([raw], skill_execute)
        if len(mapped["battles"]) != 1:
            raise ValueError("%s 第 %d 场重新映射出 %d 份战报"
                             % (path, index, len(mapped["battles"])))
        item = mapped["battles"][0]
        item["message_index"] = battle.get("message_index")
        item["command"] = battle.get("command")
        item["stream_index"] = battle.get("stream_index")
        item["frame_offset"] = battle.get("frame_offset")
        battles.append(item)
    return battles, (original.get("warnings") or [])


def main(argv=None):
    parser = argparse.ArgumentParser(description="从原始 br 重新映射战报检查结果（只读原始战报）")
    parser.add_argument("--cases", required=True, help="用例 JSON（name/input/inspection/battle）")
    parser.add_argument("--out", required=True, help="输出目录（写重新映射的 inspection 与新用例清单）")
    parser.add_argument("--cases-out", help="新用例清单路径（默认 <out>/cases-remapped.json）")
    parser.add_argument("--skill-execute", help="可选：battleconfig SWF，带出 SkillExecuteXML 小表")
    args = parser.parse_args(argv)

    table, note = None, "未提供 battleconfig：ses 只保留原码"
    if args.skill_execute:
        with open(args.skill_execute, "rb") as stream:
            table = extract_skill_execute(stream.read())
        note = "来自 %s（%d 条返回码）" % (os.path.basename(args.skill_execute), len(table))
    cases = load_cases(args.cases)
    os.makedirs(args.out, exist_ok=True)
    cache, remapped = {}, []
    for case in cases:
        source = os.path.abspath(case["inspection"])
        if source not in cache:
            battles, warnings = remap_inspection(source, table)
            target_dir = os.path.join(args.out, case["name"])
            os.makedirs(target_dir, exist_ok=True)
            target = os.path.join(target_dir, "battle-inspection.json")
            with open(target, "w", encoding="utf-8") as stream:
                json.dump({"status": "found", "capture_complete": True, "battles": battles,
                           "warnings": warnings + ["由 tools/remap_inspections.py 从原始 br 重新映射"],
                           "source": source, "skill_execute_source": note},
                          stream, ensure_ascii=False)
            cache[source] = (target, len(battles))
        target, count = cache[source]
        if not 1 <= case["battle"] <= count:
            raise SystemExit("%s：战报序号 %d 超出 %d 场" % (case["name"], case["battle"], count))
        remapped.append({"name": case["name"], "input": case["input"], "inspection": target,
                         "battle": case["battle"]})
        print("重新映射 %-28s ← %s（第 %d 场，共 %d 场）" % (case["name"], source, case["battle"], count))
    cases_out = args.cases_out or os.path.join(args.out, "cases-remapped.json")
    with open(cases_out, "w", encoding="utf-8") as stream:
        json.dump({"cases": remapped, "note": "重新映射的检查结果 + 原输入路径；"
                                              "再跑 tools/regen_trial_inputs.py --cases 重新生成输入"},
                  stream, ensure_ascii=False, indent=1)
    print("用例清单：%s（%d 场；SkillExecuteXML %s）" % (cases_out, len(remapped), note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
