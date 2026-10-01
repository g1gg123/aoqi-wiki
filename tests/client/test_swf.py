import os

import pytest

from aoqi_client.swf import SwfError, abc_blocks, binary_blobs, decompress, iter_tags
from tests.client.build import binary_data, do_abc, make_swf, symbol_class, tag

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def tags_of(data):
    return [(c, p) for c, p in iter_tags(decompress(data))]


@pytest.mark.parametrize("sig", [b"FWS", b"CWS", b"ZWS"])
def test_decompress_all_signatures(sig):
    swf = make_swf([tag(9, b"\x01\x02\x03")], sig=sig)
    assert tags_of(swf) == [(9, b"\x01\x02\x03"), (0, b"")]


def test_long_tag():
    payload = bytes(range(200))
    assert tags_of(make_swf([tag(87, payload)]))[0] == (87, payload)


def test_unknown_signature():
    with pytest.raises(SwfError):
        decompress(b"XYZ\x0a\x10\x00\x00\x00abcdefgh")


def test_too_short_or_corrupt():
    with pytest.raises(SwfError):
        decompress(b"CW")
    with pytest.raises(SwfError):
        decompress(b"CWS\x0a\x20\x00\x00\x00" + b"\x00" * 10)


def test_abc_blocks_and_binary_blobs():
    swf = make_swf([do_abc(b"ABC1"), tag(72, b"ABC2"),
                    binary_data(1, b"<xml/>"), symbol_class([(1, "pkg.Doc_cls")])])
    assert abc_blocks(swf) == [b"ABC1", b"ABC2"]
    assert binary_blobs(swf) == {"pkg.Doc_cls": b"<xml/>"}


def test_binary_blob_without_symbol_uses_id():
    assert binary_blobs(make_swf([binary_data(5, b"x")])) == {"5": b"x"}


def test_real_zws_fixture():
    with open(os.path.join(FIX, "petdictionarydataupdate.swf"), "rb") as f:
        data = f.read()
    assert data[:3] == b"ZWS"
    body = decompress(data)
    assert len(body) == 144236
    assert len(abc_blocks(data)) == 1


def test_malformed_tags_raise_swf_error():
    # 审查 Important #1：标签内容残缺时给出 SwfError，而不是 ValueError/struct.error
    with pytest.raises(SwfError):
        binary_blobs(make_swf([tag(76, b"\x01\x00\x01\x00abc")]))   # 名字缺少结尾 \0
    with pytest.raises(SwfError):
        binary_blobs(make_swf([tag(87, b"\x01")]))                  # 不足 2 字节
    with pytest.raises(SwfError):
        abc_blocks(make_swf([tag(82, b"\x01\x00\x00\x00noterm")]))  # DoABC 名字缺少 \0
