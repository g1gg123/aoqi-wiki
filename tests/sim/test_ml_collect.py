# -*- coding: utf-8 -*-
"""D1a 采集器验收：CLI 参数、攻方混合池、守阵分组、worker 跑批与端到端冒烟。"""
import json
import os
import shutil
import time
import uuid

import numpy as np
import pytest

from aoqi_sim import recommend_eval
from aoqi_sim.ml import dataset as D
from aoqi_sim.ml import features as F
from aoqi_sim.solver.genome import LineupGenome

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAPTURE_DIR = os.path.join(ROOT, "capture")
ROSTER_JSON = os.path.join(ROOT, "output", "roster.json")


@pytest.fixture(scope="module")
def collect_mod():
    """tools/ml_collect.py（以真实模块名 ml_collect 导入）。

    多进程用 spawn：子进程要按模块名重新 import 才能反序列化 worker_init，所以这里必须
    走正常的 sys.path 导入（用 importlib.util.spec_from_file_location 造出来的假模块名
    在子进程里 import 不到，会直接 PicklingError）。
    """
    import importlib
    import sys

    tools_dir = os.path.join(ROOT, "tools")
    assert os.path.isfile(os.path.join(tools_dir, "ml_collect.py")), "缺少 tools/ml_collect.py"
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    module = importlib.import_module("ml_collect")
    assert os.path.abspath(module.__file__) == os.path.abspath(
        os.path.join(tools_dir, "ml_collect.py"))
    return module


@pytest.fixture(scope="module")
def context():
    if not os.path.isfile(ROSTER_JSON):
        pytest.skip("缺少 output/roster.json")
    if not os.path.isdir(CAPTURE_DIR):
        pytest.skip("缺少 capture/ 目录")
    # 2026-12-08（D3a-fix）：**用 reuse=True 复用进程级只读资源**。
    # 官方资源解析 + 背包读入一份就占 300 MB 量级；本文件里多个用例都要 context，
    # 每处 `reuse=False` 都会再加载一整份 SWF 字典（几份并行就吃掉一个 GB）。
    # 只有真正要验证「非缓存加载路径」时才该用 reuse=False。
    ctx = recommend_eval.load_context(reuse=True, log=lambda *_a, **_k: None)
    ctx = dict(ctx)
    ctx["capture_dir"] = CAPTURE_DIR
    return ctx


# ---------------------------------------------------------------- 1. CLI / 参数

def test_cli_parser_defaults(collect_mod):
    """默认参数与安全口径一致：workers=8、seeds 1/3、holdout 0.15、batch 1000。"""
    parser = collect_mod.build_parser()
    args = parser.parse_args([])
    assert args.out_dir is None
    assert args.category == "sim_rollouts"
    # 2026-12-08（D3a-fix）：默认并发从 16 下调到 8。旧默认在 31.65 GB 机器上
    # 叠加 184 条守阵缓存会把内存吃光（详见 ml_collect.DEFENDER_CACHE_MAX 注释）。
    assert args.workers == 8
    assert args.seeds_train == 1
    assert args.seeds_holdout == 3
    assert args.holdout_defender_ratio == 0.15
    assert args.batch_size == 1000
    assert args.target_samples == 2000
    assert args.partition is None
    assert args.must_include_species == ""
    assert args.virtual_species == ""
    assert args.resume is False
    assert args.import_real is False
    parsed = parser.parse_args(["--workers", "4", "--target-samples", "60",
                                "--out-dir", "tmp/x", "--import-real",
                                "--must-include-species", "7740,7722",
                                "--virtual-species", "7692",
                                "--category", "friday_probes"])
    assert parsed.workers == 4 and parsed.target_samples == 60
    assert parsed.import_real is True
    assert parsed.category == "friday_probes"
    assert collect_mod._int_list(parsed.must_include_species) == [7740, 7722]
    assert collect_mod._int_list(parsed.virtual_species) == [7692]
    assert collect_mod._int_list("") == []
    assert collect_mod._int_list("7740，7722") == [7740, 7722]


def test_cli_rejects_unknown_category(collect_mod):
    """非法 category 由 argparse 拦下（不进入采集流程）。"""
    parser = collect_mod.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--category", "bogus"])


