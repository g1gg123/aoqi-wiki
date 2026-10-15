# -*- coding: utf-8 -*-
"""A/C/D/E 各项的协议口径测试（T01、T02、T06、T07、T11、T12）。

只使用合成战报与合成配置，不读 capture/ 与 output/。
"""
import copy
import json

import pytest

from aoqi_client.battle_report import inspect_messages
from aoqi_client.protocol import (NON_ATTACK_BASE_TYPES, OFFICIAL_SKILL_KINDS, flag_of,
                                  identity_flags, parse_display_buff, parse_int_list,
                                  skill_race_candidate)


def report():
    """一份最小合成战报：两方各一个单位，一条行动记录带一个受击目标。"""
    return {
        "ver": 1, "bi": "protocol-1", "win": 0,
        "or": {"team": [
            {"id": 0, "players": [{"name": "left", "fm": 17, "cts": [
                {"id": 10, "raceId": 6855, "faceId": 6855, "hp": 1000, "maxHp": 1000,
                 "vigour": 100, "x": 2, "y": 0}]}]},
            {"id": 1, "players": [{"name": "right", "cts": [
                {"id": 20, "raceId": 6790, "hp": 1000, "maxHp": 1000,
                 "vigour": 0, "x": 0, "y": 0}]}]}]},
        "fr": [{"rl": [{"cti": 0, "cpn": "left", "cci": 10, "si": 206855, "ses": 1,
                        "csn": 1, "pr": 1, "fbs": True, "cn": {"avg": 0},
                        "trl": [{"tti": 1, "tpn": "right", "tci": 20, "ishit": True,
                                 "isse": True, "iscr": False, "isbl": False,
                                 "tn": {"att_hps": "-200", "ahp": 800, "avg": 25}}]}]}]}


def mapped(raw=None):
    result = inspect_messages([{"br": raw if raw is not None else report()}])
    assert result["status"] == "found"
    return result["battles"][0]


def mapped_action(raw=None):
    return mapped(raw)["actions"][0]


# ---- T01：全字段映射，缺失 / false / 0 / true / 1 可区分，非法标记可诊断 ----

def test_t01_full_cts_mapping_and_raw_path_unchanged():
    raw = report()
    raw["or"]["team"][0]["players"][0]["cts"][0].update({
        "faceId": 7356, "oRaceId": 6855, "oFaceId": 7355, "shp": 12345.0,
        "ias": True, "ibs": False, "ics": 1, "is": 0,
        "nskill": 106855, "uskills": "206855,206856", "suskill": 306855,
        "attr": "24,25", "bfs": "40128,40130", "lvl": 120, "customName": "昵称",
        "icr": 1})
    battle = mapped(raw)
    fighter = battle["fighters"][0]
    assert fighter["raw"] is raw["or"]["team"][0]["players"][0]["cts"][0]
    assert fighter["path"] == "$/br/or/team/0/players/0/cts/0"
    assert fighter["face_id"] == 7356                       # faceId 原值，不按 groupRaceId 改写
    assert fighter["original_race_id"] == 6855 and fighter["original_race_present"] is True
    assert fighter["original_face_id"] == 7355 and fighter["original_face_present"] is True
    assert fighter["shield"] == 12345.0 and fighter["shield_present"] is True
    assert fighter["identity_flags"] == {"ias": True, "ibs": False, "ics": True, "is": False}
    assert fighter["normal_skill_id"] == 106855
    assert fighter["unique_skill_ids"] == [206855, 206856]  # uskills 不预设只有一个
    assert fighter["super_unique_skill_id"] == 306855
    assert fighter["race_type_ids"] == [24, 25]
    assert fighter["initial_buff_ids"] == [40128, 40130]
    assert fighter["level"] == 120 and fighter["custom_name"] == "昵称"
    assert battle["protocol_status"] == "client_mapped_unverified"
    assert json.dumps(battle, ensure_ascii=False)           # 可 JSON 序列化


