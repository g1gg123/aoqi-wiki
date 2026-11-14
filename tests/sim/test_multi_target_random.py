# -*- coding: utf-8 -*-
"""多目标技能选目标新口径的测试锁（2026-11-14 第二十三轮，主人新口径 A 级，**不是机制定案**）。

口径（实现说明 docs/research/2026-11-14-第二十三轮-多目标首位对位-实现说明.md §1/§2/§7）：

* **首位目标 = 与攻击者对位的那一位**：即现行单目标规则解——无技能 target_rule 时是
  rules/target.pick_single，技能自带规则（异灵 206856 的「生命值最少」）时是那条规则解；
* **第 2..N 位 = 在「剩余可攻击候选」里等概率、无放回随机抽**（rules/target.pick_rest_random）：
  候选 = 全部可攻击存活敌方 − 已选位；异灵由 Engine._attackable 排除、阵亡单位不在候选；
* **[集中] 的逐位改写与并段不变**：每个目标位各自改写，多位落到同一持有者就打多段；
* **重放（targets 非 None）与门禁不进随机**：auto_targeting=False ⇒ pick_targets 根本不被调用；
* 规则项 multi_target_tail：默认 random；sequential = 第二十二轮的**逐位补选**，逐位可回退。

**测试只锁语义**（首位身份 / 成员集合 / 段数 / 候选池边界 / 与开关的无关性），
**不写死某一次抽样的身份顺序**——第 2..N 位是随机抽的，把某个 seed 的结果写成期望值等于把
抽样当机制（第二十二轮 6 条旧期望锁就是这么失效的，见实现说明 §8）。

证据等级如实写在这里：首位 = pick_single 的离线复核 217/220（98.6%），第 2..N 位
**一律不可判**（语料没有「同几何重复 ≥6 次」样本）⇒ 本文件锁的是「主人口径的实现」，
不是「官方机制已由战报定案」。
"""
import random

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.rules import merge_rules
from aoqi_sim.rules.target import pick_rest_random, pick_single
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

BIG = 10 ** 6
ATTACKER = "0:1"
SKILL2 = {"id": 900, "count": 2, "multiplier": 1.0}
SKILL3 = {"id": 901, "count": 3, "multiplier": 1.0}
SKILL4 = {"id": 902, "count": 4, "multiplier": 1.0}
# 回退档：与第二十二轮（HEAD）逐位相同的行为（规则项 multi_target_tail）
SEQUENTIAL = {"multi_target_tail": "sequential"}


# ---------------------------------------------------------------- 构造工具

def engine_of(enemies, attacker_slot=6, seed=0, rules=None):
    """攻击者 0:1 + 指定敌方。begin() 之后不跑回合，只做选目标探针。"""
    units = [make_unit(0, 1, attacker_slot)] + list(enemies)
    engine = Engine(make_input(units, seed=seed, rules=rules or {}, max_rounds=1), {},
                    handlers={}, scene_handlers={})
    engine.begin()
    engine.halt_on_end = False
    return engine


def add(engine, uid, name):
    engine.add_status(uid, Status(name, "测试"), "测试")


def add_wide(engine, value, uid=ATTACKER):
    """挂[广域打击·N]（持续 1 次出手）：出手时补选 N 位。"""
    engine.add_status(uid, Status("广域打击", "测试", duration={"unit": "出手", "left": 1},
                                  params={"value": value}), "测试")


def enemy_units(pairs):
    """[(fid, slot, kwargs)] → 敌方单位列表（uid = "1:<fid>"）。"""
    return [make_unit(1, fid, slot, **kwargs) for fid, slot, kwargs in pairs]


def pool_of(engine, team=1):
    """引擎口径的可攻击存活敌方 [(uid, slot)]，按 (slot, uid) 排序（= 候选序）。"""
    return sorted([(unit.uid, unit.slot) for unit in engine.units.values()
                   if unit.team == team and unit.alive
                   and (unit.spec.get("relation") or {}).get("kind") != "异灵"],
                  key=lambda enemy: (enemy[1], enemy[0]))