# ---------------------------------------------------------------- 2. 守阵池与分组

def test_load_defenders_and_split(collect_mod, context):
    """守阵池去重、按 defender_hash 分组；train/holdout 交集为空。"""
    defenders = collect_mod.load_defenders(context, limit=30, log=lambda *_a: None)
    if not defenders:
        pytest.skip("capture/ 里没有可用守阵")
    hashes = [item["hash"] for item in defenders]
    assert len(hashes) == len(set(hashes)), "守阵池必须按 defender_hash 去重"
    for item in defenders:
        assert len(item["hash"]) == 16
        assert item["defender"].get("cf")
        assert item["scene"] in ("排位赛", "经典竞技场", "传奇竞技场")
    train, holdout = collect_mod.split_defenders(defenders, holdout_ratio=0.2, seed=42)
    assert train and holdout
    assert not (set(item["hash"] for item in train) &
                set(item["hash"] for item in holdout))
    assert len(train) + len(holdout) == len(defenders)
    # 单条守阵时全给 train（不制造空 holdout）
    only_train, only_hold = collect_mod.split_defenders(defenders[:1], holdout_ratio=0.2)
    assert len(only_train) == 1 and only_hold == []
    # 场景过滤
    paiwei = collect_mod.load_defenders(context, scene="排位赛", limit=5,
                                        log=lambda *_a: None)
    assert all(item["scene"] == "排位赛" for item in paiwei)


# ---------------------------------------------------------------- 3. 攻方混合池

def test_attacker_pool_is_legal_and_diverse(collect_mod, context):
    """混合攻方池：三档配比、全部合法、签名唯一、覆盖不同攻阵强度。"""
    pool, stats = collect_mod.build_attacker_pool(
        context, scene_name="经典竞技场", pool_size=30, seed=42, log=lambda *_a: None)
    assert pool, "攻方候选池不能为空"
    assert stats["unique"] == stats["legal"] + stats["rejected"]
    assert stats["rejected"] >= 0
    assert len(pool) == stats["legal"]
    signatures = [genome.signature() for genome in pool]
    assert len(signatures) == len(set(signatures)), "候选池必须去重"
    assert stats["elite"] > 0 and stats["sampled"] > 0 and stats["mid"] > 0
    # 三档都真实贡献了合法候选
    assert stats["legal"] >= 3
    # 每套都能生成合法阵型代码
    from aoqi_sim.solver.constraints import CachedValidator
    from aoqi_sim.solver.runner import code_of_genome
    from aoqi_sim.solver.genome import RosterMap
    mapping = RosterMap(context["roster"], context["src"])
    with CachedValidator(context["src"], context["roster"], mode=None) as validator:
        for genome in pool:
            code = code_of_genome(genome, context["roster"], context["src"], mapping=mapping)
            assert code.endswith("LEGEND")
            assert not validator.errors(code), "候选池里不能有非法阵型"


def test_attacker_pool_is_deterministic(collect_mod, context):
    """同种子同参数 -> 同一个候选池（可复现）。"""
    first, _stats1 = collect_mod.build_attacker_pool(
        context, scene_name="经典竞技场", pool_size=12, seed=7, log=lambda *_a: None)
    second, _stats2 = collect_mod.build_attacker_pool(
        context, scene_name="经典竞技场", pool_size=12, seed=7, log=lambda *_a: None)
    assert [item.signature() for item in first] == [item.signature() for item in second]


def test_pool_mix_ratio(collect_mod):
    """三档配比常量符合任务书（40/40/20）。"""
    assert collect_mod.POOL_MIX == (0.40, 0.40, 0.20)
    assert abs(sum(collect_mod.POOL_MIX) - 1.0) < 1e-9
    assert collect_mod.TASK_CHUNK > 0


