# -*- coding: utf-8 -*-
"""新增回归测试：23 场修复的 5 项。"""
import copy
import json
import os

import pytest

from aoqi_sim import effects, engine as engine_mod
from aoqi_sim.carry import carry_kind
from aoqi_sim.effects import validate_effect
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS = load_dir(os.path.join(ROOT, "plugins"))


def _minimal_input(units, scene=None):
    base = {"version": 1, "units": units, "heroes": {"0": None, "1": None},
            "scene": {"seed": 0, "max_rounds": 5, "challenger": 0, "pvp": True,
                      "arena_adjust": False, "elite_hunt": False,
                      "plugins": {"0": [], "1": []}, "handlers": {"0": [], "1": []},
                      "active_psychic": {"0": None, "1": None}, "rules": {},
                      "lineup": None, "resources": {"0": {}, "1": {}},
                      "restraint": None, "formation_affix": {"0": None, "1": None},
                      "stop_on_unsupported": False}}
    if scene:
        base["scene"].update(scene)
    return base


def _unit(uid, team, race, slot, hp=1000000, skills=(100001, 200001), plugins=(), relation=None):
    return {"uid": uid, "team": team, "fighter_id": int(uid.split(":")[1]), "race_id": race,
            "element": None, "name": uid, "slot": slot,
            "panel": {"生命": hp, "速度": 1000, "超物攻": 100000, "超魔攻": 100000,
                      "超物防": 50000, "超魔防": 50000, "暴击率": 0.1, "防暴率": 0.1,
                      "命中率": 1.0, "闪避率": 0.1, "破击率": 0.3, "格挡率": 0.9,
                      "强化之力": 100, "抵抗之力": 100, "起始气势": 30},
            "skills": {"normal": {"id": skills[0], "multiplier": 1.0, "count": 1, "clauses": []},
                       "ultimate": {"id": skills[1], "multiplier": 2.0, "count": 1, "clauses": []}},
            "relation": relation, "plugins": list(plugins), "tags": [], "initial": None}


# ---------------------------------------------------------------- Fix 5（B6）
def test_free_slot_default_keeps_first_free():
    inp = _minimal_input([_unit("0:1", 0, 100, 0), _unit("0:2", 0, 101, 1),
                          _unit("1:1", 1, 100, 0)])
    eng = Engine(copy.deepcopy(inp), PLUGINS)
    eng.begin()
    assert eng._free_slot(0) == 2


def test_free_slot_start_slot_wraps_from_owner_plus_one():
    units = [_unit("0:%d" % (i + 1), 0, 100 + i, i) for i in range(3)]
    inp = _minimal_input(units + [_unit("1:1", 1, 100, 0)])
    eng = Engine(copy.deepcopy(inp), PLUGINS)
    eng.begin()
    # 本体 slot 0，1/2 已占 → 从 1 起：1 占、2 占、3 空
    assert eng._free_slot(0, start_slot=0) == 3
    # 本体 slot 2（最后一个），3..8 全空 → 取 3
    assert eng._free_slot(0, start_slot=2) == 3
    # 本体 slot 8 → 回绕到 0，但 0 已占 → 9%9=0 占，1 占，2 占 → 3
    assert eng._free_slot(0, start_slot=8) == 3


def test_free_slot_full_board_returns_none():
    units = [_unit("0:%d" % (i + 1), 0, 100 + i, i) for i in range(9)]
    inp = _minimal_input(units + [_unit("1:1", 1, 100, 0)])
    eng = Engine(copy.deepcopy(inp), PLUGINS)
    eng.begin()
    assert eng._free_slot(0, start_slot=0) is None


# ---------------------------------------------------------------- Fix 3（E）
def test_consume_on_owner_only_accepts_owner():
    assert validate_effect({"effect": "减层", "name": "x", "on": "owner"}, "t")
    assert validate_effect({"effect": "消耗状态", "name": "x", "on": "owner"}, "t")
    with pytest.raises(Exception):
        validate_effect({"effect": "减层", "name": "x", "on": "enemy"}, "t")
    with pytest.raises(Exception):
        validate_effect({"effect": "消耗状态", "name": "x", "on": "target"}, "t")


def test_consume_targets_helper_switches_to_owner():
    class _Owner:
        uid = "0:7"

    class _Ctx(dict):
        pass

    ctx = {"owner": _Owner()}
    assert effects._consume_targets({"on": "owner"}, ["1:1", "1:2"], ctx) == ["0:7"]
    assert effects._consume_targets({}, ["1:1", "1:2"], ctx) == ["1:1", "1:2"]
    assert effects._consume_targets({"on": "owner"}, ["1:1"], {}) == ["1:1"]


def test_four_entry_plugins_declare_on_owner():
    for name in ("裂空炎狱", "终暗之力", "力量之王", "回春仙丹"):
        path = os.path.join(ROOT, "plugins", "entries", name + ".json")
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        found = [eff for trig in data["triggers"] for eff in trig["do"]
                 if eff.get("effect") in ("减层", "消耗状态")]
        assert found, name
        assert all(eff.get("on") == "owner" for eff in found), name


