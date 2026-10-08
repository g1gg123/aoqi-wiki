"""积木：插件可用的最小效果单元。

首版只实现骨架用得到的积木；PLANNED 中的积木可以写进配置并通过加载校验，
运行到时记录「不支持」。「击杀后加属性」= 时机「击杀」+ 积木「属性加成」，不是单独积木。
"""
import math

from .jobs import BASE_JOBS, base_job
from .model import STATS
from .mods import MOD_KEYS, WHEN_KEYS, WHEN_TRUE_KEYS
from .status import DURATION_UNITS, TAGS, Status


class PluginError(ValueError):
    pass


# 面板属性能写的组：四项超属性之外，特殊属性（暴击率等）也按定值加到面板（积木「属性加成」）。
# 特殊属性只有定值加法：面板里的特殊属性是绝对值，比例写法（rate）在判定里读不到。
STAT_GROUPS = {"超物攻": ("超物攻",), "超魔攻": ("超魔攻",), "超物防": ("超物防",), "超魔防": ("超魔防",),
               "双攻": ("超物攻", "超魔攻"), "双防": ("超物防", "超魔防"), "四项": STATS,
               "暴击率": ("暴击率",), "破击率": ("破击率",), "命中率": ("命中率",), "闪避率": ("闪避率",),
               "格挡率": ("格挡率",), "防暴率": ("防暴率",)}
SPECIAL_STATS = ("暴击率", "破击率", "命中率", "闪避率", "格挡率", "防暴率")
IMPLEMENTED = {
    "属性加成": {"stat": "stat", "value": "number", "mode?": "mode", "unique?": "str"},
    "伤害提升": {"value": "number", "zone?": "str"},
    "受伤减少": {"value": "number", "zone?": "str"},
    "最终减伤": {"value": "number"},
    "暴伤提升": {"value": "number"},
    "随机增伤": {"min": "number", "max": "number"},
    "条件修正": {"key": "mod_key", "value": "number", "when?": "when", "unique?": "str", "zone?": "str"},
    "改气势": {"value": "number", "cost?": "cost", "to_full?": "bool"},
    "改阵营资源": {"resource": "str", "value": "number", "side": "side", "set?": "bool"},
    "吸收": {"what": "str", "max": "number"},
    "吸收阵营资源": {"resource": "str", "value?": "number", "value_from_team_count?": "team_count"},
    "按状态种类加阵营资源": {"resource": "str", "side": "side", "tags_all": "string_list",
                         "tags_any": "string_list"},
    "按克制倍率降魂": {"per": "number"},
    "百分比伤害": {"multiplier": "number"},
    "毁灭伤害": {"value?": "number", "rate?": "number", "rate_of_hit?": "number", "value_of_hit?": "bool",
              "value_from_hit?": "hit_multiplier_pct", "split_total?": "bool"},
    "加状态": {"name": "str", "stacks?": "count", "max_stacks?": "count", "charges?": "count",
              "duration?": "duration", "tags?": "tags", "params?": "dict", "cost?": "cost",
              "upgrade?": "upgrade", "shared?": "count", "slot_boost?": "slot_boost",
              "panel_param?": "panel_param", "record_source?": "bool", "gain_counter?": "str"},
    "移除状态": {"name": "str", "prefix?": "bool", "charges?": "count", "value?": "number"},
    "按顺序移除状态": {"options": "status_options"},
    "有状态时": {"name": "str", "effects": "effects"},
    "清空灵盾": {},
    "移除格挡之力": {"value": "count", "cap_name?": "str"},
    "移除阵营资源": {"resource": "str", "value": "count", "cap_name?": "str"},
    "改灵盾": {"to": "count"},
    "强化倍率": {"from": "multiplier_rate", "add_rate?": "number"},
    "结算危机信号": {},
    "独立计时触发": {"name": "str", "turns": "count", "effects": "effects", "selector?": "str"},
    "加灵盾": {"value?": "number", "base_hp_rate?": "number", "base?": "str",
             "value_from_hit?": "hit_multiplier_pct", "split_total?": "bool",
             "target_block_power?": "number"},
    "重新触发状态获得": {"name": "str"},
    "加单位标签": {"tag": "str"},
    "增加强化之力上限": {"value": "count"},
    "回血": {"value?": "number", "base_hp_rate?": "number", "base_hp_rate_by_target_hp?": "hp_rate_map",
             "base?": "str", "revive?": "bool"},
    "额外出手": {"kind": "extra_kind", "times?": "count"},
    "额外回合": {"when": "turn_when"},
    "改计数": {"name": "str", "value": "number", "cap?": "number", "set?": "bool",
             "value_from_hit?": "hit_value", "panel_value?": "panel_param"},
    "累计伤害触发": {"counter": "str", "threshold": "count", "max_triggers": "count",
                    "effects": "effects", "reset_excess?": "bool", "damage?": "damage_note"},
    "分配状态": {"name": "str", "count": "count", "charges?": "count", "duration?": "duration",
              "tags?": "tags", "params?": "dict"},
    "复制状态汇总": {"names": "string_list", "caps": "number_map"},
    "借出暴击率": {"max": "number"},
    "献祭生命": {"value": "number"},
    "创建回合资源": {"resource": "str", "value": "number", "turns": "count"},
    "付费后执行": {"kind": "str", "value": "count", "effects": "effects"},
    "随机选择执行": {"selector": "str", "effects": "effects"},
    "转移同横排灵盾": {},
    "触发天权圣令": {},
    "结算气势之种": {},
    "结算灵盾之种": {},
    "无操作": {"note": "str"},
    "生命上限提升": {"rate": "number"},
    "消耗状态": {"name": "str", "n?": "count"},
    "结算欣欣蒸荣": {"target?": "reward_target", "name?": "str"},
    "变为克制属性": {"of?": "str"},
    "变为被克制属性": {"by?": "str", "duration?": "duration"},
    "变为己阵最高战力神攻属性": {},
    "减层": {"name": "str"},
    # 通灵控制：[命运渺远]（阻止通灵，带解除计数）/ [命运骤临]（立刻通灵），两者相抵
    "通灵控制状态": {"name": "psychic_control", "turns?": "count", "turns_step?": "number",
                "turns_min?": "number", "stage?": "str"},
    "加力量": {"kind": "str", "value": "number"},
    "按阵营资源减少": {"resource": "str", "side": "side", "from?": "side"},
}
NEEDS_TARGET = {"属性加成", "伤害提升", "受伤减少", "最终减伤", "暴伤提升", "随机增伤", "条件修正", "改气势", "百分比伤害",
                "加状态", "移除状态", "加灵盾", "回血", "额外出手", "额外回合", "改计数", "毁灭伤害", "生命上限提升",
                "消耗状态", "变为克制属性", "变为被克制属性", "变为己阵最高战力神攻属性", "减层", "吸收",
                "重新触发状态获得", "加单位标签", "增加强化之力上限"}
NEEDS_TARGET.add("累计伤害触发")
NEEDS_TARGET.update(("分配状态", "复制状态汇总", "创建回合资源", "付费后执行", "随机选择执行",
                     "转移同横排灵盾", "触发天权圣令", "献祭生命", "移除格挡之力", "改灵盾",
                     "强化倍率", "结算危机信号", "清空灵盾", "独立计时触发", "通灵控制状态",
                     "加力量", "按顺序移除状态"))