def test_resolve_pool_size_scales_beyond_160(collect_mod):
    """攻方池规模不再硬卡 160：2.2 万样本时必须能摊到远超 160 套。"""
    # 保留旧行为的上限语义：小目标仍给保底 24
    assert collect_mod.resolve_pool_size(60, 7) == collect_mod.POOL_MIN_SIZE
    # 2.2 万样本 / 100 条守阵 = 220 套/守阵 x 1.35 -> 297；旧的 min(160, ...) 会截成 160
    assert collect_mod.resolve_pool_size(22000, 100) == 297
    assert collect_mod.resolve_pool_size(22000, 100) > 160
    # 显式请求值优先
    assert collect_mod.resolve_pool_size(22000, 100, requested=42) == 42
    # 上限只做防爆保护，不参与常态截断
    assert collect_mod.resolve_pool_size(10 ** 7, 1) == collect_mod.POOL_SIZE_CEILING


# ---------------------------------------------------------------- 4. worker 跑批

def _scratch_dir(name):
    """临时目录一律落 D 盘仓库 tmp/（C 盘红线：不让 pytest 的 tmp_path 写 C 盘）。

    目录名带上进程号与随机后缀：多份测试（或并行会话）同时跑时各用各的目录，
    否则一方 rmtree 会把另一方刚写好的 Parquet 一起删掉（实测过这种假失败）。
    """
    unique = "%s-%d-%s" % (name, os.getpid(), uuid.uuid4().hex[:8])
    path = os.path.join(ROOT, "tmp", "ml_test_scratch", unique)
    os.makedirs(path, exist_ok=True)
    return path


def test_worker_runs_and_produces_clean_records(collect_mod, context):
    """worker 端到端：守阵装配 -> 仿真 -> 特征 -> 记录字段齐全且无 NaN。"""
    defenders = collect_mod.load_defenders(context, limit=2, log=lambda *_a: None)
    if not defenders:
        pytest.skip("capture/ 里没有可用守阵")
    train, _holdout = collect_mod.split_defenders(defenders, holdout_ratio=0.0)
    pool, _stats = collect_mod.build_attacker_pool(
        context, scene_name=train[0]["scene"], pool_size=4, seed=3, log=lambda *_a: None)
    payload = [{"hash": item["hash"], "defender": item["defender"], "scene": item["scene"],
                "buff_id": item.get("buff_id")} for item in train]
    config = {"source_type": "sim", "engine_tag": "unit-test", "week_tag": "2026-12-W2"}
    collect_mod.worker_init(config, collect_mod._context_payload(context), payload)
    jobs = collect_mod._build_jobs(train[:1], pool[:2], (0, 1), "2026-12-W2")
    assert len(jobs) == 1
    reply = collect_mod.worker_run(jobs[0])
    assert reply["battles"] == 4, (
        "2 套攻方 x 2 颗种子，实际 %d；失败原因=%s" % (reply["battles"],
                                                 reply["failures"][:5]))
    assert not reply["failures"], reply["failures"][:3]
    records = reply["records"]
    assert len(records) == 2
    for record in records:
        # buff_id 只对排位守阵有值（竞技场没有「防御之力」这个概念），允许为 None
        for name in ("attacker_code", "attacker_sig", "defender_hash", "scene",
                     "seeds_count", "win_rate", "runaway_rate", "unsupported_avg",
                     "source_type", "week_tag", "species_ids_json"):
            assert record.get(name) is not None, name
        if record["scene"] == "排位赛":
            assert record.get("buff_id") is not None, "排位守阵必须记录防御之力"
        else:
            assert record.get("buff_id") is None, "竞技场守阵不应伪造防御之力"
        assert record["source_type"] == "sim"
        assert record["sim_engine_version"] == "unit-test"
        assert record["seeds_count"] == 2
        assert 0.0 <= record["win_rate"] <= 1.0
        assert record["scene"] == train[0]["scene"]
        assert json.loads(record["species_ids_json"]), "攻方本体列表不能为空"
        # 记录可直接进经验池（normalize + schema 校验）
        normalized = D.normalize_record(dict(record, week_tag="2026-12-W2"))
        assert normalized["defender_json_ref"].startswith("defenders_index.json#")


