# -*- coding: utf-8 -*-
"""Phase 4：通用攻阵批量扫榜（recommend_sweep）与 CLI 参数单测。

覆盖：守阵库筛选、三种加权公式、Wilson/覆盖率/最克最怕汇总、进度回调、取消、
真实 184 守阵库的小规模冒烟（2 条守阵 × 1 套攻阵 × 1 种子）。
"""
import math
import os
import threading

import pytest

from aoqi_sim import arena
from aoqi_sim import arena_config as ac
from aoqi_sim import recommend_eval as ev
from aoqi_sim import recommend_sweep as sw

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
HAVE = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
        and os.path.isdir(CAPTURE))


@pytest.fixture(scope="module")
def ctx():
    if not HAVE:
        pytest.skip("缺少真实资源（cache/play、output/roster.json、capture/）")
    return ev.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER, offline=True)


def _runs(wins, losses):
    runs = []
    for index in range(wins):
        runs.append({"seed": index, "winner": 0, "rounds": 5, "alive": 3, "unsupported": 0,
                     "unsupported_unique": 0, "max_round_hit": False, "error": None})
    for index in range(losses):
        runs.append({"seed": wins + index, "winner": 1, "rounds": 7, "alive": 0,
                     "unsupported": 0, "unsupported_unique": 0, "max_round_hit": False,
                     "error": None})
    return runs


# ---------------------------------------------------------------- 守阵库

@pytest.mark.skipif(not os.path.isdir(CAPTURE), reason="缺少 capture/")
@pytest.mark.parametrize("mode,expected", [("all", 184), ("arena_classic", 42),
                                           ("arena_legend", 42), ("ranked", 100)])
def test_load_opponents_mode_counts(mode, expected):
    loaded = sw.load_opponents(CAPTURE, mode=mode)
    assert loaded["total"] == expected
    assert loaded["stats"]["by_mode"]


@pytest.mark.skipif(not os.path.isdir(CAPTURE), reason="缺少 capture/")
def test_load_opponents_limit_and_query():
    loaded = sw.load_opponents(CAPTURE, mode="all", max_opponents=3)
    assert len(loaded["opponents"]) == 3
    by_rank = sw.load_opponents(CAPTURE, mode="ranked")
    sample = next(item for item in by_rank["opponents"] if item.get("races"))
    needle = str(sample["races"][0])
    found = sw.load_opponents(CAPTURE, mode="ranked", query=needle)
    assert found["total"] >= 1
    assert all(needle in " ".join(str(race) for race in item["races"])
               or needle in str(item.get("uid")) for item in found["opponents"])


def test_normalize_sweep_mode_aliases():
    assert sw.normalize_sweep_mode("all") == "all"
    assert sw.normalize_sweep_mode("全部") == "all"
    assert sw.normalize_sweep_mode("legend") == "arena_legend"
    assert sw.normalize_sweep_mode("rank") == "ranked"
    with pytest.raises(ac.ModeRuleError):
        sw.normalize_sweep_mode("duel")


# ---------------------------------------------------------------- 权重

def test_rank_weights_monotonic_and_normalized():
    items = [{"rank": 1}, {"rank": 2}, {"rank": 4}, {"rank": None}]
    weighted, info = sw.apply_weights(items, "rank")
    weights = [item["weight"] for item in weighted]
    assert math.isclose(sum(weights), 1.0, rel_tol=1e-9)
    assert weights[0] > weights[1] > weights[2]
    assert weights[3] > 0
    assert "1 / sqrt(rank)" in info["formula"]


def test_power_weights_proportional_with_mean_fallback():
    items = [{"power": 100}, {"power": 300}, {"power": None}]
    weighted, info = sw.apply_weights(items, "power")
    weights = [item["weight"] for item in weighted]
    raw = [item["weight_raw"] for item in weighted]
    assert math.isclose(sum(weights), 1.0, rel_tol=1e-9)
    assert math.isclose(raw[1] / raw[0], 3.0, rel_tol=1e-9)
    assert math.isclose(raw[2] / raw[0], 2.0, rel_tol=1e-9)   # 均值 (100+300)/2=200
    assert "均值" in info["formula"]


