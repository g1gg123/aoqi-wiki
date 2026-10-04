"""处理器 race7534（风雪夜归·极）的单元测试，全部用合成数据。"""
import pytest

from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle(mine=None, contract=False):
    ji = mine or make_unit(1, 9, 0, race_id=7534, handlers=["handler:7534"], hp=1000)
    if mine is None:
        ji["skills"]["ultimate"]["id"] = 207534
    units = [make_unit(0, 1, 0, hp=10 ** 7), ji]
    if contract:
        units.append(make_unit(1, 10, 1, race_id=7397, relation={"kind": "契约", "owner": ji["uid"]}))
    eng = Engine(make_input(units), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def test_ultimate_grants_shield_and_actions():
    eng, ji = _battle()
    eng.begin_round(1)
    eng.execute(ji, "ultimate", ji.spec["skills"]["ultimate"])
    assert ji.shield == 1000                       # 自身 100% 基础生命值上限
    assert eng.pending_extra == [("1:9", "连携")]  # [连携]储备立刻被引擎换成 1 次额外出手
    assert eng.statuses.has("1:9", "回气储备")


@pytest.mark.parametrize("skill_id", [207532, 207533, 207534, 207535, 207536])
def test_only_own_ultimate_grants_rewards(skill_id):
    eng, ji = _battle(contract=True)
    eng.begin_round(1)
    ji.spec["skills"]["ultimate"]["id"] = skill_id
    skill = dict(ji.spec["skills"]["ultimate"], id=skill_id)
    eng.execute(ji, "ultimate", skill)
    assert ji.shield == 1000
    assert eng.pending_extra == [(ji.uid, "连携")]
    assert eng.statuses.has(ji.uid, "回气储备")
    assert eng.counter(ji.uid, "超杀灵盾") == 1


def test_borrowed_ultimate_does_not_grant_rewards_or_spend_limit():
    eng, ji = _battle(contract=True)
    eng.begin_round(1)
    borrowed = dict(ji.spec["skills"]["ultimate"], id=207397)
    for _ in range(4):
        eng.execute(ji, "ultimate", borrowed)
    assert ji.shield == 0
    assert eng.pending_extra == []
    assert not eng.statuses.has(ji.uid, "回气储备")
    assert eng.counter(ji.uid, "超杀灵盾") == 0
    ji.spec["skills"]["ultimate"]["id"] = 207535
    for _ in range(3):
        eng.execute(ji, "ultimate", dict(ji.spec["skills"]["ultimate"], id=207535))
        eng.clear_extra()
    assert ji.shield == 3000
    assert eng.counter(ji.uid, "超杀灵盾") == 3


def test_ultimate_effects_stop_after_three():
    eng, ji = _battle()
    eng.begin_round(1)
    extras = []
    for _ in range(4):
        eng.execute(ji, "ultimate", ji.spec["skills"]["ultimate"])
        extras.append([uid for uid, _kind in eng.pending_extra])
        eng.clear_extra()
    assert ji.shield == 3000                       # 第 4 次不再获得
    assert eng.counter("1:9", "超杀灵盾") == 3
    assert extras == [["1:9"], ["1:9"], ["1:9"], []]      # 第 4 次不再给[连携]


def test_ultimate_does_not_trigger_on_normal_attack():
    eng, ji = _battle()
    eng.begin_round(1)
    eng.execute(ji, "normal", ji.spec["skills"]["normal"])
    assert ji.shield == 0
    assert eng.pending_extra == []


def test_other_units_do_not_trigger_my_ultimate():
    eng, ji = _battle()
    eng.begin_round(1)
    other = eng.units["0:1"]
    eng.execute(other, "ultimate", other.spec["skills"]["ultimate"])
    assert ji.shield == 0


def test_legend_grants_fixed_damage_without_shield():
    eng, ji = _battle(contract=True)
    assert eng.statuses.get("1:9", "固伤提升").params["value"] == 2000
    assert ji.shield == 0                          # 灵盾只在超杀后获得


def test_life_supply_heals_on_later_rounds_only():
    eng, ji = _battle(contract=True)
    ji.hp = 400
    eng.begin_round(1)
    assert ji.hp == 400                            # 获得补给的本回合不回血
    assert eng.statuses.has("1:9", "生命补给")
    eng.begin_round(2)
    assert ji.hp == 650                            # 25% 基础生命值上限
    eng.begin_round(3)
    assert ji.hp == 900
    eng.begin_round(4)
    assert ji.hp == 1000                           # 生命上限封顶


def test_life_supply_stops_after_three_rounds():
    eng, ji = _battle(contract=True)
    eng.begin_round(1)
    eng.begin_round(2)
    eng.begin_round(3)
    assert eng.counter("1:9", "生命补给") == 3
    ji.hp = 100
    eng.begin_round(4)                             # 第 3 个大回合获得的补给此时结算
    assert ji.hp == 350
    eng.begin_round(5)                             # 第 4 个大回合开始不再获得，之后也不恢复
    assert ji.hp == 350


def test_unsupported_recorded_at_start():
    eng, _ = _battle()
    messages = "；".join(x["message"] for x in eng.unsupported_list)
    for item in ("契约精灵", "变身", "未找到契约精灵", "固伤提升/降低未发放"):
        assert item in messages
    assert all(x["source"] == "处理器 极 race7534" for x in eng.unsupported_list)


def test_full_run_smoke():
    eng, _ = _battle()
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)
