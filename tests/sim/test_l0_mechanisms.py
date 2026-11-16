# -*- coding: utf-8 -*-
"""L0 机制已证实项目的行为回归锁（2026-11-15 离线战报取证收口）。

覆盖：
1. L0-连携 Q4：[连携] 额外出手独立触发「出手后」效果（实证：`new-10-07-qiji+yisa` rl[35..36]、
   `new-10-05-nmn-vs-sbn`、`new-10-05-尼莫妮vs女帝`、`f21-e14-e15`、`e21-e5`）。
2. L0-连击与二段连击 Q2：原目标存活时，额外连击独立重选目标（实证：`n4-a-b-rhythm-1` #59->#60/#61）。
3. L0-连击与二段连击 Q3：[连击]/[二段连击] 额外出手独立触发「出手前」「出手后」（实证：`e21-e9` 6984、
   `trial-28-c` 7537、`new-10-06-xym-vs-xly+2垫子` 7390）。
4. L0-抢占先机 Q3：大回合开始授予[抢占先机]当回合生效（实证：`f21-e14-e15` #9、`new-10-07-青年秩序` #12）。
5. L0-常规队列与先手 Q1：镜像同速时 `team 0` 挑战方先手（实证：`f21-f3-c`、`b1-ji-mirror-1/2`）。
"""
from aoqi_sim.engine import Engine
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _trig(when, cond, effects, limit=None):
    return {"when": when, "if": cond, "target": "自身", "filter": {}, "limit": limit, "do": effects}


def _hook_plugin(pid, when, cond, effects, limit=None):
    return {"id": pid, "triggers": [_trig(when, cond, effects, limit=limit)]}


