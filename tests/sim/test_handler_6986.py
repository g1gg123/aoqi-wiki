import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def battle():
    units = [make_unit(0, 1, 0, hp=1000000, normal=3.33, ultimate=6.66,
                       race_id=6986, tags=["龙尊"], handlers=["handler:6986"]),
             make_unit(0, 2, 3, hp=1000000), make_unit(1, 3, 0, hp=1000000)]
    engine = Engine(make_input(units), {})
    engine.begin()
    return engine


def test_ultimate_sequence_and_round_reset():
    engine = battle()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    for number in range(1, 5):
        engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"])
        assert engine.counter(owner.uid, "战意") == 4
        assert engine.peek_extra() == ((owner.uid, "连击") if number >= 3 else (None, None))
        engine.clear_extra()
    engine.begin_round(2)
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"])
    assert engine.counter(owner.uid, "战意") == 8
    assert engine.peek_extra() == (None, None)


def test_domain_once_per_unit_per_round_both_sides():
    engine = battle()
    engine.begin_round(1)
    for uid in ("0:1", "0:2", "1:3"):
        for _ in range(2):
            engine.fire("出手后", actor=engine.units[uid])
    assert engine.counter("0:1", "战意") == 3
    engine.fire("出手后")
    engine.end_turn(0)
    engine.fire("出手后", actor=engine.units["0:2"])
    assert engine.counter("0:1", "战意") == 3
    engine.begin_round(2)
    engine.fire("出手后", actor=engine.units["1:3"])
    assert engine.counter("0:1", "战意") == 4


def test_unending_accumulates_only_first_three_rounds():
    engine = battle()
    for number in range(1, 5):
        engine.begin_round(number)
        assert engine.counter("0:1", "战神不息") == min(number, 3)
        assert engine.queue.snapshot()[0].count("0:1") == 1 + min(number, 3)
        engine.end_round()


@pytest.mark.parametrize("kind,expected", [("normal", 150), ("ultimate", 50)])
def test_settled_vigour_after_normal_and_ultimate(kind, expected):
    # 合成单位没有灵初被动：普攻 = 50 基础 + 50 基础气势 + 50 技能；超杀清零后再得 50
    engine = battle()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    engine.execute(owner, kind, owner.spec["skills"][kind])
    assert owner.vigour == expected
    if kind == "normal":
        assert engine.counter(owner.uid, "本大回合超杀次数") == 0
        assert engine.counter(owner.uid, "战意") == 1
        assert engine.peek_extra() == (None, None)
    messages = [item["message"] for item in engine.unsupported_list]
    assert len(messages) == len(set(messages))
    for text in ("暴击蓄力", "决战之敌"):
        assert any(text in message for message in messages)


def test_combo_not_stacked_in_continuous_action():
    engine = battle()
    owner = engine.units["0:1"]
    engine.begin_round(1)
    engine.add_counter(owner.uid, "本大回合超杀次数", 2, "测试")
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"], extra="连击")
    assert engine.peek_extra() == (None, None)


def test_other_ultimate_does_not_grant_self_special_effects_or_vigour():
    engine = battle()
    engine.begin_round(1)
    owner = engine.units["0:1"]
    before = owner.vigour
    engine.execute(engine.units["0:2"], "ultimate", engine.units["0:2"].spec["skills"]["ultimate"])
    assert engine.counter(owner.uid, "战意") == 1
    assert owner.vigour == before
    assert engine.peek_extra() == (None, None)


def test_lingchu_passive_normal_gets_only_skill_vigour():
    from aoqi_sim.status import Status
    engine = battle()
    owner = engine.units["0:1"]
    engine.add_status(owner.uid, Status("灵初被动", "测试"), "测试")
    engine.begin_round(1)
    engine.execute(owner, "normal", owner.spec["skills"]["normal"])
    assert owner.vigour == 100                   # 灵初被动不加基础气势，只有技能的 50


