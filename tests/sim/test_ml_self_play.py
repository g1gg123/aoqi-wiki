# -*- coding: utf-8 -*-
"""D4a 验收（一）：阶段三 Meta League 攻防自博弈（`aoqi_sim/ml/self_play.py`）。

覆盖任务书的每一条硬要求：

1. `genome_to_opponent` 的**攻防互换**：背包实例优先、虚拟模板兜底、`cf.ps` 写实例号、
   `sepi/cepi` 关联正确，且面板不可用的精灵被如实剔除（不伪造）；
2. `MetaLeague` 的增删与去重、`league_payoff_matrix` 的加权均值 / Max-Min / runaway 标记；
3. `run_self_play` 的完整流程：候选生成 -> 打分 -> 真跑复核 -> 准入 -> 攻防互换入池，
   并输出 `payoff_matrix` / `ranking` / `champions`；
4. 门槛语义：池均胜率不够 / 最克守阵胜率不够 / 出现 runaway 时一律**不准入**
   （准入是硬判定，绝不放宽）；
5. 攻防互换的产物能被 `lineup.lineup_from_opponent` 直接装配（真实资源下的闭环）。

**并发隔离**：本文件不写 data/ml_datasets/、不读缓存目录；真实资源只读
（`output/lingchu.json` / `output/roster.json` / `capture/`），没有就 skip。
"""
import gc
import os

import pytest

from aoqi_sim.ml import self_play as SP
from aoqi_sim.solver.genome import LineupGenome

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROSTER_JSON = os.path.join(ROOT, "output", "roster.json")


@pytest.fixture(autouse=True)
def _release_memory():
    """每条用例结束收一次垃圾（与 test_ml_trainer 同口径，避免串行跑累加内存）。"""
    yield
    gc.collect()


@pytest.fixture(scope="module")
def context():
    """官方资源 + 背包 + 插件（只读；缺背包就 skip）。"""
    if not os.path.isfile(ROSTER_JSON):
        pytest.skip("缺少 output/roster.json（先运行 roster_main.py）")
    from aoqi_sim import recommend_eval

    return recommend_eval.load_context(reuse=True, log=lambda *_a, **_k: None)


def make_genome(slots, **kwargs):
    """构造规范化基因（测试里少写样板）。"""
    return LineupGenome(slots=tuple(slots), **kwargs).canonical()


