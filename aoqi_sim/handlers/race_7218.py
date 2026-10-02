"""酣睡甜梦·卡雅（race7218）。普攻 107218：单体 200% 攻击伤害。
超杀 207218：出手前给同横排最前神速精灵圣庭之种（三次）；单体 200%；
出手后吸收敌阵两点通灵之魂。英雄技 307217：己阵四项超属性及生命增加 50000，
增伤 25%、减伤 20%；至少四位神速时，极限战斗力最高两位获得圣庭之种。
天命技 927217：灵初被动、免疫气势降低、伤害提升 20%；受伤后降敌阵两点魂（三次）。

已实现：可观测的直接受伤后降低敌阵两点通灵之魂，共三次，含灵盾吸收及致死攻击；
有限次数死亡复生的消耗也作为受伤证据。攻击骨架由引擎负责；天命拥有词条交给
自动装配插件；英雄技属性交给输入 heroes 和引擎已有结算，处理器不重复加成。
未实现：超杀按神速属性选人；英雄技按神速数量与极限战斗力选人；圣庭之种完整
效果（无法生成种子，卡雅阵亡后的回生命还需复活接口及阵亡持有者回调）；
通灵之魂吸收（API 不能读资源余额，也没有原子转移，不能凭空增加两点）；
非直接伤害及受击期间回血抵销的精确伤害判定（毁灭伤害不发受击钩子，ctx 无伤害值）。
假定（待验证）：受击钩子期间没有回血完全抵销生命与灵盾损失；以生命或灵盾减少、
有限次死亡复生消耗判断直接受伤。纯零伤害不消耗限额；灵盾承伤算受到伤害。
"""
SOURCE = "处理器 卡雅 race7218"
RACE_IDS = (7218,)


def register(api):
    # 每个持有者独立观察栈，避免多个卡雅及嵌套受击相互覆盖。
    pending = []

    def on_before_hit(api, ctx):
        me, target = ctx["owner"], ctx["target"]
        if target is None or target.uid != me.uid:
            return
        revive = api.status(me.uid, "死亡复生")
        pending.append((me.hp, me.shield, revive.charges if revive is not None else None))

    def on_after_hit(api, ctx):
        me, target = ctx["owner"], ctx["target"]
        if target is None or target.uid != me.uid or not pending:
            return
        hp, shield, charges = pending.pop()
        revive = api.status(me.uid, "死亡复生")
        remaining = revive.charges if revive is not None else 0
        consumed = charges is not None and remaining is not None and remaining < charges
        if me.hp < hp or me.shield < shield or consumed:
            reduce_soul(api, me)

    api.on("开战", on_start)
    api.on("受击", on_before_hit)
    api.on("受击后", on_after_hit)


def on_start(api, ctx):
    for item in ("超杀按同横排最前神速精灵赋予圣庭之种（三次）",
                 "英雄技按神速数量和极限战斗力赋予圣庭之种",
                 "圣庭之种的免伤、首次出手后连携及卡雅阵亡后恢复生命",
                 "出手后吸收敌阵2点通灵之魂",
                 "非直接伤害及受击期间回血抵销的精确伤害判定"):
        api.unsupported("卡雅：%s 未实现" % item, SOURCE)


def reduce_soul(api, me):
    if api.counter(me.uid, "卡雅受伤降魂") < 3:
        api.add_counter(me.uid, "卡雅受伤降魂", 1, SOURCE)
        api.change_resource(1 - me.team, "通灵之魂", -2, SOURCE)
