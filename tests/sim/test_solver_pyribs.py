# -*- coding: utf-8 -*-
"""M3 验收：环境守阵池通用强阵 + pyribs MAP-Elites 互补阵容包。

规格：docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md §2.2 / §3 /
§4.3（场景 B）/ §5.2 / §6 M3 / §7。

覆盖范围（逐条对应 M3 验收标准）：

1. select_anchor_pool：分层代表性（层内均匀、层权重重标定、确定性、k 越界保护）；
2. MetaPoolObjective：加权 rank_score（缺 rank_score 回退 win_rate）、≥70% 覆盖、最差 20% CVaR、
   pool_metrics 字段完整性；
3. select_portfolio：贪心最大集合覆盖（互补 vs 雷同）、单套最佳 vs Oracle 联合覆盖提升；
4. compute_behavior_descriptor：值域 [0,1]×[0,1]、不同体系/不同节奏可分离；
5. engine_pyribs：GridArchive 网格填充、QD-score 上升、合法性 100%、种子严格不交、红线；
6. solve_pool（map_elites 与 pymoo 两种后端）、recommend_sweep.sweep(solver="map_elites")
   集成、tools/solve_pvp.py --target pool CLI 冒烟；
7. legacy 零行为变化（solver=None 的返回值与 M2 之前逐字段相同口径）。

测试策略：真实资源缺失时整份跳过并写明原因，不伪造通过；需要 ribs/pymoo/ortools 的用例
单独标记（默认 Python 3.8 环境跳过），保证 test_p4_sweep.py 与 import aoqi_sim.solver 全绿。
"""
import io
import contextlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
                  and os.path.isdir(CAPTURE))
_RESOURCE_REASON = "缺少真实资源（cache/play、output/roster.json、capture/），M3 端到端单测跳过"

from aoqi_sim.solver import HAS_ORTOOLS, HAS_PYMOO, HAS_RIBS               # noqa: E402
from aoqi_sim.solver import objectives as objectives_mod                   # noqa: E402
from aoqi_sim.solver import engine_pyribs as ribs_mod                     # noqa: E402
from aoqi_sim.solver import scorer as scorer_mod                          # noqa: E402
import aoqi_sim.recommend_eval as _eval_mod                               # noqa: E402

need_ribs = pytest.mark.skipif(
    not (HAS_RIBS and HAS_ORTOOLS),
    reason="需要 ribs（pyribs）+ ortools（.venv-solver 环境），默认 Python 3.8 无依赖环境跳过")
need_solver = pytest.mark.skipif(
    not (HAS_PYMOO and HAS_ORTOOLS),
    reason="需要 pymoo + ortools（.venv-solver 环境），默认 Python 3.8 无依赖环境跳过")
need_resources = pytest.mark.skipif(not HAVE_RESOURCES, reason=_RESOURCE_REASON)


# ---------------------------------------------------------------- 夹具

def _spec(uid, races=(), weight=1.0, mode="ranked", buff=None, rank=None, power=None):
    """构造一条 DefenderSpec（cf.ps + records 按 races 生成，够 BD/分层用）。"""
    ps = "#".join(str(1000 + index) for index in range(len(races)))
    records = dict((1000 + index, {"id": 1000 + index, "r": race})
                   for index, race in enumerate(races))
    return objectives_mod.DefenderSpec.from_opponent(
        {"uid": uid, "name": "D%d" % uid, "cf": {"ps": ps}, "records": records},
        mode=mode, defense_buff=buff, weight=weight, rank=rank, power=power)


def _fake_result(rates):
    """最小 ScoreResult 替身：只要 per_defender 里的 win_rate / rank_score。"""
    class _Result(object):
        pass

    result = _Result()
    result.per_defender = tuple(
        {"defender_id": "uid:%d" % (index + 1), "label": "D%d" % (index + 1),
         "win_rate": rate, "rank_score": rate, "wins": int(round(rate * 10)),
         "total": 10, "valid": 10, "errors": 0}
        for index, rate in enumerate(rates))
    result.win_rate = sum(rates) / float(len(rates)) if rates else 0.0
    result.rank_score = result.win_rate
    return result


@pytest.fixture(scope="module")
def ctx():
    if not HAVE_RESOURCES:
        pytest.skip(_RESOURCE_REASON)
    from aoqi_sim import recommend_eval as ev

    return ev.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                           offline=True)


# ---------------------------------------------------------------- 1. 锚点守阵池

def test_select_anchor_pool_strata_and_weights():
    """锚点池：分层覆盖、权重归一、层权结构与全量池一致（重标定）。"""
    import random as _random

    rng = _random.Random(2026)
    race_pool = tuple(range(7400, 7700, 10))
    specs = []
    for index in range(60):
        races = rng.sample(race_pool, 6)
        specs.append(_spec(index + 1, races,
                           weight=1.0 / float(index + 1) ** 0.5,
                           buff=(25 if index < 30 else 26), rank=index + 1,
                           power=100000 + index))
    anchor = objectives_mod.select_anchor_pool(specs, k=18, seed=42)
    assert isinstance(anchor, list) and len(anchor) == 18
    assert isinstance(anchor, objectives_mod.AnchorPool)
    assert sum(spec.weight for spec in anchor) == pytest.approx(1.0, abs=1e-6)
    strata = set(objectives_mod.defender_stratum(spec) for spec in specs)
    covered = set(objectives_mod.defender_stratum(spec) for spec in anchor)
    assert covered == strata, "分层抽样漏掉了整层：%s" % (strata - covered)

    def layer_mass(items):
        out = {}
        for spec in items:
            key = objectives_mod.defender_stratum(spec)
            out[key] = out.get(key, 0.0) + float(spec.weight)
        return out

    full = layer_mass(specs)
    anchored = layer_mass(anchor)
    total = sum(full.values())
    for key, value in full.items():
        assert anchored.get(key, 0.0) == pytest.approx(value / total, abs=1e-6), (
            "层 %s 的权重没重标定对" % (key,))
    info = anchor.info
    assert info["selected"] == 18 and info["strata"] == len(strata)
    assert info["weight_sum"] == pytest.approx(1.0, abs=1e-6)


