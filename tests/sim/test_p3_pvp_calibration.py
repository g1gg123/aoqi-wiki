# -*- coding: utf-8 -*-
"""真实 PVP 配对校准集（aoqi_sim/pvp_calibration.py 与 tools/pvp_calibration.py）的测试。

全部使用 tmp_path / tempfile 临时目录，绝不写仓库的 data/pvp_calibration。
不跑引擎（实时引擎路径只在 CLI 里以「资源不可用 → 降级」的方式冒烟）。
"""
import json
import os
import subprocess
import sys

import pytest

from aoqi_client.formation_code import encode
from aoqi_sim import pvp_calibration as calib
from aoqi_sim.opponents import opponent_from_message

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI = os.path.join(ROOT, "tools", "pvp_calibration.py")
DATA_DIR = os.path.join(ROOT, "data", "pvp_calibration")
# 测试开始时该目录本来就不存在的话，测试结束后也不许被创建（规格「不污染」）
DATA_EXISTED = os.path.exists(DATA_DIR)

CODE = encode({"ps": [{"p": 0, "r": 6471}, {"p": 1, "r": 6491}], "sc": 0})


def _sample(**overrides):
    """一条最小合法样本（可覆盖任意字段）。"""
    sample = {"scene": "arena", "actual_winner": 0, "attacker_formation_code": CODE,
              "defender": {"name": "对手", "defense_buff": 25}}
    sample.update(overrides)
    return sample


def _pred(prob, actual, **overrides):
    """带 sim_prediction 的样本。"""
    return _sample(actual_winner=actual, sim_prediction={"predicted_win_prob": prob}, **overrides)


def _topk(rank, prob, winner=None, code=CODE):
    """recommended_top_k 的一条。"""
    item = {"rank": rank, "formation_code": code, "predicted_win_prob": prob}
    if winner is not None:
        item["actual_winner"] = winner
    return item


def _fields(errors):
    return [item["field"] for item in errors]


def _real_battle():
    """两手的真实战报（action 形状与 battle_report 一致）。"""
    return {"actions": [
        {"kind": "skill", "reported_round_number": 1, "skill_id": 101,
         "source": {"team_id": 0, "fighter_id": 1, "reported_vigour": 100},
         "targets": [{"team_id": 1, "fighter_id": 1, "reported_hp": 500, "reported_vigour": 50,
                      "hit": True, "critical": False, "block": False, "immunity": False,
                      "attack": {"segments": [{"hp": 500, "shield": 0, "vigour": 50}]}}]},
        {"kind": "skill", "reported_round_number": 1, "skill_id": 102,
         "source": {"team_id": 0, "fighter_id": 1, "reported_vigour": 80},
         "targets": [{"team_id": 1, "fighter_id": 1, "reported_hp": 100,
                      "attack": {"segments": [{"hp": 400, "shield": 100, "vigour": 40}]}}]},
    ]}


def _sim_battle():
    """与真实战报前两手对齐、第二手技能号不同（分叉点在 index 1）。"""
    return {"log": [
        {"type": "出手", "actor": "0:1", "skill_id": 101, "kind": "normal", "vigour": 100,
         "seq": 1, "round": 1},
        {"type": "伤害", "actor": "0:1", "target": "1:1", "value": 500, "shield_damage": 0,
         "hp_damage": 500, "hp_after": 500, "seq": 2, "round": 1},
        {"type": "出手", "actor": "0:1", "skill_id": 999, "kind": "ultimate", "vigour": 80,
         "seq": 3, "round": 1},
        {"type": "伤害", "actor": "0:1", "target": "1:1", "value": 300, "shield_damage": 100,
         "hp_damage": 200, "hp_after": 300, "seq": 4, "round": 1},
    ]}


FAKE_PLUGINS = {
    "精灵:101:甲": {"id": "精灵:101:甲", "name": "甲", "status": "待验证",
                  "register": [{"races": [101]}]},
    "精灵:102:乙": {"id": "精灵:102:乙", "name": "乙", "status": "文档确认",
                  "register": [{"races": [102]}]},
    "精灵:202:敌": {"id": "精灵:202:敌", "name": "敌", "status": "待验证",
                  "register": [{"races": [202]}]},
    "英雄技:301111": {"id": "英雄技:301111", "name": "英雄甲", "status": "待验证"},
    "元素技:501111": {"id": "元素技:501111", "name": "元能甲", "status": "待验证"},
}


# ================================================================ 1. Schema 校验
def test_valid_sample_has_no_errors():
    assert calib.validate_sample(_sample()) == []


def test_missing_required_fields():
    errors = calib.validate_sample({})
    assert set(_fields(errors)) == {"scene", "attacker_formation_code", "actual_winner", "defender"}
    assert all(item["code"] == "missing" for item in errors)


@pytest.mark.parametrize("winner", [2, -1, "x", True, "attacker2"])
def test_invalid_actual_winner(winner):
    errors = calib.validate_sample(_sample(actual_winner=winner))
    assert "actual_winner" in _fields(errors)


@pytest.mark.parametrize("winner,expected", [
    (0, 0), (1, 1), (0.0, 0), (1.0, 1), ("0", 0), ("1", 1),
    ("attacker", 0), ("defender", 1), ("我方", 0), ("敌方", 1),
    ("攻方", 0), ("守方", 1), ("  敌方  ", 1),
])
def test_actual_winner_aliases(winner, expected):
    assert calib.normalize_winner(winner) == expected
    assert calib.validate_sample(_sample(actual_winner=winner)) == []


@pytest.mark.parametrize("code", ["NOTAQLEGEND", "AQabcLEGEND", "AQ!!!LEGEND", "", "AQ", "  "])
def test_invalid_formation_code(code):
    errors = calib.validate_sample(_sample(attacker_formation_code=code))
    assert "attacker_formation_code" in _fields(errors)


def test_invalid_scene():
    errors = calib.validate_sample(_sample(scene="pvp"))
    assert _fields(errors) == ["scene"]


@pytest.mark.parametrize("buff", ["x", -1, 0, 1.5, True, 10000])
def test_invalid_defense_buff(buff):
    errors = calib.validate_sample(_sample(defender={"defense_buff": buff}))
    assert "defender.defense_buff" in _fields(errors)


def test_bi_alias_normalized_and_same_fingerprint():
    top_bi = _sample(bi=25)
    nested = _sample(defender={"name": "对手", "defense_buff": 25})
    assert calib.validate_sample(top_bi) == []
    assert calib.fingerprint_of(top_bi) == calib.fingerprint_of(nested)
    normalized = calib.normalize_sample(top_bi)
    assert normalized["defender"]["defense_buff"] == 25
    assert "bi" not in normalized


def test_bi_conflict_reports_error():
    errors = calib.validate_sample(_sample(bi=25, defender={"defense_buff": 24}))
    assert "defender.defense_buff" in _fields(errors)
    assert "不一致" in errors[0]["message"]


def test_invalid_topk_fields():
    errors = calib.validate_sample(_sample(recommended_top_k=[
        {"rank": 0, "formation_code": CODE, "predicted_win_prob": 1.5,
         "wilson_low": 0.9, "wilson_high": 0.1},
        {"rank": 1, "formation_code": "BAD", "predicted_win_prob": 0.5, "actual_winner": 2},
    ]))
    fields = _fields(errors)
    assert "recommended_top_k[0].rank" in fields
    assert "recommended_top_k[0].predicted_win_prob" in fields
    assert "recommended_top_k[0].wilson_low" in fields
    assert "recommended_top_k[1].formation_code" in fields
    assert "recommended_top_k[1].actual_winner" in fields


def test_invalid_recorded_at():
    errors = calib.validate_sample(_sample(recorded_at="昨天"))
    assert "recorded_at" in _fields(errors)


def test_ensure_valid_raises_with_errors():
    with pytest.raises(calib.CalibrationError) as info:
        calib.ensure_valid(_sample(scene="x"))
    assert info.value.errors and info.value.errors[0]["field"] == "scene"


def test_sample_id_and_recorded_at_not_in_fingerprint():
    first = _sample(sample_id="a", recorded_at="2026-01-01T00:00:00+08:00", notes="甲")
    second = _sample(sample_id="b", recorded_at="2026-02-02T00:00:00+08:00", notes="乙")
    assert calib.fingerprint_of(first) == calib.fingerprint_of(second)
    assert calib.normalize_sample(first)["sample_id"] == "a"
    assert calib.normalize_sample(second)["sample_id"] == "b"


# ================================================================ 2. 存储
def test_store_add_and_reload(tmp_path):
    root = tmp_path / "store"
    store = calib.CalibrationStore(root)
    assert not root.exists()                      # 构造不建目录
    result = store.add(_sample())
    assert result["created"] is True
    reopened = calib.CalibrationStore(root)
    samples = reopened.load_all()
    assert len(samples) == 1
    assert samples[0]["scene"] == "arena"
    assert samples[0]["defender"]["defense_buff"] == 25
    assert samples[0]["fingerprint"] == result["fingerprint"]


def test_store_duplicate_fingerprint(tmp_path):
    store = calib.CalibrationStore(tmp_path / "store")
    first = store.add(_sample())
    second = store.add(_sample(recorded_at="2026-11-01T00:00:00+08:00", notes="再来一次"))
    assert first["created"] is True
    assert second["created"] is False
    assert second["sample_id"] == first["sample_id"]
    assert len(store.load_all()) == 1
    assert store.load_all()[0]["notes"] == ""


def test_store_atomic_write_leaves_no_tmp(tmp_path):
    root = tmp_path / "store"
    store = calib.CalibrationStore(root)
    store.add(_sample())
    names = os.listdir(str(store.samples_dir))
    assert names and all(name.endswith(".json") for name in names)


