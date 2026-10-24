# -*- coding: utf-8 -*-
"""`tools/uplink/readonly.py` 的单元测试：13_1 只读帧构造、自检与响应校验。

全部合成数据，不联网、不读真实抓包。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from uplink import codec, readonly, seqloader, session  # noqa: E402

CONSTANTS = seqloader.SeqConstants(2, 653, 471, 1)
FAKE_TOKEN = "00000000-0000-0000-0000-000000000000"
FAKE_UID = 123456789


def make_ready_session():
    sess = session.FreshSession(CONSTANTS, clock=lambda: 1700000000)
    assert sess.next_packet_num() == 0        # 登录帧
    sess.set_login_result(FAKE_UID, FAKE_TOKEN)
    return sess


# ------------------------------ 请求帧 ------------------------------

def test_build_readonly_frame_is_first_business_frame():
    sess = make_ready_session()
    plan = readonly.build_readonly_frame(sess)
    assert plan["packet_num"] == 79
    assert plan["cmd"] == "13_1"
    assert plan["msg_id"] == 13
    assert len(plan["frame"]) == 8 + len(plan["payload"])


def test_parse_request_frame_roundtrip():
    sess = make_ready_session()
    plan = readonly.build_readonly_frame(sess)
    check = readonly.parse_request_frame(plan["frame"])
    assert check["packet_num"] == 79
    assert check["msg_id"] == 13
    assert check["cmd"] == "13_1"
    assert check["seq"] == plan["seq"]
    assert check["member_order"] == [":ext_seq;"]


def test_request_params_plain_contains_only_ext_seq():
    sess = make_ready_session()
    plan = readonly.build_readonly_frame(sess)
    info = codec.parse_payload(plan["payload"])
    plain = info["params_plain"]
    assert b":ext_seq;" in plain
    # 13_1 的真实抓包参数明文是 23 字节（只有一个 :ext_seq; 成员）
    assert len(plain) == 23
    assert codec.decrypt_params(plan["seq"], info["params_cipher"]) == plain


def test_parse_request_frame_rejects_garbage():
    for junk in (b"", b"\x00\x00\x00\x01", b"\x00\x00\x00\x04\x00\x00\x00\x00"):
        try:
            readonly.parse_request_frame(junk)
        except (readonly.ReadonlyError, codec.CodecError):
            continue
        raise AssertionError("垃圾字节应被拒绝：%r" % (junk,))


# ------------------------------ 响应校验 ------------------------------

def good_response():
    return {"_cmd": "13_1", "timeless": b"\x00\x01", "weekly": b"",
            "timelessStr": "a", "weeklyStr": ""}


def test_validate_response_accepts_expected_shape():
    summary = readonly.validate_response(good_response())
    assert summary["shape_ok"] is True
    assert summary["cmd"] == "13_1"
    assert summary["sizes"] == {"timeless": 2, "weekly": 0,
                               "timelessStr": 1, "weeklyStr": 0}


def test_validate_response_rejects_wrong_cmd():
    msg = good_response()
    msg["_cmd"] = "13_2"
    try:
        readonly.validate_response(msg)
    except readonly.ReadonlyError as exc:
        assert "13_1" in str(exc)
        return
    raise AssertionError("命令不对应报错")


def test_validate_response_rejects_missing_member():
    for key in readonly.EXPECTED_RESPONSE_KEYS:
        msg = good_response()
        msg.pop(key)
        try:
            readonly.validate_response(msg)
        except readonly.ReadonlyError:
            continue
        raise AssertionError("缺少 %s 应报错" % key)


def test_validate_response_rejects_wrong_types():
    msg = good_response()
    msg["timeless"] = "not-bytes"
    try:
        readonly.validate_response(msg)
    except readonly.ReadonlyError:
        return
    raise AssertionError("timeless 类型不对应报错")


def test_validate_response_rejects_error_field():
    msg = good_response()
    msg["err"] = 1
    try:
        readonly.validate_response(msg)
    except readonly.ReadonlyError:
        return
    raise AssertionError("带 err 应报错")


def test_validate_response_rejects_empty_payload():
    msg = good_response()
    msg["timeless"] = b""
    msg["weekly"] = b""
    try:
        readonly.validate_response(msg)
    except readonly.ReadonlyError:
        return
    raise AssertionError("两个二进制块都空应报错")


def test_summary_does_not_leak_values():
    msg = {"_cmd": "13_1", "timeless": b"SECRET", "weekly": b"",
           "timelessStr": "SECRET-TOKEN", "weeklyStr": "",
           "id": 424242}
    summary = readonly.summarize_message(msg)
    text = json.dumps(summary, ensure_ascii=False)
    assert "SECRET" not in text
    assert "424242" not in text
    names = [item["key"] for item in summary["keys"]]
    assert names == ["_cmd", "timeless", "weekly", "timelessStr", "weeklyStr", "id"]


def test_expected_response_text_mentions_cmd():
    text = readonly.expected_response_text()
    assert "13_1" in text and "timeless" in text
