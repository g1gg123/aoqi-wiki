# -*- coding: utf-8 -*-
"""Phase 4：通用攻阵批量扫榜（recommend_sweep）与 CLI 参数单测。

覆盖：守阵库筛选（分区不变量 + 下限守卫）、三种加权公式、Wilson/覆盖率/最克最怕汇总、
进度回调、取消、真实守阵库的小规模冒烟（2 条守阵 × 1 套攻阵 × 1 种子）。
"""
import json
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
def test_load_opponents_mode_counts_partition_and_floor():
    """守阵库按模式分区：`all` 恒等于三个子模式之和，且不低于真实抓包的下限。

    原用例写死 184/42/42/100（2026-11-27 抓包快照）。2026-11-30 重新抓包后是 183/41/42/99：
    排行榜条目会随抓包换代增减（排位赛传说榜 100 → 99 是真实数据变化，不是解析回归），
    因此这里不再锁死条数，改锁**不变量**：
    1. 分区恒等式 `all == classic + legend + ranked`（解析器丢/重算守阵会先破坏它）；
    2. 每个模式都要有条目且 `stats.by_mode` 与按模式的条数一致；
    3. 下限守卫：真实抓包里三个模式都远多于这些条数，跌破说明解析链路坏了；
    4. 每条守阵的 `cf.ps` 必须是 9 项（装配前提）。
    """
    counts = {mode: sw.load_opponents(CAPTURE, mode=mode) for mode in
              ("all", "arena_classic", "arena_legend", "ranked")}
    total = {mode: loaded["total"] for mode, loaded in counts.items()}
    assert total["all"] == total["arena_classic"] + total["arena_legend"] + total["ranked"]
    assert total["arena_classic"] >= 36 and total["arena_legend"] >= 36 and total["ranked"] >= 90
    loaded = counts["all"]
    assert loaded["stats"]["by_mode"]
    assert sum(loaded["stats"]["by_mode"].values()) == loaded["total"]
    for mode, item in ((mode, item) for mode, loaded in counts.items() for item in loaded["opponents"]):
        slots = str((item.get("cf") or {}).get("ps") or "").split("#")
        assert len(slots) == 9, (mode, item.get("opponent_id"), slots)
    assert len({item["opponent_id"] for item in counts["arena_legend"]["opponents"]}) == \
        total["arena_legend"]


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

def test_solve_pvp_cli_parser_and_codes():
    """旧 tools/sweep_attack.py 已删除（2026-12-07），扫榜参数统一归 tools/solve_pvp.py。"""
    import sys as _sys

    here = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "tools")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import solve_pvp

    args = solve_pvp.build_parser().parse_args(
        ["--target", "pool", "--mode", "legend", "--weight", "power",
         "--codes", "AQ1LEGEND,AQ2LEGEND", "--codes", "AQ3LEGEND",
         "--max-opponents", "10", "--ban-species", "7532", "--json-out", "x.json"])
    assert args.mode == "legend" and args.weight == "power"
    assert args.max_opponents == 10
    assert args.codes == ["AQ1LEGEND,AQ2LEGEND", "AQ3LEGEND"]
    assert args.ban_species == [7532]
    # 默认值
    defaults = solve_pvp.build_parser().parse_args([])
    assert defaults.mode == "all" and defaults.weight == "rank"
    # 旧版局部搜索的专属参数必须不再存在（防止有人把入口加回来）
    import pytest as _pytest
    with _pytest.raises(SystemExit):
        solve_pvp.build_parser().parse_args(["--max-candidates", "3"])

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


