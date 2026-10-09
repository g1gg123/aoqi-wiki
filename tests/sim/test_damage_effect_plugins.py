"""灵初伤害状态、动态参数与专属插件的合成用例。"""
import math
import json
import re
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.clauses import translate, translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.mods import status_mods
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _engine(units, restraint=None):
    return Engine(make_input(units, restraint=restraint), load_dir("plugins"), handlers={}, scene_handlers={})


def _set_element(unit, element):
    unit["element"] = element
    return unit


def test_damage_down_status_reduces_attack_mod_and_caps_at_sixty_percent():
    mods = status_mods([
        Status("伤害降低", "测试", params={"value": 0.4}, stacks=2, max_stacks=None),
    ])
    assert mods.get("伤害提升", 0) == 0
    assert mods["伤害降低"] == pytest.approx(0.6)


def test_douzhiyang_status_itself_has_no_mods_and_translates_with_duration():
    # 效果是「完整回合结束后获得…」，由词条插件发放；状态本身不提供修正，避免重复计算
    assert status_mods([Status("斗志昂扬", "测试")]) == {}
    plugin = translate("获得[斗志昂扬]（持续3个己阵完整回合）", "legend", "子句:1:legend:2")
    assert plugin is not None
    assert plugin["triggers"][0]["when"] == "开战"
    assert plugin["triggers"][0]["do"][0]["name"] == "斗志昂扬"
    assert plugin["triggers"][0]["do"][0]["duration"] == {"unit": "完整回合", "left": 3}


def test_douzhiyang_entry_grants_both_modifiers_at_allied_turn_end():
    owner = make_unit(0, 1, 0, plugins=["词条:斗志昂扬"])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    actor = engine.units["0:1"]
    engine.add_status(actor.uid, Status("斗志昂扬", "测试"), "测试")
    engine.fire("完整回合结束后", actor=actor)
    assert actor.mod("伤害提升") == pytest.approx(0.2)
    assert actor.mod("受伤减少") == pytest.approx(0.1)


def test_untimed_legend_damage_statuses_are_granted_at_battle_start():
    plugin = translate("获得[伤害提升·40%]和[受伤降低·30%]", "legend", "子句:1:legend:1")
    assert plugin is not None
    load_plugin(plugin)
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "开战" and trigger["target"] == "自身"
    assert [effect["name"] for effect in trigger["do"]] == ["伤害提升", "受伤降低"]


def test_contract_selector_applies_damage_status_to_owners_contract():
    plugin = translate("进入战斗时，令自身的契约精灵获得[固伤提升·1200]",
                       "legend", "子句:1:legend:1")
    assert plugin is not None
    load_plugin(plugin)
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    contract = make_unit(0, 2, 1, relation={"kind": "契约", "owner": "0:1"})
    other = make_unit(0, 3, 2)
    engine = _engine([owner, contract, other, make_unit(1, 4, 0)])
    engine.begin()
    assert engine.statuses.has("0:2", "固伤提升")
    assert not engine.statuses.has("0:3", "固伤提升")


def test_damage_not_reduced_by_inverse_restraint_only_raises_sub_one_to_one():
    clause = "攻击逆属性克制的目标时，伤害不会减少"
    plugin, rest = translate_partial(clause, "legend", "子句:6510:legend:1")
    assert plugin is not None and rest == []
    attacker = _set_element(make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}]), "22")
    disadvantaged = _set_element(make_unit(1, 2, 0), "21")
    advantaged = _set_element(make_unit(1, 3, 1), "23")
    table = {"coeffs": {"22": {"21": 0.5, "23": 1.5}}, "weak": 0.8, "strong": 1.2}
    engine = _engine([attacker, disadvantaged, advantaged], table)
    engine.begin()
    assert engine.restraint_coef(engine.units["0:1"], engine.units["1:2"]) == 1.0
    assert engine.restraint_coef(engine.units["0:1"], engine.units["1:3"]) == 1.5


def test_inverse_restraint_restore_floors_reduced_core_first():
    """精灵试用 trial-22：星格打白骑士（0.5）攻防差 588981，先取整 294490 再 ÷0.5 = 588980。"""
    plugin, _ = translate_partial("攻击逆属性克制的目标时，伤害不会减少", "legend", "子句:6802:legend:1")
    attacker = _set_element(make_unit(0, 1, 0, pa=601, plugins=[{"id": plugin["id"], "plugin": plugin}]), "22")
    target = _set_element(make_unit(1, 2, 0, hp=10 ** 9), "21")
    table = {"coeffs": {"22": {"21": 0.5}}, "weak": 0.8, "strong": 1.2}
    engine = _engine([attacker, target], table)
    engine.begin()
    assert engine.strike("0:1", "1:2", 1.0, "测试", {"critical": False, "block": False}) == 500


