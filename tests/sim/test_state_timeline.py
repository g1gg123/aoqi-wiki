# -*- coding: utf-8 -*-
"""状态时间线的单元测试（全部合成数据，不读真实战报、不碰网络）。"""
import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim.state_timeline import (compare, merge_reshown,  # noqa: E402
                                     normalize_status_name, render_compare, render_text,
                                     report_timeline, sim_timeline)
from tools.state_timeline import main                              # noqa: E402


# ---------------------------------------------------------------- 合成数据
def fighter(team, fid, name, race, bfs=""):
    """检查结果里的一个初始单位（只给时间线用到的字段）。"""
    raw = {"id": fid, "raceId": race, "name": name}
    if bfs is not None:
        raw["bfs"] = bfs
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": name, "raw": raw}


def item(display_type, buff_id, changeset=None, team=0, fighter_id=None, player_id=None):
    """一条显示串（`display_buffs[].items[]`）。"""
    return {"display_type": display_type, "buff_id": buff_id, "changeset": changeset,
            "team_id": team, "fighter_id": fighter_id, "player_id": player_id,
            "raw": "%s_%s" % (display_type, buff_id)}


def group(phase, *items):
    """一个显示串分组（`display_buffs[]`）。"""
    field = "bd_bfs" if phase == "结算前" else "ad_bfs"
    return {"field": field, "phase": phase, "items": list(items)}


def target(team, fid, *groups, player_id=None, kind="fighter"):
    """行动记录里的一个目标。"""
    return {"kind": kind, "team_id": team, "fighter_id": fid, "player_id": player_id,
            "display_buffs": list(groups), "buffer_effects": []}


def effect(buff_id, kind="生命", value=-100, changeset=1, team=0, fighter_id=10,
           phase="结算后"):
    """一条数值效果（`buffer_effects[]`）。"""
    return {"kind": kind, "buff_id": buff_id, "value": value, "changeset": changeset,
            "team_id": team, "fighter_id": fighter_id, "phase": phase,
            "no_source": buff_id == -1}


def action(index, kind="skill", battle_round=1, player_round=None, team=0, fighter_id=10,
           display_buffs=None, targets=None, effects=None):
    """行动记录：来源的显示串/数值效果 + 各目标的。"""
    return {"index": index, "kind": kind, "reported_round_number": battle_round,
            "reported_player_round_number": player_round,
            "source": {"team_id": team,
                       "fighter_id": fighter_id if kind == "skill" else None,
                       "buffer_effects": list(effects or [])},
            "display_buffs": list(display_buffs or []),
            "targets": list(targets or [])}


def only_status(timeline, unit_key):
    """某个主体唯一的状态。"""
    statuses = timeline["units"][unit_key]["statuses"]
    assert len(statuses) == 1, statuses
    return statuses[0]


# ---------------------------------------------------------------- 战报一侧
def test_initial_state_closed_later():
    battle = {"fighters": [fighter(0, 10, "甲", 5001, bfs="1001"),
                           fighter(1, 20, "乙", 5002)],
              "actions": [action(1, battle_round=2, player_round=2,
                                 targets=[target(0, 10,
                                                 group("结算后",
                                                       item(0, 1001, team=0, fighter_id=10)))])]}
    timeline = report_timeline(battle, catalog={"1001": {"name": "枷锁"}})

    assert timeline["source"] == "report"
    assert timeline["warnings"] == []
    unit = timeline["units"]["0:10"]
    assert unit["name"] == "甲"
    assert unit["race_id"] == 5001
    assert unit["unattributed_effects"] == []
    # 没有开战状态的单位也出现在 units 里，只是状态为空
    assert timeline["units"]["1:20"]["statuses"] == []

    status = only_status(timeline, "0:10")
    assert status["buff_id"] == 1001
    assert status["name"] == "枷锁"
    interval = status["intervals"][0]
    assert interval["start"] == {"record": 0, "round": 0,
                                 "team_turns": {"0": 0, "1": 0},
                                 "phase": "开战", "changeset": None}
    assert interval["end"]["record"] == 1
    assert interval["end"]["round"] == 2
    assert interval["rounds_elapsed"] == 2
    assert interval["team_turns_elapsed"] == {"0": 2, "1": 0}
    assert interval["records_elapsed"] == 1


