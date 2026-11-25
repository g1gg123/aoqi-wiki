# -*- coding: utf-8 -*-
"""时代包微内核（Track B）的契约测试。

覆盖六块：
1. ``EraPack`` 注册表（注册/重复/replace/unregister/get_era/list_eras/default_era_id/多时代隔离）；
2. ``ResourceSpec`` 的初值、stat_scale 缩放、上下限裁剪与 clamp；
3. 引擎的通用资源接口（unit_resource / team_resource 系列）与 ``reset_on`` 自动重置；
4. ``EraSubsystem`` 全生命周期钩子顺序与 ``on_check_end`` 特殊胜负；
5. 三层规则合并（DEFAULT_RULES → era.default_rules → scene.rules）与伤害管线透传；
6. ``normalize_input`` 的 era 透传/缺省兼容，以及 ``lingchu`` 零回归与 ``template_next`` 端到端。

全部使用合成数据，不依赖官方资源；自定义时代包一律在 fixture 里清理，不污染全局注册表。
"""
import json
import types

import pytest

from aoqi_sim import engine as engine_mod
from aoqi_sim.engine import Engine
from aoqi_sim.era import (EraPack, EraSubsystem, ResourceSpec, default_era_id, get_era, list_eras,
                          register_era, unregister_era)
from aoqi_sim.eras import LINGCHU_ERA
from aoqi_sim.eras import template_next as next_era
from aoqi_sim.model import InputError, normalize_input
from tests.sim.simbuild import make_input, make_unit

BUILTIN = "lingchu"


@pytest.fixture(autouse=True)
def _clean_custom_eras():
    """每个用例结束后卸载非内置时代包，避免注册表在用例之间串味。"""
    yield
    for era_id in list_eras():
        if era_id != BUILTIN:
            unregister_era(era_id)


def battle_input(era_id=None, *, units=None, **scene):
    """最小对局输入；era_id 不给时**不写** "era" 键（走缺省 "lingchu"）。"""
    units = units or [make_unit(0, 1, 0), make_unit(1, 2, 0)]
    data = make_input(units, **scene)
    if era_id is not None:
        data["era"] = era_id
    return data


def run_battle(data, **kwargs):
    engine = Engine(data, {}, **kwargs)
    return engine, engine.run()


