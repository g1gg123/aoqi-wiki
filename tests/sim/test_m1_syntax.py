# -*- coding: utf-8 -*-
"""M1（F1-F10）通用句式与选择器：解析 / 翻译 / 校验层测试（合成数据）。

覆盖 F1 各横排最前合计攻击、F2 恢复其与龙尊通灵技两种原文、F4 携带契约无时机句、
F5 吸收省敌阵、F6 敌阵随机存活、F7 前N个己阵完整回合与额外获得配对、
F8 契约含死亡精灵、F9 同纵列最低生命、F10 的 6761/7210/7261 新句式、
7698 状态与可叠加回合数、7700 纵列条件与概率/成功额度。
"""
import pytest

from aoqi_sim import carry_runtime
from aoqi_sim.clauses import (_COLUMN_LOWEST_HEAL, _CONTRACT_LOW_HEAL, _HEAL,
                              _PSYCHIC_SOUL_ABSORB, _ROW_RATIO_HEAL, translate_partial)
from aoqi_sim.mods import CAPS, STATUS_MODS, status_mods
from aoqi_sim.plugins import CONDITIONS, is_registered_selector, load_plugin, select
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status, StatusBook
from tests.sim.simbuild import make_input, make_unit


def _plugin(clause, source, plugin_id="m1.test"):
    plugin, leftovers = translate_partial(clause, source, plugin_id)
    assert plugin is not None, (clause, leftovers)
    assert leftovers == [], (clause, leftovers)
    plugin = dict(plugin)
    plugin["id"] = plugin_id
    load_plugin(plugin)                 # 每条译文都必须能通过插件加载校验
    return plugin


def _engine(*units, registry=None):
    from aoqi_sim.engine import Engine
    return Engine(make_input(list(units)), registry or {}, handlers={}, scene_handlers={})


# ---- F1：菲娜娜 6686 各横排最前的合计攻击 ----

def test_f1_fronts_total_parses_split_total():
    attack = parse_skill("攻击各横排最靠前的敌人，合计造成900%攻击伤害")["attack"]
    assert attack["count"] == 3
    assert attack["target_rule"] == {"kind": "各横排首位"}
    assert attack["split_total"] == pytest.approx(9.0)
    assert attack["multiplier"] == pytest.approx(3.0)
    assert attack["damage_word"] == "攻击伤害"
    assert attack["phrase"] == "攻击各横排最靠前的敌人"


def test_f1_fronts_per_target_form_stays_without_split_total():
    attack = parse_skill("攻击各横排最靠前的敌人，造成270%攻击伤害")["attack"]
    assert attack["target_rule"] == {"kind": "各横排首位"} and attack["count"] == 3
    assert "split_total" not in attack
    assert attack["multiplier"] == pytest.approx(2.7) and attack["damage_word"] == "攻击伤害"
    plain = parse_skill("攻击各横排最靠前的敌人，造成270%伤害")["attack"]
    assert plain["damage_word"] == "伤害" and plain["multiplier"] == pytest.approx(2.7)


# ---- F2：恢复其 / 龙尊通灵技两种原文 ----

def test_f2_heal_regexes_accept_qi():
    assert _HEAL.match("恢复其100%基础生命值上限的生命值") is not None
    assert _HEAL.match("恢复自身50%基础生命值上限的生命值") is not None
    assert _ROW_RATIO_HEAL.match(
        "令己阵生命值比例少于等于灵初生神的随机1位其他精灵恢复其20%基础生命值上限的生命值") is not None
    assert _CONTRACT_LOW_HEAL.match(
        "令自身与自身的契约精灵中生命比例较低的1位恢复其60%基础生命值上限的生命值") is not None
    assert _PSYCHIC_SOUL_ABSORB.match("吸收3点通灵之魂") is not None
    assert _PSYCHIC_SOUL_ABSORB.match("吸收敌阵3点通灵之魂") is not None


def test_f2_lowest_health_heal_accepts_qi():
    clause = "出手后，令己阵生命值最低的2位精灵恢复其30%基础生命值上限的生命值（可触发3次）"
    plugin = _plugin(clause, "ultimate")
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "己阵生命值最低2位"
    assert trigger["do"] == [{"effect": "回血", "base_hp_rate": 0.3, "revive": True}]
    assert trigger["limit"] == {"per_battle": 3}


