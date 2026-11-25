# -*- coding: utf-8 -*-
"""时代包（EraPack）：引擎微内核与「某一代玩法机制」之间的唯一契约。

设计目标
========
把 ``aoqi_sim/engine.py`` 里原本硬编码的「灵初时代」策略（状态清除表、连携额度、资源、阵型加成、
子系统开关、胜负判定口径……）抽成**可插拔的时代包**：引擎只保留与时代无关的通用骨架
（开战 → 大回合 → 完整回合 → 出手 → 结算 → 胜负），所有与某一代玩法绑定的东西都从 ``Engine.era`` 读取。

分层
====
- **微内核**：``aoqi_sim/engine.py``（通用主循环、日志、状态簿、伤害骨架、处理器派发）。
- **时代包**：本模块的 ``EraPack`` / ``ResourceSpec`` / ``EraSubsystem`` 与注册表。
- **内置时代**：``aoqi_sim/eras/``（``lingchu`` = 现网灵初时代；``template_next`` = 换代示例模板）。

三条不变量
==========
1. **零回归**：灵初时代包必须让既有事件流、RNG 消费、重放结果逐位不变。做法是
   ``LINGCHU_ERA`` 保留全部原有策略值，且引擎把「原来写死的常量」逐个换成从 ``self.era`` 读取同名值；
   灵初的 ``resource_specs`` 为空 ⇒ 不产生任何额外事件。
2. **零改动换代**：下一代机制变样时只写 ``aoqi_sim/eras/<新世代>.py`` + 注册，不改 ``engine.py``。
3. **向后兼容**：``engine.py`` 仍然 re-export 原有模块级常量名，外部（``replay.py``、``inputs.py``、
   ``handlers/``、``tools/``、测试）的 ``from aoqi_sim.engine import WHITEBOARD_RACES`` 一类写法全部不变。
"""
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

# 资源作用域：单位级 / 阵营级
RESOURCE_SCOPES = ("unit", "team")
# 资源自动重置时机：不重置 / 大回合开始 / 行动轮（完整回合）开始
RESET_TIMINGS = (None, "round_begin", "turn_begin")
# stat_scale 的取整方式
ROUNDING_MODES = ("floor", "ceil", "round", "none")

# 默认时代（缺省 scene 没有 "era" 时用它，保证既有输入行为不变）
DEFAULT_ERA_ID = "lingchu"


@dataclass(frozen=True)
class ResourceSpec(object):
    """一条时代资源的声明（单位资源或阵营资源）。

    字段
    ----
    name        资源名（战斗日志里的 ``resource`` 字段）
    scope       ``"unit"``（每只单位一份）或 ``"team"``（每阵营一份）
    initial     初值
    min_value   下限（None 表示不裁剪）
    max_value   上限（None 表示不裁剪）
    reset_on    自动重置时机：None / "round_begin" / "turn_begin"
    stat_scale  按单位属性缩放初值：(属性名, 因子, 取整方式)；
                取整方式取 "floor" / "ceil" / "round" / "none"

    缩放语义（**叠加**，已由 tests/sim/test_era_kernel.py 覆盖）
    ----------------------------------------------------------
    ``compute_initial(unit)`` = clamp(initial + round(unit属性[属性名] × 因子))

    即 ``stat_scale`` 是「在 initial 之上再加一份按属性缩放的量」，不是「用缩放值替换 initial」。
    这样 ``initial=0, stat_scale=("超物攻", 0.1, "floor")`` 就是常见的「10% 攻击力的资源」写法，
    而需要纯缩放时把 initial 留 0 即可。取整在**缩放量**上做，最后统一 clamp 到 [min, max]。
    """

    name: str
    scope: str = "unit"
    initial: float = 0.0
    min_value: Optional[float] = 0.0
    max_value: Optional[float] = None
    reset_on: Optional[str] = None
    stat_scale: Optional[Tuple[str, float, str]] = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("ResourceSpec.name 应为非空字符串")
        if self.scope not in RESOURCE_SCOPES:
            raise ValueError("ResourceSpec(%s).scope 应为 %s 之一" % (self.name, "、".join(RESOURCE_SCOPES)))
        if self.reset_on not in RESET_TIMINGS:
            raise ValueError("ResourceSpec(%s).reset_on 应为 None、round_begin 或 turn_begin" % self.name)
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError("ResourceSpec(%s) 的 min_value 不能大于 max_value" % self.name)
        if self.stat_scale is not None:
            if not isinstance(self.stat_scale, tuple) or len(self.stat_scale) != 3:
                raise ValueError("ResourceSpec(%s).stat_scale 应为 (属性名, 因子, 取整方式)" % self.name)
            stat_name, factor, rounding = self.stat_scale
            if not isinstance(stat_name, str) or not stat_name:
                raise ValueError("ResourceSpec(%s).stat_scale 的属性名应为非空字符串" % self.name)
            if isinstance(factor, bool) or not isinstance(factor, (int, float)):
                raise ValueError("ResourceSpec(%s).stat_scale 的因子应为数值" % self.name)
            if rounding not in ROUNDING_MODES:
                raise ValueError("ResourceSpec(%s).stat_scale 的取整方式应为 %s 之一"
                                 % (self.name, "、".join(ROUNDING_MODES)))

    def clamp(self, value):
        """按 min_value / max_value 裁剪（返回 float）。"""
        out = float(value)
        if self.min_value is not None:
            out = max(float(self.min_value), out)
        if self.max_value is not None:
            out = min(float(self.max_value), out)
        return out

    def compute_initial(self, unit=None):
        """计算开战初值：initial + 按 unit 属性缩放的量，取整后 clamp。

        unit 为 None（或单位没有该属性）时缩放量为 0，只返回 clamp(initial)。
        """
        value = float(self.initial)
        if self.stat_scale is not None and unit is not None:
            stat_name, factor, rounding = self.stat_scale
            scaled = _unit_stat_value(unit, stat_name) * float(factor)
            value += _apply_rounding(scaled, rounding)
        return self.clamp(value)


