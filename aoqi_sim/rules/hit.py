"""单次攻击伤害：减法公式（部分验证）+ 暴击倍率（已验证 2.0）、格挡近似倍率。"""
import math

from ..damage import damage


def hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules, *,
               crit_bonus=0.0, restraint=1.0, vigour=1.0):
    """返回 (向下取整的伤害, 说明列表)。说明列出本次用到的近似或假设。

    暴伤提升怎么并入暴击倍率由规则 crit_bonus_mode 决定：add 是加算（已验证），mul 是乘算（保留作对照）。
    """
    notes = []
    base = damage(attack, defense, multiplier, damage_up, damage_taken_down)
    if base < 0:
        base = 0.0
        notes.append("攻击低于防御，按 0 计（待验证）")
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
