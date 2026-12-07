# -*- coding: utf-8 -*-
"""aoqi_client.memlive 的测试。

全部用假 Win32 后端（FakeBackend）跑：不打开任何真实进程、不读真实内存、不需要管理员，
也不需要游戏窗口；扫描对象就是测试里放好的字节。
"""
import struct
import threading
import time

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
    assert backend.last_title_part is None
    assert memlive.find_window() == {"pid": ROOT_PID, "title": "", "class_name": ""}
    backend.window_pid = None
    assert memlive.find_window_pid("Air奥奇传说") is None
    assert backend.last_title_part == "Air奥奇传说"
    assert memlive.find_window("Air奥奇传说") is None


def test_select_window_candidate_auto_detects_air_and_ignores_dialog(monkeypatch):
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    windows = [
        (101, "Air奥奇传说 · 客户端没有响应", "Aoqi.Dialog", 540, 252),
        (102, "Air奥奇传说 - 记事本", "Notepad", 600, 400),
        (103, "Air奥奇传说", "Aoqi.RustHost", 960, 600),
    ]
    picked = memlive._select_window_candidate(windows)
    assert picked == (103, "Air奥奇传说", "Aoqi.RustHost", 960, 600)


def test_select_window_candidate_prefers_my_then_explicit_air_and_env(monkeypatch):
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    windows = [
        (201, "Air奥奇传说", "Aoqi.RustHost", 960, 600),
        (202, "My奥奇传说Pro 3.5.0", "Chrome_WidgetWin_1", 960, 560),
    ]
    assert memlive._select_window_candidate(windows)[0] == 202
    assert memlive._select_window_candidate(windows, "Air奥奇传说")[0] == 201

    monkeypatch.setenv("AOQI_WINDOW_TITLE", "Air奥奇传说")
    assert memlive._select_window_candidate(windows)[0] == 201


def test_windows_backend_find_window_returns_pid_and_title(monkeypatch):
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    stub = object.__new__(memlive._WindowsBackend)
    stub._enum_visible_windows = lambda: [
        (101, "Air奥奇传说 · 客户端没有响应", "Aoqi.Dialog", 540, 252),
        (103, "Air奥奇传说", "Aoqi.RustHost", 960, 600),
    ]
    stub._window_pid = lambda hwnd: 5566 if hwnd == 103 else 9999
    assert stub.find_window() == {"pid": 5566, "title": "Air奥奇传说", "class_name": "Aoqi.RustHost"}
    assert stub.find_window_pid() == 5566
    assert stub.find_window("不存在的窗口") is None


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


# ———————————————————————————— Air奥奇传说内存适配 ————————————————————————————

class _MultiPidBackend(FakeBackend):
    """支持多进程各自内存大小与独立区域的假后端（测 Air奥奇单进程大堆与动态子进程）。"""

    def __init__(self, pid=ROOT_PID, sizes=None, pid_regions=None, children=()):
        FakeBackend.__init__(self, pid=pid, children=children)
        self.sizes = dict(sizes or {})
        self.pid_regions = {int(k): dict(v) for k, v in (pid_regions or {}).items()}

    def open_process(self, pid):
        pid = int(pid)
        if pid in self.denied:
            return None
        if pid not in self.sizes and pid not in self.pid_regions:
            return None
        self.opened += 1
        return ("handle", pid)

    def iter_readable_regions(self, handle):
        pid = handle[1]
        if pid in self.pid_regions:
            for base in sorted(self.pid_regions[pid]):
                yield base, len(self.pid_regions[pid][base])
            return
        if pid in self.sizes:
            yield 0x400000, self.sizes[pid]

    def read_region(self, handle, base, size):
        pid = handle[1]
        data = self.pid_regions.get(pid, {}).get(base)
        if data is None:
            return None
        return bytes(data[:size])


def test_air_default_accepts_process_over_256mb():
    fake = _MultiPidBackend(sizes={ROOT_PID: 400 * 1048576})
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert collector.pids == [ROOT_PID]
        assert collector.hot_only_pids == set()
    finally:
        memlive.set_backend(previous)


def test_air_root_pid_over_1024mb_falls_back_to_hot_only_instead_of_dropping():
    child_webview = ROOT_PID + 10
    big_child_flash = ROOT_PID + 20
    fake = _MultiPidBackend(
        sizes={
            ROOT_PID: 1200 * 1048576,          # Air奥奇主进程（Aoqi.RustHost + Ruffle）超过 1024MB
            child_webview: 64 * 1048576,       # 闲置 WebView2 子进程
            big_child_flash: 2500 * 1048576,   # 外部超大子进程（非 root_pid）仍跳过
        },
        children=(child_webview, big_child_flash),
    )
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert ROOT_PID in collector.pids
        assert ROOT_PID in collector.hot_only_pids
        assert child_webview in collector.pids
        assert child_webview not in collector.hot_only_pids
        assert big_child_flash not in collector.pids
    finally:
        memlive.set_backend(previous)


def test_air_default_max_region_scans_4mb_heap_segment(backend):
    # 4MB 堆段（> 旧上限 2MB，<= 新上限 16MB）默认可扫出帧
    blob = b"\x00" * 64 + NEW_FRAME + b"\x00" * (4 * 1048576)
    backend.write(0x1000, b"\x00" * 64)
    collector = make_collector()
    collector.warmup()
    backend.write(0x2000, blob)
    items = collector.scan_once(full=True)
    assert len(items) == 1
    assert items[0]["command"] == "16_6_2"


def test_hot_only_process_with_empty_hot_learns_on_full_scan(backend):
    # 在大厅预热时内存里尚无帧（hot 为空）；之后进竞技场，full=True 时能学到热点并捕获
    backend.write(0x1000, b"\x00" * 128)
    collector = memlive.MemoryFrameCollector(
        ROOT_PID, patterns=("16_24_F", "16_6_2"), max_pid_writable_mb=0, hot_only_large_mb=0)
    assert collector.hot_only_pids == {ROOT_PID}
    assert collector.warmup() == 0
    assert collector.hot_regions.get(ROOT_PID) == {}

    backend.write(0x3000, NEW_FRAME)
    assert collector.scan_once(full=False) == []
    items = collector.scan_once(full=True)
    assert len(items) == 1
    assert items[0]["command"] == "16_6_2"
    assert 0x3000 in collector.hot_regions[ROOT_PID]


