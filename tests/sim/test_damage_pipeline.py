"""声明式伤害管线：与旧 staged 分支逐位等价 + 管线的增删替/自定义新生代。

**第一组测试是「冻结参考实现」**：`_staged_reference` 是重构前 `hit.py` staged 分支的逐行副本，
不 import 生产代码里的阶段。管线、`hit_damage` 默认路径都必须与它逐位相同（伤害 + notes 文本），
重构若改了顺序、改了某步取整或漏了某个乘区，这里会立刻红。

**第二组测试管线的组合能力**：增/删/替阶段、不可变性、非法参数报错、`ctx.done` 早退。

**第三组测试自定义新世代管线**：通过 `hit_damage(..., pipeline=...)` 换算法（例如攻防差除法
减伤），并确认显式管线优先于 `core_rounding` 等规则项。
"""
import math
import random
from dataclasses import FrozenInstanceError

import pytest

from aoqi_sim.rules import DEFAULT_RULES, merge_rules
from aoqi_sim.rules.damage_pipeline import (
    DamageContext,
    DamagePipeline,
    DamageStage,
    LINGCHU_STAGED_PIPELINE,
)
from aoqi_sim.rules.hit import hit_damage

ZERO_DEFENSE_NOTE = "攻击不高于防御，核心取 1（精灵试用确认）"
STAGED_NOTE = "逐乘区向下取整"
BLOCK_NOTE = "格挡倍率 ×0.5（612 条样本实证）"


def _block_note(rules):
    """与生产侧同一口径：格挡倍率连同实际倍率一起写进说明（测试内副本，冻结参考实现用）。"""
    return "格挡倍率 ×%s（612 条样本实证）" % (rules or {}).get("block_factor", 0.5)


# ---------------------------------------------------------------- 冻结参考实现


def _staged_reference(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules, *,
                      hero_up=0.0, hero_down=0.0, zone_factor=1.0, zone_up=1.0, zone_down=1.0,
                      random_up=0.0, damage_taken_up=0.0, damage_down=0.0,
                      crit_bonus=0.0, restraint=1.0, vigour=1.0, restraint_restore=False,
                      late_up=1.0, late_down=1.0):
    """重构前 `hit.py` 的 staged 分支逐行副本（只做等价性对照，不参与生产）。"""
    notes = []
    if attack <= defense:
        base = 1.0
        notes.append(ZERO_DEFENSE_NOTE)
        notes.append(STAGED_NOTE)
        if critical:
            if rules.get("crit_bonus_mode", "add") == "mul":
                base *= rules.get("crit_factor", 2.0) * (1 + crit_bonus)
            else:
                base *= rules.get("crit_factor", 2.0) + crit_bonus
            if crit_bonus:
                notes.append("暴伤提升按乘算叠到暴击倍率（与已验证的加算不同）"
                             if rules.get("crit_bonus_mode", "add") == "mul"
                             else "暴伤提升按加算叠到暴击倍率")
        if block:
            base *= rules.get("block_factor", 0.5)
            notes.append(_block_note(rules))
        return int(math.floor(base)), notes

    base = attack - defense
    notes.append(STAGED_NOTE)

    def step(factor):
        return math.floor(base * factor)

    if restraint != 1:
        base = step(restraint)
        notes.append("属性克制 ×%s" % restraint)
        if restraint_restore:
            base = math.floor(base / restraint)
            notes.append("逆克制不减伤 ÷%s" % restraint)
    if vigour != 1:
        base = step(vigour)
        notes.append("超杀气势加成 ×%s" % vigour)
    if damage_up != 0:
        base = step(1 + damage_up)
    if zone_up != 1:
        base = step(zone_up)
        notes.append("来源增伤乘区 ×%.4f" % zone_up)
    if hero_up != 0:
        base = step(1 + hero_up)
        notes.append("英雄技伤害提升 ×%.4f（独立乘区）" % (1 + hero_up))
    if late_up != 1:
        base = step(late_up)
        notes.append("后置增伤乘区 ×%.4f" % late_up)
    if damage_down != 0:
        base = step(1 - damage_down)
        notes.append("伤害降低 ×%.4f" % (1 - damage_down))
    if multiplier != 1:
        base = step(multiplier)
    if damage_taken_down != 0:
        base = step(1 - damage_taken_down)
    if zone_down != 1:
        base = step(zone_down)
        notes.append("来源减伤乘区 ×%.4f" % zone_down)
    if hero_down != 0:
        base = step(1 - hero_down)
        notes.append("英雄技受伤减少 ×%.4f（独立乘区）" % (1 - hero_down))
    if late_down != 1:
        base = step(late_down)
        notes.append("后置减伤乘区 ×%.4f" % late_down)
    if damage_taken_up != 0:
        base = step(1 + damage_taken_up)
        notes.append("受伤提升 ×%.4f" % (1 + damage_taken_up))
    if random_up != 0:
        base = step(1 + random_up)
        notes.append("随机增伤 ×%.4f" % (1 + random_up))
    if critical:
        if rules.get("crit_bonus_mode", "add") == "mul":
            crit_factor = rules.get("crit_factor", 2.0) * (1 + crit_bonus)
        else:
            crit_factor = rules.get("crit_factor", 2.0) + crit_bonus
        base = step(crit_factor)
        if crit_bonus:
            notes.append("暴伤提升按乘算叠到暴击倍率（与已验证的加算不同）"
                         if rules.get("crit_bonus_mode", "add") == "mul"
                         else "暴伤提升按加算叠到暴击倍率")
    if block:
        block_factor = rules.get("block_factor", 0.5)
        base = step(block_factor)
        notes.append(_block_note(rules))
    return int(base), notes


