# -*- coding: utf-8 -*-
"""真实 PVP 配对校准集命令行（Phase 3 子任务三）。

    python tools/pvp_calibration.py import   --dir <目录> (--file <JSON> | --json <文本> | 单条参数)
    python tools/pvp_calibration.py validate --dir <目录> [--file <JSON> ...]
    python tools/pvp_calibration.py list     --dir <目录>
    python tools/pvp_calibration.py eval     --dir <目录> [--min-samples 20] [--min-accuracy 0.85]
                                             [--run-sim] [--seeds 0,1,2] [--out-json <文件>] [--out-md <文件>]
    python tools/pvp_calibration.py diagnose --dir <目录> [--plugins <插件目录>]
                                             [--out-json <文件>] [--out-md <文件>]

--dir 默认 data/pvp_calibration（相对当前工作目录）。测试一律显式传临时目录，不在仓库数据目录
里写任何东西。CLI 的 import 会自动校验并去重，打印「新增 N 条 / 重复 M 条 / 非法 K 条」。

退出码：
    0 正常；
    1 读写失败（文件读不了、JSON 解析失败、报告写不出）；
    2 校验失败（有非法样本 / import 参数不完整）；
    3 --run-sim 需要资源但资源不可用（会自动降级成警告，不写数据）。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.pvp_calibration import (                                   # noqa: E402
    CalibrationError, CalibrationStore, DEFAULT_STORE_DIR, EngineUnavailable, GATE_MIN_ACCURACY,
    GATE_MIN_SAMPLES, SCENES, SCENE_NAMES, SCHEMA_VERSION, build_report, diagnose_mispredictions,
    ensure_valid, evaluate_calibration, load_plugins, make_engine_runner, render_report_json,
    render_report_markdown, validate_sample)
from aoqi_sim.pvp_calibration import affix_sensitivity, AFFIX_SENSITIVITY_VALUES   # noqa: E402

#: `eval` / `diagnose` 的默认种子串（2026-12-09：3 → 10 颗）。
#:
#: 为什么必须改：3 种子时胜率只能取 0 / 0.333 / 0.667 / 1.0 四档，校准报告的
#: 「70–90%」分桶恒为空、Brier 与 Wilson 区间都被量化改了形状。10 种子给出 11 档，
#: 分桶与 ECE 才真正有区分度；--seeds 仍可覆盖（交互式诊断想快就传 0,1,2）。
DEFAULT_EVAL_SEEDS = "0,1,2,3,4,5,6,7,8,9"

EXIT_OK = 0
EXIT_IO = 1
EXIT_INVALID = 2
EXIT_UNAVAILABLE = 3


class _AppError(Exception):
    """命令行层的错误（带退出码）。"""

    def __init__(self, message, code=EXIT_IO):
        Exception.__init__(self, message)
        self.code = code


# ---------------------------------------------------------------- 通用输出
def _prepare_stdout():
    """Windows 控制台默认不是 UTF-8：尽量切到 UTF-8，失败时忽略。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _print(text=""):
    print(text)


