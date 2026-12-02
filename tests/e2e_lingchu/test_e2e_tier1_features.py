# -*- coding: utf-8 -*-
"""灵初机制 E2E：Tier 1 正常路径（F1–F21 各 ≥5 条）。

每条测试都用真实官方资源装配真实单位，并驱动真实 `aoqi_sim` 引擎；
未实现的机制按计划以 AssertionError 失败，不使用任何 mock 或伪造判定。
"""
import json

import pytest

from aoqi_sim import carry_runtime, inputs
from aoqi_sim.assemble import assemble_unit
from aoqi_sim.engine import Engine
from aoqi_sim.model import normalize_input
from aoqi_sim.status import Status

# 各特性共用的官方编号（raceId / 技能号）：全文件只声明一次（避免同名重复定义）
F6_RACE, F6_LEGEND = 6847, 926847
F8_RACE, F8_LEGEND, F8_ULT, F8_PARTNER_FALLBACK = 6561, 926561, 206561, 7150
F10_NEW_RACES = (7698, 7700)
F10_LEGEND = {6761: 926761, 7210: 927210, 7261: 927261, 7495: 927495, 7257: 927257, 7514: 927514}
F11_RACE, F11_LEGEND = 6521, 926521
F12_RACE, F12_ARES, F12_LEGEND = 7618, 7616, 927618
F13_RACE, F13_ALLIES = 7684, (7692, 7688, 7690)
F14_RACE, F14_LEGEND = 7688, 927688
F15_RACE = 7692
F16_RACE, F16_FANTIAN = 7666, 7686
F17_TIANWANG, F17_XIUNUO = 7698, 7700
F19_ELEMENT, F19_ELEMENT_2 = 507688, 507692
F19_WHITE, F19_QIAN, F19_LUCIFER = 507395, 507516, 507549
F19_ENABLE, F19_YUANHUANG = 507096, 506861
F20_HEROES = (306853, 307502, 307683, 306916, 306553, 306558, 306718, 306909, 307006,
              307056, 307090, 307131, 307148, 307217, 307602)
F21_HEROES = (306840, 306996, 307225, 307342, 307616, 307686, 307690)

from tests.e2e_lingchu import helpers

# ---------------------------------------------------------------- F1 6686 菲娜娜

F1_RACE = 6686
F1_NORMAL, F1_ULT = 106686, 206686


def _f1_attack(make_unit, make_dummy, make_battle, open_battle, slots, kind="ultimate",
               errors=None, vigour=None):
    """6686 对 N 个横排首位单位出手一次，返回本次对局。

    slots 是「横排」位次：横排 = policy 的 slot % 3（0/3/6 是同一横排），所以不同横排要取 0/1/2。
    vigour 给出时在出手前改气势：开战气势是面板 +50（100→150 = 满），超杀气势加成 1.5；
    设回 100 后加成 1.0，方便用「超杀 ≈ 普攻 × 4.5」的倍率关系断言。
    """
    attacker = make_unit(F1_RACE, slot=0, uid="0:6686", vigour=100, magic=True, errors=errors)
    enemies = [make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 7)
               for slot in slots]
    run = open_battle(make_battle([attacker] + enemies))
    run.require()
    helpers.start_round(run, 1)
    if vigour is not None:
        run.unit("0:6686").vigour = vigour
    helpers.act(run, "0:6686", kind)
    return run


def test_f1_t1_official_text_declares_row_fronts_and_total(
        src):
    """官方超杀原文：攻击各横排最靠前 + 合计 900%（数据来源是 20261120 SWF）。"""
    text = helpers.skill_text(src, F1_ULT)
    assert "攻击各横排最靠前的敌人" in text, text
    assert "合计造成900%攻击伤害" in text, text
    entry = helpers.skill_entry(src, F1_ULT)
    assert entry.get("split_total") == 9.0, entry
    rule = entry.get("target_rule") or {}
    assert rule.get("kind") == "各横排首位", entry


def _f1_multipliers(run):
    return [(hit.get("components") or {}).get("multiplier") for hit in run.damages(actor="0:6686")]


def test_f1_t1_three_rows_split_three_ways(make_unit, make_dummy, make_battle, open_battle):
    """3 个横排各有首位 → 每个目标吃 300%，三段合计等于单目标 900%。"""
    run = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0, 1, 2])
    hits = run.damages(actor="0:6686")
    assert len(hits) == 3, hits
    assert {hit["target"] for hit in hits} == {"1:900", "1:901", "1:902"}, hits
    assert _f1_multipliers(run) == [3.0, 3.0, 3.0], _f1_multipliers(run)
    values = [hit["value"] for hit in hits]
    assert len(set(values)) == 1, values                        # 三段等分
    assert [hit["components"]["whole_up"] for hit in hits] == [4000 * 300] * 3, hits[0]
    single = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0])
    full = [hit["value"] for hit in single.damages(actor="0:6686")]
    assert full, single.error
    assert values[0] * 3 == full[0], (values, full)


def test_f1_t1_two_rows_split_four_hundred_fifty(make_unit, make_dummy, make_battle, open_battle):
    """2 个横排 → 各 450%，合计仍是 900%。"""
    run = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0, 1])
    hits = run.damages(actor="0:6686")
    assert {hit["target"] for hit in hits} == {"1:900", "1:901"}, hits
    assert _f1_multipliers(run) == [4.5, 4.5], _f1_multipliers(run)
    values = [hit["value"] for hit in hits]
    assert values[0] == values[1], values
    single = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0])
    full = [hit["value"] for hit in single.damages(actor="0:6686")]
    assert full and values[0] * 2 == full[0], (values, full)


def test_f1_t1_one_row_takes_full_nine_hundred(make_unit, make_dummy, make_battle, open_battle):
    """只剩 1 个横排 → 单个目标吃满 900%（气势加成归 1.0 后超杀 = 普攻 × 4.5）。"""
    run = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0], vigour=100)
    assert _f1_multipliers(run) == [9.0], _f1_multipliers(run)
    values = [hit["value"] for hit in run.damages(actor="0:6686")]
    assert len(values) == 1, values
    normal = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0], kind="normal",
                        vigour=100)
    assert _f1_multipliers(normal) == [2.0], _f1_multipliers(normal)
    normal_values = [hit["value"] for hit in normal.damages(actor="0:6686")]
    assert normal_values, normal.error
    assert values[0] * 2 == normal_values[0] * 9, (values, normal_values)


def test_f1_t1_empty_first_row_uses_depth_one_front(
        make_unit, make_dummy, make_battle, open_battle):
    """第 1 横排没有单位时，横排首位取该排纵深最靠前的存活单位（3/4 号格各是一个横排）。"""
    run = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [3, 4])
    targets = {hit["target"] for hit in run.damages(actor="0:6686")}
    assert targets == {"1:903", "1:904"}, targets
    assert _f1_multipliers(run) == [4.5, 4.5], _f1_multipliers(run)


def test_f1_t1_legend_buffs_before_action_and_decays_healing(
        make_unit, make_dummy, make_battle, open_battle):
    """天命：出手前获得[全伤提升·4000]（单目标 4000×900）；攻击没有灵盾的目标挂[疗愈衰减·45%]。"""
    run = _f1_attack(make_unit, make_dummy, make_battle, open_battle, [0])
    hits = run.damages(actor="0:6686")
    assert len(hits) == 1, hits
    components = hits[0].get("components") or {}
    assert components.get("whole_up") == 4000 * 900, hits[0]["components"]
    target = "1:900"
    decay = run.status(target, "疗愈衰减")
    assert decay is not None, run.status_names(target)
    params = decay.params or {}
    assert params.get("value") == 0.45, decay.to_dict()


# ---------------------------------------------------------------- F2 7580  Almighty

F2_RACE = 7580
F2_FORM = 7581
F2_CONTRACT = 7573
# 6 只「恢复其」写法精灵 → 官方技能号（6515/6521/7012 在神运技，6799/7006/7237 在超杀）
F2_RECOVER_SKILLS = ((6515, 926515), (6521, 926521), (6799, 206799),
                     (7006, 207006), (7012, 927012), (7237, 207237))


def _f2_battle(src, make_unit, make_dummy, make_battle, errors=None, with_summon=True):
    """7580 + 天觉契约精灵（官方携带关系：召唤技在开战时按[龙尊权能]创建）。"""
    owner = make_unit(F2_RACE, slot=0, uid="0:7580", vigour=100, magic=True, errors=errors)
    if with_summon:
        partner = make_unit(F2_CONTRACT, slot=None, uid="0:7573", magic=True)
        inputs.attach_carry(src, owner, partner, "天觉召唤")
        owner["summon"] = partner
    enemies = [make_dummy(team=1, slot=0, uid="1:900"), make_dummy(team=1, slot=1, uid="1:901")]
    return make_battle([owner] + enemies)


def test_f2_t1_almighty_table_supports_both_dragon_clauses(src):
    """AlmightyConfigXML 的 7580 记录：超级英雄 / 召唤 / 通灵 / 龙形态四段全部可解析。"""
    meta = (src.get("almighty") or {}).get(7580) or (src.get("almighty") or {}).get("7580")
    assert isinstance(meta, dict), "AlmightyConfigXML 缺少 7580 记录"
    support = carry_runtime.almighty_item_support(meta)
    assert support["available"] is True, support
    unsupported = [item for item in support["items"] if not item["supported"]]
    assert unsupported == [], unsupported


def test_f2_t1_psychic_text_matches_runtime_constant(src):
    """20261120 SWF 的龙形态原文与运行时识别标准逐字一致（含[恢复其]写法）。"""
    meta = (src.get("almighty") or {}).get(7580) or (src.get("almighty") or {}).get("7580")
    text = (meta or {}).get("psychic") or ""
    normalize = lambda value: "".join((value or "").split()).rstrip("。；;")
    assert normalize(text) == normalize(carry_runtime.PSYCHIC_TEXT), text


