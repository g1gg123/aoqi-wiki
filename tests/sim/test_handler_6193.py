"""处理器 race6193（[炫彩]鹤舞仙踪·秩序）的单元测试，全部用合成数据。

官方技能原文只有「领悟对手的所有增益效果，并加给自身」与「破击对手，气势冲天」这类
效果描述，没有可实现的数值，因此这里只核对处理器不虚构效果、复生生效、以及不支持项
只登记一次。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _battle(dragon=True, hp=1000):
    owner = make_unit(0, 1, 0, race_id=6193, handlers=["handler:6193"], hp=hp)
    eng = Engine(make_input([owner, make_unit(0, 10, 1, hp=1000), make_unit(1, 9, 0, hp=10 ** 7)],
                            rules={"restraint": "off"}), {})
    eng.halt_on_end = False                              # 逐个核对效果，不因全灭提前结束
    eng.begin()
    if dragon:                                           # 引擎按规则发放[龙尊权能]，这里只补上状态
        eng.add_status("0:1", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    return eng, eng.units["0:1"]


def _extra_state(eng, unit):
    """除生命与气势之外的可观测状态：灵盾、存活、状态名（出手骨架负责的部分不在此列）。"""
    return (unit.shield, unit.alive, list(eng.statuses.names(unit.uid)))


def test_legend_grants_two_revives_at_thirty_three_percent_base_hp():
    eng, me = _battle(dragon=False)
    revive = eng.statuses.get(me.uid, "死亡复生")
    assert revive.charges == 2 and revive.params["hp_rate"] == 0.33
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert me.alive and me.hp == 330                      # floor(1000 × 0.33)
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert me.alive and me.hp == 330
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert not me.alive                                   # 两次复生用尽


def test_death_revive_rate_uses_current_base_hp():
    eng, me = _battle(hp=2000)
    eng.destroy("1:9", me.uid, 10 ** 7, "测试")
    assert me.alive and me.hp == 660                      # floor(2000 × 0.33)


def test_skills_do_not_fabricate_effects():
    eng, me = _battle()
    eng.add_status("1:9", Status("敌方增益", "测试", tags=("正面",)), "测试")   # 敌阵的增益
    before_me, before_enemy = _extra_state(eng, me), _extra_state(eng, eng.units["1:9"])
    for kind in ("normal", "ultimate"):
        eng.execute(me, kind, me.spec["skills"][kind])
        eng.clear_extra()
        assert _extra_state(eng, me) == before_me          # 不凭空复制增益、不产生灵盾或额外出手
        assert _extra_state(eng, eng.units["1:9"]) == before_enemy
    assert not eng.statuses.has(me.uid, "敌方增益")
    assert eng.resources == {0: {}, 1: {}}                 # 不凭空改动阵营资源


def test_unsupported_reported_once_per_item_at_start():
    eng, me = _battle()
    messages = [item["message"] for item in eng.unsupported_list]
    assert len(messages) == len(set(messages)) == 8
    assert all(item["source"] == "处理器 鹤舞仙踪·秩序 race6193" for item in eng.unsupported_list)
    for word in ("领悟对手的所有增益效果", "破击对手", "异灵", "异灵追击", "克制", "秩序领域",
                 "非直接伤害", "满气势"):
        assert any(word in message for message in messages)
    for kind in ("normal", "ultimate"):
        eng.execute(me, kind, me.spec["skills"][kind])
    assert len(eng.unsupported_list) == 8                  # 只在开战登记一次，出手不再重复