@pytest.mark.parametrize("attacker_element,target_element,coefficient,owner_side,expected_ratio", [
    ("21", "22", 1.5, "attacker", 1.4),
    ("22", "21", 0.5, "defender", 0.7),
])
def test_element_resonance_damage_mods_follow_restraint_direction(
        attacker_element, target_element, coefficient, owner_side, expected_ratio):
    plugins = load_dir("plugins")
    lib = set(plugins)
    attacker = make_unit(0, 1, 0)
    target = make_unit(1, 2, 0, hp=10 ** 9)
    owner = attacker if owner_side == "attacker" else target
    assemble_unit(owner, "拥有[元素共鸣]", lib, ())
    attacker = _set_element(attacker, attacker_element)
    target = _set_element(target, target_element)
    table = {"coeffs": {attacker_element: {target_element: coefficient}}, "weak": 0.8, "strong": 1.2}
    resonance = _engine([attacker, target], table)
    base = _engine([dict(attacker, plugins=[]), dict(target, plugins=[])], table)
    resonance.begin()
    base.begin()
    args = ("0:1", "1:2", 1.0, "测试", {"critical": False, "block": False})
    actual = resonance.strike(*args)
    reference = base.strike(*args)
    assert actual / reference == pytest.approx(expected_ratio, abs=0.003)


@pytest.mark.parametrize("panel_key,panel_value,factor", [
    ("暴击率", 0.253, 388), ("格挡率", 0.253, 288),
])
def test_battle_start_derived_full_damage_param_is_floored(panel_key, panel_value, factor):
    clause = "进入战斗时，获得x点[全伤提升]（x等于自身%s乘以%d）" % (
        "暴击率" if panel_key == "暴击率" else "格挡率", factor)
    unit = make_unit(0, 1, 0)
    unit["panel"][panel_key] = panel_value
    result = assemble_unit(unit, clause, set(), ())
    assert result["clauses"] == []
    plugin = unit["plugins"][0]["plugin"]
    assert plugin["triggers"][0]["do"][0]["panel_param"] == {"stat": panel_key, "factor": factor}
    engine = _engine([unit, make_unit(1, 2, 0)])
    engine.begin()
    assert engine.statuses.get("0:1", "全伤提升").params["value"] == math.floor(panel_value * factor)


def test_spirit_plugin_matches_prefixed_source_once_and_skips_handler_owned_units():
    source = "天命：首次出手前，若自身暴击率≥200%，则获得[暴伤提升·200%]（持续1次出手）"
    unit = make_unit(0, 1, 0, race_id=6718)
    first = assemble_unit(unit, source, set(), ())
    assemble_unit(unit, source, set(), ())
    assert first["clauses"] == []
    assert unit["plugins"].count("精灵:6718:尤列尔") == 1
    handled = make_unit(0, 2, 0, race_id=6718)
    result = assemble_unit(handled, source, set(), (6718,))
    assert handled["plugins"] == []
    assert result["clauses"] == []


def test_spirit_plugin_executes_crit_threshold_and_stacked_status_conditions():
    library = load_dir("plugins")
    owner = make_unit(0, 1, 0, race_id=6718)
    owner["panel"]["暴击率"] = 2.0
    source = "天命：首次出手前，若自身暴击率≥200%，则获得[暴伤提升·200%]（持续1次出手）"
    assemble_unit(owner, source, set(library), ())
    enemy = make_unit(1, 2, 0)
    engine = Engine(make_input([owner, enemy]), library, handlers={}, scene_handlers={})
    engine.begin()
    actor = engine.units["0:1"]
    target = engine.units["1:2"]
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=actor, target=target)
    assert actor.mod("暴伤提升") == pytest.approx(2.0)

    truth = make_unit(0, 3, 1, race_id=6862)
    truth["skills"]["ultimate"]["clauses"] = [
        "出手前，根据[轮回灵力]的层数获得额外效果：\n"
        "2层以上：令攻击目标永久获得[受伤提升·20%]（目标可消耗33点[抵抗之力]令该效果无效）"
    ]
    assemble_unit(truth, "", set(library), ())
    second_target = make_unit(1, 4, 1)
    second_engine = Engine(make_input([truth, second_target]), library, handlers={}, scene_handlers={})
    second_engine.begin()
    truth_state = second_engine.units["0:3"]
    victim = second_engine.units["1:4"]
    second_engine.add_status("0:3", Status("轮回灵力", "测试", stacks=2), "测试")
    second_engine.current_kind = "ultimate"
    second_engine.fire("出手前", actor=truth_state, target=victim)
    assert second_engine.statuses.has("1:4", "受伤提升")


