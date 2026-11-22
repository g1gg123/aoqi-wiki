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
