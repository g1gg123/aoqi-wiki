# -*- coding: utf-8 -*-
"""P0-2 观测字段 random_up_observed 的锁（Phase 2 项 4 Step 2）。

背景：Phase 1 发现 2005 个带预测区间的伤害样本里有 658 条真机值超出区间上界。
取证结论（Phase 2 报告 §项4）：超限与「同 race 的系统性伤害偏差」强相关
（ratio≈1 的 race 区间命中率 87%~100%，ratio≈1.2 的形态 race 只 0%~6%），
根因是**变身/通灵形态面板与乘区未建模**，不是随机增伤区间或来源缺失。
因此本轮**不改 _random_up 的数值口径**，只加只读观测字段供后续台账使用。
"""
from aoqi_sim.replay import _observed_random_up


def test_observed_random_up_maps_endpoints():
    assert _observed_random_up([100.0, 200.0], 100) == 0.0
    assert _observed_random_up([100.0, 200.0], 200) == 1.0
    assert _observed_random_up([100.0, 200.0], 150) == 0.5


def test_observed_random_up_returns_none_when_not_derivable():
    assert _observed_random_up(None, 150) is None
    assert _observed_random_up([100.0, 100.0], 150) is None
    assert _observed_random_up([100.0, 200.0], None) is None
    assert _observed_random_up([100.0], 150) is None


def test_observed_random_up_is_not_clamped():
    """超出区间的真机值要如实反映（> 1 表示超出上界），不 clamp。"""
    assert _observed_random_up([100.0, 200.0], 250) == 1.5
    assert _observed_random_up([100.0, 200.0], 50) == -0.5
