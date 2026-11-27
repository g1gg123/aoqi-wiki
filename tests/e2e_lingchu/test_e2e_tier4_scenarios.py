# -*- coding: utf-8 -*-
"""灵初机制 E2E：Tier 4 全流程场景（11 条 5v5 / CLI 验收）。

每条场景都是一场（或一组）真实对局：双方 5 个单位，单位按官方离线资源装配，
对局交给真实 aoqi_sim 引擎跑完；只有 CLI 场景在子进程里调用 battle_sim_main.py。

并行开发期间未实现的机制以 AssertionError 失败；本文件的辅助函数把构造与引擎异常
统一折算成 AssertionError，不会出现 TypeError / KeyError / AttributeError / InputError
之类的错误级失败。
"""
import json
import os
import subprocess
import sys

from aoqi_sim import inputs
from aoqi_sim.status import Status

from tests.e2e_lingchu import helpers

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 本文件用到的官方编号
R6521, R6561, R6603 = 6521, 6561, 6603
R6686, R6641, R6621 = 6686, 6641, 6621
R7580, R7573, R6986, R7666, R7261 = 7580, 7573, 6986, 7666, 7261
R7684, R7618, R7616 = 7684, 7618, 7616
R7688, R7690, R7692 = 7688, 7690, 7692
R7698, R7700, R6761, R7210, R7257 = 7698, 7700, 6761, 7210, 7257
R7686, R6799, R6847 = 7686, 6799, 6847
FILLER = 7150
ENEMY_RACES = (7688, 7692, 7690, 7684, 7666)      # 敌方常见灵初阵容（真实精灵）
MAX_ROUNDS = 3

ELEMENT_WHITE = 507395
ELEMENT_QIAN = 507516
ELEMENT_LUCIFER = 507549
ELEMENT_KALA = 507688
ELEMENT_NUOYA = 507692
ENABLE_YUANHUANG = 506861
ENABLE_NAIFEI = 507096

HERO_STARS = 307225
HERO_INCOMING = 307616
HERO_SWORD = 307690
HERO_MIRROR = 307686
HERO_IMMUNE = 306996
HERO_ORBS = 306840
HERO_SAME = 307342
HERO_ATTR = 306853

# ---------------------------------------------------------------- 本地小工具


def _engine(fn, *args, **kwargs):
    """调用引擎公开方法；异常（战斗结束除外）折算成 AssertionError。"""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:                                  # noqa: BLE001 - 未实现也算断言失败
        if type(exc).__name__ == "_BattleOver":
            return None
        raise AssertionError("引擎调用失败：%s: %s" % (type(exc).__name__, exc))


def _team_uids(run, team):
    return [unit.uid for unit in helpers.team_units(run, team)]


def _filler(make_unit, slot, uid, element="27", hp=10 ** 7, magic=False, vigour=0,
            job=None, sex=None):
    """中性填充单位；job / sex 都是输入格式允许的字段，用来隔离职业、性别类条件。"""
    unit = make_unit(FILLER, slot=slot, uid=uid, element=element, hp=hp, magic=magic,
                     vigour=vigour)
    if job is not None:
        unit["job"] = job
    if sex is not None:
        unit["sex"] = sex
    return unit


def _carry_partner(src, race):
    """官方携带关系里的真实契约伙伴（缺行时退回真实精灵 7150）。"""
    partner_race, kind = helpers.carry_partner(src, race)
    if partner_race is None:
        return FILLER, "契约"
    return partner_race, kind


def _attach_contract(src, make_unit, owner, slot, hp=10 ** 7):
    """按官方携带类型给 owner 挂契约精灵，返回伙伴单位。"""
    partner_race, kind = _carry_partner(src, owner["race_id"])
    partner = make_unit(partner_race, slot=slot, team=owner["team"],
                        uid="%s:c" % owner["uid"], hp=hp)
    inputs.attach_carry(src, owner, partner, kind)
    return partner


def _enemies(make_dummy, count=5, hp=5 * 10 ** 8, prefix="1"):
    """敌方木桩（受控面板，保证 5v5 单位数）。"""
    return [make_dummy(team=1, slot=index, uid="%s:%d" % (prefix, 900 + index), hp=hp)
            for index in range(count)]


