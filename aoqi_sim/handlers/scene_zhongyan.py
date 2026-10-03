"""关卡「终湮降临」（灵初路因加德挑战）。

原文：
1.适用以下规则：[精灵封印]、[神运时代]、[全阵存活要求]
2.敌阵完整回合结束时，每位存活精灵获得1点[终湮降临]；敌阵精灵首次死亡后，移除自身所在横排所有精灵拥有的[终湮降临]并令自身不再获得[终湮降临]；己阵精灵死亡后，令敌阵所有精灵获得1点[终湮降临]
3.敌阵所有精灵拥有生命上限提升200%，暴击率提升80%、防暴率提升30%
[终湮降临]：敌阵精灵拥有[终湮降临]达到9点时，根据其基础职业可触发额外效果；全阵累计拥有55点时，战斗立即结束。神攻：暴击率提升100%、[暴伤提升·150%]、[终湮灵力]，攻击前令目标获得[疗愈衰减·100]；神速：攻击后随机触发以下1种（每大回合最多2次）：①降低己阵随机3位精灵100点气势（可消耗165点抵抗之力令其无效）②令目标获得[灵力枷锁]（可消耗264点抵抗之力令其无效）③吸收己阵6点通灵之魂（可消耗264点抵抗之力令其无效）；神平衡：己阵所有存活精灵获得20万点双攻；自身存活时，己阵全体攻击附带75%吸血；神盾：己阵所有存活精灵合计获得自身基础生命上限500%的灵盾；自身存活时，己阵全体获得[坚固防御·30]。以上效果不可叠加。

已实现：绑定阵营 E 为敌阵，对面 P 为玩家阵；开战暴击、防暴加成；完整回合与玩家死亡加点；
首次死亡清点与自身封禁（在敌阵完整回合结束时按当时的存活状态结算，见下）；
9 点按基础职业每单位强化一次；55 点判 E 胜。
神攻暴击、暴伤及终湮灵力；神速三种随机分支与每大回合两次上限；神平衡双攻；
神盾灵盾均分、坚固防御及最后一位存活强化神盾死亡时移除。
未实现：精灵封印、神运时代、全阵存活要求、疗愈衰减、75% 吸血；均记录不支持。
生命上限 +200% 不在处理器叠加：开战生命取自战报或输入 initial。
战报核对：状态 73286–73294 依次是 1–9 点，每位精灵到 9 点后不再增加。
清点结算时机：10.42.34 记录 28、34 里死亡的精灵自身点数当场清零，同横排另外两只的点数在
下一次「敌阵完整回合结束」加点前清零；记录 25 里 1:5 受到致命伤害后被战报恢复（ab_hps 1782934），
既没有清零也没有封禁。因此把首次死亡清点放在敌阵完整回合结束时、按当时的存活状态结算：
死亡后又被（战报同步或复生效果）救回的单位不算首次死亡，而只在同步里变 0 血的单位也能被清点到。
假定（待验证）：横排用 slot % 3；基础职业取 job 顺序中首个个位为 1–4 的编号；
神平衡和神盾文字中的己阵指 E；其他己阵指 P。抵抗之力只检查面板阈值，不消耗；
吸收通灵之魂只扣 P 方资源，抵抗对象不明，不判定。暴伤加到暴击倍率；
终湮灵力只实现引擎已有的格挡和免疫绕过，闪避、免伤机制尚未建模。
"""
import math

from ..jobs import base_job
from ..status import Status

SCENE_IDS = ("scene:终湮降临",)
SOURCE = "关卡 终湮降临"
MAX_POINTS = 9                            # 每位精灵最多 9 点（战报状态 73286–73294 对应 1–9 点）


def register(api):
    api.on("开战", on_start)
    api.on("完整回合结束", on_turn_end)
    api.on("击杀", on_kill)
    api.on("出手后", on_after_action)
    api._zhongyan_reported = set()


def _unsupported_once(api, message):
    if message not in api._zhongyan_reported:
        api._zhongyan_reported.add(message)
        api.unsupported(message, SOURCE)


def on_start(api, ctx):
    for unit in api.units(api.team, alive=False):
        api.add_bonus(unit.uid, "暴击率", 0.8, "flat", SOURCE)
        api.add_bonus(unit.uid, "防暴率", 0.3, "flat", SOURCE)
    for name in ("[精灵封印]", "[神运时代]", "[全阵存活要求]"):
        _unsupported_once(api, name)


def _gain(api, uid, n):
    """所有点数增长共用强化和战斗结束检查。"""
    unit = api.unit(uid)
    if not unit.alive or api.counter(uid, "终湮封禁"):
        return
    api.add_counter(uid, "终湮降临", n, SOURCE, cap=MAX_POINTS)
    if api.counter(uid, "终湮降临") >= 9 and not api.counter(uid, "终湮强化"):
        api.add_counter(uid, "终湮强化", 1, SOURCE)
        _upgrade(api, unit)
    if sum(api.counter(u.uid, "终湮降临") for u in api.units(api.team, alive=False)) >= 55:
        api.end_battle(api.team, "终湮降临累计55点")


