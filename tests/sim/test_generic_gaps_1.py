# -*- coding: utf-8 -*-
"""通用缺口第 1 批（规格 `docs/research/2026-10-20-通用缺口第1批实现规格.md`）的验收测试。

本文件按规格 A→F 分段，每段对应一项实现。
"""
import pytest

from aoqi_sim.assemble import _own_clause_remainder, _split_own_remainder, assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.skills import split_clauses
from aoqi_sim.status import Status
from tests.sim.generic_gaps_1_texts import RACES, legend_text, real_unit
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers={},
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


def _inline_effects(unit):
    """内联插件里的全部积木（按触发器顺序展平）。"""
    out = []
    for item in unit["plugins"]:
        if isinstance(item, dict) and "plugin" in item:
            for trigger in item["plugin"].get("triggers") or ():
                out.extend(trigger.get("do") or ())
    return out


def _life_rates(unit):
    return [effect.get("rate") for effect in _inline_effects(unit) if effect.get("effect") == "生命上限提升"]


def _status_values(unit, name):
    out = []
    for effect in _inline_effects(unit):
        if effect.get("effect") == "加状态" and effect.get("name") == name:
            out.append((effect.get("params") or {}).get("value"))
    return out


def _assemble_legend(race):
    unit = real_unit(race)
    out = assemble_unit(unit, legend_text(race), set(ENTRY_PLUGINS), ())
    return unit, out


# ---- A. 「拥有…」句式不再丢掉方括号外的文字（T14）----

# 规格 A 表里「生命值/生命上限提升」的 9 只（7148 是裸句对照，见下）
LIFE_TEXT_RACES = {7605: 2.0, 6790: 2.0, 7395: 1.0, 7502: 0.6, 7264: 0.65,
                   7261: 0.3, 6486: 0.3, 6974: 0.3, 6799: 0.6}
# 规格 A 表里「暴击率提升」的 7 只
CRIT_TEXT_RACES = {6802: 0.1, 6510: 0.1, 6847: 0.1, 6821: 0.1, 6809: 0.1, 6686: 0.1, 7266: 0.4}


@pytest.mark.parametrize("race,rate", sorted(LIFE_TEXT_RACES.items()))
def test_own_clause_life_max_up_rate(race, rate):
    """「拥有…生命值与生命上限提升N%」装配出一条开战『生命上限提升』积木且比例正确。"""
    unit, out = _assemble_legend(race)
    assert _life_rates(unit) == [rate]
    assert out["clauses"] == [] and out["entries"] == []


@pytest.mark.parametrize("race,value", sorted(CRIT_TEXT_RACES.items()))
def test_own_clause_bare_crit_rate(race, value):
    """「拥有暴击率（永久）提升N%」走 clauses.py 的裸属性提升路径。

    F 系列 S8 之后：无持续时间的特殊属性提升翻成永久属性加成（开战获得一次，数值不变）。"""
    unit, out = _assemble_legend(race)
    assert [effect["value"] for effect in _inline_effects(unit)
            if effect.get("effect") == "属性加成" and effect.get("stat") == "暴击率"] == [value]
    assert _life_rates(unit) == []
    assert out["clauses"] == [] and out["entries"] == []


def test_own_clause_life_plugin_id_and_shape():
    """生命上限提升内联插件的 id 是「子句:<raceId>:legend:<序号>」，且能与词条插件共存。"""
    unit, _out = _assemble_legend(7605)
    inline = [item for item in unit["plugins"] if isinstance(item, dict) and "plugin" in item]
    life = [item for item in inline if item["id"] == "子句:7605:legend:2"]
    assert len(life) == 1
    plugin = life[0]["plugin"]
    assert plugin["triggers"] == [{"when": "开战", "target": "自身",
                                   "do": [{"effect": "生命上限提升", "rate": 2.0}]}]
    assert "词条:坚固防御" in _ids(unit)


def test_bare_life_max_up_clause_translates():
    """裸句「生命值和生命值上限提升60%」（7148）也能翻译（官方四种写法都认）。"""
    unit, out = _assemble_legend(7148)
    assert "子句:7148:legend:3" in _ids(unit)
    assert _life_rates(unit) == [0.6]
    assert out["clauses"] == [] and out["entries"] == []