def picked(engine, skill, count, **kwargs):
    """调一次 pick_targets，返回 (natural_out, final)。"""
    natural = []
    final = engine.pick_targets(engine.units[ATTACKER], dict(skill), count,
                                natural_out=natural, **kwargs)
    return natural, final


def segments_of(engine, start):
    return [(event["target"], event["segment"]) for event in engine.log[start:]
            if event["type"] == "伤害"]


def head_reference(engine, skill, count, exclude=()):
    """第二十二轮（HEAD）通用多目标分支的独立重演：逐位 pick_target(ignore_focus=True)。

    用于证明 multi_target_tail="sequential" 回退档与 HEAD 逐位相同——不是拿被测的
    _natural_targets 自比，而是在测试里按 HEAD 源码独立写一遍那段循环。
    """
    natural = []
    for index in range(count):
        target = engine.pick_target(engine.units[ATTACKER], dict(skill), report=index == 0,
                                    exclude=tuple(exclude) + tuple(natural),
                                    allow_hidden_fallback=False, ignore_focus=True)
        if target is None:
            break
        natural.append(target)
    return natural


# ---------------------------------------------------------------- 一、首位 = 对位（无技能规则）

# ≥3 条几何：攻击者 row0 / row1 / row2；同排最近 / 同排取纵深浅 / 同排唯一 / 只有异排同横排；
# 第一条还让 uid 大小与格子顺序相反（slot0 是 1:9、slot2 是 1:2）——排位靠 slot 而不是 uid。
GEOMETRIES = [
    # (名字, 攻击者格子, [(fid, slot, kwargs)], 说明)
    ("row0-same-row-front", 6,
     [(9, 0, {"hp": BIG}), (2, 2, {"hp": BIG}), (4, 4, {"hp": BIG})],
     "攻击者 slot6（row0/纵深2）：slot0 同横排且纵深最浅 ⇒ pick_single 取 1:9（uid 比 1:2 大也算对）"),
    ("row1-same-row-shallower-depth", 1,
     [(3, 7, {"hp": BIG}), (8, 5, {"hp": BIG}), (2, 4, {"hp": BIG})],
     "攻击者 slot1（row1/纵深0）：同横排有 slot4（纵深1）与 slot7（纵深2）⇒ 取纵深浅的 1:2"),
    ("row2-same-row-only", 2,
     [(5, 6, {"hp": BIG}), (7, 3, {"hp": BIG}), (1, 8, {"hp": BIG})],
     "攻击者 slot2（row2/纵深0）：同横排只有 slot8（纵深2）⇒ 同排优先，取 1:1"),
    ("attacker-deep-row1", 7,
     [(6, 0, {"hp": BIG}), (1, 1, {"hp": BIG}), (3, 3, {"hp": BIG}), (2, 6, {"hp": BIG})],
     "攻击者 slot7（row1/纵深2）：同横排只有 slot1 ⇒ 取 1:1（同排优先，跨纵深），其余异排不进首位"),
]


@pytest.mark.parametrize("name, attacker_slot, pairs, note", GEOMETRIES,
                         ids=[case[0] for case in GEOMETRIES])
def test_first_position_equals_pick_single_over_seeds(name, attacker_slot, pairs, note):
    """**首位 = 对位**：无技能 target_rule 的多目标技能，首位逐位等于 rules/target.pick_single。

    锁什么：首位身份（不是「首位也随机」）；seed 0..4 逐个跑，首位不许随 seed 变；count=3。
    依据：主人口径 2026-11-14；实现说明 §1（首位 = pick_target(ignore_focus=True) =
    pick_with_status = pick_single）与 §7 的 A 读数。note 写下这条几何靠什么成立。
    """
    foes = enemy_units(pairs)
    expected = pick_single(attacker_slot, pool_of(engine_of(foes, attacker_slot=attacker_slot)))
    assert expected is not None, note
    for seed in range(5):
        engine = engine_of(foes, attacker_slot=attacker_slot, seed=seed)
        natural, final = picked(engine, SKILL3, 3)
        assert len(natural) == 3, (name, seed, natural)
        assert natural[0] == expected, (name, seed, natural)
        assert final[0] == expected, (name, seed, final)


