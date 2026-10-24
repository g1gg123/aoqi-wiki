# -*- coding: utf-8 -*-
"""T1：上行的 packetNum / ext_seq 生成器（按 socketserver SWF 字节码逐条翻译，只离线）。

字节码依据（`socketserver~2026031930345358.swf`，可用 `tools/uplink/abc_dump.py` 复现）：
    · `SocketServerClient.genPacketNum`（方法号在 `SocketServerClient.txt` 里）：
        packetNum 初值 255；每次调用时若 == 255 就置 0 并**直接返回 0**（不调 next），
        否则 packetNum = msgSeqGen.next(packetNum, myUserId > 0 ? myUserId : 0)
    · `MsgSeq.next(a, b)`：
        if (a == 0 && this._isFirstTime) { this._isFirstTime = false; return 79; }
        if (!this._hasHashed) { this._hasHashed = true; this._hashSessionId = hash(UserInfo.sessionId); }
        v = a * num1 + b % num2 + this._hashSessionId % num3;      // double 运算，不回绕
        if (v >= 2147483647) return int(v % 1047483647 + num4);
        return int(v);
      `MsgSeq.hash(s)` 是 Java 风格的 h = 31*h + charCodeAt(i)（32 位回绕）。
      num1..num4 由 `SeqLoader`（ShaderJob 跑一段常量像素的程序）异步算出，实测
      num1 = 2、num4 = 1（12 份抓包 647 帧全部吻合）；num2/num3 只是模数，
      实际只影响每会话常量 `const = myUserId % num2 + hash(sessionId) % num3`。
    · 包级函数 `getMyNextSeq(prev)`（方法号 402）：
        base = (prev == 0) ? 72 : (t >= 123216728 ? 816 : (t << 2))
               其中 t = UserInfo.userId % 108 + ((prev >>> 1) & 0x0FFFFFFE)
        随机部分 = 三次 Park-Miller（16807 / 127773 / 2836 / 2147483647）后的
                   (((r2 << 2) + (r1 << 17)) & 0xE0000000) | (r3 & 3)
        返回 base | 随机部分（32 位有符号）。
      该函数第一次被调用时会用包级函数 `___unnamed_2`（方法号 409，`new Date()` 取
      秒 + 毫秒）造一个 64 位值、经 `srand`（方法号 470）写进全局 double（`___unnamed_3`）
      作为 PRNG 种子。也就是说：**随机位来自时间种子**，不能只靠首帧状态预测，
      只能由「已知种子」或「从已观测的若干帧反推状态」得到。详见报告。
"""
import struct

MASK32 = 0xFFFFFFFF
INT32_MAX = 2147483647
AMF3_MAX_INT = (1 << 28) - 1     # Flash 把 >= 2^28 的整数写成 double

# MsgSeq 的乘数/模数。四个常量由 SeqLoader 的 Pixel Bender 核心渲染得到（见
# `tools/uplink/seqloader.py`）：资源里解出 2 / 653 / 471 / 1；num1=2、num4=1 与 12 份抓包
# 647 帧独立反解一致，num2/num3 与登录响应 id + 会话 GUID 算出的每会话常量逐值对得上。
MSGSEQ_NUM1 = 2
MSGSEQ_NUM2 = 653
MSGSEQ_NUM3 = 471
MSGSEQ_NUM4 = 1
MSGSEQ_MOD = 1047483647

# getMyNextSeq 里 Park-Miller 的常量（与包级函数 rand/srand 一致）
PARK_MUL = 16807
PARK_QUOT = 127773
PARK_REM = 2836
PARK_MOD = 2147483647
ZERO_SEED = 123459876

# 首帧规则：packetNum 初值 255，genPacketNum 遇到 255 置 0 并返回 0
PACKET_NUM_INIT = 255
MSGSEQ_FIRST_TIME_RET = 79


def to_int32(v):
    """AS3 int()/convert_i 语义：先截断取整，再对 2^32 取模成有符号 32 位。"""
    v = int(v)
    v &= MASK32
    return v - 0x100000000 if v & 0x80000000 else v


def to_uint32(v):
    """AS3 uint()/convert_u 语义。"""
    return int(v) & MASK32


def java_hash(s):
    """MsgSeq.hash / 包级 getHashCode 的算法：h = 31*h + charCodeAt(i)，32 位回绕。"""
    h = 0
    for ch in s:
        h = to_int32(h * 31 + ord(ch))
    return h