def test_f2_contract_low_heal_accepts_qi():
    clause = ("出手后，令自身与自身的契约精灵中生命比例较低的1位（包含死亡精灵）"
              "恢复其60%基础生命值上限的生命值（可触发3次）")
    plugin = _plugin(clause, "ultimate")
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "自身及契约精灵生命比例较低1位"
    assert trigger["do"] == [{"effect": "回血", "base_hp_rate": 0.6, "revive": True}]


def test_f2_psychic_text_supports_both_wordings():
    assert carry_runtime._psychic_ok(carry_runtime.PSYCHIC_TEXT)
    assert carry_runtime._psychic_ok(carry_runtime.PSYCHIC_TEXT_OLD)
    # 只有一半写成「恢复其」的混合文本不算支持
    mixed = carry_runtime.PSYCHIC_TEXT_OLD.replace("恢复自身100%", "恢复其100%")
    assert mixed not in carry_runtime.PSYCHIC_TEXTS
    assert not carry_runtime._psychic_ok(mixed)


def test_f2_almighty_item_support_marks_both_psychic_wordings_supported():
    base = {"hero": "基础效果：己阵精灵增加生命50000点", "summon": carry_runtime.SUMMON_TEXT,
            "form": 7581}
    for text in carry_runtime.PSYCHIC_TEXTS:
        meta = dict(base, psychic=text)
        item = carry_runtime.almighty_item_support(meta)
        states = {row["key"]: row["supported"] for row in item["items"]}
        assert states == {"hero": True, "summon": True, "psychic": True, "form": True}
        assert carry_runtime.almighty_support_reason(meta) is None
    broken = carry_runtime.almighty_item_support(dict(base, psychic="恢复自身100%生命值"))
    assert {row["key"]: row["supported"] for row in broken["items"]}["psychic"] is False


# ---- F4：天蛮王 6603「若携带契约精灵，则获得…」（无时机） ----

def test_f4_contract_conditional_gain_without_timing():
    plugin = _plugin("若携带契约精灵，则获得[坚固防御·400]（持续1个大回合）", "legend")
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "开战" and trigger["if"] == {"owner.has_contract": True}
    effect = trigger["do"][0]
    assert effect["effect"] == "加状态" and effect["name"] == "坚固防御"
    assert effect["params"] == {"value": 4000000.0}   # [坚固防御·N] 按万点换算
    assert effect["duration"] == {"unit": "大回合", "left": 1}


def test_f4_other_conditions_are_not_rerouted_to_battle_start():
    # 只放行「携带契约精灵 + 获得」；别的条件句仍按原规则拒绝（不静默当成开战）
    plugin, leftovers = translate_partial("若自身存活，则获得[免疫]（持续1次受击）", "legend", "m1.x")
    assert plugin is None and leftovers == ["若自身存活，则获得[免疫]（持续1次受击）"]


def test_f4_extra_gain_still_uses_extra_branch():
    plugin = _plugin("若携带契约精灵，则额外获得[伤害提升·40%]", "legend")
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "开战" and trigger["if"] == {"owner.has_contract": True}


# ---- F5：我自不动 6641「吸收N点通灵之魂」 ----

def test_f5_absorb_does_not_require_enemy_word():
    plugin = _plugin("完整出手后，吸收3点通灵之魂", "legend")
    effects = plugin["triggers"][0]["do"]
    assert effects == [
        {"effect": "改阵营资源", "resource": "通灵之魂", "value": -3, "side": "敌阵"},
        {"effect": "改阵营资源", "resource": "通灵之魂", "value": 3, "side": "己阵"}]


def test_f5_absorb_enemy_wording_unchanged():
    plugin = _plugin("完整出手后，吸收敌阵2点通灵之魂", "legend")
    effects = plugin["triggers"][0]["do"]
    assert effects[0]["value"] == -2 and effects[1]["value"] == 2


# ---- F6：次元龙 6847「令敌阵随机N位存活精灵获得…」 ----

def test_f6_enemy_random_alive_selector():
    clause = ("出手后，令敌阵随机1位存活精灵获得[灵力枷锁]（持续1次出手，"
              "目标可消耗264点[抵抗之力]令该效果无效；每个大回合仅触发1次）")
    plugin = _plugin(clause, "legend")
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "敌阵随机1位"
    assert trigger["limit"] == {"per_round": 1}
    effect = trigger["do"][0]
    assert effect["name"] == "灵力枷锁" and effect["duration"] == {"unit": "出手", "left": 1}
    assert effect["cost"] == {"kind": "抵抗之力", "value": 264}


