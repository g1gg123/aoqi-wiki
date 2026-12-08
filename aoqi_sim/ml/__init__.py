# -*- coding: utf-8 -*-
"""深度学习阵容发现流水线（计划 2）的机器学习基础设施。

已完成阶段：
* D1a features：零样本泛化特征工程（静态精灵知识库 + 双边九宫格张量 + 表格特征）；
* D1a dataset：Parquet 经验池、样本加权、去污染过滤与无泄露切分；
* D2a baseline_gbdt：LightGBM Deep Ensemble 表格代理基线（预测协议 + 指标 + 门控落盘）；
* D2a surrogate_scorer：Plan 1 LineupScorer / HybridScorer 闭环适配器；
* D3a model_transformer：双边九宫格跨注意力网络 + 5 模型 Deep Ensemble（懒加载）；
* D3a trainer：RTX 4080 训练 / 增量微调 / 验证集门控与自动回滚（懒加载）。

后续阶段（friday_pipeline / self_play）在同一包里追加。
"""
from . import dataset, features
from .baseline_gbdt import (AUX_TARGETS, BaseSurrogatePredictor, GBDTSurrogate, SurrogateError,
                            SurrogatePrediction, evaluate_surrogate_metrics, load_latest,
                            rank_score_proxy, save_with_gate)
from .dataset import (DATASET_VERSION, FEATURE_VERSION, append_records, compute_sample_weights,
                      import_real_pvp_benchmarks, load_dataset, split_by_defender_group,
                      split_by_time)
from .features import (D_CTX, D_TABULAR, D_UNIT, MECH_TAGS, MatchupFeatures, SpeciesFeatureBank,
                       augment_roster_with_virtual_species, build_virtual_roster,
                       extract_global_context, extract_matchup_tensors, extract_tabular_batch,
                       extract_tabular_features, feature_names, find_unverified_plugins_in_lineup)
from .surrogate_scorer import (MLSurrogateScorer, build_hybrid_scorer,
                               build_ml_surrogate_scorer, load_surrogate_predictor,
                               register_model_loader)
# ------------------------------------------------------------------ D4a
#: D4 公开符号（2026-12-09 D4a）：周五一键发现编排 + 阶段三自博弈。
#:
#: **刻意用模块内 import 而不是懒加载**：这两个模块本身只依赖标准库 + numpy，
#: 不 import torch / lightgbm / pymoo；而 `friday_pipeline` 里对耗资源的东西（训练器、
#: 求解器、`aoqi_sim.recommend_eval`）一律是**函数内延迟导入**，所以这里静态导入
#: 不会把重依赖拖进 `import aoqi_sim.ml`。
from . import self_play
from .friday_pipeline import (FridayDiscoverConfig, FridayPipelineError,
                               render_report, run_friday_discover,
                               run_historical_friday_backtest)
from .self_play import (MetaLeague, LeagueDefender, SelfPlayReport,
                        genome_to_opponent, league_payoff_matrix,
                        make_simulator_verify_fn, run_self_play)


#: D3 模型符号（model_transformer.py，懒加载：真的用到才 import torch）
_D3_LAZY_ATTRS = frozenset((
    "PairwiseSetTransformer", "SetTransformerSurrogate", "load_transformer_checkpoint",
    "stack_matchups", "multitask_loss", "transformer_device_name",
))

#: D3 训练器符号（trainer.py，同样懒加载）
_D3_TRAINER_ATTRS = frozenset((
    "TensorBatch", "TrainReport", "TrainerError", "build_splits", "build_tensor_batch",
    "incremental_finetune", "list_checkpoints", "load_checkpoint_states",
    "prune_checkpoints", "read_latest_metrics", "rollback_to_prev_checkpoint",
    "save_checkpoint_with_gate", "train_ensemble", "train_member",
))


def __getattr__(name):
    """D3 符号的懒加载。

    这样 D2 的表格基线（LightGBM）在没装 torch 的环境里照常工作，
    而 `from aoqi_sim.ml import SetTransformerSurrogate` 依然可用（首次访问才加载）。
    """
    if name in _D3_LAZY_ATTRS:
        from . import model_transformer as _model_transformer

        return getattr(_model_transformer, name)
    if name in _D3_TRAINER_ATTRS:
        from . import trainer as _trainer

        return getattr(_trainer, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))

__all__ = [
    "AUX_TARGETS", "BaseSurrogatePredictor", "D_CTX", "D_TABULAR", "D_UNIT",
    "DATASET_VERSION", "FEATURE_VERSION", "GBDTSurrogate", "MECH_TAGS", "MLSurrogateScorer",
    "MatchupFeatures", "SpeciesFeatureBank", "SurrogateError", "SurrogatePrediction",
    "append_records", "augment_roster_with_virtual_species", "build_hybrid_scorer",
    "build_ml_surrogate_scorer", "build_virtual_roster", "compute_sample_weights",
    "dataset", "evaluate_surrogate_metrics", "extract_global_context",
    "extract_matchup_tensors", "extract_tabular_batch", "extract_tabular_features",
    "feature_names", "features", "find_unverified_plugins_in_lineup",
    "import_real_pvp_benchmarks", "load_dataset", "load_latest", "load_surrogate_predictor",
    "rank_score_proxy", "register_model_loader", "save_with_gate", "split_by_defender_group",
    "split_by_time",
    # ---- D4a：周五一键发现编排 + 阶段三自博弈 ----
    "FridayDiscoverConfig", "FridayPipelineError", "LeagueDefender", "MetaLeague",
    "SelfPlayReport", "genome_to_opponent", "league_payoff_matrix",
    "make_simulator_verify_fn", "render_report", "run_friday_discover",
    "run_historical_friday_backtest", "run_self_play", "self_play",
    # D3（懒加载，见 __getattr__）
    "PairwiseSetTransformer", "SetTransformerSurrogate", "TensorBatch", "TrainReport",
    "TrainerError", "build_splits", "build_tensor_batch", "incremental_finetune",
    "load_transformer_checkpoint", "multitask_loss", "rollback_to_prev_checkpoint",
    "save_checkpoint_with_gate", "stack_matchups", "train_ensemble", "train_member",
];
