# -*- coding: utf-8 -*-
"""B4（灵盾基数：开战固定生命加成）、B5（格挡判定对账）、B6（通灵之魂/触发）与 B7（身份变化）回归。

B4：战报 max_hp = 基础生命值上限 + **己阵**英雄技「属性效果…生命值提升 N 点」+ **己阵**超级英雄技
（7580/7588 的 `almighty["hero"]`「基础效果：己阵精灵增加生命 N 点」）。两类加成各算一次、且只算己方；
技能文字里的「基础生命值上限」（灵盾、复生、回血按它算）不含这部分，所以没有面板的单位要用
「开战快照 max_hp − 己阵两项加成」反推。真机铁证（11-25-13-22）：
  每队 = 英雄技 50,000 + 7588 超级英雄技 50,000 = 100,000；
  1:2255 灵盾 2,206,015 = 65% × 3,393,870、1,018,161 = 30% × 3,393,870（战报上限 3,493,870）；
  1:2288 龙化复活 2,913,044 = 3,013,044 − 100,000；队 0 五个有背包面板的单位逐个 +100,000。
  反证：new-10-05-nmn-vs-sbn 双方 14 只单位 `almighty` 全为空 ⇒ 实际只 +50,000。

B5：格挡之力 = 格挡率 × 600（官方 LingChuSkillSulingConfig 属性说明）。目标没有面板时格挡率未知，
付不起/付得起无法判断，按「输入缺口」跳过，不记成机制差异（与闪避的「攻击方缺少面板」同口径）。

全部用合成数据，不读 capture/ output/ cache/。
"""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.engine import Engine                                       # noqa: E402
from aoqi_sim.replay import replay                                       # noqa: E402
from tests.sim.simbuild import make_input, make_unit                     # noqa: E402
from tests.sim.test_replay import battle, by_key, rec                    # noqa: E402


# ================================================================ 公共构造
def _panel_less(team, fid, slot=0, max_hp=3493870, hp=None, **extra):
    """没有面板、只有战报开战快照的单位（敌方 / 天觉召唤兽的常见形态）。"""
    unit = make_unit(team, fid, slot, **extra)
    unit["panel"] = {}
    unit["initial"] = {"max_hp": max_hp, "hp": max_hp if hp is None else hp, "vigour": 50}
    return unit


def _hero(hp=50000):
    """英雄技「属性效果」摘要：四项超属性 + 生命定值各 50000（官方 307605 / 307616 原文）。"""
    return {"skill_id": 307605, "stats": hp, "hp": hp, "damage_up": 0.25,
            "damage_taken_down": 0.2, "parsed": True}


def _super_hero(team, fid, slot, points=50000, **extra):
    """带超级英雄技的 7580/7588（官方 `AlmightyConfigXML`：基础效果「己阵精灵增加生命 N 点」）。"""
    unit = make_unit(team, fid, slot, **extra)
    unit["almighty"] = {"race": 7580, "form": 7589, "psychic": None, "summon": None,
                        "hero": "基础效果：己阵精灵增加生命%d点" % points}
    return unit