def test_f2_t1_round_two_transforms_into_dragon_form(src, make_unit, make_dummy, make_battle, open_battle):
    """第 2 个大回合开始：有[龙尊权能] → 化身龙形态（视为变身）。"""
    run = open_battle(_f2_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    assert run.has_status("0:7580", "龙尊权能"), run.status_names("0:7580")
    helpers.start_round(run, 2)
    assert run.has_status("0:7580", "龙形态"), run.status_names("0:7580")
    assert run.events("变身", unit="0:7580"), run.types()


def test_f2_t1_round_three_also_transforms(src, make_unit, make_dummy, make_battle, open_battle):
    """第 3 个大回合开始同样结算龙形态（变身只发生一次，状态延续）。"""
    run = open_battle(_f2_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 2)
    helpers.start_round(run, 3)
    assert run.has_status("0:7580", "龙形态"), run.status_names("0:7580")
    assert len(run.events("变身", unit="0:7580")) == 1, run.events("变身")


def test_f2_t1_dragon_form_grants_preempt(src, make_unit, make_dummy, make_battle, open_battle):
    """龙形态落地时获得[抢占先机]。"""
    run = open_battle(_f2_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 2)
    assert run.has_status("0:7580", "抢占先机"), run.status_names("0:7580")


def test_f2_t1_contract_ally_healed_at_round_two(src, make_unit, make_dummy, make_battle, open_battle):
    """第 2 大回合开始：天觉契约精灵恢复自身 100% 基础生命值上限。"""
    run = open_battle(_f2_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    contract = next((uid for uid, unit in run.engine.units.items()
                     if (unit.spec.get("relation") or {}).get("kind") == "天觉契约"), None)
    assert contract is not None, "开战没有召唤天觉契约精灵"
    unit = run.unit(contract)
    unit.hp = max(1, unit.max_hp // 4)
    before = unit.hp
    helpers.start_round(run, 2)
    # 「恢复自身 100% 基础生命值上限」：天觉契约的基础生命就是构造时给的面板生命
    assert unit.hp - before == helpers.DEFAULT_HP, (before, unit.hp, unit.max_hp)


def test_f2_t1_six_recover_qi_skills_use_official_wording(src):
    """20261120 SWF：6 只精灵的相关技能原文都是「恢复其…」写法（不是「恢复自身」）。"""
    bad = []
    for race, skill_id in F2_RECOVER_SKILLS:
        text = helpers.skill_text(src, skill_id)
        if "恢复其" not in text:
            bad.append((race, skill_id, text))
    assert bad == [], bad


def _f2_recover_party(make_unit, make_dummy, make_battle, open_battle, race):
    """三只同比例受损友方 + 一只木桩：按 (站位, uid) 取最低的 2 位，便于断言精确治疗量。"""
    main = make_unit(race, slot=0, uid="0:%d" % race, vigour=100)
    units = [main]
    for index in range(3):
        units.append(make_unit(7150, slot=1 + index, uid="0:76%02d" % index, hp=10 ** 7))
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8))
    run = open_battle(make_battle(units))
    run.require()
    for index in range(3):
        unit = run.unit("0:76%02d" % index)
        unit.hp = unit.max_hp // 5
    before = {uid: run.hp(uid) for uid in ("0:7600", "0:7601", "0:7602")}
    helpers.start_round(run, 1)
    return run, before


def test_f2_t1_two_recover_qi_ults_heal_two_lowest(
        make_unit, make_dummy, make_battle, open_battle):
    """6799 / 7237 的「恢复其 30% 基础生命值上限」只治疗生命值最低的 2 位（各 300 万）。"""
    for race in (6799, 7237):
        run, before = _f2_recover_party(make_unit, make_dummy, make_battle, open_battle, race)
        helpers.act(run, "0:%d" % race, "ultimate")
        healed = {uid: run.hp(uid) - before[uid] for uid in before if run.hp(uid) != before[uid]}
        assert healed == {"0:7600": 3000000, "0:7601": 3000000}, (race, healed)


def test_f2_t1_qilin_immunity_and_revive_highest_hp(
        make_unit, make_dummy, make_battle, open_battle):
    """7006 超杀：自身获得[免疫]；把最高生命上限的阵亡友方按 75% 基础生命复活（不是最低的）。"""
    main = make_unit(7006, slot=0, uid="0:7006", vigour=100)
    low = make_unit(7150, slot=1, uid="0:7600", hp=10 ** 7)
    high = make_unit(7150, slot=2, uid="0:7601", hp=2 * 10 ** 7)
    run = open_battle(make_battle([main, low, high,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    for uid in ("0:7600", "0:7601"):
        run.unit(uid).hp = 0
        run.unit(uid).alive = False
    helpers.start_round(run, 1)
    helpers.act(run, "0:7006", "ultimate")
    assert run.has_status("0:7006", "免疫"), run.status_names("0:7006")
    assert not run.alive("0:7600"), "生命上限较低的阵亡友方不该被复活"
    assert run.alive("0:7601"), "生命上限最高的阵亡友方没有被复活"
    assert run.hp("0:7601") == int(0.75 * 2 * 10 ** 7), run.hp("0:7601")


def test_f2_t1_kurumi_on_damage_heals_lowest(
        make_unit, make_dummy, make_battle, open_battle):
    """7012 天命：受到伤害后令生命值最低的 1 位友方恢复 100% 基础生命（可触发 2 次）。"""
    main = make_unit(7012, slot=0, uid="0:7012", vigour=100)
    ally = make_unit(7150, slot=1, uid="0:7600", hp=10 ** 7)
    run = open_battle(make_battle([main, ally,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    unit = run.unit("0:7600")
    unit.hp = 1
    helpers.start_round(run, 1)
    helpers.hit(run, "1:900", "0:7012", value=1000)
    assert unit.hp == unit.max_hp, unit.hp                     # 100% 基础生命，engine.heal 截到上限
    assert unit.hp - 1 == helpers.DEFAULT_HP - 1, unit.hp


def test_f2_t1_psychic_twelve_heals_two_lowest(
        make_unit, make_dummy, make_battle, open_battle):
    """6515 / 6521 通灵消耗 12 点：生命值最低的 2 位友方各恢复 30% 基础生命（300 万）。"""
    for race in (6515, 6521):
        main = make_unit(race, slot=0, uid="0:%d" % race, vigour=100)
        allies = [make_unit(7150, slot=1 + index, uid="0:76%02d" % index, hp=10 ** 7)
                  for index in range(2)]
        battle = make_battle([main] + allies +
                             [make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)])
        helpers.set_soul(battle, 0, 12, cap=14)
        run = open_battle(battle)
        run.require()
        run.unit("0:7600").hp = 2 * 10 ** 6
        run.unit("0:7601").hp = 2 * 10 ** 6
        helpers.start_round(run, 1)
        run.engine.trigger_psychic(0, "0:%d" % race, "E2E")
        assert run.hp("0:7600") == 5 * 10 ** 6, (race, run.hp("0:7600"))
        assert run.hp("0:7601") == 5 * 10 ** 6, (race, run.hp("0:7601"))

# ---------------------------------------------------------------- F3 coverage --offline-cache

def _coverage(argv):
    """调用 CLI 并返回退出码（argparse 的 SystemExit 也折算成退出码）。"""
    from battle_sim_main import main as sim_main

    try:
        return sim_main(argv)
    except SystemExit as exc:
        return exc.code


@pytest.fixture
def no_network(monkeypatch):
    """把 socket 层打断：一旦有人试图联网就抛 OSError（被 CLI 的 ERRORS 捕获 → 退出码 1）。"""
    import socket

    calls = []

    def boom(*args, **kwargs):
        calls.append((args, kwargs))
        raise OSError("E2E：离线模式禁止联网")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    return calls


def _read_json(path):
    with open(str(path), "rb") as stream:
        return json.loads(stream.read().decode("utf-8"))


def _read_text(path):
    with open(str(path), "rb") as stream:
        return stream.read().decode("utf-8")


def test_f3_t1_offline_coverage_exits_zero_and_writes_report(tmp_path, lingchu_catalog, no_network):
    """coverage --lingchu --offline-cache：退出码 0，写出 count 与灵初表一致的 JSON / TXT。"""
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)])
    assert code == 0, "coverage 退出码应为 0（实际 %s）" % code
    report = _read_json(tmp_path / "lingchu-status.json")
    spirits = lingchu_catalog.get("spirits") or []
    assert report["count"] == len(spirits) > 0, report.get("count")
    assert (tmp_path / "lingchu-status.txt").exists()


def test_f3_t1_txt_matches_json(tmp_path, no_network):
    """TXT 首行给出与 JSON 相同的只数与状态分布。"""
    assert _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)]) == 0
    report = _read_json(tmp_path / "lingchu-status.json")
    text = _read_text(tmp_path / "lingchu-status.txt")
    states = report.get("states") or {}
    assert "总数" in text.splitlines()[0], text.splitlines()[0]
    assert str(report["count"]) in text.splitlines()[0], text.splitlines()[0]
    assert sum(states.values()) == report["count"], states
    for label in ("已覆盖", "部分", "未建模"):
        assert label in text


def test_f3_t1_explicit_start_is_honored(tmp_path, no_network):
    """--start 显式指定缓存里的 start.xml 也能跑通（离线读取同一份版本清单）。"""
    import glob
    import os

    starts = sorted(glob.glob(os.path.join(helpers.CACHE_DIR, "play", "start~*.xml")))
    assert starts, "缓存里没有 start.xml"
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--start", starts[0], "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)])
    assert code == 0
    assert _read_json(tmp_path / "lingchu-status.json")["count"] > 0


def test_f3_t1_auto_start_discovery(tmp_path, no_network):
    """不给 --start 时自动发现唯一的 start.xml。"""
    assert _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)]) == 0
    assert _read_json(tmp_path / "lingchu-status.json")["count"] > 0


def test_f3_t1_no_network_is_really_used(tmp_path, no_network):
    """整个过程一次 socket 都没建（离线口径真的生效）。"""
    assert _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)]) == 0
    assert no_network == [], "离线模式仍然尝试联网：%s" % (no_network,)


# ---------------------------------------------------------------- F4 6603 天蛮王

F4_RACE = 6603
F4_LEGEND = 926603
F4_DEFAULT_PARTNER = 7150      # 官方携带关系表没有 6603 的契约行时用这只真实精灵当契约伙伴


def _f4_state(src, make_unit, make_dummy, make_battle, open_battle, with_contract=True):
    """6603（可选携带契约精灵）+ 一个木桩，开到开战。"""
    main = make_unit(F4_RACE, slot=0, uid="0:6603", vigour=100)
    units = [main]
    if with_contract:
        partner_race, kind = helpers.carry_partner(src, F4_RACE)
        if partner_race is None:
            partner_race, kind = F4_DEFAULT_PARTNER, "契约"
        partner = make_unit(partner_race, slot=1, uid="0:%d" % partner_race)
        inputs.attach_carry(src, main, partner, kind)
        units.append(partner)
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
    run = open_battle(make_battle(units))
    run.require()
    return run


def test_f4_t1_legend_declares_solid_defense_with_contract(src):
    """官方天命原文：携带契约精灵 → 获得[坚固防御·400]（持续 1 个大回合）。"""
    text = helpers.skill_text(src, F4_LEGEND)
    assert "若携带契约精灵" in text
    assert "[坚固防御·400]" in text
    assert "持续1个大回合" in text


def test_f4_t1_solid_defense_status_at_start(src, make_unit, make_dummy, make_battle, open_battle):
    """带契约开战：6603 获得[坚固防御]状态。"""
    run = _f4_state(src, make_unit, make_dummy, make_battle, open_battle)
    assert run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")


def test_f4_t1_solid_defense_reduces_four_million(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[坚固防御·400] 是「自身受到的伤害」减免：敌人打 6603 的每段伤害都带 -4,000,000。"""
    run = _f4_state(src, make_unit, make_dummy, make_battle, open_battle)
    dummy = run.unit("1:900")
    dummy.panel["超物攻"] = 10 ** 7
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal", target="0:6603")
    hits = run.damages(actor="1:900", target="0:6603")
    assert hits, run.damages(actor="1:900")
    components = hits[0].get("components") or {}
    solid_down = components.get("solid_down") or 0
    assert abs(solid_down) == 4 * 10 ** 6, components.get("solid_down")
    assert hits[0]["value"] == (10 ** 7 - helpers.DEFAULT_DEFENSE) - 4 * 10 ** 6, hits[0]["value"]


def test_f4_t1_contract_ally_gets_both_rates(
        src, make_unit, make_dummy, make_battle, open_battle):
    """契约精灵开战获得[伤害提升·20%]与[受伤降低·20%]。"""
    run = _f4_state(src, make_unit, make_dummy, make_battle, open_battle)
    partner = next(uid for uid in run.engine.units if uid != "0:6603" and run.unit(uid).team == 0)
    assert run.has_status(partner, "伤害提升"), run.status_names(partner)
    assert run.has_status(partner, "受伤降低"), run.status_names(partner)


def test_f4_t1_tiny_raw_damage_is_clamped_to_zero(
        src, make_unit, make_dummy, make_battle, open_battle):
    """原始伤害不足 400 万时被[坚固防御]压到 0。"""
    run = _f4_state(src, make_unit, make_dummy, make_battle, open_battle)
    helpers.start_round(run, 1)
    dummy = run.unit("1:900")
    dummy.panel["超物攻"] = 1000
    dummy.panel["超魔攻"] = 100
    helpers.act(run, "1:900", "normal")
    hits = run.damages(actor="1:900")
    assert hits, run.types()
    assert hits[0]["value"] == 0, hits[0]["value"]


# ---------------------------------------------------------------- F5 6641 我自不动

F5_RACE = 6641
F5_LEGEND = 926641
F5_HERO = 306641              # 破天道魂断归墟：2 神速 + 2 神攻 → [葬神不息]/[命尽无常]
F5_SPEED = 7150               # 神速
F5_ATTACKERS = (6686, 7618)   # 神攻


def _f5_battle(src, make_unit, make_dummy, make_battle, soul_enemy=5, soul_own=0, cap=14):
    """6641 + 英雄技 306641：让 2 位神速拿[葬神不息]、2 位神攻拿[命尽无常]。"""
    units = [make_unit(F5_RACE, slot=0, uid="0:6641", vigour=100),
             make_unit(F5_SPEED, slot=1, uid="0:7150", vigour=0)]
    for index, race in enumerate(F5_ATTACKERS):
        units.append(make_unit(race, slot=2 + index, uid="0:%d" % race, vigour=0))
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
    battle = make_battle(units)
    helpers.set_soul(battle, 0, soul_own, cap=cap)
    helpers.set_soul(battle, 1, soul_enemy, cap=cap)
    info = helpers.set_hero(battle, 0, F5_HERO, src)
    summary = info or {}
    assert summary.get("active"), info
    return battle


def test_f5_t1_legend_absorbs_three_souls(src, make_unit, make_dummy, make_battle, open_battle):
    """完整出手后吸收 3 点通灵之魂：敌阵 -3、己阵 +3。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == 2, run.soul(1)
    assert run.soul(0) == 3, run.soul(0)


def test_f5_t1_legend_grants_life_supply(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[生命补给·2000000] 发给拥有[葬神不息]的所有精灵（含自身与神速友方）。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    assert run.has_status("0:6641", "葬神不息"), run.status_names("0:6641")
    assert run.has_status("0:7150", "葬神不息"), run.status_names("0:7150")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.has_status("0:6641", "生命补给"), run.status_names("0:6641")
    assert run.has_status("0:7150", "生命补给"), run.status_names("0:7150")


def test_f5_t1_sacrifice_shield_from_life_supply(
        src, make_unit, make_dummy, make_battle, open_battle):
    """献祭[葬神不息]存活精灵的生命（留 1 点）→ 拥有[命尽无常]的精灵平分等量灵盾。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    sacrificed = (run.hp("0:6641") - 1) + (run.hp("0:7150") - 1)
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    assert run.hp("0:6641") == 1, run.hp("0:6641")
    assert run.hp("0:7150") == 1, run.hp("0:7150")
    assert run.has_status("0:6686", "命尽无常"), run.status_names("0:6686")
    assert run.has_status("0:7618", "命尽无常"), run.status_names("0:7618")
    share = sacrificed // 2
    assert run.shield("0:6686") == share, (share, run.shield("0:6686"))
    assert run.shield("0:7618") == share, (share, run.shield("0:7618"))


def test_f5_t1_ultimate_also_absorbs(src, make_unit, make_dummy, make_battle, open_battle):
    """超杀同样是「完整出手」，同样吸收 3 点。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle, soul_enemy=9))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "ultimate")
    assert run.soul(1) == 6, run.soul(1)


