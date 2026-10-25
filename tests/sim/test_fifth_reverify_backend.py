# -*- coding: utf-8 -*-
"""第五点 Codex 修复复验 R01–R04：PVP 我方资格与关系必须按**最终解析出的实例**校验。"""
import copy

import pytest

from aoqi_client.formation_code import decode, encode
from aoqi_sim import lineup
from aoqi_sim.carry import build_carry
from aoqi_sim.lineup import LineupError
from tests.sim.test_fifth_review_pvp import CODE, ROSTER, build, opponent_stub, plugins, presets, pvp_src
from tests.sim.test_inputs import CARRY_ROWS


def run(src, code=CODE, roster=ROSTER, instance_choice=None, left_spec=None):
    return lineup.pvp_input(src, code, roster, opponent_stub(), "排位赛", presets(), plugins(),
                            instance_choice=instance_choice, left_spec={} if left_spec is None else left_spec)


def roster_without(race):
    out = copy.deepcopy(ROSTER)
    out["pets"] = [p for p in out["pets"] if p["race_id"] != race]
    return out


# ---------------------------------------------------------------- R01 英雄技授予者必须实际上阵

@pytest.mark.parametrize("choice", [None, {7505: 1}, {7505: 2}])
def test_R01_实际上阵的授予者保留英雄技(choice):
    inp, _w, _f = run(pvp_src(), instance_choice=choice)
    assert inp["heroes"]["0"]["skill_id"] == 306260


def test_R01_未拥有的授予者不能提供英雄技():
    with pytest.raises(LineupError) as e:
        run(pvp_src(), roster=roster_without(7505))
    assert any("英雄技 306260" in d for d in e.value.details), e.value.details


def hero_linked_case(kind):
    src = pvp_src()
    decoded = decode(CODE)
    decoded["ps"] = [entry for entry in decoded["ps"] if entry["p"] != 0]
    owner = decoded["ps"][1]
    if kind in ("契约", "召唤"):
        src["summon_coeffs"] = {"summoners": {9002: {9003: 1.0, 7505: 1.0}}, "contracts": {}}
        if kind == "召唤":
            owner["ar"] = 1
        else:
            owner.pop("ar", None)                        # 没有 ar 就是契约（官方缺省口径）
        owner["a"] = {"p": 8, "r": 7505}
    else:
        # 神使：保留代码原有的 7580 → 7573 携带关系，只把 9002 的同格附属换成 7505，
        # 否则会先撞上「7580 不能携带 7573」这种与英雄技无关的错，掩盖真正要验的负例。
        src["carry"] = build_carry(
            list(CARRY_ROWS) + [{"type": "4", "c": "9002", "ced": "7505", "sdes": "", "gimmick": ""}],
            src["dictionary"])
        owner["ar"] = 2
        owner["a"] = {"p": owner["p"], "r": 7505}
    return src, encode(decoded)


@pytest.mark.parametrize("kind", ["契约", "召唤"])
def test_R01_独立契约召唤精灵可以授予英雄技(kind):
    src, code = hero_linked_case(kind)
    inp, _warnings, _formation = run(src, code=code)
    assert inp["heroes"]["0"]["skill_id"] == 306260
    linked = next(unit for unit in inp["units"]
                  if unit["team"] == 0 and unit["race_id"] == 7505)
    assert linked["relation"]["kind"] == kind


def test_R01_未建立的召唤授予者不能授予英雄技():
    src, code = hero_linked_case("召唤")
    with pytest.raises(LineupError) as exc:
        run(src, code=code, roster=roster_without(7505))
    assert any("英雄技 306260" in detail for detail in exc.value.details), exc.value.details


def test_R01_同格神使不能授予英雄技():
    src, code = hero_linked_case("神使")
    with pytest.raises(LineupError) as exc:
        run(src, code=code)
    assert any("英雄技 306260" in detail for detail in exc.value.details), exc.value.details
    assert not any("不能携带" in detail for detail in exc.value.details), exc.value.details


# ---------------------------------------------------------------- R02 携带关系按实际皮肤实例精确匹配

def skin_case(carry_rows=None):
    src = pvp_src()
    src["dictionary"]["17580"] = dict(src["dictionary"]["7580"], raceId=17580, groupRaceId=7580)
    if carry_rows is not None:
        src["carry"] = build_carry(carry_rows, src["dictionary"])
    roster = copy.deepcopy(ROSTER)
    for pet in roster["pets"]:
        if pet["race_id"] == 7580:
            pet["race_id"] = 17580
    return src, roster


