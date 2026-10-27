from pathlib import Path

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_scene_handlers
from aoqi_sim.presets import build_scene, load_preset
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


RULES = ("scene:专职强化", "scene:战意强化", "scene:同属干扰")
PAIWEI_SOURCE = "排位赛守阵规则"


def battle(defenders, enemies=None, seed=7, rules=RULES):
    enemies = enemies or [make_unit(0, 1, 0, hp=10000000, job=21, element="21")]
    units = enemies + defenders
    engine = Engine(make_input(
        units, seed=seed, handlers={"1": list(rules)},
        resources={"0": {"通灵之魂": {"value": 10, "max": None}},
                   "1": {"通灵之魂": {"value": 10, "max": None}}}), {})
    engine.begin()
    api = next(api for api in reversed(engine.handler_bindings) if api.team == 1)
    return engine, api


def defender(fid, slot, job=None, **extra):
    return make_unit(1, fid, slot, hp=1000000, job=job, **extra)


def test_specialization_requires_three_rows_and_grants_guard_shield_each_round():
    units = [defender(10, 0, 24), defender(11, 3, 22), defender(12, 6, 31),
             defender(13, 1), defender(14, 2)]
    engine, api = battle(units, rules=RULES[:1])
    guard, attack, speed = (api.unit("1:%d" % fid) for fid in (10, 11, 12))

    assert api.has_status(attack.uid, "隐身")
    assert api.has_status(speed.uid, "隐身")
    assert guard.shield == 0
    engine.begin_round(1)
    assert guard.shield == api.base_hp(guard.uid)
    engine.begin_round(2)
    assert guard.shield == api.base_hp(guard.uid) * 2

    guard.hp = 499999
    engine.fire("受击后", actor=api.unit("0:1"), target=guard)
    assert not api.has_status(attack.uid, "隐身")
    assert not api.has_status(speed.uid, "隐身")
    engine.begin_round(3)
    assert guard.shield == api.base_hp(guard.uid) * 2


def test_specialization_does_not_activate_for_two_rows_or_invalid_jobs():
    only_two_rows, api = battle([defender(10, 0, 24), defender(11, 3, 22), defender(12, 1)],
                                rules=RULES[:1])
    only_two_rows.begin_round(1)
    assert api.unit("1:10").shield == 0
    assert not api.has_status("1:11", "隐身")

    invalid_row, api = battle([defender(20, 0, 24), defender(21, 3, 31), defender(22, 6, 23),
                               defender(23, 1), defender(24, 2)], rules=RULES[:1])
    invalid_row.begin_round(1)
    assert api.unit("1:20").shield == 0
    assert not api.has_status("1:21", "隐身")
    assert not api.has_status("1:22", "隐身")


def test_willpower_grants_shields_and_source_scoped_fervor_cleanup():
    units = [defender(10, 0),
             defender(11, 1, relation={"kind": "契约", "owner": "1:10"}),
             defender(12, 2, relation={"kind": "神使", "owner": "1:10"})]
    engine, api = battle(units, rules=RULES[1:2])
    assert all(api.unit(u.uid).shield == 2000000 for u in api.units(1))

    foreign = Status("战意激增", "其他来源", params={"value": 0.25}, tags=("正面",))
    api.add_status("1:12", foreign, "其他来源")
    engine.end_turn(1)
    assert api.status("1:10", "战意激增").params["value"] == 1.0
    assert api.status("1:10", "战意激增").source == PAIWEI_SOURCE + " id 22"
    foreign_and_rule = engine.statuses.get_all("1:12", "战意激增")
    assert {status.source for status in foreign_and_rule} == {"其他来源", PAIWEI_SOURCE + " id 22"}
    assert next(status for status in foreign_and_rule if status.source == "其他来源").params["value"] == 0.25
    engine.end_turn(1)
    # zy-stack 试用（2026-10-27）之后：每个己阵完整回合结束叠 1 层，value = 层数 × 100%
    assert api.status("1:10", "战意激增").stacks == 2
    assert api.status("1:10", "战意激增").params["value"] == 2.0

    unit = api.unit("1:12")
    engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=["0:1"],
                   judgments=[{"critical": False, "block": False}], applied=[0])
    assert api.status_source("1:12", "战意激增", PAIWEI_SOURCE + " id 22") is None
    assert api.status_source("1:12", "战意激增", "其他来源").params["value"] == 0.25
    engine.end_turn(1)

    engine.destroy("0:1", "1:10", 10000000, "测试死亡")
    assert api.status("1:10", "战意激增") is None
    assert api.status("1:11", "战意激增") is None
    assert api.status("1:12", "战意激增").source == "其他来源"
    engine.end_turn(1)
    assert api.status("1:11", "战意激增").source == PAIWEI_SOURCE + " id 22"
    assert {status.source for status in engine.statuses.get_all("1:12", "战意激增")} == {
        "其他来源", PAIWEI_SOURCE + " id 22"}


