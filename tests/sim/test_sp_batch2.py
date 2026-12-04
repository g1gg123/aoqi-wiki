"""SP 第二批机制：新增插件条件、选择器、积木与五组精灵（合成数据）。"""
import os

import pytest

from aoqi_sim.assemble import SPIRIT_PLUGINS, assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.effects import apply_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import PluginError, load_dir, load_plugin, matches, select
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPIRITS = load_dir(os.path.join(ROOT, "plugins", "spirits"))


def _engine(units, plugins=None, **scene):
    eng = Engine(make_input(units, **scene), plugins or {}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    return eng


def _with(unit, *pids):
    unit["plugins"] = list(pids)
    return {pid: SPIRITS[pid] for pid in pids}


def _psychic():
    return {"skill_id": 1, "spec": {"trigger": {}, "effect": {}, "rules": []}, "form": None}


def test_new_conditions_validate_and_match():
    owner = make_unit(0, 1, 0, hp=1000)
    actor = make_unit(0, 2, 1, job=22)
    enemy = make_unit(1, 9, 0)
    eng = _engine([owner, actor, enemy], resources={"0": {"圣裁灵力": {"value": 5}}, "1": {}})
    ctx = {"owner": eng.units["0:1"], "actor": eng.units["0:2"], "target": eng.units["1:9"],
           "team": 0, "statuses": eng.statuses, "unit_counters": eng.unit_counters,
           "engine": eng, "units": eng.units}
    eng.units["0:1"].hp = 800
    assert matches({"actor.base_job_in": ["神攻"]}, ctx)
    eng.add_status("0:2", Status("印记", "测试"), "测试")
    assert matches({"actor.status": "印记"}, ctx)
    assert matches({"owner.hp_shield_base_lt": 1.0}, ctx)
    assert not matches({"owner.hp_shield_base_gte": 1.0}, ctx)
    eng.unit_counters[("0:2", "本大回合出手次数")] = 1
    assert matches({"actor.first_action_round": True}, ctx)
    assert matches({"team.resource_between": {"name": "圣裁灵力", "min": 5, "max": 6}}, ctx)
    assert not matches({"team.resource_between": {"name": "不存在", "min": 1, "max": 2}}, ctx)
    for cond in ({"actor.base_job_in": ["神攻"]}, {"actor.status": "印记"},
                 {"owner.hp_shield_base_lt": 1.0}, {"actor.first_action_round": True},
                 {"team.resource_between": {"name": "圣裁灵力", "min": 1, "max": 6}}):
        load_plugin({"id": "校验", "name": "校验", "status": "待验证",
                     "triggers": [{"when": "开战", "if": cond, "target": "自身",
                                   "do": [{"effect": "改计数", "name": "校验", "value": 1}]}]})


def test_new_selectors_sort_by_job_power_and_slot():
    # E 系列 10-21 之后：按极限战力选人新增「已知战力 ≤ 白板固定值 14186 视为低于缺战力单位」的规则
    # （E 系列规格 F）；本用例验证按职业/战力的正常排序，所以战力都用白板固定值之上的数值。
    psychic = _psychic()
    owner = make_unit(0, 1, 8)
    balance = make_unit(0, 2, 4, job=23, psychic=psychic)
    shield = make_unit(0, 3, 1, job=24, psychic=psychic)
    attacker = make_unit(0, 4, 0, job=22, psychic=psychic, power_max=100000)
    speed = make_unit(0, 5, 3, job=21, psychic=psychic)
    low = make_unit(0, 6, 2, power_max=100000)
    high = make_unit(0, 7, 5, power_max=990000)
    marked_speed = make_unit(1, 8, 6, job=21, power_max=300000)
    marked_attack = make_unit(1, 9, 0, job=22, power_max=600000)
    other = make_unit(1, 10, 3, job=24, power_max=1000000)
    eng = _engine([owner, balance, shield, attacker, speed, low, high, marked_speed, marked_attack, other])
    ctx = {"owner": eng.units["0:1"], "actor": eng.units["0:4"], "team": 0}
    assert select("己阵神平衡或神盾通灵师", {}, ctx, eng.units) == ["0:3", "0:2"]
    assert select("己阵神攻或神速通灵师", {}, ctx, eng.units) == ["0:4", "0:5"]
    assert select("己阵其他存活极限战斗力最低1位", {}, ctx, eng.units) == ["0:3"]
    assert select("己阵其他存活极限战斗力最高1位", {}, ctx, eng.units) == ["0:7"]
    assert select("敌阵极限战斗力最高神攻或神速优先", {}, ctx, eng.units) == ["1:9"]
    eng.units["1:9"].alive = False
    assert select("敌阵极限战斗力最高神攻或神速优先", {}, ctx, eng.units) == ["1:8"]
    eng.units["1:8"].alive = False
    assert select("敌阵极限战斗力最高神攻或神速优先", {}, ctx, eng.units) == ["1:10"]


def test_per_actor_limit_allows_one_trigger_per_actor_each_round():
    owner = make_unit(0, 1, 0, plugins=["计数插件"])
    a = make_unit(0, 2, 1)
    b = make_unit(0, 3, 2)
    plugin = load_plugin({"id": "计数插件", "name": "计数插件", "status": "待验证", "triggers": [
        {"when": "出手结算后", "if": {"actor.side": "己阵", "actor.is_owner": False},
         "target": "自身", "limit": {"per_round": 1, "per_actor": True},
         "do": [{"effect": "改计数", "name": "触发", "value": 1}]}
    ]})
    eng = _engine([owner, a, b, make_unit(1, 9, 0, hp=10 ** 9)], {"计数插件": plugin})
    eng.begin()
    for uid in ("0:2", "0:2", "0:3", "0:3"):
        eng.fire("出手结算后", actor=eng.units[uid])
    assert eng.counter("0:1", "触发") == 2
    eng.begin_round(2)
    eng.fire("出手结算后", actor=eng.units["0:2"])
    assert eng.counter("0:1", "触发") == 3


def test_actor_based_shield_and_resource_set():
    owner = make_unit(0, 1, 0, hp=4000)
    actor = make_unit(0, 2, 1, hp=1200)
    eng = _engine([owner, actor, make_unit(1, 9, 0)], resources={"0": {"能量": {"value": 2}}, "1": {}})
    eng.begin()
    ctx = {"owner": eng.units["0:1"], "actor": eng.units["0:2"], "team": 0}
    apply_effect(eng, {"effect": "加灵盾", "base_hp_rate": 0.5, "base": "actor"}, ["0:2"], ctx, "测试")
    assert eng.units["0:2"].shield == 600
    eng.units["0:2"].hp = 200
    apply_effect(eng, {"effect": "回血", "base_hp_rate": 0.5, "base": "actor"}, ["0:2"], ctx, "测试")
    assert eng.units["0:2"].hp == 800
    apply_effect(eng, {"effect": "改阵营资源", "resource": "能量", "value": 9, "side": "己阵", "set": True},
                 [], ctx, "测试")
    assert eng.resources[0]["能量"]["value"] == 9


def test_absorb_transfers_critical_rate_and_block_power():
    owner = make_unit(0, 1, 0)
    target = make_unit(1, 9, 0)
    target["panel"]["暴击率"] = 0.4
    eng = _engine([owner, target])
    eng.begin()
    eng.add_bonus("1:9", "暴击率", 0.1, "flat", "已有加成")
    eng.add_counter("1:9", "格挡之力", 50, "测试")
    ctx = {"owner": eng.units["0:1"], "team": 0, "engine": eng}
    apply_effect(eng, {"effect": "吸收", "what": "暴击率", "max": 0.1}, ["1:9"], ctx, "测试")
    apply_effect(eng, {"effect": "吸收", "what": "格挡之力", "max": 100}, ["1:9"], ctx, "测试")
    assert eng.units["1:9"].panel["暴击率"] + eng.units["1:9"].mod("暴击率") == 0.4
    assert eng.units["0:1"].mod("暴击率") == 0.1
    assert eng.counter("1:9", "格挡之力") == 0
    assert eng.counter("0:1", "格挡之力") == 50


def test_restrained_multiplier_reduces_enemy_souls_by_whole_units():
    owner = make_unit(0, 1, 0, plugins=["降魂"])
    plugin = load_plugin({"id": "降魂", "name": "降魂", "status": "待验证", "triggers": [
        {"when": "出手结算后", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "按克制倍率降魂", "per": 2.0}]}
    ]})
    eng = _engine([owner, make_unit(1, 9, 0)], {"降魂": plugin},
                  resources={"0": {}, "1": {"通灵之魂": {"value": 5}}})
    eng.begin()
    eng.current_restrained_multiplier = 5.2
    eng.fire("出手结算后", actor=eng.units["0:1"])
    assert eng.resources[1]["通灵之魂"]["value"] == 3


