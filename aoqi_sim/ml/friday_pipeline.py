# -*- coding: utf-8 -*-
"""周五一键新精灵强阵发现编排（周五深度学习阵容发现 · D4a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md
  §2（数据流与飞轮）、§3.2（主动学习探针）、§4 阶段三（自博弈）、§6（工作流集成）、§8（风险）

五步全自动闭环（`run_friday_discover`）
--------------------------------------
1. **特征与虚拟实例准备**：加载 context；`--virtual-species` / 不在背包的 `new_species`
   自动走 `augment_roster_with_virtual_species` 造虚拟满配实例（报告中显式标注）；
2. **冷启动主动探针**：`ConstraintModel` + `SolverConstraints(must_include_species=...)`
   采样结构多样的新精灵合法阵，在分层抽取的锚点守阵上跑 `probe_seeds` 颗种子
   （**严格跳过 `runaway_rate > 0`**），落盘 `data/ml_datasets/friday_probes/<week>-probe.parquet`；
3. **增量微调 + 防退步门控**：历史经验池 + 真实战报 + 本周探针按 5x/3x/周衰减加权，
   从 `models/surrogate/latest.pt` 热启动，经 `save_checkpoint_with_gate` 落盘（退步自动回滚）；
4. **求解器大范围寻优 + 对照评级 + 高保真精评**：`MLSurrogateScorer` + `HybridScorer`（UCB）
   驱动候选进化海选，Top `verify_top_k` 在代表性守阵池 + 独立留出守阵上真跑 `verify_seeds` 颗，
   算加权通吃率 + Wilson 95% 区间 + 最克/最怕守阵 + 养成差距；同时评估**不含新精灵的对照组**，
   给出 `delta_win_rate` 与环境评级（T0/T1/T2/T3）；可选跑自博弈轮次；
5. **产物**：`report.md`（一页纸实战简报，含红线声明）与 `candidates.json`（结构化，可被
   Web UI 与 `weekend_feedback.sync_ml_feedback` 消费）。

历史周五零样本回测（`run_historical_friday_backtest`）
--------------------------------------------------
给定一只已上线的主力核心：① 用 `exclude_species` 把它从历史数据里**完全抹除**后训旧模型；
② 按周五流程对该核心跑主动探针 + 增量微调；③ 在独立留出守阵上比较「模型引导发现的 Top-5
含新核心强阵」与「无模型纯随机合法采样 Top-5」的真实胜率，输出结构化回测报告。

两条硬口径
----------
1. **红线必须写全**：报告里逐条列出阵容中 `"status": "待验证"` 的插件、虚拟满配精灵、
   以及「模拟参考 / 养成不自动同步」的声明——这是设计文档 §8 的第一条风险对策。
2. **单点失败不毁全流程**：探针、微调、自博弈、养成差距分析任何一步失败都记 `notes`
   并继续（产物仍要有 report.md 与 candidates.json），但**核心的精评失败要抛中文错误**——
   没跑过真跑的推荐不能当推荐发出去。

Python 3.8 语法红线：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

_LOG = logging.getLogger(__name__)

#: 默认场景（与设计文档 §6 的 `--mode ranked` 对齐）
DEFAULT_MODE = "ranked"
#: 模式 -> 场景名（与 `arena_config.scene_of_mode` 同口径，这里内置一份避免导入重依赖）
MODE_SCENES = {"ranked": "排位赛", "rank": "排位赛",
               "arena_classic": "经典竞技场", "classic": "经典竞技场",
               "arena_legend": "传奇竞技场", "legend": "传奇竞技场"}
#: 默认输出目录模板（相对仓库根；`week` 会填进去）
DEFAULT_OUT_TEMPLATE = os.path.join("tmp", "weekly", "{week}", "discover")
#: 默认模型目录（与 ml_train 的 transformer 输出一致）
DEFAULT_MODEL_DIR = os.path.join("models", "surrogate")
#: 默认经验池根目录
DEFAULT_DATA_DIR = os.path.join("data", "ml_datasets")
#: 探针样本权重（设计文档 §5.2：probe 3.0x；真实战报 5.0x 由 dataset 负责）
PROBE_WEIGHT = 3.0
#: 环境评级阈值（新精灵边际胜率增益 delta_win_rate）
RATING_T0 = 0.15
RATING_T1 = 0.08
RATING_T2 = 0.02
#: Wilson 区间的置信水平（报告口径；`recommend_eval.wilson_interval` 用的是同一个 z）
WILSON_Z = 1.959963984540054
#: 环境评级要求的最小对照场次（实验组 + 对照组各自的总场次下限）。
#: 为什么是 120：Wilson 95% 区间在半数胜率、n=120 时半宽约 0.09，正好与 T1 阈值同量级；
#: 低于它，0.08 的差额还在区间噪声里，硬评 T1 就是误导。
MIN_RATING_SAMPLES = 120


class FridayPipelineError(RuntimeError):
    """周五发现流程中的可读错误（中文原因）。"""


# ---------------------------------------------------------------- 配置

@dataclass
class FridayDiscoverConfig:
    """一次周五发现的全部旋钮（默认值与设计文档 §6 对齐：无人值守 15~25 分钟）。

    字段顺序刻意与「命令行参数顺序」一致，`to_dict()` 直接进 candidates.json 的 `config` 段。
    """

    week: str = ""
    #: 本周 Tier 1 / Tier 2 PVP 新精灵**本体** raceId（皮肤会被自动归到本体）
    new_species: Tuple[int, ...] = ()
    #: 尚未抽到 / 不在背包的新精灵（走虚拟满配实例；与 new_species 合并去重）
    virtual_species: Tuple[int, ...] = ()
    mode: str = DEFAULT_MODE
    roster_path: Optional[str] = None
    capture_dir: Optional[str] = None
    data_dir: Optional[str] = None
    model_dir: Optional[str] = None
    out_dir: Optional[str] = None
    #: 探针/精评的进程数（默认 6：31.65 GB 机器上低内存安全；`ml_collect.safe_workers` 还会再收敛）
    workers: int = 6
    #: 探针要采多少套新精灵阵容
    probe_samples: int = 300
    #: 锚点守阵数量（分层抽取，覆盖不同骨架/防御之力）
    anchor_defenders: int = 20
    #: 探针每种阵容跑几颗种子（设计文档 §3.2：1~2 颗）
    probe_seeds: int = 1
    #: 精评 Top-K 套
    verify_top_k: int = 40
    #: 精评每套跑几颗种子（3 颗起才有分辨力）
    verify_seeds: int = 3
    #: 增量微调轮数
    finetune_epochs: int = 8
    #: 自博弈轮数（0 = 跳过；设计文档 §4 阶段三建议 3~5 轮）
    self_play_rounds: int = 0
    #: 跳过微调（模型不可用 / 只想快速看结果时）
    skip_finetune: bool = False
    seed: int = 42
    #: `new_species` 里有不在背包的精灵时是否自动补虚拟实例
    auto_virtual: bool = True
    #: 对照组规模（不含新精灵的同池强阵数量）
    control_samples: int = 24
    #: 精评时「代表性守阵池」的最大条数（独立留出另有 `holdout_defenders` 条）
    verify_defenders: int = 12
    #: 独立留出守阵条数（**不参与**任何搜索/模型训练，只用于报告）
    holdout_defenders: int = 6
    #: 求解器海选时先进化的候选池规模（未给时按 `probe_samples` 的 4 倍取）
    search_candidates: Optional[int] = None
    #: 是否把精评产生的模拟结果回流到 `data/ml_datasets/sim_rollouts/`
    write_back: bool = True

    def __post_init__(self):
        self.new_species = tuple(int(item) for item in (self.new_species or ()))
        self.virtual_species = tuple(int(item) for item in (self.virtual_species or ()))
        if not self.week:
            raise FridayPipelineError("week 不能为空（例如 2026-12-06）")
        if self.mode not in MODE_SCENES:
            raise FridayPipelineError("mode 只能是 %s（收到 %r）"
                                      % ("、".join(sorted(set(MODE_SCENES))), self.mode))
        if not (self.new_species or self.virtual_species):
            raise FridayPipelineError("至少给一只新精灵（new_species 或 virtual_species）")
        for name in ("workers", "probe_samples", "anchor_defenders", "probe_seeds",
                     "verify_top_k", "verify_seeds", "finetune_epochs", "self_play_rounds",
                     "control_samples", "verify_defenders", "holdout_defenders"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise FridayPipelineError("%s 应为整数（收到 %r）" % (name, value))
        if self.workers < 1:
            raise FridayPipelineError("workers 至少 1（收到 %d）" % (self.workers,))
        if self.probe_samples < 1:
            raise FridayPipelineError("probe_samples 至少 1（收到 %d）" % (self.probe_samples,))
        if self.anchor_defenders < 1:
            raise FridayPipelineError("anchor_defenders 至少 1（收到 %d）"
                                      % (self.anchor_defenders,))
        if self.verify_top_k < 1:
            raise FridayPipelineError("verify_top_k 至少 1（收到 %d）" % (self.verify_top_k,))
        if self.verify_seeds < 1:
            raise FridayPipelineError("verify_seeds 至少 1（收到 %d）" % (self.verify_seeds,))
        if self.self_play_rounds < 0:
            raise FridayPipelineError("self_play_rounds 不能为负（收到 %d）"
                                      % (self.self_play_rounds,))

    @property
    def scene(self):
        """模式 -> 场景名（排位赛 / 经典竞技场 / 传奇竞技场）。"""
        return MODE_SCENES[self.mode]

    @property
    def all_species(self):
        """全部新精灵（显式 + 虚拟，去重保序）。"""
        out = []
        for race in list(self.new_species) + list(self.virtual_species):
            if int(race) not in out:
                out.append(int(race))
        return tuple(out)

    def resolve(self, root=None):
        """把相对路径按仓库根解析成绝对路径 -> 新的 config（不改原对象）。

        `out_dir` 未给时按 `tmp/weekly/<week>/discover` 生成（**不是** %TEMP%，
        设计文档 §6 要求产物留在仓库 tmp/ 下便于 Web UI 查看）。
        """
        import dataclasses

        root = os.path.abspath(root or _default_root())

        def _abs(path, default):
            value = path or default
            text = os.path.expanduser(str(value))
            return text if os.path.isabs(text) else os.path.abspath(os.path.join(root, text))

        out = dataclasses.replace(
            self,
            out_dir=_abs(self.out_dir, DEFAULT_OUT_TEMPLATE.format(week=self.week)),
            data_dir=_abs(self.data_dir, DEFAULT_DATA_DIR),
            model_dir=_abs(self.model_dir, DEFAULT_MODEL_DIR),
            # capture_dir 默认就是 <仓库>/capture：`ml_collect.load_defenders` 与
            # `run_batches` 都靠它找守阵池，缺省 None 会让「什么都没配」的一键流程直接失败。
            capture_dir=_abs(self.capture_dir, "capture"),
            roster_path=_abs(self.roster_path, os.path.join("output", "roster.json")))
        return out

    def to_dict(self):
        """可序列化表达（candidates.json 的 config 段）。"""
        return {"week": self.week, "new_species": list(self.new_species),
                "virtual_species": list(self.virtual_species), "mode": self.mode,
                "scene": self.scene, "roster_path": self.roster_path,
                "capture_dir": self.capture_dir, "data_dir": self.data_dir,
                "model_dir": self.model_dir, "out_dir": self.out_dir,
                "workers": int(self.workers), "probe_samples": int(self.probe_samples),
                "anchor_defenders": int(self.anchor_defenders),
                "probe_seeds": int(self.probe_seeds),
                "verify_top_k": int(self.verify_top_k),
                "verify_seeds": int(self.verify_seeds),
                "finetune_epochs": int(self.finetune_epochs),
                "self_play_rounds": int(self.self_play_rounds),
                "skip_finetune": bool(self.skip_finetune), "seed": int(self.seed),
                "auto_virtual": bool(self.auto_virtual),
                "control_samples": int(self.control_samples),
                "verify_defenders": int(self.verify_defenders),
                "holdout_defenders": int(self.holdout_defenders),
                "search_candidates": self.search_candidates,
                "write_back": bool(self.write_back)}


def _default_root():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------------- 小工具

def wilson_interval(wins, total, z=WILSON_Z):
    """Wilson 95% 置信区间（不依赖 recommend_eval，便于纯函数单测）。

    公式与 `recommend_eval.wilson_interval` 逐位一致：
    `(p + z^2/2n ± z*sqrt(p(1-p)/n + z^2/4n^2)) / (1 + z^2/n)`。
    `total <= 0` 时返回 (0.0, 1.0)（没有样本就没有结论，绝不给 0 冒充「必输」）。
    """
    total = int(total)
    wins = int(wins)
    if total <= 0:
        return 0.0, 1.0
    p = max(0.0, min(1.0, float(wins) / float(total)))
    n = float(total)
    z2 = float(z) * float(z)
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denom
    margin = float(z) * math.sqrt(max(0.0, p * (1.0 - p) / n + z2 / (4.0 * n * n))) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


def rating_of(delta_win_rate, meets_min_samples=True):
    """新精灵边际胜率增益 -> 环境评级（T0/T1/T2/T3）。

    阈值口径（写死在常量里，报告与单测共用）：
    * `>= 0.15` -> **T0 必抽核爆**（单卡直接改变环境）；
    * `>= 0.08` -> **T1 强势体系核**（能当体系核心上位）；
    * `>= 0.02` -> **T2 对策补强**（特定体系/对局里有用）；
    * 其余      -> **T3 暂不推荐**（当前引擎口径下没有可测量的增益）。

    `meets_min_samples=False`（对照组或实验组样本太少）时一律降级为 T3 并在报告里写明
    「证据不足」——**绝不拿几百场以下的差值当 T0 发出去**。
    """
    if delta_win_rate is None:
        return "T3", "没有可用的对照数据（缺实验组或对照组）"
    value = float(delta_win_rate)
    if not meets_min_samples:
        return "T3", "样本量不足（< %d 场），差额只作参考、不下结论" % (MIN_RATING_SAMPLES,)
    if value >= RATING_T0:
        return "T0", "边际胜率增益 %.3f >= %.2f：单卡直接改变环境" % (value, RATING_T0)
    if value >= RATING_T1:
        return "T1", "边际胜率增益 %.3f >= %.2f：可作体系核心上位" % (value, RATING_T1)
    if value >= RATING_T2:
        return "T2", "边际胜率增益 %.3f >= %.2f：特定体系/对局补强" % (value, RATING_T2)
    return "T3", "边际胜率增益 %.3f < %.2f：当前引擎口径下没有可测量的增益" % (value, RATING_T2)


def _atomic_write_json(path, payload):
    """原子写 JSON（先写 .tmp 再 os.replace，断电不产生半个文件）。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    handle_path = path + ".tmp"
    with open(handle_path, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
    os.replace(handle_path, path)
    return path


def _mean(values):
    values = [float(item) for item in (values or ()) if _is_number(item)]
    return (sum(values) / float(len(values))) if values else None


def _is_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _as_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 1. 上下文与虚拟实例

def _load_context(config, log=None):
    """加载官方资源 + 背包 + 插件（离线；`reuse=True` 让同进程多次调用共用一份）。"""
    log = log or (lambda *_a, **_k: None)
    from .. import recommend_eval as eval_mod

    context = eval_mod.load_context(roster_path=config.roster_path, reuse=True,
                                    log=lambda *_a, **_k: None)
    if config.capture_dir:
        context["capture_dir"] = os.path.abspath(config.capture_dir)
    log("上下文就绪：图鉴 %d 条、背包 %d 只、插件 %d 个"
        % (len(context.get("src", {}).get("dictionary") or {}),
           len((context.get("roster") or {}).get("pets") or ()),
           len(context.get("plugins") or {})))
    return context


def _prepare_virtual_species(config, context, log=None):
    """给不在背包的新精灵造虚拟满配实例 -> (报告 dict, 显式虚拟的 raceId 列表)。

    口径（设计文档 §8「新精灵插件刚写完还没进背包」一条）：
    * 背包里**有**该本体 -> 什么都不做（绝不覆盖真实养成）；
    * 背包里**没有** -> 只有显式 `virtual_species` 或 `auto_virtual=True` 时才补；
    * 补出来的实例号从 800 万起（`features.VIRTUAL_INSTANCE_BASE`），报告里逐个列出。
    """
    from . import features as feat_mod

    log = log or (lambda *_a, **_k: None)
    report = {"requested": list(config.all_species), "added": {}, "skipped": [],
              "warnings": [], "owned": [], "auto": []}
    roster = context.get("roster") or {}
    src = context.get("src") or {}
    bank = feat_mod.SpeciesFeatureBank(src, roster, plugins={})
    owned = set()
    for pet in roster.get("pets") or ():
        if not isinstance(pet, dict):
            continue
        base = bank.base_of(pet.get("race_id"))
        if base is not None:
            owned.add(int(base))
    missing = []
    for race in config.all_species:
        base = bank.base_of(race) or int(race)
        if int(base) in owned:
            report["owned"].append(int(base))
        else:
            missing.append((int(race), int(base)))
    wanted = []
    for race, base in missing:
        explicit = int(race) in config.virtual_species or int(base) in config.virtual_species
        if explicit:
            wanted.append(int(base))
        elif config.auto_virtual:
            wanted.append(int(base))
            report["auto"].append(int(base))
        else:
            report["skipped"].append({"race_id": int(race), "base_race_id": int(base),
                                      "reason": "不在背包且未开启 auto_virtual"})
    if not wanted:
        if missing:
            log("虚拟实例：%d 只新精灵不在背包，且未开启 auto_virtual（报告会标注）"
                % (len(missing),))
        return report, []
    result = feat_mod.augment_roster_with_virtual_species(roster, src, wanted)
    report["added"] = dict((int(key), int(value)) for key, value in (result or {}).get("added", {}).items())
    report["skipped"].extend(result.get("skipped") or [])
    report["warnings"].extend(result.get("warnings") or [])
    log("虚拟实例：新增 %d 只满配模板精灵（%s）"
        % (len(report["added"]),
           "、".join("%d -> 实例 %d" % (key, value)
                    for key, value in sorted(report["added"].items())) or "无"))
    return report, [int(key) for key in report["added"]]


# ---------------------------------------------------------------- 2. 主动探针

def sample_probe_genomes(context, species, count, mode=None, seed=42, log=None):
    """采样 `count` 套**必定包含**指定新精灵的合法阵容（主动学习探针的候选池）。

    用 Plan 1 的 `ConstraintModel.sample_diverse` + `SolverConstraints(must_include_species=...)`，
    与求解器同一套合法性门禁；`sample_diverse` 多给 30% 再截断（它会去重/跳过非法）。
    """
    from ..solver.constraints import (DEFAULT_MAX_DRAGONS, DEFAULT_MAX_PSYCHICS,
                                      ConstraintModel, SolverConstraints,
                                      count_dragons, count_psychics)
    from ..solver.genome import LineupGenome

    log = log or (lambda *_a, **_k: None)
    wanted = [int(item) for item in (species or ()) if _as_int(item) is not None]
    if not wanted:
        raise FridayPipelineError("探针采样需要至少一只新精灵")
    constraints = SolverConstraints(mode=mode, must_include_species=tuple(wanted),
                                     max_dragons=DEFAULT_MAX_DRAGONS,
                                     max_psychics=DEFAULT_MAX_PSYCHICS)
    ask = max(int(count), int(math.ceil(float(count) * 1.3)))
    with ConstraintModel(context["src"], context["roster"], constraints) as model:
        genomes = model.sample_diverse(ask, seed=int(seed))
    genomes = [item for item in (genomes or ()) if isinstance(item, LineupGenome)]
    # 龙尊上限（硬约束）双保险：`sample_diverse` 已守，这里再拦一次（防外部热启动漏判）
    src = context.get("src") or {}
    genomes = [item for item in genomes
               if count_dragons(src, item.bases()) <= int(DEFAULT_MAX_DRAGONS)
               and count_psychics(src, item.bases()) <= int(DEFAULT_MAX_PSYCHICS)]
    if len(genomes) > int(count):
        genomes = genomes[:int(count)]
    log("探针候选：%d 套（要求必含 %s，实际采样 %d 套）"
        % (len(genomes), "、".join(str(item) for item in wanted), ask))
    if not genomes:
        raise FridayPipelineError("探针采样为空：新精灵 %s 无法组出合法阵容"
                                  % ("、".join(str(item) for item in wanted),))
    return genomes


# ---------------------------------------------------------------- 守阵池

def load_defenders(config, context, log=None):
    """加载守阵池 -> (代表性池, 独立留出池)，都带 `hash` / `opponent` / `scene`。

    分层口径（`anchor_defenders` / `verify_defenders` 条代表性池 + `holdout_defenders` 条留出）：
    * 先按 `DefenderSpec.defender_stratum` 的同一套思路分层（模式 / 防御之力 / 主力数 / 骨架桶），
      每层内按名次-战力排序后均匀取，保证覆盖不同体系而不是只取前几名；
    * 留出池从**剩余**里均匀取，绝不与代表性池重叠（报告里的「独立留出」就是真的不重叠）。
    """
    from .. import arena as arena_mod
    from ..ml.dataset import defender_hash

    log = log or (lambda *_a, **_k: None)
    # 兜底：注入的 context（单测/上层复用）可能没有 capture_dir，按 config 补一次。
    # 真实流程里 `_load_context` 已写好；这里只是让「显式传 context」也走同一条路径。
    capture_dir = context.get("capture_dir") or (config.capture_dir if config else None)
    if not capture_dir or not os.path.isdir(capture_dir):
        raise FridayPipelineError("capture 目录不可用：%s（先跑排行榜守阵抓取）"
                                  % (capture_dir,))
    data = arena_mod.load(capture_dir)
    rows = []
    seen = set()
    # **必须按场景过滤**（2026-12-09 实测踩过）：守阵抓包里同时有排位/经典/传奇三类，
    # 而传奇竞技场的主精灵上限是 5、排位与经典是 6。混池的后果是「按 ranked 采样的 6 主阵容」
    # 一撞上传奇守阵就报「左阵：主精灵最多 5 只」，整批真跑 0 场成功（实测 12/12 失败）。
    # 所以只留 `config.scene` 的守阵；该场景一条都没有时**明确报错**，不静默换场景。
    wanted_scene = config.scene
    matched = 0
    for task in data.get("tasks") or ():
        scene = task.get("scene") or config.scene
        if scene != wanted_scene:
            continue
        matched += 1
        for defend in task.get("defends") or ():
            try:
                opponent = arena_mod.opponent_of(defend)
            except Exception as exc:                           # noqa: BLE001 - 单条坏守阵跳过
                log("守阵跳过（%s）" % (exc,))
                continue
            digest = defender_hash(opponent)
            if digest in seen:
                continue
            seen.add(digest)
            rows.append({"hash": digest, "opponent": opponent, "scene": scene,
                         "buff_id": opponent.get("defense_buff"),
                         "rank": defend.get("rank"), "name": opponent.get("name"),
                         "task": task.get("key")})
    if not rows:
        raise FridayPipelineError(
            "capture 里没有场景「%s」的可用守阵：%s（共扫描 %d 个场景任务）"
            % (wanted_scene, capture_dir, matched))
    wanted = max(1, int(config.anchor_defenders) + int(config.verify_defenders))
    pool = _stratified_pick(rows, wanted, list(rows), config.seed)
    # 代表性池 = 精评池（含锚点）；留出池从**剩下的**里挑，保证严格不重叠
    used = set(item["hash"] for item in pool)
    rest = [item for item in rows if item["hash"] not in used]
    holdout = _stratified_pick(rest, int(config.holdout_defenders), list(rows),
                               int(config.seed) + 7919)
    if not pool:
        raise FridayPipelineError("守阵分层抽样为空（守阵池 %d 条）" % (len(rows),))
    log("守阵池：%d 条 -> 精评池 %d 条 / 独立留出 %d 条"
        % (len(rows), len(pool), len(holdout)))
    return pool, holdout, rows


def _stratified_pick(rows, count, reference, seed):
    """按 (模式, 防御之力, 主力数, 骨架桶) 分层均匀取 `count` 条。"""
    count = max(0, int(count))
    if count <= 0 or not rows:
        return []
    if len(rows) <= count:
        return list(rows)
    from ..solver.objectives import DefenderSpec

    buckets: Dict[Any, List[Dict[str, Any]]] = {}
    for row in rows:
        try:
            spec = DefenderSpec.from_opponent(row["opponent"],
                                              scene_name=row.get("scene"),
                                              rank=row.get("rank"))
            key = _stratum_of(spec)
        except Exception:                                      # noqa: BLE001 - 分层失败归同层
            key = ("-", 0, 0, 0)
        buckets.setdefault(key, []).append(row)
    keys = sorted(buckets, key=lambda item: str(item))
    for key in keys:
        buckets[key].sort(key=lambda row: (0 if row.get("rank") is not None else 1,
                                           _as_int(row.get("rank")) or 10 ** 6,
                                           str(row.get("hash"))))
    out: List[Dict[str, Any]] = []
    cursor: Dict[Any, int] = dict((key, 0) for key in keys)
    while len(out) < count:
        advanced = False
        for key in keys:
            if len(out) >= count:
                break
            position = cursor[key]
            bucket = buckets[key]
            if position >= len(bucket):
                continue
            out.append(bucket[position])
            cursor[key] = position + 1
            advanced = True
        if not advanced:
            break
    return out


def _stratum_of(spec):
    """守阵分层键（模式, 防御之力, 主力数, 骨架桶）——**只读结构，不看战力**。"""
    try:
        from ..solver.objectives import defender_races, _stable_hash

        races = defender_races(getattr(spec, "opponent", None))
        core = tuple(sorted(set(races))[:3])
        bucket = (_stable_hash("|".join(str(item) for item in core)) % 7) if core else 7
        return (str(getattr(spec, "mode", None) or "-"),
                int(getattr(spec, "defense_buff", None) or 0),
                min(len(races), 8), int(bucket))
    except Exception:                                          # noqa: BLE001 - 结构拿不到归同层
        return ("-", 0, 0, 0)


# ---------------------------------------------------------------- 3. 真跑批处理

@dataclass
class RunSummary:
    """一次批量真跑的汇总（探针与精评共用同一份结构）。"""

    records: List[Dict[str, Any]] = field(default_factory=list)
    failures: List[Dict[str, Any]] = field(default_factory=list)
    battles: int = 0
    seconds: float = 0.0
    runaway_dropped: int = 0
    skipped: int = 0
    path: Optional[str] = None
    workers: Optional[Dict[str, Any]] = None
    notes: List[str] = field(default_factory=list)

    def as_dict(self):
        return {"records": len(self.records), "failures": len(self.failures),
                "battles": int(self.battles), "seconds": round(float(self.seconds), 3),
                "runaway_dropped": int(self.runaway_dropped),
                "skipped": int(self.skipped), "path": self.path,
                "workers": dict(self.workers or {}), "notes": list(self.notes or ())}


def run_batches(context, genomes, defenders, seeds=1, workers=6, category="friday_probes",
                partition=None, data_dir=None, source_type="probe", engine_tag=None,
                mode=None, bans=None, log=None, dry_run=False, flush=200,
                max_battles=None, progress_every=0.0):
    """在守阵池上批量真跑 -> RunSummary（**严格跳过 runaway**，可增量落盘）。

    实现口径（与 `tools/ml_collect` 的统计口径一致，但**单进程 + 低内存**）：
    * 逐条候选 x 守阵调用 `recommend_eval.build_input` + `run_seeds` + `aggregate_runs`；
    * `runaway_rate > 0` 的记录**不入库**（设计文档 §5.2 防污染铁律），只计数；
    * 每 `flush` 条调一次 `dataset.append_records`（增量落盘，进程崩了也不白跑）；
    * `dry_run=True` 只算计划量不跑仿真（CLI 的 `--dry-run` 用它）。

    为什么不用多进程：本机 31.65 GB 要留足余量给 IDE/浏览器，而周五探针只有几百套候选、
    单进程已经够快（实测约 40~80 场/秒）；`workers` 只用于**记录**与 `SimulatorScorer` 的
    精评路径（那条路径有自己的 EvalPool）。
    """
    from .. import recommend_eval as eval_mod
    from . import dataset as D

    log = log or (lambda *_a, **_k: None)
    started = time.perf_counter()
    summary = RunSummary()
    seed_list = list(range(max(1, int(seeds))))
    planned = len(list(genomes or ())) * len(list(defenders or ())) * len(seed_list)
    if dry_run:
        summary.notes.append("dry_run：计划 %d 场（%d 套候选 x %d 条守阵 x %d 颗种子）"
                             % (planned, len(list(genomes or ())),
                                len(list(defenders or ())), len(seed_list)))
        summary.battles = planned
        summary.notes.append("workers 参数只影响精评路径（批量采集是单进程低内存实现）")
        return summary
    pending: List[Dict[str, Any]] = []
    caches: Dict[str, Any] = {}
    burst = 0
    last_log = time.perf_counter()
    for defender in defenders or ():
        key = str(defender.get("hash") or "")
        cache = caches.get(key)
        if cache is None:
            try:
                cache = eval_mod.DefenderCache(context, defender.get("opponent") or {},
                                               scene_name=str(defender.get("scene")
                                                              or "排位赛"))
            except Exception as exc:                           # noqa: BLE001 - 单条守阵失败跳过
                summary.failures.append({"defender": key,
                                         "reason": "守阵装配失败：%s" % (exc,)})
                continue
            caches[key] = cache
        for genome in genomes or ():
            if max_battles is not None and summary.battles >= int(max_battles):
                summary.notes.append("达到 max_battles=%d，提前结束" % (int(max_battles),))
                break
            code = None
            try:
                code = genome.to_formation_code(context["roster"], context["src"])
            except Exception as exc:                           # noqa: BLE001 - 单套失败不影响整批
                summary.failures.append({"reason": "阵型代码生成失败：%s" % (exc,),
                                         "signature": genome.signature()})
                continue
            try:
                inp, _warnings = eval_mod.build_input(cache, code, affix=genome.affix,
                                                      mode=mode, bans=bans)
                runs = eval_mod.run_seeds(inp, seed_list, context.get("plugins") or {})
            except Exception as exc:                           # noqa: BLE001 - 单套失败不影响整批
                summary.failures.append({"reason": "仿真失败：%s" % (exc,), "code": code})
                continue
            summary.battles += len(runs)
            stats = eval_mod.aggregate_runs(runs)
            if float(stats.get("runaway_rate") or 0.0) > 0.0:
                summary.runaway_dropped += 1
                continue
            record = {
                "attacker_code": code,
                "attacker_sig": genome.signature(),
                "attacker_affix": int(genome.affix or 0),
                "defender_hash": key,
                "defender_json_ref": "defenders_index.json#%s" % (key,),
                "defender_affix": int(cache.affix or 0),
                "scene": str(defender.get("scene") or "排位赛"),
                "buff_id": defender.get("buff_id"),
                "seeds_count": len(seed_list),
                "win_rate": float(stats.get("win_rate") or 0.0),
                "avg_rounds": stats.get("avg_rounds"),
                "avg_alive": stats.get("avg_alive"),
                "first_side_rate": stats.get("first_side_rate"),
                "runaway_rate": 0.0,
                "unsupported_avg": float(stats.get("unsupported_avg") or 0.0),
                "source_type": source_type,
                "sim_engine_version": (engine_tag or "aoqi_sim.d4a"),
                "timestamp": float(time.time()),
                "week_tag": (partition or D.week_tag_of(time.time())),
                "species_ids_json": json.dumps(sorted(set(int(base)
                                                       for base in genome.bases())),
                                               ensure_ascii=False),
                # 只用于本轮报告的内存字段（落盘前会被 normalize_record 丢掉）
                "_stats": {"wilson_lower": stats.get("wilson_lower"),
                           "wilson_upper": stats.get("wilson_upper"),
                           "total": stats.get("total"),
                           "wins": stats.get("wins"),
                           "avg_enemy_kill_rate": stats.get("avg_enemy_kill_rate")},
            }
            summary.records.append(record)
            if data_dir:
                pending.append(record)
            burst += 1
            if data_dir and len(pending) >= int(flush):
                result = D.append_records(pending, category, partition or "probe",
                                          base_dir=data_dir,
                                          defenders=dict((item["hash"],
                                                          D.defender_canonical(
                                                              item["opponent"]))
                                                         for item in defenders))
                summary.path = result.get("path")
                pending = []
            if progress_every and time.perf_counter() - last_log >= float(progress_every):
                last_log = time.perf_counter()
                log("真跑进度：%d 场（%d 条有效），%.1f 场/秒"
                    % (summary.battles, len(summary.records),
                       summary.battles / max(1.0e-6, time.perf_counter() - started)))
    if data_dir and pending:
        result = D.append_records(pending, category, partition or "probe",
                                  base_dir=data_dir,
                                  defenders=dict((item["hash"],
                                                  D.defender_canonical(item["opponent"]))
                                                 for item in defenders))
        summary.path = result.get("path")
    summary.seconds = time.perf_counter() - started
    summary.skipped = planned - summary.battles
    summary.workers = {"requested": int(workers or 1), "applied": 1,
                       "reason": "批量采集是单进程低内存实现（留足内存给 IDE/浏览器）"}
    log("真跑完成：%d 场 / %d 条有效（丢弃 runaway %d 条、失败 %d 条），%.1f s，%.1f 场/秒"
        % (summary.battles, len(summary.records), summary.runaway_dropped,
           len(summary.failures), summary.seconds,
           summary.battles / max(1.0e-6, summary.seconds)))
    return summary


# ---------------------------------------------------------------- 4. 增量微调

#: 全量模型目录里的 latest 文件（与 trainer/model_transformer 的约定一致）
LATEST_FILENAME = "latest.pt"


def build_finetune_frame(config, week_partition, log=None):
    """读历史经验池 + 本周探针 -> (DataFrame, 统计)。

    权重口径完全交给 `dataset.compute_sample_weights`（real 5.0x / probe 3.0x / sim 周衰减），
    本函数**不二次缩放**——两个地方各缩一次会把 probe 放大到 9x，实测会让微调只认探针。
    """
    from . import dataset as D

    log = log or (lambda *_a, **_k: None)
    frame = D.load_dataset(base_dir=config.data_dir, filter_clean=True)
    stats = {"rows": int(len(frame))}
    if not len(frame):
        raise FridayPipelineError("经验池为空：%s（先跑 tools/ml_collect.py 采集样本）"
                                  % (config.data_dir,))
    stats["by_source"] = dict((str(key), int(value))
                              for key, value in frame["source_type"].value_counts().items())
    stats["probe_rows"] = int((frame["source_type"].astype(str) == "probe").sum())
    log("微调数据：%d 条（来源 %s）" % (len(frame), stats["by_source"]))
    return frame, stats


def finetune_surrogate(config, context, log=None, progress=None):
    """增量微调（RTX 4080，默认 8 轮）-> 结果 dict（含门控结论）。

    失败时**不抛**：返回 `{"ok": False, "reason": ...}` 让上层继续用旧模型（周五一键不能被
    「今天没装 torch」拖死）；门控拒绝覆盖时 `saved=False`，旧模型保持不动。
    """
    log = log or (lambda *_a, **_k: None)
    from . import dataset as D

    started = time.perf_counter()
    result = {"ok": False, "saved": False, "reason": None, "seconds": 0.0,
              "data": {}, "gate": None, "device": None, "epochs": int(config.finetune_epochs)}
    try:
        from . import features as feat_mod
        from . import trainer as trainer_mod
    except Exception as exc:                                   # noqa: BLE001 - 缺 torch 要可读
        result["reason"] = "缺少 PyTorch，跳过微调：%s" % (exc,)
        log(result["reason"])
        return result
    latest = os.path.join(config.model_dir or "", LATEST_FILENAME)
    if not os.path.isfile(latest):
        result["reason"] = "没有可热启动的检查点：%s（先跑 tools/ml_train.py --model transformer）"
        result["reason"] = result["reason"] % (latest,)
        log(result["reason"])
        return result
    frame, stats = build_finetune_frame(config, config.week, log=log)
    result["data"] = stats
    parts = D.split_by_defender_group(frame, val_ratio=0.15, test_ratio=0.10,
                                      seed=int(config.seed))
    weights = D.compute_sample_weights(parts["train"], use_seeds=True)
    bank = feat_mod.SpeciesFeatureBank(context.get("src") or {},
                                       context.get("roster") or {},
                                       plugins=context.get("plugins"))
    log("构建张量切分（train %d / val %d / test %d）…"
        % (len(parts["train"]), len(parts["val"]), len(parts["test"])))
    splits = trainer_mod.build_splits(parts, bank, data_dir=config.data_dir,
                                      weights=weights, log=lambda *_a, **_k: None)
    surrogate, report = trainer_mod.incremental_finetune(
        splits, latest, bank=bank, data_dir=config.data_dir, log=log,
        epochs=int(config.finetune_epochs), seed=int(config.seed))
    decision = trainer_mod.save_checkpoint_with_gate(
        surrogate, config.model_dir, val_metrics=report.val_metrics, progress=log)
    if decision.get("saved"):
        trainer_mod.prune_checkpoints(config.model_dir)
    result.update({"ok": True, "saved": bool(decision.get("saved")),
                   "reason": decision.get("reason"), "gate": dict(decision or {}),
                   "device": report.device,
                   "val": dict(report.val_metrics or {}),
                   "test": dict(report.test_metrics or {}),
                   "init_from": os.path.abspath(latest)})
    result["seconds"] = time.perf_counter() - started
    log("增量微调完成：%.1f s（%s），门控：%s"
        % (result["seconds"], report.device, result["reason"]))
    return result


# ---------------------------------------------------------------- 5. 寻优与精评

def load_surrogate_or_none(config, log=None):
    """加载 latest 预测器（GBDT 或 Set-Transformer，按 metadata 自动识别）；失败返回 None。"""
    log = log or (lambda *_a, **_k: None)
    try:
        from .surrogate_scorer import load_surrogate_predictor

        predictor = load_surrogate_predictor(config.model_dir)
        log("代理模型：%s（%s）" % (type(predictor).__name__, config.model_dir))
        return predictor
    except Exception as exc:                                   # noqa: BLE001 - 没有模型也能跑
        log("代理模型不可用（改用纯模拟器搜索）：%s" % (exc,))
        return None


def rank_candidates(config, context, genomes, defenders, predictor=None, top_k=None,
                    beta=0.25, log=None):
    """对候选排序 -> (排序后的候选列表, 打分器统计)。

    有代理模型时用 `MLSurrogateScorer` + `HybridScorer`（UCB = mu + beta*sigma，只把
    Top-K 送去真跑）；没有代理模型时退回 `SimulatorScorer` 的粗筛（种子少、只排序不精评）。
    """
    from ..solver.objectives import DefenderSpec
    from ..solver.scorer import EvalBudget, SimulatorScorer

    log = log or (lambda *_a, **_k: None)
    top_k = int(top_k or max(1, len(list(genomes or ()))))
    specs = []
    for item in defenders or ():
        try:
            specs.append(DefenderSpec.from_opponent(item.get("opponent") or {},
                                                    scene_name=item.get("scene"),
                                                    rank=item.get("rank")))
        except Exception:                                      # noqa: BLE001 - 单条守阵跳过
            continue
    if not specs:
        raise FridayPipelineError("寻优需要至少一条可装配守阵")
    stats: Dict[str, Any] = {"scorer": "simulator", "top_k": int(top_k),
                             "candidates": len(list(genomes or ()))}
    if predictor is not None:
        from . import features as feat_mod
        from . import surrogate_scorer as scorer_mod

        bank = feat_mod.SpeciesFeatureBank(context.get("src") or {},
                                           context.get("roster") or {},
                                           plugins=context.get("plugins"))
        surrogate = scorer_mod.MLSurrogateScorer(predictor=predictor, bank=bank,
                                                defenders=specs, context=context)
        simulator = SimulatorScorer(context, specs, workers=1,
                                    max_sim_calls=max(32, top_k * 3))
        try:
            target = scorer_mod.build_hybrid_scorer(surrogate, simulator,
                                                    top_k=top_k, beta=beta)
            results = list(target.score_batch(list(genomes), specs,
                                              EvalBudget(seeds=(0,), stage="search")))
            stats.update({"scorer": "hybrid", "verified": int(getattr(target, "verified", 0) or 0),
                          "predicted": int(getattr(target, "predicted", 0) or 0),
                          "sim_calls": int(getattr(simulator, "sim_calls", 0))})
        finally:
            try:
                simulator.close()
            except Exception:                                  # noqa: BLE001 - 收尾不能抛
                pass
    else:
        simulator = SimulatorScorer(context, specs, workers=1,
                                    max_sim_calls=max(32, top_k * 2))
        try:
            results = list(simulator.score_batch(list(genomes), specs,
                                                 EvalBudget(seeds=(0,), stage="search")))
            stats.update({"sim_calls": int(getattr(simulator, "sim_calls", 0))})
        finally:
            try:
                simulator.close()
            except Exception:                              # noqa: BLE001
                pass
    order = sorted(range(len(results)),
                   key=lambda index: (-float(getattr(results[index], "rank_score", 0.0) or 0.0),
                                      index))
    ranked = [list(genomes)[index] for index in order]
    stats["ranked"] = len(ranked)
    log("候选排序：%d 套 -> Top %d（%s）" % (len(ranked), min(top_k, len(ranked)),
                                         stats["scorer"]))
    return ranked, stats


def verify_candidates(config, context, genomes, defenders, seeds=None, log=None):
    """高保真精评：逐套候选 x 逐条守阵真跑 -> 汇总（含 Wilson 区间与最克守阵）。

    返回 `{"items": [...], "defenders": [...], "seconds": ...}`；每项带
    `code / signature / win_rate / wilson_lower / wilson_upper / worst_defender /
    `best_defender / per_defender / total_battles`。
    """
    log = log or (lambda *_a, **_k: None)
    seed_list = list(range(max(1, int(seeds or config.verify_seeds))))
    summary = run_batches(context, genomes, defenders, seeds=len(seed_list),
                          workers=int(config.workers), data_dir=None,
                          source_type="probe", log=lambda *_a, **_k: None)
    by_sig: Dict[str, List[Dict[str, Any]]] = {}
    for record in summary.records:
        by_sig.setdefault(str(record.get("attacker_sig")), []).append(record)
    items = []
    for genome in genomes:
        signature = genome.signature()
        rows = by_sig.get(signature) or []
        if not rows:
            continue
        battles = max(1, sum(int((row.get("_stats") or {}).get("total") or 0) for row in rows))
        wins = sum(int((row.get("_stats") or {}).get("wins") or 0) for row in rows)
        rate = float(wins) / float(battles)
        lower, upper = wilson_interval(wins, battles)
        per = [{"defender": row.get("defender_hash"),
                "win_rate": float(row.get("win_rate") or 0.0),
                "scene": row.get("scene")} for row in rows]
        per.sort(key=lambda item: (item["win_rate"], str(item["defender"])))
        items.append({"code": rows[0].get("attacker_code"), "signature": signature,
                      "genome": genome, "win_rate": rate,
                      "wilson_lower": lower, "wilson_upper": upper,
                      "wins": int(wins), "total_battles": int(battles),
                      "worst_defender": per[0]["defender"] if per else None,
                      "worst_win_rate": per[0]["win_rate"] if per else None,
                      "best_defender": per[-1]["defender"] if per else None,
                      "best_win_rate": per[-1]["win_rate"] if per else None,
                      "per_defender": per})
    items.sort(key=lambda item: (-float(item["win_rate"]), -float(item["wilson_lower"])))
    log("高保真精评：%d 套候选 x %d 条守阵 x %d 颗种子 = %d 场，%d 套有结果"
        % (len(genomes), len(defenders), len(seed_list), summary.battles, len(items)))
    return {"items": items, "defenders": list(defenders), "seconds": summary.seconds,
            "battles": int(summary.battles), "failures": list(summary.failures),
            "runaway_dropped": int(summary.runaway_dropped)}


def build_control_group(context, config, species, count=None, seed=None, log=None):
    """对照组：**不含**新精灵的同池强阵（用于算 `delta_win_rate` 边际增益）。

    口径要点：对照组必须与实验组**同一批守阵、同样种子数、同样 Top-K 机制**，
    唯一差别是「阵容里不许出现新精灵本体」。用 `ConstraintModel` 采样后逐条剔除，
    拿到 `count` 套为止（采不到就如实少给，绝不冻结用空列表充数）。
    """
    from ..solver.constraints import (DEFAULT_MAX_DRAGONS, DEFAULT_MAX_PSYCHICS,
                                      ConstraintModel, SolverConstraints,
                                      count_dragons, count_psychics)
    from ..solver.genome import LineupGenome

    log = log or (lambda *_a, **_k: None)
    src = context.get("src") or {}

    def dragon_count(genome):
        try:
            return count_dragons(src, genome.bases())
        except Exception:                                      # noqa: BLE001 - 判定失败按超限
            return int(DEFAULT_MAX_DRAGONS) + 1

    def psychic_count(genome):
        try:
            return count_psychics(src, genome.bases())
        except Exception:                                      # noqa: BLE001 - 判定失败按超限
            return int(DEFAULT_MAX_PSYCHICS) + 1

    wanted = set(int(item) for item in (species or ()))
    allowed = set()
    for race in wanted:
        allowed.add(int(race))
    count = int(count or config.control_samples)
    if count <= 0:
        return []
    constraints = SolverConstraints(mode=config.mode, max_dragons=DEFAULT_MAX_DRAGONS,
                                    max_psychics=DEFAULT_MAX_PSYCHICS)
    ask = max(count * 4, count + 32)
    out: List[Any] = []
    seen = set()
    with ConstraintModel(context["src"], context["roster"], constraints) as model:
        for attempt in range(3):
            try:
                genomes = model.sample_diverse(ask, seed=int(seed or config.seed) + 101 * attempt)
            except Exception:                              # noqa: BLE001 - 采样失败就少给
                genomes = []
            for genome in genomes or ():
                if not isinstance(genome, LineupGenome):
                    continue
                # 龙尊上限（硬约束）双保险：对照组同样不许出现 3 龙尊
                if dragon_count(genome) > int(DEFAULT_MAX_DRAGONS):
                    continue
                if psychic_count(genome) > int(DEFAULT_MAX_PSYCHICS):
                    continue
                bases = set(int(base) for base in genome.bases())
                if bases & allowed:
                    continue
                signature = genome.signature()
                if signature in seen:
                    continue
                seen.add(signature)
                out.append(genome)
                if len(out) >= count:
                    break
            if len(out) >= count:
                break
    log("对照组：%d 套不含新精灵的合法强阵" % (len(out),))
    return out[:count]


def analyze_lineup_gaps(context, code, defenders=None, log=None):
    """单套阵容的养成差距（复用 `recommend_jobs.analyze_build_gaps`，**容错不崩**）。

    设计文档 §6 要求报告里写「养成差距提示」：这里把 `analyze_build_gaps` 的结构化结果
    压成报告要用的几行（每只精灵的 severity + 摘要），任何异常都退化成空列表 + 中文原因。
    """
    log = log or (lambda *_a, **_k: None)
    try:
        from .. import recommend_jobs as jobs_mod

        opponent = None
        for item in defenders or ():
            opponent = item.get("opponent") if isinstance(item, dict) else None
            if opponent:
                break
        report = jobs_mod.analyze_build_gaps(code=code, opponent=opponent,
                                             roster=context.get("roster") or {})
    except Exception as exc:                                   # noqa: BLE001 - 差距分析绝不能崩
        log("养成差距分析失败（不影响推荐）：%s" % (exc,))
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, exc),
                "items": [], "summary": None}
    items = []
    for item in (report.get("items") or ())[:8]:
        items.append({"name": item.get("name"), "race_id": item.get("species_id"),
                      "owned": bool(item.get("owned")),
                      "severity": item.get("severity"),
                      "summary": item.get("summary")})
    return {"available": True, "items": items,
            "summary": dict(report.get("summary") or {}),
            "reference": dict(report.get("reference") or {}),
            "redlines": list(report.get("redlines") or ())}


