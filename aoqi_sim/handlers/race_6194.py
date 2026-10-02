"""[炫彩]鹤舞仙踪·秩序（race6194）。
普攻 106194：攻击 1 位精灵，100% 伤害；异灵：攻击 1 位精灵，100% 伤害，并吸收敌阵 1 点通灵之魂。
超杀 206194：出手前，若自身有[龙尊权能]状态，则令目标变为被自身克制的属性（持续 1 个大回合），
并令自身的异灵获得[异灵强化]（持续 1 个大回合）；攻击 1 位精灵，200% 伤害；
出手后，触发[异灵追击]；异灵：攻击 1 位精灵，200% 伤害；出手后，令目标减少气势 100 点，
并吸收敌阵 1 点通灵之魂。
天命技 926025：免疫初级负面效果、控制技，受到的非直接伤害降为 0；攻击满气势的目标不会
增加目标气势；拥有 2 次[死亡复生·Ⅰ]（恢复 33% 生命值）；己阵使用的龙尊精灵中，极限战力
最高的 2 位获得[龙尊权能]；进入战斗时创造异灵加入战斗，若自身有[龙尊权能]则额外释放[秩序领域]。

已实现：天命技的 2 次[死亡复生]（复生比例 33%）；自身普攻、超杀出手后各吸收敌阵 1 点
通灵之魂；超杀出手前在有[龙尊权能]时令自身异灵获得[异灵强化]（每次战斗 1 次，
持续 1 个大回合）；超杀出手后令目标减少气势 100 点。
未实现：异灵本身（没有创造召唤物的接口，异灵的攻击、气势、生存都不存在，因此
异灵普攻的吸魂、异灵超杀的降气势与吸魂、[异灵追击] 均未实现）；令目标变为被自身克制的
属性及属性克制关系（引擎没有属性系统）；[秩序领域]的龙魂资源与「己阵其他精灵每次释放
超杀技后消耗 1 点龙魂触发[异灵追击]」；受到的非直接伤害降为 0（非直接伤害尚未建模）；
攻击满气势的目标不增加目标气势（技能执行处没有攻击结束后的回调）。
[灵初被动]、免疫与[免疫气势降低]由词条库插件负责；英雄技属性效果由输入 heroes 与引擎结算。
假定（待验证）：[死亡复生]每次复生 1 次，两次复生按引擎同名状态次数叠加；
「攻击满气势的目标」中的满气势按引擎超杀阈值（默认 100）；
超杀「出手前」的时机由引擎在选目标之前触发，此时拿不到本次的实际目标（处理器不读目标）；
[异灵强化]每次战斗只授予 1 次，非[龙尊权能]持有者不授予。
"""

from ..status import Status

SOURCE = "处理器 鹤舞仙踪·秩序 race6194"
RACE_IDS = (6194,)

_DRAGON = "龙尊权能"          # 引擎在开战时按规则发放，处理器只判断不假定
_SOUL_COST = 1               # 吸收敌阵 1 点通灵之魂
_VIGOUR_COST = 100           # 令目标减少气势 100 点
_REVIVE_RATE = 0.33          # [死亡复生·Ⅰ]：恢复 33% 生命值
_REVIVE_TIMES = 2            # 拥有 2 次[死亡复生·Ⅰ]
_BUFF_TIMES = 1              # [异灵强化]每次战斗只授予 1 次


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before_action)
    api.on("出手结算后", on_settled)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("异灵（异灵的攻击、气势与生存，以及异灵普攻与超杀）", "[异灵追击]",
                 "令目标变为被自身克制的属性及属性克制关系", "[秩序领域]的龙魂资源与超杀触发",
                 "受到的非直接伤害降为0", "攻击满气势的目标不增加目标气势"):
        api.unsupported("鹤舞仙踪·秩序：%s 未实现" % item, SOURCE)
    for _ in range(_REVIVE_TIMES):                    # 拥有 2 次[死亡复生·Ⅰ]
        api.add_status(me.uid, Status("死亡复生", SOURCE, charges=1, tags=("正面",),
                                      params={"hp_rate": _REVIVE_RATE, "base_hp": api.base_hp(me.uid)}), SOURCE)


def on_before_action(api, ctx):
    """超杀「出手前，若自身有[龙尊权能]状态」：只结算可实现的[异灵强化]授予。"""
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if not api.has_status(me.uid, _DRAGON) or not _use_buff(api, me):
        return
    api.add_status(me.uid, Status("异灵强化", SOURCE, tags=("灵初", "正面"),
                                  duration={"unit": "大回合", "left": 1}), SOURCE)


def on_settled(api, ctx):
    """普攻、超杀「出手后」的吸魂与超杀「出手后令目标减少气势 100 点」。"""
    me, actor, target = ctx["owner"], ctx["actor"], ctx["target"]
    if actor is None or actor.uid != me.uid or api.current_kind not in ("normal", "ultimate"):
        return
    if api.current_kind == "ultimate" and target is not None:
        api.change_vigour(target.uid, -_VIGOUR_COST, SOURCE)
    api.change_resource(1 - me.team, "通灵之魂", -_SOUL_COST, SOURCE)
    api.change_resource(me.team, "通灵之魂", _SOUL_COST, SOURCE)


def _use_buff(api, me):
    """[异灵强化]每次战斗只授予 1 次；已授予过则返回 False。"""
    if api.counter(me.uid, "异灵强化授予") >= _BUFF_TIMES:
        return False
    api.add_counter(me.uid, "异灵强化授予", 1, SOURCE)
    return True