def _engine(units, heroes=None, **scene):
    eng = Engine(make_input(units, heroes=heroes, **scene), {}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


# ================================================================ B4：基数口径（按阵营）
def test_opening_hp_bonus_is_per_team_hero_skill():
    """只有己阵英雄技 ⇒ 该阵营 +50,000；敌阵英雄技不掺进来。"""
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": _hero(), "1": None})
    assert eng.opening_hp_bonus(0) == 50000
    assert eng.opening_hp_bonus(1) == 0
    one_side = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": None, "1": _hero()})
    assert one_side.opening_hp_bonus(0) == 0
    assert one_side.opening_hp_bonus(1) == 50000
    none = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    assert none.opening_hp_bonus(0) == 0 and none.opening_hp_bonus(1) == 0


def test_opening_hp_bonus_adds_own_super_hero_skill():
    """己阵英雄技 50,000 + 己阵超级英雄技 50,000 ⇒ 100,000（11-25-13-22 / f21-e13 的真实构成）。"""
    eng = _engine([make_unit(0, 1, 0), _super_hero(0, 9, 2),
                   make_unit(1, 2, 0)], heroes={"0": _hero(), "1": _hero()})
    assert eng.opening_hp_bonus(0) == 100000
    assert eng.opening_hp_bonus(1) == 50000          # 队 1 没有超级英雄技


def test_opening_hp_bonus_ignores_enemy_hero_and_super_hero():
    """敌阵的英雄技与超级英雄技都不影响己方基础生命反推（旧实现把两队英雄技相加，正这条反例）。"""
    target = _panel_less(0, 1, max_hp=3000000)
    eng = _engine([target, make_unit(0, 3, 1),
                   make_unit(1, 2, 0), _super_hero(1, 9, 2)], heroes={"0": _hero(), "1": _hero()})
    # 己阵只有英雄技 50,000：3,000,000 − 50,000（不是 − 150,000 / − 200,000）
    assert eng.opening_hp_bonus(0) == 50000
    assert eng.opening_hp_bonus(1) == 100000
    assert eng.known_base_hp("0:1") == 2950000


def test_opening_hp_bonus_broken_values_fall_back_to_zero():
    """坏输入不抛异常：英雄技 hp 坏值 / 负值按 0 计，超级英雄技原文读不出也不计。"""
    broken = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": _hero(), "1": _hero()})
    broken.input["heroes"]["0"]["hp"] = "坏值"
    broken.input["heroes"]["1"]["hp"] = -5
    broken._opening_hp_bonus = None
    assert broken.opening_hp_bonus(0) == 0 and broken.opening_hp_bonus(1) == 0
    bad_almighty = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": _hero(), "1": None})
    bad_almighty.units["0:1"].spec["almighty"] = {"hero": "读不出来的原文"}
    bad_almighty._opening_hp_bonus = None
    assert bad_almighty.opening_hp_bonus(0) == 50000


def test_known_base_hp_prefers_panel_over_derivation():
    """有面板时仍按面板生命（不得被反推值覆盖）。"""
    eng = _engine([make_unit(0, 1, 0, hp=1000), make_unit(1, 2, 0)],
                  heroes={"0": _hero(), "1": _hero()})
    assert eng.known_base_hp("0:1") == 1000
    assert eng.known_base_hp("1:2") == 1000


def test_known_base_hp_prefers_explicit_base_hp_over_derivation():
    """手填 base_hp 优先于反推（敌方面板可由装配层直接写基础生命上限）。"""
    target = _panel_less(1, 2255, base_hp=2000000)
    eng = _engine([make_unit(0, 1, 0), target], heroes={"0": _hero(), "1": _hero()})
    assert eng.known_base_hp("1:2255") == 2000000


def test_known_base_hp_derives_base_from_snapshot_minus_own_two_skills():
    """无面板：3,493,870 − (英雄技 50,000 + 超级英雄技 50,000) = 3,393,870（11-25-13-22 的 1:2255）。"""
    eng = _engine([make_unit(0, 1, 0), _panel_less(1, 2255), _super_hero(1, 9, 2)],
                  heroes={"0": _hero(), "1": _hero()})
    base = eng.known_base_hp("1:2255")
    assert base == 3393870
    assert eng.base_hp("1:2255") == 3393870
    # 两条独立的真机算式都指向同一个基数：灵盾 65% / 30% 与龙化「100% 基础生命」复活
    assert math.floor(base * 0.65) == 2206015
    assert math.floor(base * 0.30) == 1018161
    # 7588 龙化「恢复自身 100% 基础生命」：3,013,044 − 100,000 = 2,913,044（record 47/49 的复活血量）
    revive_eng = _engine([make_unit(0, 1, 0), _panel_less(1, 2288, max_hp=3013044), _super_hero(1, 9, 1)],
                         heroes={"0": _hero(), "1": _hero()})
    assert revive_eng.known_base_hp('1:2288') == 2913044
    assert 3013044 - 100000 == 2913044


def test_known_base_hp_without_hero_flat_keeps_old_fallback():
    """读不到开战固定生命加成时退回旧口径：base_hp() 用开战上限，known_base_hp() 返回 None。"""
    eng = _engine([make_unit(0, 1, 0), _panel_less(1, 2255)], heroes={"0": None, "1": None})
    assert eng.known_base_hp("1:2255") is None
    assert eng.base_hp("1:2255") == 3493870


def test_known_base_hp_ignores_computed_initial():
    """计算预览（initial.computed）不是战报快照，不参与反推。"""
    target = _panel_less(1, 2255)
    target["initial"]["computed"] = True
    eng = _engine([make_unit(0, 1, 0), target], heroes={"0": _hero(), "1": _hero()})
    assert eng.known_base_hp("1:2255") is None


def test_known_base_hp_refuses_non_positive_derivation():
    """开战上限比固定生命加成还小时不反推（避免负基数）。"""
    eng = _engine([make_unit(0, 1, 0), _panel_less(1, 2255, max_hp=40000)],
                  heroes={"0": _hero(), "1": _hero()})
    assert eng.known_base_hp("1:2255") is None


def test_derived_base_is_cached_and_stable_across_calls():
    """反推只做一次、按阵营缓存加成；同一单位多次读取返回同一数值（灵盾/复生/回血共用）。"""
    eng = _engine([make_unit(0, 1, 0), _panel_less(1, 2255), _super_hero(1, 9, 2)],
                  heroes={"0": _hero(), "1": _hero()})
    first = eng.known_base_hp("1:2255")
    assert eng.known_base_hp("1:2255") == first
    assert eng._derived_base_hp == {"1:2255": 3393870}
    assert eng._opening_hp_bonus == {1: 100000}


def test_shield_from_base_hp_rate_uses_derived_base():
    """「获得自身 65% 基础生命值上限的灵盾值」按反推基数结算（等价真机 2,206,015）。"""
    eng = _engine([make_unit(0, 1, 0), _panel_less(1, 2255), _super_hero(1, 9, 2)],
                  heroes={"0": _hero(), "1": _hero()})
    engine_reported = 2206015
    assert math.floor(eng.base_hp("1:2255") * 0.65) == engine_reported
    eng.add_shield("1:2255", engine_reported, "测试：65% 基础生命值上限")
    assert eng.units["1:2255"].shield == engine_reported



# ================================================================ B5：格挡判定口径
def _block_battle(block=True, multiplier=2.0):
    """一条只有出手者的合成战报：0:1 打 1:2，战报判定 block。"""
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=1000000, initial={"max_hp": 1000000,
                                                                       "hp": 1000000, "vigour": 0})]
    units[0]["skill_book"] = {"106551": {"id": 106551, "multiplier": multiplier, "kind_hint": "normal"}}
    record = rec(1, (0, 1), 106551, [((1, 2), 500, 999500)], turn=1)
    record["targets"][0]["block"] = block
    return units, battle([record])


