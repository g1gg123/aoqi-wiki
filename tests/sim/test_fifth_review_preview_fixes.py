# -*- coding: utf-8 -*-
"""Codex 第五点验收修复：F03（PVP 预览必须与运行同源）与 HTTP 层的同源/校验回归。

`backend_repros.py` 的 R5 曾经显示「PVP 预览面板 == 模板 5 面板，但来源写成背包」；
这里断言：PVP 预览必须用**真实背包实例**，且 `overridden` 与 `/api/simulate` 的
`input.json` 面板逐字段相同（同一条构建链路）。
"""
import json
import os

import pytest

from aoqi_sim import webserver
from aoqi_sim.webserver import SimContext, _unit_preview

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _pvcsrc():
    """trial_src 的图鉴桩 + 8980 的预览用 ECS 源（带模板 5 配方，进 /api/catalog 的 [灵初] 名）。"""
    from tests.sim.test_trial_mode import RECIPE
    from tests.sim.test_lineup import trial_src

    src = trial_src()
    src["dictionary"]["8980"] = dict(src["dictionary"]["6982"], raceId=8980,
                                     orgName="[灵初]预览用", groupRaceId=0)
    # 另一个本体（用于「实例不属于该本体」的负例）
    src["dictionary"]["8999"] = dict(src["dictionary"]["6982"], raceId=8999,
                                     orgName="[灵初]另一个本体", groupRaceId=0)
    configs = dict(((src.get("ideals") or {}).get("PET_CONFIGS") or {}))
    configs["8980"] = list(RECIPE)                    # 与 6982 同一个模板 5 配方
    src["ideals"] = dict(src.get("ideals") or {}, PET_CONFIGS=configs)
    # 基础种族值也复制一份（试用预览要算模板 5 面板）
    base = dict(src.get("base") or {})
    if 6982 in base:
        base[8980] = base[6982]          # 基础数据用 6982 的（试用预览要算模板 5 面板）
    src["base"] = base
    return src


def _roster():
    """实例 9001/9002 都属于本体 8980，面板明显不同于模板 5（生命 1 / 速度 7）。"""
    from tests.sim.test_inputs import roster_pet

    pet = roster_pet(9001, 8980, power=50)
    pet.update({"hp": 12000000, "speed": 7, "super_phy_atk": 111111, "super_mag_atk": 222222,
                "super_phy_def": 333333, "super_mag_def": 444444, "strengthen_power": 55,
                "resist_power": 66, "raw": {"sgs": "", "badge": "", "astrolabe": "",
                                            "ns": 106982, "us": "206982"}})
    weaker = dict(pet, instance_id=9002, power=10, hp=11000000)
    return {"pets": [pet, weaker]}


@pytest.fixture
def ctx(tmp_path):
    """PVP 预览需要「排位赛」出现在场景列表里，所以给 SimContext 一个最小预设。"""
    src = _pvcsrc()
    preset = {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
              "scene": {"lineup": "6+1", "pvp": True}}
    ctx = SimContext(ROOT, str(tmp_path / "cache"), 8001, loader=lambda: (src, {}))
    ctx._presets = {"排位赛": preset}
    return ctx, src


def test_F03_PVP预览用真实背包实例而不是模板5(ctx):
    sim, src = ctx
    sim.roster_dir = ROOT
    from tests.sim import test_fifth_review_fixes  # noqa: F401  (保持导入顺序稳定)

    import tests.sim.test_fifth_review_webserver as ws
    monkeypatched = ws  # noqa: F841

    # 用 monkeypatch 更直接：把 _roster_file 换成我们的背包
    original = webserver._roster_file
    webserver._roster_file = lambda _sim: _roster()
    try:
        out = _unit_preview(sim, {"scene": "排位赛"}, "8980")
    finally:
        webserver._roster_file = original
    assert out["panel_source"] == "背包"
    assert out["overridden"]["生命"] == 12000000           # 背包实例的真实面板
    assert out["overridden"]["速度"] == 7
    assert out["overridden"]["强化之力"] == 55
    assert out["instance_id"] == 9001                      # 默认取战斗力最高的实例
    # 不能退回过渡实现：PVP 预览必须走统一链路（否则会多一条「尚未返回 info」的假警告）
    assert not any("尚未返回该单位的 info" in w for w in out["warnings"]), out["warnings"]
    assert out["level"] is not None or "level" in out["unknown_reasons"]


