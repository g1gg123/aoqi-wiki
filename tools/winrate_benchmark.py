# -*- coding: utf-8 -*-
"""胜负预测基准：对每场已有战报，用它的战斗输入独立模拟 N 个种子，对照胜负与血量偏离。

    python tools/winrate_benchmark.py --inputs <输入目录> --out <输出目录>
        [--cases <用例 JSON>] [--seeds 30] [--seed 0] [--max-rounds 100] [--max-events N]
        [--only 对打|白板] [--skip-missing] [--isolate] [--jobs N] [--plugins <插件目录>]

不看战报做模拟：每个种子只把 ``scene["seed"]`` 换成 ``--seed + i``，其余输入原样。
输出 ``<out>/cases/<名称>.json``（一场的汇总 + 每个种子的胜负，不写日志与曲线）、
``<out>/summary.json``（参数、分组汇总、逐场汇总）与 ``<out>/report.md``。

``--max-events``：引擎事件上限。不传时按 ``--max-rounds`` 自动放大（每回合预留 4000 条；
100 回合 = 400000，不低于引擎默认 20000），打满 100 大回合的白板场次也能跑完；显式传值
时完全尊重该值。放大只放宽检查上限、不改变随机序列。

``--isolate``：逐场开子进程（当前解释器 + 本脚本 + 同样的参数 + ``--single-case <名称>``）。
本机 Python 3.8.6 偶发解释器级 access violation，整批会一起死；隔离后只丢该场，
父进程把退出码（Windows 上的 0xC0000005 也写出来）与标准错误末行记进「出错场次」。

退出码：0 正常（含个别场次出错）；1 读写失败，或缺数据且没有带 --skip-missing。
"""
import argparse
import copy
import importlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.benchmark import (aggregate, case_error_text, group_of, max_hp_of,  # noqa: E402
                                report_hp_curve, report_markdown, reported_outcome,
                                select_battle, sim_hp_curve, summarize_case)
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


def effective_max_events(max_events, max_rounds):
    """本工具实际使用的引擎事件上限。

    显式给了 --max-events 就完全尊重；没给时按回合上限放大：引擎默认 20000 是给短战斗
    准备的，而白板场双方都打不死、打满 100 个大回合的累计事件会超过它（11-25 排查：
    e21-e9 / new-10-05-雷(无诛敌)-vs-白板(300w防) / new-10-07-qiji2 三场所有种子都报
    「事件数超过上限 20000」）。放大只放宽检查上限、不改变随机序列，本来不超限的场次
    结果逐字节不变。
    """
    if max_events is not None:
        return int(max_events)
    from aoqi_sim.engine import MAX_EVENTS
    return max(int(MAX_EVENTS), int(max_rounds or 0) * 4000)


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


def run_case(inp, plugins, seeds, seed=0, max_rounds=100, max_events=None):
    """对一份战斗输入独立模拟 seeds 个种子（不看战报），返回每个种子的结果。

    每个种子深拷贝输入、把 scene["seed"] 设成 seed + i；plugins 是 load_dir 的结果，
    只加载一次、所有种子共用。单个种子抛异常时记 error（"类名: 信息"），其他字段为 None。
    max_events 不为 None 时传给 Engine（引擎事件上限），None 表示沿用引擎默认。
    每项的 curve 是 sim_hp_curve 的返回值，汇总时不写进文件。
    """
    base = copy.deepcopy(inp)
    scene = base.setdefault("scene", {})
    current = scene.get("max_rounds")
    if not isinstance(current, int):
        current = 0
    scene["max_rounds"] = max(current, int(max_rounds))
    initial_hp = initial_hp_of(base)
    engine_args = {} if max_events is None else {"max_events": int(max_events)}

    results = []
    for index in range(int(seeds)):
        item = {"seed": int(seed) + index, "winner": None, "reason": None, "rounds": None,
                "unsupported": [], "curve": None, "error": None}
        try:
            battle_input = copy.deepcopy(base)
            battle_input["scene"]["seed"] = item["seed"]
            result = Engine(battle_input, plugins, **engine_args).run()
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


# --------------------------------------------------------------- 逐场子进程隔离

