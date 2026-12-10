# -*- coding: utf-8 -*-
"""龙尊上限硬约束（`<= 2`）专用回归：判定口径、CP-SAT、降级路径、修复、热启动、进化、嫁接。

规格由来（2026-12-09 实测事故）：`data/pvp_experience/index.jsonl` 末尾 14 条
（`job_id = e7b2bac8e2eb`，传奇竞技场 5+1 守阵推荐）里有 **7/14 套推荐阵容包含 3 只龙尊**：

- `#3`–`#8`：`7722 [灵初]圣冕黄金·龙尊` + `7580 [灵初]断界终湮·路因加德` +
  `6984 [灵初]殛灭战神·雷`；
- `#11`：`7580` + `7546 [灵初]圣意解神·亦` + `7355 [灵初]恒规秩序·龙尊`。

根因：`constraints.py` / 热启动 / 进化评估 / 周五嫁接管线全都缺少「龙尊上限」硬约束。
官方[龙尊权能]只分给极限战斗力最高的 2 位，第 3 只龙尊拿不到任何权能（等于白占一格）。

本文件按「轻量桩 + 真实资源」双层锁死：

1. `is_dragon_race` 精确识别（19 只灵初 `[龙尊觉醒]` 全 True；名字含「龙尊」但无
   `[龙尊觉醒]` 的 SSS 全 False）；
2. CP-SAT `sample_diverse` 与贪心降级路径 100% 样本 `<= 2`；
3. `repair()` / `_structural_repair()` 把今日实测的 3 龙尊阵容修回 `<= 2` 并通过官方校验；
4. `must_include_species` 含 3 只龙尊时 `_solvable()` 返回 False；
5. 契约/召唤或同格携带位的龙尊也计入总数（`genome.bases()` 口径）；
6. `warm_start_genomes` / `solve_pymoo` / `_graft_elite_genomes` 输出 0 条超 2 龙尊。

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
_REASON = "缺少真实资源（cache/play、output/roster.json、capture/），龙尊上限单测跳过"

from aoqi_sim.solver import HAS_ORTOOLS                                  # noqa: E402
from aoqi_sim.solver import constraints as constraints_mod               # noqa: E402
from aoqi_sim.solver import genome as genome_mod                        # noqa: E402
import aoqi_sim.recommend_eval as eval_mod                              # noqa: E402

need_resources = pytest.mark.skipif(not HAVE_RESOURCES, reason=_REASON)
need_solver = pytest.mark.skipif(not HAS_ORTOOLS,
                                reason="需要 ortools（.venv-solver 环境）")

# ---------------------------------------------------------------- 常量与样本

#: 拥有 `[龙尊觉醒]` 的 19 只灵初 SP 龙尊（**名字里不一定含「龙尊」**，这正是坑点）。
DRAGON_RACES = (
    6576, 6581, 6586, 6591,          # [灵初]无尽天命·我自不休（名字不含「龙尊」）
    6645,                            # [灵初]御界次元·龙尊
    6764,                            # [灵初]终骸噬神·薄伽丘（名字不含「龙尊」）
    6984,                            # [灵初]殛灭战神·雷（名字不含「龙尊」）
    7025,                            # [灵初]御界次元·龙尊（旧）
    7078,                            # [灵初]终愿希望·夏因（名字不含「龙尊」）
    7170,                            # [灵初]星宙超神·龙尊
    7237, 7238,                      # [灵初]天刑圣裁/罪裁·龙尊
    7264,                            # [灵初]初启神源·斐希司（名字不含「龙尊」）
    7291, 7292, 7293, 7294,          # [灵初]无尽天命·我自不休（旧）
    7355,                            # [灵初]恒规秩序·龙尊
    7403,                            # [灵初]虚构神权·奈非利塔（名字不含「龙尊」）
    7545, 7546,                      # [灵初]圣意解神·赤 / 亦（名字不含「龙尊」）
    7580,                            # [灵初]断界终湮·路因加德（名字不含「龙尊」）
    7666,                            # [灵初]至高王者·龙尊
    7722,                            # [灵初]圣冕黄金·龙尊
    9998,                            # [灵初]殛灭战神·雷（测试条目）
)

#: 名字带「龙尊」但**没有** `[龙尊觉醒]` 的 SSS 精灵：绝不能误算成龙尊。
NON_DRAGON_LOOKALIKES = (7213, 7502, 7514, 7134, 6711)

#: 今日 `e7b2bac8e2eb` 实测的两套 3 龙尊脏阵容（主精灵 5 只 + 补 1 只非龙尊凑满 6 主，
#: 因为 `_accept` 的人数硬约束是 `team_min = 6`；龙尊数仍是事故里的 3 只）。
DIRTY_LINEUPS = (
    (7722, 7580, 6984, 7532, 7712, 7396),
    (7580, 7546, 7355, 7532, 7712, 7396),
)

#: 一套合规的 6 主「2 龙尊」对照组（用于证明闸门不会误伤干净热启动）。
# 2026-12-10 通灵师上限后此处需合规：旧对照组同时含 7712 与 7319 两只通灵师，
# 会被 max_psychics=1 拦下；把 7319 换成非通灵非龙尊的 7434（29-21 超级英雄/神速）。
CLEAN_LINEUP = (7722, 7580, 7532, 7712, 7396, 7434)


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
def test_is_dragon_race_recognizes_all_19_sp_dragons(src):
    """19 只灵初 `[龙尊觉醒]` 龙尊全为 True——**包括名字不含「龙尊」的那批**。"""
    missing = [race for race in DRAGON_RACES
               if not constraints_mod.is_dragon_race(src, race)]
    assert not missing, "这些本体没被识别成龙尊：%r" % (missing,)
    # 几个关键样本必须点名可查（今日事故里的三只主力）
    for race in (7722, 7580, 6984, 7546, 7355, 6581):
        assert constraints_mod.is_dragon_race(src, race) is True, race


@need_resources
def test_is_dragon_race_rejects_name_lookalikes(src):
    """名字带「龙尊」但**没有** `[龙尊觉醒]` 的 SSS 全为 False（不得误算）。"""
    wrong = [race for race in NON_DRAGON_LOOKALIKES
             if constraints_mod.is_dragon_race(src, race)]
    assert not wrong, "这些 SS S被误判成龙尊：%r" % (wrong,)
    for race in NON_DRAGON_LOOKALIKES:
        name = ((src.get("dictionary") or {}).get(str(race)) or {}).get("orgName") or ""
        assert "龙尊" in str(name), "样本 %d 名字里不含「龙尊」，用例前提不成立" % race


@need_resources
def test_is_dragon_race_ignores_skill_dict_shape(src):
    """技能条目是 dict(`desc`/`description`) 还是纯字符串都能判对（口径兼容）。"""
    for race in (7722, 7213):
        record = (src.get("dictionary") or {}).get(str(race)) or {}
        skill_id = record.get("legendSkillNo")
        item = (src.get("skills") or {}).get(str(skill_id))
        if isinstance(item, dict):
            text = item.get("desc") or item.get("description") or ""
        else:
            text = item or ""
        expect = "[龙尊觉醒]" in text
        assert constraints_mod.is_dragon_race(src, race) is expect, (
            "本体 %d 的技能条目形态判断不一致（技能号 %r）" % (race, skill_id))


@need_resources
def test_count_dragons_dedupes_and_falls_back(src, model):
    """`count_dragons` 去重、按 `by_base` 命中读预计算、未命中回退 `is_dragon_race`。"""
    assert constraints_mod.count_dragons(src, ()) == 0
    assert constraints_mod.count_dragons(src, (7722, 7722, 7722)) == 1, "没去重"
    assert constraints_mod.count_dragons(src, (7722, 7580, 6984)) == 3
    assert constraints_mod.count_dragons(src, (7722, 7213, 7532)) == 1, "把非龙尊算进来了"
    # by_base 命中：直接读 Candidate.is_dragon
    hit = constraints_mod.count_dragons(src, (7722, 7580), by_base=model.by_base)
    assert hit == 2
    # by_base 未命中（外部热启动里的本体）：回退 is_dragon_race，绝不漏判
    miss = constraints_mod.count_dragons(src, (7722, 7580), by_base={})
    assert miss == 2, "by_base 未命中时漏判了龙尊"


@need_resources
@need_solver
def test_candidate_is_dragon_filled_from_authoritative_rule(src, model):
    """候选池里的 `Candidate.is_dragon` 一律来自 `is_dragon_race`（唯一事实来源）。"""
    dragons = [item.base_race_id for item in model.pool if item.is_dragon]
    assert dragons, "候选池里一只龙尊都没有（判定失效）"
    for item in model.pool:
        expect = constraints_mod.is_dragon_race(src, item.base_race_id)
        assert item.is_dragon is expect, (
            "本体 %d 的 is_dragon=%r 与权威判定不一致" % (item.base_race_id, item.is_dragon))
    assert set(dragons) <= set(DRAGON_RACES), "识别出了不该存在的龙尊：%r" % (dragons,)


# ================================================================ 2. CP-SAT / 降级路径

@need_resources
@need_solver
def test_sample_diverse_respects_dragon_limit(src, roster):
    """CP-SAT `sample_diverse(20)`：**100% 样本龙尊数 <= 2**。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        genomes = instance.sample_diverse(20, seed=3)
        assert len(genomes) >= 10, "采样数量太少（%d 套），无法验证" % len(genomes)
        counts = [instance.dragon_count(genome) for genome in genomes]
        assert max(counts) <= 2, "CP-SAT 采到 %d 龙尊阵容：%r" % (max(counts), counts)
        assert len(genomes) == len([item for item in genomes
                                   if instance._accept(item, ())]), \
            "采样结果里有不满足硬约束的候选"
    finally:
        instance.close()


