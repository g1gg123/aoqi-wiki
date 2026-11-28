# -*- coding: utf-8 -*-
"""灵初机制 E2E：2026-11-27 新版本（7700 / 7704 / 7712 / 7720 与三份词条）的端到端与对抗边界。

离线官方资源缓存（20261120）里 7704/7712/7720 还没有图鉴记录、7700 仍是旧文案，所以本文件
一律用 output/lingchu.json（version=20261127188505350）的**技能原文**装配单位：面板/图鉴仍走
build_lingchu_unit（离线资源），装配走 assemble_unit，对局交给真实 aoqi_sim 引擎。
不使用 mock、不跳过、不伪造判定。
"""
import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.skills import parse_skill
from aoqi_sim.status import Status

from tests.e2e_lingchu import helpers

R7700, R7704, R7712, R7720 = 7700, 7704, 7712, 7720
BASE_HP = 10 ** 7


# ---------------------------------------------------------------- 本地装配

def _texts(lingchu_races, race):
    entry = lingchu_races[int(race)]
    return {item["category"]: item["desc"] for item in entry.get("skills") or []
            if isinstance(item, dict)}


def _skill(text, skill_id, multiplier):
    """快照原文 → 技能骨架（parse_skill 只给 count/clauses/target_rule，倍率由调用方给）。"""
    parsed = parse_skill(text or "")
    skill = {"id": skill_id, "multiplier": multiplier}
    if parsed.get("count"):
        skill["count"] = parsed["count"]
    if parsed.get("clauses"):
        skill["clauses"] = list(parsed["clauses"])
    if parsed.get("target_rule"):
        skill["target_rule"] = dict(parsed["target_rule"])
    return skill


# 20261127 官方 107713/207713（7712）与 107705/207705（7704）的「出手后…」子句：
# 通灵形态出手后给的是**形态自己那份**灵盾（7712 = 50%、7704 = 25%），
# 与通灵技 807712/807704 触发通灵时的 30% 灵盾是两个不同时机。
FORM_CLAUSE = {
    R7712: "出手后，令自身变身为无极神虾（下1次出手前解除），获得[集中·全体]（持续3个敌阵完整回合），"
           "获得自身50%基础生命值上限的灵盾值",
    R7704: "出手后，令自身变身为无极神虾（下1次出手前解除），获得[集中·全体]（持续3个敌阵完整回合），"
           "获得自身25%基础生命值上限的灵盾值",
}
FORM_SKILLS = {R7712: (107713, 207713), R7704: (107705, 207705)}


def _psychic_form(race):
    """真实通灵形态技能（raceId+1）的装配输入：普攻与超杀各带同一条「出手后…」子句。"""
    normal_id, ultimate_id = FORM_SKILLS[race]
    clause = FORM_CLAUSE[race]
    return {"race_id": int(race) + 1,
            "normal": {"id": normal_id, "multiplier": 2.0, "clauses": [clause]},
            "ultimate": {"id": ultimate_id, "multiplier": 2.0, "clauses": [clause]}}


def _spirit(make_unit, entry_ids, handler_races, lingchu_races, race, slot, uid,
            hp=BASE_HP, normal_mult=1.0, ultimate_mult=1.0, psychic=None, **extra):
    """按 20261127 快照原文装配一只灵初单位（本体 = 皮肤本体，616 之后才有图鉴记录的也照此）。

    psychic=(通灵技号, form)：给了就在 assemble **之前**写进 unit["psychic"]，
    这样通灵形态技能的「出手后…」子句也会走一遍 translate/register 去重。
    """
    texts = _texts(lingchu_races, race)
    unit = make_unit(race, slot=slot, uid=uid, hp=hp, element="27", strict=False,
                     assemble=False, **extra)
    # 技能骨架与子句都按快照原文解析：超杀/普攻的子句必须带进 assemble_unit，
    # 否则 7720 超杀的「获得[倒悬之诗]」这类子句根本不会被翻译
    unit["skills"] = {"normal": _skill(texts.get("普通技"), int(race) * 10 + 1, normal_mult),
                      "ultimate": _skill(texts.get("超杀技"), int(race) * 10 + 2, ultimate_mult)}
    if psychic is not None:
        skill_id, form = psychic
        spec, unmodeled = parse_psychic(texts["通灵技"])
        assert unmodeled == [], unmodeled
        unit["psychic"] = {"skill_id": skill_id, "spec": spec, "form": form}
    unmodeled = assemble_unit(unit, texts.get("神运技"), entry_ids, handler_races)
    unit["_unmodeled"] = unmodeled            # 测试内部用：装配期未建模清单
    return unit, texts


def _bind_psychic(unit, texts, skill_id):
    """给通灵师挂 20261127 的通灵技（规则 3「回合结束变身存活数」等）。"""
    spec, unmodeled = parse_psychic(texts["通灵技"])
    assert unmodeled == [], unmodeled
    unit["psychic"] = {"skill_id": skill_id, "spec": spec, "form": None}
    return spec


