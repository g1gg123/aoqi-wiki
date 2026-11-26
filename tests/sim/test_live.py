# -*- coding: utf-8 -*-
"""实时对手（`aoqi_sim/live.py` + `/api/live/*` + `arena.item_detail` + `right.pvp.message`）。

全部用合成数据与假采集器：**不读真实进程、不加载官方资源、不碰主人的桌面程序**。
采集器契约按捕获端 `aoqi_client/memlive.MemoryFrameCollector`（`warmup()` + `scan_once()` + `stats`）。
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request

import pytest

import aoqi_sim.webserver as webserver
from aoqi_sim import arena, live
from aoqi_sim.webserver import SimUnavailable, WebDataError, _resolve_opponent, make_server
from tests.sim.test_arena_data import arena_rank_data, defend, load_capture, qc_rank_data

PROGRAM_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_DIR = os.path.join(PROGRAM_DIR, "web")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ---------------------------------------------------------------- 合成消息

def records():
    """`cl[]`：一条皮肤 + 一条本体 + 一条契约精灵（字段名与抓包同源）。"""
    return [{"id": 1504, "r": 7433, "n": "[炫彩]夕辉映影·雷", "lv": 120, "zdl": 31000,
             "sepi": -1, "cepi": -1},
            {"id": 1801, "r": 7600, "n": "问道无生·极", "lv": 120, "zdl": 32000,
             "sepi": 1813, "cepi": -1},
            {"id": 1813, "r": 7578, "n": "契约精灵", "lv": 120, "zdl": 30000,
             "sepi": -1, "cepi": -1}]


def formation(ps="1504#1801#1813#0#0#0#0#0#0", **more):
    out = {"ps": ps, "hs": 307605, "pcs": 807566, "addpi": 6, "zdl": 409707, "id": 17, "tsd": ""}
    out.update(more)
    return out


def player(uid=77, name="对手甲", **more):
    out = {"uid": uid, "n": name, "speed": 9344, "cf": formation(), "cl": records()}
    out.update(more)
    return out


def message(cmd="16_24_F", **more):
    out = {"_cmd": cmd, "r": 0, "p": player()}
    out.update(more)
    return out


# ---------------------------------------------------------------- 假采集器 / 假时钟 / 假 SimContext

def frame(msg, digest="d1", pid=4321):
    """采集器吐的一帧（捕获端 item 形状）。"""
    return {"message": msg, "digest": digest, "pid": pid}


class FakeCollector(object):
    """假采集器：`warmup()` + `scan_once()` + `stats` + `stop()`，与捕获端同形。"""

    def __init__(self, frames=None, stats=None, pid=4321, warmup_gate=None, warmup_error=None):
        self.frames = list(frames or [])
        self.pid = pid
        self.stats = dict({"scans": 0, "frames": 0, "regions": 7, "bytes": 4096, "denied": 0},
                          **(stats or {}))
        self.warmup_gate = warmup_gate
        self.warmup_error = warmup_error
        self.warmups = 0
        self.stopped = False

    def warmup(self):
        self.warmups += 1
        if self.warmup_gate is not None:
            self.warmup_gate.wait(5.0)
        if self.warmup_error is not None:
            raise self.warmup_error

    def scan_once(self):
        self.stats["scans"] += 1
        if not self.frames:
            return []
        batch = self.frames.pop(0)
        if isinstance(batch, Exception):
            raise batch
        self.stats["frames"] += len(batch)
        return batch

    def stop(self, timeout=None):
        self.stopped = True


class FakeClock(object):
    """可控时钟：`advance()` 推进。"""

    def __init__(self, now=1000.0):
        self.now = float(now)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)
        return self.now


def wait_until(predicate, timeout=3.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class FakeSim(object):
    """测试桩 `SimContext`：官方资源给合成 src，或按需抛 503。"""

    def __init__(self, src=None, loaded=None):
        self._src = src
        self._loaded = loaded
        self.program_dir = PROGRAM_DIR
        self.capture_dir = PROGRAM_DIR
        self.cache_dir = PROGRAM_DIR

    def src(self):
        if self._src is None:
            raise SimUnavailable("模拟资源加载失败（测试桩）")
        return self._src

    def loaded_src(self):
        return self._loaded

    def plugins(self):
        return {}


def config_src():
    """`/api/live/config` 用的合成官方资源：7433 是皮肤、本体 6984。"""
    return {"dictionary": {
        "7433": {"raceId": 7433, "groupRaceId": 6984, "orgName": "[炫彩]夕辉映影·雷",
                 "attributes": "23", "job": "22"},
        "6984": {"raceId": 6984, "groupRaceId": 0, "orgName": "雷",
                 "attributes": "23", "job": "22"},
        "7600": {"raceId": 7600, "groupRaceId": 0, "orgName": "问道无生·极",
                 "attributes": "23", "job": "22"},
    },
        "skills": {"307605": {"name": "王血不朽", "desc": "英雄技说明"},
                   "807566": {"name": "不灭神火归", "desc": "通灵说明"}},
        "transform_skills": {},
        "job_types": None,
        "formation_affixes": {6: {"id": 6, "name": "", "desc": "命中率+20%"}},
        "cfg": None}


def make_watcher(collector=None, clock=None, **more):
    """一个不跑线程的 LiveWatcher（直接喂消息）。"""
    return live.LiveWatcher(collector_factory=(lambda: collector) if collector else None,
                            clock=clock or FakeClock(), **more)


# ---------------------------------------------------------------- 快照抽取

def test_opponent_payloads_finds_top_level_and_nested_structures():
    assert len(live.opponent_payloads(message())) == 1
    # 竞技场 16_24_A 一次给多个对手：可能嵌在 p 的列表/字典里（深度 ≤ 4）
    nested = {"_cmd": "16_24_A", "p": {"top5": [player(1), player(2)],
                                       "see": {"uid": 3, "cf": formation(), "cl": records()}}}
    found = live.opponent_payloads(nested)
    assert [item["uid"] for item in found] == [1, 2, 3]
    # 太深的不收（超过 MAX_DEPTH 层）
    deep = message()
    node = deep
    for _ in range(live.MAX_DEPTH + 2):
        node["p"] = {"wrap": node["p"]}
    assert live.opponent_payloads(deep) == []


def test_opponent_payloads_requires_cf_ps_and_dict_records():
    assert live.opponent_payloads({"p": {"uid": 1, "cf": {"ps": "0#0"}, "cl": []}}) == []
    assert live.opponent_payloads({"p": {"uid": 1, "cf": {}, "cl": records()}}) == []
    assert live.opponent_payloads({"p": {"uid": 1, "cf": formation(), "cl": ["x"]}}) == []
    # 同一条阵容嵌了两次也只算一条（命中后不再往里递归）
    payload = player()
    twice = {"_cmd": "16_24_F", "p": {"one": payload, "two": payload}}
    assert len(live.opponent_payloads(twice)) == 2


def test_snapshot_key_is_canonical_json_sha1_prefix():
    key = live.snapshot_key(player())
    assert len(key) == 12 and all(char in "0123456789abcdef" for char in key)
    shuffled = dict(reversed(list(player().items())))
    assert live.snapshot_key(shuffled) == key
    assert live.snapshot_key(player(uid=78)) != key


def test_item_from_message_shapes_arena_item():
    msg = message(cmd="16_24_F", bi=25)
    payload = live.opponent_payloads(msg)[0]
    item = live.item_from_message(payload, msg)
    assert item["uid"] == 77 and item["name"] == "对手甲"
    assert item["formation"]["ps"] == formation()["ps"]
    assert [record["id"] for record in item["pets"]] == [1504, 1801, 1813]
    assert item["speed"] == 9344 and item["cmd"] == "16_24_F"
    assert item["buff_id"] == 25                       # 消息顶层 bi 才记防御之力
    # 只给 payload（没有顶层消息）时不出现 buff_id
    assert "buff_id" not in live.item_from_message(payload)


def test_mode_of_maps_command_prefixes():
    assert live.mode_of("16_24_F") == "arena"
    assert live.mode_of("16_24_A") == "arena"
    assert live.mode_of("16_6_11") == "paiwei"
    assert live.mode_of("16_6_2") == "paiwei"
    assert live.mode_of("2_1_10") == "other"
    assert live.mode_of(None) == "other"


def test_build_snapshot_gives_light_formation_names_and_code():
    msg = message(cmd="16_6_2", bi=25)
    payload = live.opponent_payloads(msg)[0]
    raw = live.build_snapshot(payload, msg, "16_6_2", found_at=123.5)
    assert raw["mode"] == "paiwei" and raw["found_at"] == 123.5 and raw["power"] == 409707
    assert [entry["r"] for entry in raw["formation"]["ps"]] == [7433, 7600, 7578]
    assert raw["formation"]["sc"]["h"] == {"i": 307605}
    assert raw["names"]["7433"] == "[炫彩]夕辉映影·雷"
    assert raw["code"].startswith("AQ") and raw["code"].endswith("LEGEND")
    assert raw["base_applied"] is False
    public = live.public_snapshot(raw)
    assert "pets" not in public and "item" not in public and "message" not in public
    assert public["key"] == raw["key"] and public["mode"] == "paiwei"


def test_ingest_dedupes_memory_copies_of_one_response():
    watcher = make_watcher()
    assert len(watcher.ingest(message())) == 1
    # 同一份响应在内存里的另一份副本（消息外层字段不同、cf/cl 相同）不再记一条
    copy = dict(message(), r=1, extra="另一份副本")
    assert watcher.ingest(copy) == []
    assert len(watcher.state()["snapshots"]) == 1


def test_dedupe_by_content_keeps_same_uid_when_formation_changes():
    """V5 口径：按整条内容去重，不是只按 uid —— 同一对手换阵要能看到。"""
    watcher = make_watcher()
    assert len(watcher.ingest(message(p=player(uid=7)))) == 1
    changed = message(p=player(uid=7, name="对手甲",
                               cf=formation(ps="1504#0#0#0#0#0#0#0#0")))
    assert len(watcher.ingest(changed)) == 1
    assert len(watcher.state()["snapshots"]) == 2
    # 两个 uid 不同、其余一模一样：仍是两条（uid 也在 canonical JSON 里）
    assert len(watcher.ingest(message(p=player(uid=8)))) == 1
    assert len(watcher.state()["snapshots"]) == 3


def test_ingest_keeps_newest_first_and_limits_snapshots():
    watcher = make_watcher(max_snapshots=20)
    keys = []
    for uid in range(25):
        keys.append(watcher.ingest(message(p={"uid": uid, "n": "玩家%d" % uid,
                                              "cf": formation(), "cl": records()}))[0])
    state = watcher.state()
    assert len(state["snapshots"]) == 20
    assert state["latest"] == keys[-1] and state["snapshots"][0]["key"] == keys[-1]
    assert state["snapshots"][-1]["key"] == keys[5]           # 最早 5 条被丢掉
    assert watcher.snapshot(keys[0]) is None                  # 丢掉的 key 查不到
    assert watcher.snapshot(keys[-1])["uid"] == 24


def test_evicted_snapshot_can_reappear_after_same_key_is_ingested_again():
    """被 max_snapshots 挤出后，同一份响应再来一次要能重新显示（并成为 latest）。

    旧实现淘汰时只删 `_raw/_order`，`_seen_keys` 永远保留 → 同一个守阵再点一次
    会被内容去重吞掉：命令计数 +1、列表纹丝不动、页面毫无提示。
    """
    watcher = make_watcher(max_snapshots=2)
    first = watcher.ingest(message(p=player(uid=1)))[0]
    watcher.ingest(message(p=player(uid=2)))
    watcher.ingest(message(p=player(uid=3)))            # first 被挤出
    assert watcher.snapshot(first) is None

    again = watcher.ingest(message(p=player(uid=1)))    # 同一 payload 再来一次
    assert again == [first]
    state = watcher.state()
    assert state["latest"] == first and len(state["snapshots"]) == 2
    assert watcher.snapshot(first)["uid"] == 1


def test_ingest_12_member_16_6_11_is_paiwei_with_defense_buff():
    """实机 16_6_11 是 12 成员密封对象：排位快照要进 paiwei 并带防御之力。"""
    watcher = make_watcher()
    msg = {"_cmd": "16_6_11", "isk": 0, "rs": 0, "score": 1200, "r": 0, "lmt": 0,
           "bi": 25, "ai": 0, "ruid": 77, "rn": "对手甲", "cl": [],
           "p": player(uid=77)}
    keys = watcher.ingest(msg)
    assert len(keys) == 1
    snapshot = watcher.state()["snapshots"][0]
    assert snapshot["cmd"] == "16_6_11" and snapshot["mode"] == "paiwei"
    assert snapshot["message_kind"] == "paiwei_match_rival"
    assert snapshot["protocol_verified"] is False        # 结构仍是推断口径，保持诚实
    raw = watcher.snapshot(keys[0])
    assert raw["item"]["buff_id"] == 25
    assert len(raw["item"]["pets"]) == 3


def test_ingest_notes_formation_with_empty_records():
    """cf.ps 有值但 cl 为空：不再静默丢弃，要留一条中文 note（同命令只记一次）。"""
    watcher = make_watcher()
    msg = {"_cmd": "16_24_F",
           "p": {"uid": 5, "n": "空记录", "cf": formation(), "cl": []}}
    assert watcher.ingest(msg) == []
    notes = watcher.state()["notes"]
    assert sum(1 for note in notes if "cl 为空" in note) == 1
    watcher.ingest(msg)
    assert sum(1 for note in watcher.state()["notes"] if "cl 为空" in note) == 1


def test_live_watch_commands_matches_memlive():
    """两处命令表必须逐字一致：memlive 改表而 live 没跟会静默漏计/漏分支。"""
    from aoqi_client import memlive
    assert live.WATCH_COMMANDS == memlive.WATCH_COMMANDS


def test_ingest_multiple_opponents_in_one_response_are_all_kept():
    watcher = make_watcher()
    both = {"_cmd": "16_24_A", "p": {"top5": [player(1), player(2)]}}
    assert len(watcher.ingest(both)) == 2
    state = watcher.state()
    assert [item["uid"] for item in state["snapshots"]] == [2, 1]
    assert state["latest"] == state["snapshots"][0]["key"]
    assert state["commands"] == {"16_24_A": 1}


def test_ingest_ignores_messages_without_opponent_structure():
    watcher = make_watcher()
    assert watcher.ingest({"_cmd": "2_1_10", "pl": []}) == []
    assert watcher.state()["snapshots"] == [] and watcher.state()["commands"] == {}
    watcher.ingest({"_cmd": "16_24_F", "p": {"uid": 1}})
    assert watcher.state()["commands"] == {"16_24_F": 1}      # 关注命令即使没阵容也计数


def test_self_formation_in_16_6_0_is_not_an_opponent():
    """`16_6_0` 的 dinfo.p 是玩家自己的守阵（键与 16_6_2.p 完全相同），不能当对手。"""
    watcher = make_watcher()
    own = {"_cmd": "16_6_0", "dinfo": {"p": player(uid=9, name="我自己")}}
    assert watcher.ingest(own) == []
    state = watcher.state()
    assert state["snapshots"] == [] and state["commands"] == {"16_6_0": 1}
    assert any("自己的守阵" in note and "9" in note for note in state["notes"])
    # 之后别的命令里混进同一个 uid（自己的守阵又出现在排名/匹配信息里）也跳过
    assert watcher.ingest(message(cmd="16_6_2", p=player(uid=9, name="我自己"))) == []
    # 真对手照常记
    keys = watcher.ingest(message(cmd="16_6_2", p=player(uid=77)))
    assert len(keys) == 1 and watcher.state()["snapshots"][0]["uid"] == 77


def test_self_formation_learned_later_drops_earlier_self_snapshot():
    """先收到自己的守阵（别的命令）、后收到 16_6_0 时，把那条撤掉。"""
    watcher = make_watcher()
    keys = watcher.ingest(message(cmd="16_6_2", p=player(uid=9, name="我自己")))
    assert len(keys) == 1
    watcher.ingest({"_cmd": "16_6_0", "dinfo": {"p": player(uid=9)}})
    state = watcher.state()
    assert state["snapshots"] == [] and state["latest"] is None
    assert watcher.snapshot(keys[0]) is None


def test_self_uid_is_reset_on_restart():
    watcher = make_watcher(FakeCollector())
    watcher.ingest({"_cmd": "16_6_0", "p": player(uid=9)})
    watcher.start()
    try:
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        # 重新开始采集 = 新会话：旧的自身 uid 与快照都清掉
        assert watcher.ingest(message(p=player(uid=9))) != []
    finally:
        watcher.stop()


# ---------------------------------------------------------------- 状态机 / 线程

def test_start_waits_for_warmup_then_watches_and_stops_idempotently():
    gate = threading.Event()
    collector = FakeCollector(frames=[[]], warmup_gate=gate)
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01)
    started = watcher.start()
    try:
        assert started["phase"] == "starting" and started["running"] is True
        gate.set()
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        state = watcher.state()
        assert state["running"] is True and state["pid"] == 4321
        assert state["title"] == live.AUTO_TITLE_LABEL
        assert state["stats"]["regions"] == 7 and state["stats"]["bytes"] == 4096
        assert collector.warmups == 1
        # 再点一次「开始」：已经在跑就直接返回，不重复起线程
        assert watcher.start()["phase"] == "watching"
    finally:
        stopped = watcher.stop()
    assert stopped["phase"] == "stopped" and stopped["running"] is False
    assert collector.stopped is True
    assert watcher.stop()["phase"] == "stopped"                # 幂等


def test_live_frames_become_snapshots_in_watching_state():
    collector = FakeCollector(frames=[[frame(message(), "d1")],
                                      [frame(message(p={"uid": 88, "cf": formation(),
                                                        "cl": records()}), "d2")]],
                              stats={"denied": 3})
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: len(watcher.state()["snapshots"]) == 2)
        state = watcher.state()
        assert state["phase"] == "watching" and state["last_frame_at"] is not None
        assert state["commands"] == {"16_24_F": 2}
        assert [item["uid"] for item in state["snapshots"]] == [88, 77]
        assert state["stats"]["denied"] == 3
    finally:
        watcher.stop()


def test_collector_factory_failure_sets_error_phase():
    def fail():
        raise RuntimeError("打不开进程")

    watcher = live.LiveWatcher(collector_factory=fail, poll=0.01)
    watcher.start()
    assert wait_until(lambda: watcher.state()["phase"] == "error")
    state = watcher.state()
    assert "实时采集失败" in state["error"] and "打不开进程" in state["error"]
    assert state["running"] is False
    watcher.stop()


def test_scan_failure_sets_error_phase():
    collector = FakeCollector(frames=[RuntimeError("ReadProcessMemory 失败")])
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01)
    watcher.start()
    assert wait_until(lambda: watcher.state()["phase"] == "error")
    assert "读取游戏内存失败" in watcher.state()["error"]
    watcher.stop()


def test_empty_scans_are_not_errors():
    watcher = live.LiveWatcher(collector_factory=lambda: FakeCollector(), poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        time.sleep(0.05)
        state = watcher.state()
        assert state["phase"] == "watching" and state["error"] is None
        assert state["stats"]["scans"] >= 1 and state["last_frame_at"] is None
    finally:
        watcher.stop()


def test_state_is_json_serializable_and_constructing_does_not_start_thread():
    watcher = make_watcher()
    watcher.ingest(message())
    text = json.dumps(watcher.state(), ensure_ascii=False)
    assert json.loads(text)["snapshots"][0]["uid"] == 77
    assert watcher._thread is None
    assert not any(thread.name == "live-watcher" for thread in threading.enumerate())


def test_is_supported_forwards_to_memlive(monkeypatch):
    watcher = make_watcher()
    monkeypatch.setattr(live, "_import_memlive",
                        lambda: type("M", (), {"is_supported": staticmethod(lambda: True)}))
    assert watcher.is_supported() is True
    monkeypatch.setattr(live, "_import_memlive",
                        lambda: type("M", (), {"is_supported": staticmethod(lambda: False)}))
    assert watcher.is_supported() is False

    def missing():
        raise ImportError("没有 memlive")

    monkeypatch.setattr(live, "_import_memlive", missing)
    assert watcher.is_supported() is False


def test_missing_memlive_module_is_unsupported(monkeypatch):
    def missing():
        raise ImportError("没有 memlive")

    monkeypatch.setattr(live, "_import_memlive", missing)
    watcher = live.LiveWatcher(poll=0.01)
    watcher.start()
    assert wait_until(lambda: watcher.state()["phase"] == "unsupported")
    assert "memlive" in watcher.state()["error"]
    watcher.stop()


def test_non_windows_platform_is_unsupported(monkeypatch):
    module = type("M", (), {"is_supported": staticmethod(lambda: False)})
    monkeypatch.setattr(live, "_import_memlive", lambda: module)
    watcher = live.LiveWatcher(poll=0.01)
    watcher.start()
    assert wait_until(lambda: watcher.state()["phase"] == "unsupported")
    assert "Windows" in watcher.state()["error"]


def test_missing_window_gives_chinese_error(monkeypatch):
    module = type("M", (), {"is_supported": staticmethod(lambda: True),
                            "find_window_pid": staticmethod(lambda title_part: None),
                            "MemoryFrameCollector": object})
    monkeypatch.setattr(live, "_import_memlive", lambda: module)
    watcher = live.LiveWatcher(poll=0.01, window_timeout=0.05)
    watcher.start()
    assert wait_until(lambda: watcher.state()["phase"] == "error")
    assert "找不到游戏窗口" in watcher.state()["error"]
    watcher.stop()


def test_window_found_builds_default_collector(monkeypatch):
    seen = {}

    class FakeMemoryCollector(object):
        def __init__(self, root_pid, poll=0.5, log=None):
            seen["root_pid"] = root_pid
            self.pid = root_pid
            self.stats = {"scans": 0, "frames": 0, "regions": 1, "bytes": 2, "denied": 0}
            self.inner = FakeCollector(pid=root_pid)

        def warmup(self):
            return None

        def scan_once(self):
            return self.inner.scan_once()

        def stop(self, timeout=None):
            return None

    module = type("M", (), {"is_supported": staticmethod(lambda: True),
                            "find_window_pid": staticmethod(lambda title_part: 777),
                            "MemoryFrameCollector": FakeMemoryCollector})
    monkeypatch.setattr(live, "_import_memlive", lambda: module)
    watcher = live.LiveWatcher(poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        assert watcher.state()["pid"] == 777 and seen["root_pid"] == 777
    finally:
        watcher.stop()


def test_set_title_only_while_stopped():
    watcher = make_watcher()
    assert watcher.set_title("别的窗口")["title"] == "别的窗口"
    assert watcher.title_part == "别的窗口"
    assert watcher.set_title("  ")["title"] == "别的窗口"
    assert watcher.set_title(None)["title"] == live.AUTO_TITLE_LABEL
    assert watcher.title_part is None


def test_default_title_is_auto_detect():
    watcher = make_watcher()
    state = watcher.state()
    assert live.DEFAULT_TITLE is None
    assert live.AUTO_TITLE_LABEL == "自动识别（My/Air）"
    assert state["title"] == live.AUTO_TITLE_LABEL and watcher.title_part is None
    # 传空白字符串也按「自动识别」处理（不是带着 "My奥奇" 去找窗口）
    assert make_watcher(title_part="   ").title_part is None
    assert make_watcher(title_part="  Air奥奇传说  ").title_part == "Air奥奇传说"


def test_find_window_auto_detects_air_and_fills_real_title(monkeypatch):
    """`find_window(None)` 自动识别 Air奥奇传说，真实窗口标题回填进 state()["title"]。"""
    seen = {"title_part": "未调用"}

    class FakeMemoryCollector(object):
        def __init__(self, root_pid, poll=0.5, log=None):
            self.pid = root_pid
            self.stats = {"scans": 0, "frames": 0, "regions": 1, "bytes": 2, "denied": 0}

        def warmup(self):
            return None

        def scan_once(self, full=False):
            self.stats["scans"] += 1
            return []

        def stop(self, timeout=None):
            return None

    def find_window(title_part=None):
        seen["title_part"] = title_part
        return {"pid": 888, "title": "Air奥奇传说", "hwnd": 1, "class_name": "Chrome_WidgetWin_1"}

    module = type("M", (), {"is_supported": staticmethod(lambda: True),
                            "find_window": staticmethod(find_window),
                            "find_window_pid": staticmethod(lambda title_part: 999),
                            "MemoryFrameCollector": FakeMemoryCollector})
    monkeypatch.setattr(live, "_import_memlive", lambda: module)
    watcher = live.LiveWatcher(poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        state = watcher.state()
        assert seen["title_part"] is None                   # 自动识别：不限定标题子串
        assert state["pid"] == 888 and state["title"] == "Air奥奇传说"
        assert watcher.title_part is None                   # 自动识别不被真实标题改写
    finally:
        watcher.stop()


def test_find_window_keeps_my_title_and_find_window_pid_fallback(monkeypatch):
    """My 窗口的真实标题（带版本号）回填；没有 `find_window` 时回退 `find_window_pid`。"""
    class FakeMemoryCollector(object):
        def __init__(self, root_pid, poll=0.5, log=None):
            self.pid = root_pid
            self.stats = {"scans": 0, "frames": 0, "regions": 1, "bytes": 2, "denied": 0}

        def warmup(self):
            return None

        def scan_once(self, full=False):
            return []

        def stop(self, timeout=None):
            return None

    module = type("M", (), {"is_supported": staticmethod(lambda: True),
                            "find_window": staticmethod(
                                lambda title_part=None: {"pid": 777, "title": "My奥奇传说Pro 3.5.0"}),
                            "find_window_pid": staticmethod(lambda title_part: 777),
                            "MemoryFrameCollector": FakeMemoryCollector})
    monkeypatch.setattr(live, "_import_memlive", lambda: module)
    watcher = live.LiveWatcher(poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        assert watcher.state()["title"] == "My奥奇传说Pro 3.5.0"
    finally:
        watcher.stop()

    # 只有 find_window_pid（最小 monkeypatch）时照旧能用，标题保持自动识别说明
    legacy = type("M", (), {"is_supported": staticmethod(lambda: True),
                            "find_window_pid": staticmethod(lambda title_part: 777),
                            "MemoryFrameCollector": FakeMemoryCollector})
    monkeypatch.setattr(live, "_import_memlive", lambda: legacy)
    again = live.LiveWatcher(poll=0.01)
    again.start()
    try:
        assert wait_until(lambda: again.state()["phase"] == "watching")
        assert again.state()["pid"] == 777
        assert again.state()["title"] == live.AUTO_TITLE_LABEL
    finally:
        again.stop()


def test_missing_window_notes_use_auto_detect_wording(monkeypatch):
    """自动识别模式下等待/找不到窗口的提示写清认的是哪两套标题；指定标题时仍写「标题包含」。"""
    module = type("M", (), {"is_supported": staticmethod(lambda: True),
                            "find_window": staticmethod(lambda title_part=None: None),
                            "MemoryFrameCollector": object})
    monkeypatch.setattr(live, "_import_memlive", lambda: module)
    watcher = live.LiveWatcher(poll=0.01, window_timeout=0.05, title_part=None)
    watcher.start()
    assert wait_until(lambda: watcher.state()["phase"] == "error")
    error = watcher.state()["error"]
    assert error == ("找不到游戏窗口（自动识别 Air奥奇传说 / My奥奇传说Pro）："
                     "请先启动游戏登录器再点开始"), error
    watcher.stop()
    named = live.LiveWatcher(title_part="别的窗口")
    assert named._window_note("找不到游戏窗口（%s）：请先启动游戏登录器再点开始") == (
        "找不到游戏窗口（标题包含「别的窗口」）：请先启动游戏登录器再点开始")
    assert named._window_note("正在等待游戏窗口（%s）…") == (
        "正在等待游戏窗口（标题包含「别的窗口」）…")
    assert live.LiveWatcher(title_part=None)._window_note("正在等待游戏窗口（%s）…") == (
        "正在等待游戏窗口（自动识别 Air奥奇传说 / My奥奇传说Pro）…")


def test_set_title_air_and_reset_back_to_auto():
    """`set_title("Air奥奇传说")` 生效；`reset_title()` 切回自动识别；运行中两者都被忽略。"""
    watcher = make_watcher()
    assert watcher.set_title("Air奥奇传说")["title"] == "Air奥奇传说"
    assert watcher.title_part == "Air奥奇传说"
    assert watcher.reset_title()["title"] == live.AUTO_TITLE_LABEL
    assert watcher.title_part is None
    # 非字符串（数字）不当作标题
    assert watcher.set_title(123)["title"] == live.AUTO_TITLE_LABEL

    collector = FakeCollector()
    running = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01)
    running.start()
    try:
        assert wait_until(lambda: running.state()["phase"] == "watching")
        assert running.set_title("Air奥奇传说")["title"] == live.AUTO_TITLE_LABEL
        assert running.title_part is None
        assert running.reset_title()["title"] == live.AUTO_TITLE_LABEL
    finally:
        running.stop()


def test_live_start_without_title_switches_watcher_back_to_auto(monkeypatch):
    """`POST /api/live/start {}` → 已有采集器 `reset_title()` 切回自动识别；StubWatcher 不受影响。"""
    class FakeWatcher(object):
        def __init__(self):
            self.title_part = "Air奥奇传说"
            self._title = "Air奥奇传说"
            self.resets = 0
            self.starts = 0

        def state(self):
            return {"running": False, "phase": "stopped", "title": self._title}

        def set_title(self, title):
            if title is None:
                self.title_part = None
                self._title = live.AUTO_TITLE_LABEL
            elif isinstance(title, str) and title.strip():
                self.title_part = title.strip()
                self._title = self.title_part
            return self.state()

        def reset_title(self):
            self.resets += 1
            return self.set_title(None)

        def start(self):
            self.starts += 1
            return self.state()

    fake = FakeWatcher()
    monkeypatch.setattr(webserver, "LIVE_WATCHER", fake)
    assert webserver._live_watcher(None, None, reset_title=True) is fake
    assert fake.resets == 1 and fake.title_part is None
    assert fake.state()["title"] == live.AUTO_TITLE_LABEL
    # StubWatcher 没有 reset_title：不报错、不调用任何东西
    stub = StubWatcher()
    monkeypatch.setattr(webserver, "LIVE_WATCHER", stub)
    assert webserver._live_watcher(None, None, reset_title=True) is stub
    assert stub.calls == []


def test_accepts_full_detects_parameter_and_var_kwargs():
    def with_full(full=False):
        return full

    def without():
        return None

    def with_kwargs(**kwargs):
        return kwargs

    assert live._accepts_full(with_full) is True
    assert live._accepts_full(without) is False
    assert live._accepts_full(with_kwargs) is True
    assert live._accepts_full(len) is False          # 内建函数拿不到签名：当不接受
    assert live._accepts_full(None) is False


def test_loop_triggers_full_scan_every_full_scan_every():
    """`_loop` 达到 `full_scan_every` 后向接受 `full` 的采集器传 `full=True`，其余轮次无参。"""
    stop_event = threading.Event()
    clock = FakeClock(1000.0)

    class FullCollector(object):
        def __init__(self):
            self.calls = []
            self.stats = {}

        def scan_once(self, full=False):
            self.calls.append(bool(full))
            clock.advance(1.0)                          # 每扫一轮推进 1 秒
            if len(self.calls) >= 5:
                stop_event.set()
            return []

    collector = FullCollector()
    watcher = live.LiveWatcher(clock=clock, poll=0.01, full_scan_every=2.0)
    watcher._loop(collector, stop_event, last_full=clock())
    # 第 1、2 轮还不满 2 秒；第 3 轮满 2 秒 → full=True；
    # **按扫完的时刻重新计时**（2026-11-26 修复：旧口径用扫描开始前的 now，
    # 5GB 进程一轮 full 要数秒时会每轮都 full，0.5 秒热点快拍被饿死）→ 再等 3 轮。
    assert collector.calls[:5] == [False, False, True, False, False]


def test_loop_keeps_working_with_paramless_scan_once():
    """无参 `scan_once(self)`（旧采集器/假采集器）不会被传 `full`，照常跑。"""
    stop_event = threading.Event()
    clock = FakeClock(1000.0)

    class OldCollector(object):
        def __init__(self):
            self.calls = 0
            self.stats = {}

        def scan_once(self):
            self.calls += 1
            clock.advance(1.0)
            if self.calls >= 4:
                stop_event.set()
            return []

    collector = OldCollector()
    watcher = live.LiveWatcher(clock=clock, poll=0.01, full_scan_every=1.0)
    watcher._loop(collector, stop_event, last_full=clock())
    assert collector.calls == 4

    # `_scan` 直接调用时，`full=True` 也不会传给无参函数
    plain = OldCollector()
    assert watcher._scan(plain, full=True) == []


def test_run_uses_full_scan_after_warmup():
    """`_run` 以 warmup 之后的时刻作为全量扫描计时起点；`full_scan_every=0` 时每轮都全量。"""
    clock = FakeClock(1000.0)
    seen = []

    class FullCollector(object):
        def __init__(self):
            self.pid = 4321
            self.stats = {"scans": 0}

        def warmup(self):
            return 0

        def scan_once(self, full=False):
            seen.append(bool(full))
            clock.advance(1.0)
            return []

        def stop(self, timeout=None):
            return None

    collector = FullCollector()
    watcher = live.LiveWatcher(collector_factory=lambda: collector, clock=clock,
                               poll=0.01, full_scan_every=0.0)
    watcher.start()
    try:
        assert wait_until(lambda: len(seen) >= 2)
    finally:
        watcher.stop()
    assert seen and all(seen)


# ---------------------------------------------------------------- 并发竞态（V1）

def live_watcher_threads():
    return [thread for thread in threading.enumerate() if thread.name == "live-watcher"]


def test_stop_then_immediate_start_keeps_single_collector():
    """stop() 之后马上 start()：旧线程已 join、旧采集器已 stop，只新建一个采集器。"""
    created = []

    def factory():
        collector = FakeCollector()
        created.append(collector)
        return collector

    watcher = live.LiveWatcher(collector_factory=factory, poll=0.01, stop_timeout=2.0)
    watcher.start()
    try:
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        first_stopped = watcher.stop()
        assert first_stopped["phase"] == "stopped" and first_stopped["error"] is None
        assert watcher._thread is None and live_watcher_threads() == []
        assert created[0].stopped is True
        assert len(created) == 1
        # 立即再开始：只新建一份采集器/线程
        watcher.start()
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        assert len(created) == 2 and len(live_watcher_threads()) == 1
        assert watcher.state()["running"] is True
    finally:
        watcher.stop()
    assert live_watcher_threads() == []


def test_stop_while_warmup_blocked_does_not_spawn_second_collector():
    """warmup 卡住时 stop() 不会清 `_thread`，随后的 start() 也不起第二份采集。"""
    gate = threading.Event()
    created = []

    def factory():
        collector = FakeCollector(warmup_gate=gate)
        created.append(collector)
        return collector

    watcher = live.LiveWatcher(collector_factory=factory, poll=0.01,
                               stop_timeout=0.05, restart_wait=0.05)
    watcher.start()
    try:
        assert wait_until(lambda: created and created[0].warmups == 1)
        assert watcher.state()["phase"] == "starting"
        stopped = watcher.stop()                       # 线程卡在 warmup：等超时
        assert stopped["phase"] == "stopped"
        # 收尾提示只进 notes（不是 error）：error 留给真实采集错误，V7 的回归口径
        assert stopped["error"] is None
        assert any("收尾" in note for note in stopped["notes"])
        assert watcher._thread is not None             # 线程还活着：不清，免得 start 起第二份
        assert len(live_watcher_threads()) == 1
        # 再点「开始」：返回当前状态，不新建采集器、不起新线程（提示同样只进 notes）
        again = watcher.start()
        assert again["error"] is None
        assert any("收尾" in note for note in again["notes"])
        assert len(created) == 1 and len(live_watcher_threads()) == 1
        # warmup 放行 → 旧线程自己退出并清掉 `_thread` 与收尾提示；这时才开始才正常
        gate.set()
        assert wait_until(lambda: watcher._thread is None and not live_watcher_threads())
        quit_state = watcher.state()
        assert quit_state["error"] is None
        assert not any("收尾" in note for note in quit_state["notes"])
        watcher.start()
        assert wait_until(lambda: watcher.state()["phase"] == "watching")
        assert len(created) == 2 and len(live_watcher_threads()) == 1
    finally:
        gate.set()
        watcher.stop()
    assert live_watcher_threads() == []


def test_stop_timeout_note_disappears_after_thread_exits():
    """V7①：stop 超时只留 notes 里的中文收尾提示（error 保持 None），线程退出后提示消失。"""
    gate = threading.Event()
    collector = FakeCollector(warmup_gate=gate)
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01,
                               stop_timeout=0.05)
    watcher.start()
    try:
        assert wait_until(lambda: collector.warmups == 1)
        stopped = watcher.stop()
        assert stopped["phase"] == "stopped"
        assert stopped["error"] is None                       # 收尾提示不算采集错误
        assert any("收尾" in note for note in stopped["notes"])
        assert len(live_watcher_threads()) == 1
        gate.set()
        assert wait_until(lambda: watcher._thread is None and not live_watcher_threads())
        state = watcher.state()
        assert state["phase"] == "stopped" and state["error"] is None
        assert not any("收尾" in note for note in state["notes"])
    finally:
        gate.set()
        watcher.stop()


def test_refusal_note_then_thread_exit_leaves_no_stale_error():
    """V7②：停止超时后立刻点开始（拒绝）→ 旧线程退出后 error 与 notes 都不能留过期提示。"""
    gate = threading.Event()
    collector = FakeCollector(warmup_gate=gate)
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01,
                               stop_timeout=0.05, restart_wait=0.05)
    watcher.start()
    try:
        assert wait_until(lambda: collector.warmups == 1)
        watcher.stop()
        again = watcher.start()
        assert again["error"] is None
        assert any("收尾" in note for note in again["notes"])
        assert watcher._thread is not None
        gate.set()
        assert wait_until(lambda: watcher._thread is None and not live_watcher_threads())
        state = watcher.state()
        assert state["phase"] == "stopped" and state["error"] is None
        assert not any("收尾" in note for note in state["notes"])
    finally:
        gate.set()
        watcher.stop()


def test_real_scan_error_survives_thread_exit():
    """V7③：真实采集错误（scan 抛异常）在采集线程退出后仍然保留 error。"""
    collector = FakeCollector(frames=[RuntimeError("ReadProcessMemory 失败")])
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: watcher._thread is None)
        state = watcher.state()
        assert state["phase"] == "error"
        assert "读取游戏内存失败" in (state["error"] or "")
    finally:
        watcher.stop()


def test_real_warmup_error_clears_stopping_note_but_keeps_error():
    """V7③补充：收尾提示挂着的旧线程以真实错误退出 → 提示清掉、真实 error 保留。"""
    gate = threading.Event()
    collector = FakeCollector(warmup_gate=gate, warmup_error=RuntimeError("预热失败"))
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01,
                               stop_timeout=0.05)
    watcher.start()
    try:
        assert wait_until(lambda: collector.warmups == 1)
        stopped = watcher.stop()
        assert any("收尾" in note for note in stopped["notes"])
        gate.set()
        assert wait_until(lambda: watcher._thread is None and not live_watcher_threads())
        state = watcher.state()
        assert "实时采集失败" in (state["error"] or "") and "预热失败" in state["error"]
        assert not any("收尾" in note for note in state["notes"])
    finally:
        gate.set()
        watcher.stop()


def test_concurrent_live_watcher_creates_one_instance(monkeypatch):
    """`webserver._live_watcher` 的「查 → 建」有锁：并发第一次调用只建一个采集器。"""
    created = []

    class SlowWatcher(object):
        def __init__(self, *args, **kwargs):
            time.sleep(0.05)                           # 放大「查 → 建」之间的窗口
            created.append(self)

        def state(self):
            return {"phase": "stopped", "running": False}

        def set_title(self, title):
            return self.state()

    monkeypatch.setattr(live, "LiveWatcher", SlowWatcher)
    monkeypatch.setattr(webserver, "LIVE_WATCHER", None)
    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        results.append(webserver._live_watcher(None))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(created) == 1
    assert len(results) == 4 and all(item is created[0] for item in results)
    assert webserver.LIVE_WATCHER is created[0]


def test_concurrent_start_stop_leaves_no_watcher_threads():
    """多线程同时点开始/停止：不会残留采集线程，最后能干净停掉。"""
    created = []

    def factory():
        collector = FakeCollector()
        created.append(collector)
        return collector

    watcher = live.LiveWatcher(collector_factory=factory, poll=0.01,
                               stop_timeout=0.5, restart_wait=0.5)

    def worker():
        for _ in range(3):
            watcher.start()
            watcher.stop()

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    watcher.stop()
    assert wait_until(lambda: watcher._thread is None and not live_watcher_threads())
    assert watcher.state()["running"] is False
    assert len(created) >= 1 and len(created) <= 18    # 每次真正生效的 start 才建一个采集器
    assert all(collector.stopped for collector in created if collector.warmups)


# ---------------------------------------------------------------- 低危诊断（V4/V6）

def test_bad_ps_writes_one_note_per_command():
    watcher = make_watcher()
    bad = message(cmd="16_6_2", p={"uid": 1, "cf": formation(ps="1504#1801"),
                                    "cl": records()})
    watcher.ingest(bad)
    watcher.ingest(dict(bad, p=dict(bad["p"], uid=2, cf=formation(ps="1504"))))
    notes = [note for note in watcher.state()["notes"] if "不是 9 项" in note]
    assert len(notes) == 1 and "16_6_2" in notes[0]
    # 快照仍然收（棋盘还原不了但精灵表可用）
    assert len(watcher.state()["snapshots"]) == 2


def test_missing_cf_ps_writes_one_note_per_command():
    watcher = make_watcher()
    watcher.ingest({"_cmd": "16_6_11", "p": {"uid": 5, "cl": records()}})
    watcher.ingest({"_cmd": "16_6_11", "p": {"uid": 6, "cl": records()}})
    notes = [note for note in watcher.state()["notes"] if "缺 cf.ps" in note]
    assert len(notes) == 1 and "16_6_11" in notes[0]
    assert watcher.state()["snapshots"] == []
    # 非关注命令里的残缺结构不提示（避免刷屏）
    watcher.ingest({"_cmd": "2_1_10", "p": {"uid": 7, "cl": records()}})
    assert len([note for note in watcher.state()["notes"] if "缺 cf.ps" in note]) == 1


def test_seen_frames_trimming_keeps_newest(monkeypatch):
    monkeypatch.setattr(live, "MAX_SEEN_FRAMES", 2)
    frames = [[frame(message(p=player(uid=index)), "d%d" % index)] for index in range(4)]
    watcher = live.LiveWatcher(collector_factory=lambda: FakeCollector(frames=frames),
                              poll=0.01)
    watcher.start()
    try:
        assert wait_until(lambda: len(watcher.state()["snapshots"]) == 4)
        assert list(watcher._seen_frames) == ["d2", "d3"]   # 保序裁剪：留最近的
    finally:
        watcher.stop()


# ---------------------------------------------------------------- arena.item_detail

def detail_capture(tmp_path, kind="arena"):
    """写一份采集文件并 load：竞技场与排位赛各一条守阵（排位才有 buff_id）。"""
    if kind == "paiwei":
        data = qc_rank_data(job={"mode": "paiwei", "top": 3},
                            defends=[defend("q1", 201, rank=1, rank_source="rank_list",
                                            buff_id=25)])
        filename = "roster-qc-rank-data.json"
    else:
        data = arena_rank_data(job={"mode": "arena", "field": "classic", "zone": 1, "top": 5},
                               defends=[defend("u1", 101, rank=1, rank_source="rank_list")],
                               ranks=[{"rank": 1, "username": "u1"}])
        filename = "roster-a-rank-data.json"
    return load_capture(tmp_path, {filename: data})


@pytest.mark.parametrize("task_key,kind", [("classic-zone1", "arena"), ("paiwei", "paiwei")])
def test_item_detail_matches_arena_detail_field_by_field(tmp_path, task_key, kind):
    data = detail_capture(tmp_path, kind)
    item = next(task for task in data["tasks"] if task["key"] == task_key)["defends"][0]
    one = arena.item_detail(item, kind=kind)
    full = arena.detail(data, task_key, uid=item["uid"])
    assert set(full) - set(one) == {"task", "file", "rank"}
    assert full["task"]["key"] == task_key and full["file"] and full["rank"] == 1
    for key, value in one.items():
        assert full[key] == value, key
    # 排位守阵才带防御之力，竞技场不出现这个键
    assert ("defense_buff" in one["extra"]) is (kind == "paiwei")
    if kind == "paiwei":
        assert one["extra"]["defense_buff"] == 25


def test_item_detail_with_base_of_matches_detail(tmp_path):
    data = detail_capture(tmp_path)
    item = next(task for task in data["tasks"] if task["key"] == "classic-zone1")["defends"][0]
    base_of = {7397 + index: 6900 + index for index in range(5)}
    name_of = {6900 + index: "本体%d" % index for index in range(5)}
    one = arena.item_detail(item, base_of=base_of.get, name_of=name_of.get)
    full = arena.detail(data, "classic-zone1", uid=item["uid"],
                        base_of=base_of.get, name_of=name_of.get)
    for key, value in one.items():
        assert full[key] == value, key
    assert one["base_applied"] is True and one["code"]


# ---------------------------------------------------------------- HTTP 接口

class StubWatcher(object):
    """HTTP 测试用的假采集器：不跑线程、固定一条快照。"""

    def __init__(self):
        self.raw = live.build_snapshot(live.opponent_payloads(message())[0],
                                       message(cmd="16_6_2", bi=25), "16_6_2", found_at=1.5)
        self.calls = []
        self.running = False
        self.title = "My奥奇"

    def state(self):
        return {"running": self.running, "phase": "watching" if self.running else "stopped",
                "pid": 4321, "title": self.title, "started_at": 1.0, "last_frame_at": 2.0,
                "stats": {"scans": 1, "frames": 1, "regions": 2, "bytes": 3, "denied": 0,
                          "undecoded": 4, "warm_regions": 1},
                "commands": {"16_6_2": 1},
                "snapshots": [live.public_snapshot(self.raw)],
                "latest": self.raw["key"], "notes": [], "error": None}

    def start(self):
        self.calls.append("start")
        self.running = True
        return self.state()

    def stop(self):
        self.calls.append("stop")
        self.running = False
        return self.state()

    def snapshot(self, key):
        return self.raw if key == self.raw["key"] else None

    def set_title(self, title):
        self.calls.append(("title", title))
        self.title = title
        return self.state()


@pytest.fixture
def stub_watcher(monkeypatch):
    stub = StubWatcher()
    monkeypatch.setattr("aoqi_sim.webserver.LIVE_WATCHER", stub)
    return stub


@pytest.fixture
def server(tmp_path, monkeypatch, stub_watcher):
    root = str(tmp_path)
    srv = make_server(root, 0, WEB_DIR, root, sim=FakeSim(src=config_src()))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def get(url):
    try:
        with OPENER.open(url) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def post(url, payload, headers=None):
    data = json.dumps(payload).encode("utf-8")
    all_headers = {"Content-Type": "application/json"}
    all_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=all_headers, method="POST")
    try:
        with OPENER.open(request) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def test_api_live_state_shape(server, stub_watcher):
    status, data = get(server + "/api/live/state")
    assert status == 200
    assert set(data) >= {"running", "phase", "pid", "title", "started_at", "last_frame_at",
                        "stats", "commands", "snapshots", "latest", "notes", "error"}
    assert data["phase"] in ("stopped", "starting", "watching", "error", "unsupported")
    # 2026-11-26 新增 undecoded / warm_regions 两个观测键（旧 5 键不变）
    assert set(data["stats"]) == {"scans", "frames", "regions", "bytes", "denied",
                                  "undecoded", "warm_regions"}
    snapshot = data["snapshots"][0]
    assert set(snapshot) == {"key", "cmd", "mode", "uid", "name", "found_at", "power",
                             "formation", "names", "code", "base_applied"}
    assert "pets" not in snapshot


def test_api_live_start_and_stop_require_local_origin(server, stub_watcher):
    status, data = post(server + "/api/live/start", {}, {"Origin": "http://evil.example"})
    assert status == 400 and "本机" in data["error"] and stub_watcher.calls == []
    status, data = post(server + "/api/live/stop", {}, {"Origin": "http://evil.example"})
    assert status == 400 and stub_watcher.calls == []


def test_api_live_start_accepts_title_and_returns_state(server, stub_watcher):
    status, data = post(server + "/api/live/start", {"title": "我的奥奇"},
                        {"Origin": "http://127.0.0.1:8765"})
    assert status == 200 and data["phase"] == "watching" and data["running"] is True
    assert ("title", "我的奥奇") in stub_watcher.calls and "start" in stub_watcher.calls
    status, data = post(server + "/api/live/start", {})
    assert status == 200 and stub_watcher.calls.count("start") == 2


def test_api_live_start_rejects_bad_title(server, stub_watcher):
    status, data = post(server + "/api/live/start", {"title": "   "})
    assert status == 400 and "title" in data["error"]
    status, data = post(server + "/api/live/stop", {})
    assert status == 200 and data["phase"] == "stopped" and "stop" in stub_watcher.calls


def test_api_live_detail_shape_and_404(server, stub_watcher):
    key = stub_watcher.raw["key"]
    status, data = get(server + "/api/live/detail?key=" + key)
    assert status == 200
    assert data["snapshot"]["key"] == key
    assert set(data["detail"]) == {"uid", "name", "speed", "power", "formation", "names", "extra",
                                   "base_applied", "code", "pets", "warnings"}
    assert data["detail"]["extra"]["defense_buff"] == 25      # 排位快照
    assert set(data["message"]) == {"uid", "name", "cf", "cl"}
    assert data["message"]["cf"]["ps"] == formation()["ps"]
    status, data = get(server + "/api/live/detail?key=nope")
    assert status == 404 and "找不到" in data["error"]
    status, data = get(server + "/api/live/detail")
    assert status == 400 and "key" in data["error"]


def test_api_live_detail_uses_already_loaded_resources(tmp_path, stub_watcher):
    """官方资源已经加载过时，详情顺手给本体名/本体代码（base_applied=True）。"""
    root = str(tmp_path)
    srv = make_server(root, 0, WEB_DIR, root,
                      sim=FakeSim(src=config_src(), loaded=config_src()))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        status, data = get(url + "/api/live/detail?key=" + stub_watcher.raw["key"])
    finally:
        srv.shutdown()
        srv.server_close()
    assert status == 200
    assert data["detail"]["base_applied"] is True
    assert data["detail"]["names"]["7433"] == "雷"            # 7433 的本体名（皮肤归并）
    assert data["snapshot"]["base_applied"] is False           # 采集时没有官方资源


def test_api_live_config_fills_code_base(monkeypatch, tmp_path, stub_watcher):
    root = str(tmp_path)
    srv = make_server(root, 0, WEB_DIR, root, sim=FakeSim(src=config_src()))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        status, data = get(url + "/api/live/config?key=" + stub_watcher.raw["key"])
    finally:
        srv.shutdown()
        srv.server_close()
    assert status == 200
    assert set(data) >= {"available", "affix", "hero_skill", "psychic_skill", "transform_skills",
                         "pets", "warnings", "unknown", "code_base", "base_applied"}
    assert data["available"] is True and data["base_applied"] is True
    assert data["code_base"].startswith("AQ") and data["code_base"].endswith("LEGEND")
    assert data["defense_buff"]["id"] == 25
    assert data["pets"]["1504"]["base_race_id"] == 6984


def test_api_live_config_503_when_resources_unavailable(monkeypatch, tmp_path, stub_watcher):
    root = str(tmp_path)
    srv = make_server(root, 0, WEB_DIR, root, sim=FakeSim(src=None))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        status, data = get(url + "/api/live/config?key=" + stub_watcher.raw["key"])
        assert status == 503 and "资源" in data["error"]
        status, data = get(url + "/api/live/config?key=nope")
        assert status == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_live_end_to_end_with_real_watcher(tmp_path, monkeypatch):
    """真 LiveWatcher + 假采集器走一遍 HTTP：start → state → detail → config → stop。"""
    collector = FakeCollector(frames=[[frame(message(), "d1")]])
    watcher = live.LiveWatcher(collector_factory=lambda: collector, poll=0.01)
    monkeypatch.setattr("aoqi_sim.webserver.LIVE_WATCHER", watcher)
    root = str(tmp_path)
    srv = make_server(root, 0, WEB_DIR, root, sim=FakeSim(src=config_src()))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        status, data = post(url + "/api/live/start", {})
        assert status == 200 and data["phase"] in ("starting", "watching")
        assert wait_until(lambda: len(get(url + "/api/live/state")[1]["snapshots"]) == 1)
        key = get(url + "/api/live/state")[1]["latest"]
        status, detail = get(url + "/api/live/detail?key=" + key)
        assert status == 200 and detail["detail"]["uid"] == 77
        assert detail["message"]["uid"] == 77 and detail["message"]["cl"]
        status, config = get(url + "/api/live/config?key=" + key)
        assert status == 200 and config["base_applied"] is True and config["code_base"]
        status, stopped = post(url + "/api/live/stop", {})
        assert status == 200 and stopped["phase"] == "stopped" and stopped["running"] is False
        assert collector.stopped is True
    finally:
        watcher.stop()
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- right.pvp.message
def test_resolve_opponent_accepts_live_message():
    uid = live.opponent_payloads(message())[0]["uid"]
    opponent = _resolve_opponent(None, {"message": {"uid": uid, "name": "对手甲",
                                                    "cf": formation(), "cl": records()}})
    assert opponent["uid"] == 77 and opponent["name"] == "对手甲"
    assert opponent["cf"]["ps"] == formation()["ps"]
    assert sorted(opponent["records"]) == [1504, 1801, 1813]
    # 完整消息形状也接受（前端可能直接塞采集到的那条）
    again = _resolve_opponent(None, {"message": message()})
    assert again["uid"] == 77 and again["records"][1504]["r"] == 7433


def test_resolve_opponent_rejects_invalid_message():
    with pytest.raises(WebDataError):
        _resolve_opponent(None, {"message": {"name": "没有 uid", "cf": formation()}})
    with pytest.raises(WebDataError):
        _resolve_opponent(None, {"message": "不是对象"})
    with pytest.raises(WebDataError):
        _resolve_opponent(None, {"message": {"uid": 1, "cf": "坏", "cl": []}})
    with pytest.raises(WebDataError):
        _resolve_opponent(None, {})
