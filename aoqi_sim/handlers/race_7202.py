"""即刻永恒·黛安娜（race7202）。
普攻 107202、超杀 207202：单体 100%；通灵形态 107203、207203：单体 150%。
通灵技 807202（每 3 己阵完整回合通灵；首次死亡 +2、完整回合内神速出手 +2/+6；灵盾、换形态、立即出手）
由通用通灵管理器负责（aoqi_sim/psychic_runtime.py，规则来自通灵技原文）。
天命技 927200：灵初被动；自身出手后敌阵减少 2 魂；通灵消耗至少 4/8/12 魂
分别获得连携、对敌神通灵师施加灵力迷惑、对敌下位出手者施加超杀封印，
后两者可消耗 264 抵抗之力免除。

已实现（本处理器）：自身出手后敌阵 −2 魂；消耗至少 4 魂时自身下一次出手后获得一次连携（读「通灵」时机的
本次消耗量）。
未实现：敌阵神通灵师灵力迷惑、敌阵下位出手者超杀封印、264 抵抗之力的
抵消与恢复，达到相应消耗阈值时每项整场只记录一次不支持。
灵初被动由词条库插件负责；攻击骨架由技能配置负责。
"""

SOURCE = "处理器 黛安娜 race7202"
RACE_IDS = (7202,)


def register(api):
    api.on("出手后", on_after_action)
    api.on("通灵", on_psychic, when_dead=True)


def on_after_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid:
        return
    api.change_resource(1 - owner.team, "通灵之魂", -2, SOURCE)
    if api.counter(owner.uid, "待通灵连携") == 1:
        api.add_counter(owner.uid, "待通灵连携", -1, SOURCE)
        api.grant_extra_action(owner.uid, "连携", SOURCE)


def _unsupported_once(api, uid, item):
    name = "未实现：" + item
    if api.counter(uid, name) == 0:
        api.add_counter(uid, name, 1, SOURCE)
        api.unsupported("黛安娜：%s 未实现" % item, SOURCE)


def on_psychic(api, ctx):
    """天命的通灵消耗分档（消耗量由通用通灵管理器或重放写进上下文）。"""
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid:
        return
    value = ctx.get("psychic_consumed") or 0
    uid = owner.uid
    if value >= 4:
        api.add_counter(uid, "待通灵连携", 1, SOURCE, cap=1)
    if value >= 8:
        _unsupported_once(api, uid, "敌阵神通灵师[灵力迷惑]的实际效果")
    if value >= 12:
        _unsupported_once(api, uid, "敌阵下1位出手者[超杀封印]的实际效果")
        _unsupported_once(api, uid, "264点[抵抗之力]抵消与恢复")