def test_f5_t1_second_round_resets_per_round(
        src, make_unit, make_dummy, make_battle, open_battle):
    """第 2 个大回合照常结算（吸收 3 点 / 敌阵 -3）。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle, soul_enemy=9))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6641", "normal")
    helpers.end_turn(run, 0)
    helpers.start_round(run, 2)
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == 3, run.soul(1)


def test_f5_t1_locked_enemy_skips_and_still_absorbs(
        src, make_unit, make_dummy, make_battle, open_battle):
    """被[灵力枷锁]的敌人不出手（只记录「跳过出手」），6641 的结算不受影响。"""
    run = open_battle(_f5_battle(src, make_unit, make_dummy, make_battle, soul_enemy=9))
    run.require()
    run.engine.add_status("1:900", Status("灵力枷锁", "E2E", charges=1), "E2E")
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal")
    assert run.events("跳过出手", unit="1:900"), run.events("跳过出手")
    assert run.damages(actor="1:900") == [], run.damages(actor="1:900")
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == 6, run.soul(1)


def _f6_battle(make_unit, make_dummy, make_battle, slots=(0, 1, 2), resistance=0):
    main = make_unit(F6_RACE, slot=8, uid="0:6847", vigour=100,
                     panel_extra={"抵抗之力": resistance})
    enemies = [make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 7,
                          panel_extra={"抵抗之力": resistance}) for slot in slots]
    return make_battle([main] + enemies)


def test_f6_t1_legend_declares_random_lock_once_per_round(src):
    """官方天命：出手后随机 1 位存活敌人获得[灵力枷锁]，可消耗 264 点[抵抗之力]抵消，每大回合 1 次。"""
    text = helpers.skill_text(src, F6_LEGEND)
    assert "令敌阵随机1位存活精灵获得[灵力枷锁]" in text
    assert "264点[抵抗之力]" in text
    assert "每个大回合仅触发1次" in text


def test_f6_t1_ultimate_hits_all_enemies_total_thousand(
        make_unit, make_dummy, make_battle, open_battle):
    """超杀「攻击敌阵所有精灵，合计造成 1000%」：3 个目标各吃 1000%/3，合计 1000%。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")
    hits = run.damages(actor="0:6847")
    assert len(hits) == 3, hits
    multipliers = [(hit.get("components") or {}).get("multiplier") for hit in hits]
    assert all(abs(value - 10.0 / 3) < 1e-9 for value in multipliers), multipliers
    assert abs(sum(multipliers) - 10.0) < 1e-9, multipliers
    values = [hit["value"] for hit in hits]
    assert len(set(values)) == 1, values
    assert sorted(hit["target"] for hit in hits) == ["1:900", "1:901", "1:902"], hits


def test_f6_t1_action_locks_one_alive_enemy(make_unit, make_dummy, make_battle, open_battle):
    """完整出手后，恰好 1 位存活敌人被挂[灵力枷锁]。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if uid.startswith("1:") and run.has_status(uid, "灵力枷锁")]
    assert len(locked) == 1, locked


def test_f6_t1_locked_enemy_skips_next_action(make_unit, make_dummy, make_battle, open_battle):
    """被锁的敌人下一次出手被跳过，并消耗掉这份[灵力枷锁]。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if run.has_status(uid, "灵力枷锁")]
    assert locked, "没有挂上[灵力枷锁]"
    uid = locked[0]
    helpers.act(run, uid, "normal")
    assert run.events("跳过出手", unit=uid), run.events("跳过出手")
    assert not run.has_status(uid, "灵力枷锁"), run.status_names(uid)


F6_SIBLING = 6575           # 同族[灵力枷锁]写法（开战锁敌阵首位，264 点[抵抗之力]可抵消）


def test_f6_t1_sibling_6575_locks_front_and_resist_cancels(
        make_unit, make_dummy, make_battle, open_battle):
    """6575 的「开战令敌阵首位获得[灵力枷锁]」：无抵抗之力被锁，264 点可完全抵消并扣光。"""
    main = make_unit(F6_SIBLING, slot=0, uid="0:6575", vigour=100)
    poor = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)
    run = open_battle(make_battle([main, poor]))
    run.require()
    assert run.has_status("1:900", "灵力枷锁"), run.status_names("1:900")
    rich = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7,
                      panel_extra={"抵抗之力": 264})
    run2 = open_battle(make_battle([main, rich]))
    run2.require()
    assert not run2.has_status("1:900", "灵力枷锁"), run2.status_names("1:900")
    assert run2.power("1:900", "抵抗之力") == 0, run2.power("1:900", "抵抗之力")
    spent = [event for event in run2.events("消耗") if event.get("what") == "抵抗之力"]
    assert spent and all(event.get("paid") for event in spent), spent


def test_f6_t1_round_two_triggers_again(make_unit, make_dummy, make_battle, open_battle):
    """第 2 个大回合再次触发（每大回合 1 次）。"""
    run = open_battle(_f6_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "normal")
    for uid in list(run.engine.units):
        if run.has_status(uid, "灵力枷锁"):
            run.engine.statuses.remove(uid, "灵力枷锁")
    helpers.start_round(run, 2)
    helpers.act(run, "0:6847", "normal")
    locked = [uid for uid in run.engine.units if uid.startswith("1:") and run.has_status(uid, "灵力枷锁")]
    assert len(locked) == 1, "第 2 大回合没有再次触发"


# ---------------------------------------------------------------- F7 6621 熊猫

F7_RACE = 6621
F7_LEGEND = 926621


def _f7_battle(make_unit, make_dummy, make_battle, hp=10 ** 7):
    main = make_unit(F7_RACE, slot=0, uid="0:6621", vigour=100, hp=hp)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)
    return make_battle([main, enemy])


def test_f7_t1_legend_declares_six_turns_and_stale_plugin_retired(
        src, make_unit, make_dummy, make_battle, open_battle):
    """官方天命「前 6 个己阵完整回合结束后」；旧的 6621-熊猫死亡说明插件必须退役。"""
    text = helpers.skill_text(src, F7_LEGEND)
    assert "前6个己阵完整回合结束后" in text
    assert "[固伤提升·1250]" in text
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    assert "精灵:6621:熊猫死亡说明" not in run.plugin_ids("0:6621"), run.plugin_ids("0:6621")


def test_f7_t1_starts_with_sixty_percent_shield(make_unit, make_dummy, make_battle, open_battle):
    """开战获得自身 60% 基础生命值上限的灵盾值。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    assert run.shield("0:6621") == int(0.6 * helpers.DEFAULT_HP), run.shield("0:6621")


def test_f7_t1_own_first_turn_adds_shield_and_fixed_damage(
        make_unit, make_dummy, make_battle, open_battle):
    """自身第 1 个完整回合结束：+25% 基础生命灵盾；满血时额外获得[固伤提升·1250]。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    before = run.shield("0:6621")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6621", "normal")
    assert run.shield("0:6621") == before, (before, run.shield("0:6621"))
    helpers.end_turn(run, 0)
    assert run.shield("0:6621") - before == int(0.25 * helpers.DEFAULT_HP),         (before, run.shield("0:6621"))
    assert run.has_status("0:6621", "固伤提升"), run.status_names("0:6621")
    params = run.status("0:6621", "固伤提升").params or {}
    assert params.get("value") == 1250, run.status("0:6621", "固伤提升").params


def test_f7_t1_fixed_damage_is_multiplier_times_1250(
        make_unit, make_dummy, make_battle, open_battle):
    """[固伤提升·1250] 的附加伤害 = 本次倍率 × 1250（与格挡无关）。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6621", "normal")
    helpers.end_turn(run, 0)                                   # 「己阵完整回合结束后」才结算
    helpers.act(run, "0:6621", "ultimate")
    hits = run.damages(actor="0:6621")
    assert hits, run.types()
    components = hits[-1].get("components") or {}
    assert components.get("multiplier") == 3.0, components
    assert components.get("fixed_up") == 3.0 * 125000, components
    assert not run.has_status("0:6621", "固伤提升"), "只持续 1 次完整出手"


def test_f7_t1_triggers_across_first_six_turns(make_unit, make_dummy, make_battle, open_battle):
    """第 1–6 个己阵完整回合结束都能触发护盾成长。"""
    run = open_battle(_f7_battle(make_unit, make_dummy, make_battle))
    run.require()
    growth = []
    for number in range(1, 7):
        helpers.start_round(run, number)
        before = run.shield("0:6621")
        helpers.act(run, "0:6621", "normal")
        helpers.end_turn(run, 0)
        growth.append(run.shield("0:6621") - before)
        if number < 6:
            helpers.end_round(run)
    assert growth == [int(0.25 * helpers.DEFAULT_HP)] * 6, growth


def _f8_party(src, make_unit, make_dummy, make_battle, with_contract=True):
    main = make_unit(F8_RACE, slot=0, uid="0:6561", vigour=100)
    units = [main]
    partner = None
    if with_contract:
        partner_race, kind = helpers.carry_partner(src, F8_RACE)
        if partner_race is None:
            partner_race, kind = F8_PARTNER_FALLBACK, "契约"
        partner = make_unit(partner_race, slot=1, uid="0:%d" % partner_race)
        inputs.attach_carry(src, main, partner, kind)
        units.append(partner)
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
    units.append(make_dummy(team=1, slot=1, uid="1:901", hp=5 * 10 ** 7))
    return units, partner


def test_f8_t1_legend_declares_contract_cycle(src):
    """官方天命：契约精灵开战获得[受伤降低·30%]；每 4 个己阵完整回合回血；累计 6 个存活回合给[回气储备]。"""
    text = helpers.skill_text(src, F8_LEGEND)
    assert "若携带契约精灵" in text
    assert "每4个己阵完整回合结束后" in text
    assert "受伤降低·30%" in text
    assert "回气储备" in text


def test_f8_t1_contract_gets_damage_reduction(src, make_unit, make_dummy, make_battle, open_battle):
    """开战：契约精灵获得[受伤降低·30%]。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    assert run.has_status(partner["uid"], "受伤降低"), run.status_names(partner["uid"])


def test_f8_t1_ultimate_heals_lower_ratio_and_links(
        src, make_unit, make_dummy, make_battle, open_battle):
    """超杀 600% + 治疗生命比例较低者 + 令契约精灵获得[连携]。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    partner_unit = run.unit(partner["uid"])
    partner_unit.hp = partner_unit.max_hp // 5
    before = partner_unit.hp
    helpers.act(run, "0:6561", "ultimate")
    assert partner_unit.hp == 8 * 10 ** 6, partner_unit.hp              # 60% 基础生命：2M → 8M
    assert (partner["uid"], "连携") in run.engine.pending_extra, run.engine.pending_extra
    assert not run.has_status(partner["uid"], "待发连携"), run.status_names(partner["uid"])


def test_f8_t1_ultimate_revives_dead_contract(
        src, make_unit, make_dummy, make_battle, open_battle):
    """超杀把阵亡的契约精灵复活（包含死亡精灵）。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    partner_unit = run.unit(partner["uid"])
    partner_unit.hp = 0
    partner_unit.alive = False
    helpers.act(run, "0:6561", "ultimate")
    assert partner_unit.alive, "契约精灵没有被复活"


def test_f8_t1_four_turn_heal_cycle(src, make_unit, make_dummy, make_battle, open_battle):
    """每 4 个己阵完整回合结束：自身或契约中生命比例较低的一位回血。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    main = run.unit("0:6561")
    main.hp = main.max_hp // 2
    healed = 0
    for number in range(1, 5):
        helpers.start_round(run, number)
        before = main.hp
        helpers.act(run, "0:6561", "normal")
        helpers.end_turn(run, 0)
        if main.hp > before:
            healed += 1
        if number < 4:
            helpers.end_round(run)
    assert healed == 1, "4 个完整回合应只回血 1 次"
    assert main.hp > main.max_hp // 2, main.hp


def test_f8_t1_six_alive_turns_grants_vigour_reserve(
        src, make_unit, make_dummy, make_battle, open_battle):
    """「累计存活 6 个己阵完整回合结束后」：契约精灵获得[回气储备]。"""
    units, partner = _f8_party(src, make_unit, make_dummy, make_battle)
    run = open_battle(make_battle(units))
    run.require()
    for number in range(1, 7):
        helpers.start_round(run, number)
        assert not run.has_status(partner["uid"], "回气储备"), number
        helpers.end_turn(run, 0)
        if number < 6:
            helpers.end_round(run)
    assert run.counter("0:6561", "存活完整回合") == 6, run.counter("0:6561", "存活完整回合")
    assert run.has_status(partner["uid"], "回气储备"), run.status_names(partner["uid"])


# ---------------------------------------------------------------- F9 7690 果宝战神

F9_RACE = 7690
F9_LEGEND = 927690
F9_ULT = 207690


def _f9_party(make_unit, make_dummy, make_battle, crit=0.5, allies=(1, 2), other_column=3,
              enemies=(0, 1)):
    """「1 纵列」= 纵深 slot // 3：7690 在 0 号格时同纵列是 0/1/2 号格。"""
    main = make_unit(F9_RACE, slot=0, uid="0:7690", vigour=100, crit=crit)
    units = [main]
    for slot in allies:
        units.append(make_unit(7150, slot=slot, uid="0:%d" % (7160 + slot), hp=10 ** 7))
    if other_column is not None:
        units.append(make_unit(7150, slot=other_column, uid="0:%d" % (7160 + other_column),
                               hp=10 ** 7))
    for slot in enemies:
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 7))
    return make_battle(units)


def test_f9_t1_start_block_power_from_crit(make_unit, make_dummy, make_battle, open_battle):
    """开战：获得[坚固防御·200]与 暴击率×800 的[格挡之力]。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle, crit=0.5))
    run.require()
    assert run.has_status("0:7690", "坚固防御"), run.status_names("0:7690")
    assert run.counter("0:7690", "格挡之力") == 400, run.counter("0:7690", "格挡之力")


def test_f9_t1_ultimate_splits_six_hundred_over_column(
        make_unit, make_dummy, make_battle, open_battle):
    """超杀 600% 合计分摊到同纵列的目标；同纵列 2 个目标各 300%。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    hits = run.damages(actor="0:7690")
    assert len(hits) == 2, hits
    multipliers = [(hit.get("components") or {}).get("multiplier") for hit in hits]
    assert multipliers == [3.0, 3.0], multipliers
    assert abs(sum(multipliers) - 6.0) < 1e-9, multipliers
    values = [hit["value"] for hit in hits]
    assert values[0] == values[1], values


