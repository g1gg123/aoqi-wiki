# -*- coding: utf-8 -*-
"""Phase 3 引擎准确度靶点：镜像局对称性、`107472/207472` 回退口径、`f21-e13` 通灵恢复满血核查。

口径与证据（2026-11-24 P3）：

1. **靶点 A（f21-f3-c 镜像局单向偏置）**——根因在 `Engine.begin_round` 的 [抢占先机] 扫描：
   原实现按 `(team, slot, uid)` 遍历 → 双方同一「大回合开始」都获得[抢占先机]时，
   队 0 的立即回合永远排在队 1 前面（`TurnQueue.immediate` 是跨阵营 FIFO 且优先于常规队列），
   与先手方无关。实证：f21-f3-c 是完全对称 2v2（两队的 7580/7573 面板、插件逐字相同），
   翻转 `challenger` / `order` / 队伍标签 / uid 前缀后仍然 29/30 判队 0 胜；
   逐事件比对可见队 0 的[集中·全体]在第 2 个己阵完整回合前叠到 3 层、队 1 的那份被
   对方完整回合递减到 0 后重新挂成 2 层。修复后**结果严格随先手方**：同种子镜像翻转 30/30 胜负互换。

2. **靶点 B（f21-e14-e15 首回合分叉）**——按 `(actor, si)` 对齐（先剔除战报 `execute_code == -1`
   的空放记录）后，首个**真实**分叉是 [灵力枷锁] 命中次数：战报 3 次空放（记录 25/31/76，
   `bd_bfs=1_40099_1`、`ad_bfs=0_40099_2`、目标全 `ishit=False`），引擎只有 1 次
   （记录 30 → 0:3372，与战报记录 31 完全一致）。仅 1/3 命中、且战报不记录发放者
   （发放方记录自身 0 条 buff 事件），无法定位到唯一机制 → 按红线**不猜改**，本文件锁定
   「已验证的 1/3 命中」与「未验证时不硬改」。

   `107472/207472`：路线图记为「需极限战斗力选目标」，实测**不成立**——这两条是诺雅通灵形态
   （raceId 7472，执行者 7471）的技能，`skill_book` 里 `target_rule.kind == "目标与敌阵最后"`
   （`aoqi_sim/skills.py` 由原文「攻击目标与敌阵最后N位精灵」翻译，2026-11-18 真机 3/3 实证），
   与极限战斗力无关；f21-e14-e15 的 replay 里 0 条「需要极限战斗力」告警。
   真正的「按极限战斗力选目标」回退口径在 `rules/target.pick_by_rule`（战力最高/最低），
   本文件用边界用例锁定它的四档行为。

3. **靶点 C（f21-e13 通灵「恢复满血」）**——f21-e13 战报里 7 次通灵**全部**发生在通灵师存活时，
   0 条实证；扫双门禁 190 份 replay.json，「通灵师已死亡 + 恢复满血」分支只在 f21-e14-e15
   命中 2 条（同一记录 68/69，通灵技 806248）。该记录里 1:3184 在记录 67 被击杀、记录 68 报告
   生命 822044（= 其开战生命上限，`ab_hps=6785_822044_3`）。这只有 **1 场 1 条**记录，
   且同记录另有 `1_6746_2` 状态出现，不能排除其它回复来源 ⇒ 不足以构成「逐效果真机实证」，
   按红线**保持不结算**、不晋级任何插件 status。
"""
import copy
import json
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir
from aoqi_sim.psychic import parse_psychic
from aoqi_sim.rules.target import (POWER_MAX_FALLBACK_HINT, POWER_MAX_WHITEBOARD_HINT,
                                   WHITEBOARD_POWER_MAX, pick_by_rule)
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REGEN = os.path.join(ROOT, "tmp", "zhanyi", "regen")
F3C = os.path.join(REGEN, "f21-f3-c.json")
E1415 = os.path.join(REGEN, "f21-e14-e15.json")
PLUGIN_DIR = os.path.join(ROOT, "plugins")

requires_regen = pytest.mark.skipif(
    not os.path.exists(F3C), reason="缺少 tmp/zhanyi/regen 试用输入（非版本化数据）")


# ——————————————————————————— 靶点 A：立即回合先后口径（合成局）

