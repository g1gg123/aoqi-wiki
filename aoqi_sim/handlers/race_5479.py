"""浓情摩卡·帝释天（race5479）。普攻 105479：单体 100%。超杀 205479：单体 200%；出手后获得气势 100 点与[连携]，
并变身为目标（持续 1 个大回合，可触发 3 次）。天命技 925474：1.免疫初级负面效果，受到的反弹伤害降为 0；攻击满气势的
目标不增加目标气势；2.自身处于变身状态时，出手后吸收敌阵 1 点通灵之魂并恢复满气势；变身为神攻或神平衡精灵时，
出手前额外变为克制首位攻击目标的属性并提升伤害 20%；3.进入战斗时获得[隐身]（持续 1 个大回合），并提升命中率 120%、
破击率 120%、暴击率 80%（持续 1 个大回合）。

已实现：免疫初级负面效果（状态「免疫初级负面」，带 immune_tags）；开战获得 1 个大回合的[隐身]；
超杀出手后（最多 3 次）获得 100 点气势、1 次[连携]、并挂上变身标记状态「变身」（持续 1 个大回合，params.into
记录目标）；处于变身状态时出手后吸收敌阵 1 点通灵之魂（敌阵没有则吸收 0）并恢复满气势。
未实现：变身本身的面板替换；变身为神攻/神平衡时的变换属性与伤害提升 20%（引擎没有属性类型）；开战的命中率、
破击率、暴击率提升（add_bonus 没有这些键）；受到的反弹伤害降为 0；攻击满气势目标不加气势。
假定（待验证）：「满气势」取 100；引发变身的那次出手不触发「变身状态下出手后」的吸收（吸收只看出手前就已存在的变身）；
气势恢复到满只在低于 100 时补足；变身标记状态只用于其他效果判断，不改变面板。
"""
from ..status import Status

SOURCE = "处理器 帝释天(摩卡) race5479"
RACE_IDS = (5479,)

_LIMIT = 3                     # 超杀变身相关效果可触发 3 次
_FULL_VIGOUR = 100             # 满气势（假定）
_SOUL = "通灵之魂"


def register(api):
    api.on("开战", on_start)
    api.on("出手结算后", on_settled)


def on_start(api, ctx):
    me = ctx["owner"]
    api.add_status(me.uid, Status("免疫初级负面", SOURCE, tags=("正面",),
                                 params={"immune_tags": [["初级", "负面"]]}), SOURCE)
    api.add_status(me.uid, Status("隐身", SOURCE, tags=("正面",), duration={"unit": "大回合", "left": 1}), SOURCE)
    for item in ("变身的面板替换", "变身为神攻/神平衡时的变换属性与伤害提升20%",
                 "开战命中率120%、破击率120%、暴击率80%提升", "受到的反弹伤害降为0",
                 "攻击满气势目标不增加目标气势"):
        api.unsupported("帝释天(摩卡)：%s 未实现" % item, SOURCE)


def on_settled(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid:
        return
    was_transformed = api.has_status(me.uid, "变身")     # 只看出手前就已存在的变身
    if api.current_kind == "ultimate" and api.counter(me.uid, "超杀变身") < _LIMIT:
        api.add_counter(me.uid, "超杀变身", 1, SOURCE)
        api.change_vigour(me.uid, 100, SOURCE)
        api.grant_extra_action(me.uid, "连携", SOURCE)
        target = ctx["target"]
        api.add_status(me.uid, Status("变身", SOURCE, duration={"unit": "大回合", "left": 1},
                                     params={"into": target.uid if target is not None else None}), SOURCE)
    if was_transformed:
        enemy = 1 - me.team
        take = min(1, api.resource(enemy, _SOUL))
        if take > 0:
            api.change_resource(enemy, _SOUL, -take, SOURCE)
            api.change_resource(me.team, _SOUL, take, SOURCE)
        if me.vigour < _FULL_VIGOUR:
            api.change_vigour(me.uid, _FULL_VIGOUR - me.vigour, SOURCE)
