"""通灵师收尾 A：尼莫妮、诺雅与昆吾（合成数据）。"""
from pathlib import Path

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, matches
from aoqi_sim.replay import replay
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
LIB = load_dir(str(ROOT / "plugins"))
ENTRY_IDS = set(pid for pid in LIB if pid.startswith("词条:"))
HEADER = "通灵时，根据消耗通灵之魂的数量获得额外效果："
NIMO_8 = "消耗8点及以上：自身下1次出手获得强化：攻击1纵列精灵，合计造成300%攻击伤害"
NIMO_6 = "消耗6点及以上：自身下1次出手获得强化：攻击生命值最高的目标前，获得[战意激增·450%]"
NIMO_12 = "消耗12点及以上：令己阵生命值最低的2位精灵（包含死亡精灵）恢复自身30%基础生命值上限的生命值"
NOYA_SAME = "进入战斗时，若己阵使用神光、神暗、神灵精灵中相同神属性精灵数量大于等于5位，则获得[星月同辉]"
NOYA_MIXED = "若己阵使用神光、神暗、神灵、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，则获得[星月异彩]"
KUNWU_SAME = "进入战斗时，若己阵使用神火、神草、神水精灵中相同神属性精灵数量大于等于5位，则获得[创始合一]"
KUNWU_MIXED = "若己阵使用神火、神草、神水、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，则获得[创始开初]"


def _unit(team, fid, slot, race=1, **fields):
    panel = fields.pop("panel", None)
    unit = make_unit(team, fid, slot, race_id=race, base_race_id=race, **fields)
    if panel:
        unit["panel"].update(panel)
    return unit


def _assemble(team, fid, slot, race, legend, **fields):
    unit = _unit(team, fid, slot, race, **fields)
    result = assemble_unit(unit, legend, ENTRY_IDS, ())
    return unit, result