def test_f6_enemy_random_selector_skips_dead_and_is_registered():
    assert is_registered_selector("敌阵随机1位")
    owner = make_unit(0, 1, 0)
    alive = make_unit(1, 2, 0)
    dead = make_unit(1, 3, 1)
    engine = _engine(owner, alive, dead)
    engine.begin()
    engine.units["1:3"].alive = False
    picked = select("敌阵随机1位", {},
                    {"team": 0, "owner": engine.units["0:1"], "engine": engine}, engine.units)
    assert picked == ["1:2"]


# ---- F7：熊猫 6621「前N个己阵完整回合结束后，…」 ----

def test_f7_pre_team_turns_translates_with_lte():
    clause = ("前6个己阵完整回合结束后，获得自身25%基础生命值上限的灵盾值，"
              "若自身满血，则额外获得[固伤提升·1250]（持续1次完整出手）")
    plugin = _plugin(clause, "legend")
    assert "前 6 个己阵完整回合内生效" in plugin["note"]
    assert len(plugin["triggers"]) == 2
    for trigger in plugin["triggers"]:
        assert trigger["when"] == "完整回合结束后"
        assert trigger["if"]["event.side"] == "己阵"
        assert trigger["if"]["event.team_turns_lte"] == 6
    assert plugin["triggers"][0]["do"] == [{"effect": "加灵盾", "base_hp_rate": 0.25}]
    extra = plugin["triggers"][1]
    assert extra["if"]["actor.hp_full"] is True
    effect = extra["do"][0]
    assert effect["name"] == "固伤提升" and effect["params"] == {"value": 1250.0}
    assert effect["duration"] == {"unit": "出手", "left": 1}


def test_f7_team_turns_lte_condition_validation():
    assert "event.team_turns_lte" in CONDITIONS
    load_plugin({"id": "m1.lte", "name": "lte", "status": "待验证",
                 "triggers": [{"when": "完整回合结束后", "if": {"event.team_turns_lte": 3},
                               "target": "自身", "do": [{"effect": "改计数", "name": "x", "value": 1}]}]})
    for bad in (0, -1, True, "3", 1.5):
        with pytest.raises(Exception):
            load_plugin({"id": "m1.lte.bad", "name": "lte", "status": "待验证",
                         "triggers": [{"when": "完整回合结束后",
                                       "if": {"event.team_turns_lte": bad},
                                       "target": "自身",
                                       "do": [{"effect": "改计数", "name": "x", "value": 1}]}]})


def test_f7_conditional_extra_pairing_preserves_lingchu_qi():
    # 7211 的「若…，则额外获得[生命补给]」原本就能整条翻译：新配对逻辑不能改变它的结果
    clause = "进入战斗时，若自身拥有的[抵抗之力]大于等于200点，则额外获得[生命补给·1000000]"
    plugin = _plugin(clause, "legend")
    assert len(plugin["triggers"]) == 1
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "开战" and trigger["if"] == {"owner.resist_power_gte": 200}
    assert trigger["do"][0]["name"] == "生命补给"


def test_f7_pairing_requires_two_leftover_pieces():
    # 只有一个未翻译片段时不能凭空生成触发器
    plugin, leftovers = translate_partial(
        "前3个己阵完整回合结束后，获得自身25%基础生命值上限的灵盾值，并获得[不存在的状态]",
        "legend", "m1.pair")
    assert plugin is not None
    assert leftovers == ["并获得[不存在的状态]"]
    assert len(plugin["triggers"]) == 1


# ---- F8：夏因 6561「包含死亡精灵」的契约条件 ----

