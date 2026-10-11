# -*- coding: utf-8 -*-
"""第五点验收 V05–V07/V12/V23（P02/P06/P08）：本体去重、白板、面板覆盖校验、六套方案与旧存档兼容。

用 `tests.sim.test_lineup` 的合成 src；图鉴记录补上官方槽位字段（`stargodSlotMaxLevel` 等），
否则任何星神方案都会被「星神槽上限为 0」正确拒绝。
"""
import pytest

from aoqi_sim import lineup
from aoqi_sim.carry import build_carry
from aoqi_sim.inputs import _panel_keys
from aoqi_sim.lineup import LineupError
from aoqi_sim.plugins import load_dir
from aoqi_sim.sources import template_panel
from tests.sim.test_lineup import WB, side, trial_src

SKIN = 7095


def rich_src():
    src = trial_src()
    src["dictionary"]["6982"] = dict(src["dictionary"]["6982"], stargodSlotMaxLevel=8,
                                     astrolabeDefine="0|1#357|1#350|1#352|1#354|420",
                                     recBadgeIdStr="615#403|616#404")
    src["dictionary"][str(SKIN)] = {"raceId": SKIN, "groupRaceId": 6982, "orgName": "[皮肤]甲皮肤",
                                    "job": "21", "attributes": "22", "norSkillNo": 0,
                                    "ultSkillNo": 0, "legendSkillNo": None}
    return src


def plugin_ids(unit):
    return [p.get("id") if isinstance(p, dict) else p for p in unit.get("plugins") or []]


def with_scheme(scheme, index=0, **extra):
    item = dict(extra)
    item.update({"schemes": [scheme] + [None] * 5, "scheme": index})
    return side([{"p": 0, "r": 6982}], {"p0": item})


# ---------------------------------------------------------------- V07 本体去重