def test_worker_defender_cache_is_lazy_and_bounded(collect_mod, context):
    """守阵缓存必须「懒加载 + LRU 封顶」：这是「跑测试爆内存闪退」的核心修复。

    2026-12-08（D3a-fix）之前的行为：`worker_init` 为 defenders_payload 里的**每一条**
    守阵都建 `recommend_eval.DefenderCache`。184 条守阵 x 14 workers 就是十几 GB，
    31.65 GB 的机器在跑全量 ML 单测时直接闪退。现在 init 只存元数据，真正装配推迟到
    第一次用到，并且单进程只留 `DEFENDER_CACHE_MAX`（默认 4）条。

    本用例同时核验三件事：① init 后缓存为空；② 连续访问多于上限的守阵后，缓存大小
    严格 <= 上限；③ 重复访问同一守阵命中缓存、不再重建。
    """
    limit = int(collect_mod.DEFENDER_CACHE_MAX)
    assert 1 <= limit <= 8, "LRU 上限应当是个小而具体的数（实测 4 就够）"
    defenders = collect_mod.load_defenders(context, limit=limit + 3, log=lambda *_a: None)
    if len(defenders) < limit + 1:
        pytest.skip("capture/ 里的可用守阵不足 %d 条" % (limit + 1,))
    payload = [{"hash": item["hash"], "defender": item["defender"],
                "scene": item["scene"], "buff_id": item.get("buff_id")}
               for item in defenders]
    config = {"source_type": "sim", "engine_tag": "unit-test", "week_tag": "2026-12-W2"}
    collect_mod.worker_init(config, collect_mod._context_payload(context), payload)
    state = collect_mod.defender_cache_state()
    assert state["size"] == 0, "init 阶段绝不能急切构建 DefenderCache（实际 %d 条）" % (
        state["size"],)
    assert state["meta"] >= len(payload), "元数据应当全部登记下来（轻量）"
    assert state["max"] == limit
    # 依次访问 limit + 3 条守阵：缓存必须被裁到上限以内
    for item in payload:
        entry = collect_mod._defender_entry(item["hash"])
        assert "cache" in entry or "error" in entry
        assert collect_mod.defender_cache_state()["size"] <= limit, \
            "守阵缓存条数必须严格 <= %d（实际 %d）" % (
                limit, collect_mod.defender_cache_state()["size"])
    state = collect_mod.defender_cache_state()
    assert state["size"] == limit, "连续访问超过上限后应当稳定在 %d 条" % (limit,)
    assert state["evictions"] >= 3, "超出的部分必须被 LRU 淘汰（实际 %d）" % (
        state["evictions"],)
    # 重复访问最近用过的守阵：命中缓存，不重建
    builds_before = collect_mod.defender_cache_state()["builds"]
    collect_mod._defender_entry(payload[-1]["hash"])
    assert collect_mod.defender_cache_state()["builds"] == builds_before, \
        "已在缓存里的守阵不该被重建"
    assert collect_mod.defender_cache_state()["hits"] >= 1
    # 未知守阵给可读失败（不炸、不偷偷建一份空缓存）
    missing = collect_mod._defender_entry("deadbeefdeadbeef")
    assert "error" in missing


def test_summary_histogram_and_text(collect_mod):
    """统计摘要：直方图分档、runaway 丢弃计数、文本渲染。"""
    records = [{"win_rate": 0.0, "runaway_rate": 0.0, "scene": "排位赛"},
               {"win_rate": 1.0, "runaway_rate": 0.0, "scene": "排位赛"},
               {"win_rate": 0.5, "runaway_rate": 0.5, "scene": "经典竞技场"}]
    summary = collect_mod._summarize(records, [], 100, 10.0)
    assert summary["batches"] == 3
    assert summary["clean"] == 2
    assert summary["runaway_dropped"] == 1
    assert summary["throughput_battles_per_sec"] == pytest.approx(10.0)
    assert summary["win_rate_histogram"]["counts"][0] == 1
    assert summary["win_rate_histogram"]["counts"][-1] == 1
    assert summary["scene_distribution"]["排位赛"] == 2
    text = collect_mod._statistics_text(summary)
    assert "吞吐量" in text and "胜率分布" in text and "场景分布" in text



# ---------------------------------------------------------------- 5. 端到端冒烟

SMOKE_DIR = os.path.join(ROOT, "tmp", "ml_collect_smoke")


