"""处理器 race7127（终夜狂欢·伏妖）的单元测试，全部用合成数据。"""
from aoqi_sim.engine import Engine
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

_SOULS = {"通灵之魂": {"value": 0, "max": None}}
# 通灵技 807127 原文：收魂、触发与通灵效果由通用通灵管理器负责（aoqi_sim/psychic_runtime.py）
PSYCHIC_807127 = ("每集齐12点通灵之魂，触发通灵：化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%生命值上限的灵盾值"
                  "（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；\n通灵之魂收集方式：\n"
                  "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
                  "2.敌阵精灵首次获得无法行动效果时，己阵获得6点通灵之魂；后续获得无法行动效果时，己阵获得4点通灵之魂")


def _psychic():
    spec, unmodeled = parse_psychic(PSYCHIC_807127)
    assert spec is not None and unmodeled == []
    return {"skill_id": 807127, "spec": spec, "form": None}


def _battle(souls=0, crit=0.0):
    fu = make_unit(1, 9, 0, race_id=7127, handlers=["handler:7127"], psychic=_psychic(), hp=1000)
    fu["panel"]["暴击率"] = crit
    eng = Engine(make_input([make_unit(0, 1, 0, hp=3000), fu],
                            resources={"0": {}, "1": {"通灵之魂": {"value": souls, "max": None}}}), {})
    eng.halt_on_end = False                        # 逐个核对效果时不让战斗提前结束
    eng.begin()
    return eng, eng.units["1:9"]


def _damage(eng, value):
    """由敌阵 0:1 攻击伏妖，按给定伤害扣血（用于手动触发死亡）。"""
    eng.strike("0:1", "1:9", 1.0, "测试", applied_value=value)


def test_legend_grants_all_damage_up_by_crit_rate():
    eng, fu = _battle(crit=0.5)
    # 引擎只读取面板加成与「固伤提升」状态，处理器只能挂[全伤提升]状态（不会进入伤害公式，见文件头）
    assert eng.statuses.get("1:9", "全伤提升").params["value"] == 194    # floor(0.5 × 388)
    assert fu.flat["伤害提升"] == 0
    assert eng.units["0:1"].flat["伤害提升"] == 0


def test_first_death_of_ally_grants_two_souls_and_counts_once():
    eng, _ = _battle()
    _damage(eng, 3000)                             # 打死伏妖自己，触发己阵的「首次死亡」
    assert eng.resources[1]["通灵之魂"]["value"] == 2
    eng.fire("首次死亡", actor=eng.units["0:1"], target=eng.units["1:9"])
    assert eng.resources[1]["通灵之魂"]["value"] == 2          # 同一单位只计一次


def test_first_death_of_other_ally_grants_two_souls():
    fu = make_unit(1, 9, 0, race_id=7127, handlers=["handler:7127"], psychic=_psychic(), hp=10 ** 6)
    mate = make_unit(1, 8, 1, hp=1000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), fu, mate],
                            resources={"0": {}, "1": dict(_SOULS)}), {})
    eng.halt_on_end = False
    eng.begin()
    dead = eng.units["1:8"]
    dead.hp, dead.alive = 0, False
    eng.fire("首次死亡", actor=eng.units["0:1"], target=dead)
    assert eng.resources[1]["通灵之魂"]["value"] == 2          # 己阵每位精灵首次死亡各 2 点
    eng.fire("首次死亡", actor=eng.units["0:1"], target=dead)
    assert eng.resources[1]["通灵之魂"]["value"] == 2          # 同一单位只计一次


def test_enemy_incapacitate_grants_six_then_four_souls():
    eng, _ = _battle()
    enemy = eng.units["0:1"]
    eng.add_status(enemy.uid, _lock(), "测试")
    eng.fire("受击", actor=eng.units["1:9"], target=enemy)
    assert eng.resources[1]["通灵之魂"]["value"] == 6          # 首次无法行动 6 点
    eng.fire("受击", actor=eng.units["1:9"], target=enemy)
    assert eng.resources[1]["通灵之魂"]["value"] == 10         # 后续每次 4 点


def test_enemy_without_incapacitate_grants_no_souls():
    eng, _ = _battle()
    enemy = eng.units["0:1"]
    eng.fire("受击", actor=eng.units["1:9"], target=enemy)
    assert eng.resources[1]["通灵之魂"]["value"] == 0


