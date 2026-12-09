# -*- coding: utf-8 -*-
"""阶段一：LightGBM 表格代理基线（周五深度学习阵容发现 · D2a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md
§4 阶段一、§5.2、§7.1、§7.2（D2 验收指标）
接口盘点：tmp/plan2_survey.md（求解器 / 特征 / 数据集的字段名以那份现场核实结果为准）

三条硬口径（改这里之前先回读设计文档与盘点文档）
------------------------------------------------
1. **预测器协议只有一条**：BaseSurrogatePredictor.predict_matchups(matchups, bank=None)
   -> SurrogatePrediction。D2 的 GBDTSurrogate 与 D3 的 Set-Transformer 都实现它，
   下游（aoqi_sim.ml.surrogate_scorer）只认这条协议，不认具体模型类。
2. **不确定度是 Deep Ensemble 的成员间标准差**（ddof=0），不是拍脑袋常数：
   HybridScorer 的 UCB（rank_score + beta * uncertainty）全靠它把「没见过的阵」送去真跑。
3. **序列化不碰 pickle**：LightGBM 原生 .txt（booster.save_model）+ metadata.json，
   避免模型文件与任意 Python 版本绑定。latest 与至多一份 prev 回滚备份由
   save_with_gate 维护（验证集退步时拒绝覆盖，符合设计文档 §6 / §7.1）。

主目标与辅助目标
----------------
* 主目标 win_rate：LightGBM objective="cross_entropy"（**原生支持 0–1 软标签**，
  就是聚合样本的胜率本身，不把它硬二值化），n_models 个不同随机种子的成员做 Deep Ensemble；
* 辅助目标 avg_rounds / avg_alive / first_side_rate：轻量 L2 回归，用来拼出接近
  Plan 1 rank_score 的代理（rank_score_proxy）。

已知取舍
--------
* avg_alive 的**量纲依赖队伍人数**（3 人队 × 1.3 远大于 6 人队 × 0.7，但前者更强）。
  本模块不做跨样本归一（那要逐条统计攻方人数，D2a 不引入这个额外链路），
  归一化留给 surrogate_scorer 侧按 team_size 处理。
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .features import D_TABULAR, MatchupFeatures, SpeciesFeatureBank, feature_names

_LOG = logging.getLogger(__name__)

#: 模型类型标识（写进 metadata.json；surrogate_scorer 按它挑加载器）
MODEL_TYPE = "gbdt"

#: 当前模型文件格式版本（结构变化必须同步 +1，旧格式由加载器拒绝并给中文原因）
MODEL_FORMAT_VERSION = 1

#: 元数据文件名
METADATA_FILENAME = "metadata.json"

#: 目录约定（与设计文档 §6 / §7.1 的「只保留 latest 与 1 份回滚备份」一致）
LATEST_DIRNAME = "latest"
PREV_DIRNAME = "prev"

#: 主目标 / 辅助目标的固定顺序（metadata 与报告都按它写，不允许运行时漂移）
PRIMARY_TARGET = "win_rate"
AUX_TARGETS = ("avg_rounds", "avg_alive", "first_side_rate")

#: 每个目标一个文件前缀（成员号后缀 -00 / -01 …）
_TARGET_FILES = {
    "win_rate": "win_rate",
    "avg_rounds": "avg_rounds",
    "avg_alive": "avg_alive",
    "first_side_rate": "first_side_rate",
}

#: 训练超参默认值（D2 基线；n_jobs 默认 8 而不是吃满 32 线程——训练常与采集/求解并发）
DEFAULT_N_MODELS = 5
DEFAULT_N_JOBS = 8
DEFAULT_NUM_ROUNDS = 600
DEFAULT_EARLY_STOPPING = 40
DEFAULT_LEARNING_RATE = 0.05

#: 主目标的默认参数（cross_entropy 原生吃 [0, 1] 软标签，不需要硬二值化）
PRIMARY_PARAMS = {
    "objective": "cross_entropy",
    "metric": "cross_entropy",
    "learning_rate": DEFAULT_LEARNING_RATE,
    "num_leaves": 31,
    "min_data_in_leaf": 20,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "feature_fraction": 0.8,
    "lambda_l2": 1.0,
}

#: 辅助目标的默认参数（轻量回归：叶子更少、轮数更短）
AUX_PARAMS = {
    "objective": "regression",
    "metric": "l2",
    "learning_rate": DEFAULT_LEARNING_RATE,
    "num_leaves": 15,
    "min_data_in_leaf": 20,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "feature_fraction": 0.8,
    "lambda_l2": 1.0,
}

#: 辅助目标的训练轮数上限（比主目标短：它只服务于 rank_score 代理）
AUX_NUM_ROUNDS = 300

#: 验证集退化门控：新模型主指标比旧模型低超过这个绝对量就拒绝覆盖（--force 可跳过）
DEFAULT_GATE_TOLERANCE = 0.005

#: avg_rounds 的归一化参考（与 Plan 1 DEFAULT_MAX_ROUNDS_REF = 20.0 同源）
MAX_ROUNDS_REF = 20.0

#: 训练日志里最多记多少条成员明细（避免 metadata 无限膨胀）
_MAX_MEMBER_LOGS = 16

#: Top-20 召回里「15% 恰好装得下 20 名」的候选数下限（ceil(20 / 0.15) = 134）
TOP20_RATIO = 0.15
TOP20_SIZE = 20


class SurrogateError(RuntimeError):
    """代理模型读写/训练失败（中文原因，可直接展示）。"""


# ---------------------------------------------------------------- 预测协议

@dataclass
class SurrogatePrediction:
    """一次批量预测的全部输出（D2 与 D3 共用）。

    所有数组都与入参 matchups **等长**且按同一顺序排列：

    * win_rate_mean：预测胜率，已在 [0, 1] 内裁剪；
    * win_rate_std：Deep Ensemble 成员间标准差（ddof=0），恒 >= 0，即 UCB 里的 sigma；
    * avg_rounds / avg_alive / first_side_rate：可选的辅助目标预测（没训练就整份 None，
      绝不拿 0 或常数冒充）；
    * rank_score_proxy：按 Plan 1 口径拼出的排序代理分（见 rank_score_proxy 函数）。
    """

    win_rate_mean: np.ndarray
    win_rate_std: np.ndarray
    avg_rounds: Optional[np.ndarray] = None
    avg_alive: Optional[np.ndarray] = None
    first_side_rate: Optional[np.ndarray] = None
    rank_score_proxy: Optional[np.ndarray] = None

    def __len__(self):
        return int(np.asarray(self.win_rate_mean).shape[0])

    def as_dict(self):
        """轻量视图（日志与断言用；不复制数组本体）。"""
        rate = np.asarray(self.win_rate_mean)
        sigma = np.asarray(self.win_rate_std)
        return {"n": len(self),
                "win_rate_min": (float(rate.min()) if rate.shape[0] else None),
                "win_rate_max": (float(rate.max()) if rate.shape[0] else None),
                "sigma_mean": (float(sigma.mean()) if sigma.shape[0] else None),
                "aux": [name for name in AUX_TARGETS if getattr(self, name) is not None]}


class BaseSurrogatePredictor(object):
    """代理预测器协议（D2 GBDTSurrogate 与 D3 Set-Transformer 都实现它）。

    唯一必须实现的方法：

        predict_matchups(matchups, bank=None) -> SurrogatePrediction

    matchups 是 Sequence[MatchupFeatures]（aoqi_sim.ml.features 的双边对阵张量）。
    bank 是可选的 SpeciesFeatureBank：D2 的表格特征要用它算属性克制统计，
    留成参数是为了让 D3 这类直接吃张量的实现可以忽略它。
    """

    #: 模型类型标识（"gbdt" / "transformer"）；加载器按它挑实现
    model_type = "base"

    def predict_matchups(self, matchups, bank=None):          # pragma: no cover - 协议无实现
        raise NotImplementedError("代理预测器必须实现 predict_matchups")

    # ---- 表格捷径（D2 特有；D3 会覆盖成「先转张量再走同一条路」）----

    def predict_tabular(self, matrix):                        # pragma: no cover - 协议无实现
        """直接吃表格特征矩阵 (N, D_TABULAR) -> (mu, sigma, aux)。"""
        raise NotImplementedError("该预测器不支持表格特征直读")

    def tabular_matrix(self, matchups, bank=None):
        """对阵张量 -> 表格特征矩阵（子类可覆盖以复用缓存）。"""
        from .features import extract_tabular_batch

        return extract_tabular_batch(list(matchups or ()), bank=bank)


# ---------------------------------------------------------------- 统计小工具

def _as_float_array(values, dtype=np.float32):
    """任意序列 -> 一维 float 数组（None 给空数组，非数值按 NaN 便于统一判缺）。"""
    if values is None:
        return np.zeros(0, dtype=dtype)
    if isinstance(values, np.ndarray):
        return np.asarray(values, dtype=dtype).reshape(-1)
    return np.asarray(list(values), dtype=dtype).reshape(-1)


def _rankdata(values):
    """平均秩（与 scipy.stats.rankdata 默认 average 口径一致；并列取平均名次）。"""
    values = np.asarray(values, dtype=np.float64)
    n = int(values.shape[0])
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(n, dtype=np.float64)
    sorted_values = values[order]
    index = 0
    while index < n:
        stop = index
        while stop + 1 < n and sorted_values[stop + 1] == sorted_values[index]:
            stop += 1
        average = 0.5 * (float(index) + float(stop)) + 1.0
        ranks[order[index:stop + 1]] = average
        index = stop + 1
    return ranks


def _pearson(x, y):
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if x.shape[0] < 2:
        return 0.0
    x_centered = x - x.mean()
    y_centered = y - y.mean()
    denominator = float(np.sqrt(float((x_centered ** 2).sum()) * float((y_centered ** 2).sum())))
    if denominator <= 0.0:
        return 0.0
    return float((x_centered * y_centered).sum() / denominator)


def spearman_rho(x, y):
    """Spearman 秩相关 rho；样本不足 2 条或任一侧是常数时返回 0.0（不抛异常）。"""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if x.shape[0] != y.shape[0] or x.shape[0] < 2:
        return 0.0
    return _pearson(_rankdata(x), _rankdata(y))


def _betacf(a, b, x, max_iter=300, eps=3.0e-12):
    """不完全 Beta 函数的连分式（Lentz 算法）。"""
    tiny = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, int(max_iter) + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betai(a, b, x):
    """正则化不完全 Beta 函数 I_x(a, b)（纯 Python，不依赖 scipy）。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                 + a * math.log(x) + b * math.log(1.0 - x))
    front = math.exp(log_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def spearman_test(x, y):
    """Spearman 秩相关的**双侧** p 值（Student t 近似，df = n − 2）。

    样本 < 3 条、或 rho 无定义时返回 1.0——不显著就是「没有证据」，
    绝不伪造一个好看的小 p 值。
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    n = int(min(x.shape[0], y.shape[0]))
    if n < 3:
        return 1.0
    rho = spearman_rho(x, y)
    if not math.isfinite(rho):
        return 1.0
    if abs(rho) >= 1.0:
        return 0.0
    df = float(n - 2)
    t_value = rho * math.sqrt(df / max(1.0e-12, 1.0 - rho * rho))
    p_value = _betai(0.5 * df, 0.5, df / (df + t_value * t_value))
    if not math.isfinite(p_value):
        return 1.0
    return float(min(1.0, max(0.0, p_value)))


def _calibration_ece(y_true, y_pred, bins=10):
    """期望校准误差 ECE（等宽分箱，每箱按样本占比加权平均 |预测 − 真值|）。"""
    y_true = np.asarray(y_true, dtype=np.float64)
    y_pred = np.asarray(y_pred, dtype=np.float64)
    if y_true.shape[0] == 0:
        return 0.0
    edges = np.linspace(0.0, 1.0, int(bins) + 1)
    # 左边界分箱：pred == 1.0 必须落进最后一箱（不能越界）
    index = np.clip(np.searchsorted(edges, y_pred, side="right") - 1, 0, int(bins) - 1)
    total = float(y_true.shape[0])
    error = 0.0
    for slot in range(int(bins)):
        mask = index == slot
        count = int(mask.sum())
        if not count:
            continue
        gap = abs(float(y_pred[mask].mean()) - float(y_true[mask].mean()))
        error += (float(count) / total) * gap
    return float(error)


def _top_indices(values, k, descending=True):
    """Top-K 下标（稳定：同值按原顺序）。"""
    values = np.asarray(values, dtype=np.float64)
    n = int(values.shape[0])
    if k <= 0 or n == 0:
        return np.zeros(0, dtype=np.int64)
    order = np.argsort(-values if descending else values, kind="mergesort")
    return order[:min(int(k), n)].astype(np.int64)


def _candidate_count_of(defender_hashes, candidates_per_defender=None):
    """守阵 -> 候选总数（外部没给时退回「样本里该守阵的条数」）。"""
    counts: Dict[str, int] = {}
    for key in defender_hashes:
        counts[key] = counts.get(key, 0) + 1
    if not candidates_per_defender:
        return counts
    for key, value in dict(candidates_per_defender).items():
        try:
            counts[str(key)] = max(1, int(value))
        except (TypeError, ValueError):
            continue
    return counts


def _top20_recall_by_attacker(y_true, y_pred, attacker_sigs, top_k=TOP20_SIZE,
                              ratio=TOP20_RATIO):
    """**攻方维度**的 Top-20 强阵召回（2026-12-09 D4a 新增）。

    为什么必须单列：`_top20_recall` 是按**守阵**分桶的——它回答「同一条守阵里，模型能不能
    把能赢它的强攻阵挑出来」。但周五发现流程真正问的是另一个问题：**「在几百套候选攻阵里，
    模型能不能把整体最强的 Top-20 套排到前 15%」**。同一套攻阵会打在多个守阵上，
    按守阵分桶会把它的多场结果拆进不同桶，攻方维度的召回因此被稀释/错估。

    口径（与设计文档 §7.2 的「真强阵被模型排进前 15%」同义，只是把「阵」定义为攻阵）：
    1. 先按 `attacker_sig` 聚合：真实胜率 = 该攻阵在所有守阵上的**平均**真值，
       预测胜率 = 同组**平均**预测值（多守阵的加权就在这一步自然完成）；
    2. 攻阵总数 N = 不同 sig 的数量；真实 Top-`top_k`（20）与预测前 `ceil(ratio*N)`（15%）；
    3. 召回 = |真实 Top-20 ∩ 预测前 15%| / 真实 Top-20 的条数；
    4. N < ceil(20/0.15)=134 时 15% 装不下 Top-20 自己，门槛提到 `max(20, ceil(0.15N))`
       （与 `_top20_recall` 完全同一条兜底规则），并把实际用的门槛记进返回值。
    """
    groups = {}
    order = []
    for index, key in enumerate(attacker_sigs):
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(index)
    if not order:
        return {"attacker_top20_recall_in_top15pct": 0.0,
                "attacker_top20_recall_strict": 0.0,
                "attacker_top20_in_top20": 0.0,
                "attacker_top20_recall_cut_used": 0,
                "attacker_top20_recall_threshold_used": "strict",
                "attacker_count_for_recall": 0}
    true_means = np.asarray([float(np.mean(y_true[groups[key]])) for key in order],
                            dtype=np.float64)
    pred_means = np.asarray([float(np.mean(y_pred[groups[key]])) for key in order],
                            dtype=np.float64)
    total = int(len(order))
    width = int(math.ceil(float(TOP20_SIZE) / float(ratio)))
    effective_top = int(min(int(top_k), total))
    strict_cut = max(1, int(math.ceil(float(ratio) * total)))
    cut_used = strict_cut if total >= width else max(int(top_k), strict_cut)
    cut_used = int(min(cut_used, total))
    true_top = set(int(item) for item in _top_indices(true_means, effective_top))
    pred_strict = set(int(item) for item in _top_indices(pred_means, strict_cut))
    pred_used = set(int(item) for item in _top_indices(pred_means, cut_used))
    pred_top20 = set(int(item) for item in _top_indices(pred_means, int(top_k)))
    lowered = cut_used != strict_cut
    return {
        "attacker_top20_recall_in_top15pct": (float(len(true_top & pred_used))
                                              / float(effective_top)),
        "attacker_top20_recall_strict": (float(len(true_top & pred_strict))
                                        / float(effective_top)),
        "attacker_top20_in_top20": (float(len(true_top & pred_top20))
                                    / float(effective_top)),
        "attacker_top20_recall_cut_used": int(cut_used),
        "attacker_top20_recall_threshold_used": "at_least_20" if lowered else "strict",
        "attacker_count_for_recall": int(total),
    }


def _top20_recall(y_true, y_pred, defender_hashes, candidates_per_defender=None,
                  top_k=TOP20_SIZE, ratio=TOP20_RATIO):
    """Top-20 强阵召回率（严格 / 文档口径 / 前 20 名 / 前 30% 四套，全部记录不隐藏边界）。

    文档口径（设计文档 §7.2）：真实 Top-20 强阵被模型排进**前 15%** 的比例。
    候选总数 N < ceil(20 / 0.15) = 134 时，15% 装不下 Top-20 自己，门槛提到 20 名
    （max(20, ceil(0.15 * N))），同时把严格 ceil(0.15 * N) 与 top20_in_top20 一并记下。
    """
    counts = _candidate_count_of(defender_hashes, candidates_per_defender)
    width = int(math.ceil(float(TOP20_SIZE) / float(ratio)))
    buckets: Dict[str, List[int]] = {}
    for index, key in enumerate(defender_hashes):
        buckets.setdefault(key, []).append(index)
    per_defender = []
    for key, size in counts.items():
        indices = buckets.get(key) or []
        if not indices:
            continue
        true_values = y_true[indices]
        pred_values = y_pred[indices]
        effective_top = int(min(int(top_k), len(indices)))
        if effective_top <= 0:
            continue
        strict_cut = max(1, int(math.ceil(float(ratio) * int(size))))
        cut_used = strict_cut if int(size) >= width else max(int(top_k), strict_cut)
        true_top = set(int(item) for item in _top_indices(true_values, effective_top))
        pred_strict = set(int(item) for item in _top_indices(pred_values, strict_cut))
        pred_used = set(int(item) for item in _top_indices(pred_values, cut_used))
        pred_top20 = set(int(item) for item in _top_indices(pred_values, int(top_k)))
        wide_cut = max(1, int(math.ceil(0.30 * int(size))))
        pred_wide = set(int(item) for item in _top_indices(pred_values, wide_cut))
        per_defender.append({
            "defender_hash": key,
            "n": len(indices),
            "candidates": int(size),
            "top_k": effective_top,
            "strict_cut": int(strict_cut),
            "cut_used": int(cut_used),
            "recall_doc": float(len(true_top & pred_used)) / effective_top,
            "recall_strict": float(len(true_top & pred_strict)) / effective_top,
            "recall_top20": float(len(true_top & pred_top20)) / effective_top,
            "recall_top30pct": float(len(true_top & pred_wide)) / effective_top,
        })
    if not per_defender:
        return {"top20_recall_in_top15pct": 0.0, "top20_recall_strict": 0.0,
                "top20_in_top20": 0.0, "top20_recall_top30pct": 0.0,
                "top20_recall_per_defender": [], "top20_recall_threshold_used": "strict",
                "top20_candidates_per_defender": {}}
    lowered = any(item["cut_used"] != item["strict_cut"] for item in per_defender)
    return {
        "top20_recall_in_top15pct": float(np.mean([item["recall_doc"] for item in per_defender])),
        "top20_recall_strict": float(np.mean([item["recall_strict"] for item in per_defender])),
        "top20_in_top20": float(np.mean([item["recall_top20"] for item in per_defender])),
        "top20_recall_top30pct": float(np.mean([item["recall_top30pct"] for item in per_defender])),
        "top20_recall_per_defender": per_defender,
        "top20_recall_threshold_used": "at_least_20" if lowered else "strict",
        "top20_candidates_per_defender": dict(counts),
    }


def evaluate_surrogate_metrics(y_true, y_pred, defender_hashes, attacker_sigs=None,
                               y_std=None, candidates_per_defender=None):
    """代理模型硬指标（设计文档 §7.2 D2 的口径，逐项都有中文键名）。

    参数
    ----
    y_true / y_pred：等长的真实胜率与预测胜率（0–1 软标签）。
    defender_hashes：每条样本所属**守阵**的稳定 id（dataset.defender_hash）。
    attacker_sigs：可选，攻方签名；回答「同一守阵内部对不同攻方排序」的真实场景问题。
    y_std：可选，模型不确定度（sigma）；用来算 std_error_corr。
    candidates_per_defender：可选，每个守阵的**候选总数**（真实搜索场景里守阵可打的攻方数量）。
        不给时退回「本样本里该守阵的条数」。只影响 Top-20 召回的门槛，不改预测。

    返回字典（键名固定，报告与单测都直接读）：

    * spearman_overall / spearman_p_value：全样本秩相关与双侧 p 值；
    * spearman_by_attacker：**按守阵聚合到攻方**后的秩相关——「给候选阵排序选强阵」的
      真实场景（同一攻方在不同守阵上的平均真实胜率 vs 平均预测胜率）；
    * spearman_by_defender_mean：每个守阵内部（攻方之间）秩相关的均值，只统计攻方 >= 3 的守阵；
    * top20_recall_in_top15pct：真实 Top-20 强阵被模型排进前 15% 的比例（§7.2 硬指标）；
      候选池不足 134 条时门槛提到 20 名，另有 top20_recall_strict / top20_in_top20 对照；
    * attacker_top20_recall_in_top15pct：**攻方维度**的同一条口径——按 attacker_sig 聚合
      多守阵的平均真值/平均预测，算「真实 Top-20 强攻阵被排进前 15% 攻阵」的比例，
      另带 attacker_top20_recall_strict / attacker_top20_in_top20 / attacker_count_for_recall；
      attacker_sigs 缺失时该键为 None（不拿 0 冒充「召回是 0」）；
    * mae / rmse / brier / calibration_ece / std_error_corr。
    """
    y_true = _as_float_array(y_true)
    y_pred = _as_float_array(y_pred)
    n = int(min(y_true.shape[0], y_pred.shape[0]))
    if n == 0:
        raise SurrogateError("evaluate_surrogate_metrics 需要至少一条样本")
    y_true = y_true[:n].astype(np.float64)
    y_pred = np.clip(y_pred[:n].astype(np.float64), 0.0, 1.0)
    defender_hashes = [str(item) for item in list(defender_hashes or ())[:n]]
    if len(defender_hashes) != n:
        raise SurrogateError("defender_hashes 长度（%d）与样本数（%d）不一致"
                             % (len(defender_hashes), n))
    sigs = None
    if attacker_sigs is not None:
        sigs = [str(item) for item in list(attacker_sigs)[:n]]
        if len(sigs) != n:
            raise SurrogateError("attacker_sigs 长度（%d）与样本数（%d）不一致"
                                 % (len(sigs), n))
    std = None
    if y_std is not None:
        std = np.abs(_as_float_array(y_std)[:n].astype(np.float64))

    metrics = {
        "n": int(n),
        "defenders": int(len(set(defender_hashes))),
        "spearman_overall": spearman_rho(y_true, y_pred),
        "spearman_p_value": spearman_test(y_true, y_pred),
        "mae": float(np.mean(np.abs(y_true - y_pred))),
        "rmse": float(np.sqrt(np.mean((y_true - y_pred) ** 2))),
        "brier": float(np.mean((y_true - y_pred) ** 2)),
        "calibration_ece": _calibration_ece(y_true, y_pred),
        "mean_true": float(np.mean(y_true)),
        "mean_pred": float(np.mean(y_pred)),
    }

    # ---- 守阵内部排序（每个留出守阵里对不同攻方排序）----
    buckets: Dict[str, List[int]] = {}
    for index, key in enumerate(defender_hashes):
        buckets.setdefault(key, []).append(index)
    per_defender = []
    for key, indices in buckets.items():
        if len(indices) < 3:
            continue
        rho = spearman_rho(y_true[indices], y_pred[indices])
        if not math.isfinite(rho):
            continue
        per_defender.append({"defender_hash": key, "n": len(indices),
                             "spearman": float(rho)})
    metrics["spearman_by_defender_mean"] = (
        float(np.mean([item["spearman"] for item in per_defender])) if per_defender else 0.0)
    metrics["spearman_by_defender_count"] = len(per_defender)

    # ---- 攻方聚合（真实场景：按攻阵排强阵）----
    if sigs is not None:
        groups: Dict[str, List[int]] = {}
        for index, key in enumerate(sigs):
            groups.setdefault(key, []).append(index)
        true_means = []
        pred_means = []
        for _key, indices in groups.items():
            true_means.append(float(np.mean(y_true[indices])))
            pred_means.append(float(np.mean(y_pred[indices])))
        metrics["spearman_by_attacker"] = spearman_rho(true_means, pred_means)
        metrics["spearman_by_attacker_p_value"] = spearman_test(true_means, pred_means)
        metrics["attacker_count"] = len(true_means)
    else:
        metrics["spearman_by_attacker"] = None
        metrics["spearman_by_attacker_p_value"] = None
        metrics["attacker_count"] = 0

    # ---- 不确定度与误差的相关性（sigma 到底有没有信息量）----
    if std is not None:
        metrics["std_error_corr"] = spearman_rho(std, np.abs(y_true - y_pred))
        metrics["std_mean"] = float(np.mean(std))
    else:
        metrics["std_error_corr"] = None
        metrics["std_mean"] = None

    # ---- Top-20 召回（§7.2 硬指标）----
    metrics.update(_top20_recall(y_true, y_pred, defender_hashes, candidates_per_defender))
    # ---- 攻方维度 Top-20 召回（2026-12-09 D4a 新增，键名固定、只增不改）----
    # 没有 attacker_sigs 时给 None（不是 0）：拿不到攻方身份就没有这个指标的证据，
    # 用 0 冒充会让报告与门控误以为「召回是 0」。原有全部键名与取值口径 100% 不变。
    metrics["attacker_top20_recall_in_top15pct"] = None
    if sigs is not None:
        metrics.update(_top20_recall_by_attacker(y_true, y_pred, sigs))
    return metrics


def rank_score_proxy(win_rate, avg_rounds=None, worst_alive=None, team_size=6,
                     max_rounds_ref=MAX_ROUNDS_REF):
    """把代理预测拼成接近 Plan 1 rank_score 的排序分（向量化，分量缺失就不扣分）。

    口径对齐 aoqi_sim.recommend_eval（**不重新发明公式**）：

    * 胜率部分沿用 Wilson 下界的核心意图：样本少时下调、样本多时贴近真实胜率。
      代理预测没有真实场次，按「每套候选等价 1 场观测」处理，即 wilson_lower(p, 1)；
    * avg_rounds 太接近回合上限时扣分（对应 stability_penalty 里的打满回合项）；
    * worst_alive 缺失时不扣（不拿 0 冒充「必团灭」）。
    """
    rate = np.clip(np.asarray(win_rate, dtype=np.float64), 0.0, 1.0)
    total = 1.0
    z = 1.96
    denominator = 1.0 + z * z / total
    centre = rate + z * z / (2.0 * total)
    spread = z * np.sqrt(np.maximum(0.0, rate * (1.0 - rate)) / total
                         + z * z / (4.0 * total * total))
    lower = (centre - spread) / denominator
    penalty = np.zeros_like(rate)
    if avg_rounds is not None:
        rounds = np.asarray(avg_rounds, dtype=np.float64)
        over = np.clip(rounds - 0.75 * float(max_rounds_ref), 0.0, None)
        penalty = penalty + 0.02 * over / max(1.0e-6, 0.25 * float(max_rounds_ref))
    if worst_alive is not None:
        alive = np.asarray(worst_alive, dtype=np.float64)
        size = max(1.0, float(team_size or 6))
        penalty = penalty + 0.02 * (1.0 - np.clip(alive / size, 0.0, 1.0))
    return np.asarray(lower - penalty, dtype=np.float64)


# ---------------------------------------------------------------- 序列化小工具

def _new_dirname(root_dir, prefix):
    """在 root_dir 下造一个唯一临时子目录（避免半成品污染 latest）。"""
    os.makedirs(root_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = "%s-%s" % (prefix, stamp)
    candidate = os.path.join(root_dir, base)
    index = 1
    while os.path.exists(candidate):
        candidate = os.path.join(root_dir, "%s-%d" % (base, index))
        index += 1
    return candidate


def _atomic_write_json(path, payload):
    """原子写 JSON（先写同目录 .tmp 再 os.replace；不写一半文件）。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=directory, delete=False,
                                         suffix=".tmp")
    try:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(handle.name, path)
    return path


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def _replace_dir(source, target):
    """把 source 目录整体换到 target（先删旧 target）。"""
    target = os.path.abspath(target)
    if os.path.exists(target):
        shutil.rmtree(target, ignore_errors=True)
    os.replace(os.path.abspath(source), target)
    return target


