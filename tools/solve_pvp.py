# -*- coding: utf-8 -*-
"""PVP 统一求解命令行入口（M2：单守阵 pymoo 求解；M3 预留环境池）。

    # 默认：pymoo NSGA-II 打一条排位守阵
    python tools/solve_pvp.py

    # 指定守阵 + 预算档位 + 独立验证
    python tools/solve_pvp.py --task paiwei --capture-index 0 --preset standard \
        --holdout-seeds 30 --holdout-seed-start 1000 --top 5 -j 8

    # 零模板冷启动（关掉模板库与守阵迁移，纯 CP-SAT + pymoo 从背包搜）
    python tools/solve_pvp.py --zero-template --preset standard

输出：守阵摘要、求解器/预算/仿真场次（同预算审计）、Top-N 合法阵型表（胜率、Wilson 95%
区间、稳健性、先手率、AQ…LEGEND 代码）、holdout 独立验证，以及**两条强制红线声明**。

退出码：0 正常；1 参数或运行错误；2 没有搜出任何合法候选。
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

from aoqi_sim import arena_config                                # noqa: E402
from aoqi_sim.solver import dependency_report, install_hint       # noqa: E402
from aoqi_sim.solver import engine_pymoo, runner                  # noqa: E402

#: 支持的求解器后端（旧版局部搜索已移除，全部走 aoqi_sim.solver）
SOLVERS = ("map_elites", "pyribs", "pymoo", "pymoo_nsga2", "pymoo_ga")
#: 目标类型：single（单守阵破阵）/ pool（环境守阵池通用强阵 + 互补阵容包）
TARGETS = ("single", "pool")

#: 单守阵（--target single）认的后端（环境池专属的 map_elites / pyribs 在这里没有意义）
SINGLE_SOLVERS = ("pymoo", "pymoo_nsga2", "pymoo_ga")

#: 环境池（--target pool）认的后端
POOL_SOLVERS = ("map_elites", "pyribs", "pymoo", "pymoo_nsga2", "pymoo_ga")


def _log(text):
    sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), text))
    sys.stdout.flush()


def build_parser():
    parser = argparse.ArgumentParser(
        prog="solve_pvp.py",
        description="PVP 统一求解器：pymoo NSGA-II 定向破阵（模拟参考：Wilson 95% 区间 + "
                    "相对排序，不承诺真实胜率）")
    target = parser.add_argument_group("目标")
    target.add_argument("--target", default="single", choices=list(TARGETS),
                        help="求解目标：single（单守阵破阵，默认）/ pool（环境守阵池通用强阵 + "
                             "2~3 套互补阵容包）")
    source = parser.add_argument_group("守阵来源")
    source.add_argument("--capture-dir", default=os.path.join(ROOT, "capture"),
                        help="采集目录（默认 <仓库>/capture）")
    source.add_argument("--capture-file", default=None,
                        help="只读该采集文件（相对 capture 目录的路径或文件名）")
    source.add_argument("--capture-index", type=int, default=None,
                        help="守阵列表里的序号（0 起）")
    source.add_argument("--task", default=None,
                        help="只看某个任务：paiwei / classic-zone1 … legend-zone3")
    source.add_argument("--uid", type=int, default=None, help="按对手 uid 选守阵")
    source.add_argument("--name", default=None, help="按玩家名选守阵")
    source.add_argument("--opponent-json", default=None,
                        help="直接给一份对手 JSON（守阵消息/采集守阵/opponent dict 都可以）")
    source.add_argument("--scene", default=None,
                        choices=["排位赛", "经典竞技场", "传奇竞技场"],
                        help="场景（默认按守阵来源自动判定）")

    solver = parser.add_argument_group("求解器与预算")
    solver.add_argument("--solver", default=None, choices=list(SOLVERS),
                        help="求解器后端：single 默认 pymoo（NSGA-II）；pool 默认 map_elites"
                             "（pyribs MAP-Elites）；也认 pyribs / pymoo_ga")
    solver.add_argument("--preset", default="standard",
                        choices=list(engine_pymoo.PRESET_NAMES),
                        help="预算档位（默认 standard）")
    solver.add_argument("--pop-size", type=int, default=None, help="NSGA-II 种群规模")
    solver.add_argument("--n-gen", type=int, default=None, help="进化代数")
    solver.add_argument("--max-sim-calls", type=int, default=None,
                        help="仿真场次硬上限（与旧版 A/B 同预算对标时使用）")
    solver.add_argument("--max-rounds", type=int, default=None,
                        help="引擎回合上限（默认引擎自带的 20）")
    solver.add_argument("--zero-template", action="store_true",
                        help="零模板冷启动：关掉模板库与守阵迁移，纯 CP-SAT + pymoo 从背包搜")
    solver.add_argument("--warm-ratio", type=float, default=None,
                        help="热启动占比（默认 0.5；--zero-template 时无效）")
    solver.add_argument("--rng-seed", type=int, default=None, help="求解器随机种子")
    solver.add_argument("--seed-base", type=int, default=None, help="搜索期种子起点（默认 0）")
    solver.add_argument("--affix", type=int, default=None,
                        help="我方阵型加成 0–9（默认与守阵相同，对称口径）")
    solver.add_argument("--templates", default=None,
                        help="本人常用阵型代码文件（每行一个 AQ…LEGEND）")
    solver.add_argument("--user-codes", nargs="*", default=None,
                        help="直接给阵型代码（可多个）")
    solver.add_argument("--benchmark-dir", default=None, metavar="DIR",
                        help="真实战报胜阵目录（默认 <仓库>/data/pvp_benchmarks；"
                             "今日与近期实战赢阵会进入热启动池）")
    solver.add_argument("--no-benchmark", dest="no_benchmark", action="store_true",
                        default=False,
                        help="不读战报胜阵与守阵高频先验（纯模板 + 守阵迁移）")
    # 扫榜口径的两个别名：与 --user-codes / --weight-mode 共用同一个 dest，
    # 前端脚本与既有单测不必改参数名。
    solver.add_argument("--codes", action="append", default=None,
                        help="直接给阵型代码（可重复；与 --user-codes 等价，每项可用逗号分隔多个）")
    solver.add_argument("--weight", dest="weight", default="rank",
                        choices=["rank", "power", "uniform"],
                        help="守阵权重口径：rank（1/√名次，默认）/ power（守阵战力）/ uniform（均权）")

    rules = parser.add_argument_group("约束")
    # --mode 默认 all：与 sweep／前端「不限模式」同口径；传给求解器前再归一化
    # （all → None，legend → arena_legend），绝不把 all 直接丢给 normalize_mode。
    rules.add_argument("--mode", default="all",
                       help="模式：all（默认，不限）/ arena_classic / arena_legend / ranked（也认别名）")
    rules.add_argument("--must-include", nargs="*", default=None, type=int,
                       help="必带精灵/本体 raceId（皮肤自动归并到本体）")
    rules.add_argument("--speed-margin-min", type=float, default=None,
                       help="先手速度余量下限（我方全队速度 − 敌方 ≥ 该值）")
    rules.add_argument("--ban-species", nargs="*", default=None, type=int,
                       help="禁用精灵/本体 raceId")
    rules.add_argument("--ban-heroes", nargs="*", default=None, type=int,
                       help="禁用英雄技 ID")
    rules.add_argument("--ban-psychics", nargs="*", default=None, type=int,
                       help="禁用通灵技 ID")
    rules.add_argument("--no-saved-bans", dest="no_saved_bans", action="store_true",
                       default=False,
                       help="不合并按模式持久化的禁用名单（默认合并，与扫榜一致）")

    validation = parser.add_argument_group("验证与输出")
    # 2026-12-09：默认从 None 改成**继承求解器 preset**（standard 10 / deep 16 / fast 0）；
    # 显式传 0 才是关闭。这样 CLI 默认调用第一次拥有独立验证集，
    # 而「显式 0 关闭」的老用法 100% 不变。
    validation.add_argument("--holdout-seeds", type=int, default=None,
                            help="独立验证种子数（默认继承预算档位：standard 10 / deep 16 /"
                                 " fast 0；显式 0 = 不做 holdout；与搜索期种子必须不交）")
    validation.add_argument("--holdout-seed-start", type=int, default=1000,
                            help="独立验证种子起点（默认 1000）")
    validation.add_argument("--top", type=int, default=10, help="展示 Top-N（默认 10）")
    validation.add_argument("-j", "--jobs", "--workers", dest="jobs", type=int, default=None,
                            help="Worker 进程数（默认 min(核数 - 1, 16)；1 = 单进程）")
    validation.add_argument("--json-out", default=None, help="把结构化报告写到该路径")
    validation.add_argument("--cache", default=None, help="离线资源缓存目录（默认 <仓库>/cache）")
    validation.add_argument("--roster", default=os.path.join(ROOT, "output", "roster.json"),
                            help="背包导出（默认 output/roster.json）")
    validation.add_argument("--online", action="store_true", help="允许按官方清单联网刷新资源")
    validation.add_argument("--no-context-cache", dest="context_cache", action="store_false",
                            default=True, help="关闭磁盘上下文快照缓存")
    validation.add_argument("--context-cache-dir", default=None, help="上下文快照目录")
    validation.add_argument("--quiet", action="store_true", help="不打印进度行")
    validation.add_argument("--experience-log", dest="experience_log", action="store_true",
                            default=True,
                            help="把求解结果结构化追加到 data/pvp_experience/index.jsonl"
                                 "（默认开；供计划 2 的深度学习训练集使用）")
    validation.add_argument("--no-experience-log", dest="experience_log",
                            action="store_false",
                            help="关闭经验池落盘（纯内存跑一次，不写任何文件）")
    validation.add_argument("--experience-dir", default=None, metavar="DIR",
                            help="经验池目录（默认 <仓库>/data/pvp_experience；"
                                 "记录追加到该目录的 index.jsonl，运行摘要落 runs/<job_id>.json）")

    pool = parser.add_argument_group("环境守阵池（--target pool）")
    # --weight-mode 与 --weight 是同一个口径的两个拼法（前者沿用 solve_pool 的字段名，
    # 后者是扫榜脚本的习惯写法）；两者都没给时默认 rank。
    pool.add_argument("--weight-mode", dest="weight_mode", default=None,
                      choices=["rank", "power", "uniform"],
                      help="守阵权重口径：rank（1/√名次，默认）/ power（守阵战力）/ uniform（均权）；"
                           "与 --weight 等价")
    pool.add_argument("--anchor-size", type=int, default=None,
                      help="锚点守阵池规模（分层抽样，默认按档位 12/18/20）")
    pool.add_argument("--portfolio-size", type=int, default=3,
                      # 上限与 recommend_jobs.PORTFOLIO_SIZE_RANGE（1..6）统一：
                      # CLI 自己再收窄成 1~3 会让两层说法不一致（P1-9）
                      help="互补阵容包套数 1~6（默认 3）")
    pool.add_argument("--max-opponents", type=int, default=None,
                      help="全量守阵池上限（默认全部；快速冒烟可用 20~40）")
    pool.add_argument("--query", default=None,
                      help="守阵关键字筛选（名称/UID/任务/精灵 ID）")
    pool.add_argument("--iterations", type=int, default=None,
                      help="MAP-Elites 进化代数（仅 map_elites/pyribs）")
    pool.add_argument("--batch-size", type=int, default=None,
                      help="每代候选批大小（仅 map_elites/pyribs）")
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


def solver_overrides(args):
    """命令行逐项覆写 → 求解器参数（只把真的给了值的键传下去）。"""
    mapping = {"pop_size": args.pop_size, "n_gen": args.n_gen,
               "max_sim_calls": args.max_sim_calls, "max_rounds": args.max_rounds,
               "warm_ratio": args.warm_ratio, "rng_seed": args.rng_seed,
               "seed_base": args.seed_base}
    return dict((key, value) for key, value in mapping.items() if value is not None)


def weight_mode_of(args):
    """权重口径：--weight-mode（solve_pool 字段名）优先，其次 --weight，最后默认 rank。"""
    return str(getattr(args, "weight_mode", None) or getattr(args, "weight", None) or "rank")


def codes_of(args):
    """命令行阵型代码 → 去重保序的代码列表。

    两个来源合并：--user-codes（nargs=*，空格分隔）与 --codes（可重复，每项允许逗号
    分隔多个）。空项与重复项一律丢掉（同一套阵不需要注两次）。
    """
    out = []
    for chunk in list(args.user_codes or ()) + list(args.codes or ()):
        for part in str(chunk or "").replace("\n", ",").replace("，", ",").split(","):
            text = part.strip()
            if text and text not in out:
                out.append(text)
    return out


def resolve_mode(args):
    """命令行 --mode → 求解器认的规范模式（"all" → None）。

    all 是「不限模式」的 CLI 口径；求解器里 None 才是「不限制」，因此这里显式换算，
    不把 all 直接丢给 arena_config.normalize_mode（它只认三套竞技模式，收到 all 会抛
    ModeRuleError）。发生在两处：单守阵选阵与禁选合并。
    """
    text = str(getattr(args, "mode", "") or "").strip()
    if not text or text.lower() in ("all", "全部", "所有", "*"):
        return None
    return arena_config.normalize_mode(text)


def effective_bans(args):
    """命令行显式禁选 + 按模式持久化禁选 → 生效禁选（--no-saved-bans 时只用显式值）。

    与 recommend_sweep.sweep() 的合并口径一致：运行时覆写 > 持久化文件 > 空名单，
    再与显式三个 --ban-* 取并集。all 模式没有可持久化的模式键，只保留显式禁选。
    """
    explicit = arena_config.BanList(args.ban_species, args.ban_heroes, args.ban_psychics)
    mode = resolve_mode(args)
    if mode is None or getattr(args, "no_saved_bans", False):
        return explicit
    return arena_config.get_mode_bans(mode).merged(explicit)


def workers_of(args):
    """Worker 数：显式给值照用，否则按档位自动取。

    口径（与旧版 auto_workers 相同）：默认 min(核数 − 1, 16)；fast 档候选少，
    冷加载反而更划算，因此封顶 8。
    """
    if args.jobs is not None:
        return max(1, int(args.jobs))
    try:
        count = os.cpu_count() or 1
    except NotImplementedError:
        count = 1
    workers = max(1, min(int(count) - 1, 16))
    if args.preset == "fast":
        workers = min(workers, 8)
    return max(1, workers)


# ---------------------------------------------------------------- 终端展示

def _fmt_rate(value):
    """胜率 → 百分比文字（None 显示成「—」）。"""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "—"
    return "%.1f%%" % (100.0 * float(value))


def _fmt_interval(lower, upper):
    """Wilson 95% 区间文字。"""
    if not isinstance(lower, (int, float)) or not isinstance(upper, (int, float)):
        return "—"
    return "%.1f%%–%.1f%%" % (100.0 * float(lower), 100.0 * float(upper))


def _fmt_optional(value, template="%.2f"):
    """可选数值（None → 「—」）。"""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "—"
    return template % float(value)




def _detect_backend(report):
    """报告属于哪个后端 → `(后端名, 算法名)`。

    新求解器报告一定有 `evaluation.solver_backend`；取不到时退回报告 `params.solver`
    （CLI 自己传下去的），再取不到按 pymoo 记。**不硬编码假设**：先看显式字段。
    """
    evaluation = report.get("evaluation") or {}
    params = report.get("params") or {}
    backend = evaluation.get("solver_backend") or params.get("solver") or "pymoo"
    return str(backend), str(evaluation.get("algorithm") or "-")


def _defender_text(report):
    """守阵摘要文字 → `(名字, 单位数, 防御之力)`（新旧两套报告结构都能读）。"""
    defender = report.get("defender") or {}
    opponent = report.get("opponent") or {}
    name = defender.get("label") or opponent.get("name") or "?"
    units = defender.get("unit_count")
    if not isinstance(units, int):
        units = opponent.get("unit_count")
    buff = defender.get("defense_buff")
    if buff is None:
        buff = opponent.get("defense_buff")
    return str(name), (int(units) if isinstance(units, int) else 0), buff

def format_report(report, top=10):
    """结构化报告 → 终端文本（含两条强制红线，原样出现）。

    只渲染新求解器的报告结构：`defender` / `recommendations` /
    `evaluation.solver_backend`（旧版报告的 `opponent` / `evaluation.coarse…` 随旧版
    局部搜索一起移除，不再有第二套渲染分支）。
    """
    lines = []
    backend, algorithm = _detect_backend(report)
    params = report.get("params") or {}
    evaluation = report.get("evaluation") or {}
    name, units, buff = _defender_text(report)
    lines.append("=" * 78)
    lines.append("PVP 求解器（%s / %s）" % (backend, algorithm))
    lines.append("=" * 78)
    lines.append("守阵：%s  场景：%s  防御之力：%s  单位数：%s"
                 % (name, report.get("scene") or "?",
                    buff if buff is not None else "无", units))
    budget = evaluation.get("budget") or {}
    lines.append("预算档位：%s  Worker：%s  种群/代数：%s/%s  零模板：%s"
                 % (params.get("preset"), params.get("workers"),
                    budget.get("pop_size"), budget.get("n_gen"),
                    "是" if params.get("zero_template") else "否"))
    lines.append("仿真场次：%s（缓存复用 %s，上限 %s）  共享内存：%s  总耗时：%ss"
                 % (evaluation.get("sim_calls"), evaluation.get("cache_hits"),
                    evaluation.get("max_sim_calls") if evaluation.get("max_sim_calls")
                    is not None else "无",
                    "开" if evaluation.get("shm_enabled") else "关",
                    report.get("seconds")))
    screen = evaluation.get("warm_screen") or {}
    if screen.get("enabled"):
        lines.append("热启动粗筛：评估 %s 套 / 共 %s 套（预算 %s 场，最好胜率 %s）"
                     % (screen.get("evaluated"), screen.get("candidates"),
                        screen.get("budget"), _fmt_rate(screen.get("best_win_rate"))))
    warm = report.get("warm_start") or {}
    lines.append("热启动：候选 %s 套，转基因组 %s 套（失败 %s）"
                 % (warm.get("generated"), warm.get("converted"), warm.get("failed")))
    for text in report.get("warnings") or ():
        lines.append("⚠ %s" % text)
    lines.append("")
    source = report.get("recommendations") or report.get("top")
    rows = list(source or ())[:max(1, int(top or 10))]
    if not rows:
        lines.append("（没有搜出任何合法候选）")
    else:
        lines.append("Top-%d 合法阵型（模拟参考：Wilson 95%% 区间 + 相对排序）：" % len(rows))
        lines.append("  %-3s %-8s %-16s %-8s %-8s %-8s %-8s %s"
                     % ("#", "胜率", "Wilson 95%", "先手率", "稳健性", "均回合",
                        "最低存活", "来源"))
        for row in rows:
            lines.append("  %-3s %-8s %-16s %-8s %-8s %-8s %-8s %s"
                         % (row.get("rank"), _fmt_rate(row.get("win_rate")),
                            _fmt_interval(row.get("wilson_lower"), row.get("wilson_upper")),
                            _fmt_rate(row.get("first_side_rate")),
                            _fmt_optional(row.get("robustness"), "%.3f"),
                            _fmt_optional(row.get("avg_rounds"), "%.1f"),
                            row.get("worst_alive") if row.get("worst_alive") is not None
                            else "—", row.get("source") or "?"))
            extra = ["%2d/%2d 场" % (row.get("wins") or 0, row.get("total") or 0)]
            if int(row.get("errors") or 0):
                extra.append("报错 %d" % int(row.get("errors") or 0))
            if float(row.get("runaway_rate") or 0.0) > 0:
                extra.append("刷分 %.0f%%" % (100.0 * float(row.get("runaway_rate"))))
            if float(row.get("unsupported_avg") or 0.0) > 0:
                extra.append("不支持机制 %.1f 条/场" % float(row.get("unsupported_avg")))
            lines.append("       %s" % "，".join(extra))
            lines.append("       %s" % (row.get("formation_code") or "（无代码）"))
    holdout = report.get("holdout") or {}
    if holdout.get("enabled") or holdout.get("seeds"):
        lines.append("")
        seeds = holdout.get("seeds") or ()
        lines.append("独立验证（holdout 种子 %s–%s，共 %s 颗，与搜索期严格不交）："
                     % (holdout.get("seed_start") or (min(seeds) if seeds else "?"),
                        holdout.get("seed_end") or (max(seeds) if seeds else "?"),
                        len(seeds)))
        detail = holdout.get("rows") or ()
        for row in detail[:max(1, int(top or 10))]:
            lines.append("  #%-3s %-8s %-16s %2d/%2d 场  %s"
                         % (row.get("rank"), _fmt_rate(row.get("win_rate")),
                            _fmt_interval(row.get("wilson_lower"), row.get("wilson_upper")),
                            row.get("wins") or 0, row.get("total") or 0,
                            (row.get("formation_code") or row.get("code") or "")[:40]))
        if holdout.get("mean_top3_win_rate") is not None:
            lines.append("  Top-1 胜率 %s，Top-3 平均胜率 %s"
                         % (_fmt_rate(holdout.get("top1_win_rate")),
                            _fmt_rate(holdout.get("mean_top3_win_rate"))))
    elif "holdout" in report:
        lines.append("")
        lines.append("未启用独立种子 holdout 复核（holdout_seeds=0）：当前胜率只来自搜索期种子，"
                     "可能存在种子过拟合；需要复核时加 --holdout-seeds 30")
    pareto = report.get("pareto_front") or ()
    if pareto:
        lines.append("")
        lines.append("帕累托前沿 %d 套（f1=rank_score，f2=稳健性）：" % len(pareto))
        for entry in pareto[:5]:
            objectives = entry.get("objectives") or ()
            lines.append("  rank_score %s  稳健性 %s  %s"
                         % (_fmt_optional(objectives[0] if objectives else None, "%.4f"),
                            _fmt_optional(objectives[1] if len(objectives) > 1 else None,
                                          "%.4f"),
                            (entry.get("formation_code") or "")[:40]))
    lines.append("")
    lines.append("-" * 78)
    for text in report.get("redlines") or arena_config.REDLINES:
        lines.append(text)
    for text in report.get("disclaimers") or ():
        lines.append(text)
    return "\n".join(lines)




# ---------------------------------------------------------------- 环境守阵池（M3）

def _pool_format_report(report, top=10):
    """环境池报告 → 终端文本（单套最强通吃阵 + 互补阵容包 + Oracle 提升 + 两条红线）。"""
    from aoqi_sim import arena_config

    params = report.get("params") or {}
    evaluation = report.get("evaluation") or {}
    archive = report.get("archive_summary") or {}
    anchor = report.get("anchor_pool") or {}
    portfolio = report.get("portfolio") or {}
    lines = []
    lines.append("=" * 78)
    engine = ("pyribs MAP-Elites" if evaluation.get("engine") == "pyribs"
              else "pymoo 进化")
    lines.append("PVP 环境池求解器（%s / %s）"
                 % (evaluation.get("solver_backend") or params.get("solver"), engine))
    lines.append("=" * 78)
    lines.append("守阵池：%s 条（模式 %s，加权 %s）  锚点池：%s 条（%s 层）  Worker：%s"
                 % (report.get("total_opponents"), report.get("mode"),
                    report.get("weight_mode"), anchor.get("anchor_size"),
                    anchor.get("strata"), params.get("workers")))
    lines.append("预算档位：%s  互补阵容包：%s 套  零模板：%s"
                 % (params.get("preset"), params.get("portfolio_size"),
                    "是" if params.get("zero_template") else "否"))
    lines.append("仿真场次：%s（缓存复用 %s，上限 %s）  共享内存：%s  总耗时：%ss"
                 % (evaluation.get("sim_calls"), evaluation.get("cache_hits"),
                    evaluation.get("max_sim_calls") if evaluation.get("max_sim_calls")
                    is not None else "无",
                    "开" if evaluation.get("shm_enabled") else "关", report.get("seconds")))
    dims = list(archive.get("grid_dims") or ["?", "?"])
    if archive.get("enabled"):
        lines.append("MAP-Elites 网格：%s×%s = %s 格  覆盖 %.1f%%  精英 %s  QD %.4f  最高分 %.4f"
                     % (dims[0], dims[1], archive.get("cells"),
                        100.0 * float(archive.get("coverage") or 0.0),
                        archive.get("num_elites"), float(archive.get("qd_score") or 0.0),
                        float(archive.get("obj_max") or 0.0)))
    else:
        lines.append("MAP-Elites 网格：未启用（%s）" % (archive.get("reason") or "-"))
    for text in report.get("warnings") or ():
        lines.append("⚠ %s" % text)
    lines.append("")
    rows = list(report.get("ranking") or ())[:max(1, int(top or 10))]
    if not rows:
        lines.append("（没有搜出任何合法候选）")
    else:
        lines.append("环境池排行（模拟参考：Wilson 95% 区间 + 相对排序）：")
        lines.append("  %-3s %-8s %-16s %-6s %-6s %-7s %-7s %s"
                     % ("#", "加权通吃", "Wilson 95%", ">=50%", ">=70%", "尾部CVaR",
                        "无加权", "阵型代码"))
        for row in rows:
            lines.append("  %-3s %-8s %-16s %-6s %-6s %-7s %-7s %s"
                         % (row.get("rank"),
                            _fmt_rate(row.get("weighted_winrate")),
                            _fmt_interval(row.get("wilson_lower"),
                                          row.get("wilson_upper")),
                            "%d/%d" % (row.get("coverage_50") or 0,
                                       row.get("opponents_evaluated") or 0),
                            "%d/%d" % (row.get("coverage_70") or 0,
                                       row.get("opponents_evaluated") or 0),
                            _fmt_optional(row.get("tail_cvar"), "%.2f"),
                            _fmt_rate(row.get("unweighted_winrate")),
                            (row.get("formation_code") or "")[:44]))
    best = report.get("best_single") or (rows[0] if rows else None)
    if best:
        lines.append("")
        lines.append("单套最强通吃阵：#%s  加权通吃 %s  >=70%% 覆盖 %s/%s  非加权 %s"
                     % (best.get("rank"), _fmt_rate(best.get("weighted_winrate")),
                        best.get("coverage_70"), best.get("opponents_evaluated"),
                        _fmt_rate(best.get("unweighted_winrate"))))
        lines.append("  %s" % (best.get("formation_code") or ""))
    selected = portfolio.get("selected") or ()
    if selected:
        lines.append("")
        lines.append("互补阵容包（%d 套，贪心最大集合覆盖）：" % len(selected))
        for entry in selected:
            lines.append("  A 阵 #%s  加权通吃 %s  >=70%% 覆盖 %s/%s  边际新增覆盖 %s 条"
                         % (entry.get("rank"), _fmt_rate(entry.get("weighted_win_rate")),
                            entry.get("coverage_70_count"), portfolio.get("opponents"),
                            entry.get("marginal_coverage_gain")))
            lines.append("       %s" % (entry.get("formation_code") or ""))
            targets = entry.get("target_defenders") or ()
            if targets:
                lines.append("       主打守阵：%s"
                             % "；".join("%s（胜率 %s）"
                                        % (item.get("label") or item.get("defender_id"),
                                           _fmt_rate(item.get("win_rate")))
                                        for item in targets[:4]))
        lines.append("Oracle 联合覆盖：单套最佳 %.1f%%（%s/%s）→ 互补包 %.1f%%（%s/%s），"
                     "提升 %+.1f 个百分点"
                     % (100.0 * float(portfolio.get("single_best_coverage_70") or 0.0),
                        portfolio.get("single_best_coverage_70_count"),
                        portfolio.get("opponents"),
                        100.0 * float(portfolio.get("portfolio_oracle_coverage_70") or 0.0),
                        portfolio.get("portfolio_oracle_coverage_70_count"),
                        portfolio.get("opponents"),
                        float(portfolio.get("coverage_gain_pp") or 0.0)))
        lines.append("加权通吃 Oracle：单套最佳 %.1f%% → 互补包 %.1f%%，提升 %+.1f 个百分点"
                     % (100.0 * float(portfolio.get("single_best_weighted_wr") or 0.0),
                        100.0 * float(portfolio.get("portfolio_oracle_weighted_wr") or 0.0),
                        float(portfolio.get("oracle_gain_pp") or 0.0)))
    holdout = report.get("holdout") or {}
    if holdout.get("enabled") or holdout.get("seeds"):
        seeds = holdout.get("seeds") or ()
        lines.append("")
        lines.append("独立验证（holdout 种子 %s–%s，共 %s 颗，与搜索期严格不交）："
                     % (holdout.get("seed_start") or (min(seeds) if seeds else "?"),
                        holdout.get("seed_end") or (max(seeds) if seeds else "?"),
                        len(seeds)))
        for row in (holdout.get("rows") or ())[:max(1, int(top or 10))]:
            lines.append("  #%-3s 加权通吃 %-8s >=70%% %s/%s  %2d/%2d 场  %s"
                         % (row.get("rank"), _fmt_rate(row.get("weighted_win_rate")),
                            row.get("coverage_70_count") or 0,
                            report.get("total_opponents") or 0,
                            row.get("wins") or 0, row.get("total") or 0,
                            (row.get("formation_code") or "")[:40]))
        if holdout.get("weighted_win_rate") is not None:
            lines.append("  Top-1 加权通吃 %s，Top-3 平均胜率 %s"
                         % (_fmt_rate(holdout.get("weighted_win_rate")),
                            _fmt_rate(holdout.get("mean_top3_win_rate"))))
    elif "holdout" in report:
        lines.append("")
        lines.append("未启用独立种子 holdout 复核（holdout_seeds=0）：当前胜率只来自搜索期种子，"
                     "可能存在种子过拟合；需要复核时加 --holdout-seeds 30")
    lines.append("")
    lines.append("-" * 78)
    for text in report.get("redlines") or arena_config.REDLINES:
        lines.append(text)
    for text in report.get("disclaimers") or ():
        lines.append(text)
    lines.append("口径：%s（wilson_reference_only=%s）"
                 % (report.get("reference_note") or "",
                    bool(report.get("wilson_reference_only"))))
    return "\n".join(lines)


def main_pool(args, progress):
    """--target pool 主流程：环境守阵池通用强阵 + 互补阵容包。"""
    solver = args.solver or "map_elites"
    if solver not in POOL_SOLVERS:
        _log("环境池后端不支持 %s（可选：%s）" % (solver, "、".join(POOL_SOLVERS)))
        return 1
    info = dependency_report()
    need = ["pymoo", "ortools"] if solver.startswith("pymoo") else ["ribs", "ortools"]
    if not all(info.get(item) for item in need):
        _log("求解器依赖不全（需要 %s），无法运行环境池后端：" % "、".join(need))
        for line in (install_hint() or "").splitlines():
            _log(line)
        return 1
    options = {}
    if args.iterations is not None:
        options["iterations"] = int(args.iterations)
    if args.batch_size is not None:
        options["batch_size"] = int(args.batch_size)
    # 池模式的 mode 口径：all 原样传（solve_pool 自己认 all/None 为「不限模式」），
    # 其余先归一化成三套规范键；禁选同样走 effective_bans()（显式 + 持久化并集）。
    pool_mode = args.mode or "all"
    if str(pool_mode).strip().lower() not in ("all", "全部", "所有", "*"):
        pool_mode = arena_config.normalize_mode(pool_mode)
    kwargs = {
        "capture_dir": args.capture_dir, "capture_file": args.capture_file,
        "mode": pool_mode, "weight_mode": weight_mode_of(args),
        "max_opponents": args.max_opponents, "query": args.query,
        "solver": solver, "preset": args.preset, "workers": workers_of(args),
        "anchor_size": args.anchor_size, "portfolio_size": args.portfolio_size,
        "must_include_species": tuple(args.must_include or ()),
        "speed_margin_min": args.speed_margin_min, "affix": args.affix,
        "benchmark_dir": benchmark_dir_of(args),
        "bans": effective_bans(args),
        "banned_species": tuple(args.ban_species or ()),
        "banned_heroes": tuple(args.ban_heroes or ()),
        "banned_psychics": tuple(args.ban_psychics or ()),
        "template_codes": tuple(codes_of(args)),
        "template_file": args.templates,
        "zero_template": bool(args.zero_template),
        "holdout_seeds": args.holdout_seeds,
        "holdout_seed_start": args.holdout_seed_start,
        "max_rounds": args.max_rounds, "max_sim_calls": args.max_sim_calls,
        "rng_seed": args.rng_seed, "seed_base": args.seed_base,
        "top": args.top, "cache_dir": args.cache, "program_dir": ROOT,
        "roster_path": args.roster, "offline": not args.online,
        "use_context_cache": bool(getattr(args, "context_cache", True)),
        "context_cache_override": getattr(args, "context_cache_dir", None),
        "solver_options": options or None,
        "progress": progress,
    }
    try:
        report = runner.solve_pool(**kwargs)
    except Exception as exc:                              # noqa: BLE001 - 给人话而不是栈
        if os.environ.get("SOLVE_PVP_DEBUG"):
            raise
        _log("环境池求解失败：%s：%s" % (type(exc).__name__, exc))
        return 1
    return _finish_pool(args, report, solver=solver)


def _finish_pool(args, report, solver=None):
    """环境池收尾：打印、写 JSON、落盘经验池、定退出码。"""
    _record_experience(args, report, "pool", solver or args.solver or "map_elites")
    text = _pool_format_report(report, top=args.top)
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
    if args.json_out:
        directory = os.path.dirname(os.path.abspath(args.json_out))
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=1)
        _log("结构化报告已写入：%s" % os.path.abspath(args.json_out))
    return 0 if report.get("ok") else 2

def benchmark_dir_of(args):
    """战报胜阵目录：`--no-benchmark` 时返回 **`""`（显式关闭）**，未给则 `None`（自动探测）。

    2026-12-09 语义收缩：`None` 在求解器里已经变成「**自动探测** `<仓库>/data/pvp_benchmarks`」
    （真实战报先验接线），所以 `--no-benchmark` 不能再返回 None——那样等于「照旧读」；
    必须回 `""`/False 才是求解器认的「关闭」。未给 `--benchmark-dir` 时仍返回 None，
    交给求解器按「<仓库>/data/pvp_benchmarks 且 index.json 存在」兜底。
    """
    if getattr(args, "no_benchmark", False):
        return ""
    return getattr(args, "benchmark_dir", None)


def _solve_kwargs(args, opponent):
    """CLI 参数 → `solve_single`（单守阵）/ `solve_pool`（环境池）共用关键字。

    禁选用 `effective_bans()`：显式 --ban-* 与按模式持久化名单取并集（`--no-saved-bans`
    时只保留显式值）；模式用 `resolve_mode()`：`all` 换算成 None，绝不把 all 交给
    `normalize_mode`。
    """
    bans = effective_bans(args)
    codes = codes_of(args)
    return {
        "opponent": opponent, "scene_name": args.scene,
        "capture_dir": args.capture_dir, "capture_file": args.capture_file,
        "capture_index": args.capture_index, "task": args.task,
        "uid": args.uid, "name": args.name, "mode": resolve_mode(args),
        "bans": bans,
        "banned_species": tuple(args.ban_species or ()),
        "banned_heroes": tuple(args.ban_heroes or ()),
        "banned_psychics": tuple(args.ban_psychics or ()),
        "must_include_species": tuple(args.must_include or ()),
        "speed_margin_min": args.speed_margin_min,
        "affix": args.affix, "template_codes": tuple(codes),
        "template_file": args.templates,
        "benchmark_dir": benchmark_dir_of(args),
        # None = 没显式传 → 继承 preset 默认；0 = 显式关闭（求解器侧语义一致）
        "holdout_seeds": args.holdout_seeds,
        "holdout_seed_start": args.holdout_seed_start,
        "top": args.top, "workers": workers_of(args), "preset": args.preset,
        "cache_dir": args.cache, "program_dir": ROOT, "roster_path": args.roster,
        "offline": not args.online,
        "use_context_cache": bool(getattr(args, "context_cache", True)),
        "context_cache_override": getattr(args, "context_cache_dir", None),
    }


def _run_pymoo(args, opponent, progress):
    """走 `aoqi_sim.solver.runner.solve_single`（pymoo NSGA-II / GA）。"""
    info = dependency_report()
    if not (info.get("pymoo") and info.get("ortools")):
        _log("求解器依赖不全，无法运行 pymoo 后端：")
        for line in (install_hint() or "").splitlines():
            _log(line)
        return 1
    kwargs = _solve_kwargs(args, opponent)
    try:
        report = runner.solve_single(
            solver=args.solver, zero_template=bool(args.zero_template),
            progress=progress, **dict(kwargs, **solver_overrides(args)))
    except Exception as exc:                              # noqa: BLE001 - 给人话而不是栈
        if os.environ.get("SOLVE_PVP_DEBUG"):
            raise
        _log("求解失败：%s：%s" % (type(exc).__name__, exc))
        return 1
    return _finish(args, report, solver=args.solver or "pymoo")


def _record_experience(args, report, target, solver):
    """M4：把结果结构化追加进经验池（默认开；写盘失败只告警，不改退出码）。

    落盘目录优先 `--experience-dir`，否则 <仓库>/data/pvp_experience；`--no-experience-log`
    时完全不碰磁盘（纯内存跑一次）。返回写入条数（0 = 没写或失败）。
    """
    if not getattr(args, "experience_log", True):
        return 0
    try:
        from aoqi_sim.solver import experience as experience_mod
    except Exception as exc:                                 # noqa: BLE001 - 缺依赖不影响求解
        _log("经验池不可用（%s），本次不落盘" % (exc,))
        return 0
    try:
        written = experience_mod.record_report(
            report, target=target, job_id="cli-%s" % time.strftime("%Y%m%d-%H%M%S"),
            solver=solver, base_dir=getattr(args, "experience_dir", None), program_dir=ROOT)
    except Exception as exc:                                 # noqa: BLE001 - 绝不拖垮求解
        _log("经验池落盘失败（%s：%s），不影响本次结果" % (type(exc).__name__, exc))
        return 0
    directory = (getattr(args, "experience_dir", None)
                 or experience_mod.default_base_dir(ROOT))
    if written:
        _log("经验池：已追加 %d 条记录 → %s"
             % (written, os.path.join(os.path.abspath(directory), experience_mod.INDEX_NAME)))
    else:
        _log("经验池：本次没有可落盘的样本（0 条）")
    return written


def _finish(args, report, solver=None):
    """统一收尾：打印、写 JSON、落盘经验池、定退出码。"""
    _record_experience(args, report, "single", solver or args.solver or "pymoo")
    text = format_report(report, top=args.top)
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
    if args.json_out:
        directory = os.path.dirname(os.path.abspath(args.json_out))
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=1)
        _log("结构化报告已写入：%s" % os.path.abspath(args.json_out))
    if not report.get("ok"):
        return 2
    return 0



def main(argv=None):
    """CLI 入口：解析参数 → 分派到单守阵 / 环境池后端 → 打印 + 可选写 JSON。"""
    args = build_parser().parse_args(argv)
    progress = (lambda text: None) if args.quiet else _log
    if args.solver is not None and args.solver not in SOLVERS:
        _log("未知求解器：%s（可选：%s）" % (args.solver, "、".join(SOLVERS)))
        return 1
    if args.target == "pool":
        # `--target pool`（环境守阵池通用强阵）是 M3 的能力，实现见本文件「环境守阵池（M3）」段；
        # M2 交付的是 `--target single`（单守阵破阵）。两条路径共用同一套 `solve_single` 口径。
        return main_pool(args, progress)
    if args.solver in ("map_elites", "pyribs"):
        _log("solver=%s 只用于 --target pool（环境守阵池通用强阵）；单守阵破阵请用 pymoo"
             % args.solver)
        return 1
    opponent = None
    if args.opponent_json:
        try:
            opponent = load_opponent(args.opponent_json)
        except (OSError, ValueError) as exc:
            _log("对手 JSON 读取失败：%s" % exc)
            return 1
    return _run_pymoo(args, opponent, progress)


if __name__ == "__main__":
    sys.exit(main())
