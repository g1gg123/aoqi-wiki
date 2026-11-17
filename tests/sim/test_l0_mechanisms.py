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
    """L0-连携 Q6 P1: 6496 的[回气储备]+[连携]发给赋能目标而非自身，且不走队列先于敌方插队出手。

    [回气储备] 的 110 点由**赋能目标**付（r30 真机判读，2026-11-17）⇒ 收件人要有自己的强化之力池；
    王者 6496 的池与本断言无关（付不起时只发[连携]，见 test_l1_plugin_gaps.py 的反向锁）。
    """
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
    u_ally["panel"]["强化之力"] = 110           # 付费方是赋能目标（r30）：池够 110 才会发[回气储备]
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


# ---------------------------------------------------------------- 2026-11-17 引擎/积木层审计（ENG-3/ENG-4/ENG-5/ENG-6）


def test_consume_status_without_charges_removes_whole_status():
    """ENG-3：没有「可触发次数」的状态按「整份消耗一次」处理，不再静默失败。

    审计探针：无 charges 的[连携储备] → 两个大回合共 8 条连携、状态始终不消失（CMD-07 P14）。
    可达性（2026-11-17 二轮修复订正，原写「现行语料不可达」是错的）：现行语料**可达**——
    [瞬杀] 由语句「获得[瞬杀]（持续1次攻击）」产生时没有 charges（clauses 只在原句带「N次」时补），
    固定 95 / regen 95 各 11 处（5 场：new-10-05-nmn-vs-sbn / new-10-05-尼莫妮vs女帝 / e21-e5 /
    e21-e8 / f21-e13），全部单段单目标；储备/种子/词条类产出点则都带 charges。
    该族的机制变化见 test_instant_kill_statement_path_without_charges_is_consumed_on_first_strike
    与 RULE_STATUS 的「按次数消耗类状态」；带 charges 的语义不变（逐次递减）。
    """
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200)
    u1 = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    eng = Engine(make_input([u0, u1]), plugins={}, handlers={})
    eng.begin()

    eng.add_status("0:1", Status("连携储备", "测试", tags=("灵初", "正面")), "测试")
    assert eng.statuses.has("0:1", "连携储备") and eng.statuses.get("0:1", "连携储备").charges is None
    eng.consume_status("0:1", "连携储备", "测试")
    assert not eng.statuses.has("0:1", "连携储备")
    assert [e for e in eng.log if e.get("type") == "状态结束" and e.get("name") == "连携储备"]

    eng.add_status("0:1", Status("连携储备", "测试", charges=2), "测试")
    eng.consume_status("0:1", "连携储备", "测试")
    assert eng.statuses.get("0:1", "连携储备").charges == 1
    eng.consume_status("0:1", "连携储备", "测试")
    assert not eng.statuses.has("0:1", "连携储备")


def test_link_reserve_without_charges_converts_only_once_per_action():
    """ENG-3（行为锁）：无 charges 的[连携储备]只在下一次出手结算后转换 1 次，不再每次出手重复转换。"""
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200)
    u1 = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    eng = Engine(make_input([u0, u1]), plugins={}, handlers={})
    eng.begin()
    eng.add_status("0:1", Status("连携储备", "测试", tags=("灵初", "正面")), "测试")

    eng._play_round(1)
    links = [e for e in eng.log if e.get("type") == "出手" and e.get("extra") == "连携"]
    assert len(links) == 1
    assert not eng.statuses.has("0:1", "连携储备")

    eng._play_round(2)
    links = [e for e in eng.log if e.get("type") == "出手" and e.get("extra") == "连携"]
    assert len(links) == 1                    # 第 2 大回合不再转换