def test_store_filter_by_scene_and_tags(tmp_path):
    store = calib.CalibrationStore(tmp_path / "store")
    store.add(_sample(scene="arena", tags=["上分", "测试"], defender={"name": "a"}))
    store.add(_sample(scene="rank", tags=["上分"], defender={"name": "b"}))
    store.add(_sample(scene="rank", tags=["练习"], defender={"name": "c"}))
    assert len(store.filter(scene="rank")) == 2
    assert len(store.filter(tags="上分")) == 2
    assert len(store.filter(scene="rank", tags=["上分"])) == 1
    assert len(store.filter()) == 3


def test_store_summary(tmp_path):
    store = calib.CalibrationStore(tmp_path / "store")
    store.add(_sample(scene="arena", tags=["x"], real_battle=_real_battle()))
    store.add(_sample(scene="legend", tags=["x"], recommended_top_k=[_topk(1, 0.8, 0)]))
    store.add(_sample(scene="rank", sim_prediction={"predicted_win_prob": 0.7}, defender={"name": "z"}))
    summary = store.summary()
    assert summary["total"] == 3
    assert summary["by_scene"] == {"arena": 1, "rank": 1, "legend": 1}
    assert summary["with_real_battle"] == 1
    assert summary["with_top_k"] == 1
    assert summary["with_sim_prediction"] == 1
    assert summary["tags"] == {"x": 2}


def test_store_load_all_missing_dir_returns_empty(tmp_path):
    store = calib.CalibrationStore(tmp_path / "nope")
    assert store.load_all() == []
    assert not (tmp_path / "nope").exists()


# ================================================================ 3. 指标数学
def test_accuracy_and_ties():
    samples = [_pred(0.9, 0), _pred(0.1, 1), _pred(0.5, 0)]
    result = calib.evaluate_calibration(samples)
    assert result["evaluated"] == 3
    assert result["correct"] == 2
    assert result["ties"] == 1
    assert result["wrong"] == 0
    assert result["accuracy"] == pytest.approx(2.0 / 3.0)


def test_predicted_winner_rules():
    assert calib.predicted_winner(0.5000001) == 0
    assert calib.predicted_winner(0.4999999) == 1
    assert calib.predicted_winner(0.5) is None
    assert calib.predicted_winner(1.0) == 0
    assert calib.predicted_winner(0.0) == 1
    with pytest.raises(ValueError):
        calib.predicted_winner(1.5)


def test_brier_known_values():
    # p=1.0/actual=0 → 0；p=0.0/actual=1 → 0；p=0.5/actual=0 → 0.25
    pairs = [(1.0, 0), (0.0, 1), (0.5, 0)]
    assert calib.brier_score(pairs) == pytest.approx(0.25 / 3.0)
    result = calib.evaluate_calibration([_pred(1.0, 0), _pred(0.0, 1), _pred(0.5, 0)])
    assert result["brier_score"] == pytest.approx(0.25 / 3.0)
    assert calib.brier_score([]) is None


def test_top3_hit_rate():
    samples = [
        _sample(recommended_top_k=[_topk(1, 0.6, 1), _topk(2, 0.5, 0), _topk(3, 0.4)]),
        _sample(defender={"name": "b"}, recommended_top_k=[_topk(1, 0.7, 1), _topk(2, 0.6, 1)]),
        _sample(defender={"name": "c"}, recommended_top_k=[_topk(4, 0.9, 0)]),   # rank>3 不参与
    ]
    result = calib.evaluate_calibration(samples)
    assert result["top3_evaluated"] == 2
    assert result["top3_hits"] == 1
    assert result["top3_hit_rate"] == pytest.approx(0.5)


def test_top3_none_without_feedback():
    result = calib.evaluate_calibration([_sample(), _sample(defender={"name": "b"})])
    assert result["top3_evaluated"] == 0
    assert result["top3_hits"] == 0
    assert result["top3_hit_rate"] is None


def test_wilson_known_interval():
    low, high = calib.wilson_interval(17, 20)
    assert low == pytest.approx(0.6396, abs=1e-3)
    assert high == pytest.approx(0.9476, abs=1e-3)
    assert calib.wilson_interval(0, 0) == (None, None)
    assert calib.wilson_interval(0, 1)[0] == pytest.approx(0.0)


def test_by_scene_breakdown():
    samples = [_pred(0.9, 0, scene="arena"), _pred(0.9, 1, scene="rank"),
               _pred(0.5, 0, scene="rank")]
    result = calib.evaluate_calibration(samples)
    assert result["by_scene"]["arena"]["evaluated"] == 1
    assert result["by_scene"]["arena"]["accuracy"] == pytest.approx(1.0)
    assert result["by_scene"]["rank"]["evaluated"] == 2
    assert result["by_scene"]["rank"]["correct"] == 0
    assert result["by_scene"]["rank"]["ties"] == 1
    assert result["by_scene"]["legend"]["evaluated"] == 0
    assert result["by_scene"]["legend"]["accuracy"] is None


# ================================================================ 4. 口径门禁
def _samples_with_hits(total, hits, scene="arena"):
    """total 场里恰好 hits 场判对（其余判错：预测敌方胜、实际我方胜）。"""
    samples = []
    for index in range(total):
        correct = index < hits
        prob = 0.9 if correct else 0.1
        samples.append(_pred(prob, 0, scene=scene, defender={"name": "对手%d" % index}))
    return samples


def test_gate_insufficient_samples():
    result = calib.evaluate_calibration(_samples_with_hits(10, 10))
    assert result["gate_status"] == "insufficient_samples"
    assert result["wilson_reference_only"] is True
    assert "模拟参考，不承诺真实胜率" in result["caveat"]
    assert result["accuracy"] == pytest.approx(1.0)


def test_gate_uncalibrated_80_percent():
    result = calib.evaluate_calibration(_samples_with_hits(20, 16))
    assert result["evaluated"] == 20
    assert result["accuracy"] == pytest.approx(0.80)
    assert result["gate_status"] == "uncalibrated"
    assert result["wilson_reference_only"] is True
    assert "模拟参考，不承诺真实胜率" in result["caveat"]


def test_gate_calibrated_at_exactly_85_percent():
    result = calib.evaluate_calibration(_samples_with_hits(20, 17))
    assert result["evaluated"] == 20
    assert result["accuracy"] == pytest.approx(0.85)
    assert result["gate_status"] == "calibrated"
    assert result["wilson_reference_only"] is False
    assert "已通过当前校准门禁" in result["caveat"]
    assert "模拟参考，不承诺真实胜率" not in result["caveat"]


def test_gate_calibrated_at_90_percent():
    result = calib.evaluate_calibration(_samples_with_hits(20, 18))
    assert result["gate_status"] == "calibrated"
    assert result["accuracy"] == pytest.approx(0.90)


def test_gate_custom_thresholds_override():
    samples = _samples_with_hits(6, 5)              # 5/6 ≈ 83.3%
    default = calib.evaluate_calibration(samples)
    assert default["gate_status"] == "insufficient_samples"
    custom = calib.evaluate_calibration(samples, min_samples=5, min_accuracy=0.8)
    assert custom["gate_status"] == "calibrated"
    strict = calib.evaluate_calibration(samples, min_samples=5, min_accuracy=0.9)
    assert strict["gate_status"] == "uncalibrated"


def test_gate_zero_evaluated_is_insufficient():
    result = calib.evaluate_calibration([_sample()], min_samples=0)
    assert result["evaluated"] == 0
    assert result["gate_status"] == "insufficient_samples"
    assert result["wilson_reference_only"] is True
    assert "模拟参考，不承诺真实胜率" in result["caveat"]


def test_predictor_path_and_skip():
    samples = [_sample(actual_winner=0), _sample(defender={"name": "b"}, actual_winner=1)]
    result = calib.evaluate_calibration(samples, predictor=lambda sample: 0.9 if sample["actual_winner"] == 0 else 0.1)
    assert result["evaluated"] == 2
    assert result["prediction_origins"] == {"predictor": 2}
    skipped = calib.evaluate_calibration([_sample()], predictor=lambda sample: None)
    assert skipped["evaluated"] == 0
    assert skipped["skipped"][0]["reason"].startswith("predictor 失败")


def test_predictor_dict_return_and_engine_runner():
    samples = [_sample(actual_winner=0)]
    result = calib.evaluate_calibration(samples, predictor=lambda sample: {"predicted_win_prob": 0.8})
    assert result["accuracy"] == pytest.approx(1.0)

    def fake_runner(sample, seeds):
        return {"predicted_win_prob": 0.2, "wins": 1, "total": 5, "seeds": list(seeds)}

    result = calib.evaluate_calibration(samples, engine_runner=fake_runner, seeds=(3, 4))
    assert result["evaluated"] == 1
    assert result["prediction_origins"] == {"engine": 1}
    assert result["engine"]["succeeded"] == 1
    assert result["correct"] == 0                      # 0.2 → 预测敌方胜，实际我方胜


def test_run_sim_without_resources_degrades():
    result = calib.evaluate_calibration([_sample()], run_sim=True)
    assert result["evaluated"] == 0
    assert any("实时引擎路径不可用" in warning for warning in result["warnings"])


# ================================================================ 5. 错判归因
def test_first_divergence_by_si():
    divergence = calib.first_skill_divergence(_real_battle(), _sim_battle())
    assert divergence["found"] is True
    assert divergence["index"] == 1
    assert divergence["actor"] == "0:1"
    assert divergence["real"]["si"] == 102
    assert divergence["sim"]["si"] == 999
    assert divergence["diverged_field"] == "si"
    fields = {item["field"]: item for item in divergence["fields"]}
    assert fields["总伤害"]["real"] == pytest.approx(400.0)
    assert fields["灵盾伤害"]["real"] == pytest.approx(100.0)
    assert fields["总伤害"]["sim"] == pytest.approx(300.0)
    assert fields["技能号"]["real"] == 102


