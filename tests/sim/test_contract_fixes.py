"""契约、极天命与倾心永恋的回归测试，只使用合成数据。"""
import copy

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.inputs import _assemble, from_report
from aoqi_sim.plugins import PluginError, load_dir, load_plugin
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_linked_units import fighter, raw_record, report, source


@pytest.mark.parametrize("team", [0, 1])
@pytest.mark.parametrize("same_slot", [False, True])
def test_report_contract_relation_and_source(team, same_slot):
    owner_id, contract_id = (2188, 2162) if team == 0 else (900, 925)
    record = raw_record(owner_id, sppl={"id": contract_id}) if team == 0 else raw_record(owner_id, sepi=contract_id)
    battle = report(fighter(team, owner_id, 6982, 0, 0),
                    fighter(team, contract_id, 6982, 0 if same_slot else 1, 0, vigour=0))
    raws = {owner_id: record} if team == 0 else {}
    opponent = {"records": {str(owner_id): record}} if team == 1 else None
    inp, _ = from_report(source(), battle, raws, opponent=opponent)
    contract = inp["units"][1]
    assert contract["relation"] == {"kind": "契约", "owner": "%d:%d" % (team, owner_id)}
    assert inp["sources"]["contracts"] == [{"owner": "%d:%d" % (team, owner_id), "contract": contract["uid"]}]


def test_absent_contract_and_minus_one():
    inp, warnings = from_report(source(), report(fighter(1, 900, 6982, 0, 0)), {},
                                opponent={"records": {900: raw_record(900, sepi=-1)}})
    assert inp["sources"]["contracts"] == []
    assert not any("契约精灵" in warning for warning in warnings)
    inp, warnings = from_report(source(), report(fighter(0, 2188, 6982, 0, 0),
                                                fighter(1, 2162, 6982, 1, 0)),
                                {2188: raw_record(2188, sppl={"id": 2162})})
    assert inp["sources"]["contracts"] == []
    assert "队 0 单位 2188 的契约精灵 2162 不在战报中" in warnings


def test_same_slot_high_vigour_contract_cannot_become_owner():
    inp, _ = from_report(source(), report(fighter(0, 2188, 6982, 0, 0, vigour=0),
                                         fighter(0, 2162, 6982, 0, 0, vigour=100)),
                         {2188: raw_record(2188, sppl={"id": 2162})})
    assert inp["units"][0]["relation"] is None
    assert inp["units"][1]["relation"] == {"kind": "契约", "owner": "0:2188"}


LOVE_BEFORE = ("出手前，根据当前大回合出手的次数获得额外效果：第1次：令攻击目标减少气势100点"
               "（目标可消耗165点[抵抗之力]令该效果无效）；第2次及以上：获得[伤害提升·100%]（持续1次出手）")
LOVE_AFTER = "出手后，获得2点通灵之魂，并降低敌阵4点通灵之魂"


def _love_bonus(actor):
    """倾心永恋「第2次及以上」的加成：独立乘区「技能增伤」（trial-22），不并入普通伤害提升。"""
    return actor.zone_mods().get("技能增伤", {}).get("伤害提升", 0) + actor.mod("伤害提升")


@pytest.mark.parametrize("race", [7108, 8108])
@pytest.mark.parametrize("sid,kind", [(107109, "normal"), (207109, "ultimate")])
def test_love_second_action_bonus_expires_and_round_resets(race, sid, kind):
    skill = {"id": sid, "multiplier": 2.0, "clauses": [LOVE_BEFORE, LOVE_AFTER], "kind_hint": kind}
    love = make_unit(0, 1, 0, hp=10 ** 8, race_id=race, skill_book={str(sid): skill})
    src = {"dictionary": {str(race): {"groupRaceId": 7042}}}
    unmodeled = _assemble(src, [love], (), load_handlers())
    eng = Engine(make_input([love, make_unit(1, 2, 0, hp=10 ** 8)]), load_dir("plugins"))
    eng.halt_on_end = False
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    observed = []
    from aoqi_sim.handlers import HandlerAPI
    observer = HandlerAPI(eng, actor.uid)
    observer.on("出手前", lambda api, ctx: observed.append(_love_bonus(actor)))
    eng.handler_bindings.append(observer)
    judgment = [{"critical": False, "block": False, "hit": True}]
    damages = []
    for extra in (None, "连击"):
        damages.extend(eng.execute(actor, kind, skill, targets=["1:2"], judgments=judgment, extra=extra))
        assert _love_bonus(actor) == 0
    assert observed == [0, 1.0]
    assert damages[1] == damages[0] * 2
    assert eng.counter(actor.uid, "本大回合出手次数") == 2
    assert any("第1次" in text for text in unmodeled[actor.uid]["clauses"])
    assert not any("通灵之魂" in text for text in unmodeled[actor.uid]["clauses"])
    assert not any("第2次及以上" in text for text in unmodeled[actor.uid]["clauses"])
    eng.begin_round(2)
    eng.execute(actor, kind, skill, targets=["1:2"], judgments=judgment)
    assert observed == [0, 1.0, 0]


