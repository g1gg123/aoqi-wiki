# -*- coding: utf-8 -*-
"""第五点验收 P01/V01–V03：PVP 我方阵型加成、场景插件增删与单位 extras 贯通（右阵保持导入值）。"""
import pytest

from aoqi_sim import lineup
from aoqi_sim.lineup import LineupError
from aoqi_sim.plugins import load_dir, load_plugin
from tests.sim.test_inputs import CODE, ROSTER, formation_src
from tests.sim.test_lineup import opponent, opp_src, raw

TEST_PLUGIN = {"id": "测试:增伤", "name": "增伤", "status": "待验证", "params": {},
               "triggers": [{"when": "开战", "target": "自身",
                             "do": [{"effect": "伤害提升", "value": 0.1}]}]}
SCENE_PLUGIN = {"id": "场景:测试", "name": "测试规则", "status": "待验证", "params": {},
                "triggers": [{"when": "开战", "target": "自身",
                              "do": [{"effect": "伤害提升", "value": 0.1}]}]}
BASE_PRESET = {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
               "scene": {"lineup": "6+1", "pvp": True}}


def pvp_src():
    """PVP 我方测试用的 src：自带 CODE 用到的图鉴记录、职业表、携带表与召唤表。

    **必须自带**：PVP 我方的合法性按「实际阵型代码 + 背包」校验（英雄技资格、携带/召唤关系、
    本体去重、白板数量），图鉴缺项会让这些校验无从判定。早先这里依赖
    `test_fifth_review_webserver.rich_src` 往共享 `DICTIONARY` 里补记录，单独跑本模块就会失败；
    现在两边都引用 `tests.sim.test_inputs` 的同一份桩，不再有隐式顺序依赖。
    """
    from aoqi_sim.carry import build_carry

    from tests.sim.test_inputs import CARRY_ROWS, DICTIONARY, JOB_TYPES, SUMMON_COEFFS

    src = formation_src()
    src.update({k: v for k, v in opp_src().items() if k not in ("dictionary", "skills")})
    src["dictionary"] = dict(src["dictionary"], **DICTIONARY, **opp_src()["dictionary"])
    src["job_types"] = JOB_TYPES
    src["carry"] = build_carry(CARRY_ROWS, src["dictionary"])
    src["summon_coeffs"] = SUMMON_COEFFS
    return src


def plugins():
    out = dict(load_dir("plugins"))
    out[TEST_PLUGIN["id"]] = load_plugin(TEST_PLUGIN)
    out[SCENE_PLUGIN["id"]] = load_plugin(SCENE_PLUGIN)
    return out


def presets(plugins_=None):
    preset = dict(BASE_PRESET)
    if plugins_ is not None:
        preset = dict(preset, scene=dict(preset["scene"], plugins=plugins_))
    return {preset["id"]: preset}


def opponent_stub(addpi=3):
    return opponent("11#0#0#0#0#0#0#0#0", [raw(11)], addpi=addpi)


def build(left_spec=None, scene_plugins=None, port=3):
    return lineup.pvp_input(pvp_src(), CODE, ROSTER, opponent_stub(port), "排位赛",
                            presets(scene_plugins), plugins(), left_spec=left_spec)


def unit_ids(inp, team=0):
    return {u["uid"]: [p.get("id") if isinstance(p, dict) else p for p in u["plugins"]]
            for u in inp["units"] if u["team"] == team}


def panels(inp, team=0):
    return {u["uid"]: dict(u["panel"]) for u in inp["units"] if u["team"] == team}


# ---------------------------------------------------------------- V01 阵型加成

def test_左阵affix生效右阵保持导入值():
    zero, _w, _f = build({"affix": 0})
    five, _w, _f = build({"affix": 5})
    assert zero["scene"]["formation_affix"] == {"0": 0, "1": 3}       # 右阵沿用抓包 addpi=3
    assert five["scene"]["formation_affix"] == {"0": 5, "1": 3}
    assert zero["scene"]["formation_affix"] != five["scene"]["formation_affix"]
    # 加成不能先计入面板（引擎按既有时机应用）
    assert panels(zero) == panels(five)
    # 两个输入都能跑完，说明加成确实交给了引擎既有时机
    from aoqi_sim.engine import Engine
    for inp in (zero, five):
        result = Engine(inp, plugins()).run()
        assert result["winner"] in (0, 1)


# ---------------------------------------------------------------- V02 场景插件

def test_场景插件增删双方独立且同项去重():
    scene = {"0": [SCENE_PLUGIN["id"]], "1": [SCENE_PLUGIN["id"]]}
    off, _w, _f = build({"affix": 0, "scene_plugins_off": [SCENE_PLUGIN["id"]]}, scene)
    assert off["scene"]["plugins"]["0"] == []                          # 左阵关掉
    assert off["scene"]["plugins"]["1"] == [SCENE_PLUGIN["id"]]        # 右阵不受影响
    added, _w, _f = build({"affix": 0, "scene_plugins_add": [SCENE_PLUGIN["id"]]},
                          {"0": [], "1": []})
    assert added["scene"]["plugins"]["0"] == [SCENE_PLUGIN["id"]]
    assert added["scene"]["plugins"]["1"] == []
    # 同项重复：后端直接拒绝（HTTP 层先清洗去重，所以正常请求不会走到这里）
    with pytest.raises(LineupError) as e:
        build({"affix": 0, "scene_plugins_add": [SCENE_PLUGIN["id"]] * 2}, {"0": [], "1": []})
    assert any("重复" in d for d in e.value.details)
    from aoqi_sim.webserver import _checked_side

    cleaned = _checked_side({"affix": 0, "scene_plugins_add": [SCENE_PLUGIN["id"]] * 2}, 0)
    assert cleaned["scene_plugins_add"] == [SCENE_PLUGIN["id"]]
    assert cleaned["extras"] == {}


