# -*- coding: utf-8 -*-
"""r28-l1-final 16 场真机实验实证回归锁（强化 Q3 + 格挡/免疫 Q2 + 4819 sacred="" 兼容）。

另含 r29-l1-passive-q3 三场真机（2026-11-16）锁：满气势按目标自身 `max_vigour`（100/150）
判定、以及主人两条大回合气势规则（R1 默认 50 + 起始 80 = 130；R2+ 无默认 50）。
"""
import copy
import json
from pathlib import Path

import pytest

import aoqi_sim.clauses as clauses
from aoqi_client.progconfig import ProgConfig
from aoqi_sim import lineup
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import from_report
from aoqi_sim.plugins import load_plugin
from aoqi_sim.sources import dictionary_max_vigour, template_panel
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_trial_mode import battle, fighter, src_stub

ROOT = Path(__file__).resolve().parents[2]


def _start_engine(units, plugin_list=(), **scene):
    library = {p["id"]: p for p in plugin_list}
    engine = Engine(make_input(units, **scene), library)
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_r28_strengthen_q3_926705_declaration_order():
    """L1-强化之力与抵抗之力 Q3（l1-strengthen-q3-6705-1/2/3）：926705 按声明序先扣[固伤降低·1000]再扣[暴伤提升·40%]。"""
    text = (
        "首次通灵时，令己阵各横排首位精灵永久获得[固伤降低·1000]（需消耗目标100点[强化之力]，否则失效），"
        "令己阵各横排末位精灵永久获得[暴伤提升·40%]（需消耗目标100点[强化之力]，否则失效）"
    )
    plugin = load_plugin(clauses.translate(text, 6705, "legend", 926705))
    u6639 = make_unit(0, 1, 0, hp=3539515, race_id=6639)
    u6639["panel"]["强化之力"] = 100
    u6705 = make_unit(0, 2, 1, hp=4277271, race_id=6705, plugins=[plugin["id"]])
    u6989 = make_unit(0, 3, 2, hp=3769928, race_id=6989)
    u6989["panel"]["强化之力"] = 320
    enemy = make_unit(1, 4, 0, hp=10 ** 8, race_id=166645)

    engine = _start_engine([u6639, u6705, u6989, enemy], plugin_list=[plugin])
    engine.unit_counters[("0:2", "通灵次数")] = 1
    engine.fire("通灵", actor=engine.units["0:2"])

    # 6639 强化=100：只够第 1 笔[固伤降低·1000]，第 2 笔[暴伤提升·40%]因余 0 失效
    assert engine.statuses.has("0:1", "固伤降低")
    assert not engine.statuses.has("0:1", "暴伤提升")
    assert engine.powers[("0:1", "强化之力")] == 0

    # 6989 强化=320：正对照两项全得，扣 200 后余 120
    assert engine.statuses.has("0:3", "固伤降低")
    assert engine.statuses.has("0:3", "暴伤提升")
    assert engine.powers[("0:3", "强化之力")] == 120


