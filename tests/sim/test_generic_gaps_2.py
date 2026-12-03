# -*- coding: utf-8 -*-
"""通用缺口第 2 批（规格 `docs/research/2026-10-20-通用缺口第2批实现规格.md`）的验收测试。

按规格 A → F 分段，每段对应一项实现。
"""
import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.plugins import load_dir
from tests.sim import generic_gaps_2_texts as texts
from tests.sim.simbuild import make_input, make_unit

ENTRY_PLUGINS = load_dir("plugins/entries")
ALL_PLUGINS = load_dir("plugins")
HANDLERS = load_handlers()

PSYCHIC_EFFECT = {"shield": {"rate": 0.3, "base": "max_hp"},
                  "revive": {"rate": 0.2, "base": "max_hp"},
                  "clear": ["无法回血", "疗愈衰减"], "form": True, "extra_turn": True}


def _psychic_spec(effect=None):
    return {"trigger": {"kind": "threshold", "n": 14}, "cap": 14,
            "effect": dict(effect or PSYCHIC_EFFECT), "rules": []}


def _ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


def _plugin(unit, pid):
    for item in unit["plugins"]:
        if isinstance(item, dict) and item.get("id") == pid:
            return item.get("plugin")
    return None


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or dict(ALL_PLUGINS), handlers=HANDLERS,
                    scene_handlers={})
    engine.halt_on_end = False
    return engine


def _extra_events(engine, kind="连击"):
    return [entry for entry in engine.log
            if entry.get("type") == "效果" and entry.get("effect") == "额外出手"
            and entry.get("kind") == kind]


# ---- B. 通灵灵盾和复活的基数按原文写的取 ----

def _psychic_unit(effect, race=9101, fid=104, slot=4):
    unit = make_unit(0, fid, slot, race_id=race, base_race_id=race, hp=1000)
    unit["psychic"] = {"skill_id": 89101, "spec": _psychic_spec(effect), "form": None}
    return unit


def _psychic_engine(unit):
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)],
                     active_psychic={"0": 89101, "1": None})
    engine.begin()
    return engine


@pytest.mark.parametrize("text,base,expected", [
    (texts.PSYCHIC_MAX_HP_TEXT, "max_hp", 300),
    (texts.DARK471_PSYCHIC_TEXT, "base_hp", 300),
])
def test_psychic_shield_uses_panel_hp_for_both_texts(text, base, expected):
    """两种写法都按面板生命计算灵盾（trial-28-c 战报证实）；解析出的 base 只作元数据。"""
    from aoqi_sim.psychic_runtime import psychic_gaps
    spec, _notes = psychic_gaps(text)
    assert spec["effect"]["shield"]["base"] == base
    unit = _psychic_unit(spec["effect"])
    engine = _psychic_engine(unit)
    engine.units[unit["uid"]].max_hp = 5000            # 开战生命上限与面板生命不同
    engine.trigger_psychic(0, unit["uid"], "测试")
    assert engine.units[unit["uid"]].shield == expected


@pytest.mark.parametrize("text,base,expected", [
    (texts.PSYCHIC_MAX_HP_TEXT, "max_hp", 200),
    (texts.DARK471_PSYCHIC_TEXT, "base_hp", 200),
])
def test_psychic_revive_uses_panel_hp_for_both_texts(text, base, expected):
    """复活（原句「若自身死亡，则改为恢复N%…」）同样按面板生命计算。"""
    from aoqi_sim.psychic_runtime import psychic_gaps
    spec, _notes = psychic_gaps(text)
    assert spec["effect"]["revive"]["base"] == base
    unit = _psychic_unit(spec["effect"])
    engine = _psychic_engine(unit)
    dead = engine.units[unit["uid"]]
    dead.max_hp = 5000
    dead.alive = False
    dead.hp = 0
    engine.trigger_psychic(0, unit["uid"], "测试")
    assert engine.units[unit["uid"]].alive
    assert engine.units[unit["uid"]].hp == expected


def test_psychic_effect_without_base_falls_back_to_panel_hp():
    """旧输入（解析结果没有 base）按面板生命处理，行为与改动前一致。"""
    effect = {"shield": {"rate": 0.3}, "revive": {"rate": 0.2},
              "clear": ["无法回血", "疗愈衰减"], "form": False, "extra_turn": True}
    unit = _psychic_unit(effect)
    engine = _psychic_engine(unit)
    engine.units[unit["uid"]].max_hp = 5000
    engine.trigger_psychic(0, unit["uid"], "测试")
    assert engine.units[unit["uid"]].shield == 300        # 30% × 面板 1000


# ---- A. 通灵形态技能的子句没有装配 ----

def _form_unit(form_ultimate_clause, form_id=29002, own_clauses=()):
    """合成通灵师：本体超杀 id 29001，通灵形态超杀 id 29002。"""
    unit = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
    unit["skills"] = {
        "normal": {"id": 19001, "multiplier": 1.0, "count": 1, "clauses": []},
        "ultimate": {"id": 29001, "multiplier": 2.0, "count": 1, "clauses": list(own_clauses)},
    }
    unit["psychic"] = {"skill_id": 89001, "spec": _psychic_spec(),
                       "form": {"race_id": 9002,
                                "normal": {"id": 19002, "multiplier": 1.0, "count": 1, "clauses": []},
                                "ultimate": {"id": form_id, "multiplier": 2.0, "count": 1,
                                             "clauses": [form_ultimate_clause]}}}
    return unit


