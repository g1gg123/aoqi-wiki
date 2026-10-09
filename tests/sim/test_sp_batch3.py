"""SP 第三批：秩序、超级龙神、夏因与元素机制（全部使用合成数据）。"""
import os

import pytest

from aoqi_sim.assemble import SPIRIT_PLUGINS, assemble_unit
from aoqi_sim.effects import PluginError, apply_effect, validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _assemble
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from aoqi_sim.skills import parse_skill, split_clauses
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TABLE = {"coeffs": {"21": {"21": 1, "22": 1.3, "23": 1.3},
                    "22": {"21": 0.7, "22": 1, "23": 1.3},
                    "10021": {"10022": 1.3}}, "weak": 0.7, "strong": 1.3}


def engine(units, plugins=None, **scene):
    scene.setdefault("restraint", TABLE)
    eng = Engine(make_input(units, **scene), plugins or {}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def context(eng, owner="0:1", actor="0:1", target="1:9", **extra):
    ctx = {"engine": eng, "owner": eng.units[owner], "actor": eng.units[actor],
           "target": eng.units[target], "team": 0, "statuses": eng.statuses,
           "units": eng.units, "unit_counters": eng.unit_counters}
    ctx.update(extra)
    return ctx


def spirit_engine(race, pid, extra=(), **kwargs):
    owner = make_unit(0, 1, 0, race_id=race, element="21", tags=["龙尊"], plugins=[pid])
    return engine([owner] + list(extra) + [make_unit(1, 9, 0, hp=10**9, element="22")],
                  load_dir(os.path.join(ROOT, "plugins", "spirits")), **kwargs)


def servant(hp=1000, **extra):
    return make_unit(0, 2, 0, hp=hp, relation={"kind": "神使", "owner": "0:1"},
                     element="21", **extra)


def order_engine(extra=(), **kwargs):
    """恒规秩序龙尊 7355 的引擎：本体按公开原文装配，异灵由插件在开战时创建（需要[龙尊权能]）。

    7355 的异灵不再是同格神使（2026-10-09 秩序异灵修正规格 A），uid 为「0:1#异灵」。
    """
    owner = make_unit(0, 1, 0, race_id=7355, base_race_id=7355, tags=["龙尊"], element="21")
    owner["skills"]["normal"]["id"] = 107355
    owner["skills"]["ultimate"]["id"] = 207355
    for kind, text in (("normal", ORDER_NORMAL), ("ultimate", ORDER_ULT)):
        parsed = parse_skill(text)
        owner["skills"][kind].update(parsed["attack"] or {})
        owner["skills"][kind]["clauses"] = parsed["clauses"]
        if parsed.get("alter") is not None:
            owner["skills"][kind]["alter"] = parsed["alter"]
    assemble_unit(owner, ORDER_LEGEND, set(load_dir(os.path.join(ROOT, "plugins"))), ())
    kwargs.setdefault("resources", {"0": {}, "1": {"通灵之魂": {"value": 20, "max": None}}})
    return engine([owner] + list(extra) + [make_unit(1, 9, 0, hp=10**9, element="22")],
                  load_dir(os.path.join(ROOT, "plugins")), **kwargs)


def test_servant_and_front_selectors_include_dead_servant_only():
    eng = engine([make_unit(0, 1, 0), servant(), make_unit(1, 9, 4),
                  make_unit(1, 8, 1), make_unit(1, 7, 7), make_unit(1, 6, 0)])
    eng.units["0:2"].hp = 0
    eng.units["0:2"].alive = False
    eng.units["1:6"].alive = False
    ctx = context(eng)
    assert select("自身神使", {}, ctx, eng.units) == ["0:2"]
    assert select("敌阵站位最前1位", {}, ctx, eng.units) == ["1:8"]
    assert select("敌阵站位最前1位所在横排", {}, ctx, eng.units) == ["1:8", "1:9", "1:7"]


def test_element_chain_selectors_filter_and_sort():
    eng = engine([make_unit(0, 1, 0), make_unit(1, 9, 0, element="22"),
                  make_unit(1, 8, 1, hp=2000, element="22"), make_unit(1, 7, 2, hp=3000, element="22"),
                  make_unit(1, 6, 3, hp=4000, element="23")])
    for uid in ("0:1", "1:9", "1:8", "1:7"):
        eng.add_status(uid, Status("元素环链", "测试"), "测试")
    ctx = context(eng)
    assert select("敌阵与目标同属性生命上限最高2位其他", {}, ctx, eng.units) == ["1:7", "1:8"]
    assert select("目标同阵营其他元素环链", {}, ctx, eng.units) == ["1:8", "1:7"]
    assert select("全场元素环链", {}, ctx, eng.units) == ["0:1", "1:9", "1:8", "1:7"]


def test_new_conditions_use_owner_relationship_and_raw_direction():
    eng = engine([make_unit(0, 1, 0, element="21"), servant(), make_unit(1, 9, 0, element="22")])
    assert matches({"actor.is_owner_or_servant": True}, context(eng))
    assert not matches({"actor.is_servant": True}, context(eng))
    assert matches({"actor.is_servant": True}, context(eng, actor="0:2"))
    assert matches({"actor.is_servant": False}, context(eng))
    assert not matches({"actor.is_servant": False}, context(eng, actor="0:2"))
    assert not matches({"actor.is_owner_or_servant": True}, context(eng, actor="1:9"))
    assert matches({"target.not_restrained": True}, context(eng, actor="1:9", target="0:1"))
    assert not matches({"target.not_restrained": True}, context(eng))
    assert matches({"owner_vs_actor.restrained": True}, context(eng, actor="1:9"))
    assert matches({"owner_vs_actor.not_restrained": True}, context(eng))
    assert matches({"event.multiplier_gte": 4}, context(eng, event_hit={"multiplier": 4}))
    assert not matches({"event.multiplier_gte": 4}, context(eng, event_hit={"multiplier": None}))


@pytest.mark.parametrize("key", ["actor.is_owner_or_servant", "target.not_restrained",
                                     "owner_vs_actor.restrained", "owner_vs_actor.not_restrained"])
def test_new_true_conditions_are_validated(key):
    body = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": "攻击前", "if": {key: True}, "target": "自身",
         "do": [{"effect": "改计数", "name": "次数", "value": 1}]}]}
    load_plugin(body)
    body["triggers"][0]["if"][key] = False
    with pytest.raises(PluginError):
        load_plugin(body)


