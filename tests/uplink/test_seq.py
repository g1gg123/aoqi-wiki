# -*- coding: utf-8 -*-
"""`tools/uplink/seq.py` 的单元测试：packetNum / ext_seq 生成规则（全部合成数据）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import seq  # noqa: E402


# ------------------------------ 基础工具 ------------------------------

def test_to_int32_wraps():
    assert seq.to_int32(0xFFFFFFFF) == -1
    assert seq.to_int32(0x80000000) == -2147483648
    assert seq.to_int32(2147483648) == -2147483648


def test_java_hash_matches_31h_plus_char():
    assert seq.java_hash("") == 0
    assert seq.java_hash("a") == 97
    assert seq.java_hash("ab") == 31 * 97 + 98
    # 经典冲突对（Java String.hashCode 的 "Aa" 与 "BB"）
    assert seq.java_hash("Aa") == seq.java_hash("BB") == 2112


def test_park_miller_known_values():
    # Park-Miller 最小标准生成器：seed=1 时第一个数是 16807
    assert seq.park_miller(1) == 16807
    assert seq.park_miller(16807) == 282475249
    # 0 会被替换成 123459876 再算
    assert seq.rand_state_init(0) == 123459876


# ------------------------------ packetNum ------------------------------

def test_first_packet_num_is_zero_then_79():
    gen = seq.PacketNumGenerator()
    assert gen.next() == 0
    # 第二帧走 MsgSeq.next(0, …)，_isFirstTime 返回 79
    assert seq.MSGSEQ_FIRST_TIME_RET == 79


def test_next_packet_num_formula():
    # v = prev*2 + const；未过 2^31-1 时直接取 int
    assert seq.next_packet_num(0, 0, 1) == 1
    assert seq.next_packet_num(79, 0, 444) == 602
    assert seq.next_packet_num(602, 0, 444) == 1648


def test_next_packet_num_overflow_branch_adds_num4():
    # 2*prev + const 超过 2^31-1 时：int(v % 1047483647 + num4)
    prev = 1894155623
    const = 41
    v = 2 * prev + const
    assert v >= 2147483647
    expect = seq.to_int32(v % 1047483647 + 1)
    assert seq.next_packet_num(prev, 0, const) == expect


def test_solve_and_predict_packet_nums():
    const = 444
    nums = [0, 79]
    state = 79
    for _ in range(20):
        state = seq.next_packet_num(state, 0, const)
        nums.append(state)
    assert seq.solve_packet_const(nums) == const
    predicted = seq.predict_packet_nums(nums, const)
    assert predicted == nums


def test_solve_packet_const_handles_overflow_segment():
    const = 403
    nums = [947077791]
    for _ in range(10):
        nums.append(seq.next_packet_num(nums[-1], 0, const))
    assert seq.solve_packet_const(nums) == const
    assert seq.predict_packet_nums(nums, const) == nums


def test_packet_num_255_resets_to_zero():
    gen = seq.PacketNumGenerator(const=0)
    assert gen.next() == 0
    gen.packet_num = 255
    assert gen.next() == 0


def test_predict_handles_255_reset():
    # 取 const=245，前值 5 → 2*5+245 = 255；255 的下一帧按 genPacketNum 规则是 0
    nums = [5, 255, 0, 245]
    predicted = seq.predict_packet_nums(nums, 245)
    assert predicted == nums


# ------------------------------ ext_seq ------------------------------

def test_ext_seq_base_first_call_is_72():
    assert seq.ext_seq_base(0, 34) == 72


def test_ext_seq_base_formula_and_816_branch():
    prev = 3673
    uid = 34
    t = uid + ((prev & 0xFFFFFFFF) >> 1 & 0x0FFFFFFE)
    assert t < 123216728
    assert seq.ext_seq_base(prev, uid) == seq.to_int32(t << 2)
    # 取一个大概率触发 816 分支的前值
    big_prev = 0x70000000
    t2 = uid + ((big_prev & 0xFFFFFFFF) >> 1 & 0x0FFFFFFE)
    assert t2 >= 123216728
    assert seq.ext_seq_base(big_prev, uid) == 816


def test_ext_seq_random_bits_are_five_and_reproducible():
    rng = seq.ParkMiller(12345)
    got = []
    prev = 0
    for _ in range(6):
        value, (r1, r2, r3, top) = seq.next_ext_seq(prev, 34, rng)
        # 低 2 位来自 r3，高 3 位来自 (r2<<2)+(r1<<17)
        assert (value & 3) == (r3 & 3)
        assert seq.to_uint32(value & 0xE0000000) == seq.to_uint32(top)
        got.append(value)
        prev = value
    # 同种子重跑应完全一致
    rng2 = seq.ParkMiller(12345)
    again = []
    prev = 0
    for _ in range(6):
        value, _info = seq.next_ext_seq(prev, 34, rng2)
        again.append(value)
        prev = value
    assert again == got


def test_ext_seq_base_matches_ignores_random_bits():
    rng = seq.ParkMiller(999)
    value, _info = seq.next_ext_seq(123456, 34, rng)
    assert seq.ext_seq_base_matches(value, 123456, 34)
    # 改动随机位后仍认为 base 一致
    assert seq.ext_seq_base_matches(value ^ 0xE0000003, 123456, 34)
    # 改动 base 位则应判为不一致
    assert not seq.ext_seq_base_matches(value ^ 0x00000040, 123456, 34)


def test_free_bits_extraction():
    rng = seq.ParkMiller(7)
    value, _info = seq.next_ext_seq(0, 34, rng)
    bits = seq.ext_seq_free_bits(value, 0, 34)
    assert bits & ~0xE0000003 == 0


def test_rng_stream_and_seed_recovery():
    seed = 1700000000
    bits = seq.rng_bit_string(seed, 40)
    hits = seq.recover_rng_seed(bits[:30], seed - 5, seed + 5, 200)
    assert (seed, 0) in hits
    # 只有一个种子能命中
    seeds = set(s for s, _pos in hits)
    assert seeds == {seed}


def test_predict_ext_seq_matches_generator():
    rng = seq.ParkMiller(2026)
    states = seq.rng_stream_states(2026, 5)
    prev = 1234567
    value, _info = seq.next_ext_seq(prev, 34, rng)
    assert seq.predict_ext_seq(prev, 34, states[0]) == value


def test_ext_seq_amf3_value_switches_to_double():
    assert seq.ext_seq_amf3_value(282) == 282
    assert isinstance(seq.ext_seq_amf3_value(1 << 28), float)
    assert isinstance(seq.ext_seq_amf3_value(-2147483575), float)


def test_time_seed_is_unix_seconds():
    assert seq.time_seed_bits(1792393143, 0) == 1792393143
    assert seq.time_seed_bits(1792393143, 999) == 1792393143
