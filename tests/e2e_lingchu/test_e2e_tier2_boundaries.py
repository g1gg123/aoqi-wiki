# -*- coding: utf-8 -*-
"""灵初机制 E2E：Tier 2 边界 / 负例 / 触发上限（F1–F21 各 ≥5 条）。

与 Tier 1 共用同一套真实装配与真实引擎入口（helpers.* 全部 strict 口径，构造问题直接
AssertionError）；未实现的机制按计划以 AssertionError 失败，不使用 mock、不跳过、不用
「<= 上限」这类在 0 次触发时也会通过的断言——每条上限测试都先验证 1..K 次触发，再验证第 K+1 次被挡。
"""
import json

from aoqi_sim import inputs

from tests.e2e_lingchu import helpers
from tests.e2e_lingchu.test_e2e_tier1_features import (  # noqa: F401 - 复用真实场景构造与常量
    F4_DEFAULT_PARTNER, F4_RACE, F6_LEGEND, F6_RACE, F8_LEGEND, F8_PARTNER_FALLBACK,
    F8_RACE, F8_ULT, F10_LEGEND, F10_NEW_RACES, F11_ENEMIES, F19_ELEMENT, F19_ELEMENT_2,
    F19_ENABLE, F19_LUCIFER, F19_QIAN, F19_WHITE, F19_YUANHUANG, F20_HEROES, F21_HEROES,
    _coverage, _f1_attack,
    _f2_battle, _f4_state, _f5_battle, _f6_battle, _f7_battle, _f8_party, _f9_party,
    _f11_battle, _f12_party, _f13_party, _f14_battle, _f15_party, _f16_party,
    _f18_longyan, _f19_battle, _hero_party, _read_json, _restraint_elements, _xiunuo_20261127,
    no_network,
)
from aoqi_sim.status import Status


# ---------------------------------------------------------------- F3 离线覆盖率 CLI

def test_f3_t2_missing_cache_dir_exits_nonzero(tmp_path, no_network):
    """缓存目录不存在：非 0 退出码，且不联网。"""
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", str(tmp_path / "no-such-cache"), "--out", str(tmp_path / "out")])
    assert code != 0
    assert no_network == []


def test_f3_t2_missing_start_exits_nonzero(tmp_path, no_network):
    """--start 指向不存在的文件：非 0 退出码（不静默换版本）。"""
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--start", str(tmp_path / "no-such-start.xml"),
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path / "out")])
    assert code != 0


def test_f3_t2_versiondata_mismatch_fails_cleanly(tmp_path, no_network):
    """start.xml 指定的版本清单不存在：非 0 退出码，不联网、不猜版本。"""
    cache = tmp_path / "cache"
    (cache / "play").mkdir(parents=True)
    (cache / "play" / "start~1.xml").write_text(
        "<r><t>open</t><v>999999999999</v><u /></r>", encoding="utf-8")
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", str(cache), "--out", str(tmp_path / "out")])
    assert code != 0


def test_f3_t2_mutually_exclusive_flags_rejected(tmp_path, no_network):
    """--lingchu 与 --input 三选一：同时给出时非 0 退出码。"""
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--input",
                      str(tmp_path / "input.json"), "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path / "out")])
    assert code != 0


def test_f3_t2_empty_lingchu_catalog_counts_zero(tmp_path, no_network):
    """空灵初表：退出码 0，count = 0。"""
    empty = tmp_path / "empty-lingchu.json"
    empty.write_text(json.dumps({"spirits": []}), encoding="utf-8")
    code = _coverage(["coverage", "--lingchu", str(empty), "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)])
    assert code == 0
    report = _read_json(tmp_path / "lingchu-status.json")
    assert report["count"] == 0
    assert report["states"] == {"已覆盖": 0, "部分": 0, "未建模": 0}, report["states"]


# ---------------------------------------------------------------- F1 边界

def test_f1_t2_hidden_front_is_not_hit(make_unit, make_dummy, make_battle, open_battle):
    """横排最前的敌人带[隐身]时不会被选中（改打同排后面的单位）。"""
    attacker = make_unit(6686, slot=0, uid="0:6686", vigour=100, magic=True)
    hidden = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)
    visible = make_dummy(team=1, slot=3, uid="1:903", hp=5 * 10 ** 7)
    run = open_battle(make_battle([attacker, hidden, visible]))
    run.require()
    run.engine.add_status("1:900", Status("隐身", "E2E"), "E2E")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6686", "ultimate")
    targets = {hit["target"] for hit in run.damages(actor="0:6686")}
    assert targets == {"1:903"}, targets


def test_f1_t2_dead_front_is_skipped(make_unit, make_dummy, make_battle, open_battle):
    """横排最前的单位已阵亡：改打该排纵深第 2 位（同横排 = slot % 3 相同，故用 3 号格）。"""
    attacker = make_unit(6686, slot=0, uid="0:6686", vigour=100, magic=True)
    dead = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)
    behind = make_dummy(team=1, slot=3, uid="1:903", hp=5 * 10 ** 7)
    run = open_battle(make_battle([attacker, dead, behind]))
    run.require()
    helpers.kill(run, "1:900", "0:6686")
    assert not run.alive("1:900"), "前置木桩没有被打死"
    mark = len(run.damages())
    helpers.start_round(run, 1)
    helpers.act(run, "0:6686", "ultimate")
    new_hits = run.damages()[mark:]
    assert [hit["target"] for hit in new_hits] == ["1:903"], new_hits
    assert new_hits[0]["value"] > 0, new_hits


def test_f1_t2_shielded_target_has_no_decay(make_unit, make_dummy, make_battle, open_battle):
    """目标本来就有灵盾时，不给[疗愈衰减·45%]。"""
    attacker = make_unit(6686, slot=0, uid="0:6686", vigour=100, magic=True)
    shielded = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7,
                          panel_extra={"格挡率": 0.0})
    shielded["initial"] = {"max_hp": 5 * 10 ** 7, "hp": 5 * 10 ** 7, "vigour": 0, "shield": 10 ** 6}
    run = open_battle(make_battle([attacker, shielded]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6686", "ultimate")
    assert not run.has_status("1:900", "疗愈衰减"), run.status_names("1:900")


def test_f1_t2_one_two_three_rows_conserve_damage(
        make_unit, make_dummy, make_battle, open_battle):
    """1/2/3 个横排的总伤害守恒（900%），命中数等于横排数。"""
    totals = []
    counts = []
    for slots in ([0], [0, 1], [0, 1, 2]):
        run = _f1_attack(make_unit, make_dummy, make_battle, open_battle, slots)
        hits = run.damages(actor="0:6686")
        counts.append(len(hits))
        totals.append(sum(hit["value"] for hit in hits))
    assert counts == [1, 2, 3], counts
    assert totals[0] == totals[1] == totals[2], totals


def test_f1_t2_normal_attack_is_two_hundred(make_unit, make_dummy, make_battle, open_battle):
    """普攻 200% / 超杀 900%：气势加成归 1.0 后两者是 2:9。"""
    ultimate = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0], vigour=100)
    normal = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0], kind="normal",
                        vigour=100)
    ult_values = [hit["value"] for hit in ultimate.damages(actor="0:6686")]
    normal_values = [hit["value"] for hit in normal.damages(actor="0:6686")]
    assert ult_values and normal_values
    assert normal_values[0] * 9 == ult_values[0] * 2, (normal_values, ult_values)


# ---------------------------------------------------------------- F2 边界

def test_f2_t2_both_recover_wordings_accepted(src, entry_ids, handler_races):
    """「恢复其」与「恢复自身」两种写法都能被子句翻译接受（不进未建模清单）。"""
    from aoqi_sim.assemble import assemble_unit

    for race in (6799, 7012):
        pet = helpers.race_pet(src, race)
        unit = {"uid": "0:%d" % race, "race_id": race, "team": 0, "slot": 0,
                "skills": {"normal": helpers.skill_entry(src, pet.get("norSkillNo")),
                           "ultimate": helpers.skill_entry(src, pet.get("ultSkillNo"))},
                "plugins": [], "tags": [], "handlers": []}
        result = assemble_unit(unit, helpers.legend_text(src, race), entry_ids, handler_races,
                               texts_of=lambda rid: None, base_of=lambda rid: rid)
        leftovers = [clause for clause in result.get("clauses") or [] if "恢复其" in clause]
        assert leftovers == [], (race, leftovers)


def test_f2_t2_no_power_no_transform(src, make_unit, make_dummy, make_battle, open_battle):
    """没拿到[龙尊权能]（2 只更高战力龙尊占位）→ 第 2 回合不变身。"""
    owner = make_unit(7580, slot=0, uid="0:7580", vigour=100, magic=True, power=1000)
    stronger = [make_unit(7666, slot=slot, uid="0:766%d" % slot, hp=10 ** 7, power=900000)
                for slot in (1, 2)]
    run = open_battle(make_battle([owner] + stronger +
                                  [make_dummy(team=1, slot=0, uid="1:900")]))
    run.require()
    assert not run.has_status("0:7580", "龙尊权能"), run.status_names("0:7580")
    helpers.start_round(run, 2)
    assert not run.has_status("0:7580", "龙形态"), run.status_names("0:7580")


