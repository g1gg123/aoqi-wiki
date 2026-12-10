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
import re
import struct
import sys
import threading
import time
from collections import OrderedDict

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

# 「我方阵型」类命令（2026-11-29 从客户端 SWF 的 ABC 常量池直接解出，见
# docs/research/2026-11-29-我方进攻阵型自动采集与真实PVP校准.md §1）：
#   2_2_10 = FormationClient.cmdLoadFormationInfos（PJXExtension 扩展：加载阵型信息，
#            下行由 FormationService.onLoadFormationInfos 处理，响应顶层含 fis/cfid/fl/…）
#   16_5_0 = FormationService.CmdGetDefend（formation 扩展：取我方守阵）
#
# **实证状态**：这两条在 capture/ 的 7 份 pcapng 与 output/ 的 2573 份 json/pcap 里
# 都出现 0 次（请求与响应都没有），形状只从 ABC 字节码读出，**未实机复验**；
# 因此 tools/air_pvp_export.py 对它们产生的我方阵型码一律 protocol_verified=false，
# 且只有「按出战单位核验逐格一致」时才会绑定到战报上。
# 16_6_0（排位主信息，已在 WATCH_COMMANDS 里）确实带一份我方守阵 dinfo.p.cf，
# 但那是**守阵**不是进攻阵型，所以不放进本表，也不能当进攻阵型码用。
PVP_OWN_FORMATION_COMMANDS = ("2_2_10", "16_5_0")

# 战报基准导出的完整命令表（只读常量；不改变 WATCH_COMMANDS 本身）。
PVP_BENCHMARK_COMMANDS = WATCH_COMMANDS + PVP_BATTLE_REVIEW_COMMANDS + PVP_OWN_FORMATION_COMMANDS

# 背包与仓库精灵内存自动同步专用命令表（2026-12-10 方案 C）：只搜本人账号的
# 背包列表（2_1_10）、仓库精灵详情（2_1_R）和仓库列表（2_1_S）。
# **严禁**把这三条塞进 WATCH_COMMANDS——WATCH_COMMANDS 是实时对手既有口径，
# 成员与顺序有测试精确断言；本表只经 MemoryFrameCollector(commands=ROSTER_COMMANDS) 启用。
ROSTER_COMMANDS = ("2_1_10", "2_1_R", "2_1_S")

# 单帧消息体上限（超过就不是帧，别拿去解码）。
MAX_BODY = 2 * 1024 * 1024
# 大堆段分块读取参数（Air奥奇 Ruffle/Rust 堆段常为 20~200MB，按 16MB 重叠分块避免 OOM 与漏帧）。
DEFAULT_CHUNK_BYTES = 16 * 1024 * 1024
DEFAULT_CHUNK_OVERLAP = 65536
# 历史常量：旧实现在 _chunk_regions 里用「超过 512MB 就整块丢弃」来防 OOM。
# 2026-11-26 实机取证（PID 41292）证明这会造成永久盲区（实测存在过 1226MB 的
# PRIVATE/RW 堆段，里面 b"_cmd" 命中 11 次），所以现在只保留常量定义（外部可能引用），
# 不再用于丢弃：任何大于分块上限的区域一律按 16MB 重叠分块扫。
MAX_SINGLE_REGION_BYTES = 512 * 1024 * 1024
# 大型根进程（如 5GB Air奥奇）每轮 full 扫描的增量预算。
# 2026-11-26 实测：扫描算法提速 8× 后（单趟前缀扫描 + 正则定位帧头），
# 整个含 b"_cmd" 的 AMF3 堆集合约 866MB，一轮约 0.6 秒即可全覆盖。
LARGE_ROOT_NEW_BUDGET = 256 * 1024 * 1024
LARGE_ROOT_CMD_BUDGET = 1024 * 1024 * 1024
LARGE_ROOT_COLD_BUDGET = 256 * 1024 * 1024
# 温热区（命中过关注命令串、但还没解出帧的堆块）每拍轮扫预算。
# 实机取证：16_6_11 / 16_6_10 释放后对象头被覆盖，帧还在块里但旧逻辑解不出，
# 这些块永远进不了 hot（hot 只在解出帧时登记），只能等几十秒的冷区轮转 —— 匹配/查看守阵
# 的黄金窗口早就过了。温热区让它们回到 0.5 秒快拍的扫描范围（预算内轮转）。
LARGE_ROOT_WARM_BUDGET = 64 * 1024 * 1024
# 大根进程 fast tick（full=False）里，除了 hot / warm 之外再顺带轮扫的 _cmd 块预算。
# 有了它，新帧的平均发现延迟从「等下一次 full」（~4 秒）压到 ~1 秒。
LARGE_ROOT_FAST_CMD_BUDGET = 256 * 1024 * 1024
# 温热区上限（FIFO）：长期运行也不让块表无限增长。
MAX_WARM_REGIONS = 32
# 温热块连续多少次「解出 0 帧 + undecoded 偏移集合完全没变」就判定为静态常量块并拉黑。
# 实机取证：ABC 常量池里的 ["16_24_F", ...] 数组每轮都命中同样的偏移、永远解不出，
# 却把真正有新帧的块挤出只有 32 个槽的 warm FIFO。
STATIC_WARM_FAIL_LIMIT = 3
# 采集器对 (pid, 地址) 去重的 undecoded 记忆上限：让 stats["undecoded"] 只反映
# 「新出现的」未解出候选，而不是同一静态常量被每轮重复累加（实机曾刷到 27491）。
MAX_UNDECODED_SEEN = 4096
# (pid, 地址) -> 帧内容哈希 的去重表上限（有界 LRU）。长时间挂机时地址表会无限增长：
# 每一条新帧都登记一条，而地址空间会一直换。这里给一个硬上限，命中 move_to_end，
# 超限 popitem(last=False) 淘汰最久没见的条目。
#
# **淘汰语义与代价（如实写明，别当成无痛优化）**：淘汰只影响「去重记忆」，不影响采帧：
#   - 同一 (pid, 地址, 同一内容哈希) 只要没被淘汰，永远只报一次；
#   - 一旦某个 (pid, 地址) 被淘汰，同一地址上**即使内容没变**，下次扫到也会被当成新帧
#     （「以前见过」的证据已经丢了）—— 即 LRU 边界外会重复上报；
#   - 默认 200000 条（每个键是 (int, int) 元组 + 40 字符哈希，量级几十 MB）远大于
#     单次监听里真实出现过的地址数，只有极端长跑或海量假命中才会触到；
#   - 想要零重复就调大上限（或改回无界），代价是内存随挂机时长增长。
MAX_ADDR_SEEN = 200000
# messages FIFO 上限：长时间挂机时 messages 只保留最近 MAX_COLLECTED_MESSAGES 条。
# stop() 的返回形状不变（仍是按发现时间排的帧条目列表），只是列表长度有界。
MAX_COLLECTED_MESSAGES = 20000
# warmup() 期间扫到的旧帧有界保留条数（只留最近的）：上层可用它做「启动瞬间保留最新
# 守阵快照」；warmup() 自身的返回值仍是旧帧总条数（int），签名不变。
MAX_WARM_FRAMES = 400
# 大根进程（Air奥奇）存在时，从未命中的空转子进程（WebView2）每多少个 full 轮巡检一次。
IDLE_CHILD_SCAN_EVERY = 5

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

