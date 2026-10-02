"""[神运]天宪王者·秩序（race6228）。
普攻 106228：攻击 1 位精灵，100% 伤害；出手后，获得[连击]。
超杀 206228：攻击 1 位精灵，200% 伤害；出手后，获得[连击]，降低敌阵 3 点通灵之魂，
并令己阵气势未满的精灵获得气势 50 点。
英雄技 306228：属性效果——己阵精灵增加全属性 25000 点、生命 50000 点、伤害提升 25%、
受伤减少 20%；技能效果——己阵精灵死亡后降低敌阵 3 点通灵之魂
（每位精灵仅触发 1 次，全阵可触发 4 次）。
天命技 926228：免疫初级负面效果，受到的反弹伤害降为 0；攻击满气势的目标不会增加目标气势；
免疫无法行动效果，受到的非直接伤害降为 0；拥有 2 次[死亡复生·Ⅰ]（恢复 33% 生命值）。
[连击]：额外出手 1 次（在连续多次出手时无法叠加）。

已实现：普攻、超杀出手后各获得 1 次[连击]（连续多次出手不叠加交给引擎判断）；超杀出手后
降低敌阵 3 点通灵之魂，并令己阵（含自身，气势未满者）获得 50 点气势；英雄技技能效果——
己阵精灵死亡后降低敌阵 3 点通灵之魂，每位死亡精灵仅 1 次、全阵至多 4 次；天命技的
2 次[死亡复生]（复生比例 33%）。
未实现：受到的反弹伤害降为 0（引擎没有反弹伤害）；攻击满气势的目标不增加目标气势
（技能执行处没有攻击结束后的回调，也没有「攻击不加气势」的接口）；受到的非直接伤害降为 0
（非直接伤害尚未建模）；免疫无法行动效果的免控结算（[无法行动]本身未建模，
免疫标签只作用于加状态，见词条库说明）。英雄技属性效果、[灵初被动]与免疫由输入 heroes、
词条库插件及引擎读取负责，处理器不重复实现。
假定（待验证）：[连击]按引擎的额外出手实现，与普攻/超杀各自的「出手后」时机一致；
「令己阵气势未满的精灵获得气势 50 点」取己阵存活单位中气势低于引擎超杀阈值（默认 100）者；
「全属性 25000 点」沿用 initial.hero_bonus 的写法，只加到四项超属性、不加生命；
英雄技的技能效果由带有该英雄技的单位代为结算（处理器无法区分自己是否为英雄技携带者）；
[死亡复生]每次复生 1 次，两次复生按引擎同名状态次数叠加。
"""
from ..status import Status

SOURCE = "处理器 天宪王者·秩序 race6228"
RACE_IDS = (6228,)

_HERO_SKILL_ID = 306228       # 英雄技：死亡降魂由该技能编号识别
_SOUL_COST = 3                # 超杀、英雄技每次降低敌阵 3 点通灵之魂
_SOUL_LIMIT = 4               # 英雄技全阵至多触发 4 次
_VIGOUR_GAIN = 50             # 令己阵气势未满的精灵获得 50 点气势
_REVIVE_RATE = 0.33           # [死亡复生·Ⅰ]：恢复 33% 生命值
_REVIVE_TIMES = 2             # 拥有 2 次[死亡复生·Ⅰ]


def register(api):
    api.on("开战", on_start)
    api.on("出手结算后", on_settled)
    api.on("首次死亡", on_first_death)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("受到的反弹伤害降为0", "攻击满气势的目标不增加目标气势",
                 "受到的非直接伤害降为0", "免疫无法行动效果的免控结算",
                 "英雄技属性效果（增加全属性25000点、生命50000点，伤害提升25%，受伤减少20%）的结算"):
        api.unsupported("天宪王者·秩序：%s 未实现" % item, SOURCE)
    for _ in range(_REVIVE_TIMES):     # 拥有 2 次[死亡复生·Ⅰ]：同名状态次数相加得到 2 次
        api.add_status(me.uid, _revive(api, me), SOURCE)


def on_settled(api, ctx):
    """普攻、超杀「出手后，获得[连击]」与超杀的两项结算：在基础气势结算（超杀清零）之后生效。"""
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind not in ("normal", "ultimate"):
        return
    api.grant_extra_action(me.uid, "连击", SOURCE)
    if api.current_kind != "ultimate":
        return
    api.change_resource(1 - me.team, "通灵之魂", -_SOUL_COST, SOURCE)
    threshold = api.rule("ult_threshold")
    for unit in api.units(team=me.team):
        if unit.vigour < threshold:                      # 气势未满：含自身
            api.change_vigour(unit.uid, _VIGOUR_GAIN, SOURCE)


def on_first_death(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team != me.team or not _carries_hero(api, me):
        return                                           # 只有己阵精灵死亡才降魂，且需携带本英雄技
    if api.counter(me.uid, "英雄技降魂") >= _SOUL_LIMIT:
        return                                           # 全阵至多触发 4 次
    name = "英雄技降魂·%s" % target.uid
    if api.counter(me.uid, name) > 0:
        return                                           # 每位精灵仅触发 1 次
    api.add_counter(me.uid, "英雄技降魂", 1, SOURCE)
    api.add_counter(me.uid, name, 1, SOURCE)
    api.change_resource(1 - me.team, "通灵之魂", -_SOUL_COST, SOURCE)


def _carries_hero(api, me):
    """英雄技的技能效果只在该阵营确实携带本英雄技时结算（开战前由 heroes 输入决定）。"""
    hero = api.hero(me.team)
    return bool(hero) and hero.get("skill_id") == _HERO_SKILL_ID


def _revive(api, me):
    return Status("死亡复生", SOURCE, charges=1, tags=("正面",),
                  params={"hp_rate": _REVIVE_RATE, "base_hp": api.base_hp(me.uid)})
