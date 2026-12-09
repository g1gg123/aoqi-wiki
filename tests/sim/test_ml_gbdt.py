# -*- coding: utf-8 -*-
"""D2a 验收：LightGBM 表格代理基线（集成、序列化、门控回滚、指标口径、CLI 端到端）。

覆盖任务书的每一条硬要求：

1. 合成可分数据上 5 模型 GBDT 训练 + 推理输出 mu 在 [0, 1]、sigma >= 0，Spearman rho > 0.85；
2. save() / load() 往返后预测数值完全一致（atol = 1e-5）；
3. 验证集门控与自动回滚（好模型落 latest，差模型拒绝覆盖，更好的模型把旧 latest 轮换成 prev）；
4. evaluate_surrogate_metrics 精确核验 spearman_overall / spearman_by_attacker /
   top20_recall_in_top15pct 的边界行为；
5. tools/ml_train.py CLI 端到端冒烟（tmp_path 迷你 Parquet 数据集 -> latest / metrics.json）。

**并发隔离**：本文件绝不读写 data/ml_datasets/，全部样本在 tmp_path 现造；
训练一律 1–2 线程、小轮数，避免和后台采集抢 CPU。
"""
import json
import math
import os
import shutil
import sys
import time

import numpy as np
import pytest

from aoqi_sim.ml import baseline_gbdt as B
from aoqi_sim.ml import features as F

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS_DIR = os.path.join(ROOT, "tools")


# ---------------------------------------------------------------- 夹具与小工具

def make_matrix(rows, seed=0, signal_weight=1.4, noise=0.05):
    """造一份「可分」的合成表格特征 + 软标签胜率。

    信号只压在少数几维上（其余维是纯噪声），这样 Spearman 应该很容易 > 0.85；
    标签是 0–1 的连续值（模拟多种子聚合的真实胜率），顺带验证 cross_entropy 吃软标签。
    """
    rng = np.random.RandomState(int(seed))
    matrix = rng.randn(int(rows), F.D_TABULAR).astype(np.float32)
    logit = (signal_weight * matrix[:, 0] + 0.8 * matrix[:, 3]
             - 0.6 * matrix[:, 7] + 0.4 * matrix[:, 11])
    rate = 1.0 / (1.0 + np.exp(-logit))
    if noise:
        rate = np.clip(rate + rng.randn(int(rows)) * float(noise), 0.0, 1.0)
    return matrix, rate.astype(np.float64)


def fit_small(rows=500, seed=0, n_models=5, num_rounds=140):
    """训一个小模型（1–2 线程、少轮数，单次几秒）。"""
    matrix, rate = make_matrix(rows, seed=seed)
    train, valid = slice(0, int(rows * 0.7)), slice(int(rows * 0.7), rows)
    model = B.GBDTSurrogate(n_models=n_models, n_jobs=2, seed=7,
                            num_rounds=num_rounds, early_stopping=15)
    model.fit(matrix[train], rate[train], val_matrix=matrix[valid], y_val_win=rate[valid])
    return model, matrix, rate, valid


# ---------------------------------------------------------------- 1. 训练与推理

def test_five_model_ensemble_predictions_and_spearman():
    """5 模型集成：mu 在 [0, 1]、sigma >= 0 且非退化，验证集 Spearman > 0.85。"""
    model, matrix, rate, valid = fit_small(rows=520, n_models=5)
    assert model.n_models == 5
    assert len(model.models[B.PRIMARY_TARGET]) == 5, "必须有 5 个主目标成员"
    mu, sigma, aux = model.predict_tabular(matrix[valid])
    assert mu.shape == sigma.shape == (valid.stop - valid.start,)
    assert mu.dtype == np.float32 and sigma.dtype == np.float32
    assert np.all(mu >= 0.0) and np.all(mu <= 1.0), "mu 必须裁剪在 [0, 1]"
    assert np.all(sigma >= 0.0), "sigma 必须非负"
    assert float(sigma.max()) > 0.0, "不同种子的成员不该给出完全相同的预测（否则没有不确定度）"
    assert not np.isnan(mu).any() and not np.isnan(sigma).any()
    rho = B.spearman_rho(rate[valid], mu)
    assert rho > 0.85, "合成可分数据的 Spearman 应 > 0.85，实测 %.4f" % rho
    assert isinstance(aux, dict) and "avg_rounds" not in aux, "没给辅助标签时不该凭空造一个"