def test_f8_6561_legend_splits_into_four_triggers():
    clause = ("若携带契约精灵，则在每4个己阵完整回合结束后，"
              "令自身与自身的契约精灵中生命比例较低的1位（包含死亡精灵）恢复自身30%基础生命值上限的生命值"
              "（可触发5次），且自身每累计存活6个己阵完整回合，令自身的契约精灵获得1次[回气储备]（可触发2次）")
    plugin = _plugin(clause, "legend")
    triggers = plugin["triggers"]
    assert len(triggers) == 4
    heal = triggers[0]
    assert heal["when"] == "完整回合结束后"
    assert heal["if"] == {"event.side": "己阵", "event.team_turns_mod": 4,
                          "owner.has_contract_or_dead": True}
    assert heal["target"] == "自身及契约精灵生命比例较低1位"
    assert heal["limit"] == {"per_battle": 5}
    assert heal["do"] == [{"effect": "回血", "base_hp_rate": 0.3, "revive": True}]
    counter = triggers[1]
    assert counter["target"] == "自身"
    assert counter["if"] == {"event.side": "己阵", "owner.alive": True,
                             "owner.has_contract_or_dead": True}
    assert counter["do"] == [{"effect": "改计数", "name": "存活完整回合", "value": 1}]
    for trigger, threshold in zip(triggers[2:], (6, 12)):
        assert trigger["if"] == {"event.side": "己阵", "owner.alive": True,
                                 "owner.has_contract": True,
                                 "owner.counter_eq": {"name": "存活完整回合", "value": threshold}}
        assert trigger["limit"] == {"per_battle": 1}
        assert trigger["target"] == "自身契约精灵"
        assert trigger["do"] == [{"effect": "加状态", "name": "回气储备", "charges": 1,
                                  "tags": ["灵初", "正面"]}]


def test_f8_has_contract_or_dead_validation_and_semantics():
    assert "owner.has_contract_or_dead" in CONDITIONS
    plugin = load_plugin({"id": "m1.contract", "name": "契约", "status": "待验证",
                          "triggers": [{"when": "完整回合结束后",
                                        "if": {"owner.has_contract_or_dead": True},
                                        "target": "自身",
                                        "do": [{"effect": "改计数", "name": "x", "value": 1}]}]})
    with pytest.raises(Exception):
        load_plugin({"id": "m1.contract.bad", "name": "契约", "status": "待验证",
                     "triggers": [{"when": "完整回合结束后",
                                   "if": {"owner.has_contract_or_dead": "true"},
                                   "target": "自身",
                                   "do": [{"effect": "改计数", "name": "x", "value": 1}]}]})
    owner = make_unit(0, 1, 0)
    contract = make_unit(0, 2, 1, relation={"kind": "契约", "owner": "0:1"})
    engine = _engine(owner, contract, make_unit(1, 3, 0))
    engine.begin()
    engine.units["0:2"].alive = False
    engine.units["0:2"].hp = 0

    from aoqi_sim.plugins import matches
    ctx = {"owner": engine.units["0:1"], "units": engine.units, "team": 0,
           "engine": engine, "event_team": 0}
    assert matches({"owner.has_contract_or_dead": True}, ctx) is True
    assert matches({"owner.has_contract": True}, ctx) is False


# ---- F9：果宝战神 7690 同纵列最低生命回血 ----

def test_f9_column_lowest_heal_translates():
    clause = "出手后，令己阵同纵列精灵中生命值最低的2位恢复自身50%基础生命值上限的生命值（可触发3次）"
    plugin = _plugin(clause, "ultimate")
    trigger = plugin["triggers"][0]
    assert trigger["target"] == "己阵存活同纵列生命值最低2位"
    assert trigger["do"] == [{"effect": "回血", "base_hp_rate": 0.5}]
    assert trigger["limit"] == {"per_battle": 3}
    assert _COLUMN_LOWEST_HEAL.match("令己阵同纵列精灵中生命值最低的2位恢复自身50%基础生命值上限的生命值")


def test_f9_column_lowest_regex_supports_dead_containing_form():
    match = _COLUMN_LOWEST_HEAL.match(
        "令己阵同纵列精灵中生命值最低的1位（包含死亡精灵）恢复其40%基础生命值上限的生命值")
    assert match is not None and match.group(1) == "1"


def test_f9_column_lowest_selector_registered_and_selects():
    for name in ("己阵存活同纵列生命值最低1位", "己阵同纵列生命值最低2位"):
        assert is_registered_selector(name), name
    owner = make_unit(0, 1, 0, hp=1000)          # slot 0 → 同纵列 slot // 3 == 0
    same_col_low = make_unit(0, 2, 2, hp=300)
    same_col_high = make_unit(0, 3, 1, hp=900)
    other_col = make_unit(0, 4, 3, hp=100)       # slot 3 → 另一纵列
    engine = _engine(owner, same_col_low, same_col_high, other_col, make_unit(1, 5, 0))
    engine.begin()
    ctx = {"team": 0, "owner": engine.units["0:1"]}
    assert select("己阵存活同纵列生命值最低2位", {}, ctx, engine.units) == ["0:2", "0:3"]
    engine.units["0:2"].alive = False
    # 死亡后只剩同纵列的另外两位：低生命队友 + 持有者（当前生命 1000，最高）
    assert select("己阵存活同纵列生命值最低2位", {}, ctx, engine.units) == ["0:3", "0:1"]
    # 不含「存活」时死亡单位也参与（死亡按 0 生命排最前）
    assert select("己阵同纵列生命值最低2位", {}, ctx, engine.units)[:2] == ["0:2", "0:3"]


