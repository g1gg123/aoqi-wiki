# -*- coding: utf-8 -*-
"""批量对照全部试用回归场次的「战报状态时间线 ↔ 引擎状态时间线」（L3-1）。

    python tools/state_compare_all.py --replays <回归输出目录> --catalog <状态表>
        --out <输出目录> [--root <主仓库目录>] [--only 名称子串] [--no-merge-reshow]

遍历 ``tools/trial_regress_cases.CASES``：每场的检查结果按 ``--root``（默认当前目录）拼，
引擎日志取回归输出里 ``<场次>/replay.json`` 的 ``log``。缺文件（或检查结果里没有该场战报）
的场次跳过并记进 ``summary.json`` 的 ``skipped``；JSON 结构不对按输入错误退出 2。
对照默认合并战报侧「同一条记录清除又重挂」的相邻区间（``--no-merge-reshow`` 关掉）。

写 ``<out>/summary.json``（机器读）与 ``<out>/summary.txt``（人读：先按持续计法的总表，
再按状态名，按「非一致」数从多到少排，前 40 个）。写文件一律先写 ``.tmp`` 再 ``os.replace``。

退出码：0 成功；1 读写失败；2 输入格式不对。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
for path in (CODE, HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

from aoqi_sim.state_compare import CATEGORIES, NO_DURATION, classify_row, summarize  # noqa: E402
from aoqi_sim.state_timeline import compare, report_timeline, sim_timeline  # noqa: E402
from trial_regress_cases import CASES  # noqa: E402

# 总表里计法的固定顺序（其余计法排在后面，没见过的计法最后）
DURATION_ORDER = ("大回合", "完整回合", "对方完整回合", "双方完整回合",
                  "出手", "受击", "受到攻击")

# 文本里按状态名一节最多列多少个状态、每个分类最多列几个例子
STATUS_LIMIT = 40
TEXT_EXAMPLE_LIMIT = 2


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


# ------------------------------------------------------------------ 跑一场
def _case_paths(case, replays, root):
    """(场次名, 引擎日志路径, 检查结果路径, 战报序号)；序号从 1 数起。"""
    name, _input, inspection, number = case
    return (name, os.path.join(replays, name, "replay.json"),
            os.path.join(root, inspection), number or 1)


def _skip_reason(name, replay_path, inspection_path):
    """缺文件的跳过原因；两个都在时 None。"""
    if not os.path.exists(replay_path):
        return "回归输出里没有 replay.json"
    if not os.path.exists(inspection_path):
        return "检查结果不存在"
    return None


def _load_battle(inspection_path, number, name):
    """检查结果文件 → 第 ``number`` 场战报（1 起）；没有这场时返回 None。"""
    inspection = _read_json(inspection_path)
    battles = inspection.get("battles") if isinstance(inspection, dict) else None
    if not isinstance(battles, list) or not battles:
        raise InputError("%s 的检查结果里没有 battles" % name)
    if number < 1 or number > len(battles):
        return None
    battle = battles[number - 1]
    if not isinstance(battle, dict):
        raise InputError("%s 的第 %d 场战报不是对象" % (name, number))
    return battle


def load_case(case, replays, root, catalog):
    """跑一场并取两边的状态时间线：``((report_tl, sim_tl), None)`` 或 ``(None, 跳过原因)``。

    场次遍历、读检查结果与 ``replay.json`` 的逻辑都留在这里，供候选工具
    ``tools/buff_name_candidates.py`` 复用。
    """
    name, replay_path, inspection_path, number = _case_paths(case, replays, root)
    reason = _skip_reason(name, replay_path, inspection_path)
    if reason is not None:
        return None, reason
    battle = _load_battle(inspection_path, number, name)
    if battle is None:
        return None, "检查结果里没有第 %d 场战报" % number
    data = _read_json(replay_path)
    log = data.get("log") if isinstance(data, dict) else None
    if not isinstance(log, list):
        raise InputError("%s 的 replay.json 里没有 log 列表" % name)
    return (report_timeline(battle, catalog), sim_timeline(log)), None


def run_case(case, replays, root, catalog, merge_reshow=True):
    """跑一场：返回 ``(行列表, None)`` 或 ``(None, 跳过原因)``。"""
    loaded, reason = load_case(case, replays, root, catalog)
    if reason is not None:
        return None, reason
    report_tl, sim_tl = loaded
    rows = [classify_row(row, report_tl, sim_tl)
            for row in compare(report_tl, sim_tl, merge_reshow=merge_reshow).get("rows") or []]
    return rows, None


# ------------------------------------------------------------------ 文本
def _duration_group_order(summary):
    """按持续计法的输出顺序：固定顺序全部列出（没有的计法也留一行 0），其后是见过的其他计法。"""
    seen = list(summary.get("by_duration_unit") or {})
    order = list(DURATION_ORDER)
    order.extend(key for key in seen if key not in order and key != NO_DURATION)
    order.append(NO_DURATION)
    return order


def _categories_text(categories):
    """「一致 9；引擎晚结束 3」；没有非零项时写「（无）」。"""
    parts = ["%s %d" % (category, categories.get(category, 0))
             for category in CATEGORIES if categories.get(category, 0)]
    return "；".join(parts) if parts else "（无）"


def _span_text(span):
    """「[10, 20]」；「开战」按原样写，缺的一端写 ?。"""
    if not isinstance(span, (list, tuple)) or len(span) != 2:
        return "[?, ?]"
    start = "?" if span[0] is None else str(span[0])
    end = "?" if span[1] is None else str(span[1])
    return "[%s, %s]" % (start, end)


def _example_text(example):
    return "%s %s 战报 %s 引擎 %s" % (
        example.get("case"), example.get("unit"),
        _span_text(example.get("report")), _span_text(example.get("sim")))


def _non_consistent(entry):
    """非「一致」的行数。"""
    return entry["count"] - entry["categories"].get("一致", 0)


def render_text(summary):
    """汇总 → 人读文本（summary.txt）。"""
    lines = ["状态持续时间对照（L3-1）：场次 %d、区间 %d 行"
             % (summary.get("cases", 0), summary.get("rows", 0))]
    skipped = summary.get("skipped") or []
    if skipped:
        lines.append("跳过 %d 场：%s" % (
            len(skipped), "、".join("%s（%s）" % (item.get("case"), item.get("reason"))
                                    for item in skipped)))
    if summary.get("only"):
        lines.append("只统计名称包含「%s」的状态" % summary["only"])

    lines.append("")
    lines.append("== 按持续计法 ==")
    header = ["计法", "区间"]
    header.extend(CATEGORIES)
    lines.append(" | ".join(header))
    groups = summary.get("by_duration_unit") or {}
    for key in _duration_group_order(summary):
        group = groups.get(key) or {"count": 0, "categories": {}}
        row = [key, str(group.get("count", 0))]
        row.extend(str(group["categories"].get(category, 0)) for category in CATEGORIES)
        lines.append(" | ".join(row))

    lines.append("")
    lines.append("== 按状态名（非一致数从多到少，前 %d 个）==" % STATUS_LIMIT)
    statuses = list((summary.get("by_status") or {}).items())
    statuses.sort(key=lambda pair: (-_non_consistent(pair[1]), -pair[1]["count"], pair[0]))
    for name, entry in statuses[:STATUS_LIMIT]:
        durations = "；".join("%s × %d" % (key, count)
                             for key, count in sorted(entry["durations"].items()))
        lines.append("%s：区间 %d（非一致 %d）｜引擎持续 %s"
                     % (name, entry["count"], _non_consistent(entry), durations))
        lines.append("  分类：%s" % _categories_text(entry["categories"]))
        for category in CATEGORIES:
            if category == "一致":
                continue
            examples = (entry.get("examples") or {}).get(category) or []
            for example in examples[:TEXT_EXAMPLE_LIMIT]:
                lines.append("  %s 例：%s" % (category, _example_text(example)))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ 主流程
def _run(args):
    replays = os.path.abspath(args.replays)
    root = os.path.abspath(args.root or ".")
    if not os.path.isdir(replays):
        raise InputError("--replays 目录不存在：%s" % replays)
    catalog = _read_json(args.catalog)
    if not isinstance(catalog, dict):
        raise InputError("状态名称表应为对象（buffId → 名称）")
    case_rows = {}
    skipped = []
    for case in CASES:
        name = case[0]
        rows, reason = run_case(case, replays, root, catalog,
                                merge_reshow=not args.no_merge_reshow)
        if reason is not None:
            skipped.append({"case": name, "reason": reason})
            continue
        if args.only:
            rows = [row for row in rows if args.only in (row.get("name") or "")]
        case_rows[name] = rows
    summary = summarize(case_rows)
    summary["skipped"] = skipped
    if args.only:
        summary["only"] = args.only
    _write_json(os.path.join(args.out, "summary.json"), summary)
    _write_text(os.path.join(args.out, "summary.txt"), render_text(summary))
    print("对照 %d 场、区间 %d 行，跳过 %d 场；非一致 %d 行 → %s" % (
        summary["cases"], summary["rows"], len(skipped),
        summary["rows"] - sum(entry["categories"].get("一致", 0)
                              for entry in summary["by_status"].values()),
        os.path.join(args.out, "summary.txt")))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="state_compare_all.py",
        description="批量对照回归场次的状态时间线，并按持续时间分类汇总")
    parser.add_argument("--replays", required=True, help="回归输出目录（每场一个子目录，含 replay.json）")
    parser.add_argument("--catalog", required=True, help="官方状态表（buffer_catalog.json）")
    parser.add_argument("--out", required=True, help="输出目录（写 summary.json / summary.txt）")
    parser.add_argument("--root", default=".", help="主仓库目录，用来拼检查结果路径（默认当前目录）")
    parser.add_argument("--only", help="只统计名称包含该字符串的状态")
    parser.add_argument("--no-merge-reshow", action="store_true",
                        help="不合并战报侧「同一条记录清除又重挂」的相邻区间")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except InputError as error:
        print("输入格式不对：%s" % error, file=sys.stderr)
        return 2
    except ValueError as error:              # JSON 读不了、编码不对都算输入格式不对
        print("输入格式不对：%s" % error, file=sys.stderr)
        return 2
    except (OSError, IOError) as error:
        print("读写失败：%s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