@pytest.mark.parametrize("text", [
    "生命值和生命上限提升30%",
    "生命值和生命值上限提升30%",
    "生命值与生命上限提升30%",
    "生命和生命值上限提升30%",
    "获得生命与生命上限提升30%",
])
def test_life_max_up_four_spellings(text):
    """官方四种写法（含「获得」前缀）都走同一条翻译路径。"""
    from aoqi_sim.clauses import translate_partial
    plugin, rest = translate_partial(text, "legend", "子句:1:legend:1")
    assert rest == []
    assert plugin["triggers"][0]["do"] == [{"effect": "生命上限提升", "rate": 0.3}]


def test_7078_numbered_newline_is_split_and_translated():
    """7078 天命第 1 条与第 2 条之间的换行编号被拆开，第 2 条走正常翻译流程。"""
    clauses = split_clauses(legend_text(7078))
    assert clauses[0] == "拥有[灵初被动]和[龙尊觉醒]"
    assert clauses[1] == "大回合开始时，获得2点通灵之魂"
    unit, out = _assemble_legend(7078)
    assert "子句:7078:legend:2" in _ids(unit)
    plugin = next(item["plugin"] for item in unit["plugins"]
                  if isinstance(item, dict) and item.get("id") == "子句:7078:legend:2")
    assert plugin["triggers"] == [{"when": "大回合开始", "if": {}, "target": "自身",
                                   "do": [{"effect": "改阵营资源", "resource": "通灵之魂",
                                           "value": 2, "side": "己阵"}]}]
    assert out["clauses"] == []


def test_split_clauses_numbered_newline_keeps_other_rules():
    """只补「换行 + 编号」这一种拆句，其余规则不变。"""
    assert split_clauses("1.拥有[连击]\n2.拥有[战意]") == ["拥有[连击]", "拥有[战意]"]
    assert split_clauses("1、拥有[连击]\n2、拥有[战意]") == ["拥有[连击]", "拥有[战意]"]
    assert split_clauses("1.5倍伤害") == ["1.5倍伤害"]
    # 括号里的「换行 + 编号」不拆
    assert split_clauses("获得[甲]（持续1个大回合\n2.说明）") == ["获得[甲]（持续1个大回合\n2.说明）"]


@pytest.mark.parametrize("race", RACES)
def test_every_own_clause_remainder_is_translated_or_listed(race):
    """任何「拥有」子句的剩余文字都要么被翻译（有插件），要么进未建模清单。"""
    unit, out = _assemble_legend(race)
    ids = _ids(unit)
    for index, clause in enumerate(split_clauses(legend_text(race)), 1):
        if not clause.startswith("拥有"):
            continue
        remainder = _own_clause_remainder(clause)
        if not remainder:
            continue
        life_rate, rest = _split_own_remainder(remainder)
        if life_rate is not None:
            assert "子句:%s:legend:%d" % (race, index) in ids
        if rest:
            translated = "子句:%s:legend:%d" % (race, index) in ids
            listed = any(clause in item for item in out["clauses"])
            assert translated or listed, "剩余文字 %r 既没翻译也没进未建模" % rest


def test_own_clause_without_remainder_keeps_old_behaviour():
    """只有方括号词条的「拥有[受伤降低·40%]」不产生多余插件、不进未建模。"""
    unit = make_unit(0, 9001, 0, race_id=9001, base_race_id=9001)
    out = assemble_unit(unit, "1.拥有[受伤降低·40%]", set(ENTRY_PLUGINS), ())
    assert out == {"clauses": [], "entries": []}
    assert _life_rates(unit) == []
    assert [pid for pid in _ids(unit) if pid.startswith("子句")] == []
    assert "词条:受伤降低" in _ids(unit)


def test_own_clause_unknown_remainder_goes_to_unmodeled():
    """方括号外是无法翻译的文字时必须进未建模清单，不能静默丢弃。"""
    unit = make_unit(0, 9002, 0, race_id=9002, base_race_id=9002)
    out = assemble_unit(unit, "1.拥有[受伤降低·40%]，无厘头的额外说明", set(ENTRY_PLUGINS), ())
    # split_clauses 会去掉句首编号，未建模清单保留的是去掉编号后的原句
    assert out["clauses"] == ["天命：拥有[受伤降低·40%]，无厘头的额外说明"]
    assert out["entries"] == []