@pytest.mark.parametrize("name, attacker_slot, pairs, note", GEOMETRIES,
                         ids=[case[0] for case in GEOMETRIES])
def test_tail_positions_are_the_rest_of_the_attackable_pool(name, attacker_slot, pairs, note):
    """**第 2..N 位 ⊆ 剩余可攻击候选** + 无重复（不放回）+ 集合大小 = min(目标位数, 候选数)。

    锁什么：成员集合边界（候选池 = 全部可攻击存活敌方 − 首位），不断言身份顺序。
    依据：主人口径 2026-11-14；实现说明 §1（pick_rest_random 的 ①③④ 步）。
    """
    foes = enemy_units(pairs)
    for seed in range(5):
        engine = engine_of(foes, attacker_slot=attacker_slot, seed=seed)
        pool = [uid for uid, _slot in pool_of(engine)]
        count = 4 if len(pool) >= 4 else 3
        natural, final = picked(engine, SKILL4 if count == 4 else SKILL3, count)
        first = pick_single(attacker_slot, pool_of(engine))
        assert natural[0] == first, (name, seed, natural)
        assert len(natural) == len(set(natural)), (name, seed, natural)        # 无重复（不放回）
        assert set(natural) <= set(pool), (name, seed, natural)                # ⊆ 候选池
        assert set(natural[1:]) <= set(pool) - {first}, (name, seed, natural)  # 不选首位
        assert len(set(natural)) == min(count, len(pool))
        assert final == natural                                                # 无 [集中] ⇒ 恒等映射


# ---------------------------------------------------------------- 二、首位 = 技能自带规则解

def test_first_position_equals_skill_rule_not_pick_single():
    """**首位 = 技能规则解**：「生命值最少」的多目标技能，首位 = 当前生命最低那位，不是 pick_single。

    站位特意让三种口径分人（hp ≤ max_hp 全部合法，只用 initial 一个来源）：
    pick_single 取同横排最近的 1:2（slot0，当前生命 700）；当前生命最低是 1:4（500）；
    而**生命上限**最低也是 1:2（900）⇒ 首位若按 max_hp 选、或按 pick_single 选，两种都会红。
    依据：主人口径 2026-11-14（首位 = 现有单目标规则的解，含技能规则）；实现说明 §7 的 A2 读数。
    """
    foes = [make_unit(1, 2, 0, initial={"max_hp": 900, "hp": 700, "vigour": 0}),
            make_unit(1, 3, 1, initial={"max_hp": 3000, "hp": 600, "vigour": 0}),
            make_unit(1, 4, 2, initial={"max_hp": 2000, "hp": 500, "vigour": 0}),
            make_unit(1, 5, 3, initial={"max_hp": 1200, "hp": 800, "vigour": 0})]
    skill = {"id": 206856, "count": 3, "multiplier": 1.1, "target_rule": {"kind": "生命值最少"}}
    for seed in range(5):
        engine = engine_of(foes, seed=seed)
        foes_now = [unit for unit in engine.units.values() if unit.team == 1]
        lowest_current = min(foes_now, key=lambda u: (u.hp, u.slot, u.uid))
        lowest_max = min(foes_now, key=lambda u: (u.max_hp, u.slot, u.uid))
        default = pick_single(6, pool_of(engine))
        natural, final = picked(engine, skill, 3)
        assert natural[0] == lowest_current.uid, (seed, natural)    # 规则解 = 当前生命最低
        assert natural[0] != default, (seed, natural)               # 不是 pick_single 那位
        assert natural[0] != lowest_max.uid, (seed, natural)        # 也不是按生命上限
        assert len(natural) == len(set(natural)) == 3
        assert set(natural[1:]) <= {uid for uid, _slot in pool_of(engine)} - {natural[0]}
        assert final == natural                                     # 没有 [集中] ⇒ 恒等映射


