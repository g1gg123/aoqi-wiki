# -*- coding: utf-8 -*-
"""`tools/uplink/seqloader.py` 的单元测试（合成/资源字节，不含任何账号数据）。

真正的 189 字节内嵌 shader 是**官方资源内容**（NewFilter 模板），不是账号数据；
这里直接以十六进制夹具内联，保证不依赖本机缓存也能验证解析。
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from uplink import seqloader  # noqa: E402

# socketserver~2026031930345358.swf 里 SeqLoader_renderClass 的 189 字节内嵌 pbj
REAL_PBJ_HEX = (
    "a501000000a409004e657746696c746572a00c6e616d65737061636500596f7572204e616d65"
    "737061636500a00c76656e646f7200596f75722056656e646f7200a00876657273696f6e00"
    "0100a00c6465736372697074696f6e00796f7572206465736372697074696f6e00a1010200"
    "000c5f4f7574436f6f726400a3000473726300a1020401000f64737400300200f100001000"
    "1d0100f302001b00320100804000000032010040442340003201002043eb8000320100103f"
    "800000"
)


def real_blob():
    return bytes.fromhex(REAL_PBJ_HEX)


# ------------------------------ 正常解析 ------------------------------

def test_real_blob_extracts_observed_constants():
    assert len(real_blob()) == 189
    assert seqloader.extract_constants(real_blob()) == (2, 653, 471, 1)


def test_parse_render_code_shape():
    info = seqloader.parse_render_code(real_blob())
    assert info["filter"] == "NewFilter"
    assert info["code_offset"] == 141
    assert info["code_len"] == 48
    assert info["masks"] == seqloader.CHANNEL_MASKS
    assert info["values"] == (2, 653, 471, 1)


def test_parse_filter_name_missing_or_bad():
    assert seqloader.parse_filter_name(b"\xa5\x01\x00\x00\x00\x00") is None
    assert seqloader.parse_filter_name(b"") is None


def test_constants_object_exposes_values():
    consts = seqloader.SeqConstants(2, 653, 471, 1, swf="x.swf", blob_len=189)
    assert consts.as_tuple() == (2, 653, 471, 1)
    assert "num2=653" in repr(consts)


# ------------------------------ 反例：结构不符必须报错 ------------------------------

def test_rejects_bad_magic():
    data = bytearray(real_blob())
    data[0] = 0xA4
    try:
        seqloader.extract_constants(bytes(data))
    except seqloader.SeqLoaderError as exc:
        assert "Pixel Bender" in str(exc)
        return
    raise AssertionError("文件头不对时应报错")


def test_rejects_truncated_blob():
    try:
        seqloader.extract_constants(real_blob()[:-1])
    except seqloader.SeqLoaderError:
        return
    raise AssertionError("截断的 blob 应报错")


def test_rejects_extra_code_bytes():
    try:
        seqloader.extract_constants(real_blob() + b"\x00" * 8)
    except seqloader.SeqLoaderError as exc:
        assert "前导" in str(exc)
        return
    raise AssertionError("代码段多出字节时应报错")


def test_rejects_wrong_channel_mask_order():
    info = seqloader.parse_render_code(real_blob())
    data = bytearray(real_blob())
    base = info["code_offset"] + 16
    data[base + 8 + 3] = 0x10          # 第二条记录的通道掩码篡改
    try:
        seqloader.extract_constants(bytes(data))
    except seqloader.SeqLoaderError as exc:
        assert "通道掩码" in str(exc) or "候选" in str(exc)
        return
    raise AssertionError("通道掩码异常时应报错")


def test_rejects_non_integer_immediate():
    info = seqloader.parse_render_code(real_blob())
    data = bytearray(real_blob())
    base = info["code_offset"] + 16
    data[base + 4:base + 8] = struct.pack(">f", 2.5)
    try:
        seqloader.extract_constants(bytes(data))
    except seqloader.SeqLoaderError as exc:
        assert "整数" in str(exc) or "候选" in str(exc)
        return
    raise AssertionError("立即数不是整数时应报错")


def test_rejects_tiny_blob():
    try:
        seqloader.extract_constants(seqloader.PBJ_MAGIC + b"\x00" * 8)
    except seqloader.SeqLoaderError:
        return
    raise AssertionError("过短的 blob 应报错")


# ------------------------------ 定位 SWF ------------------------------

def test_find_session_swf_picks_newest_version(tmp_path):
    (tmp_path / "socketserver~1.swf").write_bytes(b"x")
    (tmp_path / "socketserver~9.swf").write_bytes(b"x")
    (tmp_path / "other.swf").write_bytes(b"x")
    picked = seqloader.find_session_swf(cache_library=str(tmp_path))
    assert os.path.basename(picked) == "socketserver~9.swf"


def test_find_session_swf_missing_raises(tmp_path):
    try:
        seqloader.find_session_swf(cache_library=str(tmp_path))
    except seqloader.SeqLoaderError as exc:
        assert "socketserver" in str(exc)
        return
    raise AssertionError("目录里没有 socketserver SWF 时应报错")


def test_find_session_swf_explicit_missing_raises(tmp_path):
    missing = str(tmp_path / "none.swf")
    try:
        seqloader.find_session_swf(swf_path=missing)
    except seqloader.SeqLoaderError as exc:
        assert "不存在" in str(exc)
        return
    raise AssertionError("显式给的 SWF 不存在时应报错")
