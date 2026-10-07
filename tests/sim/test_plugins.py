import json
import re

import pytest

from aoqi_sim.effects import PluginError, apply_effect
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from aoqi_sim.status import Status, StatusBook


class U(object):
    def __init__(self, uid, team, slot, tags=(), alive=True, job=None, relation=None):
        self.uid, self.team, self.slot, self.tags, self.alive = uid, team, slot, set(tags), alive
        self.spec = {"job": job, "relation": relation}


def plugin(**trigger):
    t = {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100000}]}
    t.update(trigger)
    return {"id": "scene.test", "name": "测试", "status": "待验证", "triggers": [t]}


def test_load_plugin_normalizes():
    p = load_plugin(plugin(**{"if": {"actor.side": "己阵", "actor.tag": "精英"}, "limit": {"per_round": 2}}))
    t = p["triggers"][0]
    assert t["if"] == {"actor.side": "己阵", "actor.tag": "精英"} and t["filter"] == {}
    assert t["limit"] == {"per_round": 2} and p["source"] == {}


@pytest.mark.parametrize("value", [True, False, 0, -1, 106551.0, "106551", None])
def test_skill_id_rejects_non_positive_integer(value):
    with pytest.raises(PluginError, match="skill.id 应为正整数"):
        load_plugin(plugin(**{"if": {"skill.id": value}}))


def test_skill_id_validates_and_matches():
    p = load_plugin(plugin(**{"if": {"skill.id": 106551}}))
    cond = p["triggers"][0]["if"]
    assert matches(cond, {"skill_id": 106551})
    assert not matches(cond, {"skill_id": 106550})
    assert not matches(cond, {})


def test_psychic_consumption_conditions_validate_and_match_thresholds():
    condition = {"event.psychic_consumed_gte": 4}
    p = load_plugin(plugin(**{"when": "通灵", "if": condition}))
    cond = p["triggers"][0]["if"]
    assert not matches(cond, {"psychic_consumed": 3})
    assert matches(cond, {"psychic_consumed": 4})
    assert matches(cond, {"psychic_consumed": 8})
    assert not matches(cond, {})
    for value in (0, -1, True, 4.0, "4", None):
        with pytest.raises(PluginError, match="event.psychic_consumed_gte 应为正整数"):
            load_plugin(plugin(**{"when": "通灵", "if": {"event.psychic_consumed_gte": value}}))


def test_team_turn_mod_condition_validates_and_matches():
    cond = {"event.team_turns_mod": 3}
    p = load_plugin(plugin(**{"when": "完整回合结束后", "if": cond}))
    engine = type("E", (), {"team_turns": {0: 2, 1: 3}})()
    ctx = {"engine": engine, "event_team": 0, "team": 0}
    assert not matches(cond, ctx)
    engine.team_turns[0] = 3
    assert matches(cond, ctx)
    ctx["event_team"] = 1
    assert matches(cond, ctx)
    ctx["event_team"] = None
    assert not matches(cond, ctx)
    for value in (0, -1, True, 3.0, "3", None):
        with pytest.raises(PluginError, match="event.team_turns_mod 应为正整数"):
            load_plugin(plugin(**{"if": {"event.team_turns_mod": value}}))


def test_target_status_tags_requires_all_tags_on_one_current_status():
    cond = {"target.status_tags": ["灵初", "负面"]}
    p = load_plugin(plugin(**{"if": cond}))
    ctx = _condition_context()
    assert not matches(cond, ctx)
    ctx["statuses"].add(ctx["target"].uid, Status("仅灵初", "测试", tags=("灵初",)))
    assert not matches(cond, ctx)
    ctx["statuses"].add(ctx["target"].uid, Status("灵初负面", "测试", tags=("灵初", "负面")))
    assert matches(cond, ctx)
    ctx["statuses"].add(ctx["target"].uid, Status("另一负面", "测试", tags=("负面",)))
    ctx["statuses"].remove(ctx["target"].uid, "灵初负面")
    assert not matches(cond, ctx)             # 两个状态各有一个标签，不能拼成完整条件
    for value in ([], "负面", ["负面", ""], ["灵初", 1], None):
        with pytest.raises(PluginError, match="target.status_tags 应为非空标签名列表"):
            load_plugin(plugin(**{"if": {"target.status_tags": value}}))