def test_full_scan_discovers_newly_spawned_child_process():
    child_pid = ROOT_PID + 5
    fake = _MultiPidBackend(pid_regions={ROOT_PID: {0x1000: b"\x00" * 64}})
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert collector.pids == [ROOT_PID]
        collector.warmup()

        # 登录后拉起新子进程并收到对手阵容帧
        fake.children.append(child_pid)
        fake.pid_regions[child_pid] = {0x2000: NEW_FRAME}
        items = collector.scan_once(full=True)
        assert child_pid in collector.pids
        assert len(items) == 1
        assert items[0]["pid"] == child_pid
        assert items[0]["command"] == "16_6_2"
    finally:
        memlive.set_backend(previous)


def _sealed_amf3_body(cmd, with_bi=False):
    """构造与真实奥奇服务器一致的 AMF3 密封对象体：{p, r, _cmd[, bi]}。"""
    def _u29_str(text):
        raw = text.encode("utf-8")
        return bytes([(len(raw) << 1) | 1]) + raw

    # p = {uid: 77, n: "无敌笑U"}（2 个密封字段）
    p_obj = b"\x0a\x23\x01" + _u29_str("uid") + _u29_str("n") + b"\x04\x4d" + b"\x06" + _u29_str("无敌笑U")
    if with_bi:
        # 顶层 4 字段：{p, r, _cmd, bi}
        return (b"\x0a\x43\x01" + _u29_str("p") + _u29_str("r") + _u29_str("_cmd") + _u29_str("bi")
                + p_obj + b"\x04\x01" + b"\x06" + _u29_str(cmd) + b"\x04\x19")
    # 顶层 3 字段：{p, r, _cmd}
    return (b"\x0a\x33\x01" + _u29_str("p") + _u29_str("r") + _u29_str("_cmd")
            + p_obj + b"\x04\x01" + b"\x06" + _u29_str(cmd))


def _u29_len(text):
    """键/短字符串的 utf8-vr：U29S 长度 + UTF-8（不含 0x06 类型标记）。"""
    raw = text.encode("utf-8")
    return bytes([(len(raw) << 1) | 1]) + raw


def _amf3_int(value):
    """AMF3 整数（测试里只用到 0 ~ 2^21-1）。"""
    if value < 0x80:
        return b"\x04" + bytes([value])
    if value < 0x4000:
        return b"\x04" + bytes([0x80 | (value >> 7), value & 0x7F])
    return b"\x04" + bytes([0x80 | (value >> 14), 0x80 | ((value >> 7) & 0x7F), value & 0x7F])


def _sealed_str(text):
    return b"\x06" + _u29_len(text)


def _u29_num(value):
    """AMF3 U29 数值编码（成员数 >= 8 时开头必须是多字节，否则 0x80 位会被当成续行）。"""
    if value < 0x80:
        return bytes([value])
    if value < 0x4000:
        return bytes([0x80 | (value >> 7), value & 0x7F])
    return bytes([0x80 | (value >> 14), 0x80 | ((value >> 7) & 0x7F), value & 0x7F])


def _sealed(members):
    """members = [(键名, 值字节)] → AMF3 密封对象体（内联 traits、空类名 0x01）。"""
    head = b"\x0a" + _u29_num((len(members) << 4) | 0x03) + b"\x01"
    keys = b"".join(_u29_len(name) for name, _value in members)
    values = b"".join(value for _name, value in members)
    return head + keys + values


def _player_16_6_11():
    """实机 16_6_11 的 p：uid / n / sp / isd / cf{ps,hs} / cl[2] / fts。"""
    cf = _sealed([("ps", _sealed_str("1504#1801#1813#0#0#0#0#0#0")),
                  ("hs", _amf3_int(307605))])
    cl = (b"\x09\x05\x01"
          + _sealed([("id", _amf3_int(1504)), ("r", _amf3_int(7433))])
          + _sealed([("id", _amf3_int(1801)), ("r", _amf3_int(7600))]))
    return _sealed([("uid", _amf3_int(77)),
                    ("n", _sealed_str("对手甲")),
                    ("sp", _amf3_int(9344)),
                    ("isd", b"\x02"),
                    ("cf", cf),
                    ("cl", cl),
                    ("fts", b"\x09\x01\x01")])


def _body_16_6_11(cmd="16_6_11"):
    """实机 12 成员密封对象：p, isk, rs, score, r, lmt, bi, _cmd, ai, cl, ruid, rn。"""
    return _sealed([
        ("p", _player_16_6_11()),
        ("isk", b"\x02"),
        ("rs", _amf3_int(0)),
        ("score", _amf3_int(1234)),
        ("r", _amf3_int(0)),
        ("lmt", _amf3_int(0)),
        ("bi", _amf3_int(25)),
        ("_cmd", _sealed_str(cmd)),
        ("ai", _amf3_int(0)),
        ("cl", b"\x09\x01\x01"),
        ("ruid", _amf3_int(77)),
        ("rn", _sealed_str("对手甲")),
    ])

def test_recover_bare_frame_handles_intact_ruffle_bytearray():
    body = _sealed_amf3_body("16_24_F", with_bi=False)
    buf = b"\x00" * 40 + body + b"\x00" * 32
    found = memlive.scan_buffer(buf, ("16_24_F",))
    assert len(found) == 1
    assert found[0]["command"] == "16_24_F"
    assert found[0]["message"]["p"]["uid"] == 77
    assert found[0]["message"]["p"]["n"] == "无敌笑U"
    assert found[0]["frame"][5:] == body


