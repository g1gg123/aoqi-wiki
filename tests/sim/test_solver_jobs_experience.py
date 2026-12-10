# -*- coding: utf-8 -*-
"""M4 验收：经验池落盘 + 任务调度新参数 + Web API 路由与红线。

规格：`docs/superpowers/specs/2026-12-06-pvp-open-source-solver-design.md` §6 M4 / §7。

覆盖范围（逐条对应 M4 验收标准）：

1. `ExperienceLogger`：单守阵/环境池落盘、`index.jsonl` 每行完整 schema、`runs/<job_id>.json`、
   并发线程安全、legacy 报告（只有 code）也能提取 genome、写盘失败不抛异常；
2. `recommend_jobs` 新参数校验：`solver` / `must_include_species` / `speed_margin_min` /
   `zero_template` / `portfolio_size` / `collect_experience` / `anchor_size`，非法值抛 `JobError`；
3. 任务执行 + 自动落盘：单守阵（pymoo 报告）与环境池（map_elites 报告）任务都会推进阶段词、
   保留两条红线、把记录追加进 `index.jsonl`；legacy 默认**零写盘**；
   旧 mock runner（只认旧参数）不会被新关键字打崩；
4. `webserver`：`GET /api/recommend/solvers`、`GET /api/recommend/rules` 带 `solvers`、
   `POST /api/recommend/jobs` 与 `POST /api/recommend/sweep/jobs` 透传新参数。

所有临时文件都写在 pytest 的 `tmp_path` 里，仓库根目录不留任何产物。
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request

import pytest

from aoqi_sim import arena_config as ac
from aoqi_sim import recommend_candidates as cand_mod
from aoqi_sim import recommend_jobs as rj
from aoqi_sim.solver import experience as exp
from aoqi_sim.solver import HAS_ORTOOLS, HAS_PYMOO, HAS_RIBS              # noqa: E402

#: 跑新求解器后端需要的依赖（默认 Python 3.8 环境没有 → 相关用例跳过，不伪造通过）
need_pymoo = pytest.mark.skipif(
    not (HAS_PYMOO and HAS_ORTOOLS),
    reason="需要 pymoo + ortools（.venv-solver 环境），默认 Python 3.8 无依赖环境跳过")
need_ribs = pytest.mark.skipif(
    not (HAS_RIBS and HAS_ORTOOLS),
    reason="需要 ribs（pyribs）+ ortools（.venv-solver 环境），默认 Python 3.8 无依赖环境跳过")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_DIR = os.path.join(ROOT, "web")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def _code(mains, hero=307605, psychic=807648):
    """阵型代码（带英雄技/通灵技，便于验证解码出的技能号）。"""
    return cand_mod.code_from_lineup(mains, hero=hero, psychic=psychic)[0]


CODE = _code([{"slot": 0, "race": 7532}, {"slot": 1, "race": 7648}])
CODE2 = _code([{"slot": 2, "race": 7522}, {"slot": 3, "race": 7648}])


# ---------------------------------------------------------------- 合成报告

def single_report(backend="pymoo", codes=None, with_genome=False):
    """单守阵报告的最小真实结构（字段口径与 runner._report 一致）。"""
    rows = []
    for index, code in enumerate(codes or [CODE, CODE2], start=1):
        row = {"rank": index, "formation_code": code, "code": code,
               "win_rate": 0.75, "wilson_lower": 0.55, "wilson_upper": 0.89,
               "rank_score": 0.66, "robustness": 0.71,
               "first_side_rate": 0.8, "avg_rounds": 8.5, "worst_alive": 3,
               "speed_margin": 120.0, "runaway_rate": 0.0, "unsupported_avg": 0.5,
               "errors": 0, "wins": 15, "total": 20,
               "holdout": {"wins": 8, "total": 10, "win_rate": 0.8,
                           "wilson_lower": 0.49, "wilson_upper": 0.94,
                           "avg_rounds": 8.2, "errors": 0, "rank_score": 0.7,
                           "seed_count": 10},
               "lineup": {"mains": [{"slot": 0, "race": 7532}], "links": [],
                          "hero": 307605, "psychic": 807648}}
        if with_genome:
            row["genome"] = {"slots": [7532, 7648, None, None, None, None, None, None, None],
                             "carried": [], "links": [], "hero_skill_id": 307605,
                             "psychic_skill_id": 807648, "transforms": [], "affix": 6,
                             "link_slots": []}
        rows.append(row)
    return {"ok": True, "mode": "ranked", "mode_label": "排位赛（6+1 + 防御之力）",
            "scene": "排位赛",
            "bans": {"banned_species": [], "banned_heroes": [], "banned_psychics": []},
            "defender": {"defender_id": "uid:101", "label": "甲（防御之力 25）",
                         "scene": "排位赛", "mode": "ranked", "defense_buff": 25,
                         "rank": 1, "power": 409000, "unit_count": 3,
                         "units": [{"uid": 1, "name": "极", "race_id": 7532,
                                    "base_race_id": 7532, "slot": 0, "relation": None},
                                   {"uid": 2, "name": "弥娅", "race_id": 7648,
                                    "base_race_id": 7648, "slot": 1, "relation": None},
                                   {"uid": 3, "name": "终湮魔誓", "race_id": 7573,
                                    "base_race_id": 7573, "slot": 2, "relation": None}]},
            "top": rows, "recommendations": rows, "rows": rows,
            "pareto_front": [{"signature": "s1", "formation_code": CODE,
                              "objectives": [0.66, 0.71]}],
            "evaluation": {"solver_backend": backend, "algorithm": "nsga2",
                           "sim_calls": 240, "cache_hits": 12, "shm_enabled": True},
            "redlines": list(ac.REDLINES), "warnings": []}


_POOL_RATES = (0.83, 0.5, 0.33)


def pool_report(backend="map_elites", codes=None):
    """环境池报告的最小真实结构（含 ranking / wins_per_defender / portfolio）。"""
    rows = []
    for index, code in enumerate(codes or [CODE, CODE2], start=1):
        per_defender = []
        for position, rate in enumerate(_POOL_RATES):
            per_defender.append({
                "defender_id": "uid:%d" % (200 + position),
                "label": "D%d" % position, "mode": "ranked",
                "win_rate": rate, "rank_score": rate,
                "wilson_lower": 0.4, "wilson_upper": 0.9,
                "wins": int(round(rate * 6)), "total": 6, "valid": 6, "errors": 0,
                "first_side_rate": 0.5, "avg_rounds": 10.0, "worst_alive": 2,
                "speed_margin": 90.0})
        rows.append({
            "rank": index, "label": "候选 %d" % index,
            "formation_code": code, "code": code,
            "weighted_winrate": 0.68, "unweighted_winrate": 0.6,
            "wilson_lower": 0.5, "wilson_upper": 0.83, "coverage_50": 2, "coverage_70": 1,
            "opponents_evaluated": 3, "tail_cvar": 0.4, "wins": 12, "total": 18,
            "errors": 0, "first_side_rate": 0.7, "avg_rounds": 9.0, "worst_alive": 2,
            "holdout": {"wins": 6, "total": 9, "win_rate": 0.67, "seed_count": 3},
            "wins_per_defender": per_defender,
            "lineup": {"mains": [{"slot": 0, "race": 7532}], "links": []}})
    return {
        "ok": True, "target": "pool", "mode": "ranked", "scene": "排位赛",
        "weight_mode": "rank", "total_opponents": 3,
        "ranking": rows, "candidates": rows, "recommendations": rows,
        "best_single": rows[0],
        "anchor_pool": {"anchor_size": 3, "pool_size": 3, "strata": 2,
                        "defenders": [{"defender_id": "uid:%d" % (200 + index),
                                       "label": "D%d" % index, "mode": "ranked",
                                       "rank": index + 1, "weight": 0.5,
                                       "defense_buff": 25} for index in range(3)]},
        "archive_summary": {"enabled": True, "grid_dims": [6, 5], "cells": 30,
                            "coverage": 0.4, "num_elites": 12, "qd_score": 3.2,
                            "obj_max": 0.68},
        "portfolio": {"selected": [{"rank": 1, "index": 0, "formation_code": CODE,
                                    "weighted_win_rate": 0.68, "coverage_70_count": 1,
                                    "marginal_coverage_gain": 1,
                                    "target_defenders": [{"label": "D0",
                                                          "win_rate": 0.83}]}],
                      "opponents": 3, "single_best_coverage_70": 0.3333,
                      "portfolio_oracle_coverage_70": 0.6667,
                      "coverage_gain_pp": 33.34, "selected_count": 1},
        "coverage_summary": {"best_single_cov70": 1, "oracle_cov70": 2,
                             "coverage_gain_pp": 33.34},
        "evaluation": {"solver_backend": backend, "engine": "pyribs",
                       "sim_calls": 300, "cache_hits": 5, "shm_enabled": True},
        "redlines": list(ac.REDLINES), "warnings": []}
# ---------------------------------------------------------------- 1. ExperienceLogger

def test_experience_logger_single_report_schema(tmp_path):
    """单守阵报告 → 每个 Top 候选一条；index.jsonl 每行字段完整、可 JSON 解析。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    written = logger.record_single_report(single_report(), job_id="job-single",
                                         solver="pymoo")
    assert written == 2
    index = tmp_path / "exp" / "index.jsonl"
    assert index.is_file()
    raw = index.read_text(encoding="utf-8")
    assert not raw.startswith("\ufeff")                  # UTF-8 无 BOM
    lines = [line for line in raw.splitlines() if line.strip()]
    assert len(lines) == 2
    record = json.loads(lines[0])
    assert set(record) == {"schema_version", "recorded_at", "job_id", "target", "solver",
                           "mode", "scene", "attacker_genome", "defender_spec", "sim_stats"}
    assert record["schema_version"] == 1
    assert record["target"] == "single" and record["solver"] == "pymoo"
    assert record["job_id"] == "job-single"
    assert record["mode"] == "ranked" and record["scene"] == "排位赛"
    genome = record["attacker_genome"]
    assert genome["formation_code"] == CODE
    assert genome["signature"]
    assert isinstance(genome["slots"], list) and len(genome["slots"]) == 9
    assert genome["hero_skill_id"] == 307605 and genome["psychic_skill_id"] == 807648
    for key in ("slots", "carried", "links", "link_slots", "hero_skill_id",
                "psychic_skill_id", "transforms", "affix", "signature", "formation_code"):
        assert key in genome, key
    defender = record["defender_spec"]
    assert defender["defender_id"] == "uid:101"
    assert defender["defense_buff"] == 25 and defender["rank"] == 1
    assert defender["units"] and defender["units"][0]["race_id"] == 7532
    stats = record["sim_stats"]
    for key in ("wins", "total", "win_rate", "wilson_lower", "wilson_upper", "rank_score",
                "first_side_rate", "avg_rounds", "worst_alive", "speed_margin",
                "runaway_rate", "unsupported_avg", "errors", "holdout"):
        assert key in stats, key
    assert stats["wins"] == 15 and stats["total"] == 20
    assert stats["holdout"]["win_rate"] == 0.8
    assert "排位赛" in lines[0]                          # ensure_ascii=False