def test_is_servant_accepts_false_and_rejects_non_bool():
    """「己阵其他精灵释放超杀」要排除异灵：actor.is_servant 可写 false，非布尔值拒绝。"""
    body = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": "攻击前", "if": {"actor.is_servant": False}, "target": "自身",
         "do": [{"effect": "改计数", "name": "次数", "value": 1}]}]}
    load_plugin(body)
    body["triggers"][0]["if"]["actor.is_servant"] = 1
    with pytest.raises(PluginError):
        load_plugin(body)


def test_hit_based_destruction_and_full_vigour():
    eng = engine([make_unit(0, 1, 0, pa=1000), make_unit(1, 9, 0, hp=10**8)])
    ctx = context(eng, event_hit={"multiplier": 4}, event_damage=5000000)
    apply_effect(eng, validate_effect({"effect": "毁灭伤害", "rate_of_hit": 0.5}, "测试"), ["1:9"], ctx, "测试")
    assert eng.units["1:9"].hp == 10**8 - 2000
    apply_effect(eng, validate_effect({"effect": "毁灭伤害", "value_of_hit": True}, "测试"), ["1:9"], ctx, "测试")
    assert eng.units["1:9"].hp == 10**8 - 5002000
    eng.units["0:1"].vigour = 30
    apply_effect(eng, validate_effect({"effect": "改气势", "value": 0, "to_full": True}, "测试"), ["0:1"], ctx, "测试")
    assert eng.units["0:1"].vigour == 100
    eng.units["0:1"].vigour = 130
    apply_effect(eng, {"effect": "改气势", "value": 0, "to_full": True}, ["0:1"], ctx, "测试")
    assert eng.units["0:1"].vigour == 130
    before = eng.units["1:9"].hp
    apply_effect(eng, {"effect": "毁灭伤害", "rate_of_hit": 0.5}, ["1:9"], context(eng), "测试")
    assert eng.units["1:9"].hp == before
    assert any(e["type"] == "不支持" for e in eng.log)