def _soul(run, team=0):
    return run.soul(team)


def _own_turn_gain(run, team=0):
    """跑一个「己阵完整回合」并返回净收魂量（只看增量，避免被通灵消耗/上限截断干扰）。"""
    before = _soul(run, team)
    helpers.end_turn(run, team)
    return _soul(run, team) - before


def _in_psychic_form(run, uid):
    return run.engine.psychic_formificates(uid)


# ---------------------------------------------------------------- 7712 / 7704

def test_7712_psychic_form_action_transforms_focus_shield_and_soul(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """7712 通灵形态出手：挂[变身]与[集中·全体]（3 个对方完整回合）、50% 基础生命灵盾，并收 4 点魂。"""
    unit, texts = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 0, "0:7712")
    _bind_psychic(unit, texts, 807712)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([unit, enemy])
    helpers.set_soul(battle, 0, 0, cap=14)
    run = open_battle(battle)
    run.require()
    run.engine.change_race("0:7712", R7712, "通灵形态", form=True, emit_unchanged=True)
    assert _in_psychic_form(run, "0:7712")
    helpers.start_round(run, 1)
    before = _soul(run)
    helpers.act(run, "0:7712", "normal")

    assert run.has_status("0:7712", "变身"), run.status_names("0:7712")
    focus = run.status("0:7712", "集中·全体")
    assert focus is not None, run.status_names("0:7712")
    assert focus.duration == {"unit": "对方完整回合", "left": 3}, focus.duration
    assert run.shield("0:7712") == int(0.5 * BASE_HP), run.shield("0:7712")
    # 「己阵精灵变身后，获得 4 点通灵之魂」
    assert _soul(run) - before == 4, (_soul(run), before)


def test_7704_psychic_form_shield_is_a_quarter(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """7704（S 档）同一套机制，灵盾比例按规格取 25%。"""
    unit, texts = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7704, 0, "0:7704")
    _bind_psychic(unit, texts, 807704)
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, enemy]))
    run.require()
    run.engine.change_race("0:7704", R7704, "通灵形态", form=True, emit_unchanged=True)
    helpers.start_round(run, 1)
    helpers.act(run, "0:7704", "normal")
    assert run.has_status("0:7704", "变身"), run.status_names("0:7704")
    assert run.shield("0:7704") == int(0.25 * BASE_HP), run.shield("0:7704")


@pytest.mark.parametrize("race,rate,psychic_skill", [
    (R7712, 0.5, 807712), (R7704, 0.25, 807704)])
def test_psychic_form_clause_does_not_double_fire(
        race, rate, psychic_skill,
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """带真实通灵形态技能（107713/207713、107705/207705）时：出手后只发 1 份灵盾。

    register 已逐字登记「出手后…」子句，所以 assemble 不会再翻出
    「子句:<race>:psychic_form_*」——否则灵盾会变成 50%→100%（7704 是 25%→50%），
    [集中·全体] 也会多结算一次。判据取「灵盾事件数 + 灵盾值」是最直接的翻倍检测。
    """
    unit, _texts_ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, race, 0,
                            "0:%d" % race, psychic=(psychic_skill, _psychic_form(race)))
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert [item for item in ids if ":psychic_form_" in item] == [], ids
    # 未登记时这条形态子句会被判「翻译不了」落进未建模（覆盖率缺口），这里一并锁住
    assert unit["_unmodeled"] == {"clauses": [], "entries": []}, unit["_unmodeled"]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, enemy]))
    run.require()
    run.engine.change_race("0:%d" % race, race, "通灵形态", form=True, emit_unchanged=True)
    helpers.start_round(run, 1)
    helpers.act(run, "0:%d" % race, "normal")
    uid = "0:%d" % race
    shield_events = [event for event in run.events("灵盾") if event.get("unit") == uid]
    assert len(shield_events) == 1, shield_events          # 双发会变成 2 次
    assert run.shield(uid) == int(rate * BASE_HP), run.shield(uid)
    assert run.has_status(uid, "集中·全体"), run.status_names(uid)


def test_transform_is_removed_at_next_action_start(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """下 1 次出手开始解除自身施加的[变身]（from_owner），出手结算后再挂回。"""
    unit, _texts_7712 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 0, "0:7712")
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, enemy]))
    run.require()
    run.engine.change_race("0:7712", R7712, "通灵形态", form=True, emit_unchanged=True)
    helpers.start_round(run, 1)
    helpers.act(run, "0:7712", "normal")
    assert run.has_status("0:7712", "变身"), run.status_names("0:7712")
    ended = len(run.events("状态结束"))
    helpers.act(run, "0:7712", "normal")
    removed = [event for event in run.events("状态结束")[ended:]
               if event.get("unit") == "0:7712" and event.get("name") == "变身"]
    assert removed, run.events("状态结束")[ended:]
    assert run.has_status("0:7712", "变身"), "出手结算后应重新挂回[变身]"


