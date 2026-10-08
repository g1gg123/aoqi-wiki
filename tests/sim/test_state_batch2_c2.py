# -*- coding: utf-8 -*-
"""专用状态第 2 批 C2：新积木、条件、选择器与技能骨架的合成测试（不依赖抓包数据）。

覆盖：`按次数触发`、`每种属性本回合一次` + `清回合标记`、`消耗计数并吸收`、`按攻击递减`、
`按计数改状态`、`按持有份数毁灭`、`按条件改属性`、`加状态.permanent`、`按数量加状态` 的
`count_enemy_pending`/`permanent`/`cost`、`随机选择执行.chance`、`毁灭伤害.value_of_hit + min_rate_of_hit`，
以及本批新增的条件与选择器、「攻击1纵列精灵」骨架。全部为「待验证」口径。
"""
import pytest

from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin, matches, select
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

def test_parse_skill_column_attack_is_per_target():
    parsed = parse_skill("攻击1纵列精灵，造成150%攻击伤害")
    assert parsed["attack"]["count"] == 3
    assert parsed["attack"]["multiplier"] == 1.5      # 没有「合计」：每位各 150%
    assert parsed["attack"]["target_rule"] == {"kind": "纵列"}
    assert parsed["clauses"] == []


# ---- 新积木 ----

