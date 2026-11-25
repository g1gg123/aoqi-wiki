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

命令表可扩展（2026-11-25 起）：
- ``WATCH_COMMANDS`` 是**实时对手**的既有口径，成员与顺序**保持不变**（有精确断言的测试）；
- ``PVP_BATTLE_REVIEW_COMMANDS`` 是「战报回顾 / 战斗结果」类命令（没有实机样本，只作为
  额外去搜的命令），``PVP_BENCHMARK_COMMANDS = WATCH_COMMANDS + PVP_BATTLE_REVIEW_COMMANDS``
  供战报基准导出使用；
- ``MemoryFrameCollector(..., commands=...)`` 是 ``patterns=`` 的别名（同一份命令表，
  命令名或字节串都接受），**默认仍是 WATCH_COMMANDS**。扫描路径本来就走 ``self.patterns``，
  所以传扩展命令表时整条链路都生效；``self.commands`` 只是配套的可读命令名元组。
"""
import hashlib
import os
import struct
import sys
import threading
import time

from aoqi_client.amf3 import decode as amf3_decode

# 实时对手关心的下行命令：竞技场 v3（16_24_*）与排位赛（16_6_*）。
# 口径来自 `docs/research/2026-11-09-实时对手-消息口径.md` 与逆向报告：名单、守阵、
# 对手阵容与逐只配置都在这些响应里。
#
# 2026-11-21 抓包复核（capture/ 的 9 份 pcapng，端口 8000/8001 都试过）：
#   - 16_24_F 120 条、16_6_2 100 条、16_6_0 1 条、16_6_10 25 条、16_24_A 9 条、
#     16_24_O 6 条、16_24_L 2 条 → 有真实样本；
#   - 16_6_11 / 16_6_5 / 16_6_6 / 16_6_7 / 16_24_E → **0 条**（「排位匹配成功」只有客户端
#     常量与仓库兜底逻辑支持，形状待实机抓包复验）。
#   - 96_2 出现 1372 次，结构是 `{_cmd: "96_2", i: {nnc, s, c, t, zn, ecis, ddi, fn, ai, m, ut}}`，
#     i 是玩家名片（编号@区服@uid@昵称、昵称、区服名、VIP、数字 UID），96_5 是同样结构的批量
#     `rc[]`。它**不含 cf/cl/xzdl**，是玩家资料同步而不是排位对手，因此**不要**加进本表
#     （加了只会白扫堆内存）。
#
# 本表只影响「在内存里搜哪些命令字符串」；改成员/顺序会同步影响
# tests/client/test_memlive.py 的断言，除非有实机样本，否则保持原样。
WATCH_COMMANDS = (
    "16_24_A", "16_24_E", "16_24_F", "16_24_L", "16_24_O",
    "16_6_0", "16_6_2", "16_6_5", "16_6_6", "16_6_7", "16_6_10", "16_6_11",
)

# 与 WATCH_COMMANDS 对应的字节串（内存里搜的就是它们）。
DEFAULT_PATTERNS = tuple(command.encode("ascii") for command in WATCH_COMMANDS)

# 「战报回顾 / 战斗结果」类命令（2026-11-25 从客户端 SWF 的 ABC 静态常量解出，
# 见 docs/research/2026-11-25-air-aoqi竞技场排位历史战报自动查询与导出方案.md §3）：
#   16_6_25 = QCClient.cmdReviewBattleRecord（排位赛：回顾战斗记录）
#   16_6_12 = 排位赛战斗结束推送（onFinishFightMsg，与 16_6_8 同族）
#   16_6_29 = CMDGetBattleResultOnly（排位赛：只取战斗结果）
#   16_24_H = ArenaV3Client.cmdReviewChallengeRecord（竞技场：回顾挑战记录）
#
# **实证状态**：这 4 条在 capture/ 的 9 份 pcapng 里出现 0 次，形状未实机复验；
# 它们只被当作「额外去内存里搜的命令」，收不到不影响既有口径，也绝不能被当成
# 「已通」——tools/air_pvp_export.py 对没有实机样本的来源一律标 protocol_verified=false。
PVP_BATTLE_REVIEW_COMMANDS = ("16_24_H", "16_6_12", "16_6_25", "16_6_29")

# 战报基准导出的完整命令表（只读常量；不改变 WATCH_COMMANDS 本身）。
PVP_BENCHMARK_COMMANDS = WATCH_COMMANDS + PVP_BATTLE_REVIEW_COMMANDS

# 单帧消息体上限（超过就不是帧，别拿去解码）。
MAX_BODY = 2 * 1024 * 1024
# 大堆段分块读取参数（Air奥奇 Ruffle/Rust 堆段常为 20~200MB，按 16MB 重叠分块避免 OOM 与漏帧）。
DEFAULT_CHUNK_BYTES = 16 * 1024 * 1024
DEFAULT_CHUNK_OVERLAP = 65536
MAX_SINGLE_REGION_BYTES = 512 * 1024 * 1024
# 大型根进程（如 5GB Air奥奇）每轮 full 扫描的增量预算，避免卡顿同时快速覆盖全部 AMF3 堆段。
LARGE_ROOT_NEW_BUDGET = 256 * 1024 * 1024
LARGE_ROOT_CMD_BUDGET = 256 * 1024 * 1024
LARGE_ROOT_COLD_BUDGET = 128 * 1024 * 1024

# Air奥奇（Ruffle ByteArray）释放后堆分配器空闲链表会覆盖前 7~8 字节，
# 按紧跟 `_cmd` 的字节特征补回对应的 AMF3 顶层密封对象头。
_BARE_SEALED_PREFIXES_BI = (
    b"\x0a\x43\x01\x03p\x03r\x09",          # 16_6_2: {p, r, _cmd, bi}
)
_BARE_SEALED_PREFIXES_OBJ = (
    b"\x0a\x33\x01\x03p\x03r\x09",          # 16_24_F / 16_6_11 / 16_24_E: {p, r, _cmd}
    b"\x0a\x23\x01\x03p\x09",               # {p, _cmd}
    b"\x0a\x33\x01\x03r\x03p\x09",          # {r, p, _cmd}
)
_BARE_16_6_0_MARKER = b"\x0bdinfo\x05st\x09wppm"
_BARE_16_6_0_PREFIX = b"\x0a\x82\x73\x01\x07isk"

# 自动识别的默认游戏窗口标题（优先级与 tools/arena_rank/win32.py 保持一致，不依赖 tools/）。
DEFAULT_GAME_TITLES = ("My奥奇传说Pro", "Air奥奇传说", "My奥奇")
# 忽略异常/提示弹窗窗口类（例如「Air奥奇传说 · 客户端没有响应」的 Aoqi.Dialog）。
IGNORED_WINDOW_CLASSES = frozenset({"Aoqi.Dialog"})
# 标准游戏客户区尺寸（My 960x560，Air 含顶部 40px 工具栏为 960x600）。
GAME_CLIENT_SIZES = ((960, 560), (960, 600))


def default_game_titles():
    """按优先级返回自动识别的游戏窗口标题关键字（可用 AOQI_WINDOW_TITLE 覆盖）。"""
    env_title = os.environ.get("AOQI_WINDOW_TITLE", "").strip()
    if env_title:
        return (env_title,)
    return DEFAULT_GAME_TITLES


def _rank_window_candidate(item):
    """窗口候选排序：标准游戏尺寸优先，其次大窗口（>=900x500），再次短标题。"""
    _hwnd, title, _cls, width, height = item
    is_game_size = (width, height) in GAME_CLIENT_SIZES
    is_large = width >= 900 and height >= 500
    return (0 if is_game_size else 1, 0 if is_large else 1, len(title))


def _select_window_candidate(windows, title_part=None):
    """从可见窗口列表 [(hwnd, title, class_name, width, height)] 中选出最匹配的游戏窗口。"""
    if isinstance(title_part, str) and title_part.strip():
        patterns = (title_part.strip(),)
    else:
        patterns = default_game_titles()
    for pattern in patterns:
        needle = pattern.lower()
        matches = [
            item for item in windows
            if item[1]
            and needle in item[1].lower()
            and item[2] not in IGNORED_WINDOW_CLASSES
        ]
        if matches:
            matches.sort(key=_rank_window_candidate)
            return matches[0]
    return None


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

    def _enum_visible_windows(self):
        """枚举可见顶层窗口：[(hwnd, 标题, 类名, 客户区宽, 客户区高)]（严格只读）。"""
        ct = self.ctypes
        wt = self.wt
        user32 = self.user32
        windows = []
        EnumWindowsProc = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def _callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ct.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value
            class_buf = ct.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            class_name = class_buf.value
            rect = wt.RECT()
            width = height = 0
            if user32.GetClientRect(hwnd, ct.byref(rect)):
                width = int(rect.right - rect.left)
                height = int(rect.bottom - rect.top)
            windows.append((hwnd, title, class_name, width, height))
            return True

        user32.EnumWindows(EnumWindowsProc(_callback), 0)
        return windows

    def _window_pid(self, hwnd):
        ct = self.ctypes
        wt = self.wt
        pid = wt.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        return int(pid.value) or None

    def find_window(self, title_part=None):
        """按窗口标题找游戏窗口信息（缺省自动识别 My/Air 奥奇）；找不到返回 None。"""
        selected = _select_window_candidate(self._enum_visible_windows(), title_part=title_part)
        if selected is None:
            return None
        hwnd, title, class_name, _width, _height = selected
        pid = self._window_pid(hwnd)
        if not pid:
            return None
        return {"pid": pid, "title": title, "class_name": class_name}

    def find_window_pid(self, title_part=None):
        """按窗口标题找游戏进程 PID（缺省自动识别 My/Air 奥奇）；找不到返回 None。"""
        info = self.find_window(title_part)
        return info["pid"] if info else None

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

def find_window(title_part=None):
    """按窗口标题找游戏窗口信息 ``{"pid", "title", "class_name"}``（缺省自动识别 My/Air）；找不到返回 None。"""
    backend = _win()
    finder = getattr(backend, "find_window", None)
    if callable(finder):
        return finder(title_part)
    pid = backend.find_window_pid(title_part)
    if not pid:
        return None
    fallback_title = title_part.strip() if isinstance(title_part, str) else ""
    return {"pid": int(pid), "title": fallback_title, "class_name": ""}


def find_window_pid(title_part=None):
    """按窗口标题找游戏（登录器）进程 PID（缺省自动识别 My/Air 奥奇）；找不到返回 None。"""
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


def _command_names(pattern_list):
    """命令表 → 命令名字符串元组（bytes 按 ASCII 还原）；顺序与调用方给的一致。

    ``MemoryFrameCollector.commands`` 用它对外暴露「这次到底在搜哪些命令」，
    与 ``patterns``（字节串形态，扫描时真正用的是它）一一对应。
    """
    names = []
    for pattern in pattern_list or ():
        if isinstance(pattern, bytes):
            names.append(pattern.decode("ascii", "replace"))
        else:
            names.append(str(pattern))
    return tuple(names)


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


def _wrap_wire_frame(body):
    """把已验证的裸 AMF3 消息体包成规范下行帧（4B 长度 + 1B 标志 0x01 + AMF3）。"""
    return struct.pack(">I", len(body) + 1) + b"\x01" + body


def _try_decode_bare_at(data, cmd_offset_in_data, expected_cmd_bytes=None):
    """尝试从 data[0:] 解码裸 AMF3 顶层对象；命中且覆盖命令位置时返回规范帧字节，否则 None。"""
    try:
        message, consumed = amf3_decode(data)
    except Exception:  # noqa: BLE001 - 解不开说明不是合法 AMF3 起点
        return None
    if not isinstance(message, dict):
        return None
    cmd = message.get("_cmd")
    if not isinstance(cmd, str) or not cmd:
        return None
    if consumed <= cmd_offset_in_data:
        return None
    cmd_bytes = cmd.encode("utf-8")
    if expected_cmd_bytes is not None and cmd_bytes != expected_cmd_bytes:
        return None
    if data[cmd_offset_in_data:cmd_offset_in_data + len(cmd_bytes)] != cmd_bytes:
        return None
    return _wrap_wire_frame(bytes(data[:consumed]))


def recover_bare_frame(buffer, hit_index, window=65536, max_body=MAX_BODY):
    """从无 5 字节帧头的 Ruffle ByteArray 内存里恢复下行 AMF3 帧，返回规范帧字节或 None。

    Air奥奇传说（Aoqi.RustHost + Ruffle）把不含 5 字节帧头的裸 AMF3 消息体读入临时
    ByteArray 解码后即释放：
    1. 尚未释放时，从 ``_cmd`` 键前 160 字节内的 ``0x0a`` 起点直接解码完整裸 AMF3；
    2. 刚释放时，Windows 堆 / mimalloc 空闲链表会覆盖前 7~8 字节（恰好盖住顶层
       ``{p, r, _cmd}`` / ``{p, r, _cmd, bi}`` 的对象头，但 ``_cmd`` 及之后的 ``p`` 完整保留），
       按特征补回顶层对象头并用 ``amf3_decode`` 完整校验后再封装成标准帧。
    """
    buf_len = len(buffer)
    if hit_index < 2 or hit_index >= buf_len:
        return None
    # 命令值在 AMF3 里一定是内联字符串：\x06 + U29((len<<1)|1) + ASCII 命令名
    if buffer[hit_index - 2] != 0x06:
        return None
    str_header = buffer[hit_index - 1]
    if (str_header & 1) != 1:
        return None
    cmd_len = str_header >> 1
    if not 4 <= cmd_len <= 16 or hit_index + cmd_len > buf_len:
        return None
    expected_cmd = bytes(buffer[hit_index:hit_index + cmd_len])

    lo = max(0, hit_index - int(window))
    # 末尾多留一段余量（16_6_2 末尾在命令后还有 2 字节 bi，16_24_A/16_6_0 末尾还有其他字段）
    tail_end = min(buf_len, hit_index + min(65536, int(max_body)))
    search_end = hit_index
    attempts = 0
    while attempts < 12:
        cmd_pos = buffer.rfind(b"_cmd", lo, search_end)
        if cmd_pos < 0:
            break
        search_end = cmd_pos
        attempts += 1

        # 路径 A：完整裸 AMF3（尚未被分配器覆盖前 8 字节，或 _cmd 键本身在 8 字节之后）
        key_start = cmd_pos - 1 if cmd_pos >= 1 and buffer[cmd_pos - 1] == 0x09 else cmd_pos
        scan_lo = max(lo, key_start - 160)
        for cand in range(key_start - 1, scan_lo - 1, -1):
            if buffer[cand] != 0x0a:
                continue
            if cand + 1 >= buf_len or (buffer[cand + 1] & 0x03) != 0x03:
                continue
            slice_end = min(tail_end, cand + int(max_body))
            recovered = _try_decode_bare_at(
                buffer[cand:slice_end], hit_index - cand, expected_cmd)
            if recovered is not None:
                return recovered

        # 路径 B：被堆分配器覆盖前 7~8 字节后的密封对象头恢复（16_24_F / 16_6_2 / 16_6_11 / 16_6_0）
        after = buffer[cmd_pos + 4:cmd_pos + 16]
        prefixes = ()
        if after.startswith(b"\x05bi\x0a"):
            prefixes = _BARE_SEALED_PREFIXES_BI
        elif after.startswith(b"\x0a"):
            prefixes = _BARE_SEALED_PREFIXES_OBJ
        if prefixes:
            slice_end = min(tail_end, cmd_pos + int(max_body))
            tail = buffer[cmd_pos:slice_end]
            for prefix in prefixes:
                rebuilt = prefix + tail
                recovered = _try_decode_bare_at(
                    rebuilt, len(prefix) + (hit_index - cmd_pos), expected_cmd)
                if recovered is not None:
                    return recovered

        # 16_6_0（自身守阵）：前 8 字节为 \x0a\x82\x73\x01\x07isk，后面紧跟 \x0bdinfo\x05st\x09wppm
        if expected_cmd == b"16_6_0":
            m_pos = buffer.rfind(_BARE_16_6_0_MARKER, max(lo, cmd_pos - 128), cmd_pos)
            if m_pos >= 0:
                slice_end = min(tail_end, m_pos + int(max_body))
                rebuilt = _BARE_16_6_0_PREFIX + buffer[m_pos:slice_end]
                recovered = _try_decode_bare_at(
                    rebuilt, len(_BARE_16_6_0_PREFIX) + (hit_index - m_pos), expected_cmd)
                if recovered is not None:
                    return recovered
    return None


def scan_buffer(buffer, patterns, decode_fn=None, max_frames=400):
    """扫描一个内存片段，返回发现的帧列表 ``[{command, offset, digest, frame, message}]``。

    ``patterns`` 是命令名（str 或 bytes）序列；``offset`` 是命令字符串命中的位置。
    先按标准 5 字节帧头回溯（My奥奇 CEF 缓冲区），回溯不到且使用默认 AMF3 解码器时再尝试
    ``recover_bare_frame``（Air奥奇 Ruffle ByteArray 裸 AMF3 与受损对象头恢复）。
    这里**不按内容去重**：同一个响应在内存里可能有多个副本（甚至地址不同、AMF3 字节不同），
    是否算「新帧」由调用方按（进程, 地址, 内容哈希）判断，见 ``MemoryFrameCollector``。
    """
    pattern_list = _pattern_bytes(patterns)
    if not pattern_list:
        return []
    # 公共前缀快速预检（WATCH_COMMANDS 均以 b"16_" 开头）：99%+ 无关堆块只需 1 趟查找
    prefix = os.path.commonprefix(pattern_list)
    if len(prefix) >= 2 and buffer.find(prefix) < 0:
        return []
    decoder = decode_fn or _decode_message
    found = []
    seen_offsets = set()
    for pattern in pattern_list:
        position = 0
        while len(found) < max_frames:
            index = buffer.find(pattern, position)
            if index < 0:
                break
            position = index + 1
            if index in seen_offsets:
                continue
            frame = recover_frame(buffer, index, decode_fn=decode_fn)
            if frame is None and decode_fn is None:
                frame = recover_bare_frame(buffer, index)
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

    命令表：``commands=`` 是 ``patterns=`` 的别名（命令名或字节串都接受），**默认仍是
    ``WATCH_COMMANDS``**——既有调用方（含 ``aoqi_sim.live`` 与 ``tests/client``）一个字节都不用改；
    战报基准导出传 ``commands=PVP_BENCHMARK_COMMANDS`` 即可多搜 4 条「战报回顾 / 战斗结果」命令。
    两者同时给时以显式 ``commands`` 为准；``self.commands`` 是命令名元组，``self.patterns`` 是
    与之对应的字节串（扫描时真正用的是后者）。
    """

    def __init__(self, root_pid, patterns=WATCH_COMMANDS, poll=0.5, log=None,
                 on_frame=None, clock=time.time, full_scan_every=2.0,
                 max_pid_writable_mb=1024, hot_only_large_mb=1e9, max_region_mb=16.0,
                 commands=None):
        self.backend = _win()
        self.root_pid = int(root_pid)
        self.pid = self.root_pid            # 服务层习惯用 pid 指的同一个值
        # 命令名（str，对外可读）与字节串（扫描时真正用的）一一对应。
        # `commands` 是 `patterns` 的别名：给了就整份替换，没给就完全走原有的 patterns 口径，
        # 所以旧调用方（默认 WATCH_COMMANDS）的行为逐字节不变。
        selected = patterns if commands is None else commands
        self.commands = _command_names(selected)
        self.patterns = tuple(_pattern_bytes(selected))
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
        # 超过 max_pid_writable_mb 但按根进程保底纳入的大进程（如 5GB Air奥奇 RustHost）：
        # 采用「一级热点每拍必扫 + 二级 _cmd 堆区滑动轮扫 + 新分配堆区优先扫」策略
        self.large_root_pids = set()
        self.pid_bytes = {}
        # (进程, 地址) -> 帧内容哈希：判断该地址是否被新响应覆盖
        self.addr_map = {}
        # [(发现时间, 帧条目)]
        self.messages = []
        # pid -> {块基址: 块大小}：命中过关注命令的一级热点块
        self.hot_regions = {}
        # pid -> {块基址: 块大小}：含 `_cmd` 的二级 AMF3 堆块（Air奥奇滑动轮扫用）
        self.cmd_regions = {}
        # pid -> set((base, size))：已见过的原始区域（用于立即发现新分配的堆段）
        self._known_regions = {}
        # pid -> 滑动轮扫游标
        self._cmd_cursor = {}
        self._cold_cursor = {}
        self._warmed_up = False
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

    def _register_pid(self, pid):
        """量测并登记单个进程：返回 True 表示新加入了扫描列表。

        Air奥奇传说（Aoqi.RustHost + 进程内 Ruffle）的游戏长连接位于 root_pid 自身，
        长时间运行可能超过 max_pid_writable_mb；当 max_pid_writable_mb > 0 时，对超限的
        root_pid 做保底纳入 hot_only_pids，避免只扫闲置 WebView2 子进程、漏掉 Ruffle 主进程。
        """
        pid = int(pid)
        size = self._measure_pid(pid)
        if size is None:
            return False
        self.pid_bytes[pid] = size
        if size <= self.max_pid_writable_mb * 1048576:
            if pid not in self.pids:
                self.pids.append(pid)
                return True
        elif size >= self.hot_only_large_mb * 1048576:
            if pid not in self.pids:
                self.pids.append(pid)
                self.hot_only_pids.add(pid)
                return True
        elif pid == self.root_pid and self.max_pid_writable_mb > 0:
            if pid not in self.pids:
                self.pids.append(pid)
                self.hot_only_pids.add(pid)
                self.large_root_pids.add(pid)
                return True
        return False

    def _resolve_pids(self):
        """挑出要扫的进程：太大的子进程跳过；超大进程与超限根进程只扫热点。"""
        self.pids = []
        self.hot_only_pids = set()
        self.large_root_pids = set()
        self.pid_bytes = {}
        for pid in self.backend.list_descendant_pids(self.root_pid):
            self._register_pid(pid)
        if self.pids and self.log:
            detail = ", ".join("%d:%.0fMB" % (pid, self.pid_bytes[pid] / 1048576.0)
                               for pid in self.pid_bytes)
            self.log("    内存采集进程：%s（全部可读进程：%s；超过 %.0fMB 的子进程跳过）"
                     % (self.pids, detail, self.max_pid_writable_mb))

    def _refresh_pids(self):
        """增量发现新拉起的子进程（例如先在登录页开始监听，登录后才拉起子进程）。"""
        added = []
        for pid in self.backend.list_descendant_pids(self.root_pid):
            pid = int(pid)
            if pid in self.pid_bytes:
                continue
            if self._register_pid(pid):
                added.append(pid)
        if added and self.log:
            detail = ", ".join("%d:%.0fMB" % (pid, self.pid_bytes[pid] / 1048576.0)
                               for pid in added if pid in self.pid_bytes)
            self.log("    内存采集新增子进程：%s（%s）" % (added, detail))

    # —— 扫描 ——

    def _chunk_regions(self, regions, allow_large=False):
        """把区域拆成不超过分块上限的重叠切片（小区域保持原样，不改变 FakeBackend 的 (base, size)）。"""
        chunk_bytes = (int(self.max_region_mb * 1048576) if self.max_region_mb
                       else DEFAULT_CHUNK_BYTES)
        if chunk_bytes <= 0:
            chunk_bytes = DEFAULT_CHUNK_BYTES
        step = max(DEFAULT_CHUNK_OVERLAP + 1, chunk_bytes - DEFAULT_CHUNK_OVERLAP)
        out = []
        for base, size in regions:
            size = int(size)
            if size <= 0:
                continue
            if size <= chunk_bytes:
                out.append((base, size))
                continue
            if not allow_large and self.max_region_mb and size > MAX_SINGLE_REGION_BYTES:
                continue
            if size > MAX_SINGLE_REGION_BYTES and not allow_large:
                continue
            offset = 0
            while offset < size:
                length = min(chunk_bytes, size - offset)
                out.append((base + offset, length))
                if offset + length >= size:
                    break
                offset += step
        return out

    def _scan_regions(self, pid, regions, track_cmd=False):
        """扫指定区域，返回新帧（按（进程, 地址, 内容哈希）去重）。"""
        handle = self.backend.open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        found = []
        hot = self.hot_regions.setdefault(pid, {})
        cmd_map = self.cmd_regions.setdefault(pid, {}) if track_cmd else None
        try:
            for base, size in regions:
                data = self.backend.read_region(handle, base, size)
                if not data:
                    continue
                self.stats["regions"] += 1
                self.stats["bytes"] += len(data)
                if cmd_map is not None and b"_cmd" in data:
                    cmd_map[base] = size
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

    def _raw_regions(self, pid):
        """列出进程的全部可读可写原始区域。"""
        handle = self.backend.open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        try:
            return list(self.backend.iter_readable_regions(handle))
        finally:
            self.backend.close_handle(handle)

    def _all_regions(self, pid):
        """列出进程的全部可写扫描块（超过 max_region_mb 的大堆段按 16MB 重叠分块，不再直接丢弃）。"""
        raw = self._raw_regions(pid)
        if not raw:
            return []
        return self._chunk_regions(raw, allow_large=False)

    def _take_budget(self, items, cursor_map, pid, budget_bytes):
        """按字节预算从列表里循环取一段滑动窗口，确保大进程不卡顿且逐步覆盖全部堆块。"""
        if not items or budget_bytes <= 0:
            return []
        total = len(items)
        idx = cursor_map.get(pid, 0) % total
        picked = []
        used = 0
        count = 0
        while count < total and (used < budget_bytes or not picked):
            chunk = items[idx]
            picked.append(chunk)
            used += int(chunk[1])
            idx = (idx + 1) % total
            count += 1
        cursor_map[pid] = idx
        return picked

    def _large_root_regions(self, pid, full=False):
        """为大型根进程（如 5GB Air奥奇）规划本轮要扫的区域切片。"""
        hot = self.hot_regions.get(pid) or {}
        cmd_map = self.cmd_regions.get(pid) or {}
        selected = []
        seen = set()

        def _add(chunk_list):
            for chunk in chunk_list:
                if chunk[0] not in seen:
                    seen.add(chunk[0])
                    selected.append(chunk)

        # 一级热点（命中过 16_24_* / 16_6_* 的块）：每拍必扫
        _add(sorted(hot.items()))
        if not full:
            if not selected and cmd_map:
                _add(self._take_budget(sorted(cmd_map.items()), self._cmd_cursor, pid,
                                       LARGE_ROOT_CMD_BUDGET // 4))
            return selected

        # full=True：优先扫新分配的堆段 + 轮扫二级 _cmd 堆块 + 轮扫一小段冷区
        raw = self._raw_regions(pid)
        known = self._known_regions.setdefault(pid, set())
        new_raw = [item for item in raw if item not in known]
        if new_raw:
            known.update(new_raw)
            new_chunks = self._chunk_regions(new_raw, allow_large=False)
            used = 0
            for chunk in new_chunks:
                if used >= LARGE_ROOT_NEW_BUDGET and selected:
                    break
                _add([chunk])
                used += int(chunk[1])

        cmd_candidates = [item for item in sorted(cmd_map.items()) if item[0] not in seen]
        _add(self._take_budget(cmd_candidates, self._cmd_cursor, pid, LARGE_ROOT_CMD_BUDGET))

        all_chunks = self._chunk_regions(raw, allow_large=False)
        cold_candidates = [item for item in all_chunks if item[0] not in seen and item[0] not in cmd_map]
        _add(self._take_budget(cold_candidates, self._cold_cursor, pid, LARGE_ROOT_COLD_BUDGET))
        return selected

    def scan_process_full(self, pid):
        """完整扫一个进程的全部可写区域（超大进程兜底 / 预热用，大堆段按块切分）。"""
        raw = self._raw_regions(pid)
        if not raw:
            return []
        self._known_regions.setdefault(pid, set()).update(raw)
        chunks = self._chunk_regions(raw, allow_large=True)
        return self._scan_regions(pid, chunks, track_cmd=(pid in self.large_root_pids))

    def scan_once(self, full=False):
        """扫一轮，返回新帧列表。

        - ``full=False``：小进程扫热点区域（预热后无热点的小子进程等到 full 再扫，避免空转 WebView2）；
          大型根进程扫一级热点；显式超大进程只扫热点；
        - ``full=True``：增量发现新子进程，小进程全量分块扫可写区域；大型根进程按预算扫新堆段与
          ``_cmd`` 堆块；显式超大进程若已学到热点仍只扫热点，若尚无热点则扫 ``_all_regions`` 学习。
        """
        if full:
            self._refresh_pids()
        new_items = []
        for pid in self.pids:
            hot = self.hot_regions.get(pid)
            if pid in self.large_root_pids:
                regions = self._large_root_regions(pid, full=full)
                if regions:
                    new_items.extend(self._scan_regions(pid, regions, track_cmd=True))
                continue
            if pid in self.hot_only_pids:
                if hot:
                    regions = sorted(hot.items())
                elif full:
                    regions = self._all_regions(pid)
                else:
                    continue
            elif full:
                regions = self._all_regions(pid)
            elif hot:
                regions = sorted(hot.items())
            elif not self._warmed_up:
                regions = self._all_regions(pid)
            else:
                continue
            new_items.extend(self._scan_regions(pid, regions))
        self.stats["scans"] += 1
        self.stats["frames"] += len(new_items)
        return new_items

    def warmup(self):
        """把内存里已有的旧帧登记为「见过」，并学习热点区域；返回旧帧条数。

        必须先调一次再 ``start()``，否则开场时内存里的旧帧都会被当成新响应吐出来。
        """
        old = []
        for pid in self.pids:
            if pid in self.hot_only_pids:
                # 超大进程 / 大型根进程只做一次分块全扫，避免先 scan_once 再 scan_process_full 扫两遍
                old.extend(self.scan_process_full(pid))
            else:
                old.extend(self._scan_regions(pid, self._all_regions(pid)))
        self.stats["scans"] += 1
        self.stats["frames"] += len(old)
        self._warmed_up = True
        self._last_full_scan = self.clock()
        if old and self.log:
            counts = {}
            for item in old:
                counts[item["command"]] = counts.get(item["command"], 0) + 1
            self.log("    内存预热：已存在的旧帧 %d 条（%s），不计入本次" % (len(old), counts))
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