def test_experience_logger_pool_report_and_run_summary(tmp_path):
    """环境池报告 → 每条 (候选 × 守阵) 一条；runs/<job_id>.json 有轻量摘要。"""
    base = tmp_path / "exp"
    logger = exp.ExperienceLogger(base_dir=str(base))
    written = logger.record_pool_report(pool_report(), job_id="job-pool", solver="map_elites")
    assert written == 2 * 3                                     # 2 套 × 3 条守阵
    records = logger.read_records()
    assert len(records) == written
    assert {item["target"] for item in records} == {"pool"}
    assert {item["solver"] for item in records} == {"map_elites"}
    assert {item["job_id"] for item in records} == {"job-pool"}
    assert len({item["attacker_genome"]["formation_code"] for item in records}) == 2
    defender_ids = {item["defender_spec"]["defender_id"] for item in records}
    assert defender_ids == {"uid:200", "uid:201", "uid:202"}
    first = records[0]
    assert first["defender_spec"]["defense_buff"] == 25
    assert first["sim_stats"]["total"] == 6
    # M4-6③：候选行上的 holdout 是**整片池的聚合**，不能复制到每条守阵记录上；
    # 没有逐守阵 holdout 条目时一律写 None（标签错位会污染计划 2 训练集）。
    assert first["sim_stats"]["holdout"] is None
    summary_path = base / "runs" / "job-pool.json"
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["job_id"] == "job-pool" and summary["records"] == written
    assert summary["target"] == "pool" and summary["solver"] == "map_elites"
    assert summary["archive_summary"]["coverage"] == 0.4
    assert summary["portfolio"]["opponents"] == 3
    assert len(logger.read_records(limit=2)) == 2


def test_experience_logger_legacy_code_only(tmp_path):
    """legacy 报告只有 code（没有预构建 genome）也能提取完整 attacker_genome。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    legacy = {"ok": True, "mode": "arena_legend", "scene": "传奇竞技场",
              "top": [{"rank": 1, "code": CODE, "win_rate": 0.5, "wins": 5, "total": 10,
                       "stats": {"wins": 5, "total": 10, "win_rate": 0.5,
                                 "wilson_lower": 0.24, "wilson_upper": 0.76}}]}
    assert logger.record_single_report(legacy, job_id="legacy-1", solver="legacy") == 1
    record = logger.read_records()[0]
    assert record["solver"] == "legacy"
    assert record["attacker_genome"]["formation_code"] == CODE
    assert record["attacker_genome"]["slots"][0] == 7532
    assert record["sim_stats"]["wins"] == 5
    assert record["defender_spec"]["defender_id"] is None
    assert record["defender_spec"]["units"] == []


def test_experience_logger_genome_from_dict_no_code(tmp_path):
    """报告行只带 genome dict（没有 code）时也能落盘，formation_code 记 None。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    report = single_report(with_genome=True)
    for row in report["top"]:
        row.pop("formation_code", None)
        row.pop("code", None)
    assert logger.record_single_report(report, job_id="g1", solver="pymoo") == 2
    record = logger.read_records()[0]
    assert record["attacker_genome"]["slots"][0] == 7532
    assert record["attacker_genome"]["formation_code"] is None
    assert record["attacker_genome"]["affix"] == 6


def test_experience_logger_skips_unusable_rows(tmp_path):
    """既没有代码也没有基因组的行直接跳过，不写半条记录、不崩溃。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    report = {"ok": True, "top": [{"rank": 1, "win_rate": 0.5, "total": 6},
                                  {"rank": 2, "code": "not-a-code", "win_rate": 0.4,
                                   "total": 6},
                                  {"rank": 3, "code": CODE, "win_rate": 0.3, "total": 6}]}
    assert logger.record_single_report(report, job_id="skip", solver="pymoo") == 1
    records = logger.read_records()
    assert len(records) == 1 and records[0]["attacker_genome"]["formation_code"] == CODE


def test_experience_logger_thread_safe(tmp_path):
    """多线程并发追加：index.jsonl 每行都是完整 JSON，条数一条不少。"""
    base = tmp_path / "exp"
    logger = exp.ExperienceLogger(base_dir=str(base), save_runs=False)
    records = logger.build_single_records(single_report(), job_id="t0", solver="pymoo")
    assert records
    total_threads, per_thread = 8, 25

    def worker(index):
        for _ in range(per_thread):
            logger.append(records, job_id="t%d" % index, target="single", solver="pymoo")

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(total_threads)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = [line for line in (base / "index.jsonl").read_text(encoding="utf-8").splitlines()
             if line.strip()]
    assert len(lines) == total_threads * per_thread * len(records)
    for line in lines:
        assert json.loads(line)["schema_version"] == 1


def test_experience_logger_write_failure_is_swallowed(tmp_path):
    """落盘目录不可写时只返回 0（warning），绝不抛异常。"""
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    logger = exp.ExperienceLogger(base_dir=str(blocker))
    assert logger.record_single_report(single_report(), job_id="x", solver="pymoo") == 0
    assert logger.read_records() == []


def test_experience_logger_default_dir_under_program_dir(tmp_path):
    """默认目录 = <program_dir>/data/pvp_experience（不传 base_dir 时）。"""
    assert exp.default_base_dir(str(tmp_path)) == os.path.join(str(tmp_path), "data",
                                                              "pvp_experience")
    logger = exp.ExperienceLogger(program_dir=str(tmp_path))
    assert logger.index_path.endswith(os.path.join("data", "pvp_experience", "index.jsonl"))
    assert os.path.abspath(logger.base_dir).startswith(str(tmp_path))


def test_experience_record_report_dispatch(tmp_path):
    """record_report 按报告结构自动分派 single / pool。"""
    base = tmp_path / "exp"
    assert exp.record_report(single_report(), base_dir=str(base), job_id="a",
                             solver="pymoo") == 2
    assert exp.record_report(pool_report(), base_dir=str(base), job_id="b",
                             solver="map_elites") == 6
    records = exp.ExperienceLogger(base_dir=str(base)).read_records()
    assert len(records) == 8
    assert {item["target"] for item in records} == {"single", "pool"}

def test_experience_defender_units_from_opponent_records(tmp_path):
    """defender 摘要没有 units 时，从 opponent.records 现拼（真实 recommend 报告就是这样）。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    report = single_report()
    report.pop("defender")
    report["opponent"] = {"uid": 9, "name": "甲", "cf": {"ps": "0#1"},
                          "records": {1: {"id": 11, "r": 7532, "n": "极"},
                                      2: {"id": 12, "r": 7648, "n": "弥娅"}},
                          "defense_buff": 26}
    assert logger.record_single_report(report, job_id="units", solver="pymoo") == 2
    defender = logger.read_records()[0]["defender_spec"]
    assert defender["defender_id"] == "uid:9"
    assert defender["defense_buff"] == 26
    assert [(unit["uid"], unit["race_id"], unit["name"]) for unit in defender["units"]] == [
        (11, 7532, "极"), (12, 7648, "弥娅")]