def test_block_check_skipped_when_target_panel_missing():
    """目标没有面板 ⇒ 格挡率未知 ⇒ 格挡之力无从判断，计入「跳过」而不是差异。"""
    units, log = _block_battle(block=True)
    units[1]["panel"] = {}
    result = replay(make_input(units), log, {})
    check = by_key(result)["block_power"]
    assert check["checked"] == 0
    assert check["skipped"].get("目标缺少格挡率面板") == 1
    assert check["differences"] == []


def test_block_check_still_counts_when_panel_present():
    """有面板时照旧对账：格挡率 0.9 ⇒ 540 点，够 200% 的 200 点 ⇒ 预测格挡。"""
    units, log = _block_battle(block=True)
    units[1]["panel"]["格挡率"] = 0.9
    result = replay(make_input(units), log, {})
    check = by_key(result)["block_power"]
    assert (check["matched"], check["checked"]) == (1, 1)
    assert "目标缺少格挡率面板" not in (check["skipped"] or {})


def test_block_check_reports_mismatch_when_power_too_low():
    """有面板但格挡之力不足时仍如实记差异（口径修正不得吞掉真差异）。"""
    units, log = _block_battle(block=True, multiplier=6.0)
    units[1]["panel"]["格挡率"] = 0.1            # 60 点 < 600 点
    result = replay(make_input(units), log, {})
    check = by_key(result)["block_power"]
    assert (check["matched"], check["checked"]) == (0, 1)
    assert check["differences"][0]["block_power"] == 60


def test_block_check_records_zero_power_for_panel_unit_without_block_rate():
    """面板存在但缺「格挡率」字段也算未知（不能当成 0 去判）。"""
    units, log = _block_battle(block=True)
    units[1]["panel"].pop("格挡率")
    result = replay(make_input(units), log, {})
    check = by_key(result)["block_power"]
    assert check["checked"] == 0
    assert check["skipped"].get("目标缺少格挡率面板") == 1


def test_block_power_source_is_block_rate_times_600():
    """官方口径：[格挡之力]点数 = 格挡率 × 600（开战按面板+修正换算一次）。"""
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.units["1:2"].panel["格挡率"] = 0.38
    eng._formation_affix_applied = True          # 已开战：手工再发一次体现换算公式
    eng.add_counter("1:2", "格挡之力", math.floor(0.38 * 600), "格挡率")
    assert eng.counter("1:2", "格挡之力") == 228


# ================================================================ B6：通灵之魂与通灵触发
import copy

from aoqi_sim import psychic_runtime
from aoqi_sim.status import Status

