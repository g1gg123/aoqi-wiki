from pathlib import Path

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_scene_handlers
from aoqi_sim.presets import build_scene, load_preset
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


RULES = ("scene:专职强化", "scene:战意强化", "scene:同属干扰")
PAIWEI_SOURCE = "排位赛守阵规则"


def battle(defenders, enemies=None, seed=7, rules=RULES):
    enemies = enemies or [make_unit(0, 1, 0, hp=10000000, job=21, element="21")]
    units = enemies + defenders
    engine = Engine(make_input(
        units, seed=seed, handlers={"1": list(rules)},
        resources={"0": {"通灵之魂": {"value": 10, "max": None}},
                   "1": {"通灵之魂": {"value": 10, "max": None}}}), {})
    engine.begin()
    api = next(api for api in reversed(engine.handler_bindings) if api.team == 1)
    return engine, api


def defender(fid, slot, job=None, **extra):
    return make_unit(1, fid, slot, hp=1000000, job=job, **extra)


def test_specialization_requires_three_rows_and_grants_guard_shield_each_round():
    units = [defender(10, 0, 24), defender(11, 3, 22), defender(12, 6, 31),
             defender(13, 1), defender(14, 2)]
    engine, api = battle(units, rules=RULES[:1])
    guard, attack, speed = (api.unit("1:%d" % fid) for fid in (10, 11, 12))

    assert api.has_status(attack.uid, "隐身")
    assert api.has_status(speed.uid, "隐身")
    assert guard.shield == 0
    engine.begin_round(1)
    assert guard.shield == api.base_hp(guard.uid)
    engine.begin_round(2)
    assert guard.shield == api.base_hp(guard.uid) * 2

    guard.hp = 499999
    engine.fire("受击后", actor=api.unit("0:1"), target=guard)
    assert not api.has_status(attack.uid, "隐身")
    assert not api.has_status(speed.uid, "隐身")
    engine.begin_round(3)
    assert guard.shield == api.base_hp(guard.uid) * 2


def test_specialization_does_not_activate_for_two_rows_or_invalid_jobs():
    only_two_rows, api = battle([defender(10, 0, 24), defender(11, 3, 22), defender(12, 1)],
                                rules=RULES[:1])
    only_two_rows.begin_round(1)
    assert api.unit("1:10").shield == 0
    assert not api.has_status("1:11", "隐身")

    invalid_row, api = battle([defender(20, 0, 24), defender(21, 3, 31), defender(22, 6, 23),
                               defender(23, 1), defender(24, 2)], rules=RULES[:1])
    invalid_row.begin_round(1)
    assert api.unit("1:20").shield == 0
    assert not api.has_status("1:21", "隐身")
    assert not api.has_status("1:22", "隐身")


def test_willpower_grants_shields_and_source_scoped_fervor_cleanup():
    units = [defender(10, 0),
             defender(11, 1, relation={"kind": "契约", "owner": "1:10"}),
             defender(12, 2, relation={"kind": "神使", "owner": "1:10"})]
    engine, api = battle(units, rules=RULES[1:2])
    assert all(api.unit(u.uid).shield == 2000000 for u in api.units(1))

    foreign = Status("战意激增", "其他来源", params={"value": 0.25}, tags=("正面",))
    api.add_status("1:12", foreign, "其他来源")
    engine.end_turn(1)
    assert api.status("1:10", "战意激增").params["value"] == 1.0
    assert api.status("1:10", "战意激增").source == PAIWEI_SOURCE + " id 22"
    foreign_and_rule = engine.statuses.get_all("1:12", "战意激增")
    assert {status.source for status in foreign_and_rule} == {"其他来源", PAIWEI_SOURCE + " id 22"}
    assert next(status for status in foreign_and_rule if status.source == "其他来源").params["value"] == 0.25
    engine.end_turn(1)
    # zy-stack 试用（2026-10-27）之后：每个己阵完整回合结束叠 1 层，value = 层数 × 100%
    assert api.status("1:10", "战意激增").stacks == 2
    assert api.status("1:10", "战意激增").params["value"] == 2.0

    unit = api.unit("1:12")
    engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=["0:1"],
                   judgments=[{"critical": False, "block": False}], applied=[0])
    assert api.status_source("1:12", "战意激增", PAIWEI_SOURCE + " id 22") is None
    assert api.status_source("1:12", "战意激增", "其他来源").params["value"] == 0.25
    engine.end_turn(1)

    engine.destroy("0:1", "1:10", 10000000, "测试死亡")
    assert api.status("1:10", "战意激增") is None
    assert api.status("1:11", "战意激增") is None
    assert api.status("1:12", "战意激增").source == "其他来源"
    engine.end_turn(1)
    assert api.status("1:11", "战意激增").source == PAIWEI_SOURCE + " id 22"
    assert {status.source for status in engine.statuses.get_all("1:12", "战意激增")} == {
        "其他来源", PAIWEI_SOURCE + " id 22"}


