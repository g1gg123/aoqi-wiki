# -*- coding: utf-8 -*-
"""`tools/uplink/codec.py` 的单元测试：组帧、扰码、参数加密、XtReq 构造与解析。

全部合成数据；不读抓包、不联网。
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import amf3    # noqa: E402
import codec   # noqa: E402
import seq     # noqa: E402


# ------------------------------ 帧 ------------------------------

def test_frame_roundtrip():
    payload = b"\x01\x27\x20" + b"hello world"
    frame = codec.encode_frame(1234567, payload)
    assert len(frame) == 8 + len(payload)
    assert struct.unpack_from(">I", frame, 0)[0] == len(payload) + 4
    packet_num, plain, end = codec.decode_frame(frame)
    assert packet_num == 1234567
    assert plain == payload
    assert end == len(frame)


def test_frame_packet_num_not_scrambled():
    payload = b"\x00\x27\x20\xff\xff\xff\xff"
    frame = codec.encode_frame(0xDEADBEEF, payload)
    assert frame[4:8] == b"\xde\xad\xbe\xef"
    # 载荷按 packetNum 的 4 个大端字节循环异或
    expected = bytes(b ^ b"\xde\xad\xbe\xef"[i % 4] for i, b in enumerate(payload))
    assert frame[8:] == expected


def test_frame_rejects_truncated():
    frame = codec.encode_frame(1, b"\x01\x02\x03")
    try:
        codec.decode_frame(frame[:-1])
    except codec.CodecError:
        return
    raise AssertionError("截断的帧应报错")


def test_iter_frames_multiple():
    frames = b"".join(codec.encode_frame(i + 1, bytes([1, 0, 39, 32, i]))
                      for i in range(4))
    got = list(codec.iter_frames(frames))
    assert [g[1] for g in got] == [1, 2, 3, 4]
    assert [g[2][-1] for g in got] == [0, 1, 2, 3]


# ------------------------------ 参数加密 ------------------------------

def test_key_bytes_uses_masked_shift():
    # t = (seq & 0x1FFFFFFC) >> 2，四个字节分别取 t 的 22/18/9/2 位起
    seq_value = 0x12345678
    t = (seq_value & 0x1FFFFFFC) >> 2
    assert codec.key_bytes(seq_value) == bytes([(t >> 22) & 0xFF, (t >> 18) & 0xFF,
                                               (t >> 9) & 0xFF, (t >> 2) & 0xFF])
    # seq = 0 时 t = 0，密钥全零
    assert codec.key_bytes(0) == b"\x00\x00\x00\x00"


def test_encrypt_decrypt_roundtrip():
    plain = amf3.encode({":ext_seq;": float(-2147483575), "p": 94, "t": 2, "n": "889"})
    for seq_value in (0, 282, 3192, -2147483575, 1073741898):
        cipher = codec.encrypt_params(seq_value, plain)
        assert len(cipher) == len(plain)
        assert codec.decrypt_params(seq_value, cipher) == plain


def test_encrypt_tail_shorter_than_word_only_xored():
    plain = b"\x0a\x0b\x01\x13\x3a"          # 5 字节：1 个整字 + 1 字节尾巴
    cipher = codec.encrypt_params(3192, plain)
    kb = codec.key_bytes(3192)
    xored = bytearray(b ^ kb[i % 4] for i, b in enumerate(plain))
    # 只有完整的 4 字节字做交换，尾部 1 字节只异或
    xored[0], xored[2] = xored[2], xored[0]
    assert cipher == bytes(xored)


def test_find_params_seq_recovers_key():
    plain = amf3.encode({":ext_seq;": 3192, "a": 1})
    cipher = codec.encrypt_params(3192, plain)
    got_seq, got_plain = codec.find_params_seq(cipher)
    assert got_seq == 3192
    assert got_plain == plain


def test_find_params_seq_rejects_garbage():
    got_seq, got_plain = codec.find_params_seq(b"\x00\x01\x02\x03\x04\x05\x06\x07")
    assert got_seq is None and got_plain is None


# ------------------------------ XtReq ------------------------------

def test_build_xt_request_layout():
    payload = codec.build_xt_request(16, "16_24_F",
                                     {"p": 94, "t": 2, "n": "889"}, 3192, room_id=71850)
    assert payload[0] == 1                      # msgType = 1
    assert struct.unpack_from(">H", payload, 1)[0] == 10033
    assert struct.unpack_from(">i", payload, 3)[0] == 71850
    assert struct.unpack_from(">H", payload, 7)[0] == 16
    cmd, pos = codec.utf_read(payload, 9)
    assert cmd == "16_24_F"
    # 外层常量前缀 + ByteArray 标记
    assert payload[pos:pos + 9] == b"\x0a\x0b\x01\x09data\x0c"
    info = codec.parse_payload(payload)
    assert info["msgId"] == 16 and info["cmd"] == "16_24_F"
    assert info["roomId"] == 71850
    assert info["seq"] == 3192
    inner = amf3.decode(info["params_plain"])[0].to_python()
    assert inner == {":ext_seq;": 3192, "p": 94, "t": 2, "n": "889"}


def _member_order(plain):
    """解出的参数对象的成员名顺序（引用形态也解析成名字）。"""
    node, _end = amf3.decode(plain)
    assert node.kind in ("object", "object_traitref")
    return list(node.key_names)


def test_build_xt_request_default_puts_ext_seq_first():
    payload = codec.build_xt_request(12, "12_0", {"array": [24748, 1]}, 987654)
    info = codec.parse_payload(payload)
    assert _member_order(info["params_plain"]) == [":ext_seq;", "array"]
    assert amf3.decode(info["params_plain"])[0].to_python()["array"] == [24748, 1]


def test_build_xt_request_default_order_is_insertion_order():
    payload = codec.build_xt_request(16, "16_24_F",
                                     {"p": 94, "t": 2, "n": "889"}, 3192)
    info = codec.parse_payload(payload)
    assert _member_order(info["params_plain"]) == [":ext_seq;", "p", "t", "n"]


def test_build_xt_request_default_keeps_ext_seq_position_when_given():
    # 调用方自己在 params 里放了 ":ext_seq;" 时，默认按 dict 插入顺序、不强行挪到第一位
    payload = codec.build_xt_request(12, "12_0",
                                     {"array": [24748, 1], ":ext_seq;": 0}, 987654)
    info = codec.parse_payload(payload)
    assert _member_order(info["params_plain"]) == ["array", ":ext_seq;"]
    # 值以 seq 为准，不用 params 里那个占位的 0
    assert info["seq"] == 987654


def test_build_xt_request_accepts_explicit_order():
    # 真实抓包里 ":ext_seq;" 有第 1、2、3 位三种位置，order 都要能照写
    for order in ([":ext_seq;", "p", "t", "n"],
                  ["p", ":ext_seq;", "t", "n"],
                  ["p", "t", "n", ":ext_seq;"]):
        payload = codec.build_xt_request(16, "16_24_F",
                                         {"p": 94, "t": 2, "n": "889"}, 3192,
                                         order=order)
        info = codec.parse_payload(payload)
        assert _member_order(info["params_plain"]) == order
        assert info["seq"] == 3192


def test_build_xt_request_order_without_ext_seq_puts_it_first():
    # order 里没给 ":ext_seq;" 时放第一位（docstring 写明这是默认、不保证与客户端一致）
    payload = codec.build_xt_request(16, "16_24_F", {"p": 94, "t": 2}, 3192,
                                     order=["p", "t"])
    info = codec.parse_payload(payload)
    assert _member_order(info["params_plain"]) == [":ext_seq;", "p", "t"]


def test_build_xt_request_order_mismatch_raises():
    for order in (["p"], ["p", "t", "n", "x"]):
        try:
            codec.build_xt_request(16, "16_24_F", {"p": 94, "t": 2, "n": "889"},
                                   3192, order=order)
        except codec.CodecError as exc:
            assert "不一致" in str(exc)
            continue
        raise AssertionError("order 与 params 键不一致时应报错：%r" % (order,))


def test_build_xt_request_order_duplicate_raises():
    try:
        codec.build_xt_request(16, "16_24_F", {"p": 94, "t": 2}, 3192,
                               order=[":ext_seq;", "p", "p", "t"])
    except codec.CodecError as exc:
        assert "重复" in str(exc)
        return
    raise AssertionError("order 里有重复键时应报错")


def test_xt_request_negative_seq_written_as_double():
    payload = codec.build_xt_request(16, "16_24_A", {}, -536870093)
    info = codec.parse_payload(payload)
    node, _end = amf3.decode(info["params_plain"])
    assert node.items[0][1].kind == "double"
    assert info["seq"] == -536870093


def test_xt_request_roundtrip_via_tree_is_byte_exact():
    payload = codec.build_xt_request(126, "126_1", {"ta": {"id": 17}, "tb": {"id": 17}}, 3192)
    info = codec.parse_payload(payload)
    ok, diff = codec.built_payload_matches(payload, info["msgId"], info["cmd"],
                                           info["seq"], info["params_plain"],
                                           room_id=info["roomId"])
    assert ok, "首个差异偏移 %d" % diff


def test_parse_payload_login():
    body = b"".join(codec.utf_write(s) for s in ("名字", "12345", "uuid-token"))
    payload = bytes([0]) + struct.pack(">H", 10016) + struct.pack(">i", -1) + body
    info = codec.parse_payload(payload)
    assert info["login"] == ["名字", "12345", "uuid-token"]
    assert info["roomId"] == -1


def test_parse_payload_multibyte_bytearray_length():
    # 参数明文 > 128 字节 → ByteArray 长度用多字节 U29
    params = {"arr": list(range(60)), "s": "x" * 100}
    payload = codec.build_xt_request(16, "16_24_A", params, 12345)
    info = codec.parse_payload(payload)
    assert len(info["params_cipher"]) > 128
    inner = amf3.decode(info["params_plain"])[0].to_python()
    assert inner["arr"] == list(range(60))


def test_parse_payload_rejects_trailing_bytes():
    payload = codec.build_xt_request(16, "16_24_F", {"p": 1}, 5) + b"\x00"
    try:
        codec.parse_payload(payload)
    except codec.CodecError:
        return
    raise AssertionError("payload 末尾多余字节应报错")


def test_parse_uplink_collects_frames():
    payloads = [codec.build_xt_request(16, "16_24_F", {"p": 1}, s)
                for s in (seq.next_ext_seq(0, 34, seq.ParkMiller(1))[0],
                          seq.next_ext_seq(0, 34, seq.ParkMiller(2))[0])]
    stream = b"".join(codec.encode_frame(i + 3, p) for i, p in enumerate(payloads))
    frames = codec.parse_uplink(stream)
    assert len(frames) == 2
    assert frames[0]["packetNum"] == 3 and frames[1]["packetNum"] == 4
    assert frames[0]["cmd"] == "16_24_F"
