import base64
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from aoqi_client import formation_code
from aoqi_client.formation_code import (FormationCodeError, build_slots, decode, encode, pets_by_base,
                                        race_info, slot_of, ui_pos)

CODE1 = ("AQe3YwcHNbe3Awcjc0MDN9e3AycjY0OTZ9e3Azcjc1ODBhcjJhe3Azcjc1NzN9fXtwNHI2NTAxfXtwNXI2NDcxfXtw"
         "NnI2NTA2YXIxYXtwOHI2NDg2fX1dc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW3twNGkwfV1pNTA2NDk2"
         "fV19fWExaTE3fQ==LEGEND")
CODE2 = ("AQe3Ywc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW11pNTA2NDk2fV19fXBzW3twMGFyMnI2NzY0YXtwMH"
         "I3MzQ2fX17cDJyNjQ5Nn17cDNhcjJyNzA3OGF7cDNyNjg2Mn19e3A0YXIycjc1ODBhe3A0cjc1NzN9fXtwNXI2NDcx"
         "fXtwNnI2NTA2YXtwOHI2NDg2fX1dYTFpMTd9LEGEND")


def code_of(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def test_decode_code1():
    d = decode(CODE1)
    assert d["v"] == 0 and d["a"] == 1 and d["i"] == 17
    assert [(e["p"], e["r"]) for e in d["ps"]] == [(0, 7403), (2, 6496), (3, 7580), (4, 6501),
                                                    (5, 6471), (6, 6506)]
    assert d["ps"][2]["ar"] == 2 and d["ps"][2]["a"] == {"p": 3, "r": 7573}
    assert d["ps"][5]["ar"] == 1 and d["ps"][5]["a"] == {"p": 8, "r": 6486}
    assert d["sc"] == {"h": {"i": 306486}, "p": {"i": 806477},
                       "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}}


def test_decode_code2_key_order_varies():
    d = decode("  " + CODE2 + "\n")
    e = {x["p"]: x for x in d["ps"]}
    assert e[3] == {"p": 3, "ar": 2, "r": 7078, "a": {"p": 3, "r": 6862}}
    assert e[6] == {"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}}
    assert d["sc"]["ts"]["s"][0]["s"] == []


def test_decode_without_padding_and_negative():
    code = code_of("{x-5y[1{}]}")
    assert decode(code.replace("=", "")) == {"x": -5, "y": [1, {}]}


@pytest.mark.parametrize("code, msg", [
    ("", "AQ 开头"),
    ("XX" + CODE1[2:], "AQ 开头"),
    (CODE1[:-6], "LEGEND 结尾"),
    ("AQ=AAALEGEND", "Base64"),
    (code_of("{p0r}"), "第 5 个字符处应为数字、{ 或 \\["),
    (code_of("{p0r1"), "第 6 个字符处应为键名或 }，实际是 已到结尾"),
    (code_of("{P0}"), "第 2 个字符处应为键名或 }，实际是 'P'"),
    (code_of("{p0}x"), "第 5 个字符处应为结尾"),
    (code_of("[1"), "应为\\]"),
    (code_of("5"), "不是对象"),
])
def test_decode_errors(code, msg):
    with pytest.raises(FormationCodeError, match=msg):
        decode(code)


def test_ui_pos_matches_game_layout():
    assert slot_of(0, 0) == 6 and slot_of(0, 2) == 0 and slot_of(2, 1) == 5
    for n in range(9):
        assert slot_of(*ui_pos(n)) == n


INFO = race_info({
    "a": {"raceId": 7403, "orgName": "[灵初]虚构神权·奈非利塔", "groupRaceId": 0, "quality": "SP"},
    "b": {"raceId": 7405, "orgName": "慵懒浮梦·奈非利塔", "groupRaceId": "7403", "quality": "x"},
    "c": {"raceId": 6496, "orgName": "[灵初]追梦引航·王者", "groupRaceId": None, "quality": "S"},
    "d": {"raceId": 6499, "orgName": "罪犯克星·王者", "groupRaceId": 6496},
    "e": {"raceId": 6506, "orgName": "[灵初]坚毅磐心·炼金", "groupRaceId": 0},
    "f": {"raceId": 6486, "orgName": "[灵初]极睿知渊·哆啦", "groupRaceId": 0},
    "g": {"raceId": 6489, "orgName": "宅宅天堂·哆啦", "groupRaceId": 6486},
    "h": {"raceId": 7580, "orgName": "[灵初]断界终湮·路因加德", "groupRaceId": 0},
    "i": {"raceId": 7573, "orgName": "[灵初]终湮魔誓·路因加德", "groupRaceId": 0},
    "j": {"raceId": "bad"},
})


def pet(iid, name, rid, power=100):
    return {"instance_id": iid, "name": name, "race_id": rid, "power": power}


PETS = [pet(1, "慵懒浮梦·奈非利塔", 7405), pet(2, "罪犯克星·王者", 6499), pet(3, "宅宅天堂·哆啦", 6489),
        pet(4, "[灵初]终湮魔誓·路因加德", 7573), pet(5, "神秘", 9999)]


def test_race_info():
    assert INFO[7405] == {"name": "慵懒浮梦·奈非利塔", "quality": "x", "base": 7403, "sex": None}
    assert INFO[6496]["base"] == 6496 and INFO[6499]["quality"] == ""
    assert len(INFO) == 9


def test_race_info_follows_group_chain_and_keeps_skin_sex():
    records = {
        "skin": {"raceId": 7317, "groupRaceId": "7315", "sex": 0},
        "middle": {"raceId": 7315, "groupRaceId": 7301, "sex": 1},
        "root": {"raceId": 7301, "groupRaceId": 0, "sex": 1},
        "self": {"raceId": 2983, "groupRaceId": 2983, "sex": "0.5"},
        "missing": {"raceId": 8101, "groupRaceId": "9999", "sex": "1"},
        "cycle-a": {"raceId": 8201, "groupRaceId": 8202, "sex": 0},
        "cycle-b": {"raceId": 8202, "groupRaceId": 8201, "sex": 1},
        "cycle-tail": {"raceId": 8200, "groupRaceId": 8201, "sex": 0},
        "female": {"raceId": 8301, "groupRaceId": "", "sex": "0"},
        "male": {"raceId": 8302, "groupRaceId": None, "sex": 1},
        "unknown": {"raceId": 8303, "groupRaceId": "0", "sex": 0.6},
        "absent": {"raceId": 8304, "groupRaceId": 0},
    }

    info = race_info(records)

    assert info[7317]["base"] == 7301
    assert info[7315]["base"] == 7301
    assert info[2983]["base"] == 2983
    assert info[8101]["base"] == 9999            # 指向图鉴里没有的记录：取该引用
    assert info[8201]["base"] == 8202
    assert info[8200]["base"] == 8202            # 成环：停在环内最后访问的节点
    assert info[7317]["sex"] == "女" and info[7315]["sex"] == "男"
    assert info[8301]["sex"] == "女" and info[8302]["sex"] == "男"
    assert info[2983]["sex"] == "无" and info[8303]["sex"] == "无"
    assert info[8304]["sex"] is None


def test_pets_by_base():
    g = pets_by_base(PETS, INFO)
    assert [p["instance_id"] for p in g[7403]] == [1]
    assert [p["instance_id"] for p in g[9999]] == [5]       # 图鉴里没有：以自身为本体


def build(text, pets=PETS):
    return build_slots(decode(code_of(text)), pets_by_base(pets, INFO), INFO)


def test_build_slots_basic_and_unowned():
    slots, w = build("{ps[{p0r7403}{p2r6496}{p6r6506}]}")
    assert len(slots) == 9 and w == []
    s0 = slots[0]
    assert (s0["row"], s0["col"], s0["base_name"], s0["pet"]["name"]) == (1, 3, "[灵初]虚构神权·奈非利塔",
                                                                         "慵懒浮梦·奈非利塔")
    assert slots[6]["pet"] is None and slots[6]["notes"] == ["未拥有"]
    assert slots[1]["base_race_id"] is None and slots[1]["notes"] == []


def test_build_slots_shenshi_same_slot():
    slots, w = build("{ps[{p3ar2r7580a{p3r7573}}]}")
    s = slots[3]
    assert (s["link_type"], s["link_name"], s["link_pet"]["instance_id"]) == ("神使", "[灵初]终湮魔誓·路因加德", 4)
    assert s["pet"] is None and w == []
    assert sum(1 for x in slots if x["base_race_id"]) == 1          # 神使不另占一格


def test_build_slots_summon_and_contract_other_slot():
    slots, _ = build("{ps[{p6r6506ar1a{p8r6486}}]}")
    assert slots[6]["link_type"] == "召唤" and slots[6]["link_pet"]["name"] == "宅宅天堂·哆啦"
    assert slots[8]["pet"]["name"] == "宅宅天堂·哆啦" and slots[8]["notes"] == ["由 6 号格召唤"]
    slots, _ = build("{ps[{p8r6486}{p6r6506a{p8r6486}}]}")
    assert slots[6]["link_type"] == "契约" and slots[8]["notes"] == ["契约于 6 号格"]


def test_build_slots_link_before_owner_in_array():
    # 关联精灵所在格子的主站位出现在数组更后面，也不应报冲突
    slots, w = build("{ps[{p6r6506ar1a{p8r6486}}{p8r6486}]}")
    assert w == [] and slots[8]["notes"] == ["由 6 号格召唤"]


def test_build_slots_conflict_and_unknown_ar():
    slots, w = build("{ps[{p8r6496}{p6r6506ar7a{p8r6486}}]}")
    assert slots[6]["link_type"] == "未知(7)"
    assert any("ar=7" in x for x in w) and any("8 号格站的是 6496" in x for x in w)
    assert slots[8]["notes"] == ["未知(7)：关联于 6 号格"]


def test_build_slots_multiple_candidates_and_unknown_race():
    pets = PETS + [pet(9, "[灵初]虚构神权·奈非利塔", 7403, power=500)]
    slots, w = build("{ps[{p0r7403}{p1r1234}]}", pets)
    assert slots[0]["pet"]["instance_id"] == 9
    assert slots[0]["notes"] == ["另有候选：慵懒浮梦·奈非利塔(1)"]
    assert slots[1]["base_name"] == "未知" and any("1234" in x for x in w)


def test_build_slots_duplicate_slot():
    slots, w = build("{ps[{p0r6496}{p0r7403}]}")
    assert slots[0]["base_race_id"] == 7403 and slots[0]["notes"] == []
    assert any("重复" in x for x in w)


@pytest.mark.parametrize("text, msg", [
    ("{v0}", "没有站位数组"),
    ("{ps[{p9r1}]}", "不在 0–8"),
    ("{ps[{r1}]}", "不在 0–8"),
    ("{ps[{p1}]}", "缺少本体"),
    ("{ps[{p1r6506a{p11r1}}]}", "关联精灵的格子编号"),
])
def test_build_slots_bad_structure(text, msg):
    with pytest.raises(FormationCodeError, match=msg):
        build(text)


def test_real_code_end_to_end():
    slots, w = build_slots(decode(CODE1), pets_by_base(PETS, INFO), INFO)
    assert slots[2]["pet"]["name"] == "罪犯克星·王者"
    assert slots[3]["link_type"] == "神使"
    assert slots[6]["link_type"] == "召唤" and slots[6]["pet"] is None
    assert slots[8]["pet"]["name"] == "宅宅天堂·哆啦" and slots[8]["notes"] == ["由 6 号格召唤"]
    assert [s["slot"] for s in slots if s["base_race_id"] is None] == [1, 7]
    assert any("6501" in x for x in w)          # INFO 里没有 6501 / 6471


def test_decode_ignores_invisible_and_inner_whitespace():
    # 审查（上调为 Important）：从微信 / QQ 复制时常夹带 BOM、零宽字符、中间换行
    messy = "﻿" + CODE1[:40] + "\r\n " + CODE1[40:80] + "​" + CODE1[80:] + "　"
    assert decode(messy) == decode(CODE1)


@pytest.mark.parametrize("code", ["AQ…LEGEND", "AQ...LEGEND"])
def test_decode_explains_document_ellipsis_placeholder(code):
    with pytest.raises(FormationCodeError) as exc_info:
        decode(code)
    assert "省略号" in str(exc_info.value)
    assert "占位符" in str(exc_info.value)


def test_decode_normalizes_fullwidth_base64_characters():
    fullwidth = CODE1.replace("AQ", "ＡＱ", 1).replace("=", "＝", 1)
    assert decode(fullwidth) == decode(CODE1)


def test_decode_reports_original_position_of_unrecognized_character():
    body = CODE1[len("AQ"):-len("LEGEND")]
    insert_at = len(body) // 2
    code = "AQ" + body[:insert_at] + "中" + body[insert_at:] + "LEGEND"
    expected_position = len("AQ") + insert_at + 1
    with pytest.raises(FormationCodeError) as exc_info:
        decode(code)
    assert "中" in str(exc_info.value)
    assert "第 %d 个字符" % expected_position in str(exc_info.value)


@pytest.mark.parametrize("code", [CODE1, CODE2])
def test_encode_round_trips_real_codes(code):
    d = decode(code)
    assert decode(encode(d)) == d


def test_encode_matches_compact_text_and_padding():
    d = {"v": 0, "ps": [{"p": 0, "r": 7403}, {"p": 6, "r": 6506, "ar": 1, "a": {"p": 8, "r": 6486}}],
         "sc": {"h": {"i": 306486}, "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}}, "a": 1, "i": 17}
    code = encode(d)
    assert code.startswith("AQ") and code.endswith("LEGEND")
    body = code[2:-6]
    assert len(body) % 4 == 0                      # 保留 = 填充，与游戏导出一致
    assert base64.b64decode(body).decode("ascii") == (
        "{v0ps[{p0r7403}{p6r6506ar1a{p8r6486}}]sc{h{i306486}ts{s[{s[{p4i0}]i506496}]}}a1i17}")


@pytest.mark.parametrize("bad", [{"ps": "x"}, {"Ab": 1}, {"ps": [1.5]}, {"ps": [True]}, [], {"ps": [[1, 2]]}])
def test_encode_rejects_unencodable(bad):
    with pytest.raises(FormationCodeError):
        encode(bad)


def test_reconstruct_attacker_formation_code_from_real_battle():
    """真实战报 + 真实背包 → 反编阵型码，四道自检全过（缺省项如实列出）。

    只读仓库里的真实数据；文件不存在就跳过（与同目录的冒烟测试同一条红线）。
    """
    inspection_path = os.path.join(ROOT, "data", "pvp_benchmarks", "battles",
                                   "bi_44640524400", "battle-inspection.json")
    roster_path = os.path.join(ROOT, "output", "roster.json")
    if not (os.path.isfile(inspection_path) and os.path.isfile(roster_path)):
        pytest.skip("没有真实战报 / 背包，跳过")
    inspection = json.load(open(inspection_path, encoding="utf-8-sig"))
    roster = json.load(open(roster_path, encoding="utf-8-sig"))
    battle = inspection["battles"][0]
    # 契约精灵的归属要官方召唤表、皮肤归本体要图鉴；缓存不可用就跳过（不联网、不伪造）
    from tools.air_pvp_export import _official_sources
    dictionary, summoners = _official_sources(os.path.join(ROOT, "cache"))
    if not dictionary or not summoners:
        pytest.skip("官方资源缓存不可用，跳过需要召唤表的反编测试")
    result = formation_code.reconstruct_attacker_formation_code(
        battle, 0, roster, dictionary=dictionary, summoners=summoners)
    assert result["ok"] is True
    code = result["code"]
    assert code.startswith("AQ") and code.endswith("LEGEND")
    verify = result["verify"]
    assert verify["decode_ok"] is True and verify["encode_round_trip"] is True
    assert verify["game_parse_ok"] is True
    # 战报不携带的字段必须如实列进缺省项，而不是悄悄补 0
    assert any("sc.p（生效通灵技）" == item for item in result["missing_fields"])
    assert any("sc.ts" in item for item in result["missing_fields"])
    assert any("a（阵型加成档位 addpi）" == item for item in result["missing_fields"])
    # 契约/召唤精灵按召唤表归到唯一主人（0 号格），并占自己的格
    decoded = formation_code.decode(code)
    by_slot = dict((entry["p"], entry) for entry in decoded["ps"])
    # 契约精灵 6569 是皮肤，`r` 写本体 6567、`f` 记皮肤号（与官方导出一致）
    assert by_slot[0].get("a") == {"p": 6, "r": 6567, "f": 6569}
    assert by_slot[0].get("ar") == 1
    # 开战后登场/克隆单位不占格
    assert 3 not in by_slot and 7 not in by_slot


def test_reconstruct_refuses_without_roster():
    """没有背包就反编不了（实例号换不出种族），必须返回失败结构而不是拼半个码。"""
    battle = {"raw": {"or": {"team": [{"players": [{"name": "我", "hs": 306553, "fm": 17,
                                          "cts": [{"id": 1, "raceId": 7396, "x": 0, "y": 0}]}]}]}}}
    result = formation_code.reconstruct_attacker_formation_code(battle, 0, {})
    assert result["ok"] is False and result["code"] is None
    assert "背包" in result["failure"]
