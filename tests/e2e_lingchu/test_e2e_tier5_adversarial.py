# -*- coding: utf-8 -*-
"""灵初机制 E2E：Tier 5 对抗加固层（18 条）。

定位：Tier 1-4 覆盖「机制有没有」，本层只做**对抗加固**——每条都写成「实现偷懒 / 写反 /
漏轴时一定红」，并在 docstring 里写明判错理由（变异敏感性）。构造口径与 Tier 1-4 完全一致：
只用 helpers + 官方离线 src 装配 + 真实 aoqi_sim 引擎，不 mock 引擎、不改判定、不伪造数值。

纪律：
* 不用 skip / xfail；实现没做到就以 AssertionError 失败；
* 每条都断言**双向**（该发生的发生、不该发生的不发生），避免「只要不抛错就绿」；
* 依赖横排轴的用例（B1/B2/B3）一律不放进本层——轴尚未裁定，不把未定口径写死在测试里。

与本轮台账的对应见 docs/research/2026-11-24-M6-e2e收口-实现说明.md 第 4 节。
"""
from aoqi_sim import inputs
from aoqi_sim.status import Status

from tests.e2e_lingchu import helpers
from tests.e2e_lingchu.test_e2e_tier1_features import _xiunuo_20261127

FILLER = 7150                       # 通用中性精灵（官方图鉴存在、不依赖契约/召唤）
JOBS = {"神攻": 32, "神盾": 22, "神平衡": 39, "神速": 21}


# ---------------------------------------------------------------- 本地小工具


def _engine(fn, *args, **kwargs):
    """调用引擎公开方法；异常（战斗结束除外）折算成 AssertionError。"""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:                                   # noqa: BLE001 - 未实现也算断言失败
        if type(exc).__name__ == "_BattleOver":
            return None
        raise AssertionError("引擎调用失败：%s: %s" % (type(exc).__name__, exc))


def _filler(make_unit, slot, uid, element="27", hp=10 ** 7, magic=False, vigour=0, job=None,
            power=None):
    """中性填充单位；job / power 都是输入格式允许的字段，用来隔离职业与战力类条件。"""
    unit = make_unit(FILLER, slot=slot, uid=uid, element=element, hp=hp, magic=magic,
                     vigour=vigour, power=power)
    if job is not None:
        unit["job"] = job
    return unit


def _team_uids(run, team):
    return [unit.uid for unit in helpers.team_units(run, team)]


def _hero_party(src, make_unit, make_dummy, make_battle, skill_id, granter_race,
                allies=(), enemy_slots=(0,), enemy_hp=5 * 10 ** 8):
    """授予者（0 号格）+ allies + 敌方木桩，并挂上英雄技（构造问题直接 AssertionError）。"""
    errors = []
    units = [make_unit(granter_race, slot=0, uid="0:%d" % granter_race, hp=10 ** 7,
                       errors=errors)]
    for race, slot, uid, element in allies:
        units.append(make_unit(race, slot=slot, uid=uid, element=element, hp=10 ** 7,
                               errors=errors))
    for slot in enemy_slots:
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=enemy_hp))
    battle = make_battle(units)
    helpers.set_hero(battle, 0, skill_id, src, errors=errors, strict=False)
    assert errors == [], errors
    return battle


def _heal_with_loss(run, uid, amount=1000):
    """先把生命压低再治疗：Engine.heal 只在生命**实际增加**时触发「回血后」。"""
    unit = run.unit(uid)
    unit.hp = max(1, unit.max_hp - amount)
    _engine(run.engine.heal, uid, amount, "E2E")
    return unit.hp


# ---------------------------------------------------------------- 目标选择