def test_r28_immune_power_per_segment_consecutive_immunities():
    """L1-格挡之力与免疫之力 Q2（l1-immune-q2-7011-perseg-1/2/3）：split_total 按 per_segment 扣免疫与格挡之力。"""
    u7011 = make_unit(0, 1, 0, hp=3746504, race_id=7011)
    u7011["panel"]["格挡率"] = 1.86
    u7011["panel"]["闪避率"] = 0.0
    u6705 = make_unit(0, 2, 3, hp=4277271, race_id=6705)
    u6995 = make_unit(0, 3, 6, hp=4023793, race_id=6995)

    a7618 = make_unit(1, 4, 0, hp=3706431, race_id=7618)
    a6802 = make_unit(1, 5, 1, hp=3698279, race_id=6802)
    a6847 = make_unit(1, 6, 2, hp=3876876, race_id=6847)
    for atk in (a7618, a6802, a6847):
        atk["panel"]["命中率"] = 5.0
        atk["panel"]["破击率"] = 0.0

    # 分支 1（对应 perseg-1：R2 6995 存活，6802 命中 2 目标分摊 300%）
    eng1 = _start_engine([u7011, u6705, u6995, a7618, a6802, a6847])
    eng1.add_counter("0:1", "格挡之力", 800, source="927011")
    eng1.add_status("0:1", Status("免疫之力", "927011", tags=("正面",)), "927011")
    assert eng1.counter("0:1", "格挡之力") == 1916

    # R1 三次合计倍率多目标受击：450%(900) + 200%(400) + 266.67%(533) = 1833 <= 1916，3/3 免疫
    eng1.strike("1:4", "0:1", 9.0 / 2, "207618")
    eng1.strike("1:5", "0:1", 6.0 / 3, "206802")
    eng1.strike("1:6", "0:1", 8.0 / 3, "206847")
    r1_dmgs = [e for e in eng1.log if e.get("type") == "伤害" and e.get("target") == "0:1"]
    assert [bool(d.get("immune")) for d in r1_dmgs] == [True, True, True]
    assert eng1.counter("0:1", "格挡之力") == 83

    # 模拟 207011 出手回充 +400 -> 483；R2 6802 命中 2 目标(300%)：483 < 600 不免疫但 >= 300 触发格挡
    eng1.add_counter("0:1", "格挡之力", 400, source="207011")
    eng1.strike("1:5", "0:1", 6.0 / 2, "206802-r2-2t")
    r2_1 = [e for e in eng1.log if e.get("type") == "伤害" and e.get("target") == "0:1"][-1]
    assert not r2_1.get("immune") and r2_1.get("block")
    assert eng1.counter("0:1", "格挡之力") == 183

    # 分支 2（对应 perseg-2/3：R2 仅 7011 存活，6802 命中 1 目标 600%）：483 < 600 既不免疫也不格挡
    eng2 = _start_engine([u7011, u6705, u6995, a7618, a6802, a6847])
    eng2.add_counter("0:1", "格挡之力", 800, source="927011")
    eng2.add_status("0:1", Status("免疫之力", "927011", tags=("正面",)), "927011")
    eng2.strike("1:4", "0:1", 9.0 / 2, "207618")
    eng2.strike("1:5", "0:1", 6.0 / 3, "206802")
    eng2.strike("1:6", "0:1", 8.0 / 3, "206847")
    eng2.add_counter("0:1", "格挡之力", 400, source="207011")
    eng2.strike("1:5", "0:1", 6.0 / 1, "206802-r2-1t")
    r2_2 = [e for e in eng2.log if e.get("type") == "伤害" and e.get("target") == "0:1"][-1]
    assert not r2_2.get("immune") and not r2_2.get("block")
    assert eng2.counter("0:1", "格挡之力") == 483


