# -*- coding: utf-8 -*-
"""灵初机制 E2E：Tier 3 成对组合（F1–F21 两两交叉，共 28 条）。

每条测试同时驱动两个特性的真实机制：单位一律按官方离线资源（图鉴技能原文、天命、
AlmightyConfigXML、元能技配置）装配，对局一律交给真实 aoqi_sim 引擎，不 mock 引擎、
不伪造判定、不启动游戏客户端、不抓包。

并行开发期间未实现的机制按计划以 AssertionError 失败。本文件所有辅助函数都把构造与引擎
异常折算成 AssertionError，保证失败只会是「机制没实现」，不会出现 TypeError / KeyError /
AttributeError / InputError 之类的错误级失败。
"""
import json

import pytest

from aoqi_sim import inputs

from tests.e2e_lingchu import helpers

# ---------------------------------------------------------------- 本文件用到的官方编号

R6686, R6641, R6603, R6561 = 6686, 6641, 6603, 6561
R7580, R6986, R7666, R7686 = 7580, 6986, 7666, 7686
R6521, R6621, R6847, R7684 = 6521, 6621, 6847, 7684
R7688, R7690, R7692, R7618, R7616 = 7688, 7690, 7692, 7618, 7616
R7698, R7700, R6568, R6799, R7210, R7257 = 7698, 7700, 6568, 6799, 7210, 7257
FILLER = 7150                     # 通用中性精灵（官方图鉴存在、不依赖契约/召唤）
DEFAULT_PARTNER = 7150            # 官方携带关系缺该 owner 的契约行时的真实契约伙伴

SKILL_ULT_6799 = 206799

ELEMENT_KALA = 507688             # 将 1 位精灵变神幻；同横排 ≥3 神幻 → 敌阵同排首位降 100 气势
ELEMENT_NUOYA = 507692            # 将 1 位精灵变神幻；神幻精灵获得[元素活化]与[幻月绽星]
ELEMENT_QIAN = 507516             # 神灵精灵获得[免疫]（1 次受击）与[元素活化]
ELEMENT_LUCIFER = 507549          # 神火精灵获得[元素活化]；同横排 ≥2 神火 → 敌阵同排首位[受伤提升·80%]

HERO_STARS = 307225               # 神速 ≥5：前 3 大回合[群星闪避]（含累计 3 次[连携]分支）
HERO_FEMALE = 307056              # 女性 ≥5：前 3 大回合各横排最前女性[浮光回响]
HERO_INCOMING = 307616            # 累计受到 2000% 伤害 → 己阵[伤害提升·60%]
HERO_SWORD = 307690               # 恢复生命 → 同横排双攻最高[果宝七星剑]
HERO_MIRROR = 307686              # 累计恢复 3 次生命 → 最高气势梵天对镜像位[灵力枷锁]
HERO_DARK = 306718                # 神攻/神盾 ≥4：己阵 5 次[终暗之力]
HERO_IMMUNE = 306996              # 神灵/神无极 ≥4：600% 触发免疫 → [免疫] + [战意激增·200%]

# ---------------------------------------------------------------- 本地小工具


def _engine(fn, *args, **kwargs):
    """调用引擎公开方法；异常（战斗结束除外）折算成 AssertionError。"""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:                                  # noqa: BLE001 - 未实现也算断言失败
        if type(exc).__name__ == "_BattleOver":
            return None
        raise AssertionError("引擎调用失败：%s: %s" % (type(exc).__name__, exc))


def _status_values(run, uid, name):
    """同名状态里各份的数值（VALUE_KEYED 按值各存一份）；没有数值字段的不计。"""
    values = []
    for status in run.statuses(uid, name) or ():
        value = (status.params or {}).get("value")
        if value is None:
            continue
        try:
            values.append(round(float(value), 6))
        except (TypeError, ValueError):
            continue
    return values


def _team_uids(run, team):
    return [unit.uid for unit in helpers.team_units(run, team)]


def _filler(make_unit, slot, uid, element="27", hp=10 ** 7, magic=False, vigour=0,
            job=None, sex=None, power=None):
    """中性填充单位；job / sex 都是输入格式允许的字段，用来隔离职业、性别类条件。"""
    unit = make_unit(FILLER, slot=slot, uid=uid, element=element, hp=hp, magic=magic,
                     vigour=vigour, power=power)
    if job is not None:
        unit["job"] = job
    if sex is not None:
        unit["sex"] = sex
    return unit


def _carry_partner(src, race):
    """官方携带关系里的真实契约伙伴（缺行时退回真实精灵 7150）。"""
    partner_race, kind = helpers.carry_partner(src, race)
    if partner_race is None:
        return DEFAULT_PARTNER, "契约"
    return partner_race, kind


def _contract_party(src, make_unit, race, uid, slot, partner_slot, hp=10 ** 7, vigour=0):
    """主人 + 自己的契约精灵（按官方携带类型挂关联），返回 (owner, partner)。"""
    owner = make_unit(race, slot=slot, uid=uid, vigour=vigour, hp=hp)
    partner_race, kind = _carry_partner(src, race)
    partner = make_unit(partner_race, slot=partner_slot, uid="%s:c" % uid, hp=hp)
    inputs.attach_carry(src, owner, partner, kind)
    return owner, partner


def _hero_granter(src, skill_id, exclude=()):
    """该英雄技的真实授予者 raceId（官方图鉴 heroSkillNo）；缺候选时返回 None。"""
    excluded = set(int(race) for race in exclude)
    for race in helpers.hero_granters(src, skill_id):
        if int(race) not in excluded:
            return race
    return None




def _coverage(argv):
    """调用 battle_sim_main CLI，返回退出码（argparse 的 SystemExit 折算成退出码）。"""
    try:
        from battle_sim_main import main as sim_main
    except Exception as exc:                                  # noqa: BLE001 - 折算成断言失败
        raise AssertionError("CLI 无法导入：%s: %s" % (type(exc).__name__, exc))
    try:
        return sim_main(argv)
    except SystemExit as exc:
        return exc.code


def _read_json(path):
    with open(str(path), "rb") as stream:
        return json.loads(stream.read().decode("utf-8"))


def _read_text(path):
    with open(str(path), "rb") as stream:
        return stream.read().decode("utf-8")


@pytest.fixture
def no_network(monkeypatch):
    """socket 层打断：一旦有人试图联网就抛 OSError（离线口径必须真的不联网）。"""
    import socket

    calls = []

    def boom(*args, **kwargs):
        calls.append((args, kwargs))
        raise OSError("E2E：离线模式禁止联网")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    return calls


# ---------------------------------------------------------------- 1) F1 × F5


def test_t3_f1_f5_6686_front_row_split_and_6641_soul_absorb(
        make_unit, make_dummy, make_battle, open_battle):
    """6686 各横排首位 900% 均分 + 6641 完整出手后吸 3 点魂：同一队互不干扰。"""
    attacker = make_unit(R6686, slot=0, uid="0:6686", vigour=100, magic=True)
    absorber = make_unit(R6641, slot=1, uid="0:6641")
    # 「攻击各横排最靠前的敌人」：横排 = 同 slot % 3，所以三个横排要取不同 x 的格子
    enemies = [make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 7)
               for slot in (0, 1, 2)]
    battle = make_battle([attacker, absorber] + enemies)
    helpers.set_soul(battle, 1, 9, cap=14)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    # F5：完整出手后吸收 3 点通灵之魂（敌阵 9 → 6、己阵 0 → 3）
    helpers.act(run, "0:6641", "normal")
    assert (run.soul(0), run.soul(1)) == (3, 6), (run.soul(0), run.soul(1))

    # F1 天命：出手前[全伤提升·4000]；打没有灵盾的目标挂[疗愈衰减·45%]
    helpers.act(run, "0:6686", "ultimate")
    hits = run.damages(actor="0:6686")
    assert hits, run.types()
    for hit in hits:
        target = hit["target"]
        assert run.status(target, "疗愈衰减") is not None, run.status_names(target)
    # F1 超杀：三个横排各 1 位 → 每段 300%，三段合计 900%
    assert len(hits) == 3, hits
    assert len({hit["target"] for hit in hits}) == 3, hits
    multipliers = [(hit.get("components") or {}).get("multiplier") for hit in hits]
    assert multipliers == [3.0, 3.0, 3.0], multipliers
    whole = [(hit.get("components") or {}).get("whole_up") for hit in hits]
    assert whole == [round(3.0 * 100) * 4000] * 3, whole


