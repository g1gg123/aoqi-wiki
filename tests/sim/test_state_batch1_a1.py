"""专用状态第 1 批 A1：精确子句装配与关键机制合成测试。"""
from pathlib import Path

import pytest

from aoqi_sim.assemble import SPIRIT_PLUGINS, assemble_unit
from aoqi_sim.clauses import translate_partial
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin, select
from aoqi_sim.status import Status
from aoqi_sim.skills import parse_skill
from tests.sim.simbuild import make_input, make_unit


REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRY_PLUGINS = load_dir(str(REPO_ROOT / "plugins" / "entries"))
SPIRIT_PLUGIN_DATA = load_dir(str(REPO_ROOT / "plugins" / "spirits"))


CLAUSES = [
    (6481, "S", "legend", "进入战斗时，若与神运或灵初终湮神同时上阵，令自身获得[斗志昂扬]（持续3个己阵完整回合，自身死亡后失效），并在第2个大回合开始时，令终湮神获得与泰德相同强度的[受伤降低]与[伤害提升]"),
    (6532, "SSS", "ultimate", "出手前，令目标所在纵列所有存活精灵合计获得3次[气势之种]与[灵盾之种]（分别持续1次受击）"),
    (6547, "SS", "ultimate", "出手后，获得4次[金玉团子]"),
    (6558, "S", "ultimate", "出手后，令自身获得自身30%基础生命值上限的灵盾值（可触发3次；首次触发时额外令己阵生命值最低的1位存活精灵获得自身30%基础生命值上限的灵盾值）"),
    (6575, "A", "ultimate", "出手后，获得[连击]、400点[格挡之力]（可触发3次）、[八卦迷阵]（持续1次受击）"),
    (6612, "SSS", "legend", "前3个大回合开始时，献祭自身50万点生命值令敌阵使用的精灵中存活且极限战斗力最低的1位获得[灵力枷锁]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）"),
    # 6621 的旧登记「自身死亡后失去上述效果」随 20261120 官方改写一起删除（新文本由通用句式覆盖）
    (6686, "SS", "ultimate", "攻击各横排最靠前的敌人，合计造成900%攻击伤害"),
    (6699, "S", "ultimate", "出手后，令自身获得[连击]，令目标同横排气势最高的1位存活精灵获得[超杀封印]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效；可触发3次）"),
    (6711, "SSS", "ultimate", "出手后，获得自身100%基础生命值上限的灵盾值（可触发3次）、[集中·全体]（持续2个敌阵完整回合）、1次[天权圣令]"),
    (6761, "S", "legend", "进入战斗时，令自身获得自身100%基础生命值上限的灵盾值，令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得[擎天庇佑]和[伤害提升·40%]（需消耗目标220点[强化之力]，否则失效）"),
    (6790, "S", "ultimate", "出手后，获得1次[苍芜灵力]（可触发3次）"),
    (6853, "S", "ultimate", "辅助己阵所有精灵，获得1次[暴击蓄力·40%]"),
    (6868, "SSS", "legend", "进入战斗时，令己阵所有精灵获得[轮回跃境]"),
    (6909, "SS", "ultimate", "出手后，令目标降低气势100点（目标可消耗165点[抵抗之力]令该效果无效），并令己阵在每个己阵完整回合结束后获得200点[闪避灵力]（持续3个完整回合，可触发3次）"),
    (6924, "S", "ultimate", "出手后，令己阵在每个己阵完整回合结束后获得400点[闪避灵力]（持续3个完整回合，可触发3次）"),
]


def _unit(race, source, clause, *, skills=None, legend=None):
    parsed = parse_skill(clause) if source in ("normal", "ultimate") else {"attack": None, "clauses": []}
    normal = {"id": 100 + race, "count": 1, "multiplier": 2.0, "clauses": []}
    ultimate = {"id": 200 + race, "count": 1, "multiplier": 2.0, "clauses": []}
    if source == "ultimate":
        if parsed["attack"] is not None:
            ultimate.update(parsed["attack"])
        ultimate["clauses"] = parsed["clauses"] or ([clause] if parsed["attack"] is None else [])
    return {"uid": "0:%d" % race, "team": 0, "fighter_id": race, "race_id": race,
            "base_race_id": race, "name": "合成精灵%d" % race, "slot": 0,
            "panel": {"生命": 1000000, "速度": 100, "超物攻": 1000, "超魔攻": 500,
                      "超物防": 100, "超魔防": 100, "暴击率": 0.5,
                      "防暴率": 0, "格挡率": 0, "破击率": 0, "起始气势": 0},
            "skills": skills or {"normal": normal, "ultimate": ultimate},
            "relation": None, "plugins": [], "tags": [], "initial": None}