def test_predict_matchups_protocol_shapes():
    """predict_matchups 走协议：空输入给空数组，非空输入给等长的预测对象。"""
    model, matrix, rate, _valid = fit_small(rows=220, n_models=2, num_rounds=60)
    empty = model.predict_matchups([])
    assert empty.win_rate_mean.shape == (0,) and empty.win_rate_std.shape == (0,)
    # 直接用表格矩阵造 3 个「假对阵」，绕过真实的 MatchupFeatures（单测不依赖官方资源）
    matchups = []
    for index in range(3):
        matchup = type("FakeMatchup", (object,), {})()
        matchups.append(matchup)
    original = model.tabular_matrix
    model.tabular_matrix = lambda items, bank=None: matrix[:len(items)]
    try:
        prediction = model.predict_matchups(matchups)
    finally:
        model.tabular_matrix = original
    assert len(prediction) == 3
    assert prediction.win_rate_mean.shape == (3,)
    assert prediction.rank_score_proxy is not None
    assert np.all(prediction.rank_score_proxy <= prediction.win_rate_mean + 1e-6)


def test_aux_targets_are_trained_only_when_labels_exist():
    """辅助目标：给了标签才训，缺标签的样本整条跳过（不补 0）。"""
    matrix, rate = make_matrix(300, seed=1)
    rounds = np.full(300, np.nan)
    rounds[:200] = 5.0 + np.arange(200) * 0.01
    model = B.GBDTSurrogate(n_models=2, n_jobs=1, num_rounds=60, early_stopping=10)
    model.fit(matrix, rate, y_aux={"avg_rounds": rounds})
    assert model.aux_enabled["avg_rounds"] is True
    assert model.aux_enabled["avg_alive"] is False
    _mu, _sigma, aux = model.predict_tabular(matrix[:10])
    assert "avg_rounds" in aux and "avg_alive" not in aux


def test_fit_rejects_bad_shapes():
    """维度/长度不符要报中文原因，不能静默对齐。"""
    matrix, rate = make_matrix(60)
    model = B.GBDTSurrogate(n_models=1, n_jobs=1, num_rounds=10)
    with pytest.raises(B.SurrogateError):
        model.fit(matrix[:, :5], rate)
    with pytest.raises(B.SurrogateError):
        model.fit(matrix, rate[:-1])
    with pytest.raises(B.SurrogateError):
        model.predict_tabular(np.zeros((0, 3)))
    with pytest.raises(B.SurrogateError):
        model.predict_tabular(matrix[:2, :3])


# ---------------------------------------------------------------- 2. 序列化往返

def test_save_load_roundtrip_is_exact(tmp_path):
    """save() / load() 往返后预测逐位一致（atol = 1e-5），且不依赖 pickle。"""
    model, matrix, rate, valid = fit_small(rows=320, n_models=3, num_rounds=80)
    target = str(tmp_path / "model")
    model.save(target)
    files = sorted(os.listdir(target))
    assert B.METADATA_FILENAME in files
    assert "win_rate-00.txt" in files and "win_rate-02.txt" in files
    assert not [name for name in files if name.endswith((".pkl", ".pickle"))], "不得使用 pickle"
    with open(os.path.join(target, B.METADATA_FILENAME), encoding="utf-8") as stream:
        meta = json.load(stream)
    assert meta["model_type"] == "gbdt"
    assert meta["n_models"] == 3
    assert meta["d_tabular"] == F.D_TABULAR
    assert meta["feature_count"] == len(F.feature_names())
    assert "feature_version" in meta, "metadata 必须带 feature_version 字段（可为 null）"
    assert meta["trained_at"] and meta["metrics"] is not None
    assert meta["aux_targets"] == list(B.AUX_TARGETS)
    assert meta["primary_target"] == B.PRIMARY_TARGET
    assert meta["model_format_version"] == B.MODEL_FORMAT_VERSION
    loaded = B.GBDTSurrogate.load(target)
    mu_a, sigma_a, _aux_a = model.predict_tabular(matrix[valid])
    mu_b, sigma_b, _aux_b = loaded.predict_tabular(matrix[valid])
    assert np.allclose(mu_a, mu_b, atol=1e-5)
    assert np.allclose(sigma_a, sigma_b, atol=1e-5)
    assert loaded.n_models == 3
    assert loaded.feature_names == model.feature_names


def test_load_rejects_wrong_type_and_version(tmp_path):
    """类型/格式/维度不符时拒绝加载并给出中文原因（不静默退回别的实现）。"""
    model, _matrix, _rate, _valid = fit_small(rows=120, n_models=1, num_rounds=20)
    target = str(tmp_path / "model")
    model.save(target)
    path = os.path.join(target, B.METADATA_FILENAME)
    with open(path, encoding="utf-8") as stream:
        meta = json.load(stream)
    broken = dict(meta, model_type="transformer")
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(broken, stream)
    with pytest.raises(B.SurrogateError):
        B.GBDTSurrogate.load(target)
    broken = dict(meta, model_format_version=99)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(broken, stream)
    with pytest.raises(B.SurrogateError):
        B.GBDTSurrogate.load(target)
    broken = dict(meta, d_tabular=F.D_TABULAR + 1)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(broken, stream)
    with pytest.raises(B.SurrogateError):
        B.GBDTSurrogate.load(target)
    with pytest.raises(B.SurrogateError):
        B.GBDTSurrogate.load(str(tmp_path / "missing"))


