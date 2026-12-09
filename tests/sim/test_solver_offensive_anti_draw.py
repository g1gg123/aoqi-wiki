# -*- coding: utf-8 -*-
"""去守阵化 & 反平局（anti-draw）验收：攻守数据源解耦、破阵进度塑造、攻阵配比约束、
去盾转矛算子、高平局自适应调度。

规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` 的进攻向升级；
本文件逐条锁住五条硬性不变量：

1. `core_prior_weights` **不再把守阵高频精灵加进攻阵正向先验**，且正确读取战报胜阵 +
   经验池速杀攻阵（`--zero-template` 时严格清空）；
2. `run_seeds` / `aggregate_runs` 输出 `enemy_kill_rate` / `enemy_hp_dealt_rate` /
   `progress_score`，且塑造分严格满足「0 胜高进度 > 0 胜低进度」与「1 胜 > 0 胜满进度」；
3. CP-SAT **不做职业配比限制**（保护依赖特定职业数量触发通灵的体系）；
   `anti_tank_mode` 只对破盾/驱散机制加软偏置，不按职业加减分；
4. **彻底取消按职业做的衰减、替换与偏置**（2026-12-09 主人口径：「不要搞职业限制/职业歧视」）：
   `DEFENDER_TANK_DECAY` 恒 1.0、同出场率的神盾与神攻守阵次级先验权重一致、
   默认算子池不含 `deshield_to_attack`、默认热启动不生成去盾变体；
5. 高平局率下**只做温和调度**：压低热启动占比（增加冷启动探索）与纯技能机制对策加权，
   **不触发任何职业替换**；反平局破阵进度梯度（`progress_score` /
   `progress_shaping_bonus`）与纯机制对策（`shield_break` / `dispel` / `counter_sub`）继续锁死。

测试策略：真实资源缺失时整份跳过并写明原因，不伪造通过。
"""
import os
import random

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
CAPTURE = os.path.join(ROOT, "capture")
EXPERIENCE = os.path.join(ROOT, "data", "pvp_experience")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play"))
                   and os.path.isfile(ROSTER) and os.path.isdir(CAPTURE))
_REASON = "缺少真实资源（cache/play、output/roster.json、capture/），anti-draw 单测跳过"

from aoqi_sim.solver import HAS_ORTOOLS                                  # noqa: E402
from aoqi_sim.solver import constraints as constraints_mod               # noqa: E402
from aoqi_sim.solver import genome as genome_mod                        # noqa: E402
from aoqi_sim.solver import operators as operators_mod                   # noqa: E402
from aoqi_sim.solver import scorer as scorer_mod                        # noqa: E402
import aoqi_sim.recommend_eval as eval_mod                              # noqa: E402

need_resources = pytest.mark.skipif(not HAVE_RESOURCES, reason=_REASON)
need_solver = pytest.mark.skipif(not HAS_ORTOOLS,
                                reason="需要 ortools（.venv-solver 环境）")

# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def ctx():
    """真实官方资源 + 插件库 + 场景预设 + 背包（只读离线缓存，不联网）。"""
    return eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                offline=True)


@pytest.fixture(scope="module")
def src(ctx):
    return ctx["src"]


@pytest.fixture(scope="module")
def roster(ctx):
    return ctx["roster"]


@pytest.fixture(scope="module")
def model(src, roster):
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    yield instance
    instance.close()


def _tank_heavy_genome(model, rng, tanks=4, attackers=2):
    """构造一套「4 纯盾 + 2 输出」的龟缩阵（用于去盾转矛的定向测试）。"""
    pure = [item.base_race_id for item in model.pool if item.is_pure_tank]
    atk = [item.base_race_id for item in model.pool if item.is_attacker]
    assert pure and atk, "真实背包里既要有纯盾位也要有输出位"
    picked = pure[:tanks] + atk[:attackers]
    slots = [None] * genome_mod.SLOT_COUNT
    for index, base in enumerate(picked):
        slots[index] = int(base)
    return genome_mod.LineupGenome(slots=tuple(slots)).canonical()


# ================================================================ 1. 攻守数据源解耦

@need_resources
def test_core_prior_keeps_defenders_as_secondary(src, roster):
    """**平衡口径**（主人 2026-12-08 / 2026-12-09 去职业化）：
    「守阵也能做参考，不要完全摒弃别人的守阵」，但**不按职业分层衰减**。

    断言：

    1. 只有守阵来源时，`core_prior_weights` 仍然产出权重（**不是空 dict**），
       且 `defender_excluded is False` / `defender_prior_mode == "secondary"`；
    2. 权重是**次级量级**：最大权重明显小于主来源归一后的量级；
    3. **不再按职业衰减**：`DEFENDER_TANK_DECAY == 1.0`，且记账里显式
       `role_weighted is False`、`tank_decay == 1.0`。
    """
    from aoqi_sim.solver import runner

    # 掐掉两个主来源，只剩守阵：此时必须仍有**次级**权重
    weights, meta = runner.core_prior_weights(
        src, roster,
        benchmark_dir=os.path.join(ROOT, "data", "__no_such_benchmarks__"),
        capture_dir=CAPTURE, mode="ranked",
        experience_dir=os.path.join(ROOT, "data", "__no_such_experience__"))
    assert meta.get("benchmark_dir") is None, "战报来源没被掐掉，用例前提不成立"
    assert meta.get("experience_dir") is None, "经验池来源没被掐掉，用例前提不成立"
    assert meta.get("defender_excluded") is False, "守阵被完全摒弃了（不符合平衡口径）"
    assert meta.get("defender_prior_mode") == "secondary"
    assert int(meta.get("capture_defends") or 0) > 0, "守阵库没被扫到（统计为 0）"
    prior = meta.get("defender_prior") or {}
    assert prior, "守阵次级先验没记账"
    assert int(prior.get("defends") or 0) > 0
    # **去职业化**（2026-12-09）：不再把本体切成 tank / function_core 来压分
    assert int(prior.get("function_cores") or 0) == 0, "仍按职业把本体分成功能核心"
    assert int(prior.get("tank_units") or 0) == 0, "仍按职业把本体分成肉盾"
    assert prior.get("role_weighted") is False, "守阵先验仍然按职业加权"
    assert float(prior.get("tank_decay") or 0.0) == pytest.approx(1.0), \
        "DEFENDER_TANK_DECAY 必须恒为 1.0（不再按职业衰减）"
    assert float(runner.DEFENDER_TANK_DECAY) == pytest.approx(1.0)
    assert weights, "只有守阵来源时权重为空——守阵被完全摒弃了"
    # 次级量级：只有守阵时归一化后最高是 1.0，但原始贡献必须远小于主来源的 2.0 量级
    assert float(runner.DEFENDER_PRIOR_GAIN) * float(runner.DEFENDER_PRIOR_SCALE) < 2.0, \
        "守阵次级基准权重不应接近主来源（战报 ×2.0）"
    assert 0.0 < float(runner.DEFENDER_TANK_DECAY) <= 1.0


