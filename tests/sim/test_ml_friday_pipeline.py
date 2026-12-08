# -*- coding: utf-8 -*-
"""D4a 验收（二）：周五一键发现编排（`aoqi_sim/ml/friday_pipeline.py`）。

覆盖任务书的每一条硬要求（**全部在 tmp/ 下用合成数据跑，绝不写 data/ml_datasets/**）：

1. `FridayDiscoverConfig` 的参数校验、路径解析与 `to_dict` 往返；
2. `wilson_interval` / `rating_of` 的阈值语义（T0/T1/T2/T3 + 样本不足降级）；
3. `run_batches` 的真跑行为：**严格跳过 runaway**、可增量落盘、dry_run 只算计划量；
4. `run_friday_discover` 的 dry-run 全流程（虚拟实例 / 守阵分层 / 探针采样）；
5. `render_report` 的**红线声明必须存在**（待验证插件 / 虚拟满配 / 模拟参考声明）；
6. `build_control_group` 的对照组**必须不含新精灵**；`build_complementary_pack` 的互补口径；
7. `run_historical_friday_backtest` 的抹除语义（`exclude_species` 真的把核心抹掉）。
"""
import gc
import json
import os
import shutil
import uuid

import pytest

from aoqi_sim.ml import friday_pipeline as FP
from aoqi_sim.solver.genome import LineupGenome

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRATCH_ROOT = os.path.join(ROOT, "tmp", "friday_pipeline_test")
ROSTER_JSON = os.path.join(ROOT, "output", "roster.json")


@pytest.fixture(autouse=True)
def _release_memory():
    """每条用例结束清一次垃圾（串行跑不累加内存）。"""
    yield
    gc.collect()


@pytest.fixture()
def scratch(request):
    """每个用例一个独立临时目录（刻意落 tmp/ 而不是 pytest 的 C 盘 tmp_path）。"""
    name = "".join(ch if ch.isalnum() else "_" for ch in request.node.name)[:40]
    unique = "%s-%d-%s" % (name, os.getpid(), uuid.uuid4().hex[:8])
    path = os.path.join(SCRATCH_ROOT, unique)
    os.makedirs(path, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="module")
def context():
    """官方资源 + 背包（只读；缺背包就 skip）。"""
    if not os.path.isfile(ROSTER_JSON):
        pytest.skip("缺少 output/roster.json（先运行 roster_main.py）")
    from aoqi_sim import recommend_eval

    return recommend_eval.load_context(reuse=True, log=lambda *_a, **_k: None)


# ---------------------------------------------------------------- 1. 配置

def test_config_validates_inputs():
    """缺 week / 缺新精灵 / 非法 mode / 负数规模都要中文报错。"""
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.FridayDiscoverConfig(week="", new_species=(1,))
    assert "week" in str(info.value)
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.FridayDiscoverConfig(week="2026-12-06")
    assert "新精灵" in str(info.value)
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.FridayDiscoverConfig(week="2026-12-06", new_species=(1,), mode="bogus")
    assert "mode" in str(info.value)
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.FridayDiscoverConfig(week="2026-12-06", new_species=(1,), workers=0)
    assert "workers" in str(info.value)
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.FridayDiscoverConfig(week="2026-12-06", new_species=(1,), self_play_rounds=-1)
    assert "self_play_rounds" in str(info.value)


def test_config_resolve_makes_absolute_paths(scratch):
    """相对路径按仓库根解析；`out_dir` 缺省落到 tmp/weekly/<week>/discover。"""
    config = FP.FridayDiscoverConfig(week="2026-12-06", new_species=(7788,))
    resolved = config.resolve()
    assert os.path.isabs(resolved.out_dir)
    assert resolved.out_dir.endswith(os.path.join("tmp", "weekly", "2026-12-06", "discover"))
    assert resolved.data_dir.endswith("ml_datasets")
    assert resolved.model_dir.endswith("surrogate")
    assert resolved.capture_dir.endswith("capture")
    custom = FP.FridayDiscoverConfig(week="w", new_species=(1,), out_dir=scratch)
    assert custom.resolve().out_dir == os.path.abspath(scratch)