def test_recover_bare_frame_repairs_freed_8byte_prefix_for_16_24_F_and_16_6_2():
    # 模拟 Air奥奇 Ruffle ByteArray 释放后前 8 字节被分配器空闲链表覆盖
    body_f = _sealed_amf3_body("16_24_F", with_bi=False)
    clobbered_f = b"\x00\x00\x00\x00\x00\x00\x00\x00" + body_f[8:]
    buf_f = b"\xaa" * 32 + clobbered_f + b"\xbb" * 32
    found_f = memlive.scan_buffer(buf_f, ("16_24_F",))
    assert len(found_f) == 1
    assert found_f[0]["command"] == "16_24_F"
    assert found_f[0]["message"]["p"]["n"] == "无敌笑U"
    assert found_f[0]["frame"][5:] == body_f

    body_q = _sealed_amf3_body("16_6_2", with_bi=True)
    clobbered_q = b"\x11\x22\x33\x44\x55\x66\x77\x88" + body_q[8:]
    buf_q = b"\xcc" * 24 + clobbered_q + b"\xdd" * 24
    found_q = memlive.scan_buffer(buf_q, ("16_6_2",))
    assert len(found_q) == 1
    assert found_q[0]["command"] == "16_6_2"
    assert found_q[0]["message"]["bi"] == 25
    assert found_q[0]["message"]["p"]["uid"] == 77
    assert found_q[0]["frame"][5:] == body_q


def test_recover_bare_frame_repairs_16_6_11_twelve_member_object():
    """实机 16_6_11：12 成员密封对象，前 3/4/8 字节被覆盖后都要能补回。"""
    body = _body_16_6_11()
    # 与 2026-11-26 实机取证的对象头一致：0a 81 43 01 03p 07isk 05rs 0bscore ...
    assert body.startswith(b"\x0a\x81\x43\x01\x03p\x07isk\x05rs\x0bscore")
    for clobber in (3, 4, 8):
        damaged = b"\x00" * clobber + body[clobber:]
        buf = b"\xaa" * 32 + damaged + b"\xbb" * 32
        found = memlive.scan_buffer(buf, ("16_6_11",))
        assert len(found) == 1, clobber
        message = found[0]["message"]
        assert message["_cmd"] == "16_6_11"
        assert message["bi"] == 25
        assert message["p"]["uid"] == 77
        assert message["p"]["cf"]["ps"] == "1504#1801#1813#0#0#0#0#0#0"
        assert [record["id"] for record in message["p"]["cl"]] == [1504, 1801]
        assert found[0]["frame"][5:] == body


def test_recover_bare_frame_repairs_16_6_10_five_member_object():
    """16_6_10 传说榜：{isk, s, _cmd, rl, ur}，_cmd 后面还有两个键，旧逻辑匹配不到。"""
    body = _sealed([
        ("isk", b"\x02"),
        ("s", _amf3_int(0)),
        ("_cmd", _sealed_str("16_6_10")),
        ("rl", b"\x09\x01\x01"),
        ("ur", _amf3_int(0)),
    ])
    assert body.startswith(b"\x0a\x53\x01\x07isk\x03s\x09")
    for clobber in (3, 8):
        damaged = b"\x00" * clobber + body[clobber:]
        buf = b"\xaa" * 32 + damaged + b"\xbb" * 32
        found = memlive.scan_buffer(buf, ("16_6_10",))
        assert len(found) == 1, clobber
        message = found[0]["message"]
        assert message["_cmd"] == "16_6_10"
        assert message["ur"] == 0 and message["rl"] == []


def test_recover_bare_frame_keeps_r_key_for_short_r_cmd_response():
    """{r, _cmd}（16_6_5/6/7）要补成 r，而不是被 {p, _cmd} 前缀错键成 p。"""
    body = _sealed([("r", _amf3_int(0)), ("_cmd", _sealed_str("16_6_5"))])
    assert body.startswith(b"\x0a\x23\x01\x03r\x09")
    damaged = b"\x00" * 6 + body[6:]
    buf = b"\xaa" * 32 + damaged + b"\xbb" * 32
    found = memlive.scan_buffer(buf, ("16_6_5",))
    assert len(found) == 1
    message = found[0]["message"]
    assert message["_cmd"] == "16_6_5"
    assert message["r"] == 0
    assert "p" not in message


def test_recover_bare_frame_generic_head_repair_for_unknown_shape():
    """非 16_6_11 的 12 成员对象没有精准前缀，走通用补头兜底（0x01 在 / 不在两种）。"""
    body = _body_16_6_11(cmd="16_9_99")
    for clobber in (3, 4):
        damaged = b"\x00" * clobber + body[clobber:]
        buf = b"\xaa" * 32 + damaged + b"\xbb" * 32
        found = memlive.scan_buffer(buf, ("16_9_99",))
        assert len(found) == 1, clobber
        message = found[0]["message"]
        assert message["_cmd"] == "16_9_99"
        assert message["p"]["cf"]["ps"].startswith("1504#")
        assert len(message["p"]["cl"]) == 2


def test_recover_bare_frame_generic_repair_does_not_false_positive():
    """只有 _cmd 键 + 命令串的垃圾块不能当帧（通用补头必须严格校验）。"""
    junk = b"\x00" * 32 + b"\x09_cmd" + b"\x06\x0f16_6_11" + b"\xff" * 32
    hit = junk.index(b"16_6_11")
    assert memlive.recover_bare_frame(junk, hit) is None
    assert memlive.scan_buffer(junk, ("16_6_11",)) == []