def _capture_defends_without_affix(limit=6):
    """本机 `capture/` 里**守阵自身阵型加成 a == 0** 的几条守阵 → 一份临时合成抓包目录。

    为什么要有这一步（R3-4，2026-12-05）：`test_prepare_candidates_without_affix_keeps_zero_and_no_claim`
    原本盲取 `capture/` 自动生成的第一套候选，断言 `affix_in_code == 0`。它想验证的是「调用方
    **不指定** affix 时，代码里的 a 保持守阵原值、且**不谎报** affix_match」；但在本机 `capture/`
    更新到含 `a=5` 的守阵（经典·战区3（归墟）第 1 名）之后，自动生成的首套候选继承的是守阵自身的
    a=5，于是断言把「守阵原值」误当成「必须为 0」而失败——这是**夹具与本机数据强耦合**，不是代码
    回归。这里改成显式挑选「守阵自身 a == 0」的那几条守阵写成临时抓包（不改任何断言语义：
    仍然是「不指定 affix → 代码 a 保持原值 0、affix_match 为 None」），并顺带锁定「有 a != 0
    的守阵时同样保持原值、不做任何改写」。
    """
    from aoqi_sim import arena as arena_mod

    data = arena_mod.load(CAPTURE)
    picked = []
    for task in data["tasks"]:
        for defend in task["defends"]:
            formation = defend.get("formation") or {}
            # 守阵自身的阵型加成 = `cf.addpi`（与 `recommend_candidates.skeleton_of` 同源）
            if not (isinstance(formation, dict) and formation.get("ps")):
                continue
            if int(formation.get("addpi") or 0) != 0:
                continue
            plain = {key: value for key, value in defend.items()
                     if key not in ("rank", "buff_id")}
            picked.append(dict(plain, name=defend.get("name"), uid=defend.get("uid")))
            if len(picked) >= limit:
                break
        if len(picked) >= limit:
            break
    return picked


def test_prepare_candidates_without_affix_keeps_zero_and_no_claim(ctx, tmp_path):
    """P1-4：不指定 affix 时保持守阵原值（a=0），且不谎报 affix_match。

    R3-4：改用「守阵自身 a == 0」的合成抓包（见 `_capture_defends_without_affix` 的说明），
    不再盲取本机 `capture/` 的第一套候选——断言语义与原来完全一致。
    """
    defends = _capture_defends_without_affix()
    assert defends, "本机 capture/ 里没有 a == 0 的守阵，无法验证「保持原值」口径"
    capture_dir = tmp_path / "capture"
    capture_dir.mkdir()
    (capture_dir / "synthetic-merged.json").write_text(
        json.dumps({"arena": {"classic-zone1": {"field": "classic", "zone": 1,
                              "top": len(defends),
                              "defends": {item["name"]: item for item in defends}}}},
                   ensure_ascii=False), encoding="utf-8")
    prepared = sw.prepare_candidates(ctx, codes=(), mode="arena_classic", max_candidates=1,
                                     capture_dir=str(capture_dir))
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


# ---------------------------------------------------------------- R2-B2：多样性选择 + 组合覆盖

def _cand(label, mains, links=()):
    """构造候选：lineup 只要 mains/links 的 race 就能算结构指纹。"""
    return {"code": "AQ%sLEGEND" % label, "label": label, "source": "template",
            "lineup": {"mains": [{"slot": index, "race": race}
                                 for index, race in enumerate(mains)],
                       "links": [{"kind": "召唤", "owner_slot": 0, "slot": 6, "race": race}
                                 for race in links]}}


def test_diversity_select_avoids_near_duplicates_and_is_deterministic():
    """R2-B2：候选池里 5 套高度雷同 + 3 套互补时，选择器不会把 5 套雷同全选中。"""
    pool = [_cand("dup%d" % index, [7532, 7580, 7110, 6984, 7648, 7211])
            for index in range(5)]
    pool.append(_cand("alt1", [7355, 6561, 7094, 7686, 7666, 7605]))
    pool.append(_cand("alt2", [6612, 6362, 6581, 6711, 7042, 7502]))
    pool.append(_cand("alt3", [7690, 7688, 7684, 7683, 7692, 7664]))
    picked, info = sw.diversity_select(pool, 3)
    assert len(picked) == 3
    assert picked[0]["label"] == "dup0", "第 1 名必须保底入选"
    labels = [item["label"] for item in picked]
    assert len([label for label in labels if label.startswith("dup")]) == 1, labels
    assert info["pool_size"] == 8 and info["selected"] == 3
    # 主键是「带来多少新上阵本体」：第 2、3 套必然各带进新本体
    assert info["new_races_gained"] >= 10, info
    assert info["distinct_main_races"] >= 15, info
    assert info["diversity_avg_distance"] > 0.4, info
    # 确定性：同一输入重复选择给出同一顺序
    again, info2 = sw.diversity_select(pool, 3)
    assert [item["label"] for item in again] == labels
    assert info2 == info