def test_official_clause_coverage_count_matches_reported_unmodeled_count():
    data_path = Path(__file__).resolve().parent / "fixtures" / "damage_clauses.json"   # 官方公开技能文本
    data = json.loads(data_path.read_text(encoding="utf-8"))
    library = set(load_dir("plugins"))
    unmodeled = 0
    for row in data["clauses"]:
        raw = row["clause"]
        prefix = re.match(r"^(普攻|超杀|天命)：", raw)
        kind = prefix.group(1) if prefix else "天命"
        body = raw[prefix.end():] if prefix else raw
        unit = make_unit(0, row["race_id"], 0, race_id=row["race_id"])
        legend_desc = ""
        if kind == "普攻":
            unit["skills"]["normal"]["clauses"] = [body]
        elif kind == "超杀":
            unit["skills"]["ultimate"]["clauses"] = [body]
        else:
            legend_desc = body
        result = assemble_unit(unit, legend_desc, library, ())
        unmodeled += bool(result["clauses"])
    assert len(data["clauses"]) == 80
    # 46 → 45：末尾持续时间共用；另新增 4 条通灵累计消耗、2 条横排首末位和 1 条无视格挡句式翻译。
    # 31 → 30 → 29：技能建模第 3 轮新增精灵插件/翻译句式（含 SP 第二批我自不休通灵师辅助）又覆盖 2 条。
    # 29 → 28：新增独立状态[免伤]翻译，7337 天命从整条未翻译变为部分翻译。
    # 28 → 27：登记[灵力迷惑]后覆盖弥梦离；27 → 22：前序通用规则覆盖5条。
    # 22 → 17：本批通用规则在覆盖集中再整句覆盖5条；其余新增句式由合成原文测试覆盖。
    # 17 → 16：新增梦之队插件完整覆盖哆啦的[幻梦成真]获得后效果。
    # 16→15：本批次为泰德新增的整句翻译覆盖了原来未建模的一条图鉴子句。
    # 15→14：把「攻击敌阵极限战斗力最高1位精灵，造成N%攻击伤害」的选目标写法接进技能骨架（白骑士 7188）。
    # 4 → 3（第 5 批最后五只）：「优先攻击1位可以行动的精灵，造成N%攻击伤害」新增为可行动优先攻击，整句覆盖。
    # 14→7：专用状态第 2 批 C1 的通用句式（条件改参数、契约精灵回血、每有1位[X]存活、累计受击倍率、
    # 「次数耗尽」倍率强化、闪避灵力对象、状态表补登记等）又覆盖 7 条官方子句。
    # 7→4：专用状态第 2 批 C2 的通用句式（[命运审判]/[灵力枷锁]并列宾语各自带说明、每N个己阵完整回合、
    # 契约精灵额外[回气储备]）又覆盖 3 条官方子句。
    assert unmodeled == 3


def test_enemy_same_row_condition_grants_damage_modifiers():
    clause = "进入战斗时，若敌阵同横排存在3位精灵，则令自身获得[伤害提升·25%]与[受伤降低·20%]"
    plugin = translate(clause, "legend", "子句:6527:legend:1")
    assert plugin is not None
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    enemies = [make_unit(1, n, (n - 2) * 3) for n in (2, 3, 4)]   # 格子 0、3、6 同在第 0 横排（slot % 3）
    engine = _engine([owner] + enemies)
    engine.begin()
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.25)
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.2)


def test_first_positive_received_damage_grants_solid_damage_reduction_once():
    plugin = translate("首次受到伤害后，获得[固伤降低·1500]", "legend", "子句:6603:legend:1")
    assert plugin is not None
    target = make_unit(1, 2, 0, plugins=[{"id": plugin["id"], "plugin": plugin}], hp=10 ** 9)
    attacker = make_unit(0, 1, 0, hp=10 ** 9)
    engine = _engine([attacker, target])
    engine.begin()
    engine.strike("0:1", "1:2", 1.0, "测试", applied_value=0)
    assert not engine.statuses.has("1:2", "固伤降低")
    engine.strike("0:1", "1:2", 1.0, "测试", applied_value=100)
    assert engine.statuses.has("1:2", "固伤降低")