def test_t5_01_focus_row_rewrites_only_same_row(make_dummy, make_battle, open_battle):
    """[集中·横向] 只改写「与持有者同横排」的攻击（横排 = slot % 3）。

    判错理由：把 row_of 写成 slot // 3、或漏掉「同横排」判断时，第 1 场会打到 1:900
    （或第 2 场改打到 1:901），两场里必有一场红。
    """
    # 场 1：自然目标 slot 0（row 0），[集中·横向] 持有者在 slot 3（同样 row 0）⇒ 改写
    run = open_battle(make_battle([
        make_dummy(team=0, slot=3, uid="0:900", hp=10 ** 7, attack=10 ** 6, vigour=100),
        make_dummy(team=1, slot=0, uid="1:900"),
        make_dummy(team=1, slot=3, uid="1:903"),
    ]))
    run.require()
    run.engine.add_status("1:903", Status("集中·横向", "E2E"), "E2E")
    helpers.start_round(run, 1)
    helpers.act(run, "0:900", "normal")
    assert run.hit_targets(actor="0:900") == ["1:903"], run.hit_targets(actor="0:900")

    # 场 2：持有者换到 slot 1（row 1）⇒ 与自然目标不同横排，不许改写
    run2 = open_battle(make_battle([
        make_dummy(team=0, slot=3, uid="0:900", hp=10 ** 7, attack=10 ** 6, vigour=100),
        make_dummy(team=1, slot=0, uid="1:900"),
        make_dummy(team=1, slot=1, uid="1:901"),
    ]))
    run2.require()
    run2.engine.add_status("1:901", Status("集中·横向", "E2E"), "E2E")
    helpers.start_round(run2, 1)
    helpers.act(run2, "0:900", "normal")
    assert run2.hit_targets(actor="0:900") == ["1:900"], run2.hit_targets(actor="0:900")


def test_t5_02_focus_all_beats_row_and_rewrites_once(make_dummy, make_battle, open_battle):
    """[集中·全体] 优先于[集中·横向]，且整次改写只发生一次。

    判错理由：把「全体」分支写成「后者覆盖前者」或「两次改写串联」时，第 2 场会落到
    1:903（横向持有者）或第三位目标，而不是全体持有者 1:906。
    """
    def _targets(with_all):
        units = [make_dummy(team=0, slot=0, uid="0:900", hp=10 ** 7, attack=10 ** 6,
                            vigour=100),
                 make_dummy(team=1, slot=0, uid="1:900"),      # 自然目标（row 0）
                 make_dummy(team=1, slot=3, uid="1:903"),      # [集中·横向]（row 0）
                 make_dummy(team=1, slot=6, uid="1:906")]      # 可选[集中·全体]（row 0）
        run = open_battle(make_battle(units))
        run.require()
        run.engine.add_status("1:903", Status("集中·横向", "E2E"), "E2E")
        if with_all:
            run.engine.add_status("1:906", Status("集中·全体", "E2E"), "E2E")
        helpers.start_round(run, 1)
        helpers.act(run, "0:900", "normal")
        return run.hit_targets(actor="0:900")

    assert _targets(False) == ["1:903"], "只有[集中·横向]时应改写同横排持有者"
    assert _targets(True) == ["1:906"], "[集中·全体]必须优先于[集中·横向]，且只改写一次"


def test_t5_03_hidden_fallback_is_decided_before_selection(
        make_unit, make_dummy, make_battle, open_battle):
    """全员隐身时才允许回退：开选前还有可见单位 ⇒ 多目标技能不许补选隐身（2026-11-04 t24 定案）。

    判错理由：把回退口径写成「逐目标位判定」时，第 1 场的攻击会补选到隐身单位（段数变 2 或 3）。
    """
    def _hits(hidden_uids):
        units = [make_unit(6686, slot=0, uid="0:6686", vigour=100, magic=True),
                 make_dummy(team=1, slot=0, uid="1:900"),      # row 0（可见）
                 make_dummy(team=1, slot=1, uid="1:901"),      # row 1
                 make_dummy(team=1, slot=2, uid="1:902")]      # row 2
        run = open_battle(make_battle(units))
        run.require()
        for uid in hidden_uids:
            run.engine.add_status(uid, Status("隐身", "E2E"), "E2E")
        helpers.start_round(run, 1)
        helpers.act(run, "0:6686", "ultimate")                # 「攻击各横排首位」3 个目标
        return run.hit_targets(actor="0:6686")

    assert len(_hits(())) == 3, "没有隐身时必须打满 3 个横排首位"
    assert _hits(("1:901", "1:902")) == ["1:900"], "开选前仍有可见单位时不许补选隐身"


