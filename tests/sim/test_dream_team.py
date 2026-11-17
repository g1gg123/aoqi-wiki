"""通灵师收尾 B：灵初梦之队与[幻梦成真]（合成数据）。"""
from pathlib import Path

from aoqi_sim import assemble
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _apply_formation_code
from aoqi_sim.plugins import load_dir
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
LIB = load_dir(str(ROOT / "plugins"))
ENTRY_IDS = set(pid for pid in LIB if pid.startswith("词条:"))
DREAM_STATUS = "幻梦成真"
DREAM_TAG = "灵初梦之队"
GAIN_RULE = {"type": "回合内出手", "filter": {"tag": DREAM_TAG}, "n": 3,
             "extra_per": {"tag": DREAM_TAG, "no_status": DREAM_STATUS, "n": 1}}
PSYCHIC_TEXT = (
    "每集齐99点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的灵盾值"
    "（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次\n"
    "通灵之魂收集方式：\n1.己阵完整回合结束后，若有任意灵初梦之队精灵在完整回合内出手，获得3点通灵之魂，"
    "且每有1位未拥有[幻梦成真]的灵初梦之队精灵就额外获得1点通灵之魂")


def _unit(team, fid, slot, race, base=None, **fields):
    panel = fields.pop("panel", None)
    unit = make_unit(team, fid, slot, race_id=race, base_race_id=base or race, **fields)
    if panel:
        unit["panel"].update(panel)
    return unit


def _assembled(team, fid, slot, race, base=None, **fields):
    unit = _unit(team, fid, slot, race, base=base, **fields)
    assemble_unit(unit, "", ENTRY_IDS, ())
    return unit