def test_f9_t1_ultimate_heals_same_column_lowest(
        make_unit, make_dummy, make_battle, open_battle):
    """出手后治疗同纵列生命值最低的 2 位友方（各 50% 基础生命）。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    hurt = run.unit("0:7161")
    hurt.hp = hurt.max_hp // 5
    before = hurt.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    assert hurt.hp > before, (before, hurt.hp)


def test_f9_t1_other_columns_are_ignored(make_unit, make_dummy, make_battle, open_battle):
    """治疗只作用于同纵列，别的纵列友方不回血。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    other = run.unit("0:7163")
    same = run.unit("0:7161")
    for unit in (other, same):
        unit.hp = unit.max_hp // 5
    before_other = other.hp
    before_same = same.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    assert same.hp > before_same, (before_same, same.hp)          # 同纵列被治疗
    assert other.hp == before_other, (before_other, other.hp)     # 别的纵列不动


def test_f9_t1_solid_defense_absorbs_two_million(
        make_unit, make_dummy, make_battle, open_battle):
    """[坚固防御·200]：7690 受到的每段伤害都带 -2,000,000 固伤降低。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    dummy = run.unit("1:900")
    dummy.panel["超物攻"] = 10 ** 7
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal", target="0:7690")
    hits = run.damages(actor="1:900", target="0:7690")
    assert hits, run.damages(actor="1:900")
    components = hits[0].get("components") or {}
    assert components.get("solid_down") == 2 * 10 ** 6, hits[0]["components"]
    assert hits[0]["value"] < 10 ** 7, hits[0]["value"]


def test_f9_t1_dead_same_column_ally_is_not_revived(
        make_unit, make_dummy, make_battle, open_battle):
    """207690 没有「包含死亡精灵」：阵亡的同纵列友方不参与治疗选取（治疗给存活的最低 2 位）。"""
    run = open_battle(_f9_party(make_unit, make_dummy, make_battle))
    run.require()
    dead = run.unit("0:7162")
    survivor = run.unit("0:7161")
    dead.hp = 0
    dead.alive = False
    survivor.hp = survivor.max_hp // 5
    before = survivor.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7690", "ultimate")
    assert not dead.alive, "阵亡友方不该被复活"
    assert survivor.hp > before, (before, survivor.hp)


def test_f10_t1_offline_swf_resolves_two_new_spirits(src, lingchu_catalog, lingchu_races):
    """20261120 SWF：离线资源与灵初表都能解析 7698 魔霸天王与 7700 修诺。"""
    for race in F10_NEW_RACES:
        assert helpers.race_pet(src, race), "官方图鉴缺少 %s" % race
        assert race in lingchu_races, "灵初表缺少 %s" % race
    spirits = lingchu_catalog.get("spirits") or []
    assert len(spirits) >= 190, len(spirits)


def test_f10_t1_atlas_legend_carries_all_four_parts(src):
    """6761 阿特拉斯：自身 200% 灵盾、同排友方 100% 灵盾 + 防暴率 200%，[伤害提升·40%] 消耗 220 点强化之力。"""
    text = helpers.skill_text(src, F10_LEGEND[6761])
    for piece in ("自身200%基础生命值上限的灵盾值", "100%基础生命值上限的灵盾值",
                  "防暴率提升200%", "[伤害提升·40%]", "220点[强化之力]"):
        assert piece in text, piece


def test_f10_t1_xiang_song_locks_same_row_with_two_stacks(
        make_unit, make_dummy, make_battle, open_battle):
    """7210 香颂：开战令敌阵同横排（slot % 3 相同 = 0/3/6）所有精灵获得 2 次[幻奏迷心]。"""
    main = make_unit(7210, slot=0, uid="0:7210", vigour=100)
    enemies = [make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 7)
               for slot in (0, 3, 6)]
    run = open_battle(make_battle([main] + enemies))
    run.require()
    for slot in (0, 3, 6):
        uid = "1:%d" % (900 + slot)
        total = sum(status.stacks for status in run.engine.statuses.all(uid)
                    if status.name.startswith("幻奏迷心"))
        assert total == 2, (uid, [(s.name, s.stacks) for s in run.engine.statuses.all(uid)])


def test_f10_t1_shen_long_gets_block_and_three_hong(
        make_unit, make_dummy, make_battle, open_battle):
    """7261 神龙：前 3 个大回合开始获得 800 点[格挡之力]与 3 次[天虹幻渊]。"""
    main = make_unit(7261, slot=0, uid="0:7261", vigour=100)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)
    run = open_battle(make_battle([main, enemy]))
    run.require()
    helpers.start_round(run, 1)
    assert run.counter("0:7261", "格挡之力") == 800, run.counter("0:7261", "格挡之力")
    assert run.has_status("0:7261", "天虹幻渊"), run.status_names("0:7261")


def test_f10_t1_20261120_updates_present_in_official_text(src):
    """7495 / 7257 / 7514 的 20261120 更新都在官方原文里。"""
    assert "[钥启神光]" in helpers.skill_text(src, F10_LEGEND[7495])
    assert "[断业标记]" in helpers.skill_text(src, F10_LEGEND[7257])
    assert "[净穹灵力]" in helpers.skill_text(src, F10_LEGEND[7514])


# ---------------------------------------------------------------- F18 6568 / 6986 处理器

F18_PAIRS = ((6567, 6568), (6984, 6986))


def _f18_longyan(make_unit, hp=10 ** 7, power=None):
    unit = make_unit(6568, slot=0, uid="0:6568", vigour=100, hp=hp)
    if power is not None:
        unit["power_max"] = power
    return unit


def test_f18_t1_skin_aliases_map_to_base_handler(make_unit):
    """皮肤 6567 → 处理器 6568，皮肤 6984 → 处理器 6986（装配期按同本体原文一致别归）。"""
    for skin, handler in F18_PAIRS:
        unit = make_unit(skin, slot=0, uid="0:%d" % skin)
        assert unit["handlers"] == ["handler:%d" % handler], (skin, unit["handlers"])


def test_f18_t1_strength_trial_heals_and_grants(
        make_unit, make_dummy, make_battle, open_battle):
    """[力量试炼]：2 个敌阵完整回合内累计 1000% 伤害 → 回满血 + [力量之王] + [连携]。"""
    main = _f18_longyan(make_unit)
    battle = make_battle([main, make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)])
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:6568", "力量试炼"), run.status_names("0:6568")
    unit = run.unit("0:6568")
    unit.hp = unit.max_hp // 3
    helpers.hit(run, "1:900", "0:6568", value=10 ** 6, multiplier=10.0)
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    helpers.end_turn(run, 1)
    assert unit.hp == unit.max_hp, unit.hp                      # 回满 100%
    assert run.has_status("0:6568", "力量之王"), run.status_names("0:6568")
    assert run.has_status("0:6568", "待发连携"), run.status_names("0:6568")


def test_f18_t1_power_max_target_selection(
        make_unit, make_dummy, make_battle, open_battle):
    """6568 普攻「优先攻击敌阵极限战斗力最高的 1 位」。"""
    main = _f18_longyan(make_unit, power=1000)
    weak = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7)
    weak["power_max"] = 1000
    strong = make_dummy(team=1, slot=1, uid="1:901", hp=5 * 10 ** 7)
    strong["power_max"] = 90000
    run = open_battle(make_battle([main, weak, strong]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6568", "normal")
    targets = {hit["target"] for hit in run.damages(actor="0:6568")}
    assert targets == {"1:901"}, targets


def test_f18_t1_dragon_power_goes_to_top_two(
        make_unit, make_dummy, make_battle, open_battle):
    """6986 的[龙尊觉醒]：只有极限战斗力最高的 2 位龙尊拿到[龙尊权能]。"""
    units = []
    for index, power in enumerate((3000, 2000, 1000)):
        unit = make_unit(6984, slot=index, uid="0:698%d" % index, hp=10 ** 7, power=power)
        units.append(unit)
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 7))
    run = open_battle(make_battle(units))
    run.require()
    holders = [uid for uid in ("0:6980", "0:6981", "0:6982") if run.has_status(uid, "龙尊权能")]
    assert holders == ["0:6980", "0:6981"], holders


def test_f18_t1_coverage_has_no_unaudited_handler_clauses(
        src, plugins, entry_ids, handler_races, lingchu_catalog):
    """coverage --lingchu：处理器精灵没有「未审计」子句。"""
    from aoqi_sim.lingchu_status import lingchu_status
    from battle_sim_main import _groups_of_dictionary

    group_of = _groups_of_dictionary(src["dictionary"])
    report = lingchu_status(lingchu_catalog, entry_ids, handler_races, group_of,
                            almighty=src.get("almighty"), sources=src)
    rows = report.get("handler_unaudited") or []
    assert rows == [], rows


# ---------------------------------------------------------------- F19 7 个元素 / 赋能技

F19_ELEMENT, F19_ELEMENT_2 = 507688, 507692
F19_WHITE, F19_QIAN, F19_LUCIFER = 507395, 507516, 507549
F19_ENABLE, F19_YUANHUANG = 507096, 506861


def _f19_caster_race(skill_id):
    """元素 / 赋能 / 幻元技的授予者 = 技能号 - 500000（与 inputs._apply_formation_code 同口径）。"""
    return int(skill_id) - 500000


def _f19_battle(src, make_unit, make_dummy, make_battle, skill_id, target_uid=None, index=None,
                caster_race=None, allies=None, enemies=1, enemy_vigour=100):
    """按元素技契约装配：授予者放 0 号格， allies = ((race, slot, uid, element), ...)。

    构造问题全部走 strict 口径（build_lingchu_unit / attach_element_skill 默认 strict=True），
    并再次断言 errors == []：未建模的元素技只会以 AssertionError 失败，不会静默放过。
    """
    if caster_race is None:
        caster_race = _f19_caster_race(skill_id)
    errors = []
    units = [make_unit(caster_race, slot=0, uid="0:%d" % caster_race, vigour=100,
                       hp=10 ** 7, errors=errors)]
    for race, slot, uid, element in allies or ():
        units.append(make_unit(race, slot=slot, uid=uid, element=element, vigour=100,
                               hp=10 ** 7, errors=errors))
    for number in range(enemies):
        units.append(make_dummy(team=1, slot=number, uid="1:%d" % (900 + number),
                                hp=5 * 10 ** 7, vigour=enemy_vigour))
    battle = make_battle(units)
    helpers.attach_element_skill(src, battle, skill_id, target_uid=target_uid, index=index,
                                 errors=errors)
    assert errors == [], errors
    return battle


def test_f19_t1_kala_element_skill_converts_to_28(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507688 卡拉元素技：把 1 位精灵属性变成神幻（28），同横排 3 位 28 时令敌阵首位 -100 气势。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_ELEMENT,
                         target_uid="0:7500",
                         allies=((7150, 3, "0:7500", "25"), (7692, 6, "0:7692", None)))
    run = open_battle(battle)
    run.require()
    assert run.unit("0:7500").element == "28", run.unit("0:7500").element
    assert run.has_status("0:7500", "元素活化"), run.status_names("0:7500")
    # 敌阵首位开战气势 = 面板 100 + 50 = 150；元素技再降 100 → 50
    assert run.vigour("1:900") == 50, run.vigour("1:900")


def test_f19_t1_nuoya_element_skill_converts_to_28(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507692 诺雅元素技：把 1 位精灵属性变成神幻（28），并让 28 友方获得[幻月绽星]（阵亡后 50% 复生）。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_ELEMENT_2,
                         target_uid="0:7500",
                         allies=((7150, 1, "0:7500", "25"), (7688, 3, "0:7688", None)))
    run = open_battle(battle)
    run.require()
    assert run.unit("0:7500").element == "28", run.unit("0:7500").element
    assert run.has_status("0:7500", "元素活化"), run.status_names("0:7500")
    assert run.has_status("0:7500", "幻月绽星"), run.status_names("0:7500")
    helpers.kill(run, "0:7688", "1:900")                       # 7688 自带 1 次[死亡复生]
    if run.alive("0:7688"):
        helpers.kill(run, "0:7688", "1:900")
    assert not run.alive("0:7688"), run.status_names("0:7688")
    helpers.start_round(run, 1)
    helpers.act(run, "0:7500", "normal")
    assert run.alive("0:7688"), "[幻月绽星] 没有把阵亡的 28 友方拉起来"
    assert run.hp("0:7688") == int(0.5 * helpers.DEFAULT_HP), run.hp("0:7688")


def test_f19_t1_baiqi_grants_activation_and_shield(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507395 白起元素技：神光（25）精灵获得[元素活化]与 25% 基础生命灵盾（250 万）。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_WHITE,
                         target_uid="0:7500",
                         allies=((7150, 1, "0:7500", "25"),))
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:7500", "元素活化"), run.status_names("0:7500")
    assert run.shield("0:7500") == int(0.25 * helpers.DEFAULT_HP), run.shield("0:7500")


def test_f19_t1_qian_grants_immune_and_activation(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507516 乾坤元素技：神灵（26）精灵获得[元素活化]与 1 次[免疫]（只挡 1 次受击）。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_QIAN,
                         target_uid="0:7500",
                         allies=((7150, 1, "0:7500", "26"),))
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:7500", "元素活化"), run.status_names("0:7500")
    assert run.has_status("0:7500", "免疫"), run.status_names("0:7500")
    helpers.hit(run, "1:900", "0:7500", value=1000)
    assert run.hp("0:7500") == run.max_hp("0:7500"), run.hp("0:7500")


def test_f19_t1_lucifer_row_fire_bonus(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507549 路西法元素技：神火（23）精灵获得[元素活化]；同横排 2 位神火 → 敌阵首位[受伤提升·80%]。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_LUCIFER,
                         target_uid="0:7148",
                         allies=((7148, 3, "0:7148", "23"),))
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:7148", "元素活化"), run.status_names("0:7148")
    assert run.has_status("1:900", "受伤提升"), run.status_names("1:900")
    params = run.status("1:900", "受伤提升").params or {}
    assert params.get("value") == 0.8, run.status("1:900", "受伤提升").params


def test_f19_t1_yuanhuang_enable_shields_four_targets(
        src, make_unit, make_dummy, make_battle, open_battle):
    """506861 元皇赋能技：选中 4 个目标时两种灵盾各结算一次（各 200 万）并给授予者[集中·全体]。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_YUANHUANG,
                         target_uid="0:6847",
                         allies=((6847, 1, "0:6847", None),), enemies=4)
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:6847", "元皇之力"), run.status_names("0:6847")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")
    assert len(run.damages(actor="0:6847")) == 4, run.damages(actor="0:6847")
    assert run.shield("0:6847") == 2 * 10 ** 6, run.shield("0:6847")
    assert run.shield("0:6861") == 2 * 10 ** 6, run.shield("0:6861")
    assert run.has_status("0:6861", "集中·全体"), run.status_names("0:6861")