def test_config_all_species_dedupes_and_scene_maps():
    """`all_species` 去重保序；`scene` 按模式映射。"""
    config = FP.FridayDiscoverConfig(week="w", new_species=(7788, 7789, 7788),
                                     virtual_species=(7789, 7790), mode="arena_legend")
    assert config.all_species == (7788, 7789, 7790)
    assert config.scene == "传奇竞技场"
    payload = config.to_dict()
    # `new_species` 原样保留输入顺序（含重复），去重只发生在 `all_species`
    assert json.dumps(payload, ensure_ascii=False)  # 必须可 JSON 序列化


# ---------------------------------------------------------------- 2. 纯函数

def test_wilson_interval_matches_reference():
    """Wilson 区间与 `recommend_eval.wilson_interval` 逐位一致（口径不能自造）。"""
    from aoqi_sim import recommend_eval as eval_mod

    for wins, total in ((0, 1), (1, 1), (3, 10), (0, 20), (20, 20), (37, 60)):
        left, right = FP.wilson_interval(wins, total)
        expect_left, expect_right = eval_mod.wilson_interval(wins, total)
        assert left == pytest.approx(expect_left, abs=1e-12)
        assert right == pytest.approx(expect_right, abs=1e-12)


def test_wilson_interval_handles_no_samples():
    """0 场 -> (0, 1)：没有样本就没有结论，绝不返回 0 冒充「必输」。"""
    assert FP.wilson_interval(0, 0) == (0.0, 1.0)
    left, right = FP.wilson_interval(0, 1)
    assert left == pytest.approx(0.0) and right > 0.5


def test_rating_thresholds():
    """T0 >= 0.15、T1 >= 0.08、T2 >= 0.02，其余 T3；样本不足一律降级 T3。"""
    grade, _reason = FP.rating_of(0.20)
    assert grade == "T0"
    assert FP.rating_of(0.15)[0] == "T0"
    assert FP.rating_of(0.149)[0] == "T1"
    assert FP.rating_of(0.08)[0] == "T1"
    assert FP.rating_of(0.05)[0] == "T2"
    assert FP.rating_of(0.02)[0] == "T2"
    assert FP.rating_of(0.0)[0] == "T3"
    assert FP.rating_of(-0.1)[0] == "T3"
    assert FP.rating_of(None)[0] == "T3"
    grade, reason = FP.rating_of(0.30, meets_min_samples=False)
    assert grade == "T3" and "样本量不足" in reason


def test_atomic_write_json_is_valid_and_clean(scratch):
    """原子写：产物是合法 JSON，且不残留 .tmp。"""
    path = os.path.join(scratch, "sub", "x.json")
    FP._atomic_write_json(path, {"b": 1, "a": [1, 2]})
    with open(path, encoding="utf-8") as stream:
        payload = json.load(stream)
    assert payload == {"b": 1, "a": [1, 2]}
    assert not os.path.exists(path + ".tmp")


def test_build_complementary_pack_prefers_different_worst():
    """互补包：第 1 套最强，之后优先选「最克守阵不同」的。"""
    items = [
        {"win_rate": 0.9, "wilson_lower": 0.8, "worst_defender": "A"},
        {"win_rate": 0.8, "wilson_lower": 0.7, "worst_defender": "A"},
        {"win_rate": 0.7, "wilson_lower": 0.6, "worst_defender": "B"},
        {"win_rate": 0.6, "wilson_lower": 0.5, "worst_defender": "C"},
    ]
    pack = FP.build_complementary_pack(items, size=3)
    assert [item["worst_defender"] for item in pack] == ["A", "B", "C"]
    assert pack[0]["win_rate"] == 0.9
    assert FP.build_complementary_pack([], size=3) == []


def test_build_complementary_pack_falls_back_when_worst_repeats():
    """凑不到不同最克守阵时按胜率补齐（不为「看起来互补」硬塞弱阵或空位）。"""
    items = [
        {"win_rate": 0.9, "wilson_lower": 0.8, "worst_defender": "A"},
        {"win_rate": 0.8, "wilson_lower": 0.7, "worst_defender": "A"},
    ]
    pack = FP.build_complementary_pack(items, size=2)
    assert len(pack) == 2
    assert [item["win_rate"] for item in pack] == [0.9, 0.8]


# ---------------------------------------------------------------- 3. 真跑批处理

