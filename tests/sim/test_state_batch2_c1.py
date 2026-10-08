# -*- coding: utf-8 -*-
"""专用状态第 2 批 C1：新积木、条件、选择器、target_rule 与技能骨架的合成测试（不依赖抓包数据）。

覆盖：`repeat` 骨架、1 横排 N 位、敌阵最后 1 位（target_rule）、「攻击第 N 位不同目标前」的
不同目标序号、`按数量加状态`、`移除状态.from_owner`、`献祭生命为灵盾`、`改阵营资源.per_target`、
`加状态.params_if`、`概率执行`、`倍率封顶` + `value_from_counter`、`毁灭伤害.of`，以及本批新增的
条件与选择器。全部为「待验证」口径。
"""
import pytest

from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
from aoqi_sim.rules.target import pick_by_rule
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ALL_PLUGINS = load_dir("plugins")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), dict(plugins or ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _ctx(engine, owner=None, team=0, target=None, targets=None, **extra):
    ctx = {"engine": engine, "team": team, "owner": owner, "statuses": engine.statuses,
           "units": engine.units, "target": target, "targets": list(targets or ()),
           "unit_counters": engine.unit_counters, "scene": engine.input["scene"]}
    ctx.update(extra)
    return ctx


def _inline(unit, plugin):
    unit.setdefault("plugins", []).append({"id": plugin["id"], "plugin": plugin})
    return plugin


def _plugin(pid, triggers):
    plugin = {"id": pid, "name": pid, "status": "待验证", "triggers": triggers}
    load_plugin(plugin)
    return plugin


# ---- 技能骨架 ----

def test_parse_skill_repeat_row_count_and_last_enemy_rule():
    parsed = parse_skill("连续出手2次，攻击1位精灵，造成100%攻击伤害")
    assert parsed["attack"]["repeat"] == 2
    assert parsed["clauses"] == []

    parsed = parse_skill("攻击1横排2位精灵，造成100%攻击伤害")
    assert parsed["attack"]["count"] == 2
    assert parsed["attack"]["multiplier"] == 1.0
    assert parsed["attack"]["target_rule"] == {"kind": "横排"}
    assert parsed["clauses"] == []

    parsed = parse_skill("攻击敌阵最后1位精灵，造成400%攻击伤害")
    assert parsed["attack"]["target_rule"] == {"kind": "敌阵最后"}
    assert parsed["attack"]["multiplier"] == 4.0
    assert parsed["clauses"] == []


def test_pick_by_rule_last_enemy_uses_depth_then_slot():
    enemies = [("1:2", 0), ("1:3", 3), ("1:4", 7), ("1:5", 4)]
    # 纵深最大的是格子 7 与 4（同纵深按格子编号最大取 7）
    assert pick_by_rule({"kind": "敌阵最后"}, 0, enemies, {}, set(), {}, set()) == "1:4"
    # 隐身单位跳过：格子 7 被隐身后取格子 4
    assert pick_by_rule({"kind": "敌阵最后"}, 0, enemies, {}, {"1:4"}, {}, set()) == "1:5"
    # 全员隐身时[隐身]失效，照常选人；只有部分单位隐身时只在未隐身里选
    assert pick_by_rule({"kind": "敌阵最后"}, 0, enemies, {}, {"1:4", "1:5"}, {}, set()) == "1:3"


def test_repeat_skill_attacks_twice_with_one_action():
    actor = make_unit(0, 1, 0, pa=1000)
    foe = make_unit(1, 2, 0, hp=100000, pd=100)
    engine = _engine([actor, foe])
    engine.begin()
    skill = {"id": 9001, "multiplier": 1.0, "count": 1, "repeat": 2}
    predicted = engine.execute(engine.units["0:1"], "normal", skill)
    assert len(predicted) == 2                              # 同一选目标规则执行两次攻击
    assert predicted[0] == predicted[1]
    assert engine.counter("0:1", "本大回合出手次数") == 1      # 出手前/出手结算后各只算一次


def test_distinct_index_counts_only_new_targets():
    actor = make_unit(0, 1, 0, pa=1000)
    foes = [make_unit(1, index, index - 2, hp=100000, pd=100) for index in (2, 3, 4)]
    plugin = _plugin("测试:不同目标序号", [
        {"when": "攻击前", "if": {"actor.is_owner": True, "event.distinct_index_eq": 2},
         "target": "自身", "do": [{"effect": "改计数", "name": "第二位", "value": 1}]},
        {"when": "攻击前", "if": {"actor.is_owner": True, "event.distinct_index_gte": 3},
         "target": "自身", "do": [{"effect": "改计数", "name": "第三位起", "value": 1}]},
    ])
    _inline(actor, plugin)
    engine = _engine([actor] + foes)
    engine.begin()
    skill = {"id": 9002, "multiplier": 1.0, "count": 1}
    engine.execute(engine.units["0:1"], "normal", skill, targets=["1:2", "1:3", "1:4"])
    assert engine.counter("0:1", "第二位") == 1
    assert engine.counter("0:1", "第三位起") == 1

    second_actor = make_unit(0, 1, 0, pa=1000)
    _inline(second_actor, plugin)
    engine2 = _engine([second_actor] + foes)
    engine2.begin()
    engine2.execute(engine2.units["0:1"], "normal", skill, targets=["1:2", "1:2", "1:4"])
    # 重复目标不推进序号：第 3 段才出现第 2 个「不同目标」
    assert engine2.counter("0:1", "第二位") == 1
    assert engine2.counter("0:1", "第三位起") == 0


def test_real_star_grid_third_target_gain_changes_damage_of_third_target():
    from tests.sim.c1_real_texts import attach_real, real_unit

    unit = real_unit(6802)
    attach_real(unit, 6802, load_dir("plugins/entries"))
    unit["panel"]["超物攻"] = 1000.0
    foes = [make_unit(1, index, index - 2, hp=1000000, pd=100) for index in (2, 3, 4)]
    engine = _engine([unit, foes[0], foes[1], foes[2]])
    engine.begin()
    skill = {"id": 9021, "multiplier": 1.0, "count": 1}
    predicted = engine.execute(engine.units["0:6802"], "ultimate", skill,
                               targets=["1:2", "1:3", "1:4"])
    assert predicted[0] == predicted[1]
    assert predicted[2] == predicted[0] * 2      # 第 3 位目标前获得[伤害提升·100%]


# ---- 新积木 ----

def test_count_based_status_grants_one_copy_per_holder():
    actor = make_unit(0, 1, 0)
    allies = [make_unit(0, index, index - 1) for index in (2, 3, 4)]
    plugin = _plugin("测试:按数量加状态", [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "按数量加状态", "name": "固伤提升", "tags": ["灵初", "正面"],
             "params": {"value": 2000}, "duration": {"unit": "出手", "left": 1},
             "count_status": "守护骑士"}]}])
    _inline(actor, plugin)
    engine = _engine([actor] + allies + [make_unit(1, 9, 0)])
    engine.begin()
    for ally in allies[:2]:
        engine.add_status(ally["uid"], Status("守护骑士", "测试", tags=("灵初", "正面")), "测试")
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    assert len(engine.statuses.get_all("0:1", "固伤提升")) == 2
    assert all(status.params["value"] == 2000 for status in engine.statuses.get_all("0:1", "固伤提升"))


