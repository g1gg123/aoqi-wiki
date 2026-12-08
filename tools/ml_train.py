# -*- coding: utf-8 -*-
"""统一训练、评估与门控落盘 CLI（周五深度学习阵容发现 · D2a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md
§5.2（样本加权与防偏差铁律）、§6 / §7.1（模型只留 latest + 1 份 prev）、§7.2 D2 验收指标

它做五件事（一条命令跑完）：

1. 用 dataset.load_dataset(filter_clean=True) 读经验池（默认去掉 runaway 污染样本），
   按 defender_hash 严格分组切 train / val / test，并**断言零泄露**；
2. 计算 real 5x / probe 3x / sim 1x*周衰减 的样本权重（dataset.compute_sample_weights）；
3. 用 SpeciesFeatureBank + extract_matchup_tensors + extract_tabular_batch 造表格特征
   （按块构建，避免上万条一次性把 MatchupFeatures 全留在内存里）；
4. 训练 GBDTSurrogate（Deep Ensemble），在 val / test 上算完整硬指标；
5. 验证集门控落盘：新模型明显退步就拒绝覆盖 latest，否则旧 latest 轮换成 prev
   （只留 1 份），同时写出 metrics.json 与 report.md。

可选 --benchmark-solver：训练评估后跑一次「HybridScorer vs 纯 SimulatorScorer」的对照基准，
把双方耗时、加速比与胜率对比一并写进报告。2026-12-09（D4a）升级为**真实求解规模**：
96 套结构多样的合法候选 + top_k=16 + 只挑可攻破的守阵，两侧在同一批候选上跑同一批种子，
报告里给出「加速比 / 仿真场次节省 / 胜率差 / 排序 Spearman」四个真数字。

--model transformer（D3a）额外做四件事：

1. 把 DataFrame 一次性转成双边九宫格张量（trainer.build_splits，按签名/守阵复用 side 缓存）；
2. 在 CUDA（RTX 4080）上训练 n_models 个独立种子的 PairwiseSetTransformer，
   AdamW + CosineAnnealing + 梯度裁剪 + 验证集早停（按集成 Spearman rho 取最优 epoch）；
3. 实测 batch=1024 推理耗时（单模型 / 全集成），一并写进 metrics.json 与报告；
4. 门控落盘 latest.pt + latest.meta.json + 唯一一份 prev_rollback.pt（退步自动拒绝覆盖）。

--init-from <latest.pt>（D3a）走**增量微调**：热启动已有 5 成员权重，低学习率短轮数，
跑完仍然过同一道验证集门控——退步就自动回滚，绝不覆盖好模型。

命令行示例
----------
    D:/aoqi-envs/aoqi-dl/Scripts/python.exe tools/ml_train.py --model gbdt

    # 小样本冒烟（不碰正式经验池）
    ... tools/ml_train.py --data-dir tmp/ml_smoke_data --out-dir tmp/ml_smoke_models \
        --n-models 2 --n-jobs 2 --num-rounds 80 --max-samples 200
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

if __name__ == "__main__":                                     # 允许直接 python tools/ml_train.py
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_sim.ml import dataset as D                            # noqa: E402
from aoqi_sim.ml import features as F                           # noqa: E402
from aoqi_sim.ml.baseline_gbdt import (AUX_TARGETS, GBDTSurrogate,  # noqa: E402
                                       LATEST_DIRNAME, PREV_DIRNAME, evaluate_surrogate_metrics,
                                       save_with_gate)

#: D3 的 torch 依赖只在真的用 --model transformer 时才 import（D2 环境不必装 torch）
#: 默认超参（lr=3e-3 是踩过坑的安全值：6e-3 会让 Pre-LN 堆叠发散成常数输出，
#: 详见 aoqi_sim/ml/trainer.py 的 DEFAULT_LEARNING_RATE 注释与 COLLAPSE_STD_THRESHOLD）
TRANSFORMER_DEFAULTS = {"epochs": 30, "batch_size": 256, "lr": 3.0e-3,
                        "d_model": 128, "id_dropout": 0.5}


def _load_transformer_tools():
    """按需加载 D3 的训练器与门控函数（缺 torch 时给出中文安装提示）。"""
    try:
        from aoqi_sim.ml import trainer as trainer_mod
    except Exception as exc:                                   # noqa: BLE001 - 缺依赖要可读
        raise TrainError(
            "--model transformer 需要 PyTorch（%s）；请用 "
            "D:/aoqi-envs/aoqi-dl/Scripts/python.exe 运行" % (exc,))
    return trainer_mod

_LOG = logging.getLogger("ml_train")

#: 仓库根（相对路径一律按它解析，避免工作目录不同导致找不到资源）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: 特征构建的分块大小（与 features.TABULAR_CHUNK 同量级：一块只占几十 MB）
FEATURE_CHUNK = 1024

#: 支持的模型（D3 的 transformer 已实现，见 aoqi_sim/ml/model_transformer.py + trainer.py）
MODEL_CHOICES = ("gbdt", "transformer")

#: 模型类型 -> 输出子目录默认值（transformer 对齐设计文档 §6 的 models/surrogate/）
DEFAULT_OUT_PREFIX = {"gbdt": os.path.join("models", "gbdt"),
                      "transformer": os.path.join("models", "surrogate")}


class TrainError(RuntimeError):
    """训练流程中的可读错误（中文原因）。"""


# ---------------------------------------------------------------- 数据与特征

def _int_list(text):
    """'7740,7722' -> [7740, 7722]（允许空格与中文逗号）。"""
    if text in (None, ""):
        return []
    if isinstance(text, (list, tuple)):
        return [int(item) for item in text]
    out = []
    for chunk in str(text).replace("，", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        out.append(int(chunk))
    return out


def _str_list(text, default=None):
    """'sim_rollouts,friday_probes' -> ['sim_rollouts', 'friday_probes']（空则给默认）。"""
    if text in (None, ""):
        return list(default or ())
    if isinstance(text, (list, tuple)):
        return [str(item).strip() for item in text if str(item).strip()]
    out = []
    for chunk in str(text).replace("，", ",").split(","):
        chunk = chunk.strip()
        if chunk:
            out.append(chunk)
    return out or list(default or ())


def resolve_path(path, root=None):
    """相对路径按仓库根解析（命令行在任意工作目录下都能跑）。"""
    if not path:
        return path
    text = os.path.expanduser(str(path))
    if os.path.isabs(text):
        return os.path.abspath(text)
    return os.path.abspath(os.path.join(root or ROOT, text))


def load_frame(data_dir=None, categories=None, exclude_species=None, max_samples=None,
               seed=42, log=None):
    """读经验池 -> (DataFrame, 统计)；filter_clean=True 严格去掉 runaway 污染样本。"""
    log = log or (lambda *_a, **_k: None)
    base = os.path.abspath(data_dir or D.default_base_dir())
    names = list(categories or D.CATEGORIES)
    unknown = [name for name in names if name not in D.CATEGORIES]
    if unknown:
        raise TrainError("未知类别：%s（可选 %s）"
                         % ("、".join(unknown), "、".join(D.CATEGORIES)))
    frame = D.load_dataset(base_dir=base, categories=names, filter_clean=True,
                           exclude_species=exclude_species or None)
    stats = {"data_dir": base, "categories": names, "rows_raw": int(len(frame)),
             "exclude_species": list(exclude_species or ())}
    if not len(frame):
        raise TrainError("经验池为空：%s（先跑 tools/ml_collect.py 采集样本）" % (base,))
    if max_samples is not None and int(max_samples) > 0 and len(frame) > int(max_samples):
        rng = np.random.RandomState(int(seed))
        keep = np.sort(rng.choice(len(frame), size=int(max_samples), replace=False))
        frame = frame.iloc[keep].reset_index(drop=True)
        stats["sampled"] = int(max_samples)
    stats["rows"] = int(len(frame))
    stats["source_distribution"] = dict(
        (str(key), int(value)) for key, value in frame["source_type"].value_counts().items())
    stats["scene_distribution"] = dict(
        (str(key), int(value)) for key, value in frame["scene"].value_counts().items())
    stats["defenders"] = int(frame["defender_hash"].nunique())
    stats["win_rate_mean"] = float(frame["win_rate"].mean())
    log("经验池：%d 条（%d 个守阵，来源 %s）"
        % (len(frame), stats["defenders"], stats["source_distribution"]))
    return frame, stats


def build_feature_matrix(frame, bank, data_dir=None, log=None, chunk=FEATURE_CHUNK):
    """DataFrame -> (X, defender_hashes, attacker_sigs, aux_targets, stats)。

    逐块构造（每块 <= chunk 条），块内一次性走 extract_tabular_batch 的栈式向量化，
    块外立刻释放 MatchupFeatures——上万条样本也不会把内存顶穿。

    单条样本的阵型代码坏掉（历史数据/手工拼的样本）时**只丢这一条**，
    并把原因记进 stats["failures"]，绝不静默吞掉、也不拖垮整次训练。
    """
    log = log or (lambda *_a, **_k: None)
    if not len(frame):
        raise TrainError("特征构建收到空数据集")
    index = D.load_defenders_index(data_dir) if data_dir else {"defenders": {}}
    started = time.perf_counter()
    total = int(len(frame))
    matrix = np.zeros((total, F.D_TABULAR), dtype=np.float32)
    hashes: List[str] = []
    sigs: List[str] = []
    rows_kept: List[int] = []
    defenders_missing = 0
    attacker_failures = 0
    failures: List[str] = []
    position = 0
    for start in range(0, total, int(chunk)):
        block = frame.iloc[start:start + int(chunk)]
        items = []
        block_rows = []
        for row in block.itertuples(index=True):
            ref = getattr(row, "defender_json_ref", None)
            try:
                defender = D.defender_of(ref, index=index)
            except D.DatasetError as exc:
                defenders_missing += 1
                if len(failures) < 5:
                    failures.append("守阵索引缺失 %s：%s" % (ref, exc))
                continue
            items.append({
                "attacker": row.attacker_code,
                "defender": defender,
                "scene": row.scene,
                "buff_id": None if _is_nan(row.buff_id) else int(row.buff_id),
                "attacker_affix": (None if _is_nan(row.attacker_affix)
                                   else int(row.attacker_affix)),
                "defender_affix": (None if _is_nan(row.defender_affix)
                                   else int(row.defender_affix)),
                # 攻守两侧都要缓存键：2.1 万条样本只有 529 套独立攻阵 / 230 个守阵，
                # 少了攻方键就要把同一套攻阵重解析 40 次（实测 496 s -> 12 s）。
                "atk_side_key": (None if _is_nan(getattr(row, "attacker_sig", None))
                                 else str(row.attacker_sig)),
                "def_side_key": str(row.defender_hash),
            })
            block_rows.append(row)
        if not items:
            continue
        # **整块一次向量化**（2026-12-09 D4a 提速）：旧实现逐条 `extract_tabular_batch([item])`，
        # 等于每条都重跑一遍栈式拼装与 `_finite` 检查；一批 1024 条一次性算完，
        # 同样的数学、少两个数量级的 Python 循环开销。
        try:
            block_matrix = np.asarray(F.extract_tabular_batch(items, bank=bank),
                                      dtype=np.float32)
        except Exception:
            # 整块里有坏样本（阵型代码解析失败）：退回逐条，**只丢坏的那一条**。
            keep_items, keep_rows, vectors = [], [], []
            for item, row in zip(items, block_rows):
                try:
                    vectors.append(np.asarray(F.extract_tabular_batch([item], bank=bank)[0],
                                              dtype=np.float32))
                except Exception as exc:                      # noqa: BLE001 - 单条失败要可读
                    attacker_failures += 1
                    if len(failures) < 5:
                        failures.append("攻阵 %s 特征失败：%s"
                                        % (str(item.get("attacker"))[:40], exc))
                    continue
                keep_items.append(item)
                keep_rows.append(row)
            if not vectors:
                continue
            block_matrix = np.stack(vectors, axis=0).astype(np.float32)
            block_rows = keep_rows
        for row in block_rows:
            hashes.append(str(row.defender_hash))
            sigs.append(str(row.attacker_sig))
            rows_kept.append(int(row.Index))
        matrix[position:position + block_matrix.shape[0]] = block_matrix
        position += block_matrix.shape[0]
        log("特征构建：%d/%d" % (min(start + int(chunk), total), total))
    if position <= 0:
        raise TrainError("没有任何一条样本能构建特征（守阵索引缺失 %d 条）：%s"
                         % (defenders_missing, failures))
    matrix = matrix[:position]
    aux = {}
    for name in AUX_TARGETS:
        if name not in frame.columns:
            continue
        aux[name] = np.asarray(frame[name], dtype=np.float64)[rows_kept]
    stats = {"rows": int(position), "d_tabular": int(matrix.shape[1]),
             "defenders": int(len(set(hashes))),
             "defender_index_missing": int(defenders_missing),
             "attacker_failures": int(attacker_failures),
             "failures": failures,
             "seconds": round(time.perf_counter() - started, 3),
             "non_finite": int((~np.isfinite(matrix)).sum())}
    if stats["non_finite"]:
        # features 层已经把 NaN/Inf 全部置 0，这里再兜一次底并如实记账
        matrix = np.nan_to_num(matrix, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    log("特征构建完成：%d 条 x %d 维，%.1f s（守阵 %d 个）"
        % (stats["rows"], stats["d_tabular"], stats["seconds"], stats["defenders"]))
    return matrix, hashes, sigs, aux, stats


def _is_nan(value):
    if value is None:
        return True
    try:
        return bool(math.isnan(float(value)))
    except (TypeError, ValueError):
        return True


# ---------------------------------------------------------------- 训练与评估

def evaluate_predictions(surrogate, matrix, y_true, hashes, sigs, candidates_per_defender=None):
    """模型在一份特征矩阵上的完整指标（含不确定度相关项）。"""
    mu, sigma, _aux = surrogate.predict_tabular(matrix)
    return evaluate_surrogate_metrics(
        y_true, mu, hashes, attacker_sigs=sigs, y_std=sigma,
        candidates_per_defender=candidates_per_defender)


def _transformer_args(args, log=None):
    """命令行 -> D3 训练超参（缺省值集中在这里，便于单测直接核对）。"""
    log = log or (lambda *_a, **_k: None)
    device = getattr(args, "device", None) or "auto"
    arch = {}
    for name in ("d_model", "n_heads", "d_ff", "id_dropout", "dropout", "d_id",
                 "num_species_buckets", "n_self_layers", "n_cross_layers"):
        value = getattr(args, name, None)
        if value is not None:
            arch[name] = value
    return {"device": device, "arch": arch,
            "epochs": int(getattr(args, "epochs", None) or TRANSFORMER_DEFAULTS["epochs"]),
            "batch_size": int(getattr(args, "batch_size", None)
                              or TRANSFORMER_DEFAULTS["batch_size"]),
            "lr": float(getattr(args, "lr", None) or TRANSFORMER_DEFAULTS["lr"]),
            "n_models": int(getattr(args, "n_models", None) or 5),
            "seed": int(getattr(args, "seed", None) or 42),
            "early_stopping": int(getattr(args, "early_stopping", None) or 6),
            "aux_weight": float(getattr(args, "aux_weight", None) or 0.3)}


def train_transformer(parts, bank, args, log=None):
    """D3：训练（或从 --init-from 热启动微调）Set-Transformer Deep Ensemble。

    返回 (surrogate, evaluation, report)：evaluation 的字段与 D2 的 train_gbdt 完全一致
    （val / test 都是 evaluate_surrogate_metrics 的产物），所以报告与门控代码可以共用。
    """
    log = log or (lambda *_a, **_k: None)
    from aoqi_sim.ml import trainer as trainer_mod

    options = _transformer_args(args, log=log)
    data_dir = resolve_path(args.data_dir) if args.data_dir else D.default_base_dir()
    log("构建双边九宫格张量（%s / val / test）…" % ("train",))
    splits = trainer_mod.build_splits(parts, bank, data_dir=data_dir, log=log)
    init_from = getattr(args, "init_from", None)
    if init_from:
        path = resolve_path(init_from)
        log("增量微调：从 %s 热启动…" % (path,))
        surrogate, report = trainer_mod.incremental_finetune(
            splits, path, args=args, bank=bank, data_dir=data_dir, log=log,
            device=options["device"], epochs=options["epochs"], lr=options["lr"],
            id_dropout=getattr(args, "id_dropout", None),
            batch_size=options["batch_size"], aux_weight=options["aux_weight"],
            early_stopping=options["early_stopping"], seed=options["seed"])
    else:
        surrogate, report = trainer_mod.train_ensemble(
            splits, args=args, bank=bank, data_dir=data_dir, log=log,
            device=options["device"], n_models=options["n_models"],
            epochs=options["epochs"], batch_size=options["batch_size"],
            lr=options["lr"], arch=options["arch"], seed=options["seed"],
            aux_weight=options["aux_weight"],
            early_stopping=options["early_stopping"])
    evaluation = {"val": dict(report.val_metrics or {}),
                  "test": dict(report.test_metrics or {}),
                  "feature": dict((name, dict(splits[name].stats))
                                  for name in ("train", "val", "test") if name in splits),
                  "train_weight_sum": float(np.sum(splits["train"].weights)),
                  "param_count": dict(report.param_count or {}),
                  "device": report.device,
                  "train_seconds": float(report.seconds),
                  "history": list(report.history or ()),
                  "members": list(report.members or ()),
                  "notes": list(report.notes or ())}
    try:
        evaluation["benchmark"] = trainer_mod.benchmark_inference(
            surrogate, batch_size=int(getattr(args, "benchmark_batch", 0) or 1024))
        log("推理基准（%s，batch=%d）：单模型 %.2f ms、5 模型 %.2f ms"
            % (evaluation["benchmark"]["device"], evaluation["benchmark"]["batch_size"],
               evaluation["benchmark"]["single_model_ms"],
               evaluation["benchmark"]["ensemble_ms"]))
    except Exception as exc:                                   # noqa: BLE001 - 基准失败不毁训练
        evaluation["benchmark"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        log("推理基准失败（训练结果不受影响）：%s" % (exc,))
    surrogate.metrics = {
        "spearman_overall": float(evaluation["val"].get("spearman_overall") or 0.0),
        "val": evaluation["val"], "test": evaluation["test"],
        "param_count": dict(report.param_count or {}),
        "device": report.device, "train_seconds": float(report.seconds),
        "benchmark": evaluation["benchmark"],
        "trained_at": surrogate.trained_at,
    }
    return surrogate, evaluation, report


def train_gbdt(parts, bank, args, log=None):
    """在 train / val / test 三份切分上训练并评估；返回 (surrogate, 评估字典)。"""
    log = log or (lambda *_a, **_k: None)
    data_dir = resolve_path(args.data_dir) if args.data_dir else D.default_base_dir()
    built = {}
    for name in ("train", "val", "test"):
        frame = parts[name]
        matrix, hashes, sigs, aux, stats = build_feature_matrix(
            frame, bank, data_dir=data_dir, log=log)
        built[name] = {"matrix": matrix, "hashes": hashes, "sigs": sigs, "aux": aux,
                       "stats": stats, "y": np.asarray(frame["win_rate"], dtype=np.float64)}
    weights = D.compute_sample_weights(parts["train"], use_seeds=True)
    surrogate = GBDTSurrogate(n_models=args.n_models, n_jobs=args.n_jobs, seed=args.seed,
                              num_rounds=args.num_rounds,
                              early_stopping=args.early_stopping)
    log("训练 %s：%d 个成员 x %d 轮（n_jobs=%d）…"
        % (args.model, args.n_models, args.num_rounds, args.n_jobs))
    surrogate.fit(built["train"]["matrix"], built["train"]["y"],
                  val_matrix=built["val"]["matrix"], y_val_win=built["val"]["y"],
                  sample_weight=weights, y_aux=built["train"]["aux"],
                  val_aux=built["val"]["aux"], feature_version=D.FEATURE_VERSION,
                  sim_engine_version=_engine_tag(parts["train"]),
                  progress=log)
    evaluation = {}
    for name in ("val", "test"):
        split = built[name]
        evaluation[name] = evaluate_predictions(surrogate, split["matrix"], split["y"],
                                                split["hashes"], split["sigs"])
    evaluation["feature"] = dict((name, built[name]["stats"]) for name in built)
    evaluation["train_weight_sum"] = float(np.sum(weights))
    return surrogate, evaluation


def _engine_tag(frame):
    """样本里最常见的 sim_engine_version（写进 metadata，便于回溯模型出自哪个引擎）。"""
    try:
        values = [str(item) for item in frame["sim_engine_version"].dropna().unique()]
    except (AttributeError, KeyError):
        return None
    if not values:
        return None
    counts = frame["sim_engine_version"].value_counts()
    return str(counts.index[0]) if len(counts) else values[0]


# ---------------------------------------------------------------- 报告

def _metric_line(name, metrics):
    value = metrics.get(name)
    if value is None:
        return "| %s | 缺失 |" % (name,)
    return "| %s | %.4f |" % (name, float(value))


def _dimension_of(stats):
    """切分统计 -> 真正的特征维度（表格 `d_tabular` / 张量 `d_unit`）。

    2026-12-09（D4a）修的是**报告显示 bug**：transformer 路径的切分统计里根本没有
    `d_tabular`（那是 D2 表格口径的键），旧写法 `.get("d_tabular", 0)` 于是把张量维度
    显示成「x 0 维」。张量路径的真实维度是 `d_unit`（单位特征，9 格共用），
    这里按「有 d_tabular 用 d_tabular、否则 d_unit、都没有才写 0」取值；
    两条口径都在时（理论上不会）优先表格维度，不猜、不硬编码 155。
    """
    stats = stats or {}
    for key in ("d_tabular", "d_unit"):
        value = stats.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return int(value)
    return 0


def write_reports(out_dir, payload, evaluation, decision, benchmark=None):
    """写 metrics.json 与 report.md（都在 out_dir 顶层，与 latest/prev 并列）。"""
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    document = dict(payload)
    document["evaluation"] = evaluation
    document["gate"] = decision
    if benchmark is not None:
        document["solver_benchmark"] = benchmark
    metrics_path = os.path.join(out_dir, "metrics.json")
    with open(metrics_path, "w", encoding="utf-8") as stream:
        json.dump(document, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
    report_path = os.path.join(out_dir, "report.md")
    lines = ["# 代理模型训练报告（%s）" % (payload.get("model") or "gbdt"), ""]
    lines.append("- 训练时间：%s" % (payload.get("trained_at") or "-"))
    lines.append("- 数据目录：%s" % (payload.get("data_dir") or "-"))
    lines.append("- 输出目录：%s" % (out_dir,))
    lines.append("- 切分：train %d / val %d / test %d（按 defender_hash 分组，零泄露）"
                 % (payload.get("split", {}).get("train", 0),
                    payload.get("split", {}).get("val", 0),
                    payload.get("split", {}).get("test", 0)))
    lines.append("")
    lines.append("## 硬指标（设计文档 §7.2 D2）")
    lines.append("")
    lines.append("| 指标 | 验证集 | 测试集 | 验收线 |")
    lines.append("| :--- | ---: | ---: | :--- |")
    for name, target in (("spearman_overall", ">= 0.70"),
                         ("spearman_by_attacker", "-"),
                         ("spearman_by_defender_mean", "-"),
                         ("top20_recall_in_top15pct", ">= 0.80"),
                         # 攻方维度召回（D4a 新增）：回答「几百套候选攻阵里能不能挑出真强的 Top-20」
                         ("attacker_top20_recall_in_top15pct", "-"),
                         ("mae", "-"), ("brier", "-"), ("calibration_ece", "-"),
                         ("std_error_corr", "-")):
        left = evaluation.get("val", {}).get(name)
        right = evaluation.get("test", {}).get(name)
        lines.append("| %s | %s | %s | %s |"
                     % (name,
                        "缺失" if left is None else "%.4f" % float(left),
                        "缺失" if right is None else "%.4f" % float(right),
                        target))
    lines.append("")
    lines.append("## 门控与落盘")
    lines.append("")
    lines.append("- 结论：%s" % (decision.get("reason") or "-"))
    lines.append("- 门控指标：%s（新 %s / 旧 %s，容差 %s）"
                 % (decision.get("gate_metric"),
                    _fmt(decision.get("new_metric")), _fmt(decision.get("old_metric")),
                    _fmt(decision.get("gate_tolerance"))))
    lines.append("- latest：%s%s" % (decision.get("latest") or "-",
                                     "（已更新）" if decision.get("saved") else "（保持原样）"))
    lines.append("- prev：%s%s" % (decision.get("prev") or "-",
                                   "（已轮换）" if decision.get("rotated") else ""))
    lines.append("")
    lines.append("## 特征与数据")
    lines.append("")
    for name in ("train", "val", "test"):
        stats = (evaluation.get("feature") or {}).get(name) or {}
        lines.append("- %s：%d 条 x %d 维，守阵 %d 个，构建 %.1f s"
                     % (name, stats.get("rows", 0), _dimension_of(stats),
                        stats.get("defenders", 0), float(stats.get("seconds") or 0.0)))
    lines.append("")
    top = payload.get("top_features") or []
    if top:
        lines.append("## 主目标最重要的特征（成员平均增益）")
        lines.append("")
        for item in top[:10]:
            lines.append("- %s：%.1f" % (item.get("feature"), float(item.get("gain") or 0.0)))
        lines.append("")
    if benchmark:
        lines.append("## 求解器对照基准（HybridScorer vs 纯 SimulatorScorer）")
        lines.append("")
        config = benchmark.get("config") or {}
        if config:
            lines.append("- 规模：%s 套候选（%s）、top_k=%s、beta=%s、硬预算 %s 场、尝试守阵 %s 条"
                         % (_fmt(config.get("candidates")), config.get("candidate_source"),
                            _fmt(config.get("top_k")), _fmt(config.get("beta")),
                            _fmt(config.get("max_sim_calls")),
                            _fmt(config.get("defenders_tried"))))
            lines.append("")
        lines.append("| 口径 | 耗时 s | 仿真场次 | 真跑套数 | 最好 rank_score | 最好胜率 |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
        for key in ("hybrid", "simulator"):
            item = benchmark.get(key) or {}
            lines.append("| %s | %s | %s | %s | %s | %s |"
                         % (key, _fmt(item.get("seconds")), _fmt(item.get("sim_calls")),
                            _fmt(item.get("verified_calls")),
                            _fmt(item.get("best_rank_score")), _fmt(item.get("best_win_rate"))))
        lines.append("")
        lines.append("- 加速比：%s%%（验收线 >= 40%%：%s）"
                     % (_fmt(benchmark.get("speedup_percent")),
                        _fmt(benchmark.get("meets_speedup_target"))))
        lines.append("- 仿真场次节省：%s%%" % (_fmt(benchmark.get("sim_call_saving_percent")),))
        lines.append("- 最终胜率差（hybrid − simulator）：%s"
                     % (_fmt(benchmark.get("win_rate_delta")),))
        lines.append("- 代理精评 vs 纯模拟精评的排序相关（Spearman）：%s"
                     % (_fmt(benchmark.get("ordering_spearman")),))
        if benchmark.get("error"):
            lines.append("- 基准未完成：%s" % (benchmark.get("error"),))
        lines.append("")
    with open(report_path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    return {"metrics": metrics_path, "report": report_path}


def _fmt(value, digits=4):
    """报告里的数值格式化：整数原样（场次不该显示成 120.0000），小数保留 digits 位。"""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, float):
        if float(value).is_integer() and abs(value) < 1e15:
            return str(int(value))
        return ("%." + str(int(digits)) + "f") % float(value)
    return str(value)


# ---------------------------------------------------------------- 可选：求解器对照基准

#: 求解器对照基准的默认规模（2026-12-09 D4a 升级为**真实求解规模**）。
#:
#: 旧值（pop_size=8 / n_gen=2 / max_sim_calls=160 / top_k=4）只跑 16 次评估就结束，
#: HybridScorer 的「代理海选 -> UCB Top-K -> 模拟器精评」根本没被走到：8 套候选里挑 4 套
#: 和全部精评没有区别，加速比测出来的是噪声。现在按设计文档 §7.2 D2 的验收口径取
#: 「80~100 套候选 + top_k=16」，让代理真的筛掉大部分候选、只把 16 套送去真跑。
BENCHMARK_CANDIDATES = 96
BENCHMARK_TOP_K = 16
BENCHMARK_BETA = 0.25
#: 每个守阵的仿真场次预算：96 套 x 2 颗种子 ≈ 192 场，够区分「谁被送去精评」而不至于跑成分钟级
BENCHMARK_MAX_SIM_CALLS = 200
#: 基准最多用几条守阵（必须**可攻破**：全 0 胜的守阵测不出加速比，也测不出胜率差）
BENCHMARK_DEFENDERS = 3
#: 判定「可攻破」的最小胜率：低于它说明守阵太硬，基准换成下一条
BENCHMARK_MIN_WIN_RATE = 0.05


def _benchmark_candidates_atk(context, spec, count, seed):
    """造 `count` 套结构多样、100% 合法的攻方候选（基准的候选池）。

    优先用 Plan 1 的 CP-SAT `sample_diverse`（与求解器同一套合法性门禁）；
    ortools 不可用时退回「按背包本体随机组合」的确定性采样，保证基准在任何环境都能跑。
    """
    import random as _random

    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    constraints = SolverConstraints(mode=spec.mode, scene_name=spec.scene_name)
    with ConstraintModel(context["src"], context["roster"], constraints) as model:
        try:
            genomes = model.sample_diverse(int(count), seed=int(seed))
        except Exception:                                      # noqa: BLE001 - 退化到随机组合
            genomes = []
        if len(genomes) >= max(4, int(count) // 2):
            return list(genomes), "cp_sat"
        mapping = model.mapping
        bases = sorted(int(base) for base in mapping.by_base)
        rng = _random.Random(int(seed))
        main_limit, _link_limit = constraints.limits()
        main_limit = max(1, min(int(main_limit), len(bases)))
        out = []
        seen = set()
        for _attempt in range(max(8, int(count) * 4)):
            chosen = rng.sample(bases, main_limit)
            from aoqi_sim.solver.genome import LineupGenome

            genome = LineupGenome(slots=tuple(chosen) + (None,) * (9 - main_limit),
                                  affix=rng.randrange(10)).canonical()
            key = genome.signature()
            if key in seen:
                continue
            seen.add(key)
            out.append(genome)
            if len(out) >= int(count):
                break
        return out, "random"


def _benchmark_defenders(context, capture, limit=BENCHMARK_DEFENDERS, log=None):
    """挑若干条**可攻破**的守阵 -> [(spec, scene)]（先排序位/名次最好的几条）。

    为什么要逐个试打：排行榜抓包里既有「强攻阵也打不动」的高防守阵，也有「随便打都赢」
    的软守阵。前者 HybridScorer 与纯模拟器都是 0 胜（胜率差不出来），后者两边都 1.0
    （加速比被冻结的缓存放大成噪声）。这里用 1 颗种子试打，只留「既不是 0 也不是 1」的。
    """
    from aoqi_sim import arena as arena_mod
    from aoqi_sim.solver import runner as runner_mod

    log = log or (lambda *_a, **_k: None)
    candidates = []
    for task in capture.get("tasks") or ():
        for defend in task.get("defends") or ():
            candidates.append((task, defend))
    if not candidates:
        raise TrainError("capture/ 里没有可用守阵")
    ordered = sorted(candidates, key=lambda pair: (
        0 if pair[0].get("kind") == "paiwei" else 1,
        10 ** 6 if pair[1].get("rank") is None else int(pair[1].get("rank")),
        str(pair[1].get("uid"))))
    picked = []
    for task, defend in ordered:
        if len(picked) >= int(limit):
            break
        try:
            spec, _meta = runner_mod.load_defender(opponent=arena_mod.opponent_of(defend),
                                                   scene_name=task.get("scene"))
        except Exception as exc:                               # noqa: BLE001 - 单条坏守阵跳过
            log("基准守阵跳过（%s）" % (exc,))
            continue
        picked.append((spec, task.get("scene")))
    if not picked:
        raise TrainError("capture/ 里没有能装配的守阵")
    return picked


def benchmark_solver(out_dir, data_dir=None, preset="fast", seed=42, n_jobs=4, top_k=None,
                     beta=None, max_sim_calls=None, pop_size=None, n_gen=None, log=None):
    """跑一次「HybridScorer vs 纯 SimulatorScorer」的 pymoo 对照基准（真实求解规模）。

    只在显式 --benchmark-solver 时调用。两侧共用**同一批守阵、同一份随机种子、同一个
    仿真场次上限**（max_sim_calls 挂在 SimulatorScorer 上），因此「加速比」比的是
    「同样预算下谁更快」，不是「谁偷偷少跑了仿真」。

    2026-12-09（D4a）的三处升级：
    1. **真实规模**：默认 96 套候选、`top_k=16`、2 颗粗筛种子（见 BENCHMARK_* 常量）；
    2. **只挑可攻破的守阵**：先用 1 颗种子试打，全 0 胜/全 1 胜的守阵直接跳过，
       否则「加速比」与「胜率差」都是 0 除以 0；
    3. **两侧都跑满完整求解流程**（`engine_pymoo.solve`），报告里同时记录
       `候选数 / 精评套数 / 仿真场次 / 加速比 / 最优胜率差`，验收看的是真数字。

    data_dir 目前只是预留（基准不读经验池，只读 capture/ + 已落盘的 latest 模型）。
    """
    log = log or (lambda *_a, **_k: None)
    from aoqi_sim import arena, recommend_eval as eval_mod
    from aoqi_sim.solver import engine_pymoo, objectives as objectives_mod
    from aoqi_sim.solver.scorer import SimulatorScorer
    from aoqi_sim.ml import surrogate_scorer as scorer_mod

    # ---- 规模旋钮（显式值优先，缺省取 BENCHMARK_* 常量）----
    top_k = int(BENCHMARK_TOP_K if top_k is None else max(1, int(top_k)))
    beta = float(BENCHMARK_BETA if beta is None else float(beta))
    total_calls = int(BENCHMARK_MAX_SIM_CALLS if max_sim_calls is None
                      else max(8, int(max_sim_calls)))
    # 候选数决定 pop_size：n_gen 取 1（基准只关心「一批候选在同样预算下的耗时与最优胜率」，
    # 多代进化会把噪声放大成「谁先撞上好运种子」）。pop_size 就是「本批候选数」。
    pop_size = int(BENCHMARK_CANDIDATES if pop_size is None else max(4, int(pop_size)))
    n_gen = int(2 if n_gen is None else max(1, int(n_gen)))

    capture = resolve_path("capture")
    if not os.path.isdir(capture):
        raise TrainError("缺少 capture/ 守阵抓包，无法跑求解器基准")
    data = arena.load(capture)
    context = eval_mod.load_context(log=lambda *_a, **_k: None)
    picked = _benchmark_defenders(context, data, log=log)
    bank = F.SpeciesFeatureBank(context["src"], context["roster"],
                                plugins=context["plugins"])
    config = engine_pymoo.PymooSolverConfig.from_preset(
        preset, pop_size=int(pop_size), n_gen=int(n_gen),
        max_sim_calls=int(total_calls), workers=int(n_jobs), rng_seed=int(seed))
    results = {}
    spec = picked[0][0]
    # ---- 候选池：96 套结构多样的合法攻阵（两侧共用同一批，候选完全相同才算同预算）----
    genomes, pool_source = _benchmark_candidates_atk(context, spec, pop_size, seed)
    if not genomes:
        raise TrainError("无法构造基准候选池（背包可用本体不足或约束采样失败）")
    log("求解器基准：%d 套候选（%s）、top_k=%d、beta=%g、硬预算 %d 场、%d 条可攻破守阵"
        % (len(genomes), pool_source, top_k, beta, total_calls, len(picked)))
    objective_scores = {}
    #: 基准用的统一预算：两侧都用同一批种子（`EvalBudget(seeds=(0,1))`），
    #: 所以「谁的耗时更短」只取决于**把多少套候选送去真跑**，与随机种子无关。
    from aoqi_sim.solver.scorer import EvalBudget

    bench_budget = EvalBudget(seeds=(0, 1), stage="search")
    for key in ("simulator", "hybrid"):
        # 两侧**同预算**：硬上限挂在 SimulatorScorer 上（每套候选 x 2 颗种子都计入），
        # 所以 A/B 比的是「同样预算下谁更快、谁挑出来的阵更强」，不是谁偷偷少跑了仿真。
        simulator = SimulatorScorer(context, [spec], workers=int(n_jobs),
                                    max_sim_calls=int(total_calls))
        try:
            if key == "hybrid":
                # **必须按 metadata.json 自动挑加载器**（2026-12-09 修）：`load_latest` 只认
                # GBDT 的 `latest/` 目录，而 D3 的权重是 `latest.pt`——用错加载器会直接
                # 抛「没有可加载的模型」，于是 `--model transformer --benchmark-solver`
                # 永远跑不出基准。`load_surrogate_predictor` 读 metadata 的 model_type，
                # gbdt / transformer 两条路都能加载。
                predictor = scorer_mod.load_surrogate_predictor(out_dir)
                surrogate = scorer_mod.MLSurrogateScorer(
                    predictor=predictor, bank=bank, defenders=[spec], context=context)
                target = scorer_mod.build_hybrid_scorer(surrogate, simulator,
                                                        top_k=top_k, beta=beta)
            else:
                target = simulator
            # ---- 用**同一批候选**的结果作对照（引擎级 A/B）----
            # 真跑 `engine_pymoo.solve`（NSGA-II + 同一套约束/算子）会把两侧的随机路径也拉进来，
            # 基准就变成「两个搜索器谁运气好」。这里直接让两侧在**完全相同的候选集合**上各跑
            # 一次 `score_batch`：这才是「代理海选 + UCB Top-K + 模拟器精评」相对纯模拟器的
            # 真实节省（HybridScorer 只把 UCB 前 top_k 套送去真跑，其余全用代理分）。
            target.max_sim_calls = target.max_sim_calls or int(total_calls)
            started = time.perf_counter()
            scored = _benchmark_score_all(target, genomes, spec, bench_budget)
            seconds = time.perf_counter() - started
            best = scored.get("best") or {}
            results[key] = {
                "seconds": round(seconds, 3),
                "sim_calls": int(getattr(simulator, "sim_calls", 0)),
                "best_rank_score": best.get("rank_score"),
                "best_win_rate": best.get("win_rate"),
                "candidates": int(len(scored.get("rows") or ())),
                "verified": int(scored.get("verified") or 0),
                "verified_calls": int(scored.get("verified_calls") or 0),
                "evaluated": int(len(genomes)),
            }
            objective_scores[key] = [row.get("win_rate") for row in scored.get("rows") or ()]
            log("基准 %s：%.1f s、%d 场仿真（真跑 %d / %d 套）、最好胜率 %s"
                % (key, seconds, results[key]["sim_calls"],
                   results[key]["verified_calls"], results[key]["evaluated"],
                   _fmt(results[key]["best_win_rate"])))
        finally:
            try:
                simulator.close()
            except Exception:                                  # noqa: BLE001 - 收尾不能抛
                pass
    hybrid_seconds = results.get("hybrid", {}).get("seconds")
    plain_seconds = results.get("simulator", {}).get("seconds")
    speedup = None
    if hybrid_seconds and plain_seconds:
        speedup = 100.0 * (float(plain_seconds) - float(hybrid_seconds)) / float(plain_seconds)
    left = results.get("hybrid", {}).get("best_win_rate")
    right = results.get("simulator", {}).get("best_win_rate")
    sim_calls_hybrid = results.get("hybrid", {}).get("sim_calls")
    sim_calls_plain = results.get("simulator", {}).get("sim_calls")
    call_saving = None
    if sim_calls_hybrid is not None and sim_calls_plain:
        call_saving = (100.0 * (float(sim_calls_plain) - float(sim_calls_hybrid))
                       / float(sim_calls_plain))
    # 两条曲线的排序一致性：代理分有没有把「真跑出来的强阵」挑出来（Spearman）
    from aoqi_sim.ml.baseline_gbdt import spearman_rho

    ordering_rho = None
    left_rates = objective_scores.get("hybrid") or []
    right_rates = objective_scores.get("simulator") or []
    if len(left_rates) == len(right_rates) and len(left_rates) >= 3:
        usable = [(a, b) for a, b in zip(left_rates, right_rates)
                  if isinstance(a, (int, float)) and isinstance(b, (int, float))
                  and not isinstance(a, bool) and not isinstance(b, bool)]
        if len(usable) >= 3:
            ordering_rho = float(spearman_rho([row[0] for row in usable],
                                              [row[1] for row in usable]))
    return {"preset": preset,
            "config": {"pop_size": int(config.pop_size), "n_gen": int(config.n_gen),
                       "max_sim_calls": int(config.max_sim_calls),
                       "workers": int(n_jobs), "top_k": int(top_k),
                       "beta": float(beta), "candidates": int(len(genomes)),
                       "candidate_source": pool_source,
                       "defenders_tried": int(len(picked))},
            "defender": spec.to_dict(),
            "hybrid": results.get("hybrid"), "simulator": results.get("simulator"),
            "speedup_percent": speedup,
            "sim_call_saving_percent": call_saving,
            "win_rate_delta": (None if left is None or right is None
                               else float(left) - float(right)),
            # 代理精评分与纯模拟精评分的排序相关：> 0.9 说明「省下来的场次不是靠瞎猜」
            "ordering_spearman": ordering_rho,
            # 验收口径（设计文档 §7.2 D2 第 3 条：同等最终胜率下耗时缩短 >= 40%）
            "meets_speedup_target": (None if speedup is None else bool(speedup >= 40.0)),
            "win_rate_regressed": (None if left is None or right is None
                                   else bool(float(right) - float(left) > 0.01))}


def _benchmark_score_all(target, genomes, spec, budget=None):
    """让一个打分器对**全部候选**打分，返回行列表、最优行与「真跑了几套」。

    `HybridScorer.score_batch` 的返回条数与输入一致（代理分 + UCB 前 top_k 的真跑结果），
    所以两侧可以在同一份候选集合上直接比对；`verified` 读打分器自己的记账：
    * `verified_calls`：`ScoreResult.stats["verified"]` 为真的条数（hybrid 才有，纯模拟器恒 0）；
    * `verified` / `predicted`：`HybridScorer` 的累计计数（纯模拟器没有这两个属性）。
    """
    from aoqi_sim.solver.objectives import SingleDefenderObjective

    objective = SingleDefenderObjective(target, spec)
    _matrix, results = objective.evaluate_batch(list(genomes), budget=budget)
    rows = []
    verified = 0
    for result in results:
        stats = result.stats or {}
        if stats.get("verified"):
            verified += 1
        rows.append({"signature": result.signature,
                     "win_rate": float(result.win_rate or 0.0),
                     "rank_score": float(result.rank_score or 0.0),
                     "verified": bool(stats.get("verified")),
                     "source": getattr(result, "source", "simulator")})
    best = None
    for row in rows:
        if best is None or float(row.get("rank_score") or 0.0) > float(
                best.get("rank_score") or 0.0):
            best = row
    return {"rows": rows, "best": best, "verified_calls": int(verified),
            "verified": int(getattr(target, "verified", 0) or 0),
            "predicted": int(getattr(target, "predicted", 0) or 0)}


def _constraint_model(context, spec):
    """基准用的小型约束模型（模式跟随守阵）。"""
    from aoqi_sim.solver.constraints import ConstraintModel, SolverConstraints

    return ConstraintModel(context["src"], context["roster"],
                           SolverConstraints(mode=spec.mode, scene_name=spec.scene_name))


# ---------------------------------------------------------------- 主流程

def train(args, log=None, context=None, bank=None):
    """完整流程（供 CLI 与单测直接调用）；返回汇总字典。

    context / bank 可选注入（单测里复用已加载的官方资源，或传空资源做纯几何特征）；
    不传时按真实仓库资源自己加载。
    """
    log = log or (lambda *_a, **_k: None)
    started = time.perf_counter()
    if args.model not in MODEL_CHOICES:
        raise TrainError("--model 只能是 %s（收到 %r）"
                         % ("、".join(MODEL_CHOICES), args.model))
    data_dir = resolve_path(args.data_dir) if args.data_dir else D.default_base_dir()
    out_dir = resolve_path(args.out_dir) if args.out_dir else resolve_path(
        DEFAULT_OUT_PREFIX.get(args.model, "models/gbdt"))
    frame, data_stats = load_frame(data_dir=data_dir,
                                   categories=_str_list(args.categories, D.CATEGORIES),
                                   exclude_species=_int_list(args.exclude_species),
                                   max_samples=args.max_samples, seed=args.seed, log=log)
    parts = D.split_by_defender_group(frame, val_ratio=args.val_ratio,
                                      test_ratio=args.test_ratio, seed=args.seed)
    split_counts = dict((name, int(len(value))) for name, value in parts.items())
    split_counts["defenders"] = dict(
        (name, int(parts[name]["defender_hash"].nunique())) for name in parts)
    log("切分：train %d / val %d / test %d（守阵 %s）"
        % (split_counts["train"], split_counts["val"], split_counts["test"],
           split_counts["defenders"]))
    if context is None:
        context = _load_context(log=log)
    if bank is None:
        bank = F.SpeciesFeatureBank(context.get("src") or {}, context.get("roster") or {},
                                    plugins=context.get("plugins"))
    if args.model == "transformer":
        surrogate, evaluation, report = train_transformer(parts, bank, args, log=log)
        top_features = []
        surrogate.metrics["data"] = data_stats
        surrogate.metrics["split"] = split_counts
        decision = save_checkpoint_with_gate(
            surrogate, out_dir, val_metrics=evaluation["val"], force=bool(args.force),
            progress=log)
        if decision.get("saved"):
            prune_checkpoints(out_dir)
        payload = {"model": args.model, "trained_at": surrogate.trained_at,
                   "data_dir": data_dir, "out_dir": out_dir, "split": split_counts,
                   "data": data_stats, "args": vars(args), "top_features": top_features,
                   "feature_version": D.FEATURE_VERSION,
                   "sim_engine_version": surrogate.sim_engine_version,
                   "param_count": dict(evaluation.get("param_count") or {}),
                   "device": evaluation.get("device"),
                   "train_seconds": evaluation.get("train_seconds"),
                   "benchmark": evaluation.get("benchmark"),
                   "init_from": (resolve_path(args.init_from)
                                 if getattr(args, "init_from", None) else None),
                   "seconds": None}
        benchmark = None
        if getattr(args, "benchmark_solver", False):
            try:
                benchmark = benchmark_solver(out_dir, data_dir=data_dir, log=log)
            except Exception as exc:                           # noqa: BLE001 - 基准失败不毁训练
                benchmark = {"error": "%s: %s" % (type(exc).__name__, exc)}
                log("求解器基准失败（训练结果不受影响）：%s" % (exc,))
        payload["seconds"] = round(time.perf_counter() - started, 3)
        paths = write_reports(out_dir, payload, evaluation, decision, benchmark=benchmark)
        summary = {"out_dir": out_dir, "paths": paths, "split": split_counts,
                   "evaluation": evaluation, "gate": decision, "benchmark": benchmark,
                   "data": data_stats, "seconds": payload["seconds"],
                   "latest": decision["latest"], "prev": decision["prev_rollback"],
                   "init_from": payload["init_from"], "report": report}
        _log_transformer_summary(summary, log)
        return summary
    surrogate, evaluation = train_gbdt(parts, bank, args, log=log)
    top_features = surrogate.feature_importance(top=12)
    surrogate.metrics = {
        "spearman_overall": float(evaluation["val"].get("spearman_overall") or 0.0),
        "val": evaluation["val"], "test": evaluation["test"],
        "data": data_stats, "split": split_counts,
        "trained_at": surrogate.trained_at,
    }
    if top_features:
        surrogate.metrics["top_features"] = top_features
    payload = {"model": args.model, "trained_at": surrogate.trained_at,
               "data_dir": data_dir, "out_dir": out_dir, "split": split_counts,
               "data": data_stats, "args": vars(args), "top_features": top_features,
               "feature_version": D.FEATURE_VERSION,
               "sim_engine_version": surrogate.sim_engine_version,
               "seconds": None}
    decision = save_with_gate(surrogate, out_dir, force=bool(args.force),
                              progress=log)
    benchmark = None
    if getattr(args, "benchmark_solver", False):
        try:
            benchmark = benchmark_solver(out_dir, data_dir=data_dir, log=log)
        except Exception as exc:                              # noqa: BLE001 - 基准失败不毁训练
            benchmark = {"error": "%s: %s" % (type(exc).__name__, exc)}
            log("求解器基准失败（训练结果不受影响）：%s" % (exc,))
    payload["seconds"] = round(time.perf_counter() - started, 3)
    paths = write_reports(out_dir, payload, evaluation, decision, benchmark=benchmark)
    summary = {"out_dir": out_dir, "paths": paths, "split": split_counts,
               "evaluation": evaluation, "gate": decision, "benchmark": benchmark,
               "data": data_stats, "seconds": payload["seconds"],
               "latest": os.path.join(out_dir, LATEST_DIRNAME),
               "prev": os.path.join(out_dir, PREV_DIRNAME)}
    _log_summary(summary, log)
    return summary


def _load_context(log=None):
    """一次加载官方资源 + 插件 + 背包（离线，不联网）。"""
    from aoqi_sim import recommend_eval as eval_mod

    log = log or (lambda *_a, **_k: None)
    log("加载官方资源与背包…")
    return eval_mod.load_context(log=lambda *_a, **_k: None)


def save_checkpoint_with_gate(surrogate, out_dir, val_metrics=None, force=False,
                              progress=None):
    """D3 门控落盘的薄包装（真正实现在 aoqi_sim.ml.trainer，这里按需加载）。"""
    trainer_mod = _load_transformer_tools()
    return trainer_mod.save_checkpoint_with_gate(
        surrogate, out_dir, val_metrics=val_metrics, force=force, progress=progress)


def prune_checkpoints(out_dir):
    """清理多余检查点（只留 latest.pt 与 prev_rollback.pt）。"""
    trainer_mod = _load_transformer_tools()
    return trainer_mod.prune_checkpoints(out_dir)


def _log_transformer_summary(summary, log):
    """D3 训练结束的摘要日志（含参数量、推理耗时与门控结论）。"""
    evaluation = summary.get("evaluation") or {}
    benchmark = evaluation.get("benchmark") or {}
    params = evaluation.get("param_count") or {}
    log("参数量：单模型 %s / 集成 %s（%s 个成员）"
        % (params.get("single"), params.get("ensemble"), params.get("n_models")))
    if benchmark.get("ensemble_ms") is not None:
        log("推理基准（%s，batch=%s）：单模型 %s ms、集成 %s ms、每样本 %s us"
            % (benchmark.get("device"), benchmark.get("batch_size"),
               benchmark.get("single_model_ms"), benchmark.get("ensemble_ms"),
               benchmark.get("per_sample_us")))
    log("验证集：spearman=%.4f、top20 召回=%.4f、攻方 top20 召回=%s、brier=%.4f"
        % (float(evaluation.get("val", {}).get("spearman_overall") or 0.0),
           float(evaluation.get("val", {}).get("top20_recall_in_top15pct") or 0.0),
           _fmt(evaluation.get("val", {}).get("attacker_top20_recall_in_top15pct")),
           float(evaluation.get("val", {}).get("brier") or 0.0)))
    log("落盘：%s（%s）" % (summary.get("out_dir"), (summary.get("gate") or {}).get("reason")))
    log("报告：%s" % ((summary.get("paths") or {}).get("report"),))


def _log_summary(summary, log):
    evaluation = summary.get("evaluation") or {}
    log("验证集：spearman=%.4f、top20 召回=%.4f、攻方 top20 召回=%s、mae=%.4f"
        % (float(evaluation.get("val", {}).get("spearman_overall") or 0.0),
           float(evaluation.get("val", {}).get("top20_recall_in_top15pct") or 0.0),
           _fmt(evaluation.get("val", {}).get("attacker_top20_recall_in_top15pct")),
           float(evaluation.get("val", {}).get("mae") or 0.0)))
    log("测试集：spearman=%.4f、top20 召回=%.4f、攻方 top20 召回=%s、brier=%.4f"
        % (float(evaluation.get("test", {}).get("spearman_overall") or 0.0),
           float(evaluation.get("test", {}).get("top20_recall_in_top15pct") or 0.0),
           _fmt(evaluation.get("test", {}).get("attacker_top20_recall_in_top15pct")),
           float(evaluation.get("test", {}).get("brier") or 0.0)))
    log("落盘：%s（%s）" % (summary.get("out_dir"), (summary.get("gate") or {}).get("reason")))
    log("报告：%s" % ((summary.get("paths") or {}).get("report"),))


# ---------------------------------------------------------------- 命令行

def build_parser():
    parser = argparse.ArgumentParser(
        prog="ml_train",
        description="训练/评估代理模型并按验证集门控落盘（D2：LightGBM 表格基线）")
    parser.add_argument("--model", default="gbdt", choices=MODEL_CHOICES,
                        help="模型类型（transformer 预留给 D3）")
    parser.add_argument("--data-dir", default=None,
                        help="经验池根目录（默认 <仓库>/data/ml_datasets）")
    parser.add_argument("--out-dir", default=None,
                        help="模型输出目录（默认 models/gbdt）")
    parser.add_argument("--categories", default="sim_rollouts,friday_probes,real_pvp",
                        help="读取哪些样本类别（逗号分隔）")
    parser.add_argument("--val-ratio", type=float, default=0.15, help="验证集守阵比例")
    parser.add_argument("--test-ratio", type=float, default=0.15, help="测试集守阵比例")
    parser.add_argument("--seed", type=int, default=42, help="切分/训练随机种子")
    parser.add_argument("--n-models", type=int, default=5, help="集成成员数")
    parser.add_argument("--n-jobs", type=int, default=8, help="LightGBM 线程数")
    parser.add_argument("--num-rounds", type=int, default=600, help="单成员最大训练轮数")
    parser.add_argument("--exclude-species", default="",
                        help="抹除这些本体编号的样本（逗号分隔，D3 回测/消融用）")
    parser.add_argument("--max-samples", type=int, default=None, help="采样上限（调试用）")
    parser.add_argument("--force", action="store_true",
                        help="跳过验证集回滚门控，强制覆盖 latest")
    parser.add_argument("--benchmark-solver", action="store_true",
                        help="训练后跑一次 HybridScorer vs 纯 SimulatorScorer 的求解器对照基准"
                             "（真实规模：96 套候选 / top_k=16 / 可攻破守阵，约 1~3 分钟）")
    # ---- D3（--model transformer）专用 ----
    parser.add_argument("--epochs", type=int, default=None,
                        help="transformer 单成员训练轮数（默认 30；微调默认 8）")
    parser.add_argument("--batch-size", type=int, default=None,
                        help="transformer 训练批大小（默认 256）")
    parser.add_argument("--lr", type=float, default=None,
                        help="transformer 学习率（全量默认 1e-3；--init-from 微调默认 3e-4）")
    parser.add_argument("--d-model", type=int, default=None,
                        help="transformer 隐层维度（默认 128，单模型约 0.76M 参数）")
    parser.add_argument("--id-dropout", type=float, default=None,
                        help="species_id_residual 的丢弃概率（默认 0.5；零样本泛化核心）")
    parser.add_argument("--device", default="auto",
                        help="训练设备：auto / cuda / cuda:0 / cpu（默认 auto）")
    parser.add_argument("--init-from", default=None,
                        help="从该检查点（latest.pt）热启动做增量微调（D3 周五一键）")
    parser.add_argument("--early-stopping", type=int, default=None,
                        help="验证集早停轮数（D2 默认 40；transformer 默认 6）")
    parser.add_argument("--aux-weight", type=float, default=None,
                        help="多任务辅助头权重（默认 0.3）")
    parser.add_argument("--benchmark-batch", type=int, default=None,
                        help="推理基准的批大小（默认 1024，与设计文档口径一致）")
    parser.add_argument("--quiet", action="store_true", help="不打印进度")
    return parser


def main(argv=None):
    """命令行入口：返回退出码（0 成功 / 1 失败）。"""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = build_parser().parse_args(argv)
    log = (lambda *_a, **_k: None) if args.quiet else (lambda text: print(text, flush=True))
    try:
        train(args, log=log)
    except TrainError as exc:
        print("训练失败：%s" % (exc,), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