def _fake_genome(index=0):
    """造一套结构合法的基因（不依赖背包，纯结构）。"""
    return LineupGenome(slots=(7000 + index, 7001 + index, None, None, None, None, None,
                              None, None)).canonical()


def test_run_batches_dry_run_plans_without_simulating(scratch):
    """`dry_run=True` 只算计划量：不进引擎、不落盘。"""
    summary = FP.run_batches({"src": {}, "roster": {}, "plugins": {}}, [_fake_genome()],
                             [{"hash": "d1", "opponent": {}, "scene": "排位赛"}],
                             seeds=2, data_dir=scratch, dry_run=True,
                             log=lambda *_a, **_k: None)
    assert summary.battles == 2, "1 套候选 x 1 条守阵 x 2 颗种子 = 2 场"
    assert summary.records == []
    assert summary.path is None
    assert any("dry_run" in text for text in summary.notes)
    assert not os.path.isdir(os.path.join(scratch, "friday_probes"))


def test_run_batches_skips_runaway_and_logs_failures(scratch, monkeypatch):
    """runaway 记录**不入库**（只计数）；仿真异常只记 failures，不中断整批。"""
    from aoqi_sim import recommend_eval as eval_mod

    class _Cache(object):
        affix = 0

    calls = {"n": 0}

    def fake_build_input(cache, code, affix=None, mode=None, bans=None):
        calls["n"] += 1
        return {"units": []}, []

    def fake_run_seeds(inp, seeds, plugins, max_rounds=None):
        return [{"winner": 0}] * len(seeds)

    def fake_aggregate(runs):
        return {"win_rate": 1.0, "runaway_rate": 0.5, "total": len(runs), "wins": len(runs)}

    monkeypatch.setattr(eval_mod, "DefenderCache", lambda *a, **k: _Cache())
    monkeypatch.setattr(eval_mod, "build_input", fake_build_input)
    monkeypatch.setattr(eval_mod, "run_seeds", fake_run_seeds)
    monkeypatch.setattr(eval_mod, "aggregate_runs", fake_aggregate)
    summary = FP.run_batches({"src": {}, "roster": {}, "plugins": {}}, [_fake_genome()],
                             [{"hash": "d1", "opponent": {}, "scene": "排位赛"}],
                             seeds=2, data_dir=scratch, category="friday_probes",
                             partition="w-probe", log=lambda *_a, **_k: None)
    assert summary.records == [], "runaway 样本必须被丢弃"
    assert summary.runaway_dropped == 1
    assert summary.battles == 2
    assert summary.path is None, "没有有效记录时不该写盘"


def test_run_batches_writes_parquet(scratch, monkeypatch):
    """有效记录会增量落盘到 `<data_dir>/friday_probes/<partition>.parquet`。"""
    from aoqi_sim import recommend_eval as eval_mod

    class _Cache(object):
        affix = 0

    monkeypatch.setattr(eval_mod, "DefenderCache",
                        lambda *a, **k: _Cache())
    monkeypatch.setattr(eval_mod, "build_input", lambda *a, **k: ({"units": []}, []))
    monkeypatch.setattr(eval_mod, "run_seeds", lambda inp, seeds, p, **k: [{"winner": 0}])
    monkeypatch.setattr(eval_mod, "aggregate_runs", lambda runs: {
        "win_rate": 0.0, "runaway_rate": 0.0, "total": 1, "wins": 0,
        "unsupported_avg": 0.0, "avg_rounds": 3.0, "avg_alive": 4.0,
        "first_side_rate": 0.5, "wilson_lower": 0.0, "wilson_upper": 0.79})
    defender = {"hash": "d1", "opponent": {"uid": 1, "name": "甲",
                                           "cf": {"ps": "0#0#0#0#0#0#0#0#0"},
                                           "records": {}}, "scene": "排位赛"}
    summary = FP.run_batches({"src": {}, "roster": {}, "plugins": {}}, [_fake_genome()],
                             [defender], seeds=1, data_dir=scratch,
                             category="friday_probes", partition="w-probe",
                             log=lambda *_a, **_k: None)
    assert len(summary.records) == 1
    assert summary.path and os.path.isfile(summary.path)
    assert summary.path.endswith(os.path.join("friday_probes", "w-probe.parquet"))
    from aoqi_sim.ml import dataset as D

    frame = D.load_dataset(base_dir=scratch)
    assert len(frame) == 1
    assert str(frame["source_type"].iloc[0]) == "probe"
    assert float(frame["win_rate"].iloc[0]) == 0.0