def _translated_plugin(clause, source, plugin_id="batch1.inline"):
    plugin, leftovers = translate_partial(clause, source, plugin_id)
    assert plugin is not None and not leftovers
    load_plugin(plugin)  # 验证译文结构；inline 插件交给 Engine 以原始结构装配
    return plugin


def _engine_with_plugin(plugin, owner, friends=(), enemies=()):
    owner.setdefault("plugins", []).append({"id": plugin["id"], "plugin": plugin})
    return Engine(make_input([owner] + list(friends) + list(enemies)), dict(ENTRY_PLUGINS),
                  handlers={}, scene_handlers={})


@pytest.mark.parametrize("race,quality,source,clause", CLAUSES)
def test_every_last_spirit_clause_is_covered_by_exact_assembly(race, quality, source, clause):
    unit = _unit(race, source, clause, legend=clause if source == "legend" else None)
    desc = clause if source == "legend" else ""
    result = assemble_unit(unit, desc, set(), ())
    assert not result["clauses"]


@pytest.mark.parametrize("race,index", [(6481, 0)])
def test_spirit_register_text_exactly_matches_attached_clause(race, index):
    clause = CLAUSES[index][3]
    registered = [text for _pid, text in SPIRIT_PLUGINS.get(race, ())]
    assert clause in registered