def test_soul_by_transformed_count_at_own_turn_end(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """己阵完整回合结束：变身状态存活 1 / 2 / 3 位 ⇒ 收 0 / 2 / 5 点魂；通灵立即回合同样收魂（v27-b1/b2/b3 实证）。"""
    unit, _texts_7712 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 0, "0:7712")
    spec = _bind_psychic(unit, _texts_7712, 807712)
    # 只看「收魂量」：把触发门槛抬到 999，免得魂一够就通灵、把真实魂全部消耗掉
    spec["trigger"]["n"] = 999
    spec["cap"] = 999
    allies = [_spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, slot, uid)[0]
              for slot, uid in ((1, "0:9001"), (2, "0:9002"))]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([unit] + allies + [enemy])
    helpers.set_soul(battle, 0, 0, cap=999)
    run = open_battle(battle)
    run.require()
    run.engine.add_status("0:9001", Status("变身契约", "E2E"), "E2E")
    assert _own_turn_gain(run) == 0, "只有 1 位变身 ⇒ 不满足「大于等于2位」"
    run.engine.add_status("0:9002", Status("变身", "E2E"), "E2E")
    assert _own_turn_gain(run) == 2, "2 位⇒基础档 +2"
    run.engine.add_status("0:7712", Status("龙形态", "E2E"), "E2E")
    assert _own_turn_gain(run) == 5, "3 位⇒强化档 +5（替换而非叠加）"
    run.engine.queue.extra = True
    try:
        assert _own_turn_gain(run) == 5, "实机 v27-b1/b2/b3 证实：通灵立即回合结束同样触发规则 3（+5）"
    finally:
        run.engine.queue.extra = False


def test_legend_psychic_heals_lowest_ally_and_links_orthogonal(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """天命第 3 条：通灵时治疗己阵生命值最低 1 位（含阵亡、按 7712 自身 50% 基础生命），
    并令**正交相邻**的随机 1 位变身存活精灵获得 1 次[连携]；对角相邻不给。"""
    unit, _texts_7712 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 4, "0:7712")
    orth = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 1, "0:9001")[0]
    diag = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 0, "0:9002")[0]
    dead = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 5, "0:9003")[0]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, orth, diag, dead, enemy]))
    run.require()
    helpers.start_round(run, 1)
    run.engine.add_status("0:9001", Status("变身", "E2E"), "E2E")
    run.engine.add_status("0:9002", Status("变身", "E2E"), "E2E")
    helpers.kill(run, "0:9003", "1:900")
    assert not run.alive("0:9003")

    run.engine.trigger_psychic(0, "0:7712", "E2E")
    assert run.alive("0:9003"), "阵亡队友应被「包含死亡精灵」的回血复活"
    assert run.hp("0:9003") == int(0.5 * BASE_HP), run.hp("0:9003")
    linked = [uid for uid in ("0:9001", "0:9002") if run.has_status(uid, "待发连携")]
    assert linked == ["0:9001"], [(uid, run.status_names(uid)) for uid in ("0:9001", "0:9002")]


def test_legend_psychic_triggers_at_most_three_per_round(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """「上述所有效果每个大回合可触发3次」：同一大回合第 4 次通灵不再治疗。"""
    unit, _texts_7712 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 0, "0:7712")
    ally = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 1, "0:9001")[0]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, ally, enemy]))
    run.require()
    helpers.start_round(run, 1)
    for _ in range(4):
        run.unit("0:9001").hp = 1
        run.engine.trigger_psychic(0, "0:7712", "E2E")
    heals = [event for event in run.events("回血") if "精灵:7712" in (event.get("source") or "")]
    assert len(heals) == 3, len(heals)


def test_legend_psychic_still_triggers_when_owner_dead(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """allow_dead_owner：7712 阵亡后仍然结算「通灵时」天命（治疗 + 连携）。"""
    unit, _texts_7712 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 4, "0:7712")
    orth = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 1, "0:9001")[0]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, orth, enemy]))
    run.require()
    helpers.start_round(run, 1)
    run.engine.add_status("0:9001", Status("变身", "E2E"), "E2E")
    helpers.kill(run, "0:7712", "1:900")
    assert not run.alive("0:7712")
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    # 阵亡的 7712 自己是「己阵生命值最低的 1 位」（生命 0），先被 revive 救起来
    assert run.alive("0:7712"), "阵亡通灵也应结算天命（生命最低者是它自己，被 revive 救起）"
    assert run.hp("0:7712") == int(0.5 * BASE_HP), run.hp("0:7712")
    assert run.has_status("0:9001", "待发连携"), run.status_names("0:9001")


# ---------------------------------------------------------------- 7720 & [倒悬之诗]

