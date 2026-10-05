"""终夜狂欢·伏妖（race7127）。普攻 107127：攻击 1 位精灵，100% 攻击伤害。
超杀 207127：攻击 1 位精灵，100% 攻击伤害。
通灵技 807127：每集齐 12 点通灵之魂触发通灵——化身为通灵形态，解除无法回血效果、[疗愈衰减]，
获得面板生命30%的灵盾值（无面板时回退开战生命上限；若自身死亡，则改为恢复 20% 生命值），然后立刻出手 1 次；
通灵之魂收集：己阵每位精灵首次死亡后获得 2 点；敌阵精灵首次获得无法行动效果时己阵获得 6 点，
后续每次获得 4 点。天命技 927123：拥有[灵初被动]；开战时获得 x 点[全伤提升]（x=自身暴击率×388）；
前 3 个大回合开始时，若己阵生效灵初伏妖的通灵技，则获得 1 点[伏妖之力]与 3 点[虚无之力]。

已实现：开战时的[全伤提升]（暴击率×388，向下取整）、通灵之魂的收集（己阵每位精灵首次死亡 2 点；
敌阵精灵首次获得无法行动效果 6 点、之后每次 4 点，以「目标身上有控制类状态名」近似判定）、
集齐 12 点后的通灵（扣 12 点、挂[通灵形态]、存活时按面板生命的30%给灵盾，无面板时回退开战生命上限；
死亡时恢复 20% 生命值，恢复量的基准待验证；立刻再出手 1 次）、前 3 个大回合开始的[伏妖之力]与[虚无之力]点数。
[全伤提升]的加伤由引擎读取状态（攻击伤害 + 倍率 × 数值），毁灭伤害部分未建模。
未实现：通灵形态的变身效果（面板替换）、解除无法回血效果与[疗愈衰减]、
[伏妖之力]（受击后令攻击目标获得[灵力枷锁]）与[虚无之力]（消耗 1 点令目标获得[隐身]）的消耗结算、
[灵力枷锁]与[隐身]本身。战斗外累积的通灵之魂点数不在本引擎范围内。
[灵初被动]由词条库插件负责。
假定（待验证）：开战时的通灵之魂初值取自 scene.resources 的「通灵之魂」；
敌阵「获得无法行动效果」按控制类状态名近似判定（引擎没有无法行动这一状态，见 _CONTROL_STATUSES）；
「若自身死亡」的分支按 20% 生命值上限回血实现，恢复量的基准待验证。
"""
import math

from ..status import Status

SOURCE = "处理器 伏妖 race7127"
RACE_IDS = (7127,)

_SOUL_COST = 12                # 每集齐 12 点通灵之魂触发通灵
_ALLY_DEATH_SOULS = 2          # 己阵每位精灵首次死亡后 2 点
_FIRST_LOCK_SOULS = 6          # 敌阵精灵首次获得无法行动效果 6 点
_LATER_LOCK_SOULS = 4          # 后续每次 4 点
_CRIT_FACTOR = 388             # [全伤提升]：暴击率 × 388
_SHIELD_RATE = 0.3             # 通灵获得面板生命 30% 的灵盾值，无面板时回退开战生命上限
_HEAL_RATE = 0.2               # 自身死亡时改为恢复 20% 生命值，恢复量的基准待验证
_POWER_ROUNDS = 3              # 前 3 个大回合开始时获得点数
_SOUL_GAIN_LIMIT = 6           # 单次事件里连锁结算通灵的次数上限（防循环）
# 无法行动的近似判定：引擎里可能出现的控制类状态名（引擎还没有「无法行动」状态，控制技效果未建模）
_CONTROL_STATUSES = ("无法行动", "灵力枷锁", "眩晕", "冰冻", "封印", "混乱", "睡眠", "石化")


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手前", on_before_action)
    api.on("首次死亡", on_first_death)
    api.on("受击", on_struck)
    api.on("击杀", on_kill)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("通灵形态的变身", "解除无法回血效果与[疗愈衰减]", "[伏妖之力]的消耗结算",
                 "[虚无之力]的消耗结算", "[灵力枷锁]", "[隐身]"):
        api.unsupported("伏妖：%s 未实现" % item, SOURCE)
    if api.counter(me.uid, "全伤提升") == 0:       # 暴击率×388 的[全伤提升]
        api.add_counter(me.uid, "全伤提升", 1, SOURCE)
        value = math.floor((me.panel.get("暴击率") or 0) * _CRIT_FACTOR)
        api.add_status(me.uid, Status("全伤提升", SOURCE, params={"value": value}), SOURCE)
    _gain_souls(api, me, 0)                        # 开战时已集齐 12 点：立刻通灵一次


