# -*- coding: utf-8 -*-
"""D2a 验收：Plan 1 LineupScorer / HybridScorer 闭环适配器。

覆盖任务书的每一条硬要求：

1. MLSurrogateScorer 严格满足 Plan 1 LineupScorer 接口（单守阵 + 多守阵加权池）；
2. build_hybrid_scorer 与 Plan 1 原生 HybridScorer 协同工作——代理海选 Top-K 按
   UCB = rank_score + beta * uncertainty 送模拟器精评，**验证 simulator.score_batch
   只被调用 Top-K 次而不是全量候选**；
3. HybridScorer 能直接挂进 SingleDefenderObjective / MetaPoolObjective 跑通至少 1 轮
   pymoo 评估（无报错、返回合法解）；
4. load_surrogate_predictor 按 metadata.json 的 model_type 自动挑加载器。

**并发隔离**：不读写 data/ml_datasets/；真实资源只做只读加载，守阵只挑 1–2 条，
pymoo 用最小种群 / 1 代 / 极少仿真场次，全程单进程（workers=1）。
"""
import json
import os

import numpy as np
import pytest

from aoqi_sim.ml import baseline_gbdt as B
from aoqi_sim.ml import features as F
from aoqi_sim.ml import surrogate_scorer as S
from aoqi_sim.solver import scorer as scorer_mod
from aoqi_sim.solver.genome import LineupGenome, RosterMap
from aoqi_sim.solver.objectives import DefenderSpec

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROSTER_JSON = os.path.join(ROOT, "output", "roster.json")
CAPTURE_DIR = os.path.join(ROOT, "capture")
CACHE_DIR = os.path.join(ROOT, "cache")
HAVE_RESOURCES = (os.path.isfile(ROSTER_JSON) and os.path.isdir(CAPTURE_DIR)
                  and os.path.isdir(os.path.join(CACHE_DIR, "play")))
needs_resources = pytest.mark.skipif(not HAVE_RESOURCES,
                                     reason="缺少真实资源（roster/capture/cache），端到端用例跳过")
try:
    from aoqi_sim.solver import HAS_PYMOO, HAS_ORTOOLS
except Exception:                                              # noqa: BLE001 - 3.8 无依赖环境
    HAS_PYMOO = HAS_ORTOOLS = False
needs_solver = pytest.mark.skipif(not (HAS_PYMOO and HAS_ORTOOLS),
                                  reason="需要 pymoo + ortools（aoqi-dl 环境）")


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def context():
    """官方资源 + 插件 + 背包（离线，只读；整份模块 + 整个 pytest 会话复用）。

    2026-12-08（D3a-fix）：`reuse=True`。旧写法 `reuse=False` 会强制重新解析一份 SWF
    资源（300 MB 量级），7 个 ML 测试文件串行跑时等于把同一份静态资源反复持有，
    是「跑测试爆内存」的次要来源之一。
    """
    if not HAVE_RESOURCES:
        pytest.skip("缺少真实资源")
    from aoqi_sim import recommend_eval as eval_mod

    return eval_mod.load_context(reuse=True, log=lambda *_a, **_k: None)


@pytest.fixture(scope="module")
def bank(context):
    return F.SpeciesFeatureBank(context["src"], context["roster"],
                               plugins=context["plugins"])


@pytest.fixture(scope="module")
def specs():
    """两条真实守阵（DefenderSpec；缺 capture 时整份跳过）。"""
    if not os.path.isdir(CAPTURE_DIR):
        pytest.skip("缺少 capture/")
    from aoqi_sim import arena

    data = arena.load(CAPTURE_DIR)
    out = []
    for task in data.get("tasks") or ():
        for defend in task.get("defends") or ():
            out.append(DefenderSpec.from_opponent(arena.opponent_of(defend),
                                                  scene_name="经典竞技场"))
            if len(out) >= 2:
                return out
    if not out:
        pytest.skip("capture/ 里没有可用守阵")
    return out


