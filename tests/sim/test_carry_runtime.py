"""天觉与书灵的独立引擎回归，全部使用合成数据。"""
import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import CONTRACT_KINDS, normalize_input
from aoqi_sim.plugins import matches
from aoqi_sim.status import Status
from aoqi_sim.carry_runtime import almighty_support_reason
from tests.sim.simbuild import make_input, make_unit


def owner(summon=True, empowered=True):
    u = make_unit(0, 1, 0, hp=3658082, tags=["龙尊"] if empowered else [])
    u["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点",
                    "summon": "唤梦之湮，进入战斗时，若自身有[龙尊权能]状态，在己阵最后的空位召唤天觉契约精灵出战",
                    "psychic": "第2、3个大回合开始时，若自身有[龙尊权能]状态，化身为龙形态（同时可视为变身状态），解除无法回血效果、[疗愈衰减]，恢复自身100%基础生命值上限的生命值，获得[抢占先机]，并令自身的天觉契约精灵恢复自身100%基础生命值上限的生命值",
                    "form": 7581}
    u["form_skills"] = {"normal": {"id": 107581, "multiplier": 3, "count": 3},
                        "ultimate": {"id": 207581, "multiplier": 3, "count": 3}}
    if summon:
        u["summon"] = child(2, None)
    return u


def child(fid, slot):
    u = make_unit(0, fid, slot, hp=3964636, pa=9876)
    plugin = {"id": "测试翻倍", "name": "测试翻倍", "status": "待验证", "triggers": [
        {"when": "开战", "target": "自身", "do": [{"effect": "生命上限提升", "rate": 1}]}]}
    u["plugins"] = [{"id": plugin["id"], "plugin": plugin}]
    return u


def engine(*units):
    return Engine(make_input(list(units) + [make_unit(1, 90, 0, hp=10**9)]), {},
                  handlers={}, scene_handlers={})


def summoned(e):
    return next(u for u in e.units.values() if (u.spec.get("relation") or {}).get("kind") == "天觉契约")


def test_three_life_numbers_and_independent_template():
    e = engine(owner(), child(3, 4))
    e.begin()
    assert e.units["0:1"].max_hp == 3708082
    assert e.units["0:3"].max_hp == 7979272
    c = summoned(e)
    assert c.max_hp == 8029272
    assert c.slot == 8
    assert c.panel["超物攻"] == 9876
    assert len([x for x in e.log if x.get("effect") == "生命上限提升" and x.get("unit") == c.uid]) == 1
    e.begin_round(1)
    assert c.uid in e.queue.queues[0]


def test_no_power_and_full_board_report_without_creation():
    e = engine(owner(empowered=False))
    e.begin()
    assert len(e.units) == 2
    assert any("龙尊权能" in x["message"] for x in e.unsupported_list)
    e = engine(owner(), *[make_unit(0, 10+i, i) for i in range(1, 9)])
    e.begin()
    assert len(e.units) == 10
    assert any("空位" in x["message"] for x in e.unsupported_list)


def test_computed_initial_runs_opening_but_report_snapshot_holds():
    a, b = child(2, 2), child(3, 3)
    a["initial"] = {"max_hp": 3964636, "hp": 3964636, "vigour": 0, "computed": True}
    b["initial"] = {"max_hp": 8029272, "hp": 8029272, "vigour": 0}
    e = engine(a, b)
    e.begin()
    assert e.units[a["uid"]].max_hp == 7929272
    assert e.units[b["uid"]].max_hp == 8029272


def test_dragon_round_two_revives_round_three_caps_and_keeps_form():
    e = engine(owner())
    e.begin()
    c = summoned(e)
    c.hp, c.alive = 0, False
    e.add_status("0:1", Status("无法回血", "测试", params={"no_heal": True}), "测试")
    e.add_status("0:1", Status("疗愈衰减", "测试", params={"amount": 100}), "测试")
    e.begin_round(2)
    assert c.alive and c.hp == 3964636
    assert e.skill_for(e.units["0:1"], "normal")["id"] == 107581
    assert not e.statuses.has("0:1", "疗愈衰减")
    assert not e.statuses.has("0:1", "无法回血")
    assert e.statuses.has("0:1", "抢占先机")
    assert c.uid in e.queue.queues[0]
    assert e.queue.take_turn() == (0, "0:1")
    c.hp = c.max_hp - 2069365
    e.begin_round(3)
    assert c.hp == c.max_hp
    e.begin_round(4)
    assert e.skill_for(e.units["0:1"], "ultimate")["id"] == 207581
    assert e.psychic_total[0] == 0


def test_existing_report_child_not_duplicated():
    c = child(2, 8)
    c["relation"] = {"kind": "天觉契约", "owner": "0:1"}
    c["initial"] = {"max_hp": 8029272, "hp": 8029272, "vigour": 0}
    e = engine(owner(), c)
    e.begin()
    assert len(e.units) == 3
    assert e.units[c["uid"]].max_hp == 8029272
    assert "天觉契约" in CONTRACT_KINDS