def _willpower_hit(turn_ends):
    """守方经过 turn_ends 个己阵完整回合结束后普攻 1 次，返回 (预测伤害, 出手后剩余的 22 号状态)。"""
    engine, api = battle([defender(10, 0)], rules=RULES[1:2])
    for _ in range(turn_ends):
        engine.end_turn(1)
    unit = api.unit("1:10")
    predicted = engine.execute(unit, "normal", unit.spec["skills"]["normal"], targets=["0:1"],
                               judgments=[{"critical": False, "block": False}])
    return predicted[0], api.status_source("1:10", "战意激增", PAIWEI_SOURCE + " id 22")


def test_willpower_stacks_each_turn_end_and_attack_consumes_all_layers():
    # 精灵试用 zy-stack（2026-10-27）：k 层时整击倍数 = (倍率 + k) / 倍率，出手后层数清零
    base, _ = _willpower_hit(0)
    for layers in (1, 3, 9):
        damage, left = _willpower_hit(layers)
        assert left is None
        assert damage == base * (1.0 + layers) / 1.0


def test_willpower_layers_cleared_on_ally_death_then_granted_again():
    engine, api = battle([defender(10, 0), defender(11, 1)], rules=RULES[1:2])
    for _ in range(3):
        engine.end_turn(1)
    assert api.status("1:11", "战意激增").stacks == 3
    engine.destroy("0:1", "1:10", 10000000, "测试死亡")
    assert api.status("1:11", "战意激增") is None
    engine.end_turn(1)
    held = api.status("1:11", "战意激增")
    assert held.stacks == 1 and held.params["value"] == 1.0


def test_same_element_interference_changes_elements_deterministically():
    defenders = [defender(10, 0, element="22"), defender(11, 1, element="23"),
                 defender(12, 2, element="24"),
                 defender(13, 4, element="25", relation={"kind": "神使", "owner": "1:10"})]

    def run():
        engine, api = battle(defenders, seed=12345, rules=RULES[2:])
        elements = [u.element for u in api.units(1, alive=False)]
        changes = [event for event in engine.log if event.get("effect") == "属性变化"]
        return elements, changes

    first, first_changes = run()
    second, second_changes = run()
    assert first == second
    assert len(first_changes) == 3 and first_changes == second_changes
    assert len(set(first)) == 1


def test_same_element_interference_drains_souls_once_per_complete_turn():
    defenders = [defender(10, 0, element="22"), defender(11, 1, element="23"),
                 defender(12, 2, element="24")]
    enemies = [make_unit(0, 1, 0, job=21, element="21"), make_unit(0, 2, 1, element="22")]
    engine, api = battle(defenders, enemies=enemies, rules=RULES[2:])
    target = api.unit("1:10")
    attacker = api.unit("0:1")

    engine.fire("受击后", actor=attacker, target=target)
    assert api.resource(0, "通灵之魂") == 8
    engine.fire("受击后", actor=attacker, target=api.unit("1:11"))
    assert api.resource(0, "通灵之魂") == 8
    engine.end_turn(0)
    engine.fire("受击后", actor=attacker, target=target)
    assert api.resource(0, "通灵之魂") == 6


def test_same_element_interference_skips_when_three_other_matching_enemies_live():
    defenders = [defender(10, 0, element="22"), defender(11, 1, element="23"),
                 defender(12, 2, element="24")]
    enemies = [make_unit(0, fid, slot, job=21 if fid == 1 else None, element="21")
               for fid, slot in ((1, 0), (2, 1), (3, 2), (4, 3))]
    engine, api = battle(defenders, enemies=enemies, rules=RULES[2:])
    engine.fire("受击后", actor=api.unit("0:1"), target=api.unit("1:10"))
    assert api.resource(0, "通灵之魂") == 10


