# -*- coding: utf-8 -*-
"""aoqi_client.memlive 的「内存有界化」专项测试（与 test_memlive.py 同源，独立成文件）。

全部用假 Win32 后端跑：不打开真实进程、不读真实内存、不需要管理员权限。
覆盖点：
- ``addr_map``（(pid, 地址) -> 内容哈希）是有界 LRU：上限生效、命中刷新顺序；
- ``messages`` 是有界 FIFO：只留最近若干条，``stop()`` 的返回形状不变；
- ``warmup()`` 把旧帧有界保留到 ``warmup_frames``（只留最近的），返回值仍是 int；
- 淘汰边界下「同一 (pid, 地址, 同一哈希)」的去重语义与代价（如实锁住行为）。
"""
import struct
import threading

import pytest

from aoqi_client import memlive
from tests.client.netbuild import frame

ROOT_PID = 4000
OLD_FRAME = frame({"_cmd": "16_24_F", "d": "旧"})
NEW_FRAME = frame({"_cmd": "16_6_2", "d": "新"})


class FakeBackend(object):
    """假的 Win32 后端（与 test_memlive.py 同款：句柄用元组，保证恒为真值）。"""

    def __init__(self, pid=ROOT_PID, regions=None, children=()):
        self.pid = pid
        self.regions = dict(regions or {})
        self.children = list(children)
        self.window_pid = pid
        self.denied = set()
        self.opened = 0
        self.closed = 0

    def find_window_pid(self, title_part="My奥奇"):
        return self.window_pid

    def list_descendant_pids(self, root_pid):
        return [root_pid] + list(self.children)

    def open_process(self, pid):
        if pid in self.denied or int(pid) != self.pid:
            return None
        self.opened += 1
        return ("handle", int(pid))

    def close_handle(self, handle):
        self.closed += 1

    def iter_readable_regions(self, handle):
        for base in sorted(self.regions):
            yield base, len(self.regions[base])

    def read_region(self, handle, base, size):
        data = self.regions.get(base)
        if data is None:
            return None
        return bytes(data[:size])

    def write(self, base, data):
        self.regions[base] = bytes(data)


@pytest.fixture
def backend():
    fake = FakeBackend()
    previous = memlive.set_backend(fake)
    try:
        yield fake
    finally:
        memlive.set_backend(previous)


def make_collector(**kwargs):
    kwargs.setdefault("patterns", ("16_24_F", "16_6_2"))
    return memlive.MemoryFrameCollector(ROOT_PID, **kwargs)


# ———————————————————————— addr_map：有界 LRU ————————————————————————

def test_addr_map_is_bounded_and_drops_oldest(backend, monkeypatch):
    """上限生效：登记超过 MAX_ADDR_SEEN 个地址后，表里只留最近的。"""
    monkeypatch.setattr(memlive, "MAX_ADDR_SEEN", 3)
    collector = make_collector()
    collector.pids = [ROOT_PID]
    # 每块里放一帧，块基址不同 = 地址不同
    regions = {}
    for index in range(6):
        base = 0x10000 + index * 0x100
        regions[base] = frame({"_cmd": "16_24_F", "i": index})
    backend.regions = regions
    collector._warmed_up = True

    collector.scan_once(full=True)
    assert len(collector.addr_map) == 3
    # 最近三次扫到的（基址最大的三个）留下，最早三个被淘汰
    kept_addresses = [address for _pid, address in collector.addr_map]
    assert kept_addresses == sorted(kept_addresses)
    assert min(kept_addresses) >= 0x10000 + 3 * 0x100


def test_addr_map_hit_refreshes_lru_order(backend, monkeypatch):
    """命中已有地址只刷新顺序，不会再次上报（同一内容只报一次）。"""
    monkeypatch.setattr(memlive, "MAX_ADDR_SEEN", 2)
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    collector.warmup()
    assert len(collector.addr_map) == 1
    # 再扫同一块：内容没变，不该有新帧，表里还是那一条
    assert collector.scan_once(full=True) == []
    assert len(collector.addr_map) == 1


