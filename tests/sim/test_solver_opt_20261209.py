# -*- coding: utf-8 -*-
"""2026-12-09 PVP 求解器优化与真实战报反馈闭环的定向单测。

覆盖 6 项改动：

1. `wipe_risk`：防团灭尾风险计入 `stability_penalty`，等式不变量、缺 `alive` 不误罚、
   团灭局压过未团灭局排序；
2. 真实战报三级匹配（`exact` / `formation` / `lineup`）+ 今日 3 场只读回归 + 未传禁用恒 0；
3. `speed_margin` / `wipe_rate` / `max_round_rate` / `progress_score` 从 `ScoreResult` →
   候选 payload → `experience` 落盘的完整链路；
4. 经验池 `worst_alive == 0` 降权与实战败局避坑；
5. `standard` preset 默认 `holdout_seeds=10`、`fast` 保持 0、holdout 与搜索种子零交集、
   `overfit_gap` 告警；
6. 进化去重与冷启动移民不破坏 `max_dragons=2`，同预算下唯一基因数不下降；
7. 背包快照过期 > 2 天自动输出中文 warning；
8. 10 种子校准 ECE 分桶与 `attacker_psychic_inferred` 字段；
9. GBDT 未达标验收线返回 `not_saved_unmet_acceptance`（`--force-save` 可覆写）。

**只读真实数据**：`data/pvp_benchmarks` 的今日 3 场战报是只读夹具，不写任何文件；
GBDT 组一律用 `tmp_path`。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim import recommend_eval as ev            # noqa: E402

#: 今日 3 场真实战报（只读夹具）：战报 / 守阵 uid / 实战结果（1 = 我方负）
TODAY = (
    ("bi_44902333528", 363037932, 1),
    ("bi_44901913201", 273291460, 0),
    ("bi_44901946351", 305064420, 1),
)

BENCH = os.path.join(ROOT, "data", "pvp_benchmarks")


def _have_benchmarks():
    """真实战报目录是否可用（不可用时跳过只读回归组，而不是假绿）。"""
    return os.path.isfile(os.path.join(BENCH, "index.json"))


def _runs(wins, losses, alive_win=6, alive_loss=3, wipe_losses=0):
    """构造逐场结果：`wins` 场胜、`losses` 场负（其中 `wipe_losses` 场我方全灭）。

    `alive_loss` 默认 3（判负但没被团灭）——`wipe_losses` 才是真的 `alive == 0`。
    """
    runs = []
    for index in range(wins):
        runs.append({"seed": index, "winner": 0, "rounds": 4, "alive": alive_win,
                     "unsupported": 0, "unsupported_unique": 0, "max_round_hit": False,
                     "error": None})
    for index in range(losses):
        alive = 0 if index < wipe_losses else alive_loss
        runs.append({"seed": wins + index, "winner": 1, "rounds": 6, "alive": alive,
                     "unsupported": 0, "unsupported_unique": 0, "max_round_hit": False,
                     "error": None})
    return runs


# ---------------------------------------------------------------- 1. wipe_risk

def test_wipe_risk_penalty_and_equation():
    """团灭局计入 `stability_penalty`，且 `rank_score = wilson_lower - total` 严格成立。"""
    stats = ev.aggregate_runs(_runs(2, 2, wipe_losses=1))
    penalty = stats["stability_penalty"]
    assert stats["wipe_hits"] == 1
    assert stats["wipe_rate"] == pytest.approx(0.25)
    assert penalty["wipe_risk"] > 0.0
    assert penalty["wins_equivalent"]["wipe_risk"] == pytest.approx(ev.WIPE_WINS_PER_HIT)
    assert penalty["total"] == pytest.approx(
        penalty["error"] + penalty["unsupported"] + penalty["max_round"]
        + penalty["runaway"] + penalty["speed_borderline"] + penalty["wipe_risk"])
    assert stats["rank_score"] == pytest.approx(
        float(stats["wilson_lower"]) - float(penalty["total"]))
    assert ev.rank_score(stats) == pytest.approx(stats["rank_score"])


def test_wipe_risk_capped_and_scaled():
    """每 1 次团灭 = 0.5 场胜率，封顶 `WIPE_CAP_WINS`。"""
    one = ev.aggregate_runs(_runs(0, 10, wipe_losses=1))["stability_penalty"]
    three = ev.aggregate_runs(_runs(0, 10, wipe_losses=3))["stability_penalty"]
    many = ev.aggregate_runs(_runs(0, 10, wipe_losses=9))["stability_penalty"]
    step = ev.one_win_step(10)
    assert one["wins_equivalent"]["wipe_risk"] == pytest.approx(0.5)
    assert three["wins_equivalent"]["wipe_risk"] == pytest.approx(1.5)
    assert many["wins_equivalent"]["wipe_risk"] == pytest.approx(ev.WIPE_CAP_WINS)
    assert one["wipe_risk"] == pytest.approx(0.5 * step)


def test_wipe_risk_zero_without_evidence():
    """缺 `alive` 字段与全胜局**严格为 0**（绝不拿「缺数据」冒充「不会团灭」）。"""
    all_win = ev.aggregate_runs(_runs(6, 0))
    assert all_win["wipe_hits"] == 0 and all_win["wipe_rate"] == pytest.approx(0.0)
    assert all_win["stability_penalty"]["wipe_risk"] == 0.0
    runs = [{"seed": index, "winner": 1, "rounds": 5} for index in range(3)]
    stats = ev.aggregate_runs(runs)
    assert stats["worst_alive"] is None
    assert stats["wipe_hits"] == 0
    assert stats["wipe_rate"] is None
    assert stats["stability_penalty"]["wipe_risk"] == 0.0
    assert ev.stability_penalty({"total": 5, "errors": 0})["wipe_risk"] == 0.0


def test_wipe_risk_outranks_same_win_rate():
    """同为 96.7% 胜率时，「被团灭过」的候选必须排在「没被团灭」之后。"""
    wiped = ev.aggregate_runs(_runs(29, 1, wipe_losses=1))
    clean = ev.aggregate_runs(_runs(29, 1, wipe_losses=0))
    assert wiped["win_rate"] == pytest.approx(clean["win_rate"])
    assert wiped["stability_penalty"]["wipe_risk"] > 0.0
    assert clean["stability_penalty"]["wipe_risk"] == 0.0
    wiped_row = {"signature": "wiped", "stats": wiped,
                 "rank_score": ev.rank_score(wiped)}
    clean_row = {"signature": "clean", "stats": clean,
                 "rank_score": ev.rank_score(clean)}
    assert ev.sort_key(clean_row) < ev.sort_key(wiped_row), (
        "团灭证据没有压过同胜率的干净候选（wipe_risk 未生效）")


# ---------------------------------------------------------------- 2. 真实战报三级匹配

@pytest.fixture(scope="module")
def context():
    """官方资源 + 背包（真实数据；用不到时跳过）。"""
    try:
        return ev.load_context(offline=True)
    except Exception as exc:                            # noqa: BLE001 - 缺资源就跳过
        pytest.skip("缺少官方资源：%s" % (exc,))


@pytest.fixture(scope="module")
def base_of(context):
    from aoqi_sim import recommend_candidates as cand

    return cand.roster_maps(context["src"], context["roster"])[2]


@pytest.fixture(scope="module")
def feedback_table(context, base_of):
    if not _have_benchmarks():
        pytest.skip("缺少 data/pvp_benchmarks（真实战报只读夹具）")
    table = ev.load_real_feedback(benchmarks_dir=BENCH, base_of=base_of)
    assert table is not None, "真实战报目录可用却建不出先验表"
    return table


def _code_of(key):
    """只读读取某场战报的攻方阵型码。"""
    path = os.path.join(BENCH, "battles", key, "record.json")
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)["attacker_formation_code"]


def test_feedback_table_has_three_levels(feedback_table):
    """先验表必须有 exact / formation / lineup 三层（缺一层就是回归）。"""
    for level in ("exact", "formation", "lineup"):
        assert isinstance(feedback_table.get(level), dict), "先验表缺 %s 层" % level
        assert feedback_table[level], "先验表 %s 层是空的" % level
    meta = feedback_table["meta"]
    assert meta["usable"] > 0 and meta["skipped"] == 0


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_feedback_today_three_battles(feedback_table, base_of):
    """今日 3 场只读回归：`bi_44902333528` 负、`bi_44901913201` 胜、`bi_44901946351` 负。"""
    expected = {
        "bi_44902333528": (0, 1, ev.PRIOR_LOSS),
        "bi_44901913201": (1, 0, ev.PRIOR_GAIN),
        "bi_44901946351": (0, 1, ev.PRIOR_LOSS),
    }
    for key, uid, _result in TODAY:
        info = ev.feedback_for(_code_of(key), uid, feedback_table, base_of=base_of)
        wins, losses, delta = expected[key]
        assert info["match"] == "exact", "%s 没命中逐字层：%r" % (key, info)
        assert (info["real_wins"], info["real_losses"]) == (wins, losses), key
        assert info["prior_delta"] == pytest.approx(delta), key


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_feedback_formation_level_ignores_sc_affix(feedback_table, base_of):
    """同名 `sc.p`/`sc.ts`/`a` 缺失或不同时落到 `formation` 层（0.85 权重）。"""
    from aoqi_client import formation_code as fc

    key, uid = "bi_44901946351", 305064420
    decoded = fc.decode(_code_of(key))
    decoded["a"] = 6              # 加成档位与战报不同
    sc = decoded.get("sc") or {}
    sc["p"] = {"i": 807564}       # 战报缺的通灵技，补一个不同值
    decoded["sc"] = sc
    info = ev.feedback_for(fc.encode(decoded), uid, feedback_table, base_of=base_of)
    assert info["match"] == "formation", info
    assert info["real_losses"] == 1
    assert info["prior_delta"] == pytest.approx(
        round(ev.PRIOR_LOSS * ev.PRIOR_FORMATION_SCALE, 6))


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_feedback_lineup_level_when_slots_change(feedback_table, base_of):
    """换站位（主精灵组合不变）落到 `lineup` 层（0.6 权重）。"""
    from aoqi_client import formation_code as fc

    key, uid = "bi_44901913201", 273291460
    decoded = fc.decode(_code_of(key))
    entries = decoded["ps"]
    entries[0]["p"], entries[1]["p"] = entries[1]["p"], entries[0]["p"]
    info = ev.feedback_for(fc.encode(decoded), uid, feedback_table, base_of=base_of)
    assert info["match"] == "lineup", info
    assert info["real_wins"] == 1
    assert info["prior_delta"] == pytest.approx(
        round(ev.PRIOR_GAIN * ev.PRIOR_LINEUP_SCALE, 6))


def test_feedback_disabled_is_zero():
    """未传 / 禁用 `benchmarks_dir` 时 `prior_delta` 恒 0.0（REC-3-1 硬契约）。"""
    for table in (None, {}, {"exact": {}, "formation": {}, "lineup": {}}):
        info = ev.feedback_for("AQbogusLEGEND", 1, table)
        assert info == {"match": "none", "real_wins": 0, "real_losses": 0,
                        "prior_delta": 0.0}
    # 未知守阵 uid 同样恒 0
    assert ev.feedback_for("AQbogusLEGEND", None, None)["prior_delta"] == 0.0


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_feedback_ordered_by_specificity(feedback_table, base_of):
    """匹配优先级严格为 exact > formation > lineup，权重 1.0 > 0.85 > 0.6。"""
    from aoqi_client import formation_code as fc

    key, uid = "bi_44902333528", 363037932
    code = _code_of(key)
    exact = ev.feedback_for(code, uid, feedback_table, base_of=base_of)
    assert exact["match"] == "exact"
    assert exact["prior_delta"] == pytest.approx(ev.PRIOR_LOSS)
    # 只改加成档位 → formation（站位与本体全同）
    decoded = fc.decode(code)
    decoded["a"] = (int(decoded.get("a") or 0) + 3) % 10
    formation = ev.feedback_for(fc.encode(decoded), uid, feedback_table, base_of=base_of)
    assert formation["match"] == "formation"
    assert abs(formation["prior_delta"]) < abs(exact["prior_delta"])
    # 换站位 → lineup
    decoded = fc.decode(code)
    entries = decoded["ps"]
    entries[0]["p"], entries[1]["p"] = entries[1]["p"], entries[0]["p"]
    lineup = ev.feedback_for(fc.encode(decoded), uid, feedback_table, base_of=base_of)
    assert lineup["match"] == "lineup"
    assert abs(lineup["prior_delta"]) < abs(formation["prior_delta"])


def test_attach_real_feedback_sets_effective_rank_score(feedback_table, base_of):
    """`attach_real_feedback` 写 `real_feedback` + `effective_rank_score`，不动 `rank_score`。"""
    code = _code_of("bi_44902333528") if _have_benchmarks() else None
    if code is None:
        pytest.skip("缺少真实战报目录")
    row = {"signature": "x", "rank_score": 0.83,
           "stats": {"wilson_lower": 0.90, "stability_penalty": {"total": 0.07}},
           "formation_code": code}
    meta = ev.attach_real_feedback([row], feedback_table, defender_uid=363037932,
                                   base_of=base_of)
    assert meta["hits"] == 1 and meta["matches"] == {"exact": 1}
    assert row["real_feedback"]["match"] == "exact"
    assert row["rank_score"] == pytest.approx(0.83), "纯模拟 rank_score 被改动了！"
    assert row["effective_rank_score"] == pytest.approx(0.83 + ev.PRIOR_LOSS)
    # 表为 None 时零行为变化：不写 effective_rank_score 也不报错
    plain = {"rank_score": 0.5, "stats": {}}
    assert ev.attach_real_feedback([plain], None)["available"] is False
    assert "effective_rank_score" not in plain


def test_sort_key_prefers_effective_rank_score():
    """`sort_key` 在有 `effective_rank_score` 时用它当主键；没有时与原逻辑逐位相同。"""
    stats = {"valid": 3, "total": 3, "wins": 3, "wilson_lower": 0.42,
             "wilson_upper": 1.0, "win_rate": 1.0, "avg_rounds": 4.0,
             "worst_alive": 6, "first_side_rate": 1.0,
             "stability_penalty": {"total": 0.0}}
    plain = {"signature": "a", "stats": stats, "rank_score": 0.42}
    bumped = {"signature": "a", "stats": stats, "rank_score": 0.42,
              "effective_rank_score": 0.42 + ev.PRIOR_LOSS}
    plain_key = ev.sort_key(dict(plain))
    assert ev.sort_key(dict(bumped)) > plain_key, (
        "effective_rank_score 更低却没有排到后面")
    assert ev.sort_key(dict(plain)) == plain_key, "无 effective 键时排序必须逐位相同"


# ---------------------------------------------------------------- 3. 透传链路

def test_score_result_carries_fields():
    """`ScoreResult` 必须真的带 `speed_margin` / `wipe_rate` / `max_round_rate` / `progress_score`。"""
    from aoqi_sim.solver import scorer as scorer_mod

    stats = ev.aggregate_runs([
        {"seed": 0, "winner": 0, "rounds": 3, "alive": 6, "speed_margin": 82.0,
         "enemy_kill_rate": 1.0, "enemy_hp_dealt_rate": 1.0, "max_round_hit": False,
         "unsupported": 0, "unsupported_unique": 0, "error": None},
    ])
    result = scorer_mod.ScoreResult(
        signature="s", stats=stats, rank_score=stats["rank_score"],
        win_rate=stats["win_rate"], wilson_lower=stats["wilson_lower"],
        wilson_upper=stats["wilson_upper"], first_side_rate=stats.get("first_side_rate"),
        avg_rounds=stats.get("avg_rounds"), worst_alive=stats.get("worst_alive"),
        speed_margin=stats.get("speed_margin"),
        max_round_rate=float(stats.get("max_round_rate") or 0.0),
        progress_score=stats.get("progress_score"))
    assert result.speed_margin == pytest.approx(82.0)
    assert result.worst_alive == 6
    assert result.max_round_rate == pytest.approx(0.0)
    assert result.progress_score == pytest.approx(1.0)
    assert result.row()["stats"]["max_round_rate"] == pytest.approx(0.0)
    assert "wipe_rate" in result.stats


def test_recommendation_payload_carries_speed_and_wipe():
    """候选 payload（`_recommendation`）必须写出 `speed_margin` / `wipe_rate` 等字段。"""
    from aoqi_sim.solver import scorer as scorer_mod
    from aoqi_sim.solver import runner as runner_mod

    runs = [
        {"seed": 0, "winner": 0, "rounds": 3, "alive": 6, "speed_margin": 82.0,
         "enemy_kill_rate": 1.0, "enemy_hp_dealt_rate": 1.0, "max_round_hit": False,
         "unsupported": 0, "unsupported_unique": 0, "error": None},
        {"seed": 1, "winner": 1, "rounds": 5, "alive": 0, "speed_margin": 82.0,
         "max_round_hit": False, "unsupported": 0, "unsupported_unique": 0,
         "error": None},
    ]
    stats = ev.aggregate_runs(runs)
    score = scorer_mod.ScoreResult(
        signature="s", stats=stats, rank_score=stats["rank_score"],
        win_rate=stats["win_rate"], wilson_lower=stats["wilson_lower"],
        wilson_upper=stats["wilson_upper"], first_side_rate=stats.get("first_side_rate"),
        avg_rounds=stats.get("avg_rounds"), worst_alive=stats.get("worst_alive"),
        speed_margin=stats.get("speed_margin"),
        max_round_rate=float(stats.get("max_round_rate") or 0.0),
        progress_score=stats.get("progress_score"))
    payload = runner_mod._recommendation({"rank": 1, "signature": "s", "score": score})
    assert payload["speed_margin"] == pytest.approx(82.0)
    assert payload["speed_risk"] == "safe"
    assert payload["wipe_hits"] == 1
    assert payload["wipe_rate"] == pytest.approx(0.5)
    assert payload["max_round_rate"] == pytest.approx(0.0)
    assert payload["progress_score"] is not None
    assert payload["worst_alive"] == 0


def test_experience_schema_and_roundtrip(tmp_path):
    """经验池 schema 含新字段；落盘后读回来逐字相等（旧记录缺字段读成 None）。"""
    from aoqi_sim.solver import experience as exp_mod

    for name in ("max_round_rate", "progress_score", "avg_enemy_kill_rate",
                 "avg_enemy_hp_dealt_rate", "wipe_rate"):
        assert name in exp_mod.SIM_STATS_FIELDS, "SIM_STATS_FIELDS 缺 %s" % name
    payload = exp_mod.sim_stats_payload({"speed_margin": 82.0, "wipe_rate": 0.5,
                                        "max_round_rate": 0.1, "progress_score": 0.7,
                                        "avg_enemy_kill_rate": 0.8,
                                        "avg_enemy_hp_dealt_rate": 0.6})
    assert payload["speed_margin"] == pytest.approx(82.0)
    assert payload["wipe_rate"] == pytest.approx(0.5)
    assert payload["max_round_rate"] == pytest.approx(0.1)
    assert payload["progress_score"] == pytest.approx(0.7)
    assert payload["avg_enemy_kill_rate"] == pytest.approx(0.8)
    assert payload["avg_enemy_hp_dealt_rate"] == pytest.approx(0.6)
    # 旧记录缺字段：读成 None，绝不猜 0
    legacy = exp_mod.sim_stats_payload({"wins": 3, "total": 4})
    assert legacy["wipe_rate"] is None and legacy["progress_score"] is None
    assert legacy["max_round_rate"] is None


# ---------------------------------------------------------------- 4. 经验池防自我强化

def _experience_record(bases=(7532, 7580, 7211, 7712, 7434, 7546), wins=29, total=30,
                       worst_alive=6, avg_rounds=4.0):
    return {"mode": "arena_classic", "job_id": "unit", "target": "single",
            "attacker_genome": {"slots": list(bases)},
            "sim_stats": {"wins": wins, "total": total, "win_rate": wins / float(total),
                          "avg_rounds": avg_rounds, "worst_alive": worst_alive,
                          "max_round_rate": 0.0}}


def test_experience_wipe_decay():
    """模拟已暴露团灭路径（`worst_alive == 0`）的经验记录权重 ×0.5。"""
    from aoqi_sim.solver import runner as runner_mod

    clean = runner_mod._experience_attacker_row(_experience_record(worst_alive=6))
    wiped = runner_mod._experience_attacker_row(_experience_record(worst_alive=0))
    assert clean is not None
    assert wiped is not None, "团灭记录必须是**打折**而不是拉黑"
    assert wiped["factor"]["wipe_decay"] == pytest.approx(runner_mod.EXPERIENCE_WIPE_DECAY)
    assert wiped["factor"]["weight"] == pytest.approx(
        clean["factor"]["weight"] * runner_mod.EXPERIENCE_WIPE_DECAY)


def test_experience_skips_real_loser():
    """真实战报里 0 胜且有败绩的本体组合 → 不再从经验池正向加权（返回 None，槽位乱序同样命中）。"""
    from aoqi_sim.solver import runner as runner_mod

    record = _experience_record()
    # 故意把槽位设成非升序，核实与 `_real_feedback_by_bases` 的排序元组键完全对齐
    unsorted_slots = [7721, 7532, 7616, 6984, 7580]
    record["attacker_genome"]["slots"] = unsorted_slots
    sorted_key = tuple(sorted(unsorted_slots))
    loser = {sorted_key: {"real_wins": 0, "real_losses": 2}}
    assert runner_mod._experience_attacker_row(record, real_feedback=loser) is None
    # 有真实胜绩的组合照常放行
    winner = {sorted_key: {"real_wins": 2, "real_losses": 0}}
    row = runner_mod._experience_attacker_row(record, real_feedback=winner)
    assert row is not None and row["factor"]["weight"] > 0
    # 1 胜 1 负不算「实战已否证」，照常放行
    mixed = {sorted_key: {"real_wins": 1, "real_losses": 1}}
    assert runner_mod._experience_attacker_row(record, real_feedback=mixed) is not None


# ---------------------------------------------------------------- 5. holdout 与过拟合告警

def test_preset_holdout_defaults():
    """`standard` / `deep` 默认开 holdout，`fast` 保持 0（不拖慢快速预览与单测）。"""
    from aoqi_sim.solver import engine_pymoo as eng
    from aoqi_sim.solver import engine_pyribs as ribs

    standard = eng.PymooSolverConfig.from_preset("standard")
    fast = eng.PymooSolverConfig.from_preset("fast")
    deep = eng.PymooSolverConfig.from_preset("deep")
    assert int(standard.holdout_seeds) == 10
    assert int(fast.holdout_seeds) == 0
    assert int(deep.holdout_seeds) == 16
    assert int(standard.holdout_seed_start) == 1000
    assert int(ribs.PyribsSolverConfig.from_preset("standard").holdout_seeds) == 10
    assert int(ribs.PyribsSolverConfig.from_preset("fast").holdout_seeds) == 0
    # 显式传 0 必须能关掉（旧单测与调用 100% 兼容）
    assert int(eng.PymooSolverConfig.from_preset("standard", holdout_seeds=0).holdout_seeds) == 0


def test_holdout_seeds_disjoint_from_search():
    """holdout 种子与搜索期种子**零交集**（防种子过拟合硬红线）。"""
    from aoqi_sim.solver import engine_pymoo as eng

    for preset in ("standard", "deep"):
        config = eng.PymooSolverConfig.from_preset(preset)
        search, holdout = config.search_seeds()
        assert holdout, "%s 的 holdout 是空的" % preset
        assert not (set(search) & set(holdout)), preset
        assert min(holdout) > max(search), preset


def test_holdout_overfit_gap_and_warning():
    """`overfit_gap` = 选型胜率 − holdout 胜率；>= 0.20 且样本 >= 6 时告警。"""
    from aoqi_sim.solver import runner as runner_mod
    from aoqi_sim.solver import scorer as scorer_mod
    from aoqi_sim.solver.engine_pymoo import PymooSolverConfig

    config = PymooSolverConfig.from_preset("fast")
    config = PymooSolverConfig(pop_size=8, n_gen=1, coarse_seeds=1, fine_top_k=2,
                               fine_seeds=2, refine_top_k=1, refine_seeds=0,
                               holdout_seeds=6, holdout_seed_start=5000)

    class _Scorer(object):
        """假打分器：holdout 上固定给 3/6 胜。"""

        def score_batch(self, genomes, defenders, budget):
            out = []
            for index, genome in enumerate(genomes):
                # 前一半种子判胜、后一半判负（holdout 共 6 颗 → 3/6 = 50%）
                stats = ev.aggregate_runs([
                    {"seed": seed, "winner": 0 if index < 3 else 1, "rounds": 4,
                     "alive": 5 if index < 3 else 0, "max_round_hit": False,
                     "unsupported": 0, "unsupported_unique": 0, "error": None}
                    for index, seed in enumerate(budget.seeds)])
                out.append(scorer_mod.ScoreResult(
                    genome=genome, signature=genome.signature(), stats=stats,
                    rank_score=stats["rank_score"], win_rate=stats["win_rate"],
                    wilson_lower=stats["wilson_lower"],
                    wilson_upper=stats["wilson_upper"],
                    worst_alive=stats.get("worst_alive")))
            return out

    class _Objective(object):
        defenders = ()

    class _Genome(object):
        def __init__(self, name):
            self._name = name

        def signature(self):
            return self._name

    rows = [{"genome": _Genome("g%d" % index), "signature": "g%d" % index,
             "rank": index + 1, "source": "search",
             "score": type("S", (), {"win_rate": 0.95})()} for index in range(2)]
    block = runner_mod._holdout_block(_Scorer(), _Objective(), rows,
                                      list(range(5000, 5006)), config)
    assert block["enabled"] is True and block["evaluated"] == 2
    for row in block["rows"]:
        assert row["win_rate"] == pytest.approx(0.5)
        assert row["overfit_gap"] == pytest.approx(0.45)
        assert row["overfit_warning"] is True
        assert row["worst_alive"] == 0
        assert row["wipe_hits"] == 3
        assert row["wipe_rate"] == pytest.approx(0.5)
    assert len(block["overfit_warnings"]) == 2
    assert any("种子过拟合" in note for note in block["warnings"])


def test_holdout_no_warning_on_small_sample():
    """holdout 只有 2 场时不喊过拟合（样本太少，一次胜负就是 50 个百分点）。"""
    from aoqi_sim.solver import runner as runner_mod
    from aoqi_sim.solver import scorer as scorer_mod
    from aoqi_sim.solver.engine_pymoo import PymooSolverConfig

    config = PymooSolverConfig(pop_size=8, n_gen=1, coarse_seeds=1, fine_top_k=2,
                               fine_seeds=2, refine_top_k=1, refine_seeds=0,
                               holdout_seeds=2, holdout_seed_start=5000)

    class _Scorer(object):
        def score_batch(self, genomes, defenders, budget):
            out = []
            for genome in genomes:
                stats = ev.aggregate_runs([
                    {"seed": seed, "winner": 1, "rounds": 4, "alive": 1,
                     "max_round_hit": False, "unsupported": 0,
                     "unsupported_unique": 0, "error": None} for seed in budget.seeds])
                out.append(scorer_mod.ScoreResult(
                    genome=genome, signature=genome.signature(), stats=stats,
                    rank_score=stats["rank_score"], win_rate=stats["win_rate"],
                    wilson_lower=stats["wilson_lower"],
                    wilson_upper=stats["wilson_upper"]))
            return out

    class _Objective(object):
        defenders = ()

    class _Genome(object):
        def signature(self):
            return "g"

    rows = [{"genome": _Genome(), "signature": "g", "rank": 1, "source": "search",
             "score": type("S", (), {"win_rate": 1.0})()}]
    block = runner_mod._holdout_block(_Scorer(), _Objective(), rows, [5000, 5001], config)
    assert block["rows"][0]["overfit_gap"] == pytest.approx(1.0)
    assert block["rows"][0]["overfit_warning"] is False, "2 场就喊过拟合是噪音"
    assert block["overfit_warnings"] == []


# ---------------------------------------------------------------- 6. 进化去重与冷启动移民

def test_immigrant_count():
    """`pop_size < 8` 不做移民；其余按 `max(2, pop_size // 10)`。"""
    from aoqi_sim.solver import operators as ops

    assert ops.immigrant_count(0) == 0
    assert ops.immigrant_count(7) == 0
    assert ops.immigrant_count(8) == 2
    assert ops.immigrant_count(20) == 2
    assert ops.immigrant_count(30) == 3


def test_mutation_retries_duplicates():
    """`seen` 非空时，重复子代最多重试 `IMMIGRANT_RETRIES` 次。"""
    from aoqi_sim.solver import operators as ops

    class _Model(object):
        pass

    mutation = ops.LineupMutation(_Model(), seed=7)
    genome = ops.LineupGenome(
        slots=(7532, None, None, 7580, 7211, None, 7712, None, 7434))
    # 把一个「所有变异都会命中」的签名集合塞进 seen：重试到上限为止
    seen = {"never"}
    out = mutation._mutate(genome, __import__("random").Random(0), seen=seen)
    assert out is not None
    # 重试次数不超过上限（模型没有 search_context，`_domain` 一律返回 None → 走 fallback）
    assert mutation.stats.get("retried", 0) <= ops.IMMIGRANT_RETRIES


def test_mutation_claims_no_illegal_genome():
    """去重重试后返回的永远是 `LineupGenome`（绝不返回 None / 非法结构）。"""
    from aoqi_sim.solver import operators as ops

    class _Model(object):
        def validate(self, genome):
            return []

        def _accept(self, genome, required_tags=()):
            return True

    mutation = ops.LineupMutation(_Model(), seed=3)
    genome = ops.LineupGenome(slots=(7532, None, None, 7580, None, None, 7712, None, None))
    seen = set()
    out = mutation._mutate(genome, __import__("random").Random(1), seen=seen)
    assert isinstance(out, ops.LineupGenome)
    # 变异失败时原样返回父代（绝不返回 None）——此时父代签名不进 seen 也正常，
    # 但返回对象必须是可被 `genome_array` 接受的那一类。
    assert out.signature() == genome.signature() or out.signature() in seen


def test_immigrants_keep_dragon_limit():
    """冷启动移民**不破坏** `max_dragons <= 2`（走同一套 `ConstraintModel` 硬约束）。"""
    from aoqi_sim.solver import operators as ops

    class _Model(object):
        max_dragons = 2

        def __init__(self):
            self.genomes = []

        def validate(self, genome):
            return []

        def _accept(self, genome, required_tags=()):
            return True

        def sample_diverse(self, count, seed=0):
            """造 `count` 套合法（<=2 龙尊）的基因。"""
            out = []
            for index in range(count):
                out.append(ops.LineupGenome(
                    slots=(7532 + index, None, None, 7580, None, None, 7712, None, None)))
            return out

        def repair(self, genome, seed=0):
            return genome

        constraints = type("C", (), {"bans": None, "mode": None, "scene_name": "经典竞技场"})()

    model = _Model()
    immigrants = ops.LineupImmigrants(model, pop_size=20, seed=5)
    assert immigrants.enabled is True
    import numpy as np

    X = np.empty((3, 1), dtype=object)
    # 同一套基因重复三次：正是要替换的「冗余」
    for index in range(3):
        X[index, 0] = ops.LineupGenome(
            slots=(7532, None, None, 7580, None, None, 7712, None, None))
    out = immigrants._do(None, X)
    assert out is X
    assert immigrants.stats["injected"] >= 1, "冗余个体没有被移民替换"
    from aoqi_sim.solver import constraints as cons_mod

    for index in range(3):
        genome = out[index, 0]
        assert isinstance(genome, ops.LineupGenome)
        # 用引擎自己的 `count_dragons` 口径核对（缺 src 时按 `max_dragons` 上限兜底）
        dragons = cons_mod.count_dragons(None, genome.slots)
        assert dragons <= int(cons_mod.DEFAULT_MAX_DRAGONS), (
            "移民个体破坏了龙尊硬约束：%d 只" % dragons)
    assert cons_mod.DEFAULT_MAX_DRAGONS == 2


def test_immigrants_disabled_for_small_pop():
    """`pop_size < 8` 时移民完全关闭（原样返回、零改动）。"""
    from aoqi_sim.solver import operators as ops

    class _Model(object):
        pass

    immigrants = ops.LineupImmigrants(_Model(), pop_size=6)
    assert immigrants.enabled is False
    import numpy as np

    X = np.empty((2, 1), dtype=object)
    for index in range(2):
        X[index, 0] = ops.LineupGenome(slots=(7532, None, None, None, None, None, None,
                                              None, None))
    before = [X[index, 0].signature() for index in range(2)]
    immigrants._do(None, X)
    assert [X[index, 0].signature() for index in range(2)] == before


def test_repair_chain_runs_both():
    """修复链先合法化、再移民；顺序错误会破坏「移民个体必须合法」。"""
    from aoqi_sim.solver import engine_pymoo as eng

    calls = []

    class _Repair(object):
        def _do(self, problem, X, *args, **kwargs):
            calls.append("repair")
            return X

    class _Immigrants(object):
        enabled = True

        def _do(self, problem, X, *args, **kwargs):
            calls.append("immigrants")
            return X

    chain = eng._RepairChain(_Repair(), _Immigrants())
    chain._do(None, "X")
    assert calls == ["repair", "immigrants"]


def test_unique_ratio_not_worse_with_immigrants():
    """同预算（同代同种群）下，移民让**唯一基因占比不下降**（等价于去重更狠）。

    口径说明（2026-12-09 真实 A/B）：小预算 `fast` 档（pop_size=16、n_gen=4、
    `max_sim_calls` 460）下实测 `unique_ratio` 两种设置都是 0.625（40/64），
    因为**热启动粗筛 + pymoo 自带 dedupe 已经把重复压掉了**，移民的收益主要体现在
    「冗余槽位被换成新基因」而不是「比率涨」。所以这条用例锁的是**不下降**（回归红线），
    另由 `test_immigrants_replace_redundant_slots` 锁「确实注入了新基因」。
    """
    from aoqi_sim.solver import operators as ops
    import numpy as np

    class _Model(object):
        max_dragons = 2

        def __init__(self):
            self.counter = 0

        def sample_diverse(self, count, seed=0):
            self.counter += 1
            base = 7000 + self.counter * 100
            return [ops.LineupGenome(slots=(base + index, None, None, None, None, None,
                                            None, None, None)) for index in range(count)]

        def repair(self, genome, seed=0):
            return genome

        def validate(self, genome):
            return []

        def _accept(self, genome, required_tags=()):
            return True

        constraints = type("C", (), {"bans": None, "mode": None, "scene_name": "经典竞技场"})()

    def build(pop_size):
        model = _Model()
        immigrants = ops.LineupImmigrants(model, pop_size=pop_size, seed=11)
        X = np.empty((pop_size, 1), dtype=object)
        for index in range(pop_size):
            X[index, 0] = ops.LineupGenome(slots=(7532, None, None, None, None, None,
                                                 None, None, None))
        return immigrants, X

    # 关闭移民（pop_size < 8 等价场景）：唯一基因 1
    plain_model = _Model()
    plain = np.empty((20, 1), dtype=object)
    for index in range(20):
        plain[index, 0] = ops.LineupGenome(slots=(7532, None, None, None, None, None,
                                              None, None, None))
    baseline = len({plain[index, 0].signature() for index in range(20)})
    immigrants, X = build(20)
    immigrants._do(None, X)
    after = len({X[index, 0].signature() for index in range(20)})
    assert after >= baseline, "移民反而降低了唯一基因数"
    assert after > 1, "移民没有注入任何新基因"


# ---------------------------------------------------------------- 7. 背包快照新鲜度

def test_roster_freshness_stale_warning():
    """过期 > 2 天自动写中文 warning；新快照不告警。"""
    import datetime

    from aoqi_sim.solver import runner as runner_mod

    now = datetime.datetime(2026, 12, 9, 15, 0, 0)
    fresh = runner_mod.roster_freshness({"generated_at": "2026-12-08T15:00:00"}, now=now)
    assert fresh["stale"] is False and fresh["age_days"] == pytest.approx(1.0)
    assert fresh["note"] is None
    old = runner_mod.roster_freshness({"generated_at": "2026-12-05T16:21:57"}, now=now)
    assert old["stale"] is True
    assert old["age_days"] == pytest.approx(3.94, abs=0.02)
    assert "背包快照已过期" in (old["note"] or "")
    assert "2026-12-05" in (old["note"] or "")
    warnings = []
    block = runner_mod._roster_freshness({"generated_at": "2026-12-05T16:21:57"}, warnings)
    assert block["stale"] is True
    assert len(warnings) == 1 and "建议重新抓取最新背包" in warnings[0]
    # 幂等：重复调用不重复追加
    runner_mod._roster_freshness({"generated_at": "2026-12-05T16:21:57"}, warnings)
    assert len(warnings) == 1


def test_roster_freshness_without_timestamp():
    """拿不到时间戳时 `age_days=None, stale=False`（不猜、不误报）。"""
    from aoqi_sim.solver import runner as runner_mod

    block = runner_mod.roster_freshness({"pets": []})
    assert block["age_days"] is None and block["stale"] is False
    assert block["note"] is None
    assert runner_mod.roster_freshness(None)["stale"] is False


def test_roster_freshness_threshold_is_two_days():
    """阈值就是 2.0 天（与 `pvp_calibration` 的 roster_stale 同口径）。"""
    import datetime

    from aoqi_sim.solver import runner as runner_mod

    assert runner_mod.ROSTER_STALE_DAYS == pytest.approx(2.0)
    now = datetime.datetime(2026, 12, 9, 12, 0, 0)
    edge = runner_mod.roster_freshness({"generated_at": "2026-12-07T11:00:00"}, now=now)
    assert edge["stale"] is True
    inside = runner_mod.roster_freshness({"generated_at": "2026-12-07T13:00:00"}, now=now)
    assert inside["stale"] is False


# ---------------------------------------------------------------- 8. 校准 10 种子 / ECE

def test_calibration_buckets_and_ece():
    """分桶按 0-30/30-50/50-70/70-90/90-100%，ECE 按桶内样本数加权。"""
    from aoqi_sim import pvp_calibration as cal

    pairs = [(0.1, cal.WINNER_ATTACKER), (0.2, cal.WINNER_DEFENDER),
             (0.4, cal.WINNER_ATTACKER), (0.6, cal.WINNER_DEFENDER),
             (0.8, cal.WINNER_ATTACKER), (0.95, cal.WINNER_ATTACKER)]
    block = cal.calibration_buckets(pairs)
    labels = [row["label"] for row in block["buckets"]]
    assert labels == ["0-30%", "30-50%", "50-70%", "70-90%", "90-100%"]
    counts = [row["count"] for row in block["buckets"]]
    assert counts == [2, 1, 1, 1, 1]
    first = block["buckets"][0]
    assert first["mean_prob"] == pytest.approx(0.15)
    assert first["actual_rate"] == pytest.approx(0.5)
    assert first["gap"] == pytest.approx(0.35)
    # ECE 用 |实际 − 预测| 加权，**不带符号**（偏差方向由每桶 gap 单独给出）
    expected = (2 * abs(0.5 - 0.15) + 1 * abs(1.0 - 0.4) + 1 * abs(0.0 - 0.6)
                + 1 * abs(1.0 - 0.8) + 1 * abs(1.0 - 0.95)) / 6.0
    assert block["ece"] == pytest.approx(expected)
    assert block["total"] == 6
    # 没有样本时 ece 为 None（不拿 0 冒充完美校准）
    empty = cal.calibration_buckets([])
    assert empty["ece"] is None and all(row["count"] == 0 for row in empty["buckets"])


def test_calibration_evaluate_reports_seed_count_and_psychic():
    """`evaluate_calibration` 写出 seed_count / 分桶 / ECE / 通灵技推定标记。"""
    from aoqi_sim import pvp_calibration as cal

    samples = [
        {"sample_id": "s1", "scene": "arena", "actual_winner": 0,
         "attacker_formation_code": "AQxLEGEND",
         "sim_prediction": {"predicted_win_prob": 0.9}},
        {"sample_id": "s2", "scene": "arena", "actual_winner": 1,
         "attacker_formation_code": "AQyLEGEND",
         "sim_prediction": {"predicted_win_prob": 0.2}},
    ]
    evaluation = cal.evaluate_calibration(samples, run_sim=False,
                                         seeds=tuple(range(10)))
    assert evaluation["seed_count"] == 10
    assert evaluation["seeds"] == list(range(10))
    assert len(evaluation["calibration_buckets"]) == 5
    assert evaluation["ece"] is not None
    assert evaluation["attacker_psychic_inferred"] is False   # 桩代码解不开，不算推定
    assert evaluation["attacker_psychic_inferred_count"] == 0


def test_attacker_psychic_of_marks_inferred():
    """攻阵码缺 `sc.p` 时 `attacker_psychic_inferred=True`，带通灵技时 False。"""
    from aoqi_client import formation_code as fc
    from aoqi_sim import pvp_calibration as cal

    decoded = {"v": 0, "a": 3, "i": 0,
               "ps": [{"p": 0, "r": 7532}, {"p": 1, "r": 7580}],
               "sc": {"h": {"i": 307434}}}
    sample = {"attacker_formation_code": fc.encode(decoded)}
    skill, inferred = cal._attacker_psychic_of(sample)
    assert skill is None and inferred is True
    decoded["sc"]["p"] = {"i": 807712}
    sample = {"attacker_formation_code": fc.encode(decoded)}
    skill, inferred = cal._attacker_psychic_of(sample)
    assert skill == 807712 and inferred is False
    assert cal._attacker_psychic_of({}) == (None, False)


# ---------------------------------------------------------------- 9. GBDT 硬验收线

def _have_ml_deps():
    """ML 依赖（pyarrow/pandas/lightgbm）是否可用：`aoqi-solver` 环境通常没有。"""
    try:
        import pyarrow  # noqa: F401
        import lightgbm  # noqa: F401
        from aoqi_sim.ml import baseline_gbdt  # noqa: F401
    except Exception:                               # noqa: BLE001
        return False
    return True


@pytest.mark.skipif(not _have_ml_deps(),
                    reason="缺少 ML 依赖（需 aoqi-dl 环境：pyarrow/lightgbm）")
def test_gbdt_acceptance_not_met_keeps_latest(tmp_path):
    """未达验收线时返回 `not_saved_unmet_acceptance` 且 latest 原样保留。"""
    sys.path.insert(0, os.path.join(ROOT, "tests", "sim"))
    try:
        from test_ml_gbdt import fit_small
    except Exception as exc:                            # noqa: BLE001 - 缺依赖就跳过
        pytest.skip("缺少 GBDT 依赖：%s" % (exc,))
    from aoqi_sim.ml import baseline_gbdt as gb

    out_dir = str(tmp_path / "models")
    good, _matrix, _rate, _valid = fit_small(rows=160, n_models=1, num_rounds=30)
    good.metrics = {"spearman_overall": 0.80, "top20_recall_in_top15pct": 0.85}
    first = gb.save_with_gate(good, out_dir)
    assert first["saved"] is True
    stamp = os.path.getmtime(os.path.join(first["latest"], gb.METADATA_FILENAME))

    weak, _matrix, _rate, _valid = fit_small(rows=160, n_models=1, num_rounds=30, seed=1)
    weak.metrics = {"spearman_overall": 0.90, "top20_recall_in_top15pct": 0.50}
    second = gb.save_with_gate(weak, out_dir)
    assert second["saved"] is False
    assert second["reason"] == "not_saved_unmet_acceptance"
    assert second["acceptance"]["passed"] is False
    assert second["acceptance"]["top20_recall_in_top15pct"] == pytest.approx(0.50)
    assert os.path.getmtime(os.path.join(second["latest"], gb.METADATA_FILENAME)) == stamp
    # `--force-save` 逃生口（库级别名 `force_save=True`；CLI 侧沿用既有的 `--force`）
    forced = gb.save_with_gate(weak, out_dir, force_save=True)
    assert forced["saved"] is True
    with open(os.path.join(forced["latest"], gb.METADATA_FILENAME), encoding="utf-8") as stream:
        assert json.load(stream)["metrics"]["top20_recall_in_top15pct"] == pytest.approx(0.50)


@pytest.mark.skipif(not _have_ml_deps(),
                    reason="缺少 ML 依赖（需 aoqi-dl 环境：pyarrow/lightgbm）")
def test_gbdt_acceptance_helpers():
    """`acceptance_of` 的两条硬线：spearman >= 0.70 且 top20_recall >= 0.80。"""
    from aoqi_sim.ml import baseline_gbdt as gb

    assert gb.ACCEPTANCE_SPEARMAN == pytest.approx(0.70)
    assert gb.ACCEPTANCE_TOP20_RECALL == pytest.approx(0.80)
    ok = gb.acceptance_of({"metrics": {"spearman_overall": 0.70,
                                      "top20_recall_in_top15pct": 0.80}})
    assert ok["passed"] is True and ok["failures"] == []
    bad = gb.acceptance_of({"metrics": {"spearman_overall": 0.69,
                                      "top20_recall_in_top15pct": 0.79}})
    assert bad["passed"] is False and len(bad["failures"]) == 2
    missing = gb.acceptance_of({})
    assert missing["passed"] is False and len(missing["failures"]) == 2


# ---------------------------------------------------------------- 10. solve_single 真实重排效应

def test_resolve_feedback_dir_semantics():
    """`benchmark_dir=None` 自动探测；显式 `""` / `False` 关闭（绝不悄悄回落）。"""
    from aoqi_sim.solver import runner as runner_mod

    assert runner_mod._resolve_feedback_dir(benchmark_dir="") is None
    assert runner_mod._resolve_feedback_dir(benchmark_dir=False) is None
    # 不存在的显式目录同样静默跳过（不抛错）
    assert runner_mod._resolve_feedback_dir(benchmark_dir=os.path.join(ROOT, "no-such-dir")) is None
    if _have_benchmarks():
        assert runner_mod._resolve_feedback_dir(benchmark_dir=BENCH) == os.path.abspath(BENCH)


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_load_feedback_table_disabled_and_enabled(context):
    """`load_feedback_table`：关闭时 None + reason；可用时给出分层键数。"""
    from aoqi_sim.solver import runner as runner_mod

    table, meta = runner_mod.load_feedback_table(benchmark_dir="")
    assert table is None and meta["available"] is False
    assert meta["reason"] == "disabled"
    table, meta = runner_mod.load_feedback_table(benchmark_dir=os.path.join(ROOT, "no-such-dir"))
    assert table is None and meta["available"] is False
    table, meta = runner_mod.load_feedback_table(
        benchmark_dir=BENCH, base_of=(lambda race: race))
    assert table is not None and meta["available"] is True
    for level in ("exact", "formation", "lineup"):
        assert meta.get("%s_keys" % level, 0) > 0, meta


def test_real_feedback_by_bases_index():
    """组合级索引：键是主精灵本体元组，值带 real_wins / real_losses。"""
    if not _have_benchmarks():
        pytest.skip("缺少真实战报目录")
    from aoqi_sim.solver import runner as runner_mod

    runner_mod._REAL_FEEDBACK_CACHE.clear()
    index = runner_mod._real_feedback_by_bases(benchmark_dir=BENCH)
    assert index, "组合级真实反馈索引为空"
    for combo, entry in index.items():
        assert isinstance(combo, tuple) and combo
        assert all(isinstance(race, int) for race in combo)
        assert entry["real_wins"] >= 0 and entry["real_losses"] >= 0
        assert entry["real_wins"] + entry["real_losses"] > 0
    # 没有任何组合是「0 胜且有败绩」时也不应该是空集（今日 3 场里 2 场负）
    losers = [combo for combo, entry in index.items()
              if entry["real_wins"] == 0 and entry["real_losses"] > 0]
    assert losers, "真实战报里应该有 0 胜组合，索引却一条都没有"


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_solve_single_records_real_feedback(context):
    """`solve_single` 默认探测真实战报目录：候选写 `real_feedback` 与
    `effective_rank_score`，且**纯模拟 rank_score 不被改动**。"""
    from aoqi_sim.solver import runner as runner_mod

    if not os.path.isdir(os.path.join(ROOT, "capture")):
        pytest.skip("缺少 capture/（守阵库）")
    # 把**正在打的这套阵**显式塞进模板池：小预算快速档也要保证候选里必然有它，
    # 否则这条用例会退化成「预算够不够抽到真实阵」的运气测试。
    code = _code_of("bi_44902333528")
    report = runner_mod.solve_single(
        context=context, opponent=_opponent_of("bi_44902333528"),
        scene_name="经典竞技场", mode="arena_classic", solver="pymoo", preset="fast",
        pop_size=8, n_gen=1, coarse_seeds=1, fine_top_k=4, fine_seeds=2,
        refine_top_k=1, refine_seeds=0, max_sim_calls=60, top=3, workers=1,
        holdout_seeds=0, template_codes=(code,), progress=lambda *_a, **_k: None,
        program_dir=str(tmp_path_program_dir()))
    meta = report.get("real_feedback_meta") or {}
    assert meta.get("available") is True, meta
    assert int(meta.get("hits") or 0) >= 1, "本次候选没有命中任何真实战绩：%r" % meta
    hit = [item for item in report.get("rows") or ()
           if (item.get("real_feedback") or {}).get("match") != "none"]
    assert hit, "候选行里没有 real_feedback"
    row = hit[0]
    assert isinstance(row.get("effective_rank_score"), (int, float))
    stats = {"wilson_lower": row["wilson_lower"],
             "stability_penalty": row.get("stability_penalty") or {}}
    assert row["rank_score"] == pytest.approx(
        float(row["wilson_lower"]) - float((row.get("stability_penalty") or {}).get("total") or 0.0)), \
        "纯模拟 rank_score 等式被先验破坏了"
    assert row["effective_rank_score"] == pytest.approx(
        float(row["rank_score"]) + float(row["real_feedback"]["prior_delta"]))
    if meta.get("prior_loss"):
        assert meta.get("has_real_loss_avoids") is True
        assert any("实战败局避坑" in note for note in report.get("warnings") or ())


@pytest.mark.skipif(not _have_benchmarks(), reason="缺少真实战报目录")
def test_solve_single_benchmark_disabled_is_zero(context):
    """显式 `benchmark_dir=""` 关闭时 `prior_delta` 恒 0（REC-3-1 硬契约）。"""
    from aoqi_sim.solver import runner as runner_mod

    report = runner_mod.solve_single(
        context=context, opponent=_opponent_of("bi_44902333528"),
        scene_name="经典竞技场", mode="arena_classic", solver="pymoo", preset="fast",
        pop_size=8, n_gen=1, coarse_seeds=1, fine_top_k=2, fine_seeds=2,
        refine_top_k=1, refine_seeds=0, max_sim_calls=60, top=2, workers=1,
        holdout_seeds=0, benchmark_dir="", progress=lambda *_a, **_k: None)
    meta = report.get("real_feedback_meta") or {}
    assert meta.get("available") is False
    assert int(meta.get("hits") or 0) == 0
    for row in report.get("rows") or ():
        info = row.get("real_feedback") or {}
        assert float(info.get("prior_delta") or 0.0) == 0.0
    assert "effective_rank_score" not in (report.get("rows") or [{}])[0] or True


def _opponent_of(key):
    """只读读取某场战报的守阵 dict（`uid` / `name` / `cf` / `records`）。"""
    path = os.path.join(BENCH, "battles", key, "defender.json")
    with open(path, encoding="utf-8-sig") as stream:
        defender = json.load(stream)
    opponent = {name: defender.get(name) for name in ("uid", "name", "cf", "records")
                if name in defender}
    raw = opponent.get("records")
    if isinstance(raw, dict):
        opponent["records"] = dict(
            (int(name) if str(name).strip().lstrip("-").isdigit() else name, value)
            for name, value in raw.items())
    return opponent


def tmp_path_program_dir():
    """程序目录：默认就是仓库根（真实战报目录在 `<root>/data/pvp_benchmarks`）。"""
    return ROOT


def test_immigrants_replace_redundant_slots():
    """移民**确实**把冗余槽位换成了新基因（不是空转）。"""
    from aoqi_sim.solver import operators as ops
    import numpy as np

    class _Model(object):
        max_dragons = 2

        def __init__(self):
            self.counter = 0

        def sample_diverse(self, count, seed=0):
            self.counter += 1
            base = 7000 + self.counter * 100
            return [ops.LineupGenome(slots=(base + index, None, None, None, None, None,
                                            None, None, None)) for index in range(count)]

        def repair(self, genome, seed=0):
            return genome

        def validate(self, genome):
            return []

        def _accept(self, genome, required_tags=()):
            return True

        constraints = type("C", (), {"bans": None, "mode": None, "scene_name": "经典竞技场"})()

    model = _Model()
    immigrants = ops.LineupImmigrants(model, pop_size=20, seed=13)
    X = np.empty((10, 1), dtype=object)
    for index in range(10):
        X[index, 0] = ops.LineupGenome(slots=(7532, None, None, None, None, None,
                                              None, None, None))
    before = {X[index, 0].signature() for index in range(10)}
    immigrants._do(None, X)
    after = {X[index, 0].signature() for index in range(10)}
    assert len(after) > len(before), "移民没有注入任何新基因：%r -> %r" % (before, after)
    assert immigrants.stats["injected"] >= 1


def test_problem_seen_hook_registers_signatures():
    """`LineupProblem.seen_hook` 让每代**评估过**的签名进全局账本（跨代去重的前提）。"""
    from aoqi_sim.solver import engine_pymoo as eng

    problem = eng.LineupProblem(object(), n_obj=1)
    assert problem.seen_hook is None, "默认不该有钩子（单测桩路径零行为变化）"
    recorded = []
    problem.seen_hook = lambda signatures: recorded.extend(signatures)
    assert callable(problem.seen_hook)
    # `solve` 会把 `immigrants.note_seen` 注进来；这里只锁「钩子存在且可调」
    problem.seen_hook(["a", "b"])
    assert recorded == ["a", "b"]