def test_r28_block_power_per_segment_7397_pool_threshold():
    """L1-格挡之力与免疫之力 Q2（l1-block-q2-7397-perseg-1/2/3）：948 池按 per_segment 300/段扣点区分 148 vs 48。"""
    def run_case(first_hit):
        u7397 = make_unit(0, 1, 0, hp=5055526, race_id=7397)
        u7397["panel"]["格挡率"] = 1.58
        u7397["panel"]["闪避率"] = 0.0
        wb = make_unit(1, 2, 0, hp=10 ** 8, race_id=166645)
        u6581 = make_unit(1, 3, 1, hp=4273255, race_id=6581)
        wb["panel"]["命中率"] = 5.0
        wb["panel"]["破击率"] = 0.0
        u6581["panel"]["命中率"] = 5.0
        u6581["panel"]["破击率"] = 0.38
        eng = _start_engine([u7397, wb, u6581])
        assert eng.counter("0:1", "格挡之力") == 948
        if first_hit:
            eng.strike("1:2", "0:1", 1.0, "216645-r1")
        # 206581 合计 600% 分摊 2 目标 = 300%/段，连同[气运纵横]每段前吸 100 点（两段共耗 800）
        for seg in (1, 2):
            eng.add_counter("0:1", "格挡之力", -100, source="气运纵横")
            eng.strike("1:3", "0:1", 6.0 / 2, f"206581-seg{seg}")
        eng.strike("1:2", "0:1", 1.0, "216645-r2")
        dmgs = [e for e in eng.log if e.get("type") == "伤害" and e.get("target") == "0:1"]
        return dmgs, eng.counter("0:1", "格挡之力")

    # 对应 perseg-1/3（R1 216645 未中）：948 - 800 = 148 >= 100 -> R2 格挡（余 48）
    dmgs_miss, rem_miss = run_case(first_hit=False)
    assert [bool(d.get("block")) for d in dmgs_miss] == [True, True, True]
    assert rem_miss == 48

    # 对应 perseg-2（R1 216645 格挡耗 100）：948 - 100 - 800 = 48 < 100 -> R2 无法格挡
    dmgs_hit, rem_hit = run_case(first_hit=True)
    assert [bool(d.get("block")) for d in dmgs_hit] == [True, True, True, False]
    assert rem_hit == 48


def test_r28_maxpower_150_non_lingchu_hit_vigour_no_clamp():
    """L1-灵初被动 Q3 对照（l1-passive-q3-wb-ctrl-1/2）：非灵初攻击 maxPower=150 非灵初在 100/150 态均 +50、无截断。"""
    wb = make_unit(0, 1, 0, hp=10 ** 8, race_id=166645)
    u4819 = make_unit(1, 2, 0, hp=260174, race_id=4819, start_vigour=50)
    wb["panel"]["命中率"] = 5.0
    u4819["panel"]["闪避率"] = 0.0
    engine = _start_engine([wb, u4819])
    assert engine.units["1:2"].vigour == 100

    engine._vigour_paid.clear()
    engine.strike("0:1", "1:2", 1.0, "216645-at-100")
    assert engine.units["1:2"].vigour == 150
    engine._vigour_paid.clear()
    engine.strike("0:1", "1:2", 1.0, "216645-at-150")
    assert engine.units["1:2"].vigour == 200


def test_r28_template_panel_empty_sacred_compat():
    """aoqi_sim/sources.py 兼容星迹世代 sacred='' 模板配方（不抛出 PanelError）。"""
    cfg = ProgConfig(badge={}, astrolabe={}, stargod={}, shenjue={})
    src = {
        "dictionary": {"4819": {"groupRaceId": 0}},
        "ideals": {"PET_CONFIGS": {"4819": ["120", "1#1#1#1#1#1", "", "", "", "", "", "", "", "", "", "", "", "", ""]}},
        "gift_names": ["生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防"],
        "base": {
            4819: {
                "growth": 1.0,
                "stats": {
                    "生命种族": 100, "速度种族": 100,
                    "超物攻种族": 100, "超魔攻种族": 100,
                    "超物防种族": 100, "超魔防种族": 100,
                },
            }
        },
        "cfg": cfg,
        "star_plans": {},
        "stage_plans": {},
        "equip_names": ("超物攻", "超魔攻", "超物防", "超魔防", "生命", "速度"),
    }
    info = template_panel(src, 4819, 3, wildcard_converted=False)
    assert info["panel"] is not None
    assert info["warnings"] == []
    assert info["codes"]["sacred"] == ""