# 2026-11-26 实机内存取证（PID 41292，5.3GB）：下面三条是旧前缀表漏掉的真实形状。
# `_cmd` 的值排在 p/r 等成员之后，所以判断依据是「`_cmd` 键之后还剩哪些键」，
# 而不是 `_cmd` 之后第一个值（旧逻辑只认 b"\x0a" 开头，导致多键对象全部漏掉）。
#
# 16_6_11 排位赛「匹配成功」推送，唯一携带排位对手 p.cf / p.cl 的下行命令：
#   12 项密封对象：p, isk, rs, score, r, lmt, bi, _cmd, ai, cl, ruid, rn
_BARE_SEALED_AFTER_16_6_11 = b"\x05ai\x05cl\x09ruid\x05rn"
_BARE_SEALED_PREFIXES_16_6_11 = (
    b"\x0a\x81\x43\x01\x03p\x07isk\x05rs\x0bscore\x03r\x07lmt\x05bi\x09",
)
# 16_6_10 排位传说榜：5 项密封对象 isk, s, _cmd, rl, ur（`_cmd` 后还有 rl / ur 两个键）
_BARE_SEALED_AFTER_16_6_10 = b"\x05rl\x05ur"
_BARE_SEALED_PREFIXES_16_6_10 = (
    b"\x0a\x53\x01\x07isk\x03s\x09",
)
# 简短的 r + _cmd 响应（16_6_5 / 16_6_6 / 16_6_7）：`_cmd` 的值是整数而不是对象，
# 旧逻辑不会走补头；这里先试正确的 r + _cmd，避免被 p + _cmd 前缀把 r 错键成 p。
_BARE_SEALED_PREFIXES_R = (
    b"\x0a\x23\x01\x03r\x09",
)

# 通用密封对象头修复用的合法键名（AMF3 密封对象的键都是这种 ASCII 标识符）
_SEALED_KEY_RE = re.compile(rb"[A-Za-z_][A-Za-z0-9_]{0,23}\Z")
# 线头下行帧的「flag + AMF3 首字节」两字节签名：flag ∈ {0,1,2}，标记 ∈ {0x0a, 0x09, 0x03}。
# recover_frame 用它把「向前回溯 16000 次 struct.unpack」换成一次 C 速度正则扫描：
# 实机测得单次恢复从平均 26ms 降到 <0.1ms，语义与旧的逐字节循环完全等价（见 _wire_head_hits）。
_WIRE_HEAD_RE = re.compile(rb"[\x00\x01\x02][\x0a\x09\x03]")
# 单次命中最多花多少次通用补头尝试（慢路径，防止大堆里的假命中拖慢扫描）
_GENERIC_REPAIR_BUDGET = 16

# 自动识别的默认游戏窗口标题（优先级与 tools/arena_rank/win32.py 保持一致，不依赖 tools/）。
DEFAULT_GAME_TITLES = ("My奥奇传说Pro", "Air奥奇传说", "My奥奇")
# 忽略异常/提示/老板键/战斗结算等弹窗窗口类（避免把子弹窗误当游戏主窗口）。
IGNORED_WINDOW_CLASSES = frozenset({"Aoqi.Dialog", "Aoqi.BossKeyDialog", "Aoqi.BattleCompletion"})
# 优先识别的宿主主窗口类（尺寸并列时优先于 Aoqi.Panel 等侧栏窗口）。
PREFERRED_WINDOW_CLASSES = frozenset({"Aoqi.RustHost"})
# 标准游戏客户区尺寸（My 960x560，Air 含顶部 40px 工具栏为 960x600）。
GAME_CLIENT_SIZES = ((960, 560), (960, 600))
# 窗口不可见（老板键/托盘/非交互桌面）时的只读进程名兜底映射（按去空白小写标题匹配）。
_GAME_PROCESS_ALIASES = {
    "my奥奇传说pro": ("my奥奇传说pro.exe",),
    "air奥奇传说": ("air奥奇传说.exe", "airaoqi.exe"),
    "my奥奇": ("my奥奇.exe", "my奥奇传说pro.exe"),
}
# 超过 max_pid_writable_mb 仍应按大根进程保底纳入的宿主可执行文件（含 Air --child 多进程架构）。
_KNOWN_LARGE_HOST_EXES = frozenset({"air奥奇传说.exe", "airaoqi.exe"})


def _compact_text(text):
    """去掉所有空白并转小写，容忍「Air奥奇传说」与「Air 奥奇传说」等空格差异。"""
    return "".join(str(text or "").split()).lower()


def _title_matches(title, pattern):
    """判断窗口标题是否匹配关键字（支持忽略大小写与空白差异）。"""
    if not title or not pattern:
        return False
    if pattern.lower() in title.lower():
        return True
    compact_pattern = _compact_text(pattern)
    return bool(compact_pattern) and compact_pattern in _compact_text(title)


def _process_matches_title(exe_name, pattern):
    """判断进程可执行文件名是否匹配目标游戏标题关键字。"""
    if not exe_name or not pattern:
        return False
    lower_exe = str(exe_name).strip().lower()
    stem = lower_exe[:-4] if lower_exe.endswith(".exe") else lower_exe
    compact_pattern = _compact_text(pattern)
    if not compact_pattern:
        return False
    if compact_pattern in _compact_text(stem):
        return True
    aliases = _GAME_PROCESS_ALIASES.get(compact_pattern)
    return bool(aliases and lower_exe in aliases)


def _select_process_candidate(processes, title_part=None):
    """从进程列表 [(pid, ppid, exe_name)] 中选出最匹配的游戏根进程信息；找不到返回 None。

    Air奥奇传说 2026-12 新版采用「父进程 Air奥奇传说.exe + 子进程 Air奥奇传说.exe --child」
    双进程架构：命中同名进程树时优先返回最顶层父进程，确保后续 list_descendant_pids 覆盖
    整个进程树（父进程 + --child Ruffle 宿主 + WebView2 子进程）。
    """
    if not processes:
        return None
    if isinstance(title_part, str) and title_part.strip():
        patterns = (title_part.strip(),)
    else:
        patterns = default_game_titles()
    children_map = {}
    for pid, ppid, _exe in processes:
        children_map.setdefault(int(ppid), []).append(int(pid))

    def _subtree_size(root):
        seen = set([int(root)])
        stack = [int(root)]
        while stack:
            cur = stack.pop()
            for child in children_map.get(cur, ()):
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
        return len(seen)

    for pattern in patterns:
        matched = [
            (int(pid), int(ppid), str(exe_name))
            for pid, ppid, exe_name in processes
            if _process_matches_title(exe_name, pattern)
        ]
        if not matched:
            continue
        matched_pids = set(pid for pid, _ppid, _exe in matched)
        roots = [item for item in matched if item[1] not in matched_pids] or matched
        roots.sort(key=lambda item: (-_subtree_size(item[0]), item[0]))
        pid, _ppid, exe_name = roots[0]
        title = exe_name[:-4] if exe_name.lower().endswith(".exe") else exe_name
        return {"pid": pid, "title": title, "class_name": ""}
    return None


def default_game_titles():
    """按优先级返回自动识别的游戏窗口标题关键字（可用 AOQI_WINDOW_TITLE 覆盖）。"""
    env_title = os.environ.get("AOQI_WINDOW_TITLE", "").strip()
    if env_title:
        return (env_title,)
    return DEFAULT_GAME_TITLES


def _rank_window_candidate(item):
    """窗口候选排序：标准游戏尺寸优先，其次大窗口（>=900x500），再次宿主主窗口类与短标题。"""
    _hwnd, title, cls, width, height = item
    is_game_size = (width, height) in GAME_CLIENT_SIZES
    is_large = width >= 900 and height >= 500
    is_preferred_class = cls in PREFERRED_WINDOW_CLASSES
    return (0 if is_game_size else 1, 0 if is_large else 1,
            0 if is_preferred_class else 1, len(title))


