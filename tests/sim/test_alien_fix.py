# -*- coding: utf-8 -*-
"""秩序异灵修正（规格 `docs/research/2026-10-09-秩序异灵修正规格.md` 第四节，全部合成数据）。

A0「异灵：」拆句、A 恒规秩序龙尊 7355 改伴生（异灵）模型、B 本体阵亡后异灵机制照常、D 只剩异灵判负。
面板与站位用 `tests/sim/simbuild.py` 合成，插件用 `plugins/` 下的真实插件；7355 的原文取自规格第三节 A0
与 `精灵:7355:秩序` 的 register（含换行），6855 的原文取自 `tests/sim/last5_real_texts.py`。
"""
import os

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import PluginError, load_dir, load_plugin, matches, select
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status
from tests.sim.last5_real_texts import REAL_TEXTS
from tests.sim.simbuild import make_input, make_unit


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGINS = load_dir(os.path.join(ROOT, "plugins"))
TABLE = {"coeffs": {"21": {"21": 1, "22": 1.3, "23": 1.3},
                    "22": {"21": 0.7, "22": 1, "23": 1.3},
                    "10021": {"10022": 1.3}}, "weak": 0.7, "strong": 1.3}

# 恒规秩序龙尊 7355 的公开原文（规格 A0：超杀在「异灵：」前只有换行，没有「；」）
ORDER_NORMAL = "攻击1位精灵，造成200%攻击伤害；异灵：攻击1位精灵，造成200%攻击伤害"
ORDER_ULT = ("出手前，若自身有[龙尊权能]状态，则令自身获得2点[秩序龙魂]与1次[秩序灵力]，"
             "令异灵获得1次[秩序灵力]；\n"
             "攻击1位精灵，造成200%攻击伤害；\n"
             "出手后，降低敌阵6点通灵之魂\n"
             "异灵：攻击1位精灵，造成400%攻击伤害；\n"
             "出手后，降低敌阵3点通灵之魂")
ORDER_LEGEND = ("3.若自身有[龙尊权能]状态，则进入战斗时，创造异灵加入战斗，并在大回合开始时获得2点[秩序龙魂]，"
                "令异灵获得1次[秩序灵力]")


