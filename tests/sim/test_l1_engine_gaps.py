# -*- coding: utf-8 -*-
"""L1 五卡审计（docs/research/2026-11-17-L1实现差距审计.md）里「引擎/积木层」可离线落地项的回归锁。

本轮 L1 只有一条实现缺口 G1（4819 普攻 104819 的被动 3「每个大回合开始时立刻普攻 1 次」），
它本身是**翻译/装配层**缺口（clauses.py 的句式 + 子句插件，属 impl-plugins 写面）；引擎侧的积木
（[抢占先机] + begin_round 的 grant_now/armed + choose_kind 的强制普攻）早已存在，先例是
plugins/hero/307517-时轮溯宇.json 与 plugins/spirits/SP/7238-天刑罪裁龙尊.json。

所以本文件锁两件事：
1. G1 的**引擎侧合同**：非灵初、maxPower=150 的单位在大回合开始获得[抢占先机]后，当回合立刻普攻
   +50（130→180），随后同一大回合的常规回合按 180 放超杀清零（r28 #9/#13/#15 的 130→180→0 链）。
   impl-plugins 把 4819 的句子翻成「大回合开始 → 加状态 抢占先机」后应逐条复现。
2. L1 三条「口径待裁定」（A2 灵初回满判据 vs 变身来源判据 / A3 回气储备 100 门槛 / A4 闪避灵力
   未取整与钩子先后）已在 RULE_STATUS 里登记、行为未改。
"""
from aoqi_sim import effects
from aoqi_sim.engine import Engine
from aoqi_sim.rules import RULE_STATUS
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def _hook_plugin(pid, when, cond, effects_list, limit=None):
    return {"id": pid, "triggers": [{"when": when, "if": cond, "target": "自身", "filter": {},
                                     "limit": limit, "do": effects_list}]}


def test_g1_4819_round_start_preempt_chain_130_180_0():
    """G1 引擎侧合同（r28 l1-passive-q3-6802-150-1 的 #9/#13/#15）：4819 类替身复现 130→180→0。

    4819 是非灵初、图鉴 maxPower=150（ultSuperSkillNo>0）；R1 开战气势 50 + 起始气势 80 = 130。
    大回合开始获得[抢占先机] → 立即插队普攻（非灵初普攻自身 +50 → 180），该次不占常规回合；
    随后同一大回合的常规回合按 180 放超杀并清零（战报 att_vgs=-180）。
    受击侧用灵初靶（战报同场是灵初 6802）：攻击者灵初且目标已满自身 max_vigour 时不加气势，
    这样 0:1 的气势台阶只有 130→180→0，与 r28 的读法一致。
    """
    u_4819 = make_unit(0, 1, 0, hp=10 ** 9, pa=600, pd=0, md=0, speed=300,
                       start_vigour=80, max_vigour=150, plugins=["p_4819"])
    u_lingchu = make_unit(1, 2, 0, hp=10 ** 9, pa=10, pd=0, md=0, speed=100, race_id=6802)
    plugins = {
        "p_4819": _hook_plugin(
            "p_4819", "大回合开始", {"owner.alive": True},
            [{"effect": "加状态", "name": "抢占先机", "tags": ["灵初", "正面"], "max_stacks": 1}]),
    }
    eng = Engine(make_input([u_4819, u_lingchu]), plugins=plugins, handlers={})
    eng.begin()
    eng.add_status("1:2", Status("灵初被动", "测试"), "测试")
    assert eng.units["0:1"].vigour == 130 and eng._max_vigour(eng.units["0:1"]) == 150

    eng._play_round(1)
    acts = [(e.get("actor"), e.get("kind"), e.get("from_queue")) for e in eng.log
            if e.get("type") == "出手" and e.get("round") == 1]
    assert acts == [("0:1", "normal", False), ("1:2", "normal", True), ("0:1", "ultimate", True)]
    vigour = [(e.get("before"), e.get("after")) for e in eng.log
              if e.get("type") == "气势" and e.get("unit") == "0:1"]
    assert vigour == [(130, 180), (180, 0)]
    assert not eng.statuses.has("0:1", "抢占先机")

    # 被动 3 是「每个大回合开始时」：第 2 大回合再获得一份、再立刻普攻一次（不是一次性）
    eng._play_round(2)
    acts2 = [(e.get("actor"), e.get("kind"), e.get("from_queue")) for e in eng.log
             if e.get("type") == "出手" and e.get("round") == 2]
    assert acts2[0] == ("0:1", "normal", False)
    assert not eng.statuses.has("0:1", "抢占先机")


def test_g1_no_new_extra_kind_required_preempt_is_the_block():
    """ENG-2 取舍锁（队长 2026-11-17 口径）：不新增「立刻普攻」类积木。

    「大回合开始立刻普攻 N 次」用既有 [抢占先机] + begin_round/choose_kind 三件套实现；
    effects.EXTRA_KINDS / TURN_WHEN 保持六类/三档。若将来有人另加一套平行积木，这条锁会先红。
    """
    assert effects.EXTRA_KINDS == ("连击", "二段连击", "连携", "连续出手", "跟随出手", "随从超杀")
    assert effects.TURN_WHEN == ("大回合初", "完整回合后", "大回合末")


def test_l1_pending_rulings_registered_in_rule_status():
    """L1 审计的三条「口径待裁定」已登记到 RULE_STATUS，行为未改（只登记、不排工期）。"""
    a2 = RULE_STATUS["灵初被动气势"]
    assert "待裁定（2026-11-17 L1 审计 A2）" in a2 and "变身来源" in a2
    a3 = RULE_STATUS["回气储备与超杀封印"]
    assert "待裁定（2026-11-17 L1 审计 A3）" in a3 and "_max_vigour" in a3
    a4 = RULE_STATUS["闪避灵力"]
    assert "待裁定（2026-11-17 L1 审计 A4" in a4 and "不取整" in a4
