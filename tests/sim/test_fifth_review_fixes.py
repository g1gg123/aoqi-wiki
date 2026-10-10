# -*- coding: utf-8 -*-
"""Codex 第五点验收修复：F02/F04/F05/F06/F07 的正式回归断言（PVP 有效阵容、资格与覆盖）。

每条都先复现过缺陷（`tmp/review-fifth/backend_repros.py`），这里断言**修复后的期望行为**：
- F02 当前方案显式卸空星神后，最终编码与战斗插件必须一致（不能按原背包装回）；
- F04 PVP 我方英雄技必须由实际代码里的上阵超级英雄授予，无资格要拒绝；
- F05 PVP 我方携带/召唤关系必须过官方配置，伪造组合要拒绝；
- F06 独立占格召唤兽的 extras 键要按**它自己占的格**（`a8`），不能映射到主人格；
- F07 白板支持的覆盖字段必须真的生效，不支持的必须前后端拒绝。
"""
import pytest

from aoqi_sim import lineup
from aoqi_sim.lineup import LineupError
from tests.sim.test_fifth_review_pvp import build, opponent_stub, plugins, presets, pvp_src
from tests.sim.test_inputs import CODE, ROSTER
from tests.sim.test_lineup import WB, side, trial_src


def unit_of(inp, uid):
    return [u for u in inp["units"] if u["uid"] == uid][0]


def plugin_ids(unit):
    return [p.get("id") if isinstance(p, dict) else p for p in unit.get("plugins") or []]


# ------------------------------------------------------------------ F02 最终编码装配

def test_F02_方案卸空星神后战斗插件同步移除():
    """R2：显式空星神槽 → 最终 codes.stargod 为空，input.plugins 里不能还有星神插件。"""
    base, _w, _f = build({})
    assert "星神:气贯星河" in plugin_ids(unit_of(base, "0:2")), "基线应带背包的星神插件"
    inp, _w, _f = build({"extras": {"p0": {"schemes": [
        {"stargod": []}, None, None, None, None, None], "scheme": 0}}})
    unit = unit_of(inp, "0:2")
    codes = inp["sources"]["left_spec"]["panel_info"][2]["codes"]
    assert codes["stargod"] == ""                       # 显式空数组 = 卸空
    assert "星神:气贯星河" not in plugin_ids(unit)        # 装配必须用最终编码
    assert "星神:气贯星河" not in (inp["sources"].get("unmodeled") or {})


def test_F02_方案换星神后面板与战斗插件都按新装备():
    """换一颗有战斗效果的星神：面板与插件都跟着换，不残留旧的那颗。"""
    from tests.sim.test_fifth_review_override import rich_src

    board = side([{"p": 0, "r": 6982}], {"p0": {"schemes": [
        {"stargod": [{"id": 67, "level": 8}]}, None, None, None, None, None], "scheme": 0}})
    units, _p, _w, _i = lineup.side_build(rich_src(), board, 0)
    unit = units[0]
    assert unit["panel"]["起始气势"] != 80                     # 换成 67 后不再有气贯星河的 +80
    assert "星神:气贯星河" not in plugin_ids(unit)              # 旧背包星神不再装配


def test_F02_方案只给星轮时星神沿用背包():
    """只替换星轮的方案不能把星神一起清掉：未显式给出的来源沿用基础编码（PVP 背包）。"""
    inp, _w, _f = build({"extras": {"p0": {"schemes": [
        {"astrolabe": [[{"id": 0, "lit": True}]]}, None, None, None, None, None], "scheme": 0}}})
    codes = inp["sources"]["left_spec"]["panel_info"][2]["codes"]
    assert codes["stargod"] == "66:8:66"                # 背包原值，没有被方案清掉
    assert codes["astrolabe"] == "0:1"                  # 只有星轮被替换
    assert "星神:气贯星河" in plugin_ids(unit_of(inp, "0:2"))


# ------------------------------------------------------------------ F04 英雄技资格

def test_F04_无授予者的英雄技被拒():
    """R3：候选为空时，代码里的英雄技号不能让构建通过（原实现放行 999999）。"""
    from aoqi_client.formation_code import decode, encode

    src = pvp_src()
    decoded = decode(CODE)
    decoded["sc"] = {"h": {"i": 999999}}
    with pytest.raises(LineupError) as e:
        lineup.pvp_input(src, encode(decoded), ROSTER, opponent_stub(), "排位赛",
                         presets(), plugins(), left_spec={})
    assert any("没有对应的上阵超级英雄" in d for d in e.value.details)


def test_F04_有授予者时英雄技照常通过():
    """正例：代码里的 306260 由 7505（官方超级英雄职业 + 非零英雄技）授予，构建通过。"""
    inp, _w, _f = build({})
    assert inp["sources"]["formation_code"]["hero_skill"] == 306260


def test_F04_不带left_spec也要校验资格():
    """旧调用（不传 left_spec）同样不能绕过资格校验。"""
    from aoqi_client.formation_code import decode, encode

    src = pvp_src()
    decoded = decode(CODE)
    decoded["sc"] = {"h": {"i": 999999}}
    with pytest.raises(LineupError) as e:
        lineup.pvp_input(src, encode(decoded), ROSTER, opponent_stub(), "排位赛", presets(), plugins())
    assert any("超级英雄" in d for d in e.value.details)


# ------------------------------------------------------------------ F05 携带/召唤关系

def _src_with(race):
    """pvp_src() + 一个只在图鉴里、没有任何官方关系的 raceId（用来伪造关联组合）。"""
    src = pvp_src()
    src["dictionary"][str(race)] = {"raceId": race, "orgName": "伪造%d" % race, "groupRaceId": 0,
                                    "job": None, "heroSkillNo": 0, "quality": ""}
    return src


