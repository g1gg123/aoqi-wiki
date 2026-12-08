# -*- coding: utf-8 -*-
"""免管理员的下行数据采集：只读扫描游戏进程内存，恢复下行明文帧。

为什么需要它：pktmon 抓包需要管理员权限；而游戏进程与当前用户是同一用户、同一完整性级别
（Medium），可以用 `OpenProcess(PROCESS_VM_READ)` 只读读取它的内存。游戏长连接的下行帧是
「4 字节大端长度 + 1 字节标志 + AMF3」明文，会在网络服务/浏览器进程的堆缓冲区里保留一段时间，
因此可以像抓包一样被动拿到同样的消息。

边界与原则（务必保持）：
- **只读**：只调用 ReadProcessMemory，不写内存、不注入、不 hook、不修改游戏；
- **被动**：不构造/伪造请求，数据全部来自游戏自己收到的服务器响应；
- 仅用于本机自己的账号；采集结果与其他抓包一样只落本地 `capture/`（含他人数据，不入库）。

实现要点：
- 只扫「可写内存区域（堆）」，并跳过超大进程（Flash 插件进程有数 GB 内存，不需要）；
- 预热时记录「命中帧的内存区域」作为热点区域，之后每轮先扫热点（毫秒级），
  再每隔几秒做一次全量可写区域扫描兜底（发现新区域/新进程）；
- 在内存块里搜命令字符串（`16_24_F` 等），再从命中位置向前回溯找帧头，
  用 AMF3 解码验证是合法帧，避免误匹配；
 - 按帧字节哈希去重，记录首次发现时间用于排序（排行榜分页消息的顺序）。

命令表：本模块只服务排行榜 / 守阵抓取
--------------------------------------
`FRIENDLY_COMMANDS`（8 条：竞技场 v3 的 16_24_A/L/O/F + 排位赛的 16_6_0/10/2/11）是
**扫榜工具自己的口径**；它与 `aoqi_client.memlive` 的两张表都**不同**：

  - `FRIENDLY_COMMANDS`（本模块）：排行榜 / 守阵抓取（mem_sweep / mem_auto），8 条；
  - `aoqi_client.memlive.WATCH_COMMANDS`：实时对手，12 条；
  - `aoqi_client.memlive.PVP_BENCHMARK_COMMANDS`：战报基准导出，18 条（再加战报回顾与我方阵型）。

**不要粗暴合并成一张大表**：内存扫描的代价与「搜几条命令」近似线性（每条 pattern 都要在
每个堆块里过一遍），多搜的命令如果与扫榜无关（战报回顾、我方阵型、匹配推送），只是白扫
几十 MB~GB 的堆内存，既拖慢每拍也提高假命中。要哪些命令就显式传哪些：
实时对手与战报基准请用 `aoqi_client.memlive` 的命令表，别在本模块里加。

`recover_frame` / `recover_bare_frame` 的复用关系
-----------------------------------------------
  - `recover_bare_frame` **直接复用** `aoqi_client.memlive.recover_bare_frame`（文件头 import），
    本模块没有第二份——它是「Air奥奇 Ruffle 释放后对象头被覆盖」的修复器，逻辑复杂且两处
    必须一致，保留两份迟早漂移。
  - `recover_frame` 本模块**自带一份**（线头帧回溯），与 `aoqi_client.memlive.recover_frame`
    同口径但**不是同一份代码**：memlive 那份用预编译正则 `_WIRE_HEAD_RE` 找候选帧头（实机
    单次恢复 26ms → <0.1ms），本模块这份仍是 `struct.unpack_from` 的逐字节回溯，语义等价。
    **权威版本是 `aoqi_client.memlive.recover_frame`**（性能与实机取证都更新）；这里没有直接
    删掉换 import，是因为既有测试（`tests/test_arena_rank.py`）用注入的假解码器直接调
    `mem_capture.recover_frame`，且扫榜工具是独立原型、不想带更多耦合。真要收敛的做法是
    「删掉本份 + 顶部 import memlive.recover_frame」，那属于单独一次清理，不在本次范围内。

用法（一般通过 mem_sweep.py 调用；也可单独监听验证）：
    python tools/arena_rank/mem_capture.py --seconds 30 --out capture/mem-frames.json
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import struct
import sys
import threading
import time
from collections import OrderedDict

try:
    from aoqi_client.amf3 import Amf3Error, decode as amf3_decode
    from aoqi_client.memlive import recover_bare_frame as _recover_bare_frame
except ImportError:  # 从 tools/arena_rank 目录直接运行时
    ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    sys.path.insert(0, ROOT)
    from aoqi_client.amf3 import Amf3Error, decode as amf3_decode
    from aoqi_client.memlive import recover_bare_frame as _recover_bare_frame

# 我们关心的下行命令（排行榜 / 守阵 / 主信息）。都是客户端 2026-10-10 版常量。
FRIENDLY_COMMANDS = (
    "16_24_A", "16_24_L", "16_24_O", "16_24_F",   # 竞技场 v3
    "16_6_0", "16_6_10", "16_6_2", "16_6_11",     # 排位赛
)
DEFAULT_PATTERNS = tuple(command.encode("ascii") for command in FRIENDLY_COMMANDS)

MAX_BODY = 2 * 1024 * 1024

# (pid, 地址) -> 帧内容哈希 的去重表上限（有界 LRU）：长时间挂机时地址表会无限增长。
# 淘汰语义与代价同 aoqi_client.memlive.MAX_ADDR_SEEN：命中 move_to_end、超限
# popitem(last=False)；被淘汰的地址再次出现时**即使内容没变也算新帧**（去重记忆丢了，
# 宁可重复报也不漏报）。
MAX_ADDR_SEEN = 200000
# messages FIFO 上限：长时间挂机只保留最近 MAX_COLLECTED_MESSAGES 条。
MAX_COLLECTED_MESSAGES = 20000
# warmup() 期间扫到的旧消息有界保留条数（只留最近的），供上层做「启动瞬间保留最新守阵快照」。
MAX_WARM_MESSAGES = 400

# Win32 常量
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
WRITABLE_PROTECTS = (0x04, 0x08, 0x40, 0x80)  # RW / WRITECOPY / EXECUTE_RW / EXECUTE_WRITECOPY

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("PartitionId", wt.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.VirtualQueryEx.restype = ctypes.c_size_t
kernel32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p,
                                    ctypes.POINTER(_MemoryBasicInformation), ctypes.c_size_t]
kernel32.ReadProcessMemory.restype = wt.BOOL
kernel32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]


def _decode_message(body):
    message, _rest = amf3_decode(body)
    return message


def recover_frame(buffer, hit_index, window=16000, decode_fn=None, max_body=MAX_BODY):
    """从内存片段里命中命令字符串的位置，向前回溯找到完整下行帧；返回帧字节或 None。

    `buffer` 是 bytes，`hit_index` 是命令字符串在 buffer 内的偏移。
    `decode_fn` 可注入（测试用），默认用 AMF3 解码验证。
    """
    if hit_index >= len(buffer):
        return None
    decoder = decode_fn or _decode_message
    start = max(0, hit_index - int(window))
    for header in range(hit_index - 5, start - 1, -1):
        length = struct.unpack_from(">I", buffer, header)[0]
        if not 17 <= length <= max_body:
            continue
        body_start = header + 5
        body_end = header + 4 + length
        if body_end <= hit_index or body_end > len(buffer):
            continue
        if header >= 1 and buffer[header + 4] not in (0, 1, 2):
            continue
        body = buffer[body_start:body_end]
        if body[:1] not in (b"\x0a", b"\x09", b"\x03"):
            continue
        try:
            message = decoder(body)
        except (Amf3Error, Exception):  # noqa: BLE001 - 任意解码失败都只是「不是帧」
            continue
        if isinstance(message, dict) and message.get("_cmd"):
            return bytes(buffer[header:body_end])
    return None


def _pattern_bytes(patterns):
    """把命令名（str 或 bytes）统一成字节串列表（口径与 aoqi_client.memlive 一致）。"""
    result = []
    for pattern in patterns or ():
        if isinstance(pattern, bytes):
            result.append(pattern)
        else:
            result.append(str(pattern).encode("ascii"))
    return result


def scan_buffer_legacy(buffer, patterns=DEFAULT_PATTERNS, decode_fn=None, max_frames=400):
    """旧实现（逐 pattern 各扫一遍整块）：**只作为单趟前缀扫描的语义参照**。

    保留它的原因：单趟前缀扫描要和「逐 pattern find」逐项等价（同样的帧、同样的 offset），
    测试直接拿两者对比；线上路径一律走 `scan_buffer`（单趟）。

    与 `scan_buffer` 的两处**刻意的**差异（都在本次修复里改掉，所以对照测试要绕开）：
    1. 这里已换成完整帧内容哈希去重（旧代码是 `frame[:4]`，同长度不同内容会误判重复）；
    2. 这里不做「同一 offset 只登记一次」，所以同一个位置被多条命令命中时可能重复解帧
       —— 只在 `max_frames` 恰好卡在中间时才会体现出差异，正常用法结果一致。
    """
    decoder = decode_fn or _decode_message
    found = []
    seen_digests = set()
    for pattern in _pattern_bytes(patterns):
        position = 0
        while len(found) < max_frames:
            index = buffer.find(pattern, position)
            if index < 0:
                break
            position = index + 1
            frame = recover_frame(buffer, index, decode_fn=decode_fn)
            if frame is None and decode_fn is None:
                frame = _recover_bare_frame(buffer, index)
            if frame is None:
                continue
            digest = hashlib.sha1(frame).hexdigest()
            if digest in seen_digests:
                continue
            seen_digests.add(digest)
            try:
                message = decoder(frame[5:])
            except Exception:  # noqa: BLE001
                continue
            found.append({
                "command": str(message.get("_cmd")),
                "offset": index,
                "digest": digest,
                "frame": frame,
                "message": message,
            })
    return found


def _locate_pattern_at(buffer, index, prefix, by_len, lengths):
    """在公共前缀命中位置 index 上认 8 条命令里最长的那条；认不出返回 None。"""
    size = len(buffer)
    tail = index + len(prefix)
    for length in lengths:
        end = index + length
        if end > size:
            continue
        for pattern in by_len[length]:
            if buffer[tail:end] == pattern[len(prefix):]:
                return pattern
    return None


def scan_buffer(buffer, patterns=DEFAULT_PATTERNS, decode_fn=None, max_frames=400):
    """扫描一个内存片段，返回发现的帧列表 [{command, offset, digest, frame, message}]。

    2026-12 起是**单趟前缀扫描**：8 条命令共用的前缀（`16_`）只 find 一趟，命中后用纯字节
    比较认「最长匹配」的命令名，而不是 `for pattern in patterns: buffer.find(...)` 各扫一遍
    整块（那是 O(命令数 × 块数)）。语义与旧实现逐项等价（同样的帧、同样的 offset、同样的
    顺序），`tests/tools/test_mem_capture_bounded.py` 用 `scan_buffer_legacy` 做对照断言。

    **去重口径**：同一个内存块里，同一份**完整帧内容**（sha1 相同）只登记一次——按 offset
    去重。旧实现用 `frame[:4]`（帧头长度字段）当键，同长度不同内容的两个真帧会被误判重复，
    这是真 bug，已改掉。注意本函数**不做跨块去重**：同一个响应重复到达时会写到新地址，
    那是新帧，由调用方按「帧所在地址」判断（见 `MemoryFrameCollector`）。

    `decode_fn` 可注入（测试用假解码器）；注入时同样走单趟扫描，只是不走额外的前缀预检。

    为什么**没有**直接复用 `aoqi_client.memlive.scan_buffer_stats`：那条快路径只在
    `decode_fn is None`（真实 AMF3 解码）时启用，它额外要求命中处必须是「AMF3 内联字符串」
    （`\\x06 + U29`），因为实机 7500+ 次命中里绝大多数是 ABC 常量池里的纯键盘串；而本模块
    的既有测试靠注入假解码器跑，且命令表、去重口径、返回形状都与 memlive 不同。所以这里
    自己实现同口径的单趟前缀扫描（同样按前 2 字符 / 公共前缀分趟），**语义与旧的逐 pattern
    find 等价**，由 `scan_buffer_legacy` 做对照。
    """
    pattern_list = [bytes(item) for item in _pattern_bytes(patterns) if item]
    if not pattern_list:
        return []
    decoder = decode_fn or _decode_message
    by_len = {}
    for pattern in pattern_list:
        by_len.setdefault(len(pattern), []).append(pattern)
    # 最长优先：16_6_10 / 16_6_11 先于 16_6_1、16_6_25 / 16_6_29 先于 16_6_2。
    lengths = sorted(by_len, reverse=True)
    prefix = os.path.commonprefix(pattern_list)
    size = len(buffer)
    found = []
    seen_offsets = set()      # 已登记过的 offset（同一位置只解一次）
    seen_digests = {}         # 完整帧内容哈希 -> offset（同内容只登记一次，位置取首次命中）
    position = 0
    while len(found) < max_frames:
        index = buffer.find(prefix, position)
        if index < 0:
            break
        position = index + 1
        if index + min(lengths) > size:
            continue
        matched = _locate_pattern_at(buffer, index, prefix, by_len, lengths)
        if matched is None:
            continue
        if index in seen_offsets:
            continue
        frame = recover_frame(buffer, index, decode_fn=decode_fn)
        if frame is None and decode_fn is None:
            frame = _recover_bare_frame(buffer, index)
        if frame is None:
            continue
        digest = hashlib.sha1(frame).hexdigest()
        if digest in seen_digests:
            continue
        seen_digests[digest] = index
        seen_offsets.add(index)
        try:
            message = decoder(frame[5:])
        except Exception:  # noqa: BLE001
            continue
        found.append({
            "command": str(message.get("_cmd")),
            "offset": index,
            "digest": digest,
            "frame": frame,
            "message": message,
        })
    return found


_KNOWN_LARGE_HOST_EXES = frozenset({"air奥奇传说.exe", "airaoqi.exe"})


def _list_processes():
    """返回系统进程列表 [(pid, ppid, exe_name), ...]（Unicode ToolHelp 快照）。"""
    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel32.Process32FirstW.restype = wt.BOOL
    kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wt.BOOL
    kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
        return []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    items = []
    try:
        if kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                items.append((int(entry.th32ProcessID),
                              int(entry.th32ParentProcessID),
                              str(entry.szExeFile or "")))
                if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snapshot)
    return items


def list_process_names():
    """返回 {pid: exe_name} 映射。"""
    return dict((pid, exe_name) for pid, _ppid, exe_name in _list_processes())


def list_descendant_pids(root_pid):
    """返回 root_pid 及其全部子孙进程 PID（用 ToolHelp 快照，不需要管理员）。"""
    children = {}
    for pid, ppid, _exe in _list_processes():
        children.setdefault(ppid, []).append(pid)
    result = [int(root_pid)]
    frontier = [int(root_pid)]
    while frontier:
        current = frontier.pop()
        for child in children.get(current, []):
            if child not in result:
                result.append(child)
                frontier.append(child)
    return result


def iter_readable_regions(handle, writable_only=True):
    """产出 (基址, 大小)。"""
    address = 0
    info = _MemoryBasicInformation()
    while kernel32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(info),
                                  ctypes.sizeof(info)):
        size = info.RegionSize or 0
        if info.State == MEM_COMMIT and size and not (info.Protect & (PAGE_NOACCESS | PAGE_GUARD)):
            if not writable_only or (info.Protect & 0xFF) in WRITABLE_PROTECTS:
                yield int(info.BaseAddress or 0), int(size)
        address += size
        if address > 0x7FFFFFFFFFFF:
            break


def read_region(handle, base, size):
    buffer = ctypes.create_string_buffer(size)
    read = ctypes.c_size_t(0)
    if not kernel32.ReadProcessMemory(handle, ctypes.c_void_p(base), buffer, size,
                                      ctypes.byref(read)):
        return None
    return buffer.raw[:read.value]


def _open_process(pid):
    return kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, int(pid))


class MemoryFrameCollector(object):
    """后台线程轮询游戏进程内存，收集「新出现」的下行帧。"""

    def __init__(self, root_pid, poll=0.4, log=print, full_scan_every=2.0,
                 max_pid_writable_mb=1024, exclude_pids=(), include_pids=(),
                 hot_only_large_mb=1e9, max_region_mb=16.0):
        self.root_pid = int(root_pid)
        self.all_pids = list_descendant_pids(self.root_pid)
        self.poll = float(poll)
        self.log = log
        self.full_scan_every = float(full_scan_every)
        self.max_pid_writable_mb = float(max_pid_writable_mb)
        # 超大进程（Flash 插件，数 GB）只在预热时全扫一次学热点区域，之后只扫热点
        self.hot_only_large_mb = float(hot_only_large_mb)
        self.max_region_mb = float(max_region_mb)
        self.include_pids = set(int(pid) for pid in include_pids)
        self.exclude_pids = set(int(pid) for pid in exclude_pids)
        self.pids = []
        self.hot_only_pids = set()
        self.pid_bytes = {}
        self._pid_names = {}
        # (pid, 地址) -> 帧内容哈希：判断该地址是否被新响应覆盖。
        # **有界 LRU**（OrderedDict，上限 MAX_ADDR_SEEN）：长时间挂机时地址表会无限增长，
        # 这里命中 move_to_end、超限 popitem(last=False)。语义与代价见 MAX_ADDR_SEEN。
        self.addr_map = OrderedDict()
        # [(发现时间, 消息)]：**有界 FIFO**，只保留最近 MAX_COLLECTED_MESSAGES 条；
        # stop() 的返回形状不变（仍是按发现时间排的消息列表）。
        self.messages = []
        self.hot_regions = {}       # pid -> {base: size}
        # 预热期间扫到的旧消息**有界保留**（只留最近 MAX_WARM_MESSAGES 条），供上层做
        # 「启动瞬间保留最新守阵快照」；warmup() 的返回值仍是旧帧总条数。
        self.warmup_frames = []
        self.stats = {"scans": 0, "hot_scans": 0, "full_scans": 0, "regions": 0,
                      "bytes": 0, "frames": 0, "denied": 0}
        self._stop_event = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._last_full_scan = 0.0
        self._resolve_pids()

    def _measure_pid(self, pid):
        handle = _open_process(pid)
        if not handle:
            return None
        total = 0
        try:
            for _base, size in iter_readable_regions(handle, True):
                total += size
        finally:
            kernel32.CloseHandle(handle)
        return total

    def _is_game_host_pid(self, pid):
        pid = int(pid)
        if pid == self.root_pid:
            return True
        pid_name = (self._pid_names.get(pid) or "").strip().lower()
        if not pid_name:
            return False
        if pid_name in _KNOWN_LARGE_HOST_EXES:
            return True
        root_name = (self._pid_names.get(self.root_pid) or "").strip().lower()
        return bool(root_name and pid_name == root_name)

    def _register_pid(self, pid):
        pid = int(pid)
        if pid in self.exclude_pids:
            return False
        size = self._measure_pid(pid)
        if size is None:
            return False
        self.pid_bytes[pid] = size
        if pid in self.include_pids or size <= self.max_pid_writable_mb * 1048576:
            if pid not in self.pids:
                self.pids.append(pid)
                return True
        elif size >= self.hot_only_large_mb * 1048576:
            if pid not in self.pids:
                self.pids.append(pid)
                self.hot_only_pids.add(pid)
                return True
        elif self._is_game_host_pid(pid) and self.max_pid_writable_mb > 0:
            # Air奥奇传说（Aoqi.RustHost + Ruffle，含 2026-12 新版 --child 子进程）超过阈值时保底按热点纳入
            if pid not in self.pids:
                self.pids.append(pid)
                self.hot_only_pids.add(pid)
                return True
        return False

    def _resolve_pids(self):
        self.pids = []
        self.hot_only_pids = set()
        self.pid_bytes = {}
        self._pid_names = list_process_names()
        for pid in self.all_pids:
            self._register_pid(pid)
        if self.log:
            detail = ", ".join("%d:%.0fMB" % (pid, self.pid_bytes[pid] / 1048576.0)
                               for pid in self.all_pids if pid in self.pid_bytes)
            self.log("    内存采集进程：%s（全部可读进程：%s；超过 %.0fMB 的非宿主子进程跳过）"
                     % (self.pids, detail, self.max_pid_writable_mb))

    def _refresh_pids(self):
        added = []
        descendants = list_descendant_pids(self.root_pid)
        if any(int(pid) not in self.pid_bytes for pid in descendants):
            self._pid_names = list_process_names()
        for pid in descendants:
            pid = int(pid)
            if pid not in self.all_pids:
                self.all_pids.append(pid)
            if pid in self.pid_bytes:
                continue
            if self._register_pid(pid):
                added.append(pid)
        if added and self.log:
            detail = ", ".join("%d:%.0fMB" % (pid, self.pid_bytes[pid] / 1048576.0)
                               for pid in added if pid in self.pid_bytes)
            self.log("    内存采集新增子进程：%s（%s）" % (added, detail))

    def _scan_regions(self, pid, regions):
        """扫描指定区域列表，返回新帧（按「进程+地址」去重：同一响应重复到达会写到新地址）。"""
        handle = _open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        found = []
        hot = self.hot_regions.setdefault(pid, {})
        try:
            for base, size in regions:
                data = read_region(handle, base, size)
                if not data:
                    continue
                self.stats["regions"] += 1
                self.stats["bytes"] += len(data)
                for item in scan_buffer(data):
                    address = base + item.get("offset", 0)
                    key = "%d:%d" % (pid, address)
                    digest = item["digest"]
                    # 只有「地址没见过」或「同一地址内容变了」才算新响应：
                    # 环形缓冲区会复用地址，旧内容会一直留在内存里。
                    # 只有「地址没见过」或「同一地址内容变了」才算新响应：
                    # 环形缓冲区会复用地址，旧内容会一直留在内存里。
                    # 有界 LRU（O(1)）：命中 move_to_end，超限淘汰最久没见的。
                    if self.addr_map.get(key) == digest:
                        self.addr_map.move_to_end(key)
                        continue
                    self.addr_map[key] = digest
                    self.addr_map.move_to_end(key)
                    while len(self.addr_map) > MAX_ADDR_SEEN:
                        self.addr_map.popitem(last=False)
                    item["pid"] = pid
                    item["address"] = address
                    found.append(item)
                    hot[base] = size
        finally:
            kernel32.CloseHandle(handle)
        return found

    def _chunk_regions(self, regions, chunk_bytes=None, overlap=65536):
        """把区域拆成不超过 chunk_bytes 的重叠切片（与 aoqi_client.memlive 同口径）。

        **任何大小的区域一律分块**：旧实现在 `_all_regions` 里写 `elif size <= 512 * 1048576`，
        超过 512MB 的堆段被整个丢掉——Air奥奇真实存在 1.2GB 的 PRIVATE/RW 堆段，那是**永久
        盲区**（aoqi_client.memlive 在 2026-11-26 已按实机取证修掉，这里同步口径）。
        """
        if chunk_bytes is None:
            chunk_bytes = int(self.max_region_mb * 1048576) if self.max_region_mb else (16 * 1048576)
        if chunk_bytes <= 0:
            chunk_bytes = 16 * 1048576
        step = max(int(overlap) + 1, chunk_bytes - int(overlap))
        out = []
        for base, size in regions:
            size = int(size)
            if size <= 0:
                continue
            if size <= chunk_bytes:
                out.append((base, size))
                continue
            offset = 0
            while offset < size:
                length = min(chunk_bytes, size - offset)
                out.append((base + offset, length))
                if offset + length >= size:
                    break
                offset += step
        return out

    def _all_regions(self, pid):
        """列出进程的全部扫描块：**任何区域一律按 16MB 重叠分块**，不因超大整块丢弃。

        `max_region_mb` 语义保留（默认 16MB；<=0 或空时退回 16MB）。
        """
        handle = _open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        try:
            raw = list(iter_readable_regions(handle, True))
        finally:
            kernel32.CloseHandle(handle)
        return self._chunk_regions(raw)

    def scan_process_full(self, pid):
        """完整扫一个进程的全部可写区域（用于 Flash 插件进程这种超大进程的兜底扫描）。

        与 `_all_regions` 同口径：**先按 16MB 重叠分块再读**——旧实现直接把原始区域列表交给
        `_scan_regions`，遇到 1.2GB 堆段会一次 `create_string_buffer(1.2GB)`，OOM 风险。
        """
        handle = _open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        try:
            raw = list(iter_readable_regions(handle, True))
        finally:
            kernel32.CloseHandle(handle)
        return self._scan_regions(pid, self._chunk_regions(raw))

    def scan_once(self, full=False):
        """扫一轮，返回新帧。

        - full=False：小进程扫热点区域、超大进程扫热点区域（最快）；
        - full=True：增量发现新子进程，小进程全量扫可写区域；超大进程若已学到热点仍只扫热点，
          若尚无热点则回退扫一次 `_all_regions` 学习热点。
        """
        if full:
            self._refresh_pids()
        new_items = []
        for pid in self.pids:
            hot = self.hot_regions.get(pid)
            if pid in self.hot_only_pids:
                if hot:
                    regions = sorted(hot.items())
                    self.stats["hot_scans"] += 1
                elif full:
                    regions = self._all_regions(pid)
                    self.stats["full_scans"] += 1
                else:
                    continue
            elif full or not hot:
                regions = self._all_regions(pid)
                if full:
                    self.stats["full_scans"] += 1
            else:
                regions = sorted(hot.items())
                self.stats["hot_scans"] += 1
            new_items.extend(self._scan_regions(pid, regions))
        self.stats["scans"] += 1
        self.stats["frames"] += len(new_items)
        return new_items

    def warmup(self):
        """先把当前内存里已有的旧帧记入 seen，并学习「热点区域」（含 Flash 插件进程）。

        预热扫到的旧帧会**有界保留**到 ``self.warmup_frames``（普通 list，最多
        ``MAX_WARM_MESSAGES`` 条、只留最近的），供上层「启动瞬间保留最新守阵快照」；
        返回值仍是旧帧**总条数**（int），签名与返回类型不变。
        """
        self.stats["full_scans"] += sum(1 for pid in self.pids if pid in self.hot_only_pids)
        old = self.scan_once(full=True)
        # 预热时超大进程完整全扫一次：既学热点区域，也把「旧帧地址」全部登记，
        # 避免之后兜底全扫把上一轮/更早的旧帧误当成新响应。
        for pid in self.hot_only_pids:
            old.extend(self.scan_process_full(pid))
        self.warmup_frames = old[-MAX_WARM_MESSAGES:] if MAX_WARM_MESSAGES > 0 else []
        self._last_full_scan = time.time()
        if old and self.log:
            commands = {}
            for item in old:
                commands[item["command"]] = commands.get(item["command"], 0) + 1
            self.log("    内存预热：已存在的旧帧 %d 条（%s），不计入本次" % (len(old), commands))
        return len(old)

    def _run(self):
        while not self._stop_event.is_set():
            try:
                now = time.time()
                full = now - self._last_full_scan >= self.full_scan_every
                for item in self.scan_once(full=full):
                    self._remember(item["message"])
                if full:
                    self._last_full_scan = now
            except Exception as exc:  # noqa: BLE001 - 采集线程不能被单次异常打断
                if self.log:
                    self.log("    内存扫描异常（继续）：%s" % exc)
            self._stop_event.wait(self.poll)

    def _remember(self, message):
        """登记一条消息到有界 FIFO（超出 MAX_COLLECTED_MESSAGES 就从头部裁掉最旧的）。"""
        with self._lock:
            self.messages.append((time.time(), message))
            overflow = len(self.messages) - MAX_COLLECTED_MESSAGES
            if overflow > 0:
                del self.messages[:overflow]

    def start(self):
        self._thread = threading.Thread(target=self._run, name="mem-frame-collector", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=5.0):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout)
        with self._lock:
            return [message for _ts, message in self.messages]


def find_window_pid(window_title_part=None):
    """按窗口标题找游戏窗口所属进程 PID（自动识别 My奥奇传说Pro / Air奥奇传说）。"""
    try:
        from tools.arena_rank import win32
    except ImportError:
        try:
            from arena_rank import win32
        except ImportError:
            import win32  # type: ignore

    try:
        hwnd = win32.find_window(window_title_part)
    except win32.Win32Error:
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value) or None


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="只读扫描游戏进程内存，收集下行帧（免管理员）")
    parser.add_argument("--seconds", type=float, default=30.0, help="监听时长")
    parser.add_argument("--poll", type=float, default=0.4, help="轮询间隔（秒）")
    parser.add_argument("--pid", type=int, default=None, help="根进程 PID（默认按窗口标题找）")
    parser.add_argument("--title", default=None, help="窗口标题子串（缺省自动识别 My/Air 奥奇）")
    parser.add_argument("--out", default=None, help="把收集到的消息写成 JSON")
    args = parser.parse_args(argv)
    pid = args.pid or find_window_pid(args.title)
    if not pid:
        print("找不到游戏窗口/进程 PID（可用 --pid 指定）")
        return 2
    print("游戏根进程 PID：%d" % pid)
    collector = MemoryFrameCollector(pid, poll=args.poll)
    collector.warmup()
    collector.start()
    try:
        print("开始监听 %.1f 秒（此时在游戏里操作，新出现的下行帧会被收集）……" % args.seconds)
        end = time.time() + args.seconds
        while time.time() < end:
            time.sleep(1.0)
            print("  已收集 %d 条，扫描 %d 轮" % (len(collector.messages), collector.stats["scans"]))
    finally:
        messages = collector.stop()
    print("统计：%s" % collector.stats)
    print("共收集 %d 条消息" % len(messages))
    if messages:
        commands = {}
        for message in messages:
            command = message.get("_cmd")
            commands[command] = commands.get(command, 0) + 1
        print("命令分布：%s" % commands)
    if args.out and messages:
        with open(args.out, "w", encoding="utf-8") as stream:
            json.dump(messages, stream, ensure_ascii=False, indent=1, default=str)
        print("写出 %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