def test_select_anchor_pool_deterministic_and_bounded():
    """同输入同输出（确定性）；k 超界 / k=0 / 空池都不炸。"""
    specs = [_spec(index + 1, (7000 + index, 7100 + index, 7200 + index),
                   weight=1.0, rank=index + 1) for index in range(12)]
    first = objectives_mod.select_anchor_pool(specs, k=6, seed=7)
    second = objectives_mod.select_anchor_pool(specs, k=6, seed=7)
    assert [spec.defender_id for spec in first] == [spec.defender_id for spec in second]
    everything = objectives_mod.select_anchor_pool(specs, k=99, seed=7)
    assert len(everything) == len(specs)
    assert sum(spec.weight for spec in everything) == pytest.approx(1.0, abs=1e-6)
    assert len(objectives_mod.select_anchor_pool(specs, k=0)) == 0
    empty = objectives_mod.select_anchor_pool([], k=10)
    assert len(empty) == 0 and empty.info["reason"] == "no_defenders"


def test_select_anchor_pool_dedupes_defender_ids():
    """同一 defender_id 出现两次时只保留一条。"""
    specs = [_spec(1, (7001, 7002)), _spec(1, (7001, 7002)),
             _spec(2, (7003, 7004)), _spec(3, (7005, 7006))]
    anchor = objectives_mod.select_anchor_pool(specs, k=4, seed=1)
    ids = [spec.defender_id for spec in anchor]
    assert len(ids) == len(set(ids))
    assert len(anchor) == 3


# ---------------------------------------------------------------- 2. MetaPoolObjective

def test_pool_metrics_weighted_rank_score_and_coverage():
    """f1 = 加权 rank_score；f2 = 0.6×覆盖 + 0.4×CVaR。"""
    specs = [_spec(1, weight=1.0), _spec(2, weight=3.0)]
    result = _fake_result([1.0, 0.2])
    metrics = objectives_mod.pool_metrics(result, specs)
    assert metrics["weighted_win_rate"] == pytest.approx(0.25 * 1.0 + 0.75 * 0.2, abs=1e-6)
    assert metrics["weighted_rank_score"] == pytest.approx(metrics["weighted_win_rate"],
                                                          abs=1e-6)
    assert metrics["coverage_70_count"] == 1
    assert metrics["coverage_70"] == pytest.approx(0.5)
    assert metrics["tail_cvar"] == pytest.approx(0.2)
    assert metrics["quality"] == pytest.approx(0.6 * 0.5 + 0.4 * 0.2)
    for key in ("weighted_rank_score", "weighted_win_rate", "coverage_70", "coverage_50",
                "tail_cvar", "wins_per_defender"):
        assert key in metrics
    sparse = objectives_mod.pool_metrics(_fake_result([1.0]), specs)
    assert sparse["coverage_70_count"] == 1
    assert sparse["coverage_70"] == pytest.approx(0.5)


def test_pool_metrics_falls_back_to_win_rate():
    """per_defender 缺 rank_score 时 f1 回退到 win_rate（不写 0）。"""
    class _Result(object):
        per_defender = ({"defender_id": "uid:1", "win_rate": 0.8, "wins": 4, "total": 5},)

    metrics = objectives_mod.pool_metrics(_Result(), [_spec(1)])
    assert metrics["weighted_rank_score"] == pytest.approx(0.8)


def test_meta_pool_objective_matrix_sign_and_values():
    """MetaPoolObjective：F 取负可直接给 pymoo，翻回来就是 (f1, f2)。"""
    class _Scorer(object):
        def score_batch(self, genomes, defenders, budget):
            return [_fake_result([1.0, 1.0]), _fake_result([0.3, 0.2])]

    specs = [_spec(1, weight=1.0), _spec(2, weight=1.0)]
    objective = objectives_mod.MetaPoolObjective(_Scorer(), specs)
    matrix, _results = objective.evaluate_batch([None, None])
    assert len(matrix) == 2 and len(matrix[0]) == 2
    positive = objective.to_positive(matrix)
    assert positive[0][0] == pytest.approx(1.0)
    assert positive[1][0] == pytest.approx(0.25)
    assert positive[0][1] == pytest.approx(1.0)
    assert positive[1][1] == pytest.approx(0.6 * 0.0 + 0.4 * 0.2)
    assert objective.n_obj == 2
    single = objectives_mod.MetaPoolObjective(_Scorer(), specs, single_objective=True)
    matrix_single, _ = single.evaluate_batch([None, None])
    assert len(matrix_single[0]) == 1 and single.n_obj == 1


# ---------------------------------------------------------------- 3. 互补阵容包

def test_select_portfolio_greedy_maximum_coverage():
    """贪心最大集合覆盖：两套互补阵的 Oracle 覆盖必须显著高于单套最佳。"""
    specs = [_spec(index + 1, weight=1.0 / float(index + 1) ** 0.5) for index in range(6)]
    candidates = [
        {"label": "A", "formation_code": "CODE_A", "win_rates": [1, 1, 1, 0, 0, 0]},
        {"label": "B", "formation_code": "CODE_B", "win_rates": [0, 0, 0, 1, 1, 1]},
        {"label": "C", "formation_code": "CODE_C", "win_rates": [1, 1, 1, 0, 0, 0]},
    ]
    portfolio = objectives_mod.select_portfolio(candidates, specs, k=2, threshold=0.70)
    labels = [entry["label"] for entry in portfolio["selected"]]
    assert labels == ["A", "B"], "贪心最大覆盖挑错了：%s" % (labels,)
    assert portfolio["single_best_coverage_70"] == pytest.approx(0.5)
    assert portfolio["portfolio_oracle_coverage_70"] == pytest.approx(1.0)
    assert portfolio["coverage_gain_pp"] == pytest.approx(50.0)
    assert portfolio["oracle_gain_pp"] > 0
    assert portfolio["single_best_weighted_wr"] < portfolio["portfolio_oracle_weighted_wr"]
    first, second = portfolio["selected"]
    assert first["marginal_coverage_gain"] == 3
    assert second["marginal_coverage_gain"] == 3
    assert second["unique_cover_count"] == 3
    assert portfolio["per_defender_best"]
    assert all(item["covered"] for item in portfolio["per_defender_best"])