# ---------------------------------------------------------------- GBDT 集成

class GBDTSurrogate(BaseSurrogatePredictor):
    """LightGBM Deep Ensemble 表格代理（阶段一基线）。

    n_models 个成员共用同一份训练集，但用**不同的随机种子**（seed / bagging_seed /
    feature_fraction_seed / data_random_seed 一起换），所以成员之间的分歧就是模型不确定度：

    * mu = 成员预测均值（裁剪到 [0, 1]）；
    * sigma = 成员预测标准差（ddof=0），即 HybridScorer 的 UCB 里那个 sigma。

    辅助目标（avg_rounds / avg_alive / first_side_rate）各训一套轻量回归成员；
    它们只在**有标签**的样本上训练（缺标签整条跳过，绝不补 0）。
    """

    model_type = MODEL_TYPE

    def __init__(self, n_models=DEFAULT_N_MODELS, n_jobs=DEFAULT_N_JOBS, seed=42,
                 num_rounds=DEFAULT_NUM_ROUNDS, early_stopping=DEFAULT_EARLY_STOPPING,
                 learning_rate=DEFAULT_LEARNING_RATE, verbose=False):
        self.n_models = max(1, int(n_models or 1))
        self.n_jobs = max(1, int(n_jobs or 1))
        self.seed = int(seed)
        self.num_rounds = max(1, int(num_rounds or DEFAULT_NUM_ROUNDS))
        self.early_stopping = max(1, int(early_stopping or DEFAULT_EARLY_STOPPING))
        self.learning_rate = float(learning_rate or DEFAULT_LEARNING_RATE)
        self.verbose = bool(verbose)
        self.d_tabular = D_TABULAR
        self.feature_names = list(feature_names())
        self.models: Dict[str, List[Any]] = dict((name, []) for name in _TARGET_FILES)
        self.best_iterations: Dict[str, List[int]] = dict((name, []) for name in _TARGET_FILES)
        self.aux_enabled: Dict[str, bool] = dict((name, False) for name in _TARGET_FILES)
        self.metrics: Dict[str, Any] = {}
        self.trained_at: Optional[str] = None
        self.sim_engine_version: Optional[str] = None
        self.train_info: Dict[str, Any] = {}
        self.feature_version: Optional[str] = None
        self._built = False

    # ---- 训练 ----

    def _base_params(self, kind):
        params = dict(PRIMARY_PARAMS if kind == PRIMARY_TARGET else AUX_PARAMS)
        params["learning_rate"] = self.learning_rate
        params["verbosity"] = 1 if self.verbose else -1
        params["num_threads"] = self.n_jobs
        params["force_col_wise"] = True
        return params

    def _seed_params(self, base, member):
        """第 member 个成员的随机种子（四个种子一起换，保证成员真的不同）。"""
        value = int(self.seed) + 1000 * int(member)
        params = dict(base)
        params["seed"] = value
        params["bagging_seed"] = value + 1
        params["feature_fraction_seed"] = value + 2
        params["data_random_seed"] = value + 3
        return params

    def _fit_one(self, kind, matrix, target, weight, valid_matrix, valid_target,
                 rounds, member):
        """训练单个 booster（缺 lightgbm 时抛 SurrogateError，带中文安装提示）。"""
        try:
            import lightgbm as lgb
        except Exception as exc:                              # noqa: BLE001 - 缺依赖要可读
            raise SurrogateError(
                "缺少 lightgbm（或它的二进制依赖）：%s；请用 D:/aoqi-envs/aoqi-dl/Scripts/"
                "python.exe 运行，或 pip install --no-cache-dir lightgbm" % (exc,))
        params = self._seed_params(self._base_params(kind), member)
        dataset = lgb.Dataset(np.asarray(matrix, dtype=np.float32),
                              label=np.asarray(target, dtype=np.float64),
                              weight=(None if weight is None
                                      else np.asarray(weight, dtype=np.float64)),
                              free_raw_data=False)
        valid_sets = []
        callbacks = [lgb.log_evaluation(0)]
        if valid_matrix is not None and valid_target is not None and len(valid_target) > 0:
            valid = lgb.Dataset(np.asarray(valid_matrix, dtype=np.float32),
                                label=np.asarray(valid_target, dtype=np.float64),
                                reference=dataset, free_raw_data=False)
            valid_sets.append(valid)
            callbacks.append(lgb.early_stopping(self.early_stopping, verbose=False))
        booster = lgb.train(params, dataset, num_boost_round=int(rounds),
                            valid_sets=valid_sets, callbacks=callbacks)
        best = int(getattr(booster, "best_iteration", 0) or 0) or int(rounds)
        return booster, best

    def fit(self, matrix, y_win, val_matrix=None, y_val_win=None, sample_weight=None,
            y_aux=None, val_aux=None, feature_version=None, sim_engine_version=None,
            progress=None):
        """训练主目标 + 辅助目标。

        参数
        ----
        matrix / y_win：训练集表格特征与胜率（软标签 0–1）。
        val_matrix / y_val_win：可选验证集（early stopping 与门控指标都用它）。
        sample_weight：可选样本权重（dataset.compute_sample_weights 的产物）。
        y_aux / val_aux：{目标名: 一维数组}；NaN 表示「这条样本没有该标签」，
            训练时整条跳过（**不补 0**）。
        """
        progress = progress or (lambda *_a, **_k: None)
        matrix = np.asarray(matrix, dtype=np.float32)
        y_win = np.asarray(y_win, dtype=np.float64).reshape(-1)
        if matrix.ndim != 2 or matrix.shape[1] != self.d_tabular:
            raise SurrogateError("训练矩阵维度应为 (N, %d)，收到 %r"
                                 % (self.d_tabular, tuple(matrix.shape)))
        if matrix.shape[0] != y_win.shape[0]:
            raise SurrogateError("矩阵行数（%d）与胜率标签数（%d）不一致"
                                 % (matrix.shape[0], y_win.shape[0]))
        if matrix.shape[0] < 4:
            raise SurrogateError("训练样本过少（%d 条），至少需要 4 条" % matrix.shape[0])
        weight = None if sample_weight is None else np.asarray(sample_weight, dtype=np.float64)
        if weight is not None and weight.shape[0] != y_win.shape[0]:
            raise SurrogateError("sample_weight 长度（%d）与样本数（%d）不一致"
                                 % (weight.shape[0], y_win.shape[0]))
        y_win = np.clip(y_win, 0.0, 1.0)
        val_matrix = None if val_matrix is None else np.asarray(val_matrix, dtype=np.float32)
        y_val_win = (None if y_val_win is None
                     else np.clip(np.asarray(y_val_win, dtype=np.float64).reshape(-1), 0.0, 1.0))
        if val_matrix is not None and (val_matrix.ndim != 2
                                       or val_matrix.shape[1] != self.d_tabular):
            raise SurrogateError("验证矩阵维度应为 (n, %d)，收到 %r"
                                 % (self.d_tabular, tuple(val_matrix.shape)))
        started = time.perf_counter()
        self.models = dict((name, []) for name in _TARGET_FILES)
        self.best_iterations = dict((name, []) for name in _TARGET_FILES)
        member_logs = []
        for member in range(self.n_models):
            progress("训练主目标成员 %d/%d…" % (member + 1, self.n_models))
            booster, best = self._fit_one(PRIMARY_TARGET, matrix, y_win, weight,
                                          val_matrix, y_val_win, self.num_rounds, member)
            self.models[PRIMARY_TARGET].append(booster)
            self.best_iterations[PRIMARY_TARGET].append(best)
            member_logs.append({"member": int(member), "best_iteration": int(best)})
        self.aux_enabled[PRIMARY_TARGET] = True
        # ---- 辅助目标 ----
        for kind in AUX_TARGETS:
            labels = None if not y_aux else y_aux.get(kind)
            if labels is None:
                continue
            labels = np.asarray(labels, dtype=np.float64).reshape(-1)
            if labels.shape[0] != matrix.shape[0]:
                raise SurrogateError("辅助目标 %s 标签长度（%d）与样本数（%d）不一致"
                                     % (kind, labels.shape[0], matrix.shape[0]))
            mask = np.isfinite(labels)
            if int(mask.sum()) < 8:
                progress("辅助目标 %s 有效标签只有 %d 条，跳过" % (kind, int(mask.sum())))
                continue
            valid_matrix_part = None
            valid_labels_part = None
            if val_matrix is not None and val_aux and val_aux.get(kind) is not None:
                valid_labels = np.asarray(val_aux[kind], dtype=np.float64).reshape(-1)
                if valid_labels.shape[0] == val_matrix.shape[0]:
                    valid_ok = np.isfinite(valid_labels)
                    if int(valid_ok.sum()) >= 4:
                        valid_matrix_part = val_matrix[valid_ok]
                        valid_labels_part = valid_labels[valid_ok]
            for member in range(self.n_models):
                booster, best = self._fit_one(
                    kind, matrix[mask], labels[mask],
                    None if weight is None else weight[mask],
                    valid_matrix_part, valid_labels_part,
                    min(AUX_NUM_ROUNDS, self.num_rounds), member)
                self.models[kind].append(booster)
                self.best_iterations[kind].append(best)
            self.aux_enabled[kind] = True
            progress("辅助目标 %s：%d 条有效标签、%d 个成员"
                     % (kind, int(mask.sum()), self.n_models))
        self._built = True
        self.trained_at = datetime.now(timezone.utc).isoformat()
        self.sim_engine_version = sim_engine_version
        self.feature_version = feature_version
        self.train_info = {
            "train_rows": int(matrix.shape[0]),
            "val_rows": int(val_matrix.shape[0]) if val_matrix is not None else 0,
            "n_models": int(self.n_models),
            "n_jobs": int(self.n_jobs),
            "num_rounds": int(self.num_rounds),
            "early_stopping": int(self.early_stopping),
            "learning_rate": float(self.learning_rate),
            "train_seconds": round(time.perf_counter() - started, 3),
            "members": member_logs[:_MAX_MEMBER_LOGS],
            "aux_enabled": dict(self.aux_enabled),
            "weight_sum": (float(np.sum(weight)) if weight is not None else None),
        }
        return self

    # ---- 推理 ----

    def _predict_matrix(self, kind, matrix):
        """所有成员在某个目标上的预测矩阵 (n_models, N)。"""
        boosters = self.models.get(kind) or []
        if not boosters:
            return np.zeros((0, 0), dtype=np.float64)
        matrix = np.asarray(matrix, dtype=np.float32)
        rows = []
        for booster in boosters:
            number = int(getattr(booster, "best_iteration", 0) or 0) or None
            values = booster.predict(matrix, num_iteration=number)
            rows.append(np.asarray(values, dtype=np.float64).reshape(-1))
        return np.stack(rows, axis=0)

    def predict_tabular(self, matrix):
        """(N, D_TABULAR) -> (mu, sigma, aux_dict)；aux 里只放**真的训练过**的目标。"""
        if not self.models.get(PRIMARY_TARGET):
            raise SurrogateError("模型还没训练（先调 fit 或 load）")
        matrix = np.asarray(matrix, dtype=np.float32)
        if matrix.ndim == 1:
            matrix = matrix.reshape(1, -1)
        if matrix.ndim != 2 or matrix.shape[1] != self.d_tabular:
            raise SurrogateError("推理矩阵维度应为 (N, %d)，收到 %r"
                                 % (self.d_tabular, tuple(matrix.shape)))
        if matrix.shape[0] == 0:
            empty = np.zeros(0, dtype=np.float32)
            return empty, empty.copy(), {}
        raw = self._predict_matrix(PRIMARY_TARGET, matrix)
        mu = np.clip(raw.mean(axis=0), 0.0, 1.0).astype(np.float32)
        sigma = np.maximum(0.0, raw.std(axis=0, ddof=0)).astype(np.float32)
        aux = {}
        for kind in AUX_TARGETS:
            if not self.aux_enabled.get(kind):
                continue
            values = self._predict_matrix(kind, matrix)
            if values.size == 0:
                continue
            aux[kind] = values.mean(axis=0).astype(np.float32)
        return mu, sigma, aux

    def predict_matchups(self, matchups, bank=None):
        """协议主入口：Sequence[MatchupFeatures] -> SurrogatePrediction。"""
        matchups = list(matchups or ())
        if not matchups:
            empty = np.zeros(0, dtype=np.float32)
            return SurrogatePrediction(win_rate_mean=empty, win_rate_std=empty.copy(),
                                       rank_score_proxy=empty.copy())
        matrix = self.tabular_matrix(matchups, bank=bank)
        mu, sigma, aux = self.predict_tabular(matrix)
        proxy = rank_score_proxy(mu, aux.get("avg_rounds"), None)
        return SurrogatePrediction(
            win_rate_mean=mu, win_rate_std=sigma,
            avg_rounds=aux.get("avg_rounds"), avg_alive=aux.get("avg_alive"),
            first_side_rate=aux.get("first_side_rate"),
            rank_score_proxy=np.asarray(proxy, dtype=np.float32))

    def feature_importance(self, kind=PRIMARY_TARGET, top=20):
        """成员平均增益重要性（报告用；缺模型时返回空列表）。"""
        boosters = self.models.get(kind) or []
        if not boosters:
            return []
        values = np.zeros(len(self.feature_names), dtype=np.float64)
        for booster in boosters:
            gain = np.asarray(booster.feature_importance(importance_type="gain"),
                              dtype=np.float64).reshape(-1)
            if gain.shape[0] == values.shape[0]:
                values += gain
        values /= float(len(boosters))
        order = np.argsort(-values, kind="mergesort")[:max(1, int(top))]
        return [{"feature": self.feature_names[int(index)], "gain": float(values[int(index)])}
                for index in order]

    # ---- 序列化 ----

    def metadata(self):
        """metadata.json 的内容（**不含**任何 Python 对象，纯 JSON）。"""
        return {
            "model_type": MODEL_TYPE,
            "model_format_version": MODEL_FORMAT_VERSION,
            "n_models": int(self.n_models),
            "d_tabular": int(self.d_tabular),
            "feature_version": self.feature_version,
            "metrics": dict(self.metrics or {}),
            "trained_at": self.trained_at,
            "sim_engine_version": self.sim_engine_version,
            "n_jobs": int(self.n_jobs),
            "num_rounds": int(self.num_rounds),
            "early_stopping": int(self.early_stopping),
            "learning_rate": float(self.learning_rate),
            "seed": int(self.seed),
            "aux_enabled": dict(self.aux_enabled),
            "aux_targets": list(AUX_TARGETS),
            "primary_target": PRIMARY_TARGET,
            "train_info": dict(self.train_info or {}),
            "feature_count": len(self.feature_names),
            "best_iterations": dict((key, [int(item) for item in value])
                                    for key, value in self.best_iterations.items()),
        }

    def save(self, model_dir):
        """保存到目录（LightGBM 原生 .txt + metadata.json，不依赖 pickle）。"""
        if not self.models.get(PRIMARY_TARGET):
            raise SurrogateError("模型还没训练，无法保存")
        model_dir = os.path.abspath(model_dir)
        os.makedirs(model_dir, exist_ok=True)
        for kind in _TARGET_FILES:
            for member, booster in enumerate(self.models.get(kind) or []):
                path = os.path.join(model_dir, "%s-%02d.txt" % (_TARGET_FILES[kind], member))
                booster.save_model(path)
        _atomic_write_json(os.path.join(model_dir, METADATA_FILENAME), self.metadata())
        return model_dir

    @classmethod
    def load(cls, model_dir):
        """从目录加载（只认 LightGBM 原生模型 + metadata，不做任意代码反序列化）。"""
        try:
            import lightgbm as lgb
        except Exception as exc:                              # noqa: BLE001 - 缺依赖要可读
            raise SurrogateError("缺少 lightgbm，无法加载 GBDT 代理模型：%s" % (exc,))
        model_dir = os.path.abspath(model_dir)
        meta_path = os.path.join(model_dir, METADATA_FILENAME)
        if not os.path.isfile(meta_path):
            raise SurrogateError("模型目录缺少 metadata.json：%s" % (model_dir,))
        meta = _read_json(meta_path)
        model_type = str(meta.get("model_type") or "")
        if model_type != MODEL_TYPE:
            raise SurrogateError("模型类型不匹配：期望 %r，metadata 里是 %r"
                                 % (MODEL_TYPE, model_type))
        format_version = int(meta.get("model_format_version") or 0)
        if format_version != MODEL_FORMAT_VERSION:
            raise SurrogateError("模型格式版本不支持：%r（当前 %d）"
                                 % (format_version, MODEL_FORMAT_VERSION))
        d_tabular = int(meta.get("d_tabular") or 0)
        if d_tabular != D_TABULAR:
            raise SurrogateError(
                "表格特征维度不匹配：模型 %d vs 当前 %d（features.py 结构改过，需重训）"
                % (d_tabular, D_TABULAR))
        instance = cls(n_models=int(meta.get("n_models") or 1),
                       n_jobs=int(meta.get("n_jobs") or DEFAULT_N_JOBS),
                       seed=int(meta.get("seed") or 42),
                       num_rounds=int(meta.get("num_rounds") or DEFAULT_NUM_ROUNDS),
                       early_stopping=int(meta.get("early_stopping")
                                          or DEFAULT_EARLY_STOPPING),
                       learning_rate=float(meta.get("learning_rate")
                                           or DEFAULT_LEARNING_RATE))
        instance.metrics = dict(meta.get("metrics") or {})
        instance.trained_at = meta.get("trained_at")
        instance.sim_engine_version = meta.get("sim_engine_version")
        instance.feature_version = meta.get("feature_version")
        instance.train_info = dict(meta.get("train_info") or {})
        aux_enabled = dict(meta.get("aux_enabled") or {})
        best_iterations = dict(meta.get("best_iterations") or {})
        for kind in _TARGET_FILES:
            boosters = []
            for member in range(int(instance.n_models)):
                path = os.path.join(model_dir, "%s-%02d.txt"
                                    % (_TARGET_FILES[kind], member))
                if not os.path.isfile(path):
                    if kind == PRIMARY_TARGET:
                        raise SurrogateError("主目标成员文件缺失：%s" % (path,))
                    break
                boosters.append(lgb.Booster(model_file=path))
            instance.models[kind] = boosters
            instance.aux_enabled[kind] = bool(aux_enabled.get(kind)) and bool(boosters)
            logs = [int(item) for item in (best_iterations.get(kind) or [])][:len(boosters)]
            instance.best_iterations[kind] = logs or [0] * len(boosters)
        instance._built = True
        return instance