def test_7605_opening_max_hp_matches_preview():
    """7605 面板 4,019,075、无英雄技：引擎开战后 max_hp = floor(面板 × 3)。"""
    unit, out = _assemble_legend(7605)
    unit["panel"]["生命"] = 4019075
    assert out["clauses"] == []
    engine = _engine([unit, make_unit(1, 9, 0)])
    engine.begin()
    assert engine.units["0:7605"].max_hp == 12057225
    assert engine.units["0:7605"].max_hp == 4019075 * 3


# ---- B. 预览与实战的开战生命一致（T16 + T9）----

def test_check_initial_hp_hard_checks_are_trial27_numbers():
    """工具硬性核对的 3 个数字与 trial-27 的真实值一致（不含英雄技）。"""
    from tools.check_initial_hp import HARD_CHECKS
    assert {case["key"]: case["expect"] for case in HARD_CHECKS} == {
        "7580-main": 3708082, "7573-manual": 7979272, "7573-summoned": 8029272}


def _row(race, status, diff, **more):
    row = {"race_id": race, "name": "单位%d" % race, "panel_hp": 1, "preview": 1,
           "runtime": 1, "diff": diff, "status": status, "reason": None}
    row.update(more)
    return row


def test_check_initial_hp_orders_inconsistent_first_by_diff():
    """不一致的按差值降序排在最前，其次无法构建，最后一致。"""
    from tools.check_initial_hp import _order
    rows = [_row(3, "一致", 0), _row(1, "不一致", 4), _row(2, "无法构建", None),
            _row(4, "不一致", -10)]
    assert [row["race_id"] for row in sorted(rows, key=_order)] == [4, 1, 2, 3]


def test_check_initial_hp_report_counts_and_verdict():
    """报告汇总条数与结论：有不一致或核对数不通过即判定不通过。"""
    from tools.check_initial_hp import report_text
    rows = [_row(1, "一致", 0), _row(2, "不一致", 5), _row(3, "无法构建", None)]
    hard = [{"key": "k", "label": "核对", "expect": 10, "panel_hp": 5, "preview": 10,
             "runtime": 10, "note": "说明", "ok": True, "reason": None}]
    text, ok = report_text(rows, hard, 3, 3)
    assert ok is False
    assert "一致 1、不一致 1、无法构建 1（共 3）" in text
    assert "结论：不通过" in text
    # 全部一致且核对通过 → 通过；无法构建不影响结论（但会在汇总里列出）
    rows = [_row(1, "一致", 0), _row(3, "无法构建", None)]
    text, ok = report_text(rows, hard, 2, 2)
    assert ok is True and "结论：通过" in text
    text, ok = report_text(rows, [dict(hard[0], ok=False, runtime=9, reason="差 1")], 2, 2)
    assert ok is False and "硬性核对：通过 0/1" in text


# ---- C. 通灵技号是皮肤号时不再静默不绑定（T11）----

# 合成图鉴：本体 800 的通灵技 800080，皮肤 801（groupRaceId=800）的通灵技 800081
PSYCHIC_DICTIONARY = {
    "800": {"raceId": 800, "groupRaceId": 0, "psychicsSkillNo": 800080, "norSkillNo": 0,
            "ultSkillNo": 0, "legendSkillNo": 0, "attributes": "1", "job": "1", "orgName": "本体"},
    "801": {"raceId": 801, "groupRaceId": 800, "psychicsSkillNo": 800081, "norSkillNo": 0,
            "ultSkillNo": 0, "legendSkillNo": 0, "attributes": "1", "job": "1", "orgName": "皮肤"},
}


def _psychic_unit(race, slot=4, team=0):
    unit = make_unit(team, 100 + slot, slot, race_id=race, base_race_id=race)
    unit["psychic"] = {"skill_id": 800080 if race == 800 else 800081,
                       "spec": {"trigger": {"kind": "threshold", "n": 8}, "effect": {}, "rules": []},
                       "form": None}
    return unit


def test_normalize_active_psychic_skin_number_uses_base_skill():
    """阵型代码写皮肤的通灵技号 → 归一到单位自己的（本体）通灵技号，并写构建警告。"""
    from aoqi_sim.inputs import normalize_active_psychic
    bound, notes = normalize_active_psychic(
        {"dictionary": PSYCHIC_DICTIONARY}, 800081, [_psychic_unit(800)], team=0)
    assert bound == 800080
    assert notes == ["生效通灵技 800081 属于皮肤 801，已按本体 800 的通灵技 800080 绑定"]


