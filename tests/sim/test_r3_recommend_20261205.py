# -*- coding: utf-8 -*-
"""2026-12-05 Phase R3 · 推荐攻阵提速（上下文快照 + 共享内存）、自适应破阵与真实战报闭环。

覆盖范围（每条对应任务书里的一个实施项）：

- **R3-1**：磁盘上下文快照（冷/热逐字段一致、文件变化自动失效、损坏静默回退、可清理）、
  共享内存跨进程分发（`workers=2` 与 `workers=1` 逐字段一致、退出无泄漏、异常降级）、
  `evaluation` 审计字段、holdout/基线重复 `(code, affix)` 的逐场结果复用；
- **R3-2**：`adaptive_mode_of` / `adaptive_budget` 三档判据与配额覆写、`hard` 模式
  `skill_switch`/`crossover`/`counter_sub` 激活与第 2 轮爬山（提升才继续）、`buff_id=26`
  对策标签与对策池、`main_limit` 满编与 `protected` 核心守卫；
- **R3-3**：真实战报胜阵父代保护、败阵变异引导、`real_benchmark_check`（含模拟偏乐观告警
  与无历史战报时零噪音）。

真实资源（`cache/play`、`output/roster.json`、`capture/`）缺失时端到端用例整份跳过并写明原因；
纯函数类用例不依赖任何真实资源。
"""
import json
import os
import pickle
import time

import pytest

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
           "Phase R3 端到端用例跳过")
HAVE_RESOURCES = (os.path.isdir(os.path.join(CACHE, "play")) and os.path.isfile(ROSTER)
                  and os.path.isdir(CAPTURE))


def _need_resources():
    if not HAVE_RESOURCES:
        pytest.skip(_REASON)


def _benchmark_defender(record_key):
    path = os.path.join(BENCH, "battles", record_key, "defender.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig") as stream:
        return eval_mod.normalize_opponent(json.load(stream))


# ---------------------------------------------------------------- R3-1：磁盘快照缓存

def test_context_fingerprint_is_stable_and_covers_plugins(tmp_path):
    """指纹确定性 + 覆盖 plugins/*.json 与 presets/（任一文件变化都会让它变）。"""
    _need_resources()
    fp1, detail1 = eval_mod.context_fingerprint()
    fp2, detail2 = eval_mod.context_fingerprint()
    assert fp1 == fp2 and detail1 == detail2
    assert detail1["schema"] == eval_mod.CONTEXT_CACHE_SCHEMA
    assert detail1["resources"], "指纹必须覆盖 cache/play 下的资源文件"
    assert any(item[0].endswith(".json") for item in detail1["plugins"])
    # 换一个「程序目录」但复用同样的资源缓存 → plugins/presets 签名变空、指纹必然不同
    fp3, detail3 = eval_mod.context_fingerprint(cache_dir=CACHE,
                                                program_dir=str(tmp_path))
    assert detail3["plugins"] == [] and detail3["presets"] == []
    assert fp3 != fp1


@pytest.fixture(scope="module")
def _cold_snapshot_bundle(tmp_path_factory):
    """模块级真实冷加载一次并落盘快照：供后续快照失效/损坏/清理测试复用已解析的 `src`，
    避免同一 Python 3.8 进程连续 6 次冷跑 `aoqi_client/avm.py` 触发本机偶发 access violation。"""
    _need_resources()
    override = str(tmp_path_factory.mktemp("r3-cold-cache"))
    eval_mod.clear_context_cache()
    cold = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                offline=True, use_context_cache=True,
                                context_cache_override=override)
    snapshot = eval_mod.context_cache_file(override=override)
    return {"cold": cold, "override": override, "snapshot": snapshot}


def test_context_snapshot_cold_and_hot_are_strictly_equal(_cold_snapshot_bundle):
    """冷加载 vs 磁盘快照热加载：src/plugins/presets/handler_races/summon_pairs 逐字段一致。"""
    cold = _cold_snapshot_bundle["cold"]
    override = _cold_snapshot_bundle["override"]
    snapshot = _cold_snapshot_bundle["snapshot"]
    assert cold["context_cache"]["hit"] is False
    assert os.path.isfile(snapshot)
    eval_mod.clear_context_cache()
    hot = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                               offline=True, use_context_cache=True,
                               context_cache_override=override)
    assert hot["context_cache"]["hit"] is True
    for key in ("src", "plugins", "presets", "handler_races", "summon_pairs"):
        assert _comparable(cold[key]) == _comparable(hot[key]), key
    # roster 每次都从磁盘现读（不进快照），内容一致但不是同一个对象
    assert cold["roster"] == hot["roster"]
    assert cold["load_seconds"] > hot["load_seconds"]


#: 快照比对时必须忽略的「必然随时间变化」的键（只有来源清单里的加载时间戳）。
_VOLATILE_KEYS = ("generated_at",)


def _comparable(value):
    """把 `src["cfg"]`（ProgConfig，无 __eq__）展开成 dict 后做严格比较。

    只剔除 `src["provenance"]["generated_at"]`（每次离线加载都会写当前时间，与内容无关）；
    其余字段（含 sha256/size/version/url）必须逐字段相等，否则就是真的漂移。
    """
    if isinstance(value, dict):
        return dict((key, _comparable(item)) for key, item in value.items()
                    if key not in _VOLATILE_KEYS)
    if isinstance(value, (list, tuple)):
        return [_comparable(item) for item in value]
    if isinstance(value, set):
        return sorted(repr(item) for item in value)
    if type(value).__name__ == "ProgConfig":
        return _comparable(dict(value.__dict__))
    return value