def test_all_new_spirit_plugins_are_registered_and_loadable():
    new_ids = {"精灵:6576:气运纵横", "精灵:6586:命运辅助", "精灵:7319:克制降魂",
               "精灵:7403:奈非利塔", "精灵:7237:圣裁灵力", "精灵:7545:解神"}
    assert new_ids <= set(SPIRITS)
    for race, registrations in SPIRIT_PLUGINS.items():
        for plugin_id, _ in registrations:
            assert plugin_id in SPIRITS, (race, plugin_id)
    assert any(pid == "精灵:6576:气运纵横" for pid, _ in SPIRIT_PLUGINS[6576])
    assert any(pid == "精灵:6586:命运辅助" for pid, _ in SPIRIT_PLUGINS[6586])
    assert any(pid == "精灵:7319:克制降魂" for pid, _ in SPIRIT_PLUGINS[7319])
    assert any(pid == "精灵:7237:圣裁灵力" for pid, _ in SPIRIT_PLUGINS[7237])
    assert any(pid == "精灵:7545:解神" for pid, _ in SPIRIT_PLUGINS[7545])
    assert any(pid == "精灵:7545:解神" for pid, _ in SPIRIT_PLUGINS[7546])
    assert not any(pid == "精灵:7319:克制降魂" for pid, _ in SPIRIT_PLUGINS[5700])