def _both(case):
    """返回 (管线结果, hit_damage 结果)；两者都必须等于冻结参考实现。"""
    args, kwargs, rules = case["args"], case["kwargs"], case.get("rules", DEFAULT_RULES)
    expected = _staged_reference(*args, rules, **kwargs)
    ctx = DamageContext(*args, rules, **kwargs)
    return expected, LINGCHU_STAGED_PIPELINE.run(ctx), hit_damage(*args, rules, **kwargs)


# 覆盖：攻防差/攻防同值/低攻保底、克制/逆克制、气势、伤害提升与降低、来源乘区、英雄技、后置乘区、
# 倍率、受伤降低/提升、随机增伤、暴击（加算/乘算暴伤）、格挡、以及低攻保底分支里的暴击/格挡。
CASES = [
    {"args": (600, 100, 1.0, 0.0, 0.0, False, False), "kwargs": {}},
    {"args": (600, 100, 1.0, 0.0, 0.0, True, True), "kwargs": {}},
    {"args": (100, 100, 1.0, 0.0, 0.0, False, False), "kwargs": {}},
    {"args": (100, 600, 1.0, 0.0, 0.0, False, False), "kwargs": {}},
    {"args": (100, 600, 3.33, 0.0, 0.0, True, False), "kwargs": {}},
    {"args": (100, 600, 4.0, 0.0, 0.0, False, True), "kwargs": {}},
    {"args": (100, 600, 4.0, 0.0, 0.0, True, True), "kwargs": {}},
    # 低攻保底分支会忽略克制/气势/增伤等乘区（旧口径如此，锁定）
    {"args": (100, 600, 4.0, 0.4, 0.3, False, False),
     "kwargs": {"restraint": 1.5, "vigour": 1.3, "hero_up": 0.25, "zone_up": 1.05,
                "late_up": 1.2, "damage_down": 0.3, "random_up": 0.12}},
    {"args": (601, 100, 1.0, 0.001, 0.0, False, False), "kwargs": {"restraint": 1.5}},
    {"args": (1103, 100, 1.0, 0.0, 0.0, False, False), "kwargs": {"restraint": 1.5, "vigour": 1.3}},
    # 逆克制不减伤：diff 1001、克制 0.8 → 800 再除以 0.8 回到 1000，下一步增伤才能看出差别
    {"args": (1001, 100, 1.0, 0.001, 0.0, False, False),
     "kwargs": {"restraint": 0.8, "restraint_restore": True}},
    {"args": (1001, 100, 1.0, 0.001, 0.0, False, False), "kwargs": {"restraint": 0.8}},
    {"args": (945640, 200000, 4, 0.4, 0.0, False, False), "kwargs": {"zone_up": 1.05}},
    {"args": (945640, 200000, 4, 0.4, 0.0, True, False), "kwargs": {"zone_up": 1.05}},
    {"args": (1055425, 100000, 8, 0.0, 0.0, True, False),
     "kwargs": {"vigour": 1.3, "zone_up": 1.05, "crit_bonus": 1.32}},
    {"args": (939852, 100000, 3, 0.4, 0.0, True, False),
     "kwargs": {"zone_up": 1.05, "damage_taken_up": 0.8}},
    {"args": (945640, 150000, 4, 0.4, 0.0, True, False),
     "kwargs": {"zone_up": 1.05, "hero_down": 0.2, "vigour": 1.3}},
    {"args": (995640, 100000, 4, 0.4, 0.0, False, False),
     "kwargs": {"zone_up": 1.05, "hero_up": 0.25, "vigour": 1.3}},
    {"args": (1000, 0, 2, 0.4, 0.0, False, False),
     "kwargs": {"zone_up": 1.05, "random_up": 0.1, "hero_up": 0.1}},
    {"args": (582307, 100000, 2, 0.0, 0.2, False, True), "kwargs": {"zone_down": 0.95}},
    {"args": (1000, 400, 2, 0.1, 0.3, True, True),
     "kwargs": {"zone_up": 1.1, "zone_down": 0.9, "hero_up": 0.2, "hero_down": 0.1,
                "late_up": 1.15, "late_down": 0.85, "damage_down": 0.25,
                "damage_taken_up": 0.4, "random_up": 0.12, "vigour": 1.3,
                "restraint": 1.5, "crit_bonus": 1.5}},
    # 自定义规则：暴击乘算 + 不同暴击/格挡倍率
    {"args": (1000, 100, 1.5, 0.2, 0.1, True, True),
     "kwargs": {"crit_bonus": 0.5},
     "rules": merge_rules({"crit_bonus_mode": "mul", "crit_factor": 3.0, "block_factor": 0.25})},
    {"args": (50, 60, 2.0, 0.3, 0.2, True, True),
     "kwargs": {"crit_bonus": 0.5},
     "rules": merge_rules({"crit_bonus_mode": "mul", "crit_factor": 3.0, "block_factor": 0.25})},
]


