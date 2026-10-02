"""小蜜西西（race5396）。普攻 106275：单体 100%。超杀 206275：出手前获得破击率提升 120%（持续 2 回合）；
单体 200%；出手后降低敌阵 3 点通灵之魂；若消耗气势达到 250 点，则额外恢复满气势并获得[连携]。
天命技 925395：1.免疫初级负面效果，受到的反弹伤害降为 0；攻击满气势的目标不增加目标气势；
2.免疫气势降低效果，受到的非直接伤害降为 0；3.拥有 1 次[不灭隐身]。
英雄技 305395（信使绝令选人）属于阵营而非单位，不在本处理器内。

已实现：免疫初级负面效果（状态「免疫初级负面」，带 immune_tags）；免疫气势降低（状态「免疫气势降低」）；
超杀出手后敌阵通灵之魂 -3；超杀消耗气势达到 250 点时，出手结算后气势恢复到满并获得 1 次[连携]。
未实现：超杀出手前的破击率提升 120%（add_bonus 没有破击率）；受到的反弹伤害降为 0；攻击满气势目标不加气势；
受到的非直接伤害降为 0；[不灭隐身]（致命伤保 1 点生命、隐身、2 回合后毁灭伤害）；[信使绝令]与英雄技选人及变身。
假定（待验证）：「消耗气势」取超杀出手前的气势；「满气势」取 100（与引擎灵初回满气势的阈值一致）；
恢复满气势发生在出手结算后（超杀清零之后）；连携按引擎规则结算。
"""
from ..status import Status

SOURCE = "处理器 小蜜西西 race5396"
RACE_IDS = (5396,)

_COMBO_COST = 250              # 消耗气势达到该值触发额外效果
_FULL_VIGOUR = 100             # 满气势（假定）
_SOUL = "通灵之魂"


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before)
    api.on("出手后", on_after)
    api.on("出手结算后", on_settled)


def _is_ultimate(api, ctx):
    actor, owner = ctx["actor"], ctx["owner"]
    return actor is not None and actor.uid == owner.uid and api.current_kind == "ultimate"


def on_start(api, ctx):
    me = ctx["owner"]
    api.add_status(me.uid, Status("免疫初级负面", SOURCE, tags=("正面",),
                                 params={"immune_tags": [["初级", "负面"]]}), SOURCE)
    api.add_status(me.uid, Status("免疫气势降低", SOURCE, tags=("正面",)), SOURCE)
    for item in ("超杀出手前破击率提升120%", "受到的反弹伤害降为0", "攻击满气势目标不增加目标气势",
                 "受到的非直接伤害降为0", "[不灭隐身]", "[信使绝令]与英雄技选人变身"):
        api.unsupported("小蜜西西：%s 未实现" % item, SOURCE)


def on_before(api, ctx):
    if _is_ultimate(api, ctx):
        me = ctx["owner"]
        api.add_counter(me.uid, "超杀消耗气势", me.vigour - api.counter(me.uid, "超杀消耗气势"), SOURCE)


def on_after(api, ctx):
    if _is_ultimate(api, ctx):
        api.change_resource(1 - ctx["owner"].team, _SOUL, -3, SOURCE)


def on_settled(api, ctx):
    if not _is_ultimate(api, ctx):
        return
    me = ctx["owner"]
    spent = api.counter(me.uid, "超杀消耗气势")
    api.add_counter(me.uid, "超杀消耗气势", -spent, SOURCE)
    if spent < _COMBO_COST:
        return
    if me.vigour < _FULL_VIGOUR:
        api.change_vigour(me.uid, _FULL_VIGOUR - me.vigour, SOURCE)
    api.grant_extra_action(me.uid, "连携", SOURCE)