def test_rift_flame_consumes_owner_stack_after_single_action():
    """Fix 3 行为锁：[裂空炎狱] 1 层在行动者第 1 次出手结算后耗尽自身层数，第 2 次出手不再触发。"""
    from aoqi_sim.status import Status

    a = _unit("0:1", 0, 100, 0, hp=5000000)
    b = _unit("1:1", 1, 100, 0, hp=50000000)
    eng = Engine(_minimal_input([a, b]), PLUGINS)
    eng.begin()
    eng.add_status("0:1", Status("裂空炎狱", "测试", tags=("灵初", "正面"), stacks=1, max_stacks=1), "测试")
    assert eng.statuses.stacks("0:1", "裂空炎狱") == 1
    u = eng.units["0:1"]
    skill = u.spec["skills"]["normal"]
    eng.execute(u, "normal", skill)
    assert eng.statuses.stacks("0:1", "裂空炎狱") == 0
    hits_after_1 = [e for e in eng.log if e.get("type") == "伤害" and e.get("source") == "插件 词条:裂空炎狱"]
    assert len(hits_after_1) == 1
    eng.execute(u, "normal", skill)
    hits_after_2 = [e for e in eng.log if e.get("type") == "伤害" and e.get("source") == "插件 词条:裂空炎狱"]
    assert len(hits_after_2) == 1


# ---------------------------------------------------------------- Fix 2（S）
def _supply_unit(uid, team, slot, hp):
    unit = _unit(uid, team, 100, slot, hp=hp)
    unit["skills"] = {"normal": {"id": 100001, "multiplier": 1.0, "count": 1, "clauses": []},
                     "ultimate": {"id": 200001, "multiplier": 2.0, "count": 1, "clauses": []}}
    return unit


def _supply_plugin(name, params):
    return {"id": "测试:生命补给", "name": "测试", "status": "待验证",
            "triggers": [{"when": "大回合开始", "if": {"owner.alive": True}, "target": "自身",
                          "do": [{"effect": "加状态", "name": name, "params": params, "charges": 1}]}]}


def test_life_supply_revives_dead_owner_at_round_start():
    """[生命补给] 在下一大回合开始时按面板/定值复活阵亡持有者（Fix 2）。"""
    from aoqi_sim.status import Status

    inp = _minimal_input([_supply_unit("0:1", 0, 0, 1000000), _supply_unit("0:2", 0, 1, 2000000),
                          _supply_unit("1:1", 1, 0, 1000000)])
    eng = Engine(copy.deepcopy(inp), PLUGINS)
    eng.begin()
    t_rate = eng.units["0:1"]
    t_fixed = eng.units["0:2"]
    eng.add_status("0:1", Status("生命补给", "测试", params={"rate": 0.25}), "测试")
    eng.add_status("0:2", Status("生命补给", "测试", params={"value": 1000000}), "测试")
    t_rate.alive = False
    t_rate.hp = 0
    t_fixed.alive = False
    t_fixed.hp = 0
    eng.begin_round(2)
    assert t_rate.alive is True and t_rate.hp == 250000          # floor(面板 1,000,000 × 25%)
    assert t_fixed.alive is True and t_fixed.hp == 1000000       # 定值 1,000,000
    assert not eng.statuses.has("0:1", "生命补给")
    assert not eng.statuses.has("0:2", "生命补给")


def test_vigour_supply_does_not_revive():
    """[气势补给] 仍只对存活单位生效（Fix 2 的分野）。"""
    from aoqi_sim.status import Status

    inp = _minimal_input([_supply_unit("0:1", 0, 0, 1000000), _supply_unit("1:1", 1, 0, 1000000)])
    eng = Engine(copy.deepcopy(inp), PLUGINS)
    eng.begin()
    target = eng.units["0:1"]
    eng.add_status("0:1", Status("气势补给", "测试", params={"value": 50}), "测试")
    target.alive = False
    target.hp = 0
    before = target.vigour
    eng.begin_round(2)
    assert target.alive is False
    assert target.vigour == before