def test_uniform_weights():
    items = [{"power": 1}, {"power": 999}]
    weighted, _info = sw.apply_weights(items, "uniform")
    assert math.isclose(weighted[0]["weight"], 0.5)
    assert math.isclose(weighted[1]["weight"], 0.5)


def test_apply_weights_unknown_mode_raises():
    with pytest.raises(sw.SweepError):
        sw.apply_weights([{"rank": 1}], "mystery")


# ---------------------------------------------------------------- 汇总

def test_summarize_candidate_metrics():
    candidate = {"label": "模板 1", "source": "template", "code": "AQTESTLEGEND",
                 "roundtrip_ok": True,
                 "lineup": {"mains": [{"slot": 0, "race": 7532, "name": "极"}], "links": []}}
    opponents = {"a:1": {"opponent_id": "a:1", "name": "甲", "rank": 1, "weight": 0.5,
                         "mode": "ranked"},
                 "a:2": {"opponent_id": "a:2", "name": "乙", "rank": 2, "weight": 0.5,
                         "mode": "classic"}}
    per_opponent = {"a:1": _runs(2, 0), "a:2": _runs(0, 2)}
    row = sw._summarize_candidate(candidate, per_opponent, opponents, top_k=2)
    assert row["weighted_winrate"] == 0.5
    assert row["unweighted_winrate"] == 0.5
    assert row["coverage_50"] == 1 and row["coverage_70"] == 1
    assert row["opponents_evaluated"] == 2
    assert row["wins"] == 2 and row["total"] == 4
    assert row["wilson_low"] < 0.5 < row["wilson_high"]
    assert row["best_matchups"][0]["opponent_id"] == "a:1"
    assert row["worst_matchups"][0]["opponent_id"] == "a:2"
    assert row["formation_code"] == "AQTESTLEGEND"
    assert row["lineup"]["mains"][0]["name"] == "极"


def test_summarize_candidate_handles_empty_runs():
    candidate = {"code": "AQTESTLEGEND", "lineup": {"mains": [], "links": []}}
    row = sw._summarize_candidate(candidate, {}, {}, top_k=1)
    assert row["weighted_winrate"] == 0.0
    assert row["coverage_50"] == 0
    assert row["best_matchups"] == [] and row["worst_matchups"] == []


def test_seeds_and_weight_validation():
    with pytest.raises(sw.SweepError):
        sw.sweep(capture_dir=CAPTURE, seeds=0)
    with pytest.raises(sw.SweepError):
        sw.sweep(capture_dir=CAPTURE, seeds=sw.MAX_SEEDS + 1)
    with pytest.raises(sw.SweepError):
        sw.sweep(capture_dir=CAPTURE, weight_mode="mystery")
    with pytest.raises(sw.SweepError):
        sw.sweep(capture_dir=CAPTURE, max_candidates=0)


# ---------------------------------------------------------------- 真实小规模冒烟

def test_sweep_small_real_run(ctx):
    progress = []
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="all", weight_mode="rank",
                      max_candidates=1, max_opponents=2, seeds=1, workers=1, top_k=2,
                      progress_cb=progress.append)
    assert result["ok"] is True and result["cancelled"] is False
    assert result["total_opponents"] >= 1
    # Phase 2 / S1：all 模式按编队容量匹配（6+1 候选只打 6+1 守阵，5+1 只打 5+1），
    # 跨容量的对局被显式跳过并记账，所以每个候选只评估与自己容量相同的那部分守阵。
    assert result["done_jobs"] == result["total_jobs"]
    assert result["done_jobs"] >= 1
    assert isinstance(result["skipped_pairs"], int) and result["skipped_pairs"] >= 0
    assert result["wilson_reference_only"] is True
    assert result["redlines"] == list(ac.REDLINES)
    assert progress and progress[0]["phase"] == "loading"
    assert progress[-1]["phase"] == "done" and progress[-1]["percent"] == 100.0
    row = result["ranking"][0]
    assert row["formation_code"]
    assert row["lineup"]["main_count"] >= 1
    assert row["opponents_evaluated"] == len(row["matchups"]) >= 1
    assert row["opponents_evaluated"] <= result["total_opponents"]
    for matchup in row["matchups"]:
        assert matchup.get("total"), matchup
        opp_limit = sw._scene_capacity(matchup.get("scene"), mode=matchup.get("mode"))
        if opp_limit:
            assert opp_limit == row["main_limit"], (
                matchup.get("opponent_id"), opp_limit, row["main_limit"])
    assert 0.0 <= row["weighted_winrate"] <= 1.0
    assert row["wilson_low"] <= row["wilson_high"]
    text = sw.format_report(result, top=1)
    assert "加权通吃" in text and "Wilson 95%" in text
    assert ac.REDLINE_SIM in text and ac.REDLINE_PROGRESSION in text