def test_normalize_active_psychic_matching_number_unchanged():
    """代码的号本来就是该单位自己的通灵技号 → 原样使用、不报警告。"""
    from aoqi_sim.inputs import normalize_active_psychic
    bound, notes = normalize_active_psychic(
        {"dictionary": PSYCHIC_DICTIONARY}, 800080, [_psychic_unit(800)], team=0)
    assert bound == 800080 and notes == []


def test_normalize_active_psychic_unknown_number_warns():
    """不存在的通灵技号 → 原值写回并报警告（引擎另报 unsupported，见下一条）。"""
    from aoqi_sim.inputs import normalize_active_psychic
    bound, notes = normalize_active_psychic(
        {"dictionary": PSYCHIC_DICTIONARY}, 999999, [_psychic_unit(800)], team=0)
    assert bound == 999999
    assert notes == ["生效通灵技 999999 在本阵营找不到对应的通灵师"]


def test_apply_formation_code_records_bound_psychic_skill():
    """`_apply_formation_code` 写 scene.active_psychic 用归一后的号，原值另存 psychic_skill_bound。"""
    from aoqi_sim.inputs import _apply_formation_code
    src = {"dictionary": PSYCHIC_DICTIONARY}
    units = [_psychic_unit(800)]
    scene, warnings = {}, []
    result = _apply_formation_code(src, "CODE", {"ps": [{"p": 4, "r": 800}],
                                                 "sc": {"p": {"i": 800081}}},
                                   units, warnings, scene=scene, team=0)
    assert scene["active_psychic"]["0"] == 800080
    assert result["formation_code"]["psychic_skill"] == 800081          # 代码原值
    assert result["formation_code"]["psychic_skill_bound"] == 800080    # 归一后的值
    assert "生效通灵技 800081 属于皮肤 801，已按本体 800 的通灵技 800080 绑定" in warnings


def test_bind_psychics_binds_normalized_number():
    """归一后的号能真正绑定通灵师；未绑定时 begin() 报 unsupported。"""
    from aoqi_sim.engine import Engine
    units = [_psychic_unit(800), make_unit(1, 9, 0)]
    inp = make_input(units, active_psychic={"0": 800080, "1": None})
    engine = _engine(units, active_psychic={"0": 800080, "1": None})
    assert engine.bound_psychics[0] == ["0:104"]
    assert not any("没有匹配的通灵师" in item["message"] for item in engine.unsupported_list)
    engine.begin()
    assert not any("没有匹配的通灵师" in item["message"] for item in engine.unsupported_list)

    # 号对不上 → 一个都不绑定，begin() 报 unsupported（不再静默跳过）
    engine2 = _engine(units, active_psychic={"0": 800081, "1": None})
    assert engine2.bound_psychics == {0: [], 1: []}
    engine2.begin()
    messages = [item["message"] for item in engine2.unsupported_list]
    assert "阵营 0 的生效通灵技 800081 没有匹配的通灵师，本场不会通灵" in messages
    assert inp["scene"]["active_psychic"]["0"] == 800080


# ---- D. 一次性状态 [死亡复生] 按份保存（T15）----

def _revive_engine(hp=1000, revive_pick=None):
    scene = {"rules": {"revive_pick": revive_pick}} if revive_pick else {}
    engine = _engine([make_unit(0, 1, 0, hp=hp), make_unit(1, 9, 0, hp=10 ** 9)], **scene)
    engine.begin()
    return engine


def _gain_revive(engine, hp_rate, uid="0:1"):
    from aoqi_sim.status import Status
    engine.add_status(uid, Status("死亡复生", "测试", charges=1, params={"hp_rate": hp_rate}), "测试")


def _kill(engine, uid="0:1"):
    """一次致死伤害，返回该单位的状态。"""
    engine._apply_damage(engine.units["1:9"], engine.units[uid], 10 ** 7, "测试", {})
    return engine.units[uid]


def test_revive_instances_are_kept_separately():
    """同名[死亡复生]每份各存一份，各有自己的 hp_rate（不再被最后一次覆盖）。"""
    engine = _revive_engine()
    _gain_revive(engine, 1.0)
    _gain_revive(engine, 0.5)
    statuses = engine.statuses.get_all("0:1", "死亡复生")
    assert [item.params["hp_rate"] for item in statuses] == [1.0, 0.5]
    assert all(item.charges == 1 for item in statuses)


