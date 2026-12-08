# -*- coding: utf-8 -*-
"""Plan 1 求解器闭环适配器（周五深度学习阵容发现 · D2a）。

设计文档：docs/superpowers/specs/2026-12-06-friday-dl-lineup-discovery-design.md
§2（D1 求解器挂 HybridScorer）、§7.1（surrogate_scorer.py）
接口盘点：tmp/plan2_survey.md §3（scorer.py 的协议与字段）、§10（挂载最小方法集）

本模块做三件事，**一行求解器代码都不用改**：

1. MLSurrogateScorer：把任意 BaseSurrogatePredictor（D2 GBDT / D3 Set-Transformer）
   包成 Plan 1 的 LineupScorer（唯一方法 score_batch(genomes, defenders, budget)）；
2. build_hybrid_scorer：组装 Plan 1 原生 HybridScorer(surrogate, simulator, top_k, beta)，
   代理海选 -> UCB Top-K -> 模拟器精评，可直接挂进 SingleDefenderObjective / MetaPoolObjective；
3. load_surrogate_predictor：按 metadata.json 的 model_type 自动挑加载器（gbdt 已实现，
   transformer 留注册表给 D3）。

三条硬口径
----------
1. **守阵特征只提一次**：每个守阵的装配（DefenderCache）与 SideTensor 在第一次打分时算好，
   之后同一守阵的所有批次复用——1 万套候选 × M 个守阵只付 M 次装配成本。
2. **rank_score 复用 Plan 1 公式**，绝不自己发明：代理预测先落成一份与
   recommend_eval.aggregate_runs 同构的统计（胜/负场 + Wilson 区间 + 稳定性惩罚分项），
   再交给 recommend_eval.rank_score(stats) 算分。
3. **不确定度是第一等公民**：score_batch 把集成标准差写进 ScoreResult.uncertainty，
   HybridScorer 的 UCB（rank_score + beta * uncertainty）才有东西可用。

Python 3.8 语法红线：不写运行时 list[int]、不用 match / str.removeprefix。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .. import recommend_eval as eval_mod
from ..solver.scorer import EvalBudget, ScoreResult, SurrogateScorer, robustness_of
from .baseline_gbdt import (D_TABULAR, MAX_ROUNDS_REF, BaseSurrogatePredictor,
                            GBDTSurrogate, SurrogateError, rank_score_proxy)
from .features import MatchupFeatures, SpeciesFeatureBank, extract_matchup_tensors

_LOG = logging.getLogger(__name__)

#: 代理预测的「等价观测场次」：把胜率 p 折算成 wins = round(p * VOTE_TOTAL) 场，
#: 再用与真跑完全相同的 Wilson 下界公式换算，于是 rank_score 的量级与
#: SimulatorScorer 在 3–5 颗种子上给出的分可比（不会一边 0.6 一边 0.9）。
#:
#: 为什么不取 1：wilson_lower(p, 1) 在 p < 0.5 时**恒为 0**，一半候选会塌到同分，
#: UCB 只能靠 sigma 排序，代理海选直接失去区分度（实测 0.1/0.2/0.3 全是 0.0）。
#: 为什么不取 20+：那会把 p=0.9 推到 0.60 以上，未精评的代理分反过来压过真实精评分。
VOTE_TOTAL = 10

#: 每个守阵的候选池规模（真实搜索里守阵可打的攻方数量）。它只用于：
#: 1. Top-20 召回的「前 15%」门槛；2. 代理分里的稳定性惩罚量纲。默认按 200 条估计。
DEFAULT_CANDIDATES_PER_DEFENDER = 200

#: 模型类型 -> 加载器（D3 落地时只需在这里注册 "transformer"）
_MODEL_LOADERS: Dict[str, Callable[..., Any]] = {}


def register_model_loader(model_type, loader):
    """注册自定义预测器加载器（D3 的 Set-Transformer 在这里注册一次即可）。"""
    name = str(model_type or "").strip()
    if not name:
        raise ValueError("model_type 不能为空")
    if not callable(loader):
        raise ValueError("loader 必须可调用（接受模型目录，返回 BaseSurrogatePredictor）")
    _MODEL_LOADERS[name] = loader
    return name


register_model_loader(GBDTSurrogate.model_type, GBDTSurrogate.load)


#: Set-Transformer 的元数据文件名（与 model_transformer.LATEST_META_FILENAME 同值；
#: 这里写常量而不是 import，是为了避免 `surrogate_scorer` 反向依赖 torch 模块）。
LATEST_META_FILENAME = "latest.meta.json"
#: GBDT 的检查点目录名（`latest/` 里放 metadata.json）
LATEST_DIRNAME = "latest"


def _resolve_metadata_path(directory):
    """模型目录 -> 元数据文件路径（顶层 metadata.json > 顶层 latest.meta.json > latest/metadata.json）。

    三个位置都按真实仓库的落盘约定检查；都不存在返回 None（由调用方给中文原因）。
    """
    import os

    candidates = (os.path.join(directory, "metadata.json"),
                  os.path.join(directory, LATEST_META_FILENAME),
                  os.path.join(directory, LATEST_DIRNAME, "metadata.json"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def load_surrogate_predictor(model_dir, model_type=None):
    """按 metadata.json 的 model_type 自动加载预测器。

    model_type 显式给出时优先用它（便于加载非标准目录）；否则读 model_dir/metadata.json。
    不认识的 model_type 直接抛中文原因，绝不静默退回某个默认实现。
    """
    import os

    from .baseline_gbdt import METADATA_FILENAME

    directory = os.path.abspath(model_dir)
    if not os.path.isdir(directory):
        raise SurrogateError("模型目录不存在：%s" % (directory,))
    kind = model_type
    load_dir = directory
    if not kind:
        # 两套元数据文件名：D2 的 GBDT 用 `metadata.json`（在 latest/ 里），
        # D3 的 Set-Transformer 用 `latest.meta.json`（在模型目录顶层，与 latest.pt 并列）。
        # 2026-12-09（D4a）实测踩过：只认前者会让 `load_surrogate_predictor(models/surrogate)`
        # 直接抛「缺少 metadata.json」——于是 ml_train 的 --benchmark-solver 与
        # friday_pipeline 的代理加载在 transformer 权重上全部失效。
        path = _resolve_metadata_path(directory)
        if path is None:
            raise SurrogateError(
                "模型目录里既没有 %s 也没有 %s，无法判断模型类型：%s"
                % (METADATA_FILENAME, LATEST_META_FILENAME, directory))
        load_dir = os.path.dirname(path)
        import json

        try:
            with open(path, encoding="utf-8-sig") as stream:
                payload = json.load(stream)
        except (OSError, ValueError) as exc:
            raise SurrogateError("模型元数据读取失败：%s（%s）" % (path, exc))
        kind = str((payload or {}).get("model_type") or "")
    kind = str(kind or "").strip()
    loader = _MODEL_LOADERS.get(kind)
    if loader is None and kind == "transformer":
        # 惰性注册：`model_transformer` 装了 torch 才会 import 成功；
        # 这一步让「只 import 了 surrogate_scorer」的调用方也能加载 D3 权重。
        try:
            from . import model_transformer as _mt      # noqa: F401 - 只为触发注册

            loader = _MODEL_LOADERS.get(kind)
        except Exception as exc:                           # noqa: BLE001 - 缺 torch 要可读
            raise SurrogateError(
                "模型类型 transformer 需要 PyTorch（%s）；请用 "
                "D:/aoqi-envs/aoqi-dl/Scripts/python.exe 运行" % (exc,))
    if loader is None:
        raise SurrogateError("暂不支持的模型类型 %r（已注册：%s）"
                             % (kind, "、".join(sorted(_MODEL_LOADERS)) or "无"))
    if not os.path.isfile(os.path.join(load_dir, METADATA_FILENAME)) and os.path.isfile(
        os.path.join(load_dir, LATEST_DIRNAME, METADATA_FILENAME)
    ):
        load_dir = os.path.join(load_dir, LATEST_DIRNAME)
    return loader(load_dir)


def surrogate_stats(win_rate, avg_rounds=None, avg_alive=None, first_side_rate=None,
                    uncertainty=0.0, team_size=6):
    """代理预测 -> 与 aggregate_runs 同构的统计 dict（再交给 rank_score 算分）。

    设计要点：**不伪造场次**。总场次取 VOTE_TOTAL，胜场 = round(p * total)，
    于是 wilson_lower 与真实样本量口径一致地下调。runaway / unsupported / 打满回合
    三项固定为 0：代理预测**不携带**这些证据，写 0 是「没有反证」而不是「已知安全」。
    """
    total = max(1, int(VOTE_TOTAL))
    rate = min(1.0, max(0.0, float(win_rate)))
    wins = min(total, max(0, int(round(rate * total))))
    losses = total - wins
    lower, upper = eval_mod.wilson_interval(wins, total)
    rounds = (None if avg_rounds is None else max(0.0, float(avg_rounds)))
    alive = (None if avg_alive is None else max(0.0, float(avg_alive)))
    first = (None if first_side_rate is None
             else min(1.0, max(0.0, float(first_side_rate))))
    stats = {
        "total": total, "valid": total, "errors": 0,
        "wins": wins, "losses": losses, "win_rate": rate,
        "wilson_lower": lower, "wilson_upper": upper,
        "avg_rounds": rounds,
        "avg_alive": alive,
        "first_side_rate": first,
        "max_round_rate": 0.0,
        "max_round_hits": 0,
        "runaway_rate": 0.0,
        "unsupported_avg": 0.0,
        "speed_margin": None,
        "speed_margin_matched": 0,
        "worst_alive": (None if alive is None else int(round(alive))),
        "win_rate_std": float(uncertainty),
        # 不确定度既作 ScoreResult.uncertainty，也在这里留一份，让报告能看出「这个分是预测的」
        "uncertainty": float(uncertainty),
    }
    stats["stability_penalty"] = eval_mod.stability_penalty(stats)
    stats["rank_score"] = eval_mod.rank_score(stats)
    stats["shaping_bonus"] = 0.0
    stats["progress_score"] = None
    stats["source"] = "surrogate"
    stats["team_size"] = int(team_size)
    return stats


# ---------------------------------------------------------------- 守阵侧缓存

class _DefenderSide(object):
    """一个守阵在特征侧的缓存（只算一次，之后所有批次复用）。

    字段：
    * spec：DefenderSpec（求解器侧的不可变封装）；
    * weight：加权汇总用的权重（<= 0 时按 1.0 处理，与 Plan 1 口径一致）；
    * matchup_key：塞进 MatchupFeatures 的守阵侧缓存键（features 的 side_cache 认它）；
    * units / affix / hero_skill / psychic_skill / buff_id / scene：装配后的守阵事实。
    """

    __slots__ = ("spec", "defender_id", "weight", "scene", "buff_id", "matchup_key",
                 "units", "affix", "hero_skill", "psychic_skill", "warnings", "samples")

    def __init__(self, spec, weight, scene, buff_id, matchup_key, units, affix,
                 hero_skill, psychic_skill, warnings):
        self.spec = spec
        self.defender_id = str(getattr(spec, "defender_id", "") or "")
        self.weight = float(weight)
        self.scene = scene
        self.buff_id = buff_id
        self.matchup_key = matchup_key
        self.units = units
        self.affix = affix
        self.hero_skill = hero_skill
        self.psychic_skill = psychic_skill
        self.warnings = list(warnings or ())
        self.samples = 0


def _spec_weight(spec):
    """守阵权重（Plan 1 的 DefenderSpec.weight；非法值退回 1.0）。"""
    value = getattr(spec, "weight", 1.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 1.0
    return float(value) if float(value) > 0.0 else 1.0


def _spec_scene(spec):
    return str(getattr(spec, "scene_name", "") or "排位赛")


def _spec_buff(spec):
    value = getattr(spec, "defense_buff", None)
    if value is None:
        opponent = getattr(spec, "opponent", None) or {}
        value = opponent.get("defense_buff") if isinstance(opponent, dict) else None
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


def _defender_units(spec, context=None, bank=None, plugins=None):
    """守阵 -> (单位列表, 阵型加成, 英雄技, 通灵技, warnings)。

    三级路径，口径逐级放宽但**始终与模拟器同源**：

    1. 有 context（recommend_eval.load_context 的返回值）：直接走 DefenderCache，
       与模拟器精评完全同口径；
    2. 没有 context 但有 SpeciesFeatureBank（离线造特征/单测）：走
       lineup.lineup_from_opponent + inputs._assemble，与 features._genome_from_opponent
       是同一条装配链（因此抽出来的单位带真实面板与 relation）；
    3. 都没有：返回空列表 + 中文原因，调用方据此跳过（绝不伪造单位）。
    """
    warnings = []
    opponent = getattr(spec, "opponent", None) or {}
    if not isinstance(opponent, dict):
        opponent = {}
    if context is not None:
        try:
            cache = eval_mod.DefenderCache(context, opponent, scene_name=_spec_scene(spec),
                                           mode=getattr(spec, "mode", None))
            units = list(cache.enemy_units or ())
            extra = dict(cache.extra or {})
            warnings.extend(cache.warnings or ())
            return units, int(cache.affix or 0), extra.get("hero_skill"), \
                extra.get("psychic_skill"), warnings
        except Exception as exc:                              # noqa: BLE001 - 装配失败要给可读原因
            warnings.append("守阵装配失败（%s）：%s" % (type(exc).__name__, exc))
    src = {}
    if context is not None:
        src = context.get("src") or {}
    elif bank is not None:
        src = getattr(bank, "src", None) or {}
    if not src:
        warnings.append("没有官方资源（context/bank），无法装配守阵单位")
        return [], 0, None, None, warnings
    try:
        from ..inputs import _assemble
        from ..lineup import lineup_from_opponent

        _formation, units, progressions, extra, lineup_warnings = lineup_from_opponent(
            src, opponent)
        warnings.extend(lineup_warnings or ())
        extra = dict(extra or {})
        entry_ids = set(str(key) for key in (plugins or {})
                        if str(key).startswith(("词条:", "英雄:", "元素:", "精灵:")))
        try:
            _assemble(src, units, entry_ids, (), progressions, dict(plugins or {}))
        except Exception as exc:                              # noqa: BLE001 - 装配失败按未装配继续
            warnings.append("守阵单位装配失败（%s）：%s" % (type(exc).__name__, exc))
        return list(units or ()), int(extra.get("affix") or 0), extra.get("hero_skill"), \
            extra.get("psychic_skill"), warnings
    except Exception as exc:                                  # noqa: BLE001 - 再退一步给空守阵
        warnings.append("守阵解包失败（%s）：%s" % (type(exc).__name__, exc))
        return [], 0, None, None, warnings


# ---------------------------------------------------------------- 打分器

class MLSurrogateScorer(object):
    """LineupScorer 的代理实现：批量候选 × 守阵池 -> ScoreResult 序列。

    只实现一个协议方法 score_batch(genomes, defenders=None, budget=None)：

    * defenders 缺省用构造时给的守阵池；
    * 守阵池只支持 DefenderSpec（求解器给的就是它）或 {uid, name, cf, records} 守阵 dict
      （后者会被 DefenderSpec.from_opponent 包一层）；
    * 一批 B 个候选 × M 个守阵**只调一次** predictor.predict_matchups，
      再按守阵权重加权汇总赢率/回合/存活/先手/rank_score/uncertainty。
    """

    #: 与 Plan 1 打分器一致的来源标记（报告里 evaluation.scorer 读它）
    source = "surrogate"

    def __init__(self, predictor, bank, defenders=None, team_size=6,
                 max_rounds_ref=MAX_ROUNDS_REF, context=None, candidates_per_defender=None,
                 progress=None):
        if predictor is None:
            raise ValueError("MLSurrogateScorer 需要预测器（GBDTSurrogate 或 D3 实现）")
        if not hasattr(predictor, "predict_matchups"):
            raise ValueError("预测器必须实现 predict_matchups(matchups, bank=None)")
        #: 预测器的特征口味：True = 直接吃双边九宫格 MatchupFeatures 列表
        #: （D3 Set-Transformer），False = 走 extract_tabular_batch（D2 GBDT 基线）。
        #: 这只影响「怎么把输入送进预测器」，不改变任何打分逻辑与缓存语义。
        self.uses_matchup_tensors = bool(
            getattr(predictor, "uses_matchup_tensors", False))
        self.predictor = predictor
        self.bank = bank
        self.team_size = max(1, int(team_size or 6))
        self.max_rounds_ref = float(max_rounds_ref or MAX_ROUNDS_REF)
        self.context = context
        self.candidates_per_defender = (None if candidates_per_defender is None
                                        else max(1, int(candidates_per_defender)))
        self.progress = progress or (lambda *_a, **_k: None)
        self._sides: Dict[str, _DefenderSide] = {}
        self._cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._order: List[str] = []
        #: 记账（报告与单测直接读）
        self.calls = 0
        self.matchups_built = 0
        self.defenders_built = 0
        self.batch_hits = 0
        self.last_stats: Dict[str, Any] = {}
        if defenders:
            self.ensure_defenders(defenders)

    # ---- 守阵侧 ----

    def ensure_defenders(self, defenders):
        """批量注册守阵（每个守阵只装配一次）；返回 _DefenderSide 列表。"""
        sides = []
        for item in defenders or ():
            sides.append(self.ensure_defender(item))
        return sides

    def ensure_defender(self, defender):
        """注册单个守阵（已注册直接命中缓存）。"""
        spec, buff, scene = _normalize_defender(defender)
        key = str(spec.defender_id)
        cached = self._sides.get(key)
        if cached is not None:
            # 同 defender_id 但配置变了（比如换了场景）要重建，否则缓存会串味
            if (cached.scene == scene and cached.buff_id == buff
                    and cached.spec.opponent == spec.opponent):
                return cached
        units, affix, hero_skill, psychic_skill, warnings = _defender_units(
            spec, self.context, bank=self.bank, plugins=getattr(self.bank, "plugins", None))
        if not units:
            warnings = list(warnings) + [
                "守阵没有任何可用单位（%s）：装配为空，打分会被跳过" % (key,)]
        side = _DefenderSide(spec=spec, weight=_spec_weight(spec), scene=scene, buff_id=buff,
                             matchup_key="defender:%s:%s:%s" % (key, scene, buff),
                             units=units, affix=affix, hero_skill=hero_skill,
                             psychic_skill=psychic_skill, warnings=warnings)
        self._sides[key] = side
        self.defenders_built += 1
        if key not in self._order:
            self._order.append(key)
        return side

    def defenders_of(self, defenders=None):
        """本次调用的守阵列表（缺省用构造时的守阵池）。"""
        if defenders:
            return self.ensure_defenders(defenders)
        sides = [self._sides[key] for key in self._order if key in self._sides]
        if not sides:
            raise ValueError("MLSurrogateScorer 需要至少一个守阵（defenders 为空）")
        return sides

    def reset_cache(self):
        """清空已打分的 (候选, 守阵, 场景) 缓存（预测器换了/重训后调用）。"""
        self._cache = {}
        self.batch_hits = 0

    # ---- 特征 ----

    def _matchup_of(self, genome, side):
        """单对 (候选, 守阵) -> MatchupFeatures（攻守两侧都复用 side_cache 键）。

        **攻方也必须有缓存键**（2026-12-09 D4a 实测）：`extract_matchup_tensors` 里攻方走
        `_genome_from_opponent`/`_assemble` 的单条解析成本约 46 ms，一批 1 万套候选 x 20
        个守阵若逐条重解析攻方，光特征侧就要多花十几分钟。这里用 `genome.signature()`
        作键（同一候选在多个守阵上只解析一次），与 `def_side_key` 同一机制、互不影响。
        """
        return extract_matchup_tensors(
            genome, side.units, scene=side.scene, buff_id=side.buff_id, bank=self.bank,
            attacker_affix=int(genome.affix or 0), defender_affix=side.affix,
            atk_side_key=genome.signature(), def_side_key=side.matchup_key)

    def build_matchups(self, genomes, sides):
        """B 套候选 × M 个守阵 -> 扁平 MatchupFeatures 列表（顺序 = 候选优先、守阵次之）。"""
        matchups = []
        for genome in genomes:
            for side in sides:
                matchups.append(self._matchup_of(genome, side))
        self.matchups_built += len(matchups)
        return matchups

    # ---- 打分 ----

    def _stats_of(self, win_rate, avg_rounds, avg_alive, first_side_rate, uncertainty,
                  team_size):
        """代理预测 -> 统计 dict（模块级 surrogate_stats 的薄委托，保留旧调用点）。"""
        return surrogate_stats(win_rate, avg_rounds=avg_rounds, avg_alive=avg_alive,
                               first_side_rate=first_side_rate, uncertainty=uncertainty,
                               team_size=team_size)

    def score_batch(self, genomes, defenders=None, budget=None):
        """批量打分：一次推理算完 B x M 个对阵，再按守阵权重汇总。"""
        genomes = [genome.canonical() for genome in (genomes or ())]
        if not genomes:
            return []
        budget = (budget or EvalBudget(seeds=(0,))).normalized()
        sides = self.defenders_of(defenders)
        usable = [side for side in sides if side.units]
        if not usable:
            raise ValueError("MLSurrogateScorer 的守阵全部装配为空，无法打分")
        # 1) 命中缓存的直接复用，缺失的攒成一批一次性推理
        pending = []
        for position, genome in enumerate(genomes):
            for side_index, side in enumerate(usable):
                key = (genome.signature(), side.matchup_key)
                if key in self._cache:
                    self.batch_hits += 1
                    continue
                pending.append((key, genome, side_index, side))
        if pending:
            pending_matchups = [self._matchup_of(genome, side)
                                for _key, genome, _index, side in pending]
            self.matchups_built += len(pending_matchups)
            prediction = self.predictor.predict_matchups(pending_matchups, bank=self.bank)
            mu = np.asarray(prediction.win_rate_mean, dtype=np.float64).reshape(-1)
            sigma = np.asarray(prediction.win_rate_std, dtype=np.float64).reshape(-1)
            if mu.shape[0] != len(pending):
                raise SurrogateError("预测器返回 %d 条，但给了 %d 个对阵"
                                     % (mu.shape[0], len(pending)))
            if sigma.shape[0] != len(pending):
                raise SurrogateError("预测器返回的 sigma 条数（%d）与对阵数（%d）不一致"
                                     % (sigma.shape[0], len(pending)))
            def _aux(name):
                values = getattr(prediction, name, None)
                if values is None:
                    return None
                values = np.asarray(values, dtype=np.float64).reshape(-1)
                return values if values.shape[0] == len(pending) else None

            avg_rounds = _aux("avg_rounds")
            avg_alive = _aux("avg_alive")
            first_side = _aux("first_side_rate")
            for index, (key, _genome, side_index, side) in enumerate(pending):
                self._cache[key] = {
                    "win_rate": float(mu[index]),
                    "uncertainty": float(max(0.0, sigma[index])),
                    "avg_rounds": (None if avg_rounds is None else float(avg_rounds[index])),
                    "avg_alive": (None if avg_alive is None else float(avg_alive[index])),
                    "first_side_rate": (None if first_side is None
                                        else float(first_side[index])),
                    "defender_index": int(side_index),
                }
        # 2) 按守阵权重汇总
        results = []
        for genome in genomes:
            signature = genome.signature()
            per_defender = []
            weighted = {}
            total_weight = 0.0
            for side in sides:
                key = (signature, side.matchup_key)
                item = self._cache.get(key)
                if item is None:
                    continue
                stats = self._stats_of(item["win_rate"], item["avg_rounds"],
                                       item["avg_alive"], item["first_side_rate"],
                                       item["uncertainty"], self.team_size)
                weight = float(side.weight) or 1.0
                total_weight += weight
                entry = {
                    "defender_id": side.defender_id,
                    "label": getattr(side.spec, "label", None),
                    "weight": weight,
                    "stats": stats,
                    "rank_score": float(stats.get("rank_score") or 0.0),
                    "win_rate": float(stats.get("win_rate") or 0.0),
                    "wilson_lower": float(stats.get("wilson_lower") or 0.0),
                    "wilson_upper": float(stats.get("wilson_upper") or 0.0),
                    "first_side_rate": stats.get("first_side_rate"),
                    "avg_rounds": stats.get("avg_rounds"),
                    "worst_alive": stats.get("worst_alive"),
                    "speed_margin": None,
                    "max_round_rate": 0.0,
                    "progress_score": None,
                    "shaping_bonus": 0.0,
                    "runaway_rate": 0.0,
                    "unsupported_avg": 0.0,
                    "errors": 0,
                    "valid": int(stats.get("valid") or 0),
                    "total": int(stats.get("total") or 0),
                    "uncertainty": float(item["uncertainty"]),
                }
                for name in ("rank_score", "win_rate", "wilson_lower", "wilson_upper",
                             "uncertainty", "avg_rounds", "avg_alive", "first_side_rate"):
                    value = entry.get(name)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        weighted[name] = weighted.get(name, 0.0) + weight * float(value)
                per_defender.append(entry)
            if not per_defender:
                continue
            weight_sum = total_weight or 1.0
            merged = dict((name, value / weight_sum) for name, value in weighted.items())
            stats_merged = dict(per_defender[0].get("stats") or {})
            stats_merged["per_defender"] = [dict(row) for row in per_defender]
            stats_merged["weighted"] = {
                "rank_score": round(float(merged.get("rank_score", 0.0)), 9),
                "win_rate": round(float(merged.get("win_rate", 0.0)), 9),
                "wilson_lower": round(float(merged.get("wilson_lower", 0.0)), 9),
            }
            # 多守阵的稳定性字段一律走加权口径（与 SimulatorScorer 的 P1-9 修复同口径
            # 的字段集），不让第 1 条守阵绑架均值。
            for name in ("first_side_rate", "avg_rounds", "avg_alive", "uncertainty"):
                if name in weighted:
                    stats_merged[name] = round(float(merged.get(name) or 0.0), 9)
                else:
                    stats_merged.pop(name, None)
            stats_merged["win_rate_std"] = float(merged.get("uncertainty") or 0.0)
            stats_merged["rank_score"] = float(merged.get("rank_score", 0.0))
            stats_merged["win_rate"] = float(merged.get("win_rate", 0.0))
            stats_merged["wilson_lower"] = float(merged.get("wilson_lower", 0.0))
            stats_merged["wilson_upper"] = float(merged.get("wilson_upper", 0.0))
            stats_merged["stability_penalty"] = eval_mod.stability_penalty(stats_merged)
            result = ScoreResult(
                genome=genome, code=None, signature=signature, stats=stats_merged,
                rank_score=float(merged.get("rank_score", 0.0)),
                win_rate=float(merged.get("win_rate", 0.0)),
                wilson_lower=float(merged.get("wilson_lower", 0.0)),
                wilson_upper=float(merged.get("wilson_upper", 0.0)),
                first_side_rate=(None if "first_side_rate" not in weighted
                                 else float(merged.get("first_side_rate") or 0.0)),
                avg_rounds=(None if "avg_rounds" not in weighted
                            else float(merged.get("avg_rounds") or 0.0)),
                worst_alive=(None if "avg_alive" not in weighted
                             else int(round(merged.get("avg_alive") or 0.0))),
                speed_margin=None,
                runaway_rate=0.0,
                unsupported_avg=0.0,
                errors=0,
                uncertainty=float(merged.get("uncertainty") or 0.0),
                source="surrogate",
                per_defender=tuple(dict(row) for row in per_defender),
                max_round_rate=0.0,
                progress_score=None,
                shaping_bonus=0.0)
            result.robustness = robustness_of(stats_merged, team_size=self.team_size,
                                              max_rounds_ref=self.max_rounds_ref)
            results.append(result)
        self.calls += 1
        self.last_stats = self.stats_snapshot()
        return results

    # ---- 诊断 ----

    def stats_snapshot(self):
        """可序列化的运行统计（报告里 evaluation 段用）。"""
        return {"scorer": "surrogate",
                "calls": int(self.calls),
                "uses_matchup_tensors": bool(self.uses_matchup_tensors),
                "predictor": str(type(self.predictor).__name__),
                "defenders": len(self._sides),
                "defenders_built": int(self.defenders_built),
                "cached_pairs": len(self._cache),
                "cache_hits": int(self.batch_hits),
                "matchups_built": int(self.matchups_built),
                "team_size": int(self.team_size),
                "per_defender": [self._sides[key].warnings for key in self._order
                                 if key in self._sides and self._sides[key].warnings]}

    def as_predict_fn(self, defenders=None):
        """转成 Plan 1 SurrogateScorer 认的 predict_fn(genomes, defenders) -> [(rate, sigma)]。"""
        fixed = list(defenders or ())

        def predict(genomes, defenders_arg):
            targets = list(defenders_arg or fixed or ())
            results = self.score_batch(genomes, targets or None, None)
            return [(float(result.win_rate), float(result.uncertainty))
                    for result in results]

        return predict

    def as_surrogate_scorer(self, defenders=None, source="surrogate"):
        """包成 Plan 1 原生 SurrogateScorer（需要现成类而不是自写 score_batch 时用）。"""
        return SurrogateScorer(self.as_predict_fn(defenders), source=source)


def _normalize_defender(defender):
    """守阵表达 -> (DefenderSpec, buff_id, 场景名)。"""
    from ..solver.objectives import DefenderSpec

    if isinstance(defender, DefenderSpec):
        spec = defender
    elif isinstance(defender, dict):
        spec = DefenderSpec.from_opponent(defender,
                                          scene_name=str(defender.get("scene") or "排位赛"))
    else:
        raise TypeError("守阵应为 DefenderSpec 或守阵 dict，收到 %r"
                        % (type(defender).__name__,))
    return spec, _spec_buff(spec), _spec_scene(spec)


# ---------------------------------------------------------------- 工厂

def build_ml_surrogate_scorer(predictor, bank, defenders=None, team_size=6, context=None,
                              candidates_per_defender=None, progress=None):
    """造一个 MLSurrogateScorer（薄封装，便于测试注入）。"""
    return MLSurrogateScorer(predictor=predictor, bank=bank, defenders=defenders,
                             team_size=team_size, context=context,
                             candidates_per_defender=candidates_per_defender,
                             progress=progress)


def build_hybrid_scorer(surrogate, simulator, top_k=24, beta=0.25, on_verified=None):
    """组装 Plan 1 原生 HybridScorer（代理海选 -> UCB Top-K -> 模拟器精评）。

    surrogate 可以是：
    * MLSurrogateScorer（推荐：它已经是完整 LineupScorer）；
    * BaseSurrogatePredictor（会自动用 build_ml_surrogate_scorer 包一层，需要 bank 参数
      通过 predictor 上的 bank 或这里的 bank= 传入）。
    """
    from ..solver.scorer import HybridScorer

    if isinstance(surrogate, BaseSurrogatePredictor):
        bank = getattr(surrogate, "bank", None)
        if bank is None:
            raise ValueError("把裸预测器交给 build_hybrid_scorer 时，请先在预测器上挂 bank 属性，"
                             "或直接传 MLSurrogateScorer")
        surrogate = MLSurrogateScorer(predictor=surrogate, bank=bank)
    if not hasattr(surrogate, "score_batch"):
        raise ValueError("surrogate 必须实现 score_batch（LineupScorer 协议）")
    if not hasattr(simulator, "score_batch"):
        raise ValueError("simulator 必须实现 score_batch（通常是 SimulatorScorer）")
    hybrid = HybridScorer(surrogate=surrogate, simulator=simulator, top_k=top_k, beta=beta,
                          on_verified=on_verified)
    # engine_pymoo 会读写 target.max_sim_calls 来给精评预留预算；HybridScorer 本身没有这个
    # 属性，这里把它代理到模拟器上（不改变任何打分逻辑）。
    hybrid.max_sim_calls = getattr(simulator, "max_sim_calls", None)
    return hybrid


__all__ = [
    "DEFAULT_CANDIDATES_PER_DEFENDER", "MLSurrogateScorer", "VOTE_TOTAL",
    "build_hybrid_scorer", "build_ml_surrogate_scorer", "load_surrogate_predictor",
    "register_model_loader", "surrogate_stats",
];