def test_select_portfolio_k_and_no_gain():
    """k=3 时若没有第三套能提升，就只选 2 套；k=0 返回空。"""
    specs = [_spec(index + 1) for index in range(4)]
    candidates = [
        {"label": "A", "win_rates": [1, 1, 0, 0]},
        {"label": "B", "win_rates": [0, 0, 1, 1]},
        {"label": "C", "win_rates": [1, 1, 0, 0]},
    ]
    portfolio = objectives_mod.select_portfolio(candidates, specs, k=3, threshold=0.70)
    assert portfolio["selected_count"] == 2
    assert len(portfolio["selected"]) == 2
    empty = objectives_mod.select_portfolio(candidates, specs, k=0)
    assert empty["selected_count"] == 0 and empty["selected"] == []
    only = objectives_mod.select_portfolio(candidates[:1], specs, k=2, threshold=0.70)
    assert only["selected_count"] == 1
    assert only["coverage_gain_pp"] == pytest.approx(0.0)


def test_select_portfolio_single_best_is_weighted_best():
    """single_best_* 必须是「加权通吃最好」的那一套，不是第一套。"""
    specs = [_spec(1, weight=9.0), _spec(2, weight=1.0)]
    candidates = [
        {"label": "weak", "win_rates": [0.5, 1.0]},
        {"label": "strong", "win_rates": [1.0, 0.0]},
    ]
    portfolio = objectives_mod.select_portfolio(candidates, specs, k=1, threshold=0.70)
    assert portfolio["single_best_label"] == "strong"
    assert portfolio["single_best_weighted_wr"] == pytest.approx(0.9)


# ---------------------------------------------------------------- 4. 行为描述符

@need_resources
def test_behavior_descriptor_range_and_separation(ctx):
    """BD 值域 [0,1]×[0,1]，且不同体系 / 不同节奏的阵容能被分开。"""
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    model = ConstraintModel(ctx["src"], ctx["roster"], SolverConstraints(mode="ranked"))
    try:
        genomes = model.sample_diverse(8, seed=2026)
        assert len(genomes) >= 4, "CP-SAT 采样太少，无法测 BD"
        descriptors = []
        for genome in genomes:
            descriptor = ribs_mod.compute_behavior_descriptor(
                genome, ctx["src"], ctx["roster"])
            assert isinstance(descriptor, tuple) and len(descriptor) == 2
            for value in descriptor:
                assert 0.0 <= float(value) <= 1.0, "BD 越界：%r" % (descriptor,)
            descriptors.append(descriptor)
        cells = set((round(a * 5), round(b * 4)) for a, b in descriptors)
        assert len(cells) >= 2, "8 套采样全落进同一格，BD 没有区分度"
        again = ribs_mod.compute_behavior_descriptor(genomes[0], ctx["src"], ctx["roster"])
        assert again == descriptors[0]

        class _Fast(object):
            first_side_rate = 1.0
            avg_rounds = 2.0

        class _Slow(object):
            first_side_rate = 0.0
            avg_rounds = 20.0

        fast = ribs_mod.compute_behavior_descriptor(genomes[0], ctx["src"], ctx["roster"],
                                                    score_result=_Fast())
        slow = ribs_mod.compute_behavior_descriptor(genomes[0], ctx["src"], ctx["roster"],
                                                    score_result=_Slow())
        assert fast[1] > slow[1], "先手/回合节奏没有体现在轴 1 上"
    finally:
        model.close()


def test_behavior_descriptor_handles_missing_data():
    """缺数据（空基因组）时 BD 仍然是合法值，绝不抛。"""
    from aoqi_sim.solver.genome import LineupGenome

    empty = LineupGenome()
    descriptor = ribs_mod.compute_behavior_descriptor(empty, {}, {})
    assert len(descriptor) == 2
    for value in descriptor:
        assert 0.0 <= float(value) <= 1.0
    assert ribs_mod._clip01(float("nan")) == 0.0
    assert ribs_mod._clip01(None) == 0.0
    assert ribs_mod._clip01(-3) == 0.0
    assert ribs_mod._clip01(9) == 1.0


# ---------------------------------------------------------------- 5. GridArchive / 配置

@need_ribs
def test_grid_archive_register_and_stats():
    """GridArchive 登记：新格 / 同格提升 / 同格不变 三种状态与 stats 字段。"""
    from aoqi_sim.solver.genome import LineupGenome

    config = ribs_mod.PyribsSolverConfig(grid_dims=(3, 2))
    archive = ribs_mod.QualityArchive(config)
    genome_a = LineupGenome(slots=(7001, 7002, 7003, None, None, None, None, None, None))
    genome_b = LineupGenome(slots=(7011, 7012, 7013, None, None, None, None, None, None))
    assert archive.register(genome_a, 0.3, (0.1, 0.1)) is True
    assert archive.register(genome_b, 0.5, (0.9, 0.9)) is True
    assert archive.register(genome_a, 0.2, (0.1, 0.1)) is False
    assert archive.register(genome_a, 0.9, (0.1, 0.1)) is True
    stats = archive.stats()
    assert stats["num_elites"] == 2
    assert stats["cells"] == 6
    assert stats["coverage"] == pytest.approx(2.0 / 6.0)
    assert stats["obj_max"] == pytest.approx(0.9)
    assert stats["qd_score"] == pytest.approx(0.9 + 0.5)
    assert stats["grid_dims"] == [3, 2]
    elites = archive.elites()
    assert len(elites) == 2
    assert elites[0]["objective"] == pytest.approx(0.9)
    assert archive.registry.genome_at([0.0]) is not None






def test_calibrate_anchor_pool_matches_pool_difficulty():
    """难度校准：锚点池的难度分档分布 ≈ 全量池，且权重归一。"""
    from aoqi_sim.solver import objectives as ob

    specs = [_spec(index + 1, (7000 + index, 7100 + index), weight=1.0, rank=index + 1)
             for index in range(12)]
    anchor = ob.select_anchor_pool(specs, k=6, seed=1)

    class _Scorer(object):
        """假打分器：按 defender_id 造一个「越靠后越难打」的胜率谱。"""

        def score_batch(self, genomes, defenders, budget):
            result = _FakeResult()
            rates = []
            for index, spec in enumerate(defenders):
                rates.append({"defender_id": spec.defender_id, "label": spec.label,
                              "win_rate": max(0.0, 1.0 - 0.1 * index),
                              "rank_score": max(0.0, 1.0 - 0.1 * index),
                              "wins": 1, "total": 1})
            result.per_defender = tuple(rates)
            return [result for _ in genomes]

    class _FakeResult(object):
        per_defender = ()

    probes = [object(), object()]
    from aoqi_sim.solver.scorer import EvalBudget

    calibrated, info = ob.calibrate_anchor_pool(
        specs, anchor, probes, _Scorer(), EvalBudget(seeds=(0,)))
    assert info["enabled"] is True
    assert info["probes"] == 2
    assert len(calibrated) == len(anchor)
    assert sum(spec.weight for spec in calibrated) == pytest.approx(1.0, abs=1e-6)
    # 全量池 4 档都应有代表（假打分器造出的难度谱是均匀的）
    pool_buckets = info["pool_difficulty"] or {}
    anchor_buckets = info["anchor_difficulty"] or {}
    assert pool_buckets and anchor_buckets
    assert sum(int(value) for value in anchor_buckets.values()) == len(calibrated)
    # 每一档都不该是 0（除非该档在全量池里本来就没有条数）
    for key, count in pool_buckets.items():
        if int(count) > 0:
            assert int(anchor_buckets.get(key) or 0) >= 1, "难度档 %s 没有代表" % key