# ---------------------------------------------------------------- Fix 1（B1）
def test_restore_cppl_carries_signature_and_guards():
    """Fix 1 的入口在无匹配时必须是纯 no-op（不抛、不改）。"""
    from aoqi_sim import inputs

    warnings = []
    units = [{"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 7588, "slot": 0}]
    placed = {1: units[0]}
    progressions = {}
    inputs._restore_cppl_carries({}, placed, {}, units, progressions, warnings)
    assert "summon" not in units[0]
    assert progressions == {}
    assert warnings == []


# ---------------------------------------------------------------- Fix 1（B1）端到端
def test_from_formation_restores_cppl_almighty_summon(tmp_path):
    """Fix 1：roster.raw.cppl 指向天觉召唤时，from_formation 会挂上 owner['summon']。

    用最小图鉴/养成桩：只要求 `carry_kind` 认得 7588 → 7574，面板算不出来时安全回退（panel=None）。
    """
    from aoqi_sim import inputs

    # 直接桩掉外部依赖，测的是「读 cppl → 判天觉 → attach_carry」这条链
    src = {
        "skills": {},                                   # skill_entry 会查技能表
        "dictionary": {"7588": {"raceId": 7588, "groupRaceId": 0, "name": "路因加德"},
                       "7574": {"raceId": 7574, "groupRaceId": 7573, "name": "终湮灵",
                                "norSkillNo": 107574, "ultSkillNo": 207574}},
        "carry": [{"type": "天觉召唤", "type_id": "8", "carriers": [7588], "carried": [7574],
                   "carrier_bases": [7588], "carried_bases": [7573], "desc": "", "gimmick": ""}],
    }
    roster_pet = {"instance_id": 2207, "race_id": 7588, "name": "星光入怀·路因加德",
                  "raw": {"cppl": {"id": 2203, "r": 7574, "n": "逆时空·终湮灵"}}}
    owner = {"uid": "0:2207", "team": 0, "fighter_id": 2207, "race_id": 7588, "slot": 0,
             "relation": None, "plugins": [], "tags": [], "initial": None}
    units, placed, progressions, warnings = [], {}, {}, []
    units.append(owner)
    placed[2207] = owner
    pet_of_instance = {2207: roster_pet}
    monkey = pytest.MonkeyPatch()
    monkey.setattr(inputs, "panel_from_raw", lambda s, r: (_ for _ in ()).throw(ValueError("没 cfg")))
    monkey.setattr("aoqi_sim.lineup._fill_attack_kind", lambda s, u: None)
    try:
        inputs._restore_cppl_carries(src, placed, pet_of_instance, units, progressions, warnings)
    finally:
        monkey.undo()
    assert owner.get("summon") is not None
    assert owner["summon"]["uid"] == "0:2203"
    assert owner["summon"]["race_id"] == 7574
    assert owner["summon"]["relation"]["kind"] == "天觉契约"
    assert progressions.get("0:2203") is not None
    assert any("恢复天觉召唤" in w for w in warnings)


def test_from_formation_cppl_does_not_override_explicit_carry():
    """显式 ar=2（阵型代码写了携带）优先，cppl 不覆盖。"""
    from aoqi_sim import inputs

    src = {"skills": {}, "dictionary": {"7588": {"raceId": 7588}, "7574": {"raceId": 7574}}}
    explicit = {"uid": "0:existing", "race_id": 7574}
    owner = {"uid": "0:2207", "team": 0, "fighter_id": 2207, "race_id": 7588, "slot": 0,
             "relation": None, "summon": explicit}
    units, placed, progressions, warnings = [owner], {2207: owner}, {}, []
    pet_of_instance = {2207: {"instance_id": 2207, "raw": {"cppl": {"id": 2203, "r": 7574}}}}
    inputs._restore_cppl_carries(src, placed, pet_of_instance, units, progressions, warnings)
    assert owner["summon"] is explicit


def test_from_formation_cppl_ignores_book_spirit():
    """书灵（carry_kind != 天觉召唤）一律不动（最小风险）。"""
    from aoqi_sim import inputs

    src = {"skills": {}, "dictionary": {"6769": {"raceId": 6769}, "7346": {"raceId": 7346}},
           "carry": [{"type": "书灵", "type_id": "16", "carriers": [6769], "carried": [7346],
                      "carrier_bases": [6764], "carried_bases": [7346], "desc": "", "gimmick": ""}]}
    owner = {"uid": "0:1938", "team": 0, "fighter_id": 1938, "race_id": 6769, "slot": 0,
             "relation": None}
    units, placed, progressions, warnings = [owner], {1938: owner}, {}, []
    pet_of_instance = {1938: {"instance_id": 1938, "raw": {"cppl": {"id": 9999, "r": 7346}}}}
    inputs._restore_cppl_carries(src, placed, pet_of_instance, units, progressions, warnings)
    assert "summon" not in owner


# ---------------------------------------------------------------- Fix 4（H）
def test_run_engine_on_sample_passes_handler_races(monkeypatch):
    """Fix 4：pvp_calibration 必须把完整 handler_races 传给 pvp_input（与生产路径同口径）。"""
    from aoqi_sim import pvp_calibration as pc
    from aoqi_sim.handlers import load_handlers

    captured = {}

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop-here")                  # 用异常短路，只验传参

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr(pc, "load_roster", lambda path: {"pets": []})
    sample = {"attacker_formation_code": "AQx=LEGEND", "scene": "arena",
              "attacker_roster_path": "dummy.json",
              "defender": {"cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "records": {}}}
    with pytest.raises(pc.EngineUnavailable, match="stop-here"):
        pc.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, presets={}, seeds=(0,))
    expected = set(load_handlers())
    assert captured.get("handler_races") == expected
    assert 6986 in captured["handler_races"] and 6362 in captured["handler_races"]
