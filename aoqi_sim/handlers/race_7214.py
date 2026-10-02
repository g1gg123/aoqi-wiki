"""金撒行至·龙尊（race7214）。普攻 107214：单体 200% 攻击伤害。
超杀 207214：出手前移除目标 400 点格挡之力；单体 300% 攻击伤害；出手后横排
合计受到自身 300% 双攻最大值的毁灭伤害，敌阵通灵之魂降低 2 点。
天命技 927213：灵初被动；召唤契约精灵并赋予一次受击免伤；最速之矛；
携带契约精灵时，前 3 个大回合开始获得一次连携。

已实现：已装配的自身契约精灵获得一次受击免伤；携带契约精灵时前三回合连携；
自身超杀出手后降低敌阵 2 点通灵之魂。攻击骨架由输入技能与引擎负责。
未实现：动态召唤契约精灵；超杀出手前移除目标格挡之力（无目标及格挡资源接口）；
横排合计毁灭伤害（没有给出分摊规则，不猜均分）；最速之矛（无本回合已出手查询、
出手前目标和抵抗之力消耗接口，受伤提升状态也不会参与伤害计算）。
假定（待验证）：输入 relation 的 kind=契约、owner=自身表示携带契约精灵，包括阵亡者；
已装配的存活契约精灵视为已入战。免伤用引擎等效的免疫攻击伤害状态表示。
连携触发沿用引擎规则；按官方“己阵精灵出手后”应在输入设置 combo_trigger=ally。
灵初被动由词条库自动装配，处理器不重复实现。
"""
from ..status import Status

SOURCE = "处理器 龙尊 race7214"
RACE_IDS = (7214,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)


def contracts(api, me, alive=True):
    return [u for u in api.units(team=me.team, alive=alive)
            if u.spec["relation"] is not None
            and u.spec["relation"]["kind"] == "契约"
            and u.spec["relation"]["owner"] == me.uid]


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("动态召唤契约精灵", "超杀出手前移除目标400点格挡之力",
                 "横排合计300%双攻最大值毁灭伤害的分摊", "最速之矛及抵抗之力消耗"):
        api.unsupported("龙尊：%s 未实现" % item, SOURCE)
    for u in contracts(api, me):
        api.add_status(u.uid, Status("免疫", SOURCE, tags=("正面",),
                                    duration={"unit": "受击", "left": 1}), SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if 1 <= api.round <= 3 and contracts(api, me, alive=False):
        api.grant_extra_action(me.uid, "连携", SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is not None and actor.uid == me.uid and api.current_kind == "ultimate":
        api.change_resource(1 - me.team, "通灵之魂", -2, SOURCE)
