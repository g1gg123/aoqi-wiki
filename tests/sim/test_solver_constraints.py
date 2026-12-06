# -*- coding: utf-8 -*-
"""M1 验收：`LineupGenome` 基因编码 + OR-Tools CP-SAT 约束内核（`aoqi_sim/solver/`）。

规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` 4.1 / 4.2 / 6 M1。

覆盖范围（逐条对应 M1 验收标准）：

1. `LineupGenome` 与 `formation_code` 双向无损往返（经典 6+1 / 传奇 5+1 / 契约召唤 /
   同格携带 / 英雄技 / 通灵技 / affix / transforms）；
2. `sample_diverse(100, seed=42)` 全部通过 `lineup._validate_decoded_formation` 与
   `roundtrip_ok`，合法率 100%，签名零重复；
3. 100 套随机破坏后 `repair()` 成功率 >= 98%，平均单次耗时 < 20 ms；
4. 专项硬约束：must_include_species（本体 / 皮肤）、locked_slots、arena_legend 5+1 与
   ranked 6+1、禁选精灵/英雄技/通灵技、先手速度下界（确认无 affix 假加成）、
   机制对策保底（`enemy_features` -> `counter_pool`）、超时兜底确定性降级。

测试策略：真实资源（`cache/play`、`output/roster.json`）缺失时整份跳过并写明原因，不伪造通过。
"""
import os
import random
from dataclasses import replace
from time import perf_counter


def _now():
    # 单调计时（只用 perf_counter，避免受系统时钟调整影响）
    return perf_counter()

import pytest

from aoqi_sim import arena_config
from aoqi_sim import lineup
from aoqi_sim import recommend_candidates as cand
from aoqi_sim import recommend_eval as ev
from aoqi_sim.solver import MISSING_SOLVER_DEPS, LineupGenome
from aoqi_sim.solver import constraints as solver_constraints
from aoqi_sim.solver import genome as solver_genome

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
_REASON = "缺少真实资源（cache/play、output/roster.json），M1 端到端单测跳过"
HAVE_RESOURCES = os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)

pytestmark = pytest.mark.skipif(not HAVE_RESOURCES, reason=_REASON)


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def ctx():
    """真实官方资源 + 插件库 + 场景预设 + 背包（只读离线缓存，不联网）。"""
    return ev.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER, offline=True)


@pytest.fixture(scope="module")
def src(ctx):
    return ctx["src"]


@pytest.fixture(scope="module")
def roster(ctx):
    return ctx["roster"]


@pytest.fixture(scope="module")
def mapping(src, roster):
    return solver_genome.RosterMap(roster, src)


@pytest.fixture(scope="module")
def model(src, roster):
    """ranked（6+1）模式的约束模型（候选池预计算只做一次）。"""
    instance = solver_constraints.ConstraintModel(
        src, roster, solver_constraints.SolverConstraints(mode="ranked"))
    yield instance
    instance.close()


def _validate(src, roster, code, mode):
    """官方合法性校验（空列表 = 合法）。"""
    return list(lineup._validate_decoded_formation(src, code, roster, None,
                                                warnings=[], mode=mode))


def _assert_legal(src, roster, code, mode):
    assert cand.roundtrip_ok(code), "阵型代码往返校验失败：%s" % (code,)
    errors = _validate(src, roster, code, mode)
    assert not errors, "官方校验不通过：%s" % ("；".join(errors),)


def _six_bases(mapping, limit=6):
    # 背包里的前若干本体（按 raceId 排序，结果确定）
    return sorted(mapping.by_base)[:limit]


def _lineup_of(bases, mapping, affix=0, hero=None, psychic=None, transforms=()):
    # 本体列表 -> recommend_candidates 风格阵容规格
    mains = [{"slot": index, "race": mapping.instance_race_for(base)}
             for index, base in enumerate(bases)]
    return ({"mains": mains, "links": [], "hero": hero, "psychic": psychic,
             "transforms": list(transforms)}, affix)


# 1. 基因与阵型代码互转