# ---------------------------------------------------------------- 落盘门控

def _metric_of(metadata, name="spearman_overall"):
    """从 metadata 里取主指标（取不到返回 None，绝不默认成 0 让坏模型过关）。"""
    metrics = (metadata or {}).get("metrics") or {}
    value = metrics.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return float(value)


def read_metadata(model_dir):
    """读某个模型目录的 metadata（不存在/损坏返回 None）。"""
    path = os.path.join(os.path.abspath(model_dir), METADATA_FILENAME)
    if not os.path.isfile(path):
        return None
    try:
        return _read_json(path)
    except (OSError, ValueError):
        return None


#: 硬验收线（2026-12-09）：门禁除了「不比旧模型差」，还必须**达到可用门槛**。
#:
#: 依据（`models/gbdt/report.md` 实测）：`spearman_overall` 测试集 0.5573 < 0.70、
#: `top20_recall_in_top15pct` 0.5912 < 0.80，代理模型根本不可用，但旧门控只比新旧、
#: 仍然 `saved_and_rotated`——报告里于是看不出「这模型其实没上线」。
#:
#: 未达标时默认**不覆写生产模型**，写 `not_saved_unmet_acceptance`；`force=True`（CLI 的
#: `--force-save` / `--force`）是唯一的显式逃生口。
ACCEPTANCE_SPEARMAN = 0.70
ACCEPTANCE_TOP20_RECALL = 0.80


