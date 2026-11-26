# -*- coding: utf-8 -*-
"""R2-A1-3 / R2-A1-4：M3 常量去重与 M1 公共 `first_element_part` 的工程锁。

这两条都是**行为零变化**的卫生清理，测试只锁「同一份定义 / 同一份行为」：

M3：`ACCUMULATE_DURATION_STATUSES` 的唯一定义在 `aoqi_sim.status`，
    `aoqi_sim.clauses` 只是从 `.status` 导入并保留同名符号（既有
    `from aoqi_sim.clauses import ACCUMULATE_DURATION_STATUSES` 不破）。

M1：`first_element_part` 的唯一定义在 `aoqi_sim.combat_math`，
    `aoqi_sim.engine._first_element_part` 是同一对象的别名（既有引用与单测不破）。
"""
import inspect

import pytest

from aoqi_sim import clauses, combat_math, engine, status


def test_accumulate_duration_statuses_defined_once_in_status():
    """常量在 status 定义、clauses 复用同一个对象（不是两份相等的字面量）。"""
    assert clauses.ACCUMULATE_DURATION_STATUSES is status.ACCUMULATE_DURATION_STATUSES
    assert status.ACCUMULATE_DURATION_STATUSES == frozenset(("集中·全体", "执辉圣骑"))
    # clauses.py 里不能有第二处赋值（防漂移：只允许从 .status 导入这一处）
    source = inspect.getsource(clauses)
    assert source.count("ACCUMULATE_DURATION_STATUSES =") == 0
    assert "from .status import ACCUMULATE_DURATION_STATUSES" in source


def test_status_book_add_uses_the_constant():
    """StatusBook.add 的累加分支读的是同一个常量（不再是写死的字面量元组）。"""
    source = inspect.getsource(status.StatusBook.add)
    assert "ACCUMULATE_DURATION_STATUSES" in source
    assert '"执辉圣骑"' not in source


def test_first_element_part_defined_once_in_combat_math():
    """函数在 combat_math 定义、engine 里是同一对象的别名。"""
    assert engine._first_element_part is combat_math.first_element_part
    source = inspect.getsource(engine)
    assert "def _first_element_part" not in source
    assert "_first_element_part = first_element_part" in source


@pytest.mark.parametrize("value, expected", (
    ("10023,23", "10023"),
    ("10023, 23", "10023"),
    (",10023", "10023"),
    ("10023,23,26", "10023"),
    ("26", "26"),
    (None, None),
    (26, 26),
    ("", ""),
))
def test_first_element_part_behavior_unchanged(value, expected):
    """与引擎迁出前逐位一致：逗号串取首个非空 strip() 成分，非字符串/无逗号原样返回。"""
    assert combat_math.first_element_part(value) == expected
    assert engine._first_element_part(value) == expected