@pytest.mark.parametrize("effects,expected_hp,expected_block", [
    ({"hp_rate": .5, "unsupported": ["强化受伤降低"], "desc": "生命值与生命上限提升50%"}, 1500, 0),
    ({"block_per_round": 400, "desc": "每个大回合开始时获得400点[格挡之力]"}, 1000, 800),
])
def test_books_never_create_unit_and_apply_effects(effects, expected_hp, expected_block):
    u = make_unit(0, 1, 0, book_race=7346, book_effects=effects)
    e = engine(u)
    e.begin()
    e.begin_round(1)
    e.begin_round(2)
    assert len(e.units) == 2
    assert e.units[u["uid"]].max_hp == expected_hp
    assert e.counter(u["uid"], "格挡之力") == expected_block


def test_nested_summon_is_normalized_and_bad_panel_rejected():
    u = owner()
    data, _ = normalize_input(make_input([u, make_unit(1, 9, 0)]))
    assert data["units"][0]["summon"]["skills"]["normal"]["count"] == 1
    u["summon"]["panel"]["生命"] = "错误"
    with pytest.raises(ValueError):
        normalize_input(make_input([u, make_unit(1, 9, 0)]))


def test_skin_form_and_visible_transform_condition():
    u = owner(summon=False)
    u["almighty"]["form"] = 7589
    u["form_skills"]["normal"]["id"] = 107589
    e = engine(u)
    e.begin()
    e.begin_round(2)
    assert e.skill_for(e.units[u["uid"]], "normal")["id"] == 107589
    assert matches({"owner.transformed": True}, {"owner": e.units[u["uid"]], "statuses": e.statuses})
    assert e.statuses.get(u["uid"], "龙形态").params["form_race"] == 7589


def test_book_opening_order_and_superhero_once():
    u = child(3, 4)
    u["panel"]["生命"] = 1001
    u.update(book_race=7346, book_effects=["获得生命值与生命上限提升50%，并获得[强化受伤降低]"])
    second = owner(summon=False, empowered=False)
    second.update({"uid": "0:8", "fighter_id": 8, "slot": 6})
    e = engine(owner(summon=False), second, u)
    e.begin()
    assert e.units[u["uid"]].max_hp == 3002 + 50000
    assert any("多个超级英雄" in x["message"] for x in e.unsupported_list)
    assert e.statuses.has(u["uid"], "强化受伤降低")
    assert not any("强化受伤降低" in x["message"] for x in e.unsupported_list)


def test_new_child_opening_does_not_refire_other_owner():
    a = child(3, 4)
    e = engine(owner(), a)
    e.begin()
    assert len([x for x in e.log if x.get("effect") == "生命上限提升" and x.get("unit") == a["uid"]]) == 1


@pytest.mark.parametrize("field", ["hero", "summon", "psychic"])
def test_unknown_almighty_text_is_unavailable_and_reported(field):
    u = owner()
    assert almighty_support_reason(u["almighty"]) is None
    u["almighty"][field] = "尚未研究的新效果"
    assert almighty_support_reason(u["almighty"]) is not None
    e = engine(u)
    e.begin()
    e.begin_round(2)
    assert any("原文无法解析" in x["message"] for x in e.unsupported_list)


def test_dragon_permanently_disables_original_attack_clauses():
    u = owner(summon=False)
    plugin = {"id": "子句:7580:normal:1", "name": "本体子句", "status": "待验证", "triggers": [
        {"when": "出手前", "target": "自身", "do": [{"effect": "回血", "value": 1}]}]}
    u["plugins"] = [{"id": plugin["id"], "plugin": plugin}]
    e = engine(u)
    e.begin()
    e.begin_round(2)
    assert 0 in e._binding_off


def test_computed_book_legend_normal_hero_anti_crit_life_order():
    u = child(3, 0)
    u["panel"].update({"生命": 1001, "防暴率": 2})
    u.update(book_race=7346, book_effects=["获得生命值与生命上限提升50%"])
    u["initial"] = {"max_hp": 66252, "hp": 66252, "vigour": 0, "computed": True,
                    "runtime_max_hp": 1001, "runtime_hp": 1001, "defer_hp": True,
                    "hero_hp": 50000, "anti_crit_hp_rate": .25}
    heroes = {"0": {"skill_id": 1, "stats": 50000, "hp": 50000}, "1": None}
    e = Engine(make_input([u, make_unit(1, 9, 0)], heroes=heroes), {}, handlers={}, scene_handlers={})
    e.begin()
    # 先书灵取整，再天命翻倍，再普通英雄定值，最后防暴率提升25%。
    assert e.units[u["uid"]].max_hp == 66252
    assert e.units[u["uid"]].hp == 66252


