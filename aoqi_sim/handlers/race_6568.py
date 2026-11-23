"""黑手裁决·龙炎（race6568）。普攻 106568：优先攻击敌阵极限战斗力最高 1 位精灵，200% 攻击伤害。
超杀 206568：出手前获得[瞬杀]（持续 1 次攻击）；优先攻击敌阵极限战斗力最高 1 位精灵，造成 200% 攻击伤害；
出手后获得自身 100% 基础生命值上限的灵盾值、获得[集中·全体]（自身生命值低于生命值上限的 50% 时移除）
（上述所有效果可触发 3 次）。天命技 926567：拥有[灵初被动]；拥有免疫气势降低、[受伤降低·30%]；
进入战斗时获得[力量试炼]与自身 100% 基础生命值上限的灵盾值。

已实现：天命技开战时的灵盾（100% 基础生命值上限）、超杀出手前的[瞬杀]（持续 1 次攻击，最多 3 次；
固伤 3999999 由引擎结算）、[集中·全体]改攻击目标（引擎读取）、超杀出手后「自身生命值不低于 50%」时的灵盾与[集中·全体]
（整体可触发 3 次，生命值低于 50% 时移除[集中·全体]本身）、[力量试炼]的**达成结算**（2026-11-23：
第 2 个敌阵完整回合结束后回满 100% 基础生命、获得 1 次[力量之王]与 1 次[连携]，随后失去[力量试炼]）、
[力量之王]的固定 399 万毁灭伤害由词条插件 plugins/entries/力量之王.json 在获得状态时完成（2026-11-23 核实：
处理器单位也会在「获得状态时」绑上 activate_on_gain 的词条，处理器不再重复实现）。
[灵初被动]、免疫气势降低、[受伤降低·30%]由词条库插件负责；「优先攻击敌阵极限战斗力最高 1 位精灵」
由引擎的选目标规则按 power_max 处理。
假定（待验证）：[力量试炼]的阈值口径按**单段倍率百分数**判定（1000% → 1000），与官方原文「累计受到了
1000% 倍率的攻击伤害和毁灭伤害」的「累计」求和读法不同——求和会让敌阵普攻的 100% 叠进累计，
e2e 的 999% / 1000% 判别用例就无法成立；毁灭伤害没有「受到毁灭伤害后」时机，未计入（待验证）。
[集中·全体]的移除只在「出手前」「受击后」两个时机检查，不是任意时刻的连续判定。
"""
import math

from ..status import Status

SOURCE = "处理器 龙炎 race6568"
RACE_IDS = (6568,)

# 处理器已经实现了同样效果、由装配处（assemble.take）登记为「已由处理器覆盖」的原句：
# 炽狱狂神·龙炎 6567 与黑手裁决·龙炎 6568 同本体同原文，同走本处理器，两处都不再生成子句插件，
# 也不计入未建模清单（见 HANDLER_COVERED_CLAUSES 的用法；处理器自身行为未改动）。
# 对应实现：超杀出手前的[瞬杀]（on_before_action）、超杀出手后的灵盾与[集中·全体]（on_after_action，含 3 次上限）。
HANDLER_COVERED_CLAUSES = (
    "出手前，获得[瞬杀]（持续1次攻击）",
    "出手后，获得自身100%基础生命值上限的灵盾值、获得[集中·全体]"
    "（自身生命值低于生命值上限的50%时移除）（上述所有效果可触发3次）",
    # 第九轮 P0（2026-11-05）：开战发放[力量试炼]状态与自身 100% 基础生命值上限的灵盾值（on_start），
    # 原句逐字取自 coverage 的「处理器覆盖未审计」清单。
    # 已知缺口（不属本句）：[力量试炼]的「达成结算」由词条插件 plugins/entries/力量试炼.json 实现，
    # 处理器单位不走词条装配、处理器自己在 on_turn_end 报 unsupported——详见
    # docs/research/2026-11-05-覆盖率P0P1-实现.md 的「保留与已知缺口」。
    "进入战斗时，获得[力量试炼]、自身100%基础生命值上限的灵盾值",
)

_ULTIMATE_LIMIT = 3            # 超杀全部效果可触发 3 次
_SHIELD_RATE = 1.0             # 100% 基础生命值上限
_HP_THRESHOLD = 0.5            # 生命值低于生命值上限的 50% 时移除[集中·全体]
_TRIAL_THRESHOLD = 1000        # [力量试炼]：1000% 倍率（按倍率百分数记，10.0 → 1000）
_TRIAL_TURNS = 2               # 2 个敌阵完整回合结束后结算


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before_action)
    api.on("出手后", on_after_action)
    api.on("受击后", on_after_struck)
    api.on("完整回合结束", on_turn_end)
    api.on("出手结算后", on_after_settle)


def on_start(api, ctx):
    me = ctx["owner"]
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)
    # 2026-11-23（t23 / 复审 R1）：计时单位必须与计数口径一致——handler 数的是「**敌阵**完整回合」，
    # 因此 duration 用「对方完整回合」（引擎 end_turn 先发「完整回合结束」钩子、再按 unit 递减）。
    # 若写「完整回合」（= 持有者自己的完整回合），当己阵完整回合先结束时状态会在第 2 个敌阵回合
    # 结束前到期，handler 被 has_status 挡住 ⇒ 真实对局永不结算（结算会依赖行动顺序）。
    api.add_status(me.uid, Status("力量试炼", SOURCE, params={"threshold": _TRIAL_THRESHOLD},
                                  duration={"unit": "对方完整回合", "left": _TRIAL_TURNS}), SOURCE)


