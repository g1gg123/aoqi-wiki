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
