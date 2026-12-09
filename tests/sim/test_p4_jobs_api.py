# -*- coding: utf-8 -*-
"""Phase 4：养成差异提醒器 + 异步任务管理器 + /api/recommend/* HTTP 集成测试。"""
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
from aoqi_sim.webserver import make_server

from tests.sim.test_arena_data import arena_rank_data, defend, qc_rank_data, write_json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_DIR = os.path.join(ROOT, "web")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _pet(race, **more):
    stargod = [{"index": index + 1, "id": 70 + index, "name": "星神%d" % index, "level": 8,
                "active": True} for index in range(8)]
    pet = {"instance_id": race % 10000, "race_id": race, "base_race_id": race,
           "name": "精灵%d" % race, "level": 120, "power": 40000, "power_max": 45000,
           "strengthen_power": 120, "resist_power": 90,
           "stargod": "#".join("%d:8:%d" % (70 + index, 70 + index) for index in range(8)),
           "astrolabe": "0:1|1:1#357:1:1|1:1", "shenjue": "1107#1#6|8:7", "badge": "611:7#621:1",
           "progression": {"stargod": stargod,
                           "astrolabe": [{"segment": 1, "id": 0, "name": "星迹·核心",
                                          "kind": "核心", "lit": True},
                                         {"segment": 2, "id": 357, "name": "星灵·生命",
                                          "kind": "星灵", "lit": True}],
                           "badge": [{"slot": 1, "id": 611, "name": "元魂", "level": 7,
                                      "active": True}],
                           "shenjue": {"id": 1107, "name": "源兽", "star_level": 8,
                                       "stage_level": 7},
                           "summary": {}}}
    pet.update(more)
    return pet


ROSTER = {"pets": [
    _pet(7532),
    _pet(7648, level=90, power=1000, strengthen_power=0, resist_power=0,
         progression={"stargod": [], "astrolabe": [{"segment": 2, "id": 355, "kind": "星灵",
                                                    "name": "星灵·闪避", "lit": False}],
                      "badge": [{"slot": 1, "id": 611, "name": "元魂", "level": 7,
                                 "active": False}],
                      "shenjue": {"id": 0}, "summary": {}}),
]}
CODE = cand_mod.code_from_lineup([{"slot": 0, "race": 7532}, {"slot": 1, "race": 7648}])[0]


# ---------------------------------------------------------------- 养成差异

def test_analyze_build_gaps_structured():
    result = rj.analyze_build_gaps(code=CODE, roster=ROSTER,
                                   opponent={"uid": 1, "name": "目标",
                                             "records": [{"xzdl": 500000}]})
    assert result["available"] is True
    assert result["summary"]["total"] == 2 and result["summary"]["owned"] == 2
    assert result["redlines"] == [ac.REDLINE_SIM, ac.REDLINE_PROGRESSION]
    assert result["wilson_reference_only"] is True
    assert "觉醒" in " ".join(result["unavailable_fields"])
    owned = result["items"][0]
    assert owned["species_id"] == 7532 and owned["owned"] is True
    assert owned["level"] == 120 and owned["power"] == 40000
    weak = result["items"][1]
    fields = [gap["field"] for gap in weak["gaps"]]
    assert weak["severity"] == "high"
    for field in ("level", "power", "stargod", "astrolabe", "badge", "shenjue",
                  "strengthen_power", "resist_power"):
        assert field in fields, (field, fields)
    assert result["reference"]["power_mean"] == 500000
    assert result["items"][0]["pos"] == 1 and result["items"][0]["slot"] == 0


def test_analyze_build_gaps_missing_in_roster():
    result = rj.analyze_build_gaps(code=CODE, roster={"pets": [_pet(7532)]})
    missing = result["items"][1]
    assert missing["owned"] is False and missing["severity"] == "high"
    assert missing["gaps"][0]["field"] == "owned"
    assert "未拥有" in missing["summary"]