@pytest.fixture(scope="module")
def genomes(context):
    """4 套合法攻方阵容（只用背包里真实拥有的本体）。"""
    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    assert len(bases) >= 6, "背包可用本体不足 6 只"
    out = []
    for index in range(4):
        picked = bases[index % max(1, len(bases) - 6):][:6] or bases[:6]
        out.append(LineupGenome(slots=tuple(picked) + (None,) * (9 - len(picked)),
                                affix=index % 10).canonical())
    return out


class FakePredictor(B.BaseSurrogatePredictor):
    """桩预测器：按调用顺序给出可预期的胜率与不确定度，用于验证链路而不是精度。"""

    model_type = "fake"

    def __init__(self, rates=None, sigmas=None):
        self.rates = list(rates or ())
        self.sigmas = list(sigmas or ())
        self.calls = 0
        self.last_shapes = []

    def predict_matchups(self, matchups, bank=None):
        self.calls += 1
        count = len(list(matchups))
        self.last_shapes.append(count)
        rates = self.rates or [0.5] * count
        sigmas = self.sigmas or [0.1] * count
        rate = np.resize(np.asarray(rates, dtype=np.float32), count)
        sigma = np.resize(np.asarray(sigmas, dtype=np.float32), count)
        return B.SurrogatePrediction(win_rate_mean=rate, win_rate_std=sigma)


class FakeSimulator(object):
    """桩模拟器：只统计被调用次数与每次批量大小（验证 Top-K 而不是全量）。

    返回的 ScoreResult **字段完整度与真实 SimulatorScorer 一致**（wilson_lower /
    avg_rounds / first_side_rate / worst_alive / max_round_rate 等都有值）——
    下游 recommend_eval.sort_key 会逐项读它们，缺项会让引擎在排序阶段炸掉。
    """

    def __init__(self, rank_score=0.9, max_sim_calls=None):
        self.calls = 0
        self.sizes = []
        self.rank_score = float(rank_score)
        self.max_sim_calls = max_sim_calls

    def score_batch(self, genomes, defenders=None, budget=None):
        self.calls += 1
        self.sizes.append(len(list(genomes)))
        rate = self.rank_score
        stats = {"total": 1, "valid": 1, "errors": 0, "wins": 1, "losses": 0,
                 "win_rate": rate, "wilson_lower": rate, "wilson_upper": 1.0,
                 "avg_rounds": 5.0, "avg_alive": 5.0, "first_side_rate": 1.0,
                 "worst_alive": 6, "max_round_rate": 0.0, "max_round_hits": 0,
                 "runaway_rate": 0.0, "unsupported_avg": 0.0, "speed_margin": 12.0,
                 "progress_score": None, "progress_matched": 0, "shaping_bonus": 0.0}
        stats["stability_penalty"] = {"total": 0.0}
        stats["rank_score"] = rate
        return [scorer_mod.ScoreResult(
            genome=genome, signature=genome.signature(), stats=dict(stats),
            rank_score=rate, win_rate=rate, wilson_lower=rate, wilson_upper=1.0,
            first_side_rate=1.0, avg_rounds=5.0, worst_alive=6, speed_margin=12.0,
            robustness=0.8, source="simulator") for genome in genomes]


# ---------------------------------------------------------------- 1. LineupScorer 接口

def test_ml_surrogate_scorer_is_a_lineup_scorer(bank, specs, genomes):
    """严格满足 LineupScorer：只有 score_batch，返回等长 Sequence[ScoreResult]。"""
    predictor = FakePredictor(rates=[0.2, 0.6, 0.9], sigmas=[0.05, 0.1, 0.2])
    scorer = S.MLSurrogateScorer(predictor=predictor, bank=bank)
    assert hasattr(scorer, "score_batch") and callable(scorer.score_batch)
    assert scorer.source == "surrogate"
    results = scorer.score_batch(genomes, specs[:1], None)
    assert isinstance(results, list) and len(results) == len(genomes)
    for index, result in enumerate(results):
        assert isinstance(result, scorer_mod.ScoreResult)
        assert result.signature == genomes[index].signature()
        assert result.source == "surrogate"
        assert 0.0 <= result.win_rate <= 1.0
        assert 0.0 <= result.rank_score <= 1.0
        assert result.uncertainty >= 0.0
        assert result.stats.get("per_defender"), "必须留逐守阵明细"
        assert result.genome is not None
    # 空候选返回空列表（不抛异常、不返回 None）
    assert scorer.score_batch([], specs[:1], None) == []


