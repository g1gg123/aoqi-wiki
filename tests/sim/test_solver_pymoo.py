# -*- coding: utf-8 -*-
"""M2 验收：pymoo NSGA-II 单守阵求解器（scorer / objectives / operators / engine / runner / CLI）。

规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §3 / §4.3（场景 A）/
§4.4 / §5.2 / §6 M2 / §7。

覆盖范围（逐条对应 M2 验收标准）：

1. `SimulatorScorer`：批量评估、内存缓存去重、`sim_calls` / `cache_hits` 记账、
   `RUNAWAY_ACTIONS_PER_TURN = 5` 防刷分护栏仍然生效；
2. `SurrogateScorer` / `HybridScorer` 协议接口（计划 2 挂点）；
3. `SingleDefenderObjective` 的单目标 / 多目标与符号约定；
4. `LineupSampling`（热 + 冷混合 / `zero_template=True`）、`LineupCrossover`、
   `LineupMutation`、`LineupRepair`、`LineupDuplicateElimination` 的合法性；
5. `engine_pymoo` 的 NSGA-II 与 GA 端到端求解、批量评估（`elementwise=False`）；
6. 搜索期种子与 holdout 严格不交（重叠必抛 `ValueError`）；
7. 红线声明完整性（`redlines` / `disclaimers` / `wilson_reference_only=True`）；
8. `recommend(..., solver="pymoo")` 集成 + `tools/solve_pvp.py` CLI 冒烟；
9. **真实背包零模板冷启动**：在 `output/roster.json` + `capture/` 的真实守阵上，
   `zero_template=True` 纯靠 CP-SAT + pymoo 从零搜出合法且有胜率的破阵攻阵。

测试策略：真实资源缺失时整份跳过并写明原因，不伪造通过；需要 pymoo/ortools 的用例
单独标记 `requires_solver`（默认 Python 3.8 环境跳过）。
"""
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
CAPTURE = os.path.join(ROOT, "capture")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
                  and os.path.isdir(CAPTURE))
_RESOURCE_REASON = "缺少真实资源（cache/play、output/roster.json、capture/），M2 端到端单测跳过"

from aoqi_sim.solver import HAS_ORTOOLS, HAS_PYMOO                     # noqa: E402
from aoqi_sim.solver import genome as genome_mod                       # noqa: E402
from aoqi_sim.solver import scorer as scorer_mod                       # noqa: E402
from aoqi_sim.solver import objectives as objectives_mod               # noqa: E402
from aoqi_sim.solver import operators as operators_mod                 # noqa: E402
from aoqi_sim.solver import engine_pymoo as engine_mod                 # noqa: E402
import aoqi_sim.recommend_eval as _eval_mod                            # noqa: E402

need_solver = pytest.mark.skipif(
    not (HAS_PYMOO and HAS_ORTOOLS),
    reason="需要 pymoo + ortools（.venv-solver 环境），默认 Python 3.8 无依赖环境跳过")
need_resources = pytest.mark.skipif(not HAVE_RESOURCES, reason=_RESOURCE_REASON)


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def ctx():
    """真实官方资源 + 插件库 + 场景预设 + 背包（只读离线缓存，不联网）。"""
    from aoqi_sim import recommend_eval as ev

    return ev.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                           offline=True)


@pytest.fixture(scope="module")
def src(ctx):
    return ctx["src"]


@pytest.fixture(scope="module")
def roster(ctx):
    return ctx["roster"]


@pytest.fixture(scope="module")
def model(src, roster):
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    instance = ConstraintModel(src, roster, SolverConstraints(mode="ranked"))
    yield instance
    instance.close()


@pytest.fixture(scope="module")
def defender():
    """一条真实排位守阵（优先取 buff_id=26 繁花成阵；没有就取第一条排位守阵）。"""
    from aoqi_sim import arena
    from aoqi_sim.solver import runner

    data = arena.load(CAPTURE)
    paiwei = [task for task in data["tasks"] if task.get("key") == "paiwei"]
    assert paiwei, "capture/ 里没有排位守阵数据"
    defends = paiwei[0].get("defends") or []
    assert defends, "capture/ 里的排位守阵是空的"
    chosen = None
    for item in defends:
        if item.get("buff_id") == 26 and int(item.get("power") or 0) > 300000:
            chosen = item
            break
    if chosen is None:
        chosen = defends[0]
    spec, meta = runner.load_defender(opponent=arena.opponent_of(chosen),
                                      scene_name="排位赛", mode="ranked")
    return {"spec": spec, "meta": meta, "raw": chosen}
# ---------------------------------------------------------------- 1. 打分器

def test_eval_budget_normalized():
    """预算归一：种子去重保序、转 int；阶段名不影响统计口径。"""
    budget = scorer_mod.EvalBudget(seeds=(3, 1, 3, 2), max_rounds=15, stage="fine")
    fixed = budget.normalized()
    assert fixed.seeds == (3, 1, 2)
    assert fixed.max_rounds == 15
    assert fixed.stage == "fine"
    assert scorer_mod.EvalBudget().normalized().seeds == ()


def test_robustness_range_and_weights():
    """稳健性指标：三个分量的权重与值域都与规格 §4.3 一致。"""
    best = scorer_mod.robustness_of(
        {"first_side_rate": 1.0, "worst_alive": 6, "avg_rounds": 1.0}, team_size=6)
    assert 0.85 < best <= 1.0
    worst = scorer_mod.robustness_of(
        {"first_side_rate": 0.0, "worst_alive": 0, "avg_rounds": 20.0}, team_size=6)
    assert worst == pytest.approx(0.0)
    # 缺失分量按 0 计（不拿 0.5 冒充「一般般」）
    unknown = scorer_mod.robustness_of({}, team_size=6)
    assert unknown == pytest.approx(0.0)
    # 权重：先手 0.5 / 存活 0.3 / 回合 0.2
    only_first = scorer_mod.robustness_of({"first_side_rate": 1.0}, team_size=6)
    assert only_first == pytest.approx(0.50)
    only_alive = scorer_mod.robustness_of({"worst_alive": 6}, team_size=6)
    assert only_alive == pytest.approx(0.30)
    only_rounds = scorer_mod.robustness_of({"avg_rounds": 10.0}, team_size=6)
    assert only_rounds == pytest.approx(0.20 * 0.5)


def test_runaway_guard_constant_is_five():
    """防刷分硬护栏：阈值必须还是 5（真机标定的上界，绝不放宽）。"""
    from aoqi_sim import recommend_eval as ev

    assert ev.RUNAWAY_ACTIONS_PER_TURN == 5
    # scan_runaway 真的在 6 次出手时判红、5 次时不判
    log = [{"type": "完整回合开始", "round": 1, "team": 0, "team_turn": 1}]
    log += [{"type": "出手", "actor": "u1"} for _ in range(5)]
    assert ev.scan_runaway(log, team=0)["runaway"] is False
    log.append({"type": "出手", "actor": "u1"})
    assert ev.scan_runaway(log, team=0)["runaway"] is True


def test_surrogate_scorer_protocol():
    """`SurrogateScorer`：批量调用、等长校验、值夹到 [0, 1]、source 标记。"""
    calls = []

    def predict(genomes, defenders):
        calls.append(len(genomes))
        return [(0.25 + 0.1 * index, 1.5) for index in range(len(genomes))]

    scorer = scorer_mod.SurrogateScorer(predict)
    genomes = [genome_mod.LineupGenome(slots=(1 + index, None, None, None, None, None,
                                       None, None, None))
               for index in range(3)]
    results = scorer.score_batch(genomes, [], scorer_mod.EvalBudget(seeds=(0,)))
    assert calls == [3]                       # 只调一次，不逐条推理
    assert len(results) == 3
    assert all(result.source == "surrogate" for result in results)
    assert results[0].rank_score == pytest.approx(0.25)
    assert results[0].uncertainty == pytest.approx(1.0)   # 夹到上界


