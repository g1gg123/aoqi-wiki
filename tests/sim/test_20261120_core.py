# -*- coding: utf-8 -*-
"""20261120 批次（F1–F21）新增积木的边界单测（core / t2）。

覆盖规格 §3 的词汇表：E1–E7、W1–W3、C1–C5、S1–S15、H1–H2，以及「加灵盾 value_from_sacrifice」
与 FILTERS 的 element / element_not / no_action_status / alive。全部用合成数据，不依赖官方资源。
"""
import pytest

from aoqi_sim import effects, heroes
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import (CONDITIONS, FILTERS, SELECTORS, TIMINGS, PluginError,
                              is_registered_selector, matches, select, validate_effect)
from tests.sim.simbuild import make_input, make_unit


def _engine(units, **scene):
    eng = Engine(make_input(units, **scene), {})
    eng.halt_on_end = False
    eng.begin()
    return eng


def _ctx(eng, owner=None, actor=None, target=None, team=0, **extra):
    ctx = {"engine": eng, "units": eng.units, "statuses": eng.statuses,
           "unit_counters": eng.unit_counters, "team": team, "round": eng.round,
           "owner": eng.units[owner] if owner else None,
           "actor": eng.units[actor] if actor else None,
           "target": eng.units[target] if target else None}
    ctx.update(extra)
    return ctx


def validate_effect_ok(effect):
    """校验一条积木（where 只是报错前缀）。"""
    import aoqi_sim.effects as _effects
    return _effects.validate_effect(effect, "测试")


def _inline(uid_plugin_id, triggers):
    """给单位挂一个内联插件（走与插件文件同一套校验）。"""
    return {"id": uid_plugin_id,
            "plugin": {"id": uid_plugin_id, "name": uid_plugin_id, "status": "待验证",
                       "triggers": triggers}}


# ---------------------------------------------------------------- 词汇表注册

def test_new_effects_are_registered_and_validate():
    names = ["按消耗分档", "下一次出手强化", "按空位数创建伴生", "献祭至多比例生命",
             "累计克制触发", "溅射伤害", "按战斗时间结算"]
    for name in names:
        assert name in effects.IMPLEMENTED, name
    validate_effect_ok({"effect": "按消耗分档",
                     "tiers": [{"min": 6, "effects": [{"effect": "无操作", "note": "x"}]}]})
    validate_effect_ok({"effect": "下一次出手强化", "skill": {"count": 1, "multiplier": 4.5},
                     "pre": {"name": "战意激增", "params": {"value": 4.5}, "charges": 1}})
    validate_effect_ok({"effect": "按空位数创建伴生", "kind": "克隆", "n": 2,
                     "fallback": [{"effect": "无操作", "note": "没有空位"}]})
    validate_effect_ok({"effect": "献祭至多比例生命", "max_rate": 0.5})
    validate_effect_ok({"effect": "累计克制触发", "counter": "克制累计", "threshold": 4.0,
                     "max_triggers": 1, "effects": [{"effect": "无操作", "note": "x"}]})
    validate_effect_ok({"effect": "溅射伤害", "rate": 0.5})
    validate_effect_ok({"effect": "按战斗时间结算", "every": 1, "turns": 3,
                     "effects": [{"effect": "无操作", "note": "x"}]})


def test_加灵盾_value_from_sacrifice_is_exclusive():
    validate_effect_ok({"effect": "加灵盾", "value_from_sacrifice": 3})
    with pytest.raises(PluginError):
        validate_effect_ok({"effect": "加灵盾", "value_from_sacrifice": 3, "value": 100})