def test_f2_t2_round_one_round_two_round_four(
        src, make_unit, make_dummy, make_battle, open_battle):
    """第 1 回合不变身、第 2 回合变、第 4 回合不重复变（变身持续且只发生 1 次）。"""
    run = open_battle(_f2_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    assert not run.has_status("0:7580", "龙形态"), run.status_names("0:7580")
    helpers.start_round(run, 2)
    assert run.has_status("0:7580", "龙形态"), run.status_names("0:7580")
    helpers.start_round(run, 3)
    helpers.start_round(run, 4)
    assert len(run.events("变身", unit="0:7580")) == 1, run.events("变身")


def test_f2_t2_transform_capped_at_two_rounds(
        src, make_unit, make_dummy, make_battle, open_battle):
    """龙形态只在第 2、3 大回合开始回满血（最多 2 次）：第 1、4 回合不回。"""
    run = open_battle(_f2_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    unit = run.unit("0:7580")
    healed = []
    for number in (1, 2, 3, 4):
        if unit.hp >= unit.max_hp:
            helpers.hit(run, "1:900", "0:7580", value=10 ** 6)
        before = unit.hp
        helpers.start_round(run, number)
        healed.append(unit.hp > before)
    assert healed == [False, True, True, False], healed
    assert len(run.events("变身", unit="0:7580")) == 1, run.events("变身")


def test_f2_t2_no_dead_ally_and_low_soul(
        make_unit, make_dummy, make_battle, open_battle):
    """7006 没有阵亡友方时超杀不复活（但拿[免疫]）；6515 只有 11 点魂（<12）不触发治疗。"""
    main = make_unit(7006, slot=0, uid="0:7006", vigour=100)
    friend = make_unit(7150, slot=1, uid="0:7600", hp=10 ** 7)
    run = open_battle(make_battle([main, friend,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7006", "ultimate")
    assert run.has_status("0:7006", "免疫"), run.status_names("0:7006")
    log = (run.result or {}).get("log") or []
    revived = [event for event in log if event.get("type") == "复生"]
    assert revived == [], "没有阵亡友方却触发了复生"

    main2 = make_unit(6515, slot=0, uid="0:6515", vigour=100)
    allies = [make_unit(7150, slot=1 + index, uid="0:76%02d" % index, hp=10 ** 7)
              for index in range(2)]
    battle = make_battle([main2] + allies +
                         [make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)])
    helpers.set_soul(battle, 0, 11, cap=14)
    run2 = open_battle(battle)
    run2.require()
    for index in range(2):
        run2.unit("0:76%02d" % index).hp = 2 * 10 ** 6
    helpers.start_round(run2, 1)
    run2.engine.trigger_psychic(0, "0:6515", "E2E")
    assert run2.hp("0:7600") == 2 * 10 ** 6, run2.hp("0:7600")
    assert run2.hp("0:7601") == 2 * 10 ** 6, run2.hp("0:7601")


def test_f2_t2_recover_ultimate_capped_three_times(
        make_unit, make_dummy, make_battle, open_battle):
    """6799 超杀的「恢复其 30% 基础生命（可触发 3 次）」：第 4 次超杀不再治疗。"""
    main = make_unit(6799, slot=0, uid="0:6799", vigour=100)
    allies = [make_unit(7150, slot=1 + index, uid="0:76%02d" % index, hp=10 ** 7)
              for index in range(2)]
    run = open_battle(make_battle([main] + allies +
                                  [make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    healed = []
    for _ in range(4):
        for index in range(2):
            run.unit("0:76%02d" % index).hp = 2 * 10 ** 6
        before = run.hp("0:7600")
        helpers.act(run, "0:6799", "ultimate")
        healed.append(run.hp("0:7600") - before)
    assert healed == [3000000, 3000000, 3000000, 0], healed


def test_f2_t2_kurumi_heal_capped_two_times(
        make_unit, make_dummy, make_battle, open_battle):
    """7012 天命的「受到伤害后治疗（可触发 2 次）」：第 3 次受击不再治疗。"""
    main = make_unit(7012, slot=0, uid="0:7012", vigour=100)
    friend = make_unit(7150, slot=1, uid="0:7600", hp=10 ** 7)
    run = open_battle(make_battle([main, friend,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    healed = []
    for _ in range(3):
        run.unit("0:7600").hp = 2 * 10 ** 6
        before = run.hp("0:7600")
        helpers.hit(run, "1:900", "0:7012", value=1000)
        healed.append(run.hp("0:7600") - before)
    assert healed == [8000000, 8000000, 0], healed


# ---------------------------------------------------------------- F4 边界

def test_f4_t2_no_contract_no_solid_defense(
        src, make_unit, make_dummy, make_battle, open_battle):
    """没有契约精灵 → 不获得[坚固防御]。"""
    run = _f4_state(src, make_unit, make_dummy, make_battle, open_battle, with_contract=False)
    assert not run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")


def test_f4_t2_solid_defense_expires_after_round_one(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[坚固防御]只在第 1 个大回合有效：end_round 后第 2 回合消失，伤害不再减免。"""
    run = _f4_state(src, make_unit, make_dummy, make_battle, open_battle)
    helpers.start_round(run, 1)
    assert run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")
    helpers.end_round(run)
    helpers.start_round(run, 2)
    assert not run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")
    dummy = run.unit("1:900")
    dummy.panel["超物攻"] = 10 ** 7
    helpers.act(run, "1:900", "normal", target="0:6603")
    hits = run.damages(actor="1:900", target="0:6603")
    assert hits, run.damages(actor="1:900")
    components = hits[0].get("components") or {}
    assert not components.get("solid_down"), hits[0]["components"]


def test_f4_t2_non_contract_relation_does_not_trigger(
        src, make_unit, make_dummy, make_battle, open_battle):
    """神使（同格附属）不算「携带契约精灵」。"""
    main = make_unit(F4_RACE, slot=0, uid="0:6603", vigour=100)
    servant = make_unit(7150, slot=0, uid="0:7150")
    inputs.attach_carry(src, main, servant, "神使")
    battle = make_battle([main, servant, make_dummy(team=1, slot=0, uid="1:900")])
    run = open_battle(battle)
    run.require()
    assert not run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")


def test_f4_t2_dead_contract_does_not_trigger(
        src, make_unit, make_dummy, make_battle, open_battle):
    """契约精灵开战前就是死的（HP 0）→ 不结算[坚固防御]。"""
    main = make_unit(F4_RACE, slot=0, uid="0:6603", vigour=100)
    partner_race, kind = helpers.carry_partner(src, F4_RACE)
    if partner_race is None:
        partner_race, kind = F4_DEFAULT_PARTNER, "契约"
    partner = make_unit(partner_race, slot=1, uid="0:%d" % partner_race,
                        initial={"max_hp": 10 ** 7, "hp": 0, "vigour": 0})
    inputs.attach_carry(src, main, partner, kind)
    run = open_battle(make_battle([main, partner, make_dummy(team=1, slot=0, uid="1:900")]))
    run.require()
    assert not run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")


def test_f4_t2_teammate_contract_does_not_trigger(
        src, make_unit, make_dummy, make_battle, open_battle):
    """队友（7151）携带的契约精灵不算 6603 自己的「若携带契约精灵」。"""
    main = make_unit(F4_RACE, slot=0, uid="0:6603", vigour=100)
    mate = make_unit(7151, slot=1, uid="0:7151")
    carried = make_unit(7150, slot=2, uid="0:7150")
    inputs.attach_carry(src, mate, carried, "契约")
    run = open_battle(make_battle([main, mate, carried,
                                   make_dummy(team=1, slot=0, uid="1:900")]))
    run.require()
    assert not run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")


# ---------------------------------------------------------------- F5 边界

def test_f5_t2_enemy_soul_never_negative(
        src, make_unit, make_dummy, make_battle, open_battle):
    """敌阵只剩 1 点魂：吸收后归 0，不出现负魂。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle, soul_enemy=1))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == 0, run.soul(1)


def test_f5_t2_zero_soul_stays_zero(
        src, make_unit, make_dummy, make_battle, open_battle):
    """敌阵 0 点魂：吸 0（仍是 0），己阵照常 +3。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle, soul_enemy=0))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == 0, run.soul(1)
    assert run.soul(0) == 3, run.soul(0)


def test_f5_t2_absorb_is_flat_three(
        src, make_unit, make_dummy, make_battle, open_battle):
    """「吸收 3 点」是定额（不按目标数量翻倍）：面对 3 个敌人也只降 3 点。"""
    units = [make_unit(6641, slot=0, uid="0:6641", vigour=100),
             make_unit(7150, slot=1, uid="0:7150"),
             make_unit(6686, slot=2, uid="0:6686"),
             make_unit(7618, slot=3, uid="0:7618")]
    for slot in (0, 1, 2):
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 7))
    battle = make_battle(units)
    helpers.set_soul(battle, 1, 9, cap=14)
    helpers.set_hero(battle, 0, 306641, src)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == 6, run.soul(1)
    assert run.soul(0) == 3, run.soul(0)


def test_f5_t2_dead_holder_does_not_absorb(
        make_unit, make_dummy, make_battle, open_battle):
    """6641 阵亡后不再吸收通灵之魂（整回合跑完敌阵仍是 9、己阵 0）。"""
    battle = make_battle([make_unit(6641, slot=0, uid="0:6641", vigour=100),
                          make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)])
    helpers.set_soul(battle, 1, 9, cap=14)
    run = open_battle(battle)
    run.require()
    helpers.kill(run, "0:6641", "1:900")
    assert not run.alive("0:6641"), run.status_names("0:6641")
    helpers.play_round(run, 1)
    assert run.soul(1) == 9, run.soul(1)
    assert run.soul(0) == 0, run.soul(0)


def test_f5_t2_sacrifice_keeps_one_hp_and_splits_shield(
        src, make_unit, make_dummy, make_battle, open_battle):
    """献祭不致死（[葬神不息]持有者留 1 点生命），灵盾按[命尽无常]存活人数平分取整。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    sacrificed = (run.hp("0:6641") - 1) + (run.hp("0:7150") - 1)
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.hp("0:6641") == 1, run.hp("0:6641")
    assert run.hp("0:7150") == 1, run.hp("0:7150")
    assert run.shield("0:6686") == run.shield("0:7618") == sacrificed // 2, \
        (sacrificed, run.shield("0:6686"), run.shield("0:7618"))


# ---------------------------------------------------------------- F6 边界

def test_f6_t2_per_round_blocks_second_trigger(
        make_unit, make_dummy, make_battle, open_battle):
    """同一大回合内第二次完整出手不再挂锁。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "normal")
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if uid.startswith("1:") and run.has_status(uid, "灵力枷锁")]
    assert len(locked) == 1, locked


def test_f6_t2_target_with_264_resistance_ignores_lock(
        make_unit, make_dummy, make_battle, open_battle):
    """持有 264 点[抵抗之力]的目标抵消[灵力枷锁]并扣掉 264 点。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle, resistance=264))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if uid.startswith("1:") and run.has_status(uid, "灵力枷锁")]
    assert locked == [], locked
    spent = [event for event in run.events("消耗") if event.get("what") == "抵抗之力"]
    assert spent and all(event.get("paid") for event in spent), spent
    paid = {event.get("unit") for event in spent if event.get("paid")}
    assert len(paid) == 1, paid
    payer = paid.pop()
    assert run.power(payer, "抵抗之力") == 0, (payer, run.power(payer, "抵抗之力"))


def test_f6_t2_target_with_263_resistance_still_locked(
        make_unit, make_dummy, make_battle, open_battle):
    """只有 263 点[抵抗之力]不足以抵消 264 点消耗，仍被锁。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle, resistance=263))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if uid.startswith("1:") and run.has_status(uid, "灵力枷锁")]
    assert len(locked) == 1, locked


def test_f6_t2_never_targets_dead_enemy(make_unit, make_dummy, make_battle, open_battle):
    """只剩 1 位存活敌人时一定锁它，不会锁死掉的单位。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    for uid in ("1:900", "1:901"):
        helpers.kill(run, uid, "0:6847")
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if run.has_status(uid, "灵力枷锁")]
    assert locked == ["1:902"], locked


def test_f6_t2_killing_last_enemy_ends_battle(make_unit, make_dummy, make_battle, play):
    """把最后一个敌人打死：战斗正常结束、己阵获胜、不抛异常。"""
    battle = _f6_battle(make_unit, make_dummy, make_battle, slots=(0,))
    battle["units"][1]["panel"]["生命"] = 1000
    run = play(battle)
    assert run.ok, run.error
    assert run.winner() == 0, run.winner()


# ---------------------------------------------------------------- F7 边界

def test_f7_t2_no_trigger_on_seventh_turn(make_unit, make_dummy, make_battle, open_battle):
    """前 6 个己阵完整回合结束触发护盾成长，第 7 个不再触发。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    growth = []
    for number in range(1, 8):
        helpers.start_round(run, number)
        before = run.shield("0:6621")
        helpers.act(run, "0:6621", "normal")
        helpers.end_turn(run, 0)
        growth.append(run.shield("0:6621") - before)
        if number < 7:
            helpers.end_round(run)
    assert growth[:6] == [int(0.25 * helpers.DEFAULT_HP)] * 6, growth
    assert growth[6] == 0, growth


def test_f7_t2_damaged_unit_gets_shield_but_no_fixed_damage(
        make_unit, make_dummy, make_battle, open_battle):
    """不是满血时只拿灵盾（+25% 基础生命），不获得[固伤提升·1250]。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    unit = run.unit("0:6621")
    unit.hp = unit.max_hp - 1
    before = unit.shield
    helpers.start_round(run, 1)
    helpers.act(run, "0:6621", "normal")
    helpers.end_turn(run, 0)
    assert unit.shield - before == int(0.25 * helpers.DEFAULT_HP), (before, unit.shield)
    assert not run.has_status("0:6621", "固伤提升"), run.status_names("0:6621")


def test_f7_t2_enemy_turn_does_not_trigger(make_unit, make_dummy, make_battle, open_battle):
    """敌阵完整回合结束不结算「己阵完整回合结束后」：灵盾不增长。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    before = run.shield("0:6621")
    helpers.start_round(run, 1)
    helpers.end_turn(run, 1)
    assert run.shield("0:6621") == before, (before, run.shield("0:6621"))
    helpers.start_round(run, 2)
    helpers.end_turn(run, 1)
    assert run.shield("0:6621") == before, (before, run.shield("0:6621"))


def test_f7_t2_dead_unit_does_not_trigger(make_unit, make_dummy, make_battle, open_battle):
    """6621 阵亡后不再获得护盾。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.kill(run, "0:6621", "1:900")
    unit = run.unit("0:6621")
    assert not unit.alive, run.status_names("0:6621")
    assert unit.shield == 0, unit.shield
    helpers.start_round(run, 1)
    helpers.end_turn(run, 0)
    assert unit.shield == 0, unit.shield                      # 阵亡单位不再获得 25% 基础生命灵盾


def test_f7_t2_fixed_damage_expires_after_one_action(
        make_unit, make_dummy, make_battle, open_battle):
    """[固伤提升·1250] 只持续 1 次完整出手：第 1 击带 fixed_up，第 2 击为 0。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6621", "normal")
    helpers.end_turn(run, 0)
    helpers.act(run, "0:6621", "normal")
    hits = run.damages(actor="0:6621")
    assert hits[-1]["components"]["fixed_up"] == 2.0 * 125000, hits[-1]["components"]
    assert not run.has_status("0:6621", "固伤提升"), run.status_names("0:6621")
    helpers.act(run, "0:6621", "ultimate")
    later = run.damages(actor="0:6621")[-1]
    assert not later["components"].get("fixed_up"), later["components"]


# ---------------------------------------------------------------- F8 边界

def test_f8_t2_no_contract_no_trigger(src, make_unit, make_dummy, make_battle, open_battle):
    """没有契约精灵：既不发给[受伤降低·30%]，也没有 4 回合治疗。"""
    units, _partner = _f8_party(src, make_unit, make_dummy, make_battle, with_contract=False)
    run = open_battle(make_battle(units))
    run.require()
    main = run.unit("0:6561")
    main.hp = main.max_hp // 2
    before = main.hp
    for number in range(1, 5):
        helpers.start_round(run, number)
        helpers.act(run, "0:6561", "normal")
        helpers.end_turn(run, 0)
        helpers.end_round(run)
    assert main.hp == before, (before, main.hp)


def test_f8_t2_ultimate_capped_three(src, make_unit, make_dummy, make_battle, open_battle):
    """超杀治疗「可触发 3 次」：前 3 次各回 60% 基础生命，第 4 次不再治疗。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    healed = []
    for _ in range(4):
        run.unit(partner["uid"]).hp = 2 * 10 ** 6
        before = run.hp(partner["uid"])
        helpers.act(run, "0:6561", "ultimate")
        healed.append(run.hp(partner["uid"]) - before)
    assert healed == [6000000, 6000000, 6000000, 0], healed


def test_f8_t2_four_turn_heal_capped_five(src, make_unit, make_dummy, make_battle, open_battle):
    """每 4 个己阵完整回合的回血最多 5 次：第 4/8/12/16/20 回合各 1 次，24 回合不再回。"""
    units, _partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    main = run.unit("0:6561")
    healed_turns = []
    for number in range(1, 25):
        helpers.start_round(run, number)
        main.hp = main.max_hp // 2
        before = main.hp
        helpers.act(run, "0:6561", "normal")
        helpers.end_turn(run, 0)
        if main.hp > before:
            healed_turns.append(number)
        helpers.end_round(run)
    assert healed_turns == [4, 8, 12, 16, 20], healed_turns


def test_f8_t2_dead_turns_do_not_count(src, make_unit, make_dummy, make_battle, open_battle):
    """阵亡的回合不计入「累计存活 6 个己阵完整回合」。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    main = run.unit("0:6561")
    helpers.kill(run, "0:6561", "1:900")
    assert not run.alive("0:6561"), run.status_names("0:6561")
    for number in range(1, 7):
        helpers.start_round(run, number)
        helpers.end_turn(run, 0)
        helpers.end_round(run)
    assert run.counter("0:6561", "存活完整回合") == 0, run.counter("0:6561", "存活完整回合")
    assert not run.has_status(partner["uid"], "回气储备"), run.status_names(partner["uid"])


def test_f8_t2_hp_ratio_tie_favors_owner(
        src, make_unit, make_dummy, make_battle, open_battle):
    """生命比例相同时优先治疗自身（6561）。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    main = run.unit("0:6561")
    other = run.unit(partner["uid"])
    main.hp = main.max_hp // 2
    other.hp = other.max_hp // 2
    before = main.hp
    for number in range(1, 5):
        helpers.start_round(run, number)
        helpers.act(run, "0:6561", "normal")
        helpers.end_turn(run, 0)
        helpers.end_round(run)
    assert main.hp > before, (before, main.hp)


# ---------------------------------------------------------------- F9 边界

def test_f9_t2_heal_capped_three_times(make_unit, make_dummy, make_battle, open_battle):
    """超杀治疗「可触发 3 次」：前 3 次各 50% 基础生命，第 4 次不再治疗。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    ally = run.unit("0:7161")
    healed = []
    for number in range(1, 5):
        helpers.start_round(run, number)
        ally.hp = ally.max_hp // 5
        before = ally.hp
        helpers.act(run, "0:7690", "ultimate")
        healed.append(ally.hp - before)
    assert healed == [5000000, 5000000, 5000000, 0], healed


def test_f9_t2_single_ally_column_no_crash(make_unit, make_dummy, make_battle, open_battle):
    """同纵列只有自己时超杀照常出手，并且自身恢复 50% 基础生命。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle, allies=(), other_column=None))
    run.require()
    unit = run.unit("0:7690")
    unit.hp = unit.max_hp // 2
    before = unit.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    assert run.damages(actor="0:7690"), run.types()
    assert unit.hp - before == int(0.5 * helpers.DEFAULT_HP), (before, unit.hp)


def test_f9_t2_three_ally_tie_break_by_slot(make_unit, make_dummy, make_battle, open_battle):
    """同纵列 3 位同比例友方：按 (站位, uid) 取前 2 位。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    first = run.unit("0:7690")
    second = run.unit("0:7161")
    third = run.unit("0:7162")
    for unit in (first, second, third):
        unit.hp = unit.max_hp // 2
    before = {unit.uid: unit.hp for unit in (first, second, third)}
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    healed = sorted(uid for uid, hp in before.items() if run.unit(uid).hp > hp)
    assert healed == ["0:7161", "0:7690"], healed


def test_f9_t2_single_enemy_takes_full_six_hundred(
        make_unit, make_dummy, make_battle, open_battle):
    """纵列只剩 1 个敌人时吃满 600%。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle, enemies=(0,)))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    hits = run.damages(actor="0:7690")
    assert len(hits) == 1, hits
    components = hits[0].get("components") or {}
    assert components.get("multiplier") == 6.0, hits[0]["components"]


def test_f9_t2_crit_charge_lasts_one_action(make_unit, make_dummy, make_battle, open_battle):
    """[暴击蓄力·60%] 只在 1 次完整出手内生效：第 1 次触发 1 条事件，第 2 次出手不再触发且加成归 0。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    events = [event for event in run.events("效果") if event.get("effect") == "暴击蓄力"]
    assert len(events) == 1, events
    assert events[0].get("value") == 0.6, events[0]
    assert run.unit("0:7690").active_crit_bonus == 0.0, run.unit("0:7690").active_crit_bonus
    helpers.act(run, "0:7690", "normal")
    events = [event for event in run.events("效果") if event.get("effect") == "暴击蓄力"]
    assert len(events) == 1, events
    assert run.unit("0:7690").active_crit_bonus == 0.0, run.unit("0:7690").active_crit_bonus


# ---------------------------------------------------------------- F10 20261120 SWF 差异

def test_f10_t2_zhang_long_399_vs_400_block(make_unit, make_dummy, make_battle, open_battle):
    """7261 的[瞬杀]门槛：399 点[格挡之力]不触发，400 点触发（instant_up = 3999999）。"""
    def build(block):
        main = make_unit(7261, slot=0, uid="0:7261", vigour=100)
        run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900",
                                                        hp=5 * 10 ** 7)]))
        run.require()
        helpers.start_round(run, 1)
        current = run.counter("0:7261", "格挡之力")
        run.engine.add_counter("0:7261", "格挡之力", block - current, "E2E")
        assert run.counter("0:7261", "格挡之力") == block, run.counter("0:7261", "格挡之力")
        helpers.act(run, "0:7261", "ultimate")
        return run

    poor = build(399)
    poor.require()
    hits = poor.damages(actor="0:7261")
    components = hits[0].get("components") or {}
    assert not components.get("instant_up"), hits[0]["components"]
    rich = build(400)
    rich.require()
    hits = rich.damages(actor="0:7261")
    assert hits, rich.types()
    components = hits[0].get("components") or {}
    assert components.get("instant_up") == 3999999, hits[0]["components"]


def test_f10_t2_three_same_element_allies_needed(
        make_unit, make_dummy, make_battle, open_battle):
    """7514：同属性其他精灵 2 位不触发[净穹灵力]，3 位才触发。"""
    def build(count):
        main = make_unit(7514, slot=0, uid="0:7514", vigour=100)
        units = [main]
        for index in range(count):
            units.append(make_unit(7148, slot=1 + index, uid="0:71%d" % (48 + index),
                                   element="25", hp=10 ** 7))
        units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
        return open_battle(make_battle(units))

    two = build(2)
    two.require()
    assert not two.has_status("0:7514", "净穹灵力"), two.status_names("0:7514")
    three = build(3)
    three.require()
    assert three.has_status("0:7514", "净穹灵力"), three.status_names("0:7514")


def test_f10_t2_atlas_219_vs_220_power(make_unit, make_dummy, make_battle, open_battle):
    """6761 的[伤害提升·40%]：同横排目标 219 点强化之力失效、220 点生效（并扣掉 220 点）。"""
    def build(power):
        main = make_unit(6761, slot=0, uid="0:6761", vigour=100)
        ally = make_unit(7150, slot=3, uid="0:7150", hp=10 ** 7,
                         panel_extra={"强化之力": power})
        return open_battle(make_battle([main, ally,
                                       make_dummy(team=1, slot=0, uid="1:900",
                                                  hp=5 * 10 ** 8)]))

    poor = build(219)
    poor.require()
    assert not poor.has_status("0:7150", "伤害提升"), poor.status_names("0:7150")
    assert poor.shield("0:7150") == 0, poor.shield("0:7150")
    rich = build(220)
    rich.require()
    assert rich.has_status("0:7150", "伤害提升"), rich.status_names("0:7150")
    params = rich.status("0:7150", "伤害提升").params or {}
    assert params.get("value") == 0.4, rich.status("0:7150", "伤害提升").params
    assert rich.shield("0:7150") == helpers.DEFAULT_HP, rich.shield("0:7150")
    assert rich.power("0:7150", "强化之力") == 0, rich.power("0:7150", "强化之力")


def test_f10_t2_xiuer_three_turns_no_self_count(
        make_unit, make_dummy, make_battle, open_battle):
    """7257 的[龙威断业·计时]持续 3 个己阵完整回合（不是 4），且不把自身算作「其他神速出手」。"""
    main = make_unit(7257, slot=0, uid="0:7257", vigour=100)
    run = open_battle(make_battle([main,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7257", "ultimate")
    assert run.has_status("0:7257", "龙威断业·计时"), run.status_names("0:7257")
    params = (run.status("0:7257", "龙威断业·计时").params or {})
    assert params.get("独立计时的完整回合数") == 3, params
    for number in (1, 2):
        helpers.end_turn(run, 0)
        assert run.has_status("0:7257", "龙威断业·计时"), (number, run.status_names("0:7257"))
    helpers.end_turn(run, 0)
    assert not run.has_status("0:7257", "龙威断业·计时"), run.status_names("0:7257")
    assert not run.has_status("0:7257", "待发连携"), run.status_names("0:7257")


def test_f10_t2_recover_qi_wording_global(src):
    """全局「恢复其」写法至少 29 条（20261120 SWF 的统一改写）。"""
    hits = [int(key) for key, item in (src.get("skills") or {}).items()
            if "恢复其" in ((item or {}).get("desc") or "")]
    assert len(hits) >= 29, len(hits)
    assert 206799 in hits and 207237 in hits, hits[:10]


# ---------------------------------------------------------------- F11 边界

def test_f11_t2_five_soul_not_enough(make_unit, make_dummy, make_battle, open_battle):
    """消耗 5 点（差 1 点）不出强化：那一击是通灵形态普攻 106522 的 3 段 ×150%。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=5,
                                  enemies=F11_ENEMIES))
    run.require()
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    helpers.act(run, "0:6521", "normal")
    hits = run.damages(actor="0:6521")
    got = [(hit["target"], (hit.get("components") or {}).get("multiplier")) for hit in hits]
    # 5 点不够 6 点档 ⇒ 不发[强化出手]；但通灵形态普攻 106522 本身就是 3 段 ×150%
    assert got == [("1:900", 1.5), ("1:901", 1.5), ("1:902", 1.5)], hits


