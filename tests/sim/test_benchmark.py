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


def test_summarize_case_出错原因去重与整场失败():
    outcome = {"winner": 0, "draw": False, "rounds": 3}
    sims = [_sim(0, 0), _sim(1, None, error="SimulationError: 事件数超过上限 20000"),
            _sim(2, None, error="SimulationError: 事件数超过上限 20000"),
            _sim(3, None, error="RuntimeError: 别的错")]
    case = summarize_case("f", "白板", outcome, sims, {}, MAX_HP)
    assert case["errors"] == 3 and case["all_failed"] is False
    # 按次数多少排序，次数相同按文字
    assert case["error_messages"] == [["SimulationError: 事件数超过上限 20000", 2],
                                      ["RuntimeError: 别的错", 1]]
    all_bad = summarize_case("g", "白板", outcome, [_sim(0, None, error="甲"), _sim(1, None, error="甲")],
                             {}, MAX_HP)
    assert all_bad["errors"] == 2 and all_bad["all_failed"] is True
    assert all_bad["p_reported"] is None and all_bad["correct"] is None
    # 没有出错种子时两个字段都还是齐的
    clean = summarize_case("h", "对打", outcome, [_sim(0, 0)], {}, MAX_HP)
    assert clean["error_messages"] == [] and clean["all_failed"] is False


def test_case_error_text_三种写法():
    from aoqi_sim.benchmark import case_error_text
    assert case_error_text({"error": "子进程异常退出（退出码 1）"}) == "子进程异常退出（退出码 1）"
    text = case_error_text({"errors": 3, "seeds": 4,
                            "error_messages": [["甲", 2], ["乙", 1]]})
    assert text == "甲×2；乙×1"
    many = case_error_text({"error_messages": [["丁", 2], ["甲", 1], ["乙", 1], ["丙", 1]]})
    assert "丁×2" in many and "另有 1 条" in many
    assert case_error_text({"errors": 1, "error_messages": []}) == "未记录原因"
    assert case_error_text({}) == "未记录原因"


def test_aggregate_两个分组与全部():
    cases = [
        {"name": "a", "group": "对打", "correct": True, "brier": 0.0, "rounds_diff": 1},
        {"name": "b", "group": "对打", "correct": False, "brier": 0.25, "rounds_diff": -2},
        {"name": "c", "group": "白板", "correct": None, "brier": None, "rounds_diff": None},
    ]
    summary = aggregate(cases)
    assert list(summary) == ["对打", "白板", "全部"]
    assert summary["对打"] == {"cases": 2, "scored": 2, "correct": 1, "accuracy": 0.5,
                               "brier_mean": 0.125, "rounds_diff_abs_mean": 1.5,
                               "error_cases": 0, "error_seeds": 0}
    assert summary["白板"]["cases"] == 1 and summary["白板"]["scored"] == 0
    assert summary["白板"]["accuracy"] is None
    assert summary["白板"]["brier_mean"] is None
    assert summary["白板"]["rounds_diff_abs_mean"] is None
    assert summary["全部"]["cases"] == 3 and summary["全部"]["scored"] == 2
    assert summary["全部"]["correct"] == 1
    assert summary["全部"]["brier_mean"] == pytest.approx(0.125)
    assert summary["全部"]["rounds_diff_abs_mean"] == pytest.approx(1.5)
    assert aggregate([])["全部"]["accuracy"] is None


def test_aggregate_出错场次与出错种子数():
    cases = [
        {"name": "a", "group": "对打", "correct": False, "brier": 0.25, "rounds_diff": 1, "errors": 1},
        {"name": "b", "group": "对打", "correct": None, "brier": None, "rounds_diff": None,
         "errors": 30, "all_failed": True},
        {"name": "c", "group": "对打", "correct": None, "brier": None, "rounds_diff": None,
         "errors": 30, "error": "子进程异常退出（退出码 1）"},
        {"name": "d", "group": "对打", "correct": True, "brier": 0.0, "rounds_diff": 0},
    ]
    summary = aggregate(cases)
    assert summary["对打"]["error_cases"] == 2      # b 全错、c 整场没跑起来；a 只有 1 个种子出错
    assert summary["对打"]["error_seeds"] == 61
    assert summary["对打"]["scored"] == 2 and summary["对打"]["correct"] == 1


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