def test_t01_missing_false_zero_true_one_are_distinguishable():
    raw = report()
    fighters = raw["or"]["team"][0]["players"][0]["cts"]
    fighters[0]["ias"] = False
    fighters[0]["is"] = 0
    # 缺 ibs / ics：不写进 raw
    battle = mapped(raw)
    fighter = battle["fighters"][0]
    assert fighter["identity_flags"]["ias"] is False
    assert fighter["identity_flags"]["is"] is False          # 数字 0 → False
    assert fighter["identity_flags"]["ibs"] is None          # 缺失 → None
    assert fighter["identity_flags"]["ics"] is None
    assert fighter["shield"] == 0 and fighter["shield_present"] is False
    assert fighter["original_race_id"] == 6855               # oRaceId 缺失时默认当前 raceId
    assert fighter["original_race_present"] is False

    raw2 = report()
    raw2["or"]["team"][0]["players"][0]["cts"][0].update({"ias": 1, "ibs": True})
    flags = mapped(raw2)["fighters"][0]["identity_flags"]
    assert flags["ias"] is True and flags["ibs"] is True


def test_t01_invalid_identity_flag_is_diagnosed_with_path():
    raw = report()
    raw["or"]["team"][0]["players"][0]["cts"][0]["ias"] = "0"
    result = inspect_messages([{"br": raw}])
    battle = result["battles"][0]
    assert battle["fighters"][0]["identity_flags"]["ias"] is None   # 不臆测
    assert battle["raw"]["or"]["team"][0]["players"][0]["cts"][0]["ias"] == "0"
    joined = "\n".join(result["warnings"])
    assert "身份标记" in joined and "ias" in joined and "不是布尔或 0/1" in joined
    assert "$/br/or/team/0/players/0/cts/0" in joined
    # 与 bool('0') 的错误转换区分：字符串 "0" 不能当 False
    assert flag_of("0") is None and flag_of(0) is False and flag_of(1) is True


def test_t01_invalid_attr_and_bfs_keep_raw_and_diagnose():
    raw = report()
    raw["or"]["team"][0]["players"][0]["cts"][0]["attr"] = "24,x"
    raw["or"]["team"][0]["players"][0]["cts"][0]["bfs"] = "40128,"
    result = inspect_messages([{"br": raw}])
    fighter = result["battles"][0]["fighters"][0]
    assert fighter["race_type_ids"] == [24]
    assert fighter["initial_buff_ids"] == [40128]
    joined = "\n".join(result["warnings"])
    assert "attr（属性组）" in joined and "'x' 不是整数" in joined
    assert parse_int_list("") == ([], [])
    assert parse_int_list(7) == ([7], [])


def test_t01_target_effect_is_separate_from_hit_and_immunity():
    raw = report()
    target = raw["fr"][0]["rl"][0]["trl"][0]
    target["isse"] = False
    target["ishit"] = True
    target["isIm"] = False
    action = mapped_action(raw)
    got = action["targets"][0]
    assert got["effect"] is False and got["hit"] is True and got["immunity"] is False
    assert got["path"] == "$/br/fr/0/rl/0/trl/0"


def test_t01_missing_isse_is_diagnosed_not_defaulted():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0].pop("isse")
    result = inspect_messages([{"br": raw}])
    assert result["battles"][0]["actions"][0]["targets"][0]["effect"] is None
    assert any("缺少 isse" in w for w in result["warnings"])


# ---- T02：同格本体与异灵保留两个 UID；跨阵营同 fighter_id 不串联；faceId 保持原值 ----

def test_t02_same_slot_main_and_alien_keep_two_uids():
    raw = report()
    cts = raw["or"]["team"][0]["players"][0]["cts"]
    cts.append({"id": 11, "raceId": 6856, "faceId": 6856, "hp": 1000, "maxHp": 1000,
                "vigour": 0, "x": 2, "y": 0})
    battle = mapped(raw)
    uids = [(f["team_id"], f["fighter_id"], f["race_id"], f["face_id"]) for f in battle["fighters"]]
    assert (0, 10, 6855, 6855) in uids
    assert (0, 11, 6856, 6856) in uids                      # 异灵保持自己的 faceId
    assert len({f["path"] for f in battle["fighters"]}) == len(battle["fighters"])


