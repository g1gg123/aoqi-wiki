import pytest

from aoqi_sim.clauses import translate
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _effect_plugin(effect, target="目标", when="出手后"):
    return {
        "id": "测试毁灭",
        "name": "测试毁灭",
        "status": "待验证",
        "triggers": [{"when": when, "target": target, "do": [effect]}],
    }


def _damage_up_plugin():
    return load_plugin({
        "id": "测试伤害提升",
        "name": "测试伤害提升",
        "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身",
                      "do": [{"effect": "伤害提升", "value": 5.0}]}],
    })


def _engine_with_effect(effect, *, pa=900719, ma=184194, break_rate=1.62,
                        pd=100000, md=150000, hp=10000000):
    owner = make_unit(0, 1, 0, hp=hp, pa=pa, ma=ma, pd=pd, md=md,
                      plugins=[{"id": "测试毁灭", "plugin": _effect_plugin(effect)},
                               "测试伤害提升",
                               {"id": "元魂:觉醒增伤", "params": {"value": 0.05}}])
    owner["panel"]["破击率"] = break_rate
    target = make_unit(1, 2, 0, hp=hp, pd=pd, md=md)
    library = load_dir("plugins")
    library["测试毁灭"] = load_plugin(_effect_plugin(effect))
    library["测试伤害提升"] = _damage_up_plugin()
    engine = Engine(make_input([owner, target]), library, handlers={})
    return engine


@pytest.mark.parametrize("pd,md", [(100000, 150000), (150000, 100000)])
def test_destroy_rate_uses_double_attack_max_and_break_without_damage_modifiers(pd, md):
    engine = _engine_with_effect({"effect": "毁灭伤害", "rate": 2.0}, pd=pd, md=md)
    engine.begin()
    engine.add_status("1:2", Status("受伤减少", "测试", params={"value": 5.0}), "测试")
    assert engine.units["0:1"].mod("伤害提升") == 5.0
    assert engine.units["0:1"].zone_mods()["元魂觉醒"]["伤害提升"] == 0.05
    event = engine.destroy_rate("0:1", "1:2", 2.0, "测试")
    assert event == 2158038
    damage = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert damage["value"] == 2158038
    assert damage["notes"] == ["毁灭伤害 2.0 × 双攻最大值 + 破击加伤 356600"]


def test_destroy_rate_adds_whole_damage_up():
    # 精灵试用 trial-21：冥皇 200% 毁灭在[全伤提升·3000]下多 200 × 3000 = 600000
    engine = _engine_with_effect({"effect": "毁灭伤害", "rate": 2.0})
    engine.begin()
    engine.add_status("0:1", Status("全伤提升", "测试", tags=("灵初", "正面"), params={"value": 3000}), "测试")
    assert engine.destroy_rate("0:1", "1:2", 2.0, "测试") == 2158038 + 600000
    damage = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert damage["notes"][-1] == "全伤提升 600000"


def test_destroy_rate_breaks_shield_before_hp():
    engine = _engine_with_effect({"effect": "毁灭伤害", "rate": 2.0})
    engine.add_shield("1:2", 1000000, "测试")
    engine.begin()
    engine.destroy_rate("0:1", "1:2", 2.0, "测试")
    event = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert event["shield_damage"] == 1000000
    assert event["hp_damage"] == 1158038


def test_rate_destroy_effect_dispatches_to_engine_method():
    engine = _engine_with_effect({"effect": "毁灭伤害", "rate": 2.0}, break_rate=0)
    engine.begin()
    engine.fire("出手后", actor=engine.units["0:1"], target=engine.units["1:2"])
    event = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert event["value"] == 1801438
    assert event["notes"] == ["毁灭伤害 2.0 × 双攻最大值 + 破击加伤 0"]


def test_fixed_destroy_effect_does_not_add_break_damage():
    engine = _engine_with_effect({"effect": "毁灭伤害", "value": 500000})
    engine.begin()
    engine.fire("出手后", actor=engine.units["0:1"], target=engine.units["1:2"])
    event = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert event["value"] == 500000
    assert event["notes"] == []


def test_destroy_rate_without_both_attack_stats_is_unsupported():
    owner = make_unit(0, 1, 0, panel=None,
                      initial={"max_hp": 1000, "hp": 1000, "vigour": 50})
    target = make_unit(1, 2, 0)
    engine = Engine(make_input([owner, target]), {}, handlers={})
    engine.destroy_rate("0:1", "1:2", 2.0, "测试")
    assert engine.units["1:2"].hp == 1000
    assert engine.unsupported_list[-1]["message"] == "毁灭伤害缺少攻击者双攻面板，无法计算"


