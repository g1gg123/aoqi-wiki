"""黑手裁决·龙炎（race6568）。普攻 106568：优先攻击敌阵极限战斗力最高 1 位精灵，200% 攻击伤害。
超杀 206568：出手前获得[瞬杀]（持续 1 次攻击）；优先攻击敌阵极限战斗力最高 1 位精灵，造成 200% 攻击伤害；
出手后获得自身 100% 基础生命值上限的灵盾值、获得[集中·全体]（自身生命值低于生命值上限的 50% 时移除）
（上述所有效果可触发 3 次）。天命技 926567：拥有[灵初被动]；拥有免疫气势降低、[受伤降低·30%]；
进入战斗时获得[力量试炼]与自身 100% 基础生命值上限的灵盾值。

已实现：天命技开战时的灵盾（100% 基础生命值上限）、超杀出手前的[瞬杀]（持续 1 次攻击，最多 3 次；
固伤 3999999 由引擎结算）、[集中·全体]改攻击目标（引擎读取）、超杀出手后「自身生命值不低于 50%」时的灵盾与[集中·全体]
（整体可触发 3 次，生命值低于 50% 时移除[集中·全体]本身）、[力量试炼]状态与前 2 个敌阵完整回合的
累计承伤计数（按引擎伤害事件里的实际伤害累加，折算方式见「假定」）。
未实现：[力量试炼]的达成结算（累计 1000% 倍率后回满血、获得 1 次[力量之王]与 1 次[连携]），
因为「累计 1000% 倍率的攻击伤害」需要引擎按倍率累计，处理器只能按实际伤害折算；
「优先攻击敌阵极限战斗力最高 1 位精灵」的选目标规则（引擎没有极限战力数据）。
[灵初被动]、免疫气势降低、[受伤降低·30%]由词条库插件负责。
假定（待验证）：承伤计数把每次伤害按「实际伤害 ÷ 1000」折算成 100% 倍率的次数（测试面板下 1 次 200% 攻击
= 1000 点实际伤害对应 100%），因此只在该合成面板下与倍率一致；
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
_TRIAL_THRESHOLD = 1000        # [力量试炼]：累计 1000% 倍率的攻击伤害
_TRIAL_TURNS = 2               # 2 个敌阵完整回合结束后结算
_TRIAL_SCALE = 1000.0          # 实际伤害 → 100% 倍率次数的折算（见文件头「假定」）


def register(api):
    api.on("开战", on_start)
    api.on("出手前", on_before_action)
    api.on("出手后", on_after_action)
    api.on("受击后", on_after_struck)
    api.on("完整回合结束", on_turn_end)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("[力量试炼]的达成结算（回血、[力量之王]、[连携]）", "按极限战斗力选目标"):
        api.unsupported("龙炎：%s 未实现" % item, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * _SHIELD_RATE), SOURCE)
    api.add_status(me.uid, Status("力量试炼", SOURCE, params={"threshold": _TRIAL_THRESHOLD},
                                  duration={"unit": "完整回合", "left": _TRIAL_TURNS}), SOURCE)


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
    dealt = _last_damage_to(api, me.uid)
    if dealt > 0:
        api.add_counter(me.uid, "力量试炼承伤", math.floor(dealt / _TRIAL_SCALE), SOURCE)


def on_turn_end(api, ctx):
    """2 个敌阵完整回合结束后[力量试炼]到期；达成结算未实现（见文件头）。"""
    me = ctx["owner"]
    if ctx["event_team"] == me.team or not api.has_status(me.uid, "力量试炼"):
        return
    if api.counter(me.uid, "力量试炼承伤") >= _TRIAL_THRESHOLD:
        api.unsupported("龙炎：[力量试炼]达成结算未实现（累计承伤已达 %d）" % _TRIAL_THRESHOLD, SOURCE)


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