def acceptance_of(metadata):
    """模型 metadata → 硬验收线检查 `{passed, spearman_overall, top20_recall, failures}`。

    任一项缺失按**不达标**处理（拿不到证据不算通过），并把缺项写进 `failures`。
    """
    spearman = _metric_of(metadata, "spearman_overall")
    recall = _metric_of(metadata, "top20_recall_in_top15pct")
    failures = []
    if spearman is None or float(spearman) < float(ACCEPTANCE_SPEARMAN):
        failures.append("spearman_overall=%s < %.2f"
                        % ("None" if spearman is None else "%.4f" % spearman,
                           float(ACCEPTANCE_SPEARMAN)))
    if recall is None or float(recall) < float(ACCEPTANCE_TOP20_RECALL):
        failures.append("top20_recall_in_top15pct=%s < %.2f"
                        % ("None" if recall is None else "%.4f" % recall,
                           float(ACCEPTANCE_TOP20_RECALL)))
    return {"passed": not failures, "spearman_overall": spearman,
            "top20_recall_in_top15pct": recall, "failures": failures,
            "acceptance_spearman": float(ACCEPTANCE_SPEARMAN),
            "acceptance_top20_recall": float(ACCEPTANCE_TOP20_RECALL)}


def save_with_gate(surrogate, out_dir, force=False, gate_tolerance=DEFAULT_GATE_TOLERANCE,
                   gate_metric="spearman_overall", progress=None,
                   enforce_acceptance=True, force_save=None):
    """验证集门控落盘：好模型写 latest，旧 latest 轮换成 prev（只留 1 份）。

    规则（对应设计文档 §6 / §7.1 的「自动回滚，绝不覆盖好模型」）：

    1. out_dir/latest 不存在：直接写 latest（无 prev）；
    2. **硬验收线未达标**（`spearman_overall < 0.70` 或 `top20_recall_in_top15pct < 0.80`）
       且没给 `force`：**拒绝覆盖**，返回 {"saved": False,
       "reason": "not_saved_unmet_acceptance", ...}；`enforce_acceptance=False` 可显式关闭
       （单测/对照用），`force=True` / `force_save=True` 是逃生口
       （对应 CLI 的 `--force`；`--force-save` 是同一个语义的别名）；
    3. 新的 gate_metric 明显低于旧 latest（差值 > gate_tolerance）且没给 force：
       **拒绝覆盖**，返回 {"saved": False, "reason": "regressed", ...}，latest 原样保留；
    4. 否则：旧 latest（如果存在）整体轮换成 prev，新的写进 latest。

    先写临时目录再 os.replace，所以中途失败不会留下半份 latest。
    """
    progress = progress or (lambda *_a, **_k: None)
    # `--force-save` 的库级别名（2026-12-09）：CLI（`tools/ml_train.py`）沿用既有的
    # `--force` 开关，但调用方/脚本用 `--force-save` 这个词表达同一件事，所以这里
    # 同时接受 `force_save=True`——两个名字都只做一件事：**显式绕过验收线**。
    if force_save is not None:
        force = bool(force) or bool(force_save)
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    latest_dir = os.path.join(out_dir, LATEST_DIRNAME)
    prev_dir = os.path.join(out_dir, PREV_DIRNAME)
    staging = _new_dirname(out_dir, ".staging")
    surrogate.save(staging)
    new_metadata = read_metadata(staging) or {}
    new_value = _metric_of(new_metadata, gate_metric)
    old_metadata = read_metadata(latest_dir)
    old_value = _metric_of(old_metadata, gate_metric) if old_metadata else None
    decision = {"out_dir": out_dir, "latest": latest_dir, "prev": prev_dir,
                "gate_metric": gate_metric, "gate_tolerance": float(gate_tolerance),
                "new_metric": new_value, "old_metric": old_value, "force": bool(force),
                "rotated": False, "saved": False, "reason": None,
                "acceptance": None}
    # 硬验收线（2026-12-09）：先看「这个模型能不能用」，再看「是不是比旧的好」。
    if enforce_acceptance and not force:
        acceptance = acceptance_of(new_metadata)
        decision["acceptance"] = acceptance
        if not acceptance["passed"]:
            decision["reason"] = "not_saved_unmet_acceptance"
            shutil.rmtree(staging, ignore_errors=True)
            progress("硬验收线未达标（%s），拒绝覆写生产模型（--force-save 可强制）"
                     % "；".join(acceptance["failures"]))
            return decision
    if old_metadata is not None and old_value is not None and new_value is not None:
        if float(new_value) + float(gate_tolerance) < float(old_value) and not force:
            decision["reason"] = "regressed"
            shutil.rmtree(staging, ignore_errors=True)
            progress("验证集 %s 退步（%.4f → %.4f，容差 %.4f），拒绝覆盖 latest"
                     % (gate_metric, old_value, new_value, float(gate_tolerance)))
            return decision
    if os.path.isdir(latest_dir):
        # 旧 latest 先搬进 prev：不论当前 prev 有什么，都只保留最新这一份
        _replace_dir(latest_dir, prev_dir)
        decision["rotated"] = True
    os.replace(staging, latest_dir)
    decision["saved"] = True
    decision["reason"] = "saved_and_rotated" if decision["rotated"] else "saved"
    progress("模型已落盘：%s（%s = %s）"
             % (latest_dir, gate_metric,
                "None" if new_value is None else "%.4f" % new_value))
    return decision