def _enemy_spirits(make_unit, hp=10 ** 7):
    """敌方真实精灵阵容（5 只，按 ENEMY_RACES 顺序占 0–4 号格）。"""
    return [make_unit(race, slot=index, uid="1:%d" % race, team=1, hp=hp)
            for index, race in enumerate(ENEMY_RACES)]


def _assert_5v5(run):
    assert len(helpers.team_units(run, 0)) >= 5, [u.uid for u in helpers.team_units(run, 0)]
    assert len(helpers.team_units(run, 1)) >= 5, [u.uid for u in helpers.team_units(run, 1)]


def _assert_finished(run, rounds=None):
    assert run.ok, run.error
    assert run.winner() in (0, 1), run.winner()
    assert run.result is not None
    if rounds is not None:
        assert run.result.get("rounds") <= rounds, run.result.get("rounds")
    assert run.types().get("伤害"), run.types()


def _hero_granter(src, skill_id, exclude=()):
    excluded = set(int(race) for race in exclude)
    for race in helpers.hero_granters(src, skill_id):
        if int(race) not in excluded:
            return race
    return None


def _element_setup(make_unit, make_dummy, elements, enemy_count=5, granter=None):
    """团队（4 个指定属性单位 + 1 个中性/授予者单位）与 5 个敌方木桩。"""
    if granter is None:
        team = [make_unit(FILLER, slot=0, uid="0:c00", element="27", hp=10 ** 7)]
    else:
        # 赋能技（506861 元皇 / 507096 奈非利塔）的 params.caster 由 inputs 按**本体 raceId**
        # 在队伍里找授予者填；授予者不在场时开战直接 InputError「缺少参数 caster」⇒ 授予者占 0 号格
        team = [make_unit(granter, slot=0, uid="0:%d" % granter, element="27", hp=10 ** 7)]
    for index, element in enumerate(elements[:4]):
        team.append(_filler(make_unit, 1 + index, "0:e%02d" % index, element=element))
    return team, _enemies(make_dummy, count=enemy_count)


# ---------------------------------------------------------------- 场景 1


def test_t4_s01_contract_summon_burst_team_5v5(
        src, make_unit, make_dummy, make_battle, open_battle, play):
    """场景 1：6521 尼莫妮 + 6561 夏因 + 6603 天蛮王 契约通灵爆发队（F4/F8/F11/F2）。"""
    team = [make_unit(R6521, slot=0, uid="0:6521", vigour=100, hp=10 ** 7),
            make_unit(R6561, slot=1, uid="0:6561", vigour=100, hp=10 ** 7),
            make_unit(R6603, slot=2, uid="0:6603", vigour=100, hp=10 ** 7)]
    team.append(_attach_contract(src, make_unit, team[1], 3))
    team.append(_attach_contract(src, make_unit, team[2], 4))
    battle = make_battle(team + _enemies(make_dummy), max_rounds=MAX_ROUNDS)

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    owners = {(unit.spec.get("relation") or {}).get("owner")
              for unit in helpers.team_units(started, 0)
              if (unit.spec.get("relation") or {}).get("owner")}
    assert owners == {"0:6561", "0:6603"}, owners
    # F4：6603 带契约 → [坚固防御·400]；F8：6561 的契约拿到[受伤降低·30%]
    assert started.has_status("0:6603", "坚固防御"), started.status_names("0:6603")
    assert started.has_status("0:6561:c", "受伤降低"), started.status_names("0:6561:c")

    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)
    types = run.types()
    # 契约召唤 / 增益 / 通灵 / 治疗 / 扣魂 都应有日志
    for kind in ("伤害", "状态", "回血", "通灵", "阵营资源"):
        assert types.get(kind), (kind, types)
    assert any(event.get("type") == "回血" for event in run.events()), run.types()
    assert run.soul(0) >= 0 and run.soul(1) >= 0, (run.soul(0), run.soul(1))


# ---------------------------------------------------------------- 场景 2