@pytest.mark.parametrize("effect", [
    {"effect": "毁灭伤害", "rate_of_hit": 0},
    {"effect": "毁灭伤害", "rate_of_hit": 0.5, "rate": 1},
    {"effect": "毁灭伤害", "value_of_hit": False},
    {"effect": "改气势", "value": 1, "to_full": True},
    {"effect": "变为被克制属性", "by": "target"},
])
def test_new_effects_reject_invalid_fields(effect):
    with pytest.raises(PluginError):
        validate_effect(effect, "测试")


def test_change_restrained_element_by_actor_owner_and_tier_and_restore():
    eng = engine([make_unit(0, 1, 0, element="21"), servant(), make_unit(1, 9, 0, element="21")])
    ctx = context(eng, actor="1:9", target="0:1")
    apply_effect(eng, validate_effect({"effect": "变为被克制属性", "by": "owner"}, "测试"), ["1:9"], ctx, "测试")
    assert eng.units["1:9"].element == "22"
    eng.units["1:9"].element = "21"
    apply_effect(eng, {"effect": "变为被克制属性", "duration": {"unit": "大回合", "left": 1}},
                 ["1:9"], context(eng), "测试")
    assert eng.units["1:9"].element == "22"
    eng.end_round()
    assert eng.units["1:9"].element == "21"
    eng.units["0:1"].element = "10021"
    eng.units["1:9"].element = "10021"
    apply_effect(eng, {"effect": "变为被克制属性"}, ["1:9"], context(eng), "测试")
    assert eng.units["1:9"].element == "10022"


def test_highest_power_god_attack_element_includes_dead_units():
    eng = engine([make_unit(0, 1, 0, element="21"), servant(job=22, power_max=300),
                  make_unit(0, 3, 1, job=22, power_max=500, element="23"),
                  make_unit(0, 4, 2, job=24, power_max=999, element="24"), make_unit(1, 9, 0)])
    eng.units["0:3"].alive = False
    apply_effect(eng, validate_effect({"effect": "变为己阵最高战力神攻属性"}, "测试"), ["0:1"], context(eng), "测试")
    assert eng.units["0:1"].element == "23"


@pytest.mark.parametrize("kind", ["normal", "ultimate"])
def test_order_follow_uses_same_kind_with_zero_hp_alien_and_no_loop(kind):
    """本体出手后异灵用同类技能跟随 1 次；异灵生命为 0（战报里的表示）时照常放行（规格 A3）。"""
    eng = order_engine()
    eng.remove_status("0:1", "龙尊权能", "测试跟随不依赖权能")
    alien = eng.units["0:1#异灵"]
    alien.alive = False
    alien.hp = 0
    actor = eng.units["0:1"]
    eng.execute(actor, kind, actor.spec["skills"][kind], targets=["1:9"], applied=[0])
    eng._drain_extra()
    actions = [e for e in eng.log if e["type"] == "出手"]
    assert [(e["actor"], e["kind"], e["extra"]) for e in actions] == [
        ("0:1", kind, None), ("0:1#异灵", kind, "跟随出手")]
    assert any(e["type"] == "伤害" and e["actor"] == "0:1#异灵" for e in eng.log)
    for extra in ("跟随出手", "连续出手"):
        eng.acting_extra = extra
        eng.grant_extra_action("0:1#异灵", "跟随出手", "测试")
        assert eng.pending_extra == []


