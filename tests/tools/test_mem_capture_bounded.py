# -*- coding: utf-8 -*-
"""tools/arena_rank/mem_capture.py 的单元测试（内存有界化与扫帧修复）。

全部用假的 Win32 导出与假解码器跑：不打开真实进程、不读真实内存、不需要管理员权限。
覆盖点：
- ``_all_regions`` 对 >512MB 区域必须产出多个 <=16MB 的分块且覆盖到尾巴（旧的 512MB
  截断分支会把整个超大堆段丢掉，是永久盲区）；
- ``scan_buffer`` 用**完整帧内容**去重：同长度不同内容的两个真帧都要抓到（旧的
  ``frame[:4]`` 会误判成重复）；
- 单趟前缀扫描与「逐 pattern find」的帧集合一致；
- ``addr_map`` / ``messages`` / ``warmup_frames`` 的上限生效。
"""
import os
import struct
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "arena_rank"))


def _mem_capture():
    """按测试需要惰性导入（模块级 `ctypes.WinDLL("kernel32")` 在非 Windows 上会失败）。"""
    from arena_rank import mem_capture

    return mem_capture


# ———————————————————————— 构造帧的辅助 ————————————————————————

COMMANDS = ("16_24_F", "16_24_L", "16_24_O", "16_6_2", "16_6_29", "16_6_11")


def _body(cmd, filler_byte=b"A", pad=8):
    """构造「含命令串 + 填充」的消息体：命令串必须在体里，回溯才能定位到命中位置。"""
    # 首字节必须是 0x0a/0x09/0x03（AMF3 对象/数组标记），否则 recover_frame 认不出是帧。
    return b"\x0a" + filler_byte + cmd.encode("ascii") + b"\x00" * pad


def _wire_frame(body, flag=1):
    """一帧：4 字节大端长度（含 flag）+ 1 字节标志 + 消息体。"""
    payload = bytes([flag]) + body
    return struct.pack(">I", len(payload)) + payload


def _decode_message(raw):
    """假解码器：从消息体里认出命令串就返回 {"_cmd": cmd}，认不出抛错（模拟不是帧）。"""
    # 最长优先：16_6_29 里含 16_6_2 子串，先认长的。
    for cmd in sorted(COMMANDS, key=len, reverse=True):
        if cmd.encode("ascii") in raw:
            return {"_cmd": cmd}
    raise ValueError("不是帧")


# ———————————————————————— _all_regions：>512MB 盲区 ————————————————————————

def _bare_collector(mem_capture, max_region_mb=16.0):
    """不跑 __init__（不碰真实进程）地造一个采集器，只补 _all_regions 需要的属性。"""
    collector = mem_capture.MemoryFrameCollector.__new__(mem_capture.MemoryFrameCollector)
    collector.max_region_mb = max_region_mb
    collector.stats = {"denied": 0}
    return collector


def test_all_regions_splits_huge_region_into_16mb_chunks_and_keeps_tail(monkeypatch):
    """>512MB 的区域必须被分块扫到（旧实现整块丢弃 = 永久盲区）。"""
    mem_capture = _mem_capture()
    huge = 1200 * 1048576          # 实机出现过 1226MB 的 PRIVATE/RW 堆段
    base = 0x10000000
    monkeypatch.setattr(mem_capture, "_open_process", lambda pid: pid)
    monkeypatch.setattr(mem_capture.kernel32, "CloseHandle", lambda _h: 1)
    monkeypatch.setattr(mem_capture, "iter_readable_regions",
                        lambda _h, _w=True: [(base, huge)])

    regions = _bare_collector(mem_capture)._all_regions(1234)

    assert regions, "1.2GB 区域不能为空（旧实现会整块丢弃）"
    assert all(size <= 16 * 1048576 for _base, size in regions)
    assert regions[0][0] == base
    # 首尾覆盖：最后一块必须顶到区域末尾，尾巴不能丢
    assert regions[-1][0] + regions[-1][1] == base + huge
    # 相邻分块之间应有重叠（64KB），跨边界的帧不会被切断
    for prev, nxt in zip(regions, regions[1:]):
        assert nxt[0] < prev[0] + prev[1]


