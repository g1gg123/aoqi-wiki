# -*- coding: utf-8 -*-
"""通灵师上限硬约束（`<= 1`）+ recommend_eval 神使/异灵存活统计修复 专用回归。

规格由来（2026-12-10 实测事故，job `50277193e69e`）：

1. 双通灵师上阵：14 套推荐里 4 套同时上阵 2 只通灵师
   （`6705` 魔法神通灵师 38-34 + `7319` 物理神通灵师 28-23；`6521` + `7712`）。
   根因是约束核只限制了「通灵技至多激活 1 个」，没有限制通灵师本体数量。
   本文件按 df 的龙尊上限（`test_solver_dragon_limit.py`）同口径全链路锁死 `<= 1`。
2. `7078 + 6862(神使)` 绕过团灭惩罚：`recommend_eval.run_seeds` 统计我方存活时
   没有排除不可受击伴生（异灵/神使），携神使阵容被全灭时 `alive` 恒为 1、
   `wipe_rate` 恒为 0，逃避 `-0.19` 的 `wipe_risk` 惩罚。这里同步锁死修复口径：
   `run_seeds` 的 `my_uids` 与 `enemy_progress_of` 都排除 `non_living_kinds`。

测试策略：需要真实资源时整份跳过并写明原因；纯函数口径（`_non_living_kinds`、
`enemy_progress_of`）用手工夹具，不依赖真实资源。
"""
import json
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
_REASON = "缺少真实资源（cache/play、output/roster.json、capture/），通灵师上限单测跳过"

from aoqi_sim.solver import HAS_ORTOOLS                                  # noqa: E402
from aoqi_sim.solver import constraints as constraints_mod               # noqa: E402
from aoqi_sim.solver import genome as genome_mod                        # noqa: E402
import aoqi_sim.recommend_eval as eval_mod                              # noqa: E402

need_resources = pytest.mark.skipif(not HAVE_RESOURCES, reason=_REASON)
need_solver = pytest.mark.skipif(not HAS_ORTOOLS,
                                reason="需要 ortools（.venv-solver 环境）")

# ---------------------------------------------------------------- 常量与样本

#: 已知通灵师本体（物理神通灵师 28 / 魔法神通灵师 38，图鉴 job 已核对）。
PSYCHIC_RACES = (6705, 7319, 6521, 7712)

#: 已知非通灵师本体（7434 是 29-21 超级英雄/神速；7722/7580 是龙尊但非通灵师）。
NON_PSYCHIC_RACES = (7434, 7722, 7580, 7532, 7396)

#: 今日 `50277193e69e` 实测的两套双通灵师脏阵容（6 主，通灵师各 2 只）。
DIRTY_LINEUPS = (
    (6705, 7319, 7532, 7396, 7722, 7434),
    (6521, 7712, 7532, 7396, 7580, 7434),
)

#: 一套合规对照组（6 主，通灵师恰好 1 只）。
CLEAN_LINEUP = (7319, 7532, 7396, 7722, 7580, 7434)


def _genome_of(bases):
    """按顺序把本体填进前几个格子（够用即可，不追求站位语义）。"""
    slots = [None] * genome_mod.SLOT_COUNT
    for index, base in enumerate(bases):
        if index >= genome_mod.SLOT_COUNT:
            break
        slots[index] = int(base)
    return genome_mod.LineupGenome(slots=tuple(slots)).canonical()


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


# ================================================================ 1. 判定口径

@need_resources
def test_is_psychic_race_recognizes_accident_lineup(src):
    """事故当日四只通灵师全为 True，且默认上限恒为 1。"""
    for race in PSYCHIC_RACES:
        assert constraints_mod.is_psychic_race(src, race) is True, race
    assert constraints_mod.DEFAULT_MAX_PSYCHICS == 1
    assert set(constraints_mod.PSYCHIC_JOB_CODES) == {28, 38}


@need_resources
def test_is_psychic_race_rejects_non_psychics(src):
    """非通灵师（超级英雄/龙尊/常规输出）全为 False，不得误算。"""
    for race in NON_PSYCHIC_RACES:
        assert constraints_mod.is_psychic_race(src, race) is False, race