def test_link_extra_action_triggers_after_action_effects():
    """L0-连携 Q4：[连携] 触发的额外出手必须独立执行「出手后」触发器。"""
    u_ally = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200,
                       plugins=["p_link", "p_after"])
    u_enemy = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    plugins = {
        "p_link": _hook_plugin("p_link", "出手后", {"actor.is_owner": True},
                               [{"effect": "额外出手", "kind": "连携"}], limit={"per_battle": 1}),
        "p_after": _hook_plugin("p_after", "出手后", {"actor.is_owner": True},
                                [{"effect": "加状态", "name": "后效计数", "tags": ["正面"], "max_stacks": 10}]),
    }
    eng = Engine(make_input([u_ally, u_enemy]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)
    actions = [e for e in eng.log if e.get("type") == "出手" and e.get("actor") == "0:1"]
    assert [e.get("extra") for e in actions] == [None, "连携"]
    assert sum(s.stacks for s in eng.statuses.get_all("0:1", "后效计数")) == 2


def test_combo_reselects_target_when_original_target_survives():
    """L0-连击 Q2：首击命中带[集中]且未打死的目标并消耗[集中]后，额外连击重选自然目标而非锁定原目标。"""
    u0 = make_unit(0, 1, 0, hp=10000, pa=600, pd=0, md=0, speed=200, plugins=["p_combo"])
    u_natural = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    u_focused = make_unit(1, 3, 2, hp=100000, pa=10, pd=0, md=0, speed=90)
    plugins = {
        "p_combo": _hook_plugin("p_combo", "出手后",
                                {"actor.is_owner": True, "owner.no_status": "_combo_once"},
                                [{"effect": "额外出手", "kind": "二段连击"},
                                 {"effect": "加状态", "name": "_combo_once", "tags": ["正面"]}],
                                limit={"per_battle": 1}),
    }
    eng = Engine(make_input([u0, u_natural, u_focused]), plugins=plugins, handlers={})
    eng.begin()
    eng.add_status("1:3", Status("集中", "测试", tags=("灵初", "正面"),
                                 duration={"unit": "受击", "left": 1}), "测试")
    eng._play_round(1)
    hits = [e.get("target") for e in eng.log if e.get("type") == "伤害" and e.get("actor") == "0:1"]
    assert hits == ["1:3", "1:2", "1:2"]
    assert eng.units["1:3"].alive


def test_combo_extra_action_independently_triggers_pre_and_post_effects():
    """L0-连击 Q3：[连击] 额外出手必须独立触发「出手前」「出手后」效果。"""
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200, plugins=["p_combo", "p_pre_post"])
    u1 = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    plugins = {
        "p_combo": _hook_plugin("p_combo", "出手后",
                                {"actor.is_owner": True, "owner.no_status": "_combo_once"},
                                [{"effect": "额外出手", "kind": "连击"},
                                 {"effect": "加状态", "name": "_combo_once", "tags": ["正面"]}],
                                limit={"per_battle": 1}),
        "p_pre_post": {"id": "p_pre_post", "triggers": [
            _trig("出手前", {"actor.is_owner": True},
                  [{"effect": "加状态", "name": "预标记", "tags": ["正面"], "max_stacks": 10}]),
            _trig("出手后", {"actor.is_owner": True},
                  [{"effect": "改气势", "value": 25}]),
        ]},
    }
    eng = Engine(make_input([u0, u1]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)
    actions = [e for e in eng.log if e.get("type") == "出手" and e.get("actor") == "0:1"]
    assert [e.get("extra") for e in actions] == [None, "连击"]
    post_vgs = [e for e in eng.log if e.get("type") == "气势" and e.get("source") == "插件 p_pre_post"]
    assert len(post_vgs) == 2
    assert sum(s.stacks for s in eng.statuses.get_all("0:1", "预标记")) == 2


def test_round_start_preempt_activates_in_same_round():
    """L0-抢占先机 Q3：大回合开始授予的[抢占先机]在当前大回合立即插队先于常规队列出手。"""
    u_slow = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=50, plugins=["p_rs_preempt"])
    u_fast = make_unit(1, 2, 0, hp=10000, pa=100, pd=0, md=0, speed=500)
    plugins = {
        "p_rs_preempt": _hook_plugin("p_rs_preempt", "大回合开始", {"owner.alive": True},
                                     [{"effect": "加状态", "name": "抢占先机", "tags": ["灵初", "正面"]}]),
    }
    eng = Engine(make_input([u_slow, u_fast]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)
    actions = [(e.get("actor"), e.get("from_queue")) for e in eng.log if e.get("type") == "出手"]
    # 队0总速50 < 队1总速500，但队0 大回合开始得[抢占先机] -> (0:1, from_queue=False) 排最前
    assert actions == [("0:1", False), ("1:2", True), ("0:1", True)]


def test_equal_team_speed_gives_first_turn_to_challenger_team_0():
    """L0-常规队列 Q1：双方全阵总速度相等时挑战方（team 0）先手。"""
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=1541)
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=0, md=0, speed=1541)
    eng = Engine(make_input([u0, u1], challenger=0), plugins={}, handlers={})
    eng.begin()
    eng._play_round(1)
    actions = [e.get("actor") for e in eng.log if e.get("type") == "出手"]
    assert actions[0] == "0:1"