def test_t4_s02_clone_summon_stronghold_5v5(
        make_unit, make_dummy, make_battle, open_battle, play):
    """场景 2：7666 龙尊 + 7686 梵天 分身召唤阵地战（F16/F6/F9）。"""
    team = [make_unit(R7666, slot=0, uid="0:7666", vigour=100, crit=0.5, power=900000),
            make_unit(R7690, slot=1, uid="0:7690", vigour=100, crit=0.5),
            make_unit(FILLER, slot=2, uid="0:7102", hp=10 ** 7),
            make_unit(R7686, slot=4, uid="0:7686", vigour=100),
            make_unit(FILLER, slot=5, uid="0:7105", hp=10 ** 7)]
    enemies = [make_unit(race, slot=index, uid="1:%d" % race, team=1, hp=10 ** 7)
               for index, race in enumerate((7688, 7692, 7690, 7684))]
    enemies.append(make_unit(R6847, slot=4, uid="1:6847", team=1, vigour=100, hp=10 ** 7))
    battle = make_battle(team + enemies, max_rounds=MAX_ROUNDS)

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    # F9：7690 超杀治疗同纵列（0–2 号格）生命最低的 2 位
    helpers.start_round(started, 1)
    low = started.unit("0:7102")
    low.hp = low.max_hp // 5
    before = low.hp
    helpers.act(started, "0:7690", "ultimate")
    assert low.hp > before, (before, low.hp)

    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)
    assert run.types().get("状态"), run.types()

    # F16：7666 有[龙尊权能] → 下 2 个空位（3、6 号格）放分身；7686 再放 1 个
    clones = [unit for unit in helpers.team_units(started, 0)
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert len(clones) >= 2, [unit.uid for unit in clones]
    assert "0:7666" not in [unit.uid for unit in clones]
    blade = [uid for uid in ["0:7666"] + [unit.uid for unit in clones]
             if started.has_status(uid, "王者之刃")]
    assert "0:7666" in blade, blade
    hidden = [uid for uid in ["0:7666"] + [unit.uid for unit in clones]
              if started.has_status(uid, "隐身")]
    assert len(hidden) == 1, hidden


# ---------------------------------------------------------------- 场景 3


def test_t4_s03_pvp_justice_arena_team_5v5(
        src, make_unit, make_dummy, make_battle, open_battle, play):
    """场景 3：7684 正义竞技场（pvp）+ 7618 潘多拉 & 7616 阿瑞斯（F12/F13/F18）。"""
    team = [make_unit(R7684, slot=0, uid="0:7684", vigour=100, hp=10 ** 7),
            make_unit(R7618, slot=1, uid="0:7618", vigour=100, hp=10 ** 7),
            make_unit(R7616, slot=2, uid="0:7616", vigour=100, hp=10 ** 7),
            _filler(make_unit, 3, "0:7103", element="21"),
            _filler(make_unit, 4, "0:7104", element="23")]
    battle = make_battle(team + _enemy_spirits(make_unit), pvp=True, max_rounds=MAX_ROUNDS)

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    # F13：PvP 下[竞技专精] + 3 次[正义天平] + 生命上限提升 200%
    assert started.has_status("0:7684", "竞技专精"), started.status_names("0:7684")
    assert started.stacks("0:7684", "正义天平") == 3, started.status_names("0:7684")
    assert started.max_hp("0:7684") >= 3 * 10 ** 7, started.max_hp("0:7684")
    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)

    # F12：[女仆助力·潘多拉] 双方各一份，阿瑞斯另得[集中·横向]
    for uid in ("0:7618", "0:7616"):
        assert started.has_status(uid, "女仆助力·潘多拉"), (uid, started.status_names(uid))
    assert started.has_status("0:7616", "集中·横向"), started.status_names("0:7616")


# ---------------------------------------------------------------- 场景 4


def test_t4_s04_soul_drain_counter_team_5v5(
        src, make_unit, make_dummy, make_battle, open_battle, play):
    """场景 4：7688 卡拉 + 7692 诺雅 + 7690 果宝战神 扣魂反制与回复队（F9/F14/F15/F19）。"""
    team = [make_unit(R7688, slot=0, uid="0:7688", vigour=100, hp=10 ** 7),
            make_unit(R7692, slot=1, uid="0:7692", vigour=100, hp=10 ** 7),
            make_unit(R7690, slot=2, uid="0:7690", vigour=100, crit=0.5),
            _filler(make_unit, 3, "0:7103", element="28"),
            _filler(make_unit, 4, "0:7104", element="28")]
    battle = make_battle(team + _enemies(make_dummy), max_rounds=MAX_ROUNDS)
    helpers.set_soul(battle, 1, 14, cap=14)
    errors = []
    helpers.attach_element_skill(src, battle, ELEMENT_NUOYA, target_uid="0:7104", errors=errors)

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    # F14：7688 开战 1 次[死亡复生·50%]；整场照常跑完
    assert started.stacks("0:7688", "死亡复生") == 1, started.status_names("0:7688")
    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)

    # F19：507692 的「2」——神幻精灵获得[元素活化]与[幻月绽星]
    for uid in ("0:7688", "0:7692", "0:7103", "0:7104"):
        assert started.has_status(uid, "元素活化"), (uid, started.status_names(uid))
    assert started.has_status("0:7104", "幻月绽星"), started.status_names("0:7104")

    # F15：7692 出手后降敌阵 2 点通灵之魂
    helpers.start_round(started, 1)
    helpers.act(started, "0:7692", "normal")
    assert started.soul(1) == 12, started.soul(1)