@pytest.mark.parametrize("case", CASES, ids=list(range(len(CASES))))
def test_pipeline_and_hit_damage_match_frozen_reference(case):
    expected, piped, via_hit = _both(case)
    assert piped == expected
    assert via_hit == expected
    assert isinstance(piped[0], int)


def test_random_matrix_matches_frozen_reference():
    """200 组随机参数逐位对照（覆盖到规则项、暴击/格挡、乘区组合的各种交叉）。"""
    rnd = random.Random(20261125)
    rules = merge_rules({})
    for _ in range(200):
        kwargs = {
            "hero_up": rnd.choice([0.0, 0.25, 0.4]),
            "hero_down": rnd.choice([0.0, 0.2]),
            "zone_up": rnd.choice([1.0, 1.05, 0.9]),
            "zone_down": rnd.choice([1.0, 0.95, 1.1]),
            "random_up": rnd.choice([0.0, 0.12, -0.2]),
            "damage_taken_up": rnd.choice([0.0, 0.8, 0.3]),
            "damage_down": rnd.choice([0.0, 0.3]),
            "crit_bonus": rnd.choice([0.0, 1.32]),
            "restraint": rnd.choice([1.0, 1.5, 0.8, 1.2]),
            "vigour": rnd.choice([1.0, 1.3, 0.7]),
            "restraint_restore": rnd.choice([False, True]),
            "late_up": rnd.choice([1.0, 1.2]),
            "late_down": rnd.choice([1.0, 0.9]),
        }
        args = (rnd.choice([0, 100, 600, 995640]), rnd.choice([0, 100, 600, 100000]),
                rnd.choice([1.0, 2, 3.0, 4]), rnd.choice([0.0, 0.1, 0.4]),
                rnd.choice([0.0, 0.2, 0.3]), rnd.choice([True, False]),
                rnd.choice([True, False]))
        expected = _staged_reference(*args, rules, **kwargs)
        assert LINGCHU_STAGED_PIPELINE.run(DamageContext(*args, rules, **kwargs)) == expected
        assert hit_damage(*args, rules, **kwargs) == expected


# ---------------------------------------------------------------- 已知绝对数值


