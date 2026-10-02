"""即刻永恒·黛安娜（race7202）。
普攻 107202、超杀 207202：单体 100%；通灵形态 107203、207203：单体 150%。
通灵技 807202：每 3 己阵完整回合通灵，解除无法回血与疗愈衰减，获得基础
生命上限 30% 灵盾（死亡改恢复 20%）并立即出手；魂显示上限 14。己阵每位
首次死亡 +2 魂，完整回合内神速出手按不同单位人数收集 2 或 6 魂。
天命技 927200：灵初被动；自身出手后敌阵减少 2 魂；通灵消耗至少 4/8/12 魂
分别获得连携、对敌神通灵师施加灵力迷惑、对敌下位出手者施加超杀封印，
后两者可消耗 264 抵抗之力免除。

已实现：阵营真实魂不封顶；己阵完整回合末先收魂，再按含额外回合的序号
每 3 回合通灵并消耗全部；存活解除回血限制并获得灵盾，死亡恢复基础生命
20%；首次通灵永久换技能；立即获得不占常规队列的额外完整回合；消耗至少
4 魂时自身下一次出手后获得一次连携；自身死亡后仍收首次死亡魂与通灵。
未实现：敌阵神通灵师灵力迷惑、敌阵下位出手者超杀封印、264 抵抗之力的
抵消与恢复，达到相应消耗阈值时每项整场只记录一次不支持。
假定（待验证）：死亡复活不回到常规队列；消耗为 0 时也触发通灵。
灵初被动由词条库插件负责；攻击骨架由技能配置负责。
"""
import math

from ..jobs import is_speed

SOURCE = "处理器 黛安娜 race7202"
RACE_IDS = (7202,)
THRESHOLD_SHOW = 14
FORM = {"normal": {"id": 107203, "multiplier": 1.5, "count": 1, "clauses": []},
        "ultimate": {"id": 207203, "multiplier": 1.5, "count": 1, "clauses": []}}
SHIELD_RATE = 0.3
REVIVE_RATE = 0.2


def register(api):
    api.on("出手后", on_after_action)
    api.on("首次死亡", on_first_death, when_dead=True)
    api.on("完整回合结束", on_turn_end, when_dead=True)


def on_after_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid:
        return
    api.change_resource(1 - owner.team, "通灵之魂", -2, SOURCE)
    if api.counter(owner.uid, "待通灵连携") == 1:
        api.add_counter(owner.uid, "待通灵连携", -1, SOURCE)
        api.grant_extra_action(owner.uid, "连携", SOURCE)


def on_first_death(api, ctx):
    owner, target = ctx["owner"], ctx["target"]
    if target is None or target.team != owner.team:
        return
    api.change_resource(owner.team, "通灵之魂", 2, SOURCE)


def _unsupported_once(api, uid, item):
    name = "未实现：" + item
    if api.counter(uid, name) == 0:
        api.add_counter(uid, name, 1, SOURCE)
        api.unsupported("黛安娜：%s 未实现" % item, SOURCE)


def on_turn_end(api, ctx):
    owner = ctx["owner"]
    team, uid = owner.team, owner.uid
    if ctx["event_team"] != team:
        return
    count = sum(is_speed(api.unit(actor).spec.get("job"))
                for actor in set(api.turn_actors(team)))
    if count:
        api.change_resource(team, "通灵之魂", 2 if count == 1 else 6, SOURCE)
    turn = api.turn_number(team)
    if turn <= 0 or turn % 3 != 0:
        return
    value = api.resource(team, "通灵之魂")
    if value > 0:
        api.change_resource(team, "通灵之魂", -value, SOURCE)
    if not owner.alive:
        api.revive(uid, math.floor(api.base_hp(uid) * REVIVE_RATE), SOURCE)
    else:
        for name in ("无法回血", "疗愈衰减"):
            api.remove_status(uid, name, SOURCE)
        api.add_shield(uid, math.floor(api.base_hp(uid) * SHIELD_RATE), SOURCE)
    if api.counter(uid, "通灵次数") == 0:
        for kind, skill in FORM.items():
            api.set_skill(uid, kind, skill, SOURCE)
    api.add_counter(uid, "通灵次数", 1, SOURCE)
    if value >= 4:
        api.add_counter(uid, "待通灵连携", 1, SOURCE, cap=1)
    api.grant_extra_turn(team, uid, "完整回合后", SOURCE)
    if value >= 8:
        _unsupported_once(api, uid, "敌阵神通灵师[灵力迷惑]的实际效果")
    if value >= 12:
        _unsupported_once(api, uid, "敌阵下1位出手者[超杀封印]的实际效果")
        _unsupported_once(api, uid, "264点[抵抗之力]抵消与恢复")