def test_genome_classic_roundtrip(src, roster, mapping):
    # 经典 6+1：阵容规格 -> 基因 -> 阵型代码 -> 基因，结构完全一致
    bases = _six_bases(mapping)
    lineup_spec, affix = _lineup_of(bases, mapping, affix=2)
    genome = LineupGenome.from_lineup(lineup_spec, roster, src, affix=affix)
    assert genome.main_count() == len(bases)
    assert genome.affix == 2
    code = genome.to_formation_code(roster, src)
    _assert_legal(src, roster, code, "arena_classic")
    restored = LineupGenome.from_formation_code(code, roster, src)
    assert restored.signature() == genome.signature(), "往返后签名不一致"
    assert restored.affix == 2
    assert restored.main_count() == len(bases)


def test_genome_legend_five_plus_one(src, roster, mapping):
    # 传奇 5+1：主精灵上限 5，代码必须过 arena_legend 校验
    main_limit, _link_limit = cand.scene_limits(mode="arena_legend")
    assert main_limit == 5, "传奇竞技场应为 5+1"
    bases = _six_bases(mapping, limit=main_limit)
    lineup_spec, affix = _lineup_of(bases, mapping, affix=5)
    genome = LineupGenome.from_lineup(lineup_spec, roster, src, affix=affix)
    code = genome.to_formation_code(roster, src)
    _assert_legal(src, roster, code, "arena_legend")
    restored = LineupGenome.from_formation_code(code, roster, src)
    assert restored.signature() == genome.signature()


def test_genome_with_contract_and_carry(src, roster, mapping, model):
    # 带契约/召唤（独立占格）与同格携带（ar=2）的往返无损
    if not model.contract_pairs and not model.carry_pairs:
        pytest.skip("背包里没有可用的契约/召唤或携带配对")
    slots = [None] * 9
    carried = []
    links = []
    link_slots = []
    bases = _six_bases(mapping)
    for index, base in enumerate(bases):
        slots[index] = base
    if model.contract_pairs:
        owner, target = model.contract_pairs[0]
        slots[0] = owner
        slots[6] = target
        links.append(("召唤", 0, target))
        link_slots.append((0, 6))
    if model.carry_pairs:
        owner, target = model.carry_pairs[0]
        if owner not in slots:
            empty = next(index for index, value in enumerate(slots) if value is None)
            slots[empty] = owner
        carried.append((slots.index(owner), target))
    genome = LineupGenome(slots=tuple(slots), carried=tuple(carried), links=tuple(links),
                          affix=3, link_slots=tuple(link_slots)).canonical()
    code = genome.to_formation_code(roster, src)
    assert cand.roundtrip_ok(code)
    restored = LineupGenome.from_formation_code(code, roster, src)
    assert set(restored.carried) == set(genome.carried), "携带关系往返丢失"
    assert set(restored.links) == set(genome.links), "契约/召唤往返丢失"
    assert restored.main_count() == genome.main_count(), "主精灵数量往返变化"


def test_genome_with_skills_and_transforms(src, roster, mapping, model):
    # 英雄技 / 通灵技 / 元能技 / affix 全部往返无损
    bases = _six_bases(mapping)
    slots = tuple(bases) + (None,) * (9 - len(bases))
    heroes = sorted(model._grantors("hero_skills"))
    psychics = sorted(model._grantors("psychic_skills"))
    hero = heroes[0] if heroes else None
    psychic = psychics[0] if psychics else None
    transforms = ()
    for item in model.pool:
        if not item.self_element_skill:
            continue
        if item.base_race_id in bases:
            transforms = ((item.self_element_skill, bases.index(item.base_race_id), 0),)
            break
    genome = LineupGenome(slots=slots, hero_skill_id=hero, psychic_skill_id=psychic,
                          transforms=transforms, affix=7).canonical()
    code = genome.to_formation_code(roster, src)
    assert cand.roundtrip_ok(code)
    restored = LineupGenome.from_formation_code(code, roster, src)
    assert restored.hero_skill_id == genome.hero_skill_id
    assert restored.psychic_skill_id == genome.psychic_skill_id
    assert restored.transforms == genome.transforms
    assert restored.affix == 7