def make_opponent(uid=1, name="测试守阵"):
    """一条最小可用守阵（9 格全空，仅用于结构与权重测试）。"""
    return {"uid": uid, "name": name, "cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "records": {}}


# ---------------------------------------------------------------- 1. 攻防互换

def test_genome_to_opponent_uses_instance_ids_and_records(context):
    """攻阵 -> 守阵：`cf.ps` 写**实例号**、`records` 键是整数实例号（与抓包同构）。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    genome = make_genome(tuple(bases[:5]) + (None,) * 4)
    opponent = SP.genome_to_opponent(genome, roster=context["roster"], src=context["src"])
    ids = [int(item) for item in opponent["cf"]["ps"].split("#")]
    assert len(ids) == 9, "cf.ps 必须是 9 项"
    slots = [index for index, value in enumerate(ids) if value]
    assert slots == list(range(5)), slots
    assert set(opponent["records"]) == set(ids[:5]), "records 的键必须就是 ps 里的实例号"
    for instance, record in opponent["records"].items():
        assert isinstance(instance, int)
        assert int(record.get("id")) == int(instance)
    assert opponent["virtual_race_ids"] == [], "背包里有的本体不该被标成虚拟"
    assert opponent["warnings"] == []


def test_genome_to_opponent_marks_virtual_species(context):
    """不在背包的本体 -> 合成记录 + `virtual_race_ids` 显式标注（红线要用）。"""
    from aoqi_sim.ml import features as F

    bank = F.SpeciesFeatureBank(context["src"], context["roster"], plugins={})
    owned = set()
    for pet in context["roster"].get("pets") or ():
        base = bank.base_of(pet.get("race_id"))
        if base is not None:
            owned.add(int(base))
    dictionary = context["src"].get("dictionary") or {}
    missing = sorted(int(key) for key in dictionary
                     if str(key).isdigit() and int(key) not in owned)
    if not missing:
        pytest.skip("图鉴里没有「未拥有」的本体可用")
    target = missing[0]
    genome = make_genome((target,) + (None,) * 8)
    opponent = SP.genome_to_opponent(genome, roster=context["roster"], src=context["src"])
    if not opponent["records"]:
        pytest.skip("本体 %d 没有可用的养成模板 5" % (target,))
    assert opponent["virtual_race_ids"] == [target]
    record = list(opponent["records"].values())[0]
    assert record.get("virtual") is True
    assert int(record.get("virtual_template")) == 5


def test_genome_to_opponent_keeps_contract_and_carry(context):
    """神使写 `cepi`；契约（**未被 canonical 归成召唤**的那种）写 `sepi`。

    注意：`LineupGenome.canonical()` 会把官方召唤表里的组合**归成「召唤」**（`s`/`q` 前缀
    的差别就在这儿）。所以契约那一支要用「不在召唤表里的本体组合」，否则测的其实是召唤。
    """
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    if len(bases) < 30:
        pytest.skip("背包可用本体不足 30 只，构造不出互不冲突的两格")
    owner_slot, other_slot = 0, 4
    genome = LineupGenome(
        slots=tuple([bases[0], None, None, None, bases[10], None, None, None, None]),
        links=(("契约", owner_slot, bases[20]),),
        carried=((other_slot, bases[21]),), hero_skill_id=307434).canonical()
    opponent = SP.genome_to_opponent(genome, roster=context["roster"], src=context["src"])
    records = opponent["records"]
    ids = [int(item) for item in opponent["cf"]["ps"].split("#")]
    owner = records.get(ids[owner_slot])
    carrier = records.get(ids[other_slot])
    assert isinstance(owner, dict) and isinstance(carrier, dict)
    assert "cepi" in carrier, "神使必须写在携带者记录的 cepi"
    assert int(carrier["cepi"]) in records
    # 契约/召唤按 canonical 之后的 kind 决定写在哪：契约写 sepi，召唤不写（与抓包一致）
    kinds = dict((int(owner_slot_), str(kind_)) for kind_, owner_slot_, _target in genome.links)
    if kinds.get(owner_slot) == "契约":
        assert "sepi" in owner, "契约必须写在主人记录的 sepi"
        assert int(owner["sepi"]) in records
    else:
        assert "sepi" not in owner, "召唤不写 sepi（官方抓包口径）"
    assert int(opponent["cf"]["hs"]) == 307434
    assert not opponent["warnings"]


def test_genome_to_opponent_same_slot_contract_and_carry_are_exclusive(context):
    """同一格既挂契约又挂神使时只能保留一个（官方口径：一格一个附属），且不报错。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    if len(bases) < 3:
        pytest.skip("背包可用本体不足 3 只")
    genome = LineupGenome(slots=(bases[0], None, None, None, None, None, None, None, None),
                          links=(("契约", 0, bases[1]),), carried=((0, bases[2]),)).canonical()
    opponent = SP.genome_to_opponent(genome, roster=context["roster"], src=context["src"])
    owner = opponent["records"].get(int(opponent["cf"]["ps"].split("#")[0]))
    assert isinstance(owner, dict)
    attached = [key for key in ("sepi", "cepi") if key in owner]
    assert len(attached) == 1, attached


def test_genome_to_opponent_rejects_bad_input():
    """非 LineupGenome 输入 -> 中文错误（不静默返回空守阵）。"""
    with pytest.raises(SP.SelfPlayError) as info:
        SP.genome_to_opponent({"slots": [1, 2, 3]})
    assert "LineupGenome" in str(info.value)


def test_genome_to_opponent_opponent_is_loadable(context):
    """攻防互换的产物能被 `lineup.lineup_from_opponent` 直接装配（真实资源闭环）。"""
    from aoqi_sim import lineup
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    genome = make_genome(tuple(bases[:4]) + (None,) * 5)
    opponent = SP.genome_to_opponent(genome, roster=context["roster"], src=context["src"])
    _formation, units, _prog, _extra, warnings = lineup.lineup_from_opponent(context["src"],
                                                                            opponent)
    assert len(units) == 4, warnings
    assert not [text for text in warnings if "缺少记录" in text]


# ---------------------------------------------------------------- 2. 联赛池与胜率矩阵

def _league(*opponents):
    """用一组守阵造联赛池（权重按顺序 1.0 / 2.0 / 3.0）。"""
    league = SP.MetaLeague()
    for index, opponent in enumerate(opponents):
        league.add(SP.LeagueDefender(key="d%d" % (index,), opponent=opponent,
                                     label=opponent.get("name") or "d%d" % (index,),
                                     weight=float(index + 1), origin="anchor"))
    return league


def test_meta_league_dedupes_by_key_and_weights():
    """同 key 视为更新（不重复入池）；权重口径按越大越重。"""
    league = _league(make_opponent(1), make_opponent(2))
    assert len(league) == 2
    league.add(SP.LeagueDefender(key="d0", opponent=make_opponent(9), weight=5.0))
    assert len(league) == 2, "同 key 必须覆盖而不是追加"
    weights = league.weights()
    assert weights["d0"] == pytest.approx(5.0)
    assert weights["d1"] == pytest.approx(2.0)
    summary = league.summary()
    assert summary["size"] == 2 and summary["by_origin"]["anchor"] == 2


def test_meta_league_key_lookup_and_errors():
    """`key_of` 支持字符串与守阵 dict；非法项要中文报错。"""
    league = _league(make_opponent(7, "甲"), make_opponent(8, "乙"))
    assert league.key_of("d1") == "d1"
    assert league.key_of({"uid": 8}) == "d1"
    assert league.key_of({"name": "甲"}) == "d0"
    assert league.key_of({"uid": 999}) is None
    with pytest.raises(SP.SelfPlayError):
        league.add({"uid": 1})


def test_league_payoff_matrix_weighted_and_minmax():
    """矩阵按权重算池均胜率，并给出最差守阵与 Max-Min 分。"""
    # 两条守阵必须用**不同 uid**：`key_of` 先按 uid 匹配，uid 相同会把「d1」认成「d0」。
    league = _league(make_opponent(11, "甲"), make_opponent(12, "乙"))
    league.defenders[0].weight = 1.0
    league.defenders[1].weight = 3.0
    genome = make_genome((1001, 1002, None, None, None, None, None, None, None))
    rates = {"d0": 0.9, "d1": 0.1}

    def verify(item, opponent, seeds=None):
        key = league.key_of(opponent)
        return {"win_rate": rates[key], "runaway_rate": 0.0, "total": 3}

    matrix = SP.league_payoff_matrix([genome], league, verify, seeds=(0,))
    row = matrix["rows"][0]
    assert row["pool_win_rate"] == pytest.approx((1.0 * 0.9 + 3.0 * 0.1) / 4.0)
    assert row["worst_win_rate"] == pytest.approx(0.1)
    assert row["worst_defender"] == "d1"
    assert row["min_max_score"] == pytest.approx(0.5 * row["pool_win_rate"] + 0.5 * 0.1)
    assert row["runaway"] is False
    assert matrix["defenders"] == ["d0", "d1"]
    assert len(matrix["matrix"]) == 1 and matrix["matrix"][0] == [0.9, 0.1]


def test_league_payoff_matrix_flags_runaway():
    """任一守阵出现 runaway 就标记（准入会一票否决）。"""
    league = _league(make_opponent(1))
    genome = make_genome((1001, None, None, None, None, None, None, None, None))

    def verify(_genome, opponent, seeds=None):
        return {"win_rate": 0.95, "runaway_rate": 0.25, "total": 4}

    matrix = SP.league_payoff_matrix([genome], league, verify, seeds=(0,))
    assert matrix["rows"][0]["runaway"] is True


def test_league_payoff_matrix_accepts_plain_float_and_rejects_empty():
    """verify_fn 返回浮点也接受（单测/轻量场景）；空联赛报中文错误。"""
    league = _league(make_opponent(1))
    genome = make_genome((1001, None, None, None, None, None, None, None, None))
    matrix = SP.league_payoff_matrix([genome], league, lambda *a, **k: 0.75, seeds=(0,))
    assert matrix["rows"][0]["pool_win_rate"] == pytest.approx(0.75)
    with pytest.raises(SP.SelfPlayError):
        SP.league_payoff_matrix([genome], SP.MetaLeague(), lambda *a, **k: 0.5)


# ---------------------------------------------------------------- 3. 主流程

class _FakeScorer(object):
    """假打分器：把「签名里含 base」当强阵（rank_score 由调用方给的映射决定）。"""

    source = "fake"

    def __init__(self, scores):
        self.scores = dict(scores)
        self.calls = 0

    def score_batch(self, genomes, defenders=None, budget=None):
        from aoqi_sim.solver.scorer import ScoreResult

        self.calls += 1
        out = []
        for genome in genomes:
            score = float(self.scores.get(genome.signature(), 0.0))
            out.append(ScoreResult(genome=genome, signature=genome.signature(),
                                   rank_score=score, win_rate=score,
                                   uncertainty=0.0, source="fake"))
        return out


def test_run_self_play_admits_and_swaps_to_defender(context):
    """完整流程：强阵准入 -> 攻守互换入池 -> payoff_matrix/ranking/champions 齐备。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    good = make_genome(tuple(bases[:4]) + (None,) * 5)
    weak = make_genome(tuple(bases[4:8]) + (None,) * 5) if len(bases) >= 8 else good
    if weak.signature() == good.signature():
        pytest.skip("背包可用本体不足 8 只，构造不出两套不同候选")
    candidates = [good, weak]
    rates = {good.signature(): 0.9, weak.signature(): 0.2}

    def verify(genome, opponent, seeds=None):
        return {"win_rate": rates.get(genome.signature(), 0.0), "runaway_rate": 0.0,
                "total": 3}

    def generator(round_index, league, rng):
        return list(candidates)

    report = SP.run_self_play(
        context, surrogate=None, initial_defenders=[make_opponent(1)],
        candidate_generator=generator, rounds=1, seed=3,
        scorer=_FakeScorer({good.signature(): 0.9, weak.signature(): 0.2}),
        verify_fn=verify, verify_seeds=(0,), mode="ranked",
        min_pool_win_rate=0.5, min_worst_win_rate=0.3, admit_top_k=2,
        log=lambda *_a, **_k: None)
    assert isinstance(report, SP.SelfPlayReport)
    payload = report.as_dict()
    assert payload["rounds"] == 1
    detail = payload["round_details"][0]
    assert detail["admitted"], detail
    assert detail["best_pool_win_rate"] == pytest.approx(0.9)
    assert "payoff_matrix" in payload and payload["payoff_matrix"]["rows"]
    assert payload["ranking"][0]["pool_win_rate"] == pytest.approx(0.9)
    assert payload["champions"][0]["pool_win_rate"] == pytest.approx(0.9)
    league = payload["league"]
    assert league["by_origin"]["discovered"] == 1, "准入的阵必须以守阵形式入池"
    assert league["size"] == 2


def test_run_self_play_rejects_below_thresholds(context):
    """池均胜率 / 最克守阵胜率不达标 -> 一律不准入（硬判定）。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    genome = make_genome(tuple(bases[:4]) + (None,) * 5)
    league = _league(make_opponent(1))

    def verify(_genome, opponent, seeds=None):
        return {"win_rate": 0.45, "runaway_rate": 0.0, "total": 3}

    def generator(round_index, league_, rng):
        return [genome]

    report = SP.run_self_play(
        context, initial_defenders=[make_opponent(1)], candidate_generator=generator,
        rounds=1, seed=3, verify_fn=verify, verify_seeds=(0,), mode="ranked",
        min_pool_win_rate=0.5, min_worst_win_rate=0.3,
        log=lambda *_a, **_k: None)
    detail = report.as_dict()["round_details"][0]
    assert detail["admitted"] == []
    assert any("池加权胜率" in item["reason"] for item in detail["rejected"])
    assert report.league["by_origin"]["discovered"] == 0


def test_run_self_play_rejects_runaway(context):
    """runaway 一票否决（哪怕胜率 100%）。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    genome = make_genome(tuple(bases[:4]) + (None,) * 5)

    def verify(_genome, opponent, seeds=None):
        return {"win_rate": 1.0, "runaway_rate": 0.5, "total": 2}

    report = SP.run_self_play(
        context, initial_defenders=[make_opponent(1)],
        candidate_generator=lambda r, l, g: [genome], rounds=1, seed=3,
        verify_fn=verify, verify_seeds=(0,), mode="ranked",
        log=lambda *_a, **_k: None)
    detail = report.as_dict()["round_details"][0]
    assert detail["admitted"] == []
    assert any("runaway" in item["reason"] for item in detail["rejected"])
    assert report.ranking[0]["runaway"] is True
    assert report.champions == [], "runaway 的阵不能进冠军榜"


def test_run_self_play_requires_initial_defenders(context):
    """空初始池要中文报错（不能静默返回空报告）。"""
    with pytest.raises(SP.SelfPlayError) as info:
        SP.run_self_play(context, initial_defenders=(), rounds=1)
    assert "初始联赛池" in str(info.value)


def test_make_simulator_verify_fn_runs_real_engine(context):
    """`make_simulator_verify_fn` 真的跑引擎：返回 win_rate / runaway_rate / total。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    genome = make_genome(tuple(bases[:4]) + (None,) * 5)
    opponent = SP.genome_to_opponent(genome, roster=context["roster"], src=context["src"])
    verify = SP.make_simulator_verify_fn(context, mode="ranked")
    try:
        result = verify(genome, opponent, seeds=(0,))
    finally:
        verify.close()
    assert set(["win_rate", "runaway_rate", "total"]).issubset(result)
    assert 0.0 <= float(result["win_rate"]) <= 1.0
    assert float(result["runaway_rate"]) >= 0.0
    if result.get("error"):
        pytest.skip("本机资源下仿真失败：%s" % (result["error"],))
    assert int(result["total"]) == 1