def test_all_regions_keeps_small_region_as_is(monkeypatch):
    """小区域保持原样（不改变既有 (base, size) 语义），0 长度区域丢弃。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "_open_process", lambda pid: pid)
    monkeypatch.setattr(mem_capture.kernel32, "CloseHandle", lambda _h: 1)
    monkeypatch.setattr(mem_capture, "iter_readable_regions",
                        lambda _h, _w=True: [(0x2000, 0x1000), (0x4000, 0)])
    assert _bare_collector(mem_capture)._all_regions(1) == [(0x2000, 0x1000)]


def test_all_regions_falls_back_to_16mb_when_max_region_is_unset(monkeypatch):
    """max_region_mb <= 0 / 空时退回 16MB（语义保持不变）。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "_open_process", lambda pid: pid)
    monkeypatch.setattr(mem_capture.kernel32, "CloseHandle", lambda _h: 1)
    monkeypatch.setattr(mem_capture, "iter_readable_regions",
                        lambda _h, _w=True: [(0, 40 * 1048576)])
    for value in (0.0, None):
        regions = _bare_collector(mem_capture, max_region_mb=value)._all_regions(1)
        assert len(regions) == 3                     # 40MB 按 16MB 切成三块
        assert all(size <= 16 * 1048576 for _b, size in regions)
        assert regions[-1][0] + regions[-1][1] == 40 * 1048576


def test_scan_process_full_chunks_regions_before_reading(monkeypatch):
    """scan_process_full 也要先分块：否则 1.2GB 堆段会一次性申请读缓冲。"""
    mem_capture = _mem_capture()
    huge = 1200 * 1048576
    seen = []
    monkeypatch.setattr(mem_capture, "_open_process", lambda pid: pid)
    monkeypatch.setattr(mem_capture.kernel32, "CloseHandle", lambda _h: 1)
    monkeypatch.setattr(mem_capture, "iter_readable_regions",
                        lambda _h, _w=True: [(0x10000000, huge)])
    monkeypatch.setattr(mem_capture.MemoryFrameCollector, "_scan_regions",
                        lambda self, pid, regions: seen.extend(regions) or [])

    _bare_collector(mem_capture).scan_process_full(1)
    assert seen and all(size <= 16 * 1048576 for _base, size in seen)
    assert seen[-1][0] + seen[-1][1] == 0x10000000 + huge


# ———————————————————————— scan_buffer：完整帧内容去重 ————————————————————————

def test_scan_buffer_keeps_two_real_frames_with_same_length_but_different_body():
    """同长度不同内容的两个真帧都要抓到（旧的 frame[:4] 去重会误杀第二个）。"""
    mem_capture = _mem_capture()
    first = _wire_frame(_body("16_24_F", b"A"))
    second = _wire_frame(_body("16_24_F", b"B"))
    assert len(first) == len(second), "构造前提：两帧长度相同（帧头前 4 字节相同）"
    assert first[:4] == second[:4]
    buffer = b"pad" * 10 + first + b"pad" * 10 + second + b"pad" * 10

    found = mem_capture.scan_buffer(buffer, ("16_24_F",), decode_fn=_decode_message)
    assert len(found) == 2, "同长度但内容不同的真帧不能被当成重复"
    assert found[0]["digest"] != found[1]["digest"]
    assert found[0]["frame"] == first and found[1]["frame"] == second
    assert found[0]["offset"] < found[1]["offset"]


def test_scan_buffer_dedupes_identical_frame_content_once():
    """同一块里同一份完整内容只登记一次（按内容哈希，而不是按帧头长度）。"""
    mem_capture = _mem_capture()
    frame = _wire_frame(_body("16_24_F"))
    buffer = b"pad" * 10 + frame + b"pad" * 10 + frame + b"pad" * 10
    found = mem_capture.scan_buffer(buffer, ("16_24_F",), decode_fn=_decode_message)
    assert len(found) == 1
    assert found[0]["frame"] == frame


def test_scan_buffer_return_shape_is_unchanged():
    """返回形状必须仍是 [{command, offset, digest, frame, message}]（既有调用方依赖）。"""
    mem_capture = _mem_capture()
    head = b"pad" * 8
    frame = _wire_frame(_body("16_24_F"))
    found = mem_capture.scan_buffer(head + frame, ("16_24_F",), decode_fn=_decode_message)
    assert len(found) == 1
    assert set(found[0]) == {"command", "offset", "digest", "frame", "message"}
    # offset 是「命令串在 buffer 里的命中位置」（不是帧头），必须落在这一帧内部。
    assert len(head) < found[0]["offset"] < len(head) + len(frame)
    assert (head + frame)[found[0]["offset"]:found[0]["offset"] + 7] == b"16_24_F"
    assert found[0]["command"] == "16_24_F"
    assert found[0]["message"]["_cmd"] == "16_24_F"
    assert len(found[0]["digest"]) == 40


