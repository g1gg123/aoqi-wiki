"""[神运]封魔禁邪·黛安娜（race6001）。普攻106001、超杀206001：单体100%。
通灵806001：首次出手、首次死亡、己阵大回合末触发；最多12魂，己阵首次死亡、
首次完整出手及神速超杀各获2魂。天命926001：初级负面/反弹免疫，满气势目标不增气势，
出手后满气势与连击，通灵消耗4/8/12魂分别加神速气势、迷惑神通灵师、封印下位敌人超杀。

已实现：初级负面免疫；结算后恢复100气势、连击（引擎阻止连续叠加）；
己阵每位首次死亡获2魂、己阵每位首次完整出手结束获2魂，收集上限12。
未实现：反弹免疫、攻击满气势目标不增气势；神速超杀收魂；通灵三种触发与消耗规则、
4魂神速选人、8魂神通灵师迷惑、12魂敌阵下位超杀封印；自身死亡后继续监听己阵收魂。
假定（待验证）：满气势为100；首次完整出手为每位每场首次，在完整回合结束统一结算，
以成功出手结算作为完成标记，包含额外出手；12为阵营共享魂池收集上限（不削减已有超额魂）。
通灵消耗数量与发动条件原文未明确，不自行选择阈值或虚构复活/出手。
"""
from ..status import Status

SOURCE = "处理器 黛安娜 race6001"
RACE_IDS = (6001,)
UNSUPPORTED = (
    "反弹伤害降为0", "攻击满气势目标不增加目标气势", "神速精灵每次超杀收集2魂（缺少属性类型）",
    "首次出手、首次死亡及己阵大回合末通灵与4/8/12魂消耗规则",
    "4魂令气势最低的2位神速精灵获得100气势", "8魂令神通灵师获得强力迷惑1回合",
    "12魂令敌阵下1位出手精灵获得超杀封印1回合", "黛安娜死亡后持续监听己阵收魂",
)


def register(api):
    api.on("开战", on_start)
    api.on("出手结算后", on_settled)
    api.on("首次死亡", on_first_death)
    api.on("完整回合结束", on_turn_end)


def on_start(api, ctx):
    for item in UNSUPPORTED:
        api.unsupported("黛安娜：%s 未实现" % item, SOURCE)
    api.add_status(ctx["owner"].uid, Status("黛安娜状态免疫", SOURCE,
                                          params={"immune_tags": [["初级", "负面"]]}), SOURCE)


def _collect(api, team):
    api.change_resource(team, "通灵之魂", min(2, max(0, 12 - api.resource(team, "通灵之魂"))), SOURCE)


def _key(me, label):
    return "黛安娜%s：%s" % (me.uid, label)


def on_settled(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.team != me.team:
        return
    api.add_counter(actor.uid, _key(me, "已完整出手待结算"), 1, SOURCE, cap=1)
    if actor.uid == me.uid and api.current_kind in ("normal", "ultimate"):
        api.change_vigour(me.uid, 100 - me.vigour, SOURCE)
        api.grant_extra_action(me.uid, "连击", SOURCE)


def on_first_death(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team != me.team:
        return
    key = _key(me, "首次死亡已收魂")
    if not api.counter(target.uid, key):
        api.add_counter(target.uid, key, 1, SOURCE)
        _collect(api, me.team)


def on_turn_end(api, ctx):
    me = ctx["owner"]
    if ctx["event_team"] != me.team:
        return
    pending, collected = _key(me, "已完整出手待结算"), _key(me, "首次完整出手已收魂")
    for u in api.units(team=me.team, alive=False):
        if not api.counter(u.uid, pending):
            continue
        api.add_counter(u.uid, pending, -1, SOURCE)
        if not api.counter(u.uid, collected):
            api.add_counter(u.uid, collected, 1, SOURCE)
            _collect(api, me.team)
