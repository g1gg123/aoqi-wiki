# -*- coding: utf-8 -*-
"""通用缺口第 4 批验收测试（规格 `docs/research/2026-10-20-通用缺口第4批实现规格.md`）。

G1 通灵形态子句（女帝[集中·全体]移除、无限未来分档表、究「否则[二段连击]」、诺雅「目标与敌阵最后」）；
G2 7396 [无极灵力]大回合清空与[至元御寰]给予者；G3 7545 [灵力迷惑]；G4 6874 概率[回气储备]；
G5 可审计性（target kind 反查、coverage 资源只读一次）。
全部用合成图鉴记录与阵容，不读抓包/背包数据；真实原文在 `generic_gaps_4_texts.py`。
"""
import json

import pytest

from aoqi_sim import clauses
from aoqi_sim import model
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import ELEMENT_SKILLS, _element_skill_plugin
from aoqi_sim.plugins import load_dir, load_plugin, select
from aoqi_sim.rules import target as target_rules
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import CLEAR_ON_ROUND, REMOVE_ON_UNBLOCKED_HIT, Status
from tests.sim import generic_gaps_4_texts as texts
from tests.sim.simbuild import make_input, make_unit

ALL_PLUGINS = load_dir("plugins")
ENTRY_PLUGINS = {k: v for k, v in ALL_PLUGINS.items() if k.startswith("词条:")}
SPIRIT_PLUGINS = {k: v for k, v in ALL_PLUGINS.items() if k.startswith("精灵:")}


# ---------------------------------------------------------------- 构造工具

def _skill(skill_id, text, kind):
    """技能原文 → 技能条目（攻击骨架 + 子句，按该技能位的官方类别补默认字段）。"""
    parsed = parse_skill(text)
    entry = {"id": skill_id, "multiplier": None, "count": 1, "clauses": parsed["clauses"]}
    entry.update(parsed["attack"] or {})
    entry["kind_hint"] = kind
    entry["kind_source"] = "官方 skillBaseType=%s" % ("普攻技" if kind == "normal" else "超杀技")
    entry["skill_class"] = "普攻技" if kind == "normal" else "超杀技"
    return entry


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _plugins_of(unit, base=None):
    """全部插件 + 单位身上的内联插件（子句翻译结果）。"""
    out = dict(base if base is not None else ALL_PLUGINS)
    for item in unit.get("plugins") or []:
        if isinstance(item, dict) and "plugin" in item:
            out[item["id"]] = item["plugin"]
    return out


def _inline(unit, pid):
    for item in unit.get("plugins") or []:
        if isinstance(item, dict) and item.get("id") == pid:
            return item["plugin"]
    return None


def _form_unit(own_ids, own_texts, form_ids, form_texts, race, form_race, slot=0, fid=None):
    """通灵师单位：本体普攻/超杀 + 通灵形态普攻/超杀（用于真实原文装配测试）。"""
    unit = make_unit(0, fid or race, slot, race_id=race, base_race_id=race, hp=10 ** 6)
    unit["skills"] = {"normal": _skill(own_ids[0], own_texts[0], "normal"),
                      "ultimate": _skill(own_ids[1], own_texts[1], "ultimate")}
    # 只满足战斗输入校验与通灵管理器的最小规则（测试不验证通灵数值）
    spec = {"trigger": {"kind": "threshold", "n": 14}, "cap": 14,
            "effect": {"form": True, "extra_turn": True}, "rules": []}
    unit["psychic"] = {"skill_id": 890000 + race, "spec": spec, "form": {
        "race_id": form_race,
        "normal": _skill(form_ids[0], form_texts[0], "normal"),
        "ultimate": _skill(form_ids[1], form_texts[1], "ultimate")}}
    return unit


def _assemble(unit, legend="", entry_ids=None):
    out = assemble_unit(unit, legend, set(ENTRY_PLUGINS if entry_ids is None else entry_ids), ())
    return out


# ---------------------------------------------------------------- G1-1 女帝：[集中·全体]受击未格挡未免疫移除

@pytest.mark.parametrize("race,form_race,own_ids,form_ids,form_text", [
    (texts.WOMEN_EMPEROR, texts.WOMEN_EMPEROR_FORM, (106964, 206964),
     (texts.WOMEN_EMPEROR_FORM_NORMAL, texts.WOMEN_EMPEROR_FORM_ULTIMATE),
     texts.WOMEN_EMPEROR_FORM_TEXT),
    (texts.WOMEN_EMPEROR_DARK, texts.WOMEN_EMPEROR_DARK_FORM, (106974, 206974),
     (texts.WOMEN_EMPEROR_DARK_FORM_NORMAL, texts.WOMEN_EMPEROR_DARK_FORM_ULTIMATE),
     texts.WOMEN_EMPEROR_DARK_FORM_TEXT),
])
def test_women_emperor_form_clauses_are_assembled_with_remove_marker(race, form_race, own_ids, form_ids,
                                                                     form_text):
    """女帝通灵形态普攻/超杀：500/1100 点[格挡之力]与带移除条件的[集中·全体]都能装配。"""
    unit = _form_unit(own_ids, (texts.WOMEN_EMPEROR_BASE_NORMAL, texts.WOMEN_EMPEROR_BASE_ULTIMATE),
                      form_ids, (form_text, form_text), race, form_race)
    out = _assemble(unit)
    assert out["clauses"] == [] and out["entries"] == []
    for kind in ("normal", "ultimate"):
        pid = "子句:%d:psychic_form:%s:1" % (race, kind)
        plugin = _inline(unit, pid)
        assert plugin is not None, pid
        effects = plugin["triggers"][0]["do"]
        center = next(item for item in effects if item.get("name") == "集中·全体")
        assert center["params"] == {REMOVE_ON_UNBLOCKED_HIT: True}
        assert any(item["effect"] == "改计数" and item["name"] == "格挡之力" for item in effects)


