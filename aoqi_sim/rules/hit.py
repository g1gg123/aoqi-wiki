"""单次攻击伤害：按规则选择逐乘区或末尾取整，含暴击与格挡倍率。"""
import math

from ..damage import damage
from .damage_pipeline import DamageContext, LINGCHU_STAGED_PIPELINE, append_crit_note


def hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules, *,
               hero_up=0.0, hero_down=0.0, zone_factor=1.0, zone_up=1.0, zone_down=1.0,
               random_up=0.0, damage_taken_up=0.0, damage_down=0.0,
               crit_bonus=0.0, restraint=1.0, vigour=1.0, restraint_restore=False,
               late_up=1.0, late_down=1.0, pipeline=None):
    """返回 (向下取整的伤害, 说明列表)。说明列出本次用到的近似或假设。

    restraint_restore：[逆克制不减伤]，restraint 传原克制系数（低于 1），先按它取整再除回去。
    late_up / late_down：后置乘区（[元素活化]、技能增伤，见 mods.LATE_ZONES）的合并系数，只在逐乘区取整时单独成步；
    zone_factor 已包含它们，末尾取整模式照旧整体相乘。
    pipeline：指定伤害管线（见 `rules.damage_pipeline`）时直接执行它，忽略 staged 判定与末尾取整分支；
    并行轨道的引擎在 `era.damage_pipeline` 非空时以 `pipeline=...` 传入即可换用新世代口径。
    """
    notes = []
    staged_requested = rules.get("core_rounding", "staged") == "staged"
    staged = (staged_requested and rules.get("source_zones", "mul") == "mul"
              and rules.get("hero_rates", "mul") == "mul"
              and rules.get("random_up_mode", "mul") == "mul")

    if pipeline is not None or staged:
        # 显式指定的管线优先（并行轨道的 era.damage_pipeline）；否则用逐位复刻旧 staged 分支的灵初管线。
        ctx = DamageContext(
            attack=attack, defense=defense, multiplier=multiplier, damage_up=damage_up,
            damage_taken_down=damage_taken_down, critical=critical, block=block, rules=rules,
            hero_up=hero_up, hero_down=hero_down, zone_factor=zone_factor, zone_up=zone_up,
            zone_down=zone_down, random_up=random_up, damage_taken_up=damage_taken_up,
            damage_down=damage_down, crit_bonus=crit_bonus, restraint=restraint, vigour=vigour,
            restraint_restore=restraint_restore, late_up=late_up, late_down=late_down,
        )
        active = pipeline if pipeline is not None else LINGCHU_STAGED_PIPELINE
        return active.run(ctx)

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
        notes.append("格挡倍率 ×%s（612 条样本实证）" % rules.get("block_factor", 0.5))
    if staged_requested:
        notes.append("旧选项退回末尾取整")
    return int(math.floor(base)), notes


def _append_crit_note(notes, rules, crit_bonus):
    # 说明文本只有一处实现（damage_pipeline.append_crit_note），避免管线与末尾取整两条分支漂移。
    append_crit_note(notes, rules, crit_bonus)