def test_same_record_before_then_after_gives_zero_length():
    # 结算后的分组写在前面，处理时仍要先处理结算前：得到长度为 0 的区间，而不是反过来
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, battle_round=1, player_round=1,
                                 display_buffs=[group("结算后", item(0, 2002, 2,
                                                                     team=0, fighter_id=10)),
                                                group("结算前", item(1, 2002, 1,
                                                                     team=0, fighter_id=10))])]}
    timeline = report_timeline(battle)
    assert timeline["warnings"] == []

    status = only_status(timeline, "0:10")
    assert len(status["intervals"]) == 1
    interval = status["intervals"][0]
    assert interval["start"]["phase"] == "结算前"
    assert interval["end"]["phase"] == "结算后"
    assert interval["start"]["record"] == 1
    assert interval["end"]["record"] == 1
    assert interval["rounds_elapsed"] == 0
    assert interval["records_elapsed"] == 0
    assert interval["end"] is not None


def test_repeat_appearance_goes_to_refresh():
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, battle_round=1, player_round=1,
                                 display_buffs=[group("结算前", item(1, 3003, 5,
                                                                     team=0, fighter_id=10))]),
                          action(2, battle_round=1, player_round=1,
                                 display_buffs=[group("结算前", item(1, 3003, 9,
                                                                     team=0, fighter_id=10))])]}
    status = only_status(report_timeline(battle), "0:10")
    assert len(status["intervals"]) == 1
    interval = status["intervals"][0]
    assert interval["end"] is None
    assert [entry["record"] for entry in interval["refresh"]] == [2]
    assert interval["refresh"][0]["changeset"] == 9
    assert interval["start"]["record"] == 1


def test_clear_without_appearance_warns():
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, battle_round=2, player_round=1,
                                 display_buffs=[group("结算前", item(0, 4004, 1,
                                                                     team=0, fighter_id=10))])]}
    timeline = report_timeline(battle)
    status = only_status(timeline, "0:10")
    interval = status["intervals"][0]
    assert interval["start"] is None
    assert interval["end"]["record"] == 1
    assert interval["rounds_elapsed"] is None
    assert interval["team_turns_elapsed"] is None
    assert interval["records_elapsed"] is None
    assert len(timeline["warnings"]) == 1
    assert "「甲」的状态 4004 在第 1 条清除，但之前没有出现记录" in timeline["warnings"][0]


def test_player_layer_subject_and_changeset_order():
    # 代表事件的显示串主体是玩家层（fighter_id 为 null）；同一阶段按批次号升序处理
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, kind="representer_event", battle_round=1,
                                 targets=[target(0, None,
                                                 group("结算后",
                                                       item(1, 200077, 1, team=0,
                                                            player_id=361215214),
                                                       item(0, 200077, 2, team=0,
                                                            player_id=361215214)),
                                                 player_id=361215214,
                                                 kind="representer")])]}
    timeline = report_timeline(battle)
    assert timeline["warnings"] == []
    assert "0:None" not in timeline["units"]
    unit = timeline["units"]["0:玩家层"]
    assert unit["name"] == "队伍0玩家层"
    assert unit["race_id"] is None
    interval = only_status(timeline, "0:玩家层")["intervals"][0]
    # 批次号 1 的出现先处理，批次号 2 的清除后处理：同一记录里出现又清除
    assert interval["start"]["changeset"] == 1
    assert interval["end"]["changeset"] == 2
    assert interval["start"]["record"] == interval["end"]["record"] == 1
    assert interval["rounds_elapsed"] == 0


def test_effects_attach_to_open_interval():
    battle = {"fighters": [fighter(0, 10, "甲", 5001, bfs="5005")],
              "actions": [action(1, battle_round=1, player_round=1,
                                 display_buffs=[group("结算后", item(1, 5005, 3,
                                                                     team=0, fighter_id=10))],
                                 effects=[effect(5005, kind="生命", value=-100, changeset=3),
                                          effect(-1, kind="气势", value=5)])]}
    timeline = report_timeline(battle, catalog={"5005": {"name": "护盾"}})
    status = only_status(timeline, "0:10")
    interval = status["intervals"][0]
    assert interval["effects"] == [{"record": 1, "kind": "生命", "value": -100,
                                    "phase": "结算后", "changeset": 3}]
    unattributed = timeline["units"]["0:10"]["unattributed_effects"]
    assert len(unattributed) == 1
    assert unattributed[0]["kind"] == "气势"
    assert unattributed[0]["value"] == 5
    assert unattributed[0]["record"] == 1