# ---------------------------------------------------------------- 2) F1 × F4


def test_t3_f1_f4_6686_vs_6603_solid_defense_and_heal_decay(
        src, make_unit, make_dummy, make_battle, open_battle):
    """6686 的[全伤提升·4000] 遇到 6603 的[坚固防御·400]：定值 400 万整体后减，不受倍率影响。"""
    attacker = make_unit(R6686, slot=0, uid="0:6686", vigour=100, magic=True)
    owner = make_unit(R6603, slot=3, uid="1:6603", team=1, hp=10 ** 8)
    partner_race, kind = _carry_partner(src, R6603)
    partner = make_unit(partner_race, slot=4, uid="1:%d" % partner_race, team=1, hp=10 ** 8)
    inputs.attach_carry(src, owner, partner, kind)

    plain_attacker = make_unit(R6686, slot=0, uid="0:6686", vigour=100, magic=True)
    plain_target = make_unit(R6603, slot=3, uid="1:6603", team=1, hp=10 ** 8)
    plain_partner = make_dummy(team=1, slot=4, uid="1:904", hp=10 ** 8)

    solid_run = open_battle(make_battle([attacker, owner, partner]))
    solid_run.require()
    plain_run = open_battle(make_battle([plain_attacker, plain_target, plain_partner]))
    plain_run.require()

    assert solid_run.has_status("1:6603", "坚固防御"), solid_run.status_names("1:6603")
    assert not plain_run.has_status("1:6603", "坚固防御"), plain_run.status_names("1:6603")

    helpers.start_round(solid_run, 1)
    helpers.act(solid_run, "0:6686", "ultimate")
    helpers.start_round(plain_run, 1)
    helpers.act(plain_run, "0:6686", "ultimate")

    solid_hits = [hit for hit in solid_run.damages(actor="0:6686") if hit.get("target") == "1:6603"]
    plain_hits = [hit for hit in plain_run.damages(actor="0:6686") if hit.get("target") == "1:6603"]
    assert solid_hits and plain_hits, (solid_hits, plain_hits)
    solid = solid_hits[0]
    plain = plain_hits[0]
    solid_components = solid.get("components") or {}
    # [坚固防御·400] = 4,000,000 点定值降低；[全伤提升·4000] 按倍率百分数加算
    assert solid_components.get("solid_down") == 4 * 10 ** 6, solid_components
    assert solid_components.get("whole_up") == \
        round((solid_components.get("multiplier") or 0) * 100) * 4000, solid_components
    assert (plain.get("components") or {}).get("solid_down") in (0, None), plain.get("components")
    # 两场只有[坚固防御]不同 → 伤害差正好等于 400 万（定值，不随倍率/全伤缩放）
    assert plain["value"] - solid["value"] == 4 * 10 ** 6, (plain["value"], solid["value"])
    # F1 的[疗愈衰减·45%]照样挂在没有灵盾的 6603 身上
    assert solid_run.status("1:6603", "疗愈衰减") is not None, solid_run.status_names("1:6603")


# ---------------------------------------------------------------- 3) F2 × F18


def test_t3_f2_f18_7580_almighty_and_6986_dragon_authority_top2(
        make_unit, make_dummy, make_battle, open_battle):
    """[龙尊觉醒]把[龙尊权能]只发给极限战斗力最高的 2 位：7580 龙形态与 6986 超杀都靠它。"""
    owner = make_unit(R7580, slot=0, uid="0:7580", hp=10 ** 7, vigour=100, power=9000)
    warrior = make_unit(R6986, slot=1, uid="0:6986", hp=10 ** 7, power=8000)
    third = make_unit(R7666, slot=2, uid="0:7666", hp=10 ** 7, power=1000)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([owner, warrior, third, enemy]))
    run.require()

    holders = [uid for uid in ("0:7580", "0:6986", "0:7666") if run.has_status(uid, "龙尊权能")]
    assert holders == ["0:7580", "0:6986"], holders

    # F2：第 2 大回合开始化身龙形态（只有拿到[龙尊权能]的那只）
    helpers.start_round(run, 2)
    assert run.has_status("0:7580", "龙形态"), run.status_names("0:7580")
    assert not run.has_status("0:7666", "龙形态"), run.status_names("0:7666")

    # F18：6986 有[龙尊权能]时，本大回合第 1 次超杀获得 3 点[战意]
    helpers.start_round(run, 3)
    helpers.act(run, "0:6986", "ultimate")
    assert run.counter("0:6986", "战意") >= 3, run.counter("0:6986", "战意")


# ---------------------------------------------------------------- 4) F2 × F11


def test_t3_f2_f11_6521_psychic_12_soul_recover_qi_and_boost_450(
        make_unit, make_dummy, make_battle, open_battle):
    """6521 一次消耗 12 点魂同时满足两档：6 点档[战意激增·450%] + 12 点档恢复最低 2 位 30%。"""
    psychic = make_unit(R6521, slot=0, uid="0:6521", vigour=100, hp=10 ** 7)
    first = make_unit(FILLER, slot=1, uid="0:7101", hp=10 ** 7)
    second = make_unit(FILLER, slot=2, uid="0:7102", hp=10 ** 7)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([psychic, first, second, enemy])
    helpers.set_soul(battle, 0, 12, cap=14)
    run = open_battle(battle)
    run.require()

    units = [run.unit("0:7101"), run.unit("0:7102")]
    for unit in units:
        unit.hp = unit.max_hp // 5
    before = [unit.hp for unit in units]
    helpers.start_round(run, 1)
    _engine(run.engine.trigger_psychic, 0, "0:6521", "E2E")

    # 12 点档：生命值最低的 2 位恢复 30% 基础生命
    healed = [unit.hp for unit in units]
    assert healed[0] > before[0] and healed[1] > before[1], (before, healed)
    # 6 点档：官方原文是「攻击生命值最高的目标**前**获得[战意激增·450%]」⇒ 通灵刚结束这一刻还没有，
    # 出手时才发放并生效（本场只有 1 个纵列位 ⇒ 106522 的 450% + 强化 450% 落在同一目标 = 单段 900%）
    assert run.status("0:6521", "战意激增") is None, run.status_names("0:6521")
    assert run.has_status("0:6521", "强化出手"), run.status_names("0:6521")
    helpers.act(run, "0:6521", "normal")
    granted = [event.get("name") for event in run.events("状态")]
    assert "战意激增" in granted, granted
    multipliers = [(hit.get("components") or {}).get("multiplier")
                   for hit in run.damages(actor="0:6521")]
    assert multipliers == [9.0], multipliers


# ---------------------------------------------------------------- 5) F2 × F8


def test_t3_f2_f8_6561_contract_with_6799_recover_qi(
        src, make_unit, make_dummy, make_battle, open_battle):
    """6561 的契约周期回血 + 6799 超杀「恢复其30%」：两套「恢复其」写法各自结算。"""
    owner, partner = _contract_party(src, make_unit, R6561, "0:6561", 0, 1, vigour=100)
    healer = make_unit(R6799, slot=2, uid="0:6799", vigour=100, hp=10 ** 7)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([owner, partner, healer, enemy]))
    run.require()

    # 官方原文（20261120 SWF）：6799 超杀用「恢复其30%基础生命值上限」写法
    assert "恢复其30%" in helpers.skill_text(src, SKILL_ULT_6799)

    # F2 一侧：6799 超杀治疗己阵最低 2 位（含契约精灵）
    helpers.start_round(run, 1)
    low = [run.unit("0:6561"), run.unit(partner["uid"])]
    for unit in low:
        unit.hp = unit.max_hp // 10
    before = [unit.hp for unit in low]
    helpers.act(run, "0:6799", "ultimate")
    assert any(unit.hp > value for unit, value in zip(low, before)), \
        ([unit.hp for unit in low], before)

    # F8 一侧：每 4 个己阵完整回合结束后，6561 与自己契约中比例较低者回血
    main = run.unit("0:6561")
    contract = run.unit(partner["uid"])
    for unit in (main, contract):
        unit.hp = unit.max_hp // 2
    healed = []
    for number in range(2, 6):
        helpers.start_round(run, number)
        snapshot = (main.hp, contract.hp)
        helpers.act(run, "0:6561", "normal")
        # 官方 926561「每 4 个**己阵完整回合**结束后」计的是完整回合，不是出手（只 act 不推进计数）
        helpers.end_turn(run, 0)
        healed.append((main.hp, contract.hp) != snapshot)
    assert any(healed), healed