def test_psychic_total_condition_validates_and_reads_owner_team_total():
    p = load_plugin(plugin(**{"when": "通灵", "if": {"owner.psychic_total_gte": 24}}))
    cond = p["triggers"][0]["if"]
    owner = U("0:1", 0, 0)
    assert not matches(cond, {"owner": owner, "psychic_total": 23})
    assert matches(cond, {"owner": owner, "psychic_total": 24})
    assert not matches(cond, {"owner": owner})
    for value in (0, -1, True, 24.0, "24", None):
        with pytest.raises(PluginError, match="owner.psychic_total_gte 应为正整数"):
            load_plugin(plugin(**{"when": "通灵", "if": {"owner.psychic_total_gte": value}}))


def test_scene_pvp_condition_validates_and_matches():
    p = load_plugin(plugin(**{"if": {"scene.pvp": True}}))
    cond = p["triggers"][0]["if"]
    assert matches(cond, {"scene": {"pvp": True}})
    assert not matches(cond, {"scene": {"pvp": False}})
    with pytest.raises(PluginError, match="scene.pvp 应为 true/false"):
        load_plugin(plugin(**{"if": {"scene.pvp": 1}}))


def _condition_context(target_job=24, target_status=False, owner_status=False, contract=None, owner_alive=True):
    owner = U("0:1", 0, 0, alive=owner_alive)
    target = U("1:2", 1, 0, alive=True, job=target_job)
    units = {owner.uid: owner, target.uid: target}
    if contract is not None:
        linked = U("0:3", 0, 1, alive=contract, relation={"kind": "契约", "owner": owner.uid})
        units[linked.uid] = linked
    statuses = StatusBook()
    if owner_status:
        statuses.add(owner.uid, Status("龙尊权能", "测试"))
    if target_status:
        statuses.add(target.uid, Status("龙尊权能", "测试"))
    return {"actor": owner, "target": target, "owner": owner, "team": 0, "event_team": None,
            "units": units, "statuses": statuses}


def test_target_base_job_in_condition():
    cond = {"target.base_job_in": ["神盾", "神平衡"]}
    assert matches(cond, _condition_context(target_job=24))
    assert not matches(cond, _condition_context(target_job=21))


def test_target_base_job_not_in_condition():
    cond = {"target.base_job_not_in": ["神盾", "神平衡"]}
    assert matches(cond, _condition_context(target_job=21))
    assert not matches(cond, _condition_context(target_job=24))


def test_owner_status_and_no_status_conditions():
    assert matches({"owner.status": "龙尊权能"}, _condition_context(owner_status=True))
    assert not matches({"owner.status": "龙尊权能"}, _condition_context())
    assert matches({"owner.no_status": "龙尊权能"}, _condition_context())
    assert not matches({"owner.no_status": "龙尊权能"}, _condition_context(owner_status=True))


def test_target_status_condition():
    cond = {"target.status": "龙尊权能"}
    assert matches(cond, _condition_context(target_status=True))
    assert not matches(cond, _condition_context(target_status=False))


def _sex_context():
    owner = U("0:1", 0, 0)
    actor = U("0:2", 0, 1)
    target = U("1:3", 1, 0)
    owner.spec["sex"] = "女"
    actor.spec["sex"] = "男"
    target.spec["sex"] = "无"
    return {"actor": actor, "target": target, "owner": owner, "team": 0,
            "units": {unit.uid: unit for unit in (owner, actor, target)}}


@pytest.mark.parametrize("key", ["actor.sex", "target.sex", "owner.sex"])
def test_unit_sex_conditions_match_supported_gender(key):
    ctx = _sex_context()
    want = {"actor.sex": "男", "target.sex": "女", "owner.sex": "女"}[key]
    ctx["target"].spec["sex"] = "女"
    assert matches({key: want}, ctx)
    ctx[key.split(".")[0]].spec["sex"] = "无"
    assert not matches({key: want}, ctx)