def test_finna_attack_rule_selects_frontmost_live_enemy_in_each_row():
    skill = parse_skill(CLAUSES[6][3])["attack"]
    assert skill["target_rule"] == {"kind": "各横排首位"}
    # 20261120 官方改为「合计造成900%攻击伤害」：3 个自然位按实际段数平分（每段 300%）
    assert skill["count"] == 3 and skill["split_total"] == 9.0
    assert skill["multiplier"] == pytest.approx(3.0)
    owner = make_unit(0, 1, 0)
    enemies = [make_unit(1, fid, slot) for fid, slot in enumerate((0, 3, 1, 4, 2, 8), 2)]
    engine = Engine(make_input([owner] + enemies), {}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.pick_targets(engine.units["0:1"], skill, 3) == ["1:2", "1:4", "1:6"]


def test_finna_attack_rule_skips_hidden_rows_and_front_units():
    skill = parse_skill(CLAUSES[6][3])["attack"]
    owner = make_unit(0, 1, 0)
    enemies = [make_unit(1, fid, slot) for fid, slot in enumerate((0, 3, 1, 4, 2, 8), 2)]
    engine = Engine(make_input([owner] + enemies), {}, handlers={}, scene_handlers={})
    engine.begin()
    for uid in ("1:2", "1:4", "1:5", "1:6"):
        engine.add_status(uid, Status("隐身", "合成测试"), "合成测试")
    assert engine.pick_targets(engine.units["0:1"], skill, 3) == ["1:3", "1:7"]


def test_finna_attack_rule_applies_concentration_redirects():
    """2026-11-18 真机 2/2 实证（206686）：[集中·全体] 下各横排首位 3 个自然位全部并段到持有者。"""
    skill = parse_skill(CLAUSES[6][3])["attack"]
    owner = make_unit(0, 1, 0)
    enemies = [make_unit(1, fid, slot) for fid, slot in enumerate((0, 3, 1, 4, 2, 8), 2)]
    engine = Engine(make_input([owner] + enemies), {}, handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("1:7", Status("集中·全体", "合成测试"), "合成测试")
    targets = engine.pick_targets(engine.units["0:1"], skill, 3)
    assert targets == ["1:7", "1:7", "1:7"]


def test_dead_owner_turn_end_trigger_is_suppressed_by_engine():
    plugin = load_plugin({"id": "batch1.panda", "name": "死亡後無效", "status": "待验证",
                          "triggers": [{"when": "完整回合结束后", "target": "自身",
                                        "do": [{"effect": "改计数", "name": "应未触发", "value": 1}]}]})
    owner = make_unit(0, 1, 0, plugins=["batch1.panda"], hp=100)
    enemy = make_unit(1, 2, 0, hp=100)
    engine = Engine(make_input([owner, enemy]), {plugin["id"]: plugin}, handlers={}, scene_handlers={})
    engine.begin()
    engine.units["0:1"].alive = False
    engine.end_turn(0)
    assert engine.counter("0:1", "应未触发") == 0


def test_helping_skeleton_will_parse_as_no_attack():
    skill, clauses = parse_skill(CLAUSES[11][3])["attack"], parse_skill(CLAUSES[11][3])["clauses"]
    assert skill["no_attack"] is True
    assert skill["multiplier"] == 0
    assert clauses == [CLAUSES[11][3]]


def test_ted_full_turn_state_caps_and_round_two_copies_aggregate_values():
    clause = CLAUSES[0][3]
    ted = _unit(6481, "legend", clause)
    terminal = make_unit(0, 2, 3, race_id=9000, base_race_id=7580)
    foe = make_unit(1, 3, 0)
    ted["plugins"].append("精灵:6481:泰德")
    registry = dict(ENTRY_PLUGINS)
    registry.update(SPIRIT_PLUGIN_DATA)
    engine = Engine(make_input([ted, terminal, foe]), registry, handlers={}, scene_handlers={})
    engine.begin()
    engine.end_turn(0)
    engine.end_turn(1)
    assert engine.units["0:6481"].mod("伤害提升") == pytest.approx(0.4)
    assert engine.units["0:6481"].mod("受伤减少") == pytest.approx(0.2)
    engine.begin_round(2)
    assert engine.units["0:2"].mod("伤害提升") == pytest.approx(0.4)
    assert engine.units["0:2"].mod("受伤减少") == pytest.approx(0.2)
    copied = engine.statuses.get("0:2", "伤害提升")
    assert copied.params["source_uid"] == "0:6481"
    ted_state = engine.units["0:6481"]
    ted_state.alive, ted_state.hp = False, 0
    engine.fire("首次死亡", actor=engine.units["1:3"], target=ted_state)
    assert not engine.statuses.has(ted_state.uid, "斗志昂扬")


def test_vertical_seed_distribution_and_both_hit_rewards():
    clause = CLAUSES[1][3]
    plugin = _translated_plugin(clause, "ultimate")
    owner = make_unit(0, 1, 0, hp=1000000, pa=2, ma=1, ultimate=0.1)
    first = make_unit(1, 2, 0, hp=1000000, pa=1, ma=1)
    # 「目标所在纵列」= 同一纵深（slot // 3），第 1 纵列是格子 0/1/2（用户 2026-10-08 确认的纵列编号修正）
    behind = make_unit(1, 3, 1, hp=1000000, pa=1, ma=1)
    engine = _engine_with_plugin(plugin, owner, enemies=(first, behind))
    engine.begin()
    actor = engine.units["0:1"]
    engine.execute(actor, "ultimate", {"id": 201, "count": 1, "multiplier": 0.1},
                   targets=["1:2"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.statuses.has("0:1", "气势补给")
    # [灵盾之种] 的「受到攻击后令攻击者获得50万点灵盾值」**真机零命中**（R2-A3 2026-11-27：
    # 803 份战报 / 113,777 条记录无一次 50 万灵盾获得、显示串 40152 也未出现），按原文数值结算
    # 会给战报白送灵盾，所以 `结算灵盾之种` 只消耗状态、不落数值（见 aoqi_sim/effects.py）。
    assert engine.units["0:1"].shield == 0
    assert any(e.get("type") == "不支持" and "灵盾之种" in e.get("message", "")
               for e in engine.log)
    assert engine.statuses.get("1:2", "气势之种").charges == 1
    assert engine.statuses.get("1:2", "灵盾之种").charges == 1
    assert engine.statuses.get("1:3", "气势之种").charges == 1
    assert engine.statuses.get("1:3", "灵盾之种").charges == 1
    before_supply = actor.vigour
    engine.begin_round(1)
    assert actor.vigour == before_supply + 50
    assert not engine.statuses.has(actor.uid, "气势补给")


def test_vigour_supply_applies_and_expires_at_next_big_round_start():
    owner = make_unit(0, 1, 0, start_vigour=10)
    foe = make_unit(1, 2, 0)
    engine = Engine(make_input([owner, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    unit = engine.units["0:1"]
    before = unit.vigour
    engine.add_status(unit.uid, Status("气势补给", "合成测试", params={"value": 50}), "合成测试")
    engine.begin_round(1)
    assert unit.vigour == before + 50
    assert not engine.statuses.has(unit.uid, "气势补给")


def test_jinyu_borrowed_crit_moves_once_and_is_lost_if_no_crit():
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    owner["panel"]["暴击率"] = 0.5
    ally = make_unit(0, 2, 1, hp=1000, pa=2, ma=1)
    foe = make_unit(1, 3, 0, hp=1000000, pa=2, ma=1)
    engine = Engine(make_input([owner, ally, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("金玉团子", "合成测试", charges=4,
                                   tags=("灵初", "正面")), "合成测试")
    actor = engine.units["0:2"]
    engine.execute(actor, "normal", actor.spec["skills"]["normal"], targets=["1:3"],
                   judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.units["0:1"].mod("暴击率") == pytest.approx(-0.2)
    assert engine.units["0:2"].mod("暴击率") == pytest.approx(0)
    assert engine.statuses.get("0:1", "金玉团子").charges == 3


def test_jinyu_spends_a_charge_even_when_owner_has_no_crit_to_lend():
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    ally = make_unit(0, 2, 1, hp=1000, pa=1, ma=1)
    foe = make_unit(1, 3, 0, hp=1000000, pa=1, ma=1)
    engine = Engine(make_input([owner, ally, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("金玉团子", "合成测试", charges=4,
                                    tags=("灵初", "正面")), "合成测试")
    engine.execute(engine.units["0:2"], "normal", engine.units["0:2"].spec["skills"]["normal"],
                   targets=["1:3"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.statuses.get("0:1", "金玉团子").charges == 3
    assert engine.units["0:2"].mod("暴击率") == pytest.approx(0)


def test_hilod_shield_grants_once_to_lowest_ally_then_self_three_times():
    plugin = _translated_plugin(CLAUSES[3][3], "ultimate")
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1, ultimate=0.1)
    ally = make_unit(0, 2, 1, hp=1000, pa=1, ma=1)
    foe = make_unit(1, 3, 0, hp=1000000, pa=1, ma=1)
    engine = _engine_with_plugin(plugin, owner, friends=(ally,), enemies=(foe,))
    engine.begin()
    engine.units["0:2"].hp = 500
    for _ in range(2):
        engine.execute(engine.units["0:1"], "ultimate", {"id": 201, "count": 1, "multiplier": 0.1},
                       targets=["1:3"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert engine.units["0:1"].shield == 600
    assert engine.units["0:2"].shield == 300


def test_an_sacrifices_without_damage_formula_and_locks_minimum_power_enemy():
    plugin = _translated_plugin(CLAUSES[5][3], "legend")
    owner = make_unit(0, 1, 0, hp=1000000, pa=1, ma=1)
    first = make_unit(1, 2, 0, hp=1000000, pa=1, ma=1, power_max=100)
    weakest = make_unit(1, 3, 1, hp=1000000, pa=1, ma=1, power_max=50)
    engine = _engine_with_plugin(plugin, owner, enemies=(first, weakest))
    engine.begin()
    engine.begin_round(1)
    assert engine.units["0:1"].hp == 500000
    assert engine.statuses.has("1:3", "灵力枷锁")
    assert not engine.statuses.has("1:2", "灵力枷锁")
    engine.units["0:1"].hp = 1
    engine.begin_round(2)
    assert engine.units["0:1"].hp == 1


def test_jiehuang_seal_uses_target_row_vigour_and_resistance_cost():
    plugin = _translated_plugin(CLAUSES[7][3], "ultimate")
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    target = make_unit(1, 2, 0, hp=1000000, pa=1, ma=1, start_vigour=10)
    row_high = make_unit(1, 3, 3, hp=1000000, pa=1, ma=1, start_vigour=60)
    row_high["panel"]["抵抗之力"] = 264
    other_row = make_unit(1, 4, 1, hp=1000000, pa=1, ma=1, start_vigour=100)
    engine = _engine_with_plugin(plugin, owner, enemies=(target, row_high, other_row))
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", {"id": 201, "count": 1, "multiplier": 0.1},
                   targets=["1:2"], judgments=[{"critical": False, "block": False, "dodge": False}])
    assert not engine.statuses.has("1:3", "超杀封印")
    assert engine.powers[("1:3", "抵抗之力")] == 0
    assert not engine.statuses.has("1:4", "超杀封印")


@pytest.mark.parametrize("blocked", [False, True])
def test_bagua_mystery_lowers_or_absorbs_soul_after_one_hit(blocked):
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    foe = make_unit(1, 2, 0, hp=1000, pa=1, ma=1)
    engine = Engine(make_input([owner, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.change_resource(1, "通灵之魂", 6, "合成测试")
    engine.add_status("0:1", Status("八卦迷阵", "合成测试", charges=1,
                                    tags=("灵初", "正面")), "合成测试")
    engine.strike("1:2", "0:1", 0.1, "合成攻击",
                  judgment={"critical": False, "block": blocked, "dodge": False}, applied_value=1)
    enemy_soul = engine.resources[1]["通灵之魂"]["value"]
    own_soul = engine.resources.get(0, {}).get("通灵之魂", {}).get("value", 0)
    assert enemy_soul == 2
    assert own_soul == (4 if blocked else 0)
    assert not engine.statuses.has("0:1", "八卦迷阵")


def test_row_vigour_selector_supports_generic_count_and_stable_ties():
    owner = make_unit(0, 1, 0)
    target = make_unit(1, 2, 0, start_vigour=10)
    a = make_unit(1, 3, 3, start_vigour=50)
    b = make_unit(1, 4, 6, start_vigour=50)
    other_row = make_unit(1, 5, 1, start_vigour=100)
    engine = Engine(make_input([owner, target, a, b, other_row]), {}, handlers={}, scene_handlers={})
    engine.begin()
    chosen = select("目标同横排气势最高2位", {},
                    {"team": 0, "owner": engine.units["0:1"], "target": engine.units["1:2"]},
                    engine.units)
    assert chosen == ["1:3", "1:4"]


def test_ted_only_recognizes_terminal_god_base_race_7580():
    ted = _unit(6481, "legend", CLAUSES[0][3])
    other_terminal = make_unit(0, 2, 3, race_id=7573, base_race_id=7573)
    ted["plugins"].append("精灵:6481:泰德")
    registry = dict(ENTRY_PLUGINS)
    registry.update(SPIRIT_PLUGIN_DATA)
    engine = Engine(make_input([ted, other_terminal, make_unit(1, 3, 0)]), registry,
                    handlers={}, scene_handlers={})
    engine.begin()
    assert not engine.statuses.has("0:6481", "斗志昂扬")


def test_tianquan_instances_trigger_after_two_enemy_turn_ends():
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    contract = make_unit(0, 2, 3, hp=1000, pa=1, ma=1, job=24,
                         relation={"kind": "契约", "owner": "0:1"})
    foe = make_unit(1, 3, 0)
    engine = Engine(make_input([owner, contract, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.units["0:1"].shield = 1
    for _ in range(2):
        engine.add_status("0:1", Status("天权圣令", "合成测试",
                                         duration={"unit": "对方完整回合", "left": 2}), "合成测试")
    engine.end_turn(1)
    assert engine.units["0:2"].shield == 0
    engine.end_turn(1)
    assert engine.units["0:2"].shield == 1000
    assert not engine.statuses.has("0:1", "天权圣令")


def test_tianquan_applies_to_every_contract_by_its_job():
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    shield_contract = make_unit(0, 2, 3, hp=1000, pa=1, ma=1, job=24,
                                relation={"kind": "契约", "owner": "0:1"})
    speed_contract = make_unit(0, 4, 6, hp=1000, pa=1, ma=1, job=21,
                               relation={"kind": "召唤", "owner": "0:1"})
    foe = make_unit(1, 3, 0)
    engine = Engine(make_input([owner, shield_contract, speed_contract, foe]), dict(ENTRY_PLUGINS),
                    handlers={}, scene_handlers={})
    engine.begin()
    engine.units["0:1"].shield = 1
    engine.add_status("0:1", Status("天权圣令", "合成测试",
                                     duration={"unit": "对方完整回合", "left": 2}), "合成测试")
    engine.end_turn(1)
    engine.end_turn(1)
    assert engine.units["0:2"].shield == 500
    assert engine.statuses.has("0:4", "待发连携")


def test_atlas_paid_protection_transfers_direct_damage_shield_from_source():
    """6761 开战把[擎天庇佑]+[伤害提升·40%]发给同横排双防最低的队友，代价由**收件人**付。

    收件人池设 440 = **每状态 220 × 2**（r30/r31 六场真机推定：两状态各计一次费，
    见 docs/research/2026-11-17-926761按状态计费-实现说明.md）；付不起 440 时两个状态都不发。
    """
    plugin = _translated_plugin(CLAUSES[9][3], "legend")
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1)
    protected = make_unit(0, 2, 3, hp=1000, pa=1, ma=1, pd=10, md=10)
    protected["panel"]["强化之力"] = 440          # 每状态 220 × 2（B 级推定）
    foe = make_unit(1, 3, 0, hp=1000, pa=1, ma=1)
    engine = _engine_with_plugin(plugin, owner, friends=(protected,), enemies=(foe,))
    engine.begin()
    assert engine.statuses.has("0:2", "擎天庇佑")
    assert engine.powers[("0:2", "强化之力")] == 0
    engine.strike("1:3", "0:2", 0.1, "合成攻击",
                  judgment={"critical": False, "block": False, "dodge": False}, applied_value=100)
    assert engine.units["0:1"].shield == 900
    assert engine.units["0:2"].shield == 100


def test_ares_cumulative_hit_reward_selects_behind_ally_and_pays_only_for_reserve():
    owner = make_unit(0, 1, 0, hp=1000000, pa=1, ma=1)
    friend = make_unit(0, 2, 3, hp=1000000, pa=1, ma=1)
    friend["panel"]["强化之力"] = 220
    foe = make_unit(1, 3, 0, hp=1000000, pa=600, ma=100)
    engine = Engine(make_input([owner, friend, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("苍芜灵力", "合成测试", charges=3,
                                    tags=("灵初", "正面")), "合成测试")
    for _ in range(3):
        engine.strike("1:3", "0:1", 2.0, "合成受击",
                      judgment={"critical": False, "block": False, "dodge": False})
    assert engine.statuses.has("0:2", "回气储备")
    assert engine.statuses.has("0:2", "待发连携")
    assert engine.statuses.has("0:2", "生命补给")
    assert engine.powers[("0:2", "强化之力")] == 0
    assert engine.statuses.get("0:1", "苍芜灵力").charges == 2


def test_ares_cumulative_hit_discards_overflow_after_one_threshold_trigger():
    owner = make_unit(0, 1, 0, hp=1000000, pa=1, ma=1)
    friend = make_unit(0, 2, 3, hp=1000000, pa=1, ma=1)
    friend["panel"]["强化之力"] = 220
    foe = make_unit(1, 3, 0, hp=1000000, pa=1, ma=1)
    engine = Engine(make_input([owner, friend, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.add_status("0:1", Status("苍芜灵力", "合成测试", charges=3,
                                    tags=("灵初", "正面")), "合成测试")
    engine.strike("1:3", "0:1", 8.0, "合成受击",
                  judgment={"critical": False, "block": False, "dodge": True}, applied_value=0)
    assert engine.counter("0:1", "苍芜累计") == 0
    assert engine.statuses.get("0:1", "苍芜灵力").charges == 2
    assert engine.statuses.has("0:2", "回气储备")
    assert engine.statuses.has("0:2", "待发连携")
    assert engine.statuses.has("0:2", "生命补给")


def test_archangel_no_attack_action_grants_crit_charge_without_strike_events():
    clause = CLAUSES[11][3]
    parsed = parse_skill(clause)
    plugin = _translated_plugin(clause, "ultimate")
    ultimate = dict(parsed["attack"], id=201)
    owner = make_unit(0, 1, 0, skills={"normal": {"id": 101, "multiplier": 1.0},
                                       "ultimate": ultimate})
    owner["plugins"].append({"id": plugin["id"], "plugin": plugin})
    ally = make_unit(0, 2, 1)
    foe = make_unit(1, 3, 0)
    engine = Engine(make_input([owner, ally, foe]), dict(ENTRY_PLUGINS), handlers={}, scene_handlers={})
    engine.begin()
    engine.execute(engine.units["0:1"], "ultimate", ultimate, targets=["1:3"])
    assert engine.statuses.has("0:1", "暴击蓄力")
    assert engine.statuses.has("0:2", "暴击蓄力")
    assert not any(item.get("type") in ("伤害", "攻击前", "受击后") for item in engine.log)


def test_cycle_states_adjust_and_consume_first_death_soul_gain():
    psychic = {"skill_id": 92, "form": None,
               "spec": {"trigger": {"kind": "threshold", "n": 999}, "cap": 999,
                        "effect": {"shield": {"rate": 0.3, "base": "base_hp"},
                                   "revive": {"rate": 0.3, "base": "base_hp"},
                                   "clear": [], "form": False, "extra_turn": False},
                        "rules": [{"type": "首次死亡", "n": 2}]}}
    master = make_unit(0, 1, 0, psychic=psychic)
    dead = make_unit(0, 2, 1, hp=1000)
    foe = make_unit(1, 3, 0)
    engine = Engine(make_input([master, dead, foe]), {}, handlers={}, scene_handlers={})
    engine.begin()
    for jump, stop, expected in ((True, False, 4), (False, True, 0), (True, True, 2)):
        engine.resources[0]["通灵之魂"] = {"value": 0, "max": None}
        dead_unit = engine.units["0:2"]
        dead_unit.alive, dead_unit.hp, dead_unit.died_once = False, 0, False
        if jump:
            engine.add_status(dead_unit.uid, Status("轮回跃境", "测试"), "测试")
        if stop:
            engine.add_status(dead_unit.uid, Status("轮回止境", "测试"), "测试")
        engine.fire("首次死亡", actor=engine.units["1:3"], target=dead_unit)
        assert engine.resources[0]["通灵之魂"]["value"] == expected
        assert not engine.statuses.has(dead_unit.uid, "轮回跃境")
        assert not engine.statuses.has(dead_unit.uid, "轮回止境")
        engine.unit_counters[(master["uid"], "通灵首次死亡·0:2")] = 0


def test_dodge_team_resource_instances_tick_three_own_turns_and_cap_creation():
    plugin = _translated_plugin(CLAUSES[14][3], "ultimate")
    combined = _translated_plugin(CLAUSES[13][3], "ultimate")
    combined_timings = {effect["effect"]: trigger["when"]
                        for trigger in combined["triggers"] for effect in trigger["do"]}
    assert combined_timings["改气势"] == combined_timings["创建回合资源"] == "出手结算后"
    single_timings = [trigger["when"] for trigger in plugin["triggers"]
                      if any(effect["effect"] == "创建回合资源" for effect in trigger["do"])]
    assert single_timings == ["出手结算后"]
    owner = make_unit(0, 1, 0, hp=1000000, pa=1, ma=1)
    foe = make_unit(1, 2, 0, hp=1000000, pa=1, ma=1)
    engine = _engine_with_plugin(plugin, owner, enemies=(foe,))
    engine.begin()
    skill = {"id": 201, "count": 1, "multiplier": 0.1}
    for _ in range(4):
        engine.execute(engine.units["0:1"], "ultimate", skill, targets=["1:2"],
                       judgments=[{"critical": False, "block": False, "dodge": False}])
    assert len(engine.team_round_effects) == 3
    engine.end_turn(1)
    assert engine.resources[0].get("闪避灵力", {}).get("value", 0) == 0
    for _ in range(3):
        engine.end_turn(0)
    assert engine.resources[0]["闪避灵力"]["value"] == 3600
    assert engine.team_round_effects == []
