# -*- coding: utf-8 -*-
"""Phase 2 修复 3：攻方 affix 双链路冲突显性化 + 校准可选敏感性诊断。

- `runner.affix_conflict_block`：`defender_same_as_attacker` → 冲突 True + 中文说明；
- `pvp_calibration.affix_sensitivity`：只对「代码里真的写了 a=0」的样本跑 a=3/a=6；
- CLI `--affix-sensitivity` 默认关闭（零性能开销）；
- `engine_predict(affix_override=)` 走 left_spec 的「显式 > 代码 > 0」优先级链。
"""
import importlib.util
import os
import types

import pytest

from aoqi_sim import pvp_calibration as pc
from aoqi_sim.solver import runner as runner_mod
from tests.sim.test_affix_left_from_code import code_with_affix

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _cli_module():
    """加载 tools/pvp_calibration.py（tools/ 不是包，按文件路径加载避免污染 sys.path）。"""
    path = os.path.join(ROOT, "tools", "pvp_calibration.py")
    spec = importlib.util.spec_from_file_location("pvp_calibration_cli_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ================================================================ 1) affix_conflict 标志

def test_affix_conflict_flag_when_default_assumption():
    block = runner_mod.affix_conflict_block("defender_same_as_attacker")
    assert block["affix_conflict"] is True
    note = block["affix_conflict_note"]
    assert isinstance(note, str) and note
    assert "守阵同款" in note
    assert "不可直接互比" in note
    assert "a=0" in note or "0" in note


@pytest.mark.parametrize("source", ["explicit", "code", "zero", "default", None])
def test_affix_conflict_flag_absent_for_explicit_sources(source):
    block = runner_mod.affix_conflict_block(source)
    assert block["affix_conflict"] is False
    assert block["affix_conflict_note"] is None


def test_affix_conflict_keys_are_booleans_and_report_ready():
    """报告顶层字段类型固定（bool / 字符串或 None），下游 JSON 不会出现 0/1 混淆。"""
    for source in ("defender_same_as_attacker", "explicit"):
        block = runner_mod.affix_conflict_block(source)
        assert type(block["affix_conflict"]) is bool
        assert block["affix_conflict_note"] is None or isinstance(block["affix_conflict_note"], str)


# ================================================================ 2) affix_sensitivity 数据

def _fake_engine(monkeypatch, mapping):
    calls = []

    def fake_engine_predict(sample, **kwargs):
        affix = kwargs.get("affix_override")
        calls.append({"sample_id": sample.get("sample_id"), "affix": affix})
        return {"predicted_win_prob": mapping[affix]}

    monkeypatch.setattr(pc, "engine_predict", fake_engine_predict)
    return calls


def test_affix_sensitivity_only_uses_code_zero_samples(monkeypatch):
    calls = _fake_engine(monkeypatch, {None: 0.8, 3: 0.2, 6: 0.5})
    samples = [
        {"sample_id": "a", "attacker_formation_code": code_with_affix(0)},
        {"sample_id": "b", "attacker_formation_code": code_with_affix(None)},   # default ≠ code
        {"sample_id": "c", "attacker_formation_code": code_with_affix(6)},      # 非 0 档
    ]
    block = pc.affix_sensitivity(samples, src={}, plugins={}, seeds=(0, 1))
    assert block["enabled"] is True
    assert block["affected"] == ["a"] and block["affected_count"] == 1
    assert block["values"] == [3, 6] and block["seeds"] == [0, 1]
    assert block["base_affix"] == 0 and block["affix_source"] == "code"
    assert block["baseline"]["mean_win_rate"] == pytest.approx(0.8)
    assert block["by_value"]["3"]["mean_win_rate"] == pytest.approx(0.2)
    assert block["by_value"]["3"]["delta_win_rate"] == pytest.approx(-0.6)
    assert block["by_value"]["6"]["delta_win_rate"] == pytest.approx(-0.3)
    flips = block["by_value"]["3"]["flips"]
    assert [item["sample_id"] for item in flips] == ["a"]
    assert flips[0]["baseline_winner"] == 0 and flips[0]["value_winner"] == 1
    assert block["by_value"]["6"]["flip_count"] == 1
    # 只有受影响样本被重跑：3 个档位（None/3/6）× 1 场，default/非 0 档样本一次都不仿真
    assert sorted({call["sample_id"] for call in calls}) == ["a"]
    assert [call["affix"] for call in calls] == [None, 3, 6]


def test_affix_sensitivity_empty_when_no_code_zero_samples(monkeypatch):
    calls = _fake_engine(monkeypatch, {None: 0.5, 3: 0.5, 6: 0.5})
    block = pc.affix_sensitivity([{"sample_id": "b",
                                   "attacker_formation_code": code_with_affix(None)}],
                                 src={}, plugins={})
    assert block["affected_count"] == 0 and block["rows"] == []
    assert calls == []
    assert any("a=0" in text for text in block["warnings"])


def test_affix_sensitivity_records_per_sample_errors(monkeypatch):
    def fake_engine_predict(sample, **kwargs):
        if kwargs.get("affix_override") == 3:
            raise RuntimeError("模拟失败")
        return {"predicted_win_prob": 0.7 if kwargs.get("affix_override") is None else 0.6}

    monkeypatch.setattr(pc, "engine_predict", fake_engine_predict)
    block = pc.affix_sensitivity([{"sample_id": "a",
                                   "attacker_formation_code": code_with_affix(0)}],
                                 src={}, plugins={}, baseline_probs={"a": 0.7})
    assert "a" in block["by_value"]["3"]["errors"]
    assert block["by_value"]["3"]["evaluated"] == 0
    assert block["by_value"]["6"]["evaluated"] == 1


def test_affix_sensitivity_markdown_section():
    block = {"enabled": True, "values": [3, 6], "seeds": [0],
             "affix_source": "code", "base_affix": 0,
             "affected": ["a"], "affected_count": 1,
             "baseline": {"evaluated": 1, "mean_win_rate": 0.8},
             "by_value": {
                 "3": {"evaluated": 1, "mean_win_rate": 0.2, "delta_win_rate": -0.6,
                       "flips": [{"sample_id": "a", "baseline_winner": 0, "value_winner": 1,
                                  "baseline_prob": 0.8, "value_prob": 0.2}],
                       "flip_count": 1, "errors": {}},
                 "6": {"evaluated": 1, "mean_win_rate": 0.5, "delta_win_rate": -0.3,
                       "flips": [], "flip_count": 0, "errors": {}},
             },
             "rows": [], "warnings": [], "note": "Δwin_rate = 该档位下我方预测胜率均值 − a=0 基线均值"}
    report = pc.build_report({"affix_sensitivity": block, "warnings": []}, None)
    markdown = pc.render_report_markdown(report)
    assert "攻方阵型加成敏感性" in markdown
    assert "a=3" in markdown and "a=6" in markdown
    assert "胜负翻转" in markdown and "a" in markdown
    assert "-60.00pp" in markdown


# ================================================================ 3) CLI 默认关闭 + 传参

def test_cli_affix_sensitivity_is_off_by_default():
    module = _cli_module()
    parser = module.build_parser()
    assert parser.parse_args(["eval"]).affix_sensitivity is False
    assert parser.parse_args(["diagnose"]).affix_sensitivity is False
    assert parser.parse_args(["eval", "--affix-sensitivity"]).affix_sensitivity is True
    assert parser.parse_args(["diagnose", "--affix-sensitivity"]).affix_sensitivity is True


def test_attach_affix_sensitivity_default_off_and_needs_run_sim():
    module = _cli_module()
    evaluation = {"warnings": []}
    module._attach_affix_sensitivity(types.SimpleNamespace(affix_sensitivity=False), [],
                                      evaluation, None, None, None)
    assert "affix_sensitivity" not in evaluation
    module._attach_affix_sensitivity(types.SimpleNamespace(affix_sensitivity=True, run_sim=False),
                                      [], evaluation, None, None, None)
    assert "affix_sensitivity" not in evaluation
    assert any("--affix-sensitivity" in text for text in evaluation["warnings"])


def test_engine_predict_affix_override_uses_left_spec(monkeypatch):
    """显式档位必须走 left_spec（「显式 > 代码 > 0」），默认 None 时 left_spec 保持 None。"""
    captured = []

    def fake_pvp_input(src, code, roster, opponent, scene_name, presets, plugins, **kwargs):
        captured.append(kwargs)
        raise RuntimeError("stop-here")

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr(pc, "load_roster", lambda path: {"pets": []})
    monkeypatch.setattr(pc, "_resolve_real_battle", lambda sample, notes: None)
    sample = {"attacker_formation_code": "AQx=LEGEND", "scene": "arena",
              "attacker_roster_path": "dummy.json",
              "defender": {"cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "records": {}}}
    with pytest.raises(pc.EngineUnavailable, match="stop-here"):
        pc.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, presets={},
                          seeds=(0,), affix_override=3)
    assert captured[0]["left_spec"] == {"affix": 3, "scene_plugins_off": [],
                                         "scene_plugins_add": []}
    with pytest.raises(pc.EngineUnavailable, match="stop-here"):
        pc.engine_predict(sample, src={"ok": True}, plugins={"ok": True}, presets={}, seeds=(0,))
    assert "left_spec" not in captured[1]          # 默认不传，旧调用逐位不变