def test_first_position_equals_rule_solution_when_rule_and_scope_coexist():
    """规则解与 [集中] 同时在场：首位先按规则解出来（ignore_focus=True），再逐位改写。

    站位：生命值最少的解是 1:5(700)；[集中·全体] 持有者 1:2 ⇒ 自然目标首位 = 1:5、
    最终三位都并到 1:2。锁「首位按规则、改写仍逐位生效」这两层不互相吞掉。
    """
    foes = [make_unit(1, 2, 0, hp=1000), make_unit(1, 3, 1, hp=900),
            make_unit(1, 4, 2, hp=800), make_unit(1, 5, 3, hp=700)]
    skill = {"id": 206857, "count": 3, "multiplier": 1.1, "target_rule": {"kind": "生命值最少"}}
    engine = engine_of(foes)
    add(engine, "1:2", "集中·全体")
    natural, final = picked(engine, skill, 3)
    assert natural[0] == "1:5"
    assert final == ["1:2", "1:2", "1:2"]


# ---------------------------------------------------------------- 三、第 2..N 位：随机语义

RANDOM_BOARD = [(2, 0, {"hp": BIG}), (3, 1, {"hp": BIG}), (4, 2, {"hp": BIG}),
                (5, 3, {"hp": BIG}), (6, 4, {"hp": BIG})]


def test_same_seed_reproduces_the_same_target_list():
    """**同 seed 逐位可复现**：同一个 seed 两次建引擎、结果逐位相同（count=3 与 count=4 各一次）。

    依据：实现说明 §1（候选先按 (slot, uid) 排序再 rng.sample，与 plugins._random_pick
    同一口径）/ §7 的 B 读数。
    """
    foes = enemy_units(RANDOM_BOARD)
    for skill, count in ((SKILL3, 3), (SKILL4, 4)):
        first_run = picked(engine_of(foes, seed=0), skill, count)
        second_run = picked(engine_of(foes, seed=0), skill, count)
        assert first_run == second_run, (count, first_run, second_run)


def test_multiple_seeds_yield_more_than_one_target_set():
    """**≥5 个 seed 能出现 ≥2 种集合**：第 2..N 位确实是随机抽的，不是固定顺序。

    若实现退回「逐位补选」或固定顺序，6 个 seed 的集合只会有 1 种 ⇒ 本测试变红。
    依据：主人口径（第 2..N 位等概率随机）；实现说明 §7 的 B 读数。
    """
    foes = enemy_units(RANDOM_BOARD)
    firsts, tail_sets = set(), set()
    for seed in range(6):
        natural, _final = picked(engine_of(foes, seed=seed), SKILL3, 3)
        firsts.add(natural[0])
        tail_sets.add(frozenset(natural[1:]))
    assert len(tail_sets) >= 2, tail_sets    # 尾部至少两种组合（随机）
    assert len(firsts) == 1, firsts          # 首位不随 seed 变（= 对位）


def test_random_tail_never_picks_aliens_or_dead_or_the_first_position():
    """**候选池边界**：不选异灵（_attackable 假）、不选已阵亡、不重复选首位。

    确定性设计：可攻击存活候选只有 1:2（首位）与 1:3 两位，count=3 ⇒ 尾部只能抽 1:3 一位；
    若异灵进了候选池、或阵亡单位仍算候选，len(natural) 会变成 3 / 出现 1:4 / 1:5 ⇒ 红。
    依据：主人口径（候选 = 全部**可攻击存活**敌方 − 已选位）；Engine._attackable（秩序异灵
    不会被攻击，docs/research/2026-10-09-秩序异灵修正规格.md）与 pick_target 的 e.alive 过滤。
    """
    foes = [make_unit(1, 2, 0, hp=BIG),
            make_unit(1, 3, 1, hp=BIG),
            make_unit(1, 4, 2, hp=BIG, relation={"kind": "异灵", "owner": "1:2"}),
            make_unit(1, 5, 3, hp=BIG)]
    for seed in range(6):
        engine = engine_of(foes, seed=seed)
        engine.units["1:5"].alive, engine.units["1:5"].hp = False, 0     # 1:5 阵亡
        natural, final = picked(engine, SKILL3, 3)
        assert natural[0] == "1:2", (seed, natural)                   # 首位 = 对位（1:2）
        assert len(natural) == 2, (seed, natural)                     # 只剩 1:3 可补
        assert set(natural) == {"1:2", "1:3"}, (seed, natural)
        assert "1:4" not in natural and "1:5" not in natural         # 异灵 / 阵亡都不是候选
        assert len(set(natural)) == len(natural) == 2                 # 不放回、不重复首位