def test_per_actor_limit_requires_a_round_or_battle_cap():
    with pytest.raises(PluginError):
        load_plugin({"id": "错误限制", "name": "错误限制", "status": "待验证", "triggers": [
            {"when": "开战", "target": "自身", "limit": {"per_actor": True},
             "do": [{"effect": "改计数", "name": "x", "value": 1}]}
        ]})


def test_myself_eternal_grants_luck_and_absorbs_before_attack():
    owner = make_unit(0, 1, 0, plugins=["精灵:6576:气运纵横"])
    target = make_unit(1, 9, 0)
    target["panel"]["暴击率"] = 0.3
    eng = _engine([owner, target], {"精灵:6576:气运纵横": SPIRITS["精灵:6576:气运纵横"]})
    eng.begin()
    eng.add_counter("1:9", "格挡之力", 100, "测试")
    eng.fire("攻击前", actor=eng.units["0:1"], target=eng.units["1:9"])
    assert eng.statuses.has("0:1", "气运纵横")
    assert eng.units["0:1"].mod("暴击率") == 0.1
    assert eng.units["1:9"].panel["暴击率"] + eng.units["1:9"].mod("暴击率") == pytest.approx(0.2)
    assert eng.counter("0:1", "格挡之力") == 100
    assert eng.counter("1:9", "格挡之力") == 0


