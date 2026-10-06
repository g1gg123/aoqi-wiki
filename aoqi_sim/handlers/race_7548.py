"""逆时空·解神神女（race7548）。
普攻 107548：单体 200%；超杀 207548：单体 400%，出手后获得 1 次
死亡复生·50%（可触发 3 次），持有龙尊权能时获得二段连击并吸收敌阵 3 点魂。
天命技 927546：灵初被动、龙尊觉醒、初始 1 次死亡复生·50%；持有权能时
获得隐身 3 大回合、解神掌控，并按极限战斗力与职业选择解神印记目标。

已实现：初始 1 次基础生命上限 50% 复生；超杀额外授予复生最多 3 次；
每次超杀二段连击（连续出手中不叠加交由引擎）。
未实现：龙尊觉醒按极限战力选人；解神印记的
极限战斗力与职业选人；掌控、印记的双向优先攻击及无视集中与隐身；掌控
击杀与印记目标超杀前的死亡复生·100%（引擎同名状态无法保留不同复生比例）；
解神灵力及相关灵力迷惑机制；吸收通灵之魂（API 无资源读取及实际转移量返回，
不能把敌阵减少不足 3 点时仍凭空增加己阵 3 点当作吸收）。
交给子句翻译器部分翻译：进入战斗时，若自身有[龙尊权能]状态，则令自身获得[隐身]（持续3个大回合）与[解神掌控]，令敌阵极限战斗力最高1位神攻或神速精灵（若没有神攻或神速精灵则选择其他职业）获得[解神印记]；
[隐身]状态可以翻译，其余掌控与印记效果仍未建模。
假定（待验证）：开战时持有龙尊权能；可触发 3 次指超杀授予次数，不含初始
复生；相同比例复生次数叠加，基础生命上限由引擎读取，回复向下取整。
灵初被动由词条库插件负责；攻击骨架由技能配置负责。
"""
from ..status import Status

SOURCE = "处理器 解神神女 race7548"
RACE_IDS = (7548,)
TRANSLATE_CLAUSES = ("进入战斗时，若自身有[龙尊权能]状态，则令自身获得[隐身]（持续3个大回合）与[解神掌控]，令敌阵极限战斗力最高1位神攻或神速精灵（若没有神攻或神速精灵则选择其他职业）获得[解神印记]",)


def register(api):
    api.on("开战", on_start)
    api.on("出手后", on_after_action)


def on_start(api, ctx):
    _revive(api, ctx["owner"])
    for item in ("[龙尊觉醒]按极限战力选人",
                 "按极限战斗力与职业选择[解神印记]目标",
                 "[解神掌控]与[解神印记]双向优先攻击及无视集中与隐身",
                 "掌控击杀及印记超杀前授予[死亡复生·100%]与50%复生混合结算",
                 "[解神灵力]及相关[灵力迷惑]机制", "吸收敌阵3点通灵之魂的实际资源转移"):
        api.unsupported("解神神女：%s 未实现" % item, SOURCE)


def _revive(api, owner):
    old = api.status(owner.uid, "死亡复生")
    if old is not None and old.params.get("hp_rate") != 0.5:
        return                                   # 不同比例的复生不合并：混合结算未实现（开战时已记不支持）
    api.add_status(owner.uid, Status("死亡复生", SOURCE, charges=1, tags=("正面",),
                                    params={"hp_rate": 0.5, "base_hp": api.base_hp(owner.uid)}), SOURCE)


def on_after_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid or api.current_kind != "ultimate":
        return
    if api.counter(owner.uid, "超杀复生授予") < 3:
        api.add_counter(owner.uid, "超杀复生授予", 1, SOURCE)
        _revive(api, owner)
    api.grant_extra_action(owner.uid, "二段连击", SOURCE)