@pytest.mark.parametrize("number", [1, 3])
def test_without_power_ultimate_domain_and_unending_do_not_trigger(number):
    engine = battle()
    engine.remove_status("0:1", "龙尊权能", "测试")
    engine.begin_round(1)
    owner = engine.units["0:1"]
    engine.add_counter(owner.uid, "本大回合超杀次数", number - 1, "测试")
    engine.execute(owner, "ultimate", owner.spec["skills"]["ultimate"])
    engine.fire("出手后", actor=engine.units["1:3"])
    assert engine.counter(owner.uid, "战意") == 0
    assert engine.counter(owner.uid, "战神不息") == 0
    assert engine.queue.snapshot()[0].count(owner.uid) == 1
    assert engine.peek_extra() == (None, None)
    assert owner.vigour == 50


@pytest.mark.parametrize("vigour,cost", [(100, 6), (50, 7)])
def test_edict_below_cost_does_not_trigger(vigour, cost):
    engine = battle()
    owner = engine.units["0:1"]
    owner.vigour, owner.hp = vigour, 10
    engine.add_counter(owner.uid, "战意", cost - 1, "测试")
    engine.end_turn(0)
    assert engine.counter(owner.uid, "战意") == cost - 1
    assert (owner.hp, owner.vigour) == (10, vigour)
    assert not engine.queue.immediate and engine.counter(owner.uid, "战斗狂潮") == 0


@pytest.mark.parametrize("vigour,cost", [(100, 6), (50, 7), (130, 6)])
def test_edict_spends_cost_heals_refills_and_grants_immediate(vigour, cost):
    engine = battle()
    owner = engine.units["0:1"]
    owner.vigour, owner.hp = vigour, 10
    engine.add_counter(owner.uid, "战意", cost + 2, "测试")
    engine.end_turn(0)
    assert engine.counter(owner.uid, "战意") == 2
    assert owner.hp == owner.max_hp and owner.vigour == max(100, vigour)
    assert engine.queue.immediate == [(0, owner.uid)]
    assert engine.counter(owner.uid, "战斗狂潮") == 1
    assert engine.queue.forced is None
    assert not any("涤世诏令" in e["message"] for e in engine.unsupported_list)


def test_edict_once_per_turn_and_frenzy_stacks():
    engine = battle()
    owner = engine.units["0:1"]
    owner.vigour = 100
    engine.add_counter(owner.uid, "战意", 20, "测试")
    engine.add_counter(owner.uid, "战斗狂潮", 1, "测试", cap=1)
    engine.end_turn(0)
    assert engine.counter(owner.uid, "战意") == 14
    assert engine.queue.immediate == [(0, owner.uid)]
    assert engine.counter(owner.uid, "战斗狂潮") == 2          # 狂潮可叠加


def test_field_counts_while_lei_dead():
    engine = battle()
    engine.halt_on_end = False
    lei = engine.units["0:1"]
    engine.sync_unit(lei.uid, hp=0)
    engine.begin_round(1)
    for u in engine.units.values():
        if u.uid != lei.uid:
            engine.fire("出手后", actor=u)
    assert engine.counter(lei.uid, "战意") == len(engine.units) - 1


def test_edict_only_own_side_and_dead_costs_ten_and_revives():
    engine = battle()
    engine.halt_on_end = False
    lei = engine.units["0:1"]
    engine.add_counter(lei.uid, "战意", 9, "测试")
    engine.end_turn(1)                                        # 敌方完整回合结束不兑换
    assert engine.counter(lei.uid, "战意") == 9
    engine.destroy("1:3", lei.uid, 10 ** 9, "测试")
    engine.end_turn(0)                                        # 阵亡时门槛 10，9 点不够
    assert not lei.alive and not engine.queue.immediate
    engine.add_counter(lei.uid, "战意", 3, "测试")
    engine.end_turn(0)
    assert engine.counter(lei.uid, "战意") == 2
    assert lei.alive and lei.hp == min(lei.max_hp, engine.base_hp(lei.uid))
    assert lei.vigour >= 100
    assert engine.queue.immediate == [(0, lei.uid)]
    assert engine.counter(lei.uid, "战斗狂潮") == 1          # 立即回合在前，狂潮保留


