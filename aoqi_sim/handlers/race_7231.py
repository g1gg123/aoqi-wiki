"""叮铃圣夜·噩礼丝（race7231）。
普攻 107231：单体 200%；超杀 207231：单体 200%，出手后同横排合计获得
3 次惊霆雷涌，再按目标持有次数乘自身双攻最大值造成毁灭伤害。
天命技 927228：灵初被动、免疫 1 次受击；前 3 个大回合对敌阵生命上限
最高者施加 2 次雷涌，同横排速度之和严格占优时对该排首位额外施加 2 次。

已实现：天命雷涌及速度条件；本来源雷涌出手前、受到攻击后消耗 1 次并造成
120% 双攻最大值毁灭伤害；超杀按目标现有雷涌次数造成毁灭伤害。
未实现：超杀同横排合计 3 次雷涌的分配（官方未给分配规则）；不同来源雷涌
混合叠加；来源死亡后雷涌结算（引擎不派发死亡持有者的普通事件）。
假定（待验证）：横排按引擎 slot % 3；生命上限并列按格子、uid 顺序选首位；
雷涌伤害来源取本处理器持有者，使用触发时双攻；超杀独立伤害使用受击后
剩余次数，未模拟缺少分配规则的 3 次新增雷涌，因此并非完整超杀伤害。
灵初被动与免疫由自动装配的词条库插件负责；攻击骨架由技能配置负责。
"""
import math

from ..status import Status

SOURCE = "处理器 噩礼丝 race7231"
RACE_IDS = (7231,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手前", on_before_action)
    api.on("受击后", on_after_hit)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    for item in ("超杀同横排合计3次[惊霆雷涌]的分配规则",
                 "不同来源[惊霆雷涌]混合叠加", "来源死亡后[惊霆雷涌]结算"):
        api.unsupported("噩礼丝：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    if not 1 <= api.round <= 3:
        return
    owner = ctx["owner"]
    enemies = api.units(team=1 - owner.team, alive=True)
    if not enemies:
        return
    target = max(enemies, key=lambda unit: unit.max_hp)
    _grant_marks(api, owner, target)
    row = target.slot % 3
    allies = [unit for unit in api.units(team=owner.team, alive=True) if unit.slot % 3 == row]
    same_row = [unit for unit in enemies if unit.slot % 3 == row]
    if sum(unit.speed or 0 for unit in allies) > sum(unit.speed or 0 for unit in same_row):
        _grant_marks(api, owner, same_row[0])


def _grant_marks(api, owner, target):
    old = api.status(target.uid, "惊霆雷涌")
    if old is not None and old.params.get("owner_uid") != owner.uid:
        return
    api.add_status(target.uid, Status("惊霆雷涌", SOURCE, charges=2,
                                     tags=("负面", "灵初"),
                                     params={"owner_uid": owner.uid}), SOURCE)


def _consume_mark(api, owner, target):
    if target is None or not target.alive or target.team == owner.team:
        return
    status = api.status(target.uid, "惊霆雷涌")
    if status is None or status.params.get("owner_uid") != owner.uid or not status.charges:
        return
    attack = _attack(owner)
    if attack is None:                           # 缺少双攻面板：算不出毁灭伤害，不消耗雷涌
        api.unsupported("噩礼丝：缺少双攻面板，无法计算毁灭伤害", SOURCE)
        return
    api.consume_status(target.uid, "惊霆雷涌", SOURCE)
    api.destroy(owner.uid, target.uid, math.floor(attack * 1.2), SOURCE)


def _attack(owner):
    """双攻最大值；任一项缺失时返回 None。"""
    pa, ma = owner.stat("超物攻"), owner.stat("超魔攻")
    if pa is None or ma is None:
        return None
    return max(pa, ma)


def on_before_action(api, ctx):
    _consume_mark(api, ctx["owner"], ctx["actor"])


def on_after_hit(api, ctx):
    _consume_mark(api, ctx["owner"], ctx["target"])


def on_after_action(api, ctx):
    owner, actor, target = ctx["owner"], ctx["actor"], ctx["target"]
    if actor is None or actor.uid != owner.uid or api.current_kind != "ultimate":
        return
    if target is None or not target.alive or target.team == owner.team:
        return
    status = api.status(target.uid, "惊霆雷涌")
    count = (status.charges or 0) if status is not None else 0
    attack = _attack(owner)
    if count and attack is None:
        api.unsupported("噩礼丝：缺少双攻面板，无法计算毁灭伤害", SOURCE)
    elif count:
        api.destroy(owner.uid, target.uid, math.floor(attack * count), SOURCE)