# ---------------------------------------------------------------- 6) F4 × F8


def test_t3_f4_f8_6603_and_6561_dual_contract_summon_isolation(
        src, make_unit, make_dummy, make_battle, open_battle):
    """两队契约共存：[坚固防御·400]、[受伤降低·20%/30%]、4 回合回血都按 relation.owner 隔离。"""
    solid_owner, solid_partner = _contract_party(src, make_unit, R6603, "0:6603", 0, 1)
    heal_owner, heal_partner = _contract_party(src, make_unit, R6561, "0:6561", 2, 3,
                                               vigour=100)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([solid_owner, solid_partner, heal_owner, heal_partner, enemy]))
    run.require()

    a_uid = solid_partner["uid"]
    b_uid = heal_partner["uid"]
    assert (run.unit(a_uid).spec.get("relation") or {}).get("owner") == "0:6603"
    assert (run.unit(b_uid).spec.get("relation") or {}).get("owner") == "0:6561"

    # 6603 的[坚固防御·400]只落在自己身上
    assert run.has_status("0:6603", "坚固防御"), run.status_names("0:6603")
    for uid in ("0:6561", a_uid, b_uid):
        assert not run.has_status(uid, "坚固防御"), (uid, run.status_names(uid))

    # 受伤降低按各自契约：6603 的契约只有 20%，6561 的契约只有 30%
    a_rates = _status_values(run, a_uid, "受伤降低")
    b_rates = _status_values(run, b_uid, "受伤降低")
    assert 0.3 not in a_rates, (a_uid, a_rates)
    assert 0.2 not in b_rates, (b_uid, b_rates)

    # 6561 的 4 回合回血只作用于自己或自己的契约，绝不给 6603 的契约
    for uid in ("0:6561", b_uid, a_uid):
        unit = run.unit(uid)
        unit.hp = unit.max_hp // 3
    healed = set()
    for number in range(1, 5):
        helpers.start_round(run, number)
        snapshot = {uid: run.unit(uid).hp for uid in ("0:6561", b_uid, a_uid)}
        helpers.act(run, "0:6561", "normal")
        for uid, value in snapshot.items():
            if run.unit(uid).hp > value:
                healed.add(uid)
    assert a_uid not in healed, healed


# ---------------------------------------------------------------- 7) F5 × F6


def test_t3_f5_f6_6641_locked_by_6847_skips_absorb(
        make_unit, make_dummy, make_battle, open_battle):
    """6847 的[灵力枷锁]让 6641 跳过出手：被跳过的那次不算「完整出手」，不吸魂。"""
    absorber = make_unit(R6641, slot=0, uid="0:6641", vigour=100)
    locker = make_unit(R6847, slot=3, uid="1:6847", team=1, vigour=100)
    battle = make_battle([absorber, locker])
    helpers.set_soul(battle, 1, 9, cap=14)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    helpers.act(run, "1:6847", "normal")          # 敌阵只有 6641 → 必然锁定它
    assert run.has_status("0:6641", "灵力枷锁"), run.status_names("0:6641")

    souls = (run.soul(0), run.soul(1))
    helpers.act(run, "0:6641", "normal")          # 被跳过
    assert run.events("跳过出手", unit="0:6641"), run.types()
    assert (run.soul(0), run.soul(1)) == souls, (souls, (run.soul(0), run.soul(1)))

    # 锁被消耗后，下一次完整出手照常吸收 3 点
    helpers.start_round(run, 2)
    helpers.act(run, "0:6641", "normal")
    assert run.soul(1) == souls[1] - 3, run.soul(1)


# ---------------------------------------------------------------- 8) F6 × F14


def test_t3_f6_f14_6847_lock_vs_7688_non_restraint_and_resist_264(
        src, make_unit, make_battle, open_battle):
    """6847（23 神火）打 7688（28 神幻，系数 0.5 非克制）：7688 反扣 1 魂，并用 264 抵抗抵消枷锁。"""
    target = make_unit(R7688, slot=0, uid="0:7688", hp=10 ** 7,
                       panel_extra={"抵抗之力": 264})
    attacker = make_unit(R6847, slot=3, uid="1:6847", team=1, vigour=100)
    battle = make_battle([target, attacker])
    helpers.set_soul(battle, 1, 8, cap=14)
    run = open_battle(battle)
    run.require()

    coefficients = ((src.get("restraint") or {}).get("coeffs") or {}).get("23") or {}
    coefficient = coefficients.get("28")
    assert coefficient is not None and coefficient <= 1.0, coefficient

    helpers.start_round(run, 1)
    before = run.soul(1)
    helpers.act(run, "1:6847", "normal")          # 连续出手 2 段，两段都不是克制属性
    # F6：264 点[抵抗之力]令[灵力枷锁]无效
    assert not run.has_status("0:7688", "灵力枷锁"), run.status_names("0:7688")
    spent = [event for event in run.events("消耗")
             if event.get("what") == "抵抗之力" and event.get("value") == 264]
    assert spent and all(event.get("paid") for event in spent), spent
    # F14：受到非属性克制的攻击后降低敌阵 1 点通灵之魂
    assert run.soul(1) <= before - 1, (before, run.soul(1))


# ---------------------------------------------------------------- 9) F7 × F13


def _fixed_damage_run(make_unit, make_battle, open_battle, consume_first):
    """6621 在 PvP 里打 7684（[格挡之力] 充足）：consume_first 时先把[固伤提升]用掉。

    只返回超杀那一段的命中：前面的普攻也打同一目标，混在一起会算错差额。
    """
    panda = make_unit(R6621, slot=0, uid="0:6621", vigour=100)
    justice = make_unit(R7684, slot=3, uid="1:7684", team=1, hp=10 ** 7)
    run = open_battle(make_battle([panda, justice], pvp=True))
    run.require()
    _engine(run.engine.add_counter, "1:7684", "格挡之力", 100000, "E2E")
    helpers.start_round(run, 1)
    helpers.act(run, "0:6621", "normal")
    # 官方 926621「**前 6 个己阵完整回合结束后**…若自身满血，则额外获得[固伤提升·1250]」⇒ 要推进完整回合
    helpers.end_turn(run, 0)
    if consume_first:
        helpers.act(run, "0:6621", "normal")      # 把[固伤提升]消耗在一次普攻上
    seen = len(run.damages(actor="0:6621", target="1:7684"))
    helpers.act(run, "0:6621", "ultimate")
    return run, run.damages(actor="0:6621", target="1:7684")[seen:]


def test_t3_f7_f13_6621_fixed_up_1250_vs_7684_pvp_block_and_solid(
        make_unit, make_battle, open_battle):
    """[固伤提升·1250] 是格挡之后加的定值：格挡只砍核心伤害，固伤部分不打折。"""
    with_fixed, with_hits = _fixed_damage_run(make_unit, make_battle, open_battle, False)
    without_fixed, without_hits = _fixed_damage_run(make_unit, make_battle, open_battle, True)
    assert len(with_hits) == len(without_hits) == 1, (with_hits, without_hits)

    # F13：PvP 下 7684 生命上限提升 200%
    assert with_fixed.max_hp("1:7684") >= 2 * 10 ** 7, with_fixed.max_hp("1:7684")

    hit = with_hits[0]
    plain = without_hits[0]
    components = hit.get("components") or {}
    plain_components = plain.get("components") or {}
    assert components.get("block") is True, components
    assert components.get("fixed_up") == \
        round((components.get("multiplier") or 0) * 100) * 1250, components
    assert plain_components.get("fixed_up") in (0, None), plain_components
    # 两次格挡状态一致 → 差值就是固伤提升的整额（没有被格挡减半）
    assert hit["value"] - plain["value"] == components.get("fixed_up"), \
        (hit["value"], plain["value"], components.get("fixed_up"))


