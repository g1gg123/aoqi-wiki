"""冰鲨呲呲·冰灵王（race6258）。
超杀 206258：攻击 200% 伤害；出手后，自身和契约精灵获得 40 万灵盾值（可触发 3 次）。
天命技 926256：1.通用免疫（由装配层负责）；2.携带契约精灵时，进入战斗或首次死亡时召唤契约精灵，
召唤后令其伤害提升 10%、受伤减少 10%（持续 1 个大回合）；3.拥有 80 万点灵盾值与 1 次[潮汐之力]；
[潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗 1 点并变身为无极神虾（下 1 次出手前解除），获得 80 万点灵盾值。
英雄技 306256 只有属性效果，由英雄技层负责。

已实现：超杀出手后给自身和已装配的存活契约精灵各 40 万灵盾（最多 3 次）；开战获得 80 万灵盾与 1 次潮汐之力；
潮汐之力在己阵精灵受击钩子（扣血前）触发：目标未处于「变身」状态时消耗 1 次、给目标挂「变身」状态并加 80 万灵盾，
目标下次出手前移除该状态。
未实现：动态召唤契约精灵；召唤后的伤害提升 10%/受伤减少 10%（持续 1 个大回合，加成无法按时撤销）；
变身为无极神虾带来的实际属性与技能变化。
假定（待验证）：输入里 relation 的 kind=契约、owner=自身 的存活单位视为已入战的契约精灵；
「获得 80 万灵盾」给被攻击的那位精灵；变身状态只用名为「变身」的状态表示；
受击钩子在扣血前触发，灵盾能吸收本次攻击。
"""
from ..status import Status

SOURCE = "处理器 冰灵王 race6258"
RACE_IDS = (6258,)
ULT_SHIELD = 400000
TIDE_SHIELD = 800000


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before_action)
    api.on("受击", on_hit)
    api.on("出手后", on_after_action)


def contracts(api, me):
    return [u for u in api.units(team=me.team, alive=True)
            if u.spec["relation"] is not None and u.spec["relation"]["kind"] == "契约"
            and u.spec["relation"]["owner"] == me.uid]


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("动态召唤契约精灵", "召唤后契约精灵伤害提升10%、受伤减少10%（持续1个大回合）",
                 "变身为无极神虾的实际属性与技能变化"):
        api.unsupported("冰灵王：%s 未实现" % item, SOURCE)
    api.add_shield(me.uid, TIDE_SHIELD, SOURCE)
    api.add_status(me.uid, Status("潮汐之力", SOURCE, charges=1, tags=("正面",)), SOURCE)


def on_hit(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team != me.team or not api.has_status(me.uid, "潮汐之力"):
        return
    if api.has_status(target.uid, "变身"):
        return
    api.consume_status(me.uid, "潮汐之力", SOURCE)
    api.add_status(target.uid, Status("变身", SOURCE, tags=("正面",), params={"form": "无极神虾"}), SOURCE)
    api.add_shield(target.uid, TIDE_SHIELD, SOURCE)


def on_before_action(api, ctx):
    actor = ctx["actor"]
    if actor is None or actor.team != ctx["owner"].team:
        return
    st = api.status(actor.uid, "变身")
    if st is not None and st.params.get("form") == "无极神虾":
        api.remove_status(actor.uid, "变身", SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if api.counter(me.uid, "超杀灵盾") >= 3:
        return
    api.add_counter(me.uid, "超杀灵盾", 1, SOURCE)
    for u in [me] + contracts(api, me):
        api.add_shield(u.uid, ULT_SHIELD, SOURCE)
