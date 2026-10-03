import pytest

from aoqi_sim.damage import (attack_kind, check_events, damage, extract_events, skill_multiplier)
from damage_check_main import parse_rate, parse_swap
from aoqi_sim.sources import apply_swaps, pets_from_messages
from aoqi_client.panel import PanelError


def test_skill_multiplier():
    assert skill_multiplier("攻击1位精灵，造成200%攻击伤害；出手后……") == 2.0
    assert skill_multiplier("攻击1位精灵，造成666%攻击伤害") == 6.66
    assert skill_multiplier("攻击1位精灵，造成100%伤害") == 1.0
    assert skill_multiplier("令横排精灵合计受到自身300%双攻最大值的毁灭伤害，造成200%伤害") is None
    assert skill_multiplier("请以挑战规则描述为准") is None


def test_damage_matches_observed_slope():
    """神运死令：100% 技能、双方英雄技（伤害提升 25%、受伤减少 20%）按加法合并时斜率为 1.05。"""
    base = damage(649534, 405794, 1.0, 0.25, 0.2)
    assert round(base) == 255927
    assert round(damage(749534, 405794, 1.0, 0.25, 0.2) - base) == 105000


def test_attack_kind():
    assert attack_kind({"超物攻": 2, "超魔攻": 1}) == "物"
    assert attack_kind({"超物攻": 1, "超魔攻": 2}) == "魔"
    assert attack_kind({"超物攻": 1, "超魔攻": 1}) is None and attack_kind(None) is None


def action(index, src, skill, targets):
    return {"index": index, "kind": "skill", "reported_round_number": 1, "skill_id": skill,
            "source": {"team_id": src[0], "fighter_id": src[1]},
            "targets": [{"team_id": t[0], "fighter_id": t[1], "critical": t[2], "block": False,
                         "immunity": False, "raw": {"tn": t[3]}} for t in targets]}


def test_extract_events_sums_hp_and_shield():
    battle = {"actions": [
        action(1, (1, 5), 206002, [(0, 9, False, {"att_hps": "-100", "att_shps": "-50"}),
                                   (0, 8, False, {"ahp": 1})]),
        {"index": 2, "kind": "representer_event", "source": None, "targets": []}]}
    events = extract_events(battle)
    assert len(events) == 1 and events[0]["actual"] == 150 and events[0]["target"] == (0, 9)


def test_extract_events_sums_multisegment_damage_and_marks_capped_hits():
    battle = {"actions": [action(1, (1, 5), 206002, [
        (0, 9, False, {"att_hps": "-100,-200", "att_shps": "0", "ahp": 1000, "ashp": 0}),
        (0, 8, False, {"att_hps": "0", "att_shps": "-200", "ahp": 1000, "ashp": 0}),
        (0, 7, False, {"att_hps": "-50,-50", "att_shps": "0", "ahp": 0, "ashp": 0}),
    ])]}
    events = extract_events(battle)
    assert [ev["actual"] for ev in events] == [300, 200, 100]
    assert [ev["capped"] for ev in events] == [None, "灵盾破碎无溢出", "击杀截断"]
    units = {(1, 5): {"stats": {"超物攻": 600}, "kind": "物"},
             (0, 9): {"stats": {"超物防": 100}, "kind": "物"},
             (0, 8): {"stats": {"超物防": 100}, "kind": "物"},
             (0, 7): {"stats": {"超物防": 100}, "kind": "物"}}
    rows, _ = check_events(events[1:], units, {"206002": 1.0}, {})
    assert [row["status"] for row in rows] == ["skipped", "skipped"]
    assert [row["reason"] for row in rows] == ["灵盾破碎无溢出（只能当下限）", "击杀截断（只能当下限）"]


def test_check_events_calibrates_then_predicts_other_targets():
    units = {(1, 5): {"name": "敌", "stats": None, "kind": "魔"},
             (0, 1): {"name": "甲", "stats": {"超物攻": 1, "超魔攻": 2, "超物防": 1, "超魔防": 405794}, "kind": "魔"},
             (0, 2): {"name": "乙", "stats": {"超物攻": 1, "超魔攻": 2, "超物防": 1, "超魔防": 265062}, "kind": "魔"}}
    rates = {1: {"damage_up": 0.25}, 0: {"damage_taken_down": 0.2}}
    events = [
        {"index": 1, "round": 1, "skill_id": 206002, "attacker": (1, 5), "target": (0, 1), "critical": False,
         "block": False, "immunity": False, "actual": 255927.0},
        {"index": 2, "round": 1, "skill_id": 206002, "attacker": (1, 5), "target": (0, 2), "critical": False,
         "block": False, "immunity": False, "actual": 403696.0},
        {"index": 3, "round": 1, "skill_id": 206002, "attacker": (1, 5), "target": (0, 2), "critical": True,
         "block": False, "immunity": False, "actual": 814787.0},
        {"index": 4, "round": 1, "skill_id": 206002, "attacker": (1, 5), "target": (0, 2), "critical": False,
         "block": True, "immunity": False, "actual": 1.0},
        {"index": 5, "round": 1, "skill_id": 999, "attacker": (1, 5), "target": (0, 2), "critical": False,
         "block": False, "immunity": False, "actual": 1.0},
    ]
    rows, summary = check_events(events, units, {"206002": 1.0, "999": None}, rates)
    assert [r["status"] for r in rows] == ["calibrate", "predicted", "critical_ratio", "skipped", "skipped"]
    assert rows[0]["attack"] == pytest.approx(649534, abs=1)
    assert rows[1]["ratio"] == pytest.approx(1.0, abs=1e-5)
    assert rows[2]["ratio"] == pytest.approx(1.0092, abs=1e-3)
    assert summary["counts"]["skipped"] == 2 and summary["within_0_1pct"] == 1


def test_check_events_keeps_both_kinds_when_unknown():
    units = {(1, 5): {"name": "敌", "stats": None, "kind": None},
             (0, 1): {"name": "甲", "stats": {"超物攻": 0, "超魔攻": 0, "超物防": 100, "超魔防": 300}, "kind": None}}
    ev = {"index": 1, "round": 1, "skill_id": 1, "attacker": (1, 5), "target": (0, 1), "critical": False,
          "block": False, "immunity": False, "actual": 50.0}
    rows, _ = check_events([ev], units, {"1": 1.0}, {})
    assert rows[0]["status"] == "calibrate" and rows[0]["kind_assumed"] == "未定"


def test_swaps_and_message_pets():
    raw = {"id": 1120, "sgs": "71:6:71#78:6:78#70:6:80"}
    assert apply_swaps(raw, [(1120, "78:6:78", "63:6:63"), (9, "x", "y")])["sgs"] == "71:6:71#63:6:63#70:6:80"
    assert raw["sgs"] == "71:6:71#78:6:78#70:6:80"
    with pytest.raises(PanelError):
        apply_swaps(raw, [(1120, "88:6:79", "87:6:79")])
    msgs = [{"_cmd": "2_1_10", "pl": [{"id": 1, "fp": "a"}]},
            {"_cmd": "2_1_1", "pl": [{"sppl": {"id": 2, "fp": "b"}}, "x"]}, "坏"]
    assert set(pets_from_messages(msgs)) == {1, 2}
    assert parse_swap("1120:78:6:78=63:6:63") == (1120, "78:6:78", "63:6:63")
    assert parse_rate("1:0.4") == (1, 0.4)
