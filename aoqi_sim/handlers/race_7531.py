"""[炫彩]圣心渡罪·奈非利塔（race7531）。普攻 107531：攻击 1 位精灵，200% 攻击伤害。
超杀 207531：攻击 1 位精灵，200% 攻击伤害；出手后，若自身有[龙尊权能]状态，则获得自身 200% 基础生命值
上限的灵盾值、400 点[格挡之力]、获得[集中·全体]（自身灵盾值归 0 时移除），并令己阵获得[虚构神域]
（可触发 3 次）。天命技 927403：拥有[灵初被动]和[龙尊觉醒]；拥有免疫气势降低、[受伤降低·30%]；
进入战斗时，若自身有[龙尊权能]，则获得[虚构灵力]（持续 3 个大回合），且前 3 个大回合开始前获得
自身 200% 基础生命上限的灵盾值。

已实现：天命技「前 3 个大回合开始前」的 200% 基础生命上限灵盾（第 1 个大回合按开战处理）、
[虚构灵力]（持续 3 个大回合，引擎按「大回合」计法递减）、超杀出手后按[龙尊权能]给自身的
200% 基础生命上限灵盾、400 点[格挡之力]、[集中·全体]与[虚构神域]，整体可触发 3 次。
未实现：[集中·全体]与[虚构神域]的实际效果（改攻击目标、己阵其他精灵出手前的额外效果与移除判定）、
[格挡之力]的消耗结算、[虚构灵力的]「受到致命伤害前获得 200 万点灵盾」与「己阵完整回合结束后
按灵盾+生命判定获得 1 点通灵之魂」。
[灵初被动]、[受伤降低·30%]、免疫气势降低由词条库插件负责。
假定（待验证）：持有[龙尊权能]（由[龙尊觉醒]按极限战力选人，引擎没有极限战力数据），
因此超杀与天命技中所有「若有[龙尊权能]」的分支一律按持有处理；
[虚构灵力]的「持续 3 个大回合」按引擎的「大回合」计法实现，[集中·全体]的移除条件（灵盾归 0）无法在
任意时刻判定，故只登记状态不移除。
"""
import math

from ..status import Status

SOURCE = "处理器 奈非利塔 race7531"
RACE_IDS = (7531,)

_ULTIMATE_LIMIT = 3            # 超杀全部效果可触发 3 次
_SHIELD_ROUNDS = 3             # 前 3 个大回合开始前获得灵盾
_PHANTOM_ROUNDS = 3            # [虚构灵力]持续 3 个大回合
_SHIELD_RATE = 2.0             # 200% 基础生命上限
_BLOCK_POWER = 400             # 400 点[格挡之力]


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    for item in ("[集中·全体]改攻击目标", "[虚构神域]的己阵额外效果与移除判定", "[格挡之力]的消耗结算",
                 "[虚构灵力]的致命伤害护盾与通灵之魂"):
        api.unsupported("奈非利塔：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if api.round == 1:                         # 开战即进入第 1 个大回合：[虚构灵力]在第 1 回合内发放
        api.add_status(me.uid, _status("虚构灵力", duration={"unit": "大回合", "left": _PHANTOM_ROUNDS}),
                       SOURCE)
    if api.round > _SHIELD_ROUNDS or api.counter(me.uid, "虚构灵盾") >= _SHIELD_ROUNDS:
        return
    api.add_counter(me.uid, "虚构灵盾", 1, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if api.counter(me.uid, "超杀权能") >= _ULTIMATE_LIMIT:
        return
    api.add_counter(me.uid, "超杀权能", 1, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)
    api.add_status(me.uid, _status("格挡之力", stacks=_BLOCK_POWER, max_stacks=_BLOCK_POWER), SOURCE)
    api.add_status(me.uid, _status("集中·全体"), SOURCE)
    for u in api.units(team=me.team):
        api.add_status(u.uid, _status("虚构神域"), SOURCE)


def _status(name, **kw):
    return Status(name, SOURCE, **kw)
