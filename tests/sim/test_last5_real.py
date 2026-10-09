# -*- coding: utf-8 -*-
"""灵初最后五只的真实原文验收（规格 `docs/research/2026-10-08-最后五只与奇迹修正机制规格.md` 附录）。

与 `test_miracle_real.py` 同一套做法：`last5_real_texts.REAL_TEXTS` 与附录逐字一致（含换行）。
普攻用 `skills.parse_skill`（异灵的「异灵：」部分切到 alter），超杀与天命整段装配 `assemble.assemble_unit`。
装配后未建模子句与未建模词条都必须为空，并检查各自的机制插件与异灵模板确实挂上。
"""
import pytest

from aoqi_sim.assemble import ENGINE_ENTRIES, SPIRIT_COMPANIONS, UNMODELED_ENTRIES, assemble_unit
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import parse_skill, split_clauses
from tests.sim.last5_real_texts import REAL_TEXTS, RACES
from tests.sim.simbuild import make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
SPIRIT_PLUGINS = load_dir("plugins/spirits")


def _unit(race):
    """按附录原文构造一只 unit：普攻与超杀拆成骨架、子句与「异灵：」部分（alter）。"""
    texts = REAL_TEXTS[race]
    unit = make_unit(0, race, 0, race_id=race, base_race_id=race)
    for kind in ("normal", "ultimate"):
        parsed = parse_skill(texts[kind])
        unit["skills"][kind].update(parsed["attack"] or {})
        unit["skills"][kind]["clauses"] = parsed["clauses"]
        if parsed.get("alter") is not None:
            unit["skills"][kind]["alter"] = parsed["alter"]
    return unit


def _attach(unit, race):
    return assemble_unit(unit, REAL_TEXTS[race]["legend"], set(ENTRY_PLUGINS), ())


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


@pytest.mark.parametrize("race", RACES)
def test_real_text_assembles_without_unmodeled_clause_or_entry(race):
    """附录原文整段装配后，未建模子句与未建模词条都必须为空（「异灵：」原文由异灵模板覆盖）。"""
    unit = _unit(race)
    out = _attach(unit, race)
    assert out["clauses"] == []
    assert out["entries"] == []


def test_real_texts_do_not_use_engine_or_unmodeled_entry_tables():
    """五只的机制都走精灵插件、词条插件或伴生模板，不靠 ENGINE_ENTRIES 或 UNMODELED_ENTRIES 隐藏。"""
    assert ENGINE_ENTRIES == frozenset(("龙尊觉醒",))
    for name in ("造物之力", "异灵超杀", "星冕之力"):
        assert name not in ENGINE_ENTRIES and name not in UNMODELED_ENTRIES


def test_clone_legend_and_ultimate_are_covered_by_spirit_plugin():
    """以撒 6777：克隆的天命两句与超杀的「令克隆体…」一句由精灵插件 精灵:6777:以撒 覆盖，并声明伴生种类为克隆。"""
    unit = _unit(6777)
    _attach(unit, 6777)
    assert "精灵:6777:以撒" in _ids(unit)
    assert SPIRIT_COMPANIONS[6777] == {"kind": "克隆", "virtual_contract": {"7532": 7396}}
    assert "词条:灵初被动" in _ids(unit) and "词条:免疫气势降低" in _ids(unit) and "词条:受伤降低" in _ids(unit)


def test_alien_template_built_from_alter_text():
    """秩序 6855：「异灵：」原文得出异灵模板——普攻 100%，超杀 3 位生命值最少 110% 并带「出手后，降低敌阵2点通灵之魂」。"""
    unit = _unit(6855)
    _attach(unit, 6855)
    template = unit["companion"]
    assert template["race_id"] == 6856
    normal, ultimate = template["skills"]["normal"], template["skills"]["ultimate"]
    assert normal["multiplier"] == 1.0 and normal["count"] == 1 and normal.get("target_rule") is None
    assert ultimate["count"] == 3 and ultimate["multiplier"] == 1.1
    assert ultimate["target_rule"] == {"kind": "生命值最少"}
    assert ultimate["clauses"] == ["出手后，降低敌阵2点通灵之魂"]
    assert [item for item in template["plugins"] if (item if isinstance(item, str) else item["id"]).startswith(
        "子句:6856:ultimate")]
    # 本体的超杀只剩 220%×3 与「出手后，吸收敌阵2点通灵之魂」，不再含异灵的 110% 与降魂
    assert unit["skills"]["ultimate"]["multiplier"] == 2.2 and unit["skills"]["ultimate"]["count"] == 3
    assert unit["skills"]["ultimate"]["clauses"] == ["出手后，吸收敌阵2点通灵之魂"]


def test_alien_mechanism_plugins_attached():
    """秩序的天命插件声明异灵，并把[异灵超杀]词条静态挂上（不靠获得时动态绑定）。"""
    unit = _unit(6855)
    _attach(unit, 6855)
    assert "精灵:6855:秩序" in _ids(unit) and "词条:异灵超杀" in _ids(unit)
    assert SPIRIT_COMPANIONS[6855] == {"kind": "异灵"}


def test_hero_and_normal_clauses_of_dragon_form_covered():
    """神剑重锋龙神 7434：圣剑形态的普攻、超杀两句由 精灵:7434:圣剑形态 覆盖，原超杀的回血仍是本体子句。"""
    unit = _unit(7434)
    _attach(unit, 7434)
    ids = _ids(unit)
    assert "精灵:7434:圣剑形态" in ids and "精灵:7434:龙神" in ids
    assert any(item.startswith("子句:7434:ultimate") for item in ids if isinstance(item, str))


def test_star_crown_plugin_and_morph_plugins_attached():
    """星冕圣王 6658 与黯轨巡弋 7152：变身机制的精灵插件与星冕之力词条确实挂上；7152 的分档超杀由插件覆盖。"""
    unit = _unit(6658)
    _attach(unit, 6658)
    assert "精灵:6658:星冕" in _ids(unit)
    unit = _unit(7152)
    _attach(unit, 7152)
    ids = _ids(unit)
    assert "精灵:7152:黯轨" in ids
    assert "子句:7152:legend:2" in ids                       # 天命第 2 句（攻击克制降魂）仍由翻译器翻译


def test_real_text_split_keeps_alter_out_of_owner_clauses():
    """「异灵：」之后的子句不在本体 clauses 里：split_clauses 仍能看到原文，本体只留 parse 的 clauses。"""
    parsed = parse_skill(REAL_TEXTS[6855]["ultimate"])
    assert all(not clause.startswith("异灵") for clause in parsed["clauses"])
    assert any(clause.startswith("异灵：") for clause in split_clauses(REAL_TEXTS[6855]["ultimate"]))
