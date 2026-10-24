# -*- coding: utf-8 -*-
"""`tools/uplink/session.py` 的单元测试：全新会话的 packetNum / ext_seq / 登录帧。

全部合成数据：合成的 9 位 user_id、明显是假的会话令牌，与任何真实账号无关。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from uplink import codec, seq, seqloader, session  # noqa: E402

CONSTANTS = seqloader.SeqConstants(2, 653, 471, 1)
FAKE_ZONE = "示例区服"
FAKE_ACCOUNT = "00000000"
FAKE_TOKEN = "00000000-0000-0000-0000-000000000000"
FAKE_UID = 123456789
FIXED_SEED = 1700000000


def make_session(seed=FIXED_SEED):
    return session.FreshSession(CONSTANTS, clock=lambda: seed)


# ------------------------------ 常量与取模 ------------------------------

def test_derive_packet_const_matches_msgseq_formula():
    expect = FAKE_UID % 653 + seq.java_hash(FAKE_TOKEN) % 471
    got = session.derive_packet_const(FAKE_UID, FAKE_TOKEN, 653, 471)
    assert got == expect


def test_as3_mod_uses_truncated_division():
    # AS3/C 的 % 结果符号跟被除数走；Python 的 % 不这样
    assert session.as3_mod(-5, 3) == -2
    assert session.as3_mod(5, 3) == 2
    assert session.as3_mod(-6, 3) == 0
    assert session.as3_mod(0, 471) == 0


def test_derive_packet_const_validates_inputs():
    for args in ((-1, FAKE_TOKEN), (FAKE_UID, ""), (FAKE_UID, None)):
        try:
            session.derive_packet_const(args[0], args[1], 653, 471)
        except session.SessionError:
            continue
        raise AssertionError("非法输入应报错：%r" % (args,))


# ------------------------------ packetNum 状态机 ------------------------------

def test_fresh_session_packet_nums_login_then_79_then_recurrence():
    sess = make_session()
    assert sess.next_packet_num() == 0                    # 登录帧
    assert sess.next_packet_num() == 79                   # MsgSeq._isFirstTime
    const = sess.set_login_result(FAKE_UID, FAKE_TOKEN)
    assert const == session.derive_packet_const(FAKE_UID, FAKE_TOKEN, 653, 471)
    expect_602 = seq.next_packet_num(79, FAKE_UID, const, 2, 1)
    assert sess.next_packet_num() == expect_602
    expect_next = seq.next_packet_num(expect_602, FAKE_UID, const, 2, 1)
    assert sess.next_packet_num() == expect_next


def test_fresh_session_requires_login_result_before_recurrence():
    sess = make_session()
    assert sess.next_packet_num() == 0
    assert sess.next_packet_num() == 79
    try:
        sess.next_packet_num()
    except ValueError as exc:
        assert "常量" in str(exc)
        return
    raise AssertionError("没有登录响应 id 时不应能算第三帧")


def test_login_result_only_once():
    sess = make_session()
    sess.set_login_result(FAKE_UID, FAKE_TOKEN)
    try:
        sess.set_login_result(FAKE_UID, FAKE_TOKEN)
    except session.SessionError:
        return
    raise AssertionError("重复设置登录结果应报错")


def test_packet_num_generator_fresh_session_option():
    gen = seq.PacketNumGenerator(user_id=FAKE_UID, const=321, fresh_session=True)
    assert gen.next() == 0
    assert gen.next() == 79
    assert gen.next() == seq.next_packet_num(79, FAKE_UID, 321)
    # 默认行为不变：没有 79 规则
    old = seq.PacketNumGenerator(user_id=FAKE_UID, const=321)
    assert old.next() == 0
    assert old.next() == seq.next_packet_num(0, FAKE_UID, 321)


# ------------------------------ ext_seq ------------------------------

def test_ext_seq_first_call_base_is_72_and_seed_is_clock():
    sess = make_session()
    value = sess.ext_seq(13)
    assert sess.ext_seq_seed == FIXED_SEED
    # prev=0 的 base 是 72（0x48）：非随机位应与 base 一致，且 0x48 这两位一定在
    assert seq.ext_seq_base_matches(value, 0, 0)
    assert (value & 0x48) == 0x48


def test_ext_seq_deterministic_for_same_seed():
    a = make_session().ext_seq(13)
    b = make_session().ext_seq(13)
    assert a == b


def test_ext_seq_second_call_uses_chain_and_shared_prng():
    sess = make_session()
    first = sess.ext_seq(13)
    second = sess.ext_seq(13)
    assert first != second
    assert seq.ext_seq_base_matches(second, first, 0)
    # 换一条 msgId 链：prev 重新从 0 开始，但 PRNG 已推进
    other = sess.ext_seq(14)
    assert seq.ext_seq_base_matches(other, 0, 0)


# ------------------------------ 登录帧 ------------------------------

def test_build_login_frame_roundtrip():
    sess = make_session()
    frame = session.build_login_frame(sess, FAKE_ZONE, FAKE_ACCOUNT, FAKE_TOKEN)
    frames = list(codec.iter_frames(frame))
    assert len(frames) == 1
    _off, packet_num, payload = frames[0]
    assert packet_num == 0
    info = codec.parse_payload(payload)
    assert info["cmdNo"] == codec.CMD_LOGIN
    assert info["login"] == [FAKE_ZONE, FAKE_ACCOUNT, FAKE_TOKEN]


def test_build_login_frame_only_once_per_session():
    sess = make_session()
    session.build_login_frame(sess, FAKE_ZONE, FAKE_ACCOUNT, FAKE_TOKEN)
    try:
        session.build_login_frame(sess, FAKE_ZONE, FAKE_ACCOUNT, FAKE_TOKEN)
    except session.SessionError as exc:
        assert "packetNum" in str(exc) or "0" in str(exc)
        return
    raise AssertionError("同一个会话不应组出第二条登录帧")


def test_build_login_payload_rejects_empty():
    try:
        codec.build_login_payload("", "a", "b")
    except codec.CodecError:
        return
    raise AssertionError("空字符串应报错")


# ------------------------------ 登录响应解析 ------------------------------

def test_parse_login_ok_accepts_double_id():
    info = session.parse_login_ok({"_cmd": "logOK", "id": float(FAKE_UID),
                                  "n": "测试名"})
    assert info["user_id"] == FAKE_UID
    assert info["user_name"] == "测试名"


def test_parse_login_ok_rejects_bad_shape():
    for msg in (None, {}, {"_cmd": "logKO", "id": 1, "n": "x"},
                {"_cmd": "logOK", "n": "x"},
                {"_cmd": "logOK", "id": 1.5, "n": "x"},
                {"_cmd": "logOK", "id": 0, "n": "x"},
                {"_cmd": "logOK", "id": 1}):
        try:
            session.parse_login_ok(msg)
        except session.SessionError:
            continue
        raise AssertionError("非法登录响应应报错：%r" % (msg,))


def test_is_login_ko():
    assert session.is_login_ko({"_cmd": "logKO"})
    assert session.is_login_ko({"err": 1})
    assert session.is_login_ko({"error": "bad"})
    assert not session.is_login_ko({"_cmd": "logOK", "id": 1, "n": "x"})
    assert not session.is_login_ko(None)


def test_dry_run_credentials_are_obviously_fake():
    fake = session.dry_run_credentials()
    assert fake["session_token"] == "00000000-0000-0000-0000-000000000000"
    assert fake["user_name"] == "00000000"
    assert fake["user_id"] == 123456789