def test_diversity_select_prefers_new_main_races_over_mere_distance():
    """主键是「新上阵本体数」：单纯坐标位置远、但本体重复的候选不会被优先。"""
    pool = [_cand("base", [1, 2, 3, 4, 5, 6]),
            _cand("same_races", [1, 2, 3, 4, 5, 6]),      # 完全同本体（会换契约，但主精灵相同）
            _cand("new_races", [1, 2, 3, 7, 8, 9])]
    pool[1]["lineup"]["links"] = [{"kind": "召唤", "owner_slot": 0, "slot": 6, "race": 99}]
    picked, _info = sw.diversity_select(pool, 2)
    assert [item["label"] for item in picked] == ["base", "new_races"], picked


def test_diversity_select_keeps_pool_when_smaller_than_limit():
    pool = [_cand("a", [1, 2, 3]), _cand("b", [4, 5, 6])]
    picked, info = sw.diversity_select(pool, 5)
    assert [item["label"] for item in picked] == ["a", "b"]
    assert info["pool_size"] == 2 and info["selected"] == 2
    empty, info3 = sw.diversity_select([], 3)
    assert empty == [] and info3["selected"] == 0


def test_structural_distance_is_symmetric_and_bounded():
    a = _cand("a", [1, 2, 3], [9])
    b = _cand("b", [1, 2, 3], [9])
    c = _cand("c", [4, 5, 6], [8])
    assert sw.structural_distance(a, b) == 0.0
    assert sw.structural_distance(a, c) == 1.0
    assert sw.structural_distance(a, c) == sw.structural_distance(c, a)
    half = _cand("d", [1, 2, 9])
    value = sw.structural_distance(a, half)
    assert 0.0 < value < 1.0


def _row(code, label, wins):
    """排行榜行：wins 是 {opponent_id: win_rate}。"""
    return {"formation_code": code, "label": label,
            "matchups": [{"opponent_id": key, "win_rate": value, "rank": 1}
                         for key, value in wins.items()]}


def test_portfolio_coverage_counts_single_best_and_oracle_union():
    """R2-B2：best_single_cov50 / oracle_cov50 / complementarity_gain 计算精确。"""
    ranking = [
        _row("A", "甲", {"o1": 1.0, "o2": 0.0, "o3": 0.0, "o4": 0.0}),
        _row("B", "乙", {"o1": 0.0, "o2": 1.0, "o3": 0.0, "o4": 0.5}),
        _row("C", "丙", {"o1": 0.0, "o2": 0.0, "o3": 0.6, "o4": 0.0}),
    ]
    info = sw.portfolio_coverage(ranking)
    assert info["opponents"] == 4 and info["candidates"] == 3
    assert info["best_single_cov50"] == 2, info          # B: o2 与 o4
    assert info["best_single_rate50"] == 0.5
    assert info["oracle_cov50"] == 4                     # 联合：o1 o2 o3 o4 全覆盖
    assert info["oracle_rate50"] == 1.0
    assert info["complementarity_gain"] == 0.5
    assert info["coverage_50_by_candidate"][0]["cov50"] == 1
    assert info["coverage_50_by_candidate"][1]["cov50"] == 2


def test_portfolio_coverage_does_not_inflate_missing_matchups():
    """某套没打到的守阵按 0 胜率计，不能凭空算进覆盖。"""
    ranking = [_row("A", "甲", {"o1": 1.0}), _row("B", "乙", {"o2": 1.0})]
    info = sw.portfolio_coverage(ranking)
    assert info["opponents"] == 2
    assert info["best_single_cov50"] == 1
    assert info["oracle_cov50"] == 2
    assert info["best_single_rate50"] == 0.5


