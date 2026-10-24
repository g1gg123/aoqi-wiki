# -*- coding: utf-8 -*-
"""`tools/uplink/member_order.py` 的单元测试：成员顺序规格的提取与套用。

全部合成数据（真实帧的逐字节重建在 `test_real_126_1.py`）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import amf3                     # noqa: E402
import codec                    # noqa: E402
import member_order as M        # noqa: E402


def _encode(params, order=None, seq=3192):
    plain, _ordered = codec.encode_params(params, seq, order=order)
    return plain


def test_order_from_real_accepts_bytes_node_and_payload_dict():
    params = {"ta": {"id": 17, "sq": "1#-1#-1#-1#-1#-1#-1#-1#-1"},
              "tb": {"id": 17, "sq": "2#-1#-1#-1#-1#-1#-1#-1#-1"}}
    plain = _encode(params, order=[":ext_seq;", "tb", "ta"])
    specs = [
        M.order_from_real(plain),
        M.order_from_real(amf3.decode(plain)[0]),
        M.order_from_real({"params_plain": plain}),
    ]
    for spec in specs:
        assert spec.top_order() == (":ext_seq;", "tb", "ta")
        assert spec.order_of({"id", "sq"}) == ("id", "sq")


def test_order_from_real_records_each_keyset():
    params = {"a": {"x": 1, "y": 2}, "b": {"z": 3}}
    plain = _encode(params, order=[":ext_seq;", "b", "a"])
    spec = M.order_from_real(plain)
    assert spec.order_of(("x", "y")) == ("x", "y")
    assert spec.order_of(("z",)) == ("z",)
    assert spec.has(("y", "x"))
    assert not spec.has(("q",))


def test_order_from_real_conflict_when_same_keyset_two_orders():
    params = {"p": {"x": 1, "y": 2}, "q": {"y": 2, "x": 1}}
    plain = _encode(params, order=[":ext_seq;", "p", "q"])
    try:
        M.order_from_real(plain)
    except M.MemberOrderConflict as exc:
        assert "两种成员顺序" in str(exc)
        return
    raise AssertionError("同一键集合两种顺序应报冲突")


def test_order_spec_merge_detects_conflict():
    a = M.OrderSpec.from_orders({frozenset(("x", "y")): ("x", "y")})
    b = M.OrderSpec.from_orders({frozenset(("x", "y")): ("y", "x")})
    try:
        a.merge(b)
    except M.MemberOrderConflict:
        pass
    else:
        raise AssertionError("合并同键集合的两种顺序应报冲突")


def test_order_spec_top_mismatch_on_merge():
    a = M.OrderSpec.from_orders({}, top=[":ext_seq;", "tb", "ta"])
    b = M.OrderSpec.from_orders({}, top=[":ext_seq;", "ta", "tb"])
    try:
        a.merge(b)
    except M.MemberOrderConflict as exc:
        assert "顶层" in str(exc)
        return
    raise AssertionError("顶层顺序不一致应报冲突")


def test_member_order_unavailable_when_sample_missing_keyset():
    spec = M.OrderSpec.from_orders({frozenset(("x",)): ("x",)},
                                   top=[":ext_seq;", "tb", "ta"])
    try:
        spec.order_of(("x", "y"))
    except M.MemberOrderUnavailable as exc:
        assert "样板帧没覆盖到" in str(exc)
        return
    raise AssertionError("缺键集合应报不可用")


def test_member_order_top_order_required():
    spec = M.OrderSpec.from_orders({frozenset(("x",)): ("x",)})
    try:
        spec.top_order()
    except M.MemberOrderUnavailable:
        return
    raise AssertionError("没有顶层顺序时应报不可用")


def test_apply_order_reorders_and_validates():
    mapping = {"id": 1, "sq": "x", "cs": []}
    assert list(M.apply_order(mapping, ("sq", "id", "cs")).keys()) == ["sq", "id", "cs"]
    try:
        M.apply_order(mapping, ("sq", "id"))
    except M.MemberOrderError as exc:
        assert "不一致" in str(exc)
        return
    raise AssertionError("键集合不一致应报错")


def test_reencoded_plaintext_matches_real_member_order():
    """把「官方写入顺序」的对象按样板帧顺序重排后，明文逐字节一致（本例证规格够用）。"""
    params = {"side": {"id": 17, "lv": 10, "tsd": "", "sq": "1"}}
    sample = {"side": {"sq": "1", "id": 17, "tsd": "", "lv": 10}}
    sample_plain = _encode(sample, order=[":ext_seq;", "side"])
    spec = M.order_from_real(sample_plain)
    reordered = M.apply_order(params["side"], spec.order_of(params["side"].keys()))
    plain = _encode({"side": reordered},
                    order=list(spec.top_order()))
    assert plain == sample_plain
