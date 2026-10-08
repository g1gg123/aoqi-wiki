# -*- coding: utf-8 -*-
"""灵初奇迹五王验收：五只用「规格附录的真实原文」整段装配，并检查奇迹机制、词条与天命登记确实挂上。

`miracle_real_texts.REAL_TEXTS` 与规格附录逐字一致（含换行）。装配走真实入口的取文方式：
普攻 `skills.parse_skill`，超杀按句拆开后由奇迹机制覆盖（不逐句翻译），天命整段 `assemble.assemble_unit`。
"""
import pytest

from aoqi_sim import miracle
from aoqi_sim.assemble import ENGINE_ENTRIES, UNMODELED_ENTRIES, assemble_unit
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import parse_skill, split_clauses
from tests.sim.miracle_real_texts import RACES, REAL_TEXTS
from tests.sim.simbuild import make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
MIRACLE_PLUGINS = load_dir("plugins/miracle")
SPIRIT_PLUGINS = load_dir("plugins/spirits")
OWN = miracle.OWN_MIRACLE


def _unit(race, slot=0):
    """按附录原文构造一只 unit：普攻已拆成骨架与子句，超杀按句拆开（装配时由奇迹机制覆盖）。"""
    texts = REAL_TEXTS[race]
    unit = make_unit(0, race, slot, race_id=race, base_race_id=race)
    parsed = parse_skill(texts["normal"])
    unit["skills"]["normal"].update(parsed["attack"] or {})
    unit["skills"]["normal"]["clauses"] = parsed["clauses"]
    unit["skills"]["ultimate"]["clauses"] = split_clauses(texts["ultimate"])
    return unit


def _attach(unit, race):
    return assemble_unit(unit, REAL_TEXTS[race]["legend"], set(ENTRY_PLUGINS), ())


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


@pytest.mark.parametrize("race", RACES)
def test_real_text_assembles_without_unmodeled_clause_or_entry(race):
    """附录原文整段装配后，未建模子句与未建模词条都必须为空。"""
    unit = _unit(race)
    out = _attach(unit, race)
    assert out["clauses"] == []
    assert out["entries"] == []


@pytest.mark.parametrize("race", RACES)
def test_ultimate_clauses_are_covered_not_translated(race):
    """超杀原句由奇迹机制覆盖：不生成超杀的子句插件（否则每段都会按 skill.kind 重复触发）。"""
    unit = _unit(race)
    _attach(unit, race)
    prefix = "子句:%d:ultimate" % race
    assert not [item for item in unit["plugins"] if (item if isinstance(item, str) else item.get("id", "")
                                                       ).startswith(prefix)]


@pytest.mark.parametrize("race", RACES)
def test_miracle_mechanism_and_entries_attached(race):
    """五种奇迹的效果插件、共缔、奇迹连打与专属奇迹词条确实挂上；团队标签一致。"""
    unit = _unit(race)
    _attach(unit, race)
    ids = _ids(unit)
    assert set(miracle.PLUGIN_IDS) <= set(ids)
    assert {"词条:灵初·奇迹共缔", "词条:奇迹连打", "词条:%s之奇迹" % OWN[race]} <= set(ids)
    assert miracle.TEAM_TAG in unit["tags"]


def test_miracle_plugins_are_valid_and_cover_all_five_miracles():
    """五份奇迹插件都能通过插件校验并由 load_dir 读入；骨架按各自所属五王的超杀攻击句解析。"""
    assert sorted(MIRACLE_PLUGINS) == sorted(miracle.PLUGIN_IDS)
    for name in miracle.MIRACLE_NAMES:
        assert MIRACLE_PLUGINS["奇迹:%s" % name]["triggers"]
        assert miracle.SKELETONS[name]["multiplier"] is not None
    assert miracle.SKELETONS["光"]["count"] == 2 and miracle.SKELETONS["光"]["multiplier"] == 2.2
    assert miracle.SKELETONS["炎"]["multiplier"] == 1.0          # 「合计受到…毁灭伤害」不影响攻击骨架


def test_engine_entries_only_holds_engine_managed_entries():
    """奇迹词条不能靠 ENGINE_ENTRIES 或 UNMODELED_ENTRIES 隐藏：它们都是真正装配的插件。"""
    assert ENGINE_ENTRIES == frozenset(("龙尊觉醒",))
    for name in ("灵初·奇迹共缔", "奇迹连打", "星之奇迹", "光之奇迹", "灵之奇迹", "炎之奇迹", "影之奇迹"):
        assert name not in ENGINE_ENTRIES
        assert name not in UNMODELED_ENTRIES


def test_legend_spirit_plugins_registered():
    """帝释天的[元素变化·进攻]天命、龙炎的[炽煌不熄]天命是精灵插件（原句登记）；龙炎带上[炽煌不熄]词条。"""
    unit = _unit(7271)
    _attach(unit, 7271)
    assert "精灵:7271:奇迹星枢" in _ids(unit)
    unit = _unit(7269)
    _attach(unit, 7269)
    assert "精灵:7269:奇迹炽煌" in _ids(unit)
    assert "词条:炽煌不熄" in _ids(unit)


def test_tiansheng_legend_gives_element_change_to_three_kings():
    """帝释天天命：前3个大回合开始时，己阵帝释天、诺亚、修尔各获得1次[元素变化·进攻]（阵容里其他精灵不获得）。"""
    trigger = SPIRIT_PLUGINS["精灵:7271:奇迹星枢"]["triggers"][0]
    assert trigger["when"] == "大回合开始" and trigger["if"] == {"round.lte": 3}
    assert trigger["target"] == "己阵全体"
    assert trigger["filter"] == {"race_in": [7271, 7266, 7268]}
    assert trigger["do"][0]["name"] == "元素变化·进攻" and trigger["do"][0]["charges"] == 1
