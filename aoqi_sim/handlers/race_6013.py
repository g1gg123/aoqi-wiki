"""[神运]辉照璨金·龙尊（race6013）。普攻106013：单体100%；超杀206013：单体200%，
出手后目标横排获得额外伤害Ⅱ并降低敌阵2通灵之魂。天命926013：初级负面/反弹免疫，
满气势目标不增气势；召唤契约后双方免伤一次；携带契约获得连携，契约有权能时获最速之矛。

已实现：初级负面免疫、超杀后扣敌阵2魂；输入携带契约时持续连携，由引擎限制
每完整回合全阵合计4次。攻击骨架由引擎负责。
未实现：反弹免疫、满气势目标不增气势；召唤契约与召唤后双方一次免伤；
横排额外伤害Ⅱ（非毁灭特殊伤害）；最速之矛忽略免疫与命中/破击提升120%，
以及词条说明中的同横排未出手判定、永久受伤提升20%和抵抗之力抵消。
假定（待验证）：携带契约指己阵单位relation.kind=契约且owner指向自身（即便契约已死亡）；
连携包含自身出手，官方己阵触发需scene.rules.combo_trigger="ally"（默认self只在自身出手后触发）；
缺少储备时补充一份，避免限额后无限堆积。
召唤未实现，不将输入里已存在的契约伪装成新召唤，也不无条件授予免伤。
"""
from ..status import Status

SOURCE = "处理器 龙尊 race6013"
RACE_IDS = (6013,)
UNSUPPORTED = (
    "反弹伤害降为0", "攻击满气势目标不增加目标气势", "开战或首次死亡召唤契约精灵",
    "召唤后自身与契约精灵免伤1次攻击", "目标横排额外伤害Ⅱ（双攻最大值50%的特殊伤害）",
    "契约龙尊权能下最速之矛忽略免疫与命中率、破击率提升120%",
    "最速之矛同横排未出手计数、永久受伤提升20%及88抵抗之力抵消",
)


def register(api):
    api.on("开战", on_start)
    api.on("出手后", on_after_action)


def _has_contract(api, me):
    return any((u.spec.get("relation") or {}).get("kind") == "契约"
               and u.spec["relation"].get("owner") == me.uid
               for u in api.units(team=me.team, alive=False))


def _link(api, me):
    if _has_contract(api, me) and not api.has_status(me.uid, "连携储备"):
        api.grant_extra_action(me.uid, "连携", SOURCE)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in UNSUPPORTED:
        api.unsupported("龙尊：%s 未实现" % item, SOURCE)
    api.add_status(me.uid, Status("龙尊状态免疫", SOURCE,
                                 params={"immune_tags": [["初级", "负面"]]}), SOURCE)
    _link(api, me)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.team != me.team:
        return
    if actor.uid == me.uid and api.current_kind == "ultimate":
        api.change_resource(1 - me.team, "通灵之魂", -2, SOURCE)
    _link(api, me)
