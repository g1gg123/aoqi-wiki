"""可替换的规则模块。每项规则独立，带验证状态；scene.rules 可覆盖默认值。"""
import math

from ..model import InputError

DEFAULT_RULES = {
    "order": "slot",             # 每方常规队列的排序：slot 按格子编号 / speed 按速度降序
    "first": "team_speed",       # 大回合的先手方：team_speed 全员速度高者 / challenger 挑战方
    "target": "front_same_row",  # 单体选目标（待研究）
    "ult_threshold": 100,        # 气势达到该值放超杀（待研究）
    "ult_cost": "all",           # 放超杀后的气势：all 清零 / 数值 扣除（待研究）
    "normal_gain": 50,           # 普攻后自身气势增加（待研究）
    "crit_factor": 1.96,         # 暴击倍率（近似，实测约 1.96 并另有常数项）
    "block_factor": 0.5,         # 格挡倍率（近似）
    "block_mode": "power",       # power 消耗格挡之力 / chance 概率判定
    "combo_trigger": "self",     # 连携储备的触发：self 持有者自己出手后 / ally 己方任一精灵出手后（待验证）
    "crit_bonus_mode": "add",    # 暴伤提升并入暴击倍率的方式：add 加算 / mul 乘算（待验证）
    "random_up_mode": "add",     # 随机增伤的合并方式：add 并入伤害提升 / mul 独立乘区（待验证）
    "restraint": "mul",          # 属性克制：mul 独立乘区 / off 不计克制
    "vigour_bonus": "mul",       # 超杀气势加成：mul 独立乘区 / off 不计
}