def _select_window_candidate(windows, title_part=None):
    """从可见窗口列表 [(hwnd, title, class_name, width, height)] 中选出最匹配的游戏窗口。"""
    if isinstance(title_part, str) and title_part.strip():
        patterns = (title_part.strip(),)
    else:
        patterns = default_game_titles()
    for pattern in patterns:
        matches = [
            item for item in windows
            if item[1]
            and _title_matches(item[1], pattern)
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
    MEM_PRIVATE = 0x20000
    MEM_MAPPED = 0x40000
    MEM_IMAGE = 0x1000000
    PAGE_NOACCESS = 0x01
    PAGE_READWRITE = 0x04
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

        class _ProcessEntry32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        self._MemoryBasicInformation = _MemoryBasicInformation
        self._ProcessEntry32W = _ProcessEntry32W
        # 读缓冲是线程局部的：采集线程与 HTTP 线程各自持有，避免跨线程共享互相覆盖
        self._read_local = threading.local()
        self._read_local.buf = None
        self._read_local.view = None
        self._read_local.view_size = 0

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
        kernel32.CloseHandle.restype = wt.BOOL
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        # 64 位 Windows 下以下 API 不声明 restype/argtypes 会把 HANDLE/HWND 截断成 32 位 c_long
        kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        kernel32.Process32FirstW.restype = wt.BOOL
        kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
        kernel32.Process32NextW.restype = wt.BOOL
        kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_ProcessEntry32W)]

        user32 = self.user32
        self._EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        user32.EnumWindows.restype = wt.BOOL
        user32.EnumWindows.argtypes = [self._EnumWindowsProc, wt.LPARAM]
        user32.IsWindowVisible.restype = wt.BOOL
        user32.IsWindowVisible.argtypes = [wt.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextLengthW.argtypes = [wt.HWND]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        user32.GetClientRect.restype = wt.BOOL
        user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        user32.GetWindowThreadProcessId.restype = wt.DWORD
        user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]

    # —— 进程 ——

    def open_process(self, pid):
        """只读打开进程；失败返回 0（调用方按假值处理）。"""
        return self.kernel32.OpenProcess(
            self.PROCESS_QUERY_INFORMATION | self.PROCESS_VM_READ, False, int(pid))

    def close_handle(self, handle):
        if handle:
            self.kernel32.CloseHandle(handle)

    def list_processes(self):
        """返回系统进程列表 [(pid, ppid, exe_name), ...]（Unicode ToolHelp 快照，只读）。"""
        if not hasattr(self, "kernel32") or not hasattr(self, "_ProcessEntry32W"):
            return []
        ct = self.ctypes
        kernel32 = self.kernel32
        TH32CS_SNAPPROCESS = 0x00000002

        snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            return []
        entry = self._ProcessEntry32W()
        entry.dwSize = ct.sizeof(self._ProcessEntry32W)
        items = []
        try:
            if kernel32.Process32FirstW(snapshot, ct.byref(entry)):
                while True:
                    items.append((int(entry.th32ProcessID),
                                  int(entry.th32ParentProcessID),
                                  str(entry.szExeFile or "")))
                    if not kernel32.Process32NextW(snapshot, ct.byref(entry)):
                        break
        finally:
            kernel32.CloseHandle(snapshot)
        return items

    def process_names(self):
        """返回 {pid: exe_name} 映射（供同镜像 --child 宿主进程识别）。"""
        return dict((pid, exe_name) for pid, _ppid, exe_name in self.list_processes())

    def list_descendant_pids(self, root_pid):
        """返回 root_pid 及其全部子孙进程 PID（ToolHelp 快照，不需要管理员）。"""
        children = {}
        for pid, ppid, _exe in self.list_processes():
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

    def _enum_visible_windows(self):
        """枚举可见顶层窗口：[(hwnd, 标题, 类名, 客户区宽, 客户区高)]（严格只读）。"""
        ct = self.ctypes
        wt = self.wt
        user32 = self.user32
        windows = []
        EnumWindowsProc = self._EnumWindowsProc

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
        """按窗口标题找游戏窗口信息（缺省自动识别 My/Air 奥奇）；找不到时按进程名兜底。"""
        selected = _select_window_candidate(self._enum_visible_windows(), title_part=title_part)
        if selected is not None:
            hwnd, title, class_name, _width, _height = selected
            pid = self._window_pid(hwnd)
            if pid:
                return {"pid": pid, "title": title, "class_name": class_name}
        return _select_process_candidate(self.list_processes(), title_part=title_part)

    def find_window_pid(self, title_part=None):
        """按窗口标题找游戏进程 PID（缺省自动识别 My/Air 奥奇）；找不到返回 None。"""
        info = self.find_window(title_part)
        return info["pid"] if info else None

    # —— 内存 ——

    def iter_readable_regions(self, handle, writable_only=True, private_only=True):
        """产出 (基址, 大小)：默认只给「已提交 + 私有 + PAGE_READWRITE + 无保护/无 GUARD」的堆区。

        2026-11-26 实机取证（PID 41292，1297 个可写区域 / 6659MB）：真实 AMF3 下行帧
        **全部**落在 MEM_PRIVATE + PAGE_READWRITE 的私有堆里（47/47 命中），而
        MEM_IMAGE / MEM_MAPPED / WRITECOPY 的可写区只占 57MB，却贡献了 54% 的
        b"16_" 假命中（4100/7570）且真帧 0 条 —— 所以默认把这三类整类排除。

        private_only=False 退回旧的「所有可写区」语义（My奥奇 CEF / 单测兼容）。
        """
        ct = self.ctypes
        address = 0
        info = self._MemoryBasicInformation()
        while self.kernel32.VirtualQueryEx(handle, ct.c_void_p(address), ct.byref(info),
                                           ct.sizeof(info)):
            size = int(info.RegionSize or 0)
            if info.State == self.MEM_COMMIT and size and not (
                    info.Protect & (self.PAGE_NOACCESS | self.PAGE_GUARD)):
                writable = (not writable_only
                            or (info.Protect & 0xFF) in self.WRITABLE_PROTECTS)
                private = (not private_only
                           or (int(info.Type or 0) == self.MEM_PRIVATE
                               and (info.Protect & 0xFF) == self.PAGE_READWRITE))
                if writable and private:
                    yield int(info.BaseAddress or 0), size
            if not size:
                break
            address += size
            if address > self.MAX_USER_ADDRESS:
                break

    def read_region(self, handle, base, size):
        """只读读一段内存；读失败返回 None（读到的字节数可能少于请求值）。

        复用线程局部 bytearray：(ctypes.c_char * size).from_buffer(buf) 让内核直接写进
        这块内存，省掉旧实现 create_string_buffer 分配 + buffer.raw[:n] 整块拷贝的两份开销。
        实机 1402MB 基准：191.8 MB/s → 209.1 MB/s（+9%），且不再每块新建缓冲。
        """
        ct = self.ctypes
        size = int(size)
        if size <= 0:
            return None
        local = self._read_local
        # 新线程首次访问 threading.local() 时没有在 __init__ 线程里赋过的属性，必须用 getattr 兜底
        buf = getattr(local, "buf", None)
        if buf is None or len(buf) < size:
            # 按 1MB 粒度向上取整，避免「16MB 块 / 4KB 块」交替时反复重建缓冲
            grow = size + (1048576 - size % 1048576) % 1048576
            local.buf = bytearray(grow)
            buf = local.buf
            local.view = None
            local.view_size = 0
        # 「本次请求长度」必须与视图长度一致：ReadProcessMemory 会按视图长度读，
        # 若沿用上一块 16MB 的视图去读 4KB 区域，内核会直接失败（静默漏块）。
        if getattr(local, "view", None) is None or getattr(local, "view_size", 0) != size:
            local.view = (ct.c_char * size).from_buffer(buf)
            local.view_size = size
        read = ct.c_size_t(0)
        if not self.kernel32.ReadProcessMemory(handle, ct.c_void_p(int(base)), local.view,
                                               size, ct.byref(read)):
            return None
        return bytes(memoryview(buf)[:read.value])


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