def test_single_defender_matches_predictor_output(bank, specs, genomes):
    """单守阵：赢率/不确定度与预测器输出一一对应，rank_score 走 Plan 1 的公式。"""
    from aoqi_sim import recommend_eval as eval_mod

    predictor = FakePredictor(rates=[0.3, 0.55, 0.8], sigmas=[0.03, 0.06, 0.12])
    scorer = S.MLSurrogateScorer(predictor=predictor, bank=bank)
    results = scorer.score_batch(genomes[:3], specs[:1], None)
    assert predictor.calls == 1, "一批候选只能调一次预测器（向量化推理）"
    for index, result in enumerate(results):
        expected_rate = float(np.resize(np.array([0.3, 0.55, 0.8]), 3)[index])
        assert result.win_rate == pytest.approx(expected_rate, abs=1e-6)
        assert result.uncertainty == pytest.approx([0.03, 0.06, 0.12][index], abs=1e-6)
        # rank_score 必须来自 Plan 1 的 rank_score(stats)，不能自己另算一套
        assert result.rank_score == pytest.approx(
            eval_mod.rank_score(result.stats), abs=1e-9)
        assert result.stats["win_rate"] == pytest.approx(expected_rate, abs=1e-6)


def test_multi_defender_pool_weights(bank, specs, genomes):
    """多守阵：按 DefenderSpec.weight 加权汇总，逐守阵字段齐备。"""
    from dataclasses import replace

    assert len(specs) >= 2
    weighted = [replace(specs[0], weight=3.0), replace(specs[1], weight=1.0)]
    predictor = FakePredictor(rates=[0.2, 0.8, 0.4, 0.9], sigmas=[0.1, 0.2, 0.3, 0.4])
    scorer = S.MLSurrogateScorer(predictor=predictor, bank=bank)
    results = scorer.score_batch(genomes[:2], weighted, None)
    assert len(results) == 2
    for result in results:
        assert len(result.per_defender) == 2
        assert [row["weight"] for row in result.per_defender] == [3.0, 1.0]
        # 加权赢率 = (3 * 第一条 + 1 * 第二条) / 4
        left = result.per_defender[0]["win_rate"]
        right = result.per_defender[1]["win_rate"]
        assert result.win_rate == pytest.approx((3.0 * left + right) / 4.0, abs=1e-6)
        assert result.stats["weighted"]["win_rate"] == pytest.approx(result.win_rate, abs=1e-6)


def test_defender_cache_and_score_cache_are_reused(bank, specs, genomes):
    """守阵只装配一次、同一 (候选, 守阵) 只推理一次。"""
    predictor = FakePredictor()
    scorer = S.MLSurrogateScorer(predictor=predictor, bank=bank)
    scorer.score_batch(genomes, specs[:1], None)
    first_calls = predictor.calls
    first_matchups = scorer.stats_snapshot()["matchups_built"]
    assert first_calls == 1
    assert first_matchups == len(genomes)
    scorer.score_batch(genomes, specs[:1], None)
    assert predictor.calls == first_calls, "第二次同样的批次必须全部命中缓存"
    assert scorer.stats_snapshot()["matchups_built"] == first_matchups
    assert scorer.stats_snapshot()["cache_hits"] >= len(genomes)
    # 新候选只推理增量部分
    scorer.score_batch(genomes[:1] + genomes[:1], specs[:1], None)
    assert scorer.stats_snapshot()["matchups_built"] == first_matchups, "重复候选仍应命中缓存"


def test_score_batch_rejects_empty_defenders(bank, genomes):
    """没有守阵时给出中文原因（不返回空分、不静默用假守阵）。"""
    scorer = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank)
    with pytest.raises(ValueError):
        scorer.score_batch(genomes[:2], None, None)


