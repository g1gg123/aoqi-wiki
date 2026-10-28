# -*- coding: utf-8 -*-
"""胜负预测基准（aoqi_sim/benchmark.py 与 tools/winrate_benchmark.py）的测试。

全部用合成数据：不读 output/、tmp/、cache/、capture/；只有最末一个用例真跑引擎，
输入由 tests/sim/simbuild.py 构造。
"""
import copy
import importlib
import json
import os
import sys

import pytest

from aoqi_sim.benchmark import (DIVERGE_THRESHOLD, WHITEBOARD_RACE, aggregate, divergence_round,
                                group_of, max_hp_of, report_hp_curve, report_markdown,
                                reported_outcome, select_battle, sim_hp_curve, summarize_case,
                                team_ratio)
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAX_HP = {"0:1": 1000, "1:2": 1000}


def _snap(hp0, hp1):
    """一个「0:1 剩 hp0、1:2 剩 hp1」的生命快照。"""
    return {"0:1": hp0, "1:2": hp1}


def _fighter(team, fid, hp, max_hp=None):
    return {"team_id": team, "fighter_id": fid, "hp": hp, "max_hp": hp if max_hp is None else max_hp}


def _sim_snap(hp_first, hp_second):
    """引擎侧的「0:11 剩 hp_first、1:21 剩 hp_second」生命快照。"""
    return {"0:11": hp_first, "1:21": hp_second}


def _action(rnd, source, targets, kind="skill"):
    return {"kind": kind, "reported_round_number": rnd, "source": source, "targets": targets}


def _sim(seed, winner, rounds=5, reason="全灭", unsupported=(), curve=None, error=None):
    return {"seed": seed, "winner": winner, "reason": reason, "rounds": rounds,
            "unsupported": list(unsupported), "curve": curve, "error": error}


def _hp_battle():
    """两个单位、两个大回合：中途有 fighter_id 为 None 的条目，第 2 回合还有一只开战后登场。"""
    fighters = [_fighter(0, 11, 1000), _fighter(1, 21, 2000)]
    actions = [
        _action(1, {"team_id": 0, "fighter_id": 11, "reported_hp": 1000},
                [{"team_id": 1, "fighter_id": 21, "reported_hp": 1900},
                 {"team_id": 0, "fighter_id": None, "reported_hp": 777}]),
        _action(1, {"team_id": 0, "fighter_id": 11, "reported_hp": 950},
                [{"team_id": 1, "fighter_id": None, "reported_hp": 1}]),
        _action(2, {"team_id": 1, "fighter_id": 21, "reported_hp": 1800},
                [{"team_id": 0, "fighter_id": 11, "reported_hp": 900},
                 {"team_id": 1, "fighter_id": 31, "reported_hp": 500}]),
        {"kind": "representer_event", "reported_round_number": 2,
         "source": {"team_id": 0, "fighter_id": None, "reported_hp": 5}, "targets": []},
    ]
    return {"reported_winner": 0, "fighters": fighters, "actions": actions}


def test_reported_outcome_四种胜负与只算出手回合():
    for raw, winner, draw in ((0, 0, False), (1, 1, False), (-1, None, True), (None, None, False)):
        outcome = reported_outcome({"reported_winner": raw,
                                    "actions": [_action(2, {}, []), _action(3, {}, [])]})
        assert outcome["winner"] == winner
        assert outcome["draw"] is draw
        assert outcome["raw_win"] == raw
        assert outcome["rounds"] == 3
    # 只有非 skill 的行动时不累计回合
    outcome = reported_outcome({"reported_winner": 1,
                                "actions": [{"kind": "representer_event", "reported_round_number": 4},
                                            _action(1, {}, [])]})
    assert outcome["rounds"] == 1
    assert reported_outcome({})["rounds"] == 0
    assert reported_outcome({})["winner"] is None


