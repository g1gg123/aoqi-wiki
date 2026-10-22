"""重放驱动的通灵事件、昆吾（7560）[创始开初]/[创始合一] 与究（7319）「通灵后」（合成数据）。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.model import InputError
from aoqi_sim.plugins import PluginError, load_dir, load_plugin
from aoqi_sim.replay import psychic_events, replay
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, rec

SPIRITS = str(Path(__file__).resolve().parents[2] / "plugins" / "spirits")
FIRE, GRASS, WATER, VOID = "23", "21", "22", "27"
JIU_CLAUSE = "通灵后，恢复自身50%基础生命上限的生命值，获得暴击率永久提升20%与[暴伤提升·20%]（上述所有效果每个大回合可触发3次）"


# ---- 合成战报：代表事件（通灵触发）----

def consumption(prob, t=4, isse=True, proa=0):
    """消耗条目（目标 tn.rl[] 里的一条变化）。"""
    return {"path": "$/cn/rl/0", "kind": "buff_state_change",
            "raw": {"t": t, "prob": prob, "proa": proa, "isse": isse}}


def repr_event(index, epbi, changes=(), team=0, fighter=1):
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "representer_event",
            "execute_buffer_id": epbi,
            "source": {"team_id": team, "fighter_id": fighter},
            "targets": [{"kind": "representer", "team_id": team, "fighter_id": fighter,
                         "raw": {"tn": {}}}],
            "changes": list(changes), "raw": {}}


def psychic_battle(actions, pbid=220481):
    """带玩家层 ppbf（通灵 buffer）的最小战报；只有队伍 0 有通灵师。"""
    return {"battle_id": "synthetic", "team_speeds": [{"team_id": 0, "sp": 200}, {"team_id": 1, "sp": 100}],
            "raw": {"or": {"team": [{"id": 0, "players": [{"ppbf": {"pbid": pbid, "mp": 14, "cp": 0},
                                                            "cts": []}]},
                                    {"id": 1, "players": [{"cts": []}]}]}},
            "actions": actions}


# ---- 1. psychic_events ----

def test_psychic_events_matches_team_buffer_and_next_same_team_skill():
    records = [repr_event(1, 220481, [consumption(6)]),
               rec(2, (0, 1), 101, turn=2, regular=False),
               rec(3, (1, 2), 102, turn=1)]
    assert psychic_events(psychic_battle(records)) == {
        1: {"team": 0, "unit": "0:1", "consumed": 6, "nth": 1}}


def test_psychic_events_needs_the_team_psychic_buffer_id():
    assert psychic_events(psychic_battle([repr_event(1, 999, [consumption(6)])])) == {}


def test_psychic_events_needs_a_consumption_change():
    skill = rec(2, (0, 1), 101, turn=2, regular=False)
    assert psychic_events(psychic_battle([repr_event(1, 220481), skill])) == {}
    # isse 不为 true、proa 不为 0 或变化类型不是 t=4 的都不算通灵消耗
    for change in (consumption(6, isse=False), consumption(6, proa=2), consumption(6, t=2)):
        assert psychic_events(psychic_battle([repr_event(1, 220481, [change]), skill])) == {}


def test_psychic_events_counts_nth_per_team():
    records = [repr_event(1, 220481, [consumption(4)]), rec(2, (0, 1), 101, turn=2, regular=False),
               repr_event(3, 220481, [consumption(9)]), rec(4, (0, 1), 101, turn=3, regular=False)]
    events = psychic_events(psychic_battle(records))
    assert [(index, e["consumed"], e["nth"]) for index, e in sorted(events.items())] == [
        (1, 4, 1), (3, 9, 2)]


def test_psychic_events_uses_the_next_same_team_skill_and_reports_missing_one():
    records = [repr_event(1, 220481, [consumption(4)]), rec(2, (1, 2), 102, turn=1)]
    events = psychic_events(psychic_battle(records))
    assert events[1]["unit"] is None
    assert (events[1]["team"], events[1]["consumed"], events[1]["nth"]) == (0, 4, 1)
    assert any("通灵师" in text for text in events[1]["diagnostics"])


def test_psychic_events_second_team_buffer():
    actions = [repr_event(1, 5, [consumption(2, proa=0)], team=1, fighter=2),
               rec(2, (1, 2), 102, turn=1, regular=False)]
    report = psychic_battle(actions)
    report["raw"]["or"]["team"][1]["players"][0]["ppbf"] = {"pbid": 5, "mp": 12, "cp": 0}
    assert psychic_events(report) == {1: {"team": 1, "unit": "1:2", "consumed": 2, "nth": 1}}


# ---- 2. 重放：通灵时机、事件与计数 ----

def _handler(**hooks):
    """测试用处理器模块：hooks 为 {时机: 回调}，挂在 raceId 7 上。"""
    import types
    mod = types.ModuleType("h7")
    mod.RACE_IDS = (7,)

    def register(api):
        for timing, fn in hooks.items():
            api.on(timing, fn)
    mod.register = register
    return {7: mod}


def test_replay_fires_psychic_timing_and_counts():
    seen = []

    def on_psychic(api, ctx):
        seen.append((ctx["actor"].uid if ctx["actor"] else None, ctx["event_team"], ctx["owner"].uid))

    handler = _handler(**{"通灵": on_psychic})
    units = [make_unit(0, 1, 0, race_id=7, handlers=["handler:7"]), make_unit(0, 3, 1),
             make_unit(1, 2, 0, hp=10 ** 6)]
    records = [rec(1, (0, 1), 101, turn=1, queues={0: [3], 1: [2]}),
               repr_event(2, 220481, [consumption(6)]),
               rec(3, (0, 1), 101, turn=2, regular=False, queues={0: [3], 1: [2]}),
               rec(4, (1, 2), 102, turn=1, queues={0: [3], 1: []})]
    out = replay(make_input(units), psychic_battle(records), {}, handlers=handler)
    assert seen == [("0:1", 0, "0:1")]                           # 代表事件只触发一次
    events = [e for e in out["log"] if e["type"] == "通灵"]
    assert [(e["unit"], e["team"], e["consumed"], e["nth"]) for e in events] == [("0:1", 0, 6, 1)]
    assert out["psychic_events"] == [{"record": 2, "team": 0, "unit": "0:1", "consumed": 6, "nth": 1}]


def test_psychic_timing_is_a_known_timing():
    from aoqi_sim.plugins import TIMINGS

    assert "通灵" in TIMINGS
    for value in ("2", True, 1.5, {"gt": 1}, {"eq": 0}, {"eq": True}, {"gte": 0},
                  {"gte": 1, "lte": 2}, {}, [1]):
        with pytest.raises(PluginError, match="owner.psychic_nth"):
            load_plugin({"id": "x", "name": "x", "status": "待验证", "triggers": [
                {"when": "通灵", "if": {"owner.psychic_nth": value}, "target": "自身",
                 "do": [{"effect": "改计数", "name": "测试", "value": 1}]}]})


def test_psychic_nth_condition_reads_unit_counters():
    from aoqi_sim.plugins import matches, select
    from tests.sim.test_plugins import U

    owner = U("0:1", 0, 0)
    counters = {("0:1", "通灵次数"): 2}
    ctx = {"owner": owner, "unit_counters": counters, "team": 0}
    assert matches({"owner.psychic_nth": 2}, ctx)
    assert matches({"owner.psychic_nth": 1}, ctx)
    assert not matches({"owner.psychic_nth": 3}, ctx)
    assert matches({"owner.psychic_nth": {"gte": 2}}, ctx)
    assert not matches({"owner.psychic_nth": {"gte": 3}}, ctx)
    assert matches({"owner.psychic_nth": {"eq": 2}}, ctx)
    assert not matches({"owner.psychic_nth": {"eq": 1}}, ctx)
    assert not matches({"owner.psychic_nth": 1}, {"owner": owner})       # 没有计数器时按 0 计
    assert not matches({"owner.psychic_nth": 1}, {"unit_counters": counters})
    plugin = load_plugin({"id": "nth", "name": "第2次通灵起", "status": "待验证", "triggers": [
        {"when": "通灵", "if": {"owner.psychic_nth": {"gte": 2}}, "target": "自身",
         "do": [{"effect": "属性加成", "stat": "暴击率", "value": 0.2}]}]})
    assert select("自身", {}, ctx, {owner.uid: owner}) == ["0:1"]
    assert plugin["triggers"][0]["if"] == {"owner.psychic_nth": {"gte": 2}}
    first = load_plugin({"id": "first", "name": "首次通灵", "status": "待验证", "triggers": [
        {"when": "通灵", "if": {"owner.psychic_nth": {"eq": 1}}, "target": "自身",
         "do": [{"effect": "属性加成", "stat": "暴击率", "value": 0.2}]}]})
    assert first["triggers"][0]["if"] == {"owner.psychic_nth": {"eq": 1}}


def test_psychic_total_consumption_awards_each_threshold_once():
    from aoqi_sim.assemble import assemble_unit

    unit = make_unit(0, 1, 0)
    legend = ("通灵累计消耗24点通灵之魂后，获得[伤害提升·50%]；"
              "通灵累计消耗48点通灵之魂后，获得[受伤降低·20%]与[伤害提升·50%]")
    result = assemble_unit(unit, legend, set(), ())
    assert result["clauses"] == []
    engine = Engine(make_input([unit, make_unit(1, 2, 1)]), {})
    engine.begin()

    engine.trigger_psychic(0, "0:1", "测试", consumed=23)
    assert engine.psychic_total[0] == 23
    assert engine.statuses.get_all("0:1", "伤害提升") == []
    engine.trigger_psychic(0, "0:1", "测试", consumed=1)
    assert len(engine.statuses.get_all("0:1", "伤害提升")) == 1
    engine.trigger_psychic(0, "0:1", "测试", consumed=1)
    assert len(engine.statuses.get_all("0:1", "伤害提升")) == 1
    engine.trigger_psychic(0, "0:1", "测试", consumed=23)
    assert engine.psychic_total[0] == 48
    assert len(engine.statuses.get_all("0:1", "伤害提升")) == 2
    assert len(engine.statuses.get_all("0:1", "受伤降低")) == 1


def test_psychic_consumed_tier_uses_the_reported_amount_in_engine_context():
    unit = make_unit(0, 1, 0)
    legend = ("通灵时，根据消耗通灵之魂的数量获得额外效果：\n"
              "消耗4点及以上：自身获得[连击]")
    assert assemble_unit(unit, legend, set(), ())["clauses"] == []
    engine = Engine(make_input([unit, make_unit(1, 2, 1)]), {})
    engine.begin()

    engine.trigger_psychic(0, "0:1", "测试", consumed=3)
    assert engine.pending_extra == []
    engine.trigger_psychic(0, "0:1", "测试", consumed=4)
    assert engine.pending_extra == [("0:1", "连击")]
    engine.take_extra()
    engine.trigger_psychic(0, "0:1", "测试", consumed=8)
    assert engine.pending_extra == [("0:1", "连击")]


# ---- 3. 昆吾（7560）----

def kunwu_battle(mine, foes):
    """昆吾的单位处理器按 raceId 挂在单位输入上，这里只把注册表传给引擎解析它。"""
    engine = Engine(make_input(mine + foes), {}, handlers=load_handlers())
    engine.halt_on_end = False
    engine.begin()
    return engine


def kunwu_owner(element="22", race_id=7560, handler_race=None):
    unit = make_unit(0, 1, 0, hp=1000, element=element, race_id=race_id,
                     handlers=["handler:%d" % (handler_race or race_id)])
    unit["base_race_id"] = 7560
    unit["panel"]["强化之力"] = 200
    return unit


def ally(fid, slot, element):
    unit = make_unit(0, fid, slot, element=element, relation=None)
    unit["panel"]["强化之力"] = 200
    return unit


def foe(fid, slot, element=None, block=0.0):
    unit = make_unit(1, fid, slot, hp=10 ** 6, element=element, relation=None)
    unit["panel"]["格挡率"] = block
    unit["panel"]["强化之力"] = 200
    return unit


def psychic(engine, uid="0:1"):
    """重放里的一次通灵：先计数（本次时机里已含本次），再触发时机。"""
    engine.unit_counters[(uid, "通灵次数")] += 1
    engine.fire("通灵", actor=engine.units[uid], target=None, event_team=engine.units[uid].team)


def test_chuangshi_heyi_when_five_share_one_element():
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, FIRE), ally(4, 5, FIRE),
                           ally(5, 6, FIRE), ally(6, 7, FIRE)], [foe(9, 0)])
    assert engine.statuses.has("0:1", "创始合一")
    assert not engine.statuses.has("0:1", "创始开初")


def test_chuangshi_kaichu_when_four_elements_are_present_without_a_majority():
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS),
                           ally(4, 5, VOID)], [foe(9, 0)])
    assert engine.statuses.has("0:1", "创始开初")
    assert not engine.statuses.has("0:1", "创始合一")


def test_chuangshi_kaichu_needs_each_element_and_no_shared_majority():
    four = [kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS), ally(4, 5, VOID)]
    # 神无极换成神火：四属性不齐（缺神无极）且神火 2 位
    short = [kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS), ally(4, 5, FIRE)]
    assert not kunwu_battle(short, [foe(9, 0)]).statuses.has("0:1", "创始开初")
    many = four + [ally(5, 6, FIRE), ally(6, 7, FIRE), ally(7, 8, FIRE)]        # 神火 4 位
    assert not kunwu_battle(many, [foe(9, 0)]).statuses.has("0:1", "创始开初")


def test_kaichu_psychic_effects():
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS), ally(4, 5, VOID)],
                          [foe(9, 0, block=1.0), foe(10, 1, block=0.5), foe(11, 2, block=0.1)])
    assert [engine.counter(uid, "格挡之力") for uid in ("1:9", "1:10", "1:11")] == [600, 300, 60]
    owner = engine.units["0:1"]
    owner.hp = 400
    engine.begin_round(1)
    engine.fire("通灵", actor=owner, target=None, event_team=0)
    assert engine.statuses.get("0:1", "战意激增").params == {"value": 4.0}
    assert [engine.statuses.has(uid, "战意激增") for uid in ("0:2", "0:3", "0:4")] == [False] * 3
    assert owner.shield == 650                                     # 65% × 面板生命 1000
    for uid in ("0:1", "0:2", "0:3", "0:4"):
        crit = engine.statuses.get(uid, "暴击率提升")
        assert crit is not None and crit.params == {"value": 1.0}
        assert engine.statuses.get(uid, "暴伤提升").params == {"value": 1.0}
        assert crit.duration == {"unit": "完整回合", "left": 2}
    # 只削最多的 2 位；扣到 0 为止（300 - 400 → 0），第 3 位不动
    assert [engine.counter(uid, "格挡之力") for uid in ("1:9", "1:10", "1:11")] == [200, 0, 60]
    assert engine.statuses.has("1:9", "暴击率提升") is False       # 己阵全体不含敌阵


def test_kaichu_psychic_needs_three_alive_elements_for_the_shield():
    """[创始开初] 只保证开战四属性齐全；存活属性种类不足 3 种时只有[战意激增]。"""
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS), ally(4, 5, VOID)],
                          [foe(9, 0, block=1.0)])
    assert engine.statuses.has("0:1", "创始开初")
    engine.destroy("1:9", "0:4", 10 ** 6, "测试")
    engine.destroy("1:9", "0:3", 10 ** 6, "测试")
    owner = engine.units["0:1"]
    psychic(engine)
    assert engine.statuses.has("0:1", "战意激增")
    assert owner.shield == 0                                       # 只剩神水、神火 2 种
    assert not engine.statuses.has("0:2", "暴击率提升")
    assert engine.counter("1:9", "格挡之力") == 600


def test_kaichu_duration_ends_after_two_own_complete_turns():
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS), ally(4, 5, VOID)],
                          [foe(9, 0)])
    psychic(engine)
    engine.end_turn(1)
    assert engine.statuses.has("0:2", "暴击率提升")                 # 敌方完整回合不递减
    engine.end_turn(0)
    assert engine.statuses.has("0:2", "暴击率提升")
    engine.end_turn(0)
    assert not engine.statuses.has("0:2", "暴击率提升")


def heyi_team():
    """神水 5 位（含本体）→ 满足[创始合一]。"""
    return [kunwu_owner(), ally(2, 3, WATER), ally(3, 4, WATER), ally(4, 5, WATER), ally(5, 6, WATER)]


def test_heyi_first_psychic_grants_resonance_then_zhenyi():
    engine = kunwu_battle(heyi_team() + [ally(6, 7, FIRE)], [foe(9, 0)])
    assert engine.statuses.has("0:1", "创始合一") and not engine.statuses.has("0:1", "创始开初")
    psychic(engine)
    assert engine.statuses.has("0:2", "元素共鸣")                   # 同属性（神水）
    assert engine.statuses.has("0:5", "元素共鸣")
    assert not engine.statuses.has("0:6", "元素共鸣")               # 神火不同属性
    assert not engine.statuses.has("0:1", "元素共鸣")               # 「己阵所有与自身相同神属性的精灵」按不含自身处理（待验证）
    assert engine.powers[("0:2", "强化之力")] == 100                # [元素共鸣]消耗目标 100 点[强化之力]
    assert engine.counter("0:1", "通灵次数") == 1
    assert not engine.statuses.has("0:1", "战意激增")
    psychic(engine)                                             # 第 2 次通灵
    assert engine.statuses.get("0:1", "战意激增").params == {"value": 4.0}
    assert engine.powers[("0:2", "强化之力")] == 100                # 后续通灵不再消耗
    assert engine.counter("0:1", "通灵次数") == 2


def test_heyi_resonance_fails_without_enough_strength_power():
    engine = kunwu_battle(heyi_team(), [foe(9, 0)])
    engine.powers[("0:2", "强化之力")] = 99                      # 引擎按开战面板恢复过资源：直接改消耗池
    psychic(engine)
    assert not engine.statuses.has("0:2", "元素共鸣")
    assert engine.powers[("0:2", "强化之力")] == 99
    assert engine.statuses.has("0:3", "元素共鸣")                   # 其余同属性精灵照常获得


def test_no_statuses_when_neither_condition_holds():
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS)], [foe(9, 0)])
    psychic(engine)
    assert not engine.statuses.has("0:1", "创始开初")
    assert not engine.statuses.has("0:1", "创始合一")
    assert not engine.statuses.has("0:1", "战意激增")


def test_psychic_statuses_apply_to_skin_units():
    """皮肤（raceId 不同、本体 7560）共用同一处理器：装配侧按本体挂 7560，引擎按 base_race_id 回退绑定。"""
    engine = kunwu_battle([kunwu_owner(race_id=7564, handler_race=7560), ally(2, 3, FIRE),
                           ally(3, 4, GRASS), ally(4, 5, VOID)], [foe(9, 0)])
    assert engine.statuses.has("0:1", "创始开初")
    psychic(engine)
    assert engine.statuses.has("0:1", "战意激增")


def test_handler_base_race_ids_bind_skins_and_unknown_races_still_fail():
    from aoqi_sim.handlers import handler_for

    registry = load_handlers()
    skin = {"race_id": 7564, "base_race_id": 7560}
    assert handler_for(skin, registry) is registry[7560]
    assert handler_for({"race_id": 7560, "base_race_id": 7560}, registry) is registry[7560]
    assert handler_for({"race_id": 7564, "base_race_id": None}, registry) is None
    units = [make_unit(0, 1, 0, hp=1000, race_id=7564, base_race_id=7560, handlers=["handler:7564"]),
             make_unit(1, 2, 0, hp=10 ** 6)]
    engine = Engine(make_input(units), {}, handlers=registry)
    engine.halt_on_end = False
    engine.begin()
    assert [api.owner_uid for api in engine.handler_bindings] == ["0:1"]
    bad = make_unit(0, 1, 0, race_id=7565, base_race_id=7565, handlers=["handler:7565"])
    with pytest.raises(InputError, match="处理器 handler:7565 不存在"):
        Engine(make_input([bad, make_unit(1, 2, 0)]), {}, handlers=registry)


def test_psychic_effects_only_for_the_owner_actor():
    engine = kunwu_battle([kunwu_owner(), ally(2, 3, FIRE), ally(3, 4, GRASS), ally(4, 5, VOID)],
                          [foe(9, 0)])
    engine.fire("通灵", actor=engine.units["0:2"], event_team=0)
    assert not engine.statuses.has("0:1", "战意激增")


# ---- 4. 究（7319）「通灵后」----

def jiu_units():
    """究 + 一只敌人；普攻子句是 927319 的第 4 条，由子句翻译器装配。"""
    unit = make_unit(0, 1, 0, hp=1000, race_id=7319, element=WATER)
    unit["base_race_id"] = 7319
    unit["skills"]["normal"]["clauses"] = [JIU_CLAUSE]
    assemble_unit(unit, "", (), ())
    return [unit, make_unit(1, 2, 0, hp=10 ** 6)]


def jiu_engine(units=None):
    engine = Engine(make_input(units or jiu_units(), handlers={}), load_dir(SPIRITS))
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_jiu_clause_becomes_a_psychic_trigger():
    units = jiu_units()
    inline = [item for item in units[0]["plugins"] if isinstance(item, dict)]
    assert len(inline) == 1
    assert [item for item in units[0]["plugins"] if not isinstance(item, dict)] == ["精灵:5327:究"]
    trigger = load_plugin(inline[0]["plugin"])["triggers"][0]
    assert trigger["when"] == "通灵"
    assert trigger["if"] == {"actor.is_owner": True}
    assert trigger["target"] == "自身"
    assert trigger["limit"] == {"per_round": 3}
    assert trigger["do"] == [
        {"effect": "回血", "base_hp_rate": 0.5},
        # F 系列 S8 之后：「暴击率永久提升20%」是永久面板累加（属性加成），暴伤提升仍是状态
        {"effect": "属性加成", "stat": "暴击率", "value": 0.2},
        {"effect": "加状态", "name": "暴伤提升", "tags": ["灵初", "正面"], "max_stacks": 1,
         "params": {"value": 0.2}}]
    assert jiu_engine(units).units["0:1"].spec["plugins"] == units[0]["plugins"]


def test_jiu_psychic_heals_and_boosts_crit():
    engine = jiu_engine()
    owner = engine.units["0:1"]
    owner.hp = 200
    engine.fire("通灵", actor=owner, target=None, event_team=0)
    assert (owner.hp, owner.max_hp) == (700, 1000)
    # F 系列 S8 之后：暴击率按属性加成累加，每次通灵 +20%
    assert engine.statuses.get("0:1", "暴击率提升") is None
    assert abs(owner.mod("暴击率") - 0.2) < 1e-9
    assert engine.statuses.get("0:1", "暴伤提升").params == {"value": 0.2}
    assert engine.units["1:2"].hp == 10 ** 6


def test_jiu_heals_up_to_max_hp():
    engine = jiu_engine()
    owner = engine.units["0:1"]
    owner.hp = 900
    engine.fire("通灵", actor=owner, event_team=0)
    assert owner.hp == owner.max_hp


def test_jiu_triggers_three_times_per_round_and_resets_next_round():
    engine = jiu_engine()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    for _ in range(3):
        owner.hp = 200
        engine.fire("通灵", actor=owner, event_team=0)
        assert owner.hp == 700
    owner.hp = 200
    engine.fire("通灵", actor=owner, event_team=0)
    assert owner.hp == 200                                     # 同一大回合第 4 次不触发
    assert len([e for e in engine.log if e["type"] == "回血"]) == 3
    engine.begin_round(2)
    owner.hp = 200
    engine.fire("通灵", actor=owner, event_team=0)
    assert owner.hp == 700                                     # 新的大回合重新计数


def test_jiu_trigger_only_for_the_owner():
    engine = jiu_engine()
    engine.fire("通灵", actor=engine.units["1:2"], event_team=1)
    assert engine.units["0:1"].hp == 1000
    assert not engine.statuses.has("0:1", "暴击率提升")


# ---- 5. 词条与校验 ----

def test_crit_rate_status_is_known_and_the_full_plugin_dir_loads():
    from aoqi_sim.clauses import _STATUSES

    assert "暴击率提升" in _STATUSES
    assert "词条:元素共鸣" in load_dir(str(Path(__file__).resolve().parents[2] / "plugins"))


def test_skin_gets_base_handler_and_keeps_skill_clauses_translated():
    """皮肤（raceId 7564，本体 7560）在装配阶段就挂上本体处理器；处理器声明 TRANSLATE_SKILLS，技能子句照常翻译。"""
    from aoqi_sim.assemble import assemble_unit
    from aoqi_sim.handlers import load_handlers
    skill = {"id": 107565, "multiplier": 2.0, "count": 1, "kind_hint": "normal",
             "clauses": ["攻击敌阵极限战斗力最高1位精灵，造成200%攻击伤害", "出手后，获得[连击]"]}
    unit = make_unit(0, 1, 0, race_id=7564)
    unit["base_race_id"] = 7560
    unit["skills"] = {"normal": dict(skill), "ultimate": {"id": 207565, "clauses": []}}
    result = assemble_unit(unit, "", (), tuple(load_handlers()))
    assert unit["handlers"] == ["handler:7560"]
    assert any(isinstance(p, dict) and p["id"].startswith("子句:7564:normal") for p in unit["plugins"])
    assert not any("[连击]" in c for c in result["clauses"])
