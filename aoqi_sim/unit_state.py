# -*- coding: utf-8 -*-
"""单位战斗中状态（UnitState）：从 aoqi_sim/engine.py 物理迁出的第一个模块。

职责边界
========
只放「一只单位在战斗中要记什么、怎么读面板属性」——**纯数据与纯读法**：
面板（已含养成）、战斗中加成（flat 定值 / rate 比例 / 来源乘区）、生命与灵盾、
随机与条件修正的容器，以及 stat() / mod() / zone_mods() 三个读取口。

**不放**任何战斗流程、事件发射、RNG 消费或状态簿逻辑（那些仍在 engine.py 的 Engine 上）。
Engine 会把 status_mods / status_zone_mods 两个属性替换成「读状态簿的绑定方法」，
所以本模块不 import engine.py，也不 import status.py（避免循环导入）。

向后兼容
========
engine.py 顶部 `from .unit_state import UnitState` 原位 re-export，
`from aoqi_sim.engine import UnitState`、`engine.UnitState is unit_state.UnitState` 全部成立；
属性名、默认值与 __init__ 的行序与迁出前逐字一致（面板生命取整、initial.computed 分支、
BASE_VIGOUR + 起始气势 的顺序都不能改）。
"""
import math
from collections import defaultdict

from .initial import BASE_VIGOUR


class UnitState(object):
    """一个单位的战斗中状态。面板（已含养成）与战斗中加成（flat 定值、rate 比例）分开保存。"""

    def __init__(self, spec, hero):
        self.spec = spec
        self.element = spec.get("element")       # 当前属性；战斗中改变不回写开战输入
        self.uid, self.team, self.slot = spec["uid"], spec["team"], spec["slot"]
        self.tags = set(spec["tags"])
        self.panel = dict(spec["panel"] or {})
        self.flat = defaultdict(float)
        self.rate = defaultdict(float)
        self.zone_flat = {}
        self.hero_up = 0.0
        self.hero_down = 0.0
        self.final_down = []                     # 最终减伤 [(数值, 来源)]，作用于整段伤害
        init = spec["initial"]
        if init is not None and init.get("computed"):
            # 计算预览不是战报快照：从开战插件执行前的基值开始，后续生命效果正常结算。
            base = self.panel.get("生命")
            fallback = math.floor(base) + ((hero or {}).get("hp") or 0) if base is not None else init["max_hp"]
            self.max_hp = init.get("runtime_max_hp", fallback)
            self.hp = init.get("runtime_hp", self.max_hp)
            self.vigour, self.shield = init["vigour"], init.get("shield", 0)
        elif init is not None:
            self.max_hp, self.hp = init["max_hp"], init["hp"]
            self.vigour, self.shield = init["vigour"], init.get("shield", 0)
        else:
            self.max_hp = math.floor(self.panel["生命"]) + ((hero or {}).get("hp") or 0)
            self.hp = self.max_hp
            self.vigour, self.shield = BASE_VIGOUR + int(self.panel.get("起始气势") or 0), 0
        self.alive = self.hp > 0
        self.died_once = False
        self.random_up = []                      # 随机增伤区间 [(min, max)]，每段攻击单独取值
        self.conditional = []                    # 条件修正（整场有效，按本次结算的条件生效）
        self.active_mods = {}                    # 本次结算中生效的条件修正，引擎在 _predict 期间填入
        self.active_zone_mods = {}               # 本次结算中生效的来源乘区条件修正
        self.active_crit_bonus = 0.0              # 本次完整出手消耗的最高暴击蓄力
        self.active_multiplier = 0.0              # 本次出手的攻击倍率强化值（积木「强化倍率」，出手前赋值、出手结束清零）
        self.unique_bonuses = set()               # 已生效过的「不可叠加」属性加成（积木 unique 字段）
        self.status_mods = dict                  # 由引擎替换为「当前状态携带的修正」，见 mods.py
        self.status_zone_mods = dict             # 由引擎替换为「独立乘区状态携带的修正」
        # 时代资源（EraPack.resource_specs 里 scope="unit" 的那些）：{资源名: 当前值}。
        # 灵初时代 resource_specs 为空 ⇒ 恒为空字典，不参与任何结算（零回归）。
        self.era_resources = {}

    def mod(self, key):
        """战斗中修正项（伤害提升、受伤减少、暴伤提升、特殊属性等）= 定值 + 状态携带 + 本次生效的条件修正。"""
        bonus = self.active_crit_bonus if key == "暴击率" else 0.0
        return self.flat[key] + self.status_mods().get(key, 0.0) + self.active_mods.get(key, 0.0) + bonus

    def zone_mods(self):
        """合并常驻与本次生效的来源乘区修正。"""
        out = {}
        for source in (self.zone_flat, self.active_zone_mods, self.status_zone_mods()):
            for zone, mods in source.items():
                target = out.setdefault(zone, {})
                for key, value in mods.items():
                    target[key] = target.get(key, 0.0) + value
        return out

    @property
    def speed(self):
        return self.panel.get("速度")

    def stat(self, key):
        base = self.panel.get(key)
        if base is None:
            return None
        # 状态携带的修正按比例作用在面板属性上（「双防提升」这类百分比状态），flat 仍是定值
        return base * (1 + self.rate[key] + self.status_mods().get(key, 0.0)) + self.flat[key]