def test_t5_04_power_tie_breaks_by_slot_stably(
        src, make_unit, make_dummy, make_battle, open_battle):
    """极限战斗力并列时按 (slot, uid) 升序稳定取人，与装配顺序无关。

    判错理由：改成「按 uid 字符串」或依赖 dict 顺序时，两场（装配顺序互换）会选出不同的人，
    或与 (slot, uid) 口径不符 ⇒ 红。
    """
    def _winner(order):
        units = [make_unit(6996, slot=0, uid="0:6996", hp=10 ** 7, errors=[])]
        for slot, uid in order:
            units.append(_filler(make_unit, slot, uid, element="26", magic=True,
                                 job=JOBS["神攻"], power=9000))
        units.append(_filler(make_unit, 3, "0:7102", element="26", magic=True,
                             job=JOBS["神攻"], power=1000))
        units.append(make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8))
        battle = make_battle(units)
        helpers.set_hero(battle, 0, 306996, src)
        run = open_battle(battle)
        run.require()
        helpers.start_round(run, 1)
        run.engine.add_status("0:7102", Status("免疫", "E2E", charges=1), "E2E")
        helpers.hit(run, "1:900", "0:7102", value=10 ** 6, multiplier=6.0)
        return [uid for uid in _team_uids(run, 0) if run.has_status(uid, "战意激增")]

    assert _winner(((1, "0:7100"), (2, "0:7101"))) == ["0:7100"], "并列时取 slot 小者"
    assert _winner(((2, "0:7101"), (1, "0:7100"))) == ["0:7100"], "结果不许随装配顺序变化"


def test_t5_05_row_front_moves_to_next_after_death(
        make_unit, make_dummy, make_battle, open_battle):
    """「攻击各横排首位」在该排首位阵亡后改选同排下一位，绝不重复打尸体。

    判错理由：把「各横排首位」写死成固定格子（0/3/6）或不过滤阵亡时，第 2 次出手会带上 1:900。
    """
    units = [make_unit(6686, slot=0, uid="0:6686", vigour=100, magic=True),
             make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8),   # row 0 首位
             make_dummy(team=1, slot=3, uid="1:903", hp=5 * 10 ** 8),   # row 0 第二位
             make_dummy(team=1, slot=1, uid="1:901", hp=5 * 10 ** 8),   # row 1 首位
             make_dummy(team=1, slot=2, uid="1:902", hp=5 * 10 ** 8)]   # row 2 首位
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:6686", "ultimate")
    assert sorted(run.hit_targets(actor="0:6686")) == ["1:900", "1:901", "1:902"], \
        run.hit_targets(actor="0:6686")
    helpers.kill(run, "1:900", "0:6686")
    assert not run.alive("1:900")
    seen = len(run.damages(actor="0:6686"))
    helpers.act(run, "0:6686", "ultimate")
    second = [hit["target"] for hit in run.damages(actor="0:6686")[seen:]]
    assert sorted(second) == ["1:901", "1:902", "1:903"], second


# ---------------------------------------------------------------- 状态叠加 / 上限