def test_revive_earliest_rule_uses_each_instance_once():
    """默认 earliest：先 100% 后 50%，两次死亡依次按各自的份结算。"""
    engine = _revive_engine()
    _gain_revive(engine, 1.0)
    _gain_revive(engine, 0.5)
    target = _kill(engine)
    assert target.alive and target.hp == 1000
    assert [item.params["hp_rate"] for item in engine.statuses.get_all("0:1", "死亡复生")] == [0.5]
    target = _kill(engine)
    assert target.alive and target.hp == 500
    assert not engine.statuses.has("0:1", "死亡复生")
    target = _kill(engine)                                   # 第三份没有了：正常阵亡
    assert not target.alive


def test_revive_highest_rule_same_order_when_higher_first():
    """先 100% 后 50% 时 highest 与 earliest 结果顺序相同。"""
    engine = _revive_engine(revive_pick="highest")
    _gain_revive(engine, 1.0)
    _gain_revive(engine, 0.5)
    assert _kill(engine).hp == 1000
    assert _kill(engine).hp == 500


def test_revive_rules_differ_when_lower_first():
    """先 50% 后 100%：earliest 先按 50%，highest 先按 100%。"""
    earliest = _revive_engine(revive_pick="earliest")
    _gain_revive(earliest, 0.5)
    _gain_revive(earliest, 1.0)
    assert _kill(earliest).hp == 500
    highest = _revive_engine(revive_pick="highest")
    _gain_revive(highest, 0.5)
    _gain_revive(highest, 1.0)
    assert _kill(highest).hp == 1000


def test_revive_single_instance_unchanged():
    """只有一份时与改动前完全一致：复生一次、用完即移除。"""
    engine = _revive_engine()
    _gain_revive(engine, 0.5)
    target = _kill(engine)
    assert target.alive and target.hp == 500
    assert not engine.statuses.has("0:1", "死亡复生")
    assert not _kill(engine).alive


# ---- B（第十六轮，Q4）：复生份消耗事件（只加日志，不改复生数值）----

def _revive_consumed_events(engine):
    return [item for item in engine.log if item.get("type") == "复生份消耗"]


def test_revive_instance_consumption_event_single():
    """单份复生：`consume_instance` 后补一条「复生份消耗」，remaining=0；复生数值逐位不变。"""
    engine = _revive_engine()
    _gain_revive(engine, 0.5)
    target = _kill(engine)
    assert target.alive and target.hp == 500                 # 复生数值与改动前逐位相同
    events = _revive_consumed_events(engine)
    assert len(events) == 1
    event = events[0]
    assert event["unit"] == "0:1"
    assert event["source"] == "测试"
    assert event["hp_rate"] == 0.5
    assert event["remaining"] == 0
    # 紧接在「复生」事件之前（同一段结算里先消耗、再复生），且不改变死亡/击杀判定
    types = [item["type"] for item in engine.log]
    index = types.index("复生份消耗")
    assert types[index + 1] == "复生"


def test_revive_instance_consumption_event_remaining_decreases():
    """两份不同额度（100% + 50%，7545 形态）：remaining 逐次递减 1 → 0，复生 hp 不变。"""
    engine = _revive_engine()
    _gain_revive(engine, 1.0)
    _gain_revive(engine, 0.5)
    assert _kill(engine).hp == 1000                          # 第一份 100%
    assert _kill(engine).hp == 500                           # 第二份 50%
    events = _revive_consumed_events(engine)
    assert [(event["hp_rate"], event["remaining"]) for event in events] == [(1.0, 1), (0.5, 0)]
    assert [event["unit"] for event in events] == ["0:1", "0:1"]


def test_revive_instance_consumption_event_7545_real_text():
    """7545 真实天命（开战 50%）+ 后续 100%：事件记下实际消耗的那一份与剩余份数。"""
    for rule, first_hp, first_rate in (("earliest", 1782934, 0.5),
                                       ("highest", 3565869, 1.0)):
        unit, out = _assemble_legend(7545)
        assert out["clauses"] == [] and out["entries"] == []
        unit["panel"]["生命"] = 3565869
        engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)], rules={"revive_pick": rule})
        engine.begin()
        _gain_revive(engine, 1.0, uid="0:7545")
        assert _kill(engine, uid="0:7545").hp == first_hp    # 复生数值与改动前逐位相同
        events = _revive_consumed_events(engine)
        assert len(events) == 1
        assert events[0]["unit"] == "0:7545"
        assert events[0]["hp_rate"] == first_rate
        assert events[0]["remaining"] == 1