# ---- F10.1：6761 新文本单次 220 点付费 ----

NEW_6761 = ("进入战斗时，令自身获得自身200%基础生命值上限的灵盾值，"
            "令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得自身100%基础生命值上限的灵盾值，"
            "防暴率提升200%（持续1个大回合），[伤害提升·40%]（需消耗目标220点[强化之力]，否则失效）")
OLD_6761 = ("进入战斗时，令自身获得自身100%基础生命值上限的灵盾值，"
            "令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得[擎天庇佑]和[伤害提升·40%]"
            "（需消耗目标220点[强化之力]，否则失效）")


def test_f10_1_atlas_new_text_single_220_cost():
    plugin = _plugin(NEW_6761, "legend")
    triggers = plugin["triggers"]
    assert len(triggers) == 2
    assert triggers[0]["target"] == "自身"
    assert triggers[0]["do"] == [{"effect": "加灵盾", "base": "owner", "base_hp_rate": 2.0}]
    paid = triggers[1]
    assert paid["target"] == "自身同横排使用的精灵中双防最大值最低的其他1位精灵"
    assert len(paid["do"]) == 1 and paid["do"][0]["effect"] == "付费后执行"
    cost = paid["do"][0]
    assert cost["kind"] == "强化之力" and cost["value"] == 220     # 三项共用一次 220
    effects = cost["effects"]
    assert effects[0] == {"effect": "加灵盾", "base": "owner", "base_hp_rate": 1.0}
    assert effects[1]["effect"] == "加状态" and effects[1]["name"] == "防暴率提升"
    assert effects[1]["params"] == {"value": 2.0}
    assert effects[1]["duration"] == {"unit": "大回合", "left": 1}
    assert effects[2]["effect"] == "加状态" and effects[2]["name"] == "伤害提升"
    assert effects[2]["params"] == {"value": 0.4}


def test_f10_1_atlas_old_text_keeps_per_status_cost():
    plugin = _plugin(OLD_6761, "legend")
    paid = plugin["triggers"][1]["do"][0]
    assert paid["effect"] == "付费后执行" and paid["value"] == 440   # 旧口径：每状态各 220
    assert [effect["name"] for effect in paid["effects"]] == ["擎天庇佑", "伤害提升"]


# ---- F10.2：香颂 7210 敌阵同横排全体 ----

def test_f10_2_enemy_same_row_subject_translates():
    plugin = _plugin("进入战斗时，令敌阵同横排所有精灵获得2次[幻奏迷心]", "legend")
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "开战" and trigger["target"] == "敌阵同横排全体"
    effect = trigger["do"][0]
    assert effect["name"] == "幻奏迷心" and effect["charges"] == 2


def test_f10_2_enemy_same_row_selector_selects_whole_row():
    assert is_registered_selector("敌阵同横排全体")
    owner = make_unit(0, 1, 0)                    # slot 0 → slot % 3 == 0
    a = make_unit(1, 2, 0)                        # 同横排
    b = make_unit(1, 3, 3)                        # 同横排
    c = make_unit(1, 4, 1)                        # 不同横排
    engine = _engine(owner, a, b, c)
    engine.begin()
    picked = select("敌阵同横排全体", {}, {"team": 0, "owner": engine.units["0:1"]}, engine.units)
    assert picked == ["1:2", "1:3"]


# ---- F10.3：神龙 7261 格挡之力条件 ----

def test_f10_3_block_power_condition_translates():
    plugin = _plugin("出手前，若自身拥有的[格挡之力]大于等于400点，则获得[瞬杀]（持续1次攻击）",
                     "ultimate")
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "出手前"
    assert trigger["if"]["owner.counter_gte"] == {"name": "格挡之力", "value": 400}
    assert trigger["do"][0]["name"] == "瞬杀"