def test_t02_fighter_id_7356_keeps_its_own_face_id():
    """7356 的 faceId 就是 7356（客户端战斗代码不读 groupRaceId，见 2026-10-10 验收更正）。"""
    raw = report()
    raw["or"]["team"][0]["players"][0]["cts"] = [
        {"id": 10, "raceId": 7355, "faceId": 7355, "hp": 100, "maxHp": 100, "vigour": 0,
         "x": 0, "y": 0},
        {"id": 11, "raceId": 7356, "faceId": 7356, "oRaceId": 7356, "hp": 100, "maxHp": 100,
         "vigour": 0, "x": 0, "y": 0}]
    battle = mapped(raw)
    alien = battle["fighters"][1]
    assert alien["face_id"] == 7356 and alien["original_race_id"] == 7356
    assert alien["identity_flags"] == {"ias": None, "ibs": None, "ics": None, "is": None}


def test_t02_shared_fighter_ids_across_teams_are_not_merged():
    raw = report()
    raw["or"]["team"][1]["players"][0]["cts"][0]["id"] = 10
    battle = mapped(raw)
    assert [(f["team_id"], f["fighter_id"]) for f in battle["fighters"]] == [(0, 10), (1, 10)]
    assert len({f["path"] for f in battle["fighters"]}) == 2


# ---- T06：t=1 的字段口径 ----

def transform(**fields):
    """t=1 变化记录；or/of 是 Python 关键字，用 or_/of_ 传入后回写成协议字段名。"""
    change = {"t": 1, "changeset": 3, "o": 1}
    for key in ("or_", "of_"):
        if key in fields:
            change[key.rstrip("_")] = fields.pop(key)
    change.update(fields)
    return change


def test_t06_cu_takes_first_item_and_zero_falls_back_to_scu():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [transform(cu="207580,999999", scu=306855, cr=7580,
                                                   cf=7580, cn=107580, ca="24,25")]
    change = mapped(raw)["actions"][0]["changes"][0]
    assert change["kind"] == "transform"
    assert change["normalized"]["effective_super_skill_id"] == 207580
    assert change["normalized"]["unique_skill_id"] == 207580
    assert change["normalized"]["race_type_ids"] == [24, 25]
    assert change["normalized"]["race_id"] == 7580 and change["normalized"]["face_id"] == 7580

    raw2 = report()
    raw2["fr"][0]["rl"][0]["cn"]["rl"] = [transform(cu="0", scu="306855")]
    normalized = mapped(raw2)["actions"][0]["changes"][0]["normalized"]
    assert normalized["effective_super_skill_id"] == 306855   # cu 为 0 回退 scu
    assert normalized["unique_skill_id"] == 0