# ———————————————————————— 单趟扫描等价性 ————————————————————————

def _mixed_buffer():
    """命令混合、有「前缀套前缀」（16_6_2 ⊂ 16_6_29）、也有纯 ASCII 假命中。"""
    parts = [b"\x00" * 24]
    parts.append(_wire_frame(_body("16_24_F")))
    parts.append(b"\x00" * 8 + b"16_24_O" + b"\x00" * 8)   # 常量池，不是帧
    parts.append(_wire_frame(_body("16_6_2")))
    parts.append(_wire_frame(_body("16_6_29")))
    parts.append(b"\x00" * 16)
    parts.append(_wire_frame(_body("16_24_L")))
    parts.append(_wire_frame(_body("16_6_11")))
    parts.append(b"\x00" * 32)
    return b"".join(parts)


def test_single_pass_scan_matches_per_pattern_find():
    """单趟前缀扫描与「逐 pattern find」的帧集合一致（同样的帧、同样的 offset）。"""
    mem_capture = _mem_capture()
    buffer = _mixed_buffer()
    patterns = ("16_24_F", "16_24_L", "16_24_O", "16_6_2", "16_6_29", "16_6_11")

    new = mem_capture.scan_buffer(buffer, patterns, decode_fn=_decode_message)
    old = mem_capture.scan_buffer_legacy(buffer, patterns, decode_fn=_decode_message)
    key = lambda items: sorted((item["offset"], item["command"], item["digest"])
                               for item in items)
    assert key(new) == key(old)
    assert [item["command"] for item in new] == ["16_24_F", "16_6_2", "16_6_29",
                                                 "16_24_L", "16_6_11"]


def test_single_pass_scan_skips_ascii_only_hits():
    """只有命令串、没有合法帧头的命中不产出帧（与旧的逐 pattern 实现同口径）。"""
    mem_capture = _mem_capture()
    buffer = b"\x00" * 32 + b"16_24_F" + b"\x00" * 32
    assert mem_capture.scan_buffer(buffer, ("16_24_F",)) == []
    assert mem_capture.scan_buffer_legacy(buffer, ("16_24_F",)) == []


def test_single_pass_scan_handles_bytes_patterns():
    """字节串命令表也走同一条单趟路径。"""
    mem_capture = _mem_capture()
    frame = _wire_frame(_body("16_24_F"))
    found = mem_capture.scan_buffer(b"x" * 8 + frame, (b"16_24_F",),
                                    decode_fn=_decode_message)
    assert len(found) == 1 and found[0]["command"] == "16_24_F"


def test_single_pass_scan_respects_max_frames():
    """max_frames 仍然有效（不会被单趟扫描绕过）。"""
    mem_capture = _mem_capture()
    buffer = _mixed_buffer()
    found = mem_capture.scan_buffer(buffer, ("16_24_F", "16_6_2", "16_24_L"),
                                    decode_fn=_decode_message, max_frames=2)
    assert len(found) == 2


# ———————————————————————— 有界化 ————————————————————————

def _fake_scan_item(digest):
    return {"command": "16_24_F", "offset": 0, "digest": digest,
            "frame": b"", "message": {"_cmd": "16_24_F"}}


def _bare_collector_for_scan(mem_capture, monkeypatch, read_value):
    """造一个能跑 _scan_regions 的采集器（进程读写全部换成假实现）。"""
    monkeypatch.setattr(mem_capture, "_open_process", lambda pid: pid)
    monkeypatch.setattr(mem_capture.kernel32, "CloseHandle", lambda _h: 1)
    monkeypatch.setattr(mem_capture, "read_region", lambda _h, _b, _s: read_value)
    collector = _bare_collector(mem_capture)
    collector.hot_regions = {}
    collector.addr_map = mem_capture.OrderedDict()
    collector.messages = []
    collector.warmup_frames = []
    collector.pids = []
    collector.hot_only_pids = set()
    collector.log = None
    collector.stats = {"scans": 0, "hot_scans": 0, "full_scans": 0, "regions": 0,
                       "bytes": 0, "frames": 0, "denied": 0}
    return collector


