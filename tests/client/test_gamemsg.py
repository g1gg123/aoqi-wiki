import pytest

from aoqi_client.gamemsg import (MessageError, decode_messages, find_pet_list, iter_frames,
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


def test_find_pet_list_takes_last():
    s1 = stream(POLICY + frame(pet_list({"id": 1})))
    s2 = stream(POLICY + frame({"_cmd": "x"}) + frame(pet_list({"id": 2})))
    pl, warnings = find_pet_list([s1, s2])
    assert pl == [{"id": 2}] and warnings == []


def test_find_pet_list_missing():
    with pytest.raises(MessageError, match="重新登录"):
        find_pet_list([stream(POLICY + frame({"_cmd": "x"}))])
    with pytest.raises(MessageError, match="重新登录"):
        find_pet_list([])


def test_find_pet_list_gap_before_is_fatal():
    head = POLICY + frame({"_cmd": "x"})
    data = head + frame(pet_list({"id": 1}))
    with pytest.raises(MessageError, match="不完整"):
        find_pet_list([stream(data, gaps=[(len(POLICY), len(POLICY) + 3)])])


def test_find_pet_list_gap_after_is_ignored():
    data = POLICY + frame(pet_list({"id": 1}))
    pl, _ = find_pet_list([stream(data + b"\x00" * 10, gaps=[(len(data), len(data) + 10)])])
    assert pl == [{"id": 1}]


def test_find_pet_list_bad_pl():
    with pytest.raises(MessageError, match="格式"):
        find_pet_list([stream(frame({"_cmd": "2_1_10", "pl": "x"}))])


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
        find_pet_list([old, zero_gap(data, len(POLICY), len(POLICY) + 4)])


def test_gap_on_frame_header_only_stream_says_incomplete():
    data = POLICY + frame({"_cmd": "x"}) + frame(pet_list({"id": 2}))
    with pytest.raises(MessageError, match="不完整"):
        find_pet_list([zero_gap(data, len(POLICY), len(POLICY) + 4)])


def test_gap_after_found_message_in_earlier_stream_is_ignored():
    # 先前的连接在 2_1_10 之后丢包不影响结果
    data = POLICY + frame(pet_list({"id": 1}))
    tail = frame({"_cmd": "y"}) + frame({"_cmd": "z"})
    s = zero_gap(data + tail, len(data), len(data) + 4)
    assert find_pet_list([s])[0] == [{"id": 1}]
