"""逆时空·殛战神女（race6986）。
普攻 106986：单体 333%，出手后获得 50 气势；超杀 206986：单体 666%，
持有龙尊权能时每大回合第 1 次超杀获得 3 战意、第 2 次暴击蓄力·100%、
第 3 次及以后连击，出手后获得 50 气势。
天命技 926984：灵初被动、龙尊觉醒；按职业和极限战力选择决战之敌，
攻击该目标前获得固伤提升·3000；持有权能时获得战神领域与前 3 大回合战神不息。

已实现：普攻、超杀出手后 50 气势（「出手结算后」时机，超杀清零之后）；首超杀 3 战意、第三次及以后连击；
战神领域每位精灵每大回合出手后至多 1 战意；前 3 大回合累积战神不息，
按点数追加大回合末基础完整回合，第四大回合起保留已累积点数。
未实现：龙尊觉醒按极限战力选人；决战之敌职业与极限战力选人及攻击该目标
前固伤提升（出手前 ctx 无实际攻击目标，受击时伤害已预测）；第二次超杀
暴击蓄力（API 无暴击加成，判定器只读面板）；战意消耗兑换涤世诏令
（官方未提供涤世诏令说明）。
假定（待验证）：开战时持有龙尊权能；战神不息追加队尾的时序沿用雷试点；
战意仅保存点数，不猜测涤世诏令效果；普攻的基础气势由引擎按灵初被动不加。
灵初被动由词条库插件负责；攻击骨架由技能配置负责。
"""
SOURCE = "处理器 殛战神女 race6986"
RACE_IDS = (6986,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手前", on_before_action)
    api.on("出手后", on_after_action)
    api.on("出手结算后", on_settled)


def on_start(api, ctx):
    for item in ("[龙尊觉醒]按极限战力选人", "[决战之敌]选人及攻击该目标前[固伤提升·3000]",
                 "第二次超杀[暴击蓄力·100%]", "消耗[战意]兑换[涤世诏令]"):
        api.unsupported("殛战神女：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    owner = ctx["owner"]
    if 1 <= api.round <= 3:
        api.add_counter(owner.uid, "战神不息", 1, SOURCE)
    for _ in range(api.counter(owner.uid, "战神不息")):
        api.grant_extra_turn(owner.team, owner.uid, "大回合末", SOURCE)
    for unit in api.units(alive=False):
        name = "战神领域出手：%s" % unit.uid
        api.add_counter(owner.uid, name, -api.counter(owner.uid, name), SOURCE)


def on_before_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid or api.current_kind != "ultimate":
        return
    count = api.counter(owner.uid, "本大回合超杀次数")
    if count == 1:
        api.add_counter(owner.uid, "战意", 3, SOURCE)
    elif count >= 3:
        api.grant_extra_action(owner.uid, "连击", SOURCE)


def on_after_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None:
        return
    name = "战神领域出手：%s" % actor.uid
    if api.counter(owner.uid, name) == 0:
        api.add_counter(owner.uid, name, 1, SOURCE)
        api.add_counter(owner.uid, "战意", 1, SOURCE)


def on_settled(api, ctx):
    """普攻、超杀「出手后，获得50点气势」：在基础气势结算（超杀清零）之后生效。"""
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is not None and actor.uid == owner.uid and api.current_kind in ("normal", "ultimate"):
        api.change_vigour(owner.uid, 50, SOURCE)
