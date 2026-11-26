# -*- coding: utf-8 -*-
"""[抢占先机] 的立即回合不推进交替指针（Phase 2 项 2）。

口径依据（95 场 40 条可判定样本 + f21-e14-e15 记录 9/10）：
- [抢占先机] 的立即额外回合：16 同方 / 4 换方 ⇒ 不推进（grant_now(..., advance=False)）；
- 通灵「然后立刻出手1次」/ 敕令的立即回合：3 同方 / 5 换方 ⇒ 保持推进（默认 advance=True）；
- 大回合末额外完整回合：0 同方 / 2 换方 ⇒ 保持推进。
"""
from aoqi_sim.rules import order


class _U(object):
    def __init__(self, uid, team, slot):
        self.uid, self.team, self.slot = uid, team, slot
        self.speed = 100
        self.alive = True
        self.spec = {"relation": None}


def _queue(first=0):
    q = order.TurnQueue()
    units = [_U("0:1", 0, 0), _U("0:2", 0, 3), _U("1:1", 1, 1)]
    q.start_round(units, "slot", first)
    return q


def _pairs(q):
    return [(side, uid) for side, uid, _advance in q.immediate]


def test_grant_now_stores_three_tuple_and_defaults_to_advance():
    q = _queue()
    q.grant_now(0, "0:1")
    assert q.immediate == [(0, "0:1", True)]


def test_advance_false_keeps_last_side():
    q = _queue(first=0)
    q.grant_now(0, "0:1", advance=False)
    assert q.take_turn() == (0, "0:1")
    assert q.last_side is None          # 未推进
    assert q.extra is True


def test_preempt_does_not_steal_next_regular_turn():
    """f21-e14-e15 复刻：[抢占先机] 的立即回合之后，下一个常规回合仍属同一方。"""
    q = _queue(first=0)
    assert q.take_turn() == (0, "0:1")   # 队 0 的常规回合
    q.grant_now(0, "0:2", advance=False)  # 队 0 的[抢占先机]立即回合
    assert q.take_turn() == (0, "0:2")
    assert q.last_side == 0               # 仍停在队 0
    # 下一个常规回合应给队 1（因为队 0 的常规队列已空）
    assert q.take_turn() == (1, "1:1")


def test_psychic_immediate_turn_still_advances():
    """通灵/敕令的立即回合必须推进交替（e21-e10-b 等 5 条反例的锁）。"""
    q = _queue(first=0)
    assert q.take_turn() == (0, "0:1")
    q.grant_now(0, "0:2")                 # advance 默认 True
    assert q.take_turn() == (0, "0:2")
    assert q.last_side == 0
    assert q.next_side() == 1             # 已推进 ⇒ 下一个常规回合给队 1


def test_remove_and_snapshot_support_three_tuple():
    q = _queue(first=0)
    q.grant_now(0, "0:1", advance=False)
    q.grant_now(1, "1:1")
    assert q.snapshot(include_immediate=True)[0][0] == "0:1"
    assert q.snapshot(include_immediate=True)[1][0] == "1:1"
    q.remove("0:1")
    assert _pairs(q) == [(1, "1:1")]


def test_next_side_ignores_advance_flag():
    """next_side 只看队首的阵营，advance 不影响选择结果。"""
    q = _queue(first=0)
    q.grant_now(1, "1:1", advance=False)
    assert q.next_side() == 1