def test_F03_PVP预览指定实例并校验归属(ctx):
    sim, src = ctx
    original = webserver._roster_file
    webserver._roster_file = lambda _sim: _roster()
    try:
        out = _unit_preview(sim, {"scene": "排位赛", "instance_id": "9002"}, "8980")
        assert out["instance_id"] == 9002
        assert out["overridden"]["生命"] == 11000000
        with pytest.raises(webserver.WebDataError):
            _unit_preview(sim, {"scene": "排位赛", "instance_id": "9001"}, "8999")   # 本体不符
        with pytest.raises(webserver.WebDataError):
            _unit_preview(sim, {"scene": "排位赛", "instance_id": "12345"}, "8980")  # 实例不存在
    finally:
        webserver._roster_file = original


def test_F03_试用预览仍是模板5并如实标注(ctx):
    sim, _src = ctx
    original = webserver._roster_file
    webserver._roster_file = lambda _sim: _roster()
    try:
        out = _unit_preview(sim, {}, "8980")
    finally:
        webserver._roster_file = original
    assert out["panel_source"] == "模板5"
    assert out["overridden"]["速度"] != 7                  # 模板 5 的速度，不是背包实例的
    assert "power" in out["unknown_reasons"]               # 没有真实战斗力记录


def test_F03_PVP预览用真实单位信息不走过渡实现(ctx):
    """PVP 分支必须把「uid → 明细」挂对，否则会退回 `_preview_fallback` 并给出假警告。"""
    sim, _src = ctx
    original = webserver._roster_file
    webserver._roster_file = lambda _sim: _roster()
    try:
        out = _unit_preview(sim, {"scene": "排位赛", "instance_id": "9001"}, "8980")
    finally:
        webserver._roster_file = original
    assert not any("尚未返回该单位的 info" in w for w in out["warnings"]), out["warnings"]
    assert out["overridden"]["强化之力"] == 55
    assert out["override_sources"]["强化之力"] == "背包"


def test_F03_预览与运行面板逐字段一致(ctx):
    """同一背包实例下，预览的 `overridden` 必须等于运行 input 的面板（F03 的核心断言）。"""
    from aoqi_sim.opponents import opponents_from_pcap  # noqa: F401  (保持与运行链路的依赖一致)
    from aoqi_sim import lineup as lineup_mod
    from tests.sim.test_fifth_review_pvp import opponent_stub, plugins, presets

    sim, src = ctx
    original = webserver._roster_file
    webserver._roster_file = lambda _sim: _roster()
    try:
        out = _unit_preview(sim, {"scene": "排位赛", "instance_id": "9001"}, "8980")
    finally:
        webserver._roster_file = original
    # 运行时用同一份背包与源码构建（对手消息用合成桩，只关心我方单位）
    from aoqi_client.formation_code import encode

    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": 8980}]})
    inp, _w, _f = lineup_mod.pvp_input(src, code, {"pets": _roster()["pets"]}, opponent_stub(),
                                       "排位赛", presets(), plugins(), left_spec={}, instance_choice={8980: 9001})
    run_unit = [u for u in inp["units"] if u["uid"] == "0:9001"][0]
    for key in ("生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防", "强化之力", "抵抗之力"):
        assert out["overridden"][key] == run_unit["panel"][key], key


def test_F03_背包不可用时PVP预览明确报原因(ctx):
    sim, _src = ctx
    original = webserver._roster_file
    webserver._roster_file = lambda _sim: (_ for _ in ()).throw(
        webserver.NotFound("找不到背包导出，请先运行 roster_main.py 导出背包"))
    try:
        with pytest.raises(webserver.NotFound) as e:
            _unit_preview(sim, {"scene": "排位赛"}, "8980")
        assert "背包" in str(e.value)
    finally:
        webserver._roster_file = original
