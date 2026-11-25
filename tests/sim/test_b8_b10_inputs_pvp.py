"""B8/B9/B10 与真实 PVP 校准的定向回归（2026-11-25，Phase 2）。

覆盖：
- B9：战报 `trl` 里出现、`cts` 未登记的单位（cts 外单位）——只登记与归类，不补 raceId/面板；
- B10：7588/7580 龙化「第 2、3 大回合开始时」触发、阵亡后原地复活到「100% 基础生命值上限」、
  天觉契约精灵随龙化复活；R1/R4 不触发；无基础生命时不复活且报告；
- 胜负基准 3 场报错的根因（引擎事件上限 20000）与 `effective_max_events` 修复；
- `inputs.dragon_revive_base_hp` 把战报 R2/R3 复活读数写成 `base_hp`。
"""
import copy

from aoqi_client.battle_report import _unknown_report_units
from aoqi_sim.carry_runtime import PSYCHIC_TEXT, SUMMON_TEXT
from aoqi_sim.engine import Engine, MAX_EVENTS
from aoqi_sim.inputs import dragon_revive_base_hp
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


DRAGON_FORM = 7589


def _dragon_owner(panel=True, base_hp=None, initial=None):
    """7588/7580 风格的龙尊主人：超级英雄 5 万 + 通灵技（第 2/3 大回合龙化）。"""
    unit = make_unit(0, 1, 0, hp=3013044, tags=["龙尊"])
    unit["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点",
                        "summon": SUMMON_TEXT, "psychic": PSYCHIC_TEXT, "form": DRAGON_FORM}
    unit["form_skills"] = {"normal": {"id": 107589, "multiplier": 3, "count": 3},
                           "ultimate": {"id": 207589, "multiplier": 3, "count": 3}}
    if not panel:
        unit["panel"] = {}
    if base_hp is not None:
        unit["base_hp"] = base_hp
    if initial is not None:
        unit["initial"] = initial
    return unit


def _summon_child(base_hp=None, panel=False):
    """战报里已有的天觉契约精灵（relation 已建立，不再走 create_summon）。"""
    unit = make_unit(0, 2, 8, hp=10556126)
    unit["relation"] = {"kind": "天觉契约", "owner": "0:1"}
    unit["initial"] = {"max_hp": 10556126, "hp": 10556126, "vigour": 130}
    if not panel:
        unit["panel"] = {}
    if base_hp is not None:
        unit["base_hp"] = base_hp
    return unit


def _engine(*units):
    return Engine(make_input(list(units) + [make_unit(1, 90, 0, hp=10**9)]), {},
                  handlers={}, scene_handlers={})


# ---------------------------------------------------------------- B10 龙化复活

def test_dragon_round_revives_dead_owner_to_base_hp():
    """1:2288 口径：面板缺失时用战报 R2 复活读数 2,913,044，不是开战上限 3,013,044。"""
    u = _dragon_owner(panel=False, base_hp=2913044,
                      initial={"max_hp": 3013044, "hp": 3013044, "vigour": 130})
    e = _engine(u)
    e.begin()
    assert e.units["0:1"].alive
    e.units["0:1"].hp, e.units["0:1"].alive = 0, False
    e.begin_round(2)
    assert e.units["0:1"].alive
    assert e.units["0:1"].hp == 2913044
    assert e.statuses.has("0:1", "龙形态")
    assert e.statuses.has("0:1", "抢占先机")
    assert e.skill_for(e.units["0:1"], "normal")["id"] == 107589
    assert any(entry.get("type") == "龙化复活" and entry.get("unit") == "0:1"
               for entry in e.log)


def test_dragon_round_revives_dead_summon_child_to_base_hp():
    """1:2332 口径：天觉阵亡后 R2 原地复活到 4,132,451（基础生命值上限），不是开战 10,556,126。"""
    e = _engine(_dragon_owner(base_hp=2913044), _summon_child(base_hp=4132451))
    e.begin()
    child = e.units["0:2"]
    child.hp, child.alive = 0, False
    e.begin_round(2)
    assert child.alive and child.hp == 4132451
    assert any(entry.get("type") == "龙化复活" and entry.get("unit") == "0:2"
               for entry in e.log)


