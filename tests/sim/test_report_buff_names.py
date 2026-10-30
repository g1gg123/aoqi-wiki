# -*- coding: utf-8 -*-
"""战报 buffId → 引擎状态名对照表、候选生成与命令行：合成数据测试。"""
import json
import os

import pytest

from aoqi_sim import report_buff_names
from aoqi_sim.report_buff_names import candidates, render_markdown
from aoqi_sim.state_timeline import compare, normalize_status_name


# ------------------------------------------------------------------ 合成数据
def _pos(record, phase=None, round_=1):
    """一个位置（战报侧/引擎侧共用；引擎侧没有 phase）。"""
    return {"record": record, "round": round_, "team_turns": {"0": 0, "1": 0},
            "phase": phase, "changeset": None}


def _start(record=0, round_=0):
    """开战位置：战报侧 phase「开战」，引擎侧 record None + 第 0 大回合。"""
    return {"record": record, "round": round_, "team_turns": {"0": 0, "1": 0},
            "phase": "开战", "changeset": None}


def _interval(start, end=None):
    """一个区间；字段与 state_timeline._new_interval 一致。"""
    return {"start": start, "end": end, "refresh": [], "effects": [],
            "rounds_elapsed": None, "team_turns_elapsed": None, "records_elapsed": None,
            "duration": None, "end_reason": None}


def _report_tl(units):
    return {"source": "report", "units": units, "deaths": {},
            "turn_marks": [], "warnings": []}


def _sim_tl(units):
    return {"source": "sim", "units": units, "turn_marks": [], "warnings": []}


def _unit(statuses):
    return {"name": None, "race_id": None, "statuses": statuses,
            "unattributed_effects": []}


def _report_status(buff_id, name, intervals):
    return {"buff_id": buff_id, "name": name, "intervals": intervals}


def _sim_status(name, intervals):
    return {"buff_id": None, "name": name, "intervals": intervals}


def _by_buff_id(entries, buff_id):
    for entry in entries:
        if entry.get("kind") == "report" and entry.get("buff_id") == buff_id:
            return entry
    raise AssertionError("没有 buffId %s 的条目" % buff_id)


def _engine_entry(entries, name):
    for entry in entries:
        if entry.get("kind") == "engine" and entry.get("name") == name:
            return entry
    raise AssertionError("没有引擎名 %s 的条目" % name)


# ------------------------------------------------------------------ 查表优先级
def test_normalize_priority_alias_table_report_ids_prefix(monkeypatch):
    monkeypatch.setitem(report_buff_names.BUFF_ENGINE_NAMES, 900001, "表名")
    # aliases 优先于对照表
    assert normalize_status_name("通用-表名", 900001, {900001: "别名"}) == "别名"
    # 对照表优先于按官方名去前缀；没有官方名也能查
    assert normalize_status_name("通用-别的名字", 900001) == "表名"
    assert normalize_status_name(None, 900001) == "表名"
    # 对照表优先于 status.REPORT_BUFF_IDS 反查（40165 → 连携储备）
    monkeypatch.setitem(report_buff_names.BUFF_ENGINE_NAMES, 40165, "表名")
    assert normalize_status_name("通用-连携储备", 40165) == "表名"
    # 表里没有时退回 REPORT_BUFF_IDS 反查
    monkeypatch.delitem(report_buff_names.BUFF_ENGINE_NAMES, 40165)
    assert normalize_status_name("随便什么", 40165) == "连携储备"
    # 都不在：按官方名去前缀、去括号说明、补间隔号
    assert normalize_status_name("通用-隐身（大回合移除）", 900002) == "隐身"
    assert normalize_status_name("神运用-集中横向", 900003) == "集中·横向"


def test_table_and_evidence_are_consistent():
    assert set(report_buff_names.BUFF_ENGINE_NAMES) == set(report_buff_names.EVIDENCE)
    for buff_id, engine_name in report_buff_names.BUFF_ENGINE_NAMES.items():
        evidence = report_buff_names.EVIDENCE[buff_id]
        assert evidence["engine"] == engine_name
        assert evidence["exact"] >= 1 and evidence["ratio"] > 0
        assert evidence["examples"] and evidence["why"]
        # 已入表的引擎名不再算「仅引擎」
        assert engine_name not in report_buff_names.ENGINE_ONLY
    for buff_id, value in report_buff_names.REPORT_ONLY.items():
        assert isinstance(buff_id, int)
        category, reason = value
        assert category in ("纯显示", "引擎未建模")
        assert reason


def test_compare_normalize_false_skips_table(monkeypatch):
    monkeypatch.setitem(report_buff_names.BUFF_ENGINE_NAMES, 900001, "甲")
    report_tl = _report_tl({"0:1": _unit([
        _report_status(900001, "通用-甲状态", [_interval(_pos(5), _pos(9))])])})
    sim_tl = _sim_tl({"0:1": _unit([
        _sim_status("甲", [_interval(_pos(5), _pos(9))])])})

    assert compare(report_tl, sim_tl)["summary"]["counts"]["一致"] == 1
    raw = compare(report_tl, sim_tl, normalize=False)
    assert raw["summary"]["counts"]["一致"] == 0
    assert raw["summary"]["counts"]["只在战报"] == 1
    assert raw["summary"]["counts"]["只在模拟"] == 1