def test_luck_revival_consumes_crit_three_times_and_then_dies():
    owner = make_unit(0, 1, 0, hp=1000, plugins=["精灵:6576:气运纵横"])
    owner["panel"]["暴击率"] = 0.3
    enemy = make_unit(1, 9, 0)
    eng = _engine([owner, enemy], {"精灵:6576:气运纵横": SPIRITS["精灵:6576:气运纵横"]})
    eng.begin()
    for count in range(1, 4):
        if count > 1:
            eng.add_bonus("0:1", "暴击率", 0.3, "flat", "测试恢复")
        eng.units["0:1"].hp = 1
        eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 1, "测试", {})
        assert eng.units["0:1"].alive and eng.units["0:1"].hp == 450
        assert eng.unit_counters[("0:1", "气运纵横复活")] == count
    eng.add_bonus("0:1", "暴击率", 0.3, "flat", "测试恢复")
    eng.units["0:1"].hp = 1
    eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 1, "测试", {})
    assert not eng.units["0:1"].alive


def test_luck_revival_does_not_trigger_below_crit_threshold():
    owner = make_unit(0, 1, 0, hp=1000)
    owner["panel"]["暴击率"] = 0.29
    eng = _engine([owner, make_unit(1, 9, 0)])
    eng.begin()
    eng.add_status("0:1", Status("气运纵横", "测试"), "测试")
    eng.units["0:1"].hp = 1
    eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 1, "测试", {})
    assert not eng.units["0:1"].alive
    assert eng.unit_counters[("0:1", "气运纵横复活")] == 0


def test_myself_eternal_6586_supports_psychic_allies():
    owner = make_unit(0, 1, 0, hp=5000, race_id=6586, tags=["龙尊"], plugins=["精灵:6586:命运辅助"])
    balance = make_unit(0, 2, 1, hp=2000, job=23, psychic=_psychic())
    speed = make_unit(0, 3, 2, hp=1500, job=21, psychic=_psychic())
    eng = _engine([owner, balance, speed, make_unit(1, 9, 0, hp=10 ** 9)],
                  {"精灵:6586:命运辅助": SPIRITS["精灵:6586:命运辅助"]})
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    eng.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.units["0:2"].shield == 2000
    assert eng.statuses.has("0:3", "全伤提升")
    buff = eng.statuses.get("0:3", "全伤提升")
    assert buff.params["value"] == 6600 and buff.duration == {"unit": "出手", "left": 1}


def test_jiu_plugin_uses_action_total_restrained_multiplier():
    owner = make_unit(0, 1, 0, race_id=7319, element="21", plugins=["精灵:7319:克制降魂"])
    enemy_a = make_unit(1, 9, 0, element="22", hp=10 ** 9)
    enemy_b = make_unit(1, 8, 1, element="22", hp=10 ** 9)
    enemy_other = make_unit(1, 7, 2, element="23", hp=10 ** 9)
    restraint = {"coeffs": {"21": {"22": 1.5, "23": 1.0}}, "weak": 0.8, "strong": 1.2}
    eng = _engine([owner, enemy_a, enemy_b, enemy_other], {"精灵:7319:克制降魂": SPIRITS["精灵:7319:克制降魂"]},
                  resources={"0": {}, "1": {"通灵之魂": {"value": 4}}}, restraint=restraint)
    eng.begin()
    actor = eng.units["0:1"]
    skill = {"id": 101, "multiplier": 1.0}
    eng.execute(actor, "normal", skill, targets=["1:9", "1:8"], applied=[0, 0])
    # 2026-12-04 Wave 15（F2）：累计口径改为「技能倍率 × 克制 × 暴击 × 格挡」，两段各
    # 1.0 × 1.5 = 1.5 ⇒ 3.0（旧口径只加技能倍率，这里是 2.0；证据见 RULE_STATUS
    # 「通灵师克制降魂」与 tests/sim/test_wave15_restrained_drain.py）。
    assert eng.current_restrained_multiplier == 3.0
    assert eng.resources[1]["通灵之魂"]["value"] == 3
    eng.execute(actor, "normal", skill, targets=["1:7"], applied=[0])
    assert eng.current_restrained_multiplier == 0.0
    assert eng.resources[1]["通灵之魂"]["value"] == 3


def test_jiu_plugin_is_attached_only_when_its_clause_is_present():
    unit = make_unit(0, 1, 0, race_id=7319)
    unit["skills"]["ultimate"]["clauses"] = [
        "完整出手后，每造成200%属性克制的攻击伤害，就降低敌阵1点通灵之魂"]
    result = assemble_unit(unit, "", set(), ())
    assert result["clauses"] == []
    assert "精灵:7319:克制降魂" in unit["plugins"]