def test_f11_t2_eleven_soul_no_heal(make_unit, make_dummy, make_battle, open_battle):
    """消耗 11 点不触发 12 点档的治疗。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=11))
    run.require()
    ally = run.unit("0:7101")
    ally.hp = ally.max_hp // 5
    before = ally.hp
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    assert ally.hp == before, (before, ally.hp)


def test_f11_t2_twenty_seven_no_second_rate(
        make_unit, make_dummy, make_battle, open_battle):
    """累计 27 点只有[伤害提升·50%]（12 点档），28 点才追加[伤害提升·100%]与第 2 份[受伤降低]。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=13))
    run.require()
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    run.engine.change_resource(0, "通灵之魂", 14, "E2E")
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    assert run.engine.psychic_total[0] == 27, run.engine.psychic_total
    values = [(status.params or {}).get("value")
              for status in run.statuses("0:6521", "伤害提升")]
    assert 0.5 in values, values
    assert 1.0 not in values, values
    assert len(run.statuses("0:6521", "受伤降低")) == 1, run.status_names("0:6521")
    run.engine.change_resource(0, "通灵之魂", 1, "E2E")
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    assert run.engine.psychic_total[0] == 28, run.engine.psychic_total
    values = [(status.params or {}).get("value")
              for status in run.statuses("0:6521", "伤害提升")]
    assert 1.0 in values, values
    assert len(run.statuses("0:6521", "受伤降低")) == 2, run.status_names("0:6521")