def test_report_markdown_出错场次段():
    cases = [
        {"name": "崩场", "group": "白板", "correct": None, "brier": None, "rounds_diff": None,
         "reported_winner": 0, "predicted_winner": None, "p_reported": None, "reported_rounds": 3,
         "sim_rounds_median": None, "unsupported_count": 0, "errors": 30, "seeds": 30,
         "all_failed": True, "error_messages": [["SimulationError: 事件数超过上限 20000", 30]]},
        {"name": "干净场", "group": "对打", "correct": True, "brier": 0.0, "rounds_diff": 1,
         "reported_winner": 0, "predicted_winner": 0, "p_reported": 1.0, "reported_rounds": 3,
         "sim_rounds_median": 4, "unsupported_count": 0, "errors": 0, "seeds": 30},
    ]
    text = report_markdown({"params": {}, "aggregate": aggregate(cases), "cases": cases})
    assert "## 出错场次" in text
    section = text.split("## 出错场次")[1].split("## 血量偏离")[0]
    assert "崩场" in section and "30/30" in section and "事件数超过上限 20000" in section
    assert "干净场" not in section
    # 汇总表里也有「出错场次」列
    assert "| 出错场次 |" in text
    assert "全部场次都没有出错种子" in report_markdown({"cases": [cases[1]]})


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


def test_run_case_事件上限可放大():
    tool = _tool()
    inp = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    tiny = tool.run_case(inp, {}, 1, 0, 20, 2)
    assert tiny[0]["error"] and "事件数超过上限 2" in tiny[0]["error"]
    # 不给 max_events 时沿用引擎默认，正常跑完
    normal = tool.run_case(inp, {}, 1, 0, 20)
    assert normal[0]["error"] is None and normal[0]["winner"] in (0, 1)
    # 放大上限也能跑完同一场
    big = tool.run_case(inp, {}, 1, 0, 20, 200000)
    assert big[0]["error"] is None and big[0]["winner"] == normal[0]["winner"]


def _namespace(**over):
    """命令行参数对象：只带 child_command 用到的字段，其余给默认值。"""
    import argparse
    base = {"inputs": "in", "out": "out", "cases": None, "seeds": 30, "seed": 0,
            "max_rounds": 100, "max_events": None, "only": None, "skip_missing": False,
            "isolate": True, "single_case": None, "plugins": "plugins"}
    base.update(over)
    return argparse.Namespace(**base)


def test_child_command_沿用父进程参数():
    tool = _tool()
    args = _namespace(cases="cases.json", max_events=200000, only="白板", skip_missing=True)
    item = {"name": "某场", "input": os.path.join("in", "某场.json"),
            "inspection": os.path.join("battle", "insp.json"), "number": 2}
    cmd = tool.child_command(args, item)
    assert cmd[0] == sys.executable
    assert cmd[1].endswith(os.path.join("tools", "winrate_benchmark.py"))
    for flag, value in (("--single-case", "某场"),
                        ("--single-input", os.path.abspath(item["input"])),
                        ("--single-inspection", os.path.abspath(item["inspection"])),
                        ("--single-battle", "2"),
                        ("--inputs", os.path.abspath("in")), ("--out", os.path.abspath("out")),
                        ("--plugins", os.path.abspath("plugins")),
                        ("--seeds", "30"), ("--seed", "0"), ("--max-rounds", "100"),
                        ("--max-events", "200000")):
        assert cmd[cmd.index(flag) + 1] == value
    # 不再把整份清单传下去：子进程只跑这一场，缺数据的场次拖不垮它
    assert "--cases" not in cmd and "--only" not in cmd
    # 没给 max_events 时不传，交给引擎默认
    assert "--max-events" not in tool.child_command(_namespace(), item)


def test_crash_reason_访问违例写成十六进制():
    tool = _tool()
    text = tool.crash_reason(-1073741819, "  File \"x.py\"\n  坏掉了 ")
    assert "0xC0000005" in text and "-1073741819" in text and "坏掉了" in text
    assert tool.crash_reason(1, "") == "子进程异常退出（退出码 1）"
    assert tool.crash_reason(3, "\n\n") == "子进程异常退出（退出码 3）"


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


def test_isolate_真子进程跑通(tmp_path, capsys):
    tool = _tool()
    inputs, cases, _insp = _cli_files(tmp_path)
    out = tmp_path / "out"
    code = tool.main(["--inputs", str(inputs), "--out", str(out), "--cases", str(cases),
                      "--seeds", "2", "--plugins", str(tmp_path / "plugins"), "--isolate"])
    assert code == 0
    printed = capsys.readouterr().out
    assert "[1/1] duel 对打" in printed
    case_file = json.loads((out / "cases" / "duel.json").read_text(encoding="utf-8"))
    assert [item["seed"] for item in case_file["sims"]] == [0, 1]
    assert case_file["errors"] == 0 and case_file["all_failed"] is False
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["params"]["isolate"] is True
    assert summary["aggregate"]["全部"]["error_cases"] == 0
    assert summary["aggregate"]["全部"]["scored"] == 1


