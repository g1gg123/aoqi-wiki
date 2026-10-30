# -*- coding: utf-8 -*-
"""状态时间线的命令行入口：读文件、写输出（纯函数都在 ``aoqi_sim/state_timeline.py``）。

    python tools/state_timeline.py report --inspection <battle-inspection.json>
        [--battle 0] [--catalog _data/buffer_catalog.json] [--only 枷锁] --out <目录>
    python tools/state_timeline.py sim --replay <replay.json 或含 log 的 JSON>
        [--only 枷锁] --out <目录>
    python tools/state_timeline.py compare --inspection <…> --replay <…>
        [--catalog …] [--battle 0] [--no-merge-reshow] --out <目录>

``report``/``sim`` 写 ``timeline.json`` 与 ``timeline.txt``；``compare`` 写
``compare.json`` 与 ``compare.txt``（每行一个对齐结果）。写文件一律先写 ``.tmp``
再 ``os.replace``。

退出码：0 成功；1 读写失败；2 输入格式不对（没有 battles、没有 log）。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.state_timeline import (compare, render_compare,  # noqa: E402
                                     render_text, report_timeline, sim_timeline)


class InputError(Exception):
    """输入格式不对：命令行按退出码 2 处理。"""


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def _write_text(path, text):
    """先写 ``.tmp`` 再替换，避免中途失败留下半份文件。"""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(temporary, path)


def _write_json(path, data):
    _write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _select_battle(inspection, number):
    """从检查结果里取第 ``number`` 场战报（从 0 数起）。"""
    if not isinstance(inspection, dict) or "battles" not in inspection:
        raise InputError("检查结果里没有 battles 字段")
    battles = inspection.get("battles")
    if not isinstance(battles, list) or not battles:
        raise InputError("检查结果的 battles 是空的")
    if number < 0 or number >= len(battles):
        raise InputError("--battle %d 越界：共有 %d 场战报" % (number, len(battles)))
    battle = battles[number]
    if not isinstance(battle, dict):
        raise InputError("第 %d 场战报不是对象" % number)
    return battle


def _load_log(data):
    """从重放文件（或任何含 log 的 JSON）里取引擎日志事件列表。"""
    if not isinstance(data, dict):
        raise InputError("重放文件应为对象（含 log）")
    log = data.get("log")
    if not isinstance(log, list):
        raise InputError("重放文件里没有 log 列表")
    return log


def _load_catalog(path):
    """官方状态表（可选）：给了路径就必须是对象，读不了按读写失败算。"""
    if not path:
        return None
    catalog = _read_json(path)
    if not isinstance(catalog, dict):
        raise InputError("状态名称表应为对象（buffId → 名称）")
    return catalog


def _totals(timeline):
    """(主体数, 状态数, 区间数) —— 命令行摘要用。"""
    units = timeline.get("units") or {}
    statuses = sum(len(unit.get("statuses") or []) for unit in units.values())
    intervals = sum(len(status.get("intervals") or [])
                    for unit in units.values() for status in unit.get("statuses") or [])
    return len(units), statuses, intervals


def _run_report(args):
    inspection = _read_json(args.inspection)
    battle = _select_battle(inspection, args.battle)
    catalog = _load_catalog(args.catalog)
    timeline = report_timeline(battle, catalog)
    text = render_text(timeline, only=args.only)
    _write_json(os.path.join(args.out, "timeline.json"), timeline)
    _write_text(os.path.join(args.out, "timeline.txt"), text + ("\n" if text else ""))
    units, statuses, intervals = _totals(timeline)
    print("报告时间线：单位 %d、状态 %d、区间 %d、警告 %d → %s"
          % (units, statuses, intervals, len(timeline["warnings"]),
             os.path.join(args.out, "timeline.json")))
    return 0


def _run_sim(args):
    data = _read_json(args.replay)
    log = _load_log(data)
    timeline = sim_timeline(log)
    text = render_text(timeline, only=args.only)
    _write_json(os.path.join(args.out, "timeline.json"), timeline)
    _write_text(os.path.join(args.out, "timeline.txt"), text + ("\n" if text else ""))
    units, statuses, intervals = _totals(timeline)
    print("引擎时间线：单位 %d、状态 %d、区间 %d、警告 %d → %s"
          % (units, statuses, intervals, len(timeline["warnings"]),
             os.path.join(args.out, "timeline.json")))
    return 0


def _parse_aliases(items):
    """「buffId=名称」列表 → {buffId: 名称}；格式不对按输入错误处理。"""
    aliases = {}
    for item in items:
        buff, sep, name = item.partition("=")
        if not sep or not buff.strip().lstrip("-").isdigit() or not name.strip():
            raise InputError("--alias 要写成「buffId=名称」：%s" % item)
        aliases[int(buff.strip())] = name.strip()
    return aliases


def _run_compare(args):
    inspection = _read_json(args.inspection)
    battle = _select_battle(inspection, args.battle)
    catalog = _load_catalog(args.catalog)
    data = _read_json(args.replay)
    log = _load_log(data)
    aliases = _parse_aliases(args.alias or [])
    result = compare(report_timeline(battle, catalog), sim_timeline(log),
                     aliases=aliases, normalize=not args.no_normalize,
                     merge_reshow=not args.no_merge_reshow)
    text = render_compare(result)
    _write_json(os.path.join(args.out, "compare.json"), result)
    _write_text(os.path.join(args.out, "compare.txt"), text + ("\n" if text else ""))
    counts = result["summary"]["counts"]
    print("对照：一致 %d、不同 %d、只在战报 %d、只在模拟 %d、名称缺失跳过 %d、重挂合并 %d → %s"
          % (counts["一致"], counts["不同"], counts["只在战报"], counts["只在模拟"],
             result["summary"]["skipped_unnamed"], result["summary"]["merged_reshown"],
             os.path.join(args.out, "compare.json")))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="state_timeline.py",
        description="把战报检查结果或引擎日志整理成状态时间线，并对照两边")
    commands = parser.add_subparsers(dest="command", required=True)

    report = commands.add_parser("report", help="战报检查结果 → 时间线")
    report.add_argument("--inspection", required=True, help="battle-inspection.json 路径")
    report.add_argument("--battle", type=int, default=0, help="用第几场战报（从 0 数起，默认 0）")
    report.add_argument("--catalog", help="官方状态表（_data/buffer_catalog.json）")
    report.add_argument("--only", help="只输出名称或 buffId 包含该字符串的状态")
    report.add_argument("--out", required=True, help="输出目录")

    sim = commands.add_parser("sim", help="引擎日志 → 时间线")
    sim.add_argument("--replay", required=True, help="replay.json 或任何含 log 的 JSON")
    sim.add_argument("--only", help="只输出名称或 buffId 包含该字符串的状态")
    sim.add_argument("--out", required=True, help="输出目录")

    compare_command = commands.add_parser("compare", help="战报时间线 ↔ 引擎时间线对照")
    compare_command.add_argument("--inspection", required=True, help="battle-inspection.json 路径")
    compare_command.add_argument("--replay", required=True, help="replay.json 或任何含 log 的 JSON")
    compare_command.add_argument("--battle", type=int, default=0,
                                 help="用第几场战报（从 0 数起，默认 0）")
    compare_command.add_argument("--catalog", help="官方状态表（_data/buffer_catalog.json）")
    compare_command.add_argument("--alias", action="append",
                                 help="战报状态的引擎名，写成 buffId=名称，可重复")
    compare_command.add_argument("--no-normalize", action="store_true",
                                 help="不对战报状态名做归一，按原名对齐")
    compare_command.add_argument("--no-merge-reshow", action="store_true",
                                 help="不合并战报侧「同一条记录清除又重挂」的相邻区间")
    compare_command.add_argument("--out", required=True, help="输出目录")

    args = parser.parse_args(argv)
    try:
        if args.command == "report":
            return _run_report(args)
        if args.command == "sim":
            return _run_sim(args)
        return _run_compare(args)
    except InputError as error:
        print("输入格式不对：%s" % error, file=sys.stderr)
        return 2
    except (OSError, IOError, ValueError) as error:
        print("读写失败：%s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