def test_genome_canonical_is_order_independent(src, roster, mapping):
    # canonical() 让同一阵容的任意字段顺序得到同一签名
    bases = _six_bases(mapping)
    slots = tuple(bases) + (None,) * (9 - len(bases))
    links = (("召唤", 0, bases[1]), ("召唤", 1, bases[2]))
    a = LineupGenome(slots=slots, links=links).canonical()
    b = LineupGenome(slots=slots, links=tuple(reversed(links))).canonical()
    assert a.signature() == b.signature()
    assert hash(a) == hash(b)
    assert len({a, b}) == 1, "同一阵容必须只有一种哈希"


def test_genome_dict_roundtrip(src, roster, mapping):
    # to_dict() / from_dict() 往返一致（经验池落盘口径）
    bases = _six_bases(mapping)
    genome = LineupGenome(slots=tuple(bases) + (None,) * (9 - len(bases)), affix=4)
    restored = LineupGenome.from_dict(genome.to_dict())
    assert restored == genome.canonical()
    assert restored.signature() == genome.signature()

# 2. 从零采样 100 套

def test_sample_diverse_100_all_legal_and_unique(src, roster, model):
    # 验收核心：100 套从零采样全部合法（官方校验 + 往返），且签名零重复
    if not solver_constraints.HAS_ORTOOLS:
        pytest.skip("未安装 ortools：%s" % ("、".join(MISSING_SOLVER_DEPS),))
    genomes = model.sample_diverse(100, seed=42)
    assert len(genomes) == 100, "采样数量不足：%d" % (len(genomes),)
    signatures = [genome.signature() for genome in genomes]
    assert len(set(signatures)) == len(genomes), "采样结果出现重复签名"
    legal = 0
    bad = []
    for genome in genomes:
        code = model.code_of(genome)
        errors = _validate(src, roster, code, "ranked")
        if not errors and cand.roundtrip_ok(code):
            legal += 1
        else:
            bad.append((genome.signature(), errors[:1]))
    assert legal == len(genomes), "合法率 %d/%d，首个失败：%s" % (
        legal, len(genomes), bad[:1])
    assert model.stats["last_seconds"] < 30.0, "100 套采样耗时异常：%.2fs" % (
        model.stats["last_seconds"],)


def test_sample_respects_mode_main_limit(model):
    # 采样结果必须满足模式人数上限（ranked 6+1）
    main_limit, _link_limit = cand.scene_limits(mode="ranked")
    for genome in model.sample_diverse(5, seed=11):
        assert genome.main_count() <= main_limit
        assert genome.link_count() <= model.link_limit


# 3. 随机破坏后的修复

def _break_genome(genome, rng, bases, banned_base, kind):
    # 施加一种破坏，返回被破坏的基因（可能不改任何东西）
    slots = list(genome.slots)
    if kind == "extra":
        free = [index for index, value in enumerate(slots) if value is None]
        if free:
            slots[rng.choice(free)] = rng.choice(bases)
        return replace(genome, slots=tuple(slots))
    if kind == "dup":
        filled = [index for index, value in enumerate(slots) if value is not None]
        if len(filled) >= 2:
            slots[filled[1]] = slots[filled[0]]
        return replace(genome, slots=tuple(slots))
    if kind == "banned":
        filled = [index for index, value in enumerate(slots) if value is not None]
        if filled:
            slots[rng.choice(filled)] = banned_base
        return replace(genome, slots=tuple(slots))
    if kind == "hero":
        return replace(genome, hero_skill_id=999999)
    if kind == "links":
        links = tuple(list(genome.links) + [("召唤", 0, rng.choice(bases))])
        return replace(genome, links=links, link_slots=())
    if kind == "drop":
        filled = [index for index, value in enumerate(slots) if value is not None]
        if len(filled) > 2:
            slots[rng.choice(filled)] = None
        return replace(genome, slots=tuple(slots))
    raise AssertionError("未知破坏类型：%s" % (kind,))