def test_form_skill_clause_is_assembled_with_skill_id_condition():
    """通灵形态超杀的「出手后，获得[连击]」被翻译成只在这个技能号出手时触发的插件。"""
    unit = _form_unit("出手后，获得[连击]")
    out = assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    pid = "子句:9001:psychic_form:ultimate:1"
    assert pid in _ids(unit)
    plugin = _plugin(unit, pid)
    assert plugin["triggers"][0]["when"] == "出手结算后"
    assert plugin["triggers"][0]["if"] == {"actor.is_owner": True, "skill.id": 29002}
    assert out["clauses"] == [] and out["entries"] == []


def test_form_skill_clause_inactive_before_psychic_and_active_after():
    """通灵前用本体超杀出手不触发形态子句；通灵后换成形态技能出手才触发。"""
    unit = _form_unit("出手后，获得[连击]")
    assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    engine = _engine([unit, make_unit(1, 9, 0)], active_psychic={"0": 89001, "1": None})
    engine.begin()
    engine.execute(engine.units["0:104"], "ultimate",
                   engine.skill_for(engine.units["0:104"], "ultimate"), targets=["1:9"])
    assert _extra_events(engine) == []                     # 本体超杀（29001）不触发形态子句
    engine.trigger_psychic(0, "0:104", "测试")
    engine.pending_extra = []
    skill = engine.skill_for(engine.units["0:104"], "ultimate")
    assert skill["id"] == 29002
    engine.execute(engine.units["0:104"], "ultimate", skill, targets=["1:9"])
    assert len(_extra_events(engine)) == 1


def test_form_skill_untranslatable_clause_is_listed():
    """翻译不了的形态子句进未建模清单，并注明来源是通灵形态技能。

    第 4 批之后：原用例的「攻击目标与敌阵最后1位精灵」骨架已登记成 target_rule（G1-4），
    这句会翻译；改用仍未建模的「攻击目标及目标相邻的2位精灵，合计造成900%攻击伤害」（7618）。
    """
    clause = "攻击目标及目标相邻的2位精灵，合计造成900%攻击伤害"
    unit = _form_unit(clause)
    out = assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    assert out["clauses"] == ["通灵形态超杀：" + clause]
    assert not any(pid and "psychic_form" in pid for pid in _ids(unit) if isinstance(pid, str))


def test_identical_form_clause_is_not_attached_twice():
    """形态技能与本体同类技能子句逐字相同时只挂一份：形态出手也只结算一次。"""
    unit = _form_unit("出手后，获得[连击]", own_clauses=["出手后，获得[连击]"])
    out = assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    ids = _ids(unit)
    assert "子句:9001:ultimate:1" in ids
    assert not any(isinstance(pid, str) and "psychic_form" in pid for pid in ids)
    assert out["clauses"] == []
    # 本体超杀出手：触发一次
    engine = _engine([unit, make_unit(1, 9, 0)], active_psychic={"0": 89001, "1": None})
    engine.begin()
    engine.execute(engine.units["0:104"], "ultimate",
                   engine.skill_for(engine.units["0:104"], "ultimate"), targets=["1:9"])
    assert len(_extra_events(engine)) == 1
    # 通灵后用形态超杀出手：本体那条插件按技能类别触发，一次出手仍只结算一次
    engine.pending_extra = []
    engine.trigger_psychic(0, "0:104", "测试")
    engine.execute(engine.units["0:104"], "ultimate",
                   engine.skill_for(engine.units["0:104"], "ultimate"), targets=["1:9"])
    assert len(_extra_events(engine)) == 2                 # 两次出手各一次，不是三次


def test_own_clause_differs_from_form_only_fires_for_own_skill():
    """本体与形态子句原文不同：本体子句只认本体技能号，形态出手时不误触发（第 2 批验收 §三）。"""
    unit = _form_unit("出手后，获得1次[连携]", own_clauses=["出手后，获得[连击]"])
    assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    own = _plugin(unit, "子句:9001:ultimate:1")
    assert own["triggers"][0]["if"].get("skill.id") == 29001
    engine = _engine([unit, make_unit(1, 9, 0)], active_psychic={"0": 89001, "1": None})
    engine.begin()
    engine.trigger_psychic(0, "0:104", "测试")
    engine.pending_extra = []
    skill = engine.skill_for(engine.units["0:104"], "ultimate")
    assert skill["id"] == 29002
    engine.execute(engine.units["0:104"], "ultimate", skill, targets=["1:9"])
    assert _extra_events(engine, "连击") == []             # 本体子句（连击）没有在形态出手时触发