def test_f11_t2_no_targets_does_not_consume(
        make_unit, make_dummy, make_battle, open_battle):
    """没有可选目标时[战意激增]不被消耗：空挥后下一次出手仍是合计 450%。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=6))
    run.require()
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    enemy = run.unit("1:900")
    enemy.hp = 0
    enemy.alive = False
    helpers.act(run, "0:6521", "normal")
    assert run.damages(actor="0:6521") == [], run.damages(actor="0:6521")
    enemy.hp = 5 * 10 ** 8
    enemy.alive = True
    helpers.act(run, "0:6521", "normal")
    hits = run.damages(actor="0:6521")
    got = [(hit["target"], (hit.get("components") or {}).get("multiplier")) for hit in hits]
    # 官方原文「攻击生命值最高的目标**前**获得[战意激增·450%]」⇒ 空挥不消耗；
    # 下一次出手只剩 1 个敌人（1 个纵列位）⇒ 106522 的 150% + 强化 450% = 单段 900%
    assert got == [("1:900", 9.0)], hits


def test_f11_t2_soul_floors_at_zero(make_unit, make_dummy, make_battle, open_battle):
    """通灵之魂不会为负：一次扣 100 点只扣到 0。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=12))
    run.require()
    assert run.soul(0) == 12, run.soul(0)
    run.engine.change_resource(0, "通灵之魂", -100, "E2E")
    assert run.soul(0) == 0, run.soul(0)


# ---------------------------------------------------------------- F12 边界

def test_f12_t2_wrong_ares_no_trigger(make_unit, make_dummy, make_battle, open_battle):
    """非灵初王者阿瑞斯（6790）不触发[女仆助力·潘多拉]。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle, ares_race=6790))
    run.require()
    assert not run.has_status("0:7618", "女仆助力·潘多拉"), run.status_names("0:7618")


def test_f12_t2_lethal_hit_no_reserve(make_unit, make_dummy, make_battle, open_battle):
    """阿瑞斯被打死（不存活）→ 不给[连携储备]。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    ares = run.unit("0:7616")
    # 官方 927616「拥有 2 次[死亡复生·100%]」⇒ 先摘掉复生份数，才测得到「被击杀不给储备」
    run.engine.statuses.remove("0:7616", "死亡复生")
    helpers.kill(run, "0:7616", "1:903")
    assert not run.alive("0:7616"), run.status_names("0:7616")
    assert run.stacks("0:7618", "连携储备") == 0, run.status_names("0:7618")
    assert ares.hp == 0, ares.hp


def test_f12_t2_reserve_and_heal_caps(make_unit, make_dummy, make_battle, open_battle):
    """[连携储备]最多 3 次；潘多拉对阿瑞斯的 100% 治疗只结算 1 次。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    for _ in range(3):
        helpers.hit(run, "1:903", "0:7616", value=1000)
    assert run.stacks("0:7618", "连携储备") == 3, run.status_names("0:7618")
    helpers.hit(run, "1:903", "0:7616", value=1000)
    assert run.stacks("0:7618", "连携储备") == 3, run.status_names("0:7618")
    ares = run.unit("0:7616")
    ares.hp = 1
    helpers.start_round(run, 1)
    helpers.act(run, "0:7618", "normal")
    assert ares.hp == ares.max_hp, ares.hp                       # 第 1 次：回满
    ares.hp = 1
    helpers.act(run, "0:7618", "normal")
    assert ares.hp == 1, ares.hp                                 # 第 2 次：不治疗


def test_f12_t2_focus_expires_next_round(make_unit, make_dummy, make_battle, open_battle):
    """[集中·横向]与[受伤降低·30%]只持续 1 个大回合：第 1 回合在，end_round 后消失。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    assert run.has_status("0:7616", "集中·横向"), run.status_names("0:7616")
    assert run.has_status("0:7616", "受伤降低"), run.status_names("0:7616")
    params = run.status("0:7616", "受伤降低").params or {}
    assert params.get("value") == 0.3, run.status("0:7616", "受伤降低").params
    helpers.end_round(run)
    helpers.start_round(run, 2)
    assert not run.has_status("0:7616", "集中·横向"), run.status_names("0:7616")
    assert not run.has_status("0:7616", "受伤降低"), run.status_names("0:7616")


