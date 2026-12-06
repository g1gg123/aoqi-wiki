# -*- coding: utf-8 -*-
"""Phase 1 + Phase 2：模板库 + 启发式局部搜索的攻阵推荐器。

做四件事
--------
1. **候选**：recommend_candidates.generate_candidates 从「本人常用阵型代码」与
   「capture/ 里 184 条排位/竞技场守阵」迁移出 50–150 套 100% 合法的攻阵；
2. **搜索（Phase 2）**：recommend_search 在模板精英上做四类定向变异（9 宫格站位微调 /
   单卡对策替换 / 技能与属性切换 / 精英交叉），每步先过合法性预筛 + 规范代码去重；
3. **评估**：recommend_eval 的敌方装配缓存 + 多进程 Worker 池（EvalPool 全流程只 spawn 一次），
   两阶段（粗筛 → 精评）纯内存跑批，给出胜率、Wilson 95% 区间、稳定性惩罚与排序；
4. **导出与验证**：Top-N 生成可直接导入游戏的 AQ…LEGEND 阵型代码、法定往返校验；
   可选**独立 holdout 种子集**（与搜索期严格不交）防过拟合对比与**人工基线对照**。

红线（结果里 disclaimers 与终端文本都会原样出现）
--------------------------------------------------
1. 模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率
2. 星灵/星神/养成方案不随阵型代码自动同步
"""
import datetime
import json
import os
import statistics
import time

from . import arena as arena_mod
from . import arena_config
from . import lineup as lineup_mod
from . import recommend_candidates as cand_mod
from . import recommend_eval as eval_mod
from . import recommend_search as search_mod
from aoqi_client.formation_code import decode as decode_formation


#: `recommend(..., solver=...)` 认的求解器后端（`None` / `"legacy"` = 旧版启发式）
SOLVER_LEGACY = "legacy"
SOLVER_PYMOO_ALIASES = ("pymoo", "pymoo_nsga2", "pymoo_ga")


def resolve_solver(solver):
    """`solver` 参数 → 规范后端名（非法值抛 ValueError，中文原因）。

    `None` 与 `"legacy"` 都表示**旧版启发式搜索**（行为 100% 不变）；
    `"pymoo"` / `"pymoo_nsga2"` / `"pymoo_ga"` 走 `aoqi_sim.solver.runner.solve_single`。
    """
    if solver is None:
        return SOLVER_LEGACY
    text = str(solver).strip().lower()
    if text in ("", SOLVER_LEGACY):
        return SOLVER_LEGACY
    if text in SOLVER_PYMOO_ALIASES:
        return text
    raise ValueError("solver 只能是：legacy、%s（收到 %r）"
                     % ("、".join(SOLVER_PYMOO_ALIASES), solver))


def _note_solver_warnings(report, must_include_species, speed_margin_min):
    """把「显式约束 + 旧版后端」的信息如实写进 warnings（不静默吞掉用户意图）。

    旧版候选生成器的硬约束只有「模式/禁选」这一组；`must_include_species` 与
    `speed_margin_min` 是**新版求解器**的能力（CP-SAT 建模里），旧版没有对应入口。
    这里不假装生效，而是明确报出「本条约束在 legacy 后端未生效」。
    """
    notes = []
    if must_include_species:
        notes.append("must_include_species=%s 只在 solver=pymoo 时生效；本次使用旧版后端，"
                     "该约束未应用" % (list(must_include_species),))
    if speed_margin_min is not None:
        notes.append("speed_margin_min=%s 只在 solver=pymoo 时生效；本次使用旧版后端，"
                     "该约束未应用" % (speed_margin_min,))
    if not notes:
        return report
    warnings = report.setdefault("warnings", [])
    for note in notes:
        if note not in warnings:
            warnings.insert(0, note)
    return report


def _delegate_to_solver(**kwargs):
    """把调用**原样**转给 `aoqi_sim.solver.runner.solve_single`（懒导入，防循环依赖）。

    `solver_options` 里的键优先级最高（可以让 CLI/Web 传求解器专属旋钮，例如
    `zero_template` / `pop_size` / `max_sim_calls`），但**不允许**覆盖本次调用已经确定的
    守阵与预算关键字（那会让两边口径不一致，A/B 对照就失去意义）。
    """
    from .solver import runner as solver_runner

    options = dict(kwargs.pop("solver_options", None) or {})
    protected = ("opponent", "capture_dir", "scene_name", "mode", "bans",
                 "banned_species", "banned_heroes", "banned_psychics",
                 "must_include_species", "speed_margin_min")
    conflicts = sorted(set(options) & set(protected))
    if conflicts:
        raise ValueError("solver_options 不能覆盖这些关键字：%s" % "、".join(conflicts))
    return solver_runner.solve_single(**dict(kwargs, **options))

#: 强制红线声明（JSON 字段 disclaimers 与 CLI 文本都必须原样出现）
DISCLAIMER_SIM = "模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率"
DISCLAIMER_PROGRESSION = "星灵/星神/养成方案不随阵型代码自动同步"
DISCLAIMERS = (DISCLAIMER_SIM, DISCLAIMER_PROGRESSION)

#: 默认 Worker 数上限（按核数自动取；每个 Worker 常驻约 230 MB，16 个约 3.7 GB）
MAX_WORKERS = 16

#: 精评阶段为「纯模板最强精英」保留的席位下限（防过拟合的精英保留策略，Phase 2）
TEMPLATE_ELITE_QUOTA = 3

#: 人工基线对照的「强度相近」容差（胜率差 5 个百分点以内视为相近）
COMPARABLE_TOLERANCE = 0.05

#: 人工基线的阵型加成口径（REC-3-4，2026-12-05）：
#:
#: - `preserve`（默认）：**保留每条基线码自身解码出的 `a`**，评的就是用户实战那套码；
#: - `match-opponent`：统一改写成本次评估的 affix（旧行为），只用于「同档位对照」实验。
#:
#: 为什么改：旧实现把 `bi_44823676439` 的实战码（`a=4`，实战输）静默改成守阵同款 `a=6`
#: 再评估，结果拿到 holdout 10/10 全胜——对照的已经不是用户打的那套阵了。
BASELINE_AFFIX_PRESERVE = "preserve"
BASELINE_AFFIX_MATCH = "match-opponent"
BASELINE_AFFIX_MODES = (BASELINE_AFFIX_PRESERVE, BASELINE_AFFIX_MATCH)

#: holdout 至少评估的方案数（spec：最终 Top-N 至少 Top 10）
HOLDOUT_TOP_N = 10

#: 精评席位硬顶倍率（Phase 2 / P0-1）：全胜候选保送后最多放大到 `fine_cap_ratio × fine_top_k`，
#: 防止「候选池普遍饱和」时精评规模失控（standard 档 20 → 40 套 × 30 种子）。
FINE_CAP_RATIO = 2.0

#: 没有真实战报反馈时的空结构（`public_row` 的 `real_feedback` 用它兜底，保证键集恒定）。
_EMPTY_FEEDBACK = {"match": "none", "real_wins": 0, "real_losses": 0, "prior_delta": 0.0}

# ---------------------------------------------------------------- 粗筛分块早停（R2-REC-1）

#: 粗筛每块最少几套（`chunk_size = max(fine_top_k, 6)`）。
COARSE_CHUNK_MIN = 6

#: 早停门槛：一整块评估完后，已评估候选里至少有这么多套「粗筛全胜 + 0 报错 + 0 僵局」
#: 才提前收手（`fine_top_k` 比它小时取 `fine_top_k`）。取 4 而不是 `fine_top_k` 的理由：
#: fast 档 `fine_top_k=6`，若门槛也取 6 就必须「第一块 6 套全胜」才停——实测两套竞技场
#: 守阵都停在门槛边缘，早停形同虚设；4 套全胜已经足够把精评席位填满，且
#: 「0 报错 + 0 僵局」两条把「靠运气 3/3」的候选挡在外面。
COARSE_STOP_MIN_ALL_WIN = 4

#: 「区分度有限」的判据（R2-REC-3）：Top-K 里 >= 80% 的候选模拟胜率 >= 0.95（且至少 2 套）。
DISCRIMINATION_SATURATED_RATE = 0.95
DISCRIMINATION_SATURATED_RATIO = 0.8


def default_workers():
    """默认并发：min(核数 − 1, 16)（留一个核给主进程），单核机器退回 1。

    实测这台 32 线程机器：8 个 Worker 时 standard 档约 100 s，16 个约 55–60 s。
    """
    try:
        count = os.cpu_count() or 1
    except NotImplementedError:
        count = 1
    return max(1, min(int(count) - 1, MAX_WORKERS))


#: fast 档的 Worker 上限（实测：16 个 Worker 时 16 个进程各自冷加载离线资源要 ~19 s，
#: 而 fast 档只有 18–26 个候选任务，8 个 Worker 的冷加载 ~11 s + 三波评估反而更快）。
#: standard/deep 的候选多，16 个 Worker 仍然是更优选择。
FAST_WORKERS_CAP = 8


def auto_workers(preset, workers=None):
    """按预算档位取 Worker 数：fast 取 min(default, 8)，其余取 default；显式给值一律照用。"""
    if workers is not None:
        return max(1, int(workers))
    count = default_workers()
    if preset == "fast":
        count = min(count, FAST_WORKERS_CAP)
    return max(1, count)


# ---------------------------------------------------------------- 守阵选取

def select_opponent(capture_dir, capture_file=None, index=None, task=None, uid=None, name=None,
                    mode=None):
    """从 capture/ 选一条守阵 → {"opponent", "scene", "task", "meta"}。

    - capture_file 给定时只读该文件（相对 capture_dir 的路径或文件名）；
    - 未指定 task / uid / name 时自动挑一条**带排位防御之力**的排位守阵
      （名次最高的那条），没有排位数据才退回竞技场；
    - mode 给定时只在该模式的场景任务里挑（经典/传奇/排位三选一），
      自动挑选逻辑仍优先排位防御之力；
    - index 是在候选守阵列表里的序号（0 起）。
    """
    directory = os.path.abspath(capture_dir)
    data = arena_mod.load(directory, name=capture_file)
    mode = arena_config.normalize_mode(mode) if mode not in (None, "") else None
    scene = arena_config.scene_of_mode(mode) if mode else None
    entries = []
    for item in data["tasks"]:
        if task is not None and item["key"] != task:
            continue
        if scene is not None and item.get("scene") != scene:
            continue
        for defend in item["defends"]:
            entries.append((item, defend))
    if not entries:
        raise ValueError("capture/ 里没有可用的守阵（模式 %s / 场景 %s；先跑排行抓取，或用 --opponent-json 指定）"
                         % (mode or "未指定", scene or "未指定"))
    chosen = None
    if uid is not None:
        chosen = next((pair for pair in entries
                       if eval_mod._as_int(pair[1].get("uid")) == int(uid)), None)
    elif name:
        chosen = next((pair for pair in entries if pair[1].get("name") == name), None)
    if chosen is None:
        ordered = sorted(entries, key=_opponent_order)
        if index is None:
            paiwei = [pair for pair in ordered
                      if pair[0]["kind"] == "paiwei"
                      and eval_mod._as_int(pair[1].get("buff_id")) in arena_config.DEFENSE_BUFF_IDS]
            chosen = paiwei[0] if paiwei else ordered[0]
        else:
            position = int(index)
            if not 0 <= position < len(ordered):
                raise ValueError("--capture-index 超出范围：%d（共 %d 条）"
                                 % (position, len(ordered)))
            chosen = ordered[position]
    item, defend = chosen
    opponent = arena_mod.opponent_of(defend)
    return {"opponent": opponent, "scene": item["scene"], "task": item["key"],
            "task_name": item["name"], "kind": item["kind"],
            "meta": {"task": item["key"], "task_name": item["name"], "kind": item["kind"],
                     "scene": item["scene"], "uid": defend.get("uid"), "name": defend.get("name"),
                     "rank": defend.get("rank"), "buff_id": defend.get("buff_id"),
                     "capture_dir": directory, "capture_file": capture_file}}


def _opponent_order(pair):
    """自动选取顺序：排位在前、有名次的在前、名次小的在前。"""
    item, defend = pair
    rank = eval_mod._as_int(defend.get("rank"))
    buff = eval_mod._as_int(defend.get("buff_id"))
    return (0 if item["kind"] == "paiwei" else 1,
            0 if rank is not None else 1,
            rank if rank is not None else 10 ** 6,
            0 if buff in arena_config.DEFENSE_BUFF_IDS else 1,
            str(defend.get("uid")))


# ---------------------------------------------------------------- holdout 校验

def seed_sets(params, holdout_seeds=0, holdout_seed_start=1000):
    """(搜索/精评种子集, holdout 种子集)；holdout 与搜索期**严格不交**，否则抛 ValueError。

    搜索期种子集按 spec 取 [seed_base, seed_base + max(coarse_seeds, fine_seeds) - 1]。
    """
    base = int(params.get("seed_base") or 0)
    # REC-3-3：不确定性补种的种子（`seeds_refill`）也算进搜索期区间，
    # 这样「holdout 与搜索期严格不交」这条校验天然覆盖补种子，不需要另开一套判据。
    span = max(int(params["coarse_seeds"]),
               int(params["fine_seeds"]) + int(params.get("refine_seeds") or 0)
               + int(params.get("refill_seeds") or 0))
    search_seeds = set(range(base, base + span))
    holdout_seeds = int(holdout_seeds or 0)
    start = int(holdout_seed_start if holdout_seed_start is not None else 1000)
    if holdout_seeds < 0:
        raise ValueError("holdout_seeds 不能为负数（收到 %d）" % holdout_seeds)
    holdout = set(range(start, start + holdout_seeds))
    overlap = sorted(search_seeds & holdout)
    if overlap:
        raise ValueError(
            "独立验证种子集与搜索期种子集有交集（%d 颗：%s）：搜索期 %d–%d，holdout %d–%d。"
            "holdout 起点必须 ≥ %d（或结束 < %d），否则会数据泄露/过拟合"
            % (len(overlap), _seed_range_text(overlap), base, base + span - 1,
               start, start + holdout_seeds - 1, base + span, base))
    return sorted(search_seeds), sorted(holdout)


def _seed_range_text(seeds):
    """种子列表 → 紧凑区间文字（如 "1000–1029（共 30 颗）"）。"""
    seeds = list(seeds or ())
    if not seeds:
        return "无"
    return "%d–%d（共 %d 颗）" % (min(seeds), max(seeds), len(seeds))


def coarse_early_stop_default(preset):
    """按预算档位取粗筛早停默认值：`fast` 档开（True），standard/deep 关（False）。

    R2-REC-1（2026-12-05）：fast 档只有 18 套候选 + 3 颗粗筛种子，本来就不追求广度；
    standard/deep 的「多候选 → 多角度」是刻意的质量预算，默认**不早停**，
    需要时显式传 `coarse_early_stop=True` 即可。
    """
    return str(preset) == "fast"


def resolve_coarse_early_stop(value, preset):
    """`coarse_early_stop` 参数（None = 跟档位）→ 布尔值；显式 True/False 一律照用。"""
    if value is None:
        return coarse_early_stop_default(preset)
    return bool(value)


def coarse_stop_threshold(fine_top_k):
    """早停门槛：`min(fine_top_k, 4)`，`fine_top_k` 缺失时按 4。"""
    limit = max(0, int(fine_top_k or 0))
    if limit <= 0:
        return COARSE_STOP_MIN_ALL_WIN
    return max(1, min(limit, COARSE_STOP_MIN_ALL_WIN))


def coarse_chunk_size_of(params, chunk_size=None):
    """粗筛块大小：显式给值优先，否则 `max(fine_top_k, 6)`（R2-REC-1 口径）。"""
    if chunk_size is not None:
        return max(1, int(chunk_size))
    fine_top_k = int((params or {}).get("fine_top_k") or 0)
    return max(COARSE_CHUNK_MIN, fine_top_k)


def _is_clean_sweep(row):
    """一行是否「粗筛全胜且干净」：胜率 100% + 0 报错 + 0 僵局（R2-REC-1 早停判据）。"""
    stats = row.get("stats") or {}
    if not stats.get("valid"):
        return False
    if float(stats.get("win_rate") or 0.0) < 1.0 - 1e-9:
        return False
    if int(stats.get("errors") or 0):
        return False
    if int(stats.get("max_round_hits") or 0):
        return False
    return True


def _protected_prefix(candidates):
    """前 N 套必须在早停判定前评估完：模板 / 战报胜阵 / 新核心注入（R2-REC-1 硬约束）。

    早停只能裁掉「后面还没跑的守阵迁移候选」，绝不能因为前块不够就跳过用户自己的模板、
    真实战报胜阵或高价值新核心注入的那几套。返回 1 基长度（0 = 没有需要保护的前缀）。
    """
    last = -1
    for index, candidate in enumerate(candidates or ()):
        source = (candidate or {}).get("source")
        meta = (candidate or {}).get("meta") or {}
        # R2-REC-2：`core_cover` = 该候选**已经含有**合格高价值核心（见候选生成阶段的覆盖保护），
        # 它和注入候选一样必须在前块评估完，否则早停会把「本来就有 7722」的那几套裁掉。
        if (source in ("template", "benchmark") or meta.get("meta_core")
                or meta.get("core_cover")):
            last = index
    return last + 1