def test_effect_without_any_interval_creates_placeholder():
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, battle_round=1, player_round=1,
                                 effects=[effect(6006, kind="灵盾", value=20)])]}
    status = only_status(report_timeline(battle), "0:10")
    assert status["buff_id"] == 6006
    interval = status["intervals"][0]
    assert interval["start"] is None
    assert interval["end"] is None
    assert len(interval["effects"]) == 1
    assert interval["records_elapsed"] is None


def test_team_turn_updated_before_display_strings():
    battle = {"fighters": [fighter(0, 10, "甲", 5001, bfs="7007"),
                           fighter(1, 20, "乙", 5002)],
              "actions": [action(1, battle_round=1, player_round=1),
                          action(2, kind="representer_event", battle_round=1, team=1),
                          action(3, battle_round=3, player_round=2,
                                 targets=[target(0, 10,
                                                 group("结算后", item(0, 7007, team=0,
                                                                      fighter_id=10)))]),
                          action(4, battle_round=3, player_round=1)]}
    timeline = report_timeline(battle)
    interval = only_status(timeline, "0:10")["intervals"][0]
    # 关闭它的是第 3 条记录，处理显示串之前计数已经更新到 2
    assert interval["end"]["record"] == 3
    assert interval["end"]["team_turns"] == {"0": 2, "1": 0}
    assert interval["team_turns_elapsed"] == {"0": 2, "1": 0}

    marks = timeline["turn_marks"]
    assert [mark["record"] for mark in marks] == [1, 2, 3, 4]
    assert marks[0]["team_turns"] == {"0": 1, "1": 0}
    assert marks[1]["team_turns"] == {"0": 1, "1": 0}      # 代表事件不改计数
    assert marks[2]["round"] == 3
    assert marks[3]["team_turns"] == {"0": 2, "1": 0}      # max(2, 1) 不回退


def test_statuses_sorted_by_first_start_record():
    # 先出现的 buffId 排在后面也能按开始记录号排好；没有开始的按 −1 排最前
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, battle_round=1, player_round=1,
                                 display_buffs=[group("结算前", item(1, 20, 1,
                                                                     team=0, fighter_id=10),
                                                      item(0, 10, 2, team=0,
                                                           fighter_id=10))]),
                          action(2, battle_round=2, player_round=2,
                                 display_buffs=[group("结算前", item(1, 30, 3,
                                                                     team=0, fighter_id=10))])]}
    timeline = report_timeline(battle)
    assert [status["buff_id"] for status in timeline["units"]["0:10"]["statuses"]] == [10, 20, 30]


# ---------------------------------------------------------------- 引擎一侧
def test_sim_added_opens_and_other_outcomes_refresh():
    log = [
        {"type": "大回合开始", "round": 1, "seq": 1, "record": 5},
        {"type": "完整回合开始", "team": 0, "team_turn": 1, "round": 1,
         "record": 5, "seq": 2},
        {"type": "状态", "unit": "0:3362", "name": "龙尊权能", "outcome": "added",
         "round": 0, "record": None, "seq": 3},
        {"type": "状态", "unit": "0:3362", "name": "龙尊权能", "outcome": "added",
         "round": 1, "record": 6, "seq": 4},
        {"type": "状态", "unit": "0:3362", "name": "龙尊权能", "outcome": "stacked",
         "round": 1, "record": 6, "seq": 5},
        {"type": "状态结束", "unit": "0:3362", "name": "龙尊权能", "round": 1,
         "record": 7, "seq": 6},
        # 事件没有 round 时沿用最近的大回合号
        {"type": "状态", "unit": "0:1", "name": "无回合事件", "outcome": "added", "seq": 7},
    ]
    timeline = sim_timeline(log)

    assert timeline["source"] == "sim"
    assert timeline["warnings"] == []
    assert timeline["turn_marks"] == [{"record": 5, "round": 1,
                                       "team_turns": {"0": 1, "1": 0}}]
    status = only_status(timeline, "0:3362")
    assert status["buff_id"] is None
    assert status["name"] == "龙尊权能"
    interval = status["intervals"][0]
    assert interval["start"]["record"] is None
    assert interval["start"]["seq"] == 3
    assert interval["start"]["round"] == 0
    assert [entry["outcome"] for entry in interval["refresh"]] == ["added", "stacked"]
    assert interval["end"]["record"] == 7
    assert interval["end"]["seq"] == 6
    assert interval["records_elapsed"] is None
    assert interval["rounds_elapsed"] == 1

    other = only_status(timeline, "0:1")["intervals"][0]
    assert other["start"]["round"] == 1