def test_sweep_cancel_via_progress(ctx):
    cancelled = {"value": False}

    def on_progress(payload):
        if payload.get("phase") == "candidates":
            cancelled["value"] = True

    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="all", weight_mode="uniform",
                      max_candidates=1, max_opponents=2, seeds=1, workers=1,
                      cancel_check=lambda: cancelled["value"], progress_cb=on_progress)
    assert result["cancelled"] is True
    assert result["done_jobs"] == 0
    assert result["ranking"] and result["ranking"][0]["matchups"] == []
    assert result["wilson_reference_only"] is True


def test_sweep_merges_saved_bans_and_can_disable(ctx, tmp_path):
    """mode 非 all 且未传 bans 时合并持久化禁选；use_saved_bans=False 只用手显式禁选。"""
    rules_path = str(tmp_path / "recommend-rules.json")
    ac.save_mode_bans("ranked", [7532], [307605], [], path=rules_path)
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="uniform",
                      max_candidates=1, max_opponents=1, seeds=1, workers=1,
                      rules_path=rules_path, bans={"banned_heroes": [307502]})
    assert result["bans"]["banned_species"] == [7532]
    assert result["bans"]["banned_heroes"] == [307502, 307605]
    assert result["bans"]["banned_psychics"] == []
    for row in result["ranking"]:
        races = [item["race"] for item in row["lineup"]["mains"]] \
            + [item["race"] for item in row["lineup"]["links"]]
        assert 7532 not in races
    # 显式关闭持久化禁选：只保留显式 bans
    result2 = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="ranked",
                       weight_mode="uniform", max_candidates=1, max_opponents=1, seeds=1,
                       workers=1, rules_path=rules_path, use_saved_bans=False,
                       bans={"banned_heroes": [307502]})
    assert result2["bans"] == {"banned_species": [], "banned_heroes": [307502],
                               "banned_psychics": []}


def test_sweep_cancel_event(ctx):
    event = threading.Event()
    event.set()
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="all", weight_mode="rank",
                      max_candidates=1, max_opponents=2, seeds=1, workers=1,
                      cancel_event=event)
    assert result["cancelled"] is True and result["done_jobs"] == 0


# ---------------------------------------------------------------- CLI

def test_sweep_cli_parser_and_codes():
    from tools import sweep_attack
    args = sweep_attack.build_parser().parse_args(
        ["--mode", "legend", "--weight", "power", "--codes", "AQ1LEGEND,AQ2LEGEND",
         "--codes", "AQ3LEGEND", "--max-candidates", "3", "--max-opponents", "10",
         "--seeds", "1", "--jobs", "2", "--ban-species", "7532", "--json", "--out", "x.json"])
    assert args.mode == "legend" and args.weight == "power"
    assert args.max_candidates == 3 and args.max_opponents == 10
    assert args.seeds == 1 and args.jobs == 2
    assert sweep_attack.collect_codes(args) == ["AQ1LEGEND", "AQ2LEGEND", "AQ3LEGEND"]
    # 默认值
    defaults = sweep_attack.build_parser().parse_args([])
    assert defaults.mode == "all" and defaults.weight == "rank"
    assert defaults.max_candidates == 5 and defaults.seeds == sw.DEFAULT_SEEDS

# ---------------------------------------------------------------- Phase 2：S1 all 模式分桶