def engine(units, start=True, **scene):
    scene.setdefault("restraint", TABLE)
    eng = Engine(make_input(units, **scene), PLUGINS, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    if start:
        eng.begin()
    return eng


def assembled(race, texts, team, slot, fid, **extra):
    """按原文装配一只单位：普攻与超杀拆成骨架与子句（含「异灵：」的 alter），再整段装配。"""
    unit = make_unit(team, fid, slot, race_id=race, base_race_id=race, **extra)
    unit["skills"]["normal"]["id"] = 100000 + race
    unit["skills"]["ultimate"]["id"] = 200000 + race
    for kind in ("normal", "ultimate"):
        parsed = parse_skill(texts[kind])
        unit["skills"][kind].update(parsed["attack"] or {})
        unit["skills"][kind]["clauses"] = parsed["clauses"]
        if parsed.get("alter") is not None:
            unit["skills"][kind]["alter"] = parsed["alter"]
    assemble_unit(unit, texts["legend"], PLUGINS, ())
    return unit


def order_unit(tags=("龙尊",), slot=0, **extra):
    return assembled(7355, {"normal": ORDER_NORMAL, "ultimate": ORDER_ULT, "legend": ORDER_LEGEND},
                     0, slot, 1, tags=list(tags), element="21", **extra)


def order_engine(tags=("龙尊",), start=True, enemy_hp=10 ** 9, **scene):
    """7355（0:1）+ 己阵另一只（0:3）+ 敌阵（1:9）；resources 给敌阵 20 点通灵之魂便于看降魂。"""
    units = [order_unit(tags=tags), make_unit(0, 3, 1, element="21"),
             make_unit(1, 9, 0, hp=enemy_hp, element="22")]
    scene.setdefault("resources", {"0": {}, "1": {"通灵之魂": {"value": 20, "max": None}}})
    return engine(units, start=start, **scene)


def order6855_engine():
    owner = assembled(6855, REAL_TEXTS[6855], 0, 0, 1, tags=["秩序"], element="21")
    return engine([owner, make_unit(0, 2, 1, element="21"), make_unit(1, 9, 0, hp=10 ** 9, element="22")])


def act(eng, uid, kind):
    unit = eng.units[uid]
    start = len(eng.log)
    eng.execute(unit, kind, eng.skill_for(unit, kind))
    eng._drain_extra()
    return eng.log[start:]


def context(eng, owner="0:1", actor="0:1", target="1:9"):
    return {"engine": eng, "owner": eng.units[owner], "actor": eng.units[actor], "target": eng.units[target],
            "team": 0, "statuses": eng.statuses, "units": eng.units, "unit_counters": eng.unit_counters}


def actions(log, **match):
    return [e for e in log if e.get("type") == "出手" and all(e.get(k) == v for k, v in match.items())]


# ---- A0：超杀的「异灵：」拆句 ----

def test_ultimate_alien_clause_splits_when_only_line_break_precedes_it():
    """「出手后，降低敌阵6点通灵之魂\n异灵：攻击1位精灵，造成400%攻击伤害」拆成两句（规格 A0）。"""
    parsed = parse_skill(ORDER_ULT)
    assert parsed["attack"]["multiplier"] == 2.0 and parsed["attack"]["count"] == 1
    assert parsed["alter"]["attack"]["multiplier"] == 4.0 and parsed["alter"]["attack"]["count"] == 1
    assert parsed["alter"]["clauses"] == ["出手后，降低敌阵3点通灵之魂"]
    assert parsed["clauses"] == [
        "出手前，若自身有[龙尊权能]状态，则令自身获得2点[秩序龙魂]与1次[秩序灵力]，令异灵获得1次[秩序灵力]",
        "出手后，降低敌阵6点通灵之魂"]
    assert all(not clause.startswith("异灵：") for clause in parsed["clauses"])


def test_normal_skill_keeps_alien_clause_out_of_owner_segments():
    """普攻原文带「；」，照旧拆到 alter，本体的攻击倍率是 200%。"""
    parsed = parse_skill(ORDER_NORMAL)
    assert parsed["attack"]["multiplier"] == 2.0
    assert parsed["alter"]["attack"]["multiplier"] == 2.0
    assert parsed["clauses"] == [] and parsed["alter"]["clauses"] == []


# ---- A：7355 改伴生（异灵）模型 ----

def test_spirit_plugin_creates_alien_at_battle_start_only_with_dragon_authority():
    """有[龙尊权能]时开战创建异灵（同格、raceId 7356）；没有权能时不创建。"""
    eng = order_engine()
    alien = eng.units["0:1#异灵"]
    assert alien.spec["relation"] == {"kind": "异灵", "owner": "0:1"}
    assert alien.spec["race_id"] == 7356 and alien.slot == eng.units["0:1"].slot
    assert any(e.get("type") == "伴生" and e.get("kind") == "异灵" for e in eng.log)

    plain = order_engine(tags=[])
    assert "0:1#异灵" not in plain.units
    assert not any(e.get("type") == "伴生" for e in plain.log)


def test_alien_assembly_matches_order_6855_model():
    """异灵技能取「异灵：」后的原文，插件只继承养成与天命词条，不带本体精灵插件与技能子句。"""
    owner = order_unit()
    template = owner["companion"]
    ids = [item if isinstance(item, str) else item.get("id") for item in template["plugins"]]
    assert template["race_id"] == 7356 and template["tags"] == ["异灵"]
    assert not any(pid.startswith(("精灵:", "子句:7355", "子句:7356")) for pid in ids)
    assert template["skills"]["normal"]["multiplier"] == 2.0
    assert template["skills"]["ultimate"]["multiplier"] == 4.0
    assert "精灵:7355:秩序" in [item if isinstance(item, str) else item.get("id") for item in owner["plugins"]]

    eng = order_engine()
    alien_ids = [item if isinstance(item, str) else item.get("id")
                 for item in eng.units["0:1#异灵"].spec["plugins"]]
    assert not any(pid.startswith(("精灵:", "子句:")) for pid in alien_ids)


def test_alien_ultimate_lowers_three_souls_once():
    """异灵超杀「出手后，降低敌阵3点通灵之魂」只结算一次（本体 6 点 + 异灵 3 点 = 9 点）。"""
    eng = order_engine()
    owner = eng.units["0:1"]
    eng.execute(owner, "ultimate", eng.skill_for(owner, "ultimate"))
    assert eng.resources[1]["通灵之魂"]["value"] == 14
    eng._drain_extra()
    assert [e["actor"] for e in actions(eng.log, extra="跟随出手")] == ["0:1#异灵"]
    assert eng.resources[1]["通灵之魂"]["value"] == 11


def test_alien_follows_owner_with_same_kind_and_does_not_trade_soul():
    """本体出手后异灵跟随 1 次（同类别技能）；异灵自己出手不算「己阵其他精灵」，不消耗龙魂。"""
    eng = order_engine()
    eng.add_counter("0:1", "秩序龙魂", 2, "测试")
    alien = act(eng, "0:1", "normal")
    assert [(e["actor"], e["kind"], e["extra"]) for e in actions(alien)] == [
        ("0:1", "normal", None), ("0:1#异灵", "normal", "跟随出手")]
    assert eng.counter("0:1", "秩序龙魂") == 2

    log = act(eng, "0:1#异灵", "ultimate")
    assert actions(log) == [e for e in log if e.get("type") == "出手"]
    assert eng.counter("0:1", "秩序龙魂") == 2
    assert eng.resources[1]["通灵之魂"]["value"] == 17         # 异灵超杀本身照常降 3 点魂


def test_soul_trade_limited_to_once_per_complete_turn():
    """[秩序龙魂]「每个完整回合仅触发1次」：同一完整回合只兑换 1 次，下个己阵完整回合恢复。

    官方 EntryConfigXML 词条「秩序龙魂」原文：「上限3点；己阵其他精灵释放超杀技后，灵初秩序消耗1点
    [秩序龙魂]获得1次[异灵超杀]（每个完整回合仅触发1次）」。真机 22 场 202 条异灵出手里，
    同一异灵同一（大回合, pr）重复 0 组（2026-12-02 取证，见插件 note）。
    """
    eng = order_engine()
    eng.add_counter("0:1", "秩序龙魂", 3, "测试")
    act(eng, "0:3", "ultimate")
    assert eng.counter("0:1", "秩序龙魂") == 2
    # 同一完整回合（queue.turns 未推进）：把标记手动清掉后再来一次己阵超杀，兑换应被限额拦下
    eng.consume_status("0:1", "异灵超杀", "测试")
    act(eng, "0:3", "ultimate")
    assert eng.counter("0:1", "秩序龙魂") == 2
    assert not eng.statuses.has("0:1", "异灵超杀")
    # 进入下一个己阵完整回合后恢复兑换
    eng.queue.turns[0] += 1
    act(eng, "0:3", "ultimate")
    assert eng.counter("0:1", "秩序龙魂") == 1
    assert not eng.statuses.has("0:1", "异灵超杀")


def test_ally_ultimate_trades_one_soul_for_alien_follow_up_and_queues_last():
    """己阵其他精灵超杀后：消耗 1 点龙魂换 1 次[异灵超杀]，异灵随从超杀排在已待发的额外出手之后。"""
    eng = order_engine()
    eng.add_counter("0:1", "秩序龙魂", 2, "测试")
    eng.pending_extra = [("0:3", "连击")]
    log = act(eng, "0:3", "ultimate")
    assert eng.counter("0:1", "秩序龙魂") == 1
    assert not eng.statuses.has("0:1", "异灵超杀")             # 排队后立即消耗
    assert [e["extra"] for e in actions(log, actor="0:1#异灵")] == ["随从超杀"]
    assert eng.log.index(actions(log, extra="连击")[0]) < eng.log.index(actions(log, extra="随从超杀")[0])


# ---- 选择器与条件（规格第四节 2）----

def test_alien_selector_and_conditions_include_zero_hp_alien():
    eng = order_engine()
    alien = eng.units["0:1#异灵"]
    assert select("自身异灵", {}, context(eng), eng.units) == ["0:1#异灵"]
    alien.alive, alien.hp = False, 0
    assert select("自身异灵", {}, context(eng), eng.units) == ["0:1#异灵"]

    alien.alive = True
    assert matches({"actor.is_alien": True}, context(eng, actor=alien.uid))
    assert matches({"actor.is_alien": False}, context(eng, actor="0:3"))
    assert not matches({"actor.is_alien": True}, context(eng, actor="0:3"))
    assert matches({"actor.is_owner_or_alien": True}, context(eng, actor=alien.uid))
    assert matches({"actor.is_owner_or_alien": True}, context(eng, actor="0:1"))
    assert not matches({"actor.is_owner_or_alien": True}, context(eng, actor="0:3"))
    # 神使不是异灵（actor.is_servant 的含义不变）
    servant = make_unit(0, 8, 2, relation={"kind": "神使", "owner": "0:1"}, element="21")
    eng2 = engine([order_unit(), servant, make_unit(1, 9, 0, hp=10 ** 9)])
    assert not matches({"actor.is_alien": True}, context(eng2, actor="0:8"))
    assert matches({"actor.is_servant": True}, context(eng2, actor="0:8"))


def test_alien_conditions_validation_accepts_only_expected_values():
    body = {"id": "测试", "name": "测试", "status": "待验证", "triggers": [
        {"when": "攻击前", "if": {"actor.is_alien": False}, "target": "自身",
         "do": [{"effect": "改计数", "name": "次数", "value": 1}]}]}
    load_plugin(body)
    body["triggers"][0]["if"]["actor.is_alien"] = 1
    with pytest.raises(PluginError):
        load_plugin(body)
    body["triggers"][0]["if"] = {"actor.is_owner_or_alien": True}
    load_plugin(body)
    body["triggers"][0]["if"]["actor.is_owner_or_alien"] = False
    with pytest.raises(PluginError):
        load_plugin(body)


# ---- B：本体阵亡后异灵机制照常 ----

def test_order_6855_keeps_granting_alien_ultimate_after_owner_death():
    """6855 阵亡后：第 3 个己阵完整回合结束仍获得[异灵超杀]，下一位己阵精灵出手后异灵照常超杀。"""
    eng = order6855_engine()
    owner = eng.units["0:1"]
    owner.alive, owner.hp = False, 0
    for _ in range(3):
        eng.end_turn(0)
    assert eng.statuses.get("0:1", "异灵超杀").charges == 1
    log = act(eng, "0:2", "ultimate")
    assert [e["extra"] for e in actions(log, actor="0:1#异灵")] == ["异灵超杀"]
    assert not eng.statuses.has("0:1", "异灵超杀")


def test_order_7355_keeps_souls_and_follow_up_after_owner_death():
    """7355 阵亡后：大回合开始龙魂仍 +2，己阵其他精灵超杀后照常兑换并随从超杀。"""
    eng = order_engine()
    owner = eng.units["0:1"]
    owner.alive, owner.hp = False, 0
    eng.begin_round(2)
    assert eng.counter("0:1", "秩序龙魂") == 2
    log = act(eng, "0:3", "ultimate")
    assert eng.counter("0:1", "秩序龙魂") == 1
    assert [e["extra"] for e in actions(log, actor="0:1#异灵")] == ["随从超杀"]


# ---- D：只剩异灵判负 ----

def test_battle_ends_when_only_the_alien_remains():
    """一方只剩异灵（本体已死）→ 判负，原因「全灭」；异灵本身仍在场。"""
    eng = order_engine(start=False, max_rounds=2)
    eng.halt_on_end = True
    eng.begin()
    owner = eng.units["0:1"]
    owner.alive, owner.hp = False, 0
    outcome = eng.run()
    assert (outcome["winner"], outcome["reason"]) == (1, "全灭")
    assert outcome["final"]["0:1#异灵"]["alive"] is True


def test_clone_still_counts_as_survivor_for_battle_end():
    """其他伴生（克隆体）照常计入存活：本体已死但克隆体还在时不判负（规格 D）。"""
    owner = make_unit(0, 1, 0, tags=["龙尊"])
    clone = make_unit(0, 2, 1, hp=10 ** 9, relation={"kind": "克隆", "owner": "0:1"}, element="21")
    eng = engine([owner, clone, make_unit(1, 9, 0, hp=10 ** 9, element="22")], start=False, max_rounds=2)
    eng.halt_on_end = True
    eng.begin()
    eng.units["0:1"].alive, eng.units["0:1"].hp = False, 0
    outcome = eng.run()
    assert outcome["reason"] == "回合上限"


# ---- 6855 超杀 206855 的异灵分支：攻击生命值最少的 3 位存活精灵（第二十一轮 t3 的锁）----
#
# 官方 `SkillConfigSimple9999.as:7175-7177`（6855 正序执律·秩序 的超杀 206855）原文：
# 「攻击3位精灵，造成220%攻击伤害；出手后，吸收敌阵2点通灵之魂；异灵：攻击生命值最少的3位
# 存活精灵，造成110%攻击伤害；出手后，降低敌阵2点通灵之魂」。第二十轮 28 条表把
# `new-10-07-青年秩序` #13 登记成「异灵分支缺失」，实测这条分支**一直在**（解析 → 输入 alter →
# `_alien_companion` → 引擎 `pick_by_rule`「生命值最少」），真机那次异灵攻击是记录 #14
# （`si=206856`），引擎预测与真机完全一致；#13 是本体的普通 3 目标攻击（官方原文没有规则）。
# 这 3 条锁只锁现状，不改行为。

def test_order_6855_alien_ultimate_carries_lowest_health_rule():
    """装配后：本体超杀保持「攻击3位精灵」（无选目标规则），异灵模板的超杀带「生命值最少」。"""
    owner = assembled(6855, REAL_TEXTS[6855], 0, 0, 1, tags=["秩序"], element="21")
    ultimate = owner["skills"]["ultimate"]
    assert ultimate["id"] == 206855 and ultimate["count"] == 3 and ultimate["multiplier"] == 2.2
    assert ultimate.get("target_rule") is None            # 官方原文「攻击3位精灵」没有规则
    alien = owner["companion"]
    assert alien["race_id"] == 6856
    alien_ultimate = alien["skills"]["ultimate"]
    assert alien_ultimate["id"] == 206856 and alien_ultimate["count"] == 3
    assert alien_ultimate["multiplier"] == 1.1
    assert alien_ultimate["target_rule"] == {"kind": "生命值最少"}
    assert alien["skills"]["normal"].get("target_rule") is None


def test_order_6855_alien_ultimate_puts_lowest_current_health_first():
    """异灵超杀「生命值最少」：**首位 = 当前生命最低那位**（规则解），其余两位随机（不写死身份）。

    本条的机制点是「首位按**当前生命**判定」，所以几何特意让三种口径分人：
      * 当前生命最低 = 1:4（800）⇒ 首位必须是它；
      * `pick_single`（对位）会取 1:2（slot 0，同横排最近）；
      * **生命上限**最低 = 1:2（1100，当前生命 1000）⇒ 首位若按 max_hp 判就会取错，本条变红。
    其余两位在新口径下是**剩余可攻击候选**里等概率无放回随机（2026-11-14 主人口径、实现说明 §8 第 6 行：
    旧期望 `hp=[800,900,1000]` → 实测 `final=['1:4','1:3','1:5']` ⇒ `hp=[800,900,1200]`），
    所以只断言「首位 + 集合边界 + 互不相同」，**不断言第 2/3 位的身份顺序**。

    旧口径（逐位补选「生命值最少」）在这套几何下仍是 800/900/1000，由
    `tests/sim/test_multi_target_random.py::test_sequential_fallback_reproduces_the_old_expected_values` ⑥ 锁住。
    """
    owner = assembled(6855, REAL_TEXTS[6855], 0, 0, 1, tags=["秩序"], element="21")
    foes = [make_unit(1, 2, 0, element="22", initial={"max_hp": 1100, "hp": 1000, "vigour": 0}),
            make_unit(1, 3, 1, element="22", initial={"max_hp": 3000, "hp": 900, "vigour": 0}),
            make_unit(1, 4, 2, element="22", initial={"max_hp": 2000, "hp": 800, "vigour": 0}),
            make_unit(1, 5, 3, element="22", initial={"max_hp": 1200, "hp": 1200, "vigour": 0})]
    eng = engine([owner, make_unit(0, 2, 1, element="21")] + foes)
    alien = eng.units["0:1#异灵"]
    skill = eng.skill_for(alien, "ultimate")
    assert skill["target_rule"] == {"kind": "生命值最少"}
    picked = eng.pick_targets(alien, skill, 3)
    candidates = [unit for unit in eng.units.values() if unit.team == 1 and unit.alive]
    lowest_current = min(candidates, key=lambda u: (u.hp, u.slot, u.uid))
    lowest_max = min(candidates, key=lambda u: (u.max_hp, u.slot, u.uid))
    assert picked[0] == lowest_current.uid                          # 首位 = 当前生命最低（规则解）
    assert picked[0] != lowest_max.uid                              # 不是按生命上限
    assert picked[0] != "1:2"                                       # 也不是 pick_single 对位那位
    assert len(picked) == 3 and len(set(picked)) == 3               # 三位、无放回不重复
    assert set(picked) <= {unit.uid for unit in candidates}         # ⊆ 可攻击存活候选
    assert set(picked[1:]) <= {unit.uid for unit in candidates} - {picked[0]}


def test_order_6855_alien_ultimate_still_follows_concentration():
    """「生命值最少」仍吃 [集中]：三个目标位逐位改写并段到持有者（3 段）。"""
    big = 10 ** 9
    owner = assembled(6855, REAL_TEXTS[6855], 0, 0, 1, tags=["秩序"], element="21")
    foes = [make_unit(1, 2, 0, hp=big, element="22"), make_unit(1, 3, 1, hp=big, element="22"),
            make_unit(1, 4, 2, hp=big, element="22")]
    eng = engine([owner, make_unit(0, 2, 1, element="21")] + foes)
    alien = eng.units["0:1#异灵"]
    eng.add_status("1:4", Status("集中·全体", "测试"), "测试")
    skill = eng.skill_for(alien, "ultimate")
    assert eng.pick_targets(alien, skill, 3) == ["1:4", "1:4", "1:4"]
    start = len(eng.log)
    eng.execute(alien, "ultimate", skill)
    assert [(e.get("target"), e.get("segment")) for e in eng.log[start:] if e.get("type") == "伤害"] == [
        ("1:4", 1), ("1:4", 2), ("1:4", 3)]


# ---- 异灵不分[龙尊权能]（规格第四节 5）----

def test_alien_does_not_receive_dragon_authority():
    """同阵营 7355 与其异灵：只有 7355 分到[龙尊权能]（异灵不打「龙尊」标签，也不参与分配）。"""
    eng = order_engine()
    assert eng.statuses.has("0:1", "龙尊权能")
    assert not eng.statuses.has("0:1#异灵", "龙尊权能")
    assert "龙尊" not in eng.units["0:1#异灵"].spec["tags"]
    assert "龙尊" in eng.units["0:1"].spec["tags"]


# ---- D2：只剩「ar=2 携带神使」判负（2026-11-24，new-10-07-青年秩序 僵局回归）----
#
# 2026-11-19 起 `_attackable` 把 ar=2 携带神使也排除出受击候选池（全语料 isse 实证），
# 但 `_check_end` 只把异灵排除出存活判定 ⇒ 一方只剩神使时既打不死、也不判负，
# 双方空挥到回合上限（实测 new-10-07-青年秩序：100 回合 / 7 万事件 / 单种子 7-9 秒）。
# 与异灵同口径：不可攻击者不计存活；神使的主精灵还活着时由主精灵本身计入。

def test_battle_ends_when_only_the_carried_servant_remains():
    """一方只剩 ar=2 携带神使（主人已死）→ 判负「全灭」；神使本身仍在场。"""
    owner = make_unit(1, 1, 0, hp=1000, element="22")
    servant = make_unit(1, 2, 1, hp=10 ** 9, relation={"kind": "神使", "owner": "1:1"}, element="22")
    eng = engine([make_unit(0, 9, 0, hp=10 ** 9, element="21"), owner, servant],
                 start=False, max_rounds=2)
    eng.halt_on_end = True
    eng.begin()
    eng.units["1:1"].alive, eng.units["1:1"].hp = False, 0
    outcome = eng.run()
    assert (outcome["winner"], outcome["reason"]) == (0, "全灭")
    assert outcome["final"]["1:2"]["alive"] is True          # 神使照常在场上，只是不计存活


def test_carried_servant_with_live_owner_does_not_end_battle():
    """神使的主人还活着时照常计入存活：不因为排除神使而提前判负。"""
    owner = make_unit(1, 1, 0, hp=10 ** 9, element="22")
    servant = make_unit(1, 2, 1, hp=10 ** 9, relation={"kind": "神使", "owner": "1:1"}, element="22")
    eng = engine([make_unit(0, 9, 0, hp=10 ** 9, element="21"), owner, servant],
                 start=False, max_rounds=2)
    eng.halt_on_end = True
    eng.begin()
    outcome = eng.run()
    assert outcome["reason"] == "回合上限"