@need_resources
def test_core_prior_does_not_decay_by_role_class(src, roster):
    """**去职业化**（2026-12-09）：同出场率的神盾与神攻在守阵次级先验里**权重一致**。

    旧断言（`max(tank) < min(core)` + 比值 == `DEFENDER_TANK_DECAY`）已随职业衰减一起删除：
    主人明确要求「不要搞职业限制/职业歧视」，守阵强不强只看实战结果，不按职业贴标签压分。
    """
    from aoqi_sim.solver import runner

    from aoqi_sim import jobs as jobs_mod

    dictionary = src.get("dictionary") or {}
    tanks, cores = [], []
    for race, record in dictionary.items():
        job = (record or {}).get("job")
        codes = set(jobs_mod.job_codes(job))
        if not codes:
            continue
        role = constraints_mod.role_class_of(job)
        if role == constraints_mod.ROLE_TANK and not (codes & {1, 2, 3, 4, 22, 32}):
            tanks.append(int(race))
        elif role == constraints_mod.ROLE_ATTACKER:
            cores.append(int(race))
        if len(tanks) >= 3 and len(cores) >= 3:
            break
    if not tanks or not cores:
        pytest.skip("图鉴里找不到足够的纯盾/输出样本，无法验证「同权」口径")
    frequency = {}
    for race in tanks[:3]:
        frequency[int(race)] = 10
    for race in cores[:3]:
        frequency[int(race)] = 10
    out = runner._defender_prior_contributions(frequency, 20, src)
    tank_values = [out["weights"][race] for race in tanks[:3] if race in out["weights"]]
    core_values = [out["weights"][race] for race in cores[:3] if race in out["weights"]]
    assert tank_values and core_values
    # 同出场率 -> 同权重（**不按职业做任何衰减或放大**）
    assert max(tank_values) == pytest.approx(max(core_values)), \
        "同出场率的神盾与神攻权重不一致（仍按职业衰减）：tank=%r core=%r" % (
            tank_values, core_values)
    assert len(set(round(value, 9) for value in tank_values + core_values)) == 1, \
        "同出场率本体的守阵次级权重出现了职业差异：%r + %r" % (tank_values, core_values)
    assert min(tank_values) > 0.0, "肉盾被彻底屏蔽了（守阵参考不该完全摒弃）"
    # 记账里不再有职业分层
    assert out["function_core"] == [], "仍按职业把本体分成功能核心"
    assert out["tank"] == [], "仍按职业把本体分成肉盾"


@need_resources
def test_core_prior_primary_sources_still_dominate(src, roster):
    """主来源（战报/经验池）**仍然压过**守阵次级参考（归一化后排名靠前）。"""
    from aoqi_sim.solver import runner

    weights, meta = runner.core_prior_weights(
        src, roster, benchmark_dir=None, capture_dir=CAPTURE, mode="ranked")
    benchmark_codes = int(meta.get("benchmark_codes") or 0)
    experience_used = int(meta.get("experience_used") or 0)
    if not (benchmark_codes or experience_used):
        pytest.skip("本机没有战报/经验来源，无法验证主来源压过次级")
    assert weights
    # 次级贡献量的绝对上界：DEFENDER_PRIOR_GAIN（0.30）
    ceiling = float(runner.DEFENDER_PRIOR_GAIN)
    prior = meta.get("defender_prior") or {}
    assert float(prior.get("gain") or 0.0) == pytest.approx(ceiling, abs=1e-9)
    # 主来源单个本体最高贡献 = 2.0 * 速杀因子上限，明显高于守阵次级 0.30
    assert ceiling < 2.0 * float(runner.EXPERIENCE_SPEED_FACTOR_RANGE[1])


@need_resources
def test_core_prior_reads_benchmark_and_experience(src, roster):
    """攻阵先验只来自两大纯攻阵来源：真实战报胜阵 + 经验池高胜速杀攻阵。"""
    from aoqi_sim.solver import runner

    weights, meta = runner.core_prior_weights(
        src, roster, benchmark_dir=None, capture_dir=CAPTURE, mode="ranked")
    benchmark_codes = int(meta.get("benchmark_codes") or 0)
    experience_used = int(meta.get("experience_used") or 0)
    if not benchmark_codes and not experience_used:
        pytest.skip("本机既没有战报胜阵也没有经验池速杀记录，无法验证正向来源")
    assert benchmark_codes or experience_used
    assert weights, "有战报/经验来源却拿到空权重"
    assert meta.get("top"), "报告里必须能看出先验 top-N"
    # 经验池记录必须真的过门槛（win_rate >= 0.6 / max_round_rate <= 0.15 / total > 0）
    if experience_used:
        assert int(meta.get("experience_records") or 0) >= experience_used
        records = runner._read_experience_records(meta["experience_dir"])
        used = [row for row in records
                if runner._experience_attacker_row(row, "ranked") is not None]
        assert used, "经验池里一条合格记录都没有，却报告 used > 0"
        for record in used:
            stats = record.get("sim_stats") or {}
            assert float(stats.get("win_rate") or 0.0) >= runner.EXPERIENCE_MIN_WIN_RATE
            assert int(stats.get("total") or 0) > 0
            draw = stats.get("max_round_rate")
            if isinstance(draw, (int, float)) and not isinstance(draw, bool):
                assert float(draw) <= runner.EXPERIENCE_MAX_DRAW_RATE


@need_resources
def test_core_prior_zero_template_is_empty(src, roster):
    """复合口径：`--zero-template` 时必须**严格**不加载任何先验（runner 侧直接传空）。"""
    from aoqi_sim.solver import runner

    # runner 的 zero_template 分支就是「直接给空 dict + reason」
    report_like = ({}, {"reason": "zero_template"})
    assert report_like[0] == {}
    assert report_like[1]["reason"] == "zero_template"
    # 且真实求解在 zero_template 下确实不调用 core_prior_weights（用 monkeypatch 锁住）
    called = {"n": 0}
    original = runner.core_prior_weights

    def spy(*args, **kwargs):
        called["n"] += 1
        return original(*args, **kwargs)

    runner.core_prior_weights = spy
    try:
        rep = runner.solve_single(
            opponent=None, capture_dir=CAPTURE, mode="ranked", preset="fast",
            zero_template=True, max_sim_calls=40, pop_size=6, n_gen=1,
            coarse_seeds=1, fine_top_k=1, fine_seeds=1, refine_top_k=1, refine_seeds=1,
            top=1, progress=lambda *_a, **_k: None, log=lambda *_a, **_k: None)
    finally:
        runner.core_prior_weights = original
    assert called["n"] == 0, "zero_template 时仍然调用了 core_prior_weights"
    source = (rep.get("constraints_summary") or {}).get("core_prior", {}).get("source") or {}
    assert source.get("reason") == "zero_template"
    assert (rep.get("params") or {}).get("zero_template") is True

# ================================================================ 2. 破阵进度（anti-draw 梯度）

def test_enemy_progress_of_reads_final_snapshot():
    """终局快照 → (enemy_kill_rate, enemy_hp_dealt_rate)：只看已有快照，零额外仿真。"""
    units = [
        {"uid": "1:a", "team": 1, "initial": {"max_hp": 100.0}},
        {"uid": "1:b", "team": 1, "initial": {"max_hp": 100.0}},
        {"uid": "0:c", "team": 0, "initial": {"max_hp": 500.0}},
    ]
    final = {"1:a": {"hp": 20.0, "max_hp": 100.0, "alive": True},
             "1:b": {"hp": 0.0, "max_hp": 100.0, "alive": False},
             "0:c": {"hp": 100.0, "max_hp": 500.0, "alive": True}}
    kill_rate, hp_rate = eval_mod.enemy_progress_of(final, units, winner=1)
    assert kill_rate == pytest.approx(0.5), "敌方 2 只死了 1 只"
    assert hp_rate == pytest.approx(0.9), "敌方掉了 180/200 血"
    # 攻方胜：两项都直接满分
    assert eval_mod.enemy_progress_of(final, units, winner=0) == (1.0, 1.0)
    # 拿不到快照：None（绝不拿 0 冒充）
    assert eval_mod.enemy_progress_of(None, units, winner=1) == (None, None)
    assert eval_mod.enemy_progress_of({}, units, winner=1) == (None, None)