@pytest.mark.parametrize("key", ["actor.sex", "target.sex", "owner.sex"])
def test_unit_sex_condition_reports_missing_data(key):
    ctx = _sex_context()
    unit = ctx[key.split(".")[0]]
    del unit.spec["sex"]
    reports = []
    assert not matches({key: "女"}, ctx, report_unsupported=lambda *args: reports.append(args))
    assert reports and reports[0][0] == key and reports[0][1] is unit


def test_owner_team_sex_count_includes_dead_units_and_reports_missing_sex():
    ctx = _sex_context()
    dead = U("0:4", 0, 2, alive=False)
    dead.spec["sex"] = "男"
    ctx["units"][dead.uid] = dead
    condition = {"owner.team_sex_count_gte": {"sex": "男", "count": 2}}
    assert matches(condition, ctx)
    condition["owner.team_sex_count_gte"]["count"] = 3
    assert not matches(condition, ctx)
    del dead.spec["sex"]
    reports = []
    assert not matches({"owner.team_sex_count_gte": {"sex": "男", "count": 1}}, ctx,
                       report_unsupported=lambda *args: reports.append(args))
    assert reports and reports[0][0] == "owner.team_sex_count_gte"


@pytest.mark.parametrize("condition", [
    {"actor.sex": "无"}, {"target.sex": None}, {"owner.sex": 0},
    {"owner.team_sex_count_gte": {"sex": "无", "count": 1}},
    {"owner.team_sex_count_gte": {"sex": "女", "count": 0}},
    {"owner.team_sex_count_gte": {"sex": "男", "count": True}},
    {"owner.team_sex_count_gte": {"sex": "女", "count": 1, "extra": 1}},
])
def test_sex_conditions_reject_invalid_values(condition):
    with pytest.raises(PluginError, match="sex"):
        load_plugin(plugin(**{"if": condition}))


def test_sex_filter_validates_and_filters_selector_result():
    p = load_plugin(plugin(filter={"sex": "女"}))
    owner, actor, target = _sex_context()["owner"], _sex_context()["actor"], _sex_context()["target"]
    owner.spec["sex"] = "女"
    actor.spec["sex"] = "男"
    target.spec["sex"] = "女"
    ctx = {"owner": owner, "team": 0}
    units = {unit.uid: unit for unit in (owner, actor, target)}
    assert select("己阵全体", p["triggers"][0]["filter"], ctx, units) == ["0:1"]
    assert select("敌阵全体", {"sex": "女"}, ctx, units) == ["1:3"]
    with pytest.raises(PluginError, match="筛选 sex"):
        load_plugin(plugin(filter={"sex": "无"}))


def test_owner_has_contract_true_and_false_conditions():
    has = {"owner.has_contract": True}
    lacks = {"owner.has_contract": False}
    assert matches(has, _condition_context(contract=True))
    assert not matches(has, _condition_context(contract=False))
    assert not matches(has, _condition_context(contract=True, owner_alive=False))
    assert matches(lacks, _condition_context(contract=False))
    assert not matches(lacks, _condition_context(contract=True))


@pytest.mark.parametrize("condition, key", [
    ({"target.base_job_in": "神盾"}, "target.base_job_in"),
    ({"target.base_job_in": []}, "target.base_job_in"),
    ({"target.base_job_in": ["神盾", "未知职业"]}, "target.base_job_in"),
    ({"target.base_job_not_in": ["神速", 1]}, "target.base_job_not_in"),
    ({"owner.status": ""}, "owner.status"),
    ({"owner.no_status": 1}, "owner.no_status"),
    ({"target.status": []}, "target.status"),
    ({"owner.has_contract": 1}, "owner.has_contract"),
])
def test_new_conditions_reject_invalid_values(condition, key):
    with pytest.raises(PluginError, match=key):
        load_plugin(plugin(**{"if": condition}))