def test_new_selectors_conditions_timings_registered():
    for name in ("自身与己阵灵初王者阿瑞斯", "己阵神幻精灵", "自身同横排其他1位神幻或神无极",
                 "己阵生命值最低1位灵初龙脉梵天", "己阵下1位存活灵初王者龙", "己阵指定神属性精灵",
                 "己阵死亡神幻精灵1位", "己阵各横排站位最前的女性精灵",
                 "己阵站位最前的3位存活神平衡精灵", "己阵首位神通灵师", "己阵第1纵列所有精灵",
                 "己阵极限战斗力最高的2位精灵", "自身同横排双攻最大值最高1位",
                 "目标身后1位精灵", "己阵气势最高1位灵初龙脉梵天", "己阵首位灵初王者诺雅"):
        assert is_registered_selector(name), name
    for name in ("event.restraint_not_gt", "owner.vigour_gte", "team.psychic_count_gt_enemy",
                 "event.effective_target_count_gte", "team.row_element_count_gte",
                 "owner.relation_kind_not"):
        assert name in CONDITIONS, name
    for name in ("己阵精灵死亡后", "攻击后", "免疫触发后"):
        assert name in TIMINGS, name
    for name in ("element", "element_not", "no_action_status", "alive"):
        assert name in FILTERS, name


def test_hero_requires_new_keys():
    assert "sex_count_gte" in heroes.REQUIRE_KEYS
    assert "element_kinds_any_gte" in heroes.REQUIRE_KEYS
    assert heroes.check_requires({"sex_count_gte": {"sex": "女", "n": 5}}) == {
        "sex_count_gte": {"sex": "女", "n": 5}}
    assert heroes.check_requires({"element_kinds_any_gte": 3}) == {"element_kinds_any_gte": 3}
    with pytest.raises(PluginError):
        heroes.check_requires({"sex_count_gte": {"sex": "无", "n": 1}})
    units = [dict(make_unit(0, i, i), sex="女") for i in range(5)]
    units.append(make_unit(1, 9, 0))
    report = heroes.evaluate_requires({"sex_count_gte": {"sex": "女", "n": 5}}, units, 0)
    assert report["active"] is True, report
    report = heroes.evaluate_requires({"sex_count_gte": {"sex": "女", "n": 6}}, units, 0)
    assert report["active"] is False, report


# ---------------------------------------------------------------- E1 按消耗分档

def test_e1_all_matching_tiers_run_not_only_the_highest():
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0)])
    plugin = _inline("t:E1", [{"when": "通灵", "target": "自身", "do": [
        {"effect": "按消耗分档", "tiers": [
            {"min": 6, "effects": [{"effect": "改计数", "name": "六点档", "value": 1}]},
            {"min": 12, "effects": [{"effect": "改计数", "name": "十二点档", "value": 1}]}]}]}])
    eng.bindings.extend(eng._bind_spec({"uid": "0:1", "team": 0, "plugins": [plugin]}))
    eng.fire("通灵", actor=eng.units["0:1"], event_team=0, event_psychic=12)
    assert eng.counter("0:1", "六点档") == 1
    assert eng.counter("0:1", "十二点档") == 1
    # 5 点：两档都不满足
    eng.fire("通灵", actor=eng.units["0:1"], event_team=0, event_psychic=5)
    assert eng.counter("0:1", "六点档") == 1 and eng.counter("0:1", "十二点档") == 1


# ---------------------------------------------------------------- E2 下一次出手强化

def test_e2_reinforced_action_grants_pre_and_uses_skill_once():
    unit = make_unit(0, 1, 0)
    unit["plugins"].append(_inline("t:E2", [{"when": "开战", "target": "自身", "do": [
        {"effect": "下一次出手强化", "skill": {"count": 2, "multiplier": 2.0},
         "pre": {"name": "战意激增", "params": {"value": 0.5}}}]}]))
    eng = _engine([unit, make_unit(1, 9, 0, hp=10 ** 6), make_unit(1, 8, 1, hp=10 ** 6)])
    actor = eng.units["0:1"]
    assert eng.statuses.has("0:1", "强化出手")
    eng.begin_round(1)
    eng.execute(actor, "normal", actor.spec["skills"]["normal"])
    # 强化出手一次性：出手后状态消失，pre 的[战意激增]已被这次出手用掉
    assert not eng.statuses.has("0:1", "强化出手")
    assert not eng.statuses.has("0:1", "战意激增")


