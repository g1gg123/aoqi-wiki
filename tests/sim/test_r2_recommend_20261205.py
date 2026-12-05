# -*- coding: utf-8 -*-
"""2026-12-05 Phase R2B · 推荐攻阵提速、高价值新核心注入、饱和度标注与排位 26 护栏。

覆盖范围（每条都对应任务书里的一个实施项）：

- **R2-REC-1**：粗筛分块早停（触发 / 不触发 / 受保护前缀 / 按列表顺序分块）、`workers=1` 与
  `workers=2` 在早停开启时逐字段一致、进程池**全流程只建一次**（`evaluation.pool_builds`）、
  极小预算不再铺满 worker；
- **R2-REC-2**：守阵高频核心识别（`7722` 出场 39/184）、候选池已有就不重复注入、强制缺失时
  注入 1 套满编且不替换 `protected`、候选生成统计记账、fast 档 `counter_sub` 配额与定向优先、
  standard 档行为不变；
- **R2-REC-3**：`no_discrimination` / `discrimination_summary` 两个分支、饱和态排序优先级
  （实战胜阵 > 未测安全先手 > 临界先手 > 实战败阵）、CLI 摘要展示、`buff_id=26` 排位护栏。

真实资源（`cache/play`、`output/roster.json`、`capture/`）缺失时相关用例整份跳过并写明原因；
纯函数类用例不依赖任何真实资源。
"""
import json
import os

import pytest

from aoqi_client import formation_code as fc
from aoqi_sim import arena
from aoqi_sim import recommend as rec_mod
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_eval as eval_mod
from aoqi_sim import recommend_search as search_mod

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE = os.path.join(ROOT, "capture")
ROSTER = os.path.join(ROOT, "output", "roster.json")
CACHE = os.path.join(ROOT, "cache")
BENCH = os.path.join(ROOT, "data", "pvp_benchmarks")

_REASON = ("缺少真实资源（cache/play、output/roster.json、capture/），"
           "Phase R2B 端到端用例跳过")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
                  and os.path.isdir(CAPTURE))


def _need_resources():
    if not HAVE_RESOURCES:
        pytest.skip(_REASON)


# ---------------------------------------------------------------- 夹具

@pytest.fixture(scope="module")
def ctx():
    _need_resources()
    return eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                offline=True)


@pytest.fixture(scope="module")
def maps(ctx):
    return cand_mod.roster_maps_full(ctx["src"], ctx["roster"])


@pytest.fixture(scope="module")
def capture_data():
    _need_resources()
    return arena.load(CAPTURE)


def _benchmark_defender(record_key):
    path = os.path.join(BENCH, "battles", record_key, "defender.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig") as stream:
        return eval_mod.normalize_opponent(json.load(stream))