def test_first_divergence_target_count_excludes_status_only_targets():
    """目标数必须拆成「含状态目标」与「有伤害目标」。

    战报一条技能记录会把只挂状态、只回气、只触发效果的单位也列进 `trl[]`（真实 PVP 里
    一条超杀记录 6~13 个目标、实际只有 0~2 个吃伤害），旧读数「真实 13 个目标 vs 模拟 3 个」
    就是把状态目标当成了打击面。变异思路：让 `_target_deals_damage` 把「只有气势变化」的
    目标也算有伤害，本测试立刻红。
    """
    real = {"actions": [
        {"kind": "skill", "skill_id": 101, "source": {"team_id": 0, "fighter_id": 1},
         "targets": [
             {"team_id": 1, "fighter_id": 1,
              "attack": {"segments": [{"hp": 500, "shield": 0, "vigour": 0}]}},
             {"team_id": 1, "fighter_id": 2,
              "attack": {"segments": [{"hp": 0, "shield": 100, "vigour": 0}]}},
             {"team_id": 0, "fighter_id": 1,
              "attack": {"segments": [{"hp": 0, "shield": 0, "vigour": -130}]}},
             {"team_id": 1, "fighter_id": 3, "attack": None},
         ]},
    ]}
    sim = {"log": [
        {"type": "出手", "actor": "0:1", "skill_id": 999, "vigour": 100},
        {"type": "伤害", "actor": "0:1", "target": "1:1", "value": 500, "shield_damage": 0},
        {"type": "伤害", "actor": "0:1", "target": "1:2", "value": 0, "shield_damage": 100},
    ]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True and divergence["index"] == 0
    fields = {item["field"]: item for item in divergence["fields"]}
    assert len(fields["目标"]["real"]) == 4          # 含状态目标照旧列出
    assert fields["有伤害目标数"]["real"] == 2         # 生命 500 + 灵盾 100；气势 -130 与纯状态不算
    assert fields["有伤害目标数"]["sim"] == 2
    assert "纯状态" in fields["目标"]["note"]


def test_first_divergence_by_actor():
    real = {"actions": [{"kind": "skill", "skill_id": 101,
                         "source": {"team_id": 0, "fighter_id": 2}, "targets": []}]}
    sim = {"log": [{"type": "出手", "actor": "0:1", "skill_id": 101, "vigour": 0}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["index"] == 0
    assert divergence["diverged_field"] == "actor"
    assert divergence["real"]["actor"] == "0:2"
    assert divergence["sim"]["actor"] == "0:1"


def test_first_divergence_length():
    real = {"actions": [{"kind": "skill", "skill_id": 101,
                         "source": {"team_id": 0, "fighter_id": 1}, "targets": []}]}
    sim = {"log": [{"type": "出手", "actor": "0:1", "skill_id": 101, "vigour": 0},
                   {"type": "出手", "actor": "0:1", "skill_id": 102, "vigour": 0}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["index"] == 1
    assert divergence["diverged_field"] == "length"
    assert divergence["real"] is None
    assert divergence["sim"]["si"] == 102


def test_first_divergence_order_swap():
    """相邻两手互换（如连携与异灵随从次序颠倒）应报 order 而非 actor。"""
    real = {"actions": [
        {"kind": "skill", "skill_id": 101, "source": {"team_id": 0, "fighter_id": 1}, "targets": []},
        {"kind": "skill", "skill_id": 102, "source": {"team_id": 0, "fighter_id": 2}, "targets": []},
    ]}
    sim = {"log": [
        {"type": "出手", "actor": "0:2", "skill_id": 102, "vigour": 0},
        {"type": "出手", "actor": "0:1", "skill_id": 101, "vigour": 0},
    ]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["diverged_field"] == "order"
    assert divergence["index"] == 0


def test_first_divergence_real_mismatch_still_actor():
    """次序对不上的真分叉仍报 actor，不被 order 对齐吞掉。"""
    real = {"actions": [
        {"kind": "skill", "skill_id": 101, "source": {"team_id": 0, "fighter_id": 1}, "targets": []},
        {"kind": "skill", "skill_id": 102, "source": {"team_id": 0, "fighter_id": 2}, "targets": []},
    ]}
    sim = {"log": [
        {"type": "出手", "actor": "0:9", "skill_id": 999, "vigour": 0},
        {"type": "出手", "actor": "0:1", "skill_id": 101, "vigour": 0},
    ]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["diverged_field"] == "actor"


def test_first_divergence_identical_and_empty():
    real = {"actions": [
        {"kind": "skill", "skill_id": 101, "source": {"team_id": 0, "fighter_id": 1}, "targets": []},
        {"kind": "representer_event", "skill_id": 555, "source": {}, "targets": []},
    ]}
    sim = {"log": [{"type": "出手", "actor": "0:1", "skill_id": 101, "vigour": 0}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is False
    assert divergence["index"] is None
    empty = calib.first_skill_divergence({}, {})
    assert empty["found"] is False
    assert "都没有" in empty["reason"]



# ================================================================ 5b. 伴生 uid 归一（Wave 12-B2）
def test_base_of_mapping_follows_group_race_chain():
    """图鉴 groupRaceId 链归本体；缺图鉴时返回空表（调用方回落到原始 race_id）。"""
    src = {"dictionary": {
        "7682": {"raceId": 7682},
        "7683": {"raceId": 7683, "groupRaceId": 7682},
        "7684": {"raceId": 7684, "groupRaceId": 7683},
        "9001": {"raceId": 9001, "groupRaceId": 9001},
    }}
    mapping = calib.base_of_mapping(src)
    assert mapping[7682] == 7682
    assert mapping[7683] == 7682
    assert mapping[7684] == 7682          # 链式归到根
    assert mapping[9001] == 9001          # 自指停在自身
    assert calib.base_of_mapping(None) == {}
    assert calib.base_of_mapping({}) == {}


def test_role_key_requires_team_race_slot():
    """角色键 (team, base_race_id, slot)：缺任一项不建键，避免「同队同本体」被误并。"""
    assert calib._role_key(0, 7682, 2) == (0, 7682, 2)
    assert calib._role_key(0, 7683, 2, {7683: 7682}) == (0, 7682, 2)
    assert calib._role_key(0, 7682, None) is None
    assert calib._role_key(None, 7682, 2) is None
    assert calib._role_key(0, None, 2) is None


def test_first_divergence_matches_engine_companion_uid_by_role():
    """引擎自建伴生 uid（`0:2216#克隆1`）与战报 uid（`0:2217`）同角色同技能号 ⇒ 不算分叉。

    变异思路：把 `_same_action_record` 的归一分支删掉，本测试立刻红（会报第 0 条 actor 分叉）。
    """
    real = {"fighters": [{"team_id": 0, "fighter_id": 2216, "race_id": 7682, "position": {"x": 1, "y": 0}},
                         {"team_id": 0, "fighter_id": 2217, "race_id": 7682, "position": {"x": 2, "y": 0}}],
            "actions": [{"kind": "skill", "skill_id": 207682,
                         "source": {"team_id": 0, "fighter_id": 2217}, "targets": []},
                        {"kind": "skill", "skill_id": 207682,
                         "source": {"team_id": 0, "fighter_id": 2216}, "targets": []}]}
    sim = {"log": [
        # 引擎自建克隆体的身份来自「伴生」事件（race_id / slot 与战报同角色）
        {"type": "伴生", "unit": "0:2216#克隆1", "kind": "克隆", "owner": "0:2216",
         "slot": 2, "race_id": 7682},
        {"type": "出手", "actor": "0:2216#克隆1", "skill_id": 207682, "vigour": 230},
        {"type": "出手", "actor": "0:2216", "skill_id": 207682, "vigour": 130}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is False
    assert "完全一致" in divergence["reason"]


def test_first_divergence_keeps_actor_diff_with_different_race():
    """角色键不同（同格但不同本体）仍然算分叉，且带上归一字段。"""
    real = {"fighters": [{"team_id": 0, "fighter_id": 2188, "race_id": 7721, "position": {"x": 0, "y": 0}}],
            "actions": [{"kind": "skill", "skill_id": 206877,
                         "source": {"team_id": 0, "fighter_id": 2188}, "targets": []}]}
    sim = {"log": [{"type": "伴生", "unit": "0:2181#异灵", "kind": "异灵", "owner": "0:2181",
                    "slot": 3, "race_id": 7381},
                   {"type": "出手", "actor": "0:2181#异灵", "skill_id": 207382, "vigour": 0}],
           "units": [{"uid": "0:2181", "team": 0, "race_id": 7380, "slot": 3},
                     {"uid": "0:2188", "team": 0, "race_id": 7721, "slot": 0}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["index"] == 0
    assert divergence["real_actor"] == "0:2188"
    assert divergence["sim_actor"] == "0:2181#异灵"
    assert divergence["actor_role_key"] is None
    assert divergence["actor_roles"]["real"] == [0, 7721, 0]
    assert divergence["actor_roles"]["sim"] == [0, 7381, 3]


def test_first_divergence_sim_companion_role_from_log_event():
    """模拟侧伴生 uid 的身份从「伴生」事件补齐（带 race_id / slot）。"""
    log = [{"type": "伴生", "unit": "0:2216#克隆1", "kind": "克隆", "owner": "0:2216",
            "slot": 2, "race_id": 7682},
           {"type": "出手", "actor": "0:2216#克隆1", "skill_id": 207682, "vigour": 230}]
    sim = {"log": log}
    roles = calib._sim_unit_roles([], log, None)
    assert roles["0:2216#克隆1"] == (0, 7682, 2)
    real = {"fighters": [{"team_id": 0, "fighter_id": 2217, "race_id": 7682, "position": {"x": 2, "y": 0}}],
            "actions": [{"kind": "skill", "skill_id": 207682,
                         "source": {"team_id": 0, "fighter_id": 2217}, "targets": []}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is False


def test_first_divergence_without_roles_keeps_old_behaviour():
    """既不传图鉴也没有 fighters/units 时，归一不生效、行为与旧版逐字一致。"""
    real = {"actions": [{"kind": "skill", "skill_id": 207682,
                         "source": {"team_id": 0, "fighter_id": 2217}, "targets": []}]}
    sim = {"log": [{"type": "出手", "actor": "0:2216#克隆1", "skill_id": 207682, "vigour": 230}]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["diverged_field"] == "actor"
    assert divergence["actor_role_key"] is None


def test_diagnose_captures_first_divergence():
    sample = _sample(actual_winner=1, sample_id="bad-1",
                     sim_prediction={"predicted_win_prob": 0.9, "sim_battle": _sim_battle()},
                     real_battle=_real_battle())
    diagnosis = calib.diagnose_mispredictions([sample], plugins=FAKE_PLUGINS)
    assert diagnosis["mispredicted"] == 1
    case = diagnosis["cases"][0]
    assert case["sample_id"] == "bad-1"
    assert case["predicted_winner"] == 0
    assert case["actual_winner"] == 1
    divergence = case["divergence"]
    assert divergence["found"] is True
    assert (divergence["index"], divergence["actor"], divergence["real"]["si"],
            divergence["sim"]["si"]) == (1, "0:1", 102, 999)


def test_diagnose_degraded_without_battle_log():
    sample = _sample(actual_winner=1, sample_id="no-log",
                     sim_prediction={"predicted_win_prob": 0.9})
    diagnosis = calib.diagnose_mispredictions([sample], plugins=FAKE_PLUGINS)
    case = diagnosis["cases"][0]
    assert case["divergence"] is None
    assert case["degraded"] == "no_battle_log"
    assert case["sample_diff"]["has_real_battle"] is False
    assert any("真实战报" in note for note in case["sample_diff"]["notes"])


def test_diagnose_pending_ranking_frequency_order():
    first = _sample(actual_winner=1, sample_id="p1",
                    attacker_lineup={"units": [{"race_id": 101}], "hero": 301111},
                    defender={"element_skill": 501111, "defense_buff": 99,
                              "units": [{"race_id": 202}]},
                    sim_prediction={"predicted_win_prob": 0.9})
    second = _sample(actual_winner=1, sample_id="p2",
                     attacker_lineup={"units": [{"race_id": 101}]},
                     defender={"defense_buff": 22},
                     sim_prediction={"predicted_win_prob": 0.9})
    diagnosis = calib.diagnose_mispredictions([first, second], plugins=FAKE_PLUGINS)
    ranking = diagnosis["pending_ranking"]
    assert ranking[0]["id"] == "精灵:101:甲"
    assert ranking[0]["count"] == 2
    by_id = {item["id"]: item for item in ranking}
    assert by_id["精灵:202:敌"]["count"] == 1
    assert by_id["英雄技:301111"]["count"] == 1
    assert by_id["元素技:501111"]["count"] == 1
    assert by_id[99]["count"] == 1                       # 防御之力 99 未建模 → 待验证
    assert "防御之力 22" not in json.dumps(ranking, ensure_ascii=False)   # 本赛季已建模，不算待验证
    assert "精灵:102:乙" not in by_id                     # 文档确认，不算待验证
    assert diagnosis["plugin_status"]["readonly"] is True


def test_diagnose_tie_case_counted_and_flagged():
    sample = _sample(actual_winner=0, sample_id="tie-1",
                     sim_prediction={"predicted_win_prob": 0.5})
    diagnosis = calib.diagnose_mispredictions([sample], plugins=FAKE_PLUGINS)
    assert diagnosis["mispredicted"] == 1
    assert diagnosis["tie_cases"] == 1
    case = diagnosis["cases"][0]
    assert case["tie"] is True
    assert case["predicted_winner"] is None
    assert any("平局" in note for note in case["notes"])


def _plugin_files():
    """仓库 plugins/ 下全部 JSON 的 (路径, mtime, 状态)。"""
    paths = []
    for root, _dirs, files in os.walk(os.path.join(ROOT, "plugins")):
        for name in files:
            if name.endswith(".json"):
                paths.append(os.path.join(root, name))
    return sorted((path, os.stat(path).st_mtime_ns) for path in paths)


def test_diagnose_with_real_plugins_does_not_touch_status():
    plugin_dir = os.path.join(ROOT, "plugins")
    if not os.path.isdir(plugin_dir):
        pytest.skip("plugins/ 目录不存在")
    from aoqi_sim.plugins import load_dir
    plugins = load_dir(plugin_dir)
    spirit_id = next(pid for pid in sorted(plugins)
                     if pid.startswith("精灵:") and plugins[pid]["status"] == "待验证")
    race = int(spirit_id.split(":")[1])
    hero_id = next(pid for pid in sorted(plugins)
                   if pid.startswith("英雄技:") and plugins[pid]["status"] == "待验证")
    element_id = next(pid for pid in sorted(plugins)
                      if pid.startswith("元素技:") and plugins[pid]["status"] == "待验证")
    sample = _sample(actual_winner=1, sample_id="real-1",
                     attacker_lineup={"units": [{"race_id": race}],
                                      "hero": int(hero_id.split(":")[1])},
                     defender={"element_skill": int(element_id.split(":")[1])},
                     sim_prediction={"predicted_win_prob": 0.9})
    before_files = _plugin_files()
    before_status = calib._status_counts(plugins)
    diagnosis = calib.diagnose_mispredictions([sample], plugins=plugins)
    after_files = _plugin_files()
    ranking = {item["id"]: item for item in diagnosis["pending_ranking"]}
    assert spirit_id in ranking
    assert hero_id in ranking
    assert element_id in ranking
    assert diagnosis["plugin_status"]["before"] == before_status
    assert diagnosis["plugin_status"]["after"] == before_status
    assert diagnosis["plugin_status"]["readonly"] is True
    assert before_files == after_files                    # 插件文件一个字节都没被碰


def test_load_plugins_missing_dir_degrades(tmp_path):
    plugins, warnings = calib.load_plugins(tmp_path / "no-plugins")
    assert plugins == {}
    assert warnings and "插件目录不存在" in warnings[0]
    diagnosis = calib.diagnose_mispredictions(
        [_sample(actual_winner=1, sim_prediction={"predicted_win_prob": 0.9})],
        plugin_dir=str(tmp_path / "no-plugins"))
    assert diagnosis["plugins_loaded"] == 0
    assert diagnosis["pending_ranking"] == []
    assert any("插件目录不存在" in warning for warning in diagnosis["warnings"])


# ================================================================ 6. 报告
def _report_for(samples, plugins=None):
    evaluation = calib.evaluate_calibration(samples)
    diagnosis = calib.diagnose_mispredictions(samples, plugins=plugins or FAKE_PLUGINS)
    return calib.build_report(evaluation, diagnosis)


def test_render_report_json_sections():
    samples = _samples_with_hits(20, 16)
    samples[0]["real_battle"] = _real_battle()
    samples[0]["sim_prediction"] = {"predicted_win_prob": 0.9, "sim_battle": _sim_battle()}
    samples[0]["attacker_lineup"] = {"units": [{"race_id": 101}], "hero": 301111}
    samples[0]["actual_winner"] = 1
    samples[0]["sample_id"] = "json-1"
    report = _report_for(samples)
    text = calib.render_report_json(report)
    data = json.loads(text)
    assert data["gate"]["status"] == "uncalibrated"
    assert "模拟参考，不承诺真实胜率" in data["gate"]["caveat"]
    assert data["evaluation"]["evaluated"] == 20
    assert isinstance(data["mispredictions"]["cases"], list)
    assert data["pending_ranking"]
    assert data["schema_version"] == calib.SCHEMA_VERSION


def test_render_report_markdown_sections_failed_gate():
    report = _report_for(_samples_with_hits(20, 16))
    text = calib.render_report_markdown(report)
    assert "## 口径门禁" in text
    assert "模拟参考，不承诺真实胜率" in text
    assert "## 错判场归因" in text
    assert "## 待验证条目排行" in text
    assert "## 总览" in text
    assert "判对率" in text


def test_render_report_markdown_passed_gate():
    report = _report_for(_samples_with_hits(20, 17))
    text = calib.render_report_markdown(report)
    assert "已通过" in text
    assert "calibrated" in text
    assert "模拟参考，不承诺真实胜率" in text     # 「已知限制」里始终保留免责声明


# ================================================================ 7. CLI 端到端
def _read_text(path):
    """读 UTF-8 文本（with 打开，避免资源警告）。"""
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def _read_json_file(path):
    """读 JSON 文件。"""
    return json.loads(_read_text(path))


def _run_cli(args, env_extra=None):
    """跑 CLI → (退出码, 标准输出, 标准错误)。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(env_extra or {})
    proc = subprocess.run([sys.executable, CLI] + list(args), cwd=ROOT, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return (proc.returncode, proc.stdout.decode("utf-8", "replace"),
            proc.stderr.decode("utf-8", "replace"))


def _write_samples(path, samples):
    with open(str(path), "w", encoding="utf-8") as stream:
        json.dump(samples, stream, ensure_ascii=False)
    return str(path)


def test_cli_help_runs():
    code, out, _err = _run_cli(["--help"])
    assert code == 0
    assert "import" in out and "diagnose" in out
    for sub in ("import", "validate", "list", "eval", "diagnose"):
        code, out, _err = _run_cli([sub, "--help"])
        assert code == 0
        assert "usage" in out


def test_cli_end_to_end(tmp_path):
    store = str(tmp_path / "store")
    samples = []
    for index in range(3):
        samples.append({"sample_id": "cli-%d" % index, "scene": "arena",
                        "actual_winner": 0 if index < 2 else 1,
                        "attacker_formation_code": CODE,
                        "defender": {"name": "对手%d" % index, "defense_buff": 25},
                        "tags": ["测试"],
                        "sim_prediction": {"predicted_win_prob": 0.9 if index < 2 else 0.9}})
    source = _write_samples(tmp_path / "in.json", samples)
    code, out, err = _run_cli(["import", "--dir", store, "--file", source])
    assert code == 0, err
    assert "新增 3 条 / 重复 0 条 / 非法 0 条" in out

    code, out, err = _run_cli(["validate", "--dir", store])
    assert code == 0, err
    assert "通过 3 条 / 非法 0 条" in out

    code, out, err = _run_cli(["list", "--dir", store])
    assert code == 0, err
    assert "样本总数：3" in out
    assert "经典竞技场 3" in out

    report_json = str(tmp_path / "report.json")
    report_md = str(tmp_path / "report.md")
    code, out, err = _run_cli(["eval", "--dir", store, "--out-json", report_json,
                               "--out-md", report_md])
    assert code == 0, err
    assert "口径门禁：insufficient_samples" in out
    data = _read_json_file(report_json)
    assert data["evaluation"]["evaluated"] == 3
    assert data["gate"]["status"] == "insufficient_samples"
    assert "模拟参考，不承诺真实胜率" in data["gate"]["caveat"]
    markdown = _read_text(report_md)
    assert "## 口径门禁" in markdown
    assert "模拟参考，不承诺真实胜率" in markdown

    diag_json = str(tmp_path / "diag.json")
    diag_md = str(tmp_path / "diag.md")
    code, out, err = _run_cli(["diagnose", "--dir", store, "--plugins", os.path.join(ROOT, "plugins"),
                               "--out-json", diag_json, "--out-md", diag_md])
    assert code == 0, err
    diagnosis = _read_json_file(diag_json)
    assert diagnosis["mispredictions"]["mispredicted"] == 1
    assert os.path.exists(diag_md)
    assert "## 错判场归因" in _read_text(diag_md)


def test_cli_duplicate_import_counts(tmp_path):
    store = str(tmp_path / "store")
    sample = {"scene": "rank", "actual_winner": 1, "attacker_formation_code": CODE,
              "defender": {"name": "同一个对手", "bi": 22}}
    source = _write_samples(tmp_path / "one.json", sample)
    code, out, _err = _run_cli(["import", "--dir", store, "--file", source])
    assert code == 0
    assert "新增 1 条" in out
    code, out, _err = _run_cli(["import", "--dir", store, "--file", source])
    assert code == 0
    assert "新增 0 条 / 重复 1 条 / 非法 0 条" in out


def test_cli_invalid_exit_codes(tmp_path):
    store = str(tmp_path / "store")
    bad = {"scene": "pvp", "actual_winner": 2, "attacker_formation_code": "BAD",
           "defender": {"defense_buff": "x"}}
    source = _write_samples(tmp_path / "bad.json", bad)
    code, out, _err = _run_cli(["import", "--dir", store, "--file", source])
    assert code == 2
    assert "非法 1 条" in out
    assert "scene" in out
    code, out, _err = _run_cli(["validate", "--dir", store, "--file", source])
    assert code == 2
    assert "非法 1 条" in out
    code, _out, _err = _run_cli(["validate", "--dir", store,
                                 "--file", str(tmp_path / "missing.json")])
    assert code == 1


def test_cli_run_sim_degrades_without_resources(tmp_path):
    store = str(tmp_path / "store")
    sample = {"scene": "arena", "actual_winner": 0, "attacker_formation_code": CODE,
              "defender": {"name": "对手"}, "sim_prediction": {"predicted_win_prob": 0.6}}
    source = _write_samples(tmp_path / "one.json", sample)
    _run_cli(["import", "--dir", store, "--file", source])
    empty_cache = tmp_path / "empty-cache"
    empty_cache.mkdir()
    code, out, err = _run_cli(["eval", "--dir", store, "--run-sim", "--cache", str(empty_cache)])
    assert code == 0, err
    assert "口径门禁" in out
    assert "实时引擎" in out
    assert "已评估 1" in out


def test_cli_import_single_sample_by_arguments(tmp_path):
    store = str(tmp_path / "store")
    code, out, err = _run_cli(["import", "--dir", store, "--scene", "arena",
                               "--actual-winner", "0", "--formation-code", CODE,
                               "--defense-buff", "25", "--tag", "命令行"])
    assert code == 0, err
    assert "新增 1 条" in out
    code, out, _err = _run_cli(["list", "--dir", store])
    assert "样本总数：1" in out


# ================================================================ 9. 真实 PVP 样本形态的归因提取（缺陷 1）
# 真实 opponents.py / live.py 产出的对手信息：种族号在 "r" 上（records 与 cf.ps），
# 守阵英雄技在 cf.hs，元能技在 cf.tsd。样本只写必填 attacker_formation_code（不重复手写
# attacker_lineup）时，必须能从阵型代码解出我方 ps[].r。
REAL_RACES = (7433, 7600)
REAL_HERO = 307605
REAL_ELEMENT = 507396


def _real_defender(**overrides):
    """opponents.py 同构的对手 dict（含 -1 空位占位）。"""
    defender = {"name": "真实对手", "bi": 25,
                "cf": {"ps": [{"p": 0, "r": REAL_RACES[0]}, {"p": 1, "r": REAL_RACES[1]},
                              {"p": 2, "r": -1}],
                       "hs": REAL_HERO, "tsd": "%d#1" % REAL_ELEMENT},
                "records": {1504: {"id": 1504, "r": REAL_RACES[0]},
                            1801: {"id": 1801, "r": REAL_RACES[1]}}}
    defender.update(overrides)
    return defender


def _real_sample(**overrides):
    sample = {"scene": "rank", "actual_winner": 0,
              "attacker_formation_code": CODE,          # 只给必填阵型代码
              "defender": _real_defender()}
    sample.update(overrides)
    return sample


REAL_PLUGINS = {
    "精灵:%d:甲" % REAL_RACES[0]: {"id": "精灵:%d:甲" % REAL_RACES[0], "name": "甲",
                                 "status": "待验证", "register": [{"races": [REAL_RACES[0]]}]},
    "精灵:%d:乙" % REAL_RACES[1]: {"id": "精灵:%d:乙" % REAL_RACES[1], "name": "乙",
                                 "status": "待验证", "register": [{"races": [REAL_RACES[1]]}]},
    "英雄技:%d" % REAL_HERO: {"id": "英雄技:%d" % REAL_HERO, "name": "英雄甲", "status": "待验证"},
    "元素技:%d" % REAL_ELEMENT: {"id": "元素技:%d" % REAL_ELEMENT, "name": "元能甲",
                                "status": "待验证"},
    # 已实证的条目不该进待验证清单
    "精灵:9999:已验证": {"id": "精灵:9999:已验证", "name": "已验证", "status": "实战验证",
                        "register": [{"races": [9999]}]},
}


def test_battle_units_reads_real_opponent_shape():
    """只给阵型代码 + `list[dict]` 形态（live 轻量阵型 / decode 结果）的 defender：

    双方精灵、英雄技、元能技都要抽到。协议**字符串**形态的 cf.ps 是实例 ID，
    另有专门用例（见 test_battle_units_string_ps_*）。
    """
    units = calib.battle_units(_real_sample())
    assert units["attacker"] == [6471, 6491]                # 阵型代码解码出的 ps[].r
    assert units["defender"] == list(REAL_RACES)            # records / cf.ps 的 "r"，-1 占位忽略
    assert units["hero_ids"] == [REAL_HERO]                 # cf.hs
    assert units["element_ids"] == [REAL_ELEMENT]           # cf.tsd
    assert units["defense_buff"] == 25                      # defender.bi


INSTANCES = (1504, 1801)
PS_STRING = "1504#1801#0#0#0#0#0#0#0"      # 真实 16_6_2 报文的 cf.ps：精灵**实例 ID**


def test_defender_message_normalizes_string_record_keys():
    """JSON 往返把 records 的整数键变成字符串：defender_message 必须还原成 int 键。

    这是真实数据跑 eval 的阻断性兼容 bug：样本从 samples/*.json 读回来时 records 的键全是
    字符串，而 lineup_from_opponent 按整数实例号查记录，于是「6 只精灵缺少记录、右阵装配后
    没有任何有效单位」，9 场全部跳过、calibrated_ready 永远是 0。
    """
    from aoqi_sim.pvp_calibration import defender_message

    sample = {"defender": {"name": "对手", "cf": {"ps": "1504#0#0#0#0#0#0#0#0"},
                          "records": {"1504": {"id": 1504, "r": REAL_RACES[0]}}}}
    message = defender_message(sample)
    assert message is not None
    assert list(message["records"]) == [1504]
    assert message["records"][1504]["r"] == REAL_RACES[0]
    # 非数字键原样保留（不丢数据，也不硬转）
    sample2 = {"defender": {"cf": {"ps": "1#0#0#0#0#0#0#0#0"},
                           "records": {"x1": {"id": 1}, "1504": {"id": 1504}}}}
    message2 = defender_message(sample2)
    assert set(message2["records"]) == {"x1", 1504}


def _instance_records():
    """真实 `cl[]` 同构的 records：实例 id 在键上，种族号在 `r` 上。"""
    return {INSTANCES[0]: {"id": INSTANCES[0], "r": REAL_RACES[0]},
            INSTANCES[1]: {"id": INSTANCES[1], "r": REAL_RACES[1]}}


def test_battle_units_string_ps_holds_instance_ids_not_races():
    """字符串 cf.ps 是实例 ID：必须经 records 映射解析，实例 ID 绝不混进种族列表。"""
    defender = {"name": "真实对手", "cf": {"ps": PS_STRING}, "records": _instance_records()}
    units = calib.battle_units({"attacker_formation_code": CODE, "defender": defender})
    assert units["defender"] == list(REAL_RACES)          # [7433, 7600]
    assert not any(instance in units["defender"] for instance in INSTANCES)
    assert units["defense_buff"] is None


def test_battle_units_string_ps_without_records_degrades_to_empty():
    """只有协议字符串 cf.ps、没有 records：安全降级为空（绝不把实例 ID 当种族号）。"""
    units = calib.battle_units({"attacker_formation_code": CODE,
                                "defender": {"cf": {"ps": PS_STRING}}})
    assert units["defender"] == []
    assert units["attacker"] == [6471, 6491]              # 我方仍从阵型代码解出


def test_battle_units_resolves_string_ps_through_records_list():
    """records 为列表形态时同样按「实例 → 种族」解析；0 / -1 值不算种族。"""
    defender = {"name": "对手", "cf": {"ps": PS_STRING},
                "records": [{"id": INSTANCES[0], "r": REAL_RACES[0]},
                            {"id": INSTANCES[1], "r": str(REAL_RACES[1])},
                            {"id": 1802, "r": 0}, {"id": 1803, "r": -1}]}
    units = calib.battle_units({"attacker_formation_code": CODE, "defender": defender})
    assert units["defender"] == list(REAL_RACES)
    assert not any(instance in units["defender"] for instance in INSTANCES)


def test_battle_units_from_real_16_6_2_message():
    """端到端：真实 16_6_2 报文经 opponent_from_message() 后归因提取正确。"""
    message = {"_cmd": "16_6_2", "r": 1, "bi": 25,
               "p": {"uid": 7, "n": "真实对手", "sp": 5000,
                     "cf": {"ps": PS_STRING, "hs": REAL_HERO, "tsd": "%d#1" % REAL_ELEMENT},
                     "cl": [{"id": INSTANCES[0], "r": REAL_RACES[0]},
                            {"id": INSTANCES[1], "r": REAL_RACES[1]}]}}
    defender = opponent_from_message(message)
    assert defender["cf"]["ps"] == PS_STRING               # 原始协议写法原样保留
    units = calib.battle_units({"scene": "rank", "actual_winner": 0, "defender": defender})
    assert units["defender"] == list(REAL_RACES)
    assert not any(instance in units["defender"] for instance in INSTANCES)
    assert units["hero_ids"] == [REAL_HERO]
    assert units["element_ids"] == [REAL_ELEMENT]
    assert units["defense_buff"] == 25


def test_battle_units_merges_explicit_lineup_with_formation_code():
    """显式 attacker_lineup 与阵型代码解出的种族合并去重（不重复、保持出现顺序）。"""
    sample = _real_sample(attacker_lineup={
        "units": [{"race_id": 6471}, {"race_id": 7532}],
        "hero": 301111, "element_skill": 501111})
    units = calib.battle_units(sample)
    assert units["attacker"] == [6471, 7532, 6491]
    assert 301111 in units["hero_ids"] and REAL_HERO in units["hero_ids"]
    assert 501111 in units["element_ids"] and REAL_ELEMENT in units["element_ids"]


def test_battle_units_ignores_broken_formation_code():
    """阵型代码解不了时 attacker 为空，但绝不抛异常（归因不能因坏代码崩掉）。"""
    units = calib.battle_units(_real_sample(attacker_formation_code="AQ坏代码LEGEND"))
    assert units["attacker"] == []
    assert units["defender"] == list(REAL_RACES)


def test_pending_ranking_counts_mirror_race_once():
    """镜像内战：同一精灵在双方都出场时，「频次」按场次算（同一场不重复计数）。"""
    mirror_code = encode({"ps": [{"p": 0, "r": REAL_RACES[0]}], "sc": 0})
    mirror = {"scene": "rank", "actual_winner": 0, "attacker_formation_code": mirror_code,
              "defender": {"cf": {"ps": [{"p": 0, "r": REAL_RACES[0]}]},
                           "records": {1: {"id": 1, "r": REAL_RACES[0]}}}}
    units = calib.battle_units(mirror)
    assert units["attacker"] == [REAL_RACES[0]] and units["defender"] == [REAL_RACES[0]]
    diagnosis = calib.diagnose_mispredictions([mirror], predictor=lambda _s: 0.2,
                                              plugins=REAL_PLUGINS)
    entry = next(item for item in diagnosis["pending_ranking"]
                 if item["id"] == "精灵:%d:甲" % REAL_RACES[0])
    assert entry["count"] == 1 and len(entry["samples"]) == 1


def test_diagnose_pending_ranking_on_real_shape():
    """真实形态样本 + 插件索引：pending_ranking 非空且命中待验证精灵/英雄技/元能技。"""
    diagnosis = calib.diagnose_mispredictions([_real_sample()], predictor=lambda _s: 0.2,
                                              plugins=REAL_PLUGINS)
    assert diagnosis["mispredicted"] == 1
    ranking = diagnosis["pending_ranking"]
    assert ranking, "真实形态样本的待验证清单不能为空"
    kinds = {(item["kind"], str(item["id"])) for item in ranking}
    assert ("精灵插件", "精灵:%d:甲" % REAL_RACES[0]) in kinds
    assert ("精灵插件", "精灵:%d:乙" % REAL_RACES[1]) in kinds
    assert ("英雄技", "英雄技:%d" % REAL_HERO) in kinds
    assert ("元能技", "元素技:%d" % REAL_ELEMENT) in kinds
    # 已实证条目、以及实战验证的防御之力 25 都不进清单
    assert all(item["status"] == "待验证" for item in ranking)
    assert all("9999" not in str(item["id"]) for item in ranking)
    assert diagnosis["plugin_status"]["readonly"] is True


# ================================================================ 10. 指纹口径自洽（缺陷 2）
def _fp_variants():
    """(说明, 样本)：全部是「同一场真实对局」的不同写法，必须产出同一个指纹。"""
    base = {"scene": "rank", "attacker_formation_code": CODE, "actual_winner": 0,
            "defender": {"name": "对手", "defense_buff": 25}}
    return [
        ("基线", dict(base)),
        ('winner="我方"', dict(base, actual_winner="我方")),
        ('winner="attacker"', dict(base, actual_winner="attacker")),
        ("阵型代码带首尾空格", dict(base, attacker_formation_code="  " + CODE + "  ")),
        ("tags 不同", dict(base, tags=["上分", "夜战"])),
        ("notes 不同", dict(base, notes="换一条备注")),
        ("scene 大写带空格", dict(base, scene=" RANK ")),
        ("defender 用 bi 写", dict(base, defender={"name": "对手", "bi": 25})),
        ("顶层 bi 写法", dict(base, defender={"name": "对手"}, bi=25)),
    ]


def test_fingerprint_is_stable_across_alias_spellings():
    """同一语义的别名写法必须同一指纹：winner/tags/notes/空格/scene/bi。"""
    expected = calib.fingerprint_of(_fp_variants()[0][1])
    for label, sample in _fp_variants():
        assert calib.fingerprint_of(sample) == expected, label


def test_fingerprint_of_raw_equals_fingerprint_of_normalized():
    """fingerprint_of(原始) == fingerprint_of(归一化) == 归一化后的 fingerprint。"""
    for label, sample in _fp_variants():
        normalized = calib.normalize_sample(sample)
        assert calib.fingerprint_of(sample) == calib.fingerprint_of(normalized), label
        assert calib.fingerprint_of(normalized) == normalized["fingerprint"], label
        assert normalized["actual_winner"] in (0, 1), label
        assert normalized["scene"] == "rank", label
        assert normalized["attacker_formation_code"] == CODE, label


def test_store_dedupes_alias_spellings(tmp_path):
    """先用别名写法导入、再用规范写法导入（tags/notes 不同）→ 判重复、只落一份。"""
    store = calib.CalibrationStore(str(tmp_path / "store"))
    first = store.add(dict(_fp_variants()[0][1]))
    assert first["created"] is True
    alias = dict(_fp_variants()[0][1], actual_winner="我方", tags=["上分"], notes="另一条备注",
                 attacker_formation_code=" " + CODE + " ", scene=" Rank ")
    second = store.add(alias)
    assert second["created"] is False
    assert second["fingerprint"] == first["fingerprint"]
    with_spaces = store.add(dict(_fp_variants()[0][1], attacker_formation_code="  " + CODE))
    assert with_spaces["created"] is False
    assert len(store.load_all()) == 1


def test_loaded_sample_fingerprint_is_self_consistent(tmp_path):
    """落盘样本重新加载后，fingerprint_of(loaded) == loaded["fingerprint"]（严格自洽）。"""
    store = calib.CalibrationStore(str(tmp_path / "store"))
    store.add(_fp_variants()[0][1])
    store.add(dict(_fp_variants()[0][1], scene="arena", actual_winner=1))
    loaded = store.load_all()
    assert len(loaded) == 2
    for sample in loaded:
        assert sample["fingerprint"]
        assert calib.fingerprint_of(sample) == sample["fingerprint"]
        assert calib.fingerprint_of(calib.normalize_sample(sample)) == sample["fingerprint"]


def test_tags_and_notes_are_documented_as_ignored():
    """FINGERPRINT_IGNORED 与模块文档口径一致：tags / notes 都不参与指纹。"""
    assert "tags" in calib.FINGERPRINT_IGNORED
    assert "notes" in calib.FINGERPRINT_IGNORED
    assert "sample_id" in calib.FINGERPRINT_IGNORED
    assert "recorded_at" in calib.FINGERPRINT_IGNORED


# ================================================================ 11. 引擎路径的种子口径（缺陷 3）
def _engine_sample(tmp_path):
    """engine_predict 需要的最小样本：阵型代码 + 可读背包 + cf/records。"""
    roster = tmp_path / "roster.json"
    roster.write_text(json.dumps({"pets": []}), encoding="utf-8")
    return {"scene": "rank", "actual_winner": 0,
            "attacker_formation_code": CODE, "attacker_roster_path": str(roster),
            "defender": {"cf": {"ps": [{"p": 0, "r": REAL_RACES[0]}]},
                         "records": {1: {"id": 1, "r": REAL_RACES[0]}}}}


def _patch_engine(monkeypatch, calls, winner_of=None):
    """把 pvp_input / run_batch 换成假实现，并记录每次 run_batch 的 (n, seed)。"""
    def fake_pvp_input(src, code, roster, opponent, scene, presets, plugins, **kwargs):
        return {"units": []}, [], None

    def fake_run_batch(inp, plugins, n, seed, on_battle=None):
        calls.append((n, seed))
        battles = []
        for index in range(n):
            one = seed + index
            winner = winner_of(one) if winner_of else (0 if one % 2 == 0 else 1)
            battles.append({"i": index, "seed": one, "winner": winner, "reason": "测试",
                            "rounds": 3, "error": None})
        return {"battles": battles}

    monkeypatch.setattr("aoqi_sim.lineup.pvp_input", fake_pvp_input)
    monkeypatch.setattr("aoqi_sim.batch.run_batch", fake_run_batch)


def test_engine_predict_contiguous_seeds_use_single_batch(monkeypatch, tmp_path):
    """连续种子 [3, 4, 5] → 一次 run_batch(n=3, seed=3)。"""
    calls = []
    _patch_engine(monkeypatch, calls)
    result = calib.engine_predict(_engine_sample(tmp_path), src={"x": 1}, plugins={"p": 1},
                                  seeds=[3, 4, 5])
    assert calls == [(3, 3)]
    assert result["seeds"] == [3, 4, 5]
    assert result["total"] == 3


def test_engine_predict_non_contiguous_seeds_run_each_seed(monkeypatch, tmp_path):
    """非连续种子 [0, 5, 10] 必须逐种子跑，绝不退化成 0/1/2，并正确汇总胜率。"""
    calls = []
    _patch_engine(monkeypatch, calls, winner_of=lambda seed: 0 if seed in (0, 10) else 1)
    result = calib.engine_predict(_engine_sample(tmp_path), src={"x": 1}, plugins={"p": 1},
                                  seeds=[0, 5, 10])
    assert calls == [(1, 0), (1, 5), (1, 10)]
    assert result["seeds"] == [0, 5, 10]           # 不是 [0, 1, 2]
    assert (result["wins"], result["total"]) == (2, 3)
    assert result["predicted_win_prob"] == pytest.approx(2 / 3.0)
    assert [row["seed"] for row in result["sim_battle"]["battles"]] == [0, 5, 10]


def test_engine_predict_scalar_and_empty_seeds(monkeypatch, tmp_path):
    """单个整数种子与空种子集合都要能用（命令行侧始终是列表）。"""
    calls = []
    _patch_engine(monkeypatch, calls)
    result = calib.engine_predict(_engine_sample(tmp_path), src={"x": 1}, plugins={"p": 1},
                                  seeds=7)
    assert calls == [(1, 7)] and result["seeds"] == [7]
    calls.clear()
    result = calib.engine_predict(_engine_sample(tmp_path), src={"x": 1}, plugins={"p": 1},
                                  seeds=[])
    assert calls == [(1, 0)] and result["seeds"] == [0]


# ================================================================ 8. 不污染仓库数据目录
def test_repo_data_dir_not_created():
    if DATA_EXISTED:
        pytest.skip("测试开始时 data/pvp_calibration 已存在（不是本测试创建的，不做断言）")
    assert not os.path.exists(DATA_DIR), "测试不应在仓库 data/pvp_calibration 里写任何东西"



# ---------------------------------------------------------------- Wave 11C Stage 4.3：diagnose 回查

_INSPECTION_ACTIONS = [
    {"kind": "skill", "skill_id": 201, "source": {"team_id": 0, "fighter_id": 1,
                                                  "reported_vigour": 50},
     "targets": [], "reported_round_number": 1, "raw": {"cti": 0, "cci": 1, "si": 201}},
    {"kind": "skill", "skill_id": 202, "source": {"team_id": 1, "fighter_id": 9,
                                                  "reported_vigour": 50},
     "targets": [], "reported_round_number": 1, "raw": {"cti": 1, "cci": 9, "si": 202}},
]


def _inspection_payload(actions=None):
    """`battle-inspection.json` 的最小合法形状（顶层 actions 是 real_battle_path 的契约）。"""
    actions = actions if actions is not None else _INSPECTION_ACTIONS
    return {"schema_version": 1, "kind": "battle-inspection", "status": "found",
            "actions": actions, "record_key": "bi_1", "battle_id": 1,
            "battles": [{"actions": actions}]}


def _sim_log(mismatch_at=None):
    """引擎事件流（形状同 result["log"]）：与真实侧逐条对齐，`mismatch_at` 处改成别的技能号。"""
    log = []
    for index, action in enumerate(_INSPECTION_ACTIONS):
        si = action["skill_id"]
        if mismatch_at == index:
            si += 1000
        log.append({"type": "出手", "actor": "%d:%d" % (action["source"]["team_id"],
                                                        action["source"]["fighter_id"]),
                    "skill_id": si, "round": 1, "vigour": 50})
    return log


def _engine_predictor(mismatch_at=None):
    """模拟 `--run-sim` 的引擎 predictor：同时给概率与引擎事件流。"""

    def predictor(_sample_):
        return {"predicted_win_prob": 0.9, "sim_battle": {"log": _sim_log(mismatch_at=mismatch_at)}}

    return predictor


def _write_inspection(root, record_key, payload=None):
    """在 tmp_path 下伪造 `<root>/battles/<record_key>/battle-inspection.json`（**只读回查**用）。"""
    directory = os.path.join(str(root), "battles", record_key)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "battle-inspection.json")
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(payload if payload is not None else _inspection_payload(), stream,
                  ensure_ascii=False)
    return path


def test_diagnose_backfills_real_battle_from_record_key(tmp_path):
    """样本只有 `record_key`（没有 real_battle / real_battle_path）→ 只读回查到本地战报。

    这正是 Wave 11C 之前 3 场真实错判全部显示 no_battle_log 的根因之一：
    样本没内联战报，diagnose 也不去 battles/<record_key>/ 找。
    """
    _write_inspection(tmp_path, "bi_1")
    sample = _sample(actual_winner=1, sample_id="with-key", record_key="bi_1")
    diagnosis = calib.diagnose_mispredictions(
        [sample], predictor=_engine_predictor(mismatch_at=0), plugins=FAKE_PLUGINS,
        bench_dirs=[str(tmp_path)])
    case = diagnosis["cases"][0]
    assert case["record_key"] == "bi_1"
    assert case["degraded"] is None
    assert case["divergence"]["found"] is True
    assert case["divergence"]["index"] == 0
    assert any("回查" in note for note in case["notes"])


def test_diagnose_backfills_from_real_battle_path_record_key(tmp_path):
    """样本只带 `real_battle_path`（指向已失效的绝对路径）→ 用路径里的 record_key 回查。

    `sync-calibration` 写的 absolute path 换机器/换检出就失效，这是第二个真实根因。
    """
    _write_inspection(tmp_path, "bi_44722972598")
    stale = os.path.join(str(tmp_path), "gone", "battles", "bi_44722972598",
                         "battle-inspection.json")
    sample = _sample(actual_winner=1, sample_id="stale-path", real_battle_path=stale)
    diagnosis = calib.diagnose_mispredictions(
        [sample], predictor=_engine_predictor(mismatch_at=0), plugins=FAKE_PLUGINS,
        bench_dirs=[str(tmp_path)])
    case = diagnosis["cases"][0]
    assert case["record_key"] == "bi_44722972598"
    assert case["degraded"] is None
    assert case["divergence"]["found"] is True
    assert any("real_battle_path 读取失败" in note for note in case["notes"])


def test_diagnose_uses_engine_sim_battle_from_predictor():
    """predictor（`--run-sim` 的引擎）返回的 `sim_battle.log` 必须被用于对齐。

    此前只读 sample["sim_prediction"]，引擎明明跑了却永远拿不到事件流。
    """
    real_battle = {"actions": _INSPECTION_ACTIONS}

    def predictor(_sample_):
        return {"predicted_win_prob": 0.9, "sim_battle": {"log": _sim_log(mismatch_at=1)}}

    sample = _sample(actual_winner=1, sample_id="engine-log", real_battle=real_battle)
    diagnosis = calib.diagnose_mispredictions([sample], predictor=predictor,
                                              plugins=FAKE_PLUGINS)
    case = diagnosis["cases"][0]
    assert case["degraded"] is None
    assert case["divergence"]["found"] is True
    assert case["divergence"]["index"] == 1
    assert case["divergence"]["real"]["si"] == 202
    assert case["divergence"]["sim"]["si"] == 1202


def test_diagnose_prefers_inline_real_battle_over_backfill(tmp_path):
    """内嵌 real_battle 优先：本地哪怕也有同名记录，也不去读（顺序与旧口径一致）。"""
    _write_inspection(tmp_path, "bi_1", _inspection_payload(actions=[]))   # 空 actions＝读不出
    inline = {"actions": _INSPECTION_ACTIONS}
    sample = _sample(actual_winner=1, sample_id="inline", record_key="bi_1",
                     real_battle=inline)
    diagnosis = calib.diagnose_mispredictions(
        [sample], predictor=_engine_predictor(mismatch_at=0), plugins=FAKE_PLUGINS,
        bench_dirs=[str(tmp_path)])
    case = diagnosis["cases"][0]
    assert case["degraded"] is None
    assert not any("回查" in note for note in case["notes"])


def test_diagnose_still_degrades_when_nothing_found(tmp_path):
    """回查也找不到（目录里没有这条 record_key）→ 仍然如实降级成 no_battle_log，不假装有战报。"""
    sample = _sample(actual_winner=1, sample_id="missing", record_key="bi_404")
    diagnosis = calib.diagnose_mispredictions(
        [sample], predictor=lambda _s: 0.9, plugins=FAKE_PLUGINS, bench_dirs=[str(tmp_path)])
    case = diagnosis["cases"][0]
    assert case["degraded"] == "no_battle_log"
    assert case["divergence"] is None
    assert case["sample_diff"]["has_real_battle"] is False


def test_diagnose_backfill_is_read_only(tmp_path):
    """回查全程只读：跑完之后战报文件内容与 mtime 都不变。"""
    path = _write_inspection(tmp_path, "bi_1")
    before = open(path, "rb").read()
    mtime = os.path.getmtime(path)
    sample = _sample(actual_winner=1, sample_id="readonly", record_key="bi_1")
    calib.diagnose_mispredictions([sample], predictor=lambda _s: 0.9, plugins=FAKE_PLUGINS,
                                  bench_dirs=[str(tmp_path)])
    assert open(path, "rb").read() == before
    assert os.path.getmtime(path) == mtime


def test_record_key_of_sample_variants():
    """`_record_key_of_sample`：显式键优先、路径兜底、拿不到就 None（绝不猜）。"""
    assert calib._record_key_of_sample({"record_key": "bi_9"}) == "bi_9"
    assert calib._record_key_of_sample({"source_record": "bi_8"}) == "bi_8"
    assert calib._record_key_of_sample(
        {"real_battle_path": os.path.join("x", "battles", "bi_7", "battle-inspection.json")}) == "bi_7"
    assert calib._record_key_of_sample({}) is None
    assert calib._record_key_of_sample({"real_battle_path": "/tmp/other.json"}) is None
# ================================================================ 5c. ses=-1 空放对齐（Wave 13B）
def test_report_skill_records_marks_skipped_from_execute_code_and_raw_ses():
    """战报空放的两种写法都要认：`execute_code` 与原始 `raw.ses`；读不到时不算空放。

    变异思路：把 `skipped` 写死 False，前两个断言立刻红；只认 `execute_code` 而不回退
    `raw.ses`，第 2 条立刻红。
    """
    actions = [
        {"kind": "skill", "skill_id": 207381, "execute_code": -1,
         "source": {"team_id": 0, "fighter_id": 2181}, "targets": []},
        {"kind": "skill", "skill_id": 207588, "raw": {"ses": -1},
         "source": {"team_id": 0, "fighter_id": 2207}, "targets": []},
        {"kind": "skill", "skill_id": 207409, "execute_code": 1,
         "source": {"team_id": 1, "fighter_id": 2584}, "targets": []},
        {"kind": "skill", "skill_id": 207380,
         "source": {"team_id": 1, "fighter_id": 2597}, "targets": []},
    ]
    records = calib._report_skill_records(actions)
    assert [record["skipped"] for record in records] == [True, True, False, False]
    assert [record["execute_code"] for record in records] == [-1, -1, 1, None]
    # 旧字段一字不改
    assert [(record["actor"], record["si"]) for record in records] == [
        ("0:2181", 207381), ("0:2207", 207588), ("1:2584", 207409), ("1:2597", 207380)]


def test_sim_skill_records_emits_skipped_record_for_skip_event():
    """模拟侧「跳过出手」收成一条 `skipped=True`、无技能号、无目标的空放记录。

    变异思路：删掉 `跳过出手` 分支，条数与 `skipped` 全部断言红。
    """
    log = [
        {"type": "出手", "actor": "0:2212", "skill_id": 207617, "vigour": 130},
        {"type": "伤害", "actor": "0:2212", "target": "1:1364", "value": 100},
        {"type": "跳过出手", "unit": "0:2181", "reason": "灵力枷锁"},
        {"type": "出手", "actor": "1:2584", "skill_id": 207409, "vigour": 130},
    ]
    records = calib._sim_skill_records(log)
    assert len(records) == 3
    assert records[1]["actor"] == "0:2181" and records[1]["skipped"] is True
    assert records[1]["si"] is None and records[1]["targets"] == []
    assert records[1]["skip_reason"] == "灵力枷锁"
    assert records[0]["skipped"] is False and records[0]["damage_targets"] == 1
    assert records[2]["actor"] == "1:2584" and records[2]["skipped"] is False


def test_first_divergence_pairs_real_skipped_with_sim_skip():
    """同角色 `ses=-1` vs 模拟「跳过出手」= 同一空放回合，不报假分叉（Wave 13B 主用例）。

    形状取自 `bi_44723417995` #013/#014/#015：真实 #013 是 `0:2181` 空放（ses=-1）、
    #014 `1:2584` 常规、#015 `1:2597` 额外出手；模拟第 5 手是 `0:2181` 跳过出手、
    第 6/7 手与真实一致。旧口径会在第 5 手报「行动者分叉 0:2181 → 1:2584」。
    """
    real = {"actions": [
        {"kind": "skill", "skill_id": 207617, "execute_code": 1,
         "source": {"team_id": 0, "fighter_id": 2212}, "targets": []},
        {"kind": "skill", "skill_id": 207381, "execute_code": -1,
         "source": {"team_id": 0, "fighter_id": 2181}, "targets": []},
        {"kind": "skill", "skill_id": 207409, "execute_code": 1,
         "source": {"team_id": 1, "fighter_id": 2584}, "targets": []},
        {"kind": "skill", "skill_id": 207380, "execute_code": 1,
         "source": {"team_id": 1, "fighter_id": 2597}, "targets": []},
    ]}
    sim = {"log": [
        {"type": "出手", "actor": "0:2212", "skill_id": 207617, "vigour": 130},
        {"type": "跳过出手", "unit": "0:2181", "reason": "灵力枷锁"},
        {"type": "出手", "actor": "1:2584", "skill_id": 207409, "vigour": 130},
        {"type": "出手", "actor": "1:2597", "skill_id": 207380, "vigour": 130},
    ]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is False
    assert "完全一致" in divergence["reason"]


def test_first_divergence_keeps_skipped_mismatch_when_sim_actually_acted():
    """反向保护：真实空放、模拟真的出了手 ⇒ 仍报分叉（不把真差异洗成一致）。

    变异思路：把「两侧都空放才放行」改成「只要有一侧空放就放行」，本测试立刻红。
    """
    real = {"actions": [
        {"kind": "skill", "skill_id": 207381, "execute_code": -1,
         "source": {"team_id": 0, "fighter_id": 2181}, "targets": []},
    ]}
    sim = {"log": [
        {"type": "出手", "actor": "0:2181", "skill_id": 207381, "vigour": 130},
    ]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["index"] == 0
    fields = {item["field"]: item for item in divergence["fields"]}
    assert fields["空放"]["real"] is True and fields["空放"]["sim"] is False


def test_first_divergence_skipped_mismatch_other_actor_still_reports():
    """真实空放、模拟在同一位置换成了别的角色 ⇒ 仍报行动者分叉。"""
    real = {"actions": [
        {"kind": "skill", "skill_id": 207381, "execute_code": -1,
         "source": {"team_id": 0, "fighter_id": 2181}, "targets": []},
    ]}
    sim = {"log": [
        {"type": "跳过出手", "unit": "0:2207", "reason": "灵力枷锁"},
    ]}
    divergence = calib.first_skill_divergence(real, sim)
    assert divergence["found"] is True
    assert divergence["diverged_field"] == "actor"


def test_sim_skill_records_without_skip_is_byte_identical():
    """没有「跳过出手」事件时，输出与旧版逐字相同（只多 `skipped` 一个字段）。"""
    log = [
        {"type": "出手", "actor": "0:1", "skill_id": 101, "vigour": 100},
        {"type": "伤害", "actor": "0:1", "target": "1:1", "value": 500, "critical": True},
        {"type": "状态", "unit": "0:1", "name": "待发连携"},
    ]
    records = calib._sim_skill_records(log)
    assert len(records) == 1
    record = records[0]
    assert record["actor"] == "0:1" and record["si"] == 101
    assert record["damage_targets"] == 1
    assert record["statuses"] == ["待发连携"]
    assert record["skipped"] is False
    assert "skip_reason" not in record          # 只在空放记录上出现