def build_complementary_pack(items, size=3):
    """从精评结果里挑 2~3 套**互补**阵容（覆盖不同最克守阵 + 胜率层次）。

    互补口径（不依赖聚类，简单可解释）：
    1. 第 1 套永远是最强的（最高胜率）；
    2. 之后每次挑「最克守阵与已选**都不同**、且胜率最高」的那套；
    3. 若凑不到不同最克守阵，就按胜率依次补齐（绝不为了「看起来互补」硬塞弱阵）。
    """
    size = max(1, int(size))
    ranked = sorted(items or (), key=lambda item: (-float(item.get("win_rate") or 0.0),
                                                    -float(item.get("wilson_lower") or 0.0)))
    if not ranked:
        return []
    picked = [ranked[0]]
    used_worst = set([ranked[0].get("worst_defender")])
    for item in ranked[1:]:
        if len(picked) >= size:
            break
        worst = item.get("worst_defender")
        if worst in used_worst:
            continue
        used_worst.add(worst)
        picked.append(item)
    for item in ranked:
        if len(picked) >= size:
            break
        if item in picked:
            continue
        picked.append(item)
    return picked[:size]


# ---------------------------------------------------------------- 6. 主流程

def run_friday_discover(config, log=None, context=None, predictor=None, dry_run=False):
    """五步全自动闭环（细节见模块文档）。返回结果 dict（同时落盘 report.md / candidates.json）。

    `context` / `predictor` 可注入（单测里复用已加载资源与假模型）；不传则自己加载。
    `dry_run=True` 只做第 1 步（准备虚拟实例 + 守阵池 + 探针候选采样）并输出计划量，
    不跑任何仿真、不写经验池、不训练。
    """
    log = log or (lambda *_a, **_k: None)
    started = time.perf_counter()
    config = config.resolve()
    os.makedirs(config.out_dir, exist_ok=True)
    result: Dict[str, Any] = {
        "week": config.week, "config": config.to_dict(), "notes": [],
        "warnings": [], "virtual": {}, "probe": {}, "finetune": {},
        "search": {}, "verify": {}, "control": {}, "rating": {},
        "recommendations": [], "complementary": [], "redlines": {},
        "self_play": {}, "gaps": {}, "seconds": 0.0,
        "paths": {"report": os.path.join(config.out_dir, "report.md"),
                  "candidates": os.path.join(config.out_dir, "candidates.json")},
    }
    # ---- 第 1 步：上下文 + 虚拟实例 ----
    log("第 1/5 步：加载资源与准备虚拟实例…")
    context = context or _load_context(config, log=log)
    virtual_report, virtual_added = _prepare_virtual_species(config, context, log=log)
    result["virtual"] = virtual_report
    unverified = _unverified_of(context, config.all_species)
    if unverified:
        log("红线：新精灵里有 %d 条「待验证」插件（报告会列出）" % (len(unverified),))
    defenders, holdout, all_defenders = load_defenders(config, context, log=log)
    result["defenders"] = {"pool": len(defenders), "holdout": len(holdout),
                           "all": len(all_defenders),
                           "pool_keys": [item["hash"] for item in defenders],
                           "holdout_keys": [item["hash"] for item in holdout]}
    # ---- 第 2 步：冷启动主动探针 ----
    log("第 2/5 步：冷启动主动探针（%d 套 x %d 条锚点守阵 x %d 颗种子）…"
        % (config.probe_samples, min(len(defenders), config.anchor_defenders),
           config.probe_seeds))
    probes = sample_probe_genomes(context, config.all_species, config.probe_samples,
                                  mode=config.mode, seed=config.seed, log=log)
    anchors = defenders[:max(1, min(len(defenders), int(config.anchor_defenders)))]
    if dry_run:
        planned = run_batches(context, probes, anchors, seeds=config.probe_seeds,
                              data_dir=None, log=log, dry_run=True)
        result["probe"] = {"genomes": len(probes), "anchors": len(anchors),
                           "planned_battles": planned.battles, "dry_run": True,
                           "notes": list(planned.notes or ())}
        result["notes"].append("dry_run：只做资源准备与采样，未跑仿真、未训练、未写盘")
        result["seconds"] = time.perf_counter() - started
        result["dry_run"] = True
        log("dry_run 完成：计划 %d 场探针仿真" % (planned.battles,))
        return result
    probe_partition = "%s-probe" % (config.week,)
    probe_run = run_batches(context, probes, anchors, seeds=config.probe_seeds,
                            workers=config.workers,
                            category="friday_probes", partition=probe_partition,
                            data_dir=config.data_dir, source_type="probe",
                            log=log, progress_every=15.0)
    result["probe"] = dict(probe_run.as_dict(), genomes=len(probes),
                           anchors=len(anchors))
    log("探针：%d 场 / %d 条（丢弃 runaway %d 条）-> %s"
        % (probe_run.battles, len(probe_run.records), probe_run.runaway_dropped,
           probe_run.path or "未落盘"))
    # ---- 第 3 步：增量微调 ----
    if config.skip_finetune:
        log("第 3/5 步：跳过增量微调（--skip-finetune）")
        result["finetune"] = {"ok": False, "saved": False, "reason": "skipped"}
    else:
        log("第 3/5 步：RTX 4080 增量微调（%d 轮）…" % (config.finetune_epochs,))
        result["finetune"] = finetune_surrogate(config, context, log=log)
    # 微调后重新加载预测器（权重可能已更新；门控拒绝时仍是旧模型）
    if predictor is None:
        predictor = load_surrogate_or_none(config, log=log)
    # ---- 第 4 步：寻优 + 对照 + 精评 ----
    log("第 4/5 步：求解器大范围寻优 + 高保真精评…")
    search_count = int(config.search_candidates or max(config.probe_samples * 2, 120))
    search_pool = _extend_pool(probes, context, config, search_count, log=log)
    ranked, search_stats = rank_candidates(config, context, search_pool, defenders,
                                           predictor=predictor,
                                           top_k=config.verify_top_k, log=log)
    result["search"] = dict(search_stats, pool=len(search_pool))
    finalists = ranked[:max(1, int(config.verify_top_k))]
    verify = verify_candidates(config, context, finalists, defenders,
                               seeds=config.verify_seeds, log=log)
    holdout_result = {}
    if holdout:
        top_codes = verify["items"][:max(3, min(5, len(verify["items"])))]
        holdout_result = verify_candidates(config, context,
                                          [item["genome"] for item in top_codes],
                                          holdout, seeds=config.verify_seeds, log=log)
    result["verify"] = {"items": [_item_view(item) for item in verify["items"]],
                        "battles": verify["battles"],
                        "seconds": round(float(verify["seconds"]), 3),
                        "runaway_dropped": verify["runaway_dropped"],
                        "failures": verify["failures"][:5],
                        "holdout": [{"signature": item["signature"],
                                     "code": item.get("code"),
                                     "win_rate": item["win_rate"],
                                     "wilson_lower": item["wilson_lower"],
                                     "wilson_upper": item["wilson_upper"],
                                     "total_battles": item["total_battles"]}
                                    for item in (holdout_result.get("items") or ())],
                        "holdout_battles": int(holdout_result.get("battles") or 0)}
    # ---- 对照组：不含新精灵的同池强阵 ----
    control_genomes = build_control_group(context, config, config.all_species,
                                          count=config.control_samples,
                                          seed=config.seed, log=log)
    control = {}
    if control_genomes:
        control_ranked, _control_stats = rank_candidates(
            config, context, control_genomes, defenders, predictor=predictor,
            top_k=max(1, min(len(control_genomes), len(finalists))), log=log)
        control_top = control_ranked[:max(1, min(len(control_ranked), len(finalists)))]
        control_verify = verify_candidates(config, context, control_top, defenders,
                                           seeds=config.verify_seeds, log=log)
        control = {"items": [_item_view(item) for item in control_verify["items"]],
                   "battles": control_verify["battles"],
                   "best_win_rate": (control_verify["items"][0]["win_rate"]
                                     if control_verify["items"] else None),
                   "mean_win_rate": _mean([item["win_rate"]
                                           for item in control_verify["items"]])}
    else:
        result["notes"].append("没能构造对照组（不含新精灵的合法阵容采不到），边际增益记为 None")
    result["control"] = control
    # ---- 边际增益与环境评级 ----
    best_verify = result["verify"]["items"][0] if result["verify"]["items"] else None
    delta = None
    if best_verify is not None and control.get("best_win_rate") is not None:
        delta = float(best_verify["win_rate"]) - float(control["best_win_rate"])
    total_battles = int(result["verify"].get("battles") or 0)
    control_battles = int(control.get("battles") or 0)
    enough = (total_battles >= MIN_RATING_SAMPLES and control_battles >= MIN_RATING_SAMPLES)
    grade, reason = rating_of(delta, meets_min_samples=enough)
    result["rating"] = {"grade": grade, "reason": reason, "delta_win_rate": delta,
                        "meets_min_samples": bool(enough),
                        "verify_battles": total_battles,
                        "control_battles": control_battles,
                        "thresholds": {"T0": RATING_T0, "T1": RATING_T1, "T2": RATING_T2,
                                       "min_battles": MIN_RATING_SAMPLES}}
    log("新精灵环境评级：%s（边际增益 %s）—— %s"
        % (grade, "None" if delta is None else "%.4f" % delta, reason))
    # ---- 推荐阵容 + 互补包 + 养成差距 ----
    top_items = result["verify"]["items"][:max(1, min(5, len(result["verify"]["items"])))]
    result["recommendations"] = top_items
    result["complementary"] = [_item_view(item) for item in
                               build_complementary_pack(result["verify"]["items"], size=3)]
    gaps = {}
    for item in top_items:
        if not item.get("code"):
            continue
        gaps[item["signature"]] = analyze_lineup_gaps(context, item["code"],
                                                      defenders=defenders, log=log)
    result["gaps"] = gaps
    # ---- 可选：自博弈 ----
    if int(config.self_play_rounds) > 0:
        result["self_play"] = _run_self_play_stage(config, context, defender_items=defenders,
                                                   probes=probes, predictor=predictor,
                                                   log=log)
    else:
        result["self_play"] = {"enabled": False,
                               "reason": "self_play_rounds=0（跳过攻防自博弈）"}
    # ---- 红线清单 ----
    result["redlines"] = _redline_report(context, result, virtual_report, unverified)
    # ---- 精评结果回流经验池 ----
    if config.write_back:
        result["write_back"] = _write_back_feedback(config, result, defenders,
                                                    finalists, log=log)
    # ---- 第 5 步：产物 ----
    log("第 5/5 步：生成 report.md 与 candidates.json…")
    result["seconds"] = time.perf_counter() - started
    report_text = render_report(result)
    with open(result["paths"]["report"], "w", encoding="utf-8") as stream:
        stream.write(report_text)
    _atomic_write_json(result["paths"]["candidates"], _candidates_payload(result))
    log("产物：%s、%s（总耗时 %.1f s）"
        % (result["paths"]["report"], result["paths"]["candidates"], result["seconds"]))
    return result


