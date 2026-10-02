"""魔术时间·帝释天（race6262）。
超杀 206262：攻击 200% 伤害；出手后获得气势 100 点。
英雄技 306260：属性效果由英雄技层负责；技能效果（己阵神水、神无极精灵大于 3 只时，己阵精灵触发变身给气势）依赖变身与属性类型。
天命技 926260：1.通用免疫（由装配层负责）；2.出手后获得 2 点通灵之魂（可触发 3 次）；
3.首次受到攻击前或首次出手后，若目标是神盾、神平衡精灵，则获得[圣王力量]（持续 2 个大回合）与 1 次[死亡复生·Ⅳ]，
否则获得[圣王智慧]（持续 2 个大回合）与 1 次[不灭隐身]。
[圣王力量]：变身为己阵相邻随机精灵，防暴率、格挡率提升 70%，受伤减少 60%；
[圣王智慧]：变身为目标，命中率、破击率提升 120%，暴击率提升 80%，伤害提升 40%；
[死亡复生·Ⅳ]：下次死亡后恢复 133% 生命值；[不灭隐身]：下次受到致命攻击伤害时保持 1 点生命并获得隐身，2 回合后受毁灭伤害。
变身技 506260：将一只精灵属性变为神水，令全阵神水精灵伤害提升 10%、受伤减少 10%。

已实现：超杀出手后 +100 气势（出手结算后）；任意普攻/超杀出手后己阵 +2 点通灵之魂（最多 3 次）；
首次受击前或首次出手后（只触发一次）按目标是否带「神盾」「神平衡」标签选择分支：
力量分支挂「圣王力量」（持续 2 个大回合）、受伤减少 +60%（状态到期时撤销）、1 次「死亡复生」（hp_rate 1.33）；
智慧分支挂「圣王智慧」（持续 2 个大回合）、伤害提升 +40%（到期撤销）与 1 次「不灭隐身」状态（仅记录，引擎无拦截致命伤能力）。
未实现：变身（含变身为相邻精灵/目标）；命中率、破击率、暴击率、防暴率、格挡率提升；不灭隐身的触发效果；
英雄技的变身触发气势效果；变身技 506260；单位属性类型字段（见假定）。
假定（待验证）：单位 tags 含「神盾」或「神平衡」才视为该属性，两者都没有的目标走智慧分支（输入若缺属性信息会误入智慧分支）；
首次受击时的「目标」取攻击者；持续 2 个大回合按状态在第 2 个大回合结束时到期计算；
出手后通灵之魂的「出手」含普攻与超杀。
"""
from ..status import Status

SOURCE = "处理器 魔术时间 race6262"
RACE_IDS = (6262,)
SHIELD_TAGS = ("神盾", "神平衡")


def register(api):
    api.on("开战", on_start)
    api.on("受击", on_hit)
    api.on("出手后", on_after_action)
    api.on("出手结算后", on_settled)
    api.on("大回合结束", on_round_end)


def on_start(api, ctx):
    for item in ("变身及变身为相邻精灵/目标", "命中率、破击率、暴击率、防暴率、格挡率提升", "不灭隐身的触发效果",
                 "英雄技变身触发气势效果", "变身技 506260 的属性变更与元素活化", "单位属性类型（神盾/神平衡判定用标签假定）"):
        api.unsupported("魔术时间：%s 未实现" % item, SOURCE)


def _awaken(api, me, ref):
    if api.counter(me.uid, "圣王觉醒") >= 1:
        return
    api.add_counter(me.uid, "圣王觉醒", 1, SOURCE)
    duration = {"unit": "大回合", "left": 2}
    if ref is not None and any(t in ref.spec["tags"] for t in SHIELD_TAGS):
        api.add_status(me.uid, Status("圣王力量", SOURCE, tags=("正面",), duration=duration), SOURCE)
        api.add_bonus(me.uid, "受伤减少", 0.6, "flat", SOURCE)
        api.add_status(me.uid, Status("死亡复生", SOURCE, charges=1, tags=("正面",), params={"hp_rate": 1.33}),
                       SOURCE)
    else:
        api.add_status(me.uid, Status("圣王智慧", SOURCE, tags=("正面",), duration=duration), SOURCE)
        api.add_bonus(me.uid, "伤害提升", 0.4, "flat", SOURCE)
        api.add_status(me.uid, Status("不灭隐身", SOURCE, charges=1, tags=("正面",)), SOURCE)


def on_hit(api, ctx):
    me = ctx["owner"]
    if ctx["target"] is not None and ctx["target"].uid == me.uid:
        _awaken(api, me, ctx["actor"])


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind not in ("normal", "ultimate"):
        return
    _awaken(api, me, ctx["target"])
    if api.counter(me.uid, "出手通灵") < 3:
        api.add_counter(me.uid, "出手通灵", 1, SOURCE)
        api.change_resource(me.team, "通灵之魂", 2, SOURCE)


def on_settled(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is not None and actor.uid == me.uid and api.current_kind == "ultimate":
        api.change_vigour(me.uid, 100, SOURCE)


def on_round_end(api, ctx):
    """状态在本次大回合结束后到期时撤销对应的属性加成。"""
    me = ctx["owner"]
    for name, key, value in (("圣王力量", "受伤减少", 0.6), ("圣王智慧", "伤害提升", 0.4)):
        st = api.status(me.uid, name)
        if st is not None and st.duration is not None and st.duration["left"] <= 1:
            api.add_bonus(me.uid, key, -value, "flat", SOURCE)