def test_analyze_build_gaps_roster_path_and_errors(tmp_path):
    path = str(tmp_path / "roster.json")
    write_json(path, ROSTER)
    result = rj.analyze_build_gaps(code=CODE, roster_path=path)
    assert result["available"] is True
    with pytest.raises(ValueError):
        rj.analyze_build_gaps(code=CODE, roster_path=str(tmp_path / "nope.json"))
    with pytest.raises(ValueError):
        rj.analyze_build_gaps(roster=ROSTER)          # 没给 lineup/code


def test_analyze_build_gaps_banned_marked():
    result = rj.analyze_build_gaps(code=CODE, roster=ROSTER,
                                   bans={"banned_species": [7532]})
    item = result["items"][0]
    assert any(gap["field"] == "banned" for gap in item["gaps"])
    assert item["severity"] == "high"
    # 禁选高危必须体现在摘要与 counts 里（不能 severity=high 但 summary 说「未发现明显差距」）
    assert item["summary"] != "未发现明显差距"
    assert "禁用名单" in item["summary"]
    assert result["summary"]["high"] >= 1
    assert result["summary"]["high"] == sum(
        1 for row in result["items"] if row["severity"] == "high")
    assert result["summary"]["low"] == sum(
        1 for row in result["items"] if row["severity"] == "low")


# ---------------------------------------------------------------- 任务管理器

def _wait(manager, job_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = manager.get(job_id)
        if job and job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("任务在 %.1f 秒内没有结束：%r" % (timeout, manager.get(job_id)))


def _opponent():
    return {"uid": 9, "name": "甲", "cf": {"ps": "0#0#0#0#0#0#0#0#0"}, "cl": []}


def test_job_manager_recommend_completes_and_embeds_gaps():
    def runner(**kwargs):
        kwargs["progress"]("加载资源…")
        kwargs["progress"]("生成候选…")
        kwargs["progress"]("粗筛…")
        top = [{"rank": rank, "formation_code": CODE, "code": CODE,
                "lineup": {"mains": [{"slot": 0, "race": 7532}], "links": []}}
               for rank in range(1, 5)]
        return {"ok": True, "mode": kwargs["mode"],
                "candidates": {"total": 12, "legal": 4},
                "top": top, "rows": [], "warnings": []}

    manager = rj.JobManager(context_factory={"roster": ROSTER}, runner=runner)
    job = manager.start_recommend({"mode": "legend", "budget": "fast",
                                   "opponent": _opponent()})
    assert job["kind"] == "recommend" and job["status"] in ("running", "completed")
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed" and final["percent"] == 100.0
    result = final["result"]
    assert result["wilson_reference_only"] is True
    assert result["redlines"] == [ac.REDLINE_SIM, ac.REDLINE_PROGRESSION]
    assert result["top"][0]["lineup"]["mains"][0]["name"] == "精灵7532"
    assert result["build_gaps"]["1"]["available"] is True
    assert result["build_gaps"]["4"]["available"] is True
    assert result["build_gaps"]["1"]["items"][0]["species_id"] == 7532
    assert manager.list(kind="recommend")[0]["job_id"] == job["job_id"]
    assert manager.get("nope") is None


def test_job_manager_recommend_cancel():
    def runner(**kwargs):
        for _ in range(200):
            kwargs["progress"]("加载资源…")
            time.sleep(0.01)
        return {"ok": True, "top": []}

    manager = rj.JobManager(context_factory={"roster": ROSTER}, runner=runner)
    job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                   "opponent": _opponent()})
    time.sleep(0.05)
    cancelled = manager.cancel(job["job_id"])
    assert cancelled["cancel_requested"] is True
    final = _wait(manager, job["job_id"], timeout=8)
    assert final["status"] == "cancelled"
    assert manager.cancel("nope") is None