PSYCHIC_EFFECT = {"shield": {"rate": 0.3, "base": "max_hp"}, "revive": {"rate": 0.2, "base": "max_hp"},
                  "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}


def _psychic_spec(threshold=14, rules=None):
    return {"trigger": {"kind": "threshold", "n": threshold}, "cap": threshold,
            "effect": copy.deepcopy(PSYCHIC_EFFECT), "rules": list(rules or [])}


def _psychic_unit(team, fid, slot, threshold=14, form_race=None, rules=None, **extra):
    """带通灵技的通灵师单位（合成数据）：spec 与 form 都按引擎装配后的结构手写。"""
    unit = make_unit(team, fid, slot, **extra)
    form = {}
    if form_race is not None:
        form = {"race_id": form_race,
                "normal": {"id": 1000 + fid, "multiplier": 2.0},
                "ultimate": {"id": 2000 + fid, "multiplier": 2.0}}
    unit["psychic"] = {"skill_id": 807000 + fid, "spec": _psychic_spec(threshold, rules), "form": form}
    return unit


def _psychic_engine(units, souls=None, heroes=None):
    eng = Engine(make_input(units, heroes=heroes), {}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    if souls is not None:
        for team, value in souls.items():
            eng.resources.setdefault(team, {})["通灵之魂"] = {"value": value, "max": None}
    return eng


def _kinds(eng, kind, name=None):
    return [e for e in eng.log if e.get("type") == kind
            and (name is None or e.get("name") == name)]


def test_blocked_psychic_does_not_predict_trigger_in_replay():
    """[命运渺远]：魂够阈值也不发「通灵预测」（重放侧同样按官方硬门处理）。

    证据 11-25-13-22：0:2138 在记录 31 拿到[命运渺远]（30183）后，6 个己阵完整回合魂都 ≥14
    却一次没通灵；改前引擎照样预测，整场多出 9 条假预测。
    """
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=9001), make_unit(1, 2, 0)], souls={0: 14})
    eng.psychic_external = True
    eng.add_status("0:1", Status(psychic_runtime.MIAOYUAN, "测试", tags=("灵初", "负面")), "测试")
    eng.end_turn(0)
    assert _kinds(eng, "通灵预测") == []
    blocked = _kinds(eng, "通灵控制")
    assert [(e["name"], e["blocked"]) for e in blocked] == [(psychic_runtime.MIAOYUAN, True)]


def test_unblocked_psychic_still_predicts_trigger():
    """反向锁：没有[命运渺远]时照常预测（口径不能把整条预测关掉）。"""
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=9001), make_unit(1, 2, 0)], souls={0: 14})
    eng.psychic_external = True
    eng.end_turn(0)
    assert [e["team"] for e in _kinds(eng, "通灵预测")] == [0]
    assert _kinds(eng, "通灵控制") == []


def test_below_threshold_psychic_does_not_predict():
    """边界：13/14 不触发预测。"""
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=9001), make_unit(1, 2, 0)], souls={0: 13})
    eng.psychic_external = True
    eng.end_turn(0)
    assert _kinds(eng, "通灵预测") == []


def test_forced_psychic_is_predicted_in_replay():
    """[命运骤临]「立刻通灵」在重放里也要进预测（它不是阈值触发，别的来源给不出预测）。

    证据 11-25-13-22：1:2255 三次通灵消耗 10/5/15 点，阈值 14 ⇒ 都不是满条触发；同场
    6600 的[诛命之力]三次达到 3 点并发放[命运骤临]（引擎日志「插件 词条:诛命之力」）。
    """
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=9001), make_unit(1, 2, 0)], souls={0: 5})
    eng.psychic_external = True
    eng.add_status("0:1", Status(psychic_runtime.ZOULIN, "测试", tags=("灵初", "正面")), "测试")
    # 预测记在己方下一个完整回合末（与 psychic_trigger 的对账窗口一致）
    assert [e for e in _kinds(eng, "通灵预测") if e.get("forced")] == []
    eng.end_turn(0)
    forced = [e for e in _kinds(eng, "通灵预测") if e.get("forced")]
    assert [(e["team"], e["unit"]) for e in forced] == [(0, "0:1")]
    assert [e["name"] for e in _kinds(eng, "通灵控制")] == [psychic_runtime.ZOULIN]
    # 消费掉之后不会重复预测
    eng.end_turn(0)
    assert len([e for e in _kinds(eng, "通灵预测") if e.get("forced")]) == 1


def test_forced_psychic_triggers_with_current_souls_below_threshold():
    """纯模拟：拿到[命运骤临]立刻通灵，消耗当前全部魂（可以远低于阈值）。"""
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=9001), make_unit(1, 2, 0)], souls={0: 5})
    eng.add_status("0:1", Status(psychic_runtime.ZOULIN, "测试", tags=("灵初", "正面")), "测试")
    events = _kinds(eng, "通灵")
    assert [(e["unit"], e["consumed"]) for e in events] == [("0:1", 5)]
    assert eng.resources[0]["通灵之魂"]["value"] == 0


