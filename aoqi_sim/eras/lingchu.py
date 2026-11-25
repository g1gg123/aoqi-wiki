# -*- coding: utf-8 -*-
"""灵初时代包：现网全部「灵初专属」策略的权威定义处。

迁出原则
========
这里放的是**只属于灵初时代**的策略常量与子系统边界声明。原来它们写在 ``aoqi_sim/engine.py`` 顶部，
引擎各处直接引用；现在引擎改为从 ``self.era`` 读同名字段，而 ``engine.py`` 仍然 re-export 这些名字，
所以 ``from aoqi_sim.engine import WHITEBOARD_RACES``（``inputs.py``、``lineup.py``、``replay.py``、
``tools/``、既有测试）一律不变。

零回归红线
==========
``LINGCHU_ERA`` 保留的字段值必须与重构前 engine.py 里的常量**逐字相同**，并且：
- ``resource_specs`` 保持为空 ⇒ 引擎不会产生任何额外的 ``era_resource` 事件；
- 三个 ``enable_lingchu_*`` 全部为 True ⇒ 携带/通灵/奇迹的执行点与执行顺序与重构前完全一致；
- 所有子系统钩子保持空实现 ⇒ ``_emit_era`` 派发不产生任何事件与状态改动。
"""
from ..era import EraPack, EraSubsystem, register_era
from ..era_adapter import LingchuAdapter

# 持有者死亡时清除的状态（阶段 0 已有战报：连携储备 5/5、隐身 12/12 在击杀那条记录清除）
DEATH_CLEARED_STATUSES = frozenset(("连携储备", "隐身"))
# 每完整回合全阵「获得[连携]」的次数上限：官方 EntryConfigXML【连携】原文
# 「在己阵精灵出手后，立刻出手1次（1个完整回合内全阵精灵最多合计获得4次[连携]）」，
# 而【连携储备】原文是「下1次出手后，获得[连携]」⇒ 储备转换也算一次「获得」，与直接授予共用这 4 次
# （t33，2026-11-04 晚按官方原文回退了 t24 的「储备不占额度」+ 自造 COMBO_TOTAL_LIMIT 口径）。
COMBO_GRANT_LIMIT = 4
# 噬神灵界（灵初专属机制）的盾值与每大回合吸收次数上限
SHENSHEN_SHIELD = 1000000
SHENSHEN_ROUND_LIMIT = 5
SHENSHEN_ROUND_COUNTER = "噬神灵界本回合次数"
# 每个大回合开始时清零的计数名前缀（[净穹灵力]的移除额度、[无极灵力]的层数标记、
# [血冠眷属]「上限1200点，每个大回合开始时重置」的每位持有者贡献额度、
# [恒灭之境]「每个大回合仅触发1次」的己阵超杀次数计数）
ROUND_RESET_PREFIXES = ("阵营净穹", "净穹", "无极", "血冠灵力", "恒灭计数")
# 令「获得通灵之魂」减少的阵营资源：持有该资源的阵营每次正向获得通灵之魂前，先减去它的当前值
# （[恒灭之境]：英雄技 306362，层数即减免点数；多个资源时相加，最低减到 0，见 RULE_STATUS）
SOUL_GAIN_REDUCERS = ("恒灭之境",)
# 精灵试用的白板精英（战报 raceId；外观为御界次元·龙尊）：只认这一个 raceId，不按名字判断
WHITEBOARD_RACES = (166645,)
# 阵型加成表：编号 → ((属性, 数值, 模式), ...)
# 比例类（rate）按「面板属性 × 比例」向下取整折成定值（规则 formation_affix_rounding="floor"），
# power 类直接加到面板，flat 类加到战斗中定值上。
FORMATION_AFFIXES = {
    1: (("超物攻", 0.05, "rate"),),
    2: (("超魔攻", 0.05, "rate"),),
    3: (("超物防", 0.10, "rate"), ("超魔防", 0.10, "rate")),
    4: (("暴击率", 0.15, "flat"),),
    5: (("防暴率", 0.20, "flat"),),
    6: (("命中率", 0.20, "flat"), ("抵抗之力", 20, "power")),
    7: (("闪避率", 0.20, "flat"), ("强化之力", 50, "power")),
    8: (("破击率", 0.20, "flat"),),
    9: (("格挡率", 0.20, "flat"),),
}