PLANNED = ("固定伤害", "变身")
EXTRA_KINDS = ("连击", "二段连击", "连携", "连续出手", "跟随出手", "随从超杀")
TURN_WHEN = ("大回合初", "完整回合后", "大回合末")


def _is_ref(v):
    return isinstance(v, str) and v.startswith("$")


def _check_refs(v, declared, where):
    """积木中任意位置的「$参数名」都必须是插件声明过的参数。"""
    if _is_ref(v):
        if v[1:] not in declared:
            raise PluginError("%s：引用了未声明的参数 %s" % (where, v[1:]))
    elif isinstance(v, dict):
        for k, x in v.items():
            _check_refs(x, declared, "%s.%s" % (where, k))
    elif isinstance(v, list):
        for n, x in enumerate(v):
            _check_refs(x, declared, "%s[%d]" % (where, n))


def validate_effect(d, where, declared=()):
    if not isinstance(d, dict) or "effect" not in d:
        raise PluginError("%s 缺少 effect" % where)
    name = d["effect"]
    if not isinstance(name, str):
        raise PluginError("%s：effect 应为字符串" % where)
    if name in PLANNED:
        return dict(d)
    spec = IMPLEMENTED.get(name)
    if spec is None:
        raise PluginError("%s：未知积木 %s" % (where, name))
    allowed = {k.rstrip("?") for k in spec} | {"effect"}
    extra = sorted(set(d) - allowed)
    if extra:
        raise PluginError("%s：积木 %s 不支持字段 %s" % (where, name, "、".join(extra)))
    _check_refs(d, declared, where)
    for key, kind in spec.items():
        optional, key = key.endswith("?"), key.rstrip("?")
        if key not in d:
            if optional:
                continue
            raise PluginError("%s：积木 %s 缺少 %s" % (where, name, key))
        if not _is_ref(d[key]):
            _check_value(d[key], kind, "%s.%s" % (where, key))
    if name == "累计伤害触发":
        d = dict(d)
        d["effects"] = [validate_effect(item, "%s.effects[%d]" % (where, index), declared)
                         for index, item in enumerate(d["effects"])]
    if name in ("付费后执行", "随机选择执行", "有状态时"):
        d = dict(d)
        d["effects"] = [validate_effect(item, "%s.effects[%d]" % (where, index), declared)
                         for index, item in enumerate(d["effects"])]
    if name == "复制状态汇总":
        if (not isinstance(d.get("names"), list) or not d["names"]
                or not all(isinstance(item, str) and item for item in d["names"])):
            raise PluginError("%s：复制状态汇总的 names 应为状态名列表" % where)
        if (not isinstance(d.get("caps"), dict)
                or not all(isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
                           and v >= 0 for k, v in d["caps"].items())):
            raise PluginError("%s：复制状态汇总的 caps 应为非负上限映射" % where)
    if name == "付费后执行" and d.get("kind") not in ("强化之力", "抵抗之力"):
        raise PluginError("%s：付费后执行的 kind 无效" % where)
    if name == "随机选择执行":
        if not isinstance(d.get("selector"), str):
            raise PluginError("%s：随机选择执行的 selector 应为字符串" % where)
        # 延迟导入以避开 plugins 对效果校验器的模块级依赖。
        from .plugins import is_registered_selector
        if not is_registered_selector(d["selector"]):
            raise PluginError("%s：随机选择执行的 selector 未知选择器 %r" % (where, d["selector"]))
    if name == "回血" and sum(key in d for key in ("value", "base_hp_rate", "base_hp_rate_by_target_hp")) != 1:
        raise PluginError("%s：回血必须且只能填写 value、base_hp_rate 或 base_hp_rate_by_target_hp" % where)
    if name == "加灵盾" and sum(key in d for key in ("value", "base_hp_rate", "value_from_hit",
                                                     "target_block_power")) != 1:
        raise PluginError("%s：value、base_hp_rate、value_from_hit 与 target_block_power 只能写一个" % where)
    if name == "加灵盾" and "target_block_power" in d and not _is_ref(d["target_block_power"]) \
            and d["target_block_power"] <= 0:
        raise PluginError("%s：target_block_power 应为正数" % where)
    if name == "加状态" and "gain_counter" in d and not (isinstance(d["gain_counter"], str) and d["gain_counter"]):
        raise PluginError("%s：gain_counter 应为非空字符串" % where)
    if name == "有状态时" and not (isinstance(d.get("name"), str) and d["name"]):
        raise PluginError("%s：有状态时的 name 应为状态名" % where)
    if name == "结算欣欣蒸荣" and "name" in d and not (isinstance(d["name"], str) and d["name"]):
        raise PluginError("%s：结算欣欣蒸荣的 name 应为状态名" % where)
    if name == "移除状态" and "prefix" in d and d["prefix"] is not True:
        raise PluginError("%s：移除状态的 prefix 只能写 true（按名称前缀移除整类状态）" % where)
    if name == "按顺序移除状态":
        options = d.get("options")
        if not (isinstance(options, list) and options and all(
                isinstance(item, dict) and set(item) <= {"name", "value"}
                and isinstance(item.get("name"), str) and item["name"]
                and ("value" not in item or (isinstance(item["value"], (int, float))
                                             and not isinstance(item["value"], bool)))
                for item in options)):
            raise PluginError("%s：按顺序移除状态的 options 应为 [{name, value?}, …]" % where)
    if name == "通灵控制状态":
        # 延迟导入以避开 plugins/psychic_runtime 对效果校验器的模块级依赖。
        from .psychic_runtime import CONTROL_STATUSES
        if d["name"] not in CONTROL_STATUSES:
            raise PluginError("%s：通灵控制状态的 name 应为 %s 之一"
                              % (where, "、".join(CONTROL_STATUSES)))
        if d["name"] == "命运渺远" and "turns" not in d:
            raise PluginError("%s：[命运渺远]必须写解除计数的初始回合数 turns" % where)
        if ("turns_step" in d or "turns_min" in d) and "stage" not in d:
            raise PluginError("%s：turns_step/turns_min 只能与 stage（递减用的计数名）一起写" % where)
        if "stage" in d and not (isinstance(d["stage"], str) and d["stage"]):
            raise PluginError("%s：通灵控制状态的 stage 应为计数名" % where)
    if name == "加力量" and d["kind"] not in ("强化之力", "抵抗之力"):
        raise PluginError("%s：加力量的 kind 应为强化之力或抵抗之力" % where)
    if name == "加力量" and not _is_ref(d["value"]) and d["value"] <= 0:
        raise PluginError("%s：加力量的 value 应为正数" % where)
    if name == "强化倍率" and "add_rate" in d and not _is_ref(d["add_rate"]) and d["add_rate"] <= 0:
        raise PluginError("%s：强化倍率的 add_rate 应为正数" % where)
    if name == "加状态" and "shared" in d:
        duration = d.get("duration")
        if duration is not None and (_is_ref(duration) or not isinstance(duration, dict)
                                     or duration.get("unit") not in ("受击", "受到攻击")):
            raise PluginError("%s：全阵共享状态只支持受击、受到攻击或不写持续时间" % where)
    if name in ("加灵盾", "回血") and "base" in d:
        if d["base"] not in ("owner", "actor"):
            raise PluginError("%s：积木 %s 的 base 只支持 owner 或 actor" % (where, name))
        if "base_hp_rate" not in d:
            raise PluginError("%s：积木 %s 的 base 只能与 base_hp_rate 一起使用" % (where, name))
        if "value" in d:
            raise PluginError("%s：积木 %s 的 base 不能与 value 同时出现" % (where, name))
    if name == "吸收" and d.get("what") not in ("暴击率", "格挡之力"):
        raise PluginError("%s：吸收的 what 只支持暴击率或格挡之力" % where)
    if name == "吸收" and not _is_ref(d.get("max")) and d["max"] <= 0:
        raise PluginError("%s：吸收的 max 应为正数" % where)
    if name == "吸收阵营资源" and "value" in d and not _is_ref(d.get("value")) and d["value"] <= 0:
        raise PluginError("%s：吸收阵营资源的 value 应为正数" % where)
    if name == "吸收阵营资源" and sum(key in d for key in ("value", "value_from_team_count")) != 1:
        raise PluginError("%s：吸收阵营资源必须且只能填写 value 或 value_from_team_count" % where)
    if name == "加灵盾" and "split_total" in d and not isinstance(d["split_total"], bool):
        raise PluginError("%s：加灵盾的 split_total 应为布尔值" % where)
    if name == "加状态" and "record_source" in d and not isinstance(d["record_source"], bool):
        raise PluginError("%s：加状态的 record_source 应为布尔值" % where)
    if name == "按克制倍率降魂" and not _is_ref(d.get("per")) and d["per"] <= 0:
        raise PluginError("%s：按克制倍率降魂的 per 应为正数" % where)
    if name == "加状态" and d.get("name") == "疗愈衰减":
        params = d.get("params")
        if not isinstance(params, dict) or "value" not in params:
            raise PluginError("%s：加状态 疗愈衰减 必须提供 params.value" % where)
        if not _is_ref(params["value"]):
            _check_value(params["value"], "number", "%s.params.value" % where)
    if name == "改气势" and "cost" in d and not _is_ref(d["cost"]):
        if d["cost"]["kind"] != "抵抗之力":
            raise PluginError("%s：改气势的 cost 只支持抵抗之力" % where)
    if name == "加状态" and "upgrade" in d and "duration" not in d:
        raise PluginError("%s：加状态带 upgrade 时必须提供 duration" % where)
    if name == "毁灭伤害":
        if sum(key in d for key in ("value", "rate", "rate_of_hit", "value_of_hit", "value_from_hit")) != 1:
            raise PluginError("%s：毁灭伤害的 value、rate、rate_of_hit、value_of_hit、value_from_hit 必须且只能有一个" % where)
        if "rate_of_hit" in d and not _is_ref(d["rate_of_hit"]) and d["rate_of_hit"] <= 0:
            raise PluginError("%s：rate_of_hit 应为正数" % where)
        if "value_of_hit" in d and d["value_of_hit"] is not True:
            raise PluginError("%s：value_of_hit 只能写 true" % where)
        if "split_total" in d and (d["split_total"] is not True or "rate" not in d):
            raise PluginError("%s：split_total 只能与 rate 一起写 true" % where)
    if name == "改气势" and "to_full" in d and (d["to_full"] is not True or d["value"] != 0):
        raise PluginError("%s：to_full 只能写 true，且 value 必须为 0" % where)
    if name == "变为被克制属性":
        if d.get("by", "actor") not in ("actor", "owner"):
            raise PluginError("%s：by 只支持 owner 或 actor" % where)
        if "duration" in d and d["duration"] != {"unit": "大回合", "left": 1}:
            raise PluginError("%s：临时被克制属性只支持持续1个大回合" % where)
    if name == "变为克制属性" and d.get("of", "target") not in ("actor", "target"):
        raise PluginError("%s：变为克制属性的 of 只支持 actor 或 target" % where)
    if name == "随机增伤" and all(not _is_ref(d[k]) for k in ("min", "max")) and d["min"] > d["max"]:
        raise PluginError("%s：随机增伤的 min 不能大于 max" % where)
    if name == "属性加成" and d["stat"] in SPECIAL_STATS and d.get("mode", "flat") != "flat":
        raise PluginError("%s：特殊属性 %s 只支持 mode=flat（定值加到面板）" % (where, d["stat"]))
    if name == "条件修正":
        if d.get("zone") is not None and d["key"] not in ("伤害提升", "受伤减少"):
            raise PluginError("%s：条件修正的 zone 只适用于伤害提升、受伤减少" % where)
        when = d.get("when") or {}
        if not isinstance(when, dict):
            raise PluginError("%s：条件修正的 when 应为对象" % where)
        for key, want in when.items():
            if key not in WHEN_KEYS:
                raise PluginError("%s：条件修正不支持条件 %s（可用：%s）"
                                  % (where, key, "、".join(WHEN_KEYS)))
            if key in WHEN_TRUE_KEYS and want is not True:
                raise PluginError("%s：条件 %s 只能写 true" % (where, key))
            if key == "skill.kind" and want not in ("normal", "ultimate"):
                raise PluginError("%s：条件 skill.kind 应为 normal 或 ultimate" % where)
            if key == "target.base_job" and want not in BASE_JOBS:
                raise PluginError("%s：条件 target.base_job 应为 %s 之一" % (where, "、".join(BASE_JOBS)))
            if key == "restraint.outgoing" and want != "neutral_or_favorable":
                raise PluginError("%s：条件 restraint.outgoing 应为 neutral_or_favorable" % where)
            if key == "restraint.incoming" and want != "neutral_or_unfavorable":
                raise PluginError("%s：条件 restraint.incoming 应为 neutral_or_unfavorable" % where)
    return dict(d)