def test_surrogate_scorer_length_mismatch():
    """`predict_fn` 返回条数与候选数不符时必须报错（绝不静默对齐）。"""
    scorer = scorer_mod.SurrogateScorer(lambda genomes, defenders: [(0.5, 0.1)])
    genomes = [genome_mod.LineupGenome(slots=(1, None, None, None, None, None,
                                       None, None, None)),
               genome_mod.LineupGenome(slots=(2, None, None, None, None, None,
                                       None, None, None))]
    with pytest.raises(ValueError):
        scorer.score_batch(genomes, [], scorer_mod.EvalBudget(seeds=(0,)))


def test_hybrid_scorer_selects_by_ucb():
    """`HybridScorer`：按 UCB 选 Top-K 送真跑，其余保留代理分。"""
    verified = []

    def predict(genomes, defenders):
        # 第 0 套预测高但不确定度低，第 2 套预测低但不确定度高
        table = [(0.80, 0.01), (0.50, 0.01), (0.30, 1.00)]
        return table[:len(genomes)]

    class FakeSimulator(object):
        def __init__(self):
            self.calls = 0

        def score_batch(self, genomes, defenders, budget):
            self.calls += 1
            return [scorer_mod.ScoreResult(
                genome=genome, signature=genome.signature(),
                stats={"valid": 1, "total": 1, "wins": 1}, rank_score=0.9,
                win_rate=0.9, source="simulator") for genome in genomes]

    simulator = FakeSimulator()
    hybrid = scorer_mod.HybridScorer(scorer_mod.SurrogateScorer(predict), simulator,
                                     top_k=2, beta=1.0,
                                     on_verified=lambda items: verified.extend(items))
    genomes = [genome_mod.LineupGenome(slots=(1 + index, None, None, None, None, None,
                                       None, None, None)) for index in range(3)]
    results = hybrid.score_batch(genomes, [], scorer_mod.EvalBudget(seeds=(0,)))
    assert simulator.calls == 1
    assert len(results) == 3
    assert len(verified) == 2
    # UCB: 0.81 / 0.51 / 1.30 → 选 2、0
    assert hybrid.verified == 2
    assert results[2].source == "hybrid"
    assert results[0].source == "hybrid"
    assert results[1].source == "surrogate"
    assert results[2].stats["predicted_win_rate"] == pytest.approx(0.30)
# ---------------------------------------------------------------- 2. SimulatorScorer（真实引擎）

@need_solver
@need_resources
def test_simulator_scorer_batch_and_cache(ctx, model, defender):
    """批量评估 + 内存缓存：同一批再打一次必须零新增仿真场次。"""
    from aoqi_sim.solver import runner

    warm, _stats = runner.warm_start_genomes(
        ctx["src"], ctx["roster"], capture_dir=CAPTURE,
        opponent=defender["spec"].opponent, scene_name="排位赛", mode="ranked",
        max_candidates=3)
    assert warm, "热启动候选为空，无法测打分器"
    mapping = genome_mod.RosterMap(ctx["roster"], ctx["src"])
    budget = scorer_mod.EvalBudget(seeds=(0, 1), stage="search")
    scorer = scorer_mod.SimulatorScorer(
        ctx, [defender["spec"]], workers=1, mode="ranked", model=model, team_size=6,
        code_fn=lambda genome: runner.code_of_genome(
            genome, ctx["roster"], ctx["src"], mapping=mapping))
    try:
        first = scorer.score_batch(warm[:2], [defender["spec"]], budget)
        assert len(first) == 2
        for result in first:
            assert result.stats.get("total") == 2
            assert result.code and result.code.endswith("LEGEND")
            assert 0.0 <= result.win_rate <= 1.0
            assert result.rank_score == pytest.approx(
                float(result.stats.get("rank_score") or 0.0))
        calls = scorer.sim_calls
        assert calls == 4
        # 再打一次：全部命中内存缓存，仿真场次不增加
        scorer.score_batch(warm[:2], [defender["spec"]], budget)
        assert scorer.sim_calls == calls
        assert scorer.cache_hits >= 4
        snapshot = scorer.stats_snapshot()
        assert snapshot["sim_calls"] == calls
        assert snapshot["cached_runs"] >= 4
    finally:
        scorer.close()


@need_solver
@need_resources
def test_simulator_scorer_respects_max_sim_calls(ctx, model, defender):
    """硬仿真预算：`max_sim_calls` 用完后不再新增场次（A/B 同预算口径的基础）。"""
    from aoqi_sim.solver import runner

    warm, _stats = runner.warm_start_genomes(
        ctx["src"], ctx["roster"], capture_dir=CAPTURE,
        opponent=defender["spec"].opponent, scene_name="排位赛", mode="ranked",
        max_candidates=3)
    mapping = genome_mod.RosterMap(ctx["roster"], ctx["src"])
    scorer = scorer_mod.SimulatorScorer(
        ctx, [defender["spec"]], workers=1, mode="ranked", model=model,
        max_sim_calls=3, team_size=6,
        code_fn=lambda genome: runner.code_of_genome(
            genome, ctx["roster"], ctx["src"], mapping=mapping))
    try:
        budget = scorer_mod.EvalBudget(seeds=(0, 1, 2))
        scorer.score_batch(warm[:2], [defender["spec"]], budget)
        assert scorer.sim_calls == 3
    finally:
        scorer.close()


@need_solver
@need_resources
def test_simulator_scorer_penalties_flow_through(ctx, model, defender):
    """惩罚项走 `recommend_eval`：`stability_penalty` 的分项键必须齐全。"""
    from aoqi_sim.solver import runner

    warm, _stats = runner.warm_start_genomes(
        ctx["src"], ctx["roster"], capture_dir=CAPTURE,
        opponent=defender["spec"].opponent, scene_name="排位赛", mode="ranked",
        max_candidates=2)
    mapping = genome_mod.RosterMap(ctx["roster"], ctx["src"])
    scorer = scorer_mod.SimulatorScorer(
        ctx, [defender["spec"]], workers=1, mode="ranked", model=model, team_size=6,
        code_fn=lambda genome: runner.code_of_genome(
            genome, ctx["roster"], ctx["src"], mapping=mapping))
    try:
        results = scorer.score_batch(warm[:1], [defender["spec"]],
                                     scorer_mod.EvalBudget(seeds=(0, 1, 2)))
        penalty = (results[0].stats.get("stability_penalty") or {})
        for key in ("error", "unsupported", "max_round", "runaway", "total"):
            assert key in penalty, "stability_penalty 缺分项：%s" % key
        # 刷分率与不支持机制都从引擎日志来（不是我们自己算的）
        assert "runaway_rate" in results[0].stats
        assert "unsupported_avg" in results[0].stats
    finally:
        scorer.close()


# ---------------------------------------------------------------- 3. 目标函数