def _engine(units, input_extra=None):
    units = list(units)
    for team in (0, 1):
        if not any(unit["team"] == team for unit in units):
            slot = next(slot for slot in range(9)
                        if slot not in {unit["slot"] for unit in units if unit["team"] == team})
            units.append(_unit(team, 990 + team, slot, 1))
    inp = make_input(units)
    if input_extra:
        for key, value in input_extra.items():
            if key == "scene":
                inp["scene"].update(value)
            else:
                inp[key] = value
    engine = Engine(inp, LIB, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _gain_dream(engine, uid):
    engine.add_status(uid, Status(DREAM_STATUS, "测试", max_stacks=1, tags=("灵初", "正面")), "测试")


def test_dream_team_members_use_base_race_and_gain_timing_translates():
    assert assemble.LINGCHU_DREAM_TEAM == (6471, 6496, 6501, 6510, 6506, 6491, 6486)
    skin = _assembled(0, 1, 0, 90001, base=6486)
    assert DREAM_TAG in skin["tags"]
    plugin_ids = [item if isinstance(item, str) else item["id"] for item in skin["plugins"]]
    assert any("6486" in plugin_id for plugin_id in plugin_ids)

    plugin, leftovers = translate_partial("获得[幻梦成真]后，获得[受伤降低·30%]",
                                           "legend", "子句:dream:gain")
    assert leftovers == []
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "获得状态后"
    assert trigger["if"] == {"event.status": DREAM_STATUS, "target.is_owner": True}


def test_dark_psychic_gives_frontmost_unmarked_member_then_refires_three_once():
    members = [_assembled(0, race, slot, race) for race, slot in
               ((6471, 8), (6496, 0), (6501, 1), (6510, 2), (6506, 3), (6491, 4), (6486, 5))]
    enemies = [_unit(1, 20 + i, i, 9000 + i) for i in range(4)]
    engine = _engine(members + enemies)
    _gain_dream(engine, "0:6496")
    dark = engine.units["0:6471"]
    refired = []
    original = engine.refire_status_gain

    def record(uid, name):
        refired.append(uid)
        return original(uid, name)
    engine.refire_status_gain = record
    dead_member = engine.units["0:6501"]
    dead_member.alive = False
    dead_member.hp = 0
    _gain_dream(engine, dead_member.uid)
    engine.judge.rng.sample = lambda population, count: list(population)[:count]

    expected = ["0:6510", "0:6506", "0:6491", "0:6486", "0:6471"]
    for uid in expected:
        engine.fire("通灵", actor=dark, event_team=0)
        assert engine.statuses.has(uid, DREAM_STATUS)
    assert engine.statuses.has("0:6496", DREAM_STATUS)
    assert len(refired) == 3
    assert len(set(refired)) == 3
    assert set(refired) <= {unit.uid for unit in engine.units.values() if unit.team == 0}
    assert dead_member.uid in refired
    assert "0:6471" not in refired

    engine.fire("通灵", actor=dark, event_team=0)
    assert len(refired) == 3


def test_dream_team_psychic_rule_collects_three_plus_each_unmarked_member():
    spec, gaps = parse_psychic(PSYCHIC_TEXT)
    assert gaps == []
    assert spec["rules"] == [GAIN_RULE]
    members = [_assembled(0, race, slot, race) for race, slot in
               ((6471, 0), (6496, 1), (6501, 2), (6510, 3), (6506, 4), (6491, 5), (6486, 6))]
    members[0]["psychic"] = {"skill_id": 806471, "spec": spec, "form": None}
    enemies = [_unit(1, 30, 0, 9000)]
    engine = _engine(members + enemies, {"scene": {"active_psychic": {"0": 806471, "1": None}}})
    _gain_dream(engine, "0:6471")
    _gain_dream(engine, "0:6496")
    engine.turn_actors[0].append("0:6501")
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 3 + 5

    engine.turn_actors[0].clear()
    engine.end_turn(0)
    assert engine.resources[0]["通灵之魂"]["value"] == 8


def test_status_gain_event_uses_receiver_and_retrigger_does_not_require_new_status():
    plugin = {"id": "测试:获得状态", "name": "状态获得", "status": "待验证", "triggers": [
        {"when": "获得状态后", "if": {"event.status": DREAM_STATUS, "target.is_owner": True},
         "target": "自身", "do": [{"effect": "改计数", "name": "状态获得次数", "value": 1}]}
    ]}
    unit = _unit(0, 1, 0, 5000, plugins=[{"id": plugin["id"], "plugin": plugin}])
    engine = _engine([unit, _unit(1, 2, 0, 5001)])
    _gain_dream(engine, "0:1")
    assert engine.counter("0:1", "状态获得次数") == 1
    engine.refire_status_gain("0:1", DREAM_STATUS)
    assert engine.counter("0:1", "状态获得次数") == 2


def test_dora_gain_grants_four_turn_defenses_and_counterattack_reduces_souls():
    dora = _assembled(0, 1, 0, 6486)
    foe = _unit(1, 2, 0, 7000)
    engine = _engine([dora, foe])
    _gain_dream(engine, "0:1")
    for name in ("受伤降低", "集中·全体", "极睿反制"):
        assert engine.statuses.has("0:1", name)
        assert engine.statuses.get("0:1", name).duration == {"unit": "对方完整回合", "left": 4}
    engine.change_resource(1, "通灵之魂", 8, "测试")
    engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["0:1"])
    assert engine.resources[1]["通灵之魂"]["value"] == 6


def test_psychic_member_behaviors_supercharge_shield_split_and_heart_revive():
    super = _assembled(0, 1, 0, 6510)
    engine = _engine([super, _unit(0, 2, 1, 9000), _unit(1, 3, 0, 9001)])
    _gain_dream(engine, "0:1")
    assert engine.statuses.has("0:1", "超级蓄能")
    for _ in range(3):
        engine.end_turn(0)
    assert engine.statuses.get("0:1", "回气储备").charges == 1
    assert engine.statuses.get("0:1", "暴击蓄力").params["value"] == 0.5
    assert engine.statuses.has("0:1", "待发连携")
    assert not engine.statuses.has("0:1", "超级蓄能")

    alchemist = _assembled(0, 10, 0, 6506, panel={"生命": 1000})
    ally = _unit(0, 11, 1, 9002, panel={"生命": 1000})
    dead = _unit(0, 12, 2, 9003, panel={"生命": 1000})
    foe = _unit(1, 13, 0, 9004)
    engine = _engine([alchemist, ally, dead, foe])
    engine.units["0:12"].alive = False
    engine.units["0:12"].hp = 0
    _gain_dream(engine, "0:10")
    assert engine.units["0:10"].shield == 1350
    assert engine.units["0:11"].shield == 1350
    assert engine.units["0:12"].shield == 0

    heart = _assembled(0, 20, 0, 6501, panel={"生命": 1000})
    weak = _unit(0, 21, 1, 9005, panel={"生命": 1000})
    fallen = _unit(0, 22, 2, 9006, panel={"生命": 1000})
    engine = _engine([heart, weak, fallen, _unit(1, 23, 0, 9007)])
    engine.units["0:21"].hp = 350
    engine.units["0:22"].alive = False
    engine.units["0:22"].hp = 0
    _gain_dream(engine, "0:20")
    engine.end_turn(0)
    assert engine.units["0:21"].hp == 750
    assert engine.units["0:22"].alive and engine.units["0:22"].hp == 400