# ------------------------------ packetNum ------------------------------

def next_packet_num(prev, user_id, const, num1=MSGSEQ_NUM1, num4=MSGSEQ_NUM4):
    """`MsgSeq.next(prev, user_id)`（不含首帧特判）。

    `const` = myUserId % num2 + hash(sessionId) % num3，是**每会话常量**；
    其它参数默认取实测值。运算按 double（不回绕），末尾才 ToInt32。
    """
    v = prev * num1 + const
    if v >= INT32_MAX:
        return to_int32(v % MSGSEQ_MOD + num4)
    return to_int32(v)


def next_packet_num_exact(prev, user_id, num2, num3, session_hash,
                          num1=MSGSEQ_NUM1, num4=MSGSEQ_NUM4):
    """完整版：自己算 const（需要 num2/num3 与会话 GUID 的哈希）。"""
    const = (user_id % num2) + (session_hash % num3)
    return next_packet_num(prev, user_id, const, num1, num4)


class PacketNumGenerator(object):
    """`SocketServerClient.genPacketNum` + `MsgSeq` 的状态机（含初值 255 与 79 首帧）。

    * 初值 255：第一次调用返回 0（登录帧）；
    * `MsgSeq._isFirstTime`：紧接 0 的那次调用返回 79（只在**全新会话**里出现一次）；
    * 其余调用走 `next_packet_num`。

    `fresh_session=False`（默认）保留旧行为：不模拟「0 → 79」，只做 255 特判与递推，
    方便从抓包中段的 79/其它值继续往下推。`const` 可以稍后再赋值（全新会话要先等
    登录响应里的用户 id）；到真正需要递推时仍是 None 就抛 `ValueError`。
    """

    def __init__(self, user_id=0, const=0, num1=MSGSEQ_NUM1, num4=MSGSEQ_NUM4,
                 fresh_session=False):
        self.packet_num = PACKET_NUM_INIT
        self.user_id = user_id
        self.const = const
        self.num1 = num1
        self.num4 = num4
        self.first_time = bool(fresh_session)

    def next(self):
        if self.packet_num == PACKET_NUM_INIT:
            self.packet_num = 0
            return 0
        if self.first_time and self.packet_num == 0:
            self.first_time = False
            self.packet_num = MSGSEQ_FIRST_TIME_RET
            return self.packet_num
        if self.const is None:
            raise ValueError("packetNum 递推需要每会话常量 const"
                             "（登录响应里的用户 id + 会话 GUID 的哈希）")
        self.packet_num = next_packet_num(self.packet_num, self.user_id,
                                          self.const, self.num1, self.num4)
        return self.packet_num


def solve_packet_const_detail(packet_nums, num4=MSGSEQ_NUM4):
    """从观测到的 packetNum 序列反解每会话常量 const，并给出**用了哪两帧**。

    返回 (const, i0, i1)：`i0`/`i1` 是参与反解的两次观测在传入序列里的下标
    （留出验证要扣掉它们；首帧规则 `0 → 79` 不参与反解，所以下标会顺延）。

    前两帧即可给候选：非溢出分支 const = a1 - 2*a0；溢出分支
    (2*a0 + const) ∈ [2^31-1, 2^32) 且 ≡ a1 - num4 (mod 1047483647)，
    候选 k ∈ {2, 3}。用后续帧验证挑唯一能对上的那个。
    """
    base_index = 0
    if len(packet_nums) >= 3 and packet_nums[0] == 0 \
            and packet_nums[1] == MSGSEQ_FIRST_TIME_RET:
        # 首帧规则：genPacketNum 首帧 0，第二帧由 MsgSeq._isFirstTime 直接返回 79，
        # 这两帧都不是 MsgSeq.next 的递推结果，反解常量时跳过这条对
        base_index = 1
        packet_nums = packet_nums[1:]
    if len(packet_nums) < 2:
        raise ValueError("至少需要 2 个 packetNum 才能解常量")
    a0, a1 = packet_nums[0], packet_nums[1]
    cands = [to_int32(a1 - MSGSEQ_NUM1 * a0)]
    for k in (2, 3):
        cands.append(k * MSGSEQ_MOD + (a1 - num4) - MSGSEQ_NUM1 * a0)
    best = None
    for c in cands:
        hits = 0
        for a, b in zip(packet_nums, packet_nums[1:]):
            if next_packet_num(a, 0, c) == b:
                hits += 1
        if best is None or hits > best[1]:
            best = (c, hits)
    if best is None or best[1] == 0:
        raise ValueError("无法从观测序列反解 packetNum 常量")
    return best[0], base_index, base_index + 1