# ---------------------------------------------------------------- 2. 参数校验

def test_validate_recommend_payload_m4_defaults_are_backward_compatible():
    """不传新字段时取新求解器默认值（pymoo + 默认落盘；旧版 legacy 已整体移除）。"""
    params = rj.validate_recommend_payload({})
    assert params["solver"] == "pymoo"
    assert params["must_include_species"] == []
    assert params["speed_margin_min"] is None
    assert params["zero_template"] is False
    # 所有可选后端都是新求解器 ⇒ 未显式给 collect_experience 时默认落盘经验池
    assert params["collect_experience"] is True


@pytest.mark.parametrize("solver", ["pymoo", "pymoo_nsga2", "pymoo_ga"])
def test_validate_recommend_payload_accepts_solvers(solver):
    params = rj.validate_recommend_payload({"solver": solver})
    assert params["solver"] == solver
    # 未显式给 collect_experience 时：新求解器默认落盘
    assert params["collect_experience"] is True


def test_validate_recommend_payload_rejects_removed_legacy_solver():
    """legacy 已从 RECOMMEND_SOLVERS 白名单移除：显式传它必须 400（不是静默降级）。"""
    assert "legacy" not in rj.RECOMMEND_SOLVERS
    with pytest.raises(rj.JobError) as excinfo:
        rj.validate_recommend_payload({"solver": "legacy"})
    assert "solver" in str(excinfo.value)


def test_validate_recommend_payload_m4_fields():
    """新字段透传：必带精灵（数组/字符串）、速度余量、零模板、显式落盘开关。"""
    params = rj.validate_recommend_payload({
        "solver": "pymoo", "must_include_species": "7788, 7789 7790",
        "speed_margin_min": 80, "zero_template": True, "collect_experience": False})
    assert params["solver"] == "pymoo"
    assert params["must_include_species"] == [7788, 7789, 7790]
    assert params["speed_margin_min"] == 80.0
    assert params["zero_template"] is True
    assert params["collect_experience"] is False
    params = rj.validate_recommend_payload({"must_include_species": [7788, 7788, -1, 0, "x"]})
    assert params["must_include_species"] == [7788]


@pytest.mark.parametrize("payload,needle", [
    ({"solver": "map_elites"}, "solver"),
    ({"speed_margin_min": 99999}, "speed_margin_min"),
    ({"speed_margin_min": "abc"}, "speed_margin_min"),
    ({"zero_template": "yes"}, "zero_template"),
    ({"collect_experience": "yes"}, "collect_experience"),
    ({"must_include_species": {"a": 1}}, "must_include_species"),
])
def test_validate_recommend_payload_rejects_bad_m4_fields(payload, needle):
    with pytest.raises(rj.JobError) as excinfo:
        rj.validate_recommend_payload(payload)
    assert needle in str(excinfo.value)


def test_validate_sweep_payload_m4_fields():
    """环境池：solver / 必带 / 速度余量 / portfolio_size / anchor_size / 落盘开关。"""
    params = rj.validate_sweep_payload({})
    assert params["solver"] == "pymoo"
    assert params["portfolio_size"] == 3 and params["anchor_size"] is None
    # 环境池默认后端也是新求解器 ⇒ 未显式给开关时默认落盘
    assert params["collect_experience"] is True
    params = rj.validate_sweep_payload({
        "solver": "map_elites", "must_include_species": [7788],
        "speed_margin_min": -100, "portfolio_size": 6, "anchor_size": 20})
    assert params["solver"] == "map_elites"
    assert params["must_include_species"] == [7788]
    assert params["speed_margin_min"] == -100.0
    assert params["portfolio_size"] == 6 and params["anchor_size"] == 20
    assert params["collect_experience"] is True
    assert rj.validate_sweep_payload({"collect_experience": False})["collect_experience"] is False


@pytest.mark.parametrize("payload,needle", [
    ({"solver": "bogus_solver"}, "solver"),
    ({"portfolio_size": 9}, "portfolio_size"),
    ({"portfolio_size": 0}, "portfolio_size"),
    ({"anchor_size": 3}, "anchor_size"),
    ({"anchor_size": 51}, "anchor_size"),
    ({"speed_margin_min": 10001}, "speed_margin_min"),
])
def test_validate_sweep_payload_rejects_bad_m4_fields(payload, needle):
    with pytest.raises(rj.JobError) as excinfo:
        rj.validate_sweep_payload(payload)
    assert needle in str(excinfo.value)


def test_solver_availability_helpers():
    """可用性判断：legacy 永远可用；新后端按当前环境的依赖报告。"""
    # 旧版 legacy 已整体移除：任何后端都按新求解器口径判可用性与落盘默认值
    assert rj.default_collect_experience("pymoo") is True
    assert rj.default_collect_experience("map_elites") is True
    from aoqi_sim import solver as solver_pkg

    info = solver_pkg.dependency_report()
    for solver, deps in (("pymoo", ("pymoo", "ortools")), ("map_elites", ("ribs", "ortools"))):
        expected = all(info.get(item) for item in deps)
        assert rj.solver_available(solver) is expected
        if not expected:
            assert rj.solver_missing_deps(solver)
            assert ".venv-solver" in rj.solver_hint(solver)


# ---------------------------------------------------------------- 3. 任务执行 + 落盘