@pytest.mark.parametrize("affix", [1, 4, 6, 7, 9])
def test_summon_entry_initialization_matches_same_template_initial_unit(affix):
    u = owner()
    u["summon"]["panel"].update({"暴击率": 1.5, "强化之力": 12, "抵抗之力": 13})
    same = child(3, 4)
    same["panel"].update(u["summon"]["panel"])
    e = Engine(make_input([u, same, make_unit(1, 9, 0)], formation_affix={"0": affix, "1": 0}), {},
               handlers={}, scene_handlers={})
    e.begin()
    c, initial = summoned(e), e.units[same["uid"]]
    assert c.uid in e.crit_threshold_units
    assert c.panel == initial.panel
    assert c.stat("超物攻") == initial.stat("超物攻")
    for key in ("暴击率", "命中率", "闪避率", "格挡率"):
        assert c.mod(key) == initial.mod(key)
    assert e.powers[(c.uid, "强化之力")] == e.powers[(initial.uid, "强化之力")]
    assert e.powers[(c.uid, "抵抗之力")] == e.powers[(initial.uid, "抵抗之力")]
    assert e.counter(c.uid, "格挡之力") == e.counter(initial.uid, "格挡之力")
    # 同阵其他初始单位只结算一次，不因天觉登场重复加阵型。
    events = [x for x in e.log if x.get("source") == "阵型加成" and x.get("unit") == initial.uid]
    assert len(events) == (2 if affix in (6, 7) else 1)
    before = c.mod("暴击率")
    for index in range(10):
        e.end_turn(index % 2)
    assert c.mod("暴击率") == pytest.approx(before + .2)
    for index in range(10):
        e.end_turn(index % 2)
    assert c.mod("暴击率") == pytest.approx(before + .4)


def test_formation_crit_bonus_does_not_qualify_summon_for_panel_crit_threshold():
    u = owner()
    u["summon"]["panel"]["暴击率"] = 1.4
    e = Engine(make_input([u, make_unit(1, 9, 0)], formation_affix={"0": 4, "1": 0}), {},
               handlers={}, scene_handlers={})
    e.begin()
    c = summoned(e)
    assert c.uid not in e.crit_threshold_units
    assert c.mod("暴击率") == pytest.approx(.15)


def test_book_enhanced_reduction_extends_only_entry_reduction_to_destroy_and_caps():
    u = make_unit(0, 1, 0, hp=10**6, book_race=7346,
                  book_effects=["令主人获得生命值与生命上限提升50%，并获得[强化受伤降低]"])
    e = engine(u)
    e.begin()
    assert e.statuses.has(u["uid"], "强化受伤降低")
    e.add_status(u["uid"], Status("受伤降低", "第一份", stacks=2, params={"value": .1}), "测试")
    e.add_status(u["uid"], Status("受伤降低", "第二份", params={"value": .5}), "测试")
    # 英雄、常驻、元素活化都不能混进词条原文中的x。
    e.units[u["uid"]].flat["受伤减少"] = .3
    e.add_status(u["uid"], Status("元素活化", "测试"), "测试")
    before = e.units[u["uid"]].hp
    e.destroy("1:90", u["uid"], 1000, "测试")
    assert before - e.units[u["uid"]].hp == 400
    e.remove_status(u["uid"], "强化受伤降低", "测试")
    before = e.units[u["uid"]].hp
    e.destroy("1:90", u["uid"], 1000, "测试")
    assert before - e.units[u["uid"]].hp == 1000


def test_book_enhanced_reduction_does_not_double_direct_attack_reduction():
    plain, enhanced = engine(make_unit(0, 1, 0, hp=10**6)), engine(make_unit(0, 1, 0, hp=10**6,
        book_race=7346, book_effects={"enhanced_reduction": True, "desc": "获得[强化受伤降低]"}))
    for e in (plain, enhanced):
        e.begin()
        e.add_status("0:1", Status("受伤降低", "测试", params={"value": .3}), "测试")
    judgment = {"critical": False, "block": False}
    assert enhanced.strike("1:90", "0:1", 1, "测试", judgment=judgment) == plain.strike("1:90", "0:1", 1, "测试", judgment=judgment)
    assert enhanced.statuses.has("0:1", "强化受伤降低")


def test_book_enhanced_reduction_destroy_rate_and_snapshot_still_install_state():
    u = make_unit(0, 1, 0, hp=10**6, book_race=7346,
                  book_effects={"enhanced_reduction": True, "desc": "获得[强化受伤降低]"})
    u["initial"] = {"max_hp": 1500000, "hp": 1500000, "vigour": 0}
    e = engine(u)
    e.begin()
    assert e.units[u["uid"]].max_hp == 1500000
    assert e.statuses.has(u["uid"], "强化受伤降低")
    e.add_status(u["uid"], Status("受伤降低", "测试", params={"value": .3}), "测试")
    before = e.units[u["uid"]].hp
    e.destroy_rate("1:90", u["uid"], 2, "测试")
    assert before - e.units[u["uid"]].hp == 840