def test_job_manager_sweep_completes_and_cancel():
    def sweep_runner(**kwargs):
        kwargs["progress_cb"]({"phase": "candidates", "done": 0, "total": 2, "percent": 5,
                               "message": "准备评估"})
        kwargs["progress_cb"]({"phase": "running", "done": 2, "total": 2, "percent": 100,
                               "message": "完成"})
        return {"ok": True, "cancelled": False, "done_jobs": 2, "total_jobs": 2,
                "ranking": [{"rank": 1, "formation_code": "AQXLEGEND"}], "mode": kwargs["mode"]}

    manager = rj.JobManager(context_factory={"roster": ROSTER}, sweep_runner=sweep_runner)
    job = manager.start_sweep({"mode": "all", "seeds": 1})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed"
    assert final["result"]["ranking"][0]["rank"] == 1
    assert final["done"] == 2 and final["total"] == 2

    def slow_sweep(**kwargs):
        while not kwargs["cancel_check"]():
            time.sleep(0.01)
        return {"ok": True, "cancelled": True, "done_jobs": 0, "total_jobs": 2, "ranking": []}

    manager2 = rj.JobManager(context_factory={"roster": ROSTER}, sweep_runner=slow_sweep)
    job2 = manager2.start_sweep({"mode": "all", "seeds": 1})
    time.sleep(0.05)
    manager2.cancel(job2["job_id"])
    final2 = _wait(manager2, job2["job_id"], timeout=5)
    assert final2["status"] == "cancelled"
    assert final2["result"]["cancelled"] is True


@pytest.mark.parametrize("payload,needle", [
    ({"mode": "duel"}, "未知模式"),
    ({"mode": "ranked", "budget": "turbo"}, "预算档位"),
    ({"mode": "ranked", "banned_species": ["abc"]}, "banned_species"),
])
def test_job_manager_validation_errors(payload, needle):
    manager = rj.JobManager(context_factory={"roster": ROSTER}, runner=lambda **k: {})
    with pytest.raises(rj.JobError) as excinfo:
        manager.start_recommend(payload)
    assert needle in str(excinfo.value) or "应为" in str(excinfo.value)


def test_job_manager_sweep_validation_error():
    manager = rj.JobManager(context_factory={"roster": ROSTER}, sweep_runner=lambda **k: {})
    with pytest.raises(rj.JobError):
        manager.start_sweep({"mode": "all", "weight_mode": "mystery"})


def test_run_recommend_mode_scene_and_explicit_bi(tmp_path):
    """显式 mode、未显式 scene：经典/传奇库内守阵都按 mode 场景跑，不炸 ValueError；显式 bi 生效。"""
    capture = tmp_path / "capture"
    capture.mkdir(parents=True, exist_ok=True)
    write_json(str(capture / "roster-classic-zone1-rank-data.json"),
               arena_rank_data(defends=[defend(name="甲", uid=101, rank=1)]))
    write_json(str(capture / "roster-legend-zone1-rank-data.json"),
               arena_rank_data(defends=[defend(name="乙", uid=201, rank=1)]))
    write_json(str(capture / "roster-paiwei-rank-data.json"),
               qc_rank_data(defends=[defend(name="丙", uid=301, rank=1, buff_id=25)]))
    captured = {}

    def runner(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "top": [], "rows": [], "warnings": []}

    for opponent_id in ("classic-zone1:101", "legend-zone1:201"):
        captured.clear()
        manager = rj.JobManager(context_factory={"roster": ROSTER},
                                capture_dir=str(capture), runner=runner)
        job = manager.start_recommend({"mode": "ranked", "budget": "fast",
                                       "opponent_id": opponent_id, "bi": 25})
        final = _wait(manager, job["job_id"])
        assert final["status"] == "completed", (opponent_id, final["error"])
        assert captured["scene_name"] == "排位赛", opponent_id
        assert captured["opponent"]["defense_buff"] == 25, opponent_id
    # 自动挑守阵（不传 opponent_id）时，显式 bi 同样注入
    captured.clear()
    manager = rj.JobManager(context_factory={"roster": ROSTER},
                            capture_dir=str(capture), runner=runner)
    job = manager.start_recommend({"mode": "ranked", "budget": "fast", "bi": 22})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert captured["scene_name"] == "排位赛"
    assert captured["opponent"]["defense_buff"] == 22
    # 16_24_F 经典/传奇共用协议：用户切到传奇竞技场（5+1）即使请求里残留旧 scene="经典竞技场"，
    # 也应以 mode 为准映射为「传奇竞技场」，不炸模式与场景不一致
    captured.clear()
    manager_live = rj.JobManager(context_factory={"roster": ROSTER},
                                 capture_dir=str(capture), runner=runner)
    job_live = manager_live.start_recommend({
        "mode": "arena_legend", "budget": "fast", "scene": "经典竞技场",
        "opponent": _opponent(),
    })
    final_live = _wait(manager_live, job_live["job_id"])
    assert final_live["status"] == "completed", final_live["error"]
    assert captured["scene_name"] == "传奇竞技场"


