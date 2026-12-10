# -*- coding: utf-8 -*-
"""已解码消息序列的共享纯函数：memlive 流式消费与 pcap find_pet_records 同口径。"""
import pytest

from aoqi_client import memlive
from aoqi_client.gamemsg import MessageError, extract_pet_records_from_messages, find_pet_records
from aoqi_client.pcap import Stream
from tests.client.netbuild import frame


def pet_list(*pets):
    return {"_cmd": "2_1_10", "pl": list(pets), "ppc": str(len(pets))}


def pet_view(pet):
    return {"_cmd": "2_1_R", "r": 1, "p": pet}


def stream(data, gaps=None):
    return Stream(("s", 8000, "c", 1), data, gaps or [], 0.0)


def test_roster_commands_constants():
    assert memlive.ROSTER_COMMANDS == ("2_1_10", "2_1_R", "2_1_S")
    assert memlive.WATCH_COMMANDS == (
        "16_24_A", "16_24_E", "16_24_F", "16_24_L", "16_24_O",
        "16_6_0", "16_6_2", "16_6_5", "16_6_6", "16_6_7", "16_6_10", "16_6_11")


def test_extract_last_backpack_and_pack_priority():
    records, warehouse, warnings = extract_pet_records_from_messages([
        pet_view({"id": 1, "n": "仓库早"}),
        pet_list({"id": 1, "n": "旧背包"}),
        pet_list({"id": 1, "n": "背包一"}, {"id": 2, "n": "背包二"}),
        pet_view({"id": 2, "n": "仓库晚"}),
    ])
    assert records == [({"id": 1, "n": "背包一"}, "背包"), ({"id": 2, "n": "仓库晚"}, "仓库")]
    assert warehouse is None and warnings == []


def test_extract_only_views_last_duplicate_first_order():
    records, _, warnings = extract_pet_records_from_messages([
        pet_view({"id": 2, "n": "旧二"}), pet_view({"id": 1, "n": "一"}),
        pet_view({"id": 2, "n": "新二"})])
    assert records == [({"id": 2, "n": "新二"}, "仓库"), ({"id": 1, "n": "一"}, "仓库")]
    assert warnings == []


def test_extract_warehouse_last_and_bad_arrays():
    records, warehouse, warnings = extract_pet_records_from_messages([
        pet_list({"id": 1}),
        {"_cmd": "2_1_S", "es": [{"id": 9}], "ns": []},
        {"_cmd": "2_1_S", "es": [{"id": 1}], "ns": "坏"},
    ])
    assert records == [({"id": 1}, "背包")]
    assert warehouse == {"elite": [{"id": 1}], "normal": []}
    assert len(warnings) == 1 and "ns" in warnings[0]


def test_extract_bad_pl_is_warning_not_raise():
    records, warehouse, warnings = extract_pet_records_from_messages([
        {"_cmd": "2_1_10", "pl": "bad"}, pet_view({"id": 5})])
    assert records == [({"id": 5}, "仓库")]
    assert warehouse is None
    assert warnings and "pl" in warnings[0]


def test_extract_bad_view_skipped_with_warning():
    records, _, warnings = extract_pet_records_from_messages([
        {"_cmd": "2_1_R", "p": []}, {"_cmd": "2_1_R", "p": {"n": "无ID"}},
        pet_view({"id": 5})])
    assert records == [({"id": 5}, "仓库")]
    assert len(warnings) == 2


def test_extract_empty_and_irrelevant_do_not_raise():
    assert extract_pet_records_from_messages([]) == ([], None, [])
    assert extract_pet_records_from_messages([{"_cmd": "x"}, None, "坏", 42]) == ([], None, [])
    assert extract_pet_records_from_messages([{"_cmd": "2_1_S", "es": [], "ns": []}]) == (
        [], {"elite": [], "normal": []}, [])


def test_extract_matches_find_pet_records_on_valid_fixtures():
    fixtures = [
        [pet_view({"id": 1, "n": "仓"}), pet_list({"id": 1, "n": "包"}, {"id": 2}), pet_view({"id": 2, "n": "仓2"})],
        [pet_list({"id": 3}), pet_view({"id": 4})],
        [pet_view({"id": 2, "n": "旧"}), pet_view({"id": 1}), pet_view({"id": 2, "n": "新"})],
    ]
    for messages in fixtures:
        data = b"".join(frame(m) for m in messages)
        expected = find_pet_records([stream(data)])
        assert extract_pet_records_from_messages(messages) == expected


def test_find_bad_pl_still_raises_message_error():
    with pytest.raises(MessageError, match="格式"):
        find_pet_records([stream(frame({"_cmd": "2_1_10", "pl": "x"}))])
