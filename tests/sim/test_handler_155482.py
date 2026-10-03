"""处理器 race155482（极渊恶灵）的单元测试，全部用合成数据。

官方技能原文只有「请以挑战规则描述为准」，没有可实现的技能效果，因此这里只核对
处理器不虚构效果、技能编号与输入一致、以及不支持项只登记一次。
"""
from aoqi_sim.engine import Engine
from tests.sim.simbuild import make_input, make_unit

NORMAL_ID, ULTIMATE_ID = 115482, 215482      # 官方技能编号


def _battle(hp=1000, normal=1.0, ultimate=2.0):
    owner = make_unit(1, 9, 0, race_id=155482, handlers=["handler:155482"],
                      hp=hp, normal=normal, ultimate=ultimate)
    owner["skills"]["normal"]["id"] = NORMAL_ID
    owner["skills"]["ultimate"]["id"] = ULTIMATE_ID
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), owner], rules={"restraint": "off"}), {})
    eng.halt_on_end = False                  # 逐个核对效果，不因全灭提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def _extra_state(eng, unit):
    """除生命与气势之外的可观测状态：灵盾、存活、状态名（出手骨架负责的部分不在此列）。"""
    return (unit.shield, unit.alive, list(eng.statuses.names(unit.uid)))


def test_skills_are_unsupported_and_leave_no_fake_state():
    eng, evil = _battle()
    before_me, before_enemy = _extra_state(eng, evil), _extra_state(eng, eng.units["0:1"])
    assert eng.pending_extra == [] and not eng.statuses.names(evil.uid)
    for kind in ("normal", "ultimate"):
        eng.execute(evil, kind, evil.spec["skills"][kind])
        eng.clear_extra()
        assert _extra_state(eng, evil) == before_me          # 不凭空产生灵盾、状态或额外出手
        assert _extra_state(eng, eng.units["0:1"]) == before_enemy
    assert eng.resources == {0: {}, 1: {}}                   # 不凭空改动阵营资源


def test_unsupported_recorded_once_per_skill_at_start():
    eng, _ = _battle()
    messages = [item["message"] for item in eng.unsupported_list]
    assert len(messages) == len(set(messages)) == 2
    assert all(item["source"] == "处理器 极渊恶灵 race155482" for item in eng.unsupported_list)
    for text in ("普攻 115482", "超杀 215482", "请以挑战规则描述为准"):
        assert any(text in message for message in messages)
    evil = eng.units["1:9"]
    for kind in ("normal", "ultimate"):
        eng.execute(evil, kind, evil.spec["skills"][kind])
    assert len(eng.unsupported_list) == 2                    # 只在开战登记一次，出手不再重复


def test_handler_uses_the_input_skill_numbers():
    eng, evil = _battle()
    assert evil.spec["skills"]["normal"]["id"] == NORMAL_ID
    assert evil.spec["skills"]["ultimate"]["id"] == ULTIMATE_ID
    assert eng.current_kind is None
    eng.execute(evil, "ultimate", evil.spec["skills"]["ultimate"])
    assert eng.current_kind == "ultimate"                    # 出手骨架仍由引擎按输入执行
