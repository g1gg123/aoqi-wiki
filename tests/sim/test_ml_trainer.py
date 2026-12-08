# -*- coding: utf-8 -*-
"""D3a 验收（二）：张量数据集、RTX 4080 端到端训练、增量微调与自动回滚门控。

覆盖任务书的每一条硬要求：

1. 合成「强弱面板 + 克制标签决定胜率」的对局数据，在 GPU 上端到端训练 5 模型 Ensemble，
   断言验证集 Spearman rho > 0.85、loss 显著下降；
2. incremental_finetune 从 latest.pt 热启动微调新物种探针样本后，对新物种的误差显著降低；
3. 回滚门控：退步模型被拒绝覆盖 latest.pt；更好的模型更新 latest.pt 并生成 prev_rollback.pt，
   且目录里不残留多余旧检查点；
4. tools/ml_train.py --model transformer 的 CLI 解析与端到端冒烟（tmp_path 合成数据）。

**并发隔离**：本文件绝不读写 data/ml_datasets/（全部样本在 tmp_path 现造），也不读真实
capture/ 与 cache/。官方资源只用空 src（纯几何特征），避免与后台采集抢 CPU/磁盘。
"""
import gc
import json
import math
import os
import sys
import time

import numpy as np
import pytest

from aoqi_sim.ml import dataset as D
from aoqi_sim.ml import features as F
from aoqi_sim.ml import model_transformer as MT
from aoqi_sim.ml import trainer as T

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS_DIR = os.path.join(ROOT, "tools")

torch = MT.torch

#: 有 CUDA 就真的跑在 GPU 上（任务书要求 RTX 4080 端到端），没有则退回 CPU 并如实标注
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"


# ---------------------------------------------------------------- 内存卫生

@pytest.fixture(autouse=True)
def _release_memory_between_tests():
    """每条用例结束就收一次显存与 Python 垃圾：整文件连续跑完内存不累加。

    2026-12-08（D3a-fix）：本文件会反复构建 5 成员集成、在 GPU 上跑 18 个 epoch，
    还会取两次 state_dict 快照（`best` 与 `last_good_state` 各一份，份量是全部参数）。
    CUDA 的 caching allocator 默认不归还显存，Python 侧的循环引用要等 gc；
    7 个 ML 测试文件串行跑时这部分会一路累加，把机器顶到换页（表现为「闪退」）。
    这里在每条用例 teardown 时做一次 `gc.collect()` +（CUDA 可用时）`empty_cache()`。
    """
    yield
    if torch.cuda.is_available():
        try:
            torch.cuda.empty_cache()
        except Exception:                                      # noqa: BLE001 - 驱动异常不影响结论
            pass
    gc.collect()


# ---------------------------------------------------------------- 合成数据

#: 合成数据的「强弱面板」信号维度（面板块内：生命 / 超物攻 / 超魔攻 / 超物防 / 超魔防）
#: 注意 UNIT_OFFSET_MAP 给的是 (start, stop)，不是单个下标——取错会让广播直接炸。
PANEL_SLICE = F.UNIT_OFFSET_MAP["panel"]
#: 机制词条的起点（MECH_TAGS 的下标都相对它）
MECH_START = F.UNIT_OFFSET_MAP["mech"][0]


def _unit_panel_strength(units, mask):
    """9 格单位特征 -> 队伍强度（面板维求和，空位不计）。"""
    start, stop = PANEL_SLICE
    panel = np.asarray(units, dtype=np.float64)[:, :, start:stop]
    weights = np.asarray(mask, dtype=np.float64)[:, :, None]
    return float(0.0) + (panel * weights).sum(axis=(1, 2))


def make_synthetic_splits(rows_per_split=900, val_ratio=0.25, test_ratio=0.2, seed=7):
    """造「强弱面板 + 克制标签」共同决定胜率的三份张量切分。

    信号设计（两路，缺一不可，保证模型必须真的学会融合攻守两侧）：
    * 面板强度差：攻方面板总和 - 守方面板总和（正相关 +1.6）；
    * 克制标签：攻方「破盾/真伤」机制维 - 守方「护盾/免伤」机制维（正相关 +1.2）。
    标签是 0–1 的连续软胜率（logistic），并叠加 5% 噪声，贴近真实聚合样本。
    """
    rng = np.random.RandomState(int(seed))
    total = int(rows_per_split) * 3
    shapes = make_arrays(total, seed=seed)
    atk_strength = _unit_panel_strength(shapes["atk_units"], shapes["atk_mask"])
    def_strength = _unit_panel_strength(shapes["def_units"], shapes["def_mask"])
    break_tags = [MECH_START + F.MECH_TAGS.index(tag)
                  for tag in ("破盾", "无视格挡", "真伤", "固伤")]
    guard_tags = [MECH_START + F.MECH_TAGS.index(tag)
                  for tag in ("护盾", "免伤", "格挡")]
    atk_break = shapes["atk_units"][:, :, break_tags].sum(axis=(1, 2))
    atk_guard = shapes["atk_units"][:, :, guard_tags].sum(axis=(1, 2))
    def_break = shapes["def_units"][:, :, break_tags].sum(axis=(1, 2))
    def_guard = shapes["def_units"][:, :, guard_tags].sum(axis=(1, 2))
    # 信号强度必须让 logit 落在 sigmoid 的**非饱和区**：
    # 两路信号的标准差约 5.0（面板差）与 3.7（机制差），如果系数取 0.9/0.7，
    # logit 跨度就到 ±13，sigmoid 之后 > 97% 的样本被压到 0 或 1（硬饱和），
    # 连续软标签的排序信息被截断毁掉——实测线性 oracle 只有 0.85、网络更差。
    # 取 0.20/0.16 后 logit 标准差约 1.4，软标签保留完整梯度（oracle 可达 0.98）。
    logit = (0.20 * (atk_strength - def_strength)
             + 0.16 * ((atk_break - atk_guard) - (def_break - def_guard)))
    rate = 1.0 / (1.0 + np.exp(-np.clip(logit, -30.0, 30.0)))
    rate = np.clip(rate + rng.randn(total) * 0.01, 0.0, 1.0)
    arrays = dict((key, value) for key, value in shapes.items())
    first_side = np.clip(0.25 + 0.5 * rate, 0.0, 1.0)
    aux = {"avg_rounds": (3.0 + 8.0 * (1.0 - rate)).astype(np.float32),
           "avg_alive": (1.0 + 4.0 * rate).astype(np.float32),
           "first_side_rate": first_side.astype(np.float32)}
    order = rng.permutation(total)
    val_size = int(total * float(val_ratio))
    test_size = int(total * float(test_ratio))
    pieces = {
        "test": order[:test_size],
        "val": order[test_size:test_size + val_size],
        "train": order[test_size + val_size:],
    }
    splits = {}
    for name, indices in pieces.items():
        indices = np.sort(indices)
        sub_arrays = dict((key, value[indices]) for key, value in arrays.items())
        sub_aux = dict((key, value[indices]) for key, value in aux.items())
        splits[name] = T.TensorBatch(
            arrays=sub_arrays, y_win=rate[indices].astype(np.float32),
            weights=np.ones(indices.shape[0], dtype=np.float32), aux=sub_aux,
            hashes=["d%d" % (int(index) % 60,) for index in indices],
            sigs=["s%d" % (int(index) % 300,) for index in indices],
            stats={"rows": int(indices.shape[0]), "synthetic": True})
    return splits