@pytest.fixture(scope="module")
def sample(ctx):
    """squeeas 守阵 + 4 套真实候选（候选生成约 1.5 s，模块内复用）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少 data/pvp_benchmarks/battles/bi_44823676439/defender.json")
    with eval_mod.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=6, scene_name="经典竞技场", affix=0)
    for index, candidate in enumerate(candidates):
        candidate["index"] = index
    return {"opponent": opponent, "candidates": candidates, "stats": stats}



# ---------------------------------------------------------------- R2-REC-1：档位与门槛

def test_coarse_early_stop_default_follows_preset():
    """R2-REC-1：fast 档默认开早停，standard/deep 默认关（保留全量广度）；显式值一律照用。"""
    assert rec_mod.resolve_coarse_early_stop(None, "fast") is True
    assert rec_mod.resolve_coarse_early_stop(None, "standard") is False
    assert rec_mod.resolve_coarse_early_stop(None, "deep") is False
    assert rec_mod.resolve_coarse_early_stop(True, "deep") is True
    assert rec_mod.resolve_coarse_early_stop(False, "fast") is False


def test_coarse_stop_threshold_and_chunk_size():
    """R2-REC-1：门槛 = min(fine_top_k, 4)；块大小 = max(fine_top_k, 6)。"""
    assert rec_mod.COARSE_STOP_MIN_ALL_WIN == 4
    assert rec_mod.COARSE_CHUNK_MIN == 6
    assert rec_mod.coarse_stop_threshold(6) == 4
    assert rec_mod.coarse_stop_threshold(20) == 4
    assert rec_mod.coarse_stop_threshold(2) == 2
    assert rec_mod.coarse_stop_threshold(0) == 4
    assert rec_mod.coarse_chunk_size_of({"fine_top_k": 6}) == 6
    assert rec_mod.coarse_chunk_size_of({"fine_top_k": 20}) == 20
    assert rec_mod.coarse_chunk_size_of({"fine_top_k": 2}) == 6
    assert rec_mod.coarse_chunk_size_of({"fine_top_k": 6}, chunk_size=2) == 2


def test_protected_prefix_covers_template_benchmark_and_meta_core():
    """R2-REC-1：模板 / 战报胜阵 / 新核心注入属于「必须先评估完」的前缀。"""
    plain = [{"source": "capture"}, {"source": "capture"}]
    assert rec_mod._protected_prefix(plain) == 0
    mixed = [{"source": "capture"}, {"source": "benchmark"}, {"source": "capture"},
             {"source": "template"}, {"source": "capture"}]
    assert rec_mod._protected_prefix(mixed) == 4
    injected = [{"source": "capture", "meta": {"meta_core": True}}, {"source": "capture"}]
    assert rec_mod._protected_prefix(injected) == 1

# ---------------------------------------------------------------- R2-REC-1：分块早停

class _FakeCoarsePool(object):
    """假进程池：按 index 决定胜场，记录实际收到的候选顺序（不跑引擎）。"""

    def __init__(self, wins):
        self.wins = wins                     # callable(index) -> 胜场数
        self.replies = {}
        self.order = []
        self.stages = []

    def evaluate(self, jobs, stage=None, target=None):
        self.stages.append(stage)
        out = {}
        for job in jobs:
            self.order.append(job["index"])
            wins = int(self.wins(job["index"]))
            runs = []
            for position, seed in enumerate(job.get("seeds") or ()):
                runs.append({"seed": seed, "winner": 0 if position < wins else 1,
                             "rounds": 3, "alive": 5, "unsupported": 0,
                             "unsupported_unique": 0, "unsupported_samples": [],
                             "max_round_hit": False, "error": None})
            self.replies.setdefault(job["index"], []).extend(runs)
            out[job["index"]] = {"index": job["index"], "runs": runs}
        return out


def _fake_candidate(index, source="capture", meta=None):
    return {"index": index, "code": "FAKE-CODE-%02d" % index,
            "signature": "sig-%02d" % index, "source": source,
            "label": "候选 %d" % index, "affix": 0,
            "lineup": {"mains": [], "links": [], "hero": None, "psychic": None,
                       "transforms": []},
            "warnings": [], "meta": dict(meta or {}), "roundtrip_ok": True}


def test_coarse_screen_chunks_in_candidate_order_and_stops_after_full_chunk():
    """R2-REC-1：按候选列表顺序分块；一整块跑完才判早停；命中后不再评估后续块。"""
    candidates = [_fake_candidate(index) for index in range(10)]
    # 前 6 套全胜，后面全败：第 1 块（4 套）跑完就有 4 套全胜 ⇒ 立刻停
    pool = _FakeCoarsePool(wins=lambda index: 3 if index < 6 else 0)
    evaluated, info = rec_mod._coarse_screen(
        pool, candidates, [0, 1, 2], 0, {"fine_top_k": 4}, early_stop=True,
        chunk_size=4, protected_prefix=0)
    assert [item["index"] for item in evaluated] == [0, 1, 2, 3]
    assert pool.order == [0, 1, 2, 3], "粗筛必须按候选列表顺序送评，不能按回包顺序"
    assert info["coarse_early_stop_triggered"] is True
    assert info["coarse_evaluated"] == 4 and info["coarse_skipped"] == 6
    assert info["coarse_chunks"] == 1 and info["coarse_all_win"] == 4
    assert info["coarse_stop_threshold"] == 4 and info["coarse_chunk_size"] == 4
    assert pool.stages == ["coarse"]


def test_coarse_screen_keeps_going_when_chunk_is_not_saturated():
    """R2-REC-1：整块里全胜套数不够门槛时继续下一块（绝不半块就停）。"""
    candidates = [_fake_candidate(index) for index in range(10)]
    # 只有 0/1/2 全胜（3 套 < 门槛 4）⇒ 第 1 块不停；第 2 块再补 4 套全胜才停
    winners = (0, 1, 2, 4, 5, 6)
    pool = _FakeCoarsePool(wins=lambda index: 3 if index in winners else 0)
    evaluated, info = rec_mod._coarse_screen(
        pool, candidates, [0], 0, {"fine_top_k": 4}, early_stop=True,
        chunk_size=4, protected_prefix=0)
    assert info["coarse_evaluated"] == 8 and info["coarse_skipped"] == 2
    assert info["coarse_chunks"] == 2
    assert info["coarse_early_stop_triggered"] is True
    assert pool.order == [0, 1, 2, 3, 4, 5, 6, 7]


def test_coarse_screen_without_early_stop_evaluates_everything():
    """R2-REC-1：`early_stop=False` 时一块不落全跑（standard/deep 的默认口径）。"""
    candidates = [_fake_candidate(index) for index in range(9)]
    pool = _FakeCoarsePool(wins=lambda index: 3)
    evaluated, info = rec_mod._coarse_screen(
        pool, candidates, [0], 0, {"fine_top_k": 6}, early_stop=False, chunk_size=4)
    assert [item["index"] for item in evaluated] == list(range(9))
    assert info["coarse_early_stop_triggered"] is False
    assert info["coarse_evaluated"] == 9 and info["coarse_skipped"] == 0
    assert info["coarse_chunks"] == 3


def test_coarse_screen_protected_prefix_expands_first_chunk():
    """R2-REC-1：前块必须涵盖模板 / 战报胜阵 / 新核心注入——前缀比块还长时第一块自动放大。"""
    candidates = ([_fake_candidate(0, source="benchmark")]
                  + [_fake_candidate(index) for index in range(1, 6)]
                  + [_fake_candidate(6, source="template")]
                  + [_fake_candidate(index) for index in range(7, 10)])
    prefix = rec_mod._protected_prefix(candidates)
    assert prefix == 7
    pool = _FakeCoarsePool(wins=lambda index: 3)
    evaluated, info = rec_mod._coarse_screen(
        pool, candidates, [0], 0, {"fine_top_k": 4}, early_stop=True,
        chunk_size=4, protected_prefix=prefix, log=None)
    assert info["coarse_protected_prefix"] == 7
    assert info["coarse_chunk_size"] == 4
    # 第一块按 max(4, 7) = 7 套送评，7 套全胜 ⇒ 门槛 4 命中，剩 3 套被跳过
    assert pool.order == [0, 1, 2, 3, 4, 5, 6]
    assert info["coarse_evaluated"] == 7 and info["coarse_skipped"] == 3
    assert info["coarse_early_stop_triggered"] is True

def test_workers_one_and_two_identical_with_early_stop(ctx):
    """R2-REC-1 硬约束：早停开启时 `workers=1` 与 `workers=2` 逐字段完全一致。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")

    def run(workers):
        return rec_mod.recommend(
            context=ctx, opponent=opponent, scene_name="经典竞技场", capture_dir=CAPTURE,
            preset="fast", workers=workers, top=2, max_candidates=3, coarse_seeds=1,
            fine_top_k=2, fine_seeds=2, holdout_seeds=0, enable_search=False,
            coarse_early_stop=True)

    def digest(report):
        coarse = report["evaluation"]["coarse"]
        return {
            "rows": [(row["index"], row["rank"], row["label"], row["code"],
                      row["win_rate"], row["wilson_lower"], row["rank_score"],
                      row["main_count"]) for row in report["rows"]],
            "top": [row["code"] for row in report["top"]],
            "coarse_only": [(row["index"], row["code"]) for row in report["coarse_only"]],
            "export": [(item.get("rank"), item.get("formation_code"))
                       for item in report["export"]["items"]],
            "coarse": dict((key, coarse.get(key)) for key in
                           ("candidates", "evaluated", "skipped", "chunks",
                            "early_stop_triggered", "all_win", "stop_threshold",
                            "chunk_size", "protected_prefix")),
            "discrimination": report["discrimination_summary"],
            "no_discrimination": report["no_discrimination"],
        }

    single = digest(run(1))
    multi = digest(run(2))
    assert single == multi, "早停开启时 workers=1 与 2 的排序/统计/逐场结果必须完全一致"
    assert single["coarse"]["early_stop_triggered"] in (True, False)