def test_calibrate_anchor_pool_degrades_gracefully():
    """没有 probe / 打分失败时原样返回锚点（不改变既有行为）。"""
    from aoqi_sim.solver import objectives as ob
    from aoqi_sim.solver.scorer import EvalBudget

    specs = [_spec(index + 1, (7000 + index,), rank=index + 1) for index in range(6)]
    anchor = ob.select_anchor_pool(specs, k=3, seed=1)
    empty, info = ob.calibrate_anchor_pool(specs, anchor, [], None, EvalBudget(seeds=(0,)))
    assert info["enabled"] is False and info["reason"] == "no_probes"
    assert [spec.defender_id for spec in empty] == [spec.defender_id for spec in anchor]

    class _Boom(object):
        def score_batch(self, *_args, **_kwargs):
            raise RuntimeError("打分器炸了")

    same, info2 = ob.calibrate_anchor_pool(specs, anchor, [object()], _Boom(),
                                           EvalBudget(seeds=(0,)))
    assert info2["enabled"] is False
    assert info2["reason"].startswith("score_failed")
    assert [spec.defender_id for spec in same] == [spec.defender_id for spec in anchor]


def test_warm_budgets_spread_over_anchor_pool():
    """守阵迁移名额按锚点权重分配，且每条锚点至少 1 套（不挤在同一类守阵上）。"""
    from aoqi_sim.solver import runner

    specs = [_spec(index + 1, weight=weight, rank=index + 1)
             for index, weight in enumerate([4.0, 2.0, 1.0, 0.5, 0.25])]
    budgets = runner._warm_budgets(specs, 30)
    assert len(budgets) == len(specs)
    assert sum(count for _spec_item, count in budgets) == 30
    assert all(count >= 1 for _spec_item, count in budgets), "有权重的锚点都要有代表"
    # 权重大的锚点拿到的名额不少于权重小的
    counts = [count for _spec_item, count in budgets]
    assert counts[0] >= counts[-1]
    # 名额不够分时按顺序给前几个，其余 0（不崩）
    short = runner._warm_budgets(specs, 2)
    assert [count for _spec_item, count in short] == [1, 1, 0, 0, 0]
    # 总名额 0 / 空锚点池：空列表
    assert runner._warm_budgets(specs, 0) == []
    assert runner._warm_budgets([], 10) == []


def test_fine_pool_factor_and_max():
    """精评候选池 = FINE_POOL_FACTOR × fine_top_k（含上限），保证组合器有材料可挑。"""
    from aoqi_sim.solver import engine_pyribs

    assert engine_pyribs.FINE_POOL_FACTOR > 1
    assert engine_pyribs.FINE_POOL_MAX >= 20
    fast = engine_pyribs.PyribsSolverConfig.from_preset("fast")
    expected = max(fast.fine_top_k,
                   min(engine_pyribs.FINE_POOL_MAX,
                       int(round(fast.fine_top_k * engine_pyribs.FINE_POOL_FACTOR))))
    assert expected > fast.fine_top_k
    assert expected <= engine_pyribs.FINE_POOL_MAX


def test_pyribs_config_presets_and_seed_redline():
    """三档预设的字段口径；holdout 与搜索期种子重叠必抛（设计规格 §7 红线）。"""
    fast = ribs_mod.PyribsSolverConfig.from_preset("fast")
    standard = ribs_mod.PyribsSolverConfig.from_preset("standard")
    deep = ribs_mod.PyribsSolverConfig.from_preset("deep")
    assert fast.grid_dims == (5, 4)
    assert standard.grid_dims == (6, 5)
    assert deep.grid_dims == (7, 6)
    assert fast.portfolio_size == 3 and standard.portfolio_size == 3
    assert standard.anchor_size == 18
    assert fast.fine_top_k < standard.fine_top_k < deep.fine_top_k
    coarse, fine = standard.stage_seeds()
    assert fine[:len(coarse)] == coarse
    with pytest.raises(ValueError):
        ribs_mod.PyribsSolverConfig(holdout_seeds=5, holdout_seed_start=1).search_seeds()
    safe = ribs_mod.PyribsSolverConfig(holdout_seeds=5, holdout_seed_start=1000)
    search, holdout = safe.search_seeds()
    assert not (set(search) & set(holdout))
    assert holdout == [1000, 1001, 1002, 1003, 1004]
    with pytest.raises(ValueError):
        ribs_mod.PyribsSolverConfig.from_preset("nope")
    assert ribs_mod.PyribsSolverConfig(portfolio_size=5).validate().portfolio_size == 5
    with pytest.raises(ValueError):
        ribs_mod.PyribsSolverConfig(portfolio_size=7).validate()
    with pytest.raises(ValueError):
        ribs_mod.PyribsSolverConfig(grid_dims=(0, 3)).validate()


# ---------------------------------------------------------------- 6. 端到端：MAP-Elites

