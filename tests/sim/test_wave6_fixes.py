# -*- coding: utf-8 -*-
"""Wave6 专项回归锁（2026-12-02）。

覆盖三件事：
1. 「己阵使用…精灵」计数口径统一（model.counted_relation）：上阵主精灵 + 契约/召唤计入，
   神使/克隆/异灵/天觉契约不计；女娲英雄技 306643 与 plugins 的 6 处谓词共用同一口径。
2. [抢占先机] 的立即回合**不消费**该单位的常规出手位（队首时同样成立）——Wave5 靶点 2
   指认的「advance=True 把常规出手位吃掉」在代码与行为上都不成立，这里用引擎级用例锁住。
3. [命运渺远] 的「回合数可叠加」是官方 EntryConfigXML 原文（诛命之力/命运领域·空），
   重复发放叠加解除计数，不是刷新成固定层数；锁住它是为了挡住「新发放重置为 3 层」的错误修法。
"""
from aoqi_sim import psychic_runtime
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import _add_weaver_hero_skill
from aoqi_sim.model import counted_relation
from aoqi_sim.plugins import matches
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


class U(object):
    """matches 条件求值用的最小单位桩（与 test_plugins.U 同形，补了属性/性别/速度）。"""

    def __init__(self, uid, team, slot, alive=True, relation=None, job=None, sex=None,
                 element=None, speed=0):
        self.uid, self.team, self.slot, self.alive = uid, team, slot, alive
        self.element, self.speed = element, speed
        self.spec = {"job": job, "relation": relation, "sex": sex, "element": element}


def _ctx(units, team=0, owner=None):
    return {"team": team, "owner": owner, "units": {unit.uid: unit for unit in units}}


# ---- 1. 计数口径 ----

def test_counted_relation_counts_contracts_only():
    assert counted_relation(None)
    assert counted_relation({"kind": "契约", "owner": "0:1"})
    assert counted_relation({"kind": "召唤", "owner": "0:1"})
    for kind in ("神使", "克隆", "异灵", "天觉契约"):
        assert not counted_relation({"kind": kind, "owner": "0:1"})


def _weaver_unit(team, uid, element, relation=None):
    return {"uid": uid, "team": team, "element": element, "relation": relation}


def test_weaver_hero_skill_counts_contract_units():
    """3 主精灵 + 1 契约 = 4 位神草/神无极：官文「己阵使用…精灵」口径应触发。"""
    units = [_weaver_unit(0, "0:1", "21"), _weaver_unit(0, "0:2", "27"),
             _weaver_unit(0, "0:3", "21"),
             _weaver_unit(0, "0:4", "27", {"kind": "契约", "owner": "0:1"})]
    result = _add_weaver_hero_skill(306643, units)
    assert result["active"] is True and result["counts"]["members"] == 4
    # 神使不产生独立出战单位，不计入

    attached = [_weaver_unit(0, "0:1", "21"), _weaver_unit(0, "0:2", "27"),
                _weaver_unit(0, "0:3", "21"),
                _weaver_unit(0, "0:4", "27", {"kind": "神使", "owner": "0:1"})]
    blocked = _add_weaver_hero_skill(306643, attached)
    assert blocked["active"] is False and blocked["counts"]["members"] == 3


def test_job_count_cmp_counts_contracts():
    gte = {"left": ["神盾"], "op": "gte", "right": ["神速", "神攻"]}
    main = [U("0:1", 0, 0, job=24), U("0:2", 0, 1, job=21), U("0:3", 0, 2, job=22)]
    assert not matches({"team.job_count_cmp": gte}, _ctx(main))
    with_contract = main + [U("0:4", 0, 3, job=24, relation={"kind": "契约", "owner": "0:1"})]
    assert matches({"team.job_count_cmp": gte}, _ctx(with_contract))
    with_attached = main + [U("0:4", 0, 3, job=24, relation={"kind": "神使", "owner": "0:1"})]
    assert not matches({"team.job_count_cmp": gte}, _ctx(with_attached))


def test_alive_god_element_kinds_counts_contracts_not_attached():
    cond = {"team.alive_god_element_kinds_gte": {"elements": ["21", "22", "23", "24"],
                                               "value": 4}}
    mains = [U("0:1", 0, 0, element="21"), U("0:2", 0, 1, element="22"),
             U("0:3", 0, 2, element="23")]
    assert not matches(cond, _ctx(mains))
    with_contract = mains + [U("0:4", 0, 3, element="24", relation={"kind": "契约", "owner": "0:1"})]
    assert matches(cond, _ctx(with_contract))
    with_attached = mains + [U("0:4", 0, 3, element="24", relation={"kind": "神使", "owner": "0:1"})]
    assert not matches(cond, _ctx(with_attached))


def test_team_sex_count_unified_on_counted_units():
    owner = U("0:1", 0, 0, sex="女")
    units = [owner, U("0:2", 0, 1, sex="女"),
             U("0:3", 0, 2, sex="女", relation={"kind": "契约", "owner": "0:1"}),
             U("0:4", 0, 3, sex="女", relation={"kind": "神使", "owner": "0:1"})]
    ctx = _ctx(units, owner=owner)
    assert matches({"owner.team_sex_count_gte": {"sex": "女", "count": 3}}, ctx)
    assert not matches({"owner.team_sex_count_gte": {"sex": "女", "count": 4}}, ctx)
    assert not matches({"owner.team_sex_count_lte": {"sex": "女", "count": 2}}, ctx)
    assert matches({"owner.team_sex_count_lte": {"sex": "男", "count": 0}}, ctx)


