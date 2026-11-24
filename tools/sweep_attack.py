# -*- coding: utf-8 -*-
"""命令行入口：面向 184 条守阵库的「通用攻阵」批量扫榜（Phase 4）。

    python tools/sweep_attack.py --mode all --weight rank --max-candidates 3 --seeds 1 --jobs 4
    python tools/sweep_attack.py --mode ranked --weight power --codes AQ...LEGEND AQ...LEGEND
    python tools/sweep_attack.py --mode arena_legend --codes-file my_codes.txt --seeds 3

输出：加权/非加权通吃率、Wilson 95% 区间、>=50% / >=70% 覆盖守阵数、最克/最怕守阵、
AQ...LEGEND 阵型代码与两条强制红线。

退出码：0 正常；1 参数或运行错误；2 没有可评估的合法攻阵。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim import arena_config                                  # noqa: E402
from aoqi_sim import recommend_candidates as cand_mod              # noqa: E402
from aoqi_sim import recommend_eval as eval_mod                    # noqa: E402
from aoqi_sim import recommend_sweep as sweep_mod                  # noqa: E402


def _log(text):
    sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), text))
    sys.stderr.flush()


def build_parser():
    parser = argparse.ArgumentParser(
        prog="sweep_attack.py",
        description="通用攻阵批量扫榜（模拟参考：Wilson 95% 区间 + 相对排序，不承诺真实胜率）")
    parser.add_argument("--capture-dir", default=os.path.join(ROOT, "capture"),
                        help="采集目录（默认 <仓库>/capture）")
    parser.add_argument("--capture-file", default=None,
                        help="只读该采集文件（相对 capture 目录的路径或文件名）")
    parser.add_argument("--mode", default="all",
                        help="守阵筛选：all / arena_classic / arena_legend / ranked（也认 classic、legend、5+1、rank 别名）")
    parser.add_argument("--weight", default="rank",
                        choices=list(sweep_mod.WEIGHT_MODES),
                        help="加权模式：rank（1/sqrt(名次)）/ power（守阵总战力）/ uniform（均权）")
    parser.add_argument("--codes", action="append", default=None,
                        help="自定义 AQ…LEGEND 阵型代码（可多次传，逗号分隔也认；留空则用模板库）")
    parser.add_argument("--codes-file", default=None,
                        help="阵型代码文件（每行一个 AQ…LEGEND，或 JSON 数组/对象）")
    parser.add_argument("--max-candidates", type=int, default=5,
                        help="自动模板候选的套数（默认 5；给 --codes 时是可用代码上限）")
    parser.add_argument("--max-opponents", type=int, default=None,
                        help="守阵上限（默认全部；快速冒烟可用 10–30）")
    parser.add_argument("--seeds", type=int, default=sweep_mod.DEFAULT_SEEDS,
                        help="每套攻阵 × 每条守阵的种子数（默认 %d）" % sweep_mod.DEFAULT_SEEDS)
    parser.add_argument("-j", "--jobs", type=int, default=None,
                        help="Worker 进程数（默认 min(核数-1, 8)；1 = 单进程）")
    parser.add_argument("--affix", type=int, default=None,
                        help="我方阵型加成 0–9（默认与每条守阵同款，对称口径）")
    parser.add_argument("--top", type=int, default=10, help="终端展示前 N 套攻阵（默认 10）")
    parser.add_argument("--top-k", type=int, default=sweep_mod.DEFAULT_TOP_K,
                        help="每套攻阵列出的最克/最怕守阵条数（默认 %d）"
                             % sweep_mod.DEFAULT_TOP_K)
    parser.add_argument("--query", default=None, help="守阵关键字（名称/UID/任务/精灵 ID）")
    parser.add_argument("--ban-species", nargs="*", default=None, type=int,
                        help="禁用精灵/本体 raceId（皮肤与本体互相归并）")
    parser.add_argument("--ban-heroes", nargs="*", default=None, type=int,
                        help="禁用英雄技 ID")
    parser.add_argument("--ban-psychics", nargs="*", default=None, type=int,
                        help="禁用通灵技 ID")
    parser.add_argument("--rules-path", default=None,
                        help="禁选配置 JSON 路径（默认 capture/recommend-rules.json；按模式自动合并）")
    parser.add_argument("--no-saved-bans", action="store_true",
                        help="不合并配置文件里的默认禁选，只用命令行给的")
    parser.add_argument("--cache", default=None, help="离线资源缓存目录（默认 <仓库>/cache）")
    parser.add_argument("--online", action="store_true", help="允许按官方清单联网刷新资源")
    parser.add_argument("--json", action="store_true", help="把结构化结果打印到 stdout（不打印排行榜）")
    parser.add_argument("--out", default=None, help="把结构化结果写到该 JSON 路径")
    parser.add_argument("--quiet", action="store_true", help="不打印进度行")
    return parser


def collect_codes(args):
    codes = []
    for group in args.codes or ():
        for part in str(group or "").replace("\n", ",").split(","):
            text = part.strip()
            if text and text not in codes:
                codes.append(text)
    if args.codes_file:
        extra, errors = cand_mod.load_template_codes(args.codes_file, (), None)
        for item in extra:
            if item not in codes:
                codes.append(item)
        for error in errors or ():
            _log("代码文件提示：%s" % error)
    return codes


def _progress(payload):
    total = payload.get("total") or 0
    done = payload.get("done") or 0
    percent = payload.get("percent") or 0.0
    _log("%s %d/%d（%.1f%%，%.1f s）%s"
         % (payload.get("phase") or "-", done, total, percent,
            payload.get("elapsed_s") or 0.0, payload.get("message") or ""))


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        mode = sweep_mod.normalize_sweep_mode(args.mode, default=sweep_mod.MODE_ALL)
    except arena_config.ModeRuleError as exc:
        _log("模式不合法：%s" % exc)
        return 1
    codes = collect_codes(args)
    bans = arena_config.BanList(args.ban_species or (), args.ban_heroes or (),
                                args.ban_psychics or ())
    try:
        context = eval_mod.load_context(cache_dir=args.cache, program_dir=ROOT,
                                        roster_path=os.path.join(ROOT, "output", "roster.json"),
                                        offline=not args.online,
                                        log=(lambda text: None) if args.quiet else _log)
    except Exception as exc:                                  # noqa: BLE001 - 资源不可用要给人话
        _log("资源加载失败：%s" % exc)
        return 1
    # sweep() 内部按 use_saved_bans 合并持久化禁选（显式 bans 叠加）；规则文件路径显式传入
    try:
        result = sweep_mod.sweep(
            context=context, capture_dir=args.capture_dir, mode=mode,
            weight_mode=args.weight, codes=codes, max_candidates=args.max_candidates,
            max_opponents=args.max_opponents, seeds=args.seeds, workers=args.jobs,
            affix=args.affix, top_k=args.top_k, capture_file=args.capture_file,
            query=args.query, cache_dir=args.cache, program_dir=ROOT,
            roster_path=os.path.join(ROOT, "output", "roster.json"),
            offline=not args.online, log=None if args.quiet else _log,
            bans=bans, rules_path=args.rules_path,
            use_saved_bans=not args.no_saved_bans,
            progress_cb=None if args.quiet else _progress)
    except Exception as exc:                                  # noqa: BLE001
        if os.environ.get("SWEEP_DEBUG"):
            raise
        _log("扫榜失败：%s：%s" % (type(exc).__name__, exc))
        return 1
    if args.out:
        path = sweep_mod.write_report(result, args.out)
        _log("结构化结果已写入：%s" % path)
    if args.json:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1, default=str) + "\n")
    else:
        sys.stdout.write(sweep_mod.format_report(result, top=args.top) + "\n")
    sys.stdout.flush()
    return 0 if result.get("candidates") else 2


if __name__ == "__main__":
    sys.exit(main())