def test_form_skill_in_skill_book_is_not_translated_twice():
    """战报用过的形态技能已在技能簿里：只由技能簿翻译，不再出现 psychic_form 插件。"""
    unit = _form_unit("出手后，获得[连击]")
    unit["skill_book"] = {"29002": {"id": 29002, "kind_hint": "ultimate", "multiplier": 2.0, "count": 1,
                                    "clauses": ["出手后，获得[连击]"]}}
    assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    ids = [pid for pid in _ids(unit) if isinstance(pid, str)]
    assert not any("psychic_form" in pid for pid in ids)
    engine = _engine([unit, make_unit(1, 9, 0)], active_psychic={"0": 89001, "1": None})
    engine.begin()
    engine.trigger_psychic(0, "0:104", "测试")
    engine.pending_extra = []
    skill = engine.skill_for(engine.units["0:104"], "ultimate")
    engine.execute(engine.units["0:104"], "ultimate", skill, targets=["1:9"])
    assert len(_extra_events(engine)) == 1                 # 一次出手只结算一次


def test_kunwu_real_text_form_skill_assembled():
    """7560 昆吾真实原文：通灵形态技能「出手后，获得[连击]」装配成带 skill.id 的插件。"""
    unit = texts.kunwu_unit()
    unit["psychic"]["spec"] = _psychic_spec()
    out = assemble_unit(unit, texts.KW560_LEGEND, set(ENTRY_PLUGINS), set(HANDLERS))
    ids = _ids(unit)
    for kind, skill_id in zip(("normal", "ultimate"), texts.KW560_FORM_SKILL_IDS):
        pid = "子句:7560:psychic_form:%s:1" % kind
        assert pid in ids
        plugin = _plugin(unit, pid)
        assert plugin["triggers"][0]["if"]["skill.id"] == skill_id
    assert out["clauses"] == [] and out["entries"] == []


def test_kunwu_real_text_form_skill_triggers_after_psychic():
    """7560 真实原文 + 807560 通灵技：通灵后用形态超杀出手获得[连击]。"""
    unit = texts.kunwu_unit()
    unit["psychic"]["spec"] = _psychic_spec()
    assemble_unit(unit, texts.KW560_LEGEND, set(ENTRY_PLUGINS), set(HANDLERS))
    engine = _engine([unit, make_unit(1, 9, 0)],
                     active_psychic={"0": texts.KW560_PSYCHIC_SKILL, "1": None})
    engine.begin()
    engine.execute(engine.units["0:104"], "ultimate",
                   engine.skill_for(engine.units["0:104"], "ultimate"), targets=["1:9"])
    assert _extra_events(engine) == []
    engine.trigger_psychic(0, "0:104", "测试")
    engine.execute(engine.units["0:104"], "ultimate",
                   engine.skill_for(engine.units["0:104"], "ultimate"), targets=["1:9"])
    assert len(_extra_events(engine)) == 1


# ---- C. owner.transformed 改成在出手开始时取快照 ----

def _inline(pid, triggers):
    return {"id": pid, "plugin": {"id": pid, "name": "测试插件", "status": "待验证",
                                  "source": {"kind": "测试"}, "triggers": triggers}}


def _transform_engine():
    """主人超杀 → 同一次「出手结算后」里先挂[变身契约]，随后一条 owner.transformed 的出手后触发器。"""
    contract = make_unit(0, 200, 5, race_id=9003, base_race_id=9003,
                         relation={"kind": "契约", "owner": "0:104"})
    contract["skills"]["ultimate"] = {"id": 29003, "multiplier": 2.0, "count": 1, "clauses": []}
    main = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
    main["skills"]["ultimate"] = {"id": 29001, "multiplier": 2.0, "count": 1, "clauses": []}
    main["plugins"] = [
        _inline("测试:挂变身契约", [{"when": "出手结算后",
                                     "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
                                     "target": "自身",
                                     "do": [{"effect": "加状态", "name": "变身契约"}]}]),
        _inline("测试:契约出手后", [{"when": "出手结算后",
                                     "if": {"actor.is_owner": True, "skill.kind": "ultimate",
                                            "owner.transformed": True},
                                     "target": "自身",
                                     "do": [{"effect": "额外出手", "kind": "连击"}]}]),
    ]
    return _engine([main, contract, make_unit(1, 9, 0)], handlers={})


def test_owner_transformed_uses_snapshot_at_action_start():
    """超杀后钩子里刚挂上的[变身契约]不算本次已变身；下一次以契约身份出手才触发。"""
    engine = _transform_engine()
    engine.begin()
    main = engine.units["0:104"]
    engine.execute(main, "ultimate", engine.skill_for(main, "ultimate"), targets=["1:9"])
    assert engine.statuses.has("0:104", "变身契约")     # 钩子里确实挂上了
    assert _extra_events(engine) == []                  # 但本次未变身：契约的出手后子句不触发
    engine.pending_extra = []
    contract_skill = engine.skill_for(main, "ultimate")
    assert contract_skill["id"] == 29003                # 这次用的是契约精灵的技能
    engine.execute(main, "ultimate", contract_skill, targets=["1:9"])
    assert len(_extra_events(engine)) == 1


