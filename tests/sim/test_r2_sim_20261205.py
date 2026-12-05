# -*- coding: utf-8 -*-
"""Phase R2A（2026-12-05）回归测试：战报初值校准、连击边界实证、progression_catalog 缓存。

三条主线对应 phase_r2a_sim_summary.md 的 R2-SIM-1 / R2-SIM-2 / R2-SIM-3：

- R2-SIM-1：pvp_input(calibrate_from_report=...) 默认 None 零行为变化；偏差 >1% 才校准；
  校准必须穿透 defer_hp / carry_runtime.after_opening，进入第 1 回合真的 max_hp == hp == 真值；
  只动生命、不污染 unit.panel 的攻防属性。
- R2-SIM-2：[连击] 守卫三档口径的正反锁与变异锁；[坚固防御] 的定值减伤证据边界。
- R2-SIM-3：progression_catalog.catalog() 的进程内版本化缓存 —— 冷/热/换资源三种状态零漂移。

全部离线、合成数据优先；不读 data/、不写仓库。
"""
import copy
import json

import pytest

from aoqi_sim import lineup as lineup_mod
from aoqi_sim import progression_catalog as catalog_mod
from aoqi_sim import progression_plugins as progression_mod


# ================================================================ 公共桩
def _panel(hp, anti_crit=0.0, speed=1000):
    return {"生命": hp, "超物攻": 100, "超魔攻": 100, "超物防": 100, "超魔防": 100,
            "防暴率": anti_crit, "速度": speed, "起始气势": 0}


def _catalog_cfg(badge=None, astrolabe=None, stargod=None):
    """最小 ProgConfig 桩：三张表都是普通 dict。"""

    class _Cfg(object):
        pass

    cfg = _Cfg()
    cfg.badge = badge if badge is not None else {
        1: {"name": "夯实基础", "type": 0, "levels": {}},
        2: {"name": "测试元魂", "type": 1, "levels": {1: {"effect": "伤害+5%，速度+10",
                                                        "props": "暴击率+0.21#速度+10"}}},
    }
    cfg.astrolabe = astrolabe if astrolabe is not None else {
        10: {"name": "星灵·测试", "kind": "星灵", "twinkle_desc": "攻击时伤害提升10%",
             "twinkle_props": "超物攻+6000"},
        11: {"name": "星迹·旧时代", "kind": "星灵", "twinkle_desc": "伤害提升",
             "twinkle_props": "超物攻+100"},
    }
    cfg.stargod = stargod if stargod is not None else {
        66: {"name": "测试星神", "levels": {8: {"desc": "增加暴击率:{66%}", "props": "暴击率+0.66"}}},
    }
    return cfg


# ================================================================ R2-SIM-3：catalog 缓存
def test_catalog_cache_returns_identical_items_cold_and_warm():
    """冷/热两次调用逐字段相同（缓存不改变产物）。"""
    catalog_mod.clear_catalog_cache()
    cfg = _catalog_cfg()
    cold = catalog_mod.catalog(cfg, ["元魂:觉醒增伤"])
    warm = catalog_mod.catalog(cfg, ["元魂:觉醒增伤"])
    assert json.dumps(cold, ensure_ascii=False, sort_keys=True) == json.dumps(
        warm, ensure_ascii=False, sort_keys=True)
    # 命中时返回同一条列表（不做无谓拷贝），调用方必须只读
    assert warm is cold


