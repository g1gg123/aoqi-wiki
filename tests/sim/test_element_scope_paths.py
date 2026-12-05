# -*- coding: utf-8 -*-
"""2026-11-24 裁定批：元素技「全阵」跨队、三路径统一、G3 降级、基数回归与 7 条灵初侧技能。

覆盖：

* G1：507148 / 507396 的「全阵」= 敌我双方；双方同带同一技能不重复挂；
* R1：战报路径（对手 tsd）与 PVP 合并路径与阵型代码路径行为一致（专用插件 / 赋能技 / 通用插件）；
* G3：赋能技与专用元素技缺施放者时记 warning + 跳过，整场仍可开战；
* A2/A3：507395 灵盾与 507692 复活基数取**接收者/被复活者**自身基础生命；
* 7 条新登记：507788 / 506951 / 506960 / 507417 / 507421 / 507424 / 507432；
* model_sync 误报修复与 /api/element-skills 的 modeled 标志。

全部离线合成数据；不读取 tests/e2e_lingchu，也不改动它。
"""
import json
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.inputs import (ELEMENT_EMPOWERMENT_SKILLS, ELEMENT_PLUGIN_SKILLS, ELEMENT_SKILLS,
                             _apply_formation_code, _mount_element_plugins, element_skill_scope,
                             from_formation, from_report)
from aoqi_sim.plugins import load_dir
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LINGCHU_PATH = os.path.join(ROOT, "output", "lingchu.json")


def _plugins():
    return load_dir(os.path.join(ROOT, "plugins"))


def _transform(skill_id, skill_type, element=None):
    effects = ["ARR_RACE_TYPE:%s:ALL:" % element] if skill_type == 0 else ["ENERGIZE::ALL:"]
    return {"id": skill_id, "name": "转换技%d" % skill_id, "desc": "", "type": skill_type,
            "effects": effects, "attributes": []}


def _src(races, transforms):
    dictionary = {str(race): {"raceId": race, "groupRaceId": race, "orgName": "精灵%d" % race}
                  for race in races}
    return {"dictionary": dictionary, "skills": {}, "transform_skills": transforms, "restraint": {}}


def _unit(team, fid, slot, element="27", hp=10 ** 7, race=None, job=None, **extra):
    unit = make_unit(team, fid, slot, hp=hp, job=job, **extra)
    unit["element"] = element
    unit["race_id"] = race if race is not None else 1000 + fid
    return unit


def _decoded(ps, skill_id, target_slot):
    return {"ps": [{"p": slot, "r": race} for slot, race in ps],
            "sc": {"ts": {"s": [{"i": skill_id, "s": [{"p": target_slot}]}]}}}


def _ids(unit):
    return [item.get("id") if isinstance(item, dict) else item for item in unit.get("plugins") or ()]


def _begin(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), _plugins() if plugins is None else plugins)
    engine.begin()
    return engine


# ---------------------------------------------------------------- G1「全阵」


def test_g1_fire_all_scope_mounts_both_teams_on_formation_code():
    """507148「全阵神火」：敌我双方当前属性为神火(23)的精灵都获得[元素活化]。"""
    src = _src([7148, 9001, 9002], {507148: _transform(507148, 0, "23")})
    units = [_unit(0, 1, 0, "23", race=7148), _unit(0, 2, 1, "23", race=9001),
             _unit(0, 3, 3, "24", race=9002), _unit(1, 9, 0, "23", race=9101),
             _unit(1, 10, 1, "25", race=9102)]
    warnings = []
    _apply_formation_code(src, "X", _decoded([(0, 7148), (1, 9001), (3, 9002)], 507148, 1),
                          units, warnings, team=0)
    by_uid = {unit["uid"]: unit for unit in units}
    assert "元素技:507148:0:1" in _ids(by_uid["0:1"])
    assert "元素技:507148:0:2" in _ids(by_uid["0:2"])
    assert "元素技:507148:1:9" in _ids(by_uid["1:9"])       # 敌阵同属性也获得
    assert "元素技:507148:0:3" not in _ids(by_uid["0:3"])   # 非神火不给
    assert "元素技:507148:1:10" not in _ids(by_uid["1:10"])

    engine = _begin(units)
    assert engine.units["0:2"].zone_mods()["元素活化"] == pytest.approx(
        {"伤害提升": 0.1, "受伤减少": 0.1})
    assert engine.units["1:9"].zone_mods()["元素活化"] == pytest.approx(
        {"伤害提升": 0.1, "受伤减少": 0.1})
    assert "元素活化" not in engine.units["0:3"].zone_mods()
    assert "元素活化" not in engine.units["1:10"].zone_mods()