def test_report_hp_curve_分回合快照跳过玩家层():
    curve = report_hp_curve(_hp_battle())
    assert curve[0] == {"0:11": 1000, "1:21": 2000}
    # 第 1 回合更新了两只，fighter_id 为 None 的条目被跳过
    assert curve[1] == {"0:11": 950, "1:21": 1900}
    # 第 2 回合有人开战后登场，从首次出现起记录
    assert curve[2] == {"0:11": 900, "1:21": 1800, "1:31": 500}
    for snapshot in curve.values():
        assert "0:None" not in snapshot and "1:None" not in snapshot


def test_sim_hp_curve_伤害回血死亡与沿用上一回合():
    log = [{"type": "开战", "round": 0},
           {"type": "大回合开始", "round": 1},
           {"type": "伤害", "round": 1, "target": "1:21", "hp_after": 900},
           {"type": "回血", "round": 1, "unit": "0:11", "after": 1000},
           {"type": "大回合开始", "round": 2},
           {"type": "死亡", "round": 2, "unit": "1:21"},
           {"type": "大回合结束", "round": 2}]
    curve = sim_hp_curve(log, _sim_snap(800, 1000))
    assert curve[0] == _sim_snap(800, 1000)
    assert curve[1] == _sim_snap(1000, 900)
    # 第 2 回合 0:11 没有事件，沿用第 1 回合的生命
    assert curve[2] == _sim_snap(1000, 0)
    assert set(curve) == {0, 1, 2}


def test_sim_hp_curve_纳入复生同步与生命上限提升():
    log = [{"type": "复生", "round": 1, "unit": "1:21", "hp": 400},
           {"type": "效果", "effect": "生命上限提升", "round": 1, "unit": "0:11", "after": (1600, 2000)},
           {"type": "同步", "round": 2, "unit": "1:21", "hp": 300},
           {"type": "灵盾", "round": 2, "unit": "0:11", "after": 100}]
    curve = sim_hp_curve(log, _sim_snap(1000, 0))
    assert curve[1] == _sim_snap(1600, 400)
    # 灵盾事件不改生命
    assert curve[2] == _sim_snap(1600, 300)


def test_sim_hp_curve_纳入献祭生命且开战事件不改第0回合():
    log = [{"type": "效果", "effect": "生命上限提升", "round": 0, "unit": "0:11", "after": (1500, 2000)},
           {"type": "效果", "effect": "献祭生命", "round": 1, "unit": "1:21", "before": 1000, "after": 1}]
    curve = sim_hp_curve(log, _sim_snap(1000, 1000))
    # 第 0 回合固定是开战生命，开战时的生命上限提升并入第 1 回合
    assert curve[0] == _sim_snap(1000, 1000)
    assert curve[1] == _sim_snap(1500, 1)


def test_team_ratio_只看双方都有的单位():
    assert team_ratio(_snap(500, 800), MAX_HP, 1) == pytest.approx(0.8)
    # 生命为负按 0 算；上限表里没有的单位（开战后登场）不计
    assert team_ratio({"0:1": -100, "0:3": 999, "1:2": 800}, MAX_HP, 0) == 0.0
    assert team_ratio({"0:1": 500, "1:2": 500}, MAX_HP, 0) == pytest.approx(0.5)
    # 这一方没有任何可算单位
    assert team_ratio({"0:1": 500}, MAX_HP, 1) is None
    assert team_ratio({}, MAX_HP, 0) is None


def test_divergence_round_第2回合开始偏差():
    report = {0: _snap(1000, 1000), 1: _snap(1000, 900), 2: _snap(1000, 600), 3: _snap(1000, 600)}
    sims = [{0: _snap(1000, 1000), 1: _snap(1000, 850), 2: _snap(1000, 800), 3: _snap(1000, 800)}]
    result = divergence_round(report, sims, MAX_HP)
    assert result == {"round": 2, "team": 1, "report": pytest.approx(0.6),
                      "sim_median": pytest.approx(0.8)}
    assert abs(result["report"] - result["sim_median"]) > DIVERGE_THRESHOLD