def test_同本体不同皮肤与多实例都阻止():
    src = rich_src()
    errors = lineup.validate_side(src, side([{"p": 0, "r": 6982}, {"p": 1, "r": SKIN}]), 0)
    text = "；".join(errors)
    assert "重复上阵" in text and "本体 6982" in text and "1 号格" in text
    same = lineup.validate_side(src, side([{"p": 0, "r": 6982}, {"p": 2, "r": 6982}]), 0)
    assert any("重复上阵" in e for e in same)
    # 2026-10-11 规格第 3 节：神使与独立本体允许共存（两组之间不去重，官方携带配对仍要核验）
    src["carry"] = build_carry([{"type": "4", "c": "6982", "ced": "7095", "sdes": "携同测试神使出战"}],
                               src["dictionary"])
    linked = side([{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": SKIN}}])
    assert lineup.validate_side(src, linked, 0) == []
    # 主精灵与独立占格的契约精灵同本体仍要阻止（同属独立占格单位）
    contract = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": SKIN}}])
    assert any("重复上阵" in e for e in lineup.validate_side(src, contract, 0, "6+1", None))
    # 同一只真实神使不能同时挂在两位主人身上；两位主人各自带**不同**神使则合法
    two_owners = side([{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 166645}},
                       {"p": 1, "r": 7577, "ar": 2, "a": {"p": 1, "r": 166645}}],
                      {"a0": WB, "a1": WB})
    assert any("重复上阵" in e for e in lineup.validate_side(src, two_owners, 0))

def test_双方各一只合法且单只不算重复():
    src = rich_src()
    assert lineup.validate_side(src, side([{"p": 0, "r": 6982}]), 0) == []
    assert lineup.validate_side(src, side([{"p": 0, "r": 6982}]), 1) == []       # 双方可各一只
    assert lineup.validate_side(src, side([{"p": 3, "r": SKIN}]), 0) == []      # 替换自身不算重复
    assert lineup.validate_side(src, side([{"p": 0, "r": 6982}, {"p": 1, "r": 7577}]), 0) == []


def test_第二只白板非法含关联位置():
    src = rich_src()
    src["carry"] = build_carry([{"type": "4", "c": "6982", "ced": "166645", "sdes": "携同白板"}],
                               src["dictionary"])
    both = side([{"p": 4, "r": 166645}, {"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 166645}}],
                {"p4": WB, "a0": WB})
    errors = lineup.validate_side(src, both, 0)
    text = "；".join(errors)
    assert "白板精英每方最多 1 只" in text and "关联" in text
    # 规格第 3 节后白板主精灵与同格白板神使不再判「本体重复」，白板数量上限仍独立生效
    assert any("白板精英每方最多 1 只" in e for e in errors)
    assert not any("重复上阵" in e for e in errors)
    # 独立占格位出现第二只白板（含关联位置）依旧被白板上限拦下
    contract = side([{"p": 4, "r": 166645, "a": {"p": 8, "r": 166645}}], {"p4": WB, "a8": WB})
    assert any("白板精英每方最多 1 只" in e for e in lineup.validate_side(src, contract, 0))
    # 关联位是唯一白板时不再报白板数量错
    one = side([{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 166645}}, {"p": 1, "r": 7577}],
               {"a0": WB})
    assert not any("白板" in e for e in lineup.validate_side(src, one, 0))


# ---------------------------------------------------------------- V12 面板覆盖

def override_side(value):
    return side([{"p": 0, "r": 6982}], {"p0": {"panel_override": value}})


@pytest.mark.parametrize("value", [{"强化之力": 0}, {"抵抗之力": 120}, {"生命": 3000000, "速度": 150},
                                   {}])
def test_面板覆盖合法的0与正整数(value):
    src = rich_src()
    assert lineup.validate_side(src, override_side(value), 0) == []
    units, _p, _w, info = lineup.side_build(src, override_side(value), 0)
    assert units[0].get("panel_override") in (value, None) or value == {}
    assert isinstance(info[units[0]["uid"]]["override"], dict)


@pytest.mark.parametrize("value, needle", [
    ({"强化之力": -1}, "不能为负数"),
    ({"强化之力": 1.5}, "应为整数"),
    ({"强化之力": float("nan")}, "有限"),
    ({"强化之力": float("inf")}, "有限"),
    ({"强化之力": True}, "应为数值"),
    ({"生命": "100"}, "应为数值"),
    ({"未知字段": 1}, "不是面板字段"),
    ("坏", "应为对象"),
    (1, "应为对象"),
])
def test_面板覆盖非法值两层都拒绝(value, needle):
    src = rich_src()
    errors = lineup.validate_side(src, override_side(value), 0)
    assert any(needle in e for e in errors), (value, errors)
    with pytest.raises(LineupError) as e:
        lineup.side_build(src, override_side(value), 0)
    assert any(needle in d for d in e.value.details)


def test_覆盖直接替换面板值不叠加():
    src = rich_src()
    base_units, _p, _w, _i = lineup.side_build(src, side([{"p": 0, "r": 6982}]), 0)
    base_panel = base_units[0]["panel"]
    units, _p, _w, info = lineup.side_build(src, override_side({"生命": 7000000, "强化之力": 500}), 0)
    unit = units[0]
    assert unit["panel"]["生命"] == 7000000                        # 替换，不是「计算值 + 7000000」
    assert unit["panel"]["强化之力"] == 500
    assert unit["panel"]["速度"] == base_panel["速度"]              # 未覆盖字段仍是计算值
    assert unit["panel_override"] == {"生命": 7000000, "强化之力": 500}
    assert {k: info[unit["uid"]]["panel"][k] for k in base_panel} == base_panel


def test_空覆盖恢复计算值而不是写0():
    src = rich_src()
    base_units, _p, _w, _i = lineup.side_build(src, side([{"p": 0, "r": 6982}]), 0)
    units, _p, _w, info = lineup.side_build(src, override_side({}), 0)
    assert units[0]["panel"] == base_units[0]["panel"]
    assert info[units[0]["uid"]]["override"] == {}
    assert units[0]["panel"]["强化之力"] == base_units[0]["panel"]["强化之力"] != 0


# ---------------------------------------------------------------- P08 六套方案

def build_input(src, extra, plugins):
    """走完整链路（含 _assemble）：只有输入里的单位才带装配后的战斗插件。"""
    left = side([{"p": 0, "r": 6982}], {"p0": extra} if extra is not None else {})
    right = side([{"p": 4, "r": 166645}], {"p4": WB})
    inp, warnings = lineup.trial_input(src, left, right, "精灵试用", {}, plugins)
    return [u for u in inp["units"] if u["uid"] == "0:100"][0], inp


def test_方案替换来源后面板项与战斗项一起变():
    src = rich_src()
    plugins = load_dir("plugins")
    base_unit, _inp = build_input(src, None, plugins)
    assert base_unit["panel"]["起始气势"] == 0
    assert "星神:气贯星河" not in plugin_ids(base_unit)

    unit, _inp = build_input(src, {"schemes": [{"stargod": [{"id": 66, "level": 8}]}] + [None] * 5,
                                  "scheme": 0}, plugins)
    assert unit["panel"]["起始气势"] == 80                          # 面板项来自方案
    assert plugin_ids(unit).count("星神:气贯星河") == 1             # 战斗项只装配一次
    assert plugin_ids(unit).count("元魂:觉醒减伤") == 1             # 未替换的来源照常装配，不重复

    off, _inp = build_input(src, {"schemes": [{"stargod": []}] + [None] * 5, "scheme": 0}, plugins)
    assert off["panel"]["起始气势"] == 0                            # 卸下：面板项恢复
    assert "星神:气贯星河" not in plugin_ids(off)                   # 战斗项同时移除
    assert plugin_ids(off) == plugin_ids(base_unit)

    astro, _inp = build_input(src, {"schemes": [{"astrolabe": []}] + [None] * 5, "scheme": 0}, plugins)
    assert astro["panel"]["生命"] < base_unit["panel"]["生命"]      # 星轮面板项移除
    assert plugin_ids(astro) == plugin_ids(base_unit)               # 星轮没有战斗项，不误删


def test_六套方案按序号生效且互不污染():
    src = rich_src()
    plugins = load_dir("plugins")
    schemes = [{"stargod": [{"id": 66, "level": 8}]}, {"stargod": []}]
    first = side([{"p": 0, "r": 6982}], {"p0": {"schemes": schemes, "scheme": 0}})
    second = side([{"p": 0, "r": 6982}], {"p0": {"schemes": schemes, "scheme": 1}})
    u0, _p, _w, i0 = lineup.side_build(src, first, 0, plugins=plugins)
    u1, _p, _w, i1 = lineup.side_build(src, second, 0, plugins=plugins)
    assert u0[0]["panel"]["起始气势"] == 80 and u1[0]["panel"]["起始气势"] == 0
    assert i0[u0[0]["uid"]]["scheme"] == 0 and i1[u1[0]["uid"]]["scheme"] == 1
    assert len(i0[u0[0]["uid"]]["schemes"]) == 6                   # 定长 6 套
    assert i0[u0[0]["uid"]]["schemes"][1]["stargod"] == []         # 方案 2 仍是自己的「卸下」
    assert i0[u0[0]["uid"]]["schemes"][2]["stargod"] is None       # 未用到的方案保持空
    assert i0[u0[0]["uid"]]["schemes"][0]["stargod"] == [{"id": 66, "level": 8}]
    # 序号越界要报中文错误
    bad = side([{"p": 0, "r": 6982}], {"p0": {"schemes": schemes, "scheme": 6}})
    assert any("方案序号" in e or "序号" in e for e in lineup.validate_side(src, bad, 0))


@pytest.mark.parametrize("scheme, needle", [
    ({"stargod": [{"id": 66, "level": 7}]}, "没有 7 级"),
    ({"stargod": [{"id": 966, "level": 8}]}, "配置里没有星神 966"),
    ({"stargod": [{"id": 66, "level": 8}] * 9}, "最多 8 个"),
    ({"badge": [{"id": 615, "level": 6}]}, "没有 6 级"),
    ({"astrolabe": [[{"id": 999, "lit": True}]]}, "配置里没有星灵 999"),
])
def test_方案槽位等级非法被拒(scheme, needle):
    src = rich_src()
    bad = with_scheme(scheme)
    errors = lineup.validate_side(src, bad, 0)
    assert any(needle in e for e in errors), (scheme, errors)
    with pytest.raises(LineupError) as e:
        lineup.side_build(src, bad, 0)
    assert any(needle in d for d in e.value.details)


# ---------------------------------------------------------------- V23 旧存档兼容

def test_旧存档缺新字段与显式空一致():
    src = rich_src()
    old = side([{"p": 0, "r": 6982}])
    explicit = side([{"p": 0, "r": 6982}],
                    {"p0": {"schemes": None, "scheme": None, "panel_override": None, "plugins": None}})
    a, pa, _wa, _ia = lineup.side_build(src, old, 0)
    b, pb, _wb, _ib = lineup.side_build(src, explicit, 0)
    assert a[0]["panel"] == b[0]["panel"] == _panel_keys(
        template_panel(src, 6982, 5, wildcard_converted=False)["panel"])
    assert pa == pb and plugin_ids(a[0]) == plugin_ids(b[0])
    assert a[0].get("panel_override") in (None, {}) and b[0].get("panel_override") in (None, {})
    # 旧调用（不传新参数）走同一条链路
    wb = side([{"p": 4, "r": 166645}], {"p4": WB})
    inp, _w = lineup.trial_input(src, old, wb, "精灵试用", {}, {})
    assert [u["panel"] for u in inp["units"] if u["uid"] == "0:100"] == [a[0]["panel"]]


def test_非法旧数据可诊断且不静默丢精灵():
    src = rich_src()
    wb = side([{"p": 4, "r": 166645}], {"p4": WB})
    with pytest.raises(LineupError) as e:
        lineup.trial_input(src, side([{"p": 0, "r": 6982}], {"p7": {}}), wb, "精灵试用", {}, {})
    assert any("p7" in d for d in e.value.details)
    # 旧版本遗留的附加项字段：给出中文诊断，不能静默忽略
    errors = lineup.validate_side(src, side([{"p": 0, "r": 6982}], {"p0": {"旧字段": 1}}), 0)
    assert any("不认识" in x and "旧字段" in x for x in errors)
    # 非法方案逐条报错，单位不会被静默丢掉
    bad = with_scheme({"stargod": [{"id": 966, "level": 8}]})
    with pytest.raises(LineupError) as e2:
        lineup.trial_input(src, bad, wb, "精灵试用", {}, {})
    assert any("966" in d for d in e2.value.details)
    # 附加项指向不存在的格子也要报出来
    assert any("没有精灵" in x for x in lineup.validate_side(src, side([{"p": 0, "r": 6982}], {"a5": {}}), 0))
