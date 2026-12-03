# -*- coding: utf-8 -*-
"""2026-12-03 阶段三 · 模拟器侧优化（离线滞后防御 + 机制修复）的专项测试。

覆盖任务规格 §1.2 的四项防御与保留的机制修复；全部为**新增**文件，不改动 Wave 11A 的测试。
每条正向断言都配一条反向变异（把实现改回旧行为 → 断言必须变红）的思路说明。
"""
import os

import pytest

from aoqi_client import formation_code as fc
from aoqi_sim import inputs as inputs_mod
from aoqi_sim import lineup as lineup_mod


# ---------------------------------------------------------------- pets_by_base

def test_pets_by_base_falls_back_to_base_race_id():
    """图鉴缺皮肤时按背包的 base_race_id 归组（2026-12-03 离线滞后防御）。

    反向变异：把 `base = info[rid]["base"] if rid in info else p.get("base_race_id")`
    改回旧写法 `else rid`，本测试会拿到 {7721: [...]} 而不是 {7532: [...]}，立即变红。
    """
    pets = [{"race_id": 7721, "base_race_id": 7532, "name": "道隐无名·极"}]
    assert fc.pets_by_base(pets, {}) == {7532: pets}


def test_pets_by_base_prefers_dictionary_when_present():
    """图鉴里有该编号时仍以图鉴的 base 为准（不被 base_race_id 覆盖）。"""
    pets = [{"race_id": 7721, "base_race_id": 9999, "name": "x"}]
    assert fc.pets_by_base(pets, {7721: {"base": 7532}}) == {7532: pets}


def test_pets_by_base_without_base_race_id_uses_own_race():
    """既不在图鉴、又没有 base_race_id 时退回自身编号（旧行为不变）。"""
    pets = [{"race_id": 7721, "name": "x"}]
    assert fc.pets_by_base(pets, {}) == {7721: pets}


# ---------------------------------------------------------------- 图鉴缺皮肤兜底

def test_dictionary_pet_with_base_returns_base_when_skin_missing():
    src = {"dictionary": {"7532": {"attributes": 27, "orgName": "万始归终·极"}}}
    pet, fallback = inputs_mod._dictionary_pet_with_base(src, 7721, 7532)
    assert pet == {"attributes": 27, "orgName": "万始归终·极"}
    assert fallback == 7721


def test_dictionary_pet_with_base_prefers_exact_match():
    src = {"dictionary": {"7721": {"attributes": 27}, "7532": {"attributes": 26}}}
    pet, fallback = inputs_mod._dictionary_pet_with_base(src, 7721, 7532)
    assert pet == {"attributes": 27}
    assert fallback is None          # 没走兜底 → 不该报 warning


def test_dictionary_pet_with_base_returns_none_when_both_missing():
    pet, fallback = inputs_mod._dictionary_pet_with_base({"dictionary": {}}, 7721, 7532)
    assert pet is None and fallback is None


def test_dictionary_element_with_base_reports_fallback():
    src = {"dictionary": {"7532": {"attributes": 27}}}
    element, fallback = inputs_mod._dictionary_element_with_base(src, 7721, 7532)
    assert element == 27 and fallback == 7721


def test_dictionary_element_with_base_no_fallback_when_exact():
    src = {"dictionary": {"7721": {"attributes": 22}}}
    element, fallback = inputs_mod._dictionary_element_with_base(src, 7721, 7532)
    assert element == 22 and fallback is None


def test_roster_unit_reports_missing_skin_warning():
    """背包精灵的皮肤不在图鉴里时，`_roster_unit` 必须写中文 warning 且**不丢单位**。

    反向变异：去掉 `_dictionary_element_with_base` 调用、改回 `_dictionary_element`，
    本测试拿不到 warning，立即变红。
    """
    src = {"dictionary": {"7532": {"attributes": 27}}, "cfg": {}}
    pet = {"instance_id": 2188, "race_id": 7721, "base_race_id": 7532, "raw": {},
           "生命": 100, "超物攻": 10, "超物防": 5, "超魔攻": 10, "超魔防": 5,
           "速度": 100, "命中率": 1.0, "闪避率": 0.0, "暴击率": 0.0, "格挡率": 0.0}
    warnings = []
    unit = inputs_mod._roster_unit(src, pet, 0, warnings)
    assert unit["race_id"] == 7721                       # 单位仍在
    assert unit["element"] == 27                          # 属性按本体兜底
    assert any("离线图鉴缺少皮肤" in text and "7721" in text and "7532" in text
               for text in warnings)


# ---------------------------------------------------------------- addpi 非静默

def _opponent(cf):
    return {"uid": 1, "name": "x", "cf": cf, "records": {}}


def test_addpi_invalid_warns_instead_of_silent_zero():
    """addpi 非 0–9 整数时仍退化为 0，但必须写一条 warning（2026-12-03）。

    反向变异：删掉 `if addpi is not None and not (...)` 那段，本测试拿不到 warning。
    """
    cf = {"ps": "0#0#0#0#0#0#0#0#0", "addpi": "x"}
    _f, _u, _p, extra, warnings = lineup_mod.lineup_from_opponent(_opponent(cf), _opponent(cf))
    assert extra["affix"] == 0
    assert any("addpi" in text and "已按 0 处理" in text for text in warnings)