@pytest.mark.parametrize("trigger, message", [
    ({"when": "开场"}, "未知时机"),
    ({"do": [{"effect": "神秘积木"}]}, "未知积木 神秘积木"),
    ({"do": [{"effect": "属性加成", "stat": "双攻", "value": 1, "颜色": "红"}]}, "不支持字段 颜色"),
    ({"do": [{"effect": "属性加成", "stat": "攻击", "value": 1}]}, "属性应为"),
    ({"target": None}, "需要 target"),
    ({"target": "随机一位"}, "未知选择器"),
    ({"if": {"actor.mood": "开心"}}, "未知条件"),
    ({"if": {"actor.side": "左边"}}, "己阵或敌阵"),
    ({"limit": {"per_battle": 0}}, "limit"),
    ({"filter": {"颜色": "红"}}, "未知筛选"),
])
def test_load_plugin_rejects_with_location(trigger, message):
    with pytest.raises(PluginError, match=message) as e:
        load_plugin(plugin(**trigger), "测试文件")
    assert "测试文件" in str(e.value)


def test_random_select_execute_validates_registered_and_dynamic_selectors():
    nested = {"effect": "加状态", "name": "合成标记"}
    static = {"effect": "随机选择执行", "selector": "自身", "effects": [nested]}
    dynamic = dict(static, selector="目标同横排生命上限最低2位")
    assert load_plugin(plugin(do=[static]))["triggers"][0]["do"][0]["selector"] == "自身"
    assert load_plugin(plugin(do=[dynamic]))["triggers"][0]["do"][0]["selector"] == "目标同横排生命上限最低2位"
    invalid = dict(static, selector="未知随机选择器")
    with pytest.raises(PluginError, match="未知选择器"):
        load_plugin(plugin(do=[invalid]))


@pytest.mark.parametrize("crit,same_row,want_crit,want_same_row,expected", [
    (False, False, False, False, True),
    (True, False, False, False, False),
    (False, True, False, False, False),
    (True, True, True, True, True),
])
def test_boolean_event_and_owner_conditions_compare_true_and_false(
        crit, same_row, want_crit, want_same_row, expected):
    owner = U("0:1", 0, 0)
    target = U("1:2", 1, 3 if same_row else 1)
    condition = {"event.crit": want_crit, "owner.target_same_row": want_same_row}
    load_plugin(plugin(**{"if": condition}))
    context = {"owner": owner, "target": target, "event_hit": {"critical": crit}}
    assert matches(condition, context) is expected


def test_planned_effect_loads():
    p = load_plugin(plugin(do=[{"effect": "变身", "value": 1}]))
    assert p["triggers"][0]["do"][0]["effect"] == "变身"