def test_repair_100_broken_genomes(src, roster, model):
    # 验收核心：100 套随机破坏后修复成功率 >= 98%、平均单次耗时 < 20 ms
    if not solver_constraints.HAS_ORTOOLS:
        pytest.skip("未安装 ortools：%s" % ("、".join(MISSING_SOLVER_DEPS),))
    genomes = model.sample_diverse(100, seed=42)
    assert len(genomes) == 100
    banned_base = model.pool[5].base_race_id
    bases = [item.base_race_id for item in model.pool]
    rng = random.Random(9)
    kinds = ("extra", "dup", "banned", "hero", "links", "drop", "extra", "hero")
    succeeded = 0
    elapsed = []
    failures = []
    for index, genome in enumerate(genomes):
        kind = kinds[index % len(kinds)]
        broken = _break_genome(genome, rng, bases, banned_base, kind)
        started = _now()
        fixed = model.repair(broken, seed=index)
        elapsed.append(_now() - started)
        errors = model.validate(fixed)
        if errors:
            failures.append((index, kind, errors[:1]))
        else:
            succeeded += 1
    rate = succeeded / float(len(genomes))
    average = sum(elapsed) / len(elapsed) * 1000.0
    assert rate >= 0.98, "修复成功率 %.2f%% < 98%%，失败样本：%s" % (
        rate * 100.0, failures[:3])
    assert average < 20.0, "平均单次修复 %.2f ms >= 20 ms" % (average,)


def test_repair_smallest_edit_distance(src, roster, model):
    # 只破坏一处（英雄技号非法）时，修复应只动那一处
    genome = model.sample_diverse(1, seed=5)[0]
    broken = replace(genome, hero_skill_id=999999)
    fixed = model.repair(broken, seed=0)
    assert not model.validate(fixed)
    assert fixed.main_count() == genome.main_count(), "修复不应改变主精灵数量"
    distance = solver_constraints._distance(fixed, broken)
    assert distance <= 2, "最小编辑距离修复动了 %d 处" % (distance,)


def test_repair_never_raises_on_garbage(model):
    # 任何畸形输入都必须返回基因、不抛未捕获异常
    garbage = LineupGenome(slots=(None,) * 9)
    fixed = model.repair(garbage, seed=1)
    assert isinstance(fixed, LineupGenome)
    assert fixed.main_count() <= model.team_max

# 4. 专项硬约束

def test_must_include_species_by_base_race(src, roster, model):
    # 强制包含指定本体（raceId = 本体）：从零配阵必须带上它
    target = model.pool[17].base_race_id
    constraints = solver_constraints.SolverConstraints(mode="ranked",
                                                      must_include_species=(target,))
    genomes = model.sample_diverse(5, seed=42, constraints=constraints)
    assert genomes, "强制包含本体后采不到阵容"
    for genome in genomes:
        assert target in genome.bases(), "缺少必带本体 %d" % (target,)
        code = model.code_of(genome)
        _assert_legal(src, roster, code, "ranked")


def test_must_include_species_by_skin_race(src, roster, model, mapping):
    # 强制包含皮肤 raceId 时按本体归并（皮肤与本体在同一身份组）
    skin = None
    for pet in roster.get("pets") or ():
        race = pet.get("race_id")
        base = pet.get("base_race_id")
        if not race or not base or int(race) == int(base):
            continue
        if mapping.base_of(race) in model.by_base:
            skin = int(race)
            break
    if skin is None:
        pytest.skip("背包里没有可用皮肤实例")
    base = mapping.base_of(skin)
    constraints = solver_constraints.SolverConstraints(mode="ranked",
                                                      must_include_species=(skin,))
    genomes = model.sample_diverse(3, seed=7, constraints=constraints)
    assert genomes, "强制包含皮肤后采不到阵容"
    for genome in genomes:
        assert base in genome.bases(), "强制皮肤 %d 应归并到本体 %d" % (skin, base)
        code = model.code_of(genome)
        _assert_legal(src, roster, code, "ranked")


def test_locked_slots_fixed(src, roster, model):
    # 锁定格位：指定格必须站指定本体，且结果仍合法
    first = model.pool[3].base_race_id
    second = model.pool[8].base_race_id
    constraints = solver_constraints.SolverConstraints(
        mode="ranked", locked_slots=((0, first), (2, second)))
    genomes = model.sample_diverse(4, seed=13, constraints=constraints)
    assert genomes, "锁定格位后采不到阵容"
    for genome in genomes:
        assert genome.slots[0] == first, "0 号格应为锁定的 %d，实际 %r" % (
            first, genome.slots[0])
        assert genome.slots[2] == second, "2 号格应为锁定的 %d，实际 %r" % (
            second, genome.slots[2])
        code = model.code_of(genome)
        _assert_legal(src, roster, code, "ranked")