@need_ribs
@need_resources
def test_pyribs_end_to_end_archive_and_legal(ctx):
    """端到端：网格被填充、QD-score 上升、候选 100% 合法、种子不交、红线完整。"""
    from aoqi_sim import lineup as lineup_mod
    from aoqi_sim.solver import runner

    report = runner.solve_pool(
        context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="rank",
        max_opponents=6, solver="map_elites", preset="fast", workers=1,
        anchor_size=6, portfolio_size=3, top=3, grid_dims=(4, 3), template_max=10,
        iterations=1, batch_size=6, fine_top_k=4, coarse_seeds=1, fine_seeds=2,
        max_sim_calls=260)
    assert report["ok"] is True
    assert report["target"] == "pool"
    archive = report["archive_summary"]
    assert archive["enabled"] is True
    assert archive["cells"] == 12
    assert archive["num_elites"] >= 1
    assert float(archive["qd_score"]) > 0.0
    assert 0.0 <= float(archive["coverage"]) <= 1.0
    from aoqi_sim import arena_config

    assert report["redlines"] == list(arena_config.REDLINES)
    assert report["disclaimers"] == list(arena_config.DISCLAIMERS)
    assert report["wilson_reference_only"] is True
    for key in ("sim_calls", "cache_hits", "shm_enabled", "solver_backend"):
        assert key in report["evaluation"]
    assert report["evaluation"]["solver_backend"] == "map_elites"
    assert report["evaluation"]["sim_calls"] <= 260
    anchor = report["anchor_pool"]
    assert anchor["anchor_size"] <= 6 and anchor["pool_size"] == 6
    assert report["ranking"], "没搜出任何候选"
    for row in report["ranking"]:
        code = row["formation_code"]
        assert code and code.endswith("LEGEND")
        errors = list(lineup_mod._validate_decoded_formation(
            ctx["src"], code, ctx["roster"], None, warnings=[], mode="ranked"))
        assert errors == [], "候选不合法：%s" % ("；".join(errors),)
    portfolio = report["portfolio"]
    assert portfolio["opponents"] == 6
    assert portfolio["selected_count"] >= 1
    assert "coverage_gain_pp" in portfolio and "oracle_gain_pp" in portfolio
    assert portfolio["portfolio_oracle_coverage_70"] >= portfolio["single_best_coverage_70"]
    assert report["best_single"]["formation_code"] == report["ranking"][0]["formation_code"]
    # 每一套入选的互补阵都必须**自带阵型代码**（否则组合器/CLI 只能拿到 None）
    for entry in portfolio["selected"]:
        assert entry["formation_code"], "互补阵容包缺阵型代码：%r" % (entry,)
        assert entry["formation_code"].endswith("LEGEND")


@need_ribs
@need_resources
def test_pyribs_holdout_seeds_disjoint(ctx):
    """holdout 与搜索期种子严格不交；报告里的 holdout 块用的是独立种子。"""
    from aoqi_sim.solver import runner

    report = runner.solve_pool(
        context=ctx, capture_dir=CAPTURE, mode="ranked", max_opponents=4,
        solver="map_elites", preset="fast", workers=1, anchor_size=4, top=2,
        grid_dims=(3, 2), iterations=1, batch_size=4, fine_top_k=3, template_max=10,
        coarse_seeds=1, fine_seeds=2, holdout_seeds=2, holdout_seed_start=5000,
        max_sim_calls=200)
    holdout = report["holdout"]
    assert holdout and holdout["enabled"] is True
    seeds = holdout["seeds"]
    assert seeds == [5000, 5001]
    search = report["search"]["coarse_seeds"] + report["search"]["fine_seeds"]
    assert not (set(seeds) & set(search)), "holdout 种子与搜索期种子重叠"
    assert holdout["rows"]
    assert "weighted_win_rate" in holdout["rows"][0]
    if holdout.get("portfolio"):
        assert holdout["portfolio"]["opponents"] == 4


# ---------------------------------------------------------------- 7. solve_pool（两种后端）

@need_ribs
@need_resources
def test_solve_pool_map_elites(ctx):
    """solve_pool(solver="map_elites") 返回结构完整、口径与 sweep 兼容。"""
    from aoqi_sim.solver import runner

    report = runner.solve_pool(
        context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="power",
        max_opponents=5, solver="pyribs", preset="fast", workers=1, anchor_size=5,
        top=2, grid_dims=(3, 2), iterations=1, batch_size=4, fine_top_k=3,
        coarse_seeds=1, fine_seeds=2, max_sim_calls=200, template_max=10)
    assert report["target"] == "pool"
    assert report["weight_mode"] == "power"
    assert report["total_opponents"] == 5
    for key in ("best_single", "ranking", "candidates", "portfolio", "archive_summary",
                "anchor_pool", "evaluation", "coverage_summary", "redlines",
                "disclaimers", "wilson_reference_only"):
        assert key in report, "报告缺字段 %s" % key
    assert report["portfolio"]["opponents"] == 5
    row = report["ranking"][0]
    for key in ("weighted_winrate", "coverage_70", "coverage_50", "wilson_lower",
                "wilson_upper", "formation_code", "lineup"):
        assert key in row, "排行行缺字段 %s" % key


@need_solver
@need_resources
def test_solve_pool_pymoo_backend(ctx):
    """solve_pool(solver="pymoo")：锚点池上跑 NSGA-II，再全量精评 + 互补包。"""
    from aoqi_sim.solver import runner

    report = runner.solve_pool(
        context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="rank",
        max_opponents=5, solver="pymoo", preset="fast", workers=1, anchor_size=5,
        top=2, iterations=1, pop_size=6, n_gen=1, fine_top_k=3, coarse_seeds=1,
        fine_seeds=2, max_sim_calls=220, template_max=10)
    assert report["ok"] is True
    assert report["evaluation"]["solver_backend"] == "pymoo"
    assert report["ranking"]
    assert report["portfolio"]["opponents"] == 5
    assert report["wilson_reference_only"] is True
    assert report["redlines"] and report["disclaimers"]


def test_solve_pool_rejects_bad_solver():
    """非法 solver 立刻抛 ValueError（中文原因），不做无谓的资源加载。"""
    from aoqi_sim.solver import runner

    with pytest.raises(ValueError):
        runner.solve_pool(capture_dir=CAPTURE, solver="nope")
    assert runner.resolve_pool_solver(None) == "map_elites"
    assert runner.resolve_pool_solver("pyribs") == "map_elites"
    assert runner.resolve_pool_solver("PYMOO") == "pymoo"


# ---------------------------------------------------------------- 9. 回归：P0/P1 缺陷修复