def test_trigger_per_count_fires_on_the_nth_time():
    owner = make_unit(0, 1, 0, pa=1000)
    foe = make_unit(1, 2, 0, hp=100000, pd=100)
    plugin = _plugin("测试:按次数触发", [
        {"when": "受击后", "if": {"target.is_owner": True}, "target": "行动者", "do": [
            {"effect": "按次数触发", "name": "第三次", "count": 3, "max_triggers": 1, "effects": [
                {"effect": "改计数", "name": "已触发", "value": 1}]}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    for _ in range(5):
        engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["0:1"],
                    event_damage=1, event_hit={})
    assert engine.counter("1:2", "第三次") == 3                 # 计数记在行动者身上
    assert engine.counter("1:2", "第三次·已触发") == 1          # 达到阈值后只再触发 1 次


def test_trigger_per_count_can_track_each_target_separately():
    owner = make_unit(0, 1, 0)
    foes = [make_unit(1, 2, 0), make_unit(1, 3, 1)]
    plugin = _plugin("测试:按目标计数", [
        {"when": "受击后", "if": {"target.is_owner": True}, "target": "行动者", "do": [
            {"effect": "按次数触发", "name": "被攻击", "per_target": True, "count": 2,
             "max_triggers": 1, "effects": [
                 {"effect": "改计数", "name": "已受到两次", "value": 1}]}]}])
    _inline(owner, plugin)
    engine = _engine([owner] + foes)
    engine.begin()
    for foe in (foes[0], foes[1], foes[0], foes[1]):
        engine.fire("受击后", actor=engine.units[foe["uid"]], target=engine.units["0:1"],
                    event_damage=1, event_hit={})
    # per_target：计数名拼上目标 uid，记在被打的那位身上（嵌套积木只作用于该目标）
    assert engine.counter("1:2", "被攻击·1:2") == 2
    assert engine.counter("1:3", "被攻击·1:3") == 2
    assert engine.counter("1:2", "已受到两次") == 1
    assert engine.counter("1:3", "已受到两次") == 1


def test_each_element_once_per_round_and_marker_reset():
    owner = make_unit(0, 1, 0)
    plugin = _plugin("测试:每属性一次", [
        {"when": "受击后", "if": {"target.is_owner": True}, "target": "自身", "do": [
            {"effect": "每种属性本回合一次", "name": "奥秘灵力", "element": "actor", "effects": [
                {"effect": "改计数", "name": "奥秘灵力", "value": 1}]}]},
        {"when": "大回合开始", "target": "自身", "do": [
            {"effect": "清回合标记", "prefix": "已给·奥秘灵力"}]}])
    _inline(owner, plugin)
    foes = [make_unit(1, 2, 0), make_unit(1, 3, 1), make_unit(1, 4, 2)]
    foes[0]["element"] = "23"
    foes[1]["element"] = "23"
    foes[2]["element"] = "24"
    engine = _engine([owner] + foes)
    engine.begin()
    for foe in foes:
        engine.fire("受击后", actor=engine.units[foe["uid"]], target=engine.units["0:1"],
                    event_damage=1, event_hit={})
    assert engine.counter("0:1", "奥秘灵力") == 2                # 神火两位只算 1 层，神暗 1 层
    engine.begin_round(2)
    assert engine.counter("0:1", "已给·奥秘灵力·23") == 0
    engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["0:1"],
                event_damage=1, event_hit={})
    assert engine.counter("0:1", "奥秘灵力") == 3


def test_consume_counter_and_absorb_souls_per_point():
    owner = make_unit(0, 1, 0)
    foe = make_unit(1, 2, 0)
    plugin = _plugin("测试:消耗计数并吸收", [
        {"when": "受击后", "if": {"target.is_owner": True}, "target": "自身", "do": [
            {"effect": "消耗计数并吸收", "name": "凛冬灵力", "per": 2}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_counter("0:1", "凛冬灵力", 3, "测试")
    engine.resources[1]["通灵之魂"] = {"value": 5, "max": None}
    engine.fire("受击后", actor=engine.units["1:2"], target=engine.units["0:1"],
                event_damage=1, event_hit={})
    assert engine.counter("0:1", "凛冬灵力") == 0                # 点数全部消耗
    assert engine.resources[1]["通灵之魂"]["value"] == 0         # 3 点 × 2 = 6 > 5，按剩余吸收


def test_attack_decay_reduces_status_value_and_removes_it():
    owner = make_unit(0, 1, 0)
    plugin = _plugin("测试:按攻击递减", [
        {"when": "受击后", "if": {"actor.is_owner": True, "owner.status": "固伤提升"},
         "target": "自身", "do": [
             {"effect": "按攻击递减", "name": "固伤提升", "value": 2000}]}])
    _inline(owner, plugin)
    engine = _engine([owner, make_unit(1, 9, 0)])
    engine.begin()
    engine.add_status("0:1", Status("固伤提升", "测试", tags=("灵初", "正面"),
                                    params={"value": 8000}), "测试")
    for expected in (6000, 4000, 2000):
        engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:9"],
                    event_damage=1, event_hit={})
        assert engine.statuses.get("0:1", "固伤提升").params["value"] == expected
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:9"],
                event_damage=1, event_hit={})
    assert not engine.statuses.has("0:1", "固伤提升")            # 到 0 整份移除


def test_status_from_counter_uses_accumulated_value():
    owner = make_unit(0, 1, 0)
    plugin = _plugin("测试:按计数改状态", [
        {"when": "完整回合结束后", "target": "自身", "do": [
            {"effect": "改计数", "name": "死令暴击累加", "value": 1, "cap": 20}]},
        {"when": "完整回合结束后", "if": {"owner.counter_gte":
                                          {"name": "死令暴击累加", "value": 1}},
         "target": "自身", "do": [
             {"effect": "按计数改状态", "name": "暴击率提升", "counter": "死令暴击累加",
              "factor": 0.05, "tags": ["灵初", "正面"], "max_stacks": 1,
              "duration": {"unit": "出手", "left": 1}, "param_key": "value"}]}])
    _inline(owner, plugin)
    engine = _engine([owner, make_unit(1, 9, 0)])
    engine.begin()
    for times in (1, 2, 3):
        engine.fire("完整回合结束后", event_team=0)
        assert engine.statuses.get("0:1", "暴击率提升").params["value"] == pytest.approx(0.05 * times)
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(0.15)


def test_destroy_by_held_charges_uses_each_target_count():
    owner = make_unit(0, 1, 0, pa=1000, ma=1000)
    foe = make_unit(1, 2, 0, hp=100000)
    plugin = _plugin("测试:按持有份数毁灭", [
        {"when": "出手结算后", "if": {"actor.is_owner": True}, "target": "攻击目标全体", "do": [
            {"effect": "按持有份数毁灭", "name": "惊霆雷涌", "factor": 100, "times": 1}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_status("1:2", Status("惊霆雷涌", "测试", charges=2, tags=("灵初", "负面")), "测试")
    engine.current_targets = ["1:2"]
    engine.fire("出手结算后", actor=engine.units["0:1"], target=engine.units["1:2"])
    # 2 份 × 100 = 200% 双攻最大值（1000）
    assert engine.units["1:2"].hp < 100000


def test_switch_element_to_counter_lowest_power_enemy_and_revert():
    table = {"coeffs": {"23": {"21": 1.5}, "21": {"23": 0.5}}, "weak": 0.8, "strong": 1.2}
    owner = make_unit(0, 1, 0)
    owner["element"] = "24"
    weak = make_unit(1, 2, 0)
    weak["element"] = "21"
    weak["power_max"] = 100
    strong = make_unit(1, 3, 1)
    strong["element"] = "25"
    strong["power_max"] = 900
    plugin = _plugin("测试:按条件改属性", [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "按条件改属性", "scope": "克制敌阵存活极限战斗力最低1位的属性", "unless_restrained": True,
             "duration": "出手"}]}])
    _inline(owner, plugin)
    engine = _engine([owner, weak, strong], restraint=table)
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", {"id": 9001, "multiplier": 1.0, "count": 1})
    assert engine.units["0:1"].element == "24"                   # 出手结束后变回原属性


def test_switch_element_picks_the_countering_enemy():
    table = {"coeffs": {"22": {"24": 1.5}, "23": {"24": 0.5}}, "weak": 0.8, "strong": 1.2}
    owner = make_unit(0, 1, 0)
    owner["element"] = "23"
    enemy = make_unit(1, 2, 0)
    enemy["element"] = "24"
    enemy["power_max"] = 500
    plugin = _plugin("测试:按条件改属性2", [
        {"when": "出手前", "if": {"actor.is_owner": True}, "target": "自身", "do": [
            {"effect": "按条件改属性", "scope": "克制敌阵存活极限战斗力最低1位的属性", "unless_restrained": True,
             "duration": "出手"}]}])
    _inline(owner, plugin)
    engine = _engine([owner, enemy], restraint=table)
    engine.begin()
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.units["0:1"].element == "22"                   # 神水克制神暗：自身（神火）变为神水


def test_permanent_status_and_count_enemy_pending():
    def run(resist):
        owner = make_unit(0, 1, 0)
        foe = make_unit(1, 2, 0)
        foe["panel"]["抵抗之力"] = resist
        plugin = _plugin("测试:最速之矛", [
            {"when": "出手前", "if": {"actor.is_owner": True}, "target": "攻击目标全体", "do": [
                {"effect": "按数量加状态", "name": "受伤提升", "tags": ["灵初", "负面"],
                 "params": {"value": 0.2}, "permanent": True,
                 "cost": {"kind": "抵抗之力", "value": 88}, "count_enemy_pending": True}]}])
        _inline(owner, plugin)
        engine = _engine([owner, foe])
        engine.begin()
        engine.begin_round(1)                                    # 建队后敌方仍在常规队列里
        engine.current_targets = ["1:2"]
        engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
        return engine

    # 目标抵抗之力足够：消耗 88 点令该效果无效（官方说明「目标可消耗88点[抵抗之力]令该效果无效」）
    engine = run(100)
    assert engine.statuses.get("1:2", "受伤提升") is None
    assert engine.powers[("1:2", "抵抗之力")] == 12
    # 抵抗之力不足：永久获得[受伤提升·20%]
    engine = run(0)
    status = engine.statuses.get("1:2", "受伤提升")
    assert status is not None and status.duration is None        # 永久
    assert status.params["value"] == pytest.approx(0.2)


def test_random_choice_with_chance_gates_the_branch():
    owner = make_unit(0, 1, 0)
    certain = _plugin("测试:随机1", [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "随机选择执行", "selector": "自身", "chance": 1.0, "effects": [
                {"effect": "改计数", "name": "命中", "value": 1}]}]}])
    impossible = _plugin("测试:随机0", [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "随机选择执行", "selector": "自身", "chance": 0.0001, "effects": [
                {"effect": "改计数", "name": "未命中", "value": 1}]}]}])
    _inline(owner, certain)
    _inline(owner, impossible)
    engine = _engine([owner, make_unit(1, 9, 0)], seed=7)
    engine.begin()
    assert engine.counter("0:1", "命中") == 1
    assert engine.counter("0:1", "未命中") == 0