def test_sim_clear_without_appearance_warns():
    timeline = sim_timeline([{"type": "状态结束", "unit": "1:5", "name": "某状态",
                              "round": 2, "record": 9, "seq": 1}])
    status = only_status(timeline, "1:5")
    assert status["intervals"][0]["start"] is None
    assert status["intervals"][0]["end"]["record"] == 9
    assert len(timeline["warnings"]) == 1
    assert "但之前没有出现记录" in timeline["warnings"][0]


def test_sim_bad_events_are_ignored_without_crash():
    timeline = sim_timeline([{"type": "大回合开始", "round": 2},
                             {"type": "状态", "unit": "0:1", "outcome": "added"},
                             {"type": "别的类型"},
                             "不是事件"])
    assert timeline["units"] == {}
    assert len(timeline["warnings"]) == 1


# ---------------------------------------------------------------- 对照
def interval(start, end):
    """对照用的最小区间：只看 start.record 与 end.record。"""
    return {"start": None if start is None else {"record": start},
            "end": None if end is None else {"record": end}}


def test_compare_four_verdicts_and_skipped_unnamed():
    report_timeline_data = {"units": {
        "0:1": {"statuses": [
            {"buff_id": 1, "name": None, "intervals": [interval(1, 2)]},
            {"buff_id": 2, "name": "甲", "intervals": [interval(1, 3)]},
            {"buff_id": 3, "name": "乙", "intervals": [interval(1, 2)]},
            {"buff_id": 4, "name": "丙", "intervals": [interval(1, 2)]},
        ]},
        "0:2": {"statuses": [{"buff_id": 9, "name": "孤", "intervals": [interval(1, 1)]}]},
    }}
    sim_timeline_data = {"units": {"0:1": {"statuses": [
        {"buff_id": None, "name": "甲", "intervals": [interval(1, 3)]},
        {"buff_id": None, "name": "乙", "intervals": [interval(1, 5)]},
        {"buff_id": None, "name": "丁", "intervals": [interval(2, 3)]},
    ]}}}
    result = compare(report_timeline_data, sim_timeline_data)

    rows = result["rows"]
    assert [row["verdict"] for row in rows] == ["一致", "不同", "只在战报", "只在模拟", "只在战报"]
    assert rows[0]["report"] == interval(1, 3)
    assert rows[0]["sim"] == interval(1, 3)
    assert rows[1]["report"] == interval(1, 2)
    assert rows[1]["sim"] == interval(1, 5)
    assert rows[2]["report"] == interval(1, 2) and rows[2]["sim"] is None
    assert rows[3]["report"] is None and rows[3]["sim"] == interval(2, 3)
    assert result["summary"]["counts"] == {"一致": 1, "不同": 1,
                                           "只在战报": 2, "只在模拟": 1}
    assert result["summary"]["skipped_unnamed"] == 1

    text = render_compare(result)
    assert text.splitlines()[0].startswith("0:1 甲 第 1 个区间：一致")
    assert len(text.splitlines()) == len(rows)


def test_compare_multiple_intervals_align_by_index():
    report_timeline_data = {"units": {"0:1": {"statuses": [
        {"buff_id": 1, "name": "甲", "intervals": [interval(1, 2), interval(3, 4)]},
    ]}}}
    sim_timeline_data = {"units": {"0:1": {"statuses": [
        {"buff_id": None, "name": "甲", "intervals": [interval(1, 2)]},
    ]}}}
    rows = compare(report_timeline_data, sim_timeline_data)["rows"]
    assert [row["verdict"] for row in rows] == ["一致", "只在战报"]
    assert [row["index"] for row in rows] == [0, 1]