def test_known_staged_values_are_locked():
    assert hit_damage(600, 100, 1.0, 0, 0, True, True, DEFAULT_RULES) == (
        500, [STAGED_NOTE, BLOCK_NOTE])
    assert hit_damage(100, 600, 1.0, 0, 0, False, False, DEFAULT_RULES) == (
        1, [ZERO_DEFENSE_NOTE, STAGED_NOTE])
    assert hit_damage(100, 600, 3.33, 0, 0, True, False, DEFAULT_RULES) == (
        2, [ZERO_DEFENSE_NOTE, STAGED_NOTE])
    assert hit_damage(601, 100, 1.0, 0.001, 0, False, False, DEFAULT_RULES,
                      restraint=1.5) == (751, [STAGED_NOTE, "属性克制 ×1.5"])
    assert hit_damage(1103, 100, 1.0, 0, 0, False, False, DEFAULT_RULES,
                      restraint=1.5, vigour=1.3) == (
        1955, [STAGED_NOTE, "属性克制 ×1.5", "超杀气势加成 ×1.3"])
    assert hit_damage(1000, 0, 2, 0.4, 0, False, False, merge_rules({}),
                      zone_up=1.05, random_up=0.1, hero_up=0.1)[0] == 3557
    assert hit_damage(995640, 100000, 4, 0.4, 0, False, False, merge_rules({}),
                      zone_up=1.05, hero_up=0.25)[0] == 6582948
    assert hit_damage(953947, 100000, 2, 0, 0, False, False, merge_rules({}),
                      hero_up=0.25, vigour=1.3)[0] == 2775326


def test_all_notes_text_is_locked():
    kwargs = {"hero_up": 0.25, "hero_down": 0.2, "zone_up": 1.05, "zone_down": 0.95,
              "random_up": 0.1, "damage_taken_up": 0.3, "damage_down": 0.4,
              "crit_bonus": 1.5, "restraint": 1.5, "vigour": 1.3,
              "late_up": 1.2, "late_down": 0.9}
    value, notes = hit_damage(1000, 100, 2, 0.1, 0.2, True, True, merge_rules({}), **kwargs)
    assert notes == [
        STAGED_NOTE,
        "属性克制 ×1.5",
        "超杀气势加成 ×1.3",
        "来源增伤乘区 ×1.0500",
        "英雄技伤害提升 ×1.2500（独立乘区）",
        "后置增伤乘区 ×1.2000",
        "伤害降低 ×0.6000",
        "来源减伤乘区 ×0.9500",
        "英雄技受伤减少 ×0.8000（独立乘区）",
        "后置减伤乘区 ×0.9000",
        "受伤提升 ×1.3000",
        "随机增伤 ×1.1000",
        "暴伤提升按加算叠到暴击倍率",
        BLOCK_NOTE,
    ]
    assert value == _staged_reference(1000, 100, 2, 0.1, 0.2, True, True,
                                      merge_rules({}), **kwargs)[0]


def test_legacy_final_branch_is_unchanged():
    # final 模式走原来的整体公式与末尾取整（旧算法对照）。
    assert hit_damage(649534, 405794, 1.0, 0.25, 0.2, False, False,
                      merge_rules({"core_rounding": "final"})) == (255927, [])
    value, notes = hit_damage(1000, 400, 2, 0.1, 0.2, False, False,
                              merge_rules({"core_rounding": "final"}),
                              zone_factor=0.95, random_up=0.12)
    assert value == 1149
    assert notes == ["来源乘区 ×0.9500"]
    # staged 请求但旧选项让 staged 不成立：退回末尾取整并带说明（零漂移）
    value, notes = hit_damage(1000, 400, 2, 0, 0.30, False, False,
                              {"source_zones": "add"}, zone_factor=0.95)
    assert value == 840
    assert "旧选项退回末尾取整" in notes


# ---------------------------------------------------------------- 管线组合


def test_stage_names_lock():
    assert LINGCHU_STAGED_PIPELINE.stage_names() == (
        "core", "restraint", "vigour", "damage_up", "zone_up", "hero_up", "late_up",
        "damage_down", "multiplier", "damage_taken_down", "zone_down", "hero_down",
        "late_down", "damage_taken_up", "random_up", "critical", "block",
    )
    assert len(LINGCHU_STAGED_PIPELINE.stages) == 17


def test_pipeline_is_immutable():
    with pytest.raises(FrozenInstanceError):
        LINGCHU_STAGED_PIPELINE.name = "改名"
    with pytest.raises(FrozenInstanceError):
        LINGCHU_STAGED_PIPELINE.stages = ()
    stage = LINGCHU_STAGED_PIPELINE.stages[0]
    with pytest.raises(FrozenInstanceError):
        stage.name = "改名"