def test_round_limited_conditional_damage_statuses_are_translated():
    plugin = translate("出手前，若自身有[龙尊权能]状态，则令自身永久获得[暴伤提升·40%]（每个大回合仅触发1次）",
                       "ultimate", "子句:6645:ultimate:1")
    assert plugin is not None
    trigger = plugin["triggers"][0]
    assert trigger["limit"] == {"per_round": 1}
    assert trigger["do"][0]["name"] == "暴伤提升"


def test_position_clause_keeps_its_damage_status_in_a_slot_condition():
    clause = "第1个大回合开始时，根据自身的站位获得额外效果：\n第1或第2纵列：获得[受伤降低·30%]与600点[格挡之力]"
    plugin = translate(clause, "legend", "子句:7004:legend:2")
    assert plugin is not None
    # 纵列编号修正（用户 2026-10-08 确认）：第 1 纵列 = 纵深 0 = 格子 0/1/2，第 2 纵列 = 3/4/5
    assert plugin["triggers"][0]["if"]["owner.slot_in"] == [0, 1, 2, 3, 4, 5]
    # 「第2个大回合开始时，获得上述效果中未获得的选项」由同一插件的第 2 条触发器补上（互补的格子 6/7/8）
    assert plugin["triggers"][1]["if"]["owner.slot_in"] == [6, 7, 8]
    assert plugin["triggers"][1]["if"]["round.gte"] == 2
    load_plugin(plugin)


def test_instant_kill_entry_reuses_fixed_damage_status():
    library = load_dir("plugins")
    actor = make_unit(0, 1, 0, plugins=[])
    assemble_unit(actor, "拥有[瞬杀]", set(library), ())
    target = make_unit(1, 2, 0, hp=10 ** 9)
    engine = _engine([actor, target])
    engine.begin()
    damage = engine.execute(engine.units["0:1"], "normal", actor["skills"]["normal"])
    assert damage == [3999999 + 500]


def test_moon_phase_entry_damage_increase_checks_either_target_status():
    library = load_dir("plugins")
    actor = make_unit(0, 1, 0)
    assemble_unit(actor, "拥有[月相轮转]", set(library), ())
    target = make_unit(1, 2, 0)
    engine = _engine([actor, target])
    engine.begin()
    engine.add_status("1:2", Status("受伤降低", "测试", params={"value": 0.1}), "测试")
    # 官方词条说明的时机是「攻击前」（每段每个受击目标各一次），不是「出手前」
    engine.fire("攻击前", actor=engine.units["0:1"], target=engine.units["1:2"])
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.1)


def test_enemy_same_row_condition_uses_slot_mod_3():
    """格子编号 (2-c)*3+r：同一纵列（0、1、2）不是同横排，条件不成立。"""
    clause = "进入战斗时，若敌阵同横排存在3位精灵，则令自身获得[伤害提升·25%]与[受伤降低·20%]"
    plugin = translate(clause, "legend", "子句:6527:legend:1")
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    engine = _engine([owner] + [make_unit(1, n, n - 2) for n in (2, 3, 4)])
    engine.begin()
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.0)


def test_owned_damage_reduction_entry_stacks_with_same_value_from_other_source():
    """「拥有[受伤降低·30%]」与另一来源「获得[受伤降低·30%]」各存一份、相加为 60%（上限 60%）。

    旧规则按「同名同值只生效一份」合并，依据是竞技场薄伽丘（面板为估算）；精灵试用白板实验确认
    同名同值不同来源相加（尼莫妮两档[伤害提升·50%]：括号 1.0→1.5→2.0），竞技场薄伽丘样本改后 34 条中 20 条变好。
    """
    owner = make_unit(0, 1, 0, plugins=[{"id": "词条:受伤降低", "params": {"value": 0.3}}])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.3)
    engine.add_status("0:1", Status("受伤降低", "测试", max_stacks=1, params={"value": 0.3}), "测试")
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.6)


