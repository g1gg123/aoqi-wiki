"""技能建模第 3 轮 SP 批次：抢占先机、次元锋刃、虚构灵力、连续出手、灵盾归零移除，以及对应精灵插件（合成数据）。"""
import os

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPIRITS = load_dir(os.path.join(ROOT, "plugins", "spirits"))
NO_CRIT = {"critical": False, "block": False}


def _engine(units, plugins=None):
    eng = Engine(make_input(units), plugins or {}, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    return eng


def _with(unit, *pids):
    unit["plugins"] = list(pids)
    return {pid: SPIRITS[pid] for pid in pids}


def test_preemptive_turn_acts_first_with_normal_attack():
    me = make_unit(0, 1, 1, start_vigour=80)       # 气势 130，本该放超杀
    eng = _engine([me, make_unit(0, 2, 0), make_unit(1, 9, 0, hp=10 ** 9)])
    eng.begin()
    eng.add_status("0:1", Status("抢占先机", "测试"), "测试")
    eng.first_team = 1                               # 敌方先手，抢占先机仍最先出手
    eng.begin_round(1)
    side, uid = eng.queue.take_turn()
    assert (side, uid) == (0, "0:1")
    assert eng.choose_kind(eng.units["0:1"]) == "normal" and not eng.statuses.has("0:1", "抢占先机")


def test_dimension_blade_ignores_block_against_attackers_only():
    me = make_unit(0, 1, 0)
    attacker_foe = make_unit(1, 8, 0, job=22, hp=10 ** 9)
    shield_foe = make_unit(1, 9, 1, job=24, hp=10 ** 9)
    for foe in (attacker_foe, shield_foe):
        foe["panel"]["格挡率"] = 0.5                 # 开战 300 点格挡之力，按格挡之力判定（引擎自判，不注入）
    eng = _engine([me, attacker_foe, shield_foe])
    eng.begin()
    eng.add_status("0:1", Status("次元锋刃", "测试"), "测试")
    eng.strike("0:1", "1:8", 1.0, "测试")
    eng.strike("0:1", "1:9", 1.0, "测试")
    # 打神攻不触发格挡（不扣格挡之力），打神盾照常格挡（扣倍率 × 100）
    assert eng.counter("1:8", "格挡之力") == 300 and eng.counter("1:9", "格挡之力") == 200


def test_fictional_power_shield_before_lethal_damage():
    me = make_unit(0, 1, 0, hp=1000)
    eng = _engine([me, make_unit(1, 9, 0)])
    eng.begin()
    eng.add_status("0:1", Status("虚构灵力", "测试"), "测试")
    eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 5000, "测试", {})
    u = eng.units["0:1"]
    assert u.alive and u.shield == 2000000 - 5000 and u.hp == 1000


def test_focus_removed_when_shield_hits_zero():
    me = make_unit(0, 1, 0, hp=10 ** 6)
    eng = _engine([me, make_unit(1, 9, 0)])
    eng.begin()
    eng.add_shield("0:1", 100, "测试")
    eng.add_status("0:1", Status("集中·全体", "测试", params={"until_shield_zero": 1}), "测试")
    eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 50, "测试", {})
    assert eng.statuses.has("0:1", "集中·全体")
    eng._apply_damage(eng.units["1:9"], eng.units["0:1"], 80, "测试", {})
    assert not eng.statuses.has("0:1", "集中·全体")


def test_dimension_dragon_repeats_same_skill():
    me = make_unit(0, 1, 0)
    plugins = _with(me, "精灵:6645:御界次元")
    eng = _engine([me, make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.begin()
    eng.begin_round(1)
    u = eng.units["0:1"]
    u.vigour = 130
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], judgments=[dict(NO_CRIT)], applied=[0])
    eng._drain_extra()
    kinds = [(e["kind"], e["extra"]) for e in eng.log if e["type"] == "出手"]
    assert kinds == [("ultimate", None), ("ultimate", "连续出手"), ("ultimate", "连续出手")]