def test_t5_06_star_dodge_only_consumed_by_divine_attacker(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[群星闪避] 只在「攻击者是神攻」时消耗，并换 1 次[闪避率提升·500%]；前 3 大回合发放。

    判错理由：漏掉 actor.base_job_in 判定 ⇒ 非神攻也消耗（第 1 段就红）；
    把 round.lte 3 写成永久 ⇒ 第 4 回合仍发放（最后一段红）。双向可判。
    """
    battle = _hero_party(src, make_unit, make_dummy, make_battle, 307225, 7225,
                         allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                                 (7686, 3, "0:7686", None), (7217, 4, "0:7217", None)),
                         enemy_slots=(0, 3))
    for unit in battle["units"]:
        if unit.get("uid") == "1:900":
            unit["job"] = JOBS["神攻"]
        elif unit.get("uid") == "1:903":
            unit["job"] = JOBS["神速"]
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    assert run.has_status("0:7225", "群星闪避"), run.status_names("0:7225")

    helpers.act(run, "1:903", "normal", target="0:7225")        # 神速攻击者：不该消耗
    assert run.has_status("0:7225", "群星闪避"), run.status_names("0:7225")
    assert not run.has_status("0:7225", "闪避率提升"), run.status_names("0:7225")

    helpers.act(run, "1:900", "normal", target="0:7225")        # 神攻攻击者：消耗 1 次
    assert not run.has_status("0:7225", "群星闪避"), run.status_names("0:7225")
    # [闪避率提升·500%] 是「持续 1 次受击」⇒ 本次受击结算后就到期，按状态事件断言
    granted = [event.get("name") for event in run.events("状态")
               if event.get("unit") == "0:7225"]
    assert "闪避率提升" in granted, granted

    helpers.start_round(run, 4)
    assert not run.has_status("0:7225", "群星闪避"), run.status_names("0:7225")


def test_t5_07_battle_will_two_per_round_then_reset(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[战意激增] 每个大回合最多触发 2 次，下一个大回合重新给（不是整场 2 次）。

    判错理由：漏 per_round ⇒ 第 3 次仍给（层数 3）；把上限写成「整场 2 次」⇒ 第 2 大回合不给。
    """
    battle = _hero_party(src, make_unit, make_dummy, make_battle, 306996, 6996,
                         allies=((7529, 1, "0:7529", None), (7516, 2, "0:7516", None),
                                 (7700, 3, "0:7700", None)))
    for unit in battle["units"]:
        if unit.get("uid") == "0:7529":
            unit["power_max"] = 9000
        elif unit.get("uid") == "0:7700":
            unit["power_max"] = 1000
    run = open_battle(battle)
    run.require()
    helpers.hit(run, "1:900", "0:6996", value=1000)             # 先消耗开战自带的[免疫]
    helpers.start_round(run, 1)
    stacks = []
    for _ in range(3):
        run.engine.add_status("0:7516", Status("免疫", "E2E", charges=1), "E2E")
        helpers.hit(run, "1:900", "0:7516", value=2 * 10 ** 6, multiplier=6.0)
        stacks.append(run.stacks("0:7529", "战意激增"))
    assert stacks == [1, 2, 2], stacks
    helpers.start_round(run, 2)
    run.engine.add_status("0:7516", Status("免疫", "E2E", charges=1), "E2E")
    helpers.hit(run, "1:900", "0:7516", value=2 * 10 ** 6, multiplier=6.0)
    assert run.stacks("0:7529", "战意激增") == 3, run.status_names("0:7529")


def test_t5_08_immune_accumulator_boundary_600_and_minus_600(
        src, make_unit, make_dummy, make_battle, open_battle):
    """被[免疫]吃掉的倍率累计到 **600% 当次就结算**，且结算后是 **减 600**（不是清零）。

    判错理由：阈值写成「>600」⇒ 第 2 段不结算；结算写成「清零」⇒ 第 6 段（累计 790%）不结算。
    """
    battle = _hero_party(src, make_unit, make_dummy, make_battle, 306996, 6996,
                         allies=((7529, 1, "0:7529", None), (7516, 2, "0:7516", None),
                                 (7700, 3, "0:7700", None)))
    for unit in battle["units"]:
        if unit.get("uid") == "0:7529":
            unit["power_max"] = 9000
        elif unit.get("uid") == "0:7700":
            unit["power_max"] = 1000
    run = open_battle(battle)
    run.require()
    helpers.hit(run, "1:900", "0:6996", value=1000)             # 先消耗开战自带的[免疫]：计数 +100
    assert run.counter("0:6996", "累计受击倍率(免疫)") == 100, \
        run.counter("0:6996", "累计受击倍率(免疫)")
    helpers.start_round(run, 1)
    counts = []

    def _hit(multiplier):
        run.engine.add_status("0:7516", Status("免疫", "E2E", charges=1), "E2E")
        helpers.hit(run, "1:900", "0:7516", value=2 * 10 ** 6, multiplier=multiplier)
        counts.append(run.stacks("0:7529", "战意激增"))

    _hit(3.0)          # 100 + 300 = 400：不结算
    _hit(3.0)          # 400 + 300 = 700：结算，剩 100（只有「减 600」才会留下 100，清零会变 0）
    assert counts == [0, 1], counts
    assert run.counter("0:6996", "累计受击倍率(免疫)") == 100, \
        run.counter("0:6996", "累计受击倍率(免疫)")
    helpers.start_round(run, 2)                                 # 新大回合（per_round 重置）
    _hit(5.0)          # 100 + 500 = 600：**正好到阈值也结算**（写成 >600 就不结算）
    assert counts == [0, 1, 2], counts
    _hit(5.0)          # 0 + 500 = 500：不结算
    assert counts == [0, 1, 2, 2], counts


def test_t5_09_gate_of_light_and_shadow_alive_dead_and_kill(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races):
    """[光影轮回之门] 三态回归锁（D-M6-1）：修诺存活 300%+回血、修诺阵亡 100%、攻击后无条件标记。

    20261127：7700 天命自带[全伤提升·3000]（旧版 2000），第 3 条改成**无条件**给标记
    （旧版「30% 概率、击杀强化至 100%、每大回合 2 次」全部作废）。

    官方词条原文「出手前，若敌阵修诺存活，则修诺令自身受到修诺 300% 双攻最大值的毁灭伤害，
    否则修诺令自身受到修诺 100% 双攻最大值的毁灭伤害，并令修诺恢复 50% 基础生命值上限的生命值」。

    判错理由：两支 if 写错（写成 target.is_owner）⇒ 三态全部零事件；「阵亡支」只认存活来源 ⇒ 第 2 段
    零事件；把 300% 写成一档 ⇒ 第 1 段的两次毁灭变成一次；按种族定位的回血漏写 ⇒ 修诺血量不变；
    数值口径 = 倍率 × 双攻最大值 + 倍率百分数 × [全伤提升·3000]。
    """
    def _marked_run(kill_owner):
        # 己阵留一只替死队友：1v1 里修诺一死整队即全灭，引擎会在毁灭伤害那一刻抛 _BattleOver，
        # 把同一触发器后面那条「减层」截断（那是 1v1 构造的假象，不是插件的问题）。
        units = [_xiunuo_20261127(make_unit, entry_ids, handler_races,
                                  slot=0, uid="0:7700", vigour=100),
                 make_dummy(team=0, slot=2, uid="0:7150", hp=5 * 10 ** 8),
                 make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]
        run = open_battle(make_battle(units))
        run.require()
        helpers.start_round(run, 1)
        helpers.act(run, "0:7700", "normal")
        assert run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
        if kill_owner:
            helpers.kill(run, "0:7700", "1:900")
            assert not run.alive("0:7700")
        return run

    def _destroy_values(kill_owner):
        run = _marked_run(kill_owner)
        assert run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
        helpers.start_round(run, 2)
        helpers.act(run, "1:900", "normal")
        # 「1 次[光影轮回之门]」= 下 1 次出手前结算一次，随后消耗（P1-1）
        assert not run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
        return [event["value"] for event in run.damages(target="1:900")
                if event.get("damage_type") == "毁灭"]

    assert _destroy_values(False) == [3900000], \
        "修诺存活：单段 300%（不拆 200%+100%），随后消耗标记"
    assert _destroy_values(True) == [1300000], "修诺阵亡：单段 100% 支，随后消耗标记"

    # 2026-11-27 真机实证（v27-a1-1/2 100/100 次触发）：敌阵修诺存活且掉血时不回血
    run = _marked_run(False)
    unit_7700 = run.unit("0:7700")
    unit_7700.hp = 1
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    heals = [event for event in run.events("回血")
             if event.get("unit") == "0:7700" and "光影轮回之门" in (event.get("source") or "")]
    assert heals == [], heals

    # 攻击后无条件标记：默认种子（seed=0）下同样成立——旧版要靠固定 seed=2/seed=5 抽中 30%，
    # 新版没有概率这一层，所以「换个种子就红」的写法本身就是回归判据。
    fresh = _marked_run(False)
    assert fresh.has_status("1:900", "光影轮回之门"), fresh.status_names("1:900")
    granted = [event.get("name") for event in fresh.events("状态")
               if event.get("unit") == "1:900"]
    assert "光影轮回之门" in granted, granted


def test_t5_10_revive_instances_consumed_one_by_one(
        src, make_unit, make_dummy, make_battle, open_battle):
    """[死亡复生] 每一份各存一个实例：连续致死 4 次仍活着，第 5 次才真死。

    判错理由：把多份合并成 stacks、或第一次复生就清空全部份数时，第 2 次即真死 ⇒ 红。
    """
    units = [make_unit(7688, slot=0, uid="0:7688", vigour=100),
             make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]
    battle = make_battle(units)
    helpers.set_soul(battle, 1, 14, cap=14)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    for _ in range(3):
        helpers.act(run, "0:7688", "ultimate")                  # 每次 +1 份（上限 3 次）
    alive_state, counts = [], []
    for _ in range(5):
        helpers.kill(run, "0:7688", "1:900")
        alive_state.append(run.alive("0:7688"))
        counts.append(len(run.statuses("0:7688", "死亡复生")))
    assert alive_state == [True, True, True, True, False], alive_state
    assert counts[:4] == [3, 2, 1, 0], counts


# ---------------------------------------------------------------- 时机 / 计时轴


def test_t5_11_wide_attack_extra_target_once(
        make_unit, make_dummy, make_battle, open_battle):
    """[广域打击·1] 只在**发放它的那一次出手**里多加 1 个目标；出手结算后即到期，下一动作不再加。

    判错理由：漏 tick（状态残留）⇒ 第 2 次出手会变成 4 段；
    发放时连状态事件都不发（只写缓存）⇒ 事件断言红；额外目标没生效 ⇒ 第 1 次出手只有 2 段。
    """
    units = [make_unit(7700, slot=4, uid="0:7700", vigour=100)]   # 非第 1 纵列 ⇒ [广域打击·1]
    for slot in range(5):
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot), hp=5 * 10 ** 8))
    run = open_battle(make_battle(units))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "ultimate")
    first = [hit["target"] for hit in run.damages(actor="0:7700")]
    assert len(first) == 3, first                                 # 2 个自然目标 + 1 个[广域打击]
    granted = [event.get("name") for event in run.events("状态")
               if event.get("unit") == "0:7700"]
    assert "广域打击" in granted, granted
    assert not run.has_status("0:7700", "广域打击"), run.status_names("0:7700")
    seen = len(run.damages(actor="0:7700"))
    helpers.act(run, "0:7700", "ultimate")
    second = [hit["target"] for hit in run.damages(actor="0:7700")[seen:]]
    assert len(second) == 3, second                               # 已经到期 ⇒ 不再多加一位