def test_isolate_子进程崩溃只丢该场(tmp_path, capsys, monkeypatch):
    tool = _tool()
    inputs, cases, _insp = _cli_files(tmp_path)

    def crash(cmd):
        return -1073741819, "", "  File \"engine.py\"\nMemoryError: 访问冲突"

    monkeypatch.setattr(tool, "_run_child", crash)
    out = tmp_path / "out"
    code = tool.main(["--inputs", str(inputs), "--out", str(out), "--cases", str(cases),
                      "--seeds", "3", "--plugins", str(tmp_path / "plugins"), "--isolate"])
    assert code == 0                                     # 单场崩了不中断整批
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    case = summary["cases"][0]
    assert case["all_failed"] is True and case["errors"] == 3 and case["seeds"] == 3
    assert "0xC0000005" in case["error"] and "MemoryError" in case["error"]
    assert case["reported_winner"] == 0                  # 战报胜负仍然读出来（只用来对照）
    assert case["correct"] is None and case["brier"] is None
    assert summary["aggregate"]["全部"]["error_cases"] == 1
    assert summary["aggregate"]["全部"]["scored"] == 0
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "## 出错场次" in report and "0xC0000005" in report
    assert "出错：子进程异常退出" in capsys.readouterr().out

    # 子进程正常退出但没写出结果文件：同样只丢这一场，原因写明
    monkeypatch.setattr(tool, "_run_child", lambda cmd: (0, "", ""))
    out2 = tmp_path / "out2"
    assert tool.main(["--inputs", str(inputs), "--out", str(out2), "--cases", str(cases),
                      "--seeds", "1", "--plugins", str(tmp_path / "plugins"), "--isolate"]) == 0
    summary2 = json.loads((out2 / "summary.json").read_text(encoding="utf-8"))
    assert "没有写出结果文件" in summary2["cases"][0]["error"]


def _two_case_files(tmp_path):
    """两份同构用例（duel / duel2）：用来验证并发与串行输出逐字节一致。"""
    inputs, cases, _insp = _cli_files(tmp_path)
    inp = json.loads((inputs / "duel.json").read_text(encoding="utf-8"))
    (inputs / "duel2.json").write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    items = json.loads(cases.read_text(encoding="utf-8"))
    cases.write_text(json.dumps(items + [dict(items[0], name="duel2")]), encoding="utf-8")
    return inputs, cases


def test_jobs_并发与串行输出逐字节一致(tmp_path):
    tool = _tool()
    inputs, cases = _two_case_files(tmp_path)
    outs = {}
    for jobs in ("1", "2"):
        out = tmp_path / ("out" + jobs)
        code = tool.main(["--inputs", str(inputs), "--out", str(out), "--cases", str(cases),
                          "--seeds", "3", "--plugins", str(tmp_path / "plugins"),
                          "--jobs", jobs])
        assert code == 0
        outs[jobs] = out
    for name in ("summary.json", "report.md", "cases/duel.json", "cases/duel2.json"):
        assert (outs["1"] / name).read_bytes() == (outs["2"] / name).read_bytes(), name
    summary = json.loads((outs["2"] / "summary.json").read_text(encoding="utf-8"))
    # 不新增输出字段（输出格式与旧版一致），也不打乱用例顺序
    assert "jobs" not in summary["params"]
    assert summary["params"]["ran"] == 2
    assert [case["name"] for case in summary["cases"]] == ["duel", "duel2"]


def test_jobs_非法值退回串行():
    tool = _tool()
    for value in (0, -3, "x", None):
        assert tool._jobs_of(_namespace(jobs=value)) == 1
    assert tool._jobs_of(_namespace(jobs=6)) == 6
    assert tool._jobs_of(_namespace()) == 1          # 老调用方没有 jobs 字段时也不炸


def test_child_command_不带_jobs_避免子进程再次并发():
    tool = _tool()
    item = {"name": "某场", "input": "in/x.json", "inspection": "i.json", "number": 1}
    assert "--jobs" not in tool.child_command(_namespace(jobs=8), item)
