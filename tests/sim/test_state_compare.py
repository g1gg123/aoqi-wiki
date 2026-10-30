# -*- coding: utf-8 -*-
"""L3-1 状态持续时间对照：分类、汇总、时间线字段与命令行的合成数据测试。"""
import json
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.state_compare import CATEGORIES, classify_row, summarize
from aoqi_sim.state_timeline import report_timeline, sim_timeline
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit
from tools.state_compare_all import main


# ------------------------------------------------------------------ 合成数据
def _pos(record, round_=1, phase=None):
    """一个位置：战报侧与引擎侧共用（引擎侧没有 phase/changeset）。"""
    return {"record": record, "round": round_, "team_turns": {"0": 0, "1": 0},
            "phase": phase, "changeset": None}


def _battle_start(sim=False):
    """开战位置：战报侧 record 0 + phase「开战」，引擎侧 record None + 第 0 大回合。"""
    position = _pos(0, 0, "开战")
    if sim:
        position["record"] = None
        position["phase"] = None
    return position


def _interval(start, end, duration=None, end_reason=None):
    """一个区间；新字段与 state_timeline._new_interval 一致。"""
    return {"start": start, "end": end, "refresh": [], "effects": [],
            "rounds_elapsed": None, "team_turns_elapsed": None, "records_elapsed": None,
            "duration": duration, "end_reason": end_reason}


def _row(report=None, sim=None, unit="0:1", name="隐身", index=0):
    return {"unit": unit, "name": name, "index": index, "report": report, "sim": sim,
            "verdict": "不同", "report_origins": []}


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


# ------------------------------------------------------------------ 分类
@pytest.mark.parametrize("report,sim,deaths,expected", [
    # 两边开始/结束记录号都相同
    (_interval(_pos(10), _pos(20)), _interval(_pos(10), _pos(20)), {}, "一致"),
    # 结束相同、开始不同
    (_interval(_pos(10), _pos(20)), _interval(_pos(12), _pos(20)), {}, "结束相同开始不同"),
    # 引擎早结束 / 引擎晚结束
    (_interval(_pos(10), _pos(20)), _interval(_pos(10), _pos(18)), {}, "引擎早结束"),
    (_interval(_pos(10), _pos(20)), _interval(_pos(10), _pos(23)), {}, "引擎晚结束"),
    # 恰好一边的结束位置是 None
    (_interval(_pos(10), _pos(20)), _interval(_pos(10), None), {}, "一边未结束"),
    (_interval(_pos(10), None), _interval(_pos(10), _pos(20)), {}, "一边未结束"),
    # 只在战报：开始记录正好是该单位的阵亡记录 / 其它
    (_interval(_pos(30), None), None, {"0:1": [30]}, "只在战报-目标同记录阵亡"),
    (_interval(_pos(30), None), None, {"0:1": [31]}, "只在战报-其他"),
    (_interval(_pos(30), None), None, {}, "只在战报-其他"),
    # 只在模拟
    (None, _interval(_pos(10), _pos(20)), {}, "只在模拟"),
    # 两边都还开着：开始相同算一致
    (_interval(_pos(10), None), _interval(_pos(10), None), {}, "一致"),
])
def test_category_covers_every_value(report, sim, deaths, expected):
    report_tl = {"deaths": deaths}
    result = classify_row(_row(report=report, sim=sim), report_tl, {"units": {}})

    assert result["category"] == expected
    assert expected in CATEGORIES


def test_categories_tuple_order_is_fixed():
    assert CATEGORIES == ("一致", "结束相同开始不同", "引擎早结束", "引擎晚结束", "一边未结束",
                          "只在战报-目标同记录阵亡", "只在战报-其他", "只在模拟")


def test_classify_row_returns_new_dict_and_keeps_original():
    row = _row(report=_interval(_pos(10), _pos(20)), sim=_interval(_pos(10), _pos(20)))

    result = classify_row(row, {"deaths": {}}, {"units": {}})

    assert result is not row
    assert "category" not in row and "sim_duration" not in row
    assert result["unit"] == row["unit"] and result["report"] is row["report"]


