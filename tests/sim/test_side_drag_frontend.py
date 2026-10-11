# -*- coding: utf-8 -*-
"""布阵共存、拖拽上下阵与身份校验回归（2026-10-11 规格《布阵共存、拖拽上下阵与七人上限修复》）。

前面几项用 Node **真实执行**前端模块（`web/js/sim/side-drag.selftest.mjs`：side.js 的纯函数、
grid.js 的 renderGrid / renderDropZone / startPointerDrag，用最小 DOM stub 驱动真实拖拽事件）；
后面几项核对后端同一套身份口径（`aoqi_sim/lineup.py`、`aoqi_client/formation_code.py`）。

用户最终口径：我方最多七个独立占格单位，PVE 敌方允许八至九个；场景更严格限制保留。
"""
import io
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _node():
    return shutil.which("node")


def _read(*parts):
    with io.open(os.path.join(ROOT, *parts), encoding="utf-8") as stream:
        return stream.read()


@pytest.mark.skipif(_node() is None,
                    reason="环境里没有 node（保留命令：node web/js/sim/side-drag.selftest.mjs）")
def test_R1_R2_布阵共存与拖拽前端行为自检全部通过():
    proc = subprocess.run([_node(), os.path.join("web", "js", "sim", "side-drag.selftest.mjs")],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "布阵/拖拽前端自检失败：\n" + out
    import re

    hit = re.search(r"^通过 (\d+)/(\d+)$", out, re.M)
    assert hit, "自检没有输出汇总行：\n" + out
    assert hit.group(1) == hit.group(2), "有失败项：\n" + out
    assert int(hit.group(2)) >= 18, "自检用例数变少了：\n" + out


def test_编辑器的拖拽回调与下阵区是同一入口():
    """落点只有一条链路：格与下阵区都走 handleDrop(target, payload)，不存在按格号下阵的旁路。"""
    source = _read("web", "js", "sim", "editor.js")
    assert "renderDropZone({" in source and "onDropTarget: (target, payload) => handleDrop(target, payload)" in source
    assert "onDropTo" not in source, "编辑器里还有旧的按格号落点入口"
    grid = _read("web", "js", "sim", "grid.js")
    assert "onDropTo" not in grid, "grid.js 里还有旧的按格号落点入口"
    assert "DROP_ZONE" in grid and "onDropTarget" in grid


def test_我方七人限制不能通过导入或API绕过():
    from aoqi_sim import lineup

    src = _src()
    eight = _side([{"p": i, "r": 6982 + i} for i in range(8)])
    for race in range(6983, 6990):
        src["dictionary"][str(race)] = dict(src["dictionary"]["6982"], groupRaceId=0)
    assert any("最多上阵 7 人" in e for e in lineup.validate_side(src, eight, 0))
    assert not any("最多上阵" in e for e in lineup.validate_side(src, _side(eight["formation"]["ps"][:7]), 0))


def test_占格人数包括独立关联但不含同格神使():
    from aoqi_sim import lineup
    from aoqi_client.formation_code import encode
    from tests.sim.test_inputs import ROSTER, formation_src

    formation = {"ps": [{"p": p, "r": 10000 + p} for p in range(7)]}
    formation["ps"][0].update(ar=2, a={"p": 0, "r": 11000})
    assert lineup._occupancy_errors(formation, 0) == []
    formation["ps"][0].update(ar=1, a={"p": 8, "r": 11000})
    assert any("最多上阵 7 人" in e for e in lineup._occupancy_errors(formation, 0))
    assert lineup._occupancy_errors(formation, 1) == []
    assert any("最多上阵 7 人" in e for e in lineup._occupancy_errors(formation, 1, "6+1"))
    errors = lineup._validate_decoded_formation(formation_src(), encode(formation), ROSTER)
    assert any("最多上阵 7 人" in e for e in errors), errors


def test_PVP_导入八人敌方被拒绝():
    from aoqi_sim import lineup
    from tests.sim.test_inputs import CODE, ROSTER, formation_src
    from tests.sim.test_lineup import opponent, raw, opp_src

    src = formation_src()
    src.update({k: v for k, v in opp_src().items() if k not in ("dictionary", "skills")})
    records = []
    for p in range(8):
        race = 15000 + p
        src["dictionary"][str(race)] = {"groupRaceId": 0, "attributes": "22", "job": "21"}
        src["base"][race] = src["base"][6982]
        records.append(raw(100 + p, race=race))
    opp = opponent("#".join([str(100 + p) for p in range(8)] + ["0"]), records)
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                           "scene": {"lineup": "6+1", "pvp": True}}}
    with pytest.raises(lineup.LineupError) as exc:
        lineup.pvp_input(src, CODE, ROSTER, opp, "排位赛", presets, {})
    assert any("右阵：最多上阵 7 人" in e for e in exc.value.details), exc.value.details