def test_scan_buffer_stats_counts_hits_and_undecoded():
    """`scan_buffer_stats` 只增加统计，`scan_buffer` 的返回值保持不变。

    2026-11-26 起：真实解码路径下，命中还必须像 AMF3 内联字符串（\\x06 + U29）。
    纯 ASCII 的 b"16_24_F"（ABC 常量池那种）只是 pattern_hits，不算未解出候选 ——
    实机 31 条这类命中全都在 2MB 窗口暴力回溯下解不出，确认不是帧。
    """
    junk = b"\x00" * 16 + b"16_24_F" + b"\x00" * 16
    frames, stats = memlive.scan_buffer_stats(junk, ("16_24_F",))
    assert frames == [] and stats["pattern_hits"] == 1 and stats["undecoded"] == 0
    assert stats["undecoded_offsets"] == []
    # 带上 \\x06<len> 内联字符串头的命中才是真候选（能进 undecoded）
    shaped = b"\x00" * 16 + b"\x06\x0f16_24_F" + b"\x00" * 16
    frames, stats = memlive.scan_buffer_stats(shaped, ("16_24_F",))
    assert frames == [] and stats["pattern_hits"] == 1 and stats["undecoded"] == 1
    assert stats["undecoded_offsets"] == [shaped.index(b"16_24_F")]
    assert memlive.scan_buffer(junk, ("16_24_F",)) == []
    good = frame({"_cmd": "16_6_2", "d": "x"})
    found, stats = memlive.scan_buffer_stats(good, ("16_6_2",))
    assert len(found) == 1 and stats["undecoded"] == 0

def test_chunk_regions_splits_large_heap_segments_with_overlap(backend):
    collector = make_collector(max_region_mb=16.0)
    chunks = collector._chunk_regions([(0x10000000, 35 * 1048576)])
    assert len(chunks) == 3
    assert chunks[0] == (0x10000000, 16 * 1048576)
    # 相邻切片有 64KB 重叠，跨边界帧不会断裂
    assert chunks[1][0] == chunks[0][0] + chunks[0][1] - memlive.DEFAULT_CHUNK_OVERLAP
    assert chunks[-1][0] + chunks[-1][1] == 0x10000000 + 35 * 1048576


def test_large_root_pid_discovers_new_region_after_warmup():
    # 模拟 5GB Air奥奇主进程：预热后新分配堆段写入 16_24_F，full=True 时立即捕获
    big_filler_base = 0x10000000
    new_region_base = 0x20000000
    body = _sealed_amf3_body("16_24_F", with_bi=False)
    clobbered = b"\x00" * 8 + body[8:]

    class _LargeRootBackend(FakeBackend):
        def __init__(self):
            FakeBackend.__init__(self, pid=ROOT_PID)
            self.extra_regions = []

        def iter_readable_regions(self, handle):
            yield big_filler_base, 1200 * 1048576
            for base, data in self.extra_regions:
                yield base, len(data)

        def read_region(self, handle, base, size):
            for rbase, data in self.extra_regions:
                if base == rbase:
                    return bytes(data[:size])
            return None

    fake = _LargeRootBackend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert ROOT_PID in collector.large_root_pids
        assert collector.warmup() == 0
        # 预热后新分配堆段出现被释放的 Ruffle 16_24_F
        fake.extra_regions.append((new_region_base, b"\x00" * 32 + clobbered + b"\x00" * 32))
        items = collector.scan_once(full=True)
        assert len(items) == 1
        assert items[0]["command"] == "16_24_F"
        assert items[0]["message"]["p"]["n"] == "无敌笑U"
        assert new_region_base in collector.hot_regions[ROOT_PID]
    finally:
        memlive.set_backend(previous)


class _Clock(object):
    """可推进的假时钟（`_run` 的全量节奏测试用）。"""

    def __init__(self, now=1000.0):
        self.now = float(now)

    def __call__(self):
        return self.now


def test_run_records_full_scan_time_after_scan_finishes(backend):
    """全量扫描比 full_scan_every 慢时，热点快拍不能被饿死（时间戳用扫完的时刻）。

    旧实现用扫描开始前的 now：一轮 full 耗时 1.5 秒、full_scan_every=2.0 时，
    第 4 轮就会再次判 full —— 5GB 实机上（单轮数秒）等于每轮都 full。
    """
    backend.write(0x1000, OLD_FRAME)
    collector = make_collector(poll=0.001, full_scan_every=2.0)
    clock = _Clock()
    calls = []

    def slow_scan(full=False):
        calls.append(bool(full))
        clock.now += 1.5                      # 一轮扫描 1.5 秒
        if len(calls) >= 5:
            collector._stop_event.set()
        return []

    collector.clock = clock
    collector.scan_once = slow_scan
    collector._run()
    assert calls == [True, False, False, True, False]


def test_warm_regions_are_learned_and_rescanned_on_fast_tick():
    """命中命令串但解不出帧的块要进温热区，并在 full=False 的快拍里被轮扫到。"""

    class _WarmBackend(FakeBackend):
        def __init__(self):
            FakeBackend.__init__(self, pid=ROOT_PID)
            self.extra = {}

        def iter_readable_regions(self, handle):
            yield 0x10000000, 1200 * 1048576     # 让根进程落到 large_root 分支
            for base in sorted(self.extra):
                yield base, len(self.extra[base])

        def read_region(self, handle, base, size):
            data = self.extra.get(base)
            if data is None:
                return None
            return bytes(data[:size])

    fake = _WarmBackend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector(patterns=("16_6_11",))
        assert ROOT_PID in collector.large_root_pids
        assert collector.warmup() == 0

        # 只有命令串、没有可解帧 → 进温热区（区域长度固定，模拟真实 VirtualQueryEx 的块大小）
        def _blob(payload, total=1024):
            return payload + b"\x00" * (total - len(payload))

        # 温热块的门控有两道：(1) 大根进程的 b"_cmd" 快速短路 —— 任何可恢复的 AMF3
        # 响应帧都带 _cmd 键，所以块里必须有它；(2) <len> 内联字符串候选存在但解不出。
        # 真实内存里被释放的 Ruffle ByteArray 恰好就是这个样子。
        fake.extra[0x20000000] = _blob(b"\x00" * 64 + b"\x09_cmd" + b"\x06\x0f" + b"16_6_11")
        assert collector.scan_once(full=True) == []
        assert 0x20000000 in collector.warm_regions[ROOT_PID]
        assert collector.stats["warm_regions"] == 1
        assert collector.stats["undecoded"] >= 1

        # 同一块换成可解帧：full=False 的快拍靠温热区轮扫就能抓到（不必等冷区轮转）
        body = _body_16_6_11()
        fake.extra[0x20000000] = _blob(b"\x00" * 72 + body[8:])
        items = collector.scan_once(full=False)
        assert len(items) == 1
        assert items[0]["command"] == "16_6_11"
        assert 0x20000000 in collector.hot_regions[ROOT_PID]
        assert 0x20000000 not in collector.warm_regions[ROOT_PID]
    finally:
        memlive.set_backend(previous)


