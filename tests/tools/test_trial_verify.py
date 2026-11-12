# -*- coding: utf-8 -*-
"""战报核对（`tools/trial_auto/verify.py`）的单元测试。

只用**合成战报**：不碰真实游戏、网络、pktmon。核对规则见修复规格
`docs/superpowers/specs/2026-10-25-精灵试用自动跑批修复-design.md` 4.2 节。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode                # noqa: E402
from tools.trial_auto import verify as verify_mod                # noqa: E402


# ---------------------------------------------------------------- 合成战报
def _f(team, fid, race, slot, max_hp=1000000, ias=None, ibs=None):
    """一个战报初始单位（`battle_report` 映射后的形状，这里只给核对用到的字段）。"""
    return {"team_id": team, "fighter_id": fid, "race_id": race, "max_hp": max_hp,
            "position": {"x": slot % 3, "y": slot // 3},
            "identity_flags": {"ias": ias, "ibs": ibs, "ics": None, "is": None}}


def _battle(fighters, heroes=None):
    """一场战报：`fighters` 初始单位 + 玩家层英雄技（`hs`）。"""
    def players(team):
        return [{"hs": heroes[team]}] if heroes and team in heroes else [{}]
    return {"fighters": fighters,
            "raw": {"or": {"team": [{"id": 1, "players": players(1)},
                                    {"id": 2, "players": players(2)}]}}}


def _code(pets, hero=None, affix=0):
    obj = {"v": 0, "ps": pets, "i": 17, "a": affix}
    if hero is not None:
        obj["sc"] = {"h": {"i": hero}}
    return game_encode(obj)


BASE = {7433: 6986}
base_of = lambda r: BASE.get(r, r)                              # noqa: E731

WB = {"生命": 1000000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 200000, "超魔防": 200000}

LEFT = _code([{"p": 4, "r": 7580}])
RIGHT = _code([{"p": 2, "r": 6400}])


def _verify(fighters, left, right, whiteboard=None, heroes=None, hero_skill_hp=None):
    return verify_mod.verify_battle(_battle(fighters, heroes=heroes), left, right, base_of,
                                    whiteboard=whiteboard, hero_skill_hp=hero_skill_hp)


# ---------------------------------------------------------------- 接口
def test_expected_side_units_and_hero():
    code = _code([{"p": 4, "r": 7580, "ar": 1, "a": {"p": 1, "r": 7605}},
                  {"p": 2, "r": 6400, "ar": 2, "a": {"r": 7573}}], hero=307605)
    side = verify_mod.expected_side(code)
    assert side["hero"] == 307605
    assert {"slot": 4, "race": 7580, "role": "main"} in side["units"]
    assert {"slot": 1, "race": 7605, "role": "link"} in side["units"]
    # 同格附属（ar=2）的格子记为主人的格子
    assert {"slot": 2, "race": 7573, "role": "attach"} in side["units"]


# ---------------------------------------------------------------- 阵容核对
def test_exact_match_ok():
    result = _verify([_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)], LEFT, RIGHT)
    assert result["ok"] is True
    assert result["kind"] is None
    assert result["orientation"] == {"left_team": 1, "uncertain": False}
    assert result["problems"] == []


def test_swapped_teams_detected():
    result = _verify([_f(2, 1, 7580, 4), _f(1, 1, 6400, 2)], LEFT, RIGHT)
    assert result["ok"] is True
    assert result["orientation"]["left_team"] == 2
    assert result["orientation"]["uncertain"] is False


def test_wrong_slot_mismatch():
    result = _verify([_f(1, 1, 7580, 3), _f(2, 1, 6400, 2)], LEFT, RIGHT)
    assert result["ok"] is False
    assert result["kind"] == "mismatch"
    assert any("4 号格" in problem for problem in result["problems"])


def test_wrong_race_mismatch():
    result = _verify([_f(1, 1, 6401, 4), _f(2, 1, 6400, 2)], LEFT, RIGHT)
    assert result["ok"] is False
    assert result["kind"] == "mismatch"


def test_skin_matches_by_base():
    # 代码写本体 6986、战报是皮肤 7433：按 groupRaceId 链归到同一本体
    result = _verify([_f(1, 1, 7433, 4), _f(2, 1, 6400, 2)],
                     _code([{"p": 4, "r": 6986}]), RIGHT)
    assert result["ok"] is True
    assert result["kind"] is None


def test_link_checked_at_own_slot():
    left = _code([{"p": 3, "r": 7213, "ar": 1, "a": {"p": 1, "r": 7605}}])
    result = _verify([_f(1, 1, 7213, 3), _f(2, 1, 6400, 2)], left, RIGHT)
    assert result["ok"] is False
    assert result["kind"] == "mismatch"
    assert any("1 号格" in problem and "7605" in problem for problem in result["problems"])


def test_tianjue_any_slot():
    # 天觉（战报 ibs 真）开战后登场在最大空格：只核对种族存在，不核对格子
    left = _code([{"p": 3, "r": 7580, "ar": 2, "a": {"r": 7573}}])
    result = _verify([_f(1, 1, 7580, 3), _f(1, 2, 7573, 8, ibs=True), _f(2, 1, 6400, 2)],
                     left, RIGHT)
    assert result["ok"] is True


def test_servant_must_share_slot():
    # ar=2 的同格附属在战报里不同格、又不是开战后登场 → 不一致
    left = _code([{"p": 3, "r": 7580, "ar": 2, "a": {"r": 7573}}])
    result = _verify([_f(1, 1, 7580, 3), _f(1, 2, 7573, 8), _f(2, 1, 6400, 2)], left, RIGHT)
    assert result["ok"] is False
    assert result["kind"] == "mismatch"


def test_attach_absent_is_note():
    # 书灵不建战斗单位：同格附属完全没出现只记说明，不判失败
    left = _code([{"p": 3, "r": 7580, "ar": 2, "a": {"r": 7573}}])
    result = _verify([_f(1, 1, 7580, 3), _f(2, 1, 6400, 2)], left, RIGHT)
    assert result["ok"] is True
    assert result["notes"]


def test_clone_extra_allowed():
    # 以撒克隆体（ias 真）是已知伴生类型，不算多出的未知单位
    result = _verify([_f(1, 1, 7580, 4), _f(1, 2, 6400, 0, ias=True), _f(2, 1, 6400, 2)],
                     LEFT, RIGHT)
    assert result["ok"] is True


def test_alien_companion_same_slot_allowed():
    # 秩序异灵：与本体同格、race 号 = 本体 + 1，没有身份标记位
    left = _code([{"p": 4, "r": 6855}])
    result = _verify([_f(1, 1, 6855, 4), _f(1, 2, 6856, 4), _f(2, 1, 6400, 2)], left, RIGHT)
    assert result["ok"] is True


def test_unknown_extra_unit_mismatch():
    result = _verify([_f(1, 1, 7580, 4), _f(1, 2, 6401, 0), _f(2, 1, 6400, 2)], LEFT, RIGHT)
    assert result["ok"] is False
    assert result["kind"] == "mismatch"


def test_mirror_lineup_orientation_uncertain():
    # 自己打自己的镜像：两种朝向都对得上 → 通过，记「朝向不确定」
    code = _code([{"p": 4, "r": 7580}])
    result = _verify([_f(1, 1, 7580, 4), _f(2, 1, 7580, 4)], code, code)
    assert result["ok"] is True
    assert result["orientation"]["uncertain"] is True


def test_report_needs_exactly_two_teams():
    result = _verify([_f(1, 1, 7580, 4)], LEFT, RIGHT)
    assert result["ok"] is False
    assert result["kind"] == "mismatch"


# ---------------------------------------------------------------- 英雄技
def test_hero_checked():
    left = _code([{"p": 4, "r": 7580}], hero=307605)
    fighters = [_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)]
    bad = _verify(fighters, left, RIGHT, heroes={1: 307616})
    assert bad["ok"] is False
    assert bad["kind"] == "mismatch"
    good = _verify(fighters, left, RIGHT, heroes={1: 307605})
    assert good["ok"] is True


def test_hero_missing_in_report_is_note():
    left = _code([{"p": 4, "r": 7580}], hero=307605)
    result = _verify([_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)], left, RIGHT)
    assert result["ok"] is True
    assert any("英雄技" in note for note in result["notes"])


@pytest.mark.parametrize("hero", [-1, 0])
def test_hero_none_values_skip_check(hero):
    # 代码里 -1 / 0 表示没有英雄技：不做核对，也不能因战报没有 hs 判失败
    code = _code([{"p": 4, "r": 7580}], hero=hero)
    assert verify_mod.expected_side(code)["hero"] is None
    result = _verify([_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)], code, RIGHT)
    assert result["ok"] is True
    assert not any("英雄技" in note for note in result["notes"])


def test_hero_residual_when_code_has_none_is_mismatch():
    # 代码没写英雄技、战报却带着：上一场的英雄技没被导入覆盖，会改面板与伤害，必须判错配
    code = _code([{"p": 4, "r": 7580}])
    fighters = [_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)]
    result = _verify(fighters, code, RIGHT, heroes={1: 307605})
    assert result["ok"] is False
    assert result["kind"] == "mismatch"
    assert any("英雄技" in problem for problem in result["problems"])
    # 战报 hs 为 -1 也表示没有英雄技：照常通过
    assert _verify(fighters, code, RIGHT, heroes={1: -1})["ok"] is True


def test_hero_expected_but_report_none_value_is_mismatch():
    left = _code([{"p": 4, "r": 7580}], hero=307605)
    result = _verify([_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)], left, RIGHT, heroes={1: -1})
    assert result["ok"] is False
    assert result["kind"] == "mismatch"


# ---------------------------------------------------------------- 白板开战生命
WB_LEFT = _code([{"p": 4, "r": 166645}])


def test_whiteboard_hp_ok():
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000000000 + 5544), _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB)
    assert result["ok"] is True
    assert result["whiteboard"][0]["diff"] == 5544
    assert result["whiteboard"][0]["declared"] == 1000000000


def test_whiteboard_hp_float_from_amf3_ok():
    # M3 实测：战报里的开战生命经 AMF3 解码是浮点（1000004539.0），要按整数核对
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000004539.0), _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB)
    assert result["ok"] is True
    assert result["whiteboard"][0]["diff"] == 4539


def test_whiteboard_hp_non_integral_float_fails():
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000004539.5), _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB)
    assert result["ok"] is False
    assert result["kind"] == "whiteboard"


def test_whiteboard_hp_reset_detected():
    result = _verify([_f(1, 1, 166645, 4, max_hp=10000000 + 5544), _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB)
    assert result["ok"] is False
    assert result["kind"] == "whiteboard"


def test_whiteboard_hp_negative_diff_fails():
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000000000 - 1), _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB)
    assert result["ok"] is False
    assert result["kind"] == "whiteboard"


def test_whiteboard_hp_missing_fails():
    result = _verify([_f(1, 1, 166645, 4, max_hp=None), _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB)
    assert result["ok"] is False
    assert result["kind"] == "whiteboard"


def test_whiteboard_not_declared_skips_hp_check():
    # 本批不含白板时不核对开战生命（阵容核对仍照做）
    result = _verify([_f(1, 1, 7580, 4), _f(2, 1, 6400, 2)], LEFT, RIGHT)
    assert result["ok"] is True
    assert result["whiteboard"] == []


# ---------------------------------------------------------------- 英雄技属性生命（2026-11-04）
def test_whiteboard_hp_hero_skill_bonus_ok():
    """7266 英雄技 307266「生命值提升50000点」同阵白板也吃：差 54474 在 +50000 的窗口内。"""
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000000000 + 50000 + 4474),
                      _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB,
                     hero_skill_hp={"left": 50000, "right": 0})
    assert result["ok"] is True
    row = result["whiteboard"][0]
    assert row["hero_skill_hp"] == 50000
    assert row["diff"] == 54474


def test_whiteboard_hp_hero_skill_bonus_only_same_side():
    """加成只计给声明英雄技的那一侧：白板在左、加成写在右 → 仍判不符。"""
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000000000 + 50000 + 4474),
                      _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB,
                     hero_skill_hp={"left": 0, "right": 50000})
    assert result["ok"] is False
    assert result["kind"] == "whiteboard"


def test_whiteboard_hp_hero_skill_bonus_overflow_fails():
    """英雄技加成之后仍超出 0–10000 浮动窗 → 判不符（窗口本身不放宽）。"""
    result = _verify([_f(1, 1, 166645, 4, max_hp=1000000000 + 50000 + 10001),
                      _f(2, 1, 6400, 2)],
                     WB_LEFT, RIGHT, whiteboard=WB,
                     hero_skill_hp={"left": 50000, "right": 0})
    assert result["ok"] is False
    assert result["kind"] == "whiteboard"


def _with_ics(fighter, ics):
    fighter["identity_flags"]["ics"] = ics
    return fighter


@pytest.mark.parametrize("ics,ok", [(True, True), (None, True), (False, False)])
def test_link_must_be_contract_in_report(ics, ok):
    """代码写了契约、战报里同种族单位契约标记显式为假 → 不一致（2026-10-26 b1-ji-right-1）。"""
    left = _code([{"p": 0, "r": 7532, "ar": 1, "a": {"p": 3, "r": 6567}}])
    result = _verify([_f(1, 1, 7532, 0), _with_ics(_f(1, 2, 6567, 3), ics), _f(2, 1, 6400, 2)],
                     left, RIGHT)
    assert result["ok"] is ok
    if not ok:
        assert any("不是契约" in problem for problem in result["problems"])


# ---------------------------------------------------------------- 多白板（2026-11-12 t17）
# 批次 JSON 只有一份**批次级**「生命」声明，而每格白板各自有一套滑条设定；旧实现逐只硬套
# ⇒ 任何一场里白板 ≥2 只必误判（n4-d-41439 因此停批）。新判据：恰有一只落在窗口内就通过、
# 0 只落在窗口内才失败（逐只列出差异）；单只场次与「朝向未确认」走原来的严格判定。
WB2_LEFT = _code([{"p": 0, "r": 166645}, {"p": 4, "r": 6400}])
WB2_RIGHT = _code([{"p": 2, "r": 6400}, {"p": 6, "r": 166645}])


def test_whiteboard_multi_one_matches_passes_with_note():
    """两侧各 1 只白板、只有一只落在窗口内 ⇒ 通过，并给另一只记 note（不判失败）。"""
    fighters = [_f(1, 10001, 166645, 0, max_hp=1000000000 + 5544),
                _f(1, 2, 6400, 4),
                _f(2, 3, 6400, 2),
                _f(2, 10002, 166645, 6, max_hp=4241850)]
    result = _verify(fighters, WB2_LEFT, WB2_RIGHT, whiteboard=WB)
    assert result["ok"] is True and result["kind"] is None
    assert len(result["whiteboard"]) == 2
    assert [row["diff"] for row in result["whiteboard"]] == [5544, 4241850 - 1000000000]
    note = " ".join(result["notes"])
    assert "多白板场（2 只）" in note and "未核对" in note
    assert result["problems"] == []


def test_whiteboard_multi_none_matches_fails_with_per_unit_diff():
    """两只都不在窗口内 ⇒ 失败，并逐只列出差异（不掩盖真实重置）。"""
    fighters = [_f(1, 10001, 166645, 0, max_hp=10000000 + 5544),
                _f(1, 2, 6400, 4),
                _f(2, 3, 6400, 2),
                _f(2, 10002, 166645, 6, max_hp=4241850)]
    result = _verify(fighters, WB2_LEFT, WB2_RIGHT, whiteboard=WB)
    assert result["ok"] is False and result["kind"] == "whiteboard"
    assert len(result["whiteboard"]) == 2
    assert len(result["problems"]) == 2
    assert all("白板开战生命不符" in text for text in result["problems"])
    assert any("1 阵营 0 号格" in text for text in result["problems"])
    assert any("2 阵营 6 号格" in text for text in result["problems"])
    assert "多白板场（2 只）" in " ".join(result["notes"])


def test_whiteboard_multi_all_match_passes():
    """两只都落在窗口内（同一份声明恰好两格同值）⇒ 通过并记 note。"""
    fighters = [_f(1, 10001, 166645, 0, max_hp=1000000000 + 5544),
                _f(1, 2, 6400, 4),
                _f(2, 3, 6400, 2),
                _f(2, 10002, 166645, 6, max_hp=1000000000 + 3632)]
    result = _verify(fighters, WB2_LEFT, WB2_RIGHT, whiteboard=WB)
    assert result["ok"] is True and result["kind"] is None
    assert "都在声明窗口内" in " ".join(result["notes"])
    assert result["problems"] == []


def test_whiteboard_single_unit_behavior_unchanged():
    """单只白板：严格判定逐位不变（匹配通过、不匹配失败，且不带多白板 note）。"""
    ok = _verify([_f(1, 1, 166645, 4, max_hp=1000000000 + 5544), _f(2, 1, 6400, 2)],
                 WB_LEFT, RIGHT, whiteboard=WB)
    assert ok["ok"] is True and ok["notes"] == [] and len(ok["whiteboard"]) == 1
    bad = _verify([_f(1, 1, 166645, 4, max_hp=10000000 + 5544), _f(2, 1, 6400, 2)],
                  WB_LEFT, RIGHT, whiteboard=WB)
    assert bad["ok"] is False and bad["kind"] == "whiteboard"
    assert len(bad["problems"]) == 1 and bad["notes"] == []


def test_whiteboard_multi_without_declaration_keeps_strict_behavior():
    """多只白板但批次没声明 / 朝向未确认时：保持原来的严格判定，不因「多只」就放行。"""
    fighters = [_f(1, 10001, 166645, 0, max_hp=1000000000 + 5544),
                _f(1, 2, 6400, 4),
                _f(2, 3, 6400, 2),
                _f(2, 10002, 166645, 6, max_hp=4241850)]
    # 没声明：拒绝核对并给 note，与单只场次同一条
    not_declared = _verify(fighters, WB2_LEFT, WB2_RIGHT)
    assert not_declared["ok"] is True
    assert not_declared["whiteboard"] == []
    # 声明缺「生命」：直接判失败（旧行为）
    missing = verify_mod.verify_battle(_battle(fighters), WB2_LEFT, WB2_RIGHT, base_of,
                                       whiteboard={"超物攻": 100000})
    assert missing["kind"] == "whiteboard"
    assert "批次白板声明缺少「生命」" in missing["problems"][0]


def test_whiteboard_multi_unconfirmed_orientation_stays_strict():
    """朝向核对不通过时根本走不到白板判定（仍按 mismatch 报错，不因多白板放松）。"""
    fighters = [_f(1, 10001, 166645, 0, max_hp=1000000000 + 5544),
                _f(2, 10002, 166645, 6, max_hp=4241850)]
    result = _verify(fighters, WB2_LEFT, WB2_RIGHT, whiteboard=WB)
    assert result["ok"] is False and result["kind"] == "mismatch"