# ---------------------------------------------------------------- 后端同一套身份口径

def _src():
    """合成 src：6982 是本体，7095 是它的皮肤；官方携带表 7577（主人）→ 6982（神使）。"""
    import copy

    from aoqi_sim.carry import build_carry
    from tests.sim.test_lineup import trial_src

    src = trial_src()
    src["dictionary"]["7095"] = {"raceId": 7095, "groupRaceId": 6982, "orgName": "[皮肤]甲皮肤",
                                 "job": "21", "attributes": "22", "norSkillNo": 0, "ultSkillNo": 0,
                                 "legendSkillNo": None}
    src["dictionary"]["7577"] = dict(src["dictionary"]["7577"], job="29-21", heroSkillNo=0)
    src["carry"] = build_carry([{"type": "4", "c": "7577", "ced": "6982", "sdes": "携同测试神使出战"}],
                               src["dictionary"])
    src["base"][7577] = copy.deepcopy(src["base"][6982])
    return src


def _side(ps, extras=None, **more):
    from tests.sim.test_lineup import side

    return side(ps, extras, **more)


def test_后端允许神使与独立本体共存并保留组内去重():
    from aoqi_sim import lineup

    src = _src()
    # 独立本体甲（0 号格）+ 主人乙（1 号格）携带甲作神使 → 合法
    ok = _side([{"p": 0, "r": 6982}, {"p": 1, "r": 7577, "ar": 2, "a": {"p": 1, "r": 6982}}])
    assert lineup.validate_side(src, ok, 0) == []
    # 神使组内重复（同一只神使挂两位主人）→ 拒绝
    two = _side([{"p": 0, "r": 7577, "ar": 2, "a": {"p": 0, "r": 6982}},
                 {"p": 1, "r": 7095, "ar": 2, "a": {"p": 1, "r": 6982}}])
    text = "；".join(lineup.validate_side(src, two, 0))
    assert "重复上阵" in text and "本体 6982" in text, text
    # 独立组内重复（皮肤算同一本体）→ 拒绝
    dup = _side([{"p": 0, "r": 6982}, {"p": 3, "r": 7095}])
    assert any("重复上阵" in e for e in lineup.validate_side(src, dup, 0))
    # 独立主精灵 + 独立契约/召唤同本体 → 仍拒绝（同属独立占格单位）
    contract = _side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7095}}])
    assert any("重复上阵" in e for e in lineup.validate_side(src, contract, 0, "6+1", None))


def test_后端构建共存阵容时两个身份各有自己的单位():
    """side_build 真的产出两个单位（主精灵 + 同格神使），uid 与 relation 区分身份。"""
    from aoqi_sim import lineup

    src = _src()
    s = _side([{"p": 0, "r": 6982}, {"p": 4, "r": 7577, "ar": 2, "a": {"p": 4, "r": 6982}}],
              {"p0": {"panel_override": {"强化之力": 11}}})
    units, _progressions, _warnings, info = lineup.side_build(src, s, 0, plugins=None)
    by_uid = {u["uid"]: u for u in units}
    assert sorted(by_uid) == ["0:100", "0:104", "0:204"], sorted(by_uid)
    assert by_uid["0:204"]["relation"]["kind"] == "神使"
    assert by_uid["0:204"]["relation"]["owner"] == "0:104"
    assert by_uid["0:100"]["relation"] is None
    assert by_uid["0:100"]["panel"]["强化之力"] == 11
    assert by_uid["0:204"]["panel"]["强化之力"] != 11, "神使读到了独立单位的养成"