def test_deltas_are_engine_minus_report():
    row = classify_row(_row(report=_interval(_pos(10), _pos(20)),
                            sim=_interval(_pos(12), _pos(24))))

    assert row["start_delta"] == 2
    assert row["end_delta"] == 4

    row = classify_row(_row(report=_interval(_pos(10), _pos(20)),
                            sim=_interval(_pos(10), _pos(18))))
    assert row["start_delta"] == 0
    assert row["end_delta"] == -2


def test_battle_start_counts_as_zero_on_both_sides():
    report = _interval(_battle_start(), _pos(20))
    sim = _interval(_battle_start(sim=True), _pos(20))

    row = classify_row(_row(report=report, sim=sim))

    assert row["start_delta"] == 0
    assert row["end_delta"] == 0
    assert row["category"] == "一致"

    # 一边开战、另一边第 5 条记录出现 → 开始差 = 5 − 0
    row = classify_row(_row(report=report, sim=_interval(_pos(5), _pos(20))))
    assert row["start_delta"] == 5


def test_deltas_are_none_when_one_side_missing():
    # 没有引擎区间：两个差都是 None
    row = classify_row(_row(report=_interval(_pos(10), _pos(20)), sim=None))
    assert row["start_delta"] is None and row["end_delta"] is None

    # 引擎区间没有开始位置（只有 refresh 的容器）：开始差 None
    row = classify_row(_row(report=_interval(_pos(10), _pos(20)),
                            sim=_interval(None, _pos(20))))
    assert row["start_delta"] is None
    assert row["end_delta"] == 0

    # 引擎区间还没结束：结束差 None
    row = classify_row(_row(report=_interval(_pos(10), _pos(20)),
                            sim=_interval(_pos(10), None)))
    assert row["end_delta"] is None


def test_sim_duration_is_copied_from_engine_interval():
    duration = {"unit": "完整回合", "left": 2}
    row = classify_row(_row(report=_interval(_pos(10), _pos(20)),
                            sim=_interval(_pos(10), _pos(20), duration=duration)))

    assert row["sim_duration"] == {"unit": "完整回合", "left": 2}
    assert row["sim_duration"] is not duration
    assert row["sim_duration"] is not None
    # 没有引擎区间时是 None
    assert classify_row(_row(report=_interval(_pos(10), _pos(20))), None, None)["sim_duration"] is None


@pytest.mark.parametrize("sim,end_reason,expected", [
    (_interval(_pos(10, 2), _pos(13, 3), end_reason="到期"), "到期", True),
    (_interval(_pos(10, 2), _pos(13, 3), end_reason="驱散"), "驱散", False),
    (_interval(_pos(10, 2), _pos(13, 2), end_reason="到期"), "到期", False),   # 同一大回合内到期
    (_interval(_pos(10, 2), _pos(13, 3), end_reason=None), None, False),      # 没有原因
    (_interval(_pos(10, 2), None, end_reason="到期"), "到期", None),          # 还没结束
    (None, None, None),                                                     # 没有引擎区间
])
def test_round_boundary_rule(sim, end_reason, expected):
    row = classify_row(_row(report=_interval(_pos(10, 2), _pos(13, 3)), sim=sim))

    assert row["round_boundary"] is expected
    assert sim is None or sim.get("end_reason") == end_reason


def test_round_boundary_needs_engine_start_round():
    sim = _interval(_pos(None, None), _pos(13, 3), end_reason="到期")

    assert classify_row(_row(sim=sim))["round_boundary"] is None