def on_turn_end(api, ctx):
    """敌阵完整回合结束：先按存活状态结算首次死亡清点，再给存活精灵加点。"""
    if ctx["event_team"] != api.team:
        return
    for unit in _dead_units(api):
        if api.counter(unit.uid, "终湮封禁"):
            continue
        _first_death(api, unit)
    for unit in api.units(api.team):
        _gain(api, unit.uid, 1)


def on_kill(api, ctx):
    target = ctx["target"]
    if target is not None and target.team == 1 - api.team:
        for unit in api.units(api.team):
            _gain(api, unit.uid, 1)


def _dead_units(api):
    """己方真正死亡的单位（units(alive=False) 是「不过滤存活」，必须再筛一次）。"""
    return [u for u in api.units(api.team, alive=False) if not u.alive]


def _first_death(api, dead):
    """首次死亡：清掉自身所在横排全部精灵的点数，并令死者不再获得。"""
    api.add_counter(dead.uid, "终湮封禁", 1, SOURCE, cap=1)
    for unit in api.units(api.team, alive=False):
        if unit.slot % 3 == dead.slot % 3:
            api.add_counter(unit.uid, "终湮降临", -api.counter(unit.uid, "终湮降临"), SOURCE)
    if api.counter(dead.uid, "终湮神盾") and not any(
            api.counter(u.uid, "终湮神盾") for u in api.units(api.team)):
        for unit in api.units(api.team, alive=False):
            status = api.status(unit.uid, "坚固防御")
            if status is not None and status.source == SOURCE:
                api.remove_status(unit.uid, "坚固防御", SOURCE)


def _upgrade(api, unit):
    uid = unit.uid
    job = base_job(unit.spec.get("job"))
    if job == "神攻":
        api.add_bonus(uid, "暴击率", 1.0, "flat", SOURCE)
        api.add_bonus(uid, "暴伤提升", 1.5, "flat", SOURCE)
        api.add_status(uid, Status("终湮灵力", SOURCE, tags=("正面",)), SOURCE)
        _unsupported_once(api, "攻击前令目标获得[疗愈衰减·100]")
    elif job == "神速":
        api.add_counter(uid, "终湮神速", 1, SOURCE, cap=1)
    elif job == "神平衡":
        for ally in api.units(api.team):
            for key in ("超物攻", "超魔攻"):
                api.add_bonus(ally.uid, key, 200000, "flat", SOURCE)
        _unsupported_once(api, "己阵攻击附带75%吸血")
    elif job == "神盾":
        api.add_counter(uid, "终湮神盾", 1, SOURCE, cap=1)
        allies = api.units(api.team)
        value = math.floor(5 * api.base_hp(uid) / len(allies))
        for ally in allies:
            api.add_shield(ally.uid, value, SOURCE)
            if not api.has_status(ally.uid, "坚固防御"):
                api.add_status(ally.uid, Status("坚固防御", SOURCE, params={"value": 300000},
                                               tags=("正面",)), SOURCE)
    else:
        _unsupported_once(api, "终湮降临：单位 %s 职业未知" % uid)


def _resists(api, unit, threshold):
    if (unit.panel.get("抵抗之力") or 0) >= threshold:
        _unsupported_once(api, "抵抗之力是否被消耗待验证")
        return True
    return False


def on_after_action(api, ctx):
    actor = ctx["actor"]
    if (actor is None or actor.team != api.team or not actor.alive
            or not api.counter(actor.uid, "终湮神速")):
        return
    name = "终湮神速次数:%d" % api.round
    if api.counter(actor.uid, name) >= 2:
        return
    api.add_counter(actor.uid, name, 1, SOURCE)
    branch = int(api.random() * 3)
    player = 1 - api.team
    if branch == 0:
        candidates = api.units(player)
        selected = []
        if len(candidates) < 3:
            selected = candidates
        else:
            for _ in range(3):
                selected.append(candidates.pop(int(api.random() * len(candidates))))
        for unit in selected:
            if not _resists(api, unit, 165):
                api.change_vigour(unit.uid, -100, SOURCE)
    elif branch == 1:
        target = ctx["target"]
        if target is not None and target.alive and not _resists(api, target, 264):
            api.add_status(target.uid, Status("灵力枷锁", SOURCE, duration={"unit": "出手", "left": 1},
                                              tags=("负面",)), SOURCE)
    else:
        _unsupported_once(api, "吸收通灵之魂：抵抗之力的判定对象不明")
        value = min(6, api.resource(player, "通灵之魂"))
        if value > 0:
            api.change_resource(player, "通灵之魂", -value, SOURCE)