# ------------------------------------------------------------------ 候选
def test_candidates_exact_near_and_ratio():
    report_tl = _report_tl({"0:1": _unit([
        _report_status(900010, "通用-甲状态", [
            _interval(_pos(5), _pos(9)),
            _interval(_pos(10), _pos(12)),
            _interval(_pos(20), _pos(25))])])})
    sim_tl = _sim_tl({"0:1": _unit([
        _sim_status("甲", [
            _interval(_pos(5), _pos(9)),
            _interval(_pos(11), _pos(13)),          # 比战报晚 1 条：near
            _interval(_pos(20), _pos(25))])])})

    entries = candidates([(report_tl, sim_tl, "case-a")], {})
    entry = _by_buff_id(entries, 900010)
    top = entry["top"][0]

    assert top["name"] == "甲"
    assert top["exact"] == 2
    assert top["near"] == 1
    assert top["hits"] == 3
    assert top["ratio"] == 1.0                      # 3 次命中 ÷ 3 个战报区间
    assert top["cases"] == 1
    assert top["examples"][0] == ["case-a", "0:1", 5]
    assert entry["report_intervals"] == 3
    assert entry["verdict"] == "待人工"             # 只 1 场，不够「建议入表」


def test_candidates_four_verdicts_and_engine_only():
    catalog = {"900012": {"name": "通用-丙状态-计数", "desc": "丙的说明"}}
    report_tl_a = _report_tl({
        "0:1": _unit([_report_status(900011, "通用-乙", [_interval(_pos(5))])]),
        "0:2": _unit([_report_status(900012, "通用-丙状态-计数", [
            _interval(_pos(1)), _interval(_pos(5)), _interval(_pos(9))])]),
        "0:3": _unit([_report_status(900013, "通用-丁状态", [
            _interval(_pos(1)), _interval(_pos(2)), _interval(_pos(3)),
            _interval(_pos(4))])]),
        "0:4": _unit([_report_status(900014, "通用-戊", [_interval(_pos(7))])]),
    })
    sim_tl_a = _sim_tl({
        "0:1": _unit([_sim_status("乙", [_interval(_pos(5))])]),
        "0:2": _unit([_sim_status("丙", [
            _interval(_pos(1)), _interval(_pos(5)), _interval(_pos(9))])]),
        "0:3": _unit([_sim_status("丁", [_interval(_pos(1))])]),
        "0:4": _unit([]),
        "0:5": _unit([_sim_status("己", [_interval(_pos(30))])]),
    })
    report_tl_b = _report_tl({
        "0:2": _unit([_report_status(900012, "通用-丙状态-计数", [_interval(_pos(2))])]),
    })
    sim_tl_b = _sim_tl({
        "0:2": _unit([_sim_status("丙", [_interval(_pos(2))])]),
    })

    entries = candidates([(report_tl_a, sim_tl_a, "case-a"),
                           (report_tl_b, sim_tl_b, "case-b")], catalog)

    # 已一致：当前归一就是 top1
    assert _by_buff_id(entries, 900011)["current_name"] == "乙"
    assert _by_buff_id(entries, 900011)["verdict"] == "已一致"
    # 建议入表：exact 4、ratio 1.0、2 场、名称包含引擎名
    suggested = _by_buff_id(entries, 900012)
    assert suggested["verdict"] == "建议入表"
    assert suggested["top"][0]["exact"] == 4
    assert suggested["top"][0]["ratio"] == 1.0
    assert suggested["top"][0]["cases"] == 2
    assert suggested["name_hint"] is True
    # 待人工：有命中但比例不够（exact 1 + near 1）
    pending = _by_buff_id(entries, 900013)
    assert pending["verdict"] == "待人工"
    assert pending["top"][0]["exact"] == 1
    assert pending["top"][0]["near"] == 1
    assert pending["top"][0]["ratio"] == 0.5
    # 无对应：没有任何引擎区间在附近
    assert _by_buff_id(entries, 900014)["verdict"] == "无对应"
    # 仅引擎：战报没有同名状态、也没入表
    engine_only = _engine_entry(entries, "己")
    assert engine_only["sim_intervals"] == 1
    assert engine_only["cases"] == 1
    assert engine_only["examples"][0][0] == "case-a"


def test_candidates_skip_bad_pairs_and_use_catalog_name():
    report_tl = _report_tl({"0:1": _unit([
        _report_status(900015, "战报原名", [_interval(_pos(3))])])})
    sim_tl = _sim_tl({"0:1": _unit([_sim_status("引擎名", [_interval(_pos(3))])])})
    catalog = {"900015": {"name": "官方名", "desc": "说明"}}

    entries = candidates([None, ("只有一项",), (report_tl, sim_tl, "case-a")], catalog)

    entry = _by_buff_id(entries, 900015)
    assert entry["official_name"] == "官方名"
    assert entry["desc"] == "说明"
    assert entry["top"][0]["name"] == "引擎名"