def test_defender_accepts_raw_dict(bank, specs, genomes):
    """defenders 也接受守阵 dict（会经 DefenderSpec.from_opponent 包一层）。"""
    raw = dict(specs[0].opponent)
    raw.setdefault("scene", "经典竞技场")
    scorer = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank)
    results = scorer.score_batch(genomes[:2], [raw], None)
    assert len(results) == 2
    assert results[0].per_defender[0]["defender_id"]


# ---------------------------------------------------------------- 2. HybridScorer 闭环

def test_build_hybrid_scorer_only_simulates_top_k(bank, specs, genomes):
    """核心断言：模拟器只被调用 Top-K 次（不是全量候选），其余保留代理分。"""
    predictor = FakePredictor()
    surrogate = S.MLSurrogateScorer(predictor=predictor, bank=bank)
    simulator = FakeSimulator(max_sim_calls=500)
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=1.0)
    assert isinstance(hybrid, scorer_mod.HybridScorer)
    assert hybrid.max_sim_calls == 500, "max_sim_calls 必须代理到模拟器（引擎会改写它预留预算）"
    results = hybrid.score_batch(genomes, specs[:1], None)
    assert len(results) == len(genomes)
    assert simulator.calls == 1, "整批只提交一次（批量精评，不逐条）"
    assert simulator.sizes == [2], "只精评 Top-K = 2 套，实际 %r" % (simulator.sizes,)
    verified = [item for item in results if item.source == "hybrid"]
    kept = [item for item in results if item.source == "surrogate"]
    assert len(verified) == 2 and len(kept) == len(genomes) - 2
    for item in verified:
        assert item.stats.get("verified") is True
        assert item.uncertainty == 0.0, "精评后不确定度清零（已有真实观测）"
        assert "predicted_win_rate" in item.stats


def test_hybrid_ucb_prefers_uncertain_candidates(bank, specs):
    """UCB 语义：高不确定度的候选即使预测分低也能进 Top-K。"""
    from dataclasses import replace

    one = specs[0]
    # 第 0 套预测高但不确定度低；第 2 套预测低但不确定度高
    predictor = FakePredictor(rates=[0.80, 0.50, 0.30], sigmas=[0.01, 0.01, 1.00])
    surrogate = S.MLSurrogateScorer(predictor=predictor, bank=bank)
    simulator = FakeSimulator()
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=1.0)
    mapping_genomes = [LineupGenome(slots=(index + 1, None, None, None, None, None,
                                          None, None, None)).canonical() for index in range(3)]
    results = hybrid.score_batch(mapping_genomes, [one], None)
    assert simulator.sizes == [2]
    # UCB：0.81 / 0.51 / 1.30 -> 选下标 2 与 0
    assert results[2].source == "hybrid"
    assert results[0].source == "hybrid"
    assert results[1].source == "surrogate"
    # 注意：Plan 1 的 HybridScorer 把 stats["predicted_win_rate"] 写成了代理的 **rank_score**
    # （scorer.py:749，字段名沿用旧口径），所以这里核对的也是 rank_score 而不是原始胜率。
    assert results[2].stats["predicted_win_rate"] == pytest.approx(
        surrogate.score_batch(mapping_genomes[2:3], [one], None)[0].rank_score, abs=1e-6)


def test_harness_accepts_predictor_directly(bank, specs, genomes):
    """build_hybrid_scorer 也接受挂了 bank 的裸预测器（自动包一层）。"""
    predictor = FakePredictor()
    predictor.bank = bank
    simulator = FakeSimulator()
    hybrid = S.build_hybrid_scorer(predictor, simulator, top_k=1, beta=0.0)
    hybrid.score_batch(genomes[:3], specs[:1], None)
    assert simulator.sizes == [1]
    with pytest.raises(ValueError):
        S.build_hybrid_scorer(FakePredictor(), simulator)
    with pytest.raises(ValueError):
        S.build_hybrid_scorer(S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank),
                              object())


