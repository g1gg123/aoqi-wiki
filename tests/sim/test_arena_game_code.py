# -*- coding: utf-8 -*-
"""守阵 → 游戏阵型代码（`arena.game_formation_of` / `arena.detail` 的官方算法版）。

规格：`docs/research/2026-10-18-阵型代码官方算法与守阵修复-规格.md` 第二节 B、第三节。
全部用合成守阵 dict，不读官方资源、不碰 `capture/`。
"""
import json
import os

import pytest

from aoqi_client.formation_code import decode, game_parse
from aoqi_sim import arena


# ---------------------------------------------------------------- 合成守阵

def record(iid, race=7397, name=None, **extra):
    """一条守阵精灵记录（`cl[]` 的一项，字段与抓包同源）。"""
    rec = {"id": iid, "r": race, "lv": 120, "zdl": 31000, "sepi": -1, "cepi": -1, "srpi": -1}
    if name is not None:
        rec["n"] = name
    rec.update(extra)
    return rec


def cf(ps, hero=306362, psychic=806250, tsd="", addpi=6, formation_id=17, **more):
    out = {"ps": ps, "pcs": psychic, "tsd": tsd, "id": formation_id, "lv": 10, "hs": hero,
           "hr": True, "addpi": addpi, "zdl": 378431}
    out.update(more)
    return out


def defend(pets, formation=None, name="合成对手", uid=101, rank=1, **more):
    item = {"name": name, "uid": uid, "rank": rank, "speed": 9344, "power": 378431,
            "formation": formation if formation is not None else cf("11#0#0#0#0#0#0#0#0"),
            "pets": pets, "file": "capture/roster-a-rank-data.json", "raw": {}}
    item.update(more)
    return item


# 0 号格：极（7629 是皮肤，faceId 7607 是另一个皮肤）带契约阿瑞斯（占 2 号格）
# 5 号格：终湮神（fr == r，不写 f）带同格附属
# 7 号格：普通精灵；3 号格在 cf.ps 里写了一个没有记录的实例号（抓包缺记录）
LAB_DEFEND_PETS = [
    record(1801, race=7629, name="极", fr=7607, sepi=1398, cepi=-1),
    record(1398, race=6797, name="阿瑞斯", fr=-1),
    record(1816, race=7600, name="终湮神", fr=7600, sepi=-1, cepi=1815),
    record(1815, race=7576, name="契约兽"),
    record(1818, race=7505, name="路人"),
]
LAB_PS = "1818#1801#1398#1817#0#0#1816#0#0"
LAB_TS = "507396&1801:0$507560&1816:1"


def lab_defend(**more):
    return defend(LAB_DEFEND_PETS, formation=cf(LAB_PS, tsd=LAB_TS), **more)


def by_slot(obj):
    """官方对象 → {格号: 条目}（顺序不参与断言）。"""
    return dict((entry["p"], entry) for entry in obj["ps"])


def test_game_formation_of_matches_official_rules():
    obj, warnings = arena.game_formation_of(lab_defend())
    # 3 号格在 cf.ps 里写了一个没有记录的实例号：只该有这一条提示
    assert warnings == ["守阵 3 号格的精灵记录 1817 不在消息里，已跳过"]
    assert obj["v"] == 0 and obj["i"] == 17 and obj["a"] == 6
    assert obj["sc"]["h"] == {"i": 306362} and obj["sc"]["p"] == {"i": 806250}
    pets = by_slot(obj)
    # 契约精灵不单独占一条 ps：只出现 0、1、6 三条
    assert sorted(pets) == [0, 1, 6]
    # 1 号格：皮肤原值 7629 + f=7607；契约阿瑞斯只写在 a 里（ar=1、a.p 是它自己的 2 号格）
    assert pets[1] == {"p": 1, "r": 7629, "f": 7607, "ar": 1, "a": {"p": 2, "r": 6797}}
    # 6 号格：同格附属 ar=2、a.p 与主人同格；fr == r 不写 f
    assert pets[6] == {"p": 6, "r": 7600, "ar": 2, "a": {"p": 6, "r": 7576}}
    assert pets[0] == {"p": 0, "r": 7505}
    # 元能技：元素技指向站位实例 1801（1 号格）、幻元技指向施放者 1816（6 号格）
    assert obj["sc"]["ts"]["s"] == [{"s": [{"p": 1, "i": 0}], "i": 507396},
                                    {"s": [{"p": 6, "i": 1}], "i": 507560}]