def test_divergence_round_全程在阈值内():
    report = {0: _snap(1000, 1000), 1: _snap(1000, 900), 2: _snap(1000, 800)}
    sims = [{0: _snap(1000, 1000), 1: _snap(1000, 850), 2: _snap(1000, 750)}]
    assert divergence_round(report, sims, MAX_HP) is None
    assert divergence_round({}, sims, MAX_HP) is None
    assert divergence_round(report, [], MAX_HP) is None


def test_divergence_round_模拟曲线比战报短时沿用最后一回合():
    report = {0: _snap(1000, 1000), 1: _snap(1000, 900), 2: _snap(1000, 700), 3: _snap(1000, 500)}
    short = {0: _snap(1000, 1000), 1: _snap(1000, 900), 2: _snap(1000, 700)}
    long_curve = {0: _snap(1000, 1000), 1: _snap(1000, 900), 2: _snap(1000, 700),
                  3: _snap(1000, 700)}
    result = divergence_round(report, [short, long_curve], MAX_HP)
    # 第 3 回合短的那条沿用第 2 回合（0 比 1 先检查，双方都没超）
    assert result["round"] == 3 and result["team"] == 1
    assert result["sim_median"] == pytest.approx(0.7)


def test_summarize_case_三个种子判对():
    outcome = {"winner": 0, "draw": False, "raw_win": 0, "rounds": 4}
    sims = [_sim(0, 0), _sim(1, 0), _sim(2, 1)]
    case = summarize_case("a", "对打", outcome, sims, {0: _snap(1000, 1000), 1: _snap(1000, 1000)},
                          MAX_HP)
    assert case["p_reported"] == pytest.approx(2 / 3.0)
    assert case["correct"] is True
    assert case["predicted_winner"] == 0
    assert case["brier"] == pytest.approx((1 / 3.0) ** 2)
    assert (case["seeds"], case["errors"]) == (3, 0)
    assert case["sim_rounds_median"] == 5
    assert case["rounds_diff"] == 1
    assert case["reasons"] == {"全灭": 3}
    assert case["name"] == "a" and case["group"] == "对打"
    assert case["reported_winner"] == 0 and case["reported_rounds"] == 4


def test_summarize_case_出错种子不参与统计():
    outcome = {"winner": 0, "draw": False, "raw_win": 0, "rounds": 3}
    sims = [_sim(0, 0), _sim(1, 0), _sim(2, 1),
            _sim(3, None, rounds=None, reason=None, error="SimulationError: 坏掉了")]
    case = summarize_case("b", "对打", outcome, sims, {}, MAX_HP)
    assert case["errors"] == 1 and case["seeds"] == 4
    assert case["p_reported"] == pytest.approx(2 / 3.0)
    assert case["correct"] is True
    assert case["reasons"] == {"全灭": 3}


def test_summarize_case_半数不算判对():
    outcome = {"winner": 0, "draw": False, "raw_win": 0, "rounds": 2}
    case = summarize_case("c", "对打", outcome, [_sim(0, 0), _sim(1, 1)], {}, MAX_HP)
    assert case["p_reported"] == pytest.approx(0.5)
    assert case["correct"] is False
    assert case["brier"] == pytest.approx(0.25)
    assert case["predicted_winner"] == 0          # 并列取较小的阵营号


def test_summarize_case_平局不计分():
    outcome = {"winner": None, "draw": True, "raw_win": -1, "rounds": 3}
    case = summarize_case("d", "白板", outcome, [_sim(0, 0), _sim(1, 1)], {}, MAX_HP)
    assert case["draw"] is True
    assert case["p_reported"] is None
    assert case["correct"] is None
    assert case["brier"] is None
    assert case["predicted_winner"] == 0


def test_summarize_case_不支持机制只留前五条():
    sims = [_sim(0, 0, unsupported=["机制甲", "机制乙"]),
            _sim(1, 0, unsupported=["机制乙"]),
            _sim(2, 0, unsupported=["机制丙", "机制丁", "机制戊", "机制己"])]
    case = summarize_case("e", "对打", {"winner": 0, "draw": False, "rounds": 2}, sims, {}, MAX_HP)
    assert case["unsupported_count"] == 6
    assert case["unsupported_top"][0] == ["机制乙", 2]
    assert len(case["unsupported_top"]) == 5