@need_resources
@need_solver
def test_fallback_samples_respect_dragon_limit(src, roster):
    """贪心降级路径（`_fallback_samples`）：**100% 样本龙尊数 <= 2**。"""
    constraints = constraints_mod.SolverConstraints(mode="ranked")
    model_stub = constraints_mod.ConstraintModel(src, roster, constraints)
    try:
        rng = random.Random(11)
        samples = model_stub._fallback_samples(30, rng, set(), set())
        assert samples, "降级路径没产出任何样本"
        counts = [model_stub.dragon_count(genome) for genome in samples]
        assert max(counts) <= 2, "降级路径产出 %d 龙尊阵容：%r" % (max(counts), counts)
        for genome in samples:
            assert model_stub._accept(genome, tuple(
                constraints.required_counter_tags or ())), "降级路径放行了不合法候选"
    finally:
        model_stub.close()


@need_resources
@need_solver
def test_fallback_samples_skip_dragons_when_cap_is_zero(src, roster):
    """`max_dragons=0` 是硬上限：降级路径与 CP-SAT 都不许出现任何龙尊。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked", max_dragons=0))
    try:
        assert instance.max_dragons == 0
        rng = random.Random(5)
        samples = instance._fallback_samples(20, rng, set(), set())
        assert samples, "max_dragons=0 时降级路径完全采不到（背包里龙尊太多？）"
        for genome in samples:
            assert instance.dragon_count(genome) == 0, (
                "max_dragons=0 却采到了龙尊：%r" % (genome.bases(),))
        if HAS_ORTOOLS:
            for genome in instance.sample_diverse(10, seed=2):
                assert instance.dragon_count(genome) == 0
    finally:
        instance.close()


# ================================================================ 3. 修复路径

@need_resources
@need_solver
def test_repair_fixes_dirty_three_dragon_lineups(model):
    """今日 `e7b2bac8e2eb` 实测的两套 3 龙尊阵容：必须被判非法并修回 `<= 2`。"""
    for bases in DIRTY_LINEUPS:
        genome = _genome_of(bases)
        before = model.dragon_count(genome)
        assert before == 3, "夹具不是 3 龙尊（%d）：%r" % (before, bases)
        assert model._accept(genome, ()) is False, "3 龙尊阵容被当成合法解放过了"
        assert model._is_legal_genome(genome) is False, "`_is_legal_genome` 放过了 3 龙尊"
        fixed = model.repair(genome, seed=0)
        after = model.dragon_count(fixed)
        assert after <= 2, "修复后仍有 %d 只龙尊：%r" % (after, fixed.bases())
        assert not list(model.validate(fixed)), "修复结果没过官方校验：%r" % (
            list(model.validate(fixed)),)


@need_resources
@need_solver
def test_structural_repair_trims_extra_dragons(model):
    """`_structural_repair`（确定性路径）按「受保护 > 战力 > 本体号」剔除多余龙尊。"""
    for bases in DIRTY_LINEUPS:
        fixed = model._structural_repair(_genome_of(bases), random.Random(0))
        assert fixed is not None
        assert model.dragon_count(fixed) <= 2, (
            "结构修复后仍有 %d 只龙尊：%r" % (model.dragon_count(fixed), fixed.bases()))
        assert model._accept(fixed, ()), "结构修复放行了不合法候选：%r" % (fixed.bases(),)


@need_resources
@need_solver
def test_structural_repair_keeps_protected_dragon(model):
    """必带/锁定的龙尊优先保留（不能把用户点名要的龙尊裁掉）。"""
    keeper = 7722
    instance = constraints_mod.ConstraintModel(
        src=model.src, roster=model.roster,
        constraints=constraints_mod.SolverConstraints(
            mode="ranked", must_include_species=(keeper,), max_dragons=1))
    try:
        fixed = instance._structural_repair(_genome_of((keeper, 7580, 6984)),
                                           random.Random(0))
        assert fixed is not None
        assert keeper in set(int(value) for value in fixed.bases()), \
            "受保护的龙尊被裁掉了：%r" % (fixed.bases(),)
        assert instance.dragon_count(fixed) <= 1, "上限 1 却留下了 %d 只龙尊" % (
            instance.dragon_count(fixed),)
    finally:
        instance.close()


@need_resources
@need_solver
def test_polish_never_returns_over_limit(model):
    """`_polish` 绝不放行超限解（官方门禁通过≠龙尊合规）。"""
    for bases in DIRTY_LINEUPS:
        polished = model._polish(_genome_of(bases), random.Random(0))
        if polished is None:
            continue
        assert model.dragon_count(polished) <= 2, (
            "`_polish` 返回了 %d 龙尊阵容：%r" % (model.dragon_count(polished),
                                                 polished.bases()))


# ================================================================ 4. 可行性判定

@need_resources
@need_solver
def test_solvable_false_when_must_include_three_dragons(src, roster):
    """`must_include_species` 含 3 只龙尊时 `_solvable()` 正确返回 False。"""
    constraints = constraints_mod.SolverConstraints(
        mode="ranked", must_include_species=(7722, 7580, 6984))
    instance = constraints_mod.ConstraintModel(src, roster, constraints)
    try:
        assert instance._solvable() is False, "3 只必带龙尊仍被判成可解"
        assert instance.sample_diverse(5, seed=1) == [], "不可解却采到了候选"
    finally:
        instance.close()
    # 2 只必带龙尊仍然可解（不能用「一律不可解」偷懒）
    ok = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(
            mode="ranked", must_include_species=(7722, 7580)))
    try:
        assert ok._solvable() is True, "2 只必带龙尊被判成不可解"
        genomes = ok.sample_diverse(5, seed=1)
        assert genomes, "2 只必带龙尊采不到候选"
        assert max(ok.dragon_count(genome) for genome in genomes) <= 2
    finally:
        ok.close()


@need_resources
@need_solver
def test_locked_slots_dragon_limit(src, roster):
    """`locked_slots` 里塞 3 只龙尊同样不可解。"""
    constraints = constraints_mod.SolverConstraints(
        mode="ranked", locked_slots=((0, 7722), (1, 7580), (2, 6984)))
    instance = constraints_mod.ConstraintModel(src, roster, constraints)
    try:
        assert instance._solvable() is False, "锁定 3 只龙尊仍被判成可解"
    finally:
        instance.close()


@need_resources
@need_solver
def test_max_dragons_none_disables_limit(src, roster):
    """`max_dragons=None` 表示不限制（显式关闭），此时 3 龙尊不再被拦。"""
    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked", max_dragons=None))
    try:
        assert instance.max_dragons is None
        genome = _genome_of(DIRTY_LINEUPS[0])
        assert instance.dragon_count(genome) == 3
        # 不限制时 `_accept` 不再因龙尊数拒绝（其它硬约束仍生效）
        assert instance._accept(genome, ()) is True, "`max_dragons=None` 仍然拦了龙尊"
    finally:
        instance.close()
    # 同一套阵容在**默认上限 2** 下必须被拦——两组断言合起来才证明拦截确实来自龙尊上限
    capped = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        assert capped.max_dragons == 2
        assert capped._accept(_genome_of(DIRTY_LINEUPS[0]), ()) is False, \
            "默认上限下 3 龙尊居然通过了 `_accept`"
    finally:
        capped.close()


# ================================================================ 5. bases() 口径

@need_resources
@need_solver
def test_dragons_behind_contract_and_carry_count_toward_limit(model):
    """契约/召唤与同格携带位的龙尊**同样计入**上限（`genome.bases()` 口径）。"""
    # 6 主（1 龙尊 + 5 非龙尊）+ 契约/召唤 1 格 + 同格携带 1 只，
    # 其中龙尊 = 主精灵 7722 + 契约 7580 + 携带 6984 = 3 只（顶到上限之上）
    genome = genome_mod.LineupGenome(
        slots=(7722, 7532, 7712, 7396, 7319, 6521, None, None, None),
        links=(("召唤", 0, 7580),),
        carried=((1, 6984),),
        link_slots=((0, 3),),
    ).canonical()
    assert genome.main_count() == 6, "夹具主精灵数不是 6（人数硬约束会干扰断言）"
    assert model.dragon_count(genome) == 3, "契约/携带位龙尊没计入总数"
    assert model._accept(genome, ()) is False, "契约/携带位龙尊把总数顶到 3 却没被拦"
    fixed = model.repair(genome, seed=0)
    assert model.dragon_count(fixed) <= 2, "修复后仍是 %d 龙尊：%r" % (
        model.dragon_count(fixed), fixed.bases())
    # 主精灵 0 龙尊但契约 + 携带 2 只龙尊 = 2，仍然合法（**不能把上限算成「主精灵口径」**）
    # 2026-12-10：主精灵里原含 7712/7319/6521/6705 四只通灵师，会被 max_psychics=1 拦下；
    # 换成非通灵非龙尊的 7434/7282/7569/6780，保证这条断言只测龙尊口径。
    edge = genome_mod.LineupGenome(
        slots=(7532, 7434, 7282, 7569, 6780, 7213, None, None, None),
        links=(("召唤", 0, 7580),),
        carried=((1, 6984),),
        link_slots=((0, 3),),
    ).canonical()
    assert edge.main_count() == 6
    assert model.dragon_count(edge) == 2
    assert model._accept(edge, ()) is True, "恰好 2 只龙尊被误拦"


# ================================================================ 6. 热启动

@need_resources
@need_solver
def test_warm_start_fixes_or_drops_three_dragon_candidates(src, roster):
    """`warm_start_genomes`：脏热启动必须修复或拦截，输出 **0 条超 2 龙尊**。"""
    from aoqi_sim.solver import runner as runner_mod

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        selected = runner_mod.select_opponent(CAPTURE, mode="ranked")
        opponent = selected["opponent"]
        warm, stats = runner_mod.warm_start_genomes(
            src, roster, capture_dir=CAPTURE, opponent=opponent, scene_name="排位赛",
            mode="ranked", max_candidates=40, model=instance,
            experience_dir=EXPERIENCE)
        assert warm, "热启动没有产出任何候选"
        counts = [constraints_mod.count_dragons(src, genome.bases(),
                                               by_base=instance.by_base)
                  for genome in warm]
        assert max(counts) <= 2, "热启动放出了 %d 龙尊候选：%r" % (max(counts), counts)
        for key in ("dragon_repaired", "dragon_dropped", "dragon_cap"):
            assert key in stats, "热启动记账缺少 %s" % key
        assert int(stats["dragon_cap"]) == 2
        assert int(stats["dragon_repaired"]) + int(stats["dragon_dropped"]) >= 1, \
            "经验池里明明有 3 龙尊历史脏数据，热启动却报告 0 修复/0 丢弃"
    finally:
        instance.close()


@need_resources
@need_solver
def test_warm_start_without_model_still_filters(src, roster):
    """不传 `model` 时同样严格过滤（按 `count_dragons <= max_dragons`）。"""
    from aoqi_sim.solver import runner as runner_mod

    selected = runner_mod.select_opponent(CAPTURE, mode="ranked")
    warm, stats = runner_mod.warm_start_genomes(
        src, roster, capture_dir=CAPTURE, opponent=selected["opponent"],
        scene_name="排位赛", mode="ranked", max_candidates=30, model=None,
        experience_dir=EXPERIENCE, max_dragons=2)
    counts = [constraints_mod.count_dragons(src, genome.bases()) for genome in warm]
    assert all(value <= 2 for value in counts), "无 model 路径放出了超限热启动：%r" % (
        counts,)
    assert int(stats["dragon_cap"]) == 2


# ================================================================ 7. 进化引擎

@need_resources
@need_solver
def test_pymoo_solve_drops_dirty_warm_starts(src, roster):
    """`engine_pymoo._gate_dragons`：脏热启动在**进入评估之前**被修复/丢弃。"""
    from aoqi_sim.solver import engine_pymoo as engine_mod

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        dirty = [_genome_of(bases) for bases in DIRTY_LINEUPS]
        assert all(instance.dragon_count(item) == 3 for item in dirty)
        stats = {}
        kept = engine_mod._gate_dragons(instance, dirty, stats)
        assert int(stats.get("dragon_repaired") or 0) + \
            int(stats.get("dragon_dropped") or 0) >= 1, "闸门没有记账"
        for genome in kept:
            assert instance.dragon_count(genome) <= 2, (
                "粗筛前仍有 %d 龙尊：%r" % (instance.dragon_count(genome),
                                            genome.bases()))
        # 合规热启动原样保留（不许把干净的也丢掉）
        clean = _genome_of(CLEAN_LINEUP)
        assert instance.dragon_count(clean) == 2
        kept_clean = engine_mod._gate_dragons(instance, [clean], {})
        assert len(kept_clean) == 1, "合规热启动被误丢"
        assert kept_clean[0].signature() == clean.signature(), "合规热启动被改写"
    finally:
        instance.close()


@need_resources
@need_solver
def test_pyribs_initial_genomes_drops_dirty_warm_starts(src, roster):
    """`engine_pyribs._gate_dragons` 与 pymoo 侧同口径，初始池 0 条超 2 龙尊。"""
    from aoqi_sim.solver import engine_pyribs as ribs_mod

    instance = constraints_mod.ConstraintModel(
        src, roster, constraints_mod.SolverConstraints(mode="ranked"))
    try:
        dirty = [_genome_of(bases) for bases in DIRTY_LINEUPS]
        dirty.extend(instance.sample_diverse(4, seed=9))
        stats = {}
        kept = ribs_mod._gate_dragons(instance, dirty, stats)
        assert int(stats.get("dragon_repaired") or 0) + \
            int(stats.get("dragon_dropped") or 0) >= 1, "闸门没有记账"
        for genome in kept:
            assert instance.dragon_count(genome) <= 2, (
                "初始池里仍有 %d 龙尊：%r" % (instance.dragon_count(genome),
                                             genome.bases()))
    finally:
        instance.close()


# ================================================================ 8. 周五嫁接管线

@need_resources
@need_solver
def test_graft_elite_genomes_never_exceeds_two_dragons(src, roster):
    """`friday_pipeline._graft_elite_genomes` 嫁接新龙尊时 **0 条超 2 龙尊**。"""
    pytest.importorskip("pyarrow")
    from aoqi_sim.ml import friday_pipeline as pipeline_mod

    context = {"src": src, "roster": roster, "capture_dir": CAPTURE}
    for wanted in ({7722}, {7580, 7546}, {7722, 7580, 6984}):
        grafts = pipeline_mod._graft_elite_genomes(
            context, wanted, 8, mode="ranked", scene_name="排位赛", seed=7,
            log=lambda *_a, **_k: None)
        for genome in grafts or ():
            count = constraints_mod.count_dragons(src, genome.bases())
            assert count <= 2, "嫁接产出 %d 龙尊阵容：%r" % (count, genome.bases())
        # 至少有一次能产出来（否则断言等于没测）
    grafts = pipeline_mod._graft_elite_genomes(
        context, {7722}, 8, mode="ranked", scene_name="排位赛", seed=7,
        log=lambda *_a, **_k: None)
    assert grafts, "嫁接管线一个候选都没产出，用例无效"


@need_resources
@need_solver
def test_graft_prefers_swapping_dragon_slot(src, roster):
    """嫁接新龙尊时优先替换原阵的**龙尊位**（避免换非龙尊位变成 3 龙尊）。"""
    pytest.importorskip("pyarrow")
    from aoqi_sim.ml import friday_pipeline as pipeline_mod

    context = {"src": src, "roster": roster, "capture_dir": CAPTURE}
    grafts = pipeline_mod._graft_elite_genomes(
        context, {7722}, 10, mode="ranked", scene_name="排位赛", seed=7,
        log=lambda *_a, **_k: None)
    assert grafts
    for genome in grafts:
        assert constraints_mod.count_dragons(src, genome.bases()) <= 2


# ================================================================ 9. 自博弈

@need_resources
@need_solver
def test_self_play_candidate_generator_respects_limit(src, roster):
    """`ml.self_play._generate_candidates` 的两条路径都守住 `<= 2`。"""
    pytest.importorskip("pyarrow")
    from aoqi_sim.ml import self_play as self_play_mod

    context = {"src": src, "roster": roster}
    rng = random.Random(3)
    genomes = self_play_mod._generate_candidates(None, 0, [], rng, 6, context, "ranked")
    for genome in genomes:
        assert constraints_mod.count_dragons(src, genome.bases()) <= 2, (
            "缺省采样路径放出了超限候选：%r" % (genome.bases(),))
    # 显式生成器（外部产物）同样要被复核过滤
    dirty = [_genome_of(bases) for bases in DIRTY_LINEUPS]
    filtered = self_play_mod._generate_candidates(
        lambda *_a, **_k: list(dirty), 0, [], rng, 0, context, "ranked")
    assert filtered == [], "显式生成器的 3 龙尊产物没有被过滤：%r" % (filtered,)


@need_resources
def test_warm_start_without_model_defaults_to_two_dragons(src, roster, tmp_path):
    """不传 `model` 也不传 `max_dragons` 时，`warm_start_genomes` 默认上限仍为 2。"""
    import json
    from aoqi_sim.solver import runner as runner_mod

    exp_dir = tmp_path / "exp"
    exp_dir.mkdir()
    index = exp_dir / "index.jsonl"
    dirty = _genome_of(DIRTY_LINEUPS[0])
    clean = _genome_of(CLEAN_LINEUP)
    rows = [
        {"mode": "ranked", "win_rate": 1.0, "max_round_rate": 0.0,
         "attacker_genome": dirty.to_dict()},
        {"mode": "ranked", "win_rate": 1.0, "max_round_rate": 0.0,
         "attacker_genome": clean.to_dict()},
    ]
    index.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                     encoding="utf-8")
    genomes, stats = runner_mod.warm_start_genomes(
        src, roster, capture_dir=None, include_capture=False, mode="ranked",
        experience_dir=str(exp_dir),
        benchmark_dir=str(tmp_path / "no_bench"),
        model=None)
    assert stats.get("dragon_cap") == 2, "缺省未传 model 时 dragon_cap 应为 2：%r" % (stats,)
    for genome in genomes:
        assert constraints_mod.count_dragons(src, genome.bases()) <= 2, (
            "无 model 热启动放出了超限龙尊：%r" % (genome.bases(),))