def solve_packet_const(packet_nums, num4=MSGSEQ_NUM4):
    """从观测到的 packetNum 序列反解每会话常量 const（只要常量就够时用它）。"""
    return solve_packet_const_detail(packet_nums, num4)[0]


def predict_packet_nums(packet_nums, const):
    """以观测到的第一帧为状态，预测后续每帧的 packetNum。

    覆盖三处规则：packetNum == 255 时下一帧是 0；`MsgSeq._isFirstTime` 使
    next(0) 返回 79（只在会话刚开始时出现一次）；其余走 `next_packet_num`。
    """
    if not packet_nums:
        return []
    out = [packet_nums[0]]
    state = packet_nums[0]
    first_time = (len(packet_nums) > 1 and packet_nums[0] == 0
                  and packet_nums[1] == MSGSEQ_FIRST_TIME_RET)
    for _ in range(len(packet_nums) - 1):
        if state == PACKET_NUM_INIT:
            state = 0
        elif state == 0 and first_time:
            first_time = False
            state = MSGSEQ_FIRST_TIME_RET
        else:
            state = next_packet_num(state, 0, const)
        out.append(state)
    return out


# ------------------------------ ext_seq ------------------------------

def park_miller(state):
    """`F_rand`（方法号 469）：hi/lo 拆分的 Park-Miller，返回 31 位正整数。"""
    x = to_uint32(state)
    hi = x // PARK_QUOT
    lo = x % PARK_QUOT
    t = PARK_MUL * lo - PARK_REM * hi
    if t < 0:
        t += PARK_MOD
    return t


def rand_state_init(seed):
    """`F_rand` 开头：state 为 0 时替换成 123459876。"""
    return ZERO_SEED if to_uint32(seed) == 0 else to_uint32(seed)


class ParkMiller(object):
    """全局 double 状态（`___unnamed_3`）的 Park-Miller 生成器。"""

    def __init__(self, seed=0):
        self.state = rand_state_init(seed)

    def next(self):
        r = park_miller(self.state)
        self.state = r
        return r

    def _next_or_reset(self):
        r = self.next()
        return r if r else park_miller(self.state if self.state else ZERO_SEED)


def ext_seq_base(prev, user_id):
    """`getMyNextSeq` 里与随机无关的那部分（prev != 0 与 prev == 0 两个分支）。"""
    if prev == 0:
        return 72
    t = (user_id % 108) + ((to_uint32(prev) >> 1) & 0x0FFFFFFE)
    if t >= 123216728:
        return 816
    return to_int32((t << 2) & MASK32)


def next_ext_seq(prev, user_id, rng, free_bits=None):
    """`getMyNextSeq(prev)` 的完整实现。

    rng: ParkMiller 实例（全局 PRNG 状态）。返回 (seq, 随机位信息)。
    free_bits: 调试用，给定 5 位随机位时直接用（不做三次 Park-Miller），
               便于在「不知道种子」的情况下验证可预测的非随机位。
    """
    base = ext_seq_base(prev, user_id)
    if free_bits is not None:
        r1 = r2 = 0
        r3 = free_bits & 3
        top = free_bits & 0xE0000000
        return to_int32(base | r3 | top), (r1, r2, r3, top)
    # 三次内联 Park-Miller：状态依次变成 r1、r2、r3
    r1 = rng.next()
    if r1 == 0:
        r1 = park_miller(ZERO_SEED)
    r2 = park_miller(r1)
    if r2 == 0:
        r2 = park_miller(ZERO_SEED)
    r3 = park_miller(r2)
    if r3 == 0:
        r3 = park_miller(ZERO_SEED)
    rng.state = r3
    top = to_int32(to_int32((r2 << 2) + (r1 << 17)) & 0xE0000000)
    return to_int32(base | (r3 & 3) | top), (r1, r2, r3, top)


class ExtSeqGenerator(object):
    """`getMyNextSeq` 的状态机：一条 msgId 链一个 prev，PRNG 全局共享。"""

    def __init__(self, seed=0):
        self.rng = ParkMiller(seed)
        self.prev = {}

    def next(self, msg_id, user_id):
        prev = self.prev.get(msg_id, 0)
        seq, _ = next_ext_seq(prev, user_id, self.rng)
        self.prev[msg_id] = seq
        return seq