def test_portfolio_tiers_group_by_opponent_rank():
    """分档摘要：按守阵名次段聚合，给出该档组合/单套覆盖率与最强候选。"""
    ranking = [
        {"formation_code": "A", "label": "甲",
         "matchups": [{"opponent_id": "o1", "win_rate": 1.0, "rank": 2},
                      {"opponent_id": "o2", "win_rate": 0.0, "rank": 8},
                      {"opponent_id": "o3", "win_rate": 0.0, "rank": 15},
                      {"opponent_id": "o4", "win_rate": 0.0, "rank": None}]},
        {"formation_code": "B", "label": "乙",
         "matchups": [{"opponent_id": "o1", "win_rate": 0.0, "rank": 2},
                      {"opponent_id": "o2", "win_rate": 1.0, "rank": 8},
                      {"opponent_id": "o3", "win_rate": 0.0, "rank": 15},
                      {"opponent_id": "o4", "win_rate": 0.0, "rank": None}]},
    ]
    info = sw.portfolio_coverage(ranking)
    tiers = info["opponent_tiers"]
    assert set(tiers) == {"1–5", "6–10", "11–20", "无名次"}, tiers
    assert tiers["1–5"]["opponents"] == 1 and tiers["1–5"]["oracle_cov50"] == 1
    assert tiers["1–5"]["best_single_label"] == "甲"
    assert tiers["6–10"]["best_single_label"] == "乙"
    assert tiers["11–20"]["oracle_cov50"] == 0
    assert tiers["无名次"]["oracle_rate50"] == 0.0


def test_tier_of_boundaries():
    assert sw._tier_of(1) == "1–5"
    assert sw._tier_of(5) == "1–5"
    assert sw._tier_of(6) == "6–10"
    assert sw._tier_of(20) == "11–20"
    assert sw._tier_of(21) == "21+"
    assert sw._tier_of(None) == "无名次"
    assert sw._tier_of(0) == "无名次"


def test_sweep_records_diversity_and_portfolio(ctx):
    """R2-B2：自动候选走多样性选择，并在结果里给出 portfolio / coverage_summary。"""
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="uniform",
                      max_candidates=3, max_opponents=4, seeds=1, workers=1, top_k=2)
    stats = result["candidate_stats"]
    assert stats.get("selection") == "diversity", stats
    diversity = stats.get("diversity") or []
    assert diversity and diversity[0]["pool_legal"] >= diversity[0]["selected"]
    assert 0.0 <= diversity[0]["diversity_avg_distance"] <= 1.0
    portfolio = result["portfolio"]
    assert portfolio["opponents"] >= 1
    assert portfolio["best_single_cov50"] <= portfolio["oracle_cov50"]
    summary = result["coverage_summary"]
    assert summary["complementarity_gain"] == pytest.approx(
        summary["oracle_rate50"] - summary["best_single_rate50"])
    assert result["failures"] == []
    for row in result["ranking"]:
        assert row["code_roundtrip_ok"] is True


def test_sweep_all_mode_keeps_buckets_paired_with_diversity(ctx):
    """mode=all：每个容量桶内部各自做多样性选择，6+1↔6+1、5+1↔5+1 仍然精准配对。"""
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="all", weight_mode="uniform",
                      max_candidates=4, max_opponents=6, seeds=1, workers=1, top_k=2)
    by_limit = {}
    for row in result["ranking"]:
        by_limit.setdefault(row["main_limit"], []).append(row)
        for matchup in row["matchups"]:
            opp_limit = sw._scene_capacity(matchup.get("scene"), mode=matchup.get("mode"))
            if opp_limit:
                assert opp_limit == row["main_limit"]
    assert set(by_limit) == {5, 6}, by_limit.keys()
    diversity = result["candidate_stats"]["diversity"]
    assert {item["main_limit"] for item in diversity} == {5, 6}
    assert result["failures"] == []


def test_sweep_seeds_three_aggregates_per_opponent(ctx):
    """seeds=3：每条守阵 3 颗种子，逐守阵 total=3、候选 total=守阵数 × 3。"""
    result = sw.sweep(context=ctx, capture_dir=CAPTURE, mode="ranked", weight_mode="uniform",
                      max_candidates=1, max_opponents=2, seeds=3, workers=1, top_k=1)
    row = result["ranking"][0]
    assert row["opponents_evaluated"] >= 1
    for matchup in row["matchups"]:
        assert matchup["total"] == 3, matchup
        assert matchup["wins"] + (matchup["total"] - matchup["wins"]) == 3
    assert row["total"] == 3 * row["opponents_evaluated"]
    summary = result["coverage_summary"]
    assert summary["opponents"] == row["opponents_evaluated"]
    assert 0.0 <= summary["best_single_rate50"] <= 1.0