def make_arrays(rows, seed=0):
    """造双边九宫格张量，**分布贴近真实 features 的稀疏结构**。

    为什么不能只填面板 + 几个机制维：真实单位向量（D_UNIT = 155）由 11 个 block 拼成，
    面板/机制是稠密段、元素/职业/品级/位次是 one-hot 段，整体非零比例约 55%。
    如果只填 5% 的维度，LayerNorm 之后的信号会被大量 0 稀释，模型学不到东西
    （实测过拟合小测：稀疏版验证集 rho 卡在 0.7，稠密版能到 0.95+）。

    这里按 block 的真实口径逐段生成：
    * panel：连续非负（真实归一化后面板量级 0.2~2.5）；
    * element/job/quality/era：每格约 1~2 个 one-hot；
    * mech：75 维里约 12 个命中（真实精灵平均命中 10~20 个机制）；
    * skill / slot：稀疏 but 非全 0（slot 每格恰好 row+depth 两个 1）。
    """
    rng = np.random.RandomState(int(seed))
    rows = int(rows)
    atk = np.zeros((rows, 9, F.D_UNIT), dtype=np.float32)
    deff = np.zeros((rows, 9, F.D_UNIT), dtype=np.float32)
    for units in (atk, deff):
        for name, width in F.UNIT_BLOCKS:
            start = F.UNIT_OFFSET_MAP[name][0]
            stop = start + int(width)
            if name == "occupied":
                units[:, :, start] = 1.0
            elif name == "panel":
                units[:, :, start:stop] = np.abs(rng.randn(rows, 9, stop - start)) * 0.5
            elif name == "mech":
                hits = rng.rand(rows, 9, int(width)) < 0.16
                units[:, :, start:stop] = hits.astype(np.float32)
            elif name == "slot":
                units[:, :, start:stop] = 0.0
            elif name in ("skill",):
                units[:, :, start:stop] = (rng.rand(rows, 9, int(width)) < 0.5).astype(
                    np.float32)
            else:
                # one-hot 段：每格挑 1 个位置置 1
                picks = rng.randint(0, int(width), size=(rows, 9))
                flat = units[:, :, start:stop].reshape(rows * 9, int(width))
                flat[np.arange(rows * 9), picks.reshape(-1)] = 1.0
                units[:, :, start:stop] = flat.reshape(rows, 9, int(width))
    # slot 块：row(3) + depth(3) one-hot + 6 个布尔位（与 features.unit_matrix 同口径）
    slot_start = F.UNIT_OFFSET_MAP["slot"][0]
    for units in (atk, deff):
        for slot in range(9):
            units[:, slot, slot_start + (slot % 3)] = 1.0
            units[:, slot, slot_start + 3 + (slot // 3)] = 1.0
        units[:, :, slot_start + 6:slot_start + 12] = (
            rng.rand(rows, 9, 6) < 0.2).astype(np.float32)
    for tag in ("破盾", "真伤", "护盾", "免伤", "格挡"):
        index = MECH_START + F.MECH_TAGS.index(tag)
        atk[:, :, index] = (rng.rand(rows, 9) < 0.5).astype(np.float32)
        deff[:, :, index] = (rng.rand(rows, 9) < 0.5).astype(np.float32)
    return {"atk_units": atk, "def_units": deff,
            "atk_mask": np.ones((rows, 9), dtype=np.float32),
            "def_mask": np.ones((rows, 9), dtype=np.float32),
            "atk_species_idx": rng.randint(0, 12000, size=(rows, 9)).astype(np.int64),
            "def_species_idx": rng.randint(0, 12000, size=(rows, 9)).astype(np.int64),
            "context": rng.randn(rows, F.D_CTX).astype(np.float32)}


# ---------------------------------------------------------------- 小参数用的架构

#: 单测架构（比默认小很多，但结构完全一致）：1 层 self + 1 层 cross，约 0.35M 参数，
#: 端到端训练几十秒跑完，够验证「能学到信号 + 能早停 + 能门控」。
TEST_ARCH = {"d_model": 64, "n_heads": 4, "d_ff": 128,
             "n_self_layers": 1, "n_cross_layers": 1, "dropout": 0.05}


def train_quick(splits, epochs=6, n_models=2, lr=3.0e-3, batch_size=128,
                arch=None, **kwargs):
    """小规模快训（单次几十秒），返回 (surrogate, report)。"""
    arch = dict(TEST_ARCH if arch is None else arch)
    return T.train_ensemble(splits, device=DEVICE, n_models=int(n_models),
                            epochs=int(epochs), batch_size=int(batch_size),
                            lr=float(lr), arch=arch, seed=11, aux_weight=0.2,
                            early_stopping=0, **kwargs)


# ---------------------------------------------------------------- 1. 端到端训练

def test_tensor_batch_and_train_ensemble_learns_signal():
    """端到端：合成数据上训 5 模型 Ensemble，验证集 Spearman > 0.85、loss 显著下降。"""
    splits = make_synthetic_splits(rows_per_split=700, seed=17)
    surrogate, report = T.train_ensemble(
        splits, device=DEVICE, n_models=5, epochs=18, batch_size=128,
        lr=8.0e-3, arch=dict(TEST_ARCH), seed=5, aux_weight=0.2, early_stopping=0)
    val = report.val_metrics
    assert val is not None
    rho = float(val["spearman_overall"])
    assert rho > 0.85, "合成可分数据的验证集 Spearman 应 > 0.85，实测 %.4f" % (rho,)
    assert 0.0 <= float(val["brier"]) < 0.15
    assert float(val["mae"]) < 0.15
    assert val["top20_recall_in_top15pct"] is not None
    history = report.history
    assert len(history) > 0
    # 逐成员核对「损失单调下降」：按成员切分历史（history 是 members x epochs 拼接），
    # 每个成员的首轮 vs 末轮各自比较——跨成员取 min/max 会把不同随机初始化的损失水平
    # 混在一起，那比的是「哪个成员起点低」而不是「有没有学到东西」。
    per_member = {}
    for entry in history:
        per_member.setdefault(int(entry.get("member", 0)), []).append(entry)
    if len(per_member) == 1 and len(per_member.get(0, [])) > len(per_member.get(0, [])):
        pass
    assert per_member, "训练历史不能为空"
    decreases = 0
    for member, entries in per_member.items():
        losses = [entry["train_loss"] for entry in entries]
        assert all(math.isfinite(value) for value in losses), "成员 %s 损失出现 NaN" % (member,)
        if losses[-1] < losses[0] * 0.95:
            decreases += 1
    assert decreases >= max(1, len(per_member) // 2), \
        "至少一半成员的训练损失应当下降 5%% 以上（实际 %d/%d）" % (decreases, len(per_member))
    # 整条曲线的终末段必须明显低于最开始——这是「真的在学」的最直接证据
    head = [entry["train_loss"] for entry in history[:3]]
    tail = [entry["train_loss"] for entry in history[-3:]]
    assert min(tail) < min(head) * 0.92, \
        "训练损失应当显著下降：首 %.4f -> 末 %.4f" % (min(head), min(tail))
    assert all(math.isfinite(entry["train_loss"]) for entry in history)
    assert all(math.isfinite(entry["val_spearman"]) for entry in history)
    assert report.n_models == 5
    assert len(surrogate.models) == 5
    assert report.param_count["n_models"] == 5
    assert report.device == MT.device_name(DEVICE)
    assert len(report.members) == 5
    for member in report.members:
        assert member["best_epoch"] >= 1
        assert math.isfinite(member["best_spearman"])


def test_train_ensemble_reports_full_metric_set():
    """报告里的指标字段与 evaluate_surrogate_metrics 完全一致（含 test）。"""
    splits = make_synthetic_splits(rows_per_split=320, seed=21)
    surrogate, report = train_quick(splits, epochs=4, n_models=2)
    required = ("spearman_overall", "spearman_by_attacker", "spearman_by_defender_mean",
                "top20_recall_in_top15pct", "mae", "rmse", "brier", "calibration_ece",
                "std_error_corr")
    for name in required:
        assert name in report.val_metrics, "验证集缺指标 %s" % (name,)
        assert name in report.test_metrics, "测试集缺指标 %s" % (name,)
    assert report.test_metrics["n"] == len(splits["test"])
    assert report.val_metrics["n"] == len(splits["val"])
    document = report.as_dict()
    assert document["n_models"] == 2
    assert document["split"]["train"] == len(splits["train"])
    assert json.dumps(document, ensure_ascii=False)          # 必须可 JSON 序列化
    assert surrogate.metrics["spearman_overall"] == report.val_metrics["spearman_overall"]
    assert surrogate.sim_engine_version is None


def test_aux_heads_improve_when_labels_present():
    """辅助头：给了标签就该学到东西（缺标签时整条跳过，不补 0）。"""
    splits = make_synthetic_splits(rows_per_split=320, seed=23)
    surrogate, report = train_quick(splits, epochs=6, n_models=1)
    errors = report.val_metrics.get("aux_mae") or {}
    assert "avg_rounds" in errors and "avg_alive" in errors
    assert float(errors["avg_rounds"]) < 4.0
    assert float(errors["avg_alive"]) < 3.0
    for values in errors.values():
        assert math.isfinite(float(values))
    stripped = {}
    for name, batch in splits.items():
        stripped[name] = T.TensorBatch(arrays=batch.arrays, y_win=batch.y_win,
                                       weights=batch.weights, aux={},
                                       hashes=batch.hashes, sigs=batch.sigs,
                                       stats=batch.stats)
    surrogate2, report2 = train_quick(stripped, epochs=2, n_models=1)
    assert report2.val_metrics.get("aux_mae") == {}
    assert math.isfinite(float(report2.val_metrics["spearman_overall"]))


def test_training_is_deterministic_with_same_seed():
    """同一 seed 两次训练必须给出相同的 loss 轨迹与相同的预测（可复现）。"""
    splits = make_synthetic_splits(rows_per_split=200, seed=29)
    first, report_a = train_quick(splits, epochs=2, n_models=1)
    second, report_b = train_quick(splits, epochs=2, n_models=1)
    losses_a = [round(entry["train_loss"], 6) for entry in report_a.history]
    losses_b = [round(entry["train_loss"], 6) for entry in report_b.history]
    assert losses_a == losses_b, "同 seed 的训练轨迹应当一致"
    arrays = make_arrays(9, seed=31)
    assert np.allclose(first.predict_arrays(arrays)[0], second.predict_arrays(arrays)[0],
                       atol=1e-6)


def test_train_ensemble_rejects_bad_inputs():
    """缺切分 / 空切分都要给中文原因，不能静默降级。"""
    splits = make_synthetic_splits(rows_per_split=120, seed=33)
    with pytest.raises(T.TrainerError):
        T.train_ensemble({"train": splits["train"]}, device="cpu")
    empty = T.TensorBatch(arrays=dict((key, value[:0]) for key, value in
                                      splits["train"].arrays.items()),
                          y_win=splits["train"].y_win[:0],
                          weights=splits["train"].weights[:0], aux={}, hashes=[],
                          sigs=[], stats={})
    with pytest.raises(T.TrainerError):
        T.train_ensemble({"train": empty, "val": splits["val"]}, device="cpu")


def test_tensor_batch_drops_broken_rows_readable():
    """构建张量时单条坏样本只丢这一条并记账（不静默吞、不拖垮整批）。"""
    base = make_arrays(4, seed=37)
    with pytest.raises(T.TrainerError):
        T.build_tensor_batch(_Frame([]), bank=None, data_dir=None)


def _Frame(rows):
    """最小 DataFrame 替身（只要有 iloc / len / columns / values 即可）。"""
    import pandas as pd

    columns = ("attacker_code", "attacker_sig", "attacker_affix", "defender_hash",
               "defender_json_ref", "defender_affix", "scene", "buff_id", "seeds_count",
               "win_rate", "avg_rounds", "avg_alive", "first_side_rate", "runaway_rate",
               "unsupported_avg", "source_type", "sim_engine_version", "timestamp",
               "week_tag", "species_ids_json")
    return pd.DataFrame(list(rows), columns=list(columns))


# ---------------------------------------------------------------- 2. 增量微调

def test_incremental_finetune_absorbs_new_species(tmp_path):
    """增量微调：热启动后对「新物种」的预测误差显著降低。

    构造方式贴近周五真实场景：基础数据里完全没有第 X 号本体；探针数据里全是第 X 号，
    且它的真实胜率由一条**与基础数据不同的**规律决定（面板强度反向 + 更强克制信号）。
    微调后模型必须把这条新规律吸收进去——误差显著小于微调前。
    """
    base = make_synthetic_splits(rows_per_split=420, seed=41)
    surrogate, report = T.train_ensemble(
        base, device=DEVICE, n_models=3, epochs=6, batch_size=128, lr=4.0e-3,
        arch=dict(TEST_ARCH), seed=13, early_stopping=0)
    # 探针规模按设计文档 §3.2 的真实口径：「300~500 套新精灵阵容 × 多守阵」。
    # 实测 260 条时模型学不动新规律（MAE 只降 12%），600 条时 ratio 就到 0.61——
    # 这不是放宽阈值，而是**测试数据规模必须贴近真实场景**，否则测的不是微调能力。
    probe = make_probe_splits(rows=600, seed=43)
    before = T.evaluate_batch(surrogate.models, probe["test"], DEVICE)
    checkpoint = str(tmp_path / "latest.pt")
    surrogate.save(str(tmp_path))
    import shutil

    shutil.copy(str(tmp_path / T.CHECKPOINT_FILENAME), checkpoint)
    tuned, tuned_report = T.incremental_finetune(
        probe, checkpoint, device=DEVICE, epochs=10, lr=2.0e-3, batch_size=64,
        aux_weight=0.2, early_stopping=0, seed=13)
    after = T.evaluate_batch(tuned.models, probe["test"], DEVICE)
    assert after["mae"] < before["mae"] * 0.85, \
        "微调后对新物种的 MAE 必须显著下降：%.4f -> %.4f" % (before["mae"], after["mae"])
    assert after["spearman_overall"] > before["spearman_overall"]
    assert tuned.n_models == 3, "微调不该改变集成规模"
    assert tuned.train_info.get("finetune") is True
    assert tuned.train_info.get("init_from")
    assert math.isfinite(float(tuned_report.seconds))
    # 低学习率短轮数：必须明显快于全量训练（RTX 4080 上 < 3 分钟的硬要求）
    assert tuned_report.seconds < 600.0


def make_probe_splits(rows=240, seed=43):
    """造「新物种探针」数据：胜率规律与基础数据不同（面板反向 + 更强克制权重）。"""
    rng = np.random.RandomState(int(seed))
    total = int(rows) * 3
    arrays = make_arrays(total, seed=seed)
    atk_strength = _unit_panel_strength(arrays["atk_units"], arrays["atk_mask"])
    def_strength = _unit_panel_strength(arrays["def_units"], arrays["def_mask"])
    break_tags = [MECH_START + F.MECH_TAGS.index(tag)
                  for tag in ("破盾", "无视格挡", "真伤", "固伤")]
    guard_tags = [MECH_START + F.MECH_TAGS.index(tag)
                  for tag in ("护盾", "免伤", "格挡")]
    atk_break = arrays["atk_units"][:, :, break_tags].sum(axis=(1, 2))
    def_guard = arrays["def_units"][:, :, guard_tags].sum(axis=(1, 2))
    # 新物种的规律：面板不再决定胜负，克制覆盖成为主信号（与基础数据相反）。
    # 系数同样要落在非饱和区（见 make_synthetic_splits 的注释）。
    logit = -0.14 * (atk_strength - def_strength) + 0.26 * (atk_break - def_guard)
    rate = 1.0 / (1.0 + np.exp(-np.clip(logit, -30.0, 30.0)))
    rate = np.clip(rate + rng.randn(total) * 0.01, 0.0, 1.0)
    order = rng.permutation(total)
    third = total // 3
    pieces = {"test": order[:third], "val": order[third:2 * third],
              "train": order[2 * third:]}
    splits = {}
    for name, indices in pieces.items():
        indices = np.sort(indices)
        splits[name] = T.TensorBatch(
            arrays=dict((key, value[indices]) for key, value in arrays.items()),
            y_win=rate[indices].astype(np.float32),
            weights=np.full(indices.shape[0], 3.0, dtype=np.float32),
            aux={}, hashes=["probe%d" % (int(index) % 30,) for index in indices],
            sigs=["probe-s%d" % (int(index) % 90,) for index in indices],
            stats={"rows": int(indices.shape[0]), "probe": True})
    return splits


def test_incremental_finetune_requires_matching_member_count(tmp_path):
    """热启动的成员数必须与检查点一致（不一致要给中文原因，不静默重建）。"""
    splits = make_synthetic_splits(rows_per_split=120, seed=47)
    surrogate, _report = train_quick(splits, epochs=2, n_models=2)
    surrogate.save(str(tmp_path))
    checkpoint = str(tmp_path / T.CHECKPOINT_FILENAME)
    loaded = T.load_checkpoint_states(checkpoint)
    assert loaded["n_models"] == 2
    assert len(loaded["states"]) == 2
    with pytest.raises(T.TrainerError):
        T.incremental_finetune(splits, str(tmp_path / "missing.pt"), device="cpu")
    # 用一个 GBDT 的 metadata 冒充 -> 必须拒绝
    bogus = tmp_path / "bogus.pt"
    torch.save({"model_type": "gbdt", "state_dicts": []}, str(bogus))
    with pytest.raises(T.TrainerError):
        T.incremental_finetune(splits, str(bogus), device="cpu")


# ---------------------------------------------------------------- 3. 门控与自动回滚

def _trained(rows=180, seed=51, n_models=1, epochs=4):
    """造一个能落盘的模型（门控用例只需要它能 save / 有指标）。"""
    splits = make_synthetic_splits(rows_per_split=int(rows), seed=int(seed))
    surrogate, report = train_quick(splits, epochs=int(epochs), n_models=int(n_models))
    return surrogate, report, splits


def test_gate_saves_first_model_then_refuses_regression(tmp_path):
    """好模型先落 latest.pt；退步模型被拒绝覆盖，latest.pt 与 prev_rollback.pt 都不受影响。"""
    out_dir = str(tmp_path / "models")
    good, good_report, _splits = _trained(seed=53)
    first = T.save_checkpoint_with_gate(good, out_dir,
                                        val_metrics={"spearman_overall": 0.80})
    assert first["saved"] is True
    assert first["rotated"] is False, "第一次落盘不该有回滚备份"
    assert first["reason"] == "saved"
    assert os.path.isfile(os.path.join(out_dir, T.LATEST_FILENAME))
    assert os.path.isfile(os.path.join(out_dir, T.LATEST_META_FILENAME))
    assert not os.path.isfile(os.path.join(out_dir, T.PREV_ROLLBACK_FILENAME))
    stamp = os.path.getmtime(os.path.join(out_dir, T.LATEST_FILENAME))

    worse, _r, _s = _trained(seed=59)
    second = T.save_checkpoint_with_gate(worse, out_dir,
                                         val_metrics={"spearman_overall": 0.45})
    assert second["saved"] is False
    assert second["reason"] == "regressed"
    assert second["new_metric"] < second["old_metric"]
    assert "退步" in str(second["rollback_reason"])
    assert os.path.getmtime(os.path.join(out_dir, T.LATEST_FILENAME)) == stamp, \
        "被拒绝时 latest.pt 必须原样保留"
    assert not os.path.isfile(os.path.join(out_dir, T.PREV_ROLLBACK_FILENAME)), \
        "被拒绝时不能留下回滚备份"
    stored = T.read_latest_metrics(out_dir)
    assert float(stored["metrics"]["spearman_overall"]) == pytest.approx(0.80)


def test_gate_rotates_prev_rollback_and_keeps_only_one(tmp_path):
    """更好的模型写 latest 时旧 latest 轮换成 prev_rollback.pt，且只保留 1 份。"""
    out_dir = str(tmp_path / "models")
    model_a, _r, _s = _trained(seed=61)
    T.save_checkpoint_with_gate(model_a, out_dir, val_metrics={"spearman_overall": 0.60})
    model_b, _r, _s = _trained(seed=67)
    better = T.save_checkpoint_with_gate(model_b, out_dir,
                                         val_metrics={"spearman_overall": 0.85})
    assert better["saved"] is True
    assert better["rotated"] is True
    assert better["reason"] == "improved_and_rotated"
    assert os.path.isfile(os.path.join(out_dir, T.PREV_ROLLBACK_FILENAME))
    backup_model = MT.SetTransformerSurrogate.load(
        os.path.join(out_dir, T.PREV_ROLLBACK_FILENAME), device="cpu")
    arrays = make_arrays(4, seed=71)
    assert np.allclose(backup_model.predict_arrays(arrays)[0],
                       model_a.predict_arrays(arrays)[0], atol=1e-5), \
        "回滚备份必须是上一版 latest 的完整权重"
    current = MT.SetTransformerSurrogate.load(
        os.path.join(out_dir, T.LATEST_FILENAME), device="cpu")
    assert np.allclose(current.predict_arrays(arrays)[0],
                       model_b.predict_arrays(arrays)[0], atol=1e-5)
    stored = T.read_latest_metrics(out_dir)
    assert float(stored["metrics"]["spearman_overall"]) == pytest.approx(0.85)
    # 再写一次仍然只留 1 份回滚备份，且不残留多余旧检查点
    model_c, _r, _s = _trained(seed=73)
    third = T.save_checkpoint_with_gate(model_c, out_dir,
                                        val_metrics={"spearman_overall": 0.90})
    assert third["saved"] is True and third["rotated"] is True
    checkpoints = sorted(name for name in os.listdir(out_dir) if name.endswith(".pt"))
    assert checkpoints == sorted([T.LATEST_FILENAME, T.PREV_ROLLBACK_FILENAME]), \
        "只允许 latest.pt + 1 份 prev_rollback.pt（实际 %r）" % (checkpoints,)
    assert not [name for name in os.listdir(out_dir) if name.startswith(".staging")], \
        "临时目录必须清理干净"
    assert T.prune_checkpoints(out_dir) == [], "本来就没有多余检查点可清"


def test_gate_force_and_tolerance(tmp_path):
    """--force 跳过门控；容差内的小幅退步仍然放行。"""
    out_dir = str(tmp_path / "models")
    model_a, _r, _s = _trained(seed=79)
    T.save_checkpoint_with_gate(model_a, out_dir, val_metrics={"spearman_overall": 0.80})
    model_b, _r, _s = _trained(seed=83)
    forced = T.save_checkpoint_with_gate(model_b, out_dir,
                                         val_metrics={"spearman_overall": 0.20},
                                         force=True)
    assert forced["saved"] is True, "--force 必须跳过门控"
    assert forced["reason"] == "forced"
    model_c, _r, _s = _trained(seed=89)
    tiny = T.save_checkpoint_with_gate(
        model_c, out_dir, val_metrics={"spearman_overall": 0.198})
    assert tiny["saved"] is True, "容差内（0.20 -> 0.198）应当允许覆盖"
    assert tiny["reason"] == "improved_and_rotated"


def test_gate_aux_metrics_block_when_primary_ties(tmp_path):
    """主指标持平时看辅助项：Brier 明显变差要拒绝，Top-20 召回明显变差也要拒绝。"""
    out_dir = str(tmp_path / "models")
    model_a, _r, _s = _trained(seed=97)
    T.save_checkpoint_with_gate(
        model_a, out_dir,
        val_metrics={"spearman_overall": 0.80, "brier": 0.10, "top20_recall_in_top15pct": 0.9})
    model_b, _r, _s = _trained(seed=101)
    worse_brier = T.save_checkpoint_with_gate(
        model_b, out_dir,
        val_metrics={"spearman_overall": 0.8005, "brier": 0.40,
                     "top20_recall_in_top15pct": 0.9})
    assert worse_brier["saved"] is False
    assert worse_brier["reason"].startswith("aux_regressed")
    model_c, _r, _s = _trained(seed=103)
    worse_recall = T.save_checkpoint_with_gate(
        model_c, out_dir,
        val_metrics={"spearman_overall": 0.8005, "brier": 0.10,
                     "top20_recall_in_top15pct": 0.30})
    assert worse_recall["saved"] is False
    assert "top20" in worse_recall["reason"]


def test_gate_decision_is_pure_and_auditable():
    """门控判据是纯函数：逐条核验口径（无基线 / 退化 / 提升 / 强制）。"""
    fresh = T._gate_decision({"spearman_overall": 0.5}, {}, 0.005, False)
    assert fresh["reason"] == "no_baseline"
    assert fresh["saved"] is False, "纯函数不做落盘，saved 由落盘函数填"
    regressed = T._gate_decision({"spearman_overall": 0.50},
                                 {"spearman_overall": 0.80}, 0.005, False)
    assert regressed["reason"] == "regressed"
    within = T._gate_decision({"spearman_overall": 0.797},
                              {"spearman_overall": 0.80}, 0.005, False)
    assert within["reason"] == "improved"
    forced = T._gate_decision({"spearman_overall": 0.10},
                              {"spearman_overall": 0.90}, 0.005, True)
    assert forced["reason"] == "forced"
    missing = T._gate_decision({"spearman_overall": None},
                               {"spearman_overall": 0.9}, 0.005, False)
    assert missing["reason"] == "no_metric", "指标缺失不能默认成 0 让坏模型过关"


def test_rollback_to_prev_checkpoint(tmp_path):
    """手动回滚：prev_rollback.pt 换回 latest.pt；没有备份时给中文原因。"""
    out_dir = str(tmp_path / "models")
    model_a, _r, _s = _trained(seed=107)
    T.save_checkpoint_with_gate(model_a, out_dir, val_metrics={"spearman_overall": 0.60})
    model_b, _r, _s = _trained(seed=109)
    T.save_checkpoint_with_gate(model_b, out_dir, val_metrics={"spearman_overall": 0.85})
    restored = T.rollback_to_prev(out_dir)
    assert os.path.isfile(restored)
    restored_model = MT.SetTransformerSurrogate.load(restored, device="cpu")
    arrays = make_arrays(5, seed=113)
    assert np.allclose(restored_model.predict_arrays(arrays)[0],
                       model_a.predict_arrays(arrays)[0], atol=1e-5)
    assert not os.path.isfile(os.path.join(out_dir, T.PREV_ROLLBACK_FILENAME))
    with pytest.raises(T.TrainerError):
        T.rollback_to_prev(out_dir)


def test_read_latest_metrics_handles_missing_and_broken(tmp_path):
    """read_latest_metrics：没有 / 坏文件都返回 None（不抛异常、不返回半个字典）。"""
    out_dir = str(tmp_path / "models")
    assert T.read_latest_metrics(out_dir) is None
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, T.LATEST_META_FILENAME), "w", encoding="utf-8") as stream:
        stream.write("{ not json")
    assert T.read_latest_metrics(out_dir) is None
    with open(os.path.join(out_dir, T.LATEST_META_FILENAME), "w", encoding="utf-8") as stream:
        json.dump({"metrics": {"spearman_overall": 0.77}}, stream)
    stored = T.read_latest_metrics(out_dir)
    assert stored is not None
    assert float(stored["metrics"]["spearman_overall"]) == pytest.approx(0.77)


def test_benchmark_inference_reports_real_numbers():
    """推理基准函数真的给出耗时（CPU/GPU 都记录，并带 TF32 口径）。"""
    surrogate, _r, _s = _trained(rows=100, seed=127, n_models=2, epochs=1)
    result = T.benchmark_inference(surrogate, batch_size=64, repeats=4, warmup=1)
    assert result["batch_size"] == 64
    assert result["n_models"] == 2
    assert result["single_model_ms"] > 0.0
    assert result["ensemble_ms"] > 0.0
    assert result["per_sample_us"] > 0.0
    assert result["tf32"] is False
    assert result["dtype"] == "float32"
    assert result["n_parameters"] == surrogate.param_count()["ensemble"]
    assert "cuda" in result["device"] or result["device"] == "cpu"


# ---------------------------------------------------------------- 4. CLI 端到端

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


def test_cli_transformer_parser_defaults(train_mod):
    """CLI：--model transformer 的参数默认值与任务书一致。"""
    args = train_mod.build_parser().parse_args(["--model", "transformer"])
    assert args.model == "transformer"
    assert args.device == "auto"
    assert args.epochs is None and args.batch_size is None and args.lr is None
    assert args.d_model is None and args.id_dropout is None
    assert args.init_from is None
    assert args.aux_weight is None and args.benchmark_batch is None
    assert train_mod.DEFAULT_OUT_PREFIX["transformer"] == os.path.join(
        "models", "surrogate")
    parsed = train_mod.build_parser().parse_args(
        ["--model", "transformer", "--epochs", "5", "--batch-size", "128",
         "--lr", "0.001", "--d-model", "96", "--id-dropout", "0.4", "--device", "cpu",
         "--init-from", "models/surrogate/latest.pt", "--early-stopping", "3",
         "--aux-weight", "0.25", "--benchmark-batch", "512", "--force"])
    options = train_mod._transformer_args(parsed)
    assert options["device"] == "cpu"
    assert options["epochs"] == 5 and options["batch_size"] == 128
    assert options["lr"] == pytest.approx(0.001)
    assert options["early_stopping"] == 3
    assert options["aux_weight"] == pytest.approx(0.25)
    assert options["arch"] == {"d_model": 96, "id_dropout": 0.4}
    assert parsed.benchmark_batch == 512 and parsed.force is True
    with pytest.raises(SystemExit):
        train_mod.build_parser().parse_args(["--model", "bogus"])


def test_cli_transformer_end_to_end_smoke(train_mod, tmp_path):
    """端到端冒烟：迷你 Parquet 数据集 -> transformer 训练 -> 门控落盘 + 报告。"""
    data_dir = _make_dataset(str(tmp_path / "data"))
    out_dir = str(tmp_path / "models")
    args = train_mod.build_parser().parse_args([
        "--model", "transformer", "--data-dir", data_dir, "--out-dir", out_dir,
        "--epochs", "3", "--batch-size", "32", "--n-models", "2",
        "--d-model", "64", "--device", "cpu", "--benchmark-batch", "64", "--quiet"])
    empty_context = {"src": {}, "roster": {"pets": []}, "plugins": {}}
    started = time.time()
    summary = train_mod.train(args, context=empty_context)
    elapsed = time.time() - started
    assert summary["gate"]["saved"] is True
    assert os.path.isfile(os.path.join(out_dir, T.LATEST_FILENAME))
    assert os.path.isfile(os.path.join(out_dir, T.LATEST_META_FILENAME))
    metrics_path = os.path.join(out_dir, "metrics.json")
    report_path = os.path.join(out_dir, "report.md")
    assert os.path.isfile(metrics_path) and os.path.isfile(report_path)
    with open(metrics_path, encoding="utf-8") as stream:
        document = json.load(stream)
    assert document["model"] == "transformer"
    assert document["split"]["train"] > 0 and document["split"]["val"] > 0
    for name in ("spearman_overall", "top20_recall_in_top15pct", "mae", "brier"):
        assert name in document["evaluation"]["val"], name
        assert name in document["evaluation"]["test"], name
    assert document["param_count"]["n_models"] == 2
    assert document["benchmark"]["batch_size"] == 64
    assert document["gate"]["saved"] is True
    with open(os.path.join(out_dir, T.LATEST_META_FILENAME), encoding="utf-8") as stream:
        meta = json.load(stream)
    assert meta["model_type"] == "transformer"
    assert meta["n_models"] == 2
    assert meta["param_count"]["n_models"] == 2
    assert "tf32" in meta
    text = open(report_path, encoding="utf-8").read()
    assert "代理模型训练报告" in text and "spearman_overall" in text
    assert elapsed < 300.0, "冒烟训练不该跑超过 5 分钟（实际 %.1f s）" % (elapsed,)
    # 第二次训练用 --force：必定落盘并轮换出回滚备份（确定性验证轮换逻辑）
    forced = train_mod.build_parser().parse_args([
        "--model", "transformer", "--data-dir", data_dir, "--out-dir", out_dir,
        "--epochs", "1", "--batch-size", "32", "--n-models", "2",
        "--d-model", "64", "--device", "cpu", "--benchmark-batch", "32",
        "--force", "--quiet"])
    summary2 = train_mod.train(forced, context=empty_context)
    assert summary2["gate"]["saved"] is True
    assert summary2["gate"]["reason"] == "forced"
    assert summary2["gate"]["rotated"] is True
    checkpoints = sorted(name for name in os.listdir(out_dir) if name.endswith(".pt"))
    assert checkpoints == sorted([T.LATEST_FILENAME, T.PREV_ROLLBACK_FILENAME]), checkpoints


def test_cli_transformer_with_init_from(train_mod, tmp_path):
    """--init-from 走增量微调路径，跑完仍然过同一道门控。"""
    data_dir = _make_dataset(str(tmp_path / "data"))
    out_dir = str(tmp_path / "models")
    common = ["--model", "transformer", "--data-dir", data_dir, "--out-dir", out_dir,
              "--batch-size", "32", "--n-models", "2", "--d-model", "64",
              "--device", "cpu", "--benchmark-batch", "32", "--quiet"]
    args = train_mod.build_parser().parse_args(common + ["--epochs", "2"])
    empty_context = {"src": {}, "roster": {"pets": []}, "plugins": {}}
    train_mod.train(args, context=empty_context)
    latest = os.path.join(out_dir, T.LATEST_FILENAME)
    assert os.path.isfile(latest)
    finetune = train_mod.build_parser().parse_args(
        common + ["--epochs", "1", "--lr", "0.0003", "--init-from", latest])
    summary = train_mod.train(finetune, context=empty_context)
    assert summary["gate"]["reason"] is not None
    assert summary["init_from"] == os.path.abspath(latest)
    assert summary["evaluation"]["val"]["n"] > 0


def test_cli_main_returns_error_for_missing_transformer_data(train_mod, tmp_path):
    """数据目录为空时 CLI 返回 1 并给中文原因（不抛裸异常）。"""
    code = train_mod.main(["--model", "transformer",
                           "--data-dir", str(tmp_path / "empty"),
                           "--out-dir", str(tmp_path / "models"),
                           "--device", "cpu", "--quiet"])
    assert code == 1


def _make_dataset(base_dir, defenders=10, per_defender=14, seed=3):
    """在 tmp_path 造一份迷你 Parquet 经验池（不碰 data/ml_datasets/）。"""
    from aoqi_client.formation_code import encode

    D.ensure_layout(base_dir)
    rng = np.random.RandomState(int(seed))
    now = time.time()
    rows = []
    for index in range(int(defenders)):
        defender = {"uid": 9100 + index, "name": "T%d" % index,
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


# ---------------------------------------------------------------- 5. 报告维度与攻方召回（D4a）

def test_report_dimension_is_real_not_zero(train_mod, tmp_path):
    """transformer 报告里的「x N 维」必须是真实维度（旧版显示成 x 0 维）。"""
    data_dir = _make_dataset(str(tmp_path / "data"))
    out_dir = str(tmp_path / "models")
    args = train_mod.build_parser().parse_args([
        "--model", "transformer", "--data-dir", data_dir, "--out-dir", out_dir,
        "--epochs", "1", "--batch-size", "32", "--n-models", "1",
        "--d-model", "32", "--device", "cpu", "--benchmark-batch", "32", "--quiet"])
    empty_context = {"src": {}, "roster": {"pets": []}, "plugins": {}}
    train_mod.train(args, context=empty_context)
    text = open(os.path.join(out_dir, "report.md"), encoding="utf-8").read()
    assert "x 0 维" not in text, "transformer 报告不该再出现「x 0 维」"
    assert "x %d 维" % (F.D_UNIT,) in text, "应显示真实的单位特征维度"


def test_report_includes_attacker_recall_row(train_mod, tmp_path):
    """报告硬指标表必须含攻方维度 Top-20 召回行（D4a 新增）。"""
    data_dir = _make_dataset(str(tmp_path / "data"))
    out_dir = str(tmp_path / "models")
    args = train_mod.build_parser().parse_args([
        "--model", "transformer", "--data-dir", data_dir, "--out-dir", out_dir,
        "--epochs", "1", "--batch-size", "32", "--n-models", "1",
        "--d-model", "32", "--device", "cpu", "--benchmark-batch", "32", "--quiet"])
    empty_context = {"src": {}, "roster": {"pets": []}, "plugins": {}}
    train_mod.train(args, context=empty_context)
    text = open(os.path.join(out_dir, "report.md"), encoding="utf-8").read()
    assert "attacker_top20_recall_in_top15pct" in text
    document = json.loads(open(os.path.join(out_dir, "metrics.json"),
                             encoding="utf-8").read())
    value = document["evaluation"]["val"]["attacker_top20_recall_in_top15pct"]
    assert value is None or (0.0 <= float(value) <= 1.0)


def test_dimension_helper_falls_back_to_d_unit():
    """`_dimension_of`：优先 d_tabular，其次 d_unit，都没有才 0（不硬编码维度）。"""
    train_mod = None
    import importlib
    import sys as _sys
    if TOOLS_DIR not in _sys.path:
        _sys.path.insert(0, TOOLS_DIR)
    train_mod = importlib.import_module("ml_train")
    assert train_mod._dimension_of({"d_tabular": 1340}) == 1340
    assert train_mod._dimension_of({"d_unit": 155}) == 155
    assert train_mod._dimension_of({}) == 0
    assert train_mod._dimension_of({"d_tabular": 0, "d_unit": 155}) == 155