# ---- F10.4：7698 的状态、可叠加回合数与 7698 两句 ----

def test_f10_4_7698_clauses_translate():
    first = _plugin("出手后，恢复自身60%基础生命值上限的生命值，"
                    "并获得[爆浆魔能]（持续3个己阵完整回合，可叠加回合数；上述所有效果可触发3次）",
                    "ultimate")
    trigger = first["triggers"][0]
    assert trigger["limit"] == {"per_battle": 3}
    assert trigger["do"][0] == {"effect": "回血", "base_hp_rate": 0.6}
    status_effect = trigger["do"][1]
    assert status_effect["name"] == "爆浆魔能"
    assert status_effect["duration"] == {"unit": "完整回合", "left": 3}
    assert status_effect["stack_duration"] is True

    second = _plugin("受到攻击前，获得[受伤减少·60%]与防暴率提升60%（持续4次受击；每个大回合仅触发1次）",
                     "legend")
    trigger = second["triggers"][0]
    assert trigger["when"] == "攻击前" and trigger["if"] == {"target.is_owner": True}
    assert trigger["limit"] == {"per_round": 1}
    names = [effect["name"] for effect in trigger["do"]]
    assert names == ["受伤减少", "防暴率提升"]
    for effect, value in zip(trigger["do"], (0.6, 0.6)):
        assert effect["params"] == {"value": value}
        assert effect["duration"] == {"unit": "受击", "left": 4}


def test_f10_4_status_mods_and_caps():
    assert STATUS_MODS["受伤减少"] == (("受伤减少", 1),)
    assert STATUS_MODS["防暴率提升"] == (("防暴率", 1),)
    assert CAPS["受伤减少"] == 0.6
    reduced = status_mods([Status("受伤减少", "t", params={"value": 0.6})])
    assert reduced["受伤减少"] == pytest.approx(0.6)
    stacked = status_mods([Status("受伤减少", "t", params={"value": 0.6}),
                           Status("受伤减少", "t", params={"value": 0.6})])
    assert stacked["受伤减少"] == pytest.approx(0.6)          # 截到 60% 上限
    anti = status_mods([Status("防暴率提升", "t", params={"value": 2.0})])
    assert anti["防暴率"] == pytest.approx(2.0)


def test_f10_4_stack_duration_status_book():
    book = StatusBook()
    for _ in range(2):
        book.add("u", Status("爆浆魔能", "t", duration={"unit": "完整回合", "left": 3},
                             stack_duration=True))
    assert book.get("u", "爆浆魔能").duration == {"unit": "完整回合", "left": 6}
    # 计法不同时不累加，改成新的计法
    book.add("u", Status("爆浆魔能", "t", duration={"unit": "大回合", "left": 2},
                         stack_duration=True))
    assert book.get("u", "爆浆魔能").duration == {"unit": "大回合", "left": 2}
    # 普通状态仍取较长；[集中·全体] 的到期型累加行为不变
    plain = StatusBook()
    plain.add("u", Status("免疫", "t", duration={"unit": "受击", "left": 3}))
    plain.add("u", Status("免疫", "t", duration={"unit": "受击", "left": 2}))
    assert plain.get("u", "免疫").duration == {"unit": "受击", "left": 3}
    focus = StatusBook()
    for left in (2, 3):
        focus.add("u", Status("集中·全体", "t", duration={"unit": "对方完整回合", "left": left}))
    assert focus.get("u", "集中·全体").duration == {"unit": "对方完整回合", "left": 5}


def test_f10_4_stack_duration_validation():
    def plugin(value):
        return {"id": "m1.stack", "name": "stack", "status": "待验证",
                "triggers": [{"when": "开战", "target": "自身",
                              "do": [{"effect": "加状态", "name": "爆浆魔能",
                                      "stack_duration": value}]}]}
    load_plugin(plugin(True))
    with pytest.raises(Exception):
        load_plugin(plugin("true"))