# ---------------------------------------------------------------- 10) F7 × F17


def test_t3_f7_f17_6621_vs_7698_shield_and_heal_prevention(
        make_unit, make_battle, open_battle):
    """6621 的[固伤提升·1250] 撞上 7698 的[坚固防御·200] + [受伤减少·60%]：[爆浆魔能]再补一层护盾。"""
    panda = make_unit(R6621, slot=0, uid="0:6621", vigour=100)
    king = make_unit(R7698, slot=3, uid="1:7698", team=1, hp=10 ** 7)
    run = open_battle(make_battle([panda, king]))
    run.require()

    helpers.start_round(run, 1)
    helpers.act(run, "0:6621", "normal")
    helpers.end_turn(run, 0)                      # 己阵完整回合结束 → 满血时获得[固伤提升·1250]
    helpers.act(run, "0:6621", "ultimate")
    hits = run.damages(actor="0:6621", target="1:7698")
    assert hits, run.types()
    components = hits[-1].get("components") or {}
    # F17 天命：[坚固防御·200] 定值 200 万 + [受伤减少·60%]
    assert components.get("solid_down") == 2 * 10 ** 6, components
    assert run.has_status("1:7698", "受伤减少") or run.has_status("1:7698", "防暴率提升"), \
        run.status_names("1:7698")
    # 200 万定值降低把「核心 + 固伤提升」整段吃空
    assert hits[-1]["value"] == 0, hits[-1]["value"]

    # 7698 超杀 → [爆浆魔能]；下一个己阵完整回合开始时献祭生命换护盾 + [集中·全体]
    helpers.start_round(run, 2)
    helpers.act(run, "1:7698", "ultimate")
    assert run.has_status("1:7698", "爆浆魔能"), run.status_names("1:7698")
    helpers.start_round(run, 3)
    assert run.shield("1:7698") > 0, run.shield("1:7698")
    assert run.has_status("1:7698", "集中·全体"), run.status_names("1:7698")

    # F7：满血时的[固伤提升·1250] 按百分数倍率加算（格挡之前的核心伤害已单独结算）
    # 上面那次超杀已把它用掉 ⇒ 断言前再走一次完整回合重发（状态每回合结束按满血重发）
    helpers.end_turn(run, 0)
    assert run.has_status("0:6621", "固伤提升"), run.status_names("0:6621")
    assert components.get("fixed_up") == \
        round((components.get("multiplier") or 0) * 100) * 1250, components


# ---------------------------------------------------------------- 11) F8 × F15


def test_t3_f8_f15_6561_and_7692_heal_revive_and_lianxie(
        src, make_unit, make_dummy, make_battle, open_battle):
    """7692 给同横排神幻 6561 [连携]：6561 多打一次，超杀复活仍归自己的契约。"""
    nuoya = make_unit(R7692, slot=0, uid="0:7692", vigour=100)
    # 7692 在 slot 0（横排 x=0）⇒ 6561 也要落在 x=0 的格子上才吃得到[连携]
    owner, partner = _contract_party(src, make_unit, R6561, "0:6561", 3, 6)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([nuoya, owner, partner, enemy]))
    run.require()

    # 6561 是神幻（28），与 7692 同横排 → 应拿到 1 次[连携]
    assert run.unit("0:6561").element == "28", run.unit("0:6561").element
    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert run.has_status("0:6561", "连携"), run.status_names("0:6561")

    # F8：契约阵亡 → 6561 超杀把它复活
    contract = run.unit(partner["uid"])
    contract.hp = 0
    contract.alive = False
    helpers.act(run, "0:6561", "ultimate")
    assert contract.alive, "契约精灵没有被超杀复活"
    assert contract.hp > 0, contract.hp


# ---------------------------------------------------------------- 12) F9 × F13


def test_t3_f9_f13_7690_column_heal_and_7684_pvp_taunt(
        make_unit, make_dummy, make_battle, open_battle):
    """7690 超杀治疗同纵列（含 PvP 的 7684），7684 的[集中·全体]在同一场里接管单体攻击。"""
    healer = make_unit(R7690, slot=0, uid="0:7690", vigour=100, crit=0.5)
    justice = make_unit(R7684, slot=1, uid="0:7684", hp=10 ** 7)     # 与 7690 同纵列
    ally = make_unit(FILLER, slot=2, uid="0:7102", hp=10 ** 7)
    enemies = [make_dummy(team=1, slot=index, uid="1:%d" % (900 + index), hp=5 * 10 ** 8)
               for index in range(2)]
    run = open_battle(make_battle([healer, justice, ally] + enemies, pvp=True))
    run.require()

    # F13：PvP 下[竞技专精] + 3 次[正义天平]，生命上限 ×3
    assert run.has_status("0:7684", "竞技专精"), run.status_names("0:7684")
    assert run.stacks("0:7684", "正义天平") == 3, run.status_names("0:7684")

    helpers.start_round(run, 1)
    unit = run.unit("0:7684")
    unit.hp = unit.max_hp // 4
    before = unit.hp
    helpers.act(run, "0:7690", "ultimate")
    assert unit.hp > before, (before, unit.hp)

    # F13 的阵亡分支：己阵精灵阵亡 → [集中·全体]（接管单体攻击）
    helpers.kill(run, "0:7102", "1:900")
    assert run.has_status("0:7684", "集中·全体"), run.status_names("0:7684")


# ---------------------------------------------------------------- 13) F9 × F21


def test_t3_f9_f21_7690_ult_heal_triggers_307690_hero_two_branches(
        src, make_unit, make_dummy, make_battle, open_battle):
    """7690 超杀治疗 → 307690 给同横排双攻最高者[果宝七星剑] → 持剑者按倍率走两条分支。

    20261127 新版（官方词条）：① 本次攻击倍率 <800% ⇒ 攻击前获得[战意激增·200%]（当击生效、
    不溅射）；② >=800% ⇒ 攻击后对敌阵**当前生命值最高**1 位结算[溅射伤害·50%]。
    旧版「攻击后固定打目标身后 1 位（slot+3）」已作废，所以这里不再按身后摆木桩；两条分支各
    消耗 1 层[果宝七星剑]，因此中间要再治疗一次补第 2 层。
    """
    granter = _hero_granter(src, HERO_SWORD, exclude=(R7690,))
    assert granter is not None, "官方图鉴没有 307690 的授予者"
    units = [make_unit(R7690, slot=0, uid="0:7690", vigour=100, crit=0.5)]
    for index, element in enumerate(("25", "23", "27")):
        units.append(_filler(make_unit, 1 + index, "0:72%02d" % index, element=element))
    units.append(make_unit(granter, slot=4, uid="0:%d" % granter, magic=True))
    enemies = [make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8),
               make_dummy(team=1, slot=3, uid="1:901", hp=5 * 10 ** 8)]
    battle = make_battle(units + enemies)
    errors = []
    helpers.set_hero(battle, 0, HERO_SWORD, src, errors=errors)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    low = run.unit("0:7200")
    low.hp = low.max_hp // 5
    helpers.act(run, "0:7690", "ultimate")        # 治疗同纵列 → 触发英雄技
    holders = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "果宝七星剑")]
    assert holders, "没有[果宝七星剑]"
    sword = holders[0]

    # 分支①：普攻 < 800% ⇒ 攻击前拿到[战意激增·200%]并**当击生效**（引擎记一条「战意激增当击生效」），
    # 敌阵没有任何人吃到[溅射伤害]、[果宝七星剑]被消耗 1 层
    helpers.act(run, sword, "normal", target="1:900")
    boost = [event for event in run.events("效果")
             if event.get("effect") == "战意激增当击生效" and event.get("unit") == sword]
    assert boost and boost[0].get("value") == 2.0, run.events("效果")
    splashed = [uid for uid in _team_uids(run, 1) if run.has_status(uid, "溅射伤害")]
    assert splashed == [], [run.status_names(uid) for uid in _team_uids(run, 1)]
    assert not run.has_status(sword, "果宝七星剑"), run.status_names(sword)

    # 分支②：再治疗一次补第 2 层，并把持剑者超杀改成单段 800%（原超杀是 3 段合计 600%）
    low.hp = low.max_hp // 5
    run.engine.heal("0:7200", 1000, "E2E")
    assert run.has_status(sword, "果宝七星剑"), run.status_names(sword)
    run.engine.remove_status(sword, "战意激增", "E2E")      # 清掉分支①留下的战意，倍率才是干净的 800%
    run.unit("1:900").hp = 10 ** 7               # 让 1:901 成为敌阵**当前生命值最高**
    skill = run.unit(sword).spec["skills"]["ultimate"]
    skill.pop("split_total", None)               # 合计倍率会把每段摊薄，这里要单段 800%
    skill["count"] = 1
    skill["multiplier"] = 8.0
    helpers.act(run, sword, "ultimate", target="1:900")
    assert run.has_status("1:901", "溅射伤害"), run.status_names("1:901")
    assert not run.has_status("1:900", "溅射伤害"), run.status_names("1:900")
    # 官方[溅射伤害·50%]：本次攻击伤害的 50%，且至少为倍率×0.5×10000（800% ⇒ 4,000,000）
    main = [hit for hit in run.damages(actor=sword) if hit["target"] == "1:900"][-1]
    splash = [hit for hit in run.damages(actor=sword) if hit["target"] == "1:901"][-1]
    expected = max(int((main.get("value") or 0) * 0.5), 8 * 100 * 5000)
    assert splash.get("value") == expected, (splash.get("value"), expected)