def test_owner_transformed_still_reads_live_status_outside_action():
    """没有出手上下文（大回合开始等时机）仍读实时状态：[龙形态] 在快照之外照旧算已变身。"""
    from aoqi_sim.status import Status
    unit = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
    unit["plugins"] = [
        _inline("测试:回合开始标记", [{"when": "大回合开始",
                                       "if": {"owner.transformed": True}, "target": "自身",
                                       "do": [{"effect": "加状态", "name": "测试标记"}]}]),
    ]
    engine = _engine([unit, make_unit(1, 9, 0)], handlers={})
    engine.begin()
    engine.add_status("0:104", Status("龙形态", "测试"), "测试")
    engine.fire("大回合开始")
    assert engine.statuses.has("0:104", "测试标记")


def test_owner_transformed_live_branch_follows_transformed_statuses():
    """无出手上下文时，实时分支按 status.TRANSFORMED_STATUSES 认全部 5 种形态（Wave12-B1）。

    变异思路：把 `actual` 改回旧的「只查 [变身契约] + [龙形态]」，本测试对
    [圣剑形态]/[圣盾形态]/[变身] 三项立刻红。
    """
    from aoqi_sim.status import TRANSFORMED_STATUSES, Status
    for name in TRANSFORMED_STATUSES:
        unit = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
        unit["plugins"] = [
            _inline("测试:回合开始标记", [{"when": "大回合开始",
                                           "if": {"owner.transformed": True}, "target": "自身",
                                           "do": [{"effect": "加状态", "name": "测试标记"}]}]),
        ]
        engine = _engine([unit, make_unit(1, 9, 0)], handlers={})
        engine.begin()
        engine.add_status("0:104", Status(name, "测试"), "测试")
        engine.fire("大回合开始")
        assert engine.statuses.has("0:104", "测试标记"), "形态 %s 未被 owner.transformed 实时分支识别" % name


def test_owner_transformed_live_branch_false_without_any_form():
    """没有任何形态状态时，实时分支为 False（名单之外不误判）。"""
    unit = make_unit(0, 104, 4, race_id=9001, base_race_id=9001)
    unit["plugins"] = [
        _inline("测试:回合开始标记", [{"when": "大回合开始",
                                       "if": {"owner.transformed": True}, "target": "自身",
                                       "do": [{"effect": "加状态", "name": "测试标记"}]}]),
    ]
    engine = _engine([unit, make_unit(1, 9, 0)], handlers={})
    engine.begin()
    engine.fire("大回合开始")
    assert not engine.statuses.has("0:104", "测试标记")


# ---- D. 「获得[灵力枷锁]后」不能放宽成任何无法行动 ----

def _status_engine(unit):
    return _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)], handlers={})