def test_一侧可以上阵超过七人():
    """PVE 敌方常见 8–9 只：validate_side 不能因为人数拒绝，仍按场景限制分别校验。"""
    from aoqi_sim import lineup

    src = _src()
    nine = _side([{"p": i, "r": 6982 + i} for i in range(9)])
    for race in range(6983, 6991):
        src["dictionary"][str(race)] = dict(src["dictionary"]["6982"], raceId=race, orgName="精灵%d" % race,
                                            groupRaceId=0)
        src["ideals"]["PET_CONFIGS"][str(race)] = src["ideals"]["PET_CONFIGS"]["6982"]
    errors = lineup.validate_side(src, nine, 1)                  # 精灵试用：无场景人数限制
    assert errors == [], errors
    # 场景自带的 6+1 / 5+1 仍然生效（本轮不改）
    six = _side([{"p": i, "r": 6982 + i} for i in range(7)])
    text = "；".join(lineup.validate_side(src, six, 0, "6+1"))
    assert "主精灵最多 6 只" in text, text
    five = _side([{"p": i, "r": 6982 + i} for i in range(6)])
    text5 = "；".join(lineup.validate_side(src, five, 0, "5+1"))
    assert "主精灵最多 5 只" in text5, text5


def test_契约召唤超限的报错不再自己抛异常():
    """`契约/召唤精灵最多` 那一条的格式化串参数数量曾与占位符不一致（超限时抛 TypeError）。"""
    from aoqi_sim import lineup
    from tests.sim.test_lineup import trial_src

    src = trial_src()
    for race in (7577, 7578, 7579):
        src["dictionary"][str(race)] = dict(src["dictionary"]["7577"], raceId=race, orgName="契约%d" % race)
        src["ideals"]["PET_CONFIGS"][str(race)] = src["ideals"]["PET_CONFIGS"]["7577"]
    s = _side([{"p": 0, "r": 6982, "a": {"p": 6, "r": 7577}},
               {"p": 1, "r": 6982, "a": {"p": 5, "r": 7578}},
               {"p": 2, "r": 6982, "a": {"p": 7, "r": 7579}}])
    errors = lineup.validate_side(src, s, 0, "1+1", {(6982, 7577), (6982, 7578), (6982, 7579)})
    hit = [e for e in errors if "契约/召唤精灵最多" in e]
    assert hit and "最多 1 只（现有 3 只）" in hit[0], errors


def test_PVP_同一本方最多一个身份占用实例():
    """本体 X 既作独立单位、又被另一格当携带单位时，不能解析成同一个背包实例。"""
    import base64

    from aoqi_sim import lineup
    from aoqi_sim.carry import build_carry
    from tests.sim.test_inputs import CODE, DICTIONARY, ROSTER, formation_src

    src = formation_src()
    # 官方携带表补一行 7580 → 7505（合成的表本来只有 7580 → 7573）。
    # 0 号格独立上阵 7505（背包有 1、2 两只）；1 号格是 7580，把 7505 当神使带上。
    # 两个身份都是 7505：独立那格先认领战斗力更高的 2 号实例，神使那格不能再拿同一只。
    rows = [{"type": "4", "c": "7580", "ced": "7573", "sdes": "携同测试神使出战"},
            {"type": "4", "c": "7580", "ced": "7505", "sdes": "携同 7505"}]
    src["carry"] = build_carry(rows, DICTIONARY)
    code = "AQ" + base64.b64encode(
        b"{ps[{p0r7505}{ar2p1r7580a{p1r7505}}]}").decode("ascii") + "LEGEND"
    errors = lineup._validate_decoded_formation(src, code, ROSTER)
    assert errors == [], errors
    roles = lineup.unit_roles(src, code, ROSTER)
    assert roles["p0"]["instance_id"] == 2
    assert roles["a1"]["instance_id"] == 1
    from aoqi_sim.inputs import from_formation
    built, _ = from_formation(src, code, ROSTER, {"units": []})
    units = {u["uid"]: u for u in built["units"]}
    assert set(units) == {"0:1", "0:2", "0:3"}
    assert units["0:1"]["relation"] == {"kind": "神使", "owner": "0:3"}
    assert units["0:2"].get("relation") is None
    only_one = dict(ROSTER, pets=[p for p in ROSTER["pets"] if p["instance_id"] != 1])
    errors = lineup._validate_decoded_formation(src, code, only_one)
    assert any("同一个背包实例" in e and "实例只能解析出一个身份" in e for e in errors), errors

    # 代码里有 5 只独立单位（0、1 号主精灵与 4/5/8 号关联），身份与实例都各自成立 → 不再报重复
    ok = lineup._validate_decoded_formation(src, CODE, ROSTER)
    assert not any("重复上阵" in e for e in ok), ok
    assert not any("实例只能解析出一个身份" in e for e in ok), ok