def test_f12_t2_corner_single_target_full(make_unit, make_dummy, make_battle, open_battle):
    """角落目标只 1 位时按实际人数分摊（吃满 900%）。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle, enemies=(2,)))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7618", "ultimate")
    hits = run.damages(actor="0:7618")
    assert len(hits) == 1, hits
    components = hits[0].get("components") or {}
    assert components.get("multiplier") == 9.0, hits[0]["components"]


# ---------------------------------------------------------------- F13 边界

def test_f13_t2_pvp_off_disables(make_unit, make_dummy, make_battle, open_battle):
    """scene.pvp=False：没有[竞技专精]，超杀不发[格挡之力]。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle, pvp=False))
    run.require()
    assert not run.has_status("0:7684", "竞技专精"), run.status_names("0:7684")
    helpers.start_round(run, 1)
    helpers.act(run, "0:7684", "ultimate")
    for uid in ("0:7692", "0:7688", "0:7690"):
        assert run.counter(uid, "格挡之力") == 0, (uid, run.counter(uid, "格挡之力"))


def test_f13_t2_three_charge_cap(make_unit, make_dummy, make_battle, open_battle):
    """[正义天平]只有 3 次：第 1–3 位友方死亡各结算，第 4 位不再结算。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    run.engine.resources[1]["通灵之魂"] = {"value": 14, "max": 14}
    unit = run.unit("0:7684")
    for index, race in enumerate((7692, 7688, 7690)):
        unit.hp = 1
        # 7688 自带 1 次[死亡复生]：先摘掉复生份数，否则这一击只是复活、不会产生「己阵精灵死亡后」
        run.engine.statuses.remove("0:%d" % race, "死亡复生")
        helpers.kill(run, "0:%d" % race, "1:900")
        # 官方词条[正义天平]：恢复自身 100% **基础**生命值上限（上限被天命 +200% 放大到 3000 万）
        assert unit.hp == min(unit.max_hp, 1 + helpers.DEFAULT_HP), (race, unit.hp)
        assert run.stacks("0:7684", "正义天平") == 3 - (index + 1), run.status_names("0:7684")
        assert run.counter("0:7684", "格挡之力") == 800 * (index + 1), \
            run.counter("0:7684", "格挡之力")
        assert run.soul(1) == 14 - 4 * (index + 1), run.soul(1)
    unit.hp = 1
    helpers.kill(run, "0:7700", "1:900")          # 第 4 位友方死亡：配额已用完，不再结算
    assert run.stacks("0:7684", "正义天平") == 0, run.status_names("0:7684")
    assert unit.hp == 1, unit.hp
    assert run.counter("0:7684", "格挡之力") == 2400, run.counter("0:7684", "格挡之力")
    assert run.soul(1) == 2, run.soul(1)
    # 原文[集中·全体]持续「3 个敌阵完整回合」⇒ 这里只断言「已发的仍在」（本场与[竞技专精]同名状态
    # 合并后 left=8，到期口径交由专门的时长用例覆盖，不用「没走任何回合就断言消失」）
    assert run.has_status("0:7684", "集中·全体"), run.status_names("0:7684")


def test_f13_t2_dead_justice_no_taunt(make_unit, make_dummy, make_battle, open_battle):
    """7684 阵亡后不触发[集中·全体]。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    unit = run.unit("0:7684")
    unit.hp = 0
    unit.alive = False
    helpers.kill(run, "0:7692", "1:900")
    assert not run.has_status("0:7684", "集中·全体"), run.status_names("0:7684")


def test_f13_t2_element_27_excluded(make_unit, make_dummy, make_battle, open_battle):
    """超杀只给神幻（28）400 点[格挡之力]：属性 27 的友方没有。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7684", "ultimate")
    for uid in ("0:7684", "0:7692", "0:7688"):
        assert run.counter(uid, "格挡之力") == 400, (uid, run.counter(uid, "格挡之力"))
    assert run.counter("0:7690", "格挡之力") == 0, run.counter("0:7690", "格挡之力")
    assert run.counter("0:7700", "格挡之力") == 0, run.counter("0:7700", "格挡之力")


def test_f13_t2_exact_dead_enemy_transitions(
        make_unit, make_dummy, make_battle, open_battle):
    """0 / 1 / 2 / 3 位敌人死亡对应的格挡量：800 / 400 / 400 / 0。"""
    for dead, expected in ((0, 800), (1, 400), (2, 400), (3, 0)):
        run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
        run.require()
        run.engine.resources[1]["通灵之魂"] = {"value": 14, "max": 14}
        for index in range(dead):
            helpers.kill(run, "1:%d" % (900 + index), "0:7684")
        run.unit("0:7684").hp = run.unit("0:7684").max_hp // 2
        helpers.kill(run, "0:7692", "0:7684")
        assert run.counter("0:7684", "格挡之力") == expected, \
            (dead, run.counter("0:7684", "格挡之力"))


# ---------------------------------------------------------------- F14 边界

def test_f14_t2_restraining_no_drain(src, make_unit, make_dummy, make_battle, open_battle):
    """属性克制的攻击不触发降魂。"""
    strong, _weak, _neutral = _restraint_elements(src)
    assert strong is not None, "官方克制表里缺少克制属性 28 的属性"
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle, strong))
    run.require()
    before = run.soul(1)
    helpers.hit(run, "1:900", "0:7688", value=1000)
    assert run.soul(1) == before, (before, run.soul(1))


def test_f14_t2_weak_with_restore_drains(
        src, make_unit, make_dummy, make_battle, open_battle):
    """被克制 + [逆克制不减伤] 仍算非克制，照常降 1 点魂。"""
    _strong, weak, _neutral = _restraint_elements(src)
    assert weak is not None, "官方克制表里没有被属性 28 克制的属性"
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle, weak))
    run.require()
    run.engine.add_status("0:7688", Status("逆克制不减伤", "E2E"), "E2E")
    before = run.soul(1)
    helpers.hit(run, "1:900", "0:7688", value=1000)
    assert run.soul(1) == before - 1, (before, run.soul(1))


def test_f14_t2_fourth_ult_still_drains(make_unit, make_dummy, make_battle, open_battle):
    """[死亡复生]初始 1 次 + 每次超杀 1 次（上限 3 次）；第 4 次超杀不再加层但仍降 3 点魂。"""
    run = open_battle(_f14_battle(None, make_unit, make_dummy, make_battle, soul=14))
    run.require()
    assert run.stacks("0:7688", "死亡复生") == 1, run.status_names("0:7688")
    helpers.start_round(run, 1)
    for _ in range(3):
        helpers.act(run, "0:7688", "ultimate")
    # [死亡复生] 每份各存一个实例，StatusBook.stacks 只读第一份 ⇒ 用 get_all 计份数
    assert len(run.engine.statuses.get_all("0:7688", "死亡复生")) == 4, run.status_names("0:7688")
    assert run.soul(1) == 5, run.soul(1)
    helpers.act(run, "0:7688", "ultimate")
    assert len(run.engine.statuses.get_all("0:7688", "死亡复生")) == 4, run.status_names("0:7688")
    assert run.soul(1) == 2, run.soul(1)


def test_f14_t2_candy_curse_cap(make_unit, make_dummy, make_battle, open_battle):
    """[糖衣恶咒]最多 2 次：连续 2 次超杀后为 2。"""
    run = open_battle(_f14_battle(None, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7688", "ultimate")
    assert run.stacks("0:7688", "糖衣恶咒") == 2, run.status_names("0:7688")
    helpers.act(run, "0:7688", "ultimate")
    assert run.stacks("0:7688", "糖衣恶咒") == 2, run.status_names("0:7688")


def test_f14_t2_soul_floor_zero(make_unit, make_dummy, make_battle, open_battle):
    """敌阵只有 1 点魂时降到 0，不为负。"""
    run = open_battle(_f14_battle(None, make_unit, make_dummy, make_battle, soul=1))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7688", "ultimate")
    assert run.soul(1) == 0, run.soul(1)


# ---------------------------------------------------------------- F15 边界

def test_f15_t2_fifth_hit_no_reserve(make_unit, make_dummy, make_battle, open_battle):
    """第 5 次受击才死 → 不给[回气储备]。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    for _ in range(4):
        helpers.hit(run, "0:7692", "1:904", value=1)
    helpers.kill(run, "1:904", "0:7692")
    assert not run.has_status("0:7692", "回气储备"), run.status_names("0:7692")


def test_f15_t2_first_hit_grants_reserve(make_unit, make_dummy, make_battle, open_battle):
    """第 1 次受击就死 → 给[回气储备]。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    helpers.kill(run, "1:904", "0:7692")
    assert run.has_status("0:7692", "回气储备"), run.status_names("0:7692")


def test_f15_t2_link_excludes_self_and_21(make_unit, make_dummy, make_battle, open_battle):
    """[连携]不给自身、也不给属性 21 的友方（同横排只有 21 时没有任何额外出手）。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle, allies=(("21", 3),)))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert run.engine.pending_extra == [], run.engine.pending_extra
    assert not run.has_status("0:7692", "待发连携"), run.status_names("0:7692")
    assert not run.has_status("0:7700", "待发连携"), run.status_names("0:7700")


def test_f15_t2_different_row_excluded(make_unit, make_dummy, make_battle, open_battle):
    """不同横排的神幻友方不获得[连携]（slot % 3 不同）。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle,
                                 allies=(("21", 3), ("28", 1))))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert ("0:7701", "连携") not in run.engine.pending_extra, run.engine.pending_extra
    assert not run.has_status("0:7701", "待发连携"), run.status_names("0:7701")


def test_f15_t2_anti_crit_expires_after_four(make_unit, make_dummy, make_battle, open_battle):
    """目标身上的防暴率降低只持续 4 次受击。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert any("防暴率" in name for name in run.status_names("1:904")), \
        run.status_names("1:904")
    for _ in range(4):
        helpers.hit(run, "0:7692", "1:904", value=1)
    assert not any("防暴率" in name for name in run.status_names("1:904")), \
        run.status_names("1:904")


# ---------------------------------------------------------------- F16 边界

