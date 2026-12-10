# -*- coding: utf-8 -*-
"""背包与仓库精灵内存自动同步（方案 C）单测：假采集器 + 假解码器，纯离线、无真实进程。

冷启动不丢旧帧（绝不调 warmup）、增量合并、防抖单次写盘、无变化跳过写盘、
手动刷新时间戳、损坏拒绝覆盖、多份历史背包提示、start/stop 幂等、scan_now 三种结局、
PID 退出重连、不写 roster.xlsx、auto_enabled 环境变量。
"""
import json
import os
import threading
import time

import pytest

from aoqi_client.gamemsg import parse_pet
from aoqi_client.roster_merge import load_previous
from aoqi_sim import roster_live

FP = "4461586#5040#0#6264#0#7559#0#1490#170856#480715#938921#543486"
FEP = "0.97#2.18#2.34#0.40#0.38#1.58"


def raw_pet(iid, name="精灵", zdl=1000, lv=120, race=6982):
    return {"id": iid, "n": name, "r": race, "lv": lv, "zdl": zdl, "xzdl": zdl,
            "fp": FP, "fep": FEP, "sgs": "", "astrolabe": "", "shenjue": "", "badge": ""}


def pack(*pets):
    return {"_cmd": "2_1_10", "pl": list(pets)}


def view(pet):
    return {"_cmd": "2_1_R", "r": 1, "p": pet}


def warehouse(es, ns):
    return {"_cmd": "2_1_S", "es": es, "ns": ns}


def frame(msg):
    return {"message": msg, "command": msg.get("_cmd"), "digest": "d-" + str(id(msg))}


class FakeCollector(object):
    """假采集器：队列里攒帧，scan_once 一次吐一批；可模拟扫到一半进程死掉。"""

    def __init__(self, pid=4242, frames=None, alive=True, on_scan=None):
        self.pid = pid
        self._queue = list(frames or [])
        self.alive = alive
        self.on_scan = on_scan
        self.warmup_calls = 0
        self.stop_calls = 0
        self.stats = {"scans": 0, "frames": 0}
        self.commands = roster_live_factory_commands()

    def warmup(self):
        self.warmup_calls += 1
        return 0

    def scan_once(self, full=False):
        if not self.alive:
            raise RuntimeError("进程已退出")
        if self.on_scan is not None:
            self.on_scan(self)
        batch, self._queue = self._queue[:], []
        self.stats["scans"] += 1
        self.stats["frames"] += len(batch)
        return batch

    def stop(self, timeout=2.0):
        self.stop_calls += 1
        return []


def roster_live_factory_commands():
    return ("2_1_10", "2_1_R", "2_1_S")


class FakeDecoder(object):
    """假图鉴/养成解码器：本体归并只认 6982→自身；养成给恒定零值。"""

    def __init__(self, cache_dir=None):
        self.cache_dir = cache_dir
        self.calls = 0

    def enriched_pets(self, pets):
        self.calls += 1
        warnings = []
        for pet in pets:
            pet.setdefault("base_race_id", pet.get("race_id"))
            pet.setdefault("base_name", "[灵初]" + str(pet.get("name") or ""))
            pet.setdefault("quality", "SS")
            pet["strengthen_power"] = 10
            pet["resist_power"] = 5
            pet["progression"] = None
        return warnings


def make_sync(tmp_path, collector, **kwargs):
    roster_path = str(tmp_path / "output" / "roster.json")
    decoder = kwargs.pop("decoder", None) or FakeDecoder()
    def collector_factory(root_pid, commands):
        assert root_pid == collector.pid
        assert tuple(commands) == roster_live.ROSTER_COMMANDS
        return collector
    def decoder_factory(cache_dir):
        return decoder
    params = dict(poll=0.02, idle_poll=0.02, debounce=kwargs.pop("debounce", 0.05),
                  collector_factory=collector_factory, decoder_factory=decoder_factory,
                  supported=lambda: True, finder=lambda title_part=None: {"pid": collector.pid, "title": "Air奥奇传说"})
    params.update(kwargs)
    sync = roster_live.RosterLiveSync(roster_path, str(tmp_path / "cache"), **params)
    return sync, roster_path, decoder