# ------------------------------------------------------------------ 汇总
def test_summarize_counts_durations_and_caps_examples():
    case_rows = {}
    for number in range(9):
        # 前 3 场：带持续时间、引擎晚结束 2 条；后 6 场：没有持续时间、引擎早结束 2 条
        sim = _interval(_pos(10), _pos(22), duration={"unit": "大回合", "left": 2})
        if number >= 3:
            sim = _interval(_pos(10), _pos(18))
        case_rows["c%d" % number] = [classify_row(
            _row(report=_interval(_pos(10), _pos(20)), sim=sim), {"deaths": {}}, {})]

    summary = summarize(case_rows)

    assert summary["cases"] == 9
    assert summary["rows"] == 9
    assert summary["categories"] == list(CATEGORIES)
    entry = summary["by_status"]["隐身"]
    assert entry["count"] == 9
    assert entry["categories"]["引擎晚结束"] == 3
    assert entry["categories"]["引擎早结束"] == 6
    assert entry["durations"] == {"大回合|2": 3, "无持续时间": 6}
    # 例子上限 5 个，按场次遍历顺序取先出现的
    assert len(entry["examples"]["引擎晚结束"]) == 3
    assert len(entry["examples"]["引擎早结束"]) == 5
    assert entry["examples"]["引擎早结束"][0]["case"] == "c3"
    assert entry["examples"]["引擎早结束"][0]["unit"] == "0:1"
    assert entry["examples"]["引擎早结束"][0]["report"] == [10, 20]
    assert entry["examples"]["引擎早结束"][0]["sim"] == [10, 18]
    # 按持续计法的汇总（所有状态合起来，只按计法分组，不区分剩余次数）
    assert summary["by_duration_unit"]["大回合"]["count"] == 3
    assert summary["by_duration_unit"]["大回合"]["categories"]["引擎晚结束"] == 3
    assert summary["by_duration_unit"]["无持续时间"]["count"] == 6
    assert summary["example_limit"] == 5


def test_summarize_counts_every_category_and_separates_statuses():
    rows = [
        classify_row(_row(name="甲", report=_interval(_pos(10), _pos(20)),
                          sim=_interval(_pos(10), _pos(20)))),
        classify_row(_row(name="乙", report=_interval(_pos(10), _pos(20)),
                          sim=_interval(_pos(10), _pos(22),
                                        duration={"unit": "完整回合", "left": 1}))),
        classify_row(_row(name="乙", report=None, sim=_interval(_pos(5), _pos(6)))),
        # 同一计法、剩余次数不同：按计法汇总时合起来，按状态名汇总时分开
        classify_row(_row(name="乙", report=_interval(_pos(10), _pos(20)),
                          sim=_interval(_pos(10), _pos(21),
                                        duration={"unit": "完整回合", "left": 3}))),
    ]

    summary = summarize({"c": rows})

    assert summary["by_status"]["甲"]["categories"]["一致"] == 1
    assert summary["by_status"]["乙"]["categories"]["引擎晚结束"] == 2
    assert summary["by_status"]["乙"]["categories"]["只在模拟"] == 1
    assert summary["by_status"]["乙"]["durations"] == {"完整回合|1": 1, "完整回合|3": 1,
                                                       "无持续时间": 1}
    assert summary["by_duration_unit"]["完整回合"]["count"] == 2
    assert summary["by_duration_unit"]["完整回合"]["categories"]["引擎晚结束"] == 2
    # 空输入也能 json.dump
    empty = summarize({})
    assert empty["cases"] == 0 and empty["rows"] == 0 and empty["by_status"] == {}
    json.dumps(empty, ensure_ascii=False)


# ------------------------------------------------------------------ 时间线字段
def test_sim_timeline_interval_keeps_duration_and_end_reason():
    log = [
        {"type": "大回合开始", "round": 1, "record": 0, "seq": 1},
        {"type": "状态", "unit": "0:1", "name": "隐身", "outcome": "added",
         "duration": {"unit": "大回合", "left": 1}, "record": 3, "seq": 2},
        {"type": "状态结束", "unit": "0:1", "name": "隐身", "reason": "到期",
         "record": 9, "seq": 3},
        {"type": "状态", "unit": "0:2", "name": "隐身", "outcome": "added", "record": 4, "seq": 4},
        {"type": "状态结束", "unit": "0:2", "name": "隐身", "source": "驱散",
         "record": 6, "seq": 5},
    ]

    timeline = sim_timeline(log)

    interval = timeline["units"]["0:1"]["statuses"][0]["intervals"][0]
    assert interval["duration"] == {"unit": "大回合", "left": 1}
    assert interval["end_reason"] == "到期"
    other = timeline["units"]["0:2"]["statuses"][0]["intervals"][0]
    assert other["duration"] is None
    assert other["end_reason"] is None