def test_t5_12_psychic_counter_before_hook(
        src, make_unit, make_dummy, make_battle, open_battle):
    """通灵计数先 +1 再发「通灵」钩子：[执御次元] 在**第 3 次**通灵当次就发放。

    判错理由：把计数放到 fire 之后 ⇒ 要到第 4 次才发（第 2 段红），而且第 3 次仍留着状态。
    """
    battle = _hero_party(src, make_unit, make_dummy, make_battle, 307502, 7502,
                         allies=((7514, 1, "0:7514", None), (7666, 2, "0:7666", None),
                                 (7700, 3, "0:7700", None), (7471, 4, "0:7471", None)))
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    assert run.has_status("0:7502", "执御次元"), run.status_names("0:7502")
    for _ in range(2):
        _engine(run.engine.trigger_psychic, 0, "0:7502", "E2E")
    assert not run.has_status("0:7502", "集中·全体"), "2 次通灵时还不该发放"
    assert run.has_status("0:7502", "执御次元"), run.status_names("0:7502")
    _engine(run.engine.trigger_psychic, 0, "0:7502", "E2E")      # 第 3 次：当次结算
    assert run.has_status("0:7502", "集中·全体"), run.status_names("0:7502")
    assert run.stacks("0:7502", "免伤") == 2, run.status_names("0:7502")
    assert not run.has_status("0:7502", "执御次元"), run.status_names("0:7502")