def test_link_to_empowered_ally_with_6496_fires_before_opponent():
    """L0-连携 Q6 P1: 6496 的[回气储备]+[连携]发给赋能目标而非自身，且不走队列先于敌方插队出手。"""
    from aoqi_sim.plugins import load_dir

    u_6496 = make_unit(
        0, 1, 0, speed=300, start_vigour=100, hp=10 ** 6, race_id=6496,
        plugins=["精灵:6496:幻梦成真"],
    )
    u_6496["panel"]["强化之力"] = 220
    u_ally = make_unit(
        0, 2, 1, speed=100, start_vigour=0, hp=10 ** 6, race_id=6510,
        plugins=[{"id": "元素技:506496", "params": {"caster": "0:1"}}],
    )
    u_enemy = make_unit(1, 3, 0, speed=250, start_vigour=0, hp=10 ** 6)

    inp = make_input([u_6496, u_ally, u_enemy])
    inp["sources"] = {
        "formation_code": {
            "element_skills": [
                {"skill_id": 506496, "caster_uid": "0:1", "target_uid": "0:2"}
            ]
        }
    }
    eng = Engine(inp, plugins=load_dir("plugins"), handlers={})
    eng.begin()
    eng._play_round(1)

    actions = [ev for ev in eng.log if ev.get("type") == "出手"]
    assert [ev["actor"] for ev in actions] == ["0:1", "0:2", "1:3", "0:2"]
    assert [ev["extra"] for ev in actions] == [None, "连携", None, None]
    reserve_gains = [
        ev["unit"]
        for ev in eng.log
        if ev.get("type") == "状态"
        and ev.get("name") == "回气储备"
        and ev.get("outcome") in ("added", "stacked", "refreshed")
    ]
    assert reserve_gains == ["0:2"]


