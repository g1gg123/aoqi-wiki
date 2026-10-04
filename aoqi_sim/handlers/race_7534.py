"""风雪夜归·极（race7534）。普攻 107534：攻击 1 位精灵，200% 攻击伤害。
超杀 207534：攻击 1 位精灵，400% 攻击伤害；出手后，若自身携带灵初五王、灵初龙脉五王作为契约精灵，
则变身为契约精灵（持续 1 次完整出手），获得自身 100% 基础生命值上限的灵盾值、1 次[连携]、1 次[回气储备]
（可触发 3 次）；若携带灵初元素师极、灵初王者极，则获得自身 200% 基础生命值上限的灵盾值（可触发 3 次）。
天命技 927532：拥有[灵初被动]；若携带契约精灵，则开战时召唤契约精灵，并令自身与契约精灵获得
[固伤提升·2000]、[固伤降低·2000]；若携带灵初五王、灵初龙脉五王，则令自身获得契约精灵的神运技效果，
并在前 3 个大回合开始时令自身与契约精灵获得 1 次[生命补给·25%]；若携带灵初元素师极、灵初王者极，
则在前 3 个大回合开始时获得 1 次[生命补给·75%]。

已实现：契约精灵按输入关系查找，双方获得固伤提升/降低；携带五王时，装配阶段继承可翻译的天命，
前 3 个大回合开始双方获得[生命补给·25%]，下个大回合开始消耗并恢复25%基础生命（生命上限封顶）。
仅自身超杀 207532–207536 出手后获得灵盾（100% 基础生命值上限）、1 次[连携]与 1 次[回气储备]，
整体可触发 3 次；借用契约精灵超杀（如 207397）不触发这些奖励，也不消耗次数。
未实现：动态召唤与变身契约精灵、契约天命中不可翻译的部分、元素师极/王者极的75%补给与200%灵盾分支。
[灵初被动]、免疫气势降低由词条库插件负责。
假定（待验证）：超杀分支仍保留原有100%灵盾、连携与回气储备行为；
灵盾与回血数值一律向下取整（基础生命值上限较高时无差异）。
"""
import math

from ..status import Status

SOURCE = "处理器 极 race7534"
RACE_IDS = (7532, 7533, 7534, 7535, 7536)
KING_RACES = frozenset((6874, 7295, 6924, 7297, 6567, 6807, 6790, 6958, 7299,
                        6658, 6805, 7257, 7397))

_ULTIMATE_LIMIT = 3            # 超杀全部效果可触发 3 次
_OWN_ULTIMATES = frozenset((207532, 207533, 207534, 207535, 207536))
_SUPPLY_ROUNDS = 3             # 前 3 个大回合开始时获得[生命补给]
_SUPPLY_RATE = 0.25            # 携带灵初五王/灵初龙脉五王时的补给比例
_FIXED_DAMAGE = 2000           # 天命技的[固伤提升·2000]


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("动态召唤契约精灵", "变身契约精灵",
                 "携带灵初元素师极时的 200% 灵盾分支"):
        api.unsupported("极：%s 未实现" % item, SOURCE)
    contracts = _contracts(api, me)
    if not contracts:
        api.unsupported("极：未找到契约精灵，固伤提升/降低未发放", SOURCE)
        return
    for unit in [me] + contracts:
        for name in ("固伤提升", "固伤降低"):
            api.add_status(unit.uid, _status(name, max_stacks=1, tags=("灵初", "正面"),
                                            params={"value": _FIXED_DAMAGE}), SOURCE)
    if any(_element_ji(unit) for unit in contracts):
        api.unsupported("极：元素师极/王者极契约的 75% 生命补给未实现", SOURCE)


def _contracts(api, me):
    return [unit for unit in api.units(team=me.team, alive=False)
            if unit.spec.get("relation") == {"kind": "契约", "owner": me.uid}]


def _king(unit):
    return unit.spec["race_id"] in KING_RACES or unit.spec.get("base_race_id") in KING_RACES


def _element_ji(unit):
    return any(name in unit.spec.get("name", "") for name in ("元素师极", "王者极"))


def on_round_start(api, ctx):
    me = ctx["owner"]
    contracts = [unit for unit in _contracts(api, me) if _king(unit)]
    if not contracts:
        return
    for unit in [me] + contracts:
        if not unit.alive:
            continue
        supply = api.status(unit.uid, "生命补给")
        if supply is not None:                   # 上个大回合的补给在本回合消耗
            api.consume_status(unit.uid, "生命补给", SOURCE)
            api.heal(unit.uid, math.floor(api.base_hp(unit.uid) * _SUPPLY_RATE), SOURCE)
        if api.round <= _SUPPLY_ROUNDS and api.counter(unit.uid, "生命补给") < _SUPPLY_ROUNDS:
            api.add_counter(unit.uid, "生命补给", 1, SOURCE)
            api.add_status(unit.uid, _status("生命补给", charges=1, params={"value": _SUPPLY_RATE}), SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if (actor is None or actor.uid != me.uid or api.current_kind != "ultimate"
            or ctx.get("skill_id") not in _OWN_ULTIMATES):
        return
    if api.counter(me.uid, "超杀灵盾") >= _ULTIMATE_LIMIT:
        return
    api.add_counter(me.uid, "超杀灵盾", 1, SOURCE)
    api.add_shield(me.uid, api.base_hp(me.uid), SOURCE)
    api.grant_extra_action(me.uid, "连携", SOURCE)
    api.add_status(me.uid, _status("回气储备", tags=("灵初", "正面")), SOURCE)


def _status(name, **kw):
    return Status(name, SOURCE, **kw)