def test_control_statuses_cancel_each_other():
    """[命运渺远] 与 [命运骤临] 相抵：两者都不生效、都不预测。"""
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=9001), make_unit(1, 2, 0)], souls={0: 14})
    eng.psychic_external = True
    eng.add_status("0:1", Status(psychic_runtime.MIAOYUAN, "测试", tags=("灵初", "负面")), "测试")
    psychic_runtime.install_control(eng, "0:1", psychic_runtime.ZOULIN, "测试")
    assert _kinds(eng, "通灵预测") == []
    assert not eng.statuses.has("0:1", psychic_runtime.MIAOYUAN)
    assert not eng.statuses.has("0:1", psychic_runtime.ZOULIN)
    cancel = [e for e in eng.log if e.get("type") == "效果" and e.get("effect") == "通灵控制相抵"]
    assert len(cancel) == 1


# ================================================================ B7：身份变化驱动与对账
def _morph_events(eng, uid=None):
    return [e for e in eng.log if e.get("type") == "变身" and (uid is None or e.get("unit") == uid)]


def test_change_race_switches_identity_and_emits_morph_event():
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    assert eng.units["0:1"].spec["race_id"] == 1
    eng.change_race("0:1", 7336, "通灵形态", form=True)
    assert eng.units["0:1"].spec["race_id"] == 7336
    event = _morph_events(eng, "0:1")[-1]
    assert (event["race_id"], event["from_race_id"], event["source"], event["form"]) == (
        7336, 1, "通灵形态", True)


def test_change_race_same_value_is_silent_unless_forced():
    """身份已经一致时默认不写事件；emit_unchanged 时写一条 unchanged（引擎确实执行了机制）。"""
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.change_race("0:1", 7336, "测试")
    before = len(_morph_events(eng, "0:1"))
    eng.change_race("0:1", 7336, "测试")
    assert len(_morph_events(eng, "0:1")) == before
    eng.change_race("0:1", 7336, "测试", emit_unchanged=True)
    assert _morph_events(eng, "0:1")[-1]["unchanged"] is True


def test_sync_identity_is_marked_synced_and_not_a_morph():
    """重放的安全同步：改身份但事件带 synced=True，不是引擎变身。"""
    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    assert eng.sync_identity("0:1", race_id=7589, element="23") is True
    assert (eng.units["0:1"].spec["race_id"], eng.units["0:1"].element) == (7589, "23")
    assert eng.identity_syncs[-1]["after"] == {"race_id": 7589, "element": "23"}
    assert _morph_events(eng, "0:1") == []
    # U15：安全同步不写 log（不污染战斗时间轴），只在 identity_syncs 记账
    assert [e for e in eng.log if e.get("type") == "身份同步"] == []
    assert eng.sync_identity("0:1", race_id=7589, element="23") is False


def test_psychic_form_switches_race_on_first_trigger_only():
    """通灵形态：首次通灵把 race 换成形态号并写「变身」事件；再次通灵不重复切换。"""
    eng = _psychic_engine([_psychic_unit(0, 1, 0, form_race=7336), make_unit(1, 2, 0)], souls={0: 14})
    eng.trigger_psychic(0, "0:1", "测试")
    assert eng.units["0:1"].spec["race_id"] == 7336
    morphs = _morph_events(eng, "0:1")
    assert [(e["race_id"], e["source"]) for e in morphs] == [(7336, "通灵形态")]
    eng.trigger_psychic(0, "0:1", "测试")
    assert len(_morph_events(eng, "0:1")) == 1