def test_t06_invalid_cu_is_diagnosed_and_never_reuses_raw_string():
    """非法 cu 项要被跳过并诊断；有效超杀要么落到 scu，要么按「无法确定」记为 None。

    规格要求是「缺失／非法数据要给诊断，不能误用旧原始字符串」：这里断言结果绝不等同于
    原始字符串本身，也断言诊断里点名了非法项。
    """
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [transform(cu="abc,207580", scu=306855)]
    result = inspect_messages([{"br": raw}])
    normalized = result["battles"][0]["actions"][0]["changes"][0]["normalized"]
    assert normalized["effective_super_skill_id"] is None
    assert normalized["effective_super_skill_id"] != "abc,207580"
    # 原始首项非法，不能拿后面的合法项替代首项
    assert normalized["unique_skill_id"] is None
    assert any("cu：" in w and "不是整数" in w for w in result["warnings"])
    # 只取第一项的口径：合法首项后跟非法项时仍取首项，非法项照样诊断
    raw2 = report()
    raw2["fr"][0]["rl"][0]["cn"]["rl"] = [transform(cu="207580,abc", scu=306855)]
    result2 = inspect_messages([{"br": raw2}])
    normalized2 = result2["battles"][0]["actions"][0]["changes"][0]["normalized"]
    assert normalized2["effective_super_skill_id"] == 207580
    assert any("cu：" in w and "不是整数" in w for w in result2["warnings"])
    # cu 完全缺失时回退 scu，并诊断
    raw3 = report()
    raw3["fr"][0]["rl"][0]["cn"]["rl"] = [transform(scu=306855)]
    result3 = inspect_messages([{"br": raw3}])
    normalized3 = result3["battles"][0]["actions"][0]["changes"][0]["normalized"]
    assert normalized3["effective_super_skill_id"] == 306855
    assert any("cu 缺失" in w for w in result3["warnings"])


def test_t06_or_and_of_are_face_sources_not_original_race_id():
    """客户端把 or/of 都写进 orgFaceId（of 后写覆盖 or），orgRaceId 从不赋值。"""
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [transform(or_=7355, of_=6801, cr=7654, cf=7654)]
    normalized = mapped(raw)["actions"][0]["changes"][0]["normalized"]
    assert normalized["original_face_id"] == 6801 and normalized["original_face_source"] == "of"
    assert normalized["original_race_id"] is None             # 不发明 or 是 raceId
    assert "or 不是原始 raceId" in normalized["origin_note"]

    raw2 = report()
    raw2["fr"][0]["rl"][0]["cn"]["rl"] = [transform(or_=7355)]
    normalized2 = mapped(raw2)["actions"][0]["changes"][0]["normalized"]
    assert normalized2["original_face_id"] == 7355 and normalized2["original_face_source"] == "or"


def test_t06_unknown_timing_is_not_defaulted_to_before_skill():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [{"t": 1, "cr": 7580},          # 缺 o
                                        {"t": 6, "ca": "24"},           # 缺 o
                                        {"t": 1, "o": 7, "cr": 7580}]   # 未知 o
    result = inspect_messages([{"br": raw}])
    changes = result["battles"][0]["actions"][0]["changes"]
    for change in changes:
        assert change["normalized"]["timing"] is None
        assert change["normalized"]["timing_name"] is None
    # 明确 1/2 时才确认时机
    assert changes[2]["raw"]["o"] == 7 and changes[2]["normalized"]["timing"] is None
    assert any("时机按「未确认」处理" in w for w in result["warnings"])
    raw2 = report()
    raw2["fr"][0]["rl"][0]["cn"]["rl"] = [transform(cr=7580), {"t": 6, "o": 2, "ca": "24"}]
    timed = mapped(raw2)["actions"][0]["changes"]
    assert timed[0]["normalized"]["timing"] == 1 and timed[0]["normalized"]["timing_name"] == "技能前"
    assert timed[1]["normalized"]["timing"] == 2 and timed[1]["normalized"]["timing_name"] == "技能后"


# ---- T07：t=6 与连续变身 ----

def test_t07_t6_only_changes_race_type_ids():
    raw = report()
    raw["fr"][0]["rl"][0]["cn"]["rl"] = [{"t": 6, "changeset": 1, "ca": "26"}]
    change = mapped(raw)["actions"][0]["changes"][0]
    assert change["kind"] == "transform_attr"
    normalized = change["normalized"]
    assert normalized["race_type_ids"] == [26]
    assert "race_id" not in normalized and "face_id" not in normalized
    assert "normal_skill_id" not in normalized and "effective_super_skill_id" not in normalized