def test_safe_workers_respects_memory_budget(collect_mod):
    """workers 内存安全收敛：小内存机器必须被压下来，大内存机器按请求值执行。"""
    gib = 1024 ** 3
    # 32 GB 机器：16 workers 在预算内，原样执行
    applied, info = collect_mod.safe_workers(16, memory_bytes=32 * gib)
    assert applied == 16
    assert info["capped"] is False
    assert info["requested"] == 16 and info["applied"] == 16
    # 8 GB 机器：必须收敛，且收敛值 >= 1（绝不返回 0 导致建不出池）
    applied, info = collect_mod.safe_workers(16, memory_bytes=8 * gib)
    assert info["capped"] is True
    assert 1 <= applied < 16
    assert applied == info["allowed"]
    # 极小内存也不崩：只保证 >= 1
    applied, info = collect_mod.safe_workers(32, memory_bytes=2 * gib)
    assert applied >= 1 and info["capped"] is True
    # 探测不到物理内存时按请求值执行（不猜、不误杀）
    applied, info = collect_mod.safe_workers(12, memory_bytes=None)
    assert applied == 12
    # 常驻估算常数必须落在实测区间内（实测单 worker 边际 330~450 MB）
    assert 300 * 1024 * 1024 <= collect_mod.EST_WORKER_RSS_BYTES <= 512 * 1024 * 1024
    assert 0.4 < collect_mod.MEMORY_BUDGET_RATIO < 0.9


def test_import_real_species_lookup_is_cached(collect_mod, context):
    """真实战报归体索引只建一次：同一 src 复用同一个 SpeciesFeatureBank（曾每条战报重建）。"""
    from aoqi_sim.ml import dataset as ds_mod

    first = ds_mod._species_base_bank(context["src"])
    second = ds_mod._species_base_bank(context["src"])
    assert first is second, "同一 src 必须复用同一个归体索引（否则 55 条战报要建 55 次）"
    # 归体结果与「每次新建一份」的口径完全一致
    for race in (7740, 7692, 7558):
        assert first.base_of(race) == second.base_of(race)


def test_resume_skips_collected_pairs(collect_mod, context):
    """--resume 真的跳过已采对局（任务包必须带 scene/buff_id 才能与 DEDUPE_KEYS 对齐）。

    2026-12-08 实测过的两个坑，任何一处回归都会让 --resume 形同虚设：
    1. `_build_jobs` 不写 `scene` / `buff_id` -> 拿 None 去比真实场景名，永远不匹配；
    2. `_existing_keys` 用 `load_dataset`（跨全部分区）-> 换个周标签也会被跳过。
    """
    defenders = collect_mod.load_defenders(context, limit=4, log=lambda *_a: None)
    if not defenders:
        pytest.skip("capture/ 里没有可用守阵")
    genomes, _stats = collect_mod.build_attacker_pool(
        context, scene_name=defenders[0]["scene"], pool_size=6, seed=11, log=lambda *_a: None)
    assert genomes, "攻方候选池不能为空"
    jobs = collect_mod._build_jobs(defenders[:2], genomes[:2], (0,), "2026-50-W02")
    for job in jobs:
        assert job.get("scene") == defenders[0]["scene"], "job 必须带 scene"
        assert "buff_id" in job, "job 必须带 buff_id"
    # 同守阵同场景：已有 7 条、配额 7 -> 全部跳过
    dkey = (str(defenders[0]["hash"]), defenders[0]["scene"],
            None if defenders[0].get("buff_id") is None else int(defenders[0]["buff_id"]))
    done = set((("sig%d" % i), dkey[0], dkey[1], dkey[2]) for i in range(7))
    assert collect_mod._done_count_of_defender_job(dkey, done) == 7
    kept, dropped_jobs, dropped_pairs = collect_mod._filter_jobs_by_resume(jobs, done)
    assert dropped_jobs >= 1 and dropped_pairs >= 1
    assert all(len(job["genomes"]) <= 7 for job in kept)
    # 空集合时原样返回（不做误跳）
    same, dj, dp = collect_mod._filter_jobs_by_resume(jobs, set())
    assert len(same) == len(jobs) and dj == 0 and dp == 0