def test_count_based_status_caps_and_reads_enemy_no_action():
    actor = make_unit(0, 1, 0)
    foes = [make_unit(1, index, index - 2) for index in (2, 3, 4)]
    plugin = _plugin("测试:按数量加状态2", [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "按数量加状态", "name": "全伤提升", "tags": ["灵初", "正面"],
             "params": {"value": 3500}, "duration": {"unit": "完整回合", "left": 1},
             "count_no_action": "敌阵", "cap": 2}]}])
    _inline(actor, plugin)
    engine = _engine([actor] + foes + [make_unit(1, 9, 5)])
    engine.begin()
    for foe in foes:
        engine.add_status(foe["uid"], Status("灵力枷锁", "测试", tags=("灵初", "负面")), "测试")
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert len(engine.statuses.get_all("0:1", "全伤提升")) == 2      # 3 位无法行动，但上限 2


def test_remove_status_from_owner_keeps_other_sources():
    owner = make_unit(0, 1, 0)
    plugin = _plugin("测试:移除来源状态", [
        {"when": "开战", "target": "己阵全体", "do": [
            {"effect": "加状态", "name": "伤害提升", "tags": ["灵初", "正面"],
             "params": {"value": 0.4}, "record_source": True}]},
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "己阵全体", "do": [
            {"effect": "移除状态", "name": "伤害提升", "from_owner": True}]},
    ])
    _inline(owner, plugin)
    ally = make_unit(0, 2, 1)
    engine = _engine([owner, ally, make_unit(1, 9, 0)])
    engine.begin()
    engine.add_status("0:2", Status("伤害提升", "别的来源", tags=("灵初", "正面"),
                                    params={"value": 0.4}), "别的来源")
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    assert not engine.statuses.has("0:1", "伤害提升")
    remaining = engine.statuses.get_all("0:2", "伤害提升")
    assert [status.source for status in remaining] == ["别的来源"]


