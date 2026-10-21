# -*- coding: utf-8 -*-
"""A2 验收：15 只用「规格附录的真实原文」整段装配，并检查关键机制在运行时确实生效。

`a2_real_texts.REAL_TEXTS` 与规格附录逐字一致（含换行）。装配走真实入口的取文方式：
普攻/超杀 `skills.parse_skill`、天命整段 `assemble.assemble_unit`。
"""
import pytest

from aoqi_sim.assemble import ENGINE_ENTRIES
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.a2_real_texts import RACES, REAL_TEXTS, attach_real, real_unit
from tests.sim.simbuild import make_input, make_unit
from aoqi_sim.engine import Engine

ENTRY_PLUGINS = load_dir("plugins/entries")


def _engine(units, plugins=None, **scene):
    engine = Engine(make_input(units, **scene), plugins or {}, handlers={}, scene_handlers={})
    engine.halt_on_end = False
    return engine


def _plugin_ids(unit):
    return [item if isinstance(item, str) else item.get("id") for item in unit["plugins"]]


@pytest.mark.parametrize("race", RACES)
def test_real_text_assembles_without_unmodeled_clause_or_entry(race):
    """附录原文整段装配后，未建模子句与未建模词条都必须为空。"""
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == []
    assert out["entries"] == []


def test_engine_entries_only_holds_engine_managed_entries():
    """ENGINE_ENTRIES 只放真正由引擎统一处理的词条，不能用来隐藏词条。"""
    assert ENGINE_ENTRIES == frozenset(("龙尊觉醒",))

# ---- 1. 6996 以世：括号里的倍率强化 ----

def test_real_yishi_boost_is_inside_the_attack_clause():
    unit = real_unit(6996)
    out = attach_real(unit, 6996, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    inline = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item]
    boost = [p for p in inline if p["triggers"][0]["do"][0]["effect"] == "强化倍率"]
    assert len(boost) == 1
    assert boost[0]["triggers"][0]["do"] == [
        {"effect": "强化倍率", "from": {"multiplier": 4.0}, "add_rate": 2.0}]
    assert boost[0]["triggers"][0]["if"] == {
        "actor.is_owner": True, "owner.status": "免疫", "owner.status_unshared": "免疫",
        "skill.kind": "ultimate"}


# ---- 2. 7012 拉斐尔：分档表头 + 两档（第 1 档末尾是全角冒号） ----

def test_real_raphael_tier_has_both_tiers():
    unit = real_unit(7012)
    out = attach_real(unit, 7012, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    inline = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item]
    tier = [p for p in inline if len(p["triggers"]) == 2 and
            all(t["when"] == "出手结算后" for t in p["triggers"])]
    assert len(tier) == 1
    first, second = tier[0]["triggers"]
    assert first["if"]["owner.actions_round_eq"] == {"eq": 1, "skill_kind": "ultimate"}
    assert first["target"] == "己阵生命值上限最高2位"
    assert first["do"][0] == {"effect": "改计数", "name": "格挡之力", "value": 400}
    assert first["do"][1] == {"effect": "加灵盾", "target_block_power": 5000}
    assert second["if"]["owner.actions_round_gte"] == {"gte": 2, "skill_kind": "ultimate"}
    assert second["do"] == [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 4,
                             "side": "己阵"}]


# ---- 3. 7346 塔梨：开战即持有 5 次[危机信号] ----

def test_real_tali_owns_five_crisis_signal_charges():
    unit = real_unit(7346)
    out = attach_real(unit, 7346, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    entry = [item for item in unit["plugins"]
             if (item == "词条:危机信号"
                 or (isinstance(item, dict) and item.get("id") == "词条:危机信号"
                     and item.get("params") == {"hits": 5}))]
    assert len(entry) == 1
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 6)], ENTRY_PLUGINS)
    engine.begin()
    status = engine.statuses.get("0:7346", "危机信号")
    assert status is not None and status.charges == 5


# ---- 4. 7237：「拥有5~6点：…[连携]」是分档行，由精灵插件实现，不再按拥有[X]扫出词条 ----

def test_real_dragon_tier_line_is_not_an_owned_entry():
    unit = real_unit(7237)
    out = attach_real(unit, 7237, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    assert "精灵:7237:圣裁灵力" in _plugin_ids(unit)
    assert "词条:连携" not in _plugin_ids(unit)


def test_link_entry_does_not_double_the_extra_action():
    """原文「出手后，获得1次[连携]」的精灵只多出手 1 次（只由内联积木发放一次）。"""
    unit = make_unit(0, 1, 0)
    unit["skills"]["ultimate"]["clauses"] = ["出手后，获得1次[连携]"]
    registry = dict(ENTRY_PLUGINS)
    from aoqi_sim.assemble import assemble_unit

    out = assemble_unit(unit, "", set(ENTRY_PLUGINS), ())
    assert out["clauses"] == [] and out["entries"] == []
    inline = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item][0]
    registry[inline["id"]] = load_plugin(inline)
    engine = _engine([unit, make_unit(0, 2, 1), make_unit(1, 3, 0, hp=10 ** 9)], registry)
    engine.begin()
    engine.begin_round(1)
    skill = {"id": 101, "count": 1, "multiplier": 1.0}
    engine.execute(engine.units["0:2"], "normal", skill, targets=["1:3"], applied=[0])
    before = engine.team_action_count(0)
    engine.execute(engine.units["0:1"], "ultimate", dict(skill, id=201), targets=["1:3"], applied=[0])
    engine._drain_extra()
    assert engine.team_action_count(0) == before + 2      # 本次出手 + 1 次连携


