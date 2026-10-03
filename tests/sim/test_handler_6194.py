"""处理器 race6194（[炫彩]鹤舞仙踪·秩序）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _battle(dragon=True, souls=0):
    """我方 0:1（本体）与 0:10；敌方 1:9，通灵之魂初值由参数给出。"""
    owner = make_unit(0, 1, 0, race_id=6194, handlers=["handler:6194"], hp=1000)
    eng = Engine(make_input([owner, make_unit(0, 10, 1, hp=1000), make_unit(1, 9, 0, hp=10 ** 7)],
                            resources={"0": {"通灵之魂": {"value": souls, "max": None}},
                                       "1": {"通灵之魂": {"value": souls, "max": None}}},
                            rules={"restraint": "off"}), {})
    eng.halt_on_end = False                              # 逐个核对效果，不因全灭提前结束
    eng.begin()
    if dragon:                                           # 引擎按规则发放[龙尊权能]，这里只补上状态
        eng.add_status("0:1", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    eng.units["1:9"].vigour = 50
    return eng, eng.units["0:1"], eng.units["1:9"]


def _souls(eng, team):
    return eng.resources[team]["通灵之魂"]["value"]


def test_legend_grants_two_revives_at_thirty_three_percent_base_hp():
    eng, me, _ = _battle(dragon=False)
    revive = eng.statuses.get(me.uid, "死亡复生")
    assert revive.charges == 2 and revive.params["hp_rate"] == 0.33
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert me.alive and me.hp == 330                      # floor(1000 × 0.33)
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert me.alive and me.hp == 330
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert not me.alive                                   # 两次复生用尽


def test_normal_and_ultimate_absorb_one_soul_and_ultimate_cuts_vigour():
    eng, me, enemy = _battle()
    for expected in (1, 2, 3):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
        assert _souls(eng, 1) == 0 and _souls(eng, 0) == expected   # 吸收：敌阵减 1、己阵加 1
        assert enemy.vigour == 0                                    # 出手后令目标减少气势 100 点（引擎下限为 0）
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    assert _souls(eng, 1) == 0 and _souls(eng, 0) == 4              # 普攻也吸收 1 点


def test_ultimate_pre_action_grants_spirit_buff_once_per_battle():
    eng, me, _ = _battle()
    assert not eng.statuses.has(me.uid, "异灵强化")
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    buff = eng.statuses.get(me.uid, "异灵强化")
    assert buff is not None and buff.duration == {"unit": "大回合", "left": 1}
    assert eng.counter(me.uid, "异灵强化授予") == 1
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert eng.counter(me.uid, "异灵强化授予") == 1        # 每次战斗只授予 1 次
    eng.end_round()
    assert not eng.statuses.has(me.uid, "异灵强化")        # 持续 1 个大回合


def test_spirit_buff_requires_dragon_power_and_ultimate():
    eng, me, _ = _battle(dragon=False)
    eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert not eng.statuses.has(me.uid, "异灵强化")
    assert eng.counter(me.uid, "异灵强化授予") == 0
    eng, me, _ = _battle()
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    assert not eng.statuses.has(me.uid, "异灵强化")        # 「出手前」只在超杀生效
    assert eng.counter(me.uid, "异灵强化授予") == 0


def test_other_units_and_empty_target_do_not_trigger_owner_effects():
    eng, me, _ = _battle(souls=5)
    mate = eng.units["0:10"]
    eng.execute(mate, "ultimate", mate.spec["skills"]["ultimate"])
    assert _souls(eng, 1) == 5 and _souls(eng, 0) == 5    # 同伴出手不吸魂
    eng.current_kind = "ultimate"
    eng.fire("出手结算后", actor=me, target=None)          # 没有目标：不降气势，仍然吸魂
    assert eng.units["1:9"].vigour == 50
    assert _souls(eng, 1) == 4 and _souls(eng, 0) == 6


def test_unsupported_reported_once_per_item_at_start():
    eng, _, _ = _battle()
    messages = [item["message"] for item in eng.unsupported_list]
    assert len(messages) == len(set(messages)) == 6
    assert all(item["source"] == "处理器 鹤舞仙踪·秩序 race6194" for item in eng.unsupported_list)
    for word in ("异灵", "异灵追击", "克制", "秩序领域", "非直接伤害", "满气势"):
        assert any(word in message for message in messages)
    me = eng.units["0:1"]
    for _ in range(2):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
    assert len(eng.unsupported_list) == 6                  # 只在开战登记一次，出手不再重复