def test_progress_score_weights():
    """`progress_score = 0.6 * 击杀率 + 0.4 * 掉血率`；单项缺失按另一项归一。"""
    assert eval_mod.progress_score_of(1.0, 1.0) == pytest.approx(1.0)
    assert eval_mod.progress_score_of(0.0, 0.0) == pytest.approx(0.0)
    assert eval_mod.progress_score_of(0.5, 0.8) == pytest.approx(0.62)
    # 只有击杀：直接返回击杀率；只有血量：返回掉血率
    assert eval_mod.progress_score_of(0.75, None) == pytest.approx(0.75)
    assert eval_mod.progress_score_of(None, 0.4) == pytest.approx(0.4)
    assert eval_mod.progress_score_of(None, None) is None


def test_progress_shaping_bonus_invariants():
    """塑造分的三条硬不变量（规格原文逐条锁死）。

    1. `0 <= shaping_bonus < 0.5 * one_win_step`（任何样本量）；
    2. `win_rate == 1.0` 时恒 0；
    3. `progress_score` 缺失时恒 0。
    """
    for total in (0, 1, 2, 3, 6, 10, 20, 30, 60, 120):
        step = eval_mod.one_win_step(total)
        for win_rate in (0.0, 0.1, 0.25, 0.5, 0.9):
            for progress in (0.0, 0.2, 0.5, 0.85, 1.0):
                bonus = eval_mod.progress_shaping_bonus(win_rate, progress, total)
                assert 0.0 <= bonus < 0.5 * step, (
                    "total=%d win_rate=%.2f progress=%.2f -> bonus=%.6f 不小于半步 %.6f"
                    % (total, win_rate, progress, bonus, 0.5 * step))
                assert bonus <= eval_mod.PROGRESS_SHAPING_CAP + 1e-12
        assert eval_mod.progress_shaping_bonus(1.0, 1.0, total) == 0.0
        assert eval_mod.progress_shaping_bonus(0.5, None, total) == 0.0


def test_one_win_beats_zero_win_high_progress():
    """**红线**：任何有 1 胜的阵永远严格优于「0 胜满进度」的阵。"""
    for total in (2, 3, 6, 10, 20, 30):
        step = eval_mod.one_win_step(total)
        win_stats = {"total": total, "valid": total, "wins": 1, "losses": 0,
                     "win_rate": 1.0 / total, "wilson_lower": eval_mod.wilson_interval(1, total)[0],
                     "wilson_upper": eval_mod.wilson_interval(1, total)[1],
                     "avg_rounds": 20.0, "max_round_hits": 0, "max_round_rate": 0.0,
                     "avg_alive": 1, "unsupported_avg": 0.0, "runaway_rate": 0.0,
                     "progress_score": 1.0}
        win_stats["stability_penalty"] = eval_mod.stability_penalty(win_stats)
        win_stats["rank_score"] = eval_mod.rank_score(win_stats)
        win_stats["shaping_bonus"] = eval_mod.progress_shaping_bonus(
            win_stats["win_rate"], 1.0, total)
        zero_stats = dict(win_stats)
        zero_stats.update({"wins": 0, "win_rate": 0.0, "wilson_lower": 0.0,
                           "wilson_upper": 0.0, "progress_score": 1.0})
        zero_stats["stability_penalty"] = eval_mod.stability_penalty(zero_stats)
        zero_stats["rank_score"] = eval_mod.rank_score(zero_stats)
        zero_stats["shaping_bonus"] = eval_mod.progress_shaping_bonus(0.0, 1.0, total)
        win_row = {"signature": "win", "stats": win_stats,
                   "rank_score": win_stats["rank_score"]}
        zero_row = {"signature": "zero", "stats": zero_stats,
                    "rank_score": zero_stats["rank_score"]}
        win_f1 = win_stats["rank_score"] + win_stats["shaping_bonus"]
        zero_f1 = zero_stats["rank_score"] + zero_stats["shaping_bonus"]
        assert win_f1 > zero_f1, (
            "total=%d：1 胜 f1=%.6f 没有严格优于 0 胜满进度 f1=%.6f"
            % (total, win_f1, zero_f1))
        assert eval_mod.sort_key(win_row) < eval_mod.sort_key(zero_row), (
            "total=%d：1 胜没有排在 0 胜满进度之前" % total)
        assert step > 0


def test_zero_win_high_progress_beats_zero_win_low_progress():
    """0 胜平局之间：击杀 5 只打残 85% 血拖平的阵，必须排在 0 击杀刮痧拖平之前。"""
    def stats_of(progress, draw_rate=1.0):
        stats = {"total": 6, "valid": 6, "wins": 0, "losses": 0, "win_rate": 0.0,
                 "wilson_lower": 0.0, "wilson_upper": 0.333,
                 "avg_rounds": 20.0, "max_round_hits": int(draw_rate * 6),
                 "max_round_rate": draw_rate, "avg_alive": 2,
                 "unsupported_avg": 0.0, "runaway_rate": 0.0,
                 "progress_score": progress}
        stats["stability_penalty"] = eval_mod.stability_penalty(stats)
        stats["rank_score"] = eval_mod.rank_score(stats)
        stats["shaping_bonus"] = eval_mod.progress_shaping_bonus(0.0, progress, 6)
        return stats

    shared = stats_of(0.0, 1.0)
    shared.pop("progress_score", None)
    shared.pop("shaping_bonus", None)
    high = dict(shared, progress_score=0.87,
                shaping_bonus=eval_mod.progress_shaping_bonus(0.0, 0.87, 6))
    low = dict(shared, progress_score=0.02,
               shaping_bonus=eval_mod.progress_shaping_bonus(0.0, 0.02, 6))
    high_row = {"signature": "high", "stats": high,
                "rank_score": eval_mod.rank_score(high)}
    low_row = {"signature": "low", "stats": low,
               "rank_score": eval_mod.rank_score(low)}
    assert eval_mod.sort_key(high_row) < eval_mod.sort_key(low_row), (
        "0 胜高进度没有排在 0 胜低进度之前（sort_key 的 progress tie-breaker 失效）")
    assert high["shaping_bonus"] > low["shaping_bonus"]


def test_rank_score_equation_unchanged():
    """**红线**：`rank_score = wilson_lower - stability_penalty.total` 等式保持不变。"""
    stats = {"total": 10, "valid": 10, "wins": 3, "errors": 0,
             "unsupported_avg": 0.4, "max_round_rate": 0.2, "max_round_hits": 2,
             "runaway_rate": 0.0, "wilson_lower": 0.21, "wilson_upper": 0.6,
             "progress_score": 0.9, "shaping_bonus": 0.02,
             "speed_margin": 10.0}
    penalty = eval_mod.stability_penalty(stats)
    stats["stability_penalty"] = penalty
    assert eval_mod.rank_score(stats) == pytest.approx(
        float(stats["wilson_lower"]) - float(penalty["total"]))
    # 破阵进度绝不进入 rank_score（否则等式与既有单测都会被破坏）
    plain = dict(stats, progress_score=None, shaping_bonus=0.0)
    assert eval_mod.rank_score(plain) == pytest.approx(eval_mod.rank_score(stats))