def test_end_to_end_smoke_collect(collect_mod):
    """端到端冒烟：--target-samples 60 --workers 2 + 真实战报导入，产物可读可抽特征。

    2026-12-08（D3a-fix）：workers 从 4 降到 2。冒烟只验证「多进程链路能跑通」，
    2 个进程完全够用；父进程 + 2 worker 的内存峰值约为 4 进程时的一半，
    串行跑整批 ML 单测时不会再和其它用例的峰值叠加。
    """
    if not os.path.isdir(CAPTURE_DIR) or not os.path.isfile(ROSTER_JSON):
        pytest.skip("缺少 capture/ 或 output/roster.json")
    out_dir = _scratch_dir("ml_collect_smoke")
    started = time.perf_counter()
    summary = collect_mod.collect(
        out_dir=out_dir, target_samples=60, workers=2, defender_limit=8, seed=42,
        import_real=True, log=lambda *_a, **_k: None, verbose=False)
    elapsed = time.perf_counter() - started
    assert elapsed < 600, "冒烟采集耗时 %.1f s（应 < 600 s）" % elapsed
    assert summary["jobs"] > 0
    assert summary["clean"] > 0, "冒烟必须产出有效样本"
    assert summary["battles"] > 0
    assert summary["throughput_battles_per_sec"] is not None
    assert summary["throughput_battles_per_sec"] > 0
    assert summary["runaway_dropped"] == 0, "默认引擎下不应有 runaway 污染"
    assert summary["failures"] == 0, summary["failure_samples"]
    # Parquet 非空且能被 dataset 读取（失败时把目录内容一起打出来，便于定位落盘问题）
    path = summary["path"]
    if not os.path.isfile(path):
        listing = []
        for root, _dirs, files in os.walk(out_dir):
            for name in files:
                listing.append(os.path.join(root, name))
        pytest.fail("落盘文件不存在：%s；目录内容=%s；summary=%s"
                    % (path, listing[:20], {k: summary.get(k) for k in
                                            ("written", "clean", "path", "jobs")}))
    frame = D.load_dataset(base_dir=out_dir, categories=["sim_rollouts"])
    assert len(frame) > 0
    assert list(frame.columns) == list(D.FIELD_NAMES)
    assert (frame["runaway_rate"] <= 0).all()
    assert frame["win_rate"].between(0.0, 1.0).all()
    # 真实战报同时导入
    assert summary.get("real_import"), "--import-real 应导入真实战报"
    assert summary["real_import"]["imported"] == 55
    real = D.load_dataset(base_dir=out_dir, categories=["real_pvp"])
    # 同一 (攻阵, 守阵, 场景, 防御之力) 的多场真实战报按 DEDUPE_KEYS 折叠（差额在 deduped）
    assert len(real) == summary["real_import"]["rows"] >= 50
    assert len(real) == 55 - summary["real_import"]["deduped"]
    assert not real.duplicated(subset=list(D.DEDUPE_KEYS)).any()
    # 全部记录都能转成 MatchupFeatures 与表格特征矩阵，且无 NaN
    context = recommend_eval.load_context(reuse=True, log=lambda *_a, **_k: None)
    bank = F.SpeciesFeatureBank(context["src"], context["roster"], plugins=context["plugins"])
    index = D.load_defenders_index(out_dir)
    matchups = []
    for row in frame.itertuples(index=False):
        defender = D.defender_of(row.defender_json_ref, index=index)
        matchup = F.extract_matchup_tensors(
            row.attacker_code, defender, scene=row.scene, buff_id=row.buff_id,
            bank=bank, def_side_key=row.defender_hash)
        assert matchup.atk_units.shape == (9, F.D_UNIT)
        assert np.isfinite(matchup.atk_units).all()
        assert np.isfinite(matchup.context).all()
        matchups.append(matchup)
    matrix = F.extract_tabular_batch(matchups, bank=bank)
    assert matrix.shape == (len(frame), F.D_TABULAR)
    assert np.isfinite(matrix).all()
    # 必须清理（任务书要求验证后删除冒烟目录）
    shutil.rmtree(out_dir, ignore_errors=True)
    assert not os.path.exists(out_dir)
