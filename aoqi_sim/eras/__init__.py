# -*- coding: utf-8 -*-
"""内置时代包。

``import aoqi_sim.eras`` 的副作用就是**注册灵初时代包**（``lingchu``）：``aoqi_sim.era.get_era``
在第一次查表时惰性导入本包，因此既有调用方不需要显式 import。

**不自动注册** ``example_next``（``aoqi_sim/eras/template_next.py``）：它是换代模板示例，
需要时由调用方 ``build_example_next_era(register=True)`` 或测试自行注册/卸载，避免污染全局默认注册表
（否则 ``list_eras()`` 会多出一条，且误把示例包当成可用时代）。
"""
from .lingchu import LINGCHU_ERA

__all__ = ["LINGCHU_ERA"]