def test_extra_turn_before_preempt_keeps_preempt_for_its_own_turn():
    """ENG-4：同一单位同大回合先有一个「完整回合后」额外回合、又持[抢占先机]时，
    强制普攻只落在抢占那个回合，不会被先到的立即回合抢走并提前消耗状态。

    审计探针 P13（单键覆盖）：第 1 个立即回合被强制普攻并消耗状态，真正的抢占回合反而按气势放超杀。
    可达性：需要同一单位同大回合既有额外完整回合又有[抢占先机] ⇒ 现行语料 0 场（抢占先机载体
    7580/7238/7505/7517 都没有额外完整回合来源）。
    """
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200, start_vigour=130,
                   plugins=["p_boot_extra"])
    u1 = make_unit(1, 2, 0, hp=100000, pa=10, pd=0, md=0, speed=100)
    plugins = {
        "p_boot_extra": _hook_plugin("p_boot_extra", "大回合开始", {"owner.alive": True},
                                     [{"effect": "额外回合", "when": "完整回合后"}],
                                     limit={"per_battle": 1}),
    }
    eng = Engine(make_input([u0, u1]), plugins=plugins, handlers={})
    eng.begin()
    eng.add_status("0:1", Status("抢占先机", "测试", tags=("灵初", "正面"), charges=1), "测试")
    eng._play_round(1)

    openers = [e.get("opener") for e in eng.log
               if e.get("type") == "完整回合开始" and e.get("team") == 0]
    assert openers[:2] == ["完整回合后额外完整回合", "抢占先机"]
    acts = [(e.get("actor"), e.get("kind"), e.get("from_queue")) for e in eng.log
            if e.get("type") == "出手" and e.get("actor") == "0:1" and e.get("round") == 1]
    # 第 1 个立即回合（钩子排的额外完整回合）按气势 130 放超杀；第 2 个（抢占）才是固定普攻
    assert acts[:2] == [("0:1", "ultimate", False), ("0:1", "normal", False)]
    assert not eng.statuses.has("0:1", "抢占先机")


def test_single_preempt_stack_forces_one_normal_turn_and_keeps_regular_slot():
    """[抢占先机] 1 份 = 1 次立即普攻，且不消耗同大回合的常规回合（r26-l0-preempt-v3 两场合同）。"""
    u_slow = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=50, start_vigour=130)
    u_fast = make_unit(1, 2, 0, hp=10000, pa=100, pd=0, md=0, speed=500)
    eng = Engine(make_input([u_slow, u_fast]), plugins={}, handlers={})
    eng.begin()
    eng.add_status("0:1", Status("抢占先机", "测试", tags=("灵初", "正面"), charges=1), "测试")
    eng._play_round(1)

    acts = [(e.get("actor"), e.get("kind"), e.get("from_queue"))
            for e in eng.log if e.get("type") == "出手"]
    assert acts == [("0:1", "normal", False), ("1:2", "normal", True), ("0:1", "ultimate", True)]
    assert not eng.statuses.has("0:1", "抢占先机")


def test_preempt_two_stacks_still_acts_once_pending_ruling():
    """ENG-1 现状锁（待裁定，不是机制正确性锁）：持 2 份[抢占先机]时当前只排 1 个立即普攻、状态整份移除。

    机制卡 L0-抢占先机 §2 明写「纯模拟保持『立即回合优先、一次普攻』，未建模、待验证」；
    219 场语料 0 例 31126/31127 持有者 ⇒ 在拿到「持 2 份 → 打 2 次立即普攻」的真机记录或
    官方原文直证前不改行为（RULE_STATUS 的「抢占先机」条目已登记）。将来若裁定要改，这条锁要同步改。
    """
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=50, start_vigour=130)
    u1 = make_unit(1, 2, 0, hp=10000, pa=100, pd=0, md=0, speed=500)
    eng = Engine(make_input([u0, u1]), plugins={}, handlers={})
    eng.begin()
    for _ in range(2):
        eng.add_status("0:1", Status("抢占先机", "测试", tags=("灵初", "正面"), charges=1), "测试")
    assert eng.statuses.get("0:1", "抢占先机").charges == 2

    eng._play_round(1)
    immediates = [e for e in eng.log if e.get("type") == "出手" and e.get("round") == 1
                  and e.get("actor") == "0:1" and e.get("from_queue") is False]
    assert len(immediates) == 1
    assert not eng.statuses.has("0:1", "抢占先机")

    eng._play_round(2)
    immediates = [e for e in eng.log if e.get("type") == "出手" and e.get("round") == 2
                  and e.get("actor") == "0:1" and e.get("from_queue") is False]
    assert immediates == []