def test_R02_皮肤主人不在携带配置时拒绝():
    src, roster = skin_case()
    assert lineup.carry_kind(src, 17580, 7573) is None
    with pytest.raises(LineupError) as e:
        run(src, roster=roster)
    assert any("17580 不能携带 7573" in d for d in e.value.details), e.value.details


def test_R02_皮肤主人在携带配置里时通过且保留皮肤号():
    rows = [{"type": "4", "c": "17580", "ced": "7573", "sdes": "", "gimmick": ""}]
    src, roster = skin_case(rows)
    inp, _w, _f = run(src, roster=roster)
    assert next(u["race_id"] for u in inp["units"] if u["uid"] == "0:3") == 17580
    assert next(u["relation"] for u in inp["units"] if u["uid"] == "0:4") == {"kind": "神使", "owner": "0:3"}


# ---------------------------------------------------------------- R03 aN 与 pN 走同一套养成校验

BAD_SCHEME = {"schemes": [{"stargod": [{"id": 66, "level": 7}]}, None, None, None, None, None], "scheme": 0}


@pytest.mark.parametrize("key", ["p8", "a8"])
def test_R03_独立占格召唤精灵pN与aN同样拒绝非法方案(key):
    with pytest.raises(LineupError) as e:
        build({"extras": {key: copy.deepcopy(BAD_SCHEME)}})
    assert any("槽上限为 0" in d for d in e.value.details), e.value.details


def test_R03_同格神使的aN带实例raceId():
    roles = lineup.unit_roles(pvp_src(), CODE, ROSTER)
    assert roles["a1"]["race_id"] == 7573 and roles["a1"]["uid"] == "0:4"
    assert roles["a8"]["race_id"] == 9003 and roles["a8"]["uid"] == "0:6"
    with pytest.raises(LineupError) as e:
        build({"extras": {"a1": copy.deepcopy(BAD_SCHEME)}})
    assert any("左阵 a1" in d for d in e.value.details), e.value.details


# ---------------------------------------------------------------- R04 召唤表完整加载时没有主人行即非法

def ordinary_summoner_code():
    decoded = decode(CODE)
    decoded["ps"][0].update(ar=1, a={"p": 7, "r": 9003})
    decoded["ps"][2].pop("a")
    decoded["ps"][2].pop("ar")
    return encode(decoded)


def test_R04_没有召唤关系的普通精灵不能召唤():
    with pytest.raises(LineupError) as e:
        run(pvp_src(), code=ordinary_summoner_code())
    assert any("没有任何召唤关系" in d for d in e.value.details), e.value.details


def test_R04_召唤表缺失时给出关系未知警告():
    src = pvp_src()
    src["summon_coeffs"] = None
    _inp, warnings, _f = run(src, code=ordinary_summoner_code())
    assert any("关系未知" in w for w in warnings), warnings


# ---------------------------------------------------------------- R11 背包接口给出本体（皮肤实例归组）

def test_R11_背包接口按图鉴给出皮肤实例的本体(tmp_path):
    """前端图鉴只有灵初本体，皮肤实例（6986/7433 → 6984）要靠接口给的 base_race_id 才能进实例下拉。"""
    import json

    from aoqi_sim import webserver

    (tmp_path / "output").mkdir()
    pets = [{"instance_id": 1, "race_id": 6986, "name": "皮肤A", "power_max": 3},
            {"instance_id": 2, "race_id": 7433, "name": "皮肤B", "power_max": 2},
            {"instance_id": 3, "race_id": 6984, "name": "本体", "power_max": 1}]
    (tmp_path / "output" / "roster.json").write_text(json.dumps({"pets": pets}), encoding="utf-8")

    class Sim(object):
        roster_dir = str(tmp_path)

        def src(self):
            return {"dictionary": {"6984": {"raceId": 6984, "groupRaceId": 0},
                                   "6986": {"raceId": 6986, "groupRaceId": 6984},
                                   "7433": {"raceId": 7433, "groupRaceId": 6986}}}     # 两级链

    rows = webserver._roster(Sim())["pets"]
    assert [r["base_race_id"] for r in rows] == [6984, 6984, 6984]

    class Broken(Sim):
        def src(self):
            raise RuntimeError("资源读不到")

    rows = webserver._roster(Broken())["pets"]
    assert len(rows) == 3 and all("base_race_id" not in r for r in rows)   # 读不到资源只是不归组，列表照常