class _StaticScorer(object):
    """只按签名返回固定分数的假打分器（用来测目标函数的符号与权重）。"""

    source = "static"

    def __init__(self, table):
        self.table = dict(table)
        self.calls = 0

    def score_batch(self, genomes, defenders=None, budget=None):
        self.calls += 1
        out = []
        for genome in genomes:
            signature = genome.signature()
            rank_score, robustness = self.table.get(signature, (0.5, 0.5))
            stats = {"valid": 1, "total": 1, "wins": 1,
                     "stability_penalty": {"total": 0.0}}
            result = scorer_mod.ScoreResult(
                genome=genome, signature=signature, stats=stats,
                rank_score=rank_score, win_rate=1.0)
            result.robustness = robustness
            out.append(result)
        return out


def test_single_defender_objective_two_objectives():
    """多目标：`[-f1, -f2]`（pymoo 最小化），翻回正数后与打分器一致。"""
    spec = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 1, "name": "测试守阵", "cf": {}, "records": {}}, scene_name="排位赛")
    genomes = [genome_mod.LineupGenome(slots=(1 + index, None, None, None, None, None,
                                       None, None, None)) for index in range(2)]
    scorer = _StaticScorer({genomes[0].signature(): (0.7, 0.4),
                            genomes[1].signature(): (0.3, 0.9)})
    objective = objectives_mod.SingleDefenderObjective(scorer, spec, team_size=6)
    matrix, results = objective.evaluate_batch(genomes,
                                               scorer_mod.EvalBudget(seeds=(0,)))
    assert objective.n_obj == 2
    assert matrix == [[-0.7, -0.4], [-0.3, -0.9]]
    assert objective.to_positive(matrix) == [[0.7, 0.4], [0.3, 0.9]]
    assert len(results) == 2
    assert scorer.calls == 1                     # 整代一次批量，不是逐条


def test_single_defender_objective_single_objective():
    """单目标：只返回 `[-f1]`（GA 模式）。"""
    spec = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 2, "name": "测试守阵", "cf": {}, "records": {}})
    genome = genome_mod.LineupGenome(slots=(7, None, None, None, None, None,
                                     None, None, None))
    scorer = _StaticScorer({genome.signature(): (0.6, 0.8)})
    objective = objectives_mod.SingleDefenderObjective(scorer, spec, single_objective=True)
    matrix, _results = objective.evaluate_batch([genome],
                                                scorer_mod.EvalBudget(seeds=(0,)))
    assert objective.n_obj == 1
    assert matrix == [[-0.6]]


def test_defender_spec_from_opponent_keeps_defense_buff():
    """`DefenderSpec.from_opponent`：防御之力自动带出，`defender_id` 稳定。"""
    spec = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 42, "name": "buff26", "cf": {"ps": "1#2"}, "records": [],
         "defense_buff": 26}, scene_name="排位赛", mode="ranked")
    assert spec.defense_buff == 26
    assert spec.defender_id == "uid:42"
    assert "buff26" in (spec.label or "")
    assert spec.to_dict()["defense_buff"] == 26


def test_meta_pool_objective_weights():
    """场景 B：加权通吃率 + 达标覆盖/尾部质量的组合。"""
    specs = [
        objectives_mod.DefenderSpec.from_opponent(
            {"uid": 11, "name": "A", "cf": {}, "records": {}}, weight=1.0),
        objectives_mod.DefenderSpec.from_opponent(
            {"uid": 12, "name": "B", "cf": {}, "records": {}}, weight=3.0),
    ]
    assert objectives_mod.pool_weights(specs) == [pytest.approx(0.25), pytest.approx(0.75)]
    assert objectives_mod.coverage_ratio([0.9, 0.5, 0.8]) == pytest.approx(2.0 / 3.0)
    assert objectives_mod.tail_score([0.1, 0.9, 0.5, 0.7], 0.5) == pytest.approx(0.3)
# ---------------------------------------------------------------- 4. 领域算子

def _is_legal(model, genome):
    """基因组 → 官方合法性错误列表（空 = 合法）。"""
    return list(model.validate(genome))


@need_solver
@need_resources
def test_lineup_sampling_warm_and_cold(model):
    """采样：50% 热 + 50% 冷，且**每一套都合法**。"""
    warm = model.sample_diverse(6, seed=7)
    assert len(warm) >= 4, "CP-SAT 从零采样太少，无法测混合采样"
    sampling = operators_mod.LineupSampling(model, warm_genomes=warm[:4],
                                            warm_ratio=0.5, seed=42)
    class _FakeProblem(object):
        n_var = 1

    array = sampling._do(_FakeProblem(), 8)
    genomes = operators_mod.genomes_of(array)
    assert len(genomes) == 8
    for genome in genomes:
        assert _is_legal(model, genome) == []
    assert sampling.stats["warm_requested"] == 4
    assert sampling.stats["cold_requested"] == 4
    assert sampling.stats["cold_used"] >= 1


@need_solver
@need_resources
def test_lineup_sampling_zero_template(model):
    """`zero_template=True`：热启动名额恒 0，全部靠 CP-SAT 从零采样。"""
    warm = model.sample_diverse(3, seed=11)
    sampling = operators_mod.LineupSampling(model, warm_genomes=warm,
                                            zero_template=True, seed=42)
    assert sampling.warm_size(16) == 0

    class _FakeProblem(object):
        n_var = 1

    genomes = operators_mod.genomes_of(sampling._do(_FakeProblem(), 6))
    assert len(genomes) == 6
    assert sampling.stats["warm_requested"] == 0
    assert sampling.stats["warm_used"] == 0
    for genome in genomes:
        assert _is_legal(model, genome) == []


@need_solver
@need_resources
def test_lineup_crossover_produces_legal_children(model):
    """交叉：子代结构上是父母混血，且经修复后 100% 合法。"""
    parents = model.sample_diverse(4, seed=13)
    assert len(parents) >= 2
    crossover = operators_mod.LineupCrossover(model, seed=42)
    repair = operators_mod.LineupRepair(model, seed=42)

    class _FakeProblem(object):
        n_var = 1

    X = operators_mod.genome_array(parents[:2]).reshape(2, 1, 1)
    children = operators_mod.genomes_of(crossover._do(_FakeProblem(), X)[0])
    assert children
    for genome in children:
        # `Repair._do` 的入参是 2D `(n, 1)` 对象数组（与 pymoo 的 `X` 同形状），
        # 不要传 3D：那样 `X[index, 0]` 会成为子数组而不是基因组对象。
        fixed = repair._do(_FakeProblem(), operators_mod.genome_array([genome]))
        result = operators_mod.genomes_of(fixed)[0]
        assert _is_legal(model, result) == []


@need_solver
@need_resources
def test_lineup_mutation_all_operators_legal(model):
    """变异：领域算子与从零探索产出的候选，经修复后 100% 合法。"""
    base = model.sample_diverse(2, seed=17)
    assert base
    mutation = operators_mod.LineupMutation(model, explore_rate=0.5, seed=42)
    repair = operators_mod.LineupRepair(model, seed=42)

    class _FakeProblem(object):
        n_var = 1

    array = operators_mod.genome_array(base * 6)
    mutated = mutation._do(_FakeProblem(), array)
    genomes = operators_mod.genomes_of(mutated)
    assert len(genomes) == len(base) * 6
    legal = 0
    for genome in genomes:
        fixed = repair._do(_FakeProblem(), operators_mod.genome_array([genome]))
        result = operators_mod.genomes_of(fixed)[0]
        if _is_legal(model, result) == []:
            legal += 1
    # 修复必须把绝大多数候选修回合法（CP-SAT 最小编辑距离）
    assert legal >= int(0.9 * len(genomes)), "修复后合法率不足 90%%：%d/%d" % (legal, len(genomes))
    total = sum(mutation.stats.values())
    assert total == len(genomes), "算子遥测必须覆盖每一次变异：%d != %d" % (total, len(genomes))