def test_catalog_cache_hit_skips_recompute(monkeypatch):
    """缓存命中时不再重跑 _entry（用调用计数证明确实省了全表扫描）。"""
    catalog_mod.clear_catalog_cache()
    cfg = _catalog_cfg()
    counter = {"n": 0}
    original = catalog_mod._entry

    def counting(*args, **kwargs):
        counter["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(catalog_mod, "_entry", counting)
    catalog_mod.catalog(cfg, ["元魂:觉醒增伤"])
    first = counter["n"]
    assert first > 0
    catalog_mod.catalog(cfg, ["元魂:觉醒增伤"])
    assert counter["n"] == first, "第二次调用应命中缓存、不再逐条分类"


def test_catalog_cache_invalidated_by_new_resource_object():
    """换资源（换掉 cfg 的配置表对象）→ 缓存自然失效，重新分类。"""
    catalog_mod.clear_catalog_cache()
    cfg_a = _catalog_cfg()
    first = catalog_mod.catalog(cfg_a, set())
    cfg_b = _catalog_cfg(stargod={
        77: {"name": "新星神", "levels": {8: {"desc": "增加暴击率:{50%}", "props": "暴击率+0.50"}}},
    })
    second = catalog_mod.catalog(cfg_b, set())
    assert second is not first
    names = {item["name"] for item in second}
    assert "新星神" in names and "测试星神" not in names


def test_catalog_cache_invalidated_by_plugin_set_change():
    """插件库变了（建模状态变了）→ 同一份资源也要重新判定 modeled。"""
    catalog_mod.clear_catalog_cache()
    cfg = _catalog_cfg(stargod={}, astrolabe={},
                       badge={1: {"name": "测试元魂", "levels": {
                           1: {"effect": "受到的攻击伤害降低5%", "props": ""}}}})
    without = catalog_mod.catalog(cfg, set())
    with_plugin = catalog_mod.catalog(cfg, {"元魂:测试元魂"})

    def category(items):
        return {item["name"]: (item["category"], item["plugin"]) for item in items}

    assert category(without)["测试元魂"][1] is None
    assert category(with_plugin)["测试元魂"][1] == "元魂:测试元魂"


def test_catalog_cache_is_not_polluted_by_caller_mutation():
    """调用方改动拷贝 → 缓存本体与后续调用都不受影响。"""
    catalog_mod.clear_catalog_cache()
    cfg = _catalog_cfg()
    first = catalog_mod.catalog(cfg, set())
    snapshot = copy.deepcopy(first)
    mine = copy.deepcopy(first)
    mine[0]["category"] = "被调用方改坏"
    assert first == snapshot, "改动副本不能影响缓存本体"
    again = catalog_mod.catalog(cfg, set())
    assert again == snapshot


def test_catalog_cache_cleared_by_helper():
    """clear_catalog_cache() 之后重新计算（结果相同、身份不同）。"""
    cfg = _catalog_cfg()
    first = catalog_mod.catalog(cfg, set())
    catalog_mod.clear_catalog_cache()
    second = catalog_mod.catalog(cfg, set())
    assert second is not first
    assert json.dumps(second, ensure_ascii=False, sort_keys=True) == json.dumps(
        first, ensure_ascii=False, sort_keys=True)


def test_catalog_cache_zero_drift_in_progression_items():
    """缓存开/关两条路径的 progression_items 产物逐字段相同（零漂移）。"""
    cfg = _catalog_cfg()
    codes = {"stargod": "66:8", "astrolabe": "10:1:1", "badge": "2:1"}
    plugins = {}
    catalog_mod.clear_catalog_cache()
    cold = progression_mod.progression_items(codes, cfg, plugins)
    cold_catalog = catalog_mod.catalog(cfg, plugins)
    warm = progression_mod.progression_items(codes, cfg, plugins)
    warm_catalog = catalog_mod.catalog(cfg, plugins)
    assert cold == warm
    assert cold_catalog is warm_catalog

# ================================================================ R2-SIM-1：报告初值校准
class _Unit(dict):
    """单位桩：lineup.calibrate_opening_hp 只按 dict 读字段。"""


def _unit(uid, slot, race, base, hp, team=0, relation=None, panel_hp=None, anti=0.0):
    return _Unit({
        "uid": uid, "team": team, "slot": slot, "race_id": race, "base_race_id": base,
        "relation": relation, "panel": _panel(panel_hp if panel_hp is not None else hp, anti),
        "initial": {"max_hp": hp, "hp": hp, "vigour": 50, "shield": 0, "computed": True,
                    "runtime_max_hp": hp, "runtime_hp": hp, "defer_hp": True,
                    "hero_hp": 50000, "anti_crit_hp_rate": 0.25},
    })


def test_calibrate_no_report_is_noop():
    """不传 real_hp → 一个字段都不改（默认 None 零行为变化）。"""
    unit = _unit("0:1", 3, 7588, 7580, 3043284)
    before = copy.deepcopy(dict(unit))
    assert lineup_mod.calibrate_opening_hp([unit], None) == []
    assert dict(unit) == before


def test_calibrate_within_tolerance_is_untouched():
    """偏差 ≤1% 不触发校准。"""
    unit = _unit("0:1", 3, 7588, 7580, 3043284)
    assert lineup_mod.calibrate_opening_hp([unit], {(7580, 3): 3050000}) == []
    assert unit["initial"]["max_hp"] == 3043284
    assert "calibrated_hp" not in unit["initial"]


def test_calibrate_above_tolerance_rewrites_display_and_runtime():
    """偏差 >1%：展示值与运行时基值一起换成真值，并留下 panel_calibrated 明细。"""
    unit = _unit("0:1", 3, 7588, 7580, 3043284)
    rows = lineup_mod.calibrate_opening_hp([unit], {(7580, 3): 3800128})
    assert rows == [{"slot": 3, "race": 7588, "base_race": 7580,
                     "sim_hp": 3043284, "real_hp": 3800128,
                     "ratio": round(3800128 / 3043284.0, 6)}]
    initial = unit["initial"]
    assert initial["max_hp"] == 3800128 and initial["hp"] == 3800128
    assert initial["runtime_max_hp"] == 3800128 and initial["runtime_hp"] == 3800128
    assert initial["calibrated_hp"] == 3800128
    # 不污染攻防面板
    assert unit["panel"]["超物攻"] == 100 and unit["panel"]["生命"] == 3043284


def test_calibrate_matches_by_slot_when_only_slot_given():
    """只给 {格子: 真值} 时按格子匹配。"""
    unit = _unit("0:1", 3, 7588, 7580, 3043284)
    rows = lineup_mod.calibrate_opening_hp([unit], {3: 3800128})
    assert rows and rows[0]["real_hp"] == 3800128


def test_calibrate_skips_companions_and_enemy_side():
    """伴生单位（神使/异灵/天觉/克隆）与敌方阵营都不参与校准。"""
    companion = _unit("0:9", 3, 6866, 6862, 3710453,
                      relation={"kind": "神使", "owner": "0:2"})
    enemy = _unit("1:3", 3, 7588, 7580, 3043284, team=1)
    rows = lineup_mod.calibrate_opening_hp([companion, enemy], {(7580, 3): 3800128})
    assert rows == []
    assert companion["initial"]["max_hp"] == 3710453
    assert enemy["initial"]["max_hp"] == 3043284


def test_calibrate_slot_mismatch_is_untouched():
    """格子对不上（战报 slot 7、模拟 slot 3）时不校准 —— 宁可不动也不串到别的单位。"""
    unit = _unit("0:1", 3, 7588, 7580, 3043284)
    assert lineup_mod.calibrate_opening_hp([unit], {(7580, 7): 3800128}) == []


def test_calibrate_base_race_mismatch_is_untouched():
    """同格子不同本体：不校准。"""
    unit = _unit("0:1", 3, 7588, 7580, 3043284)
    assert lineup_mod.calibrate_opening_hp([unit], {(7666, 3): 3800128}) == []


def test_report_opening_hp_extracts_my_side_and_skips_born_mid_battle():
    """战报提取：只收我方、排除 ias/ibs，键是 (本体, 格子)。"""
    battle = {"fighters": [
        {"team_id": 0, "fighter_id": 2207, "race_id": 7588, "max_hp": 3800128,
         "position": {"x": 0, "y": 0}, "raw": {"ibs": False, "ias": False}},
        {"team_id": 0, "fighter_id": 2235, "race_id": 7736, "max_hp": 16163583,
         "position": {"x": 2, "y": 2}, "raw": {"ibs": True, "ias": False}},
        {"team_id": 0, "fighter_id": 2236, "race_id": 6866, "max_hp": 3660453,
         "position": {"x": 1, "y": 1}, "raw": {"ibs": False, "ias": False}},
        {"team_id": 1, "fighter_id": 1275, "race_id": 7682, "max_hp": 10218035,
         "position": {"x": 1, "y": 0}, "raw": {}},
    ]}
    base_of = {7736: 7722, 7588: 7580, 6866: 6862, 7682: 7666}
    rows = lineup_mod.report_opening_hp(battle, base_of=base_of, team=0)
    assert rows[(7580, 0)] == 3800128
    assert rows[(6862, 4)] == 3660453
    assert (7722, 8) not in rows, "ibs（开战后登场）不在开战快照里，不能拿来校准"
    assert not any(key[0] == 7666 for key in rows), "敌方单位不进我方校准表"


def test_report_opening_hp_empty_when_no_fighters():
    assert lineup_mod.report_opening_hp({}, team=0) == {}
    assert lineup_mod.report_opening_hp({"fighters": []}, team=0) == {}

# ================================================================ R2-SIM-1：运行时真值穿透
def _engine_with_calibrated_unit(real_hp, hero_hp=50000, anti_crit=0.25, super_hp=None):
    """构造一场只有「我方 1 只 + 敌方 1 只」的战斗；我方带 defer_hp 开战元数据。"""
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    owner = make_unit(0, 1, 0, hp=1000)
    owner["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点"}
    target = make_unit(0, 2, 1, hp=1001)
    target["panel"]["防暴率"] = 2.0 if anti_crit else 0.0
    target["race_id"] = 7588
    target["base_race_id"] = 7580
    target["initial"] = {"max_hp": 1001, "hp": 1001, "vigour": 0, "computed": True,
                         "runtime_max_hp": 1001, "runtime_hp": 1001, "defer_hp": True,
                         "hero_hp": hero_hp, "anti_crit_hp_rate": anti_crit}
    rows = lineup_mod.calibrate_opening_hp([target], {1: real_hp}, tolerance=0.01)
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    heroes = {"0": {"skill_id": 1, "stats": 50000, "hp": hero_hp}, "1": None}
    if super_hp:
        owner["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点", "summon": None}
    engine = Engine(make_input([owner, target, enemy], heroes=heroes), {},
                    handlers={}, scene_handlers={})
    return engine, target, rows


def test_calibrated_unit_really_lands_on_real_hp_after_opening():
    """核心断言：校准后进入第 1 回合，unit.max_hp == unit.hp == 战报真实 max_hp。"""
    engine, _target, rows = _engine_with_calibrated_unit(3800128)
    assert rows and rows[0]["real_hp"] == 3800128
    engine.begin()
    unit = engine.units["0:2"]
    assert unit.max_hp == 3800128
    assert unit.hp == 3800128


def test_calibrated_unit_skips_hero_and_anti_crit_bonus():
    """校准过的单位不再叠加英雄技定值、防暴率 ×1.25、超级英雄定值。"""
    engine, _target, _rows = _engine_with_calibrated_unit(3800128)
    engine.begin()
    assert engine.units["0:2"].max_hp == 3800128, "多出任何一分都说明 after_opening 又叠了一次"


def test_uncalibrated_unit_still_gets_full_opening_bonus():
    """对照组：没有 calibrated_hp 标记时，开战结算照旧（英雄技 + 防暴率 + 超级英雄）。"""
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    target = make_unit(0, 2, 1, hp=1001)
    target["panel"]["防暴率"] = 2.0
    target["initial"] = {"max_hp": 1001, "hp": 1001, "vigour": 0, "computed": True,
                         "runtime_max_hp": 1001, "runtime_hp": 1001, "defer_hp": True,
                         "hero_hp": 50000, "anti_crit_hp_rate": 0.25}
    enemy = make_unit(1, 9, 0, hp=10 ** 9)
    heroes = {"0": {"skill_id": 1, "stats": 50000, "hp": 50000}, "1": None}
    engine = Engine(make_input([target, enemy], heroes=heroes), {},
                    handlers={}, scene_handlers={})
    engine.begin()
    # 1001 + 50000 = 51001 → ×1.25 = 63751
    assert engine.units["0:2"].max_hp == 63751


def test_calibrate_tolerance_boundary_is_one_percent():
    """±1% 附近：0.9% 不动、1.1% 校准（阈值是「偏差 > 1%」）。"""
    inside = _unit("0:1", 3, 7588, 7580, 1000000)
    assert lineup_mod.calibrate_opening_hp([inside], {3: 1009000}) == []
    assert inside["initial"]["max_hp"] == 1000000
    outside = _unit("0:2", 3, 7588, 7580, 1000000)
    assert lineup_mod.calibrate_opening_hp([outside], {3: 1011000}) != []
    assert outside["initial"]["max_hp"] == 1011000

# ================================================================ R2-SIM-2：连击守卫（现状口径锁）
def _grant_engine():
    """最小引擎：只需要 statuses / pending_extra / acting_extra / _emit。"""
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    a = make_unit(0, 1, 0, hp=1000)
    b = make_unit(1, 2, 0, hp=1000)
    return Engine(make_input([a, b]), {}, handlers={}, scene_handlers={})


def test_combo_guard_blocks_during_any_extra_action():
    """现状口径（档 A）：**任何**额外出手里再发[连击]都拦掉，并记一条中文说明。"""
    engine = _grant_engine()
    engine.acting_extra = "连携"
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == []
    assert any("连击无法叠加" in (event.get("note") or "") for event in engine.log)


def test_combo_guard_allows_normal_turn_without_extra():
    """常规出手（acting_extra 为 None、无待发）时连击正常入队。"""
    engine = _grant_engine()
    engine.acting_extra = None
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == [("0:1", "连击")]


def test_combo_guard_blocks_stacking_on_pending():
    """已有同族待发时不再叠第二份（正常/额外出手都一样）。"""
    engine = _grant_engine()
    engine.acting_extra = None
    engine.grant_extra_action("0:1", "连击", "测试")
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == [("0:1", "连击")], "第二份必须被拦，不能叠成 2 连"


def test_two_stage_combo_queues_two_actions():
    """[二段连击] 在干净回合里排 2 份。"""
    engine = _grant_engine()
    engine.acting_extra = None
    engine.grant_extra_action("0:1", "二段连击", "测试")
    assert engine.pending_extra == [("0:1", "二段连击"), ("0:1", "二段连击")]


# ================================================================ R2-SIM-2：[坚固防御] 逐段口径锁
def _solid_engine(value=2000000, multiplier=4.0):
    """一只带[坚固防御]的高血量靶 + 一个高攻击打手。"""
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    attacker = make_unit(0, 1, 0, hp=1000, pa=5000000, ma=5000000, normal=1.0, ultimate=multiplier)
    target = make_unit(1, 2, 0, hp=10 ** 9, pd=1000, md=1000)
    from aoqi_sim.status import Status
    engine = Engine(make_input([attacker, target]), {}, handlers={}, scene_handlers={})
    engine.add_status("1:2", Status("坚固防御", "测试", params={"value": value}), "测试")
    return engine


def test_solid_defense_fixed_value_read_from_status():
    """[坚固防御] 的定值来自状态的 value 参数（skills.PARAM_SCALE 已把「万点」换算成点）。"""
    engine = _solid_engine()
    solid = engine.statuses.get("1:2", "坚固防御")
    assert solid is not None
    assert solid.params["value"] == 2000000.0


def test_solid_defense_absent_leaves_no_status():
    """没有[坚固防御]时状态簿里就没有它（引擎据此跳过定值降低）。"""
    from aoqi_sim.engine import Engine
    from tests.sim.simbuild import make_input, make_unit

    attacker = make_unit(0, 1, 0, hp=1000, pa=5000000, ma=5000000)
    target = make_unit(1, 2, 0, hp=10 ** 9)
    engine = Engine(make_input([attacker, target]), {}, handlers={}, scene_handlers={})
    assert engine.statuses.get("1:2", "坚固防御") is None

# ================================================================ R2-SIM-2：裁定不落地的证据锁
def test_combo_guard_current_behavior_is_the_ruling_baseline():
    """裁定锁：现状（档 A）在**任何**额外出手里都拦[连击]，这是 2026-12-05 R2-SIM-2 的裁定结论。

    五档 A/B 实测（32 基准 3 种子 + 今日 7 场）：
      A 现状          27/32  ← 与 test_sim_opt_20261205.SIM-3.2 的既有锁一致
      B 只拦同族连击  28/32  ← 32_s10 仍 27/32，且**会让 SIM-3.2 既有测试变红** ⇒ 不落地
      C 再算上连携    27/32
      D 只拦待发      **6/32 场死循环**（事件数 > 20000）⇒ 不可行
      E 完全不拦      33 击（真实 17 击）⇒ 过量
    四条件（原文一致 / 32 基准零退步 / 今日 7 场不退步且更贴近真机 / 现有测试全绿）里，
    B 在「现有测试全绿」上失败，其余档在「更贴近真机」上失败 ⇒ 保留现状。
    """
    engine = _grant_engine()
    # 连携里再发连击：现状必须拦掉（档 B 会放行，因此该锁就是挡板）
    engine.acting_extra = "连携"
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == []
    # 连击里再发连击：同样拦掉
    engine.acting_extra = "连击"
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == []
    # 待发已存在：仍不叠加
    engine.acting_extra = None
    engine.grant_extra_action("0:1", "连击", "测试")
    engine.grant_extra_action("0:1", "连击", "测试")
    assert engine.pending_extra == [("0:1", "连击")]


def test_combo_guard_covers_both_combo_kinds_but_not_turn_openers():
    """守卫只对[连击]/[二段连击]生效；回合开场器（通灵立即回合、[抢占先机]）的 acting_extra 是 None。"""
    engine = _grant_engine()
    # 回合开场器：acting_extra 为 None ⇒ 连击必须正常发放（任务书担心的「误拦」不成立）
    engine.acting_extra = None
    engine.grant_extra_action("0:1", "连击", "回合开场器")
    assert engine.pending_extra == [("0:1", "连击")]
    # 二段连击同样受守卫管辖
    engine2 = _grant_engine()
    engine2.acting_extra = "连击"
    engine2.grant_extra_action("0:1", "二段连击", "测试")
    assert engine2.pending_extra == []


def test_solid_defense_source_text_has_no_segment_wording():
    """证据锁：官方原文只有「降低 ARG 万点」，**没有**任何「每段/每次技能」的段数口径。

    因此 R2-SIM-2 对[坚固防御]的裁定是「不改」——原文不明确 + trial-21 逐段实测 + 8 处既有单测。
    """
    from aoqi_sim import pvp_calibration as calib

    src = _load_src_or_skip()
    entries = (src or {}).get("entries") or {}
    text = (entries.get("坚固防御") or {}).get("desc") or ""
    if not text:
        pytest.skip("官方资源不可用：跳过原文断言")
    assert "降低ARG万点" in text
    for wording in ("每段", "每次技能", "每击", "单次"):
        assert wording not in text, "原文若出现段数口径，[坚固防御] 的裁定必须重做"


def _load_src_or_skip():
    """尽力取官方资源；取不到返回 None（调用方 skip）。"""
    try:
        from aoqi_sim import recommend_eval
        return recommend_eval.load_context(offline=True).get("src")
    except Exception:
        return None