def _engine(units):
    for team in (0, 1):
        if not any(unit["team"] == team for unit in units):
            slot = next(slot for slot in range(9)
                        if slot not in {unit["slot"] for unit in units if unit["team"] == team})
            units.append(_unit(team, 900 + team, slot))
    engine = Engine(make_input(units), LIB, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_all_six_finish_a_legends_assemble_without_unmodeled_clauses():
    for race in (6515, 6521):
        # 20261120：6521 的 6 点档改成「攻击生命值最高的目标前获得[战意激增·450%]」，8 点档作废；
        # 6515 仍是 4 点连击 + 8 点纵列 300%。
        if race == 6515:
            nimo_legend = HEADER + "\n消耗4点及以上：自身获得[连击]；" + NIMO_8 + "；" + NIMO_12
        else:
            nimo_legend = HEADER + "\n" + NIMO_6 + "；" + NIMO_12
        unit, result = _assemble(0, race, 0, race, nimo_legend)
        assert result["clauses"] == []
        assert result["entries"] == []
        assert any(item == "精灵:%d:强化出手" % race for item in unit["plugins"])

    for race, same, mixed in ((7447, NOYA_SAME, NOYA_MIXED), (7471, NOYA_SAME, NOYA_MIXED),
                              (7552, KUNWU_SAME, KUNWU_MIXED)):
        unit, result = _assemble(0, race, 0, race, same + "；" + mixed)
        assert result["clauses"] == []
        assert result["entries"] == []
        assert not unit["handlers"]


def test_god_element_condition_atoms_translate_to_generic_conditions():
    for same_text, elements in ((NOYA_SAME, ["25", "24", "26"]),
                                (KUNWU_SAME, ["23", "21", "22"])):
        same, leftovers = translate_partial(same_text, "legend", "子句:finish:same")
        assert leftovers == []
        condition = same["triggers"][0]["if"]
        assert condition["team.same_god_element_gte"] == {"elements": elements, "value": 5}
        five_same = [_unit(0, fid, slot, element=elements[0]) for fid, slot in
                     ((1, 0), (2, 1), (3, 2), (4, 3), (5, 4))]
        assert matches(condition, {"team": 0, "units": {u["uid"]: type("U", (), {
            "team": u["team"], "spec": u, "alive": True})() for u in five_same}})
        assert not matches(condition, {"team": 0, "units": {u["uid"]: type("U", (), {
            "team": u["team"], "spec": u, "alive": True})() for u in five_same[:4]}})

    for mixed_text, elements in ((NOYA_MIXED, ["25", "24", "26", "27"]),
                                 (KUNWU_MIXED, ["23", "21", "22", "27"])):
        mixed, leftovers = translate_partial(mixed_text, "legend", "子句:finish:mixed")
        assert leftovers == []
        condition = mixed["triggers"][0]["if"]
        assert condition["team.god_elements_each_and_max_lte"] == {"elements": elements, "max": 3}
        one_each = [_unit(0, fid, slot, element=element) for fid, (slot, element) in
                    enumerate(zip(range(4), elements), 1)]
        as_units = {u["uid"]: type("U", (), {"team": u["team"], "spec": u, "alive": True})()
                    for u in one_each}
        assert matches(condition, {"team": 0, "units": as_units})
        assert not matches(condition, {"team": 0, "units": dict(list(as_units.items())[:-1])})

    live_text = ("通灵时，若己阵存活精灵中，包含神光、神暗、神灵、神无极的神属性种类大于等于3种，"
                 "则获得[战意激增·400%]")
    live, leftovers = translate_partial(live_text, "legend", "子句:finish:alive")
    assert leftovers == []
    assert live["triggers"][0]["if"]["team.alive_god_element_kinds_gte"] == {
        "elements": ["25", "24", "26", "27"], "value": 3}

    units = [_unit(0, fid, slot, element=element) for fid, slot, element in
             ((1, 0, "25"), (2, 1, "25"), (3, 2, "25"), (4, 3, "25"), (5, 4, "25"),
              (6, 5, "24"), (7, 6, "26"))]
    units.append(_unit(0, 8, 7, element="25", relation={"kind": "召唤", "owner": "0:1"}))
    engine = _engine(units)
    owner = engine.units["0:1"]
    ctx = {"team": 0, "units": engine.units, "owner": owner, "actor": owner}
    noya_same = translate_partial(NOYA_SAME, "legend", "子句:finish:condition")[0]["triggers"][0]["if"]
    noya_mixed = translate_partial(NOYA_MIXED, "legend", "子句:finish:condition")[0]["triggers"][0]["if"]
    assert matches(noya_same, ctx)
    assert not matches(noya_mixed, ctx)
    assert matches(live["triggers"][0]["if"], ctx)
    engine.units["0:6"].alive = False
    assert not matches(live["triggers"][0]["if"], ctx)

    # 无时机条件只按本批明确要求的神属性条件视为开战，不扩大其他旧句式。
    unsupported, leftovers = translate_partial(
        "若自身生命值为满，则获得[暴击率提升·50%]", "legend", "子句:finish:legacy")
    assert unsupported is None and leftovers == ["若自身生命值为满，则获得[暴击率提升·50%]"]


def test_nimoni_eight_soul_tier_replaces_next_attack_and_expires():
    for race, rate, threshold, clause in ((6515, 3.0, 8, NIMO_8), (6521, 4.5, 6, NIMO_6)):
        legend = (HEADER + "\n消耗4点及以上：自身获得[连击]；" + clause) if race == 6515 \
            else (HEADER + "\n" + clause)
        unit, result = _assemble(0, 1, 0, race, legend)
        assert result["clauses"] == []
        enemies = [_unit(1, fid, slot, hp=100000) for fid, slot in ((9, 0), (8, 1), (7, 2), (6, 3))]
        engine = _engine([unit] + enemies)
        actor = engine.units["0:1"]
        engine.fire("通灵", actor=actor, event_psychic=threshold)
        skill = engine.skill_for(actor, "normal")
        assert skill["id"] == 101
        assert skill["count"] == 3
        assert skill["target_rule"] == {"kind": "纵列"}
        assert skill["split_total"] == rate
        assert skill["multiplier"] == rate / 3
        damage = engine.execute(actor, "normal", engine.units["0:1"].spec["skills"]["normal"])
        assert len(damage) == 3
        assert engine.current_targets == ["1:9", "1:8", "1:7"]
        assert not engine.statuses.has(actor.uid, "强化出手")


def test_nimoni_twelve_soul_tier_revives_dead_lowest_health_ally():
    legend = HEADER + "\n消耗4点及以上：自身获得[连击]；" + NIMO_12
    owner, result = _assemble(0, 1, 0, 6515, legend)
    assert result["clauses"] == []
    dead = _unit(0, 2, 1, hp=1000)
    living = _unit(0, 3, 2, hp=1000)
    engine = _engine([owner, dead, living, _unit(1, 9, 0)])
    engine.units["0:2"].alive = False
    engine.units["0:2"].hp = 0
    engine.fire("通灵", actor=engine.units["0:1"], event_psychic=12)
    assert engine.units["0:2"].alive
    assert engine.units["0:2"].hp == 300
    assert engine.units["0:3"].hp == 1000


def test_replay_damage_prediction_uses_reinforced_attack_multiplier():
    attack = {"count": 3, "target_rule": {"kind": "纵列"}, "multiplier": 1.0,
              "split_total": 3.0, "phrase": "攻击1纵列精灵", "damage_word": "攻击伤害"}
    plugin = {"id": "测试:强化出手", "name": "强化出手测试", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "加状态", "name": "强化出手", "params": {"skill": attack}}]}]}
    owner = _unit(0, 1, 0, normal=0.25,
                  plugins=[{"id": plugin["id"], "plugin": plugin}])
    enemies = [_unit(1, fid, slot, hp=100000) for fid, slot in ((2, 0), (3, 1), (4, 2))]
    from tests.sim.test_replay import battle, by_key, rec
    record = rec(1, (0, 1), 101, [((1, 2), 500, 99500), ((1, 3), 500, 99500),
                                  ((1, 4), 500, 99500)])
    result = replay(make_input([owner] + enemies), battle([record]), {})
    assert (by_key(result)["damage_multi"]["checked"], by_key(result)["damage_multi"]["matched"]) == (3, 3)
    assert any(event.get("name") == "强化出手" and event.get("type") == "状态结束"
               for event in result["log"])