def test_load_dir_and_duplicate_ids(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.json").write_text(json.dumps(plugin(), ensure_ascii=False), encoding="utf-8")
    assert list(load_dir(str(tmp_path))) == ["scene.test"]
    (tmp_path / "y.json").write_text(json.dumps(plugin(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PluginError, match="重复"):
        load_dir(str(tmp_path))
    (tmp_path / "y.json").write_text("{坏", encoding="utf-8")
    with pytest.raises(PluginError, match="读取失败"):
        load_dir(str(tmp_path))


def test_matches_and_select():
    a, b, c = U("0:1", 0, 0, tags=["精英"]), U("1:2", 1, 1), U("1:3", 1, 0, alive=False)
    units = {u.uid: u for u in (a, b, c)}
    ctx = {"actor": a, "target": b, "owner": None, "team": 0, "event_team": 0}
    assert matches({"actor.side": "己阵", "actor.tag": "精英", "target.side": "敌阵", "event.side": "己阵"}, ctx)
    assert not matches({"target.tag": "精英"}, ctx)
    assert not matches({"actor.is_owner": True}, ctx)
    assert select("敌阵全体", {}, ctx, units) == ["1:2"]             # 死亡单位不入选
    assert select("己阵全体", {"not_tag": "精英"}, ctx, units) == []
    assert select("目标", {}, ctx, units) == ["1:2"] and select(None, {}, ctx, units) == []


def test_select_explicit_selector_can_include_allowed_dead_unit():
    a, dead = U("0:1", 0, 0), U("1:2", 1, 0, alive=False)
    units = {u.uid: u for u in (a, dead)}
    ctx = {"actor": a, "target": dead, "owner": dead, "team": 1, "event_team": None}
    assert select("目标", {}, ctx, units) == []                        # 默认仍然只选存活单位
    assert select("目标", {}, ctx, units, allow_dead=("1:2",)) == ["1:2"]
    assert select("自身", {}, ctx, units, allow_dead=("1:2",)) == ["1:2"]
    assert select("己阵全体", {}, ctx, units, allow_dead=("1:2",)) == []   # 全体选择不受 allow_dead 影响
    assert select("行动者", {}, ctx, units, allow_dead=("1:2",)) == ["0:1"]


class FakeEngine(object):
    def __init__(self):
        self.calls = []

    def add_bonus(self, *args, **kwargs):
        self.calls.append(("add_bonus",) + args)

    def add_conditional(self, *args, **kwargs):
        self.calls.append(("add_conditional",) + args)

    def change_vigour(self, *args):
        self.calls.append(("change_vigour",) + args)

    def change_resource(self, *args):
        self.calls.append(("change_resource",) + args)

    def strike(self, *args):
        self.calls.append(("strike",) + args)

    def unsupported(self, *args):
        self.calls.append(("unsupported",) + args)


def test_apply_effect_dispatches():
    eng, owner = FakeEngine(), U("0:1", 0, 0)
    ctx = {"actor": None, "target": None, "owner": owner, "team": 0, "event_team": None}
    apply_effect(eng, {"effect": "属性加成", "stat": "双攻", "value": 5}, ["0:1"], ctx, "插件 x")
    apply_effect(eng, {"effect": "改阵营资源", "resource": "通灵之魂", "value": -3, "side": "敌阵"}, [], ctx, "插件 x")
    apply_effect(eng, {"effect": "百分比伤害", "multiplier": 0.5}, ["1:2"], ctx, "插件 x")
    apply_effect(eng, {"effect": "变身", "value": 1}, ["0:1"], ctx, "插件 x")
    assert eng.calls == [
        ("add_bonus", "0:1", "超物攻", 5, "flat", "插件 x"), ("add_bonus", "0:1", "超魔攻", 5, "flat", "插件 x"),
        ("change_resource", 1, "通灵之魂", -3, "插件 x"), ("strike", "0:1", "1:2", 0.5, "插件 x"),
        ("unsupported", "积木 变身 尚未实现", "插件 x")]
    eng.calls = []
    apply_effect(eng, {"effect": "百分比伤害", "multiplier": 0.5}, ["1:2"], dict(ctx, owner=None), "插件 y")
    assert eng.calls == [("unsupported", "场景插件的百分比伤害没有攻击者", "插件 y")]


def test_example_scene_plugin_is_valid():
    plugins = load_dir("plugins")
    assert "scene.shenyunsiling-4" in plugins


@pytest.mark.parametrize("trigger, message", [
    ({"if": ["a"]}, "if 应为对象"),
    ({"if": []}, "if 应为对象"),
    ({"if": False}, "if 应为对象"),
    ({"if": 0}, "if 应为对象"),
    ({"filter": "x"}, "filter 应为对象"),
    ({"filter": []}, "filter 应为对象"),
    ({"limit": ["a"]}, "limit 应为对象"),
    ({"limit": {"per_round": True}}, "limit 应为"),
    ({"do": [{"effect": ["a"]}]}, "effect 应为字符串"),
    ({"do": [{"effect": "属性加成", "stat": ["双攻"], "value": 1}]}, "属性应为"),
    ({"do": [{"effect": "属性加成", "stat": {"a": 1}, "value": 1}]}, "属性应为"),
])
def test_load_plugin_type_errors_report_location(trigger, message):
    with pytest.raises(PluginError, match=re.escape(message)) as e:
        load_plugin(plugin(**trigger), "F")
    assert "F" in str(e.value) and "triggers[0]" in str(e.value)


@pytest.mark.parametrize("field, value, message", [
    ("id", ["a"], "id 应为非空字符串"),
    ("id", "", "id 应为非空字符串"),
    ("name", 5, "name 应为非空字符串"),
    ("source", "abc", "source 应为对象"),
    ("source", [], "source 应为对象"),
    ("note", 1, "note 应为字符串"),
])
def test_load_plugin_meta_type_errors(field, value, message):
    data = plugin()
    data[field] = value
    with pytest.raises(PluginError, match=re.escape(message)) as e:
        load_plugin(data, "F")
    assert "F" in str(e.value)


def test_effect_param_reference_and_new_effects():
    p = load_plugin({"id": "x", "name": "x", "status": "待验证", "params": {"v": 0.1, "n": None}, "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "受伤减少", "value": "$v"},
            {"effect": "加状态", "name": "s", "duration": {"unit": "出手", "left": "$n"}},
            {"effect": "加灵盾", "base_hp_rate": 0.5},
            {"effect": "改计数", "name": "战意", "value": 2, "cap": 6}]}]})
    assert p["params"] == {"v": 0.1, "n": None}