def test_candidate_pool_shortage_takes_all_and_caps_the_count():
    """**候选不足时全取且上限正确**：3 位候选 + count=4 ⇒ 3 位全取（不重复、不越界）。

    依据：pick_rest_random 的 min(count, len(pool))（实现说明 §1 的 ③ 步）。
    """
    foes = enemy_units([(2, 0, {"hp": BIG}), (3, 1, {"hp": BIG}), (4, 2, {"hp": BIG})])
    expected = {uid for uid, _slot in pool_of(engine_of(foes))}
    for seed in range(4):
        engine = engine_of(foes, seed=seed)
        natural, final = picked(engine, SKILL4, 4)
        assert len(natural) == 3 and set(natural) == expected, (seed, natural)
        assert len(set(natural)) == 3
        assert final == natural


def test_single_candidate_geometry_keeps_one_target():
    """只剩 1 位可攻击敌方时，多目标技能只打 1 位（count=3 也不会补出重复目标）。"""
    foes = enemy_units([(2, 0, {"hp": BIG})])
    engine = engine_of(foes, seed=2)
    natural, final = picked(engine, SKILL3, 3)
    assert natural == ["1:2"] and final == ["1:2"]


def test_pick_rest_random_is_a_pure_sampler_over_the_sorted_pool():
    """纯函数锁：pick_rest_random = 排序候选 − exclude → rng.sample → 按 (slot, uid) 排回。

    锁什么：**无放回**（返回值两两不同）、**排序口径**（同一组合的位序不随抽样过程抖动）、
    **候选不足取全**（min(count, len(pool))）、**空候选/零位数不消耗随机数**（不挪动
    之后的暴击/格挡/闪避序列）。依据：实现说明 §1 的 ①③④ 步与函数 docstring。
    """
    pool = [("1:3", 1), ("1:2", 0), ("1:5", 3), ("1:4", 2)]
    slot_of = dict(pool)
    rng = random.Random(11)
    got = pick_rest_random(pool, set(), rng, 2, exclude=("1:2",))
    assert len(got) == 2 and len(set(got)) == 2
    assert set(got) <= {"1:3", "1:4", "1:5"}
    assert got == sorted(got, key=lambda uid: (slot_of[uid], uid))       # 抽中的位按 (slot, uid) 排回
    assert pick_rest_random(pool, set(), rng, 9, exclude=("1:2",)) == ["1:3", "1:4", "1:5"]
    state = rng.getstate()
    assert pick_rest_random([], set(), rng, 3) == []
    assert pick_rest_random([("1:2", 0)], set(), rng, 2, exclude=("1:2",)) == []
    assert pick_rest_random([("1:2", 0)], set(), rng, 0) == []
    assert rng.getstate() == state        # 空候选 / 零位数：不消耗随机数


def test_pick_rest_random_respects_hidden_caliber():
    """[隐身] 口径沿用多目标分支：可见单位还有时后续位不退回选隐身；全员隐身才允许抽（t24 口径）。

    依据：rules/target._visible_or_all（2026-11-04 t24：开选前还有可见单位就不许退回选隐身）。
    """
    pool = [("1:2", 0), ("1:3", 1), ("1:4", 2)]
    rng = random.Random(5)
    got = pick_rest_random(pool, {"1:2"}, rng, 3, allow_hidden_fallback=False)
    assert set(got) == {"1:3", "1:4"}
    got = pick_rest_random(pool, {"1:2", "1:3", "1:4"}, rng, 2)
    assert len(got) == 2 and set(got) <= {"1:2", "1:3", "1:4"}