@pytest.mark.parametrize("name, buff_id, expected", [
    ("通用-灵力枷锁", 40099, "灵力枷锁"),
    ("通用-连携储备-计数", None, "连携储备"),
    ("神运用-集中横向", 31344, "集中·横向"),
    ("神运用-集中全体-标记并清理", 31875, "集中·全体"),
    ("通用-隐身（大回合移除）", 40275, "隐身"),
    ("通用-隐身（完整回合）-可叠加", 40192, "隐身"),
    ("灵初通用-甲-乙", None, "甲"),
    ("伤害提升", None, "伤害提升"),
    ("无前缀-带横线", None, "无前缀-带横线"),
    (None, 500074, None),
])
def test_normalize_status_name(name, buff_id, expected):
    assert normalize_status_name(name, buff_id) == expected


def test_normalize_prefers_alias_then_report_ids():
    # status.REPORT_BUFF_IDS 反查：40165 → 连携储备（不看官方名）
    assert normalize_status_name("随便什么", 40165) == "连携储备"
    # 显式别名优先，名称缺失也能对上
    assert normalize_status_name(None, 500074, {500074: "灵力枷锁"}) == "灵力枷锁"
    assert normalize_status_name("通用-灵力枷锁", "40099", {40099: "别名"}) == "别名"


def test_compare_normalizes_report_names_and_battle_start():
    report_tl = {"units": {"0:1": {"statuses": [
        {"buff_id": 40099, "name": "通用-灵力枷锁", "intervals": [
            {"start": {"record": 4, "phase": "结算后"}, "end": {"record": 9}}]},
        {"buff_id": 40275, "name": "通用-隐身（大回合移除）", "intervals": [
            {"start": {"record": 0, "round": 0, "phase": "开战"}, "end": {"record": 5}}]},
    ]}}}
    sim_tl = {"units": {"0:1": {"statuses": [
        {"buff_id": None, "name": "灵力枷锁", "intervals": [
            {"start": {"record": 4, "round": 1}, "end": {"record": 9}}]},
        {"buff_id": None, "name": "隐身", "intervals": [
            {"start": {"record": None, "round": 0}, "end": {"record": 5}}]},
    ]}}}
    result = compare(report_tl, sim_tl)
    assert [(row["name"], row["verdict"]) for row in result["rows"]] == [
        ("灵力枷锁", "一致"), ("隐身", "一致")]
    assert result["rows"][0]["report_origins"] == [[40099, "通用-灵力枷锁"]]
    assert "开战 → #5" in render_compare(result)

    # 关掉归一：官方名对不上引擎名
    raw = compare(report_tl, sim_tl, normalize=False)
    assert raw["summary"]["counts"]["一致"] == 0
    # 引擎开战之后才挂上（record 不是 None）不算开战
    sim_tl["units"]["0:1"]["statuses"][1]["intervals"][0]["start"] = {"record": 1, "round": 1}
    assert compare(report_tl, sim_tl)["rows"][1]["verdict"] == "不同"


def test_compare_merged_buffs_sorted_by_start():
    # 两个 buffId 归到同一引擎名时，区间按开始位置排序后再按序号对齐
    report_tl = {"units": {"0:1": {"statuses": [
        {"buff_id": 1, "name": "通用-隐身（完整回合）", "intervals": [interval(8, 9)]},
        {"buff_id": 2, "name": "通用-隐身（大回合移除）", "intervals": [interval(2, 3)]},
    ]}}}
    sim_tl = {"units": {"0:1": {"statuses": [
        {"buff_id": None, "name": "隐身", "intervals": [interval(2, 3), interval(8, 9)]},
    ]}}}
    rows = compare(report_tl, sim_tl)["rows"]
    assert [row["verdict"] for row in rows] == ["一致", "一致"]
    assert rows[0]["report_origins"] == [[1, "通用-隐身（完整回合）"], [2, "通用-隐身（大回合移除）"]]


def test_catalog_missing_or_null_name_is_none():
    battle = {"fighters": [fighter(0, 10, "甲", 5001, bfs="1001")], "actions": []}
    assert only_status(report_timeline(battle), "0:10")["name"] is None
    catalog = {"1001": {"name": None, "desc": None, "layer": "单位", "hidden": True}}
    assert only_status(report_timeline(battle, catalog), "0:10")["name"] is None