def test_value_keyed_damage_reduction_coexists_caps_and_expires_separately():
    """同名不同值的[受伤降低]各自保存、相加后按上限 60% 截断；限时的一份到期不影响永久的一份。"""
    owner = make_unit(0, 1, 0, plugins=[{"id": "词条:受伤降低", "params": {"value": 0.3}}])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    engine.add_status("0:1", Status("受伤降低", "测试", max_stacks=1, params={"value": 0.2},
                                    duration={"unit": "大回合", "left": 1}), "测试")
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.5)
    engine.add_status("0:1", Status("受伤降低", "测试", max_stacks=1, params={"value": 0.45}), "测试")
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.6)       # 0.95 截到上限 60%
    engine.statuses.tick("0:1", "大回合")
    assert engine.units["0:1"].mod("受伤减少") == pytest.approx(0.6)       # 0.3 + 0.45 仍截到 60%
    assert [s.params["value"] for s in engine.statuses.get_all("0:1", "受伤降低")] == [0.3, 0.45]
    engine.statuses.remove("0:1", "受伤降低")
    assert engine.statuses.get_all("0:1", "受伤降低") == []


def test_fixed_damage_up_sums_different_values():
    """[固伤提升·8000] 与 [固伤提升·2000] 同时存在时逐份相加（200% 技能：200 × 10000）。"""
    a, t = make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 9)
    plain = _engine([a, t]).strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": False})
    e = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 9)])
    for v in (8000, 2000):
        e.add_status("0:1", Status("固伤提升", "测试", max_stacks=1, params={"value": v}), "测试")
    assert e.strike("0:1", "1:2", 2.0, "测试", judgment={"critical": False, "block": False}) == plain + 2000000


def test_value_keyed_same_value_from_different_sources_stacks():
    """同名同值、不同来源的[伤害提升·50%]各存一份并相加（精灵试用白板：尼莫妮累计 24、48 点后括号 1.0→1.5→2.0）。"""
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    engine.begin()
    engine.add_status("0:1", Status("伤害提升", "通灵累计24", max_stacks=1, params={"value": 0.5}), "通灵累计24")
    engine.add_status("0:1", Status("伤害提升", "通灵累计48", max_stacks=1, params={"value": 0.5}), "通灵累计48")
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(1.0)
    assert len(engine.statuses.get_all("0:1", "伤害提升")) == 2


def test_value_keyed_same_value_same_source_stacks_and_caps():
    """哆啦 trial-15：同源限时[伤害降低·30%]每次获得都叠加，按 60% 上限截断；各份各自计时（trial-21）。"""
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    engine.begin()
    for left in (1, 3):
        engine.add_status("0:1", Status("伤害降低", "技能A", max_stacks=1, params={"value": 0.3},
                                        duration={"unit": "大回合", "left": left}), "技能A")
    found = engine.statuses.get_all("0:1", "伤害降低")
    assert [s.duration["left"] for s in found] == [1, 3]
    assert engine.units["0:1"].mod("伤害降低") == pytest.approx(0.6)

    engine.add_status("0:1", Status("伤害降低", "技能A", max_stacks=1, params={"value": 0.3},
                                    duration={"unit": "大回合", "left": 2}), "技能A")
    assert len(engine.statuses.get_all("0:1", "伤害降低")) == 3
    assert engine.units["0:1"].mod("伤害降低") == pytest.approx(0.6)
    engine._tick("0:1", "大回合")                # 第一份到期，其余两份照常
    assert [s.duration["left"] for s in engine.statuses.get_all("0:1", "伤害降低")] == [2, 1]
    assert engine.units["0:1"].mod("伤害降低") == pytest.approx(0.6)
    engine._tick("0:1", "大回合")
    assert engine.units["0:1"].mod("伤害降低") == pytest.approx(0.3)


def test_timed_damage_up_from_same_source_stacks():
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    engine.begin()
    for left in (1, 2):
        engine.add_status("0:1", Status("伤害提升", "技能A", max_stacks=1, params={"value": 0.4},
                                        duration={"unit": "大回合", "left": left}), "技能A")

    found = engine.statuses.get_all("0:1", "伤害提升")
    assert [s.duration["left"] for s in found] == [1, 2]
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.8)
    engine._tick("0:1", "大回合")
    assert engine.units["0:1"].mod("伤害提升") == pytest.approx(0.4)


def test_permanent_taken_up_from_same_source_stacks_and_caps():
    clause = "出手前，令目标永久获得[受伤提升·80%]"
    plugin = translate(clause, "ultimate", "子句:测试:ultimate:1")
    owner = make_unit(0, 1, 0, plugins=[{"id": plugin["id"], "plugin": plugin}])
    engine = _engine([owner, make_unit(1, 2, 0)])
    engine.begin()
    actor, target = engine.units["0:1"], engine.units["1:2"]
    engine.current_kind = "ultimate"

    engine.fire("出手前", actor=actor, target=target)
    assert target.mod("受伤提升") == pytest.approx(0.8)
    engine.fire("出手前", actor=actor, target=target)

    found = engine.statuses.get_all(target.uid, "受伤提升")
    assert len(found) == 1 and found[0].stacks == 2
    assert target.mod("受伤提升") == pytest.approx(1.5)