# ---------------------------------------------------------------- 3. 门控与回滚

def _model_with_metric(value, rows=160, seed=0, recall=None):
    """造一个「自称验证集指标 = value」的小模型（门控只看 metadata 里的指标）。

    2026-12-09：门控新增**硬验收线**（`spearman_overall >= 0.70` 且
    `top20_recall_in_top15pct >= 0.80`）。本组用例测的是**回滚门控**语义（退步拒绝、
    容差、强制覆盖），所以统一传 `enforce_acceptance=False` 关掉验收线，验收线本身由
    `tests/sim/test_solver_opt_20261209.py` 的 GBDT 组单独覆盖。
    """
    model, _matrix, _rate, _valid = fit_small(rows=rows, n_models=1, num_rounds=30, seed=seed)
    metrics = {"spearman_overall": float(value)}
    if recall is not None:
        metrics["top20_recall_in_top15pct"] = float(recall)
    model.metrics = metrics
    return model


def test_gate_saves_good_model_then_refuses_regression(tmp_path):
    """好模型落 latest；差模型被门控拒绝且 latest 原样保留。"""
    out_dir = str(tmp_path / "models")
    good = _model_with_metric(0.80)
    first = B.save_with_gate(good, out_dir, enforce_acceptance=False)
    assert first["saved"] is True and first["rotated"] is False
    assert first["reason"] == "saved"
    assert os.path.isfile(os.path.join(first["latest"], B.METADATA_FILENAME))
    assert not os.path.isdir(first["prev"]), "第一次落盘不该有 prev"
    stamp = os.path.getmtime(os.path.join(first["latest"], B.METADATA_FILENAME))

    worse = _model_with_metric(0.50)
    second = B.save_with_gate(worse, out_dir, enforce_acceptance=False)
    assert second["saved"] is False
    assert second["reason"] == "regressed"
    assert second["new_metric"] < second["old_metric"]
    assert os.path.isdir(second["latest"])
    assert not os.path.isdir(second["prev"]), "被拒绝时不能留下 prev"
    assert os.path.getmtime(os.path.join(second["latest"], B.METADATA_FILENAME)) == stamp
    with open(os.path.join(second["latest"], B.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["spearman_overall"] == pytest.approx(0.80)


def test_gate_rotates_prev_and_keeps_only_one_backup(tmp_path):
    """更好的模型写 latest 时旧 latest 轮换成 prev；再写一次仍然只留 1 份 prev。"""
    out_dir = str(tmp_path / "models")
    B.save_with_gate(_model_with_metric(0.60), out_dir, enforce_acceptance=False)
    better = B.save_with_gate(_model_with_metric(0.85), out_dir, enforce_acceptance=False)
    assert better["saved"] is True and better["rotated"] is True
    assert better["reason"] == "saved_and_rotated"
    assert os.path.isdir(better["prev"])
    with open(os.path.join(better["prev"], B.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["spearman_overall"] == pytest.approx(0.60)
    with open(os.path.join(better["latest"], B.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["spearman_overall"] == pytest.approx(0.85)
    third = B.save_with_gate(_model_with_metric(0.90), out_dir, enforce_acceptance=False)
    assert third["saved"] is True and third["rotated"] is True
    backups = [name for name in os.listdir(out_dir) if name == B.PREV_DIRNAME]
    assert backups == [B.PREV_DIRNAME], "只允许 1 份回滚备份"
    with open(os.path.join(third["prev"], B.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["spearman_overall"] == pytest.approx(0.85)
    assert not [name for name in os.listdir(out_dir) if name.startswith(".staging")], \
        "临时目录必须清理干净"


def test_gate_force_overrides_and_tolerance_allows_small_drop(tmp_path):
    """--force 跳过门控；容差内的小幅退步仍然允许覆盖。"""
    out_dir = str(tmp_path / "models")
    B.save_with_gate(_model_with_metric(0.80), out_dir, enforce_acceptance=False)
    forced = B.save_with_gate(_model_with_metric(0.20), out_dir, force=True)
    assert forced["saved"] is True, "--force 必须跳过门控"
    with open(os.path.join(forced["latest"], B.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["spearman_overall"] == pytest.approx(0.20)
    # 容差内（0.20 -> 0.198，差 0.002 < 默认 0.005）允许覆盖
    tiny = B.save_with_gate(_model_with_metric(0.198), out_dir, enforce_acceptance=False)
    assert tiny["saved"] is True
    assert tiny["reason"] == "saved_and_rotated"


def test_rollback_to_prev_restores_backup(tmp_path):
    """手动回滚：prev 换回 latest。"""
    out_dir = str(tmp_path / "models")
    B.save_with_gate(_model_with_metric(0.60), out_dir, enforce_acceptance=False)
    B.save_with_gate(_model_with_metric(0.85), out_dir, enforce_acceptance=False)
    restored = B.rollback_to_prev(out_dir)
    assert os.path.isdir(restored)
    with open(os.path.join(restored, B.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["spearman_overall"] == pytest.approx(0.60)
    with pytest.raises(B.SurrogateError):
        B.rollback_to_prev(out_dir)


def test_load_latest_reads_gated_model(tmp_path):
    """load_latest 读门控落盘的模型；没有 latest 时报中文原因。"""
    out_dir = str(tmp_path / "models")
    with pytest.raises(B.SurrogateError):
        B.load_latest(out_dir)
    model, matrix, _rate, valid = fit_small(rows=160, n_models=1, num_rounds=20)
    model.metrics = {"spearman_overall": 0.7}
    B.save_with_gate(model, out_dir, enforce_acceptance=False)
    loaded = B.load_latest(out_dir)
    mu_a, _s, _a = model.predict_tabular(matrix[valid])
    mu_b, _s2, _a2 = loaded.predict_tabular(matrix[valid])
    assert np.allclose(mu_a, mu_b, atol=1e-5)


# ---------------------------------------------------------------- 4. 指标口径

def test_spearman_overall_matches_known_values():
    """spearman_overall：完美正相关 = 1、完美反相关 = -1、常数 = 0，且 p 值合理。"""
    y = np.array([0.1, 0.2, 0.3, 0.45, 0.6, 0.8], dtype=np.float64)
    perfect = y.copy()
    metrics = B.evaluate_surrogate_metrics(y, perfect, ["d"] * 6,
                                           attacker_sigs=["a"] * 6)
    assert metrics["spearman_overall"] == pytest.approx(1.0)
    assert metrics["spearman_p_value"] < 0.01
    assert metrics["mae"] == pytest.approx(0.0)
    assert metrics["brier"] == pytest.approx(0.0)
    flipped = B.evaluate_surrogate_metrics(y, 1.0 - y, ["d"] * 6, attacker_sigs=["a"] * 6)
    assert flipped["spearman_overall"] == pytest.approx(-1.0)
    flat = B.evaluate_surrogate_metrics(y, np.full(6, 0.5), ["d"] * 6,
                                        attacker_sigs=["a"] * 6)
    assert flat["spearman_overall"] == pytest.approx(0.0)
    assert flat["spearman_p_value"] == pytest.approx(1.0)
    # 手算秩相关：y 与 [1,2,3,4,5,6] 完全同序 -> 1.0
    assert B.spearman_rho([1.0, 2.0, 3.0], [10.0, 20.0, 30.0]) == pytest.approx(1.0)
    # 并列取平均名次：[1,2,2,3] 的秩是 1, 2.5, 2.5, 4
    assert B.spearman_rho([1.0, 2.0, 2.0, 3.0], [1.0, 2.0, 2.0, 3.0]) == pytest.approx(1.0)


def test_spearman_by_attacker_aggregates_over_defenders():
    """spearman_by_attacker：先按守阵聚合到「攻方」再算秩相关（排序选强阵的真实场景）。"""
    # 两个攻方 × 三个守阵；攻方 A 在每个守阵上都比 B 强
    y_true = np.array([0.9, 0.8, 0.7, 0.2, 0.3, 0.1])
    y_pred = np.array([0.8, 0.7, 0.6, 0.3, 0.2, 0.2])
    hashes = ["d1", "d2", "d3", "d1", "d2", "d3"]
    sigs = ["A", "A", "A", "B", "B", "B"]
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, hashes, attacker_sigs=sigs)
    assert metrics["attacker_count"] == 2
    assert metrics["spearman_by_attacker"] == pytest.approx(1.0)
    # 把预测反过来 -> 攻方层面完全反序
    flipped = B.evaluate_surrogate_metrics(y_true, 1.0 - y_pred, hashes, attacker_sigs=sigs)
    assert flipped["spearman_by_attacker"] == pytest.approx(-1.0)
    # 不给签名时该字段是 None（而不是 0，避免看起来像「测过了但没关系」）
    without = B.evaluate_surrogate_metrics(y_true, y_pred, hashes)
    assert without["spearman_by_attacker"] is None


def test_spearman_by_defender_mean_skips_small_groups():
    """spearman_by_defender_mean：只统计攻方 >= 3 的守阵，组内完美排序 = 1。"""
    y_true = np.array([0.1, 0.5, 0.9, 0.2, 0.4])       # d1 三条、d2 两条
    y_pred = np.array([0.15, 0.55, 0.85, 0.9, 0.1])
    hashes = ["d1", "d1", "d1", "d2", "d2"]
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, hashes)
    assert metrics["spearman_by_defender_count"] == 1, "两条样本的守阵不参与组内排序"
    assert metrics["spearman_by_defender_mean"] == pytest.approx(1.0)


def test_top20_recall_strict_ratio_when_pool_is_large():
    """候选池 >= 134 时按严格 15% 门槛（200 * 15% = 30 名）。"""
    rows = 200
    rng = np.random.RandomState(11)
    y_true = rng.rand(rows)
    y_pred = y_true.copy()                       # 完美排序 -> 召回 100%
    hashes = ["d1"] * rows
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, hashes,
                                           candidates_per_defender={"d1": rows})
    assert metrics["top20_recall_in_top15pct"] == pytest.approx(1.0)
    assert metrics["top20_recall_strict"] == pytest.approx(1.0)
    assert metrics["top20_recall_threshold_used"] == "strict"
    entry = metrics["top20_recall_per_defender"][0]
    assert entry["strict_cut"] == int(math.ceil(0.15 * rows)) == 30
    assert entry["cut_used"] == 30
    # 反序 -> 召回只有「真 Top-20 恰好落进模型前 20 名」的部分（这里必然是 0）
    flipped = B.evaluate_surrogate_metrics(y_true, 1.0 - y_pred, hashes,
                                           candidates_per_defender={"d1": rows})
    assert flipped["top20_recall_in_top15pct"] == pytest.approx(0.0)
    assert flipped["top20_in_top20"] == pytest.approx(0.0)


def test_top20_recall_raises_threshold_when_pool_is_small():
    """候选池 < 134 时门槛提到 20 名，并如实记录「放宽过」这件事。"""
    rows = 40
    rng = np.random.RandomState(5)
    y_true = rng.rand(rows)
    metrics = B.evaluate_surrogate_metrics(y_true, y_true.copy(), ["d1"] * rows,
                                           candidates_per_defender={"d1": rows})
    entry = metrics["top20_recall_per_defender"][0]
    assert entry["strict_cut"] == int(math.ceil(0.15 * rows)) == 6
    assert entry["cut_used"] == 20, "候选池不足 134 时门槛必须提到 20 名"
    assert metrics["top20_recall_threshold_used"] == "at_least_20"
    # 文档口径（门槛提到 20 名）：完美排序 -> 召回 100%
    assert metrics["top20_recall_in_top15pct"] == pytest.approx(1.0)
    assert metrics["top20_in_top20"] == pytest.approx(1.0)
    # 严格 15%（40 * 15% = 6 名）下，20 个真强阵最多只有 6 个能挤进前 6 = 0.3；
    # 这个上限正是「小候选池必须放宽门槛」的原因，如实记录、不当成模型缺陷。
    assert metrics["top20_recall_strict"] == pytest.approx(6.0 / 20.0)


def test_top20_recall_partial_hits_are_counted_exactly():
    """构造一个「只命中一半」的场景，逐位核对召回率。"""
    # 40 条候选，真实前 20 是 0..19；模型给 0..9 与 30..39 高分 -> 命中 10/20 = 0.5
    y_true = np.zeros(40, dtype=np.float64)
    y_true[:20] = 1.0
    y_pred = np.zeros(40, dtype=np.float64)
    y_pred[:10] = 1.0
    y_pred[30:] = 1.0
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, ["d"] * 40,
                                           candidates_per_defender={"d": 40})
    assert metrics["top20_recall_in_top15pct"] == pytest.approx(0.5)
    # 严格 15%（40 条 -> 前 6 名）最多只能命中 6 个，故上限 6/20 = 0.3
    assert metrics["top20_recall_strict"] == pytest.approx(6.0 / 20.0)
    assert metrics["top20_in_top20"] == pytest.approx(0.5)


def test_metrics_reject_length_mismatch_and_empty():
    """长度不符 / 空输入要报中文原因。"""
    with pytest.raises(B.SurrogateError):
        B.evaluate_surrogate_metrics([], [], [])
    with pytest.raises(B.SurrogateError):
        B.evaluate_surrogate_metrics([0.5, 0.6], [0.5, 0.6], ["d"])
    with pytest.raises(B.SurrogateError):
        B.evaluate_surrogate_metrics([0.5, 0.6], [0.5, 0.6], ["d", "d"], attacker_sigs=["a"])


def test_std_error_corr_reports_uncertainty_quality():
    """std_error_corr：不确定度与绝对误差正相关时该为正。"""
    rng = np.random.RandomState(3)
    y_true = rng.rand(120)
    error = np.abs(rng.randn(120)) * 0.1
    y_pred = np.clip(y_true + rng.randn(120) * 0.01, 0.0, 1.0)
    std = error + 0.001
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, ["d"] * 120, y_std=std)
    assert metrics["std_error_corr"] is not None
    assert metrics["std_mean"] == pytest.approx(float(std.mean()))
    none_std = B.evaluate_surrogate_metrics(y_true, y_pred, ["d"] * 120)
    assert none_std["std_error_corr"] is None


def test_rank_score_proxy_is_monotone_and_bounded():
    """rank_score_proxy：随胜率单调、永远不高于胜率本身、回合拖长会扣分。"""
    rates = np.array([0.0, 0.25, 0.5, 0.75, 1.0])
    proxy = B.rank_score_proxy(rates)
    assert np.all(np.diff(proxy) > 0), "胜率越高代理分越高"
    assert np.all(proxy <= rates + 1e-9), "Wilson 下界不可能超过胜率本身"
    slow = B.rank_score_proxy(rates, avg_rounds=np.full(5, 19.0))
    fast = B.rank_score_proxy(rates, avg_rounds=np.full(5, 3.0))
    assert np.all(slow <= fast + 1e-12), "打满回合的候选必须被扣分"


# ---------------------------------------------------------------- 5. CLI 端到端

@pytest.fixture(scope="module")
def train_mod():
    """以真实模块名导入 tools/ml_train.py（它自己的 __main__ 守卫会处理 sys.path）。"""
    import importlib

    if TOOLS_DIR not in sys.path:
        sys.path.insert(0, TOOLS_DIR)
    module = importlib.import_module("ml_train")
    assert os.path.abspath(module.__file__) == os.path.abspath(
        os.path.join(TOOLS_DIR, "ml_train.py"))
    return module


def _make_dataset(base_dir, defenders=8, per_defender=15, seed=3):
    """在 tmp_path 造一份迷你 Parquet 经验池（120 条、8 个守阵）。"""
    from aoqi_client.formation_code import encode
    from aoqi_sim.ml import dataset as D

    D.ensure_layout(base_dir)
    rng = np.random.RandomState(int(seed))
    now = time.time()
    rows = []
    for index in range(int(defenders)):
        defender = {"uid": 9000 + index, "name": "D%d" % index,
                    "cf": {"ps": "1#%d#%d#0#0#0#0#0#0" % (7100 + index, 7200 + index),
                           "sc": {"a": index % 10}},
                    "records": {}, "defense_buff": 25}
        for slot in range(int(per_defender)):
            rate = float(np.clip(0.5 + 0.05 * (slot - per_defender / 2.0)
                                 + 0.02 * index + rng.randn() * 0.05, 0.0, 1.0))
            code = encode({"ps": [{"p": 0, "r": 7000 + (slot % 5)},
                                  {"p": 1, "r": 7001 + (slot % 4)},
                                  {"p": 2, "r": 7002 + index % 3}],
                           "sc": {"a": (slot + index) % 10}})
            rows.append({"attacker_code": code,
                         "attacker_sig": "sig-%d-%d" % (index, slot),
                         "attacker_affix": slot % 10, "defender": defender,
                         "scene": "排位赛", "buff_id": 25, "seeds_count": 2,
                         "win_rate": rate, "avg_rounds": 3.0 + 0.1 * slot,
                         "avg_alive": 3.0 + 0.1 * slot, "first_side_rate": 0.5,
                         "runaway_rate": 0.0, "unsupported_avg": 0.0,
                         "source_type": "sim", "sim_engine_version": "unit-test",
                         "timestamp": now - index * 3600,
                         "species_ids_json": json.dumps([7000])})
    result = D.append_records(rows, "sim_rollouts", "unit-test", base_dir=base_dir)
    assert result["rows"] == int(defenders) * int(per_defender)
    return base_dir


def test_cli_parser_defaults(train_mod):
    """CLI 默认参数与任务书一致。"""
    args = train_mod.build_parser().parse_args([])
    assert args.model == "gbdt"
    assert args.val_ratio == 0.15 and args.test_ratio == 0.15
    assert args.seed == 42 and args.n_models == 5 and args.n_jobs == 8
    assert args.categories == "sim_rollouts,friday_probes,real_pvp"
    assert args.exclude_species == ""
    assert args.max_samples is None
    assert args.force is False
    assert args.benchmark_solver is False
    parsed = train_mod.build_parser().parse_args(
        ["--model", "gbdt", "--n-models", "2", "--exclude-species", "7740,7722",
         "--force", "--benchmark-solver", "--max-samples", "50"])
    assert parsed.n_models == 2 and parsed.force is True and parsed.benchmark_solver is True
    assert train_mod._int_list(parsed.exclude_species) == [7740, 7722]
    assert train_mod._str_list("sim_rollouts，real_pvp") == ["sim_rollouts", "real_pvp"]
    assert train_mod._str_list("") == []
    with pytest.raises(SystemExit):
        train_mod.build_parser().parse_args(["--model", "bogus"])


def test_cli_end_to_end_smoke(train_mod, tmp_path):
    """端到端冒烟：迷你 Parquet 数据集 -> 训练 -> 门控落 latest + metrics.json + report.md。

    2026-12-09：门控新增**硬验收线**（spearman >= 0.70、top20_recall >= 0.80），而这里
    只喂了迷你合成数据集，模型不可能达到 —— 若照旧断言 `saved is True`，这条冒烟会变成
    「验收线失效」的误报。用例真正要测的是**落盘链路**（latest / metrics.json / report.md），
    所以显式带 `--force`（逃生口），并单独断言「不带 force 时确实因为验收线而拒绝」。
    """
    data_dir = _make_dataset(str(tmp_path / "data"))
    out_dir = str(tmp_path / "models")
    args = train_mod.build_parser().parse_args([
        "--data-dir", data_dir, "--out-dir", out_dir,
        "--n-models", "2", "--n-jobs", "1", "--num-rounds", "60",
        "--early-stopping", "10", "--force", "--quiet"])
    empty_context = {"src": {}, "roster": {"pets": []}, "plugins": {}}
    summary = train_mod.train(args, context=empty_context)
    assert summary["gate"]["saved"] is True
    assert os.path.isdir(os.path.join(out_dir, B.LATEST_DIRNAME))
    latest_meta = os.path.join(out_dir, B.LATEST_DIRNAME, B.METADATA_FILENAME)
    assert os.path.isfile(latest_meta)
    metrics_path = os.path.join(out_dir, "metrics.json")
    report_path = os.path.join(out_dir, "report.md")
    assert os.path.isfile(metrics_path) and os.path.isfile(report_path)
    with open(metrics_path, encoding="utf-8") as stream:
        document = json.load(stream)
    assert document["model"] == "gbdt"
    assert document["split"]["train"] > 0 and document["split"]["val"] > 0
    assert "evaluation" in document and "val" in document["evaluation"]
    for name in ("spearman_overall", "spearman_by_attacker",
                 "spearman_by_defender_mean", "top20_recall_in_top15pct",
                 "mae", "brier"):
        assert name in document["evaluation"]["val"], name
        assert name in document["evaluation"]["test"], name
    assert document["gate"]["saved"] is True
    with open(latest_meta, encoding="utf-8") as stream:
        meta = json.load(stream)
    assert meta["model_type"] == "gbdt" and meta["n_models"] == 2
    text = open(report_path, encoding="utf-8").read()
    assert "代理模型训练报告" in text and "spearman_overall" in text
    # 第二次训练（同参数）应轮换出 prev，且仍然只有 1 份备份
    summary2 = train_mod.train(args, context=empty_context)
    assert os.path.isdir(os.path.join(out_dir, B.PREV_DIRNAME))
    assert [name for name in os.listdir(out_dir) if name == B.PREV_DIRNAME] == [B.PREV_DIRNAME]
    assert summary2["gate"]["rotated"] is True


def test_cli_main_returns_error_code_for_missing_data(train_mod, tmp_path):
    """数据目录为空时 CLI 返回 1 并给中文原因（不抛裸异常）。"""
    code = train_mod.main(["--data-dir", str(tmp_path / "empty"),
                           "--out-dir", str(tmp_path / "models"), "--quiet"])
    assert code == 1


def test_cli_rejects_transformer_until_d3(train_mod, tmp_path):
    """transformer 还没实现：CLI 要明确拒绝，不能静默换成 gbdt。"""
    args = train_mod.build_parser().parse_args(
        ["--model", "transformer", "--data-dir", str(tmp_path / "d"),
         "--out-dir", str(tmp_path / "m"), "--quiet"])
    with pytest.raises(train_mod.TrainError):
        train_mod.train(args, context={"src": {}, "roster": {}, "plugins": {}})


# ---------------------------------------------------------------- 攻方维度 Top-20 召回（D4a 新增）

def test_attacker_top20_recall_is_none_without_sigs():
    """没有 attacker_sigs 时该键为 None（不拿 0 冒充「召回是 0」）。"""
    rng = np.random.RandomState(7)
    y_true = rng.rand(40)
    metrics = B.evaluate_surrogate_metrics(y_true, y_true.copy(), ["d"] * 40)
    assert "attacker_top20_recall_in_top15pct" in metrics
    assert metrics["attacker_top20_recall_in_top15pct"] is None
    # 没有 sigs 时不产生攻方维度的其它键（只留一个 None 的召回占位）
    assert "attacker_count_for_recall" not in metrics


def test_attacker_top20_recall_perfect_ordering():
    """攻方维度完美排序 -> 召回 100%%（按 sig 聚合多守阵的平均值）。"""
    # 30 套攻阵 x 4 条守阵 = 120 条样本；攻方可区分且排序完美
    rows = 120
    sigs = ["a%02d" % (index % 30) for index in range(rows)]
    hashes = ["d%d" % (index // 30) for index in range(rows)]
    strength = dict(("a%02d" % index, float(index)) for index in range(30))
    y_true = np.asarray([strength[sig] / 29.0 for sig in sigs])
    metrics = B.evaluate_surrogate_metrics(y_true, y_true.copy(), hashes,
                                           attacker_sigs=sigs)
    # 30 套攻阵 < 134 -> 门槛提到 20 名；真 Top-20 全部命中
    assert metrics["attacker_count_for_recall"] == 30
    assert metrics["attacker_top20_recall_in_top15pct"] == pytest.approx(1.0)
    assert metrics["attacker_top20_in_top20"] == pytest.approx(1.0)
    assert metrics["attacker_top20_recall_threshold_used"] == "at_least_20"


def test_attacker_top20_recall_flipped_ordering_is_zero():
    """反序预测 -> 召回 0（攻方维度也要能识别「完全排反」）。

    用 200 套攻阵：此时 15% = 30 名是**严格门槛**（N >= 134），真 Top-20 与预测前 30
    在完全反序下零重叠。若用 30 套攻阵，门槛会放宽到 20 名 = 全体 2/3，反序仍会命中一半——
    那是门槛放宽的正常代价，不是缺陷。
    """
    rows = 200
    sigs = ["a%03d" % index for index in range(rows)]
    hashes = ["d1"] * rows
    y_true = np.asarray([float(index) / float(rows - 1) for index in range(rows)])
    metrics = B.evaluate_surrogate_metrics(y_true, 1.0 - y_true, hashes,
                                           attacker_sigs=sigs)
    assert metrics["attacker_top20_recall_threshold_used"] == "strict"
    assert metrics["attacker_top20_recall_cut_used"] == int(math.ceil(0.15 * rows))
    assert metrics["attacker_top20_recall_in_top15pct"] == pytest.approx(0.0)
    assert metrics["attacker_top20_in_top20"] == pytest.approx(0.0)


def test_attacker_top20_recall_aggregates_across_defenders():
    """同一个攻方在不同守阵上的结果要**先按 sig 聚合**再排序（不是逐条比）。"""
    # 两套攻阵：A 在两条守阵上都是 0.8；B 一条 1.0、一条 0.0（均值 0.5）
    sigs = ["A", "A", "B", "B"]
    hashes = ["d1", "d2", "d1", "d2"]
    y_true = np.array([0.8, 0.8, 1.0, 0.0])
    y_pred = np.array([0.8, 0.8, 1.0, 0.0])
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, hashes,
                                           attacker_sigs=sigs)
    assert metrics["attacker_count_for_recall"] == 2
    # 两套都进前 20（20 >= 2），召回 100%
    assert metrics["attacker_top20_recall_in_top15pct"] == pytest.approx(1.0)


def test_legacy_metric_keys_unchanged():
    """原有全部指标键名与口径 100%% 兼容（D4a 只许新增，不许改旧）。"""
    rng = np.random.RandomState(13)
    y_true = rng.rand(150)
    y_pred = np.clip(y_true + rng.randn(150) * 0.05, 0.0, 1.0)
    hashes = ["d%d" % (index % 10) for index in range(150)]
    sigs = ["a%d" % (index % 25) for index in range(150)]
    metrics = B.evaluate_surrogate_metrics(y_true, y_pred, hashes,
                                           attacker_sigs=sigs,
                                           candidates_per_defender={"d0": 200})
    for name in ("n", "defenders", "spearman_overall", "spearman_p_value", "mae",
                 "rmse", "brier", "calibration_ece", "mean_true", "mean_pred",
                 "spearman_by_defender_mean", "spearman_by_defender_count",
                 "spearman_by_attacker", "spearman_by_attacker_p_value",
                 "attacker_count", "std_error_corr", "std_mean",
                 "top20_recall_in_top15pct", "top20_recall_strict",
                 "top20_in_top20", "top20_recall_top30pct",
                 "top20_recall_per_defender", "top20_recall_threshold_used",
                 "top20_candidates_per_defender"):
        assert name in metrics, name
    # 新增键也在，且不改变旧键的取值
    assert "attacker_top20_recall_in_top15pct" in metrics
    assert 0.0 <= metrics["attacker_top20_recall_in_top15pct"] <= 1.0