def test_f19_t1_nafei_enable_void_and_soul_drain(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507096 奈非赋能技：目标获得[意驭虚形]；满足虚形之力后全额出手 → 敌阵 -6 魂并给 1 位友方[回气储备]+[连携]。"""
    battle = _f19_battle(src, make_unit, make_dummy, make_battle, F19_ENABLE,
                         target_uid="0:6847",
                         allies=((6847, 1, "0:6847", None), (7150, 2, "0:7150", None)))
    helpers.set_soul(battle, 1, 8, cap=14)
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:6847", "意驭虚形"), run.status_names("0:6847")
    run.engine.add_status("1:900", Status("免伤", "E2E"), "E2E")   # 不掉血 → 累计[虚形之力]
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")
    assert run.soul(1) == 2, run.soul(1)
    assert run.has_status("0:7150", "回气储备"), run.status_names("0:7150")
    assert ("0:7150", "连携") in run.engine.pending_extra, run.engine.pending_extra


# ---------------------------------------------------------------- F20 / F21 英雄技

F20_HEROES = (306853, 307502, 307683, 306916, 306553, 306558, 306718, 306909, 307006,
              307056, 307090, 307131, 307148, 307217, 307602)
F21_HEROES = (306840, 306996, 307225, 307342, 307616, 307686, 307690)


def _hero_party(src, make_unit, make_dummy, make_battle, skill_id, granter_race,
                allies=None, enemy_slots=(0,), enemy_hp=5 * 10 ** 8, extra_units=(),
                check_errors=True, granter_crit=0.0, enemy_element=None,
                enemy_panel_extra=None):
    """全真灵初阵容 + 英雄技授予者（0 号格）：allies = ((race, slot, uid, element), ...)。

    英雄技的「技能效果」是否建模由 set_hero 收集进 errors（含 unmodeled 条目）：
    check_errors=True 时断言 errors == []，未建模的英雄技只会以 AssertionError 失败。
    granter_crit 只给授予者改暴击率（木桩默认 100% 防暴率，要暴击必须同时降对方防暴率）；
    enemy_element / enemy_panel_extra 只作用于敌方木桩（属性克制与受击方面板的用例需要）。
    """
    errors = []
    units = [make_unit(granter_race, slot=0, uid="0:%d" % granter_race, hp=10 ** 7,
                       crit=granter_crit, errors=errors)]
    for race, slot, uid, element in allies or ():
        units.append(make_unit(race, slot=slot, uid=uid, element=element, hp=10 ** 7,
                               errors=errors))
    units.extend(extra_units)
    for slot in enemy_slots:
        extra = {"team": 1, "slot": slot, "uid": "1:%d" % (900 + slot), "hp": enemy_hp}
        if enemy_element is not None:
            extra["element"] = enemy_element
        if enemy_panel_extra:
            extra["panel_extra"] = dict(enemy_panel_extra)
        units.append(make_dummy(**extra))
    battle = make_battle(units)
    helpers.set_hero(battle, 0, skill_id, src, errors=errors, strict=False)
    if check_errors:
        assert errors == [], errors
    return battle, errors


def test_f20_t1_attribute_effect_baseline(src):
    """15 个英雄技的「属性效果」都能解析成 50000 点属性、50000 生命、25% 增伤、20% 减伤。"""
    bad = []
    for skill_id in F20_HEROES:
        entry = inputs.hero_entry(src, skill_id)
        if not entry or entry.get("stats") != 50000 or entry.get("hp") != 50000:
            bad.append((skill_id, entry))
            continue
        if abs((entry.get("damage_up") or 0) - 0.25) > 1e-9:
            bad.append((skill_id, entry))
        if abs((entry.get("damage_taken_down") or 0) - 0.2) > 1e-9:
            bad.append((skill_id, entry))
    assert bad == [], bad


def test_f20_t1_element_condition_grants_blessing(
        src, make_unit, make_dummy, make_battle, open_battle):
    """306853（神光/神无极 ≥4 → 己阵 3 次[圣魔护佑]）与 306558（神平衡 ≥4 → 3 次[紧急驰援]）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 306853, 6853,
        allies=((7514, 1, "0:7514", None), (7666, 2, "0:7666", None),
                (7700, 3, "0:7700", None), (6847, 4, "0:6847", None)),
        enemy_slots=(0, 1, 2, 3))
    run = open_battle(battle)
    run.require()
    assert run.stacks("0:6847", "圣魔护佑") == 3, run.status_names("0:6847")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6847", "ultimate")
    assert run.shield("0:6847") == 3 * 10 ** 6, run.shield("0:6847")

    battle2, _errors2 = _hero_party(
        src, make_unit, make_dummy, make_battle, 306558, 6558,
        allies=((7690, 1, "0:7690", None), (7683, 2, "0:7683", None),
                (7155, 3, "0:7155", None)))
    run2 = open_battle(battle2)
    run2.require()
    assert run2.stacks("0:6558", "紧急驰援") == 3, run2.status_names("0:6558")
    ally = run2.unit("0:7690")
    ally.hp = int(0.3 * ally.max_hp)
    before = run2.shield("0:7690")
    helpers.hit(run2, "1:900", "0:7690", value=1000)
    # 官方词条[紧急驰援]在「受到攻击前」发放 ⇒ 随后这 1000 点伤害先扣盾，净增量要减掉它
    assert run2.shield("0:7690") - before == int(0.4 * helpers.DEFAULT_HP) - 1000, \
        (before, run2.shield("0:7690"))


def test_f20_t1_destruction_batch(
        src, make_unit, make_dummy, make_battle, open_battle):
    """306553 / 306718 / 307131 / 307602 的毁灭伤害（200% / 50% / 100% / 250%）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 306553, 6553,
        allies=((7690, 1, "0:7690", None), (7683, 2, "0:7683", None),
                (7155, 3, "0:7155", None), (7532, 4, "0:7532", None)),
        enemy_slots=(0, 1, 2, 3, 4))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6553", "normal")
    helpers.end_turn(run, 0)
    destroyed = [event for event in run.damages()
                 if event.get("damage_type") == "毁灭"]
    assert destroyed, run.types()

    battle2, _errors2 = _hero_party(
        src, make_unit, make_dummy, make_battle, 306718, 6718,
        allies=((7602, 1, "0:7602", None), (7698, 2, "0:7698", None),
                (7684, 3, "0:7684", None)),
        enemy_slots=(0, 1), granter_crit=1.0, enemy_panel_extra={"防暴率": 0.0})
    run2 = open_battle(battle2)
    run2.require()
    assert run2.has_status("0:6718", "终暗之力"), run2.status_names("0:6718")
    helpers.start_round(run2, 1)
    helpers.act(run2, "0:6718", "normal")                     # crit=1.0：必暴击
    destroyed2 = [event for event in run2.damages()
                  if event.get("damage_type") == "毁灭"]
    # 官方词条[终暗之力]：暴击后按自身 50% 双攻最大值 ⇒ 面板 100 万 + 英雄技属性 5 万 = 105 万 ⇒ 525,000
    assert destroyed2 and destroyed2[0]["value"] == 525000, destroyed2

    battle3, _errors3 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307131, 7131,
        allies=((7602, 1, "0:7602", None), (7148, 2, "0:7148", None),
                (7700, 3, "0:7700", None)),
        enemy_slots=(0, 1))
    run3 = open_battle(battle3)
    run3.require()
    run3.engine.add_status("1:900", Status("灵力枷锁", "E2E", charges=10), "E2E")
    before = run3.hp("1:900")
    helpers.start_round(run3, 1)
    helpers.end_turn(run3, 0)
    assert run3.hp("1:900") < before, (before, run3.hp("1:900"))

    battle4, _errors4 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307602, 7602,
        allies=((7148, 1, "0:7148", None), (7131, 2, "0:7131", None),
                (7569, 3, "0:7569", None)),
        enemy_slots=(0, 1))
    run4 = open_battle(battle4)
    run4.require()
    helpers.start_round(run4, 1)
    for uid in ("0:7602", "0:7148", "0:7131", "0:7569"):
        helpers.act(run4, uid, "ultimate")
    before4 = {uid: run4.hp(uid) for uid in run4.engine.units if uid.startswith("1:")}
    helpers.end_turn(run4, 0)
    assert any(run4.hp(uid) < before4[uid] for uid in before4), before4


def test_f20_t1_dodge_pool(
        src, make_unit, make_dummy, make_battle, open_battle):
    """306916 / 306909 的[闪避灵力]池与[狂沙敕令]/[血月君临]。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 306916, 6916,
        allies=((7505, 1, "0:7505", None), (7523, 2, "0:7523", None),
                (7700, 3, "0:7700", None)),
        enemy_slots=(0, 1, 2))
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:6916", "狂沙敕令"), run.status_names("0:6916")
    before = run.counter("0:6916", "闪避灵力")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6916", "normal")
    assert run.counter("0:6916", "闪避灵力") - before == 400, run.counter("0:6916", "闪避灵力")

    battle2, _errors2 = _hero_party(
        src, make_unit, make_dummy, make_battle, 306909, 6909,
        allies=((7505, 1, "0:7505", None), (7523, 2, "0:7523", None),
                (7573, 3, "0:7573", None), (7700, 4, "0:7700", None)))
    run2 = open_battle(battle2)
    run2.require()
    helpers.start_round(run2, 1)
    assert run2.stacks("0:6909", "血月君临") == 2, run2.status_names("0:6909")


def test_f20_t1_female_and_speed_lianxie(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307056（女性 ≥5 → 各横排最前女性[浮光回响] + [连携]）与 307217（神速 ≥4 → 战力前 2[圣庭之种]）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307056, 7056,
        allies=((7692, 3, "0:7692", None), (7688, 1, "0:7688", None),
                (7684, 4, "0:7684", None), (7618, 2, "0:7618", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    for uid in ("0:7056", "0:7688", "0:7618"):
        assert run.has_status(uid, "浮光回响"), (uid, run.status_names(uid))
    helpers.act(run, "0:7688", "ultimate")
    assert ("0:7056", "连携") in run.engine.pending_extra, run.engine.pending_extra

    battle2, _errors2 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307217, 7217,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7686, 3, "0:7686", None)))
    run2 = open_battle(battle2)
    run2.require()
    holders = [uid for uid in ("0:7217", "0:7692", "0:7688", "0:7686")
               if run2.has_status(uid, "圣庭之种")]
    assert len(holders) == 2, holders
    assert run2.has_status(holders[0], "免伤"), run2.status_names(holders[0])