def _wait(manager, job_id, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = manager.get(job_id)
        if job and job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("任务在 %.1f 秒内没有结束：%r" % (timeout, manager.get(job_id)))


def _opponent():
    return {"uid": 9, "name": "甲", "cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "cl": []}


@need_pymoo
def test_job_manager_single_logs_experience(tmp_path):
    """单守阵任务（pymoo 报告）跑完自动落盘，报告带 experience_logged/path。"""
    base = tmp_path / "exp"
    phases = []

    def runner(**kwargs):
        kwargs["progress"]("加载资源（离线缓存）…")
        kwargs["progress"]("生成候选（热启动 + CP-SAT 冷启动）…")
        kwargs["progress"]("锚点守阵池 18 条…")
        kwargs["progress"]("进化：第 1/6 代…")
        kwargs["progress"]("帕累托前沿：4 套非支配解")
        kwargs["progress"]("精评：3 套晋级")
        phases.append(kwargs.get("solver"))
        return single_report()

    manager = rj.JobManager(context_factory={"roster": {"pets": []}}, runner=runner,
                            experience_dir=str(base), program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(), "solver": "pymoo"})
    assert job["status"] in ("running", "completed")
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    result = final["result"]
    assert result["redlines"] == list(ac.REDLINES)
    assert result["wilson_reference_only"] is True
    assert result["evaluation"]["solver_backend"] == "pymoo"
    assert result["experience_logged"] == 2
    assert result["experience_path"] == os.path.join(str(base), "index.jsonl")
    assert phases == ["pymoo"]
    records = exp.ExperienceLogger(base_dir=str(base)).read_records()
    assert len(records) == 2 and all(item["job_id"] == job["job_id"] for item in records)
    assert all(item["solver"] == "pymoo" for item in records)
    assert (base / "runs" / (job["job_id"] + ".json")).is_file()


@need_ribs
def test_job_manager_pool_logs_experience(tmp_path):
    """环境池任务（map_elites 报告）跑完自动落盘，阶段词能推进到「互补」。"""
    base = tmp_path / "exp"
    seen = {}

    def sweep_runner(**kwargs):
        cb = kwargs["progress_cb"]
        cb({"phase": "loading", "done": 0, "total": 1, "percent": 5,
            "message": "加载资源…"})
        cb({"phase": "candidates", "done": 0, "total": 1, "percent": 15,
            "message": "生成候选：锚点池 18 条…"})
        cb({"phase": "running", "done": 0, "total": 1, "percent": 40,
            "message": "网格：第 3/6 代（覆盖 40%）…"})
        cb({"phase": "running", "done": 0, "total": 1, "percent": 60,
            "message": "精评：从 12 个网格精英里挑 6 套…"})
        cb({"phase": "running", "done": 0, "total": 1, "percent": 70,
            "message": "定序：提取 2 套互补阵容包…"})
        seen.update(kwargs)
        return pool_report()

    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            sweep_runner=sweep_runner, experience_dir=str(base),
                            program_dir=str(tmp_path))
    job = manager.start_sweep({"mode": "ranked", "seeds": 1, "solver": "map_elites",
                               "portfolio_size": 2, "must_include_species": [7532]})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert final["percent"] == 100.0
    result = final["result"]
    assert result["redlines"] == list(ac.REDLINES)
    assert result["experience_logged"] == 6
    assert result["portfolio"]["selected"]
    assert seen["solver"] == "map_elites"
    assert seen["portfolio_size"] == 2
    assert seen["must_include_species"] == (7532,)
    records = exp.ExperienceLogger(base_dir=str(base)).read_records()
    assert len(records) == 6 and {item["target"] for item in records} == {"pool"}
    assert {item["solver"] for item in records} == {"map_elites"}


def test_job_manager_explicit_collect_off_does_not_write(tmp_path):
    """显式 `collect_experience=False` 时不落盘：经验池目录根本不会被创建。

    旧版口径是「legacy 后端默认不落盘」；legacy 移除后等价的可观测行为只剩这一条——
    用户显式关掉落盘开关就真的一个文件都不写（默认值改由 `default_collect_experience`
    统一为 True，见上面的默认值用例）。
    """
    base = tmp_path / "exp"

    def runner(**kwargs):
        kwargs["progress"]("加载资源…")
        return single_report(backend="pymoo")

    manager = rj.JobManager(context_factory={"roster": {"pets": []}}, runner=runner,
                            experience_dir=str(base), program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(),
                                   "collect_experience": False})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert "experience_logged" not in final["result"]
    assert not base.exists()


def test_job_manager_old_mock_runner_not_broken(tmp_path):
    """只认旧参数的桩 runner：新默认字段不会传进去（不会 TypeError）。"""
    seen = {}

    def legacy_runner(context, mode, bans, opponent, scene_name, preset, workers, top,
                      verify, affix, progress, use_saved_bans, holdout_seeds,
                      baseline_codes, baseline_file):
        seen["args"] = "ok"
        return single_report(backend="legacy")

    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            runner=legacy_runner, program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent()})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert seen["args"] == "ok"


def test_job_manager_rejects_unavailable_solver_before_start(tmp_path, monkeypatch):
    """缺依赖的后端在**启动任务前**就 400（JobError 带中文安装提示）。"""
    from aoqi_sim import solver as solver_pkg

    monkeypatch.setattr(
        solver_pkg, "dependency_report",
        lambda: {"ortools": False, "pymoo": False, "ribs": False,
                 "missing": ["ortools", "pymoo", "ribs"],
                 "hint": "请使用 .venv-solver 安装求解器依赖"})
    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            runner=lambda **k: {}, sweep_runner=lambda **k: {},
                            program_dir=str(tmp_path))
    with pytest.raises(rj.JobError) as excinfo:
        manager.start_recommend({"mode": "ranked", "budget": "fast",
                                 "opponent": _opponent(), "solver": "pymoo"})
    assert ".venv-solver" in str(excinfo.value)
    with pytest.raises(rj.JobError) as excinfo2:
        manager.start_sweep({"mode": "all", "seeds": 1, "solver": "map_elites"})
    assert ".venv-solver" in str(excinfo2.value)
    assert not manager.list()


@need_pymoo
def test_job_manager_progress_phases_monotonic(tmp_path):
    """进度单调不减：新求解器的阶段词把百分比推到 70 档以上。"""
    observed = []

    def runner(**kwargs):
        progress = kwargs["progress"]
        for text in ("加载资源…", "生成候选…", "锚点守阵池 18 条", "进化：第 1 代",
                     "帕累托前沿：4 套", "网格：覆盖 40%", "互补阵容包 3 套", "组合定序"):
            progress(text)
        return single_report()

    manager = rj.JobManager(context_factory={"roster": {"pets": []}}, runner=runner,
                            experience_dir=str(tmp_path / "exp"),
                            program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(), "solver": "pymoo"})
    deadline = time.time() + 30
    while time.time() < deadline:
        current = manager.get(job["job_id"])
        observed.append((current["phase"], current["percent"]))
        if current["status"] != "running":
            break
        time.sleep(0.01)
    percents = [percent for _phase, percent in observed]
    assert percents == sorted(percents), percents
    assert max(percents) >= 70, percents
    assert manager.get(job["job_id"])["status"] == "completed"
    # 阶段词真的被识别成阶段（而不是一律「运行中」）：取到的最后一条应是 80 档的「组合定序」
    final = manager.get(job["job_id"])
    assert final["phase"] == "完成"
    assert max(percents) >= 80, percents


def test_job_manager_reports_skipped_constraints_for_legacy(tmp_path):
    """legacy 后端不认识的新字段不会静默丢：报告 warnings 里写明「本次未应用」。"""
    # 用**旧签名**（与 recommend.recommend 一样不认 zero_template）验证跳过提示；
    # 带 **kwargs 的 runner 会被认为「认这个键」，那时字段真的传下去，不该出提示。
    def legacy_runner(context, mode, bans, opponent, scene_name, preset, workers, top,
                      verify, affix, progress, use_saved_bans, holdout_seeds,
                      baseline_codes, baseline_file):
        progress("加载资源…")
        return {"ok": True, "top": [], "rows": [], "warnings": []}

    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            runner=legacy_runner, program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(), "zero_template": True})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    warnings = final["result"].get("warnings") or []
    assert any("零模板冷启动" in item for item in warnings), warnings


def test_solver_package_lazy_exports():
    """M4 需求里点名的惰性导出全部可用（缺依赖的 3.8 环境也不会崩）。"""
    import aoqi_sim.solver as solver_pkg

    for name in ("engine_pyribs", "PyribsSolverConfig", "PYRIBS_PRESETS", "solve_pool",
                 "select_anchor_pool", "select_portfolio", "compute_behavior_descriptor",
                 "experience", "ExperienceLogger", "append_experience_records"):
        assert name in solver_pkg.__all__, name
        assert getattr(solver_pkg, name) is not None, name
    assert solver_pkg.experience.SCHEMA_VERSION == 1
    assert solver_pkg.PYRIBS_PRESETS["fast"]["grid_dims"]
    assert callable(solver_pkg.solve_pool)
    assert callable(solver_pkg.append_experience_records)


def test_solve_pvp_cli_experience_flags():
    """tools/solve_pvp.py：--no-experience-log / --experience-dir 都有，默认开。"""
    import sys as _sys

    here = os.path.join(ROOT, "tools")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import solve_pvp

    parser = solve_pvp.build_parser()
    default = parser.parse_args([])
    assert default.experience_log is True
    assert default.experience_dir is None
    off = parser.parse_args(["--no-experience-log", "--experience-dir", "tmp/x"])
    assert off.experience_log is False
    assert off.experience_dir == "tmp/x"
    assert hasattr(solve_pvp, "_record_experience")


# ---------------------------------------------------------------- 4. Web API

# ---------------------------------------------------------------- 5. M4 深度审阅回归