def test_report_timeline_intervals_have_the_same_two_keys():
    battle = {"fighters": [{"team_id": 0, "fighter_id": 1, "name": "甲",
                            "raw": {"bfs": "200209"}}],
              "actions": []}

    timeline = report_timeline(battle, {"200209": {"name": "通用-隐身"}})

    interval = timeline["units"]["0:1"]["statuses"][0]["intervals"][0]
    assert interval["duration"] is None
    assert interval["end_reason"] is None
    assert timeline["deaths"] == {}


def test_report_timeline_records_death_records():
    battle = {"fighters": [{"team_id": 0, "fighter_id": 1, "name": "甲"}],
              "actions": [{"index": 5, "kind": "skill", "reported_round_number": 1,
                           "targets": [{"team_id": 1, "fighter_id": 2, "reported_hp": 0},
                                       {"team_id": 1, "fighter_id": 3, "reported_hp": 120}]},
                          {"index": 6, "kind": "skill", "reported_round_number": 1,
                           "targets": [{"team_id": 1, "fighter_id": 2,
                                        "raw": {"tn": {"ahp": 0}}}]},
                          # 玩家层的 ahp 恒为 0，不算阵亡
                          {"index": 7, "kind": "skill", "reported_round_number": 1,
                           "targets": [{"team_id": 0, "fighter_id": None, "kind": "representer",
                                        "reported_hp": 0}]}]}

    timeline = report_timeline(battle)

    assert timeline["deaths"] == {"1:2": [5, 6]}


# ------------------------------------------------------------------ 真跑引擎
def test_engine_status_event_has_duration_copy_and_expiry_reason():
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    engine.begin()
    engine.add_status("0:1", Status("隐身", "测试",
                                    duration={"unit": "双方完整回合", "left": 2}), "测试")

    added = [event for event in engine.log
             if event.get("type") == "状态" and event.get("name") == "隐身"][-1]
    assert added["duration"] == {"unit": "双方完整回合", "left": 2}

    engine.end_turn(0)                                  # 双方完整回合 → left 2 → 1
    assert engine.statuses.get("0:1", "隐身").duration["left"] == 1
    # 已发出的事件是副本，不跟着递减
    assert added["duration"] == {"unit": "双方完整回合", "left": 2}
    assert not [event for event in engine.log
                if event.get("type") == "状态结束" and event.get("name") == "隐身"]

    engine.end_turn(1)                                  # left 1 → 0，到期
    ended = [event for event in engine.log
             if event.get("type") == "状态结束" and event.get("name") == "隐身"][-1]
    assert ended["reason"] == "到期"
    assert not engine.statuses.has("0:1", "隐身")

    # 引擎日志直接喂给 sim_timeline：区间带上持续时间与到期原因
    interval = sim_timeline(engine.log)["units"]["0:1"]["statuses"][0]["intervals"][0]
    assert interval["duration"] == {"unit": "双方完整回合", "left": 2}
    assert interval["end_reason"] == "到期"


def test_engine_non_expiry_removal_has_no_reason():
    engine = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    engine.add_status("0:1", Status("隐身", "测试"), "测试")

    engine.remove_status("0:1", "隐身", "驱散")

    ended = [event for event in engine.log
             if event.get("type") == "状态结束" and event.get("name") == "隐身"][-1]
    assert "reason" not in ended
    assert ended["source"] == "驱散"


# ------------------------------------------------------------------ 命令行
def _minimal_inspection():
    return {"battles": [{"fighters": [{"team_id": 0, "fighter_id": 1, "name": "甲",
                                       "raw": {"bfs": ""}}],
                         "actions": [{"index": 1, "kind": "skill",
                                      "reported_round_number": 1,
                                      "reported_player_round_number": 1,
                                      "source": {"team_id": 0, "fighter_id": 1},
                                      "display_buffs": [{"phase": "结算后", "items": [
                                          {"team_id": 0, "fighter_id": 1, "buff_id": 200209,
                                           "display_type": 1, "changeset": 1}]}],
                                      "targets": []}]}]}