def load_latest(out_dir):
    """从 out_dir/latest 加载模型（不存在时抛中文原因）。"""
    latest_dir = os.path.join(os.path.abspath(out_dir), LATEST_DIRNAME)
    if not os.path.isdir(latest_dir):
        raise SurrogateError("没有可加载的模型：%s 不存在" % (latest_dir,))
    return GBDTSurrogate.load(latest_dir)


def rollback_to_prev(out_dir):
    """手动回滚：把 prev 换回 latest（没有 prev 时抛中文原因）。"""
    out_dir = os.path.abspath(out_dir)
    prev_dir = os.path.join(out_dir, PREV_DIRNAME)
    latest_dir = os.path.join(out_dir, LATEST_DIRNAME)
    if not os.path.isdir(prev_dir):
        raise SurrogateError("没有可回滚的备份：%s 不存在" % (prev_dir,))
    failed = os.path.join(out_dir, ".rollback_failed")
    if os.path.isdir(latest_dir):
        _replace_dir(latest_dir, failed)
    os.replace(prev_dir, latest_dir)
    shutil.rmtree(failed, ignore_errors=True)
    return latest_dir


__all__ = [
    "ACCEPTANCE_SPEARMAN", "ACCEPTANCE_TOP20_RECALL", "acceptance_of",
    "AUX_PARAMS", "AUX_TARGETS", "BaseSurrogatePredictor", "DEFAULT_GATE_TOLERANCE",
    "DEFAULT_N_JOBS", "DEFAULT_N_MODELS", "GBDTSurrogate", "LATEST_DIRNAME",
    "METADATA_FILENAME", "MODEL_FORMAT_VERSION", "MODEL_TYPE", "PREV_DIRNAME",
    "PRIMARY_PARAMS", "PRIMARY_TARGET", "SurrogateError", "SurrogatePrediction",
    "TOP20_RATIO", "TOP20_SIZE", "evaluate_surrogate_metrics", "feature_names",
    "load_latest", "rank_score_proxy", "read_metadata", "rollback_to_prev",
    "save_with_gate", "spearman_rho", "spearman_test",
];