def on_before_action(api, ctx):
    """[全伤提升]是持续的灵初正面：每次出手前按当前暴击率重算并保持。"""
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid:
        return
    value = math.floor((me.panel.get("暴击率") or 0) * _CRIT_FACTOR)
    api.add_status(me.uid, Status("全伤提升", SOURCE, params={"value": value}), SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if api.round > _POWER_ROUNDS:
        return
    api.add_counter(me.uid, "伏妖之力", 1, SOURCE)
    api.add_counter(me.uid, "虚无之力", 3, SOURCE)


def on_first_death(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team != me.team:
        return
    if api.counter(me.uid, "首次死亡·%s" % target.uid) > 0:
        return
    api.add_counter(me.uid, "首次死亡·%s" % target.uid, 1, SOURCE)
    _gain_souls(api, me, _ALLY_DEATH_SOULS)


def on_kill(api, ctx):
    """「受击」早于无法行动状态生效，「击杀」在目标身上已带状态时兜底一次。"""
    _check_enemy_lock(api, ctx)


def on_struck(api, ctx):
    _check_enemy_lock(api, ctx)


def _check_enemy_lock(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team == me.team or target.uid == me.uid:
        return
    if not _incapacitated(api, target.uid):
        return
    first = not api.has_status(target.uid, "已计无法行动")
    if first:
        api.add_status(target.uid, Status("已计无法行动", SOURCE, tags=("负面",)), SOURCE)
    _gain_souls(api, me, _FIRST_LOCK_SOULS if first else _LATER_LOCK_SOULS)


def _incapacitated(api, uid):
    """无法行动的近似判定：目标身上有引擎里可能出现的控制类状态。

    引擎还没有「无法行动」这一状态（控制技的实际效果未建模），所以只能按状态名判断；
    控制状态本身与它的移除不在本处理器范围内，命中率取决于控制效果是否已被其它插件挂上。
    """
    for name in _CONTROL_STATUSES:
        if api.has_status(uid, name):
            return True
    return False


def _gain_souls(api, me, value):
    """加通灵之魂，并在集齐 12 点时触发通灵（一次结算里可能触发多次）。"""
    souls = api.resource(me.team, "通灵之魂") + value
    api.change_resource(me.team, "通灵之魂", value, SOURCE)
    while souls >= _SOUL_COST and api.counter(me.uid, "通灵次数") < _SOUL_GAIN_LIMIT:
        souls -= _SOUL_COST
        _psychic(api, me)


def _psychic(api, me):
    """集齐 12 点通灵之魂：进入通灵形态并立刻出手 1 次。"""
    api.add_counter(me.uid, "通灵次数", 1, SOURCE)
    api.change_resource(me.team, "通灵之魂", -_SOUL_COST, SOURCE)
    api.add_status(me.uid, Status("通灵形态", SOURCE), SOURCE)
    if me.alive:
        # 实测原文不带「基础」二字的灵盾按面板生命计算；无面板时回退开战生命上限。
        api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)
    else:                                          # 若自身死亡，则改为恢复生命值（引擎已不给死亡单位触发时机）
        # 恢复量的基准待验证，暂沿用原来的开战生命上限计算。
        api.heal(me.uid, math.floor(me.max_hp * _HEAL_RATE), SOURCE)
    # 「立刻出手1次」按社区资料的「通灵回合」处理：己方当前完整回合结束后立即开始一个完整回合（待验证）
    api.grant_extra_turn(me.team, me.uid, "完整回合后", SOURCE)