def test_bad_param_reference_rejected():
    with pytest.raises(PluginError, match="未声明的参数 w"):
        load_plugin({"id": "x", "name": "x", "status": "待验证", "params": {"v": 1}, "triggers": [
            {"when": "开战", "target": "自身", "do": [{"effect": "受伤减少", "value": "$w"}]}]})


def test_shield_effect_needs_one_amount():
    with pytest.raises(PluginError, match="value 与 base_hp_rate 只能写一个"):
        load_plugin({"id": "x", "name": "x", "status": "待验证", "triggers": [
            {"when": "开战", "target": "自身", "do": [{"effect": "加灵盾"}]}]})


def test_lowest_health_selectors_include_or_exclude_dead_allies():
    from aoqi_sim.plugins import SELECTORS

    selectors = {"己阵生命值最低%d位" % n for n in range(1, 10)}
    selectors.update("己阵存活生命值最低%d位" % n for n in range(1, 10))
    assert selectors <= set(SELECTORS)
    units_list = [
        U("0:z", 0, 8), U("0:a", 0, 4), U("0:aa", 0, 4), U("0:low", 0, 7),
        U("0:dead-late", 0, 3, alive=False), U("0:dead", 0, 1, alive=False),
        U("0:other", 0, 6), U("1:enemy", 1, 1),
    ]
    for unit, hp in zip(units_list, (100, 100, 100, 20, 0, 0, 200, 1)):
        unit.hp = hp
    ctx = {"owner": units_list[0], "team": 0}
    units = {unit.uid: unit for unit in units_list}
    assert select("己阵生命值最低3位", {}, ctx, units) == [
        "0:dead", "0:dead-late", "0:low"]
    assert select("己阵存活生命值最低3位", {}, ctx, units) == ["0:low", "0:a", "0:aa"]
    assert load_plugin(plugin(target="己阵生命值最低2位"))["triggers"][0]["target"] == "己阵生命值最低2位"