def test_f10_4_new_statuses_registered_without_entry_plugins():
    """状态名已注册，且不靠 ENTRY_ON_GAIN_STATUSES 内联装配。

    20261120 批次 t5 起这两个状态改为「词条插件」建模：规格 §3.7 T7 明确要求
    `plugins/entries/爆浆魔能.json`；`光影轮回之门` 要挂在**被标记的敌方单位**上结算，
    只能靠 `activate_on_gain` 的动态绑定（自动翻译的内联插件只跟发放者）。
    旧锁「不得存在词条插件」是 M1 语法批次当时的口径，按交付模型更新为「必须存在且
    activate_on_gain = true」；状态名注册与 ENTRY_ON_GAIN_STATUSES 的两条断言保持不变。
    """
    import json
    from aoqi_sim.assemble import ENTRY_ON_GAIN_STATUSES
    from aoqi_sim.clauses import _STATUSES
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "plugins" / "entries"
    for name in ("爆浆魔能", "光影轮回之门"):
        assert name in _STATUSES
        assert name not in ENTRY_ON_GAIN_STATUSES
        path = root / (name + ".json")
        assert path.exists(), name
        entry = load_plugin(json.loads(path.read_text(encoding="utf-8")))
        assert entry.get("activate_on_gain") is True, name
    assert "受伤减少" in _STATUSES and "防暴率提升" in _STATUSES


# ---- F10.5：修诺 7700 纵列条件、概率与成功额度 ----

def test_f10_5_slot_column_condition_translates_both_branches():
    plugin = _plugin("出手前，若自身在第1纵列，则获得[无视格挡]（持续1次完整出手），"
                     "否则获得[广域打击·1]（持续1次出手）", "ultimate")
    true_trigger, false_trigger = plugin["triggers"]
    assert true_trigger["if"]["owner.slot_in"] == [0, 1, 2]
    assert false_trigger["if"]["owner.slot_not_in"] == [0, 1, 2]
    assert true_trigger["do"][0]["name"] == "无视格挡"
    assert false_trigger["do"][0]["name"] == "广域打击"


def test_f10_5_probability_translates_with_kill_boost_and_success_limit():
    plugin = _plugin("攻击后，有30%概率令目标获得1次[光影轮回之门]"
                     "（若击杀目标，则强化至100%；每个大回合可成功触发2次）", "legend")
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "受击后" and trigger["if"] == {"actor.is_owner": True}
    assert trigger["target"] == "目标"
    assert trigger["limit"] == {"per_round": 2, "success": True}
    rolled = trigger["do"][0]
    assert rolled["effect"] == "概率执行" and rolled["chance"] == pytest.approx(0.3)
    assert rolled["chance_if"] == {"if": {"target.alive": False}, "chance": 1.0}
    assert rolled["effects"][0]["name"] == "光影轮回之门"


def test_f10_5_limit_success_validation():
    def plugin(limit):
        return {"id": "m1.limit", "name": "limit", "status": "待验证",
                "triggers": [{"when": "受击后", "target": "目标", "limit": limit,
                              "do": [{"effect": "改计数", "name": "x", "value": 1}]}]}
    load_plugin(plugin({"per_round": 2, "success": True}))
    with pytest.raises(Exception):
        load_plugin(plugin({"per_round": 2, "success": False}))
    with pytest.raises(Exception):
        load_plugin(plugin({"success": True}))


def test_f10_5_chance_if_validation():
    def plugin(upgrade):
        return {"id": "m1.chance", "name": "chance", "status": "待验证",
                "triggers": [{"when": "受击后", "target": "目标",
                              "do": [{"effect": "概率执行", "chance": 0.3,
                                      "chance_if": upgrade,
                                      "effects": [{"effect": "改计数", "name": "x", "value": 1}]}]}]}
    load_plugin(plugin({"if": {"target.alive": False}, "chance": 1.0}))
    with pytest.raises(Exception):
        load_plugin(plugin({"if": {"target.alive": False}}))
    with pytest.raises(Exception):
        load_plugin(plugin({"if": {"unknown.condition": True}, "chance": 1.0}))
    with pytest.raises(Exception):
        load_plugin(plugin({"if": {"target.alive": False}, "chance": 1.5}))


def test_f10_5_owner_slot_not_in_validation():
    def plugin(value):
        return {"id": "m1.slot", "name": "slot", "status": "待验证",
                "triggers": [{"when": "出手前", "if": {"owner.slot_not_in": value},
                              "target": "自身", "do": [{"effect": "改计数", "name": "x", "value": 1}]}]}
    load_plugin(plugin([0, 1, 2]))
    for bad in ([], [9], [-1], ["0"], True):
        with pytest.raises(Exception):
            load_plugin(plugin(bad))