def test_aggregate_两个分组与全部():
    cases = [
        {"name": "a", "group": "对打", "correct": True, "brier": 0.0, "rounds_diff": 1},
        {"name": "b", "group": "对打", "correct": False, "brier": 0.25, "rounds_diff": -2},
        {"name": "c", "group": "白板", "correct": None, "brier": None, "rounds_diff": None},
    ]
    summary = aggregate(cases)
    assert list(summary) == ["对打", "白板", "全部"]
    assert summary["对打"] == {"cases": 2, "scored": 2, "correct": 1, "accuracy": 0.5,
                               "brier_mean": 0.125, "rounds_diff_abs_mean": 1.5}
    assert summary["白板"]["cases"] == 1 and summary["白板"]["scored"] == 0
    assert summary["白板"]["accuracy"] is None
    assert summary["白板"]["brier_mean"] is None
    assert summary["白板"]["rounds_diff_abs_mean"] is None
    assert summary["全部"]["cases"] == 3 and summary["全部"]["scored"] == 2
    assert summary["全部"]["correct"] == 1
    assert summary["全部"]["brier_mean"] == pytest.approx(0.125)
    assert summary["全部"]["rounds_diff_abs_mean"] == pytest.approx(1.5)
    assert aggregate([])["全部"]["accuracy"] is None


def test_report_markdown_表头与空值():
    cases = [
        {"name": "判对场", "group": "对打", "correct": True, "brier": 0.0, "rounds_diff": 1,
         "reported_winner": 0, "predicted_winner": 0, "p_reported": 1.0, "reported_rounds": 3,
         "sim_rounds_median": 4, "unsupported_count": 2, "errors": 0},
        {"name": "判错场", "group": "对打", "correct": False, "brier": 0.25, "rounds_diff": -1,
         "reported_winner": 1, "predicted_winner": 0, "p_reported": 0.5, "reported_rounds": 3,
         "sim_rounds_median": 2, "unsupported_count": 0, "errors": 1,
         "divergence": {"round": 2, "team": 1, "report": 0.6, "sim_median": 0.8}},
        {"name": "平局场", "group": "白板", "correct": None, "brier": None, "rounds_diff": None,
         "reported_winner": None, "draw": True, "predicted_winner": None, "p_reported": None,
         "reported_rounds": 2, "sim_rounds_median": None, "unsupported_count": 0, "errors": 0},
    ]
    text = report_markdown({"params": {}, "aggregate": aggregate(cases), "cases": cases})
    assert "对打" in text and "判对" in text and "逐场" in text
    assert "平局" in text
    assert "—" in text                     # P(战报胜方) 与 模拟大回合中位 为 None
    assert "0.50" in text                  # 准确率保留两位小数
    assert "血量偏离" in text and "0.60" in text
    # 逐场表：判错在前、判对在后、平局居中；对打分组在白板之前
    assert text.index("判错场") < text.index("判对场") < text.index("平局场")
    assert text.index("对打") < text.index("白板")


def test_select_battle_越界取最后一场():
    data = {"battles": [{"reported_winner": 0}, {"reported_winner": 1}]}
    assert select_battle(data, 1)["reported_winner"] == 0
    assert select_battle(data, 2)["reported_winner"] == 1
    assert select_battle(data, 9)["reported_winner"] == 1
    single = {"reported_winner": -1, "fighters": []}
    assert select_battle(single, 3) is single
    with pytest.raises(ValueError):
        select_battle({"battles": []}, 1)


def test_group_of_与_max_hp_of():
    assert group_of(make_input([make_unit(0, 1, 0)])) == "对打"
    white = make_unit(1, 9, 0, race_id=WHITEBOARD_RACE)
    assert group_of(make_input([make_unit(0, 1, 0), white])) == "白板"
    units = [make_unit(0, 1, 0, hp=1000),
             dict(make_unit(0, 2, 1, hp=900), initial={"hp": 800, "max_hp": 850}),
             dict(make_unit(1, 3, 0, hp=700), initial={"hp": 600})]
    assert max_hp_of(make_input(units)) == {"0:1": 1000, "0:2": 850, "1:3": 600}