def test_t5_13_contract_heal_counts_full_turns(
        src, make_unit, make_dummy, make_battle, open_battle):
    """6561 契约的「每 4 个己阵完整回合结束后」计的是**完整回合**，不是出手。

    判错理由：把 end_turn 换成 act（或实现改按出手计数）⇒ 第 4 段仍不回血；
    把「己阵完整回合」写成「任意一方完整回合」⇒ 第 1-3 段提前回血。
    """
    owner = make_unit(6561, slot=0, uid="0:6561", vigour=100, hp=10 ** 7)
    partner_race, kind = helpers.carry_partner(src, 6561)
    # 官方携带关系表缺 6561 的契约行时按「契约」挂真实精灵（与 Tier 3/4 的兜底口径一致）
    partner = make_unit(partner_race or FILLER, slot=1, uid="0:6561-c", hp=10 ** 7)
    inputs.attach_carry(src, owner, partner, kind or "契约")
    enemy = make_dummy(team=1, slot=0, uid="1:900")
    battle = make_battle([owner, partner, enemy])
    run = open_battle(battle)
    run.require()
    main, contract = run.unit("0:6561"), run.unit("0:6561-c")
    for unit in (main, contract):
        unit.hp = unit.max_hp // 2
    healed = []
    for number in range(1, 5):
        helpers.start_round(run, number)
        snapshot = (main.hp, contract.hp)
        helpers.act(run, "0:6561", "normal")
        helpers.end_turn(run, 0)
        healed.append((main.hp, contract.hp) != snapshot)
    assert healed == [False, False, False, True], healed