def test_team_speed_counts_mains_only(src, roster, model):
    """P0-1：`team_speed` **只计主精灵**，契约/召唤（`links`）的速度一律不计。

    引擎先手判定（`lineup.team_speed_detail` / `engine.begin_round`）与真实战报玩家层
    `sp` 都是「只算主体」口径；旧写法把 `genome.links` 的速度也加进来，等于让契约兽
    帮主阵抢速度。
    """
    if not model.contract_pairs:
        pytest.skip("背包里没有可用的契约/召唤配对，无法构造 links")
    bases = [model.pool[index].base_race_id for index in range(min(3, len(model.pool)))]
    owner, target = None, None
    for pair in model.contract_pairs:
        if pair[0] in bases and pair[1] not in bases:
            owner, target = pair
            break
    if owner is None:
        owner, target = model.contract_pairs[0]
        bases = [owner] + [base for base in bases if base != target][:2]
    slots = [None] * solver_genome.SLOT_COUNT
    for index, base in enumerate(bases):
        slots[index] = base
    slots[6] = target
    links = (("召唤", 0, target),)
    genome = LineupGenome(slots=tuple(slots), links=links,
                          link_slots=((0, 6),)).canonical()
    without = LineupGenome(slots=tuple(slots)).canonical()
    # 契约/召唤的速度**不得**计入
    assert model.team_speed(genome) == pytest.approx(model.team_speed(without))
    mains_only = sum(model.by_base[base].speed for base in genome.slots if base is not None)
    assert model.team_speed(genome) == pytest.approx(mains_only)
    # 与引擎真口径同源：lineup 侧也只算主体（TEAM_SPEED_KINDS 只有 None）
    assert lineup.TEAM_SPEED_KINDS == (None,)


def test_locked_slots_off_position_rejected_and_repaired(src, roster, model):
    """P0-1：「精灵在场上但站错格」必须被 `_accept` 与 `is_legal_genome` 拦下并修回精确格位。"""
    from aoqi_sim.solver import operators as operators_mod

    first = model.pool[3].base_race_id
    second = model.pool[8].base_race_id
    constraints = solver_constraints.SolverConstraints(
        mode="ranked", locked_slots=((0, first), (2, second)))
    # 构造「两只都在场上、但 0 号格不是 first」的错位基因
    slots = [None] * solver_genome.SLOT_COUNT
    slots[0] = second
    slots[1] = first
    for position, index in zip((2, 3, 4, 5), (5, 6, 7, 9)):
        slots[position] = model.pool[index].base_race_id
    wrong = LineupGenome(slots=tuple(slots)).canonical()
    assert first in wrong.bases() and second in wrong.bases(), "错位基因应两只都在场上"
    model._apply(constraints)
    required = tuple(getattr(model.constraints, "required_counter_tags", ()) or ())
    # `_accept` 必须因「站错格」拒绝（旧写法只查 base 是否在场上，会误判为通过）
    assert model._accept(wrong, required) is False
    # `is_legal_genome` 也必须拒绝（否则热启动/变异子代会绕过 repair）
    assert operators_mod.is_legal_genome(model, wrong) is False
    fixed = model.repair(wrong, seed=3)
    assert fixed.slots[0] == first, "0 号格应被修回锁定的 %d，实际 %r" % (
        first, fixed.slots[0])
    assert fixed.slots[2] == second, "2 号格应被修回锁定的 %d，实际 %r" % (
        second, fixed.slots[2])
    assert model._accept(fixed, required) is True
    _assert_legal(src, roster, model.code_of(fixed), "ranked")