def test_sacrifice_life_for_shield_splits_between_receivers():
    owner = make_unit(0, 1, 0)
    donor_a = make_unit(0, 2, 1, hp=10000)
    donor_b = make_unit(0, 3, 2, hp=10000)
    receivers = [make_unit(0, 4, 3), make_unit(0, 5, 4)]
    plugin = _plugin("测试:献祭生命为灵盾", [
        {"when": "出手结算后", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "献祭生命为灵盾", "from_status": "葬神不息", "to_status": "命尽无常"}]}])
    _inline(owner, plugin)
    engine = _engine([owner, donor_a, donor_b] + receivers + [make_unit(1, 9, 0)])
    engine.begin()
    for donor in (donor_a, donor_b):
        engine.add_status(donor["uid"], Status("葬神不息", "测试", tags=("灵初", "正面")), "测试")
    for receiver in receivers:
        engine.add_status(receiver["uid"], Status("命尽无常", "测试", tags=("灵初", "正面")), "测试")
    engine.fire("出手结算后", actor=engine.units["0:1"], target=None)
    assert engine.units["0:2"].hp == 1 and engine.units["0:3"].hp == 1
    assert [engine.units[receiver["uid"]].shield for receiver in receivers] == [9999, 9999]


def test_gain_status_params_if_uses_conditional_params():
    owner = make_unit(0, 1, 0)
    plugin = _plugin("测试:条件改参数", [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "加状态", "name": "暴击蓄力", "tags": ["灵初", "正面"], "charges": 1,
             "params": {"value": 0.5},
             "params_if": [{"if": {"team.status_all_dead": "因缘果报"},
                            "params": {"value": 1.0}}]}]}])
    _inline(owner, plugin)
    holder = make_unit(0, 2, 1)
    engine = _engine([owner, holder, make_unit(1, 9, 0)])
    engine.begin()
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    assert engine.statuses.get("0:1", "暴击蓄力").params["value"] == 0.5   # 没有持有者：条件不成立
    engine.add_status("0:2", Status("因缘果报", "测试", tags=("灵初", "正面")), "测试")
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    values = [status.params["value"] for status in engine.statuses.get_all("0:1", "暴击蓄力")]
    assert 1.0 not in values                                               # 持有者存活：不成立
    engine.units["0:2"].alive = False
    engine.statuses.remove("0:1", "暴击蓄力")
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:9"])
    assert engine.statuses.get("0:1", "暴击蓄力").params["value"] == 1.0    # 全部死亡：强化


