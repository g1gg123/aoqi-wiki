# -*- coding: utf-8 -*-
"""胜负预测基准：对每场已有战报，用它的战斗输入独立模拟 N 个种子，对照胜负与血量偏离。

    python tools/winrate_benchmark.py --inputs <输入目录> --out <输出目录>
        [--cases <用例 JSON>] [--seeds 30] [--seed 0] [--max-rounds 100]
        [--only 对打|白板] [--skip-missing] [--plugins <插件目录>]

不看战报做模拟：每个种子只把 ``scene["seed"]`` 换成 ``--seed + i``，其余输入原样。
输出 ``<out>/cases/<名称>.json``（一场的汇总 + 每个种子的胜负，不写日志与曲线）、
``<out>/summary.json``（参数、分组汇总、逐场汇总）与 ``<out>/report.md``。

退出码：0 正常；1 读写失败，或缺数据且没有带 --skip-missing。
"""
import argparse
import copy
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.benchmark import (aggregate, group_of, max_hp_of, report_hp_curve,  # noqa: E402
                                report_markdown, reported_outcome, select_battle, sim_hp_curve,
                                summarize_case)
from aoqi_sim.engine import Engine                                              # noqa: E402
from aoqi_sim.plugins import load_dir                                           # noqa: E402


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def _write_text(path, text):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(text)


def _write_json(path, data):
    _write_text(path, json.dumps(data, ensure_ascii=False, indent=2, default=str))


def initial_hp_of(inp):
    """{uid: 开战生命}：initial["hp"]，没有时取 panel["生命"]；都没有的单位不收录。"""
    hp_by_unit = {}
    for unit in (inp or {}).get("units") or []:
        if not isinstance(unit, dict):
            continue
        uid = unit.get("uid")
        if not uid:
            continue
        hp = (unit.get("initial") or {}).get("hp")
        if hp is None:
            hp = (unit.get("panel") or {}).get("生命")
        if hp is not None:
            hp_by_unit[uid] = hp
    return hp_by_unit


def run_case(inp, plugins, seeds, seed=0, max_rounds=100):
    """对一份战斗输入独立模拟 seeds 个种子（不看战报），返回每个种子的结果。

    每个种子深拷贝输入、把 scene["seed"] 设成 seed + i；plugins 是 load_dir 的结果，
    只加载一次、所有种子共用。单个种子抛异常时记 error（"类名: 信息"），其他字段为 None。
    每项的 curve 是 sim_hp_curve 的返回值，汇总时不写进文件。
    """
    base = copy.deepcopy(inp)
    scene = base.setdefault("scene", {})
    current = scene.get("max_rounds")
    if not isinstance(current, int):
        current = 0
    scene["max_rounds"] = max(current, int(max_rounds))
    initial_hp = initial_hp_of(base)

    results = []
    for index in range(int(seeds)):
        item = {"seed": int(seed) + index, "winner": None, "reason": None, "rounds": None,
                "unsupported": [], "curve": None, "error": None}
        try:
            battle_input = copy.deepcopy(base)
            battle_input["scene"]["seed"] = item["seed"]
            result = Engine(battle_input, plugins).run()
            item["winner"] = result.get("winner")
            item["reason"] = result.get("reason")
            item["rounds"] = result.get("rounds")
            item["unsupported"] = [entry.get("message") for entry in result.get("unsupported") or []
                                   if isinstance(entry, dict) and entry.get("message") is not None]
            item["curve"] = sim_hp_curve(result.get("log") or [], initial_hp)
        except Exception as error:          # 单个种子失败不影响其他种子，也不中止这一场
            item.update({"winner": None, "reason": None, "rounds": None,
                         "unsupported": [], "curve": None,
                         "error": "%s: %s" % (type(error).__name__, error)})
        results.append(item)
    return results


def _tool_module(name):
    """按 tools/ 目录导入同目录的清单模块（tools 目录不在 sys.path 上时也能导入）。"""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    return importlib.import_module(name)


def load_cases(path=None):
    """用例清单：默认 tools/trial_regress_cases.CASES，给了路径就用 regen_trial_inputs.load_cases。"""
    if path is None:
        return list(_tool_module("trial_regress_cases").CASES)
    return list(_tool_module("regen_trial_inputs").load_cases(path))