def _simulated_row(code, rank=1, total=6, wins=3, **extra):
    """一条**真跑过仿真**的候选行（total>0，供经验池/报告断言用）。"""
    row = {"rank": rank, "formation_code": code, "code": code,
           "win_rate": (float(wins) / total if total else 0.0),
           "wilson_lower": 0.2, "wilson_upper": 0.8,
           "rank_score": 0.5, "wins": wins, "total": total, "errors": 0,
           "lineup": {"mains": [{"slot": 0, "race": 7532}], "links": []}}
    row.update(extra)
    return row


def test_zero_template_reaches_real_runner(tmp_path, monkeypatch):
    """M4-1（2026-12-07 更新）：`zero_template=True` 经任务层**真实送达** `solve_single`。

    旧版 `recommend.recommend()` 已删除，默认 runner 现在是 `default_single_runner`
    （转发 `solver.runner.solve_single`）。这里只把最内层 solve_single 换成记录入参的假函数，
    断言开关真的到了求解器，而不是被 `_adaptive_kwargs` 静默丢掉。
    """
    from aoqi_sim.solver import runner as runner_mod

    seen = {}

    def fake_solve_single(**kwargs):
        seen.update(kwargs)
        return {"ok": True, "top": [], "recommendations": [], "warnings": []}

    monkeypatch.setattr(runner_mod, "solve_single", fake_solve_single)
    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            runner=rj.default_single_runner, program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(), "solver": "pymoo",
                                   "zero_template": True})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    # `solve_single` 的签名里**直接**有 zero_template，`_apply_zero_template` 因此走
    # 「原样传关键字」这条路径（与 `test_zero_template_sent_directly_when_runner_accepts_it`
    # 同一口径），不折进 solver_options。
    assert seen.get("zero_template") is True, \
        "zero_template 没有送达求解器：%r" % (seen.get("zero_template"),)
    assert "solver_options" not in seen


def test_zero_template_reaches_runner_that_only_knows_solver_options(tmp_path):
    """M4-1：只认 `solver_options` 的 runner 也要收到零模板开关（且不 TypeError）。"""
    seen = {}

    def options_runner(context, mode, bans, opponent, scene_name, preset, workers, top,
                       verify, affix, progress, use_saved_bans, holdout_seeds,
                       baseline_codes, baseline_file, solver=None, solver_options=None):
        seen["solver"] = solver
        seen["solver_options"] = solver_options
        return {"ok": True, "top": [], "rows": [], "warnings": []}

    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            runner=options_runner, program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(), "solver": "pymoo",
                                   "zero_template": True})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert seen["solver"] in ("pymoo", "pymoo_nsga2", "pymoo_ga")
    assert seen["solver_options"] == {"zero_template": True}


def test_zero_template_sent_directly_when_runner_accepts_it(tmp_path):
    """M4-1：直接接受 `zero_template` 形参的 runner（如 solve_single）原样收到关键字。"""
    seen = {}

    def direct_runner(**kwargs):
        seen.update(kwargs)
        return {"ok": True, "top": [], "rows": [], "warnings": []}

    manager = rj.JobManager(context_factory={"roster": {"pets": []}},
                            runner=direct_runner, program_dir=str(tmp_path))
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent(), "solver": "pymoo",
                                   "zero_template": True})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert seen.get("zero_template") is True
    assert "solver_options" not in seen


def test_zero_template_forwarded_to_solver_runner(tmp_path):
    """M4-1（2026-12-07 更新）：零模板开关必须真的送达求解器，缺省时不得凭空写入。

    旧版局部搜索删除后不再有 "legacy 时不下传" 的分支：任何请求都走 solve_single。
    带 `**kwargs` 的 runner 被 `_accepts` 判成「认 zero_template」，因此走**直接透传**
    `zero_template=True` 这条路径（不是折进 solver_options）；两种落点都算送达，
    这里锁的是「开关真到了、且缺省时不会凭空出现」。
    """
    seen = {}

    def fake_runner(**kwargs):
        seen.update(kwargs)
        return {'ok': True, 'top': [], 'recommendations': [], 'warnings': []}

    manager = rj.JobManager(context_factory={'roster': {'pets': []}},
                            runner=fake_runner, program_dir=str(tmp_path))
    job = manager.start_recommend({'mode': 'ranked', 'budget': 'fast',
                                   'opponent': _opponent(), 'zero_template': True,
                                   'solver': 'pymoo'})
    final = _wait(manager, job['job_id'])
    assert final['status'] == 'completed', final['error']
    delivered = (seen.get('zero_template') is True
                 or (seen.get('solver_options') or {}).get('zero_template') is True)
    assert delivered, "零模板没有送达求解器：%r" % (seen,)
    seen.clear()
    job = manager.start_recommend({'mode': 'ranked', 'budget': 'fast',
                                   'opponent': _opponent(), 'solver': 'pymoo'})
    final = _wait(manager, job['job_id'])
    assert final['status'] == 'completed', final['error']
    assert not seen.get('zero_template')
    assert not (seen.get('solver_options') or {}).get('zero_template')


def test_solver_and_sweep_accept_zero_template_kwarg():
    """M4-1：两个真实入口的签名里都有 `zero_template`（否则 Web UI 传不进来）。"""
    import inspect

    from aoqi_sim import recommend_sweep as sweep_mod
    from aoqi_sim.solver import runner as runner_mod

    assert 'zero_template' in inspect.signature(runner_mod.solve_single).parameters
    assert 'zero_template' in inspect.signature(runner_mod.solve_pool).parameters
    assert 'zero_template' in inspect.signature(sweep_mod.sweep).parameters


def test_sweep_zero_template_folds_into_solver_options(monkeypatch):
    """M4-1：`sweep(zero_template=True)` 折进 solver_options 再下传 solve_pool。"""
    from aoqi_sim import recommend_sweep as sweep_mod
    from aoqi_sim.solver import runner as runner_mod

    seen = {}

    def fake_solve_pool(**kwargs):
        seen.update(kwargs)
        return {'ok': True, 'ranking': [], 'recommendations': [], 'warnings': []}

    monkeypatch.setattr(runner_mod, 'solve_pool', fake_solve_pool)
    sweep_mod.sweep(capture_dir='capture', solver='map_elites', zero_template=True)
    assert (seen.get('solver_options') or {}).get('zero_template') is True
    seen.clear()
    sweep_mod.sweep(capture_dir='capture', solver='map_elites')
    assert not (seen.get('solver_options') or {}).get('zero_template')


# ---- M4-2：runner 报告里的 lineup 字段（Web UI 卡片棋盘）

def _fake_score(genome, **overrides):
    """构造一个最小的 ScoreResult（口径与 scorer.ScoreResult 一致）。"""
    from aoqi_sim.solver import scorer as scorer_mod

    stats = {"wins": 5, "total": 8, "valid": 8, "errors": 0,
             "avg_rounds": 8.0, "first_side_rate": 0.6, "worst_alive": 4}
    payload = {"genome": genome, "code": "AQFakeLEGEND", "signature": genome.signature(),
               "stats": stats, "rank_score": 0.6, "robustness": 0.7, "win_rate": 0.625,
               "wilson_lower": 0.3, "wilson_upper": 0.85, "first_side_rate": 0.6,
               "avg_rounds": 8.0, "worst_alive": 4, "runaway_rate": 0.0,
               "unsupported_avg": 0.0, "errors": 0,
               "per_defender": [{"defender_id": "uid:9", "wins": 5, "total": 8}]}
    payload.update(overrides)
    return scorer_mod.ScoreResult(**payload)


def _sample_genome():
    from aoqi_sim.solver.genome import LineupGenome

    slots = [None] * 9
    slots[0] = 7532
    slots[1] = 7648
    return LineupGenome(slots=tuple(slots), carried=((2, 7573),),
                        links=(("召唤", 1, 7522),), link_slots=((1, 3),),
                        hero_skill_id=307605, psychic_skill_id=807648,
                        transforms=((900001, 0, 1),), affix=6).canonical()