def test_souls_grant_psychic_form_and_extra_turn():
    eng, fu = _battle(souls=12)
    assert fu.shield == 0                          # 阈值型在完整回合结束后才判定（研究：806250 37/37）
    eng.end_turn(0)                                # 任一方的完整回合结束都判定
    assert fu.shield == 300
    assert eng.counter("1:9", "通灵次数") == 1
    assert eng.queue.immediate == [(1, "1:9")]      # 立刻出手 1 次：通灵回合（完整回合后立即开始）
    assert eng.resources[1]["通灵之魂"]["value"] == 0


def test_psychic_shield_uses_panel_life_not_opening_max_hp():
    eng, _ = _battle_with_life_snapshot(has_panel=True)

    assert eng.units["1:9"].shield == 1200000       # floor(4,000,000 × 30%)


def test_psychic_shield_falls_back_to_opening_max_hp_without_panel():
    eng, _ = _battle_with_life_snapshot(has_panel=False)

    assert eng.units["1:9"].shield == 1215000       # floor(4,050,000 × 30%)


def _battle_with_life_snapshot(has_panel):
    fu = make_unit(1, 9, 0, race_id=7127, handlers=["handler:7127"], psychic=_psychic(), hp=4000000)
    fu["initial"] = {"max_hp": 4050000, "hp": 4050000, "vigour": 0}
    if not has_panel:
        fu["panel"] = None
    mate = make_unit(1, 8, 1, hp=3000000)
    enemy = make_unit(0, 1, 0, hp=10000000)
    eng = Engine(make_input([enemy, fu, mate],
                            resources={"0": {}, "1": {"通灵之魂": {"value": 10, "max": None}}}), {})
    eng.halt_on_end = False
    eng.begin()
    dead = eng.units["1:8"]
    dead.hp, dead.alive = 0, False
    eng.fire("首次死亡", actor=eng.units["0:1"], target=dead)
    eng.end_turn(1)
    return eng, eng.units["1:9"]


def test_no_psychic_form_below_twelve_souls():
    eng, fu = _battle(souls=11)
    eng.end_turn(1)
    assert eng.counter("1:9", "通灵次数") == 0
    assert fu.shield == 0
    assert eng.resources[1]["通灵之魂"]["value"] == 11


def test_soul_gain_triggers_psychic_form_mid_battle():
    fu = make_unit(1, 9, 0, race_id=7127, handlers=["handler:7127"], psychic=_psychic(), hp=10 ** 6)
    mate = make_unit(1, 8, 1, hp=1000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), fu, mate],
                            resources={"0": {}, "1": {"通灵之魂": {"value": 10, "max": None}}}), {})
    eng.halt_on_end = False
    eng.begin()
    dead = eng.units["1:8"]
    dead.hp, dead.alive = 0, False
    eng.fire("首次死亡", actor=eng.units["0:1"], target=dead)   # 己阵单位死亡：+2 点，集齐 12 点
    assert eng.counter("1:9", "通灵次数") == 0                 # 到完整回合结束才判定
    eng.end_turn(1)
    assert eng.counter("1:9", "通灵次数") == 1
    assert eng.units["1:9"].shield == 300000       # 30% 生命值上限
    assert eng.resources[1]["通灵之魂"]["value"] == 0


def test_legend_grants_power_points_in_first_rounds():
    eng, _ = _battle()
    eng.begin_round(1)
    assert eng.counter("1:9", "伏妖之力") == 1
    assert eng.counter("1:9", "虚无之力") == 3
    eng.begin_round(2)
    eng.begin_round(3)
    assert eng.counter("1:9", "伏妖之力") == 3
    assert eng.counter("1:9", "虚无之力") == 9
    eng.begin_round(4)
    assert eng.counter("1:9", "伏妖之力") == 3     # 只有前 3 个大回合
    assert eng.counter("1:9", "虚无之力") == 9


def test_unsupported_recorded_at_start():
    eng, _ = _battle()
    messages = "；".join(x["message"] for x in eng.unsupported_list)
    for item in ("[伏妖之力]", "[虚无之力]", "[灵力枷锁]", "隐身"):
        assert item in messages
    assert all(x["source"] == "处理器 伏妖 race7127" for x in eng.unsupported_list)


def test_full_run_smoke():
    fu = make_unit(1, 9, 0, race_id=7127, handlers=["handler:7127"], psychic=_psychic(), hp=10 ** 6)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), fu]), {})
    res = eng.run()
    assert res["rounds"] >= 1 and res["winner"] in (0, 1)


def _lock():
    """无法行动的替身：控制类状态名之一（引擎还没有「无法行动」状态）。"""
    return Status("灵力枷锁", "测试", tags=("灵初", "负面", "控制"))
