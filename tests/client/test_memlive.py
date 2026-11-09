# -*- coding: utf-8 -*-
"""aoqi_client.memlive 的测试。

全部用假 Win32 后端（FakeBackend）跑：不打开任何真实进程、不读真实内存、不需要管理员，
也不需要游戏窗口；扫描对象就是测试里放好的字节。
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
    """假的 Win32 后端。

    句柄故意用元组而不用整数：`0` 在真实现里表示打开失败，元组保证假句柄恒为真值。
    """

    def __init__(self, pid=ROOT_PID, regions=None, children=()):
        self.pid = pid
        self.regions = dict(regions or {})
        self.children = list(children)
        self.window_pid = pid
        self.denied = set()
        self.last_title_part = None
        self.opened = 0
        self.closed = 0

    # —— 进程树 / 窗口 ——
    def find_window_pid(self, title_part="My奥奇"):
        self.last_title_part = title_part
        return self.window_pid

    def list_descendant_pids(self, root_pid):
        return [root_pid] + list(self.children)

    # —— 进程内存 ——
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

    # —— 测试便利 ——
    def write(self, base, data):
        self.regions[base] = bytes(data)


@pytest.fixture
def backend():
    """把 memlive 的 Win32 后端换成假实现，用例结束后恢复。"""
    fake = FakeBackend()
    previous = memlive.set_backend(fake)
    try:
        yield fake
    finally:
        memlive.set_backend(previous)


def make_collector(**kwargs):
    """用当前注入的假后端建一个采集器（关心 16_24_F 与 16_6_2）。"""
    kwargs.setdefault("patterns", ("16_24_F", "16_6_2"))
    return memlive.MemoryFrameCollector(ROOT_PID, **kwargs)


# ———————————————————————————— 平台 / 后端 ————————————————————————————

def test_is_supported_false_off_windows(monkeypatch):
    monkeypatch.setattr(memlive, "_platform_supported", lambda: False)
    previous = memlive.set_backend(None)
    try:
        assert memlive.is_supported() is False
        # 非 Windows 不去碰 ctypes/Windows API，而是给出明确的中文错误
        with pytest.raises(memlive.MemLiveError):
            memlive.find_window_pid()
        with pytest.raises(memlive.MemLiveError):
            memlive.list_descendant_pids(ROOT_PID)
    finally:
        memlive.set_backend(previous)


def test_is_supported_true_on_windows(monkeypatch):
    monkeypatch.setattr(memlive, "_platform_supported", lambda: True)
    assert memlive.is_supported() is True


def test_find_window_pid_uses_backend(backend):
    assert memlive.find_window_pid() == ROOT_PID
    assert backend.last_title_part == "My奥奇"
    backend.window_pid = None
    assert memlive.find_window_pid("奥奇") is None
    assert backend.last_title_part == "奥奇"


# ———————————————————————————— recover_frame ————————————————————————————

def test_recover_frame_finds_valid_frame():
    data = frame({"_cmd": "16_24_F", "d": "payload"})
    buffer = b"\x00" * 64 + data + b"\x00" * 16
    hit = buffer.index(b"16_24_F")
    assert memlive.recover_frame(buffer, hit) == data


def test_recover_frame_rejects_wrong_length():
    data = bytearray(frame({"_cmd": "16_24_F", "d": "payload"}))
    hit_buffer = b"\x00" * 32 + bytes(data) + b"\x00" * 32
    hit = hit_buffer.index(b"16_24_F")

    too_small = bytearray(data)
    struct.pack_into(">I", too_small, 0, 5)          # 长度不到最小帧长
    buffer = b"\x00" * 32 + bytes(too_small) + b"\x00" * 32
    assert memlive.recover_frame(buffer, hit) is None

    too_large = bytearray(data)
    struct.pack_into(">I", too_large, 0, 4096)       # 长度超出缓冲区
    buffer = b"\x00" * 32 + bytes(too_large) + b"\x00" * 32
    assert memlive.recover_frame(buffer, hit) is None


def test_recover_frame_rejects_undecodable_body():
    # 长度字段与标志都合法，但 AMF3 解不开（0x0a 后面跟着未知类型标记 0xff）
    body = b"\x0a\xff" + b"16_24_F" + b"z" * 24
    payload = b"\x00" + body
    data = struct.pack(">I", len(payload)) + payload
    buffer = b"\x00" * 16 + data + b"\x00" * 16
    assert memlive.recover_frame(buffer, buffer.index(b"16_24_F")) is None


def test_recover_frame_requires_cmd():
    # 能解码，但顶层没有 _cmd：不是下行帧
    data = frame({"p": "16_24_F", "zz": "y" * 8})
    buffer = b"\x00" * 32 + data + b"\x00" * 32
    assert memlive.recover_frame(buffer, buffer.index(b"16_24_F")) is None


def test_recover_frame_ignores_out_of_range_hit():
    data = frame({"_cmd": "16_24_F", "d": "payload"})
    assert memlive.recover_frame(data, len(data)) is None


# ———————————————————————————— scan_buffer ————————————————————————————

def test_scan_buffer_finds_same_content_at_different_addresses():
    data = frame({"_cmd": "16_24_F", "d": "副本"})
    buffer = b"\x00" * 32 + data + b"\x00" * 64 + data + b"\x00" * 32
    found = memlive.scan_buffer(buffer, ("16_24_F",))
    assert len(found) == 2                       # 同一内容在不同地址 = 两条
    assert found[0]["offset"] < found[1]["offset"]
    assert found[0]["digest"] == found[1]["digest"]
    assert found[0]["command"] == "16_24_F"
    assert found[0]["message"]["_cmd"] == "16_24_F"
    assert found[0]["frame"] == data


def test_scan_buffer_accepts_bytes_patterns():
    data = frame({"_cmd": "16_6_2", "d": "x"})
    buffer = b"\x00" * 16 + data + b"\x00" * 16
    found = memlive.scan_buffer(buffer, (b"16_6_2",), max_frames=1)
    assert len(found) == 1
    assert found[0]["command"] == "16_6_2"


def test_scan_buffer_ignores_junk_hits():
    buffer = b"\x00" * 32 + b"16_24_F" + b"\x00" * 32   # 只有命令字符串，没有帧
    assert memlive.scan_buffer(buffer, ("16_24_F",)) == []


# ———————————————————————————— MemoryFrameCollector ————————————————————————————

def test_warmup_marks_old_frames_seen(backend):
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    assert collector.root_pid == ROOT_PID
    assert collector.pid == ROOT_PID
    assert collector.warmup() == 1
    assert collector.scan_once() == []            # 旧帧不算新帧
    assert collector.messages == []
    assert collector.stats["frames"] == 1         # frames 含预热的旧帧
    assert collector.stats["scans"] == 2


def test_scan_once_returns_new_frames_with_metadata(backend):
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    collector.warmup()

    backend.write(0x1000, NEW_FRAME)               # 同一地址内容变了 = 新帧
    items = collector.scan_once()
    assert len(items) == 1
    item = items[0]
    assert item["command"] == "16_6_2"
    assert item["message"]["_cmd"] == "16_6_2"
    assert item["pid"] == ROOT_PID
    assert item["address"] == 0x1000 + item["offset"]
    assert item["frame"] == NEW_FRAME

    # 同一 (pid, 地址, 内容哈希) 不再算新帧
    assert collector.scan_once() == []
    assert collector.stats["frames"] == 2
    assert collector.stats["denied"] == 0
    assert collector.stats["regions"] >= 1
    assert collector.stats["bytes"] >= len(NEW_FRAME)


def test_scan_once_treats_new_copy_as_new_frame(backend):
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    collector.warmup()                             # 0x1000 的旧帧登记为「见过」

    backend.write(0x2000, OLD_FRAME)               # 同一份响应的另一个副本：新地址 = 新帧
    # 新地址不在热点里，靠兜底全扫发现（后台线程每隔 full_scan_every 秒做一次）
    items = collector.scan_once(full=True)
    assert len(items) == 1
    assert items[0]["address"] == 0x2000 + items[0]["offset"]
    assert items[0]["frame"] == OLD_FRAME

    backend.write(0x3000, NEW_FRAME)               # 又是新地址、新内容
    items = collector.scan_once(full=True)
    assert len(items) == 1
    assert items[0]["command"] == "16_6_2"
    assert items[0]["digest"] == memlive.scan_buffer(NEW_FRAME, ("16_6_2",))[0]["digest"]


def test_stats_denied_when_process_unreadable(backend):
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    collector.warmup()
    backend.denied.add(ROOT_PID)
    assert collector.scan_once() == []
    assert collector.stats["denied"] == 1


def test_collector_with_unknown_pid_is_harmless(backend):
    collector = memlive.MemoryFrameCollector(
        ROOT_PID + 1, patterns=("16_24_F",), max_pid_writable_mb=0, hot_only_large_mb=1e9)
    assert collector.pids == []
    assert collector.warmup() == 0
    assert collector.scan_once() == []


def test_start_and_stop_deliver_new_frames(backend):
    backend.write(0x1000, OLD_FRAME)
    received = []
    done = threading.Event()

    def on_frame(item):
        received.append(item)
        done.set()

    collector = make_collector(poll=0.01, on_frame=on_frame, full_scan_every=3600.0)
    collector.warmup()
    backend.write(0x1000, NEW_FRAME)

    collector.start()
    collector.start()                              # 幂等：不会起第二个线程
    try:
        assert done.wait(5.0) is True
    finally:
        collected = collector.stop()
        again = collector.stop()                   # 幂等：再停一次不报错

    assert len(received) == 1
    assert received[0]["command"] == "16_6_2"
    assert len(collected) == 1 == len(again)
    stamps = [stamp for stamp, _item in collector.messages]
    assert len(stamps) == 1
    assert isinstance(stamps[0], float)
    assert collector.messages[0][1]["command"] == "16_6_2"


def test_on_frame_exception_does_not_kill_thread(backend):
    backend.write(0x1000, OLD_FRAME)
    calls = []
    done = threading.Event()

    def on_frame(item):
        calls.append(item)
        done.set()
        raise RuntimeError("回调故意抛错")

    collector = make_collector(poll=0.01, on_frame=on_frame, full_scan_every=3600.0)
    collector.warmup()
    backend.write(0x1000, NEW_FRAME)
    collector.start()
    try:
        assert done.wait(5.0) is True
    finally:
        collector.stop()
    assert len(calls) == 1


def test_hot_only_process_scans_hot_regions_only(backend):
    # 把进程判成「超大进程」（Flash 插件那种）：只在预热全扫一次学热点
    backend.write(0x1000, OLD_FRAME)
    collector = memlive.MemoryFrameCollector(
        ROOT_PID, patterns=("16_24_F", "16_6_2"), max_pid_writable_mb=0, hot_only_large_mb=0)
    assert collector.hot_only_pids == {ROOT_PID}
    assert collector.warmup() == 1

    backend.write(0x3000, NEW_FRAME)               # 新地址不在热点里
    assert collector.scan_once() == []
    assert collector.scan_once(full=True) == []

    backend.write(0x1000, NEW_FRAME)               # 热点区域里的新内容照样能收到
    items = collector.scan_once()
    assert len(items) == 1
    assert items[0]["address"] == 0x1000 + items[0]["offset"]


def test_handles_are_closed(backend):
    """每次打开的进程句柄都要关掉（预热、全扫、热点扫都不漏）。"""
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector()
    collector.warmup()
    collector.scan_once()
    collector.scan_once(full=True)
    assert backend.opened > 0
    assert backend.closed == backend.opened


def test_watch_commands_matches_expected_set():
    assert memlive.WATCH_COMMANDS == (
        "16_24_A", "16_24_E", "16_24_F", "16_24_L", "16_24_O",
        "16_6_0", "16_6_2", "16_6_5", "16_6_6", "16_6_7", "16_6_10", "16_6_11",
    )
    assert len(memlive.WATCH_COMMANDS) == 12