def test_luck_revive_does_not_emit_revive_instance_event():
    """气运纵横复活不是[死亡复生]的份，不产生「复生份消耗」事件。"""
    engine = _revive_engine()
    engine.units["0:1"].panel["暴击率"] = 0.3
    engine.add_status("0:1", Status("气运纵横", "测试", tags=("正面",)), "测试")
    target = _kill(engine)
    assert target.alive and target.hp == 450                 # 45% × 1000
    assert [item["source"] for item in engine.log if item.get("type") == "复生"] == ["气运纵横"]
    assert _revive_consumed_events(engine) == []


def test_revive_real_text_7545_coexists_with_later_instance():
    """7545 天命开战给一份 50%，之后（解神印记）再给 100%：两份并存，规则不同则第一次复生不同。"""
    for rule, first_hp in (("earliest", 1782934), ("highest", 3565869)):
        unit, out = _assemble_legend(7545)
        assert out["clauses"] == [] and out["entries"] == []
        unit["panel"]["生命"] = 3565869
        engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)],
                         rules={"revive_pick": rule})
        engine.begin()
        opened = engine.statuses.get_all("0:7545", "死亡复生")
        assert len(opened) == 1 and opened[0].params["hp_rate"] == 0.5
        _gain_revive(engine, 1.0, uid="0:7545")
        assert len(engine.statuses.get_all("0:7545", "死亡复生")) == 2
        assert _kill(engine, uid="0:7545").hp == first_hp


def test_revive_shared_pool_status_unaffected():
    """共享次数池的状态不受影响（按 shared_key 合并，不按份保存）。"""
    from aoqi_sim.status import Status
    engine = _revive_engine()
    engine.add_status("0:1", Status("莲座祝福", "测试", charges=2, shared_key="池A"), "测试")
    engine.add_status("0:1", Status("莲座祝福", "测试", charges=2, shared_key="池A"), "测试")
    statuses = engine.statuses.get_all("0:1", "莲座祝福")
    assert len(statuses) == 1 and statuses[0].charges == 4


# ---- E. 克隆体不继承本体专属能力，同种族战力比较排除伴生单位（T2）----

OWNER_ONLY_FIELDS = ("almighty", "summon", "book_effects", "book_race", "book_uid", "book_spec",
                     "form_skills", "psychic")


def _clone_source(race=7580):
    source = make_unit(1, 3, 0, race_id=race, base_race_id=race)
    source["skills"]["normal"]["clauses"] = ["出手前，获得[伤害提升·0%]"]
    source["plugins"] = ["继承:契约天命", "子句:7580:ultimate:1"]
    source.update({
        "almighty": {"hero": "基础效果：己阵精灵增加生命50000点"},
        "summon": {"uid": "1:900", "race_id": 7573},
        "book_effects": ["书灵官方原文"],
        "book_race": 7346, "book_uid": "1:800", "book_spec": {"uid": "1:800"},
        "form_skills": {"normal": {"id": 1, "multiplier": 1.0}},
        "psychic": {"skill_id": 807560, "spec": {}, "form": None},
    })
    return source


def _clone_owner(race=6777):
    return make_unit(0, 1, 4, race_id=race, base_race_id=race)


def test_clone_drops_owner_only_fields_and_keeps_skills():
    """克隆只复制普攻/超杀/天命：本体专属字段一个都不带，技能与技能子句照旧复制。"""
    from aoqi_sim.companion import companion_spec
    source = _clone_source()
    spec = companion_spec(_clone_owner(), "克隆", "0:1#克隆", 1, source_spec=source)
    for field in OWNER_ONLY_FIELDS:
        assert field not in spec, "克隆体不该带 %s" % field
    assert spec["skills"]["normal"]["clauses"] == ["出手前，获得[伤害提升·0%]"]
    assert spec["plugins"] == ["子句:7580:ultimate:1"]          # 「继承:」前缀照旧去掉
    assert spec["panel"] == _clone_owner()["panel"]             # 面板取持有者
    assert spec["relation"] == {"kind": "克隆", "owner": "0:1", "source": "1:3"}
    assert source["almighty"] and source["summon"]              # 不改入参