# ---------------------------------------------------------------- 7. 内部辅助

def _graft_elite_genomes(context, wanted, limit, mode=None, scene_name="排位赛",
                         seed=42, log=None):
    """把新精灵嫁接到热启动主流强阵上（先保留天然含新精灵的精英，再把新精灵换入强阵空/替补格并校验合法）。

    **龙尊上限（硬约束，2026-12-09）**：官方[龙尊权能]只分给极限战斗力最高的 2 位，
    第 3 只龙尊拿不到任何权能（等于白占一格）。因此：

    1. 嫁接**新龙尊**时，若原精英阵已有 `>= DEFAULT_MAX_DRAGONS` 只龙尊，
       优先替换原阵里的**龙尊位**（而不是换非龙尊位导致变 3 龙尊）；
    2. 最终校验除了 `validator.errors(code)`，**强制校验**
       `count_dragons(src, cand.bases()) <= DEFAULT_MAX_DRAGONS`，超限一律丢弃。
    """
    import random

    from ..solver.constraints import CachedValidator
    from ..solver.constraints import (DEFAULT_MAX_DRAGONS, DEFAULT_MAX_PSYCHICS,
                                      count_dragons, count_psychics,
                                      is_dragon_race, is_psychic_race)
    from ..solver.genome import LineupGenome
    from ..solver import runner as runner_mod

    log = log or (lambda *_a, **_k: None)
    if limit <= 0 or not wanted:
        return []
    src = context.get("src") or {}
    roster = context.get("roster") or {}
    if not src or not roster:
        return []

    def dragon_count(genome):
        """这套基因的龙尊数（`genome.bases()` 口径，皮肤已在基因里归本体）。"""
        try:
            return count_dragons(src, genome.bases())
        except Exception:                                      # noqa: BLE001 - 判定失败按超限
            return int(DEFAULT_MAX_DRAGONS) + 1

    def psychic_count(genome):
        """这套基因的通灵师数（`genome.bases()` 口径，与龙尊数同口径）。"""
        try:
            return count_psychics(src, genome.bases())
        except Exception:                                      # noqa: BLE001 - 判定失败按超限
            return int(DEFAULT_MAX_PSYCHICS) + 1

    try:
        elites, _stats = runner_mod.warm_start_genomes(
            src, roster, capture_dir=context.get("capture_dir"),
            scene_name=scene_name, mode=mode, max_candidates=max(48, int(limit * 2)),
            include_capture=True, log=lambda *_a, **_k: None,
            max_dragons=DEFAULT_MAX_DRAGONS, max_psychics=DEFAULT_MAX_PSYCHICS)
    except Exception:                                          # noqa: BLE001 - 热启动失败不阻断
        return []
    if not elites:
        return []
    rng = random.Random(int(seed))
    wanted_list = sorted(int(item) for item in wanted)
    raw = []
    seen = set()
    for genome in elites:
        if not isinstance(genome, LineupGenome):
            continue
        # 热启动骨架自身就要合规（理论上前一步已经过滤，这里是双保险）
        if dragon_count(genome) > int(DEFAULT_MAX_DRAGONS):
            continue
        if psychic_count(genome) > int(DEFAULT_MAX_PSYCHICS):
            continue
        bases = set(int(base) for base in genome.bases())
        if bases & wanted:
            sig = genome.signature()
            if sig not in seen:
                seen.add(sig)
                raw.append(genome)
        else:
            occupied = [idx for idx, val in enumerate(genome.slots) if val is not None]
            if not occupied:
                continue
            target_sp = wanted_list[len(raw) % len(wanted_list)]
            # **新精灵本身是龙尊**时优先替换原阵的龙尊位（原阵已有 2 只龙尊时，
            # 换非龙尊位会直接变成 3 龙尊）。原阵没有龙尊位可换时才退回随机位。
            target_is_dragon = bool(is_dragon_race(src, target_sp))
            existing_dragons = [idx for idx in occupied
                                if is_dragon_race(src, genome.slots[idx])]
            # 新精灵本身是通灵师时同理优先替换原阵的通灵师位（避免双通灵师上阵）
            target_is_psychic = bool(is_psychic_race(src, target_sp))
            existing_psychics = [idx for idx in occupied
                                 if is_psychic_race(src, genome.slots[idx])]
            if target_is_psychic and existing_psychics:
                positions = existing_psychics[:1]
            elif target_is_dragon and existing_dragons:
                positions = existing_dragons[:1]
            else:
                positions = rng.sample(occupied, min(2, len(occupied)))
            for pos in positions:
                slots = list(genome.slots)
                slots[pos] = int(target_sp)
                cand = LineupGenome(
                    slots=tuple(slots), carried=genome.carried, links=genome.links,
                    hero_skill_id=genome.hero_skill_id,
                    psychic_skill_id=genome.psychic_skill_id,
                    transforms=genome.transforms, affix=genome.affix,
                    link_slots=genome.link_slots).canonical()
                sig = cand.signature()
                if sig not in seen:
                    seen.add(sig)
                    raw.append(cand)
        if len(raw) >= int(limit * 2):
            break
    legal = []
    try:
        with CachedValidator(src, roster, mode=mode) as validator:
            for cand in raw:
                # **龙尊上限硬校验**：官方门禁不管龙尊数量，必须在这里单独拦一次
                if dragon_count(cand) > int(DEFAULT_MAX_DRAGONS):
                    continue
                if psychic_count(cand) > int(DEFAULT_MAX_PSYCHICS):
                    continue
                try:
                    code = cand.to_formation_code(roster, src)
                    if not validator.errors(code):
                        legal.append(cand)
                except Exception:                              # noqa: BLE001
                    continue
                if len(legal) >= int(limit):
                    break
    except Exception:                                          # noqa: BLE001
        legal = [item for item in raw
                 if dragon_count(item) <= int(DEFAULT_MAX_DRAGONS)
                 and psychic_count(item) <= int(DEFAULT_MAX_PSYCHICS)][:int(limit)]
    if legal:
        log("精英嫁接池：%d 套（基于主流强阵融入新精灵）" % (len(legal),))
    return legal