def test_recommend_builds_worker_pool_exactly_once(ctx):
    """R2-REC-1：整条流程（粗筛 → 精评 → holdout）只建一次进程池，不再每阶段冷启动。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    report = rec_mod.recommend(
        context=ctx, opponent=opponent, scene_name="经典竞技场", capture_dir=CAPTURE,
        preset="fast", workers=2, top=2, max_candidates=3, coarse_seeds=1, fine_top_k=2,
        fine_seeds=2, holdout_seeds=2, holdout_seed_start=1000, enable_search=False)
    evaluation = report["evaluation"]
    assert evaluation["pool_builds"] == 1, evaluation
    assert evaluation["pool_prepared"] is True
    assert evaluation["worker_processes"] >= 1
    assert report["timings"]["holdout"] >= 0.0      # holdout 也走同一个池


def test_recommend_caps_workers_for_tiny_budget(ctx):
    """R2-REC-1：候选数只有 1 套时不再铺 6 个 worker（每个 worker 各加载一次资源）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    report = rec_mod.recommend(
        context=ctx, opponent=opponent, scene_name="经典竞技场", capture_dir=CAPTURE,
        preset="fast", workers=6, top=1, max_candidates=1, coarse_seeds=1, fine_top_k=1,
        fine_seeds=1, holdout_seeds=0, enable_search=False)
    assert report["params"]["workers"] == 1
    assert report["params"]["workers_configured"] == 6
    assert report["evaluation"]["pool_builds"] == 0      # workers=1 就地执行，不建池


