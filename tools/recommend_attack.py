# -*- coding: utf-8 -*-
"""命令行入口：针对当前读入的守阵，从背包生成并评估 Top-N 合法攻阵（Phase 1 + Phase 2）。

    python tools/recommend_attack.py                       # 自动挑一条带排位防御之力的守阵
    python tools/recommend_attack.py --capture-file arena-merged.json --capture-index 0
    python tools/recommend_attack.py --opponent-json tmp/opponent.json --scene 排位赛
    python tools/recommend_attack.py --templates my_codes.txt --preset fast -j 8 --verify
        [--max-candidates 100] [--coarse-seeds 3] [--fine-top-k 20] [--fine-seeds 20]
        [--seed-base 0] [--top 10] [--affix N] [--json-out report.json]

Phase 2（启发式局部搜索 / 防过拟合独立验证 / 人工基线对照）：

    python tools/recommend_attack.py --preset standard --holdout-seeds 30 --holdout-seed-start 1000
        [--no-search] [--search-rounds 2] [--search-elites 8]
        [--search-position-swaps 16] [--search-counter-subs 12] [--search-skill-switches 10]
        [--search-crossover 10]
        [--baseline-codes AQ…LEGEND AQ…LEGEND] [--baseline-file baselines.txt]
        [--compare-template-baseline]

输出：守阵摘要（含场景与排位防御之力）、候选生成统计、局部搜索遥测、粗筛/精评/总耗时、
Top-N 表（胜率、Wilson 95% 区间、rank_score、场均回合/存活、惩罚、AQ…LEGEND 代码与往返校验）、
独立 holdout 验证（Top3 vs 纯模板基线 Top3）与人工基线对照，以及两条强制红线声明。

退出码：0 正常；1 参数或运行错误；2 没有生成任何合法候选。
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

from aoqi_sim import recommend                                    # noqa: E402
from aoqi_sim import recommend_candidates as cand_mod             # noqa: E402
from aoqi_sim import recommend_eval as ev                         # noqa: E402
from aoqi_sim import recommend_search as search_mod               # noqa: E402


def _log(text):
    sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), text))
    sys.stdout.flush()


def build_parser():
    parser = argparse.ArgumentParser(
        prog="recommend_attack.py",
        description="针对守阵推荐 Top-N 合法攻阵（模拟参考：Wilson 95% 区间 + 相对排序）")
    source = parser.add_argument_group("守阵来源")
    source.add_argument("--capture-dir", default=os.path.join(ROOT, "capture"),
                        help="采集目录（默认 <仓库>/capture）")
    source.add_argument("--capture-file", default=None,
                        help="只读该采集文件（相对 capture 目录的路径或文件名）")
    source.add_argument("--capture-index", type=int, default=None,
                        help="守阵列表里的序号（0 起；配合 --capture-file 指定某条守阵）")
    source.add_argument("--task", default=None,
                        help="只看某个任务：paiwei / classic-zone1 … legend-zone3")
    source.add_argument("--uid", type=int, default=None, help="按对手 uid 选守阵")
    source.add_argument("--name", default=None, help="按玩家名选守阵")
    source.add_argument("--opponent-json", default=None,
                        help="直接给一份对手 JSON（守阵消息/采集守阵/opponent dict 都可以）")
    source.add_argument("--scene", default=None,
                        choices=["排位赛", "经典竞技场", "传奇竞技场"],
                        help="场景（默认按守阵来源自动判定：排位赛 / 竞技场）")
    rules = parser.add_argument_group("Phase 4 模式与禁用名单")
    rules.add_argument("--mode", default=None,
                       help="模式：arena_classic / arena_legend / ranked（也认 classic、legend、5+1、rank 等别名；给定时自动推导场景并硬校验 5+1 主力上限）")
    rules.add_argument("--ban-species", nargs="*", default=None, type=int,
                       help="禁用精灵/本体 raceId（皮肤与本体互相归并）")
    rules.add_argument("--ban-heroes", nargs="*", default=None, type=int,
                       help="禁用英雄技 ID")
    rules.add_argument("--ban-psychics", nargs="*", default=None, type=int,
                       help="禁用通灵技 ID")
    rules.add_argument("--rules-path", default=None,
                       help="禁选配置 JSON 路径（默认 capture/recommend-rules.json；--mode 时自动合并）")
    rules.add_argument("--no-saved-bans", action="store_true",
                       help="不合并配置文件里的默认禁选，只用命令行给的")
    source.add_argument("--affix", type=int, default=None,
                        help="我方阵型加成 0–9（默认与守阵相同，对称口径）")
    args_group = parser.add_argument_group("候选与预算")
    args_group.add_argument("--roster", default=os.path.join(ROOT, "output", "roster.json"),
                            help="背包导出（默认 output/roster.json）")
    args_group.add_argument("--templates", default=None,
                            help="本人常用阵型代码文件（每行一个 AQ…LEGEND，或 JSON 数组/对象）")
    args_group.add_argument("--user-codes", nargs="*", default=None,
                            help="直接给阵型代码（可多个）")
    args_group.add_argument("--preset", default="standard", choices=list(cand_mod.PRESET_NAMES),
                            help="预算档位（默认 standard）")
    args_group.add_argument("--max-candidates", type=int, default=None, help="候选上限（默认按档位）")
    args_group.add_argument("--coarse-seeds", type=int, default=None, help="粗筛种子数")
    args_group.add_argument("--fine-top-k", type=int, default=None, help="进入精评的套数")
    args_group.add_argument("--fine-seeds", type=int, default=None, help="精评累计种子数")
    args_group.add_argument("--seed-base", type=int, default=None, help="种子起点（默认 0）")
    args_group.add_argument("--no-substitute", action="store_true",
                            help="守阵迁移时不允许用同职责精灵替换缺失本体")
    # R2-REC-1（2026-12-05）：粗筛分块早停。默认跟档位（fast 开 / standard、deep 关）；
    # 这里给显式覆盖开关，便于「同一次实验里关掉早停跑全量广度」做 A/B。
    args_group.add_argument("--coarse-early-stop", dest="coarse_early_stop",
                            action="store_true", default=None,
                            help="强制开启粗筛分块早停（默认 fast 档开、standard/deep 关）")
    args_group.add_argument("--no-coarse-early-stop", dest="coarse_early_stop",
                            action="store_false", default=None,
                            help="强制关闭粗筛分块早停（跑完整候选池）")
    args_group.add_argument("--top", type=int, default=10, help="展示 Top-N（默认 10）")
    args_group.add_argument("-j", "--jobs", type=int, default=None,
                            help="Worker 进程数（默认 min(核数 - 1, 16)；1 = 单进程同步执行）")
    args_group.add_argument("--json-out", default=None, help="把结构化报告写到该路径")
    args_group.add_argument("--verify", action="store_true",
                            help="对 Top-N 做 pvp_input 合法性复验与阵型代码往返复验")
    args_group.add_argument("--verify-seeds", type=int, default=8,
                            help="复验时逐场对比的种子数（默认 8）")
    args_group.add_argument("--benchmark-dir", default=None,
                            help="真实 PVP 战报基准目录（默认 <仓库>/data/pvp_benchmarks；"
                                 "本地存在 index.json 时自动把其中的我方胜阵纳入候选来源 C）")
    args_group.add_argument("--no-benchmark-templates", action="store_true",
                            help="关闭「真实战报胜阵入池」（默认在本地存在 data/pvp_benchmarks 时开启）")
    args_group.add_argument("--cache", default=None, help="离线资源缓存目录（默认 <仓库>/cache）")
    args_group.add_argument("--online", action="store_true", help="允许按官方清单联网刷新资源")
    # R3-1（2026-12-05）：上下文快照缓存与共享内存分发。
    args_group.add_argument("--no-context-cache", dest="context_cache", action="store_false",
                            default=True,
                            help="关闭磁盘上下文快照缓存（默认开启：官方静态解析结果带版本指纹落盘，worker 不再各自重解析 SWF）")
    args_group.add_argument("--context-cache-dir", default=None,
                            help="上下文快照目录（默认 <cache>/sim-context-cache）")
    args_group.add_argument("--clear-context-cache", action="store_true",
                            help="先删除磁盘上下文快照再运行（资源更新后排障用）")
    # R3-2：难度自适应搜索（默认开启；--no-adaptive-search 做 A/B 对照）
    args_group.add_argument("--no-adaptive-search", dest="adaptive_search",
                            action="store_false", default=True,
                            help="关闭难度自适应搜索预算（hard/saturated 分档与配额覆写）")
    # R3-3：守阵级真实战报信任校验块（默认有历史战报就输出；该开关强制查一次）
    args_group.add_argument("--benchmark-holdout", action="store_true",
                            help="强制输出守阵级真实战报信任块（没有历史对局时给出 available=false 说明）")
    args_group.add_argument("--quiet", action="store_true", help="不打印进度行")

    search = parser.add_argument_group("Phase 2 局部搜索")
    search.add_argument("--no-search", action="store_true",
                        help="关闭局部搜索，回归纯模板库基线（A/B 对比用）")
    search.add_argument("--search-rounds", type=int, default=None,
                        help="局部搜索轮数（默认按档位：fast 1 / standard 2 / deep 3）")
    search.add_argument("--search-elites", type=int, default=None,
                        help="每轮参战精英数（默认按档位：fast 4 / standard 8 / deep 10）")
    search.add_argument("--search-position-swaps", type=int, default=None,
                        help="每轮站位微调配额（跨精英合计）")
    search.add_argument("--search-counter-subs", type=int, default=None,
                        help="每轮单卡对策替换配额")
    search.add_argument("--search-skill-switches", type=int, default=None,
                        help="每轮技能与属性切换配额")
    search.add_argument("--search-crossover", type=int, default=None,
                        help="每轮精英交叉配额（deep 档默认开启）")

    validation = parser.add_argument_group("Phase 2 独立验证与基线")
    validation.add_argument("--holdout-seeds", type=int, default=0,
                            help="独立验证种子数（默认 0 = 不做 holdout；与搜索期种子必须不交）")
    validation.add_argument("--holdout-seed-start", type=int, default=1000,
                            help="独立验证种子起点（默认 1000）")
    validation.add_argument("--compare-template-baseline", action="store_true",
                            help="在 holdout 上额外对比纯模板基线 Top3（默认在开启搜索时也会算）")
    validation.add_argument("--baseline-codes", nargs="+", default=None,
                            help="人工基线阵型代码（可多套，AQ…LEGEND）")
    validation.add_argument("--baseline-file", default=None,
                            help="人工基线代码文件（每行一个 AQ…LEGEND，或 JSON 数组/对象）")
    validation.add_argument("--baseline-affix", default=recommend.BASELINE_AFFIX_PRESERVE,
                            choices=list(recommend.BASELINE_AFFIX_MODES),
                            help="人工基线阵容加成的评估口径：preserve（默认，保留每条码自身的 a）"
                                 "或 match-opponent（统一改写成本次评估的 affix，旧行为）")
    validation.add_argument("--comparable-tolerance", type=float, default=0.05,
                            help="人工基线「强度相近」容差（默认 0.05，即 5 个百分点）")
    return parser


def load_opponent(path):
    """读 --opponent-json：守阵消息、采集守阵或 opponent dict 都能用。"""
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if isinstance(data, list):
        if not data:
            raise ValueError("对手 JSON 是空列表：%s" % path)
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError("对手 JSON 应为对象：%s" % path)
    return data


def search_overrides(args):
    """命令行逐项覆写 → search_budget（只把真的给了值的键传下去）。"""
    mapping = {"position_swap": args.search_position_swaps,
               "counter_sub": args.search_counter_subs,
               "skill_switch": args.search_skill_switches,
               "crossover": args.search_crossover}
    return dict((key, value) for key, value in mapping.items() if value is not None)


def resolve_benchmark_dir(args):
    """`--benchmark-dir` / `--no-benchmark-templates` → 实际要用的战报基准目录（None = 不用）。

    默认行为：本地存在 `<仓库>/data/pvp_benchmarks/index.json` 就自动纳入真实胜阵；
    显式 `--no-benchmark-templates` 关掉；`--benchmark-dir` 覆盖默认位置（指向没有 index.json
    的目录时返回 None，让 `recommend` 退回纯模板 + 守阵迁移，不报错）。
    """
    if getattr(args, "no_benchmark_templates", False):
        return None
    explicit = getattr(args, "benchmark_dir", None)
    candidate = os.path.abspath(explicit or os.path.join(ROOT, "data", "pvp_benchmarks"))
    if not os.path.isfile(os.path.join(candidate, "index.json")):
        if explicit:
            _log("战报基准目录里没有 index.json，已跳过来源 C：%s" % candidate)
        return None
    return candidate


def main(argv=None):
    args = build_parser().parse_args(argv)
    progress = (lambda text: None) if args.quiet else _log
    # R2-REC-1（2026-12-05）：**不再在 CLI 里预加载资源**。旧写法先在主进程 load_context
    # （约 12 s），再进 recommend() 建 worker 池、让每个 worker 各加载一次（又约 12 s），
    # 两段完全是串行的。现在交给 recommend()：先建池（worker 立刻开始加载），再让主进程
    # 加载自己那份——两段重叠，fast 档实测省掉一整次资源加载。
    context = None
    if getattr(args, "clear_context_cache", False):
        removed = ev.clear_disk_context_cache(
            cache_dir=args.cache, program_dir=ROOT,
            override=args.context_cache_dir)
        progress("已清理上下文快照：%d 个文件" % len(removed))
    benchmark_dir = resolve_benchmark_dir(args)
    if benchmark_dir:
        progress("真实战报胜阵入池：%s" % benchmark_dir)
    opponent = None
    if args.opponent_json:
        try:
            opponent = load_opponent(args.opponent_json)
        except (OSError, ValueError) as exc:
            _log("对手 JSON 读取失败：%s" % exc)
            return 1
    try:
        report = recommend.recommend(
            context=context, opponent=opponent, scene_name=args.scene,
            # REC-2-2（2026-12-05）：`--opponent-json` 时**不再把 `--capture-dir` 丢掉**。
            # 旧写法 `capture_dir=None if opponent is not None else args.capture_dir` 让
            # 「指定守阵 JSON + 同时用守阵库迁移」这个最常见的组合彻底失效：来源 B 恒为 0，
            # 候选池永远只剩本人模板 + 战报胜阵（今日两场实测 source_b=0/13）。
            # 守阵库只是**候选来源**，与「本次打哪个守阵」无关，两者必须能同时给。
            capture_dir=args.capture_dir,
            capture_file=args.capture_file, capture_index=args.capture_index,
            task=args.task, uid=args.uid, name=args.name,
            template_codes=list(args.user_codes or ()), template_file=args.templates,
            preset=args.preset, workers=args.jobs, top=args.top, verify=args.verify,
            verify_seeds=args.verify_seeds,
            allow_substitute=not args.no_substitute, affix=args.affix,
            mode=args.mode, banned_species=args.ban_species or (),
            banned_heroes=args.ban_heroes or (), banned_psychics=args.ban_psychics or (),
            rules_path=args.rules_path, use_saved_bans=not args.no_saved_bans,
            max_candidates=args.max_candidates, coarse_seeds=args.coarse_seeds,
            fine_top_k=args.fine_top_k, fine_seeds=args.fine_seeds, seed_base=args.seed_base,
            enable_search=not args.no_search, search_rounds=args.search_rounds,
            search_elites=args.search_elites, search_budget=search_overrides(args),
            holdout_seeds=args.holdout_seeds, holdout_seed_start=args.holdout_seed_start,
            baseline_codes=args.baseline_codes, baseline_file=args.baseline_file,
            baseline_affix=args.baseline_affix,
            compare_template_baseline=args.compare_template_baseline,
            comparable_tolerance=args.comparable_tolerance,
            benchmark_dir=benchmark_dir,
            # R2-REC-1：资源加载下沉到 recommend()（与 worker 池预热重叠），
            # `--cache/--roster/--online` 逐项透传，离线/联网口径与旧写法一致。
            cache_dir=args.cache, program_dir=ROOT, roster_path=args.roster,
            offline=not args.online,
            # R2-REC-1：粗筛分块早停（None = fast 开 / standard、deep 关）
            coarse_early_stop=args.coarse_early_stop,
            # R3-1：上下文快照缓存（默认开；--no-context-cache / --context-cache-dir 覆盖）
            use_context_cache=bool(getattr(args, "context_cache", True)),
            context_cache_override=getattr(args, "context_cache_dir", None),
            # R3-2 / R3-3：难度自适应搜索与守阵级真实战报信任块
            adaptive_search=bool(getattr(args, "adaptive_search", True)),
            benchmark_holdout=bool(getattr(args, "benchmark_holdout", False)),
            progress=progress)
    except Exception as exc:                              # noqa: BLE001 - 命令行要给人话而不是栈
        if os.environ.get("RECOMMEND_DEBUG"):
            raise
        _log("推荐失败：%s：%s" % (type(exc).__name__, exc))
        return 1
    text = recommend.format_report(report, top=args.top)
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
    if args.json_out:
        recommend.write_report(report, args.json_out)
        _log("结构化报告已写入：%s" % os.path.abspath(args.json_out))
    if not report.get("ok"):
        return 2
    verify = report.get("verify")
    if verify and not verify.get("all_ok"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