def test_addpi_valid_does_not_warn():
    cf = {"ps": "0#0#0#0#0#0#0#0#0", "addpi": 6}
    _f, _u, _p, extra, warnings = lineup_mod.lineup_from_opponent(_opponent(cf), _opponent(cf))
    assert extra["affix"] == 6
    assert not [text for text in warnings if "addpi" in text]


def test_addpi_absent_does_not_warn():
    cf = {"ps": "0#0#0#0#0#0#0#0#0"}
    _f, _u, _p, extra, warnings = lineup_mod.lineup_from_opponent(_opponent(cf), _opponent(cf))
    assert extra["affix"] == 0
    assert not [text for text in warnings if "addpi" in text]


# ---------------------------------------------------------------- 离线滞后预警

def test_cache_lag_warnings_names_missing_races():
    """离线且背包里有图鉴查不到的编号 → 生成中文滞后提示（点名编号 + 建议动作）。"""
    from aoqi_sim import recommend_eval as ev
    src = {"dictionary": {"7532": {}}}
    roster = {"pets": [{"race_id": 7721, "base_race_id": 7532, "name": "道隐无名·极"},
                       {"race_id": 7532, "name": "万始归终·极"}]}
    texts = ev._cache_lag_warnings(src, roster, offline=True)
    assert len(texts) == 1
    assert "7721" in texts[0] and "刷新本地 start.xml 缓存" in texts[0]
    assert "7532" not in texts[0].split("（")[0]     # 图鉴里有的编号不该被点名


def test_cache_lag_warnings_empty_when_online():
    """联网加载时不报滞后（offline=False）。"""
    from aoqi_sim import recommend_eval as ev
    texts = ev._cache_lag_warnings({"dictionary": {}},
                                   {"pets": [{"race_id": 7721}]}, offline=False)
    assert texts == []


def test_cache_lag_warnings_empty_when_dictionary_complete():
    from aoqi_sim import recommend_eval as ev
    texts = ev._cache_lag_warnings({"dictionary": {"7721": {}}},
                                   {"pets": [{"race_id": 7721}]}, offline=True)
    assert texts == []

# ---------------------------------------------------------------- A-2 毁灭伤害计入

def _engine_with_two_units():
    """造一个最小引擎：team0 一个受击方、team1 一个攻击方。"""
    from aoqi_sim.engine import Engine
    units = [
        {"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 7355, "slot": 0, "name": "受击方",
         "panel": {"生命": 1000000, "超物攻": 5000, "超魔攻": 5000, "超物防": 100,
                   "超魔防": 100, "速度": 100},
         "skills": {"normal": {"id": None, "multiplier": None, "count": 1, "clauses": []},
                    "ultimate": {"id": None, "multiplier": None, "count": 1, "clauses": []}},
         "relation": None, "plugins": [], "tags": [], "initial": None},
        {"uid": "1:1", "team": 1, "fighter_id": 1, "race_id": 7360, "slot": 0, "name": "攻击方",
         "panel": {"生命": 1000000, "超物攻": 5000, "超魔攻": 5000, "超物防": 100,
                   "超魔防": 100, "速度": 100},
         "skills": {"normal": {"id": None, "multiplier": None, "count": 1, "clauses": []},
                    "ultimate": {"id": None, "multiplier": None, "count": 1, "clauses": []}},
         "relation": None, "plugins": [], "tags": [], "initial": None},
    ]
    inp = {"version": 1, "schema_version": 1, "units": units,
           "scene": {"challenger": 1, "max_rounds": 5, "seed": 0}}
    return Engine(inp, {})


def test_destroy_records_points_for_plugin():
    """`engine.destroy` 必须把本次毁灭按受击方双攻折算成百分数记进 destroy_points。

    反向变异：删掉 `self._note_destroy_points(t, value)` 调用，本测试 fields 全空 → 变红。
    """
    engine = _engine_with_two_units()
    engine.destroy("1:1", "0:1", 50000, "test")      # 50,000 / 5,000（双攻最大）= 1000%
    row = engine.destroy_points.get("0:1")
    assert row is not None
    assert row["hits"] == 1
    assert row["total_pct"] == pytest.approx(1000.0)


def test_destroy_points_accumulate_across_hits():
    engine = _engine_with_two_units()
    engine.destroy("1:1", "0:1", 50000, "t")
    engine.destroy("1:1", "0:1", 25000, "t")
    row = engine.destroy_points["0:1"]
    assert row["hits"] == 2
    assert row["total_pct"] == pytest.approx(1500.0)


def test_destroy_points_per_target_are_isolated():
    """不同受击方的累计互不干扰。"""
    engine = _engine_with_two_units()
    engine.destroy("1:1", "0:1", 50000, "t")
    assert "1:1" not in engine.destroy_points


def test_hero_307616_plugin_uses_value_from_destroy():
    """307616 的「大回合内累计受到倍率」必须显式声明计入毁灭伤害（官方原文要求）。"""
    import json
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "plugins", "hero", "307616-碧穹王誓.json")
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    trigger = data["triggers"][0]
    assert trigger["when"] == "受击后"
    assert trigger["do"][0].get("value_from_destroy") is True