def test_run_sweep_passes_saved_bans_options():
    captured = {}

    def sweep_runner(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "cancelled": False, "done_jobs": 0, "total_jobs": 0,
                "ranking": []}

    manager = rj.JobManager(context_factory={"roster": ROSTER},
                            capture_dir="capture", sweep_runner=sweep_runner)
    job = manager.start_sweep({"mode": "ranked", "seeds": 1})
    final = _wait(manager, job["job_id"])
    assert final["status"] == "completed", final["error"]
    assert captured["bans"] is None
    assert captured["use_saved_bans"] is True

    captured.clear()
    manager2 = rj.JobManager(context_factory={"roster": ROSTER},
                             capture_dir="capture", sweep_runner=sweep_runner)
    job2 = manager2.start_sweep({"mode": "ranked", "seeds": 1, "use_saved_bans": False})
    final2 = _wait(manager2, job2["job_id"])
    assert final2["status"] == "completed", final2["error"]
    assert captured["use_saved_bans"] is False


# ---------------------------------------------------------------- HTTP 集成

class FakeManager(object):
    def __init__(self):
        self.jobs = {}

    def list(self, kind=None, limit=20):
        return [job for job in self.jobs.values() if kind in (None, job.get("kind"))]

    def running(self):
        return [job for job in self.jobs.values() if job.get("status") == "running"]

    def start_recommend(self, body):
        job = {"job_id": "fake1", "kind": "recommend", "status": "running", "percent": 10,
               "phase": "准备", "params": body, "wilson_reference_only": True,
               "redlines": list(ac.REDLINES)}
        self.jobs["fake1"] = job
        return job

    def start_sweep(self, body):
        job = {"job_id": "fake2", "kind": "sweep", "status": "running", "percent": 5,
               "phase": "准备", "params": body}
        self.jobs["fake2"] = job
        return job

    def get(self, job_id):
        return self.jobs.get(job_id)

    def cancel(self, job_id):
        job = self.jobs.get(job_id)
        if job:
            job["status"] = "cancelled"
        return job


class StubWatcher(object):
    def state(self):
        return {"phase": "watching", "latest": "k1", "snapshots": []}

    def snapshot(self, key):
        if key != "k1":
            return None
        return {"key": "k1", "cmd": "16_6_2", "mode": "paiwei", "uid": 9, "name": "甲",
                "found_at": 1700000000, "power": 400000,
                "item": {"uid": 9, "name": "甲", "buff_id": 25,
                         "formation": {"ps": "1#0#0#0#0#0#0#0#0", "addpi": 6},
                         "pets": [{"id": 1, "r": 7532, "n": "极", "lv": 120}]},
                "formation": {"ps": [{"p": 0, "r": 7532}], "sc": {}},
                "names": {"7532": "极"}}


@pytest.fixture
def program(tmp_path):
    capture = tmp_path / "capture"
    capture.mkdir(parents=True, exist_ok=True)
    # 文件名必须带 classic-zone1 线索，arena.load 才能把这份 rank-data 归到任务
    write_json(str(capture / "roster-classic-zone1-rank-data.json"),
               arena_rank_data(defends=[defend(name="甲", uid=101, rank=1)]))
    write_json(str(tmp_path / "output" / "roster.json"), ROSTER)
    return str(tmp_path)


