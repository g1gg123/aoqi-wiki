"""单次攻击伤害：按规则选择逐乘区或末尾取整，含暴击与格挡倍率。"""
import math

from ..damage import damage


def hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules, *,
               hero_up=0.0, hero_down=0.0, zone_factor=1.0, zone_up=1.0, zone_down=1.0,
               random_up=0.0, damage_taken_up=0.0, damage_down=0.0,
               crit_bonus=0.0, restraint=1.0, vigour=1.0, restraint_restore=False,
               late_up=1.0, late_down=1.0):
    """返回 (向下取整的伤害, 说明列表)。说明列出本次用到的近似或假设。

    restraint_restore：[逆克制不减伤]，restraint 传原克制系数（低于 1），先按它取整再除回去。
    late_up / late_down：后置乘区（[元素活化]、技能增伤，见 mods.LATE_ZONES）的合并系数，只在逐乘区取整时单独成步；
    zone_factor 已包含它们，末尾取整模式照旧整体相乘。
    """
    notes = []
    staged_requested = rules.get("core_rounding", "staged") == "staged"
    staged = (staged_requested and rules.get("source_zones", "mul") == "mul"
              and rules.get("hero_rates", "mul") == "mul"
              and rules.get("random_up_mode", "mul") == "mul")

    if staged:
        if attack <= defense:
            base = 1.0
            notes.append("攻击不高于防御，核心取 1（精灵试用确认）")
            notes.append("逐乘区向下取整")
            if critical:
                if rules.get("crit_bonus_mode", "add") == "mul":
                    base *= rules.get("crit_factor", 2.0) * (1 + crit_bonus)
                else:
                    base *= rules.get("crit_factor", 2.0) + crit_bonus
                _append_crit_note(notes, rules, crit_bonus)
            if block:
                base *= rules.get("block_factor", 0.5)
                notes.append("格挡倍率为近似值")
            return int(math.floor(base)), notes

        base = attack - defense
        notes.append("逐乘区向下取整")

        def step(factor):
            return math.floor(base * factor)

        if restraint != 1:
            # 属性克制是攻防差之后的第一步（精灵试用 trial-18：末炎打诺雅 130 气势只有「开头」对得上，
            # 白骑士打雷排除「增伤后」；trial-2 末炎打坎德尔排除「觉醒后」）
            base = step(restraint)
            notes.append("属性克制 ×%s" % restraint)
            if restraint_restore:
                # [逆克制不减伤]：照常乘克制并取整，再除回去（trial-22 星格打白骑士：奇数攻防差少 1）
                base = math.floor(base / restraint)
                notes.append("逆克制不减伤 ÷%s" % restraint)
        if vigour != 1:
            base = step(vigour)
            notes.append("超杀气势加成 ×%s" % vigour)
        if damage_up != 0:
            base = step(1 + damage_up)
        if zone_up != 1:
            base = step(zone_up)
            notes.append("来源增伤乘区 ×%.4f" % zone_up)
        if hero_up != 0:
            # 英雄技伤害提升紧跟觉醒增伤、在倍率之前（精灵试用 trial-16：玄皇 + 哆啦英雄技打白板 51 击唯一位置），
            # 在[伤害降低]之前（trial-17 K1：玄皇 13 击）
            base = step(1 + hero_up)
            notes.append("英雄技伤害提升 ×%.4f（独立乘区）" % (1 + hero_up))
        if late_up != 1:
            base = step(late_up)
            notes.append("后置增伤乘区 ×%.4f" % late_up)
        if damage_down != 0:
            base = step(1 - damage_down)
            notes.append("伤害降低 ×%.4f" % (1 - damage_down))
        if multiplier != 1:
            base = step(multiplier)
        # 倍率之后先乘受击方[受伤降低]与觉醒减伤（全部试用重放拟合：909 段中唯一提升的顺序；trial-17 白骑士打哆啦
        # 1548871 只有觉醒减伤在英雄技受伤减少之前能对上）
        if damage_taken_down != 0:
            base = step(1 - damage_taken_down)
        if zone_down != 1:
            base = step(zone_down)
            notes.append("来源减伤乘区 ×%.4f" % zone_down)
        # 倍率与暴击之间：英雄技受伤减少 → 受伤提升 → 随机增伤（trial-17 K2：白骑士 9578170 只有英雄技受伤减少在前
        # 能对上；K3：[受伤提升]叠满 ×2.5 后核心对 5 的余数 0～4 都有，随机增伤在其后；trial-11：随机增伤在倍率后、暴击前）
        if hero_down != 0:
            base = step(1 - hero_down)
            notes.append("英雄技受伤减少 ×%.4f（独立乘区）" % (1 - hero_down))
        if late_down != 1:
            base = step(late_down)
            notes.append("后置减伤乘区 ×%.4f" % late_down)
        if damage_taken_up != 0:
            base = step(1 + damage_taken_up)
            notes.append("受伤提升 ×%.4f" % (1 + damage_taken_up))
        if random_up != 0:
            base = step(1 + random_up)
            notes.append("随机增伤 ×%.4f" % (1 + random_up))
        if critical:
            if rules.get("crit_bonus_mode", "add") == "mul":
                crit_factor = rules.get("crit_factor", 2.0) * (1 + crit_bonus)
            else:
                crit_factor = rules.get("crit_factor", 2.0) + crit_bonus
            base = step(crit_factor)
            _append_crit_note(notes, rules, crit_bonus)
        if block:
            # 格挡在暴击之后（精灵试用 trial-20：无限未来暴击打熊猫被格挡，872875；格挡在前会是 872874）
            block_factor = rules.get("block_factor", 0.5)
            base = step(block_factor)
            notes.append("格挡倍率为近似值")
        return int(base), notes

    # final 模式以及旧加法选项均保留原来的整体公式和末尾取整。
    legacy_damage_up = damage_up - damage_down
    legacy_multiplier = multiplier
    if rules.get("random_up_mode", "mul") == "mul":
        legacy_multiplier *= 1 + random_up
    else:
        legacy_damage_up += random_up
    legacy_taken_down = damage_taken_down - damage_taken_up
    base = damage(attack, defense, legacy_multiplier, legacy_damage_up, legacy_taken_down)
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
    if restraint != 1 and not restraint_restore:
        base *= restraint
        notes.append("属性克制 ×%s" % restraint)
    if vigour != 1:
        base *= vigour
        notes.append("超杀气势加成 ×%s" % vigour)
    if floor_one:
        base = 1.0
    if critical:
        if rules.get("crit_bonus_mode", "add") == "mul":
            base *= rules.get("crit_factor", 2.0) * (1 + crit_bonus)
        else:
            base *= rules.get("crit_factor", 2.0) + crit_bonus
        _append_crit_note(notes, rules, crit_bonus)
    if block:
        base *= rules.get("block_factor", 0.5)
        notes.append("格挡倍率为近似值")
    if staged_requested:
        notes.append("旧选项退回末尾取整")
    return int(math.floor(base)), notes


def _append_crit_note(notes, rules, crit_bonus):
    if crit_bonus:
        notes.append("暴伤提升按乘算叠到暴击倍率（与已验证的加算不同）"
                     if rules.get("crit_bonus_mode", "add") == "mul"
                     else "暴伤提升按加算叠到暴击倍率")