def test_diverse_elites_picks_farthest_and_highest():
    """P0-4：`_diverse_elites` 第 2 段必须选**距离最远、目标分最高**的候选。

    旧写法 `key = (-distance, -objective, index)` 配 `key > best[0]` 等价于取 `-distance`
    最大 = distance **最小**（最雷同），且 `-objective` 最大 = 目标分**最低**的候选。
    """

    def genome(races):
        slots = [None] * 9
        for index, race in enumerate(races):
            slots[index] = race
        return ribs_mod.LineupGenome(slots=tuple(slots))

    # 第 1 段只会留下一个行为格（cell 全是 0），第 2 段补 3 套。
    base = genome((7400, 7401, 7402))
    near = genome((7400, 7401, 7403))          # 与 base 距离 1/4，分最低
    mid = genome((7400, 7500, 7501))            # 距离大一些
    far = genome((7600, 7601, 7602))            # 与 base 完全不重叠，分最高
    elites = [
        {"genome": base, "objective": 0.60, "descriptor": (0.1, 0.1), "cell": 0},
        {"genome": near, "objective": 0.01, "descriptor": (0.1, 0.1), "cell": 0},
        {"genome": mid, "objective": 0.50, "descriptor": (0.1, 0.1), "cell": 0},
        {"genome": far, "objective": 0.90, "descriptor": (0.1, 0.1), "cell": 0},
    ]
    picked = ribs_mod._diverse_elites(elites, 3)
    assert len(picked) == 3
    signatures = [item["genome"].signature() for item in picked]
    # 第 1 段按行为格留一套（这里只有一个格 → 目标分最高的 far）；
    # 第 2 段按「距离最远、目标分最高」贪心补：剩下里 base 分最高且离 far 最远
    assert signatures[0] == far.signature()
    assert signatures[1] == base.signature(), (
        "第 2 段没有选距离最远/分最高的候选：%r" % (signatures,))
    assert near.signature() not in signatures, (
        "最雷同（距离最小）且分最低的候选不该被贪心选中")


class _CountingSharedPool(object):
    """假共享池：记录 `submit` 次数与每次提交的 job 数，回包结构与真池同构。"""

    def __init__(self):
        self.bans = None
        self.submits = []

    def submit(self, jobs):
        jobs = list(jobs)
        self.submits.append(jobs)
        out = []
        for job in jobs:
            out.append({"index": job["index"], "defender_id": job.get("defender_id"),
                        "runs": [{"seed": seed, "winner": 0, "rounds": 6,
                                  "reason": None, "alive": 6, "unsupported": 0,
                                  "unsupported_unique": 0, "unsupported_samples": [],
                                  "max_round_hit": False, "error": None}
                                 for seed in job.get("seeds") or ()]})
        return out

    def summary(self):
        return {"shared_pool": True, "submits": len(self.submits)}

    def close(self):
        return None


class _Handle(object):
    """`SharedPoolHandle` 的替身：只暴露 `shared` / `defender` / 场景与模式。"""

    def __init__(self, shared, defender, scene_name="排位赛", mode=None):
        self.shared = shared
        self.defender = defender
        self.defender_id = str(defender.defender_id)
        self.scene_name = scene_name
        self.mode = mode

    def use_context(self, *args, **kwargs):
        return self

    def share_context(self, *args, **kwargs):
        return self

    def prepare(self):
        return self

    def evaluate(self, jobs, target=None, stage=None):
        raise AssertionError("扁平路径下不应再逐守阵 evaluate")

    def worker_summary(self):
        return {}

    def close(self):
        return None


class _StubCache(object):
    """`DefenderCache` 的替身：共享池/预算用例不需要真的装配守阵（那要几十秒）。"""

    def __init__(self, *args, **kwargs):
        self.affix = 0


class _StubContext(dict):
    """`SimulatorScorer` 需要的最小上下文：不加载官方资源。"""

    def __init__(self):
        dict.__init__(self, {"src": {}, "roster": {}, "cache_dir": None,
                             "program_dir": None, "roster_path": None,
                             "offline": True, "plugins": {}})


def test_shared_pool_flattened_batch_single_submit():
    """P1-8：多守阵共享池一次 `submit` 跑完所有 (候选 x 守阵) jobs，结果逐字段等价。"""
    shared = _CountingSharedPool()
    specs = [_spec(1, (7400, 7401, 7402)), _spec(2, (7403, 7404, 7405)),
             _spec(3, (7406, 7407, 7408))]
    handles = dict((str(spec.defender_id), _Handle(shared, spec)) for spec in specs)
    original_cache = _eval_mod.DefenderCache
    _eval_mod.DefenderCache = _StubCache
    try:
        scorer = scorer_mod.SimulatorScorer(
            _StubContext(), specs, workers=4, pool_factory=lambda config, workers:
            handles[str(config["defender_id"])],
            code_fn=lambda genome: "CODE-%s" % (genome.signature()[:6],))
        genomes = [ribs_mod.LineupGenome(
            slots=(index + 1, None, None, None, None, None, None, None, None))
            for index in range(3)]
        results = scorer.score_batch(genomes, specs,
                                     scorer_mod.EvalBudget(seeds=(0, 1), stage="search"))
    finally:
        _eval_mod.DefenderCache = original_cache
    assert len(shared.submits) == 1, (
        "多守阵应合并成一次 submit，实际提交了 %d 次" % (len(shared.submits),))
    assert len(shared.submits[0]) == len(specs) * len(genomes), (
        "展平后的 job 数应为 M x K = %d，实际 %d"
        % (len(specs) * len(genomes), len(shared.submits[0])))
    assert scorer.sim_calls == len(specs) * len(genomes) * 2
    for result in results:
        assert len(result.per_defender) == len(specs)
        assert all(entry["total"] == 2 for entry in result.per_defender)
        assert result.stats.get("total") == 2