def test_large_root_throttles_idle_child_full_scans():
    """大根进程存在时，从未命中的空转子进程不再每轮 full 全扫（每 5 轮巡检一个）。"""
    child_pid = ROOT_PID + 10
    reads = {"child": 0}

    class _ChildBackend(_MultiPidBackend):
        def read_region(self, handle, base, size):
            if handle[1] == child_pid:
                reads["child"] += 1
            return _MultiPidBackend.read_region(self, handle, base, size)

    fake = _ChildBackend(
        sizes={ROOT_PID: 1200 * 1048576, child_pid: 8 * 1048576},
        pid_regions={child_pid: {0x3000: b"\x00" * 64}},
        children=(child_pid,),
    )
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert ROOT_PID in collector.large_root_pids
        collector.warmup()
        baseline = reads["child"]                    # 预热扫过 1 次
        assert baseline >= 1
        for _ in range(4):
            collector.scan_once(full=True)
        assert reads["child"] == baseline            # 4 个 full 轮都不重扫空转子进程
        collector.scan_once(full=True)               # 第 5 个 full 轮巡检一次
        assert reads["child"] == baseline + 1
    finally:
        memlive.set_backend(previous)

# ———————————————————— 2026-11-26 架构级性能优化回归（实测取证驱动） ————————————————————

class _FakeMBI(object):
    """假的 MEMORY_BASIC_INFORMATION：按 _vq 顺序填字段，模拟 VirtualQueryEx 迭代。"""

    def __init__(self):
        self.BaseAddress = 0
        self.RegionSize = 0
        self.State = 0
        self.Protect = 0
        self.Type = 0


class _FakeKernel32(object):
    """假 kernel32：只实现 VirtualQueryEx，按 stub._vq 逐个区域回填。"""

    def __init__(self, stub):
        self.stub = stub

    def VirtualQueryEx(self, handle, address, info_ref, size):
        index = self.stub._vq_index
        if index >= len(self.stub._vq):
            return 0
        base, region_size, state, protect, region_type = self.stub._vq[index]
        self.stub._vq_index = index + 1
        info = info_ref._obj
        info.BaseAddress = base
        info.RegionSize = region_size
        info.State = state
        info.Protect = protect
        info.Type = region_type
        return size


class _FakeCtypes(object):
    """只提供 VirtualQueryEx 需要的 c_void_p / byref / sizeof。"""

    class c_void_p(object):
        def __init__(self, value):
            self.value = value

    @staticmethod
    def byref(obj):
        class _Ref(object):
            _obj = obj
        return _Ref()

    @staticmethod
    def sizeof(obj):
        return 4096


def _wire_frame(payload_body, flag=0x01, lead=b"\x00" * 16):
    """把 AMF3 消息体包成标准线头帧：4 字节大端长度 + flag + body。"""
    payload = bytes([flag]) + payload_body
    return lead + struct.pack(">I", len(payload)) + payload + b"\x00" * 16


def _hit(buffer, command=b"16_24_F"):
    """定位命令串在缓冲区里的偏移。"""
    return buffer.index(command)


def test_recover_frame_regex_scanner_covers_header_zero_and_flags():
    """正则定位帧头必须与旧的逐字节回溯 100% 等价：header==0、flag 0/1/2 全都要命中。"""
    body = frame({"_cmd": "16_24_F", "d": "payload"})[5:]      # 只要 AMF3 消息体
    for flag in (0, 1, 2):
        # header > 0：帧前面垫垃圾
        buffer = _wire_frame(body, flag=flag, lead=b"\xaa" * 32)
        assert memlive.recover_frame(buffer, _hit(buffer)) is not None, flag
        # header == 0：帧从缓冲区第 0 字节开始（旧循环里 start == 0 的分支）
        headless = _wire_frame(body, flag=flag, lead=b"")
        assert memlive.recover_frame(headless, _hit(headless)) is not None, flag


def test_recover_frame_needs_flag_in_0_1_2():
    """flag 不在 {0,1,2} 时不是合法帧（正则只找这三类）。"""
    body = frame({"_cmd": "16_24_F", "d": "payload"})[5:]
    buffer = _wire_frame(body, flag=0x03, lead=b"\x00" * 16)
    assert memlive.recover_frame(buffer, _hit(buffer)) is None


def test_recover_frame_regex_is_fast_on_big_noise_block():
    """16KB 干扰块里的单次恢复必须远低于旧的逐字节回溯（实机 26ms）。"""
    body = frame({"_cmd": "16_24_F", "d": "payload"})[5:]
    noise = b"\x00" * 16000
    buffer = noise + _wire_frame(body, lead=b"\x11" * 32)
    hit = _hit(buffer)
    started = time.time()
    for _ in range(50):
        assert memlive.recover_frame(buffer, hit) is not None
    elapsed = (time.time() - started) / 50
    assert elapsed < 0.005, elapsed                      # 单次 < 5ms（旧实现约 26ms）


def test_scan_buffer_single_pass_prefers_longest_command():
    """单趟前缀扫描要能区分 16_6_2 / 16_6_29，且跳过常量池里的纯 ASCII 命令串。"""
    long_frame = frame({"_cmd": "16_6_29", "p": {"r": 1}})
    short_frame = frame({"_cmd": "16_6_2", "p": {"r": 2}})
    constant = b"\x00" * 8 + b"16_6_29" + b"\x00" * 8      # 没有 \x06 头 → 静态常量
    buffer = constant + long_frame + b"\x00" * 16 + short_frame
    found = memlive.scan_buffer(buffer, ("16_6_2", "16_6_29"))
    commands = sorted(item["command"] for item in found)
    assert commands == ["16_6_2", "16_6_29"]
    # 只搜 16_6_2 时，16_6_29 的帧也要按「前缀命中」被认出来（历史行为，导出器依赖）
    only_short = memlive.scan_buffer(long_frame + b"\x00" * 16, ("16_6_2",))
    assert len(only_short) == 1 and only_short[0]["command"] == "16_6_29"


