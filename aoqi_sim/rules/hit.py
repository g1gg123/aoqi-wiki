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
    if base < 0:
        base = 0.0
        notes.append("攻击低于防御，按 0 计（待验证）")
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