def _willpower_hit(turn_ends):
    """守方经过 turn_ends 个己阵完整回合结束后普攻 1 次，返回 (预测伤害, 出手后剩余的 22 号状态)。"""
    engine, api = battle([defender(10, 0)], rules=RULES[1:2])
    for _ in range(turn_ends):
        engine.end_turn(1)
    unit = api.unit("1:10")
    predicted = engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=["0:1"],
                               judgments=[{"critical": False, "block": False}])
    return predicted[0], api.status_source("1:10", "战意激增", PAIWEI_SOURCE + " id 22")


def test_willpower_stacks_each_turn_end_and_attack_consumes_all_layers():
    # 精灵试用 zy-stack（2026-10-27）：k 层时整击倍数 = (倍率 + k) / 倍率，出手后层数清零
    base, _ = _willpower_hit(0)
    for layers in (1, 3, 9):
        damage, left = _willpower_hit(layers)
        assert left is None
        assert damage == base * (1.0 + layers) / 1.0


def test_willpower_layers_cleared_on_ally_death_then_granted_again():
    engine, api = battle([defender(10, 0), defender(11, 1)], rules=RULES[1:2])
    for _ in range(3):
        engine.end_turn(1)
    assert api.status("1:11", "战意激增").stacks == 3
    engine.destroy("0:1", "1:10", 10000000, "测试死亡")
    assert api.status("1:11", "战意激增") is None
    engine.end_turn(1)
    held = api.status("1:11", "战意激增")
    assert held.stacks == 1 and held.params["value"] == 1.0


def test_same_element_interference_changes_elements_deterministically():
    defenders = [defender(10, 0, element="22"), defender(11, 1, element="23"),
                 defender(12, 2, element="24"),
                 defender(13, 4, element="25", relation={"kind": "神使", "owner": "1:10"})]

    def run():
        engine, api = battle(defenders, seed=12345, rules=RULES[2:])
        elements = [u.element for u in api.units(1, alive=False)]
        changes = [event for event in engine.log if event.get("effect") == "属性变化"]
        return elements, changes

    first, first_changes = run()
    second, second_changes = run()
    assert first == second
    assert len(first_changes) == 3 and first_changes == second_changes
    assert len(set(first)) == 1


def test_same_element_interference_drains_souls_once_per_complete_turn():
    defenders = [defender(10, 0, element="22"), defender(11, 1, element="23"),
                 defender(12, 2, element="24")]
    enemies = [make_unit(0, 1, 0, job=21, element="21"), make_unit(0, 2, 1, element="22")]
    engine, api = battle(defenders, enemies=enemies, rules=RULES[2:])
    target = api.unit("1:10")
    attacker = api.unit("0:1")

    engine.fire("受击后", actor=attacker, target=target)
    assert api.resource(0, "通灵之魂") == 8
    engine.fire("受击后", actor=attacker, target=api.unit("1:11"))
    assert api.resource(0, "通灵之魂") == 8
    engine.end_turn(0)
    engine.fire("受击后", actor=attacker, target=target)
    assert api.resource(0, "通灵之魂") == 6


def test_same_element_interference_skips_when_three_other_matching_enemies_live():
    defenders = [defender(10, 0, element="22"), defender(11, 1, element="23"),
                 defender(12, 2, element="24")]
    enemies = [make_unit(0, fid, slot, job=21 if fid == 1 else None, element="21")
               for fid, slot in ((1, 0), (2, 1), (3, 2), (4, 3))]
    engine, api = battle(defenders, enemies=enemies, rules=RULES[2:])
    engine.fire("受击后", actor=api.unit("0:1"), target=api.unit("1:10"))
    assert api.resource(0, "通灵之魂") == 10


def test_ranked_preset_has_no_hardcoded_rules():
    root = Path(__file__).resolve().parents[2]
    preset = load_preset(root / "presets" / "排位赛.json")
    registry = load_scene_handlers()
    scene, _ = build_scene(preset, known_handlers=registry)

    # 排位防御之力接入（2026-10-27）之后：防守规则按守阵 buff_id 挂一条。
    # 预设不再写死 20/22/23 三条，改由 aoqi_sim/paiwei_buffs.py 按守阵记录的 bi 挂，
    # 战报里看不出启用了哪条，from-report 用 --defense-buff 指定。
    assert scene["handlers"]["1"] == []
    assert scene["handlers"]["0"] == []
    assert scene.get("challenger", 0) == 0
    assert preset["status"] == "待验证"
    assert "防守方规则按守阵玩家的防御之力" in preset["note"]
    assert "from-report 用 --defense-buff 指定" in preset["note"]