def test_order_ally_ultimate_forces_alien_ultimate_and_consumes_soul():
    eng = order_engine([make_unit(0, 3, 1)])
    eng.add_counter("0:1", "秩序龙魂", 1, "测试")
    ally = eng.units["0:3"]
    eng.execute(ally, "ultimate", ally.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.counter("0:1", "秩序龙魂") == 0
    assert eng.statuses.has("0:1", "异灵超杀")              # 待出手标记：保留到异灵超杀出手后
    assert not eng.statuses.has("0:1", "龙魂兑换")
    eng._drain_extra()
    assert any(e["type"] == "出手" and e["actor"] == "0:1#异灵" and e["kind"] == "ultimate"
               and e["extra"] == "随从超杀" for e in eng.log)
    assert not eng.statuses.has("0:1", "异灵超杀")


def test_order_trades_soul_only_once_while_alien_ultimate_pending():
    """双秩序试用（2026-10-09 都活第 5～7 条）：两位己阵精灵接连超杀，龙魂 2 点，异灵只随从超杀 1 次。"""
    eng = order_engine([make_unit(0, 3, 1), make_unit(0, 4, 2)])
    eng.add_counter("0:1", "秩序龙魂", 2, "测试")
    for uid in ("0:3", "0:4"):
        ally = eng.units[uid]
        eng.execute(ally, "ultimate", ally.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.counter("0:1", "秩序龙魂") == 1
    assert [uid for uid, kind in eng.pending_extra] == ["0:1#异灵"]


def test_order_alien_own_ultimate_does_not_trade_soul_and_forced_ultimate_queues_last():
    """「己阵其他精灵」不含异灵；随从超杀排在已待发的额外出手之后（trial-23-ef 第 2 场）。"""
    eng = order_engine([make_unit(0, 3, 1)])
    eng.add_counter("0:1", "秩序龙魂", 1, "测试")
    alien = eng.units["0:1#异灵"]
    eng.execute(alien, "ultimate", alien.spec["skills"]["ultimate"], targets=["1:9"], applied=[0],
                extra="跟随出手")
    assert eng.counter("0:1", "秩序龙魂") == 1
    assert eng.pending_extra == []
    eng.pending_extra = [("0:3", "连击")]
    eng.grant_extra_action(alien.uid, "随从超杀", "测试")
    assert [uid for uid, kind in eng.pending_extra] == ["0:3", alien.uid]


def test_super_dragon_marks_front_row_then_uses_hit_multiplier_before_tick():
    eng = spirit_engine(7170, "精灵:7170:超星龙息", [make_unit(0, 3, 1, pa=100),
                        make_unit(1, 8, 3, hp=10**9, element="22")])
    eng.begin_round(1)
    assert eng.statuses.has("1:9", "灵力枷锁")
    assert eng.statuses.has("1:8", "超星标记")
    before = eng.units["1:9"].hp
    eng.strike("0:3", "1:9", 4.0, "测试", applied_value=0)
    assert eng.units["1:9"].hp == before - 1200
    assert not eng.statuses.has("1:9", "超星标记")
    eng.begin_round(4)
    assert not eng.statuses.has("1:9", "超星标记")


def test_xiayin_three_psychics_heal_and_fill_servant_before_spending():
    eng = spirit_engine(7078, "精灵:7078:夏因", [servant(), make_unit(0, 3, 1)])
    eng.units["0:1"].hp = 500
    for _ in range(3):
        eng.fire("通灵", actor=eng.units["0:3"])
    assert eng.units["0:1"].hp == 800
    assert eng.counter("0:1", "希望祈愿") == 0
    assert eng.units["0:2"].vigour == 100
    assert eng.statuses.has("0:2", "待发连携")
    eng.units["0:2"].vigour = 0
    eng.current_kind = "ultimate"
    eng.fire("出手结算后", actor=eng.units["0:1"])
    assert eng.units["0:2"].vigour == 100


def test_element_spark_heals_on_third_actual_damage_and_consumes_charge():
    eng = engine([make_unit(0, 1, 0), make_unit(1, 9, 0)])
    eng.add_status("0:1", Status("元素火种", "测试", charges=2), "测试")
    eng.units["0:1"].hp = 500
    for value in (100, 0, 100):
        eng._apply_damage(eng.units["1:9"], eng.units["0:1"], value, "测试", {})
    assert eng.units["0:1"].hp == 300
    eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 400, "测试", {})
    assert eng.units["0:1"].alive and eng.units["0:1"].hp == 1000
    assert eng.statuses.get("0:1", "元素火种").charges == 1
    assert eng.counter("0:1", "元素火种受伤") == 0


def test_feixisi_chain_damage_minimum_and_all_sides_decrement():
    eng = spirit_engine(7264, "精灵:7264:斐希司", [make_unit(1, 8, 1, hp=10**8, element="22")])
    for uid in ("0:1", "1:9", "1:8"):
        eng.add_status(uid, Status("元素环链", "测试", stacks=2), "测试")
    before = eng.units["1:8"].hp
    eng.strike("0:1", "1:9", 3.9, "测试", applied_value=0)
    assert eng.units["1:8"].hp == before
    eng.strike("0:1", "1:9", 4.0, "测试", applied_value=100)
    assert eng.units["1:8"].hp == before - 4000000
    assert all(eng.statuses.stacks(uid, "元素环链") == 1 for uid in ("0:1", "1:9", "1:8"))
    eng.strike("0:1", "1:9", 4.0, "测试", applied_value=0)
    assert all(not eng.statuses.has(uid, "元素环链") for uid in ("0:1", "1:9", "1:8"))


def test_feixisi_round_heart_offense_and_defense_change_direction():
    eng = spirit_engine(7264, "精灵:7264:斐希司", [make_unit(0, 3, 1, job=22, power_max=500, element="21")])
    eng.begin_round(1)
    assert eng.units["0:1"].element == "21"
    eng.fire("攻击前", actor=eng.units["0:1"], target=eng.units["1:9"])
    assert eng.statuses.get("0:1", "元素火种").charges == 2
    eng.units["1:9"].element = "21"
    eng.fire("攻击前", actor=eng.units["1:9"], target=eng.units["0:1"])
    assert eng.units["1:9"].element == "22"
    assert eng.statuses.get("0:1", "元素之心").charges == 1
    eng.end_round()
    assert eng.units["1:9"].element == "22"


@pytest.mark.parametrize("power, expected", [(30000, True), (30001, False), (None, True)])
def test_xiayin_inherits_servant_legend_three_only(power, expected):
    owner = make_unit(0, 1, 0, race_id=7078, tags=["龙尊"])
    child = servant(race_id=7777)
    if power is not None:
        child["power_max"] = power
    src = {"dictionary": {"7078": {}, "7777": {"legendSkillNo": 7}},
           "skills": {"7": {"desc": "1.无；2.无；3.进入战斗时，获得[隐身]（持续1个大回合）"}}}
    out = _assemble(src, [owner, child], set(), (), plugins={})
    inherited = [p for p in owner["plugins"] if isinstance(p, dict) and p["id"].startswith("继承神使:")]
    assert bool(inherited) == expected
    if expected:
        assert inherited[0]["id"] == "继承神使:0:2:子句:7777:legend:3"
        eng = engine([owner, child, make_unit(1, 9, 0)], load_dir(os.path.join(ROOT, "plugins", "spirits")))
        assert eng.statuses.has("0:1", "隐身")
    if power is None:
        assert any("极限战斗力" in e for e in out["0:1"]["entries"])


def test_xiayin_missing_servant_legend_warns():
    owner = make_unit(0, 1, 0, race_id=7078, tags=["龙尊"])
    out = _assemble({"dictionary": {}}, [owner, servant()], set(), ())
    assert any("神使第3项天命未建模" in e for e in out["0:1"]["entries"])


def test_new_plugins_registered_loadable_and_pending():
    library = load_dir(os.path.join(ROOT, "plugins", "spirits"))
    for race, pid in [(7355, "精灵:7355:秩序"), (7170, "精灵:7170:超星龙息"),
                      (7078, "精灵:7078:夏因"), (7264, "精灵:7264:斐希司")]:
        assert library[pid]["status"] == "待验证"
        assert any(p == pid for p, _ in SPIRIT_PLUGINS[race])


def test_order_lingli_consumes_one_charge_and_temporary_color_restores():
    eng = order_engine()
    alien = eng.units["0:1#异灵"]
    eng.add_status(alien.uid, Status("秩序灵力", "测试", charges=3), "测试")
    eng.fire("攻击前", actor=alien, target=eng.units["1:9"])
    assert eng.statuses.get(alien.uid, "秩序灵力").charges == 2
    assert eng.statuses.has(alien.uid, "战意激增")
    eng.units["1:9"].element = "21"
    eng.fire("攻击前", actor=alien, target=eng.units["1:9"])
    assert eng.units["1:9"].element == "22"
    assert eng.statuses.get(alien.uid, "秩序灵力").charges == 1
    eng.end_round()
    assert eng.units["1:9"].element == "21"


ORDER_NORMAL = "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成200%攻击伤害"
ORDER_ULT = ("出手前，若自身有[龙尊权能]状态，则令自身获得2点[秩序龙魂]与1次[秩序灵力]，令异灵获得1次[秩序灵力]；"
             "攻击1位精灵，造成200%攻击伤害；出手后，降低敌阵6点通灵之魂\n"
             "异灵：攻击1位精灵，造成400%攻击伤害；\n出手后，降低敌阵3点通灵之魂")
ORDER_LEGEND = "3.若自身有[龙尊权能]状态，则进入战斗时，创造异灵加入战斗，并在大回合开始时获得2点[秩序龙魂]，令异灵获得1次[秩序灵力]"
XIAYIN_ULT = "出手后，吸收敌阵2点通灵之魂；若自身有[龙尊权能]状态，则额外令自身的神使恢复满气势并获得[连携]"
XIAYIN_LEGEND = ("2.大回合开始时，获得2点通灵之魂；3.进入战斗时，携同1位神使进入战斗；"
                 "若自身有[龙尊权能]状态，则额外释放[希望领域]，并获得自身极限战斗力小于等于30000的灵初神使的第3项天命效果")
FEIXISI_ULT = "出手后，若自身有[龙尊权能]状态，则令自身获得1次[元素火种]（可触发3次）、[集中·全体]（持续2个敌阵完整回合），并令目标获得1层[元素环链]，令敌阵与目标相同神属性且生命上限最高2位其他精灵获得1层[元素环链]"
FEIXISI_LEGEND = "3.若自身有[龙尊权能]状态，则进入战斗时，令自身永久变为己阵使用的极限战斗力最高1位神攻精灵的神属性，并在前3个大回合开始时获得3次[元素之心]、1次[元素火种]、[集中·全体]（持续2个敌阵完整回合）"


@pytest.mark.parametrize("race, normal, ultimate, legend", [
    (7355, ORDER_NORMAL, ORDER_ULT, ORDER_LEGEND),
    (7078, "", XIAYIN_ULT, XIAYIN_LEGEND),
    (7170, "", "", "3.进入战斗时，若自身有[龙尊权能]状态，则召唤[超级龙神]助战（持续3个大回合）"),
    (7264, "", FEIXISI_ULT, FEIXISI_LEGEND),
])
def test_actual_skill_clauses_are_registered_without_unmodeled_remainder(race, normal, ultimate, legend):
    owner = make_unit(0, 1, 0, race_id=race)
    owner["skills"]["normal"]["clauses"] = parse_skill(normal)["clauses"]
    owner["skills"]["ultimate"]["clauses"] = parse_skill(ultimate)["clauses"]
    out = assemble_unit(owner, legend, set(), ())
    assert out["clauses"] == []
    # 「异灵：」之后的原文不再是本体子句（属于伴生的异灵），注册文本对照原始分段
    all_clauses = split_clauses(normal) + split_clauses(ultimate) + split_clauses(legend)
    for _, text in SPIRIT_PLUGINS[race]:
        if race == 7170 and "超星龙息" in text:
            continue
        assert any(text in c for c in all_clauses)


def test_order_assembly_keeps_six_souls_translation_and_alien_three_souls():
    eng = order_engine()
    actor = eng.units["0:1"]
    eng.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.resources[1]["通灵之魂"]["value"] == 14
    eng._drain_extra()
    assert eng.resources[1]["通灵之魂"]["value"] == 11


def test_xiayin_assembly_keeps_soul_absorb_and_round_gain():
    owner = make_unit(0, 1, 0, race_id=7078)
    owner["skills"]["ultimate"]["clauses"] = parse_skill(XIAYIN_ULT)["clauses"]
    assemble_unit(owner, XIAYIN_LEGEND, set(), ())
    eng = engine([owner, servant(), make_unit(1, 9, 0)], load_dir("plugins"),
                 resources={"0": {}, "1": {"通灵之魂": {"value": 5}}})
    eng.begin_round(1)
    assert eng.resources[0]["通灵之魂"]["value"] == 2
    actor = eng.units["0:1"]
    eng.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.resources[0]["通灵之魂"]["value"] == 4
    assert eng.resources[1]["通灵之魂"]["value"] == 3


@pytest.mark.parametrize("value", [False, 0, -1, "4"])
def test_event_multiplier_condition_rejects_nonpositive_numbers(value):
    with pytest.raises(PluginError):
        load_plugin({"id": "测试", "name": "测试", "status": "待验证", "triggers": [
            {"when": "受击后", "if": {"event.multiplier_gte": value}, "target": "目标",
             "do": [{"effect": "减层", "name": "元素环链"}]}]})


def test_feixisi_ultimate_limits_only_spark_and_marks_two_other_allies():
    eng = spirit_engine(7264, "精灵:7264:斐希司", [
        make_unit(1, 8, 1, hp=2000, element="22"), make_unit(1, 7, 2, hp=3000, element="22"),
        make_unit(1, 6, 3, hp=4000, element="22")])
    eng.current_kind = "ultimate"
    for _ in range(4):
        eng.fire("出手结算后", actor=eng.units["0:1"], target=eng.units["1:9"])
    assert eng.statuses.get("0:1", "元素火种").charges == 3
    assert all(eng.statuses.stacks(uid, "元素环链") == 4 for uid in ("1:9", "1:7", "1:6"))
    assert not eng.statuses.has("1:8", "元素环链")


def test_permanent_restrained_color_overrides_same_temporary_color():
    eng = engine([make_unit(0, 1, 0, element="21"), make_unit(1, 9, 0, element="21")])
    ctx = context(eng)
    apply_effect(eng, {"effect": "变为被克制属性", "duration": {"unit": "大回合", "left": 1}}, ["1:9"], ctx, "临时")
    assert eng.units["1:9"].element == "22"
    apply_effect(eng, {"effect": "变为被克制属性", "by": "owner"}, ["1:9"], ctx, "永久")
    assert not eng.statuses.has("1:9", "属性被改")
    eng.end_round()
    assert eng.units["1:9"].element == "22"