@need_resources
def test_is_psychic_race_uses_job_or_skill_no(src):
    """判据兼容：job 含 28/38、或 psychicsSkillNo 为有效正整数任一命中即通灵师。"""
    fake = {"dictionary": {"1": {"job": "21-22", "psychicsSkillNo": 806001},
                           "2": {"job": "38-34", "psychicsSkillNo": 0},
                           "3": {"job": "29-21", "psychicsSkillNo": 0},
                           "4": {"job": "28", "psychicsSkillNo": "bad"}}}
    assert constraints_mod.is_psychic_race(fake, 1) is True, "仅靠 psychicsSkillNo 也要认"
    assert constraints_mod.is_psychic_race(fake, 2) is True, "魔法通灵师 38 要认"
    assert constraints_mod.is_psychic_race(fake, 3) is False
    assert constraints_mod.is_psychic_race(fake, 4) is True, "物理通灵师 28 脏技能号不该否掉职业判据"


@need_resources
def test_count_psychics_dedupes_and_falls_back(src, model):
    """`count_psychics` 去重、按 `by_base` 命中读预计算、未命中回退权威判定。"""
    assert constraints_mod.count_psychics(src, ()) == 0
    assert constraints_mod.count_psychics(src, (7319, 7319, 7319)) == 1, "没去重"
    assert constraints_mod.count_psychics(src, (6705, 7319, 7434)) == 2
    assert constraints_mod.count_psychics(src, (6521, 7712, 7532)) == 2, "把非通灵师算进来了"
    hit = constraints_mod.count_psychics(src, (6705, 7319), by_base=model.by_base)
    assert hit == 2
    miss = constraints_mod.count_psychics(src, (6705, 7319), by_base={})
    assert miss == 2, "by_base 未命中时漏判通灵师"


@need_resources
@need_solver
def test_candidate_is_psychic_filled_from_authoritative_rule(src, model):
    """候选池 `Candidate.is_psychic` 一律来自 `is_psychic_race`（唯一事实来源）。"""
    psychics = [item.base_race_id for item in model.pool if item.is_psychic]
    assert psychics, "候选池里一只通灵师都没有（判定失效）"
    for item in model.pool:
        expect = constraints_mod.is_psychic_race(src, item.base_race_id)
        assert item.is_psychic is expect, (
            "本体 %d 的 is_psychic=%r 与权威判定不一致" % (item.base_race_id, item.is_psychic))


# ================================================================ 2. CP-SAT / 降级路径

@need_resources
@need_solver
def test_sample_diverse_respects_psychic_limit(src, roster):
    """CP-SAT `sample_diverse(20)`：**100% 样本通灵师数 <= 1**。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        assert instance.max_psychics == 1
        genomes = instance.sample_diverse(20, seed=3)
        assert len(genomes) >= 10, "采样数量太少（%d 套），无法验证" % len(genomes)
        counts = [instance.psychic_count(genome) for genome in genomes]
        assert max(counts) <= 1, "CP-SAT 采到双通灵师阵容：%r" % (counts,)
    finally:
        instance.close()


@need_resources
@need_solver
def test_fallback_samples_respect_psychic_limit(src, roster):
    """贪心降级路径（`_fallback_samples`）同样守住 `<= 1`。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        rng = random.Random(11)
        samples = instance._fallback_samples(30, rng, set(), set())
        assert samples, "降级路径没产出任何样本"
        counts = [instance.psychic_count(genome) for genome in samples]
        assert max(counts) <= 1, "降级路径采到双通灵师：%r" % (counts,)
    finally:
        instance.close()


