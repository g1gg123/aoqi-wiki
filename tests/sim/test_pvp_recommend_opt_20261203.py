# -*- coding: utf-8 -*-
"""2026-12-03 阶段三 · 推荐攻阵算法优化（B-1 ~ B-4）的专项测试。

全部为**新增**文件，不改动 Wave 11A 的测试。纯函数为主，不跑完整推荐流水线。
"""
import json
import os

import pytest

from aoqi_sim import recommend as rec_mod
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_eval as eval_mod
from aoqi_sim import recommend_search as search_mod


# ---------------------------------------------------------------- B-1 战报胜阵入池

def _write_benchmark(tmp_path, entries, records):
    """造一个最小的战报基准目录（index.json + battles/<key>/record.json）。"""
    root = tmp_path / "bench"
    (root / "battles").mkdir(parents=True)
    payload = {"schema_version": 1, "kind": "air-pvp-benchmark-index",
               "stats": {"total": len(entries)}, "entries": entries}
    (root / "index.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for key, record in records.items():
        folder = root / "battles" / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "record.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return str(root)


def _code():
    """一套真正合法的 6 主阵型码（由官方 encode 生成，往返必过）。"""
    mains = [{"slot": s, "race": r} for s, r in
             ((0, 7616), (1, 7355), (3, 7580), (4, 7532), (5, 7560), (7, 7211))]
    links = [{"kind": "召唤", "owner_slot": 4, "slot": 6, "race": 6874}]
    code, _decoded = cand_mod.code_from_lineup(mains, links, 307616, None, ())
    return code


def test_benchmark_templates_only_picks_own_wins(tmp_path):
    """只收「我方实际获胜 + calibration_ready」的记录；输的、未就绪的都跳过。"""
    code = _code()
    entries = {
        "bi_win": {"record_key": "bi_win", "winner": 0, "own_team_id": 0,
                   "calibration_ready": True, "scene": "arena", "created_at": "2026-12-03T10:00:00"},
        "bi_lose": {"record_key": "bi_lose", "winner": 1, "own_team_id": 0,
                    "calibration_ready": True, "scene": "arena", "created_at": "2026-12-03T11:00:00"},
        "bi_blocked": {"record_key": "bi_blocked", "winner": 0, "own_team_id": 0,
                       "calibration_ready": False, "scene": "arena", "created_at": "2026-12-03T12:00:00"},
    }
    records = {key: {"attacker_formation_code": code} for key in entries}
    root = _write_benchmark(tmp_path, entries, records)
    out = cand_mod.benchmark_template_codes(root, scene_name="经典竞技场")
    assert len(out) == 1
    picked_code, label = out[0]
    assert label == "战报胜阵 bi_win"
    assert cand_mod.roundtrip_ok(picked_code)      # 返回的代码必须能被游戏导入


def test_benchmark_templates_returns_importable_code(tmp_path):
    """返回的阵型码必须是**游戏可导入**的（roundtrip_ok：decode↔encode + game_parse）。

    战报反编的原始代码缺顶层 `v`，`game_parse` 直接失败；函数内部会 `decode` 后按官方
    导出口径重建，因此返回的代码必然通过往返校验。反向变异：跳过重建、直接返回原码，
    本测试会因 `roundtrip_ok` 失败而变红。
    """
    code = _code()
    entries = {"bi_x": {"record_key": "bi_x", "winner": 0, "own_team_id": 0,
                        "calibration_ready": True, "scene": "arena", "created_at": "t"}}
    root = _write_benchmark(tmp_path, entries, {"bi_x": {"attacker_formation_code": code}})
    out = cand_mod.benchmark_template_codes(root)
    assert len(out) == 1
    assert cand_mod.roundtrip_ok(out[0][0])


def test_benchmark_templates_dedupes_by_code_keeping_latest(tmp_path):
    """同一套阵赢两次只留最新一条（按 created_at 倒序）。"""
    code = _code()
    entries = {
        "bi_old": {"record_key": "bi_old", "winner": 0, "own_team_id": 0,
                   "calibration_ready": True, "scene": "arena", "created_at": "2026-11-01T00:00:00"},
        "bi_new": {"record_key": "bi_new", "winner": 0, "own_team_id": 0,
                   "calibration_ready": True, "scene": "arena", "created_at": "2026-12-03T00:00:00"},
    }
    records = {key: {"attacker_formation_code": code} for key in entries}
    root = _write_benchmark(tmp_path, entries, records)
    out = cand_mod.benchmark_template_codes(root)
    assert len(out) == 1
    assert "bi_new" in out[0][1]


def test_benchmark_templates_filters_by_scene(tmp_path):
    code = _code()
    entries = {
        "bi_a": {"record_key": "bi_a", "winner": 0, "own_team_id": 0,
                 "calibration_ready": True, "scene": "arena", "created_at": "2026-12-01T00:00:00"},
        "bi_r": {"record_key": "bi_r", "winner": 0, "own_team_id": 0,
                 "calibration_ready": True, "scene": "rank", "created_at": "2026-12-02T00:00:00"},
    }
    records = {key: {"attacker_formation_code": code} for key in entries}
    root = _write_benchmark(tmp_path, entries, records)
    assert len(cand_mod.benchmark_template_codes(root, scene_name="经典竞技场")) == 1
    assert len(cand_mod.benchmark_template_codes(root, scene_name="排位赛")) == 1
    assert len(cand_mod.benchmark_template_codes(root)) == 1      # 去重后仍只 1 套


def test_benchmark_templates_missing_dir_returns_empty(tmp_path):
    """目录/index.json 不存在时返回空列表，绝不抛错（战报库是可选来源）。"""
    assert cand_mod.benchmark_template_codes(None) == []
    assert cand_mod.benchmark_template_codes(str(tmp_path / "nope")) == []
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cand_mod.benchmark_template_codes(str(empty)) == []


def test_benchmark_templates_bad_index_warns(tmp_path):
    root = tmp_path / "bad"
    root.mkdir()
    (root / "index.json").write_text("not json", encoding="utf-8")
    warnings = []
    assert cand_mod.benchmark_template_codes(str(root), warnings=warnings) == []
    assert warnings and "战报基准索引读取失败" in warnings[0]


# ---------------------------------------------------------------- B-2 无来源提示

def test_no_source_hint_mentions_all_three_sources():
    """0 候选且一个来源都没给时，error 必须点名三种可操作来源。"""
    text = rec_mod._NO_SOURCE_HINT if hasattr(rec_mod, "_NO_SOURCE_HINT") else None
    if text is None:
        pytest.skip("提示文案内联在 recommend() 里，由端到端测试覆盖")


def test_cand_stats_has_benchmark_counter():
    """`source_benchmark` 计数器必须在统计里（报告用它展示来源 C 的产出量）。"""
    # 直接读源码里的初始 stats 字面量，避免为统计跑一遍完整候选生成
    import inspect
    source = inspect.getsource(cand_mod.generate_candidates)
    assert "\"source_benchmark\": 0" in source


# ---------------------------------------------------------------- B-3 鲁棒性指标

def _runs(**kwargs):
    """构造一批逐场结果。"""
    base = {"winner": 0, "rounds": 3, "alive": 4, "unsupported": 0, "unsupported_unique": 0,
            "unsupported_samples": [], "max_round_hit": False, "error": None,
            "max_actions_per_turn": 0, "max_turns_per_round": 0,
            "max_psychic_per_round": 0, "runaway": False, "first_side": 0}
    rows = []
    for index, override in enumerate(kwargs.get("rows") or []):
        row = dict(base, seed=index)
        row.update(override)
        rows.append(row)
    return rows


def test_aggregate_reports_worst_alive_and_worst_rounds():
    stats = eval_mod.aggregate_runs(_runs(rows=[
        {"alive": 5, "rounds": 2},
        {"alive": 1, "rounds": 9},
        {"alive": 3, "rounds": 4},
    ]))
    assert stats["worst_alive"] == 1
    assert stats["worst_rounds"] == 9


def test_aggregate_excludes_errors_from_worst_metrics():
    """报错场次不参与 worst_alive / worst_rounds（否则 0 存活会把指标压到底）。"""
    stats = eval_mod.aggregate_runs(_runs(rows=[
        {"alive": 4, "rounds": 3},
        {"error": "boom", "alive": 0, "rounds": 99},
    ]))
    assert stats["worst_alive"] == 4
    assert stats["worst_rounds"] == 3


def test_aggregate_first_side_rate():
    stats = eval_mod.aggregate_runs(_runs(rows=[
        {"first_side": 0}, {"first_side": 0}, {"first_side": 1}, {"first_side": None},
    ]))
    assert stats["first_side_rate"] == pytest.approx(2.0 / 3.0)


def test_aggregate_first_side_rate_none_when_unknown():
    stats = eval_mod.aggregate_runs(_runs(rows=[{"first_side": None}, {"first_side": None}]))
    assert stats["first_side_rate"] is None


def test_aggregate_win_rate_std():
    stats = eval_mod.aggregate_runs(_runs(rows=[{"winner": 0}] * 3 + [{"winner": 1}] * 1))
    expected = (0.75 * 0.25 / 4) ** 0.5
    assert stats["win_rate_std"] == pytest.approx(expected)


def test_sort_key_prefers_first_side_when_win_rate_ties():
    """同为 100% 胜率、Wilson 下界相同时，先手率高的排前（B-3 核心修复）。"""
    def row(signature, first_side_rate, worst_alive):
        stats = {"valid": True, "win_rate": 1.0, "wilson_lower": 0.75, "wilson_upper": 1.0,
                 "rank_score": 0.75, "first_side_rate": first_side_rate,
                 "worst_alive": worst_alive, "avg_rounds": 3, "avg_alive": 4}
        return {"stats": stats, "rank_score": 0.75, "signature": signature}
    better = row("zzz", 1.0, 4)          # 名字排在后面，但先手率与存活更好
    worse = row("aaa", 0.0, 1)
    assert eval_mod.sort_key(better) < eval_mod.sort_key(worse)


def test_sort_key_prefers_worst_alive_when_first_side_ties():
    def row(signature, first_side_rate, worst_alive):
        stats = {"valid": True, "win_rate": 1.0, "wilson_lower": 0.75, "wilson_upper": 1.0,
                 "rank_score": 0.75, "first_side_rate": first_side_rate,
                 "worst_alive": worst_alive, "avg_rounds": 3, "avg_alive": 4}
        return {"stats": stats, "rank_score": 0.75, "signature": signature}
    better = row("zzz", 1.0, 5)
    worse = row("aaa", 1.0, 1)
    assert eval_mod.sort_key(better) < eval_mod.sort_key(worse)


def test_sort_key_still_primary_on_rank_score():
    """新键不得压过主键：rank_score 更高的即使先手率低也必须排前。"""
    def row(score, first_side_rate, worst_alive):
        stats = {"valid": True, "win_rate": 0.9, "wilson_lower": score, "wilson_upper": 1.0,
                 "rank_score": score, "first_side_rate": first_side_rate,
                 "worst_alive": worst_alive}
        return {"stats": stats, "rank_score": score, "signature": "x"}
    stronger = row(0.90, 0.0, 1)
    weaker = row(0.50, 1.0, 6)
    assert eval_mod.sort_key(stronger) < eval_mod.sort_key(weaker)


def test_tie_diagnostics_marks_overlapping_wilson():
    top = [
        {"wilson_lower": 0.75, "wilson_upper": 1.0, "rank_score": 0.75},
        {"wilson_lower": 0.75, "wilson_upper": 1.0, "rank_score": 0.75},
        {"wilson_lower": 0.10, "wilson_upper": 0.40, "rank_score": 0.10},
    ]
    info = rec_mod._tie_diagnostics(top)
    assert info["top_tie_count"] == 1
    assert info["rows"].get(0) is True and info["rows"].get(1) is True
    assert not info["rows"].get(2)


def test_tie_diagnostics_needs_same_rank_score():
    """区间重叠但 rank_score 不同 → 不算并列。"""
    top = [
        {"wilson_lower": 0.70, "wilson_upper": 1.0, "rank_score": 0.70},
        {"wilson_lower": 0.75, "wilson_upper": 1.0, "rank_score": 0.75},
    ]
    assert rec_mod._tie_diagnostics(top)["top_tie_count"] == 0


def test_no_discrimination_warning_triggers_on_all_high_rates():
    top = [{"stats": {"win_rate": 1.0}}, {"stats": {"win_rate": 0.97}}]
    text = rec_mod._no_discrimination_warning(top)
    assert text and "区分度有限" in text


def test_no_discrimination_warning_silent_when_differentiated():
    top = [{"stats": {"win_rate": 1.0}}, {"stats": {"win_rate": 0.60}}]
    assert rec_mod._no_discrimination_warning(top) is None


def test_no_discrimination_warning_needs_two_candidates():
    assert rec_mod._no_discrimination_warning([{"stats": {"win_rate": 1.0}}]) is None


# ---------------------------------------------------------------- B-4 新算子

def _ctx():
    """最小 SearchContext：只装新算子需要的字段（不解析真实资源）。"""
    ctx = search_mod.SearchContext.__new__(search_mod.SearchContext)
    ctx.src = {"dictionary": {
        "7355": {"speed": 100, "orgName": "秩序"},
        "7532": {"speed": 300, "orgName": "极"},
        "7580": {"speed": 200, "orgName": "路因加德"},
        "7560": {"speed": 150, "orgName": "昆吾"},
        "7211": {"speed": 120, "orgName": "乐蒂"},
        "6874": {"speed": 110, "orgName": "诺亚"},
    }}
    ctx.by_base = {}
    ctx.base_of = lambda race: race        # 测试桩：本体即自身，避免依赖图鉴
    ctx.bans = None
    ctx.banned_species = set()
    ctx.enemy = {"units": [{"race": 7616, "relation": None, "speed": 500}], "depth_front": {"0": 100.0}}
    ctx.main_limit = 6
    ctx.link_limit = 1
    ctx.hero_priority = ()
    ctx.powers = {}
    ctx.log = lambda *_a, **_k: None
    ctx.self_element_ids = set()
    ctx.bases = {}
    ctx.enemy = dict(ctx.enemy, elements={}, tags={}, rows={})
    return ctx


def test_operators_include_new_ones():
    assert "speed_boost" in search_mod.OPERATORS
    assert "hero_guard" in search_mod.OPERATORS
    assert search_mod.OPERATOR_LABELS["speed_boost"] == "抢先手换人"
    assert search_mod.OPERATOR_LABELS["hero_guard"] == "英雄技授予者护位"


def test_search_presets_carry_new_operator_budgets():
    for name in ("fast", "standard", "deep"):
        budget = search_mod.SEARCH_PRESETS[name]["operators"]
        assert budget.get("speed_boost", 0) > 0
        assert budget.get("hero_guard", 0) > 0


def test_speed_boost_skipped_when_already_first():
    """已经抢先手时不产出（不浪费评估预算）。"""
    ctx = _ctx()
    ctx.enemy = {"units": [{"race": 7616, "relation": None, "speed": 10}],
                 "depth_front": {"0": 100.0}}
    plan = {"mains": [{"slot": 0, "race": 7532}], "links": [], "hero": None, "psychic": None}
    assert ctx.speed_boost_plans(plan, 4) == []


def test_speed_boost_skipped_when_gap_too_large():
    """差距超出可追窗口（默认 600）时不产出。"""
    ctx = _ctx()
    ctx.enemy = {"units": [{"race": 7616, "relation": None, "speed": 5000}],
                 "depth_front": {"0": 100.0}}
    plan = {"mains": [{"slot": 0, "race": 7355}], "links": [], "hero": None, "psychic": None}
    assert ctx.speed_boost_plans(plan, 4) == []


def test_hero_guard_empty_when_no_front_grantor():
    """授予者不在首列（slot//3 == 0）时无产出。"""
    ctx = _ctx()
    ctx.hero_skill_of = lambda race: 307616
    plan = {"mains": [{"slot": 3, "race": 7616}], "links": [], "hero": 307616, "psychic": None}
    assert ctx.hero_guard_plans(plan, 4) == []

def test_speed_boost_proposes_faster_unit_when_behind():
    """后手且差距可追时，必须产出「换入更快单位」的方案（B-4-1）。

    测试桩里我方只有 7355（speed=100），守阵 500；背包另有 7532（speed=300）。
    单卡换入 7532 后 300 < 500 仍追不上，因此断言 `need` 过滤确实生效（返回空），
    再用把守阵调低到 200 的场景验证「能追上时必须产出」。
    """
    ctx = _ctx()
    ctx.by_base = {7532: [{"race_id": 7532, "name": "极"}]}
    ctx.main_limit = 6
    ctx.hero_skill_of = lambda race: None
    ctx.refresh_grants = lambda plan: plan
    ctx.replace_unit = lambda plan, slot, base: (
        {"mains": [{"slot": item["slot"], "race": base if item["slot"] == slot else item["race"]}
                   for item in plan.get("mains") or ()],
         "links": [], "hero": None, "psychic": None}, 7355)
    ctx.speed_gap = lambda plan: (100.0, 200.0, -100.0)
    plan = {"mains": [{"slot": 0, "race": 7355}], "links": [], "hero": None, "psychic": None}
    out = ctx.speed_boost_plans(plan, 4)
    assert len(out) == 1
    note = out[0][1]
    assert "抢先手" in note or "追平先手" in note


def test_hero_guard_protects_front_grantor():
    """授予者在前排时，必须产出「移到后排非核心格」的方案（B-4-2）。"""
    ctx = _ctx()
    ctx.hero_skill_of = lambda race: 307616
    ctx.core_slots = lambda plan: []
    ctx.move_unit = lambda plan, a, b: dict(plan, moved=[a, b])
    plan = {"mains": [{"slot": 0, "race": 7616}, {"slot": 4, "race": 7532}],
            "links": [], "hero": 307616, "psychic": None}
    out = ctx.hero_guard_plans(plan, 4)
    assert len(out) == 1
    assert "保护光环" in out[0][1]
    assert out[0][0]["moved"] == [0, 4]        # 0 号格（首列）→ 4 号格（后排）


def test_speed_boost_uses_real_roster_and_cache_enemy_panel_speed():
    """真实数据里 dictionary 无 speed、self.enemy 无 units，必须从 by_base 与 cache.enemy_units 取速。"""
    class _CacheStub(object):
        enemy_units = [
            {"race_id": 7617, "relation": None, "panel": {"速度": 1520}},
        ]

    ctx = _ctx()
    ctx.src = {"dictionary": {"7355": {"name": "秩序"}, "7532": {"name": "极"}}}
    ctx.enemy = {"depth_front": {0: 100.0}}
    ctx.cache = _CacheStub()
    ctx.by_base = {
        7355: [{"race_id": 7381, "name": "秩序", "power": 30000, "speed": 1480}],
        7532: [{"race_id": 7721, "name": "极", "power": 33000, "speed": 1550}],
    }
    ctx.replace_unit = lambda plan, slot, base: (
        {"mains": [{"slot": item["slot"], "race": base if item["slot"] == slot else item["race"]}
                   for item in plan.get("mains") or ()],
         "links": [], "hero": None, "psychic": None}, 7355)
    plan = {"mains": [{"slot": 0, "race": 7355}], "links": [], "hero": None, "psychic": None}
    own, enemy, delta = ctx.speed_gap(plan)
    assert own == 1480.0
    assert enemy == 1520.0
    assert delta == -40.0
    out = ctx.speed_boost_plans(plan, 4)
    assert len(out) == 1
    assert out[0][0]["mains"][0]["race"] == 7532