@need_resources
def test_run_seeds_and_aggregate_expose_progress(ctx):
    """`run_seeds` / `aggregate_runs` 真的输出三项破阵进度字段。"""
    from aoqi_sim.solver import runner as runner_mod

    selected = runner_mod.select_opponent(CAPTURE, mode="ranked")
    opponent = selected["opponent"]
    cache = eval_mod.DefenderCache(ctx, opponent, "排位赛", mode="ranked")
    code = None
    warm, _stats = runner_mod.warm_start_genomes(
        ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
        scene_name="排位赛", mode="ranked", max_candidates=3)
    assert warm, "热启动没出候选，无法验证逐场进度字段"
    mapping = genome_mod.RosterMap(ctx["roster"], ctx["src"])
    code = runner_mod.code_of_genome(warm[0], ctx["roster"], ctx["src"], mapping=mapping)
    inp = eval_mod.build_input(cache, code, None, mode="ranked")[0]
    runs = eval_mod.run_seeds(inp, (0, 1), ctx["plugins"], max_rounds=20)
    assert runs
    for row in runs:
        assert "enemy_kill_rate" in row, "run_seeds 没有输出 enemy_kill_rate"
        assert "enemy_hp_dealt_rate" in row, "run_seeds 没有输出 enemy_hp_dealt_rate"
        kill = row["enemy_kill_rate"]
        if kill is not None:
            assert 0.0 <= float(kill) <= 1.0
            if row.get("winner") == 0:
                assert float(kill) == 1.0
        hp = row["enemy_hp_dealt_rate"]
        if hp is not None:
            assert 0.0 <= float(hp) <= 1.0
    stats = eval_mod.aggregate_runs(runs)
    for key in ("avg_enemy_kill_rate", "avg_enemy_hp_dealt_rate", "progress_score",
                "shaping_bonus", "max_round_rate"):
        assert key in stats, "aggregate_runs 缺少字段：%s" % key
    if stats.get("avg_enemy_kill_rate") is not None:
        assert stats["progress_score"] is not None
        assert 0.0 <= float(stats["progress_score"]) <= 1.0
        expected = eval_mod.progress_score_of(stats["avg_enemy_kill_rate"],
                                              stats["avg_enemy_hp_dealt_rate"])
        assert stats["progress_score"] == pytest.approx(expected)


def test_score_result_carries_progress_fields():
    """`ScoreResult` 必须透传 progress_score / max_round_rate / shaping_bonus。"""
    result = scorer_mod.ScoreResult(
        signature="x", stats={"valid": 1, "total": 1, "wins": 0,
                              "progress_score": 0.5, "max_round_rate": 1.0,
                              "shaping_bonus": 0.01},
        max_round_rate=1.0, progress_score=0.5, shaping_bonus=0.01)
    assert result.max_round_rate == 1.0
    assert result.progress_score == 0.5
    assert result.shaping_bonus == 0.01
    row = result.row()
    assert row["stats"]["progress_score"] == 0.5
    assert row["stats"]["max_round_rate"] == 1.0


def test_objective_adds_shaping_to_f1():
    """进化目标 f1 里加了**受控**塑造分，且绝不改变「1 胜 > 0 胜」的结论。"""
    class _Scorer(object):
        source = "stub"

        def __init__(self, results):
            self.results = list(results)

        def score_batch(self, genomes, defenders=None, budget=None):
            return list(self.results)

    from aoqi_sim.solver import objectives as objectives_mod

    spec = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 1, "name": "桩守阵", "cf": {}, "records": {}}, scene_name="排位赛")
    genome = genome_mod.LineupGenome(slots=(1, 2, None, None, None, None, None, None, None))
    low = scorer_mod.ScoreResult(genome=genome, signature="low",
                                 stats={"valid": 1, "total": 6}, rank_score=0.10,
                                 shaping_bonus=0.0)
    high = scorer_mod.ScoreResult(genome=genome, signature="high",
                                  stats={"valid": 1, "total": 6}, rank_score=0.10,
                                  shaping_bonus=0.03)
    objective = objectives_mod.SingleDefenderObjective(
        _Scorer([low, high]), spec, single_objective=True)
    matrix, _results = objective.evaluate_batch([genome, genome])
    assert matrix[0][0] == pytest.approx(-0.10)
    assert matrix[1][0] == pytest.approx(-0.13), "塑造分没有进入 f1"
    assert matrix[1][0] < matrix[0][0], "高塑造分必须目标值更优（取负后更小）"
    assert objectives_mod.SingleDefenderObjective(_Scorer([low]), spec,
                                                  single_objective=True).n_obj == 1

# ================================================================ 3. CP-SAT 攻阵配比约束

@need_resources
@need_solver
def test_role_class_is_from_official_job_table(model):
    """职能分类**只看官方职业编号**，绝不写死精灵 ID 白名单。"""
    from aoqi_sim import jobs as jobs_mod

    # 官方编号：22/32 = 神攻、21/31 = 神速 -> attacker；24/34/6 = 神盾/肉盾 -> tank
    assert constraints_mod.role_class_of("22") == constraints_mod.ROLE_ATTACKER
    assert constraints_mod.role_class_of("32") == constraints_mod.ROLE_ATTACKER
    assert constraints_mod.role_class_of("21") == constraints_mod.ROLE_ATTACKER
    assert constraints_mod.role_class_of("24") == constraints_mod.ROLE_TANK
    assert constraints_mod.role_class_of("34") == constraints_mod.ROLE_TANK
    assert constraints_mod.role_class_of(6) == constraints_mod.ROLE_TANK
    assert constraints_mod.role_class_of("38-32") == constraints_mod.ROLE_ATTACKER
    assert constraints_mod.role_class_of("28-24") == constraints_mod.ROLE_TANK, \
        "复合职业里含神盾成分 -> tank（半肉半攻也按肉盾处理）"
    assert constraints_mod.role_class_of(None) == constraints_mod.ROLE_OTHER
    assert constraints_mod.role_class_of("") == constraints_mod.ROLE_OTHER
    # 池里的每个本体都带着一个合法分类，且与图鉴 job 一致
    dictionary = model.mapping.dictionary
    for item in model.pool:
        record = dictionary.get(str(item.base_race_id)) or {}
        expected = constraints_mod.role_class_of(record.get("job"))
        assert item.role_class == expected, (
            "本体 %d 的 role_class=%s 与官方 job=%r 不一致"
            % (item.base_race_id, item.role_class, record.get("job")))
        assert item.is_attacker == (expected == constraints_mod.ROLE_ATTACKER)
        assert item.is_tank == (expected == constraints_mod.ROLE_TANK)
    assert any(item.is_attacker for item in model.pool)


@need_resources
@need_solver
def test_no_job_ratio_restriction_allows_psychic_tank_teams(src, roster):
    """不做职业配比约束：依赖多盾/多平衡等特定职业数量的通灵体系可自由采样与修复。"""
    assert not hasattr(constraints_mod.SolverConstraints(), "min_attackers")
    assert not hasattr(constraints_mod.SolverConstraints(), "max_tanks")
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(
            mode="ranked", anti_tank_mode=True))
    try:
        pure = [item.base_race_id for item in instance.pool if item.is_pure_tank][:4]
        atk = [item.base_race_id for item in instance.pool if item.is_attacker][:2]
        if len(pure) < 4 or len(atk) < 2:
            pytest.skip("背包里纯盾/输出位不足，无法构造多盾通灵夹具")
        slots = [None] * genome_mod.SLOT_COUNT
        for index, base in enumerate(pure + atk):
            slots[index] = int(base)
        skeleton = genome_mod.LineupGenome(slots=tuple(slots)).canonical()
        tanks_before = sum(1 for value in skeleton.slots
                           if value is not None and instance.by_base[int(value)].is_tank)
        fixed = instance.repair(skeleton, seed=1)
        tanks_after = sum(1 for value in fixed.slots
                          if value is not None and instance.by_base[int(value)].is_tank)
        assert tanks_after == tanks_before, (
            "多盾通灵/守阵骨架在修复阶段被无故改写：%d -> %d 盾"
            % (tanks_before, tanks_after))
    finally:
        instance.close()