def test_game_formation_of_code_passes_official_check():
    result = game_parse(arena.encode_game_code(lab_defend()))
    assert result["ok"] is True and result["errors"] == [] and result["warnings"] == []


def test_game_formation_of_tsd_skips_empty_segments_and_missing_instances():
    # `$` 开头是空段（跳过）；9999 不在守阵里 → 丢掉该条目、段本身保留（s 为空）
    item = lab_defend()
    item["formation"] = cf(LAB_PS, tsd="$507560&9999:0")
    obj, warnings = arena.game_formation_of(item)
    assert obj["sc"]["ts"]["s"] == [{"s": [], "i": 507560}]
    assert any("9999" in message for message in warnings), warnings
    assert game_parse(arena.encode_game_code(item))["ok"] is True


def test_game_formation_of_tsd_points_at_companion_instance():
    # 幻元技指向同格附属实例 1815 → 取它主人的格子（6 号格）
    item = lab_defend()
    item["formation"] = cf(LAB_PS, tsd="507560&1815:0")
    obj, _warnings = arena.game_formation_of(item)
    assert obj["sc"]["ts"]["s"] == [{"s": [{"p": 6, "i": 0}], "i": 507560}]


def test_game_formation_of_tsd_index_missing_defaults_to_zero():
    item = lab_defend()
    item["formation"] = cf(LAB_PS, tsd="507560&1816")
    obj, warnings = arena.game_formation_of(item)
    assert obj["sc"]["ts"]["s"] == [{"s": [{"p": 6, "i": 0}], "i": 507560}]
    assert any("效果下标" in message for message in warnings), warnings


def test_game_formation_of_bad_skill_id_skips_segment():
    item = lab_defend()
    item["formation"] = cf(LAB_PS, tsd="坏&1816:0")
    obj, warnings = arena.game_formation_of(item)
    assert obj["sc"]["ts"]["s"] == []
    assert any("不是整数" in message for message in warnings), warnings


def test_game_formation_of_zero_hero_and_psychic():
    item = lab_defend()
    item["formation"] = cf(LAB_PS, hero=0, psychic=0)
    obj, _warnings = arena.game_formation_of(item)
    assert obj["sc"]["h"] == {"i": 0} and obj["sc"]["p"] == {"i": 0}


def test_game_formation_of_missing_formation_id_warns_and_uses_17():
    item = lab_defend()
    item["formation"] = cf(LAB_PS)
    item["formation"].pop("id")
    obj, warnings = arena.game_formation_of(item)
    assert obj["i"] == 17
    assert any("cf.id" in message and "17" in message for message in warnings), warnings


def test_game_formation_of_skin_off_uses_base_of():
    bases = {7629: 7532, 6797: 6797, 7600: 7580, 7576: 7573, 7505: 7505}
    obj, warnings = arena.game_formation_of(lab_defend(), skin=False, base_of=bases.get)
    pets = by_slot(obj)
    assert pets[1] == {"p": 1, "r": 7532, "ar": 1, "a": {"p": 2, "r": 6797}}
    assert pets[6] == {"p": 6, "r": 7580, "ar": 2, "a": {"p": 6, "r": 7573}}
    assert all("f" not in entry for entry in obj["ps"])
    # 只剩「3 号格的记录不在消息里」这一条：旧版那条「按 groupRaceId 近似」的噪音提示已删
    assert warnings == ["守阵 3 号格的精灵记录 1817 不在消息里，已跳过"]


def test_game_formation_of_skin_off_without_base_of_raises():
    with pytest.raises(ValueError):
        arena.game_formation_of(lab_defend(), skin=False)