# ---------------------------------------------------------------- 文本
def test_render_text_lines_and_only_filter():
    battle = {"fighters": [fighter(0, 10, "甲", 5001, bfs="8008"),
                           fighter(1, 20, "乙", 5002)],
              "actions": [action(1, battle_round=1, player_round=1,
                                 display_buffs=[group("结算前", item(1, 8008, 1,
                                                                     team=0, fighter_id=10))],
                                 effects=[effect(8008)]),
                          action(2, battle_round=2, player_round=2,
                                 targets=[target(0, 10,
                                                 group("结算后", item(0, 8008, 2,
                                                                      team=0, fighter_id=10)))]),
                          action(3, battle_round=2, player_round=2, team=1, fighter_id=20,
                                 display_buffs=[group("结算前", item(1, 9009, 1,
                                                                     team=1, fighter_id=20))])]}
    timeline = report_timeline(battle, catalog={"8008": {"name": "枷锁"}})
    text = render_text(timeline)
    lines = text.splitlines()
    assert lines[0] == "0:10 甲"
    assert lines[1].startswith("  8008 枷锁：#0(R0) 出现 → #2(R2) 清除")
    assert "（期间重复出现 1 次）" in lines[1]
    assert "经过 2 大回合，己方 2/敌方 0 完整回合" in lines[1]
    assert "；数值 1 次" in lines[1]
    assert text.count("战斗结束仍在") == 1
    assert "1:20 乙" in text

    filtered = render_text(timeline, only="枷锁")
    assert filtered.splitlines()[0] == "0:10 甲"
    assert "9009" not in filtered
    assert render_text(timeline, only="9009").splitlines()[0] == "1:20 乙"
    assert render_text(timeline, only="8008").splitlines()[0] == "0:10 甲"
    assert render_text(timeline, only="没有这个") == ""


def test_render_text_player_layer_header_has_no_repeat():
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [action(1, kind="representer_event", battle_round=1,
                                 targets=[target(0, None,
                                                 group("结算后", item(1, 200077, 1, team=0)),
                                                 kind="representer")])]}
    text = render_text(report_timeline(battle))
    assert text.splitlines()[0] == "0:玩家层"


# ---------------------------------------------------------------- 命令行
def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def _simple_inspection():
    battle = {"fighters": [fighter(0, 10, "甲", 5001, bfs="1001"),
                           fighter(1, 20, "乙", 5002)],
              "actions": [action(1, battle_round=1, player_round=1,
                                 display_buffs=[group("结算前", item(1, 2002, 1,
                                                                     team=0, fighter_id=10))],
                                 targets=[target(0, 10,
                                                 group("结算后", item(0, 1001, 2, team=0,
                                                                      fighter_id=10)))])]}
    return {"battles": [battle]}


def test_cli_report_writes_two_files(tmp_path):
    inspection_path = str(tmp_path / "inspection.json")
    _write_json(inspection_path, _simple_inspection())
    out = str(tmp_path / "out")

    assert main(["report", "--inspection", inspection_path, "--out", out]) == 0
    assert os.path.exists(os.path.join(out, "timeline.json"))
    assert os.path.exists(os.path.join(out, "timeline.txt"))
    assert not os.path.exists(os.path.join(out, "timeline.json.tmp"))

    with open(os.path.join(out, "timeline.json"), encoding="utf-8") as stream:
        data = json.load(stream)
    assert data["source"] == "report"
    assert "0:10" in data["units"]
    with open(os.path.join(out, "timeline.txt"), encoding="utf-8") as stream:
        text = stream.read()
    assert "甲" in text and "出现" in text


def test_cli_bad_input_returns_2(tmp_path):
    bad_path = str(tmp_path / "bad.json")
    _write_json(bad_path, {"foo": 1})
    out = str(tmp_path / "out")

    assert main(["report", "--inspection", bad_path, "--out", out]) == 2
    assert not os.path.exists(os.path.join(out, "timeline.json"))
    assert main(["sim", "--replay", bad_path, "--out", out]) == 2

    # 文件读不了是读写失败（1），不是格式问题
    missing = str(tmp_path / "missing.json")
    assert main(["report", "--inspection", missing, "--out", out]) == 1