@pytest.mark.parametrize("effect,valid", [
    ({"effect": "毁灭伤害", "value": 500000}, True),
    ({"effect": "毁灭伤害", "rate": 2.0}, True),
    ({"effect": "毁灭伤害"}, False),
    ({"effect": "毁灭伤害", "rate": True}, False),
    ({"effect": "毁灭伤害", "rate": 2.0, "value": 500000}, False),
])
def test_destroy_effect_requires_exactly_one_numeric_value_or_rate(effect, valid):
    if valid:
        assert load_plugin(_effect_plugin(effect))["triggers"][0]["do"][0] == effect
    else:
        with pytest.raises(ValueError, match="毁灭伤害|应为数值"):
            load_plugin(_effect_plugin(effect))


@pytest.mark.parametrize("source,clause,rate", [
    ("ultimate", "出手后，令目标受到自身200%双攻最大值的毁灭伤害", 2.0),
    ("ultimate", "出手后，令目标受到自身100%双攻最大值的毁灭伤害", 1.0),
    ("legend", "攻击后，令目标受到自身35%双攻最大值的毁灭伤害", 0.35),
    ("ultimate", "攻击带有灵初负面的精灵后，令目标受到自身25%双攻最大值的毁灭伤害", 0.25),
])
def test_destroy_rate_clauses_translate(source, clause, rate):
    plugin = translate(clause, source, "子句:测试")
    assert plugin is not None
    assert plugin["triggers"][0]["when"] == "出手结算后"
    assert plugin["triggers"][0]["target"] == "目标"
    assert plugin["triggers"][0]["do"] == [{"effect": "毁灭伤害", "rate": rate}]


@pytest.mark.parametrize("clause", [
    "出手后，若自身满血，则令目标受到自身200%双攻最大值的毁灭伤害",
    "出手后，令横排精灵合计受到自身300%双攻最大值的毁灭伤害",
    "出手后，令敌阵生命值最少的精灵受到自身200%双攻最大值的毁灭伤害",
    "出手后，令敌阵气势最高的精灵受到自身200%双攻最大值的毁灭伤害",
])
def test_destroy_rate_clause_with_unknown_scope_or_selection_stays_untranslated(clause):
    assert translate(clause, "ultimate", "子句:测试") is None


def test_lingchu_passive_does_not_zero_destroy_damage():
    """毁灭伤害不被[灵初被动]归零：带[灵初被动]的目标照常扣盾扣血（A，e1-a/e1-b）。

    依据 `docs/research/机制手册/L4-毁灭伤害.md` §4/§6（Q2 定案，2026-11-04）与 `L1-灵初被动.md`
    §7.4：灵初被动「受到的非直接伤害降为 0」只覆盖客户端 `BufferConsts.BUFF_HARM_SOURCE` / 状态表
    `bhs` 那一族，毁灭伤害 `ab_hps` 第 1 段恒为 −1、无来源名，**不属于该族**。e1-a（battle_id
    43956707098）#5/#11/#17 茜茜 7156 技能 207156 打 7573（灵初、带灵初被动）→
    `tn.ab_hps="-1_-1769592_1"`，血照掉；e1-b（43956707341）#5 同一技能打白板 166645 →
    `-1_-2158038_1`，比值 0.82 = 神圣守护 18%。

    本锁只锁「毁灭不在灵初被动归零范围」，**不**实现任何非直接伤害通道（主人 2026-11-08 定案：
    「非直接伤害归零」不做）。破坏性变异：在 `Engine.destroy` 里加「目标带[灵初被动] ⇒ 0」应让本
    用例变红。
    """
    engine = _engine_with_effect({"effect": "毁灭伤害", "rate": 2.0})
    engine.begin()
    engine.add_status("1:2", Status("灵初被动", "测试", tags=("灵初", "正面"),
                                    params={"immune_tags": [["初级", "负面"], ["控制"]]}), "测试")
    engine.add_shield("1:2", 1000000, "测试")
    assert engine.statuses.has("1:2", "灵初被动")
    # 倍率毁灭（destroy_rate）：先扣灵盾、再扣生命，伤害照常
    engine.destroy_rate("0:1", "1:2", 2.0, "测试")
    event = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert event["damage_type"] == "毁灭"
    assert event["value"] == 2158038 and event["value"] > 0
    assert event["shield_damage"] == 1000000
    assert event["hp_damage"] == 1158038
    target = engine.units["1:2"]
    assert target.alive and target.shield == 0
    assert target.hp == 10000000 - 1158038

    # 定值毁灭（destroy）：同一口径，不被归零
    engine.destroy("0:1", "1:2", 500000, "测试")
    event = [item for item in engine.log if item.get("damage_type") == "毁灭"][-1]
    assert event["value"] == 500000 and event["value"] > 0
    assert event["shield_damage"] == 0
    assert event["hp_damage"] == 500000
    assert target.hp == 10000000 - 1158038 - 500000