def test_surrogate_scorer_adapter_predict_fn(bank, specs, genomes):
    """as_predict_fn / as_surrogate_scorer 能接上 Plan 1 原生 SurrogateScorer。"""
    surrogate = S.MLSurrogateScorer(predictor=FakePredictor(rates=[0.4], sigmas=[0.2]),
                                    bank=bank)
    native = surrogate.as_surrogate_scorer(specs[:1])
    assert isinstance(native, scorer_mod.SurrogateScorer)
    results = native.score_batch(genomes[:2], None, scorer_mod.EvalBudget(seeds=(0,)))
    assert len(results) == 2
    for result in results:
        assert result.source == "surrogate"
        assert 0.0 <= result.rank_score <= 1.0
    pairs = surrogate.as_predict_fn(specs[:1])(genomes[:2], [])
    assert len(pairs) == 2 and all(len(pair) == 2 for pair in pairs)


# ---------------------------------------------------------------- 3. 挂进 pymoo 目标

def _pymoo_config():
    from aoqi_sim.solver import engine_pymoo

    return engine_pymoo.PymooSolverConfig.from_preset(
        "fast", pop_size=6, n_gen=1, coarse_seeds=1, fine_seeds=1, fine_top_k=2,
        refine_top_k=1, refine_seeds=1, holdout_seeds=0, max_sim_calls=None,
        warm_screen=False, warm_ratio=0.0)


def test_hybrid_runs_inside_single_defender_objective(bank, specs, genomes):
    """HybridScorer 直接挂 SingleDefenderObjective 跑通至少 1 轮 pymoo（返回合法解）。"""
    pytest.importorskip("pymoo")
    from aoqi_sim.solver import engine_pymoo
    from aoqi_sim.solver import objectives as objectives_mod

    simulator = FakeSimulator()
    surrogate = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank)
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=0.25)
    objective = objectives_mod.SingleDefenderObjective(hybrid, specs[0])
    matrix, results = objective.evaluate_batch(genomes, None, hybrid)
    assert len(matrix) == len(genomes)
    assert all(len(row) == objective.n_obj for row in matrix)
    assert all(value <= 0.0 for row in matrix for value in row), \
        "evaluate_batch 返回的 F 必须已取负（pymoo 只最小化）"
    assert simulator.sizes == [2], "一批评分只精评 Top-K"
    # 目标对 scorer 的调用契约：只把 objective.defenders 透传下去（单守阵即 [spec]）
    assert simulator.calls == 1 and simulator.sizes == [2]


@needs_solver
@needs_resources
def test_hybrid_runs_inside_single_defender_objective_pymoo(context, bank, specs):
    """真正跑 1 轮 pymoo：HybridScorer 挂 SingleDefenderObjective 返回合法解。

    用 FakeSimulator（不烧真实仿真）+ 真实 ConstraintModel（保证算子链完整），
    验证的是「挂上去能跑通、结果结构合法」，不是搜索质量。
    """
    from aoqi_sim.solver import engine_pymoo
    from aoqi_sim.solver import objectives as objectives_mod
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    spec = specs[0]
    model = ConstraintModel(context["src"], context["roster"],
                            SolverConstraints(mode=spec.mode, scene_name=spec.scene_name))
    simulator = FakeSimulator(rank_score=0.77)
    surrogate = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank, defenders=[spec],
                                    context=context)
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=0.25)
    objective = objectives_mod.SingleDefenderObjective(hybrid, spec)
    try:
        run = engine_pymoo.solve(objective, model, _pymoo_config(), scorer=hybrid)
    finally:
        model.close()
    assert run is not None
    assert run.candidates, "1 轮 pymoo 至少要返回一套候选"
    best = run.candidates[0]
    assert best.get("signature")
    score = best.get("score")
    assert score is not None
    assert 0.0 <= float(score.rank_score) <= 1.0
    assert simulator.calls >= 1 and all(size <= 2 for size in simulator.sizes), \
        "每批最多精评 top_k = 2 套（实际 %r）" % (simulator.sizes,)