def test_cli_writes_two_files_and_skips_missing_cases(tmp_path, monkeypatch):
    from tools import state_compare_all as tool

    replays = tmp_path / "reg"
    (replays / "ok").mkdir(parents=True)
    (replays / "noinsp").mkdir()
    inspection_path = tmp_path / "inspection.json"
    catalog_path = tmp_path / "catalog.json"
    _write_json(str(inspection_path), _minimal_inspection())
    _write_json(str(catalog_path), {"200209": {"name": "通用-隐身"}})
    _write_json(str(replays / "ok" / "replay.json"), {"log": [
        {"type": "大回合开始", "round": 1, "record": 0, "seq": 1},
        {"type": "状态", "unit": "0:1", "name": "隐身", "outcome": "added",
         "duration": {"unit": "完整回合", "left": 1}, "record": 2, "seq": 2},
        {"type": "状态结束", "unit": "0:1", "name": "隐身", "reason": "到期",
         "record": 3, "seq": 3},
    ]})
    # noinsp 有 replay.json 但没有检查结果
    _write_json(str(replays / "noinsp" / "replay.json"), {"log": []})
    cases = [("ok", "input.json", str(inspection_path), 1),
             ("missing", "input.json", str(tmp_path / "nope.json"), 1),
             ("noinsp", "input.json", str(tmp_path / "nope.json"), 1)]
    monkeypatch.setattr(tool, "CASES", cases)
    out = str(tmp_path / "out")

    assert main(["--replays", str(replays), "--catalog", str(catalog_path),
                 "--out", out]) == 0

    assert os.path.exists(os.path.join(out, "summary.json"))
    assert os.path.exists(os.path.join(out, "summary.txt"))
    assert not os.path.exists(os.path.join(out, "summary.json.tmp"))
    with open(os.path.join(out, "summary.json"), encoding="utf-8") as stream:
        summary = json.load(stream)
    assert summary["cases"] == 1
    assert summary["rows"] == 1
    assert summary["by_status"]["隐身"]["categories"]["一边未结束"] == 1
    assert summary["skipped"] == [{"case": "missing", "reason": "回归输出里没有 replay.json"},
                                  {"case": "noinsp", "reason": "检查结果不存在"}]
    with open(os.path.join(out, "summary.txt"), encoding="utf-8") as stream:
        text = stream.read()
    assert "按持续计法" in text and "隐身" in text and "跳过 2 场" in text


def test_cli_only_filters_by_name(tmp_path, monkeypatch):
    from tools import state_compare_all as tool

    replays = tmp_path / "reg"
    (replays / "ok").mkdir(parents=True)
    inspection_path = tmp_path / "inspection.json"
    catalog_path = tmp_path / "catalog.json"
    _write_json(str(inspection_path), _minimal_inspection())
    _write_json(str(catalog_path), {"200209": {"name": "通用-隐身"}})
    _write_json(str(replays / "ok" / "replay.json"), {"log": []})
    monkeypatch.setattr(tool, "CASES", [("ok", "input.json", str(inspection_path), 1)])
    out = str(tmp_path / "out")

    assert main(["--replays", str(replays), "--catalog", str(catalog_path),
                 "--out", out, "--only", "不存在"]) == 0

    with open(os.path.join(out, "summary.json"), encoding="utf-8") as stream:
        summary = json.load(stream)
    assert summary["rows"] == 0
    assert summary["only"] == "不存在"


def test_cli_bad_input_returns_2(tmp_path, monkeypatch):
    from tools import state_compare_all as tool

    replays = tmp_path / "reg"
    replays.mkdir()
    bad_catalog = tmp_path / "catalog.json"
    _write_json(str(bad_catalog), ["不是对象"])
    monkeypatch.setattr(tool, "CASES", [])
    out = str(tmp_path / "out")

    assert main(["--replays", str(replays), "--catalog", str(bad_catalog),
                 "--out", out]) == 2
    assert main(["--replays", str(tmp_path / "nope"), "--catalog", str(bad_catalog),
                 "--out", out]) == 2
