# -*- coding: utf-8 -*-
"""2026-11-20 真机 L3-r2-03（l3-r2-03-6913-stack-1/2，2/2 一致）回归锁：

到期型 [集中·全体] 同源重挂累加同时适用于「己阵完整回合（完整回合）」与「敌阵完整回合（对方完整回合）」。
"""
from aoqi_sim.status import Status, StatusBook


def test_focus_all_own_complete_turn_accumulates():
    """6913 连续 3 次授予 [集中·全体]（持续 2 个己阵完整回合）→ 累计 6 个己阵完整回合后一并到期。"""
    book = StatusBook()
    for _ in range(3):
        book.add(
            "0:1",
            Status(
                "集中·全体",
                "206913",
                tags=("正面",),
                duration={"unit": "完整回合", "left": 2},
            ),
        )
    st = book.get("0:1", "集中·全体")
    assert st is not None
    assert st.duration == {"unit": "完整回合", "left": 6}

    for _ in range(5):
        assert book.tick("0:1", "完整回合") == []
        assert book.has("0:1", "集中·全体")
    expired = book.tick("0:1", "完整回合")
    assert expired == ["集中·全体"]
    assert not book.has("0:1", "集中·全体")