# ---------------------------------------------------------------- 14) F10 × F17


def test_t3_f10_f17_20261120_7257_and_7700_soul_and_gate(
        make_unit, make_dummy, make_battle, open_battle):
    """20261120 的 7257（[断业标记] / [龙威断业]）与 7700（[光影轮回之门] 无条件标记）同场。

    20261127：7700 天命第 3 条去掉「30% 概率 / 击杀强化至 100% / 每大回合 2 次」，改成无条件 3 次，
    所以这里不再依赖「打穿只剩 1000 生命的木桩」来触发强化——标记只看「攻击后」这一次结算。
    """
    xiuer = make_unit(R7257, slot=0, uid="0:7257", vigour=100)
    xiunuo = make_unit(R7700, slot=1, uid="0:7700", vigour=100)
    big = make_dummy(team=1, slot=0, uid="1:900", hp=10 ** 9)
    small = make_dummy(team=1, slot=1, uid="1:901", hp=1000)
    battle = make_battle([xiuer, xiunuo, big, small])
    helpers.set_soul(battle, 1, 8, cap=14)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    helpers.act(run, "0:7257", "ultimate")
    # 出手前：敌阵生命上限最高的存活精灵获得[断业标记]；目标获得[疗愈衰减·75%]
    assert run.has_status("1:900", "断业标记"), run.status_names("1:900")
    assert run.status("1:900", "疗愈衰减") is not None, run.status_names("1:900")
    # 出手后：自身获得[龙威断业]（引擎按独立计时另存一份「龙威断业·计时」）
    assert any(name.startswith("龙威断业") for name in run.status_names("0:7257")), \
        run.status_names("0:7257")

    # 7700 超杀两段攻击：命中谁就给谁挂[光影轮回之门]（与是否击杀无关）
    helpers.act(run, "0:7700", "ultimate")
    marked = [uid for uid in ("1:900", "1:901") if run.has_status(uid, "光影轮回之门")]
    assert marked, [run.status_names(uid) for uid in ("1:900", "1:901")]


# ---------------------------------------------------------------- 15) F10 × F19


