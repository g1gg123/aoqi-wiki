# -*- coding: utf-8 -*-
"""Wave4：靶点 1（敌方 6986/7662 伤害黑洞）与「己阵使用…精灵」计数口径修复的回归测试。

根因（2026-12-02）：`team.god_element*` 三个谓词把独立占格的契约/召唤精灵排除在外，
与英雄技开战条件（`heroes.counted_units`）口径分裂。战报铁证 bi_44723076993 / bi_44723024834：
敌方阵容 6407/6887/7120(契约)/6677/7115 = 神光 5 只，真机 7662 第 2 次及以后的每次通灵都是
「先扣 18 魂、同一记录再 +6 魂」，+6 只能来自天命 [造化归一] 的「后续通灵时，获得6点通灵之魂」
⇒ 该天命在真机里生效；引擎只数到 4 只、条件失败，全队丢掉 [元素共鸣]（伤害提升 40%、受伤降低 30%）
与后续每次通灵 +6 魂。
"""
import pytest

from aoqi_sim import heroes, model
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import counted_lineup_unit, load_dir, matches
from tests.sim.simbuild import make_input, make_unit

ALL_PLUGINS = load_dir("plugins")


def _engine(units):
    engine = Engine(make_input(units), dict(ALL_PLUGINS), handlers={}, scene_handlers={})
    engine.halt_on_end = False
    return engine


def _ctx(engine, team=0):
    return {"engine": engine, "team": team, "units": engine.units}


def _lineup(main_elements, contract_kind="契约", contract_element="25"):
    """1 只通灵方（0:1）+ N 只神属性主精灵 + 1 只契约/召唤精灵（占 9 号格之外的空格）。"""
    units = [make_unit(0, 1, 0, element=main_elements[0])]
    for n, element in enumerate(main_elements[1:], start=1):
        units.append(make_unit(0, 1 + n, n, element=element))
    contract = make_unit(0, 90, 8, element=contract_element)
    contract["relation"] = {"kind": contract_kind, "owner": "0:1"}
    units.append(contract)
    units.append(make_unit(1, 9, 0, element="24"))          # 敌方（校验要求两边都有单位）
    return units


# ---- 常量单一事实源 ----

def test_counted_contract_kinds_is_single_source():
    """「己阵使用…精灵」的计数对象只有一份常量（model），heroes 再导出同一个元组。"""
    assert model.COUNTED_CONTRACT_KINDS == ("契约", "召唤")
    assert heroes.COUNTED_CONTRACT_KINDS is model.COUNTED_CONTRACT_KINDS
    assert "天觉契约" not in model.COUNTED_CONTRACT_KINDS


# ---- counted_lineup_unit ----

@pytest.mark.parametrize("kind,counted", [
    (None, True),
    ("契约", True),
    ("召唤", True),
    ("神使", False),
    ("克隆", False),
    ("异灵", False),
    ("天觉契约", False),
])
def test_counted_lineup_unit_matches_hero_skill_lineup_scope(kind, counted):
    unit = make_unit(0, 1, 0, element="25")
    engine = _engine([unit, make_unit(1, 2, 0, element="25")])
    target = engine.units["0:1"]
    target.spec["relation"] = None if kind is None else {"kind": kind, "owner": "0:1"}
    assert counted_lineup_unit(target) is counted


# ---- team.same_god_element_gte ----

def test_same_god_element_counts_contract_unit_in_lineup():
    """4 只神光主精灵 + 1 只神光契约 = 5 只：天命「≥5」应成立（Wave4 修复点）。"""
    engine = _engine(_lineup(["25"] * 4))
    cond = {"team.same_god_element_gte": {"elements": ["25"], "value": 5}}
    assert matches(cond, _ctx(engine)) is True


def test_same_god_element_does_not_count_other_relations():
    """同一阵容把契约换成神使/克隆/异灵/天觉契约：只数到 4 只，条件不成立。"""
    for kind in ("神使", "克隆", "异灵", "天觉契约"):
        engine = _engine(_lineup(["25"] * 4, contract_kind=kind))
        cond = {"team.same_god_element_gte": {"elements": ["25"], "value": 5}}
        assert matches(cond, _ctx(engine)) is False, kind


def test_same_god_element_does_not_over_count():
    """阈值仍按真实数量比较：数到 5 只时「≥6」不成立（防止无条件放行）。"""
    engine = _engine(_lineup(["25"] * 4))
    assert matches({"team.same_god_element_gte": {"elements": ["25"], "value": 6}},
                   _ctx(engine)) is False


# ---- team.god_element_kinds_gte ----

def test_god_element_kinds_counts_contract_unit():
    """主精灵 3 只神光 + 契约 1 只神幻 = 2 种神属性；不数契约时只有 1 种。"""
    units = _lineup(["25", "25", "25"], contract_element="28")
    engine = _engine(units)
    cond = {"team.god_element_kinds_gte": 2}
    assert matches(cond, _ctx(engine)) is True
    engine2 = _engine(_lineup(["25", "25", "25"], contract_kind="神使", contract_element="28"))
    assert matches(cond, _ctx(engine2)) is False


# ---- team.god_elements_each_and_max_lte（造化万象）----

def test_god_elements_each_and_max_lte_counts_contract_unit():
    """契约精灵进池后「相同神属性 ≤3」的口径同步生效（4 只神光 + 契约神光 → 超限）。"""
    each = {"elements": ["25", "28", "23", "27"], "max": 3}
    within = _engine([make_unit(0, 1, 0, element="25"), make_unit(0, 2, 1, element="28"),
                      make_unit(0, 3, 2, element="23"), make_unit(0, 4, 3, element="27"),
                      make_unit(0, 5, 4, element="25"), make_unit(1, 9, 0, element="25")])
    assert matches({"team.god_elements_each_and_max_lte": each}, _ctx(within)) is True
    over = _engine([make_unit(0, 1, 0, element="25"), make_unit(0, 2, 1, element="28"),
                    make_unit(0, 3, 2, element="23"), make_unit(0, 4, 3, element="27"),
                    make_unit(0, 5, 4, element="25"), make_unit(0, 6, 5, element="25"),
                    make_unit(0, 90, 8, element="25"), make_unit(1, 9, 0, element="25")])
    over.units["0:90"].spec["relation"] = {"kind": "契约", "owner": "0:1"}
    # 契约精灵进池后同神属性数到 4 只 > max=3 ⇒ 条件不成立（修复前会漏数、误判为成立）
    assert matches({"team.god_elements_each_and_max_lte": each}, _ctx(over)) is False


# ---- 敌方阵营口径（敌我同规则）----

def test_same_god_element_counts_contract_for_enemy_team():
    """谓词按 bindings 的阵营取 side，敌方阵容同样计契约精灵。"""
    units = [make_unit(0, 1, 0, element="24")]
    for n in range(4):
        units.append(make_unit(1, 10 + n, n, element="25"))
    contract = make_unit(1, 90, 8, element="25")
    contract["relation"] = {"kind": "契约", "owner": "1:10"}
    units.append(contract)
    engine = _engine(units)
    # ctx["team"] 是绑定阵营的绝对值：绑定在队 1 的插件读到的就是队 1 的阵容
    assert matches({"team.same_god_element_gte": {"elements": ["25"], "value": 5}},
                   _ctx(engine, team=1)) is True
    assert matches({"team.same_god_element_gte": {"elements": ["25"], "value": 5}},
                   _ctx(engine, team=0)) is False