def test_recommend_reports_coarse_early_stop_fields(ctx):
    """R2-REC-1：`report["evaluation"]` 里三个平铺字段与 `coarse` 子块同时可读。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    report = rec_mod.recommend(
        context=ctx, opponent=opponent, scene_name="经典竞技场", capture_dir=CAPTURE,
        preset="fast", workers=1, top=2, max_candidates=3, coarse_seeds=1, fine_top_k=2,
        fine_seeds=2, holdout_seeds=0, enable_search=False)
    evaluation = report["evaluation"]
    for key in ("coarse_early_stop_triggered", "coarse_evaluated", "coarse_skipped"):
        assert key in evaluation, key
    coarse = evaluation["coarse"]
    assert isinstance(evaluation["coarse_early_stop_triggered"], bool)
    assert evaluation["coarse_evaluated"] + evaluation["coarse_skipped"] == coarse["candidates"]
    assert report["params"]["coarse_early_stop"] is True
    assert report["params"]["coarse_chunk_size"] == 6

# ---------------------------------------------------------------- R2-REC-2：高价值新核心

def test_capture_core_frequency_counts_each_defend_once(maps):
    """R2-REC-2：出场统计按**守阵**去重（同一守阵多只同名本体只记 1 次）。"""
    _need_resources()
    _info, _by_base, base_of, _bases, _full = maps
    templates, _stats = cand_mod.capture_templates(CAPTURE, scene_name="经典竞技场")
    counts, total = cand_mod.capture_core_frequency(templates, base_of)
    assert total == len(templates) >= 1
    assert counts, "守阵库里至少应该统计出一些本体"
    assert all(0 < value <= total for value in counts.values())
    manual = {}
    for template in templates:
        bases = set()
        for record in template.get("pets") or ():
            race = record.get("r")
            if race is None:
                continue
            bases.add(int(base_of(race)))
        for base in bases:
            manual[base] = manual.get(base, 0) + 1
    assert counts == manual


def test_high_value_cores_finds_7722_in_current_pool(ctx, sample, maps):
    """R2-REC-2：`7722` 在当前守阵环境里是高频高阶核心（今日 39/184 = 21.2%）。"""
    _need_resources()
    _info, by_base, base_of, _bases, _full = maps
    stats = sample["stats"]
    frequency = dict((int(key), int(value)) for key, value in
                     (stats.get("core_frequency") or {}).items())
    total = int((stats.get("meta_core") or {}).get("total_defends") or 0)
    assert frequency and total
    assert frequency.get(7722, 0) >= cand_mod.META_CORE_MIN_COUNT
    _cores, info = cand_mod.high_value_cores(
        ctx["src"], ctx["roster"], [], sample["candidates"], base_of=base_of,
        by_base=by_base, frequency=frequency, total_defends=total)
    assert 7722 in info["eligible"], "7722 应该是「已拥有 + 高阶 + 守阵高频」的合格核心"
    rate = float(frequency[7722]) / total
    assert rate >= cand_mod.META_CORE_MIN_RATE


def test_high_value_cores_skips_cores_already_in_pool(ctx, sample, maps):
    """R2-REC-2：候选池里已经出现过的核心不再重复注入（`missing` 里没有它）。"""
    _need_resources()
    _info, by_base, base_of, _bases, _full = maps
    frequency = dict((int(key), int(value)) for key, value in
                     (sample["stats"].get("core_frequency") or {}).items())
    total = int((sample["stats"].get("meta_core") or {}).get("total_defends") or 0)
    with_code = [item for item in sample["candidates"]
                 if 7722 in cand_mod._lineup_bases(item["lineup"], base_of)]
    if not with_code:
        pytest.skip("本批候选里没有含 7722 的（依赖守阵库内容）")
    _cores, info = cand_mod.high_value_cores(
        ctx["src"], ctx["roster"], [], sample["candidates"], base_of=base_of,
        by_base=by_base, frequency=frequency, total_defends=total)
    assert 7722 in info["eligible"]
    assert 7722 not in info["missing"]
    stripped = [item for item in sample["candidates"]
                if 7722 not in cand_mod._lineup_bases(item["lineup"], base_of)]
    cores2, info2 = cand_mod.high_value_cores(
        ctx["src"], ctx["roster"], [], stripped, base_of=base_of,
        by_base=by_base, frequency=frequency, total_defends=total)
    assert 7722 in info2["missing"]
    assert 7722 in [core["race"] for core in cores2]


def test_inject_core_candidates_keeps_full_mains_and_protected(ctx, sample, maps):
    """R2-REC-2：注入结果满编 6 主、目标核心真的在阵上、`protected` 核心位不被替换。"""
    _need_resources()
    _info, by_base, base_of, _bases, full = maps
    frequency = dict((int(key), int(value)) for key, value in
                     (sample["stats"].get("core_frequency") or {}).items())
    total = int((sample["stats"].get("meta_core") or {}).get("total_defends") or 0)
    stripped = [item for item in sample["candidates"]
                if 7722 not in cand_mod._lineup_bases(item["lineup"], base_of)]
    cores, _info2 = cand_mod.high_value_cores(
        ctx["src"], ctx["roster"], [], stripped, base_of=base_of, by_base=by_base,
        frequency=frequency, total_defends=total)
    target = next((core for core in cores if core["race"] == 7722), None)
    if target is None:
        pytest.skip("这批候选里 7722 已在池中，构造不出「缺失」场景")
    power_of = cand_mod._owned_power_of(by_base, base_of)
    with eval_mod.memoized_registry():
        injected, info = cand_mod.inject_core_candidates(
            ctx["src"], ctx["roster"], stripped, [target], base_of=base_of,
            by_base=by_base, full=full, power_of=power_of, main_limit=6,
            hero_priority=cand_mod.HERO_PRIORITY, affix=0)
    assert info["injected"] == 1, info
    assert info["base_races"] == [7722]
    assert len(injected) == 1
    item = injected[0]
    mains = item["lineup"]["mains"]
    assert len(mains) == 6, mains
    assert 7722 in [entry["race"] for entry in mains]
    assert cand_mod.roundtrip_ok(item["code"])
    assert (item["meta"] or {}).get("meta_core") is True
    assert (item["meta"] or {}).get("injected_core") == 7722
    base_item = next((cand for cand in stripped
                      if cand["code"] == item["meta"]["base_code"]), None)
    assert base_item is not None
    base_mains = dict((entry["slot"], entry["race"])
                      for entry in base_item["lineup"]["mains"])
    replaced = base_mains.get(item["meta"]["slot"])
    assert replaced is not None
    protected = cand_mod.protected_bases(ctx["src"], base_item["lineup"],
                                        base_of=base_of, by_base=by_base)
    assert int(base_of(replaced)) not in protected, "protected 核心位被替换了"


def test_generate_candidates_records_meta_core_injection(ctx):
    """R2-REC-2：候选生成统计里记账 `meta_core_injected` / `base_races`，注入的在最前。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    with eval_mod.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=18, scene_name="经典竞技场", affix=0)
    meta_core = stats.get("meta_core") or {}
    assert meta_core.get("enabled") is True
    assert stats["meta_core_injected"] == int(meta_core.get("injected") or 0)
    injected = [item for item in candidates if (item.get("meta") or {}).get("meta_core")]
    assert len(injected) == stats["meta_core_injected"]
    if injected:
        assert candidates[:len(injected)] == injected, "注入候选必须放在最前（粗筛前块）"
        for item in injected:
            assert len(item["lineup"]["mains"]) == 6
            assert (item["meta"] or {}).get("injected_core") in meta_core["base_races"]
    assert stats["main_counts"] == {"6": len(candidates)}, stats["main_counts"]