def test_g1_extreme_all_scope_grants_elemental_activation_on_both_teams_and_zhiyuan_own_side():
    """507396「全阵神无极」：双方 27 都获得[元素活化]，但[至元御寰]只给本方（SIM-3.1）。

    2026-12-05 双证：跨队挂[至元御寰]会让敌阵单位每次大回合首次出手都给我方元素极 +1 层，
    第 6 层提前一个己阵完整回合（6180/5013 的「锁错人 / 多发」根因）；[元素活化] 10%/10% 的
    跨队口径维持 2026-11-24 裁定不变。
    """
    src = _src([7396, 9001], {507396: _transform(507396, 0, "27")})
    units = [_unit(0, 1, 0, "27", race=7396), _unit(0, 2, 1, "27", race=9001),
             _unit(1, 9, 0, "27", race=9101), _unit(1, 10, 1, "25", race=9102)]
    warnings = []
    _apply_formation_code(src, "X", _decoded([(0, 7396), (1, 9001)], 507396, 1),
                          units, warnings, team=0)
    engine = _begin(units)
    for uid in ("0:2", "1:9"):
        assert engine.statuses.has(uid, "元素活化")
    status = engine.statuses.get("0:2", "至元御寰")
    assert status is not None and status.duration["left"] == 3
    assert status.duration["unit"] == "大回合"
    assert not engine.statuses.has("1:9", "至元御寰")
    assert not engine.statuses.has("1:10", "至元御寰")

    engine.begin_round(1)
    for _ in range(3):
        engine.end_round()
        engine.begin_round(engine.round + 1)
    assert not engine.statuses.has("0:2", "至元御寰")


def test_g1_both_teams_same_all_skill_do_not_double_mount():
    """双方都带同一个「全阵」技能：同一单位同一技能只挂一份；给予者优先本单位施放者。"""
    src = _src([7148, 9001], {507148: _transform(507148, 0, "23")})
    units = [_unit(0, 1, 0, "23", race=7148), _unit(0, 2, 1, "23", race=9001),
             _unit(1, 9, 0, "23", race=7148), _unit(1, 10, 1, "23", race=9001)]
    casts = []
    casts.extend(_apply_formation_code(
        src, "L", _decoded([(0, 7148), (1, 9001)], 507148, 1), units, [], team=0,
        defer_plugins=True)["element_casts"])
    casts.extend(_apply_formation_code(
        src, "R", _decoded([(0, 7148), (1, 9001)], 507148, 1), units, [], team=1,
        defer_plugins=True)["element_casts"])
    _mount_element_plugins(src, units, casts, [])
    for unit in units:
        mounted = [pid for pid in _ids(unit) if str(pid).startswith("元素技:507148")]
        assert len(mounted) == 1, (unit["uid"], mounted)
    # 每份的 giver 取本单位施放者
    by_uid = {unit["uid"]: unit for unit in units}
    for uid, giver in (("0:2", "0:1"), ("1:10", "1:9")):
        plugin = next(item for item in by_uid[uid]["plugins"]
                      if isinstance(item, dict) and item["id"].startswith("元素技:507148"))
        trigger = plugin["plugin"]["triggers"][0]
        assert trigger.get("giver") == giver