def test_f20_t1_psychic_heal_lock_causal(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307502 / 307006 / 307090 / 307148 的四个「技能效果」。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307502, 7502,
        allies=((7514, 1, "0:7514", None), (7666, 2, "0:7666", None),
                (7700, 3, "0:7700", None), (7471, 4, "0:7471", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    assert run.has_status("0:7502", "执御次元"), run.status_names("0:7502")
    # 官方词条[执御次元]：己阵通灵师累计通灵 3 次后才给[集中·全体] + 2 次[免伤]，并消耗该状态
    for _ in range(3):
        run.engine.trigger_psychic(0, "0:7502", "E2E")
    assert run.has_status("0:7502", "集中·全体"), run.status_names("0:7502")
    assert run.stacks("0:7502", "免伤") == 2, run.status_names("0:7502")
    assert not run.has_status("0:7502", "执御次元"), run.status_names("0:7502")

    battle2, _errors2 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307006, 7006,
        allies=((7529, 1, "0:7529", None), (7390, 2, "0:7390", None),
                (6974, 3, "0:6974", None), (7700, 4, "0:7700", None)))
    run2 = open_battle(battle2)
    run2.require()
    damaged = run2.unit("0:7529")
    damaged.hp = damaged.max_hp // 2
    run2.engine.heal("0:7529", 1000, "E2E")
    assert run2.counter("0:6974", "格挡之力") == 400, run2.counter("0:6974", "格挡之力")

    battle3, _errors3 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307090, 7090,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7684, 3, "0:7684", None)))
    run3 = open_battle(battle3)
    run3.require()
    assert run3.has_status("0:7090", "因果魔心"), run3.status_names("0:7090")
    before_soul = run3.soul(0)
    helpers.end_turn(run3, 0)
    assert run3.soul(0) == before_soul + 2, (before_soul, run3.soul(0))

    battle4, _errors4 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307148, 7148,
        allies=((7602, 1, "0:7602", None), (7131, 2, "0:7131", None),
                (7569, 3, "0:7569", None), (7700, 4, "0:7700", None)),
        enemy_slots=(0, 1, 2))
    run4 = open_battle(battle4)
    run4.require()
    # 官方 307148「敌阵精灵累计获得 3 次无法行动效果后…恢复自身 100% 基础生命值上限」：
    # 第 3 次获得当次就结算治疗 ⇒ 必须先把生命压低，否则满血回 0、之后再压血也不会补结算
    before_hp = None
    for index in range(3):
        if index == 2:
            run4.unit("0:7148").hp = run4.unit("0:7148").max_hp // 4
            before_hp = run4.hp("0:7148")
        run4.engine.add_status("1:%d" % (900 + index), Status("灵力枷锁", "E2E", charges=10),
                               "E2E")
    helpers.end_turn(run4, 0)
    assert run4.has_status("0:7148", "集中·横向"), run4.status_names("0:7148")
    assert run4.has_status("0:7148", "受伤降低"), run4.status_names("0:7148")
    assert run4.hp("0:7148") == min(run4.max_hp("0:7148"), before_hp + helpers.DEFAULT_HP), \
        (before_hp, run4.hp("0:7148"), run4.max_hp("0:7148"))


def test_f21_t1_time_abyss_forces_orbs(
        src, make_unit, make_dummy, make_battle, open_battle):
    """306840：神攻 ≥3 且基础职业 ≥3 种 → 每大回合开始给神攻精灵[时渊之力]（扣 150 格挡 / 降 1 魂）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 306840, 6840,
        allies=((7700, 1, "0:7700", None), (7602, 2, "0:7602", None),
                (7690, 3, "0:7690", None), (7698, 4, "0:7698", None)))
    helpers.set_soul(battle, 1, 8, cap=14)
    run = open_battle(battle)
    run.require()
    # 接口事实：[格挡之力] 是单位计数器（aoqi_sim/model.py 的 PANEL_KEYS 不含它），不能写进 panel
    run.engine.add_counter("1:900", "格挡之力", 200, "E2E")
    helpers.start_round(run, 1)
    assert run.has_status("0:6840", "时渊之力"), run.status_names("0:6840")
    assert not run.has_status("0:7690", "时渊之力"), run.status_names("0:7690")
    before = run.power("1:900", "格挡之力")
    helpers.act(run, "0:6840", "normal")
    assert before - run.power("1:900", "格挡之力") == 150, \
        (before, run.power("1:900", "格挡之力"))
    assert run.soul(1) == 7, run.soul(1)


def test_f21_t1_immune_accumulator(
        src, make_unit, make_dummy, make_battle, open_battle):
    """306996：累计 600% 攻击伤害触发免疫 → 灵初以世获得[免疫]，战力最高的神攻精灵[战意激增·200%]。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 306996, 6996,
        allies=((7529, 1, "0:7529", None), (7516, 2, "0:7516", None),
                (7700, 3, "0:7700", None)))
    for unit in battle["units"]:
        if unit.get("uid") == "0:7529":
            unit["power_max"] = 9000
        elif unit.get("uid") == "0:7700":
            unit["power_max"] = 1000
    run = open_battle(battle)
    run.require()
    helpers.hit(run, "1:900", "0:6996", value=1000)           # 先消耗开战自带的[免疫]
    assert not run.has_status("0:6996", "免疫"), run.status_names("0:6996")
    run.engine.add_status("0:7516", Status("免疫", "E2E", charges=1), "E2E")
    helpers.start_round(run, 1)
    helpers.hit(run, "1:900", "0:7516", value=2 * 10 ** 6, multiplier=6.0)
    assert run.has_status("0:6996", "免疫"), run.status_names("0:6996")
    assert run.has_status("0:7529", "战意激增"), run.status_names("0:7529")
    params = run.status("0:7529", "战意激增").params or {}
    assert params.get("value") == 2.0, run.status("0:7529", "战意激增").params