def test_ranked_preset_has_no_hardcoded_rules():
    root = Path(__file__).resolve().parents[2]
    preset = load_preset(root / "presets" / "排位赛.json")
    registry = load_scene_handlers()
    scene, _ = build_scene(preset, known_handlers=registry)

    # 排位防御之力接入（2026-10-27）之后：防守规则按守阵 buff_id 挂一条。
    # 预设不再写死 20/22/23 三条，改由 aoqi_sim/paiwei_buffs.py 按守阵记录的 bi 挂，
    # 战报里看不出启用了哪条，from-report 用 --defense-buff 指定。
    assert scene["handlers"]["1"] == []
    assert scene["handlers"]["0"] == []
    assert scene.get("challenger", 0) == 0
    assert preset["status"] == "待验证"
    assert "防守方规则按守阵玩家的防御之力" in preset["note"]
    assert "from-report 用 --defense-buff 指定" in preset["note"]

# ---------------------------------------------------------------- id 24 强敌限制（2026-11-27 新版）

def strong(defenders, enemies, rules=("scene:强敌限制",), round_no=1):
    """守方挂 24 处理器并进入指定大回合（新版效果在「大回合开始」才施加）。"""
    engine, api = battle(defenders, enemies=enemies, rules=rules)
    engine.begin_round(round_no)
    return engine, api


def test_strong_enemy_round_start_lowers_all_enemies_and_clears_after_two_watchers():
    """大回合开始：敌阵全员双攻各 −15 万、暴击率 −60%；最高战力 2 位各出手 1 次后立即解除。"""
    enemies = [make_unit(0, 1, 0, job=21, power_max=3000000),
               make_unit(0, 2, 1, job=22, power_max=2000000),
               make_unit(0, 3, 2, job=23, power_max=1000000)]
    engine, api = strong([defender(99, 8, 24)], enemies)
    assert api._paiwei_strong_enemy_watch == {"0:1", "0:2"}
    for uid in ("0:1", "0:2", "0:3"):
        unit = api.unit(uid)
        assert unit.flat["超物攻"] == -150000
        assert unit.flat["超魔攻"] == -150000
        assert unit.flat["暴击率"] == pytest.approx(-0.6)
        assert unit.stat("超物攻") == unit.panel["超物攻"] - 150000

    engine.fire("出手结算后", actor=api.unit("0:1"))
    assert api.unit("0:2").flat["超物攻"] == -150000          # 另一位还没出手：不得提前解除
    engine.fire("出手结算后", actor=api.unit("0:1"))           # 同一个出手两次也不能解除
    assert api.unit("0:2").flat["超物攻"] == -150000
    engine.fire("出手结算后", actor=api.unit("0:3"))           # 不在监控里的单位出手不算
    assert api.unit("0:2").flat["超物攻"] == -150000
    engine.fire("出手结算后", actor=api.unit("0:2"))
    for uid in ("0:1", "0:2", "0:3"):
        assert api.unit(uid).flat["超物攻"] == 0
        assert api.unit(uid).flat["超魔攻"] == 0
        assert api.unit(uid).flat["暴击率"] == pytest.approx(0.0)
    assert api._paiwei_strong_enemy_applied == []
    assert api._paiwei_strong_enemy_watch == set() and api._paiwei_strong_enemy_acted == set()
    assert not any(item["message"].startswith("强敌限制") for item in engine.unsupported_list)


def test_strong_enemy_new_round_refreshes_without_stacking():
    """上回合未解除的减益在新大回合开始时先还原，再重新施加，不会叠加成 −30 万。"""
    enemies = [make_unit(0, 1, 0, job=21, power_max=3000000),
               make_unit(0, 2, 1, job=22, power_max=2000000)]
    engine, api = strong([defender(99, 8, 24)], enemies)
    engine.begin_round(2)
    assert api.unit("0:1").flat["超物攻"] == -150000
    assert api.unit("0:2").flat["暴击率"] == pytest.approx(-0.6)
    removes = [event for event in engine.log if event.get("effect") == "解除属性加成"]
    assert len(removes) == 6                                   # 2 只 × 3 条
    engine.begin_round(3)
    assert api.unit("0:1").flat["超物攻"] == -150000


def test_strong_enemy_watch_picks_two_highest_powers_only():
    """监控对象只取最高战力 2 位：第 3 位战力再高也不进入监控，其出手不参与解除判定。"""
    enemies = [make_unit(0, 1, 0, job=21, power_max=100),
               make_unit(0, 2, 1, job=22, power_max=200),
               make_unit(0, 3, 2, job=23, power_max=300)]
    _engine, api = strong([defender(99, 8, 24)], enemies)
    assert api._paiwei_strong_enemy_watch == {"0:2", "0:3"}


def test_strong_enemy_single_survivor_is_watched_alone():
    enemies = [make_unit(0, 1, 0, job=21, power_max=3000000)]
    engine, api = strong([defender(99, 8, 24)], enemies)
    assert api._paiwei_strong_enemy_watch == {"0:1"}
    engine.fire("出手结算后", actor=api.unit("0:1"))
    assert api.unit("0:1").flat["超物攻"] == 0