def test_F05_伪造携带组合被拒():
    """R4：CarryConfig 里没有的 (主人, 附属) 组合必须拒绝（原实现把原主体转成神使）。"""
    from aoqi_client.formation_code import decode, encode

    src = _src_with(7778)
    src["carry"] = []                                   # 表存在但没有这条关系
    decoded = decode(CODE)
    decoded["ps"][1]["a"]["r"] = 7778                   # 7580 携带 7778：不在 CarryConfigXML
    with pytest.raises(LineupError) as e:
        lineup.pvp_input(src, encode(decoded), ROSTER, opponent_stub(), "排位赛",
                         presets(), plugins(), left_spec={})
    assert any("CarryConfigXML" in d for d in e.value.details)


def test_F05_伪造召唤组合被拒():
    """召唤表里配置了主人却没有该契约时必须拒绝（R4 的召唤侧）。"""
    from aoqi_client.formation_code import decode, encode

    src = _src_with(7777)
    decoded = decode(CODE)
    # 9002 的契约改成 7777：召唤表里 9002 只有 9003，7777 不在其中
    for entry in decoded["ps"]:
        if entry.get("ar") == 1 and entry.get("a"):
            entry["a"]["r"] = 7777
    with pytest.raises(LineupError) as e:
        lineup.pvp_input(src, encode(decoded), ROSTER, opponent_stub(), "排位赛",
                         presets(), plugins(), left_spec={})
    assert any("SummonConfig" in d for d in e.value.details)


def test_F05_图鉴里没有的关联编号被拒():
    """图鉴里根本没有的关联 raceId 也要报出来，不能因为解析不出单位就整条跳过。"""
    from aoqi_client.formation_code import decode, encode

    decoded = decode(CODE)
    decoded["ps"][1]["a"]["r"] = 88888
    with pytest.raises(LineupError) as e:
        lineup.pvp_input(pvp_src(), encode(decoded), ROSTER, opponent_stub(), "排位赛",
                         presets(), plugins(), left_spec={})
    assert any("不在图鉴" in d for d in e.value.details)


def test_F05_官方携带与召唤关系照常通过():
    inp, _w, _f = build({})
    rel = {u["uid"]: u.get("relation") for u in inp["units"] if u["team"] == 0}
    assert rel["0:4"] == {"kind": "神使", "owner": "0:3"}            # 7580 → 7573（CarryConfig 有）
    assert rel["0:6"] == {"kind": "召唤", "owner": "0:5"}            # 9002 → 9003（召唤表有）


# ------------------------------------------------------------------ F06 关联键按实际格

def test_F06_独立占格召唤兽的extras键按自己的格():
    """R1：9 号格（slot 8）的召唤兽用 `a8`，`p8` 与 `a8` 都指向同一个实例 uid。"""
    roles = lineup.unit_roles(pvp_src(), CODE, ROSTER)
    assert roles["p8"]["uid"] == "0:6" and roles["p8"]["instance_id"] == 6
    assert roles["a8"]["uid"] == "0:6" and roles["a8"]["instance_id"] == 6
    assert roles["a8"]["slot"] == 8 and roles["a8"]["owner_slot"] == 5
    assert roles["a8"]["kind"] == "召唤"
    # 神使与主人同格：键是主人格
    assert roles["a1"]["uid"] == "0:4" and roles["a1"]["owner_slot"] == 1
    # 前端提交 a8 应被接受，并作用到该召唤兽
    inp, _w, _f = build({"extras": {"a8": {"panel_override": {"速度": 987}}}})
    assert unit_of(inp, "0:6")["panel"]["速度"] == 987
    assert unit_of(inp, "0:5")["panel"]["速度"] != 987


def test_F06_同一实例被两个键引用时报错():
    with pytest.raises(LineupError) as e:
        build({"extras": {"p8": {"panel_override": {"速度": 1}}, "a8": {"panel_override": {"速度": 2}}}})
    assert any("同时引用" in d for d in e.value.details)


# ------------------------------------------------------------------ F07 白板覆盖

def test_F07_白板支持的力量与气势覆盖真的生效():
    """R6：强化/抵抗/起始气势在白板范围里，必须进面板与开战气势，而不是只记来源。"""
    units, _p, _w, _i = lineup.side_build(trial_src(), side([{"p": 0, "r": 166645}], {
        "p0": dict(WB, panel_override={"强化之力": 777, "抵抗之力": 888, "起始气势": 99})}), 0)
    unit = units[0]
    assert unit["panel"]["强化之力"] == 777
    assert unit["panel"]["抵抗之力"] == 888
    assert unit["panel"]["起始气势"] == 99
    assert unit["initial"]["vigour"] == 50 + 99          # BASE_VIGOUR + 起始气势
    assert set(unit["panel_source"]) == {"强化之力", "抵抗之力", "起始气势"}


def test_F07_白板不支持的覆盖字段前后端都拒绝():
    """速度不在白板支持范围：必须报中文错误，不能既记成功来源又不消费。"""
    board = side([{"p": 0, "r": 166645}],
                 {"p0": dict(WB, panel_override={"速度": 100})})
    errors = lineup.validate_side(trial_src(), board, 0)
    assert any("白板精英的面板覆盖只支持" in e for e in errors)
    with pytest.raises(LineupError) as e:
        lineup.side_build(trial_src(), board, 0)
    assert any("白板精英的面板覆盖只支持" in d for d in e.value.details)


def test_F07_白板生命覆盖仍是开战生命基数():
    units, _p, _w, _i = lineup.side_build(trial_src(), side([{"p": 0, "r": 166645}], {
        "p0": dict(WB, panel_override={"生命": 5000000})}), 0)
    assert units[0]["initial"]["max_hp"] == 5000000 + lineup.WHITEBOARD_HP_BASE
