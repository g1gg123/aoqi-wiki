"""通灵师通用管理器：按 psychic.parse_psychic 解析出的规则收集通灵之魂、判定触发、执行通灵效果。

设计见 docs/superpowers/specs/2026-10-06-psychic-master-design.md；机制依据见
docs/research/2026-10-02-psychic-mechanics.md。每位通灵师绑定一个 HandlerAPI，与专属处理器同一套接口。

- 触发：阈值型在任一方完整回合结束后、真实魂 ≥ N 时触发（806250 已证实）；周期型在己方完整回合序号
  （含额外回合、通灵回合）为 turns 的倍数时触发，与魂数无关（807202 已证实）。重放模式
  （engine.psychic_external 为真）不自行触发，由重放按战报调用 engine.trigger_psychic。
- 通灵效果在「通灵」时机执行：存活时解除无法回血与[疗愈衰减]并获得灵盾，死亡时改为恢复生命；首次通灵
  永久换成通灵形态技能；立即获得不占常规队列的额外完整回合。消耗全部真实魂由 engine.trigger_psychic 负责。
- 灵盾与恢复的基数：原文「基础生命值上限」与「生命值上限」两种写法实测都按面板生命（伏妖处理器的实测结论），
  没有面板时退回开战生命上限（待验证）。
"""
import math

from .jobs import is_speed
from .status import Status

SOURCE = "通灵技"
# 「无法行动」的近似判定：引擎还没有这一状态，只能按控制类状态名判断（沿用伏妖处理器）
CONTROL_STATUSES = ("无法行动", "灵力枷锁", "眩晕", "冰冻", "封印", "混乱", "睡眠", "石化")
IMPLEMENTED = ("首次死亡", "开战", "回合内出手", "敌方无法行动")


def register(api, psychic):
    """把一位通灵师的规则挂到 api 上。psychic：{"skill_id", "spec", "form"}。"""
    spec = psychic["spec"]
    source = "%s %s" % (SOURCE, psychic.get("skill_id"))
    rules = spec["rules"]

    def on_start(api, ctx):
        for rule in rules:
            if rule["type"] not in IMPLEMENTED or unsupported_part(rule):
                api.unsupported("通灵之魂收集规则「%s」未实现" % rule["type"], source)
            elif rule["type"] == "开战":
                api.change_resource(api.team, "通灵之魂", rule["n"], source)

    def on_first_death(api, ctx):
        target = ctx["target"]
        if target is None or target.team != api.team:
            return
        mark = "通灵首次死亡·%s" % target.uid       # 「每位精灵首次死亡」：同一精灵只计一次
        if api.counter(api.owner_uid, mark) > 0:
            return
        api.add_counter(api.owner_uid, mark, 1, source)
        for rule in rules:
            if rule["type"] == "首次死亡":
                api.change_resource(api.team, "通灵之魂", rule["n"], source)

    def on_turn_end(api, ctx):
        if ctx["event_team"] != api.team:
            return
        actors = [api.unit(uid) for uid in set(api.turn_actors(api.team))]
        for rule in rules:
            if rule["type"] != "回合内出手" or unsupported_part(rule):
                continue
            count = sum(1 for u in actors if _matches(u, rule["filter"]))
            if count == 0:
                continue
            boost = rule.get("boost")
            gain = boost["n"] if boost is not None and count >= boost["count"] else rule["n"]
            api.change_resource(api.team, "通灵之魂", gain, source)

    def on_enemy_struck(api, ctx):
        target = ctx["target"]
        if target is None or target.team == api.team or not _incapacitated(api, target.uid):
            return
        for rule in rules:
            if rule["type"] != "敌方无法行动":
                continue
            first = not api.has_status(target.uid, "已计无法行动")
            if first:
                api.add_status(target.uid, Status("已计无法行动", source, tags=("负面",)), source)
            api.change_resource(api.team, "通灵之魂", rule["first"] if first else rule["later"], source)

    def on_turn_end_after(api, ctx):
        """触发判定放在「完整回合结束后」：同一回合末的收魂（含其他单位的来源）先结算。"""
        engine = api._engine
        if engine.psychic_external:
            return
        trigger = spec["trigger"]
        if trigger["kind"] == "threshold":
            if api.resource(api.team, "通灵之魂") >= trigger["n"]:
                engine.trigger_psychic(api.team, api.owner_uid, source)
        elif trigger["kind"] == "period":
            if ctx["event_team"] != api.team:
                return
            turn = api.turn_number(api.team)
            if turn > 0 and turn % trigger["turns"] == 0:
                engine.trigger_psychic(api.team, api.owner_uid, source)

    def on_psychic(api, ctx):
        actor = ctx["actor"]
        if actor is None or actor.uid != api.owner_uid:
            return
        uid, effect = api.owner_uid, spec["effect"]
        me = api.unit(uid)
        if me.alive:
            for name in effect["clear"]:
                api.remove_status(uid, name, source)
            api.add_shield(uid, math.floor(_base(api, uid) * effect["shield"]["rate"]), source)
        else:
            api.revive(uid, math.floor(_base(api, uid) * effect["revive"]["rate"]), source)
        form = psychic.get("form")
        if form is not None and api.counter(uid, "通灵次数") == 1:   # 首次通灵：永久换成通灵形态技能
            for kind in ("normal", "ultimate"):
                if form.get(kind):
                    api.set_skill(uid, kind, form[kind], source)
        api.grant_extra_turn(api.team, uid, "完整回合后", source)

    api.on("开战", on_start)
    api.on("首次死亡", on_first_death, when_dead=True)
    api.on("完整回合结束", on_turn_end, when_dead=True)
    api.on("完整回合结束后", on_turn_end_after, when_dead=True)
    api.on("受击", on_enemy_struck, when_dead=True)
    api.on("击杀", on_enemy_struck, when_dead=True)
    api.on("通灵", on_psychic, when_dead=True)


def psychic_gaps(desc):
    """通灵技原文 → (规则数据或 None, 未建模说明列表)。输入装配与灵初覆盖统计共用。"""
    from .psychic import parse_psychic
    spec, unmodeled = parse_psychic(desc)
    if spec is None:
        return None, ["通灵技：%s" % desc] if desc else []
    notes = ["通灵技：%s" % text for text in unmodeled]
    for rule in spec["rules"]:
        if rule["type"] not in IMPLEMENTED or unsupported_part(rule):
            notes.append("通灵技：收集规则「%s」未实现" % rule["type"])
    return spec, notes


def unsupported_part(rule):
    """规则里第一期没实现的部分（按灵初梦之队标签筛选、按人数额外加点）。"""
    if rule["type"] == "回合内出手":
        return "tag" in rule["filter"] or "extra_per" in rule
    return False


def _matches(unit, flt):
    if "elements" in flt:
        return unit.element in flt["elements"]
    if "sex" in flt:
        return unit.spec.get("sex") == flt["sex"]
    if "job" in flt:
        return flt["job"] == "神速" and is_speed(unit.spec.get("job"))
    return False


def _incapacitated(api, uid):
    return any(api.has_status(uid, name) for name in CONTROL_STATUSES)


def _base(api, uid):
    """灵盾与恢复的基数：面板生命，没有面板时退回开战生命上限（base_hp 内部处理）。"""
    return api.base_hp(uid)