def test_timed_taken_up_from_same_source_stacks():
    engine = _engine([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    engine.begin()
    for left in (1, 2):
        engine.add_status("1:2", Status("受伤提升", "技能A", max_stacks=1, params={"value": 0.8},
                                        duration={"unit": "大回合", "left": left}), "技能A")

    found = engine.statuses.get_all("1:2", "受伤提升")
    assert [s.duration["left"] for s in found] == [1, 2]
    assert engine.units["1:2"].mod("受伤提升") == pytest.approx(1.5)
    engine._tick("1:2", "大回合")
    assert engine.units["1:2"].mod("受伤提升") == pytest.approx(0.8)


def _strike_with(attacker_statuses=(), target_statuses=(), hero_up=0.0, pa=1000100):
    engine = _engine([make_unit(0, 1, 0, pa=pa), make_unit(1, 2, 0, hp=10 ** 9)])
    engine.begin()
    for s in attacker_statuses:
        engine.statuses.add("0:1", s)
    for s in target_statuses:
        engine.statuses.add("1:2", s)
    engine.units["0:1"].hero_up = hero_up
    return engine.strike("0:1", "1:2", 1.0, "测试", {"critical": False, "block": False})


def test_element_activation_is_its_own_zone_after_hero_up():
    """精灵试用 trial-22 E1：玄皇[伤害提升·40%]带[元素活化]是 1.4 × 1.1，不是 1.5；位置在英雄技增伤之后。"""
    up = Status("伤害提升", "测试", params={"value": 0.4})
    active = Status("元素活化", "测试")
    assert _strike_with([up, active]) == math.floor(math.floor(1000000 * 1.4) * 1.1)
    # 英雄技增伤之后：1000000 × 1.25 → × 1.1
    assert _strike_with([active], hero_up=0.25, pa=1000101) == math.floor(math.floor(1000001 * 1.25) * 1.1)


def test_element_activation_damage_taken_is_its_own_zone():
    """trial-22 E2：无限未来[受伤降低·30%]带[元素活化]是 0.7 × 0.9 = 0.63，不是 0.6。"""
    down = Status("受伤降低", "测试", params={"value": 0.3})
    active = Status("元素活化", "测试")
    assert _strike_with(target_statuses=[down, active]) == math.floor(math.floor(1000000 * 0.7) * 0.9)


def test_status_zone_param_routes_damage_up_to_late_zone():
    """状态参数 zone：107043「第2次及以上 [伤害提升·100%]」在英雄技增伤之后单独乘（trial-21/22 拟合）。"""
    boost = Status("伤害提升", "测试", params={"value": 1.0, "zone": "技能增伤"})
    up = Status("伤害提升", "测试2", params={"value": 0.4})
    assert _strike_with([boost, up], hero_up=0.25, pa=1000101) == \
        math.floor(math.floor(math.floor(1000001 * 1.4) * 1.25) * 2.0)


def test_xiaoyami_ultimate_puts_two_healing_decay_copies_on_target():
    # 精灵试用：小亚咪超杀后路因加德一次回血少两份「小亚咪面板生命 × 45%」（各自取整）
    library = load_dir("plugins")
    owner = make_unit(0, 1, 0, race_id=7390)
    owner["panel"]["生命"] = 3542379
    owner["skills"]["ultimate"]["clauses"] = ["出手前，令目标获得[疗愈衰减·45%]", "出手后，获得[连击]"]
    result = assemble_unit(owner, "", set(library), ())
    assert "精灵:7390:小亚咪" in owner["plugins"]
    assert not any("疗愈衰减" in clause for clause in result["clauses"])
    target = make_unit(1, 2, 0, hp=4000000)
    engine = Engine(make_input([owner, target]), library, handlers={}, scene_handlers={})
    engine.begin()
    engine.current_kind = "ultimate"
    engine.fire("出手前", actor=engine.units["0:1"], target=engine.units["1:2"])
    decays = engine.statuses.get_all("1:2", "疗愈衰减")
    assert [d.params["amount"] for d in decays] == [1594070, 1594070]