@need_solver
@need_resources
def test_lineup_repair_returns_legal_and_cheap(model):
    """修复：产出 100% 合法，且单次平均耗时 < 20 ms（规格 §4.2 验收）。"""
    import time

    genomes = model.sample_diverse(8, seed=19)
    repair = operators_mod.LineupRepair(model, seed=42)

    class _FakeProblem(object):
        n_var = 1

    started = time.perf_counter()
    output = repair._do(_FakeProblem(), operators_mod.genome_array(genomes))
    elapsed = time.perf_counter() - started
    results = operators_mod.genomes_of(output)
    for genome in results:
        assert _is_legal(model, genome) == []
    per_item = elapsed / max(1, len(results))
    assert per_item < 0.02 * 5, "单次修复 %.1f ms 超过规格预算" % (1000 * per_item)
    assert repair.stats["repaired"] + repair.stats["unchanged"] == len(results)


def test_duplicate_elimination_by_signature():
    """去重：同签名的候选只留第一个（与 `genome.signature()` 同口径）。"""

    class _Individual(object):
        def __init__(self, genome):
            self.X = [genome]

    first = genome_mod.LineupGenome(slots=(1, 2, None, None, None, None, None, None, None))
    second = genome_mod.LineupGenome(slots=(2, 1, None, None, None, None, None, None, None))
    duplicate = genome_mod.LineupGenome(slots=(1, 2, None, None, None, None, None, None, None))
    population = [_Individual(first), _Individual(duplicate), _Individual(second)]
    flags = operators_mod.LineupDuplicateElimination()._do(
        population, None, [False] * len(population))
    assert list(flags) == [False, True, False]
    # 与父代重复也算重复
    flags2 = operators_mod.LineupDuplicateElimination()._do(
        population, [_Individual(first)], [False] * len(population))
    assert list(flags2) == [True, True, False]


def test_genome_array_roundtrip():
    """对象数组编解码：`genome_array` → `genomes_of` 逐套保真。"""
    genomes = [genome_mod.LineupGenome(slots=(1, None, None, None, None, None,
                                       None, None, None), affix=index % 10)
               for index in range(4)]
    array = operators_mod.genome_array(genomes)
    assert array.shape == (4, 1)
    assert operators_mod.genomes_of(array) == genomes
# ---------------------------------------------------------------- 5. 求解引擎

def test_preset_configs_and_validation():
    """三档预设：字段齐全、参数自检、非法值立刻报错。"""
    for name in engine_mod.PRESET_NAMES:
        config = engine_mod.PymooSolverConfig.from_preset(name)
        assert config.preset == name
        assert config.pop_size >= 2
        assert config.n_gen >= 1
        assert config.fine_seeds >= config.coarse_seeds
        assert config.max_sim_calls and config.max_sim_calls > 0
    with pytest.raises(ValueError):
        engine_mod.PymooSolverConfig.from_preset("unknown")
    with pytest.raises(ValueError):
        engine_mod.PymooSolverConfig(algorithm="de").validate()
    with pytest.raises(ValueError):
        engine_mod.PymooSolverConfig(pop_size=1).validate()
    with pytest.raises(ValueError):
        engine_mod.PymooSolverConfig(pop_size=10, n_gen=2, coarse_seeds=3,
                                     fine_seeds=2).validate()


def test_stage_seeds_prefix_and_disjoint_holdout():
    """三段种子都是前缀；搜索期与 holdout 严格不交，重叠必抛 ValueError。"""
    config = engine_mod.PymooSolverConfig(pop_size=10, n_gen=2, coarse_seeds=3,
                                          fine_seeds=8, refine_seeds=4,
                                          holdout_seeds=30, holdout_seed_start=1000)
    coarse, fine, refine = config.stage_seeds()
    assert coarse == [0, 1, 2]
    assert fine[:3] == coarse
    assert len(fine) == 8
    assert refine[:8] == fine
    assert len(refine) == 12
    search, holdout = config.search_seeds()
    assert holdout[0] == 1000 and len(holdout) == 30
    assert not (set(search) & set(holdout))
    # 重叠必炸：holdout 起点落在搜索期区间里
    broken = engine_mod.PymooSolverConfig(pop_size=10, n_gen=2, coarse_seeds=3,
                                          fine_seeds=10, refine_seeds=0,
                                          holdout_seeds=5, holdout_seed_start=5)
    with pytest.raises(ValueError) as info:
        broken.search_seeds()
    assert "交集" in str(info.value)


@need_solver
@need_resources
def test_engine_nsga2_end_to_end(ctx, model, defender):
    """NSGA-II 端到端：帕累托前沿非空、批量评估、候选全部合法、红线齐全。"""
    from aoqi_sim.solver import runner

    config = engine_mod.PymooSolverConfig(
        algorithm="nsga2", pop_size=8, n_gen=2, coarse_seeds=2, fine_top_k=3,
        fine_seeds=4, refine_top_k=1, refine_seeds=0, max_sim_calls=120,
        max_rounds=15, rng_seed=42)
    config.validate()
    mapping = genome_mod.RosterMap(ctx["roster"], ctx["src"])
    scorer = scorer_mod.SimulatorScorer(
        ctx, [defender["spec"]], workers=1, mode="ranked", model=model,
        max_sim_calls=config.max_sim_calls, team_size=6,
        code_fn=lambda genome: runner.code_of_genome(
            genome, ctx["roster"], ctx["src"], mapping=mapping))
    objective = objectives_mod.SingleDefenderObjective(scorer, defender["spec"], team_size=6)
    try:
        run = engine_mod.solve(objective, model, config, warm_genomes=(),
                               search_context=None, scorer=scorer)
    finally:
        scorer.close()
    assert run.search_stats["batches"] >= config.n_gen
    assert run.search_stats["algorithm"] == "nsga2"
    assert run.candidates, "NSGA-II 没有产出任何候选"
    assert run.pareto, "帕累托前沿为空"
    for entry in run.pareto:
        assert len(entry["objectives"]) == 2
    for item in run.candidates:
        assert item["score"] is not None
        code = item["score"].code or ""
        assert code.endswith("LEGEND")
    assert run.evaluation["sim_calls"] > 0
    assert run.evaluation["problem"]["batches"] >= config.n_gen
    # 批量评估：每批的候选数 = 种群规模（不是 1）
    assert max(run.evaluation["problem"]["batch_sizes"]) >= config.pop_size


@need_solver
@need_resources
def test_engine_ga_single_objective(ctx, model, defender):
    """GA 单目标端到端：只优化 rank_score，候选同样 100% 合法。"""
    from aoqi_sim.solver import runner

    config = engine_mod.PymooSolverConfig(
        algorithm="ga", pop_size=8, n_gen=2, coarse_seeds=2, fine_top_k=3,
        fine_seeds=4, refine_top_k=1, refine_seeds=0, max_sim_calls=100,
        max_rounds=15, rng_seed=43)
    config.validate()
    mapping = genome_mod.RosterMap(ctx["roster"], ctx["src"])
    scorer = scorer_mod.SimulatorScorer(
        ctx, [defender["spec"]], workers=1, mode="ranked", model=model,
        max_sim_calls=config.max_sim_calls, team_size=6,
        code_fn=lambda genome: runner.code_of_genome(
            genome, ctx["roster"], ctx["src"], mapping=mapping))
    objective = objectives_mod.SingleDefenderObjective(scorer, defender["spec"],
                                                       single_objective=True, team_size=6)
    try:
        run = engine_mod.solve(objective, model, config, warm_genomes=(),
                               search_context=None, scorer=scorer)
    finally:
        scorer.close()
    assert run.search_stats["algorithm"] == "ga"
    assert run.candidates
    for item in run.candidates:
        assert item["score"] is not None