def test_frenzy_preserved_through_later_handler_immediate():
    from aoqi_sim.handlers import HandlerAPI
    engine = battle()
    engine.begin_round(1)
    engine.add_counter("0:1", "战斗狂潮", 1, "测试")
    api = HandlerAPI(engine, "0:2")
    def psychic(api, ctx):
        if ctx["event_team"] == 0:
            api.grant_extra_turn(0, "0:2", "完整回合后", "测试")
    api.on("完整回合结束", psychic)
    engine.handler_bindings.append(api)
    engine.end_turn(0)
    assert engine.counter("0:1", "战斗狂潮") == 1 and engine.queue.forced is None
    assert engine.queue.take_turn() == (0, "0:2")
    engine.handler_bindings.remove(api)
    engine.end_turn(0)
    assert engine.counter("0:1", "战斗狂潮") == 0 and engine.queue.forced == 0
    assert engine.queue.take_turn() == (0, "0:1")
    assert engine.queue.forced is None


def test_edict_psychic_then_own_regular_turn_end_to_end():
    from aoqi_sim.handlers import HandlerAPI
    engine = Engine(make_input([
        make_unit(0, 1, 0, hp=1000000, race_id=6986, tags=["龙尊"], handlers=["handler:6986"]),
        make_unit(0, 2, 3, hp=1000000), make_unit(1, 3, 0, hp=1000000),
        make_unit(1, 4, 3, hp=1000000)], max_rounds=1), {})
    api = HandlerAPI(engine, "0:2")
    def prepare(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 2:
            api.add_counter("0:1", "战意", 7 - api.counter("0:1", "战意"), "测试")
    # 先于雷判诏令补足战意，另一处理器在雷之后模拟第三回合通灵。
    api.on("完整回合结束", prepare)
    engine.handler_bindings.insert(0, api)
    psychic_api = HandlerAPI(engine, "0:2")
    def psychic(api, ctx):
        if ctx["event_team"] == 0 and api.turn_number(0) == 3:
            api.grant_extra_turn(0, "0:2", "完整回合后", "测试通灵")
    psychic_api.on("完整回合结束", psychic)
    engine.handler_bindings.append(psychic_api)
    out = engine.run()
    own = [(e["turn"], e["actor"], e["from_queue"]) for e in out["log"]
           if e["type"] == "出手" and e["actor"].startswith("0:")]
    assert own == [(1, "0:1", True), (2, "0:2", True), (3, "0:1", False),
                   (4, "0:2", False), (5, "0:1", True)]
    assert engine.counter("0:1", "战斗狂潮") == 0
    assert [e["actor"] for e in out["log"] if e["type"] == "出手"] == [
        "0:1", "1:3", "0:2", "0:1", "0:2", "0:1", "1:4"]
    spent = [e for e in out["log"] if e["type"] == "计数" and e["name"] == "战意"
             and e["before"] > e["after"]]
    assert [(e["turn"], e["before"], e["after"]) for e in spent] == [(2, 7, 1)]


def test_edict_uses_base_hp_and_configured_ult_threshold():
    engine = Engine(make_input([
        make_unit(0, 1, 0, hp=1000, race_id=6986, handlers=["handler:6986"],
                  initial={"max_hp": 2000, "hp": 100, "vigour": 100}),
        make_unit(1, 2, 0, hp=1000000)], rules={"ult_threshold": 150}), {})
    engine.add_counter("0:1", "战意", 7, "测试")
    engine.end_turn(0)
    assert engine.units["0:1"].hp == 1100
    assert engine.units["0:1"].vigour == 150
    assert engine.counter("0:1", "战意") == 0
    assert engine.queue.immediate == [(0, "0:1")]