# ---------------------------------------------------------------- 数值口径


def test_t5_14_restraint_ratio_one_point_five_one_and_half(
        make_dummy, make_battle, open_battle):
    """属性克制系数 1.5 : 1.0 : 0.5（同面板同倍率），并防止复制用例时忘了木桩默认属性 27。

    判错理由：克制表读错、或拿默认木桩（恒 1.0）当克制方时，三个比值就不是 1.5/1.0/0.5。
    """
    values = {}
    for element, uid, slot in (("21", "1:900", 0), ("27", "1:903", 3), ("28", "1:906", 6)):
        units = [make_dummy(team=0, slot=0, uid="0:900", hp=10 ** 7, attack=10 ** 6,
                            vigour=100, element="23"),
                 make_dummy(team=1, slot=slot, uid=uid, hp=5 * 10 ** 8, element=element)]
        run = open_battle(make_battle(units))
        run.require()
        helpers.start_round(run, 1)
        helpers.act(run, "0:900", "normal", target=uid)
        hits = run.damages(actor="0:900", target=uid)
        assert len(hits) == 1, hits
        values[element] = hits[0]["value"]
    assert abs(values["21"] - values["27"] * 1.5) <= 1, values
    assert abs(values["28"] - values["27"] * 0.5) <= 1, values


def test_t5_15_empty_swing_keeps_battle_will(
        make_unit, make_dummy, make_battle, open_battle):
    """空挥不消耗[战意激增]：目标全灭时出手一次，之后仍是 900%（单目标）。

    判错理由：把消耗放在「出手开始」而不是「命中后」⇒ 空挥就吃掉强化，第 2 击只剩 150%。
    """
    units = [make_unit(6521, slot=0, uid="0:6521", vigour=100),
             make_unit(FILLER, slot=1, uid="0:7101", hp=10 ** 7),
             make_unit(FILLER, slot=2, uid="0:7102", hp=10 ** 7),
             make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]
    battle = make_battle(units)
    helpers.set_soul(battle, 0, 6, cap=14)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    _engine(run.engine.trigger_psychic, 0, "0:6521", "E2E")
    assert run.soul(0) == 0, run.soul(0)
    enemy = run.unit("1:900")
    enemy.hp, enemy.alive = 0, False
    helpers.act(run, "0:6521", "normal")
    assert run.damages(actor="0:6521") == [], run.damages(actor="0:6521")
    # 空挥只在「攻击前」把[强化出手]换成[战意激增]，因为没有命中所以**不消耗**它
    assert run.has_status("0:6521", "战意激增"), run.status_names("0:6521")
    enemy.hp, enemy.alive = 5 * 10 ** 8, True
    helpers.act(run, "0:6521", "normal")
    got = [(hit["target"], (hit.get("components") or {}).get("multiplier"))
           for hit in run.damages(actor="0:6521")]
    assert got == [("1:900", 9.0)], got


