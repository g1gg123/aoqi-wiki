# -*- coding: utf-8 -*-
"""F 系列（2026-10-21）修复规格 S1/S2/S5 的口径测试。全部使用合成数据。

- S1：英雄技开战条件的计数对象 = 上阵主精灵 + 契约精灵；神使、异灵、克隆体、天觉不计；
  属性取元素技变色后的开战属性；`sources.hero_skill` 的 counts 里写明计入与排除的 uid。
- S2：`owner.morphed` 在持有者带[变身]（MORPH_STATUS）**或**[变身契约]（TRANSFORM_STATUS）时都为真；
  子句里「无法被变身精灵使用」翻成 `owner.morphed: false`。
- S5：变身期间普攻回气按被变身的来源单位有没有[灵初被动]判定。
"""
import copy
import types

import pytest

from aoqi_sim import clauses, heroes
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _add_hero_skill_effects, _apply_formation_code, _record_hero_skill
from aoqi_sim.plugins import MORPH_STATUS, TRANSFORM_STATUS, matches
from aoqi_sim.status import Status, StatusBook
from tests.sim.simbuild import make_input, make_unit

# 合成图鉴记录：属性编号见 CLAUDE.md（23 神火、24 神暗、25 神光、26 神灵、27 神无极）；
# 39 是官方「超级英雄」职业编号，授予者的 heroSkillNo 决定英雄技归属。
DICTIONARY = {
    "9101": {"groupRaceId": 0, "attributes": "23", "job": "39-32", "heroSkillNo": 307605},
    "9102": {"groupRaceId": 0, "attributes": "23", "job": "21"},
    "9103": {"groupRaceId": 0, "attributes": "23", "job": "22"},
    "9104": {"groupRaceId": 0, "attributes": "23", "job": "24"},
    "9105": {"groupRaceId": 0, "attributes": "27", "job": "21"},
    "9201": {"groupRaceId": 0, "attributes": "24", "job": "39-32", "heroSkillNo": 307517},
    "9202": {"groupRaceId": 0, "attributes": "24", "job": "21"},
    "9203": {"groupRaceId": 0, "attributes": "24", "job": "22"},
    "9204": {"groupRaceId": 0, "attributes": "27", "job": "24"},
}


def _unit(team, fid, slot, race, relation=None, **kw):
    unit = make_unit(team, fid, slot, **kw)
    unit["race_id"] = race
    record = DICTIONARY[str(race)]
    unit["element"] = record["attributes"]
    unit["job"] = record["job"]
    unit["relation"] = relation
    return unit


def _hero_src(skill_id=307605):
    text = heroes.HERO_PLUGINS[skill_id]["hero"]["text"]
    return {"skills": {str(skill_id): {"name": "测试英雄技", "desc": "技能效果：" + text}},
            "dictionary": copy.deepcopy(DICTIONARY)}


# ---------------------------------------------------------------- S1 计数对象


def _five_units(element="23", relation=None):
    """授予者 + 3 位主精灵 + 1 位关联单位（relation 由调用方给），全部同一属性。"""
    units = [_unit(0, 1, 0, 9101), _unit(0, 2, 1, 9102), _unit(0, 3, 2, 9103),
             _unit(0, 4, 3, 9104)]
    units.append(_unit(0, 5, 4, 9105, relation=relation))
    units.append(make_unit(1, 9, 0, hp=10 ** 9))
    if element is not None:
        for unit in units[:-1]:
            if unit["team"] == 0:
                unit["element"] = element
    return units


def test_s1_契约精灵计入使条件刚好成立():
    """2 位主精灵 + 1 位契约精灵同属性 → 数量条件 3 成立；去掉契约就不成立（F 系列之后）。"""
    requires = {"element_count_gte": {"elements": ["23"], "n": 3}}
    units = [_unit(0, 1, 0, 9102), _unit(0, 2, 1, 9103),
             _unit(0, 3, 2, 9103, relation={"kind": "契约", "owner": "0:1"}),
             make_unit(1, 9, 0, hp=10 ** 9)]
    result = heroes.evaluate_requires(requires, units, 0)
    assert result["active"] is True
    assert result["counts"]["counted_uids"] == ["0:1", "0:2", "0:3"]
    assert result["counts"]["main_units"] == 2 and result["counts"]["contract_units"] == 1

    # 阵型代码路径的「召唤」与战报「契约」同一口径
    units[2]["relation"] = {"kind": "召唤", "owner": "0:1"}
    assert heroes.evaluate_requires(requires, units, 0)["active"] is True

    # 换成神使：不计入，条件不成立
    units[2]["relation"] = {"kind": "神使", "owner": "0:1"}
    result = heroes.evaluate_requires(requires, units, 0)
    assert result["active"] is False
    assert "少于 3 位" in result["reason"]
    assert result["counts"]["counted_uids"] == ["0:1", "0:2"]