def test_strong_enemy_reports_when_all_power_missing():
    enemies = [make_unit(0, 1, 0, job=21), make_unit(0, 2, 1, job=22)]
    engine, api = strong([defender(99, 8, 24)], enemies)
    assert all(api.unit(uid).flat["超物攻"] == 0 for uid in ("0:1", "0:2"))
    assert any(item["message"] == "强敌限制：敌阵缺极限战斗力，无法选定战力最高2位精灵"
               for item in engine.unsupported_list)


def test_strong_enemy_counts_missing_power_as_zero():
    enemies = [make_unit(0, 1, 0, job=21),                      # 缺战力（按 0）
               make_unit(0, 2, 1, job=22, power_max=1)]
    engine, api = strong([defender(99, 8, 24)], enemies)
    assert api._paiwei_strong_enemy_watch == {"0:2", "0:1"}     # 1 > 0，两只都在监控里（不足 2 位时取全部）
    assert any("缺极限战斗力" in item["message"] and "按 0 计" in item["message"]
               for item in engine.unsupported_list)


def test_strong_enemy_skips_companion_kinds_in_watch():
    """克隆/异灵/天觉不参与「最高战力 2 位」的选择（神使、契约/召唤照旧算）。"""
    enemies = [make_unit(0, 1, 0, job=21, power_max=100),
               make_unit(0, 2, 1, job=22, power_max=100,
                         relation={"kind": "契约", "owner": "0:1"}),
               make_unit(0, 3, 2, job=23, power_max=999999,
                         relation={"kind": "克隆", "owner": "0:1"})]
    _engine, api = strong([defender(99, 8, 24)], enemies)
    assert api._paiwei_strong_enemy_watch == {"0:1", "0:2"}


# ---------------------------------------------------------------- id 26 繁花成阵

def flower_units(females=7, job=21, extra=None):
    units = [defender(10 + index, index, job, sex="女") for index in range(females)]
    return units if extra is None else units + extra