@need_resources
@need_solver
def test_anti_tank_mode_biases_only_mechanism_counters(src, roster):
    """`anti_tank_mode=True` 仅给破盾/驱散机制加软偏置，不按职业对纯盾减分。"""
    plain = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked", anti_tank_mode=False))
    anti = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked", anti_tank_mode=True))
    try:
        obj_plain = plain._random_objective(random.Random(123))
        obj_anti = anti._random_objective(random.Random(123))
        for item in plain.pool:
            delta = obj_anti[item.index] - obj_plain[item.index]
            if item.has_shield_break or item.has_dispel:
                assert delta > 0, "破盾/驱散机制位应获得正偏置：%d" % item.base_race_id
            else:
                assert delta == 0, (
                    "非破盾/驱散位不应按职业加减分（保护通灵师职业计数）：%d delta=%d"
                    % (item.base_race_id, delta))
    finally:
        plain.close()
        anti.close()


def test_anti_tank_detection_helper():
    """`runner._anti_tank_of` 准确识别高盾/高续航守阵特征。"""
    from aoqi_sim.solver import runner as runner_mod

    assert runner_mod._anti_tank_of({"tags": {}}) is False
    for features in ({"tags": {"shield": True}}, {"tags": {"heal": True}},
                     {"tags": {"revive": True}}, {"tags": {"buff": True}},
                     {"tags": {}, "defense_buff": 22}, {"tags": {}, "defense_buff": 26}):
        assert runner_mod._anti_tank_of(features) is True, features

# ================================================================ 4. 去盾转矛算子

@need_resources
@need_solver
def test_deshield_genome_replaces_pure_tanks(model):
    """`deshield_genome` 把纯盾位定向换成高输出/破盾核心，且结果 100% 合法。"""
    rng = random.Random(20261208)
    genome = _tank_heavy_genome(model, rng, tanks=4, attackers=2)
    before_tanks = sum(1 for value in genome.slots
                       if value is not None and model.by_base[int(value)].is_pure_tank)
    assert before_tanks == 4
    variant = operators_mod.deshield_genome(model, genome, rng)
    assert variant is not None, "多盾阵容应当能被去盾转矛改写"
    after_tanks = sum(1 for value in variant.slots
                      if value is not None and model.by_base[int(value)].is_pure_tank)
    added = [int(value) for value in variant.slots
             if value is not None and int(value) not in set(genome.bases())]
    assert after_tanks < before_tanks, ("纯盾位没减少：%d -> %d"
                                    % (before_tanks, after_tanks))
    assert added, "没有换上新核心"
    for base in added:
        item = model.by_base[int(base)]
        assert not item.is_tank, "换上来的是肉盾：%d" % base
        assert (item.is_attacker or item.has_shield_break or item.has_dispel), (
            "换上的不是高输出/破盾/驱散核心：%d (%s)" % (base, item.role_class))
    assert not list(model.validate(variant)), "去盾转矛产出了非法阵容"


@need_resources
@need_solver
def test_deshield_genome_respects_affix_lock(model):
    """`affix_lock` 严格锁定：去盾转矛绝不改阵型加成档位。"""
    rng = random.Random(7)
    slots = [None] * genome_mod.SLOT_COUNT
    pure = [item.base_race_id for item in model.pool if item.is_pure_tank][:3]
    atk = [item.base_race_id for item in model.pool if item.is_attacker][:3]
    for index, base in enumerate(pure + atk):
        slots[index] = int(base)
    genome = genome_mod.LineupGenome(slots=tuple(slots), affix=4).canonical()
    for locked in (0, 3, 7, 9):
        variant = operators_mod.deshield_genome(model, genome, rng, affix_lock=locked)
        assert variant is not None
        assert int(variant.affix) == int(locked), (
            "affix_lock=%d 被改成了 %d" % (locked, int(variant.affix)))
    # 不锁时应保留原档位（本算子不负责换档）
    unlocked = operators_mod.deshield_genome(model, genome, rng)
    assert unlocked is not None
    assert int(unlocked.affix) == 4