def test_noya_first_and_later_psychic_use_different_entry_effects():
    owner, result = _assemble(0, 1, 0, 7447, NOYA_SAME,
                              element="25", panel={"强化之力": 100})
    assert result["clauses"] == []
    same = [_unit(0, fid, slot, element="25", panel={"强化之力": 100})
            for fid, slot in ((2, 1), (3, 2), (4, 3), (5, 4))]
    other = _unit(0, 6, 5, element="24", panel={"强化之力": 100})
    engine = _engine([owner] + same + [other, _unit(1, 9, 0)])
    assert engine.statuses.has("0:1", "星月同辉")
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    assert engine.statuses.has("0:1", "元素共鸣")
    assert engine.statuses.has("0:2", "元素共鸣")
    assert engine.statuses.has("0:5", "元素共鸣")
    assert not engine.statuses.has("0:6", "元素共鸣")
    assert engine.powers[("0:1", "强化之力")] == 0
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    assert engine.units["0:1"].vigour == 250


def test_starmoon_exotic_boosts_vigour_and_grants_four_souls_after_400_vigour_ultimate():
    owner, result = _assemble(0, 1, 0, 7447, NOYA_MIXED, element="25")
    assert result["clauses"] == []
    allies = [_unit(0, fid, slot, element=element) for fid, slot, element in
              ((2, 1, "25"), (3, 2, "24"), (4, 3, "26"), (5, 4, "27"))]
    engine = _engine([owner] + allies + [_unit(1, 9, 0, hp=1000000)])
    assert engine.statuses.has("0:1", "星月异彩")
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    assert engine.units["0:1"].vigour == 450
    engine.units["0:1"].vigour = 400
    engine.execute(engine.units["0:1"], "ultimate", engine.skill_for(engine.units["0:1"], "ultimate"),
                   targets=["1:9"])
    assert engine.resources[0]["通灵之魂"]["value"] == 4