def test_dragon_round_without_base_hp_keeps_owner_dead_and_reports():
    """没有任何基础生命来源时不复活，也不把[龙形态]挂到尸体上。"""
    u = _dragon_owner(panel=False,
                      initial={"max_hp": 3013044, "hp": 3013044, "vigour": 130,
                               "computed": True})
    u["almighty"] = dict(u["almighty"], hero=None)
    e = _engine(u)
    e.begin()
    e.units["0:1"].hp, e.units["0:1"].alive = 0, False
    e.begin_round(2)
    assert not e.units["0:1"].alive
    assert not e.statuses.has("0:1", "龙形态")
    assert any("龙化复活未执行" in item["message"] for item in e.unsupported_list)


def test_dragon_round_two_and_three_only():
    """R1 与 R4 不触发龙化（官方原文只写第 2、3 个大回合）。"""
    e = _engine(_dragon_owner(panel=False, base_hp=2913044,
                              initial={"max_hp": 3013044, "hp": 3013044, "vigour": 130}))
    e.begin()
    e.begin_round(1)
    assert not e.statuses.has("0:1", "龙形态")
    e.begin_round(2)
    assert e.statuses.has("0:1", "龙形态")
    e.units["0:1"].hp, e.units["0:1"].alive = 0, False
    e.begin_round(4)
    assert not e.units["0:1"].alive


def test_dragon_revive_uses_snapshot_minus_bonus_when_no_base_hp():
    """没有战报复活读数时退回「开战上限 − 开战固定生命加成」（2,963,044 = 3,013,044 − 5 万）。"""
    u = _dragon_owner(panel=False, initial={"max_hp": 3013044, "hp": 3013044, "vigour": 130})
    e = _engine(u)
    e.begin()
    e.units["0:1"].hp, e.units["0:1"].alive = 0, False
    e.begin_round(2)
    assert e.units["0:1"].alive
    assert e.units["0:1"].hp == 3013044 - 50000


def test_dragon_round_clears_no_heal_and_decay_on_dead_owner():
    """阵亡主人也要先解除无法回血/[疗愈衰减]，否则复活会被衰减扣。"""
    u = _dragon_owner(panel=False, base_hp=2913044,
                      initial={"max_hp": 3013044, "hp": 3013044, "vigour": 130})
    e = _engine(u)
    e.begin()
    e.units["0:1"].hp, e.units["0:1"].alive = 0, False
    e.add_status("0:1", Status("无法回血", "测试", params={"no_heal": True}), "测试")
    e.add_status("0:1", Status("疗愈衰减", "测试", params={"amount": 50000}), "测试")
    e.begin_round(2)
    assert e.units["0:1"].hp == 2913044
    assert not e.statuses.has("0:1", "疗愈衰减")
    assert not e.statuses.has("0:1", "无法回血")


# ---------------------------------------------------------------- B9 cts 外单位

def _action(index, kind, targets, buffer_id=None):
    return {"index": index, "kind": kind, "execute_buffer_id": buffer_id, "targets": targets}


def _fighter(team, fid, hp):
    return {"kind": "fighter", "team_id": team, "fighter_id": fid, "reported_hp": hp}


def _representer(buffer_id):
    return {"kind": "representer", "raw": {"tn": {"rl": [{"pbid": buffer_id}]}}}


def test_unknown_report_units_registers_cts_extra_unit():
    """11-25-13-22 的 1:2266：cts 没有、trl 里有、报告生命恒 0、只在资源条记录出现。"""
    fighters = [{"team_id": 1, "fighter_id": 2255}, {"team_id": 1, "fighter_id": 2332},
                {"team_id": 0, "fighter_id": 2208}, {"team_id": 0, "fighter_id": 2209}]
    actions = [
        _action(13, "skill", [_fighter(1, 2332, 0), _fighter(1, 2266, 0),
                              _representer(220486)]),
        _action(33, "representer_event", [_fighter(1, 2255, 678774), _fighter(1, 2266, 0)],
                buffer_id=220486),
        _action(42, "skill", [_fighter(0, 2209, 2403949), _fighter(1, 2266, 0)]),
    ]
    out = _unknown_report_units(fighters, actions)
    assert len(out) == 1
    entry = out[0]
    assert entry["uid"] == "1:2266" and entry["team_id"] == 1
    assert entry["records"] == [13, 33, 42]
    assert entry["count"] == 3 and entry["first_record"] == 13 and entry["last_record"] == 42
    assert entry["hp_always_zero"] is True
    assert entry["execute_buffer_ids"] == [220486]
    assert entry["representer_buff_ids"] == [220486]
    assert "通灵师形态" in entry["suspected_kind"]
    # 不伪造 raceId/面板：结构里没有这两个字段
    assert "race_id" not in entry and "panel" not in entry


