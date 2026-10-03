import pytest

from aoqi_client.gamemsg import (MessageError, decode_messages, find_pet_records, iter_frames,
                                 parse_pet)
from aoqi_client.pcap import Stream
from tests.client.netbuild import POLICY, frame

FP = "4461586#5040#0#6264#0#7559#0#1490#170856#480715#938921#543486"
FEP = "0.97#2.18#2.34#0.40#0.38#1.58"
RAW = {"id": 2102, "n": "雍华绮羽·女帝", "r": 6982, "lv": 120, "zdl": 31750, "xzdl": 30400,
       "fp": FP, "fep": FEP, "sgs": "66:8:66#65:8:65", "astrolabe": "0:1|1:1#357:1:1",
       "shenjue": "1042#1#12|8:7", "badge": "615:7#403:1|616:7#404:1"}


def pet_list(*pets):
    return {"_cmd": "2_1_10", "pl": list(pets), "ppc": str(len(pets))}


def pet_view(pet):
    return {"_cmd": "2_1_R", "r": 1, "p": pet}


def stream(data, gaps=None):
    return Stream(("s", 8000, "c", 1), data, gaps or [], 0.0)


def test_iter_frames_skips_policy_and_flag0():
    data = POLICY + frame(b"N3\x00\x00raw", flag=0) + frame({"_cmd": "logOK"})
    fr = list(iter_frames(data))
    assert [(f, b[:2]) for _, f, b in fr] == [(0, b"N3"), (1, b"\n\x13")]
    assert fr[0][0] == len(POLICY)


def test_iter_frames_without_policy_and_truncated_tail():
    data = frame({"_cmd": "a"}) + frame({"_cmd": "b"})[:-3]
    assert len(list(iter_frames(data))) == 1


def test_iter_frames_stops_at_zero_length():
    data = frame({"_cmd": "a"}) + b"\x00" * 50 + frame({"_cmd": "b"})
    assert len(list(iter_frames(data))) == 1


def test_decode_messages_skips_broken_frame():
    bad = b"\x0a\x13\x01\x03a\x11"            # 未知标记
    data = POLICY + frame({"_cmd": "x"}) + frame(bad) + frame({"_cmd": "y"})
    msgs, warnings = decode_messages(stream(data))
    assert [m["_cmd"] for _, _, m in msgs] == ["x", "y"]
    assert len(warnings) == 1 and "第 1 帧" in warnings[0]


def test_decode_messages_broken_pet_list_is_fatal():
    # 两个 sealed 成员 _cmd、pl；pl 的值是未知标记 0x11
    bad = b"\x0a\x23\x01\x09_cmd\x05pl\x06\x0d2_1_10\x11"
    with pytest.raises(MessageError, match="精灵数据"):
        decode_messages(stream(frame(bad)))


def test_decode_messages_broken_pet_view_is_fatal():
    bad = b"\x0a\x23\x01\x09_cmd\x05pl\x06\x0d2_1_R\x11"
    with pytest.raises(MessageError, match="精灵数据解码失败"):
        decode_messages(stream(frame(bad)))


def test_find_pet_records_takes_last_backpack():
    s1 = stream(POLICY + frame(pet_list({"id": 1})))
    s2 = stream(POLICY + frame({"_cmd": "x"}) + frame(pet_list({"id": 2})))
    records, warehouse, warnings = find_pet_records([s1, s2])
    assert records == [({"id": 2}, "背包")] and warehouse is None and warnings == []


def test_find_pet_records_missing():
    with pytest.raises(MessageError, match="重新登录"):
        find_pet_records([stream(POLICY + frame({"_cmd": "x"}))])
    with pytest.raises(MessageError, match="重新登录"):
        find_pet_records([])


def test_find_pet_records_gap_before_is_fatal():
    head = POLICY + frame({"_cmd": "x"})
    data = head + frame(pet_list({"id": 1}))
    with pytest.raises(MessageError, match="不完整"):
        find_pet_records([stream(data, gaps=[(len(POLICY), len(POLICY) + 3)])])


def test_find_pet_records_gap_after_is_ignored():
    data = POLICY + frame(pet_list({"id": 1}))
    records, _, _ = find_pet_records([stream(data + b"\x00" * 10, gaps=[(len(data), len(data) + 10)])])
    assert records == [({"id": 1}, "背包")]


def test_find_pet_records_bad_pl():
    with pytest.raises(MessageError, match="格式"):
        find_pet_records([stream(frame({"_cmd": "2_1_10", "pl": "x"}))])


def test_find_pet_records_only_views_uses_last_duplicate_and_first_order():
    data = frame(pet_view({"id": 2, "n": "旧二"})) + frame(pet_view({"id": 1, "n": "一"}))
    data += frame(pet_view({"id": 2, "n": "新二"}))
    records, warehouse, warnings = find_pet_records([stream(data)])
    assert records == [({"id": 2, "n": "新二"}, "仓库"), ({"id": 1, "n": "一"}, "仓库")]
    assert warehouse is None and warnings == []


