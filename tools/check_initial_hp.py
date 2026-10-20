# -*- coding: utf-8 -*-
"""预览与实战的开战生命上限一致性自检（只读，用真实官方资源）。

    python tools/check_initial_hp.py --cache ..\\..\\cache --lingchu output/lingchu.json
    python tools/check_initial_hp.py ... --out tmp/initial-hp-report.txt

做的事：对每只有养成模板 5 的灵初本体，用 `lineup.trial_input` 摆「左阵只放它（4 号格）、
右阵 2 号格一只白板精英」，场景「精灵试用」、不带英雄技；拿到输入后建 `Engine` 并
`begin()`，比较该单位的 `initial.max_hp`（预览）与 `engine.units[uid].max_hp`（实战）。

另外硬性核对 3 个已由真实战报证实的开战生命值（`docs/research/2026-10-09-携带配置与
终湮神召唤规格.md` §二.6，trial-27）：终湮神 7580 本体、手动摆的 7573、7580 召唤出的
天觉 7573。资源版本变化导致面板不同时**不改代码去凑**，报告里写明面板值与差异。

退出码：全部一致且 3 个核对数通过 0，有任一不一致/不通过 1，读取资源或灵初表失败 2。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.resources import Downloader, fetch_all                 # noqa: E402
from aoqi_sim import lineup                                             # noqa: E402
from aoqi_sim.engine import Engine                                      # noqa: E402
from aoqi_sim.handlers import load_handlers                             # noqa: E402
from aoqi_sim.lineup import WHITEBOARD_RACE                             # noqa: E402
from aoqi_sim.plugins import load_dir                                   # noqa: E402
from aoqi_sim.sources import KEYS, load_sources                         # noqa: E402

SCENE = "精灵试用"
LEFT_SLOT = 4                     # 左阵研究对象放 4 号格（九宫格正中）
RIGHT_SLOT = 2                    # 右阵白板放 2 号格，避免和左边的横排/纵列类效果重叠
MAIN_UID = "0:%d" % (100 + LEFT_SLOT)
WHITEBOARD_EXTRAS = {"whiteboard": {"生命": 10000000, "超物攻": 100000, "超魔攻": 100000,
                                    "超物防": 100000, "超魔防": 100000}}

# 真实战报/试用核对过的 3 个开战生命值（trial-27，均不含英雄技）
HARD_CHECKS = (
    {"key": "7580-main", "label": "终湮神 7580 本体", "units": [(LEFT_SLOT, 7580, None)],
     "target": {"race": 7580, "relation": None}, "expect": 3708082,
     "note": "面板 3,658,082 + 超级英雄 50,000"},
    {"key": "7573-manual", "label": "手动摆的 7573（同阵另有 7580）",
     "units": [(LEFT_SLOT, 7573, None), (3, 7580, None)],
     "target": {"race": 7573, "relation": None}, "expect": 7979272,
     "note": "2 × 面板 + 50,000"},
    {"key": "7573-summoned", "label": "7580 召唤出的天觉 7573",
     "units": [(LEFT_SLOT, 7580, (LEFT_SLOT, 7573))],
     "target": {"race": 7573, "relation": "天觉契约"}, "expect": 8029272,
     "note": "2 ×（面板 + 50,000）"},
)


def _print_line(message):
    """Windows 控制台可能是 GBK：装不下的字符用反斜杠转义，不让脚本崩在打印上。"""
    try:
        print(message)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(message.encode(encoding, "backslashreplace").decode(encoding, "replace"))


def _read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _side(ps, extras=None):
    return {"formation": {"ps": list(ps), "sc": {}}, "extras": extras or {}, "affix": 0,
            "scene_plugins_off": [], "scene_plugins_add": []}


def build_battle(src, plugins, handlers, units):
    """units: [(格号, raceId, 天觉附属 (格号, raceId) 或 None)] → (inp, engine)。"""
    ps = []
    for slot, race, summon in units:
        entry = {"p": slot, "r": race}
        if summon is not None:
            # ar=2（携带）交给 CarryConfigXML 判种类：7580 → 7573 是「天觉召唤」，由引擎开战时召唤
            entry["ar"] = 2
            entry["a"] = {"p": summon[0], "r": summon[1]}
        ps.append(entry)
    left = _side(ps)
    right = _side([{"p": RIGHT_SLOT, "r": WHITEBOARD_RACE}],
                  {"p%d" % RIGHT_SLOT: dict(WHITEBOARD_EXTRAS)})
    inp, warnings = lineup.trial_input(src, left, right, SCENE, {}, plugins,
                                       handler_races=set(handlers))
    engine = Engine(inp, plugins, handlers=handlers, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return inp, engine, warnings


def _pick_unit(inp, engine, target):
    """按 raceId（+ 关联种类）挑出战报视角下的那个单位，返回 (spec, UnitState) 或 (None, None)。"""
    for spec in inp.get("units") or []:
        if spec.get("team") != 0:
            continue
        base = spec.get("base_race_id", spec.get("race_id"))
        if base != target["race"]:
            continue
        relation = (spec.get("relation") or {}).get("kind")
        if relation != target["relation"]:
            continue
        return spec, engine.units.get(spec["uid"])
    # 天觉等运行时创建的单位不在 inp["units"] 里，按引擎里的单位找
    for unit in engine.units.values():
        if unit.team != 0:
            continue
        base = unit.spec.get("base_race_id", unit.spec.get("race_id"))
        relation = (unit.spec.get("relation") or {}).get("kind")
        if base == target["race"] and relation == target["relation"]:
            return unit.spec, unit
    return None, None


def check_one(src, plugins, handlers, race):
    """一只本体 → 结果 dict（状态：一致 / 不一致 / 无法构建）。"""
    row = {"race_id": race, "name": None, "panel_hp": None, "preview": None, "runtime": None,
           "diff": None, "status": None, "reason": None}
    try:
        inp, engine, warnings = build_battle(src, plugins, handlers, [(LEFT_SLOT, race, None)])
    except lineup.LineupError as exc:
        row["status"] = "无法构建"
        row["reason"] = "；".join(exc.details) or str(exc)
        return row
    except Exception as exc:                                     # noqa: BLE001 - 单只失败不影响其余
        row["status"] = "无法构建"
        row["reason"] = "%s: %s" % (type(exc).__name__, exc)
        return row
    spec, unit = _pick_unit(inp, engine, {"race": race, "relation": None})
    if spec is None or unit is None:
        row["status"] = "无法构建"
        row["reason"] = "左阵没有解析出该本体（%s）" % ("；".join(warnings) or "无警告")
        return row
    row["name"] = spec.get("name")
    row["panel_hp"] = int((spec.get("panel") or {}).get("生命") or 0)
    row["preview"] = int((spec.get("initial") or {}).get("max_hp"))
    row["runtime"] = int(unit.max_hp)
    row["diff"] = row["runtime"] - row["preview"]
    row["status"] = "一致" if row["diff"] == 0 else "不一致"
    if row["diff"] != 0:
        row["reason"] = "预览与实战差 %+d" % row["diff"]
    return row


def check_hard(src, plugins, handlers):
    """3 个已核对的真实数字 → 结果列表。"""
    out = []
    for case in HARD_CHECKS:
        row = {"key": case["key"], "label": case["label"], "expect": case["expect"],
               "panel_hp": None, "preview": None, "runtime": None, "note": case["note"],
               "ok": False, "reason": None}
        try:
            inp, engine, warnings = build_battle(src, plugins, handlers, case["units"])
        except Exception as exc:                                 # noqa: BLE001 - 单条失败不影响其余
            row["reason"] = "构建失败：%s: %s" % (type(exc).__name__, exc)
            out.append(row)
            continue
        spec, unit = _pick_unit(inp, engine, case["target"])
        if spec is None or unit is None:
            row["reason"] = "没有解析出核对目标（%s）" % ("；".join(warnings) or "无警告")
            out.append(row)
            continue
        row["panel_hp"] = int((spec.get("panel") or {}).get("生命") or 0)
        row["preview"] = int((spec.get("initial") or {}).get("max_hp")) \
            if spec.get("initial") is not None else None
        row["runtime"] = int(unit.max_hp)
        row["ok"] = row["runtime"] == case["expect"]
        if not row["ok"]:
            row["reason"] = "实战 %d ≠ 期望 %d（差 %+d；面板 %d）" % (
                row["runtime"], case["expect"], row["runtime"] - case["expect"], row["panel_hp"])
        out.append(row)
    return out


def _order(row):
    """不一致按差值降序在前，其次无法构建，最后一致（按 raceId）。"""
    rank = {"不一致": 0, "无法构建": 1, "一致": 2}
    diff = abs(row["diff"] or 0)
    return (rank.get(row["status"], 3), -diff, row["race_id"])


def report_text(rows, hard, total, with_template):
    lines = []
    lines.append("预览与实战开战生命上限一致性自检")
    lines.append("灵初本体：%d 只；有养成模板 5：%d 只" % (total, with_template))
    lines.append("口径：左阵 %d 号格只放该本体、右阵 %d 号格白板精英，场景「%s」，不带英雄技；"
                 % (LEFT_SLOT, RIGHT_SLOT, SCENE))
    lines.append("      预览 = 布阵时的 initial.max_hp，实战 = Engine.begin() 之后的 max_hp。")
    lines.append("")
    counts = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    lines.append("判定\traceId\t名称\t面板生命\t预览\t实战\t差值\t原因")
    for row in rows:
        lines.append("%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s" % (
            row["status"], row["race_id"], row["name"] or "—",
            "—" if row["panel_hp"] is None else row["panel_hp"],
            "—" if row["preview"] is None else row["preview"],
            "—" if row["runtime"] is None else row["runtime"],
            "—" if row["diff"] is None else "%+d" % row["diff"],
            row["reason"] or ""))
    lines.append("")
    lines.append("汇总：一致 %d、不一致 %d、无法构建 %d（共 %d）"
                 % (counts.get("一致", 0), counts.get("不一致", 0), counts.get("无法构建", 0), len(rows)))
    lines.append("")
    lines.append("硬性核对（真实战报 trial-27，均不含英雄技；来源 docs/research/2026-10-09-携带配置与终湮神召唤规格.md §二.6）")
    for row in hard:
        lines.append("[%s] %s：实战 %s = 期望 %d（%s；面板 %s）%s"
                     % ("通过" if row["ok"] else "不通过", row["label"],
                        "—" if row["runtime"] is None else row["runtime"], row["expect"],
                        row["note"], "—" if row["panel_hp"] is None else row["panel_hp"],
                        "" if row["ok"] else "　原因：" + str(row["reason"])))
    lines.append("")
    failed = [row for row in hard if not row["ok"]]
    lines.append("硬性核对：通过 %d/%d" % (len(hard) - len(failed), len(hard)))
    inconsistent = counts.get("不一致", 0)
    unbuilt = counts.get("无法构建", 0)
    ok = inconsistent == 0 and not failed
    lines.append("结论：%s（不一致 %d 条、无法构建 %d 条、核对数通过 %d/%d）"
                 % ("通过" if ok else "不通过", inconsistent, unbuilt, len(hard) - len(failed), len(hard)))
    return "\n".join(lines) + "\n", ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="预览与实战的开战生命上限一致性自检（只读）")
    parser.add_argument("--cache", default="cache", help="官方资源缓存目录（默认 cache）")
    parser.add_argument("--lingchu", default=os.path.join("output", "lingchu.json"),
                        help="灵初表 JSON（默认 output/lingchu.json）")
    parser.add_argument("--out", default=None, help="把报告写进这个文件（可选）")
    args = parser.parse_args(argv)

    try:
        lingchu = _read_json(args.lingchu)
    except Exception as exc:                                     # noqa: BLE001 - 读取失败给中文原因
        _print_line("读取灵初表失败（%s）：%s" % (os.path.abspath(args.lingchu), exc))
        return 2
    try:
        fetched = fetch_all(Downloader(args.cache), keys=KEYS)
        src = load_sources(fetched.files, provenance=getattr(fetched, "provenance", None))
        plugins = load_dir("plugins")
        handlers = load_handlers()
    except Exception as exc:                                     # noqa: BLE001 - 读取失败给中文原因
        _print_line("读取官方资源失败（%s）：%s" % (os.path.abspath(args.cache), exc))
        return 2

    recipes = ((src.get("ideals") or {}).get("PET_CONFIGS") or {})
    spirits = [s for s in lingchu.get("spirits") or [] if isinstance(s, dict)]
    rows = []
    with_template = 0
    for spirit in spirits:
        race = spirit.get("race_id")
        if race is None:
            continue
        if str(race) not in recipes:
            rows.append({"race_id": race, "name": spirit.get("name"), "panel_hp": None,
                         "preview": None, "runtime": None, "diff": None, "status": "无法构建",
                         "reason": "没有养成模板 5（IdealProductionContents）"})
            continue
        with_template += 1
        row = check_one(src, plugins, handlers, race)
        row["name"] = row["name"] or spirit.get("name")
        rows.append(row)
    rows.sort(key=_order)
    hard = check_hard(src, plugins, handlers)
    text, ok = report_text(rows, hard, len(spirits), with_template)
    _print_line(text)
    if args.out:
        target = os.path.abspath(args.out)
        parent = os.path.dirname(target)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(target, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        _print_line("报告已写入：%s" % args.out)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
