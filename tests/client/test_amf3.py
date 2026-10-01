import struct

import pytest

from aoqi_client.amf3 import Amf3Error, decode
from tests.client.netbuild import amf3


def test_scalars():
    assert decode(b"\x01")[0] is None
    assert decode(b"\x02")[0] is False
    assert decode(b"\x03")[0] is True
    assert decode(b"\x05" + struct.pack(">d", 4461586.0))[0] == 4461586.0
    assert decode(amf3("雍华绮羽·女帝"))[0] == "雍华绮羽·女帝"


@pytest.mark.parametrize("n", [0, 1, 127, 128, 16383, 16384, 2097151, 2097152, (1 << 28) - 1,
                               -1, -128, -(1 << 28)])
def test_integer_boundaries(n):
    assert decode(amf3(n))[0] == n


def test_returns_end_offset():
    data = amf3("ab") + b"\xff"
    assert decode(data) == ("ab", 4)
    assert decode(b"\x00" + amf3(5), offset=1) == (5, 3)


def test_object_with_string_and_traits_refs():
    msg = {"_cmd": "2_1_10", "pl": [{"id": 2102, "n": "甲", "fp": "1#2"},
                                    {"id": 1420, "n": "甲", "fp": "3#4"}]}
    data = amf3(msg)
    assert data.count("甲".encode("utf-8")) == 1      # 第二次是字符串引用
    assert decode(data)[0] == msg


def test_dynamic_object():
    # 0x0b = 内联对象 + 内联 traits + 动态，0 个 sealed 成员
    data = b"\x0a\x0b\x01" + b"\x03k" + b"\x04\x07" + b"\x01"
    assert decode(data)[0] == {"k": 7}


def test_object_reference():
    # 外层数组两个元素：同一个对象，第二次用对象引用（下标 1，因为下标 0 是数组本身）
    inner = b"\x0a\x13\x01\x03a" + b"\x04\x01"
    data = b"\x09\x05\x01" + inner + b"\x0a\x02"
    v = decode(data)[0]
    assert v == [{"a": 1}, {"a": 1}] and v[0] is v[1]


def test_array_with_associative_part():
    data = b"\x09\x03" + b"\x03k\x04\x02" + b"\x01" + b"\x04\x09"
    assert decode(data)[0] == {"_assoc": {"k": 2}, "_list": [9]}


def test_bytearray_and_xml():
    assert decode(b"\x0c\x07abc")[0] == b"abc"
    assert decode(b"\x0b\x05<a")[0] == "<a"


def test_class_name_kept():
    data = b"\x0a\x13" + b"\x05Pt" + b"\x03x" + b"\x04\x01"
    assert decode(data)[0] == {"_class": "Pt", "x": 1}


def test_unknown_marker():
    with pytest.raises(Amf3Error, match="0x11"):
        decode(b"\x11")


def test_externalizable_rejected():
    with pytest.raises(Amf3Error, match="externalizable"):
        decode(b"\x0a\x07\x05Ex")


def test_truncated():
    with pytest.raises(Amf3Error, match="意外结束"):
        decode(amf3("abcdef")[:4])


def test_bad_reference():
    with pytest.raises(Amf3Error, match="引用"):
        decode(b"\x06\x04")