def test_find_pet_records_backpack_and_view_choose_by_position():
    data = frame(pet_view({"id": 1, "n": "仓库早"})) + frame(pet_list({"id": 1, "n": "背包一"},
                                                                         {"id": 2, "n": "背包二"}))
    data += frame(pet_view({"id": 2, "n": "仓库晚"}))
    records, _, _ = find_pet_records([stream(data)])
    assert records == [({"id": 1, "n": "背包一"}, "背包"), ({"id": 2, "n": "仓库晚"}, "仓库")]


def test_find_pet_records_warehouse_list_normalizes_bad_arrays():
    warehouse_list = {"_cmd": "2_1_S", "es": [{"id": 1}], "ns": "坏"}
    records, warehouse, warnings = find_pet_records([stream(frame(warehouse_list) +
                                                            frame(pet_view({"id": 2})))])
    assert records == [({"id": 2}, "仓库")]
    assert warehouse == {"elite": [{"id": 1}], "normal": []}
    assert len(warnings) == 1 and "ns" in warnings[0]


def test_find_pet_records_only_warehouse_list_is_not_pet_data():
    with pytest.raises(MessageError, match="没有抓到精灵数据"):
        find_pet_records([stream(frame({"_cmd": "2_1_S", "es": [], "ns": []}))])


def test_find_pet_records_skips_bad_view_records_with_warning():
    records, _, warnings = find_pet_records([stream(frame({"_cmd": "2_1_R", "p": []}) +
                                                   frame({"_cmd": "2_1_R", "p": {"n": "无ID"}}) +
                                                   frame(pet_view({"id": 5})))])
    assert records == [({"id": 5}, "仓库")] and len(warnings) == 2


def test_parse_pet_fields():
    pet, warnings = parse_pet(RAW)
    assert warnings == []
    assert (pet["instance_id"], pet["name"], pet["race_id"], pet["level"]) == (2102, "雍华绮羽·女帝", 6982, 120)
    assert (pet["power"], pet["power_max"]) == (31750, 30400)
    assert (pet["hp"], pet["speed"]) == (4461586, 1490)
    assert (pet["super_phy_atk"], pet["super_phy_def"], pet["super_mag_atk"], pet["super_mag_def"]) == \
        (170856, 480715, 938921, 543486)
    assert pet["fp_all"]["物攻"] == 5040 and len(pet["fp_all"]) == 12
    assert (pet["crit"], pet["anti_crit"], pet["hit"], pet["evade"], pet["strike"], pet["block"]) == \
        (0.97, 2.18, 2.34, 0.40, 0.38, 1.58)
    assert pet["stargod"] == "66:8:66#65:8:65" and pet["badge"] == "615:7#403:1|616:7#404:1"
    assert pet["raw"] is RAW


def test_parse_pet_missing_or_bad_fields():
    raw = dict(RAW, fp="1#2#3", fep=None)
    del raw["sgs"]
    pet, warnings = parse_pet(raw)
    assert pet["hp"] is None and pet["fp_all"] is None and pet["crit"] is None
    assert pet["stargod"] == ""
    assert len(warnings) == 2 and "fp" in warnings[0] and "fep" in warnings[1]


def test_parse_pet_float_strings():
    pet, _ = parse_pet(dict(RAW, fp=FP.replace("1490", "1490.0")))
    assert pet["speed"] == 1490 and isinstance(pet["speed"], int)


def zero_gap(data, start, end):
    """模拟丢包：区间清零并记为缺口。"""
    return stream(data[:start] + b"\x00" * (end - start) + data[end:], gaps=[(start, end)])


def test_gap_on_frame_header_in_later_stream_is_fatal():
    # 审查 Important 1：第二次登录的流在 2_1_10 之前丢包，且缺口正好落在帧头上，
    # 切帧提前停止，不能静默返回第一次登录的旧数据
    old = stream(POLICY + frame(pet_list({"id": 1})))
    data = POLICY + frame({"_cmd": "x"}) + frame(pet_list({"id": 2}))
    with pytest.raises(MessageError, match="不完整"):
        find_pet_records([old, zero_gap(data, len(POLICY), len(POLICY) + 4)])


def test_gap_on_frame_header_only_stream_says_incomplete():
    data = POLICY + frame({"_cmd": "x"}) + frame(pet_list({"id": 2}))
    with pytest.raises(MessageError, match="不完整"):
        find_pet_records([zero_gap(data, len(POLICY), len(POLICY) + 4)])


def test_gap_after_found_message_in_earlier_stream_is_ignored():
    # 先前的连接在 2_1_10 之后丢包不影响结果
    data = POLICY + frame(pet_list({"id": 1}))
    tail = frame({"_cmd": "y"}) + frame({"_cmd": "z"})
    s = zero_gap(data + tail, len(data), len(data) + 4)
    assert find_pet_records([s])[0] == [({"id": 1}, "背包")]


def test_gap_before_warehouse_view_is_fatal():
    data = frame(b"abc", flag=0) + frame(pet_view({"id": 2}))
    with pytest.raises(MessageError, match="不完整（精灵数据之前"):
        find_pet_records([zero_gap(data, 5, 6)])


def test_damaged_stream_after_last_related_message_is_fatal():
    good = stream(frame(pet_view({"id": 2})))
    later_data = frame({"_cmd": "x"}) + frame(pet_list({"id": 3}))
    later = zero_gap(later_data, 0, 4)
    with pytest.raises(MessageError, match="不完整（有丢包"):
        find_pet_records([good, later])