def _check_value(v, kind, where):
    if kind == "number" and not (isinstance(v, (int, float)) and not isinstance(v, bool)):
        raise PluginError("%s 应为数值" % where)
    if kind == "bool" and not isinstance(v, bool):
        raise PluginError("%s 应为布尔值" % where)
    if kind == "str" and not (isinstance(v, str) and v):
        raise PluginError("%s 应为非空字符串" % where)
    if kind == "stat" and not (isinstance(v, str) and v in STAT_GROUPS):
        raise PluginError("%s：属性应为 %s 之一" % (where, "、".join(STAT_GROUPS)))
    if kind == "mod_key" and v not in MOD_KEYS:
        raise PluginError("%s：修正项应为 %s 之一" % (where, "、".join(MOD_KEYS)))
    if kind == "multiplier_rate" and not (
            isinstance(v, dict) and set(v) == {"multiplier"}
            and isinstance(v["multiplier"], (int, float)) and not isinstance(v["multiplier"], bool)
            and v["multiplier"] > 0):
        raise PluginError("%s 应为 {multiplier: 正数}（原技能倍率）" % where)
    if kind == "mode" and v not in ("flat", "rate"):
        raise PluginError("%s 应为 flat 或 rate" % where)
    if kind == "side" and v not in ("己阵", "敌阵"):
        raise PluginError("%s 应为己阵或敌阵" % where)
    if kind == "count" and not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
        raise PluginError("%s 应为正整数" % where)
    if kind == "hit_value" and v != "multiplier_pct":
        raise PluginError("%s 应为 multiplier_pct" % where)
    if kind == "damage_note" and v != "含灵盾":
        raise PluginError("%s 应为「含灵盾」（累计本次受击的伤害 + 被灵盾吸收值）" % where)
    if kind == "reward_target" and v not in ("owner", "caster"):
        raise PluginError("%s 应为 owner 或 caster" % where)
    if kind == "hit_multiplier_pct" and not (
            isinstance(v, dict) and set(v) == {"multiplier_pct"}
            and isinstance(v["multiplier_pct"], (int, float)) and not isinstance(v["multiplier_pct"], bool)
            and v["multiplier_pct"] > 0):
        raise PluginError("%s 应为 {multiplier_pct: 正数}" % where)
    if kind == "dict" and not isinstance(v, dict):
        raise PluginError("%s 应为对象" % where)
    if kind == "effects" and not (isinstance(v, list) and v and all(isinstance(item, dict) for item in v)):
        raise PluginError("%s 应为非空积木列表" % where)
    if kind == "string_list" and not (isinstance(v, list) and v
                                       and all(isinstance(item, str) and item for item in v)):
        raise PluginError("%s 应为非空字符串列表" % where)
    if kind == "number_map" and not (isinstance(v, dict) and all(
            isinstance(k, str) and isinstance(value, (int, float)) and not isinstance(value, bool)
            and value >= 0 for k, value in v.items())):
        raise PluginError("%s 应为非负数值映射" % where)
    if kind == "team_count" and not (
            isinstance(v, dict) and set(v) == {"tag", "max", "alive"}
            and isinstance(v.get("tag"), str) and v["tag"]
            and isinstance(v.get("max"), int) and not isinstance(v["max"], bool) and v["max"] >= 1
            and isinstance(v.get("alive"), bool)):
        raise PluginError("%s 应为 {tag: 标签名, max: 正整数, alive: true/false}" % where)
    if kind == "hp_rate_map" and not (
            isinstance(v, dict) and set(v) == {"threshold", "at_or_below", "above"}
            and all(isinstance(v[key], (int, float)) and not isinstance(v[key], bool)
                    and 0 <= v[key] <= 1 for key in v)):
        raise PluginError("%s 应为 {threshold: 0到1, at_or_below: 0到1, above: 0到1}" % where)
    if kind == "panel_param" and not (
            isinstance(v, dict) and set(v) == {"stat", "factor"}
            and v["stat"] in ("暴击率", "格挡率")
            and isinstance(v["factor"], (int, float)) and not isinstance(v["factor"], bool)
            and v["factor"] >= 0):
        raise PluginError("%s 应为 {stat: 暴击率/格挡率, factor: 非负数值}" % where)
    if kind == "tags" and not (isinstance(v, list) and all(t in TAGS for t in v)):
        raise PluginError("%s：标签应取自 %s" % (where, "、".join(TAGS)))
    if kind == "slot_boost" and not (
            isinstance(v, dict) and set(v) == {"params", "owner.slot_in"}
            and isinstance(v["params"], dict)
            and isinstance(v["owner.slot_in"], list) and len(v["owner.slot_in"]) == 3
            and all(isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot <= 8
                    for slot in v["owner.slot_in"])):
        raise PluginError("%s 应为 {params: 对象, owner.slot_in: 3 个格子编号}" % where)
    if kind == "extra_kind" and v not in EXTRA_KINDS:
        raise PluginError("%s 应为 %s 之一" % (where, "、".join(EXTRA_KINDS)))
    if kind == "turn_when" and v not in TURN_WHEN:
        raise PluginError("%s 应为 %s 之一" % (where, "、".join(TURN_WHEN)))
    if kind == "psychic_control" and not (isinstance(v, str) and v):
        raise PluginError("%s 应为通灵控制状态名" % where)
    if kind == "status_options" and not (isinstance(v, list) and v):
        raise PluginError("%s 应为状态选项列表" % where)
    if kind == "cost" and not (isinstance(v, dict) and set(v) == {"kind", "value"}
                               and v["kind"] in ("强化之力", "抵抗之力")
                               and isinstance(v["value"], (int, float)) and not isinstance(v["value"], bool)
                               and v["value"] >= 0):
        raise PluginError("%s 应为 {kind: 强化之力/抵抗之力, value: 非负数值}" % where)
    if kind == "upgrade" and not (isinstance(v, dict) and set(v) == {"kind", "value"}
                                   and v["kind"] == "强化之力"
                                   and isinstance(v["value"], int) and not isinstance(v["value"], bool)
                                   and v["value"] >= 1):
        raise PluginError("%s 应为 {kind: 强化之力, value: 正整数}" % where)
    if kind == "duration":
        left = v.get("left") if isinstance(v, dict) else None
        ok = (isinstance(v, dict) and set(v) == {"unit", "left"} and v["unit"] in DURATION_UNITS
              and (_is_ref(left) or (isinstance(left, int) and not isinstance(left, bool) and left >= 1)))
        if not ok:
            raise PluginError("%s 应为 {unit: %s, left: 正整数}" % (where, "/".join(DURATION_UNITS)))