def _apply_rounding(value, rounding):
    if rounding == "floor":
        return math.floor(value)
    if rounding == "ceil":
        return math.ceil(value)
    if rounding == "round":
        # 与 Python 内建 round 同口径（四舍六入五成双）
        return round(value)
    return value


def _unit_stat_value(unit, name):
    """读单位的某个属性：优先带战斗中修正的 ``unit.stat(name)``，其次面板，最后对象属性。"""
    stat = getattr(unit, "stat", None)
    if callable(stat):
        try:
            value = stat(name)
        except (KeyError, TypeError, ValueError):
            value = None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    panel = getattr(unit, "panel", None)
    if isinstance(panel, dict) and panel.get(name) is not None:
        return float(panel[name])
    value = getattr(unit, name, None)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


class EraSubsystem(object):
    """时代子系统：挂在 ``EraPack.subsystems`` 上的一组生命周期钩子。

    引擎在关键生命周期节点统一派发（见 ``Engine._emit_era``）；所有钩子默认空操作，子类按需覆写。
    钩子**只应该做「本时代特有」的事**；通用骨架（队列、伤害、状态递减、日志）仍由引擎负责。
    """

    name = "era_subsystem"

    def on_init(self, engine):
        """引擎构造完成（单位已建立、规则已合并、处理器已绑定）、开战之前。"""

    def on_battle_start(self, engine):
        """开战钩子全部结算完之后（含灵初的携带/召唤开战结算）。"""

    def on_round_begin(self, engine, round_no):
        """每个大回合开始（``fire("大回合开始")`` 之后）。"""

    def on_round_end(self, engine, round_no):
        """每个大回合结束（``fire("大回合结束")`` 与状态递减之后）。"""

    def on_turn_begin(self, engine, team, turn_no):
        """一方完整回合开始（``fire("完整回合开始")`` 之后）。"""

    def on_turn_end(self, engine, team, turn_no):
        """一方完整回合结束（``完整回合结束`` 事件之后）。"""

    def on_action_before(self, engine, actor_uid, ctx):
        """一次出手结算之前（``ctx`` 带 kind / skill / targets / extra）。"""

    def on_action_after(self, engine, actor_uid, ctx):
        """一次出手结算之后（含「出手结束」事件）。"""

    def on_unit_death(self, engine, uid, killer_uid):
        """单位阵亡（死亡结算与「击杀」「首次死亡」等时机之后）。"""

    def on_check_end(self, engine):
        """特殊胜负裁定；返回 (winner_team, reason) 表示立刻结束，返回 None 表示不干预。"""
        return None