# ---------------------------------------------------------------- 场景 5


def test_t4_s05_new_spirits_20261120_5v5(
        make_unit, make_dummy, make_battle, open_battle, play):
    """场景 5：7698 魔霸天王 + 7700 修诺 20261120 新精灵对抗赛（F10/F17）。"""
    team = [make_unit(R7698, slot=0, uid="0:7698", vigour=100),
            make_unit(R7700, slot=1, uid="0:7700", vigour=100),
            make_unit(R6761, slot=2, uid="0:6761", vigour=0, hp=10 ** 7),
            make_unit(R7210, slot=3, uid="0:7210", vigour=0, hp=10 ** 7),
            make_unit(R7257, slot=4, uid="0:7257", vigour=100)]
    natives = [make_unit(race, slot=index, uid="1:%d" % race, team=1, hp=10 ** 7)
               for index, race in enumerate(ENEMY_RACES)]
    battle = make_battle(team + natives, max_rounds=MAX_ROUNDS)

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    # F10：6761 开战自身 200% 基础生命灵盾；7210 给敌阵同横排 2 次[幻奏迷心]
    assert started.shield("0:6761") > 0, started.shield("0:6761")
    stacks = sum(status.stacks for uid in _team_uids(started, 1)
                 for status in started.engine.statuses.all(uid)
                 if status.name.startswith("幻奏迷心"))
    assert stacks >= 2, stacks

    helpers.start_round(started, 1)
    helpers.act(started, "0:7698", "ultimate")     # [爆浆魔能]
    assert started.has_status("0:7698", "爆浆魔能"), started.status_names("0:7698")
    helpers.act(started, "0:7257", "ultimate")     # [断业标记] + [龙威断业]
    assert any(name.startswith("龙威断业") for name in started.status_names("0:7257")), \
        started.status_names("0:7257")

    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)

    # F17：7700 超杀的[广域打击] / [无视格挡]（按第 1 纵列判定）
    helpers.act(started, "0:7700", "ultimate")
    # 官方 207700：[无视格挡]/[广域打击·1] 都「持续 1 次（完整）出手」⇒ act 返回时已到期；
    # 按状态**事件**断言（与 tier1 的 test_f17_t1_xiunuo_column_switch 同形），不断言存活状态
    granted = [event.get("name") for event in started.events("状态")
               if event.get("unit") == "0:7700"]
    assert "广域打击" in granted or "无视格挡" in granted, granted


# ---------------------------------------------------------------- 场景 6