# ---------------------------------------------------------------- 四、[集中] 并段不变

def test_focus_merge_still_stacks_segments_on_the_holder():
    """**[集中] 并段不变**：随机尾部逐位改写落同一持有者 ⇒ 该 uid 占多个位置，段数 = 目标位数。

    锁什么：并段口径（不是「随机抽到持有者才算」）、段号连续、current_target_count = 目标位数；
    random 与 sequential 两档都必须成立（并段与尾巴怎么选无关）。
    依据：2026-11-07 第十二轮已定（逐位改写 + 并段），本轮 apply_focus 那段**一行未动**
    （实现说明 §1 表格与 §4、§7 的 C 读数）。
    """
    foes = enemy_units([(2, 0, {"hp": BIG}), (3, 1, {"hp": BIG}), (4, 2, {"hp": BIG}),
                        (5, 3, {"hp": BIG})])
    for rules in (None, SEQUENTIAL):
        for seed in range(3):
            engine = engine_of(foes, seed=seed, rules=rules)
            add(engine, "1:2", "集中·全体")
            natural, final = picked(engine, SKILL3, 3)
            assert final == ["1:2", "1:2", "1:2"], (rules, seed, natural)
            start = len(engine.log)
            engine.execute(engine.units[ATTACKER], "normal", dict(SKILL3))
            assert segments_of(engine, start) == [("1:2", 1), ("1:2", 2), ("1:2", 3)]
            assert engine.current_target_count == 3


def test_focus_scope_still_rewrites_each_position_independently():
    """**[集中·纵向] 逐位改写**：只有与持有者同纵列（slot // 3）的位被改写到持有者，其余照打。

    随机尾部的身份会换，但「在 scope 内 ⇒ 改写、scope 外 ⇒ 原样」这条不变：
    结果只可能落在 {持有者 1:2, scope 外的 1:5}，且 1:5 最多占 1 位（候选里只有它这一位在 scope 外）。
    依据：rules/target._redirect 的 scope 判定（本轮未改）；实现说明 §7 的 C 读数。
    """
    foes = enemy_units([(2, 0, {"hp": BIG}), (3, 1, {"hp": BIG}),
                        (4, 2, {"hp": BIG}), (5, 5, {"hp": BIG})])
    for seed in range(4):
        engine = engine_of(foes, seed=seed)
        add(engine, "1:2", "集中·纵向")
        natural, final = picked(engine, SKILL3, 3)
        assert final[0] == "1:2", (seed, natural, final)
        assert set(final) <= {"1:2", "1:5"}, (seed, natural, final)
        assert final.count("1:5") <= 1, (seed, natural, final)
        assert set(natural) <= {"1:2", "1:3", "1:4", "1:5"}


# ---------------------------------------------------------------- 五、重放不变量：targets 非 None 不进随机