def test_mode_switch_legend_vs_ranked(src, roster):
    # 模式切换：传奇 5+1 只能 5 主力，ranked 6+1 必须 6 主力
    legend = solver_constraints.ConstraintModel(
        src, roster, solver_constraints.SolverConstraints(mode="arena_legend"))
    ranked = solver_constraints.ConstraintModel(
        src, roster, solver_constraints.SolverConstraints(mode="ranked"))
    try:
        assert legend.team_max == 5, "传奇模式主力上限应为 5"
        assert ranked.team_max == 6, "ranked 模式主力上限应为 6"
        for genome in legend.sample_diverse(3, seed=21):
            assert genome.main_count() == 5
            _assert_legal(src, roster, legend.code_of(genome), "arena_legend")
        for genome in ranked.sample_diverse(3, seed=21):
            assert genome.main_count() == 6
            _assert_legal(src, roster, ranked.code_of(genome), "ranked")
    finally:
        legend.close()
        ranked.close()


def test_banned_species_excluded(src, roster, model):
    # 禁选精灵：不得出现在任何采样结果里（皮肤按本体归并）
    banned = model.pool[9].base_race_id
    constraints = solver_constraints.SolverConstraints(
        mode="ranked", bans={"banned_species": [banned]})
    genomes = model.sample_diverse(6, seed=33, constraints=constraints)
    assert genomes, "禁用一只后仍然应该能采到阵容"
    for genome in genomes:
        assert banned not in genome.bases(), "禁选本体 %d 出现在结果里" % (banned,)
        _assert_legal(src, roster, model.code_of(genome), "ranked")


def test_banned_hero_and_psychic_excluded(src, roster, model):
    # 禁选英雄技 / 通灵技：不得被选中
    heroes = sorted(model._grantors("hero_skills"))
    psychics = sorted(model._grantors("psychic_skills"))
    if not heroes and not psychics:
        pytest.skip("背包里没有可授予的英雄技/通灵技")
    hero = heroes[0] if heroes else None
    psychic = psychics[0] if psychics else None
    bans = {"banned_heroes": [hero] if hero else [],
            "banned_psychics": [psychic] if psychic else []}
    constraints = solver_constraints.SolverConstraints(mode="ranked", bans=bans)
    genomes = model.sample_diverse(5, seed=44, constraints=constraints)
    assert genomes
    for genome in genomes:
        if hero is not None:
            assert genome.hero_skill_id != hero, "禁用英雄技 %d 仍被选中" % (hero,)
        if psychic is not None:
            assert genome.psychic_skill_id != psychic, "禁用通灵技 %d 仍被选中" % (
                psychic,)


def test_speed_floor_without_affix_bonus(src, roster, model):
    # 先手速度下界：全队面板速度之和 >= enemy_speed + margin，且 affix 不提供任何加速度
    required = 4000.0
    margin = 80.0
    constraints = solver_constraints.SolverConstraints(
        mode="ranked", enemy_speed=required, speed_margin_min=margin, affix=7)
    genomes = model.sample_diverse(3, seed=55, constraints=constraints)
    assert genomes, "速度下界 %.0f 下采不到阵容（池子速度可能不足）" % (required,)
    for genome in genomes:
        assert genome.affix == 7
        total = model.team_speed(genome)
        assert total >= required + margin, "全队速度 %.1f 未达下界 %.1f" % (
            total, required + margin)
        _assert_legal(src, roster, model.code_of(genome), "ranked")


def test_affix_table_has_no_speed(src):
    # 官方 10 档阵型加成里没有任何加速度的条目（速度约束不加 affix 项的依据）
    table = src.get("formation_affixes") or {}
    why = "缺少官方阵型加成表 formation_affixes"
    assert table, why
    for level, row in table.items():
        text = "%s%s" % (row.get("name") or "", row.get("desc") or "")
        assert "速度" not in text, "%s 档加成里出现了速度：%s" % (level, text)
    from aoqi_sim.eras.lingchu import FORMATION_AFFIXES
    for level, entries in FORMATION_AFFIXES.items():
        for name, _value, _kind in entries:
            assert "速度" not in name, "%s 档引擎加成里出现了速度" % (level,)