@pytest.mark.parametrize("kind,reason", [
    ("神使", "神使不计入"),
    ("异灵", "异灵不计入"),
    ("克隆", "克隆体不计入"),
    ("天觉契约", "天觉（type=8 召唤）不计入"),
])
def test_s1_神使异灵克隆天觉不计入并写原因(kind, reason):
    """四类关联单位都不计入，`counts.excluded` 写明 uid 与原因（天觉按不计、待验证）。"""
    requires = {"element_count_gte": {"elements": ["23"], "n": 2}}
    units = [_unit(0, 1, 0, 9102), _unit(0, 2, 1, 9103, relation={"kind": kind, "owner": "0:1"}),
             make_unit(1, 9, 0, hp=10 ** 9)]
    result = heroes.evaluate_requires(requires, units, 0)
    assert result["active"] is False
    assert result["counts"]["counted_uids"] == ["0:1"]
    assert result["counts"]["excluded"] == [
        {"uid": "0:2", "relation": kind, "reason": result["counts"]["excluded"][0]["reason"]}]
    assert reason in result["counts"]["excluded"][0]["reason"]


def test_s1_契约精灵的职业与基础职业也计入():
    """job_count_gte / base_job_kinds_gte 同样把契约精灵算进去（四个条件同一口径）。"""
    requires = {"job_count_gte": {"jobs": {"神速": 2}},
                "base_job_kinds_gte": 2}
    units = [_unit(0, 1, 0, 9102),                       # 神速
             _unit(0, 2, 1, 9103),                       # 神攻
             _unit(0, 3, 2, 9105, relation={"kind": "召唤", "owner": "0:1"}),   # 神速
             make_unit(1, 9, 0, hp=10 ** 9)]
    result = heroes.evaluate_requires(requires, units, 0)
    assert result["active"] is True
    assert result["counts"]["jobs"]["神速"] == 2

    units[2]["relation"] = {"kind": "克隆", "owner": "0:1"}
    result = heroes.evaluate_requires(requires, units, 0)
    assert result["active"] is False


def test_s1_元素技变色后的属性计入():
    """先按阵型代码元素技改属性（507006 → 26 神灵），再求值：计的是变色后的属性。"""
    src = {"dictionary": copy.deepcopy(DICTIONARY),
           "transform_skills": {507006: {"id": 507006, "name": "测试元素技", "desc": "", "type": 0,
                                         "effects": ["ARR_RACE_TYPE:26:ALL:"], "attributes": []}}}
    units = [_unit(0, 1, 0, 9201), _unit(0, 2, 1, 9202),
             _unit(0, 3, 2, 9203), _unit(0, 4, 3, 9204), make_unit(1, 9, 0, hp=10 ** 9)]
    requires = heroes.HERO_PLUGINS[307517]["hero"]["requires"]
    before = heroes.evaluate_requires(requires, units, 0)
    assert before["active"] is False and before["counts"]["element_kinds"] == 2
    decoded = {"ps": [{"p": 0, "r": 9201}, {"p": 1, "r": 9202},
                      {"p": 2, "r": 9203}, {"p": 3, "r": 9204}],
               "sc": {"ts": {"s": [{"i": 507006, "s": [{"p": 1}]}]}}}
    warnings = []
    _apply_formation_code(src, "CODE", decoded, units, warnings, scene={}, team=0)
    assert not warnings
    assert units[1]["element"] == "26"
    after = heroes.evaluate_requires(requires, units, 0)
    assert after["active"] is True
    assert after["counts"]["elements"] == {"24": 2, "26": 1, "27": 1}
    assert after["counts"]["element_kinds"] == 3


def test_s1_counts写进sources_hero_skill():
    """`sources.hero_skill[team].counts` 给出 counted_uids 与被排除的 uid、原因。"""
    units = _five_units(relation={"kind": "契约", "owner": "0:1"})
    units.insert(5, _unit(0, 6, 5, 9105, relation={"kind": "神使", "owner": "0:1"}))
    warnings = []
    info = _add_hero_skill_effects(307605, units, team=0, src=_hero_src(), warnings=warnings)
    hero_sources, unmodeled = {}, {}
    _record_hero_skill(info, hero_sources, unmodeled, 0)
    row = hero_sources["0"]
    assert row["active"] is True
    counts = row["counts"]
    assert counts["counted_uids"] == ["0:1", "0:2", "0:3", "0:4", "0:5"]
    assert counts["contract_units"] == 1
    assert counts["excluded"] == [{"uid": "0:6", "relation": "神使",
                                   "reason": "神使不计入英雄技开战条件"}]
    assert not warnings


# ---------------------------------------------------------------- S2 变身状态


def _matches_morphed(unit, statuses, want):
    """条件的 owner 在引擎里是单位对象（带 .uid），这里用最小桩。"""
    return matches({"owner.morphed": want}, {"owner": types.SimpleNamespace(uid=unit["uid"]),
                                             "statuses": statuses})


