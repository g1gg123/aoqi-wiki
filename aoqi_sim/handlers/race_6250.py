"""碧洋星箱·兰德斯（race6250）。普攻 106250、超杀 206250 只有攻击骨架，由引擎负责。
通灵技 806250：每集齐 10 点通灵之魂触发通灵：解除初级负面效果、控制技、无法回血效果、[疗愈衰减]，恢复满血，
化身为通灵形态，然后立刻出手 1 次。通灵之魂来源：己阵每位精灵首次死亡后 +2；己阵精灵变身后 +3；
己阵处于变身状态的精灵完整出手后 +2，受到攻击后 +1。
天命技 926248：1.通用免疫（由装配层负责）；2.受伤减少 60%；3.拥有 1 次[潮汐之力]，每次通灵后获得 1 次[潮汐之力]；
[潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗 1 点并变身为无极神虾（下 1 次出手前解除），获得 80 万点灵盾值。

已实现：受伤减少 60%（开战加成）；潮汐之力（开战 1 次、每次通灵后 +1 次；受击钩子扣血前触发，给被攻击的己阵精灵挂
「变身」状态与 80 万灵盾，目标下次出手前解除）；通灵之魂的四类来源（首次死亡 +2、潮汐变身后 +3、变身状态精灵完整出手后 +2、
变身状态精灵受击后 +1）；任一方完整回合结束时，存活且真实魂至少 10 则消耗全部通灵之魂通灵：
解除「无法回血」「疗愈衰减」「无法行动」「灵力枷锁」、回满生命、获得 1 次潮汐之力，
额外完整回合立刻出手，不占用常规队列；首次通灵永久换成 106251/206251（单体 100%）。
未实现：按标签解除全部初级负面与控制效果；106251/206251 的复生、双攻、连携附加效果；
变身为无极神虾的实际属性变化；来自其他精灵的变身事件无法识别
（只识别名为「变身」的状态）。
已验证：真实魂不封顶；只在完整回合末检查并消耗全部，不在收魂或大回合开始时触发。
假定（待验证）：通灵时兰德斯存活才触发；
变身状态精灵「完整出手」按出手后钩子且出手者带「变身」状态计算（潮汐变身在出手前解除，因此该项只对其他来源的变身有效）；
受击后 +1 在受击者带「变身」状态时计算（刚被潮汐之力变身的精灵也算，故一次潮汐变身共 +4）；
灵盾给被攻击的那位己阵精灵；受击钩子在扣血前触发，灵盾能吸收本次攻击。
"""
from ..status import Status

SOURCE = "处理器 兰德斯 race6250"
RACE_IDS = (6250,)
TIDE_SHIELD = 800000
CLEANSE = ("无法回血", "疗愈衰减", "无法行动", "灵力枷锁")


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before_action)
    api.on("受击", on_hit)
    api.on("受击后", on_after_hit)
    api.on("首次死亡", on_first_death)
    api.on("出手后", on_after_action)
    api.on("完整回合结束", check_psychic)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("按标签解除全部初级负面与控制效果", "变身为无极神虾的实际属性变化",
                 "106251/206251附加复生", "106251/206251附加双攻", "106251/206251附加连携"):
        api.unsupported("兰德斯：%s 未实现" % item, SOURCE)
    api.add_bonus(me.uid, "受伤减少", 0.6, "flat", SOURCE)
    _give_tide(api, me)


def _give_tide(api, me):
    api.add_status(me.uid, Status("潮汐之力", SOURCE, charges=1, tags=("正面",)), SOURCE)


def _gain_souls(api, me, n):
    api.change_resource(me.team, "通灵之魂", n, SOURCE)


def check_psychic(api, ctx):
    me = ctx["owner"]
    value = api.resource(me.team, "通灵之魂")
    if me.alive and value >= 10:
        api.change_resource(me.team, "通灵之魂", -value, SOURCE)
        for name in CLEANSE:
            api.remove_status(me.uid, name, SOURCE)
        api.heal(me.uid, me.max_hp, SOURCE)
        _give_tide(api, me)
        if api.counter(me.uid, "通灵次数") == 0:
            for kind, skill_id in (("normal", 106251), ("ultimate", 206251)):
                api.set_skill(me.uid, kind, {"id": skill_id, "multiplier": 1.0}, SOURCE)
        api.add_counter(me.uid, "通灵次数", 1, SOURCE)
        api.grant_extra_turn(me.team, me.uid, "完整回合后", SOURCE)


def on_hit(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team != me.team or not api.has_status(me.uid, "潮汐之力"):
        return
    if api.has_status(target.uid, "变身"):
        return
    api.consume_status(me.uid, "潮汐之力", SOURCE)
    api.add_status(target.uid, Status("变身", SOURCE, tags=("正面",), params={"form": "无极神虾"}), SOURCE)
    api.add_shield(target.uid, TIDE_SHIELD, SOURCE)
    api.change_resource(me.team, "通灵之魂", 3, SOURCE)


def on_after_hit(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is not None and target.team == me.team and api.has_status(target.uid, "变身"):
        api.change_resource(me.team, "通灵之魂", 1, SOURCE)


def on_before_action(api, ctx):
    actor = ctx["actor"]
    if actor is None or actor.team != ctx["owner"].team:
        return
    st = api.status(actor.uid, "变身")
    if st is not None and st.params.get("form") == "无极神虾":
        api.remove_status(actor.uid, "变身", SOURCE)


def on_first_death(api, ctx):
    me, dead = ctx["owner"], ctx["target"]
    if dead is not None and dead.team == me.team:
        _gain_souls(api, me, 2)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is not None and actor.team == me.team and actor.alive and api.has_status(actor.uid, "变身") \
            and api.current_kind in ("normal", "ultimate"):
        _gain_souls(api, me, 2)