def test_unknown_report_units_ignores_known_fighters():
    """正常单位（cts 已登记）不产生任何 cts 外单位记录。"""
    fighters = [{"team_id": 0, "fighter_id": 1}, {"team_id": 1, "fighter_id": 2}]
    actions = [_action(1, "skill", [_fighter(0, 1, 0), _fighter(1, 2, 100)])]
    assert _unknown_report_units(fighters, actions) == []


def test_unknown_report_units_hp_not_zero_is_unknown_kind():
    """有非 0 报告生命的 cts 外单位只写「未知」，不归到形态/载体。"""
    actions = [_action(5, "skill", [_fighter(1, 99, 1234)])]
    out = _unknown_report_units([], actions)
    assert len(out) == 1
    assert out[0]["hp_always_zero"] is False
    assert out[0]["suspected_kind"].startswith("未知")


# ---------------------------------------------------------------- B10 inputs 复活读数

def test_dragon_revive_base_hp_extracts_r2_readings():
    """只认「前一读数 0、本读数 > 0、大回合 2/3」，且只对龙化单位生效。"""
    units = [{"uid": "0:1", "almighty": {"psychic": PSYCHIC_TEXT}},
             {"uid": "0:2", "relation": {"kind": "天觉契约", "owner": "0:1"}},
             {"uid": "0:3", "almighty": None, "relation": None}]
    battle = {"actions": [
        {"index": 13, "reported_round_number": 1,
         "targets": [_fighter(0, 2, 0)]},
        {"index": 25, "reported_round_number": 1,
         "targets": [_fighter(0, 1, 0)]},
        {"index": 46, "reported_round_number": 2,
         "targets": [_fighter(0, 1, 2913044), _fighter(0, 3, 999)]},
        {"index": 47, "reported_round_number": 2,
         "targets": [_fighter(0, 2, 4132451)]},
    ]}
    out = dragon_revive_base_hp(battle, units)
    assert out["0:1"] == {"hp": 2913044, "record": 46, "round": 2}
    assert out["0:2"] == {"hp": 4132451, "record": 47, "round": 2}
    assert "0:3" not in out                      # 非龙化单位不提取


def test_dragon_revive_base_hp_ignores_r1_and_r4():
    """R1/R4 的 0 → 正读数不是龙化复活（可能是别的复生），不写 base_hp。"""
    units = [{"uid": "0:1", "almighty": {"psychic": PSYCHIC_TEXT}}]
    battle = {"actions": [
        {"index": 3, "reported_round_number": 1, "targets": [_fighter(0, 1, 0)]},
        {"index": 4, "reported_round_number": 1, "targets": [_fighter(0, 1, 500)]},
        {"index": 9, "reported_round_number": 4, "targets": [_fighter(0, 1, 0)]},
        {"index": 10, "reported_round_number": 4, "targets": [_fighter(0, 1, 700)]},
    ]}
    assert dragon_revive_base_hp(battle, units) == {}


# ---------------------------------------------------------------- 胜负基准事件上限

def _benchmark_tool():
    import importlib
    import os
    import sys
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, os.path.join(root, "tools"))
    try:
        return importlib.import_module("winrate_benchmark")
    finally:
        sys.path.pop(0)


def test_effective_max_events_scales_with_rounds():
    """3 场报错根因：默认 20000 不够打满 100 回合；显式值完全尊重。"""
    tool = _benchmark_tool()
    assert tool.effective_max_events(1234, 100) == 1234
    assert tool.effective_max_events(None, 100) == max(MAX_EVENTS, 400000)
    assert tool.effective_max_events(None, 1) == MAX_EVENTS
    assert tool.effective_max_events(None, 0) == MAX_EVENTS

