"""睡前故事·时空神女（race6455）。
普攻 106455：出手前令攻击目标获得 3 层[崩甲]；攻击 200% 伤害。
超杀 206455：出手前令攻击目标获得 3 层[崩甲]；若消耗气势达到 150，则提升破击率、命中率 120% 且攻击无视免疫（持续 3 回合）；
攻击 300% 伤害；出手后，若自身有[龙尊权能]，则令目标获得[溯时裂空斩]，并释放 1 次[时空庇护]（可触发 3 次）。
天命技 925307：1.通用免疫（由装配层负责）；2.己阵精灵受到攻击后，令神运时空获得气势 25 点；
3.己阵使用的龙尊精灵中极限战力最高的 2 位获得[龙尊权能]（由引擎开战时发放）；
4.进入战斗时释放 1 次[时空庇护]（若自身有[龙尊权能]则强化为 3 次）。
[崩甲]：降低超物防、超魔防 10%，非负面，可叠加 6 层；
[时空庇护]：时空龙获得气势 25 点，己阵没有[免疫]的精灵受到攻击时获得[免疫]（持续 1 次攻击）；
[溯时裂空斩]：出手前与受到攻击后各触发 1 次，受到大量毁灭伤害（数值等于时空龙超杀造成的攻击伤害，且至少为 40 万）。

已实现：崩甲（每次普攻/超杀 +3 层，上限 6 层，每层超物防、超魔防 -10%）；己阵精灵受击后自身 +25 气势；
时空庇护（自身 +25 气势，给己阵没有免疫的存活精灵挂持续 1 次受击的「免疫」；开战释放 1 次，有龙尊权能时 3 次）；
超杀出手后若自身有龙尊权能：给目标挂「溯时裂空斩」（最多 3 次）并释放 1 次时空庇护；
溯时裂空斩在目标出手前、目标受击后各造成 1 次毁灭伤害，两次都触发后状态移除。
未实现：超杀消耗气势达到 150 时的破击率、命中率提升与无视免疫（持续 3 回合）。
假定（待验证）：崩甲在受击钩子里挂上（引擎没有出手前目标），所以本次攻击的伤害不含新叠的崩甲；
时空庇护按「立刻给己阵没有免疫的精灵挂一次免疫」近似，同一次释放对每位精灵只给一次；
溯时裂空斩的毁灭伤害引擎读不到超杀伤害，一律取下限 40 万；神运时空取自身；
超杀「出手后」的目标取本次攻击的首个目标。
"""
from ..status import Status

SOURCE = "处理器 时空神女 race6455"
RACE_IDS = (6455,)
RIFT_DAMAGE = 400000


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before_action)
    api.on("受击", on_hit)
    api.on("受击后", on_after_hit)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    me = ctx["owner"]
    api.unsupported("时空神女：超杀消耗气势达到150时的破击率、命中率提升与无视免疫 未实现", SOURCE)
    for _ in range(3 if api.has_status(me.uid, "龙尊权能") else 1):
        _shelter(api, me)


def _shelter(api, me):
    """释放 1 次[时空庇护]。"""
    api.change_vigour(me.uid, 25, SOURCE)
    for u in api.units(team=me.team, alive=True):
        if not api.has_status(u.uid, "免疫"):
            api.add_status(u.uid, Status("免疫", SOURCE, tags=("正面",), duration={"unit": "受击", "left": 1}),
                           SOURCE)


def on_before_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None:
        return
    if actor.uid == me.uid:
        api.add_counter(me.uid, "本次崩甲", -api.counter(me.uid, "本次崩甲"), SOURCE)    # 清零，每次出手只叠一次
    elif actor.team != me.team and api.counter(actor.uid, "溯时出手前") > 0:
        api.add_counter(actor.uid, "溯时出手前", -1, SOURCE)
        api.destroy(me.uid, actor.uid, RIFT_DAMAGE, SOURCE)
        _cleanup(api, actor)


def on_hit(api, ctx):
    me, actor, target = ctx["owner"], ctx["actor"], ctx["target"]
    if actor is None or actor.uid != me.uid or target is None or target.team == me.team:
        return
    if api.current_kind not in ("normal", "ultimate") or api.counter(me.uid, "本次崩甲") > 0:
        return
    api.add_counter(me.uid, "本次崩甲", 1, SOURCE)
    before = api.status(target.uid, "崩甲")
    gain = min(3, 6 - (before.stacks if before else 0))
    if gain <= 0:
        return
    api.add_status(target.uid, Status("崩甲", SOURCE, stacks=gain, max_stacks=6), SOURCE)
    for key in ("超物防", "超魔防"):
        api.add_bonus(target.uid, key, -0.1 * gain, "rate", SOURCE)


def on_after_hit(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None:
        return
    if target.team == me.team and me.alive:
        api.change_vigour(me.uid, 25, SOURCE)
    elif target.team != me.team and api.counter(target.uid, "溯时受击后") > 0:
        api.add_counter(target.uid, "溯时受击后", -1, SOURCE)
        api.destroy(me.uid, target.uid, RIFT_DAMAGE, SOURCE)
        _cleanup(api, target)


def _cleanup(api, unit):
    if api.counter(unit.uid, "溯时出手前") == 0 and api.counter(unit.uid, "溯时受击后") == 0:
        api.remove_status(unit.uid, "溯时裂空斩", SOURCE)


def on_after_action(api, ctx):
    me, actor, target = ctx["owner"], ctx["actor"], ctx["target"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if target is None or not api.has_status(me.uid, "龙尊权能") or api.counter(me.uid, "超杀后效") >= 3:
        return
    api.add_counter(me.uid, "超杀后效", 1, SOURCE)
    api.add_status(target.uid, Status("溯时裂空斩", SOURCE, tags=("负面",)), SOURCE)
    api.add_counter(target.uid, "溯时出手前", 1, SOURCE, cap=1)
    api.add_counter(target.uid, "溯时受击后", 1, SOURCE, cap=1)
    _shelter(api, me)