def test_combo_does_not_stack_while_already_in_combo():
    """L0-连击与二段连击 Q1: 已在[连击]过程中通过[回气储备]回满气势再开大获得[连击]时，不会叠加第3段出手。"""
    plugins = {
        "测试:开战回气储备": _hook_plugin(
            "测试:开战回气储备",
            "开战",
            {},
            [{"effect": "加状态", "name": "回气储备", "charges": 1, "tags": ["正面", "灵初"]}],
        ),
        "测试:大招连击": _hook_plugin(
            "测试:大招连击",
            "出手结算后",
            {"actor.is_owner": True, "skill.kind": "ultimate"},
            [{"effect": "额外出手", "kind": "连击"}],
        ),
    }
    u0 = make_unit(
        0, 1, 0, speed=300, start_vigour=100, hp=10 ** 6,
        plugins=["测试:开战回气储备", "测试:大招连击"],
    )
    u1 = make_unit(1, 2, 0, speed=100, start_vigour=0, hp=10 ** 6)

    eng = Engine(make_input([u0, u1]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)

    actions = [ev for ev in eng.log if ev.get("type") == "出手"]
    assert [(ev["actor"], ev["kind"], ev["extra"]) for ev in actions] == [
        ("0:1", "ultimate", None),
        ("0:1", "ultimate", "连击"),
        ("1:2", "ultimate", None),
    ]


def test_psychic_r2_boost_triggers_when_two_speed_allies_act_in_same_round():
    """L0-通灵 Q1: 同完整回合内同位神速连击两次只+2魂；2位不同神速同回合出手(+6强化档)触发。"""
    psychic_spec = {
        "trigger": {"kind": "threshold", "n": 99},
        "effect": [],
        "rules": [
            {
                "type": "回合内出手",
                "filter": {"job": "神速"},
                "n": 2,
                "boost": {"count": 2, "n": 6},
            }
        ],
    }

    link_trig = _trig(
        "出手结算后",
        {"actor.is_owner": True, "skill.kind": "ultimate"},
        [{"effect": "额外出手", "kind": "连携"}],
    )
    link_trig["target"] = "己阵随机1位神速其他精灵"
    plugins = {
        "测试:大招连击": _hook_plugin(
            "测试:大招连击",
            "出手结算后",
            {"actor.is_owner": True, "skill.kind": "ultimate"},
            [{"effect": "额外出手", "kind": "连击"}],
        ),
        "测试:全队神速连携": {"id": "测试:全队神速连携", "triggers": [link_trig]},
    }

    # Case A: 单神速连击 2 次 -> 按不重复单位计只 +2
    a_p = make_unit(
        0, 1, 0, speed=300, start_vigour=100, hp=10 ** 6, job=21,
        plugins=["测试:大招连击"],
        psychic={"skill_id": 220481, "spec": psychic_spec, "form": None},
    )
    a_e = make_unit(1, 9, 0, speed=100, start_vigour=0, hp=10 ** 6)
    eng_a = Engine(
        make_input([a_p, a_e], active_psychic={"0": 220481, "1": None}),
        plugins=plugins,
        handlers={},
    )
    eng_a.begin()
    eng_a._play_round(1)
    soul_deltas_a = [
        ev["after"] - ev["before"]
        for ev in eng_a.log
        if ev.get("type") == "阵营资源"
        and ev.get("team") == 0
        and ev.get("resource") == "通灵之魂"
    ]
    assert soul_deltas_a == [2]
    assert eng_a.resources[0]["通灵之魂"]["value"] == 2

    # Case B: 2 位不同神速同回合经[连携]先后出手 -> 触发 R2 +6 强化档
    b_p1 = make_unit(
        0, 1, 0, speed=300, start_vigour=100, hp=10 ** 6, job=21,
        plugins=["测试:全队神速连携"],
        psychic={"skill_id": 220481, "spec": psychic_spec, "form": None},
    )
    b_p2 = make_unit(0, 2, 1, speed=150, start_vigour=0, hp=10 ** 6, job=21)
    b_e = make_unit(1, 9, 0, speed=200, start_vigour=0, hp=10 ** 6)
    eng_b = Engine(
        make_input([b_p1, b_p2, b_e], active_psychic={"0": 220481, "1": None}),
        plugins=plugins,
        handlers={},
    )
    eng_b.begin()
    eng_b._play_round(1)
    # 0:1(大招) 连携 0:2(普攻) 在第1完整回合内计 +6；之后 0:2 在第2完整回合单人出手计 +2 -> 共 8
    soul_deltas = [
        ev["after"] - ev["before"]
        for ev in eng_b.log
        if ev.get("type") == "阵营资源"
        and ev.get("team") == 0
        and ev.get("resource") == "通灵之魂"
    ]
    assert soul_deltas[:2] == [6, 2]
    assert eng_b.resources[0]["通灵之魂"]["value"] == 8


def test_recoil_reserve_refills_vigour_to_100_and_consumes_one_charge():
    """L0-回气储备：气势不足 100 且持有[回气储备]时，出手选技能前补至 100 释放超杀并消耗 1 次。"""
    u_ally = make_unit(
        0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200, start_vigour=100,
        plugins=["p_reserve_link"],
    )
    u_enemy = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    plugins = {
        "p_reserve_link": _hook_plugin(
            "p_reserve_link",
            "出手结算后",
            {"actor.is_owner": True, "skill.kind": "ultimate"},
            [
                {"effect": "加状态", "name": "回气储备", "tags": ["灵初", "正面"], "max_stacks": 1, "charges": 1},
                {"effect": "额外出手", "kind": "连携"},
            ],
            limit={"per_battle": 1},
        ),
    }
    eng = Engine(make_input([u_ally, u_enemy]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)
    actions = [e for e in eng.log if e.get("type") == "出手" and e.get("actor") == "0:1"]
    assert [(e.get("kind"), e.get("extra")) for e in actions] == [("ultimate", None), ("ultimate", "连携")]
    assert not eng.statuses.has("0:1", "回气储备")
    refills = [e for e in eng.log if e.get("type") == "气势" and e.get("unit") == "0:1" and e.get("source") == "回气储备"]
    assert len(refills) == 1
    assert refills[0]["before"] == 0 and refills[0]["after"] == 100


def test_link_5_grant_events_6_grants_all_execute_within_team_round():
    """L0-连携 Q2（r26-l0-link-q2）：同一完整回合 5 个独立授予事件（共 6 份）全部兑现，不被事件<=4（R2）截断。"""
    p1 = _hook_plugin("测试:1次连携A", "出手结算后", {"actor.is_owner": True, "skill.kind": "ultimate"},
                      [{"effect": "额外出手", "kind": "连携"}], limit={"per_round": 1})
    p2 = _hook_plugin("测试:2次连携", "出手结算后", {"actor.is_owner": True, "skill.kind": "ultimate"},
                      [{"effect": "额外出手", "kind": "连携"}, {"effect": "额外出手", "kind": "连携"}],
                      limit={"per_round": 1})
    plugins = {"测试:1次连携A": p1, "测试:2次连携": p2}

    allies = [
        make_unit(0, i + 1, i, speed=500 - i * 10, start_vigour=100, hp=10 ** 6,
                  plugins=["测试:1次连携A" if i < 4 else "测试:2次连携"])
        for i in range(5)
    ]
    enemy = make_unit(1, 9, 0, speed=100, start_vigour=0, hp=10 ** 9)

    eng = Engine(make_input(allies + [enemy]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)

    extra_links = [
        ev for ev in eng.log
        if ev.get("type") == "出手" and ev.get("actor", "").startswith("0:") and ev.get("extra") == "连携"
    ]
    assert [ev["actor"] for ev in extra_links] == ["0:1", "0:2", "0:3", "0:4", "0:5", "0:5"]


def test_mid_round_preempt_is_not_consumed_on_normal_turn_and_fires_next_round():
    """L0-抢占先机 Q2（r26-l0-preempt-v3）：回合途中获得的[抢占先机]不在本回合常规回合消耗，留到下一大回合初插队普攻。"""
    u_slow = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=50, start_vigour=130)
    u_fast = make_unit(1, 2, 0, hp=10000, pa=100, pd=0, md=0, speed=500, start_vigour=0,
                       plugins=["p_mid_preempt"])
    plugins = {
        "p_mid_preempt": {
            "id": "p_mid_preempt",
            "triggers": [{
                "when": "出手后",
                "if": {"actor.is_owner": True},
                "target": "目标",
                "filter": {},
                "limit": {"per_battle": 1},
                "do": [{"effect": "加状态", "name": "抢占先机", "tags": ["灵初", "正面"]}],
            }],
        },
    }
    eng = Engine(make_input([u_slow, u_fast]), plugins=plugins, handlers={})
    eng.begin()
    eng._play_round(1)
    r1_actions = [(e.get("actor"), e.get("kind"), e.get("from_queue"))
                  for e in eng.log if e.get("type") == "出手" and e.get("round") == 1]
    assert r1_actions == [("1:2", "normal", True), ("0:1", "ultimate", True)]
    assert eng.statuses.has("0:1", "抢占先机")

    eng._play_round(2)
    r2_actions = [(e.get("actor"), e.get("kind"), e.get("from_queue"))
                  for e in eng.log if e.get("type") == "出手" and e.get("round") == 2]
    assert r2_actions == [("0:1", "normal", False), ("1:2", "ultimate", True), ("0:1", "normal", True)]
    assert not eng.statuses.has("0:1", "抢占先机")


def test_first_team_and_slot_order_persist_when_deaths_invert_alive_speed():
    """L0-常规队列与先手 Q2（18 场精确阵亡反转 + 全库 462 场 0 队列重排）：
    战中快方减员导致存活全队速度之和反落后于慢方后，第 2 大回合先手方与同队槽位队列均不重排。"""
    u0_front = make_unit(0, 1, 0, hp=50, pa=100, pd=0, md=0, speed=1618)
    u0_back = make_unit(0, 2, 1, hp=10000, pa=100, pd=0, md=0, speed=1534)
    u1_front = make_unit(1, 3, 0, hp=10000, pa=500, pd=0, md=0, speed=1498)
    u1_back = make_unit(1, 4, 1, hp=10000, pa=100, pd=0, md=0, speed=1549)
    eng = Engine(make_input([u0_front, u0_back, u1_front, u1_back], challenger=0), plugins={}, handlers={})
    eng.begin()

    eng._play_round(1)
    r1_actors = [e.get("actor") for e in eng.log if e.get("type") == "出手" and e.get("round") == 1]
    # 开战 队0 总速 3152 > 队1 3047：队0 先手；同队严格按槽位序（1:3 speed=1498 先于 1:4 speed=1549）
    assert r1_actors == ["0:1", "1:3", "0:2", "1:4"]
    assert not eng.units["0:1"].alive

    # 进入第 2 大回合：队0 仅剩存活速度 1534 < 队1 存活总速 3047，但先手方仍维持队0
    eng._play_round(2)
    r2_actors = [e.get("actor") for e in eng.log if e.get("type") == "出手" and e.get("round") == 2]
    assert r2_actors == ["0:2", "1:3", "1:4"]


def test_status_stat_changes_do_not_alter_slot_queue_order():
    """L0-常规队列与先手 Q2：双防/属性状态修改及深槽位更高初始速度均不重排同队常规队列（始终按 slot）。"""
    u_slow_slot0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=100)
    u_fast_slot1 = make_unit(0, 2, 2, hp=10000, pa=100, pd=0, md=0, speed=900)
    u_enemy = make_unit(1, 3, 0, hp=100000, pa=10, pd=0, md=0, speed=5000)
    eng = Engine(make_input([u_slow_slot0, u_fast_slot1, u_enemy], challenger=0), plugins={}, handlers={})
    eng.begin()
    eng.add_status("0:1", Status("双防提升", "测试", tags=("正面",),
                                 params={"value": 0.5}), "测试")
    eng._play_round(1)
    r1_team0 = [e.get("actor") for e in eng.log
                if e.get("type") == "出手" and e.get("round") == 1 and str(e.get("actor", "")).startswith("0:")]
    assert r1_team0 == ["0:1", "0:2"]


def _element_506496_engine(target_race, king_power, target_tags=()):
    """真实 506496 元素技 + 6496 精灵插件的最小开战场景（不经过插件文件改动）。"""
    from aoqi_sim.plugins import load_dir

    king = make_unit(0, 1, 0, hp=10 ** 6, speed=300, race_id=6496,
                     plugins=["精灵:6496:幻梦成真"])
    king["panel"]["强化之力"] = king_power
    target = make_unit(0, 2, 1, hp=10 ** 6, speed=100, race_id=target_race,
                       plugins=[{"id": "元素技:506496", "params": {"caster": "0:1"}}],
                       tags=list(target_tags))
    enemy = make_unit(1, 3, 0, hp=10 ** 6, speed=250)
    inp = make_input([king, target, enemy])
    inp["sources"] = {"formation_code": {"element_skills": [
        {"skill_id": 506496, "caster_uid": "0:1", "target_uid": "0:2"}]}}
    eng = Engine(inp, plugins=load_dir("plugins"), handlers={})
    eng.begin()
    return eng


def test_element_506496_non_dream_target_gets_no_power_and_no_reserve():
    """L0 r26：506496 对非梦之队 7514 只加[幻梦成真]/标签，不赋 220 强化之力；206496 不能挂[回气储备]。"""
    eng = _element_506496_engine(7514, 0)
    target = eng.units["0:2"]
    assert "灵初梦之队" in target.tags
    assert eng.statuses.has("0:2", "幻梦成真")
    assert eng.powers[("0:2", "强化之力")] == 0

    eng.current_kind = "ultimate"
    eng.fire("出手结算后", actor=eng.units["0:1"])
    assert not eng.statuses.has("0:2", "回气储备")


def test_element_506496_dream_target_gets_220_power_and_can_take_reserve():
    """L0 r26 正对照：506496 对灵初梦之队 6510 赋 220 强化之力；206496 可正常挂[回气储备]。"""
    eng = _element_506496_engine(6510, 110, target_tags=("灵初梦之队",))
    target = eng.units["0:2"]
    assert eng.powers[("0:2", "强化之力")] == 220
    assert not eng.statuses.has("0:2", "幻梦成真")

    eng.current_kind = "ultimate"
    eng.fire("出手结算后", actor=eng.units["0:1"])
    assert eng.statuses.has("0:2", "回气储备")



