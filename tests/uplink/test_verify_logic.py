# -*- coding: utf-8 -*-
"""M3 的纯函数部分测试：留出验证的下标口径、成员顺序读取、登录账号派生量。

全部合成数据，不读抓包；登录账号只验证「取出的派生量」，不涉及真实账号。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import amf3           # noqa: E402
import codec          # noqa: E402
import seq            # noqa: E402
import verify_real    # noqa: E402


# ------------------------------ packetNum 留出下标 ------------------------------

def test_solve_packet_const_detail_marks_fitted_indices():
    const = 444
    nums = [555]                      # 抓包从中途开始，首帧只是状态
    for _ in range(8):
        nums.append(seq.next_packet_num(nums[-1], 0, const))
    got, i0, i1 = seq.solve_packet_const_detail(nums)
    assert got == const
    assert (i0, i1) == (0, 1)


def test_solve_packet_const_detail_skips_first_time_pair():
    nums = [0, 79]
    state = 79
    for _ in range(8):
        state = seq.next_packet_num(state, 0, 403)
        nums.append(state)
    got, i0, i1 = seq.solve_packet_const_detail(nums)
    assert got == 403
    # 0 → 79 是 _isFirstTime 的一次性返回，不是 MsgSeq.next 的递推，所以拟合用的是 1、2
    assert (i0, i1) == (1, 2)
    assert seq.solve_packet_const(nums) == got


def test_solve_packet_const_detail_needs_two_frames():
    try:
        seq.solve_packet_const_detail([7])
    except ValueError:
        return
    raise AssertionError("只有 1 帧时应报错")


# ------------------------------ 成员顺序读取 ------------------------------

def test_member_order_reads_real_order():
    payload = codec.build_xt_request(16, "16_24_F", {"p": 1, "t": 2}, 3192,
                                     order=["p", ":ext_seq;", "t"])
    info = codec.parse_payload(payload)
    assert codec.member_order(info["params_plain"]) == ["p", ":ext_seq;", "t"]


def test_member_order_handles_repeated_nested_names():
    params = {"ta": {"id": 1}, "tb": {"id": 1}}
    payload = codec.build_xt_request(126, "126_1", params, 3192)
    info = codec.parse_payload(payload)
    assert codec.member_order(info["params_plain"]) == [":ext_seq;", "ta", "tb"]
    node, _end = amf3.decode(info["params_plain"])
    inner = dict((k[1], v) for k, v in node.items)["ta"]
    assert list(inner.key_names) == ["id"]


# ------------------------------ 登录账号派生量 ------------------------------

def test_login_account_mod108_uses_second_utf():
    # Login body 的 3 个 writeUTF 是：显示名、数字账号、会话 GUID
    strings = ["某个显示名", "12345", "uuid-token"]
    assert verify_real.login_account_mod108(strings) == 12345 % 108


def test_login_account_mod108_rejects_non_numeric():
    assert verify_real.login_account_mod108(["名字", "不是数字", "uuid"]) is None
    assert verify_real.login_account_mod108(["名字"]) is None
    assert verify_real.login_account_mod108(None) is None


def test_login_account_mod108_handles_negative_and_float_like():
    # 只接受纯十进制；带小数点/负号的按「无法解析」处理，避免静默取错值
    assert verify_real.login_account_mod108(["n", "-5", "u"]) is None
    assert verify_real.login_account_mod108(["n", "12.0", "u"]) is None
    assert verify_real.login_account_mod108(["n", "0", "u"]) == 0
