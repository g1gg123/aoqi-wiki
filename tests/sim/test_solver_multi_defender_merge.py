# -*- coding: utf-8 -*-
"""Phase 2 修复 2：多守阵 speed_margin / stability_penalty 合并 + runaway 余量透传。

旧缺陷（2026-12-09 实测）：

1. 加权合并 `speed_margin` 时分母用了含「无速度证据守阵」的 `total_weight`，
   于是 `[None, 82]` 被稀释成 41，把 safe 误判成 borderline；
2. `stability_penalty` 直接取 `per_defender[0]`，而 `rank_score` 走加权，
   核心等式 `rank_score == wilson_lower - stability_penalty.total` 被打破（偏差 0.02）。
"""
import pytest

from aoqi_sim import recommend_eval as ev
from aoqi_sim.solver import genome as genome_mod
from aoqi_sim.solver import objectives as objectives_mod
from aoqi_sim.solver import runner as runner_mod
from aoqi_sim.solver import scorer as scorer_mod

SEEDS = (0, 1, 2, 3)


def _run(seed, margin, max_actions=4, winner=0):
    row = {"seed": seed, "winner": winner, "rounds": 6, "first_side": True, "alive": 6,
           "max_round_hit": False, "unsupported": 0, "unsupported_unique": 0,
           "unsupported_samples": [], "reason": None, "error": None,
           "max_actions_per_turn": max_actions, "max_turns_per_round": 5,
           "max_psychic_per_round": 2,
           # `runaway` 由逐场结果写入（scan_runaway 口径），aggregate_runs 只汇总它
           "runaway": bool(max_actions > ev.RUNAWAY_ACTIONS_PER_TURN)}
    if margin is not None:
        row["speed_margin"] = margin
    return row


def _defender(index, weight=1.0):
    return objectives_mod.DefenderSpec.from_opponent(
        {"uid": index + 1, "name": "守阵%d" % (index + 1), "cf": {}, "records": {}},
        weight=weight, scene_name="排位赛")


def _result(margins, weights=None, max_actions=None):
    weights = list(weights or [1.0] * len(margins))
    max_actions = list(max_actions or [4] * len(margins))
    defenders = [_defender(index, weight) for index, weight in enumerate(weights)]
    scorer = scorer_mod.SimulatorScorer({"src": {}, "roster": {}}, defenders, workers=1,
                                        team_size=6, code_fn=lambda genome: "CODE")
    genome = genome_mod.LineupGenome(
        slots=(1, None, None, None, None, None, None, None, None))
    signature = genome.signature()
    for index, (margin, actions) in enumerate(zip(margins, max_actions)):
        for seed in SEEDS:
            scorer._runs[(defenders[index].defender_id, signature, seed, None)] = _run(
                seed, margin, max_actions=actions)
    return scorer._result_of(genome, signature, "CODE", None, defenders,
                             scorer_mod.EvalBudget(seeds=SEEDS))


@pytest.mark.parametrize("margins,expected,risk", [
    ((40.0,), 40.0, "borderline"),          # 单守阵：口径不变
    ((79.0, 82.0), 80.5, "safe"),           # 双守阵都在 80 附近 → 合并正好越过安全线
    ((0.0, 82.0), 41.0, "borderline"),       # 两个都有证据 → 按权重 1:1 平均
    ((None, 82.0), 82.0, "safe"),            # 旧 BUG：被稀释成 41 → borderline
    ((None, None), None, None),              # 全无证据：保持 None，不拿 0 冒充
])
def test_multi_defender_speed_margin_merge(margins, expected, risk):
    result = _result(margins)
    if expected is None:
        assert result.speed_margin is None
        assert result.stats.get("speed_margin") is None
    else:
        assert result.speed_margin == pytest.approx(expected)
        assert result.stats["speed_margin"] == pytest.approx(expected)
    assert result.stats["speed_risk"] == risk
    assert result.stats["stability_penalty"]["speed_risk"] == risk
    # 合并口径必须自洽：borderline 惩罚只可能出现在 borderline
    penalty = result.stats["stability_penalty"]
    assert (float(penalty.get("speed_borderline") or 0.0) > 0.0) == (risk == "borderline")


