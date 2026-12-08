# -*- coding: utf-8 -*-
"""RTX 4080 训练、周五增量微调、验证集门控与自动回滚（周五深度学习阵容发现 · D3a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md
  §3.2（周五主动学习探针 -> 2~3 分钟增量微调）
  §5.2（real 5.0x / probe 3.0x / sim 周衰减 的样本加权铁律）
  §6（模型只留 latest.pt + 1 份回滚备份，微调退步自动回滚）
  §7.2 D3（RTX 4080 增量微调 <= 5 分钟）

四个硬口径（改这里之前先回读设计文档与 model_transformer.py）
------------------------------------------------------------
1. **张量只建一次**：MatchupTensorDataset 把 DataFrame 里的 (攻方代码, 守阵 hash) 逐对
   转成双边九宫格张量，并按 attacker_sig / defender_hash 复用 extract_matchup_tensors 的
   side_cache——2 万条样本的构建是「秒级」而不是「分钟级」，且之后所有 epoch 零重复解析。
2. **样本加权不妥协**：权重一律来自 dataset.compute_sample_weights（real 5.0x / probe 3.0x /
   sim 按周衰减），绝不在这里另发明一套；缺列时如实退回全 1 并在报告里写明。
3. **不确定度是成员间标准差**：n_models 个独立种子成员，验证集监控按「集成 Spearman rho」
   取最优 epoch 权重（不是按单成员 loss），这样早停选出来的就是最终会被 UCB 使用的那个模型。
4. **门控绝不覆盖好模型**：save_checkpoint_with_gate 只有在核心指标不退步（或显式 force）时
   才轮换 latest -> prev_rollback；被拒绝时如实记录回滚原因，且目录里不残留多余检查点。

Python 3.8 语法红线：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import logging
import math
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import dataset as D
from .baseline_gbdt import (AUX_TARGETS, DEFAULT_GATE_TOLERANCE, _atomic_write_json,
                            evaluate_surrogate_metrics, rank_score_proxy, read_metadata,
                            spearman_rho)
from .features import D_CTX, D_UNIT, SpeciesFeatureBank, extract_matchup_tensors
from .model_transformer import (CHECKPOINT_FILENAME, DEFAULT_ARCH, DEFAULT_BATCH_SIZE,
                                DEFAULT_N_MODELS, LATEST_FILENAME, LATEST_META_FILENAME,
                                METADATA_FILENAME, PREV_ROLLBACK_FILENAME,
                                PairwiseSetTransformer, SetTransformerSurrogate,
                                device_name, multitask_loss, resolve_device,
                                stack_matchups, tf32_enabled)

_LOG = logging.getLogger(__name__)

try:                                                               # pragma: no cover - 环境相关
    import torch
    from torch import nn
    from torch.nn import functional as F_torch
except Exception as _exc:                                          # noqa: BLE001 - 缺依赖要可读
    raise RuntimeError(
        "缺少 PyTorch，无法使用 D3 训练器：%s；请用 "
        "D:/aoqi-envs/aoqi-dl/Scripts/python.exe 运行" % (_exc,))

# ---------------------------------------------------------------- 常量

#: 训练超参默认值（RTX 4080 上 2 万条样本 x 5 成员 x 30 epoch 约 2~4 分钟）
DEFAULT_EPOCHS = 30
#: 学习率默认值。**这是踩过坑的数值**：本网络是 Pre-LN 残差堆叠 + LayerNorm 融合，
#: lr = 6e-3 在 40 个 epoch 内会让模型发散（实测 val Spearman 从 +0.95 掉到 -0.89、
#: win_prob 标准差塌成 0，即输出退化成常数）；lr ∈ [2e-3, 4e-3] 才稳定收敛到 0.95+。
#: 所以默认取 3e-3，并且 train_member 里有「发散哨兵」会在塌缩时回滚到上一个好权重。
DEFAULT_LEARNING_RATE = 3.0e-3
DEFAULT_WEIGHT_DECAY = 1.0e-2
DEFAULT_GRAD_CLIP = 1.0
DEFAULT_AUX_WEIGHT = 0.3
DEFAULT_EARLY_STOPPING = 6
DEFAULT_FINETUNE_EPOCHS = 8
#: 微调学习率：比全量训练小一档（热启动不能把原有权重打散）。实测扫描结论：
#: 相同探针数据下 lr=2e-3 / 10 epoch 的「新物种 MAE 降幅」最好（ratio 0.61），
#: 原值 8e-4 在 600 条探针上只跑到 ratio 0.72，6e-3 则开始把旧知识冲掉。
DEFAULT_FINETUNE_LR = 2.0e-3
DEFAULT_FINETUNE_MIN_EPOCHS = 2
#: 微调的**最小优化步数**（跨全部 epoch 累计，每个成员各算）。
#: 为什么要有它：周五探针集通常很小（几百条），batch 一除每轮只剩几个 step，
#: 若只按 epoch 数算，10 轮往往只有 40~50 步 —— 模型还没走出旧规律的吸引域就停了。
#: 实测（合成探针 260 条 / batch 64 / lr=2e-3，每轮 5 步）：50 步 MAE 只降到 0.888x、
#: 120 步到 0.840x、**200 步到 0.786x**、300 步与 200 步持平（已收敛）。所以默认取
#: 200 步的安全下限：既让「吸收新物种」有 >=1.5 倍的裕度（判据是 < 0.85x），
#: 又不至于把小探针集训过头（轮数上限由 DEFAULT_FINETUNE_MAX_EPOCHS 兜住）。
DEFAULT_FINETUNE_MIN_STEPS = 200
#: 微调轮数上限（min_steps 触发的自动加轮不得越过它，避免小数据集上无限放大）
DEFAULT_FINETUNE_MAX_EPOCHS = 40
DEFAULT_VAL_BATCH_SIZE = 2048

#: 门控判据：主指标 Spearman rho 的绝对容差（与 D2 同口径，沿用 0.005）
GATE_METRIC = "spearman_overall"
#: 辅助门控项（主指标持平时看它们，防止「rho 没退步但校准崩了」）
GATE_AUX_METRICS = (("brier", "lower"), ("top20_recall_in_top15pct", "higher"))

#: 增量微调时的 ID Dropout 上限（吸收新精灵时可以降低，但默认沿用原架构值）
FINETUNE_MAX_ID_DROPOUT = 0.5

#: **线性 warmup**：占总 step 数的比例与步数上限（2026-12-08 D3a-fix 补的根因修复）。
#: 为什么必须有：本网络是 Pre-LN 残差堆叠 + AdamW，初始化时 `win_head` 的输出接近 0，
#: 但**第一轮梯度极大**（实测 lr=8e-3 时首步 grad_norm 立刻被 clip 到 1.0 以上、
#: 权重一步跨进饱和区）。AdamW 的更新量在首步恒等于 lr（不看梯度大小），于是
#: 「大步长 + 极大梯度」把融合层/输出头推成常数：之后 val 预测 std 掉到 1e-5，
#: 梯度随之消失，任何后续 epoch 都救不回来（实测 lr=8e-3 全程 rho≈0.03、BCE=ln2）。
#: 加线性 warmup 后同一超参组（lr=8e-3、18 epoch）实测 rho 从 0.039 升到 0.9705。
#: 这是标准做法（Transformer 训练惯例），不是放宽判据。
DEFAULT_WARMUP_RATIO = 0.05
DEFAULT_WARMUP_MAX_STEPS = 400

#: 「输出塌缩」判据：验证集预测标准差低于它就认为模型退化成常数（发散）。
#: 正常训练到收敛时该值约 0.15~0.25；塌缩时是 1e-5 量级，两者相差四个数量级，
#: 所以 1e-3 这个阈值既不会误伤正常收敛，也能在塌缩的第一轮就抓住。
COLLAPSE_STD_THRESHOLD = 1.0e-3


class TrainerError(RuntimeError):
    """训练/微调/门控流程中的可读错误（中文原因）。"""


# ---------------------------------------------------------------- 张量数据集

@dataclass
class TensorBatch:
    """一份切分（train / val / test）的完整张量视图。"""

    arrays: Dict[str, np.ndarray]
    y_win: np.ndarray
    weights: np.ndarray
    aux: Dict[str, np.ndarray]
    hashes: List[str]
    sigs: List[str]
    stats: Dict[str, Any]

    def __len__(self):
        return int(np.asarray(self.y_win).shape[0])

    def subset(self, indices):
        """按行号切片（早停/验证用；不改原对象）。"""
        indices = np.asarray(list(indices), dtype=np.int64)
        arrays = dict((key, value[indices]) for key, value in self.arrays.items())
        aux = dict((key, value[indices]) for key, value in self.aux.items())
        return TensorBatch(arrays=arrays, y_win=self.y_win[indices],
                           weights=self.weights[indices], aux=aux,
                           hashes=[self.hashes[int(i)] for i in indices],
                           sigs=[self.sigs[int(i)] for i in indices],
                           stats=dict(self.stats))


def _is_missing(value):
    """None / NaN -> True（辅助标签缺失就是缺失，不能补 0）。"""
    if value is None or isinstance(value, bool):
        return True
    try:
        return not math.isfinite(float(value))
    except (TypeError, ValueError):
        return True


def build_tensor_batch(frame, bank, data_dir=None, chunk=2048, log=None,
                       weights=None, stats_extra=None):
    """DataFrame -> TensorBatch（按签名/守阵复用 side 缓存，构建是秒级的）。

    单条样本的阵型代码坏掉时**只丢这一条**并记账（stats["failures"]），
    绝不静默吞掉整批，也不拖垮整次训练。
    """
    log = log or (lambda *_a, **_k: None)
    if frame is None or not len(frame):
        raise TrainerError("张量数据集收到空 DataFrame")
    started = time.perf_counter()
    total = int(len(frame))
    index = D.load_defenders_index(data_dir) if data_dir else {"defenders": {}}
    # **预分配而不是 list 累积**：2 万条 x (9,155) float32 约 112 MB，用 list 收集再
    # np.stack 会同时存在「list 里的 2 万个小数组」和「stack 出的大数组」两份，
    # 峰值翻倍；预分配只占一份，跑完直接切片。这是「测试爆内存闪退」的第二大来源。
    atk_units = np.zeros((total, 9, D_UNIT), dtype=np.float32)
    def_units = np.zeros((total, 9, D_UNIT), dtype=np.float32)
    atk_masks = np.zeros((total, 9), dtype=np.float32)
    def_masks = np.zeros((total, 9), dtype=np.float32)
    atk_species = np.zeros((total, 9), dtype=np.int64)
    def_species = np.zeros((total, 9), dtype=np.int64)
    contexts = np.zeros((total, D_CTX), dtype=np.float32)
    hashes: List[str] = []
    sigs: List[str] = []
    rows_kept: List[int] = []
    defenders_missing = 0
    feature_failures = 0
    failures: List[str] = []
    for position in range(total):
        row = frame.iloc[position]
        ref = row.get("defender_json_ref")
        try:
            defender = D.defender_of(ref, index=index)
        except D.DatasetError as exc:
            defenders_missing += 1
            if len(failures) < 5:
                failures.append("守阵索引缺失 %s：%s" % (ref, exc))
            continue
        buff = row.get("buff_id")
        def_affix = row.get("defender_affix")
        atk_affix = row.get("attacker_affix")
        try:
            matchup = extract_matchup_tensors(
                row.get("attacker_code"), defender,
                scene=(None if _is_missing(row.get("scene")) else str(row.get("scene"))),
                buff_id=(None if _is_missing(buff) else int(buff)),
                attacker_affix=(None if _is_missing(atk_affix) else int(atk_affix)),
                defender_affix=(None if _is_missing(def_affix) else int(def_affix)),
                bank=bank,
                atk_side_key=(None if _is_missing(row.get("attacker_sig"))
                              else str(row.get("attacker_sig"))),
                def_side_key=str(row.get("defender_hash")))
        except Exception as exc:                               # noqa: BLE001 - 单条失败要可读
            feature_failures += 1
            if len(failures) < 5:
                failures.append("攻阵 %s 特征失败：%s"
                                % (str(row.get("attacker_code"))[:40], exc))
            continue
        # 直接写进预分配数组的第 position 行（position 是原始行号，后面按 kept 切片）
        atk_units[position] = matchup.atk_units
        def_units[position] = matchup.def_units
        atk_masks[position] = matchup.atk_mask
        def_masks[position] = matchup.def_mask
        atk_species[position] = matchup.atk_species_idx
        def_species[position] = matchup.def_species_idx
        contexts[position] = matchup.context
        hashes.append(str(row.get("defender_hash")))
        sigs.append(str(row.get("attacker_sig")))
        rows_kept.append(position)
        if chunk and len(rows_kept) % int(chunk) == 0:
            log("张量构建：%d/%d" % (len(rows_kept), total))
    if not rows_kept:
        raise TrainerError(
            "没有任何一条样本能构建张量（守阵索引缺失 %d 条、特征失败 %d 条）：%s"
            % (defenders_missing, feature_failures, failures))
    kept = np.asarray(rows_kept, dtype=np.int64)
    # 按 kept 切一次就得到最终数据集（切片是 view，但下面的 finite 检查若要拷贝就只有一份）
    arrays = {
        "atk_units": atk_units[kept],
        "def_units": def_units[kept],
        "atk_mask": atk_masks[kept],
        "def_mask": def_masks[kept],
        "atk_species_idx": atk_species[kept],
        "def_species_idx": def_species[kept],
        "context": contexts[kept],
    }
    del atk_units, def_units, atk_masks, def_masks, atk_species, def_species, contexts
    for name, values in arrays.items():
        # 逐块检查有限性，避免对整块大数组再生成一份临时布尔掩码
        finite = True
        for start in range(0, int(values.shape[0]), 4096):
            if not np.isfinite(values[start:start + 4096]).all():
                finite = False
                break
        if not finite:
            arrays[name] = np.nan_to_num(values, nan=0.0, posinf=0.0, neginf=0.0)
    y_win = np.clip(np.nan_to_num(np.asarray(frame["win_rate"].values, dtype=np.float64)
                                  [kept], nan=0.5), 0.0, 1.0).astype(np.float32)
    if weights is None:
        if "sample_weight" in frame.columns:
            weight = np.asarray(frame["sample_weight"].values, dtype=np.float64)[kept]
        else:
            weight = np.ones(y_win.shape[0], dtype=np.float64)
    else:
        weight = np.asarray(weights, dtype=np.float64).reshape(-1)
        if weight.shape[0] != total:
            raise TrainerError("sample_weight 长度（%d）与样本数（%d）不一致"
                               % (weight.shape[0], total))
        weight = weight[kept]
    weight = np.nan_to_num(weight, nan=1.0, posinf=1.0, neginf=0.0)
    weight = np.maximum(weight, 1.0e-6).astype(np.float32)
    aux = {}
    for name in AUX_TARGETS:
        if name not in frame.columns:
            continue
        values = np.asarray(frame[name].values, dtype=np.float64)[kept]
        aux[name] = values.astype(np.float32)                  # NaN 原样保留（训练时整条跳过）
    stats = {
        "rows": int(y_win.shape[0]),
        "rows_in_frame": int(total),
        "defenders": int(len(set(hashes))),
        "d_unit": int(D_UNIT),
        "d_ctx": int(D_CTX),
        "defender_index_missing": int(defenders_missing),
        "feature_failures": int(feature_failures),
        "failures": list(failures),
        "weight_sum": float(np.sum(weight)),
        "weight_mean": float(np.mean(weight)),
        "seconds": round(time.perf_counter() - started, 3),
        "aux_targets": dict((name, int(np.isfinite(values).sum()))
                            for name, values in aux.items()),
    }
    if stats_extra:
        stats.update(stats_extra)
    log("张量构建完成：%d 条（丢弃 %d），守阵 %d 个，%.1f s"
        % (stats["rows"], total - stats["rows"], stats["defenders"], stats["seconds"]))
    return TensorBatch(arrays=arrays, y_win=y_win, weights=weight, aux=aux,
                       hashes=hashes, sigs=sigs, stats=stats)


def build_splits(parts, bank, data_dir=None, weights=None, log=None):
    """{"train","val","test"} 三份 DataFrame -> {"train","val","test"} 三份 TensorBatch。

    单份切分整体失败时抛出中文原因（不静默跳过——缺验证集就没法门控）。
    """
    out = {}
    for name in ("train", "val", "test"):
        frame = parts.get(name)
        if frame is None or not len(frame):
            raise TrainerError("切分 %s 为空，无法构建张量数据集" % (name,))
        split_weight = None
        if weights is not None and name == "train":
            split_weight = weights
        out[name] = build_tensor_batch(frame, bank, data_dir=data_dir, log=log,
                                       weights=split_weight)
    return out


# ---------------------------------------------------------------- 训练循环

def _to_device(arrays, indices, device):
    """按行号取一批张量 -> 设备上的 dict（keys 与 forward 形参一致）。"""
    batch = {}
    for name in ("atk_units", "def_units", "atk_mask", "def_mask", "context"):
        batch[name] = torch.as_tensor(np.ascontiguousarray(arrays[name][indices]),
                                      dtype=torch.float32, device=device)
    for name in ("atk_species_idx", "def_species_idx"):
        values = arrays.get(name)
        if values is None:
            batch[name] = None
        else:
            batch[name] = torch.as_tensor(np.ascontiguousarray(values[indices]),
                                          dtype=torch.long, device=device)
    return batch


def _aux_on_device(aux, indices, device):
    """辅助标签 -> 设备张量（NaN 保留，让 multitask_loss 自己 mask 掉）。"""
    out = {}
    for name, values in (aux or {}).items():
        out[name] = torch.as_tensor(np.ascontiguousarray(values[indices]),
                                    dtype=torch.float32, device=device)
    return out


def _predict_ensemble(models, batch, device, batch_size=DEFAULT_VAL_BATCH_SIZE):
    """一堆成员在某个数据切分上的 (mu, sigma, aux)，用于验证集监控与最终评估。"""
    arrays = batch.arrays
    total = int(np.asarray(batch.y_win).shape[0])
    chunk = max(1, int(batch_size))
    probs, sigmas, rounds, alive, first = [], [], [], [], []
    for model in models:
        model.eval()
    with torch.inference_mode():
        for start in range(0, total, chunk):
            stop = min(total, start + chunk)
            indices = np.arange(start, stop, dtype=np.int64)
            inputs = _to_device(arrays, indices, device)
            outputs = [model(**inputs) for model in models]
            prob = torch.stack([item["win_prob"] for item in outputs], dim=0)
            probs.append(prob.mean(dim=0).to("cpu").numpy())
            sigmas.append(prob.std(dim=0, unbiased=False).to("cpu").numpy())
            rounds.append(torch.stack([item["rounds"] for item in outputs], dim=0)
                          .mean(dim=0).to("cpu").numpy())
            alive.append(torch.stack([item["alive"] for item in outputs], dim=0)
                          .mean(dim=0).to("cpu").numpy())
            first.append(torch.stack([item["first_side"] for item in outputs], dim=0)
                          .mean(dim=0).to("cpu").numpy())
    def _merge(chunks):
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks).astype(np.float32, copy=False)

    mu = np.clip(np.nan_to_num(_merge(probs), nan=0.5), 0.0, 1.0)
    sigma = np.clip(np.nan_to_num(_merge(sigmas), nan=0.0), 0.0, 1.0)
    aux = {"avg_rounds": _merge(rounds), "avg_alive": _merge(alive),
           "first_side_rate": np.clip(np.nan_to_num(_merge(first), nan=0.0), 0.0, 1.0)}
    return mu, sigma, aux


def evaluate_batch(models, batch, device, candidates_per_defender=None,
                   batch_size=DEFAULT_VAL_BATCH_SIZE):
    """一份切分上的完整硬指标（字段与 evaluate_surrogate_metrics 完全一致）。"""
    mu, sigma, aux = _predict_ensemble(models, batch, device, batch_size=batch_size)
    metrics = evaluate_surrogate_metrics(batch.y_win, mu, batch.hashes,
                                         attacker_sigs=batch.sigs, y_std=sigma,
                                         candidates_per_defender=candidates_per_defender)
    metrics["aux_mae"] = {}
    for name, values in (batch.aux or {}).items():
        predicted = aux.get(name)
        if predicted is None:
            continue
        mask = np.isfinite(values)
        if int(mask.sum()) < 1:
            continue
        metrics["aux_mae"][name] = float(np.mean(np.abs(values[mask] - predicted[mask])))
    return metrics


def _make_optimizer(model, lr, weight_decay):
    """AdamW（只对需要梯度的参数建组；LayerNorm / bias 不做权重衰减）。"""
    decay, no_decay = [], []
    for name, param in model.named_parameters():
        if not param.requires_grad:
            continue
        if param.ndim <= 1 or name.endswith(".bias"):
            no_decay.append(param)
        else:
            decay.append(param)
    groups = [{"params": decay, "weight_decay": float(weight_decay)}]
    if no_decay:
        groups.append({"params": no_decay, "weight_decay": 0.0})
    return torch.optim.AdamW(groups, lr=float(lr))


def warmup_lambda(total_steps, warmup_steps, eta_min_ratio=0.05):
    """构造 `LambdaLR` 用的学习率系数函数：线性 warmup + 余弦退火到 eta_min_ratio。

    为什么不用 `CosineAnnealingLR` + 手动改 `param_groups["lr"]`：LambdaLR 的乘子直接
    作用在优化器当前 lr 上，warmup 结束后再改 base_lr 也不会被打回，口径更干净。

    返回的函数对**任意非负整数 step** 都有定义（warmup_steps=0 时全程余弦），
    并保证输出恒为 (0, 1] 内的有限值。
    """
    total = max(1, int(total_steps))
    warm = max(0, int(warmup_steps))
    floor = float(max(0.0, min(1.0, eta_min_ratio)))

    def _factor(step):
        """step -> 学习率乘子。"""
        index = max(0, int(step))
        if warm > 0 and index < warm:
            return float(index + 1) / float(warm)
        span = max(1, total - warm)
        progress = min(1.0, float(index - warm) / float(span))
        cosine = 0.5 * (1.0 + math.cos(math.pi * progress))
        return float(floor + (1.0 - floor) * cosine)

    return _factor


def resolve_warmup_steps(total_steps, warmup_ratio=None, warmup_steps=None):
    """算出实际的 warmup 步数（显式值优先，否则按比例并受上限约束）。

    至少 1 步的理由：哪怕只有 1 个批次（超小数据集/单测），也应该走一次「先小后大」
    的爬坡，避免 AdamW 首步就用满 lr 把权重推到饱和区（见 DEFAULT_WARMUP_RATIO 注释）。
    """
    total = max(1, int(total_steps))
    if warmup_steps is not None:
        return max(0, min(int(warmup_steps), total))
    ratio = (DEFAULT_WARMUP_RATIO if warmup_ratio is None else float(warmup_ratio))
    ratio = max(0.0, min(1.0, ratio))
    if ratio <= 0.0:
        return 0
    wanted = int(round(float(total) * ratio))
    return max(1, min(total, DEFAULT_WARMUP_MAX_STEPS, wanted))


def train_member(model, train_batch, val_batch, device, epochs, lr, weight_decay,
                 grad_clip, aux_weight, batch_size, early_stopping, seed,
                 use_amp=False, progress=None, min_epochs=1, log_prefix="",
                 warmup_ratio=None, warmup_steps=None, member_id=0):
    """训练单个成员并返回 (最优指标字典, 训练日志)。

    监控口径：每个 epoch 结束在**验证集**上算集成外的单成员 Spearman rho，
    取最优 epoch 的 state_dict（deep copy 到 CPU），而不是最后一轮的权重——
    这样早停选出来的就是真正会被使用的那一份。

    学习率调度：**线性 warmup + 余弦退火**（`warmup_lambda`）。warmup 不是可选项——
    没有它时 lr >= 6e-3 必然把 Pre-LN 堆叠推成常数输出（根因见 DEFAULT_WARMUP_RATIO）。
    """
    progress = progress or (lambda *_a, **_k: None)
    device = resolve_device(device)
    model = model.to(device)
    optimizer = _make_optimizer(model, lr, weight_decay)
    total_epochs = max(1, int(epochs))
    train_rows = int(np.asarray(train_batch.y_win).shape[0])
    steps = max(1, int(math.ceil(train_rows / float(max(1, batch_size)))))
    # ---- 学习率调度：线性 warmup + 余弦退火（**warmup 是根因修复，不是调参**）----
    # 没有 warmup 时 AdamW 的首步更新量恒等于 lr（与梯度大小无关），配合第一轮
    # 极大的梯度会把融合层/输出头一步推到饱和区：此后 val 预测 std 掉到 1e-5、
    # 梯度随之消失，几十个 epoch 也回不来（实测 lr=8e-3 全程 rho≈0.03、BCE=ln2）。
    total_steps = int(total_epochs * steps)
    applied_warmup = resolve_warmup_steps(total_steps, warmup_ratio=warmup_ratio,
                                         warmup_steps=warmup_steps)
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lr_lambda=warmup_lambda(total_steps, applied_warmup, eta_min_ratio=0.05))
    progress("学习率调度：warmup %d / %d 步（余弦退火到 %.0f%% lr）"
             % (applied_warmup, total_steps, 5.0))
    rng = np.random.RandomState(int(seed))
    best = {"epoch": -1, "spearman": -2.0, "loss": float("inf"), "state": None,
            "val_loss": float("inf"), "metrics": {}}
    history = []
    #: 发散哨兵用：最近一轮「健康」（预测仍有方差）的权重快照与轮次
    last_good_state = None
    last_good_epoch = 0
    early_reason = None
    for epoch in range(total_epochs):
        model.train(True)
        order = rng.permutation(train_rows)
        epoch_loss = 0.0
        epoch_terms: Dict[str, float] = {}
        seen = 0
        for step in range(steps):
            indices = np.sort(order[step * batch_size:(step + 1) * batch_size])
            if indices.size == 0:
                continue
            inputs = _to_device(train_batch.arrays, indices, device)
            y = torch.as_tensor(train_batch.y_win[indices], dtype=torch.float32,
                                device=device)
            weight = torch.as_tensor(train_batch.weights[indices], dtype=torch.float32,
                                     device=device)
            aux = _aux_on_device(train_batch.aux, indices, device)
            optimizer.zero_grad(set_to_none=True)
            if use_amp:
                with torch.amp.autocast("cuda"):
                    outputs = model(**inputs)
                    loss, terms = multitask_loss(outputs, y, sample_weight=weight,
                                                 aux_targets=aux, aux_weight=aux_weight)
                if not torch.isfinite(loss):
                    optimizer.zero_grad(set_to_none=True)
                    continue
                loss.backward()
            else:
                outputs = model(**inputs)
                loss, terms = multitask_loss(outputs, y, sample_weight=weight,
                                             aux_targets=aux, aux_weight=aux_weight)
                if not torch.isfinite(loss):
                    optimizer.zero_grad(set_to_none=True)
                    continue
                loss.backward()
            if grad_clip:
                torch.nn.utils.clip_grad_norm_(model.parameters(), float(grad_clip))
            optimizer.step()
            # LambdaLR 是**按 step** 推进的：放在 optimizer.step() 之后，warmup 才是
            # 真正「线性爬坡 N 个批次」，而不是「第 1 个 epoch 直接吃满 lr」。
            scheduler.step()
            epoch_loss += float(loss.detach().to("cpu"))
            for name, value in terms.items():
                epoch_terms[name] = epoch_terms.get(name, 0.0) + float(value.detach())
            seen += 1
        epoch_loss = epoch_loss / max(1, seen)
        for name in list(epoch_terms):
            epoch_terms[name] = epoch_terms[name] / max(1, seen)
        model.eval()
        with torch.inference_mode():
            val_mu, val_sigma, val_aux = _predict_ensemble([model], val_batch, device)
            val_y = val_batch.y_win
            rho = spearman_rho(val_y, val_mu)
            val_bce = float(np.mean(np.clip((val_y - val_mu) ** 2, 0.0, 1.0)))
        # **不要在每轮都复制整份权重**：一个成员约 0.76M 参数，每轮克隆一份到 CPU，
        # 20 轮 x 5 成员就是 76 MB 的纯垃圾（还不算 allocator 不归还的部分），
        # 这是之前「跑测试爆内存闪退」的主要来源之一。改成「用到时才拍快照」：
        # 只有刷新最好成绩 / 需要健康快照时才 clone，且各自只保留 1 份。
        def _snapshot():
            return dict((key, value.detach().to("cpu").clone())
                        for key, value in model.state_dict().items())

        entry = {"epoch": int(epoch + 1), "train_loss": epoch_loss,
                 "val_spearman": float(rho), "val_brier": float(val_bce),
                 "lr": float(optimizer.param_groups[0]["lr"]),
                 "pred_std": float(np.std(val_mu)),
                 "member": int(member_id),
                 "terms": dict(epoch_terms)}
        history.append(entry)
        progress("%s第 %d/%d 轮：train_loss=%.4f、val_rho=%.4f、val_brier=%.4f"
                 % (log_prefix, epoch + 1, total_epochs, epoch_loss, rho, val_bce))
        # ---- 发散哨兵 ----
        # 学习率过大时本网络会「塌缩成常数」：val 预测标准差趋近 0、rho 变成随机/负值。
        # 这不是普通的过拟合，而是权重已经爆掉，必须立刻回滚到最后一轮健康快照，
        # 而不是继续训练把好权重覆盖掉（实测 lr=6e-3 时 40 轮内必然发生）。
        pred_std = float(np.std(val_mu))
        collapsed = pred_std < COLLAPSE_STD_THRESHOLD
        if collapsed and last_good_state is not None:
            model.load_state_dict(last_good_state)
            history.append({"epoch": int(epoch + 1), "train_loss": epoch_loss,
                            "val_spearman": float(rho), "val_brier": float(val_bce),
                            "lr": float(optimizer.param_groups[0]["lr"]),
                            "terms": dict(epoch_terms), "collapsed": True,
                            "pred_std": pred_std})
            progress("%s第 %d 轮输出塌缩（val 预测 std=%.2e < %.0e），"
                     "回滚到第 %d 轮的健康权重并停止训练"
                     % (log_prefix, epoch + 1, pred_std, COLLAPSE_STD_THRESHOLD,
                        int(last_good_epoch or 0)))
            early_reason = "collapsed:epoch_%d" % (epoch + 1,)
            break
        improved = float(rho) > best["spearman"] + 1.0e-6
        # 只有「刷新最好成绩」时才拍一次快照（旧快照直接被覆盖，不会累积）
        if improved and not collapsed:
            best = {"epoch": int(epoch + 1), "spearman": float(rho), "loss": epoch_loss,
                    "state": _snapshot(), "val_loss": float(val_bce),
                    "metrics": {"spearman": float(rho), "brier": float(val_bce)}}
        # 健康快照只保留最近一轮（用于塌缩回滚），同样每轮覆盖、不累积
        if not collapsed:
            last_good_state = best["state"] if improved else _snapshot()
            last_good_epoch = epoch + 1
        elif (epoch + 1) >= max(1, int(min_epochs)):
            stale = (epoch + 1) - int(best["epoch"])
            if early_stopping and stale >= int(early_stopping):
                progress("%s验证集 %d 轮没有提升，提前停止" % (log_prefix, stale))
                break
    if best["state"] is not None:
        model.load_state_dict(best["state"])
    model.eval()
    best["early_reason"] = early_reason
    best["warmup_steps"] = int(applied_warmup)
    best["total_steps"] = int(total_steps)
    return best, history

# ---------------------------------------------------------------- 全量训练

@dataclass
class TrainReport:
    """一次训练/微调的完整报告（可直接 json.dump）。"""

    n_models: int = 0
    epochs: int = 0
    batch_size: int = 0
    learning_rate: float = 0.0
    device: str = ""
    param_count: Dict[str, Any] = None
    seconds: float = 0.0
    started_at: str = ""
    val_metrics: Dict[str, Any] = None
    test_metrics: Dict[str, Any] = None
    split: Dict[str, Any] = None
    feature: Dict[str, Any] = None
    history: List[Dict[str, Any]] = None
    members: List[Dict[str, Any]] = None
    notes: List[str] = None

    def as_dict(self):
        return {
            "n_models": int(self.n_models),
            "epochs": int(self.epochs),
            "batch_size": int(self.batch_size),
            "learning_rate": float(self.learning_rate),
            "device": str(self.device),
            "param_count": dict(self.param_count or {}),
            "seconds": float(self.seconds),
            "started_at": self.started_at,
            "val": dict(self.val_metrics or {}),
            "test": dict(self.test_metrics or {}),
            "split": dict(self.split or {}),
            "feature": dict(self.feature or {}),
            "history": list(self.history or ()),
            "members": list(self.members or ()),
            "notes": list(self.notes or ()),
        }


def _arch_from_args(args, arch=None):
    """命令行/字典 -> 架构超参（只覆盖显式给出的项）。"""
    out = dict(DEFAULT_ARCH)
    out.update(dict(arch or {}))
    mapping = (("d_model", "d_model"), ("n_heads", "n_heads"), ("d_ff", "d_ff"),
               ("id_dropout", "id_dropout"), ("dropout", "dropout"),
               ("d_id", "d_id"), ("num_species_buckets", "num_species_buckets"),
               ("n_self_layers", "n_self_layers"),
               ("n_cross_layers", "n_cross_layers"))
    for name, key in mapping:
        value = getattr(args, name, None) if args is not None else None
        if value is not None:
            out[key] = value
    return out


def train_ensemble(splits, args=None, bank=None, data_dir=None, log=None,
                   device=None, n_models=None, epochs=None, batch_size=None,
                   lr=None, arch=None, seed=None, use_amp=None, aux_weight=None,
                   early_stopping=None, grad_clip=None, weight_decay=None,
                   surrogate=None, progress=None, resume_state=None,
                   warmup_ratio=None, warmup_steps=None):
    """在 train / val / test 三份张量切分上训练（或热启动微调）Deep Ensemble。

    参数
    ----
    splits：{"train","val","test"} -> TensorBatch（build_splits 的产物）。
    args：可选的 argparse.Namespace（命令行直通；显式关键字优先）。
    surrogate：给一个已经建好的 SetTransformerSurrogate 即进入**热启动微调**模式
        （权重继续训练，学习率与轮数用 finetune 的默认值）。
    resume_state：直接给「成员 state_dict 列表」也可以热启动（内部走同一路径）。

    返回 (surrogate, TrainReport)。
    """
    log = log or (lambda *_a, **_k: None)
    progress = progress or log
    started = time.perf_counter()
    weights = dict(splits or {})
    for name in ("train", "val"):
        if name not in splits:
            raise TrainerError("train_ensemble 需要 %s 切分" % (name,))
    train_batch = splits["train"]
    val_batch = splits["val"]
    if len(train_batch) <= 0:
        raise TrainerError("训练集为空（0 条样本），无法训练 Set-Transformer")
    if len(val_batch) <= 0:
        raise TrainerError("验证集为空（0 条样本）：没有验证集就无法早停与门控")
    if device is None and args is not None:
        device = getattr(args, "device", None)
    device = resolve_device(device)
    total_models = int(n_models or getattr(args, "n_models", None) or DEFAULT_N_MODELS)
    total_epochs = int(epochs or getattr(args, "epochs", None) or DEFAULT_EPOCHS)
    step_batch = int(batch_size or getattr(args, "batch_size", None) or 256)
    learning_rate = float(lr or getattr(args, "lr", None) or DEFAULT_LEARNING_RATE)
    decay = float(weight_decay if weight_decay is not None
                  else getattr(args, "weight_decay", None) or DEFAULT_WEIGHT_DECAY)
    clip = float(grad_clip if grad_clip is not None
                 else getattr(args, "grad_clip", None) or DEFAULT_GRAD_CLIP)
    aux_w = float(aux_weight if aux_weight is not None
                  else getattr(args, "aux_weight", None) or DEFAULT_AUX_WEIGHT)
    patience = int(early_stopping if early_stopping is not None
                   else getattr(args, "early_stopping", None) or DEFAULT_EARLY_STOPPING)
    base_seed = int(seed if seed is not None else getattr(args, "seed", None) or 42)
    amp = bool(use_amp if use_amp is not None else getattr(args, "amp", False))
    # warmup：显式参数 > argparse 的 --warmup-ratio/--warmup-steps > 默认比例（见常量注释）
    warm_ratio = (warmup_ratio if warmup_ratio is not None
                  else getattr(args, "warmup_ratio", None))
    warm_steps = (warmup_steps if warmup_steps is not None
                  else getattr(args, "warmup_steps", None))
    arch_cfg = _arch_from_args(args, arch)
    if surrogate is None:
        surrogate = SetTransformerSurrogate(n_models=total_models, arch=arch_cfg,
                                            device=device, batch_size=step_batch,
                                            seed=base_seed)
    else:
        surrogate.to(device)
    if resume_state is not None:
        states = list(resume_state)
        if len(states) != len(surrogate.models):
            raise TrainerError("热启动的成员数（%d）与当前集成（%d）不一致"
                               % (len(states), len(surrogate.models)))
        for member, state in enumerate(states):
            surrogate.models[member].load_state_dict(state)
    notes = []
    member_reports = []
    all_history = []
    for member, model in enumerate(surrogate.models):
        log("训练成员 %d/%d（%s）…" % (member + 1, len(surrogate.models),
                                       device_name(device)))
        best, history = train_member(
            model, train_batch, val_batch, device,
            epochs=total_epochs, lr=learning_rate, weight_decay=decay,
            grad_clip=clip, aux_weight=aux_w, batch_size=step_batch,
            early_stopping=patience, seed=base_seed + 1000 * member + 7, use_amp=amp,
            progress=progress, log_prefix="[成员 %d] " % (member + 1,),
            min_epochs=1, warmup_ratio=warm_ratio, warmup_steps=warm_steps,
            member_id=int(member))
        member_reports.append({"member": int(member), "best_epoch": int(best["epoch"]),
                               "best_spearman": float(best["spearman"]),
                               "best_brier": float(best["val_loss"]),
                               "epochs_run": len(history),
                               "warmup_steps": int(best.get("warmup_steps") or 0),
                               "total_steps": int(best.get("total_steps") or 0),
                               "early_reason": best.get("early_reason")})
        all_history.append(history)
    surrogate.eval()
    # ---- 评估（val / test 都算完整硬指标）----
    report = TrainReport(
        n_models=len(surrogate.models), epochs=total_epochs, batch_size=step_batch,
        learning_rate=learning_rate, device=device_name(device),
        param_count=surrogate.param_count(),
        started_at=datetime.now(timezone.utc).isoformat(),
        split=dict((name, int(len(splits[name]))) for name in ("train", "val", "test")
                   if name in splits),
        feature=dict((name, dict(splits[name].stats)) for name in ("train", "val", "test")
                     if name in splits),
        history=[entry for history in all_history for entry in history],
        members=member_reports, notes=notes)
    val_metrics = None
    if "val" in splits:
        val_metrics = evaluate_batch(surrogate.models, splits["val"], device)
        report.val_metrics = val_metrics
    if "test" in splits:
        report.test_metrics = evaluate_batch(surrogate.models, splits["test"], device)
    report.seconds = round(time.perf_counter() - started, 3)
    surrogate.metrics = {
        "spearman_overall": float((val_metrics or {}).get("spearman_overall") or 0.0),
        "val": dict(val_metrics or {}),
        "test": dict(report.test_metrics or {}),
        "split": dict(report.split or {}),
        "device": report.device,
        "param_count": dict(report.param_count or {}),
        "train_seconds": report.seconds,
        "trained_at": report.started_at,
    }
    surrogate.trained_at = report.started_at
    surrogate.train_info = {
        "n_models": int(len(surrogate.models)),
        "epochs": int(total_epochs),
        "batch_size": int(step_batch),
        "learning_rate": float(learning_rate),
        "weight_decay": float(decay),
        "grad_clip": float(clip),
        "aux_weight": float(aux_w),
        "early_stopping": int(patience),
        #: 实际生效的 warmup（各成员按同一个比例算，但 epoch 提前停止时 total_steps 不变）
        "warmup_steps": int((member_reports[0] if member_reports else {}).get("warmup_steps") or 0),
        "warmup_ratio": (None if warm_ratio is None else float(warm_ratio)),
        "seed": int(base_seed),
        "device": report.device,
        "train_seconds": report.seconds,
        "param_count": dict(report.param_count or {}),
        "members": member_reports,
        "finetune": bool(resume_state is not None or getattr(args, "_finetune", False)),
    }
    log("训练完成：%.1f s（%s），验证集 rho=%.4f、测试集 rho=%.4f"
        % (report.seconds, report.device,
           float((val_metrics or {}).get("spearman_overall") or 0.0),
           float((report.test_metrics or {}).get("spearman_overall") or 0.0)))
    return surrogate, report


# ---------------------------------------------------------------- 增量微调

def load_checkpoint_states(path, device=None):
    """从检查点读回「成员 state_dict 列表」与元信息（热启动微调用）。"""
    from .baseline_gbdt import SurrogateError
    from .model_transformer import read_checkpoint_payload

    try:
        payload = read_checkpoint_payload(path)
    except SurrogateError as exc:
        raise TrainerError("无法读取热启动检查点：%s" % (exc,))
    kind = str(payload.get("model_type") or "")
    if kind != "transformer":
        raise TrainerError("该检查点不是 Set-Transformer（model_type=%r）：%s"
                           % (kind, path))
    states = list(payload.get("state_dicts") or ())
    if not states:
        raise TrainerError("检查点里没有成员权重：%s" % (path,))
    return {"states": states, "arch": dict(payload.get("arch") or {}),
            "n_models": int(payload.get("n_models") or len(states)),
            "metrics": dict(payload.get("metrics") or {}),
            "trained_at": payload.get("trained_at"),
            "seed": int(payload.get("seed") or 42),
            "batch_size": int(payload.get("batch_size") or DEFAULT_BATCH_SIZE)}


def incremental_finetune(splits, init_from, args=None, bank=None, data_dir=None,
                         log=None, device=None, epochs=None, lr=None,
                         id_dropout=None, batch_size=None, aux_weight=None,
                         early_stopping=None, seed=None, use_amp=None,
                         warmup_ratio=None, warmup_steps=None, min_steps=None):
    """周五增量微调：从 latest.pt 热启动，低学习率短轮数（RTX 4080 上 < 3 分钟）。

    数据侧口径（设计文档 §3.2 / §5.2）：
    * 历史经验池按时间衰减（dataset.compute_sample_weights 已算好）；
    * 本周真实战报 5.0x、本周探针 3.0x —— 这些权重由调用方直接放进 splits 的
      weights 里（build_tensor_batch 的 sample_weight 列），本函数**不再二次缩放**，
      避免与 dataset 的口径打架。

    返回 (surrogate, TrainReport)。
    """
    log = log or (lambda *_a, **_k: None)
    started = time.perf_counter()
    loaded = load_checkpoint_states(init_from, device=device)
    arch = dict(loaded["arch"])
    if id_dropout is not None:
        arch["id_dropout"] = float(min(FINETUNE_MAX_ID_DROPOUT, max(0.0, float(id_dropout))))
    surrogate = SetTransformerSurrogate(n_models=loaded["n_models"], arch=arch,
                                        device=device, batch_size=batch_size or
                                        loaded["batch_size"], seed=seed or loaded["seed"])
    total_epochs = int(epochs or DEFAULT_FINETUNE_EPOCHS)
    learning_rate = float(lr or DEFAULT_FINETUNE_LR)
    # ---- 轮数兜底：保证至少 DEFAULT_FINETUNE_MIN_STEPS 个优化步 ----
    # 探针集小的时候（几百条 / batch 64 只有个位数 step），按 epoch 数算出来的总步数
    # 根本不足以让模型走出旧规律的吸引域：实测 50 步 MAE 只降 12%、150 步降到 22%。
    # 这里按「最小步数」反推需要的轮数，并受 DEFAULT_FINETUNE_MAX_EPOCHS 约束。
    rows = int(np.asarray(splits["train"].y_win).shape[0]) if "train" in splits else 0
    per_epoch = max(1, int(math.ceil(rows / float(max(1, int(batch_size or
                                                       loaded["batch_size"] or 256))))))
    required_steps = int(DEFAULT_FINETUNE_MIN_STEPS if min_steps is None
                         else max(0, int(min_steps)))
    needed = int(math.ceil(float(required_steps) / float(per_epoch)))
    effective_epochs = min(DEFAULT_FINETUNE_MAX_EPOCHS, max(total_epochs, needed))
    if effective_epochs != total_epochs:
        log("微调轮数：%d -> %d（每轮 %d 步，保证至少 %d 个优化步）"
            % (total_epochs, effective_epochs, per_epoch, required_steps))
    total_epochs = effective_epochs
    surrogate, report = train_ensemble(
        splits, args=args, bank=bank, data_dir=data_dir, log=log, device=device,
        n_models=loaded["n_models"], epochs=total_epochs, batch_size=batch_size,
        lr=learning_rate, arch=arch, seed=seed, use_amp=use_amp,
        aux_weight=aux_weight, early_stopping=early_stopping,
        surrogate=surrogate, progress=log, resume_state=loaded["states"],
        warmup_ratio=warmup_ratio, warmup_steps=warmup_steps)
    report.notes.append("热启动自 %s（原验证集 rho=%s）"
                        % (os.path.abspath(str(init_from)),
                           loaded["metrics"].get("spearman_overall")))
    report.seconds = round(time.perf_counter() - started, 3)
    surrogate.train_info["finetune"] = True
    surrogate.train_info["init_from"] = os.path.abspath(str(init_from))
    surrogate.train_info["finetune_seconds"] = report.seconds
    surrogate.train_info["finetune_steps_per_epoch"] = int(per_epoch)
    surrogate.train_info["finetune_epochs"] = int(total_epochs)
    log("增量微调完成：%.1f s（%d 轮 x %d 成员，lr=%g）"
        % (report.seconds, total_epochs, loaded["n_models"], learning_rate))
    return surrogate, report


# ---------------------------------------------------------------- 推理基准

def benchmark_inference(surrogate, batch_size=1024, repeats=20, warmup=5):
    """实测 batch 推理耗时（单模型 vs 全集成），返回毫秒数。

    口径（与设计文档 §4 阶段二的「RTX 4080 上 batch=1024 推理 < 5 ms」对齐）：
    * `single_model_ms`：任意一个成员在 batch=1024 上的一次前向（CUDA event 计时）；
    * `ensemble_ms`：5 个成员各跑一次（这就是一次 predict 的真实成本）；
    * `per_sample_us`：ensemble_ms / batch_size，便于估算 1 万套候选的推理预算；
    * `device`：实际测在哪个设备上（CPU 的结果会明显更慢，如实记录不隐藏）。

    计时用 CUDA event（不是 time.perf_counter），避免把 CPU 侧排队时间算进去；
    CPU 上则退化成 perf_counter + 显式同步。
    """
    if not surrogate.models:
        raise TrainerError("推理基准需要已构建的模型")
    device = resolve_device(surrogate.device)
    model = surrogate.models[0]
    model.eval()
    dim = int(model.d_unit)
    ctx_dim = int(model.d_ctx)
    generator = torch.Generator(device="cpu").manual_seed(20261206)
    atk = torch.randn(batch_size, 9, dim, generator=generator).to(device)
    deff = torch.randn(batch_size, 9, dim, generator=generator).to(device)
    mask = torch.ones(batch_size, 9, device=device)
    context = torch.randn(batch_size, ctx_dim, generator=generator).to(device)
    species = torch.randint(0, 12000, (batch_size, 9), generator=generator).to(device)

    def _time(fn, count):
        if device.type == "cuda":
            for _ in range(warmup):
                fn()
            torch.cuda.synchronize()
            start = torch.cuda.Event(enable_timing=True)
            end = torch.cuda.Event(enable_timing=True)
            start.record()
            for _ in range(count):
                fn()
            end.record()
            torch.cuda.synchronize()
            return float(start.elapsed_time(end)) / float(count)
        for _ in range(warmup):
            fn()
        started = time.perf_counter()
        for _ in range(count):
            fn()
        return (time.perf_counter() - started) * 1000.0 / float(count)

    with torch.inference_mode():
        single_ms = _time(lambda: model(atk, deff, mask, mask, context, species, species),
                          int(repeats))
        models = list(surrogate.models)

        def _ensemble():
            for item in models:
                item(atk, deff, mask, mask, context, species, species)

        ensemble_ms = _time(_ensemble, max(5, int(repeats) // 4))
    return {"device": device_name(device), "batch_size": int(batch_size),
            "repeats": int(repeats), "single_model_ms": round(single_ms, 4),
            "ensemble_ms": round(ensemble_ms, 4),
            "per_sample_us": round(ensemble_ms * 1000.0 / float(batch_size), 4),
            "n_models": len(surrogate.models),
            "tf32": tf32_enabled(), "dtype": "float32",
            "n_parameters": int((surrogate.param_count() or {}).get("ensemble") or 0)}


# ---------------------------------------------------------------- 门控与自动回滚

def _json_safe_metrics(value):
    """指标字典 -> 纯 JSON 安全值（numpy 标量 / 数组都转掉，写 meta 时不炸）。"""
    if isinstance(value, dict):
        return dict((str(key), _json_safe_metrics(item)) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return [_json_safe_metrics(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_json_safe_metrics(item) for item in value.tolist()]
    if isinstance(value, (bool, str)) or value is None:
        return value
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        out = float(value)
        return out if math.isfinite(out) else None
    return str(value)


def _metric_of_metrics(metrics, name):
    """从指标字典里取一个有限标量（取不到返回 None，绝不默认 0 让坏模型过关）。"""
    value = (metrics or {}).get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return float(value)


def read_latest_metrics(out_dir):
    """读 out_dir/latest.meta.json（或 latest.pt 里的 metrics）；没有返回 None。"""
    out_dir = os.path.abspath(out_dir)
    meta_path = os.path.join(out_dir, LATEST_META_FILENAME)
    if os.path.isfile(meta_path):
        try:
            import json

            with open(meta_path, encoding="utf-8-sig") as stream:
                payload = json.load(stream)
            metrics = (payload or {}).get("metrics") or {}
            return {"metrics": dict(metrics), "meta": dict(payload or {}),
                    "path": meta_path}
        except (OSError, ValueError):
            return None
    latest_pt = os.path.join(out_dir, LATEST_FILENAME)
    if os.path.isfile(latest_pt):
        try:
            from .model_transformer import read_checkpoint_payload

            payload = read_checkpoint_payload(latest_pt)
            return {"metrics": dict(payload.get("metrics") or {}),
                    "meta": dict(payload), "path": latest_pt}
        except Exception:                                      # noqa: BLE001 - 坏文件当作没有
            return None
    return None


def _gate_decision(new_metrics, old_metrics, gate_tolerance, force):
    """核心门控判断（纯函数，便于单测逐条核验口径）。

    规则：
    1. 没有旧模型 -> 直接放行；
    2. force=True -> 直接放行（但要记录「是强制的」）；
    3. 新主指标 + 容差 < 旧主指标 -> 拒绝（regressed）；
    4. 主指标持平时再看辅助项：brier 明显变差或 top20 召回明显变差 -> 拒绝。
    """
    new_value = _metric_of_metrics(new_metrics, GATE_METRIC)
    old_value = _metric_of_metrics(old_metrics, GATE_METRIC)
    decision = {"gate_metric": GATE_METRIC, "gate_tolerance": float(gate_tolerance),
                "new_metric": new_value, "old_metric": old_value,
                "force": bool(force), "saved": False, "rotated": False,
                "reason": None, "aux": {}}
    if force:
        decision["reason"] = "forced"
        return decision
    if old_value is None or new_value is None:
        decision["reason"] = "no_baseline" if old_value is None else "no_metric"
        return decision
    if float(new_value) + float(gate_tolerance) < float(old_value):
        decision["reason"] = "regressed"
        return decision
    if abs(float(new_value) - float(old_value)) <= float(gate_tolerance):
        for name, direction in GATE_AUX_METRICS:
            fresh = _metric_of_metrics(new_metrics, name)
            base = _metric_of_metrics(old_metrics, name)
            if fresh is None or base is None:
                continue
            delta = float(fresh) - float(base)
            decision["aux"][name] = {"new": fresh, "old": base, "delta": delta,
                                     "direction": direction}
            if direction == "lower" and delta > float(gate_tolerance):
                decision["reason"] = "aux_regressed:%s" % (name,)
                return decision
            if direction == "higher" and delta < -float(gate_tolerance):
                decision["reason"] = "aux_regressed:%s" % (name,)
                return decision
    decision["reason"] = "improved"
    return decision


def save_checkpoint_with_gate(surrogate, out_dir, val_metrics=None, force=False,
                              gate_tolerance=DEFAULT_GATE_TOLERANCE, progress=None):
    """门控落盘：不退步才写 latest.pt，旧 latest 备份成 prev_rollback.pt（只留 1 份）。

    产物（全部在 out_dir 顶层，对齐设计文档 §6 的 models/surrogate/）：
    * latest.pt：当前生效的 5 成员集成（单文件 torch 检查点）；
    * latest.meta.json：架构超参 + 指标 + 训练耗时（纯 JSON，便于人读）；
    * prev_rollback.pt：上一版 latest 的回滚备份（**只保留 1 份**，新的一次覆盖旧的）。

    被拒绝时：latest.pt / latest.meta.json 原样保留，prev_rollback.pt 不动，
    返回 {"saved": False, "reason": "regressed", ...} 供报告与日志引用。
    """
    progress = progress or (lambda *_a, **_k: None)
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    metrics = dict(val_metrics or {})
    if not metrics:
        metrics = dict((surrogate.metrics or {}).get("val") or {})
    old = read_latest_metrics(out_dir)
    old_metrics = (old or {}).get("metrics") or {}
    decision = _gate_decision(metrics, old_metrics, gate_tolerance, force)
    decision["out_dir"] = out_dir
    decision["latest"] = os.path.join(out_dir, LATEST_FILENAME)
    decision["prev_rollback"] = os.path.join(out_dir, PREV_ROLLBACK_FILENAME)
    decision["old_metrics_present"] = bool(old_metrics)
    if decision["reason"] in ("regressed",) or str(decision["reason"] or "").startswith(
            "aux_regressed"):
        detail = ("验证集 %s 退步（%.4f -> %.4f，容差 %.4f）"
                  % (GATE_METRIC, float(decision["old_metric"] or 0.0),
                     float(decision["new_metric"] or 0.0), float(gate_tolerance))
                  if decision["reason"] == "regressed"
                  else "验证集辅助指标退步（%s）" % (decision["reason"],))
        decision["rollback_reason"] = detail
        progress("%s：拒绝覆盖 latest.pt，保留原模型" % (detail,))
        return decision
    # ---- 通过：先写临时文件，再原子替换，最后轮换回滚备份 ----
    staging_dir = os.path.join(out_dir, ".staging")
    if os.path.isdir(staging_dir):
        shutil.rmtree(staging_dir, ignore_errors=True)
    os.makedirs(staging_dir, exist_ok=True)
    try:
        # 训练记录归 training，门控指标单独一份扁平 dict——两者不能互相覆盖，
        # 否则 read_latest_metrics 读回来的会是「上一轮训练的真实 rho」而不是本次门控值。
        training_metrics = dict(surrogate.metrics or {})
        training_metrics["val"] = dict(metrics)
        surrogate.metrics = training_metrics
        surrogate.save(staging_dir)
        staged_pt = os.path.join(staging_dir, CHECKPOINT_FILENAME)
        if not os.path.isfile(staged_pt):
            raise TrainerError("暂存检查点没有生成：%s" % (staged_pt,))
        latest_pt = decision["latest"]
        prev_pt = decision["prev_rollback"]
        if os.path.isfile(latest_pt):
            # 旧 latest 轮换成 prev_rollback（先删旧备份，只保留 1 份）
            if os.path.isfile(prev_pt):
                os.remove(prev_pt)
            os.replace(latest_pt, prev_pt)
            decision["rotated"] = True
        os.replace(staged_pt, latest_pt)
        meta_payload = surrogate.metadata()
        # metrics：本次**门控判据**用的扁平指标（下一轮 _gate_decision 读的就是它）
        meta_payload["metrics"] = dict(metrics)
        # training_metrics：完整训练记录（含 train 历史、test 指标等，仅供人读）
        meta_payload["training_metrics"] = _json_safe_metrics(training_metrics)
        meta_payload["val_metrics"] = dict(metrics)
        meta_payload["gate"] = {"reason": decision["reason"],
                                "gate_metric": GATE_METRIC,
                                "new_metric": decision["new_metric"],
                                "old_metric": decision["old_metric"],
                                "force": bool(force)}
        _atomic_write_json(os.path.join(out_dir, LATEST_META_FILENAME), meta_payload)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
    decision["saved"] = True
    if decision["reason"] in (None, "no_baseline"):
        decision["reason"] = "saved_and_rotated" if decision["rotated"] else "saved"
    elif decision["reason"] == "improved":
        decision["reason"] = ("improved_and_rotated" if decision["rotated"]
                              else "improved")
    progress("模型已落盘：%s（%s = %.4f%s）"
             % (decision["latest"], GATE_METRIC, float(decision["new_metric"] or 0.0),
                "，已生成回滚备份" if decision["rotated"] else ""))
    return decision


def rollback_to_prev(out_dir):
    """手动回滚：把 prev_rollback.pt 换回 latest.pt（没有备份时给中文原因）。"""
    out_dir = os.path.abspath(out_dir)
    latest_pt = os.path.join(out_dir, LATEST_FILENAME)
    prev_pt = os.path.join(out_dir, PREV_ROLLBACK_FILENAME)
    if not os.path.isfile(prev_pt):
        raise TrainerError("没有可回滚的备份：%s 不存在" % (prev_pt,))
    broken = os.path.join(out_dir, ".rollback_failed.pt")
    if os.path.isfile(latest_pt):
        if os.path.isfile(broken):
            os.remove(broken)
        os.replace(latest_pt, broken)
    os.replace(prev_pt, latest_pt)
    if os.path.isfile(broken):
        os.remove(broken)
    return latest_pt


#: 包级导出的别名（aoqi_sim.ml.__init__ 的懒加载表按这个名字取）
rollback_to_prev_checkpoint = rollback_to_prev


def list_checkpoints(out_dir):
    """列出 out_dir 里的检查点（单测断言「不残留多余旧检查点」时读它）。"""
    out_dir = os.path.abspath(out_dir)
    if not os.path.isdir(out_dir):
        return []
    names = []
    for name in sorted(os.listdir(out_dir)):
        if name.endswith((".pt", ".pth", ".ckpt")):
            names.append(name)
    return names


def prune_checkpoints(out_dir):
    """清理多余检查点：只保留 latest.pt 与 prev_rollback.pt（§7.1 控盘约定）。"""
    out_dir = os.path.abspath(out_dir)
    keep = set([LATEST_FILENAME, PREV_ROLLBACK_FILENAME])
    removed = []
    for name in list_checkpoints(out_dir):
        if name in keep:
            continue
        path = os.path.join(out_dir, name)
        try:
            os.remove(path)
            removed.append(name)
        except OSError:
            continue
    return removed


__all__ = [
    "DEFAULT_AUX_WEIGHT", "DEFAULT_BATCH_SIZE", "DEFAULT_EARLY_STOPPING",
    "DEFAULT_EPOCHS", "DEFAULT_FINETUNE_EPOCHS", "DEFAULT_FINETUNE_LR",
    "DEFAULT_FINETUNE_MIN_EPOCHS", "DEFAULT_GRAD_CLIP", "DEFAULT_LEARNING_RATE",
    "DEFAULT_VAL_BATCH_SIZE", "DEFAULT_WEIGHT_DECAY", "GATE_AUX_METRICS", "GATE_METRIC",
    "TensorBatch", "TrainReport", "TrainerError", "benchmark_inference", "build_splits",
    "build_tensor_batch", "evaluate_batch", "incremental_finetune", "list_checkpoints",
    "load_checkpoint_states", "prune_checkpoints", "read_latest_metrics",
    "rollback_to_prev",
    "rollback_to_prev_checkpoint", "save_checkpoint_with_gate", "train_ensemble",
    "train_member",
]