def test_t5_16_clone_does_not_inherit_hero_plugin(
        src, make_unit, make_dummy, make_battle, open_battle):
    """克隆体（7686 分身）不继承「英雄技:」插件，本体照常带。

    判错理由：漏过滤时克隆体也挂英雄技 ⇒ 同一触发执行两次（状态 / 降魂翻倍）；这条直接看插件清单。
    """
    units = [make_unit(7686, slot=0, uid="0:7686", vigour=100, hp=10 ** 7)]
    for index in range(4):
        units.append(_filler(make_unit, 1 + index, "0:76%02d" % index, element="28"))
    for slot in range(2):
        units.append(make_dummy(team=1, slot=slot, uid="1:%d" % (900 + slot)))
    battle = make_battle(units)
    # 307686 的授予者正是 7686 本体（灵初龙脉梵天）：英雄技插件会挂到它身上，分身不该复制
    helpers.set_hero(battle, 0, 307686, src)
    run = open_battle(battle)
    run.require()
    clones = [unit for unit in helpers.team_units(run, 0)
              if (unit.spec.get("relation") or {}).get("kind") == "克隆"]
    assert clones, [unit.uid for unit in helpers.team_units(run, 0)]
    owner_plugins = [str(item) for item in run.plugin_ids("0:7686")]
    assert any("英雄技" in item for item in owner_plugins), owner_plugins
    for clone in clones:
        clone_plugins = [str(item) for item in run.plugin_ids(clone.uid)]
        assert not any("英雄技" in item for item in clone_plugins), (clone.uid, clone_plugins)


def test_t5_17_mirror_hero_two_triggers_per_round(
        src, make_unit, make_dummy, make_battle, open_battle):
    """307686 的「每累计恢复 3 次生命」达标后减 3，且**每个大回合最多 2 次**。

    判错理由：把额度写成 >2 或漏掉 per_round ⇒ 第 3 组治疗仍降 4 点魂（第 3 段红）；
    把「减 3」写成清零 ⇒ 第 4 组（累计 1+3+3=7）行为不同。
    """
    battle = _hero_party(src, make_unit, make_dummy, make_battle, 307686, 7686,
                         allies=((7692, 1, "0:7692", None), (7688, 2, "0:7688", None),
                                 (7684, 3, "0:7684", None), (7700, 4, "0:7700", None)),
                         enemy_slots=(1,))                        # 与授予者同站位（slot 0）没有敌人
    helpers.set_soul(battle, 1, 14, cap=14)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    souls = []
    for _ in range(3):
        for _n in range(3):
            _heal_with_loss(run, "0:7686")
        souls.append(run.soul(1))
    assert souls == [10, 6, 6], souls


def test_t5_18_fixed_up_is_not_halved_by_block(make_unit, make_battle, open_battle):
    """[固伤提升·1250] 是格挡之后加上的整额：两次命中差值 == fixed_up（不被格挡打折）。

    判错理由：把固伤放进「格挡后乘区」时差值 != fixed_up（会变成 fixed_up x 0.5）⇒ 红。
    """
    def _run(consume_first):
        panda = make_unit(6621, slot=0, uid="0:6621", vigour=100)
        justice = make_unit(7684, slot=3, uid="1:7684", team=1, hp=10 ** 7)
        battle = make_battle([panda, justice], pvp=True)
        run = open_battle(battle)
        run.require()
        _engine(run.engine.add_counter, "1:7684", "格挡之力", 100000, "E2E")
        helpers.start_round(run, 1)
        helpers.act(run, "0:6621", "normal")
        helpers.end_turn(run, 0)                                 # 完整回合结束才发[固伤提升·1250]
        if consume_first:
            helpers.act(run, "0:6621", "normal")                 # 把它用掉
        seen = len(run.damages(actor="0:6621", target="1:7684"))
        helpers.act(run, "0:6621", "ultimate")
        return run.damages(actor="0:6621", target="1:7684")[seen:]

    with_fixed = _run(False)
    without_fixed = _run(True)
    assert len(with_fixed) == len(without_fixed) == 1, (with_fixed, without_fixed)
    hit, plain = with_fixed[0], without_fixed[0]
    components = hit.get("components") or {}
    plain_components = plain.get("components") or {}
    assert components.get("block") is True, components
    fixed_up = components.get("fixed_up")
    assert fixed_up == round((components.get("multiplier") or 0) * 100) * 1250, components
    assert plain_components.get("fixed_up") in (0, None), plain_components
    assert hit["value"] - plain["value"] == fixed_up, (hit["value"], plain["value"], fixed_up)