def test_holdout_includes_portfolio_members_and_per_defender():
    """P0-5：`_holdout` 必须把 `portfolio["selected"]` 全部成员纳入评估，
    并在每行保留 `metrics` / `per_defender`，让组合器在 holdout 上算出真实逐守阵覆盖率。
    """
    specs = [_spec(index + 1, (7400 + 10 * index, 7401 + 10 * index, 7402 + 10 * index))
             for index in range(4)]
    finalists = []
    for index in range(12):
        genome = ribs_mod.LineupGenome(
            slots=(7400 + index, 7401 + index, 7402 + index, None, None, None,
                   None, None, None))
        finalists.append({"rank": index + 1, "genome": genome,
                          "signature": genome.signature(), "metrics": {},
                          "score": None, "formation_code": "CODE%d" % index})
    # 第 2 套互补阵在第 11 名（远在 finalists[:10] 之外）
    portfolio = {"selected": [{"index": 0}, {"index": 11}]}

    class _Target(object):
        """按 signature 返回不同胜率的假打分器（第 11 名在第 3/4 条守阵上更强）。"""

        source = "fake"

        def __init__(self):
            self.batches = []

        def score_batch(self, genomes, defenders, budget):
            self.batches.append((len(genomes), budget.stage))
            out = []
            for genome in genomes:
                signature = genome.signature()
                elite = signature == finalists[11]["signature"]
                per = []
                for position, spec in enumerate(defenders):
                    if elite:
                        rate = 1.0 if position >= 2 else 0.0
                    else:
                        rate = 0.9 if position < 2 else 0.1
                    per.append({"defender_id": spec.defender_id, "label": spec.label,
                                "weight": spec.weight, "win_rate": rate,
                                "rank_score": rate, "wins": int(rate * 10), "total": 10,
                                "valid": 10, "errors": 0})
                result = scorer_mod.ScoreResult(
                    genome=genome, signature=signature, stats={"valid": 1, "total": 10},
                    rank_score=sum(item["rank_score"] for item in per) / len(per),
                    win_rate=sum(item["win_rate"] for item in per) / len(per))
                result.per_defender = tuple(per)
                out.append(result)
            return out

    target = _Target()
    config = ribs_mod.PyribsSolverConfig(preset="fast", portfolio_size=2,
                                         max_rounds=20)
    block = ribs_mod._holdout(finalists, [1000, 1001], target, specs, config,
                              portfolio=portfolio)
    assert block["enabled"] is True
    signatures = [row["signature"] for row in block["rows"]]
    assert finalists[11]["genome"].signature() in signatures, (
        "互补阵容包的第 2 套没有被纳入 holdout（仍只验 finalists[:10]）")
    assert block["portfolio_included"] == 1
    assert target.batches[-1] == (11, "holdout")
    for row in block["rows"]:
        assert "metrics" in row and row["metrics"], "holdout 行缺 metrics"
        assert row["per_defender"], "holdout 行缺 per_defender"
        assert len(row["per_defender"]) == len(specs)
    # 组合覆盖率必须是**逐守阵**算出来的真数（不是残池上的假数）
    holdout_portfolio = block["portfolio"]
    assert holdout_portfolio["opponents"] == len(specs)
    # 第 1 套只覆盖前 2 条守阵、第 2 套（原第 11 名）只覆盖后 2 条 → 互补包应两套都选
    assert holdout_portfolio["selected_count"] >= 1
    assert holdout_portfolio["single_best_coverage_70"] == pytest.approx(0.5)
    assert holdout_portfolio["portfolio_oracle_coverage_70"] >= 0.5
    if holdout_portfolio["selected_count"] == 2:
        assert holdout_portfolio["portfolio_oracle_coverage_70"] == pytest.approx(1.0)
        assert holdout_portfolio["coverage_gain_pp"] == pytest.approx(50.0)


def test_pyribs_portfolio_size_accepts_five():
    """P1-9：`portfolio_size` 上限统一到 6（与 `recommend_jobs.PORTFOLIO_SIZE_RANGE` 一致）。"""
    from aoqi_sim import recommend_jobs

    assert recommend_jobs.PORTFOLIO_SIZE_RANGE == (1, 6)
    assert ribs_mod.PORTFOLIO_SIZE_MAX == 6
    assert ribs_mod.PyribsSolverConfig(portfolio_size=5).validate().portfolio_size == 5
    assert ribs_mod.PyribsSolverConfig(portfolio_size=6).validate().portfolio_size == 6
    with pytest.raises(ValueError):
        ribs_mod.PyribsSolverConfig(portfolio_size=7).validate()
    with pytest.raises(ValueError):
        ribs_mod.PyribsSolverConfig(portfolio_size=0).validate()
    # runner 的池层口径同样放行 1..6
    from aoqi_sim.solver import runner

    def pool_config(portfolio_size):
        return runner._pool_config(
            "map_elites", "fast", 5, portfolio_size, None, None, None, 0, 0, 1000,
            False, None, None, None, None, 1, None, None, (3, 2), None, None)

    assert pool_config(5)["portfolio_size"] == 5
    assert pool_config(6)["portfolio_size"] == 6
    with pytest.raises(ValueError):
        pool_config(7)


# ---------------------------------------------------------------- 8. sweep 集成 + CLI

@need_ribs
@need_resources
def test_recommend_sweep_solver_integration(ctx):
    """sweep(..., solver="map_elites") 返回结构兼容旧版（顶层键齐全）。"""
    from aoqi_sim import arena_config
    from aoqi_sim import recommend_sweep as sweep_mod

    result = sweep_mod.sweep(
        context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="rank",
        seeds=1, workers=1, solver="map_elites", preset="fast", max_opponents=4,
        anchor_size=4, top_k=2,
        solver_options={"iterations": 1, "batch_size": 4, "fine_top_k": 3,
                        "fine_seeds": 2, "max_sim_calls": 200, "grid_dims": (3, 2),
                        "template_max": 10})
    for key in ("ok", "mode", "weight_mode", "total_opponents", "ranking", "candidates",
                "portfolio", "coverage_summary", "wilson_reference_only", "redlines",
                "disclaimers", "weight_info", "params", "elapsed_s"):
        assert key in result, "sweep 结果缺字段 %s" % key
    assert result["solver_backend"] == "map_elites"
    assert result["redlines"] == list(arena_config.REDLINES)
    assert result["disclaimers"] == list(arena_config.DISCLAIMERS)
    assert result["wilson_reference_only"] is True
    assert result["weight_label"] == sweep_mod.WEIGHT_LABELS["rank"]
    assert result["ranking"] and result["ranking"][0]["formation_code"]
    text = sweep_mod.format_report(result, top=1)
    assert "模拟参考" in text
    assert arena_config.REDLINE_PROGRESSION in text