def _tool():
    """按 tools/ 目录导入命令行脚本（与 test_regen_trial_inputs.py 同一做法）。"""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        return importlib.import_module("winrate_benchmark")
    finally:
        sys.path.pop(0)


def test_run_case_一场一对一是确定的():
    tool = _tool()
    inp = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    before = copy.deepcopy(inp)
    sims = tool.run_case(inp, {}, 3, 0, 20)
    assert inp == before                                  # 不改调用方的输入
    assert [item["seed"] for item in sims] == [0, 1, 2]
    assert all(item["error"] is None for item in sims)
    assert all(item["winner"] in (0, 1) for item in sims)
    assert all(item["rounds"] and item["rounds"] > 0 for item in sims)
    # 第 0 回合 = 开战生命（面板生命，没有 initial）
    assert sims[0]["curve"][0] == {"0:1": 1000, "1:2": 1000}
    again = tool.run_case(inp, {}, 3, 0, 20)
    assert [(item["seed"], item["winner"], item["reason"], item["rounds"]) for item in sims] == \
           [(item["seed"], item["winner"], item["reason"], item["rounds"]) for item in again]


def _cli_files(tmp_path):
    """在 tmp_path 里摆好一份输入、一份战报底部与用例清单，返回 (inputs, cases, insp)。"""
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    inp = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    (inputs / "duel.json").write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    battle = {"reported_winner": 0,
              "fighters": [_fighter(0, 1, 1000), _fighter(1, 2, 1000)],
              "actions": [_action(2, {"team_id": 0, "fighter_id": 1, "reported_hp": 1000},
                                  [{"team_id": 1, "fighter_id": 2, "reported_hp": 0}])]}
    inspection = tmp_path / "inspection.json"
    inspection.write_text(json.dumps({"battles": [battle]}, ensure_ascii=False), encoding="utf-8")
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"name": "duel", "input": "ignored.json",
                                  "inspection": str(inspection), "battle": 1}]),
                     encoding="utf-8")
    return inputs, cases, inspection


def test_main_写出三处输出(tmp_path, capsys):
    tool = _tool()
    inputs, cases, _insp = _cli_files(tmp_path)
    out = tmp_path / "out"
    code = tool.main(["--inputs", str(inputs), "--out", str(out), "--cases", str(cases),
                      "--seeds", "2", "--plugins", str(tmp_path / "plugins")])
    assert code == 0
    printed = capsys.readouterr().out
    assert "[1/1] duel 对打 P=" in printed
    case_file = json.loads((out / "cases" / "duel.json").read_text(encoding="utf-8"))
    assert [item["seed"] for item in case_file["sims"]] == [0, 1]
    assert all("curve" not in item and "log" not in item for item in case_file["sims"])
    assert case_file["seeds"] == 2 and case_file["errors"] == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["params"]["seeds"] == 2 and summary["params"]["ran"] == 1
    assert summary["aggregate"]["全部"]["cases"] == 1
    assert summary["cases"][0]["name"] == "duel" and "divergence" in summary["cases"][0]
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "duel" in report and "对打" in report and "逐场" in report


def test_main_缺数据时跳过或失败(tmp_path, capsys):
    tool = _tool()
    _inputs, cases, _insp = _cli_files(tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "out"
    assert tool.main(["--inputs", str(empty), "--out", str(out), "--cases", str(cases),
                      "--seeds", "1", "--skip-missing"]) == 0
    assert "跳过（缺少数据） duel" in capsys.readouterr().out
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["cases"] == [] and summary["params"]["skipped"] == 1
    assert tool.main(["--inputs", str(empty), "--out", str(tmp_path / "out2"),
                      "--cases", str(cases), "--seeds", "1"]) == 1