def test_t4_s06_almighty_two_forms_5v5(
        src, make_unit, make_dummy, make_battle, open_battle, play):
    """场景 6：7580 Almighty 双形态通灵大战（F2/F18/F20）。"""
    owner = make_unit(R7580, slot=0, uid="0:7580", hp=10 ** 7, vigour=100, magic=True,
                      power=9000)
    contract = make_unit(R7573, slot=None, uid="0:7573", hp=10 ** 7, magic=True, power=500)
    inputs.attach_carry(src, owner, contract, "天觉召唤")
    owner["summon"] = contract
    team = [owner,
            make_unit(R6986, slot=1, uid="0:6986", hp=10 ** 7, power=8000),
            make_unit(R7666, slot=2, uid="0:7666", hp=10 ** 7, power=1000, crit=0.5),
            make_unit(R7261, slot=3, uid="0:7261", hp=10 ** 7, power=500),
            make_unit(R7686, slot=4, uid="0:7686", hp=10 ** 7, power=400)]
    enemy = [make_unit(race, slot=index, uid="1:%d" % race, team=1, hp=10 ** 7)
             for index, race in enumerate((7688, 7692, 7690, 7684))]
    enemy.append(make_unit(R6847, slot=4, uid="1:6847", team=1, vigour=100, hp=10 ** 7))
    battle = make_battle(team + enemy, max_rounds=MAX_ROUNDS)

    # F20：英雄技的属性效果按官方原文解析（50000 属性、25% 增伤、20% 减伤）
    hero_errors = []
    info = helpers.set_hero(battle, 0, HERO_ATTR, src, errors=hero_errors)
    assert info is not None, hero_errors
    entry = inputs.hero_entry(src, HERO_ATTR) or {}
    assert entry.get("stats") == 50000 and entry.get("hp") == 50000, entry
    assert abs((entry.get("damage_up") or 0) - 0.25) < 1e-9, entry
    assert abs((entry.get("damage_taken_down") or 0) - 0.2) < 1e-9, entry
    assert battle["heroes"]["0"].get("skill_id") == HERO_ATTR, battle["heroes"]["0"]

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    # F2/F18：[龙尊权能] 只给极限战斗力前 2；7580 第 2 回合化身龙形态
    holders = [uid for uid in _team_uids(started, 0) if started.has_status(uid, "龙尊权能")]
    assert holders == ["0:7580", "0:6986"], holders
    summons = [unit for unit in helpers.team_units(started, 0)
               if (unit.spec.get("relation") or {}).get("kind") == "天觉契约"]
    assert len(summons) == 1, [unit.uid for unit in summons]
    helpers.start_round(started, 2)
    assert started.has_status("0:7580", "龙形态"), started.status_names("0:7580")
    assert started.has_status("0:7580", "抢占先机"), started.status_names("0:7580")

    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)


# ---------------------------------------------------------------- 场景 7


def test_t4_s07_front_row_break_and_soul_5v5(
        src, make_unit, make_dummy, make_battle, open_battle, play):
    """场景 7：6686 菲娜娜 + 6641 我自不动 + 6621 熊猫 前排破防蓄魂战（F1/F5/F7/F20）。"""
    granter = _hero_granter(src, HERO_ATTR, exclude=(R6686, R6641, R6621))
    assert granter is not None, "官方图鉴没有 %d 的授予者" % HERO_ATTR
    team = [make_unit(R6686, slot=0, uid="0:6686", vigour=100, magic=True),
            make_unit(R6641, slot=1, uid="0:6641", vigour=100),
            make_unit(R6621, slot=2, uid="0:6621", vigour=100),
            make_unit(granter, slot=3, uid="0:%d" % granter, hp=10 ** 7),
            _filler(make_unit, 4, "0:7104", element="25")]
    # 「各横排最靠前的敌人」按仓库统一坐标 = 同 slot % 3（rules/target.py 的 row_of）；
    # 五个木桩要覆盖 x ∈ {0, 1, 2} 三个横排，否则 6686 超杀只打得到 2 个横排（Phase 4 P0-2）
    enemies = [make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=10 ** 9)
               for slot in (0, 1, 2, 3, 4)]
    battle = make_battle(team + enemies, max_rounds=MAX_ROUNDS)
    helpers.set_soul(battle, 1, 9, cap=14)
    hero_errors = []
    helpers.set_hero(battle, 0, HERO_ATTR, src, errors=hero_errors)

    started = open_battle(battle)
    started.require()
    _assert_5v5(started)
    # F7：6621 开战 60% 基础生命灵盾
    assert started.shield("0:6621") == int(0.6 * helpers.DEFAULT_HP), started.shield("0:6621")

    helpers.start_round(started, 1)
    # F5：6641 完整出手后吸 3 点魂
    souls = (started.soul(0), started.soul(1))
    helpers.act(started, "0:6641", "normal")
    assert (started.soul(0), started.soul(1)) == (souls[0] + 3, souls[1] - 3), \
        (souls, (started.soul(0), started.soul(1)))

    run = play(battle)
    _assert_finished(run, rounds=MAX_ROUNDS)

    # F1：6686 超杀打各横排首位，3 个横排各 300%
    helpers.act(started, "0:6686", "ultimate")
    hits = started.damages(actor="0:6686")
    assert len(hits) == 3, hits
    assert len({hit["target"] for hit in hits}) == 3, hits


# ---------------------------------------------------------------- 场景 8


