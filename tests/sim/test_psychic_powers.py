"""通灵师第一批的生效通灵技条件与四种之力（合成数据）。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.effects import PluginError, apply_effect
from aoqi_sim.engine import Engine
from aoqi_sim import inputs
from aoqi_sim.plugins import TIMINGS, load_dir, load_plugin, matches
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = load_dir(str(ROOT / "plugins"))
ENTRY_IDS = set(pid for pid in LIBRARY if pid.startswith("词条:"))

SPIRITS = [
    (6631, 806631, "昆仑", "昆仑之力", 3,
     "大回合开始时，若己阵生效灵初昆仑的通灵技，则获得3点[昆仑之力]"),
    (6623, 806623, "昆仑", "昆仑之力", 1,
     "大回合开始时，若己阵生效灵初昆仑的通灵技，则获得1点[昆仑之力]（第1个大回合开始时，强化至获得2点[昆仑之力]）"),
    (6821, 806821, "无敌", "无敌之力", 2,
     "大回合开始时，若己阵生效灵初无敌的通灵技，则获得2点[无敌之力]"),
    (6809, 806809, "无敌", "无敌之力", 1,
     "大回合开始时，若己阵生效灵初无敌的通灵技，则获得1点[无敌之力]"),
    (7123, 807123, "伏妖", "伏妖之力", 1,
     "前3个大回合开始时，若己阵生效灵初伏妖的通灵技，则获得1点[伏妖之力]与3点[虚无之力]"),
    (7115, 807115, "伏妖", "伏妖之力", 1,
     "进入战斗时，若己阵生效灵初伏妖的通灵技，则获得1点[伏妖之力]与3点[虚无之力]"),
]


def _plugin(pid, when="出手前", condition=None, effect=None):
    return {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": when, "if": condition or {}, "target": "自身",
         "do": [effect or {"effect": "改计数", "name": "测试次数", "value": 1}]}]}


def _engine(owner_plugins=(), enemies=1, allies=0, active_psychic=None, owner_panel=None):
    owner = make_unit(0, 1, 0, hp=1000000, plugins=list(owner_plugins))
    if owner_panel:
        owner["panel"].update(owner_panel)
    units = [owner]
    for n in range(allies):
        units.append(make_unit(0, n + 2, n + 1, hp=1000000))
    for n in range(enemies):
        units.append(make_unit(1, n + 10, n, hp=1000000))
    scene = {"active_psychic": {"0": active_psychic, "1": None}}
    eng = Engine(make_input(units, **scene), LIBRARY, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    eng.begin_round(1)
    return eng


def _assemble_spirit(race, clause):
    unit = make_unit(0, 1, 0, race_id=race, base_race_id=race)
    assemble_unit(unit, clause, ENTRY_IDS, ())
    return unit


def test_active_psychic_condition_and_validation():
    plugin = _plugin("测试", condition={"team.active_psychic_in": [806631, 806623]})
    condition = load_plugin(plugin)["triggers"][0]["if"]
    context = {"team": 0, "scene": {"active_psychic": {"0": 806631, "1": None}}}
    assert matches(condition, context)
    assert not matches(condition, {"team": 0, "scene": {"active_psychic": {"0": 806821}}})
    assert not matches(condition, {"team": 0, "scene": {"active_psychic": {"0": None}}})
    for value in ([], [0], [806631, True], "806631", None):
        with pytest.raises(PluginError, match="team.active_psychic_in"):
            load_plugin(_plugin("测试", condition={"team.active_psychic_in": value}))


def test_active_psychic_inference_fills_unique_and_warns_when_ambiguous():
    scene = {"active_psychic": {"0": None, "1": None}}
    warnings = []
    units = [make_unit(0, 1, 0, psychic={"skill_id": 806631})]
    inputs._infer_active_psychics(units, scene, warnings)
    assert scene["active_psychic"]["0"] == 806631
    assert warnings == ["阵营0没有阵型代码，生效通灵技按唯一通灵师推定为 806631"]

    scene = {"active_psychic": {"0": None, "1": None}}
    warnings = []
    units = [make_unit(0, 1, 0, psychic={"skill_id": 806631}),
             make_unit(0, 2, 1, psychic={"skill_id": 806623})]
    inputs._infer_active_psychics(units, scene, warnings)
    assert scene["active_psychic"]["0"] is None
    assert warnings == ["阵营0有多位通灵师且没有阵型代码，生效通灵技未知"]
    assert not matches({"team.active_psychic_in": [806631]},
                       {"team": 0, "scene": scene})

    scene = {"active_psychic": {"0": 806809, "1": None}}
    warnings = []
    inputs._infer_active_psychics([make_unit(0, 1, 0, psychic={"skill_id": 806631})], scene, warnings)
    assert scene["active_psychic"]["0"] == 806809
    assert warnings == []


def test_report_and_formation_assembly_infer_missing_active_psychic(monkeypatch):
    def assemble(_src, units, *_args):
        for unit in units:
            if unit["team"] == 0:
                unit["psychic"] = {"skill_id": 806631}
        return {unit["uid"]: {} for unit in units}

    monkeypatch.setattr(inputs, "_assemble", assemble)
    monkeypatch.setattr(inputs, "_arena_adjust_plugins", lambda *_args, **_kwargs: [])
    src = {"skills": {"100": {"desc": "攻击1位精灵，造成100%伤害"},
                       "200": {"desc": "攻击1位精灵，造成200%伤害"}},
           "dictionary": {}, "restraint": None}
    def fighter(team, fid):
        return {"team_id": team, "fighter_id": fid, "race_id": 1, "name": "测试",
                "hp": 1000, "max_hp": 1000, "vigour": 0,
                "position": {"x": 0, "y": 0},
                "raw": {"nskill": 100, "uskills": 200, "shp": 0}}
    report = {"battle_id": "合成", "raw": {"or": {"team": [
        {"id": 0, "players": [{"hs": 0}]}, {"id": 1, "players": [{"hs": 0}]}]}},
        "fighters": [fighter(0, 1), fighter(1, 2)]}
    result, warnings = inputs.from_report(src, report, {}, scene={"active_psychic": {"0": None, "1": None}})
    assert result["scene"]["active_psychic"]["0"] == 806631
    assert "阵营0没有阵型代码，生效通灵技按唯一通灵师推定为 806631" in warnings

    monkeypatch.setattr(inputs, "decode", lambda _code: {"sc": {}})
    monkeypatch.setattr(inputs, "race_info", lambda _dictionary: {})
    monkeypatch.setattr(inputs, "pets_by_base", lambda _pets, _info: {})
    monkeypatch.setattr(inputs, "build_slots", lambda *_args: ([], []))
    monkeypatch.setattr(inputs, "_apply_formation_code", lambda *_args, **_kwargs: {
        "formation_code": {"hero_skill": None}, "element_skills": [], "unmodeled": []})
    enemy = make_unit(1, 2, 0, psychic={"skill_id": 807123})
    result, warnings = inputs.from_formation(src, "合成阵型码", {"pets": []},
                                             {"units": [enemy], "hero": None},
                                             scene={"active_psychic": {"0": None, "1": None}})
    assert result["scene"]["active_psychic"]["1"] == 807123
    assert "阵营1没有阵型代码，生效通灵技按唯一通灵师推定为 807123" in warnings


def test_limit_per_turn_validates_and_resets_after_complete_turn():
    data = _plugin("测试")
    data["triggers"][0]["limit"] = {"per_battle": 2, "per_turn": 1}
    assert load_plugin(data)["triggers"][0]["limit"] == {"per_battle": 2, "per_turn": 1}
    for limit in ({"per_turn": 0}, {"per_turn": True}, {"per_turn": 1, "unknown": 1}):
        data["triggers"][0]["limit"] = limit
        with pytest.raises(PluginError, match="limit"):
            load_plugin(data)

    eng = _engine(["词条:昆仑之力"], enemies=2)
    owner = eng.units["0:1"]
    eng.add_counter(owner.uid, "昆仑之力", 2, "测试")
    side, uid = eng.queue.take_turn()
    while side != 0:
        eng.end_turn(side)
        side, uid = eng.queue.take_turn()
    assert (side, uid) == (0, owner.uid)
    eng.fire("出手前", actor=owner)
    eng.fire("出手前", actor=owner)
    assert eng.counter(owner.uid, "昆仑之力") == 1
    eng.end_turn(side)
    eng.begin_round(2)
    side, uid = eng.queue.take_turn()
    while side != 0:
        eng.end_turn(side)
        side, uid = eng.queue.take_turn()
    assert (side, uid) == (0, owner.uid)
    eng.fire("出手前", actor=owner)
    assert eng.counter(owner.uid, "昆仑之力") == 0


@pytest.mark.parametrize("race,skill,name,entry,one,clause", SPIRITS)
def test_spirit_plugins_attach_power_entry_and_grant_expected_counters(race, skill, name, entry, one, clause):
    unit = _assemble_spirit(race, clause)
    spirit_id = "精灵:%d:%s" % (race, name)
    assert spirit_id in unit["plugins"]
    assert "词条:" + entry in unit["plugins"]
    plugin = LIBRARY[spirit_id]
    assert plugin["register"][0]["text"] == clause

    eng = Engine(make_input([unit, make_unit(1, 10, 0, hp=1000000)],
                            active_psychic={"0": skill, "1": None}),
                 LIBRARY, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    expected = {
        6631: [3, 6, 9, 12], 6623: [2, 3, 4, 5],
        6821: [2, 4, 6, 8], 6809: [1, 2, 3, 4],
        7123: [1, 1, 1, 1], 7115: [1, 1, 1, 1],   # 伏妖之力最多 1 点（试用 A2）
    }[race]
    for round_no, total in enumerate(expected, 1):
        eng.begin_round(round_no)
        assert eng.counter("0:1", entry) == total
        if race == 7123:
            assert eng.counter("0:1", "虚无之力") == min(round_no, 3) * 3
        elif race == 7115:
            assert eng.counter("0:1", "虚无之力") == 3

    inactive = Engine(make_input([unit, make_unit(1, 10, 0, hp=1000000)],
                                 active_psychic={"0": None, "1": None}),
                      LIBRARY, handlers={}, scene_handlers={})
    inactive.halt_on_end = False
    inactive.begin()
    for round_no in range(1, 5):
        inactive.begin_round(round_no)
    assert inactive.counter("0:1", entry) == 0


@pytest.mark.parametrize("key,value", [
    ("team.alive_lt_enemy", True), ("team.alive_lt_enemy", False),
    ("enemy.has_dead", True), ("enemy.has_dead", False),
])
def test_team_and_enemy_conditions_validate(key, value):
    load_plugin(_plugin("测试", condition={key: value}))
    for bad in (0, 1, "true", None):
        with pytest.raises(PluginError, match=key):
            load_plugin(_plugin("测试", condition={key: bad}))


def test_kunlun_power_consumes_once_per_complete_turn_only_when_outnumbered():
    eng = _engine(["词条:昆仑之力"], enemies=2, allies=0)
    owner = eng.units["0:1"]
    eng.add_counter(owner.uid, "昆仑之力", 2, "测试")
    eng.fire("出手前", actor=owner)
    assert eng.counter(owner.uid, "昆仑之力") == 1
    assert eng.statuses.has(owner.uid, "待发连携")
    eng.fire("出手前", actor=owner)
    assert eng.counter(owner.uid, "昆仑之力") == 1

    equal = _engine(["词条:昆仑之力"], enemies=1, allies=0)
    equal.add_counter("0:1", "昆仑之力", 1, "测试")
    equal.fire("出手前", actor=equal.units["0:1"])
    assert equal.counter("0:1", "昆仑之力") == 1
    assert not equal.statuses.has("0:1", "待发连携")


@pytest.mark.parametrize("dead,expected", [(False, "广域打击"), (True, "暴伤提升")])
def test_wudi_power_consumes_once_and_applies_the_correct_branch(dead, expected):
    eng = _engine(["词条:无敌之力"], enemies=2)
    owner = eng.units["0:1"]
    if dead:
        eng.units["1:10"].alive = False
    eng.add_counter(owner.uid, "无敌之力", 1, "测试")
    eng.fire("出手前", actor=owner)
    assert eng.counter(owner.uid, "无敌之力") == 0
    assert eng.statuses.has(owner.uid, expected)
    # 2026-12-03 Wave12 Batch A：暴击率提升 → 引擎原生[暴击蓄力]（按份消耗、每次出手最多吃一份、
    # 取数值最高的一份，见 engine._consume_critical_charge），不再是常驻暴击率加成。
    crit = eng.statuses.get(owner.uid, "暴击蓄力")
    assert crit is not None and crit.params["value"] == 0.5
    assert crit.charges == 1 and crit.max_stacks == 1
    # [暴击蓄力] 不写 duration（与 6510/307434 一致）：它按 charges 消耗，不按回合递减
    assert crit.duration is None
    if dead:
        assert eng.statuses.get(owner.uid, "暴伤提升").params["value"] == 0.4
        assert not eng.statuses.has(owner.uid, "广域打击")
    else:
        wide = eng.statuses.get(owner.uid, "广域打击")
        assert wide.params["value"] == 2
        assert wide.duration == {"unit": "出手", "left": 1}


def test_wide_attack_adds_targets_for_group_skills_but_not_single_or_replay_targets():
    eng = _engine(enemies=5)
    owner = eng.units["0:1"]
    group = dict(owner.spec["skills"]["normal"], count=3, multiplier=0.01)
    eng.add_status(owner.uid, Status("广域打击", "测试", duration={"unit": "出手", "left": 1},
                                     params={"value": 2}), "测试")
    eng.execute(owner, "normal", group)
    assert len(eng.current_targets) == 5
    assert len(set(eng.current_targets)) == 5
    assert not eng.statuses.has(owner.uid, "广域打击")

    single = _engine(enemies=5)
    actor = single.units["0:1"]
    single.add_status(actor.uid, Status("广域打击", "测试", duration={"unit": "出手", "left": 1},
                                        params={"value": 2}), "测试")
    single.execute(actor, "normal", dict(actor.spec["skills"]["normal"], count=1, multiplier=0.01))
    assert len(single.current_targets) == 1

    replay = _engine(enemies=5)
    actor = replay.units["0:1"]
    replay.add_status(actor.uid, Status("广域打击", "测试", duration={"unit": "出手", "left": 1},
                                        params={"value": 2}), "测试")
    replay.execute(actor, "normal", dict(actor.spec["skills"]["normal"], count=3, multiplier=0.01),
                   targets=["1:10", "1:11"], target_count=2)
    assert replay.current_targets == ["1:10", "1:11"]


def test_fuyao_power_applies_resistible_lock_after_survived_hit_and_consumes_point():
    eng = _engine(["词条:伏妖之力"], enemies=1)
    owner, attacker = eng.units["0:1"], eng.units["1:10"]
    eng.add_counter(owner.uid, "伏妖之力", 1, "测试")
    eng.fire("受击后", actor=attacker, target=owner, event_damage=1, event_hp_loss=1)
    lock = eng.statuses.get(attacker.uid, "灵力枷锁")
    assert lock.duration == {"unit": "出手", "left": 1}
    assert eng.powers[(attacker.uid, "抵抗之力")] == 0
    assert eng.counter(owner.uid, "伏妖之力") == 0          # 触发即扣点（试用 A：7115 只触发 1 次）
    eng.remove_status(attacker.uid, "灵力枷锁", "测试")
    eng.fire("受击后", actor=attacker, target=owner, event_damage=1, event_hp_loss=1)
    assert not eng.statuses.has(attacker.uid, "灵力枷锁")      # 没有点数不再触发

    resisted = _engine(["词条:伏妖之力"], enemies=1)
    target = resisted.units["0:1"]
    resisted.units["1:10"].panel["抵抗之力"] = 264
    resisted._refill_powers()
    resisted.add_counter(target.uid, "伏妖之力", 1, "测试")
    resisted.fire("受击后", actor=resisted.units["1:10"], target=target, event_damage=1, event_hp_loss=1)
    assert not resisted.statuses.has("1:10", "灵力枷锁")
    assert resisted.counter(target.uid, "伏妖之力") == 0     # 被抵抗之力抵消也扣点（未验证，按扣点处理）

    dead = _engine(["词条:伏妖之力"], enemies=1)
    dead_owner = dead.units["0:1"]
    dead_owner.alive = False
    dead.add_counter(dead_owner.uid, "伏妖之力", 1, "测试")
    dead.fire("受击后", actor=dead.units["1:10"], target=dead_owner, event_damage=1, event_hp_loss=1)
    assert not dead.statuses.has("1:10", "灵力枷锁")


def test_virtual_power_triggers_only_when_incapacitating_status_is_applied():
    eng = _engine(["词条:虚无之力"], enemies=1)
    eng.add_counter("0:1", "虚无之力", 1, "测试")
    target = eng.units["1:10"]
    outcome = eng.add_status(target.uid, Status("灵力枷锁", "测试", tags=("控制",)), "测试")
    assert outcome != "immune"
    assert eng.statuses.has(target.uid, "隐身")
    assert eng.statuses.get(target.uid, "隐身").duration == {"unit": "大回合", "left": 1}
    assert eng.counter("0:1", "虚无之力") == 0
    assert "获得无法行动" in TIMINGS


@pytest.mark.parametrize("counter,immune,resist", [(1, True, False), (1, False, True), (0, False, False)])
def test_virtual_power_is_not_spent_when_effect_is_blocked_or_empty(counter, immune, resist):
    eng = _engine(["词条:虚无之力"], enemies=1,
                  owner_panel={"抵抗之力": 264} if resist else None)
    owner, target = eng.units["0:1"], eng.units["1:10"]
    if resist:
        target.panel["抵抗之力"] = 264
        eng._refill_powers()
    if counter:
        eng.add_counter(owner.uid, "虚无之力", counter, "测试")
    if immune:
        eng.add_status(target.uid, Status("免控", "测试", params={"immune_tags": [["控制"]]}), "测试")
    status = Status("灵力枷锁", "测试", tags=("控制",))
    if resist:
        apply_effect(eng, {"effect": "加状态", "name": "灵力枷锁", "tags": ["控制"],
                           "duration": {"unit": "出手", "left": 1},
                           "cost": {"kind": "抵抗之力", "value": 264}}, [target.uid],
                     {"owner": owner, "team": 0}, "测试")
    else:
        eng.add_status(target.uid, status, "测试")
    assert not eng.statuses.has(target.uid, "隐身")
    assert eng.counter(owner.uid, "虚无之力") == counter


def test_psychic_soul_uses_successful_incapacitation_timing_first_then_later():
    psychic = {"skill_id": 807123,
               "spec": {"trigger": {"kind": "threshold", "n": 99},
                        "effect": {"clear": [], "shield": {"rate": 0}, "revive": {"rate": 0}},
                        "rules": [{"type": "敌方无法行动", "first": 4, "later": 2}]},
               "form": None}
    owner = make_unit(0, 1, 0, psychic=psychic)
    target = make_unit(1, 10, 0)
    eng = Engine(make_input([owner, target]), LIBRARY, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    eng.add_status(target["uid"], Status("灵力枷锁", "测试", tags=("控制",)), "测试")
    assert eng.resources[0]["通灵之魂"]["value"] == 4
    eng.fire("受击", actor=eng.units["0:1"], target=eng.units["1:10"])
    assert eng.resources[0]["通灵之魂"]["value"] == 4
    eng.add_status(target["uid"], Status("眩晕", "测试", params={"no_action": True}), "测试")
    assert eng.resources[0]["通灵之魂"]["value"] == 6


def _psychic_spec(skill_id):
    return {"skill_id": skill_id, "spec": {"rules": [{"type": "开战", "n": 1}],
            "trigger": {"kind": "period", "turns": 99},
            "effect": {"clear": [], "shield": {"rate": 0}, "revive": {"rate": 0}}}}


@pytest.mark.parametrize("active, bound", [(806898, ["0:1"]), (807115, ["0:2"]), (None, ["0:1", "0:2"])])
def test_only_active_psychic_master_binds(active, bound):
    """阵型代码选中的通灵技才生效；未知时全部绑定（试用 2026-10-07 B1/B2）。"""
    first, second = make_unit(0, 1, 0), make_unit(0, 2, 1)
    first["psychic"], second["psychic"] = _psychic_spec(806898), _psychic_spec("807115")
    eng = Engine(make_input([first, second, make_unit(1, 10, 0)], active_psychic={"0": active, "1": None}),
                 LIBRARY, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    assert sorted(api.owner_uid for api in eng.handler_bindings[:len(bound)]) == bound
    eng.begin()
    assert eng.resources[0]["通灵之魂"]["value"] == len(bound)       # 每位绑定的通灵师开战各收 1 点


@pytest.mark.parametrize("table", [{1: 0, 2: 2, 3: 5, 4: 8, 5: 12, "max": 5},
                                   {"1": 0, "2": 2, "3": 5, "4": 8, "5": 12, "max": 5}])
def test_action_count_table_accepts_json_string_keys(table):
    """昆仑收魂表：输入经 JSON 往返后键是字符串，也要按出手次数取值（试用 2026-10-07 C1 曾因此 0 收魂）。"""
    owner = make_unit(0, 1, 0)
    owner["psychic"] = {"skill_id": 806623, "spec": {"rules": [{"type": "出手次数表", "table": table}],
                        "trigger": {"kind": "threshold", "n": 99},
                        "effect": {"clear": [], "shield": {"rate": 0}, "revive": {"rate": 0}}}}
    eng = Engine(make_input([owner, make_unit(1, 10, 0)], active_psychic={"0": 806623, "1": None}),
                 LIBRARY, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    api = eng.handler_bindings[0]
    api.turn_actors = lambda team: ["0:1", "0:1"]       # 本完整回合合计出手 2 次 → 2 点
    eng.fire("完整回合结束", event_team=0)
    assert eng.resources[0]["通灵之魂"]["value"] == 2