def test_cli_battle_selector(tmp_path):
    first = _simple_inspection()["battles"][0]
    second = {"fighters": [fighter(0, 99, "丙", 6001)], "actions": []}
    path = str(tmp_path / "inspection.json")
    _write_json(path, {"battles": [first, second]})
    out = str(tmp_path / "out")

    assert main(["report", "--inspection", path, "--battle", "1", "--out", out]) == 0
    with open(os.path.join(out, "timeline.json"), encoding="utf-8") as stream:
        data = json.load(stream)
    assert list(data["units"]) == ["0:99"]

    # 序号越界按输入格式不对处理
    assert main(["report", "--inspection", path, "--battle", "2", "--out", out]) == 2


def test_cli_compare_writes_two_files(tmp_path):
    inspection_path = str(tmp_path / "inspection.json")
    replay_path = str(tmp_path / "replay.json")
    _write_json(inspection_path, _simple_inspection())
    _write_json(replay_path, {"log": [
        {"type": "完整回合开始", "team": 0, "team_turn": 1, "round": 1,
         "record": 1, "seq": 1},
        {"type": "状态", "unit": "0:10", "name": "通用-灵力枷锁", "outcome": "added",
         "round": 1, "record": 1, "seq": 2},
        {"type": "状态结束", "unit": "0:10", "name": "通用-灵力枷锁",
         "round": 1, "record": 1, "seq": 3},
    ]})
    out = str(tmp_path / "out")

    assert main(["compare", "--inspection", inspection_path, "--replay", replay_path,
                 "--out", out]) == 0
    with open(os.path.join(out, "compare.json"), encoding="utf-8") as stream:
        data = json.load(stream)
    assert data["summary"]["counts"]["一致"] + data["summary"]["counts"]["不同"] >= 0
    with open(os.path.join(out, "compare.txt"), encoding="utf-8") as stream:
        text = stream.read()
    assert len(text.splitlines()) == len(data["rows"])


def test_cli_compare_alias_and_bad_alias(tmp_path):
    inspection_path = str(tmp_path / "inspection.json")
    replay_path = str(tmp_path / "replay.json")
    _write_json(inspection_path, _simple_inspection())
    _write_json(replay_path, {"log": []})
    out = str(tmp_path / "out")
    assert main(["compare", "--inspection", inspection_path, "--replay", replay_path,
                 "--alias", "40099=灵力枷锁", "--out", out]) == 0
    assert main(["compare", "--inspection", inspection_path, "--replay", replay_path,
                 "--alias", "灵力枷锁", "--out", out]) == 2
    assert main(["compare", "--inspection", inspection_path, "--replay", replay_path,
                 "--no-normalize", "--out", out]) == 0


# ---------------------------------------------------------------- 重挂合并
def test_merge_reshown_three_segments():
    # 大回合类状态每个大回合开始先清除再重挂：3 段并成 1 段
    raw = [interval(2, 11), interval(11, 20), interval(20, 29)]
    original = copy.deepcopy(raw)
    merged = merge_reshown(raw)

    assert len(merged) == 1
    item = merged[0]
    assert item is not raw[0]
    assert item["start"] == {"record": 2}
    assert item["end"] == {"record": 29}
    assert item["reshown"] == [{"record": 11}, {"record": 20}]
    assert item["refresh"] == [{"record": 11}, {"record": 20}]
    assert item["records_elapsed"] == 27
    # 输入列表与输入区间都没被改动
    assert raw == original
    assert all("reshown" not in segment for segment in raw)


def test_merge_reshown_keeps_non_adjacent():
    first = interval(2, 11)
    second = interval(12, 20)
    merged = merge_reshown([first, second])

    assert len(merged) == 2
    assert merged[0] is first
    assert merged[1] is second
    assert "reshown" not in merged[0]


def test_merge_reshown_last_still_open():
    merged = merge_reshown([interval(2, 11), interval(11, None)])

    assert len(merged) == 1
    assert merged[0]["start"] == {"record": 2}
    assert merged[0]["end"] is None
    assert merged[0]["reshown"] == [{"record": 11}]
    assert merged[0]["rounds_elapsed"] is None
    assert merged[0]["team_turns_elapsed"] is None
    assert merged[0]["records_elapsed"] is None