def test_t4_s08_element_and_enable_all_stars(
        src, make_unit, make_dummy, make_battle, open_battle):
    """场景 8：元素技 / 赋能技全明星对抗（507395 白起 / 507516 乾坤 / 507549 路西法 /
    507688 卡拉 / 507692 诺雅 / 506861 元皇 / 507096 奈非利塔），F19/F14/F15。"""
    cases = (
        (ELEMENT_WHITE, ("25", "25", "25", "25"), "0:e00", ("元素活化",), None),
        (ELEMENT_QIAN, ("26", "26", "26", "26"), "0:e00", ("元素活化", "免疫"), None),
        (ELEMENT_LUCIFER, ("23", "23", "23", "23"), "0:e00", ("元素活化",), None),
        (ELEMENT_KALA, ("28", "28", "28", "21"), "0:e03", None, "28"),
        (ELEMENT_NUOYA, ("21", "21", "21", "21"), "0:e00",
         ("元素活化", "幻月绽星"), "28"),
        (ENABLE_YUANHUANG, ("25", "25", "25", "25"), "0:e01", ("元皇之力",), None),
        (ENABLE_NAIFEI, ("26", "26", "26", "26"), "0:e01", ("意驭虚形",), None),
    )
    problems = []
    for skill_id, elements, target_uid, statuses, element_after in cases:
        try:
            granter = {ENABLE_YUANHUANG: 6861, ENABLE_NAIFEI: 7096}.get(skill_id)
            team, enemies = _element_setup(make_unit, make_dummy, elements, granter=granter)
            battle = make_battle(team + enemies, max_rounds=MAX_ROUNDS)
            errors = []
            helpers.attach_element_skill(src, battle, skill_id, target_uid=target_uid,
                                         errors=errors)
            run = open_battle(battle)
            run.require()
            _assert_5v5(run)
            if element_after is not None:
                assert run.unit(target_uid).element == element_after, \
                    (target_uid, run.unit(target_uid).element)
            for name in statuses or ():
                holds = [uid for uid in _team_uids(run, 0) if run.has_status(uid, name)]
                assert holds, (name, [run.status_names(uid) for uid in _team_uids(run, 0)])
            # 白起的 25% 基础生命灵盾也要一起结算
            if skill_id == ELEMENT_WHITE:
                shielded = [uid for uid in _team_uids(run, 0) if run.shield(uid) > 0]
                assert shielded, [run.shield(uid) for uid in _team_uids(run, 0)]
        except AssertionError as exc:
            problems.append("元能技 %d：%s" % (skill_id, exc))
    assert problems == [], problems


# ---------------------------------------------------------------- 场景 9