def test_g1_scope_helper_reads_scope_and_target_prefix():
    assert element_skill_scope(ELEMENT_SKILLS[507148]) == "all"
    assert element_skill_scope(ELEMENT_SKILLS[507396]) == "all"
    assert element_skill_scope(ELEMENT_SKILLS[507688]) == "team"
    # 旧数据没有 scope 字段时按 target 前缀兜底
    assert element_skill_scope({"target": "全阵神草"}) == "all"
    assert element_skill_scope({"target": "己阵神光"}) == "team"


# ---------------------------------------------------------------- R1 路径一致


def _report_battle(attrs):
    fighters = []
    for index, (team, fid, element) in enumerate(attrs):
        fighters.append({"team_id": team, "fighter_id": fid, "race_id": 9000 + fid,
                         "name": "单位%d" % fid, "hp": 10 ** 7, "max_hp": 10 ** 7,
                         "vigour": 50, "position": {"x": index % 3, "y": index // 3},
                         "raw": {"attr": element, "nskill": 100001, "uskills": "200001", "shp": 0}})
    return {"battle_id": 7, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 0}]},
                                                   {"id": 1, "players": [{"hs": 0}]}]}},
            "fighters": fighters}


def _report_src(races):
    dictionary = {str(race): {"raceId": race, "groupRaceId": race, "orgName": "精灵%d" % race}
                  for race in races}
    return {"dictionary": dictionary, "skills": {"100001": {"name": "普攻", "desc": "攻击1位精灵，造成100%攻击伤害"},
                                                "200001": {"name": "超杀", "desc": "攻击1位精灵，造成200%攻击伤害"}},
            "transform_skills": {507516: _transform(507516, 0, "26"),
                                 507395: _transform(507395, 0, "25"),
                                 507688: _transform(507688, 0, "28"),
                                 506694: _transform(506694, 1)},
            "restraint": {}}


def test_r1_report_path_enemy_plugin_skill_applied_with_inferred_caster():
    """战报路径：对手 tsd 的 507516 解析出施放者 7516，插件与[免疫]都真实生效。"""
    battle = _report_battle([(0, 10, "27"), (1, 90, "26")])
    battle["raw"]["or"]["team"][0]["players"][0]["hs"] = 0
    src = _report_src([9000 + 10, 9000 + 90])
    src["dictionary"]["7516"] = {"raceId": 7516, "groupRaceId": 7516, "orgName": "乾坤"}
    battle["fighters"].append({"team_id": 1, "fighter_id": 91, "race_id": 7516, "name": "乾坤",
                               "hp": 10 ** 7, "max_hp": 10 ** 7, "vigour": 50,
                               "position": {"x": 1, "y": 0},
                               "raw": {"attr": "26", "nskill": 100001, "uskills": "200001", "shp": 0}})
    battle["fighters"][1]["raw"]["attr"] = "26"
    opponent = {"uid": 1, "name": "对手", "cf": {"tsd": "507516&91:0$"}, "records": {}}
    inp, warnings = from_report(src, battle, {}, opponent=opponent)
    by_uid = {unit["uid"]: unit for unit in inp["units"]}
    assert "元素技:507516" in _ids(by_uid["1:91"])
    engine = _begin(inp["units"])
    assert engine.statuses.has("1:91", "免疫")
    assert engine.statuses.has("1:90", "免疫")