def test_counter_tags_floor(src, roster, model, ctx):
    # 机制对策保底：enemy_features -> counter_pool -> required_counter_tags
    from aoqi_sim import recommend_search

    features = {"tags": {"heal": True, "shield": True}, "defense_buff": 26}
    required = solver_constraints.enemy_features_to_tags(features)
    assert "anti_heal" in required, "heal 守阵应要求 anti_heal"
    assert "shield_break" in required, "shield 守阵应要求 shield_break"
    assert "burst" in required, "26 繁花成阵应要求 burst"
    pool = recommend_search.build_counter_pool(src, roster)
    summary = solver_constraints.counter_pool_tags(pool)
    usable = [tag for tag in required if summary.get(tag)]
    if not usable:
        pytest.skip("背包里没有带这些对策标签的本体：%s" % (required,))
    constraints = solver_constraints.SolverConstraints(
        mode="ranked", required_counter_tags=tuple(usable), soft_counter_tags=tuple(usable))
    genomes = model.sample_diverse(4, seed=66, constraints=constraints)
    assert genomes, "对策标签保底要求下采不到阵容"
    for genome in genomes:
        covered = set()
        for base in genome.bases():
            item = model.by_base.get(int(base))
            if item is not None:
                covered.update(item.counter_tags)
        for tag in usable:
            assert solver_constraints.COUNTER_TAGS.index(tag) in covered, \
                "缺少对策标签 %s" % (tag,)
        _assert_legal(src, roster, model.code_of(genome), "ranked")


def test_timeout_fallback_still_legal(src, roster):
    # 超时兜底：0.001s 时限下仍返回合法解、不崩溃，并标记走过 fallback
    if not solver_constraints.HAS_ORTOOLS:
        pytest.skip("未安装 ortools")
    manager = solver_constraints.ConstraintModel(
        src, roster, solver_constraints.SolverConstraints(
            mode="ranked", max_time_in_seconds=0.001))
    try:
        genomes = manager.sample_diverse(6, seed=77)
        assert genomes, "超时兜底必须仍能给出合法解"
        for genome in genomes:
            _assert_legal(src, roster, manager.code_of(genome), "ranked")
    finally:
        manager.close()


def test_repair_with_tiny_timeout_still_legal(src, roster):
    # 修复路径的超时兜底同样必须返回合法解
    manager = solver_constraints.ConstraintModel(
        src, roster, solver_constraints.SolverConstraints(mode="ranked"))
    try:
        genomes = manager.sample_diverse(1, seed=88)
        broken = replace(genomes[0], hero_skill_id=999999)
        constraints = solver_constraints.SolverConstraints(
            mode="ranked", max_time_in_seconds=0.001)
        fixed = manager.repair(broken, seed=1, constraints=constraints)
        assert not manager.validate(fixed), "极小时限修复仍须合法"
    finally:
        manager.close()


# 5. 缺依赖时的安全导入（Python 3.8 红线）

def test_dependency_flags_exist():
    # HAS_ORTOOLS / MISSING_SOLVER_DEPS / install_hint 三个可用性标志必须存在且自洽
    from aoqi_sim import solver

    assert isinstance(solver.HAS_ORTOOLS, bool)
    assert isinstance(solver.MISSING_SOLVER_DEPS, tuple)
    hint = solver.install_hint()
    if solver.MISSING_SOLVER_DEPS:
        assert "uv pip install" in hint, "缺依赖时必须给出中文安装提示"
        assert ".venv-solver" in hint
    else:
        assert hint == ""
    report = solver.dependency_report()
    assert report["ortools"] == solver.HAS_ORTOOLS


def test_constraint_model_requires_ortools_gracefully():
    # 没有 ortools 时，require_ortools() 抛中文错误而不是 ImportError
    from aoqi_sim import solver

    if solver.HAS_ORTOOLS:
        cp_model = solver.require_ortools()
        assert hasattr(cp_model, "CpModel")
        return
    with pytest.raises(solver.SolverDependencyError):
        solver.require_ortools()

# 6. 轻量可控夹具（与真实背包无关的建模逻辑）