def _coarse_screen(pool, candidates, seeds, affix, params, early_stop=False, chunk_size=None,
                   protected_prefix=0, max_rounds=None, log=None):
    """粗筛：**按候选列表顺序分块**评估，可选「一整块跑完」后才判定的确定性早停。

    为什么分块（R2-REC-1 硬约束）：早停判定必须在**父进程**、按**固定块边界**做，
    因此 `workers=1` 与 `workers=N` 的「评估了哪几块」完全相同，逐字段结果必然一致；
    如果按「谁先回包」判，多进程与单进程会跑出不同的候选集合。

    返回 `(已评估的候选列表, info)`；`info` 里的 `coarse_*` 字段直接进报告。
    """
    candidates = list(candidates or ())
    params = params or {}
    size = coarse_chunk_size_of(params, chunk_size=chunk_size)
    threshold = coarse_stop_threshold(params.get("fine_top_k"))
    guard = int(protected_prefix or 0)
    info = {"early_stop": bool(early_stop), "coarse_early_stop_triggered": False,
            "coarse_evaluated": 0, "coarse_skipped": 0, "coarse_chunks": 0,
            "coarse_chunk_size": size, "coarse_stop_threshold": threshold,
            "coarse_all_win": 0, "coarse_protected_prefix": max(0, guard)}
    total = len(candidates)
    if total <= 0:
        return [], info
    evaluated = []
    position = 0
    while position < total:
        take = max(size, guard) if position == 0 else size
        chunk = candidates[position:position + take]
        if not chunk:
            break
        _evaluate(pool, chunk, seeds, affix, stage="coarse", max_rounds=max_rounds)
        evaluated.extend(chunk)
        position += len(chunk)
        info["coarse_chunks"] += 1
        if not early_stop:
            continue
        rows = eval_mod.sort_rows(_build_rows(evaluated, pool.replies, affix=affix),
                                  coarse_stage=True)
        sweeps = [row for row in rows if _is_clean_sweep(row)]
        info["coarse_all_win"] = len(sweeps)
        if len(sweeps) >= threshold:
            info["coarse_early_stop_triggered"] = True
            break
    info["coarse_evaluated"] = len(evaluated)
    info["coarse_skipped"] = total - len(evaluated)
    if log is not None and info["coarse_early_stop_triggered"]:
        log("粗筛早停：已评估 %d/%d 套（全胜且干净 %d 套 >= 门槛 %d；块大小 %d），跳过 %d 套"
            % (len(evaluated), total, info["coarse_all_win"], threshold, size,
               info["coarse_skipped"]))
    return evaluated, info


