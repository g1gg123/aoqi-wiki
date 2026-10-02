"""孤城警哨·泽非尔（race7579）。普攻 107579：攻击 1 位精灵，200% 攻击伤害。
超杀 207579：攻击 1 位精灵，200% 攻击伤害；出手后，若自身当前生命值大于等于 50%，
则获得自身 150% 基础生命值上限的灵盾值和[受伤降低·20%]（持续 1 个大回合，可触发 3 次）。
天命技 927155：拥有[灵初被动]；拥有[受伤降低·40%]；前 3 个大回合开始时，若灵初风神存活，
且所在横排双方使用的所有精灵属性种类大于等于 4 种，则获得 2 点[神风聚灵]。

已实现：超杀出手后「当前生命值 ≥ 50%」时的灵盾（150% 基础生命值上限），整体可触发 3 次。
未实现：[受伤降低·40%]（天命技）与[受伤降低·20%]（超杀）——受伤减免由引擎读面板加成，
处理器只能挂状态、改不了面板加成，需要引擎新增能力；[神风聚灵]的消耗结算与[灵力枷锁]；
横排与「属性种类」的判定（引擎没有属性类型与横排数据，灵初风神是否存活同样无法判断）。
[灵初被动]由词条库插件负责。
假定（待验证）：[神风聚灵]的点数按「前 3 个大回合开始时各获得 2 点」直接发放，
不检查灵初风神存活与横排属性种类（两者都无数据）；灵盾数值向下取整。
"""
import math

from ..status import Status

SOURCE = "处理器 泽非尔 race7579"
RACE_IDS = (7579,)

_ULTIMATE_LIMIT = 3            # 超杀全部效果可触发 3 次
_SHIELD_RATE = 1.5             # 150% 基础生命值上限
_HP_THRESHOLD = 0.5            # 当前生命值大于等于 50%
_WIND_POINTS = 2               # 每次获得 2 点[神风聚灵]
_WIND_ROUNDS = 3               # 前 3 个大回合开始时


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    for item in ("[受伤降低·40%]", "[受伤降低·20%]", "[神风聚灵]的消耗结算与[灵力枷锁]",
                 "横排属性种类与灵初风神存活判定"):
        api.unsupported("泽非尔：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if api.round <= _WIND_ROUNDS:
        api.add_counter(me.uid, "神风聚灵", _WIND_POINTS, SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if me.hp < math.floor(me.max_hp * _HP_THRESHOLD):    # 当前生命值不足 50%：本次不触发
        return
    if api.counter(me.uid, "超杀灵盾") >= _ULTIMATE_LIMIT:
        return
    api.add_counter(me.uid, "超杀灵盾", 1, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)
    api.add_status(me.uid, Status("受伤降低", SOURCE, params={"value": 0.2},
                                  duration={"unit": "大回合", "left": 1},
                                  tags=("灵初", "正面")), SOURCE)   # 引擎暂不读取，见文件头