RULE_STATUS = {
    "免疫之力": "推断（官方词条 + 刷关战报）：格挡优先；只有攻击者带[无视格挡]时才消耗倍率×200 点格挡之力换 1 次免疫（待验证）",
    "无视格挡": "攻击者带该状态时本段不能格挡、不扣格挡之力（状态来源技能尚未翻译）",
    "破击率": "文档确认（官方属性说明）：攻击伤害增加破击率 × 倍率 × 1100，不受暴击、格挡影响；毁灭伤害部分未建模",
    "格挡之力": "文档确认（官方属性说明）：开战获得 floor(格挡率 × 600) 点，消耗按倍率 × 100 点；7 场刷关重放显示每段受击在点数够本次消耗时自动扣点（不够则不扣，判定格挡时仍扣到 0），与战报是否真的格挡无关（待验证）",
    "战意激增": "文档确认（官方词条「下1次攻击时，提升ARG攻击伤害倍率」）：本次出手的全部攻击段倍率加上状态参数，攻击段结算后消耗，没有目标时不消耗（待验证）",
    "暴击率阈值": "文档确认（官方属性说明）：按开战面板判断，双方完整回合合计第 10、20 次结束后只给存活单位增加 20%；计数方式与存活限制待验证",
    "战斗狂潮": "已验证（1 场时序：额外回合后保留，下一个非额外完整回合归己方）",
    "通灵": "已验证（14 场：完整回合末触发、消耗全部、额外完整回合、形态整场持续）；双方同时满足的先后待验证",
    "暴伤提升": "待验证（皇威破军/神怒裂穹：加到暴击倍率还是乘到暴击倍率，由 crit_bonus_mode 选择，两种都未定）",
    "随机增伤": "待验证（弑戮无赦/诛敌不息：每次攻击在区间内随机取值，并入伤害提升还是独立乘区由 random_up_mode 选择；"
             "重放与对照取中值）",
    "条件修正": "文档确认（官方星灵文字），叠加与上限待验证",
    "状态修正": "文档确认（伤害提升/受伤降低/受伤提升/暴伤提升/暴击率提升/元素活化随状态到期失效，同名截到词条上限），上限是否与常驻加成合并待验证",
    "全伤提升": "文档确认（攻击伤害 + 倍率 × ARG，不受暴击格挡），毁灭伤害部分未建模",
    "固伤与全伤": "部分验证（对照战报：倍率按百分数取，[固伤提升·5000] 在 200% 技能上加 1,000,000，格挡不减半）；固伤降低同口径、暴击是否翻倍待验证",
    "强化与抵抗之力": "文档确认（获得效果时消耗；每大回合开始恢复到面板值），强化之力是否恢复、抵抗是否自动消耗待验证",
    "子句翻译": "待验证（同名状态再次获得只刷新，写明可叠加时叠层；令目标只取首个目标）",
    "坚固防御": "文档确认（每次攻击减定值），叠加方式待验证",
    "场景处理器": "关卡规则用阵营处理器实现",
    "开战生命": "已验证",
    "伤害公式": "部分验证（减法、攻防同系数、增减伤加法已确认）",
    "属性克制": "部分验证（灵初路因加德 7 场：系数 1.0/1.5 两组修正后偏差一致，为独立乘区）；破击、固伤、全伤加伤是否受克制，逆克制减免类效果、战斗中改属性待验证",
    "超杀气势加成": "部分验证（对照战报：超杀时出手前气势超过 100 每点 +1%，独立乘区，比值 1.29996/1.30003）；有无上限待验证",
    "阵型加成": "部分验证（对照战报：超物攻+5% = 面板 × 5%）；其余选项按同样口径实现，待验证",
    "暴击": "近似",
    "格挡": "近似",
    "出手顺序": "部分验证（2 种阵容配置：队列按格子编号；一回合多次行动、中途出队与额外回合待研究）",
    "先手方": "部分验证（2 种阵容配置：开战时全员速度高者先手且各大回合不变）",
    "选目标": "待研究",
    "出手前选目标": "待验证（先选目标再触发出手前；钩子改变目标可选性后不重新选择）",
    "集中与隐身": "待验证（集中优先、隐身排除，全员隐身时失效）",
    "龙尊觉醒": "约定（我方按极限战斗力取前 2；敌方缺数据时上阵龙尊全部持有），待验证",
    "技能选择与气势": "待研究",
    "命中暴击格挡概率": "待研究",
    "连携上限": "社区说明（每个完整回合全阵最多 4 次，与官方词条一致），待验证",
    "连携触发": "待验证（社区：持有者自己出手后；官方词条字面：己阵精灵出手后），由 combo_trigger 选择",
    "额外回合时机": "部分验证（雷的大回合末额外回合追加在队尾；大回合初、完整回合后待验证）",
    "状态叠加": "待验证（同名合并：叠层、次数相加、持续时间取长）",
    "毁灭伤害": "待验证（不受增减伤，先扣灵盾）",
    "死亡复生": "待验证（不出队、不触发击杀）",
    "灵初被动气势": "部分验证（灵初关 4 场：持有灵初被动的单位普攻不加基础气势）",
}

_CHOICES = {"order": ("slot", "speed"), "first": ("team_speed", "challenger"), "target": ("front_same_row",),
            "combo_trigger": ("self", "ally"), "block_mode": ("power", "chance"),
            "crit_bonus_mode": ("add", "mul"), "random_up_mode": ("add", "mul"),
            "restraint": ("mul", "off"), "vigour_bonus": ("mul", "off")}

_NUMERIC = ("ult_threshold", "ult_cost", "normal_gain", "crit_factor", "block_factor")


def _check_number(key, value):
    """数值规则项必须是非 bool、有限且不小于 0 的 int/float。"""
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not ok or not math.isfinite(value) or value < 0:
        raise InputError("scene.rules.%s 应为不小于 0 的数值，实际为 %r" % (key, value))


def merge_rules(overrides):
    out = dict(DEFAULT_RULES)
    for key, value in (overrides or {}).items():
        if key not in DEFAULT_RULES:
            raise InputError("未知规则项：%s" % key)
        out[key] = value
    for key, allowed in _CHOICES.items():
        if out[key] not in allowed:
            raise InputError("规则 %s 应为 %s 之一" % (key, "、".join(allowed)))
    if out["ult_cost"] != "all" and not isinstance(out["ult_cost"], (int, float)):
        raise InputError("规则 ult_cost 应为 all 或数值")
    for key in _NUMERIC:
        if key == "ult_cost" and out[key] == "all":
            continue
        _check_number(key, out[key])
    return out