def test_merge_reshown_open_previous_not_merged():
    first = interval(2, None)
    second = interval(9, 15)
    merged = merge_reshown([first, second])

    assert len(merged) == 2
    assert merged[0] is first
    assert merged[1] is second


def test_compare_merges_reshown_by_default():
    report_tl = {"units": {"0:10": {"statuses": [
        {"buff_id": 40275, "name": "通用-隐身（大回合移除）",
         "intervals": [interval(2, 11), interval(11, 20), interval(20, 29)]},
    ]}}}
    sim_tl = {"units": {"0:10": {"statuses": [
        {"buff_id": None, "name": "隐身", "intervals": [interval(2, 29)]},
    ]}}}

    result = compare(report_tl, sim_tl)
    assert len(result["rows"]) == 1
    assert result["rows"][0]["verdict"] == "一致"
    assert result["summary"]["merged_reshown"] == 2
    assert "（重挂 2 次：#11、#20）" in render_compare(result)

    raw = compare(report_tl, sim_tl, merge_reshow=False)
    assert len(raw["rows"]) == 3
    assert [row["verdict"] for row in raw["rows"]] == ["不同", "只在战报", "只在战报"]
    assert raw["summary"]["merged_reshown"] == 0


def test_compare_merges_reshown_across_buff_ids():
    # 两个 buffId 归一后同名，首尾相接也合并
    report_tl = {"units": {"0:10": {"statuses": [
        {"buff_id": 1, "name": "通用-隐身（完整回合）", "intervals": [interval(2, 11)]},
        {"buff_id": 2, "name": "通用-隐身（大回合移除）", "intervals": [interval(11, 20)]},
    ]}}}
    sim_tl = {"units": {"0:10": {"statuses": [
        {"buff_id": None, "name": "隐身", "intervals": [interval(2, 20)]},
    ]}}}

    result = compare(report_tl, sim_tl)
    assert len(result["rows"]) == 1
    assert result["rows"][0]["verdict"] == "一致"
    assert result["summary"]["merged_reshown"] == 1
    assert result["rows"][0]["report"]["reshown"] == [{"record": 11}]


def test_cli_compare_no_merge_reshow(tmp_path):
    battle = {"fighters": [fighter(0, 10, "甲", 5001)],
              "actions": [
                  action(2, battle_round=1, display_buffs=[
                      group("结算后", item(1, 40275, 1, team=0, fighter_id=10))]),
                  action(11, battle_round=2, display_buffs=[
                      group("结算后", item(0, 40275, 1, team=0, fighter_id=10),
                            item(1, 40275, 2, team=0, fighter_id=10))]),
                  action(20, battle_round=3, display_buffs=[
                      group("结算后", item(0, 40275, 1, team=0, fighter_id=10),
                            item(1, 40275, 2, team=0, fighter_id=10))]),
                  action(29, battle_round=4, display_buffs=[
                      group("结算后", item(0, 40275, 1, team=0, fighter_id=10))]),
              ]}
    inspection_path = str(tmp_path / "inspection.json")
    replay_path = str(tmp_path / "replay.json")
    catalog_path = str(tmp_path / "catalog.json")
    _write_json(inspection_path, {"battles": [battle]})
    _write_json(catalog_path, {"40275": {"name": "通用-隐身（大回合移除）"}})
    _write_json(replay_path, {"log": [
        {"type": "状态", "unit": "0:10", "name": "隐身", "outcome": "added",
         "record": 2, "seq": 1},
        {"type": "状态结束", "unit": "0:10", "name": "隐身", "record": 29, "seq": 2},
    ]})
    out = str(tmp_path / "out")

    assert main(["compare", "--inspection", inspection_path, "--replay", replay_path,
                 "--catalog", catalog_path, "--out", out]) == 0
    with open(os.path.join(out, "compare.json"), encoding="utf-8") as stream:
        merged = json.load(stream)
    assert len(merged["rows"]) == 1
    assert merged["summary"]["merged_reshown"] == 2

    assert main(["compare", "--inspection", inspection_path, "--replay", replay_path,
                 "--catalog", catalog_path, "--no-merge-reshow", "--out", out]) == 0
    with open(os.path.join(out, "compare.json"), encoding="utf-8") as stream:
        raw = json.load(stream)
    assert len(raw["rows"]) == 3
    assert raw["summary"]["merged_reshown"] == 0