def _qiguan_plugin():
    """真实星神插件（气贯星河）：`restore_vigour_bonus=20` 并入灵初被动回满目标。"""
    path = ROOT / "plugins" / "stargods" / "气贯星河.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _r29_duel(target_kwargs):
    """6802（灵初被动）对 maxPower 目标：R1 开战气势 = 50 + 起始气势 80 = 130。"""
    attacker = make_unit(0, 1, 0, hp=10 ** 8, race_id=6802)
    kwargs = {"start_vigour": 80}
    kwargs.update(target_kwargs)
    target = make_unit(1, 2, 0, hp=10 ** 8, race_id=4450, **kwargs)
    engine = _start_engine([attacker, target])
    engine.add_status("0:1", Status("灵初被动", "测试"), "测试")
    return engine


def test_r29_lingchu_q3_6802_hits_150_tier_target_at_130_and_150():
    """L1-灵初被动 Q3（r29 l1-passive-q3-6802-4450-1 / 6802-5025-1/2）。

    真机实证：灵初 6802 打 `maxPower=150` 的非灵初目标，气势 `130 ∈ [100, 150)` 时仍
    `att_vgs='50' → 180`（4450 R1 act 11、5025 R1 act 12），气势 `150 == maxPower` 时
    `att_vgs='0' → 150`（4450 R3 act 42）；`maxPower=150` 的单位 `130` 选普攻、`150` 才选超杀。
    对照 `max_vigour=100` / 默认目标在 `100`、`130` 均回 `0`（满气势按目标自身 100）。
    """
    # 130（max_vigour=150）：+50 → 180，且 130 仍是普攻
    engine = _r29_duel({"max_vigour": 150})
    target = engine.units["1:2"]
    assert target.vigour == 130
    assert engine.choose_kind(target) == "normal"
    engine.strike("0:1", "1:2", 1.0, "206802-r1-act11")
    assert target.vigour == 180
    assert [(e["source"], e["before"], e["after"]) for e in engine.log
            if e.get("type") == "气势" and e.get("unit") == "1:2"] == [("受击", 130, 180)]

    # 150（max_vigour=150）：+0 → 150，且 150 才是超杀
    engine = _r29_duel({"max_vigour": 150, "start_vigour": 100})
    target = engine.units["1:2"]
    assert target.vigour == 150
    assert engine.choose_kind(target) == "ultimate"
    engine.strike("0:1", "1:2", 1.0, "206802-r3-act42")
    assert target.vigour == 150
    assert not [e for e in engine.log if e.get("type") == "气势" and e.get("unit") == "1:2"]

    # 对照 1：显式 max_vigour=100，气势 100 已满 → 0
    engine = _r29_duel({"max_vigour": 100, "start_vigour": 50})
    target = engine.units["1:2"]
    assert target.vigour == 100
    assert engine.choose_kind(target) == "ultimate"
    engine.strike("0:1", "1:2", 1.0, "206802-ctrl-100")
    assert target.vigour == 100

    # 对照 2：默认（无 max_vigour）回退 ult_threshold=100，气势 130 已满 → 0，130 已是超杀
    engine = _r29_duel({})
    target = engine.units["1:2"]
    assert target.vigour == 130
    assert engine.choose_kind(target) == "ultimate"
    engine.strike("0:1", "1:2", 1.0, "206802-ctrl-130")
    assert target.vigour == 130
    assert not [e for e in engine.log if e.get("type") == "气势" and e.get("unit") == "1:2"]


