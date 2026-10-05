"""单次攻击伤害：其他增减伤按加法，插件来源乘区与英雄技独立乘算，含暴击与格挡倍率。"""
import math

from ..damage import damage


def hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules, *,
               hero_up=0.0, hero_down=0.0, zone_factor=1.0, crit_bonus=0.0, restraint=1.0, vigour=1.0):
    """返回 (向下取整的伤害, 说明列表)。说明列出本次用到的近似或假设。

    来源乘区与英雄技分别由 source_zones、hero_rates 选择独立乘区或旧加法模型；暴伤提升由 crit_bonus_mode 选择加算或乘算。
    """
    notes = []
    base = damage(attack, defense, multiplier, damage_up, damage_taken_down)
    # 攻击不高于防御时核心取 1，再乘暴击、格挡（精灵试用：雷 333%/666% 打 300 万防白板，扣掉破击与固伤后核心 2 = 1 × 暴击；
    # 末炎 400% 不暴击 1、暴击 2；先取 1 再乘倍率会是 3.33/6.66，不符）。攻防正好相等的情况没有样本，按同样处理。
    floor_one = base <= 0
    if floor_one:
        base = 0.0
        notes.append("攻击不高于防御，核心取 1（精灵试用确认）")
    if rules.get("source_zones", "mul") == "mul" and zone_factor != 1:
        base *= zone_factor
        notes.append("来源乘区 ×%.4f" % zone_factor)
    if rules.get("hero_rates", "mul") == "mul":
        hero_factor = (1 + hero_up) * (1 - hero_down)
        if hero_factor != 1:
            base *= hero_factor
            notes.append("英雄技增减伤 ×%.4f（独立乘区）" % hero_factor)
    if restraint != 1:
        base *= restraint
        notes.append("属性克制 ×%s" % restraint)
    if vigour != 1:
        base *= vigour
        notes.append("超杀气势加成 ×%s" % vigour)
    if floor_one:
        base = 1.0
    if critical:
        if rules["crit_bonus_mode"] == "mul":
            base *= rules["crit_factor"] * (1 + crit_bonus)
        else:
            base *= rules["crit_factor"] + crit_bonus
        if crit_bonus:
            notes.append("暴伤提升按乘算叠到暴击倍率（与已验证的加算不同）" if rules["crit_bonus_mode"] == "mul"
                         else "暴伤提升按加算叠到暴击倍率")
    if block:
        base *= rules["block_factor"]
        notes.append("格挡倍率为近似值")
    return int(math.floor(base)), notes