def test_explicit_targets_never_enter_random_selection(monkeypatch):
    """**重放不变量**：显式传 targets（重放口径）时 pick_targets 与 _natural_targets 都不被调用。

    锁什么：auto_targeting=False 时整条随机路径（含 [广域打击] 补选）不进；同几何下给
    targets 的伤害结果**与 multi_target_tail 取值无关**（random / sequential 逐位相同）。
    依据：实现说明 §5（_execute 的 auto_targeting = targets is None）+ 门禁 53102/56494 零差异。
    """
    foes = enemy_units([(2, 0, {"hp": BIG}), (3, 1, {"hp": BIG}), (4, 2, {"hp": BIG}),
                        (5, 3, {"hp": BIG})])

    def run_with_targets(rules):
        calls = {"pick_targets": 0, "natural": 0}
        original, original_natural = Engine.pick_targets, Engine._natural_targets

        def spy(self, *args, **kwargs):
            calls["pick_targets"] += 1
            return original(self, *args, **kwargs)

        def spy_natural(self, *args, **kwargs):
            calls["natural"] += 1
            return original_natural(self, *args, **kwargs)

        engine = engine_of(foes, seed=3, rules=rules)
        add_wide(engine, 2)     # [广域打击] 的补选同样不该进
        monkeypatch.setattr(Engine, "pick_targets", spy)
        monkeypatch.setattr(Engine, "_natural_targets", spy_natural)
        try:
            start = len(engine.log)
            engine.execute(engine.units[ATTACKER], "normal", dict(SKILL2),
                           targets=["1:3", "1:5"],
                           judgments=[{"critical": False, "block": False}] * 2,
                           applied=[500, 500])
        finally:
            monkeypatch.setattr(Engine, "pick_targets", original)
            monkeypatch.setattr(Engine, "_natural_targets", original_natural)
        assert calls == {"pick_targets": 0, "natural": 0}, calls
        assert engine.current_targets == ["1:3", "1:5"]
        return segments_of(engine, start), engine.current_target_count

    random_run = run_with_targets(None)
    sequential_run = run_with_targets(dict(SEQUENTIAL))
    assert random_run == sequential_run, (random_run, sequential_run)   # 与开关取值无关


def test_auto_targeting_really_does_use_the_switch():
    """对照面：targets=None（独立模拟）时确实进随机路径 ⇒ 两档结果**会**不同（开关是活的）。

    先证明「开关活着」，上一条的「与开关无关」才有意义（否则可能只是两条路径都没走）。
    """
    foes = enemy_units(RANDOM_BOARD)
    random_run = picked(engine_of(foes, seed=0), SKILL3, 3)[1]
    sequential_run = picked(engine_of(foes, seed=0, rules=SEQUENTIAL), SKILL3, 3)[1]
    assert random_run[0] == sequential_run[0]        # 首位两档相同（= 对位）
    assert random_run != sequential_run              # 尾部两档不同（随机 vs 逐位补选）
    assert sequential_run == ["1:2", "1:5", "1:3"]   # HEAD 逐位补选的固定快照


# ---------------------------------------------------------------- 六、sequential 回退锁（与 HEAD 逐位相同）

def test_sequential_fallback_equals_head_reference_on_three_geometries():
    """**回退锁**：multi_target_tail="sequential" 时结果与测试里独立重演的 HEAD 循环逐位相同。

    依据：实现说明 §3.1 的代码层论证（第 0 轮 exclude 增量相同 ⇒ 「先算 first + 从 1 起循环」
    与 HEAD「从 0 起循环」逐位等价）；§3.2 实测 95 场 × 3 seed = 285/285 指纹相同。
    """
    cases = [
        (6, [(2, 0), (3, 1), (4, 2), (5, 3), (6, 4)], 3),
        (1, [(3, 7), (8, 5), (2, 4)], 2),
        (7, [(6, 0), (1, 1), (3, 3), (2, 6)], 2),
    ]
    for attacker_slot, pairs, count in cases:
        foes = [make_unit(1, fid, slot, hp=BIG) for fid, slot in pairs]
        skill = SKILL3 if count == 3 else SKILL2
        engine = engine_of(foes, attacker_slot=attacker_slot, seed=0, rules=SEQUENTIAL)
        natural, final = picked(engine, skill, count)
        expected = head_reference(engine, skill, count)
        assert natural == expected, (attacker_slot, natural, expected)
        assert final == natural


