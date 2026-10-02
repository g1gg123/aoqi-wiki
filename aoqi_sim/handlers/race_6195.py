"""[神运]不灭末日·恩德（race6195）。普攻106195：单体100%；超杀206195：单体200%，
出手后自受30万毁灭伤害并令目标横排随机敌人受毁灭伤害，重复至灵盾归0或4次。
天命926195：免疫初级负面、反弹和非直接伤害，受伤减少60%，生命提升100%；
前3个大回合获得100气势，献祭至多66%生命并获得两倍灵盾。

已实现：初级负面免疫、60%减伤、前3个大回合100气势；超杀后自受30万毁灭伤害，
每次超杀独立最多4次，灵盾归0或死亡停止。攻击骨架由引擎负责。
未实现：反弹/非直接伤害免疫、生命与生命上限提升、满气势目标不增气势、
直接献祭生命与两倍灵盾、横排随机敌人的毁灭伤害Ⅳ（包括无视保命）。
假定（待验证）：初始无灵盾也执行一次自毁；毁灭伤害沿用引擎先扣盾后扣血及复生规则。
随机敌人子效果不模拟，因此这里只实现超杀自毁部分。
"""
from ..status import Status

SOURCE = "处理器 恩德 race6195"
RACE_IDS = (6195,)
UNSUPPORTED = (
    "反弹伤害降为0", "非直接伤害降为0", "生命值与生命上限提升100%",
    "攻击满气势目标不增加目标气势", "直接献祭生命（66%上限、至少保留1）并获得两倍灵盾",
    "目标横排随机敌人毁灭伤害Ⅳ（双攻最大值100%且无视保命）",
)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in UNSUPPORTED:
        api.unsupported("恩德：%s 未实现" % item, SOURCE)
    api.add_bonus(me.uid, "受伤减少", 0.6, "flat", SOURCE)
    api.add_status(me.uid, Status("恩德状态免疫", SOURCE,
                                 params={"immune_tags": [["初级", "负面"]]}), SOURCE)


def on_round_start(api, ctx):
    if 1 <= api.round <= 3:
        api.change_vigour(ctx["owner"].uid, 100, SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    for _ in range(4):
        if not me.alive:
            break
        api.destroy(me.uid, me.uid, 300000, SOURCE)
        if not me.alive or me.shield <= 0:
            break