def test_probability_branch_uses_chance_and_otherwise():
    owner = make_unit(0, 1, 0)
    certain = _plugin("测试:概率1", [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "概率执行", "chance": 1.0,
             "effects": [{"effect": "改计数", "name": "命中", "value": 1}],
             "otherwise": [{"effect": "改计数", "name": "否则", "value": 1}]}]}])
    impossible = _plugin("测试:概率0", [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "概率执行", "chance": 0.0,
             "effects": [{"effect": "改计数", "name": "命中", "value": 1}],
             "otherwise": [{"effect": "改计数", "name": "否则", "value": 1}]}]}])
    _inline(owner, certain)
    _inline(owner, impossible)
    engine = _engine([owner, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.counter("0:1", "命中") == 1
    assert engine.counter("0:1", "否则") == 1


def test_multiplier_cap_and_counter_value_resolution():
    owner = make_unit(0, 1, 0, pa=1000)
    foe = make_unit(1, 2, 0, hp=100000, pd=100)
    plugin = _plugin("测试:倍率封顶", [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "倍率封顶", "cap": 1.0, "counter": "降低量"}]},
        {"when": "出手结算后", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "加状态", "name": "生命补给", "tags": ["灵初", "正面"], "params": {"value": 0},
             "value_from_counter": {"name": "降低量", "factor": 20000, "field": "params.value"}},
            {"effect": "改阵营资源", "resource": "通灵之魂", "value": 0, "side": "敌阵",
             "value_from_counter": {"name": "降低量", "factor": -0.02, "field": "value",
                                    "floor": True}}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    skill = {"id": 9003, "multiplier": 5.0, "count": 1}
    engine.execute(engine.units["0:1"], "ultimate", skill, targets=["1:2"])
    assert engine.counter("0:1", "降低量") == 400            # 500% → 100%，降低 400 个百分点
    assert engine.statuses.get("0:1", "生命补给").params["value"] == 400 * 20000
    engine.resources[1]["通灵之魂"] = {"value": 20, "max": None}
    engine.fire("出手结算后", actor=engine.units["0:1"], target=None)
    assert engine.resources[1]["通灵之魂"]["value"] == 12     # 降低 floor(400 × 0.02) = 8 点


def test_destroy_damage_uses_defense_when_asked():
    owner = make_unit(0, 1, 0, pd=2000, md=1000)
    foe = make_unit(1, 2, 0, hp=100000)
    plugin = _plugin("测试:双防毁灭", [
        {"when": "开战", "target": "敌阵全体", "do": [
            {"effect": "毁灭伤害", "rate": 0.6, "of": "双防"}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    assert engine.units["1:2"].hp == 100000 - 1200            # 60% × max(超物防 2000, 超魔防 1000)


# ---- 新条件 ----

def test_new_conditions_are_evaluated():
    owner = make_unit(0, 1, 0, hp=1000)
    ally = make_unit(0, 2, 1, job=23)
    foe = make_unit(1, 3, 0, hp=1000)
    engine = _engine([owner, ally, foe], elite_hunt=True)
    engine.begin()
    owner_state = engine.units["0:1"]
    owner_state.element = "23"
    ally_state = engine.units["0:2"]
    ally_state.element = "24"
    ctx = _ctx(engine, owner=owner_state, target=engine.units["1:3"])

    owner_state.hp = 200
    assert matches({"owner.hp_rate_lt": 0.3}, ctx)
    owner_state.hp = 1000
    assert not matches({"owner.hp_rate_lt": 0.3}, ctx)
    assert matches({"owner.alive": True}, ctx)
    assert matches({"scene.elite_hunt": True}, ctx)
    assert matches({"owner.element_in": ["23", "25"]}, ctx)
    assert not matches({"owner.element_in": ["21"]}, ctx)
    engine.resources[0]["闪避灵力"] = {"value": 400, "max": None}
    assert matches({"team.resource_gte": {"name": "闪避灵力", "value": 400}}, ctx)
    assert not matches({"team.resource_gte": {"name": "闪避灵力", "value": 401}}, ctx)
    assert matches({"enemy.same_slot_alive": True}, ctx)      # 敌方 1:3 与自身同为格子 0
    engine.units["1:3"].alive = False
    assert matches({"enemy.same_slot_alive": False}, ctx)

    engine.add_status("0:1", Status("斩神使命", "测试", charges=1), "测试")
    assert not matches({"owner.status_charges_lte": {"name": "斩神使命", "value": 0}}, ctx)
    engine.statuses.remove("0:1", "斩神使命")
    assert matches({"owner.status_charges_lte": {"name": "斩神使命", "value": 0}}, ctx)

    assert matches({"enemy.no_action_count_lte": 0}, ctx)
    engine.units["1:3"].alive = True
    engine.add_status("1:3", Status("灵力枷锁", "测试", tags=("灵初", "负面")), "测试")
    assert not matches({"enemy.no_action_count_lte": 0}, ctx)
    assert matches({"enemy.no_action_count_lte": 1}, ctx)

    hit = {"multiplier": 2.0}
    assert matches({"event.multiplier_lt": 4}, _ctx(engine, owner=owner_state, event_hit=hit))
    assert not matches({"event.multiplier_lt": 2}, _ctx(engine, owner=owner_state, event_hit=hit))
    assert matches({"event.distinct_index_gte": 2},
                   _ctx(engine, owner=owner_state, event_distinct_index=2))


# ---- 新选择器 ----

def test_new_selectors_pick_expected_units():
    owner = make_unit(0, 1, 0, job=23)                        # 持有者自己在第 0 横排最前
    back_balance = [make_unit(0, 2, 3, job=23), make_unit(0, 3, 6, job=23),
                    make_unit(0, 4, 4, job=24), make_unit(0, 5, 7, job=23)]
    deep_balance = make_unit(0, 6, 8, job=23)
    foe = make_unit(1, 9, 0)
    mark_holder = make_unit(0, 10, 1)
    dead = make_unit(0, 11, 2, hp=5000)
    engine = _engine([owner] + back_balance + [deep_balance, foe, mark_holder, dead])
    engine.begin()
    ctx = _ctx(engine, owner=engine.units["0:1"])
    assert select("己阵站位最后4位神平衡其他精灵", {}, ctx, engine.units) == \
        ["0:6", "0:5", "0:3", "0:2"]                          # 纵深优先、同纵深取格子编号大的；不含持有者、不含神盾
    assert select("己阵各横排首位其他存活精灵", {}, ctx, engine.units) == ["0:2", "0:10", "0:11"]
    engine.add_status("0:10", Status("葬神不息", "测试", tags=("灵初", "正面")), "测试")
    assert select("拥有[葬神不息]的所有精灵", {}, ctx, engine.units) == ["0:10"]
    engine.units["0:11"].alive = False
    assert select("己阵死亡生命值上限最高1位", {}, ctx, engine.units) == ["0:11"]

    engine.current_targets = ["1:9"]
    assert select("敌阵与自身同站位否则目标", {}, ctx, engine.units) == ["1:9"]
    assert select("攻击目标中站位最后2位", {},
                  _ctx(engine, owner=engine.units["0:1"], targets=["1:9"]),
                  engine.units) == ["1:9"]

    engine.units["0:10"].hp = 10
    engine.units["0:2"].hp = 900
    engine.add_status("0:2", Status("命尽无常", "测试", tags=("灵初", "正面")), "测试")
    engine.add_status("0:10", Status("命尽无常", "测试", tags=("灵初", "正面")), "测试")
    engine.add_status("0:10", Status("连携储备", "测试", charges=1), "测试")
    assert select("己阵拥有[命尽无常]的存活精灵中拥有[连携储备]较少的1位", {}, ctx,
                  engine.units) == ["0:2"]


def test_enemy_selectors_and_queue_based_selector():
    owner = make_unit(0, 1, 0)
    fire_ally = make_unit(0, 2, 1)
    fire_ally["element"] = "23"
    grass_ally = make_unit(0, 3, 2)
    grass_ally["element"] = "21"
    weak = make_unit(1, 4, 0)
    strong = make_unit(1, 5, 4)
    for unit, power in ((weak, 100), (strong, 900)):
        unit["power_max"] = power
    engine = _engine([owner, fire_ally, grass_ally, weak, strong])
    engine.begin()
    engine.begin_round(1)
    ctx = _ctx(engine, owner=engine.units["0:1"])
    assert select("敌阵存活极限战斗力最高1位", {}, ctx, engine.units) == ["1:5"]
    assert select("敌阵各横排首位", {}, ctx, engine.units) == ["1:4", "1:5"]
    assert select("己阵下1位神火光幻存活精灵", {}, ctx, engine.units) == ["0:2"]
    picks = select("敌阵随机1位", {}, ctx, engine.units)
    assert len(picks) == 1 and picks[0] in ("1:4", "1:5")


def test_conjunct_with_own_subject_does_not_inherit_previous_target():
    """「令目标获得[X]，并令自身获得…灵盾」：自带主语的并列片段不承接前一段目标（炼金 6506 超杀）。"""
    from aoqi_sim import clauses
    plugin, rest = clauses.translate_partial(
        "出手后，令目标获得[超杀封印]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效），"
        "并令自身获得自身50%基础生命值上限的灵盾", "ultimate", "子句:6506:ultimate:1")
    assert rest == []
    assert [trigger["target"] for trigger in plugin["triggers"]] == ["目标", "自身"]