def test_unlimited_dream_randomly_deals_destroy_damage_to_four_targets():
    king = _assembled(0, 1, 0, 6496, panel={"生命": 1000, "超物攻": 600, "超魔攻": 400})
    foes = [_unit(1, 10 + i, i, 8000 + i, hp=10000) for i in range(5)]
    engine = _engine([king] + foes)
    _gain_dream(engine, "0:1")
    assert engine.statuses.has("0:1", "无限幻梦")
    before = {u.uid: u.hp for u in engine.units.values() if u.team == 1}
    engine.end_turn(0)
    damaged = [u.uid for u in engine.units.values() if u.team == 1 and u.hp < before[u.uid]]
    assert len(damaged) == 4
    assert all(before[uid] - engine.units[uid].hp == 600 for uid in damaged)


def test_heart_ultimate_absorbs_one_soul_per_living_dream_member_up_to_five():
    for living, expected in ((3, 3), (7, 5)):
        heart = _assembled(0, 1, 0, 6501)
        races = (6471, 6496, 6510, 6506, 6491, 6486)
        team = [_assembled(0, i + 2, i + 1, race) for i, race in enumerate(races[:living - 1])]
        fillers = [_unit(0, 50 + i, 7 - living + i, 9100 + i) for i in range(7 - living)]
        units = [heart] + team + fillers + [_unit(1, 20, 0, 9000)]
        engine = _engine(units)
        engine.change_resource(1, "通灵之魂", 40, "测试")
        engine.current_kind = "ultimate"
        for _ in range(4):
            engine.fire("出手结算后", actor=engine.units["0:1"])
        assert engine.resources[1]["通灵之魂"]["value"] == 40 - expected * 3
        assert engine.resources[0]["通灵之魂"]["value"] == expected * 3


def test_hotblood_flame_uses_caster_attack_and_holder_side_turn_duration():
    hotblood = _assembled(0, 1, 0, 6491, panel={"超物攻": 1000, "超魔攻": 700})
    target = _unit(1, 2, 0, 9000, hp=10000)
    engine = _engine([hotblood, target])
    _gain_dream(engine, "0:1")
    flame = engine.statuses.get("1:2", "热血焚火")
    assert flame.params["source_uid"] == "0:1"
    assert flame.duration == {"unit": "对方完整回合", "left": 3}
    engine.remove_status("1:2", "热血焚火", "测试")
    engine.current_kind = "normal"
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert not engine.statuses.has("1:2", "热血焚火")
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.statuses.has("1:2", "热血焚火")

    engine.end_turn(1)
    assert engine.units["1:2"].hp == 9250
    assert engine.statuses.get("1:2", "热血焚火").duration["left"] == 3
    engine.end_turn(0)
    assert engine.statuses.get("1:2", "热血焚火").duration["left"] == 2


def test_king_counts_distinct_lingchu_or_advanced_debuffs_before_action():
    king = _assembled(0, 1, 0, 6496)
    engine = _engine([king, _unit(1, 2, 0, 9000)])
    for name, tags, source in (("腐蚀", ("负面", "灵初"), "甲"),
                               ("腐蚀", ("负面", "灵初"), "乙"),
                               ("封印", ("负面", "高级"), "甲"),
                               ("迟缓", ("负面",), "甲")):
        engine.add_status("0:1", Status(name, source, tags=tags), source)
    engine.fire("出手前", actor=engine.units["0:1"])
    assert engine.resources[0]["通灵之魂"]["value"] == 2


