# -*- coding: utf-8 -*-
"""`tools/uplink/amf3.py` 的单元测试：U29 规范、类型标记、引用表、逐字节往返。

全部用合成数据；判定依据是 Adobe AMF3 规范（U29 的 4 字节分支第 4 字节贡献低 8 位）。
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import amf3  # noqa: E402


# ------------------------------ U29 ------------------------------

def test_u29_single_byte():
    assert amf3.u29_write(0) == b"\x00"
    assert amf3.u29_write(0x7F) == b"\x7f"
    assert amf3.u29_read(b"\x7f", 0) == (0x7F, 1)


def test_u29_two_bytes():
    raw = amf3.u29_write(0x80)
    assert raw == b"\x81\x00"
    assert amf3.u29_read(raw, 0) == (0x80, 2)
    assert amf3.u29_write(0x3FFF) == b"\xff\x7f"


def test_u29_three_bytes():
    raw = amf3.u29_write(0x4000)
    assert raw == b"\x81\x80\x00"
    assert amf3.u29_read(raw, 0) == (0x4000, 3)
    assert len(amf3.u29_write(0x1FFFFF)) == 3


def test_u29_four_bytes_low_byte_is_full_8_bits():
    """4 字节分支：前 3 字节各 7 位、第 4 字节 8 位（共 29 位）。"""
    for value in (0x200000, 0x0FFFFF00, 0x1FFFFFFF):
        raw = amf3.u29_write(value)
        assert len(raw) == 4, value
        assert raw[0] & 0x80 and raw[1] & 0x80 and raw[2] & 0x80
        assert amf3.u29_read(raw, 0) == (value, 4)
    # 0x200000：第 4 字节只用到低位，最高位自然是 0
    assert amf3.u29_write(0x200000) == b"\x80\xc0\x80\x00"
    # 0x1FFFFFFF（AMF3 有符号 29 位整数的 -1）必须能用满 8 位的最后一字节
    assert amf3.u29_write(0x1FFFFFFF) == b"\xff\xff\xff\xff"
    assert amf3.u29_write(0x0FFFFFFF)[3] == 0xFF


def test_u29_rejects_too_large():
    try:
        amf3.u29_write(1 << 29)
    except amf3.AmfError:
        return
    raise AssertionError("超出 29 位时应报错")


def test_u29_truncated_raises():
    try:
        amf3.u29_read(b"\x81", 0)
    except amf3.AmfError:
        return
    raise AssertionError("U29 被截断时应报错")


# ------------------------------ 整数 / double ------------------------------

def test_negative_int_uses_29_bit_twos_complement():
    raw = amf3.int_write(-1)
    assert raw[0] == 0x04
    value, end = amf3.u29_read(raw, 1)
    assert end == len(raw)
    assert amf3.int_read(value) == -1
    node, _end = amf3.decode(raw)
    assert node.kind == "int" and node.value == -1


def test_large_int_becomes_double_in_flash_writer():
    """Flash 把 >= 2^28 的 int 写成 double（0x05），":ext_seq;" 就是这种。"""
    raw = amf3.encode({"a": float(1 << 28)})
    assert raw[-10] == 0x05
    plain, end = amf3.loads(raw)
    assert end == len(raw)
    assert plain["a"] == float(1 << 28)


def test_double_roundtrip():
    raw = amf3.encode({"v": -2147483575.0})
    value, end = amf3.loads(raw)
    assert end == len(raw)
    assert value["v"] == -2147483575.0


# ------------------------------ 字符串 / 引用表 ------------------------------

def test_string_table_dedupes_repeated_values_but_not_class_names():
    # 两个匿名对象里写同一个字符串值 → 第二次写字符串引用
    raw = amf3.encode({"a": "dup", "b": "dup"})
    node, end = amf3.decode(raw)
    assert end == len(raw)
    items = dict((k[1], v.kind) for k, v in node.items)
    assert items["a"] == "string"
    assert items["b"] == "strref"
    assert node.to_python() == {"a": "dup", "b": "dup"}


def test_repeated_anonymous_object_uses_traits_reference():
    side = {"id": 17, "lv": 10, "ps": "0" * 0 + "1#0#0#0#0#0#0#0#0"}
    raw = amf3.encode({"ta": side, "tb": side})
    node, end = amf3.decode(raw)
    assert end == len(raw)
    kinds = dict((k[1], v.kind) for k, v in node.items)
    # 所有匿名动态对象共用同一个 traits，所以 ta / tb 都写成 traits 引用（真实 126_1
    # 抓包里也是 0a 01）
    assert kinds["ta"] == "object_traitref"
    assert kinds["tb"] == "object_traitref"
    assert node.to_python()["ta"] == node.to_python()["tb"] == side


def test_bytearray_length_uses_multi_byte_u29():
    payload = bytes(range(256)) * 2       # 512 字节
    raw = amf3.encode({"data": payload})
    assert raw[:9] == b"\x0a\x0b\x01\x09data\x0c"
    node, end = amf3.decode(raw)
    assert end == len(raw)
    assert node.to_python()["data"] == payload
    # 512 字节 → U29 (512<<1)|1 = 1025 → 0x88 0x01
    assert raw[9:11] == b"\x88\x01"


# ------------------------------ 逐字节往返 ------------------------------

def test_tree_roundtrip_is_byte_exact():
    raw = amf3.encode({"ta": {"id": 17, "ps": "1#2#3", "cs": [{"id": 1}, {"id": 2}]},
                       "tb": {"id": 17, "ps": "1#2#3", "cs": [{"id": 1}, {"id": 2}]},
                       "bfs": [1, 2]})
    node, end = amf3.decode(raw)
    assert end == len(raw)
    assert amf3.encode_tree(node) == raw


def test_tree_roundtrip_with_references():
    raw = amf3.encode({"a": "x", "b": "x", "c": [1, 2], "d": {"k": "x"}})
    node, end = amf3.decode(raw)
    assert end == len(raw)
    assert amf3.encode_tree(node) == raw


def test_decode_reports_trailing_bytes():
    raw = amf3.encode({"a": 1}) + b"\x00\x01"
    _node, end = amf3.decode(raw)
    assert end == len(raw) - 2


def test_unknown_marker_raises():
    try:
        amf3.decode(b"\x1f")
    except amf3.AmfError:
        return
    raise AssertionError("未知标记应报错")


def test_date_and_xmldoc_nodes_roundtrip():
    raw_date = b"\x08\x01" + struct.pack(">d", 0.0)
    node, end = amf3.decode(raw_date)
    assert end == len(raw_date) and node.kind == "date"
    assert amf3.encode_tree(node) == raw_date
    raw_xml = b"\x0b\x0babcde"
    node2, end2 = amf3.decode(raw_xml)
    assert end2 == len(raw_xml) and node2.kind == "xmldoc"
    assert amf3.encode_tree(node2) == raw_xml