def test_nephilita_void_domain_grants_job_effects_once_per_actor():
    owner = make_unit(0, 1, 0, hp=1000, race_id=7403, tags=["龙尊"], plugins=["精灵:7403:奈非利塔"])
    attacker = make_unit(0, 2, 1, hp=1000, job=22, psychic=_psychic())
    balance = make_unit(0, 3, 2, hp=1200, job=23, psychic=_psychic())
    eng = _engine([owner, attacker, balance, make_unit(1, 9, 0)],
                  {"精灵:7403:奈非利塔": SPIRITS["精灵:7403:奈非利塔"]})
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    eng.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.statuses.has("0:1", "虚构神域")
    for _ in range(2):
        eng.fire("出手前", actor=eng.units["0:2"])
    assert eng.statuses.has("0:2", "暴击率提升")
    assert eng.statuses.has("0:2", "暴伤提升")
    shield_before = eng.units["0:1"].shield
    eng.fire("出手前", actor=eng.units["0:3"])
    assert eng.units["0:3"].shield == 600
    assert eng.units["0:1"].shield == shield_before + 600


def test_nephilita_removes_domain_when_below_base_hp_threshold():
    owner = make_unit(0, 1, 0, hp=1000, race_id=7403, tags=["龙尊"], plugins=["精灵:7403:奈非利塔"])
    eng = _engine([owner, make_unit(0, 2, 1), make_unit(1, 9, 0)],
                  {"精灵:7403:奈非利塔": SPIRITS["精灵:7403:奈非利塔"]})
    eng.begin()
    eng.units["0:1"].hp = 999
    eng.fire("出手前", actor=eng.units["0:2"])
    assert not eng.statuses.has("0:1", "虚构神域")


def test_nephilita_soul_gain_continues_after_void_spirit_expires():
    """7403 天命的「己阵完整回合结束后 +1 通灵之魂」不随[虚构灵力]的 3 大回合到期。

    官方分句的条件只有「奈非利塔存活 + 灵盾值与生命值之和 ≥ 基础生命上限 100%」（EntryConfigXML 的
    [虚构灵力] 词条）；战报 nmn-vs-nvdi 的 +1 整场持续（队 1 57 次、队 0 46 次；旧实现被
    owner.status 虚构灵力 门控，只发 28 / 32 次）。2026-11-02。
    """
    owner = make_unit(0, 1, 0, hp=1000, race_id=7403, tags=["龙尊"], plugins=["精灵:7403:奈非利塔"])
    eng = _engine([owner, make_unit(0, 2, 1), make_unit(1, 9, 0)],
                  {"精灵:7403:奈非利塔": SPIRITS["精灵:7403:奈非利塔"]})
    eng.begin()
    eng.add_status("0:1", Status("虚构灵力", "测试", duration={"unit": "大回合", "left": 3}), "测试")
    eng.fire("完整回合结束后", event_team=0)
    assert eng.resources[0]["通灵之魂"]["value"] == 1
    eng.remove_status("0:1", "虚构灵力", "测试")
    eng.fire("完整回合结束后", event_team=0)
    assert eng.resources[0]["通灵之魂"]["value"] == 2
    # 敌阵完整回合结束不加己阵的魂
    eng.fire("完整回合结束后", event_team=1)
    assert eng.resources[0]["通灵之魂"]["value"] == 2


def test_nephilita_soul_gain_requires_dragon_authority():
    """+1 是 7403 天命的分句：整条天命以「若自身有[龙尊权能]」为前提，没有权能时不该收魂。"""
    owner = make_unit(0, 1, 0, hp=1000, race_id=7403, plugins=["精灵:7403:奈非利塔"])
    eng = _engine([owner, make_unit(0, 2, 1), make_unit(1, 9, 0)],
                  {"精灵:7403:奈非利塔": SPIRITS["精灵:7403:奈非利塔"]})
    eng.begin()
    eng.fire("完整回合结束后", event_team=0)
    assert eng.resources[0].get("通灵之魂", {}).get("value", 0) == 0


