# -*- coding: utf-8 -*-
"""第五点验收 P06/V12/V15：面板覆盖的真实有效值、被插件实际消费，以及预览与运行一致。"""
import json
import os

import pytest

from aoqi_sim import lineup
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _panel_keys
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.webserver import SimContext, _unit_preview
from tests.sim.test_lineup import WB, side, trial_src

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

COST_PLUGIN = {"id": "测试:耗强化", "name": "耗强化", "status": "待验证", "params": {},
               "triggers": [{"when": "开战", "target": "自身",
                             "do": [{"effect": "加状态", "name": "测试:已付费",
                                     "cost": {"kind": "强化之力", "value": 100}}]}]}


def rich_src():
    src = trial_src()
    src["dictionary"]["6982"] = dict(src["dictionary"]["6982"], stargodSlotMaxLevel=8,
                                     astrolabeDefine="0|1#357|1#353|1#351|1#355|420",
                                     recBadgeIdStr="615#403|616#404")
    # 6982 带官方「超级英雄」职业成分与非零英雄技：PVP 我方英雄技资格校验（Codex 验收 F04）
    # 要求「上阵的主精灵里有人能授予这个英雄技」，否则合法阵容会被误判。
    src["dictionary"]["6982"].update({"job": "29-21", "heroSkillNo": 306260})
    return src


def build_input(extra, plugins=None, src=None):
    """试用输入里 0:100 是左阵 0 号格主精灵。"""
    src = src or rich_src()
    left = side([{"p": 0, "r": 6982}], {"p0": extra} if extra is not None else {})
    right = side([{"p": 4, "r": 166645}], {"p4": WB})
    inp, _w = lineup.trial_input(src, left, right, "精灵试用", {}, plugins if plugins is not None else {})
    return [u for u in inp["units"] if u["uid"] == "0:100"][0], inp


def plugin_ids(unit):
    return [p.get("id") if isinstance(p, dict) else p for p in unit.get("plugins") or []]


def test_覆盖写入input面板并改变开战生命():
    base_unit, _inp = build_input(None)
    unit, inp = build_input({"panel_override": {"生命": 5000000, "强化之力": 500}})
    assert unit["panel"]["生命"] == 5000000                     # 直接替换计算值
    assert unit["panel"]["强化之力"] == 500
    assert unit["panel_override"] == {"生命": 5000000, "强化之力": 500}
    assert unit["initial"]["max_hp"] >= 5000000                 # 开战状态按覆盖后面板算
    assert unit["initial"]["hp"] == unit["initial"]["max_hp"]
    assert base_unit["panel"]["生命"] < 5000000
    assert base_unit["initial"]["max_hp"] < unit["initial"]["max_hp"]
    assert [u for u in inp["units"] if u["uid"] == "0:100"][0] is unit


def test_覆盖被插件实际消费():
    plugins = dict(load_dir("plugins"))
    plugins[COST_PLUGIN["id"]] = load_plugin(COST_PLUGIN)
    base_unit, _inp = build_input(None, plugins)
    assert base_unit["panel"]["强化之力"] == 100                 # 模板 5 的计算值

    enough, _inp = build_input({"panel_override": {"强化之力": 500},
                                "plugins": [COST_PLUGIN["id"]]}, plugins)
    assert enough["panel"]["强化之力"] == 500
    engine = Engine(_inp, plugins)
    result = engine.run()
    paid = [e for e in result["log"] if e["type"] == "消耗" and e["what"] == "强化之力"]
    assert paid and paid[0]["before"] == 500 and paid[0]["paid"] is True
    assert engine.statuses.has("0:100", "测试:已付费") is True

    poor, poor_inp = build_input({"panel_override": {"强化之力": 50},
                                  "plugins": [COST_PLUGIN["id"]]}, plugins)
    poor_engine = Engine(poor_inp, plugins)
    poor_result = poor_engine.run()
    poor_paid = [e for e in poor_result["log"] if e["type"] == "消耗" and e["what"] == "强化之力"]
    assert poor["panel"]["强化之力"] == 50
    assert poor_paid and poor_paid[0]["before"] == 50 and poor_paid[0]["paid"] is False
    assert poor_engine.statuses.has("0:100", "测试:已付费") is False