def _write_text(path, text):
    """写文本（自动建目录）。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _read_json(path):
    """读 JSON 文件；失败抛 _AppError（退出码 1）。"""
    try:
        with open(path, encoding="utf-8-sig") as stream:
            return json.load(stream)
    except OSError as e:
        raise _AppError("读取 %s 失败：%s" % (path, e), EXIT_IO)
    except ValueError as e:
        raise _AppError("解析 %s 失败（不是合法 JSON）：%s" % (path, e), EXIT_IO)


def _samples_from_data(data):
    """JSON 内容 → 样本列表（支持单样本、样本列表、{"samples": [...]}）。"""
    if isinstance(data, list):
        return list(data)
    if isinstance(data, dict) and isinstance(data.get("samples"), list):
        return list(data["samples"])
    if isinstance(data, dict):
        return [data]
    raise _AppError("样本文件内容应为对象或列表，实际是 %s" % type(data).__name__, EXIT_IO)


def _samples_from_file(path):
    """样本文件 → 样本列表。"""
    return _samples_from_data(_read_json(path))


def _sample_from_args(args):
    """命令行参数 → 单条样本（defender 至少给空对象，因为它是必填项）。"""
    sample = {"defender": {}}
    if args.defense_buff is not None:
        sample["defender"]["defense_buff"] = args.defense_buff
    if args.scene:
        sample["scene"] = args.scene
    if args.actual_winner is not None:
        sample["actual_winner"] = args.actual_winner
    if args.formation_code:
        sample["attacker_formation_code"] = args.formation_code
    if args.real_battle:
        sample["real_battle_path"] = args.real_battle
    if args.sample_id:
        sample["sample_id"] = args.sample_id
    if args.recorded_at:
        sample["recorded_at"] = args.recorded_at
    if args.notes:
        sample["notes"] = args.notes
    if args.tag:
        sample["tags"] = list(args.tag)
    if args.attacker_roster:
        sample["attacker_roster_path"] = args.attacker_roster
    return sample


def _parse_seeds(text):
    """--seeds "0,1,2" → [0, 1, 2]。"""
    seeds = []
    for chunk in str(text or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            seeds.append(int(chunk))
        except ValueError:
            raise _AppError("--seeds 里应为整数，实际是 %r" % chunk, EXIT_INVALID)
    return seeds or [0]


def _print_warnings(warnings):
    """统一打印警告。"""
    for warning in warnings or []:
        _print("  警告：%s" % warning)


def _print_affix_sensitivity(block):
    """打印阵型加成敏感性摘要（--affix-sensitivity）。"""
    block = block or {}
    _print("攻方阵型加成敏感性（只含战报代码里真的写了 a=0 的样本）：受影响 %s 场"
           % block.get("affected_count", 0))
    baseline = block.get("baseline") or {}
    if not block.get("affected_count"):
        _print("  没有可对照的样本（战报反编代码缺 a 或档位不是 0）")
        return
    _print("  a=0 基线均值胜率：%s（%s 场）"
           % (_fmt_pct(baseline.get("mean_win_rate")), baseline.get("evaluated", 0)))
    for value in block.get("values") or ():
        key = str(value)
        item = (block.get("by_value") or {}).get(key) or {}
        delta = item.get("delta_win_rate")
        _print("  a=%s：均值胜率 %s，Δ %s，胜负翻转 %s 场%s"
               % (key, _fmt_pct(item.get("mean_win_rate")), _fmt_signed_pct(delta),
                  item.get("flip_count", 0),
                  ("，失败 %d 场" % len(item.get("errors") or {}))
                  if item.get("errors") else ""))
        for flip in (item.get("flips") or [])[:5]:
            _print("    - %s：%s → %s（%s → %s）"
                   % (flip.get("sample_id"), _winner_text(flip.get("baseline_winner")),
                      _winner_text(flip.get("value_winner")),
                      _fmt_pct(flip.get("baseline_prob")), _fmt_pct(flip.get("value_prob"))))
    _print("  口径：%s" % (block.get("note") or ""))


def _fmt_pct(value):
    """0~1 的比率 → 百分数文本（None → —）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return "%.2f%%" % (float(value) * 100.0)