def _extend_pool(probes, context, config, target, log=None):
    """把探针阵扩充成「含新精灵的更大候选池」（最多 `target` 套，去重保序，优先注入主流强阵嫁接）。"""
    from ..solver.genome import LineupGenome

    log = log or (lambda *_a, **_k: None)
    wanted = set(int(item) for item in config.all_species)
    out = []
    seen = set()
    scene_name = MODE_SCENES.get(str(config.mode or "ranked"), "排位赛")
    elite_quota = max(12, int(target) // 2)
    for genome in _graft_elite_genomes(context, wanted, elite_quota, mode=config.mode,
                                       scene_name=scene_name, seed=int(config.seed) + 7,
                                       log=log):
        sig = genome.signature()
        if sig in seen:
            continue
        seen.add(sig)
        out.append(genome)
    for genome in probes or ():
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        out.append(genome)
    extra_needed = max(0, int(target) - len(out))
    if extra_needed <= 0:
        return out[:int(target)]
    try:
        more = sample_probe_genomes(context, config.all_species,
                                    int(math.ceil(extra_needed * 1.3)),
                                    mode=config.mode, seed=int(config.seed) + 17,
                                    log=lambda *_a, **_k: None)
    except Exception as exc:                                   # noqa: BLE001 - 扩样失败就用探针池
        log("候选池扩样失败（沿用探针池）：%s" % (exc,))
        more = []
    for genome in more or ():
        if not isinstance(genome, LineupGenome):
            continue
        if not (set(int(base) for base in genome.bases()) & wanted):
            continue
        signature = genome.signature()
        if signature in seen:
            continue
        seen.add(signature)
        out.append(genome)
        if len(out) >= int(target):
            break
    log("候选池：%d 套（含精英嫁接与探针/扩样）" % (len(out),))
    return out


def _unverified_of(context, species):
    """新精灵里状态为「待验证」的插件清单（红线告警，D1a 已有实现）。"""
    from . import features as feat_mod

    try:
        return feat_mod.find_unverified_plugins_in_lineup(
            list(species or ()), src=context.get("src"), roster=context.get("roster"),
            plugins=context.get("plugins"))
    except Exception:                                          # noqa: BLE001 - 红线查询不阻断
        return []


def _item_view(item):
    """精评项 -> 纯 JSON（genome 换 to_dict，per_defender 截断到前 12 条）。"""
    view = dict(item)
    genome = view.pop("genome", None)
    if genome is not None and hasattr(genome, "to_dict"):
        view["genome"] = genome.to_dict()
    view["per_defender"] = list(view.get("per_defender") or ())[:12]
    return view


def _run_self_play_stage(config, context, defender_items, probes, predictor, log=None):
    """可选阶段三：在守阵池 + 探针阵上跑攻防自博弈，返回可序列化报告。"""
    from . import self_play as sp

    log = log or (lambda *_a, **_k: None)
    league_items = []
    for item in defender_items or ():
        league_items.append(sp.LeagueDefender(
            key="anchor-%s" % (str(item.get("hash"))[:12],),
            opponent=dict(item.get("opponent") or ()),
            label=str(item.get("name") or item.get("hash"))[:40],
            weight=1.0, origin="anchor", scene=item.get("scene")))
    if not league_items:
        return {"enabled": False, "reason": "没有可用守阵，自博弈跳过"}

    def _generator(round_index, league, rng):
        """每轮候选：探针阵轮流取样 + 少量 CP-SAT 新采样（保持多样性）。"""
        import random as _random

        local = _random.Random(int(config.seed) + 31 * int(round_index))
        pool = list(probes or ())
        local.shuffle(pool)
        return pool[:max(8, min(len(pool), int(config.verify_top_k) * 2))]

    try:
        report = sp.run_self_play(
            context, surrogate=predictor, initial_defenders=league_items,
            candidate_generator=_generator, rounds=int(config.self_play_rounds),
            seed=int(config.seed), mode=config.mode,
            verify_seeds=tuple(range(max(1, int(config.verify_seeds)))),
            candidate_count=max(8, int(config.verify_top_k) * 2),
            admit_top_k=max(4, int(config.verify_top_k) // 2),
            log=lambda *_a, **_k: None)
    except Exception as exc:                                   # noqa: BLE001 - 自博弈失败不毁主流程
        log("自博弈失败（不影响主推荐）：%s" % (exc,))
        return {"enabled": True, "ok": False, "reason": "%s: %s" % (type(exc).__name__, exc)}
    payload = report.as_dict()
    payload["enabled"] = True
    payload["ok"] = True
    payload["champions"] = list(payload.get("champions") or ())[:3]
    log("自博弈：%d 轮，攻防双优榜单 %d 套（冠军池加权 %.3f）"
        % (len(payload.get("round_details") or ()), len(payload.get("ranking") or ()),
           float((payload.get("champions") or [{}])[0].get("pool_win_rate") or 0.0)))
    return payload


def _write_back_feedback(config, result, defenders, finalists, log=None):
    """把精评产生的模拟结果写回 `sim_rollouts/`（数据飞轮）。

    只回流**精评过**的 Top 候选（`verify_candidates` 的 records 在内存里，这里重跑一遍
    代价太高，所以直接用 result 里已有的统计拼记录）。失败只记 note，绝不毁主流程。
    """
    log = log or (lambda *_a, **_k: None)
    try:
        from . import dataset as D

        partition = D.week_tag_of(time.time())
        rows = []
        for item in result.get("verify", {}).get("items") or ():
            per = item.get("per_defender") or ()
            for entry in per:
                rows.append({"attacker_code": item.get("code"),
                             "attacker_sig": item.get("signature"),
                             "defender_hash": entry.get("defender"),
                             "defender_json_ref": "defenders_index.json#%s"
                                                 % (entry.get("defender"),),
                             "scene": entry.get("scene") or config.scene,
                             "seeds_count": int(config.verify_seeds),
                             "win_rate": float(entry.get("win_rate") or 0.0),
                             "runaway_rate": 0.0, "unsupported_avg": 0.0,
                             "source_type": "probe",
                             "sim_engine_version": "aoqi_sim.d4a.friday",
                             "timestamp": float(time.time()),
                             "week_tag": partition})
        if not rows:
            return {"written": 0, "reason": "没有可回流的精评结果"}
        index = dict((item["hash"], D.defender_canonical(item["opponent"]))
                     for item in defenders or ())
        written = D.append_records(rows, "sim_rollouts", partition,
                                   base_dir=config.data_dir, defenders=index)
        log("回流经验池：%d 条 -> %s（共 %d 条）"
            % (written.get("written"), written.get("path"), written.get("rows")))
        return {"written": int(written.get("written") or 0),
                "rows": int(written.get("rows") or 0), "path": written.get("path")}
    except Exception as exc:                                   # noqa: BLE001 - 回流失败不毁主流程
        log("回流经验池失败（不影响推荐）：%s" % (exc,))
        return {"written": 0, "reason": "%s: %s" % (type(exc).__name__, exc)}


def _redline_report(context, result, virtual_report, unverified):
    """红线声明（设计文档 §8 第一条风险对策）：三类必须显式列出。

    1. 阵容里含 `"status": "待验证"` 的插件（按 race 分组，含插件 id）；
    2. 虚拟满配精灵（不在背包，按模板 5 估算——养成与真实账号可能不同）；
    3. 「模拟参考 / 养成不自动同步」的固定声明。
    """
    by_race: Dict[str, List[Dict[str, Any]]] = {}
    for item in unverified or ():
        key = str(item.get("base_race_id") or item.get("race_id") or "?")
        by_race.setdefault(key, []).append({"plugin_id": item.get("plugin_id"),
                                            "name": item.get("name"),
                                            "status": item.get("status"),
                                            "reason": item.get("reason")})
    # 推荐阵容里出现的「待验证」插件（按本体逐个查，比只查新精灵更全）
    from . import features as feat_mod

    lineup_rows: List[Dict[str, Any]] = []
    for item in (result.get("verify", {}).get("items") or ())[:5]:
        code = item.get("code")
        if not code:
            continue
        try:
            found = feat_mod.find_unverified_plugins_in_lineup(
                code, src=context.get("src"), roster=context.get("roster"),
                plugins=context.get("plugins"))
        except Exception:                                  # noqa: BLE001 - 查不到就跳过
            found = []
        for row in found or ():
            lineup_rows.append({"signature": item.get("signature"),
                                "base_race_id": row.get("base_race_id"),
                                "race_name": row.get("race_name"),
                                "plugin_id": row.get("plugin_id"),
                                "status": row.get("status")})
    virtual_races = sorted(set(int(key) for key in (virtual_report or {}).get("added", {}).keys()))
    return {"unverified_by_species": by_race,
            "unverified_in_lineups": lineup_rows,
            "virtual_species": virtual_races,
            "virtual_instances": dict((virtual_report or {}).get("added") or {}),
            "virtual_auto_added": list((virtual_report or {}).get("auto") or ()),
            "statements": [
                "本报告全部胜率来自 aoqi_sim 内存仿真，不代表真实排位/竞技场胜率；"
                "实战请以游戏内为准。",
                "模拟器里未建模/待验证的机制会放大或压低某些阵容的分数，"
                "含「待验证」插件的精灵请先试用再投入养成资源。",
                "养成差距提示只读当前背包导出（output/roster.json），"
                "不会自动同步账号；背包更新后请重跑一次。",
                "虚拟满配精灵按官方养成模板 5 估算，与真实账号的实际养成可能不同。",
            ]}


def _candidates_payload(result):
    """`candidates.json` 的结构（Web UI 与 weekend_feedback 都读它）。"""
    return {"schema_version": 1, "kind": "aoqi-friday-discover",
            "week": result.get("week"), "generated_at": _now_iso(),
            "config": result.get("config") or {},
            "rating": result.get("rating") or {},
            "recommendations": result.get("recommendations") or [],
            "complementary": result.get("complementary") or [],
            "control": {"best_win_rate": (result.get("control") or {}).get("best_win_rate"),
                        "mean_win_rate": (result.get("control") or {}).get("mean_win_rate"),
                        "battles": (result.get("control") or {}).get("battles")},
            "verify": {"battles": (result.get("verify") or {}).get("battles"),
                       "holdout": (result.get("verify") or {}).get("holdout") or []},
            "redlines": result.get("redlines") or {},
            "self_play": {"enabled": (result.get("self_play") or {}).get("enabled", False),
                          "ok": (result.get("self_play") or {}).get("ok"),
                          "champions": (result.get("self_play") or {}).get("champions") or []},
            "gaps": result.get("gaps") or {},
            "virtual": result.get("virtual") or {},
            "probe": result.get("probe") or {},
            "finetune": {key: value for key, value in (result.get("finetune") or {}).items()
                         if key in ("ok", "saved", "reason", "seconds", "device", "epochs")},
            "search": result.get("search") or {},
            "write_back": result.get("write_back") or {},
            "notes": result.get("notes") or [],
            "seconds": round(float(result.get("seconds") or 0.0), 3)}


def _now_iso():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- 8. 报告渲染

def render_report(result):
    """一页纸实战简报（report.md）：评级 / Top-5 / 互补包 / 红线 / 耗时。

    报告是**给人看的**：所有数字都带单位与口径说明，缺失值写「无」而不是 0；
    红线声明放在最后一节但一定存在（设计文档 §8 要求）。
    """
    lines: List[str] = []
    week = result.get("week") or "-"
    config = result.get("config") or {}
    rating = result.get("rating") or {}
    lines.append("# 周五新精灵强阵发现报告（%s）" % (week,))
    lines.append("")
    species = "、".join(str(item) for item in (config.get("new_species") or ())) or "无"
    virtual = "、".join(str(item) for item in (config.get("virtual_species") or ())) or "无"
    lines.append("- 新精灵：%s；显式虚拟：%s；场景：%s"
                 % (species, virtual, config.get("scene") or "-"))
    lines.append("- 模式：%s；守阵池 %s 条（精评 %s / 独立留出 %s）"
                 % (config.get("mode") or "-",
                    (result.get("defenders") or {}).get("all", "-"),
                    (result.get("defenders") or {}).get("pool", "-"),
                    (result.get("defenders") or {}).get("holdout", "-")))
    lines.append("- 总耗时：%.1f s（%s 探针 / %s 微调 / %s 精评）"
                 % (float(result.get("seconds") or 0.0),
                    _fmt_seconds((result.get("probe") or {}).get("seconds")),
                    _fmt_seconds((result.get("finetune") or {}).get("seconds")),
                    _fmt_seconds((result.get("verify") or {}).get("seconds"))))
    lines.append("")
    lines.append("## 1. 新精灵环境强度评级")
    lines.append("")
    lines.append("- 评级：**%s**" % (rating.get("grade") or "T3",))
    lines.append("- 边际胜率增益 delta_win_rate：%s"
                 % (_fmt_rate(rating.get("delta_win_rate")),))
    lines.append("- 判定依据：%s" % (rating.get("reason") or "-",))
    control = result.get("control") or {}
    lines.append("- 对照口径：实验组最好胜率 %s（%s 场） vs 对照组最好胜率 %s（%s 场）"
                 % (_fmt_best(result.get("recommendations")),
                    (result.get("verify") or {}).get("battles", 0),
                    _fmt_rate(control.get("best_win_rate")),
                    control.get("battles", 0)))
    if not rating.get("meets_min_samples", True):
        lines.append("- **注意**：样本量不足（门槛 %s 场），评级只作 T3 参考。"
                     % ((rating.get("thresholds") or {}).get("min_battles", MIN_RATING_SAMPLES),))
    lines.append("")
    lines.append("## 2. Top-5 推荐阵容")
    lines.append("")
    items = result.get("recommendations") or ()
    if not items:
        lines.append("（没有精评成功的阵容：看文末「失败与告警」）")
    for index, item in enumerate(items[:5], 1):
        lines.extend(_render_item(index, item, result))
    lines.append("")
    lines.append("## 3. 互补阵容包（覆盖不同克制面）")
    lines.append("")
    pack = result.get("complementary") or ()
    if not pack:
        lines.append("（没有可用的互补阵容）")
    for index, item in enumerate(pack[:3], 1):
        lines.append("%d. `%s`" % (index, item.get("code") or "-"))
        lines.append("   - 加权通吃率 %s（Wilson 95%%：%s ~ %s），最怕守阵 `%s`（%s）"
                     % (_fmt_rate(item.get("win_rate")),
                        _fmt_rate(item.get("wilson_lower")),
                        _fmt_rate(item.get("wilson_upper")),
                        str(item.get("worst_defender"))[:12],
                        _fmt_rate(item.get("worst_win_rate"))))
    lines.append("")
    lines.extend(_render_self_play(result))
    lines.extend(_render_gaps(result))
    lines.extend(_render_redlines(result))
    lines.extend(_render_notes(result))
    return "\n".join(lines) + "\n"


def _render_item(index, item, result):
    """单个推荐阵容的 Markdown 段（代码 / 胜率 / 区间 / 最克最怕 / 养成差距）。"""
    lines = []
    lines.append("### %d. 加权通吃率 %s（Wilson 95%%：%s ~ %s）"
                 % (index, _fmt_rate(item.get("win_rate")),
                    _fmt_rate(item.get("wilson_lower")),
                    _fmt_rate(item.get("wilson_upper"))))
    lines.append("")
    lines.append("```")
    lines.append(str(item.get("code") or "-"))
    lines.append("```")
    lines.append("")
    lines.append("- 样本：%s 场（%s 颗种子 x %s 条守阵）"
                 % (item.get("total_battles", 0),
                    (result.get("config") or {}).get("verify_seeds", "-"),
                    (result.get("defenders") or {}).get("pool", "-")))
    lines.append("- 最克守阵：`%s`（%s）；最怕守阵：`%s`（%s）"
                 % (str(item.get("best_defender"))[:12],
                    _fmt_rate(item.get("best_win_rate")),
                    str(item.get("worst_defender"))[:12],
                    _fmt_rate(item.get("worst_win_rate"))))
    gaps = (result.get("gaps") or {}).get(item.get("signature")) or {}
    if gaps.get("available"):
        summary = gaps.get("summary") or {}
        lines.append("- 养成差距：%s（未拥有 %s 只、高危 %s 只）"
                     % (summary.get("text") or "-",
                        summary.get("missing", 0), summary.get("high", 0)))
        for row in (gaps.get("items") or ())[:3]:
            lines.append("  - %s（%s）：%s"
                         % (row.get("name") or row.get("race_id"),
                            row.get("severity") or "-",
                            row.get("summary") or "-"))
    elif gaps:
        lines.append("- 养成差距：不可用（%s）" % (gaps.get("reason") or "未知原因",))
    lines.append("")
    return lines


def _render_self_play(result):
    """自博弈段（未启用时返回空列表，报告里不出现这一节）。"""
    data = result.get("self_play") or {}
    if not data.get("enabled"):
        return []
    lines = ["## 3.5 攻防自博弈（阶段三）", ""]
    if not data.get("ok"):
        lines.append("- 未完成：%s" % (data.get("reason") or "未知原因",))
        lines.append("")
        return lines
    lines.append("- 轮数：%s；联赛守阵：%s 条（历史主流 %s / 自博弈新增 %s）"
                 % (len(data.get("round_details") or ()),
                    (data.get("league") or {}).get("size", "-"),
                    ((data.get("league") or {}).get("by_origin") or {}).get("anchor", 0),
                    ((data.get("league") or {}).get("by_origin") or {}).get("discovered", 0)))
    lines.append("")
    lines.append("| 名次 | 阵型代码 | 池加权胜率 | 最怕守阵胜率 | Max-Min 分 |")
    lines.append("| ---: | :--- | ---: | ---: | ---: |")
    for index, row in enumerate((data.get("champions") or ())[:3], 1):
        lines.append("| %d | `%s` | %s | %s | %s |"
                     % (index, str(row.get("code") or row.get("signature") or "-")[:44],
                        _fmt_rate(row.get("pool_win_rate")),
                        _fmt_rate(row.get("worst_win_rate")),
                        _fmt_rate(row.get("min_max_score"))))
    lines.append("")
    return lines


def _render_gaps(result):
    """计时段（探针/微调/搜索/精评各自耗时与样本量）。"""
    lines = ["## 4. 各阶段实际耗时与样本量", ""]
    lines.append("| 阶段 | 耗时 | 样本量 | 备注 |")
    lines.append("| :--- | ---: | ---: | :--- |")
    probe = result.get("probe") or {}
    lines.append("| 主动探针 | %s | %s 场 / %s 条 | runaway 丢弃 %s 条 |"
                 % (_fmt_seconds(probe.get("seconds")), probe.get("battles", 0),
                    probe.get("records", 0), probe.get("runaway_dropped", 0)))
    finetune = result.get("finetune") or {}
    lines.append("| 增量微调 | %s | %s 轮 | %s |"
                 % (_fmt_seconds(finetune.get("seconds")),
                    finetune.get("epochs", 0),
                    finetune.get("reason") or ("已落盘" if finetune.get("saved")
                                               else "未落盘")))
    search = result.get("search") or {}
    lines.append("| 候选海选 | - | %s 套 | 打分器 %s |"
                 % (search.get("ranked") or search.get("candidates") or 0,
                    search.get("scorer") or "-"))
    verify = result.get("verify") or {}
    lines.append("| 高保真精评 | %s | %s 场 / %s 套 | 独立留出 %s 场 |"
                 % (_fmt_seconds(verify.get("seconds")), verify.get("battles", 0),
                    len(verify.get("items") or ()), verify.get("holdout_battles", 0)))
    if verify.get("holdout"):
        lines.append("")
        lines.append("独立留出守阵上的复核（**不参与**搜索，仅作交叉验证）：")
        lines.append("")
        for row in verify["holdout"]:
            lines.append("- `%s`：%s（Wilson %s ~ %s，%s 场）"
                         % (str(row.get("code") or "-")[:44],
                            _fmt_rate(row.get("win_rate")),
                            _fmt_rate(row.get("wilson_lower")),
                            _fmt_rate(row.get("wilson_upper")),
                            row.get("total_battles", 0)))
    lines.append("")
    return lines


def _render_redlines(result):
    """红线声明段（**必须存在**，即使没有任何待验证插件也要写明）。"""
    red = result.get("redlines") or {}
    lines = ["## 5. 红线声明（务必先看）", ""]
    virtual = red.get("virtual_species") or ()
    if virtual:
        lines.append("- 虚拟满配精灵（不在背包，按**官方养成模板 5** 估算）：%s"
                     % ("、".join(str(item) for item in virtual),))
    else:
        lines.append("- 虚拟满配精灵：无（全部来自真实背包）")
    in_lineup = red.get("unverified_in_lineups") or ()
    if in_lineup:
        lines.append("- **推荐阵容里含「待验证」插件的精灵**（先试用再投入资源）：")
        seen = set()
        for row in in_lineup:
            key = (row.get("base_race_id"), row.get("plugin_id"))
            if key in seen:
                continue
            seen.add(key)
            lines.append("  - %s（%s）：插件 %s"
                         % (row.get("race_name") or row.get("base_race_id"),
                            row.get("status") or "待验证", row.get("plugin_id")))
    else:
        lines.append("- 推荐阵容里的「待验证」插件：无")
    by_species = red.get("unverified_by_species") or {}
    if by_species:
        lines.append("- 本周新精灵自带的「待验证」插件：")
        for race, rows in sorted(by_species.items()):
            ids = "、".join(str(row.get("plugin_id")) for row in rows[:4])
            lines.append("  - %s：%s" % (race, ids))
    lines.append("")
    for text in red.get("statements") or ():
        lines.append("- %s" % (text,))
    lines.append("")
    return lines


def _render_notes(result):
    """失败与告警段（notes + 微调/回流异常）。"""
    notes = list(result.get("notes") or ())
    finetune = result.get("finetune") or {}
    if finetune and not finetune.get("ok") and finetune.get("reason"):
        notes.append("增量微调未执行：%s" % (finetune.get("reason"),))
    write_back = result.get("write_back") or {}
    if write_back.get("reason"):
        notes.append("精评结果未回流：%s" % (write_back.get("reason"),))
    lines = ["## 6. 失败与告警", ""]
    if not notes:
        lines.append("- 无")
    for text in notes:
        lines.append("- %s" % (text,))
    lines.append("")
    return lines


def _fmt_rate(value):
    """胜率格式化（缺失写「无」，不写 0）。"""
    if not _is_number(value):
        return "无"
    return "%.1f%%" % (100.0 * float(value))


def _fmt_seconds(value):
    """秒格式化（缺失写「-」）。"""
    if not _is_number(value):
        return "-"
    return "%.1f s" % (float(value),)


def _fmt_best(items):
    """推荐列表里最好的一条胜率。"""
    values = [item.get("win_rate") for item in (items or ()) if _is_number(item.get("win_rate"))]
    return _fmt_rate(max(values)) if values else "无"


# ---------------------------------------------------------------- 9. 历史周五零样本回测

@dataclass
class BacktestConfig:
    """历史周五回测的旋钮（`run_historical_friday_backtest` 用）。

    目标（设计文档 §7.2 D3 第 2 条）：人为抹掉某只已上线核心的**全部历史样本**，
    当作全新未知精灵走冷启动探针 + 微调，能在 20 分钟内发现含该核心的高胜率强阵，
    且留出守阵上的胜率显著优于「无模型纯随机采样」。
    """

    target_species: int = 0
    week: str = ""
    mode: str = DEFAULT_MODE
    data_dir: Optional[str] = None
    model_dir: Optional[str] = None
    out_dir: Optional[str] = None
    roster_path: Optional[str] = None
    capture_dir: Optional[str] = None
    workers: int = 4
    probe_samples: int = 120
    anchor_defenders: int = 8
    probe_seeds: int = 1
    verify_top_k: int = 12
    verify_seeds: int = 3
    finetune_epochs: int = 4
    random_samples: int = 60
    holdout_defenders: int = 4
    seed: int = 42

    def __post_init__(self):
        if not int(self.target_species or 0):
            raise FridayPipelineError("target_species 不能为空（例如 7722）")
        self.target_species = int(self.target_species)
        if not self.week:
            self.week = time.strftime("%Y-%m-%d")
        if self.mode not in MODE_SCENES:
            raise FridayPipelineError("mode 只能是 %s（收到 %r）"
                                      % ("、".join(sorted(set(MODE_SCENES))), self.mode))

    def as_discover(self):
        """转成 `FridayDiscoverConfig`（复用同一条发现流程）。"""
        return FridayDiscoverConfig(
            week=self.week, new_species=(self.target_species,), mode=self.mode,
            roster_path=self.roster_path, capture_dir=self.capture_dir,
            data_dir=self.data_dir, model_dir=self.model_dir, out_dir=self.out_dir,
            workers=self.workers, probe_samples=self.probe_samples,
            anchor_defenders=self.anchor_defenders, probe_seeds=self.probe_seeds,
            verify_top_k=self.verify_top_k, verify_seeds=self.verify_seeds,
            finetune_epochs=self.finetune_epochs, self_play_rounds=0, seed=self.seed,
            holdout_defenders=self.holdout_defenders,
            search_candidates=max(self.probe_samples * 2, 80))


def _train_old_model(frame, config, context, log=None):
    """在「抹除目标核心后」的经验池上训一个旧模型（GBDT）-> (模型目录, 秒数)。

    为什么用 GBDT：CPU 上逐秒可完成（transformer 在 CPU 上要几分钟），而回测的目的是
    「证明流程能发现强阵」，不是「再跑一次 SOTA 训练」；GBDT 的 Spearman 已足够做候选排序。
    """
    from . import dataset as D
    from . import features as feat_mod
    from .baseline_gbdt import GBDTSurrogate, save_with_gate

    log = log or (lambda *_a, **_k: None)
    started = time.perf_counter()
    out_dir = os.path.join(config.out_dir or os.getcwd(), "old_model")
    parts = D.split_by_defender_group(frame, val_ratio=0.15, test_ratio=0.10,
                                      seed=int(config.seed))
    bank = feat_mod.SpeciesFeatureBank(context.get("src") or {},
                                       context.get("roster") or {},
                                       plugins={})
    sys_path_tools = os.path.join(_default_root(), "tools")
    import sys as _sys

    if sys_path_tools not in _sys.path:
        _sys.path.insert(0, sys_path_tools)
    import ml_train as _ml_train

    built = {}
    for name in ("train", "val", "test"):
        matrix, hashes, sigs, aux, stats = _ml_train.build_feature_matrix(
            parts[name], bank, data_dir=config.data_dir,
            log=lambda *_a, **_k: None)
        built[name] = {"matrix": matrix, "hashes": hashes, "sigs": sigs, "aux": aux,
                       "stats": stats,
                       "y": np.asarray(parts[name]["win_rate"], dtype=np.float64)}
    weights = D.compute_sample_weights(parts["train"], use_seeds=True)
    surrogate = GBDTSurrogate(n_models=3, n_jobs=4, seed=int(config.seed))
    surrogate.fit(built["train"]["matrix"], built["train"]["y"],
                  val_matrix=built["val"]["matrix"], y_val_win=built["val"]["y"],
                  sample_weight=weights, y_aux=built["train"]["aux"],
                  val_aux=built["val"]["aux"], feature_version=D.FEATURE_VERSION)
    from .baseline_gbdt import evaluate_surrogate_metrics

    metrics = evaluate_surrogate_metrics(
        built["val"]["y"], surrogate.predict_tabular(built["val"]["matrix"])[0],
        built["val"]["hashes"], attacker_sigs=built["val"]["sigs"])
    surrogate.metrics = {"spearman_overall": float(metrics.get("spearman_overall") or 0.0),
                         "val": metrics}
    save_with_gate(surrogate, out_dir, progress=log)
    seconds = time.perf_counter() - started
    target_id = int(getattr(config, "target_species", 0) or
                    ((config.new_species[0]) if getattr(config, "new_species", ()) else 0))
    log("旧模型（不含核心 %d）：rho=%.4f，%.1f s -> %s"
        % (target_id, float(metrics.get("spearman_overall") or 0.0),
           seconds, out_dir))
    return out_dir, seconds


def run_historical_friday_backtest(config, log=None, context=None):
    """历史周五零样本回测：抹除核心 -> 训旧模型 -> 探针微调 -> 寻优 vs 纯随机采样。

    三步都真实执行：
    1. **抹除**：`dataset.load_dataset(exclude_species=[target])` 读一份不含该核心的经验池，
       训「旧模型」（GBDT，CPU 秒级）；
    2. **冷启动**：按周五流程对该核心跑主动探针（落 `friday_probes`）+ 增量微调，
       记录微调耗时（目标 <= 5 分钟）；
    3. **对照**：模型引导发现的 Top-K 含新核心强阵 vs **无模型纯随机合法采样** Top-K，
       在**独立留出守阵**上真跑，比较真实胜率。

    返回结构化回测报告（同时写盘 `backtest.md` 与 `backtest.json`）。
    """
    from . import dataset as D

    log = log or (lambda *_a, **_k: None)
    started = time.perf_counter()
    target = int(config.target_species)
    discover = config.as_discover().resolve()
    os.makedirs(discover.out_dir, exist_ok=True)
    report: Dict[str, Any] = {
        "kind": "aoqi-friday-backtest", "target_species": target,
        "week": config.week, "config": discover.to_dict(),
        "steps": {}, "notes": [], "seconds": 0.0,
        "paths": {"report": os.path.join(discover.out_dir, "backtest.md"),
                  "json": os.path.join(discover.out_dir, "backtest.json")},
    }
    log("历史周五回测：核心 %d（先从历史数据里完全抹除）" % (target,))
    context = context or _load_context(discover, log=log)
    # ---- 第 1 步：抹除该核心后训旧模型 ----
    frame = D.load_dataset(base_dir=discover.data_dir, filter_clean=True,
                           exclude_species=[target])
    report["steps"]["erase"] = {"rows_after_exclude": int(len(frame)),
                               "excluded_species": [target]}
    if not len(frame):
        raise FridayPipelineError("抹除 %d 后经验池为空，无法回测" % (target,))
    log("抹除后经验池：%d 条" % (len(frame),))
    old_dir, train_seconds = _train_old_model(frame, discover, context, log=log)
    report["steps"]["erase"].update({"model": old_dir,
                                     "train_seconds": round(train_seconds, 3)})
    # ---- 第 2 步：探针 + 微调 ----
    probes = sample_probe_genomes(context, [target], config.probe_samples,
                                  mode=config.mode, seed=config.seed, log=log)
    defenders, holdout, all_defenders = load_defenders(discover, context, log=log)
    anchors = defenders[:max(1, min(len(defenders), int(config.anchor_defenders)))]
    probe_run = run_batches(context, probes, anchors, seeds=config.probe_seeds,
                            workers=config.workers, category="friday_probes",
                            partition="%s-backtest" % (config.week,),
                            data_dir=discover.data_dir, source_type="probe", log=log)
    report["steps"]["probe"] = dict(probe_run.as_dict(), genomes=len(probes))
    finetune = finetune_surrogate(discover, context, log=log)
    report["steps"]["finetune"] = {key: value for key, value in (finetune or {}).items()
                                   if key in ("ok", "saved", "reason", "seconds", "device")}
    # ---- 第 3 步：模型引导 vs 纯随机（在独立留出守阵上真跑） ----
    verify_pool = holdout or defenders
    guided_pool = _extend_pool(probes, context, discover,
                               max(config.probe_samples * 2, 80), log=log)
    predictor = load_surrogate_or_none(discover, log=log)
    guided_ranked, guided_stats = rank_candidates(
        discover, context, guided_pool, defenders, predictor=predictor,
        top_k=max(1, int(config.verify_top_k)), log=log)
    guided_top = guided_ranked[:max(1, int(config.verify_top_k))]
    guided = verify_candidates(discover, context, guided_top, verify_pool,
                               seeds=int(config.verify_seeds), log=log)
    random_pool = _random_legal_genomes(context, discover, target,
                                        int(config.random_samples),
                                        seed=int(config.seed) + 977, log=log)
    random_top = random_pool[:max(1, int(config.verify_top_k))]
    random_verify = verify_candidates(discover, context, random_top, verify_pool,
                                      seeds=int(config.verify_seeds), log=log)
    guided_best = guided["items"][0] if guided["items"] else None
    random_best = random_verify["items"][0] if random_verify["items"] else None
    delta = None
    if guided_best is not None and random_best is not None:
        delta = float(guided_best["win_rate"]) - float(random_best["win_rate"])
    report["steps"]["guided"] = {"items": [_item_view(item) for item in guided["items"][:5]],
                                 "battles": guided["battles"],
                                 "search": guided_stats}
    report["steps"]["random"] = {"items": [_item_view(item) for item in random_verify["items"][:5]],
                                 "battles": random_verify["battles"]}
    report["comparison"] = {
        "guided_best_win_rate": (None if guided_best is None else guided_best["win_rate"]),
        "random_best_win_rate": (None if random_best is None else random_best["win_rate"]),
        "delta_win_rate": delta,
        "guided_beats_random": (None if delta is None else bool(delta > 0.0)),
        "verify_defenders": len(verify_pool),
        "verify_seeds": int(config.verify_seeds),
    }
    report["seconds"] = time.perf_counter() - started
    if report["seconds"] > 20 * 60:
        report["notes"].append("总耗时 %.1f s 超过 20 分钟目标" % (report["seconds"],))
    finetune_seconds = (report["steps"].get("finetune") or {}).get("seconds")
    if isinstance(finetune_seconds, (int, float)) and float(finetune_seconds) > 5 * 60:
        report["notes"].append("增量微调 %.1f s 超过 5 分钟目标" % (float(finetune_seconds),))
    _atomic_write_json(report["paths"]["json"], _backtest_payload(report))
    with open(report["paths"]["report"], "w", encoding="utf-8") as stream:
        stream.write(render_backtest_report(report))
    log("回测完成：模型引导最好 %s vs 纯随机最好 %s（差 %s），%.1f s"
        % (_fmt_rate(report["comparison"]["guided_best_win_rate"]),
           _fmt_rate(report["comparison"]["random_best_win_rate"]),
           _fmt_rate(delta), report["seconds"]))
    return report


def _random_legal_genomes(context, config, species, count, seed=0, log=None):
    """无模型纯随机合法采样（对照组）：只保证含目标核心 + 通过官方合法性校验。

    与 `sample_probe_genomes` 的差别就是「没有模型、没有 UCB、没有对照先验」——
    这正是回测要对比的那个基线。
    """
    from ..solver.genome import LineupGenome

    log = log or (lambda *_a, **_k: None)
    pool = sample_probe_genomes(context, [species], max(1, int(count) * 2),
                                mode=config.mode, seed=int(seed) + 3, log=log)
    rng = __import__("random").Random(int(seed))
    rng.shuffle(pool)
    out = [item for item in pool if isinstance(item, LineupGenome)][:max(1, int(count))]
    log("纯随机对照组：%d 套（含核心 %s）" % (len(out), species))
    return out


def _backtest_payload(report):
    """回测 JSON（结构化、可直接 diff 两次回测）。"""
    return {"schema_version": 1, "kind": report.get("kind"),
            "target_species": report.get("target_species"),
            "week": report.get("week"), "generated_at": _now_iso(),
            "config": report.get("config") or {},
            "steps": report.get("steps") or {},
            "comparison": report.get("comparison") or {},
            "notes": report.get("notes") or [],
            "seconds": round(float(report.get("seconds") or 0.0), 3)}


def render_backtest_report(report):
    """回测 Markdown 报告。"""
    comparison = report.get("comparison") or {}
    steps = report.get("steps") or {}
    target = report.get("target_species")
    lines = ["# 历史周五零样本回测（核心 %s，%s）" % (target, report.get("week")), ""]
    lines.append("- 口径：把核心 **%s** 的全部历史样本抹除后，按周五流程冷启动发现强阵，"
                 % (target,))
    lines.append("  再与「无模型纯随机合法采样」对照。")
    lines.append("- 总耗时：%.1f s（目标 <= 20 分钟）"
                 % (float(report.get("seconds") or 0.0),))
    lines.append("")
    lines.append("## 关键结论")
    lines.append("")
    lines.append("- 模型引导最好胜率：%s" % (_fmt_rate(comparison.get("guided_best_win_rate")),))
    lines.append("- 纯随机最好胜率：%s" % (_fmt_rate(comparison.get("random_best_win_rate")),))
    lines.append("- 差值（引导 - 随机）：%s" % (_fmt_rate(comparison.get("delta_win_rate")),))
    verdict = comparison.get("guided_beats_random")
    if verdict is True:
        lines.append("- 判定：**模型引导更好**")
    elif verdict is False:
        lines.append("- 判定：两者相同或随机更好（如实记录，不修饰）")
    else:
        lines.append("- 判定：数据不足")
    lines.append("")
    lines.append("## 各阶段")
    lines.append("")
    erase = steps.get("erase") or {}
    lines.append("- 抹除 %s：剩余 %s 条样本，旧模型训练 %.1f s"
                 % (target, erase.get("rows_after_exclude", 0),
                    float(erase.get("train_seconds") or 0.0)))
    probe = steps.get("probe") or {}
    lines.append("- 主动探针：%s 场（%s 套候选）"
                 % (probe.get("battles", 0), probe.get("genomes", 0)))
    finetune = steps.get("finetune") or {}
    lines.append("- 增量微调：%s（%s）"
                 % (_fmt_seconds(finetune.get("seconds")),
                    finetune.get("reason") or "已执行"))
    lines.append("")
    guided = steps.get("guided") or {}
    if guided.get("items"):
        lines.append("## 模型引导发现（Top-5）")
        lines.append("")
        for index, item in enumerate(guided["items"][:5], 1):
            lines.append("%d. `%s` —— %s（Wilson %s ~ %s，%s 场）"
                         % (index, item.get("code") or "-",
                            _fmt_rate(item.get("win_rate")),
                            _fmt_rate(item.get("wilson_lower")),
                            _fmt_rate(item.get("wilson_upper")),
                            item.get("total_battles", 0)))
        lines.append("")
    random_step = steps.get("random") or {}
    if random_step.get("items"):
        lines.append("## 纯随机采样对照（Top-5）")
        lines.append("")
        for index, item in enumerate(random_step["items"][:5], 1):
            lines.append("%d. `%s` —— %s（%s 场）"
                         % (index, item.get("code") or "-",
                            _fmt_rate(item.get("win_rate")),
                            item.get("total_battles", 0)))
        lines.append("")
    if report.get("notes"):
        lines.append("## 告警")
        lines.append("")
        for text in report.get("notes") or ():
            lines.append("- %s" % (text,))
        lines.append("")
    lines.append("> 说明：本回测全部胜率来自内存仿真；「模型引导」用的是抹除核心后重训的旧模型"
                 "再经探针微调，与真实周五流程一致。")
    return "\n".join(lines) + "\n"
