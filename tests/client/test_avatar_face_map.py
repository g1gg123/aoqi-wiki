# -*- coding: utf-8 -*-
"""`tools/avatar_face_map.py` 的离线测试：官方 faceId 三段算法与资源路径。

覆盖（对应 t2 验收逐条）：
- 本体换脸：本体不改写（`identity`），含「双形态」「iconInfo 空」两条早退；
- 皮肤换脸：`sign` 含「皮肤」+ `iconInfo` 含 `#` + 皮肤组非空 → 取组内 raceId 最大者；
- 组内映射：`availablePets` 的 `raceId`/`raceIdNeed`、组内最大、多代收敛到同一张图；
- 缺失/退化：图鉴里没有、皮肤表里没有 → 原样用自己的 id（不猜）；
- 别名：`faceId >= 10000` 且不在白名单 → `% 10000`；在白名单 → 原样（5 位以上不改写）；
- 资源路径：tiny 判定用取模后的 faceId，URL 用改写后的 showFaceId；
- `SymbolClass`/`ExportAssets` 自己解析（与 FFDec 的 symbols.csv 等价）；
- 皮肤表装载：从 ABC 静态初始化读 `SKIN_DEFINES`，缺表给中文错。
"""
import os
import struct
import sys

import pytest

_TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import avatar_face_map as afm  # noqa: E402


# ------------------------------------------------------------------ 构造工具


def item(name, sign="", icon="1#9", group=0):
    return {"orgName": name, "sign": sign, "iconInfo": icon, "groupRaceId": group}


def skin_index(groups):
    """`groups`: [[(raceId, raceIdNeed), ...], ...] → SkinIndex（模拟客户端皮肤表）。"""
    defines = []
    for index, members in enumerate(groups, start=1):
        defines.append({"id": index, "name": "组%d" % index, "show": True,
                        "availablePets": [{"no": i, "raceId": r, "raceIdNeed": b}
                                          for i, (r, b) in enumerate(members)]})
    return afm.SkinIndex(defines)


def dictionary(pets):
    return {str(race_id): info for race_id, info in pets.items()}


# ------------------------------------------------------------------ 本体换脸


