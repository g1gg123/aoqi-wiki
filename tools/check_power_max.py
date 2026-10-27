# -*- coding: utf-8 -*-
"""图鉴极限战斗力（模板 2）与背包记录值的一致性自检（只读，用真实官方资源）。

    python tools/check_power_max.py
    python tools/check_power_max.py --race 7664
    python tools/check_power_max.py --roster output/roster.json --out tmp/power-max/power-max.txt

对 roster 里每只 `power_max`（服务器背包 `xzdl`）为数值的精灵，比较 `power_max.dictionary_power_max`
算出的图鉴极限战斗力与记录值，输出「相等 N / 不等 M / 不支持 K」；不等与不支持逐条列出 raceId、名称、
记录值、计算值和原因。`--race` 只打印指定种族的值与分项。

退出码：0 没有「不等」，2 有「不等」，1 读取资源或背包文件失败。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.resources import Downloader, fetch_all                 # noqa: E402
from aoqi_sim import power_max                                          # noqa: E402
from aoqi_sim.sources import KEYS, load_sources                         # noqa: E402

PART_LABELS = (("level", "等级"), ("stargod", "星神"), ("badge", "元魂"),
               ("astrolabe", "星轮"), ("sacred", "神觉"))


def _print_line(message):
    """Windows 控制台可能是 GBK：装不下的字符用反斜杠转义，不让脚本崩在打印上。"""
    try:
        print(message)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding, "replace"))


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def _name_of(src, race_id):
    pet = (src.get("dictionary") or {}).get(str(race_id)) or {}
    return pet.get("orgName") or pet.get("name")


def _parts_text(parts):
    return "、".join("%s %s" % (label, (parts or {}).get(key)) for key, label in PART_LABELS)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_roster(src, roster):
    """背包里每只带 `power_max` 的精灵 → 判定行（相等 / 不等 / 不支持）。"""
    rows = []
    for pet in roster.get("pets") or []:
        if not isinstance(pet, dict) or not _is_number(pet.get("power_max")):
            continue
        race_id = pet.get("race_id")
        value, detail = power_max.dictionary_power_max(src, race_id)
        if value is None:
            status = "不支持"
        elif int(value) == int(pet["power_max"]):
            status = "相等"
        else:
            status = "不等"
        rows.append({"status": status, "race_id": race_id,
                     "name": pet.get("name") or _name_of(src, race_id),
                     "recorded": pet["power_max"], "value": value, "detail": detail})
    return rows


def report_text(src, roster_path, roster, rows, races):
    lines = ["图鉴极限战斗力（养成模板 2）一致性自检"]
    counts = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    if rows:
        lines.append("背包记录：%s（%d 只；其中带极限战斗力 %d 只）"
                     % (roster_path, len(roster.get("pets") or []), len(rows)))
    if not src.get("power_tables"):
        lines.append("官方极限战斗力表不可用（资源缺失或解析失败），所有记录值都无法计算。")
    lines.append("")
    for race_id in races:
        value, detail = power_max.dictionary_power_max(src, race_id)
        lines.append("种族 %s（%s）：%s" % (
            race_id, _name_of(src, race_id) or "图鉴无名称",
            "不支持（%s）" % detail.get("reason") if value is None else "极限战斗力 %d" % value))
        lines.append("  分项：%s" % _parts_text(detail.get("parts")))
        lines.append("  攻击类型：%s（%s）" % (detail.get("attack"), detail.get("attack_basis")))
        if detail.get("reason"):
            lines.append("  原因：%s" % detail["reason"])
        lines.append("")
    if rows:
        lines.append("判定\traceId\t名称\t记录值\t计算值\t原因")
        for row in rows:
            if row["status"] == "相等":
                continue
            if row["status"] == "不支持":
                reason = row["detail"].get("reason") or ""
            else:
                reason = "与记录值差 %+d" % (int(row["value"]) - int(row["recorded"]))
            lines.append("%s\t%s\t%s\t%s\t%s\t%s" % (
                row["status"], row["race_id"], row["name"] or "—", row["recorded"],
                "—" if row["value"] is None else row["value"], reason))
        lines.append("")
        lines.append("汇总：相等 %d / 不等 %d / 不支持 %d（共 %d）"
                     % (counts.get("相等", 0), counts.get("不等", 0), counts.get("不支持", 0), len(rows)))
    for note in ((src.get("power_tables") or {}).get("notes") or []):
        lines.append("说明：%s" % note)
    ok = not counts.get("不等")
    lines.append("结论：%s" % ("通过（没有不等的记录值）" if ok else "不通过（有 %d 条不等）" % counts["不等"]))
    return "\n".join(lines) + "\n", ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="图鉴极限战斗力（模板 2）一致性自检（只读）")
    parser.add_argument("--cache", default="cache", help="官方资源缓存目录（默认 cache）")
    parser.add_argument("--roster", default=os.path.join("output", "roster.json"),
                        help="背包导出 JSON（默认 output/roster.json）")
    parser.add_argument("--race", type=int, action="append", default=[],
                        help="只打印指定种族的极限战斗力与分项，可重复")
    parser.add_argument("--out", default=None, help="把报告写进这个文件（可选）")
    args = parser.parse_args(argv)

    try:
        roster = _read_json(args.roster)
    except Exception as exc:                                     # noqa: BLE001 - 读取失败给中文原因
        _print_line("读取背包导出失败（%s）：%s" % (os.path.abspath(args.roster), exc))
        return 1
    try:
        fetched = fetch_all(Downloader(args.cache), keys=KEYS)
        src = load_sources(fetched.files, provenance=getattr(fetched, "provenance", None))
    except Exception as exc:                                     # noqa: BLE001 - 读取失败给中文原因
        _print_line("读取官方资源失败（%s）：%s" % (os.path.abspath(args.cache), exc))
        return 1
    rows = [] if args.race else _check_roster(src, roster)
    text, ok = report_text(src, args.roster, roster, rows, args.race)
    _print_line(text)
    if args.out:
        target = os.path.abspath(args.out)
        parent = os.path.dirname(target)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(target, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        _print_line("报告已写入：%s" % args.out)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