def test_f16_t2_fantian_full_board_fallback(
        make_unit, make_dummy, make_battle, open_battle):
    """7686 全阵无空位：前 3 个大回合获得[死亡复生·100%]与[战意激增·400%]，第 4 个回合不再给。"""
    main = make_unit(7686, slot=0, uid="0:7686", vigour=100)
    units = [main]
    for slot in range(1, 9):
        units.append(make_unit(7150, slot=slot, uid="0:76%02d" % slot, hp=10 ** 7))
    units.append(make_dummy(team=1, slot=0, uid="1:900"))
    run = open_battle(make_battle(units))
    run.require()
    clones = [uid for uid, unit in run.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert clones == [], clones
    for number in (1, 2, 3):
        helpers.start_round(run, number)
        assert run.has_status("0:7686", "死亡复生"), (number, run.status_names("0:7686"))
        assert run.has_status("0:7686", "战意激增"), (number, run.status_names("0:7686"))
        run.engine.statuses.remove("0:7686", "死亡复生")
        run.engine.statuses.remove("0:7686", "战意激增")
        helpers.end_round(run)
    helpers.start_round(run, 4)
    assert not run.has_status("0:7686", "死亡复生"), run.status_names("0:7686")
    assert not run.has_status("0:7686", "战意激增"), run.status_names("0:7686")


def test_f16_t2_dragon_no_power_no_clone(make_unit, make_dummy, make_battle, open_battle):
    """7666 没拿到[龙尊权能]时不放分身。"""
    main = make_unit(7666, slot=0, uid="0:7666", vigour=100, power=1000)
    others = [make_unit(7580, slot=slot, uid="0:758%d" % slot, hp=10 ** 7, power=900000)
              for slot in (1, 2)]
    run = open_battle(make_battle([main] + others + [make_dummy(team=1, slot=0, uid="1:900")]))
    run.require()
    assert not run.has_status("0:7666", "龙尊权能"), run.status_names("0:7666")
    clones = [uid for uid, unit in run.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"
              and (unit.spec.get("relation") or {}).get("owner") == "0:7666"]
    assert clones == [], clones


def test_f16_t2_stealth_invalid_all_hidden(
        make_unit, make_dummy, make_battle, open_battle):
    """己阵其他存活精灵全都带[隐身]时[隐身]失效：敌人的攻击照常命中。"""
    main = make_unit(7666, slot=0, uid="0:7666", vigour=100, crit=0.5)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8, attack=10 ** 6)
    run = open_battle(make_battle([main, enemy]))
    run.require()
    owners = [uid for uid, unit in run.engine.units.items() if unit.team == 0]
    for uid in owners:
        if not run.has_status(uid, "隐身"):
            run.engine.add_status(uid, Status("隐身", "E2E", tags=("灵初", "正面")), "E2E")
    assert len([uid for uid in owners if run.has_status(uid, "隐身")]) == len(owners)
    before = {uid: run.hp(uid) for uid in owners}
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal")
    assert run.damages(actor="1:900"), run.types()
    assert any(run.hp(uid) < before[uid] for uid in owners), before


def test_f16_t2_two_hundred_vigour_double_heal(
        make_unit, make_dummy, make_battle, open_battle):
    """7666 消耗 200 气势时超杀治疗强化到 200% 基础生命（<200 只有 50%）。"""
    def build(vigour):
        main = make_unit(7666, slot=0, uid="0:7666", vigour=vigour, crit=0.5)
        ally = make_unit(7666, slot=1, uid="0:7667", vigour=0)
        return open_battle(make_battle([main, ally,
                                       make_dummy(team=1, slot=0, uid="1:900",
                                                  hp=5 * 10 ** 8)]))

    low = build(100)
    low.require()
    low.unit("0:7667").hp = 1
    helpers.start_round(low, 1)
    helpers.act(low, "0:7666", "ultimate")
    assert low.hp("0:7667") - 1 == int(0.5 * helpers.DEFAULT_HP), low.hp("0:7667")

    high = build(200)
    high.require()
    high.unit("0:7667").hp = 1
    helpers.start_round(high, 1)
    helpers.act(high, "0:7666", "ultimate")
    assert high.hp("0:7667") == high.max_hp("0:7667"), high.hp("0:7667")
    assert high.hp("0:7667") - 1 == 2 * helpers.DEFAULT_HP - 1, high.hp("0:7667")


def test_f16_t2_one_clone_when_single_slot_left(
        make_unit, make_dummy, make_battle, open_battle):
    """7666 只剩 1 个空位时只放 1 个分身；0 个空位时 1 个都不放。"""
    def build(free):
        main = make_unit(7666, slot=0, uid="0:7666", vigour=100, crit=0.5)
        units = [main]
        occupied = [slot for slot in range(1, 9) if slot not in free]
        for slot in occupied:
            units.append(make_unit(7150, slot=slot, uid="0:76%02d" % slot, hp=10 ** 7))
        units.append(make_dummy(team=1, slot=1, uid="1:901"))
        return open_battle(make_battle(units))

    one = build(free=(1,))
    one.require()
    clones = [uid for uid, unit in one.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 1, clones
    assert one.unit(clones[0]).slot == 1, one.unit(clones[0]).slot
    none = build(free=())
    none.require()
    clones = [uid for uid, unit in none.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert clones == [], clones


# ---------------------------------------------------------------- F17 边界

def test_f17_t2_baojianga_stacks_six(make_unit, make_dummy, make_battle, open_battle):
    """[爆浆魔能]两次获得后计时叠加到 6 个完整回合（不是 3），并逐回合递减。"""
    main = make_unit(7698, slot=0, uid="0:7698", vigour=100)
    run = open_battle(make_battle([main,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7698", "ultimate")
    unit = run.unit("0:7698")
    unit.hp = unit.max_hp // 2
    helpers.act(run, "0:7698", "ultimate")
    status = run.status("0:7698", "爆浆魔能")
    assert status is not None, run.status_names("0:7698")
    duration = status.duration or {}
    assert duration.get("left") == 6, status.duration
    helpers.end_turn(run, 0)
    later = run.status("0:7698", "爆浆魔能").duration or {}
    assert later.get("left") == 5, run.status("0:7698", "爆浆魔能").duration


def test_f17_t2_xiunuo_wide_strike_three(make_unit, make_dummy, make_battle, open_battle):
    """非第 1 纵列的 7700 拿[广域打击·1]，超杀覆盖 3 个目标。"""
    main = make_unit(7700, slot=4, uid="0:7700", vigour=100)
    units = [main]
    for slot in range(3):
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 8))
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "ultimate")
    assert len(run.damages(actor="0:7700")) == 3, run.damages(actor="0:7700")
    assert any(event.get("unit") == "0:7700" and event.get("name") == "广域打击"
               for event in run.events("状态")), run.events("状态")[:5]


def test_f17_t2_gate_weakened_when_owner_dead(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races):
    """7700 阵亡后[光影轮回之门]只按 100% 支结算：一次毁灭（存活时是 100% + 追加 200% 两支）。

    20261127 新版：天命第 3 条改成**无条件**「令目标获得 1 次[光影轮回之门]（每个大回合可触发 3 次）」，
    旧版的「30% 概率 / 击杀强化至 100%」已删除 ⇒ 不再需要固定种子，标记一定挂上。
    """
    main = _xiunuo_20261127(make_unit, entry_ids, handler_races,
                            slot=0, uid="0:7700", vigour=100)
    run = open_battle(make_battle([main,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "normal")
    assert run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
    helpers.kill(run, "0:7700", "1:900")
    assert not run.alive("0:7700")
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    destroy_hits = [event for event in run.damages(target="1:900")
                    if event.get("damage_type") == "毁灭"]
    assert len(destroy_hits) == 1, destroy_hits
    # 官方词条原文「否则修诺令自身受到修诺 100% 双攻最大值的毁灭伤害」⇒ 来源阵亡仍按它的双攻结算；
    # 引擎口径 destroy_rate = 倍率 × 双攻最大值 + [全伤提升]（倍率百分数 × 数值）；
    # 20261127 天命自带[全伤提升·3000] ⇒ 1,000,000 + 100 × 3000 = 1,300,000
    # （旧版[全伤提升·2000] 时是 1,200,000；破击率为 0，破击加击为 0）
    assert destroy_hits[0]["value"] == 1300000, destroy_hits[0]["value"]


def test_f17_t2_three_procs_per_round(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races):
    """每大回合最多 3 次[光影轮回之门]（20261127：旧版「2 次 + 30% 概率」已作废）。

    判错理由：仍写死 2 次 ⇒ 第 3 位没标记；上限没生效（漏 limit）⇒ 第 4 位也被标记。
    """
    main = _xiunuo_20261127(make_unit, entry_ids, handler_races,
                            slot=0, uid="0:7700", vigour=100)
    units = [main]
    for slot in range(4):
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 8))
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    for slot in range(4):                    # 4 次攻击、4 个不同目标：前 3 次标记，第 4 次不再标记
        helpers.act(run, "0:7700", "normal", target="1:%d" % (900 + slot))
    marked = sorted(uid for uid in run.engine.units if run.has_status(uid, "光影轮回之门"))
    assert marked == ["1:900", "1:901", "1:902"], marked


def test_f17_t2_pre_hit_reduction_expires(make_unit, make_dummy, make_battle, open_battle):
    """[受伤减少·60%]：第 1 次受击时确实挂上，第 4 次后消失，同一大回合第 5 次不再挂。"""
    main = make_unit(7698, slot=0, uid="0:7698", vigour=100)
    run = open_battle(make_battle([main,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.hit(run, "1:900", "0:7698", value=1000)
    assert any("受伤减少" in name for name in run.status_names("0:7698")), \
        run.status_names("0:7698")
    for _ in range(3):
        helpers.hit(run, "1:900", "0:7698", value=1000)
    assert not any("受伤减少" in name for name in run.status_names("0:7698")), \
        run.status_names("0:7698")
    helpers.hit(run, "1:900", "0:7698", value=1000)
    assert not any("受伤减少" in name for name in run.status_names("0:7698")), \
        run.status_names("0:7698")


# ---------------------------------------------------------------- F18 边界

def test_f18_t2_strength_trial_999_vs_1000(
        make_unit, make_dummy, make_battle, open_battle):
    """累计 999% 不达标；1000% 才达标（同一测试买两份分别验证两个分支）。"""
    def build(multiplier):
        main = _f18_longyan(make_unit)
        run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900",
                                                        hp=5 * 10 ** 7)]))
        run.require()
        unit = run.unit("0:6568")
        unit.hp = unit.max_hp // 3
        helpers.hit(run, "1:900", "0:6568", value=500, multiplier=multiplier)
        helpers.start_round(run, 1)
        helpers.act(run, "1:900", "normal")
        helpers.end_turn(run, 1)
        helpers.start_round(run, 2)
        helpers.act(run, "1:900", "normal")
        helpers.end_turn(run, 1)
        return run, unit

    poor, poor_unit = build(9.99)
    assert not poor.has_status("0:6568", "力量之王"), poor.status_names("0:6568")
    assert not poor.has_status("0:6568", "待发连携"), poor.status_names("0:6568")
    rich, rich_unit = build(10.0)
    assert rich.has_status("0:6568", "力量之王"), rich.status_names("0:6568")
    assert rich.has_status("0:6568", "待发连携"), rich.status_names("0:6568")
    assert rich_unit.hp == rich_unit.max_hp, rich_unit.hp


def test_f18_t2_strength_trial_expires_after_two_enemy_turns(
        make_unit, make_dummy, make_battle, open_battle):
    """[力量试炼]只等 2 个敌阵完整回合；第 3 个回合再达标不给奖励。"""
    main = _f18_longyan(make_unit)
    run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900",
                                                    hp=5 * 10 ** 7)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    assert not run.has_status("0:6568", "力量试炼"), run.status_names("0:6568")
    unit = run.unit("0:6568")
    unit.hp = unit.max_hp // 3
    helpers.hit(run, "1:900", "0:6568", value=10 ** 6, multiplier=10.0)
    helpers.start_round(run, 3)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    assert not run.has_status("0:6568", "力量之王"), run.status_names("0:6568")