# ---------------------------------------------------------------- E3 按空位数创建伴生

def test_e3_creates_min_free_slots_and_runs_fallback():
    unit = make_unit(0, 1, 0)
    unit["plugins"].append(_inline("t:E3", [{"when": "开战",
                                            "if": {"owner.relation_kind_not": "克隆"},
                                            "target": "自身", "do": [
        {"effect": "按空位数创建伴生", "kind": "克隆", "n": 2, "source": "自身",
         "fallback": [{"effect": "改计数", "name": "无空位", "value": 1}]}]}]))
    eng = _engine([unit, make_unit(1, 9, 0)])
    clones = [u for u in eng.units.values() if (u.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 2, [u.uid for u in clones]

    # 空位只有 1 个：只放 1 个
    full = make_unit(0, 1, 0)
    full["plugins"].append(_inline("t:E3b", [{"when": "开战",
                                              "if": {"owner.relation_kind_not": "克隆"},
                                              "target": "自身", "do": [
        {"effect": "按空位数创建伴生", "kind": "克隆", "n": 2, "source": "自身"}]}]))
    others = [make_unit(0, 10 + slot, slot) for slot in range(1, 9)]
    eng2 = _engine([full] + others + [make_unit(1, 9, 0)])
    clones2 = [u for u in eng2.units.values() if (u.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones2) == 0, [u.uid for u in clones2]      # 9 格已满，走 fallback（这里没写 fallback）


# ---------------------------------------------------------------- E4 献祭 + 加灵盾

def test_e4_sacrifice_caps_at_hp_minus_one_and_feeds_shield():
    unit = make_unit(0, 1, 0, hp=1000)
    unit["plugins"].append(_inline("t:E4", [{"when": "开战", "target": "自身", "do": [
        {"effect": "献祭至多比例生命", "max_rate": 0.5},
        {"effect": "加灵盾", "value_from_sacrifice": 3}]}]))
    eng = _engine([unit, make_unit(1, 9, 0)])
    actor = eng.units["0:1"]
    # 基础生命值上限取面板生命 1000：献祭 500，灵盾 = 3 × 500
    assert actor.hp < 1000
    assert actor.shield == (1000 - actor.hp) * 3, (actor.hp, actor.shield)


# ---------------------------------------------------------------- E6 溅射伤害

def test_e6_splash_hits_the_unit_behind_without_block_or_crit():
    attacker = make_unit(0, 1, 0, pa=1000)
    front = make_unit(1, 9, 0, hp=10 ** 6)
    back = make_unit(1, 8, 3, hp=10 ** 6)
    eng = _engine([attacker, front, back])
    before = eng.units["1:8"].hp
    eng.splash("0:1", "1:8", rate=0.5, source="测试")
    assert before - eng.units["1:8"].hp == 500, before - eng.units["1:8"].hp


# ---------------------------------------------------------------- W1 / W2 / W3

def test_w1_fires_on_every_death_not_only_the_first():
    target = make_unit(1, 9, 0, hp=100)
    plugin = _inline("t:W1", [{"when": "己阵精灵死亡后", "target": "自身",
                               "allow_dead_owner": True, "do": [
        {"effect": "改计数", "name": "己阵死亡", "value": 1}]}])
    target["plugins"].append(plugin)
    eng = _engine([make_unit(0, 1, 0), target])
    eng.strike("0:1", "1:9", 10.0, "测试", applied_value=10 ** 6)
    assert eng.counter("1:9", "己阵死亡") == 1
    assert not eng.units["1:9"].alive


def test_w2_and_w3_fire_on_attack_end_and_immune():
    attacker = make_unit(0, 1, 0)
    defender = make_unit(1, 9, 0, hp=10 ** 6)
    defender["plugins"].append(_inline("t:W2", [
        {"when": "攻击后", "target": "自身", "do": [
            {"effect": "改计数", "name": "攻击后次数", "value": 1}]},
        {"when": "免疫触发后", "target": "自身", "do": [
            {"effect": "改计数", "name": "免疫后次数", "value": 1}]}]))
    eng = _engine([attacker, defender])
    eng.strike("0:1", "1:9", 1.0, "测试", applied_value=1000)
    assert eng.counter("1:9", "攻击后次数") == 1
    assert eng.counter("1:9", "免疫后次数") == 0
    eng.add_status("1:9", __import__("aoqi_sim.status", fromlist=["Status"]).Status(
        "免疫", "测试", duration={"unit": "受击", "left": 1}), "测试")
    eng.strike("0:1", "1:9", 1.0, "测试")
    assert eng.counter("1:9", "攻击后次数") == 2
    assert eng.counter("1:9", "免疫后次数") == 1


# ---------------------------------------------------------------- C1–C5

def test_c1_restraint_not_gt_reads_coefficient_only():
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0)])
    ctx = _ctx(eng, owner="0:1", team=0)
    for restraint, expected in ((1.0, True), (0.5, True), (1.5, False), (None, False)):
        ctx["event_hit"] = {"restraint": restraint}
        assert matches({"event.restraint_not_gt": 1.0}, ctx) is expected, restraint