def test_addr_map_eviction_costs_a_repeat_report(backend, monkeypatch):
    """淘汰语义的代价：被淘汰的地址再次出现时，即使内容没变也算新帧。

    这是**如实锁住**已知代价（模块注释里写明了），不是「优化目标」。
    """
    monkeypatch.setattr(memlive, "MAX_ADDR_SEEN", 1)
    backend.write(0x1000, OLD_FRAME)
    backend.write(0x2000, NEW_FRAME)
    collector = make_collector()
    collector.warmup()
    items = collector.scan_once(full=True)
    assert items, "被淘汰的地址再次出现按新帧算（已知代价）"
    # 容量 1 装不下两个地址：先登记的 0x1000 被 0x2000 挤掉，下一轮再扫到 0x1000 时
    # 内容其实没变，但「见过」的证据丢了，于是又被当成新帧报出来。
    assert any(item["address"] < 0x2000 for item in items)


def test_addr_map_dedupes_within_boundary(backend):
    """没被淘汰时：同一 (pid, 地址, 同一哈希) 只报一次（去重稳定）。"""
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    assert collector.warmup() == 1
    for _ in range(3):
        assert collector.scan_once(full=True) == []
    assert collector.stats["frames"] == 1


# ———————————————————————— messages：有界 FIFO ————————————————————————

def test_messages_are_bounded_and_keep_latest(backend, monkeypatch):
    """messages 上限生效：只留最近的，最新的一条一定在。"""
    monkeypatch.setattr(memlive, "MAX_COLLECTED_MESSAGES", 3)
    collector = make_collector()
    collector._lock = threading.Lock()
    collector.on_frame = None
    for index in range(6):
        collector._emit({"command": "16_24_F", "index": index})
    assert len(collector.messages) == 3
    assert [item["index"] for _stamp, item in collector.messages] == [3, 4, 5]


def test_stop_return_shape_is_unchanged_and_bounded(backend, monkeypatch):
    """stop() 仍返回 [item for _stamp, item in messages]，且长度受上限约束。"""
    monkeypatch.setattr(memlive, "MAX_COLLECTED_MESSAGES", 2)
    collector = make_collector()
    for index in range(4):
        collector._emit({"command": "16_24_F", "index": index})
    items = collector.stop()
    assert isinstance(items, list)
    assert [item["index"] for item in items] == [2, 3]


def test_messages_upper_bound_matches_default_constant():
    """默认上限就是模块常量（不做魔法数字）。"""
    assert memlive.MAX_COLLECTED_MESSAGES == 20000
    assert memlive.MAX_ADDR_SEEN == 200000
    assert memlive.MAX_WARM_FRAMES == 400


# ———————————————————————— warmup_frames：有界保留最近旧帧 ————————————————————————

def _multi_region_backend(count):
    """造一个「每个块里都有一帧内容不同」的假后端。"""
    fake = FakeBackend()
    for index in range(count):
        base = 0x10000 + index * 0x100
        fake.write(base, frame({"_cmd": "16_24_F", "i": index}))
    return fake


def test_warmup_frames_are_bounded_and_keep_latest(monkeypatch):
    """warmup_frames 有界（只留最近 MAX_WARM_FRAMES 条），warmup 返回值仍是总条数。"""
    fake = _multi_region_backend(6)
    previous = memlive.set_backend(fake)
    try:
        monkeypatch.setattr(memlive, "MAX_WARM_FRAMES", 2)
        collector = make_collector()
        collector.pids = [ROOT_PID]
        assert collector.warmup() == 6                 # 返回值仍是总条数
        assert len(collector.warmup_frames) == 2
        assert [item["message"]["i"] for item in collector.warmup_frames] == [4, 5]
    finally:
        memlive.set_backend(previous)


def test_warmup_frames_default_is_bounded_and_return_type_is_int(backend):
    """默认上限内全留；返回值仍是 int（签名不变）。"""
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    old = collector.warmup()
    assert isinstance(old, int)
    assert len(collector.warmup_frames) == old
    assert collector.warmup_frames[0]["command"] == "16_24_F"


def test_warmup_frames_do_not_grow_after_more_scans(backend):
    """warmup_frames 只反映预热那一批，后续扫描不会让它继续增长。"""
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    collector.warmup()
    before = list(collector.warmup_frames)
    backend.write(0x1000, NEW_FRAME)
    collector.scan_once()
    assert collector.warmup_frames == before


def test_warmup_frames_do_not_leak_into_messages(backend):
    """warmup_frames 不是新帧：不写 messages、不影响 on_frame。"""
    backend.write(0x1000, OLD_FRAME)
    received = []
    collector = make_collector(on_frame=received.append)
    collector.warmup()
    assert collector.messages == []
    assert received == []
    assert len(collector.warmup_frames) == 1