def read_disk(path):
    if not os.path.exists(path):
        return {"pets": []}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def wait_for(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def pet_dict(iid, name="旧精灵", zdl=500):
    pet, _ = parse_pet(raw_pet(iid, name=name, zdl=zdl))
    pet["source"] = "背包"
    pet["base_race_id"] = 6982
    pet["base_name"] = "[灵初]" + name
    pet["quality"] = "SS"
    pet["strengthen_power"] = 10
    pet["resist_power"] = 5
    return pet


def seed_disk(path, generated_at="2026-12-10T01:00:00", pending=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {"source": "capture/fake.pcapng", "captured_at": generated_at,
            "generated_at": generated_at, "resource_version": "v1", "count": 1,
            "pets": [pet_dict(99)], "formation": None, "warnings": [],
            "history": [{"source": "capture/fake.pcapng", "captured_at": generated_at, "count": 1}],
            "warehouse_pending": pending}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data


def test_cold_attach_consumes_existing_frames_without_warmup(tmp_path):
    seed_disk(str(tmp_path / "output" / "roster.json"))
    collector = FakeCollector(frames=[frame(pack(raw_pet(1, "新一")), ), frame(view(raw_pet(2, "仓库二"))),
                               frame(warehouse([{"id": 2, "ri": 6982, "n": "仓库二", "lv": 120}],
                                             [{"id": 77, "ri": 6982, "n": "待点开", "lv": 90}]))])
    sync, path, _ = make_sync(tmp_path, collector)
    result = sync.scan_now(timeout=2.0)
    assert result["ok"] is True and collector.warmup_calls == 0
    data = read_disk(path)
    ids = {p["instance_id"] for p in data["pets"]}
    assert ids == {99, 1, 2}                      # 旧精灵保留、新精灵并入
    by_id = {p["instance_id"]: p for p in data["pets"]}
    assert by_id[2]["source"] == "仓库"
    assert data["warehouse_pending"]["pets"][0]["instance_id"] == 77
    assert data["history"][-1]["source"] == "memlive"
    assert not os.path.exists(str(tmp_path / "output" / "roster.xlsx"))
    assert sync.state()["roster_count"] == 3
    assert sync.state()["warehouse_pending_count"] == 1


def test_polling_skips_write_when_content_unchanged(tmp_path):
    path = str(tmp_path / "output" / "roster.json")
    # 快照必须新鲜（<1 小时）：手动 scan_now 在已过期时允许刷新时间戳，故这里 seed 当下时间。
    import datetime as _dt
    seed_disk(path, generated_at=_dt.datetime.now().isoformat(timespec="seconds"))
    mtime = os.path.getmtime(path)
    collector = FakeCollector(frames=[frame(pack(raw_pet(99, name="旧精灵", zdl=500)))])
    sync, _, _ = make_sync(tmp_path, collector)
    result = sync.scan_now(timeout=2.0)
    assert result["ok"] is True
    assert os.path.getmtime(path) == mtime
    assert sync.state()["session_stats"]["writes"] == 0


def test_manual_scan_refreshes_stale_timestamp(tmp_path):
    path = str(tmp_path / "output" / "roster.json")
    seed_disk(path, generated_at="2026-12-01T01:00:00")
    history_before = len(read_disk(path).get("history") or [])
    collector = FakeCollector(frames=[frame(pack(raw_pet(99, name="旧精灵", zdl=500)))])
    sync, _, _ = make_sync(tmp_path, collector)
    result = sync.scan_now(timeout=2.0)
    assert result["ok"] is True
    after = read_disk(path)
    assert after["generated_at"] > "2026-12-01T01:00:00"
    assert len(after.get("history") or []) == history_before   # 无精灵变动不刷历史


def test_debounce_merges_multiple_batches_into_one_write(tmp_path):
    path = str(tmp_path / "output" / "roster.json")
    collector = FakeCollector(frames=[frame(view(raw_pet(10, "仓十")))])
    sync, _, _ = make_sync(tmp_path, collector, debounce=0.35, poll=0.02)
    sync.start()
    try:
        assert wait_for(lambda: sync.state()["phase"] == "watching")
        collector._queue.append(frame(view(raw_pet(11, "仓十一"))))
        assert wait_for(lambda: 11 in {p["instance_id"] for p in read_disk(path)["pets"]})
    finally:
        sync.stop()
    data = read_disk(path)
    assert sync.state()["session_stats"]["writes"] == 1
    assert {10, 11} <= {p["instance_id"] for p in data["pets"]}


def test_corrupt_disk_refuses_overwrite_and_errors(tmp_path):
    path = str(tmp_path / "output" / "roster.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{损坏的JSON")
    before = open(path, encoding="utf-8").read()
    collector = FakeCollector(frames=[frame(pack(raw_pet(1)))])
    sync, _, _ = make_sync(tmp_path, collector)
    result = sync.scan_now(timeout=2.0)
    assert open(path, encoding="utf-8").read() == before
    state = sync.state()
    assert state["phase"] == "error" and state["error"]


def test_multiple_historical_packs_note_and_clear(tmp_path):
    collector = FakeCollector(frames=[frame(pack(raw_pet(1, zdl=100))), frame(pack(raw_pet(1, zdl=200)))])
    sync, _, _ = make_sync(tmp_path, collector)
    sync.scan_now(timeout=2.0)
    assert any("多份历史背包帧" in note for note in sync.state()["notes"])
    collector._queue.append(frame(pack(raw_pet(1, zdl=300))))
    sync.scan_now(timeout=2.0)
    assert not any("多份历史背包帧" in note for note in sync.state()["notes"])


def test_start_stop_idempotent_and_thread_exits(tmp_path):
    collector = FakeCollector(frames=[frame(pack(raw_pet(5)))])
    sync, path, _ = make_sync(tmp_path, collector)
    sync.start(); sync.start()
    thread = sync._thread
    assert thread is not None and thread.is_alive()
    assert wait_for(lambda: sync.state()["phase"] == "watching")
    sync.stop(); sync.stop()
    assert sync.state()["phase"] == "stopped"
    assert not thread.is_alive()
    assert collector.stop_calls >= 1


def test_scan_now_no_game_returns_immediately(tmp_path):
    sync, _, _ = make_sync(tmp_path, FakeCollector(), finder=lambda title_part=None: None)
    started = time.time()
    result = sync.scan_now(timeout=2.0)
    assert result == {"ok": True, "synced": False, "reason": "no_game", "state": result["state"]} if False else result["reason"] == "no_game"
    assert result["ok"] is True and result["synced"] is False
    assert time.time() - started < 1.0


def test_scan_now_timeout_returns_timeout(tmp_path):
    def slow(_collector):
        time.sleep(0.6)
    collector = FakeCollector(frames=[frame(pack(raw_pet(1)))], on_scan=slow)
    sync, _, _ = make_sync(tmp_path, collector)
    started = time.time()
    result = sync.scan_now(timeout=0.1)
    assert result["ok"] is False and result["reason"] == "timeout"
    assert time.time() - started < 2.0


def test_pid_exit_returns_to_waiting_and_reconnects(tmp_path):
    collector = FakeCollector(pid=111, frames=[frame(pack(raw_pet(1)))])
    current = {"collector": collector}
    def collector_factory(root_pid, commands):
        return current["collector"]
    sync = roster_live.RosterLiveSync(
        str(tmp_path / "output" / "roster.json"), str(tmp_path / "cache"),
        poll=0.02, idle_poll=0.02, debounce=0.02,
        collector_factory=collector_factory, decoder_factory=lambda cache_dir: FakeDecoder(),
        supported=lambda: True,
        finder=lambda title_part=None: {"pid": current["collector"].pid, "title": "Air奥奇传说"})
    sync.start()
    try:
        assert wait_for(lambda: sync.state()["phase"] == "watching" and sync.state()["pid"] == 111)
        collector.alive = False
        assert wait_for(lambda: sync.state()["phase"] == "waiting_game")
        replacement = FakeCollector(pid=222, frames=[frame(pack(raw_pet(2)))])
        current["collector"] = replacement
        assert wait_for(lambda: sync.state()["pid"] == 222 and sync.state()["phase"] == "watching")
    finally:
        sync.stop()




def test_scan_now_wakes_long_poll_background_thread(tmp_path):
    collector = FakeCollector(frames=[frame(pack(raw_pet(21, "长睡一")))])
    sync, path, _ = make_sync(tmp_path, collector, poll=10.0, idle_poll=10.0, debounce=0.02)
    sync.start()
    try:
        assert wait_for(lambda: sync.state()["phase"] == "watching")
        # 首拍帧已吸收进防抖缓冲（后台正睡满 10s），等它落盘必须靠一次显式唤醒。
        assert wait_for(lambda: sync.state()["session_stats"]["pack_seen"] >= 1)
        first = sync.scan_now(timeout=1.5)
        assert first["ok"] is True and first["reason"] == "scanned"
        assert 21 in {p["instance_id"] for p in read_disk(path)["pets"]}
        collector._queue.append(frame(view(raw_pet(22, "长睡二"))))
        started = time.time()
        result = sync.scan_now(timeout=1.5)
        elapsed = time.time() - started
        assert result["ok"] is True and result["reason"] == "scanned"
        assert elapsed < 1.0, "唤醒耗时 %.2fs" % elapsed
        assert 22 in {p["instance_id"] for p in read_disk(path)["pets"]}
    finally:
        sync.stop()


def test_scan_now_waiting_game_returns_no_game_quickly(tmp_path):
    collector = FakeCollector()
    sync, _path, _d = make_sync(tmp_path, collector, poll=10.0, idle_poll=10.0, debounce=0.02,
                                finder=lambda title_part=None: None)
    sync.start()
    try:
        assert wait_for(lambda: sync.state()["phase"] == "waiting_game")
        started = time.time()
        result = sync.scan_now(timeout=1.5)
        assert result["ok"] is True and result["synced"] is False and result["reason"] == "no_game"
        assert time.time() - started < 1.0
    finally:
        sync.stop()

def test_auto_enabled_env(tmp_path, monkeypatch):
    monkeypatch.delenv(roster_live.AUTO_ENV, raising=False)
    assert roster_live.auto_enabled() is True
    assert roster_live.auto_enabled({}) is True
    for value in ("0", "false", "off", " FALSE "):
        assert roster_live.auto_enabled({roster_live.AUTO_ENV: value}) is False
    assert roster_live.auto_enabled({roster_live.AUTO_ENV: "1"}) is True


def test_unsupported_phase(tmp_path):
    sync = roster_live.RosterLiveSync(str(tmp_path / "output" / "roster.json"), str(tmp_path / "cache"),
                                      supported=lambda: False, finder=lambda title_part=None: None)
    assert sync.start()["phase"] == "unsupported"
    assert sync.state()["supported"] is False


def test_state_shape_and_constants():
    assert roster_live.DEFAULT_POLL_SECONDS == 4.0
    assert roster_live.DEFAULT_IDLE_POLL_SECONDS == 10.0
    assert roster_live.DEFAULT_DEBOUNCE_SECONDS == 1.5
    assert roster_live.DEFAULT_FULL_EVERY == 6
    assert roster_live.DEFAULT_SCAN_NOW_TIMEOUT == 2.0
    assert roster_live.AUTO_ENV == "AOQI_ROSTER_LIVE_AUTO"
    assert roster_live.ROSTER_COMMANDS == ("2_1_10", "2_1_R", "2_1_S")