def test_sweep_solver_alias_resolution():
    """2026-12-07：legacy 后端已删除，空值/NULL 落到默认 pymoo；池别名归一仍保留。"""
    from aoqi_sim import recommend_sweep as sweep_mod

    assert sweep_mod.resolve_sweep_solver(None) == sweep_mod.DEFAULT_SOLVER
    assert sweep_mod.resolve_sweep_solver("") == sweep_mod.DEFAULT_SOLVER
    assert sweep_mod.resolve_sweep_solver("map_elites") == "map_elites"
    assert sweep_mod.resolve_sweep_solver("pyribs") == "map_elites"
    assert sweep_mod.resolve_sweep_solver("pymoo_ga") == "pymoo_ga"
    with pytest.raises(sweep_mod.SweepError):
        sweep_mod.resolve_sweep_solver("nope")


@need_ribs
@need_resources
def test_cli_target_pool_smoke(tmp_path):
    """CLI 冒烟：--target pool 打印单套最佳 + 互补包 + Oracle 提升 + 两条红线。"""
    here = os.path.join(ROOT, "tools")
    if here not in sys.path:
        sys.path.insert(0, here)
    import solve_pvp

    output = tmp_path / "pool.json"
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = solve_pvp.main([
            "--target", "pool", "--solver", "map_elites", "--mode", "ranked",
            "--weight-mode", "rank", "--max-opponents", "4", "--anchor-size", "4",
            "--portfolio-size", "3", "--preset", "fast", "-j", "1", "--top", "2",
            "--iterations", "1", "--batch-size", "4", "--quiet",
            "--json-out", str(output),
            # 2026-12-09：CLI 默认会往 <仓库>/data/pvp_experience 追加经验记录，
            # 跑单测必须显式关掉，否则会把测试样本写进生产经验池。
            "--no-experience-log",
        ])
    text = stream.getvalue()
    assert code in (0, 2), "CLI 退出码异常：%s" % code
    assert "PVP 环境池求解器" in text
    assert "单套最强通吃阵" in text
    assert "互补阵容包" in text or "Oracle 联合覆盖" in text
    assert "模拟参考，不承诺真实胜率" in text
    assert "星灵/星神/养成方案不随阵型代码自动同步" in text
    payload = json.loads(output.read_text(encoding="utf-8"))
    for key in ("best_single", "portfolio", "archive_summary", "anchor_pool",
                "evaluation", "wilson_reference_only", "redlines", "disclaimers"):
        assert key in payload, "CLI JSON 缺字段 %s" % key
    assert payload["wilson_reference_only"] is True
    assert payload["redlines"] and payload["disclaimers"]


@need_ribs
@need_resources
def test_cli_pool_rejects_single_only_backend():
    """`--solver legacy` 已从 CLI 白名单彻底移除：argparse 直接拒绝（SystemExit 2）。

    2026-12-07 旧版局部搜索整体删除后，`tools/solve_pvp.py` 的 `--solver` 只列新求解器；
    传 legacy 会在**解析阶段**就被 argparse 拒掉（退出码 2），而不是跑到 main 里再返回 1。
    这里同时接受「解析期 SystemExit(2)」与「main 返回 1/2」两种落点，锁住的是**语义**：
    绝不静默接受 legacy 并假装能跑。
    """
    here = os.path.join(ROOT, "tools")
    if here not in sys.path:
        sys.path.insert(0, here)
    import solve_pvp

    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        try:
            code = solve_pvp.main(["--target", "pool", "--solver", "legacy"])
        except SystemExit as exc:
            code = int(exc.code or 0)
    assert code in (1, 2), "legacy 不应被接受（退出码 %r）" % (code,)
    text = stream.getvalue()
    assert ("环境池" in text) or ("invalid choice" in text) or ("legacy" in text), text


@need_ribs
@need_resources
def test_cli_single_rejects_pool_only_backend():
    """--target single --solver map_elites 明确拒绝（给正确的提示）。"""
    here = os.path.join(ROOT, "tools")
    if here not in sys.path:
        sys.path.insert(0, here)
    import solve_pvp

    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = solve_pvp.main(["--target", "single", "--solver", "map_elites"])
    assert code == 1
    assert "--target pool" in stream.getvalue()


def test_shared_worker_lru_cache_bounded_for_large_pool(monkeypatch):
    """D2 回归：184 条全量池下 Worker 内 caches/inputs 严格按 LRU 封顶，防止 OOM。"""
    from aoqi_sim import recommend_eval as eval_mod

    ribs_mod.shared_worker_init({"context": {"src": {}, "roster": {}, "plugins": {}},
                                 "bans": None})
    monkeypatch.setattr(eval_mod, "DefenderCache",
                        lambda ctx, opp, scene, mode=None: _StubCache())
    monkeypatch.setattr(eval_mod, "build_input",
                        lambda cache, code, affix, mode=None, bans=None: ({"code": code}, []))
    monkeypatch.setattr(eval_mod, "run_seeds",
                        lambda inp, seeds, plugins, max_rounds=None: [
                            {"seed": int(s), "winner": 0, "rounds": 5, "reason": None,
                             "alive": 6, "unsupported": 0, "unsupported_unique": 0,
                             "unsupported_samples": [], "max_round_hit": False,
                             "error": None} for s in seeds])
    total = max(ribs_mod.SHARED_CACHE_LIMIT, ribs_mod.SHARED_INPUT_LIMIT) + 25
    for idx in range(total):
        reply = ribs_mod.shared_worker_eval({
            "index": idx, "defender_id": "d:%d" % idx, "defender": {},
            "scene": "排位赛", "mode": None, "code": "CODE-%d" % idx,
            "affix": 0, "seeds": [0], "max_rounds": 20,
        })
        assert len(reply["runs"]) == 1
    state = ribs_mod._SHARED_WORKER
    assert len(state["caches"]) <= ribs_mod.SHARED_CACHE_LIMIT
    assert len(state["inputs"]) <= ribs_mod.SHARED_INPUT_LIMIT


@need_ribs
@need_resources
def test_solve_pool_accepts_mode_all(ctx):
    """D1 回归：solve_pool(mode='all') 不再被 arena_config.normalize_mode 误拒。"""
    from aoqi_sim.solver import runner

    report = runner.solve_pool(
        context=ctx, capture_dir=CAPTURE, mode="all", weight_mode="rank",
        max_opponents=4, solver="map_elites", preset="fast", workers=1,
        anchor_size=4, portfolio_size=2, top=2, grid_dims=(3, 2), template_max=6,
        iterations=1, batch_size=4, fine_top_k=3, coarse_seeds=1, fine_seeds=1,
        max_sim_calls=60)
    assert report["ok"] is True
    assert report["total_opponents"] == 4