def test_rule_status_locks_for_2026_11_17_engine_findings():
    """ENG-5 / ENG-6：RULE_STATUS 已补[连击]/[二段连击]条目，并把 links_allow_fresh_dead 标成「仅重放生效」。"""
    from aoqi_sim.rules import RULE_STATUS

    combo = RULE_STATUS["连击"]
    assert "无法叠加" in combo and "重选目标" in combo and "额外出手" in combo
    double = RULE_STATUS["二段连击"]
    assert "额外出手2次" in double and "2 段独立出手" in double and "待裁定" in double
    revive = RULE_STATUS["待发连携与复活"]
    assert "仅重放生效" in revive and "links_allow_fresh_dead" in revive and "纯模拟" in revive
    preempt = RULE_STATUS["抢占先机"]
    assert "份数未建模" in preempt and "31126/31127" in preempt
    assert "插件作者硬约束" in RULE_STATUS["连携储备"]


# ---------------------------------------------------------------- 2026-11-17 二轮修复（t6 审查 F1/F2/F5）


def test_replay_synthesized_extra_turn_keeps_opener_source():
    """F1（t6 审查，high）：重放自己合成 opener 时，「完整回合开始」仍要带引擎侧记下的来源名。

    机理：replay.py 不调用 _turn_opener、直接 begin_turn(opener="额外完整回合（战报）")，所以
    _current_opener_source 恒为 None；只有按队首记账回退取来源才能保留「通灵技 806898」这类标签
    （审查实测改前 trial-28-c 21 条、new-10-05-nmn-vs-sbn 31 条，t3 改后变 0 条）。
    """
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, pa=10, pd=0, md=0, speed=100)
    eng = Engine(make_input([u0, u1]), plugins={}, handlers={})
    eng.begin()
    eng.grant_extra_turn(0, "0:1", "完整回合后", "通灵技 806898")

    eng.begin_turn(0, "0:1", opener="额外完整回合（战报）")
    starts = [e for e in eng.log if e.get("type") == "完整回合开始"]
    assert starts[-1]["opener"] == "额外完整回合（战报）"
    assert starts[-1]["opener_source"] == "通灵技 806898"
    assert not eng._pending_turn_openers.get((0, "0:1"))


def test_regular_begin_turn_drops_only_the_preempt_mark():
    """F5（t6 审查，low）：begin_turn(opener="regular") 只丢掉与这一个常规回合对应的[抢占先机]记账，
    其余排队记账（通灵立即出手等）要留给后面真正的额外回合取来源——整键清空会把它们一次丢光。
    """
    u0 = make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200)
    u1 = make_unit(1, 2, 0, hp=10000, pa=10, pd=0, md=0, speed=100)
    eng = Engine(make_input([u0, u1]), plugins={}, handlers={})
    eng.begin()
    eng.grant_extra_turn(0, "0:1", "完整回合后", "通灵技 806898")      # 队首：通灵立即出手
    eng._mark_turn_opener(0, "0:1", "抢占先机", "抢占先机")             # 第二条：抢占先机

    eng.begin_turn(0, "0:1", opener="regular")
    entries = eng._pending_turn_openers.get((0, "0:1")) or []
    assert len(entries) == 2                     # 旧写法（整键 pop）会在这里全丢

    eng.begin_turn(0, "0:1", opener="额外完整回合（战报）")
    starts = [e for e in eng.log if e.get("type") == "完整回合开始"]
    assert starts[-1]["opener_source"] == "通灵技 806898"
    entries = eng._pending_turn_openers.get((0, "0:1")) or []
    assert [e["opener"] for e in entries] == ["抢占先机"]   # 抢占那条留给它自己的回合（ENG-4）

    # 对照：队首就是[抢占先机]时，这一个常规回合（重放把抢占回合当大回合首条记录）确实把它用掉
    eng2 = Engine(make_input([make_unit(0, 1, 0, hp=10000, pa=100, pd=0, md=0, speed=200),
                              make_unit(1, 2, 0, hp=10000, pa=10, pd=0, md=0, speed=100)]),
                  plugins={}, handlers={})
    eng2.begin()
    eng2._mark_turn_opener(0, "0:1", "抢占先机", "抢占先机")
    eng2.begin_turn(0, "0:1", opener="regular")
    assert not eng2._pending_turn_openers.get((0, "0:1"))