def test_formation_position_selectors_pick_living_front_and_back_per_row():
    from aoqi_sim.plugins import SELECTORS

    front_selector, back_selector = "己阵各横排首位", "己阵各横排末位"
    assert {front_selector, back_selector, "敌阵同横排首位", "敌阵同横排末位"} <= set(SELECTORS)
    own = [U("0:%d" % slot, 0, slot) for slot in range(9)]
    enemy = [U("1:%d" % slot, 1, slot) for slot in range(9)]
    units = {unit.uid: unit for unit in own + enemy}
    owner = units["0:4"]
    ctx = {"owner": owner, "team": 0}

    assert select(front_selector, {}, ctx, units) == ["0:0", "0:1", "0:2"]
    assert select(back_selector, {}, ctx, units) == ["0:6", "0:7", "0:8"]

    # 横排 1 全灭后跳过，横排 2 只有一只存活时首末位相同。
    units["0:1"].alive = False
    units["0:4"].alive = False
    units["0:5"].alive = False
    units["0:7"].alive = False
    units["0:2"].alive = False
    assert select(front_selector, {}, ctx, units) == ["0:0", "0:8"]
    assert select(back_selector, {}, ctx, units) == ["0:6", "0:8"]

    # 死亡单位不入选；持有者为空时四种站位选择都返回空。
    for unit in own:
        unit.alive = False
    assert select(front_selector, {}, ctx, units) == []
    assert select(back_selector, {}, ctx, units) == []
    for selector in (front_selector, back_selector, "敌阵同横排首位", "敌阵同横排末位"):
        assert select(selector, {}, {"owner": None, "team": 0}, units) == []


def test_enemy_same_row_position_selectors_follow_owner_row_and_skip_dead():
    enemy = [U("1:%d" % slot, 1, slot) for slot in range(9)]
    owner = U("0:4", 0, 4)
    units = {unit.uid: unit for unit in enemy + [owner]}
    ctx = {"owner": owner, "team": 0}
    front_selector, back_selector = "敌阵同横排首位", "敌阵同横排末位"

    assert select(front_selector, {}, ctx, units) == ["1:1"]
    assert select(back_selector, {}, ctx, units) == ["1:7"]
    owner.slot = 2
    assert select(front_selector, {}, ctx, units) == ["1:2"]
    assert select(back_selector, {}, ctx, units) == ["1:8"]
    units["1:2"].alive = False
    units["1:5"].alive = False
    assert select(front_selector, {}, ctx, units) == ["1:8"]
    assert select(back_selector, {}, ctx, units) == ["1:8"]
    units["1:8"].alive = False
    assert select(front_selector, {}, ctx, units) == []


def test_same_cell_position_ties_use_first_uid_for_front_and_back():
    owner = U("0:owner", 0, 4)
    units_list = [owner, U("0:z-front", 0, 0), U("0:a-front", 0, 0),
                  U("0:z-back", 0, 6), U("0:a-back", 0, 6)]
    units = {unit.uid: unit for unit in units_list}
    ctx = {"owner": owner, "team": 0}

    assert select("己阵各横排首位", {}, ctx, units) == ["0:a-front", "0:owner"]
    assert select("己阵各横排末位", {}, ctx, units) == ["0:a-back", "0:owner"]


def test_heal_and_shield_accept_owner_base_only_with_base_rate():
    valid_effects = [
        {"effect": "回血", "base_hp_rate": 0.3, "base": "owner"},
        {"effect": "回血", "value": 10, "revive": True},
        {"effect": "加灵盾", "base_hp_rate": 0.3, "base": "owner"},
    ]
    for effect in valid_effects:
        try:
            load_plugin(plugin(do=[effect]))
        except PluginError as error:
            pytest.fail("按效果来源的基础生命写法未通过校验：%s" % error)

    for effect in (
            {"effect": "回血", "base_hp_rate": 0.3, "base": "target"},
            {"effect": "回血", "value": 10, "base": "owner"},
            {"effect": "回血", "value": 10, "base_hp_rate": 0.3, "base": "owner"},
            {"effect": "回血", "value": 10, "revive": "true"},
            {"effect": "加灵盾", "base": "owner"}):
        with pytest.raises(PluginError):
            load_plugin(plugin(do=[effect]))


def test_healing_decay_status_requires_numeric_value_parameter():
    effect = {"effect": "加状态", "name": "疗愈衰减", "params": {"value": 0.6}}
    load_plugin(plugin(do=[effect]))
    with pytest.raises(PluginError, match="必须提供 params.value"):
        load_plugin(plugin(do=[{"effect": "加状态", "name": "疗愈衰减"}]))
    with pytest.raises(PluginError, match="params.value 应为数值"):
        load_plugin(plugin(do=[dict(effect, params={"value": "60%"})]))