def test_sequential_fallback_reproduces_the_old_expected_values():
    """**旧值可回退**：第二十二轮按逐位顺序写死的 6 条期望，在 sequential 档下逐位成立。

    锁什么：「换默认口径」没有把旧实现删掉，一键回退就能拿回旧读数（这是「零差异回退」的证据）。
    依据：实现说明 §3.3（-p seq_patch 下 103 passed / 0 failed）与 §2 的开关用法。
    ①②③④⑤ 对应 test_target_focus_merge.py 的 5 条、⑥ 对应 test_alien_fix.py 的那条。
    """
    # ① 无 [集中] + [广域打击·1] ⇒ 段序 1:2,1:3,1:4
    foes = enemy_units([(2, 1, {"hp": BIG}), (3, 2, {"hp": BIG}), (4, 5, {"hp": BIG})])
    engine = engine_of(foes, seed=0, rules=SEQUENTIAL)
    add_wide(engine, 1)
    start = len(engine.log)
    engine.execute(engine.units[ATTACKER], "normal", dict(SKILL2))
    assert segments_of(engine, start) == [("1:2", 1), ("1:3", 1), ("1:4", 1)]
    assert engine.current_target_count == 3

    foes = enemy_units([(2, 0, {"hp": BIG}), (3, 1, {"hp": BIG}),
                        (4, 2, {"hp": BIG}), (5, 3, {"hp": BIG})])

    # ② [集中·全体] + exclude ⇒ natural 1:5,1:3 / final 1:2,1:2
    engine = engine_of(foes, seed=0, rules=SEQUENTIAL)
    add(engine, "1:2", "集中·全体")
    natural, final = picked(engine, SKILL2, 2, exclude=("1:2",))
    assert natural == ["1:5", "1:3"] and final == ["1:2", "1:2"], (natural, final)

    # ③ 通用两阶段回填自然目标 ⇒ natural 1:2,1:5 / final 1:2,1:2
    engine = engine_of(foes, seed=0, rules=SEQUENTIAL)
    add(engine, "1:2", "集中·全体")
    natural, final = picked(engine, SKILL2, 2)
    assert natural == ["1:2", "1:5"] and final == ["1:2", "1:2"], (natural, final)

    # ④ [集中·纵向] + [广域打击·2] ⇒ 段序 1:2,1:5,1:2,1:2
    engine = engine_of(foes, seed=0, rules=SEQUENTIAL)
    add(engine, "1:2", "集中·纵向")
    add_wide(engine, 2)
    start = len(engine.log)
    engine.execute(engine.units[ATTACKER], "normal", dict(SKILL2))
    assert segments_of(engine, start) == [("1:2", 1), ("1:5", 1), ("1:2", 2), ("1:2", 3)]

    # ⑤ [集中·横向] + exclude ⇒ natural 1:5,1:3 / final 1:2,1:3
    engine = engine_of(foes, seed=0, rules=SEQUENTIAL)
    add(engine, "1:2", "集中·横向")
    natural, final = picked(engine, SKILL2, 2, exclude=("1:2",))
    assert natural == ["1:5", "1:3"] and final == ["1:2", "1:3"], (natural, final)

    # ⑥ 「生命值最少」异灵超杀同型 ⇒ 三位按当前生命升序 800,900,1000
    foes = [make_unit(1, fid, slot, hp=hp) for fid, slot, hp in
            [(2, 0, 1000), (3, 1, 900), (4, 2, 800), (5, 3, 1200)]]
    engine = engine_of(foes, seed=0, rules=SEQUENTIAL)
    skill = {"id": 206856, "count": 3, "multiplier": 1.1, "target_rule": {"kind": "生命值最少"}}
    natural, final = picked(engine, skill, 3)
    assert [engine.units[uid].hp for uid in final] == [800, 900, 1000]


def test_multi_target_tail_default_is_random_and_rejects_unknown_values():
    """规则项口径：默认 random；非法取值在 merge_rules 就报 InputError（不许静默退回）。

    依据：实现说明 §2（开关写法与白名单）。
    """
    from aoqi_sim.model import InputError
    assert merge_rules({})["multi_target_tail"] == "random"
    assert merge_rules({"multi_target_tail": "sequential"})["multi_target_tail"] == "sequential"
    with pytest.raises(InputError):
        merge_rules({"multi_target_tail": "shuffle"})