def test_PVP_独立契约只分配一只并保留目标格():
    from aoqi_client.formation_code import encode
    from aoqi_sim import lineup
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import ROSTER, formation_src

    src = formation_src()
    src["summon_coeffs"] = {"summoners": {7580: {7505: {}}}}
    code = encode({"ps": [{"p": 0, "r": 7580, "a": {"p": 8, "r": 7505}}]})
    assert lineup._validate_decoded_formation(src, code, ROSTER) == []
    roles = lineup.unit_roles(src, code, ROSTER)
    assert roles["a8"]["instance_id"] == roles["p8"]["instance_id"] == 2
    built, _ = from_formation(src, code, ROSTER, {"units": []})
    units = {u["uid"]: u for u in built["units"]}
    assert set(units) == {"0:2", "0:3"}
    assert units["0:2"]["slot"] == 8
    assert units["0:2"]["relation"] == {"kind": "契约", "owner": "0:3"}


def test_PVP_主人携带自身本体也需要两个实例():
    from aoqi_client.formation_code import encode
    from aoqi_sim import lineup
    from aoqi_sim.carry import build_carry
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import DICTIONARY, ROSTER, formation_src

    src = formation_src()
    src["carry"] = build_carry([{"type": "4", "c": "7505", "ced": "7505", "sdes": "self"}], DICTIONARY)
    code = encode({"ps": [{"p": 0, "r": 7505, "ar": 2, "a": {"p": 0, "r": 7505}}]})
    assert lineup._validate_decoded_formation(src, code, ROSTER) == []
    built, _ = from_formation(src, code, ROSTER, {"units": []})
    units = {u["uid"]: u for u in built["units"]}
    assert set(units) == {"0:1", "0:2"}
    assert units["0:1"]["relation"] == {"kind": "神使", "owner": "0:2"}
    only_one = dict(ROSTER, pets=[p for p in ROSTER["pets"] if p["instance_id"] != 1])
    assert any("同一个背包实例" in e for e in lineup._validate_decoded_formation(src, code, only_one))


@pytest.mark.parametrize("type_id", ["8", "16"])
def test_非真实神使不能跨身份绕过同本体去重(type_id):
    from aoqi_client.formation_code import encode
    from aoqi_sim import lineup
    from aoqi_sim.carry import build_carry
    from tests.sim.test_inputs import DICTIONARY, ROSTER, formation_src

    src = formation_src()
    src["carry"] = build_carry([{"type": type_id, "c": "7580", "ced": "7505",
                                "sdes": "生命值与生命上限提升10%"}], DICTIONARY)
    formation = {"ps": [{"p": 0, "r": 7505},
                         {"p": 1, "r": 7580, "ar": 2, "a": {"p": 1, "r": 7505}}]}
    assert any("重复上阵" in e for e in lineup.validate_side(src, _side(formation["ps"]), 0))
    assert any("重复上阵" in e for e in lineup._validate_decoded_formation(src, encode(formation), ROSTER))


def test_PVP_两个主人不能共享仅有一个实例的神使():
    from aoqi_client.formation_code import encode
    from aoqi_sim import lineup
    from aoqi_sim.carry import build_carry
    from tests.sim.test_inputs import DICTIONARY, ROSTER, formation_src

    src = formation_src()
    src["carry"] = build_carry([{"type": "4", "c": "7505#7580", "ced": "7573", "sdes": "shared"}], DICTIONARY)
    code = encode({"ps": [{"p": 0, "r": 7505, "ar": 2, "a": {"p": 0, "r": 7573}},
                           {"p": 1, "r": 7580, "ar": 2, "a": {"p": 1, "r": 7573}}]})
    errors = lineup._validate_decoded_formation(src, code, ROSTER)
    assert any("多个主人携带了同一个背包实例" in e for e in errors), errors


def test_formation_code_独立占格实例按自己的格号记():
    """独立契约/召唤精灵占自己的格；神使与主人同格——两者的实例占用必须分开算。"""
    from aoqi_client.formation_code import decode, independent_instance_ids

    info = {str(r): {"base": r, "name": "精灵%d" % r} for r in (7505, 7580, 7573, 9002, 9003, 6248)}
    decoded = decode("AQ" + __import__("base64").b64encode(
        b"{ps[{p0r7505}{ar2p1r7580a{p1r7573}}{ar1p5r9002a{p8r9003}}]}").decode("ascii") + "LEGEND")
    claimed = independent_instance_ids(decoded, info)
    assert claimed[7505] == {0}
    assert claimed[7580] == {1} and claimed[7573] == {1}      # 同格神使：两行同格，不构成「两只」
    assert claimed[9002] == {5} and claimed[9003] == {8}     # 独立召唤：主人与召唤精灵各占一格