def log_json(result):
    return json.dumps(result["log"], ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------- 注册表

def test_default_era_id_is_lingchu():
    assert default_era_id() == BUILTIN


def test_builtin_lingchu_registered_lazily():
    assert BUILTIN in list_eras()
    assert get_era(BUILTIN) is LINGCHU_ERA
    # 内置包只在查表/列举时惰性导入，且示例模板**不**自动注册
    assert next_era.EXAMPLE_NEXT_ERA_ID not in list_eras()


def test_register_and_unregister_roundtrip():
    pack = EraPack(id="t_roundtrip", name="往返测试")
    assert register_era(pack) is pack
    assert get_era("t_roundtrip") is pack
    assert unregister_era("t_roundtrip") is pack
    assert unregister_era("t_roundtrip") is None          # 再删一次返回 None
    with pytest.raises(KeyError):
        get_era("t_roundtrip")


def test_register_duplicate_raises_unless_replace():
    first = EraPack(id="t_dup", name="第一版")
    second = EraPack(id="t_dup", name="第二版")
    register_era(first)
    with pytest.raises(ValueError):
        register_era(second)
    assert register_era(second, replace=True) is second
    assert get_era("t_dup") is second


def test_register_rejects_empty_id_and_wrong_type():
    with pytest.raises(ValueError):
        register_era(EraPack(id="", name="空 ID"))
    with pytest.raises(TypeError):
        register_era({"id": "dict-not-pack"})


def test_get_unknown_era_raises_keyerror():
    with pytest.raises(KeyError):
        get_era("no_such_era")


def test_list_eras_sorted_and_isolated():
    register_era(EraPack(id="t_b", name="B"))
    register_era(EraPack(id="t_a", name="A"))
    eras = list_eras()
    assert eras == sorted(eras)
    assert {"t_a", "t_b"} <= set(eras)


def test_get_resource_spec_by_name_and_scope():
    unit_spec = ResourceSpec("星能", scope="unit")
    team_spec = ResourceSpec("领域值", scope="team")
    pack = EraPack(id="t_spec", name="资源查找", resource_specs=(unit_spec, team_spec))
    assert pack.get_resource_spec("星能") is unit_spec
    assert pack.get_resource_spec("星能", scope="team") is None
    assert pack.get_resource_spec("领域值", scope="team") is team_spec
    assert pack.get_resource_spec("不存在") is None
    assert pack.unit_resource_specs() == (unit_spec,)
    assert pack.team_resource_specs() == (team_spec,)


# ------------------------------------------------------------- ResourceSpec

def test_resource_spec_defaults_and_clamp():
    spec = ResourceSpec("星能", initial=2.0, max_value=5.0)
    assert spec.scope == "unit"
    assert spec.compute_initial() == 2.0
    assert spec.compute_initial() == 2.0
    assert spec.clamp(-3) == 0.0                # 默认 min_value=0
    assert spec.clamp(9) == 5.0
    assert spec.clamp(3) == 3.0
    open_spec = ResourceSpec("无上限", initial=1.0, min_value=None, max_value=None)
    assert open_spec.clamp(-100) == -100.0


def test_resource_spec_rejects_bad_scope_and_reset():
    with pytest.raises(ValueError):
        ResourceSpec("坏作用域", scope="global")
    with pytest.raises(ValueError):
        ResourceSpec("坏时机", reset_on="battle_start")
    with pytest.raises(ValueError):
        ResourceSpec("坏缩放", stat_scale=("超物攻", 0.1))
    with pytest.raises(ValueError):
        ResourceSpec("坏取整", stat_scale=("超物攻", 0.1, "trunc"))
    with pytest.raises(ValueError):
        ResourceSpec("坏区间", min_value=5.0, max_value=1.0)


@pytest.mark.parametrize("rounding,expected", [
    ("floor", 123.0),
    ("ceil", 124.0),
    ("round", 123.0),
    ("none", 123.4),
])
def test_resource_spec_stat_scale_is_additive_and_rounded(rounding, expected):
    """stat_scale 是「在 initial 之上再叠加缩放量」（叠加语义，见 ResourceSpec 文档）。"""
    unit = types.SimpleNamespace(panel={"超物攻": 1234.0})
    spec = ResourceSpec("星能", initial=1.0, min_value=None, max_value=None,
                        stat_scale=("超物攻", 0.1, rounding))
    assert spec.compute_initial(unit) == pytest.approx(expected + 1.0)


def test_resource_spec_stat_scale_reads_unit_stat_first():
    """带 ``stat`` 方法时优先读它（含战斗中修正），面板是退路。"""
    class FakeUnit(object):
        panel = {"超物攻": 100.0}

        def stat(self, key):
            return 500.0 if key == "超物攻" else None

    spec = ResourceSpec("星能", initial=0.0, max_value=None,
                        stat_scale=("超物攻", 0.2, "floor"))
    assert spec.compute_initial(FakeUnit()) == 100.0


def test_resource_spec_stat_scale_without_unit_is_initial_only():
    spec = ResourceSpec("星能", initial=3.0, stat_scale=("超物攻", 0.5, "floor"))
    assert spec.compute_initial() == 3.0
    assert spec.compute_initial(types.SimpleNamespace(panel={})) == 3.0


# ------------------------------------------------------- 引擎资源接口

class ResourceSubsystem(EraSubsystem):
    """在出手前给行动者充能，用来验证资源接口与 reset_on。"""

    name = "resource_probe"

    def __init__(self):
        self.seen = []

    def on_action_before(self, engine, actor_uid, ctx):
        self.seen.append((actor_uid, engine.unit_resource(actor_uid, "星能", 0.0)))
        engine.add_unit_resource(actor_uid, "星能", 9.0, reason="探针充能")


def test_stat_scale_initial_on_real_engine():
    """stat_scale 必须在 Engine 构造期就能算初值（复核 P0 回归）。

    根因：UnitState.stat() → status_mods() 会读 Engine.statuses，而 self.statuses 原先在
    单位循环**之后**才创建 ⇒ 任何带 stat_scale 的时代包都在 Engine(...) 构造期
    抛 AttributeError: 'Engine' object has no attribute 'statuses'。现已把状态簿提前到建单位之前。
    """
    register_era(EraPack(id="t_scale", name="缩放资源",
                         resource_specs=(ResourceSpec("星能", initial=1.0, min_value=0.0,
                                                      max_value=50.0,
                                                      stat_scale=("超物攻", 0.001, "floor")),)))
    units = [make_unit(0, 1, 0, pa=1234), make_unit(1, 2, 0)]

    engine = Engine(battle_input("t_scale", units=units), {})      # 构造期不崩溃
    # 1（initial）+ floor(1234 × 0.001) = 1 → 2
    assert engine.unit_resource("0:1", "星能") == 2.0
    engine.begin()                                                # 开战按最终属性重算一次
    assert engine.unit_resource("0:1", "星能") == 2.0
    assert [e for e in engine.log if e.get("type") == "时代资源"
            and e.get("resource") == "星能"]

    # 完整跑一场也不崩
    engine2 = Engine(battle_input("t_scale", units=units, max_rounds=1), {})
    result = engine2.run()
    assert result["rounds"] == 1
    assert engine2.unit_resource("0:1", "星能") == 2.0


def test_engine_resource_api_unit_and_team():
    sub = ResourceSubsystem()
    pack = EraPack(id="t_resource", name="资源接口",
                   resource_specs=(ResourceSpec("星能", scope="unit", initial=2.0, max_value=5.0),
                                   ResourceSpec("领域值", scope="team", initial=0.0, max_value=10.0)),
                   subsystems=(sub,))
    register_era(pack)
    engine = Engine(battle_input("t_resource"), {})
    engine.begin()                                   # 开战初始化资源（不跑完整场）
    assert engine.unit_resource("0:1", "星能") == 2.0
    assert engine.unit_resource("0:1", "不存在", 7.0) == 7.0
    assert engine.team_resource(0, "领域值") == 0.0
    assert engine.team_resource(0, "不存在", -1.0) == -1.0

    # 裁剪：上限 5
    assert engine.add_unit_resource("0:1", "星能", 99.0, reason="测试") == 5.0
    assert engine.unit_resource("0:1", "星能") == 5.0
    # 下限 0
    assert engine.set_unit_resource("0:1", "星能", -3.0, reason="测试") == 0.0
    # 阵营资源
    assert engine.add_team_resource(0, "领域值", 4.0, reason="测试") == 4.0
    assert engine.set_team_resource(0, "领域值", 99.0, reason="测试") == 10.0
    assert engine.team_resource(0, "领域值") == 10.0

    # 事件：每次变更一条「时代资源」
    events = [e for e in engine.log if e.get("type") == "时代资源"]
    assert events and all(e["resource"] in ("星能", "领域值") for e in events)
    assert [e for e in events if e.get("source") == "测试"]


def test_reset_on_round_begin_clears_resource():
    class ChargeSubsystem(EraSubsystem):
        def on_action_before(self, engine, actor_uid, ctx):
            engine.add_unit_resource(actor_uid, "回合蓄力", 1.0, reason="测试充能")

    pack = EraPack(id="t_reset", name="重置",
                   resource_specs=(ResourceSpec("回合蓄力", scope="unit", initial=0.0,
                                                min_value=0.0, max_value=3.0,
                                                reset_on="round_begin"),),
                   subsystems=(ChargeSubsystem(),))
    register_era(pack)
    units = [make_unit(0, 1, 0, hp=10 ** 7), make_unit(1, 2, 0, hp=10 ** 7)]
    engine, result = run_battle(battle_input("t_reset", units=units, max_rounds=2))
    resets = [e for e in result["log"]
              if e.get("type") == "时代资源" and e.get("source") == "重置"
              and e.get("resource") == "回合蓄力"]
    # 第 2 个大回合开始时清零（第 1 个回合前本来就是初值，不产生变化事件）
    assert resets, "第 2 个大回合应当把充过的「回合蓄力」清零"
    assert all(e["scope"] == "unit" and e["resource"] == "回合蓄力" for e in resets)
    assert any(e["before"] == 1.0 and e["after"] == 0.0 for e in resets), resets
    assert engine.unit_resource("0:1", "回合蓄力") in (0.0, 1.0)   # 末尾可能是本大回合又充过


def test_empty_resource_specs_produce_no_events():
    """灵初 resource_specs 为空 ⇒ 战斗日志里不会出现任何「时代资源」事件。"""
    engine, result = run_battle(battle_input())
    assert not [e for e in result["log"] if e.get("type") == "时代资源"]


# --------------------------------------------------------- 生命周期钩子

class RecordingSubsystem(EraSubsystem):
    name = "recorder"

    def __init__(self):
        self.calls = []

    def on_init(self, engine):
        self.calls.append(("on_init",))

    def on_battle_start(self, engine):
        self.calls.append(("on_battle_start",))

    def on_round_begin(self, engine, round_no):
        self.calls.append(("on_round_begin", round_no))

    def on_round_end(self, engine, round_no):
        self.calls.append(("on_round_end", round_no))

    def on_turn_begin(self, engine, team, turn_no):
        self.calls.append(("on_turn_begin", team, turn_no))

    def on_turn_end(self, engine, team, turn_no):
        self.calls.append(("on_turn_end", team, turn_no))

    def on_action_before(self, engine, actor_uid, ctx):
        self.calls.append(("on_action_before", actor_uid, ctx.get("kind")))

    def on_action_after(self, engine, actor_uid, ctx):
        self.calls.append(("on_action_after", actor_uid, ctx.get("kind")))

    def on_unit_death(self, engine, uid, killer_uid):
        self.calls.append(("on_unit_death", uid, killer_uid))

    def names(self):
        return [call[0] for call in self.calls]


def test_lifecycle_hook_order():
    """钩子全生命周期。

    两个口径说明：
    - ``on_unit_death`` 发生在出手结算**内部**（击杀那一刻的 _apply_damage 里），所以在序列上
      位于 on_action_before 与 on_action_after 之间 —— 这是正确的因果顺序，而不是规格里线性列举的顺序；
    - 引擎在 strike / destroy 内部就会调 _check_end()，全灭会立刻抛 _BattleOver 中断本大回合，
      所以这里用 ``halt_on_end=False``（重放口径）让战斗照常走完 end_turn / end_round。
    """
    recorder = RecordingSubsystem()
    register_era(EraPack(id="t_hooks", name="钩子探针", subsystems=(recorder,)))
    units = [make_unit(0, 1, 0, pa=10 ** 6, hp=10 ** 6),
             make_unit(1, 2, 0, hp=1, pd=0),              # 一击必杀，制造 on_unit_death
             make_unit(1, 3, 1, hp=10 ** 7)]              # 血厚，保证战斗继续
    engine = Engine(battle_input("t_hooks", units=units, max_rounds=2), {})
    engine.halt_on_end = False                            # 重放口径：不因全灭提前中断
    result = engine.run()
    assert result["rounds"] == 2
    names = recorder.names()

    # 每个钩子至少触发一次
    for expected in ("on_init", "on_battle_start", "on_round_begin", "on_turn_begin",
                     "on_action_before", "on_action_after", "on_unit_death",
                     "on_turn_end", "on_round_end"):
        assert expected in names, (expected, names)

    first = {}
    for name in names:
        first.setdefault(name, len(first))
    order = ["on_init", "on_battle_start", "on_round_begin", "on_turn_begin",
             "on_action_before", "on_action_after", "on_turn_end", "on_round_end"]
    assert [first[name] for name in order] == sorted(first[name] for name in order)
    # 死亡发生在出手结算内：death 紧跟在某次 before 之后、同一次 after 之前
    death_index = names.index("on_unit_death")
    assert names[death_index - 1] == "on_action_before"
    assert names[death_index + 1] == "on_action_after"


def test_on_check_end_custom_victory():
    class ImmediateWin(EraSubsystem):
        def on_check_end(self, engine):
            return (1, "自定义胜利")

    register_era(EraPack(id="t_check", name="特殊胜负", subsystems=(ImmediateWin(),)))
    engine, result = run_battle(battle_input("t_check"))
    assert result["winner"] == 1
    assert result["reason"] == "自定义胜利"
    assert result["rounds"] == 0


def test_lingchu_subsystems_never_short_circuit(monkeypatch):
    """灵初三个子系统的 on_check_end 全部返回 None ⇒ 不干预裁定。"""
    engine = Engine(battle_input(), {})
    for subsystem in LINGCHU_ERA.subsystems:
        assert subsystem.on_check_end(engine) is None


# --------------------------------------------------------- 规则合并与管线

def test_three_layer_rule_merge():
    register_era(EraPack(id="t_rules", name="规则", default_rules={"ult_threshold": 120}))
    # 1) 只有 era.default_rules 生效
    engine = Engine(battle_input("t_rules"), {})
    assert engine.rules["ult_threshold"] == 120
    # 2) scene.rules 覆盖 era.default_rules
    engine = Engine(battle_input("t_rules", rules={"ult_threshold": 130}), {})
    assert engine.rules["ult_threshold"] == 130
    # 3) 灵初不带 default_rules ⇒ 仍是 DEFAULT_RULES 的 100
    engine = Engine(battle_input(), {})
    assert engine.rules["ult_threshold"] == 100


def test_era_default_rules_reject_unknown_key():
    register_era(EraPack(id="t_badrule", name="坏规则", default_rules={"不存在的规则": 1}))
    with pytest.raises(InputError):
        Engine(battle_input("t_badrule"), {})


def _first_strike(engine, actor="0:1", target="1:2"):
    engine.begin()
    engine.strike(actor, target, 1.0, "测试")


def test_damage_pipeline_passed_only_when_configured(monkeypatch):
    seen = []

    def fake_hit_damage(*args, **kwargs):
        seen.append(kwargs)
        return 123, []

    monkeypatch.setattr(engine_mod, "hit_damage", fake_hit_damage)

    # a) era.damage_pipeline 为 None：绝不传 pipeline 参数
    engine = Engine(battle_input(), {})
    _first_strike(engine)
    assert seen and all("pipeline" not in kwargs for kwargs in seen)

    # b) 配置了管线：逐次以 pipeline=... 传入
    pipeline = object()
    register_era(EraPack(id="t_pipe", name="管线", damage_pipeline=pipeline))
    seen.clear()
    engine = Engine(battle_input("t_pipe"), {})
    _first_strike(engine)
    assert seen and all(kwargs.get("pipeline") is pipeline for kwargs in seen)


# ------------------------------------------------------- normalize_input

def test_normalize_input_passes_era_through():
    data = battle_input("example_next")
    out, _ = normalize_input(data)
    assert out["era"] == "example_next"


def test_normalize_input_ignores_missing_or_null_era():
    out, _ = normalize_input(battle_input())
    assert "era" not in out                     # 缺省绝不写入新键
    data = battle_input()
    data["era"] = None
    out, _ = normalize_input(data)
    assert "era" not in out                     # 显式 null 等价于未提供


def test_normalize_input_rejects_bad_era():
    data = battle_input()
    data["era"] = 123
    with pytest.raises(InputError):
        normalize_input(data)
    data = battle_input()
    data["era"] = "   "
    with pytest.raises(InputError):
        normalize_input(data)


def test_normalize_input_strips_era():
    data = battle_input("  lingchu  ")
    out, _ = normalize_input(data)
    assert out["era"] == "lingchu"


def test_engine_rejects_unknown_era():
    with pytest.raises(InputError):
        Engine(battle_input("no_such_era"), {})


# ------------------------------------------------------- 灵初零回归

def test_lingchu_constants_reexported():
    from aoqi_sim.eras import lingchu

    assert engine_mod.DEATH_CLEARED_STATUSES == lingchu.DEATH_CLEARED_STATUSES
    assert engine_mod.COMBO_GRANT_LIMIT == lingchu.COMBO_GRANT_LIMIT == LINGCHU_ERA.combo_grant_limit
    assert engine_mod.ROUND_RESET_PREFIXES == lingchu.ROUND_RESET_PREFIXES
    assert engine_mod.SOUL_GAIN_REDUCERS == lingchu.SOUL_GAIN_REDUCERS
    assert engine_mod.FORMATION_AFFIXES == lingchu.FORMATION_AFFIXES
    assert engine_mod.WHITEBOARD_RACES == lingchu.WHITEBOARD_RACES == LINGCHU_ERA.whiteboard_races
    assert engine_mod.SHENSHEN_SHIELD == lingchu.SHENSHEN_SHIELD
    assert engine_mod.SHENSHEN_ROUND_LIMIT == lingchu.SHENSHEN_ROUND_LIMIT
    assert engine_mod.SHENSHEN_ROUND_COUNTER == lingchu.SHENSHEN_ROUND_COUNTER
    # 非时代常量仍在 engine 模块
    for name in ("MAX_EVENTS", "MAX_DEPTH", "CONSUMED_STATUS_NAMES", "GIVER_EVENT_TYPES",
                 "ROW_LAST_STATUS", "SKILL_CLAUSE_ID", "ALIEN_EXTRA",
                 "WHITEBOARD_FLOOR_BASE", "WHITEBOARD_FLOOR_PERCENT"):
        assert hasattr(engine_mod, name), name


def test_lingchu_is_pure_default_and_zero_regression():
    """不传 era 与显式 era="lingchu" 的事件流与最终状态逐字相同。"""
    units = [make_unit(0, 1, 0, pa=2000), make_unit(0, 2, 1, hp=3000),
             make_unit(1, 3, 0, hp=3000), make_unit(1, 4, 1, pa=1500)]
    default_engine, default_result = run_battle(battle_input(units=units, max_rounds=3, seed=7))
    explicit_engine, explicit_result = run_battle(
        battle_input("lingchu", units=units, max_rounds=3, seed=7))
    assert log_json(default_result) == log_json(explicit_result)
    assert default_result["final"] == explicit_result["final"]
    assert default_result["rules"] == explicit_result["rules"]
    assert default_engine.rules == explicit_engine.rules
    assert default_result["winner"] == explicit_result["winner"]
    # 灵初不声明任何时代资源 ⇒ 两张表都为空
    assert default_engine.team_era_resources == {0: {}, 1: {}}
    for unit in default_engine.units.values():
        assert unit.era_resources == {}


def test_lingchu_subsystems_are_declarative_only():
    """灵初子系统只承载声明：name 唯一、说明执行点，且不覆写钩子（避免双执行）。"""
    names = [subsystem.name for subsystem in LINGCHU_ERA.subsystems]
    assert names == ["lingchu_carry", "lingchu_psychic", "lingchu_miracle"]
    for subsystem in LINGCHU_ERA.subsystems:
        assert subsystem.applies_to
        for hook in ("on_init", "on_battle_start", "on_round_begin", "on_round_end",
                     "on_turn_begin", "on_turn_end", "on_action_before", "on_action_after",
                     "on_unit_death", "on_check_end"):
            assert getattr(type(subsystem), hook) is getattr(EraSubsystem, hook), (subsystem.name, hook)


# ------------------------------------------------------- 换代模板端到端

def test_template_next_end_to_end():
    result = next_era.run_example_next_battle()
    log = result["log"]
    assert result["winner"] == 0
    assert result["reason"] == "domain_dominance"

    # 星能：开战初值 2，大回合充能、爆发消耗 5
    assert any(e.get("type") == "时代资源" and e.get("resource") == next_era.STAR_ENERGY
               and e.get("init") for e in log)
    bursts = [e for e in log if e.get("type") == "星能爆发"]
    assert bursts and bursts[0]["cost"] == next_era.STAR_ENERGY_MAX
    assert any(e.get("resource") == next_era.STAR_ENERGY and e.get("source") == "星能爆发"
               and e["before"] == next_era.STAR_ENERGY_MAX and e["after"] == 0.0 for e in log)

    # 领域值达 10 判胜（对手 1 队到过 4）
    domain_events = [e for e in log if e.get("type") == "时代资源"
                     and e.get("resource") == next_era.DOMAIN_VALUE]
    assert any(e["scope"] == "team" and e["owner"] == 0 and e["after"] == next_era.DOMAIN_MAX
               for e in domain_events)

    # 示例处理器（HandlerAPI）联动：星织者出手后星能 +1、领域值 +1
    weaver = [e for e in log if e.get("type") == "时代资源" and e.get("source") == "星织者"]
    assert any(e["resource"] == next_era.STAR_ENERGY for e in weaver)
    assert any(e["resource"] == next_era.DOMAIN_VALUE for e in weaver)

    # 复核 P1：示例战斗必须真的打起来、真的走自定义伤害管线、且没有任何「不支持」
    damage_events = [e for e in log if e.get("type") == "伤害"]
    assert damage_events, "示例战斗必须产生真实伤害事件（此前双攻相等导致 0 伤害）"
    unsupported = [e for e in log if e.get("type") == "不支持"]
    assert not unsupported, "示例战斗不应有任何 不支持 事件：%s" % (unsupported[:3],)
    if next_era.build_percent_armor_pipeline() is not None:
        assert all(any("百分比护甲减伤" in str(note) for note in (event.get("notes") or []))
                   for event in damage_events), "每条伤害都应由自定义百分比护甲管线结算"


def test_template_next_disables_lingchu_subsystems():
    pack = next_era.build_example_next_era()
    assert pack.enable_lingchu_carry is False
    assert pack.enable_lingchu_psychic is False
    assert pack.enable_lingchu_miracle is False
    assert pack.resource_specs and pack.subsystems


def test_template_next_build_does_not_register_by_default():
    pack = next_era.build_example_next_era()
    assert pack.id not in list_eras()
    with pytest.raises(KeyError):
        get_era(pack.id)
    registered = next_era.build_example_next_era(register=True)
    assert get_era(registered.id) is registered


def test_template_next_damage_pipeline_degrades_safely():
    """并行轨道的管线模块在/不在都要能构建；不在时返回 None 而不是抛 ImportError。"""
    pipeline = next_era.build_percent_armor_pipeline()
    if pipeline is None:
        pack = next_era.build_example_next_era()
        assert pack.damage_pipeline is None
        return
    from aoqi_sim.rules.damage_pipeline import DamageContext, DamagePipeline

    assert isinstance(pipeline, DamagePipeline)
    ctx = DamageContext(attack=1000.0, defense=10000.0, multiplier=2.0, damage_up=0.0,
                        damage_taken_down=0.0, critical=False, block=False, rules={})
    value, notes = pipeline.run(ctx)
    assert value == 1000            # 1000 × 2 × (10000/20000)：防御 10000 ⇒ 减伤一半
    assert notes and "百分比护甲" in notes[0]
    # 保底 1 点
    tiny = DamageContext(attack=1.0, defense=10 ** 9, multiplier=1.0, damage_up=0.0,
                         damage_taken_down=0.0, critical=False, block=False, rules={})
    assert pipeline.run(tiny)[0] == 1


def test_template_next_scene_is_valid_input():
    data = next_era.make_example_next_scene()
    out, warnings = normalize_input(data)
    assert out["era"] == next_era.EXAMPLE_NEXT_ERA_ID
    assert warnings == []
    assert len(out["units"]) == 4


def test_template_next_damage_differs_from_lingchu():
    """换代后伤害口径确实变了（百分比护甲 vs 灵初减法逐乘区）。"""
    pipeline = next_era.build_percent_armor_pipeline()
    if pipeline is None:
        pytest.skip("并行轨道的 damage_pipeline 尚不可用")
    units = [make_unit(0, 1, 0, pa=1000, normal=1.0), make_unit(1, 2, 0, pd=1000, hp=10 ** 6)]
    lingchu_engine, lingchu_result = run_battle(battle_input(units=units, max_rounds=1))
    next_engine, next_result = run_battle(
        battle_input(next_era.build_example_next_era(register=True).id, units=units, max_rounds=1))

    def first_damage(result):
        for event in result["log"]:
            if event.get("type") == "伤害" and event.get("hp_damage"):
                return event["value"]
        return None

    assert first_damage(lingchu_result) is not None and first_damage(next_result) is not None
    assert first_damage(lingchu_result) != first_damage(next_result)


def test_multiple_eras_are_isolated():
    register_era(EraPack(id="t_era_a", name="A", default_rules={"ult_threshold": 110}))
    register_era(EraPack(id="t_era_b", name="B", default_rules={"ult_threshold": 150}))
    a = Engine(battle_input("t_era_a"), {})
    b = Engine(battle_input("t_era_b"), {})
    assert a.rules["ult_threshold"] == 110
    assert b.rules["ult_threshold"] == 150
    assert a.era is get_era("t_era_a") and b.era is get_era("t_era_b")
    assert a.era_id == "t_era_a" and b.era_id == "t_era_b"


# --------------------------------------------------- 时代包输入适配器（Track C）

def test_era_pack_adapter_field_defaults_to_none():
    """adapter 是可选字段：既有 EraPack(...) 无论是按关键字还是按位构造都兼容。"""
    keyword = EraPack(id="t_adapter_default", name="缺省适配器")
    positional = EraPack("t_adapter_positional", "按位构造")
    assert keyword.adapter is None and positional.adapter is None
    assert positional.id == "t_adapter_positional" and positional.combo_grant_limit == 4


def test_lingchu_era_carries_versioned_adapter():
    from aoqi_sim.era_adapter import LingchuAdapter, get_era_adapter

    assert isinstance(LINGCHU_ERA.adapter, LingchuAdapter)
    assert LINGCHU_ERA.adapter.era_id == LINGCHU_ERA.id == BUILTIN
    assert LINGCHU_ERA.adapter.schema_version == 1
    assert get_era_adapter(BUILTIN) is LINGCHU_ERA.adapter


def test_example_next_era_carries_versioned_adapter():
    from aoqi_sim.era_adapter import ExampleNextAdapter

    pack = next_era.build_example_next_era()
    assert isinstance(pack.adapter, ExampleNextAdapter)
    assert pack.adapter.era_id == next_era.EXAMPLE_NEXT_ERA_ID == pack.id
    assert pack.adapter.schema_version == 1


def test_template_next_uses_public_handler_api_for_team_resources():
    """§3.8 遗留项已补齐：template_next 只走 HandlerAPI 公开接口，不再穿透引擎实例。"""
    import io
    import os

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "aoqi_sim", "eras", "template_next.py")
    with io.open(path, encoding="utf-8") as handle:
        source = handle.read()
    assert "._engine" not in source
    assert "api.add_team_resource(" in source
    assert "api.unit_resource(" in source and "api.add_unit_resource(" in source


def test_handler_api_exposes_team_resource_methods():
    """HandlerAPI 三个阵营级方法与 Engine 签名对齐（Track C 补齐原 §3.8 遗留项）。"""
    from aoqi_sim.handlers import HandlerAPI

    for name in ("team_resource", "set_team_resource", "add_team_resource"):
        assert callable(getattr(HandlerAPI, name)), name
    api = HandlerAPI.__new__(HandlerAPI)
    api._engine = object()
    api.owner_uid, api.team, api.callbacks = "0:1", 0, {}
    assert api.team_resource(0, "领域值", 3.0) == 3.0     # 缺方法时安全回退
    assert api.set_team_resource(0, "领域值", 1.0) is None
    assert api.add_team_resource(0, "领域值", 1.0) is None