def test_contract_transform_switches_race_and_restores():
    """[变身契约]：出手期间种族跟随契约精灵，出手结束还原，两条事件都能对账。"""
    owner = make_unit(0, 1, 0)
    contract = make_unit(0, 3, 1, race_id=6877)
    contract["relation"] = {"kind": "契约", "owner": "0:1"}
    target = make_unit(1, 2, 0, hp=10 ** 6,
                       initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    eng = _engine([owner, contract, target])
    eng.add_status("0:1", Status("变身契约", "测试", tags=("灵初", "正面")), "测试")
    skill = dict(eng.units["0:1"].spec["skills"]["normal"])
    eng.execute(eng.units["0:1"], "normal", skill, targets=["1:2"],
                judgments=[{"critical": False, "block": False}], applied=[0])
    assert eng.units["0:1"].spec["race_id"] == 1
    morphs = [(e["race_id"], e["source"]) for e in _morph_events(eng, "0:1")]
    assert morphs == [(6877, "变身契约"), (1, "变身契约结束")]


def _transform_change(rec_index, uid, race_id, timing, kind="transform", team=0, fighter=1):
    team_id, fid = uid.split(":")
    payload = {"t": 1, "o": timing, "cr": race_id, "cf": race_id, "ca": "27", "changeset": 1,
               "cn": 100 + int(fid), "cu": str(200 + int(fid))}
    normalized = {"t": 1, "timing": timing, "timing_name": "技能前" if timing == 1 else "技能后",
                  "changeset": 1, "race_id": race_id, "face_id": race_id,
                  "normal_skill_id": 100 + int(fid), "effective_super_skill_id": 200 + int(fid),
                  "race_type_ids": [27], "diagnostics": [], "kind": kind}
    return {"path": "$/fr/0/rl/%d/tn/rl/0" % rec_index, "kind": kind, "raw": payload,
            "normalized": normalized,
            "subject": {"role": "目标", "role_field": "tn", "team_id": int(team_id),
                        "fighter_id": int(fid), "uid": uid}}


def _attr_change(rec_index, uid, element, timing, team=0, fighter=1):
    team_id, fid = uid.split(":")
    normalized = {"t": 6, "timing": timing, "timing_name": "技能前" if timing == 1 else "技能后",
                  "changeset": 2, "race_type_ids": [int(element)], "diagnostics": [],
                  "kind": "transform_attr"}
    return {"path": "$/fr/0/rl/%d/tn/rl/0" % rec_index, "kind": "transform_attr",
            "raw": {"t": 6, "o": timing, "changeset": 2, "ca": str(element)},
            "normalized": normalized,
            "subject": {"role": "目标", "role_field": "tn", "team_id": int(team_id),
                        "fighter_id": int(fid), "uid": uid}}


def _identity_battle(actions, pbid=220481):
    from tests.sim.test_psychic import psychic_battle
    return psychic_battle(actions)


def test_replay_marks_engine_psychic_form_morph_as_engine_morph():
    """通灵形态：引擎自己换 race 并写「变身」事件 ⇒ 战报的 transform 观察标 engine_morph=True。"""
    from tests.sim.test_psychic import consumption, repr_event

    units = [_psychic_unit(0, 1, 0, form_race=7336), make_unit(1, 2, 0, hp=10 ** 6)]
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [1], 1: [2]}),
               repr_event(2, 220481, [consumption(14)]),
               rec(3, (0, 1), 101, [((1, 2), 500, 999000)], turn=2, regular=False, queues={0: [], 1: [2]})]
    # 代表事件同时带「消耗（通灵触发）」与「变身观察」：引擎在该回合末换 race，观察应配对到它
    records[1]["changes"] = list(records[1]["changes"]) + [_transform_change(2, "0:1", 7336, 2)]
    result = replay(make_input(units), _identity_battle(records), {}, handlers={})
    events = result["observation_sync"]["events"]
    assert len(events) == 1
    event = events[0]
    assert event["engine_morph"] is True
    assert event["engine_event"]["source"] == "通灵形态"
    assert event["engine_event"]["race_id"] == 7336
    assert result["observation_sync"]["engine_morph_matched"] == 1


def test_replay_syncs_unmodelled_attr_and_keeps_engine_morph_false():
    """引擎没建模的属性变化：按战报同步属性（后续克制/伤害用对的值），但不虚报 engine_morph。"""
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    units[0]["element"] = "27"
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [], 1: [2]})]
    records[0]["changes"] = [_attr_change(1, "0:1", 24, 1)]
    result = replay(make_input(units), _identity_battle(records), {}, handlers={})
    event = result["observation_sync"]["events"][0]
    assert event["engine_morph"] is False
    assert event["synced"] is True
    detail = event["sync_detail"]
    # 属性必须存成字符串：克制表的键是 "24"，存成整数会让克制倍率静默变成 1.0
    assert detail["after"]["element"] == "24" and isinstance(detail["after"]["element"], str)
    assert [e for e in result["log"] if e.get("type") == "身份同步"] == []
    assert any("已按战报安全同步" in text for text in result["diagnostics"])
    assert result["observation_sync"]["unpredicted"] == 1


def test_replay_identity_sync_keeps_element_usable_by_restraint_table():
    """同步后的属性要能参与克制计算：同一次出手的克制倍率不能因为类型不对退化成 1.0。"""
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    units[0]["element"] = "27"
    units[1]["element"] = "23"
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [], 1: [2]})]
    records[0]["changes"] = [_attr_change(1, "0:1", 22, 1)]
    result = replay(make_input(units), _identity_battle(records), {}, handlers={})
    eng_element = result["observation_sync"]["events"][0]["sync_detail"]["after"]["element"]
    assert eng_element == "22"
    # 引擎的克制表按字符串查表（键如 "22"/"23"）：同步后的属性拿去查表必须命中，而不是整数键退化成 1.0
    from aoqi_sim.engine import Engine
    restraint = {"coeffs": {"22": {"23": 1.5}, "23": {"22": 1.0}}, "weak": 0.7, "strong": 1.5}
    eng = Engine(make_input(units, restraint=restraint), {})
    eng.units["0:1"].element = eng_element
    assert eng.restraint_coef(eng.units["0:1"], eng.units["1:2"], report=False) == 1.5