def test_center_marker_removes_only_the_marked_instance_unless_blocked_or_immune():
    """受击后：普通命中移除带参数的[集中·全体]；格挡/免疫保留；其他来源的无参数状态不受影响。"""
    text = texts.WOMEN_EMPEROR_FORM_TEXT.split("；")[1]
    plugin, rest = clauses.translate_partial(text, "normal", "子句:test:center", multiplier=2.0)
    assert rest == [] and plugin is not None
    plugin = load_plugin(plugin)
    owner = make_unit(0, 1, 0, plugins=[plugin["id"]], hp=10 ** 6)
    attacker = make_unit(1, 2, 8, hp=10 ** 6)
    engine = _engine([owner, attacker], _plugins_of(
        {"plugins": [{"id": plugin["id"], "plugin": plugin}]}))
    engine.begin()
    marked = {"params": {REMOVE_ON_UNBLOCKED_HIT: True}}
    engine.add_status("0:1", Status("集中·全体", "测试", tags=("正面",), max_stacks=1,
                                    params=dict(marked["params"])), "测试")
    engine.strike("1:2", "0:1", 2.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": False})
    assert not engine.statuses.has("0:1", "集中·全体")           # 未格挡未免疫：移除

    engine.add_status("0:1", Status("集中·全体", "测试", tags=("正面",), max_stacks=1,
                                    params=dict(marked["params"])), "测试")
    engine.strike("1:2", "0:1", 2.0, "测试",
                  judgment={"critical": False, "block": True, "dodge": False})
    assert engine.statuses.has("0:1", "集中·全体")               # 格挡：保留

    engine.statuses.clear("0:1")
    engine.add_status("0:1", Status("集中·全体", "测试", tags=("正面",), max_stacks=1,
                                    params=dict(marked["params"])), "测试")
    engine.add_status("0:1", Status("免疫", "测试", tags=("正面",), duration={"unit": "受击", "left": 1}),
                      "测试")
    engine.strike("1:2", "0:1", 2.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": False})
    assert engine.statuses.has("0:1", "集中·全体")               # 免疫：保留

    engine.statuses.clear("0:1")
    engine.add_status("0:1", Status("集中·全体", "其他来源", tags=("正面",), max_stacks=1), "其他来源")
    engine.strike("1:2", "0:1", 2.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": False})
    assert engine.statuses.has("0:1", "集中·全体")               # 无参数的那份不被连带移除


def test_center_marker_keeps_status_on_dodged_hit_only_when_immune():
    """闪避沿用引擎口径算一次受击：只闪避（未免疫）时移除；免疫+闪避时保留。"""
    owner = make_unit(0, 1, 0, hp=10 ** 6)
    attacker = make_unit(1, 2, 8, hp=10 ** 6)
    engine = _engine([owner, attacker])
    engine.begin()
    engine.add_status("0:1", Status("集中·全体", "测试", tags=("正面",), max_stacks=1,
                                    params={REMOVE_ON_UNBLOCKED_HIT: True}), "测试")
    engine.strike("1:2", "0:1", 2.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": True})
    assert not engine.statuses.has("0:1", "集中·全体")
    engine.add_status("0:1", Status("集中·全体", "测试", tags=("正面",), max_stacks=1,
                                    params={REMOVE_ON_UNBLOCKED_HIT: True}), "测试")
    engine.add_status("0:1", Status("免疫", "测试", tags=("正面",), duration={"unit": "受击", "left": 1}),
                      "测试")
    engine.strike("1:2", "0:1", 2.0, "测试",
                  judgment={"critical": False, "block": False, "dodge": True})
    assert engine.statuses.has("0:1", "集中·全体")


# ---------------------------------------------------------------- G1-2 无限未来：分档表 + 骨架在子句之后

def _future_form_unit(text=texts.FUTURE_FORM_TEXT, normal_id=texts.FUTURE_FORM_NORMAL,
                      ultimate_id=texts.FUTURE_FORM_ULTIMATE):
    return _form_unit((107028, 207028),
                      (texts.FUTURE_BASE_NORMAL, texts.FUTURE_BASE_ULTIMATE),
                      (normal_id, ultimate_id), (text, text),
                      texts.FUTURE, texts.FUTURE_FORM)


def test_future_form_attack_skeleton_is_parsed_after_the_tier_table():
    """骨架写在最后一行也能解析出目标规则与倍率（7029/7043 真实原文）。"""
    for text in (texts.FUTURE_FORM_TEXT, texts.FUTURE_STAR_FORM_TEXT):
        attack = parse_skill(text)["attack"]
        assert attack["count"] == 1
        assert attack["multiplier"] == 2.0
        assert attack["target_rule"] == {"kind": "横排最后"}
        assert attack["damage_word"] == "攻击伤害"


def test_future_form_tier_table_translates_both_tiers_and_independent_tail():
    """第 1 档降气势+抵抗之力 cost、第 2 档[伤害提升·100%]、末尾「出手后降低敌阵2点通灵之魂」独立子句。"""
    unit = _future_form_unit()
    out = _assemble(unit)
    assert out["clauses"] == [] and out["entries"] == []
    first = _inline(unit, "子句:7028:psychic_form:normal:1")["triggers"][0]
    assert first["when"] == "出手前"
    assert first["target"] == "目标"
    assert first["if"]["owner.actions_round_eq"] == 1
    assert first["do"] == [{"effect": "改气势", "value": -100,
                            "cost": {"kind": "抵抗之力", "value": 165}}]
    second = _inline(unit, "子句:7028:psychic_form:normal:2")["triggers"][0]
    assert second["if"]["owner.actions_round_gte"] == {"gte": 2, "skill_kind": "all"}
    assert second["do"][0]["name"] == "伤害提升"
    assert second["do"][0]["params"] == {"value": 1.0}
    tail = _inline(unit, "子句:7028:psychic_form:normal:3")["triggers"][0]
    assert tail["when"] == "出手结算后"
    assert tail["do"] == [{"effect": "改阵营资源", "resource": "通灵之魂", "value": -2, "side": "敌阵"}]


def test_future_star_form_tail_grants_allied_souls_and_cuts_enemy_souls():
    """7043 的第 2 档末尾是「获得2点通灵之魂，并降低敌阵4点通灵之魂」：仍按独立子句（自己的时机头）翻译。"""
    unit = _future_form_unit(texts.FUTURE_STAR_FORM_TEXT, texts.FUTURE_STAR_FORM_NORMAL,
                             texts.FUTURE_STAR_FORM_ULTIMATE)
    out = _assemble(unit)
    assert out["clauses"] == []
    tail = _inline(unit, "子句:7028:psychic_form:normal:3")["triggers"][0]
    assert tail["when"] == "出手结算后"
    assert tail["do"][0] == {"effect": "改阵营资源", "resource": "通灵之魂", "value": 2, "side": "己阵"}
    assert tail["do"][1] == {"effect": "改阵营资源", "resource": "通灵之魂", "value": -4, "side": "敌阵"}


def test_future_base_skills_have_no_tier_table():
    """核对本体 7028/7042 自己的普攻/超杀：只有「横排最后」骨架，没有同类分档写法。"""
    unit = make_unit(0, 7028, 0, race_id=7028, base_race_id=7028)
    unit["skills"] = {"normal": _skill(107028, texts.FUTURE_BASE_NORMAL, "normal"),
                      "ultimate": _skill(207028, texts.FUTURE_BASE_ULTIMATE, "ultimate")}
    out = _assemble(unit)
    assert out["clauses"] == [] and out["entries"] == []
    assert not any(isinstance(item, dict) and "plugin" in item for item in unit["plugins"])


def test_future_form_tier_effects_on_engine():
    """引擎：本大回合第 1 次出手降目标 100 气势（抵抗之力足够时无效）；第 2 次出手获得[伤害提升·100%]。"""
    unit = _future_form_unit()
    _assemble(unit)
    form_normal = unit["psychic"]["form"]["normal"]
    enemy = make_unit(1, 9, 8, start_vigour=250, hp=10 ** 6)
    engine = _engine([unit, enemy], _plugins_of(unit))
    engine.begin()
    engine.begin_round(1)
    engine.execute(engine.units["0:7028"], "normal", form_normal, targets=["1:9"])
    # 2026-11-03 受击回气：起始 50 + 面板 250 = 300，受击 +50 到 350，再被降 100 → 250
    assert engine.units["1:9"].vigour == 250
    engine.execute(engine.units["0:7028"], "normal", form_normal, targets=["1:9"])
    tier_events = [entry for entry in engine.log
                   if entry.get("type") == "状态" and entry.get("name") == "伤害提升"]
    assert len(tier_events) == 1

    # 抵抗之力足够：消耗 165 点让降气势无效
    unit2 = _future_form_unit()
    _assemble(unit2)
    form2 = unit2["psychic"]["form"]["normal"]
    enemy2 = make_unit(1, 8, 7, start_vigour=250, hp=10 ** 6)
    enemy2["panel"]["抵抗之力"] = 300
    engine2 = _engine([unit2, enemy2], _plugins_of(unit2))
    engine2.begin()
    engine2.begin_round(1)
    engine2.execute(engine2.units["0:7028"], "normal", form2, targets=["1:8"])
    assert engine2.units["1:8"].vigour == 350       # 起始气势 50 + 面板 250 + 受击 50（降气势被抵抗）
    assert engine2.powers[("1:8", "抵抗之力")] == 135


# ---------------------------------------------------------------- G1-3 究：否则分支 + 每次完整出手 1 次

def test_jiu_form_else_branch_translates_with_shared_per_action_limit():
    """「若攻击神盾或神平衡…否则获得[二段连击]」两个分支都翻译，且共用 per_action 1 的额度。"""
    unit = _form_unit((107301, 207301), (texts.JIU_BASE_NORMAL, texts.JIU_BASE_ULTIMATE),
                      (texts.JIU_FORM_NORMAL, texts.JIU_FORM_ULTIMATE),
                      (texts.JIU_FORM_NORMAL_TEXT, texts.JIU_FORM_NORMAL_TEXT),
                      texts.JIU, texts.JIU_FORM)
    out = _assemble(unit)
    assert out["clauses"] == [] and out["entries"] == []
    plugin = _inline(unit, "子句:7301:psychic_form:normal:1")
    triggers = plugin["triggers"]
    assert len(triggers) == 2
    assert triggers[0]["if"]["target.base_job_in"] == ["神盾", "神平衡"]
    assert triggers[0]["do"][0]["name"] == "战意激增"
    assert triggers[0]["do"][0]["params"] == {"value": 4.5}
    assert triggers[1]["if"]["target.base_job_not_in"] == ["神盾", "神平衡"]
    assert triggers[1]["do"] == [{"effect": "额外出手", "kind": "二段连击"}]
    for trigger in triggers:
        assert trigger["limit"] == {"per_action": 1, "group": "上述所有效果"}


def test_jiu_form_else_branch_on_engine():
    """引擎：打神盾/神平衡得[战意激增]；打其他职业得[二段连击]（两次待发额外出手）。"""
    for job, expects_bonus in ((24, True), (33, True), (32, False)):
        unit = _form_unit((107301, 207301), (texts.JIU_BASE_NORMAL, texts.JIU_BASE_ULTIMATE),
                          (texts.JIU_FORM_NORMAL, texts.JIU_FORM_ULTIMATE),
                          (texts.JIU_FORM_NORMAL_TEXT, texts.JIU_FORM_NORMAL_TEXT),
                          texts.JIU, texts.JIU_FORM)
        _assemble(unit)
        form_normal = unit["psychic"]["form"]["normal"]
        engine = _engine([unit, make_unit(1, 9, 8, job=job, hp=10 ** 6)], _plugins_of(unit))
        engine.begin()
        engine.begin_round(1)
        engine.execute(engine.units["0:7301"], "normal", form_normal, targets=["1:9"])
        names = [entry.get("name") for entry in engine.log if entry.get("type") == "状态"]
        if expects_bonus:
            assert "战意激增" in names and not engine.pending_extra
        else:
            assert "战意激增" not in names
            assert [kind for _uid, kind in engine.pending_extra] == ["二段连击", "二段连击"]


def test_jiu_white_form_clauses_all_assembled():
    """7320（万灵神冕·究通灵形态）普攻/超杀同一份文本，两处都要装配。"""
    unit = _form_unit((107319, 207319), (texts.JIU_BASE_NORMAL, texts.JIU_BASE_ULTIMATE),
                      (texts.JIU_WHITE_FORM_NORMAL, texts.JIU_WHITE_FORM_ULTIMATE),
                      (texts.JIU_WHITE_FORM_TEXT, texts.JIU_WHITE_FORM_TEXT),
                      texts.JIU_WHITE, texts.JIU_WHITE_FORM)
    out = _assemble(unit)
    assert out["clauses"] == [] and out["entries"] == []
    for kind in ("normal", "ultimate"):
        plugin = _inline(unit, "子句:7319:psychic_form:%s:1" % kind)
        assert plugin is not None and len(plugin["triggers"]) == 2


# ---------------------------------------------------------------- G1-4 诺雅：目标与敌阵最后

@pytest.mark.parametrize("normal_id,ultimate_id,text,multiplier", [
    (texts.NYA_LIGHT_FORM_NORMAL, texts.NYA_LIGHT_FORM_ULTIMATE, texts.NYA_LIGHT_FORM_TEXT, 1.5),
    (texts.NYA_DARK_FORM_NORMAL, texts.NYA_DARK_FORM_ULTIMATE, texts.NYA_DARK_FORM_TEXT, 2.0),
])
def test_nya_form_attack_skeleton_parsed_as_target_and_last(normal_id, ultimate_id, text, multiplier):
    """「攻击目标与敌阵最后1位精灵」解析成 count=2、每位各按该倍率、新 target_rule。"""
    for sid in (normal_id, ultimate_id):
        attack = parse_skill(text)["attack"]
        assert attack["count"] == 2
        assert attack["multiplier"] == multiplier
        assert attack.get("split_total") is None
        assert attack["target_rule"] == {"kind": "目标与敌阵最后"}
    assert "目标与敌阵最后" in model.TARGET_RULE_KINDS
    assert "目标与敌阵最后" in target_rules.IMPLEMENTED_KINDS


def test_nya_form_clauses_assembled():
    """7448/7472 通灵形态普攻/超杀装配后没有未建模子句。"""
    for race, form_race, ids, text, mult in (
            (texts.NYA_LIGHT, texts.NYA_LIGHT_FORM,
             (texts.NYA_LIGHT_FORM_NORMAL, texts.NYA_LIGHT_FORM_ULTIMATE), texts.NYA_LIGHT_FORM_TEXT, 1.5),
            (texts.NYA_DARK, texts.NYA_DARK_FORM,
             (texts.NYA_DARK_FORM_NORMAL, texts.NYA_DARK_FORM_ULTIMATE), texts.NYA_DARK_FORM_TEXT, 2.0)):
        unit = _form_unit((107447 if race == texts.NYA_LIGHT else 107471,
                           207447 if race == texts.NYA_LIGHT else 207471),
                          (texts.NYA_BASE_NORMAL, texts.NYA_BASE_ULTIMATE),
                          ids, (text, text), race, form_race)
        out = _assemble(unit)
        assert out["clauses"] == [] and out["entries"] == []
        for kind in ("normal", "ultimate"):
            skill = unit["psychic"]["form"][kind]
            assert skill["target_rule"] == {"kind": "目标与敌阵最后"}
            assert skill["multiplier"] == mult


def _target_skill(multiplier=1.5):
    skill = {"id": 107448, "multiplier": multiplier, "count": 1}
    skill.update(parse_skill(texts.NYA_LIGHT_FORM_TEXT)["attack"])
    return skill


def test_target_and_last_picks_default_plus_last_enemy():
    """默认目标 + 敌阵最后 1 位（纵深最大、同纵深格子编号最大）；对手先在默认位。"""
    attacker = make_unit(0, 10, 4)
    enemies = [make_unit(1, 20, 0, hp=10 ** 6), make_unit(1, 21, 1, hp=10 ** 6),
               make_unit(1, 22, 8, hp=10 ** 6)]
    engine = _engine([attacker] + enemies)
    engine.begin()
    skill = _target_skill()
    assert engine.pick_targets(engine.units["0:10"], skill, skill["count"]) == ["1:21", "1:22"]
    assert engine.pick_target(engine.units["0:10"], skill) == "1:21"


def test_target_and_last_dedupes_when_default_is_the_last_enemy():
    """两者是同一位时只攻击 1 位，不重复。"""
    attacker = make_unit(0, 30, 8)
    enemies = [make_unit(1, 40, 0, hp=10 ** 6), make_unit(1, 41, 2, hp=10 ** 6)]
    engine = _engine([attacker] + enemies)
    engine.begin()
    skill = _target_skill()
    assert engine.pick_targets(engine.units["0:30"], skill, 2) == ["1:41"]


def test_target_and_last_skips_hidden_last_enemy():
    """[隐身]跳过：最后 1 位隐身时退到可见范围内纵深最大的一位。"""
    attacker = make_unit(0, 10, 4)
    enemies = [make_unit(1, 20, 0, hp=10 ** 6), make_unit(1, 21, 3, hp=10 ** 6),
               make_unit(1, 22, 8, hp=10 ** 6)]
    engine = _engine([attacker] + enemies)
    engine.begin()
    engine.add_status("1:22", Status("隐身", "测试", tags=("正面",)), "测试")
    skill = _target_skill()
    # 默认目标是 1:20（同纵深 0，格子编号小）；最后 1 位可见敌人是 1:21（纵深 1）
    assert engine.pick_targets(engine.units["0:10"], skill, 2) == ["1:20", "1:21"]


def test_target_and_last_center_only_rewrites_the_default_target():
    """2026-11-18 真机 3/3 实证（L2-集中 §4①）：[集中·全体] 下「目标与敌阵最后」两阶段逐位改写并段到持有者。"""
    attacker = make_unit(0, 10, 4)
    enemies = [make_unit(1, 20, 0, hp=10 ** 6), make_unit(1, 21, 3, hp=10 ** 6),
               make_unit(1, 22, 8, hp=10 ** 6)]
    engine = _engine([attacker] + enemies)
    engine.begin()
    skill = _target_skill()
    assert engine.pick_targets(engine.units["0:10"], skill, 2) == ["1:20", "1:22"]
    engine.add_status("1:21", Status("集中·全体", "测试", tags=("正面",), max_stacks=1), "测试")
    assert engine.pick_targets(engine.units["0:10"], skill, 2) == ["1:21", "1:21"]


# ---------------------------------------------------------------- G2 至元御寰 / 无极灵力

def test_zhiyuan_entry_uses_state_giver_and_round_limit():
    """[至元御寰]：选择器「状态给予者」+ 持有者仍有该状态 + per_round 1；[无极灵力]带大回合清空参数。"""
    zhiyuan = ENTRY_PLUGINS["词条:至元御寰"]
    assert zhiyuan["params"] == {"caster": None}
    trigger = zhiyuan["triggers"][0]
    assert trigger["when"] == "出手结算后"
    assert trigger["target"] == "状态给予者"
    assert trigger["limit"] == {"per_round": 1}
    assert trigger["if"]["owner.status"] == "至元御寰"
    assert trigger["if"]["actor.first_action_round"] is True
    effect = trigger["do"][0]
    assert effect["name"] == "无极灵力" and effect["params"][CLEAR_ON_ROUND] is True

    wuji = ENTRY_PLUGINS["词条:无极灵力"]
    timer = wuji["triggers"][0]["do"][0]["effects"][0]
    assert timer["name"] == "无极灵力"
    assert timer["params"][CLEAR_ON_ROUND] is True
    assert "duration" not in timer                       # 时长只属于计时实例，层数按大回合清空
    with open("plugins/entries/无极灵力.json", encoding="utf-8-sig") as stream:
        raw = json.load(stream)
    assert "每个大回合开始时层数清空" in raw["note"]


def test_clear_on_round_is_a_generic_status_parameter():
    """任何带 CLEAR_ON_ROUND 参数的状态都在 begin_round 整份移除；没带参数的照常保留。"""
    unit = make_unit(0, 1, 0, hp=10 ** 6)
    engine = _engine([unit, make_unit(1, 2, 8, hp=10 ** 6)])
    engine.begin()
    engine.begin_round(1)
    engine.add_status("0:1", Status("无极灵力", "测试", stacks=2, params={CLEAR_ON_ROUND: True}),
                      "测试")
    engine.add_status("0:1", Status("普通状态", "测试"), "测试")
    engine.begin_round(2)
    assert not engine.statuses.has("0:1", "无极灵力")
    assert engine.statuses.has("0:1", "普通状态")


def test_element_skill_plugin_carries_giver():
    """元素技插件可带 giver（施放者）；不给时不写该字段（旧输入不变）。"""
    skill = ELEMENT_SKILLS[texts.ELEMENT_SKILL_ID]
    plugin = _element_skill_plugin(texts.ELEMENT_SKILL_ID, "0:100", skill, giver="0:7396")["plugin"]
    assert plugin["triggers"][0]["giver"] == "0:7396"
    plain = _element_skill_plugin(texts.ELEMENT_SKILL_ID, "0:100", skill)["plugin"]
    assert "giver" not in plain["triggers"][0]


def test_state_giver_selector_filters_dead_giver():
    """「状态给予者」取绑定参数里的 giver，已死亡时选不到人。"""
    giver = make_unit(0, 7396, 0, hp=10 ** 6)
    holder = make_unit(0, 100, 1, hp=10 ** 6)
    engine = _engine([giver, holder, make_unit(1, 9, 8, hp=10 ** 6)])
    engine.begin()
    ctx = {"owner": engine.units["0:100"], "params": {"caster": "0:7396"}, "team": 0,
           "engine": engine, "units": engine.units}
    assert select("状态给予者", {}, ctx, engine.units) == ["0:7396"]
    engine.units["0:7396"].alive = False
    assert select("状态给予者", {}, ctx, engine.units) == []


def _five_holders_engine():
    """7396 施放元素技 507396，给 5 位神无极持有者挂[至元御寰]（giver=元素极）。"""
    skill = ELEMENT_SKILLS[texts.ELEMENT_SKILL_ID]
    giver = make_unit(0, 7396, 0, element="27", hp=10 ** 6)
    giver["race_id"] = texts.ELEMENT_EXTREME
    holders = [make_unit(0, 100 + n, n + 1, element="27", hp=10 ** 6) for n in range(5)]
    for holder in holders:
        holder["plugins"].append(_element_skill_plugin(texts.ELEMENT_SKILL_ID, holder["uid"], skill,
                                                       giver=giver["uid"]))
    engine = _engine([giver] + holders + [make_unit(1, 9, 8, hp=10 ** 6)])
    engine.begin()
    return engine, giver, holders


def test_zhiyuan_each_holder_first_action_grants_one_stack_to_element_extreme():
    """5 个持有者在同一大回合各出手一次 → 元素极得到 5 层；进入下个大回合清空。"""
    engine, giver, holders = _five_holders_engine()
    assert all(getattr(engine.statuses.get(holder["uid"], "至元御寰"), "giver", None) == giver["uid"]
               for holder in holders)
    engine.begin_round(1)
    for holder in holders:
        engine.execute(engine.units[holder["uid"]], "normal", holder["skills"]["normal"],
                       targets=["1:9"])
    assert engine.statuses.stacks(giver["uid"], "无极灵力") == 5
    engine.begin_round(2)
    assert not engine.statuses.has(giver["uid"], "无极灵力")
    engine.execute(engine.units[holders[0]["uid"]], "normal",
                   holders[0]["skills"]["normal"], targets=["1:9"])
    assert engine.statuses.stacks(giver["uid"], "无极灵力") == 1


def test_zhiyuan_stops_after_status_expires_and_when_giver_dead():
    """[至元御寰]到期后不再发层；给予者已死亡时不发放。"""
    skill = ELEMENT_SKILLS[texts.ELEMENT_SKILL_ID]
    giver = make_unit(0, 39, 0, element="27", hp=10 ** 6)
    holders = [make_unit(0, 200 + n, n + 1, element="27", hp=10 ** 6) for n in range(2)]
    for holder in holders:
        holder["plugins"].append(_element_skill_plugin(texts.ELEMENT_SKILL_ID, holder["uid"], skill,
                                                       giver="0:39"))
    engine = _engine([giver] + holders + [make_unit(1, 8, 8, hp=10 ** 6)])
    engine.begin()
    engine.begin_round(1)
    for _ in range(3):
        engine.end_round()
        engine.begin_round(engine.round + 1)
    assert not any(engine.statuses.has(holder["uid"], "至元御寰") for holder in holders)
    for holder in holders:
        engine.execute(engine.units[holder["uid"]], "normal", holder["skills"]["normal"],
                       targets=["1:8"])
    assert engine.statuses.stacks("0:39", "无极灵力") == 0

    giver = make_unit(0, 39, 0, element="27", hp=10 ** 6)
    holder = make_unit(0, 300, 1, element="27", hp=10 ** 6)
    holder["plugins"].append(_element_skill_plugin(texts.ELEMENT_SKILL_ID, holder["uid"], skill,
                                                   giver="0:39"))
    engine = _engine([giver, holder, make_unit(1, 7, 8, hp=10 ** 6)])
    engine.begin()
    engine.units["0:39"].alive = False
    engine.begin_round(1)
    engine.execute(engine.units["0:300"], "normal", holder["skills"]["normal"], targets=["1:7"])
    assert engine.statuses.stacks("0:39", "无极灵力") == 0


def test_element_extreme_real_text_assembled():
    """7396 真实天命原文装配：没有未建模子句，且挂上[无极灵力]词条（计时触发器仍在）。"""
    unit = make_unit(0, 7396, 0, race_id=texts.ELEMENT_EXTREME,
                     base_race_id=texts.ELEMENT_EXTREME, hp=10 ** 6)
    unit["skills"] = {"normal": _skill(texts.ELEMENT_EXTREME_NORMAL, texts.ELEMENT_EXTREME_NORMAL_TEXT,
                                       "normal"),
                      "ultimate": _skill(texts.ELEMENT_EXTREME_ULTIMATE,
                                         texts.ELEMENT_EXTREME_ULTIMATE_TEXT, "ultimate")}
    out = _assemble(unit, texts.ELEMENT_EXTREME_LEGEND)
    assert out["clauses"] == [] and out["entries"] == []
    ids = [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]
    assert "词条:无极灵力" in ids


# ---------------------------------------------------------------- G3 解神：[灵力迷惑]

def test_jieshen_plugin_grants_confuse_after_same_consumption():
    """[解神灵力]满 2 点的触发器里直接用「对选择器执行」把[灵力迷惑]发给敌阵下1位出手。"""
    plugin = SPIRIT_PLUGINS["精灵:7545:解神"]
    trigger = next(item for item in plugin["triggers"]
                   if item["when"] == "完整回合结束后"
                   and item["if"].get("owner.counter_gte") == {"name": "解神灵力", "value": 2})
    effects = trigger["do"]
    assert effects[0] == {"effect": "改计数", "name": "解神灵力", "value": -2}
    assert effects[1]["effect"] == "改阵营资源" and effects[1]["side"] == "敌阵"
    nested = effects[2]
    assert nested["effect"] == "对选择器执行" and nested["selector"] == "敌阵下1位出手"
    assert nested["effects"][0]["name"] == "灵力迷惑"
    assert nested["effects"][0]["duration"] == {"unit": "出手", "left": 1}
    assert nested["effects"][0]["cost"] == {"kind": "抵抗之力", "value": 264}
    with open("plugins/spirits/SP/7545-圣意解神.json", encoding="utf-8-sig") as stream:
        raw = json.load(stream)
    assert "灵力迷惑" in raw["note"]


def _jieshen_engine(resist_power=None):
    plugin = SPIRIT_PLUGINS["精灵:7545:解神"]
    owner = make_unit(0, 7545, 0, race_id=texts.JIESHEN, base_race_id=texts.JIESHEN,
                      hp=10 ** 6, plugins=[plugin["id"]])
    enemy = make_unit(1, 9, 8, hp=10 ** 6)
    if resist_power is not None:
        enemy["panel"]["抵抗之力"] = resist_power
    engine = _engine([owner, enemy], {plugin["id"]: plugin})
    engine.begin()
    engine.begin_round(1)
    engine.add_counter("0:7545", "解神灵力", 2, "测试")
    engine.change_resource(1, "通灵之魂", 5, "测试")
    if resist_power is not None:
        engine._refill_powers()
    return engine


def test_jieshen_end_turn_spends_power_and_confuses_next_enemy_action():
    """消耗 2 点后：敌阵 -4 魂，敌阵下一位出手的单位获得[灵力迷惑]，且只扣一次。"""
    engine = _jieshen_engine()
    engine.end_turn(0)
    assert engine.counter("0:7545", "解神灵力") == 0
    assert engine.resources[1]["通灵之魂"]["value"] == 1
    status = engine.statuses.get("1:9", "灵力迷惑")
    assert status is not None and status.duration == {"unit": "出手", "left": 1}
    assert engine.statuses.names("1:9").count("灵力迷惑") == 1


def test_jieshen_confuse_is_negated_by_264_resist_power():
    """目标消耗 264 点[抵抗之力]令[灵力迷惑]无效。"""
    engine = _jieshen_engine(resist_power=300)
    engine.end_turn(0)
    assert not engine.statuses.has("1:9", "灵力迷惑")
    assert engine.powers[("1:9", "抵抗之力")] == 36
    assert engine.counter("0:7545", "解神灵力") == 0          # 灵力与魂照常消耗


def test_jieshen_confused_unit_hits_itself():
    """[灵力迷惑]持有者出手时把每位攻击目标改成自己（引擎已有实现）。"""
    engine = _jieshen_engine()
    engine.end_turn(0)
    confused = engine.units["1:9"]
    engine.execute(confused, "normal", confused.spec["skills"]["normal"], targets=["0:7545"])
    damage = [entry for entry in engine.log if entry.get("type") == "伤害"
              and entry.get("actor") == "1:9"]
    assert damage and damage[-1]["target"] == "1:9"


# ---------------------------------------------------------------- G4 6874：概率[回气储备]

def _noah_time_unit():
    unit = make_unit(0, 104, 0, race_id=texts.NOAH_TIME, base_race_id=texts.NOAH_TIME, hp=10 ** 6)
    unit["skills"] = {"normal": _skill(texts.NOAH_TIME_NORMAL, texts.NOAH_TIME_NORMAL_TEXT, "normal"),
                      "ultimate": _skill(texts.NOAH_TIME_ULTIMATE, texts.NOAH_TIME_ULTIMATE_TEXT,
                                         "ultimate")}
    _assemble(unit, texts.NOAH_TIME_LEGEND)
    return unit


def test_noah_time_probability_reserve_is_translated():
    """括号整段翻成「计数保底 + 40% 概率」：条件执行 → 概率执行，成功后计数清零、失败置 1。"""
    unit = _noah_time_unit()
    plugin = _inline(unit, "子句:6874:legend:4")
    assert plugin is not None
    trigger = plugin["triggers"][0]
    assert trigger["limit"] == {"per_battle": 4, "group": "恢复生命值或获得灵力枷锁"}
    effect = next(item for item in trigger["do"] if item["effect"] == "条件执行")
    assert effect["if"] == {"owner.counter_gte": {"name": "回气储备加成", "value": 1}}
    assert [item["effect"] for item in effect["effects"]] == ["加状态", "改计数"]
    assert effect["effects"][0]["name"] == "回气储备"
    assert effect["effects"][1] == {"effect": "改计数", "name": "回气储备加成", "value": 0, "set": True}
    probability = effect["otherwise"][0]
    assert probability["effect"] == "概率执行" and probability["chance"] == 0.4
    assert probability["otherwise"] == [{"effect": "改计数", "name": "回气储备加成", "value": 1,
                                         "set": True}]
    assert "重放沿用引擎随机数" in plugin["note"]


def _noah_time_engine(seed=0):
    unit = _noah_time_unit()
    engine = _engine([unit, make_unit(1, 9, 8, hp=10 ** 6)], _plugins_of(unit), seed=seed)
    engine.begin()
    return engine


def _heal_trigger(engine, times=1):
    for _ in range(times):
        engine.units["0:104"].hp = 1000
        engine.heal("0:104", 1000, "测试")


def test_noah_time_probability_falls_back_to_guaranteed_grant():
    """固定种子：第 1 次没中则计数置 1，第 2 次必得；获得后计数清零；第 5 次已用完 4 次额度。"""
    engine = _noah_time_engine(seed=0)
    sequence = []
    for _ in range(5):
        _heal_trigger(engine)
        sequence.append((engine.statuses.has("0:104", "回气储备"),
                         engine.counter("0:104", "回气储备加成")))
        if engine.statuses.has("0:104", "回气储备"):
            engine.remove_status("0:104", "回气储备", "清理")
    assert sequence[0] == (False, 1)                 # 第 1 次 40% 未中：计数置 1
    assert sequence[1] == (True, 0)                  # 第 2 次必得：获得后计数清零
    assert sequence[4] == (False, 0)                 # 「可触发4次」用完：第 5 次不再触发


def test_noah_time_probability_is_reproducible_with_same_seed():
    """概率走引擎随机数：同种子两次结果一致。"""
    outcomes = []
    for _ in range(2):
        engine = _noah_time_engine(seed=3)
        rows = []
        for _ in range(4):
            _heal_trigger(engine)
            rows.append(engine.statuses.has("0:104", "回气储备"))
            engine.remove_status("0:104", "回气储备", "清理")
        outcomes.append(rows)
    assert outcomes[0] == outcomes[1]


# ---------------------------------------------------------------- G5 可审计性

def test_target_rule_kinds_are_derived_from_implementation():
    """IMPLEMENTED_KINDS 从 pick_by_rule 源码反查；新增 kind 忘了实现时这里会变红。"""
    assert "目标与敌阵最后" in target_rules.IMPLEMENTED_KINDS
    assert target_rules.IMPLEMENTED_KINDS == target_rules.implemented_kinds()
    # 只有这两个 kind 不在 pick_by_rule 里实现（引擎 no_attack 骨架 / 装配时写进 target_rule）
    assert set(model.TARGET_RULE_KINDS) - set(target_rules.IMPLEMENTED_KINDS) == {"辅助己阵所有"}


def test_coverage_sources_reads_official_resources_once(monkeypatch):
    """G5-2：`_coverage_sources` 只读一次官方资源，图鉴归一/龙尊栏/通灵形态共用同一份。"""
    import types

    import battle_sim_main as app

    calls = []

    def fetch(downloader, keys):
        calls.append(keys)
        return types.SimpleNamespace(files={"合成": "资源".encode("utf-8")})

    def sources(files):
        assert files == {"合成": "资源".encode("utf-8")}
        return {"dictionary": {"6986": {"groupRaceId": "6984"}},
                "almighty": {"7580": {"x": 1}}, "skills": {"1": {"name": "技"}}}

    monkeypatch.setattr(app, "Downloader", lambda cache: object())
    monkeypatch.setattr(app, "fetch_all", fetch)
    monkeypatch.setattr(app, "load_sources", sources)
    extra = app._coverage_sources("合成缓存路径")
    assert calls == [app.KEYS]
    assert extra["group_of"] == {6986: 6984}
    assert extra["almighty"] == {"7580": {"x": 1}}
    assert extra["sources"]["skills"] == {"1": {"name": "技"}}