def test_clone_of_normal_spirit_unchanged():
    """克隆普通灵初（没有本体专属字段）时行为与改动前一致：技能/天命插件照旧复制。"""
    from aoqi_sim.companion import companion_spec
    source = _clone_source(race=7502)
    source.pop("almighty")
    source.pop("summon")
    spec = companion_spec(_clone_owner(), "克隆", "0:1#克隆", 1, source_spec=source)
    assert spec["skills"]["normal"]["clauses"] == ["出手前，获得[伤害提升·0%]"]
    assert spec["plugins"] == ["子句:7580:ultimate:1"]
    assert spec["race_id"] == 7502


def _dragon(team, fid, slot, with_summon=True):
    """带龙尊专属配置的终湮神：almighty（超级英雄/召唤/龙形态）+ 天觉模板。"""
    from aoqi_sim.carry_runtime import PSYCHIC_TEXT, SUMMON_TEXT
    unit = make_unit(team, fid, slot, race_id=7580, base_race_id=7580, tags=["龙尊"])
    unit["almighty"] = {"hero": "基础效果：己阵精灵增加生命50000点", "summon": SUMMON_TEXT,
                        "psychic": PSYCHIC_TEXT, "form": 7581}
    unit["form_skills"] = {"normal": {"id": 1, "multiplier": 1.0},
                           "ultimate": {"id": 2, "multiplier": 2.0}}
    if with_summon:
        unit["summon"] = make_unit(team, 900, 8, race_id=7573, base_race_id=7573)
    return unit


def _clone_engine():
    """左阵：以撒（格 0）+ 己方终湮神（格 8）；敌阵：终湮神（格 0，与以撒同横排、纵深最前）。"""
    isa = make_unit(0, 1, 0, race_id=6777, base_race_id=6777, power_max=100000)
    isa["plugins"] = ["精灵:6777:以撒"]
    return _engine([isa, _dragon(0, 2, 8), _dragon(1, 3, 0)])


