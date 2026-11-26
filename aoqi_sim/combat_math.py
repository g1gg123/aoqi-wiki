# -*- coding: utf-8 -*-
"""战斗数值/公式层（combat_math）：从 aoqi_sim/engine.py 物理迁出的纯计算块。

职责边界
========
只放「给输入就能算出数」的无状态公式与读取器：白板保底伤害、单精度破击率辅助、
破击率加伤、攻击/受击来源乘区合并、一次结算的伤害分量快照、以及一次攻击的预测主流程。

- 全部为**模块级函数**，第一个参数需要引擎上下文时显式传 engine（不持有全局状态）；
- **绝不**发射事件、不写状态簿、不移动 RNG 消费点：`engine` 上原有的同名/私名方法体逐字搬到这里，
  调用顺序与随机数消耗顺序与迁出前完全一致；
- `Engine` 保留原方法名作薄委托（`Engine._break_extra`、`Engine._damage_components`、
  `Engine._source_zone_components`、`Engine._predict_with_conditions`、`Engine._apply_ops`），
  因此 `replay.py` / `mods.py` / 单测 / 文档引用的符号名一个都不用改。

红线
====
`Engine._hit` **留引擎原位**：它调用模块级 `hit_damage`，而 `tests/sim/test_era_kernel.py` 等用
`monkeypatch.setattr(engine_mod, "hit_damage", ...)` 拦截，搬走就会让补丁失效。
`CONSUMED_STATUS_NAMES` 与所有 `consume_status(...)` 调用点同理，一行都不动。
"""
import math
import struct

from .damage import KINDS, attack_kind, clone_attack_kind
from .model import STATS

# 白板保底伤害的攻击修正：基础攻击 20 × 120 × 1.5 = 3600（不在面板里，见 RULE_STATUS「白板保底伤害」）
WHITEBOARD_FLOOR_BASE = 3600
# 白板保底伤害的百分数：每段 = floor((攻击 + 3600) × 5%) + 1
WHITEBOARD_FLOOR_PERCENT = 5


def whiteboard_floor_damage(attack, multiplier=None):
    """白板精英每段直接伤害的保底值：floor(5% × (攻击 + 3600)) + 1。

    与目标防御、增减伤、暴击、格挡都无关（精灵试用 trial-9，见 RULE_STATUS「白板保底伤害」）。
    用整数运算避免浮点误差：floor(5% × x) 写成 (x + 3600) * 5 // 100；攻击带小数时先向下取整。
    multiplier 不为 None 时按 floor(保底 × 倍率) + 1 再乘，用于规则 whiteboard_floor_multiplier="scale"（待验证）。
    """
    base = (math.floor(attack) + WHITEBOARD_FLOOR_BASE) * WHITEBOARD_FLOOR_PERCENT // 100
    if multiplier is not None:
        base = math.floor(base * multiplier)
    return base + 1


def _f32(x):
    """按单精度浮点存储再读回（服务器的破击率精度，见 Engine._break_extra）。"""
    return struct.unpack("f", struct.pack("f", x))[0]