@need_resources
@need_solver
def test_fallback_samples_skip_psychics_when_cap_is_zero(src, roster):
    """`max_psychics=0` 是硬上限：降级与 CP-SAT 都不许出现任何通灵师。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked", max_psychics=0))
    try:
        assert instance.max_psychics == 0
        rng = random.Random(5)
        samples = instance._fallback_samples(20, rng, set(), set())
        assert samples, "上限 0 时降级路径完全采不到"
        for genome in samples:
            assert instance.psychic_count(genome) == 0, (
                "上限 0 却采到通灵师：%r" % (genome.bases(),))
        for genome in instance.sample_diverse(10, seed=2):
            assert instance.psychic_count(genome) == 0
    finally:
        instance.close()


# ================================================================ 3. 修复路径

@need_resources
@need_solver
def test_repair_fixes_dirty_double_psychic_lineups(model):
    """事故当日两套双通灵师阵容：必须判非法并修回 `<= 1` 且保留 1 只通灵师。"""
    for bases in DIRTY_LINEUPS:
        genome = _genome_of(bases)
        before = model.psychic_count(genome)
        assert before == 2, "夹具不是双通灵师（%d）：%r" % (before, bases)
        assert model._accept(genome, ()) is False, "双通灵师被当成合法放过了"
        fixed = model.repair(genome, seed=0)
        after = model.psychic_count(fixed)
        assert after <= 1, "修复后仍有 %d 只通灵师：%r" % (after, fixed.bases())
        assert after == 1, "修复把唯一的通灵师也裁掉了（应保留优先级最高的一只）：%r" % (fixed.bases(),)
        assert not list(model.validate(fixed)), "修复结果没过官方校验：%r" % (
            list(model.validate(fixed)),)


@need_resources
@need_solver
def test_structural_repair_trims_extra_psychic(model):
    """`_structural_repair` 按「受保护 > 战力 > 本体号」只剔除多余通灵师。"""
    for bases in DIRTY_LINEUPS:
        fixed = model._structural_repair(_genome_of(bases), random.Random(0))
        assert fixed is not None
        assert model.psychic_count(fixed) <= 1, (
            "结构修复后仍有双通灵师：%r" % (model.psychic_count(fixed), fixed.bases()))
        assert model._accept(fixed, ()), "结构修复放行了不合法候选：%r" % (fixed.bases(),)


@need_resources
@need_solver
def test_structural_repair_keeps_protected_psychic(src, roster):
    """必带的通灵师优先保留（不能把用户点名要的通灵师裁掉）。"""
    keeper = 7319
    other = 6705
    instance = constraints_mod.ConstraintModel(
        src=src, roster=roster,
        constraints=constraints_mod.SolverConstraints(
            mode="ranked", must_include_species=(keeper,)))
    try:
        fixed = instance._structural_repair(_genome_of((keeper, other, 7532)),
                                           random.Random(0))
        assert fixed is not None
        assert keeper in set(int(value) for value in fixed.bases()), \
            "受保护的通灵师被裁掉了：%r" % (fixed.bases(),)
        assert instance.psychic_count(fixed) <= 1
        assert other not in set(int(value) for value in fixed.bases()), \
            "非受保护的第二只通灵师没被裁掉：%r" % (fixed.bases(),)
    finally:
        instance.close()


@need_resources
@need_solver
def test_polish_never_returns_double_psychic(model):
    """`_polish` 绝不放行双通灵师解（官方门禁通过≠通灵师合规）。"""
    for bases in DIRTY_LINEUPS:
        polished = model._polish(_genome_of(bases), random.Random(0))
        if polished is None:
            continue
        assert model.psychic_count(polished) <= 1, (
            "`_polish` 返回了双通灵师阵容：%r" % (model.psychic_count(polished),
                                                 polished.bases()))


# ================================================================ 4. 可行性判定

@need_resources
@need_solver
def test_solvable_false_when_must_include_two_psychics(src, roster):
    """`must_include_species` 含 2 只通灵师时 `_solvable()` 返回 False；1 只仍可解。"""
    constraints = constraints_mod.SolverConstraints(
        mode="ranked", must_include_species=(6705, 7319))
    instance = constraints_mod.ConstraintModel(src, roster, constraints)
    try:
        assert instance._solvable() is False, "两只必带通灵师仍被判成可解"
        assert instance.sample_diverse(5, seed=1) == [], "不可解却采到了候选"
    finally:
        instance.close()
    ok = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(
            mode="ranked", must_include_species=(7319,)))
    try:
        assert ok._solvable() is True, "一只必带通灵师被判成不可解"
        genomes = ok.sample_diverse(5, seed=1)
        assert genomes, "一只必带通灵师采不到候选"
        assert max(ok.psychic_count(genome) for genome in genomes) <= 1
    finally:
        ok.close()


@need_resources
@need_solver
def test_locked_slots_psychic_limit(src, roster):
    """`locked_slots` 里塞 2 只通灵师同样不可解。"""
    constraints = constraints_mod.SolverConstraints(
        mode="ranked", locked_slots=((0, 6521), (1, 7712)))
    instance = constraints_mod.ConstraintModel(src, roster, constraints)
    try:
        assert instance._solvable() is False, "锁定双通灵师仍被判成可解"
    finally:
        instance.close()


@need_resources
@need_solver
def test_max_psychics_none_disables_limit(src, roster):
    """`max_psychics=None` 表示不限制，双通灵师不再被拦；默认上限仍拦截。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked", max_psychics=None))
    try:
        assert instance.max_psychics is None
        genome = _genome_of(DIRTY_LINEUPS[0])
        assert instance.psychic_count(genome) == 2
        assert instance._accept(genome, ()) is True, "`max_psychics=None` 仍然拦了通灵师"
    finally:
        instance.close()
    capped = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        assert capped.max_psychics == 1
        assert capped._accept(_genome_of(DIRTY_LINEUPS[0]), ()) is False, \
            "默认上限下双通灵师居然通过了 `_accept`"
    finally:
        capped.close()