def discrimination_summary(rows):
    """Top-K 候选的**区分度**结构化评估（R2-REC-3）。

    饱和（`saturated`）= 模拟胜率 >= `DISCRIMINATION_SATURATED_RATE`（0.95）。
    当 `top_k >= 2` 且饱和占比 >= 80% 时 `no_discrimination=True`——此时「Top1」只是
    次级排序键（先手稳定性 / 最低存活 / Wilson 上界）选出来的，不代表真的有判别力。

    `confidence` 是对**本次排序**区分力的粗分档：

    - `low`：候选不足 2 套，或已饱和（胜率挤在 95%+ 顶部，胜率维度没有信息量）；
    - `high`：胜率极差 >= 0.30（候选之间明显拉开了差距）；
    - `medium`：其余（有差距但不足以称为强区分）。
    """
    rates = []
    for row in rows or ():
        stats = (row or {}).get("stats") or {}
        value = (row or {}).get("win_rate", stats.get("win_rate"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            rates.append(float(value))
    top_k = len(rates)
    summary = {"top_k": top_k, "saturated_count": 0, "win_rate_min": None,
               "win_rate_max": None, "win_rate_spread": None, "confidence": "low",
               "saturated_rate": DISCRIMINATION_SATURATED_RATE,
               "saturated_ratio": None, "no_discrimination": False}
    if not rates:
        return summary
    saturated = sum(1 for rate in rates if rate >= DISCRIMINATION_SATURATED_RATE - 1e-9)
    low, high = min(rates), max(rates)
    spread = high - low
    ratio = (float(saturated) / top_k) if top_k else 0.0
    no_discrimination = bool(top_k >= 2 and ratio >= DISCRIMINATION_SATURATED_RATIO)
    if top_k < 2:
        confidence = "low"
    elif no_discrimination:
        confidence = "low"
    elif spread >= 0.30:
        confidence = "high"
    else:
        confidence = "medium"
    summary.update({"saturated_count": saturated, "win_rate_min": low,
                    "win_rate_max": high, "win_rate_spread": spread,
                    "saturated_ratio": ratio, "no_discrimination": no_discrimination,
                    "confidence": confidence,
                    "rule": "Top-K 中 >=%.0f%% 候选模拟胜率 >= %.2f 且至少 2 套时判为区分度有限"
                            % (100.0 * DISCRIMINATION_SATURATED_RATIO,
                               DISCRIMINATION_SATURATED_RATE)})
    return summary

# ---------------------------------------------------------------- 推荐主流程

def recommend(context=None, opponent=None, scene_name=None, capture_dir=None, capture_file=None,
              capture_index=None, task=None, uid=None, name=None, template_codes=(),
              template_file=None, preset="standard", workers=None, top=None, verify=False,
              verify_seeds=8, allow_substitute=True, affix=None,
              hero_priority=cand_mod.HERO_PRIORITY, max_candidates=None, coarse_seeds=None,
              fine_top_k=None, fine_seeds=None, seed_base=None, enable_search=True,
              search_rounds=None, search_elites=None, search_budget=None,
              adaptive_search=True, benchmark_holdout=False,
              holdout_seeds=0, holdout_seed_start=1000, baseline_codes=None,
              baseline_file=None, baseline_affix=BASELINE_AFFIX_PRESERVE,
              compare_template_baseline=False,
              comparable_tolerance=COMPARABLE_TOLERANCE, progress=None, log=None,
              mode=None, bans=None, banned_species=(), banned_heroes=(), banned_psychics=(),
              rules_path=None, use_saved_bans=True, benchmark_dir=None,
              benchmark_codes=None, coarse_early_stop=None, coarse_chunk_size=None,
              cache_dir=None, program_dir=None, roster_path=None, offline=None,
              use_context_cache=True, context_cache_override=None,
              solver=None, must_include_species=(), speed_margin_min=None,
              zero_template=False, solver_options=None):
    """一站式推荐：守阵 → 候选 → （局部搜索）→ 两阶段评估 → Top-N + AQ…LEGEND 导出。

    返回结构化报告（可直接 json.dump）；progress 是可选进度回调，主要给 CLI 打时间戳用。
    参数非法抛 ValueError（中文原因）：

    - 预算/种子：preset、max_candidates、coarse_seeds、fine_top_k、fine_seeds、seed_base、top；
    - 搜索：enable_search、search_rounds、search_elites、search_budget（算子配额覆写）；
    - 独立验证：holdout_seeds、holdout_seed_start（与搜索期种子严格不交，重叠立即抛错）；
    - 人工基线：baseline_codes / baseline_file、compare_template_baseline、comparable_tolerance；
    - Phase 4 模式与禁选：mode（arena_classic/arena_legend/ranked，别名都认）、
      banned_species / banned_heroes / banned_psychics（显式禁选）与 bans（对象形态）；
      mode 给定时默认合并 capture/recommend-rules.json 里该模式的持久化禁选
      （use_saved_bans=False 可关闭，rules_path 可换路径）。
    - R2-REC-1 提速：coarse_early_stop（None = fast 开 / standard、deep 关；True/False 覆盖）、
      coarse_chunk_size（粗筛块大小，默认 `max(fine_top_k, 6)`）、以及资源路径
      cache_dir / program_dir / roster_path / offline —— 传 context 时忽略，
      不传 context 时由这里加载（先建 worker 池再加载，两段重叠）。
    - R3-1 提速：use_context_cache（磁盘上下文快照，默认开）、context_cache_override
      （快照目录）；上下文经共享内存一次性分发给全部 worker（`evaluation.shm_enabled`）。
    - R3-2 自适应搜索：adaptive_search=True（默认）按粗筛结果自动判 hard / normal /
      saturated 三档（`search.adaptive_mode`），fast 档 hard 激活轻量 skill_switch /
      crossover / 定向 counter_sub 并允许第 2 轮爬山（不提升立即停）；saturated 精简配额。
    - R3-3 真实战报闭环：benchmark_holdout=True 时即使本次没有候选命中，也输出该守阵的
      `real_benchmark_check` 信任块（有历史战报时默认就会输出，该参数用于强制要求）。
    - M4 零模板冷启动：`zero_template=True` 关掉模板库与守阵迁移、纯 CP-SAT 从背包搜。
      它只在新求解器里有意义——这里把它**透传进 `solver_options`**（与直接写
      `solver_options={"zero_template": True}` 等价），legacy 后端则在 warnings 里
      明确写「本次未应用」，绝不静默吞掉用户勾选。

    口径红线：结果只展示 Wilson 95% 区间 + 相对排序（wilson_reference_only=True），
    并在 disclaimers/redlines 里原样给出两条强制提示文案。
    """
    log = log or (lambda *_args, **_kwargs: None)
    progress = progress or (lambda *_args, **_kwargs: None)
    started = time.perf_counter()
    backend = resolve_solver(solver)
    if backend != SOLVER_LEGACY:
        # M4-1：`zero_template` 没有独立形参时会被静默丢掉（旧签名只认 solver_options），
        # 这里统一折进 solver_options，让「Web UI 勾零模板冷启动」在 pymoo 下真正生效。
        options = dict(solver_options or {})
        if zero_template:
            options["zero_template"] = True
        return _delegate_to_solver(
            context=context, opponent=opponent, scene_name=scene_name,
            capture_dir=capture_dir, capture_file=capture_file,
            capture_index=capture_index, task=task, uid=uid, name=name,
            solver=backend, preset=preset, workers=workers, top=top, affix=affix,
            mode=mode, bans=bans, banned_species=tuple(banned_species or ()),
            banned_heroes=tuple(banned_heroes or ()),
            banned_psychics=tuple(banned_psychics or ()),
            must_include_species=tuple(must_include_species or ()),
            speed_margin_min=speed_margin_min,
            template_codes=template_codes, template_file=template_file,
            allow_substitute=allow_substitute,
            holdout_seeds=holdout_seeds, holdout_seed_start=holdout_seed_start,
            progress=progress, log=log,
            cache_dir=cache_dir, program_dir=program_dir, roster_path=roster_path,
            offline=offline, use_context_cache=use_context_cache,
            context_cache_override=context_cache_override,
            solver_options=options or None)
    if must_include_species or speed_margin_min is not None:
        _explicit = dict(must_include_species=tuple(must_include_species or ()),
                         speed_margin_min=speed_margin_min)
    else:
        _explicit = None
    if baseline_affix not in BASELINE_AFFIX_MODES:
        raise ValueError("baseline_affix 只能是：%s（收到 %r）"
                         % ("、".join(BASELINE_AFFIX_MODES), baseline_affix))
    mode = arena_config.normalize_mode(mode) if mode not in (None, "") else None
    explicit_bans = arena_config.BanList(banned_species, banned_heroes, banned_psychics)
    if bans is not None:
        explicit_bans = explicit_bans.merged(bans)
    saved_bans = arena_config.EMPTY_BANS
    if mode is not None and use_saved_bans:
        saved_bans = arena_config.get_mode_bans(mode, path=rules_path)
    effective_bans = saved_bans.merged(explicit_bans)
    mode_rule = arena_config.get_mode_rule(mode, bans=effective_bans) if mode else None
    params = cand_mod.resolve_params(preset, max_candidates=max_candidates,
                                     coarse_seeds=coarse_seeds, fine_top_k=fine_top_k,
                                     fine_seeds=fine_seeds, seed_base=seed_base, top=top)
    search_params = search_mod.search_preset(preset, rounds=search_rounds, elites=search_elites,
                                             operators=search_budget)
    if not enable_search:
        search_params["rounds"] = 0
        search_params["operators"] = dict((key, 0) for key in search_mod.OPERATORS)
    stage1_seeds, stage2_seeds = cand_mod.seeds_of(params)
    refine_seeds = cand_mod.seeds_refine(params)
    refill_seeds_list = cand_mod.seeds_refill(params)
    search_seed_span, holdout_seed_list = seed_sets(
        params, holdout_seeds=holdout_seeds, holdout_seed_start=holdout_seed_start)
    # 补种子必须落在搜索期区间内（这样 holdout 校验天然覆盖它），有交集立刻抛错。
    out_of_range = sorted(set(refill_seeds_list) - set(search_seed_span))
    if out_of_range:
        raise ValueError(
            "不确定性补种的种子 %s 落在搜索期区间 %d–%d 之外：请把 holdout 起点设到 %d 之后"
            % (_seed_range_text(out_of_range),
               min(search_seed_span) if search_seed_span else 0,
               max(search_seed_span) if search_seed_span else 0,
               max(list(search_seed_span or [0]) + list(refill_seeds_list or [0]))))
    baseline_code_list, baseline_warnings = _load_baselines(baseline_codes, baseline_file)
    workers = auto_workers(preset, workers)
    warnings = list(baseline_warnings)
    if zero_template:
        # M4-1：legacy 后端没有「零模板」这个概念（候选本来就来自模板库 + 守阵迁移），
        # 明确写进 warnings，别让 Web UI 的勾选变成静默无效。
        note = ("zero_template=True 只在 solver=pymoo 时生效；本次使用旧版后端，"
                "该开关未应用（候选仍来自模板库与守阵迁移）")
        if note not in warnings:
            warnings.insert(0, note)
    timings = {}
    # R2-REC-1：极小预算时不再铺满 worker —— 每个 worker 都要各自加载一次 12 s 级资源，
    # 2 个候选配 16 个 worker 是纯粹的浪费（而且多出来的进程只会空转）。候选数上限
    # `max_candidates` 就是第一批任务规模的上界，后续精评/holdout 的套数都不会超过它。
    workers_configured = workers
    workers = min(int(workers), max(1, int(params["max_candidates"])))
    # R2-REC-1：粗筛早停（None = fast 开 / standard、deep 关；显式 True/False 照用）
    early_stop = resolve_coarse_early_stop(coarse_early_stop, preset)
    coarse_chunk = coarse_chunk_size_of(params, chunk_size=coarse_chunk_size)

    # ---- 守阵 --------------------------------------------------------
    meta = {}
    if opponent is None:
        if not capture_dir:
            raise ValueError("需要对手守阵：capture_dir 或 opponent 至少给一个")
        selected = select_opponent(capture_dir, capture_file=capture_file,
                                   index=capture_index, task=task, uid=uid, name=name,
                                   mode=mode)
        opponent, meta = selected["opponent"], selected["meta"]
        scene_name = scene_name or selected["scene"]
    else:
        opponent = eval_mod.normalize_opponent(opponent)
        meta = dict(meta, kind="manual")
    if mode_rule is not None:
        if scene_name in (None, ""):
            scene_name = mode_rule.scene
        elif scene_name != mode_rule.scene:
            raise ValueError("模式与场景不一致：%s 对应「%s」，收到「%s」"
                             % (mode_rule.label, mode_rule.scene, scene_name))
    scene_name = scene_name or eval_mod.DEFAULT_SCENE
    if scene_name not in lineup_mod.PVP_SCENES:
        raise ValueError("场景只能是：%s（收到 %r）"
                         % ("、".join(lineup_mod.PVP_SCENES), scene_name))


    # ---- Worker 池提前预热（R2-REC-1）---------------------------------
    # 顺序调整：先把守阵选定（这一步不需要 src），立刻把 worker 池建起来让每个子进程开始
    # 加载常驻资源，**再**让主进程加载自己那份资源 —— 两段 12 s 级的加载完全重叠。
    # 旧口径是「主进程加载 → 生成候选 → 建池 → worker 再各加载一次」，前后串行白等一次。
    # Worker 侧的阵型加成取自守阵自身（`DefenderCache.affix`）与逐 job 的 `affix`，
    # 所以这里的 config 不需要（也拿不到）最终 affix，传 None 即可。
    if context is not None:
        _cache_dir = context.get("cache_dir")
        _program_dir = context.get("program_dir")
        _roster_path = context.get("roster_path")
        _offline = bool(context.get("offline", True))
    else:
        _cache_dir = cache_dir
        _program_dir = program_dir
        _roster_path = roster_path
        _offline = True if offline is None else bool(offline)
    config = eval_mod.worker_config(cache_dir=_cache_dir, program_dir=_program_dir,
                                    roster_path=_roster_path, opponent=opponent,
                                    scene_name=scene_name, affix=None, offline=_offline,
                                    mode=mode, bans=effective_bans)
    pool = eval_mod.EvalPool(config, workers)
    try:
        if context is None:
            phase = time.perf_counter()
            progress("加载资源（离线缓存）…")
            context = eval_mod.load_context(cache_dir=cache_dir, program_dir=program_dir,
                                           roster_path=roster_path,
                                           offline=True if offline is None else bool(offline),
                                           use_context_cache=use_context_cache,
                                           context_cache_override=context_cache_override)
            timings["load_resources"] = time.perf_counter() - phase
            progress("资源加载 %.1f s（%s）"
                     % (context.get("load_seconds") or 0.0,
                        "磁盘快照命中" if (context.get("context_cache") or {}).get("hit")
                        else "冷加载"))
        elif "src" not in context:
            raise ValueError("context 缺少 src：请用 recommend_eval.load_context() 的返回值")
        # R3-1（2026-12-05）：上下文就绪后立刻写共享内存，再从**同一份**上下文建 worker 池。
        # 旧口径是「先建池、worker 各自冷加载」，热缓存下这段白等 4.6-5.0 s；现在 worker
        # 只做 pickle.loads（约 0.17 s）。共享内存不可用时 share_context 返回 False，
        # worker 自动退回「读磁盘快照」路径，行为与冷加载逐字段一致。
        pool.share_context(context)
        pool.prepare()
        if context is not None:
            # 2026-12-03（离线滞后防御）：把 load_context 算出的「图鉴比背包旧」提示透出到报告，
            # 否则用户会在旧资源上跑出偏低胜率却不知道原因。
            for text in context.get("cache_warnings") or ():
                if text not in warnings:
                    warnings.append(text)

        cache = eval_mod.DefenderCache(context, opponent, scene_name, mode=mode)
        # R2-B3：`affix is None` = 调用方没指定（自动跟随守阵），此时允许搜索探索更优档位；
        # 显式整数 = 用户锁定（`--affix 7`），搜索绝不改档位，既有单测语义 100% 保持。
        affix_locked = affix is not None
        if affix is None:
            # 默认与守阵同款阵型加成（对称口径）：只用守阵真正注册的 0–9 值，不用另一套解析
            affix = cache.affix
            warnings.append("我方阵型加成按守阵同款 %d（对称口径；可用 --affix 覆写；"
                            "未显式锁定时搜索会探索更优档位）" % affix)
        elif isinstance(affix, bool) or not isinstance(affix, int) or not 0 <= affix <= 9:
            raise ValueError("阵型加成应为 0–9 的整数（收到 %r）" % (affix,))
        meta.update({"scene": scene_name, "mode": mode,
                     "mode_label": mode_rule.label if mode_rule else None,
                     "defense_buff": opponent.get("defense_buff"),
                     "unit_count": len(cache.enemy_units), "opponent_affix": cache.affix,
                     "bans": effective_bans.to_dict()})


        # ---- 真实战报先验（REC-3-1）--------------------------------------
        feedback = _feedback_context(context, opponent, benchmark_dir, warnings,
                                    base_of=cand_mod.roster_maps(context["src"],
                                                               context["roster"])[2])
        _fb_table, _fb_uid, _fb_base_of, _fb_cache = _feedback_parts(feedback)

        # ---- 候选 --------------------------------------------------------
        phase = time.perf_counter()
        progress("生成候选（模板库 + 守阵迁移）…")
        codes, code_warnings = cand_mod.load_template_codes(template_file, template_codes, warnings)
        warnings.extend(code_warnings)
        with eval_mod.memoized_registry():        # 图鉴索引只重建一次（见 memoized_registry 说明）
            candidates, cand_stats = cand_mod.generate_candidates(
                context["src"], context["roster"], capture_dir=capture_dir, opponent=opponent,
                template_codes=codes, max_candidates=params["max_candidates"],
                allow_substitute=allow_substitute, hero_priority=hero_priority, log=log,
                scene_name=scene_name, mode=mode, bans=effective_bans, affix=affix,
                benchmark_dir=benchmark_dir, benchmark_codes=benchmark_codes)
        timings["candidates"] = time.perf_counter() - phase
        # 旧版路径上的显式约束过滤（默认值 → 完全不动候选，逐位等价于原行为）：
        # `must_include_species` 在本模块内做「不含必带本体就淘汰」的后置过滤，
        # `speed_margin_min` 按候选级全队速度差做同口径筛选。两者都只在用户显式给了值时生效。
        if must_include_species or speed_margin_min is not None:
            candidates = _filter_explicit(candidates, must_include_species, speed_margin_min,
                                          context, scene_name, opponent, cache, warnings, log)
        for index, candidate in enumerate(candidates):
            candidate["index"] = index            # 与评估任务的 index 一一对应（搜索新增的接着往后排）
        if not candidates:
            report = _empty_report(meta, params, cand_stats, warnings, started, workers, cache=cache,
                                   scene_name=scene_name, affix=affix, search_params=search_params,
                                   mode=mode, mode_rule=mode_rule, bans=effective_bans)
            # B-2（2026-12-03）：0 候选时给出**可操作**的中文提示，而不是只回一句「没有生成任何
            # 合法候选」。只有「一个候选来源都没给」时才替换 error 文案；给了来源但全被校验刷掉的
            # 情形保留原 error，另加一条诊断（否则会掩盖真实的非法原因）。
            if not (codes or capture_dir or benchmark_dir or benchmark_codes):
                hint = ("没有提供任何候选来源：模板库与守阵迁移都是空的。请至少给出一种来源——"
                        "传入 --capture-dir（守阵库迁移）、--templates/--user-codes（常用阵型库），"
                        "或 --benchmark-templates（真实战报胜阵，存在 data/pvp_benchmarks 时默认开启）")
                report["error"] = hint
                if hint not in report["warnings"]:
                    report["warnings"].insert(0, hint)
            else:
                counts = "模板 %d 套 / 守阵 %d 套 / 战报胜阵 %d 套" % (
                    cand_stats.get("source_a", 0), cand_stats.get("source_b", 0),
                    cand_stats.get("source_benchmark", 0))
                note = ("候选来源非空但全部未通过校验（%s）：请检查背包是否含阵型里的本体、"
                        "场景主力上限是否满足，详见 skipped_reasons" % counts)
                if note not in report["warnings"]:
                    report["warnings"].insert(0, note)
            return report
        progress("候选 %d 套（模板 %d / 守阵 %d），开始粗筛…"
                 % (len(candidates), cand_stats.get("source_a", 0), cand_stats.get("source_b", 0)))

        # ---- 搜索上下文（先登记模板，保证搜索不重复产出同一套）---------------
        phase = time.perf_counter()
        search_context = None
        if search_params["rounds"] > 0:
            with eval_mod.memoized_registry():
                search_context = search_mod.SearchContext(
                    context["src"], context["roster"], scene_name=scene_name, cache=cache,
                    hero_priority=hero_priority, log=log, mode=mode, bans=effective_bans)
                # R2-REC-2：把候选生成阶段算好的守阵出场频次交给搜索——`counter_sub` 在
                # fast 档用这 2 个配额优先把「守阵高频 + 高阶 + 我方拥有」但精英阵没带的核心
                # 本体换进来（`SearchContext.priority_cores`），不再重复扫一遍 capture/。
                search_context.frequency = dict(
                    (int(key), int(value)) for key, value in
                    (cand_stats.get("core_frequency") or {}).items())
                search_context.frequency_total = int(
                    (cand_stats.get("meta_core") or {}).get("total_defends") or 0)
                # R2-B3：记下预算档位（affix 搜索的精英上限按档位取）与显式锁定的阵型加成。
                # 用户显式给 `affix=K` 时锁定，affix_switch 算子一律不产出；自动跟随守阵时不锁。
                search_mod.set_search_preset(search_context, preset)
                if affix_locked:
                    search_context.affix_lock = int(affix)
            for candidate in candidates:
                search_context.register(candidate)
        timings["search_setup"] = time.perf_counter() - phase

        # ---- 评估（整个流程只开一次进程池）---------------------------------
        pool.use_context(context, cache, mode=mode, bans=effective_bans)
        all_candidates = list(candidates)
        runs_by_index = {}
        rows = []
        finalists = []
        verify_report = None
        search_report = _empty_search_report(search_params)
        holdout_report = None
        baseline_report = None
        fine_index = set()
        fine_info = {"all_win": 0, "all_win_total": 0, "template_quota": 0, "by_rank": 0,
                     "selected": 0, "cap": 0, "valid": 0,
                     "fine_top_k": int(params.get("fine_top_k") or 0)}
        phase = time.perf_counter()
        # R2-REC-1：分块粗筛 + 可选早停。块边界只由**候选列表顺序**决定，判定在父进程
        # 做完一整块之后进行 ⇒ `workers=1` 与 `workers=N` 评估的候选集合完全相同。
        coarse_evaluated, coarse_info = _coarse_screen(
            pool, all_candidates, stage1_seeds, affix, params,
            early_stop=early_stop, chunk_size=coarse_chunk,
            protected_prefix=_protected_prefix(all_candidates),
            max_rounds=params.get("max_rounds"), log=progress)
        timings["coarse"] = time.perf_counter() - phase
        rows = eval_mod.sort_rows(_build_rows(all_candidates, pool.replies, affix=affix, feedback=feedback),
                                  coarse_stage=True)
        if coarse_info.get("coarse_early_stop_triggered"):
            progress("粗筛 %.1f s（早停：评估 %d/%d 套，跳过 %d 套），最好的一套胜率 %.0f%%"
                     % (timings["coarse"], coarse_info.get("coarse_evaluated"),
                        len(all_candidates), coarse_info.get("coarse_skipped"),
                        100.0 * (rows[0]["stats"]["win_rate"] if rows else 0.0)))
        else:
            progress("粗筛 %.1f s，最好的一套胜率 %.0f%%"
                     % (timings["coarse"], 100.0 * (rows[0]["stats"]["win_rate"] if rows else 0.0)))

        # ---- 不确定性补种（REC-3-3）-----------------------------------
        # 粗筛只有 3 颗种子时 1/3、2/3 这类高方差结果既可能是强阵被种子拖累，也可能是弱阵运气好；
        # 给**位于晋级边界附近**的这类候选补跑固定几颗种子再定去留。补种子集来自 seeds_refill()
        # （与 worker 数无关），且已与 holdout 校验不相交。
        phase = time.perf_counter()
        refill_rows, refill_info = _refill_coarse(pool, rows, params, affix, refill_seeds_list)
        if refill_rows:
            progress("不确定性补种：%d 套各补 %d 颗种子（%s）…"
                     % (len(refill_rows), len(refill_seeds_list),
                        _seed_range_text(refill_seeds_list)))
            rows = eval_mod.sort_rows(
                _build_rows(all_candidates, pool.replies, affix=affix, feedback=feedback),
                coarse_stage=True)
        timings["refill"] = time.perf_counter() - phase

        # ---- 难度自适应搜索预算（R3-2）--------------------------------
        # 判定只看粗筛结果（候选集合与 workers 数无关，因此判定完全确定）：
        #   saturated = 早停触发且全胜候选 >= 4；hard = 最高胜率 < 0.50；其余 normal。
        adaptive_mode = None
        adaptive_evidence = {}
        adaptive_overrides = {}
        search_rounds = int(search_params["rounds"])
        search_budget = dict(search_params["operators"])
        if adaptive_search and search_context is not None:
            adaptive_mode, adaptive_evidence = search_mod.adaptive_mode_of(
                rows, coarse_info, preset=preset)
            adaptive_overrides, search_rounds = search_mod.adaptive_budget(
                adaptive_mode, preset=preset, search_params=search_params)
            search_budget = search_mod.merge_search_budget(search_budget, adaptive_overrides)
            search_context.adaptive_mode = adaptive_mode
            search_context.adaptive_evidence = adaptive_evidence
            # saturated：speed_boost 只对临界先手（borderline）的精英触发
            search_context.speed_boost_only_borderline = (adaptive_mode == "saturated")
            progress("自适应搜索：%s（粗筛最高胜率 %.0f%%，全胜候选 %d；配额覆写 %s，轮数上限 %d）"
                     % ({"hard": "hard 高难定向破阵", "normal": "normal 标准配额",
                         "saturated": "saturated 饱和精简"}[adaptive_mode],
                        100.0 * float(adaptive_evidence.get("best_win_rate") or 0.0),
                        int(adaptive_evidence.get("coarse_all_win") or 0),
                        adaptive_overrides or "无", search_rounds))
        # R3-3：真实战报引导——同守阵实战胜阵保护进精英池、实战败阵优先变异
        real_guidance = {}
        if feedback:
            for row in rows:
                item = row.get("real_feedback") or {}
                wins = int(item.get("real_wins") or 0)
                losses = int(item.get("real_losses") or 0)
                if not (wins or losses):
                    continue
                real_guidance[row["code"]] = {
                    "real_wins": wins, "real_losses": losses,
                    "match": item.get("match"),
                    "guided": bool(losses > 0 and wins == 0)}
            if search_context is not None:
                search_context.real_guidance = dict(real_guidance)
            if real_guidance:
                guided_count = sum(1 for item in real_guidance.values() if item["guided"])
                winner_count = sum(1 for item in real_guidance.values()
                                   if item["real_wins"] and not item["real_losses"])
                progress("真实战报引导：命中 %d 套候选（实战胜阵 %d / 实战败阵 %d）"
                         % (len(real_guidance), winner_count, guided_count))

        # ---- 局部搜索（多轮，每轮从当前精英池变异）--------------------
        rounds_run = 0
        search_round_budgets = []
        if search_context is not None and search_rounds > 0:
            search_phase = time.perf_counter()
            previous_best = _top_rank_score(rows)
            for round_index in range(int(search_rounds)):
                elites = _elite_rows(rows, search_params["elites"], feedback=feedback)
                # R3-2：第 2 轮起是「爬山精修」，配额按 ADAPTIVE_HARD_ROUND2_SCALE 缩小
                # （原本被关掉的算子保持 0，绝不会被缩额逻辑重新打开）。
                round_ops = search_mod.round_budget(search_budget, round_index)
                if round_index > 0:
                    search_round_budgets.append(dict(round_ops))
                proposals = search_mod.propose_round(
                    search_context, elites, round_index=round_index,
                    budget=round_ops)
                if not proposals:
                    break
                offset = len(all_candidates)
                for candidate in proposals:
                    candidate["index"] = offset
                    offset += 1
                all_candidates.extend(proposals)
                _evaluate(pool, proposals, stage1_seeds, affix, stage="search",
                          max_rounds=params.get("max_rounds"))
                rows = eval_mod.sort_rows(_build_rows(all_candidates, pool.replies, affix=affix, feedback=feedback),
                                          coarse_stage=True)
                rounds_run = round_index + 1
                progress("搜索第 %d 轮：新增合法去重变异 %d 套（累计 %d 套候选）"
                         % (round_index + 1, len(proposals), len(all_candidates)))
                # R3-2：hard 模式的第 2 轮爬山只在第 1 轮带来**严格提升**时继续；
                # 不提升就立刻停（fast 档上限 2 轮，严控耗时）。
                current_best = _top_rank_score(rows)
                if round_index + 1 < int(search_rounds) and adaptive_mode == "hard":
                    improved = (current_best is not None and previous_best is not None
                                and current_best > previous_best + 1e-9)
                    if not improved:
                        progress("自适应搜索（hard）：第 %d 轮未带来严格提升"
                                 "（rank_score %.4f → %.4f），按「不提升即停」结束爬山"
                                 % (round_index + 1, previous_best or 0.0,
                                    current_best or 0.0))
                        break
                    previous_best = current_best
            timings["search"] = time.perf_counter() - search_phase
            search_report = search_context.summary(timings["search"])
            search_report["adaptive_mode"] = adaptive_mode
            search_report["rounds_run"] = rounds_run
            search_report["adaptive_overrides"] = dict(adaptive_overrides)
            search_report["adaptive_budget"] = dict(search_budget)
            # 第 2 轮起的实际配额（爬山精修），与第 1 轮分开记账，便于复核「省在哪」
            search_report["adaptive_round_budgets"] = [dict(item)
                                                       for item in search_round_budgets]
            search_report["adaptive_search"] = True
            search_report["real_guidance"] = dict(
                (code, dict(item)) for code, item in real_guidance.items())

        # ---- 精评（全胜保送 + 模板保底 + 全局竞争）--------------------
        fine_rows, fine_info = _fine_selection(rows, params["fine_top_k"],
                                               params.get("fine_cap_ratio")
                                               or FINE_CAP_RATIO)
        fine_index = set(row["index"] for row in fine_rows)
        phase = time.perf_counter()
        if stage2_seeds and fine_rows:
            progress("粗筛 %.1f s，晋级 %d 套精评到 %d 种子（全胜保送 %d 席、"
                     "纯模板保留 %d 席，硬顶 %d）…"
                     % (timings["coarse"], len(fine_rows), params["fine_seeds"],
                        fine_info.get("all_win", 0), fine_info.get("template_quota", 0),
                        fine_info.get("cap", 0)))
            jobs = [{"index": row["index"], "code": row["code"], "affix": row["affix"],
                     "seeds": stage2_seeds, "max_rounds": params.get("max_rounds")}
                    for row in fine_rows]
            _evaluate(pool, jobs, None, affix, stage="fine", raw_jobs=True,
                      max_rounds=params.get("max_rounds"))
        timings["fine"] = time.perf_counter() - phase

        # ---- 定序补种子（只给 Top refine_top_k 套；压低 Top 3 边界的选择偏差）----
        phase = time.perf_counter()
        refine_rows = []
        if refine_seeds and int(params.get("refine_top_k") or 0) > 0:
            ranked_now = eval_mod.sort_rows(_build_rows(all_candidates, pool.replies, affix=affix, feedback=feedback))
            # 只给**进了精评**的候选补种子：补种子的唯一用途是拉开 Top 3 的排序，
            # 没进精评的候选根本不参与展示与导出，给它补种子纯属浪费
            refine_rows = [row for row in ranked_now
                           if (row.get("stats") or {}).get("valid")
                           and row["index"] in fine_index][:int(params["refine_top_k"])]
            if refine_rows:
                progress("定序补种子：Top %d 套再补 %d 颗种子（共 %d 颗）…"
                         % (len(refine_rows), len(refine_seeds),
                            params["fine_seeds"] + params["refine_seeds"]))
                jobs = [{"index": row["index"], "code": row["code"], "affix": row["affix"],
                         "seeds": refine_seeds, "max_rounds": params.get("max_rounds")}
                        for row in refine_rows]
                _evaluate(pool, jobs, None, affix, stage="refine", raw_jobs=True,
                          max_rounds=params.get("max_rounds"))
        timings["refine"] = time.perf_counter() - phase

        rows = eval_mod.sort_rows(_build_rows(all_candidates, pool.replies, affix=affix, feedback=feedback))
        finalist_rows = [row for row in rows if row["index"] in fine_index]
        displayed = finalist_rows or rows
        # 展示集合过滤掉「没进精评」的粗筛行之后必须重编连续名次：sort_rows 编的是全集名次，
        # 直接拿它展示会出现 1,2,3,4,5,13 这种跳号（终端 # 列、report rows/top/export/holdout.rows 都会受影响）。
        for position, row in enumerate(displayed, 1):
            row["rank"] = position
        coarse_only_rows = [row for row in rows if row["index"] not in fine_index]
        for position, row in enumerate(coarse_only_rows, 1):
            row["rank"] = position
        top_rows = displayed[:params["top"]]
        phase = time.perf_counter()
        export = _export_codes(top_rows)
        timings["export"] = time.perf_counter() - phase

        # ---- 独立 holdout 验证（防过拟合门禁）--------------------------
        if holdout_seed_list and displayed:
            phase = time.perf_counter()
            progress("独立验证：在 holdout 种子 %s 上重跑 Top %d…"
                     % (_seed_range_text(holdout_seed_list),
                        min(len(displayed), max(HOLDOUT_TOP_N, params["top"]))))
            holdout_report = _holdout_block(
                pool, displayed, rows, params, affix, holdout_seed_list,
                template_quota=TEMPLATE_ELITE_QUOTA, fine_index=fine_index,
                compare_template=bool(compare_template_baseline or enable_search),
                max_rounds=params.get("max_rounds"))
            timings["holdout"] = time.perf_counter() - phase

        # ---- 人工基线对照 ---------------------------------------------
        # **种子集必须严格一致**：开启 holdout 时基线跑 holdout 种子，Top10 的胜率也取同一批
        # holdout 统计（holdout_report["stats"]），不再拿搜索期的 row["win_rate"] 比；
        # 未开 holdout 时两边都跑同一套「搜索期精评种子」（stage1 + stage2，不含只给 Top5 的
        # refine 种子），并在报告里写明对比来源。
        if baseline_code_list:
            phase = time.perf_counter()
            if holdout_seed_list:
                comparison_seeds = list(holdout_seed_list)
                comparison_source = "holdout"
                holdout_stats_now = (holdout_report or {}).get("stats") or {}
                top_stats = dict((row["index"], holdout_stats_now.get(row["index"]) or {})
                                 for row in displayed[:HOLDOUT_TOP_N])
            else:
                comparison_seeds = list(stage1_seeds + stage2_seeds)
                comparison_source = "same_seeds"
                top_stats = _holdout_stats(pool, displayed[:HOLDOUT_TOP_N], comparison_seeds,
                                           affix, offset=30000,
                                           max_rounds=params.get("max_rounds"))
            progress("人工基线对照：%d 套（%s，对比口径 %s）…"
                     % (len(baseline_code_list), _seed_range_text(comparison_seeds),
                        "独立 holdout 种子" if comparison_source == "holdout"
                        else "与推荐同批精评种子"))
            baseline_report = _baseline_block(
                pool, context, displayed, params, affix, scene_name,
                comparison_seeds, baseline_code_list,
                comparable_tolerance=comparable_tolerance,
                max_rounds=params.get("max_rounds"),
                top_stats=top_stats, comparison_source=comparison_source,
                mode=mode, bans=effective_bans, baseline_affix=baseline_affix)
            timings["baselines"] = time.perf_counter() - phase

        if verify and top_rows:
            phase = time.perf_counter()
            progress("复验 Top-%d（pvp_input 合法性 + 阵型代码往返）…" % len(top_rows))
            verify_report = verify_top(top_rows, pool,
                                       seeds=(stage1_seeds + stage2_seeds)[:verify_seeds])
            timings["verify"] = time.perf_counter() - phase
        if pool.in_process:
            pool.upsert_worker(eval_mod.worker_state() or {})
        worker_summary = pool.worker_summary()
        timings["total"] = time.perf_counter() - started

        # ---- 报告 ---------------------------------------------------------
        if search_report.get("enabled"):
            search_report["promoted_to_top"] = sum(1 for row in top_rows
                                                   if row["source"] == "search")
            search_report["promoted_to_top_ratio"] = (
                float(search_report["promoted_to_top"]) / len(top_rows)) if top_rows else 0.0
            search_report["evaluated"] = len(all_candidates) - len(candidates)
            search_report["produced"] = dict(
                (op, sum(1 for row in rows if row["source"] == "search"
                         and (row["candidate"].get("operator") == op)))
                for op in search_mod.OPERATORS)
            search_report["elites_per_round"] = int(search_params["elites"])
            search_report["budget"] = dict(search_params["operators"])
            # REC-3-4：阵型加成敏感度（同阵容换档位后的胜率极差），只读已评估结果
            search_report["affix_sensitivity"] = search_mod.affix_sensitivity(
                rows, variants=(search_context.affix_variants if search_context is not None else ()))
        if holdout_report is not None:
            holdout_report["rows"] = _holdout_rows_public(displayed, holdout_report["stats"])

        public_rows = []
        holdout_stats = (holdout_report or {}).get("stats") or {}
        for row in displayed:
            public_rows.append(public_row(row, holdout=holdout_stats.get(row["index"])))
        public_top = []
        for row in top_rows:
            public_top.append(public_row(row, holdout=holdout_stats.get(row["index"])))

        # ---- B-3（2026-12-03）：Wilson 并列标记 + 守阵无判别力告警 ----------------
        tie_info = _tie_diagnostics(public_top)
        for index, item in enumerate(public_top):
            item["tied_with_top"] = bool(tie_info["rows"].get(index))
        report_tie = int(tie_info.get("top_tie_count") or 0)
        no_discrimination = _no_discrimination_warning(public_top)
        if no_discrimination and no_discrimination not in warnings:
            warnings.append(no_discrimination)
        # R2-REC-3（2026-12-05）：把「区分度」从一句自由文本升级成**结构化字段**：
        # `no_discrimination` 给上层判定要不要展示「Top1 推荐」，`discrimination_summary`
        # 给出 Top-K 的胜率分布与判别力分档（饱和时 Top1 只是次级排序键选出来的）。
        discrimination = discrimination_summary(public_top)
        no_discrimination_flag = bool(discrimination.get("no_discrimination"))

        # B-3（2026-12-03）：holdout 未启用时**绝不静默**。线上默认 holdout_seeds=0，
        # 若不给提示，用户会把「搜索期 30 颗种子满分」当成已过拟合验证。
        if not holdout_seed_list:
            holdout_note = ("未启用独立种子 holdout 复核（holdout_seeds=0）：当前胜率只来自搜索期种子，"
                            "可能存在种子过拟合；需要复核时加 --holdout-seeds 10")
            if holdout_note not in warnings:
                warnings.append(holdout_note)

        # R3-3：守阵级真实战报信任校验（只读）。没有该守阵的历史对局时默认不输出（零噪音）；
        # `benchmark_holdout=True`（CLI --benchmark-holdout）时即使没有也给出 available=False 的
        # 说明块，方便用户确认「这次确实查过」。
        real_benchmark = _real_benchmark_check(benchmark_dir, opponent, rows, feedback=feedback,
                                               force=bool(benchmark_holdout))
        if real_benchmark and real_benchmark.get("warning"):
            if real_benchmark["warning"] not in warnings:
                warnings.append(real_benchmark["warning"])
            progress("⚠ " + real_benchmark["warning"])

        report = {
            "ok": True,
            "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "scene": scene_name,
            "mode": mode,
            "mode_label": mode_rule.label if mode_rule else None,
            "mode_rule": mode_rule.to_dict() if mode_rule else None,
            "bans": effective_bans.to_dict(),
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "redlines": list(arena_config.REDLINES),
            "params": dict(params, workers=workers, affix=affix, mode=mode,
                           search=dict(search_params, enabled=bool(search_params["rounds"] > 0),
                                       adaptive_search=bool(adaptive_search),
                                       adaptive_mode=adaptive_mode,
                                       adaptive_overrides=dict(adaptive_overrides),
                                       rounds_run=rounds_run),
                           holdout_seeds=int(holdout_seeds or 0),
                           holdout_seed_start=int(holdout_seed_start if holdout_seed_start is not None
                                                  else 1000),
                           baseline_count=len(baseline_code_list),
                           baseline_affix=baseline_affix,
                           # R2-REC-1：粗筛早停的生效值（None 时按档位解析）与块大小；
                           # workers_configured 保留「调用方要了几个」，workers 是实际用的
                           workers_configured=int(workers_configured),
                           coarse_early_stop=bool(early_stop),
                           coarse_chunk_size=int(coarse_chunk)),
            "opponent": cache.summary(),
            "meta": meta,
            "candidates": dict(cand_stats, benchmark_dir=benchmark_dir or None),
            "search": search_report,
            # R3-3：守阵级真实战报信任块（无历史对局时为 None）
            "real_benchmark_check": real_benchmark,
            # R3-2：自适应搜索的顶层镜像（便于 CLI/报告直接读，不必往下挖 search）
            "adaptive_mode": (search_report or {}).get("adaptive_mode"),
            "fine_selection": fine_info,
            "evaluation": {
                "coarse": {"seeds": stage1_seeds, "candidates": len(candidates),
                           "seconds": round(timings.get("coarse") or 0.0, 3),
                           # R2-REC-1：分块粗筛早停的完整记账（评估/跳过/块数/门槛/全胜数）
                           "early_stop": bool(coarse_info.get("early_stop")),
                           "early_stop_triggered": bool(
                               coarse_info.get("coarse_early_stop_triggered")),
                           "evaluated": int(coarse_info.get("coarse_evaluated") or 0),
                           "skipped": int(coarse_info.get("coarse_skipped") or 0),
                           "chunks": int(coarse_info.get("coarse_chunks") or 0),
                           "chunk_size": int(coarse_info.get("coarse_chunk_size") or 0),
                           "stop_threshold": int(coarse_info.get("coarse_stop_threshold") or 0),
                           "all_win": int(coarse_info.get("coarse_all_win") or 0),
                           "protected_prefix": int(
                               coarse_info.get("coarse_protected_prefix") or 0)},
                "fine": {"seeds": stage2_seeds, "top_k": len(fine_index),
                         "two_stage_seeds": stage1_seeds + stage2_seeds,
                         "seconds": round(timings.get("fine") or 0.0, 3)},
                # P0-1（Round 2）：定序补种子那一波的精确名单（不只记条数），
                # 让「精评种子 → 定序补种」在报告里可复核
                "refine": {"seeds": refine_seeds, "top_k": len(refine_rows),
                           "labels": [row.get("label") for row in refine_rows],
                           "seconds": round(timings.get("refine") or 0.0, 3)},
                # REC-3-3：不确定性补种的记账（种子集、命中套数、标签、实际补跑场次）
                "refill": dict(refill_info, seconds=round(timings.get("refill") or 0.0, 3)),
                "workers": workers, "worker_processes": worker_summary["worker_processes"],
                # R2-REC-1：粗筛早停的平铺字段（任务书要求写在 `report["evaluation"]` 下）
                "coarse_early_stop_triggered": bool(
                    coarse_info.get("coarse_early_stop_triggered")),
                "coarse_evaluated": int(coarse_info.get("coarse_evaluated") or 0),
                "coarse_skipped": int(coarse_info.get("coarse_skipped") or 0),
                "workers_configured": int(workers_configured),
                # R2-REC-1：进程池只建一次的可审计证据 + 是否提前预热（与资源加载重叠）
                "pool_builds": int(worker_summary.get("pool_builds") or 0),
                "pool_prepared": bool(worker_summary.get("pool_prepared")),
                # R3-1：上下文快照缓存 / 共享内存分发的审计字段
                # context_cache_hit = 主进程是否命中磁盘快照；shm_enabled = 是否真的把上下文
                # 通过共享内存交给 worker（false 表示降级到各自读磁盘快照的旧路径）。
                "context_cache_hit": bool((context.get("context_cache") or {}).get("hit")),
                "context_cache": dict(context.get("context_cache") or {}),
                "context_source": context.get("context_source"),
                "context_load_seconds": round(float(context.get("load_seconds") or 0.0), 4),
                "context_load_profile": dict(context.get("load_profile") or {}),
                "shm_enabled": bool(worker_summary.get("shm_enabled")),
                "shm_bytes": int(worker_summary.get("shm_bytes") or 0),
                "shm_seconds": float(worker_summary.get("shm_seconds") or 0.0),
                "pool_init_seconds": worker_summary.get("pool_init_seconds"),
                "worker_init_seconds_max": float(
                    worker_summary.get("worker_init_seconds_max") or 0.0),
                "context_sources": list(worker_summary.get("context_sources") or ()),
                "memo_reused_seeds": int(worker_summary.get("memo_reused_seeds") or 0),
                "resource_loads": worker_summary["resource_loads"],
                "defender_builds": worker_summary["defender_builds"],
                "candidates_built": worker_summary["candidates_built"],
                "stage_seconds": worker_summary["stage_seconds"],
                "search_candidates": len(all_candidates) - len(candidates),
                "seconds": dict((key, round(value, 3)) for key, value in timings.items()),
            },
            "rows": public_rows,
            "top": public_top,
            # B-3（2026-12-03）：Top-1 与其他候选「Wilson 区间重叠且 rank_score 相同」的并列数，
            # 以及逐候选的 tied_with_top 标记（已写进 public_top 各行）。
            "top_tie_count": report_tie,
            "top_tied": [index for index in range(len(public_top))
                     if public_top[index].get("tied_with_top")],
            # R2-REC-3（2026-12-05）：区分度结构化字段。`no_discrimination=True` 表示
            # Top-K 里 >=80% 候选的模拟胜率 >= 95%（至少 2 套），此时「Top1」只是次级
            # 排序键（先手稳定性 / 最低存活 / Wilson 上界）选出来的，不代表真有判别力。
            "no_discrimination": no_discrimination_flag,
            "discrimination_summary": discrimination,
            "coarse_only": [public_row(row, holdout=holdout_stats.get(row["index"]))
                            for row in coarse_only_rows],
            "holdout": _public_holdout(holdout_report),
            "baselines": _public_baselines(baseline_report),
            "export": export,
            "verify": verify_report,
            "disclaimers": list(DISCLAIMERS),
            "warnings": warnings + list(cand_stats.get("warnings") or ()),
            "timings": dict((key, round(value, 3)) for key, value in timings.items()),
        }
    finally:
        pool.close()
    return report



def _filter_explicit(candidates, must_include_species, speed_margin_min, context, scene_name,
                     opponent, cache, warnings, log):
    """旧版后端上的显式约束后置过滤（`must_include_species` / `speed_margin_min`）。

    **两个参数都为默认值时本函数根本不会被调用**，因此既有行为逐位不变。给了值时：

    - `must_include_species`：候选的地点（`candidate["lineup"]["mains"]` 与 `links`）里必须
      含该本体的全部目标，否则淘汰（皮肤按本体归并，与 `genome.RosterMap.base_of` 同口径）；
    - `speed_margin_min`：我方全队速度（主精灵 + 独立占格的契约/召唤，与引擎先手口径一致）
      减守阵全队速度 ≥ 该值，否则淘汰。

    淘汰掉的套数写进 `warnings`，绝不静默丢候选。全部淘汰时返回空列表
    （调用方会走既有的「0 候选」报告分支，并带上用可读原因）。
    """
    from .solver.genome import RosterMap

    src, roster = context["src"], context["roster"]
    mapping = RosterMap(roster, src)
    wanted = set()
    for race in must_include_species or ():
        base = mapping.base_of(race)
        wanted.add(int(base if base is not None else race))
    margin = None if speed_margin_min is None else float(speed_margin_min)
    kept = []
    dropped_must = 0
    dropped_speed = 0
    for candidate in candidates or ():
        lineup = candidate.get("lineup") or {}
        present = set()
        for item in lineup.get("mains") or ():
            base = mapping.base_of(item.get("race"))
            if base is not None:
                present.add(int(base))
        for item in lineup.get("links") or ():
            base = mapping.base_of(item.get("race"))
            if base is not None:
                present.add(int(base))
        if wanted and not wanted.issubset(present):
            dropped_must += 1
            continue
        if margin is not None:
            own = _candidate_team_speed(lineup, mapping, src)
            enemy = _enemy_team_speed(cache)
            if own is None or enemy is None or (own - enemy) < margin:
                dropped_speed += 1
                continue
        kept.append(candidate)
    if dropped_must:
        text = ("必带精灵过滤：淘汰 %d 套不含指定本体（%s）的候选"
                % (dropped_must, "、".join(str(base) for base in sorted(wanted))))
        if text not in warnings:
            warnings.append(text)
        log("推荐：" + text)
    if dropped_speed:
        text = ("先手余量过滤：淘汰 %d 套全队速度差不足 %.0f 的候选"
                % (dropped_speed, margin or 0.0))
        if text not in warnings:
            warnings.append(text)
        log("推荐：" + text)
    return kept


def _candidate_team_speed(lineup, mapping, src):
    """候选阵容的全队速度（主精灵 + 独立占格的契约/召唤；不含神使，与引擎口径一致）。"""
    total = 0.0
    counted = 0
    for item in lineup.get("mains") or ():
        base = mapping.base_of(item.get("race"))
        if base is None:
            continue
        value = _panel_speed(mapping, base, src)
        if value is None:
            continue
        total += value
        counted += 1
    for item in lineup.get("links") or ():
        if (item.get("kind") or "契约") == "神使":
            continue
        base = mapping.base_of(item.get("race"))
        if base is None:
            continue
        value = _panel_speed(mapping, base, src)
        if value is None:
            continue
        total += value
        counted += 1
    return total if counted else None


def _panel_speed(mapping, base, src):
    """本体开战速度：背包实际养成值优先，其次图鉴 `speed`（与 `recommend_search` 同源）。"""
    for pet in mapping.pets_of(base) or ():
        value = pet.get("speed")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if float(value) > 0:
            return float(value)
    record = (src.get("dictionary") or {}).get(str(base)) or {}
    value = record.get("speed")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) > 0:
        return float(value)
    return None


def _enemy_team_speed(cache):
    """守阵全队速度（主精灵 + 契约/召唤；任一方缺速度时返回 None，绝不拿 0 冒充）。"""
    total = 0.0
    counted = 0
    for unit in getattr(cache, "enemy_units", ()) or ():
        relation = unit.get("relation") or {}
        if relation.get("kind") not in (None, "契约", "召唤"):
            continue
        value = unit.get("speed")
        if value is None:
            value = (unit.get("panel") or {}).get("速度")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        total += float(value)
        counted += 1
    return total if counted else None


def _evaluate(pool, items, seeds, affix, stage=None, raw_jobs=False, max_rounds=None):
    """把候选/任务统一成 jobs 交给进程池（raw_jobs=True 时 items 已经是 jobs）。

    R2-B3（候选级 affix 贯通）：每个 job 的 `affix` 优先取**候选自身**的有效档位
    （`item["affix"]`，由 affix_switch 算子或调用方写死），只有候选没指定时才回落到本次
    评估的全局 `affix`。旧实现一律写全局值，搜索出的不同档位变体会被按同一个档位评估，
    「评估口径 = 交付口径」的断言（affix_match）就是假的。
    """
    if raw_jobs:
        jobs = list(items)
    else:
        jobs = [{"index": item.get("index"), "code": item["code"],
                 "affix": (item.get("affix") if item.get("affix") is not None else affix),
                 "seeds": list(seeds), "max_rounds": max_rounds} for item in items]
    if not jobs:
        return {}
    return pool.evaluate(jobs, stage=stage)


def _refill_coarse(pool, rows, params, affix, seeds, feedback=None):
    """不确定性补种：给粗筛边界候选补跑固定种子，并把结果并进 `pool.replies`。

    REC-3-3。返回 `(补种的 row 列表, 记账)`；`seeds` 为空或没有边界候选时 **不跑任何种子**
    （`workers=1` 与 `workers=N` 因此逐字段完全一致：谁跑、跑几颗、按什么顺序都由这里决定，
    与进程池的调度顺序无关）。

    并进 `pool.replies` 时按 seed 去重并升序重排（`cand_mod.merge_runs`），所以补种后的统计与
    「一次性把粗筛种子 + 补种子全跑完」逐字段相同。
    """
    info = {"seeds": list(seeds or ()), "targets": 0, "labels": [], "runs": 0}
    seeds = list(seeds or ())
    if not seeds or not rows:
        return [], info
    targets = cand_mod.refill_targets(rows, params.get("fine_top_k"))
    if not targets:
        return [], info
    jobs = [{"index": row["index"], "code": row["code"], "affix": row.get("affix"),
             "seeds": list(seeds), "max_rounds": params.get("max_rounds")}
            for row in targets]
    replies = pool.run(jobs)
    extra = {}
    for reply in replies:
        index = reply.get("index")
        extra[index] = list(reply.get("runs") or ())
    for row in targets:
        merged = cand_mod.merge_runs(pool.replies.get(row["index"]) or (),
                                     extra.get(row["index"]) or ())
        pool.replies[row["index"]] = merged
        info["runs"] += len(extra.get(row["index"]) or ())
    info["targets"] = len(targets)
    info["labels"] = [row.get("label") for row in targets]
    return targets, info

#: R3-3（2026-12-05）：命中「同守阵实战胜阵」的候选最多额外保护几套进精英池。
#: 只补 2 套：既保证真实赢过的阵容不会被饱和平局按 rank_score 挤出变异池，
#: 又不会让搜索预算被历史胜阵独占。
REAL_WIN_PROTECT_MAX = 2


def _top_rank_score(rows):
    """已排序行 → 第一套有效候选的 `rank_score`（没有有效行返回 None）。

    R3-2：hard 模式「第 2 轮爬山必须严格提升」的判定基准——用统一排序主键，
    不另造一套「胜率提升」口径（rank_score 已含 Wilson 下界与全部稳定性惩罚）。
    """
    for row in rows or ():
        stats = (row or {}).get("stats") or {}
        if stats.get("valid"):
            value = stats.get("rank_score")
            return float(value) if isinstance(value, (int, float)) else 0.0
    return None


def _elite_rows(rows, count, feedback=None):
    """当前精英池：按统一排序取前 count 套（只取有有效场次的）。

    R3-3（2026-12-05）：`feedback` 给定时做两条**真实战报引导**（只读已评估行上的
    `real_feedback`，不额外跑模拟）：

    1. 命中「同守阵实战胜阵（real_wins>0 / real_losses==0）」的候选最多保护
       `REAL_WIN_PROTECT_MAX` 套进精英池，不会被饱和平局按 rank_score 挤出去；
    2. 命中「同守阵实战败阵（real_losses>0 / real_wins==0）」的候选**排到最前**——
       `propose` 的多精英轮转会优先把配额给它们做换人/换技能/换位，探索破局变体，
       而不是在原来那套输过的阵容上原地微调。

    `feedback` 为 None 时与旧实现逐位一致（`valid[:count]`）。
    """
    valid = [row for row in rows if (row.get("stats") or {}).get("valid")]
    limit = max(1, int(count or 1))
    if not valid:
        return []
    if not feedback:
        return valid[:limit]
    order = dict((row["index"], position) for position, row in enumerate(valid))

    def _kind(row):
        item = row.get("real_feedback") or {}
        wins = int(item.get("real_wins") or 0)
        losses = int(item.get("real_losses") or 0)
        if wins and not losses:
            return "win"
        if losses and not wins:
            return "loss"
        return None

    # 实战败阵优先变异：先占据精英席位（轮转配额按流顺序发放，越靠前越先拿到配额），
    # 再用统一排序把剩余名额补满——败阵行即使 rank_score 很低也必须进池，否则「打输过的那套」
    # 永远拿不到换人/换技能/换位的探索机会。
    losers = [row for row in valid if _kind(row) == "loss"][:limit]
    elites = list(losers)
    chosen = set(row["index"] for row in elites)
    for row in valid:
        if len(elites) >= limit:
            break
        if row["index"] in chosen:
            continue
        chosen.add(row["index"])
        elites.append(row)
    # 命中的实战胜阵在名额还有富余时额外保护（最多 REAL_WIN_PROTECT_MAX 套）
    protected = [row for row in valid
                 if _kind(row) == "win" and row["index"] not in chosen]
    return elites + protected[:REAL_WIN_PROTECT_MAX]


def _fine_selection(rows, fine_top_k, fine_cap_ratio=FINE_CAP_RATIO):
    """精评入围集合 = 粗筛全胜保送 + 纯模板精英保底 + 全局 Top 补齐（Phase 2 / P0-1）。

    为什么改：粗筛只有 3 颗种子，wilson_lower 只有 4 个离散值（0.4385/0.2077/0.0615/0.0），
    128 套候选被压成 4 档；旧实现只取 `fine_top_k` 名，实测把 24 套「3/3 全胜且独立 30 种子仍 ≥90%」
    的方案挡在精评之外（漏荐率 22.2%）。现在的顺序是：

    1. **粗筛全胜保送**：`win_rate >= 1 - 1e-9` 一律进精评（3 场全胜是唯一无噪声的信号）；
    2. **模板精英保底**：最多 TEMPLATE_ELITE_QUOTA 席，且**要求 `win_rate > 0`**（0 胜模板不占席）；
    3. **全局 Top 补齐** 至 `fine_top_k`；
    4. **硬顶 `fine_cap_ratio × fine_top_k`**：全胜过多时按 rank_score 截断，防精评耗时爆炸。

    返回 `(selected, info)`；info 是报告用的记账（all_win / template_quota / by_rank / selected / cap）。
    """
    info = {"all_win": 0, "all_win_total": 0, "template_quota": 0, "by_rank": 0,
            "selected": 0, "cap": 0, "valid": 0, "fine_top_k": 0}
    valid = [row for row in rows if (row.get("stats") or {}).get("valid")]
    info["valid"] = len(valid)
    limit = max(0, int(fine_top_k or 0))
    info["fine_top_k"] = limit
    if not valid or limit <= 0:
        return [], info
    ratio = max(1.0, float(fine_cap_ratio or 1.0))
    cap = max(limit, int(round(limit * ratio)))
    info["cap"] = cap
    selected, chosen = [], set()

    def take(row, bucket):
        if row["index"] in chosen or len(selected) >= cap:
            return False
        chosen.add(row["index"])
        selected.append(row)
        info[bucket] = info.get(bucket, 0) + 1
        return True

    # ① 粗筛全胜保送（同一 win_rate 层里没有判别力，全部纳入）
    all_win_rows = [row for row in valid
                    if float((row.get("stats") or {}).get("win_rate") or 0.0) >= 1.0 - 1e-9]
    info["all_win_total"] = len(all_win_rows)
    for row in all_win_rows:
        take(row, "all_win")
    # ② 模板精英保底（必须是真有胜场的模板，避免 0 胜残阵占席）
    template_rows = [row for row in valid if row["source"] != "search"
                     and float((row.get("stats") or {}).get("win_rate") or 0.0) > 0.0]
    quota = min(TEMPLATE_ELITE_QUOTA, len(template_rows), limit)
    for row in template_rows[:quota]:
        take(row, "template_quota")
    # ③ 全局 Top 补齐至 fine_top_k（rows 已按 sort_key 排好）
    for row in valid:
        if len(selected) >= limit:
            break
        take(row, "by_rank")
    info["selected"] = len(selected)
    return selected, info


def _feedback_parts(feedback):
    """真实反馈上下文 → `(表, 守阵 uid, base_of, 解析缓存)`；没给反馈时全部为 None。"""
    if not isinstance(feedback, dict):
        return None, None, None, None
    return (feedback.get("table"), feedback.get("uid"), feedback.get("base_of"),
            feedback.get("cache"))


def _feedback_context(context, opponent, benchmark_dir, warnings, base_of=None):
    """加载真实战报先验并组装 `_build_rows` 需要的上下文（未传目录时返回 None）。

    REC-3-1：`benchmark_dir` 只在**显式传入且含 index.json** 时才启用；此时把该守阵的历史
    真实胜负聚合进 `real_feedback`。目录不可用/没有任何匹配时返回 None（先验恒 0.0）。
    """
    if not benchmark_dir:
        return None
    table = eval_mod.load_real_feedback(benchmark_dir, base_of=base_of, warnings=warnings)
    if table is None:
        return None
    uid = eval_mod._as_int((opponent or {}).get("uid"))
    stats = table.get("meta") or {}
    text = ("真实战报先验已启用：%s（%d 条记录、%d 条可用、%d 个守阵-阵容键）"
            % (stats.get("dir") or benchmark_dir, stats.get("records") or 0,
               stats.get("usable") or 0, stats.get("keys") or 0))
    if text not in warnings:
        warnings.append(text)
    if uid is None:
        text = "真实战报先验：守阵 uid 未知，无法匹配历史对局，本次先验恒 0"
        if text not in warnings:
            warnings.append(text)
    return {"table": table, "uid": uid, "base_of": base_of, "cache": {}, "meta": stats}

def _note_worker(stats, seen):
    """按进程号记一次 Worker 状态（资源加载/敌方装配次数按**进程**算，不按回包数）。"""
    pid = stats.get("pid")
    if pid is None:
        return
    seen[pid] = stats


def _build_rows(candidates, runs_by_index, affix=None, feedback=None):
    """候选 + 逐场结果 → 待排序的行（index/code/source/label/stats/…；不写 rank）。

    affix 是本次评估**实际生效**的我方阵型加成：候选自身没指定（None）时就是它。

    REC-3-1（2026-12-05）：`feedback` 给定时（`{"table", "uid", "base_of"}`，由
    `_feedback_context` 组装），每行多出 `real_feedback` 与 `prior_delta`，并把
    `rank_score` 改成 `模拟 rank_score + prior_delta`——纯模拟值另存 `sim_rank_score`。
    表为 None 时 `prior_delta` 恒 0.0、`rank_score` 与旧口径逐位相同（默认零行为变化）。
    """
    table, uid, base_of, cache = _feedback_parts(feedback)
    rows = []
    for position, candidate in enumerate(candidates):
        index = candidate.get("index")
        if index is None:
            index = position
        runs = runs_by_index.get(index)
        if not runs:
            continue
        stats = eval_mod.aggregate_runs(runs)
        effective_affix = candidate["affix"] if candidate["affix"] is not None else affix
        feedback_row = eval_mod.feedback_for(candidate["code"], uid, table, base_of=base_of,
                                             cache=cache)
        sim_score = float(stats.get("rank_score") or 0.0)
        prior_delta = float(feedback_row.get("prior_delta") or 0.0)
        if prior_delta:
            # 先验只加在**排序主键**上；纯模拟值仍完整可见（sim_rank_score / wilson_lower），
            # 报告里 wilson 区间与胜率一律是纯模拟读数，不掺先验。
            stats = dict(stats, sim_rank_score=sim_score, prior_delta=prior_delta,
                         rank_score=sim_score + prior_delta)
        rows.append({"index": index, "candidate": candidate, "code": candidate["code"],
                     "signature": candidate["signature"], "source": candidate["source"],
                     "label": candidate["label"], "affix": effective_affix,
                     "real_feedback": feedback_row, "prior_delta": prior_delta,
                     "sim_rank_score": sim_score,
                     "operator": candidate.get("operator"),
                     "parent_code": candidate.get("parent_code"),
                     "mutation_note": candidate.get("mutation_note"),
                     "warnings": list(candidate.get("warnings") or ()),
                     "lineup": candidate.get("lineup"), "meta": candidate.get("meta") or {},
                     "roundtrip_ok": candidate.get("roundtrip_ok", True),
                     "stats": stats, "stability": stats["stability_penalty"],
                     "rank_score": stats["rank_score"], "seeds": list(stats.get("seeds") or ()),
                     "win_rate": stats.get("win_rate"),
                     "wilson_lower": stats.get("wilson_lower"),
                     "wilson_upper": stats.get("wilson_upper"),
                     "avg_rounds": stats.get("avg_rounds"), "avg_alive": stats.get("avg_alive"),
                     "errors": stats.get("errors"),
                     "runs": len(runs)})
    return rows


def _row_affix_match(row):
    """公开行用：导出代码里的 a 与评估用的 affix 是否一致（解不开返回 None）。

    Phase 2（P1-4）：评估口径 = 交付口径，这条断言写进每一行，防止「评估 6 档、导出 0 档」回归。
    """
    code = row.get("code")
    if not code:
        return None
    try:
        affix_in_code = int(decode_formation(code).get("a") or 0)
    except Exception:                                      # noqa: BLE001
        return None
    expected = row.get("affix")
    expected = 0 if expected is None else int(expected)
    return affix_in_code == expected


def public_row(row, holdout=None):
    """行 → 可 JSON 序列化的公开结构（去掉内部 decoded/实例对象）。"""
    stats = row.get("stats") or {}
    lineup = row.get("lineup") or {}
    out = {
        "rank": row.get("rank"),
        # R2-REC-1/R2-REC-3：候选在**评估顺序**里的下标（粗筛分块早停按它判定，报告里也能
        # 直接复核「哪几套被早停跳过」；公开行里此前没有这个键）
        "index": row.get("index"),
        "label": row.get("label"),
        "source": row.get("source"),
        "affix": row.get("affix"),
        "code": row.get("code"),
        "formation_code": row.get("code"),
        "code_roundtrip_ok": bool(row.get("roundtrip_ok")),
        "signature": row.get("signature"),
        "meta": row.get("meta") or {},
        "operator": row.get("operator"),
        "parent_code": row.get("parent_code"),
        "mutation_note": row.get("mutation_note"),
        "stats": dict((key, value) for key, value in stats.items()
                      if key != "stability_penalty"),
        "win_rate": stats.get("win_rate"),
        "wilson_lower": stats.get("wilson_lower"),
        "wilson_upper": stats.get("wilson_upper"),
        "wilson": [stats.get("wilson_lower"), stats.get("wilson_upper")],
        "rank_score": row.get("rank_score"),
        # 纯模拟主键（未受真实先验影响）——排序用 rank_score，诊断/复核看这两个
        "sim_rank_score": row.get("sim_rank_score", stats.get("sim_rank_score")),
        "speed_margin": stats.get("speed_margin"),
        "speed_risk": stats.get("speed_risk"),
        "avg_rounds": stats.get("avg_rounds"),
        "avg_alive": stats.get("avg_alive"),
        "errors": stats.get("errors"),
        "max_round_rate": stats.get("max_round_rate"),
        # R2-B1：僵局/刷分/报错的**观测字段**在行级也直接可读（原先只在 stats 里有），
        # 全部是新增键，既有字段与含义 100% 不变
        "max_round_hits": stats.get("max_round_hits"),
        "valid": stats.get("valid"),
        "unsupported_total": stats.get("unsupported_total"),
        "unsupported_unique": stats.get("unsupported_unique"),
        "runaway_runs": stats.get("runaway_runs"),
        "runaway_rate": stats.get("runaway_rate"),
        "unsupported_avg": stats.get("unsupported_avg"),
        "stability_penalty": stats.get("stability_penalty"),
        "total": stats.get("total"), "wins": stats.get("wins"),
        # REC-3-1：真实战报先验（未传 benchmarks_dir 时 match="none"、prior_delta=0.0）
        "real_feedback": dict(row.get("real_feedback") or _EMPTY_FEEDBACK),
        "prior_delta": row.get("prior_delta") or 0.0,
        # REC-1：主精灵数（交付代码里真正上阵的只数，报告直接可查）
        "main_count": len(lineup.get("mains") or ()),
        "link_count": len([item for item in (lineup.get("links") or ())
                           if (item or {}).get("kind") != "神使"]),
        "seeds": row.get("seeds"),
        "lineup": {"mains": lineup.get("mains"), "links": lineup.get("links"),
                   "hero": lineup.get("hero"), "psychic": lineup.get("psychic"),
                   "transforms": lineup.get("transforms")},
        "affix_match": _row_affix_match(row),
        "warnings": row.get("warnings") or (),
    }
    if holdout is not None:
        out["holdout"] = holdout
    return out


# ---------------------------------------------------------------- holdout / 基线

def _holdout_stats(pool, rows, seeds, affix, offset=0, max_rounds=None):
    """在 holdout 种子上独立评估一批方案 → {index: 统计}（不污染评估期累计结果）。

    M6（Round 2）：每行的阵型加成取**行级** `row["affix"]`（`_build_rows` 已按
    「候选自带 affix → 否则本次评估 affix」折算出实际生效值），只有行里没有该键时才退回
    调用方传入的全局 affix。旧实现写死全局 affix，候选自带不同档位时 holdout 会按错误
    档位重跑，与评估期口径断裂。
    """
    jobs = [{"index": offset + position, "code": row["code"],
             "affix": row["affix"] if row.get("affix") is not None else affix,
             "seeds": list(seeds), "max_rounds": max_rounds}
            for position, row in enumerate(rows)]
    replies = pool.run(jobs)
    runs = {}
    for reply in replies:
        runs[reply["index"]] = list(reply.get("runs") or ())
    out = {}
    for position, row in enumerate(rows):
        stats = eval_mod.aggregate_runs(runs.get(offset + position) or ())
        out[row["index"]] = {"wins": stats["wins"], "total": stats["total"],
                             "win_rate": stats["win_rate"],
                             "wilson_lower": stats["wilson_lower"],
                             "wilson_upper": stats["wilson_upper"],
                             "avg_rounds": stats["avg_rounds"], "errors": stats["errors"],
                             "rank_score": stats["rank_score"]}
    return out


def _row_win_rate(row):
    """行 → 胜率（内部行把胜率放在 stats 里；公开行也有同名键，两种形态都能读）。"""
    value = row.get("win_rate")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    stats = row.get("stats") or {}
    return float(stats.get("win_rate") or 0.0)


def _mean_of(rows, key):
    values = [row.get(key) for row in rows if isinstance(row.get(key), (int, float))]
    return (sum(values) / float(len(values))) if values else 0.0


def _tie_diagnostics(public_top):
    """Wilson 并列诊断 → {"rows": {序号: bool}, "top_tie_count": int}。

    2026-12-03（B-3）：Top-1 与某个候选的 **Wilson 区间重叠**、且 **rank_score 差 < 1e-6**
    时视为「统计上不可区分」。这种候选取胜只靠后面的次级键（先手/存活/字典序），
    报告必须标出来，不能让用户以为 Top-1 真的更强。

    `rows` 的键是 0 基序号（Top-1 自己也算：存在其他并列项时 Top-1 的 tied_with_top 为真）。
    """
    rows, top_tie_count = {}, 0
    if not public_top:
        return {"rows": rows, "top_tie_count": 0}
    head = public_top[0]
    head_stats = (head.get("stats") or {})
    head_lower = head.get("wilson_lower", head_stats.get("wilson_lower"))
    head_upper = head.get("wilson_upper", head_stats.get("wilson_upper"))
    head_score = head.get("rank_score", head_stats.get("rank_score"))

    def _num(value):
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    h_low, h_up, h_score = _num(head_lower), _num(head_upper), _num(head_score)
    for index, item in enumerate(public_top):
        stats = item.get("stats") or {}
        low = _num(item.get("wilson_lower", stats.get("wilson_lower")))
        up = _num(item.get("wilson_upper", stats.get("wilson_upper")))
        score = _num(item.get("rank_score", stats.get("rank_score")))
        tied = False
        if index > 0 and None not in (h_low, h_up, low, up):
            overlap = (low <= h_up) and (h_low <= up)
            same_score = (h_score is not None and score is not None
                          and abs(score - h_score) < 1e-6)
            tied = bool(overlap and same_score)
        if tied:
            top_tie_count += 1
            rows[index] = True
            rows[0] = True
    for index in list(rows):
        if rows[index]:
            rows[index] = True
    return {"rows": rows, "top_tie_count": top_tie_count}


def _no_discrimination_warning(public_top):
    """Top 候选几乎全是满胜率时的告警文案（无问题返回 None）。

    2026-12-03（B-3）：多个候选同时逼近 100% 胜率，说明**该守阵在当前模拟器下区分度有限**
    （机制未建模越多，越容易全员满分）。这不是「必胜」，必须提醒用户结合 holdout 与未建模
    告警甄别，否则会把「看不见风险」当作「研究透了」。
    """
    if len(public_top) < 2:
        return None
    rates = []
    for item in public_top:
        stats = item.get("stats") or {}
        value = item.get("win_rate", stats.get("win_rate"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            rates.append(float(value))
    if len(rates) < 2 or any(rate < 0.95 for rate in rates[:2]):
        return None
    return ("当前模拟器下 Top %d 候选胜率均 >= 95%%（最高 %.0f%%），该守阵区分度有限："
            "已按先手稳定性与最低存活人数二次排序，请结合 holdout 与未建模告警甄别，"
            "不要把「模拟满分」当作必胜" % (len(public_top), 100.0 * max(rates)))


def _holdout_block(pool, displayed, rows, params, affix, holdout_seed_list,
                   template_quota=TEMPLATE_ELITE_QUOTA, fine_index=None,
                   compare_template=True, max_rounds=None):
    """独立 holdout 验证块：Top-N 方案 + 纯模板基线 Top 3 在同一独立种子集上对比。

    template_rows 只取**进过精评**的纯模板候选（fine_index），这样「纯模板 Top 3」真的是
    「纯模板粗筛 → 精评」口径选出来的，不会拿一个只有 3 种子的粗筛读数去比。

    Phase 2（P2-5）：`top_n` 加上 `len(displayed)` 上限保护——候选不足时（例如 fast 档只有
    6 套进精评）不能因为 `max(HOLDOUT_TOP_N, top)` 越界。holdout 仍然只读 `pool.run`，
    绝不写 `pool.replies`、绝不参与排序。
    """
    top_n = displayed[:min(max(HOLDOUT_TOP_N, int(params["top"] or 0)), len(displayed))]
    # R2-B3（受控对照口径修正）：纯模板基线**固定为「模板候选 Top N（与搜索无关）」**，
    # 不再用 fine_index 过滤。旧实现让基线集合随「搜索变异体占了多少精评席位」变化：
    # 搜索变体一多，排在后面的弱模板被挤出精评，基线反而只剩最强的一条（实测同一守阵、
    # 同一 holdout 种子上基线从 0.383 抬到 0.767），门禁的基准值被搜索自己改写，
    # 不是可控的 A/B。现在基线与搜索完全解耦：候选池相同 → 基线集合与读数必然相同。
    template_rows = [row for row in rows if row.get("source") != "search"]
    baseline_rows = template_rows[:max(1, int(template_quota or 1))]
    stats = _holdout_stats(pool, top_n, holdout_seed_list, affix, offset=0,
                           max_rounds=max_rounds)
    # 纯模板基线 Top 3 常常同时就在 Top-N 里：直接复用上面已算好的统计，只对真正缺失的候选补跑。
    baseline_stats = {}
    missing = []
    for row in baseline_rows:
        if row["index"] in stats:
            baseline_stats[row["index"]] = stats[row["index"]]
        else:
            missing.append(row)
    if missing:
        baseline_stats.update(_holdout_stats(pool, missing, holdout_seed_list, affix,
                                             offset=10000, max_rounds=max_rounds))
    top3 = [stats.get(row["index"]) or {} for row in top_n[:3]]
    top10 = [stats.get(row["index"]) or {} for row in top_n[:10]]
    baseline_top3 = [baseline_stats.get(row["index"]) or {} for row in baseline_rows[:3]]
    top3_rate = _mean_of(top3, "win_rate")
    top3_lower = _mean_of(top3, "wilson_lower")
    top10_rate = _mean_of(top10, "win_rate")
    # R2-B1 观测（只加不减）：排序损失 = 终选集合里 holdout 最好的 3 套均值 − 实际 Top 3 均值；
    # 校准落差 = Top1 的精评胜率 → holdout 胜率。两个数都只读已有统计，不改排序、不改门禁。
    holdout_rates = sorted([float((stats.get(row["index"]) or {}).get("win_rate") or 0.0)
                            for row in displayed
                            if (stats.get(row["index"]) or {}).get("win_rate") is not None],
                           reverse=True)
    best3_rate = (sum(holdout_rates[:3]) / float(len(holdout_rates[:3]))
                  if holdout_rates else None)
    top1_row = displayed[0] if displayed else None
    top1_holdout = ((stats.get(top1_row["index"]) or {}).get("win_rate")
                    if top1_row is not None else None)
    top1_fine = _row_win_rate(top1_row) if top1_row is not None else None
    baseline_rate = _mean_of(baseline_top3, "win_rate") if compare_template else None
    baseline_lower = _mean_of(baseline_top3, "wilson_lower") if compare_template else None
    delta = (top3_rate - baseline_rate) if baseline_rate is not None else None
    block = {
        "seeds": list(holdout_seed_list),
        "seed_count": len(holdout_seed_list),
        "seed_range": _seed_range_text(holdout_seed_list),
        "top3_avg_win_rate": top3_rate,
        "top3_avg_wilson_lower": top3_lower,
        "top10_avg_win_rate": top10_rate,
        # R2-B1：排序损失与校准落差（只作观测，不参与门禁与排序）
        "best3_holdout_avg_win_rate": best3_rate,
        "ordering_loss": (None if best3_rate is None
                          else (best3_rate - top3_rate)),
        "top1_holdout_win_rate": top1_holdout,
        "top1_fine_win_rate": top1_fine,
        "top1_calibration_gap": (None if top1_holdout is None or top1_fine is None
                                 else (top1_fine - top1_holdout)),
        "top_rows": len(top_n),
        "stats": stats,
        "baseline_stats": baseline_stats,
        "template_baseline": None,
        "delta_top3_vs_template": delta,
    }
    if compare_template:
        block["template_baseline"] = {
            "labels": [row["label"] for row in baseline_rows[:3]],
            "codes": [row["code"] for row in baseline_rows[:3]],
            "top3_avg_win_rate": baseline_rate,
            "top3_avg_wilson_lower": baseline_lower,
            "note": "纯模板基线 Top 3：只按模板候选内部排名选（不看搜索结果），"
                    "与模板 + 局部搜索的 Top 3 在同一独立 holdout 种子集上对比",
        }
        block["gate_ok"] = bool(delta is not None and delta >= -1e-9)
        block["gate_rule"] = "局部搜索 Top 3 平均 holdout 胜率 ≥ 纯模板基线 Top 3"
    return block


def compare_search_vs_template(displayed, rows, stats, baseline_stats,
                               template_quota=TEMPLATE_ELITE_QUOTA):
    """独立函数：用已有统计对比「模板 + 搜索 Top 3」与「纯模板 Top 3」（holdout 或任意既定种子集）。

    displayed 是按统一 rank_score 排好序的最终展示行；rows 是全部已评估行（含模板与搜索候选）。
    返回 {search_top3_avg_win_rate, template_top3_avg_win_rate, delta, gate_ok}。
    """
    top_n = list(displayed)[:HOLDOUT_TOP_N]
    template_rows = [row for row in rows if row["source"] != "search"]
    baseline_rows = template_rows[:max(1, int(template_quota or 1))]
    top3 = [stats.get(row["index"]) or {} for row in top_n[:3]]
    base3 = [baseline_stats.get(row["index"]) or {} for row in baseline_rows[:3]]
    top_rate = _mean_of(top3, "win_rate")
    base_rate = _mean_of(base3, "win_rate")
    return {"search_top3_avg_win_rate": top_rate, "template_top3_avg_win_rate": base_rate,
            "delta": top_rate - base_rate, "gate_ok": bool(top_rate - base_rate >= -1e-9),
            "search_top3_labels": [row["label"] for row in top_n[:3]],
            "template_top3_labels": [row["label"] for row in baseline_rows[:3]]}


def _holdout_rows_public(displayed, stats):
    """holdout 逐项明细（只列被评估的方案，Top 顺序）。"""
    out = []
    for row in displayed:
        item = stats.get(row["index"])
        if item is None:
            continue
        out.append({"rank": row.get("rank"), "label": row.get("label"),
                    "source": row.get("source"), "code": row.get("code"),
                    "win_rate": item["win_rate"], "wilson_lower": item["wilson_lower"],
                    "wilson_upper": item["wilson_upper"], "wins": item["wins"],
                    "total": item["total"], "errors": item["errors"]})
    return out


def _public_holdout(block):
    """holdout 块 → JSON 报告用的公开结构（去掉内部 index 键的 stats）。"""
    if not block:
        return None
    out = dict(block)
    out.pop("stats", None)
    out.pop("baseline_stats", None)
    return out


# ---------------------------------------------------------------- 人工基线

def _load_baselines(codes=None, path=None):
    """人工基线阵型代码：命令行列表 + 文件（每行一个 AQ…LEGEND，或 JSON 数组/对象）。"""
    warnings = []
    try:
        items, _errors = cand_mod.load_template_codes(path, codes or (), warnings)
    except ValueError as exc:
        raise ValueError("人工基线阵型代码读取失败：%s" % exc)
    return items, warnings


def _baseline_affix_of(code):
    """基线码自身解码出的阵型加成 `a`；解不开时返回 None（调用方回落到统一档位）。"""
    try:
        return int(decode_formation(code).get("a") or 0)
    except Exception:                                  # noqa: BLE001 - 解不开就走统一档位
        return None


def _baseline_block(pool, context, displayed, params, affix, scene_name,
                    seeds, codes, comparable_tolerance=COMPARABLE_TOLERANCE,
                    max_rounds=None, top_stats=None, comparison_source="same_seeds",
                    mode=None, bans=None, baseline_affix=BASELINE_AFFIX_PRESERVE):
    """人工基线对照：与推荐 Top 10 **严格在同一套种子集**上逐套比较。

    - 每套基线先按 Phase 1 的模板口径**合法化**（皮肤归本体、按背包修复英雄技/通灵技、
      去掉非法关联），修不好就如实记 error，不伪造数据；
    - **种子集一致性（Phase 2 复审修复）**：基线的胜率跑在 seeds 上，推荐 Top 10 的胜率必须取
      同一套种子集上的统计，而不是搜索期（粗筛+精评+定序）的 row["win_rate"]：
      - 开启 holdout 时由调用方传入 holdout_report["stats"]（comparison_source="holdout"）；
      - 未开 holdout 时传同一套「搜索期精评种子」上的统计（comparison_source="same_seeds"）；
      - 两者都没传时，这里就地按同一套 seeds 给 Top 10 补跑一次（绝不再用搜索期胜率）。
    - 比较口径：胜率差在 comparable_tolerance（默认 0.05）以内视为「强度相近」；
    - 汇总两项门禁指标：Top 10 里相对 3 套基线均值/中位数相近或更优的方案数、
      以及 3 套基线中被 Top 10 追平或超越的套数。
    """
    template_codes = [code for code in codes if code]
    legal = []
    with eval_mod.memoized_registry():
        _info, by_base, base_of, _bases = cand_mod.roster_maps(context["src"], context["roster"])
        power_of = cand_mod._owned_power_of(by_base, base_of)
        for position, code in enumerate(template_codes, 1):
            label = "人工基线 %d" % position
            # REC-3-4：默认**保留每套基线码自身的 a 档位**（评的就是用户实战那套）；
            # 只有显式选 match-opponent 时才统一改写成本次评估的 affix（旧行为，用于对照实验）。
            requested_affix = _baseline_affix_of(code)
            if baseline_affix == BASELINE_AFFIX_MATCH or requested_affix is None:
                evaluated_affix = affix
            else:
                evaluated_affix = requested_affix
            built = _legalize_code(context, code, label, base_of=base_of,
                                   mode=mode, bans=bans, power_of=power_of,
                                   affix=evaluated_affix)
            if built.get("error"):
                legal.append({"label": label, "requested_code": code,
                              "requested_affix": requested_affix,
                              "evaluated_affix": evaluated_affix,
                              "error": built["error"]})
                continue
            legal.append({"label": label, "requested_code": code,
                          "code": built["code"], "lineup": built["lineup"],
                          "requested_affix": requested_affix,
                          "evaluated_affix": evaluated_affix})
    stats = {}
    jobs = []
    for position, item in enumerate(legal):
        if item.get("error"):
            continue
        jobs.append({"index": 20000 + position, "code": item["code"],
                     "affix": item.get("evaluated_affix", affix),
                     "seeds": list(seeds), "max_rounds": max_rounds})
    replies = pool.run(jobs) if jobs else []
    runs = dict((reply["index"], list(reply.get("runs") or ())) for reply in replies)
    for position, item in enumerate(legal):
        if item.get("error"):
            continue
        item_stats = eval_mod.aggregate_runs(runs.get(20000 + position) or ())
        stats[position] = item_stats
    top10 = list(displayed)[:10]
    if top_stats is None:
        # 调用方没给「同一套种子集」的统计时，就地用同一套 seeds 给 Top 10 补跑一次，
        # 绝不再拿搜索期胜率去比（那会把搜索期种子与验证期种子混用）。
        top_stats = _holdout_stats(pool, top10, seeds, affix, offset=30000,
                                   max_rounds=max_rounds)
    top10_rates = [float((top_stats.get(row["index"]) or {}).get("win_rate") or 0.0)
                   for row in top10]
    baseline_rates = [float(stats[position]["win_rate"]) for position in sorted(stats)]
    mean_rate = (sum(baseline_rates) / len(baseline_rates)) if baseline_rates else 0.0
    median_rate = statistics.median(baseline_rates) if baseline_rates else 0.0
    comparisons = []
    matched = 0
    for position, item in enumerate(legal):
        if item.get("error"):
            comparisons.append({"label": item["label"], "code": item["requested_code"],
                                "error": item["error"]})
            continue
        item_stats = stats.get(position) or {}
        better = [row for row in top10
                  if float((top_stats.get(row["index"]) or {}).get("win_rate") or 0.0)
                  >= float(item_stats.get("win_rate") or 0.0) - comparable_tolerance]
        if better:
            matched += 1
        comparisons.append({
            "label": item["label"], "requested_code": item["requested_code"],
            "code": item["code"], "win_rate": item_stats.get("win_rate"),
            # REC-3-4：基线口径可自查——请求档位、实际评估档位、是否被改写
            "requested_affix": item.get("requested_affix"),
            "evaluated_affix": item.get("evaluated_affix"),
            "affix_matched": bool(item.get("requested_affix") is not None
                                  and item.get("requested_affix") == item.get("evaluated_affix")),
            "wilson_lower": item_stats.get("wilson_lower"),
            "wilson_upper": item_stats.get("wilson_upper"),
            "rank_score": item_stats.get("rank_score"),
            "errors": item_stats.get("errors"), "total": item_stats.get("total"),
            "wins": item_stats.get("wins"),
            "matched_by_top10": bool(better),
            "top10_similar_or_better": len(better),
            "closest_top10": ({"rank": better[0].get("rank"), "label": better[0].get("label"),
                               "win_rate": float((top_stats.get(better[0]["index"])
                                                  or {}).get("win_rate") or 0.0)}
                              if better else None)})
    similar_to_mean = sum(1 for rate in top10_rates if rate >= mean_rate - comparable_tolerance)
    similar_to_median = sum(1 for rate in top10_rates
                            if rate >= median_rate - comparable_tolerance)
    total_count = len(legal)
    gate_need = min(2, total_count) if total_count else 2
    return {
        "seeds": list(seeds), "seed_count": len(seeds),
        "seed_range": _seed_range_text(seeds),
        "comparison_source": comparison_source,
        "comparison_seeds": list(seeds),
        "comparison_seed_count": len(seeds),
        "comparison_note": ("人工基线与推荐 Top 10 都在同一套独立 holdout 种子上评估"
                            if comparison_source == "holdout"
                            else "人工基线与推荐 Top 10 都在同一套搜索期精评种子上评估"
                                 "（未开 holdout；该口径不是独立验证）"),
        "top10_rates": top10_rates,
        "top10_stats": dict((row["index"], top_stats.get(row["index"]) or {})
                            for row in top10),
        "comparable_tolerance": comparable_tolerance,
        # REC-3-4：基线阵型加成口径（preserve 默认 / match-opponent 对照实验）
        "baseline_affix": baseline_affix,
        "affix_matched": sum(1 for item in (legal or ())
                             if not item.get("error")
                             and item.get("requested_affix") is not None
                             and item.get("requested_affix") == item.get("evaluated_affix")),
        "top10_size": len(top10),
        "baseline_win_rate_mean": mean_rate,
        "baseline_win_rate_median": median_rate,
        "baselines_matched_by_top10": matched,
        "matched_by_top10": [item["label"] for item in comparisons
                             if item.get("matched_by_top10")],
        "top10_similar_or_better_vs_mean": similar_to_mean,
        "top10_similar_or_better_vs_median": similar_to_median,
        "gate_need": gate_need,
        "gate_ok": bool(matched >= gate_need),
        "gate_rule": "至少 2 套人工基线被推荐 Top 10 追平或超越"
                     "（Top 10 中相对基线均值/中位数强度相近或更优的方案数另行给出）",
        "rows": comparisons, "stats": stats,
    }


def _legalize_code(context, code, label, base_of=None, mode=None, bans=None, power_of=None,
                   affix=None):
    """单套阵型代码 → 合法候选（结构化还原 + validate_lineup 修复；失败返回 error 字符串）。

    **不走 generate_candidates 的模板路径**：那条路径要经过 build_slots 的背包实例认领，
    对带契约/神使的阵型会重排关联（实测会丢掉一个主精灵），等于悄悄改弱人工基线。
    这里直接把阵型代码还原成阵容结构（lineup_of_code），再交给同一个 validate_lineup 门禁
    （皮肤归本体 → 合法性校验 → 必要时逐项修复），基线强度与用户手配的一致。
    """
    try:
        decoded = decode_formation(code)
    except Exception as exc:                           # noqa: BLE001 - 基线失败要如实记录
        return {"error": "%s 无法解析：%s：%s" % (label, type(exc).__name__, exc)}
    if base_of is None:
        _info, _by_base, base_of, _bases = cand_mod.roster_maps(context["src"],
                                                               context["roster"])
    try:
        normalized = cand_mod.normalize_races(decoded, base_of)
        plan = cand_mod.lineup_of_code(normalized)
        if power_of is None:
            _info2, by_base2, base_of2, _bases2 = cand_mod.roster_maps(context["src"],
                                                                     context["roster"])
            power_of = cand_mod._owned_power_of(by_base2, base_of2)
            base_of = base_of or base_of2
        code_out, decoded_out, notes, errors, _repaired = cand_mod.validate_lineup(
            context["src"], context["roster"], plan, mode=mode, bans=bans, power_of=power_of,
            affix=affix)
    except Exception as exc:                           # noqa: BLE001
        return {"error": "%s 无法校验：%s：%s" % (label, type(exc).__name__, exc)}
    if code_out is None:
        return {"error": "%s 不合法（%s）" % (label, "；".join(str(item) for item in errors[:2])
                                            or "未知原因")}
    return {"code": code_out, "lineup": cand_mod.lineup_of_code(decoded_out),
            "notes": list(notes), "errors": list(errors)}


def _public_baselines(block):
    """人工基线块 → JSON 报告用的公开结构（去掉内部 stats）。"""
    if not block:
        return None
    out = dict(block)
    out.pop("stats", None)
    return out


# ---------------------------------------------------------------- 真实战报信任校验

def _real_benchmark_check(benchmark_dir, opponent, rows, feedback=None, force=False):
    """守阵级真实战报信任校验块（R3-3，只读；没有历史对局时不输出噪音）。

    做三件事：

    1. 统计该守阵已有的历史真实对局数与胜负（逐场明细来自
       `recommend_eval.load_defender_battles`）；
    2. 把每条历史攻阵码解析成签名，与**本次已评估候选**逐套对上，给出该阵容的模拟胜率
       （签名口径与候选生成/战报先验完全一致）；
    3. 若「实战 0 胜 N 负」的阵容在本模拟器里仍拿到 >= 80% 模拟胜率（至少 3 场），
       置 `simulator_overoptimistic_warning=True` 并写中文告警——提醒用户这个守阵上
       模拟器偏乐观，必须以真实战报为准。

    `force=True`（CLI `--benchmark-holdout`）时即使没有历史对局也返回一个
    `available=False` 的说明块；默认（force=False）直接返回 None，不往报告里塞空噪音。
    """
    uid = eval_mod._as_int((opponent or {}).get("uid"))
    if not benchmark_dir:
        if force:
            return {"available": False, "defender_uid": uid, "source": None,
                    "note": "未提供真实战报目录（--benchmark-dir / data/pvp_benchmarks）"}
        return None
    table = eval_mod.load_defender_battles(
        benchmark_dir, defender_uid=uid,
        base_of=(feedback or {}).get("base_of"))
    if table is None:
        if force:
            return {"available": False, "defender_uid": uid, "source": benchmark_dir,
                    "note": "该守阵没有可用的历史真实战报（或守阵 uid 未知）"}
        return None
    by_signature = {}
    for row in rows or ():
        signature = row.get("signature")
        if signature and signature not in by_signature:
            by_signature[signature] = row
    agg = {}
    for battle in table["battles"]:
        signature = battle.get("signature")
        if not signature:
            continue
        bucket = agg.setdefault(signature, {"real_wins": 0, "real_losses": 0,
                                            "records": []})
        bucket["real_wins" if battle.get("won") else "real_losses"] += 1
        bucket["records"].append(battle.get("record_key"))
    matched_rows = []
    optimistic = []
    for signature, bucket in agg.items():
        row = by_signature.get(signature)
        if row is None:
            continue
        stats = row.get("stats") or {}
        rate = float(stats.get("win_rate") or 0.0)
        total = int(stats.get("total") or 0)
        item = {"signature": signature,
                "label": row.get("label"), "rank": row.get("rank"),
                "source": row.get("source"),
                "real_wins": int(bucket["real_wins"]),
                "real_losses": int(bucket["real_losses"]),
                "records": list(bucket["records"]),
                "sim_win_rate": rate, "sim_total": total,
                "overoptimistic": bool(int(bucket["real_losses"]) > 0
                                       and int(bucket["real_wins"]) == 0
                                       and rate >= 0.80 and total >= 3)}
        matched_rows.append(item)
        if item["overoptimistic"]:
            optimistic.append(item)
    matched_rows.sort(key=lambda item: (-item["real_losses"], -item["sim_win_rate"]))
    warning = None
    if optimistic:
        head = optimistic[0]
        warning = ("模拟器偏乐观：该守阵上「实战 %d 胜 %d 负」的阵容在本次模拟里仍报 %.0f%% "
                   "模拟胜率（%d 场）；请以真实战报为准，不要把模拟高分当作必胜。"
                   % (head["real_wins"], head["real_losses"],
                      100.0 * head["sim_win_rate"], head["sim_total"]))
    return {"available": True, "defender_uid": uid, "source": benchmark_dir,
            "battles": len(table["battles"]),
            "real_wins": int(table["wins"]), "real_losses": int(table["losses"]),
            "matched_battles": sum(item["real_wins"] + item["real_losses"]
                                   for item in matched_rows),
            "matched_signatures": len(matched_rows),
            "rows": matched_rows[:10],
            "simulator_overoptimistic_warning": bool(optimistic),
            "warning": warning,
            "note": ("只读信任校验：真实战报不参与本次排序；模拟胜率取自本次评估结果，"
                     "同一签名逐套比对")}


# ---------------------------------------------------------------- 导出与复验

def _export_codes(rows):
    """Top-N 的 AQ…LEGEND 导出与往返校验统计。

    Phase 2（P1-4）：额外给出 `affix_in_code`（代码里的 a 字段）与 `affix_match`
    （`a == row.affix`）——评估用 6 档、导出码却是 0 档这种口径断裂必须能被报告发现。
    """
    exported = []
    for row in rows:
        code = row.get("code")
        ok = bool(row.get("roundtrip_ok")) if code else False
        if code and not ok:
            ok = cand_mod.roundtrip_ok(code)
        affix_in_code = None
        if code:
            try:
                affix_in_code = int(decode_formation(code).get("a") or 0)
            except Exception:                              # noqa: BLE001 - 解不开就是 None
                affix_in_code = None
        expected = row.get("affix")
        expected = 0 if expected is None else int(expected)
        exported.append({"rank": row.get("rank"), "label": row.get("label"),
                         "formation_code": code, "code_roundtrip_ok": ok,
                         "affix_in_code": affix_in_code,
                         "affix_evaluated": expected,
                         "affix_match": (affix_in_code is not None and affix_in_code == expected)})
    return {"count": len(exported),
            "roundtrip_ok": sum(1 for item in exported if item["code_roundtrip_ok"]),
            "affix_match": sum(1 for item in exported if item["affix_match"]),
            "items": exported}


def verify_top(rows, runner, seeds=()):
    """独立复验 Top-N：完整 lineup.pvp_input 装配 + formation_code 往返，逐场对比缓存路径。

    与评估走同一个进程池（多进程时并行复验）：每套候选在 Worker 里把两条口径各装配一遍，
    逐场比较**胜负、回合数、我方存活数、sources.defense_buff**。

    返回 {"checked", "pvp_input_ok", "code_roundtrip_ok", "outcome_match", "mismatches", "errors"}。
    """
    jobs = [{"index": row.get("index"), "label": row.get("label"), "code": row.get("code"),
             "affix": row.get("affix"), "seeds": list(seeds)} for row in rows if row.get("code")]
    report = {"checked": len(rows), "pvp_input_ok": 0, "code_roundtrip_ok": 0, "outcome_match": 0,
              "seeds": list(seeds), "affix": None, "mismatches": [], "errors": []}
    for reply in runner.run(jobs, target=eval_mod.worker_verify):
        if report["affix"] is None and reply.get("affix") is not None:
            report["affix"] = reply["affix"]
        report["code_roundtrip_ok"] += 1 if reply.get("roundtrip_ok") else 0
        report["pvp_input_ok"] += 1 if reply.get("pvp_input_ok") else 0
        if reply.get("error"):
            report["errors"].append("%s：%s" % (reply.get("label"), reply["error"]))
            continue
        if reply.get("mismatch") is None:
            report["outcome_match"] += 1
        else:
            report["mismatches"].append(dict(reply["mismatch"], label=reply.get("label")))
    total = len(rows) or 1
    report["pvp_input_ok_rate"] = float(report["pvp_input_ok"]) / total
    report["outcome_match_rate"] = float(report["outcome_match"]) / total
    report["all_ok"] = bool(report["errors"] == [] and report["mismatches"] == []
                            and report["pvp_input_ok"] == len(rows)
                            and report["code_roundtrip_ok"] == len(rows)
                            and report["outcome_match"] == len(rows))
    return report


def _empty_search_report(search_params=None):
    """没有局部搜索时的搜索块（形状与开启时一致，enabled=False）。"""
    search_params = search_params or {}
    return {"enabled": False, "rounds": 0,
            "operators": dict((op, {"generated": 0, "valid": 0, "deduped": 0, "rejected": 0,
                                    "label": search_mod.OPERATOR_LABELS.get(op, op)})
                              for op in search_mod.OPERATORS),
            "total_generated": 0, "total_valid": 0, "total_deduped": 0, "total_rejected": 0,
            "evaluated": 0, "promoted_to_top": 0, "promoted_to_top_ratio": 0.0,
            "search_seconds": 0.0, "counter_pool_summary": {}, "counter_priorities": [],
            "enemy_features": {}, "per_round": [],
            "budget": dict((search_params or {}).get("operators") or {}),
            "affix_sensitivity": {"levels": 0, "max_gap": None, "groups": [],
                                  "note": "未启用局部搜索，档位敏感度未评估"},
            "elites_per_round": int((search_params or {}).get("elites") or 0)}


def _empty_report(meta, params, cand_stats, warnings, started, workers, cache=None,
                  scene_name=None, affix=None, search_params=None,
                  mode=None, mode_rule=None, bans=None):
    """没有合法候选时的空报告：字段形状与正常报告一致，终端照常打印红线声明。"""
    return {"ok": False, "error": "没有生成任何合法候选",
            "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "scene": scene_name,
            "mode": mode,
            "mode_label": mode_rule.label if mode_rule else None,
            "mode_rule": mode_rule.to_dict() if mode_rule else None,
            "bans": arena_config.normalize_bans(bans).to_dict(),
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "redlines": list(arena_config.REDLINES),
            "params": dict(params, workers=workers, affix=affix, mode=mode,
                           search=search_params or {}),
            "meta": meta,
            "opponent": cache.summary() if cache is not None else {},
            "candidates": cand_stats,
            "search": _empty_search_report(search_params),
            # M2（Round 2）：空报告也要有 fine_selection 块，与正常报告字段对齐，
            # 下游（CLI 文本/JSON 消费方）不用再写 .get() 兜底判断是否存在。
            "fine_selection": {"all_win": 0, "all_win_total": 0, "template_quota": 0,
                               "by_rank": 0, "selected": 0, "cap": 0, "valid": 0,
                               "fine_top_k": int((params or {}).get("fine_top_k") or 0)},
            "rows": [], "top": [], "coarse_only": [],
            "evaluation": {"coarse": {}, "fine": {}, "workers": workers, "worker_processes": 0},
            "holdout": None, "baselines": None,
            # R3：空报告同样带自适应与真实战报信任字段（形状恒定，下游不必 .get 兜底）
            "real_benchmark_check": None,
            "adaptive_mode": None,
            # R2-REC-3：空报告也带区分度字段（形状恒定，下游不必 .get 兜底）
            "no_discrimination": False,
            "discrimination_summary": discrimination_summary([]),
            "export": {"count": 0, "roundtrip_ok": 0, "items": []},
            "verify": None, "disclaimers": list(DISCLAIMERS),
            "warnings": warnings + list(cand_stats.get("warnings") or ()),
            "timings": {"candidates": round((cand_stats.get("seconds") or 0.0), 3),
                        "total": round(time.perf_counter() - started, 3)}}


# ---------------------------------------------------------------- 终端输出

DIVIDER = "=" * 78


def format_report(report, top=None):
    """报告 → 终端文本（含守阵摘要、候选/搜索统计、耗时、Top-N 表、holdout 与基线对照、两条红线）。"""
    lines = [DIVIDER, "攻阵推荐（模拟参考）", DIVIDER]
    opponent_meta = report.get("meta") or {}
    mode_label = report.get("mode_label") or "未指定模式（按场景）"
    ban_text = _bans_text(report.get("bans") or {})
    lines.append("模式：%s  禁选：%s" % (mode_label, ban_text))
    if report.get("wilson_reference_only"):
        lines.append("口径：Wilson 95% 胜率区间 + 相对排序（参考口径，不是真实胜率承诺）")
    opponent = report.get("opponent") or {}
    scene = report.get("scene")
    buff_text = _defense_buff_text(opponent.get("defense_buff"),
                                   opponent.get("defense_buff_name"), opponent.get("uid"))
    lines.append("守阵：%s（uid %s）  场景：%s  防御之力：%s"
                 % (opponent.get("name") or opponent_meta.get("name") or "?",
                    opponent.get("uid") or opponent_meta.get("uid"), scene, buff_text))
    lines.append("守阵来源：%s  %s" % (opponent_meta.get("task_name") or opponent_meta.get("kind") or "-",
                                     ("名次 %s" % opponent_meta["rank"])
                                     if opponent_meta.get("rank") is not None else "无名次"))
    lines.append("守阵单位 %d 只；敌方阵型加成 %s；我方阵型加成 %s"
                 % (opponent.get("unit_count") or 0, opponent.get("affix"),
                    (report.get("params") or {}).get("affix")))
    candidates = report.get("candidates") or {}
    lines.append("候选：%d 套（本人模板 %d / 守阵迁移 %d；去重 %d、跳过 %d、替换 %d）"
                 % (candidates.get("count") or 0, candidates.get("source_a") or 0,
                    candidates.get("source_b") or 0, candidates.get("deduped") or 0,
                    candidates.get("skipped") or 0, candidates.get("substitutions") or 0))
    if candidates.get("skipped_reasons"):
        reasons = sorted((candidates.get("skipped_reasons") or {}).items(),
                         key=lambda item: -item[1])[:4]
        lines.append("  跳过原因：" + "；".join("%s×%d" % (key, value) for key, value in reasons))
    search = report.get("search") or {}
    if search.get("enabled"):
        # R3-2：轮数取**实际跑的轮数**（adaptive_budget 可能把 fast 提到 2 轮），
        # 配额取**实际生效的预算**（`adaptive_budget`，无覆写时等同基础预算），
        # 否则终端会显示 1 轮 / 换人 2，与真实执行的 2 轮 / 换人 4 不一致。
        effective_budget = (search.get("adaptive_budget") or search.get("budget") or {})
        effective_rounds = (search.get("rounds_run")
                            if search.get("rounds_run") is not None
                            else search.get("rounds"))
        lines.append("局部搜索：%d 轮（每轮精英 %s、算子配额 %s）  耗时 %.1f s"
                     % (effective_rounds or 0, search.get("elites_per_round") or "-",
                        _budget_text(effective_budget),
                        search.get("search_seconds") or 0.0))
        # R3-2：难度自适应模式的读数（判定证据 + 实际配额覆写 + 实际跑的轮数）
        mode_now = search.get("adaptive_mode")
        if mode_now:
            evidence = search.get("adaptive_evidence") or {}
            label = {"hard": "hard 高难定向破阵", "normal": "normal 标准配额",
                     "saturated": "saturated 饱和精简"}.get(mode_now, mode_now)
            lines.append("  自适应模式：%s（粗筛最高胜率 %.0f%%、全胜候选 %s；实际轮数 %s；"
                         "配额覆写 %s）"
                         % (label, 100.0 * float(evidence.get("best_win_rate") or 0.0),
                            evidence.get("coarse_all_win"),
                            search.get("rounds_run") if search.get("rounds_run") is not None
                            else search.get("rounds"),
                            _budget_text(search.get("adaptive_overrides") or {}) or "无"))
        guidance = search.get("real_guidance") or {}
        if guidance:
            losses = sorted([item for item in guidance.values() if item.get("guided")],
                            key=lambda item: -int(item.get("real_losses") or 0))
            wins = [item for item in guidance.values()
                    if item.get("real_wins") and not item.get("real_losses")]
            lines.append("  真实战报引导：命中 %d 套（实战胜阵 %d / 实战败阵 %d）"
                         % (len(guidance), len(wins), len(losses)))
        operators = search.get("operators") or {}
        for key in search_mod.OPERATORS:
            stats = operators.get(key) or {}
            if not stats.get("generated"):
                continue
            lines.append("  %s：生成 %d、合法 %d、去重跳过 %d、拒绝 %d"
                         % (stats.get("label") or key, stats.get("generated") or 0,
                            stats.get("valid") or 0, stats.get("deduped") or 0,
                            stats.get("rejected") or 0))
        lines.append("  合计：生成 %d、合法 %d、去重 %d、拒绝 %d；进入最终 Top-%d 的新方案 %d 套（%.0f%%）"
                     % (search.get("total_generated") or 0, search.get("total_valid") or 0,
                        search.get("total_deduped") or 0, search.get("total_rejected") or 0,
                        len(report.get("top") or ()), search.get("promoted_to_top") or 0,
                        100.0 * (search.get("promoted_to_top_ratio") or 0.0)))
        pool_summary = search.get("counter_pool_summary") or {}
        if pool_summary.get("tags"):
            lines.append("  对策池：%s（共 %s 只本体）"
                         % ("、".join("%s %d" % (search_mod.COUNTER_TAG_NAMES.get(tag, tag), count)
                                     for tag, count in sorted(pool_summary["tags"].items())),
                            pool_summary.get("units")))
        enemy = search.get("enemy_features") or {}
        if enemy.get("row_threat"):
            lines.append("  守阵横排战力（slot %% 3）：%s  优先对策：%s"
                         % ("、".join("排%d=%s" % (int(row) + 1, _fmt(value, "%.0f"))
                                     for row, value in sorted(enemy["row_threat"].items())),
                            "、".join(search_mod.COUNTER_TAG_NAMES.get(tag, tag)
                                     for tag in (search.get("counter_priorities") or ()))))
    else:
        lines.append("局部搜索：关闭（纯模板库基线，便于 A/B 对比）")
    evaluation = report.get("evaluation") or {}
    coarse = evaluation.get("coarse") or {}
    fine = evaluation.get("fine") or {}
    if coarse:
        max_rounds = (report.get("params") or {}).get("max_rounds")
        lines.append("粗筛：%s 套 × %d 种子（%.1f s）  精评：Top %s 套 × %d 种子（%.1f s）%s"
                     % (coarse.get("candidates"), len(coarse.get("seeds") or ()),
                        coarse.get("seconds") or 0.0, fine.get("top_k") or 0,
                        len(fine.get("two_stage_seeds") or ()), fine.get("seconds") or 0.0,
                        ("  回合上限 %d（快筛口径）" % max_rounds) if max_rounds else ""))
        # R2-REC-1：分块粗筛早停的读数（评估/跳过/门槛/进程池只建一次）
        if coarse.get("early_stop"):
            lines.append("粗筛早停：%s（评估 %s/%s 套、跳过 %s 套、全胜且干净 %s 套 / 门槛 %s，"
                         "块大小 %s）"
                         % ("已触发" if coarse.get("early_stop_triggered") else "未触发",
                            coarse.get("evaluated"), coarse.get("candidates"),
                            coarse.get("skipped"), coarse.get("all_win"),
                            coarse.get("stop_threshold"), coarse.get("chunk_size")))
        # R2-REC-2：高价值新核心注入的读数（注入了哪些本体、从哪套派生）
        meta_core = candidates.get("meta_core") or {}
        if meta_core.get("injected"):
            lines.append("高价值新核心注入：%d 套（本体 %s；守阵库 %s 条里高频出场）"
                         % (int(meta_core.get("injected") or 0),
                            "、".join(str(race) for race in
                                      (meta_core.get("base_races") or ())),
                            meta_core.get("total_defends") or 0))
        lines.append("总耗时 %.1f s（候选生成 %.1f s、局部搜索 %.1f s、导出 %.1f s%s）  "
                     "workers=%s（%s 个进程，资源加载各 1 次、敌方装配各 1 次；进程池建 %s 次）"
                     % ((report.get("timings") or {}).get("total") or 0.0,
                        (report.get("timings") or {}).get("candidates") or 0.0,
                        (report.get("timings") or {}).get("search") or 0.0,
                        (report.get("timings") or {}).get("export") or 0.0,
                        ("、复验 %.1f s" % ((report.get("timings") or {}).get("verify") or 0.0))
                        if (report.get("timings") or {}).get("verify") is not None else "",
                        (report.get("params") or {}).get("workers"),
                        evaluation.get("worker_processes") or 1,
                        evaluation.get("pool_builds")))
    elif report.get("error"):
        lines.append("结果：%s" % report["error"])
        lines.append("总耗时 %.1f s  workers=%s"
                     % ((report.get("timings") or {}).get("total") or 0.0,
                        (report.get("params") or {}).get("workers")))
    lines.append("")
    rows = report.get("top") or []
    if top is not None:
        rows = rows[:int(top)]
    # R2-REC-3：区分度有限时**在榜单表头前**醒目提示（CLI 用户最容易只看这一屏）
    if report.get("no_discrimination"):
        lines.append("⚠ 区分度有限（Top 候选胜率饱和，建议结合真实战报反馈与先手余量选择）")
        summary = report.get("discrimination_summary") or {}
        if summary.get("top_k"):
            lines.append("  Top %d 套里 %d 套模拟胜率 >= %.0f%%（极差 %.1f 个百分点，判别力 %s）"
                         % (summary.get("top_k"), summary.get("saturated_count") or 0,
                            100.0 * (summary.get("saturated_rate") or 0.0),
                            100.0 * (summary.get("win_rate_spread") or 0.0),
                            summary.get("confidence") or "low"))
    if not rows:
        lines.append("（没有可展示的推荐结果）")
    else:
        lines.append("%-3s %-30s %6s %-20s %7s %6s %5s %4s %s"
                     % ("#", "来源", "胜率", "Wilson 95% 区间", "rank分", "回合", "存活", "错",
                        "阵型代码"))
        for row in rows:
            lines.append("%-3s %-30s %6s %-20s %7s %6s %5s %4s %s"
                         % (row.get("rank"), _short(_row_source_text(row), 30),
                            "%.0f%%" % (100.0 * (row.get("win_rate") or 0.0)),
                            "[%.3f, %.3f]" % (row.get("wilson_lower") or 0.0,
                                              row.get("wilson_upper") or 0.0),
                            "%.3f" % (row.get("rank_score") or 0.0),
                            _fmt(row.get("avg_rounds"), "%.1f"),
                            _fmt(row.get("avg_alive"), "%.1f"),
                            row.get("errors") or 0,
                            row.get("formation_code") or ""))
            # R2-REC-3：先手余量（含 borderline 提示）与真实战报反馈，逐行可读
            extra = _row_extra_text(row)
            if extra:
                lines.append("    " + extra)
            note = _row_penalty_text(row)
            if note:
                lines.append("    " + note)
    holdout = report.get("holdout")
    if holdout:
        lines.append("")
        lines.append("独立验证（防过拟合）：holdout 种子 %s，评估 Top %d"
                     % (holdout.get("seed_range") or "-", holdout.get("top_rows") or 0))
        lines.append("  Top3 平均胜率 %.1f%%（Wilson 下界均值 %.3f）；Top10 平均胜率 %.1f%%"
                     % (100.0 * (holdout.get("top3_avg_win_rate") or 0.0),
                        holdout.get("top3_avg_wilson_lower") or 0.0,
                        100.0 * (holdout.get("top10_avg_win_rate") or 0.0)))
        # R2-B1：排序损失与校准落差（Top1 精评 vs holdout）一并展示，避免只看 Top3 均值
        best3 = holdout.get("best3_holdout_avg_win_rate")
        if best3 is not None:
            lines.append("  排序损失（终选 6 套里 holdout 最好的 3 套 %.1f%% − 实际 Top3 %.1f%%）"
                         "= %+.1f 个百分点"
                         % (100.0 * best3,
                            100.0 * (holdout.get("top3_avg_win_rate") or 0.0),
                            100.0 * (best3 - (holdout.get("top3_avg_win_rate") or 0.0))))
        drift = holdout.get("top1_calibration_gap")
        if drift is not None:
            lines.append("  校准落差（Top1 精评 %.1f%% → holdout %.1f%%）= %+.1f 个百分点"
                         % (100.0 * (holdout.get("top1_fine_win_rate") or 0.0),
                            100.0 * (holdout.get("top1_holdout_win_rate") or 0.0),
                            100.0 * drift))
        template = holdout.get("template_baseline")
        if template:
            lines.append("  纯模板基线 Top3 平均胜率 %.1f%%（Wilson 下界均值 %.3f）；"
                         "差值 %+.1f 个百分点 → 门禁 %s"
                         % (100.0 * (template.get("top3_avg_win_rate") or 0.0),
                            template.get("top3_avg_wilson_lower") or 0.0,
                            100.0 * (holdout.get("delta_top3_vs_template") or 0.0),
                            "通过" if holdout.get("gate_ok") else "未通过"))
    baselines = report.get("baselines")
    if baselines:
        lines.append("")
        lines.append("人工基线对照：%d 套，对比种子 %s（%s；容差 %.2f 视为强度相近）"
                     % (len(baselines.get("rows") or ()), baselines.get("seed_range") or "-",
                        "独立 holdout 种子，与推荐 Top10 同批"
                        if baselines.get("comparison_source") == "holdout"
                        else "与推荐 Top10 同批精评种子（未开 holdout）",
                        baselines.get("comparable_tolerance") or 0.0))
        for item in baselines.get("rows") or ():
            if item.get("error"):
                lines.append("  %s：%s" % (item.get("label"), item.get("error")))
                continue
            affix_text = ""
            if item.get("requested_affix") is not None:
                affix_text = ("  档位 %s→%s（%s）"
                              % (item.get("requested_affix"), item.get("evaluated_affix"),
                                 "与原码一致" if item.get("affix_matched") else "已按守阵改写"))
            lines.append("  %s：胜率 %.1f%%（Wilson %.3f–%.3f）  被 Top10 追平/超越 %s，"
                         "相近或更优 %d 套%s"
                         % (item.get("label"), 100.0 * (item.get("win_rate") or 0.0),
                            item.get("wilson_lower") or 0.0, item.get("wilson_upper") or 0.0,
                            "是" if item.get("matched_by_top10") else "否",
                            item.get("top10_similar_or_better") or 0, affix_text))
        lines.append("  汇总：Top10 中相对基线均值（%.1f%%）相近或更优 %d 套、相对中位数（%.1f%%）"
                     "%d 套；%d/%d 套基线被 Top10 追平或超越 → 门禁 %s"
                     % (100.0 * (baselines.get("baseline_win_rate_mean") or 0.0),
                        baselines.get("top10_similar_or_better_vs_mean") or 0,
                        100.0 * (baselines.get("baseline_win_rate_median") or 0.0),
                        baselines.get("top10_similar_or_better_vs_median") or 0,
                        baselines.get("baselines_matched_by_top10") or 0,
                        len(baselines.get("rows") or ()),
                        "通过" if baselines.get("gate_ok") else "未通过"))
    verify = report.get("verify")
    if verify:
        lines.append("")
        lines.append("复验：pvp_input 合法 %d/%d、阵型代码往返 %d/%d、逐场一致 %d/%d%s"
                     % (verify.get("pvp_input_ok"), verify.get("checked"),
                        verify.get("code_roundtrip_ok"), verify.get("checked"),
                        verify.get("outcome_match"), verify.get("checked"),
                        "（全部通过）" if verify.get("all_ok") else "（有失败，详见 JSON 报告）"))
    # R3-3：守阵级真实战报信任校验块（没有同守阵历史战报时整块不输出，零噪音）
    benchmark = report.get("real_benchmark_check")
    if benchmark:
        lines.append("")
        if not benchmark.get("available"):
            lines.append("真实战报信任校验：%s" % (benchmark.get("note") or "无可用历史对局"))
        else:
            lines.append("真实战报信任校验（守阵 %s）：历史 %d 场（%d 胜 %d 负），"
                         "本次候选命中 %d 套 / %d 场"
                         % (benchmark.get("defender_uid"), benchmark.get("battles"),
                            benchmark.get("real_wins"), benchmark.get("real_losses"),
                            benchmark.get("matched_signatures"),
                            benchmark.get("matched_battles")))
            for item in benchmark.get("rows") or ():
                lines.append("  · %s：实战 %d 胜 %d 负 → 模拟胜率 %.0f%%（%d 场）%s"
                             % (item.get("label") or item.get("signature"),
                                item.get("real_wins"), item.get("real_losses"),
                                100.0 * float(item.get("sim_win_rate") or 0.0),
                                item.get("sim_total") or 0,
                                "  ⚠ 偏乐观" if item.get("overoptimistic") else ""))
            if benchmark.get("simulator_overoptimistic_warning"):
                lines.append("  ⚠ 模拟器偏乐观：该守阵上「实战败阵」的阵容在本次模拟里仍报高分，"
                             "请以真实战报为准")
    lines.append("")
    for warning in report.get("warnings") or ():
        lines.append("提示：" + str(warning))
    if report.get("warnings"):
        lines.append("")
    lines.append(DIVIDER)
    for text in report.get("disclaimers") or DISCLAIMERS:
        lines.append("声明：" + text)
    lines.append(DIVIDER)
    return "\n".join(lines)


def _row_source_text(row):
    """行 → 终端「来源」列：模板/守阵迁移保留原标签，搜索方案加上算子与父代。"""
    if row.get("source") == "search":
        return "搜索·%s（%s）" % (search_mod.OPERATOR_LABELS.get(row.get("operator"),
                                                               row.get("operator") or "变异"),
                                 row.get("label") or "")
    return row.get("label") or ""


def _row_extra_text(row):
    """行 → 「先手余量 + 真实战报反馈」一行文本（R2-REC-3；没有信息时返回空串）。

    - **先手余量**：`speed_margin`（我方 − 敌方全队速度，开战口径）+ 风险档（安全 / 临界 /
      后手）。`borderline` 明确写成「临界（borderline）」，因为差几十点速度在真机上就可能翻
      先手，而这正是「模拟满分但实战后手」的典型来源；
    - **真实战报反馈**：只在 `real_feedback.match != "none"` 时写（胜负条数 + 先验增量）。
      没有历史对局时**不写**，绝不用「0 胜 0 负」冒充「没输过」。
    """
    parts = []
    margin = row.get("speed_margin")
    statistic = row.get("stats") if isinstance(row.get("stats"), dict) else {}
    if margin is None:
        margin = statistic.get("speed_margin")
    risk = row.get("speed_risk") or statistic.get("speed_risk")
    if isinstance(margin, (int, float)) and not isinstance(margin, bool):
        label = {"safe": "安全", "borderline": "临界（borderline）",
                 "behind": "后手"}.get(risk)
        text = "先手余量 %+.0f" % float(margin)
        if label:
            text += "（%s）" % label
        parts.append(text)
    feedback = row.get("real_feedback") or {}
    if feedback.get("match") not in (None, "none"):
        parts.append("实战 %d胜%d负（先验 %+.3f，%s）"
                     % (int(feedback.get("real_wins") or 0),
                        int(feedback.get("real_losses") or 0),
                        float(feedback.get("prior_delta") or 0.0),
                        feedback.get("match") or "-"))
    return "；".join(parts)


def _row_penalty_text(row):
    """行的稳定性惩罚说明（与 Phase 1 同口径）。"""
    penalty = row.get("stability_penalty") or {}
    notes = []
    if penalty.get("error"):
        notes.append("报错惩罚 %.2f" % penalty["error"])
    if penalty.get("unsupported"):
        notes.append("未支持机制惩罚 %.2f（场均 %.1f 条）"
                     % (penalty["unsupported"], row.get("unsupported_avg") or 0.0))
    if penalty.get("max_round"):
        notes.append("僵局惩罚 %.2f（打满 %.0f%%）"
                     % (penalty["max_round"], 100.0 * (row.get("max_round_rate") or 0.0)))
    if penalty.get("runaway"):
        # 机制叠加刷分（reward hacking）护栏：阈值按真机标定（单完整回合内单只精灵出手 > 5）
        notes.append("刷分可疑惩罚 %.2f（%.0f%% 场次出现单完整回合单只精灵出手 %d 次，真机上界 5）"
                     % (penalty["runaway"], 100.0 * (row.get("runaway_rate") or 0.0),
                        int(row.get("max_actions_per_turn") or 0)))
    return "；".join(notes)


def _budget_text(budget):
    """算子配额 → 紧凑文本。"""
    parts = []
    for key in search_mod.OPERATORS:
        value = (budget or {}).get(key)
        if value:
            parts.append("%s %d" % (search_mod.OPERATOR_LABELS.get(key, key), value))
    return "、".join(parts) or "无"


def _bans_text(bans):
    """禁选配置 → 终端短文本（三类各自列出，均为空时写「无」）。"""
    bans = bans if isinstance(bans, dict) else {}
    parts = []
    for key, label in (("banned_species", "禁用精灵"), ("banned_heroes", "禁用英雄技"),
                       ("banned_psychics", "禁用通灵技")):
        values = list(bans.get(key) or ())
        if values:
            parts.append("%s %s" % (label, "、".join(str(value) for value in values)))
    return "；".join(parts) or "无"


def _defense_buff_text(buff_id, name=None, uid=None):
    """防御之力展示串：26（繁花成阵）；没记录写「未记录」；竞技场守阵没有这个概念。"""
    if buff_id is None and name is None:
        if uid is None:
            return "未记录"
        return "无（竞技场守阵没有这个概念／或旧数据未记录）"
    return ("%s（%s）" % (buff_id, name)) if name else ("%s 号" % buff_id)


def _short(text, width):
    text = str(text or "")
    return text if len(text) <= width else text[:width - 1] + "…"


def _fmt(value, template):
    return template % value if isinstance(value, (int, float)) else "-"


def write_report(report, path):
    """把报告写成 JSON（UTF-8、不转义中文）；父目录不存在时创建。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, default=str)
    return path