def test_f21_t1_star_dodge_double_branch(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307225：前 3 大回合，神速精灵获得[群星闪避]（大回合开始 / 累计 3 次[连携] 两条分支）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307225, 7225,
        allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                (7686, 3, "0:7686", None), (7217, 4, "0:7217", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    for uid in ("0:7225", "0:7692", "0:7688"):
        assert run.has_status(uid, "群星闪避"), (uid, run.status_names(uid))
    for uid in ("0:7692", "0:7688", "0:7686"):
        run.engine.grant_extra_action(uid, "连携", "E2E")
    assert run.has_status("0:7225", "群星闪避"), run.status_names("0:7225")


def test_f21_t1_same_marks_seventy_two_shield(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307342：神无极 ≥3 且属性 ≥3 种 → 神无极[同寂印记]、其他[诸道同寂]；克制伤害给 72% 灵盾。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307342, 7342,
        allies=((7700, 1, "0:7700", None), (7580, 2, "0:7580", None),
                (7532, 3, "0:7532", None), (7602, 4, "0:7602", None)),
        enemy_element="21")
    run = open_battle(battle)
    run.require()
    assert run.has_status("0:7700", "同寂印记"), run.status_names("0:7700")
    assert run.has_status("0:7602", "诸道同寂"), run.status_names("0:7602")
    # 官方词条[诸道同寂]是「令己阵所有拥有[同寂印记]的存活精灵**合计获得**72% 基础生命值上限的灵盾值」
    # ⇒ 在接收者之间分摊，断言看合计（提木桩默认属性 27 不是克制对象，必须显式给 element=21）
    holders = [unit.uid for unit in helpers.team_units(run, 0)
               if run.has_status(unit.uid, "同寂印记")]
    before = sum(run.shield(uid) for uid in holders)
    helpers.start_round(run, 1)
    helpers.hit(run, "0:7602", "1:900", value=1000, multiplier=4.0)   # 神火打神草（木桩 element=21）：克制
    assert sum(run.shield(uid) for uid in holders) - before == int(0.72 * helpers.DEFAULT_HP), \
        [(uid, run.shield(uid)) for uid in holders]


def test_f21_t1_incoming_two_thousand_percent(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307616：己阵累计受到 2000% 倍率伤害 → 全阵[伤害提升·60%]（每大回合 1 次）。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307616, 7616,
        allies=((7267, 1, "0:7267", None), (7602, 2, "0:7602", None),
                (7700, 3, "0:7700", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    helpers.hit(run, "1:900", "0:7616", value=2 * 10 ** 6, multiplier=20.0)
    for uid in ("0:7616", "0:7267", "0:7602", "0:7700"):
        assert run.has_status(uid, "伤害提升"), (uid, run.status_names(uid))
    params = run.status("0:7616", "伤害提升").params or {}
    assert params.get("value") == 0.6, run.status("0:7616", "伤害提升").params


def test_f21_t1_mirror_slot_lock_or_drain(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307686：累计恢复 3 次生命 → 气势最高的梵天令敌阵同站位[灵力枷锁]；无站位则降 4 点魂。"""
    allies = ((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
              (7684, 3, "0:7684", None), (7700, 4, "0:7700", None))
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307686, 7686, allies=allies,
        enemy_slots=(0,))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    for _ in range(3):
        unit = run.unit("0:7686")
        unit.hp = unit.max_hp // 2
        run.engine.heal("0:7686", 1000, "E2E")
    assert run.has_status("1:900", "灵力枷锁"), run.status_names("1:900")

    battle2, _errors2 = _hero_party(
        src, make_unit, make_dummy, make_battle, 307686, 7686, allies=allies,
        enemy_slots=(1,))
    helpers.set_soul(battle2, 1, 8, cap=14)
    run2 = open_battle(battle2)
    run2.require()
    helpers.start_round(run2, 1)
    for _ in range(3):
        unit = run2.unit("0:7686")
        unit.hp = unit.max_hp // 2
        run2.engine.heal("0:7686", 1000, "E2E")
    assert run2.soul(1) == 4, run2.soul(1)


def _gem_sword_battle(src, make_unit, make_dummy, make_battle, enemy_slots=(0, 3)):
    """307690 的固定阵容：0:7688 同横排双攻最高 ⇒ 恢复生命后拿到[果宝七星剑]。"""
    battle, _errors = _hero_party(
        src, make_unit, make_dummy, make_battle, 307690, 7690,
        allies=((7688, 3, "0:7688", None), (7602, 1, "0:7602", None),
                (7700, 2, "0:7700", None)),
        enemy_slots=enemy_slots)
    battle["units"][1]["panel"]["超物攻"] = 2 * 10 ** 6     # 0:7688 双攻最高
    return battle


def _gem_sword_run(battle, open_battle):
    """开战 + 治疗 1 次生命，确认[果宝七星剑]已挂到 0:7688。"""
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    unit = run.unit("0:7688")
    unit.hp = unit.max_hp // 2
    run.engine.heal("0:7688", 1000, "E2E")
    assert run.has_status("0:7688", "果宝七星剑"), run.status_names("0:7688")
    return run


def test_f21_t1_gem_sword_low_multiplier_grants_willpower(
        src, make_unit, make_dummy, make_battle, open_battle):
    """20261127 分支①：本次攻击伤害倍率 <800% ⇒ 攻击前获得[战意激增·200%]（当击生效）。

    判错理由：仍按旧版「攻击后溅射身后 1 位」实现 ⇒ 1:903 掉血、本用例红；没当击生效 ⇒
    倍率停在 2.0（普攻 200%）；把「低于/不低于」写反 ⇒ 与分支②互相打脸；漏减层 ⇒ 出手后
    仍持有[果宝七星剑]。
    """
    run = _gem_sword_run(_gem_sword_battle(src, make_unit, make_dummy, make_battle), open_battle)
    untouched = run.hp("1:903")       # 必须在出手前取值，否则断言退化成恒真
    helpers.act(run, "0:7688", "normal", target="1:900")
    # [战意激增·200%] 计入**本击**：普攻 200% + 200% = 400%
    assert run.multipliers(actor="0:7688", target="1:900") == [4.0], run.multipliers(actor="0:7688")
    assert run.hp("1:903") == untouched, (untouched, run.hp("1:903"))   # 低倍率分支没有溅射
    assert not run.has_status("1:903", "溅射伤害"), run.status_names("1:903")
    assert not run.has_status("0:7688", "果宝七星剑"), run.status_names("0:7688")


def test_f21_t1_gem_sword_high_multiplier_splashes_highest_current_hp(
        src, make_unit, make_dummy, make_battle, open_battle):
    """20261127 分支②：本次攻击伤害倍率 >=800% ⇒ 攻击后对敌阵**当前生命值最高**1 位溅射。

    判错理由：按生命值**上限**最高选人（两只木桩上限相同，会挑错）⇒ 打到 1:900；沿用旧版
    「身后 1 位」⇒ 也打错人；不加[溅射伤害]状态 / 不带倍率下限（8×100×5000=4,000,000）⇒ 数值红；
    把低倍率分支的[战意激增]也发出来 ⇒ 倍率不止 8.0。
    """
    battle = _gem_sword_battle(src, make_unit, make_dummy, make_battle)
    battle["units"][1]["skills"]["ultimate"]["multiplier"] = 8.0     # 让超杀达到 800%
    run = _gem_sword_run(battle, open_battle)
    run.unit("1:900").hp = 10 ** 7          # 1:903 才是敌阵当前生命值最高
    helpers.act(run, "0:7688", "ultimate", target="1:900")
    assert run.multipliers(actor="0:7688", target="1:900") == [8.0], \
        run.multipliers(actor="0:7688")     # 高倍率分支不加[战意激增]
    assert run.has_status("1:903", "溅射伤害"), run.status_names("1:903")
    assert not run.has_status("1:900", "溅射伤害"), run.status_names("1:900")
    assert not run.has_status("0:7688", "果宝七星剑"), run.status_names("0:7688")
    hits = run.damages(actor="0:7688")
    main = [hit for hit in hits if hit["target"] == "1:900"]
    splash = [hit for hit in hits if hit["target"] == "1:903"]
    assert len(main) == 1 and len(splash) == 1, (main, splash)
    # 官方[溅射伤害·50%]：等于本次攻击伤害 50% 的毁灭伤害，且至少为倍率×0.5×10000（8×0.5×10000=40,000 ×100）
    expected = max(int((main[0].get("value") or 0) * 0.5), 8 * 100 * 5000)
    assert splash[0].get("value") == expected, (splash[0].get("value"), expected)
# ---------------------------------------------------------------- F11 6521 尼莫妮

F11_RACE = 6521
F11_LEGEND = 926521


def _f11_battle(make_unit, make_dummy, make_battle, soul=12, allies=True,
                enemies=((900, 5 * 10 ** 8),)):
    units = [make_unit(F11_RACE, slot=0, uid="0:6521", vigour=100)]
    if allies:
        units.append(make_unit(7150, slot=1, uid="0:7101", hp=10 ** 7))
        units.append(make_unit(7150, slot=2, uid="0:7102", hp=10 ** 7))
    for tail, hp in enemies:
        units.append(make_dummy(team=1, slot=tail - 900, uid="1:%d" % tail, hp=hp))
    battle = make_battle(units)
    helpers.set_soul(battle, 0, soul, cap=14)
    return battle


def test_f11_t1_official_text_uses_new_thresholds(src):
    """20261120 后的 6521：6 点 → [战意激增·450%]，12 点 → 治疗；旧的「8 点」档已退役。"""
    text = helpers.skill_text(src, F11_LEGEND)
    assert "消耗6点及以上" in text
    assert "消耗12点及以上" in text
    assert "[战意激增·450%]" in text
    assert "消耗8点及以上" not in text


F11_ENEMIES = ((900, 10 ** 7), (901, 5 * 10 ** 8), (902, 10 ** 7))


def test_f11_t1_six_soul_grants_battle_will(
        make_unit, make_dummy, make_battle, open_battle):
    """消耗 6 点通灵之魂：下一击 +450%（通灵形态 3 段 ×150%，只在**第一段**加成 ⇒ 600/150/150）。

    2026-12-02 真机定标（bi_44723076993 #28/#74、bi_44723024834 #19/#27/#70/#119/#142）：
    战报逐段伤害比 3 段时 4:1:1、2 段时 3:1，总倍率恒为 4.5+4.5=9.0 —— [战意激增] 只强化一击，
    旧口径「每段都 +450%」3 段会打出 18.0（真机的 2 倍）。
    """
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=6,
                                  enemies=F11_ENEMIES))
    run.require()
    assert run.soul(0) == 6, run.soul(0)
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    assert run.soul(0) == 0, run.soul(0)
    helpers.act(run, "0:6521", "normal")
    hits = run.damages(actor="0:6521")
    multipliers = [(hit.get("components") or {}).get("multiplier") for hit in hits]
    # 官方词条[战意激增·450%]「下 1 次攻击时提升 450% 攻击伤害倍率」⇒ 只有第一段 150% + 450% = 600%，其余段仍 150%
    assert multipliers == [6.0, 1.5, 1.5], multipliers
    assert abs(sum(multipliers) - 9.0) < 1e-9, multipliers


def test_f11_t1_battle_will_multiplier_and_consumed(
        make_unit, make_dummy, make_battle, open_battle):
    """[战意激增·450%] 只在被强化的那一次出手生效；通灵后普攻换成通灵形态 106522（3 段 ×150%）。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=6,
                                  enemies=F11_ENEMIES))
    run.require()
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    helpers.act(run, "0:6521", "normal")
    first = [(hit["target"], (hit.get("components") or {}).get("multiplier"))
             for hit in run.damages(actor="0:6521")]
    # 强化只作用本次出手的第一段（2026-12-02 真机：3 段 4:1:1、2 段 3:1，总倍率 9.0）
    assert first == [("1:900", 6.0), ("1:901", 1.5), ("1:902", 1.5)], first
    helpers.act(run, "0:6521", "normal")
    second = [(hit["target"], (hit.get("components") or {}).get("multiplier"))
              for hit in run.damages(actor="0:6521")][len(first):]
    # 强化只用 1 次出手：第 2 次回到通灵形态普攻 106522 的 3 段 ×150%
    assert second == [("1:900", 1.5), ("1:901", 1.5), ("1:902", 1.5)], second


def test_f11_t1_twelve_soul_heals_two_lowest(
        make_unit, make_dummy, make_battle, open_battle):
    """消耗 12 点：生命值最低的 2 位恢复 30% 基础生命（含死亡精灵）。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=12))
    run.require()
    first, second = run.unit("0:7101"), run.unit("0:7102")
    first.hp = first.max_hp // 5
    second.hp = second.max_hp // 5
    helpers.start_round(run, 1)
    run.engine.trigger_psychic(0, "0:6521", "E2E")
    assert first.hp == 5 * 10 ** 6, first.hp                     # 2M + 30% 基础生命
    assert second.hp == 5 * 10 ** 6, second.hp


def test_f11_t1_twenty_eight_soul_gives_both_rates(
        make_unit, make_dummy, make_battle, open_battle):
    """累计消耗 28 点：获得[受伤降低·20%]与[伤害提升·100%]。"""
    run = open_battle(_f11_battle(make_unit, make_dummy, make_battle, soul=14))
    run.require()
    helpers.start_round(run, 1)
    for _ in range(3):
        run.engine.trigger_psychic(0, "0:6521", "E2E")
        helpers.act(run, "0:6521", "normal")
    assert run.has_status("0:6521", "受伤降低"), run.status_names("0:6521")
    assert run.has_status("0:6521", "伤害提升"), run.status_names("0:6521")


# ---------------------------------------------------------------- F12 7618 潘多拉 + 7616 阿瑞斯

F12_RACE = 7618
F12_ARES = 7616
F12_LEGEND = 927618


def _f12_party(make_unit, make_dummy, make_battle, ares_race=F12_ARES,
               enemies=(3, 4, 5)):
    units = [make_unit(F12_RACE, slot=0, uid="0:7618", vigour=100),
             make_unit(ares_race, slot=1, uid="0:%d" % ares_race, vigour=100)]
    for slot in enemies:
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 8))
    return make_battle(units)


def test_f12_t1_legend_declares_maid_assist(src):
    """官方天命：女仆助力、[集中·横向]、[受伤降低·30%]（持续 1 个大回合）。"""
    text = helpers.skill_text(src, F12_LEGEND)
    for piece in ("[女仆助力·潘多拉]", "[集中·横向]", "[受伤降低·30%]", "持续1个大回合"):
        assert piece in text, piece


def test_f12_t1_both_get_maid_assist(make_unit, make_dummy, make_battle, open_battle):
    """开战：双方获得[女仆助力·潘多拉]，阿瑞斯额外获得[集中·横向]。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    assert run.has_status("0:7618", "女仆助力·潘多拉"), run.status_names("0:7618")
    assert run.has_status("0:7616", "女仆助力·潘多拉"), run.status_names("0:7616")
    assert run.has_status("0:7616", "集中·横向"), run.status_names("0:7616")


def test_f12_t1_ares_damaged_grants_link_reserve(
        make_unit, make_dummy, make_battle, open_battle):
    """阿瑞斯受伤后存活 → 潘多拉获得 1 次[连携储备]。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.hit(run, "1:903", "0:7616", value=1000)
    assert run.has_status("0:7618", "连携储备"), run.status_names("0:7618")


def test_f12_t1_pandora_action_heals_ares(make_unit, make_dummy, make_battle, open_battle):
    """潘多拉出手后：阿瑞斯恢复 100% 基础生命。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    ares = run.unit("0:7616")
    ares.hp = ares.max_hp // 5
    before = ares.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7618", "normal")
    # 官方词条[女仆助力·潘多拉]恢复「基础生命值上限 100%」⇒ 被生命上限截断：200 万 + 1000 万 ⇒ 封顶
    assert ares.hp == ares.max_hp, (before, ares.hp, ares.max_hp)


def test_f12_t1_pandora_ultimate_splits_three(
        make_unit, make_dummy, make_battle, open_battle):
    """超杀「目标及相邻 2 位，合计 900%」：3 个相邻目标各 300%。"""
    run = open_battle(_f12_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7618", "ultimate")
    hits = run.damages(actor="0:7618")
    assert len(hits) == 3, hits
    assert len({hit["value"] for hit in hits}) == 1, hits


# ---------------------------------------------------------------- F13 7684 正义

F13_RACE = 7684
F13_ALLIES = (7692, 7688, 7690)


def _f13_party(make_unit, make_dummy, make_battle, pvp=True, enemies=4):
    units = [make_unit(F13_RACE, slot=0, uid="0:7684", vigour=100)]
    for index, race in enumerate(F13_ALLIES):
        units.append(make_unit(race, slot=3 + index, uid="0:%d" % race, hp=10 ** 7))
    units.append(make_unit(7700, slot=6, uid="0:7700", hp=10 ** 7))      # 属性 27：不该吃到 28 的加成
    for index in range(enemies):
        units.append(make_dummy(team=1, slot=index, uid="1:%d" % (900 + index), hp=5 * 10 ** 8))
    return make_battle(units, pvp=pvp)


def test_f13_t1_pvp_specialization_and_scales(make_unit, make_dummy, make_battle, open_battle):
    """scene.pvp=True：获得[竞技专精]、3 次[正义天平]，生命值与生命上限提升。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    assert run.has_status("0:7684", "竞技专精"), run.status_names("0:7684")
    assert run.stacks("0:7684", "正义天平") == 3, run.status_names("0:7684")
    assert run.max_hp("0:7684") >= 2 * helpers.DEFAULT_HP, run.max_hp("0:7684")


def test_f13_t1_pvp_ultimate_element_28_block(
        make_unit, make_dummy, make_battle, open_battle):
    """超杀令己阵所有神幻（28）精灵获得 400 点[格挡之力]。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7684", "ultimate")
    assert run.counter("0:7692", "格挡之力") == 400, run.counter("0:7692", "格挡之力")


def test_f13_t1_zero_dead_branch(make_unit, make_dummy, make_battle, open_battle):
    """敌阵 0 位死亡：100% 回血 + [集中·全体] + 800 格挡 + 降 4 点魂。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    run.engine.resources[1]["通灵之魂"] = {"value": 8, "max": 14}
    unit = run.unit("0:7684")
    unit.hp = unit.max_hp // 2
    before = unit.hp
    helpers.kill(run, "0:7692", "1:900")
    assert unit.hp > before, (before, unit.hp)
    assert run.has_status("0:7684", "集中·全体"), run.status_names("0:7684")
    assert run.counter("0:7684", "格挡之力") == 800, run.counter("0:7684", "格挡之力")
    assert run.soul(1) == 4, run.soul(1)


def test_f13_t1_one_dead_branch(make_unit, make_dummy, make_battle, open_battle):
    """敌阵 1~2 位死亡：100% 回血 + [集中·全体] + 400 格挡。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.kill(run, "1:900", "0:7684")
    helpers.kill(run, "0:7692", "1:901")
    assert run.has_status("0:7684", "集中·全体"), run.status_names("0:7684")
    assert run.counter("0:7684", "格挡之力") == 400, run.counter("0:7684", "格挡之力")


def test_f13_t1_three_dead_branch(make_unit, make_dummy, make_battle, open_battle):
    """敌阵 3 位及以上死亡：50% 回血 + [集中·全体] + 0 格挡。"""
    run = open_battle(_f13_party(make_unit, make_dummy, make_battle))
    run.require()
    for uid in ("1:900", "1:901", "1:902"):
        helpers.kill(run, uid, "0:7684")
    unit = run.unit("0:7684")
    unit.hp = unit.max_hp // 2
    helpers.kill(run, "0:7692", "1:903")
    assert run.has_status("0:7684", "集中·全体"), run.status_names("0:7684")
    assert run.counter("0:7684", "格挡之力") == 0, run.counter("0:7684", "格挡之力")


# ---------------------------------------------------------------- F14 7688 卡拉

F14_RACE = 7688
F14_LEGEND = 927688


def _restraint_elements(src):
    """官方克制表里对属性 28 克制 / 被克制 / 中性的三个攻击方属性。"""
    coeffs = (src.get("restraint") or {}).get("coeffs") or {}
    strong = weak = neutral = None
    for element in ("21", "22", "23", "24", "25", "26", "27", "28"):
        coefficient = (coeffs.get(element) or {}).get("28")
        if coefficient is None:
            continue
        if coefficient > 1 and strong is None:
            strong = element
        elif coefficient < 1 and weak is None:
            weak = element
        elif coefficient == 1 and neutral is None:
            neutral = element
    return strong, weak, neutral


def _f14_battle(src, make_unit, make_dummy, make_battle, attacker_element=None, soul=8):
    units = [make_unit(F14_RACE, slot=0, uid="0:7688", vigour=100)]
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8,
                            element=attacker_element or "27"))
    battle = make_battle(units)
    helpers.set_soul(battle, 1, soul, cap=14)
    return battle


def test_f14_t1_starts_with_passive_and_revive(
        src, make_unit, make_dummy, make_battle, open_battle):
    """开战：拥有[灵初被动]与 1 次[死亡复生·50%]。"""
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    assert run.has_status("0:7688", "灵初被动"), run.status_names("0:7688")
    assert run.stacks("0:7688", "死亡复生") == 1, run.status_names("0:7688")


def test_f14_t1_neutral_hit_drains_soul(src, make_unit, make_dummy, make_battle, open_battle):
    """受到非属性克制的攻击后，降低敌阵 1 点通灵之魂。"""
    _strong, _weak, neutral = _restraint_elements(src)
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle, neutral))
    run.require()
    before = run.soul(1)
    helpers.hit(run, "1:900", "0:7688", value=1000)
    assert run.soul(1) == before - 1, (before, run.soul(1))


def test_f14_t1_ultimate_revive_curse_drain(
        src, make_unit, make_dummy, make_battle, open_battle):
    """超杀：+1 次[死亡复生·50%]、+2 次[糖衣恶咒]、敌阵 -3 点魂。"""
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    before = run.soul(1)
    helpers.act(run, "0:7688", "ultimate")
    assert run.soul(1) <= before - 3, (before, run.soul(1))
    # [死亡复生] 每份各存一个实例，StatusBook.stacks 只读第一份 ⇒ 用 get_all 计份数
    assert len(run.engine.statuses.get_all("0:7688", "死亡复生")) == 2, run.status_names("0:7688")
    assert run.stacks("0:7688", "糖衣恶咒") == 2, run.status_names("0:7688")


def test_f14_t1_heal_consumes_curse(src, make_unit, make_dummy, make_battle, open_battle):
    """己阵回血消耗 1 次[糖衣恶咒]（并再降敌阵魂）。"""
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7688", "ultimate")
    # 接口事实：Engine.heal 只在生命**实际增加**时 fire("回血后")，满血 heal 不触发[糖衣恶咒] ⇒ 先压血
    target = run.unit("0:7688")
    target.hp = target.max_hp // 2
    run.engine.heal("0:7688", 1000, "E2E")
    assert run.stacks("0:7688", "糖衣恶咒") == 1, run.status_names("0:7688")


def test_f14_t1_revive_at_half_hp(src, make_unit, make_dummy, make_battle, open_battle):
    """[死亡复生·50%]：被击杀后按基础生命上限 50% 复活。"""
    run = open_battle(_f14_battle(src, make_unit, make_dummy, make_battle))
    run.require()
    unit = run.unit("0:7688")
    helpers.kill(run, "0:7688", "1:900")
    assert unit.alive, "没有触发[死亡复生]"
    assert unit.hp == int(0.5 * helpers.DEFAULT_HP), unit.hp


# ---------------------------------------------------------------- F15 7692 诺雅

F15_RACE = 7692


def _f15_party(make_unit, make_dummy, make_battle, allies=(("27", 3), ("28", 6), ("21", 1)),
               enemies=(4,)):
    units = [make_unit(F15_RACE, slot=0, uid="0:7692", vigour=100)]
    for index, (element, slot) in enumerate(allies):
        units.append(make_unit(7688, slot=slot, uid="0:770%d" % index, element=element, hp=10 ** 7))
    for slot in enemies:
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 8))
    return make_battle(units)