def test_replay_identity_match_reports_state_matched_when_identity_already_right():
    """身份本来就一致、引擎没有事件：engine_morph=False，但 state_matched=True（如实区分）。"""
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)]
    units[0]["element"] = "23"
    records = [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [], 1: [2]})]
    records[0]["changes"] = [_attr_change(1, "0:1", 23, 1)]
    result = replay(make_input(units), _identity_battle(records), {}, handlers={})
    event = result["observation_sync"]["events"][0]
    assert event["engine_morph"] is False
    assert event["synced"] is False
    assert event["state_matched"] is True


def test_immediate_psychic_turn_collects_no_souls():
    """通灵「立刻出手」的额外回合不是「己阵完整回合」：回合末一律不收魂（1db7b1b 防自喂养）。

    依据：通灵技的收集规则限定在「己阵完整回合结束后」；立即回合也走 end_turn 时若不挡，
    魂够了就再通灵、再排立即回合，形成无限自喂养（合成探针修前 2631 出手 / 526 次通灵）。
    """
    table_rule = {"type": "出手次数表", "table": {1: 5, "max": 3}}
    eng = _psychic_engine([_psychic_unit(0, 1, 0, threshold=14, rules=[table_rule]), make_unit(1, 2, 0)],
                          souls={0: 0})
    eng.turn_actors[0] = ["0:1"]
    eng.queue.extra = True
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == 0
    eng.turn_actors[0] = ["0:1"]
    eng.queue.extra = False
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == 5


def test_identity_race_match_window_covers_dragon_form_round_start():
    """龙化时点：战报的 transform 在「大回合开始代表事件」（记录 46），引擎在首条技能记录（51）
    才 begin_round —— 种族对账窗口 6 能配上，窗口 2 配不上（如实区分「已建模」与「迟到的同步」）。
    """
    from aoqi_sim.replay import _reconcile_identity_observations

    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.change_race("0:1", 7589, "龙尊专属技能", form=True)
    eng.log[-1]["record"] = 51
    entry = {"record": 46, "unit": "0:1", "type": 1, "observed_race_id": 7589,
             "observed_element": None, "synced": True, "engine_morph": None}
    ledger = {"events": [entry], "engine_morph_matched": [], "unpredicted": []}
    diagnostics = []
    _reconcile_identity_observations(eng, ledger, diagnostics, window=2)
    assert entry["engine_morph"] is True                   # 种族用 IDENTITY_RACE_WINDOW=6
    assert entry["engine_event"]["delta_records"] == 5
    narrow = {"events": [dict(entry, engine_morph=None)], "engine_morph_matched": [], "unpredicted": []}
    _reconcile_identity_observations(eng, narrow, [], window=2)
    assert narrow["events"][0]["engine_morph"] is True     # 窗口只影响属性，种族仍按 6
    entry_element = {"record": 46, "unit": "0:1", "type": 6, "observed_race_id": None,
                     "observed_element": "22", "synced": True, "engine_morph": None}
    eng.units["0:1"].element = "27"
    eng.change_element("0:1", "22", "插件 精灵:5327:究")
    eng.log[-1]["record"] = 60
    wide = {"events": [dict(entry_element)], "engine_morph_matched": [], "unpredicted": []}
    _reconcile_identity_observations(eng, wide, [])
    assert wide["events"][0]["engine_morph"] is False      # 属性窗口 2：60 与 46 差 14 不接受


def test_identity_reconcile_does_not_reuse_one_engine_event():
    """同一条引擎事件（seq）最多配对一条观察：第二条只能记未配对，不能虚增「已建模」。"""
    from aoqi_sim.replay import _reconcile_identity_observations

    eng = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.change_race("0:1", 7000, "测试变身", form=True)
    eng.log[-1]["record"] = 10
    seq = eng.log[-1]["seq"]
    entries = [{"record": 10, "unit": "0:1", "type": 1, "observed_race_id": 7000,
                "observed_element": None, "synced": True, "engine_morph": None},
               {"record": 11, "unit": "0:1", "type": 1, "observed_race_id": 7000,
                "observed_element": None, "synced": True, "engine_morph": None}]
    ledger = {"events": entries, "engine_morph_matched": [], "unpredicted": []}
    diagnostics = []
    _reconcile_identity_observations(eng, ledger, diagnostics)
    assert [e["engine_morph"] for e in entries] == [True, False]
    assert entries[0]["engine_event"]["seq"] == seq
    assert len(ledger["engine_morph_matched"]) == 1 and len(ledger["unpredicted"]) == 1
    # 诊断文案写明两类窗口
    assert any("race_window=6" in text and "element_window=2" in text for text in diagnostics)