def _case_file(case, sims):
    """一场的结果文件：summarize_case 的字段 + 每个种子的 seed/winner/reason/rounds/error。"""
    data = dict(case)
    data["sims"] = [{"seed": item["seed"], "winner": item["winner"], "reason": item["reason"],
                     "rounds": item["rounds"], "error": item["error"]} for item in sims]
    return data


def _number(value):
    return "—" if value is None else "%.2f" % value


def _plan(args):
    """把用例清单缩成待跑列表：先按 --skip-missing 丢掉缺数据的，再按 --only 过滤分组。"""
    plan = []
    skipped = 0
    for name, _old_input, inspection, number in load_cases(args.cases):
        input_path = os.path.join(args.inputs, name + ".json")
        if args.skip_missing and (not os.path.exists(input_path) or not os.path.exists(inspection)):
            print("跳过（缺少数据） %s" % name)
            skipped += 1
            continue
        if not os.path.exists(input_path):
            raise ValueError("缺少输入文件：%s" % input_path)
        if not os.path.exists(inspection):
            raise ValueError("缺少检查结果：%s" % inspection)
        inp = _read_json(input_path)
        group = group_of(inp)
        if args.only and group != args.only:
            continue
        plan.append({"name": name, "inspection": inspection, "number": number,
                     "inp": inp, "group": group})
    return plan, skipped


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="winrate_benchmark.py",
        description="胜负预测基准：对每场战报用同一份战斗输入独立模拟多个种子，统计胜方一致率与血量偏离")
    parser.add_argument("--inputs", required=True, help="战斗输入目录（<用例名>.json）")
    parser.add_argument("--out", required=True, help="输出目录")
    parser.add_argument("--cases", help="用例清单 JSON（默认 tools/trial_regress_cases.CASES）")
    parser.add_argument("--seeds", type=int, default=30, help="每场模拟的种子数（默认 30）")
    parser.add_argument("--seed", type=int, default=0, help="第一个种子，第 i 个用 seed+i（默认 0）")
    parser.add_argument("--max-rounds", type=int, default=100,
                        help="大回合上限，取输入里较大者（默认 100）")
    parser.add_argument("--only", choices=("对打", "白板"), help="只跑某一组")
    parser.add_argument("--skip-missing", action="store_true", help="输入或检查结果不存在时跳过")
    parser.add_argument("--plugins", default=os.path.join(ROOT, "plugins"), help="插件目录")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as error:
        print("失败：%s" % error, file=sys.stderr)
        return 1


def _run(args):
    plan, skipped = _plan(args)
    plugins = load_dir(args.plugins)
    cases = []
    total = len(plan)
    for index, item in enumerate(plan, 1):
        battle = select_battle(_read_json(item["inspection"]), item["number"])
        outcome = reported_outcome(battle)
        report_curve = report_hp_curve(battle)
        max_hp = max_hp_of(item["inp"])
        sims = run_case(item["inp"], plugins, args.seeds, args.seed, args.max_rounds)
        case = summarize_case(item["name"], item["group"], outcome, sims, report_curve, max_hp)
        _write_json(os.path.join(args.out, "cases", item["name"] + ".json"), _case_file(case, sims))
        cases.append(case)
        divergence = case.get("divergence")
        print("[%d/%d] %s %s P=%s 偏离=%s" % (
            index, total, item["name"], item["group"], _number(case.get("p_reported")),
            "—" if divergence is None else divergence["round"]))

    summary = {"params": {"inputs": os.path.abspath(args.inputs), "seeds": args.seeds,
                          "seed": args.seed, "max_rounds": args.max_rounds, "only": args.only,
                          "skip_missing": bool(args.skip_missing),
                          "plugins": os.path.abspath(args.plugins),
                          "cases": os.path.abspath(args.cases) if args.cases else "tools/trial_regress_cases.CASES",
                          "ran": len(cases), "skipped": skipped},
               "aggregate": aggregate(cases), "cases": cases}
    _write_json(os.path.join(args.out, "summary.json"), summary)
    _write_text(os.path.join(args.out, "report.md"), report_markdown(summary))
    if not cases:
        print("没有可跑的用例")
    return 0


if __name__ == "__main__":
    sys.exit(main())
