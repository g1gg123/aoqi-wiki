# -*- coding: utf-8 -*-
"""官方阵型代码算法（`formation_code` 第二节）：导入检查、逐字编码、内部阵型规范化。

规格：`docs/research/2026-10-18-阵型代码官方算法与守阵导出修复-规格.md` 第二、三节。
`decode`/`encode` 的既有行为不动，这里只测新增的 `game_*` / `to_game`。
"""
import base64
import json

import pytest

from aoqi_client.formation_code import (GAME_LATEST_VERSION, FormationCodeError, decode, game_encode,
                                        game_extend, game_parse, to_game)

# 游戏导出的真实代码（与 `tests/client/test_formation_code.py::CODE1` 同一条）
CODE1 = ("AQe3YwcHNbe3Awcjc0MDN9e3AycjY0OTZ9e3Azcjc1ODBhcjJhe3Azcjc1NzN9fXtwNHI2NTAxfXtwNXI2NDcxfXtw"
         "NnI2NTA2YXIxYXtwOHI2NDg2fX1dc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW3twNGkwfV1pNTA2NDk2"
         "fV19fWExaTE3fQ==LEGEND")
# 旧测试手写的合成串：`ps[5]` 有 `a` 却没有 `ar`，按官方规则导入会失败
CODE2 = ("AQe3Ywc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW11pNTA2NDk2fV19fXBzW3twMGFyMnI2NzY0YXtwMH"
         "I3MzQ2fX17cDJyNjQ5Nn17cDNhcjJyNzA3OGF7cDNyNjg2Mn19e3A0YXIycjc1ODBhe3A0cjc1NzN9fXtwNXI2NDcx"
         "fXtwNnI2NTA2YXtwOHI2NDg2fX1dYTFpMTd9LEGEND")