@pytest.mark.parametrize("sid,kind", [(107043, "normal"), (207043, "ultimate")])
def test_love_base_skill_book_second_action_bonus(sid, kind):
    before = ("出手前，根据当前大回合出手的次数获得额外效果：\n"
              "第1次：令攻击目标减少气势100点（目标可消耗165点[抵抗之力]令该效果无效）")
    second = "第2次及以上：获得[伤害提升·100%]（持续1次出手）"
    after = "出手后，获得2点通灵之魂，并降低敌阵4点通灵之魂"
    attack = "攻击目标所在横排最后1位精灵，造成200%攻击伤害"
    skill = {"id": sid, "multiplier": 2.0, "clauses": [before, second, after, attack],
             "kind_hint": kind}
    base = make_unit(0, 1, 0, hp=10 ** 8, race_id=7042, skill_book={str(sid): skill})
    unmodeled = _assemble({"dictionary": {"7042": {"groupRaceId": 7042}}},
                          [base], (), load_handlers())

    spirit_id = "精灵:7108:倾心永恋"
    assert base["plugins"].count(spirit_id) == 1
    assert not any(item.get("id") == "子句:7042:%s:2" % sid
                   for item in base["plugins"] if isinstance(item, dict))
    spirit = load_dir("plugins")[spirit_id]
    matching_bonuses = [trigger for trigger in spirit["triggers"]
                        if trigger["if"].get("skill.id") == sid
                        and any(effect.get("effect") == "加状态" and effect.get("name") == "伤害提升"
                                for effect in trigger["do"])]
    assert len(matching_bonuses) == 1

    eng = Engine(make_input([base, make_unit(1, 2, 0, hp=10 ** 8)]), load_dir("plugins"))
    eng.halt_on_end = False
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    observed = []
    from aoqi_sim.handlers import HandlerAPI
    observer = HandlerAPI(eng, actor.uid)
    observer.on("出手前", lambda api, ctx: observed.append(_love_bonus(actor)))
    eng.handler_bindings.append(observer)
    judgment = [{"critical": False, "block": False, "hit": True}]
    first = eng.execute(actor, kind, skill, targets=["1:2"], judgments=judgment)[0]
    second_damage = eng.execute(actor, kind, skill, targets=["1:2"], judgments=judgment)[0]
    assert observed == [0, 1.0]
    assert second_damage == first * 2
    assert not any("第2次及以上" in text for text in unmodeled[actor.uid]["clauses"])
    # 第 4 批之后：「第1次：令攻击目标减少气势100点（目标可消耗165点[抵抗之力]…）」已能翻译
    # （G1-2：补上「攻击目标」作为降气势的对象 + 抵抗之力 cost），不再进未建模清单。
    assert not any("第1次" in text for text in unmodeled[actor.uid]["clauses"])
    assert not any("通灵之魂" in text for text in unmodeled[actor.uid]["clauses"])

    eng.begin_round(2)
    eng.execute(actor, kind, skill, targets=["1:2"], judgments=judgment)
    assert observed == [0, 1.0, 0]