class LingchuCarrySubsystem(EraSubsystem):
    """灵初「携带 / 天觉召唤 / 书灵」的边界声明（声明式，不重放引擎已有的调用）。

    **真实执行点仍在引擎原位**：
    - ``Engine.begin()``：``carry_runtime.before_opening`` → ``fire("开战")`` → ``carry_runtime.after_opening``
    - ``Engine.begin_round()``：``carry_runtime.begin_round``
    - ``Engine.create_companion()``：``kind == "天觉契约"`` 走 ``carry_runtime.create_summon``
    - ``Engine.opening_hp_bonus()``：读 ``carry_runtime._hero_hp``

    这些位置的顺序是逐条对战报校准过的（书灵生命 → 开战钩子 → 天觉召唤 → 英雄生命 → 格挡折算），
    任何「挪进钩子里执行」的改动都会改变事件顺序与 RNG 消费次数，所以本子系统只做声明：
    钩子一律保持空实现，执行由 ``EraPack.enable_lingchu_carry`` 精确门控。
    """

    name = "lingchu_carry"
    applies_to = ("before_opening", "after_opening", "begin_round", "create_summon", "opening_hp_bonus")


class LingchuPsychicSubsystem(EraSubsystem):
    """灵初「通灵」的边界声明（声明式）。

    真实执行点：``Engine._bind_psychics()`` 里 ``psychic_runtime.register(api, spec["psychic"])``，
    由 ``EraPack.enable_lingchu_psychic`` 门控。通灵处理器一旦绑定就按「时机」参与引擎事件派发，
    它的执行顺序由 ``handler_bindings``（通灵管理器排在专属处理器之前）决定，同样不能挪动。
    """

    name = "lingchu_psychic"
    applies_to = ("_bind_psychics",)


class LingchuMiracleSubsystem(EraSubsystem):
    """灵初「奇迹五王」的边界声明（声明式）。

    真实执行点：``Engine.miracle_plan`` / ``grant_own_miracle`` / ``bond_miracle`` /
    ``_execute_miracle_chain`` / ``close_miracle_chain``（``replay.py`` 也会直接调用其中两个），
    由 ``EraPack.enable_lingchu_miracle`` 门控：为 False 时这些方法直接返回空/无操作。
    """

    name = "lingchu_miracle"
    applies_to = ("miracle_plan", "grant_own_miracle", "bond_miracle", "close_miracle_chain")


# 灵初时代包：字段值与重构前 engine.py 的常量逐字相同
LINGCHU_ERA = EraPack(
    id="lingchu",
    name="灵初时代",
    description="现网默认时代：灵初被动/气势、通灵之魂、奇迹五王、携带（天觉/书灵）、"
                "异灵与神使的存活口径、白板精英保底伤害、阵型加成表。",
    default_rules={},                     # 灵初不额外改规则：DEFAULT_RULES 就是灵初口径
    damage_pipeline=None,                 # 走默认 hit_damage（逐战报校准过的减法公式）
    resource_specs=(),                    # 为空 ⇒ 引擎不产生任何额外资源事件（零回归）
    subsystems=(LingchuCarrySubsystem(), LingchuPsychicSubsystem(), LingchuMiracleSubsystem()),
    non_living_kinds=("异灵", "神使"),
    death_cleared_statuses=DEATH_CLEARED_STATUSES,
    combo_grant_limit=COMBO_GRANT_LIMIT,
    round_reset_prefixes=ROUND_RESET_PREFIXES,
    soul_gain_reducers=SOUL_GAIN_REDUCERS,
    formation_affixes=FORMATION_AFFIXES,
    whiteboard_races=WHITEBOARD_RACES,
    enable_lingchu_carry=True,
    enable_lingchu_psychic=True,
    enable_lingchu_miracle=True,
    metadata={
        "source": "aoqi_sim.eras.lingchu",
        # 噬神灵界：通用引擎只按「盾值 / 每大回合上限 / 计数名」工作，具体名单由本时代决定
        "shenshen_shield": SHENSHEN_SHIELD,
        "shenshen_round_limit": SHENSHEN_ROUND_LIMIT,
        "shenshen_round_counter": SHENSHEN_ROUND_COUNTER,
        "whiteboard_floor_base": 3600,
        "whiteboard_floor_percent": 5,
    },
    # 版本化输入适配器（aoqi_client → aoqi_sim 的边界，见 aoqi_sim/era_adapter.py）：
    # 灵初标准 BattleInput 原样通过，客户端原始字段/养成摘要按别名表归约。
    adapter=LingchuAdapter(),
)

register_era(LINGCHU_ERA)