def test_instant_kill_statement_path_without_charges_is_consumed_on_first_strike():
    """F2（t6 审查，medium）：语句路径的[瞬杀]没有 charges（clauses 只为「N次」写法补），
    2026-11-17 ENG-3 兜底让它在首击被整份消耗；改前是静默失败、由「出手」到期移除。

    语料读数（本人复核，见说明文档 §8）：固定 95 / regen 95 各 11 处、5 场，全部单段单目标，
    逐动作实测固伤加成各只应用 1 次 ⇒ 机制无变化，只有「状态结束」的诊断字段从 reason=到期
    变成 source=技能号。一次攻击多段/多目标时是否只加成首击仍待裁定（RULE_STATUS「按次数消耗类状态」）。
    """
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7, pa=600, pd=0, md=100),
                             make_unit(1, 2, 0, hp=10 ** 7, pa=10, pd=100, md=100)]),
                 {}, handlers={})
    eng.add_status("0:1", Status("瞬杀", "技能 206567", params={"value": 3999999},
                                 duration={"unit": "出手", "left": 1}), "技能 206567")
    assert eng.statuses.get("0:1", "瞬杀").charges is None

    first = eng.strike("0:1", "1:2", 2, "技能 206567")
    ends = [e for e in eng.log if e.get("type") == "状态结束" and e.get("name") == "瞬杀"]
    assert len(ends) == 1
    assert ends[0].get("source") == "技能 206567" and "reason" not in ends[0]
    assert not eng.statuses.has("0:1", "瞬杀")

    second = eng.strike("0:1", "1:2", 2, "技能 206567")
    assert first == second + 3999999              # 第 2 段不再吃瞬杀固伤


def test_consume_status_inventory_matches_registered_names():
    """F2 防漂移锁：consume_status 的调用点状态名必须都在 engine.CONSUMED_STATUS_NAMES 里声明。

    t3 的错前提是「只扫储备类 5 名、就断言现行语料不可达」；这里直接从源码扫显式传名的调用点，
    新增一处没声明的消耗点就会变红，迫使作者按「是否有 charges」逐名核一遍。
    清单落在 engine.py 模块级常量（rules/ 不在 t9 的写面内，RULE_STATUS 文案同步留待下一轮）。
    """
    import io
    import os
    import re

    from aoqi_sim import engine as engine_mod

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    pattern = re.compile(r'consume_status\([^,()]+,\s*"([^"]+)"')
    found = set()
    for name in ("engine.py", "effects.py"):
        with io.open(os.path.join(root, "aoqi_sim", name), encoding="utf-8") as handle:
            found.update(pattern.findall(handle.read()))
    assert "瞬杀" in found and len(found) >= 10, sorted(found)

    declared = engine_mod.CONSUMED_STATUS_NAMES
    missing = sorted(n for n in found if n not in declared)
    assert not missing, "未声明到 engine.CONSUMED_STATUS_NAMES 的消耗点: %s" % missing
    # 动态传名的两处（「消耗状态」积木、结算欣欣蒸荣）不被上面的正则捕获，但它们也必须在清单里点名
    for name in ("欣欣蒸荣", "圣庭之种", "元素火种", "异灵超杀"):
        assert name in declared, name
    # [瞬杀] 的口径与语料读数必须写在 consume_status 的 docstring 里（防再现「储备类 5 名」的错误前提）
    doc = engine_mod.Engine.consume_status.__doc__ or ""
    assert "瞬杀" in doc and "首击" in doc and "待裁定" in doc
    assert "11 处" in doc and "5 场" in doc and "CONSUMED_STATUS_NAMES" in doc