@need_resources
@need_solver
def test_deshield_genome_respects_bans(model):
    """`bans` 严格排除：被禁选的本体绝不能被换上场。"""
    rng = random.Random(11)
    genome = _tank_heavy_genome(model, rng, tanks=4, attackers=2)
    banned = set(int(item.base_race_id) for item in model.pool
                 if not item.is_tank)
    # 把所有非肉盾位全禁掉：没有可换的核心，必须返回 None（不能硬塞禁用精灵）
    assert operators_mod.deshield_genome(model, genome, rng, banned=banned) is None
    # 只禁一部分：换上来的一律不在 bans 里
    partial = set(sorted(banned)[: max(1, len(banned) // 3)])
    variant = operators_mod.deshield_genome(model, genome, rng, banned=partial)
    if variant is not None:
        fresh = set(int(value) for value in variant.slots if value is not None)
        assert not (fresh - set(genome.bases())) & partial, "换上了被禁选的本体"
        assert not list(model.validate(variant))


@need_resources
@need_solver
def test_deshield_genome_noop_without_pure_tanks(model):
    """没有纯盾位 / 全是输出位的阵容：返回 None（本算子无操作，交给其他算子）。"""
    rng = random.Random(3)
    attackers = [item.base_race_id for item in model.pool if item.is_attacker][:6]
    slots = [None] * genome_mod.SLOT_COUNT
    for index, base in enumerate(attackers):
        slots[index] = int(base)
    genome = genome_mod.LineupGenome(slots=tuple(slots)).canonical()
    assert operators_mod.deshield_genome(model, genome, rng) is None
    assert operators_mod.deshield_genome(model, None, rng) is None
    empty = genome_mod.LineupGenome().canonical()
    assert operators_mod.deshield_genome(model, empty, rng) is None


@need_resources
@need_solver
def test_deshield_removed_from_default_operator_pool(model):
    """**去职业化**（2026-12-09）：默认算子池**不含**任何按职业替换的算子。

    旧断言锁的是「`deshield_to_attack` 已注册且能被抽到」；主人明确要求
    「不要搞职业限制/职业歧视」，因此这条断言反向重写：

    - `deshield_to_attack` **不在** `DOMAIN_OPERATORS` / `DEFAULT_OPERATOR_WEIGHTS`；
    - `DESHIELD_WEIGHT == 0.0`；
    - 无论抽多少次，`_pick_operator` 都不会返回它；
    - 纯机制对策算子（`counter_sub` / `skill_switch`）仍在池里。
    """
    assert "deshield_to_attack" not in operators_mod.LineupMutation.DOMAIN_OPERATORS, \
        "按职业替换的算子仍在默认算子池里"
    assert "deshield_to_attack" not in operators_mod.DEFAULT_OPERATOR_WEIGHTS, \
        "按职业替换的算子仍有默认权重"
    assert float(operators_mod.DESHIELD_WEIGHT) == 0.0
    assert operators_mod.DEFAULT_OPERATOR_WEIGHTS, "默认算子池空了"
    # 纯技能机制对策算子必须还在（反平局靠它，而不是按职业换人）
    for name in ("counter_sub", "skill_switch", "position_swap"):
        assert name in operators_mod.DEFAULT_OPERATOR_WEIGHTS
        assert operators_mod.DEFAULT_OPERATOR_WEIGHTS[name] > 0
    mutation = operators_mod.LineupMutation(
        model, operator_weights=dict(operators_mod.DEFAULT_OPERATOR_WEIGHTS),
        explore_rate=0.0, seed=42)
    rng = random.Random(1)
    picked = set(mutation._pick_operator(rng) for _index in range(200))
    assert "deshield_to_attack" not in picked, "默认算子池仍抽到了按职业替换的算子"
    assert picked <= set(operators_mod.DEFAULT_OPERATOR_WEIGHTS), \
        "抽到了不在默认权重表里的算子：%r" % (sorted(picked),)


@need_resources
def test_warm_start_reports_deshield_and_experience(src, roster):
    """热启动记账里必须能看到 `source_experience` / `source_deshielded`。"""
    from aoqi_sim.solver import runner as runner_mod

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        selected = runner_mod.select_opponent(CAPTURE, mode="ranked")
        opponent = selected["opponent"]
        warm, stats = runner_mod.warm_start_genomes(
            src, roster, capture_dir=CAPTURE, opponent=opponent, scene_name="排位赛",
            mode="ranked", max_candidates=24, model=instance)
    finally:
        instance.close()
    assert warm, "热启动没有产出任何候选"
    for key in ("source_experience", "source_deshielded", "source_b_kept",
                "source_b_candidates", "source_b_trimmed", "source_benchmark",
                "source_b"):
        assert key in stats, "热启动记账缺少 %s" % key
    assert int(stats["source_experience"]) >= 0
    assert int(stats["source_deshielded"]) >= 0
    # **平衡口径**（2026-12-08）：原始守阵迁移全部保留，一条都不砍
    assert int(stats["source_b_kept"]) == int(stats["source_b_candidates"] or 0), \
        "原始守阵迁移被砍掉了（不符合「守阵也能做参考」口径）"
    assert int(stats["source_b_trimmed"]) == 0
    assert stats.get("source_b_interleaved") is True
    assert len(warm) <= int(stats["converted"])
    # 签名去重：同一个签名绝不能出现两次
    signatures = [genome.signature() for genome in warm]
    assert len(signatures) == len(set(signatures))


def test_warm_start_interleaves_originals_and_variants():
    """**平衡口径**：原始守阵迁移与去盾变体**交错共存**，谁都不被整体挤出。"""
    from aoqi_sim.solver import runner

    originals = ["o%d" % index for index in range(5)]
    variants = ["v%d" % index for index in range(3)]
    merged = runner._interleave(originals, variants)
    # 一条都不丢
    assert sorted(merged) == sorted(originals + variants)
    # 交错：前 6 项里原始/变体交替出现（原始优先），余项按原顺序接在后面
    assert merged[:6] == ["o0", "v0", "o1", "v1", "o2", "v2"]
    assert merged[6:] == ["o3", "o4"]
    # 原始的第一条**永远排在变体之前**：守阵原骨架如果本来就能赢，它必须先被看见
    assert merged[0] == "o0"
    # 边界：只有一类时原样返回
    assert runner._interleave(originals, []) == originals
    assert runner._interleave([], variants) == variants
    assert runner._interleave([], []) == []


@need_resources
def test_warm_start_keeps_original_capture_alongside_variants(src, roster):
    """真实数据：`warm_start_genomes` 里原始守阵迁移与去盾变体**同时存在**。"""
    from aoqi_sim.solver import runner

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        selected = runner.select_opponent(CAPTURE, mode="ranked")
        warm, stats = runner.warm_start_genomes(
            src, roster, capture_dir=CAPTURE, opponent=selected["opponent"],
            scene_name="排位赛", mode="ranked", max_candidates=40, model=instance)
    finally:
        instance.close()
    assert warm
    originals = int(stats["source_b_candidates"] or 0)
    variants = int(stats["source_deshielded"] or 0)
    if not originals:
        pytest.skip("本次热启动没有守阵迁移候选，无法验证共存")
    assert int(stats["source_b_kept"]) == originals, "原始守阵迁移被砍"
    # 原始骨架必须在最终热启动列表里占到自己的位置（不是被替换掉）
    assert int(stats["converted"]) >= originals
    if variants:
        # 同时在列表里：原始 + 变体加起来不能超过 converted，且变体确实进了池
        assert int(stats["converted"]) >= 1
        # 交错口径：原始的第一条排在变体之前（列表里至少要有原始的份额）
        assert bool(stats["source_b_interleaved"]) is True

# ================================================================ 5. 高平局自适应调度

def _stub_result(signature, win_rate=0.0, draw_rate=1.0, shaping=0.0):
    """构造一个「只要这些指标」的 ScoreResult（不跑仿真）。

    统计块走**真实的** `aggregate_runs` 口径拼出来（`wilson_*` / `stability_penalty` 都齐全），
    这样 `sort_key` 与 `_note_generation` 都能直接吃，不会因为缺字段炸掉。
    """
    total = 6
    wins = int(round(win_rate * total))
    draws = int(round(draw_rate * total))
    runs = [{"seed": index, "winner": 0 if index < wins else 1,
             "rounds": 20 if index < draws else 5, "alive": 1,
             "first_side": 0, "enemy_kill_rate": 0.4, "enemy_hp_dealt_rate": 0.4,
             "max_round_hit": index < draws, "unsupported": 0, "unsupported_unique": 0,
             "unsupported_samples": [], "error": None}
            for index in range(total)]
    stats = eval_mod.aggregate_runs(runs)
    stats["shaping_bonus"] = float(shaping)
    result = scorer_mod.ScoreResult(
        signature=signature, stats=stats, win_rate=float(stats["win_rate"]),
        wilson_lower=float(stats["wilson_lower"]),
        wilson_upper=float(stats["wilson_upper"]),
        rank_score=float(stats["rank_score"]),
        max_round_rate=float(stats["max_round_rate"]),
        shaping_bonus=float(shaping),
        progress_score=stats["progress_score"])
    return result


def test_adaptive_operator_weights_never_does_role_replacement():
    """**去职业化**（2026-12-09）：高平局 / 反肉盾**不再抬升任何按职业替换的权重**。

    旧断言锁的是「high_draw / anti_tank 时把 `deshield_to_attack` 抬到 0.22~0.32」；
    主人明确要求「不要搞职业限制/职业歧视」，因此反向重写：

    - 三种触发组合（都不触发 / 只 high_draw / 只 anti_tank / 两者都）一律**原样返回**；
    - 返回的 dict 里**绝不出现** `deshield_to_attack`；
    - 入参不被就地修改；
    - 高平局真正生效的温和调度是压低 `effective_warm_ratio`（在 solve() 里，另有单测）。
    """
    from aoqi_sim.solver import engine_pymoo as engine_mod

    base = dict(operators_mod.DEFAULT_OPERATOR_WEIGHTS)
    for high_draw, anti_tank in ((False, False), (True, False), (False, True),
                                 (True, True)):
        out = engine_mod._adaptive_operator_weights(dict(base), high_draw=high_draw,
                                                    anti_tank=anti_tank)
        assert out == base, ("high_draw=%r anti_tank=%r 改动了算子权重：%r"
                             % (high_draw, anti_tank, out))
        assert "deshield_to_attack" not in out, "仍注入了按职业替换的算子"
    assert "deshield_to_attack" not in operators_mod.DEFAULT_OPERATOR_WEIGHTS, \
        "入参被就地修改（默认权重表被写脏）"


def test_lineup_problem_boosts_on_high_draw_generation():
    """代间检测到「大面积僵局且无高胜解」时**只记账**，绝不按职业改算子权重（幂等）。

    旧断言锁的是「抬到 `DESHIELD_HIGH_DRAW_WEIGHT`」；2026-12-09 去职业化后反向重写：
    僵局事件仍然要如实记录（`draw_boosts` / `draw_boosts_history`），但
    `mutation.operator_weights` **逐位不变**——反平局靠破阵进度梯度与纯机制对策。
    """
    from aoqi_sim.solver import engine_pymoo as engine_mod

    class _Objective(object):
        def __init__(self, results):
            self.results = list(results)

        def evaluate_batch(self, genomes, budget):
            return ([[-0.1] for _ in genomes], list(self.results))

    class _Mut(object):
        def __init__(self):
            self.operator_weights = dict(operators_mod.DEFAULT_OPERATOR_WEIGHTS)

    mutation = _Mut()
    starts = dict(mutation.operator_weights)
    high_draw = [_stub_result("a", 0.0, 1.0), _stub_result("b", 0.0, 1.0),
                 _stub_result("c", 0.1, 0.9)]
    problem = engine_mod.LineupProblem(_Objective(high_draw), n_obj=1,
                                       mutation=mutation)
    problem.batches = 1
    problem._note_generation(high_draw)
    assert problem.draw_boosts == 1
    assert mutation.operator_weights == starts, "僵局触发了按职业替换的算子权重改动"
    assert "deshield_to_attack" not in mutation.operator_weights
    assert problem.draw_boosts_history[-1]["draw_rate"] >= engine_mod.GEN_DRAW_ALERT_RATE
    assert problem.draw_boosts_history[-1]["role_based_replacement"] is False
    # 幂等：再次触发不再计数
    problem._note_generation(high_draw)
    assert problem.draw_boosts == 1

    # 有一个高胜解 -> 不触发（那是「已经破僵了」的正常代）
    calm_mut = _Mut()
    calm = [_stub_result("a", 0.0, 1.0), _stub_result("b", 0.9, 1.0)]
    calm_problem = engine_mod.LineupProblem(_Objective(calm), n_obj=1, mutation=calm_mut)
    calm_problem.batches = 1
    calm_problem._note_generation(calm)
    assert calm_problem.draw_boosts == 0
    assert calm_mut.operator_weights == starts

    # 低平局 -> 同样不触发
    low_mut = _Mut()
    low = [_stub_result("a", 0.0, 0.1), _stub_result("b", 0.0, 0.2)]
    low_problem = engine_mod.LineupProblem(_Objective(low), n_obj=1, mutation=low_mut)
    low_problem.batches = 1
    low_problem._note_generation(low)
    assert low_problem.draw_boosts == 0


def test_warm_screen_flags_high_draw():
    """热启动粗筛：0 胜 + 高平局 -> `high_draw=True`（并压低热启动占比）。"""
    from aoqi_sim.solver import engine_pymoo as engine_mod

    class _Recorder(object):
        def note(self, result, stage="search", source="search"):
            return None

    class _Target(object):
        max_sim_calls = 200

    class _Objective(object):
        pass

    config = engine_mod.PymooSolverConfig.from_preset("fast")
    from aoqi_sim.solver import constraints as _cmod

    stub_pool = ([_stub_candidate(index, 700000 + index, _cmod.ROLE_TANK, 100.0 - index)
                  for index in range(3)]
                 + [_stub_candidate(3 + index, 700100 + index, _cmod.ROLE_ATTACKER,
                                    50.0 - index) for index in range(3)])
    stub = _StubModel(stub_pool)
    warm = [genome_mod.LineupGenome(
        slots=(700000, 700001, 700002, 700100, 700101, 700102,
               None, None, None)).canonical() for _index in range(3)]

    # 用一个假打分器替换 _score，返回全 0 胜 + 全打满回合
    original = engine_mod._score

    def fake_score(target, genomes, objective, budget):
        return [_stub_result("sig-%d" % index, 0.0, 1.0)
                for index in range(len(genomes))]

    engine_mod._score = fake_score
    try:
        ordered, stats = engine_mod._screen_warm_start(
            _Target(), _Objective(), warm, config, _Recorder(),
            lambda *_a, **_k: None, search_limit=200)
    finally:
        engine_mod._score = original
    assert stats["enabled"] is True
    assert stats["winning"] == 0
    assert stats["draw_rate"] == pytest.approx(1.0)
    assert stats["high_draw"] is True
    assert ordered         # 仍然返回排好序的候选


class _StubModel(object):
    """最小约束模型替身：只提供 `by_base`（职业分类），不做任何修复/校验。"""

    def __init__(self, pool=None):
        self.pool = list(pool or ())
        self.by_base = dict((int(item.base_race_id), item) for item in self.pool)
        self.banned_bases = set()
        self.constraints = None

    def repair(self, genome, seed=0):
        return genome.canonical()

    def validate(self, genome):
        return []

    def _accept(self, genome, required):
        return True


def _stub_candidate(index, base, role, power=1000.0, shield_break=False, dispel=False):
    """构造一个带指定职业分类的 Candidate（不依赖真实图鉴）。"""
    from aoqi_sim.solver.constraints import COUNTER_TAGS, Candidate

    tags = []
    if shield_break:
        tags.append(COUNTER_TAGS.index("shield_break"))
    if dispel:
        tags.append(COUNTER_TAGS.index("dispel"))
    return Candidate(index=index, base_race_id=int(base), name="桩%d" % base,
                     power=float(power), speed=100.0, identity=int(base),
                     counter_tags=tuple(sorted(tags)), role_class=role,
                     has_shield_break=bool(shield_break), has_dispel=bool(dispel))


def test_deshield_uses_role_class_not_hardcoded_ids():
    """去盾转矛**只看职业分类**：换一份合成池（任意 ID）行为一致。"""
    from aoqi_sim.solver import constraints as cmod

    pool = [
        _stub_candidate(0, 900001, cmod.ROLE_TANK, 5000.0),
        _stub_candidate(1, 900002, cmod.ROLE_TANK, 4000.0),
        _stub_candidate(2, 900003, cmod.ROLE_ATTACKER, 100.0),
        _stub_candidate(3, 900004, cmod.ROLE_ATTACKER, 50.0, shield_break=True),
    ]
    model = _StubModel(pool)
    genome = genome_mod.LineupGenome(
        slots=(900001, 900002, 900003, None, None, None, None, None, None)).canonical()
    variant = operators_mod.deshield_genome(model, genome, random.Random(0))
    assert variant is not None
    bases = set(int(value) for value in variant.slots if value is not None)
    # 破盾输出位优先上场；纯盾位被换掉
    assert 900004 in bases, "破盾核心没有被优先换上场"
    assert not (bases & {900001, 900002}) or len(bases & {900001, 900002}) < 2, \
        "两个纯盾位没有被替换：%r" % (sorted(bases),)


def test_progress_matched_field_and_none_handling():
    """`progress_matched` 如实反映有值场次数；全 None 时 `progress_score` 也是 None。"""
    runs = [{"seed": 0, "winner": 1, "rounds": 20, "alive": 1, "first_side": 0,
             "enemy_kill_rate": None, "enemy_hp_dealt_rate": None,
             "max_round_hit": True, "unsupported": 0, "unsupported_unique": 0,
             "unsupported_samples": [], "error": None}]
    stats = eval_mod.aggregate_runs(runs)
    assert stats["avg_enemy_kill_rate"] is None
    assert stats["avg_enemy_hp_dealt_rate"] is None
    assert stats["progress_score"] is None
    assert stats["shaping_bonus"] == 0.0
    assert stats["progress_matched"] == 0
    row = {"signature": "x", "stats": stats, "rank_score": stats["rank_score"]}
    assert eval_mod.sort_key(row) is not None     # 缺进度也不能炸


def test_pyribs_initial_injects_deshield_variants():
    """`engine_pyribs._initial_genomes` 会把去盾变体混进初始池并记账。"""
    from aoqi_sim.solver import engine_pyribs as ribs_mod

    from aoqi_sim.solver import constraints as cmod

    pool = [
        _stub_candidate(0, 800001, cmod.ROLE_TANK, 5000.0),
        _stub_candidate(1, 800002, cmod.ROLE_TANK, 4000.0),
        _stub_candidate(2, 800003, cmod.ROLE_TANK, 3000.0),
        _stub_candidate(3, 800004, cmod.ROLE_ATTACKER, 100.0),
        _stub_candidate(4, 800005, cmod.ROLE_ATTACKER, 50.0, shield_break=True),
    ]
    model = _StubModel(pool)

    class _Config(object):
        batch_size = 4
        anchor_size = 4
        warm_ratio = 0.5
        zero_template = False
        rng_seed = 7

    class _Operators(object):
        def __init__(self):
            self.stats = {"deshield": 0, "deshield_boosts": 0}

        def _legal(self, genome, rng):
            return genome.canonical() if genome is not None else None

    warm = [genome_mod.LineupGenome(
        slots=(800001, 800002, 800003, 800004, None, None, None, None, None)).canonical()]
    out, stats = ribs_mod._initial_genomes(
        _Config(), model, warm, _Operators(), random.Random(3))
    assert out, "初始池是空的"
    assert stats["warm_available"] >= 1
    # 去盾变体的记账字段必须存在（值可以为 0：骨架本来就没有纯盾位时）
    assert "deshielded" in stats
    assert "deshield_available" in stats
    # 初始池里不能出现同一签名两次
    signatures = [genome.signature() for genome in out]
    assert len(signatures) == len(set(signatures))


def test_deshield_variant_ratio_bounds_injection():
    """**去职业化**（2026-12-09）：`DESHIELD_VARIANT_RATIO == 0`，初始池**不生成任何去盾变体**。

    旧断言锁的是「变体数不超过 round(want × 0.5)」；主人明确要求不搞职业替换，
    因此比例被置 0，断言反向重写为「一条都不生成」。
    """
    from aoqi_sim.solver import engine_pyribs as ribs_mod

    from aoqi_sim.solver import constraints as cmod

    pool = [_stub_candidate(0, 810001, cmod.ROLE_TANK, 5000.0),
            _stub_candidate(1, 810002, cmod.ROLE_TANK, 4000.0),
            _stub_candidate(2, 810003, cmod.ROLE_ATTACKER, 100.0),
            _stub_candidate(3, 810004, cmod.ROLE_ATTACKER, 80.0),
            _stub_candidate(4, 810005, cmod.ROLE_ATTACKER, 60.0)]
    model = _StubModel(pool)

    class _Operators(object):
        def __init__(self):
            self.stats = {"deshield": 0, "deshield_boosts": 0}

        def _legal(self, genome, rng):
            return genome.canonical() if genome is not None else None

    warm = [genome_mod.LineupGenome(
        slots=(810001, 810002, 810003, None, None, None, None, None, None)).canonical(),
        genome_mod.LineupGenome(
            slots=(810002, 810001, 810004, None, None, None, None, None, None)).canonical()]
    out, stats = ribs_mod._initial_genomes(
        type("C", (object,), {"batch_size": 4, "anchor_size": 4, "warm_ratio": 0.5,
                                "zero_template": False, "rng_seed": 5})(),
        model, warm, _Operators(), random.Random(5))
    assert ribs_mod.DESHIELD_VARIANT_RATIO == pytest.approx(0.0), \
        "去盾变体比例必须为 0（不搞按职业替换）"
    assert int(stats.get("deshielded") or 0) == 0, \
        "初始池仍生成了 %d 套按职业替换的去盾变体" % (int(stats.get("deshielded") or 0),)
    assert ribs_mod.DESHIELD_HIGH_DRAW_WEIGHT == pytest.approx(0.0), \
        "高平局按职业抬权重必须停用"
    # 热启动骨架本身照常注入（只是不再按职业改写）
    assert out, "初始池是空的"
    seats = set(int(value) for genome in out for value in genome.slots if value is not None)
    assert seats <= {810001, 810002, 810003, 810004, 810005}, \
        "初始池出现了合成池之外的本体：%r" % (sorted(seats),)


def test_pyribs_generation_draw_detection():
    """`_note_generation_draw` 与 pymoo 侧同口径：高平局 + 无高胜解**只记账**，不改权重。

    旧断言锁的是「抬到 `DESHIELD_HIGH_DRAW_WEIGHT`」；2026-12-09 去职业化后反向重写。
    """
    from aoqi_sim.solver import engine_pyribs as ribs_mod
    from aoqi_sim.solver import constraints as cmod

    class _Mut(object):
        def __init__(self):
            self.operator_weights = dict(operators_mod.DEFAULT_OPERATOR_WEIGHTS)

    class _Operators(object):
        def __init__(self):
            self.mutation = _Mut()
            self.stats = {"deshield": 0, "deshield_boosts": 0}

    operators = _Operators()
    starts = dict(operators.mutation.operator_weights)
    pairs = [(None, _stub_result("a", 0.0, 1.0)), (None, _stub_result("b", 0.0, 1.0))]
    entry = ribs_mod._note_generation_draw(pairs, operators)
    assert entry["boosted"] is True
    assert entry["draw_rate"] == pytest.approx(1.0)
    assert entry["role_based_replacement"] is False
    assert operators.mutation.operator_weights == starts, "僵局触发了按职业替换的算子权重改动"
    assert "deshield_to_attack" not in operators.mutation.operator_weights
    assert operators.stats["deshield_boosts"] == 1
    # 幂等
    again = ribs_mod._note_generation_draw(pairs, operators)
    assert again["boosted"] is False
    assert operators.stats["deshield_boosts"] == 1
    # 高胜解存在 -> 不触发
    calm = _Operators()
    calm_pairs = [(None, _stub_result("a", 0.0, 1.0)),
                  (None, _stub_result("b", 0.95, 1.0))]
    assert ribs_mod._note_generation_draw(calm_pairs, calm)["boosted"] is False


def test_pymoo_and_pyribs_draw_thresholds_agree():
    """两个后端的高平局阈值必须完全一致（口径分裂会让 A/B 对照失真）。"""
    from aoqi_sim.solver import engine_pymoo as pm_mod
    from aoqi_sim.solver import engine_pyribs as ribs_mod

    assert pm_mod.GEN_DRAW_ALERT_RATE == ribs_mod.GEN_DRAW_ALERT_RATE
    assert pm_mod.GEN_DRAW_ALERT_MAX_WIN_RATE == ribs_mod.GEN_DRAW_ALERT_MAX_WIN_RATE
    assert pm_mod.DESHIELD_HIGH_DRAW_WEIGHT == ribs_mod.DESHIELD_HIGH_DRAW_WEIGHT
    assert pm_mod.WARM_DRAW_ALERT_RATE == pytest.approx(0.40)
    assert pm_mod.WARM_RATIO_HIGH_DRAW == pytest.approx(0.25)
