"""通灵师第二批天命与状态规则（合成数据）。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.effects import PluginError, validate_effect
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = ROOT / "plugins"
PLUGIN_LIB = load_dir(str(PLUGIN_ROOT))
SOULS = {"0": {"通灵之魂": {"value": 10, "max": None}},
         "1": {"通灵之魂": {"value": 10, "max": None}}}
RESTRAINT = {"coeffs": {"21": {"22": 1.3}}, "weak": 0.7, "strong": 1.3}


def _engine(units, resources=None, restraint=None):
    for team in (0, 1):
        if not any(unit["team"] == team for unit in units):
            occupied = {unit["slot"] for unit in units if unit["team"] == team}
            slot = next(slot for slot in range(9) if slot not in occupied)
            units.append(make_unit(team, 900 + team, slot))
    scene = {"resources": resources or SOULS}
    if restraint is not None:
        scene["restraint"] = restraint
    eng = Engine(make_input(units, **scene), PLUGIN_LIB, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def _assembled_unit(team, fid, slot, race, legend, **fields):
    unit = make_unit(team, fid, slot, race_id=race, base_race_id=race, **fields)
    assemble_unit(unit, legend, set(), ())
    return unit


def _psychic(skill_id):
    return {"skill_id": skill_id, "spec": {"trigger": {}, "effect": {}, "rules": []}, "form": None}


def _souls(eng, team):
    return eng.resources[team]["通灵之魂"]["value"]


def test_job_count_cmp_counts_dead_roster_but_excludes_attached_units():
    owner = make_unit(0, 1, 0, job=24)
    speed = make_unit(0, 2, 1, job=21)
    attack = make_unit(0, 3, 2, job=22)
    attached_shield = make_unit(0, 4, 3, job=24, relation={"kind": "神使", "owner": "0:1"})
    eng = _engine([owner, speed, attack, attached_shield])
    ctx = {"team": 0, "units": eng.units}
    cmp_gte = {"left": ["神盾"], "op": "gte", "right": ["神速", "神攻"]}
    cmp_lt = {"left": ["神盾"], "op": "lt", "right": ["神速", "神攻"]}

    assert not matches({"team.job_count_cmp": cmp_gte}, ctx)
    assert matches({"team.job_count_cmp": cmp_lt}, ctx)

    dead_shield = make_unit(0, 5, 4, job=24)
    eng = _engine([owner, speed, attack, attached_shield, dead_shield])
    eng.units["0:5"].alive = False
    ctx = {"team": 0, "units": eng.units}
    assert matches({"team.job_count_cmp": cmp_gte}, ctx)


def test_serbena_second_psychic_selects_the_two_barrier_branches():
    text = ("后续通灵时，若己阵使用的神盾精灵数量大于等于神速与神攻精灵，则获得[逆鳞结界]"
            "（持续3个己阵完整回合），否则获得[獠牙结界]（持续3个己阵完整回合）")
    owner = _assembled_unit(0, 1, 0, 6701, text, job=24)
    eng = _engine([owner, make_unit(0, 2, 1, job=24), make_unit(0, 3, 2, job=21),
                   make_unit(0, 4, 3, job=22), make_unit(1, 9, 0)])
    eng.unit_counters[("0:1", "通灵次数")] = 2
    eng.fire("通灵", actor=eng.units["0:1"])
    assert eng.statuses.get("0:1", "逆鳞结界").duration == {"unit": "完整回合", "left": 3}
    assert not eng.statuses.has("0:1", "獠牙结界")

    owner = _assembled_unit(0, 11, 0, 6705, text, job=24)
    eng = _engine([owner, make_unit(0, 12, 1, job=21), make_unit(0, 13, 2, job=22),
                   make_unit(1, 19, 0)])
    eng.unit_counters[("0:11", "通灵次数")] = 2
    eng.fire("通灵", actor=eng.units["0:11"])
    assert eng.statuses.get("0:11", "獠牙结界").duration == {"unit": "完整回合", "left": 3}
    assert not eng.statuses.has("0:11", "逆鳞结界")


def test_serbena_barrier_selectors_and_hit_scaled_effects():
    text = ("后续通灵时，若己阵使用的神盾精灵数量大于等于神速与神攻精灵，则获得[逆鳞结界]"
            "（持续3个己阵完整回合），否则获得[獠牙结界]（持续3个己阵完整回合）")
    owner = _assembled_unit(0, 1, 0, 6701, text, job=4)
    front = make_unit(0, 2, 1, hp=10**8)
    attacker = make_unit(0, 3, 4, hp=10**8)
    back = make_unit(0, 4, 7, hp=10**8)
    enemies = [make_unit(1, 9, 0, hp=10**8, pa=500, ma=250),
               make_unit(1, 8, 1, hp=10**8, pa=300, ma=600),
               make_unit(1, 7, 2, hp=10**8, pa=590, ma=600)]
    eng = _engine([owner, front, attacker, back] + enemies)
    ctx = {"owner": eng.units["0:1"], "actor": eng.units["0:3"], "team": 0,
           "units": eng.units, "statuses": eng.statuses}
    assert select("敌阵双攻最高", {}, ctx, eng.units) == ["1:8"]
    assert select("攻击者同横排首位", {}, ctx, eng.units) == ["0:2"]

    eng.add_status("0:1", Status("逆鳞结界", "测试"), "测试")
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:2"],
             event_hit={"block": True, "multiplier": 2.0})
    assert eng.units["1:8"].hp == 10**8 - 1000000

    eng.add_status("0:1", Status("獠牙结界", "测试"), "测试")
    eng.fire("受击后", actor=eng.units["0:3"], target=eng.units["1:9"],
             event_hit={"critical": True, "multiplier": 3.5})
    assert eng.units["0:2"].shield == 1750000


def test_enemy_psychic_selector_requires_alive_god_psychic_data():
    units = [make_unit(0, 1, 0),
             make_unit(1, 9, 0, element="21", psychic=_psychic(800001)),
             make_unit(1, 8, 1, element="31", psychic=_psychic(800002)),
             make_unit(1, 7, 2, element="21"),
             make_unit(1, 6, 3, element="23", psychic=_psychic(800003))]
    eng = _engine(units)
    eng.units["1:6"].alive = False
    ctx = {"team": 0, "owner": eng.units["0:1"], "units": eng.units}
    assert select("敌阵神通灵师", {}, ctx, eng.units) == ["1:9"]


def test_diana_eight_soul_tier_grants_charm_to_enemy_god_psychics():
    header = "通灵时，根据消耗通灵之魂的数量获得额外效果：\n"
    tier = ("消耗8点及以上：令敌阵神通灵师获得[灵力迷惑]（持续1次出手，"
            "目标可消耗264点[抵抗之力]令该效果无效）")
    diana = make_unit(0, 1, 0, race_id=7190, base_race_id=7190)
    assembled = assemble_unit(diana, header + tier, set(), ())
    assert assembled["clauses"] == []

    eng = _engine([diana,
                       make_unit(1, 9, 0, element="21", psychic=_psychic(800020)),
                       make_unit(1, 8, 1, element="22", psychic=_psychic(800021)),
                       make_unit(1, 7, 2, element="23")])
    eng.powers[("1:9", "抵抗之力")] = 263
    eng.powers[("1:8", "抵抗之力")] = 264
    eng.fire("通灵", actor=eng.units["0:1"], event_psychic=8)
    assert eng.statuses.has("1:9", "灵力迷惑")
    assert eng.statuses.get("1:9", "灵力迷惑").duration == {"unit": "出手", "left": 1}
    assert not eng.statuses.has("1:8", "灵力迷惑")
    assert not eng.statuses.has("1:7", "灵力迷惑")
    assert eng.powers[("1:8", "抵抗之力")] == 0


def test_lady_grants_uncapped_revelation_stacks_at_most_three_times_per_round():
    text = "通灵后，获得1层[神命启示]（每个大回合可触发3次）"
    owner = _assembled_unit(0, 1, 0, 6964, text)
    eng = _engine([owner, make_unit(1, 9, 0)])
    for _ in range(4):
        eng.fire("通灵", actor=eng.units["0:1"])
    assert eng.statuses.stacks("0:1", "神命启示") == 3

    eng.round = 2
    eng.fire("通灵", actor=eng.units["0:1"])
    assert eng.statuses.stacks("0:1", "神命启示") == 4


def test_batch2_conditions_and_hit_scaled_effects_are_validated():
    valid = {"id": "验证", "name": "验证", "status": "待验证", "triggers": [
        {"when": "受击后", "if": {
            "team.job_count_cmp": {"left": ["神盾"], "op": "gte", "right": ["神速", "神攻"]},
            "event.blocked": True, "event.crit": True, "owner.target_same_row": True,
            }, "target": "攻击者同横排首位",
         "do": [{"effect": "加灵盾", "value_from_hit": {"multiplier_pct": 5000}}]}]}
    load_plugin(valid)
    valid["triggers"][0]["if"]["team.job_count_cmp"]["op"] = "eq"
    with pytest.raises(PluginError, match="team.job_count_cmp"):
        load_plugin(valid)

    assert validate_effect({"effect": "毁灭伤害", "value_from_hit": {"multiplier_pct": 5000}}, "测试")
    with pytest.raises(PluginError, match="multiplier_pct"):
        validate_effect({"effect": "毁灭伤害", "value_from_hit": {"倍率": 5000}}, "测试")


@pytest.mark.parametrize("stacks, expected", [(n, max(100, 1200 - n * 100)) for n in range(12)])
def test_divine_revelation_reduces_immune_power_cost(stacks, expected):
    target = make_unit(0, 1, 0, plugins=["词条:神命启示"])
    attacker = make_unit(1, 9, 0, hp=10**8)
    eng = _engine([target, attacker])
    eng.add_status("0:1", Status("免疫之力", "测试"), "测试")
    if stacks:
        eng.add_status("0:1", Status("神命启示", "测试", stacks=stacks), "测试")
    eng.add_counter("0:1", "格挡之力", 2000, "测试")

    eng.strike("1:9", "0:1", 6.0, "合成测试", applied_value=0)
    assert eng.counter("0:1", "格挡之力") == 2000 - expected


def test_divine_revelation_loses_one_layer_at_round_start_and_large_hit():
    owner = make_unit(0, 1, 0, plugins=["词条:神命启示"])
    eng = _engine([owner, make_unit(1, 9, 0)])
    eng.add_status("0:1", Status("神命启示", "测试", stacks=3), "测试")
    eng.begin_round(1)
    assert eng.statuses.stacks("0:1", "神命启示") == 2
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:1"],
             event_hit={"multiplier": 5.99})
    assert eng.statuses.stacks("0:1", "神命启示") == 2
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:1"],
             event_hit={"multiplier": 6.0})
    assert eng.statuses.stacks("0:1", "神命启示") == 1


def test_qingyun_status_is_spent_after_a_friendly_psychics_action():
    text = "令己阵通灵师通灵后，获得[欣欣蒸荣]（每个大回合可触发3次）"
    qingyun = _assembled_unit(0, 1, 0, 7094, text)
    psychic = make_unit(0, 2, 1)
    eng = _engine([qingyun, psychic, make_unit(1, 9, 0, hp=10**8)])
    for _ in range(4):
        eng.fire("通灵", actor=eng.units["0:2"], event_psychic=8)
    status = eng.statuses.get("0:2", "欣欣蒸荣")
    assert status is not None and status.charges == 3

    skill = dict(eng.units["0:2"].spec["skills"]["normal"], count=1)
    eng.execute(eng.units["0:2"], "normal", skill)
    assert eng.pending_extra.count(("0:1", "连携")) == 1
    assert eng.statuses.get("0:2", "欣欣蒸荣").charges == 2


def test_qingyun_status_revives_dead_qingyun_after_friendly_action():
    text = "令己阵通灵师通灵后，获得[欣欣蒸荣]（每个大回合可触发3次）"
    qingyun = _assembled_unit(0, 1, 0, 7094, text)
    psychic = make_unit(0, 2, 1)
    eng = _engine([qingyun, psychic, make_unit(1, 9, 0, hp=10**8)])
    eng.units["0:1"].alive = False
    eng.units["0:1"].hp = 0
    eng.add_status("0:2", Status("欣欣蒸荣", "测试", charges=1), "测试")

    skill = dict(eng.units["0:2"].spec["skills"]["normal"], count=1)
    eng.execute(eng.units["0:2"], "normal", skill)
    assert eng.units["0:1"].alive
    assert eng.units["0:1"].hp == min(1000000, eng.units["0:1"].max_hp)
    assert not eng.statuses.has("0:2", "欣欣蒸荣")


def test_confusion_redirects_each_independent_attack_to_self_but_not_replay():
    actor = make_unit(0, 1, 0, hp=10**8)
    enemy_a = make_unit(1, 9, 0, hp=10**8)
    enemy_b = make_unit(1, 8, 1, hp=10**8)
    eng = _engine([actor, enemy_a, enemy_b])
    eng.add_status("0:1", Status("灵力迷惑", "测试", duration={"unit": "出手", "left": 1}), "测试")
    hp_before = eng.units["0:1"].hp
    skill = dict(eng.units["0:1"].spec["skills"]["normal"], count=2)
    eng.execute(eng.units["0:1"], "normal", skill)
    assert eng.current_target_count == 2
    assert eng.current_targets == ["0:1", "0:1"]
    assert eng.units["0:1"].hp < hp_before
    assert eng.units["1:9"].hp == 10**8 and eng.units["1:8"].hp == 10**8
    assert not eng.statuses.has("0:1", "灵力迷惑")

    replay_actor = make_unit(0, 11, 0, hp=10**8)
    replay_enemy = make_unit(1, 19, 0, hp=10**8)
    replay_eng = _engine([replay_actor, replay_enemy])
    replay_eng.add_status("0:11", Status("灵力迷惑", "测试", duration={"unit": "出手", "left": 1}), "测试")
    replay_skill = dict(replay_eng.units["0:11"].spec["skills"]["normal"], count=1)
    replay_eng.execute(replay_eng.units["0:11"], "normal", replay_skill,
                       targets=["1:19"], judgments=[{"critical": False, "block": False,
                                                       "dodge": False}],
                       applied=[25], target_count=1)
    assert replay_eng.units["1:19"].hp == 10**8 - 25
    assert replay_eng.units["0:11"].hp == 10**8


def test_yushen_absorbs_souls_after_three_same_row_no_action_events_once():
    owner = _assembled_unit(0, 1, 4, 7131, "敌阵与自身同横排的精灵首次合计获得3次无法行动效果后，吸收敌阵3点通灵之魂")
    same_row_a = make_unit(1, 9, 1)
    same_row_b = make_unit(1, 8, 7)
    other_row = make_unit(1, 7, 0)
    resources = {"0": {"通灵之魂": {"value": 0, "max": None}},
                 "1": {"通灵之魂": {"value": 2, "max": None}}}
    eng = _engine([owner, same_row_a, same_row_b, other_row], resources=resources)

    for uid in ("1:9", "1:7", "1:8", "1:9", "1:8"):
        eng.fire("获得无法行动", actor=eng.units[uid], target=eng.units[uid])
    assert eng.counter("0:1", "御神同横排无法行动次数") == 4
    assert _souls(eng, 1) == 0 and _souls(eng, 0) == 2

    eng.change_resource(1, "通灵之魂", 5, "测试")
    eng.fire("获得无法行动", actor=eng.units["1:9"], target=eng.units["1:9"])
    assert _souls(eng, 1) == 5 and _souls(eng, 0) == 2


def test_jiehuang_extra_soul_loss_uses_remaining_resist_power():
    text = ("首次受到伤害后，获得2点通灵之魂；"
            "若自身拥有的[抵抗之力]大于等于132点，则额外降低敌阵2点通灵之魂")
    owner = _assembled_unit(0, 1, 0, 6699, text)
    eng = _engine([owner, make_unit(1, 9, 0)])
    eng.powers[("0:1", "抵抗之力")] = 132
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:1"], event_damage=1,
             event_hp_loss=1)
    assert _souls(eng, 0) == 12
    assert _souls(eng, 1) == 8
    eng.change_resource(1, "通灵之魂", 5, "测试")
    eng.change_resource(0, "通灵之魂", -2, "测试")
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:1"], event_damage=1,
             event_hp_loss=1)
    assert _souls(eng, 1) == 13 and _souls(eng, 0) == 10


def test_jiehuang_requires_resistance_threshold_on_the_first_damage_event():
    text = ("首次受到伤害后，获得2点通灵之魂；"
            "若自身拥有的[抵抗之力]大于等于132点，则额外降低敌阵2点通灵之魂")
    owner = make_unit(0, 1, 0, race_id=6699, base_race_id=6699)
    assembled = assemble_unit(owner, text, set(), ())
    assert assembled["clauses"] == []
    assert "精灵:6699:界皇首次受击降魂" in owner["plugins"]

    eng = _engine([owner, make_unit(1, 9, 0)])
    eng.powers[("0:1", "抵抗之力")] = 131
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:1"], event_damage=1,
             event_hp_loss=1)
    assert _souls(eng, 0) == 12 and _souls(eng, 1) == 10
    eng.powers[("0:1", "抵抗之力")] = 132
    eng.fire("受击后", actor=eng.units["1:9"], target=eng.units["0:1"], event_damage=1,
             event_hp_loss=1)
    assert _souls(eng, 0) == 12 and _souls(eng, 1) == 10


@pytest.mark.parametrize("race, text", [
    (6701, "后续通灵时，若己阵使用的神盾精灵数量大于等于神速与神攻精灵，则获得[逆鳞结界]（持续3个己阵完整回合），否则获得[獠牙结界]（持续3个己阵完整回合）"),
    (6964, "通灵后，获得1层[神命启示]（每个大回合可触发3次）"),
    (7094, "令己阵通灵师通灵后，获得[欣欣蒸荣]（每个大回合可触发3次）"),
    (7131, "敌阵与自身同横排的精灵首次合计获得3次无法行动效果后，吸收敌阵3点通灵之魂"),
    (6699, "首次受到伤害后，获得2点通灵之魂；若自身拥有的[抵抗之力]大于等于132点，则额外降低敌阵2点通灵之魂"),
    (7301, "完整出手后，每造成200%属性克制的攻击伤害，就降低敌阵1点通灵之魂"),
])
def test_batch2_spirit_texts_are_removed_from_unmodeled_clauses(race, text):
    unit = make_unit(0, 1, 0, race_id=race, base_race_id=race)
    result = assemble_unit(unit, text, set(), ())
    assert result["clauses"] == []


def test_7301_restrained_multiplier_uses_floor_and_does_not_carry_between_actions():
    text = "完整出手后，每造成200%属性克制的攻击伤害，就降低敌阵1点通灵之魂"
    owner = _assembled_unit(0, 1, 0, 7301, text, element="21", normal=2.5, hp=10**8)
    enemy = make_unit(1, 9, 0, element="22", hp=10**8)
    resources = {"0": {"通灵之魂": {"value": 0, "max": None}},
                 "1": {"通灵之魂": {"value": 10, "max": None}}}
    eng = _engine([owner, enemy], resources=resources, restraint=RESTRAINT)

    skill = dict(eng.units["0:1"].spec["skills"]["normal"], multiplier=2.5)
    eng.execute(eng.units["0:1"], "normal", skill, targets=["1:9"])
    assert _souls(eng, 1) == 9

    skill["multiplier"] = 1.5
    eng.execute(eng.units["0:1"], "normal", skill, targets=["1:9"])
    skill["multiplier"] = 0.5
    eng.execute(eng.units["0:1"], "normal", skill, targets=["1:9"])
    assert _souls(eng, 1) == 9