def test_render_markdown_has_verdict_sections():
    result = {"cases": 1, "skipped": [], "min_count": 3, "min_ratio": 0.8,
              "entries": [
                  {"kind": "report", "buff_id": 900001, "official_name": "官方甲",
                   "desc": None, "report_intervals": 5, "current_name": "官方甲",
                   "top": [{"name": "甲", "exact": 3, "near": 0, "hits": 3,
                            "ratio": 0.6, "cases": 2,
                            "examples": [["case-a", "0:1", 5]]}],
                   "name_hint": True, "verdict": "建议入表"},
                  {"kind": "engine", "name": "引擎乙", "sim_intervals": 7,
                   "cases": 3, "examples": [["case-a", "0:2", 9]], "verdict": "仅引擎"},
              ]}

    text = render_markdown(result)

    assert "## 建议入表（1）" in text
    assert "## 仅引擎（1）" in text
    assert "900001" in text and "引擎乙" in text
    assert "exact 3" in text


# ------------------------------------------------------------------ 命令行
def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def _minimal_inspection(buff_id):
    return {"battles": [{
        "fighters": [{"team_id": 0, "fighter_id": 1, "name": "甲", "raw": {"bfs": ""}}],
        "actions": [{"index": 1, "kind": "skill", "reported_round_number": 1,
                     "reported_player_round_number": 1,
                     "source": {"team_id": 0, "fighter_id": 1},
                     "display_buffs": [{"phase": "结算后", "items": [
                         {"team_id": 0, "fighter_id": 1, "buff_id": buff_id,
                          "display_type": 1, "changeset": 1}]}],
                     "targets": []}]}]}


def _minimal_log():
    return {"log": [{"type": "大回合开始", "round": 1, "record": 0, "seq": 1},
                    {"type": "状态", "unit": "0:1", "name": "甲", "outcome": "added",
                     "record": 1, "seq": 2}]}


def test_cli_writes_two_files(tmp_path, monkeypatch):
    from tools import buff_name_candidates as tool

    replays = tmp_path / "reg"
    (replays / "ok").mkdir(parents=True)
    inspection_path = tmp_path / "inspection.json"
    catalog_path = tmp_path / "catalog.json"
    _write_json(str(inspection_path), _minimal_inspection(900020))
    _write_json(str(catalog_path), {"900020": {"name": "通用-甲"}})
    _write_json(str(replays / "ok" / "replay.json"), _minimal_log())
    monkeypatch.setattr(tool, "CASES",
                        [("ok", "input.json", str(inspection_path), 1)])
    out = str(tmp_path / "out")

    assert tool.main(["--replays", str(replays), "--catalog", str(catalog_path),
                      "--out", out]) == 0

    assert os.path.exists(os.path.join(out, "candidates.json"))
    assert os.path.exists(os.path.join(out, "candidates.md"))
    assert not os.path.exists(os.path.join(out, "candidates.json.tmp"))
    with open(os.path.join(out, "candidates.json"), encoding="utf-8") as stream:
        result = json.load(stream)
    assert result["cases"] == 1
    assert result["min_count"] == 3 and result["min_ratio"] == 0.8
    entry = _by_buff_id(result["entries"], 900020)
    assert entry["top"][0]["exact"] == 1
    with open(os.path.join(out, "candidates.md"), encoding="utf-8") as stream:
        text = stream.read()
    assert "战报 buffId → 引擎状态名候选" in text
    assert "## 已一致（1）" in text


def test_cli_skips_missing_case(tmp_path, monkeypatch):
    from tools import buff_name_candidates as tool

    replays = tmp_path / "reg"
    replays.mkdir()
    inspection_path = tmp_path / "inspection.json"
    catalog_path = tmp_path / "catalog.json"
    _write_json(str(inspection_path), _minimal_inspection(900020))
    _write_json(str(catalog_path), {"900020": {"name": "通用-甲"}})
    monkeypatch.setattr(tool, "CASES",
                        [("missing", "input.json", str(inspection_path), 1)])
    out = str(tmp_path / "out")

    assert tool.main(["--replays", str(replays), "--catalog", str(catalog_path),
                      "--out", out]) == 0

    with open(os.path.join(out, "candidates.json"), encoding="utf-8") as stream:
        result = json.load(stream)
    assert result["cases"] == 0
    assert result["skipped"] == [{"case": "missing",
                                  "reason": "回归输出里没有 replay.json"}]


def test_cli_bad_input_returns_2(tmp_path, monkeypatch):
    from tools import buff_name_candidates as tool

    replays = tmp_path / "reg"
    replays.mkdir()
    bad_catalog = tmp_path / "catalog.json"
    _write_json(str(bad_catalog), ["不是对象"])
    monkeypatch.setattr(tool, "CASES", [])
    out = str(tmp_path / "out")

    assert tool.main(["--replays", str(replays), "--catalog", str(bad_catalog),
                      "--out", out]) == 2
    assert tool.main(["--replays", str(tmp_path / "nope"), "--catalog", str(bad_catalog),
                      "--out", out]) == 2