def test_白板沿用原白板支持范围():
    src = rich_src()
    right = side([{"p": 4, "r": 166645}], {"p4": WB})
    ok = side([{"p": 0, "r": 6982}], {"p0": {"panel_override": {"强化之力": 30}}})
    assert lineup.trial_input(src, ok, right, "精灵试用", {}, {})[0]["units"]
    board = side([{"p": 0, "r": 166645}],
                 {"p0": {"whiteboard": dict(WB["whiteboard"]), "panel_override": {"超物攻": 500000}}})
    units, _p, _w, _i = lineup.side_build(src, board, 0)
    assert units[0]["panel"]["超物攻"] == 500000
    assert units[0]["panel_source"] == {"超物攻": "手工覆盖"}
    # 白板的「生命」是设定的开战生命基数：覆盖后 max_hp = 覆盖值 + 5544（+ 英雄技定值）
    hp = side([{"p": 0, "r": 166645}],
              {"p0": {"whiteboard": dict(WB["whiteboard"]), "panel_override": {"生命": 5000000}}})
    hp_units, _p, _w, _i = lineup.side_build(src, hp, 0)
    assert hp_units[0]["initial"]["max_hp"] == 5000000 + lineup.WHITEBOARD_HP_BASE
    plain, _p, _w, _i = lineup.side_build(
        src, side([{"p": 0, "r": 166645}], {"p0": {"whiteboard": dict(WB["whiteboard"])}}), 0)
    assert plain[0]["initial"]["max_hp"] == WB["whiteboard"]["生命"] + lineup.WHITEBOARD_HP_BASE
    bad = side([{"p": 0, "r": 166645}],
               {"p0": {"whiteboard": dict(WB["whiteboard"]), "panel_override": {"速度": 100}}})
    errors = lineup.validate_side(src, bad, 0)
    assert any("白板精英的面板覆盖只支持" in e for e in errors)


def test_养成方案与覆盖下预览与运行一致():
    src = rich_src()
    plugins = load_dir("plugins")
    extras = {"schemes": [{"stargod": [{"id": 66, "level": 8}]}, None, None, None, None, None],
              "scheme": 0, "panel_override": {"生命": 4000000}}
    unit, _inp = build_input(extras, plugins)
    scheme_only, _i2 = build_input(dict(extras, panel_override=None), plugins)

    ctx = SimContext(ROOT, os.path.join(ROOT, "cache"), loader=lambda: (src, {}))
    preview = _unit_preview(ctx, {"extras": json.dumps({"p0": extras})}, "6982")
    from aoqi_sim.model import PANEL_KEYS
    from aoqi_sim.sources import template_panel

    assert {k: preview["overridden"][k] for k in PANEL_KEYS} == unit["panel"]     # 有效值一致
    # `panel` 保持旧口径：基础来源（模板 5）的面板，不含方案与覆盖
    assert {k: preview["panel"][k] for k in PANEL_KEYS} == _panel_keys(
        template_panel(src, 6982, 5, wildcard_converted=False)["panel"])
    assert preview["panel"] != scheme_only["panel"]                              # 方案只体现在 overridden
    assert preview["panel_source"] == "手工覆盖"
    assert preview["override_sources"]["生命"] == "手工覆盖"
    assert preview["override_sources"]["速度"] == "模板"
    assert "星神:气贯星河" in preview["plugins"]
    assert "星神:气贯星河" in plugin_ids(unit)
    assert preview["unmodeled"] == []

    # 方案换一套（卸下星神）：预览与运行都要跟着变
    off = dict(extras, schemes=[{"stargod": []}, None, None, None, None, None])
    off_unit, _i3 = build_input(off, plugins)
    off_preview = _unit_preview(ctx, {"extras": json.dumps({"p0": off})}, "6982")
    assert off_preview["panel"]["起始气势"] == 0 and off_unit["panel"]["起始气势"] == 0
    assert {k: off_preview["overridden"][k] for k in PANEL_KEYS} == off_unit["panel"]


def test_方案与覆盖组合不双加():
    src = rich_src()
    plugins = load_dir("plugins")
    extras = {"schemes": [{"stargod": [{"id": 66, "level": 8}]}, None, None, None, None, None],
              "scheme": 0, "panel_override": {"强化之力": 777}}
    unit, _inp = build_input(extras, plugins)
    assert unit["panel"]["强化之力"] == 777                      # 覆盖优先，不在 100 上再加
    assert unit["panel"]["起始气势"] == 80                       # 方案的面板项仍在
    assert plugin_ids(unit).count("星神:气贯星河") == 1


def test_预览的非法方案与非法覆盖报中文错误():
    src = rich_src()
    ctx = SimContext(ROOT, os.path.join(ROOT, "cache"), loader=lambda: (src, {}))
    bad_scheme = {"schemes": [{"stargod": [{"id": 66, "level": 7}]}, None, None, None, None, None],
                  "scheme": 0}
    with pytest.raises(lineup.LineupError) as e:
        _unit_preview(ctx, {"extras": json.dumps({"p0": bad_scheme})}, "6982")
    assert any("没有 7 级" in d for d in e.value.details)
    with pytest.raises(lineup.LineupError) as e2:
        _unit_preview(ctx, {"extras": json.dumps({"p0": {"panel_override": {"生命": -5}}})}, "6982")
    assert any("不能为负数" in d for d in e2.value.details)