def ext_seq_free_bits(seq, prev, user_id):
    """从观测到的 seq 里取出 5 个「随机位」（用于验证/反推 PRNG）。"""
    base = ext_seq_base(prev, user_id)
    return to_uint32(seq) & (MASK32 ^ to_uint32(base)) & 0xE0000003


def ext_seq_base_matches(seq, prev, user_id):
    """观测 seq 的非随机位是否与公式一致（随机位允许任意）。"""
    base = ext_seq_base(prev, user_id)
    return (to_uint32(seq) ^ to_uint32(base)) & ~0xE0000003 & MASK32 == 0


# ------------------------------ 时间种子恢复 ------------------------------

def rng_stream_states(seed, calls):
    """从种子出发，返回每次 `getMyNextSeq` 调用用到的 (r1, r2, r3) 列表。"""
    state = rand_state_init(seed)
    out = []
    for _ in range(calls):
        r1 = park_miller(state)
        if r1 == 0:
            r1 = park_miller(ZERO_SEED)
        r2 = park_miller(r1)
        if r2 == 0:
            r2 = park_miller(ZERO_SEED)
        r3 = park_miller(r2)
        if r3 == 0:
            r3 = park_miller(ZERO_SEED)
        state = r3
        out.append((r1, r2, r3))
    return out


def rng_free_bits(r1, r2, r3):
    """一次调用产生的 5 个随机位（低 2 位 + 高 3 位）。"""
    top = to_int32(to_int32((r2 << 2) + (r1 << 17)) & 0xE0000000)
    return (r3 & 3) | top


def rng_bit_string(seed, calls):
    """把一段流压成 '0'~'3' 字符串（每帧一位），用于对齐观测到的 seq & 3。"""
    return "".join(str(r3 & 3) for _r1, _r2, r3 in rng_stream_states(seed, calls))


def recover_rng_seed(target, seed_lo, seed_hi, calls_max):
    """在 [seed_lo, seed_hi] 的**秒级**种子里，找**所有**能让流包含 target 的位置。

    target 是连续若干次 `getMyNextSeq` 调用的 `seq & 3`（观测值）。
    返回 [(seed, 偏移)]；空列表表示没找到；多项表示样本太短、候选不唯一
    （调用方应再用「已知前值」的帧去筛）。
    """
    hits = []
    n = len(target)
    if n < 3:
        return hits
    for seed in range(seed_lo, seed_hi + 1):
        bits = rng_bit_string(seed, calls_max + n)
        start = 0
        while True:
            pos = bits.find(target, start)
            if pos < 0:
                break
            hits.append((seed, pos))
            start = pos + 1
            if len(hits) > 50000:
                return hits
    return hits


def predict_ext_seq(prev, user_id, rng_state):
    """已知 PRNG 状态时精确预测一次 `getMyNextSeq(prev)`。"""
    r1, r2, r3 = rng_state
    base = ext_seq_base(prev, user_id)
    return to_int32(base | (r3 & 3) | rng_free_bits(r1, r2, r3))



def time_seed_bits(seconds, milliseconds):
    """复刻 `___unnamed_2`：用 `new Date()` 的秒与毫秒造 64 位值，再被 `uint()` 截成
    32 位种子。

    实测（10-19 抓包）：种子的值 = 首次调用 `getMyNextSeq` 那一秒的 Unix 秒
    （见报告 T1 节）；这里保留毫秒参数只是为了能复现「毫秒参与」的推导。
    返回写进 `___unnamed_3` 的初值（未做 0 → 123459876 替换）。
    """
    # 实测：毫秒那一步没在上行链上留下可观测效果（`uint()` 截断后只剩秒），
    # 因此种子就取首次调用时的 Unix 秒。
    _ = milliseconds
    return to_uint32(seconds)


# ------------------------------ AMF3 数值形态 ------------------------------

def ext_seq_amf3_value(seq):
    """`:ext_seq;` 在 AMF3 里怎么写：Flash 对 [0, 2^28-1] 写 int（0x04），
    超出（含负数）写成 double（0x05）。返回应交给编码器的 Python 值。
    """
    seq = to_int32(seq)
    if 0 <= seq <= AMF3_MAX_INT:
        return seq
    return float(seq)