def test_game_formation_of_broken_ps_is_all_empty_with_warning():
    item = lab_defend()
    item["formation"] = cf("11#0#0")
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"] == []
    assert any("ps" in message for message in warnings), warnings
    assert game_parse(arena.encode_game_code(item))["ok"] is True


def test_game_formation_of_missing_records_warn_but_keep_the_rest():
    item = lab_defend()
    item["pets"] = [record(1818, race=7505, name="路人")]
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"] == [{"p": 0, "r": 7505}]
    assert any("不在消息里" in message for message in warnings), warnings


def test_game_formation_of_contract_and_companion_only_writes_summon():
    pets = [record(11, race=6982, sepi=12, cepi=13), record(12, race=7577), record(13, race=7577)]
    item = defend(pets, formation=cf("11#0#0#0#0#0#0#0#12"))
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"][0]["ar"] == 1 and obj["ps"][0]["a"] == {"p": 8, "r": 7577}
    assert any("只导出召唤" in message for message in warnings), warnings


def test_game_formation_of_contract_not_on_board_warns():
    pets = [record(11, race=6982, sepi=12), record(12, race=7577)]
    item = defend(pets, formation=cf("11#0#0#0#0#0#0#0#0"))
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"] == [{"p": 0, "r": 6982}]
    assert any("不在站位上" in message for message in warnings), warnings


def test_game_formation_of_contract_off_board_falls_back_to_companion():
    # 契约精灵不在站位上、又有同格附属：退回写携带，a.p 与主人同格、ar=2
    pets = [record(11, race=6982, sepi=12, cepi=13), record(12, race=7577), record(13, race=7576)]
    item = defend(pets, formation=cf("0#0#0#11#0#0#0#0#0"))
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"] == [{"p": 3, "r": 6982, "ar": 2, "a": {"p": 3, "r": 7576}}]
    assert any("不在站位上" in message for message in warnings), warnings


def test_game_formation_of_minus_one_is_empty_slot():
    # 排位赛守阵用 -1 表示空格，不应报「记录不在消息里」
    pets = [record(11, race=6982)]
    item = defend(pets, formation=cf("-1#11#-1#0#0#0#-1#0#-1"))
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"] == [{"p": 1, "r": 6982}]
    assert warnings == []


def test_game_formation_of_empty_transform_targets_kept():
    # 官方 toObject 对没有目标的元素技也写 `s[]`
    from aoqi_client.formation_code import game_encode
    import base64
    pets = [record(11, race=6982)]
    item = defend(pets, formation=cf("11#0#0#0#0#0#0#0#0", tsd="507616&$"))
    obj, _warnings = arena.game_formation_of(item)
    text = base64.b64decode(game_encode(obj)[2:-6]).decode("ascii")
    assert "ts{s[{s[]i507616}]}" in text


def test_game_formation_of_companion_missing_record_warns():
    pets = [record(11, race=6982, cepi=13)]
    item = defend(pets, formation=cf("11#0#0#0#0#0#0#0#0"))
    obj, warnings = arena.game_formation_of(item)
    assert obj["ps"] == [{"p": 0, "r": 6982}]
    assert any("同格附属记录" in message for message in warnings), warnings


def test_game_formation_of_does_not_change_formation_of():
    """`formation_of` 与 `opponent_of` 保持原样：契约精灵仍单列一条、同格附属挂主人。"""
    item = defend(LAB_DEFEND_PETS, formation=cf(LAB_PS, tsd=LAB_TS))
    formation, _names, warnings = arena.formation_of(item)
    # 3 号格的实例在记录里没有：`formation_of` 照旧记一条中文提示并跳过
    assert any("1817" in message for message in warnings), warnings
    # 契约精灵 1398 单独占一条（2 号格）、主人 1801 不带 `a`——这是改动前的形状
    assert formation["ps"] == [{"p": 0, "r": 7505},
                               {"p": 1, "r": 7629},
                               {"p": 2, "r": 6797},
                               {"p": 6, "r": 7600, "ar": 2, "a": {"p": 6, "r": 7576}}]
    opponent = arena.opponent_of(item)
    assert opponent["cf"] == item["formation"]
    assert set(opponent["records"]) == {1801, 1398, 1816, 1815, 1818}