def test_r29_round_start_base_50_and_round2_non_lingchu_vs_lingchu():
    """主人两条大回合气势规则（r29 实证）。

    规则 1：第 1 大回合所有精灵默认气势 50，叠加起始气势 80（8 级气吞山河）= 130。
    规则 2：从第 2 大回合起不再获得默认 50；非灵初不自动回满（0 保持 0、未耗尽余气势
    50/150 保留）；灵初从 `begin_round(2)` 恢复到 100（含气贯星河 +20 为 120）。
    """
    units = [
        make_unit(0, 1, 0, race_id=6802, start_vigour=80),                    # 灵初，无气贯星河
        make_unit(0, 2, 1, race_id=5025, start_vigour=80,                     # 灵初 + 气贯星河
                  plugins=["星神:气贯星河"]),
        make_unit(0, 3, 2, race_id=4450, max_vigour=150),                     # 非灵初，R1 50
        make_unit(0, 4, 3, race_id=4819, max_vigour=150),                     # 非灵初，余气势 150
        make_unit(0, 5, 4, race_id=166645),                                   # 非灵初，余气势 50
        make_unit(1, 6, 0, hp=10 ** 8, race_id=166645),
    ]
    engine = _start_engine(units, plugin_list=[_qiguan_plugin()])
    assert engine.units["0:1"].vigour == 130
    assert engine.units["0:2"].vigour == 130
    assert engine.units["0:3"].vigour == 50
    assert engine.units["0:4"].vigour == 50
    assert engine.units["0:5"].vigour == 50

    for uid in ("0:1", "0:2"):
        engine.add_status(uid, Status("灵初被动", "测试"), "测试")
    engine.units["0:1"].vigour = 0
    engine.units["0:2"].vigour = 0
    engine.units["0:3"].vigour = 0
    engine.units["0:4"].vigour = 150
    engine.units["0:5"].vigour = 50

    engine.begin_round(2)
    assert engine.units["0:1"].vigour == 100      # 灵初回满 100
    assert engine.units["0:2"].vigour == 120      # 灵初回满 100 + 气贯星河 20
    assert engine.units["0:3"].vigour == 0        # 非灵初不自动回满：0 保持 0
    assert engine.units["0:4"].vigour == 150      # 非灵初保留未消耗的余气势
    assert engine.units["0:5"].vigour == 50


# 星迹世代配方：index 14（sacred）为空串。兼容入口在 sources.panel_from_codes_compat；
# lineup._rebuild_panel 若仍直调 panel_from_codes 会抛 PanelError。
EMPTY_SACRED_RECIPE = ["120", "1#1#1#1#1#1#1#1#1#1#1#1", "", "", "", "", "", "", "", "", "", "", "", "", "", ""]
TRIAL_WHITEBOARD = {"whiteboard": {"生命": 10000000, "超物攻": 100000, "超魔攻": 100000,
                                   "超物防": 100000, "超魔防": 100000}}


def _trial_src_with_race(race, ult_super_skill=0):
    """在 src_stub 上补一只可走模板 5 的星迹单位（sacred=''）。"""
    src = src_stub()
    src["dictionary"][str(race)] = {
        "groupRaceId": 0, "attributes": "23", "job": "32", "orgName": "测试星迹单位",
        "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None,
        "ultSuperSkillNo": ult_super_skill,
    }
    src["dictionary"]["166645"] = {
        "groupRaceId": 0, "attributes": "27", "job": "32", "orgName": "[灵初]御界次元·龙尊",
        "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None,
    }
    src["base"][race] = copy.deepcopy(src["base"][6982])
    src["ideals"]["PET_CONFIGS"][str(race)] = list(EMPTY_SACRED_RECIPE)
    return src


def _trial_side(ps, extras=None):
    return {"formation": {"ps": ps, "sc": {}}, "extras": extras or {}, "affix": 0,
            "scene_plugins_off": [], "scene_plugins_add": [], "pvp": None}


@pytest.mark.parametrize("race,ult_super_skill", [(4819, 204819), (4450, 204450), (5025, 205025)])
def test_trial_input_rebuilds_panel_with_empty_sacred_and_derives_max_vigour(race, ult_super_skill):
    """任务 1/2：trial_input → _rebuild_panel 接受星迹 sacred=''，并由图鉴派生 max_vigour=150。"""
    src = _trial_src_with_race(race, ult_super_skill)
    left = _trial_side([{"p": 0, "r": race}])
    right = _trial_side([{"p": 4, "r": 166645}], {"p4": TRIAL_WHITEBOARD})
    inp, _warnings = lineup.trial_input(src, left, right, "精灵试用", {}, {})
    unit = next(u for u in inp["units"] if u["uid"] == "0:100")
    assert unit["panel"] is not None
    assert unit["panel"]["生命"] > 0
    assert unit["max_vigour"] == 150
    engine = Engine(inp, {})
    assert engine._max_vigour(engine.units["0:100"]) == 150