def test_flower_activates_only_with_seven_females_and_at_most_two_job_kinds():
    _engine, api = battle(flower_units(7), rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is True

    _engine, api = battle(flower_units(6), rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is False

    mixed = [defender(10 + index, index, 21) for index in range(7)]
    mixed.append(defender(20, 7, 22))
    mixed.append(defender(21, 8, 23))
    _engine, api = battle(mixed, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is False              # 基础职业 3 种 > 2

    male = [defender(10 + index, index, 21) for index in range(7)]
    male.append(defender(20, 7, 21, sex="女"))
    male[0]["sex"] = "男"
    male[1]["sex"] = "男"
    _engine, api = battle(male, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is False              # 只有 5 位女精灵


def test_flower_requires_sex_data():
    units = flower_units(7)
    units[0].pop("sex")
    engine, api = battle(units, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is False
    assert any(item["message"] == "繁花成阵：己阵单位缺少性别数据，无法统计女精灵数量"
               for item in engine.unsupported_list)

    units = flower_units(7)
    units[0]["sex"] = None
    engine, api = battle(units, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is False


def test_flower_does_not_count_companion_kinds():
    units = flower_units(6)
    units.append(defender(20, 8, 21, sex="女", relation={"kind": "神使", "owner": "1:10"}))
    _engine, api = battle(units, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is False              # 神使不算第 7 位女精灵

    contract = flower_units(6)
    contract.append(defender(20, 6, 21, sex="女", relation={"kind": "契约", "owner": "1:10"}))
    _engine, api = battle(contract, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is True               # 契约/召唤算第 7 位


def test_flower_round_start_grants_preempt_to_front_and_back_on_first_three_rounds():
    units = [defender(10 + index, index, 21, sex="女") for index in range(8)]
    engine, api = battle(units, rules=("scene:繁花成阵",))
    for round_no in (1, 2, 3):
        engine.begin_round(round_no)
        source = "排位赛守阵规则 id 26"
        assert api.status_source("1:10", "抢占先机", source) is not None
        assert api.status_source("1:17", "抢占先机", source) is not None
        assert api.status_source("1:13", "抢占先机", source) is None

    def granted():
        return [event for event in engine.log
                if event.get("type") == "状态" and event.get("name") == "抢占先机"]

    assert len(granted()) == 6                           # 3 个大回合 × 2 位
    engine.begin_round(4)                                # 第 4 个大回合不再授予
    assert len(granted()) == 6


def test_flower_round_start_dedupes_single_unit():
    """只剩 1 位存活候选时「最前」与「最后」是同一单位，只授 1 次。"""
    units = [defender(10 + index, index, 21, sex="女") for index in range(7)]
    engine, api = battle(units, rules=("scene:繁花成阵",))
    assert api._paiwei_flower_active is True
    engine.begin_round(1)
    # 第 1 个大回合：两个不同单位各 1 份
    assert len(engine.statuses.get_all("1:10", "抢占先机")) == 1
    assert len(engine.statuses.get_all("1:16", "抢占先机")) == 1
    for uid in ("1:10", "1:11", "1:12", "1:13", "1:14", "1:15"):
        engine.destroy(uid, "0:1", 1000000, "测试死亡")
    engine.begin_round(2)
    # 只剩 1:16 候选：最前 == 最后 ⇒ 只授 1 份（第 1 回合那份已被引擎的立即回合消耗）
    assert len(engine.statuses.get_all("1:16", "抢占先机")) == 1


def test_flower_turn_end_heals_shields_and_absorbs_souls_at_most_four_times():
    units = [defender(10 + index, index, 21, sex="女") for index in range(8)]
    engine, api = battle(units, rules=("scene:繁花成阵",))
    api.unit("1:11").hp = 1000
    base = api.base_hp("1:11")

    engine.end_turn(1)
    assert api.unit("1:11").hp == 1000 + base // 2
    assert all(api.unit(unit.uid).shield == 1500000 for unit in api.units(1))
    assert api.resource(0, "通灵之魂") == 7 and api.resource(1, "通灵之魂") == 13

    for _ in range(3):
        engine.end_turn(1)
    # 敌阵原有 10 点魂：第 1~3 次扣 3→7/4/1，第 4 次只够扣 1→0；守阵 4 次均固定 +3（10→22）
    assert api.resource(0, "通灵之魂") == 0 and api.resource(1, "通灵之魂") == 22
    engine.end_turn(1)                                     # 第 5 次：本大回合额度已用完
    assert api.resource(1, "通灵之魂") == 22
    assert api.unit("1:17").shield == 1500000 * 4

    engine.begin_round(2)                                  # 切换大回合后重新计数
    engine.end_turn(1)
    assert api.unit("1:17").shield == 1500000 * 5
    assert api.resource(1, "通灵之魂") == 25


def test_flower_turn_end_ignores_enemy_complete_turn():
    units = [defender(10 + index, index, 21, sex="女") for index in range(7)]
    engine, api = battle(units, rules=("scene:繁花成阵",))
    engine.end_turn(0)
    assert api.unit("1:10").shield == 0
    assert api.resource(0, "通灵之魂") == 10


def test_flower_turn_end_gains_full_souls_when_enemy_short_or_empty():
    """真机回放 bi=44703619285：敌阵魂不足 3 点或为 0 时，敌阵只扣余量至 0、守阵仍固定 +3。"""
    units = [defender(10 + index, index, 21, sex="女") for index in range(7)]
    engine, api = battle(units, rules=("scene:繁花成阵",))

    # 敌阵 2 魂（<3）：敌阵 2→0，守阵固定 +3（10→13）
    engine.resources[0]["通灵之魂"]["value"] = 2
    engine.end_turn(1)
    assert api.resource(0, "通灵之魂") == 0 and api.resource(1, "通灵之魂") == 13

    # 敌阵 0 魂：敌阵保持 0 且不写多余扣魂日志，守阵仍固定 +3（13→16）
    log_before = len(engine.log)
    engine.end_turn(1)
    assert api.resource(0, "通灵之魂") == 0 and api.resource(1, "通灵之魂") == 16
    enemy_soul_events = [e for e in engine.log[log_before:]
                         if e.get("type") == "阵营资源" and e.get("team") == 0]
    assert enemy_soul_events == []

    # 敌阵 5 魂（>=3）：敌阵 5→2，守阵固定 +3（16→19）
    engine.resources[0]["通灵之魂"]["value"] = 5
    engine.end_turn(1)
    assert api.resource(0, "通灵之魂") == 2 and api.resource(1, "通灵之魂") == 19


def test_flower_inactive_does_nothing_after_activation_failure():
    units = [defender(10 + index, index, 21) for index in range(6)]
    engine, api = battle(units, rules=("scene:繁花成阵",))
    engine.begin_round(1)
    engine.end_turn(1)
    assert api.unit("1:10").shield == 0
    assert not api.has_status("1:10", "抢占先机")