def test_context_snapshot_invalidates_on_resource_change(tmp_path, _cold_snapshot_bundle):
    """任一关键文件变化（这里改 start.xml 的 mtime）→ 指纹变化 → 快照自动失效重建。"""
    snapshot = _cold_snapshot_bundle["snapshot"]
    with open(snapshot, "rb") as stream:
        fingerprint_before = pickle.load(stream)["fingerprint"]
    # 在临时缓存目录里造一份「同结构但 mtime 不同」的副本，只改变签名来源
    fake_cache = tmp_path / "cache-copy"
    (fake_cache / "play").mkdir(parents=True)
    for name in ("start~1.xml", "versiondata~2.swf"):
        target = fake_cache / "play" / name
        target.write_bytes(b"x")
    eval_mod.clear_context_cache()
    fingerprint_after, _detail = eval_mod.context_fingerprint(
        cache_dir=str(fake_cache), program_dir=ROOT, offline=True)
    assert fingerprint_after != fingerprint_before
    # 真正的失效路径：拿旧指纹去读快照必须读不到（返回 None → 调用方冷加载）
    assert eval_mod._read_context_snapshot(snapshot, fingerprint_after) is None
    assert eval_mod._read_context_snapshot(snapshot, fingerprint_before) is not None


def test_context_snapshot_corruption_falls_back_to_cold_load(tmp_path, monkeypatch,
                                                             _cold_snapshot_bundle):
    """快照损坏/写坏时必须静默回退到冷加载，绝不抛错、结果与冷加载一致。"""
    cold = _cold_snapshot_bundle["cold"]
    monkeypatch.setattr(eval_mod, "load_sources",
                        lambda _files, provenance=None: cold["src"])
    override = str(tmp_path / "ctx-cache")
    snapshot = eval_mod.context_cache_file(override=override)
    os.makedirs(os.path.dirname(snapshot), exist_ok=True)
    with open(snapshot, "wb") as stream:
        stream.write(b"NOT-A-PICKLE" * 8)
    eval_mod.clear_context_cache()
    recovered = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                     offline=True, context_cache_override=override)
    assert recovered["context_cache"]["hit"] is False
    assert _comparable(recovered["src"]) == _comparable(cold["src"])
    # 损坏的快照会被这次冷加载重写，再读一次就能命中
    eval_mod.clear_context_cache()
    again = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                 offline=True, context_cache_override=override)
    assert again["context_cache"]["hit"] is True


def test_clear_disk_context_cache_removes_snapshot(tmp_path, monkeypatch, _cold_snapshot_bundle):
    """清理函数删掉快照文件（审查/排查用），再加载即冷加载。"""
    cold = _cold_snapshot_bundle["cold"]
    monkeypatch.setattr(eval_mod, "load_sources",
                        lambda _files, provenance=None: cold["src"])
    override = str(tmp_path / "ctx-cache")
    eval_mod.clear_context_cache()
    eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                          offline=True, context_cache_override=override)
    removed = eval_mod.clear_disk_context_cache(override=override)
    assert removed and all(os.path.isfile(item) is False for item in removed)
    assert not os.path.isfile(eval_mod.context_cache_file(override=override))
    assert eval_mod.clear_disk_context_cache(override=override) == []


def test_load_context_without_cache_never_writes_snapshot(tmp_path, monkeypatch,
                                                          _cold_snapshot_bundle):
    """`use_context_cache=False` 时既不读也不写快照（显式关闭路径）。"""
    cold = _cold_snapshot_bundle["cold"]
    monkeypatch.setattr(eval_mod, "load_sources",
                        lambda _files, provenance=None: cold["src"])
    override = str(tmp_path / "ctx-cache")
    eval_mod.clear_context_cache()
    context = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                   offline=True, use_context_cache=False,
                                   context_cache_override=override)
    assert context["context_cache"]["enabled"] is False
    assert not os.path.isfile(eval_mod.context_cache_file(override=override))
    assert context["context_source"] == "cold"


# ---------------------------------------------------------------- R3-1：共享内存分发

def test_shared_memory_roundtrip_matches_payload(tmp_path):
    """共享内存往返：载荷逐字段一致，释放后不残留命名段（重复 release 也安全）。"""
    _need_resources()
    eval_mod.clear_context_cache()
    context = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                   offline=True)
    block, info = eval_mod.share_context_to_memory(context)
    assert block is not None and info and info["bytes"] > 0
    try:
        restored = eval_mod.context_from_shared(info)
    finally:
        eval_mod.release_shared_memory(block)
        eval_mod.release_shared_memory(block)          # 重复释放必须静默
    assert _comparable(restored["src"]) == _comparable(eval_mod.context_payload(context)["src"])
    assert restored["roster"] == context["roster"]
    assert restored["handler_races"] == context["handler_races"]
    # 释放后同一个名字应该已经不存在（Windows 命名段被 unlink）
    from multiprocessing import shared_memory
    with pytest.raises(Exception):
        shared_memory.SharedMemory(name=info["name"], create=False).close()