def test_recommendation_has_standard_lineup_and_label():
    """M4-2：单守阵报告每条推荐都带标准 lineup 字典与 label（Web UI 卡片不再空白棋盘）。"""
    from aoqi_sim.solver import runner

    genome = _sample_genome()
    item = {"rank": 1, "signature": genome.signature(), "code": "AQFakeLEGEND",
            "score": _fake_score(genome)}
    payload = runner._recommendation(item)
    lineup = payload["lineup"]
    assert isinstance(lineup, dict)
    assert set(["mains", "links", "hero", "psychic", "transforms"]).issubset(lineup)
    assert [{"slot": 0, "race": 7532}, {"slot": 1, "race": 7648}] == _lineup_mains(lineup)
    assert payload["label"], "推荐项没有 label，Web UI 卡片标题会空白"
    assert payload["genome"] and payload["formation_code"] == "AQFakeLEGEND"
    # 元能技与英雄/通灵技按标准字段给出（不是裸 list 三元组）
    assert lineup["transforms"] == [{"skill_id": 900001, "slot": 0, "index": 1}]
    assert lineup["hero"] == 307605 and lineup["psychic"] == 807648
    # 契约/召唤站格由 link_slots 决定；神使与主人同格
    links = lineup["links"]
    summon = [item for item in links if item["kind"] == "召唤"][0]
    assert summon == {"kind": "召唤", "owner_slot": 1, "slot": 3, "race": 7522}
    carried = [item for item in links if item["kind"] == "神使"][0]
    assert carried["slot"] == carried["owner_slot"] == 2 and carried["race"] == 7573


def _lineup_mains(lineup):
    """lineup.mains → 只保留 slot/race 的稳定列表（忽略可能被补齐的 name）。"""
    return [{"slot": int(item["slot"]), "race": int(item["race"])}
            for item in lineup.get("mains") or ()]


def test_report_rows_and_recommendations_all_carry_lineup():
    """M4-2：`_report()` 的 recommendations / top / rows 三处都带 lineup。"""
    from aoqi_sim.solver import runner

    genome = _sample_genome()
    score = _fake_score(genome)
    item = {"rank": 1, "signature": genome.signature(), "code": "AQFakeLEGEND",
            "score": score}
    rec = runner._recommendation(item)
    assert rec["lineup"] and rec["lineup"]["mains"]
    # `_report` 里 top/recommendations 都来自同一个 `_recommendation`，rows 也是
    source = open(os.path.join(ROOT, "aoqi_sim", "solver", "runner.py"),
                  encoding="utf-8").read()
    assert '"rows": [_recommendation' in source


def test_pool_row_has_standard_lineup():
    """M4-2：环境池排行行（ranking / candidates / best_single）同样带标准 lineup。"""
    from aoqi_sim.solver import runner

    genome = _sample_genome()
    item = {"rank": 1, "signature": genome.signature(), "genome": genome,
            "score": _fake_score(genome), "label": "候选 1",
            "metrics": {"wins_per_defender": [
                {"defender_id": "uid:9", "mode": "ranked", "wins": 5, "total": 8,
                 "win_rate": 0.625, "wilson_lower": 0.3, "wilson_upper": 0.85}],
                "defenders": 1, "coverage_70": 0.0, "coverage_70_count": 0,
                "coverage_50": 1, "coverage_50_count": 1, "weighted_win_rate": 0.6,
                "weighted_rank_score": 0.6, "tail_cvar": 0.6, "quality": 0.24}}
    row = runner._pool_row(item, None)
    assert isinstance(row["lineup"], dict)
    assert _lineup_mains(row["lineup"])[0] == {"slot": 0, "race": 7532}
    assert row["label"] == "候选 1"


def test_enrich_report_lineup_names_fills_runner_reports():
    """M4-2：`_enrich_report_lineup_names` 能把 runner 报告里的 lineup 补齐精灵名。"""
    genome = _sample_genome()
    lineup = {"mains": [{"slot": 0, "race": 7532}, {"slot": 1, "race": 7648}],
              "links": [{"kind": "召唤", "owner_slot": 1, "slot": 3, "race": 7522}],
              "hero": 307605, "psychic": 807648, "transforms": []}
    report = {"top": [{"rank": 1, "lineup": dict(lineup)}],
              "rows": [{"rank": 1, "lineup": dict(lineup)}],
              "ranking": [{"rank": 1, "lineup": dict(lineup)}],
              "candidates": [{"rank": 1, "lineup": dict(lineup)}]}
    context = {"src": {"dictionary": {
        "7532": {"orgName": "[灵初]至高王者·龙尊"},
        "7648": {"orgName": "[灵初]弥娅"},
        "7522": {"orgName": "[灵初]契约兽"}}}, "roster": {"pets": []}}
    rj._enrich_report_lineup_names(report, context)
    for key in ("top", "rows", "ranking", "candidates"):
        row = report[key][0]
        names = [item.get("name") for item in row["lineup"]["mains"]]
        assert names == ["[灵初]至高王者·龙尊", "[灵初]弥娅"], (key, names)
        assert row["lineup"]["links"][0]["name"] == "[灵初]契约兽"


# ---- M4-5：多实例写同一 index.jsonl 的共享锁