# ================================================================ B6：原生的通灵控制发放
def _entries_engine(units, heroes=None):
    """带 plugins/entries 词条库的引擎（[命运领域·诛]/[诛命之力] 需要真实词条插件）。"""
    from aoqi_sim.plugins import load_dir

    eng = Engine(make_input(units, heroes=heroes), load_dir("plugins/entries"), handlers={},
                 scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    return eng


def test_dead_channeler_still_receives_psychic_control_states():
    """通灵师阵亡后仍能收到[命运骤临]/[命运渺远]（官方原文只要求发放者存活）。

    真机铁证 11-25-13-22：0:2138 在记录 31 已阵亡，仍在该记录拿到 30183[命运渺远]，
    之后 6 个己阵完整回合魂够 14 点却一次没通灵。旧选择器带 alive 过滤时[诛命之力]
    的两次发放全部落空（引擎因此多出 9 条假预测）。
    """
    owner = make_unit(0, 1, 0, plugins=["词条:命运领域·诛", "词条:诛命之力"])
    own_psychic = _psychic_unit(0, 2, 1)
    foe_psychic = _psychic_unit(1, 3, 0)
    enemies = [make_unit(1, n, n - 2, hp=1000) for n in (4, 5, 6)]
    eng = _entries_engine([owner, own_psychic, foe_psychic] + enemies)
    eng.add_status("0:1", Status("命运领域·诛", "测试", max_stacks=1), "测试")
    assert eng.statuses.stacks("0:1", "诛命之力") == 1
    # 两只通灵师先阵亡，再让[诛命之力]凑到 3 点
    for uid in ("0:2", "1:3"):
        eng.units[uid].hp = 0
        eng.units[uid].alive = False
    for foe in enemies[:2]:
        unit = eng.units[foe["uid"]]
        unit.alive = False
        eng.fire("首次死亡", actor=eng.units["0:1"], target=unit)
    assert not eng.statuses.has("0:1", "诛命之力")            # 3 点已被消耗
    assert eng.statuses.has("0:2", "命运骤临")
    assert eng.statuses.has("1:3", "命运渺远")


def test_psychic_selector_still_returns_living_channeler():
    """反向锁：存活时照常命中（去掉 alive 过滤不得改变正常路径的返回值）。"""
    from aoqi_sim.plugins import select

    own = _psychic_unit(0, 2, 1)
    foe = _psychic_unit(1, 3, 0)
    eng = _engine([make_unit(0, 1, 0), own, make_unit(0, 4, 2), foe])
    ctx = {"team": 0, "owner": eng.units["0:1"], "engine": eng, "units": eng.units}
    assert select("己阵生效通灵师", {}, ctx, eng.units) == ["0:2"]
    assert select("敌阵生效通灵师", {}, ctx, eng.units) == ["1:3"]


def test_replay_does_not_take_psychic_controls_from_display_buffs():
    """重放绝不偷读战报 display_buffs 写强制预测/控制状态（必须走引擎自己的机制）。

    旧实现会在记录执行前读 30182/30183 并 install_control(..., "战报同步")，既造成
    「战报→引擎→对账」循环自证，也让真实 PVP 完全受益不到。
    """
    units = [_psychic_unit(0, 1, 0, threshold=14), make_unit(1, 2, 0, hp=10 ** 6)]
    record = rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [], 1: [2]})
    record["display_buffs"] = [
        {"field": "ad_bfs", "phase": "结算后", "role": "来源", "role_field": "cn",
         "target_uid": "0:1",
         "items": [{"display_type": 1, "buff_id": 30182},
                   {"display_type": 1, "buff_id": 30183}]}]
    result = replay(make_input(units), _identity_battle([record]), {}, handlers={})
    assert [e for e in result["log"] if e.get("type") == "通灵预测"] == []
    assert [e for e in result["log"] if e.get("type") == "通灵控制"] == []
    assert [e for e in result["log"]
            if e.get("type") == "状态" and e.get("name") in ("命运骤临", "命运渺远")] == []
    check = by_key(result)["psychic_trigger"]
    assert (check["checked"], check["matched"]) == (0, 0)