@pytest.fixture
def server(program, monkeypatch):
    import aoqi_sim.webserver as ws
    manager = FakeManager()
    monkeypatch.setattr(ws, "RECOMMEND_MANAGER", manager)
    monkeypatch.setattr(ws, "RECOMMEND_RULES_PATH", os.path.join(program, "rules.json"))
    monkeypatch.setattr(ws, "LIVE_WATCHER", StubWatcher())
    srv = make_server(program, 0, WEB_DIR, program)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1], manager
    finally:
        srv.shutdown()
        srv.server_close()


def get(url):
    try:
        with OPENER.open(url) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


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


def test_rules_api(server):
    base, _manager = server
    status, body = get(base + "/api/recommend/rules")
    data = json.loads(body)
    assert status == 200 and len(data["modes"]) == 3
    assert data["redlines"] == list(ac.REDLINES) and data["wilson_reference_only"] is True
    status, data = post(base + "/api/recommend/rules",
                        {"mode": "legend", "banned_species": [7532],
                         "banned_heroes": [307605], "banned_psychics": []})
    assert status == 200
    legend = [item for item in data["modes"] if item["mode"] == "arena_legend"][0]
    assert legend["bans"]["banned_species"] == [7532]
    assert legend["persisted_bans"]["banned_heroes"] == [307605]
    status, _body = post(base + "/api/recommend/rules", {"mode": "duel"})
    assert status == 400
    status, _body = post(base + "/api/recommend/rules", {"mode": "ranked", "banned_species": ["x"]})
    assert status == 400
    status, _body = post(base + "/api/recommend/rules", {"mode": "ranked"},
                         headers={"Origin": "http://evil.example"})
    assert status == 400


def test_opponents_api(server):
    base, _manager = server
    status, body = get(base + "/api/recommend/opponents?mode=all&limit=5")
    data = json.loads(body)
    assert status == 200 and data["total"] == 1
    item = data["opponents"][0]
    assert item["name"] == "甲" and item["mode"] == "arena_classic"
    assert item["formation"]["ps"]
    status, body = get(base + "/api/recommend/opponents?mode=ranked")
    assert json.loads(body)["total"] == 0
    status, body = get(base + "/api/recommend/opponents?q=101")
    assert json.loads(body)["total"] == 1


def test_live_opponent_api(server):
    base, _manager = server
    status, body = get(base + "/api/recommend/live-opponent")
    data = json.loads(body)
    assert status == 200 and data["available"] is True
    assert data["mode"] == "ranked" and data["bi"] == 25
    assert data["opponent"]["uid"] == 9
    assert data["redlines"] == list(ac.REDLINES)


def test_jobs_api(server):
    base, manager = server
    status, data = post(base + "/api/recommend/jobs", {"mode": "legend", "budget": "fast"})
    assert status == 200 and data["job_id"] == "fake1"
    status, body = get(base + "/api/recommend/jobs/fake1")
    assert status == 200 and json.loads(body)["kind"] == "recommend"
    status, body = get(base + "/api/recommend/jobs")
    assert status == 200 and json.loads(body)["jobs"][0]["job_id"] == "fake1"
    status, _body = get(base + "/api/recommend/jobs/nope")
    assert status == 404
    status, data = post(base + "/api/recommend/jobs/fake1/cancel", {})
    assert status == 200 and data["job"]["status"] == "cancelled"
    status, _body = post(base + "/api/recommend/jobs/nope/cancel", {})
    assert status == 404
    status, data = post(base + "/api/recommend/sweep/jobs", {"mode": "all", "seeds": 1})
    assert status == 200 and data["job_id"] == "fake2"
    status, body = get(base + "/api/recommend/sweep/jobs/fake2")
    assert status == 200 and json.loads(body)["kind"] == "sweep"
    status, body = get(base + "/api/recommend/sweep/jobs")
    assert status == 200 and json.loads(body)["jobs"][0]["job_id"] == "fake2"