# ---------------------------------------------------------------- detail / 采集文件

def _write_capture(tmp_path, name="roster-a-rank-data.json"):
    data = {"arena": {"rank_lists": [{"order": 0, "cmd": "16_24_O", "path": ["p"],
                                      "entries": [{"rank": 1, "username": "合成对手", "nick_name": "合成对手"}],
                                      "meta": {}}],
                      "defends": [lab_defend()]},
            "qc": {"rank_lists": [], "defends": []}, "match_rivals": [],
            "commands": {"16_24_O": 1}, "warnings": [], "source": "pcap",
            "job": {"name": "竞技场-经典-战区1", "mode": "arena", "field": "classic", "zone": 1, "top": 5}}
    directory = os.path.join(str(tmp_path), "capture")
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, name), "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)
    return arena.load(directory)


def test_detail_code_is_game_importable(tmp_path):
    data = _write_capture(tmp_path)
    detail = arena.detail(data, "classic-zone1", uid=101)
    result = game_parse(detail["code"])
    assert result["ok"] is True
    pets = by_slot(result["object"])
    assert pets[1] == {"p": 1, "r": 7629, "f": 7607, "ar": 1, "a": {"p": 2, "r": 6797}}
    assert sorted(pets) == [0, 1, 6]
    # 没有 base_of（官方资源不可用）时按记录原样给代码，也没有旧的 code_skin_off 字段
    assert detail["base_applied"] is False and "code_skin_off" not in detail
    assert detail["names"]["7629"] == "极"
    # 缺记录的提示照旧写进 warnings（不影响导入）
    assert any("1817" in message for message in detail["warnings"]), detail["warnings"]


def test_detail_code_with_base_of_is_base_only(tmp_path):
    data = _write_capture(tmp_path)
    bases = {7629: 7532, 6797: 6797, 7600: 7580, 7576: 7573, 7505: 7505}
    names = {7532: "极本体", 7580: "终湮神本体"}
    detail = arena.detail(data, "classic-zone1", uid=101, base_of=bases.get, name_of=names.get)
    assert detail["base_applied"] is True and "code_skin_off" not in detail
    result = game_parse(detail["code"])
    assert result["ok"] is True
    pets = by_slot(result["object"])
    # 主精灵/召唤/同格附属的 r 都是本体，没有任何 f（含 a 里）
    assert pets[1] == {"p": 1, "r": 7532, "ar": 1, "a": {"p": 2, "r": 6797}}
    assert pets[6] == {"p": 6, "r": 7580, "ar": 2, "a": {"p": 6, "r": 7573}}
    assert pets[0] == {"p": 0, "r": 7505}
    assert all("f" not in entry for entry in result["object"]["ps"])
    # 名字换成本体名；图鉴查不到本体名时退回记录名
    assert detail["names"]["7629"] == "极本体" and detail["names"]["7600"] == "终湮神本体"
    assert detail["names"]["6797"] == "阿瑞斯" and detail["names"]["7576"] == "契约兽"
    assert detail["names"]["7505"] == "路人"
    rows = {row["instance_id"]: row for row in detail["pets"]}
    assert rows[1801]["name"] == "极本体" and rows[1801]["base_race_id"] == 7532
    assert rows[1398]["name"] == "阿瑞斯" and rows[1398]["base_race_id"] == 6797
    assert rows[1815]["name"] == "契约兽" and rows[1815]["base_race_id"] == 7573
    assert rows[1818]["name"] == "路人" and rows[1818]["base_race_id"] == 7505


def test_game_formation_of_self_check_failure_goes_to_warnings(monkeypatch):
    """自检失败时照常返回对象，并把 errors 写进 warnings（前缀「阵型代码自检失败：」）。"""
    from aoqi_client import formation_code

    monkeypatch.setattr(formation_code, "game_parse",
                        lambda code: {"ok": False, "version": 2, "object": None,
                                      "errors": ["合成失败"], "warnings": []})
    obj, warnings = arena.game_formation_of(lab_defend())
    assert obj["ps"] and any("阵型代码自检失败：合成失败" in message for message in warnings), warnings
