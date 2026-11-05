# -*- coding: utf-8 -*-
"""异灵不继承[灵初被动]（第九轮 t20 判读 `2026-11-05-异灵受击回气-判读.md` §6，2026-11-06 落地）。

判据是气势规则：异灵 7356 打满气势目标应 +50（非灵初），灵初本体 7355 是 0（实测 64 条 0 反例）。
两处都要过同一张 `assemble._COMPANION_INHERIT_SKIP`：
  ① 本体 → 异灵的插件继承（`companion_inherited_plugins`）；
  ② 异灵模板 skills/plugins 的整份深拷贝（`inputs._assemble` 第二遍复制的 copy、以及 `_alien_companion`
     生成的模板本身——否则「异灵：拥有[灵初被动]」的原文仍会挂上）。
同表先例：`inputs._inherit_contract` 的契约继承早就跳过 `词条:灵初被动`（inputs.py:423）。
"""
import os

from aoqi_sim.assemble import (_COMPANION_INHERIT_SKIP, assemble_unit, companion_inherited_plugins,
                               companion_plugin_skipped, companion_plugins_for_copy)
from aoqi_sim.inputs import _assemble
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import parse_skill
from tests.sim.simbuild import make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS = load_dir(os.path.join(ROOT, "plugins"))
PASSIVE = "词条:灵初被动"
ALIEN_ULT = "词条:异灵超杀"


def ids_of(items):
    return [item if isinstance(item, str) else item.get("id") for item in items or ()]


def plugin_entry(pid, name=None):
    return {"id": pid, "plugin": {"id": pid, "name": name or pid, "status": "待验证", "triggers": []}}


# ---------------------------------------------------------------- 跳过表与两个入口

def test_skip_table_contains_alien_passive_and_alien_ultimate():
    assert PASSIVE in _COMPANION_INHERIT_SKIP
    assert ALIEN_ULT in _COMPANION_INHERIT_SKIP


def test_plugin_skip_helper_reads_string_ids():
    assert companion_plugin_skipped(PASSIVE) is True
    assert companion_plugin_skipped("星神:诛敌不息") is False
    assert companion_plugin_skipped(None) is False


def test_companion_inherited_plugins_drops_passive_keeps_progression_and_entries():
    """本体 → 异灵只继承养成插件与天命词条；[灵初被动] 与[异灵超杀] 跳过，精灵插件/技能子句本来就不继承。"""
    owner_plugins = [PASSIVE, ALIEN_ULT, plugin_entry("词条:坚固防御"), "星神:诛敌不息",
                     "精灵:7355:秩序", "子句:7355:ultimate:1", plugin_entry("元魂:觉醒减伤")]
    inherited = ids_of(companion_inherited_plugins(owner_plugins))
    assert inherited == ["词条:坚固防御", "星神:诛敌不息", "元魂:觉醒减伤"]


def test_companion_plugins_for_copy_filters_and_deep_copies():
    """模板整份拷贝也过同一张表（深拷贝：改输出不影响模板入参）。"""
    template = [PASSIVE, "星神:诛敌不息", plugin_entry(ALIEN_ULT), plugin_entry("词条:固伤提升")]
    copied = companion_plugins_for_copy(template)
    assert ids_of(copied) == ["星神:诛敌不息", "词条:固伤提升"]
    copied[1]["plugin"]["name"] = "改过的名字"
    assert template[3]["plugin"]["name"] == "词条:固伤提升"


# ---------------------------------------------------------------- inputs._assemble：异灵单位本身

def test_alien_unit_does_not_get_passive_but_owner_keeps_it():
    """战报里已有的异灵：模板插件与本体继承两条路都不带[灵初被动]，本体仍带。"""
    owner = make_unit(0, 1, 0, race_id=7355, base_race_id=7355)
    owner["skills"] = {"normal": {"id": 107355}, "ultimate": {"id": 207355}}
    owner["plugins"] = [plugin_entry(PASSIVE), "星神:诛敌不息"]
    owner["companion"] = {"skills": {"normal": {"id": 107356}, "ultimate": {"id": 207356}},
                          "plugins": [plugin_entry(PASSIVE), plugin_entry("元魂:觉醒减伤")]}
    alien = make_unit(0, 2, 0, race_id=7356, base_race_id=7356)
    alien["relation"] = {"kind": "异灵", "owner": "0:1"}
    alien["skills"] = {"normal": {"id": 107356}, "ultimate": {"id": 207356}}

    _assemble({"dictionary": {}, "skills": {}, "ideals": {}, "cfg": None}, [owner, alien], set(), ())

    alien_ids = ids_of(alien["plugins"])
    assert PASSIVE not in alien_ids                       # 两条路都跳过
    assert "星神:诛敌不息" in alien_ids                    # 继承表放行的养成插件
    assert "元魂:觉醒减伤" in alien_ids                    # 模板自带的插件
    assert PASSIVE in ids_of(owner["plugins"])            # 本体不受影响


# ---------------------------------------------------------------- 模板生成：异灵原文自带[灵初被动]

def test_alien_template_from_clause_drops_passive():
    """「异灵：拥有[灵初被动]」装配出来的模板不带该词条（否则引擎创建异灵时仍当灵初）。"""
    owner = make_unit(0, 1, 0, race_id=7355, base_race_id=7355)
    owner["skills"]["normal"]["id"] = 107355
    owner["skills"]["ultimate"]["id"] = 207355
    for kind, text in (("normal", "攻击1位精灵，造成100%攻击伤害；异灵：拥有[灵初被动]"),
                       ("ultimate", "攻击1位精灵，造成400%攻击伤害；\n异灵：攻击1位精灵，造成400%攻击伤害")):
        parsed = parse_skill(text)
        owner["skills"][kind].update(parsed["attack"] or {})
        owner["skills"][kind]["clauses"] = parsed["clauses"]
        if parsed.get("alter") is not None:
            owner["skills"][kind]["alter"] = parsed["alter"]

    assemble_unit(owner, "1.拥有[灵初被动]；3.进入战斗时，创造异灵加入战斗", PLUGINS, ())

    template = owner["companion"]
    assert template is not None
    assert PASSIVE not in ids_of(template["plugins"])
    assert PASSIVE in ids_of(owner["plugins"])            # 本体照旧：拥有[灵初被动]
