# -*- coding: utf-8 -*-
"""只读内存帧采集：从游戏进程内存里捞「新出现」的下行明文帧。

与 ``tools/arena_rank/mem_capture.py`` 同源（那边保持独立不动，扫榜工具继续用自己的实现）。
这里是为 ``aoqi_client`` / ``aoqi_sim`` 服务层准备的共享低层模块：实时对手功能需要复用同一套
「只读扫内存恢复下行帧」的逻辑，而 ``aoqi_sim`` 不允许依赖 ``tools/``，所以单独放一份。

为什么能这样采：游戏长连接的下行帧是「4 字节大端长度 + 1 字节标志 + AMF3」明文，
会在登录器 / CEF 子进程的堆缓冲区里保留一段时间；游戏进程与当前用户是同一用户、同一完整性
级别（Medium），因此可以用 ``OpenProcess(PROCESS_VM_READ)`` 只读读取它的内存，
拿到和抓包一样被动、一样真实的服务器响应。

边界与原则（务必保持）：
- **只读**：只调用 ReadProcessMemory；不写内存、不注入、不 hook、不修改游戏；
- **被动**：不构造、不伪造请求，数据全部来自游戏自己收到的服务器响应；
- 仅用于本机自己的账号；采集结果含他人数据，只落本地，不入库。

平台：Windows 专属。ctypes / Windows API 全部惰性初始化（进到 ``_win()`` 才 import），
在非 Windows 上 ``import aoqi_client.memlive`` 不会崩，``is_supported()`` 返回 False，
真正用到功能时才抛 ``MemLiveError``。

测试注入：所有 Win32 调用都收在「后端」对象里（见 ``set_backend()``），
``tests/client/test_memlive.py`` 换成假后端跑，不碰真实进程、不需要管理员权限。
"""
import hashlib
import struct
import sys
import threading
import time

from aoqi_client.amf3 import decode as amf3_decode

# 实时对手关心的下行命令：竞技场 v3（16_24_*）与排位赛（16_6_*）。
# 口径来自 `docs`/逆向报告：名单、守阵、对手阵容与逐只配置都在这些响应里。
WATCH_COMMANDS = (
    "16_24_A", "16_24_E", "16_24_F", "16_24_L", "16_24_O",
    "16_6_0", "16_6_2", "16_6_5", "16_6_6", "16_6_7", "16_6_10", "16_6_11",
)

# 与 WATCH_COMMANDS 对应的字节串（内存里搜的就是它们）。
DEFAULT_PATTERNS = tuple(command.encode("ascii") for command in WATCH_COMMANDS)

# 单帧消息体上限（超过就不是帧，别拿去解码）。
MAX_BODY = 2 * 1024 * 1024


class MemLiveError(RuntimeError):
    """内存采集不可用：非 Windows 平台，或没有可用的 Win32 后端。"""


# ————————————————————————————— Win32 后端 —————————————————————————————