def test_destroy_from_hit_value_with_minimum():
    owner = make_unit(0, 1, 0, pa=1000, ma=1000)
    foe = make_unit(1, 2, 0, hp=1000000)
    plugin = _plugin("测试:杀神戮魂", [
        {"when": "受击后", "if": {"actor.is_owner": True}, "target": "目标同横排生命上限最高1位",
         "do": [{"effect": "毁灭伤害", "value_of_hit": True, "rate_of_hit": 0.5,
                 "min_rate_of_hit": 5000}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    # 倍率百分数 10 × 5000 = 50000 的下限高于 100 × 50% = 50，按下限结算
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"],
                event_damage=100, event_hit={"multiplier": 0.1})
    assert engine.units["1:2"].hp == 1000000 - 50000
    # 本次攻击伤害 400000 × 50% = 200000 高于下限，按伤害结算
    engine.fire("受击后", actor=engine.units["0:1"], target=engine.units["1:2"],
                event_damage=400000, event_hit={"multiplier": 0.1})
    assert engine.units["1:2"].hp == 1000000 - 50000 - 200000


# ---- 新条件 ----

def test_actor_pending_action_reads_the_turn_queue():
    owner = make_unit(0, 1, 0)
    foe = make_unit(1, 2, 0)
    plugin = _plugin("测试:未出手条件", [
        {"when": "攻击前", "if": {"actor.pending_action": True}, "target": "自身", "do": [
            {"effect": "改计数", "name": "未出手", "value": 1}]}])
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    engine.begin_round(1)
    assert matches({"actor.pending_action": True},
                   _ctx(engine, owner=engine.units["0:1"], team=0, actor=engine.units["1:2"]))
    engine.queue.remove("1:2")
    assert not matches({"actor.pending_action": True},
                       _ctx(engine, owner=engine.units["0:1"], team=0, actor=engine.units["1:2"]))


def test_same_row_and_column_dead_conditions():
    owner = make_unit(0, 1, 0)                                  # 横排 0、纵列 0
    same_row = make_unit(0, 2, 3)                               # 横排 0、纵列 1
    same_column = make_unit(0, 3, 1)                            # 横排 1、纵列 0
    other = make_unit(0, 4, 5)                                  # 横排 2、纵列 1
    engine = _engine([owner, same_row, same_column, other, make_unit(1, 9, 8)])
    engine.begin()
    ctx = _ctx(engine, owner=engine.units["0:1"])
    assert matches({"owner.same_row_dead": True}, dict(ctx, target=engine.units["0:2"]))
    assert not matches({"owner.same_row_dead": True}, dict(ctx, target=engine.units["0:3"]))
    assert matches({"owner.same_column_dead": True}, dict(ctx, target=engine.units["0:3"]))
    assert not matches({"owner.same_column_dead": True}, dict(ctx, target=engine.units["0:2"]))


def test_job_race_and_element_conditions():
    owner = make_unit(0, 1, 0)
    owner["job"] = 26                                            # 神召唤师
    strong = make_unit(0, 2, 1, race_id=7337, base_race_id=7337)
    engine = _engine([owner, strong, make_unit(1, 9, 8)])
    engine.begin()
    engine.units["0:2"].element = "24"
    owner_state = engine.units["0:1"]
    owner_state.element = "24"
    ctx = _ctx(engine, owner=owner_state, actor=engine.units["0:2"])
    assert matches({"owner.jobs_in": [26, 36]}, ctx)
    assert not matches({"owner.jobs_in": [29, 39]}, ctx)
    assert matches({"actor.same_element_race": [7337]}, ctx)
    assert matches({"actor.element_in": ["24"]}, ctx)
    assert matches({"owner.race_in": [1]}, ctx)
    assert matches({"any_race_alive": [7337]}, ctx)
    assert not matches({"any_race_alive": [9999]}, ctx)


def test_row_kind_conditions_count_both_sides():
    units = [make_unit(0, 1, 0), make_unit(0, 2, 1), make_unit(0, 3, 2),
             make_unit(1, 4, 0), make_unit(1, 5, 1)]
    for unit, element in zip(units, ("21", "22", "23", "24", "25")):
        unit["element"] = element
    engine = _engine(units)
    engine.begin()
    ctx = _ctx(engine, owner=engine.units["0:1"])
    # 横排 = slot % 3：第 0 排有己阵 21、敌阵 24（2 种）；第 1 排有己阵 22、敌阵 25（2 种）；第 2 排只有己阵 23
    assert not matches({"both_sides.row_element_kinds_gte": 3}, ctx)
    assert matches({"both_sides.row_element_kinds_gte": 2}, ctx)
    assert matches({"both_sides.row_god_element_kinds_gte": 2}, ctx)
    engine.units["0:3"].element = "27"                          # 第 2 排仍只有 1 种
    assert matches({"both_sides.row_element_kinds_gte": 2}, ctx)


def test_team_status_and_speed_conditions():
    owner = make_unit(0, 1, 0)
    ally = make_unit(0, 2, 3, speed=50)                         # 与持有者同横排（slot % 3 == 0）
    engine = _engine([owner, ally, make_unit(1, 9, 0)])
    engine.begin()
    ctx = _ctx(engine, owner=engine.units["0:1"])
    assert matches({"owner.team_no_status": "集中"}, ctx)
    engine.add_status("0:2", Status("集中·全体", "测试", tags=("正面",)), "测试")
    assert matches({"owner.team_has_status": "集中"}, ctx)          # 按前缀匹配「集中·全体」
    assert not matches({"owner.team_no_status": "集中"}, ctx)
    assert matches({"owner.row_speed_gt_enemy": True}, ctx)         # 150 > 100
    engine.units["0:2"].panel["速度"] = 0
    assert not matches({"owner.row_speed_gt_enemy": True}, ctx)


def test_enemy_same_row_status_condition():
    owner = make_unit(0, 1, 0)
    foe = make_unit(1, 2, 0)
    engine = _engine([owner, foe])
    engine.begin()
    ctx = _ctx(engine, owner=engine.units["0:1"])
    assert not matches({"enemy.same_row_status": "龙尊权能"}, ctx)
    engine.add_status("1:2", Status("龙尊权能", "测试", tags=("正面",)), "测试")
    assert matches({"enemy.same_row_status": "龙尊权能"}, ctx)


# ---- 新选择器 ----

def test_new_selectors_pick_expected_units():
    owner = make_unit(0, 1, 3)                                  # 横排 0、纵深 1
    front = make_unit(0, 2, 0)                                  # 与持有者同横排、纵深 0（身前相邻）
    behind = make_unit(0, 3, 6)                                 # 与持有者同横排、纵深 2
    foe_front = make_unit(1, 5, 0, race_id=5)                              # 横排 0、纵深 0
    foe_back = make_unit(1, 6, 6, race_id=5)                               # 横排 0、纵深 2
    other_column = make_unit(0, 4, 4)                           # 横排 1、纵深 1
    engine = _engine([owner, front, behind, foe_front, foe_back, other_column])
    engine.begin()
    ctx = _ctx(engine, owner=engine.units["0:1"])
    engine.add_status("0:4", Status("爱侣", "测试", tags=("灵初", "正面")), "测试")
    assert select("自身及持有[爱侣]的存活精灵", {}, ctx, engine.units) == ["0:1", "0:4"]
    assert select("双方全体", {}, ctx, engine.units) == ["0:2", "0:1", "0:4", "0:3", "1:5", "1:6"]
    assert select("双方全体", {"race_in": [5]}, ctx, engine.units) == ["1:5", "1:6"]
    assert select("敌阵同横排最前和最后", {}, ctx, engine.units) == ["1:5", "1:6"]
    assert select("敌阵生命值上限最高1位存活精灵", {}, ctx, engine.units) == ["1:5"]
    assert select("自身及身前1位存活精灵", {}, ctx, engine.units) == ["0:1", "0:2"]
    assert select("自身同纵列其他存活", {}, ctx, engine.units) == ["0:4"]      # 格号 3（纵深 1）的同纵列：同阵营同纵深的其他单位
    assert select("敌阵与自身同纵列存活精灵", {}, ctx, engine.units) == []      # 敌方都在格号 0/6（纵列 0/2）


def test_queue_and_actor_based_selectors():
    owner = make_unit(0, 1, 0, job=22)              # 第 0 横排（slot % 3 == 0）
    attacker = make_unit(1, 2, 0)                   # 第 0 横排
    row_back = make_unit(1, 3, 3)                   # 第 0 横排更靠后
    other_row = make_unit(1, 4, 4)                  # 第 1 横排
    engine = _engine([owner, attacker, row_back, other_row])
    engine.begin()
    engine.begin_round(1)
    engine.turn_actors[0].append("0:1")
    ctx = _ctx(engine, owner=engine.units["0:1"], actor=engine.units["1:2"],
               target=engine.units["1:2"])
    assert select("敌阵本大回合未出手1位", {}, ctx, engine.units) == ["1:2"]
    assert select("行动者同横排末位", {}, ctx, engine.units) == ["1:3"]
    assert select("自身身后神攻1位", {}, ctx, engine.units) == []
    engine.queue.queues[1] = ["1:4", "1:2"]
    assert select("敌阵本大回合未出手1位", {}, ctx, engine.units) == ["1:4"]


def test_previous_actor_selector_reads_action_history():
    """「己阵上1位出手的精灵」= 本方最近一次出手的其他单位，跨完整回合也记得（不随 end_turn 清空）。"""
    owner = make_unit(0, 1, 0)
    previous = make_unit(0, 2, 1)
    other = make_unit(0, 3, 2)
    engine = _engine([owner, previous, other, make_unit(1, 9, 0)])
    engine.begin()
    engine.team_action_history[0].extend(["0:3", "0:2", "0:1"])
    engine.end_turn(0)
    assert select("己阵上1位出手的精灵", {}, _ctx(engine, owner=engine.units["0:1"]),
                  engine.units) == ["0:2"]
    engine.team_action_history[0].extend(["0:1"])            # 持有者自己连续出手：仍取最近的其他单位
    assert select("己阵上1位出手的精灵", {}, _ctx(engine, owner=engine.units["0:1"]),
                  engine.units) == ["0:2"]


# ---- 新句式 ----

def test_shared_trigger_count_pool():
    unit = make_unit(0, 7136, 0)
    plugin, rest = translate_partial("进入战斗时，自身与自身的契约精灵获得2次[莲座祝福]（共享触发次数）",
                                     "legend", "子句:7136:legend:3")
    assert rest == []
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "自身及契约精灵"
    effect = trigger["do"][0]
    assert effect["name"] == "莲座祝福" and effect["charges"] == 2 and effect["shared"] == 2


def test_enemy_same_row_front_and_back_status_grant():
    plugin, rest = translate_partial("进入战斗时，令敌阵同横排站位最前和最后的精灵分别获得1次[幻奏迷心]",
                                     "legend", "子句:7210:legend:3")
    assert rest == []
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "敌阵同横排最前和最后"
    assert trigger["do"][0]["name"] == "幻奏迷心" and trigger["do"][0]["charges"] == 1


def test_turn_pair_clause_builds_independent_counter():
    plugin, rest = translate_partial(
        "出手后，若自身拥有[竞技专精]状态，则第2、4个己阵完整回合结束后，令自身获得1次[连携]",
        "ultimate", "子句:7529:ultimate:2")
    assert rest == []
    whens = [trigger["when"] for trigger in plugin["triggers"]]
    assert whens == ["出手结算后", "完整回合结束后"]
    # 每次超杀各挂一份独立计时；经过第 2、4 个己阵完整回合结束时各给 1 次[连携]
    assert plugin["triggers"][0]["do"][0]["name"] == "命运轮转·计时"
    timer = plugin["triggers"][1]["do"][0]
    assert timer["effect"] == "独立计时触发" and timer["fire_at"] == [2, 4] and timer["turns"] == 4


def test_turn_pair_timers_fire_on_second_and_fourth_turn_each():
    plugin, rest = translate_partial(
        "出手后，若自身拥有[竞技专精]状态，则第2、4个己阵完整回合结束后，令自身获得1次[连携]",
        "ultimate", "子句:7529:ultimate:2")
    owner = make_unit(0, 1, 0)
    foe = make_unit(1, 2, 0, hp=10 ** 9)
    _inline(owner, plugin)
    engine = _engine([owner, foe])
    engine.begin()
    engine.add_status("0:1", Status("竞技专精", "测试", tags=("灵初", "正面")), "测试")
    given = []
    engine.grant_extra_action = lambda uid, kind, source, times=1: given.append(times)
    engine.begin_round(1)
    engine.execute(engine.units["0:1"], "ultimate", {"id": 9001, "multiplier": 1.0, "count": 1})
    engine.end_turn(0)                       # 第 1 个己阵完整回合（含这次超杀）
    assert given == []
    engine.end_turn(1)                       # 敌阵完整回合不计
    engine.end_turn(0)                       # 第 2 个
    assert given == [1]
    engine.execute(engine.units["0:1"], "ultimate", {"id": 9001, "multiplier": 1.0, "count": 1})
    engine.end_turn(0)                       # 第一次超杀的第 3 个；第二次超杀的第 1 个
    assert given == [1]
    engine.end_turn(0)                       # 第一次的第 4 个、第二次的第 2 个：各给 1 次
    assert given == [1, 1, 1]
    engine.end_turn(0)
    engine.end_turn(0)
    assert given == [1, 1, 1, 1]            # 第二次超杀的第 4 个
    assert not engine.statuses.get_all("0:1", "命运轮转·计时")