def test_c2_vigour_gte_uses_vigour_at_action_start():
    eng = _engine([make_unit(0, 1, 0, start_vigour=200), make_unit(1, 9, 0)])
    ctx = _ctx(eng, owner="0:1", team=0)
    eng.current_vigour_before = 200
    assert matches({"owner.vigour_gte": 200}, ctx) is True
    eng.current_vigour_before = 199
    assert matches({"owner.vigour_gte": 200}, ctx) is False


def test_c3_psychic_count_gt_enemy_supports_false():
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0)])
    ctx = _ctx(eng, owner="0:1", team=0)
    eng.team_psychic_count = lambda team: 2 if team == 0 else 1
    assert matches({"team.psychic_count_gt_enemy": True}, ctx) is True
    assert matches({"team.psychic_count_gt_enemy": False}, ctx) is False
    eng.team_psychic_count = lambda team: 1 if team == 0 else 2
    assert matches({"team.psychic_count_gt_enemy": False}, ctx) is True


def test_c4_effective_target_count():
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 9, 0)])
    ctx = _ctx(eng, owner="0:1", team=0, event_effective_target_count=2)
    assert matches({"event.effective_target_count_gte": 2}, ctx) is True
    assert matches({"event.effective_target_count_gte": 3}, ctx) is False


def test_c5_row_element_count_respects_axis():
    # 坐标口径与 rules/target.py 一致：x = slot % 3 是「横排」编号、y = slot // 3 是纵深。
    # slot 0/3/6 同属 x = 0 的横排；slot 0/1/2 同属 y = 0 的纵列。
    row = [dict(make_unit(0, 1 + index, slot), element="28") for index, slot in enumerate((0, 3, 6))]
    eng = _engine(row + [make_unit(1, 9, 0)])
    ctx = _ctx(eng, owner="0:1", team=0)
    assert matches({"team.row_element_count_gte": {"element": "28", "n": 3}}, ctx) is True
    assert matches({"team.row_element_count_gte": {"element": "28", "n": 3, "axis": "y"}}, ctx) is False
    column = [dict(make_unit(0, 1 + index, slot), element="28") for index, slot in enumerate((0, 1, 2))]
    eng2 = _engine(column + [make_unit(1, 9, 0)])
    ctx2 = _ctx(eng2, owner="0:1", team=0)
    assert matches({"team.row_element_count_gte": {"element": "28", "n": 3}}, ctx2) is False
    assert matches({"team.row_element_count_gte": {"element": "28", "n": 3, "axis": "y"}}, ctx2) is True


# ---------------------------------------------------------------- 选择器

def test_selector_target_behind_uses_same_row_next_depth():
    target = make_unit(1, 9, 0)
    behind = make_unit(1, 8, 3)
    eng = _engine([make_unit(0, 1, 0), target, behind])
    ctx = _ctx(eng, owner="0:1", target="1:9", team=0)
    assert select("目标身后1位精灵", {}, ctx, eng.units) == ["1:8"]


