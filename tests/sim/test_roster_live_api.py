# -*- coding: utf-8 -*-
"""背包内存自动同步 HTTP 集成：/api/roster/live*、Origin 拒绝、make_server 自启开关、推荐前快扫兜底。

用假 RosterLiveSync（不碰真实进程）+ FakeManager（不跑真求解），纯离线。
"""
import datetime
import json
import os
import threading
import urllib.error
import urllib.request

import pytest

import aoqi_sim.webserver as ws
from aoqi_sim.webserver import SimContext, make_server
from tests.sim.test_p4_jobs_api import FakeManager, ROSTER, WEB_DIR, program as _program_fixture  # noqa: F401

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class FakeSync(object):
    def __init__(self, phase="watching", generated_at=None, scan_result=None, fail_scan=False):
        self._phase = phase
        self._generated_at = generated_at or datetime.datetime.now().isoformat(timespec="seconds")
        self._scan_result = scan_result or {"ok": True, "synced": True, "reason": "scanned"}
        self._fail_scan = fail_scan
        self.start_calls = 0
        self.stop_calls = 0
        self.scan_calls = []

    def state(self):
        return {"phase": self._phase, "supported": True, "auto_enabled": True, "pid": 4242,
                "window_title": "Air奥奇传说", "roster_generated_at": self._generated_at,
                "roster_count": 142, "warehouse_pending_count": 3,
                "session_stats": {"scans": 1, "frames": 5, "writes": 2, "updated": 8, "added": 1},
                "last_summary": "本次更新 6 只", "notes": [], "error": None}

    def start(self):
        self.start_calls += 1
        self._phase = "watching"
        return self.state()

    def stop(self, timeout=3.0):
        self.stop_calls += 1
        self._phase = "stopped"
        return self.state()

    def scan_now(self, timeout=2.0):
        self.scan_calls.append(timeout)
        if self._fail_scan:
            raise RuntimeError("假同步扫描爆炸")
        result = dict(self._scan_result)
        result.setdefault("state", self.state())
        return result


def _get(url):
    try:
        with OPENER.open(url) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _post(url, body, headers=None):
    data = json.dumps(body).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    req_headers.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with OPENER.open(req) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    fake = FakeSync()
    monkeypatch.setattr(ws, "ROSTER_LIVE_SYNC", fake)
    manager = FakeManager()
    monkeypatch.setattr(ws, "RECOMMEND_MANAGER", manager)
    monkeypatch.setattr(ws, "RECOMMEND_RULES_PATH", os.path.join(str(tmp_path), "rules.json"))
    srv = make_server(str(tmp_path), 0, WEB_DIR, str(tmp_path))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1], fake, manager
    finally:
        srv.shutdown()
        srv.server_close()


def test_roster_live_routes_and_origin(live_server):
    base, fake, _manager = live_server
    status, data = _get(base + "/api/roster/live")
    assert status == 200 and data["phase"] == "watching" and data["roster_count"] == 142
    status, data = _post(base + "/api/roster/live/scan", {}, {"Origin": "http://127.0.0.1:8765"})
    assert status == 200 and data["ok"] is True and data["synced"] is True
    assert fake.scan_calls == [3.0]
    # 跨域 Origin 一律拒绝（与 live 同口径走 _check_local_origin → 400）
    for path in ("/api/roster/live/start", "/api/roster/live/stop", "/api/roster/live/scan"):
        status, data = _post(base + path, {}, {"Origin": "http://evil.example"})
        assert status == 400 and "本机" in data["error"], (path, status, data)
    assert fake.start_calls == 0 and fake.stop_calls == 0 and fake.scan_calls == [3.0]
    status, data = _post(base + "/api/roster/live/start", {}, {"Origin": "http://127.0.0.1:8765"})
    assert status == 200 and fake.start_calls == 1
    status, data = _post(base + "/api/roster/live/stop", {}, {"Origin": "http://127.0.0.1:8765"})
    assert status == 200 and fake.stop_calls == 1