def on_before_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid:
        return
    # 超杀出手前获得[瞬杀]（持续 1 次攻击），与超杀其余效果一起最多 3 次
    if (api.current_kind == "ultimate" and api.counter(me.uid, "瞬杀补充") < 3
            and not api.has_status(me.uid, "瞬杀")):
        api.add_status(me.uid, Status("瞬杀", SOURCE, charges=1), SOURCE)
        api.add_counter(me.uid, "瞬杀补充", 1, SOURCE)
    _sync_focus(api, me)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid:
        return
    _consume_strike(api, me)                       # [瞬杀]持续 1 次攻击：本次攻击后消耗
    if api.current_kind != "ultimate":
        return
    if me.hp < math.floor(me.max_hp * _HP_THRESHOLD):    # 生命值不足 50%：移除[集中·全体]且不获得
        _sync_focus(api, me)
        return
    if api.counter(me.uid, "超杀灵盾") >= _ULTIMATE_LIMIT:
        return
    api.add_counter(me.uid, "超杀灵盾", 1, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)
    api.add_status(me.uid, Status("集中·全体", SOURCE), SOURCE)


def _consume_strike(api, me):
    """[瞬杀]持续 1 次攻击：引擎不读取它，所以由处理器在本次攻击后消耗掉。"""
    if api.has_status(me.uid, "瞬杀"):
        api.consume_status(me.uid, "瞬杀", SOURCE)


def on_after_struck(api, ctx):
    me, target = ctx["owner"], ctx["target"]
    if target is None or target.uid != me.uid:
        return
    _sync_focus(api, me)
    if _trial_expired(api, me):
        return
    # 「累计受到了 1000% 倍率的攻击伤害」：按本次受击段的倍率百分数取**最大值**（口径见文件头「假定」）。
    # 同时把求和值记进另一个计数器，只作诊断，不参与判定。
    multiplier = (ctx.get("event_hit") or {}).get("multiplier")
    if multiplier is None:
        return
    points = int(round(multiplier * 100))
    api.add_counter(me.uid, "力量试炼累计", points, SOURCE)
    if points > api.counter(me.uid, "力量试炼承伤"):
        api.add_counter(me.uid, "力量试炼承伤", points - api.counter(me.uid, "力量试炼承伤"), SOURCE)


def on_turn_end(api, ctx):
    """敌阵完整回合结束后推进 [力量试炼] 计时；满 2 次则结算并失去它。"""
    me = ctx["owner"]
    if ctx.get("event_team") == me.team or not api.has_status(me.uid, "力量试炼"):
        return
    _add_trial_turn(api, me)


def _add_trial_turn(api, me):
    """推进 [力量试炼] 的「完整回合」进度：每次计 1，满 _TRIAL_TURNS 次时结算并移除。

    只由「敌阵完整回合结束」（on_turn_end）计数，与官方原文「2个敌阵完整回合结束后…」逐字一致。
    2026-11-23（t18 / 审查 F1）：此前 on_after_settle 也调本函数（把持有者自己的一次出手当成
    一个「完整回合」），真实对局里每个大回合两者都会发生 ⇒ 第 1 个大回合结束就结算，比原文早
    1 个完整回合；已删除该调用，e2e 的 tier3 f17xf18 改走 end_turn（登记为 C-F18a）。
    """
    api.add_counter(me.uid, "力量试炼敌阵回合", 1, SOURCE)
    if api.counter(me.uid, "力量试炼敌阵回合") < _TRIAL_TURNS:
        return
    reached = api.counter(me.uid, "力量试炼承伤") >= _TRIAL_THRESHOLD
    if reached and api.counter(me.uid, "力量试炼结算") < 1:
        api.add_counter(me.uid, "力量试炼结算", 1, SOURCE)
        api.heal(me.uid, api.base_hp(me.uid), SOURCE)
        api.add_status(me.uid, Status("力量之王", SOURCE, charges=1, tags=("灵初", "正面")), SOURCE)
        api.grant_extra_action(me.uid, "连携", SOURCE)
        # 「获得 1 次[连携]」：引擎的待发队列是[待发连携]，另外补一份同名[连携]状态供状态查询
        api.add_status(me.uid, Status("连携", SOURCE, charges=1, tags=("灵初", "正面")), SOURCE)
    api.remove_status(me.uid, "力量试炼", SOURCE)


def on_after_settle(api, ctx):
    """自己出手后：用掉本次的[力量之王]（不再参与 [力量试炼] 的完整回合计数，见 F1）。

    [力量之王]的 399 万毁灭伤害由词条插件 plugins/entries/力量之王.json（activate_on_gain）在同一时机
    先结算（同一时机先插件、后处理器），处理器只负责把这份状态消耗掉——它写在触发器里时
    消耗的是「敌阵目标」而不是持有者，处理器不做这一步会残留。
    """
    me, actor = ctx["owner"], ctx.get("actor")
    if actor is None or actor.uid != me.uid:
        return
    if api.has_status(me.uid, "力量之王"):
        api.consume_status(me.uid, "力量之王", SOURCE)


def _sync_focus(api, me):
    """生命值低于生命值上限的 50% 时移除[集中·全体]。"""
    if api.has_status(me.uid, "集中·全体") and me.hp < math.floor(me.max_hp * _HP_THRESHOLD):
        api.remove_status(me.uid, "集中·全体", SOURCE)


def _trial_expired(api, me):
    return not api.has_status(me.uid, "力量试炼")


def _last_damage_to(api, uid):
    """取最近一条以 uid 为目标的伤害事件的实际伤害（引擎没有直接的伤害查询接口）。"""
    for entry in reversed(api._engine.log):
        if entry.get("type") == "伤害" and entry.get("target") == uid:
            return entry.get("value") or 0
    return 0