def test_t07_identity_flags_never_act_as_alien_criteria():
    """异灵没有这些标记位（真实战报核对）：不得把 ias/ics/ibs 任一字段硬当异灵判据。"""
    from aoqi_sim.inputs import _identify_aliens
    from aoqi_sim.skills import parse_skill

    normal = parse_skill("攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成100%攻击伤害")
    owner = {"uid": "0:1", "team": 0, "fighter_id": "1", "slot": 2, "race_id": 6855,
             "base_race_id": 6855, "name": "秩序", "panel": None, "tags": [], "plugins": [],
             "skills": {"normal": dict(normal["attack"] or {}, alter=normal["alter"]),
                        "ultimate": {}}}
    alien = {"uid": "0:2", "team": 0, "fighter_id": "2", "slot": 2, "race_id": 6856,
             "base_race_id": 6856, "name": "异灵", "panel": None, "tags": [], "plugins": [],
             "observation": {"ias": False, "ibs": False, "ics": False, "is": False}}
    warnings = []
    _identify_aliens([owner, alien], warnings)
    # 四个标记全假照样认出异灵（判据是同格 + 种族 +1 + 本体的「异灵：」原文）
    assert alien["relation"] == {"kind": "异灵", "owner": "0:1"}


# ---- T11：显示串与 bfs 两种格式分开；ses 未知保留；两层 pr 不混淆 ----

def test_t11_display_buff_string_is_parsed_by_first_two_segments():
    entry = parse_display_buff("1_40128_2_3")
    assert entry["display_type"] == 1 and entry["display_flag"] is True
    assert entry["buff_id"] == 40128
    assert entry["parts"] == ["1", "40128", "2", "3"]
    cleared = parse_display_buff("0_40130")
    assert cleared["display_flag"] is False and cleared["buff_id"] == 40130
    assert parse_display_buff("") is None and parse_display_buff(None) is None


def test_t11_display_buff_and_bfs_formats_are_kept_apart():
    raw = report()
    fighter = raw["or"]["team"][0]["players"][0]["cts"][0]
    fighter["bfs"] = "32344,40128"                     # 初始 buffId 是普通整数列表
    target = raw["fr"][0]["rl"][0]["trl"][0]
    target["tn"] = {"ahp": 800, "ad_bfs": "1_32344_0"}  # 显示串是「显示类型_buffId_…」
    result = inspect_messages([{"br": raw}])
    battle = result["battles"][0]
    assert battle["fighters"][0]["initial_buff_ids"] == [32344, 40128]
    display = battle["actions"][0]["targets"][0]["display_buffs"]
    assert display[0]["field"] == "ad_bfs"
    assert display[0]["items"][0]["buff_id"] == 32344
    assert display[0]["items"][0]["display_type"] == 1
    assert display[0]["path"] == "$/br/fr/0/rl/0/trl/0/tn/ad_bfs"


def test_t11_bad_display_buff_is_diagnosed_with_path():
    raw = report()
    raw["fr"][0]["rl"][0]["trl"][0]["tn"] = {"ahp": 800, "ad_bfs": "1"}
    result = inspect_messages([{"br": raw}])
    assert any("缺少可解析的 buffId" in w and "/tn/ad_bfs" in w for w in result["warnings"])
    assert result["battles"][0]["actions"][0]["targets"][0]["display_buffs"][0]["items"][0][
        "buff_id"] is None


def test_t11_ses_is_kept_as_raw_code_and_unknown_codes_stay_unknown():
    raw = report()
    raw["fr"][0]["rl"][0]["ses"] = -6
    battle = mapped(raw)
    assert battle["actions"][0]["execute_code"] == -6
    assert battle["raw"]["fr"][0]["rl"][0]["ses"] == -6
    # 外层 fr[].pr 是位移结构，rl[].pr 才是玩家回合号：映射只从 rl[] 取，并记来源
    action = battle["actions"][0]
    assert action["reported_player_round_number"] == 1
    assert action["player_round_source"].endswith("/pr（rl[] 层，每方累计回合序号）")
    assert "$/br/fr/0/rl/0/pr" in action["player_round_source"]