def test_scan_buffer_stats_ignores_plain_ascii_constants():
    """ABC 常量池里的纯 ASCII 命令串：只有 pattern_hits，不算 undecoded。"""
    blob = b"\x00" * 32 + b"16_24_F" * 3 + b"\x00" * 32
    frames, stats = memlive.scan_buffer_stats(blob, ("16_24_F",))
    assert frames == []
    assert stats["pattern_hits"] == 3
    assert stats["undecoded"] == 0 and stats["undecoded_offsets"] == []


_WARM_PROBE = b"\x09_cmd" + b"\x06\x0f" + b"16_6_11"


def _large_root_backend(extra=None, sizes=None):
    """一个「1200MB 根进程 + 若干小区域」的假后端，用来走大根进程分支。"""
    extra = dict(extra or {})

    class _Backend(FakeBackend):
        def __init__(self):
            FakeBackend.__init__(self, pid=ROOT_PID)
            self.extra = extra
            self.reads = {}

        def iter_readable_regions(self, handle):
            yield 0x10000000, 1200 * 1048576
            for base in sorted(self.extra):
                yield base, len(self.extra[base])

        def read_region(self, handle, base, size):
            self.reads[base] = self.reads.get(base, 0) + 1
            data = self.extra.get(base)
            return None if data is None else bytes(data[:size])

    return _Backend()


def test_chunk_regions_no_longer_drops_huge_regions():
    """600MB 区域必须被正常分块（旧实现整块丢弃 = 永久盲区）。"""
    collector = make_collector(max_region_mb=16.0)
    size = 600 * 1048576
    chunks = collector._chunk_regions([(0x10000000, size)])
    assert chunks, "600MB 区域不能为空"
    assert chunks[0][0] == 0x10000000
    assert all(chunk[1] <= 16 * 1048576 for chunk in chunks)
    assert chunks[-1][0] + chunks[-1][1] == 0x10000000 + size
    # 2.5GB 也一样（旧实现只要 size > MAX_SINGLE_REGION_BYTES 就整块跳过）
    huge = collector._chunk_regions([(0x20000000, 2500 * 1048576)])
    assert len(huge) > 100 and huge[-1][0] + huge[-1][1] == 0x20000000 + 2500 * 1048576


def test_region_filter_drops_image_and_mapped_writable_regions(monkeypatch):
    """iter_readable_regions 默认只给 MEM_PRIVATE + PAGE_READWRITE（实机真帧 47/47 落点）。"""
    stub = object.__new__(memlive._WindowsBackend)
    stub._MemoryBasicInformation = _FakeMBI
    regions = [
        (0x1000, 0x2000, 0x1000, 0x04, 0x20000),      # PRIVATE + RW → 要
        (0x3000, 0x1000, 0x1000, 0x04, 0x1000000),    # IMAGE + RW → 丢
        (0x4000, 0x1000, 0x1000, 0x80, 0x20000),      # PRIVATE + WRITECOPY → 丢
        (0x5000, 0x1000, 0x1000, 0x04, 0x40000),      # MAPPED + RW → 丢
        (0x6000, 0x1000, 0x1000, 0x04, 0x20000),      # PRIVATE + RW → 要
    ]
    stub._vq = list(regions)
    stub._vq_index = 0
    stub.kernel32 = _FakeKernel32(stub)
    stub.ctypes = _FakeCtypes()
    got = list(stub.iter_readable_regions(("h",)))
    assert got == [(0x1000, 0x2000), (0x6000, 0x1000)]
    # private_only=False 退回旧语义：IMAGE 的 RW / WRITECOPY 也进来（游标要重置）
    stub._vq_index = 0
    legacy = list(stub.iter_readable_regions(("h",), private_only=False))
    assert (0x3000, 0x1000) in legacy and (0x4000, 0x1000) in legacy


def test_scan_regions_forgets_dead_bases():
    """read_region 返回 None（区域释放/缩小）时，基址要从 hot / warm / cmd 里剔除。"""
    fake = _large_root_backend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector(patterns=("16_6_11",))
        collector.warmup()
        fake.extra[0x20000000] = b"\x00" * 64 + _WARM_PROBE
        collector.scan_once(full=True)
        assert 0x20000000 in collector.warm_regions[ROOT_PID]
        assert 0x20000000 in collector.cmd_regions[ROOT_PID]
        del fake.extra[0x20000000]                     # 区域被释放
        collector.scan_once(full=True)
        assert 0x20000000 not in collector.warm_regions[ROOT_PID]
        assert 0x20000000 not in collector.cmd_regions[ROOT_PID]
        assert 0x20000000 not in collector.hot_regions[ROOT_PID]
    finally:
        memlive.set_backend(previous)


def test_static_warm_block_is_blacklisted_after_three_identical_failures():
    """连续 3 次「0 帧 + 同样偏移解不出」→ 拉黑踢出 warm，undecoded 不再增长。"""
    fake = _large_root_backend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector(patterns=("16_6_11",))
        collector.warmup()
        fake.extra[0x20000000] = b"\x00" * 64 + _WARM_PROBE
        for _ in range(memlive.STATIC_WARM_FAIL_LIMIT):
            collector.scan_once(full=True)
            baseline = collector.stats["undecoded"]
        assert 0x20000000 not in collector.warm_regions[ROOT_PID]
        assert 0x20000000 in collector._static_warm_blacklist[ROOT_PID]
        # 之后无论再扫多少轮，undecoded 都不再随这块增长（(pid, 地址) 已去重）
        for _ in range(5):
            collector.scan_once(full=True)
        assert collector.stats["undecoded"] == baseline
    finally:
        memlive.set_backend(previous)