def test_s2_owner_morphed在两种变身状态时都为真():
    unit = make_unit(0, 1, 0)
    empty = StatusBook()
    assert _matches_morphed(unit, empty, False) is True
    assert _matches_morphed(unit, empty, True) is False
    for name in (MORPH_STATUS, TRANSFORM_STATUS):
        book = StatusBook()
        book.add(unit["uid"], Status(name, "测试"))
        assert _matches_morphed(unit, book, True) is True
        assert _matches_morphed(unit, book, False) is False


def test_s2_无状态时条件仍是假():
    """没有 owner/statuses 上下文时一律不成立（与旧实现一致）。"""
    assert matches({"owner.morphed": True}, {}) is False
    assert matches({"owner.morphed": False}, {}) is False


def test_s2_无法被变身精灵使用翻成morphed_false():
    """「（…且无法被变身精灵使用）」加到整句所有触发器的条件上（F 系列 S2，待验证）。"""
    text = ("出手后，获得气势100点与[连携]"
            "（上述所有效果每个大回合仅触发1次，且无法被变身精灵使用）")
    plugin, rest = clauses.translate_partial(text, "ultimate", "子句:合成:1", skill_id=206658)
    assert plugin is not None and rest == []
    trigger = plugin["triggers"][0]
    assert trigger["if"]["owner.morphed"] is False
    assert trigger["if"]["skill.id"] == 206658
    assert "无法被变身精灵使用" in plugin["note"]
    # 其余翻译不受影响：气势 +100 与[连携]
    assert [item["effect"] for item in trigger["do"]] == ["改气势", "额外出手"]


def test_s2_没有这句话的子句不加条件():
    plugin, _rest = clauses.translate_partial("出手后，获得气势50点", "ultimate", "子句:合成:2")
    assert plugin is not None
    assert "owner.morphed" not in (plugin["triggers"][0].get("if") or {})


# ---------------------------------------------------------------- S5 变身期间普攻回气

def _s5_engine():
    """合成引擎：0:1 持有灵初被动、0:2 没有；0:1 可变身为 0:2。"""
    holder = make_unit(0, 1, 0, hp=1000)
    source = make_unit(0, 2, 3, hp=1000)
    enemy = make_unit(1, 9, 0, hp=10 ** 9, pa=10, pd=10, ma=10, md=10)
    engine = Engine(make_input([holder, source, enemy]), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_s5_变身来源没有灵初被动时普攻照常回气():
    engine = _s5_engine()
    holder = engine.units["0:1"]
    engine.add_status("0:1", Status("灵初被动", "测试"), "测试")
    engine.begin_morph("0:1", "0:2", "大回合", "测试")
    holder.vigour = 0
    engine.execute(holder, "normal", engine.skill_for(holder, "normal"), targets=["1:9"])
    assert holder.vigour == 50, "变身为没有[灵初被动]的来源后，普攻应 +50（F 系列 S5）"


def test_s5_变身来源有灵初被动时普攻不回气():
    engine = _s5_engine()
    holder = engine.units["0:1"]
    engine.add_status("0:2", Status("灵初被动", "测试"), "测试")
    engine.begin_morph("0:1", "0:2", "大回合", "测试")
    holder.vigour = 0
    engine.execute(holder, "normal", engine.skill_for(holder, "normal"), targets=["1:9"])
    assert holder.vigour == 0


def test_s5_不变身时看自己有没有灵初被动():
    engine = _s5_engine()
    holder = engine.units["0:1"]
    engine.add_status("0:1", Status("灵初被动", "测试"), "测试")
    holder.vigour = 0
    engine.execute(holder, "normal", engine.skill_for(holder, "normal"), targets=["1:9"])
    assert holder.vigour == 0


# ---------------------------------------------------------------- S8 无持续时间的特殊属性提升


def test_s8_无持续时间的暴击率提升翻成永久属性加成():
    plugin = clauses.translate("前3个大回合开始时，获得暴击率提升10%", "legend", "子句:测试:legend:2")
    assert plugin["triggers"][0]["do"] == [{"effect": "属性加成", "stat": "暴击率", "value": 0.1}]


def test_s8_带持续时间的暴击率提升仍是状态():
    plugin = clauses.translate("攻击前，获得暴击率提升40%（持续1次攻击）", "legend", "子句:测试:legend:3")
    assert plugin is None or all(
        do["effect"] != "属性加成" for trigger in plugin["triggers"] for do in trigger["do"])


def test_s8_前3个大回合每次加10而且累加到30():
    """用户确认 F1：7580「前3个大回合开始时，获得暴击率提升10%」第 3 大回合起共 +30%，之后保持。"""
    plugin = clauses.translate("前3个大回合开始时，获得暴击率提升10%", "legend", "子句:测试:legend:2")
    holder = make_unit(0, 1, 0, hp=10 ** 9)
    holder["plugins"] = [{"id": plugin["id"], "plugin": plugin}]
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    engine = Engine(make_input([holder, enemy]), {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    engine.begin()
    seen = []
    for n in range(1, 6):
        engine.begin_round(n)
        seen.append(round(engine.units["0:1"].stat("暴击率"), 6))
    assert seen == [0.1, 0.2, 0.3, 0.3, 0.3]