def test_with_stage_append_and_insert_and_immutable():
    base = LINGCHU_STAGED_PIPELINE
    original = base.stage_names()

    appended = base.with_stage(DamageStage("observe", lambda ctx: None))
    assert appended.stage_names() == original + ("observe",)
    assert base.stage_names() == original           # 原实例不变

    before = base.with_stage(DamageStage("pre_core", lambda ctx: None), before="core")
    assert before.stage_names()[:2] == ("pre_core", "core")

    after = base.with_stage(DamageStage("post_core", lambda ctx: None), after="core")
    assert after.stage_names()[:2] == ("core", "post_core")
    assert base.stage_names() == original


def test_with_stage_rejects_bad_arguments():
    base = LINGCHU_STAGED_PIPELINE
    extra = DamageStage("x", lambda ctx: None)
    with pytest.raises(ValueError, match="只能指定一个"):
        base.with_stage(extra, before="core", after="core")
    with pytest.raises(ValueError, match="阶段不存在"):
        base.with_stage(extra, before="不存在")
    with pytest.raises(ValueError, match="阶段不存在"):
        base.with_stage(extra, after="不存在")
    with pytest.raises(ValueError, match="阶段名已存在"):
        base.with_stage(DamageStage("core", lambda ctx: None))
    with pytest.raises(TypeError):
        base.with_stage(lambda ctx: None)


def test_replace_stage_keeps_position_and_changes_behaviour():
    def quarter(ctx):
        ctx.base = ctx.step(0.25)
        ctx.notes.append("自定义格挡 ÷4")

    replaced = LINGCHU_STAGED_PIPELINE.replace_stage("block", quarter)
    assert replaced.stage_names() == LINGCHU_STAGED_PIPELINE.stage_names()
    value, notes = replaced.run(DamageContext(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES))
    assert value == math.floor(500 * 0.25) == 125
    assert notes[-1] == "自定义格挡 ÷4"
    # 原管线不受影响
    assert LINGCHU_STAGED_PIPELINE.run(
        DamageContext(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES)) == (
            250, [STAGED_NOTE, BLOCK_NOTE])
    # DamageStage 与 callable 两种写法等价
    assert replaced.run(DamageContext(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES)) == \
        replaced.replace_stage("block", DamageStage("block", quarter)).run(
            DamageContext(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES))


def test_replace_and_without_stage_reject_unknown_and_bad_fn():
    with pytest.raises(ValueError, match="阶段不存在"):
        LINGCHU_STAGED_PIPELINE.replace_stage("不存在", lambda ctx: None)
    with pytest.raises(TypeError):
        LINGCHU_STAGED_PIPELINE.replace_stage("block", 123)
    with pytest.raises(ValueError, match="阶段不存在"):
        LINGCHU_STAGED_PIPELINE.without_stage("不存在")


def test_without_stage_disables_step_and_note():
    trimmed = LINGCHU_STAGED_PIPELINE.without_stage("block")
    assert "block" not in trimmed.stage_names()
    assert trimmed.run(DamageContext(600, 100, 1.0, 0, 0, False, True, DEFAULT_RULES)) == (
        500, [STAGED_NOTE])


def test_run_short_circuits_on_done_and_returns_copies():
    calls = []

    def first(ctx):
        calls.append("first")
        ctx.base = 7
        ctx.notes.append("第一段")
        ctx.done = True

    def second(ctx):
        calls.append("second")

    pipeline = DamagePipeline("早退", (DamageStage("first", first), DamageStage("second", second)))
    value, notes = pipeline.run(DamageContext(1, 1, 1, 0, 0, False, False, DEFAULT_RULES))
    assert (value, notes) == (7, ["第一段"])
    assert calls == ["first"]
    notes.append("外部改动")
    assert pipeline.run(DamageContext(1, 1, 1, 0, 0, False, False, DEFAULT_RULES))[1] == ["第一段"]


def test_empty_pipeline_returns_zero():
    assert DamagePipeline("空").run(DamageContext(100, 1, 1, 0, 0, False, False, DEFAULT_RULES)) == (0, [])


def test_constructor_and_stage_validation():
    with pytest.raises(ValueError, match="阶段名重复"):
        DamagePipeline("重复", (DamageStage("a", lambda ctx: None), DamageStage("a", lambda ctx: None)))
    with pytest.raises(TypeError):
        DamagePipeline("坏阶段", (lambda ctx: None,))
    with pytest.raises(ValueError, match="非空字符串"):
        DamageStage("", lambda ctx: None)
    with pytest.raises(TypeError):
        DamageStage("a", "not callable")
    with pytest.raises(ValueError, match="非空字符串"):
        DamagePipeline("", ())


