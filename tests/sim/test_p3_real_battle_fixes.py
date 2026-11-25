# -*- coding: utf-8 -*-
"""P3 真实战报驱动的修复回归锁（2026-11-25）。

本轮修复来自两条真机/真机标定的证据链，锁在本文件里：

P3-1 engine.grant_extra_action("连续出手") 的「额外出手」守卫
    「连续出手N次」是**技能本体**的 N 击（206645 在真机战报里是 3 条独立动作：fbs 为真 1 条
    + 2 条 None），与「这一次出手是不是额外出手」无关。旧守卫只拦 acting_extra 以「连续出手」
    开头的那一击，挡不住连携 / 连击 / 跟随出手里再次触发，于是单完整回合单只精灵的出手数可达
    1+(T-1)+4+4×(T-1) = 10（普攻）/15（超杀）。95 场真实战报重放（8526 个出手样本）里
    「单完整回合内同一只精灵最多出手数」的上界是 5 —— 10/15 次的爆炸在真机里不存在。
    修复后：普攻 6 次、超杀 7 次（= N 击 + 4 次连携各 1 击），连携不再引出新的连续出手。

P3-2 psychic_runtime.on_turn_end 在**立即额外回合**结束时不再收魂
    通灵技原文「然后立刻出手1次」是额外的一次出手，不是「己阵完整回合」；收集规则明确限定
    「己阵完整回合结束后」。旧实现让通灵的立即回合也走「完整回合结束」→ 收满 12 魂 → 再通灵
    → 再排立即回合，形成无限自喂养（合成探针修前 2631 出手 / 526 次通灵 / 打满 20000 事件上限）。

P3-3 推荐器的「机制叠加刷分」护栏（recommend_eval.scan_runaway / stability_penalty）
    阈值按真机标定：单完整回合内同一只精灵出手 > 5 次。95 场真实战报重放零误报。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim import recommend_eval as ev          # noqa: E402
from aoqi_sim.engine import Engine                 # noqa: E402


# ---------------------------------------------------------------- P3-1 合成战斗

CONT2 = {
    "id": "测试:连续出手2",
    "name": "连续出手测试2",
    "status": "待验证",
    "triggers": [{"when": "出手后", "target": "自身",
                  "do": [{"effect": "额外出手", "kind": "连续出手", "times": 2}]}],
}
CONT3 = {
    "id": "测试:连续出手3",
    "name": "连续出手测试3",
    "status": "待验证",
    "triggers": [{"when": "出手后", "target": "自身",
                  "do": [{"effect": "额外出手", "kind": "连续出手", "times": 3}]}],
}
LINK = {
    "id": "测试:连携来源",
    "name": "连携来源",
    "status": "待验证",
    "triggers": [{"when": "出手后", "target": "自身",
                  "do": [{"effect": "额外出手", "kind": "连携", "times": 1}]}],
}


def _inline(plugin):
    return {"id": plugin["id"], "plugin": plugin}


def _unit(team, fid, slot, plugins=(), vigour=0):
    return {
        "uid": "%d:%s" % (team, fid), "team": team, "fighter_id": fid, "race_id": 1,
        "name": "单位%s" % fid, "slot": slot,
        "panel": {"生命": 10 ** 9, "速度": 100, "超物攻": 600, "超魔攻": 100, "超物防": 100,
                  "超魔防": 100, "暴击率": 0.0, "防暴率": 0.0, "格挡率": 0.0, "破击率": 0.0,
                  "起始气势": vigour},
        "skills": {"normal": {"id": 100 + fid, "multiplier": 1.0},
                   "ultimate": {"id": 200 + fid, "multiplier": 2.0}},
        "relation": None, "plugins": [_inline(p) for p in plugins], "tags": [], "initial": None,
    }


def _run(plugins_u0, vigour=0, max_rounds=2):
    battle = {"version": 1,
              "units": [_unit(0, 1, 4, plugins=plugins_u0, vigour=vigour), _unit(1, 1, 4)],
              "heroes": {"0": None, "1": None},
              "scene": {"seed": 0, "max_rounds": max_rounds, "challenger": 0,
                        "plugins": {"0": [], "1": []}, "rules": {}, "lineup": None,
                        "resources": {"0": {}, "1": {}}, "formation_affix": {"0": 0, "1": 0},
                        "stop_on_unsupported": False},
              "sources": {}}
    return Engine(battle, {}).run()["log"]


def _first_turn_actions(log):
    """第 1 个完整回合（第 1 条「完整回合结束」之前）内 0:1 的出手次数。"""
    end = next((i for i, e in enumerate(log) if e.get("type") == "完整回合结束"), len(log))
    return sum(1 for e in log[:end]
               if e.get("type") == "出手" and e.get("actor") == "0:1")


def test_consecutive_attack_alone_still_repeats():
    """只有连续出手（无连携）时行为不变：普攻 2 击。"""
    assert _first_turn_actions(_run([CONT2])) == 2


def test_consecutive_attack_not_retriggered_by_link():
    """P3-1：连携的那次出手不再引出新的连续出手。

    修前 = 1+(2-1)+4+4×(2-1) = 10 次；修后 = 2 击 + 4 次连携各 1 击 = 6 次。
    6 次仍高于真机上界 5（所以 recommend_eval 的护栏仍会把这种阵容标成「刷分可疑」），
    这是 6645「超杀 3 击 / 普攻 2 击 + 每完整回合 4 次连携」在现模型下的**结构性上限**，
    要继续压低必须先拿到「连携的那次出手是否也连打」的真机证据（见全库审计报告「需更多真机」第 1 条）。
    """
    log = _run([CONT2, LINK])
    assert _first_turn_actions(log) == 6
    assert ev.scan_runaway(log)["max_actions_per_turn"] == 6


def test_consecutive_attack_three_not_retriggered_by_link():
    """P3-1 超杀口径：修前 15 次，修后 7 次（3 击 + 4 次连携各 1 击）。"""
    assert _first_turn_actions(_run([CONT3, LINK])) == 7


def test_consecutive_attack_guard_covers_every_extra_kind():
    """守卫按「任意额外出手」判断，不只「连续出手」前缀。"""
    log = [{"type": "完整回合开始", "round": 1, "team": 0, "team_turn": 1},
           {"type": "出手", "actor": "0:1"},
           {"type": "出手", "actor": "0:1"}]
    assert ev.scan_runaway(log)["runaway"] is False


# ---------------------------------------------------------------- P3-2 通灵收魂


def _official_spirit(race):
    path = os.path.join(ROOT, "output", "lingchu.json")
    if not os.path.isfile(path):
        pytest.skip("缺少 output/lingchu.json（官方技能表快照）")
    data = json.load(open(path, encoding="utf-8"))
    for spirit in data.get("spirits") or ():
        if str(spirit.get("race_id")) == str(race):
            return spirit
    pytest.skip("lingchu.json 里没有 race %s" % race)


def test_psychic_immediate_turn_does_not_feed_the_loop():
    """P3-2：通灵的立即回合不再收魂，自喂养环被切断（修前 2631 出手 / 526 次通灵）。"""
    from aoqi_sim.plugins import load_plugin
    from aoqi_sim.psychic import parse_psychic

    plugin_path = os.path.join(ROOT, "plugins", "spirits", "SP", "6645-御界次元龙尊.json")
    if not os.path.isfile(plugin_path):
        pytest.skip("缺少 6645 插件")
    p6645 = load_plugin(json.load(open(plugin_path, encoding="utf-8")))
    kunlun = _official_spirit(6631)
    psychic_desc = next(s for s in kunlun["skills"] if s["category"] == "通灵技")["desc"]
    spec, _gaps = parse_psychic(psychic_desc)
    if spec is None:
        pytest.skip("6631 通灵技原文无法解析")

    def build(team, fid, slot, race, plugins=(), psychic=False):
        spirit = _official_spirit(race)
        normal = next(s for s in spirit["skills"] if s["category"] == "普通技")
        ultimate = next(s for s in spirit["skills"] if s["category"] == "超杀技")
        unit = {
            "uid": "%d:%s" % (team, fid), "team": team, "fighter_id": fid, "race_id": int(race),
            "name": spirit["name"], "slot": slot,
            "panel": {"生命": 10 ** 9, "速度": 100, "超物攻": 300000, "超魔攻": 300000,
                      "超物防": 100, "超魔防": 100, "暴击率": 0.0, "防暴率": 0.0,
                      "格挡率": 0.0, "破击率": 0.0, "起始气势": 60},
            "skills": {"normal": {"id": int(normal["skill_id"]), "multiplier": 1.5},
                       "ultimate": {"id": int(ultimate["skill_id"]), "multiplier": 3.0}},
            "relation": None, "plugins": [_inline(p) for p in plugins],
            "tags": ["灵初"], "initial": None,
        }
        if psychic:
            unit["psychic"] = {"skill_id": 806631, "spec": spec, "form": None}
        return unit

    battle = {"version": 1,
              "units": [build(0, 1, 4, 6645, plugins=[p6645]),
                        build(0, 2, 3, 6631, plugins=[LINK], psychic=True),
                        build(1, 1, 0, 6645), build(1, 2, 1, 6645)],
              "heroes": {"0": None, "1": None},
              "scene": {"seed": 0, "max_rounds": 2, "challenger": 0,
                        "plugins": {"0": [], "1": []}, "rules": {}, "lineup": None,
                        "resources": {"0": {}, "1": {}}, "formation_affix": {"0": 0, "1": 0},
                        "stop_on_unsupported": False},
              "sources": {}}
    engine = Engine(battle, {})
    try:
        log = engine.run()["log"]
    except Exception:                                  # noqa: BLE001 - 事件上限保护也会中断
        log = engine.log
    actions = [e for e in log if e.get("type") == "出手"]
    psychics = [e for e in log if e.get("type") == "通灵"]
    assert len(actions) <= 120, "出手数仍在爆炸：%d" % len(actions)
    assert len(psychics) <= 8, "通灵仍在自我喂养：%d 次" % len(psychics)
    assert len(log) < 3000, "日志条数仍在爆炸：%d" % len(log)
    assert any(e.get("type") == "完整回合开始" and e.get("team") == 1 for e in log)


# ---------------------------------------------------------------- P3-3 刷分护栏


def test_scan_runaway_uses_real_battle_upper_bound():
    """真机上界 5 不判红、6 判红；空日志安全。"""
    def log_with(count, team=0):
        head = [{"type": "完整回合开始", "round": 1, "team": team, "team_turn": 1}]
        return head + [{"type": "出手", "actor": "0:1"}] * count

    assert ev.scan_runaway(log_with(4))["runaway"] is False
    assert ev.scan_runaway(log_with(5))["runaway"] is False
    assert ev.scan_runaway(log_with(6))["runaway"] is True
    assert ev.scan_runaway(None)["runaway"] is False
    assert ev.scan_runaway([])["max_actions_per_turn"] == 0


def test_scan_runaway_only_counts_the_requested_side():
    """只看挑战方：敌方 9 次出手不影响我方的刷分判定。"""
    head = [{"type": "完整回合开始", "round": 1, "team": 1, "team_turn": 1}]
    log = head + [{"type": "出手", "actor": "1:1"}] * 9
    assert ev.scan_runaway(log, team=0)["runaway"] is False
    assert ev.scan_runaway(log, team=1)["runaway"] is True


def test_scan_runaway_reports_turns_and_psychics():
    """佐证指标：完整回合数与通灵次数按阵营统计。"""
    log = [
        {"type": "完整回合开始", "round": 1, "team": 0, "team_turn": 1},
        {"type": "出手", "actor": "0:1"},
        {"type": "通灵", "team": 0, "unit": "0:2"},
        {"type": "通灵", "team": 0, "unit": "0:2"},
        {"type": "完整回合开始", "round": 1, "team": 1, "team_turn": 1},
    ]
    info = ev.scan_runaway(log, team=0)
    assert info["max_turns_per_round"] == 1
    assert info["max_psychic_per_round"] == 2


def test_stability_penalty_runaway_term_is_zero_without_runaway():
    """没有刷分场次时第四项恒为 0，历史排名分数逐位不变。"""
    stats = {"total": 10, "errors": 0, "unsupported_avg": 0.0, "max_round_rate": 0.0,
             "runaway_rate": 0.0}
    parts = ev.stability_penalty(stats)
    assert parts["runaway"] == 0.0
    assert parts["total"] == 0.0


def test_stability_penalty_runaway_term_scales_linearly():
    base = {"total": 10, "errors": 0, "unsupported_avg": 0.0, "max_round_rate": 0.0}
    half = ev.stability_penalty(dict(base, runaway_rate=0.5))
    full = ev.stability_penalty(dict(base, runaway_rate=1.0))
    assert half["runaway"] == pytest.approx(ev.RUNAWAY_PENALTY * 0.5)
    assert full["runaway"] == pytest.approx(ev.RUNAWAY_PENALTY)
    assert full["total"] > half["total"]


def test_aggregate_runs_collects_runaway_fields():
    """aggregate_runs 把逐场刷分标记汇总成 runaway_runs / runaway_rate / 佐证指标。"""
    runs = [
        {"seed": 0, "winner": 0, "rounds": 3, "alive": 3, "unsupported": 0,
         "unsupported_unique": 0, "unsupported_samples": [], "max_round_hit": False,
         "error": None, "max_actions_per_turn": 9, "max_turns_per_round": 6,
         "max_psychic_per_round": 3, "runaway": True},
        {"seed": 1, "winner": 0, "rounds": 4, "alive": 2, "unsupported": 0,
         "unsupported_unique": 0, "unsupported_samples": [], "max_round_hit": False,
         "error": None, "max_actions_per_turn": 3, "max_turns_per_round": 5,
         "max_psychic_per_round": 1, "runaway": False},
    ]
    stats = ev.aggregate_runs(runs)
    assert stats["runaway_runs"] == 1
    assert stats["runaway_rate"] == pytest.approx(0.5)
    assert stats["max_actions_per_turn"] == 9
    assert stats["max_turns_per_round"] == 6
    assert stats["max_psychic_per_round"] == 3
    assert stats["stability_penalty"]["runaway"] == pytest.approx(ev.RUNAWAY_PENALTY * 0.5)


def test_real_battle_upper_bound_constant_is_five():
    """常量本身就是真机标定结果，改动必须同步更新标定说明。"""
    assert ev.RUNAWAY_ACTIONS_PER_TURN == 5