@needs_solver
@needs_resources
def test_hybrid_runs_with_real_constraint_model(context, bank, specs):
    """真实约束模型 + 真实守阵：Hybrid 挂 pymoo 跑通 1 代（仿真场次远小于全量）。"""
    from aoqi_sim.solver import engine_pymoo
    from aoqi_sim.solver import objectives as objectives_mod
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints
    from aoqi_sim.solver.scorer import SimulatorScorer

    spec = specs[0]
    model = ConstraintModel(context["src"], context["roster"],
                            SolverConstraints(mode=spec.mode, scene_name=spec.scene_name))
    simulator = SimulatorScorer(context, [spec], workers=1, model=model)
    surrogate = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank, defenders=[spec],
                                    context=context)
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=0.25)
    config = engine_pymoo.PymooSolverConfig.from_preset(
        "fast", pop_size=4, n_gen=1, coarse_seeds=1, fine_seeds=1, fine_top_k=1,
        refine_top_k=1, refine_seeds=1, holdout_seeds=0, max_sim_calls=40,
        warm_screen=False, workers=1)
    try:
        run = engine_pymoo.solve(objectives_mod.SingleDefenderObjective(hybrid, spec),
                                 model, config, scorer=hybrid)
    finally:
        try:
            simulator.close()
        finally:
            model.close()
    assert run.candidates, "真实求解至少要返回一套候选"
    assert simulator.sim_calls <= 40, "精评场次必须落在 max_sim_calls 内（实际 %d）" % (
        simulator.sim_calls,)
    assert simulator.sim_calls < 40, "Hybrid 应当比等价全量仿真更省（代理海选挡掉大部分候选）"


def test_hybrid_runs_inside_meta_pool_objective(bank, specs, genomes):
    """HybridScorer 挂 MetaPoolObjective（多守阵池）跑通并给出池指标。"""
    pytest.importorskip("pymoo")
    from aoqi_sim.solver import objectives as objectives_mod

    assert len(specs) >= 2
    simulator = FakeSimulator()
    surrogate = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank)
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=0.25)
    objective = objectives_mod.MetaPoolObjective(hybrid, specs[:2])
    matrix, results = objective.evaluate_batch(genomes, None, hybrid)
    assert len(matrix) == len(genomes)
    assert all(len(row) == 2 for row in matrix)
    assert len(objective.last_metrics) == len(genomes)
    for item in objective.last_metrics:
        assert 0.0 <= item["weighted_rank_score"] <= 1.0
        assert 0.0 <= item["quality"] <= 1.0
    assert simulator.calls == 1 and simulator.sizes == [2]


@needs_solver
@needs_resources
def test_meta_pool_objective_runs_one_pymoo_generation(context, bank, specs):
    """MetaPoolObjective + HybridScorer 跑 1 轮 pymoo（多守阵池闭环，返回合法解）。"""
    from aoqi_sim.solver import engine_pymoo
    from aoqi_sim.solver import objectives as objectives_mod
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    spec = specs[0]
    model = ConstraintModel(context["src"], context["roster"],
                            SolverConstraints(mode=spec.mode, scene_name=spec.scene_name))
    simulator = FakeSimulator(rank_score=0.66)
    surrogate = S.MLSurrogateScorer(predictor=FakePredictor(), bank=bank, defenders=specs[:2],
                                    context=context)
    hybrid = S.build_hybrid_scorer(surrogate, simulator, top_k=2, beta=0.25)
    objective = objectives_mod.MetaPoolObjective(hybrid, specs[:2])
    try:
        run = engine_pymoo.solve(objective, model, _pymoo_config(), scorer=hybrid)
    finally:
        model.close()
    assert run.candidates
    best = run.candidates[0]
    assert best.get("signature")
    metrics = objective.metrics_of([best.get("score")])[0]
    assert 0.0 <= metrics["weighted_rank_score"] <= 1.0
    assert 0.0 <= metrics["quality"] <= 1.0
    assert all(size <= 2 for size in simulator.sizes)


