# -*- coding: utf-8 -*-
"""深度学习阵容发现流水线（计划 2）的机器学习基础设施。

D1a 只包含：
* features：零样本泛化特征工程（静态精灵知识库 + 双边九宫格张量 + 表格特征）；
* dataset：Parquet 经验池、样本加权、去污染过滤与无泄露切分。

后续阶段（baseline_gbdt / model_transformer / trainer / surrogate_scorer ...）在同一包里追加。
"""
from . import dataset, features
from .dataset import (DATASET_VERSION, FEATURE_VERSION, append_records, compute_sample_weights,
                      import_real_pvp_benchmarks, load_dataset, split_by_defender_group,
                      split_by_time)
from .features import (D_CTX, D_TABULAR, D_UNIT, MECH_TAGS, MatchupFeatures, SpeciesFeatureBank,
                       augment_roster_with_virtual_species, build_virtual_roster,
                       extract_global_context, extract_matchup_tensors, extract_tabular_batch,
                       extract_tabular_features, feature_names, find_unverified_plugins_in_lineup)

__all__ = [
    "D_CTX", "D_TABULAR", "D_UNIT", "DATASET_VERSION", "FEATURE_VERSION", "MECH_TAGS",
    "MatchupFeatures", "SpeciesFeatureBank", "append_records",
    "augment_roster_with_virtual_species", "build_virtual_roster", "compute_sample_weights",
    "dataset", "extract_global_context", "extract_matchup_tensors", "extract_tabular_batch",
    "extract_tabular_features", "feature_names", "features", "find_unverified_plugins_in_lineup",
    "import_real_pvp_benchmarks", "load_dataset", "split_by_defender_group", "split_by_time",
]