def test_t11_outer_pr_shift_structure_does_not_become_a_round_number():
    raw = report()
    raw["fr"][0]["pr"] = {"ml": [{"x": 1}], "dl": []}       # 位移结果对象
    battle = mapped(raw)
    assert battle["actions"][0]["reported_player_round_number"] == 1
    assert battle["raw"]["fr"][0]["pr"] == {"ml": [{"x": 1}], "dl": []}


# ---- T12：原始编号不翻转；无需 pred/ind/postd；前端上限不改机制 ----

def test_t12_original_team_ids_are_never_flipped():
    raw = report()
    raw["or"]["team"][1]["players"][0]["name"] = "left"     # 触发客户端 exchangedTeamId 的条件
    raw["fr"][0]["rl"][0]["cti"] = 1
    raw["fr"][0]["rl"][0]["trl"][0]["tti"] = 0
    battle = mapped(raw)
    assert [t["team_id"] for t in battle["fighters"]] == [0, 1]
    assert battle["actions"][0]["source"]["team_id"] == 1
    assert battle["actions"][0]["targets"][0]["team_id"] == 0
    numbers = battle["team_numbers"]
    assert numbers["teams"] == [{"team_id": 0, "first_player_name": "left"},
                               {"team_id": 1, "first_player_name": "left"}]
    assert numbers["team_ids_used"] == [0, 1]
    assert "不翻转" in numbers["flip"]


def test_t12_unknown_team_number_is_diagnosed_with_path():
    raw = report()
    raw["fr"][0]["rl"][0]["cti"] = 5
    result = inspect_messages([{"br": raw}])
    assert any("战报队伍列表之外的队伍号：5" in w for w in result["warnings"])
    assert result["battles"][0]["raw"]["fr"][0]["rl"][0]["cti"] == 5


def test_t12_battle_without_pred_ind_postd_maps_normally():
    """普通对战样本不含 pred/ind/postd：不得据此新增必填字段或判定为结构无效。"""
    raw = report()
    target = raw["fr"][0]["rl"][0]["trl"][0]
    for key in ("pred", "ind", "postd"):
        assert key not in target
    battle = mapped(raw)
    assert battle["protocol_status"] == "client_mapped_unverified"
    assert battle["actions"][0]["targets"][0]["reported_hp"] == 800
    assert not any("pred" in w for w in inspect_messages([{"br": raw}])["warnings"])
    # 显式带上这三个字段也不改变映射（只作为额外原值留在 raw 里）
    raw2 = copy.deepcopy(raw)
    raw2["fr"][0]["rl"][0]["trl"][0].update(pred=1, ind=199, postd=0)
    assert mapped_action(raw2)["targets"][0]["reported_hp"] == 800


def test_t12_frontend_buff_upper_limits_are_not_engine_rules():
    """BufferExecuteXML 的 initValue/maxValue 是前端上限，不能当模拟器上限。"""
    from aoqi_client.protocol import parse_display_buff

    # 显示串里的第 3、4 段（前端用）不参与解析，也不被当成层数上限
    entry = parse_display_buff("1_40128_99_99")
    assert entry["buff_id"] == 40128
    assert entry["parts"][2:] == ["99", "99"]
    assert set(entry) == {"display_type", "buff_id", "parts", "rest", "raw", "display_flag",
                          "display_type_name", "display_type_known", "changeset", "changeset_note"}
    # 新增的只是展示用的名称与原样保留的尾段，仍然没有被当成层数或上限
    assert entry["rest"] == ["99", "99"] and entry["display_type_name"] == "出现"
    assert entry["display_type_known"] is True and "99" not in str(entry["display_type"])


# ---- D1 的常量口径（分类映射与技能号归属在 test_skill_classify.py 里详测） ----