def test_t4_s09_complex_hero_skills_cross_5v5(
        src, make_unit, make_dummy, make_battle, open_battle, play):
    """场景 9：批二 7 项复杂英雄技机制交叉（306840/306996/307225/307342/307616/307686/307690）。"""
    heroes_list = (HERO_ORBS, HERO_IMMUNE, HERO_STARS, HERO_SAME, HERO_INCOMING, HERO_MIRROR,
                   HERO_SWORD)
    # 每个英雄技一场 5v5：授予者 + 4 位按条件配好的单位；敌方为受控木桩
    plans = {
        # 官方 306840「己阵使用神攻精灵≥3 位**且基础职业≥3 种**」⇒ 职业必须凑满 3 种
        HERO_ORBS: (("25", "28", "23", "27"), (22, 22, 23, 24), "时渊之力"),
        HERO_IMMUNE: (("26", "26", "27", "27"), (32, 32, 32, 32), "战意激增"),
        HERO_STARS: (("28", "28", "28", "28"), (21, 21, 21, 31), "群星闪避"),
        HERO_SAME: (("27", "27", "27", "25"), (22, 22, 22, 24), "同寂印记"),
        HERO_INCOMING: (("21", "23", "27", "27"), (22, 22, 23, 24), "伤害提升"),
        # 官方 307686 只产出「敌阵相同站位[灵力枷锁]」或「降低敌阵 4 点通灵之魂」，没有[免疫]
        HERO_MIRROR: (("28", "28", "27", "27"), (22, 22, 23, 24), "灵力枷锁"),
        HERO_SWORD: (("28", "25", "23", "27"), (22, 22, 23, 24), "果宝七星剑"),
    }
    problems = []
    for skill_id in heroes_list:
        elements, jobs, status_name = plans[skill_id]
        try:
            granter = _hero_granter(src, skill_id)
            assert granter is not None, "官方图鉴没有 %d 的授予者" % skill_id
            team = [make_unit(granter, slot=0, uid="0:%d" % granter, hp=10 ** 7,
                              magic=True, vigour=100)]
            for index, (element, job) in enumerate(zip(elements, jobs)):
                team.append(_filler(make_unit, 1 + index, "0:71%02d" % index,
                                    element=element, job=job, magic=True))
            battle = make_battle(team + _enemies(make_dummy, hp=10 ** 9),
                                 max_rounds=MAX_ROUNDS)
            hero_errors = []
            info = helpers.set_hero(battle, 0, skill_id, src, errors=hero_errors)
            assert info is not None, hero_errors
            if info.get("active") is False:
                raise AssertionError("英雄技 %d 未生效：%s" % (skill_id, info.get("reason")))

            run = open_battle(battle)
            run.require()
            _assert_5v5(run)
            helpers.start_round(run, 1)
            if status_name == "伤害提升":
                # 307616：己阵累计受到 2000% 倍率伤害
                for _ in range(4):
                    helpers.hit(run, "1:900", "0:7100", value=10 ** 6, multiplier=5.0)
            elif status_name == "战意激增":
                # 306996 只统计**被[免疫]吃掉**的攻击倍率（2026-11-24 M4/M5「免疫触发后」口径，
                # plugins/hero/306996-流光一刹.json）：未被免疫吃掉的命中不再累计
                for _ in range(4):
                    _engine(run.engine.add_status, "0:7100",
                            Status("免疫", "E2E", charges=1), "E2E")
                    helpers.hit(run, "1:900", "0:7100", value=10 ** 6, multiplier=5.0)
            elif status_name in ("果宝七星剑", "灵力枷锁"):
                # 307690 / 307686 都以「己阵精灵恢复生命」计数（3 次）：满血 heal 不触发「回血后」⇒ 先压血
                for _ in range(3):
                    holder = run.unit("0:7100")
                    holder.hp = max(1, holder.max_hp - 1000)
                    _engine(run.engine.heal, "0:7100", 1000, "E2E")
            if status_name == "灵力枷锁":
                # 官方 307686 的产出是「敌阵相同站位[灵力枷锁]」或「降低敌阵 4 点通灵之魂」
                mirrored = [uid for uid in _team_uids(run, 1) if run.has_status(uid, "灵力枷锁")]
                assert mirrored or run.soul(1) <= 4, (mirrored, run.soul(1))
            else:
                holds = [uid for uid in _team_uids(run, 0) if run.has_status(uid, status_name)]
                assert holds, (status_name, [run.status_names(uid) for uid in _team_uids(run, 0)])

            finished = play(battle)
            _assert_finished(finished, rounds=MAX_ROUNDS)
        except AssertionError as exc:
            problems.append("英雄技 %d：%s" % (skill_id, exc))
    assert problems == [], problems


# ---------------------------------------------------------------- 场景 10


def test_t4_s10_extreme_fifteen_round_attrition(
        src, make_unit, make_dummy, make_battle, play):
    """场景 10：极限 15 回合拉锯战（复活/治疗/护盾/分身/扣魂防死锁，F4/F6/F8/F16/F21）。"""
    healers = [make_unit(R6561, slot=0, uid="0:6561", vigour=100, hp=10 ** 7),
               make_unit(R7690, slot=1, uid="0:7690", vigour=100, crit=0.5, hp=10 ** 7),
               make_unit(R6799, slot=2, uid="0:6799", vigour=100, hp=10 ** 7),
               make_unit(R7688, slot=3, uid="0:7688", vigour=100, hp=10 ** 7)]
    healers.append(_attach_contract(src, make_unit, healers[0], 4))
    walls = [make_unit(R7688, slot=0, uid="1:7688", team=1, vigour=100, hp=10 ** 7),
             make_unit(R7692, slot=1, uid="1:7692", team=1, vigour=100, hp=10 ** 7),
             make_unit(R7690, slot=2, uid="1:7690", team=1, vigour=100, crit=0.5, hp=10 ** 7),
             make_unit(R6561, slot=3, uid="1:6561", team=1, vigour=100, hp=10 ** 7)]
    walls.append(_attach_contract(src, make_unit, walls[3], 4))
    battle = make_battle(healers + walls, max_rounds=15, seed=7)
    helpers.set_soul(battle, 0, 14, cap=14)
    helpers.set_soul(battle, 1, 14, cap=14)

    run = play(battle)
    assert run.ok, run.error
    _assert_5v5(run)
    assert run.winner() in (0, 1), run.winner()
    result = run.result or {}
    # 干净终止：不超过回合上限，事件数远低于引擎 20000 上限，且写出结束事件
    assert result.get("rounds") <= 15, result.get("rounds")
    assert len(result.get("log") or []) < 20000, len(result.get("log") or [])
    assert run.events("结束") or run.events("战斗结束"), run.types()
    # 不变量：没有负生命 / 负气势 / 非法存活标记（helpers.assert_battle_invariants 已跑过）
    for uid, final in (result.get("final") or {}).items():
        assert 0 <= final.get("hp", 0) <= final.get("max_hp", 0), (uid, final)
        assert final.get("shield", 0) >= 0, (uid, final)