CODE1_OBJECT = {
    "v": 0,
    "ps": [
        {"p": 0, "r": 7403},
        {"p": 2, "r": 6496},
        {"p": 3, "r": 7580, "a": {"p": 3, "r": 7573}, "ar": 2},
        {"p": 4, "r": 6501},
        {"p": 5, "r": 6471},
        {"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}, "ar": 1},
    ],
    "sc": {"h": {"i": 306486}, "p": {"i": 806477}, "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}},
    "a": 1,
    "i": 17,
}


def code_of(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def compact_of(code):
    """代码 → 紧凑文本（用来核对键顺序）。"""
    return base64.b64decode(code[2:-6]).decode("ascii")


# ---------------------------------------------------------------- game_extend

def test_game_extend_makes_json_with_negative_numbers():
    text = game_extend("{v0ps[{p0r1}]a-1i17}")
    assert json.loads(text) == {"v": 0, "ps": [{"p": 0, "r": 1}], "a": -1, "i": 17}


def test_game_extend_three_steps_order():
    # 冒号 → 逗号 → 引号；顺序换了就会把 `-1` 里的 `1` 也当成键的结尾
    assert game_extend("{a-1b2}") == '{"a":-1,"b":2}'
    assert game_extend("{}[]") == '{}[]'


# ---------------------------------------------------------------- game_parse

def test_game_parse_code1_matches_official_object():
    result = game_parse(CODE1)
    assert result["ok"] is True and result["version"] == 2 and result["errors"] == []
    assert result["object"] == CODE1_OBJECT


def test_game_parse_code1_has_no_warnings():
    # 召唤精灵 `p8` 只在 `p6` 的 `a` 里出现，不算「又单独占一条」
    assert game_parse(CODE1)["warnings"] == []


def test_game_parse_code2_fails_on_missing_ar():
    result = game_parse(CODE2)
    assert result["ok"] is False
    assert any("ps[5]" in message and "ar" in message for message in result["errors"])


def test_game_encode_restores_code1_byte_for_byte():
    assert game_encode(game_parse(CODE1)["object"]) == CODE1
    assert compact_of(CODE1) == ('{v0ps[{p0r7403}{p2r6496}{p3r7580ar2a{p3r7573}}{p4r6501}{p5r6471}'
                                 '{p6r6506ar1a{p8r6486}}]sc{h{i306486}p{i806477}'
                                 'ts{s[{s[{p4i0}]i506496}]}}a1i17}')


def test_game_encode_keeps_key_order_and_omits_same_face():
    obj = {"v": 0, "ps": [{"p": 4, "r": 7403, "f": 7405, "ar": 1, "a": {"p": 5, "r": 6496}}],
           "sc": {"h": {"i": 1}, "p": {"i": 2}, "ts": {"s": [{"s": [{"p": 1, "i": 0}], "i": 3}]}},
           "a": 2, "i": 17}
    assert compact_of(game_encode(obj)) == "{v0ps[{p4r7403f7405ar1a{p5r6496}}]sc{h{i1}p{i2}ts{s[{s[{p1i0}]i3}]}}a2i17}"


@pytest.mark.parametrize("bad", [
    {"v": 0, "ps": [{"p": 0, "r": 1}], "a": True},                 # 布尔不是整数
    {"v": 0, "ps": [{"p": 0, "r": 1}], "a": 1.5},                  # 小数
    {"v": 0, "ps": [{"p": 0, "r": 1}], "sc": {"ts": {"s": [1]}}},  # 数组元素不是对象
    {"v": 0, "ps": [{"p": 0, "r": 1}], "x": 1},                    # 顶层多写了键
    {"v": 0, "ps": [{"p": 0, "r": 1, "z": 2}]},                    # 精灵多写了键
    {"v": 0},                                                      # 缺 ps
    {"v": 0, "ps": "x"},
])
def test_game_encode_rejects_unencodable(bad):
    with pytest.raises(FormationCodeError):
        game_encode(bad)


# ---------------------------------------------------------------- 导入检查的失败与提示

def test_game_parse_reports_expired_version():
    result = game_parse(code_of("{v1ps[{p0r7403}]a1i17}"))
    assert result["ok"] is False and "过期" in "".join(result["errors"])


@pytest.mark.parametrize("text, needle", [
    ("{ps[{p0r7403}]a1i17}", "缺版本号 v"),                    # 缺 v
    ("{v0ps[{p0r7403}]a1}", "缺阵型 id"),                      # 缺 i
    ("{v0a1i17}", "缺精灵数组 ps"),                            # 缺 ps
    ("{v0ps[{p0}]a1i17}", "缺本体 raceId"),                    # 精灵缺 r
    ("{v0ps[{p0r1}]a1i17", "不是合法 JSON"),                   # JSON 坏（括号不闭合）
])
def test_game_parse_required_keys(text, needle):
    result = game_parse(code_of(text))
    assert result["ok"] is False
    assert any(needle in message for message in result["errors"]), result["errors"]


@pytest.mark.parametrize("code, needle", [
    ("", "不是 AQ…LEGEND"),
    ("AQLEGEND", "不是合法 JSON"),                  # 前缀后缀对但中间是空的（正则允许空体）
    ("XX" + CODE1[2:], "不是 AQ…LEGEND"),
    (CODE1[:-6], "不是 AQ…LEGEND"),
    ("AQ=AAALEGEND", "Base64"),
    ("AQ" + base64.b64encode("不是对象".encode("utf-8")).decode("ascii") + "LEGEND", "不是 ASCII"),
])
def test_game_parse_bad_codes(code, needle):
    result = game_parse(code)
    assert result["ok"] is False and result["object"] is None
    assert any(needle in message for message in result["errors"]), result["errors"]


def test_game_parse_rejects_array_root():
    result = game_parse(code_of("[1]"))
    assert result["ok"] is False and "不是对象" in "".join(result["errors"])


def test_game_parse_nested_and_combo_errors():
    # `a` 内部与 `sc` 各一条
    result = game_parse(code_of("{v0ps[{p1r1ar1a{p2}}]sc{h{}p{i2}ts{s[{s[{i0}]i3}]}}a0i17}"))
    text = "；".join(result["errors"])
    assert "ps[0].a" in text and "sc.ts.s[0].s[0]" in text
    # sc.h 缺 i：官方取 255、不导致失败，只记提示
    assert "sc.h" not in text and any("sc.h" in message for message in result["warnings"])
    assert result["ok"] is False


@pytest.mark.parametrize("text, needle", [
    ("{v0ps[{p0r1}{p0r2}]a0i17}", "都写在 0 号格"),
    ("{v0ps[{p9r1}]a0i17}", "不在 0–8"),
    ("{v0ps[{p0r1ar3a{p2r2}}]a0i17}", "ar=3"),
    ("{v0ps[{p0r1ar2a{p2r2}}]a0i17}", "携带（ar=2）"),
    ("{v0ps[{p0r1ar1a{p0r2}}]a0i17}", "召唤/契约（ar=1）"),
    ("{v0ps[{p0r1ar1a{p2r2}}{p2r2}]a0i17}", "被召唤精灵"),
])
def test_game_parse_warnings_do_not_block_import(text, needle):
    result = game_parse(code_of(text))
    assert result["ok"] is True and result["errors"] == []
    assert any(needle in message for message in result["warnings"]), result["warnings"]


def test_game_parse_accepts_aoqi_legacy_code():
    # 版本 1：文本本身就是 JSON（不做 extend），前缀是 AOQI
    body = json.dumps({"v": 0, "ps": [{"p": 0, "r": 7403}], "a": 0, "i": 17},
                      separators=(",", ":"), ensure_ascii=False)
    code = "AOQI" + base64.b64encode(body.encode("ascii")).decode("ascii") + "LEGEND"
    result = game_parse(code)
    assert result["ok"] is True and result["version"] == 1
    assert result["object"]["ps"] == [{"p": 0, "r": 7403}]
    # `AQ` 前缀但内容是 JSON（缺 extend 也解不出）与 AOQI 判定的优先级：先判 AOQI
    assert game_parse("AOQI" + base64.b64encode(b"{v0ps[{p0r1}]a0i17}").decode("ascii") + "LEGEND")["ok"] is False


def test_game_parse_ignores_invisible_characters():
    messy = "﻿" + CODE1[:40] + "\r\n " + CODE1[40:80] + "​" + CODE1[80:] + "　"
    assert game_parse(messy)["object"] == CODE1_OBJECT


def test_game_parse_does_not_touch_internal_decode():
    # 新函数只读，既有 decode/encode 行为不变（含 `ar` 缺省的宽松解析）
    assert decode(CODE1)["ps"][2]["ar"] == 2
    assert len(decode(CODE1)["ps"]) == 6


# ---------------------------------------------------------------- to_game

def test_to_game_contract_moves_pet_into_owner_and_drops_standalone_entry():
    inner = {"ps": [{"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}}, {"p": 8, "r": 6486}], "sc": {}, "i": 17}
    obj, warnings = to_game(inner)
    assert obj["ps"] == [{"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}, "ar": 1}]
    assert obj["v"] == GAME_LATEST_VERSION and obj["i"] == 17 and obj["a"] == 0
    assert warnings == []
    assert game_parse(game_encode(obj))["ok"] is True


def test_to_game_contract_same_base_but_skin_keeps_face():
    inner = {"ps": [{"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}}, {"p": 8, "r": 6486, "f": 6489}],
             "sc": {}, "i": 17}
    obj, warnings = to_game(inner)
    assert obj["ps"] == [{"p": 6, "r": 6506, "a": {"p": 8, "r": 6486, "f": 6489}, "ar": 1}]
    assert warnings == []


def test_to_game_warns_when_standalone_entry_has_other_race():
    inner = {"ps": [{"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}}, {"p": 8, "r": 6496}], "sc": {}, "i": 17}
    obj, warnings = to_game(inner)
    assert [entry["p"] for entry in obj["ps"]] == [6]
    assert any("本体不同" in message for message in warnings), warnings


def test_to_game_keeps_carry_same_slot():
    inner = {"ps": [{"p": 3, "r": 7580, "ar": 2, "a": {"p": 3, "r": 7573}}], "sc": {}, "i": 17}
    obj, warnings = to_game(inner)
    assert obj["ps"] == [{"p": 3, "r": 7580, "a": {"p": 3, "r": 7573}, "ar": 2}]
    assert warnings == []
    assert game_parse(game_encode(obj))["ok"] is True


def test_to_game_unknown_ar_kept_with_warning():
    inner = {"ps": [{"p": 0, "r": 6506, "ar": 7, "a": {"p": 8, "r": 6486}}], "sc": {}, "i": 17}
    obj, warnings = to_game(inner)
    assert obj["ps"][0]["ar"] == 7
    assert any("ar=7" in message for message in warnings), warnings


def test_to_game_fills_defaults_and_drops_same_face():
    obj, warnings = to_game({"ps": [{"p": 0, "r": 7403, "f": 7403}], "sc": {}})
    assert obj == {"v": 0, "ps": [{"p": 0, "r": 7403}], "sc": {"h": {"i": 0}, "p": {"i": 0}, "ts": {"s": []}},
                   "a": 0, "i": 17}
    assert any("阵型 id 未知" in message for message in warnings), warnings


def test_to_game_completion_of_sc_and_unknown_keys():
    inner = {"ps": [{"p": 0, "r": 7403}], "sc": {"h": {"i": 306486}}, "a": 1, "i": 17, "zz": 1}
    obj, warnings = to_game(inner)
    assert obj["sc"] == {"h": {"i": 306486}, "p": {"i": 0}, "ts": {"s": []}}
    assert obj["a"] == 1 and obj["i"] == 17
    assert any("zz" in message for message in warnings), warnings


def test_to_game_keeps_existing_transform_segments():
    inner = {"ps": [{"p": 0, "r": 7403}], "i": 17,
             "sc": {"p": {"i": 806477}, "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}}}
    obj, warnings = to_game(inner)
    assert obj["sc"]["ts"]["s"] == [{"s": [{"p": 4, "i": 0}], "i": 506496}]
    assert warnings == []


def test_to_game_affix_argument_wins_over_formation():
    inner = {"ps": [{"p": 0, "r": 7403}], "a": 1, "i": 17, "sc": {}}
    assert to_game(inner, affix=6)[0]["a"] == 6
    assert to_game(inner, affix=0)[0]["a"] == 0
    assert to_game(inner, formation_id=3)[0]["i"] == 3


def test_to_game_is_idempotent_and_reparses_code1():
    obj, _warnings = to_game(decode(CODE1))
    assert obj == CODE1_OBJECT
    assert to_game(obj)[0] == obj
    assert game_encode(obj) == CODE1


def test_to_game_rejects_bad_formation():
    with pytest.raises(FormationCodeError):
        to_game("x")
    with pytest.raises(FormationCodeError):
        to_game({"ps": "x"})


def test_to_game_base_of_writes_base_race_and_drops_face():
    """`base_of` 非空时只写本体：主条目与 `a` 的 `r` 都换本体、`f` 全删；不传时逐字不变。"""
    inner = {"ps": [{"p": 6, "r": 9001, "f": 9002, "a": {"p": 8, "r": 9021, "f": 9022}},
                    {"p": 8, "r": 9021, "f": 9022}], "sc": {}, "i": 17}
    bases = {9001: 9000, 9021: 9020}
    obj, warnings = to_game(inner, base_of=bases.get)
    assert obj["ps"] == [{"p": 6, "r": 9000, "ar": 1, "a": {"p": 8, "r": 9020}}]
    assert warnings == []
    assert game_parse(game_encode(obj))["ok"] is True
    # 同一份内部阵型不传 base_of：皮肤原值与 f 照旧（旧行为逐字不变）
    plain, plain_warnings = to_game(inner)
    assert plain["ps"] == [{"p": 6, "r": 9001, "f": 9002, "ar": 1,
                            "a": {"p": 8, "r": 9021, "f": 9022}}]
    assert plain_warnings == []
    assert to_game(inner, base_of=None)[0] == plain
    assert game_encode(to_game(inner, base_of=None)[0]) == game_encode(plain)
    # 真实代码不传 base_of 时仍逐字还原；`base_of` 是恒等函数（本体=自己）时也逐字相同
    assert game_encode(to_game(decode(CODE1), base_of=None)[0]) == CODE1
    assert game_encode(to_game(CODE1_OBJECT, base_of=lambda race: race)[0]) == CODE1


# ---------------------------------------------------------------- 校验工具

def test_check_game_codes_tool_prints_and_returns_exit_code(capsys):
    from tools import check_game_codes

    assert check_game_codes.main(["--code", CODE1]) == 0
    out = capsys.readouterr().out
    assert "自检：通过" in out and '"v": 0' in out
    assert check_game_codes.main(["--code", CODE2]) == 1
    out = capsys.readouterr().out
    assert "自检：失败" in out and "ps[5]" in out


def test_check_game_codes_tool_reads_capture(tmp_path):
    from tools import check_game_codes

    capture = tmp_path / "capture"
    capture.mkdir()
    data = {"arena": {"rank_lists": [], "defends": [
        {"name": "甲", "uid": 1, "rank": 1,
         "formation": {"ps": "11#0#0#0#0#0#0#0#0", "id": 17, "addpi": 0, "hs": 0, "pcs": 0, "tsd": ""},
         "pets": [{"id": 11, "r": 6982, "sepi": -1, "cepi": -1}]}]},
        "qc": {"rank_lists": [], "defends": []}, "warnings": [], "source": "pcap",
        "job": {"mode": "arena", "field": "classic", "zone": 1, "top": 5}}
    (capture / "roster-a-rank-data.json").write_text(json.dumps(data, ensure_ascii=False),
                                                     encoding="utf-8")
    assert check_game_codes.main(["--capture", str(capture)]) == 0
    assert check_game_codes.main(["--capture", str(tmp_path / "没有这个目录")]) == 0


def test_to_game_summon_same_slot_does_not_drop_other_entries():
    # ar=1 但 a.p == p 是畸形输入：不应把同格的其他条目当成被召唤精灵删掉
    inner = {"ps": [{"p": 1, "r": 10, "a": {"p": 1, "r": 11}, "ar": 1}, {"p": 1, "r": 12}], "i": 17}
    obj, warnings = to_game(inner)
    assert len(obj["ps"]) == 2
    assert not any("已删除" in message for message in warnings), warnings


def test_game_parse_hero_without_i_is_only_a_warning():
    # 官方 SpreadHeroSkill.formByObject 缺 i 取 255、恒返回 true
    result = game_parse(code_of("{v0ps[{p0r1}]sc{h{p0}}i17}"))
    assert result["ok"] is True, result["errors"]
    assert any("255" in message for message in result["warnings"]), result["warnings"]