def test_bucket_modes_split_all_into_classic_and_legend():
    """S1：mode=all 分成 6+1（经典）与 5+1（传奇）两桶；单模式保持原样。"""
    assert sw._bucket_modes("all") == [ac.MODE_ARENA_CLASSIC, ac.MODE_ARENA_LEGEND]
    assert sw._bucket_modes("ranked") == ["ranked"]
    assert sw._bucket_modes("arena_legend") == ["arena_legend"]
    assert sw._scene_capacity("排位赛") == 6
    assert sw._scene_capacity("传奇竞技场") == 5


def test_prepare_candidates_all_mode_generates_both_6_1_and_5_1(ctx):
    """S1：all 模式的自动候选必须同时含 6 主与 5 主两桶，且各自满编。"""
    prepared = sw.prepare_candidates(ctx, codes=(), mode="all", max_candidates=4,
                                     capture_dir=CAPTURE)
    candidates = prepared["candidates"]
    assert candidates, prepared["stats"]
    limits = sorted(set(item.get("main_limit") for item in candidates))
    assert 6 in limits and 5 in limits, [(c["label"], c.get("main_limit")) for c in candidates]
    for item in candidates:
        mains = item["lineup"]["mains"]
        assert len(mains) == item["main_limit"], (item["label"], len(mains), item["main_limit"])
    assert len(prepared["stats"].get("buckets") or []) == 2


def test_sweep_all_mode_matches_capacity_and_never_crosses(ctx):
    """S1：all 模式下 6+1 候选只打 6+1 守阵、5+1 只打 5+1，失败 0、往返全 true。"""
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="all", weight_mode="uniform",
                      max_candidates=2, max_opponents=6, seeds=1, workers=1, top_k=2)
    assert result["ok"] is True
    assert result["failures"] == []
    assert result["skipped_pairs"] > 0, "all 模式必须有跨桶对局被跳过"
    for row in result["ranking"]:
        assert row["code_roundtrip_ok"] is True
        assert row["main_limit"] in (5, 6), row["main_limit"]
        for matchup in row["matchups"]:
            opp_limit = sw._scene_capacity(matchup.get("scene"), mode=matchup.get("mode"))
            if opp_limit:
                assert opp_limit == row["main_limit"], (matchup.get("opponent_id"),
                                                        opp_limit, row["main_limit"])



# ---------------------------------------------------------------- Phase 2：P1-4 扫榜 affix 全链路

def test_prepare_candidates_affix_flows_into_generated_code(ctx):
    """P1-4：扫榜自动候选的阵型代码必须带评估档位，affix_match 自查通过。"""
    prepared = sw.prepare_candidates(ctx, codes=(), mode="arena_classic", max_candidates=1,
                                     capture_dir=CAPTURE, affix=6)
    candidates = prepared["candidates"]
    assert candidates, prepared["stats"]
    for item in candidates:
        assert item["affix"] == 6, item["label"]
        assert item["affix_in_code"] == 6, item["label"]
        assert ev.decode(item["code"]).get("a") == 6, item["label"]
        assert item["affix_match"] is True, item["label"]


def test_prepare_candidates_without_affix_keeps_zero_and_no_claim(ctx):
    """P1-4：不指定 affix 时保持旧口径（a=0），且不谎报 affix_match。"""
    prepared = sw.prepare_candidates(ctx, codes=(), mode="arena_classic", max_candidates=1,
                                     capture_dir=CAPTURE)
    candidates = prepared["candidates"]
    assert candidates, prepared["stats"]
    for item in candidates:
        assert item["affix_in_code"] == 0, item["label"]
        assert item["affix_match"] is None, item["label"]


def test_sweep_affix_reaches_generated_candidates(ctx):
    """P1-4：sweep(affix=6) 的候选代码与结果行都记 6 档（评估口径 = 交付口径）。"""
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="arena_classic",
                      max_candidates=1, max_opponents=1, seeds=1, workers=1, top_k=1,
                      affix=6)
    assert result["ok"] is True and result["ranking"]
    row = result["ranking"][0]
    assert row["affix_in_code"] == 6, row
    assert row["affix_match"] is True, row
