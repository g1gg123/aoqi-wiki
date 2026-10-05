"""[神运]虚构之神·奈非利塔（race5990）。
普攻 100713：复制对手所有增益；超杀 200713：冲天疾风破（无明确倍率）。
天命 925990：免疫、减伤与生命提升；龙尊权能下授予横排首位虚构神力、回收并强化领域。

已实现：初级负面与控制免疫、受伤减少60%、免疫气势降低；有龙尊权能时授予各横排
首位虚构神力，其受到攻击后存活获得面板生命25%的灵盾（无面板时回退开战生命上限）。
未实现：普攻复制增益、超杀具体效果、非直接伤害免疫、生命与生命上限提升100%/160%、
气运防暴与格挡不衰减、三种力、攻击满气势目标不增气势、攻击后按伤害获盾、
累计160万灵盾的回收与三次强化、心化万象与虚构领域、集中全体的条件与冲突规则。
龙尊权能由引擎发放，不重复授予；本技能没有以「拥有」开头的自动词条子句。
实测结论：原文未写「基础」的生命值上限灵盾也按面板生命计算；无面板时回退开战生命上限。
假定（待验证）：横排为slot % 3，首位为存活单位中格子最小者；向下取整。
由于回收未实现，虚构神力受击获盾只是独立子效果，不能模拟完整强化流程。
"""
import math

from ..status import Status

SOURCE = "处理器 奈非利塔 race5990"
RACE_IDS = (5990,)
UNSUPPORTED = (
    "普攻复制对手所有增益", "超杀具体倍率与效果（原文未给数值）", "非直接伤害降为0",
    "生命值与生命上限提升100%，灵初同阵强化至160%", "气运防暴率与格挡率提升不衰减",
    "防暴之力、抵抗之力与强化之力", "攻击满气势目标不增加目标气势",
    "虚构神力攻击后按本次攻击伤害50%获盾", "累计160万灵盾回收与三次强化",
    "心化万象的产生、消耗、150气势及出手后通灵之魂", "虚构领域致命伤害前获盾（全阵4次）",
    "强化领域命中率、破击率与暴击率提升", "集中全体与嘲讽冲突及唯一性规则",
)


def register(api):
    api.on("开战", on_start)
    api.on("受击后", on_hit_end)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in UNSUPPORTED:
        api.unsupported("奈非利塔：%s 未实现" % item, SOURCE)
    api.add_bonus(me.uid, "受伤减少", 0.6, "flat", SOURCE)
    api.add_status(me.uid, Status("奈非利塔状态免疫", SOURCE,
                                 params={"immune_tags": [["初级", "负面"], ["控制"]]}), SOURCE)
    api.add_status(me.uid, Status("免疫气势降低", SOURCE), SOURCE)
    if not api.has_status(me.uid, "龙尊权能"):
        return
    rows = set()
    for u in api.units(team=me.team, alive=True):
        row = u.slot % 3
        if row not in rows:
            rows.add(row)
            api.add_status(u.uid, Status("虚构神力", SOURCE, max_stacks=1, tags=("正面",),
                                         params={"owner": me.uid}), SOURCE)


def on_hit_end(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.team != me.team or not target.alive:
        return
    power = api.status(target.uid, "虚构神力")
    if power is not None and power.params.get("owner") == me.uid:
        # 战报确认不带「基础」二字的灵盾也按面板生命计算；无面板时回退开战生命上限。
        api.add_shield(target.uid, math.floor(api.base_hp(target.uid) * 0.25), SOURCE)
