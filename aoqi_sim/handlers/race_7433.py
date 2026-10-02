"""[炫彩]夕辉映影·雷（race7433）。天命技 926984：拥有[灵初被动]和[龙尊觉醒]；有[龙尊权能]时获得[战神领域]，
并在前 3 个大回合开始时获得 1 点[战神不息]（大回合结束时额外获得 x 个基础完整回合，x=点数）。

已实现：普攻、超杀出手结算后 50 气势；[战神不息]累积与大回合末额外完整回合（按战报表现，开局建队时追加在己方队尾）。
未实现：[决战之敌]与固伤提升 3000、[战神领域]的[战意]与[涤世诏令]、超杀出手前按释放次数的额外效果。
假定：持有[龙尊权能]（龙尊觉醒按极限战力选人，引擎没有极限战力数据，待验证）。
"""
SOURCE = "处理器 雷 race7433"
RACE_IDS = (7433,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手结算后", on_settled)


def on_start(api, ctx):
    for item in ("[决战之敌]与固伤提升", "[战神领域]的[战意]与[涤世诏令]", "超杀出手前按释放次数的额外效果"):
        api.unsupported("雷：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if api.round <= 3:
        api.add_counter(me.uid, "战神不息", 1, SOURCE)
    for _ in range(api.counter(me.uid, "战神不息")):
        api.grant_extra_turn(me.team, me.uid, "大回合末", SOURCE)


def on_settled(api, ctx):
    """普攻、超杀「出手后，获得50点气势」：在基础气势结算（超杀清零）之后生效。"""
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is not None and actor.uid == owner.uid and api.current_kind in ("normal", "ultimate"):
        api.change_vigour(owner.uid, 50, SOURCE)