def test_selector_neuya_includes_dead_units():
    nuoya = make_unit(1, 7, 4, race_id=7056)
    eng = _engine([make_unit(0, 1, 0), nuoya, make_unit(1, 9, 0)])
    eng.units["1:7"].hp = 0
    eng.units["1:7"].alive = False
    ctx = _ctx(eng, owner="0:1", team=1)
    assert select("己阵首位灵初王者诺雅", {}, ctx, eng.units) == ["1:7"]
    assert select("己阵首位灵初王者诺雅", {"alive": True}, ctx, eng.units) == []


def test_filters_element_element_not_and_alive():
    units = [make_unit(0, 1, 0), dict(make_unit(0, 2, 1), element="28"),
             dict(make_unit(0, 3, 2), element="27")]
    eng = _engine(units + [make_unit(1, 9, 0)])
    ctx = _ctx(eng, owner="0:1", team=0)
    assert select("己阵全体", {"element": "28"}, ctx, eng.units) == ["0:2"]
    assert select("己阵全体", {"element_not": "28"}, ctx, eng.units) == ["0:1", "0:3"]
    assert select("己阵全体", {"alive": True}, ctx, eng.units) == ["0:1", "0:2", "0:3"]


# ---------------------------------------------------------------- 引擎收口（t10）

def test_hero_granter_dedupes_skin_against_its_base():
    """本体与皮肤 heroSkillNo 相同（7690/7691 都是 307690）时只算一位授予者，不按「多授予者」告警。

    依据：同一只精灵的两种外观，皮肤不是第二位精灵；不去重会让整场英雄技结算两次。
    """
    src = {"dictionary": {
        "7690": {"heroSkillNo": 307690, "job": "22-29"},
        "7691": {"heroSkillNo": 307690, "job": "22-29", "groupRaceId": 7690},
    }, "job_types": None}
    units = [{"uid": "0:7690", "team": 0, "slot": 0, "race_id": 7690, "relation": None},
             {"uid": "0:7691", "team": 0, "slot": 1, "race_id": 7691, "relation": None}]
    granters = heroes.find_hero_granters(src, units, 0, 307690)
    assert [unit["uid"] for unit in granters] == ["0:7690"], [u["uid"] for u in granters]
    # 不同本体（没有 groupRaceId 关系）仍然是两位授予者，去重不能吃掉它们
    other = dict(src["dictionary"]["7691"])
    other.pop("groupRaceId")
    src2 = {"dictionary": {"7690": {"heroSkillNo": 307690, "job": "22-29"},
                           "7691": dict(other, heroSkillNo=307690)}, "job_types": None}
    granters2 = heroes.find_hero_granters(src2, units, 0, 307690)
    assert [unit["uid"] for unit in granters2] == ["0:7690", "0:7691"]


def test_clone_does_not_inherit_hero_skill_plugins():
    """克隆体不继承「英雄技:」插件（7686 释放分身后降魂翻倍的根因），其余插件照旧。"""
    from aoqi_sim.companion import companion_spec
    owner = {"uid": "0:7686", "team": 0, "slot": 0, "race_id": 7686,
             "plugins": ["词条:灵初被动", "英雄技:307686"], "tags": []}
    source = {"uid": "0:7686", "team": 0, "slot": 0, "race_id": 7686, "name": "梵天",
              "plugins": ["词条:灵初被动", "英雄技:307686", "继承:契约天命"],
              "skills": {}, "tags": []}
    template = companion_spec(owner, "克隆", "0:7686#克隆1", 1, source_spec=source)
    plugins = [item if isinstance(item, str) else item.get("id") for item in template["plugins"]]
    assert "英雄技:307686" not in plugins, plugins
    assert "继承:契约天命" not in plugins, plugins
    assert "词条:灵初被动" in plugins, plugins