def test_kunwu_first_and_later_psychic_apply_resonance_then_war_intent():
    owner, result = _assemble(0, 1, 0, 7552, KUNWU_SAME,
                              element="23", panel={"强化之力": 100})
    assert result["clauses"] == []
    same = [_unit(0, fid, slot, element="23", panel={"强化之力": 100})
            for fid, slot in ((2, 1), (3, 2), (4, 3), (5, 4))]
    engine = _engine([owner] + same + [_unit(1, 9, 0)])
    assert engine.statuses.has("0:1", "创始合一")
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    assert engine.statuses.has("0:2", "元素共鸣")
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    boost = engine.statuses.get("0:1", "战意激增")
    assert boost is not None and boost.params["value"] == 4.0


def test_kunwu_kaichu_adds_all_three_effect_groups_only_when_alive_elements_suffice():
    owner, result = _assemble(0, 1, 0, 7552, KUNWU_MIXED, element="23")
    assert result["clauses"] == []
    allies = [_unit(0, fid, slot, element=element) for fid, slot, element in
              ((2, 1, "21"), (3, 2, "22"), (4, 3, "27"))]
    foes = [_unit(1, fid, slot, element="31") for fid, slot in ((9, 0), (8, 1), (7, 2))]
    engine = _engine([owner] + allies + foes)
    assert engine.statuses.has("0:1", "创始开初")
    for uid, points in (("1:9", 1000), ("1:8", 800), ("1:7", 500)):
        engine.add_counter(uid, "格挡之力", points, "测试")
    engine.trigger_psychic(0, "0:1", "测试", consumed=0)
    assert engine.statuses.get("0:1", "战意激增").params["value"] == 4.0
    assert engine.units["0:1"].shield == 650
    for uid in ("0:1", "0:2", "0:3", "0:4"):
        assert engine.statuses.get(uid, "暴击率提升").params["value"] == 1.0
        assert engine.statuses.get(uid, "暴伤提升").duration == {"unit": "完整回合", "left": 2}
    assert [engine.counter(uid, "格挡之力") for uid in ("1:9", "1:8", "1:7")] == [600, 400, 500]

    failed_owner, _ = _assemble(0, 11, 0, 7552, KUNWU_MIXED, element="23")
    insufficient_allies = [_unit(0, fid, slot, element=element) for fid, slot, element in
                           ((12, 1, "21"), (13, 2, "22"), (14, 3, "27"))]
    insufficient = _engine([failed_owner] + insufficient_allies + [_unit(1, 19, 0, element="31")])
    insufficient.units["0:13"].alive = False
    insufficient.units["0:14"].alive = False
    insufficient.trigger_psychic(0, "0:11", "测试", consumed=0)
    assert insufficient.statuses.get("0:11", "战意激增").params["value"] == 4.0
    assert insufficient.units["0:11"].shield == 0
    assert not insufficient.statuses.has("0:11", "暴击率提升")


def test_column_target_rule_passes_input_validation():
    """「攻击1纵列」解析出的 target_rule 要能通过输入校验（试用回归 trial-21/28/30 曾因此加载失败）。"""
    from aoqi_sim.model import normalize_input
    from aoqi_sim.skills import parse_skill
    from tests.sim.simbuild import make_input, make_unit
    attack = parse_skill("攻击1纵列精灵，合计造成300%攻击伤害")["attack"]
    unit = make_unit(0, 1, 0)
    unit["skills"]["ultimate"].update({k: attack[k] for k in ("count", "target_rule", "multiplier", "split_total")})
    normalize_input(make_input([unit, make_unit(1, 2, 0)]))