def test_king_ultimate_targets_empowered_unit_and_spends_110_power():
    """6496 超杀令赋能目标获得[回气储备]+[连携]；**110 点由赋能目标付**（r30 真机判读，2026-11-17）。

    王者自己的池一分不少，收件人的池 -110；收件人付不起时只发[连携]（见 test_l1_plugin_gaps.py 的反向锁）。
    """
    king = _assembled(0, 1, 0, 6496, panel={"强化之力": 200})   # 开战后 200 + 506496 的 220 = 420
    empowered = _unit(0, 2, 1, 9000)
    empowered["panel"]["强化之力"] = 150                        # 收件人要有池才付得起 110（r30 E2/E4 构型）
    inp = {"sources": {"formation_code": {"element_skills": [
        {"skill_id": 506496, "caster_uid": "0:1", "target_uid": "0:2"}]}}}
    king["plugins"].append({"id": "元素技:506496", "params": {"caster": "0:1"}})
    engine = _engine([king, empowered, _unit(1, 3, 0, 9001)], inp)
    king_pool_before = engine.powers[("0:1", "强化之力")]
    engine.current_kind = "ultimate"
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.powers[("0:1", "强化之力")] == king_pool_before   # 王者（持有者）不掏钱
    assert engine.powers[("0:2", "强化之力")] == 150 - 110          # 收件人付了 110
    assert engine.statuses.get("0:2", "回气储备").charges == 1
    assert engine.statuses.has("0:2", "待发连携")


def test_element_506496_tags_nonmember_and_removes_dream_from_member_on_round_two():
    for target_race, expected_tag in ((6486, True), (9000, False)):
        owner = _unit(0, 1, 0, target_race)
        caster = _unit(0, 2, 1, 6496)
        decoded = {"ps": [{"p": 0, "r": target_race}, {"p": 1, "r": 6496}],
                   "sc": {"h": {}, "ts": {"s": [{"i": 506496, "s": [{"p": 0}]}]}}}
        result = _apply_formation_code({}, "AQtest", decoded, [owner, caster], [], scene={})
        units = [_assembled(0, 1, 0, target_race), _assembled(0, 2, 1, 6496),
                 _unit(1, 3, 0, 9001)]
        assert (DREAM_TAG in units[0]["tags"]) is expected_tag
        units[0]["plugins"].extend(owner["plugins"])
        units[1]["plugins"].extend(caster["plugins"])
        engine = _engine(units, {"sources": {"formation_code": result["formation_code"]}})
        target = engine.units["0:1"]
        assert DREAM_TAG in target.tags
        if expected_tag:
            assert engine.powers[("0:1", "强化之力")] == 220
            assert not engine.statuses.has("0:1", DREAM_STATUS)
            _gain_dream(engine, "0:1")
            engine.begin_round(2)
            assert not engine.statuses.has("0:1", DREAM_STATUS)
        else:
            assert engine.powers[("0:1", "强化之力")] == 0
            assert engine.statuses.has("0:1", DREAM_STATUS)
            assert not engine.statuses.has("0:1", "超级蓄能")


def test_dora_hero_skill_gives_dream_to_last_two_when_five_members_are_fielded():
    from aoqi_sim.inputs import _add_dora_dream_hero_skill

    units = [_assembled(0, race, slot, race) for race, slot in
             ((6471, 0), (6496, 1), (6501, 2), (6510, 3), (6506, 4))]
    units += [_unit(1, 99, 0, 9000)]
    _add_dora_dream_hero_skill(306486, units)
    engine = _engine(units)
    assert engine.statuses.has("0:6506", DREAM_STATUS)
    assert not engine.statuses.has("0:6506", "超级蓄能")
    assert engine.statuses.has("0:6510", DREAM_STATUS)
    assert engine.statuses.has("0:6510", "超级蓄能")

    four = [_assembled(0, race, slot, race) for race, slot in
            ((6471, 0), (6496, 1), (6501, 2), (6510, 3))]
    _add_dora_dream_hero_skill(306486, four)
    engine = _engine(four + [_unit(1, 109, 0, 9009)])
    assert not any(engine.statuses.has(unit.uid, DREAM_STATUS)
                   for unit in engine.units.values() if unit.team == 0)