def _7220_battle(make_unit, make_dummy, make_battle, entry_ids, handler_races, lingchu_races,
                 pvp=True):
    unit, _texts_7720 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7720,
                                0, "0:7720")
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([unit, enemy], pvp=pvp)
    helpers.set_soul(battle, 1, 8, cap=14)
    return battle


def test_7720_opening_is_gated_by_pvp(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """天命第 3 条只在 PvP（有[竞技专精]）时开战发放：灵力枷锁 + 集中·全体 + 400% 灵盾。"""
    run = open_battle(_7220_battle(make_unit, make_dummy, make_battle,
                                   entry_ids, handler_races, lingchu_races, pvp=True))
    run.require()
    assert run.has_status("0:7720", "竞技专精"), run.status_names("0:7720")
    assert run.has_status("0:7720", "灵力枷锁"), run.status_names("0:7720")
    assert run.has_status("0:7720", "集中·全体"), run.status_names("0:7720")
    assert run.shield("0:7720") == int(4.0 * BASE_HP), run.shield("0:7720")

    quiet = open_battle(_7220_battle(make_unit, make_dummy, make_battle,
                                     entry_ids, handler_races, lingchu_races, pvp=False))
    quiet.require()
    for name in ("竞技专精", "灵力枷锁", "集中·全体"):
        assert not quiet.has_status("0:7720", name), (name, quiet.status_names("0:7720"))
    assert quiet.shield("0:7720") == 0, quiet.shield("0:7720")


def test_daoxuan_zhishi_anti_crit_soul_drain_and_expiry(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """[倒悬之诗]：防暴率 +100%、受击后扣敌阵 2 魂；6 个**敌阵**完整回合后精确过期，两者同时失效。"""
    run = open_battle(_7220_battle(make_unit, make_dummy, make_battle,
                                   entry_ids, handler_races, lingchu_races, pvp=True))
    run.require()
    run.engine.remove_status("0:7720", "灵力枷锁", "E2E")     # 免得无法行动挡住出手
    helpers.start_round(run, 1)
    helpers.act(run, "0:7720", "ultimate")
    status = run.status("0:7720", "倒悬之诗")
    assert status is not None, run.status_names("0:7720")
    assert status.duration == {"unit": "对方完整回合", "left": 6}, status.duration
    assert run.unit("0:7720").mod("防暴率") == pytest.approx(1.0)

    helpers.hit(run, "1:900", "0:7720", value=1000)
    assert run.soul(1) == 6, run.soul(1)                     # 受击后敌阵 -2 魂

    for _ in range(6):                                       # 己阵完整回合不扣减
        helpers.end_turn(run, 0)
    assert run.has_status("0:7720", "倒悬之诗"), run.status_names("0:7720")
    for _ in range(5):
        helpers.end_turn(run, 1)
    assert run.has_status("0:7720", "倒悬之诗"), run.status_names("0:7720")
    helpers.end_turn(run, 1)
    assert not run.has_status("0:7720", "倒悬之诗"), run.status_names("0:7720")
    assert run.unit("0:7720").mod("防暴率") == pytest.approx(0.0)

    helpers.hit(run, "1:900", "0:7720", value=1000)
    assert run.soul(1) == 6, "过期后受击不再扣魂"


def test_7720_injury_reduction_decays_every_five_own_turns(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """[受伤降低·60%] 每 5 个己阵完整回合衰减 20%，最低 20%；敌阵回合与通灵立即回合不计。"""
    run = open_battle(_7220_battle(make_unit, make_dummy, make_battle,
                                   entry_ids, handler_races, lingchu_races, pvp=True))
    run.require()

    def value():
        status = run.status("0:7720", "受伤降低")
        return None if status is None else status.params.get("value")

    assert value() == pytest.approx(0.6), value()
    for _ in range(4):
        helpers.end_turn(run, 0)
    assert value() == pytest.approx(0.6), "第 5 个己阵完整回合结束前不衰减"
    helpers.end_turn(run, 0)
    assert value() == pytest.approx(0.4), value()
    for _ in range(5):
        helpers.end_turn(run, 1)                             # 敌阵回合不计次
    assert value() == pytest.approx(0.4), value()
    for _ in range(5):
        helpers.end_turn(run, 0)
    assert value() == pytest.approx(0.2), value()
    for _ in range(5):
        helpers.end_turn(run, 0)
    assert value() == pytest.approx(0.2), "最低衰减至 20%，不再下降"


# ---------------------------------------------------------------- 7700 & [光影轮回之门]

def test_7700_slot_branch_and_gate_damage_with_heal(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """第 1 纵列拿[无视格挡]+[全伤提升·5000]，其余拿[广域打击·1]；被标记者出手前受 300%/100% 毁灭并回血。"""
    for slot in (1, 2):
        unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, slot, "0:7700")
        run = open_battle(make_battle([unit,
                                       make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
        run.require()
        helpers.start_round(run, 1)
        helpers.act(run, "0:7700", "ultimate")
        gained = [event.get("name") for event in run.events("状态")
                  if event.get("unit") == "0:7700"]
        assert gained.count("无视格挡") == 1, (slot, gained)
        values = [status.params.get("value") for status in run.statuses("0:7700", "全伤提升")]
        assert values.count(5000) == 1, (slot, values)

    unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, 3, "0:7700")
    run = open_battle(make_battle([unit,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "ultimate")
    gained = [event.get("name") for event in run.events("状态") if event.get("unit") == "0:7700"]
    assert gained.count("广域打击") == 1, gained
    assert "无视格挡" not in gained, gained


def test_gate_damage_and_heal_three_states(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """修诺存活为单段 300% 毁灭且**不回血**（v27-a1-1/2 100/100 次真机实证）；随后消耗标记。"""
    unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, 0, "0:7700")
    run = open_battle(make_battle([unit,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "normal")
    assert run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
    run.unit("0:7700").hp = 1
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    values = [event["value"] for event in run.damages(target="1:900")
              if event.get("damage_type") == "毁灭"]
    # 修诺存活：单段 300% 毁灭伤害（不拆 200%+100%），真机实证存活时不回血，随后消耗标记
    assert values == [3900000], values
    assert not run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")
    heals = [event for event in run.events("回血")
             if event.get("unit") == "0:7700" and "光影轮回之门" in (event.get("source") or "")]
    assert heals == [], ("实机 v27-a1-1/2 100/100 次触发证实：修诺存活时不回血", heals)


def test_gate_marker_fires_once_then_is_consumed(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """「1 次[光影轮回之门]」：被标记后连续两次出手，只有第 1 次出手前结算单段 300% 毁灭且修诺不回血。"""
    unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, 0, "0:7700")
    run = open_battle(make_battle([unit,
                                   make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8,
                                              attack=1)]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "normal")
    assert run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")

    run.unit("0:7700").hp = int(0.25 * run.unit("0:7700").max_hp)
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal")
    first = [event["value"] for event in run.damages(target="1:900")
             if event.get("damage_type") == "毁灭"]
    first_heals = [event for event in run.events("回血")
                   if event.get("unit") == "0:7700" and "光影轮回之门" in (event.get("source") or "")]
    assert first == [3900000], first
    assert first_heals == [], first_heals
    assert not run.has_status("1:900", "光影轮回之门"), run.status_names("1:900")

    helpers.start_round(run, 3)
    helpers.act(run, "1:900", "normal")
    second = [event["value"] for event in run.damages(target="1:900")
              if event.get("damage_type") == "毁灭"]
    assert second == first, ("第 2 次出手前不该再结算毁灭伤害", second)


# ---------------------------------------------------------------- [果宝七星剑]

def _gem_sword_run(make_unit, make_dummy, make_battle, open_battle):
    unit = make_unit(7150, slot=0, uid="0:7150", hp=BASE_HP, strict=False, assemble=False)
    unit["skills"] = {"normal": {"id": 1, "multiplier": 1.0},
                      "ultimate": {"id": 2, "multiplier": 2.0}}
    unit["plugins"] = [{"id": "词条:果宝七星剑", "plugin": _gem_sword_plugin()}]
    enemy_a = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    enemy_b = make_dummy(team=1, slot=3, uid="1:901", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, enemy_a, enemy_b]))
    run.require()
    helpers.start_round(run, 1)
    run.engine.add_status("0:7150", Status("果宝七星剑", "E2E", max_stacks=1), "E2E")
    return run


def _gem_sword_plugin():
    from aoqi_sim.plugins import load_dir
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    return load_dir(str(root / "plugins" / "entries"))["词条:果宝七星剑"]


def test_gem_sword_low_multiplier_grants_willpower(
        make_unit, make_dummy, make_battle, open_battle):
    """<800%：攻击前拿[战意激增·200%]当击生效并消耗 1 层，不溅射。"""
    run = _gem_sword_run(make_unit, make_dummy, make_battle, open_battle)
    helpers.act(run, "0:7150", "normal", target="1:900")
    boost = [event for event in run.events("效果")
             if event.get("effect") == "战意激增当击生效" and event.get("unit") == "0:7150"]
    assert boost and boost[0]["value"] == 2.0, run.events("效果")
    assert not run.has_status("1:901", "溅射伤害"), run.status_names("1:901")
    assert not run.has_status("0:7150", "果宝七星剑"), run.status_names("0:7150")


def test_gem_sword_high_multiplier_splashes_highest_current_hp(
        make_unit, make_dummy, make_battle, open_battle):
    """>=800%：攻击后对敌阵**当前生命值最高**1 位结算[溅射伤害·50%]并消耗 1 层。"""
    run = _gem_sword_run(make_unit, make_dummy, make_battle, open_battle)
    run.unit("1:900").hp = 10 ** 7                       # 1:901 才是当前生命最高
    run.unit("0:7150").spec["skills"]["ultimate"]["multiplier"] = 8.0
    helpers.act(run, "0:7150", "ultimate", target="1:900")
    assert run.has_status("1:901", "溅射伤害"), run.status_names("1:901")
    assert not run.has_status("1:900", "溅射伤害"), run.status_names("1:900")
    main = [hit for hit in run.damages(actor="0:7150") if hit["target"] == "1:900"][-1]
    splash = [hit for hit in run.damages(actor="0:7150") if hit["target"] == "1:901"][-1]
    expected = max(int((main.get("value") or 0) * 0.5), 8 * 100 * 5000)
    assert splash.get("value") == expected, (splash.get("value"), expected)
    assert not run.has_status("0:7150", "果宝七星剑"), run.status_names("0:7150")


# ---------------------------------------------------------------- 深度机制对抗锁（镜像战 / 单段毁灭 / 阵亡通灵顺序）

def test_gate_mirror_match_dead_enemy_7700_never_uses_own_7700(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """[光影轮回之门] 镜像战回归锁：敌阵 7700 阵亡、己阵 7700 存活时，只按阵亡敌阵 7700 结 100%，不奶己阵 7700。"""
    enemy_7700, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, 0, "0:7700")
    enemy_7700["panel"]["超物攻"] = 400_000
    enemy_7700["panel"]["超魔攻"] = 500_000
    own_7700, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, 0, "1:7700")
    own_7700["team"] = 1
    own_7700["panel"]["超物攻"] = 1_900_000
    own_7700["panel"]["超魔攻"] = 2_000_000
    ally_other = make_dummy(team=0, slot=1, uid="0:900", hp=5 * 10 ** 8)
    victim = make_dummy(team=1, slot=1, uid="1:901", hp=5 * 10 ** 8)
    run = open_battle(make_battle([enemy_7700, ally_other, own_7700, victim]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "normal", target="1:901")
    assert run.has_status("1:901", "光影轮回之门")
    # 敌阵 7700 阵亡，己阵 7700 残血存活
    helpers.kill(run, "0:7700", "1:901")
    run.unit("1:7700").hp = 1_000_000
    helpers.start_round(run, 2)
    helpers.act(run, "1:901", "normal", target="0:900")
    values = [event["value"] for event in run.damages(target="1:901")
              if event.get("damage_type") == "毁灭"]
    # 阵亡敌阵 7700（50 万双攻 + 全伤提升·3000×100 = 80 万），绝不能按己阵 7700 的 200 万×300% 结算；
    # 且实机 v27-r2-a1/a2 5/5 次证实：敌阵 7700 阵亡支先令阵亡敌阵 7700 复活并恢复 50% 基础生命上限，不奶己阵 7700
    assert values == [800_000], values
    assert run.alive("0:7700"), "阵亡敌阵 7700 应由[光影轮回之门]否则支复活至 50% 基础生命上限"
    assert run.hp("0:7700") == int(0.5 * BASE_HP), run.hp("0:7700")
    assert run.unit("1:7700").hp == 1_000_000, "己阵 7700 绝不能被敌方[光影轮回之门]回血"
    assert not run.has_status("1:901", "光影轮回之门")


def test_gate_single_300_hit_does_not_double_kill_through_revive(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """[光影轮回之门] 敌阵 7700 存活时为**单段** 300% 毁灭伤害：带 1 次[死亡复生]的低血目标复活后应存活，不被二次补刀。"""
    unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7700, 0, "0:7700")
    victim = make_dummy(team=1, slot=0, uid="1:900", hp=2_000_000)
    run = open_battle(make_battle([unit, victim]))
    run.require()
    helpers.start_round(run, 1)
    helpers.act(run, "0:7700", "normal", target="1:900")
    assert run.has_status("1:900", "光影轮回之门")
    run.unit("1:900").hp = 100_000
    run.engine.add_status("1:900", Status("死亡复生", "E2E", charges=1, params={"hp_rate": 0.5}), "E2E")
    helpers.start_round(run, 2)
    helpers.act(run, "1:900", "normal", target="0:7700")
    values = [event["value"] for event in run.damages(target="1:900")
              if event.get("damage_type") == "毁灭"]
    assert values == [3900000], values
    assert run.alive("1:900"), "单段 300% 毁灭只应触发 1 次[死亡复生]，不应拆成 200%+100% 二连击打死"


def test_7712_dead_psychic_real_server_order_legend_revives_then_shield(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """实机 v27-r2-b-7712-dead-psychic #017 回归锁：
    ① 天命每大回合 3 次未耗尽时，阵亡 7712 触发通灵先由天命复活自己至 50%（changeset=2），
       再由 807712 通灵技按存活态发放 30% 灵盾（changeset=4）并跳过 20% 复活支；
    ② 天命 3 次耗尽后阵亡 7712 触发通灵，天命不触发，807712 按阵亡态走 20% 复活支（0 灵盾）。"""
    unit, texts = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 4, "0:7712")
    _bind_psychic(unit, texts, 807712)
    orth = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 1, "0:9001")[0]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, orth, enemy]))
    run.require()
    helpers.start_round(run, 1)
    run.engine.add_status("0:9001", Status("变身", "E2E"), "E2E")
    helpers.kill(run, "0:7712", "1:900")
    assert not run.alive("0:7712")
    # 第 1 次通灵（天命额度内）：天命先复活至 50%，随后 807712 见已存活发放 30% 灵盾
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    assert run.alive("0:7712")
    assert run.hp("0:7712") == int(0.5 * BASE_HP), run.hp("0:7712")
    assert run.shield("0:7712") == int(0.3 * BASE_HP), run.shield("0:7712")
    assert run.has_status("0:9001", "待发连携"), run.status_names("0:9001")
    # 用完本大回合剩余 2 次天命额度
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    # 第 4 次通灵（天命 3 次已耗尽）且 7712 阵亡：仅走 807712 阵亡 20% 复活支、0 灵盾
    helpers.kill(run, "0:7712", "1:900")
    assert not run.alive("0:7712") and run.shield("0:7712") == 0
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    assert run.alive("0:7712")
    assert run.hp("0:7712") == int(0.2 * BASE_HP), run.hp("0:7712")
    assert run.shield("0:7712") == 0, run.shield("0:7712")


def test_307690_healed_target_row_gets_gem_sword(
        make_unit, make_dummy, make_battle, open_battle):
    """实机 3 场回归锁（v27-d2-2 / v27-r2-d-1 / v27-r2-d-2）：
    307690「己阵精灵恢复生命值后，令自身同横排精灵中双攻最大值最高1位获得[果宝七星剑]」的
    「自身同横排」属于被治疗精灵（target），而非授予者 7690（owner）。"""
    p0 = make_unit(7690, slot=0, uid="0:7690", hp=BASE_HP, element="25")   # x=0 授予者
    p3 = make_unit(7700, slot=3, uid="0:7700", hp=BASE_HP, element="27")   # x=0 同排高攻
    p1 = make_unit(6847, slot=1, uid="0:6847", hp=BASE_HP, element="23")   # x=1 被治疗者
    p2 = make_unit(7688, slot=2, uid="0:7688", hp=BASE_HP, element="28")   # x=2 凑 4 属
    p0["plugins"].append("英雄技:307690")
    p3["panel"]["超物攻"] = 5 * 10 ** 6
    p1["panel"]["超物攻"] = 2 * 10 ** 6
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([p0, p3, p1, p2, enemy]))
    run.require()
    helpers.start_round(run, 1)
    run.unit("0:6847").hp = BASE_HP // 2
    run.engine.heal("0:6847", 1000, "E2E")
    assert run.has_status("0:6847", "果宝七星剑"), run.status_names("0:6847")
    assert not run.has_status("0:7700", "果宝七星剑"), "不应错发到授予者 7690 所在的 x=0 横排"


def test_7434_holy_sword_form_counts_as_transformed_for_807712_and_link(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """实机 v27-b1/b3/r2-b #008 回归锁：7434 变身[圣剑形态]必须同时触发：
    ① 807712 规则 2「己阵精灵变身后 +4 魂」；
    ② 807712 规则 3「回合结束变身存活数」计数；
    ③ 7712 天命 3「与自身相邻处于变身状态的存活精灵获得[连携]」。"""
    unit, texts = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 4, "0:7712")
    spec = _bind_psychic(unit, texts, 807712)
    spec["trigger"]["n"] = 999
    spec["cap"] = 999
    ally_sword = make_unit(7434, slot=7, uid="0:7434", hp=BASE_HP, element="25")
    ally_other = make_unit(7150, slot=1, uid="0:7150", hp=BASE_HP, element="27")
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([unit, ally_sword, ally_other, enemy])
    helpers.set_soul(battle, 0, 0, cap=999)
    run = open_battle(battle)
    run.require()
    helpers.start_round(run, 1)
    # 7434 进入圣剑形态 → 立刻触发 807712 变身后 +4 魂
    run.engine.add_status("0:7434", Status("圣剑形态", "E2E"), "E2E")
    assert _soul(run) == 4, _soul(run)
    # 与另一位变身态（龙形态）凑齐 2 位 → 回合结束规则 3 +2 魂
    run.engine.add_status("0:7150", Status("龙形态", "E2E"), "E2E")
    assert _own_turn_gain(run) == 2, "圣剑形态 + 龙形态 = 2 位变身存活，应 +2 魂"
    # 仅保留 0:7434 为变身态，7712 通灵时应精准给相邻 0:7434 发[连携]
    run.engine.remove_status("0:7150", "龙形态", "E2E")
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    assert run.has_status("0:7434", "待发连携"), run.status_names("0:7434")
    assert not run.has_status("0:7150", "待发连携"), run.status_names("0:7150")


def test_7712_shrimp_morph_switches_element_22_to_27_and_restores(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """实机 v27-r2-b #011/#018 回归锁：7712（神水 22）通灵形态出手后变身无极神虾切为神无极（27），
    下一次出手开始先解除变身并还原为神水（22）；若中途被第三方改属性则不覆盖回滚。"""
    unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 0, "0:7712")
    unit["element"] = "22"
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([unit, enemy]))
    run.require()
    run.engine.change_race("0:7712", R7712, "通灵形态", form=True, emit_unchanged=True)
    helpers.start_round(run, 1)
    assert run.unit("0:7712").element == "22"
    helpers.act(run, "0:7712", "normal")
    assert run.has_status("0:7712", "变身")
    assert run.unit("0:7712").element == "27", "变身无极神虾后应切为神无极(27)"
    # 解除变身时还原为 22
    run.engine.remove_status("0:7712", "变身", "测试解除")
    assert run.unit("0:7712").element == "22", "解除变身后应还原为神水(22)"
    # 若变身期间被第三方改写为 23（神火），解除变身不覆盖第三方属性
    helpers.act(run, "0:7712", "normal")
    assert run.unit("0:7712").element == "27"
    run.engine.change_element("0:7712", "23", "第三方改属性")
    run.engine.remove_status("0:7712", "变身", "测试解除")
    assert run.unit("0:7712").element == "23", "中途被第三方改属性后解除变身不应误回滚"


def test_7712_real_server_psychic_loop_gains_4_plus_5_on_immediate_turn(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """实机 v27-b1/b2/b3 回归锁：7712 + 2 位变身队友触发通灵后，立即回合变身(+4) + 回合结束(+5) 稳定停在 9 魂，不自循环。"""
    unit, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, R7712, 4, "0:7712",
                      psychic=(807712, _psychic_form(R7712)))
    ally1 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 1, "0:9001")[0]
    ally2 = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7150, 7, "0:9002")[0]
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    battle = make_battle([unit, ally1, ally2, enemy])
    helpers.set_soul(battle, 0, 12, cap=12)
    run = open_battle(battle)
    run.require()
    run.engine.add_status("0:9001", Status("龙形态", "E2E"), "E2E")
    run.engine.add_status("0:9002", Status("变身", "E2E"), "E2E")
    helpers.start_round(run, 1)
    # 触发通灵：清零 12→0、换通灵形态、排入立即回合 + 挂相邻[连携]
    run.engine.trigger_psychic(0, "0:7712", "E2E")
    assert _soul(run) == 0
    assert run.shield("0:7712") == int(0.3 * BASE_HP)
    # 走完这个立即回合（含 7712 出手变身 +4、相邻连携出手、回合结束 3 位变身 +5）
    turn = run.engine.queue.take_turn()
    assert turn == (0, "0:7712") and run.engine.queue.extra is True
    run.engine.begin_turn(0, "0:7712")
    helpers.act(run, "0:7712", "normal")
    run.engine.end_turn(0)
    # 关键实机断言：0 → +4（变身无极神虾）→ +5（规则 3）= 9 魂，且叠加 30%+50%=80% 灵盾，不会无限自循环
    assert _soul(run) == 9, _soul(run)
    assert run.shield("0:7712") == int(0.8 * BASE_HP), run.shield("0:7712")
    assert len([e for e in run.events("通灵") if e.get("unit") == "0:7712"]) == 1