def test_f15_t1_ultimate_pre_action_marks_target(
        make_unit, make_dummy, make_battle, open_battle):
    """超杀出手前：目标获得 1 次[星辉予愿]（并降低防暴率）。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert run.has_status("1:904", "星辉予愿"), run.status_names("1:904")


def test_f15_t1_kill_within_four_grants_reserve(
        make_unit, make_dummy, make_battle, open_battle):
    """4 次受击内被击杀 → 攻击者获得[回气储备]。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    if run.unit("1:904").alive:
        helpers.kill(run, "1:904", "0:7692")
    assert run.has_status("0:7692", "回气储备"), run.status_names("0:7692")


def test_f15_t1_links_front_most_same_row_ally(
        make_unit, make_dummy, make_battle, open_battle):
    """超杀后同横排其他 1 位神幻/神无极（优先站位最前）获得[连携]。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert run.has_status("0:7700", "连携"), run.status_names("0:7700")


def test_f15_t1_legend_drains_two_soul(make_unit, make_dummy, make_battle, open_battle):
    """天命：出手后或受到攻击后降低敌阵 2 点通灵之魂。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    run.engine.resources[1]["通灵之魂"] = {"value": 8, "max": 14}
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "normal")
    assert run.soul(1) == 6, run.soul(1)


def test_f15_t1_legend_passive_and_immunity(
        make_unit, make_dummy, make_battle, open_battle):
    """天命：拥有[灵初被动]，并有[伤害提升·40%]与免疫气势降低。"""
    run = open_battle(_f15_party(make_unit, make_dummy, make_battle))
    run.require()
    names = run.status_names("0:7692")
    assert "灵初被动" in names, names
    assert "免疫气势降低" in names, names
    assert "伤害提升" in names, names
    params = run.status("0:7692", "伤害提升").params or {}
    assert params.get("value") == 0.4, run.status("0:7692", "伤害提升").params


# ---------------------------------------------------------------- F16 7666 龙尊 + 7686 梵天

F16_RACE = 7666
F16_FANTIAN = 7686


def _f16_party(make_unit, make_dummy, make_battle):
    units = [make_unit(F16_RACE, slot=0, uid="0:7666", vigour=100, crit=0.5)]
    units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8))
    return make_battle(units)


def test_f16_t1_summons_two_clones(make_unit, make_dummy, make_battle, open_battle):
    """7666 有[龙尊权能]：在下面 2 个空位释放分身。"""
    run = open_battle(_f16_party(make_unit, make_dummy, make_battle))
    run.require()
    clones = [uid for uid, unit in run.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 2, clones


def test_f16_t1_blade_and_stealth(make_unit, make_dummy, make_battle, open_battle):
    """本体与分身获得[王者之刃]，站位靠前的 1 位获得[隐身]。"""
    run = open_battle(_f16_party(make_unit, make_dummy, make_battle))
    run.require()
    owners = [uid for uid, unit in run.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert run.has_status("0:7666", "王者之刃"), run.status_names("0:7666")
    hidden = [uid for uid in ["0:7666"] + owners if run.has_status(uid, "隐身")]
    assert len(hidden) == 1, hidden


def test_f16_t1_ultimate_row_split(make_unit, make_dummy, make_battle, open_battle):
    """超杀：攻击 1 横排合计 450%，目标获得[暴击乏力·120%]。"""
    units = [make_unit(F16_RACE, slot=0, uid="0:7666", vigour=100, crit=0.5)]
    # 「攻击1横排」按仓库统一坐标 = 同 slot % 3（rules/target.py 的 row_of）⇒ 两只木桩要放在 1 与 4
    for slot in (1, 4):
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (910 + slot), hp=5 * 10 ** 8))
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7666", "ultimate")
    hits = run.damages(actor="0:7666")
    assert len(hits) == 2, hits
    assert run.has_status(hits[0]["target"], "暴击乏力"), run.status_names(hits[0]["target"])


def test_f16_t1_fantian_one_clone(make_unit, make_dummy, make_battle, open_battle):
    """7686 开战在下一个空位释放 1 个分身（有位置时不给[死亡复生]）。"""
    main = make_unit(F16_FANTIAN, slot=0, uid="0:7686", vigour=100)
    run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900")]))
    run.require()
    clones = [uid for uid, unit in run.engine.units.items()
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 1, clones
    assert not run.has_status("0:7686", "死亡复生"), run.status_names("0:7686")


def test_f16_t1_fantian_heal_and_drain(make_unit, make_dummy, make_battle, open_battle):
    """7686 超杀：治疗生命值最低的灵初龙脉梵天 50% 基础生命，并降低敌阵 2 点魂。"""
    main = make_unit(F16_FANTIAN, slot=0, uid="0:7686", vigour=100)
    ally = make_unit(F16_FANTIAN, slot=1, uid="0:7687", vigour=0)
    battle = make_battle([main, ally, make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)])
    helpers.set_soul(battle, 1, 6, cap=14)
    run = open_battle(battle)
    run.require()
    ally_unit = run.unit("0:7687")
    ally_unit.hp = ally_unit.max_hp // 4
    before = ally_unit.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7686", "ultimate")
    assert ally_unit.hp - before == helpers.DEFAULT_HP // 2, (before, ally_unit.hp)
    assert run.soul(1) == 4, run.soul(1)


# ---------------------------------------------------------------- F17 7698 魔霸天王 + 7700 修诺

F17_TIANWANG = 7698
F17_XIUNUO = 7700


def test_f17_t1_ult_heal_and_baojianga(make_unit, make_dummy, make_battle, open_battle):
    """7698 超杀：恢复自身 60% 基础生命并获得[爆浆魔能]。"""
    main = make_unit(F17_TIANWANG, slot=0, uid="0:7698", vigour=100)
    run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    unit = run.unit("0:7698")
    unit.hp = unit.max_hp // 4
    before = unit.hp
    helpers.start_round(run, 1)
    helpers.act(run, "0:7698", "ultimate")
    assert unit.hp - before == int(0.6 * helpers.DEFAULT_HP), (before, unit.hp)
    assert run.has_status("0:7698", "爆浆魔能"), run.status_names("0:7698")


def test_f17_t1_baojianga_sacrifice(make_unit, make_dummy, make_battle, open_battle):
    """[爆浆魔能]：献祭至多 50% 基础生命 → 3 倍灵盾 + [集中·全体]。"""
    main = make_unit(F17_TIANWANG, slot=0, uid="0:7698", vigour=100)
    run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7698", "ultimate")
    before = run.shield("0:7698")
    helpers.start_round(run, 2)
    assert run.shield("0:7698") > before, (before, run.shield("0:7698"))
    assert run.has_status("0:7698", "集中·全体"), run.status_names("0:7698")


def test_f17_t1_legend_pre_hit_defense(make_unit, make_dummy, make_battle, open_battle):
    """7698 天命：[坚固防御·200] + 受击前[受伤减少·60%]。"""
    main = make_unit(F17_TIANWANG, slot=0, uid="0:7698", vigour=100)
    run = open_battle(make_battle([main, make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    assert run.has_status("0:7698", "坚固防御"), run.status_names("0:7698")
    helpers.start_round(run, 1)
    helpers.hit(run, "1:900", "0:7698", value=1000)
    names = run.status_names("0:7698")
    assert any("受伤减少" in name for name in names), names


# 2026-11-27 快照（output/lingchu.json 927700 / 207700）里 7700 的两条原文。
# 离线官方资源缓存（20261120）仍是旧文案（[全伤提升·2000] + 30% 概率标记 + 没有[全伤提升·5000]），
# 所以凡是断言「新文案数值」的用例都必须用下面的 _xiunuo_20261127 重新装配。
LEGEND_7700_20261127 = (
    "1.拥有[灵初被动]；\n"
    "2.拥有[全伤提升·3000]；\n"
    "3.攻击后，令目标获得1次[光影轮回之门]（每个大回合可触发3次）")
ULT_7700_20261127 = ("出手前，若自身在第1纵列，则获得[无视格挡]（持续1次完整出手），"
                     "获得[全伤提升·5000]（持续1个大回合），否则获得[广域打击·1]（持续1次出手）")


def _xiunuo_20261127(make_unit, entry_ids, handler_races, **kwargs):
    """按 20261127 快照原文重新装配 7700（超杀子句 + 天命都换新文案）。

    make_unit(assemble=False) 只取面板/图鉴/技能骨架，装配交给 assemble_unit，
    这样 [全伤提升·3000] 与新版超杀子句才是唯一来源，不会混进离线缓存里的旧文案。
    """
    unit = make_unit(7700, assemble=False, **kwargs)
    unit["skills"]["ultimate"]["clauses"] = [ULT_7700_20261127]
    assemble_unit(unit, LEGEND_7700_20261127, entry_ids, handler_races)
    return unit


def _gained(run, uid):
    """该单位本次里「获得状态」的名称序列（按日志顺序；同名多次照原样重复）。"""
    return [event.get("name") for event in run.events("状态")
            if event.get("unit") == uid and event.get("action", "added") in ("added", None)]


def _xiunuo_run(make_unit, make_dummy, make_battle, open_battle, slot):
    """7700 站到 slot 上并面对 5 只木桩（足够 [广域打击·1] 多打 1 位）。"""
    main = make_unit(F17_XIUNUO, slot=slot, uid="0:7700", vigour=100)
    units = [main]
    for enemy_slot in range(5):
        units.append(make_dummy(team=1, slot=enemy_slot, uid="1:%d" % (900 + enemy_slot),
                                hp=5 * 10 ** 8))
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "ultimate")
    return run


def test_f17_t1_xiunuo_column_switch(make_unit, make_dummy, make_battle, open_battle):
    """7700 超杀站位分支：第 1 纵列（slot 1/2）拿[无视格挡]+[全伤提升·5000]，其余（slot 3/6）拿[广域打击·1]。

    判错理由：坐标退回旧版 [0, 3, 6] ⇒ slot 3/6 会拿到[无视格挡]+[全伤提升·5000]；
    漏写新版追加的[全伤提升·5000] ⇒ 参数断言红；新旧两套子句同时生效（旧原文未登记）
    ⇒ [无视格挡]/[广域打击] 出现 2 份。只测 slot=0 挡不住这些写法，所以四个格子都测。
    """
    for slot in (1, 2):
        run = _xiunuo_run(make_unit, make_dummy, make_battle, open_battle, slot)
        gained = _gained(run, "0:7700")
        assert gained.count("无视格挡") == 1, (slot, gained)      # 持续 1 次出手：出手后已到期，只能看日志
        whole = [status.params.get("value") for status in run.statuses("0:7700", "全伤提升")]
        assert whole.count(5000) == 1, (slot, whole)             # [全伤提升·5000]（持续 1 个大回合）仍在身上
        assert "广域打击" not in gained, (slot, gained)
    for slot in (3, 6):
        run = _xiunuo_run(make_unit, make_dummy, make_battle, open_battle, slot)
        gained = _gained(run, "0:7700")
        assert gained.count("广域打击") == 1, (slot, gained)
        assert "无视格挡" not in gained, (slot, gained)
        whole = [status.params.get("value") for status in run.statuses("0:7700", "全伤提升")]
        assert 5000 not in whole, (slot, whole)


def test_f17_t1_xiunuo_attack_marks_gate(make_unit, make_dummy, make_battle, open_battle):
    """7700 天命第 3 条（20261127）：攻击后**无条件**令目标获得 1 次[光影轮回之门]。

    旧版是「30% 概率，若击杀目标则强化至 100%」；本用例用一只打不死的木桩（击杀不可能发生）
    反向锁住「无概率、不依赖击杀」。
    """
    main = make_unit(F17_XIUNUO, slot=0, uid="0:7700", vigour=100)
    run = open_battle(make_battle([main,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "normal")
    assert run.alive("1:900"), "木桩不该被击杀，否则「不依赖击杀」这个判据就失效了"
    assert run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