def test_same_element_count_counts_contracts():
    owner = U("0:1", 0, 0, element="25")
    units = [owner, U("0:2", 0, 1, element="25"),
             U("0:3", 0, 2, element="25", relation={"kind": "契约", "owner": "0:1"}),
             U("0:4", 0, 3, element="25", relation={"kind": "神使", "owner": "0:1"})]
    ctx = _ctx(units, owner=owner)
    assert matches({"owner.team_same_element_count_gte": 2}, ctx)
    assert not matches({"owner.team_same_element_count_gte": 3}, ctx)


def test_row_predicates_count_contracts():
    owner = U("0:1", 0, 0, element="21", speed=100)
    ally = U("0:2", 0, 1, element="22", speed=0)
    contract = U("0:3", 0, 3, element="23", speed=100,
                 relation={"kind": "契约", "owner": "0:1"})
    foe = U("1:1", 1, 0, element="24", speed=150)
    attached = U("0:4", 0, 6, element="25", speed=999,
                 relation={"kind": "神使", "owner": "0:1"})
    ctx = _ctx([owner, ally, contract, foe, attached], owner=owner)
    # 第 0 横排：己方 21/23（契约）+ 敌方 24 = 3 种；神使 25 不计
    assert matches({"both_sides.row_element_kinds_gte": 3}, ctx)
    assert not matches({"both_sides.row_element_kinds_gte": 4}, ctx)
    # 同横排速度：己方 100 + 契约 100 > 敌方 150；神使 999 不计（计入也只是更大）
    assert matches({"owner.row_speed_gt_enemy": True}, ctx)
    no_contract = _ctx([owner, ally, foe, attached], owner=owner)
    assert not matches({"owner.row_speed_gt_enemy": True}, no_contract)


# ---- 2. [抢占先机] 的立即回合不消费常规出手位 ----

def _hook_plugin(pid, when, cond, effects_list):
    return {"id": pid, "triggers": [{"when": when, "if": cond, "target": "自身",
                                       "filter": {}, "limit": None, "do": effects_list}]}


def test_preempt_head_keeps_regular_queue_slot():
    """队首单位持[抢占先机]：立即普攻后仍按常规队列放超杀（queue[0]==uid 的 advance=True 不吃队位）。"""
    holder = make_unit(0, 1, 0, hp=10 ** 9, pa=600, pd=0, md=0, speed=300,
                       start_vigour=130, max_vigour=150, plugins=["p_preempt"])
    ally = make_unit(0, 2, 1, hp=10 ** 9, pa=10, pd=0, md=0, speed=100)
    foe = make_unit(1, 3, 0, hp=10 ** 9, pa=10, pd=0, md=0, speed=100, race_id=6802)
    plugins = {"p_preempt": _hook_plugin(
        "p_preempt", "大回合开始", {"owner.alive": True},
        [{"effect": "加状态", "name": "抢占先机", "tags": ["灵初", "正面"], "max_stacks": 1}])}
    eng = Engine(make_input([holder, ally, foe]), plugins=plugins, handlers={})
    eng.begin()
    eng.add_status("1:3", Status("灵初被动", "测试"), "测试")
    eng._play_round(1)
    acts = [(e.get("actor"), e.get("kind"), e.get("from_queue")) for e in eng.log
            if e.get("type") == "出手" and e.get("round") == 1]
    assert acts[0] == ("0:1", "normal", False)              # 立即回合：强制普攻、非常规队列
    assert ("0:1", "ultimate", True) in acts                 # 常规出手位没有被消费
    assert [a for a in acts if a[0] == "0:1"] == [("0:1", "normal", False),
                                                   ("0:1", "ultimate", True)]


# ---- 3. [命运渺远] 回合数可叠加（官方原文） ----

def _psychic():
    return {"skill_id": 900001, "form": None,
            "spec": {"trigger": {"kind": "threshold", "n": 999}, "cap": 999,
                     "effect": {"shield": {"rate": 0.3, "base": "base_hp"},
                                "revive": {"rate": 0.3, "base": "base_hp"},
                                "clear": [], "form": False, "extra_turn": False},
                     "rules": []}}


def test_miaoyuan_stacking_accumulates_rounds():
    owner = make_unit(0, 1, 0)
    psychic = make_unit(1, 2, 0, hp=10 ** 6, psychic=_psychic())
    eng = Engine(make_input([owner, psychic]), plugins={}, handlers={})
    eng.halt_on_end = False
    eng.begin()
    psychic_runtime.install_control(eng, "1:2", "命运渺远", "测试", turns=2)
    assert eng.statuses.get("1:2", "命运渺远").stacks == 3      # 2 个完整回合后的下次开始时解除
    psychic_runtime.install_control(eng, "1:2", "命运渺远", "测试", turns=2)
    assert eng.statuses.get("1:2", "命运渺远").stacks == 6      # 官文「回合数可叠加」：不是刷新成 3
    for _ in range(3):
        eng.begin_turn(1)
    assert eng.statuses.get("1:2", "命运渺远").stacks == 3
    for _ in range(3):
        eng.begin_turn(1)
    assert not eng.statuses.has("1:2", "命运渺远")