def test_7397_holy_shield_form_uses_owner_base_hp_for_ally_shield(
        make_unit, make_dummy, make_battle, open_battle, entry_ids, handler_races, lingchu_races):
    """实机 xf-1-2 #039 回归锁：7397 圣盾形态普攻 107398 辅助 10 亿血白板神攻时，
    灵盾值严格按 7397（owner）自身 50% 基础生命上限结算（base='owner'），而非目标 10 亿血的 50%。"""
    ares, _ = _spirit(make_unit, entry_ids, handler_races, lingchu_races, 7397, 7, "0:7397", hp=4_044_420)
    whiteboard = make_dummy(team=0, slot=3, uid="0:wb", hp=1_000_000_000, element="27")
    whiteboard["job"] = "22"
    enemy = make_dummy(team=1, slot=0, uid="1:900", hp=5 * 10 ** 8)
    run = open_battle(make_battle([ares, whiteboard, enemy]))
    run.require()
    helpers.start_round(run, 1)
    run.unit("0:wb").vigour = 150
    # 7397 先进入圣盾形态，再以圣盾形态普攻（107398，no_attack）辅助高气势白板神攻
    run.engine.add_status("0:7397", Status(
        "圣盾形态", "E2E", tags=("正面",),
        params={"no_attack": 1, "form_skill_offset": 1},
    ), "E2E")
    helpers.act(run, "0:7397", "normal")
    assert run.shield("0:wb") == int(0.5 * 4_044_420), run.shield("0:wb")