def test_clone_engine_creates_one_clone_without_owner_abilities():
    """开战只生成 1 只克隆；克隆体没有 almighty/summon/psychic；天觉照常召唤到最大空格。"""
    engine = _clone_engine()
    engine.begin()
    clones = [u for u in engine.units.values()
              if (u.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 1
    clone = clones[0]
    assert clone.team == 0 and clone.slot == 1                  # 己阵最靠前的空位
    for field in OWNER_ONLY_FIELDS:
        assert field not in clone.spec, "克隆体不该带 %s" % field
    assert clone.spec["race_id"] == 7580 and clone.spec["skills"]
    summons = [u for u in engine.units.values() if u.team == 0
               and (u.spec.get("relation") or {}).get("kind") == "天觉契约"]
    assert len(summons) == 1 and summons[0].slot == 7           # 克隆占了 1 号格，天觉仍拿最大空格
    # 克隆体不会再自己召唤天觉（它的主人不是原持有者）
    assert all((u.spec.get("relation") or {}).get("owner") != clone.uid for u in engine.units.values())
    assert not any("天觉" in item["message"] and "克隆" in item["message"]
                   for item in engine.unsupported_list)


def test_top_power_same_race_excludes_companion_units():
    """同种族战力比较排除克隆/异灵/天觉契约：克隆体不会把本体挤下去再克隆一次。"""
    from aoqi_sim import plugins as plugins_mod
    real = make_unit(0, 1, 0, race_id=6777, base_race_id=6777, power_max=100)
    clone = make_unit(0, 2, 1, race_id=6777, base_race_id=6777, power_max=9999,
                      relation={"kind": "克隆", "owner": "0:1"})
    engine = _engine([real, clone, make_unit(1, 9, 0)])
    ctx = {"owner": engine.units["0:1"], "units": engine.units}
    assert plugins_mod.matches({"owner.top_power_same_race": True}, ctx) is True
    assert plugins_mod.matches({"owner.top_power_same_race": False}, dict(ctx, owner=engine.units["0:2"])) is True
    # 对照组：把克隆体改成普通单位（relation=None）后，比较结果反过来——说明排除才是本次改动的作用
    plain = make_unit(0, 3, 1, race_id=6777, base_race_id=6777, power_max=9999)
    engine2 = _engine([real, plain, make_unit(1, 9, 0)])
    ctx2 = {"owner": engine2.units["0:1"], "units": engine2.units}
    assert plugins_mod.matches({"owner.top_power_same_race": True}, ctx2) is False


# ---- F. 小修：龙尊权能提示、天觉/书灵配对噪音 ----

def _dragon_unit(fid, slot, power_max=None, team=0):
    unit = make_unit(team, fid, slot, race_id=7580, base_race_id=7580, tags=["龙尊"])
    if power_max is not None:
        unit["power_max"] = power_max
    return unit


def _dragon_messages(units):
    engine = _engine(units)
    engine.begin()
    return engine, [item["message"] for item in engine.unsupported_list]


def test_dragon_power_missing_warns_only_above_two():
    """3 只龙尊缺极限战斗力 → 提示「按全部持有处理」；2 只时两种口径结果相同，不提示。"""
    engine, messages = _dragon_messages([_dragon_unit(1, 0), _dragon_unit(2, 1), _dragon_unit(3, 2),
                                         make_unit(1, 9, 0)])
    assert "阵营 0 有 3 只龙尊但缺少极限战斗力，[龙尊权能] 按全部持有处理" in messages
    assert all(engine.statuses.has("0:%d" % fid, "龙尊权能") for fid in (1, 2, 3))
    _engine2, messages2 = _dragon_messages([_dragon_unit(1, 0), _dragon_unit(2, 1), make_unit(1, 9, 0)])
    assert not any("龙尊权能" in message for message in messages2)


def test_dragon_power_present_takes_top_two_without_warning():
    """全部有极限战斗力时只前 2 名持有，且不提示。"""
    engine, messages = _dragon_messages([_dragon_unit(1, 0, power_max=100),
                                         _dragon_unit(2, 1, power_max=300),
                                         _dragon_unit(3, 2, power_max=200), make_unit(1, 9, 0)])
    assert not any("龙尊权能" in message for message in messages)
    assert engine.statuses.has("0:2", "龙尊权能") and engine.statuses.has("0:3", "龙尊权能")
    assert not engine.statuses.has("0:1", "龙尊权能")


# 合成携带表：7580 → 7573 是「天觉召唤」（由引擎开战时创建）；900 → 950 不在表里
CARRY_ROWS = [{"type": "天觉召唤", "type_id": "8", "label": "唤梦之湮", "carriers": [7580],
               "carried": [7573], "carrier_bases": [7580], "carried_bases": [7573],
               "desc": "", "gimmick": ""}]


def test_formation_code_skips_engine_created_companion_warning():
    """含天觉召唤的阵型代码不再报「代码格 N 的本体 X 对应不上我方单位」。"""
    from aoqi_sim.inputs import _apply_formation_code
    src = {"dictionary": {}, "carry": CARRY_ROWS}
    decoded = {"ps": [{"p": 4, "r": 7580, "ar": 2, "a": {"p": 4, "r": 7573}}], "sc": {}}
    units = [make_unit(0, 104, 4, race_id=7580, base_race_id=7580)]
    warnings = []
    _apply_formation_code(src, "CODE", decoded, units, warnings, scene={}, team=0)
    assert warnings == []


def test_formation_code_keeps_warning_for_unpaired_contract():
    """其他真的配对不上的关联条目照旧报警告。"""
    from aoqi_sim.inputs import _apply_formation_code
    src = {"dictionary": {}, "carry": CARRY_ROWS}
    decoded = {"ps": [{"p": 4, "r": 900, "a": {"p": 8, "r": 950}}], "sc": {}}
    units = [make_unit(0, 104, 4, race_id=900, base_race_id=900)]
    warnings = []
    _apply_formation_code(src, "CODE", decoded, units, warnings, scene={}, team=0)
    assert "代码格 8 的本体 950 对应不上我方单位" in warnings


def test_formation_code_keeps_warning_for_main_spirit():
    """主精灵配对不上仍然报警告（只跳过天觉/书灵这两类关联条目）。"""
    from aoqi_sim.inputs import _apply_formation_code
    src = {"dictionary": {}, "carry": CARRY_ROWS}
    decoded = {"ps": [{"p": 4, "r": 900}], "sc": {}}
    warnings = []
    _apply_formation_code(src, "CODE", decoded, [], warnings, scene={}, team=0)
    assert "代码格 4 的本体 900 对应不上我方单位" in warnings