def test_generate_candidates_protects_core_coverage_before_truncation(ctx):
    """R2-REC-2：注入不能把「原本已含高价值核心」的候选挤出 18 席（覆盖保护）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少今日守阵 defender.json")
    with eval_mod.memoized_registry():
        candidates, stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=18, scene_name="经典竞技场", affix=0, benchmark_dir=BENCH)
    meta_core = stats.get("meta_core") or {}
    eligible = set(int(race) for race in (meta_core.get("eligible") or ()))
    if 7722 not in eligible:
        pytest.skip("当前守阵库里 7722 不是合格高价值核心（换季了）")
    covered = [item for item in candidates if (item.get("meta") or {}).get("core_cover")]
    assert covered, "覆盖保护没有标记任何候选"
    injected = [item for item in candidates if (item.get("meta") or {}).get("meta_core")]
    head = candidates[:len(injected) + len(covered)]
    assert head[len(injected):len(injected) + len(covered)] == covered, \
        "覆盖候选必须在截断后仍留在池子最前部"
    for item in covered:
        assert set(item["meta"]["core_cover"]) <= eligible
        bases = cand_mod._lineup_bases(item["lineup"], None)
        assert set(item["meta"]["core_cover"]) <= bases
    # 含 7722 的那套必须真的还在池子里（覆盖保护的核心诉求）
    hits = [item for item in candidates
            if 7722 in cand_mod._lineup_bases(item["lineup"], None)]
    assert hits, "7722 被注入/截断挤出了候选池"
    assert stats["main_counts"] == {"6": len(candidates)}, stats["main_counts"]


def test_protected_prefix_covers_core_cover():
    """R2-REC-1/R2-REC-2：`core_cover` 候选与注入候选一样要进前块（不被早停裁掉）。"""
    candidates = [{"source": "capture", "meta": {"meta_core": True}},
                  {"source": "capture", "meta": {"core_cover": [7722]}},
                  {"source": "capture"},
                  {"source": "capture", "meta": {"core_cover": [7722]}}]
    assert rec_mod._protected_prefix(candidates) == 4


def test_fast_preset_counter_sub_quota_is_two():
    """R2-REC-2：fast 档 `counter_sub` 从 0 提到 2，standard/deep 不变。"""
    assert search_mod.CORE_SUB_QUOTA == 2
    assert search_mod.SEARCH_PRESETS["fast"]["operators"]["counter_sub"] == 2
    assert search_mod.SEARCH_PRESETS["standard"]["operators"]["counter_sub"] == 12
    assert search_mod.SEARCH_PRESETS["deep"]["operators"]["counter_sub"] == 14
    for name in ("fast", "standard", "deep"):
        assert search_mod.search_preset(name)["operators"]["counter_sub"] >= 0


def _search_context_for(ctx, sample, frequency, total):
    """建一个装了守阵频次的 SearchContext（只读，不跑模拟）。"""
    with eval_mod.memoized_registry():
        cache = eval_mod.DefenderCache(ctx, sample["opponent"], "经典竞技场")
        context = search_mod.SearchContext(
            ctx["src"], ctx["roster"], scene_name="经典竞技场", cache=cache,
            frequency=frequency, frequency_total=total)
    return context


def test_search_counter_sub_prefers_high_frequency_core_in_fast(ctx, sample):
    """R2-REC-2 第二路径：fast 档的 `counter_sub` 配额先给守阵高频核心（按出场次数降序）。"""
    _need_resources()
    frequency = dict((int(key), int(value)) for key, value in
                     (sample["stats"].get("core_frequency") or {}).items())
    total = int((sample["stats"].get("meta_core") or {}).get("total_defends") or 0)
    context = _search_context_for(ctx, sample, frequency, total)
    search_mod.set_search_preset(context, "fast")
    priority = context.priority_cores()
    assert priority, "守阵高频核心名单不能为空"
    assert 7722 in [race for race, _name, _count in priority]
    base = next((item for item in sample["candidates"]
                 if not (set(race for race, _n, _c in priority)
                          & cand_mod._lineup_bases(item["lineup"], context.base_of))),
                sample["candidates"][0])
    plan = search_mod.plan_of(base["lineup"])
    base_races = set(int(item["race"]) for item in plan["mains"])
    expected = [race for race, _name, _count in priority if race not in base_races]
    proposals = context.counter_sub_plans(plan, 2)
    assert proposals, "fast 档 counter_sub 配额为 2，应该至少产出 1 套"
    core_proposals = [(moved, note) for moved, note in proposals
                      if "守阵高频核心" in note]
    assert core_proposals, [note for _moved, note in proposals]
    introduced = []
    for moved, note in core_proposals:
        new = set(int(item["race"]) for item in moved["mains"]) - base_races
        assert len(new) == 1, (new, note)
        introduced.append(list(new)[0])
    assert introduced == expected[:len(introduced)], (introduced, expected)
    assert len(introduced) <= search_mod.CORE_SUB_QUOTA


def test_search_counter_sub_injects_7722_when_it_is_top_priority(ctx, sample):
    """R2-REC-2：`7722` 在优先名单首位时，fast 档确实会把它换进精英阵。"""
    _need_resources()
    context = _search_context_for(ctx, sample, {7722: 39}, 184)
    search_mod.set_search_preset(context, "fast")
    assert [race for race, _name, _count in context.priority_cores()] == [7722]
    base = next((item for item in sample["candidates"]
                 if 7722 not in cand_mod._lineup_bases(item["lineup"], context.base_of)), None)
    if base is None:
        pytest.skip("候选里没有「不带 7722」的阵")
    plan = search_mod.plan_of(base["lineup"])
    proposals = context.counter_sub_plans(plan, 2)
    assert proposals
    injected = [moved for moved, note in proposals if "守阵高频核心" in note]
    assert injected, [note for _moved, note in proposals]
    assert 7722 in [int(item["race"]) for item in injected[0]["mains"]]


def test_search_counter_sub_unchanged_for_standard_preset(ctx, sample):
    """R2-REC-2：standard/deep 不走核心定向捷径（行为与旧口径一致）。"""
    _need_resources()
    frequency = dict((int(key), int(value)) for key, value in
                     (sample["stats"].get("core_frequency") or {}).items())
    total = int((sample["stats"].get("meta_core") or {}).get("total_defends") or 0)
    context = _search_context_for(ctx, sample, frequency, total)
    search_mod.set_search_preset(context, "standard")
    base = sample["candidates"][0]
    plan = search_mod.plan_of(base["lineup"])
    proposals = context.counter_sub_plans(plan, 4)
    assert proposals
    assert not [note for _moved, note in proposals if "守阵高频核心" in note]


# ---------------------------------------------------------------- R2-REC-3：区分度

def _rate_row(rate, **kwargs):
    item = {"stats": {"win_rate": rate}, "win_rate": rate}
    item.update(kwargs)
    return item


def test_discrimination_summary_saturated_branch():
    """R2-REC-3：Top-K 里 >=80% 候选胜率 >= 0.95 ⇒ `no_discrimination=True`、判别力 low。"""
    rows = [_rate_row(1.0), _rate_row(1.0), _rate_row(0.96), _rate_row(0.5)]
    summary = rec_mod.discrimination_summary(rows)
    assert summary["top_k"] == 4
    assert summary["saturated_count"] == 3
    assert summary["saturated_ratio"] == pytest.approx(0.75)
    assert summary["no_discrimination"] is False      # 75% < 80%
    rows2 = [_rate_row(1.0), _rate_row(1.0), _rate_row(1.0), _rate_row(1.0)]
    summary2 = rec_mod.discrimination_summary(rows2)
    assert summary2["no_discrimination"] is True
    assert summary2["confidence"] == "low"
    assert summary2["win_rate_spread"] == pytest.approx(0.0)
    # 单套候选不算「饱和」（没有可比较的对象）
    one = rec_mod.discrimination_summary([_rate_row(1.0)])
    assert one["top_k"] == 1 and one["no_discrimination"] is False
    assert one["confidence"] == "low"
    empty = rec_mod.discrimination_summary([])
    assert empty["top_k"] == 0 and empty["no_discrimination"] is False
    assert empty["win_rate_min"] is None


def test_discrimination_summary_differentiated_branch():
    """R2-REC-3：候选之间拉得开时 `no_discrimination=False`，判别力按极差分档。"""
    wide = rec_mod.discrimination_summary([_rate_row(1.0), _rate_row(0.6), _rate_row(0.2)])
    assert wide["no_discrimination"] is False
    assert wide["confidence"] == "high"
    assert wide["win_rate_spread"] == pytest.approx(0.8)
    narrow = rec_mod.discrimination_summary([_rate_row(1.0), _rate_row(0.9), _rate_row(0.8)])
    assert narrow["no_discrimination"] is False
    assert narrow["saturated_count"] == 1
    assert narrow["confidence"] == "medium"


def _synthetic_runs(seeds, wins, margin):
    runs = []
    for position, seed in enumerate(seeds):
        runs.append({"seed": seed, "winner": 0 if position < wins else 1,
                     "rounds": 4, "alive": 6, "unsupported": 0, "unsupported_unique": 0,
                     "unsupported_samples": [], "max_round_hit": False, "error": None,
                     "first_side": 0, "speed_margin": margin})
    return runs


def test_saturated_ranking_separates_prior_and_speed(ctx, sample, maps):
    """R2-REC-3：同为 100% 胜率时，排序稳定拉开「实战胜阵 > 未测安全先手 > 临界先手 > 实战败阵」。"""
    _need_resources()
    _info, _by_base, base_of, _bases, _full = maps
    candidates = [dict(item) for item in sample["candidates"][:4]]
    assert len(candidates) == 4
    for index, candidate in enumerate(candidates):
        candidate["index"] = index
    signatures = []
    for candidate in candidates:
        decoded = cand_mod.normalize_races(fc.decode(candidate["code"]), base_of)
        signatures.append(cand_mod.signature_of(decoded))
    uid = 295299377
    table = {"exact": {(uid, signatures[0]): {"wins": 1, "losses": 0},
                       (uid, signatures[3]): {"wins": 0, "losses": 1}},
             "lineup": {}, "meta": {}}
    seeds = list(range(10))
    margins = {0: 300.0, 1: 300.0, 2: 20.0, 3: 300.0}
    runs_by_index = dict((index, _synthetic_runs(seeds, 10, margins[index]))
                         for index in range(4))
    feedback = {"table": table, "uid": uid, "base_of": base_of, "cache": {}}
    rows = rec_mod._build_rows(candidates, runs_by_index, affix=0, feedback=feedback)
    ranked = eval_mod.sort_rows(rows)
    order = [row["index"] for row in ranked]
    assert order == [0, 1, 2, 3], order
    scores = dict((row["index"], row["rank_score"]) for row in ranked)
    assert scores[0] > scores[1] > scores[2] > scores[3]
    by_index = dict((row["index"], row) for row in ranked)
    assert by_index[0]["real_feedback"]["match"] == "exact"
    assert by_index[0]["real_feedback"]["real_wins"] == 1
    assert by_index[1]["real_feedback"]["match"] == "none"
    assert by_index[3]["real_feedback"]["real_losses"] == 1
    assert by_index[2]["stats"]["speed_risk"] == "borderline"
    assert by_index[2]["stats"]["stability_penalty"]["speed_borderline"] > 0.0
    assert by_index[1]["stats"]["stability_penalty"]["speed_borderline"] == 0.0
    # 行级「纯模拟分」与「+先验后的排序分」都在，便于复核先验只影响排序
    assert by_index[0]["sim_rank_score"] < by_index[0]["rank_score"]
    assert by_index[3]["sim_rank_score"] > by_index[3]["rank_score"]

def _fake_public_row(rank, **kwargs):
    row = {"rank": rank, "label": "候选 %d" % rank, "source": "capture",
           "formation_code": "AQFAKE%dLEGEND" % rank, "win_rate": 1.0,
           "wilson_lower": 0.722, "wilson_upper": 1.0, "rank_score": 0.722,
           "avg_rounds": 3.0, "avg_alive": 6.0, "errors": 0,
           "speed_margin": 300.0, "speed_risk": "safe",
           "real_feedback": {"match": "none", "real_wins": 0, "real_losses": 0,
                              "prior_delta": 0.0},
           "stability_penalty": {"total": 0.0}}
    row.update(kwargs)
    return row


def test_format_report_marks_no_discrimination_and_shows_speed_feedback():
    """R2-REC-3：CLI 文本在饱和时醒目提示，并逐行给出先手余量与真实战绩。"""
    rows = [_fake_public_row(1, speed_margin=12.0, speed_risk="borderline",
                             real_feedback={"match": "exact", "real_wins": 1,
                                            "real_losses": 0, "prior_delta": 0.05}),
            _fake_public_row(2, speed_margin=-40.0, speed_risk="behind")]
    report = {
        "ok": True, "scene": "经典竞技场", "mode": None, "mode_label": None,
        "wilson_reference_only": True, "bans": {}, "params": {"workers": 2, "affix": 6},
        "opponent": {"name": "squeeas", "uid": 1, "unit_count": 7, "affix": 6},
        "meta": {"kind": "manual"}, "candidates": {}, "search": {"enabled": False},
        "evaluation": {}, "timings": {}, "top": rows, "rows": rows,
        "no_discrimination": True,
        "discrimination_summary": {"top_k": 2, "saturated_count": 2,
                                    "saturated_rate": 0.95, "win_rate_spread": 0.0,
                                    "confidence": "low"},
        "holdout": None, "baselines": None, "verify": None,
        "disclaimers": list(rec_mod.DISCLAIMERS), "warnings": [],
    }
    text = rec_mod.format_report(report, top=2)
    assert "⚠ 区分度有限（Top 候选胜率饱和，建议结合真实战报反馈与先手余量选择）" in text
    assert "先手余量 +12（临界（borderline））" in text
    assert "先手余量 -40（后手）" in text
    assert "实战 1胜0负" in text
    report["no_discrimination"] = False
    text2 = rec_mod.format_report(report, top=2)
    assert "区分度有限" not in text2


def test_public_row_exposes_index_for_audit():
    """R2-REC-1/R2-REC-3：公开行带 `index`，报告可复核「哪几套被早停跳过」。"""
    row = {"index": 7, "rank": 1, "label": "x", "source": "capture", "code": "AQ1LEGEND",
           "affix": 0, "signature": "s", "stats": {"win_rate": 1.0},
           "rank_score": 0.7, "real_feedback": None, "prior_delta": 0.0,
           "lineup": {"mains": []}}
    public = rec_mod.public_row(row)
    assert public["index"] == 7
    assert public["rank"] == 1


def test_empty_report_carries_discrimination_fields():
    """R2-REC-3：0 候选的空报告也带区分度字段（形状恒定，下游不必兜底）。"""
    report = rec_mod._empty_report({}, {"fine_top_k": 6}, {"count": 0}, [], 0.0, 4)
    assert report["no_discrimination"] is False
    summary = report["discrimination_summary"]
    assert summary["top_k"] == 0 and summary["confidence"] == "low"
    assert "no_discrimination" in summary

def test_defense_buff_26_guard_end_to_end(ctx, capture_data):
    """R2-REC-3 护栏：本赛季排位主流 `buff_id=26`（繁花成阵）守阵不得异常饱和。"""
    _need_resources()
    entry = None
    for task in capture_data["tasks"]:
        if task["kind"] != "paiwei":
            continue
        ordered = sorted([defend for defend in task["defends"]
                          if defend.get("buff_id") == 26
                          and len(defend.get("pets") or ()) >= 6],
                         key=lambda defend: (defend.get("rank") is None,
                                             defend.get("rank") or 10 ** 6))
        if ordered:
            entry = {"opponent": arena.opponent_of(ordered[0]),
                     "task": task, "defend": ordered[0]}
            break
    if entry is None:
        pytest.skip("capture/ 里没有 buff=26 的满编排位守阵")
    opponent = eval_mod.normalize_opponent(entry["opponent"])
    assert opponent["defense_buff"] == 26
    report = rec_mod.recommend(
        context=ctx, opponent=opponent, scene_name="排位赛", capture_dir=CAPTURE,
        preset="fast", workers=1, top=3, max_candidates=4, coarse_seeds=1, fine_top_k=2,
        fine_seeds=2, holdout_seeds=0, enable_search=False)
    assert report["ok"] is True, report.get("error")
    assert report["opponent"]["defense_buff"] == 26, report["opponent"]
    assert report["meta"]["defense_buff"] == 26
    assert report["no_discrimination"] is False, report["discrimination_summary"]
    summary = report["discrimination_summary"]
    assert summary["saturated_count"] < max(1, summary["top_k"])
    rates = [float(row.get("win_rate") or 0.0) for row in report["top"]]
    assert rates and max(rates) < 1.0, rates
    assert report["top"], "26 号守阵仍应给出候选（只是不该全 100%）"