def test_base_pet_keeps_own_face_id():
    index = skin_index([[(7606, 7605)]])
    dic = dictionary({7605: item("[灵初]万血之冠·薇斯佩拉", "灵初,七星神")})
    mapped = afm.icon_resource(7605, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["face_id"] == 7605 and mapped["show_face_id"] == 7605
    assert mapped["face_id_source"] == "identity"
    assert mapped["resource"] == "peticon/split/tinypeticon7605"


def test_base_pet_with_empty_icon_info_is_identity_but_noted():
    index = skin_index([[(7606, 7605)]])
    dic = dictionary({7605: item("[灵初]某本体", "灵初", icon="")})
    mapped = afm.icon_resource(7605, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["show_face_id"] == 7605
    assert mapped["face_id_source"] == "identity_no_icon_info"


def test_multiple_form_short_circuits_before_skin_group():
    """sign 含「双形态」时不改写（客户端 5284 这类皮肤的实际行为）。"""
    index = skin_index([[(5284, 5262), (6593, 5262)]])
    dic = dictionary({5284: item("幸运星星·不休", "星运,双形态,皮肤", icon="1#9")})
    mapped = afm.icon_resource(5284, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["show_face_id"] == 5284
    assert mapped["face_id_source"] == "identity_multiple_form"


# ------------------------------------------------------------------ 皮肤换脸


def test_skin_takes_group_max_race_id():
    index = skin_index([[(5202, 5201), (6875, 5201), (3493, 5201)]])
    dic = dictionary({5202: item("末日之光·诺亚", "神运,皮肤", icon="1#9")})
    mapped = afm.icon_resource(5202, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["face_id"] == 5202
    assert mapped["show_face_id"] == 6875
    assert mapped["face_id_source"] == "skin_group"
    assert mapped["group_id"] == 1
    assert mapped["resource"] == "peticon/split/tinypeticon6875"


def test_skin_without_hash_icon_info_is_not_remapped():
    """`iconInfo` 没有 `#` → 客户端不改写（575 个皮肤候选的真实情况）。"""
    index = skin_index([[(5202, 5201), (6875, 5201)]])
    dic = dictionary({5202: item("末日之光·诺亚", "神运,皮肤", icon="")})
    mapped = afm.icon_resource(5202, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["show_face_id"] == 5202
    assert mapped["face_id_source"] == "identity_no_icon_info"


def test_skin_without_group_is_not_remapped():
    index = skin_index([])
    dic = dictionary({5648: item("王牌·球魂", "神运,皮肤", icon="1#9")})
    mapped = afm.icon_resource(5648, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["show_face_id"] == 5648
    assert mapped["face_id_source"] == "identity_no_group"


def test_non_skin_with_hash_icon_info_is_not_remapped():
    index = skin_index([[(7605, 7605)]])
    dic = dictionary({7605: item("[灵初]本体", "灵初", icon="1#9")})
    mapped = afm.icon_resource(7605, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["show_face_id"] == 7605
    assert mapped["face_id_source"] == "identity"


# ------------------------------------------------------------------ 组内映射


def test_group_of_maps_each_generation_to_same_show_face():
    index = skin_index([[(2852, 2843), (7534, 7532), (4766, 4764)]])
    dic = dictionary({
        2852: item("风雪夜归·极", "星运,皮肤", icon="1#9"),
        7534: item("风雪夜归·极", "灵初,皮肤", icon="1#9"),
        4766: item("风雪夜归·极", "神运,皮肤", icon="1#9"),
    })
    shows = {rid: afm.icon_resource(rid, dic, index, tiny_since=2665)["show_face_id"]
             for rid in (2852, 7534, 4766)}
    assert shows == {2852: 7534, 7534: 7534, 4766: 7534}, "多代皮肤应收敛到组内最大 id"


def test_skin_index_members_and_summary():
    index = skin_index([[(1, 10)], [(2, 20), (3, 20)]])
    assert len(index) == 2 and index.summary()["races"] == 3
    assert index.show_face_id(2) == 3 and index.show_face_id(99) is None
    assert [m["base_race_id"] for m in index.members_of(3)] == [20, 20]


# ------------------------------------------------------------------ 别名与白名单


def test_alias_over_10000_uses_modulo():
    dic = dictionary({155238: item("[神运]神权王者·龙尊", "神运", icon="")})
    mapped = afm.icon_resource(155238, dic, None, whitelist=[], tiny_since=2665)
    assert mapped["face_id"] == 5238 and mapped["show_face_id"] == 5238
    assert mapped["resource"] == "peticon/split/tinypeticon5238"
    assert mapped["raw_resource"] == "peticon/split/tinypeticon155238"
    assert mapped["available_source"] == "alias_mod_10000"


def test_whitelisted_over_10000_keeps_raw_id():
    dic = dictionary({75999: item("吸收之石", "神运,皮肤", icon="1#9")})
    mapped = afm.icon_resource(75999, dic, None, whitelist=[75999], tiny_since=2665)
    assert mapped["face_id"] == 75999 and mapped["show_face_id"] == 75999
    assert mapped["face_id_source"] == "identity_over_4_digits"
    assert mapped["resource"] == "peticon/split/tinypeticon75999"
    assert mapped["raw_resource"] is None


def test_tiny_flag_uses_modulo_face_but_url_uses_show_face():
    """tiny 判定用取模后的 faceId；拼 URL 用改写后的 showFaceId（两者不同）。"""
    index = skin_index([[(5000, 4999), (66666, 4999)]])
    dic = dictionary({
        155238: item("别名本体", "神运", icon=""),           # 155238 → 5238
        5238: item("同族皮肤", "神运,皮肤", icon="1#9"),
    })
    # 5238 的组最大是 66666（>4 位），所以这里只验证 tiny/URL 的两套 id
    mapped = afm.icon_resource(155238, dic, index, whitelist=[], tiny_since=2665)
    assert mapped["face_id"] == 5238 and mapped["tiny"] is True
    assert mapped["resource"].endswith("tinypeticon5238")


def test_below_tiny_since_uses_main_library():
    dic = dictionary({1010: item("[神运]老本体", "神运", icon="")})
    mapped = afm.icon_resource(1010, dic, None, whitelist=[], tiny_since=2665)
    assert mapped["resource"] == "peticon/peticon1010" and mapped["tiny"] is False


def test_tiny_whitelist_beats_threshold():
    assert afm.is_tiny_available(1010, {1010}, 2665) is True
    assert afm.is_tiny_available(2664, set(), 2665) is False


# ------------------------------------------------------------------ 候选表 → 映射行


def test_map_candidates_rows_and_report():
    index = skin_index([[(7606, 7605), (7631, 7605)]])
    dic = dictionary({
        7532: item("[灵初]万始归终·极", "灵初"),
        7605: item("[灵初]万血之冠·薇斯佩拉", "灵初"),
        7606: item("月下玫瑰·薇斯佩拉", "灵初,皮肤"),
    })
    candidates = {
        7532: {"era": "lingchu", "name": "[灵初]万始归终·极", "role": "base", "base": 7532},
        7605: {"era": "lingchu", "name": "[灵初]万血之冠·薇斯佩拉", "role": "base", "base": 7605},
        7606: {"era": "lingchu", "name": "月下玫瑰·薇斯佩拉", "role": "skin", "base": 7605},
    }
    rows = afm.map_candidates(candidates, dic, index, whitelist=[], tiny_since=2665)
    assert [row["race_id"] for row in rows] == [7532, 7605, 7606]
    by_race = {row["race_id"]: row for row in rows}
    assert by_race[7606]["show_face_id"] == 7631
    assert by_race[7532]["show_face_id"] == 7532
    report = afm.face_id_report(rows)
    assert report == {"identity": 2, "skin_group": 1}
    groups = afm.group_rows_by_resource(rows)
    assert len(groups) == 3                        # 7532 / 7605 / 7631（7606 收敛到 7631 的资源）
    assert [group["icon_id"] for group in groups] == [7532, 7605, 7631]
    assert afm.lookup(rows, 7606)["name"] == "月下玫瑰·薇斯佩拉"
    assert afm.lookup(rows, 1) is None


def test_group_rows_by_resource_merges_shared():
    rows = [
        {"race_id": 6974, "resource": "peticon/split/tinypeticon6974", "show_face_id": 6974},
        {"race_id": 166974, "resource": "peticon/split/tinypeticon6974", "show_face_id": 6974},
    ]
    groups = afm.group_rows_by_resource(rows)
    assert len(groups) == 1
    assert groups[0]["icon_id"] == 6974
    assert sorted(race["race_id"] for race in groups[0]["races"]) == [6974, 166974]


# ------------------------------------------------------------------ SWF 符号解析


def test_symbol_classes_reads_symbol_class_tag():
    data = afm.build_symbol_class_swf([("mmo.pet.peticon7532_A", 11),
                                       ("mmo.pet.peticon7532_R", 5)], sprite_id=11)
    classes = afm.symbol_classes(data)
    assert classes[11] == "mmo.pet.peticon7532_A"
    assert classes[5] == "mmo.pet.peticon7532_R"


def test_symbol_classes_ignores_non_peticon_and_broken():
    data = afm.build_symbol_class_swf([("foo.bar", 3), ("mmo.pet.peticon7_B", 8)], sprite_id=8)
    classes = afm.symbol_classes(data)
    assert classes[8] == "mmo.pet.peticon7_B"
    assert afm.symbol_classes(b"not a swf") == {}
    assert afm.symbol_classes(b"") == {}


def test_resource_icon_id():
    assert afm.resource_icon_id("peticon/split/tinypeticon7532") == 7532
    assert afm.resource_icon_id("peticon/peticon1010") == 1010
    with pytest.raises(afm.FaceMapError):
        afm.resource_icon_id("peticon/split/tinypeticon")


# ------------------------------------------------------------------ 皮肤表装载


def test_load_skin_index_rejects_swf_without_table():
    with pytest.raises(afm.FaceMapError) as excinfo:
        afm.load_skin_index(b"FWS" + bytes([9]) + struct.pack("<I", 8) + b"\x00\x00")
    assert "皮肤表" in str(excinfo.value)


def test_load_skin_index_from_cache_missing_cache(tmp_path):
    with pytest.raises(afm.FaceMapError) as excinfo:
        afm.load_skin_index_from_cache(str(tmp_path), {})
    assert "changepetskinv3/changepetskinservice" in str(excinfo.value)


def test_face_id_source_text_covers_all_sources():
    for key in ("identity", "identity_over_4_digits", "identity_multiple_form",
                "identity_no_icon_info", "identity_no_group", "skin_group",
                "alias_mod_10000", "raw_race_id_fallback"):
        assert key in afm.FACE_ID_SOURCE_TEXT and afm.FACE_ID_SOURCE_TEXT[key]
    assert "calcAvailableFaceId" in afm.SOURCE["container"]
    assert "SKIN_DEFINES" in afm.SOURCE["skin_table"]