# ---------------------------------------------------------------- 4. 真实资源下的编排

def test_run_friday_discover_dry_run(context, scratch):
    """dry-run 全流程：虚拟实例 + 守阵分层 + 探针采样 + 计划量（不跑仿真/不写盘/不训练）。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    species = sorted(int(base) for base in mapping.by_base)[0]
    config = FP.FridayDiscoverConfig(
        week="2026-12-06", new_species=(species,), mode="ranked", probe_samples=4,
        anchor_defenders=2, probe_seeds=2, verify_top_k=2, verify_seeds=1,
        out_dir=scratch, finetune_epochs=1, seed=11)
    result = FP.run_friday_discover(config, log=lambda *_a, **_k: None, context=context,
                                    dry_run=True)
    assert result.get("dry_run") is True
    assert result["probe"]["genomes"] >= 1
    assert result["probe"]["planned_battles"] >= 1
    assert result["defenders"]["pool"] >= 1
    assert result["virtual"]["added"] == {}, "背包里有的本体不该被造成虚拟实例"
    assert not os.path.exists(os.path.join(scratch, "report.md")), "dry-run 不写盘"
    assert not os.path.isdir(os.path.join(scratch, "friday_probes"))
    probes = FP.sample_probe_genomes(context, [species], 4, seed=11,
                                     log=lambda *_a, **_k: None)
    assert probes and all(species in genome.bases() for genome in probes)


def test_load_defenders_filters_scene_and_splits_holdout(context, scratch):
    """守阵池按**场景**过滤（混池会让 5 主/6 主冲突），且留出池与精评池严格不重叠。"""
    config = FP.FridayDiscoverConfig(week="w", new_species=(1,), mode="ranked",
                                     anchor_defenders=4, verify_defenders=6,
                                     holdout_defenders=3, out_dir=scratch).resolve()
    pool, holdout, all_rows = FP.load_defenders(config, context, log=lambda *_a, **_k: None)
    assert pool and all_rows
    assert all(item["scene"] == config.scene for item in pool), "必须按场景过滤"
    assert all(item["scene"] == config.scene for item in holdout)
    pool_keys = set(item["hash"] for item in pool)
    holdout_keys = set(item["hash"] for item in holdout)
    assert not (pool_keys & holdout_keys), "留出池与精评池不能重叠"


def test_load_defenders_raises_for_bad_capture_dir(scratch):
    """capture 目录不可用时明确报错（不静默返回空池）。"""
    config = FP.FridayDiscoverConfig(week="w", new_species=(1,), out_dir=scratch,
                                     capture_dir=os.path.join(scratch, "nope")).resolve()
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.load_defenders(config, {"capture_dir": config.capture_dir},
                          log=lambda *_a, **_k: None)
    assert "capture" in str(info.value)


def test_build_control_group_excludes_new_species(context, scratch):
    """对照组**必须不含**新精灵（否则 marginal 增益没有意义）。"""
    from aoqi_sim.solver.genome import RosterMap

    mapping = RosterMap(context["roster"], context["src"])
    bases = sorted(int(base) for base in mapping.by_base)
    species = bases[0]
    config = FP.FridayDiscoverConfig(week="w", new_species=(species,), out_dir=scratch)
    controls = FP.build_control_group(context, config, [species], count=6, seed=5,
                                      log=lambda *_a, **_k: None)
    assert controls, "应当能采到不含新精灵的合法阵容"
    for genome in controls:
        assert species not in genome.bases(), "对照组里不许出现新精灵"

# ---------------------------------------------------------------- 5. 报告与红线

def _sample_result(**overrides):
    """一份最小可渲染的 result（不依赖真实资源）。"""
    result = {
        "week": "2026-12-06",
        "config": {"new_species": [7788], "virtual_species": [], "mode": "ranked",
                   "scene": "排位赛", "verify_seeds": 3},
        "defenders": {"all": 184, "pool": 12, "holdout": 6},
        "seconds": 123.4,
        "probe": {"seconds": 21.5, "battles": 300, "records": 298, "runaway_dropped": 2},
        "finetune": {"ok": True, "saved": True, "reason": "improved", "seconds": 95.2,
                     "epochs": 8},
        "search": {"ranked": 240, "scorer": "hybrid"},
        "verify": {"battles": 360, "seconds": 12.0, "items": [], "holdout": [],
                   "holdout_battles": 0, "runaway_dropped": 0, "failures": []},
        "control": {},
        "rating": {"grade": "T1", "reason": "边际胜率增益 0.090 >= 0.08",
                   "delta_win_rate": 0.09, "meets_min_samples": True,
                   "verify_battles": 360, "control_battles": 360,
                   "thresholds": {"min_battles": 120}},
        "recommendations": [],
        "complementary": [],
        "redlines": {"unverified_by_species": {}, "unverified_in_lineups": [],
                     "virtual_species": [], "virtual_instances": {},
                     "virtual_auto_added": [], "statements": []},
        "self_play": {"enabled": False, "reason": "self_play_rounds=0"},
        "gaps": {},
        "notes": [],
        "paths": {"report": "r.md", "candidates": "c.json"},
    }
    result.update(overrides)
    return result


def test_render_report_contains_all_required_sections():
    """报告必须含 6 节：评级 / Top-5 / 互补包 / 耗时 / 红线 / 失败告警。"""
    text = FP.render_report(_sample_result())
    for title in ("# 周五新精灵强阵发现报告", "## 1. 新精灵环境强度评级",
                  "## 2. Top-5 推荐阵容", "## 3. 互补阵容包",
                  "## 4. 各阶段实际耗时与样本量", "## 5. 红线声明（务必先看）",
                  "## 6. 失败与告警"):
        assert title in text, title
    assert "T1" in text and "9.0%" in text
    assert "300 场" in text


def test_render_report_lists_unverified_plugins_and_virtual_species():
    """红线：待验证插件（按本体 + 阵容内）与虚拟满配精灵都必须列出来。"""
    result = _sample_result(redlines={
        "unverified_by_species": {"7788": [{"plugin_id": "词条:元素活化"},
                                           {"plugin_id": "词条:钥启神光"}]},
        "unverified_in_lineups": [
            {"signature": "sig1", "base_race_id": 7788, "race_name": "测试精灵",
             "plugin_id": "词条:元素活化", "status": "待验证"},
            {"signature": "sig1", "base_race_id": 7788, "race_name": "测试精灵",
             "plugin_id": "词条:元素活化", "status": "待验证"},
        ],
        "virtual_species": [7800],
        "virtual_instances": {"7800": 8000001},
        "virtual_auto_added": [7800],
        "statements": ["本报告全部胜率来自 aoqi_sim 内存仿真，不代表真实排位/竞技场胜率。",
                       "养成差距提示只读当前背包导出。"],
    })
    text = FP.render_report(result)
    assert "7800" in text, "虚拟满配精灵必须出现在红线里"
    assert "待验证" in text
    assert "词条:元素活化" in text
    assert text.count("词条:元素活化") <= 4, "同一条红线不该被重复刷屏（去重）"
    assert "不代表真实排位" in text


def test_render_report_without_recommendations_is_honest():
    """没有推荐时如实写「没有精评成功的阵容」，绝不伪造空表格。"""
    text = FP.render_report(_sample_result())
    assert "没有精评成功的阵容" in text
    assert "最克守阵" not in text


def test_candidates_payload_is_json_serializable():
    """candidates.json 的结构与 kind（weekend_feedback 按它认产物）。"""
    payload = FP._candidates_payload(_sample_result())
    assert payload["kind"] == "aoqi-friday-discover"
    assert payload["schema_version"] == 1
    assert payload["week"] == "2026-12-06"
    assert json.dumps(payload, ensure_ascii=False)
    assert payload["rating"]["grade"] == "T1"


def test_self_play_section_renders_when_enabled():
    """自博弈启用时，报告里出现阶段三小节与冠军表。"""
    result = _sample_result(self_play={
        "enabled": True, "ok": True,
        "league": {"size": 14, "by_origin": {"anchor": 12, "discovered": 2}},
        "round_details": [{"round": 1}, {"round": 2}],
        "champions": [{"code": "AQxLEGEND", "pool_win_rate": 0.82,
                       "worst_win_rate": 0.41, "min_max_score": 0.615}],
        "ranking": [],
    })
    text = FP.render_report(result)
    assert "## 3.5 攻防自博弈" in text
    assert "AQxLEGEND" in text and "82.0%" in text
# ---------------------------------------------------------------- 6. 历史周五回测

def test_backtest_config_requires_target_and_builds_discover():
    """回测配置必须给 target_species；as_discover 走同一条发现流程。"""
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.BacktestConfig(target_species=0)
    assert "target_species" in str(info.value)
    config = FP.BacktestConfig(target_species=7722, week="2026-12-06", mode="ranked")
    discover = config.as_discover()
    assert discover.new_species == (7722,)
    assert discover.self_play_rounds == 0
    assert discover.mode == "ranked"
    assert discover.search_candidates >= 80


def _make_dataset(base_dir, defenders=6, per_defender=8, species=(7000, 7722)):
    """造一份迷你经验池（一半样本含目标核心，用于验证抹除语义）。"""
    from aoqi_client.formation_code import encode
    from aoqi_sim.ml import dataset as D

    D.ensure_layout(base_dir)
    rows = []
    now = 1700000000.0
    for index in range(int(defenders)):
        defender = {
            "uid": 9100 + index, "name": "T%d" % index,
            "cf": {"ps": "1#%d#0#0#0#0#0#0" % (7100 + index,)},
            "records": {}, "defense_buff": 25}
        for slot in range(int(per_defender)):
            race = species[0] if slot % 2 == 0 else species[1]
            code = encode({"ps": [{"p": 0, "r": 7100 + index},
                                  {"p": 1, "r": race}],
                           "sc": {"a": (slot + index) % 10}})
            rows.append({
                "attacker_code": code,
                "attacker_sig": "sig-%d-%d" % (index, slot),
                "defender": defender, "scene": "排位赛", "buff_id": 25,
                "seeds_count": 1, "win_rate": 0.5,
                "runaway_rate": 0.0, "unsupported_avg": 0.0,
                "source_type": "sim", "sim_engine_version": "unit-test",
                "timestamp": now - index * 3600,
                "species_ids_json": json.dumps([race])})
    D.append_records(rows, "sim_rollouts", "unit-test", base_dir=base_dir)
    return base_dir


def test_erase_semantics_via_load_dataset(scratch):
    """回测的「抹除」靠 exclude_species：含目标核心的样本必须整条消失。"""
    from aoqi_sim.ml import dataset as D

    base = _make_dataset(os.path.join(scratch, "data"))
    full = D.load_dataset(base_dir=base)
    assert len(full) > 0
    assert any("7722" in str(text) for text in full["species_ids_json"])
    erased = D.load_dataset(base_dir=base, exclude_species=[7722])
    assert len(erased) < len(full), "抹除后样本必须变少"
    for text in erased["species_ids_json"]:
        assert 7722 not in json.loads(text), "抹除后不许残留目标核心"


def test_finetune_surrogate_degrades_gracefully(scratch):
    """没有检查点时 finetune_surrogate 只返回 ok=False，绝不抛。"""
    config = FP.FridayDiscoverConfig(
        week="w", new_species=(7722,), out_dir=scratch,
        model_dir=os.path.join(scratch, "no_model"), finetune_epochs=1).resolve()
    result = FP.finetune_surrogate(config, {"src": {}, "roster": {}, "plugins": {}},
                                   log=lambda *_a, **_k: None)
    assert result["ok"] is False
    assert result["saved"] is False
    assert result["reason"]


def test_load_surrogate_or_none_returns_none_for_missing_dir(scratch):
    """模型目录不存在时返回 None（流程继续用纯模拟器）。"""
    config = FP.FridayDiscoverConfig(
        week="w", new_species=(7722,), out_dir=scratch,
        model_dir=os.path.join(scratch, "nope")).resolve()
    assert FP.load_surrogate_or_none(config, log=lambda *_a, **_k: None) is None


def test_sample_probe_genomes_requires_species(context):
    """探针采样必须给新精灵（空列表要中文报错，不返回空列表充数）。"""
    with pytest.raises(FP.FridayPipelineError) as info:
        FP.sample_probe_genomes(context, [], 4)
    assert "至少一只新精灵" in str(info.value)
