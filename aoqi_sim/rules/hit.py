"""单次攻击伤害：减法公式（部分验证）+ 暴击、格挡近似倍率。"""
import math

from ..damage import damage


def hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules, *, crit_bonus=0.0):
    """返回 (向下取整的伤害, 说明列表)。说明列出本次用到的近似或假设。"""
    notes = []
    base = damage(attack, defense, multiplier, damage_up, damage_taken_down)
    if base < 0:
        base = 0.0
        notes.append("攻击低于防御，按 0 计（待验证）")
    if critical:
        base *= rules["crit_factor"] + crit_bonus
        notes.append("暴击倍率为近似值")
        if crit_bonus:
            notes.append("暴伤提升按加法叠到暴击倍率（待验证）")
    if block:
        base *= rules["block_factor"]
        notes.append("格挡倍率为近似值")
    return int(math.floor(base)), notes