def test_build_gaps_api(server):
    base, _manager = server
    status, data = post(base + "/api/recommend/build-gaps", {"formation_code": CODE})
    assert status == 200 and data["available"] is True
    assert data["items"][0]["species_id"] == 7532
    assert data["redlines"] == [ac.REDLINE_SIM, ac.REDLINE_PROGRESSION]
    status, data = post(base + "/api/recommend/build-gaps", {})
    assert status == 400


def test_formation_code_api(server):
    base, _manager = server
    status, data = post(base + "/api/recommend/formation-code", {
        "lineup": {"mains": [{"slot": 0, "race": 7532}, {"slot": 1, "race": 7648}],
                   "links": [], "hero": None, "psychic": None}})
    assert status == 200
    assert data["code_roundtrip_ok"] is True
    assert data["note"] == ac.REDLINE_PROGRESSION
    assert data["redlines"] == list(ac.REDLINES)
    assert data["wilson_reference_only"] is True
    assert cand_mod.roundtrip_ok(data["formation_code"])
    status, data = post(base + "/api/recommend/formation-code", {"code": data["formation_code"]})
    assert status == 200 and data["code_roundtrip_ok"] is True
    assert data["redlines"] == list(ac.REDLINES)
    assert data["wilson_reference_only"] is True
    assert data["note"] == ac.REDLINE_PROGRESSION
    status, _body = post(base + "/api/recommend/formation-code", {"lineup": {"mains": []}})
    assert status == 400


def test_frontend_static_registration(server):
    base, _manager = server
    status, body = get(base + "/")
    assert status == 200 and 'href="#/recommend"' in body
    status, body = get(base + "/js/main.js")
    assert status == 200 and "recommendHome" in body and '"recommend": recommendHome' in body
    status, body = get(base + "/js/recommend/home.js")
    assert status == 200 and "单守阵推荐" in body
    status, body = get(base + "/js/recommend/data.js")
    assert status == 200 and "模拟参考，不承诺真实胜率" in body
    status, body = get(base + "/app.css")
    assert status == 200 and ".rec-redline" in body

# ---------------------------------------------------------------- Phase 2：P2-5 holdout / 基线透传

def test_validate_recommend_payload_holdout_defaults_to_zero():
    """P2-5：未传 holdout_seeds 时**不写死 0**（2026-12-09 起继承 preset 默认值）。

    口径变化：旧行为是「未传 → 0」，于是 Web 端永远没有独立验证集；新行为是
    「未传 → None（继承求解器 preset：standard 10 / deep 16 / fast 0）」、
    「显式传 0 → 真的关闭」。越界仍然 400（见下一条用例）。
    """
    params = rj.validate_recommend_payload({})
    assert params["holdout_seeds"] is None, "未传时应继承 preset 默认值，而不是写死 0"
    assert params["baseline_codes"] == []
    assert params["baseline_file"] is None
    # 显式 0 仍然表示「关闭」，必须原样透传
    assert rj.validate_recommend_payload({"holdout_seeds": 0})["holdout_seeds"] == 0


def test_validate_recommend_payload_accepts_holdout_and_baselines():
    """P2-5：显式 holdout_seeds / baseline_codes / baseline_file 原样透传。"""
    params = rj.validate_recommend_payload({
        "holdout_seeds": 30, "baseline_codes": ["AQ1LEGEND", " AQ2LEGEND "],
        "baseline_file": " baselines.txt "})
    assert params["holdout_seeds"] == 30
    assert params["baseline_codes"] == ["AQ1LEGEND", "AQ2LEGEND"]
    assert params["baseline_file"] == "baselines.txt"


@pytest.mark.parametrize("value", [101, -1])
def test_validate_recommend_payload_rejects_bad_holdout(value):
    """P2-5：holdout_seeds 越界一律 400（JobError）。"""
    with pytest.raises(rj.JobError):
        rj.validate_recommend_payload({"holdout_seeds": value})

