"""逆时空·殛战神女（race6986）。
普攻 106986：单体 333%，出手后获得 50 气势；超杀 206986：单体 666%，
持有龙尊权能时每大回合第 1 次超杀获得 3 战意、第 2 次暴击蓄力·100%、
第 3 次及以后连击，出手后获得 50 气势。
天命技 926984：灵初被动、龙尊觉醒；按职业和极限战力选择决战之敌，
攻击该目标前获得固伤提升·3000；持有权能时获得战神领域与前 3 大回合战神不息。

战意：己阵完整回合结束后消耗 x 点获得涤世诏令；x 初始 10，存活减 3、满气势减 1。
涤世诏令：恢复 100% 基础生命上限的生命、回满气势、立即额外完整回合、获得 1 次战斗狂潮。
战斗狂潮：己阵完整回合结束后继续下一个完整回合；立即额外回合优先且保留狂潮。

已实现：普攻、超杀出手结算后 50 气势；有龙尊权能时首超杀 3 战意、第三次及以后连击、
战神领域每位精灵每大回合至多 1 战意、前 3 大回合累积战神不息；按不息点数
追加大回合末基础完整回合；战意兑换诏令及狂潮，所有完整回合结束钩子后再判狂潮。
未实现：龙尊觉醒按极限战力选人；决战之敌职业与极限战力选人及攻击该目标
前固伤提升（出手前 ctx 无实际攻击目标，受击时伤害已预测）；第二次超杀
暴击蓄力（API 无暴击加成，判定器只读面板）。
假定（待验证）：战神不息追加队尾的时序沿用雷试点；雷死亡不兑换诏令，已有狂潮仍生效；
强制回合不跨大回合保留；普攻的基础气势由引擎按灵初被动不加。
狂潮经过诏令与通灵的立即回合后保留、随后己方常规回合出手已用 1 场时序验证。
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
    api.on("完整回合结束", on_turn_end)
    api.on("完整回合结束后", on_turn_end_after, when_dead=True)


def on_start(api, ctx):
    for item in ("[龙尊觉醒]按极限战力选人", "[决战之敌]选人及攻击该目标前[固伤提升·3000]",
                 "第二次超杀[暴击蓄力·100%]"):
        api.unsupported("殛战神女：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    owner = ctx["owner"]
    if api.has_status(owner.uid, "龙尊权能") and 1 <= api.round <= 3:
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
    if not api.has_status(owner.uid, "龙尊权能"):
        return
    count = api.counter(owner.uid, "本大回合超杀次数")
    if count == 1:
        api.add_counter(owner.uid, "战意", 3, SOURCE)
    elif count >= 3:
        api.grant_extra_action(owner.uid, "连击", SOURCE)


def on_after_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or not api.has_status(owner.uid, "龙尊权能"):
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


def on_turn_end(api, ctx):
    """己阵完整回合结束：存活时至多兑换一次诏令。"""
    owner = ctx["owner"]
    if ctx["event_team"] != owner.team or not owner.alive:
        return
    threshold = api.rule("ult_threshold")
    cost = 10 - 3 - (1 if owner.vigour >= threshold else 0)
    if api.counter(owner.uid, "战意") < cost:
        return
    api.add_counter(owner.uid, "战意", -cost, SOURCE)
    api.heal(owner.uid, api.base_hp(owner.uid), SOURCE)
    if owner.vigour < threshold:
        api.change_vigour(owner.uid, threshold - owner.vigour, SOURCE)
    api.grant_extra_turn(owner.team, owner.uid, "完整回合后", SOURCE)
    api.add_counter(owner.uid, "战斗狂潮", 1, SOURCE, cap=1)


def on_turn_end_after(api, ctx):
    """所有完整回合结束钩子均已结算：立即额外回合保留狂潮，否则强制己方。"""
    owner = ctx["owner"]
    if ctx["event_team"] != owner.team or api.counter(owner.uid, "战斗狂潮") <= 0:
        return
    if api.has_immediate_turn():
        return
    api.add_counter(owner.uid, "战斗狂潮", -1, SOURCE)
    api.force_next_turn(owner.team, SOURCE)