def test_context_step_floors_each_step():
    ctx = DamageContext(1, 0, 1, 0, 0, False, False, DEFAULT_RULES, base=505)
    assert ctx.step(0.9) == 454
    assert ctx.step(0.9) == 408
    # 与「先乘完再取整」不同：math.floor(505 * 0.81) == 409
    assert math.floor(505 * 0.81) == 409


# ---------------------------------------------------------------- 自定义管线


def _division_pipeline():
    def core(ctx):
        ctx.base = math.floor((ctx.attack - ctx.defense) / 2)
        ctx.notes.append("新世代：攻防差除 2 向下取整")

    def reduction(ctx):
        if ctx.damage_taken_down:
            ctx.base = math.floor(ctx.base * (1 - ctx.damage_taken_down))
            ctx.notes.append("新世代：受伤降低 ÷%.2f" % (1 - ctx.damage_taken_down))

    return DamagePipeline("新世代除法", (DamageStage("core", core), DamageStage("reduction", reduction)))


def test_custom_pipeline_via_hit_damage():
    pipeline = _division_pipeline()
    args = (1001, 100, 1.0, 0.0, 0.3, False, False)
    assert hit_damage(*args, DEFAULT_RULES, pipeline=pipeline) == (
        math.floor(math.floor(901 / 2) * 0.7), ["新世代：攻防差除 2 向下取整",
                                                 "新世代：受伤降低 ÷0.70"])
    # 显式管线优先于 core_rounding=final（旧算法整体公式不再生效）
    assert hit_damage(*args, merge_rules({"core_rounding": "final"}), pipeline=pipeline)[0] == 315
    # 默认路径仍是灵初管线
    assert hit_damage(*args, DEFAULT_RULES) == _staged_reference(*args, DEFAULT_RULES)


def test_custom_pipeline_custom_rounding():
    def ceil_stage(ctx):
        ctx.base = math.ceil((ctx.attack - ctx.defense) * ctx.multiplier / 3)
        ctx.notes.append("自定义向上取整")

    pipeline = DamagePipeline("向上取整", (DamageStage("ceil", ceil_stage),))
    # (1001 − 100) / 3 = 300.33… → 向上取整 301（不是默认的逐乘区向下取整）
    assert hit_damage(1001, 100, 1.0, 0, 0, False, False, DEFAULT_RULES,
                      pipeline=pipeline) == (301, ["自定义向上取整"])


def test_custom_pipeline_done_early_exit_through_hit_damage():
    calls = []

    def core(ctx):
        calls.append("core")
        ctx.base = math.floor(ctx.attack / 10)
        ctx.notes.append("核心 ÷10")

    def stop(ctx):
        calls.append("stop")
        if ctx.block:
            ctx.base = 1
            ctx.notes.append("格挡直接归 1")
            ctx.done = True

    def never(ctx):
        calls.append("never")
        ctx.base = 99999

    pipeline = DamagePipeline("早退", (DamageStage("core", core), DamageStage("stop", stop),
                                       DamageStage("never", never)))
    value, notes = hit_damage(1000, 0, 1, 0, 0, False, True, DEFAULT_RULES, pipeline=pipeline)
    assert (value, notes) == (1, ["核心 ÷10", "格挡直接归 1"])
    assert calls == ["core", "stop"]


def test_custom_pipeline_receives_all_context_inputs():
    seen = {}

    def probe(ctx):
        seen.update(critical=ctx.critical, block=ctx.block, vigour=ctx.vigour,
                    hero_up=ctx.hero_up, extra=dict(ctx.extra))
        ctx.base = 42
        ctx.extra["probe"] = True

    pipeline = DamagePipeline("探针", (DamageStage("probe", probe),))
    ctx = DamageContext(1, 1, 1, 0, 0, True, False, DEFAULT_RULES, vigour=1.3,
                        hero_up=0.25, extra={"tag": "x"})
    assert pipeline.run(ctx) == (42, [])
    assert seen == {"critical": True, "block": False, "vigour": 1.3, "hero_up": 0.25,
                    "extra": {"tag": "x"}}
    assert ctx.extra == {"tag": "x", "probe": True}