# ---- 5. 7188 白骑士：职业人数条件与持续时间 ----

def test_real_white_knight_condition_and_durations():
    unit = real_unit(7188)
    unit["sex"] = "女"
    out = attach_real(unit, 7188, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    inline = [item["plugin"] for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item]
    legend = [p for p in inline if "净邪断魄" in str(p["source"]["text"])][0]
    trigger = legend["triggers"][0]
    assert trigger["if"]["team.job_count_cmp"] == {"left": ["神攻"], "op": "lte", "right": 1}
    assert trigger["when"] == "开战"
    assert "duration" not in trigger["do"][0]                       # [净邪断魄]永久
    assert trigger["do"][1]["duration"] == {"unit": "大回合", "left": 1}   # [隐身]1 个大回合


def test_real_white_knight_runs_with_one_attacker():
    unit = real_unit(7188, job=21)
    unit["sex"] = "女"
    attach_real(unit, 7188, ENTRY_PLUGINS)
    engine = _engine([unit, make_unit(0, 2, 1, job=24), make_unit(1, 3, 0)], ENTRY_PLUGINS)
    engine.begin()
    engine.begin_round(1)
    assert engine.statuses.has("0:7188", "净邪断魄")
    assert engine.statuses.has("0:7188", "隐身")


# ---- 6. 7396 元素极：前 3 个大回合各挂一份独立计时 ----

def test_real_element_extreme_stacks_per_timer_round():
    """真实天命原文：前 3 个大回合各挂一份独立计时。

    第 4 批之后：「每个大回合开始时层数清空」已实现（G2），第 2 个大回合只保留该回合内
    两份计时各触发一次的 2 层；灵盾照常累加（250 + 500）。
    """
    unit = real_unit(7396)
    unit["panel"]["生命"] = 1000
    out = attach_real(unit, 7396, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    engine = _engine([unit, make_unit(1, 9, 0, hp=10 ** 6)], ENTRY_PLUGINS)
    engine.begin()
    engine.begin_round(1)
    assert len(engine.statuses.get_all("0:7396", "无极灵力·计时")) == 1
    engine.end_turn(0)
    assert engine.statuses.stacks("0:7396", "无极灵力") == 1
    engine.begin_round(2)
    assert not engine.statuses.has("0:7396", "无极灵力")
    engine.end_turn(0)
    assert engine.statuses.stacks("0:7396", "无极灵力") == 2
    assert engine.units["0:7396"].shield == 750


# ---- 7. 7110 希里欧斯：一份计时只回一次血 ----

def test_real_hilod_heals_once_per_timer():
    unit = real_unit(7110)
    unit["panel"]["生命"] = 1000
    unit["sex"] = "女"
    out = attach_real(unit, 7110, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    females = [make_unit(0, n, n, sex="女", hp=1000) for n in range(2, 9)]
    engine = _engine([unit] + females + [make_unit(1, 9, 0, hp=1000)], ENTRY_PLUGINS)
    engine.begin()
    for state in engine.units.values():
        if state.team == 0:
            state.hp = 1000
    engine.units["0:3"].hp = 100
    engine.units["0:7110"].hp = 500
    engine.begin_round(1)
    engine.end_turn(1)
    assert engine.units["0:3"].hp == 480                # 只回一份，不重复
    timer = engine.statuses.get_all("0:7110", "效果·计时")[0]
    assert timer.params["独立计时的完整回合数"] == 5      # 第 1 纵列：6 个敌阵完整回合，已结算 1 次


# ---- 8. 其余 8 只：整段装配后挂上应有的词条/子句 ----

@pytest.mark.parametrize("race,entry_id", [
    (7001, "词条:终答智慧"),
    (7061, "词条:沉梦初醒"),
    (7090, None),
    (7096, None),
    (7217, "词条:圣庭之种"),
    (7237, "精灵:7237:圣裁灵力"),
    (7253, "词条:色彩同调"),
    (7395, "词条:执辉圣骑"),
    (7514, "词条:净穹灵力"),
])
def test_real_text_attaches_expected_plugins(race, entry_id):
    unit = real_unit(race)
    out = attach_real(unit, race, ENTRY_PLUGINS)
    assert out["clauses"] == [] and out["entries"] == []
    ids = _plugin_ids(unit)
    if entry_id is not None:
        assert entry_id in ids
    inline = [item for item in unit["plugins"]
              if isinstance(item, dict) and "plugin" in item]
    assert inline, "该精灵至少应有一个可翻译的内联子句"
    for item in inline:
        load_plugin(item["plugin"])                     # 译文本身必须是合法插件