def test_love_bonus_counts_only_psychic_skill_actions():
    """精灵试用 trial-22：本大回合先用 207042（通灵前超杀）再用 107043，后者没有加成；
    同回合再用 107043 才有。「出手的次数」只数这几个技能的出手。"""
    plain = {"id": 207042, "multiplier": 1.0, "kind_hint": "ultimate"}
    psychic = {"id": 107043, "multiplier": 2.0, "kind_hint": "normal",
               "clauses": ["第2次及以上：获得[伤害提升·100%]（持续1次出手）"]}
    base = make_unit(0, 1, 0, hp=10 ** 8, race_id=7042,
                     skill_book={"207042": plain, "107043": psychic})
    _assemble({"dictionary": {"7042": {"groupRaceId": 7042}}}, [base], (), load_handlers())
    eng = Engine(make_input([base, make_unit(1, 2, 0, hp=10 ** 8)]), load_dir("plugins"))
    eng.halt_on_end = False
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    observed = []
    from aoqi_sim.handlers import HandlerAPI
    observer = HandlerAPI(eng, actor.uid)
    observer.on("出手前", lambda api, ctx: observed.append(_love_bonus(actor)))
    eng.handler_bindings.append(observer)
    judgment = [{"critical": False, "block": False, "hit": True}]
    eng.execute(actor, "ultimate", plain, targets=["1:2"], judgments=judgment)
    eng.execute(actor, "normal", psychic, targets=["1:2"], judgments=judgment)
    eng.execute(actor, "normal", psychic, targets=["1:2"], judgments=judgment)
    assert observed == [0, 0, 1.0]
    eng.begin_round(2)
    eng.execute(actor, "normal", psychic, targets=["1:2"], judgments=judgment)
    assert observed == [0, 0, 1.0, 0]


def test_skill_action_count_condition_validation():
    good = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [{
        "when": "出手前", "if": {"owner.actions_round_gte": {"gte": 1, "skills": [107043]}},
        "target": "自身", "do": [{"effect": "伤害提升", "value": 1}]}]}
    load_plugin(good)
    for bad in ({"gte": 1}, {"gte": -1, "skills": [1]}, {"gte": 1, "skills": []},
                {"gte": 1, "skills": ["1"]}, {"gte": 1, "skills": [1], "x": 1}):
        plugin = copy.deepcopy(good)
        plugin["triggers"][0]["if"]["owner.actions_round_gte"] = bad
        with pytest.raises(PluginError):
            load_plugin(plugin)


def test_all_action_kinds_count_and_unrelated_skill_has_no_love_bonus():
    skill = {"id": 107109, "multiplier": 2.0}
    love = make_unit(0, 1, 0, race_id=7108, hp=10 ** 8, skill_book={"107109": skill})
    _assemble({}, [love], (), load_handlers())
    eng = Engine(make_input([love, make_unit(1, 2, 0, hp=10 ** 8)]), load_dir("plugins"))
    eng.halt_on_end = False
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    for kind, extra in (("normal", None), ("ultimate", None), ("other", "连击")):
        eng.execute(actor, kind, {"id": 123, "multiplier": 1.0}, targets=["1:2"], extra=extra)
    assert eng.counter(actor.uid, "本大回合出手次数") == 3
    assert eng.counter(actor.uid, "本大回合超杀次数") == 1
    assert not any(item.get("effect") == "加状态" and item.get("name") == "伤害提升" for item in eng.log)
    eng.begin_round(2)
    assert eng.counter(actor.uid, "本大回合出手次数") == 0
    assert eng.counter(actor.uid, "本大回合超杀次数") == 0


@pytest.mark.parametrize("value", [-1, True, 1.5, "1"])
def test_action_count_condition_rejects_invalid_values(value):
    plugin = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [{
        "when": "出手前", "if": {"owner.actions_round_gte": value}, "target": "自身",
        "do": [{"effect": "伤害提升", "value": 1}]}]}
    with pytest.raises(PluginError):
        load_plugin(plugin)


def test_action_count_condition_accepts_zero_and_rejects_unknown_fields():
    plugin = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [{
        "when": "出手前", "if": {"owner.actions_round_gte": 0}, "target": "自身",
        "do": [{"effect": "伤害提升", "value": 1}]}]}
    assert load_plugin(plugin)["triggers"][0]["if"]["owner.actions_round_gte"] == 0
    plugin["triggers"][0]["if"]["owner.unknown_count"] = 1
    with pytest.raises(PluginError, match="未知条件"):
        load_plugin(plugin)