def test_rebuild_panel_uses_shared_empty_sacred_compat():
    """任务 1：lineup._rebuild_panel 必须复用 sources 的 sacred='' 兼容逻辑。"""
    src = _trial_src_with_race(4819, 204819)
    info = template_panel(src, 4819, 3, wildcard_converted=False)
    assert info["codes"]["sacred"] == ""
    errors, warnings = [], []
    panel = lineup._rebuild_panel(src, 4819, info["codes"], "测试", errors, warnings)
    assert errors == [] and warnings == []
    assert panel is not None and panel["生命"] > 0


def test_trial_input_100_tier_falls_back_to_100_without_max_vigour():
    """任务 2 对照：ultSuperSkillNo=0 不写 max_vigour，Engine._max_vigour 回退 100。"""
    src = _trial_src_with_race(4450, 0)
    left = _trial_side([{"p": 0, "r": 4450}])
    right = _trial_side([{"p": 4, "r": 166645}], {"p4": TRIAL_WHITEBOARD})
    inp, _warnings = lineup.trial_input(src, left, right, "精灵试用", {}, {})
    unit = next(u for u in inp["units"] if u["uid"] == "0:100")
    assert "max_vigour" not in unit
    engine = Engine(inp, {})
    assert engine._max_vigour(engine.units["0:100"]) == 100


def test_dictionary_max_vigour_skin_falls_back_only_when_field_is_missing():
    """任务 2：皮肤记录缺 ultSuperSkillNo 时沿 groupRaceId 取本体；显式 0 是 100 档，不回溯。"""
    src = {"dictionary": {
        "1": {"raceId": 1, "groupRaceId": 0, "ultSuperSkillNo": 204450},
        "2": {"raceId": 2, "groupRaceId": 1},
        "3": {"raceId": 3, "groupRaceId": 1, "ultSuperSkillNo": 0},
    }}
    assert dictionary_max_vigour(src, 2) == 150
    assert dictionary_max_vigour(src, 3) == 100
    src["dictionary"]["1"]["ultSuperSkillNo"] = 0
    assert dictionary_max_vigour(src, 2) == 100


def test_from_report_suskill_derives_max_vigour_and_respects_explicit_value():
    """任务 2：战报 raw.suskill>0 派生 150；显式 max_vigour 优先；0 档回退 100。"""
    src = _trial_src_with_race(4450, 0)
    enemy = fighter(1, fid=9001, race=166645)
    raw_fighter = fighter(0, race=4450)
    raw_fighter["raw"]["suskill"] = 204450
    inp, _warnings = from_report(src, battle(raw_fighter, enemy), {}, trial=True)
    unit = next(u for u in inp["units"] if u["uid"] == "0:3375")
    assert unit["max_vigour"] == 150
    engine = Engine(inp, {})
    assert engine._max_vigour(engine.units["0:3375"]) == 150

    explicit = fighter(0, race=4450)
    explicit["raw"]["suskill"] = 204450
    explicit["max_vigour"] = 100
    inp, _warnings = from_report(src, battle(explicit, enemy), {}, trial=True)
    unit = next(u for u in inp["units"] if u["uid"] == "0:3375")
    assert unit["max_vigour"] == 100

    plain = fighter(0, race=4450)
    plain["raw"]["suskill"] = 0
    inp, _warnings = from_report(src, battle(plain, enemy), {}, trial=True)
    unit = next(u for u in inp["units"] if u["uid"] == "0:3375")
    assert "max_vigour" not in unit
    engine = Engine(inp, {})
    assert engine._max_vigour(engine.units["0:3375"]) == 100