# ================================================================ 5. bases() 口径

@need_resources
@need_solver
def test_psychics_behind_contract_and_carry_count_toward_limit(model):
    """契约/召唤与同格携带位的通灵师同样计入上限（`genome.bases()` 口径）。"""
    genome = genome_mod.LineupGenome(
        slots=(7532, 7712, 7396, 7434, 7722, 7580, None, None, None),
        links=(("召唤", 0, 7319),),
        link_slots=((0, 3),),
    ).canonical()
    assert genome.main_count() == 6, "夹具主精灵数不是 6（人数硬约束会干扰断言）"
    assert model.psychic_count(genome) == 2, "契约位通灵师没计入总数"
    assert model._accept(genome, ()) is False, "契约位通灵师把总数顶到 2 却没被拦"
    fixed = model.repair(genome, seed=0)
    assert model.psychic_count(fixed) <= 1, "修复后仍是双通灵师：%r" % (
        model.psychic_count(fixed), fixed.bases())
    # 主精灵 0 通灵师但契约 + 携带位各 1 只 = 2，同样超限（不能只算主精灵）
    carry_only = genome_mod.LineupGenome(
        slots=(7532, 7396, 7434, 7213, 7078, 7532, None, None, None),
        links=(("召唤", 0, 7319),),
        carried=((1, 6521),),
        link_slots=((0, 3),),
    ).canonical()
    assert model.psychic_count(carry_only) == 2, "契约/携带位通灵师没计入总数"
    assert model._accept(carry_only, ()) is False, "召唤+携带双通灵师没被拦"
    # 恰好 1 只（契约位）仍然合法
    edge = genome_mod.LineupGenome(
        slots=(7532, 7396, 7434, 7213, 7078, 7532, None, None, None),
        links=(("召唤", 0, 7319),),
        link_slots=((0, 3),),
    ).canonical()
    assert model.psychic_count(edge) == 1
    assert model._accept(edge, ()) is True, "恰好 1 只通灵师被误拦"


# ================================================================ 6. 热启动 / 进化引擎

@need_resources
@need_solver
def test_warm_start_fixes_or_drops_double_psychic_candidates(src, roster, tmp_path):
    """`warm_start_genomes`：双通灵师脏热启动必须修复或拦截，输出 0 条双通灵师。"""
    from aoqi_sim.solver import runner as runner_mod

    exp_dir = tmp_path / "exp"
    exp_dir.mkdir()
    index = exp_dir / "index.jsonl"
    dirty = _genome_of(DIRTY_LINEUPS[0])
    clean = _genome_of(CLEAN_LINEUP)
    # 经验记录必须带 sim_stats（total/win_rate 门槛），否则 _experience_attacker_row 会跳过、
    # 脏 genome 根本进不了池子——那测的是记录过滤而不是通灵师闸门。
    stats_block = {"total": 10, "wins": 10, "win_rate": 1.0, "max_round_rate": 0.0,
                   "avg_rounds": 3.0, "worst_alive": 6}
    rows = [
        {"mode": "ranked", "sim_stats": dict(stats_block),
         "attacker_genome": dirty.to_dict()},
        {"mode": "ranked", "sim_stats": dict(stats_block),
         "attacker_genome": clean.to_dict()},
    ]
    index.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                     encoding="utf-8")
    genomes, stats = runner_mod.warm_start_genomes(
        src, roster, capture_dir=None, include_capture=False, mode="ranked",
        experience_dir=str(exp_dir),
        benchmark_dir=str(tmp_path / "no_bench"),
        model=None)
    assert stats.get("psychic_cap") == 1, "缺省未传 model 时 psychic_cap 应为 1：%r" % (stats,)
    for genome in genomes:
        assert constraints_mod.count_psychics(src, genome.bases()) <= 1, (
            "无 model 热启动放出了双通灵师：%r" % (genome.bases(),))
    assert int(stats.get("psychic_repaired") or 0) + \
        int(stats.get("psychic_dropped") or 0) >= 1, \
        "经验池双通灵师脏数据没有触发任何修复/丢弃记账：%r" % (stats,)