def test_dragon_tianxing_counts_first_actions_and_clears_round_resource():
    owner = make_unit(0, 1, 0, race_id=7237, tags=["龙尊"], plugins=["精灵:7237:圣裁灵力"])
    ally = make_unit(0, 2, 1, power_max=10)
    eng = _engine([owner, ally, make_unit(1, 9, 0, hp=10 ** 9)],
                  {"精灵:7237:圣裁灵力": SPIRITS["精灵:7237:圣裁灵力"]},
                  resources={"0": {"圣裁灵力": {"value": 4}}, "1": {}})
    eng.begin()
    assert eng.statuses.has("0:1", "圣裁之令")
    eng.begin_round(1)
    eng.change_resource(0, "圣裁灵力", 4, "测试")
    actor = eng.units["0:1"]
    eng.execute(actor, "normal", actor.spec["skills"]["normal"], targets=["1:9"], applied=[0])
    assert eng.resources[0]["圣裁灵力"]["value"] == 5
    assert ("0:2", "连携") in eng.pending_extra or any(
        e.get("effect") == "额外出手" and e.get("kind") == "连携" and e.get("unit") == "0:2"
        for e in eng.log)
    eng.execute(actor, "normal", actor.spec["skills"]["normal"], targets=["1:9"], applied=[0])
    assert eng.resources[0]["圣裁灵力"]["value"] == 5
    eng.begin_round(2)
    assert eng.resources[0]["圣裁灵力"]["value"] == 0


def test_dragon_tianxing_ultimate_supports_highest_power_other_ally_at_six_points():
    owner = make_unit(0, 1, 0, race_id=7237, tags=["龙尊"], plugins=["精灵:7237:圣裁灵力"])
    low = make_unit(0, 2, 1, power_max=100)
    high = make_unit(0, 3, 2, power_max=200)
    eng = _engine([owner, low, high, make_unit(1, 9, 0, hp=10 ** 9)],
                  {"精灵:7237:圣裁灵力": SPIRITS["精灵:7237:圣裁灵力"]})
    eng.begin()
    eng.begin_round(1)
    eng.change_resource(0, "圣裁灵力", 6, "测试")
    actor = eng.units["0:1"]
    eng.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert eng.statuses.has("0:3", "回气储备")
    assert eng.statuses.get("0:3", "回气储备").charges == 1
    assert not eng.statuses.has("0:2", "回气储备")


def test_jieshen_marks_preferred_target_and_prioritizes_marked_enemy():
    owner = make_unit(0, 1, 0, race_id=7545, tags=["龙尊"], plugins=["精灵:7545:解神"])
    focused = make_unit(1, 2, 0, job=24, power_max=100)
    preferred = make_unit(1, 3, 8, job=22, power_max=200)
    enemy_speed = make_unit(1, 4, 1, job=21, power_max=150)
    eng = _engine([owner, make_unit(0, 5, 1), make_unit(0, 6, 2), focused, preferred, enemy_speed],
                  {"精灵:7545:解神": SPIRITS["精灵:7545:解神"]})
    eng.begin()
    assert eng.statuses.has("0:1", "解神掌控")
    assert eng.statuses.has("0:1", "隐身")
    assert eng.statuses.has("1:3", "解神印记")
    eng.add_status("1:3", Status("隐身", "测试"), "测试")
    eng.add_status("1:2", Status("集中", "测试"), "测试")
    assert eng.pick_target(eng.units["0:1"], eng.units["0:1"].spec["skills"]["normal"], report=False) == "1:3"
    eng.add_status("1:4", Status("解神印记", "测试"), "测试")
    eng.add_status("0:5", Status("解神掌控", "测试"), "测试")
    eng.add_status("0:5", Status("隐身", "测试"), "测试")
    eng.add_status("0:6", Status("集中", "测试"), "测试")
    assert eng.pick_target(eng.units["1:4"], eng.units["1:4"].spec["skills"]["normal"], report=False) == "0:5"