# ---------------------------------------------------------------- 4. 加载器注册表

def test_load_surrogate_predictor_dispatches_by_metadata(tmp_path):
    """按 metadata.json 的 model_type 自动挑加载器；未知类型给中文原因。"""
    rng = np.random.RandomState(0)
    matrix = rng.randn(160, F.D_TABULAR).astype(np.float32)
    rate = (1.0 / (1.0 + np.exp(-matrix[:, 0]))).astype(np.float64)
    model = B.GBDTSurrogate(n_models=1, n_jobs=1, num_rounds=20)
    model.fit(matrix, rate)
    target = str(tmp_path / "model")
    model.save(target)
    loaded = S.load_surrogate_predictor(target)
    assert isinstance(loaded, B.GBDTSurrogate)
    mu_a, _s, _a = model.predict_tabular(matrix[:5])
    mu_b, _s2, _a2 = loaded.predict_tabular(matrix[:5])
    assert np.allclose(mu_a, mu_b, atol=1e-5)
    # 显式指定类型也认
    assert isinstance(S.load_surrogate_predictor(target, model_type="gbdt"), B.GBDTSurrogate)
    with pytest.raises(B.SurrogateError):
        S.load_surrogate_predictor(str(tmp_path / "missing"))
    with pytest.raises(B.SurrogateError):
        S.load_surrogate_predictor(target, model_type="transformer")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(B.SurrogateError):
        S.load_surrogate_predictor(str(empty))


def test_register_model_loader_for_d3(tmp_path):
    """D3 扩展点：注册自定义模型类型后 load 能自动分派。"""
    seen = {}

    def fake_loader(directory):
        seen["directory"] = directory
        return "loaded-%s" % os.path.basename(directory)

    S.register_model_loader("unit-test-transformer", fake_loader)
    try:
        target = tmp_path / "d3"
        target.mkdir()
        (target / "metadata.json").write_text(json.dumps({"model_type": "unit-test-transformer"}),
                                             encoding="utf-8")
        assert S.load_surrogate_predictor(str(target)) == "loaded-d3"
        assert seen["directory"] == os.path.abspath(str(target))
    finally:
        S._MODEL_LOADERS.pop("unit-test-transformer", None)
    with pytest.raises(ValueError):
        S.register_model_loader("", fake_loader)
    with pytest.raises(ValueError):
        S.register_model_loader("x", "not-callable")


def test_vote_total_keeps_rank_score_comparable():
    """VOTE_TOTAL 的语义：代理分必须与真跑同量级，且半程胜率不能塌成 0。"""
    assert 5 <= S.VOTE_TOTAL <= 20, "等价观测场次太少会失去区分度，太多会盖过真实精评分"
    rates = np.array([0.25, 0.5, 0.75])
    scores = S.surrogate_stats
    values = [scores(rate, uncertainty=0.1, team_size=6)["rank_score"] for rate in rates]
    assert len(set(round(value, 6) for value in values)) == 3, "不同胜率必须给出不同分数"
    assert all(value > 0.0 for value in values), "0.25 胜率也要有正分（不能塌成 0）"
    # 统计字典必须与 aggregate_runs 同构（下游 sort_key 会逐项读）
    stats = scores(0.6, avg_rounds=6.0, avg_alive=4.0, first_side_rate=0.5, uncertainty=0.2)
    for name in ("total", "valid", "wins", "losses", "win_rate", "wilson_lower",
                 "wilson_upper", "avg_rounds", "avg_alive", "first_side_rate",
                 "worst_alive", "max_round_rate", "runaway_rate", "unsupported_avg",
                 "stability_penalty", "rank_score", "shaping_bonus", "progress_score"):
        assert name in stats, name
    assert stats["total"] == S.VOTE_TOTAL == stats["valid"]
    assert stats["wins"] == int(round(0.6 * S.VOTE_TOTAL))
    assert stats["rank_score"] == pytest.approx(stats["wilson_lower"]
                                                - stats["stability_penalty"]["total"], abs=1e-9)