@need_resources
@need_solver
def test_pymoo_gate_drops_dirty_warm_starts(src, roster):
    """`engine_pymoo._gate_dragons` 同闸拦双通灵师，合规热启动原样保留。"""
    from aoqi_sim.solver import engine_pymoo as engine_mod

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        dirty = [_genome_of(bases) for bases in DIRTY_LINEUPS]
        assert all(instance.psychic_count(item) == 2 for item in dirty)
        stats = {}
        kept = engine_mod._gate_dragons(instance, dirty, stats)
        assert int(stats.get("psychic_repaired") or 0) + \
            int(stats.get("psychic_dropped") or 0) >= 1, "闸门没有记账"
        assert int(stats.get("psychic_cap") or 0) == 1
        for genome in kept:
            assert instance.psychic_count(genome) <= 1, (
                "粗筛前仍有双通灵师：%r" % (instance.psychic_count(genome),
                                            genome.bases()))
        clean = _genome_of(CLEAN_LINEUP)
        assert instance.psychic_count(clean) == 1
        kept_clean = engine_mod._gate_dragons(instance, [clean], {})
        assert len(kept_clean) == 1, "合规热启动被误丢"
        assert kept_clean[0].signature() == clean.signature(), "合规热启动被改写"
    finally:
        instance.close()


@need_resources
@need_solver
def test_pyribs_gate_drops_dirty_warm_starts(src, roster):
    """`engine_pyribs._gate_dragons` 与 pymoo 同口径，初始池 0 条双通灵师。"""
    from aoqi_sim.solver import engine_pyribs as ribs_mod

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        dirty = [_genome_of(bases) for bases in DIRTY_LINEUPS]
        stats = {}
        kept = ribs_mod._gate_dragons(instance, dirty, stats)
        assert int(stats.get("psychic_repaired") or 0) + \
            int(stats.get("psychic_dropped") or 0) >= 1, "闸门没有记账"
        for genome in kept:
            assert instance.psychic_count(genome) <= 1, (
                "初始池里仍有双通灵师：%r" % (instance.psychic_count(genome),
                                            genome.bases()))
    finally:
        instance.close()


@need_resources
@need_solver
def test_graft_elite_genomes_never_exceeds_one_psychic(src, roster):
    """`friday_pipeline._graft_elite_genomes` 嫁接通灵师时 0 条双通灵师。"""
    pytest.importorskip("pyarrow")
    from aoqi_sim.ml import friday_pipeline as pipeline_mod

    context = {"src": src, "roster": roster, "capture_dir": CAPTURE}
    grafts = pipeline_mod._graft_elite_genomes(
        context, {7319}, 8, mode="ranked", scene_name="排位赛", seed=7,
        log=lambda *_a, **_k: None)
    assert grafts, "嫁接管线一个候选都没产出，用例无效"
    for genome in grafts:
        count = constraints_mod.count_psychics(src, genome.bases())
        assert count <= 1, "嫁接产出双通灵师阵容：%r" % (genome.bases(),)


@need_resources
def test_self_play_candidate_generator_respects_psychic_limit(src, roster):
    """`ml.self_play._generate_candidates` 两条路径都守住 `<= 1`。"""
    pytest.importorskip("pyarrow")
    from aoqi_sim.ml import self_play as self_play_mod

    context = {"src": src, "roster": roster}
    rng = random.Random(3)
    genomes = self_play_mod._generate_candidates(None, 0, [], rng, 6, context, "ranked")
    for genome in genomes:
        assert constraints_mod.count_psychics(src, genome.bases()) <= 1, (
            "缺省采样路径放出了双通灵师：%r" % (genome.bases(),))
    dirty = [_genome_of(bases) for bases in DIRTY_LINEUPS]
    filtered = self_play_mod._generate_candidates(
        lambda *_a, **_k: list(dirty), 0, [], rng, 0, context, "ranked")
    assert filtered == [], "显式生成器的双通灵师产物没有被过滤：%r" % (filtered,)