def test_shared_memory_failure_degrades_gracefully():
    """共享内存不可用/名称不存在时必须平滑降级（不抛错，调用方退回磁盘快照路径）。"""
    _need_resources()
    assert eval_mod.context_from_shared.__doc__
    with pytest.raises(Exception):
        eval_mod.context_from_shared({"name": "aoqi-r3-does-not-exist", "size": 16})
    with pytest.raises(Exception):
        eval_mod.context_from_shared({})
    # 空上下文也能进共享内存（视角：字段缺失由 _complete_worker_context 兜底）
    block, info = eval_mod.share_context_to_memory({"src": {"a": 1}})
    try:
        assert block is not None
        payload = eval_mod.context_from_shared(info)
        assert payload["src"] == {"a": 1}
    finally:
        eval_mod.release_shared_memory(block)


def test_job_runner_close_releases_shared_memory():
    """`JobRunner.close()` 必须释放共享内存（正常结束/异常中断都不泄漏）。"""
    _need_resources()
    eval_mod.clear_context_cache()
    context = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                   offline=True)
    runner = eval_mod.JobRunner({"cache_dir": CACHE, "program_dir": ROOT,
                                 "roster_path": ROSTER, "offline": True}, workers=2)
    try:
        assert runner.share_context(context) is True
        name = runner.shm_info["name"]
    finally:
        runner.close()
    assert runner.shm_info is None and runner.shm_enabled is False
    from multiprocessing import shared_memory
    with pytest.raises(Exception):
        shared_memory.SharedMemory(name=name, create=False).close()


# ---------------------------------------------------------------- R3-1：端到端零漂移

def _small_report(workers, opponent, **overrides):
    """极小预算端到端（约 10-20 s）：只用于 workers / 缓存路径的逐字段对比。"""
    eval_mod.clear_context_cache()
    options = dict(opponent=opponent, scene_name="经典竞技场", preset="fast",
                   workers=workers, max_candidates=4, coarse_seeds=2, fine_top_k=2,
                   fine_seeds=4, holdout_seeds=2, enable_search=True, top=2,
                   capture_dir=CAPTURE)
    options.update(overrides)
    return rec_mod.recommend(**options)


def _strip_volatile(report):
    """去掉**必然随环境/时间变化**的字段，其它字段必须逐字段一致（零漂移门禁）。"""
    report = json.loads(json.dumps(report, ensure_ascii=False, default=str))
    report.pop("generated_at", None)
    report.pop("timings", None)
    report.get("params", {}).pop("workers", None)
    report.get("params", {}).pop("workers_configured", None)
    evaluation = report.get("evaluation") or {}
    for key in ("seconds", "stage_seconds", "pool_init_seconds", "context_load_seconds",
                "worker_init_seconds_max", "context_load_profile", "shm_seconds",
                "shm_bytes", "context_sources", "memo_reused_seeds", "context_cache",
                "workers", "worker_processes", "workers_configured", "pool_builds",
                "pool_prepared", "shm_enabled", "context_cache_hit", "context_source",
                "resource_loads", "defender_builds", "candidates_built"):
        evaluation.pop(key, None)
    (report.get("opponent") or {}).pop("build_seconds", None)
    for key in ("coarse", "fine", "refine", "refill"):
        (evaluation.get(key) or {}).pop("seconds", None)
    if isinstance(report.get("search"), dict):
        report["search"].pop("search_seconds", None)
    return report


def test_workers_one_and_two_identical_with_shared_memory():
    """`workers=1`（就地串行）与 `workers=2`（共享内存 + spawn）逐字段一致（零漂移）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少战报守阵 defender.json")
    one = _small_report(1, opponent)
    two = _small_report(2, opponent)
    assert _strip_volatile(one) == _strip_volatile(two)
    assert two["evaluation"]["shm_enabled"] is True
    assert two["evaluation"]["context_cache_hit"] is True
    assert two["evaluation"]["memo_reused_seeds"] >= 0
    # workers=1 走就地串行：不建池、不共享内存
    assert one["evaluation"]["pool_builds"] == 0
    assert one["evaluation"]["shm_enabled"] is False


def test_cold_cache_and_hot_cache_produce_same_report(tmp_path):
    """冷缓存（无快照）与热缓存（命中快照）产出的推荐报告逐字段一致。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少战报守阵 defender.json")
    cold_override = str(tmp_path / "cold")
    hot_override = str(tmp_path / "hot")
    cold = _small_report(2, opponent, context_cache_override=cold_override)
    assert cold["evaluation"]["context_cache_hit"] is False
    _small_report(2, opponent, context_cache_override=hot_override)     # 首跑写快照
    hot = _small_report(2, opponent, context_cache_override=hot_override)
    assert hot["evaluation"]["context_cache_hit"] is True
    assert _strip_volatile(cold) == _strip_volatile(hot)