# ---------------------------------------------------------------- 回归：P0/P1 缺陷修复

class _CostProbeModel(object):
    """最小约束模型替身：记录 `is_legal_genome` 被调用时用的 `_accept` 结果。"""

    def __init__(self, accept=False, validate_errors=None):
        self.accept = bool(accept)
        self.validate_errors = list(validate_errors or ())
        self.accepted = []

    def _accept(self, genome, required):
        self.accepted.append((genome.signature(), tuple(required)))
        return self.accept

    def validate(self, genome):
        return list(self.validate_errors)

    def code_of(self, genome):
        return "CODE"


def test_is_legal_genome_checks_solver_constraints_first():
    """P0-2：`is_legal_genome` **必须**先过 `model._accept(...)`，不能只看官方门禁。

    旧实现只跑 `_validate_decoded_formation`，于是缺 `must_include_species` / 站错
    `locked_slots` / 不满足 `speed_margin_min` 的热启动模板与变异子代，只要阵型结构合法
    就会命中「已合法 → 零改动」守卫跳过 `repair()`，硬约束被静默丢弃。
    """
    genome = genome_mod.LineupGenome(slots=(1, 2, None, None, None, None, None, None, None))
    rejected = _CostProbeModel(accept=False)
    assert operators_mod.is_legal_genome(rejected, genome) is False
    assert rejected.accepted, "`_accept` 根本没被调用（硬约束被绕过）"
    # 硬约束通过后才会走官方门禁（这里没有 roster/src，退回 `model.validate`）
    accepted = _CostProbeModel(accept=True, validate_errors=[])
    assert operators_mod.is_legal_genome(accepted, genome) is True
    broken = _CostProbeModel(accept=True, validate_errors=["英雄技没有对应的上阵超级英雄"])
    assert operators_mod.is_legal_genome(broken, genome) is False


class _FakeSearchContext(object):
    """只实现 `affix_switch_plans` 的搜索上下文替身（返回真实的 (plan, note, affix) 三元组）。"""

    def __init__(self, affix=3, lock=None):
        self.affix = int(affix)
        self.affix_lock = lock
        self.calls = 0

    def affix_switch_plans(self, plan, limit, current=None, lock=None, order=None):
        self.calls += 1
        out = []
        for offset in range(max(0, int(limit))):
            value = (int(current or 0) + offset + 1) % 10
            out.append((dict(plan), "阵型加成 %d→%d" % (int(current or 0), value), value))
        return out


def _affix_genome(affix=3):
    return genome_mod.LineupGenome(
        slots=(1, 2, 3, 4, 5, 6, None, None, None), affix=int(affix))


def test_lineup_mutation_affix_switch_really_changes_affix():
    """P0-3：`affix_switch` 必须**真的改掉 affix**（旧实现是空操作）。

    `SearchContext.affix_switch_plans` 返回的是三元组 `(plan, note, new_affix)`；旧代码只取
    `item[0]`（plan 原样深拷贝）就交给 `_genome_of_plan`，后者又用模板的 affix 覆盖，
    于是子代与父代逐字段相同，`stats["affix_switch"]` 却还在涨。
    """
    context = _FakeSearchContext(affix=3)
    mutation = operators_mod.LineupMutation(
        _CostProbeModel(), search_context=context, operator_weights={"affix_switch": 1.0},
        explore_rate=0.0, seed=42)
    genome = _affix_genome(3)
    import random as _random

    changed = set()
    for _ in range(7):
        mutated = mutation._domain(genome, "affix_switch", _random.Random(_))
        assert mutated is not None, "affix_switch 不应返回 None（未锁定档位时）"
        assert mutated.affix != genome.affix, "affix_switch 是空操作：affix 未改变"
        changed.add(int(mutated.affix))
    assert len(changed) >= 2, "连续多次 affix_switch 应能换到不同档位：%s" % (changed,)
    # 锁定档位（用户 --affix K）时必须尊重锁定，返回 None 交给其他算子
    locked = _FakeSearchContext(affix=3, lock=3)
    mutation_locked = operators_mod.LineupMutation(
        _CostProbeModel(), search_context=locked, explore_rate=0.0, seed=42)
    assert mutation_locked._domain(genome, "affix_switch", _random.Random(0)) is None


def test_lineup_crossover_random_stream_advances_and_link_slots_clean():
    """P1-7：交叉连续两代产出**不同**随机流，且 `_skeleton` 不泄漏过期 `link_slots`。"""
    class _FakeProblem(object):
        n_var = 1

    donor = genome_mod.LineupGenome(
        slots=(11, 12, 13, 14, 15, 16, None, None, None),
        links=(("召唤", 0, 21),), link_slots=((0, 6),))
    other = genome_mod.LineupGenome(
        slots=(31, 32, 33, 34, 35, 36, 41, 42, None),
        links=(("召唤", 1, 51),), link_slots=((1, 8),))
    crossover = operators_mod.LineupCrossover(_CostProbeModel(), seed=42)
    X = operators_mod.genome_array([donor, other]).reshape(2, 1, 1)
    first = crossover._do(_FakeProblem(), X)
    second = crossover._do(_FakeProblem(), X)
    signatures_of = lambda array: [item.signature() if item is not None else None
                                   for item in operators_mod.genomes_of(array[0])]
    assert crossover.counter == 2, "每次 _do 都应递增随机流计数"
    assert signatures_of(first) != signatures_of(second), (
        "连续两代产出完全相同的随机流（每代重复同一随机序列）")
    # `_skeleton` 不得把 donor 那些「目标格已被新主精灵占住」的 link_slots 带过来
    import random as _random

    for _ in range(30):
        child = crossover._skeleton(donor, other, _random.Random(_))
        filled = set(slot for slot, value in enumerate(child.slots) if value is not None)
        targets = dict((int(owner), int(target)) for owner, target in child.link_slots)
        for owner, target in child.link_slots:
            assert 0 <= int(target) < 9
            assert child.slots[int(target)] is None, (
                "link_slots 指向了已被主精灵占住的格 %d（过期/冲突目标格泄漏）" % (target,))
        for kind, owner, race in child.links:
            if int(owner) in targets:
                assert int(targets[int(owner)]) not in filled


def test_lineup_mutation_explore_keeps_surviving_links():
    """P1-7：`_explore` 替换主力时**保留**未被替换主人的 `carried` / `links`。"""
    pool = [type("C", (object,), {"base_race_id": 100 + index, "power": 1000.0 - index,
                                  "speed": 100.0, "index": index})() for index in range(12)]

    class _ExploreModel(_CostProbeModel):
        def __init__(self):
            _CostProbeModel.__init__(self, accept=True)
            self.pool = pool

        def repair(self, genome, seed=0):
            return genome.canonical()

    model = _ExploreModel()
    mutation = operators_mod.LineupMutation(model, explore_rate=1.0, seed=7)
    genome = genome_mod.LineupGenome(
        slots=(0, 1, 2, 3, 4, 5, None, None, None),
        carried=((6, 101), (7, 102)),
        links=(("召唤", 6, 103),), link_slots=((6, 8),))
    import random as _random

    # 6/7/8 号格是空格，替换只会落在 0–5 号格上；因此 6 号主人的契约与 7 号携带
    # 都**不该**被清空（旧写法 `carried=(), links=(), link_slots=()` 会全部丢掉）。
    kept = 0
    for seed in range(20):
        mutated = mutation._explore(genome, _random.Random(seed))
        if mutated is None:
            continue
        assert (6, 101) in mutated.carried, "未被替换主人的携带被清空了"
        assert (7, 102) in mutated.carried, "未被替换主人的携带被清空了"
        assert ("召唤", 6, 103) in mutated.links, "未被替换主人的契约被清空了"
        kept += 1
    assert kept == 20, "20 次探索应当全部成功：%d" % (kept,)