def test_make_server_auto_default_off_and_on_stops_on_close(tmp_path, monkeypatch):
    fake_off = FakeSync()
    monkeypatch.setattr(ws, "ROSTER_LIVE_SYNC", fake_off)
    srv = make_server(str(tmp_path), 0, WEB_DIR, str(tmp_path), roster_live_auto=False)
    assert fake_off.start_calls == 0
    srv.server_close()
    assert fake_off.stop_calls == 1   # server_close 统一停（即使没自启也幂等停一次）
    fake_on = FakeSync()
    monkeypatch.setattr(ws, "ROSTER_LIVE_SYNC", fake_on)
    srv2 = make_server(str(tmp_path), 0, WEB_DIR, str(tmp_path), roster_live_auto=True)
    assert fake_on.start_calls == 1
    srv2.server_close()
    assert fake_on.stop_calls == 1


def test_recommend_start_triggers_prescan_when_watching(live_server):
    base, fake, manager = live_server
    status, data = _post(base + "/api/recommend/jobs", {"mode": "ranked", "opponent": {"uid": 1}})
    assert status == 200 and "job_id" in data
    assert fake.scan_calls == [2.0]


def test_recommend_start_prescan_failure_does_not_block(live_server):
    base, fake, _manager = live_server
    fake._fail_scan = True
    status, data = _post(base + "/api/recommend/jobs", {"mode": "ranked", "opponent": {"uid": 1}})
    assert status == 200 and "job_id" in data
    assert fake.scan_calls == [2.0]


def test_recommend_start_no_prescan_when_stopped_and_fresh(live_server):
    base, fake, _manager = live_server
    fake._phase = "stopped"
    status, _data = _post(base + "/api/recommend/jobs", {"mode": "ranked", "opponent": {"uid": 1}})
    assert status == 200
    assert fake.scan_calls == []


def test_recommend_start_prescan_when_stale_even_stopped(live_server):
    base, fake, _manager = live_server
    fake._phase = "stopped"
    fake._generated_at = (datetime.datetime.now() - datetime.timedelta(days=5)).isoformat(timespec="seconds")
    status, _data = _post(base + "/api/recommend/jobs", {"mode": "ranked", "opponent": {"uid": 1}})
    assert status == 200
    assert fake.scan_calls == [2.0]


def test_web_main_create_server_wires_roster_live_auto(tmp_path, monkeypatch):
    import web_main
    fake = FakeSync()
    monkeypatch.setattr(ws, "ROSTER_LIVE_SYNC", fake)
    program = str(tmp_path)
    os.makedirs(os.path.join(program, "output"), exist_ok=True)
    os.makedirs(os.path.join(program, "cache"), exist_ok=True)
    srv = web_main.create_server(port=0, root=os.path.join(program, "output"),
                                 cache=os.path.join(program, "cache"), roster_dir=program,
                                 capture_dir=program, pvp_export=False, roster_live_auto=True)
    try:
        assert fake.start_calls == 1
    finally:
        srv.server_close()
    assert fake.stop_calls == 1


def test_roster_live_sync_isolated_by_paths_when_hook_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "ROSTER_LIVE_SYNC", None)
    monkeypatch.setattr(ws, "_ROSTER_LIVE_BY_KEY", {})
    dir_a = os.path.join(str(tmp_path), "a")
    dir_b = os.path.join(str(tmp_path), "b")
    for d in (dir_a, dir_b):
        os.makedirs(os.path.join(d, "output"), exist_ok=True)
        os.makedirs(os.path.join(d, "cache"), exist_ok=True)
    sim_a = SimContext(dir_a, os.path.join(dir_a, "cache"), 8001, roster_dir=dir_a, capture_dir=dir_a)
    sim_b = SimContext(dir_b, os.path.join(dir_b, "cache"), 8001, roster_dir=dir_b, capture_dir=dir_b)
    srv_a = make_server(dir_a, 0, WEB_DIR, dir_a, sim=sim_a, roster_live_auto=True)
    srv_b = make_server(dir_b, 0, WEB_DIR, dir_b, sim=sim_b, roster_live_auto=True)
    try:
        assert ws.ROSTER_LIVE_SYNC is None
        sync_a = srv_a.roster_live_sync
        sync_b = srv_b.roster_live_sync
        assert sync_a is not sync_b
        assert sync_a.roster_path != sync_b.roster_path
        assert os.path.abspath(dir_a) in sync_a.roster_path and os.path.abspath(dir_b) in sync_b.roster_path
        assert ws._roster_live_sync(sim_a, dir_a) is sync_a
        assert ws._roster_live_sync(sim_b, dir_b) is sync_b
    finally:
        srv_a.server_close()
        srv_b.server_close()
    assert sync_a.state()["phase"] == "stopped"
    assert sync_b.state()["phase"] == "stopped"

