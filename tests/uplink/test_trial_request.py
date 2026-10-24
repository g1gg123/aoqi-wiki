# -*- coding: utf-8 -*-
"""`tools/uplink/trial_request.py` 的单元测试：`126_1` 参数构造 / 反向解析 / 校验。

全部合成数据（真实抓包里的两条 `126_1` 由 `verify_real.py` 之外的人工核对，见报告 T5 节）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import amf3            # noqa: E402
import codec           # noqa: E402
import trial_request as T   # noqa: E402


def _common_pet(pid=3375, ri=7532, **kwargs):
    pet = {"id": pid, "ri": ri, "es": 2, "csg": "51#54#61", "as": "353:1:0"}
    pet.update(kwargs)
    return pet


def _side(grid=None, **kwargs):
    side = {
        "grid": grid if grid is not None else [
            _common_pet(), None, _common_pet(3384, 7580, sci=3361),
            None, None, None, None, None, None],
        "hs": 306362,
        "pcs": 806248,
        "tsd": "507396&",
        "addpi": 1,
        "bfs": [3, 5],
    }
    side.update(kwargs)
    return side


def test_build_126_1_top_level_and_field_order():
    params = T.build_126_1(_side(), _side())
    # 真实样本的顶层顺序是 (:ext_seq;, tb, ta)；build_126_1 只负责 ta/tb，
    # ":ext_seq;" 由 codec.build_xt_request 注入，所以这里看到的是 tb 在前
    assert list(params.keys()) == ["tb", "ta"]
    ta = params["ta"]
    assert list(ta.keys()) == ["id", "lv", "ps", "hs", "pcs", "tsd", "addpi",
                              "bfs", "sq", "cs"]
    assert ta["id"] == 17 and ta["lv"] == 10
    assert ta["ps"].count("#") == 8
    assert ta["sq"].count("#") == 8
    empty_positions = [i for i, part in enumerate(ta["ps"].split("#")) if part == "0"]
    assert len(empty_positions) == 7
    assert ta["sq"].split("#")[1] == "-1"          # 真实抓包里空位是 -1
    assert [p["id"] for p in ta["cs"]] == [3375, 3384]


def test_build_126_1_custom_top_order():
    params = T.build_126_1(_side(), _side(), order=[":ext_seq;", "ta", "tb"])
    assert list(params.keys()) == ["ta", "tb"]
    params = T.build_126_1(_side(), _side(), order=["tb", "ta"])
    assert list(params.keys()) == ["tb", "ta"]


def test_build_126_1_order_invalid_raises():
    for order in ([":ext_seq;", "ta"], [":ext_seq;", "ta", "tb", "tc"],
                  [":ext_seq;", "ta", "ta"]):
        try:
            T.build_126_1(_side(), _side(), order=order)
        except T.TrialRequestError as exc:
            assert str(exc)
            continue
        raise AssertionError("非法 order 应报错：%r" % (order,))


def test_build_request_default_top_order_matches_real_sample():
    payload = T.build_request(_side(), _side(), 3192)
    info = codec.parse_payload(payload)
    node, _end = amf3.decode(info["params_plain"])
    assert list(node.key_names) == [":ext_seq;", "tb", "ta"]


def test_build_126_1_disabled_slot():
    grid = [_common_pet(), {"disabled": True}, None, None, None, None, None, None, None]
    params = T.build_126_1(_side(grid=grid), _side())
    assert params["ta"]["ps"].split("#")[1] == "255"
    assert params["ta"]["sq"].split("#")[1] == "-1"


def test_build_126_1_elite_pet():
    elite = {"id": T.PET_ELITE_ID, "ri": T.PET_ELITE_RACE_ID,
             "ep": [500000000, 1450000, 1450000, 750000, 750000]}
    grid = [elite, None, None, None, None, None, None, None, None]
    params = T.build_126_1(_side(grid=grid), _side())
    pet = params["ta"]["cs"][0]
    assert list(pet.keys()) == ["id", "ri", "ep"]
    assert pet["ep"] == ("生命+500000000#超物攻+1450000#超魔攻+1450000"
                         "#超物防+750000#超魔防+750000")


def test_build_126_1_carries_follow_owner():
    owner = _common_pet(ccc=1, cci=3383)
    owner.pop("ccc")
    carry = _common_pet(3383, 7580)
    owner["carries"] = [carry]
    grid = [owner, None, None, None, None, None, None, None, None]
    params = T.build_126_1(_side(grid=grid), _side())
    assert [p["id"] for p in params["ta"]["cs"]] == [3375, 3383]


def test_build_126_1_optional_fields():
    pet = {"id": 1, "ri": 6506, "es": 1, "csg": None, "as": None,
           "smi": 7, "sci": 8, "cci": 9}
    grid = [pet, None, None, None, None, None, None, None, None]
    params = T.build_126_1(_side(grid=grid), _side())
    got = params["ta"]["cs"][0]
    assert got["csg"] is None and got["as"] is None
    assert (got["smi"], got["sci"], got["cci"]) == (7, 8, 9)


def test_build_request_roundtrip_through_codec():
    params = T.build_126_1(_side(), _side())
    payload = T.build_request(_side(), _side(), 3192, room_id=-1)
    info = codec.parse_payload(payload)
    assert info["cmd"] == "126_1" and info["msgId"] == 126
    inner = amf3.decode(info["params_plain"])[0].to_python()
    assert inner["ta"] == params["ta"]
    assert inner["tb"] == params["tb"]


def test_parse_126_1_roundtrip():
    left = _side()
    right = _side(grid=[None] * 9)
    owner = _common_pet(1, 6506, cci=2)
    owner["carries"] = [_common_pet(2, 6507)]
    right["grid"] = [owner] + [None] * 8
    params = T.build_126_1(left, right)
    parsed = T.parse_126_1(params)
    assert T.build_126_1(parsed["ta"], parsed["tb"]) == params
    assert parsed["ta"]["grid"][0]["id"] == 3375
    assert parsed["tb"]["grid"][0]["carries"][0]["id"] == 2


def test_parse_126_1_keeps_skin_face():
    pet = _common_pet(ri=6678)
    pet["face"] = 7532
    grid = [pet, None, None, None, None, None, None, None, None]
    params = T.build_126_1(_side(grid=grid), _side())
    assert params["ta"]["sq"].split("#")[0] == "7532"
    parsed = T.parse_126_1(params)
    assert parsed["ta"]["grid"][0]["face"] == 7532


# ------------------------------ 校验 ------------------------------

def _expect_error(left, right=None):
    try:
        T.build_126_1(left, right if right is not None else _side())
    except T.TrialRequestError as exc:
        assert str(exc)
        return str(exc)
    raise AssertionError("应当抛出 TrialRequestError")


def test_rejects_empty_side():
    msg = _expect_error(_side(grid=[None] * 9))
    assert "不能为空" in msg


def test_rejects_wrong_grid_length():
    grid = [_common_pet(), None]
    msg = _expect_error(_side(grid=grid))
    assert "9 格" in msg


def test_rejects_elite_buff_out_of_range():
    elite = {"id": T.PET_ELITE_ID, "ri": T.PET_ELITE_RACE_ID,
             "ep": [500000000, 100000, 1450000, 750000, 750000]}
    elite["ep"][1] = 100000 - 50000
    msg = _expect_error(_side(grid=[elite] + [None] * 8))
    assert "超物攻" in msg and "之间" in msg


def test_rejects_elite_buff_bad_step():
    elite = {"id": T.PET_ELITE_ID, "ri": T.PET_ELITE_RACE_ID,
             "ep": [500000000, 1450001, 1450000, 750000, 750000]}
    msg = _expect_error(_side(grid=[elite] + [None] * 8))
    assert "整数倍" in msg


def test_rejects_two_elites_on_one_side():
    elite = {"id": T.PET_ELITE_ID, "ri": T.PET_ELITE_RACE_ID,
             "ep": [500000000, 1450000, 1450000, 750000, 750000]}
    grid = [elite, None, None, elite, None, None, None, None, None]
    msg = _expect_error(_side(grid=grid))
    assert "最多 1 只白板" in msg


def test_rejects_bad_es():
    grid = [{"id": 1, "ri": 6506, "es": 9}] + [None] * 8
    msg = _expect_error(_side(grid=grid))
    assert "养成档" in msg


def test_rejects_bad_pet_id():
    grid = [_common_pet(pid=T.PET_COMMON_MAX_ID + 1)] + [None] * 8
    msg = _expect_error(_side(grid=grid))
    assert "1～" in msg


def test_rejects_too_many_team_buffs():
    msg = _expect_error(_side(bfs=[1, 2, 3, 4, 5]))
    assert "队伍 buff" in msg


def test_rejects_unknown_team_buff():
    msg = _expect_error(_side(bfs=[99]))
    assert "1～24" in msg


def test_rejects_parse_of_bad_params():
    try:
        T.parse_126_1({"ta": {}})
    except T.TrialRequestError as exc:
        assert "tb" in str(exc) or "缺少" in str(exc)
        return
    raise AssertionError("缺字段应报错")