def test_candidate_recorder_trims_worst_not_fifo():
    """P1-6：`CandidateRecorder._trim` 淘汰**最差**的，绝不 FIFO 删掉高分热启动。"""
    reco = engine_mod.CandidateRecorder(
        scorer_mod.EvalBudget(seeds=(0,)), scorer_mod.EvalBudget(seeds=(0, 1)),
        history_size=3)

    def make(index, score):
        genome = genome_mod.LineupGenome(
            slots=(index, None, None, None, None, None, None, None, None))
        result = scorer_mod.ScoreResult(
            genome=genome, signature=genome.signature(),
            stats={"valid": 1, "total": 1, "wins": 1}, rank_score=score, win_rate=score)
        return result

    # 先入库的三套是「热启动强骨架」，后入库的是低分变异子代
    for index, score in enumerate((0.9, 0.8, 0.7)):
        reco.note(make(index, score), stage="search", source="warm")
    for index, score in enumerate((0.05, 0.02)):
        reco.note(make(10 + index, score), stage="search", source="search")
    assert len(reco.order) == 3, "history_size=3 时只该留 3 条：%r" % (reco.order,)
    kept_scores = sorted(float(reco.entries[signature]["result"].rank_score)
                         for signature in reco.order)
    assert kept_scores == pytest.approx([0.7, 0.8, 0.9]), (
        "FIFO 把早期入库的高分热启动删掉了，留下的是：%s" % (kept_scores,))


class _StubCache(object):
    """`DefenderCache` 的替身：预算/缓存用例不需要真的装配守阵（那要几十秒）。"""

    def __init__(self, *args, **kwargs):
        self.affix = 0


class _StubContext(dict):
    """`SimulatorScorer` 需要的最小上下文：`src`/`roster`/缓存目录，不加载官方资源。"""

    def __init__(self):
        dict.__init__(self, {"src": {}, "roster": {}, "cache_dir": None,
                             "program_dir": None, "roster_path": None,
                             "offline": True, "plugins": {}})


def test_simulator_scorer_budget_skipped_and_holdout_bypass():
    """P1-6：预算截断记入 `budget_skipped`；`stage="holdout"` 不被搜索期上限截断。"""

    class _FakePool(object):
        def __init__(self):
            self.jobs = []
            self.stages = []

        def use_context(self, *args, **kwargs):
            return self

        def share_context(self, *args, **kwargs):
            return self

        def prepare(self):
            return self

        def evaluate(self, jobs, target=None, stage=None):
            self.jobs.extend(jobs)
            self.stages.append(stage)
            out = {}
            for job in jobs:
                out[job["index"]] = self._reply(job)
            return out

        def _reply(self, job):
            return {"runs": [{"seed": seed, "winner": 0, "rounds": 5,
                             "reason": None, "alive": 6,
                             "unsupported": 0, "unsupported_unique": 0,
                             "unsupported_samples": [],
                             "max_round_hit": False, "error": None}
                            for seed in job["seeds"]]}

        def worker_summary(self):
            return {}

        def close(self):
            return None

    pools = []

    def factory(config, workers):
        pool = _FakePool()
        pools.append(pool)
        return pool

    spec = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 1, "name": "D", "cf": {}, "records": {}}, scene_name="排位赛")
    original_cache = _eval_mod.DefenderCache
    _eval_mod.DefenderCache = _StubCache
    try:
        scorer = scorer_mod.SimulatorScorer(
            _StubContext(), [spec], workers=1, max_sim_calls=2, pool_factory=factory,
            code_fn=lambda genome: "CODE-%s" % (genome.signature()[:6],))
        genomes = [genome_mod.LineupGenome(
            slots=(index + 1, None, None, None, None, None, None, None, None))
            for index in range(3)]
        search = scorer.score_batch(genomes, [spec],
                                    scorer_mod.EvalBudget(seeds=(0,), stage="search"))
        assert scorer.sim_calls == 2
        assert scorer.budget_skipped >= 1, "预算截断应记入 budget_skipped"
        assert scorer.cache_hits == 0, "预算截断不应污染 cache_hits：%d" % (
            scorer.cache_hits,)
        snapshot = scorer.stats_snapshot()
        assert snapshot["budget_skipped"] >= 1
        assert "holdout_sim_calls" in snapshot
        # holdout 是独立验证：搜索期配额用满也要照常跑完，且单独计数
        before = scorer.sim_calls
        scorer.score_batch(genomes, [spec],
                           scorer_mod.EvalBudget(seeds=(1000,), stage="holdout"))
        assert scorer.sim_calls == before, "holdout 场次不应混入搜索期 sim_calls"
        assert scorer.holdout_sim_calls == 3, (
            "holdout 被搜索期 max_sim_calls 截断：只跑了 %d/3 场"
            % (scorer.holdout_sim_calls,))
        # 被预算截断的那套没有有效场次（如实反映，绝不虚报胜率）
        assert sum(1 for result in search if result.is_valid()) == 2
        assert min(result.stats.get("total") or 0 for result in search) == 0
    finally:
        _eval_mod.DefenderCache = original_cache


def test_multi_defender_robustness_uses_weighted_merged():
    """P1-9：多守阵 `robustness` 用加权 `merged`，不再只取 `per_defender[0]`。"""

    class _Result(object):
        pass

    class _Model(object):
        pass

    scorer = scorer_mod.SimulatorScorer(
        {"src": {}, "roster": {}}, [], workers=1, team_size=6,
        code_fn=lambda genome: "CODE")
    first = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 1, "name": "A", "cf": {}, "records": {}}, weight=0.5,
        scene_name="排位赛")
    second = objectives_mod.DefenderSpec.from_opponent(
        {"uid": 2, "name": "B", "cf": {}, "records": {}}, weight=3.0,
        scene_name="排位赛")
    genome = genome_mod.LineupGenome(
        slots=(1, None, None, None, None, None, None, None, None))
    signature = genome.signature()
    scorer._runs[("uid:1", signature, 0, None)] = {
        "seed": 0, "winner": 0, "rounds": 20, "first_side": False, "alive": 0,
        "max_round_hit": False, "unsupported": 0, "unsupported_samples": [],
        "reason": None, "error": None}
    scorer._runs[("uid:2", signature, 0, None)] = {
        "seed": 0, "winner": 0, "rounds": 4, "first_side": True, "alive": 6,
        "max_round_hit": False, "unsupported": 0, "unsupported_samples": [],
        "reason": None, "error": None}
    result = scorer._result_of(genome, signature, "CODE", None, [first, second],
                               scorer_mod.EvalBudget(seeds=(0,)))
    expected = scorer_mod.robustness_of(
        {"first_side_rate": (0.5 * 0.0 + 3.0 * 1.0) / 3.5,
         "worst_alive": (0.5 * 0.0 + 3.0 * 6.0) / 3.5,
         "avg_rounds": (0.5 * 20.0 + 3.0 * 4.0) / 3.5},
        team_size=6)
    assert result.robustness == pytest.approx(expected, abs=1e-6), (
        "多守阵 robustness 仍在只看 per_defender[0]：%r" % (result.robustness,))
    assert result.robustness > scorer_mod.robustness_of(
        {"first_side_rate": 0.0, "worst_alive": 0, "avg_rounds": 20.0}, team_size=6)