def test_official_skill_kind_map_does_not_force_non_attack_types():
    assert OFFICIAL_SKILL_KINDS["普攻技"] == "normal"
    assert OFFICIAL_SKILL_KINDS["超杀技"] == "ultimate"
    assert OFFICIAL_SKILL_KINDS["超必杀技"] == "ultimate"
    for name in NON_ATTACK_BASE_TYPES:
        assert name not in OFFICIAL_SKILL_KINDS


@pytest.mark.parametrize("skill_id,expected", [
    (107580, 7580), (207580, 7580), (806471, 6471), (926471, 6471),
    (1075809, 7580), (100000, 0), (999999, 9999),
])
def test_skill_race_candidate_examples(skill_id, expected):
    assert skill_race_candidate(skill_id) == expected


def test_identity_flags_helper_returns_diagnostics():
    flags, notes = identity_flags({"ias": "yes"})
    assert flags["ias"] is None and len(notes) == 1
    flags, notes = identity_flags({})
    assert set(flags) == {"ias", "ibs", "ics", "is"} and notes == []


def test_parse_display_buff_changeset():
    from aoqi_client.protocol import parse_display_buff
    # 合法非负整数批次号
    res1 = parse_display_buff("1_30098_2")
    assert res1["display_type"] == 1
    assert res1["buff_id"] == 30098
    assert res1["changeset"] == 2
    assert res1["changeset_note"] is None
    assert res1["rest"] == ["2"]

    # 批次号为 0
    res2 = parse_display_buff("0_200047_0")
    assert res2["display_type"] == 0
    assert res2["buff_id"] == 200047
    assert res2["changeset"] == 0
    assert res2["changeset_note"] is None

    # 批次号非法（非数字）
    res3 = parse_display_buff("1_30098_abc")
    assert res3["buff_id"] == 30098
    assert res3["changeset"] is None
    assert "不是非负整数" in res3["changeset_note"]
    assert res3["rest"] == ["abc"]

    # 缺少第 3 段
    res4 = parse_display_buff("1_30098")
    assert res4["buff_id"] == 30098
    assert res4["changeset"] is None
    assert "缺少第 3 段" in res4["changeset_note"]
    assert res4["rest"] == []


def test_parse_buffer_effect():
    from aoqi_client.protocol import parse_buffer_effect
    # 正常数值与来源状态
    res1 = parse_buffer_effect("30098_1000_2")
    assert res1 == {"buff_id": 30098, "value": 1000, "changeset": 2,
                    "no_source": False, "raw": "30098_1000_2", "error": None}

    # -1 无来源状态（如毁灭伤害）与负数值
    res2 = parse_buffer_effect("-1_-500000_9")
    assert res2 == {"buff_id": -1, "value": -500000, "changeset": 9,
                    "no_source": True, "raw": "-1_-500000_9", "error": None}

    # 段数错误
    res3 = parse_buffer_effect("100_200")
    assert res3["error"] is not None
    assert "段数错误" in res3["error"]
    assert res3["buff_id"] is None

    # 字段非整数
    res4 = parse_buffer_effect("x_100_1")
    assert res4["error"] is not None
    assert "buffId" in res4["error"]


def test_parse_segments():
    from aoqi_client.protocol import parse_segments

    # 正常整数与负数段
    segs, notes = parse_segments("0,-2041247")
    assert segs == [0, -2041247]
    assert notes == []

    # 多段数据
    segs2, notes2 = parse_segments("-260180,-3378624,-3451576")
    assert segs2 == [-260180, -3378624, -3451576]
    assert notes2 == []

    # 空串与 None
    assert parse_segments("") == ([], [])
    assert parse_segments(None) == ([], [])

    # 非整数项占位为 None 并记录 note
    segs3, notes3 = parse_segments("x")
    assert segs3 == [None]
    assert len(notes3) == 1 and "第 1 段" in notes3[0] and "'x'" in notes3[0]

    # 混合有效与无效段
    segs4, notes4 = parse_segments("0,bad,-100")
    assert segs4 == [0, None, -100]
    assert len(notes4) == 1 and "第 2 段" in notes4[0]