def _resolve(v, params):
    """把积木中的「$参数名」替换为绑定时的参数值。"""
    if _is_ref(v):
        return params[v[1:]]
    if isinstance(v, dict):
        return {k: _resolve(x, params) for k, x in v.items()}
    if isinstance(v, list):
        return [_resolve(x, params) for x in v]
    return v


def apply_effect(engine, effect, targets, ctx, source):
    effect = _resolve(effect, ctx.get("params") or {})
    name = effect["effect"]
    if name in PLANNED:
        engine.unsupported("积木 %s 尚未实现" % name, source)
        return
    if name == "条件修正":
        owner = ctx.get("owner")
        for uid in targets:
            engine.add_conditional(uid, effect["key"], effect["value"], effect.get("when"),
                                   effect.get("unique"), source, by=owner.uid if owner else None,
                                   zone=effect.get("zone"))
    elif name == "无操作":
        return
    elif name == "分配状态":
        ordered = sorted((engine.units[uid] for uid in targets if uid in engine.units and engine.units[uid].alive),
                         key=lambda unit: (unit.slot, unit.uid))
        if not ordered:
            return
        for index in range(effect["count"]):
            unit = ordered[index % len(ordered)]
            engine.add_status(unit.uid, Status(effect["name"], source, charges=effect.get("charges", 1),
                                               duration=effect.get("duration"), tags=effect.get("tags") or (),
                                               params=effect.get("params") or {}), source)
    elif name == "复制状态汇总":
        owner = ctx.get("owner")
        if owner is None:
            return
        from .mods import status_mods
        statuses = engine.statuses.all(owner.uid)
        totals = status_mods(statuses)
        values = {"伤害提升": totals.get("伤害提升", 0), "受伤降低": totals.get("受伤减少", 0)}
        for uid in targets:
            for status_name in effect["names"]:
                value = min(effect["caps"].get(status_name, float("inf")), max(0, values.get(status_name, 0)))
                if value:
                    tags = ("灵初", "正面")
                    engine.add_status(uid, Status(status_name, source, tags=tags,
                                                  params={"value": value, "source_uid": owner.uid}), source)
    elif name == "借出暴击率":
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is None or actor is None or owner.uid == actor.uid or not engine.statuses.has(owner.uid, "金玉团子"):
            return
        value = max(0, (owner.panel.get("暴击率") or 0) + owner.mod("暴击率"))
        amount = min(effect["max"], value)
        if amount > 0:
            engine.add_bonus(owner.uid, "暴击率", -amount, "flat", source)
            engine.add_bonus(actor.uid, "暴击率", amount, "flat", source)
            engine.add_counter(actor.uid, "金玉借出暴击率", amount, source)
        engine.consume_status(owner.uid, "金玉团子", source)
    elif name == "献祭生命":
        owner = ctx.get("owner")
        if owner is None or not owner.alive or owner.hp <= 1:
            return
        before = owner.hp
        owner.hp = max(1, owner.hp - int(effect["value"]))
        engine._emit({"type": "效果", "effect": "献祭生命", "unit": owner.uid,
                      "before": before, "after": owner.hp, "source": source})
    elif name == "创建回合资源":
        engine.team_round_effects.append({"team": ctx["team"], "resource": effect["resource"],
                                          "value": effect["value"], "turns": effect["turns"],
                                          "source": source})
    elif name == "付费后执行":
        for uid in targets:
            if engine.pay_power(uid, effect["kind"], effect["value"], source):
                for nested in effect["effects"]:
                    apply_effect(engine, nested, [uid], ctx, source)
    elif name == "随机选择执行":
        from .plugins import select
        picked = select(effect["selector"], {}, ctx, engine.units)
        if picked:
            for nested in effect["effects"]:
                apply_effect(engine, nested, picked[:1], ctx, source)
    elif name == "转移同横排灵盾":
        hit = ctx.get("event_hit") or {}
        damage = max(0, ctx.get("event_damage") or 0)
        if damage <= 0 or hit.get("dodged"):
            return
        for uid in targets:
            target = engine.units[uid]
            marker = next((s for s in engine.statuses.get_all(uid, "擎天庇佑")
                           if s.params.get("source_uid") in engine.units), None)
            source_uid = marker.params.get("source_uid") if marker is not None else None
            owner = engine.units.get(source_uid)
            if (owner is None or not owner.alive or target.slot % 3 != owner.slot % 3):
                continue
            amount = min(damage, max(0, owner.shield))
            if amount:
                owner.shield -= amount
                engine._emit({"type": "灵盾", "unit": owner.uid, "delta": -amount, "value": owner.shield,
                              "source": source})
            engine.add_shield(uid, amount, source)
    elif name == "结算气势之种":
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is not None and actor is not None and engine.statuses.has(owner.uid, "气势之种"):
            engine.add_status(actor.uid, Status("气势补给", source, tags=("灵初", "正面"),
                                                params={"value": 50}), source)
            engine.consume_status(owner.uid, "气势之种", source)
    elif name == "结算灵盾之种":
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is not None and actor is not None and engine.statuses.has(owner.uid, "灵盾之种"):
            engine.add_shield(actor.uid, 500000, source)
            engine.consume_status(owner.uid, "灵盾之种", source)
    elif name == "触发天权圣令":
        owner = ctx.get("owner")
        if owner is None:
            return
        for status in list(engine.statuses.get_all(owner.uid, "天权圣令")):
            if status.duration != {"unit": "对方完整回合", "left": 1}:
                continue
            contracts = [unit for unit in engine.units.values()
                         if unit.alive and (unit.spec.get("relation") or {}).get("kind") in ("契约", "召唤")
                         and (unit.spec.get("relation") or {}).get("owner") == owner.uid]
            if owner.shield > 0:
                for contract in contracts:
                    job = base_job(contract.spec.get("job"))
                    if job in ("神平衡", "神盾"):
                        base = engine.known_base_hp(owner.uid)
                        if base is not None:
                            engine.add_shield(contract.uid, math.floor(base * 0.5), source)
                    elif job in ("神速", "神攻"):
                        engine.grant_extra_action(contract.uid, "连携", source)
            engine.remove_status_instance(owner.uid, status, source)
    elif name == "强化倍率":
        # 「若自身有[免疫]，则强化至造成600%攻击伤害」：按原倍率与新倍率的差值加强本次出手（出手前钩子）
        owner = ctx.get("owner")
        rate = effect["add_rate"] if "add_rate" in effect else (
            effect["from"]["multiplier"] - (ctx.get("skill") or {}).get("multiplier", 0))
        if owner is None or rate <= 0:
            return
        owner.active_multiplier += rate
        engine._emit({"type": "效果", "effect": "强化倍率", "unit": owner.uid, "value": rate,
                      "source": source})
    elif name == "改灵盾":
        # 「令自身拥有的灵盾值提升至200万点」：低于目标值才补到目标值，不降盾
        for uid in targets:
            unit = engine.units[uid]
            if unit.shield < effect["to"]:
                engine.add_shield(uid, effect["to"] - unit.shield, source)
    elif name == "移除格挡之力":
        for uid in targets:
            value = effect["value"]
            cap_name = effect.get("cap_name")
            if cap_name is not None:
                # 每大回合最多移除 N 点：用副本计数器记录本回合已移除额度
                remaining = value - engine.counter(uid, cap_name)
                if remaining <= 0:
                    engine.unsupported("本大回合的移除额度已用完", source)
                    continue
                value = min(value, remaining)
            removed = min(engine.counter(uid, "格挡之力"), value)
            engine.add_counter(uid, "格挡之力", -value, source)
            if cap_name is not None:
                engine.add_counter(uid, cap_name, removed, source)
    elif name == "移除阵营资源":
        # 「令敌阵移除[闪避灵力]（每个大回合最多移除N点）」：按敌阵当前值与本回合剩余额度取小
        for uid in targets:
            team = 1 - ctx["team"]
            current = engine.resources.get(team, {}).get(effect["resource"], {}).get("value", 0)
            if current <= 0:
                engine.unsupported("敌阵没有可移除的%s" % effect["resource"], source)
                continue
            value = effect["value"]
            cap_name = effect.get("cap_name")
            if cap_name is not None:
                key = "阵营·" + cap_name
                remaining = value - engine.counter(key, cap_name)
                if remaining <= 0:
                    engine.unsupported("本大回合的移除额度已用完", source)
                    continue
                value = min(value, remaining)
            removed = min(current, value)
            engine.change_resource(team, effect["resource"], -removed, source)
            if cap_name is not None:
                engine.add_counter(key, cap_name, removed, source)
    elif name == "结算危机信号":
        # [危机信号]：对敌阵与持有者同格子编号的存活精灵，按顺序做第一项能做的
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("危机信号没有持有者", source)
            return
        found = None
        for uid in targets:
            unit = engine.units[uid]
            if unit.team != owner.team and unit.slot == owner.slot:
                found = unit
                break
        if found is None:
            return
        for stat in list(engine.statuses.get_all(found.uid, "免疫")):
            if stat.shared_key is None and stat.duration is not None \
                    and stat.duration["unit"] == "受击" and stat.duration["left"] == 1:
                engine.remove_status_instance(found.uid, stat, source)
                engine.consume_status(owner.uid, "危机信号", source)
                return
        for stat in list(engine.statuses.get_all(found.uid, "免伤")):
            if stat.shared_key is None and stat.duration is not None \
                    and stat.duration["unit"] == "受击" and stat.duration["left"] == 1:
                engine.remove_status_instance(found.uid, stat, source)
                engine.consume_status(owner.uid, "危机信号", source)
                return
        points = engine.counter(found.uid, "格挡之力")
        if points > 0:
            engine.add_counter(found.uid, "格挡之力", -min(points, 400), source)
            engine.consume_status(owner.uid, "危机信号", source)
    elif name == "独立计时触发":
        # 「前N个大回合开始时各挂一份、每份持续M个完整回合」：逐份结算持有者身上的每个计时实例，
        # 每份各把 effects 应用一次，然后把该份的剩余份数减 1（用完移除）。
        # 计时实例不带 duration，由这里唯一负责倒计时，避免与状态的按回合计时重复递减。
        for uid in targets:
            for timer in list(engine.statuses.get_all(uid, effect["name"])):
                if effect.get("selector") is None:
                    picked = [uid]
                else:
                    from .plugins import select
                    picked = select(effect["selector"], {}, ctx, engine.units)
                for sub in effect["effects"]:
                    if picked:
                        apply_effect(engine, sub, picked, ctx, source)
                turns = timer.params.get("独立计时的完整回合数", effect["turns"]) - 1
                timer.params["独立计时的完整回合数"] = turns
                if turns <= 0:
                    engine.remove_status_instance(uid, timer, source)
                else:
                    engine._emit({"type": "状态", "unit": uid, "name": timer.name,
                                  "outcome": "独立计时", "left": turns, "source": source})
    elif name == "属性加成":
        for uid in targets:
            for stat in STAT_GROUPS[effect["stat"]]:
                engine.add_bonus(uid, stat, effect["value"], effect.get("mode", "flat"), source,
                                 unique=effect.get("unique"))
    elif name in ("伤害提升", "受伤减少"):
        for uid in targets:
            engine.add_bonus(uid, name, effect["value"], "flat", source, zone=effect.get("zone"))
    elif name == "最终减伤":
        for uid in targets:
            engine.add_final_down(uid, effect["value"], source)
    elif name == "暴伤提升":
        for uid in targets:
            engine.add_bonus(uid, name, effect["value"], "flat", source)
    elif name == "随机增伤":
        for uid in targets:
            engine.add_random_up(uid, effect["min"], effect["max"], source)
    elif name == "改气势":
        for uid in targets:
            cost = effect.get("cost")
            if cost is not None:
                if cost["kind"] != "抵抗之力":
                    raise PluginError("改气势的 cost 只支持抵抗之力")
                if engine.pay_power(uid, "抵抗之力", cost["value"], source):
                    continue
            delta = max(0, engine.rules["ult_threshold"] - engine.units[uid].vigour) if effect.get("to_full") else effect["value"]
            engine.change_vigour(uid, delta, source)
    elif name == "改阵营资源":
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        delta = effect["value"]
        if effect.get("set"):
            before = engine.resources.get(team, {}).get(effect["resource"], {}).get("value", 0)
            delta -= before
        engine.change_resource(team, effect["resource"], delta, source)
    elif name == "吸收阵营资源":
        enemy_team = 1 - ctx["team"]
        current = engine.resources.get(enemy_team, {}).get(effect["resource"], {}).get("value", 0)
        if "value_from_team_count" in effect:
            count_spec = effect["value_from_team_count"]
            count = sum(1 for unit in engine.units.values()
                        if unit.team == ctx["team"] and count_spec["tag"] in unit.tags
                        and (unit.alive or not count_spec["alive"]))
            value = min(count, count_spec["max"])
        else:
            value = effect["value"]
        amount = min(value, max(0, current))
        if amount:
            engine.change_resource(enemy_team, effect["resource"], -amount, source)
            engine.change_resource(ctx["team"], effect["resource"], amount, source)
    elif name == "按状态种类加阵营资源":
        owner, statuses = ctx.get("owner"), ctx.get("statuses")
        names = set()
        if owner is not None and statuses is not None:
            names = {status.name for status in statuses.all(owner.uid)
                     if set(effect["tags_all"]) <= status.tags
                     and (not effect["tags_any"] or set(effect["tags_any"]) & status.tags)}
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        if names:
            engine.change_resource(team, effect["resource"], len(names), source)
    elif name == "吸收":
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("场景插件的吸收效果没有持有者", source)
            return
        for uid in targets:
            target = engine.units[uid]
            if effect["what"] == "暴击率":
                current = (target.panel.get("暴击率") or 0) + target.mod("暴击率")
                amount = min(effect["max"], max(0, current))
                if amount:
                    engine.add_bonus(uid, "暴击率", -amount, "flat", source)
                    engine.add_bonus(owner.uid, "暴击率", amount, "flat", source)
            else:
                amount = min(effect["max"], engine.counter(uid, "格挡之力"))
                if amount:
                    engine.add_counter(uid, "格挡之力", -amount, source)
                    engine.add_counter(owner.uid, "格挡之力", amount, source)
    elif name == "按克制倍率降魂":
        value = math.floor(engine.current_restrained_multiplier / effect["per"])
        if value > 0:
            engine.change_resource(1 - ctx["team"], "通灵之魂", -value, source)
    elif name in ("百分比伤害", "毁灭伤害"):
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("场景插件的%s没有攻击者" % name, source)
            return
        for uid in targets:
            if name == "毁灭伤害":
                if "value_from_hit" in effect:
                    multiplier = (ctx.get("event_hit") or {}).get("multiplier")
                    if multiplier is None:
                        engine.unsupported("本次受击事件没有攻击倍率，无法计算毁灭伤害", source)
                        continue
                    amount = math.floor(multiplier * 100 * effect["value_from_hit"]["multiplier_pct"])
                    engine.destroy(owner.uid, uid, amount, source)
                elif "rate_of_hit" in effect or effect.get("value_of_hit"):
                    multiplier = (ctx.get("event_hit") or {}).get("multiplier")
                    if multiplier is None:
                        engine.unsupported("本次受击事件没有攻击倍率，无法计算毁灭伤害", source)
                        continue
                    if effect.get("value_of_hit"):
                        if ctx.get("event_damage") is None:
                            engine.unsupported("本次受击事件没有伤害值，无法计算元素环链", source)
                            continue
                        engine.destroy(owner.uid, uid, max(ctx["event_damage"], multiplier * 100 * 10000), source)
                    else:
                        # 区分同插件里的固定倍率效果与受击倍率效果，来源仍保留完整插件ID。
                        hit_source = "受击倍率毁灭伤害·" + (source[3:] if source.startswith("插件 ") else source)
                        engine.destroy_rate(owner.uid, uid, multiplier * effect["rate_of_hit"], hit_source)
                elif "rate" in effect:
                    rate = effect["rate"]
                    if effect.get("split_total") and targets:
                        rate /= len(targets)
                    engine.destroy_rate(owner.uid, uid, rate, source)
                else:
                    engine.destroy(owner.uid, uid, effect["value"], source)
            else:
                engine.strike(owner.uid, uid, effect["multiplier"], source)
    elif name == "加状态":
        shared_key = (engine.new_shared_status_pool(source, effect["name"], effect["shared"])
                      if "shared" in effect else None)
        for uid in targets:
            params = dict(effect.get("params") or {})
            boost = effect.get("slot_boost")
            if boost is not None and engine.units[uid].slot in boost["owner.slot_in"]:
                # 「若位于第N纵列，则强化至…」：持有者在该纵列的格子编号里就换成强化后的参数
                params.update(boost["params"])
            if effect["name"] == "疗愈衰减":
                owner = ctx.get("owner")
                base = engine.known_base_hp(owner.uid) if owner is not None else None
                if base is None:
                    engine.unsupported("效果来源没有基础生命值上限，无法计算疗愈衰减", source)
                    continue
                params["amount"] = math.floor(base * params["value"])
            elif effect["name"] == "死亡复生" and "base_hp" not in params:
                # 词条说明：恢复值 = 效果来源精灵基础生命值上限 × 比例；来源没有面板时沿用持有者自身（旧行为）
                owner = ctx.get("owner")
                base = engine.known_base_hp(owner.uid) if owner is not None else None
                if base is not None:
                    params["base_hp"] = base
            cost = effect.get("cost")
            if cost is not None:             # 强化之力：够才生效；抵抗之力：够则令效果无效
                paid = engine.pay_power(uid, cost["kind"], cost["value"], source)
                if paid != (cost["kind"] == "强化之力"):
                    continue
            duration = effect.get("duration")
            upgrade = effect.get("upgrade")
            if upgrade is not None and engine.pay_power(uid, upgrade["kind"], upgrade["value"], source):
                duration = None
            panel_param = effect.get("panel_param")
            if panel_param is not None:
                owner = ctx.get("owner")
                value = owner.panel.get(panel_param["stat"]) if owner is not None else None
                if value is None:
                    engine.unsupported("效果来源没有%s面板，无法计算状态参数" % panel_param["stat"], source)
                    continue
                params["value"] = math.floor(value * panel_param["factor"])
            status = Status(effect["name"], source, stacks=effect.get("stacks", 1),
                            max_stacks=effect.get("max_stacks"), charges=effect.get("charges"),
                            duration=duration, tags=effect.get("tags") or (), params=params,
                            shared_key=shared_key)
            if effect.get("record_source") and ctx.get("owner") is not None:
                status.params["source_uid"] = ctx["owner"].uid
            if effect.get("gain_counter"):
                params["gain_counter"] = effect["gain_counter"]
            outcome = engine.add_status(uid, status, source)
            if effect.get("gain_counter") and outcome != "immune":
                engine.add_counter(uid, effect["gain_counter"], 1, source)
        if shared_key is not None:
            engine.discard_empty_shared_status_pool(shared_key)
    elif name == "移除状态":
        for uid in targets:
            if effect.get("prefix"):
                for status_name in [s.name for s in engine.statuses.all(uid)
                                    if s.name.startswith(effect["name"])]:
                    engine.remove_status(uid, status_name, source)
                continue
            if "charges" in effect:
                # 只递减一份的次数（「经过N个敌阵完整回合后移除」）；次数用完时整份移除
                if not engine.statuses.consume(uid, effect["name"], effect["charges"]):
                    continue
            if "value" in effect:
                # 只移除参数值相同的状态实例（[强化消除]只认[受伤降低·10%]与[伤害提升·25%]），
                # 不同来源同值时取最早获得的那份
                target = next((s for s in engine.statuses.get_all(uid, effect["name"])
                               if s.params.get("value") == effect["value"]), None)
                if target is None:
                    continue
                engine.remove_status_instance(uid, target, source)
                continue
            engine.remove_status(uid, effect["name"], source)
    elif name == "按顺序移除状态":
        # 「移除[A]或[B]」：按顺序做第一项能做的，只移除一份
        for uid in targets:
            for option in effect["options"]:
                match = next((s for s in engine.statuses.get_all(uid, option["name"])
                              if "value" not in option or s.params.get("value") == option["value"]), None)
                if match is None:
                    continue
                engine.remove_status_instance(uid, match, source)
                break
    elif name == "有状态时":
        # 「…则移除…」：只有在目标单位仍持有该状态时才执行后续积木
        for uid in targets:
            if engine.statuses.has(uid, effect["name"]):
                for nested in effect["effects"]:
                    apply_effect(engine, nested, [uid], ctx, source)
    elif name == "清空灵盾":
        for uid in targets:
            unit = engine.units[uid]
            if unit.shield > 0:
                amount = unit.shield
                unit.shield = 0
                engine._emit({"type": "灵盾", "unit": uid, "delta": -amount, "value": 0, "source": source})
    elif name in ("加灵盾", "回血"):
        for uid in targets:
            if "value" in effect:
                amount = effect["value"]
            elif name == "回血" and "base_hp_rate_by_target_hp" in effect:
                unit = engine.units[uid]
                rates = effect["base_hp_rate_by_target_hp"]
                ratio = unit.hp / float(unit.max_hp) if unit.max_hp > 0 else 0
                rate = rates["at_or_below"] if ratio <= rates["threshold"] else rates["above"]
                base = engine.known_base_hp(uid)
                if base is None:
                    engine.unsupported("%s 没有基础生命值上限，无法计算回血" % uid, source)
                    continue
                amount = math.floor(base * rate)
            elif name == "加灵盾" and "value_from_hit" in effect:
                multiplier = (ctx.get("event_hit") or {}).get("multiplier")
                if multiplier is None:
                    engine.unsupported("本次受击事件没有攻击倍率，无法计算灵盾值", source)
                    continue
                amount = math.floor(multiplier * 100 * effect["value_from_hit"]["multiplier_pct"])
            elif name == "加灵盾" and "target_block_power" in effect:
                # 「x点灵盾值（x等于目标持有的[格挡之力]乘以5000）」：按每个目标当前的格挡之力计算
                amount = engine.counter(uid, "格挡之力") * effect["target_block_power"]
            else:
                base_uid = uid
                based_on = effect.get("base")
                if based_on is not None:
                    base_unit = ctx.get(based_on)
                    if base_unit is None:
                        if based_on == "owner":
                            message = "插件效果来源缺少单位（owner），无法计算%s" % name
                        else:
                            message = "插件效果缺少单位（%s），无法计算%s" % (based_on, name)
                        engine.unsupported(message, source)
                        continue
                    base_uid = base_unit.uid
                base = engine.known_base_hp(base_uid)
                if base is None:
                    if based_on is not None:
                        engine.unsupported("效果来源 %s 没有基础生命值上限，无法计算%s" % (base_uid, name), source)
                    else:                    # 没有面板：开战生命上限含关卡加成，不能当基础生命
                        engine.unsupported("%s 没有基础生命值上限（无面板），无法计算%s" % (uid, name), source)
                    continue
                amount = math.floor(base * effect["base_hp_rate"]
                                    / (len(targets) if name == "加灵盾" and effect.get("split_total")
                                       and targets else 1))
            if name == "加灵盾":
                engine.add_shield(uid, amount, source)
            else:
                engine.heal(uid, amount, source, revive=effect.get("revive", False))
    elif name == "重新触发状态获得":
        for uid in targets:
            engine.refire_status_gain(uid, effect["name"])
    elif name == "加单位标签":
        for uid in targets:
            unit = engine.units[uid]
            unit.tags.add(effect["tag"])
            if effect["tag"] not in unit.spec["tags"]:
                unit.spec["tags"].append(effect["tag"])
            engine._emit({"type": "单位标签", "unit": uid, "tag": effect["tag"], "source": source})
    elif name == "增加强化之力上限":
        for uid in targets:
            unit = engine.units[uid]
            old_cap = unit.panel.get("强化之力") or 0
            new_cap = old_cap + effect["value"]
            unit.panel["强化之力"] = new_cap
            before = engine.powers.get((uid, "强化之力"), 0)
            after = min(new_cap, before + effect["value"])
            engine.powers[(uid, "强化之力")] = after
            engine._emit({"type": "力量上限", "unit": uid, "name": "强化之力", "before": before,
                          "after": after, "cap": new_cap, "source": source})
    elif name == "额外出手":
        times = effect.get("times", 1)
        for uid in targets:
            if effect["kind"] == "连携":
                # 连携按份数发放：状态上的「可触发次数」是获得量，按实际份数发放
                status = engine.statuses.get(uid, "连携")
                given = min(times, status.charges) if (
                    status is not None and status.charges is not None) else times
                engine.grant_extra_action(uid, "连携", source, times=max(1, int(given)))
                continue
            engine.grant_extra_action(uid, effect["kind"], source, times=times)
    elif name == "额外回合":
        for uid in targets:
            engine.grant_extra_turn(engine.units[uid].team, uid, effect["when"], source)
    elif name == "改计数":
        for uid in targets:
            delta = effect["value"]
            panel_value = effect.get("panel_value")
            if panel_value is not None:
                owner = ctx.get("owner")
                value = owner.panel.get(panel_value["stat"]) if owner is not None else None
                if value is None:
                    engine.unsupported("效果来源没有%s面板，无法计算计数" % panel_value["stat"], source)
                    continue
                delta += math.floor(value * panel_value["factor"])
            if "value_from_hit" in effect:
                hit = ctx.get("event_hit") or {}
                multiplier = hit.get("multiplier")
                if effect["value_from_hit"] != "multiplier_pct" or multiplier is None:
                    engine.unsupported("本次受击事件没有攻击倍率，无法增加计数", source)
                    continue
                delta += multiplier * 100
            if effect.get("set"):                # 设为指定值（例如大回合开始清空点数）
                delta = effect["value"] - engine.counter(uid, effect["name"])
            engine.add_counter(uid, effect["name"], delta, source, cap=effect.get("cap"))
    elif name == "累计伤害触发":
        if effect.get("damage") == "含灵盾":
            # 「单次 = 一段受击的伤害，含被灵盾吸收的部分」（盖西瑞[沉梦初醒]）
            points = int(round(max(0, ctx.get("event_damage") or 0)
                               + max(0, ctx.get("event_shield_loss") or 0)))
        else:
            multiplier = (ctx.get("event_hit") or {}).get("multiplier")
            if multiplier is None:
                engine.unsupported("本次受击事件没有攻击倍率，无法累计伤害", source)
                return
            points = int(round(multiplier * 100))
        for uid in targets:
            before = engine.counter(uid, effect["counter"])
            total = before + points
            if effect.get("reset_excess"):
                # 这类词条每次跨过阈值只结算一次，并清空累计值，不保留本段溢出。
                times = 1 if total >= effect["threshold"] else 0
                remainder = 0 if times else total
            else:
                times, remainder = divmod(total, effect["threshold"])
            if remainder != before:
                engine.add_counter(uid, effect["counter"], remainder - before, source)
            used_key = effect["counter"] + "·已触发"
            used = engine.counter(uid, used_key)
            times = min(times, max(0, effect["max_triggers"] - used))
            if times:
                engine.add_counter(uid, used_key, times, source, cap=effect["max_triggers"])
                for _ in range(times):
                    for nested in effect["effects"]:
                        apply_effect(engine, nested, [uid], ctx, source)
    elif name == "生命上限提升":
        for uid in targets:
            engine.raise_max_hp(uid, effect["rate"], source)
    elif name == "消耗状态":                    # 用掉 n 次（次数用完或没有次数的状态整份移除）
        for uid in targets:
            status = engine.statuses.get(uid, effect["name"])
            if status is None:
                continue
            n = effect.get("n", 1)
            if status.charges is None:
                # 没有「可触发次数」的状态按层数消耗（[同调灵力]这类点数状态）
                status.stacks -= n
                if status.stacks <= 0:
                    engine.remove_status_source(uid, effect["name"], status.source, source)
                else:
                    engine._emit({"type": "效果", "effect": "消耗状态", "unit": uid,
                                  "name": effect["name"], "stacks": status.stacks, "source": source})
                continue
            engine.consume_status(uid, effect["name"], source, n)
    elif name == "结算欣欣蒸荣":
        # 行动者身上的词条（欣欣蒸荣 / 圣庭之种）结算：效果来源存活则给 1 次连携，否则改为回 100 万生命（可复活）
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is None or actor is None:
            engine.unsupported("词条结算缺少持有者或行动者", source)
            return
        reward = owner
        if effect.get("target") == "caster":
            reward = engine.units.get((ctx.get("params") or {}).get("caster"))
            if reward is None:
                engine.unsupported("词条结算找不到效果来源（施放者）", source)
                return
        if reward.alive:
            engine.grant_extra_action(reward.uid, "连携", source)
        else:
            engine.heal(reward.uid, 1000000, source, revive=True)
        engine.consume_status(actor.uid, effect.get("name") or "欣欣蒸荣", source)
    elif name == "变为克制属性":                # 选中的单位变为克制事件目标（ctx target，默认）的属性
        other = ctx.get(effect.get("of", "target"))
        if other is None:
            engine.unsupported("变为克制属性没有事件目标", source)
            return
        for uid in targets:
            engine.switch_to_restrain(uid, other.uid, source)
    elif name == "变为被克制属性":
        by = ctx.get(effect.get("by", "actor"))
        if by is None:
            engine.unsupported("变为被克制属性缺少克制方", source)
            return
        for uid in targets:
            engine.switch_to_restrained(uid, by.uid, source, temporary=bool(effect.get("duration")))
    elif name == "变为己阵最高战力神攻属性":
        for uid in targets:
            unit = engine.units[uid]
            candidates = [u for u in engine.units.values() if u.team == unit.team and base_job(u.spec.get("job")) == "神攻"]
            candidates.sort(key=lambda u: (-(u.spec.get("power_max") or 0), u.slot, u.uid))
            if candidates and candidates[0].element is not None:
                engine.change_element(uid, candidates[0].element, source)
    elif name == "减层":
        for uid in targets:
            engine.reduce_status_stacks(uid, effect["name"], 1, source)
    elif name == "通灵控制状态":
        # [命运渺远]/[命运骤临]：由 psychic_runtime 负责相抵、叠加与「立刻通灵」；
        # turns_step/turns_min 按 stage 计数逐次递减（「首次3个完整回合，之后每次减1」）
        from . import psychic_runtime
        owner = ctx.get("owner")
        turns = None
        if "turns" in effect:
            stage = effect.get("stage")
            count = engine.counter(owner.uid, stage) if stage is not None and owner is not None else 0
            turns = effect["turns"] + effect.get("turns_step", 0) * count
            turns = max(effect.get("turns_min", 0), turns)
            if stage is not None and owner is not None:
                engine.add_counter(owner.uid, stage, 1, source)
        for uid in targets:
            psychic_runtime.install_control(engine, uid, effect["name"], source, turns=turns)
    elif name == "加力量":
        # 「获得N点[抵抗之力]」：加到本大回合的力量池（引擎每个大回合开始按面板重设）
        for uid in targets:
            before = engine.powers.get((uid, effect["kind"]), 0)
            engine.powers[(uid, effect["kind"])] = before + effect["value"]
            engine._emit({"type": "力量", "unit": uid, "name": effect["kind"], "before": before,
                          "after": engine.powers[(uid, effect["kind"])], "source": source})
    elif name == "按阵营资源减少":
        # 「根据己阵当前通灵之魂数量，降低敌阵等量通灵之魂」：按 from 阵营的当前值扣 side 阵营
        from_team = ctx["team"] if effect.get("from", "己阵") == "己阵" else 1 - ctx["team"]
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        amount = engine.resources.get(from_team, {}).get(effect["resource"], {}).get("value", 0)
        if amount > 0:
            engine.change_resource(team, effect["resource"], -amount, source)
