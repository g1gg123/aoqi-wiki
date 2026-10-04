"""处理器 race7148（[灵初]燎狮王者·龙炎）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit


def _battle():
    longyan = make_unit(1, 9, 0, race_id=7148, handlers=["handler:7148"], hp=10 ** 6)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), longyan]), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def test_ultimate_grants_lock_for_one_action():
    eng, longyan = _battle()
    eng.begin_round(1)
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    lock = eng.statuses.get("0:1", "灵力枷锁")
    assert lock is not None
    assert lock.duration == {"unit": "出手", "left": 1}
    assert "负面" in lock.tags
    eng.end_turn(0)                                # 目标方的一个完整回合结束
    assert eng.statuses.has("0:1", "灵力枷锁")      # 「出手」计法不在完整回合结束时递减


def test_lock_expires_after_one_action():
    eng, longyan = _battle()
    eng.begin_round(1)
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert eng.statuses.has("0:1", "灵力枷锁")
    enemy = eng.units["0:1"]
    eng.execute(enemy, "normal", enemy.spec["skills"]["normal"])   # 目标出手一次后到期
    assert not eng.statuses.has("0:1", "灵力枷锁")


def test_normal_attack_does_not_lock():
    eng, longyan = _battle()
    eng.begin_round(1)
    eng.execute(longyan, "normal", longyan.spec["skills"]["normal"])
    assert not eng.statuses.has("0:1", "灵力枷锁")


def test_other_units_do_not_lock_through_my_handler():
    eng, longyan = _battle()
    eng.begin_round(1)
    other = eng.units["0:1"]
    eng.execute(other, "ultimate", other.spec["skills"]["ultimate"])
    assert not eng.statuses.has("1:9", "灵力枷锁")


def test_lock_is_not_applied_to_own_team():
    eng, longyan = _battle()
    eng.begin_round(1)
    eng.execute(longyan, "ultimate", longyan.spec["skills"]["ultimate"])
    assert not eng.statuses.has("1:9", "灵力枷锁")


def test_hero_skill_values_come_from_input_not_handler():
    """英雄技的定值加成与增减伤是装配输入的一部分，处理器不重复实现。"""
    longyan = make_unit(1, 9, 0, race_id=7148, handlers=["handler:7148"], hp=1000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), longyan], heroes={"1": {
        "skill_id": 307148, "stats": 50000, "hp": 50000, "damage_up": 0.25, "damage_taken_down": 0.2}}), {})
    eng.halt_on_end = False
    eng.begin()
    assert eng.units["1:9"].max_hp == 51000        # 生命值提升 50000 点
    assert eng.units["1:9"].stat("超物攻") == 50600
    assert eng.units["1:9"].hero_up == 0.25 and eng.units["1:9"].hero_down == 0.2
    assert eng.units["1:9"].flat["伤害提升"] == eng.units["1:9"].flat["受伤减少"] == 0
    assert eng.units["0:1"].stat("超物攻") == 600   # 只有己阵


def test_unsupported_recorded_at_start():
    eng, _ = _battle()
    messages = "；".join(x["message"] for x in eng.unsupported_list)
    for item in ("受伤降低", "英雄技", "变身技", "生命上限"):
        assert item in messages
    assert all(x["source"] == "处理器 龙炎 race7148" for x in eng.unsupported_list)


def test_full_run_smoke():
    eng, _ = _battle()
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)