def _fmt_signed_pct(value):
    """带符号的百分点差（None → —）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return "%+.2fpp" % (float(value) * 100.0)


def _winner_text(value):
    """预测胜方 → 中文（0 我方 / 1 敌方 / None 平局 / 其他按原值）。"""
    if value == 0:
        return "我方"
    if value == 1:
        return "敌方"
    if value is None:
        return "平局"
    return str(value)


def _attach_affix_sensitivity(args, samples, evaluation, src, plugins, presets):
    """--affix-sensitivity：对「代码里真的写了 a=0」的已评估样本补跑 a=3 / a=6。

    默认关闭 = 一次仿真都不多跑；开了但没有 --run-sim / 资源不可用时只留一条警告。
    """
    if not getattr(args, "affix_sensitivity", False):
        return
    if not getattr(args, "run_sim", False) or src is None:
        evaluation.setdefault("warnings", []).append(
            "--affix-sensitivity 需要 --run-sim 与可用官方资源，本次只做常规评估")
        return
    baseline = {row.get("sample_id"): row.get("prob")
                for row in evaluation.get("rows") or []}
    block = affix_sensitivity(samples, src=src, plugins=plugins, presets=presets,
                              seeds=_parse_seeds(getattr(args, "seeds", "0,1,2")),
                              baseline_probs=baseline)
    evaluation["affix_sensitivity"] = block
    _print_affix_sensitivity(block)


# ---------------------------------------------------------------- 子命令
def cmd_import(args):
    """导入样本（自动校验与去重）。"""
    samples = []
    for path in args.file or []:
        samples.extend(_samples_from_file(path))
    if args.json:
        try:
            samples.extend(_samples_from_data(json.loads(args.json)))
        except ValueError as e:
            raise _AppError("--json 不是合法 JSON：%s" % e, EXIT_INVALID)
    if args.scene or args.actual_winner is not None or args.formation_code:
        samples.append(_sample_from_args(args))
    if not samples:
        raise _AppError("没有可导入的样本：请用 --file / --json 或单条参数（--scene --actual-winner "
                        "--formation-code）", EXIT_INVALID)
    store = CalibrationStore(args.dir)
    created = 0
    duplicated = 0
    invalid = []
    for index, sample in enumerate(samples):
        errors = validate_sample(sample)
        if errors:
            invalid.append((index + 1, errors))
            continue
        try:
            result = store.add(sample)
        except CalibrationError as e:
            invalid.append((index + 1, e.errors or [{"field": "", "message": str(e)}]))
            continue
        except OSError as e:
            raise _AppError("写入 %s 失败：%s" % (args.dir, e), EXIT_IO)
        if result["created"]:
            created += 1
        else:
            duplicated += 1
    _print("导入完成：新增 %d 条 / 重复 %d 条 / 非法 %d 条" % (created, duplicated, len(invalid)))
    for position, errors in invalid:
        _print("  第 %d 条非法：" % position)
        for error in errors:
            _print("    - %s：%s" % (error.get("field") or "样本", error.get("message")))
    _print("校准目录：%s" % os.path.abspath(args.dir))
    return EXIT_INVALID if invalid else EXIT_OK


def cmd_validate(args):
    """校验指定文件或整个校准目录。"""
    targets = []
    if args.file:
        for path in args.file:
            targets.extend((path, index, sample) for index, sample in enumerate(_samples_from_file(path)))
    else:
        store = CalibrationStore(args.dir)
        if not store.samples_dir.is_dir():
            _print("校准目录里还没有 samples/ 子目录：%s（0 条样本）" % os.path.abspath(args.dir))
            return EXIT_OK
        for path in sorted(os.listdir(str(store.samples_dir))):
            if not path.endswith(".json"):
                continue
            full = str(store.samples_dir / path)
            targets.extend((full, index, sample) for index, sample in enumerate(_samples_from_file(full)))
    passed = 0
    failed = 0
    for source, index, sample in targets:
        errors = validate_sample(sample)
        if errors:
            failed += 1
            _print("✗ %s（第 %d 条）：" % (source, index + 1))
            for error in errors:
                _print("    - %s：%s" % (error.get("field") or "样本", error.get("message")))
        else:
            passed += 1
    _print("校验完成：通过 %d 条 / 非法 %d 条" % (passed, failed))
    return EXIT_INVALID if failed else EXIT_OK


def cmd_list(args):
    """统计摘要。"""
    store = CalibrationStore(args.dir)
    summary = store.summary()
    _print("校准目录：%s" % os.path.abspath(args.dir))
    _print("样本总数：%d" % summary["total"])
    _print("分场景分布：%s" % "、".join("%s %d" % (SCENE_NAMES[scene], summary["by_scene"][scene])
                                     for scene in SCENES))
    _print("带真实战报：%d 条；带 Top-K 推荐：%d 条；带模拟预测：%d 条"
           % (summary["with_real_battle"], summary["with_top_k"], summary["with_sim_prediction"]))
    if summary["tags"]:
        _print("标签：%s" % "、".join("%s×%d" % (tag, count)
                                    for tag, count in sorted(summary["tags"].items())))
    _print_warnings(summary["warnings"])
    _print("")
    _print(json.dumps(summary, ensure_ascii=False, indent=2))
    return EXIT_OK


def _engine_sources(args):
    """--run-sim 的官方资源 + 插件库 + 预设；不可用时抛 EngineUnavailable（调用方降级）。"""
    cache = args.cache or os.path.join(ROOT, "cache")
    plugin_dir = args.plugins or os.path.join(ROOT, "plugins")
    presets_dir = os.path.join(ROOT, "presets")
    try:
        names = os.listdir(cache)
    except OSError as e:
        raise EngineUnavailable("官方资源缓存目录不可读：%s（%s）" % (cache, e))
    if not names:
        raise EngineUnavailable("官方资源缓存目录为空：%s（先下载资源，或去掉 --run-sim）" % cache)
    if not os.path.isdir(plugin_dir):
        raise EngineUnavailable("插件目录不存在：%s" % plugin_dir)
    try:
        from aoqi_client.resources import Downloader, fetch_all
        from aoqi_sim.sources import KEYS, load_sources
        from aoqi_sim.plugins import load_dir
        from aoqi_sim.presets import load_presets
    except Exception as e:
        raise EngineUnavailable("引擎依赖不可用：%s：%s" % (type(e).__name__, e))
    try:
        files = fetch_all(Downloader(cache), keys=KEYS).files
        return load_sources(files), load_dir(plugin_dir), load_presets(presets_dir)
    except Exception as e:
        raise EngineUnavailable("官方资源加载失败：%s：%s" % (type(e).__name__, e))


def _write_reports(report, out_json, out_md):
    """写 JSON / Markdown 报告（失败抛 _AppError 1）。"""
    wrote = []
    try:
        if out_json:
            _write_text(out_json, render_report_json(report))
            wrote.append(out_json)
        if out_md:
            _write_text(out_md, render_report_markdown(report))
            wrote.append(out_md)
    except OSError as e:
        raise _AppError("写报告失败：%s" % e, EXIT_IO)
    return wrote


def cmd_eval(args):
    """量化评估 + 口径门禁。"""
    store = CalibrationStore(args.dir)
    samples = store.load_all()
    src = plugins = presets = None
    degraded = None
    if args.run_sim:
        try:
            src, plugins, presets = _engine_sources(args)
        except EngineUnavailable as e:
            degraded = str(e)
    evaluation = evaluate_calibration(
        samples, min_samples=args.min_samples, min_accuracy=args.min_accuracy,
        run_sim=args.run_sim, seeds=_parse_seeds(args.seeds), src=src, plugins=plugins, presets=presets)
    if degraded:
        message = "实时引擎资源加载失败，本次只评估已有预测值：%s" % degraded
        if not any(str(w).startswith("实时引擎资源加载失败") for w in evaluation["warnings"]):
            evaluation["warnings"].append(message)
    _attach_affix_sensitivity(args, samples, evaluation, src, plugins, presets)
    report = build_report(evaluation, None)
    _print("已评估 %d / 总样本 %d 场" % (evaluation["evaluated"], evaluation["total_samples"]))
    _print("判对率：%s（判对 %d、判错 %d、平局 %d）"
           % ("—" if evaluation["accuracy"] is None else "%.2f%%" % (evaluation["accuracy"] * 100),
              evaluation["correct"], evaluation["wrong"], evaluation["ties"]))
    _print("Brier 分数：%s；Wilson 95%% 区间：%s ~ %s"
           % ("—" if evaluation["brier_score"] is None else "%.4f" % evaluation["brier_score"],
              "—" if evaluation["wilson_low"] is None else "%.2f%%" % (evaluation["wilson_low"] * 100),
              "—" if evaluation["wilson_high"] is None else "%.2f%%" % (evaluation["wilson_high"] * 100)))
    _print("Top-3 命中率：%s（%d / %d）"
           % ("—" if evaluation["top3_hit_rate"] is None else "%.2f%%" % (evaluation["top3_hit_rate"] * 100),
              evaluation["top3_hits"], evaluation["top3_evaluated"]))
    _print("口径门禁：%s（wilson_reference_only=%s）"
           % (evaluation["gate_status"], evaluation["wilson_reference_only"]))
    _print("种子数：%s（%s）" % (evaluation.get("seed_count"),
                                ",".join(str(seed) for seed in evaluation.get("seeds") or ())))
    buckets = evaluation.get("calibration_buckets") or []
    if buckets:
        _print("校准分桶（预测 vs 实际）：")
        for item in buckets:
            if not item.get("count"):
                _print("  %-9s 场次 0" % item.get("label"))
                continue
            _print("  %-9s 场次 %-4d 平均预测 %-7s 实际 %-7s 偏差 %+.2fpp"
                   % (item.get("label"), item.get("count"),
                      "%.2f%%" % (float(item.get("mean_prob") or 0.0) * 100.0),
                      "%.2f%%" % (float(item.get("actual_rate") or 0.0) * 100.0),
                      float(item.get("gap") or 0.0) * 100.0))
        ece = evaluation.get("ece")
        _print("加权 ECE：%s" % ("—" if ece is None else "%.4f" % ece))
    if evaluation.get("attacker_psychic_inferred"):
        _print("提示：%d 场攻方通灵技为推定值（战报缺 sc.p），双链路口径可能不同"
               % int(evaluation.get("attacker_psychic_inferred_count") or 0))
    _print("口径说明：%s" % evaluation["caveat"])
    if evaluation["skipped"]:
        _print("跳过的样本：%d 条" % len(evaluation["skipped"]))
        for item in evaluation["skipped"][:5]:
            _print("  - %s：%s" % (item["sample_id"], item["reason"]))
    _print_warnings(evaluation["warnings"])
    wrote = _write_reports(report, args.out_json, args.out_md)
    for path in wrote:
        _print("已写入：%s" % os.path.abspath(path))
    return EXIT_OK


def cmd_diagnose(args):
    """错判场归因 + 待验证清单（--run-sim 时用实时引擎重新预测，不再依赖样本自带预测值）。"""
    store = CalibrationStore(args.dir)
    samples = store.load_all()
    plugin_dir = args.plugins
    predictor = None
    engine_runner = None
    src = plugins = presets = None
    degraded = None
    if getattr(args, "run_sim", False):
        try:
            src, plugins, presets = _engine_sources(args)
        except EngineUnavailable as e:
            degraded = str(e)
        else:
            engine_runner = make_engine_runner(src, plugins, presets=presets)
            seed_list = _parse_seeds(getattr(args, "seeds", "0,1,2"))
            # diagnose_mispredictions 的 predictor 只收 sample；引擎 runner 还要 seeds。
            # evaluation 那边用**原始 runner**（它自己会传 seeds），两边口径必须一致。
            predictor = lambda sample, _runner=engine_runner, _seeds=seed_list: _runner(sample, _seeds)
    # 回查目录：`--bench-dir` 显式给时只查它；否则由 `diagnose_mispredictions` 走默认顺序
    # （样本自带 benchmark_dir → 仓库 data/pvp_benchmarks）。
    bench_dirs = [getattr(args, "bench_dir", None)] if getattr(args, "bench_dir", None) else None
    # src 只用于「伴生 uid 归一」的图鉴本体映射（Wave 12-B2）：资源不可用时为 None，
    # 归一自动退回原始 race_id，诊断行为与旧版逐字一致。
    diagnosis = diagnose_mispredictions(samples, predictor=predictor, plugin_dir=plugin_dir,
                                        bench_dirs=bench_dirs, src=src)
    if degraded:
        diagnosis["warnings"].insert(0, "实时引擎资源加载失败，本次归因只用样本自带预测值：%s" % degraded)
    evaluation = evaluate_calibration(
        samples, run_sim=getattr(args, "run_sim", False),
        seeds=_parse_seeds(getattr(args, "seeds", "0,1,2")),
        engine_runner=engine_runner if getattr(args, "run_sim", False) else None,
        src=src, plugins=plugins, presets=presets)
    _attach_affix_sensitivity(args, samples, evaluation, src, plugins, presets)
    report = build_report(evaluation, diagnosis)
    _print("总样本 %d 场，错判 %d 场（其中平局 %d 场）"
           % (diagnosis["total_samples"], diagnosis["mispredicted"], diagnosis["tie_cases"]))
    for case in diagnosis["cases"][:10]:
        divergence = case.get("divergence") or {}
        if divergence.get("found"):
            _print("  - %s：第 %s 条分叉（行动者 %s，真实技能 %s / 模拟技能 %s）"
                   % (case["sample_id"], divergence.get("index"), divergence.get("actor"),
                      (divergence.get("real") or {}).get("si"), (divergence.get("sim") or {}).get("si")))
        else:
            _print("  - %s：未定位分叉（%s）" % (case["sample_id"],
                                             divergence.get("reason") or case.get("degraded") or "无战报"))
    ranking = diagnosis["pending_ranking"]
    _print("待验证条目：%d 项" % len(ranking))
    for item in ranking[:10]:
        _print("  - [%s] %s %s（%s）×%d" % (item["kind"], item["id"], item["name"],
                                          item["status"], item["count"]))
    _print_warnings(diagnosis["warnings"])
    wrote = _write_reports(report, args.out_json, args.out_md)
    for path in wrote:
        _print("已写入：%s" % os.path.abspath(path))
    return EXIT_OK


# ---------------------------------------------------------------- argparse
def build_parser():
    """命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="pvp_calibration",
        description="真实 PVP 配对校准集：导入样本、校验、统计、量化评估（口径门禁）与错判归因。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 正常；1 读写失败；2 校验失败；3 实时引擎资源不可用（已自动降级）。")
    sub = parser.add_subparsers(dest="command", metavar="command")

    def add_dir(target):
        target.add_argument("--dir", default=DEFAULT_STORE_DIR,
                            help="校准集根目录（默认 %s）" % DEFAULT_STORE_DIR)

    importer = sub.add_parser("import", aliases=["add"], help="导入单条/批量样本（自动校验与去重）")
    add_dir(importer)
    importer.add_argument("--file", action="append", default=[], help="样本 JSON 文件（可重复；单条或批量）")
    importer.add_argument("--json", help="内联样本 JSON（单条、列表或 {\"samples\": [...]}）")
    importer.add_argument("--scene", choices=SCENES, help="单条样本的场景")
    importer.add_argument("--actual-winner", type=int, choices=(0, 1), help="实战胜负：0 我方胜 / 1 敌方胜")
    importer.add_argument("--formation-code", help="我方阵型代码（AQ…LEGEND）")
    importer.add_argument("--defense-buff", type=int, help="排位防御之力 id（官方 bi）")
    importer.add_argument("--real-battle", help="真实战报 JSON 路径")
    importer.add_argument("--attacker-roster", help="我方背包 JSON 路径（引擎路径用）")
    importer.add_argument("--sample-id", help="显式 sample_id")
    importer.add_argument("--recorded-at", help="ISO 时间（默认导入时刻）")
    importer.add_argument("--notes", help="备注")
    importer.add_argument("--tag", action="append", default=[], help="标签（可重复）")
    importer.set_defaults(func=cmd_import)

    validator = sub.add_parser("validate", help="校验校准目录或指定样本文件")
    add_dir(validator)
    validator.add_argument("--file", action="append", default=[], help="要校验的样本 JSON 文件（可重复）")
    validator.set_defaults(func=cmd_validate)

    lister = sub.add_parser("list", help="统计摘要（总数、分场景、带战报数、带 Top-K 数）")
    add_dir(lister)
    lister.set_defaults(func=cmd_list)

    evaluator = sub.add_parser("eval", help="量化评估与口径门禁")
    add_dir(evaluator)
    evaluator.add_argument("--min-samples", type=int, default=GATE_MIN_SAMPLES,
                           help="门禁样本下限（默认 %d）" % GATE_MIN_SAMPLES)
    evaluator.add_argument("--min-accuracy", type=float, default=GATE_MIN_ACCURACY,
                           help="门禁判对率下限（默认 %.2f）" % GATE_MIN_ACCURACY)
    evaluator.add_argument("--run-sim", action="store_true", help="按样本阵容实时跑引擎（需要官方资源）")
    # 2026-12-09：默认 3 种子 → 10 种子。3 种子时胜率只能取 0/0.333/0.667/1.0 四个离散值，
    # 「70–90%」分桶永远是空的，Brier 与 Wilson 区间都被量化人为改了形状；10 种子才有
    # 11 个档位，分桶与 ECE 才真正有区分度。仍可用 --seeds 覆盖（诊断时想快就传 0,1,2）。
    evaluator.add_argument("--seeds", default=DEFAULT_EVAL_SEEDS,
                           help="跑批种子，逗号分隔（默认 %s）" % DEFAULT_EVAL_SEEDS)
    # Phase 2 修复 3（2026-12-09）：默认关闭 = 零性能开销；开启后对「代码里真的写了 a=0」
    # 的样本额外跑 a=3 / a=6，报告里多一块 affix_sensitivity（Δwin_rate 与胜负翻转）。
    evaluator.add_argument("--affix-sensitivity", action="store_true", default=False,
                           help="攻方阵型加成敏感性诊断：对代码里真的写了 a=0 的样本额外跑 a=3/6"
                                "（默认 %s，需 --run-sim）" % (",".join(str(v) for v in AFFIX_SENSITIVITY_VALUES),))
    evaluator.add_argument("--plugins", help="插件目录（默认仓库 plugins/）")
    evaluator.add_argument("--cache", help="官方资源缓存目录（默认仓库 cache/）")
    evaluator.add_argument("--out-json", help="输出 JSON 报告路径")
    evaluator.add_argument("--out-md", help="输出 Markdown 报告路径")
    evaluator.set_defaults(func=cmd_eval)

    diagnosis = sub.add_parser("diagnose", help="错判场归因与待验证清单")
    add_dir(diagnosis)
    diagnosis.add_argument("--plugins", help="插件目录（默认仓库 plugins/，只读）")
    diagnosis.add_argument("--run-sim", action="store_true",
                           help="用实时引擎重新预测（错判归因才看得到首个分叉）")
    diagnosis.add_argument("--seeds", default="0,1,2", help="跑批种子，逗号分隔（默认 0,1,2）")
    diagnosis.add_argument("--affix-sensitivity", action="store_true", default=False,
                           help="攻方阵型加成敏感性诊断（同 eval；默认关闭）")
    diagnosis.add_argument("--cache", help="官方资源缓存目录（默认仓库 cache/）")
    diagnosis.add_argument("--bench-dir", default=os.path.join(ROOT, "data", "pvp_benchmarks"),
                           help="实采基准目录（默认 data/pvp_benchmarks）：样本缺战报时按"
                                " record_key 只读回查 battles/<record_key>/battle-inspection.json")
    diagnosis.add_argument("--out-json", help="输出 JSON 报告路径")
    diagnosis.add_argument("--out-md", help="输出 Markdown 报告路径")
    diagnosis.set_defaults(func=cmd_diagnose)
    return parser


def main(argv=None):
    """命令行入口 → 退出码。"""
    _prepare_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_OK
    try:
        return args.func(args)
    except _AppError as e:
        _print("错误：%s" % e)
        return e.code
    except CalibrationError as e:
        _print("校验失败：%s" % e)
        return EXIT_INVALID
    except OSError as e:
        _print("读写失败：%s" % e)
        return EXIT_IO


if __name__ == "__main__":
    sys.exit(main())