def test_r1_pvp_merged_path_mounts_all_scope_for_both_sides():
    """PVP 合并路径：外部 cast（右阵 tsd）在 from_formation 合并后统一挂，左阵也吃到「全阵」。"""
    from tests.sim.test_inputs import CODE, LINEUP, ROSTER, formation_src

    src = formation_src()
    src["dictionary"] = dict(src["dictionary"], **{
        "9000": {"raceId": 9000, "groupRaceId": 0, "orgName": "敌人", "attributes": "27",
                 "job": "21", "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}})
    src["transform_skills"] = {507396: _transform(507396, 0, "27")}
    enemy_lineup = json.loads(json.dumps(LINEUP))
    enemy_lineup["units"][0]["element"] = "27"
    inp, _warnings = from_formation(
        src, CODE, ROSTER, enemy_lineup,
        element_casts=[{"skill_id": 507396, "team": 1, "target_uid": "1:5", "caster_uid": None}])
    enemy = next(unit for unit in inp["units"] if unit["team"] == 1)
    assert any(str(pid).startswith("元素技:507396") for pid in _ids(enemy))
    engine = _begin(inp["units"])
    assert engine.units["1:5"].zone_mods()["元素活化"] == pytest.approx(
        {"伤害提升": 0.1, "受伤减少": 0.1})


def test_r1_report_path_unmodeled_skill_stays_warning_only():
    battle = _report_battle([(0, 10, "27"), (1, 90, "27")])
    src = _report_src([9000 + 10, 9000 + 90])
    opponent = {"uid": 1, "name": "对手", "cf": {"tsd": "509999&90:0$"}, "records": {}}
    _inp, warnings = from_report(src, battle, {}, opponent=opponent)
    assert any("509999" in warning and "未建模" in warning for warning in warnings)


# ---------------------------------------------------------------- G3 降级


def test_g3_empower_without_caster_warns_and_battle_runs():
    src = _src([9001], {506694: _transform(506694, 1)})
    units = [_unit(0, 2, 1, "27", race=9001)]
    warnings = []
    _apply_formation_code(src, "X", _decoded([(1, 9001)], 506694, 1), units, warnings, team=0)
    assert any("赋能技 506694 找不到在场的施放者" in warning for warning in warnings)
    assert units[0]["plugins"] == []
    enemies = [_unit(1, 9, 0, "27", race=9101)]
    _begin(units + enemies)                       # 不再抛 InputError


def test_g3_element_plugin_without_caster_falls_back_and_never_crashes():
    """专用元素技缺授予者：按 M3 S2 回落（caster=自己）；连回落目标都没有时 warning + 跳过。"""
    src = _src([9001], {507395: _transform(507395, 0, "25")})
    units = [_unit(0, 2, 1, "27", race=9001)]
    warnings = []
    _apply_formation_code(src, "X", _decoded([(1, 9001)], 507395, 1), units, warnings, team=0)
    assert [pid for pid in _ids(units[0]) if str(pid).startswith("元素技:507395")]
    assert not any("找不到在场的施放者" in warning for warning in warnings)
    engine = _begin(units + [_unit(1, 9, 0, "27", race=9101)])
    assert "元素活化" in engine.units["0:2"].zone_mods()

    # 回落目标也没有（cast 在敌方但敌方没有单位）⇒ 只警告、不挂插件、也不崩
    lonely = _unit(0, 3, 2, "26", race=9002)
    lonely_warnings = []
    _mount_element_plugins(src, [lonely],
                           [{"skill_id": 507395, "team": 1, "target_uid": None, "caster_uid": None}],
                           lonely_warnings)
    assert any("元素技 507395 找不到在场的施放者" in warning for warning in lonely_warnings)
    assert lonely["plugins"] == []


# ---------------------------------------------------------------- A2 / A3 基数


def test_a2_baiqi_shield_uses_caster_base_hp():
    """507395（2026-11-30 竞技场 bi_44723024834 / bi_44723076993 实证）：灵盾 = 施放者 7395 基础生命 × 25%（7/7 神光均 944,318）。"""
    caster = _unit(0, 1, 0, "25", hp=1_000_000, race=7395)
    caster["plugins"].append({"id": "元素技:507395", "params": {"caster": "0:1"}})
    ally = _unit(0, 2, 1, "25", hp=4_000_000, race=9001)
    engine = _begin([caster, ally, _unit(1, 9, 0, "27", race=9101)])
    assert engine.units["0:2"].shield == 250_000          # 施放者 1,000,000 × 25%（非接收者 4,000,000 × 25%）
    assert engine.units["0:1"].shield == 250_000          # 1,000,000 × 25%


def test_a3_nuoya_revive_uses_revived_unit_base_hp():
    """507692：复活血量 = 被复活者自身基础生命 × 50%，不是诺雅 7692 的。"""
    holder = _unit(0, 1, 0, "28", hp=1_000_000, race=7692)
    holder["plugins"].append({"id": "元素技:507692", "params": {"caster": "0:1"}})
    ally = _unit(0, 2, 1, "28", hp=8_000_000, race=9001)
    enemy = _unit(1, 9, 0, "27", race=9101)
    engine = _begin([holder, ally, enemy])
    engine.begin_round(1)
    engine.units["0:2"].hp = 0
    engine.units["0:2"].alive = False
    engine.fire("出手结算后", actor=engine.units["0:1"])
    assert engine.units["0:2"].alive
    assert engine.units["0:2"].hp == 4_000_000            # 8,000,000 × 50%


# ---------------------------------------------------------------- 7 条新登记


def test_new_registrations_present_and_plugins_load():
    lib = _plugins()
    assert 507788 in ELEMENT_SKILLS and ELEMENT_SKILLS[507788]["element"] == "25"
    for skill_id in (506951, 506960, 507417, 507421, 507424, 507432):
        assert skill_id in ELEMENT_EMPOWERMENT_SKILLS
        plugin = lib["元素技:%d" % skill_id]
        assert plugin["params"]["caster"] is None
        assert plugin["triggers"]
    assert 507395 in ELEMENT_PLUGIN_SKILLS


def test_new_507788_generic_element_skill_grants_activation():
    src = _src([9001], {507788: _transform(507788, 0, "25")})
    units = [_unit(0, 1, 0, "27", race=9001), _unit(0, 2, 1, "25", race=9002),
             _unit(1, 9, 0, "25", race=9101)]
    warnings = []
    _apply_formation_code(src, "X", _decoded([(0, 9001), (1, 9002)], 507788, 0),
                          units, warnings, team=0)
    by_uid = {unit["uid"]: unit for unit in units}
    assert "元素技:507788:0:2" in _ids(by_uid["0:2"])
    # 目标格 0:1 已被改成神光，属「己阵」作用域 → 也获得；敌阵 1:9 虽是神光但不给
    assert "元素技:507788:0:1" in _ids(by_uid["0:1"])
    assert "元素技:507788:1:9" not in _ids(by_uid["1:9"])


def test_new_506960_lacks_full_damage_boost_while_506694_has_it():
    caster = _unit(0, 9, 4, "27", race=6861)
    old = _unit(0, 1, 0, "27", race=9001, relation={"kind": "契约", "owner": "0:9"})
    new = _unit(0, 2, 1, "27", race=9002, relation={"kind": "契约", "owner": "0:9"})
    old["plugins"].append({"id": "元素技:506694", "params": {"caster": "0:9"}})
    new["plugins"].append({"id": "元素技:506960", "params": {"caster": "0:9"}})
    engine = _begin([caster, old, new, _unit(1, 8, 0, "27", race=9101)])
    assert engine.statuses.has("0:1", "永久气势补给")
    assert engine.statuses.has("0:1", "全伤提升")
    assert engine.statuses.get("0:1", "全伤提升").params["value"] == 2000
    assert engine.statuses.has("0:2", "永久气势补给")
    assert not engine.statuses.has("0:2", "全伤提升")


def test_new_507432_old_youyi_only_boosts_speed_attacker_with_lianxie():
    """507432：[幽忆灵力（旧）] 前 3 回合获得；神攻释放超杀 → +600 闪避灵力与[联袂闪避]，神速不给。"""
    caster = _unit(0, 9, 4, "27", race=7432)
    attacker = _unit(0, 1, 0, "27", race=9001, job=22)      # 神攻
    speedy = _unit(0, 2, 1, "27", race=9002, job=21)        # 神速
    attacker["plugins"].append({"id": "元素技:507432", "params": {"caster": "0:9"}})
    speedy["plugins"].append({"id": "元素技:507432", "params": {"caster": "0:9"}})
    enemy = _unit(1, 8, 0, "27", race=9101)
    engine = _begin([caster, attacker, speedy, enemy])
    engine.begin_round(1)
    assert engine.statuses.has("0:1", "幽忆灵力（旧）")
    assert engine.statuses.has("0:2", "幽忆灵力（旧）")
    assert not engine.statuses.has("0:1", "联袂闪避")

    engine.execute(engine.units["0:1"], "ultimate", {"id": 200001, "multiplier": 2.0, "count": 1},
                   targets=["1:8"])
    assert engine.resources[0]["闪避灵力"]["value"] == 600
    assert engine.statuses.has("0:1", "联袂闪避")
    assert not engine.statuses.has("0:1", "幽忆灵力（旧）")

    engine.execute(engine.units["0:2"], "ultimate", {"id": 200001, "multiplier": 2.0, "count": 1},
                   targets=["1:8"])
    assert engine.resources[0]["闪避灵力"]["value"] == 1200
    assert not engine.statuses.has("0:2", "联袂闪避")

    # 死亡时无法获得：触发器不带 allow_dead_owner；已阵亡的持有者在开回合时不发状态
    plugin = _plugins()["元素技:507432"]
    assert all(not trigger.get("allow_dead_owner") for trigger in plugin["triggers"])
    died = _unit(0, 3, 3, "27", race=9003)
    died["plugins"].append({"id": "元素技:507432", "params": {"caster": "0:9"}})
    death_engine = _begin([_unit(0, 9, 4, "27", race=7432), died, _unit(1, 8, 0, "27")])
    death_engine.units["0:3"].hp = 0
    death_engine.units["0:3"].alive = False
    death_engine.begin_round(1)
    assert not death_engine.statuses.has("0:3", "幽忆灵力（旧）")


@pytest.mark.parametrize("skill_id", [506951, 507424])
def test_new_jiehuang_variants_drain_five_souls_after_three_actions(skill_id):
    """506951 / 507424（界皇之力）：完整回合内出手 3 次 → 敌阵 −5 通灵之魂，仅 1 次。"""
    owner = _unit(0, 1, 0, "27", hp=10 ** 8)
    caster = _unit(0, 2, 4, "27", race=6861)
    enemy = _unit(1, 9, 1, "27", hp=10 ** 8)
    owner["plugins"].append({"id": "元素技:%d" % skill_id, "params": {"caster": "0:2"}})
    engine = _begin([owner, caster, enemy],
                    resources={"1": {"通灵之魂": {"value": 10, "max": 10}}})
    engine.begin_round(1)
    for _ in range(3):
        engine.execute(engine.units["0:1"], "normal", {"id": 100001, "multiplier": 0.0, "count": 1},
                       targets=["1:9"])
    assert engine.resources[1]["通灵之魂"]["value"] == 5


def test_new_507421_yuanhuang_grants_both_shields_and_focus_once():
    """507421（元皇之力）：出手目标 ≥4 → 自身 200 万灵盾 + 灵初元皇[集中·全体]与 200 万灵盾。"""
    owner = _unit(0, 1, 0, "27", hp=10 ** 8)
    caster = _unit(0, 2, 4, "27", hp=10 ** 8, race=6861)
    enemies = [_unit(1, 10 + n, n, "27", hp=10 ** 8) for n in range(4)]
    owner["plugins"].append({"id": "元素技:507421", "params": {"caster": "0:2"}})
    engine = _begin([owner, caster] + enemies)
    engine.begin_round(1)
    engine.execute(engine.units["0:1"], "normal", {"id": 100001, "multiplier": 0.0, "count": 1},
                   targets=["1:10", "1:11", "1:12", "1:13"])
    assert engine.units["0:1"].shield == 2000000
    assert engine.units["0:2"].shield == 2000000
    assert engine.statuses.has("0:2", "集中·全体")


def test_new_507417_mengmeng_old_marks_non_dream_and_buffs_dream_member():
    """507417（旧版王者梦梦）：非梦之队目标获得标签与[幻梦成真]；梦之队目标 +220 强化之力，第 2 回合移除。"""
    caster = _unit(0, 9, 4, "27", race=6496)
    outsider = _unit(0, 1, 0, "27", race=9001)
    dreamer = _unit(0, 2, 1, "27", race=9002, tags=["灵初梦之队"])
    outsider["plugins"].append({"id": "元素技:507417", "params": {"caster": "0:9"}})
    dreamer["plugins"].append({"id": "元素技:507417", "params": {"caster": "0:9"}})
    engine = _begin([caster, outsider, dreamer, _unit(1, 8, 0, "27")])
    assert "灵初梦之队" in engine.units["0:1"].tags
    assert engine.statuses.has("0:1", "幻梦成真")
    assert engine.units["0:2"].panel["强化之力"] == 220
    assert engine.powers[("0:2", "强化之力")] == 220

    from aoqi_sim.status import Status
    engine.add_status("0:2", Status("幻梦成真", "测试"), "测试")
    engine.begin_round(2)
    assert not engine.statuses.has("0:2", "幻梦成真")   # 第 2 大回合开始时移除


# ---------------------------------------------------------------- model_sync / 接口


def _lingchu():
    with open(LINGCHU_PATH, encoding="utf-8") as stream:
        return json.load(stream)


def test_model_sync_reports_zero_element_false_positives_on_real_lingchu():
    from aoqi_sim import model_sync

    catalog = _lingchu()
    known = set(ELEMENT_SKILLS) | set(ELEMENT_PLUGIN_SKILLS) | set(ELEMENT_EMPOWERMENT_SKILLS)
    gaps = []
    for spirit in catalog["spirits"]:
        gaps.extend(model_sync.element_gaps_of(spirit, known, ()))
    assert gaps == []
    # 真正未登记的新元素技仍然要报缺口
    fake = {"spirits": [{"race_id": 1, "skills": [
        {"category": "元素技", "skill_id": 509999, "name": "测试元素技", "desc": "转化"}]}]}
    found = model_sync.element_gaps_of(fake["spirits"][0], known, ())
    assert [item["skill_id"] for item in found] == [509999]


def test_api_element_skills_modeled_flags():
    from aoqi_sim.webserver import _element_skills

    class _Sim(object):
        def __init__(self, src):
            self._src = src

        def src(self):
            return self._src

    src = {
        "dictionary": {
            "7688": {"raceId": 7688, "groupRaceId": 0, "orgName": "卡拉", "transformSkillNo": 507688},
            "7788": {"raceId": 7788, "groupRaceId": 0, "orgName": "启", "transformSkillNo": 507788},
            "7390": {"raceId": 7390, "groupRaceId": 0, "orgName": "亚咪", "transformSkillNo": 507390},
            "7100": {"raceId": 7100, "groupRaceId": 0, "orgName": "未知", "transformSkillNo": 509999},
        },
        "skills": {"507688": {"name": "灵初卡拉元素技"},
                   "507788": {"name": "灵初启元素技"},
                   "507390": {"name": "灵初亚咪幻元技"}},
        "transform_skills": {
            507688: _transform(507688, 0, "28"),
            507788: _transform(507788, 0, "25"),
            507390: {"id": 507390, "name": "灵初亚咪幻元技", "desc": "", "type": 2,
                     "effects": ["SELF_RACE_TYPE:21:SELF:"], "attributes": ["21", "22"]},
            509999: _transform(509999, 0, "27"),
        },
    }
    out = _element_skills(_Sim(src))
    rows = {row["id"]: row for row in out["skills"]}
    assert rows[507688]["modeled"] is True
    assert rows[507788]["modeled"] is True
    assert rows[509999]["modeled"] is False
    self_rows = {row["id"]: row for row in out["self_skills"]}
    assert self_rows[507390]["modeled"] is True