def test_experience_loggers_share_lock_across_instances(tmp_path):
    """M4-5：**两个不同实例**指向同一 base_dir，并发写 index.jsonl 不交错、不丢行。"""
    base = tmp_path / "exp"
    first = exp.ExperienceLogger(base_dir=str(base), save_runs=False)
    second = exp.ExperienceLogger(base_dir=str(base), save_runs=False)
    # 同一个落盘路径必须拿到同一把锁（旧实现是每个实例一把锁，并发时形同无锁）
    assert first._lock is second._lock
    records_a = first.build_single_records(single_report(), job_id="a", solver="pymoo")
    records_b = second.build_pool_records(pool_report(), job_id="b", solver="map_elites")
    assert records_a and records_b
    threads_per_logger, rounds = 6, 6
    barrier = threading.Barrier(threads_per_logger * 2)

    def writer(logger, records, tag):
        barrier.wait()
        for _ in range(rounds):
            logger.append(records, job_id=tag, target="single", solver="pymoo")

    threads = []
    for index in range(threads_per_logger):
        threads.append(threading.Thread(target=writer, args=(first, records_a, "a%d" % index)))
        threads.append(threading.Thread(target=writer, args=(second, records_b, "b%d" % index)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = [line for line in (base / "index.jsonl").read_text(encoding="utf-8").splitlines()
             if line.strip()]
    expected = (threads_per_logger * rounds * len(records_a)
                + threads_per_logger * rounds * len(records_b))
    assert len(lines) == expected
    for line in lines:
        record = json.loads(line)                 # 任何一行截断/交错都会在这里炸
        assert record["schema_version"] == 1
        assert record["attacker_genome"]["signature"]
    assert first.read_records() and len(second.read_records()) == expected


def test_lock_for_returns_same_lock_for_same_normalized_path(tmp_path):
    """M4-5：`_lock_for` 按规范化绝对路径共享（大小写/相对写法差异也归一）。"""
    target = tmp_path / "pvp" / "index.jsonl"
    a = exp._lock_for(str(target))
    b = exp._lock_for(str(target))
    assert a is b
    upper = str(target).upper()
    if os.path.normcase(upper) == os.path.normcase(str(target)):
        assert exp._lock_for(upper) is a
    assert exp._lock_for(str(tmp_path / "other" / "index.jsonl")) is not a


# ---- M4-6①：单守阵保留完整评估分布

def test_build_single_records_prefers_rows_and_keeps_negative_samples(tmp_path):
    """M4-6①：优先取 `rows`（含低胜率负样本），而不是只写 Top。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    good, bad = _simulated_row(CODE, rank=1, wins=6, total=6), _simulated_row(
        CODE2, rank=2, wins=1, total=6)
    report = {"ok": True, "mode": "ranked", "scene": "排位赛",
              "top": [good], "rows": [good, bad], "recommendations": [good]}
    records = logger.build_single_records(report, job_id="dist", solver="pymoo")
    assert len(records) == 2, "rows 里的低胜率样本没有进经验池（正样本选择偏差）"
    rates = sorted(item["sim_stats"]["win_rate"] for item in records)
    assert rates == [1.0 / 6.0, 1.0]
    assert {item["attacker_genome"]["formation_code"] for item in records} == {CODE, CODE2}


def test_build_single_records_skips_unsimulated_rows(tmp_path):
    """M4-6①：`total` 为 0 / None 的候选跳过（不写 0 胜 0 负的脏样本）。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    report = {"ok": True, "rows": [
        _simulated_row(CODE, total=0, wins=0),
        {"rank": 2, "formation_code": CODE, "win_rate": 0.3, "wins": 0,
         "total": None},
        {"rank": 3, "formation_code": CODE, "win_rate": 0.3},
        _simulated_row(CODE2, rank=4, total=4, wins=2)]}
    records = logger.build_single_records(report, job_id="clean", solver="pymoo")
    assert len(records) == 1
    assert records[0]["attacker_genome"]["formation_code"] == CODE2
    assert records[0]["sim_stats"]["total"] == 4


# ---- M4-6② / ③：环境池全量守阵索引 + holdout 归属

def _catalog_pool_report():
    """带 defenders_catalog（全量守阵）的环境池报告（非锚点守阵也在里面）。"""
    report = pool_report()
    report["anchor_pool"]["defenders"] = [
        {"defender_id": "uid:200", "label": "D0", "mode": "ranked",
         "rank": 1, "weight": 0.5, "defense_buff": 25}]
    report["defenders_catalog"] = [
        {"defender_id": "uid:200", "uid": 200, "name": "D0", "scene": "排位赛",
         "mode": "ranked", "defense_buff": 25, "rank": 1, "power": 409000,
         "units": [{"uid": 11, "race_id": 7532, "name": "极"}]},
        # 非锚点守阵：只在全量目录里，锚点池没有
        {"defender_id": "uid:201", "uid": 201, "name": "D1", "scene": "排位赛",
         "mode": "ranked", "defense_buff": 24, "rank": 2, "power": 398000,
         "units": [{"uid": 12, "race_id": 7648, "name": "弥娅"}]},
        {"defender_id": "uid:202", "uid": 202, "name": "D2", "scene": "排位赛",
         "mode": "ranked", "defense_buff": None, "rank": 3, "power": 380000,
         "units": [{"uid": 13, "race_id": 7522, "name": "契约兽"}]}]
    return report


def test_build_pool_records_restores_non_anchor_defenders(tmp_path):
    """M4-6②：通过 defenders_catalog 还原**非锚点**守阵的 uid/defense_buff/units。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    records = logger.build_pool_records(_catalog_pool_report(), job_id="catalog",
                                        solver="map_elites")
    assert len(records) == 6
    by_id = {}
    for item in records:
        by_id.setdefault(item["defender_spec"]["defender_id"], item["defender_spec"])
    assert set(by_id) == {"uid:200", "uid:201", "uid:202"}
    non_anchor = by_id["uid:201"]
    assert non_anchor["uid"] == 201
    assert non_anchor["name"] == "D1"
    assert non_anchor["defense_buff"] == 24
    assert non_anchor["rank"] == 2 and non_anchor["power"] == 398000
    assert [(unit["uid"], unit["race_id"], unit["name"])
            for unit in non_anchor["units"]] == [(12, 7648, "弥娅")]
    assert by_id["uid:202"]["units"][0]["race_id"] == 7522


def test_build_pool_records_does_not_copy_aggregate_holdout(tmp_path):
    """M4-6③：聚合 holdout 不再贴到每条守阵记录上；只有逐守阵条目才写。"""
    logger = exp.ExperienceLogger(base_dir=str(tmp_path / "exp"))
    report = _catalog_pool_report()
    # 候选行上的聚合 holdout（整片池总计）——绝不能复制到三条守阵记录上
    for row in report["ranking"]:
        row["holdout"] = {"wins": 6, "total": 9, "win_rate": 0.67, "seed_count": 3}
    records = logger.build_pool_records(report, job_id="holdout", solver="map_elites")
    assert len(records) == 6
    assert all(item["sim_stats"]["holdout"] is None for item in records), \
        "聚合 holdout 被错贴到逐守阵记录上了"
    # 真给了逐守阵 holdout 时只写给对应 defender_id 的那条
    # 行的 signature 可以由代码解出来（与 `build_pool_records` 的兜底同口径）
    signature = exp.genome_payload(report["ranking"][0])["signature"]
    report["holdout"] = {"enabled": True, "seeds": [1000], "stats": {signature: {
        "wins": 1, "total": 1, "win_rate": 1.0, "seed_count": 1,
        "per_defender": [{"defender_id": "uid:200", "wins": 1, "total": 1,
                          "win_rate": 1.0, "seed_count": 1}]}}}
    records = logger.build_pool_records(report, job_id="holdout2", solver="map_elites")
    tagged = [item for item in records if item["sim_stats"]["holdout"]]
    assert len(tagged) == 1
    assert tagged[0]["defender_spec"]["defender_id"] == "uid:200"
    assert tagged[0]["sim_stats"]["holdout"]["win_rate"] == 1.0


def test_pool_report_defenders_catalog_from_specs():
    """M4-6②：`runner._defenders_catalog` 把守阵列表转成轻量索引（不含 records 原始包）。"""


def test_pool_report_writes_defenders_catalog():
    """M4-6②：`runner._pool_report()` 输出顶层 `defenders_catalog`（覆盖全量池）。"""
    import types

    from aoqi_sim.solver import runner
    from aoqi_sim.solver.objectives import DefenderSpec

    specs = []
    for index, buff in enumerate((25, 24, None)):
        opponent = {"uid": 200 + index, "name": "D%d" % index,
                    "cf": {"ps": "1#0"}, "defense_buff": buff,
                    "records": {10 + index: {"id": 10 + index, "r": 7532,
                                              "n": "极"}}}
        specs.append(DefenderSpec.from_opponent(opponent, scene_name="排位赛",
                                                mode="ranked", weight=0.5,
                                                rank=index + 1, power=400000))
    from aoqi_sim.solver.objectives import AnchorPool

    anchor = AnchorPool(specs, info={"strata": 1, "weight_sum": 1.0,
                                     "by_stratum": {}, "seed": 7})
    cfg = {"preset": "fast", "workers": 1, "anchor_size": 3, "portfolio_size": 2,
           "coarse_seeds": 2, "fine_top_k": 4, "fine_seeds": 4, "holdout_seeds": 0,
           "holdout_seed_start": 1000, "max_rounds": 15, "max_sim_calls": 100,
           "seed_base": 0, "zero_template": False, "engine": types.SimpleNamespace(
               iterations=2, batch_size=8, grid_dims=(4, 4))}
    model = types.SimpleNamespace(stats={}, main_limit=6, link_limit=1, team_max=6,
                                  pool=[], constraints=types.SimpleNamespace(
                                      must_include_species=()))
    report = runner._pool_report(
        {"src": {}}, specs, anchor, {"weight_mode": "rank", "weight_info": {},
                                          "total": 3, "stats": {}}, cfg,
        {"finalists": [], "portfolio": {}, "holdout": None, "evaluation": {},
         "archive": {}, "search_stats": {}}, None, model, "ranked",
        ac.BanList(), 0, {}, [], {}, 0, time.perf_counter(), "map_elites")
    catalog = report["defenders_catalog"]
    assert isinstance(catalog, list) and len(catalog) == 3
    ids = [row["defender_id"] for row in catalog]
    assert ids == [spec.defender_id for spec in specs]
    assert [row["defense_buff"] for row in catalog] == [25, 24, None]
    for row in catalog:
        assert set(["uid", "name", "scene", "mode", "rank", "power",
                    "units"]) .issubset(row)
        assert row["units"] and row["units"][0]["race_id"] == 7532

    from aoqi_sim.solver import runner
    from aoqi_sim.solver.objectives import DefenderSpec

    opponent = {"uid": 200, "name": "D0", "cf": {"ps": "1#0"},
                "records": {11: {"id": 11, "r": 7532, "n": "极"}},
                "defense_buff": 25}
    spec = DefenderSpec.from_opponent(opponent, scene_name="排位赛", mode="ranked",
                                      weight=0.5, rank=1, power=409000)
    catalog = runner._defenders_catalog([spec])
    assert len(catalog) == 1
    row = catalog[0]
    assert row["defender_id"] == spec.defender_id == "uid:200"
    assert row["uid"] == 200 and row["name"] == "D0" and row["defense_buff"] == 25
    assert row["scene"] == "排位赛" and row["mode"] == "ranked"
    assert row["units"] == [{"uid": 11, "race_id": 7532, "name": "极"}]
    assert "records" not in row



class FakeManager(object):
    """只记录请求体，不真跑任务（HTTP 层透传测试用）。"""

    def __init__(self):
        self.jobs = {}
        self.calls = []

    def list(self, kind=None, limit=20):
        return [job for job in self.jobs.values() if kind in (None, job.get("kind"))]

    def running(self):
        return [job for job in self.jobs.values() if job.get("status") == "running"]

    def start_recommend(self, body):
        self.calls.append(("recommend", body))
        job = {"job_id": "fake-r", "kind": "recommend", "status": "running",
               "percent": 10, "phase": "准备", "params": body,
               "wilson_reference_only": True, "redlines": list(ac.REDLINES)}
        self.jobs["fake-r"] = job
        return job

    def start_sweep(self, body):
        self.calls.append(("sweep", body))
        job = {"job_id": "fake-s", "kind": "sweep", "status": "running",
               "percent": 5, "phase": "准备", "params": body}
        self.jobs["fake-s"] = job
        return job

    def get(self, job_id):
        return self.jobs.get(job_id)

    def cancel(self, job_id):
        return self.jobs.get(job_id)


@pytest.fixture
def program(tmp_path):
    from tests.sim.test_arena_data import arena_rank_data, defend, write_json

    capture = tmp_path / "capture"
    capture.mkdir(parents=True, exist_ok=True)
    write_json(str(capture / "roster-classic-zone1-rank-data.json"),
               arena_rank_data(defends=[defend(name="甲", uid=101, rank=1)]))
    write_json(str(tmp_path / "output" / "roster.json"), {"pets": []})
    return str(tmp_path)


@pytest.fixture
def server(program, monkeypatch):
    import aoqi_sim.webserver as ws
    from aoqi_sim.webserver import make_server

    manager = FakeManager()
    monkeypatch.setattr(ws, "RECOMMEND_MANAGER", manager)
    monkeypatch.setattr(ws, "RECOMMEND_RULES_PATH", os.path.join(program, "rules.json"))
    monkeypatch.setattr(ws, "RECOMMEND_EXPERIENCE_DIR", os.path.join(program, "exp"))
    # 静态文件由 make_server 自己读磁盘，这里把真实 web/ 目录指给服务端（get() 只解析 JSON，
    # 前端文件在 test_frontend_m4_wiring 里用 read_text 读，不走 get）。
    srv = make_server(program, 0, WEB_DIR, program)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1], manager, program
    finally:
        srv.shutdown()
        srv.server_close()


def get(url):
    try:
        with OPENER.open(url) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def post(url, body, headers=None):
    data = json.dumps(body).encode("utf-8")
    request_headers = {"Content-Type": "application/json"}
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers, method="POST")
    try:
        with OPENER.open(request) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_solvers_api(server):
    """GET /api/recommend/solvers：四个新求解器后端 + 依赖表 + Python 版本 + 红线。

    2026-12-07 旧版局部搜索（legacy）已整体移除，能力表里不再有它；默认后端统一 pymoo。
    """
    base, _manager, _program = server
    status, data = get(base + "/api/recommend/solvers")
    assert status == 200
    assert data["ok"] is True and data["available"] is True
    names = [item["solver"] for item in data["solvers"]]
    assert names == ["pymoo", "pymoo_ga", "map_elites", "pyribs"]
    assert "legacy" not in names
    assert isinstance(data["python"]["version"], str) and data["python"]["version"]
    assert set(data["dependencies"]) == {"ortools", "pymoo", "ribs"}
    assert data["redlines"] == list(ac.REDLINES)
    assert data["wilson_reference_only"] is True
    assert data["defaults"] == {"recommend": "pymoo", "sweep": "pymoo"}
    for row in data["solvers"]:
        if not row["available"]:
            assert row["missing"]
        assert row["note"]


def test_rules_api_includes_solvers(server):
    """GET /api/recommend/rules 附带 solvers 字段（一次加载即知可用后端）。"""
    base, _manager, _program = server
    status, data = get(base + "/api/recommend/rules")
    assert status == 200
    assert len(data["modes"]) == 3
    assert data["redlines"] == list(ac.REDLINES)
    assert data["wilson_reference_only"] is True
    assert "solvers" in data and data["solvers"]["solvers"]
    assert data["solvers"]["python"]["version"]


def test_solvers_api_route_not_shadowed(server):
    """/api/recommend/solvers 不能被 /api/recommend/jobs/ 的 startswith 分支吞掉。"""
    base, _manager, _program = server
    status, data = get(base + "/api/recommend/solvers")
    assert status == 200 and "solvers" in data
    status, _data = get(base + "/api/recommend/jobs/nope")
    assert status == 404


def test_jobs_api_passes_through_m4_fields(server):
    """POST /api/recommend/jobs 原样透传 solver / 必带 / 速度余量 / 零模板 / 落盘。"""
    base, manager, _program = server
    status, data = post(base + "/api/recommend/jobs", {
        "mode": "ranked", "budget": "fast", "solver": "pymoo",
        "must_include_species": [7788, 7789], "speed_margin_min": 80,
        "zero_template": True, "collect_experience": True})
    assert status == 200 and data["job_id"] == "fake-r"
    kind, body = manager.calls[-1]
    assert kind == "recommend"
    assert body["solver"] == "pymoo"
    assert body["must_include_species"] == [7788, 7789]
    assert body["speed_margin_min"] == 80
    assert body["zero_template"] is True
    assert body["collect_experience"] is True
    assert data["redlines"] == list(ac.REDLINES)


def test_sweep_api_passes_through_m4_fields(server):
    """POST /api/recommend/sweep/jobs 透传环境池后端与互补阵容包参数。"""
    base, manager, _program = server
    status, data = post(base + "/api/recommend/sweep/jobs", {
        "mode": "all", "seeds": 1, "solver": "map_elites",
        "must_include_species": "7788 7789", "portfolio_size": 5, "anchor_size": 20})
    assert status == 200 and data["job_id"] == "fake-s"
    kind, body = manager.calls[-1]
    assert kind == "sweep"
    assert body["solver"] == "map_elites"
    # HTTP 层只做透传（FakeManager 收原始 body）；归一化在 JobManager 里做，
    # 下面用 validate_sweep_payload 复核同一条请求体的解析结果。
    assert body["must_include_species"] == "7788 7789"
    assert body["portfolio_size"] == 5 and body["anchor_size"] == 20
    params = rj.validate_sweep_payload(body)
    assert params["must_include_species"] == [7788, 7789]
    assert params["collect_experience"] is True


def test_jobs_api_rejects_bad_m4_fields():
    """非法新字段在**校验层**一律 400（中文原因）。

    直接用 `validate_*_payload` 断言（与 HTTP 层同一套入口）：`JobManager.start_*`
    拿到 `JobError` 时 webserver 转 400，这条链路由 `test_p4_jobs_api` 的既有用例覆盖。
    """
    with pytest.raises(rj.JobError) as excinfo:
        rj.validate_recommend_payload({"mode": "ranked", "solver": "map_elites"})
    assert "solver" in str(excinfo.value)
    with pytest.raises(rj.JobError) as excinfo:
        rj.validate_recommend_payload({"mode": "ranked", "speed_margin_min": 99999})
    assert "speed_margin_min" in str(excinfo.value)
    for body in ({"mode": "all", "solver": "bogus_solver"}, 
                 {"mode": "all", "portfolio_size": 99},
                 {"mode": "all", "anchor_size": 2}):
        with pytest.raises(rj.JobError):
            rj.validate_sweep_payload(body)


def test_jobs_api_requires_local_origin(server):
    """外站 Origin 一律 400（红线：本机接口不接跨站请求）。"""
    base, manager, _program = server
    status, _data = post(base + "/api/recommend/jobs",
                         {"mode": "ranked", "solver": "pymoo"},
                         headers={"Origin": "http://evil.example"})
    assert status == 400
    assert not manager.calls


def test_frontend_m4_wiring(server):
    """前端静态资源里确实注册了求解器控件与徽章（防止只改后端忘了页面）。

    直接读磁盘（`web/` 目录），不走 HTTP：`get()` 只解析 JSON，静态文件是 text/javascript。
    """
    _base, _manager, _program = server
    for name, needles in (
            ("js/recommend/home.js",
             ("solver-select", "must-include-input", "speed-margin-input",
              "zero-template-toggle", "collect-experience-toggle",
              "/api/recommend/solvers", "result-badge")),
            ("js/recommend/data.js",
             ("must_include_species", "speed_margin_min", "portfolio_size",
              "collect_experience", "portfolioView", "solverBadges")),
            ("app.css", (".rec-badge", ".rec-portfolio", ".rec-solver-row"))):
        text = (open(os.path.join(WEB_DIR, name), encoding="utf-8").read())
        for needle in needles:
            assert needle in text, (name, needle)
