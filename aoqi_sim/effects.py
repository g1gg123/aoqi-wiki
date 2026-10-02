"""积木：插件可用的最小效果单元。

首版只实现骨架用得到的积木；PLANNED 中的积木可以写进配置并通过加载校验，
运行到时记录「不支持」。「击杀后加属性」= 时机「击杀」+ 积木「属性加成」，不是单独积木。
"""
from .model import STATS


class PluginError(ValueError):
    pass


STAT_GROUPS = {"超物攻": ("超物攻",), "超魔攻": ("超魔攻",), "超物防": ("超物防",), "超魔防": ("超魔防",),
               "双攻": ("超物攻", "超魔攻"), "双防": ("超物防", "超魔防"), "四项": STATS}
IMPLEMENTED = {
    "属性加成": {"stat": "stat", "value": "number", "mode?": "mode"},
    "伤害提升": {"value": "number"},
    "受伤减少": {"value": "number"},
    "改气势": {"value": "number"},
    "改阵营资源": {"resource": "str", "value": "number", "side": "side"},
    "百分比伤害": {"multiplier": "number"},
}
NEEDS_TARGET = {"属性加成", "伤害提升", "受伤减少", "改气势", "百分比伤害"}
PLANNED = ("毁灭伤害", "固定伤害", "加灵盾", "回血", "加状态", "移除状态", "额外出手", "额外回合", "变身")


def validate_effect(d, where):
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
    for key, kind in spec.items():
        optional, key = key.endswith("?"), key.rstrip("?")
        if key not in d:
            if optional:
                continue
            raise PluginError("%s：积木 %s 缺少 %s" % (where, name, key))
        _check_value(d[key], kind, "%s.%s" % (where, key))
    return dict(d)


def _check_value(v, kind, where):
    if kind == "number" and not (isinstance(v, (int, float)) and not isinstance(v, bool)):
        raise PluginError("%s 应为数值" % where)
    if kind == "str" and not (isinstance(v, str) and v):
        raise PluginError("%s 应为非空字符串" % where)
    if kind == "stat" and not (isinstance(v, str) and v in STAT_GROUPS):
        raise PluginError("%s：属性应为 %s 之一" % (where, "、".join(STAT_GROUPS)))
    if kind == "mode" and v not in ("flat", "rate"):
        raise PluginError("%s 应为 flat 或 rate" % where)
    if kind == "side" and v not in ("己阵", "敌阵"):
        raise PluginError("%s 应为己阵或敌阵" % where)


def apply_effect(engine, effect, targets, ctx, source):
    name = effect["effect"]
    if name in PLANNED:
        engine.unsupported("积木 %s 尚未实现" % name, source)
        return
    if name == "属性加成":
        for uid in targets:
            for stat in STAT_GROUPS[effect["stat"]]:
                engine.add_bonus(uid, stat, effect["value"], effect.get("mode", "flat"), source)
    elif name in ("伤害提升", "受伤减少"):
        for uid in targets:
            engine.add_bonus(uid, name, effect["value"], "flat", source)
    elif name == "改气势":
        for uid in targets:
            engine.change_vigour(uid, effect["value"], source)
    elif name == "改阵营资源":
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        engine.change_resource(team, effect["resource"], effect["value"], source)
    elif name == "百分比伤害":
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("场景插件的百分比伤害没有攻击者", source)
            return
        for uid in targets:
            engine.strike(owner.uid, uid, effect["multiplier"], source)
