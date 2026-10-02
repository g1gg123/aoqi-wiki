"""[灵初]欢悦之神·乐蒂（race7211）。普攻 107211：单体 200% 攻击伤害。
超杀 207211：单体 200%；出手后，己阵有死亡精灵时，生命最低的六位恢复来源
30% 基础生命；否则同横排或同纵列获得死亡复生 40%；上述效果合计六次。
天命技 927211：灵初被动、免疫气势降低；入战抵抗之力至少 200 时获得生命补给
1000000；己阵每种神属性每回合首次超杀获得乐颂灵愿，三点连携、六点回气储备。

已实现：超杀两个分支共用六次限额；治疗只选存活单位，以当前生命绝对值排序；
复生使用来源基础生命并在下次死亡消耗；入战抵抗达到阈值时，下个大回合初一次补给。
攻击骨架由引擎负责；灵初被动、免疫气势降低由词条库负责，不重复添加。
未实现：按神属性首次超杀生成乐颂灵愿及三点连携、六点回气储备与每回合清空
（没有神属性字段，不能按标签猜测属性）。
假定（待验证）：入战抵抗取面板抵抗之力；开战后的下一大回合是第一个大回合；
同横排 slot%3 相同、同纵列 slot//3 相同，沿用引擎坐标约定；并集包含自身，
生命相等时按格子及 uid 排序。重复死亡复生沿用引擎同名状态的次数叠加语义。
"""
import math

from ..status import Status

SOURCE = "处理器 乐蒂 race7211"
RACE_IDS = (7211,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    me = ctx["owner"]
    api.unsupported("乐蒂：按神属性首次超杀的乐颂灵愿及连携、回气储备、每回合清空 未实现", SOURCE)
    resistance = me.panel.get("抵抗之力")
    if resistance is not None and resistance >= 200:
        api.add_status(me.uid, Status("生命补给", SOURCE, charges=1,
                                     tags=("正面", "灵初"), params={"value": 1000000}), SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    supply = api.status(me.uid, "生命补给")
    if api.round >= 1 and supply is not None and supply.source == SOURCE:
        api.heal(me.uid, math.floor(supply.params["value"]), SOURCE)
        api.consume_status(me.uid, "生命补给", SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if api.counter(me.uid, "乐蒂超杀效果") >= 6:
        return
    api.add_counter(me.uid, "乐蒂超杀效果", 1, SOURCE)
    base = api.base_hp(me.uid)
    allies = api.units(team=me.team)
    if any(not u.alive for u in api.units(team=me.team, alive=False)):
        for u in sorted(allies, key=lambda u: (u.hp, u.slot, u.uid))[:6]:
            api.heal(u.uid, math.floor(base * 0.3), SOURCE)
    else:
        for u in allies:
            if u.slot % 3 == me.slot % 3 or u.slot // 3 == me.slot // 3:
                api.add_status(u.uid, Status("死亡复生", SOURCE, charges=1, tags=("正面",),
                                            params={"hp_rate": 0.4, "base_hp": base}), SOURCE)