# ================================================================ 7. recommend_eval 存活统计

def test_non_living_kinds_matches_era_default():
    """`_non_living_kinds` 与引擎 era 同源；按 inp.era 解析，坏 era 不抛异常。"""
    assert eval_mod._non_living_kinds() == ("异灵", "神使")
    assert eval_mod._non_living_kinds(None) == ("异灵", "神使")
    assert eval_mod._non_living_kinds({"era": "lingchu"}) == ("异灵", "神使")
    assert eval_mod._non_living_kinds({"era": "不存在的时代"}) == ("异灵", "神使")


def test_enemy_progress_of_excludes_servant_and_alien():
    """敌方神使/异灵不进分母：击杀分母与血量分母都只算可受击单位。"""
    units = [
        {"uid": "1:a", "team": 1, "initial": {"max_hp": 100.0}},
        {"uid": "1:b", "team": 1, "initial": {"max_hp": 100.0}},
        {"uid": "1:s", "team": 1, "relation": {"kind": "神使"},
         "initial": {"max_hp": 999999.0}},
        {"uid": "0:c", "team": 0, "initial": {"max_hp": 500.0}},
    ]
    final = {"1:a": {"hp": 20.0, "max_hp": 100.0, "alive": True},
             "1:b": {"hp": 0.0, "max_hp": 100.0, "alive": False},
             "1:s": {"hp": 999999.0, "max_hp": 999999.0, "alive": True},
             "0:c": {"hp": 100.0, "max_hp": 500.0, "alive": True}}
    kill_rate, hp_rate = eval_mod.enemy_progress_of(final, units, winner=1)
    assert kill_rate == pytest.approx(0.5), "敌方神使被误计入击杀分母"
    assert hp_rate == pytest.approx(0.9), "敌方神使血量被误计入进度分母"


def test_enemy_progress_of_excludes_alien_hash_uid_without_source():
    """source 缺失时 `#异灵` 后缀条目同样排除（不靠输入单位表兜底）。"""
    units = [{"uid": "1:a", "team": 1, "initial": {"max_hp": 100.0}}]
    final = {"1:a": {"hp": 20.0, "max_hp": 100.0, "alive": True},
             "1:200#异灵": {"hp": 5.0, "max_hp": 5.0, "alive": True}}
    kill_rate, hp_rate = eval_mod.enemy_progress_of(final, units, winner=1)
    assert kill_rate == pytest.approx(0.0), "#异灵伴生被误计入击杀分母"
    assert hp_rate == pytest.approx(0.8), "#异灵伴生血量被误计入进度分母"


def test_run_seeds_alive_excludes_servant_so_wipe_is_counted(monkeypatch):
    """全灭携神使阵容的 alive 必须为 0，worst_alive/wipe_rate 正常触发惩罚口径。"""
    class _FakeEngine(object):
        def __init__(self, inp, plugins):
            self.inp = inp

        def run(self):
            return {"winner": 1, "rounds": 2, "reason": "全灭", "first_side": 0,
                    "log": [], "unsupported": [],
                    "final": {"0:100": {"alive": False},
                              "0:101": {"alive": False},
                              "0:200": {"alive": True}}}

    monkeypatch.setattr(eval_mod, "Engine", _FakeEngine)
    inp = {"scene": {"max_rounds": 30},
           "units": [{"uid": "0:100", "team": 0},
                     {"uid": "0:101", "team": 0},
                     {"uid": "0:200", "team": 0, "relation": {"kind": "神使"}},
                     {"uid": "1:300", "team": 1}]}
    rows = eval_mod.run_seeds(inp, [41], [])
    assert len(rows) == 1
    row = rows[0]
    assert row["winner"] == 1 and row["reason"] == "全灭"
    assert row["alive"] == 0, "神使被误计入存活，团灭惩罚会被绕过"
    stats = eval_mod.aggregate_runs(rows)
    assert stats["worst_alive"] == 0
    assert stats["wipe_hits"] == 1
    assert stats["wipe_rate"] == pytest.approx(1.0)