def test_static_warm_block_promotes_to_hot_when_frame_appears():
    """黑名单块里一旦出现可解帧，要自动解除并晋升 hot。"""
    fake = _large_root_backend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector(patterns=("16_6_11",))
        collector.warmup()
        fake.extra[0x20000000] = b"\x00" * 64 + _WARM_PROBE
        for _ in range(memlive.STATIC_WARM_FAIL_LIMIT + 1):
            collector.scan_once(full=True)
        assert 0x20000000 in collector._static_warm_blacklist[ROOT_PID]
        body = _body_16_6_11()
        fake.extra[0x20000000] = b"\x00" * 72 + body[8:]
        items = collector.scan_once(full=True)
        assert len(items) == 1 and items[0]["command"] == "16_6_11"
        assert 0x20000000 in collector.hot_regions[ROOT_PID]
        assert 0x20000000 not in collector._static_warm_blacklist[ROOT_PID]
    finally:
        memlive.set_backend(previous)


def test_cold_blocks_without_cmd_are_skipped_in_large_root_mode():
    """大根进程模式：没有 b"_cmd" 的冷区块直接跳过解码，含 _cmd 的才入池解帧。"""
    scanned = []
    fake = _large_root_backend()
    real_scan = memlive.scan_buffer_stats

    def counting_scan(buffer, patterns, **kwargs):
        scanned.append(len(buffer))
        return real_scan(buffer, patterns, **kwargs)

    previous = memlive.set_backend(fake)
    memlive.scan_buffer_stats = counting_scan
    try:
        collector = make_collector(patterns=("16_6_11",))
        collector.warmup()
        scanned[:] = []
        # 冷区块：即使带 \x06<len> 候选串，只要整块没有 b"_cmd" 就不可能含帧 → 短路
        fake.extra[0x30000000] = b"\x00" * 64 + b"\x06\x0f" + b"16_6_11" + b"\x00" * 64
        assert collector.scan_once(full=True) == []
        assert scanned == []                       # 连解码都没跑
        # 含 _cmd 的块照常入池并解出帧
        fake.extra[0x20000000] = b"\x00" * 64 + _body_16_6_11()[8:] + b"\x00" * 32
        items = collector.scan_once(full=True)
        assert scanned, "含 _cmd 的块必须走扫描"
        assert any(item["command"] == "16_6_11" for item in items)
    finally:
        memlive.scan_buffer_stats = real_scan
        memlive.set_backend(previous)


def test_small_process_scan_still_decodes_blocks_without_cmd(backend):
    """track_cmd=False（小进程 / FakeBackend）：不加 _cmd 短路，行为与旧版一致。"""
    body = frame({"_cmd": "16_6_2", "p": {"r": 1}})
    backend.write(0x1000, b"\x00" * 32)
    collector = make_collector()
    assert collector.warmup() == 0
    # 块里没有 b"_cmd" 也要照常解码（小进程路径不加短路）—— 这里放的是完整密封对象，
    # 只是它前面没有别的填充，验证的是「track_cmd=False 时短路分支不生效」。
    backend.write(0x2000, b"\x00" * 32 + body[5:] + b"\x00" * 32)
    items = collector.scan_once(full=True)
    assert [item["command"] for item in items] == ["16_6_2"]

class _ArrayMaker(object):
    """假 ctypes 的 (c_char * n)：只提供 from_buffer。"""

    def __init__(self, size):
        self.size = size

    def from_buffer(self, buf):
        return _FakeView(buf, self.size)


class _CharSpec(object):
    """假 ctypes 的 c_char：支持 c_char * n。"""

    def __mul__(self, size):
        return _ArrayMaker(size)


class _FakeView(object):
    """from_buffer 出来的视图：按字节写入底层 bytearray。"""

    def __init__(self, buf, size):
        self.buf = buf
        self.size = size

    def __setitem__(self, index, value):
        self.buf[index] = value[0] if isinstance(value, (bytes, bytearray)) else value


class _SizeRef(object):
    def __init__(self, value=0):
        self.value = value


class _FakeReadCtypes(object):
    """只提供 read_region 用到的 c_char / c_size_t / c_void_p / byref。"""

    c_char = _CharSpec()

    class c_void_p(object):
        def __init__(self, value):
            self.value = value

    @staticmethod
    def c_size_t(value):
        return _SizeRef(value)

    @staticmethod
    def byref(obj):
        class _Ref(object):
            _obj = obj
        return _Ref()


class _FakeReadKernel32(object):
    """假 ReadProcessMemory：按请求长度往视图里写内容，并记录每次请求的长度。"""

    def __init__(self, payload):
        self.payload = payload
        self.sizes = []

    def ReadProcessMemory(self, handle, base, view, size, read_ref):
        self.sizes.append(size)
        data = self.payload[:size]
        for index, byte in enumerate(data):
            view[index] = byte
        read_ref._obj.value = len(data)
        return True


def test_read_region_reuses_buffer_with_matching_view_length():
    """复用缓冲时，每次请求的视图长度必须等于本次 size（否则大块之后的小块会静默读失败）。"""
    import ctypes as _ct

    payload = bytes(range(256)) * 4096                      # 1MB 假内存
    stub = object.__new__(memlive._WindowsBackend)
    stub.ctypes = _FakeReadCtypes()
    stub.kernel32 = _FakeReadKernel32(payload)
    stub._read_local = threading.local()
    stub._read_local.buf = None
    stub._read_local.view = None
    stub._read_local.view_size = 0
    # 先读 1MB（撑大复用缓冲），再交替读小区域
    big = stub.read_region(("h",), 0, 1048576)
    assert big == payload
    assert stub._read_local.view_size == 1048576
    for size in (4096, 65536, 131072, 4096):
        chunk = stub.read_region(("h",), 0, size)
        assert len(chunk) == size, size
        assert chunk == payload[:size], size
        assert stub._read_local.view_size == size
    assert stub.kernel32.sizes == [1048576, 4096, 65536, 131072, 4096]