@dataclass(frozen=True)
class EraPack(object):
    """一个时代的完整策略包：规则默认值、资源、子系统、灵初开关、日志/判定口径。

    引擎只通过本对象的字段决定「哪些灵初专属逻辑要跑」与「哪些常量该用哪一份」，
    因此新增一个时代 = 新建一个 EraPack 实例 + ``register_era()``，``engine.py`` 不需要改动。
    """

    id: str
    name: str
    description: str = ""
    # 二层规则默认值：DEFAULT_RULES -> era.default_rules -> scene.rules（场景覆盖优先）
    default_rules: Dict[str, Any] = field(default_factory=dict)
    # 自定义伤害管线（对接 aoqi_sim/rules/damage_pipeline.py 的 DamagePipeline）；None 表示走默认 hit_damage
    damage_pipeline: Any = None
    # 时代资源声明（为空时引擎不产生任何额外事件）
    resource_specs: Tuple[ResourceSpec, ...] = ()
    # 生命周期子系统
    subsystems: Tuple[EraSubsystem, ...] = ()
    # 「不算存活单位」的伴生类型（灵初：异灵、神使 —— 不可被攻击，不应让战斗挂死）
    non_living_kinds: Tuple[str, ...] = ("异灵", "神使")
    # 持有者死亡时清除的状态名
    death_cleared_statuses: frozenset = frozenset()
    # 每个完整回合全阵「获得[连携]」的次数上限
    combo_grant_limit: int = 4
    # 每个大回合开始时清零的计数名前缀
    round_reset_prefixes: Tuple[str, ...] = ()
    # 令「获得通灵之魂」减少的阵营资源名
    soul_gain_reducers: Tuple[str, ...] = ()
    # 阵型加成表：编号 → ((属性, 数值, 模式), ...)
    formation_affixes: Dict[str, Any] = field(default_factory=dict)
    # 白板精英 raceId（白板保底伤害只认这些编号）
    whiteboard_races: Tuple[int, ...] = ()
    # 灵初专属子系统的执行开关（新世代清零 ⇒ 引擎零开销跳过，不产生任何事件）
    enable_lingchu_carry: bool = False
    enable_lingchu_psychic: bool = False
    enable_lingchu_miracle: bool = False
    # 时代自有的扩展数据（引擎不解释，只供本时代子系统/处理器读取）
    metadata: Dict[str, Any] = field(default_factory=dict)
    # 版本化输入适配器（见 aoqi_sim/era_adapter.py）：aoqi_client → aoqi_sim 的输入边界。
    # None 表示本时代不提供适配器，get_era_adapter() 回退到通用 EraAdapter(era_id=pack.id)；
    # 放在最后一个字段，保证既有 EraPack(...) 无论是关键字还是按位构造都逐字兼容。
    adapter: Any = None

    def get_resource_spec(self, name, scope=None):
        """按名字（可再限定作用域）取资源声明；没有时返回 None。"""
        for spec in self.resource_specs:
            if spec.name != name:
                continue
            if scope is not None and spec.scope != scope:
                continue
            return spec
        return None

    def unit_resource_specs(self):
        return tuple(spec for spec in self.resource_specs if spec.scope == "unit")

    def team_resource_specs(self):
        return tuple(spec for spec in self.resource_specs if spec.scope == "team")


# ---- 注册表 ---------------------------------------------------------------
# era_id -> EraPack；内置时代包在第一次查表/列举时惰性导入（避免 engine ↔ eras 的循环导入）
_ERAS = {}                      # type: Dict[str, EraPack]
_BUILTIN_LOADED = [False]


def default_era_id():
    """缺省时代：``"lingchu"``（既有输入不带 scene.era / 顶层 era 时行为完全不变）。"""
    return DEFAULT_ERA_ID


def register_era(pack, *, replace=False):
    """注册一个时代包并返回它；id 已存在且 replace=False 时抛 ValueError。"""
    if not isinstance(pack, EraPack):
        raise TypeError("register_era 需要 EraPack 实例，收到 %r" % type(pack).__name__)
    if not pack.id:
        raise ValueError("EraPack.id 不能为空")
    if pack.id in _ERAS and not replace:
        raise ValueError("时代包 %s 已注册；如需替换请传 replace=True" % pack.id)
    _ERAS[pack.id] = pack
    return pack


def unregister_era(era_id):
    """移除并返回时代包；不存在时返回 None（方便测试清理）。"""
    return _ERAS.pop(era_id, None)


def _ensure_builtin_eras():
    """惰性导入内置时代包（``aoqi_sim/eras/__init__.py`` 导入即注册 lingchu）。"""
    if _BUILTIN_LOADED[0]:
        return
    _BUILTIN_LOADED[0] = True
    try:
        from . import eras as _eras  # noqa: F401  （导入即注册 lingchu）
    except ImportError:                                    # 极端场景（部分打包）下不阻断引擎
        pass


def get_era(era_id):
    """取已注册的时代包；找不到时抛 KeyError（未知时代不允许静默回退）。"""
    pack = _ERAS.get(era_id)
    if pack is None:
        _ensure_builtin_eras()
        pack = _ERAS.get(era_id)
    if pack is None:
        raise KeyError("未注册的时代包：%s" % era_id)
    return pack


def list_eras():
    """已注册的时代包 id（升序，保证测试与文档可复现）。"""
    _ensure_builtin_eras()
    return sorted(_ERAS)