def _int_or_none(value):
    """技能号可能是整数或数字字符串；不能转换时返回 None。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def first_element_part(value):
    """复合属性取首个非空成分；单值原样返回（克制查表键解析，见 Engine 的同名说明）。

    战报 `fighters[].race_type_ids` 有多个值时（如弥梦离 6917 的 `[10023, 23]`），装配把
    `element` 写成逗号串（`"10023,23"`）；而官方克制表 `scene.restraint.coeffs` 只有单一属性
    键，直接查表必然落到「未收录」分支并按 1.0 计。这里只做查表键的解析，**不改**
    `unit.element` 本体（`element` 在幻元技 / 元素技 / 克制变色里另有语义）。

    口径依据（trial-28-A 双向真机判定，2026-11-26）：取首成分 10023 时
    `0:3300(26) -> 1:3284(10023,23)` = 2,164,164，与真机逐位相等；取末成分 / 取各成分最大 /
    各成分连乘三种口径全部偏离（+44.7% / +44.7% / −33.5%）。三属性场景未取证。

    M1（R2-A1）：本函数从 `engine._first_element_part` 提升为公共实现，引擎侧保留
    `_first_element_part = first_element_part` 别名以兼容既有引用与单测；行为逐位不变。
    """
    if isinstance(value, str) and "," in value:
        for part in value.split(","):
            if part.strip():
                return part.strip()
    return value


def apply_ops(ran, ops):
    """把预测值的后处理按顺序套到区间两端；任一端为 None 时整个区间作废。"""
    if any(x is None for x in ran):
        return None
    out = []
    for x in ran:
        for op in ops:
            x = op(x)
        out.append(x)
    return sorted(out)


def break_extra(panel_break, break_bonus, multiplier, rounding):
    """破击率加伤 = 倍率(百分数) × 每 1% 破击加伤，破击率不大于 0 时为 0。

    规则 break_rounding=f32_ceil（默认）：每 1% 破击加伤 = ceil((float32(面板破击率) + float32(战斗中加成)) × 1100)。
    服务器的破击率是单精度浮点：1.94 存成 1.9400000572…，乘 1100 后向上取整多 1，所以每击多「倍率 × 1」；
    阵型加成等战斗中加成在面板单精度化之后才加上（精灵试用 trial-11/12 共 15 种破击率组合全部对上，
    其中末炎 1.34 + 阵型 0.2 多 1、1.54 来自养成却不多，只有这种顺序能同时解释）。exact 为旧算法。
    """
    if panel_break + break_bonus <= 0:
        return 0
    percent = round(multiplier * 100, 6)    # 去掉浮点尾数（2.2 × 100 = 220.00000000000003）
    if rounding == "f32_ceil":
        return percent * math.ceil((_f32(panel_break) + _f32(break_bonus)) * 1100)
    return (panel_break + break_bonus) * percent * 1100


def source_zone_components(mode, a, t):
    """返回本次攻击和受击使用的来源乘区明细与合并系数。

    返回值契约固定为 3 元组 `(zones_up, zones_down, factor)`：
    `zones_up` = 攻方各乘区的「伤害提升」、`zones_down` = 受方各乘区的「受伤减少」，
    `factor` = 两份明细的合并系数。乘区只承载这两项（`mods.ZONE_MOD_KEYS`，2026-11-20 L4 收官
    B 组 G1 复核）：其余修正项即使状态标了 `zone` 也不进乘区、照常并入普通修正，所以不会出现
    「被 `status_mods(zoned=True)` 剔掉、又没有进 factor」的静默丢失，本函数的字段与返回值逐位不变。
    `source_zones="add"` 时维持旧的空明细 + 1.0。
    """
    if mode == "add":
        return {}, {}, 1.0
    attacker_zones, target_zones = a.zone_mods(), t.zone_mods()
    zones_up = {zone: mods["伤害提升"] for zone, mods in attacker_zones.items() if "伤害提升" in mods}
    zones_down = {zone: mods["受伤减少"] for zone, mods in target_zones.items() if "受伤减少" in mods}
    factor = 1.0
    for value in zones_up.values():
        factor *= 1 + value
    for value in zones_down.values():
        factor *= 1 - value
    return zones_up, zones_down, factor


def damage_components(engine, a, t, multiplier, judgment, stats_a, stats_t, kind, random_up=None):
    """读取本段伤害分量；调用方在条件修正仍生效时使用。"""
    if random_up is None:
        j = (dict(judgment, injected=True) if judgment is not None else
             {"critical": False, "block": False, "injected": False})
        if judgment is None:
            rng_state = engine.judge.rng.getstate()
            try:
                random_up = engine._random_up(a, j)
            finally:
                engine.judge.rng.setstate(rng_state)
        else:
            random_up = engine._random_up(a, j)
    else:
        j = judgment
    restraint = engine.restraint_coef(a, t, report=False)
    vigour = 1.0
    if (engine.current_kind == "ultimate" and engine.rules["vigour_bonus"] == "mul"
            and engine.current_vigour_before is not None):
        vigour = 1 + max(0, engine.current_vigour_before - 100) / 100.0
    missing = []
    if stats_a["超物攻"] is None or stats_a["超魔攻"] is None:
        missing.append("attacker")
    if kind is not None:
        if stats_t[KINDS[kind][1]] is None:
            missing.append("target")
    elif stats_t["超物防"] is None and stats_t["超魔防"] is None:
        missing.append("target")
    break_rate = None
    if "破击率" in a.panel:
        break_rate = (a.panel.get("破击率") or 0) + a.mod("破击率")
    break_extra = engine._break_extra(a, multiplier)
    if "破击率" not in a.panel and missing:
        break_extra = None
    percent = round(multiplier * 100, 6)    # 去掉浮点尾数（2.2 × 100 = 220.00000000000003）
    fixed = engine.statuses.get_all(a.uid, "固伤提升")
    fixed_up = percent * sum((s.params.get("value") or 0) * s.stacks for s in fixed) if fixed else 0
    whole = engine.statuses.get_all(a.uid, "全伤提升")
    whole_up = percent * sum((s.params.get("value") or 0) * s.stacks for s in whole) if whole else 0
    instant = engine.statuses.get(a.uid, "瞬杀")
    instant_up = instant.params.get("value", 3999999) if instant is not None else 0
    reduction = engine.statuses.get_all(t.uid, "固伤降低")
    fixed_down = percent * sum((s.params.get("value") or 0) * s.stacks for s in reduction) \
        if reduction else 0
    solid = engine.statuses.get(t.uid, "坚固防御")
    solid_down = solid.params.get("value", 0) if solid is not None else 0
    zones_up, zones_down, zone_factor = engine._source_zone_components(a, t)
    final_down = [value for value, _source in t.final_down]
    final_factor = 1.0
    if engine.rules["final_down"] == "mul":
        for value in final_down:
            final_factor *= 1 - value
    return {
        "multiplier": multiplier,
        "attacker_stats": stats_a,
        "target_stats": stats_t,
        "kind": kind,
        "damage_up": a.mod("伤害提升"),
        "damage_down": a.mod("伤害降低"),
        "hero_up": a.hero_up,
        "random_up": random_up,
        "random_up_range": ([sum(lo for lo, _ in a.random_up), sum(hi for _, hi in a.random_up)]
                             if a.random_up else None),
        "random_up_mode": engine.rules["random_up_mode"],
        "taken_down": t.mod("受伤减少"),
        "taken_up": t.mod("受伤提升"),
        "zones_up": zones_up,
        "zones_down": zones_down,
        "zone_factor": zone_factor,
        "source_zones": engine.rules["source_zones"],
        "final_down": final_down,
        "final_factor": final_factor,
        "hero_down": t.hero_down,
        "hero_rates": engine.rules["hero_rates"],
        "restraint": restraint,
        "attacker_element": a.element,
        "target_element": t.element,
        "vigour": vigour,
        "vigour_before": engine.current_vigour_before,
        "skill_kind": engine.current_kind,
        "critical": bool(j.get("critical")),
        "block": bool(j.get("block")),
        "crit_bonus": a.mod("暴伤提升"),
        "crit_factor": engine.rules["crit_factor"],
        "block_factor": engine.rules["block_factor"],
        "crit_bonus_mode": engine.rules["crit_bonus_mode"],
        "break_rate": break_rate,
        "break_extra": break_extra,
        "fixed_up": fixed_up,
        "whole_up": whole_up,
        "instant_up": instant_up,
        "fixed_down": fixed_down,
        "solid_down": solid_down,
        "immune": False,
        "power": engine.statuses.has(a.uid, "终湮灵力"),
        "missing": missing,
        # 白板保底伤害：非白板恒为 False（字段齐全，便于查看器与对照判断）；
        # 白板分支在返回前改写为 True 并补 whiteboard_attack
        "whiteboard_floor": False,
        "whiteboard_attack": None,
    }


def predict_with_conditions(engine, a, t, multiplier, source, judgment, decision=None,
                            dodge_bonus=0.0, skip_dodge=False):
    stats_a = {k: a.stat(k) for k in STATS}
    stats_t = {k: t.stat(k) for k in STATS}
    kind = (attack_kind(stats_a) if stats_a["超物攻"] is not None and stats_a["超魔攻"] is not None
            else None)
    # 单位指定的攻击类型优先：克隆体跟随被克隆者（trial-35）；白板精英按图鉴职业（双攻常设成相等，
    # 引擎无法自行判断，之前会整场记「不支持」）
    if (a.spec.get("attack_kind") in ("物", "魔") and stats_a["超物攻"] is not None
            and stats_a["超魔攻"] is not None):
        kind = a.spec["attack_kind"]
    if stats_a["超物攻"] is None or stats_a["超魔攻"] is None:
        engine.unsupported("%s 缺少攻防面板，无法计算伤害" % a.uid, source)
        components = engine._damage_components(a, t, multiplier, judgment, stats_a, stats_t, kind)
        return None, [], None, None, None, components
    # 白板精英的直接伤害是服务端保底 floor(5%×(攻击+3600))+1，与目标防御、增减伤、暴击、格挡都无关
    # （精灵试用 trial-9，见 RULE_STATUS「白板保底伤害」）。放在「双攻相等判不出类型」之前：白板双攻常设成
    # 相等，旧代码会把它整段记「不支持」。判定照常在下面按原顺序结算（随机数消耗顺序不变），只是不影响伤害值。
    if (engine.rules["whiteboard_floor"] == "additive"
            and a.spec.get("race_id") in tuple(engine.era.whiteboard_races or ())):
        return engine._whiteboard_additive(a, t, multiplier, judgment, decision, dodge_bonus, skip_dodge,
                                         stats_a, stats_t, kind)
    if (engine.rules["whiteboard_floor"] == "on"
            and a.spec.get("race_id") in tuple(engine.era.whiteboard_races or ())):
        if kind is None:
            kind = clone_attack_kind(a.spec)     # 双攻相等：按图鉴职业十位（白板 job "32" → 魔）
        j = (dict(decision) if decision is not None else
             dict(judgment, injected=True) if judgment is not None else
             engine.judge.decide(a, t, dodge_bonus=dodge_bonus, skip_dodge=skip_dodge))
        power = engine.statuses.has(a.uid, "终湮灵力")
        if power:
            j["block"] = False
        elif engine.statuses.has(a.uid, "无视格挡") and not j["injected"]:
            j["block"] = False
        elif engine.rules["block_mode"] == "power" and not j["injected"]:
            j["block"] = engine.counter(t.uid, "格挡之力") >= round(multiplier * 100)
        random_up = engine._random_up(a, j)
        components = engine._damage_components(a, t, multiplier, j, stats_a, stats_t, kind, random_up)
        # 攻击类型还判不出（面板双攻相等且没有职业信息）时取较高的超攻，保底值在双攻相等时与选项无关
        attack = (stats_a[KINDS[kind][0]] if kind is not None
                  else max(stats_a["超物攻"], stats_a["超魔攻"]))
        scale = multiplier if engine.rules["whiteboard_floor_multiplier"] == "scale" else None
        value = whiteboard_floor_damage(attack, scale)
        notes = ["白板保底伤害 5%×(攻击+3600)+1（精灵试用 trial-9）"]
        if scale is not None:
            notes.append("白板保底伤害按倍率 %s 缩放（待验证）" % multiplier)
        if power:
            notes.append("终湮灵力：格挡与免疫不生效，不消耗免疫效果")
        components["whiteboard_floor"] = True
        components["whiteboard_attack"] = attack
        return value, notes, kind, j, None, components
    if kind is None:
        engine.unsupported("%s 的物攻与魔攻相等，无法判断伤害类型" % a.uid, source)
        components = engine._damage_components(a, t, multiplier, judgment, stats_a, stats_t, kind)
        return None, [], None, None, None, components
    akey, dkey = KINDS[kind]
    defense = stats_t[dkey]
    # 「攻击带有[X]的精灵时无视其N%防御」（撼空龙皇 7257 天命）：条件修正按本次结算生效，
    # 有效防御 ×(1−比例)，比例按 0–1 截断；默认 0 不影响任何现有结果
    ignore_defense = min(1.0, max(0.0, a.active_mods.get("无视防御", 0.0)))
    if ignore_defense and defense is not None:
        defense = defense * (1 - ignore_defense)
    if defense is None:
        engine.unsupported("%s 缺少攻防面板，无法计算伤害" % t.uid, source)
        components = engine._damage_components(a, t, multiplier, judgment, stats_a, stats_t, kind)
        return None, [], kind, None, None, components
    j = (dict(decision) if decision is not None else
         dict(judgment, injected=True) if judgment is not None else
         engine.judge.decide(a, t, dodge_bonus=dodge_bonus, skip_dodge=skip_dodge))
    power = engine.statuses.has(a.uid, "终湮灵力")
    if power:
        j["block"] = False
    elif engine.statuses.has(a.uid, "无视格挡") and not j["injected"]:
        j["block"] = False
    elif engine.rules["block_mode"] == "power" and not j["injected"]:
        j["block"] = engine.counter(t.uid, "格挡之力") >= round(multiplier * 100)
    random_up = engine._random_up(a, j)
    components = engine._damage_components(a, t, multiplier, j, stats_a, stats_t, kind, random_up)
    value, notes = engine._hit(stats_a[akey], defense, multiplier, a, t, j, random_up)
    if power:
        notes.append("终湮灵力：格挡与免疫不生效，不消耗免疫效果")
    break_extra = engine._break_extra(a, multiplier)
    if value is not None:
        # 破击率加伤：攻击伤害增加「倍率(百分数) × 每 1% 破击加伤」，不受暴击、格挡影响（200% 技能倍率取 200，
        # 与固伤同口径；灵初路因加德 12 场：我方高破击攻击者的残差正好等于这一项）。放在这里而不是
        # strike 里，是因为条件修正的破击率要同时用于判定与加伤，两处必须是同一个值。
        if break_extra > 0:
            value, notes = value + break_extra, list(notes) + ["破击率加伤 %s" % break_extra]
    if components is not None:
        if "破击率" not in a.panel and components["missing"]:
            components["break_extra"] = None
        else:
            components["break_extra"] = break_extra
    ran = engine._random_range(a, t, stats_a[akey], defense, multiplier, j) if j["injected"] else None
    if ran is not None and break_extra > 0:
        # 区间两端与预测值同口径：破击加伤不吃随机增伤，两端都加上同一份
        ran = [x + break_extra if x is not None else None for x in ran]
    return value, notes, kind, j, ran, components