def _mirror_engine(challenger):
    """两队逐字相同的 2v2 合成局（速度相等 ⇒ 先手方 = 挑战方）。"""
    units = [make_unit(0, 1, 0), make_unit(0, 2, 1), make_unit(1, 1, 0), make_unit(1, 2, 1)]
    engine = Engine(make_input(units, challenger=challenger), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def _arm_preempt(engine, uids):
    for uid in uids:
        engine.add_status(uid, Status("抢占先机", "测试"), "测试")


def _immediate_pairs(queue):
    """immediate 是 (阵营, uid, advance) 三元组（[抢占先机] 用 advance=False）；只投影前两位。"""
    return [(side, uid) for side, uid, _advance in queue.immediate]


def test_preempt_immediate_turns_follow_first_side_not_team_zero():
    """双方同时获得[抢占先机]时，立即回合顺序必须跟先手方（修复前恒为队 0 优先）。"""
    for challenger, expected in ((0, [(0, "0:1"), (1, "1:1")]),
                                (1, [(1, "1:1"), (0, "0:1")])):
        engine = _mirror_engine(challenger)
        _arm_preempt(engine, ("0:1", "1:1"))
        engine.begin_round(1)
        assert engine.first_team == challenger          # 速度相等 ⇒ 挑战方先手
        assert _immediate_pairs(engine.queue) == expected
        # 同方内部仍按 (格子, uid) 升序
        engine2 = _mirror_engine(challenger)
        _arm_preempt(engine2, ("0:2", "0:1", "1:2", "1:1"))
        engine2.begin_round(1)
        first_side = engine2.first_team
        side_uids = [uid for side, uid, _advance in engine2.queue.immediate if side == first_side]
        assert side_uids == sorted(side_uids)


def test_preempt_immediate_only_present_side_is_unaffected():
    """只有一方持有[抢占先机]时顺序与修复前一致（不引入多余机制）。"""
    engine = _mirror_engine(1)
    _arm_preempt(engine, ("0:2",))
    engine.begin_round(1)
    assert _immediate_pairs(engine.queue) == [(0, "0:2")]


# ——————————————————————————— 靶点 A：真实镜像局的胜负对称（f21-f3-c）

def _flip_uid(uid):
    if isinstance(uid, str) and ":" in uid:
        head, tail = uid.split(":", 1)
        if head.isdigit():
            return "%d:%s" % (1 - int(head), tail)
    return uid


def _mirror_input(data):
    """完整镜像：team、uid 前缀、relation.owner、challenger 全翻，单位表按 (team, slot, uid) 重排。"""
    out = copy.deepcopy(data)
    for unit in out["units"]:
        unit["uid"] = _flip_uid(unit["uid"])
        unit["team"] = 1 - unit["team"]
        relation = unit.get("relation")
        if isinstance(relation, dict) and isinstance(relation.get("owner"), str):
            relation["owner"] = _flip_uid(relation["owner"])
    out["units"] = sorted(out["units"], key=lambda u: (u["team"], u["slot"], u["uid"]))
    scene = out["scene"]
    scene["challenger"] = 1 - (scene.get("challenger") or 0)
    for key in ("plugins", "handlers"):
        if isinstance(scene.get(key), dict):
            scene[key] = {str(1 - int(k)): v for k, v in scene[key].items()}
    return out


def _run(data, plugins, seed):
    battle = copy.deepcopy(data)
    battle["scene"]["seed"] = seed
    return Engine(battle, plugins).run()


@requires_regen
def test_f21_f3_c_mirror_battle_is_outcome_symmetric():
    """完全对称 2v2：同种子镜像翻转后胜负必须严格互换（修复前 30 个种子全部判队 0 胜）。"""
    with open(F3C, encoding="utf-8-sig") as stream:
        base = json.load(stream)
    plugins = load_dir(PLUGIN_DIR)
    mirror = _mirror_input(base)
    mismatches = []
    for seed in range(30):
        left = _run(base, plugins, seed)
        right = _run(mirror, plugins, seed)
        if right["winner"] != 1 - left["winner"]:
            mismatches.append((seed, left["winner"], right["winner"]))
    assert mismatches == []


@requires_regen
def test_f21_f3_c_winner_follows_challenger_not_team_label():
    """只翻 `challenger` 时多数胜方跟着翻（修复前恒为队 0，29/30 不随挑战方变化）。"""
    with open(F3C, encoding="utf-8-sig") as stream:
        base = json.load(stream)
    plugins = load_dir(PLUGIN_DIR)

    def majority(data):
        counts = {}
        for seed in range(30):
            winner = _run(data, plugins, seed)["winner"]
            counts[winner] = counts.get(winner, 0) + 1
        return max(counts, key=lambda team: counts[team])

    flipped = copy.deepcopy(base)
    flipped["scene"]["challenger"] = 1 - (base["scene"].get("challenger") or 0)
    assert majority(base) == base["scene"].get("challenger", 0)
    assert majority(flipped) == 1


# ——————————————————————————— 靶点 B：按极限战斗力选目标的回退口径

def test_pick_by_rule_power_rules_use_power_when_complete():
    enemies = [("1:1", 0), ("1:2", 1), ("1:3", 2)]
    power = {"1:1": 100, "1:2": 300, "1:3": 200}
    assert pick_by_rule({"kind": "战力最高"}, 0, enemies, set(), set(), power, set()) == "1:2"
    assert pick_by_rule({"kind": "战力最低"}, 0, enemies, set(), set(), power, set()) == "1:1"


def test_pick_by_rule_power_rules_report_and_fall_back_when_all_missing():
    enemies = [("1:1", 0), ("1:2", 1)]
    hints = []
    assert pick_by_rule({"kind": "战力最高"}, 0, enemies, set(), set(), {}, set(),
                        report_unsupported=hints.append) is None
    assert hints == [POWER_MAX_FALLBACK_HINT]
    # 没有回调时行为不变（不报也不选）
    assert pick_by_rule({"kind": "战力最高"}, 0, enemies, set(), set(), {}, set()) is None


def test_pick_by_rule_power_rules_treat_whiteboard_as_below_missing():
    """已知战力不超过白板固定值的单位，按「低于所有缺战力单位」处理（E 系列 F 口径）。"""
    enemies = [("1:1", 0), ("1:2", 1), ("1:3", 2)]
    power = {"1:1": WHITEBOARD_POWER_MAX, "1:3": WHITEBOARD_POWER_MAX + 5000}
    hints = []
    # 战力最高：跳过白板档，从「缺战力」里按格子选
    assert pick_by_rule({"kind": "战力最高"}, 0, enemies, set(), set(), power, set(),
                        report_unsupported=hints.append) == "1:2"
    assert hints == [POWER_MAX_WHITEBOARD_HINT]
    # 战力最低：优先白板档
    assert pick_by_rule({"kind": "战力最低"}, 0, enemies, set(), set(), power, set()) == "1:1"


def test_pick_by_rule_power_rules_return_none_when_mixed_without_whiteboard():
    """部分缺战力、又不能按白板阈值比较：返回 None 由调用方退回默认规则（不猜）。"""
    enemies = [("1:1", 0), ("1:2", 1), ("1:3", 2)]
    power = {"1:1": WHITEBOARD_POWER_MAX + 5000, "1:3": WHITEBOARD_POWER_MAX + 15000}
    hints = []
    assert pick_by_rule({"kind": "战力最高"}, 0, enemies, set(), set(), power, set(),
                        report_unsupported=hints.append) is None
    assert hints == []


@requires_regen
def test_f21_e14_e15_transformed_skills_are_not_power_target_rules():
    """`107472/207472` 是「目标与敌阵最后」，不是「需极限战斗力」的规则（路线图口径订正）。"""
    if not os.path.exists(E1415):
        pytest.skip("缺少 tmp/zhanyi/regen/f21-e14-e15.json")
    with open(E1415, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    found = {}
    for unit in data["units"]:
        for skill in (unit.get("skill_book") or {}).values():
            if not isinstance(skill, dict):
                continue
            if skill.get("id") in (107472, 207472):
                found[skill["id"]] = (skill.get("target_rule") or {}).get("kind")
    assert found == {107472: "目标与敌阵最后", 207472: "目标与敌阵最后"}


# ——————————————————————————— 靶点 C：通灵「恢复满血」在通灵师已死亡时不结算

RESTORE_FULL = ("每集齐99点通灵之魂，触发通灵：解除无法回血效果，恢复满血并化身为通灵形态，"
                "然后立刻出手1次；\n可收集99点通灵之魂，通灵之魂收集方式：\n1.己阵精灵出手后获得1点")


def test_restore_full_hp_spec_has_no_revive_rate():
    """倒装写法只给 `heal`（按此刻生命上限回满），原文没有「若自身死亡则改为恢复」。"""
    spec, unmodeled = parse_psychic(RESTORE_FULL)
    assert spec is not None
    effect = spec["effect"]
    assert effect["heal"] == {"rate": 1.0, "base": "max_hp"}
    assert not (effect.get("revive") or {}).get("rate")
    assert any("恢复满血" in text for text in unmodeled)


def _restore_full_engine():
    units = [make_unit(0, 1, 0, hp=100000, job=23, element="27",
                       psychic={"skill_id": 800002, "spec": parse_psychic(RESTORE_FULL)[0],
                                "form": None}),
             make_unit(1, 2, 0, hp=100000, job=22, element="21")]
    engine = Engine(make_input(units), {})
    engine.halt_on_end = False
    engine.begin()
    return engine


def test_restore_full_hp_does_not_revive_dead_owner():
    """通灵师已死亡时不结算（保持既有行为、只报一次 unsupported），不晋级任何状态。"""
    engine = _restore_full_engine()
    owner = engine.units["0:1"]
    owner.hp = 0
    owner.alive = False
    engine.trigger_psychic(0, "0:1", "测试")
    assert owner.hp == 0
    assert owner.alive is False
    messages = [entry.get("message") for entry in engine.unsupported_list
                if isinstance(entry, dict)]
    assert any("恢复满血" in (text or "") for text in messages)
    # 同一条只报一次（重放同步多记录时不刷屏）
    engine.trigger_psychic(0, "0:1", "测试")
    again = [entry.get("message") for entry in engine.unsupported_list
             if isinstance(entry, dict) and "恢复满血" in (entry.get("message") or "")]
    assert len(again) == 1


def test_restore_full_hp_heals_living_owner_to_full():
    """存活时「恢复满血」按此刻生命上限回满（既有已验证行为，锁住不被误改）。"""
    engine = _restore_full_engine()
    owner = engine.units["0:1"]
    owner.hp = 1000
    engine.trigger_psychic(0, "0:1", "测试")
    assert owner.hp == owner.max_hp
    assert owner.alive is True