def child_command(args, item):
    """隔离子进程的命令行：当前解释器 + 本脚本 + 同样的运行参数 + 这一场的输入/战报/场次。

    只把这一场的三个路径传下去（子进程不再遍历整份清单，缺数据的场次不会把它拖失败）；
    影响模拟的参数（种子数、起始种子、回合上限、事件上限、插件目录）与父进程完全一致。
    """
    cmd = [sys.executable, os.path.abspath(__file__),
           "--inputs", os.path.abspath(args.inputs), "--out", os.path.abspath(args.out),
           "--single-case", item["name"],
           "--single-input", os.path.abspath(item["input"]),
           "--single-inspection", os.path.abspath(item["inspection"]),
           "--single-battle", str(item["number"]),
           "--seeds", str(args.seeds), "--seed", str(args.seed),
           "--max-rounds", str(args.max_rounds), "--plugins", os.path.abspath(args.plugins)]
    if args.max_events is not None:
        cmd += ["--max-events", str(int(args.max_events))]
    return cmd


def _run_child(cmd):
    """跑一个隔离子进程 → (退出码, 标准输出尾部, 标准错误尾部)；抽成函数便于测试替换。"""
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode, (done.stdout or "")[-800:], (done.stderr or "")[-800:]


def crash_reason(code, stderr_tail=""):
    """子进程非 0 退出 → 可读原因；负的退出码按 32 位补码写成十六进制（access violation 是 0xC0000005）。"""
    code = int(code)
    text = "子进程异常退出（退出码 %d" % code
    if code < 0:
        text += " / 0x%08X" % (code + 2 ** 32)
    text += "）"
    lines = [line.strip() for line in (stderr_tail or "").splitlines() if line.strip()]
    if lines:
        text += "：" + lines[-1]
    return text


def _failed_case(item, args, reason):
    """整场子进程失败的占位汇总：不押胜负，出错种子记为全部，供「出错场次」单列。"""
    try:
        battle = select_battle(_read_json(item["inspection"]), item["number"])
        outcome = reported_outcome(battle)
    except (OSError, ValueError):
        outcome = {}
    return {"name": item.get("name"), "group": item.get("group"),
            "reported_winner": outcome.get("winner"), "draw": bool(outcome.get("draw")),
            "reported_rounds": outcome.get("rounds") or 0,
            "seeds": int(args.seeds), "errors": int(args.seeds), "all_failed": True,
            "error_messages": [[reason, int(args.seeds)]],
            "p_reported": None, "predicted_winner": None, "correct": None, "brier": None,
            "sim_rounds_median": None, "rounds_diff": None, "reasons": {},
            "unsupported_top": [], "unsupported_count": 0, "divergence": None,
            "error": reason}


def run_case_isolated(item, args):
    """在子进程里跑一场，返回它的汇总（子进程崩了就返回占位汇总，原因写清楚）。"""
    path = os.path.join(args.out, "cases", item["name"] + ".json")
    if os.path.exists(path):                 # 不 read 上一轮的旧结果：子进程没写就是没跑成
        os.remove(path)
    code, _stdout, stderr = _run_child(child_command(args, item))
    if code != 0:
        return _failed_case(item, args, crash_reason(code, stderr))
    if not os.path.exists(path):
        return _failed_case(item, args, "子进程没有写出结果文件：%s" % path)
    data = _read_json(path)
    data.pop("sims", None)
    return data


