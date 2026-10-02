"""处理器 race6228（[神运]天宪王者·秩序）的单元测试，全部用合成数据。"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

_HERO_ID = 306228                # 英雄技：技能效果由携带该英雄技的单位代为结算


def _owner():
    return make_unit(0, 1, 0, race_id=6228, handlers=["handler:6228"], hp=1000)


def _hero(hp=0):
    return {"skill_id": _HERO_ID, "stats": 0, "hp": hp}


def _souls(value):
    return {"0": {}, "1": {"通灵之魂": {"value": value, "max": None}}}


def _battle(hero=True, dragon=True, souls=20, hp=1000, mates=1, mates_hp=1000):
    """我方 0:1（本体）与若干同伴；敌方 1:9、1:8，通灵之魂初值由参数给出。"""
    owner = _owner()
    owner["panel"]["生命"] = hp
    units = [owner] + [make_unit(0, 10 + n, n + 1, hp=mates_hp) for n in range(mates)]
    units += [make_unit(1, 9, 0, hp=10 ** 7), make_unit(1, 8, 1, hp=10 ** 7)]
    eng = Engine(make_input(units, heroes={"0": _hero() if hero else None, "1": None},
                            resources=_souls(souls)), {})
    eng.halt_on_end = False                              # 逐个核对效果，不因全灭提前结束
    eng.begin()
    if dragon:                                           # 引擎按规则发放[龙尊权能]，这里只补上状态
        eng.add_status("0:1", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    return eng


def _kill(eng, uid):
    """按引擎的死亡流程打死我方单位，触发「首次死亡」。"""
    eng.destroy("1:9", uid, 10 ** 7, "测试")


def _spent(eng):
    """已降低的通灵之魂点数（初值 20）。"""
    return 20 - eng.resources[1]["通灵之魂"]["value"]


def test_ultimate_grants_combo_souls_and_vigour_every_time():
    eng = _battle()
    me = eng.units["0:1"]
    for expected in (17, 14, 11):
        eng.execute(me, "ultimate", me.spec["skills"]["ultimate"])
        assert eng.resources[1]["通灵之魂"]["value"] == expected
        assert eng.units["0:10"].vigour == 100            # 气势未满者获得 50 点
        assert eng.pending_extra == [("0:1", "连击")]
        eng.clear_extra()                                 # 额外出手（连击）在下一次核对前清空
    assert eng.counter("0:1", "英雄技降魂") == 0


@pytest.mark.parametrize("actor_uid,kind", [("0:10", "ultimate"), ("1:9", "ultimate"), ("0:1", "normal")])
def test_other_actions_do_not_trigger_ultimate_effects(actor_uid, kind):
    eng = _battle()
    actor = eng.units[actor_uid]
    eng.execute(actor, kind, actor.spec["skills"][kind])
    assert eng.resources[1]["通灵之魂"]["value"] == 20    # 降魂只在自己超杀时
    assert eng.units["0:1"].vigour == (50 if actor_uid != "0:1" else 100)   # 加气势只给己阵气势未满者
    assert [uid for uid, _kind in eng.pending_extra] == (["0:1"] if actor_uid == "0:1" else [])


def test_owner_normal_attack_grants_combo_only_not_souls_or_vigour():
    eng = _battle()
    me = eng.units["0:1"]
    eng.execute(me, "normal", me.spec["skills"]["normal"])
    assert eng.pending_extra == [("0:1", "连击")]
    assert eng.resources[1]["通灵之魂"]["value"] == 20
    assert eng.units["0:10"].vigour == 50


def test_hero_skill_counts_each_dead_ally_once():
    eng = _battle(dragon=False, mates=2)
    _kill(eng, "0:10")
    assert _spent(eng) == 3 and eng.counter("0:1", "英雄技降魂") == 1
    _kill(eng, "0:10")                                    # 同一单位再次死亡不再降魂
    assert _spent(eng) == 3 and eng.counter("0:1", "英雄技降魂") == 1
    _kill(eng, "0:11")
    assert _spent(eng) == 6 and eng.counter("0:1", "英雄技降魂") == 2


def test_hero_skill_stops_after_four_ally_deaths():
    eng = _battle(dragon=False, mates=4)
    for uid in ("0:10", "0:11", "0:12", "0:13"):
        _kill(eng, uid)
    assert _spent(eng) == 12 and eng.counter("0:1", "英雄技降魂") == 4
    _kill(eng, "0:1")                                     # 第五位阵亡：全阵可触发 4 次，不再降魂
    assert _spent(eng) == 12 and eng.counter("0:1", "英雄技降魂") == 4


@pytest.mark.parametrize("hero", [True, False])
def test_hero_skill_requires_the_hero_skill_in_input(hero):
    eng = _battle(hero=hero, dragon=False)
    _kill(eng, "0:10")
    assert _spent(eng) == (3 if hero else 0)
    assert eng.counter("0:1", "英雄技降魂") == (1 if hero else 0)


def test_enemy_death_and_empty_target_do_not_reduce_souls():
    eng = _battle()
    eng.fire("首次死亡", actor=eng.units["0:1"], target=eng.units["1:9"])   # 敌阵死亡不计
    eng.fire("首次死亡", actor=eng.units["0:1"], target=None)
    assert _spent(eng) == 0 and eng.counter("0:1", "英雄技降魂") == 0


def test_legend_grants_two_revives_at_thirty_three_percent_base_hp():
    eng = _battle(dragon=False)
    me = eng.units["0:1"]
    revive = eng.statuses.get(me.uid, "死亡复生")
    assert revive.charges == 2 and revive.params["hp_rate"] == 0.33
    _kill(eng, me.uid)
    assert me.alive and me.hp == 330                      # floor(1000 × 0.33)
    assert eng.statuses.get(me.uid, "死亡复生").charges == 1
    _kill(eng, me.uid)
    assert me.alive and me.hp == 330
    assert not eng.statuses.has(me.uid, "死亡复生")
    _kill(eng, me.uid)
    assert not me.alive                                   # 两次复生用尽


def test_two_owners_have_independent_revives_without_hero_skill():
    first = _owner()
    second = make_unit(0, 2, 1, race_id=6228, handlers=["handler:6228"], hp=1000)
    eng = Engine(make_input([first, second, make_unit(1, 9, 0, hp=10 ** 7)], resources=_souls(20)), {})
    eng.halt_on_end = False
    eng.begin()
    for uid in ("0:1", "0:2"):
        assert eng.statuses.get(uid, "死亡复生").charges == 2
    eng.fire("首次死亡", actor=eng.units["1:9"], target=eng.units["0:2"])
    assert _spent(eng) == 0                               # 未携带英雄技：不结算技能效果
    assert eng.counter("0:1", "英雄技降魂") == 0


def test_unsupported_reported_once_per_item_at_start():
    eng = _battle()
    messages = [item["message"] for item in eng.unsupported_list]
    assert len(messages) == len(set(messages)) == 5
    assert all(item["source"] == "处理器 天宪王者·秩序 race6228" for item in eng.unsupported_list)
    for word in ("反弹伤害", "满气势", "非直接伤害", "无法行动", "全属性25000点"):
        assert any(word in message for message in messages)