def test_jieshen_ultimate_grants_double_strike_and_moves_enemy_souls():
    owner = make_unit(0, 1, 0, race_id=7546, tags=["龙尊"], plugins=["精灵:7545:解神"])
    eng = _engine([owner, make_unit(1, 9, 0, hp=10 ** 9)],
                  {"精灵:7545:解神": SPIRITS["精灵:7545:解神"]},
                  resources={"0": {}, "1": {"通灵之魂": {"value": 5}}})
    eng.begin()
    eng.begin_round(1)
    actor = eng.units["0:1"]
    eng.execute(actor, "ultimate", actor.spec["skills"]["ultimate"], targets=["1:9"], applied=[0])
    assert any(e.get("effect") == "额外出手" and e.get("kind") == "二段连击" for e in eng.log)
    assert eng.resources[1]["通灵之魂"]["value"] == 2
    assert eng.resources[0]["通灵之魂"]["value"] == 3


def test_jieshen_kill_and_marked_ultimate_grant_lingli_and_revive():
    owner = make_unit(0, 1, 0, race_id=7545, tags=["龙尊"], plugins=["精灵:7545:解神"])
    marked = make_unit(1, 9, 0, job=22, power_max=20)
    eng = _engine([owner, marked], {"精灵:7545:解神": SPIRITS["精灵:7545:解神"]},
                  resources={"0": {}, "1": {"通灵之魂": {"value": 5}}})
    eng.begin()
    eng.begin_round(1)
    assert eng.statuses.has("1:9", "解神印记")
    eng.execute(eng.units["1:9"], "ultimate", eng.units["1:9"].spec["skills"]["ultimate"],
                targets=["0:1"], applied=[0])
    assert eng.counter("0:1", "解神灵力") == 1
    revive = eng.statuses.get("0:1", "死亡复生")
    assert revive is not None and revive.charges == 1 and revive.params["hp_rate"] == 1.0
    eng.units["1:9"].hp = 1
    eng._apply_damage(eng.units["0:1"], eng.units["1:9"], 1, "测试", {})
    assert eng.counter("0:1", "解神灵力") == 3
    eng.add_counter("0:1", "解神灵力", -1, "测试")
    eng.end_turn(0)
    assert eng.counter("0:1", "解神灵力") == 0
    assert eng.resources[1]["通灵之魂"]["value"] == 1


def test_jieshen_assembly_translates_superkill_remainder():
    unit = make_unit(0, 1, 0, race_id=7545)
    unit["skills"]["ultimate"]["clauses"] = [
        "出手后，获得1次[死亡复生·50%]（可触发3次），若自身有[龙尊权能]状态，则额外获得[二段连击]并吸收敌阵3点通灵之魂"]
    legend = ("3.进入战斗时，若自身有[龙尊权能]状态，则令自身获得[隐身]（持续3个大回合）与[解神掌控]，"
              "令敌阵极限战斗力最高1位神攻或神速精灵（若没有神攻或神速精灵则选择其他职业）获得[解神印记]")
    result = assemble_unit(unit, legend, set(), ())
    assert result["clauses"] == []
    inline = [item["plugin"] for item in unit["plugins"] if isinstance(item, dict) and "plugin" in item]
    assert any(any(effect.get("name") == "死亡复生" and effect.get("charges") == 1
                   and effect.get("params", {}).get("hp_rate") == 0.5
                   for trigger in plugin["triggers"] for effect in trigger["do"])
               and any(trigger.get("limit", {}).get("per_battle") == 3 for trigger in plugin["triggers"])
               for plugin in inline)


def test_jieshen_clause_remainder_translates_after_spirit_fragment():
    remainder = "出手后，获得1次[死亡复生·50%]（可触发3次），"
    remainder = remainder.strip("，,；; ")
    plugin, rest = translate_partial(remainder, "ultimate", "测试")
    assert plugin is not None and rest == []