def test_read_region_works_from_worker_thread_with_fresh_thread_local():
    """后台采集线程首次调用 read_region 时，threading.local() 尚未初始化 buf/view，不能抛 AttributeError。"""
    payload = b"ABCD" * 2048
    stub = object.__new__(memlive._WindowsBackend)
    stub.ctypes = _FakeReadCtypes()
    stub.kernel32 = _FakeReadKernel32(payload)
    stub._read_local = threading.local()
    # 模拟 __init__ 只在主线程设置过属性，工作线程是全新的空白 threading.local
    stub._read_local.buf = None
    stub._read_local.view = None
    stub._read_local.view_size = 0

    result = {}

    def worker():
        try:
            result["first"] = stub.read_region(("h",), 0, 4096)
            result["second"] = stub.read_region(("h",), 0, 1024)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=5.0)
    assert "error" not in result, result.get("error")
    assert result["first"] == payload[:4096]
    assert result["second"] == payload[:1024]


# ———————————————————— 2026-12 Air奥奇传说 --child 多进程与窗口兜底回归 ————————————————————

def test_air_child_host_over_1024mb_is_admitted_to_large_root_and_captures_frames():
    """2026-12 新版 Air奥奇传说：父进程 8MB + 同镜像 --child 1350MB，子宿主必须纳入 large_root_pids。"""
    child_host = ROOT_PID + 1
    child_webview = ROOT_PID + 2
    huge_other = ROOT_PID + 3
    body = _sealed_amf3_body("16_24_F", with_bi=False)
    clobbered = b"\x00" * 8 + body[8:]

    class _AirChildBackend(_MultiPidBackend):
        def __init__(self):
            _MultiPidBackend.__init__(
                self,
                pid=ROOT_PID,
                sizes={
                    ROOT_PID: 8 * 1048576,
                    child_host: 1350 * 1048576,
                    child_webview: 64 * 1048576,
                    huge_other: 2500 * 1048576,
                },
                children=(child_host, child_webview, huge_other),
            )
            self.extra_child_regions = []
            self._names = {
                ROOT_PID: "Air奥奇传说.exe",
                child_host: "Air奥奇传说.exe",
                child_webview: "msedgewebview2.exe",
                huge_other: "unrelated_helper.exe",
            }

        def process_names(self):
            return dict(self._names)

        def iter_readable_regions(self, handle):
            pid = handle[1]
            if pid == child_host:
                yield 0x10000000, 1350 * 1048576
                for base, data in self.extra_child_regions:
                    yield base, len(data)
                return
            for item in _MultiPidBackend.iter_readable_regions(self, handle):
                yield item

        def read_region(self, handle, base, size):
            if handle[1] == child_host:
                for rbase, data in self.extra_child_regions:
                    if base == rbase:
                        return bytes(data[:size])
                return None
            return _MultiPidBackend.read_region(self, handle, base, size)

    fake = _AirChildBackend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert ROOT_PID in collector.pids
        assert child_host in collector.pids
        assert child_host in collector.hot_only_pids
        assert child_host in collector.large_root_pids
        assert child_webview in collector.pids
        assert huge_other not in collector.pids

        assert collector.warmup() == 0
        fake.extra_child_regions.append((0x20000000, b"\x00" * 32 + clobbered + b"\x00" * 32))
        items = collector.scan_once(full=True)
        assert len(items) == 1
        assert items[0]["pid"] == child_host
        assert items[0]["command"] == "16_24_F"
        assert items[0]["message"]["p"]["n"] == "无敌笑U"
    finally:
        memlive.set_backend(previous)


def test_air_late_spawned_large_child_host_is_discovered_on_full_scan():
    """先启动监听、随后才拉起 >1024MB 的同镜像 --child，full=True 增量发现后必须纳入扫描。"""
    child_host = ROOT_PID + 9

    class _LateChildBackend(_MultiPidBackend):
        def __init__(self):
            _MultiPidBackend.__init__(self, pid=ROOT_PID, sizes={ROOT_PID: 8 * 1048576})
            self._names = {ROOT_PID: "Air奥奇传说.exe"}

        def process_names(self):
            return dict(self._names)

    fake = _LateChildBackend()
    previous = memlive.set_backend(fake)
    try:
        collector = make_collector()
        assert collector.pids == [ROOT_PID]
        collector.warmup()

        fake.children.append(child_host)
        fake.sizes[child_host] = 1400 * 1048576
        fake._names[child_host] = "Air奥奇传说.exe"
        collector.scan_once(full=True)
        assert child_host in collector.pids
        assert child_host in collector.large_root_pids
    finally:
        memlive.set_backend(previous)


def test_select_window_matches_spaced_air_title_and_ignores_new_dialogs(monkeypatch):
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    windows = [
        (101, "Air奥奇传说 · 设置老板键", "Aoqi.BossKeyDialog", 960, 600),
        (102, "Air奥奇传说 · 刷关成功", "Aoqi.BattleCompletion", 960, 600),
        (103, "Air 奥奇传说", "Aoqi.Panel", 800, 500),
        (104, "Air 奥奇传说 · WebView2 对照版", "Aoqi.RustHost", 800, 500),
    ]
    picked = memlive._select_window_candidate(windows, "Air奥奇传说")
    assert picked is not None and picked[0] == 104


def test_find_window_falls_back_to_process_tree_root_when_no_visible_window(monkeypatch):
    monkeypatch.delenv("AOQI_WINDOW_TITLE", raising=False)
    stub = object.__new__(memlive._WindowsBackend)
    stub._enum_visible_windows = lambda: []
    stub._window_pid = lambda hwnd: None
    stub.list_processes = lambda: [
        (1000, 1, "explorer.exe"),
        (40616, 1000, "Air奥奇传说.exe"),
        (26544, 40616, "Air奥奇传说.exe"),
        (9240, 26544, "msedgewebview2.exe"),
    ]
    assert stub.find_window() == {"pid": 40616, "title": "Air奥奇传说", "class_name": ""}
    assert stub.find_window("Air奥奇传说") == {"pid": 40616, "title": "Air奥奇传说", "class_name": ""}
    assert stub.find_window("Air 奥奇传说") == {"pid": 40616, "title": "Air奥奇传说", "class_name": ""}
    assert stub.find_window("不存在的窗口") is None