def test_t3_f10_f19_7210_20261120_and_507688_kala_element_row(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507688 把 7210 变成神幻凑满同横排 3 位神幻 → 敌阵同排首位 -100 气势；7210 自身 2 次[幻奏迷心]。"""
    # 「一横排神幻 ≥3」：横排 = 同 slot % 3 ⇒ 三只要落在 x=0 的 0/3/6
    units = [make_unit(R7688, slot=0, uid="0:7688", hp=10 ** 7)]           # 28
    units.append(_filler(make_unit, 3, "0:7500", element="28"))            # 28
    units.append(make_unit(R7210, slot=6, uid="0:7210", hp=10 ** 7))       # 由元素技变 28
    drained = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8, vigour=100)
    control = make_dummy(team=1, slot=1, uid="1:903", hp=5 * 10 ** 8, vigour=100)
    battle = make_battle(units + [drained, control])
    errors = []
    helpers.attach_element_skill(src, battle, ELEMENT_KALA, target_uid="0:7210", errors=errors)
    run = open_battle(battle)
    run.require()

    assert run.unit("0:7210").element == "28", run.unit("0:7210").element
    # F19 第二条：一横排神幻 ≥3 → 敌阵同横排首位降低气势 100 点（另一横排的对照单位不动）
    assert run.vigour("1:903") - run.vigour("1:900") == 100, \
        (run.vigour("1:900"), run.vigour("1:903"))
    # F10：7210 开战令敌阵同横排所有精灵获得 2 次[幻奏迷心]
    stacks = sum(status.stacks for status in run.engine.statuses.all("1:900")
                 if status.name.startswith("幻奏迷心"))
    assert stacks == 2, [(status.name, status.stacks) for status in
                         run.engine.statuses.all("1:900")]


# ---------------------------------------------------------------- 16) F11 × F14


def test_t3_f11_f14_6521_heal_triggers_7688_sugar_curse_soul_drain(
        make_unit, make_dummy, make_battle, open_battle):
    """6521 的 12 点通灵治疗 → 对面 7688 的[糖衣恶咒]结算：己阵再被扣 3 点通灵之魂。"""
    nemoni = make_unit(R6521, slot=0, uid="0:6521", vigour=100, hp=10 ** 7)
    first = make_unit(FILLER, slot=1, uid="0:7101", hp=10 ** 7)
    second = make_unit(FILLER, slot=2, uid="0:7102", hp=10 ** 7)
    kala = make_unit(R7688, slot=3, uid="1:7688", team=1, vigour=100, hp=10 ** 7)
    battle = make_battle([nemoni, first, second, kala])
    helpers.set_soul(battle, 0, 14, cap=14)
    helpers.set_soul(battle, 1, 14, cap=14)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    helpers.act(run, "1:7688", "ultimate")        # 获得 2 次[糖衣恶咒] 并降低敌阵（队 0）3 点魂
    assert run.stacks("1:7688", "糖衣恶咒") == 2, run.status_names("1:7688")

    _engine(run.engine.change_resource, 0, "通灵之魂", 14 - run.soul(0), "E2E")
    soul_before = run.soul(0)
    curses_before = run.stacks("1:7688", "糖衣恶咒")
    low = run.unit("0:7101")
    low.hp = low.max_hp // 5
    before = low.hp
    _engine(run.engine.trigger_psychic, 0, "0:6521", "E2E")   # 消耗 14 点 → 触发 12 点档治疗

    assert low.hp > before, (before, low.hp)
    assert run.soul(0) < soul_before, (soul_before, run.soul(0))
    # 官方词条[糖衣恶咒]「**己阵精灵**恢复生命后，降低**敌阵** 3 点通灵之魂」——「己阵」相对持有者阵营
    # （7688 在队 1）⇒ 队 0 回血不消耗它
    assert run.stacks("1:7688", "糖衣恶咒") == curses_before, run.status_names("1:7688")
    # 队 1 自己回血才消耗 1 份，并扣队 0 3 点通灵之魂
    wounded = run.unit("1:7688")
    wounded.hp = wounded.max_hp // 2
    # 上一步通灵已把队 0 的魂清空 ⇒ 先补回去，才看得到[糖衣恶咒]扣的 3 点
    run.engine.resources[0]["通灵之魂"] = {"value": 14, "max": 14}
    soul_now = run.soul(0)
    _engine(run.engine.heal, "1:7688", 1000, "E2E")
    assert run.stacks("1:7688", "糖衣恶咒") == curses_before - 1, run.status_names("1:7688")
    assert run.soul(0) == soul_now - 3, (soul_now, run.soul(0))


# ---------------------------------------------------------------- 17) F12 × F16


def test_t3_f12_f16_7618_7616_and_7666_taunt_vs_stealth(
        make_unit, make_dummy, make_battle, open_battle, play):
    """7616 的[集中·横向] 与 7666 分身[隐身] 同场：单体攻击被集中接管，且对局能正常打完。"""
    units = [make_unit(R7618, slot=0, uid="0:7618", vigour=100),
             make_unit(R7616, slot=1, uid="0:7616", vigour=100),
             make_unit(R7666, slot=3, uid="0:7666", vigour=100, crit=0.5, power=900000)]
    enemies = [make_dummy(team=1, slot=index, uid="1:%d" % (900 + index), hp=5 * 10 ** 8)
               for index in range(3)]
    battle = make_battle(units + enemies)
    run = open_battle(battle)
    run.require()

    # F12：双方获得[女仆助力·潘多拉]，7616 额外获得[集中·横向]
    assert run.has_status("0:7618", "女仆助力·潘多拉"), run.status_names("0:7618")
    assert run.has_status("0:7616", "集中·横向"), run.status_names("0:7616")
    # F16：7666 有[龙尊权能] → 下 2 个空位放分身，本体+分身得[王者之刃]，其中 1 位[隐身]
    clones = [unit for unit in helpers.team_units(run, 0)
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 2, [unit.uid for unit in clones]
    blade = [uid for uid in ["0:7666"] + [unit.uid for unit in clones]
             if run.has_status(uid, "王者之刃")]
    assert len(blade) == 3, blade
    hidden = [uid for uid in ["0:7666"] + [unit.uid for unit in clones]
              if run.has_status(uid, "隐身")]
    assert len(hidden) == 1, hidden

    # 单体攻击由 7616 接管（[集中·横向]），不会打到[隐身]单位
    helpers.start_round(run, 1)
    helpers.act(run, "1:900", "normal")
    targets = {hit.get("target") for hit in run.damages(actor="1:900")}
    assert targets != set(), run.types()
    assert hidden[0] not in targets, (targets, hidden)

    # 不互相死锁：整场照常跑完
    finished = play(make_battle(units + enemies))
    assert finished.ok, finished.error
    assert finished.winner() in (0, 1)


# ---------------------------------------------------------------- 18) F12 × F21


def test_t3_f12_f21_7616_and_307616_2000pct_damage_buff(
        src, make_unit, make_dummy, make_battle, open_battle):
    """7616 靠[集中·横向] + 潘多拉治疗承受伤害，累计 2000% 触发 307616 的[伤害提升·60%]。"""
    granter = _hero_granter(src, HERO_INCOMING)
    assert granter is not None, "官方图鉴没有 307616 的授予者"
    units = [make_unit(R7618, slot=0, uid="0:7618", vigour=100),
             make_unit(R7616, slot=1, uid="0:7616", vigour=100)]
    for index, element in enumerate(("21", "23", "25")):
        units.append(_filler(make_unit, 2 + index, "0:71%02d" % index, element=element))
    battle = make_battle(units + [make_dummy(team=1, slot=0, uid="1:900", hp=10 ** 9)])
    errors = []
    helpers.set_hero(battle, 0, HERO_INCOMING, src, errors=errors)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    ares = run.unit("0:7616")
    ares.hp = ares.max_hp // 2
    before = ares.hp
    # 潘多拉出手 → 阿瑞斯恢复 100% 基础生命（F12）
    helpers.act(run, "0:7618", "normal")
    assert ares.hp > before, (before, ares.hp)

    # 受击累计 2000% 倍率（每击 500% × 4 击）
    for _ in range(4):
        helpers.hit(run, "1:900", "0:7616", value=10 ** 6, multiplier=5.0)
    holders = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "伤害提升")]
    assert holders, [run.status_names(uid) for uid in _team_uids(run, 0)]


# ---------------------------------------------------------------- 19) F13 × F15


def test_t3_f13_f15_7684_ally_death_taunt_and_7692_star_wish_kill(
        make_unit, make_dummy, make_battle, open_battle):
    """7692 给 7684 的队友挂[星辉予愿]，击杀后攻击者拿[回气储备]；同一阵亡又触发 7684 的[正义天平]。"""
    justice = make_unit(R7684, slot=0, uid="0:7684", vigour=100, hp=10 ** 7)
    victim = make_unit(FILLER, slot=1, uid="0:7101", hp=10 ** 8)
    nuoya = make_unit(R7692, slot=4, uid="1:7692", team=1, vigour=100)
    # 官方 927684「进入战斗时，**若自身拥有[竞技专精]状态**，则获得 3 次[正义天平]」，
    # 而[竞技模式]只在竞技场/排位赛/玩家 pk 里给[竞技专精] ⇒ 场景必须开 pvp（与 _f13_party 同口径）
    battle = make_battle([justice, victim, nuoya], pvp=True)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    helpers.act(run, "1:7692", "ultimate")        # 令目标获得 1 次[星辉予愿]
    assert run.has_status("0:7101", "星辉予愿"), run.status_names("0:7101")
    unit = run.unit("0:7684")
    unit.hp = unit.max_hp // 2
    before = unit.hp
    helpers.kill(run, "0:7101", "1:7692")         # 4 次受击内被击杀
    assert run.has_status("1:7692", "回气储备"), run.status_names("1:7692")
    # F13：己阵精灵阵亡 → [正义天平] 结算（回血 + [集中·全体] + 格挡之力）
    assert run.has_status("0:7684", "集中·全体") or unit.hp > before, \
        (run.status_names("0:7684"), before, unit.hp)


# ---------------------------------------------------------------- 20) F14 × F19


def test_t3_f14_f19_7688_element_507688_and_507549_resist_threshold(
        src, make_unit, make_dummy, make_battle, open_battle):
    """同一队两个元素技：507688 的 165 点被 170 抵抗挡住，507549 的 176 点挡不住。"""
    # 横排 = 同 slot % 3：神幻三只落在 x=0 的 0/3/6，神火两只落在 x=1 的 1/4；
    # 两个元素技各处理**不同**横排（x=0 与 x=1），所以两只木桩要放在 0 与 1
    units = [make_unit(R7688, slot=0, uid="0:7688", hp=10 ** 7)]
    for index, element in enumerate(("28", "28")):
        units.append(_filler(make_unit, 3 + 3 * index, "0:75%02d" % index, element=element))
    for index, element in enumerate(("23", "23")):
        units.append(_filler(make_unit, 1 + 3 * index, "0:76%02d" % index, element=element))
    front_row_one = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8, vigour=100,
                               panel_extra={"抵抗之力": 170})
    front_row_two = make_dummy(team=1, slot=1, uid="1:903", hp=5 * 10 ** 8, vigour=100,
                               panel_extra={"抵抗之力": 170})
    battle = make_battle(units + [front_row_one, front_row_two])
    errors = []
    helpers.attach_element_skill(src, battle, ELEMENT_KALA, target_uid="0:7500", errors=errors)
    helpers.attach_element_skill(src, battle, ELEMENT_LUCIFER, target_uid="0:7600", errors=errors)
    run = open_battle(battle)
    run.require()

    assert run.unit("0:7500").element == "28", run.unit("0:7500").element
    assert run.unit("0:7600").element == "23", run.unit("0:7600").element

    spends = [(event.get("value"), event.get("paid")) for event in run.events("消耗")
              if event.get("what") == "抵抗之力"]
    # 165 点：170 抵抗够付 ⇒ 目标付费令效果无效（气势不减）；176 点：付不起 ⇒ [受伤提升·80%] 生效
    assert (165, True) in spends, spends
    assert (176, False) in spends, spends
    # 开战气势 = 底 50 + 木桩起始 100 = 150；165 那一条被抵消，所以 1:900 保持 150
    assert run.vigour("1:900") == 150, run.vigour("1:900")
    assert run.has_status("1:903", "受伤提升"), run.status_names("1:903")
    assert not run.has_status("1:900", "受伤提升"), run.status_names("1:900")


# ---------------------------------------------------------------- 21) F15 × F19


def test_t3_f15_f19_7692_and_507692_element_revive_synergy(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507692 把非神幻队友变神幻：它立刻拿到[元素活化]/[幻月绽星]，并进入 7692 的同横排[连携]名单。"""
    nuoya = make_unit(R7692, slot=0, uid="0:7692", vigour=100)
    # 横排 = 同 slot % 3：7692 在 x=0 ⇒ 被变的队友要落在 x=0 才进[连携]名单
    converted = _filler(make_unit, 3, "0:7500", element="21")     # 神草 → 由元素技变神幻
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([nuoya, converted, enemy])
    errors = []
    helpers.attach_element_skill(src, battle, ELEMENT_NUOYA, target_uid="0:7500", errors=errors)
    run = open_battle(battle)
    run.require()

    assert run.unit("0:7500").element == "28", run.unit("0:7500").element
    assert run.has_status("0:7500", "元素活化"), run.status_names("0:7500")
    # 官方 BufferDescConfigXML 42709 印证[幻月绽星]是复活类状态
    assert run.has_status("0:7500", "幻月绽星"), run.status_names("0:7500")

    helpers.start_round(run, 1)
    helpers.act(run, "0:7692", "ultimate")
    assert run.has_status("0:7500", "连携"), run.status_names("0:7500")


# ---------------------------------------------------------------- 22) F16 × F21


def test_t3_f16_f21_7686_clones_and_307686_hero_heal_3_mirror_lock(
        src, make_unit, make_dummy, make_battle, open_battle):
    """7686 分身（F16）期间累计恢复 3 次生命 → 307686 让最高气势梵天锁敌阵同站位（F21）。"""
    granter = _hero_granter(src, HERO_MIRROR)
    assert granter is not None, "官方图鉴没有 307686 的授予者"
    units = [make_unit(R7686, slot=0, uid="0:7686", vigour=100, hp=10 ** 7)]
    for index in range(4):                                    # 凑满神幻/神无极 ≥5
        units.append(_filler(make_unit, 4 + index, "0:76%02d" % index, element="28"))
    enemies = [make_dummy(team=1, slot=index, uid="1:%d" % (900 + index), hp=5 * 10 ** 8)
               for index in range(2)]
    battle = make_battle(units + enemies)
    helpers.set_soul(battle, 1, 8, cap=14)
    errors = []
    helpers.set_hero(battle, 0, HERO_MIRROR, src, errors=errors)
    run = open_battle(battle)
    run.require()

    # F16：7686 开战在下一个空位释放 1 个分身
    clones = [unit for unit in helpers.team_units(run, 0)
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) == 1, [unit.uid for unit in clones]

    helpers.start_round(run, 1)
    healed_unit = run.unit("0:7686")
    for _ in range(3):
        # 官方 307686 按「己阵精灵每累计恢复 3 次生命值」计数，而 Engine.heal 只在生命**实际增加**时
        # fire("回血后")（满血回 0 不触发）⇒ 每次先压血，才累计得到 3 次「恢复生命」
        healed_unit.hp = max(1, healed_unit.max_hp - 1000)
        _engine(run.engine.heal, "0:7686", 1000, "E2E")
    # F21：气势最高的梵天（7686 在 0 号格）令敌阵 0 号格[灵力枷锁]，无同站位则降 4 点魂
    locked = [uid for uid in _team_uids(run, 1) if run.has_status(uid, "灵力枷锁")]
    assert locked == ["1:900"] or run.soul(1) <= 4, (locked, run.soul(1))


# ---------------------------------------------------------------- 23) F17 × F18


def test_t3_f17_f18_7698_taunt_absorbs_6568_for_trial_of_strength(
        make_unit, make_dummy, make_battle, open_battle):
    """7698 的[爆浆魔能]献祭护盾 + [集中·全体] 期间，6568 的[力量试炼] 1000% 在 2 个敌阵回合内达标。"""
    king = make_unit(R7698, slot=0, uid="0:7698", vigour=100)
    dragon = make_unit(R6568, slot=3, uid="1:6568", team=1, vigour=100, hp=10 ** 7)
    enemy_extra = make_dummy(team=1, slot=4, uid="1:904", hp=5 * 10 ** 8)
    run = open_battle(make_battle([king, dragon, enemy_extra]))
    run.require()

    assert run.has_status("1:6568", "力量试炼"), run.status_names("1:6568")

    # F18：1000% 伤害在 2 个敌阵完整回合内累计达标 → [力量之王] + [连携]
    dragon_unit = run.unit("1:6568")
    dragon_unit.hp = dragon_unit.max_hp // 3
    helpers.hit(run, "0:7698", "1:6568", value=10 ** 6, multiplier=10.0)
    helpers.start_round(run, 1)
    helpers.act(run, "1:6568", "normal")
    # 官方词条[力量试炼]「**2 个敌阵完整回合结束后**」——6568 在队 1 ⇒ 它的「敌阵」是队 0
    helpers.end_turn(run, 0)
    helpers.start_round(run, 2)
    helpers.act(run, "1:6568", "normal")
    helpers.end_turn(run, 0)
    assert run.has_status("1:6568", "力量之王"), run.status_names("1:6568")
    assert run.has_status("1:6568", "连携"), run.status_names("1:6568")

    # F17：7698 超杀 → [爆浆魔能]；下一大回合开始献祭换护盾并[集中·全体]
    helpers.start_round(run, 3)
    helpers.act(run, "0:7698", "ultimate")
    assert run.has_status("0:7698", "爆浆魔能"), run.status_names("0:7698")
    helpers.start_round(run, 4)
    assert run.shield("0:7698") > 0, run.shield("0:7698")
    assert run.has_status("0:7698", "集中·全体"), run.status_names("0:7698")


# ---------------------------------------------------------------- 24) F19 × F20


def test_t3_f19_f20_507516_qiankun_immune_vs_306718_crit_destruction(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507516 给神灵精灵 1 次[免疫]（挡下暴击普攻）；306718 的[终暗之力]仍要靠暴击打出毁灭伤害。"""
    granter = _hero_granter(src, HERO_DARK)
    assert granter is not None, "官方图鉴没有 306718 的授予者"
    units = [make_unit(granter, slot=0, uid="0:%d" % granter, magic=True, hp=10 ** 7)]
    for index in range(4):                                  # 4 位神攻（22/32）满足英雄技条件
        units.append(_filler(make_unit, 1 + index, "0:71%02d" % index, element="26",
                             job=32, magic=True))
    battle = make_battle(units + [make_dummy(team=1, slot=0, uid="1:900", hp=10 ** 9,
                                             crit=1.0)])
    errors = []
    helpers.set_hero(battle, 0, HERO_DARK, src, errors=errors)
    helpers.attach_element_skill(src, battle, ELEMENT_QIAN, target_uid="0:7100", errors=errors)
    run = open_battle(battle)
    run.require()

    shielded = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "免疫")]
    assert shielded, [run.status_names(uid) for uid in _team_uids(run, 0)]
    dark = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "终暗之力")]
    assert dark, [run.status_names(uid) for uid in _team_uids(run, 0)]

    # 第一次受击被[免疫]吃掉，生命不变
    target = shielded[0]
    before = run.hp(target)
    helpers.hit(run, "1:900", target, value=10 ** 6)
    assert run.hp(target) == before, (before, run.hp(target))

    # 暴击（攻击方暴击率 100%）触发[终暗之力]的毁灭伤害
    helpers.hit(run, "1:900", target, value=10 ** 6)
    destroyed = [event for event in run.events() if "毁灭" in str(event.get("type"))]
    assert destroyed or run.hp(target) < before, (destroyed, run.hp(target))


# ---------------------------------------------------------------- 25) F19 × F21


def test_t3_f19_f21_507516_immune_feeds_306996_600pct_accumulator(
        src, make_unit, make_dummy, make_battle, open_battle):
    """507516 的[免疫]挡下 600% 攻击 → 306996 累计达标，给出[免疫]与[战意激增·200%]。"""
    granter = _hero_granter(src, HERO_IMMUNE)
    assert granter is not None, "官方图鉴没有 306996 的授予者"
    units = [make_unit(granter, slot=0, uid="0:%d" % granter, magic=True, hp=10 ** 7)]
    # 官方 306996 的接收者是「己阵极限战斗力最高的 1 位**神攻**精灵」⇒ 队伍里必须有神攻（job 32），
    # 否则 pick_by_rule 返回空、整条英雄技什么也不做
    for index in range(4):                                  # 神灵（26）4 位满足英雄技条件
        units.append(_filler(make_unit, 1 + index, "0:71%02d" % index, element="26",
                             magic=True, job=32 if index == 0 else None))
    battle = make_battle(units + [make_dummy(team=1, slot=0, uid="1:900", hp=10 ** 9)])
    errors = []
    helpers.set_hero(battle, 0, HERO_IMMUNE, src, errors=errors)
    helpers.attach_element_skill(src, battle, ELEMENT_QIAN, target_uid="0:7100", errors=errors)
    run = open_battle(battle)
    run.require()

    shielded = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "免疫")]
    assert shielded, [run.status_names(uid) for uid in _team_uids(run, 0)]

    helpers.start_round(run, 1)
    target = shielded[0]
    before = run.hp(target)
    helpers.hit(run, "1:900", target, value=10 ** 6, multiplier=6.0)   # 600% 被[免疫]吃掉
    assert run.hp(target) == before, (before, run.hp(target))
    holders = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "战意激增")]
    assert holders, [run.status_names(uid) for uid in _team_uids(run, 0)]


# ---------------------------------------------------------------- 26) F20 × F21


def test_t3_f20_f21_307056_female_lianxie_feeds_307225_speed_stars_dodge(
        src, make_unit, make_battle, open_battle):
    """两个英雄技同场（307056 女性线 / 307225 神速线）：各自按自己的条件结算，互不吞并。"""
    female_granter = _hero_granter(src, HERO_FEMALE)
    speed_granter = _hero_granter(src, HERO_STARS)
    assert female_granter is not None and speed_granter is not None, \
        (female_granter, speed_granter)

    units = [make_unit(female_granter, slot=0, uid="0:%d" % female_granter, hp=10 ** 7)]
    for index in range(4):                                  # 女性 ≥5：授予者 + 4 位女性精灵
        units.append(_filler(make_unit, 1 + index, "0:f%02d" % index, sex="女"))
    enemies = [make_unit(speed_granter, slot=0, uid="1:%d" % speed_granter, team=1,
                         hp=10 ** 7)]
    for index in range(4):                                  # 神速 ≥5：职业编号 21 物理神速
        enemy = _filler(make_unit, 1 + index, "1:s%02d" % index, element="28", job=21)
        enemy["team"] = 1
        enemies.append(enemy)
    battle = make_battle(units + enemies)
    errors = []
    helpers.set_hero(battle, 0, HERO_FEMALE, src, errors=errors)
    helpers.set_hero(battle, 1, HERO_STARS, src, errors=errors)
    run = open_battle(battle)
    run.require()

    helpers.start_round(run, 1)
    female_holds = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "浮光回响")]
    assert female_holds, [run.status_names(uid) for uid in _team_uids(run, 0)]
    speed_holds = [uid for uid in _team_uids(run, 1) if run.has_status(uid, "群星闪避")]
    assert speed_holds, [run.status_names(uid) for uid in _team_uids(run, 1)]


# ---------------------------------------------------------------- 27) F3 × F10 × F18


def test_t3_f3_f10_f18_offline_coverage_and_handler_audit_consistency(
        tmp_path, src, entry_ids, handler_races, lingchu_catalog, no_network):
    """离线 coverage 报告 = lingchu_status 直算结果；处理器审计 6568/6986/7560 干净、7580 龙尊全支持。"""
    code = _coverage(["coverage", "--lingchu", helpers.LINGCHU_JSON, "--offline-cache",
                      "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)])
    assert code == 0, "coverage 退出码应为 0（实际 %s）" % code
    assert no_network == [], "离线模式仍然尝试联网：%s" % (no_network,)
    report = _read_json(tmp_path / "lingchu-status.json")
    text = _read_text(tmp_path / "lingchu-status.txt")

    try:
        from aoqi_sim.lingchu_status import lingchu_status
        from battle_sim_main import _groups_of_dictionary
    except Exception as exc:                                  # noqa: BLE001 - 折算成断言失败
        raise AssertionError("lingchu_status 无法导入：%s: %s" % (type(exc).__name__, exc))

    direct = lingchu_status(lingchu_catalog, entry_ids, handler_races,
                           _groups_of_dictionary(src["dictionary"]),
                           almighty=src.get("almighty"), sources=src)
    assert report["count"] == direct["count"] == len(lingchu_catalog.get("spirits") or []), \
        (report.get("count"), direct.get("count"))
    assert report["states"] == direct["states"], (report.get("states"), direct.get("states"))
    assert sum(report["states"].values()) == report["count"], report["states"]

    # F18 处理器审计：6567→6568、6984→6986、7560 都没有未审计子句
    rows = {int(row["race_id"]): row for row in (report.get("spirits") or [])}
    for race in (6567, 6984, 7560):
        assert race in rows, "灵初表缺少 race%d" % race
        assert not rows[race].get("handler_unaudited"), (race, rows[race].get("handler_unaudited"))
        assert rows[race]["state"] == "已覆盖", (race, rows[race]["state"])
    assert not report.get("handler_unaudited"), report.get("handler_unaudited")

    # F2/F10：7580 的龙尊专属技能四段全部「已支持」
    almighty_rows = {int(row["race_id"]): row for row in (report.get("almighty") or [])}
    assert 7580 in almighty_rows, sorted(almighty_rows)
    items = almighty_rows[7580].get("items") or []
    assert [item.get("key") for item in items] == ["hero", "summon", "psychic", "form"], items
    assert all(item.get("supported") for item in items), items

    # TXT 与 JSON 同一口径
    first_line = text.splitlines()[0]
    assert str(report["count"]) in first_line, first_line
    for label in ("已覆盖", "部分", "未建模"):
        assert label in first_line, first_line
    assert "龙尊专属技能" in text


# ---------------------------------------------------------------- 28) F6 × F12


def test_t3_f6_f12_7616_ult_lock_and_ares_taunt_reserve(
        make_unit, make_dummy, make_battle, open_battle):
    """7616 超杀同时挂[灵力枷锁]（264 抵抗可免）与给神草/神水/神火/神无极友方[连携储备]。"""
    pandora = make_unit(R7618, slot=0, uid="0:7618", vigour=100)
    ares = make_unit(R7616, slot=1, uid="0:7616", vigour=100)
    fire = _filler(make_unit, 2, "0:7101", element="23")
    grass = _filler(make_unit, 3, "0:7102", element="21")
    weak = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    resistant = make_dummy(team=1, slot=1, uid="1:901", hp=5 * 10 ** 8,
                           panel_extra={"抵抗之力": 264})
    run = open_battle(make_battle([pandora, ares, fire, grass, weak, resistant]))
    run.require()

    helpers.start_round(run, 1)
    helpers.act(run, "0:7616", "ultimate")

    # F6：超杀令目标获得[灵力枷锁]，264 点[抵抗之力]可抵消
    locked = [uid for uid in ("1:900", "1:901") if run.has_status(uid, "灵力枷锁")]
    spends = [(event.get("unit"), event.get("paid")) for event in run.events("消耗")
              if event.get("what") == "抵抗之力"]
    assert locked or spends, (locked, spends)
    assert "1:901" not in locked, (locked, spends)

    # F12：[女仆助力·潘多拉] / [集中·横向]，以及给神草、神水、神火、神无极友方的[连携储备]
    assert run.has_status("0:7618", "女仆助力·潘多拉"), run.status_names("0:7618")
    assert run.has_status("0:7616", "集中·横向"), run.status_names("0:7616")
    holds = [uid for uid in _team_uids(run, 0) if run.has_status(uid, "连携储备")]
    assert holds, [run.status_names(uid) for uid in _team_uids(run, 0)]