# ---------------------------------------------------------------- 场景 11


def test_t4_s11_cli_coverage_offline_end_to_end(tmp_path):
    """场景 11：子进程跑 battle_sim_main.py coverage --lingchu --offline-cache（F3/F10/F18）。

    子进程里先把 socket 打断：只要有人试图联网就直接 OSError，退出码就不会是 0。
    """
    wrapper = (
        "import sys\n"
        "from battle_sim_main import main\n"      # 先让 requests/ssl 正常导入
        "import socket\n"
        "def boom(*args, **kwargs):\n"
        "    raise OSError('E2E: offline mode forbids network')\n"
        "socket.socket = boom\n"
        "socket.create_connection = boom\n"
        "sys.exit(main(sys.argv[1:]))\n"
    )
    argv = [sys.executable, "-c", wrapper, "coverage", "--lingchu", helpers.LINGCHU_JSON,
            "--offline-cache", "--cache", helpers.CACHE_DIR, "--out", str(tmp_path)]
    try:
        proc = subprocess.run(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=600)
    except Exception as exc:                                  # noqa: BLE001 - 折算成断言失败
        raise AssertionError("子进程调用失败：%s: %s" % (type(exc).__name__, exc))
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 0, (proc.returncode, stdout[-1500:], stderr[-3000:])
    assert "离线读取" in stdout, stdout[-2000:]

    json_path = tmp_path / "lingchu-status.json"
    txt_path = tmp_path / "lingchu-status.txt"
    assert json_path.exists() and txt_path.exists(), os.listdir(str(tmp_path))
    report = json.loads(json_path.read_bytes().decode("utf-8"))
    text = txt_path.read_bytes().decode("utf-8")

    # schema：count / states / spirits / clause_patterns / entries
    for key in ("count", "states", "spirits", "clause_patterns", "entries"):
        assert key in report, sorted(report)
    assert isinstance(report["spirits"], list) and report["count"] == len(report["spirits"]), \
        (report.get("count"), len(report.get("spirits") or []))
    states = report["states"]
    assert set(states) == {"已覆盖", "部分", "未建模"}, states
    assert sum(states.values()) == report["count"], states
    for spirit in report["spirits"]:
        for key in ("race_id", "name", "state", "clauses", "entries", "handler_unaudited"):
            assert key in spirit, (spirit.get("race_id"), key)

    # 零未审计处理器
    assert not report.get("handler_unaudited"), report.get("handler_unaudited")
    for race in (6567, 6984, 7560):
        row = next((item for item in report["spirits"] if int(item["race_id"]) == race), None)
        assert row is not None, "灵初表缺少 race%d" % race
        assert row.get("handler_unaudited") == [], (race, row.get("handler_unaudited"))

    # 7580 的 almighty 四段全部已支持
    almighty = report.get("almighty") or []
    row = next((item for item in almighty if int(item["race_id"]) == 7580), None)
    assert row is not None, [item.get("race_id") for item in almighty]
    keys = [item.get("key") for item in row["items"]]
    assert keys == ["hero", "summon", "psychic", "form"], keys
    assert all(item.get("supported") for item in row["items"]), row["items"]
    assert "龙尊专属技能" in text, text[-2000:]
    # 文本里只有栏目表头「处理器覆盖未审计」，没有任何一行「未审计：…」明细
    assert "未审计：" not in text, text[-2000:]