def _sim_case(item, plugins, args):
    """跑一场（不看战报）→ (汇总, 每个种子的结果)。"""
    battle = select_battle(_read_json(item["inspection"]), item["number"])
    outcome = reported_outcome(battle)
    report_curve = report_hp_curve(battle)
    max_hp = max_hp_of(item["inp"])
    sims = run_case(item["inp"], plugins, args.seeds, args.seed, args.max_rounds,
                    effective_max_events(args.max_events, args.max_rounds))
    case = summarize_case(item["name"], item["group"], outcome, sims, report_curve, max_hp)
    return case, sims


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
        plan.append({"name": name, "input": input_path, "inspection": inspection,
                     "number": number, "inp": inp, "group": group})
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
    parser.add_argument("--max-events", type=int, default=None,
                        help="引擎事件上限（默认沿用 aoqi_sim.engine.MAX_EVENTS）；打满 100 回合的白板场次需要放大")
    parser.add_argument("--only", choices=("对打", "白板"), help="只跑某一组")
    parser.add_argument("--skip-missing", action="store_true", help="输入或检查结果不存在时跳过")
    parser.add_argument("--isolate", action="store_true",
                        help="逐场开子进程（本机解释器偶发 access violation 时只丢该场）")
    parser.add_argument("--jobs", type=int, default=1,
                        help="同时跑的子进程数（默认 1 = 旧的进程内串行，行为与输出逐字节不变；"
                             ">1 时逐场开子进程并发，单场语义与 --isolate 相同、结果汇总顺序不变）")
    parser.add_argument("--single-case", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--single-input", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--single-inspection", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--single-battle", type=int, default=1, help=argparse.SUPPRESS)
    parser.add_argument("--plugins", default=os.path.join(ROOT, "plugins"), help="插件目录")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as error:
        print("失败：%s" % error, file=sys.stderr)
        return 1


def _jobs_of(args):
    """并发度：默认 1；非法值（<=0、非整数）一律退回 1，保证旧行为不受影响。"""
    try:
        jobs = int(getattr(args, "jobs", 1) or 1)
    except (TypeError, ValueError):
        return 1
    return max(1, jobs)


def run_plan_parallel(plan, args, jobs):
    """并发跑多场：同时最多 jobs 个逐场子进程，按 plan 顺序产出 case。

    每场走的都是 run_case_isolated（即 --isolate 的单场入口：子进程跑 --single-case
    并把汇总写进 <out>/cases/<名称>.json），所以：
    * 单场语义、种子顺序、落盘内容与 --isolate 完全一致；
    * 父进程按 plan 顺序读取结果，汇总与报告顺序跟串行完全相同；
    * 单场子进程崩溃只丢该场（占位汇总 + 原因），不会拖垮整批。
    """
    from concurrent.futures import ThreadPoolExecutor

    def one(item):
        return run_case_isolated(item, args)

    with ThreadPoolExecutor(max_workers=max(1, int(jobs))) as pool:
        for case in pool.map(one, plan):     # map 保序：与串行的打印/汇总顺序一致
            yield case


def _serial_case(item, plugins, args):
    """串行路径的单场：进程内跑模拟并落盘（与旧版 _run 循环体逐字等价）。"""
    case, sims = _sim_case(item, plugins, args)
    _write_json(os.path.join(args.out, "cases", item["name"] + ".json"),
                _case_file(case, sims))
    return case


def _run(args):
    if args.single_case:                     # 隔离子进程：只跑这一场，汇总由父进程写
        return _run_single(args)
    plan, skipped = _plan(args)
    jobs = _jobs_of(args)
    plugins = load_dir(args.plugins) if jobs <= 1 else None   # 并发路径由子进程各自加载
    total = len(plan)
    if jobs > 1:
        source = run_plan_parallel(plan, args, jobs)
    elif args.isolate:
        source = (run_case_isolated(item, args) for item in plan)
    else:
        source = (_serial_case(item, plugins, args) for item in plan)
    cases = []
    for index, item in enumerate(plan, 1):
        case = next(source, None)
        if case is None:                     # 结果数与用例数必须一致，不静默丢场
            raise RuntimeError("结果数与用例数不一致：第 %d 场（%s）没有结果"
                               % (index, item["name"]))
        cases.append(case)
        divergence = case.get("divergence")
        note = ""
        if case.get("error"):
            note = " 出错：%s" % case_error_text(case)
        elif case.get("errors"):
            note = " 出错种子 %d/%d" % (case.get("errors"), case.get("seeds"))
        print("[%d/%d] %s %s P=%s 偏离=%s%s" % (
            index, total, item["name"], item["group"], _number(case.get("p_reported")),
            "—" if divergence is None else divergence["round"], note))

    summary = {"params": {"inputs": os.path.abspath(args.inputs), "seeds": args.seeds,
                          "seed": args.seed, "max_rounds": args.max_rounds,
                          "max_events": effective_max_events(args.max_events, args.max_rounds),
                          "max_events_source": ("--max-events" if args.max_events is not None
                                                else "按 --max-rounds 自动放大（默认）"),
                          "isolate": bool(args.isolate),
                          "only": args.only,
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


def _run_single(args):
    """隔离子进程的入口：只跑 --single-case 那一场，写 <out>/cases/<名称>.json。"""
    inp = _read_json(args.single_input)
    item = {"name": args.single_case, "input": args.single_input,
            "inspection": args.single_inspection, "number": int(args.single_battle or 1),
            "inp": inp, "group": group_of(inp)}
    case, sims = _sim_case(item, load_dir(args.plugins), args)
    _write_json(os.path.join(args.out, "cases", item["name"] + ".json"), _case_file(case, sims))
    print("[单场] %s %s 种子 %d，出错 %d" % (item["name"], item["group"], case.get("seeds") or 0,
                                          case.get("errors") or 0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