def _wire_head_hits(buffer, start, max_header, hit_index):
    """返回所有「可能是线头帧头」的 header 偏移（倒序，从近到远）。

    判定完全复刻旧 recover_frame 的逐字节循环：header ∈ [start, hit_index - 5]，
    且 buffer[header + 4] ∈ {0, 1, 2}、buffer[header + 5] ∈ {0x0a, 0x09, 0x03}。
    用 _WIRE_HEAD_RE（"[\\x00\\x01\\x02][\\x0a\\x09\\x03]"）在
    [max(1, start) + 4, hit_index + 1] 上一次 finditer 扫出来：正则命中位置 p 即
    flag 位置 p = header + 4，所以 header = p - 4，天然落在旧循环的取值域内。
    start == 0 时旧循环还会试 header == 0（此时不校验 flag 字节，只看 buffer[5]），
    这里单独补查，保证 100% 语义等价（My奥奇线头帧与全部单测都走这条）。
    """
    offsets = []
    if max_header < start:
        return offsets
    lo = max(1, start) + 4
    hi = hit_index + 1
    if hi > lo:
        for match in _WIRE_HEAD_RE.finditer(buffer, lo, hi):
            offsets.append(match.start() - 4)
    offsets.reverse()
    if start <= 0 <= max_header and len(buffer) > 5 and buffer[5] in (0x0a, 0x09, 0x03):
        offsets.append(0)
    return offsets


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
    max_header = hit_index - 5
    if max_header < start:
        return None
    # 帧头 = 4 字节大端长度 + 1 字节 flag，所以 (flag, AMF3 首字节) 必然落在
    # header+4 / header+5，即「命中位置前 9 字节」到「命中位置前 1 字节」之间。
    # 用预编译正则一次找出全部候选（C 速度），再倒序逐个校验；语义与旧的
    # for header in range(hit-5, start-1, -1) 完全等价，只是把 16000 次 Python
    # struct.unpack 换成一次正则扫描：实机单次恢复 26ms → <0.1ms。
    hits = _wire_head_hits(buffer, start, max_header, hit_index)
    for header in hits:
        length = struct.unpack_from(">I", buffer, header)[0]
        if not 17 <= length <= max_body:
            continue
        body_start = header + 5
        body_end = header + 4 + length
        if body_end <= hit_index or body_end > len(buffer):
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


def _u29_bytes(value):
    """把 0 ~ 2^29-1 编码成 AMF3 U29 字节（与 `amf3._Reader.u29` 对称）。"""
    if value < 0x80:
        return bytes([value])
    if value < 0x4000:
        return bytes([0x80 | (value >> 7), value & 0x7F])
    if value < 0x200000:
        return bytes([0x80 | (value >> 14), 0x80 | ((value >> 7) & 0x7F), value & 0x7F])
    return bytes([0x80 | ((value >> 22) & 0x7F), 0x80 | ((value >> 15) & 0x7F),
                  0x80 | ((value >> 8) & 0x7F), value & 0xFF])


def _encode_sealed_key(name):
    """密封对象的键：U29S 长度 + ASCII（不含 0x06 类型标记）。"""
    raw = name.encode("ascii")
    return bytes([(len(raw) << 1) | 1]) + raw


def _read_sealed_key_before(buffer, end):
    """end = 某键结束后的位置；向前解析紧邻的密封键，返回 (start, name) 或 None。"""
    for length in range(1, 25):
        start = end - length - 1
        if start < 0:
            break
        if buffer[start] != ((length << 1) | 1):
            continue
        name = buffer[start + 1:end]
        if _SEALED_KEY_RE.match(name):
            return start, name.decode("ascii")
    return None


def _sealed_keys_before(buffer, cmd_pos):
    """从 `_cmd` 键向前回溯连续的密封键；返回 [(start, name)]，近的在前（含 `_cmd`）。"""
    keys = []
    end = cmd_pos + 4                      # `_cmd` 键结束位置
    while len(keys) < 24:
        found = _read_sealed_key_before(buffer, end)
        if found is None:
            break
        keys.append(found)
        end = found[0]
    return keys


def _sealed_keys_after(buffer, cmd_pos):
    """`_cmd` 键之后、值区之前的连续密封键（16_6_11 的 ai/cl/ruid/rn、16_6_10 的 rl/ur…）。"""
    names = []
    pos = cmd_pos + 4
    size = len(buffer)
    while len(names) < 24:
        if pos >= size:
            break
        header = buffer[pos]
        if not (header & 1):          # 键长度字节一定是奇数；偶数就是值区了
            break
        length = header >> 1
        if not 1 <= length <= 24 or pos + 1 + length > size:
            break
        name = buffer[pos + 1:pos + 1 + length]
        if not _SEALED_KEY_RE.match(name):
            break
        names.append(name.decode("ascii"))
        pos += 1 + length
    return names


def _recover_generic_sealed_head(buffer, cmd_pos, hit_index, expected_cmd, tail_end,
                                 max_body, budget):
    """通用密封对象头修复（慢路径兜底）。

    实机 Air 的 AMF3 密封对象布局是 ``0a <u29> 01 key... value...``；ByteArray 释放后
    分配器覆盖最前面的 2~8 字节，可能吃掉 ``0a <u29>``、``01`` 甚至首个键。这里从 `_cmd`
    键向前回溯存活键、向后跳过值区前的键，重建对象头并用 `_try_decode_bare_at()` 严格校验
    （`_cmd` 相同、且 consumed 必须越过命令串位置）。``budget`` 是单元素列表，用于跨多次
    尝试共享「单命中最多 16 次」的预算，防止大堆里的假命中拖慢扫描。
    """
    # 防误报 1：真实消息里 `_cmd` 前面至少还有一个成员值（p / r / isk…），
    # 键到命令串的距离至少 7 字节（4 键 + 1 值 + 0x06 + 长度）。只有 `_cmd` 键
    # 紧贴命令串的垃圾块（长度 6）直接拒绝。
    if hit_index - cmd_pos < 7:
        return None
    back = _sealed_keys_before(buffer, cmd_pos)
    if not back:
        return None
    forward = _sealed_keys_after(buffer, cmd_pos)
    names_back = [name for _start, name in reversed(back)]       # 对象头方向 → _cmd
    first_start = back[-1][0]
    slice_end = min(tail_end, cmd_pos + int(max_body))

    # 情形 A：空类名 0x01 还在 → 只补 `0a <u29(N<<4|3)>`
    if first_start >= 1 and buffer[first_start - 1] == 0x01:
        body_start = first_start - 1
        body = buffer[body_start:slice_end]
        base_count = len(names_back) + len(forward)
        for extra in (0, 1, -1, 2):
            if budget[0] <= 0:
                return None
            total = base_count + extra
            # 防误报 2：真实消息至少两个成员，且总成员数不能少于已回溯到的前段键数（含 `_cmd`）
            if total < 2 or total < len(names_back) or total > 63:
                continue
            budget[0] -= 1
            head = b"\x0a" + _u29_bytes((total << 4) | 0x03)
            recovered = _try_decode_bare_at(
                head + body, len(head) + (hit_index - body_start), expected_cmd)
            if recovered is not None:
                return recovered
        return None

    # 情形 B：0x01 也被覆盖 → 补 `0a <u29> 01` + 丢失的首部键（实机常见的几种）
    body = buffer[first_start:slice_end]
    base_count = len(names_back) + len(forward)
    for missing in ((), ("p",), ("r",), ("p", "isk"), ("isk",), ("p", "r"), ("r", "p")):
        for extra in (0, 1):
            if budget[0] <= 0:
                return None
            total = base_count + len(missing) + extra
            if total < 2 or total > 63:
                continue
            budget[0] -= 1
            head = (b"\x0a" + _u29_bytes((total << 4) | 0x03) + b"\x01"
                    + b"".join(_encode_sealed_key(name) for name in missing))
            recovered = _try_decode_bare_at(
                head + body, len(head) + (hit_index - first_start), expected_cmd)
            if recovered is not None:
                return recovered
    return None