def test_dimension_realm_on_enemy_death():
    me = make_unit(0, 1, 0)
    plugins = _with(me, "精灵:6645:御界次元")
    eng = _engine([me, make_unit(1, 9, 0, hp=10)], plugins)
    eng.begin()
    eng.add_status("0:1", Status("御界次元", "测试"), "测试")
    eng._apply_damage(eng.units["0:1"], eng.units["1:9"], 100, "测试", {})
    assert eng.units["0:1"].mod("暴击率") == 0.2 and eng.statuses.has("0:1", "连携储备")


def test_super_star_breath_hits_next_enemy_actor_once():
    me = make_unit(0, 1, 0, pa=10 ** 6, ma=10 ** 6)
    plugins = _with(me, "精灵:7170:超星龙息")
    eng = _engine([me, make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.begin()
    eng.add_status("0:1", Status("龙尊权能", "测试"), "测试")
    eng.begin_round(1)
    u = eng.units["0:1"]
    u.vigour = 130
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], judgments=[dict(NO_CRIT)], applied=[0])
    assert eng.statuses.has("0:1", "超星龙息")
    foe = eng.units["1:9"]
    for _ in range(2):
        eng.execute(foe, "normal", foe.spec["skills"]["normal"], targets=["0:1"], judgments=[dict(NO_CRIT)], applied=[0])
    destroys = [e for e in eng.log if e["type"] == "伤害" and e["target"] == "1:9" and e["actor"] == "0:1"
                and "插件" in str(e.get("source"))]
    assert len(destroys) == 1 and not eng.statuses.has("0:1", "超星龙息")


def test_judgment_power_destroys_living_target_and_spends_points():
    me = make_unit(0, 1, 0, pa=10 ** 6, ma=10 ** 6)
    plugins = _with(me, "精灵:7238:天刑罪裁")
    eng = _engine([me, make_unit(1, 9, 0, hp=10 ** 9)], plugins)
    eng.begin()
    eng.add_status("0:1", Status("龙尊权能", "测试"), "测试")
    eng.begin_round(1)
    assert eng.counter("0:1", "罪裁灵力") == 3 and eng.statuses.has("0:1", "抢占先机")
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"], targets=["1:9"], judgments=[dict(NO_CRIT)], applied=[0])
    assert eng.counter("0:1", "罪裁灵力") == 2 and eng.counter("0:1", "罪裁待发") == 0
    destroy = [e for e in eng.log if e["type"] == "伤害" and e["actor"] == "0:1" and "插件" in str(e.get("source"))]
    assert len(destroy) == 1


def test_wozibuxiu_switches_to_restraining_element_before_ult():
    me = make_unit(0, 1, 0, element="21")
    plugins = _with(me, "精灵:6576:我自不休")
    foe = make_unit(1, 9, 0, hp=10 ** 9, element="23")
    table = {"coeffs": {"21": {"23": 1.0}, "22": {"23": 1.3}, "23": {"23": 1.0}}, "weak": 0.7, "strong": 1.3}
    inp = make_input([me, foe], restraint=table)
    eng = Engine(inp, plugins, handlers={}, scene_handlers={})
    eng.halt_on_end = False
    eng.begin()
    eng.add_status("0:1", Status("龙尊权能", "测试"), "测试")
    u = eng.units["0:1"]
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"], targets=["1:9"], judgments=[dict(NO_CRIT)], applied=[0])
    assert u.element == "22"


def test_nephilita_fictional_soul_condition():
    """2026-11-02 t5：+1 的门控从[虚构灵力]改成[龙尊权能]（[虚构灵力]只持续 3 大回合，战报的 +1 整场持续）。"""
    me = make_unit(0, 1, 0, hp=1000, tags=["龙尊"])          # 龙尊标签 → 开战发[龙尊权能]
    plugins = _with(me, "精灵:7403:奈非利塔")
    eng = _engine([me, make_unit(1, 9, 0)], plugins)
    eng.begin()
    before = eng.resources[0].get("通灵之魂", {}).get("value", 0)
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == before + 1
    eng.units["0:1"].hp = 500
    eng.end_turn(0)
    assert eng.resources[0]["通灵之魂"]["value"] == before + 1   # 生命 + 灵盾不足基础生命，不给