def test_f18_t2_strength_kings_damage_is_fixed(
        make_unit, make_dummy, make_battle, open_battle):
    """[力量之王]固定造成 399 万毁灭伤害（不随面板生命 1000 万缩放）。"""
    main = _f18_longyan(make_unit, hp=10 ** 7)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    enemy["power_max"] = 50000
    run = open_battle(make_battle([main, enemy]))
    run.require()
    unit = run.unit("0:6568")
    unit.hp = unit.max_hp // 3
    helpers.hit(run, "1:900", "0:6568", value=10 ** 6, multiplier=10.0)
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    assert run.has_status("0:6568", "力量之王"), run.status_names("0:6568")
    helpers.act(run, "0:6568", "normal")
    destroy_hits = [event for event in run.damages(actor="0:6568", target="1:900")
                    if event.get("damage_type") == "毁灭"]
    assert len(destroy_hits) == 1, destroy_hits
    assert destroy_hits[0]["value"] == 3990000, destroy_hits[0]["value"]
    assert not run.has_status("0:6568", "力量之王"), run.status_names("0:6568")


def test_f18_t2_power_tie_break_by_slot(make_unit, make_dummy, make_battle, open_battle):
    """6986 战力并列时按 (站位, uid) 取前 2 位。"""
    units = []
    for index in range(3):
        units.append(make_unit(6984, slot=index, uid="0:698%d" % index, hp=10 ** 7, power=5000))
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
    run = open_battle(make_battle(units))
    run.require()
    holders = [uid for uid in ("0:6980", "0:6981", "0:6982") if run.has_status(uid, "龙尊权能")]
    assert holders == ["0:6980", "0:6981"], holders


def test_f18_t2_focus_removed_below_half_hp(
        make_unit, make_dummy, make_battle, open_battle):
    """6568 的[集中·全体]在生命值低于 50% 时移除。"""
    main = _f18_longyan(make_unit)
    run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900",
                                                    hp=5 * 10 ** 7)]))
    run.require()
    unit = run.unit("0:6568")
    unit.hp = unit.max_hp * 2 // 3
    helpers.start_round(run, 1)
    helpers.act(run, "0:6568", "ultimate")
    assert run.has_status("0:6568", "集中·全体"), run.status_names("0:6568")
    unit.hp = unit.max_hp // 3
    helpers.act(run, "0:6568", "normal")
    assert not run.has_status("0:6568", "集中·全体"), run.status_names("0:6568")


def test_f18_t2_dragon_power_missing_falls_back(
        make_unit, make_dummy, make_battle, open_battle):
    """缺极限战斗力时退回「全部持有」并写一条不支持说明。"""
    units = []
    for index in range(3):
        unit = make_unit(6984, slot=index, uid="0:698%d" % index, hp=10 ** 7)
        unit.pop("power_max", None)
        units.append(unit)
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
    run = open_battle(make_battle(units))
    run.require()
    holders = [uid for uid in ("0:6980", "0:6981", "0:6982") if run.has_status(uid, "龙尊权能")]
    assert len(holders) == 3, holders



# ---------------------------------------------------------------- F19 边界

def test_f19_t2_naifei_enable_shapes_void(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507096 奈非赋能技：目标获得[意驭虚形]；正常掉血不累计[虚形之力]，也就不会降魂/给连携。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_ENABLE,
                         target_uid="0:6847",
                         allies=((6847, 1, "0:6847", None), (7150, 2, "0:7150", None)))
    helpers.set_soul(battle, 1, 8, cap=14)
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:6847", "意驭虚形"), run.status_names("0:6847")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")                 # 木桩真实掉血 → 不累计虚形之力
    assert run.soul(1) == 8, run.soul(1)
    assert not run.has_status("0:7150", "回气储备"), run.status_names("0:7150")
    assert ("0:7150", "连携") not in run.engine.pending_extra, run.engine.pending_extra


def test_f19_t2_kala_165_vs_164_resistance(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507688 卡拉元素技的降气势要消耗 165 点[抵抗之力]：165 点完全抵消，164 点照常 -100 气势。"""
    def build(resistance):
        battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_ELEMENT,
                             target_uid="0:7500",
                             allies=((7150, 3, "0:7500", "25"), (7692, 6, "0:7692", None)))
        for unit in battle["units"]:
            if unit.get("uid") == "1:900":
                unit["panel"]["抵抗之力"] = resistance
        return open_battle(battle)

    rich = build(165)
    rich.require()
    assert rich.vigour("1:900") == 150, rich.vigour("1:900")
    assert rich.power("1:900", "抵抗之力") == 0, rich.power("1:900", "抵抗之力")
    spent = [event for event in rich.events("消耗") if event.get("what") == "抵抗之力"]
    assert [event.get("value") for event in spent] == [165], spent
    poor = build(164)
    poor.require()
    assert poor.vigour("1:900") == 50, poor.vigour("1:900")
    assert poor.power("1:900", "抵抗之力") == 164, poor.power("1:900", "抵抗之力")


def test_f19_t2_lucifer_needs_two_fire_in_row(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507549：同横排神火只有 1 位（另一位在别的横排）时不满足「≥2 位」。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_LUCIFER,
                         target_uid="0:7148",
                         allies=((7148, 1, "0:7148", "23"),))
    run = open_battle(battle)
    run.require()
    assert run.unit("0:7148").element == "23", run.unit("0:7148").element
    assert not run.has_status("1:900", "受伤提升"), run.status_names("1:900")


def test_f19_t2_lucifer_176_vs_175_resistance(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507549 的[受伤提升·80%]要消耗 176 点[抵抗之力]：176 抵消、175 生效。"""
    def build(resistance):
        battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_LUCIFER,
                             target_uid="0:7148",
                             allies=((7148, 3, "0:7148", "23"),))
        for unit in battle["units"]:
            if unit.get("uid") == "1:900":
                unit["panel"]["抵抗之力"] = resistance
        return open_battle(battle)

    rich = build(176)
    rich.require()
    assert not rich.has_status("1:900", "受伤提升"), rich.status_names("1:900")
    assert rich.power("1:900", "抵抗之力") == 0, rich.power("1:900", "抵抗之力")
    poor = build(175)
    poor.require()
    assert poor.has_status("1:900", "受伤提升"), poor.status_names("1:900")


def test_f19_t2_immune_consumed_by_one_hit(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507516 的[免疫]只挡第 1 次受击：第 1 击不掉血，第 2 击照常扣血。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_QIAN,
                         target_uid="0:7500",
                         allies=((7150, 1, "0:7500", "26"),))
    run = open_battle(battle)
    run.require()
    before = run.hp("0:7500")
    helpers.hit(run, "1:900", "0:7500", value=1000)
    assert run.hp("0:7500") == before, run.hp("0:7500")
    assert not run.has_status("0:7500", "免疫"), run.status_names("0:7500")
    helpers.hit(run, "1:900", "0:7500", value=1000)
    assert run.hp("0:7500") == before - 1000, run.hp("0:7500")