def test_incapacitated_gain_clause_only_fires_for_named_status():
    """「获得[灵力枷锁]后，获得1次[连携]」：获得[无法行动]不触发，获得[灵力枷锁]触发。"""
    from aoqi_sim.status import Status
    unit = make_unit(0, 104, 4, race_id=9201, base_race_id=9201)
    out = assemble_unit(unit, "获得[灵力枷锁]后，获得1次[连携]", set(ENTRY_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    engine = _status_engine(unit)
    engine.begin()
    engine.add_status("0:104", Status("无法行动", "测试"), "测试")
    assert not engine.statuses.has("0:104", "待发连携")
    engine.add_status("0:104", Status("灵力枷锁", "测试"), "测试")
    assert engine.statuses.has("0:104", "待发连携")


def test_recover_or_lock_clause_filters_lock_status():
    """组合写法「恢复生命值后或获得[灵力枷锁]后」：两个时机都在，获得[无法行动]不触发。"""
    from aoqi_sim.status import Status
    unit = make_unit(0, 104, 4, race_id=9202, base_race_id=9202)
    out = assemble_unit(unit, "恢复生命值后或获得[灵力枷锁]后，获得1次[连携]", set(ENTRY_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    triggers = _plugin(unit, "子句:9202:legend:1")["triggers"]
    assert [trigger["when"] for trigger in triggers] == ["回血后", "获得无法行动"]
    assert triggers[1]["if"]["event.status"] == "灵力枷锁"
    engine = _status_engine(unit)
    engine.begin()
    engine.add_status("0:104", Status("无法行动", "测试"), "测试")
    assert not engine.statuses.has("0:104", "待发连携")
    engine.add_status("0:104", Status("灵力枷锁", "测试"), "测试")
    assert engine.statuses.has("0:104", "待发连携")
    engine.consume_status("0:104", "待发连携", "测试")
    engine.units["0:104"].hp = 500                     # 生命实际增加才触发「回血后」
    engine.heal("0:104", 100, "测试")
    assert engine.statuses.has("0:104", "待发连携")


def test_6874_real_text_lock_trigger_carries_status_name():
    """6874 真实天命：拆出的「获得无法行动」触发器带 event.status=灵力枷锁，[无法行动]不触发。"""
    from aoqi_sim.status import Status
    unit = make_unit(0, 104, 4, race_id=texts.NY874, base_race_id=texts.NY874)
    out = assemble_unit(unit, texts.NY874_LEGEND, set(ENTRY_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    pid = "子句:%d:legend:4" % texts.NY874
    triggers = _plugin(unit, pid)["triggers"]
    lock = [trigger for trigger in triggers if trigger["when"] == "获得无法行动"]
    assert len(lock) == 1 and lock[0]["if"]["event.status"] == "灵力枷锁"
    engine = _status_engine(unit)
    engine.begin()
    engine.add_status("0:104", Status("无法行动", "测试"), "测试")
    assert not engine.statuses.has("0:104", "待发连携")
    engine.add_status("0:104", Status("灵力枷锁", "测试"), "测试")
    assert engine.statuses.has("0:104", "待发连携")


# ---- E. 两只灵初现在建不出战斗输入 ----

def test_target_rule_kinds_cover_rules_and_parse_skill():
    """E1：rules/target.py 实现的 kind 必须都在输入校验白名单里；parse_skill 产出的 kind 也在。"""
    from aoqi_sim import model
    from aoqi_sim.rules import target
    from aoqi_sim.skills import parse_skill
    assert set(target.IMPLEMENTED_KINDS) <= set(model.TARGET_RULE_KINDS)
    for text in ("攻击目标所在横排最后1位精灵，造成100%攻击伤害",
                 "攻击敌阵最后1位精灵，造成100%攻击伤害",
                 "攻击各横排最靠前的敌人，造成100%攻击伤害",
                 "攻击敌阵极限战斗力最高1位精灵，造成100%攻击伤害",
                 "攻击敌阵极限战斗力最低的2位精灵，造成100%伤害",
                 "攻击目标身后且相邻1位精灵，造成100%攻击伤害",
                 "优先攻击属性克制的1位精灵，造成100%攻击伤害",
                 "优先攻击带有隐身状态的精灵，造成100%攻击伤害",
                 "攻击1横排2位精灵，造成100%攻击伤害",
                 "攻击1纵列精灵，造成100%攻击伤害",
                 "攻击生命值最少的2位存活精灵，造成100%攻击伤害",
                 "优先攻击1位可以行动的精灵，造成100%攻击伤害",
                 "辅助己阵所有精灵"):
        rule = (parse_skill(text)["attack"] or {}).get("target_rule")
        if rule is not None:
            assert rule["kind"] in model.TARGET_RULE_KINDS
    assert "优先状态" in model.TARGET_RULE_KINDS
    assert "敌阵最后" in model.TARGET_RULE_KINDS


def test_7056_target_rule_passes_input_validation():
    """E1：7056 普攻/超杀的 target_rule.kind =「敌阵最后」能通过战斗输入校验。"""
    from aoqi_sim import model
    unit = texts.real_unit(texts.YAO056, slot=4)
    out = assemble_unit(unit, texts.YAO056_LEGEND, set(ENTRY_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    assert unit["skills"]["normal"]["target_rule"]["kind"] == "敌阵最后"
    assert unit["skills"]["ultimate"]["target_rule"]["kind"] == "敌阵最后"
    normalized, _warnings = model.normalize_input(make_input([unit, make_unit(1, 9, 0)]))
    assert normalized["units"][0]["skills"]["normal"]["target_rule"]["kind"] == "敌阵最后"


def test_7217_sacred_seed_caster_filled_when_status_granted():
    """E2：[圣庭之种]的 caster 在发放时填入（发放者），不再因缺参数建不出战斗输入。"""
    main = texts.real_unit(texts.KYA217, slot=4)
    out = assemble_unit(main, texts.KYA217_LEGEND, set(ENTRY_PLUGINS), set(HANDLERS))
    assert out["clauses"] == [] and out["entries"] == []
    assert "词条:圣庭之种" in _ids(main)
    ally = make_unit(0, 1, 1, race_id=9005, base_race_id=9005, hp=10 ** 8, job="21")
    engine = _engine([main, ally, make_unit(1, 9, 0, hp=10 ** 9)], handlers={})
    engine.begin()                                    # 静态绑定缺 caster 时不再抛 InputError
    assert any("圣庭之种" in warning and "获得状态时绑定" in warning for warning in engine.warnings)
    engine.execute(engine.units["0:7217"], "ultimate",
                   engine.skill_for(engine.units["0:7217"], "ultimate"), targets=["1:9"])
    assert engine.statuses.has("0:1", "圣庭之种")      # 同横排最前的神速精灵获得[圣庭之种]
    # 获得者在自己的首次出手结算后结算：效果来源（7217）存活 → 获得 1 次[连携]，同一次出手后即转为
    # 排队的额外出手（Engine._trigger_links；直接调 execute 不会执行队列，检查 pending_extra）
    engine.execute(engine.units["0:1"], "normal",
                   engine.skill_for(engine.units["0:1"], "normal"), targets=["1:9"])
    assert ("0:7217", "连携") in engine.pending_extra
    assert not engine.statuses.has("0:1", "圣庭之种")


# ---- E（续）：真实资源下 178 只全部能建出战斗输入，预览与实战开战生命一致 ----

def _offline_conf():
    from tests.client import test_fifth_review_config as conf
    return conf


@pytest.mark.skipif(_offline_conf().CACHE is None, reason=_offline_conf().CACHE_REASON)
def test_check_initial_hp_all_178_consistent_with_offline_cache():
    """E：离线缓存下全部灵初本体都能构建，预览与实战开战生命一致，3 个核对数通过。"""
    import os

    from aoqi_client.lingchu import is_lingchu_main, load_overrides
    from aoqi_sim.plugins import load_dir
    from aoqi_sim.sources import KEYS, load_sources
    from tools.check_initial_hp import check_hard, check_one

    conf = _offline_conf()
    files = {}
    import glob
    from aoqi_client.resources import NEEDED
    for key, path in NEEDED.items():
        found = glob.glob(os.path.join(conf.PLAY, *path.split("/")) + "~*.swf")
        with open(conf._newest(found), "rb") as stream:
            files[key] = stream.read()
    src = load_sources(files)
    plugins = load_dir("plugins")
    handlers = load_handlers()
    recipes = (src.get("ideals") or {}).get("PET_CONFIGS") or {}
    races = sorted(int(race) for race, pet in (src.get("dictionary") or {}).items()
                   if isinstance(pet, dict) and is_lingchu_main(pet) and str(race).isdigit())
    assert len(races) == 178
    rows = [check_one(src, plugins, handlers, race) for race in races
            if str(race) in recipes]
    assert len(rows) == 178
    unbuilt = [row for row in rows if row["status"] != "一致"]
    assert unbuilt == [], unbuilt[:5]
    hard = check_hard(src, plugins, handlers)
    assert all(row["ok"] for row in hard), hard





# ---- F. 可审计性：让问题不再静默 ----

def test_reversed_psychic_effect_is_parsed():
    """F4：倒装写法（806254/806248）解析出解除列表、恢复满血、形态/立即出手与两条变身收集规则；
    死亡时「恢复满血」是否复活仍未建模（2026-11-02 t5 起两条变身收集规则已建模）。"""
    from aoqi_sim.psychic_runtime import psychic_gaps
    for skill_id, text in sorted(texts.REVERSED_PSYCHIC_TEXTS.items()):
        spec, notes = psychic_gaps(text)
        assert spec is not None and spec["trigger"] == {"kind": "threshold", "n": 10}
        effect = spec["effect"]
        assert effect["heal"] == {"rate": 1.0, "base": "max_hp"}
        assert effect["shield"]["rate"] == 0.0 and effect["revive"]["rate"] == 0.0
        assert effect["clear"] == ["无法回血", "疗愈衰减"]
        assert effect["clear_tags"] == [["初级", "负面"], ["控制"]]
        assert effect["form"] is True and effect["extra_turn"] is True
        assert spec["rules"] == [{"type": "首次死亡", "n": 2},
                                 {"type": "变身后", "n": 3},
                                 {"type": "变身状态出手受击", "action": 2, "hit": 1}]
        joined = "\n".join(notes)
        assert "恢复满血" in joined and "死亡" in joined          # 死亡时是否复活：未建模
        assert "变身后" not in joined and "变身状态" not in joined  # 两条收集规则已建模


def test_reversed_psychic_heals_full_and_clears_tagged_statuses():
    """F4 运行时：「恢复满血」回满、按标签组解除、无关增益保留。"""
    from aoqi_sim.psychic_runtime import psychic_gaps
    from aoqi_sim.status import Status
    spec, _notes = psychic_gaps(texts.REVERSED_PSYCHIC_TEXTS[806254])
    unit = make_unit(0, 104, 4, race_id=9301, base_race_id=9301, hp=1000)
    unit["psychic"] = {"skill_id": 806254, "spec": spec, "form": None}
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)], active_psychic={"0": 806254, "1": None})
    engine.begin()
    engine.add_status("0:104", Status("某初级负面", "测试", tags=("初级", "负面")), "测试")
    engine.add_status("0:104", Status("某控制", "测试", tags=("控制",)), "测试")
    engine.add_status("0:104", Status("无关增益", "测试", tags=("正面",)), "测试")
    engine.units["0:104"].hp = 400
    engine.trigger_psychic(0, "0:104", "测试")
    assert engine.units["0:104"].hp == engine.units["0:104"].max_hp == 1000
    assert not engine.statuses.has("0:104", "某初级负面")
    assert not engine.statuses.has("0:104", "某控制")
    assert engine.statuses.has("0:104", "无关增益")


def test_reversed_psychic_dead_case_reports_once():
    """F4：通灵师已死亡时「恢复满血」不复活、按同一提示只报一次。"""
    from aoqi_sim.psychic_runtime import psychic_gaps
    spec, _notes = psychic_gaps(texts.REVERSED_PSYCHIC_TEXTS[806248])
    unit = make_unit(0, 104, 4, race_id=9302, base_race_id=9302, hp=1000)
    unit["psychic"] = {"skill_id": 806248, "spec": spec, "form": None}
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 9)], active_psychic={"0": 806248, "1": None})
    engine.begin()
    dead = engine.units["0:104"]
    dead.alive, dead.hp = False, 0
    engine.trigger_psychic(0, "0:104", "测试")
    engine.trigger_psychic(0, "0:104", "测试")
    assert not engine.units["0:104"].alive
    messages = [item["message"] for item in engine.unsupported_list if "恢复满血" in item["message"]]
    assert len(messages) == 1


# ---- F3. 按极限战斗力选目标缺 power_max 时一定给提示 ----

def _power_hint_messages(engine):
    return [item["message"] for item in engine.unsupported_list
            if "按极限战斗力选目标时候选缺少极限战斗力" in item["message"]]


def test_pick_target_power_rule_reports_unified_hint_once():
    """F3：战力最高/最低的候选全部缺 power_max → 统一提示一次，选人退回默认规则。"""
    attacker = make_unit(0, 1, 0, speed=10000)
    attacker["skills"]["normal"]["target_rule"] = {"kind": "战力最高"}
    enemies = [make_unit(1, 2, 0, hp=100000), make_unit(1, 3, 1, hp=100000)]
    result = Engine(make_input([attacker] + enemies, max_rounds=1), {}).run()
    messages = [item["message"] for item in result["unsupported"]
                if "按极限战斗力选目标时候选缺少极限战斗力" in item["message"]]
    assert len(messages) == 1
    hit = next(event for event in result["log"] if event["type"] == "伤害")
    assert hit["target"] == "1:2"                      # 按格子顺序（1:2 是 slot 0）
    assert len(messages) == 1


def test_pick_target_power_rule_keeps_partial_missing_message():
    """F3：只有部分候选缺 power_max 时保持原提示（不改成统一提示）。

    E 系列 10-21 之后：已知战力 ≤ 白板固定值 14186 时改走白板阈值规则，所以这里把已知战力放到
    白板固定值之上，保持本用例验证的「部分缺战力退回并提示」口径。
    """
    attacker = make_unit(0, 1, 0, speed=10000)
    attacker["skills"]["normal"]["target_rule"] = {"kind": "战力最高"}
    enemies = [make_unit(1, 2, 0, hp=100000, power_max=10 ** 8), make_unit(1, 3, 1, hp=100000)]
    result = Engine(make_input([attacker] + enemies, max_rounds=1), {}).run()
    messages = [item["message"] for item in result["unsupported"]]
    assert any("技能 101 的选目标规则需要极限战斗力" in message for message in messages)
    assert not any("按极限战斗力选目标时候选缺少极限战斗力" in message for message in messages)


def _select_ctx(engine, owner=None):
    return {"team": 0, "owner": owner or engine.units["0:1"], "actor": engine.units["0:1"],
            "params": {}, "engine": engine}


@pytest.mark.parametrize("selector,team", [
    ("敌阵存活极限战斗力最低1位", 1),
    ("敌阵存活极限战斗力最高1位", 1),
    ("己阵其他存活极限战斗力最高1位", 0),
    ("己阵优先神攻极限战斗力最高1位", 0),
    ("敌阵极限战斗力最高神攻或神速优先", 1),
])
def test_select_power_paths_report_hint_when_all_missing(selector, team):
    """F3：plugins.select 里按极限战斗力排序的路径，候选全部缺 power_max 时统一提示。"""
    from aoqi_sim.plugins import select
    owner = make_unit(0, 1, 4, race_id=9001, base_race_id=9001)
    mates = [make_unit(0, 2, 1, job="21"), make_unit(0, 3, 7, job="22")]
    foes = [make_unit(1, 9, 0, job="21"), make_unit(1, 8, 1, job="22")]
    engine = _engine([owner] + mates + foes, handlers={})
    ctx = _select_ctx(engine, owner=engine.units["0:1"])
    first = select(selector, {}, ctx, engine.units)
    second = select(selector, {}, ctx, engine.units)
    messages = _power_hint_messages(engine)
    assert len(messages) == 1, messages                 # 同一场同一条只写一次
    assert first == second                             # 选人结果不变（仍按原规则/按 0 计）


def test_select_power_paths_silent_when_power_present():
    """F3：候选有极限战斗力时不提示。"""
    from aoqi_sim.plugins import select
    owner = make_unit(0, 1, 4, race_id=9001, base_race_id=9001)
    mate = make_unit(0, 2, 1, power_max=500)
    foe = make_unit(1, 9, 0, power_max=300)
    engine = _engine([owner, mate, foe], handlers={})
    ctx = _select_ctx(engine, owner=engine.units["0:1"])
    assert select("敌阵存活极限战斗力最高1位", {}, ctx, engine.units) == ["1:9"]
    assert select("己阵其他存活极限战斗力最低1位", {}, ctx, engine.units) == ["0:2"]
    assert _power_hint_messages(engine) == []



# ---- F1. 处理器覆盖审计 ----

def _spirit(race, legend="", normal="攻击1位精灵，造成200%攻击伤害", ultimate="攻击1位精灵，造成200%攻击伤害",
            name=None, almighty=None):
    item = {"race_id": race, "name": name or "精灵%d" % race, "quality": "SS",
            "skills": [{"category": "普通技", "desc": normal},
                       {"category": "超杀技", "desc": ultimate},
                       {"category": "神运技", "desc": legend}]}
    return item


def test_handler_unaudited_lists_untranslated_legend_clauses():
    """F1：有处理器的单位，既没被处理器覆盖、也没被翻译的可执行天命子句进审计清单。"""
    from aoqi_sim.lingchu_status import lingchu_status, spirit_status, status_text
    item = _spirit(8001, legend="1.拥有[灵初被动]；\n2.进入战斗时，获得[测试领域]；\n3.出手后，获得50点气势")
    report = lingchu_status({"spirits": [item]}, {"词条:灵初被动"}, {8001}, {})
    assert report["states"] == {"已覆盖": 1, "部分": 0, "未建模": 0}   # 审计不改变建模状态口径
    row = report["handler_unaudited"][0]
    assert row["race_id"] == 8001 and row["clauses"] == ["进入战斗时，获得[测试领域]", "出手后，获得50点气势"]
    text = status_text(report)
    assert "处理器覆盖未审计" in text
    assert "未审计：进入战斗时，获得[测试领域]" in text
    # 单个单位接口：只在 audit_handlers=True 时带 handler_unaudited 字段
    plain = spirit_status(item, {"词条:灵初被动"}, {8001}, {})
    assert "handler_unaudited" not in plain
    audited = spirit_status(item, {"词条:灵初被动"}, {8001}, {}, audit_handlers=True)
    assert audited["handler_unaudited"] == ["进入战斗时，获得[测试领域]", "出手后，获得50点气势"]


def test_handler_unaudited_skips_covered_and_engine_clauses():
    """F1：处理器声明覆盖的、引擎自己实现的子句不再进审计清单。"""
    from aoqi_sim import handlers as handlers_mod
    from aoqi_sim.lingchu_status import spirit_status
    mod = type("合成处理器", (), {"RACE_IDS": (8002,),
                                  "HANDLER_COVERED_CLAUSES": ("进入战斗时，携同1位神使进入战斗",)})()
    registry = {8002: mod}
    item = _spirit(8002, legend="进入战斗时，携同1位神使进入战斗；若携带契约精灵，则在进入战斗时召唤契约精灵；出手后，获得50点气势")
    result = spirit_status(item, set(), set(registry), {}, audit_handlers=True)
    assert result["handler_unaudited"] == ["出手后，获得50点气势"]


# ---- F2. coverage 统计龙尊专属技能 ----

def _almighty_meta(form=7581, summon=None, psychic=None, hero="基础效果：己阵精灵增加生命50000点"):
    from aoqi_sim.carry_runtime import PSYCHIC_TEXT, SUMMON_TEXT
    return {"hero": hero, "summon": summon if summon is not None else SUMMON_TEXT,
            "psychic": psychic if psychic is not None else PSYCHIC_TEXT, "form": form}


def test_almighty_support_items_per_category():
    """F2：龙尊专属技能四类逐句给出支持状态（与运行时同一套原文识别）。"""
    from aoqi_sim.carry_runtime import almighty_item_support
    item = almighty_item_support(_almighty_meta())
    assert item["available"] is True
    assert {row["key"]: row["supported"] for row in item["items"]} == {
        "hero": True, "summon": True, "psychic": True, "form": True}
    broken = almighty_item_support(_almighty_meta(hero="无法识别的超级英雄技", summon="别的召唤原文", form=0))
    assert {row["key"]: row["supported"] for row in broken["items"]} == {
        "hero": False, "summon": False, "psychic": True, "form": False}
    assert all(row["reason"] for row in broken["items"] if not row["supported"])


def test_lingchu_status_almighty_column_is_separate():
    """F2：coverage 的龙尊专属技能单独一栏，不改总体建模状态。"""
    from aoqi_sim.lingchu_status import lingchu_status, status_text
    item = _spirit(8003, legend="1.拥有[灵初被动]", name="合成龙尊")
    report = lingchu_status({"spirits": [item]}, {"词条:灵初被动"}, {}, {},
                            almighty={"8003": _almighty_meta()})
    assert report["states"] == {"已覆盖": 1, "部分": 0, "未建模": 0}
    row = report["almighty"][0]
    assert row["race_id"] == 8003 and row["almighty_race_id"] == "8003"
    assert [item["label"] for item in row["items"]] == ["超级英雄技", "召唤技", "通灵技", "龙形态配置"]
    text = status_text(report)
    assert "龙尊专属技能（单独统计，不改总体建模状态）" in text
    assert "汇总：超级英雄技 已覆盖 1 只、未覆盖 0 只" in text
    # 没有 almighty 表时不出现这一栏
    plain = lingchu_status({"spirits": [item]}, {"词条:灵初被动"}, {}, {})
    assert "almighty" not in plain and "龙尊专属技能" not in status_text(plain)


# ---- F5. 灵初被动 note 更新 ----

def test_lingchu_passive_note_matches_current_state():
    """F5（2026-11-08 定案）：note 写明「攻击不加气势已由引擎实现」、毁灭不属于「非直接伤害」族
    （A，e1-a/e1-b），且「非直接伤害归零」按主人定案不做——不再写「待 E1 确认 / 未建模」。"""
    import json
    import os
    plugin_path = os.path.join("plugins", "entries", "灵初被动.json")
    with open(plugin_path, encoding="utf-8-sig") as stream:
        note = json.load(stream)["note"]
    assert "攻击不加气势" in note and "已由引擎实现" in note
    assert "非直接伤害" in note and "毁灭伤害不属于" in note
    assert "e1-a/e1-b" in note
    assert "2026-11-08" in note and "不做" in note
    assert "待确认" not in note and "仍未建模" not in note
    assert "攻击不加气势尚未建模" not in note