@pytest.mark.parametrize("field, value, needle", [
    ("scene_plugins_add", ["场景:不存在"], "不存在"),
    ("scene_plugins_add", ["星神:气贯星河"], "不是场景插件"),
])
def test_未知与错类场景插件报中文错误(field, value, needle):
    with pytest.raises(LineupError) as e:
        build({"affix": 0, field: value})
    assert any(needle in d for d in e.value.details), e.value.details


def test_单位插件增删不误改他人():
    base, _w, _f = build({"affix": 0})
    # CODE 解出的左阵：0 号格 0:2、1 号格 0:3、5 号格 0:5（主体），1 号格 0:4（神使）、8 号格 0:6（召唤）
    left = {"affix": 0, "extras": {"p1": {"plugins": [TEST_PLUGIN["id"]]},
                                   "p0": {"plugins_remove": ["星神:气贯星河"]}}}
    inp, _w, _f = build(left)
    added = unit_ids(inp)
    before = unit_ids(base)
    assert TEST_PLUGIN["id"] in added["0:3"] and TEST_PLUGIN["id"] not in before["0:3"]
    assert "星神:气贯星河" not in added["0:2"] and "星神:气贯星河" in before["0:2"]
    assert added["0:5"] == before["0:5"] and added["0:6"] == before["0:6"]   # 未指定的格不动
    assert added["0:4"] == before["0:4"]                                     # 神使不被主人格误改


# ---------------------------------------------------------------- V03 extras 映射

def test_extras按实际uid映射不误改他人():
    base, _w, _f = build({"affix": 0})
    extras = {"p0": {"panel_override": {"速度": 123}},
              "p1": {"panel_override": {"速度": 456}},
              "a1": {"panel_override": {"速度": 789}},
              "p5": {"panel_override": {"速度": 321}}}
    inp, _w, _f = build({"affix": 0, "extras": extras})
    now, before = panels(inp), panels(base)
    assert now["0:2"]["速度"] == 123          # 0 号格主精灵（实例 2）——不是 100+0
    assert now["0:3"]["速度"] == 456          # 1 号格主精灵（实例 3）
    assert now["0:4"]["速度"] == 789          # 1 号格神使（实例 4）：a1 只改关联位
    assert now["0:5"]["速度"] == 321          # 5 号格主精灵（实例 5）
    assert now["0:6"]["速度"] == before["0:6"]["速度"]              # 未指定的召唤兽不动
    assert now["0:2"]["速度"] != before["0:2"]["速度"]
    roles = inp["sources"]["left_spec"]["unit_roles"]
    assert roles["p0"]["uid"] == "0:2" and roles["a1"]["uid"] == "0:4"
    assert roles["a1"]["role"] == "link" and roles["a1"]["owner_uid"] == "0:3"
    # 右阵不受我方 extras 影响
    assert ({u["uid"]: u["panel"] for u in inp["units"] if u["team"] == 1}
            == {u["uid"]: u["panel"] for u in base["units"] if u["team"] == 1})


def test_extras非法项报中文错误():
    with pytest.raises(LineupError) as e:
        build({"affix": 0, "extras": {"p7": {"panel_override": {"速度": 1}}}})
    assert any("没有可用精灵" in d or "格子没有精灵" in d for d in e.value.details)
    with pytest.raises(LineupError) as e2:
        build({"affix": 0, "extras": {"p0": {"plugins": ["星神:不存在"]}}})
    assert any("不在插件库" in d for d in e2.value.details)
    with pytest.raises(LineupError) as e3:
        build({"affix": 0, "extras": {"p0": {"panel_override": {"速度": -1}}}})
    assert any("不能为负数" in d for d in e3.value.details)
    with pytest.raises(LineupError) as e4:
        build({"affix": 0, "extras": {"p0": {"plugins_add": ["场景:测试"]}}})
    assert any("不是养成插件" in d or "不在插件库" in d for d in e4.value.details)


def test_旧调用默认行为与旧形态一致():
    """旧调用（不传 left_spec）与显式 left_spec 在插件/面板/角色上完全一致。

    2026-12-07 修正：**攻方档位不再默认 0**。不传 left_spec 时必须读攻方阵型代码
    顶层的 a（CODE 里是 a6），显式给 affix 时显式优先；旧断言把「bug 导致的 0 档」
    固化成了期望值，这里改成按新口径分别断言，其余字段仍要求逐项相等。
    """
    old, _w, _f = lineup.pvp_input(pvp_src(), CODE, ROSTER, opponent_stub(), "排位赛",
                                   presets(), plugins())
    new, _w, _f = build({"affix": 0})
    assert old["scene"]["formation_affix"] == {"0": 6, "1": 3}   # 攻方读代码 a=6，右阵沿用 addpi=3
    assert new["scene"]["formation_affix"] == {"0": 0, "1": 3}    # 显式 0 档优先于代码
    assert old["sources"]["left_spec"]["affix_source"] == "code"
    assert new["sources"]["left_spec"]["affix_source"] == "explicit"
    assert old["scene"]["plugins"] == new["scene"]["plugins"]
    assert panels(old) == panels(new)
    assert unit_ids(old) == unit_ids(new)
    # 旧形态 left_extras（按 uid）继续可用
    legacy = {"0:3": {"plugins_add": [TEST_PLUGIN["id"]]}}
    inp, _w, _f = lineup.pvp_input(pvp_src(), CODE, ROSTER, opponent_stub(), "排位赛", presets(),
                                   plugins(), left_extras=legacy)
    assert TEST_PLUGIN["id"] in unit_ids(inp)["0:3"]
    assert unit_ids(inp)["0:2"] == unit_ids(old)["0:2"]