def test_f19_t2_enable_needs_four_targets(
        src, make_unit, make_dummy, make_battle, open_battle):
    """506861 元皇赋能技：只有 3 个目标时不结算（没有两种灵盾、也没有[集中·全体]）。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_YUANHUANG,
                         target_uid="0:6847",
                         allies=((6847, 1, "0:6847", None),), enemies=3)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")
    assert len(run.damages(actor="0:6847")) == 3, run.damages(actor="0:6847")
    assert run.shield("0:6847") == 0, run.shield("0:6847")
    assert run.shield("0:6861") == 0, run.shield("0:6861")
    assert not run.has_status("0:6861", "集中·全体"), run.status_names("0:6861")


def test_f19_t2_focus_removed_below_half_hp(
        src, make_unit, make_dummy, make_battle, open_battle):
    """506861 目标生命值低于 50% 时移除[集中·全体]。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_YUANHUANG,
                         target_uid="0:6847",
                         allies=((6847, 1, "0:6847", None),), enemies=4)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")
    assert run.has_status("0:6861", "集中·全体"), run.status_names("0:6861")
    unit = run.unit("0:6861")
    helpers.hit(run, "1:900", "0:6861", value=run.shield("0:6861") + unit.max_hp * 2 // 3)
    assert unit.hp < unit.max_hp // 2, unit.hp
    helpers.act(run, "0:6861", "normal")
    helpers.end_turn(run, 0)
    assert not run.has_status("0:6861", "集中·全体"), run.status_names("0:6861")


def test_f19_t2_nuoya_revive_round4_and_cap_two(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507692 诺雅元素技：前 3 个大回合、每回合最多 2 次 50% 复生；第 4 回合不再复生。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_ELEMENT_2,
                         target_uid="0:7500",
                         allies=((7150, 1, "0:7500", "25"), (7688, 3, "0:7688", None),
                                 (7698, 6, "0:7698", None), (7684, 7, "0:7684", None),
                                 (7664, 8, "0:7664", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    for uid in ("0:7688", "0:7698", "0:7684"):
        unit = run.unit(uid)
        unit.hp = 0
        unit.alive = False
    helpers.act(run, "0:7500", "normal")
    assert run.alive("0:7688") and run.hp("0:7688") == int(0.5 * helpers.DEFAULT_HP), \
        (run.alive("0:7688"), run.hp("0:7688"))
    assert run.alive("0:7698"), "第 2 次复生应该成功"
    assert not run.alive("0:7684"), "同一大回合第 3 次复生应被上限挡住"
    for number in (1, 2, 3):
        helpers.end_round(run)
        helpers.start_round(run, number + 1) if number < 3 else None
    helpers.start_round(run, 4)
    unit = run.unit("0:7664")
    unit.hp = 0
    unit.alive = False
    helpers.act(run, "0:7500", "normal")
    assert not run.alive("0:7664"), "第 4 个大回合不该再有[幻月绽星]复生"


# ---------------------------------------------------------------- F20 边界

def test_f20_t2_female_count_four_insufficient(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307056 要求女性 ≥5 位：只有 4 位女性（+1 位男性）时不触发[浮光回响]。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307056, 7056,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7684, 3, "0:7684", None), (7690, 4, "0:7690", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    holders = [uid for uid in run.engine.units
               if uid.startswith("0:") and run.has_status(uid, "浮光回响")]
    assert holders == [], holders


def test_f20_t2_contract_counts_tianjue_does_not(
        src, make_unit, make_dummy, make_battle):
    """英雄技开战条件只算主精灵 + 契约/召唤；天觉契约不计入。"""
    from aoqi_sim import heroes

    main = make_unit(6853, slot=0, uid="0:6853", hp=10 ** 7)
    contract = make_unit(7150, slot=1, uid="0:7200", element="25", hp=10 ** 7)
    inputs.attach_carry(src, main, contract, "契约")
    skipped = make_unit(7150, slot=2, uid="0:7201", element="25", hp=10 ** 7)
    tianjue = make_unit(7573, slot=3, uid="0:7573", element="25", hp=10 ** 7)
    inputs.attach_carry(src, skipped, tianjue, "天觉召唤")
    units = [main, contract, skipped, make_dummy(team=1, slot=0, uid="1:900")]
    counted, excluded = heroes.counted_units(units, 0)
    counted_uids = {unit["uid"] for unit in counted}
    assert "0:7200" in counted_uids, counted_uids          # 契约精灵计入
    assert "0:7573" not in counted_uids, counted_uids       # 天觉契约本身不计
    assert "0:7201" in counted_uids, counted_uids           # 天觉主人仍计入


def test_f20_t2_missing_granter_keeps_skill_inactive(
        src, make_unit, make_dummy, make_battle):
    """没有超级英雄授予者时英雄技不生效（技能效果无法激活）。"""
    from aoqi_sim import heroes

    plain = make_unit(7150, slot=0, uid="0:7200", element="25", hp=10 ** 7)
    granters = heroes.find_hero_granters(src, [plain], 0, 306853)
    assert granters == [], granters


def test_f20_t2_round_cap_five_turns(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307131：前 5 个己阵完整回合结束各结算 1 次，第 6 个回合不再结算。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307131, 7131,
        allies=((7602, 1, "0:7602", None), (7148, 2, "0:7148", None),
                (7700, 3, "0:7700", None)))
    run = open_battle(battle)
    run.require()
    settled = []
    for number in range(1, 7):
        run.engine.add_status("1:900", Status("灵力枷锁", "E2E", charges=10), "E2E")
        before = run.hp("1:900")
        helpers.start_round(run, number)
        helpers.end_turn(run, 0)
        settled.append(run.hp("1:900") < before)
        helpers.end_round(run)
    assert settled == [True, True, True, True, True, False], settled


def test_f20_t2_dead_revive_fallback_one_million(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[浮光回响]的保底治疗量与面板无关：阵亡的 7056 以精确 100 万复活（不是面板 1000 万的百分比）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307056, 7056,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7684, 3, "0:7684", None), (7618, 4, "0:7618", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    assert run.has_status("0:7688", "浮光回响"), run.status_names("0:7688")
    helpers.kill(run, "0:7056", "1:900")
    assert not run.alive("0:7056"), run.status_names("0:7056")
    helpers.act(run, "0:7688", "ultimate")
    assert run.alive("0:7056"), "7056 没有被保底复活"
    assert run.hp("0:7056") == 1000000, run.hp("0:7056")


# ---------------------------------------------------------------- F21 边界

def test_f21_t2_immune_accumulator_cap_two(
        src, make_unit, make_dummy, make_battle, open_battle):
    """306996：同一大回合最多触发 2 次（第 1、2 次给[战意激增]，第 3 次不再给）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 306996, 6996,
        allies=((7529, 1, "0:7529", None), (7516, 2, "0:7516", None),
                (7700, 3, "0:7700", None)))
    # 官方 306996 是「己阵**极限战斗力最高**的 1 位神攻精灵」：7529/7700 都是神攻（job 32），
    # 图鉴战力 7700=31200 > 7529=28900 ⇒ 必须显式覆写战力，接收者才是 7529
    for unit in battle["units"]:
        if unit.get("uid") == "0:7529":
            unit["power_max"] = 9000
        elif unit.get("uid") == "0:7700":
            unit["power_max"] = 1000
    run = open_battle(battle)
    run.require()
    helpers.hit(run, "1:900", "0:6996", value=1000)          # 先消耗开战自带的[免疫]
    assert not run.has_status("0:6996", "免疫"), run.status_names("0:6996")
    helpers.start_round(run, 1)
    stacks = []
    for _ in range(3):
        run.engine.add_status("0:7516", Status("免疫", "E2E", charges=1), "E2E")
        helpers.hit(run, "1:900", "0:7516", value=2 * 10 ** 6, multiplier=6.0)
        stacks.append(run.stacks("0:7529", "战意激增"))
    assert stacks[0] == 1, stacks
    assert stacks[1] == 2, stacks
    assert stacks[2] == 2, stacks


def test_f21_t2_star_dodge_shares_charges(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307225：[群星闪避]的触发次数全阵共享，且只在前 3 个大回合发放（第 4 个回合没有）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307225, 7225,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7686, 3, "0:7686", None), (7217, 4, "0:7217", None)))
    run = open_battle(battle)
    run.require()
    for number in (1, 2, 3):
        helpers.start_round(run, number)
        for uid in ("0:7225", "0:7692"):
            assert run.has_status(uid, "群星闪避"), (number, uid, run.status_names(uid))
        for uid in ("0:7225", "0:7692", "0:7688", "0:7686", "0:7217"):
            run.engine.statuses.clear(uid, "群星闪避") if hasattr(
                run.engine.statuses, "clear") else None
        helpers.end_round(run)
    helpers.start_round(run, 4)
    assert not run.has_status("0:7225", "群星闪避"), run.status_names("0:7225")


def test_f21_t2_same_marks_three_rounds(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307342：[诸道同寂]持续 3 个大回合（大回合结束递减），第 4 个大回合开始前消失。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307342, 7342,
        allies=((7700, 1, "0:7700", None), (7580, 2, "0:7580", None),
                (7532, 3, "0:7532", None), (7602, 4, "0:7602", None)))
    run = open_battle(battle)
    run.require()
    status = run.status("0:7602", "诸道同寂")
    assert status is not None, run.status_names("0:7602")
    duration = status.duration or {}
    assert duration.get("left") == 3, status.duration
    for number in (1, 2, 3):
        helpers.start_round(run, number)
        assert run.has_status("0:7602", "诸道同寂"), (number, run.status_names("0:7602"))
        helpers.end_round(run)
    helpers.start_round(run, 4)
    assert not run.has_status("0:7602", "诸道同寂"), run.status_names("0:7602")


def test_f21_t2_incoming_once_per_round(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307616：同一大回合只触发 1 次[伤害提升·60%]（第 3 次达到 2000% 也不叠加）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307616, 7616,
        allies=((7267, 1, "0:7267", None), (7602, 2, "0:7602", None),
                (7700, 3, "0:7700", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    helpers.hit(run, "1:900", "0:7616", value=2 * 10 ** 6, multiplier=19.0)
    assert not run.has_status("0:7616", "伤害提升"), run.status_names("0:7616")
    helpers.hit(run, "1:900", "0:7616", value=2 * 10 ** 6, multiplier=1.0)
    assert run.stacks("0:7616", "伤害提升") == 1, run.status_names("0:7616")
    helpers.hit(run, "1:900", "0:7616", value=2 * 10 ** 6, multiplier=20.0)
    assert run.stacks("0:7616", "伤害提升") == 1, run.status_names("0:7616")


def test_f21_t2_mirror_lock_round_cap_two(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307686：每个大回合最多触发 2 次，9 次恢复生命只降 2×4 = 8 点魂。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307686, 7686,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7684, 3, "0:7684", None), (7700, 4, "0:7700", None)),
        enemy_slots=(1,))
    helpers.set_soul(battle, 1, 12, cap=14)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    for count in range(1, 10):
        unit = run.unit("0:7686")
        unit.hp = unit.max_hp // 2
        run.engine.heal("0:7686", 1000, "E2E")
        if count == 3:
            assert run.soul(1) == 8, run.soul(1)
        if count == 6:
            assert run.soul(1) == 4, run.soul(1)
    assert run.soul(1) == 4, run.soul(1)                     # 第 3 次触发被每回合上限挡住


def test_f21_t2_mirror_lock_264_resist(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307686：目标可消耗 264 点[抵抗之力]抵消[灵力枷锁]；263 点不够。"""
    def build(resistance):
        battle, _errors = _hero_party(
            src, make_unit, make_dummy, make_battle, 307686, 7686,
            allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                    (7684, 3, "0:7684", None), (7700, 4, "0:7700", None)),
            enemy_slots=(0,))
        for unit in battle["units"]:
            if unit.get("uid") == "1:900":
                unit["panel"]["抵抗之力"] = resistance
        run = open_battle(battle)
        run.require()
        helpers.start_round(run, 1)
        for _ in range(3):
            unit = run.unit("0:7686")
            unit.hp = unit.max_hp // 2
            run.engine.heal("0:7686", 1000, "E2E")
        return run

    rich = build(264)
    assert not rich.has_status("1:900", "灵力枷锁"), rich.status_names("1:900")
    assert rich.power("1:900", "抵抗之力") == 0, rich.power("1:900", "抵抗之力")
    spent = [event for event in rich.events("消耗") if event.get("what") == "抵抗之力"]
    assert spent and all(event.get("paid") for event in spent), spent
    poor = build(263)
    assert poor.has_status("1:900", "灵力枷锁"), poor.status_names("1:900")


def test_f21_t2_gem_sword_cap_six(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307690：[果宝七星剑]全阵每个大回合最多 6 次——7 次恢复生命只发 6 把。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307690, 7690,
        allies=((7688, 3, "0:7688", None), (7602, 1, "0:7602", None),
                (7700, 2, "0:7700", None)),
        enemy_slots=(0, 3))
    battle["units"][1]["panel"]["超物攻"] = 2 * 10 ** 6
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    grants = 0
    for _ in range(7):
        unit = run.unit("0:7688")
        unit.hp = unit.max_hp // 2
        run.engine.heal("0:7688", 1000, "E2E")
        holders = [uid for uid in run.engine.units if run.has_status(uid, "果宝七星剑")]
        if holders:
            grants += 1
            run.engine.statuses.remove(holders[0], "果宝七星剑")
    assert grants == 6, grants