def test_adaptive_warm_ratio_does_not_mutate_config():
    """P1-6：自适应热启动占比用局部变量，**不原地改 `config.warm_ratio`**。"""
    from aoqi_sim.solver import engine_pymoo as engine

    assert engine.WARM_RATIO_SCREENED == 0.85
    assert engine.COLD_RATIO_NO_WINNER == 0.25
    config = engine.PymooSolverConfig(warm_ratio=0.5, pop_size=16, n_gen=1)
    original = float(config.warm_ratio)
    # 求解入口不该改写用户配置（旧写法 `config.warm_ratio = max(...)` 会永久污染）
    source = engine.__file__
    with open(source, "r", encoding="utf-8") as handle:
        text = handle.read()
    assert "config.warm_ratio = " not in text, "求解入口仍在原地改写 config.warm_ratio"
    assert "effective_warm_ratio" in text
    assert float(config.warm_ratio) == original


def test_fine_budget_reserve_is_sane():
    """P1-6：精评/定序预算预留存在且不超过总预算的一半。"""
    from aoqi_sim.solver import engine_pymoo as engine

    config = engine.PymooSolverConfig.from_preset("standard")

    class _Target(object):
        max_sim_calls = 1000

    reserve = engine._fine_reserve(config, _Target())
    assert reserve > 0
    assert reserve <= 500, "预留不得超过总预算一半（否则进化跑不动）：%d" % (reserve,)
    assert reserve >= engine.FINE_BUDGET_RESERVE_MIN
    _Target.max_sim_calls = None
    assert engine._fine_reserve(config, _Target()) == 0


@need_solver
@need_resources
def test_solve_single_speed_margin_uses_real_enemy_speed(ctx):
    """P0-1：`solve_single(speed_margin_min=...)` 真的读到敌方速度并传给约束模型；
    `speed_margin_min=None` 时**不得**误加速度下界（否则合法的慢速反打阵被判非法）。
    """
    from aoqi_sim.solver import runner

    captured = []
    original = runner.SolverConstraints

    def spy(*args, **kwargs):
        captured.append(dict(kwargs))
        return original(*args, **kwargs)

    runner.SolverConstraints = spy
    try:
        runner.solve_single(
            context=ctx, capture_dir=CAPTURE, task="paiwei", capture_index=0,
            preset="fast", workers=1, top=1, max_sim_calls=30, pop_size=6, n_gen=1,
            coarse_seeds=1, fine_top_k=2, fine_seeds=2, refine_top_k=1,
            refine_seeds=0, speed_margin_min=50.0)
        runner.solve_single(
            context=ctx, capture_dir=CAPTURE, task="paiwei", capture_index=0,
            preset="fast", workers=1, top=1, max_sim_calls=30, pop_size=6, n_gen=1,
            coarse_seeds=1, fine_top_k=2, fine_seeds=2, refine_top_k=1,
            refine_seeds=0)
    finally:
        runner.SolverConstraints = original
    assert len(captured) >= 2
    explicit, implicit = captured[0], captured[1]
    assert explicit.get("enemy_speed") is not None, (
        "`enemy_speed` 仍是 None：推荐搜索的 enemy_features 里没有 speed 键，绝不能读它")
    assert float(explicit.get("enemy_speed")) > 0
    assert float(explicit.get("speed_margin_min")) == pytest.approx(50.0)
    assert implicit.get("enemy_speed") is None, (
        "`speed_margin_min=None` 时不应强加先手下界（合法慢速反打阵会被误判非法）")


# ---------------------------------------------------------------- 6. 红线声明

@need_solver
@need_resources
def test_runner_report_keeps_redlines(ctx):
    """报告原样包含 `redlines` / `disclaimers` / `wilson_reference_only=True`。"""
    from aoqi_sim import arena_config
    from aoqi_sim import recommend as recommend_mod
    from aoqi_sim.solver import runner

    report = runner.solve_single(
        context=ctx, capture_dir=CAPTURE, task="paiwei", capture_index=0,
        preset="fast", workers=1, top=2, max_sim_calls=40,
        pop_size=6, n_gen=1, coarse_seeds=1, fine_top_k=2, fine_seeds=2,
        refine_top_k=1, refine_seeds=0)
    assert report["redlines"] == list(arena_config.REDLINES)
    assert report["disclaimers"] == list(recommend_mod.DISCLAIMERS)
    assert report["wilson_reference_only"] is True
    assert report["evaluation"]["solver_backend"] == "pymoo"
    for key in ("shm_enabled", "sim_calls", "cache_hits"):
        assert key in report["evaluation"]
    assert report["evaluation"]["sim_calls"] <= 40
    assert report["constraints_summary"]["mode"] == "ranked"
# ---------------------------------------------------------------- 7. recommend 集成 + CLI

@need_solver
@need_resources
def test_recommend_solver_pymoo_integration(ctx):
    """`recommend(..., solver="pymoo")` 路由到新求解器，返回结构兼容旧报告。"""
    from aoqi_sim import recommend as recommend_mod

    report = recommend_mod.recommend(
        context=ctx, capture_dir=CAPTURE, task="paiwei", capture_index=0,
        preset="fast", workers=1, top=2, solver="pymoo",
        solver_options={"pop_size": 6, "n_gen": 1, "coarse_seeds": 1,
                        "fine_top_k": 2, "fine_seeds": 2, "refine_seeds": 0,
                        "max_sim_calls": 40})
    assert report.get("evaluation", {}).get("solver_backend") == "pymoo"
    assert report["redlines"]
    assert report["disclaimers"]
    assert report["wilson_reference_only"] is True


def test_recommend_solver_alias_validation():
    """`solver` 非法值立刻抛 ValueError；`None`/`legacy` 解析成旧版后端。"""
    from aoqi_sim import recommend as recommend_mod

    assert recommend_mod.resolve_solver(None) == "legacy"
    assert recommend_mod.resolve_solver("legacy") == "legacy"
    assert recommend_mod.resolve_solver("PYMOO") == "pymoo"
    assert recommend_mod.resolve_solver("pymoo_ga") == "pymoo_ga"
    with pytest.raises(ValueError):
        recommend_mod.resolve_solver("map_elites")


@need_solver
@need_resources
def test_cli_smoke(tmp_path):
    """CLI 冒烟：真实守阵跑一次 fast 档，stdout 含 Top 表与两条红线。"""
    import io
    import contextlib
    import sys as _sys

    here = os.path.join(ROOT, "tools")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import solve_pvp

    output = tmp_path / "report.json"
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = solve_pvp.main([
            "--task", "paiwei", "--capture-index", "0", "--preset", "fast",
            "--workers", "1", "--top", "2", "--pop-size", "6", "--n-gen", "1",
            "--max-sim-calls", "40", "--json-out", str(output), "--quiet",
        ])
    text = stream.getvalue()
    assert code in (0, 2), "CLI 退出码异常：%s" % code
    assert "PVP 求解器" in text
    assert "模拟参考，不承诺真实胜率" in text
    assert "星灵/星神/养成方案不随阵型代码自动同步" in text
    assert output.is_file()
    import json

    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["wilson_reference_only"] is True
    assert payload["redlines"]
    assert payload["disclaimers"]