def _fixture_sources():
    # 构造一份最小可用的 src + roster：4 只本体 + 1 只白板 + 1 组召唤配对
    dictionary = {}
    for race, job, hero, psychic in ((1001, 21, 307000, 0),
                                     (1002, 31, 0, 807000),
                                     (1003, 22, 0, 0),
                                     (1004, 23, 0, 0),
                                     (166645, 32, 0, 0)):
        dictionary[str(race)] = {"raceId": race, "orgName": "测试%d" % (race,),
                                 "job": job, "heroSkillNo": hero,
                                 "psychicsSkillNo": psychic, "groupRaceId": 0,
                                 "speed": 1000 + race % 100, "transformSkillNo": 0}
    pets = []
    for index, race in enumerate((1001, 1002, 1003, 1004, 166645)):
        pets.append({"instance_id": 9000 + index, "race_id": race, "base_race_id": race,
                     "name": "测试%d" % (race,), "power": 1000.0 - index,
                     "power_max": 1000.0 - index, "speed": 1000 + race % 100,
                     "raw": {"astrolabe": ""}})
    src = {"dictionary": dictionary, "skills": {}, "entries": {}, "cfg": {},
           "summon_coeffs": {"summoners": {1001: [1002]}}, "carry": [],
           "form_groups": [], "job_types": {}, "transform_skills": {}}
    roster = {"pets": pets}
    return src, roster


def test_lightweight_fixture_encoding_and_validation():
    # 轻量夹具上基因编解码往返 + 官方校验（不依赖真实资源）
    src, roster = _fixture_sources()
    mapping = solver_genome.RosterMap(roster, src)
    genome = LineupGenome(slots=(1001, 1002, 1003, None, None, None, None, None, None))
    code = genome.to_formation_code(roster, src)
    assert cand.roundtrip_ok(code)
    restored = LineupGenome.from_formation_code(code, roster, src)
    assert restored.slots == genome.slots
    assert not _validate(src, roster, code, None)


def test_lightweight_fixture_rejects_duplicate_body():
    # 轻量夹具上重复本体必须被官方校验拦下（证明约束核不是自说自话）
    src, roster = _fixture_sources()
    genome = LineupGenome(slots=(1001, 1001, None, None, None, None, None, None, None))
    code = genome.to_formation_code(roster, src)
    errors = _validate(src, roster, code, None)
    assert any("重复" in text for text in errors), "重复本体应被拦下：%s" % (errors,)


def test_lightweight_fixture_whiteboard_limit():
    # 白板精英每方最多 1 只
    src, roster = _fixture_sources()
    genome = LineupGenome(slots=(166645, 1001, None, None, None, None, None, None, None))
    code = genome.to_formation_code(roster, src)
    assert not _validate(src, roster, code, None), "单只白板应合法"
    double = LineupGenome(slots=(166645, 166645, None, None, None, None, None, None, None))
    try:
        double_code = double.to_formation_code(roster, src)
    except solver_genome.GenomeError:
        return                        # 编码阶段就拒绝也算通过
    errors = _validate(src, roster, double_code, None)
    assert any("白板" in text for text in errors), "两只白板应被拦下：%s" % (errors,)


def test_lightweight_fixture_constraint_model():
    # 轻量夹具上建约束模型：候选池大小、白板标记、契约配对都要对
    src, roster = _fixture_sources()
    model = solver_constraints.ConstraintModel(
        src, roster, solver_constraints.SolverConstraints(
            mode=None, prefer_full_team=False, min_mains=2, link_limit=1))
    try:
        assert len(model.pool) == 5, "候选池应有 5 只本体，实际 %d" % (len(model.pool),)
        assert any(item.is_whiteboard for item in model.pool), "白板标记丢失"
        assert (1001, 1002) in model.contract_pairs, "召唤配对丢失：%s" % (
            model.contract_pairs,)
        genomes = model.sample_diverse(3, seed=1)
        assert genomes
        for genome in genomes:
            assert 2 <= genome.main_count() <= 3
    finally:
        model.close()


def test_lightweight_fixture_must_include():
    # 轻量夹具上的必带约束
    src, roster = _fixture_sources()
    constraints = solver_constraints.SolverConstraints(
        mode=None, prefer_full_team=False, min_mains=2, must_include_species=(1004,))
    model = solver_constraints.ConstraintModel(src, roster, constraints)
    try:
        genomes = model.sample_diverse(3, seed=2)
        assert genomes, "必带约束下采不到阵容"
        for genome in genomes:
            assert 1004 in genome.bases(), "缺少必带本体 1004"
    finally:
        model.close()


def test_now_helper_returns_monotonic():
    # 计时小工具：单调递增（用于断言耗时）
    first = _now()
    second = _now()
    assert second >= first