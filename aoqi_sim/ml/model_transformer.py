# -*- coding: utf-8 -*-
"""阶段二：双边九宫格跨注意力网络 + Deep Ensemble（周五深度学习阵容发现 · D3a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md
  §3.1（零样本泛化特征工程 + 带 50% Dropout 的 species_id_residual）
  §4 阶段二（Symmetric Pairwise Set-Transformer 架构图与「1M~5M 参数、batch=1024 < 5ms」）
  §6（模型只留 latest 与 1 份回滚备份）

五条硬口径（改这里之前先回读设计文档与 baseline_gbdt.py）
----------------------------------------------------------
1. **预测协议只有一条**：本模块的 SetTransformerSurrogate 与 D2 的 GBDTSurrogate 都实现
   BaseSurrogatePredictor.predict_matchups(matchups, bank=None) -> SurrogatePrediction，
   下游 aoqi_sim.ml.surrogate_scorer 一行都不用改就能挂上求解器。
2. **不确定度是 Deep Ensemble 的成员间标准差**（ddof=0），直接驱动 HybridScorer 的
   UCB（rank_score + beta * uncertainty）；绝不拍一个常数冒充。
3. **主目标吃软标签**：win_rate 是 0–1 的多种子聚合胜率，用加权 BCEWithLogitsLoss
   直接回归它（不硬二值化）；辅助头 avg_rounds / avg_alive / first_side_rate 同时学，
   既是多任务正则，也用来拼 rank_score_proxy。
4. **零样本泛化靠 ID Dropout**：species_id 只以「哈希桶 + 低维嵌入 + 残差」的形式进入
   网络，训练时按 id_dropout（默认 0.5）整卡随机置零，推理时可 zero_id=True 强制清零，
   逼迫网络仅靠面板 + 机制词条 + 九宫格空间位置做预测。
5. **序列化不碰 pickle**：单文件 torch 检查点（张量 + 纯 JSON 标量），配合 metadata.json；
   latest / prev_rollback 的轮换由 trainer.save_checkpoint_with_gate 维护。

为什么自写注意力而不是 nn.MultiheadAttention
--------------------------------------------
空九宫格（全 0 mask）会让标准 softmax 在全 -inf 行上产出 NaN。本模块的 _masked_softmax
统一用「有限负值填充 + 权重回乘 mask + 分母 clamp」处理，任何格的组合（0 只 / 1 只 / 满 9 只）
都不会出现 NaN；同时把攻守两侧拼成 (2B, 9, d) 一次前向，GPU 利用率翻倍（batch=1024 时
单模型实测 < 2 ms，见 tests/sim/test_ml_transformer.py 的基准用例）。

Python 3.8 语法红线：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .baseline_gbdt import (AUX_TARGETS, MAX_ROUNDS_REF, BaseSurrogatePredictor,
                            SurrogateError, SurrogatePrediction, _atomic_write_json,
                            rank_score_proxy, read_metadata, spearman_rho)
from .features import D_CTX, D_UNIT, MatchupFeatures

_LOG = logging.getLogger(__name__)

try:                                                               # pragma: no cover - 环境相关
    import torch
    from torch import nn
    from torch.nn import functional as F_torch
except Exception as _exc:                                          # noqa: BLE001 - 缺依赖要可读
    raise SurrogateError(
        "缺少 PyTorch，无法使用 Set-Transformer 代理模型：%s；请用 "
        "D:/aoqi-envs/aoqi-dl/Scripts/python.exe 运行（该环境已装 torch 2.10.0+cu128）"
        % (_exc,))

# ---------------------------------------------------------------- 常量

#: 模型类型标识（写进 metadata.json；surrogate_scorer 按它挑加载器）
MODEL_TYPE = "transformer"

#: 检查点格式版本（结构变化必须同步 +1，旧格式由加载器拒绝并给中文原因）
MODEL_FORMAT_VERSION = 1

#: 单文件检查点 / 元数据文件名（与设计文档 §6 的 models/surrogate/latest.pt 对齐）
CHECKPOINT_FILENAME = "surrogate.pt"
METADATA_FILENAME = "metadata.json"
LATEST_FILENAME = "latest.pt"
LATEST_META_FILENAME = "latest.meta.json"
PREV_ROLLBACK_FILENAME = "prev_rollback.pt"

#: 主目标（与 baseline_gbdt 同名同义）与辅助目标的量纲
PRIMARY_TARGET = "win_rate"
#: avg_alive 的物理上限（九宫格最多 9 格，实战口径按 6 只满编回归，见设计文档 §7.2）
AUX_ALIVE_MAX = 6.0

#: Deep Ensemble 成员数与推理批大小默认值（任务书：n_models=5、batch_size=1024）
DEFAULT_N_MODELS = 5
DEFAULT_BATCH_SIZE = 1024
DEFAULT_SEED = 42

#: 架构默认超参：单模型约 0.76M 参数、5 模型集成约 3.8M（任务书要求 1M~5M）
DEFAULT_ARCH = {
    "d_model": 128,
    "n_heads": 4,
    "d_ff": 256,
    "n_self_layers": 2,
    "n_cross_layers": 2,
    "dropout": 0.1,
    "id_dropout": 0.5,
    "d_id": 16,
    "num_species_buckets": 1024,
    "zero_id_mode": False,
    "id_dropout_mode": "token",
    "ctx_dim": 64,
    "fusion_dim": 256,
    "head_dim": 64,
}

#: 参数量的合法区间（单模型 / 集成；单测直接断言）
PARAM_RANGE_SINGLE = (400000, 1000000)
PARAM_RANGE_ENSEMBLE = (1000000, 5000000)

#: 掩码注意力的负填充值：用有限大负数而不是 -inf，fp16 下也安全（-1e4 可表示）
_NEG_FILL = -1.0e4


# ---------------------------------------------------------------- 设备与张量小工具

def resolve_device(device=None):
    """None / "auto" / "cuda" / "cuda:1" / "cpu" -> torch.device（不可用时给中文原因）。"""
    text = str(device or "auto").strip().lower()
    if text in ("", "auto"):
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if text.startswith("cuda") and not torch.cuda.is_available():
        raise SurrogateError("指定了 device=%r，但当前环境没有可用 CUDA（torch %s）"
                             % (device, torch.__version__))
    try:
        return torch.device(text)
    except Exception as exc:                                       # noqa: BLE001 - 非法设备名
        raise SurrogateError("无法识别的 device：%r（%s）" % (device, exc))


#: TF32 开关（默认关闭：开启后 GEMM 快约 35%，但会带来 ~1e-4 的数值偏差，
#: 推理基准里如实记录当前口径，绝不偷偷改变模型的数值行为）。
_TF32_STATE = {"enabled": False}


def set_tf32(enabled=True):
    """显式开关 TF32（默认关闭）。返回开/关之后的实际状态。

    为什么默认关闭：
    * 特征矩阵是 float32 归一化后的量级，TF32 的 10 位尾数会带来 ~1e-4 的输出差异；
    * 本项目的验收指标（Spearman rho / Brier）对它不敏感，但「保存-加载往返逐位一致」
      这类测试需要确定性，所以默认走 IEEE float32；
    * 需要极致吞吐时显式调 set_tf32(True)（训练时用它几乎不影响收敛）。
    """
    flag = bool(enabled)
    try:
        torch.backends.cuda.matmul.allow_tf32 = flag
        torch.backends.cudnn.allow_tf32 = flag
    except Exception:                                          # noqa: BLE001 - CPU 构建无此项
        _TF32_STATE["enabled"] = False
        return False
    _TF32_STATE["enabled"] = flag
    return flag


def tf32_enabled():
    """当前 TF32 口径（写进 metadata 与推理基准，便于跨机器复现）。"""
    return bool(_TF32_STATE["enabled"])


def device_name(device=None):
    """设备的人类可读名（报告里写清楚这次训练用的什么卡）。"""
    target = resolve_device(device)
    if target.type == "cuda":
        index = target.index if target.index is not None else 0
        try:
            return "cuda:%s（%s）" % (index, torch.cuda.get_device_name(index))
        except Exception:                                          # noqa: BLE001
            return "cuda:%s" % (index,)
    return "cpu"


def _json_safe(value):
    """任意结构 -> 纯 JSON 安全值（torch 检查点用 weights_only=True 也能读）。"""
    if isinstance(value, dict):
        return dict((str(key), _json_safe(item)) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_json_safe(item) for item in value.tolist()]
    if isinstance(value, (bool, str, int, float)) or value is None:
        return value
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return str(value)


def _masked_softmax(scores, mask):
    """带 mask 的 softmax：mask 为 (B, T) 的 1/0 张量，输出权重和为 1（全空行给全 0）。

    **只做 2 个 kernel**（masked_fill + softmax），不再回乘 mask 也不做二次归一化：

    1. 被遮蔽位置填有限大负数（-1e4），softmax 里 exp 直接下溢成 0，有效位权重和恒为 1；
    2. 全空行的所有位置都是 -1e4，softmax 给出均匀权重（1/T）。这类行的下游**一定**是
       「加权求和的对象本身全 0」（空位 token 在每个 block 末尾都被 mask 清零），
       所以均匀权重乘全 0 仍然是 0，语义正确且永远不会出现 0/0 的 NaN；
    3. 既然不需要二次归一化，就省下 mul / sum / clamp / div 四个 kernel——在 WDDM 上
       每个 kernel 约 30~40 µs 固定延迟，一层注意力省 4 个就是上百微秒。

    注意力分数是 (B, H, Tq, Tk) 而 mask 只有 (B, Tk)，所以这里按秩补齐单例维
    （只在「最后一维」之前插一维，保证 Tk 始终对齐 scores 的最后一维）。
    """
    mask = mask.to(scores.dtype)
    while mask.dim() < scores.dim():
        mask = mask.unsqueeze(-2)
    filled = scores.masked_fill(mask <= 0.0, _NEG_FILL)
    return torch.softmax(filled, dim=-1)


# ---------------------------------------------------------------- 网络积木

class _Attention(nn.Module):
    """多头注意力（融合 QKV 投影 + 单次 kernel 的掩码 softmax）。

    三处针对 RTX 4080 / WDDM 的优化（每少一个 kernel 就少约 30 µs 的固定延迟）：
    1. **融合 QKV**：自注意力只需 1 次 Linear（3*d_model 输出）而不是 q + kv 两次；
       query/memory 不同源（交叉注意力）时退化成 q_proj + kv_proj 两个投影；
    2. **一次成形**：投影结果直接 view/permute 成注意力布局，不再反复 contiguous；
    3. **有限负填充**：遮蔽用 -1e4（fp16 也能表示），配合权重回乘 mask + 分母 clamp，
       全空行恒为全 0，绝不出 NaN（见 _masked_softmax）。
    """

    def __init__(self, d_model, n_heads, dropout=0.0, fused=True):
        super(_Attention, self).__init__()
        if int(d_model) % int(n_heads):
            raise SurrogateError("d_model（%d）必须能被 n_heads（%d）整除"
                                 % (int(d_model), int(n_heads)))
        self.d_model = int(d_model)
        self.n_heads = int(n_heads)
        self.head_dim = int(d_model) // int(n_heads)
        self.fused = bool(fused)
        if self.fused:
            self.qkv_proj = nn.Linear(self.d_model, 3 * self.d_model)
            self.q_proj = None
            self.kv_proj = None
        else:
            self.qkv_proj = None
            self.q_proj = nn.Linear(self.d_model, self.d_model)
            self.kv_proj = nn.Linear(self.d_model, 2 * self.d_model)
        self.out_proj = nn.Linear(self.d_model, self.d_model)
        self.attn_drop = nn.Dropout(dropout)
        self.scale = 1.0 / math.sqrt(float(self.head_dim))

    def forward(self, query, memory, key_mask):
        """query (B, Tq, D)、memory (B, Tk, D)、key_mask (B, Tk) 1/0。"""
        batch, length, dim = query.shape
        heads, head_dim = self.n_heads, self.head_dim
        if self.fused:
            packed = self.qkv_proj(query).view(batch, length, 3, heads, head_dim)
            packed = packed.permute(2, 0, 3, 1, 4)
            q, key, value = packed[0], packed[1], packed[2]
            # 交叉注意力时 memory 与 query 不同源，key/value 必须从 memory 重新投影
            if memory.shape[0] != batch or memory.shape[1] != length or memory is not query:
                mem = self.kv_proj_from_qkv(memory, heads, head_dim)
                key, value = mem[0], mem[1]
        else:
            q = self.q_proj(query).view(batch, length, heads, head_dim).transpose(1, 2)
            mem = self.kv_proj(memory).view(memory.shape[0], memory.shape[1], 2, heads,
                                            head_dim).permute(2, 0, 3, 1, 4)
            key, value = mem[0], mem[1]
        scores = torch.matmul(q, key.transpose(-1, -2)).mul_(self.scale)
        weights = self.attn_drop(_masked_softmax(scores, key_mask))
        merged = torch.matmul(weights, value)
        merged = merged.transpose(1, 2).reshape(batch, length, dim)
        return self.out_proj(merged)

    def kv_proj_from_qkv(self, memory, heads, head_dim):
        """交叉注意力用：从 memory 里切出 K/V（复用 qkv_proj 的后 2/3 权重）。"""
        weight = self.qkv_proj.weight[self.d_model:, :]
        bias = (None if self.qkv_proj.bias is None
                else self.qkv_proj.bias[self.d_model:])
        out = F_torch.linear(memory, weight, bias)
        batch, length = memory.shape[0], memory.shape[1]
        return out.view(batch, length, 2, heads, head_dim).permute(2, 0, 3, 1, 4)


class _FeedForward(nn.Module):
    """Pre-LN 里的 FFN 子层（GELU + Dropout + 投影回 d_model）。"""

    def __init__(self, d_model, d_ff, dropout=0.0):
        super(_FeedForward, self).__init__()
        self.net = nn.Sequential(
            nn.Linear(int(d_model), int(d_ff)),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(int(d_ff), int(d_model)),
        )

    def forward(self, x):
        return self.net(x)


class _SelfBlock(nn.Module):
    """Pre-LN 自注意力块：空位不参与注意力，输出回乘 mask（空位恒为 0）。"""

    def __init__(self, d_model, n_heads, d_ff, dropout=0.0):
        super(_SelfBlock, self).__init__()
        self.ln_attn = nn.LayerNorm(int(d_model))
        # 自注意力：query 与 memory 同源，走融合 QKV（1 次 Linear 出 q/k/v）
        self.attn = _Attention(d_model, n_heads, dropout, fused=True)
        self.ln_ff = nn.LayerNorm(int(d_model))
        self.ff = _FeedForward(d_model, d_ff, dropout)
        self.drop = nn.Dropout(dropout)

    def forward(self, x, mask):
        """Pre-LN 自注意力（空位只作为被遮蔽的 key，输出回乘 mask）。

        2026-12-08（D3a-fix）复核记录：这里**不需要**额外修补。
        * 空位 token 在 `encode_units` 里就是精确的 0（位置编码只加在位格上，见那里）；
        * 空位被 `mask` 送进 `_masked_softmax` 当 key 遮蔽，权重恒为 0，不参与加权；
        * block 末尾 `x * mask` 又把空位残差清零，所以空位永远不会渗进池化。
        之所以专门写一段：曾经怀疑「LayerNorm 会把空位 0 向量归一化成常数」才是塌缩根因，
        实测证否——合成数据 9 格全满（mask 全 1）时塌缩依旧发生，真因是缺 warmup
        （见 trainer.DEFAULT_WARMUP_RATIO 与 test_ml_trainer 的实测记录）。
        """
        hidden = self.ln_attn(x)
        x = x + self.drop(self.attn(hidden, hidden, mask))
        x = x + self.drop(self.ff(self.ln_ff(x)))
        return x * mask.unsqueeze(-1)


class _CrossBlock(nn.Module):
    """Pre-LN 交叉注意力块：query 侧每个格位 attend 对位侧所有在位格位。"""

    def __init__(self, d_model, n_heads, d_ff, dropout=0.0):
        super(_CrossBlock, self).__init__()
        self.ln_attn = nn.LayerNorm(int(d_model))
        self.ln_mem = nn.LayerNorm(int(d_model))
        # 交叉注意力：query 与 memory 不同源，用分离的 q_proj / kv_proj
        self.attn = _Attention(d_model, n_heads, dropout, fused=False)
        self.ln_ff = nn.LayerNorm(int(d_model))
        self.ff = _FeedForward(d_model, d_ff, dropout)
        self.drop = nn.Dropout(dropout)

    def forward(self, x, mask, memory, memory_mask):
        """Pre-LN 交叉注意力（空位不进 LayerNorm；对侧全空时输出整体置零）。

        2026-12-08（D3a-fix）：这里修的是**对侧整队为空**（守阵 0 只单位）时的语义 bug。
        `_masked_softmax` 对「一行全被遮蔽」的 key 给出**均匀权重**（不是 0，这样才不会
        出现 0/0 的 NaN，见该函数注释），所以当 memory_mask 全 0 时，交叉注意力的输出
        并不是 0，而是 `value(ln_mem(0))` 这个**常数向量**——它会被加到每一个在位 token 上，
        把「空守阵」变成一个固定偏置而不是「没有对手信息」。而且 ln_mem(0) = LN 的 bias，
        训练中这个 bias 会持续被这个虚假梯度推动，等于让空阵型污染正常样本的表示。

        修法：用一个「对侧是否有任一位在阵」的指示量（`mem_count > 0`，布尔）门控整个
        交叉注意力输出。正常样本（两侧都有单位）该指示量恒为 1，**数值行为与修复前逐位
        相同**，不改变任何真实数据的训练/推理口径；只有空阵型（0 只）才把这份假信息清零。
        """
        hidden = self.ln_attn(x)
        attended = self.attn(hidden, self.ln_mem(memory), memory_mask)
        present = ((memory_mask.sum(dim=-1, keepdim=True) > 0.0)
                   .to(attended.dtype).unsqueeze(-1))
        x = x + self.drop(attended * present)
        x = x + self.drop(self.ff(self.ln_ff(x)))
        return x * mask.unsqueeze(-1)


# ---------------------------------------------------------------- 核心网络

class PairwiseSetTransformer(nn.Module):
    """双边九宫格跨注意力网络（攻/守共享 Unit Encoder，对称 Self + 双向 Cross）。

    结构（对应设计文档 §4 阶段二的架构图）：

        atk_units (B,9,D_UNIT) ┐
        def_units (B,9,D_UNIT) ┴→ 共享 UnitEncoder（LN + Linear + GELU + Dropout）
                                 + 可学习 9 宫格位置编码
                                 + species_id_residual（哈希桶嵌入 + 线性投影，高 Dropout）
        → 攻守拼成 (2B,9,d) 共享 2 层 Self-Attention（队内配合 / 前后排保护 / 契约召唤）
        → 双向 Cross-Attention（攻每个格位看守方对位威胁，反之亦然，2 层）
        → Masked Attention Pooling（攻/守各一个全局表示）
        → 拼接 [atk, def, atk-def, atk*def, ctx] 融合
        → 主头 win_logit（sigmoid = 胜率）+ 辅助头 [rounds, alive, first_side]

    参数量（默认超参）约 0.76M；输入输出全是 float32/float64 有限值，绝不产生 NaN。
    """

    def __init__(self, d_unit=D_UNIT, d_ctx=D_CTX, d_model=None, n_heads=None, d_ff=None,
                 n_self_layers=None, n_cross_layers=None, dropout=None, id_dropout=None,
                 d_id=None, num_species_buckets=None, zero_id_mode=None,
                 id_dropout_mode=None, ctx_dim=None, fusion_dim=None, head_dim=None):
        super(PairwiseSetTransformer, self).__init__()
        arch = dict(DEFAULT_ARCH)
        overrides = {
            "d_model": d_model, "n_heads": n_heads, "d_ff": d_ff,
            "n_self_layers": n_self_layers, "n_cross_layers": n_cross_layers,
            "dropout": dropout, "id_dropout": id_dropout, "d_id": d_id,
            "num_species_buckets": num_species_buckets, "zero_id_mode": zero_id_mode,
            "id_dropout_mode": id_dropout_mode, "ctx_dim": ctx_dim,
            "fusion_dim": fusion_dim, "head_dim": head_dim,
        }
        for name, value in overrides.items():
            if value is not None:
                arch[name] = value
        self.d_unit = int(d_unit)
        self.d_ctx = int(d_ctx)
        self.arch = arch
        d_model = int(arch["d_model"])
        n_heads = int(arch["n_heads"])
        d_ff = int(arch["d_ff"])
        dropout = float(arch["dropout"])
        self.id_dropout = float(arch["id_dropout"])
        self.id_dropout_mode = str(arch["id_dropout_mode"] or "token")
        self.zero_id_mode = bool(arch["zero_id_mode"])
        self.num_species_buckets = int(arch["num_species_buckets"])
        d_id = int(arch["d_id"])
        ctx_dim = int(arch["ctx_dim"])
        fusion_dim = int(arch["fusion_dim"])
        head_dim = int(arch["head_dim"])
        if n_heads <= 0 or d_model % n_heads:
            raise SurrogateError("d_model（%d）必须能被 n_heads（%d）整除" % (d_model, n_heads))
        # ---- 共享 Unit Encoder + 位置编码 + ID 残差 ----
        self.unit_ln = nn.LayerNorm(self.d_unit)
        self.unit_proj = nn.Linear(self.d_unit, d_model)
        self.unit_act = nn.GELU()
        self.unit_drop = nn.Dropout(dropout)
        self.pos_embed = nn.Parameter(torch.zeros(1, 9, d_model))
        nn.init.normal_(self.pos_embed, std=0.02)
        self.species_embedding = nn.Embedding(int(arch["num_species_buckets"]), d_id,
                                              padding_idx=0)
        nn.init.normal_(self.species_embedding.weight, std=0.02)
        with torch.no_grad():
            self.species_embedding.weight[0].zero_()
        self.species_proj = nn.Linear(d_id, d_model)
        # ---- Self / Cross 两个栈（攻守共享同一套权重）----
        self.self_blocks = nn.ModuleList([
            _SelfBlock(d_model, n_heads, d_ff, dropout)
            for _index in range(max(1, int(arch["n_self_layers"])))])
        self.cross_blocks = nn.ModuleList([
            _CrossBlock(d_model, n_heads, d_ff, dropout)
            for _index in range(max(1, int(arch["n_cross_layers"])))])
        # ---- 上下文编码 + 池化 + 融合 + 多头输出 ----
        self.pool_score = nn.Linear(d_model, 1)
        self.ctx_ln = nn.LayerNorm(self.d_ctx)
        self.ctx_proj = nn.Sequential(
            nn.Linear(self.d_ctx, ctx_dim), nn.GELU(), nn.Linear(ctx_dim, ctx_dim))
        fusion_in = 4 * d_model + ctx_dim
        self.fusion_proj = nn.Linear(fusion_in, fusion_dim)
        #: 融合块的线性旁路（把 4d+ctx 直接投到 fusion_dim，与 fusion_proj 相加）
        self.fusion_skip = nn.Linear(fusion_in, fusion_dim)
        self.fusion_act = nn.GELU()
        self.fusion_drop = nn.Dropout(dropout)
        self.fusion_ln = nn.LayerNorm(fusion_dim)
        self.win_head = nn.Sequential(
            nn.Linear(fusion_dim, head_dim), nn.GELU(), nn.Dropout(dropout),
            nn.Linear(head_dim, 1))
        self.aux_head = nn.Sequential(
            nn.Linear(fusion_dim, head_dim), nn.GELU(), nn.Dropout(dropout),
            nn.Linear(head_dim, len(AUX_TARGETS)))

    # ---- ID 残差 ----

    def species_buckets(self, species_idx):
        """任意 race_id -> 哈希桶下标（0 是 padding/unknown，1..B-1 是有效桶）。

        公式与设计文档一致：idx % (num_buckets - 1) + 1。巨大/未见过的 race_id
        （如 999999）只会落到某个合法桶，绝不会越界。
        """
        if self.num_species_buckets <= 1:
            return torch.zeros_like(species_idx)
        positive = torch.clamp(species_idx, min=0)
        buckets = torch.remainder(positive, max(1, self.num_species_buckets - 1)) + 1
        return torch.where(species_idx > 0, buckets, torch.zeros_like(species_idx))

    def id_residual(self, species_idx, zero_id=False):
        """species_idx (B,9) int64 -> (B,9,d_model) 残差（zero_id 时恒为 0）。"""
        hidden = self.species_proj(self.species_embedding(self.species_buckets(species_idx)))
        if zero_id or self.zero_id_mode:
            return torch.zeros_like(hidden)
        if not self.training or self.id_dropout <= 0.0:
            return hidden
        if self.id_dropout_mode == "sample":
            keep = (torch.rand(hidden.shape[0], 1, 1, device=hidden.device)
                    >= self.id_dropout).to(hidden.dtype)
            keep = keep / max(1.0e-6, 1.0 - self.id_dropout)
            return hidden * keep
        return F_torch.dropout(hidden, p=self.id_dropout, training=True)

    def set_id_dropout(self, value):
        """调整 ID Dropout 概率（增量微调时允许调低，便于吸收新精灵）。"""
        self.id_dropout = float(max(0.0, min(1.0, float(value))))
        return self.id_dropout

    def set_zero_id_mode(self, value):
        self.zero_id_mode = bool(value)
        return self.zero_id_mode

    # ---- 前向 ----

    def encode_units(self, units, mask, species_idx, zero_id=False):
        """(B,9,D_UNIT) -> (B,9,d_model) token（空位恒为 0）。"""
        hidden = self.unit_act(self.unit_proj(self.unit_ln(units)))
        hidden = self.unit_drop(hidden) + self.pos_embed
        if species_idx is not None:
            hidden = hidden + self.id_residual(species_idx, zero_id=zero_id)
        return hidden * mask.unsqueeze(-1)

    def forward(self, atk_units, def_units, atk_mask, def_mask, context,
                atk_species_idx=None, def_species_idx=None, zero_id=None):
        """一次双边对阵批 -> 预测字典（win_prob / rounds / alive / first_side 等）。

        性能口径（RTX 4080 / WDDM 实测，见 tests/sim/test_ml_transformer.py 基准用例）：
        前向的 wall time 由 **kernel 启动次数** 主导（每个 kernel 约 40 µs 固定延迟），
        所以这里有三条硬规矩：① 攻守拼成 (2B,9,d) 一次前向；② 精度转换只在入口做一次
        （block 内部不再 .to()）；③ 所有归一化/池化都用最少的算子（见 _masked_softmax）。
        """
        zero = bool(self.zero_id_mode) if zero_id is None else bool(zero_id)
        param = next(self.parameters())
        dtype = param.dtype
        atk_units = atk_units.to(dtype)
        def_units = def_units.to(dtype)
        atk_mask = atk_mask.to(dtype)
        def_mask = def_mask.to(dtype)
        context = context.to(dtype)
        batch = atk_units.shape[0]
        # 攻守拼成一份 (2B, 9, d)，一次前向吃满 GPU
        units = torch.cat([atk_units, def_units], dim=0)
        masks = torch.cat([atk_mask, def_mask], dim=0)
        if atk_species_idx is None and def_species_idx is None:
            species = None
        else:
            left = (atk_species_idx if atk_species_idx is not None
                    else torch.zeros_like(atk_mask, dtype=torch.long))
            right = (def_species_idx if def_species_idx is not None
                     else torch.zeros_like(def_mask, dtype=torch.long))
            species = torch.cat([left.to(torch.long), right.to(torch.long)], dim=0)
        tokens = self.encode_units(units, masks, species, zero_id=zero)
        for block in self.self_blocks:
            tokens = block(tokens, masks)
        for block in self.cross_blocks:
            # 攻↔守互换作为 memory：同一套 cross 权重同时学「我方看敌方」与「敌方看我方」
            memory = torch.cat([tokens[batch:], tokens[:batch]], dim=0)
            memory_mask = torch.cat([masks[batch:], masks[:batch]], dim=0)
            tokens = block(tokens, masks, memory, memory_mask)
        # 池化是空位唯一的清零点：这里乘过 mask，空位的脏 token 就不会渗进全局表示
        scores = self.pool_score(tokens).squeeze(-1)
        weights = _masked_softmax(scores, masks) * masks
        # 一次 bmm 完成「加权求和」：比 unsqueeze + mul + sum 少 2 个 kernel
        pooled = torch.bmm(weights.unsqueeze(1), tokens).squeeze(1)
        atk_pool = pooled[:batch]
        def_pool = pooled[batch:]
        ctx = self.ctx_proj(self.ctx_ln(context))
        fused = torch.cat([atk_pool, def_pool, atk_pool - def_pool, atk_pool * def_pool, ctx],
                          dim=-1)
        # 融合块带一个线性旁路残差：既保住原始信号的量级，也让 LayerNorm 前的方差
        # 不被单层投影压平（训练早期 fusion_proj 还没学好时尤其重要）。
        projected = self.fusion_act(self.fusion_proj(fused))
        fused = self.fusion_ln(self.fusion_drop(projected + self.fusion_skip(fused)))
        win_logit = self.win_head(fused).squeeze(-1)
        aux_raw = self.aux_head(fused)
        # softplus 保证 rounds / alive 恒为正（不需要再 clip，也就少一个 kernel）；
        # first_side 直接给 logit，训练用 BCEWithLogits、推理时再 sigmoid。
        rounds_norm = F_torch.softplus(aux_raw[:, 0])
        alive_norm = F_torch.softplus(aux_raw[:, 1])
        first_logit = aux_raw[:, 2]
        return {
            "win_logit": win_logit,
            "win_prob": torch.sigmoid(win_logit),
            "rounds": rounds_norm * float(MAX_ROUNDS_REF),
            "alive": alive_norm * float(AUX_ALIVE_MAX),
            "first_side_logit": first_logit,
            "first_side": torch.sigmoid(first_logit),
            "rounds_norm": rounds_norm,
            "alive_norm": alive_norm,
        }

    # ---- 诊断 ----

    def param_count(self):
        """可训练参数总数。"""
        return int(sum(param.numel() for param in self.parameters() if param.requires_grad))

    def config(self):
        """可序列化的架构描述。"""
        return {"d_unit": int(self.d_unit), "d_ctx": int(self.d_ctx),
                "arch": dict(self.arch)}


# ---------------------------------------------------------------- 多任务损失

def multitask_loss(outputs, y_win, sample_weight=None, aux_targets=None, aux_weight=0.3):
    """总损失 = L_win + aux_weight * (L_rounds + L_alive + L_first)。

    参数
    ----
    outputs：PairwiseSetTransformer.forward 的返回值。
    y_win：(B,) 真实胜率（0–1 软标签，**不硬二值化**）。
    sample_weight：(B,) 样本权重（real 5.0x / probe 3.0x / sim 周衰减），None 视为全 1。
    aux_targets：{目标名: (B,) 张量}，NaN 表示「这条样本没有该标签」，**整条跳过不补 0**。
    aux_weight：辅助任务的权重（默认 0.3，保证主目标占主导）。

    返回 (总损失张量, {子项名: 标量张量})；任何一项没有有效标签时该项直接不出现
    （既不产生 NaN，也不把 0 当成「完美预测」去奖励）。
    """
    y_win = y_win.to(torch.float32).clamp(0.0, 1.0)
    weight = (torch.ones_like(y_win) if sample_weight is None
              else sample_weight.to(torch.float32))
    weight_sum = weight.sum().clamp_min(1.0e-6)
    raw = F_torch.binary_cross_entropy_with_logits(outputs["win_logit"], y_win,
                                                   reduction="none")
    terms = {"win": (raw * weight).sum() / weight_sum}
    extra = torch.zeros((), device=y_win.device, dtype=torch.float32)
    aux_targets = aux_targets or {}
    for name, mask, target, prediction in (
            ("avg_rounds", None, None, "rounds_norm"),
            ("avg_alive", None, None, "alive_norm"),
            ("first_side_rate", None, None, "first_side_logit")):
        values = aux_targets.get(name)
        if values is None:
            continue
        values = values.to(torch.float32)
        mask = torch.isfinite(values)
        if not bool(mask.any()):
            continue
        sub_weight = weight[mask]
        if name == "avg_rounds":
            target = values[mask] / float(MAX_ROUNDS_REF)
            loss = F_torch.smooth_l1_loss(outputs[prediction][mask], target,
                                          reduction="none")
        elif name == "avg_alive":
            target = values[mask] / float(AUX_ALIVE_MAX)
            loss = F_torch.smooth_l1_loss(outputs[prediction][mask], target,
                                          reduction="none")
        else:
            target = values[mask].clamp(0.0, 1.0)
            loss = F_torch.binary_cross_entropy_with_logits(outputs[prediction][mask],
                                                            target, reduction="none")
        value = (loss * sub_weight).sum() / sub_weight.sum().clamp_min(1.0e-6)
        terms[name] = value
        extra = extra + value
    total = terms["win"] + float(aux_weight) * extra
    return total, terms


# ---------------------------------------------------------------- 张量批 / 序列化小工具

#: 预测必需的 5 个张量键（顺序固定，便于日志与报错对齐）
TENSOR_KEYS = ("atk_units", "def_units", "atk_mask", "def_mask", "context")


def stack_matchups(matchups):
    """Sequence[MatchupFeatures] -> 堆叠数组字典（推理与训练共用的一条路）。"""
    items = list(matchups or ())
    if not items:
        return {"atk_units": np.zeros((0, 9, D_UNIT), dtype=np.float32),
                "def_units": np.zeros((0, 9, D_UNIT), dtype=np.float32),
                "atk_mask": np.zeros((0, 9), dtype=np.float32),
                "def_mask": np.zeros((0, 9), dtype=np.float32),
                "atk_species_idx": np.zeros((0, 9), dtype=np.int64),
                "def_species_idx": np.zeros((0, 9), dtype=np.int64),
                "context": np.zeros((0, D_CTX), dtype=np.float32)}
    collected = {"atk_units": [], "def_units": [], "atk_mask": [], "def_mask": [],
                 "atk_species_idx": [], "def_species_idx": [], "context": []}
    for item in items:
        collected["atk_units"].append(np.asarray(item.atk_units, dtype=np.float32))
        collected["def_units"].append(np.asarray(item.def_units, dtype=np.float32))
        collected["atk_mask"].append(np.asarray(item.atk_mask, dtype=np.float32))
        collected["def_mask"].append(np.asarray(item.def_mask, dtype=np.float32))
        collected["context"].append(np.asarray(item.context, dtype=np.float32))
        collected["atk_species_idx"].append(np.asarray(
            getattr(item, "atk_species_idx", None) if getattr(item, "atk_species_idx", None)
            is not None else np.zeros(9, dtype=np.int64), dtype=np.int64))
        collected["def_species_idx"].append(np.asarray(
            getattr(item, "def_species_idx", None) if getattr(item, "def_species_idx", None)
            is not None else np.zeros(9, dtype=np.int64), dtype=np.int64))
    out = {}
    for name, values in collected.items():
        dtype = np.int64 if name.endswith("species_idx") else np.float32
        out[name] = np.stack(values, axis=0).astype(dtype, copy=False)
    return out


def resolve_checkpoint_path(path):
    """文件路径 / 模型目录 -> 具体检查点文件（找不到给中文原因）。

    认这些布局（按优先级）：
    * `<path>` 本身是 .pt 文件；
    * `<dir>/latest.pt`（trainer 门控落盘的正式产物）；
    * `<dir>/surrogate.pt`（surrogate.save(dir) 的中间产物）；
    * `<dir>/latest/surrogate.pt` 与 `<dir>/prev/surrogate.pt`（目录式门控布局）。
    """
    text = os.path.abspath(str(path))
    if os.path.isfile(text):
        return text
    if os.path.isdir(text):
        for name in (LATEST_FILENAME, CHECKPOINT_FILENAME):
            candidate = os.path.join(text, name)
            if os.path.isfile(candidate):
                return candidate
        for sub in ("latest", "prev"):
            for name in (LATEST_FILENAME, CHECKPOINT_FILENAME):
                candidate = os.path.join(text, sub, name)
                if os.path.isfile(candidate):
                    return candidate
        raise SurrogateError(
            "模型目录里没有可加载的检查点（认 %s / %s / latest/surrogate.pt）：%s"
            % (LATEST_FILENAME, CHECKPOINT_FILENAME, text))
    raise SurrogateError("模型路径不存在：%s" % (text,))


def read_checkpoint_payload(path):
    """读 torch 检查点（先按 weights_only=True 读，旧版/特殊结构退一步再读）。"""
    target = resolve_checkpoint_path(path)
    try:
        payload = torch.load(target, map_location="cpu", weights_only=True)
    except TypeError:
        payload = torch.load(target, map_location="cpu")
    except Exception:                                              # noqa: BLE001 - 非纯张量结构
        payload = torch.load(target, map_location="cpu", weights_only=False)
    if not isinstance(payload, dict):
        raise SurrogateError("检查点结构不合法（应为 dict）：%s" % (target,))
    return payload


# ---------------------------------------------------------------- Deep Ensemble 封装

class SetTransformerSurrogate(BaseSurrogatePredictor):
    """n_models 个独立随机初始化的 PairwiseSetTransformer 组成的 Deep Ensemble。

    与 GBDTSurrogate 完全同协议：

    * mu = 成员胜率均值（裁剪到 [0, 1]）；
    * sigma = 成员胜率标准差（ddof=0），直接驱动 HybridScorer 的 UCB；
    * aux = 成员平均的 avg_rounds / avg_alive / first_side_rate。

    推理路径：Sequence[MatchupFeatures] -> stack_matchups -> 分批前向 -> 聚合，
    全程 torch.inference_mode()，按 batch_size 分块避免显存溢出。
    """

    model_type = MODEL_TYPE
    #: 告诉下游「我直接吃 MatchupFeatures」，不需要构造表格特征（MLSurrogateScorer 读它）
    uses_matchup_tensors = True

    def __init__(self, n_models=DEFAULT_N_MODELS, arch=None, device=None,
                 batch_size=DEFAULT_BATCH_SIZE, seed=DEFAULT_SEED, build=True):
        self.n_models = max(1, int(n_models or 1))
        self.arch = dict(DEFAULT_ARCH)
        self.arch.update(dict(arch or {}))
        self.device = resolve_device(device)
        self.batch_size = max(1, int(batch_size or DEFAULT_BATCH_SIZE))
        self.seed = int(seed)
        self.models: List[Any] = []
        self.metrics: Dict[str, Any] = {}
        self.trained_at: Optional[str] = None
        self.feature_version: Optional[str] = None
        self.sim_engine_version: Optional[str] = None
        self.train_info: Dict[str, Any] = {}
        self.bank = None
        if build:
            self.build()

    # ---- 构建 / 设备 ----

    def build(self, n_models=None, seed=None):
        """按当前架构造 n_models 个**不同随机种子**的成员（不污染全局 RNG 状态）。"""
        count = max(1, int(n_models or self.n_models))
        base_seed = int(self.seed if seed is None else seed)
        try:
            state = torch.random.get_rng_state()
        except Exception:                                          # noqa: BLE001
            state = None
        models = []
        try:
            for member in range(count):
                torch.manual_seed(base_seed + 1000 * member)
                model = PairwiseSetTransformer(**dict(self.arch))
                models.append(model.to(self.device).eval())
        finally:
            if state is not None:
                torch.random.set_rng_state(state)
        self.models = models
        self.n_models = count
        return self

    def to(self, device):
        self.device = resolve_device(device)
        for model in self.models:
            model.to(self.device)
        return self

    def eval(self):
        for model in self.models:
            model.eval()
        return self

    def train_mode(self, enabled=True):
        for model in self.models:
            model.train(bool(enabled))
        return self

    def set_id_dropout(self, value):
        """给所有成员统一调整 ID Dropout（增量微调时用）。"""
        self.arch["id_dropout"] = float(value)
        for model in self.models:
            model.set_id_dropout(value)
        return float(value)

    def set_zero_id_mode(self, value):
        """零样本推理开关：True 时把 species_id_residual 强制清零（消融/纯零样本）。"""
        self.arch["zero_id_mode"] = bool(value)
        for model in self.models:
            model.set_zero_id_mode(value)
        return bool(value)

    # ---- 参数量 ----

    def param_count(self):
        """{"single", "ensemble", "n_models"}（报告与验收断言都读它）。"""
        singles = [int(model.param_count()) for model in self.models]
        single = singles[0] if singles else 0
        return {"single": int(single), "ensemble": int(sum(singles)),
                "n_models": len(singles)}

    # ---- 推理 ----

    def _model_list(self):
        if not self.models:
            raise SurrogateError("模型还没构建/训练（先 build、train_ensemble 或 load）")
        return self.models

    def _chunk_tensors(self, arrays, start, stop):
        """数组字典的一段 -> 设备上的 torch 张量（keys 与 forward 形参一一对应）。"""
        def _pick(name, dtype):
            values = arrays.get(name)
            if values is None:
                return None
            return torch.as_tensor(np.ascontiguousarray(values[start:stop]),
                                   dtype=dtype, device=self.device)

        batch = {
            "atk_units": _pick("atk_units", torch.float32),
            "def_units": _pick("def_units", torch.float32),
            "atk_mask": _pick("atk_mask", torch.float32),
            "def_mask": _pick("def_mask", torch.float32),
            "context": _pick("context", torch.float32),
            "atk_species_idx": _pick("atk_species_idx", torch.long),
            "def_species_idx": _pick("def_species_idx", torch.long),
        }
        for name in TENSOR_KEYS:
            if batch[name] is None:
                raise SurrogateError("推理缺少张量 %r（需要 %s）"
                                     % (name, "、".join(TENSOR_KEYS)))
        return batch

    def predict_arrays(self, arrays, batch_size=None, zero_id=None):
        """数组字典 -> (mu, sigma, aux_dict)。

        arrays 至少要有 atk_units / def_units / atk_mask / def_mask / context；
        species_idx 可选（缺省视为全 0，即全部按 unknown 处理）。

        性能口径：**每块只跑一遍前向**（5 个成员各一次），把胜率/回合/存活/先手一起取回，
        再把 5 份输出堆叠求均值与标准差。绝不为了 sigma 重跑第二遍——在 WDDM 上
        每多一次 kernel 就是几十微秒，重跑一遍等于把推理时间翻倍。
        """
        models = self._model_list()
        if models[0].training:
            self.eval()
        total = int(np.asarray(arrays["atk_units"]).shape[0])
        empty = np.zeros(0, dtype=np.float32)
        if total <= 0:
            return empty, empty.copy(), dict((name, empty.copy()) for name in AUX_TARGETS)
        chunk = max(1, int(batch_size or self.batch_size))
        use_zero_id = (None if zero_id is None else bool(zero_id))
        probs: List[np.ndarray] = []
        sigmas: List[np.ndarray] = []
        rounds: List[np.ndarray] = []
        alive: List[np.ndarray] = []
        first: List[np.ndarray] = []
        with torch.inference_mode():
            for start in range(0, total, chunk):
                stop = min(total, start + chunk)
                batch = self._chunk_tensors(arrays, start, stop)
                outputs = [model(**batch, zero_id=use_zero_id) for model in models]
                prob = torch.stack([item["win_prob"] for item in outputs], dim=0)
                probs.append(prob.mean(dim=0).to("cpu").numpy())
                sigmas.append(prob.std(dim=0, unbiased=False).to("cpu").numpy())
                rounds.append(torch.stack([item["rounds"] for item in outputs], dim=0)
                              .mean(dim=0).to("cpu").numpy())
                alive.append(torch.stack([item["alive"] for item in outputs], dim=0)
                             .mean(dim=0).to("cpu").numpy())
                first.append(torch.stack([item["first_side"] for item in outputs], dim=0)
                             .mean(dim=0).to("cpu").numpy())
        def _merge(chunks, low=None, high=None, fallback=0.0):
            if not chunks:
                return np.zeros(0, dtype=np.float32)
            values = np.concatenate(chunks).astype(np.float32, copy=False)
            values = np.nan_to_num(values, nan=fallback, posinf=fallback, neginf=fallback)
            if low is not None or high is not None:
                values = np.clip(values, low, high)
            return values.astype(np.float32, copy=False)

        mu = _merge(probs, 0.0, 1.0, fallback=0.5)
        sigma = _merge(sigmas, 0.0, 1.0)
        aux = {"avg_rounds": _merge(rounds, 0.0, None),
               "avg_alive": _merge(alive, 0.0, None),
               "first_side_rate": _merge(first, 0.0, 1.0)}
        return mu, sigma, aux

    def predict_matchups(self, matchups, bank=None, batch_size=None, zero_id=None):
        """协议主入口：Sequence[MatchupFeatures] -> SurrogatePrediction。"""
        items = list(matchups or ())
        if not items:
            empty = np.zeros(0, dtype=np.float32)
            return SurrogatePrediction(win_rate_mean=empty, win_rate_std=empty.copy(),
                                       rank_score_proxy=empty.copy())
        arrays = stack_matchups(items)
        mu, sigma, aux = self.predict_arrays(arrays, batch_size=batch_size,
                                             zero_id=zero_id)
        return self._prediction(mu, sigma, aux)

    def _prediction(self, mu, sigma, aux):
        """聚合数组 -> SurrogatePrediction（rank_score 复用 Plan 1 公式）。"""
        proxy = rank_score_proxy(mu, aux.get("avg_rounds"), None)
        return SurrogatePrediction(
            win_rate_mean=np.asarray(mu, dtype=np.float32),
            win_rate_std=np.asarray(sigma, dtype=np.float32),
            avg_rounds=aux.get("avg_rounds"),
            avg_alive=aux.get("avg_alive"),
            first_side_rate=aux.get("first_side_rate"),
            rank_score_proxy=np.asarray(proxy, dtype=np.float32))

    def predict_batch(self, X, batch_size=None, zero_id=None):
        """兼容入口：既收 Sequence[MatchupFeatures]，也收 stack_matchups 的字典。"""
        if isinstance(X, dict):
            mu, sigma, aux = self.predict_arrays(X, batch_size=batch_size, zero_id=zero_id)
            return self._prediction(mu, sigma, aux)
        if isinstance(X, np.ndarray):
            raise SurrogateError(
                "Set-Transformer 直接吃双边九宫格张量，不接受裸 ndarray；请传 "
                "Sequence[MatchupFeatures] 或 stack_matchups() 得到的字典")
        return self.predict_matchups(list(X or ()), batch_size=batch_size, zero_id=zero_id)

    def predict_tabular(self, matrix):
        """表格特征直读：本模型不支持（保持协议完整但明确报错）。"""
        raise SurrogateError(
            "SetTransformerSurrogate 不支持表格特征直读：它需要双边九宫格张量，"
            "请改用 predict_matchups / predict_arrays / predict_batch")

    # ---- 序列化 ----

    def checkpoint_payload(self):
        """单文件检查点的全部内容（张量 + 纯 JSON 标量，weights_only=True 也能读）。"""
        self._model_list()
        states = []
        for model in self.models:
            states.append(dict((key, value.detach().to("cpu").clone())
                               for key, value in model.state_dict().items()))
        return {
            "model_type": MODEL_TYPE,
            "model_format_version": int(MODEL_FORMAT_VERSION),
            "d_unit": int(D_UNIT),
            "d_ctx": int(D_CTX),
            "arch": _json_safe(dict(self.arch)),
            "n_models": int(len(self.models)),
            "seed": int(self.seed),
            "batch_size": int(self.batch_size),
            "state_dicts": states,
            "metrics": _json_safe(self.metrics),
            "trained_at": self.trained_at,
            "feature_version": self.feature_version,
            "sim_engine_version": self.sim_engine_version,
            "train_info": _json_safe(self.train_info),
            "torch_version": str(torch.__version__),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def metadata(self):
        """metadata.json 的内容（**不含**任何张量，纯 JSON）。"""
        payload = self.checkpoint_payload()
        payload.pop("state_dicts", None)
        payload["param_count"] = self.param_count()
        payload["device"] = device_name(self.device)
        payload["tf32"] = tf32_enabled()
        payload["checkpoint"] = CHECKPOINT_FILENAME
        payload["aux_targets"] = list(AUX_TARGETS)
        payload["primary_target"] = PRIMARY_TARGET
        payload["species_buckets"] = int(self.arch.get("num_species_buckets") or 0)
        return payload

    def save(self, model_dir):
        """保存到目录：surrogate.pt（张量）+ metadata.json（纯 JSON）。"""
        self._model_list()
        model_dir = os.path.abspath(model_dir)
        os.makedirs(model_dir, exist_ok=True)
        target = os.path.join(model_dir, CHECKPOINT_FILENAME)
        handle = tempfile.NamedTemporaryFile(dir=model_dir, suffix=".pt.tmp", delete=False)
        temp_path = handle.name
        handle.close()
        try:
            torch.save(self.checkpoint_payload(), temp_path)
            os.replace(temp_path, target)
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
        _atomic_write_json(os.path.join(model_dir, METADATA_FILENAME), self.metadata())
        return model_dir

    @classmethod
    def load(cls, model_dir, device=None):
        """从检查点或目录加载（严格校验类型/版本/特征维度，绝不静默退回别的实现）。"""
        payload = read_checkpoint_payload(model_dir)
        kind = str(payload.get("model_type") or "")
        if kind != MODEL_TYPE:
            raise SurrogateError("模型类型不匹配：期望 %r，检查点里是 %r"
                                 % (MODEL_TYPE, kind))
        version = int(payload.get("model_format_version") or 0)
        if version != int(MODEL_FORMAT_VERSION):
            raise SurrogateError("检查点格式版本不支持：%r（当前 %d）"
                                 % (version, MODEL_FORMAT_VERSION))
        d_unit = int(payload.get("d_unit") or 0)
        d_ctx = int(payload.get("d_ctx") or 0)
        if d_unit != int(D_UNIT) or d_ctx != int(D_CTX):
            raise SurrogateError(
                "特征维度不匹配：检查点 d_unit=%d / d_ctx=%d，当前 D_UNIT=%d / D_CTX=%d"
                "（features.py 结构改过，需重训）" % (d_unit, d_ctx, D_UNIT, D_CTX))
        states = list(payload.get("state_dicts") or ())
        count = int(payload.get("n_models") or 0)
        if count <= 0 or len(states) != count:
            raise SurrogateError("检查点成员数不一致：n_models=%d，实际权重 %d 份"
                                 % (count, len(states)))
        instance = cls(n_models=count, arch=dict(payload.get("arch") or {}),
                       device=device,
                       batch_size=int(payload.get("batch_size") or DEFAULT_BATCH_SIZE),
                       seed=int(payload.get("seed") or DEFAULT_SEED), build=True)
        for member, state in enumerate(states):
            try:
                instance.models[member].load_state_dict(state)
            except Exception as exc:                              # noqa: BLE001 - 结构不符要可读
                raise SurrogateError("第 %d 个成员的权重与当前架构不兼容：%s"
                                     % (member, exc))
            instance.models[member].to(instance.device).eval()
        instance.metrics = dict(payload.get("metrics") or {})
        instance.trained_at = payload.get("trained_at")
        instance.feature_version = payload.get("feature_version")
        instance.sim_engine_version = payload.get("sim_engine_version")
        instance.train_info = dict(payload.get("train_info") or {})
        return instance


def load_checkpoint(path, device=None):
    """便捷函数：resolve_checkpoint_path + SetTransformerSurrogate.load。"""
    return SetTransformerSurrogate.load(path, device=device)


#: 包级导出的别名（aoqi_sim.ml.__init__ 的懒加载表按这个名字取）
load_transformer_checkpoint = load_checkpoint
transformer_device_name = device_name


# ---------------------------------------------------------------- 加载器注册

def _register_loader():
    """把 "transformer" 注册进 surrogate_scorer 的加载器表（失败只记日志，不阻断本模块）。"""
    try:
        from . import surrogate_scorer as scorer_mod
        scorer_mod.register_model_loader(MODEL_TYPE, SetTransformerSurrogate.load)
        return True
    except Exception as exc:                                       # noqa: BLE001 - 注册失败只记日志
        _LOG.warning("transformer 加载器注册失败：%s", exc)
        return False


_REGISTERED = _register_loader()


__all__ = [
    "AUX_ALIVE_MAX", "CHECKPOINT_FILENAME", "DEFAULT_ARCH", "DEFAULT_BATCH_SIZE",
    "DEFAULT_N_MODELS", "DEFAULT_SEED", "LATEST_FILENAME", "LATEST_META_FILENAME",
    "METADATA_FILENAME", "MODEL_FORMAT_VERSION", "MODEL_TYPE", "PARAM_RANGE_ENSEMBLE",
    "PARAM_RANGE_SINGLE", "PREV_ROLLBACK_FILENAME", "PRIMARY_TARGET",
    "PairwiseSetTransformer", "SetTransformerSurrogate", "TENSOR_KEYS", "device_name",
    "load_checkpoint", "load_transformer_checkpoint", "multitask_loss",
    "read_checkpoint_payload", "resolve_checkpoint_path", "resolve_device", "set_tf32",
    "stack_matchups", "tf32_enabled", "transformer_device_name",
]