class _WindowsBackend(object):
    """真实 Win32 后端：把 ctypes 绑定全部关在这里，非 Windows 上永远不会被创建。"""

    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    MEM_COMMIT = 0x1000
    PAGE_NOACCESS = 0x01
    PAGE_GUARD = 0x100
    # RW / WRITECOPY / EXECUTE_RW / EXECUTE_WRITECOPY
    WRITABLE_PROTECTS = (0x04, 0x08, 0x40, 0x80)
    MAX_USER_ADDRESS = 0x7FFFFFFFFFFF

    def __init__(self):
        import ctypes
        import ctypes.wintypes as wt

        self.ctypes = ctypes
        self.wt = wt
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)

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

        class _ProcessEntry32(ctypes.Structure):
            _fields_ = [
                ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_char * 260),
            ]

        self._MemoryBasicInformation = _MemoryBasicInformation
        self._ProcessEntry32 = _ProcessEntry32

        kernel32 = self.kernel32
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel32.VirtualQueryEx.restype = ctypes.c_size_t
        kernel32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p,
                                            ctypes.POINTER(_MemoryBasicInformation),
                                            ctypes.c_size_t]
        kernel32.ReadProcessMemory.restype = wt.BOOL
        kernel32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                              ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        kernel32.CloseHandle.argtypes = [wt.HANDLE]

    # —— 进程 ——

    def open_process(self, pid):
        """只读打开进程；失败返回 0（调用方按假值处理）。"""
        return self.kernel32.OpenProcess(
            self.PROCESS_QUERY_INFORMATION | self.PROCESS_VM_READ, False, int(pid))

    def close_handle(self, handle):
        if handle:
            self.kernel32.CloseHandle(handle)

    def list_descendant_pids(self, root_pid):
        """返回 root_pid 及其全部子孙进程 PID（ToolHelp 快照，不需要管理员）。"""
        ct = self.ctypes
        kernel32 = self.kernel32
        TH32CS_SNAPPROCESS = 0x00000002

        snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        entry = self._ProcessEntry32()
        entry.dwSize = ct.sizeof(self._ProcessEntry32)
        children = {}
        if kernel32.Process32First(snapshot, ct.byref(entry)):
            while True:
                children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
                if not kernel32.Process32Next(snapshot, ct.byref(entry)):
                    break
        kernel32.CloseHandle(snapshot)

        result = [int(root_pid)]
        frontier = [int(root_pid)]
        while frontier:
            current = frontier.pop()
            for child in children.get(current, []):
                if child not in result:
                    result.append(child)
                    frontier.append(child)
        return result

    def find_window_pid(self, title_part="My奥奇"):
        """按窗口标题（不区分大小写，取标题最短的那个可见窗口）找进程 PID。"""
        ct = self.ctypes
        wt = self.wt
        user32 = self.user32
        pattern = (title_part or "My奥奇").lower()
        found = []
        EnumWindowsProc = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def _callback(hwnd, _lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buffer = ct.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                title = buffer.value
                if pattern in title.lower() and user32.IsWindowVisible(hwnd):
                    found.append((hwnd, title))
            return True

        user32.EnumWindows(EnumWindowsProc(_callback), 0)
        if not found:
            return None
        hwnd, _title = min(found, key=lambda item: len(item[1]))
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        return int(pid.value)

    # —— 内存 ——

    def iter_readable_regions(self, handle, writable_only=True):
        """产出 (基址, 大小)：默认只给「已提交 + 可写 + 无保护/无 GUARD」的堆区。"""
        ct = self.ctypes
        address = 0
        info = self._MemoryBasicInformation()
        while self.kernel32.VirtualQueryEx(handle, ct.c_void_p(address), ct.byref(info),
                                           ct.sizeof(info)):
            size = int(info.RegionSize or 0)
            if info.State == self.MEM_COMMIT and size and not (
                    info.Protect & (self.PAGE_NOACCESS | self.PAGE_GUARD)):
                if not writable_only or (info.Protect & 0xFF) in self.WRITABLE_PROTECTS:
                    yield int(info.BaseAddress or 0), size
            if not size:
                break
            address += size
            if address > self.MAX_USER_ADDRESS:
                break

    def read_region(self, handle, base, size):
        """只读读一段内存；读失败返回 None（读到的字节数可能少于请求值）。"""
        size = int(size)
        if size <= 0:
            return None
        ct = self.ctypes
        buffer = ct.create_string_buffer(size)
        read = ct.c_size_t(0)
        if not self.kernel32.ReadProcessMemory(handle, ct.c_void_p(int(base)), buffer, size,
                                               ct.byref(read)):
            return None
        return buffer.raw[:read.value]


# 后端是模块级单例：惰性创建（非 Windows 上根本不创建），可由测试整体替换。
_backend = None
_backend_lock = threading.Lock()


def _platform_supported():
    """当前平台是不是 Windows（只看平台，不做权限探测）。"""
    return sys.platform.startswith("win")


def is_supported():
    """当前平台能否用内存采集：Windows 返回 True，其他平台返回 False。"""
    return _platform_supported()


def set_backend(backend):
    """替换 Win32 后端实现，返回替换前的后端。

    传 None 表示「恢复惰性创建」。测试注入假实现用；正常业务代码不需要调用。
    """
    global _backend
    previous = _backend
    _backend = backend
    return previous


def _win():
    """取当前后端；没有就惰性创建真实的 Win32 后端（非 Windows 抛 MemLiveError）。"""
    global _backend
    if _backend is not None:
        return _backend
    if not _platform_supported():
        raise MemLiveError("内存采集只支持 Windows（当前平台 %s）" % sys.platform)
    with _backend_lock:
        if _backend is None:
            _backend = _WindowsBackend()
    return _backend


# ————————————————————————————— 模块级便捷入口 —————————————————————————————

def find_window_pid(title_part="My奥奇"):
    """按窗口标题找游戏（登录器）进程 PID；找不到返回 None。"""
    return _win().find_window_pid(title_part)


def list_descendant_pids(root_pid):
    """返回 root_pid 及其全部子孙进程 PID（登录器 + CEF 子进程）。"""
    return _win().list_descendant_pids(root_pid)


def iter_readable_regions(handle):
    """产出可读可写内存区域 (基址, 大小)。"""
    return _win().iter_readable_regions(handle)


def read_region(handle, base, size):
    """只读读一段内存；失败返回 None。"""
    return _win().read_region(handle, base, size)


def open_process(pid):
    """只读打开进程（需要调用方自己 CloseHandle，或用采集器）。"""
    return _win().open_process(pid)


def close_handle(handle):
    """关闭进程句柄。"""
    if handle:
        _win().close_handle(handle)


# ————————————————————————————— 帧恢复 / 扫描 —————————————————————————————

def _decode_message(body):
    """用 AMF3 解码一帧的消息体，返回顶层对象。"""
    message, _rest = amf3_decode(body)
    return message


def _pattern_bytes(patterns):
    """把命令名（str 或 bytes）统一成字节串列表。"""
    result = []
    for pattern in patterns or ():
        if isinstance(pattern, bytes):
            result.append(pattern)
        else:
            result.append(str(pattern).encode("ascii"))
    return result


def recover_frame(buffer, hit_index, window=16000, decode_fn=None, max_body=MAX_BODY):
    """从内存片段里「命令字符串命中位置」向前回溯帧头，返回完整帧字节或 None。

    ``buffer`` 是 bytes，``hit_index`` 是命令字符串在 buffer 内的偏移。
    判定依据：4 字节大端长度要落在 [17, max_body] 内、帧要盖住命中位置、
    标志字节合理、消息体以 AMF3 对象/数组标记开头、解码后是带 ``_cmd`` 的 dict。
    ``decode_fn`` 可注入（测试用），默认用 ``aoqi_client.amf3.decode``。
    """
    if hit_index < 0 or hit_index >= len(buffer):
        return None
    decoder = decode_fn or _decode_message
    start = max(0, hit_index - int(window))
    # 帧头在命中位置之前，最多 5 字节（长度 4 + 标志 1）
    for header in range(max(0, hit_index - 5), start - 1, -1):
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
        except Exception:  # noqa: BLE001 - 任意解码失败都只说明「这不是帧」
            continue
        if isinstance(message, dict) and message.get("_cmd"):
            return bytes(buffer[header:body_end])
    return None


def scan_buffer(buffer, patterns, decode_fn=None, max_frames=400):
    """扫描一个内存片段，返回发现的帧列表 ``[{command, offset, digest, frame, message}]``。

    ``patterns`` 是命令名（str 或 bytes）序列；``offset`` 是命令字符串命中的位置。
    这里**不按内容去重**：同一个响应在内存里可能有多个副本（甚至地址不同、AMF3 字节不同），
    是否算「新帧」由调用方按（进程, 地址, 内容哈希）判断，见 ``MemoryFrameCollector``。
    """
    decoder = decode_fn or _decode_message
    found = []
    seen_offsets = set()
    for pattern in _pattern_bytes(patterns):
        position = 0
        while len(found) < max_frames:
            index = buffer.find(pattern, position)
            if index < 0:
                break
            position = index + 1
            if index in seen_offsets:
                continue
            frame = recover_frame(buffer, index, decode_fn=decode_fn)
            if frame is None:
                continue
            seen_offsets.add(index)
            try:
                message = decoder(frame[5:])
            except Exception:  # noqa: BLE001
                continue
            found.append({
                "command": str(message.get("_cmd")),
                "offset": index,
                "digest": hashlib.sha1(frame).hexdigest(),
                "frame": frame,
                "message": message,
            })
    return found


# ————————————————————————————— 采集器 —————————————————————————————

class MemoryFrameCollector(object):
    """后台轮询游戏进程内存，收集「新出现」的下行帧。

    用法（服务层）::

        pid = memlive.find_window_pid()
        collector = memlive.MemoryFrameCollector(pid, on_frame=handle_item)
        collector.warmup()     # 必须：把内存里已有的旧帧登记为「见过」
        collector.start()      # 起后台线程
        ...
        collector.stop()       # 幂等

    只读、被动：只 ReadProcessMemory，不写内存、不注入、不 hook。
    进程打不开/读不到只记 ``stats["denied"]``，不抛异常（后台线程更不会因为单轮异常退出）。

    ``messages`` 是累计列表（[(发现时间, 帧条目)]），长时间监听时由服务层自己消费/清理；
    只要拿新帧的话优先用 ``on_frame`` 回调或 ``scan_once()`` 的返回值。
    """

    def __init__(self, root_pid, patterns=WATCH_COMMANDS, poll=0.5, log=None,
                 on_frame=None, clock=time.time, full_scan_every=2.0,
                 max_pid_writable_mb=256, hot_only_large_mb=1e9, max_region_mb=2.0):
        self.backend = _win()
        self.root_pid = int(root_pid)
        self.pid = self.root_pid            # 服务层习惯用 pid 指的同一个值
        self.patterns = tuple(_pattern_bytes(patterns))
        self.poll = float(poll)
        self.log = log
        self.on_frame = on_frame
        self.clock = clock or time.time
        self.full_scan_every = float(full_scan_every)
        self.max_pid_writable_mb = float(max_pid_writable_mb)
        # 超大进程（Flash 插件，数 GB）只在预热时全扫一次学热点，之后只扫热点
        self.hot_only_large_mb = float(hot_only_large_mb)
        self.max_region_mb = float(max_region_mb)
        self.pids = []
        self.hot_only_pids = set()
        self.pid_bytes = {}
        # (进程, 地址) -> 帧内容哈希：判断该地址是否被新响应覆盖
        self.addr_map = {}
        # [(发现时间, 帧条目)]
        self.messages = []
        # pid -> {基址: 大小}：预热学到的热点区域
        self.hot_regions = {}
        # frames 是「累计登记过的帧数」，含 warmup 登记的旧帧
        self.stats = {"scans": 0, "frames": 0, "regions": 0, "bytes": 0, "denied": 0}
        self._stop_event = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._last_full_scan = 0.0
        self._resolve_pids()

    # —— 进程发现 ——

    def _measure_pid(self, pid):
        """量一个进程的可写内存总量（字节）；打不开返回 None。"""
        handle = self.backend.open_process(pid)
        if not handle:
            return None
        total = 0
        try:
            for _base, size in self.backend.iter_readable_regions(handle):
                total += int(size)
        finally:
            self.backend.close_handle(handle)
        return total

    def _resolve_pids(self):
        """挑出要扫的进程：太大的跳过；特别大的（Flash 插件）只扫热点。"""
        chosen = []
        for pid in self.backend.list_descendant_pids(self.root_pid):
            pid = int(pid)
            size = self._measure_pid(pid)
            if size is None:
                continue
            self.pid_bytes[pid] = size
            if size <= self.max_pid_writable_mb * 1048576:
                chosen.append(pid)
            elif size >= self.hot_only_large_mb * 1048576:
                chosen.append(pid)
                self.hot_only_pids.add(pid)
        self.pids = chosen
        if chosen and self.log:
            detail = ", ".join("%d:%.0fMB" % (pid, self.pid_bytes[pid] / 1048576.0)
                               for pid in self.pid_bytes)
            self.log("    内存采集进程：%s（全部可读进程：%s；超过 %.0fMB 的进程跳过）"
                     % (chosen, detail, self.max_pid_writable_mb))

    # —— 扫描 ——

    def _scan_regions(self, pid, regions):
        """扫指定区域，返回新帧（按（进程, 地址, 内容哈希）去重）。"""
        handle = self.backend.open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        found = []
        hot = self.hot_regions.setdefault(pid, {})
        try:
            for base, size in regions:
                data = self.backend.read_region(handle, base, size)
                if not data:
                    continue
                self.stats["regions"] += 1
                self.stats["bytes"] += len(data)
                for item in scan_buffer(data, self.patterns):
                    address = base + item.get("offset", 0)
                    digest = item["digest"]
                    key = (pid, address)
                    # 只有「地址没见过」或「同一地址内容变了」才算新帧：
                    # 环形缓冲区会复用地址，旧内容会一直留在内存里。
                    if self.addr_map.get(key) == digest:
                        continue
                    self.addr_map[key] = digest
                    item["pid"] = pid
                    item["address"] = address
                    found.append(item)
                    hot[base] = size
        finally:
            self.backend.close_handle(handle)
        return found

    def _all_regions(self, pid):
        """列出进程的全部可写区域（按 max_region_mb 跳过超大区域）。"""
        handle = self.backend.open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        try:
            regions = list(self.backend.iter_readable_regions(handle))
            if self.max_region_mb:
                limit = self.max_region_mb * 1048576
                regions = [(base, size) for base, size in regions if size <= limit]
            return regions
        finally:
            self.backend.close_handle(handle)

    def scan_process_full(self, pid):
        """完整扫一个进程的全部可写区域（超大进程兜底 / 预热用）。"""
        handle = self.backend.open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        try:
            regions = list(self.backend.iter_readable_regions(handle))
        finally:
            self.backend.close_handle(handle)
        return self._scan_regions(pid, regions)

    def scan_once(self, full=False):
        """扫一轮，返回新帧列表。

        - ``full=False``：小进程扫热点区域；超大进程也只扫热点区域（最快）；
        - ``full=True``：小进程全量扫可写区域；超大进程（Flash 插件）仍只扫热点区域
          （数 GB 全扫太慢，热点区域在预热时已学到）。
        """
        new_items = []
        for pid in self.pids:
            hot = self.hot_regions.get(pid)
            if pid in self.hot_only_pids:
                if not hot:
                    continue
                regions = sorted(hot.items())
            elif full or not hot:
                regions = self._all_regions(pid)
            else:
                regions = sorted(hot.items())
            new_items.extend(self._scan_regions(pid, regions))
        self.stats["scans"] += 1
        self.stats["frames"] += len(new_items)
        return new_items

    def warmup(self):
        """把内存里已有的旧帧登记为「见过」，并学习热点区域；返回旧帧条数。

        必须先调一次再 ``start()``，否则开场时内存里的旧帧都会被当成新响应吐出来。
        """
        old = self.scan_once(full=True)
        # 超大进程再完整全扫一次：既学热点区域，也把「旧帧地址」全部登记，
        # 避免之后兜底全扫把上一轮/更早的旧帧误当成新响应。
        for pid in sorted(self.hot_only_pids):
            old.extend(self.scan_process_full(pid))
        self._last_full_scan = self.clock()
        if old and self.log:
            commands = {}
            for item in old:
                commands[item["command"]] = commands.get(item["command"], 0) + 1
            self.log("    内存预热：已存在的旧帧 %d 条（%s），不计入本次" % (len(old), commands))
        return len(old)

    # —— 后台线程 ——

    def _emit(self, item):
        """登记一条新帧：先入 ``messages``，再回调 ``on_frame``（回调异常不外抛）。"""
        with self._lock:
            self.messages.append((self.clock(), item))
        if self.on_frame is None:
            return
        try:
            self.on_frame(item)
        except Exception as exc:  # noqa: BLE001 - 回调出错不能打断采集线程
            if self.log:
                self.log("    on_frame 回调异常（继续）：%s" % exc)

    def _run(self):
        while not self._stop_event.is_set():
            try:
                now = self.clock()
                full = (now - self._last_full_scan) >= self.full_scan_every
                for item in self.scan_once(full=full):
                    self._emit(item)
                if full:
                    self._last_full_scan = now
            except Exception as exc:  # noqa: BLE001 - 采集线程不能被单次异常打断
                if self.log:
                    self.log("    内存扫描异常（继续）：%s" % exc)
            self._stop_event.wait(self.poll)

    def start(self):
        """起后台线程轮询（幂等：已在跑就原样返回）。"""
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="memlive-collector", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=5.0):
        """停后台线程并返回已收集的帧条目列表（幂等，可重复调用）。"""
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            return [item for _stamp, item in self.messages]