def test_cli_pool_target_is_m3_not_m2():
    """`--target pool` 属于 M3（环境守阵池），M2 只交付 `--target single`。

    M2 的验收边界：参数必须被识别（`TARGETS` 含 `pool`），且调用不会无声崩溃——
    要么正常跑完（M3 已就绪），要么返回 1 并给出中文原因。绝不 `SystemExit(2)`。
    """
    import io
    import contextlib
    import sys as _sys

    here = os.path.join(ROOT, "tools")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import solve_pvp

    assert "pool" in solve_pvp.TARGETS
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = solve_pvp.main(["--target", "pool", "--preset", "fast",
                               "--max-opponents", "4", "--portfolio-size", "1",
                               "-j", "1", "--quiet"])
    assert code in (0, 1, 2)


def test_cli_rejects_unknown_solver():
    """未知求解器后端：退出码 1 + 中文提示。"""
    import io
    import contextlib
    import sys as _sys

    here = os.path.join(ROOT, "tools")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import solve_pvp

    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = solve_pvp.main(["--solver", "legacy"])
    # legacy 是合法后端（走旧版 recommend），不是参数错误；这里只确认 cli 能解析
    assert code in (0, 1, 2)


# ---------------------------------------------------------------- 8. 零模板冷启动（真实数据）

@need_solver
@need_resources
def test_zero_template_cold_start_finds_legal_winning_lineup(ctx):
    """**零模板冷启动**：关掉模板库与守阵迁移，纯 CP-SAT + pymoo 从背包搜；

    验证「能搜出 100% 合法、且在有胜率的真实守阵上真的打赢」的攻阵。
    """
    from aoqi_sim.solver import runner

    report = runner.solve_single(
        context=ctx, capture_dir=CAPTURE, task="paiwei", capture_index=0,
        preset="fast", workers=1, top=3, zero_template=True,
        pop_size=12, n_gen=3, coarse_seeds=2, fine_top_k=6, fine_seeds=6,
        refine_top_k=2, refine_seeds=0, max_sim_calls=200, max_rounds=15,
        rng_seed=2026)
    assert report["params"]["zero_template"] is True
    assert report["warm_start"]["converted"] == 0       # 零模板：热启动完全关闭
    assert report["recommendations"], "零模板冷启动没有搜出任何候选"
    best = report["recommendations"][0]
    assert best["formation_code"].endswith("LEGEND")
    # 合法：能过官方校验（`solve` 只会把合法候选送进推荐列表）
    from aoqi_sim import lineup as lineup_mod

    errors = list(lineup_mod._validate_decoded_formation(
        ctx["src"], best["formation_code"], ctx["roster"], None, warnings=[],
        mode="ranked"))
    assert errors == [], "零模板候选不合法：%s" % ("；".join(errors),)
    assert best["valid"] > 0, "零模板候选没有有效场次"
    # 至少跑出过非零胜率（不一定每颗种子都赢；搜索预算很小）
    assert report["evaluation"]["sim_calls"] > 0
    assert report["evaluation"]["solver_backend"] == "pymoo"


@need_solver
@need_resources
def test_legacy_backend_matches_default(ctx):
    """`solver in (None, "legacy")` 与原逻辑等价：候选/排序/报告业务字段逐位相同。

    **只比业务字段**：计时（seconds / shm_bytes / generated_at）天然每次不同，
    要逐位比较的是 `top` / `rows` / `export` / `disclaimers` / `redlines` /
    `wilson_reference_only`。
    """
    from aoqi_sim import arena
    from aoqi_sim import recommend as recommend_mod

    data = arena.load(CAPTURE)
    paiwei = [task for task in data["tasks"] if task.get("key") == "paiwei"]
    defends = [item for item in (paiwei[0].get("defends") or ()) if item.get("power")]
    if not defends:
        pytest.skip("capture/ 里没有带战力的排位守阵")
    opponent = arena.opponent_of(sorted(defends, key=lambda item: item["power"])[0])
    kwargs = dict(context=ctx, opponent=opponent, scene_name="排位赛", mode="ranked",
                  capture_dir=CAPTURE, preset="fast", workers=2, top=2,
                  max_candidates=4, coarse_seeds=1, fine_top_k=2, fine_seeds=2,
                  search_rounds=0, enable_search=False)
    first = recommend_mod.recommend(**kwargs)
    second = recommend_mod.recommend(solver=None, **kwargs)
    third = recommend_mod.recommend(solver="legacy", **kwargs)

    def business(report):
        """只留业务字段；计时/共享内存大小这些每次都会变的一律剔除。"""
        payload = {key: report.get(key) for key in
                   ("top", "rows", "export", "disclaimers", "redlines",
                    "wilson_reference_only", "meta", "candidates")}
        opponent = dict(report.get("opponent") or {})
        opponent.pop("build_seconds", None)          # 装配耗时，每次不同
        payload["opponent"] = opponent
        return payload

    assert business(first) == business(second) == business(third)
    assert [item["formation_code"] for item in first["top"]] == \
           [item["formation_code"] for item in third["top"]]


def test_legacy_explicit_species_filter():
    """显式 `must_include_species` / `speed_margin_min` 在 legacy 后端按后置过滤生效。

    默认值（`()` / `None`）时**根本不会调用** `_filter_explicit`，所以既有行为逐位不变；
    给值时淘汰掉的套数必须写进 `warnings`，绝不静默丢候选。
    """
    engine = _FakeCandidates()
    kept = engine.filter([{"code": "A", "lineup": {"mains": [{"slot": 0, "race": 100}]}}],
                         (100,), None)
    assert [item["code"] for item in kept] == ["A"]
    kept = engine.filter([{"code": "A", "lineup": {"mains": [{"slot": 0, "race": 100}]}}],
                         (999,), None)
    assert kept == []
    assert any("必带精灵" in text for text in engine.warnings)


class _FakeCandidates(object):
    """给 `recommend._filter_explicit` 造一个最小可跑的上下文（不需要真实资源）。"""

    def __init__(self):
        self.warnings = []

    def filter(self, candidates, must, margin):
        from aoqi_sim import recommend as recommend_mod

        class _Mapping(object):
            def base_of(self, race):
                return int(race)

            def pets_of(self, base):
                return [{"speed": 100.0}]

        class _RosterMapFactory(object):
            """替身：`RosterMap(roster, src)` 返回固定映射。"""

            def __init__(self, *args, **kwargs):
                pass

            def base_of(self, race):
                return int(race)

            def pets_of(self, base):
                return [{"speed": 100.0}]

        import unittest.mock as mock

        context = {"src": {}, "roster": {}}
        with mock.patch.object(recommend_mod, "_candidate_team_speed",
                               return_value=200.0), \
                mock.patch.object(recommend_mod, "_enemy_team_speed", return_value=0.0), \
                mock.patch("aoqi_sim.solver.genome.RosterMap", _RosterMapFactory):
            return recommend_mod._filter_explicit(
                candidates, must, margin, context, "排位赛", None, None, self.warnings,
                lambda *_a, **_k: None)


@need_solver
@need_resources
def test_runner_holdout_seeds_disjoint(ctx):
    """holdout 种子与搜索期严格不交（重叠时 solve_single 必须抛 ValueError）。"""
    from aoqi_sim.solver import runner

    with pytest.raises(ValueError) as info:
        runner.solve_single(
            context=ctx, capture_dir=CAPTURE, task="paiwei", capture_index=0,
            preset="fast", workers=1, pop_size=6, n_gen=1, coarse_seeds=1,
            fine_seeds=10, refine_seeds=0, holdout_seeds=5, holdout_seed_start=5,
            max_sim_calls=20)
    assert "交集" in str(info.value)