@pytest.mark.parametrize("margins", [(40.0,), (79.0, 82.0), (0.0, 82.0), (None, 82.0), (None, None)])
def test_multi_defender_rank_score_identity(margins):
    """核心等式 `rank_score == wilson_lower - stability_penalty.total`（误差 < 1e-9）。"""
    result = _result(margins)
    penalty = result.stats["stability_penalty"]
    delta = abs(float(result.rank_score) - (float(result.wilson_lower)
                                             - float(penalty["total"])))
    assert delta < 1e-9, "rank_score 与合并 stability_penalty 不自洽：%r" % (delta,)
    # 组分项之和也必须等于 total（否则报告展示会自相矛盾）
    parts = sum(float(penalty.get(name) or 0.0) for name in
                ("error", "unsupported", "max_round", "runaway", "speed_borderline",
                 "wipe_risk"))
    assert abs(parts - float(penalty["total"])) < 1e-9


def test_multi_defender_penalty_uses_all_defenders_not_first():
    """第 2 条守阵的团灭/不支持证据必须进合并结果（旧写法只看第 1 条）。"""
    defenders = [_defender(0), _defender(1)]
    scorer = scorer_mod.SimulatorScorer({"src": {}, "roster": {}}, defenders, workers=1,
                                        team_size=6, code_fn=lambda genome: "CODE")
    genome = genome_mod.LineupGenome(slots=(1, None, None, None, None, None, None, None, None))
    signature = genome.signature()
    for seed in SEEDS:
        scorer._runs[(defenders[0].defender_id, signature, seed, None)] = _run(seed, 100.0)
        row = _run(seed, 100.0, winner=1)
        row["alive"] = 0                                     # 第 2 条守阵每局都被团灭
        scorer._runs[(defenders[1].defender_id, signature, seed, None)] = row
    result = scorer._result_of(genome, signature, "CODE", None, defenders,
                               scorer_mod.EvalBudget(seeds=SEEDS))
    penalty = result.stats["stability_penalty"]
    assert result.stats["wipe_hits"] == pytest.approx(len(SEEDS) / 2.0)   # 加权 1:1
    assert float(penalty.get("wipe_risk") or 0.0) > 0.0
    assert penalty.get("wipe_hits") == pytest.approx(len(SEEDS) / 2.0)


def test_runaway_headroom_single_and_multi():
    single = ev.aggregate_runs([_run(seed, 40.0, max_actions=4) for seed in SEEDS])
    assert single["max_actions_per_turn"] == 4
    assert single["runaway_headroom"] == ev.RUNAWAY_ACTIONS_PER_TURN - 4
    """阈值本身不改（红线）：恰好 5 次出手时余量 0，6 次时为负。"""
    at_limit = ev.aggregate_runs([_run(seed, 40.0, max_actions=5) for seed in SEEDS])
    over = ev.aggregate_runs([_run(seed, 40.0, max_actions=6) for seed in SEEDS])
    assert at_limit["runaway_headroom"] == 0 and not at_limit["runaway_runs"]
    assert over["runaway_headroom"] == -1 and over["runaway_runs"] == len(SEEDS)
    assert ev.RUNAWAY_ACTIONS_PER_TURN == 5


def test_multi_defender_max_peak_and_payload_passthrough():
    result = _result([40.0, 40.0], max_actions=[2, 5])
    assert result.stats["max_actions_per_turn"] == 5
    assert result.stats["max_turns_per_round"] == 5
    assert result.stats["max_psychic_per_round"] == 2
    assert result.stats["runaway_headroom"] == 0
    payload = runner_mod._recommendation({"rank": 1, "signature": result.signature,
                                          "score": result})
    assert payload["max_actions_per_turn"] == 5
    assert payload["max_turns_per_round"] == 5
    assert payload["max_psychic_per_round"] == 2
    assert payload["runaway_headroom"] == 0


def test_recommendation_tolerates_legacy_stats_without_peak_fields():
    """兼容缺字段旧数据：写 None，不拿 0/5 冒充。"""
    payload = runner_mod._recommendation({"rank": 1, "score": None})
    for name in ("max_actions_per_turn", "max_turns_per_round",
                 "max_psychic_per_round", "runaway_headroom"):
        assert payload[name] is None, name