def recover_bare_frame(buffer, hit_index, window=65536, max_body=MAX_BODY):
    """从无 5 字节帧头的 Ruffle ByteArray 内存里恢复下行 AMF3 帧，返回规范帧字节或 None。

    Air奥奇传说（Aoqi.RustHost + Ruffle）把不含 5 字节帧头的裸 AMF3 消息体读入临时
    ByteArray 解码后即释放：
    1. 尚未释放时，从 ``_cmd`` 键前 160 字节内的 ``0x0a`` 起点直接解码完整裸 AMF3；
    2. 刚释放时，Windows 堆 / mimalloc 空闲链表会覆盖前 2~8 字节（恰好盖住顶层对象头，
       但 ``_cmd`` 及之后的 ``p`` 完整保留），按实机已知形状补回特殊头：
       ``{p, r, _cmd}`` / ``{p, r, _cmd, bi}`` / ``{p, _cmd}`` / ``{r, p, _cmd}`` /
       ``{r, _cmd}`` / 16_6_11（12 项）/ 16_6_10（5 项）/ 16_6_0 专用头；
    3. 形状不在已知表里时走 ``_recover_generic_sealed_head()``：从 ``_cmd`` 键向前
       回溯存活键、向后跳过值区前的键，重建 ``0a <u29> 01 keys...`` 并用
       ``amf3_decode`` 严格校验（``_cmd`` 相同、consumed 越过命令串位置）。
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
    # 通用补头是慢路径：整个命中共享一份小预算（见 `_GENERIC_REPAIR_BUDGET`）
    generic_budget = [_GENERIC_REPAIR_BUDGET]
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

        # 路径 B：被堆分配器覆盖前 2~8 字节后的密封对象头恢复。
        # 判断依据是「`_cmd` 键之后还剩哪些键」：`_cmd` 的值排在 p/r 等成员之后，
        # 所以 16_6_11 / 16_6_10 的 after 不是 b"\x0a" 开头，旧逻辑永远匹配不到。
        after = buffer[cmd_pos + 4:cmd_pos + 64]
        prefixes = []
        if after.startswith(b"\x05bi\x0a"):
            prefixes.extend(_BARE_SEALED_PREFIXES_BI)
        if after.startswith(_BARE_SEALED_AFTER_16_6_11) or expected_cmd == b"16_6_11":
            prefixes.extend(_BARE_SEALED_PREFIXES_16_6_11)
        if after.startswith(_BARE_SEALED_AFTER_16_6_10) or expected_cmd == b"16_6_10":
            prefixes.extend(_BARE_SEALED_PREFIXES_16_6_10)
        if after.startswith(b"\x0a"):
            prefixes.extend(_BARE_SEALED_PREFIXES_OBJ)
        elif not prefixes:
            # `_cmd` 的值不是对象（16_6_5/6/7 是整数 r）：先试正确的 {r, _cmd}，
            # 再退回旧的通用形状，保持 16_24_F / 16_6_2 的既有行为不变。
            prefixes.extend(_BARE_SEALED_PREFIXES_R)
            prefixes.extend(_BARE_SEALED_PREFIXES_OBJ)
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

        # 路径 C：通用密封对象头修复（只在 A / B / 16_6_0 都失败后跑）。
        # 每个 `_cmd` 出现位置单独限额（6 次），整个命中共享 16 次总预算：
        # 大消息里 p 内部可能还嵌着别的 `_cmd`（玩家名片等），不能让它们一次吃光。
        if generic_budget[0] > 0 and 0 <= hit_index - cmd_pos <= 65536:
            local_budget = [min(generic_budget[0], 6)]
            granted = local_budget[0]
            recovered = _recover_generic_sealed_head(
                buffer, cmd_pos, hit_index, expected_cmd, tail_end, max_body, local_budget)
            generic_budget[0] -= granted - local_budget[0]
            if recovered is not None:
                return recovered
    return None


def scan_buffer_stats(buffer, patterns, decode_fn=None, max_frames=400):
    """扫描一个内存片段，返回 ``(帧列表, 统计)``。

    帧列表与 ``scan_buffer()`` 逐项相同；统计是
    ``{"pattern_hits": 命中关注命令串的次数, "undecoded": 解帧失败的次数}``，
    供采集器观测「搜到了但解不出」的漏帧（`stats["undecoded"]`）。
    单独调用 ``scan_buffer()`` 的返回值保持不变（只回帧列表），既有调用方零改动。
    """
    pattern_list = _pattern_bytes(patterns)
    stats = {"pattern_hits": 0, "undecoded": 0, "undecoded_offsets": []}
    if not pattern_list:
        return [], stats
    # 公共前缀快速预检（WATCH_COMMANDS 均以 b"16_" 开头）：99%+ 无关堆块只需 1 趟查找。
    # 2026-11-29：命令表混入了不同前缀的我方阵型命令（2_2_10 / 16_5_0），整表的公共前缀
    # 会退化成空串、让快速路径永远失效。所以先按「前 2 个字符」分组，各组分别走快速路径：
    # 语义与把每条 pattern 各扫一遍逐字等价（只是把同一前缀的 pattern 合并成 1 趟 find）。
    if decode_fn is None:
        groups = OrderedDict()
        for pattern in pattern_list:
            groups.setdefault(pattern[:2], []).append(pattern)
        if len(groups) > 1:
            found = []
            for group_prefix, group in groups.items():
                prefix = os.path.commonprefix(group) if len(group) > 1 else b""
                if len(prefix) >= 2:
                    if buffer.find(prefix) < 0:
                        continue
                    items, _info = _scan_buffer_fast(
                        buffer, group, prefix, {"pattern_hits": 0, "undecoded": 0,
                                                "undecoded_offsets": []},
                        max_frames - len(found))
                else:
                    items = []
                    for pattern in group:
                        items.extend(scan_buffer_stats(buffer, (pattern,), max_frames=max_frames)[0])
                found.extend(items)
                if len(found) >= max_frames:
                    break
            return found[:max_frames], stats
    prefix = os.path.commonprefix(pattern_list)
    if len(prefix) >= 2 and buffer.find(prefix) < 0:
        return [], stats
    if len(prefix) >= 2 and decode_fn is None:
        return _scan_buffer_fast(buffer, pattern_list, prefix, stats, max_frames)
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
            stats["pattern_hits"] += 1
            if index in seen_offsets:
                continue
            frame = recover_frame(buffer, index, decode_fn=decode_fn)
            if frame is None and decode_fn is None:
                frame = recover_bare_frame(buffer, index)
            if frame is None:
                stats["undecoded"] += 1
                continue
            seen_offsets.add(index)
            try:
                message = decoder(frame[5:])
            except Exception:  # noqa: BLE001
                stats["undecoded"] += 1
                continue
            found.append({
                "command": str(message.get("_cmd")),
                "offset": index,
                "digest": hashlib.sha1(frame).hexdigest(),
                "frame": frame,
                "message": message,
            })
    return found, stats


def _scan_buffer_fast(buffer, pattern_list, prefix, stats, max_frames):
    """单趟前缀扫描（真实 AMF3 解码路径专用）：命中数从 7500+ 降到约 64。

    2026-11-26 实机取证（PID 41292）：旧实现让 12 条 pattern 各扫一遍 16MB 块，
    6.1GB 全量光 find 就要 10.45~12.18 秒（1.74 ms/MB）；而全部真实 AMF3 帧只有
    47 条合法命中，其余 7500+ 次命中是 ABC 常量池里的纯 ASCII 字符串。

    这里做三件事（仅 decode_fn is None 时启用，单测假解码器走旧路径）：
    1. 只对公共前缀 find 一趟，命中后按「最长匹配优先」认命令名；
    2. 先 O(1) 校验它是不是合法的 AMF3 内联字符串（\\x06 + U29((len<<1)|1)），
       不是（常量池里的 "16_24_F" 之类）直接跳过，不进 undecoded；
    3. 是合法内联字符串才做昂贵恢复：先极速 recover_frame，再 recover_bare_frame。
    """
    decoder = _decode_message
    found = []
    seen_offsets = set()
    # 长度索引：同一长度内最长优先不适用，按给定顺序稳定；不同长度按「最长优先」，
    # 让 16_6_10 / 16_6_11 先于 16_6_1、16_6_25 / 16_6_29 先于 16_6_2 命中。
    by_len = {}
    for pattern in pattern_list:
        by_len.setdefault(len(pattern), []).append(pattern)
    lengths = sorted(by_len, reverse=True)
    shortest = min(lengths)
    size = len(buffer)
    position = 0
    while len(found) < max_frames:
        index = buffer.find(prefix, position)
        if index < 0:
            break
        position = index + 1
        # 公共前缀命中后，先用「最短的 pattern」估一下剩余长度，不够就跳过
        if index + shortest > size:
            continue
        # 定位到紧跟在公共前缀之后的位置，再逐个长度比对（纯 bytes 比较，C 速度）
        tail = index + len(prefix)
        matched = None
        for length in lengths:
            end = index + length
            if end > size:
                continue
            for pattern in by_len[length]:
                if buffer[tail:end] == pattern[len(prefix):]:
                    matched = pattern
                    break
            if matched is not None:
                break
        if matched is None:
            continue
        stats['pattern_hits'] += 1
        if index in seen_offsets:
            continue
        # AMF3 内联字符串值一定是 \\x06 + U29((len<<1)|1) + ASCII；ABC 常量池里的
        # 纯键盘串没有这个 \\x06 头（实机 24/64 次命中就是这一类），直接跳过不进 undecoded。
        # 注意长度要按「真实命令串」的长度算：命中 16_6_2 时它可能是 16_6_29 的前缀
        # （历史行为：靠字节串搜索偶然命中，导出器依赖这一点）。
        if index < 2 or buffer[index - 2] != 0x06:
            continue
        str_header = buffer[index - 1]
        if (str_header & 1) != 1:
            continue
        cmd_len = str_header >> 1
        if not 4 <= cmd_len <= 16 or index + cmd_len > size:
            continue
        frame = recover_frame(buffer, index)
        if frame is None:
            frame = recover_bare_frame(buffer, index)
        if frame is None:
            stats['undecoded'] += 1
            stats['undecoded_offsets'].append(index)
            continue
        seen_offsets.add(index)
        try:
            message = decoder(frame[5:])
        except Exception:  # noqa: BLE001
            stats['undecoded'] += 1
            stats['undecoded_offsets'].append(index)
            continue
        found.append({
            'command': str(message.get('_cmd')),
            'offset': index,
            'digest': hashlib.sha1(frame).hexdigest(),
            'frame': frame,
            'message': message,
        })
    return found, stats

def scan_buffer(buffer, patterns, decode_fn=None, max_frames=400):
    """扫描一个内存片段，返回发现的帧列表 ``[{command, offset, digest, frame, message}]``。

    ``patterns`` 是命令名（str 或 bytes）序列；``offset`` 是命令字符串命中的位置。
    先按标准 5 字节帧头回溯（My奥奇 CEF 缓冲区），回溯不到且使用默认 AMF3 解码器时再尝试
    ``recover_bare_frame``（Air奥奇 Ruffle ByteArray 裸 AMF3 与受损对象头恢复）。
    这里**不按内容去重**：同一个响应在内存里可能有多个副本（甚至地址不同、AMF3 字节不同），
    是否算「新帧」由调用方按（进程, 地址, 内容哈希）判断，见 ``MemoryFrameCollector``。

    返回签名与旧版本一致（只回帧列表）；需要「命中但解不出」的统计时用
    ``scan_buffer_stats()``。
    """
    return scan_buffer_stats(buffer, patterns, decode_fn=decode_fn, max_frames=max_frames)[0]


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
        # 超过 max_pid_writable_mb 但按宿主进程保底纳入的大进程（如 Air奥奇 RustHost 及其 --child）：
        # 采用「一级热点每拍必扫 + 二级 _cmd 堆区滑动轮扫 + 新分配堆区优先扫」策略
        self.large_root_pids = set()
        self.pid_bytes = {}
        self._pid_names = {}
        # (进程, 地址) -> 帧内容哈希：判断该地址是否被新响应覆盖。
        # **有界 LRU**（OrderedDict，上限 MAX_ADDR_SEEN）：长时间挂机时地址表会无限增长，
        # 这里命中 move_to_end、超限 popitem(last=False)。淘汰语义与代价见 MAX_ADDR_SEEN 注释：
        # 被淘汰的地址再次出现时**即使内容没变也算新帧**（去重记忆丢了，宁可重复报也不漏报）。
        self.addr_map = OrderedDict()
        # [(发现时间, 帧条目)]：**有界 FIFO**，只保留最近 MAX_COLLECTED_MESSAGES 条。
        # 用「显式裁剪的 list」而不是 deque：既有调用方（含上层与单测）按 list 语义用
        # `== []` / 下标 / 切片，deque 会让 `messages == []` 变成 False，属于无谓破坏；
        # 裁剪在 `_append_message` 里按批做，代价是每帧一次极小的 memmove（几十微秒级）。
        self.messages = []
        # 预热期间扫到的旧帧**有界保留**（只留最近 MAX_WARM_FRAMES 条），供上层做
        # 「启动瞬间保留最新守阵快照」；warmup() 的返回值仍是旧帧总条数。
        self.warmup_frames = []
        # pid -> {块基址: 块大小}：命中过关注命令的一级热点块
        self.hot_regions = {}
        # pid -> OrderedDict{块基址: 块大小}：命中过关注命令串、但还没解出帧的「温热块」。
        # hot 只在成功解帧时才登记（memlive 老逻辑），而 16_6_11/16_6_10 释放后
        # 对象头被覆盖、旧代码解不出 → 永远进不了 hot，只能等几十秒的冷区轮转；
        # warm 让这些块回到 0.5 秒快拍的扫描范围（有界 FIFO，见 MAX_WARM_REGIONS）。
        self.warm_regions = {}
        self.max_warm_regions = MAX_WARM_REGIONS
        # pid -> set(块基址)：被判定为静态 ABC 常量块的黑名单（连续 STATIC_WARM_FAIL_LIMIT
        # 次「0 帧 + undecoded 偏移完全不变」）。解出任何帧后自动移出并晋升 hot。
        self._static_warm_blacklist = {}
        # pid -> {块基址: (上次 undecoded 偏移元组, 连续失败次数)}
        self._warm_failures = {}
        # (pid, 绝对地址) 有界集合：stats["undecoded"] 只统计新出现的未解出候选
        self._seen_undecoded = OrderedDict()
        # pid -> 温热区滑动轮扫游标
        self._warm_cursor = {}
        # pid -> {块基址: 块大小}：含 `_cmd` 的二级 AMF3 堆块（Air奥奇滑动轮扫用）
        self.cmd_regions = {}
        # 大根进程模式下：full 轮计数与空转子进程的轮询游标（见 `scan_once`）
        self._full_rounds = 0
        self._idle_cursor = 0
        # pid -> set((base, size))：已见过的原始区域（用于立即发现新分配的堆段）
        self._known_regions = {}
        # pid -> 滑动轮扫游标
        self._cmd_cursor = {}
        self._cold_cursor = {}
        self._warmed_up = False
        # frames 是「累计登记过的帧数」，含 warmup 登记的旧帧
        # `undecoded` = 命中关注命令串但没解出帧的次数（观测漏帧）；
        # `warm_regions` = 当前温热块数量。旧键保持原样，新增键只增不改。
        self.stats = {"scans": 0, "frames": 0, "regions": 0, "bytes": 0, "denied": 0,
                      "undecoded": 0, "warm_regions": 0}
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

    def _refresh_pid_names(self):
        """刷新 {pid: exe_name}（后端未实现 process_names 时静默返回空表，兼容单测假后端）。"""
        getter = getattr(self.backend, "process_names", None)
        if not callable(getter):
            return
        try:
            names = getter()
        except Exception:  # noqa: BLE001 - 进程名获取失败只降级
            return
        if isinstance(names, dict):
            self._pid_names = dict((int(k), str(v or "")) for k, v in names.items())

    def _is_game_host_pid(self, pid):
        """判断 pid 是否为应保底纳入大根扫描的游戏宿主进程。

        Air奥奇传说 2026-12 更新引入「父进程 Air奥奇传说.exe (~10MB) + 子进程
        Air奥奇传说.exe --child (>1GB Ruffle 宿主)」双进程架构：当 root_pid 是父进程时，
        同镜像名的 --child 子进程也必须纳入 large_root_pids，否则会被 max_pid_writable_mb
        丢弃，导致实时监听与 PVP 基准导出完全收不到帧。
        """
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
        """量测并登记单个进程：返回 True 表示新加入了扫描列表。

        Air奥奇传说（Aoqi.RustHost + Ruffle，含 2026-12 新版同镜像 --child 子进程）的
        游戏长连接与堆内存可能超过 max_pid_writable_mb；当 max_pid_writable_mb > 0 时，
        对超限的宿主进程（root_pid 及同镜像名子进程）保底纳入 large_root_pids + hot_only_pids，
        避免只扫闲置 WebView2 子进程、漏掉 Ruffle 主进程。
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
        elif self._is_game_host_pid(pid) and self.max_pid_writable_mb > 0:
            if pid not in self.pids:
                self.pids.append(pid)
                self.hot_only_pids.add(pid)
                self.large_root_pids.add(pid)
                return True
        return False

    def _resolve_pids(self):
        """挑出要扫的进程：太大的外部子进程跳过；超大进程与超限宿主进程（含 --child）走热点/滑动扫描。"""
        self.pids = []
        self.hot_only_pids = set()
        self.large_root_pids = set()
        self.pid_bytes = {}
        self._refresh_pid_names()
        for pid in self.backend.list_descendant_pids(self.root_pid):
            self._register_pid(pid)
        if self.pids and self.log:
            detail = ", ".join("%d:%.0fMB" % (pid, self.pid_bytes[pid] / 1048576.0)
                               for pid in self.pid_bytes)
            self.log("    内存采集进程：%s（全部可读进程：%s；超过 %.0fMB 的非宿主子进程跳过）"
                     % (self.pids, detail, self.max_pid_writable_mb))

    def _refresh_pids(self):
        """增量发现新拉起的子进程（例如先在登录页开始监听，登录后才拉起 --child / 子进程）。"""
        added = []
        descendants = self.backend.list_descendant_pids(self.root_pid)
        has_new = any(int(pid) not in self.pid_bytes for pid in descendants)
        if has_new:
            self._refresh_pid_names()
        for pid in descendants:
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
        """把区域拆成不超过分块上限的重叠切片（小区域保持原样，不改变 FakeBackend 的 (base, size)）。

        2026-11-26：不再因为 size > MAX_SINGLE_REGION_BYTES(512MB) 整块丢弃。旧实现让
        Air奥奇里真实存在过的 1226MB PRIVATE/RW 堆段成为**永久盲区**（里面 b"_cmd"
        命中 11 次），现在一律按 16MB 重叠分块扫。allow_large 只为兼容旧调用保留。
        """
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
            offset = 0
            while offset < size:
                length = min(chunk_bytes, size - offset)
                out.append((base + offset, length))
                if offset + length >= size:
                    break
                offset += step
        return out

    def _mark_warm(self, warm, base, size):
        """登记温热块（有命中但解不出）：有界 FIFO，长期运行也不让块表无限增长。"""
        warm[base] = size
        warm.move_to_end(base)
        while len(warm) > self.max_warm_regions:
            warm.popitem(last=False)

    def _warm_count(self):
        """当前温热块总数（对外统计 `stats["warm_regions"]`）。"""
        return sum(len(regions) for regions in self.warm_regions.values())

    def _scan_regions(self, pid, regions, track_cmd=False):
        """扫指定区域，返回新帧（按（进程, 地址, 内容哈希）去重）。

        同时维护三类块：
        - `hot`：真的解出过帧（每拍必扫）；
        - `warm`：出现合法 AMF3 内联字符串候选但这次没解出（对象头被覆盖的
          16_6_11/16_6_10 等），交给 `_large_root_regions(full=False)` 每拍小额轮扫；
        - `cmd`：含 b"_cmd" 的 AMF3 堆块（大根进程模式下按预算轮扫）。

        track_cmd=True（大根进程）时先用 C 速度的 b"_cmd" 探针短路：实机 85% 的可写堆块
        里连一个 `_cmd` 键都没有，任何合法 AMF3 响应帧都不可能落在里面，直接跳过不解码。
        该短路只在 track_cmd=True 时生效，保证小进程 / FakeBackend 单测行为不变。
        """
        handle = self.backend.open_process(pid)
        if not handle:
            self.stats["denied"] += 1
            return []
        found = []
        hot = self.hot_regions.setdefault(pid, {})
        warm = self.warm_regions.setdefault(pid, OrderedDict())
        cmd_map = self.cmd_regions.setdefault(pid, {}) if track_cmd else None
        blacklist = self._static_warm_blacklist.setdefault(pid, set())
        failures = self._warm_failures.setdefault(pid, {})
        try:
            for base, size in regions:
                data = self.backend.read_region(handle, base, size)
                if not data:
                    # 区域已释放/缩小：把失效基址从各张表里剔除，避免死区永久占住
                    # warm 的 32 个槽和每拍预算（实机曾出现「读失败却永远不淘汰」）。
                    self._forget_region(pid, base)
                    continue
                self.stats["regions"] += 1
                self.stats["bytes"] += len(data)
                if cmd_map is not None:
                    has_cmd = b"_cmd" in data
                    if has_cmd:
                        cmd_map[base] = size
                    elif base not in hot:
                        # 没有 `_cmd` 的冷区块不可能含 AMF3 响应帧：直接跳过解码
                        continue
                frames, info = scan_buffer_stats(data, self.patterns)
                self._note_undecoded(pid, base, info)
                if frames:
                    hot[base] = size
                    warm.pop(base, None)          # 已经能解出：不必再当温热块
                    blacklist.discard(base)
                    failures.pop(base, None)
                elif info["pattern_hits"] and base not in hot:
                    if base in blacklist:
                        continue
                    if not info.get("undecoded"):
                        # 命中都在常量池里（没有 \\x06<len> 头），不是候选块
                        continue
                    self._mark_warm(warm, base, size)
                    self._track_static_warm(base, info, warm, blacklist, failures)
                for item in frames:
                    address = base + item.get("offset", 0)
                    digest = item["digest"]
                    key = (pid, address)
                    # 只有「地址没见过」或「同一地址内容变了」才算新帧：
                    # 环形缓冲区会复用地址，旧内容会一直留在内存里。
                    # 有界 LRU（O(1)）：命中时 move_to_end 标记「最近见过」，超限淘汰最久没见的。
                    # 淘汰只丢去重记忆、不丢采帧能力：被淘汰的地址再次出现会被当成新帧（重复上报）。
                    seen = self.addr_map.get(key)
                    if seen == digest:
                        self.addr_map.move_to_end(key)
                        continue
                    self.addr_map[key] = digest
                    self.addr_map.move_to_end(key)
                    while len(self.addr_map) > MAX_ADDR_SEEN:
                        self.addr_map.popitem(last=False)
                    item["pid"] = pid
                    item["address"] = address
                    found.append(item)
        finally:
            self.backend.close_handle(handle)
        return found

    def _forget_region(self, pid, base):
        """把一个已经读不到的基址从 hot / warm / cmd / 黑名单 / 失败计数里全部剔除。"""
        self.hot_regions.get(pid, {}).pop(base, None)
        warm = self.warm_regions.get(pid)
        if warm is not None:
            warm.pop(base, None)
        self.cmd_regions.get(pid, {}).pop(base, None)
        self._static_warm_blacklist.get(pid, set()).discard(base)
        self._warm_failures.get(pid, {}).pop(base, None)

    def _note_undecoded(self, pid, base, info):
        """把「新出现的」未解出合法候选计入 stats["undecoded"]（按 (pid, 地址) 去重）。

        实机取证：同一批 ABC 常量块每轮都命中同样的偏移，旧口径把 6 小时监听刷成
        27491 次 undecoded，完全淹没了真正的新候选。这里只有第一次见到的偏移才计数，
        并用有界 OrderedDict（MAX_UNDECODED_SEEN）防止无限增长。
        """
        offsets = info.get("undecoded_offsets") or ()
        seen = self._seen_undecoded
        added = 0
        for offset in offsets:
            key = (pid, base + int(offset))
            if key in seen:
                seen.move_to_end(key)
                continue
            seen[key] = True
            added += 1
        while len(seen) > MAX_UNDECODED_SEEN:
            seen.popitem(last=False)
        if added:
            self.stats["undecoded"] += added

    def _track_static_warm(self, base, info, warm, blacklist, failures):
        """静态常量块识别：连续 N 次「0 帧 + undecoded 偏移完全不变」就拉黑并移出 warm。

        实机取证（PID 41292）：ABC 常量池里的 ["16_24_F", ...] 数组每轮命中同样的偏移、
        永远解不出，却把只有 32 个槽的 warm FIFO 占满，把真正有新帧的块挤出去 —— 这是
        「重启后依然漏读」的另一半原因。
        """
        offsets = tuple(info.get("undecoded_offsets") or ())
        if not offsets:
            return
        state = failures.get(base)
        if state is not None and state[0] == offsets:
            count = state[1] + 1
        else:
            count = 1
        failures[base] = (offsets, count)
        if count >= STATIC_WARM_FAIL_LIMIT:
            warm.pop(base, None)
            failures.pop(base, None)
            blacklist.add(base)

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
        # 温热区（出现合法 AMF3 候选、但还没解出帧的块）：每拍小额轮扫。
        # 这是 16_6_11 / 16_6_10 的黄金窗口能赶上的关键——它们解不出时进不了 hot，
        # 只靠冷区轮转要几十秒，匹配/查看守阵早就结束了。
        warm = self.warm_regions.get(pid) or {}
        if warm:
            _add(self._take_budget(sorted(warm.items()), self._warm_cursor, pid,
                                   LARGE_ROOT_WARM_BUDGET))
        if not full:
            # 快拍：hot / warm 之外再顺带轮扫一段 _cmd 堆块，把新帧的平均发现延迟
            # 从「等下一次 full」（~2 秒）压到 1 秒以内（实机 866MB 轮一圈约 0.6 秒）。
            if cmd_map:
                rest = [item for item in sorted(cmd_map.items()) if item[0] not in seen]
                if rest:
                    _add(self._take_budget(rest, self._cmd_cursor, pid,
                                           LARGE_ROOT_FAST_CMD_BUDGET))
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
        # 用这一轮真实存在的分块清理已消亡的旧基址（实机有大量「读失败却永远留在表里」
        # 的死区，它们占着 warm 的 32 个槽与每拍预算）。
        self._prune_missing(pid, all_chunks)
        cold_candidates = [item for item in all_chunks if item[0] not in seen and item[0] not in cmd_map]
        _add(self._take_budget(cold_candidates, self._cold_cursor, pid, LARGE_ROOT_COLD_BUDGET))
        return selected

    def _prune_missing(self, pid, chunks):
        """按本轮真实存在的分块基址，清理 hot / warm / cmd / 黑名单里的失效项。"""
        valid = set(base for base, _size in chunks)
        for table in (self.hot_regions.get(pid, {}), self.cmd_regions.get(pid, {})):
            for base in [key for key in table if key not in valid]:
                table.pop(base, None)
        warm = self.warm_regions.get(pid)
        if warm is not None:
            for base in [key for key in warm if key not in valid]:
                warm.pop(base, None)
        blacklist = self._static_warm_blacklist.get(pid)
        if blacklist:
            for base in [key for key in blacklist if key not in valid]:
                blacklist.discard(base)
        failures = self._warm_failures.get(pid)
        if failures:
            for base in [key for key in failures if key not in valid]:
                failures.pop(base, None)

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
          大型根进程扫一级热点 + 温热区小额轮扫；显式超大进程只扫热点；
        - ``full=True``：增量发现新子进程，小进程全量分块扫可写区域；大型根进程按预算扫
          新堆段 / ``_cmd`` 堆块 / 冷区 / 温热区；显式超大进程若已学到热点仍只扫热点，
          若尚无热点则扫 ``_all_regions`` 学习。

        大根进程（Air奥奇）存在时，从未命中的空转子进程（WebView2）不再每轮 full 全扫，
        改成每 ``IDLE_CHILD_SCAN_EVERY`` 个 full 轮巡检一个；``large_root_pids`` 为空时行为不变。
        """
        if full:
            self._refresh_pids()
            self._full_rounds += 1
        new_items = []
        idle_children = []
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
                # 大根进程（Air奥奇）存在时，从未命中的普通子进程（空转 WebView2）
                # 不再每轮 full 全扫：低频巡检，把预算留给热区/温热区/冷区轮转。
                # `large_root_pids` 为空（传统 My奥奇 / 单测 FakeBackend）时行为完全不变。
                if self.large_root_pids and not hot:
                    idle_children.append(pid)
                    continue
                regions = self._all_regions(pid)
            elif hot:
                regions = sorted(hot.items())
            elif not self._warmed_up:
                regions = self._all_regions(pid)
            else:
                continue
            new_items.extend(self._scan_regions(pid, regions))
        # 空转子进程：每 IDLE_CHILD_SCAN_EVERY 个 full 轮巡检一个（轮询，命中后自动恢复正常拍扫）
        if idle_children and self._full_rounds % IDLE_CHILD_SCAN_EVERY == 0:
            pid = idle_children[self._idle_cursor % len(idle_children)]
            self._idle_cursor += 1
            new_items.extend(self._scan_regions(pid, self._all_regions(pid)))
        self.stats["scans"] += 1
        self.stats["frames"] += len(new_items)
        self.stats["warm_regions"] = self._warm_count()
        return new_items

    def warmup(self):
        """把内存里已有的旧帧登记为「见过」，并学习热点区域；返回旧帧条数。

        必须先调一次再 ``start()``，否则开场时内存里的旧帧都会被当成新响应吐出来。

        预热扫到的旧帧会**有界保留**到 ``self.warmup_frames``（普通 list，最多
        ``MAX_WARM_FRAMES`` 条、只留最近的）：上层若想在「刚开始监听」的瞬间就拿到
        现有的最新守阵 / 战报快照（例如先 tick 一次再点游戏按钮），直接读它即可，
        不必再等自己扫一轮。它只是「预热时见到的旧帧」的最近一截，**不是**新帧，
        也不参与 ``stats["frames"]`` 之外的重复统计；返回值仍是旧帧**总条数**（int），
        签名与返回类型保持不变。
        """
        old = []
        for pid in self.pids:
            if pid in self.hot_only_pids:
                # 超大进程 / 大型根进程只做一次分块全扫，避免先 scan_once 再 scan_process_full 扫两遍
                old.extend(self.scan_process_full(pid))
            else:
                old.extend(self._scan_regions(pid, self._all_regions(pid)))
        # 有界保留最近 MAX_WARM_FRAMES 条旧帧：list 切片天然只留尾部，且不会无限增长。
        self.warmup_frames = old[-MAX_WARM_FRAMES:] if MAX_WARM_FRAMES > 0 else []
        self.stats["scans"] += 1
        self.stats["frames"] += len(old)
        self.stats["warm_regions"] = self._warm_count()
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
            # 有界 FIFO：超出上限就从头部裁掉最旧的（切一次 list，均摊 O(1)）。
            overflow = len(self.messages) - MAX_COLLECTED_MESSAGES
            if overflow > 0:
                del self.messages[:overflow]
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
                    # 必须以「扫完的时刻」重新计时：全量扫描可能耗时数秒，
                    # 若用扫描开始前的 now，full_scan_every < 单轮耗时时会永远 full=True，
                    # 0.5 秒的热点快拍被彻底饿死（实机 5GB 进程就是这种情况）。
                    self._last_full_scan = self.clock()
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
