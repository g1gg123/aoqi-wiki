# -*- coding: utf-8 -*-
"""周五新精灵强阵自动发现（D4a 一键 CLI）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md §6

用法（与设计文档完全一致的命令行）：

    D:\aoqi-envs\aoqi-dl\Scripts\python.exe tools/friday_discover.py `
      --week 2026-12-06 `
      --new-species 7788 7789 `
      --mode ranked `
      --roster output/roster.json `
      --capture-dir capture `
      --out tmp/weekly/2026-12-06/discover

常用可选项：
* `--virtual-species 7800`：还没抽到/不在背包的精灵（自动走虚拟满配模板 5）；
* `--workers 6` / `--probe-samples 300` / `--anchor-defenders 20`：控内存与规模；
* `--verify-top-k 40` / `--verify-seeds 3`：精评深度；
* `--finetune-epochs 8` / `--skip-finetune`：增量微调；
* `--self-play-rounds 2`：追加阶段三攻防自博弈；
* `--backtest-species 7722`：**一键跑 D3 历史周五回测**（抹除该核心后冷启动发现）；
* `--dry-run`：只做资源准备与采样，不跑仿真、不训练、不写盘。

产物（`--out`，默认 `tmp/weekly/<week>/discover`）：
* `report.md`：一页纸实战简报（评级 / Top-5 / 互补包 / 红线）；
* `candidates.json`：结构化结果（Web UI 可直接看、weekend_feedback 会读它核验偏差）；
* `backtest.md` / `backtest.json`：只在 `--backtest-species` 时生成。

退出码：0 成功；1 流程失败（资源缺失/精评全部失败）；2 参数错误。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INVALID = 2


def _int_list(values):
    """["7788", "7789"] -> [7788, 7789]（也接受逗号分隔的单串）。"""
    out = []
    for value in values or ():
        for chunk in str(value).replace("，", ",").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                out.append(int(chunk))
            except ValueError:
                raise argparse.ArgumentTypeError("不是整数：%r" % (chunk,))
    return out


def build_parser():
    parser = argparse.ArgumentParser(
        prog="friday_discover",
        description="周五新精灵强阵自动发现：探针 -> 增量微调 -> 求解器寻优 -> 精评 -> 报告",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 成功；1 流程失败；2 参数错误。\n"
               "产物默认落在 tmp/weekly/<week>/discover/（report.md + candidates.json）。")
    parser.add_argument("--week", required=True, help="本周标识（如 2026-12-06）")
    parser.add_argument("--new-species", nargs="+", default=[],
                        help="本周 Tier 1/Tier 2 PVP 新精灵本体 raceId（空格或逗号分隔）")
    parser.add_argument("--virtual-species", nargs="+", default=[],
                        help="尚未抽到/不在背包的新精灵 raceId（自动构造虚拟满配实例）")
    parser.add_argument("--mode", default="ranked",
                        choices=["ranked", "arena_classic", "arena_legend",
                                 "rank", "classic", "legend"],
                        help="场景模式（默认 ranked = 排位赛）")
    parser.add_argument("--roster", dest="roster_path", default=None,
                        help="背包导出（默认 output/roster.json）")
    parser.add_argument("--capture-dir", default=None, help="守阵抓包目录（默认 capture）")
    parser.add_argument("--data-dir", default=None,
                        help="经验池根目录（默认 data/ml_datasets）")
    parser.add_argument("--model-dir", default=None,
                        help="代理模型目录（默认 models/surrogate）")
    parser.add_argument("--out", dest="out_dir", default=None,
                        help="产物目录（默认 tmp/weekly/<week>/discover）")
    parser.add_argument("--workers", type=int, default=6, help="并发上限（默认 6，内存安全）")
    parser.add_argument("--probe-samples", type=int, default=300, help="探针阵容数（默认 300）")
    parser.add_argument("--anchor-defenders", type=int, default=20,
                        help="锚点守阵数（默认 20）")
    parser.add_argument("--probe-seeds", type=int, default=1, help="探针种子数（默认 1）")
    parser.add_argument("--verify-top-k", type=int, default=40, help="精评 Top-K（默认 40）")
    parser.add_argument("--verify-seeds", type=int, default=3, help="精评种子数（默认 3）")
    parser.add_argument("--finetune-epochs", type=int, default=8, help="微调轮数（默认 8）")
    parser.add_argument("--self-play-rounds", type=int, default=0,
                        help="攻防自博弈轮数（0 = 跳过；建议 2~3）")
    parser.add_argument("--skip-finetune", action="store_true", help="跳过增量微调")
    parser.add_argument("--holdout-defenders", type=int, default=6,
                        help="独立留出守阵数（默认 6，不参与搜索）")
    parser.add_argument("--verify-defenders", type=int, default=12,
                        help="精评守阵池上限（默认 12）")
    parser.add_argument("--control-samples", type=int, default=24,
                        help="对照组阵容数（默认 24，不含新精灵）")
    parser.add_argument("--seed", type=int, default=42, help="随机种子（默认 42）")
    parser.add_argument("--no-write-back", action="store_true",
                        help="不把精评结果回流到 sim_rollouts 经验池")
    parser.add_argument("--backtest-species", type=int, default=None,
                        help="一键跑 D3 历史周五回测（抹除该核心后冷启动发现）")
    parser.add_argument("--backtest-random-samples", type=int, default=60,
                        help="回测里纯随机对照的采样数（默认 60）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只做资源准备与采样，不跑仿真/训练/写盘")
    parser.add_argument("--quiet", action="store_true", help="不打印进度")
    return parser


def _configs(args):
    """命令行 -> (FridayDiscoverConfig, BacktestConfig 或 None)。"""
    from aoqi_sim.ml import friday_pipeline as FP

    new_species = tuple(_int_list(args.new_species))
    virtual = tuple(_int_list(args.virtual_species))
    if not new_species and not virtual:
        raise ValueError("至少给一只新精灵：--new-species 或 --virtual-species")
    discover = FP.FridayDiscoverConfig(
        week=args.week, new_species=new_species, virtual_species=virtual,
        mode=args.mode, roster_path=args.roster_path, capture_dir=args.capture_dir,
        data_dir=args.data_dir, model_dir=args.model_dir, out_dir=args.out_dir,
        workers=int(args.workers), probe_samples=int(args.probe_samples),
        anchor_defenders=int(args.anchor_defenders), probe_seeds=int(args.probe_seeds),
        verify_top_k=int(args.verify_top_k), verify_seeds=int(args.verify_seeds),
        finetune_epochs=int(args.finetune_epochs),
        self_play_rounds=int(args.self_play_rounds),
        skip_finetune=bool(args.skip_finetune), seed=int(args.seed),
        control_samples=int(args.control_samples),
        verify_defenders=int(args.verify_defenders),
        holdout_defenders=int(args.holdout_defenders),
        write_back=not bool(args.no_write_back))
    backtest = None
    if args.backtest_species:
        backtest = FP.BacktestConfig(
            target_species=int(args.backtest_species), week=args.week, mode=args.mode,
            data_dir=args.data_dir, model_dir=args.model_dir, out_dir=args.out_dir,
            roster_path=args.roster_path, capture_dir=args.capture_dir,
            workers=max(1, min(4, int(args.workers))),
            probe_samples=max(24, min(int(args.probe_samples), 200)),
            probe_seeds=int(args.probe_seeds),
            verify_top_k=max(4, min(int(args.verify_top_k), 16)),
            verify_seeds=int(args.verify_seeds),
            finetune_epochs=int(args.finetune_epochs),
            random_samples=int(args.backtest_random_samples),
            holdout_defenders=max(1, int(args.holdout_defenders)), seed=int(args.seed))
    return discover, backtest


def format_summary(result):
    """成功时的人类可读摘要（与 report.md 的口径一致）。"""
    rating = result.get("rating") or {}
    lines = []
    lines.append("")
    lines.append("周五发现完成（%s）：" % (result.get("week") or "-",))
    lines.append("  新精灵环境评级：%s（边际胜率增益 %s）"
                 % (rating.get("grade") or "T3",
                    ("%.1f%%" % (100.0 * float(rating.get("delta_win_rate")),))
                    if isinstance(rating.get("delta_win_rate"), (int, float)) else "无"))
    items = result.get("recommendations") or ()
    lines.append("  Top-%d 推荐阵：%s" % (len(items),
                                          "有" if items else "无（看 report.md 的失败与告警）"))
    verify = result.get("verify") or {}
    lines.append("  精评场次：%s（独立留出 %s 场）"
                 % (verify.get("battles", 0), verify.get("holdout_battles", 0)))
    red = result.get("redlines") or {}
    virtual = red.get("virtual_species") or ()
    if virtual:
        lines.append("  红线：含虚拟满配精灵 %s（报告里已标注）"
                     % ("、".join(str(item) for item in virtual),))
    in_lineup = red.get("unverified_in_lineups") or ()
    if in_lineup:
        lines.append("  红线：推荐阵容含 %d 条「待验证」插件（先试用再投入资源）"
                     % (len(in_lineup),))
    lines.append("")
    lines.append("产物：")
    for key, path in (result.get("paths") or {}).items():
        if path:
            lines.append("  %-10s %s" % (key, path))
    return "\n".join(lines)


def format_backtest(report):
    """回测摘要。"""
    comparison = report.get("comparison") or {}
    lines = []
    lines.append("")
    lines.append("历史周五回测完成（核心 %s）："
                 % (report.get("target_species"),))
    lines.append("  模型引导最好胜率：%s" % (_rate(comparison.get("guided_best_win_rate")),))
    lines.append("  纯随机最好胜率：%s" % (_rate(comparison.get("random_best_win_rate")),))
    lines.append("  差值：%s（%s）"
                 % (_rate(comparison.get("delta_win_rate")),
                    "模型引导更好" if comparison.get("guided_beats_random")
                    else "随机不差/更好"))
    lines.append("  总耗时：%.1f s" % (float(report.get("seconds") or 0.0),))
    lines.append("")
    lines.append("产物：")
    for key, path in (report.get("paths") or {}).items():
        if path:
            lines.append("  %-8s %s" % (key, path))
    return "\n".join(lines)


def _rate(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "%.1f%%" % (100.0 * float(value),)
    return "无"


def main(argv=None):
    """命令行入口：返回退出码。"""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:                                  # argparse 的 2 -> 2
        return int(exc.code or EXIT_INVALID)
    def log(text):
        if not getattr(args, "quiet", False):
            print(text, flush=True)
    try:
        discover, backtest = _configs(args)
    except Exception as exc:                                   # noqa: BLE001 - 参数错误要可读
        print("参数错误：%s" % (exc,))
        return EXIT_INVALID
    from aoqi_sim.ml import friday_pipeline as FP

    try:
        if args.dry_run:
            result = FP.run_friday_discover(discover, log=log, dry_run=True)
            probe = result.get("probe") or {}
            print("")
            print("dry-run：探针 %s 套 x %s 条锚点守阵 = 计划 %s 场仿真"
                  % (probe.get("genomes", 0), probe.get("anchors", 0),
                     probe.get("planned_battles", 0)))
            print("（未跑仿真、未训练、未写盘；去掉 --dry-run 即执行全流程）")
            return EXIT_OK
        result = FP.run_friday_discover(discover, log=log)
        print(format_summary(result))
        if backtest is not None:
            report = FP.run_historical_friday_backtest(backtest, log=log)
            print(format_backtest(report))
        return EXIT_OK
    except FP.FridayPipelineError as exc:
        print("流程失败：%s" % (exc,))
        return EXIT_FAILED
    except OSError as exc:
        print("读写失败：%s" % (exc,))
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