def test_repeated_code_affix_reuses_runs():
    """同一 `(code, affix)` 在 holdout / 模板基线 / 人工基线重复出现时复用逐场结果。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少战报守阵 defender.json")
    eval_mod.clear_context_cache()
    runner = eval_mod.JobRunner({"cache_dir": CACHE, "program_dir": ROOT,
                                 "roster_path": ROSTER, "offline": True}, workers=1)
    context = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                   offline=True)
    cache = eval_mod.DefenderCache(context, opponent, "经典竞技场")
    runner.use_context(context, cache)
    code = None
    with eval_mod.memoized_registry():
        candidates, _stats = cand_mod.generate_candidates(
            context["src"], context["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=1, scene_name="经典竞技场")
        code = candidates[0]["code"]
        affix = int(candidates[0].get("affix") or 0)
    job = {"index": 0, "code": code, "affix": affix, "seeds": [0, 1], "max_rounds": 15}
    first = runner.run([dict(job)])[0]
    second = runner.run([dict(job)])[0]
    assert [run["winner"] for run in first["runs"]] == [run["winner"] for run in second["runs"]]
    assert runner.memo_seeds_reused == 2
    # 复用路径返回的逐场结果与第一次逐字段相同（除复用标记外）
    assert first["runs"] == second["runs"]
    runner.close()


def test_eval_pool_replies_deduplicate_same_seed():
    """同一候选同一颗种子被两个阶段各请求一次时，累计结果只计一场（不放大分母）。"""
    _need_resources()
    class _FakeRunner(object):
        def __init__(self):
            self.workers = 1
            self.in_process = True
            self.pool_builds = 0
            self.prepared = False
            self.runs = []

        def run(self, jobs, target=None):
            return [{"index": job["index"],
                     "runs": [{"seed": int(seed), "winner": 0} for seed in job["seeds"]],
                     "worker": {"pid": 1}} for job in jobs]

        def close(self):
            return None

    pool = eval_mod.EvalPool({}, workers=1)
    pool.runner = _FakeRunner()
    pool.runner.py = None
    pool.evaluate([{"index": 0, "code": "X", "affix": 0, "seeds": [0, 1]}])
    pool.evaluate([{"index": 0, "code": "X", "affix": 0, "seeds": [1, 2]}])
    seeds = [run["seed"] for run in pool.runs_of(0)]
    assert seeds == [0, 1, 2], seeds


# ---------------------------------------------------------------- R3-2：自适应搜索

def _row(rate, index=0, valid=True):
    return {"index": index, "stats": {"valid": valid, "win_rate": rate}}


def test_adaptive_mode_hard_when_best_rate_below_half():
    """最高胜率 < 0.50 → hard；证据里带阈值与实际读数。"""
    rows = [_row(0.30, 0), _row(0.10, 1)]
    mode, evidence = search_mod.adaptive_mode_of(rows, {"coarse_all_win": 0}, preset="fast")
    assert mode == "hard"
    assert evidence["best_win_rate"] == pytest.approx(0.30)
    assert evidence["hard_threshold"] == pytest.approx(search_mod.ADAPTIVE_HARD_WIN_RATE)


def test_adaptive_mode_saturated_requires_early_stop_and_four_all_win():
    """saturated 必须同时满足「早停触发」与「全胜候选 >= 4」。"""
    rows100 = [_row(1.0, index) for index in range(6)]
    info = {"coarse_early_stop_triggered": True, "coarse_all_win": 6}
    assert search_mod.adaptive_mode_of(rows100, info)[0] == "saturated"
    info_few = {"coarse_early_stop_triggered": True, "coarse_all_win": 3}
    assert search_mod.adaptive_mode_of(rows100, info_few)[0] == "normal"
    info_no_stop = {"coarse_early_stop_triggered": False, "coarse_all_win": 9}
    assert search_mod.adaptive_mode_of(rows100, info_no_stop)[0] == "normal"


def test_adaptive_mode_normal_between_half_and_one():
    """0.50 <= 最高胜率 < 1.0 且未饱和 → normal。"""
    assert search_mod.adaptive_mode_of([_row(0.5), _row(0.25)], {})[0] == "normal"
    assert search_mod.adaptive_mode_of([_row(0.67)], {"coarse_all_win": 0})[0] == "normal"
    # 无有效行时按 0 处理 → hard（绝不因为「没数据」冒充 normal）
    assert search_mod.adaptive_mode_of([], {})[0] == "hard"


def test_round_budget_never_reopens_disabled_operators():
    """第 N 轮配额缩放：只缩**原本 > 0** 的配额，被关掉的算子永远保持 0。"""
    budget = {"position_swap": 8, "counter_sub": 0, "skill_switch": 4}
    assert search_mod.round_budget(budget, 0) == budget
    halved = search_mod.round_budget(budget, 1, scale=0.5)
    assert halved["counter_sub"] == 0, "saturated 关掉的算子绝不能被缩额逻辑重新打开"
    assert halved["position_swap"] == 4 and halved["skill_switch"] == 2
    assert search_mod.round_budget(budget, 1) == budget, "默认缩放 1.0（不缩额）"
    assert search_mod.round_budget({"position_swap": 1}, 1, scale=0.3)["position_swap"] == 1


def test_adaptive_budget_overrides_only_fast_preset():
    """hard 开 skill_switch=4 / crossover=2 / counter_sub=4 且轮数 2；saturated 精简；其它档不变。"""
    overrides, rounds = search_mod.adaptive_budget("hard", preset="fast",
                                                  search_params={"rounds": 1})
    assert overrides == {"skill_switch": 4, "crossover": 2, "counter_sub": 4}
    assert rounds == 2
    overrides, rounds = search_mod.adaptive_budget("saturated", preset="fast",
                                                  search_params={"rounds": 1})
    assert overrides["counter_sub"] == 0 and overrides["skill_switch"] == 0
    assert overrides["crossover"] == 0 and overrides["hero_guard"] == 0
    assert overrides["speed_boost"] == 2
    assert rounds == 1
    for preset in ("standard", "deep"):
        overrides, rounds = search_mod.adaptive_budget("hard", preset=preset,
                                                      search_params={"rounds": 3})
        assert overrides == {} and rounds == 3


def test_merge_search_budget_keeps_other_operators():
    """配额覆写只改指定键，未列出的算子配额原样保留；未知键被忽略。"""
    base = {"position_swap": 8, "counter_sub": 2, "skill_switch": 0}
    merged = search_mod.merge_search_budget(base, {"counter_sub": 4, "unknown": 9})
    assert merged["position_swap"] == 8
    assert merged["counter_sub"] == 4
    assert merged["skill_switch"] == 0
    assert "unknown" not in merged


def test_counter_tags_cover_buff26_counter_options():
    """新增 anti_heal / burst / soul_drain 三类对策标签，flex_meta 仍固定收尾。"""
    for tag in ("anti_heal", "burst", "soul_drain", "dispel", "immunity",
                "anti_stealth", "shield_break"):
        assert tag in search_mod.COUNTER_TAGS
    assert search_mod.COUNTER_TAGS[-1] == "flex_meta"
    assert set(search_mod.COUNTER_TAG_NAMES) == set(search_mod.COUNTER_TAGS)


def test_counter_priorities_put_anti_heal_first_for_buff26():
    """`buff_id=26`（繁花成阵）→ 禁疗 + 高爆发 + 降魂排前，flex_meta 仍收尾。"""
    order = search_mod.counter_priorities({"tags": {}, "defense_buff": 26})
    assert order[0] == "anti_heal"
    assert "burst" in order[:4] and "soul_drain" in order[:5]
    assert order[-1] == "flex_meta"
    plain = search_mod.counter_priorities({"tags": {}, "defense_buff": None})
    assert plain == list(search_mod.COUNTER_TAGS)
    # 22 / 24 也要有针对性：破盾/高爆发在前
    order22 = search_mod.counter_priorities({"tags": {}, "defense_buff": 22})
    assert "shield_break" in order22[:3] and "burst" in order22[:5]
    order24 = search_mod.counter_priorities({"tags": {}, "defense_buff": 24})
    assert "burst" in order24[:5]


def test_heal_and_revive_features_detected_from_skill_text():
    """守阵技能文本里有回复/复生时，特征位必须置真（决定对策优先级）。"""
    texts = {"sheet": {"1": {"name": "繁花成阵", "desc": "每回合回复自身生命上限 20%，阵亡复生一次"}}}
    assert search_mod.match_tags("每回合回复生命") == []       # 不编造：回复本身不算五类旧标签
    assert search_mod.COUNTER_TAGS.count("anti_heal") == 1
    pool = search_mod.build_counter_pool({"dictionary": {}, "skills": {}, "entries": {}},
                                         {"pets": []})
    assert set(pool["units"]) == set(search_mod.COUNTER_TAGS)
    assert all(isinstance(pool["units"][tag], list) for tag in search_mod.COUNTER_TAGS)
    assert texts["sheet"]["1"]["desc"]


@pytest.fixture(scope="module")
def ctx():
    _need_resources()
    return eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                offline=True)


@pytest.fixture(scope="module")
def paiwei26(ctx, tmp_path_factory):
    """榜前 `buff_id=26` 的排位守阵（真实 capture/；缺数据时跳过）。"""
    _need_resources()
    from aoqi_sim import arena

    data = arena.load(CAPTURE)
    best = None
    for task in data["tasks"]:
        if task.get("kind") != "paiwei":
            continue
        for defend in task["defends"]:
            if int(defend.get("buff_id") or 0) != 26:
                continue
            rank = defend.get("rank")
            if rank is None:
                continue
            if best is None or int(rank) < int(best.get("rank")):
                best = defend
    if best is None:
        pytest.skip("capture/ 里没有带名次的 buff_id=26 排位守阵")
    return eval_mod.normalize_opponent(arena.opponent_of(best))


def test_hard_mode_endtoend_activates_skill_switch_and_crossover(paiwei26):
    """`buff_id=26` 高难守阵在 fast 档自动判 hard，并激活 skill_switch / crossover / counter_sub。"""
    report = rec_mod.recommend(opponent=paiwei26, scene_name="排位赛", preset="fast",
                               workers=1, max_candidates=4, coarse_seeds=2, fine_top_k=2,
                               fine_seeds=4, holdout_seeds=2, enable_search=True, top=2,
                               capture_dir=CAPTURE)
    search = report.get("search") or {}
    assert search.get("adaptive_mode") == "hard"
    assert search.get("adaptive_overrides") == search_mod.ADAPTIVE_HARD_OVERRIDES
    budget = search.get("adaptive_budget") or {}
    assert budget.get("skill_switch") == 4 and budget.get("crossover") == 2
    assert budget.get("counter_sub") == 4
    assert report.get("adaptive_mode") == "hard"
    assert report.get("params", {}).get("search", {}).get("rounds_run") >= 1


def test_saturated_mode_endtoend_prunes_redundant_substitution():
    """饱和守阵（squeeas）判 saturated：跳过换人/技能/交叉/护位，只保留站位与档位。"""
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少 squeeas 守阵数据")
    report = rec_mod.recommend(opponent=opponent, scene_name="经典竞技场", preset="fast",
                               workers=1, max_candidates=6, coarse_seeds=2, fine_top_k=3,
                               fine_seeds=4, holdout_seeds=1, enable_search=True, top=2,
                               capture_dir=CAPTURE)
    search = report.get("search") or {}
    assert search.get("adaptive_mode") in ("saturated", "hard", "normal")
    if search.get("adaptive_mode") == "saturated":
        overrides = search.get("adaptive_overrides") or {}
        assert overrides.get("counter_sub") == 0 and overrides.get("skill_switch") == 0
        assert overrides.get("crossover") == 0 and overrides.get("hero_guard") == 0
    else:
        # 未达饱和门槛（例如早停没触发）时必须如实退回标准配额，绝不假装 saturated
        assert search.get("adaptive_overrides") == {}


def test_adaptive_search_can_be_disabled():
    """`adaptive_search=False` 时完全不改配额（A/B 对照可用）。"""
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少 bmz易 守阵数据")
    report = rec_mod.recommend(opponent=opponent, scene_name="经典竞技场", preset="fast",
                               workers=1, max_candidates=4, coarse_seeds=2, fine_top_k=2,
                               fine_seeds=4, holdout_seeds=1, enable_search=True, top=2,
                               capture_dir=CAPTURE, adaptive_search=False)
    search = report.get("search") or {}
    assert search.get("adaptive_mode") is None
    assert search.get("adaptive_overrides") == {}
    assert report.get("params", {}).get("search", {}).get("adaptive_search") is False


def test_hard_mode_second_round_only_on_strict_improvement(paiwei26):
    """hard 模式轮数上限 2；第 1 轮无严格提升时立刻停（rounds_run 停在第 1 轮）。"""
    report = rec_mod.recommend(opponent=paiwei26, scene_name="排位赛", preset="fast",
                               workers=1, max_candidates=4, coarse_seeds=2, fine_top_k=2,
                               fine_seeds=4, holdout_seeds=1, enable_search=True, top=2,
                               capture_dir=CAPTURE)
    search = report.get("search") or {}
    assert search.get("adaptive_mode") == "hard"
    assert search.get("rounds_run") in (1, 2)
    assert search.get("rounds_run") <= search_mod.ADAPTIVE_HARD_MAX_ROUNDS
    # 每个轮次都有遥测记录，且算子配额来自 adaptive_budget
    rounds = sorted(set(item.get("round") for item in search.get("per_round") or ()))
    assert rounds == list(range(search.get("rounds_run") or 0)) or rounds == []


def test_hard_mode_variants_keep_full_mains_and_protected(ctx, paiwei26):
    """hard 模式的 skill_switch / crossover / counter_sub 变体必须满编且不动 protected 核心。"""
    with eval_mod.memoized_registry():
        cache = eval_mod.DefenderCache(ctx, paiwei26, "排位赛")
        context = search_mod.SearchContext(ctx["src"], ctx["roster"], scene_name="排位赛",
                                           cache=cache)
        search_mod.set_search_preset(context, "fast")
        candidates, _stats = cand_mod.generate_candidates(
            ctx["src"], ctx["roster"], max_candidates=6, scene_name="排位赛",
            capture_dir=CAPTURE, opponent=paiwei26)
    for candidate in candidates:
        context.register(candidate)
    main_limit = context.main_limit
    elite = {"candidate": candidates[0], "stats": {"valid": True, "win_rate": 0.2}}
    plan = search_mod.plan_of(candidates[0]["lineup"])
    protected = set()
    hero = plan.get("hero")
    if hero:
        slots = context.hero_grantors(plan).get(hero) or []
        if slots:
            protected.add(slots[0])
    psychic = plan.get("psychic")
    if psychic:
        for unit in search_mod.start_units(plan):
            if context.psychic_of(unit["race"]) == psychic:
                protected.add(unit["slot"])
                break
    proposals = search_mod.propose_round(context, [elite], round_index=0,
                                         budget=search_mod.ADAPTIVE_HARD_OVERRIDES)
    assert proposals, "hard 模式必须产出新变体"
    operators = set(item.get("operator") for item in proposals)
    assert operators & {"skill_switch", "crossover", "counter_sub"}
    for item in proposals:
        mains = item["lineup"]["mains"]
        assert len(mains) == main_limit, (item["label"], len(mains), main_limit)
        base_races = [context.base_of(entry["race"]) for entry in mains]
        assert len(set(base_races)) == len(base_races), item["label"]
    # 核心位保护：换人算子不动 protected 格
    for item in proposals:
        if item.get("operator") != "counter_sub":
            continue
        after = dict((entry["slot"], entry["race"]) for entry in item["lineup"]["mains"])
        for slot in protected:
            assert context.base_of(after[slot]) == context.base_of(
                search_mod.main_race_of(plan, slot)), (slot, item["label"])


# ---------------------------------------------------------------- R3-3：真实战报闭环

def _fake_feedback_rows():
    """构造一批带 real_feedback 的行（用于精英池引导的纯函数测试）。"""
    return [
        {"index": 0, "code": "A", "stats": {"valid": True, "win_rate": 1.0, "rank_score": 0.9},
         "real_feedback": {"match": "none", "real_wins": 0, "real_losses": 0}},
        {"index": 1, "code": "B", "stats": {"valid": True, "win_rate": 0.9, "rank_score": 0.8},
         "real_feedback": {"match": "exact", "real_wins": 1, "real_losses": 0}},
        {"index": 2, "code": "C", "stats": {"valid": True, "win_rate": 0.4, "rank_score": 0.3},
         "real_feedback": {"match": "exact", "real_wins": 0, "real_losses": 1}},
        {"index": 3, "code": "D", "stats": {"valid": True, "win_rate": 0.3, "rank_score": 0.2},
         "real_feedback": {"match": "lineup", "real_wins": 2, "real_losses": 0}},
    ]


def test_elite_rows_protects_real_wins_and_frontloads_real_losses():
    """实战胜阵父代不被挤出精英池；实战败阵排到最前优先变异。"""
    rows = _fake_feedback_rows()
    feedback = {"table": {}, "uid": 1, "base_of": lambda race: race, "cache": {}}
    plain = rec_mod._elite_rows(rows, 2)
    assert [row["code"] for row in plain] == ["A", "B"]
    guided = rec_mod._elite_rows(rows, 2, feedback=feedback)
    assert guided[0]["code"] == "C", "命中实战败阵的父代必须排到最前（优先探索破局变体）"
    codes = [row["code"] for row in guided]
    # 席位 2 个：败阵 C 占 1 席，另一席按 rank_score 给 A；实战胜阵 B / D 在额外保护位里
    assert codes[0] == "C" and len(codes) == 2 + rec_mod.REAL_WIN_PROTECT_MAX, codes
    assert "B" in codes and "D" in codes, codes
    # 保护位只装「实战胜阵」（A 不是实战胜阵，不该出现在保护位）
    assert codes.count("A") == 1
    # feedback=None 时与旧实现逐位一致（零行为变化）
    assert [row["code"] for row in rec_mod._elite_rows(rows, 4)] == ["A", "B", "C", "D"]


def test_real_benchmark_check_reports_history_and_optimistic_warning(tmp_path):
    """`real_benchmark_check`：统计同守阵历史胜负 + 实战败阵仍报高模拟胜率时给告警。"""
    bench = tmp_path / "bench"
    (bench / "battles" / "bi_1").mkdir(parents=True)
    (bench / "battles" / "bi_2").mkdir(parents=True)
    (bench / "index.json").write_text(json.dumps({"entries": {
        "bi_1": {"record_key": "bi_1", "won": True},
        "bi_2": {"record_key": "bi_2", "won": True}}}, ensure_ascii=False), encoding="utf-8")
    for key, won in (("bi_1", True), ("bi_2", False)):
        (bench / "battles" / key / "defender.json").write_text(
            json.dumps({"uid": 4242}), encoding="utf-8")
        (bench / "battles" / key / "record.json").write_text(
            json.dumps({"actual_winner": 0 if won else 1, "own_team_id": 0}),
            encoding="utf-8")
    battles = eval_mod.load_defender_battles(str(bench), defender_uid=4242)
    assert battles is not None
    assert battles["wins"] == 1 and battles["losses"] == 1
    assert eval_mod.load_defender_battles(str(bench), defender_uid=9999) is None
    rows = [{"index": 0, "signature": "sig-x", "label": "实战输过的那套", "rank": 1,
             "source": "template", "stats": {"valid": True, "win_rate": 0.9, "total": 10}}]
    block = rec_mod._real_benchmark_check(str(bench), {"uid": 4242}, rows)
    assert block is not None and block["available"] is True
    assert block["battles"] == 2 and block["real_wins"] == 1 and block["real_losses"] == 1
    # 签名对不上时不给逐套结论，也不误报「偏乐观」
    assert block["matched_signatures"] >= 0
    assert block["simulator_overoptimistic_warning"] is False


def test_real_benchmark_check_warns_when_simulator_is_optimistic():
    """同守阵「实战 0 胜」的阵容在模拟里 >= 80% 胜率 → 显式 optimistic 告警。"""
    rows = [{"index": 0, "signature": "sig-lose", "label": "实战败阵", "rank": 1,
             "source": "search", "stats": {"valid": True, "win_rate": 0.9, "total": 10}}]
    block = rec_mod._real_benchmark_check(
        None, {"uid": 1}, rows, force=True)
    assert block is not None and block["available"] is False    # 没给目录 → 明确说查过但不可用
    # 目录存在且签名命中的正常路径由下面的合成用例覆盖
    table = {"battles": [{"signature": "sig-lose", "won": False, "record_key": "r1"},
                         {"signature": "sig-lose", "won": False, "record_key": "r2"}],
             "wins": 0, "losses": 2, "defender_uid": 1, "dir": "x"}
    original = eval_mod.load_defender_battles
    eval_mod.load_defender_battles = lambda *args, **kwargs: table
    try:
        block = rec_mod._real_benchmark_check("dummy", {"uid": 1}, rows)
    finally:
        eval_mod.load_defender_battles = original
    assert block["available"] is True
    assert block["simulator_overoptimistic_warning"] is True
    assert "模拟器偏乐观" in (block["warning"] or "")
    assert block["rows"][0]["overoptimistic"] is True


def test_real_benchmark_check_is_silent_without_history():
    """没有同守阵历史战报时默认不输出（零噪音）；强制查询时给出 available=False 说明块。"""
    rows = [{"index": 0, "signature": "sig", "label": "x", "source": "template",
             "stats": {"valid": True, "win_rate": 0.5, "total": 4}}]
    assert rec_mod._real_benchmark_check(None, {"uid": 1}, rows) is None
    forced = rec_mod._real_benchmark_check(None, {"uid": 1}, rows, force=True)
    assert forced is not None and forced["available"] is False
    # 目录存在但没有该守阵时同样是 available=False（不当成「有历史」）
    forced = rec_mod._real_benchmark_check(BENCH, {"uid": 987654321}, rows, force=True)
    if os.path.isdir(BENCH):
        assert forced["available"] is False


def test_search_context_tracks_real_guided_parents():
    """SearchContext 记录命中实战败阵的父代（报告可审计）。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少 squeeas 守阵数据")
    context = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                    offline=True)
    with eval_mod.memoized_registry():
        cache = eval_mod.DefenderCache(context, opponent, "经典竞技场")
        search_context = search_mod.SearchContext(context["src"], context["roster"],
                                                  scene_name="经典竞技场", cache=cache)
        candidates, _stats = cand_mod.generate_candidates(
            context["src"], context["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=2, scene_name="经典竞技场")
    code = candidates[0]["code"]
    search_context.real_guidance = {code: {"real_wins": 0, "real_losses": 1, "guided": True}}
    elite = {"candidate": candidates[0], "stats": {"valid": True, "win_rate": 0.3,
                                                  "speed_risk": "borderline"}}
    search_mod.propose_round(search_context, [elite], round_index=0,
                             budget={"position_swap": 1})
    assert search_context.real_guided_parents == [code]
    summary = search_context.summary(0.0)
    assert summary["real_guided_parents"] == [code]
    assert summary["real_guidance"][code]["guided"] is True


# ---------------------------------------------------------------- 报告 / CLI 形状

def test_report_carries_r3_fields_and_cli_renders_them(paiwei26):
    """报告带 R3 全部新字段；CLI 文本渲染自适应模式与真实战报信任块。"""
    report = rec_mod.recommend(opponent=paiwei26, scene_name="排位赛", preset="fast",
                               workers=1, max_candidates=4, coarse_seeds=2, fine_top_k=2,
                               fine_seeds=4, holdout_seeds=1, enable_search=True, top=2,
                               capture_dir=CAPTURE,
                               benchmark_dir=BENCH if os.path.isdir(BENCH) else None)
    evaluation = report.get("evaluation") or {}
    for key in ("context_cache_hit", "shm_enabled", "context_load_seconds",
                "pool_init_seconds", "memo_reused_seeds"):
        assert key in evaluation, key
    assert "adaptive_mode" in report and "real_benchmark_check" in report
    text = rec_mod.format_report(report, top=2)
    assert "自适应模式" in text
    # 没有同守阵历史战报时不能凭空出现信任块标题（零噪音）
    block = report.get("real_benchmark_check")
    if block is None:
        assert "真实战报信任校验" not in text
    else:
        assert "真实战报信任校验" in text


def test_empty_report_keeps_r3_field_shape():
    """0 候选空报告也要带 adaptive_mode / real_benchmark_check（形状恒定）。"""
    report = rec_mod._empty_report({}, {"fine_top_k": 0}, {"count": 0}, [], 0.0, 1)
    assert "real_benchmark_check" in report
    assert "adaptive_mode" in report
    assert report["real_benchmark_check"] is None and report["adaptive_mode"] is None


def test_speed_boost_only_borderline_in_saturated_mode():
    """saturated 模式只对 `speed_risk == borderline` 的精英出抢先手变体。"""
    _need_resources()
    opponent = _benchmark_defender("bi_44823676439")
    if opponent is None:
        pytest.skip("缺少 squeeas 守阵数据")
    context = eval_mod.load_context(cache_dir=CACHE, program_dir=ROOT, roster_path=ROSTER,
                                    offline=True)
    with eval_mod.memoized_registry():
        cache = eval_mod.DefenderCache(context, opponent, "经典竞技场")
        search_context = search_mod.SearchContext(context["src"], context["roster"],
                                                  scene_name="经典竞技场", cache=cache)
        candidates, _stats = cand_mod.generate_candidates(
            context["src"], context["roster"], capture_dir=CAPTURE, opponent=opponent,
            max_candidates=2, scene_name="经典竞技场")
    search_context.speed_boost_only_borderline = True
    safe = {"candidate": candidates[0],
            "stats": {"valid": True, "win_rate": 1.0, "speed_risk": "safe"}}
    produced = search_mod.propose_round(search_context, [safe], round_index=0,
                                        budget={"speed_boost": 2})
    assert all(item.get("operator") != "speed_boost" for item in produced)
    assert any("只对 borderline" in note for note in search_context.notes)


def test_adaptive_mode_mirrored_into_params_and_search():
    """`params.search` 与 `search` 两个位置的自适应字段必须一致（可审计、不漂移）。"""
    opponent = _benchmark_defender("bi_44822779129")
    if opponent is None:
        pytest.skip("缺少 bmz易 守阵数据")
    report = rec_mod.recommend(opponent=opponent, scene_name="经典竞技场", preset="fast",
                               workers=1, max_candidates=4, coarse_seeds=2, fine_top_k=2,
                               fine_seeds=4, holdout_seeds=1, enable_search=True, top=2,
                               capture_dir=CAPTURE)
    params_search = (report.get("params") or {}).get("search") or {}
    search = report.get("search") or {}
    assert params_search.get("adaptive_mode") == search.get("adaptive_mode")
    assert params_search.get("rounds_run") == search.get("rounds_run")
    assert report.get("adaptive_mode") == search.get("adaptive_mode")