def test_addr_map_is_bounded_lru(monkeypatch):
    """addr_map 上限生效：只留最近 MAX_ADDR_SEEN 条（超过就淘汰最久没见的）。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "MAX_ADDR_SEEN", 3, raising=False)
    monkeypatch.setattr(mem_capture, "scan_buffer",
                        lambda data: [_fake_scan_item(data.decode("ascii", "replace"))])
    collector = _bare_collector_for_scan(mem_capture, monkeypatch, b"placeholder")
    monkeypatch.setattr(mem_capture, "read_region",
                        lambda _h, base, _s: ("digest%d" % base).encode("ascii"))

    for base in (1, 2, 3, 4, 5):
        collector._scan_regions(7, [(base, 16)])
    assert len(collector.addr_map) == 3
    assert list(collector.addr_map) == ["7:3", "7:4", "7:5"]


def test_addr_map_hit_refreshes_lru_order(monkeypatch):
    """命中已有地址会 move_to_end：最久没见的才会被淘汰。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "MAX_ADDR_SEEN", 2, raising=False)
    monkeypatch.setattr(mem_capture, "scan_buffer",
                        lambda data: [_fake_scan_item(data.decode("ascii", "replace"))])
    collector = _bare_collector_for_scan(mem_capture, monkeypatch, b"placeholder")
    monkeypatch.setattr(mem_capture, "read_region",
                        lambda _h, base, _s: ("digest%d" % base).encode("ascii"))

    collector._scan_regions(7, [(1, 16)])
    collector._scan_regions(7, [(2, 16)])
    assert collector._scan_regions(7, [(1, 16)]) == []      # 命中：只刷新顺序
    collector._scan_regions(7, [(3, 16)])                   # 淘汰最久没见的 (7, 2)
    assert list(collector.addr_map) == ["7:1", "7:3"]


def test_addr_map_eviction_reports_same_content_again(monkeypatch):
    """淘汰语义：被淘汰的地址再次出现时，即使内容没变也算新帧（如实记录的代价）。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "MAX_ADDR_SEEN", 1, raising=False)
    monkeypatch.setattr(mem_capture, "scan_buffer",
                        lambda data: [_fake_scan_item("same")])
    collector = _bare_collector_for_scan(mem_capture, monkeypatch, b"payload")

    assert len(collector._scan_regions(7, [(1, 16)])) == 1
    assert collector._scan_regions(7, [(1, 16)]) == []       # 没被淘汰：只报一次
    collector._scan_regions(7, [(2, 16)])                    # 把 (7, 1) 挤出去
    again = collector._scan_regions(7, [(1, 16)])
    assert len(again) == 1, "淘汰后同一地址再次出现按新帧算（这是已知代价）"


def test_messages_are_bounded_fifo(monkeypatch):
    """messages 上限生效：只留最近 MAX_COLLECTED_MESSAGES 条，最新的一定在。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "MAX_COLLECTED_MESSAGES", 3, raising=False)
    collector = _bare_collector_for_scan(mem_capture, monkeypatch, b"")
    collector._lock = threading.Lock()
    for index in range(6):
        collector._remember({"index": index})
    assert len(collector.messages) == 3
    assert [message["index"] for _stamp, message in collector.messages] == [3, 4, 5]


def test_stop_returns_bounded_messages(monkeypatch):
    """stop() 的返回形状不变（仍是消息列表），只是长度有界。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "MAX_COLLECTED_MESSAGES", 2, raising=False)
    collector = _bare_collector_for_scan(mem_capture, monkeypatch, b"")
    collector._lock = threading.Lock()
    collector._stop_event = threading.Event()
    collector._thread = None
    for index in range(4):
        collector._remember({"index": index})
    messages = collector.stop()
    assert [message["index"] for message in messages] == [2, 3]


def test_warmup_frames_are_bounded_and_keep_latest(monkeypatch):
    """warmup_frames 有界且保留最近条目（warmup 返回值仍是总条数）。"""
    mem_capture = _mem_capture()
    monkeypatch.setattr(mem_capture, "MAX_WARM_MESSAGES", 2, raising=False)
    frames = [{"command": "16_24_F", "message": {"_cmd": "16_24_F", "n": index}}
              for index in range(5)]
    monkeypatch.setattr(mem_capture.MemoryFrameCollector, "scan_once",
                        lambda self, full=False: list(frames))
    monkeypatch.setattr(mem_capture.MemoryFrameCollector, "scan_process_full",
                        lambda self, pid: [])

    collector = _bare_collector_for_scan(mem_capture, monkeypatch, b"")
    collector.pids = [1]
    assert collector.warmup() == 5                 # 返回值仍是总条数
    assert len(collector.warmup_frames) == 2
    assert [item["message"]["n"] for item in collector.warmup_frames] == [3, 4]
