"""积木：插件可用的最小效果单元。

首版只实现骨架用得到的积木；PLANNED 中的积木可以写进配置并通过加载校验，
运行到时记录「不支持」。「击杀后加属性」= 时机「击杀」+ 积木「属性加成」，不是单独积木。
"""
import math

from .jobs import BASE_JOBS, base_job
from .miracle import MIRACLE_NAMES
from .model import STATS
from .mods import MOD_KEYS, WHEN_KEYS, WHEN_TRUE_KEYS
from .stat import (FALLBACK_KINDS, FALLBACK_NONE, FALLBACK_PARAMS, FALLBACK_REPLACE,
                   FALLBACK_TYPES)
from .status import DURATION_UNITS, TAGS, Status, is_no_action_status


class PluginError(ValueError):
    pass


def _is_immediate_turn(engine):
    """当前这个「完整回合」是不是引擎的**立即额外回合**（通灵立刻出手 / 涤世诏令 / 抢占先机）。

    与 `psychic_runtime._is_immediate_turn` 同一判定（`TurnQueue.extra` 只在从 immediate 队列取回合时置真）：
    「每 N 个己阵完整回合」类计数不把立即回合算进去。这里单独写一份，避免 effects → psychic_runtime 的循环依赖。
    """
    queue = getattr(engine, "queue", None)
    return bool(getattr(queue, "extra", False))


# 面板属性能写的组：四项超属性之外，特殊属性（暴击率等）也按定值加到面板（积木「属性加成」）。
# 特殊属性只有定值加法：面板里的特殊属性是绝对值，比例写法（rate）在判定里读不到。
STAT_GROUPS = {"超物攻": ("超物攻",), "超魔攻": ("超魔攻",), "超物防": ("超物防",), "超魔防": ("超魔防",),
               "双攻": ("超物攻", "超魔攻"), "双防": ("超物防", "超魔防"), "四项": STATS,
               "暴击率": ("暴击率",), "破击率": ("破击率",), "命中率": ("命中率",), "闪避率": ("闪避率",),
               "格挡率": ("格挡率",), "防暴率": ("防暴率",)}
SPECIAL_STATS = ("暴击率", "破击率", "命中率", "闪避率", "格挡率", "防暴率")
IMPLEMENTED = {
    "属性加成": {"stat": "stat", "value": "number", "mode?": "mode", "unique?": "str"},
    "伤害提升": {"value": "number", "zone?": "str"},
    "受伤减少": {"value": "number", "zone?": "str"},
    "最终减伤": {"value": "number"},
    "暴伤提升": {"value": "number"},
    "随机增伤": {"min": "number", "max": "number"},
    "条件修正": {"key": "mod_key", "value": "number", "when?": "when", "unique?": "str", "zone?": "str"},
    "改气势": {"value": "number", "cost?": "cost", "to_full?": "bool"},
    "改阵营资源": {"resource": "str", "value": "number", "side": "side", "set?": "bool",
                "per_target?": "bool",
                # 通用缺口第 3 批（[血冠灵力]）：获得量取本次出手的实际倍率百分数（只读字段，不改伤害）；
                # 持有者属性不是指定神属性时减半；按持有者的大回合额度封顶（cap_name 机制，计数器由大回合重置）
                "value_from_action_multiplier?": "bool", "halve_unless_element?": "str",
                "holder_cap?": "holder_cap"},
    "吸收": {"what": "str", "max": "number"},
    "吸收阵营资源": {"resource": "str", "value?": "number", "value_from_team_count?": "team_count"},
    "按状态种类加阵营资源": {"resource": "str", "side": "side", "tags_all": "string_list",
                         "tags_any": "string_list"},
    "按克制倍率降魂": {"per": "number"},
    "百分比伤害": {"multiplier": "number"},
    "毁灭伤害": {"value?": "number", "rate?": "number", "rate_of_hit?": "number", "value_of_hit?": "bool",
              "value_from_hit?": "hit_multiplier_pct", "split_total?": "bool", "of?": "destroy_of",
              "min_rate_of_hit?": "number", "actor_race?": "race_list", "by_race?": "race_list",
              # allow_dead_source：opt-in，只给「来源阵亡也必须结算」的写法用（[光影轮回之门] 的 100% 支）。
              # enemy_only：opt-in，只认**敌阵**（team != ctx["team"]）的指定本体，镜像战绝不回退到己方单位。
              "allow_dead_source?": "bool", "enemy_only?": "bool"},
    "加状态": {"name": "str", "stacks?": "count", "max_stacks?": "count", "charges?": "count",
              "duration?": "duration", "tags?": "tags", "params?": "dict", "cost?": "cost",
              "upgrade?": "upgrade", "shared?": "count", "slot_boost?": "slot_boost",
              "panel_param?": "panel_param", "record_source?": "bool", "gain_counter?": "str",
              "params_if?": "params_if", "permanent?": "bool", "source_race?": "race_list",
              "params_from_count?": "params_from_count", "stack_duration?": "bool",
              # shared_unit：全阵共享池的扣次单位（缺省按状态自身 duration，旧行为）。写「出手」表示
              # 只由「消耗状态」积木扣次（2026-11-24 M4-5 G2：英雄技 306840 的全阵共享触发次数）。
              "shared_unit?": "str"},
    "移除状态": {"name": "str", "prefix?": "bool", "charges?": "count", "value?": "number",
               "from_owner?": "bool"},
    "按顺序移除状态": {"options": "status_options"},
    "有状态时": {"name": "str", "effects": "effects"},
    # 「（若<条件>，则…）」的通用积木：条件成立时才执行 effects（[焚烬封魔]按本次是否封顶结算）
    "条件执行": {"if": "condition", "effects": "effects", "otherwise?": "effects"},
    # 嵌套积木换一个目标选择器执行（第 4 批 G3：解神灵力同一触发器里扣敌阵通灵之魂，
    # 再把[灵力迷惑]发给「敌阵下1位出手」——两个动作的对象不同）
    "对选择器执行": {"selector": "str", "effects": "effects"},
    "清空灵盾": {},
    "移除格挡之力": {"value": "count", "cap_name?": "str"},
    "移除阵营资源": {"resource": "str", "value": "count", "cap_name?": "str"},
    "改灵盾": {"to": "count"},
    "强化倍率": {"from": "multiplier_rate", "add_rate?": "number", "counter?": "str"},
    "倍率封顶": {"cap": "number", "counter?": "str"},
    # chance_if：「若<条件>，则强化至N%」（修诺 7700 天命「若击杀目标，则强化至100%」），
    # 条件成立时把本次概率换成强化后的值
    "概率执行": {"chance": "number", "effects": "effects", "otherwise?": "effects",
             "chance_if?": "dict"},
    "结算危机信号": {},
    "独立计时触发": {"name": "str", "turns": "count", "effects": "effects", "selector?": "str",
                "fire_at?": "count_list", "if?": "dict"},
    "加灵盾": {"value?": "number", "base_hp_rate?": "number", "base?": "str",
             "value_from_hit?": "hit_multiplier_pct", "split_total?": "bool",
             "target_block_power?": "number",
             # 2026-11-23（规格 §3.2）：按「献祭至多比例生命」的实际献祭量 × 倍数取盾（[爆浆魔能]的 3 倍）
             "value_from_sacrifice?": "number"},
    "重新触发状态获得": {"name": "str"},
    "加单位标签": {"tag": "str"},
    "增加强化之力上限": {"value": "count"},
    "回血": {"value?": "number", "base_hp_rate?": "number", "base_hp_rate_by_target_hp?": "hp_rate_map",
             "base?": "str", "revive?": "bool",
             # by_race：按指定本体（raceId）的**存活**单位定位治疗基准与接收者；
             # enemy_only：只认对方阵营（「敌阵修诺」），镜像战不误奶己方同种族单位。
             "by_race?": "race_list", "enemy_only?": "bool"},
    # 「衰减状态参数」：按己阵完整回合数逐步削弱某个状态参数（[受伤降低·60%] 每 5 个己阵完整回合衰减 20%，
    # 最低 20%）。计数存在该状态实例自己的 params 里，状态到期/被驱散即随状态消失，不需要额外插件。
    # source：只衰减**指定来源**的状态实例（7720 天命只削弱自己挂的那份[受伤降低]，
    # 不误伤别处给的同类词条）；不写时沿用旧口径（对同名全部实例生效）。
    "衰减状态参数": {"name": "str", "param_key?": "str", "step": "number", "min": "number",
                "every_turns?": "count", "source?": "str"},
    "额外出手": {"kind": "extra_kind", "times?": "count"},
    "额外回合": {"when": "turn_when"},
    "改计数": {"name": "str", "value": "number", "cap?": "number", "set?": "bool",
             "value_from_hit?": "hit_value", "panel_value?": "panel_param",
             "value_from_shield_loss?": "bool",
             "value_from_destroy?": "bool",
             # 2026-12-04（H3b 闭环）：「受到毁灭伤害」事件里按本次毁灭的**技能倍率百分数**累加，
             # 与 value_from_destroy（延到下一次受击后、按实际伤害/双攻折算）互不影响。
             "value_from_destroy_event?": "bool",
             # unique_actor：只对「不同行动者」各计一次（同一 (阵营, 计数名, 行动者) 只加一次）。
             # 2026-11-24 M4-5 G3：英雄技 307602「己阵累计4位不同精灵释放超杀」。
             "unique_actor?": "bool"},
    "累计伤害触发": {"counter": "str", "threshold": "count", "max_triggers": "count",
                    "effects": "effects", "reset_excess?": "bool", "damage?": "damage_note"},
    "分配状态": {"name": "str", "count": "count", "charges?": "count", "duration?": "duration",
              "tags?": "tags", "params?": "dict", "cost?": "cost"},
    "复制状态汇总": {"names": "string_list", "caps": "number_map"},
    "借出暴击率": {"max": "number"},
    "献祭生命": {"value": "number"},
    "献祭生命为灵盾": {"from_status": "str", "to_status": "str"},
    "按数量加状态": {"name": "str", "tags?": "tags", "params?": "dict", "duration?": "duration",
                "count_status?": "str", "count_no_action?": "side", "side?": "side", "cap?": "count",
                "count_enemy_pending?": "bool", "permanent?": "bool", "cost?": "cost"},
    "创建回合资源": {"resource": "str", "value": "number", "turns": "count"},
    "付费后执行": {"kind": "str", "value": "count", "effects": "effects"},
    "随机选择执行": {"selector": "str", "effects": "effects", "chance?": "number"},
    "转移同横排灵盾": {},
    "触发天权圣令": {},
    "结算气势之种": {},
    "结算灵盾之种": {},
    "无操作": {"note": "str"},
    "生命上限提升": {"rate": "number"},
    "消耗状态": {"name": "str", "n?": "count", "on?": "str"},
    "结算欣欣蒸荣": {"target?": "reward_target", "name?": "str"},
    "变为克制属性": {"of?": "str", "duration?": "str"},
    "变为被克制属性": {"by?": "str", "duration?": "duration"},
    "变为己阵最高战力神攻属性": {},
    "减层": {"name": "str", "on?": "str"},
    # 通灵控制：[命运渺远]（阻止通灵，带解除计数）/ [命运骤临]（立刻通灵），两者相抵
    "通灵控制状态": {"name": "psychic_control", "turns?": "count", "turns_step?": "number",
                "turns_min?": "number", "stage?": "str"},
    "加力量": {"kind": "str", "value": "number"},
    "按阵营资源减少": {"resource": "str", "side": "side", "from?": "side"},
    # ---- 第 2 批 C2 ----
    "按次数触发": {"name": "str", "count": "count", "effects": "effects", "max_triggers?": "count",
               "per_target?": "bool"},
    "每种属性本回合一次": {"name": "str", "element": "str", "effects": "effects"},
    "清回合标记": {"prefix": "str"},
    "消耗计数并吸收": {"name": "str", "per": "number", "resource?": "str", "side?": "side"},
    "按攻击递减": {"name": "str", "value": "number"},
    "按条件改属性": {"scope": "str", "of?": "destroy_of", "duration?": "str", "unless_restrained?": "bool"},
    "按计数改状态": {"name": "str", "counter": "str", "factor": "number", "param_key?": "str",
                "tags?": "tags", "duration?": "duration", "max_stacks?": "count"},
    "按持有份数毁灭": {"name": "str", "factor": "number", "times?": "count"},
    # 「超杀的攻击伤害倍率永久提升N%」（炎龙侠 7004 天命）：该单位该类技能的每段倍率永久加上 value（按倍率小数记）
    "提升技能倍率": {"kind": "skill_kind", "value": "number"},
    # ---- 第 4 批：灵初奇迹五王（aoqi_sim/miracle.py）----
    # 开战持有自己的专属奇迹（词条「X之奇迹」）；[灵初·奇迹共缔]把专属奇迹共享给己阵其他五王
    "奇迹持有": {"miracle": "str"},
    "奇迹共缔": {},
    # 永久改属性（灵初奇迹团队在英雄技 307266 下变为神无极）
    "改属性": {"element": "str"},
    # ---- 第 5 批：最后五只（规格第二、三节）----
    # 开战创建伴生单位：克隆体（复制 source 选择器选中的敌方精灵的技能与天命）或异灵（复制持有者的异灵模板）
    "创建伴生": {"kind": "str", "source?": "str", "virtual_contract?": "dict"},
    # 「变身为某单位」：持有者保留生命与面板，技能换成 source 选择器选中的单位的；until 为「大回合」或「出手」
    "变身": {"source": "str", "until?": "str"},
    # [异灵超杀]：消耗持有者的 1 次[异灵超杀]，令其异灵立刻超杀 1 次
    "异灵超杀": {},
    # ---- 2026-11-23 · 20261120 批次（规格 §3.1 E1–E7）----
    # E1 按本次「通灵」的实际消耗量分档：**所有**满足 min <= 实际消耗 的档各执行一次（顺序 = 声明顺序），
    #    不是「取最高档」。amount 省略时取事件消耗量（ctx.psychic_consumed）。
    "按消耗分档": {"tiers": "consumption_tiers", "amount?": "str"},
    # E2 给持有者挂「下 1 次出手改写」：skill = 攻击骨架（沿用[强化出手]的 params.skill 结构），
    #    pre = 出手前要授予的状态与参数。一次性、无目标时不消耗（沿用[强化出手]的既有口径）。
    "下一次出手强化": {"skill": "dict", "pre?": "dict"},
    # E3 数己阵空位 free，创建 min(free, n) 个克隆；free == 0 时执行 fallback
    "按空位数创建伴生": {"kind": "str", "n": "count", "source?": "str", "fallback?": "effects"},
    # E4 献祭自身至多 max_rate × 基础生命值上限的生命（保留 ≥1），产出实际献祭量 s 供后续积木引用
    "献祭至多比例生命": {"max_rate": "number"},
    # E5 累计「属性克制倍率之和」达阈值后执行 effects（500% → 5.0）
    "累计克制触发": {"counter": "str", "threshold": "number", "max_triggers": "count",
                "effects": "effects", "per_round?": "bool", "amount?": "number"},
    # E6 令 selector（默认「目标身后1位精灵」）受到 rate × 攻击方双攻最大值（或 value）的溅射伤害；
    #    伤害类型「溅射」，不参与格挡与暴击
    "溅射伤害": {"rate?": "number", "value?": "number", "selector?": "str"},
    # E7 「前N个大回合／每N个己阵完整回合」的通用计时器（兜底；能用「独立计时触发」时优先用它）
    "按战斗时间结算": {"every": "count", "turns": "count", "effects": "effects", "side?": "side"},
}
NEEDS_TARGET = {"属性加成", "伤害提升", "受伤减少", "最终减伤", "暴伤提升", "随机增伤", "条件修正", "改气势", "百分比伤害",
                "加状态", "移除状态", "加灵盾", "回血", "额外出手", "额外回合", "改计数", "毁灭伤害", "生命上限提升",
                "消耗状态", "变为克制属性", "变为被克制属性", "变为己阵最高战力神攻属性", "减层", "吸收",
                "重新触发状态获得", "加单位标签", "增加强化之力上限"}
NEEDS_TARGET.add("累计伤害触发")
NEEDS_TARGET.update(("奇迹持有", "奇迹共缔", "改属性"))
NEEDS_TARGET.update(("创建伴生", "变身", "异灵超杀"))
# 2026-11-23 · 20261120 批次：需要目标（target 一般写「自身」）的新积木。
# 「溅射伤害」自己解析目标、「按战斗时间结算」不需要目标，故不入这张表。
NEEDS_TARGET.update(("按消耗分档", "下一次出手强化", "按空位数创建伴生",
                     "献祭至多比例生命", "累计克制触发"))
NEEDS_TARGET.update(("分配状态", "复制状态汇总", "创建回合资源", "付费后执行", "随机选择执行",
                     "转移同横排灵盾", "触发天权圣令", "献祭生命", "移除格挡之力", "改灵盾",
                     "强化倍率", "结算危机信号", "清空灵盾", "独立计时触发", "通灵控制状态",
                     "加力量", "按顺序移除状态", "按数量加状态", "条件执行",
                     # 第 2 批 C2
                     "按次数触发", "每种属性本回合一次", "消耗计数并吸收", "按攻击递减",
                     "按条件改属性", "按计数改状态", "按持有份数毁灭",
                     # 第 3 批 D1
                     "提升技能倍率"))
PLANNED = ("固定伤害",)
EXTRA_KINDS = ("连击", "二段连击", "连携", "连续出手", "跟随出手", "随从超杀")
TURN_WHEN = ("大回合初", "完整回合后", "大回合末")


def _is_ref(v):
    return isinstance(v, str) and v.startswith("$")


def _unit_of_race(engine, race_ids, team, allow_dead=False, enemy_only=False):
    """按本体 raceId 找伤害/治疗来源：优先对方阵营（「敌阵灵初X」），其次任意阵营的存活单位。

    allow_dead=True 是 **opt-in**（只有积木写了 allow_dead_source 才传）：没有存活候选时允许退到
    已阵亡的同一本体单位。
    enemy_only=True 是 **opt-in**：只从对方阵营（unit.team != team）里找，镜像战中敌阵该本体阵亡时
    绝不错误回退到己方存活的同种族单位（[光影轮回之门] 镜像战修复）。
    """
    from .plugins import _race_ids
    wanted = set(race_ids)
    ordered = [unit for unit in sorted(engine.units.values(), key=lambda u: (u.slot, u.uid))
               if (_race_ids(unit) & wanted) and (not enemy_only or unit.team != team)]
    candidates = [unit for unit in ordered if unit.alive]
    if not candidates and allow_dead:
        candidates = ordered
    return next((unit for unit in candidates if unit.team != team), None) or (
        candidates[0] if candidates else None)


def _scope_unit(engine, unit, scope, of="双攻"):
    """「按条件改属性」的选人：返回属性要被自身克制的那个敌方单位（没有合适的返回 None）。

    scope=「克制敌阵存活极限战斗力最低1位的属性」：取敌阵存活（有属性）单位里极限战斗力最低的 1 位
    （同值按格子、uid 升序），之后由调用方把自身变为能克制它的属性（待验证）。
    """
    candidates = []
    for other in engine.units.values():
        if other.team == unit.team or not other.alive or other.element is None:
            continue
        power = other.spec.get("power_max")
        if not isinstance(power, (int, float)) or isinstance(power, bool):
            power = 0
        candidates.append((power, other.slot, other.uid, other))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[:3])
    return candidates[0][3]


def _check_refs(v, declared, where):
    """积木中任意位置的「$参数名」都必须是插件声明过的参数。"""
    if _is_ref(v):
        if v[1:] not in declared:
            raise PluginError("%s：引用了未声明的参数 %s" % (where, v[1:]))
    elif isinstance(v, dict):
        for k, x in v.items():
            _check_refs(x, declared, "%s.%s" % (where, k))
    elif isinstance(v, list):
        for n, x in enumerate(v):
            _check_refs(x, declared, "%s[%d]" % (where, n))


def _consume_targets(effect, targets, ctx):
    """`消耗状态` / `减层` 的目标解析：支持可选参数 `on: "owner"`。

    这两个积木默认按触发器的 `target` 结算是历史行为——当触发器写的是「敌阵…」或队友时，
    扣掉的是**被选中的敌方/队友**身上的同名状态，而不是持有者自己的那一份，导致
    「每层只能用一次」的词条（[裂空炎狱]/[终暗之力]/[力量之王]/[回春仙丹]）被无限重触发
    （Phase 2 实证：9416101 的 0:1426 第 1 大回合把 [裂空炎狱] 连打 7 次，真机只 1 次）。
    写 `"on": "owner"` 时改为结算**效果持有者自身**；省略时完全保持原行为。
    """
    if effect.get("on") != "owner":
        return targets
    owner = ctx.get("owner")
    uid = getattr(owner, "uid", None)
    if uid is None:
        return targets
    return [uid]

def validate_effect(d, where, declared=()):
    if not isinstance(d, dict) or "effect" not in d:
        raise PluginError("%s 缺少 effect" % where)
    name = d["effect"]
    if not isinstance(name, str):
        raise PluginError("%s：effect 应为字符串" % where)
    if name in PLANNED:
        return dict(d)
    spec = IMPLEMENTED.get(name)
    if spec is None:
        raise PluginError("%s：未知积木 %s" % (where, name))
    allowed = {k.rstrip("?") for k in spec} | {"effect", "value_from_counter"}
    extra = sorted(set(d) - allowed)
    if extra:
        raise PluginError("%s：积木 %s 不支持字段 %s" % (where, name, "、".join(extra)))
    _check_refs(d, declared, where)
    for key, kind in spec.items():
        optional, key = key.endswith("?"), key.rstrip("?")
        if key not in d:
            if optional:
                continue
            raise PluginError("%s：积木 %s 缺少 %s" % (where, name, key))
        if not _is_ref(d[key]):
            _check_value(d[key], kind, "%s.%s" % (where, key))
    if name == "累计伤害触发":
        d = dict(d)
        d["effects"] = [validate_effect(item, "%s.effects[%d]" % (where, index), declared)
                         for index, item in enumerate(d["effects"])]
    if name in ("消耗状态", "减层") and d.get("on") not in (None, "owner"):
        raise PluginError("%s：积木 %s 的 on 只支持 \"owner\"" % (where, name))
    if name in ("付费后执行", "随机选择执行", "有状态时", "概率执行", "条件执行", "对选择器执行",
                "累计克制触发", "按战斗时间结算"):
        d = dict(d)
        d["effects"] = [validate_effect(item, "%s.effects[%d]" % (where, index), declared)
                         for index, item in enumerate(d["effects"])]
        if "otherwise" in d:
            d["otherwise"] = [validate_effect(item, "%s.otherwise[%d]" % (where, index), declared)
                              for index, item in enumerate(d["otherwise"])]
    if name == "按消耗分档":
        d = dict(d)
        d["tiers"] = [dict(tier, effects=[validate_effect(item, "%s.tiers[%d].effects[%d]"
                                                          % (where, index, n), declared)
                                          for n, item in enumerate(tier["effects"])])
                      for index, tier in enumerate(d["tiers"])]
    if name == "按空位数创建伴生" and "fallback" in d:
        d = dict(d)
        d["fallback"] = [validate_effect(item, "%s.fallback[%d]" % (where, index), declared)
                         for index, item in enumerate(d["fallback"])]
    if name == "下一次出手强化":
        from .plugins import is_registered_selector  # noqa: F401  (保持与其它积木一致的延迟导入)
        skill = d["skill"]
        unknown = sorted(set(skill) - {"count", "target_rule", "multiplier", "split_total",
                                       "rest_multiplier", "phrase", "damage_word"})
        if unknown:
            raise PluginError("%s：下一次出手强化的 skill 不支持字段 %s"
                              % (where, "、".join(unknown)))
        pre = d.get("pre")
        if pre is not None and not (
                isinstance(pre, dict) and isinstance(pre.get("name"), str) and pre["name"]
                and set(pre) <= {"name", "params", "duration", "stacks", "charges"}
                and (pre.get("params") is None or isinstance(pre.get("params"), dict))):
            raise PluginError("%s：下一次出手强化的 pre 应为 {name: 状态名, params?: 对象}" % where)
    if name == "溅射伤害" and "selector" in d:
        from .plugins import is_registered_selector
        if not is_registered_selector(d["selector"]):
            raise PluginError("%s：溅射伤害的 selector 未知选择器 %r" % (where, d["selector"]))
    if name == "溅射伤害" and ("rate" in d) == ("value" in d):
        raise PluginError("%s：溅射伤害的 rate 与 value 只能写一个" % where)
    if name == "按空位数创建伴生" and "source" in d:
        from .plugins import is_registered_selector
        if d["source"] is not None and not is_registered_selector(d["source"]):
            raise PluginError("%s：按空位数创建伴生的 source 未知选择器 %r" % (where, d["source"]))
    if name == "按消耗分档" and d.get("amount", "event") != "event":
        raise PluginError("%s：按消耗分档的 amount 只支持 event（本次通灵的实际消耗量）" % where)
    if name == "累计克制触发":
        if not (isinstance(d.get("counter"), str) and d["counter"]):
            raise PluginError("%s：累计克制触发的 counter 应为非空计数名" % where)
        if not (isinstance(d.get("threshold"), (int, float)) and not isinstance(d["threshold"], bool)
                and d["threshold"] > 0):
            raise PluginError("%s：累计克制触发的 threshold 应为正数（按倍率小数，400%% → 4.0）" % where)
    if name == "对选择器执行":
        # 嵌套积木的目标换成指定选择器；选择器必须在注册表里（与随机选择执行同一校验）
        from .plugins import is_registered_selector
        if not is_registered_selector(d["selector"]):
            raise PluginError("%s：对选择器执行的 selector 未知选择器 %r" % (where, d["selector"]))
    if name == "复制状态汇总":
        if (not isinstance(d.get("names"), list) or not d["names"]
                or not all(isinstance(item, str) and item for item in d["names"])):
            raise PluginError("%s：复制状态汇总的 names 应为状态名列表" % where)
        if (not isinstance(d.get("caps"), dict)
                or not all(isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
                           and v >= 0 for k, v in d["caps"].items())):
            raise PluginError("%s：复制状态汇总的 caps 应为非负上限映射" % where)
    if name == "付费后执行" and d.get("kind") not in ("强化之力", "抵抗之力"):
        raise PluginError("%s：付费后执行的 kind 无效" % where)
    if name == "随机选择执行":
        if not isinstance(d.get("selector"), str):
            raise PluginError("%s：随机选择执行的 selector 应为字符串" % where)
        if "chance" in d and not _is_ref(d["chance"]) and not 0 < d["chance"] <= 1:
            raise PluginError("%s：随机选择执行的 chance 应为 0 到 1 之间的比例" % where)
        # 延迟导入以避开 plugins 对效果校验器的模块级依赖。
        from .plugins import is_registered_selector
        if not is_registered_selector(d["selector"]):
            raise PluginError("%s：随机选择执行的 selector 未知选择器 %r" % (where, d["selector"]))
    if name == "变身" and d.get("until", "大回合") not in ("大回合", "出手"):
        raise PluginError("%s：变身的 until 应为 大回合 或 出手" % where)
    if name in ("变身", "创建伴生") and "source" in d and d["source"] is not None:
        # 延迟导入以避开 plugins 对效果校验器的模块级依赖。
        from .plugins import is_registered_selector
        if not is_registered_selector(d["source"]):
            raise PluginError("%s：%s 的 source 未知选择器 %r" % (where, name, d["source"]))
    if name == "回血" and sum(key in d for key in ("value", "base_hp_rate", "base_hp_rate_by_target_hp")) != 1:
        raise PluginError("%s：回血必须且只能填写 value、base_hp_rate 或 base_hp_rate_by_target_hp" % where)
    if name == "回血" and "by_race" in d and "base_hp_rate" not in d:
        # by_race 结算的是「healee 自身基础生命值上限 × 比例」，必须同时给出比例；
        # 定值（value）与按目标生命比例分档（base_hp_rate_by_target_hp）不走这条通道。
        raise PluginError("%s：回血的 by_race 需要与 base_hp_rate 同写" % where)
    if name == "衰减状态参数":
        every = d.get("every_turns", 1)
        if d["step"] <= 0:
            raise PluginError("%s：衰减状态参数的 step 应为正数" % where)
        if d["min"] < 0:
            raise PluginError("%s：衰减状态参数的 min 不能为负" % where)
        if not (isinstance(every, int) and not isinstance(every, bool) and every >= 1):
            raise PluginError("%s：衰减状态参数的 every_turns 应为正整数" % where)
    if name == "加灵盾" and sum(key in d for key in ("value", "base_hp_rate", "value_from_hit",
                                                     "target_block_power",
                                                     "value_from_sacrifice")) != 1:
        raise PluginError("%s：value、base_hp_rate、value_from_hit、target_block_power 与 "
                          "value_from_sacrifice 只能写一个" % where)
    if name == "加灵盾" and "target_block_power" in d and not _is_ref(d["target_block_power"]) \
            and d["target_block_power"] <= 0:
        raise PluginError("%s：target_block_power 应为正数" % where)
    if name == "加状态" and "gain_counter" in d and not (isinstance(d["gain_counter"], str) and d["gain_counter"]):
        raise PluginError("%s：gain_counter 应为非空字符串" % where)
    if name == "加状态" and "params_if" in d:
        # 「（若<条件>，则强化至N%）」这类条件改参数：按顺序取第一个成立的条件覆盖参数
        items = d["params_if"]
        if not (isinstance(items, list) and items and all(
                isinstance(item, dict) and set(item) == {"if", "params"}
                and isinstance(item["if"], dict) and item["if"]
                and isinstance(item["params"], dict) and item["params"]
                for item in items)):
            raise PluginError("%s：加状态的 params_if 应为 [{if: 条件, params: 参数}]" % where)
        from .plugins import CONDITIONS
        for item in items:
            unknown = sorted(set(item["if"]) - set(CONDITIONS))
            if unknown:
                raise PluginError("%s：params_if 有未知条件 %s" % (where, "、".join(unknown)))
    if name == "加状态" and "params_from_count" in d:
        # 「持续x个敌阵完整回合；x=己阵拥有[免疫之力]的精灵数量」（影月幽华 6989 超杀）：
        # 发放时按阵营里存活且持有指定状态的数量填写参数，数量为 0 时不发放
        spec = d["params_from_count"]
        if not (isinstance(spec, dict) and set(spec) == {"status", "field", "side"}
                and isinstance(spec.get("status"), str) and spec["status"]
                and isinstance(spec.get("field"), str) and spec["field"]
                and spec.get("side") in ("己阵", "敌阵")):
            raise PluginError("%s：params_from_count 应为 {status: 状态名, field: 参数名, side: 己阵/敌阵}" % where)
    if name == "独立计时触发" and "if" in d:
        # 「（若<条件>，则…）」：条件不成立时只倒计时、不结算 effects（[龙威断业]、[影月幽华]）
        if not isinstance(d["if"], dict):
            raise PluginError("%s：独立计时触发的 if 应为对象" % where)
        from .plugins import CONDITIONS
        unknown = sorted(set(d["if"]) - set(CONDITIONS))
        if unknown:
            raise PluginError("%s：独立计时触发的 if 有未知条件 %s" % (where, "、".join(unknown)))
    if name == "改计数" and "value_from_shield_loss" in d and d["value_from_shield_loss"] is not True:
        raise PluginError("%s：改计数的 value_from_shield_loss 只能写 true（按本次减少的灵盾值累加）" % where)
    if name == "改计数" and "value_from_destroy_event" in d and d["value_from_destroy_event"] is not True:
        raise PluginError("%s：改计数的 value_from_destroy_event 只能写 true（按本次毁灭伤害的技能倍率百分数累加）" % where)
    if name == "移除状态" and "from_owner" in d and d["from_owner"] is not True:
        raise PluginError("%s：移除状态的 from_owner 只能写 true（只移除效果来源发放的那几份）" % where)
    if name == "按数量加状态":
        if sum(key in d for key in ("count_status", "count_no_action")) != 1 and not d.get(
                "count_enemy_pending"):
            raise PluginError("%s：按数量加状态必须且只能填写 count_status、count_no_action "
                              "或 count_enemy_pending" % where)
        if sum(key in d for key in ("count_status", "count_no_action")) > 1:
            raise PluginError("%s：按数量加状态只能写一个计数来源" % where)
        if "count_status" in d and not (isinstance(d["count_status"], str) and d["count_status"]):
            raise PluginError("%s：按数量加状态的 count_status 应为非空状态名" % where)
        if d.get("count_enemy_pending") is not True:
            if "count_enemy_pending" in d:
                raise PluginError("%s：count_enemy_pending 只能写 true" % where)
        if "permanent" in d and d["permanent"] is not True:
            raise PluginError("%s：加状态、按数量加状态的 permanent 只能写 true" % where)
    if name == "按数量加状态" and sum(
            key in d for key in ("count_status", "count_no_action")) == 0 \
            and not d.get("count_enemy_pending"):
        raise PluginError("%s：按数量加状态需要 count_status、count_no_action 或 count_enemy_pending" % where)
    if name == "献祭生命为灵盾" and not all(
            isinstance(d.get(key), str) and d[key] for key in ("from_status", "to_status")):
        raise PluginError("%s：献祭生命为灵盾的 from_status 与 to_status 应为非空状态名" % where)
    if name == "按次数触发":
        if "per_target" in d and d["per_target"] is not True:
            raise PluginError("%s：按次数触发的 per_target 只能写 true" % where)
    if name == "每种属性本回合一次" and d["element"] not in ("actor", "target", "owner"):
        raise PluginError("%s：每种属性本回合一次的 element 只支持 actor、target 或 owner" % where)
    if name == "清回合标记" and not (isinstance(d["prefix"], str) and d["prefix"]):
        raise PluginError("%s：清回合标记的 prefix 应为非空计数名前缀" % where)
    if name == "消耗计数并吸收":
        if d.get("side", "敌阵") not in ("己阵", "敌阵"):
            raise PluginError("%s：消耗计数并吸收的 side 应为己阵或敌阵" % where)
        if not _is_ref(d["per"]) and d["per"] <= 0:
            raise PluginError("%s：消耗计数并吸收的 per 应为正数" % where)
    if name == "按攻击递减" and not _is_ref(d["value"]) and d["value"] <= 0:
        raise PluginError("%s：按攻击递减的 value 应为正数" % where)
    if name == "按计数改状态":
        if d.get("param_key") not in (None, "value", "rate"):
            raise PluginError("%s：按计数改状态只支持 params.value 与 params.rate" % where)
    if name == "按条件改属性":
        if d["scope"] not in ("克制敌阵存活极限战斗力最低1位的属性",):
            raise PluginError("%s：按条件改属性的 scope 无效" % where)
        if d.get("of", "双攻") not in ("双攻", "双防"):
            raise PluginError("%s：按条件改属性的 of 只支持双攻或双防" % where)
        if d.get("duration", "出手") not in ("出手", "大回合"):
            raise PluginError("%s：按条件改属性的 duration 只支持出手或大回合" % where)
    if "min_rate_of_hit" in d and (not _is_ref(d["min_rate_of_hit"]) and d["min_rate_of_hit"] <= 0):
        raise PluginError("%s：min_rate_of_hit 应为正数" % where)
    if name in ("按次数触发", "每种属性本回合一次"):
        d = dict(d)
        d["effects"] = [validate_effect(item, "%s.effects[%d]" % (where, index), declared)
                        for index, item in enumerate(d["effects"])]
    if name == "有状态时" and not (isinstance(d.get("name"), str) and d["name"]):
        raise PluginError("%s：有状态时的 name 应为状态名" % where)
    if name == "条件执行":
        # 「（若<条件>，则…）」：条件键与触发器的 if 同一套（延迟导入避免循环依赖）
        if not isinstance(d.get("if"), dict) or not d["if"]:
            raise PluginError("%s：条件执行的 if 应为非空条件对象" % where)
        from .plugins import CONDITIONS
        unknown = sorted(set(d["if"]) - set(CONDITIONS))
        if unknown:
            raise PluginError("%s：条件执行有未知条件 %s" % (where, "、".join(unknown)))
    if name == "结算欣欣蒸荣" and "name" in d and not (isinstance(d["name"], str) and d["name"]):
        raise PluginError("%s：结算欣欣蒸荣的 name 应为状态名" % where)
    if name == "移除状态" and "prefix" in d and d["prefix"] is not True:
        raise PluginError("%s：移除状态的 prefix 只能写 true（按名称前缀移除整类状态）" % where)
    if name == "按顺序移除状态":
        options = d.get("options")
        if not (isinstance(options, list) and options and all(
                isinstance(item, dict) and set(item) <= {"name", "value"}
                and isinstance(item.get("name"), str) and item["name"]
                and ("value" not in item or (isinstance(item["value"], (int, float))
                                             and not isinstance(item["value"], bool)))
                for item in options)):
            raise PluginError("%s：按顺序移除状态的 options 应为 [{name, value?}, …]" % where)
    if name == "通灵控制状态":
        # 延迟导入以避开 plugins/psychic_runtime 对效果校验器的模块级依赖。
        from .psychic_runtime import CONTROL_STATUSES
        if d["name"] not in CONTROL_STATUSES:
            raise PluginError("%s：通灵控制状态的 name 应为 %s 之一"
                              % (where, "、".join(CONTROL_STATUSES)))
        if d["name"] == "命运渺远" and "turns" not in d:
            raise PluginError("%s：[命运渺远]必须写解除计数的初始回合数 turns" % where)
        if ("turns_step" in d or "turns_min" in d) and "stage" not in d:
            raise PluginError("%s：turns_step/turns_min 只能与 stage（递减用的计数名）一起写" % where)
        if "stage" in d and not (isinstance(d["stage"], str) and d["stage"]):
            raise PluginError("%s：通灵控制状态的 stage 应为计数名" % where)
    if name == "加力量" and d["kind"] not in ("强化之力", "抵抗之力"):
        raise PluginError("%s：加力量的 kind 应为强化之力或抵抗之力" % where)
    if name == "加力量" and not _is_ref(d["value"]) and d["value"] <= 0:
        raise PluginError("%s：加力量的 value 应为正数" % where)
    if name == "强化倍率" and "add_rate" in d and not _is_ref(d["add_rate"]) and d["add_rate"] == 0:
        raise PluginError("%s：强化倍率的 add_rate 不能为 0（正数加强、负数降低）" % where)
    if "value_from_counter" in d:
        # 「按倍率降低量结算」这类写法：把积木的某个数值字段换成「计数 × 系数」
        spec = d["value_from_counter"]
        if not (isinstance(spec, dict) and set(spec) <= {"name", "factor", "field", "floor"}
                and isinstance(spec.get("name"), str) and spec["name"]
                and isinstance(spec.get("factor"), (int, float)) and not isinstance(spec["factor"], bool)
                and spec.get("field") in ("value", "rate", "params.value")
                and ("floor" not in spec or isinstance(spec["floor"], bool))):
            raise PluginError("%s：value_from_counter 应为 {name: 计数名, factor: 数值, "
                              "field: value/rate/params.value, floor?: true/false}" % where)
    if name == "倍率封顶" and not _is_ref(d["cap"]) and d["cap"] <= 0:
        raise PluginError("%s：倍率封顶的 cap 应为正数" % where)
    if name == "概率执行" and not _is_ref(d["chance"]) and not 0 <= d["chance"] <= 1:
        raise PluginError("%s：概率执行的 chance 应为 0 到 1 之间的比例" % where)
    if name == "概率执行" and "chance_if" in d and not _is_ref(d["chance_if"]):
        upgrade = d["chance_if"]
        if not (isinstance(upgrade, dict) and set(upgrade) == {"if", "chance"}
                and isinstance(upgrade["if"], dict) and upgrade["if"]
                and isinstance(upgrade["chance"], (int, float))
                and not isinstance(upgrade["chance"], bool)
                and 0 <= upgrade["chance"] <= 1):
            raise PluginError("%s：概率执行的 chance_if 应为 {if: 条件对象, chance: 0到1}" % where)
        from .plugins import CONDITIONS
        unknown = sorted(set(upgrade["if"]) - set(CONDITIONS))
        if unknown:
            raise PluginError("%s：概率执行的 chance_if 有未知条件 %s" % (where, "、".join(unknown)))
    if name == "加状态" and "shared" in d:
        duration = d.get("duration")
        if duration is not None and (_is_ref(duration) or not isinstance(duration, dict)
                                     or duration.get("unit") not in ("受击", "受到攻击")):
            raise PluginError("%s：全阵共享状态只支持受击、受到攻击或不写持续时间" % where)
    if name == "加状态" and "shared_unit" in d:
        # 共享池的扣次单位（2026-11-24 M4-5 G2）：只允许受击/受到攻击/出手三种；「出手」表示
        # 只由「消耗状态」积木扣（时渊之力），受击类时机不扣。
        if "shared" not in d:
            raise PluginError("%s：加状态的 shared_unit 只能与 shared 一起使用" % where)
        if d["shared_unit"] not in ("受击", "受到攻击", "出手"):
            raise PluginError("%s：加状态的 shared_unit 只支持 受击、受到攻击、出手" % where)
        duration = d.get("duration")
        if duration is not None and (_is_ref(duration) or not isinstance(duration, dict)
                                     or duration.get("unit") != d["shared_unit"]):
            raise PluginError("%s：加状态的 shared_unit 必须与 duration.unit 一致（或不写持续时间）" % where)
    if name in ("加灵盾", "回血") and "base" in d:
        if d["base"] not in ("owner", "actor"):
            raise PluginError("%s：积木 %s 的 base 只支持 owner 或 actor" % (where, name))
        if "base_hp_rate" not in d and "base_hp_rate_by_target_hp" not in d:
            raise PluginError("%s：积木 %s 的 base 只能与 base_hp_rate 或 "
                              "base_hp_rate_by_target_hp 一起使用" % (where, name))
        if "value" in d:
            raise PluginError("%s：积木 %s 的 base 不能与 value 同时出现" % (where, name))
    if name == "吸收" and d.get("what") not in ("暴击率", "格挡之力"):
        raise PluginError("%s：吸收的 what 只支持暴击率或格挡之力" % where)
    if name == "吸收" and not _is_ref(d.get("max")) and d["max"] <= 0:
        raise PluginError("%s：吸收的 max 应为正数" % where)
    if name == "吸收阵营资源" and "value" in d and not _is_ref(d.get("value")) and d["value"] <= 0:
        raise PluginError("%s：吸收阵营资源的 value 应为正数" % where)
    if name == "吸收阵营资源" and sum(key in d for key in ("value", "value_from_team_count")) != 1:
        raise PluginError("%s：吸收阵营资源必须且只能填写 value 或 value_from_team_count" % where)
    if name == "加灵盾" and "split_total" in d and not isinstance(d["split_total"], bool):
        raise PluginError("%s：加灵盾的 split_total 应为布尔值" % where)
    if name == "加状态" and "record_source" in d and not isinstance(d["record_source"], bool):
        raise PluginError("%s：加状态的 record_source 应为布尔值" % where)
    if name == "加状态" and "stack_duration" in d and not isinstance(d["stack_duration"], bool):
        raise PluginError("%s：加状态的 stack_duration 应为布尔值" % where)
    if name == "按克制倍率降魂" and not _is_ref(d.get("per")) and d["per"] <= 0:
        raise PluginError("%s：按克制倍率降魂的 per 应为正数" % where)
    if name == "加状态" and d.get("name") == "疗愈衰减":
        params = d.get("params")
        if not isinstance(params, dict) or "value" not in params:
            raise PluginError("%s：加状态 疗愈衰减 必须提供 params.value" % where)
        if not _is_ref(params["value"]):
            _check_value(params["value"], "number", "%s.params.value" % where)
    if name == "改气势" and "cost" in d and not _is_ref(d["cost"]):
        if d["cost"]["kind"] != "抵抗之力":
            raise PluginError("%s：改气势的 cost 只支持抵抗之力" % where)
        if "fallback" in d["cost"]:
            # 改气势的 cost 语义是「付得起 ⇒ 目标抵消、不减气势」，已经等价于降级族的「失效」形态；
            # 再挂 fallback 只会把方向写反（与「加状态」的三分支相反），因此明确拒绝而不是静默忽略。
            raise PluginError("%s：改气势的 cost 不支持 fallback（它已是「付得起 ⇒ 不降气势」的形态）" % where)
    if name == "加状态" and "upgrade" in d and "duration" not in d:
        raise PluginError("%s：加状态带 upgrade 时必须提供 duration" % where)
    if name == "毁灭伤害":
        # 「等于本次攻击伤害N%…且至少为倍率×M点」（[杀神戮魂]）同时写 rate_of_hit 与 value_of_hit
        combined = "rate_of_hit" in d and d.get("value_of_hit") and "min_rate_of_hit" in d
        if not combined and sum(key in d for key in ("value", "rate", "rate_of_hit", "value_of_hit",
                                                     "value_from_hit")) != 1:
            raise PluginError("%s：毁灭伤害的 value、rate、rate_of_hit、value_of_hit、value_from_hit 必须且只能有一个" % where)
        if "rate_of_hit" in d and not _is_ref(d["rate_of_hit"]) and d["rate_of_hit"] <= 0:
            raise PluginError("%s：rate_of_hit 应为正数" % where)
        if "value_of_hit" in d and d["value_of_hit"] is not True:
            raise PluginError("%s：value_of_hit 只能写 true" % where)
        if "split_total" in d and (d["split_total"] is not True or "rate" not in d):
            raise PluginError("%s：split_total 只能与 rate 一起写 true" % where)
    if name == "改气势" and "to_full" in d and (d["to_full"] is not True or d["value"] != 0):
        raise PluginError("%s：to_full 只能写 true，且 value 必须为 0" % where)
    if name == "变为被克制属性":
        if d.get("by", "actor") not in ("actor", "owner"):
            raise PluginError("%s：by 只支持 owner 或 actor" % where)
        if "duration" in d and d["duration"] != {"unit": "大回合", "left": 1}:
            raise PluginError("%s：临时被克制属性只支持持续1个大回合" % where)
    if name == "变为克制属性" and d.get("of", "target") not in ("actor", "target"):
        raise PluginError("%s：变为克制属性的 of 只支持 actor 或 target" % where)
    if name == "变为克制属性" and "duration" in d and d["duration"] != "出手":
        raise PluginError("%s：变为克制属性的 duration 只支持 出手" % where)
    if name == "奇迹持有" and d["miracle"] not in MIRACLE_NAMES:
        raise PluginError("%s：奇迹持有的 miracle 应为 %s 之一" % (where, "、".join(MIRACLE_NAMES)))
    if name == "随机增伤" and all(not _is_ref(d[k]) for k in ("min", "max")) and d["min"] > d["max"]:
        raise PluginError("%s：随机增伤的 min 不能大于 max" % where)
    if name == "属性加成" and d["stat"] in SPECIAL_STATS and d.get("mode", "flat") != "flat":
        raise PluginError("%s：特殊属性 %s 只支持 mode=flat（定值加到面板）" % (where, d["stat"]))
    if name == "条件修正":
        if d.get("zone") is not None and d["key"] not in ("伤害提升", "受伤减少"):
            raise PluginError("%s：条件修正的 zone 只适用于伤害提升、受伤减少" % where)
        when = d.get("when") or {}
        if not isinstance(when, dict):
            raise PluginError("%s：条件修正的 when 应为对象" % where)
        for key, want in when.items():
            if key not in WHEN_KEYS:
                raise PluginError("%s：条件修正不支持条件 %s（可用：%s）"
                                  % (where, key, "、".join(WHEN_KEYS)))
            if key in WHEN_TRUE_KEYS and want is not True:
                raise PluginError("%s：条件 %s 只能写 true" % (where, key))
            if key == "skill.kind" and want not in ("normal", "ultimate"):
                raise PluginError("%s：条件 skill.kind 应为 normal 或 ultimate" % where)
            if key == "target.base_job" and want not in BASE_JOBS:
                raise PluginError("%s：条件 target.base_job 应为 %s 之一" % (where, "、".join(BASE_JOBS)))
            if key == "restraint.outgoing" and want != "neutral_or_favorable":
                raise PluginError("%s：条件 restraint.outgoing 应为 neutral_or_favorable" % where)
            if key == "restraint.incoming" and want != "neutral_or_unfavorable":
                raise PluginError("%s：条件 restraint.incoming 应为 neutral_or_unfavorable" % where)
    return dict(d)


def _check_value(v, kind, where):
    if kind == "number" and not (isinstance(v, (int, float)) and not isinstance(v, bool)):
        raise PluginError("%s 应为数值" % where)
    if kind == "bool" and not isinstance(v, bool):
        raise PluginError("%s 应为布尔值" % where)
    if kind == "str" and not (isinstance(v, str) and v):
        raise PluginError("%s 应为非空字符串" % where)
    if kind == "stat" and not (isinstance(v, str) and v in STAT_GROUPS):
        raise PluginError("%s：属性应为 %s 之一" % (where, "、".join(STAT_GROUPS)))
    if kind == "mod_key" and v not in MOD_KEYS:
        raise PluginError("%s：修正项应为 %s 之一" % (where, "、".join(MOD_KEYS)))
    if kind == "multiplier_rate" and not (
            isinstance(v, dict) and set(v) == {"multiplier"}
            and isinstance(v["multiplier"], (int, float)) and not isinstance(v["multiplier"], bool)
            and v["multiplier"] > 0):
        raise PluginError("%s 应为 {multiplier: 正数}（原技能倍率）" % where)
    if kind == "mode" and v not in ("flat", "rate"):
        raise PluginError("%s 应为 flat 或 rate" % where)
    if kind == "destroy_of" and v not in ("双攻", "双防"):
        raise PluginError("%s 应为 双攻 或 双防（倍率乘的是攻击者哪一组面板）" % where)
    if kind == "side" and v not in ("己阵", "敌阵"):
        raise PluginError("%s 应为己阵或敌阵" % where)
    if kind == "count" and not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
        raise PluginError("%s 应为正整数" % where)
    if kind == "count_list" and not (isinstance(v, list) and v and all(
            isinstance(item, int) and not isinstance(item, bool) and item >= 1 for item in v)):
        raise PluginError("%s 应为正整数列表" % where)
    if kind == "hit_value" and v != "multiplier_pct":
        raise PluginError("%s 应为 multiplier_pct" % where)
    if kind == "skill_kind" and v not in ("normal", "ultimate"):
        raise PluginError("%s 应为 normal 或 ultimate" % where)
    if kind == "params_from_count" and not (
            isinstance(v, dict) and set(v) == {"status", "field", "side"}
            and isinstance(v.get("status"), str) and v["status"]
            and isinstance(v.get("field"), str) and v["field"]
            and v.get("side") in ("己阵", "敌阵")):
        raise PluginError("%s 应为 {status: 状态名, field: 参数名, side: 己阵/敌阵}" % where)
    if kind == "condition" and not (isinstance(v, dict) and v and all(isinstance(k, str) for k in v)):
        raise PluginError("%s 应为非空条件对象" % where)
    if kind == "damage_note" and v != "含灵盾":
        raise PluginError("%s 应为「含灵盾」（累计本次受击的伤害 + 被灵盾吸收值）" % where)
    if kind == "reward_target" and v not in ("owner", "caster"):
        raise PluginError("%s 应为 owner 或 caster" % where)
    if kind == "hit_multiplier_pct" and not (
            isinstance(v, dict) and set(v) == {"multiplier_pct"}
            and isinstance(v["multiplier_pct"], (int, float)) and not isinstance(v["multiplier_pct"], bool)
            and v["multiplier_pct"] > 0):
        raise PluginError("%s 应为 {multiplier_pct: 正数}" % where)
    if kind == "dict" and not isinstance(v, dict):
        raise PluginError("%s 应为对象" % where)
    if kind == "holder_cap" and not (
            isinstance(v, dict) and set(v) == {"name", "value"}
            and isinstance(v["name"], str) and v["name"]
            and isinstance(v["value"], int) and not isinstance(v["value"], bool)
            and v["value"] >= 0):
        raise PluginError("%s 应为 {name: 计数器名, value: 非负整数大回合额度}" % where)
    if kind == "effects" and not (isinstance(v, list) and v and all(isinstance(item, dict) for item in v)):
        raise PluginError("%s 应为非空积木列表" % where)
    if kind == "consumption_tiers":
        # 「按消耗分档」的档位：min 为触发该档的最小实际消耗量，允许多档同时成立
        ok = (isinstance(v, list) and v and all(
            isinstance(tier, dict) and set(tier) <= {"min", "effects", "selector"}
            and isinstance(tier.get("min"), (int, float)) and not isinstance(tier["min"], bool)
            and tier["min"] >= 0
            and isinstance(tier.get("effects"), list) and tier["effects"]
            and all(isinstance(item, dict) for item in tier["effects"])
            for tier in v))
        if not ok:
            raise PluginError("%s 应为 [{min: 非负数, effects: 非空积木列表[, selector]}]" % where)
    if kind == "string_list" and not (isinstance(v, list) and v
                                       and all(isinstance(item, str) and item for item in v)):
        raise PluginError("%s 应为非空字符串列表" % where)
    if kind == "number_map" and not (isinstance(v, dict) and all(
            isinstance(k, str) and isinstance(value, (int, float)) and not isinstance(value, bool)
            and value >= 0 for k, value in v.items())):
        raise PluginError("%s 应为非负数值映射" % where)
    if kind == "team_count" and not (
            isinstance(v, dict) and set(v) == {"tag", "max", "alive"}
            and isinstance(v.get("tag"), str) and v["tag"]
            and isinstance(v.get("max"), int) and not isinstance(v["max"], bool) and v["max"] >= 1
            and isinstance(v.get("alive"), bool)):
        raise PluginError("%s 应为 {tag: 标签名, max: 正整数, alive: true/false}" % where)
    if kind == "hp_rate_map" and not (
            isinstance(v, dict) and set(v) == {"threshold", "at_or_below", "above"}
            and all(isinstance(v[key], (int, float)) and not isinstance(v[key], bool)
                    and 0 <= v[key] <= 1 for key in v)):
        raise PluginError("%s 应为 {threshold: 0到1, at_or_below: 0到1, above: 0到1}" % where)
    if kind == "panel_param" and not (
            isinstance(v, dict) and set(v) == {"stat", "factor"}
            and v["stat"] in ("暴击率", "格挡率", "破击率")
            and isinstance(v["factor"], (int, float)) and not isinstance(v["factor"], bool)
            and v["factor"] >= 0):
        raise PluginError("%s 应为 {stat: 暴击率/格挡率/破击率, factor: 非负数值}" % where)
    if kind == "tags" and not (isinstance(v, list) and all(t in TAGS for t in v)):
        raise PluginError("%s：标签应取自 %s" % (where, "、".join(TAGS)))
    if kind == "slot_boost" and not (
            isinstance(v, dict) and set(v) == {"params", "owner.slot_in"}
            and isinstance(v["params"], dict)
            and isinstance(v["owner.slot_in"], list) and len(v["owner.slot_in"]) == 3
            and all(isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot <= 8
                    for slot in v["owner.slot_in"])):
        raise PluginError("%s 应为 {params: 对象, owner.slot_in: 3 个格子编号}" % where)
    if kind == "extra_kind" and v not in EXTRA_KINDS:
        raise PluginError("%s 应为 %s 之一" % (where, "、".join(EXTRA_KINDS)))
    if kind == "turn_when" and v not in TURN_WHEN:
        raise PluginError("%s 应为 %s 之一" % (where, "、".join(TURN_WHEN)))
    if kind == "psychic_control" and not (isinstance(v, str) and v):
        raise PluginError("%s 应为通灵控制状态名" % where)
    if kind == "status_options" and not (isinstance(v, list) and v):
        raise PluginError("%s 应为状态选项列表" % where)
    if kind == "cost":
        # 契约 §4.2：cost 可以带可选的 fallback 子键（降价族），没有时写法与以前完全一样。
        ok = (isinstance(v, dict) and set(v) in ({"kind", "value"}, {"kind", "value", "fallback"})
              and v["kind"] in ("强化之力", "抵抗之力")
              and isinstance(v["value"], (int, float)) and not isinstance(v["value"], bool)
              and v["value"] >= 0)
        if not ok:
            raise PluginError("%s 应为 {kind: 强化之力/抵抗之力, value: 非负数值[, fallback]}" % where)
        if "fallback" in v:
            _check_fallback(v, where)
    if kind == "upgrade" and not (isinstance(v, dict) and set(v) == {"kind", "value"}
                                   and v["kind"] == "强化之力"
                                   and isinstance(v["value"], int) and not isinstance(v["value"], bool)
                                   and v["value"] >= 1):
        raise PluginError("%s 应为 {kind: 强化之力, value: 正整数}" % where)
    if kind == "race_list" and not (isinstance(v, list) and v
                                    and all(isinstance(r, int) and not isinstance(r, bool) and r >= 1
                                            for r in v)):
        raise PluginError("%s 应为 raceId 正整数列表" % where)
    if kind == "duration":
        left = v.get("left") if isinstance(v, dict) else None
        ok = (isinstance(v, dict) and set(v) == {"unit", "left"} and v["unit"] in DURATION_UNITS
              and (_is_ref(left) or (isinstance(left, int) and not isinstance(left, bool) and left >= 1)))
        if not ok:
            raise PluginError("%s 应为 {unit: %s, left: 正整数}" % (where, "/".join(DURATION_UNITS)))


def _check_fallback(cost, where):
    """cost.fallback（降级族）的写法校验（契约 §4.2 三形态）。

    只有抵抗之力有降级族原文（21 处全是抵抗之力）；强化之力的「付不起 ⇒ 失效」是另一族语义
    （契约 §3.3），方向相反，因此**一律拒绝**带 fallback 的强化之力 cost。
    """
    fallback = cost["fallback"]
    if cost.get("kind") not in FALLBACK_KINDS:
        raise PluginError("%s：cost 的 fallback 只支持抵抗之力（%s 的「付不起 ⇒ 失效」不走降级族）"
                          % (where, cost.get("kind")))
    if not (isinstance(fallback, dict) and fallback.get("type") in FALLBACK_TYPES):
        raise PluginError("%s：cost.fallback 的 type 应为 %s 之一"
                          % (where, "/".join(FALLBACK_TYPES)))
    kind = fallback["type"]
    if kind == FALLBACK_NONE:
        if set(fallback) != {"type"}:
            raise PluginError("%s：cost.fallback(type=none) 只能写 {type: none}" % where)
        return
    if kind == FALLBACK_PARAMS:
        if set(fallback) != {"type", "params"} or not isinstance(fallback["params"], dict) \
                or not fallback["params"]:
            raise PluginError("%s：cost.fallback(type=params) 应为 {type: params, params: 非空对象}" % where)
        return
    if set(fallback) != {"type", "effects"}:
        raise PluginError("%s：cost.fallback(type=replace) 应为 {type: replace, effects: 积木列表}" % where)
    effects = fallback["effects"]
    if not (isinstance(effects, list) and effects and all(isinstance(item, dict) for item in effects)):
        raise PluginError("%s：cost.fallback(type=replace) 的 effects 应为非空积木列表" % where)
    for index, item in enumerate(effects):
        validate_effect(item, "%s.fallback.effects[%d]" % (where, index))


def _cost_fallback(cost):
    """cost 声明的降级族分支；没有或不属于降级族时返回 None。"""
    fallback = cost.get("fallback")
    if fallback is None or cost.get("kind") not in FALLBACK_KINDS:
        return None
    return fallback


def _power_cost_branch(engine, cost, uid, source):
    """付一次 cost 并判定走哪一支，返回 (mode, fallback)。

    mode：
      full    —— 满效果照常落下；
      skip    —— 什么都不落（二元族「令该效果无效」/ 强化之力付不起 / 降级族 type=none）；
      replace —— 改为执行 fallback.effects，原效果不落；
      params  —— 把 fallback.params 合并进参数后按满效果落下（其余字段继承满效果）。
    **二元族（不带 fallback）的判定与改动前逐位一致**：
      强化之力 付得起 ⇒ full、付不起 ⇒ skip；抵抗之力 付得起 ⇒ skip、付不起 ⇒ full。
    **降级族（带 fallback，只有抵抗之力）**：付得起 ⇒ full（满效果），付不起 ⇒ 按 fallback.type 降级。
    """
    paid = engine.pay_power(uid, cost["kind"], cost["value"], source)
    fallback = _cost_fallback(cost)
    if fallback is None:
        return ("full" if paid == (cost["kind"] == "强化之力") else "skip"), None
    if paid:
        return "full", None
    kind = fallback["type"]
    if kind == FALLBACK_NONE:
        return "skip", None
    if kind == FALLBACK_PARAMS:
        return "params", fallback
    return "replace", fallback


# 「N 次[强化消除]（目标可消耗 M 点[抵抗之力]令该效果无效）」：抵抗之力**按点逐份独立判定**。
# 2026-11-22 真机 A 级铁证（`l3f-2a-s6-on-1/2` vs `s6-off-1/2`，4/4 场零误差；顶层复核已剥离初版
# 坐标误读——左阵三只 position=(0,0),(0,1),(0,2) 同属 x=0 横排，6527 的「敌阵同横排 3 位」条件成立，
# 成功挂上 [伤害提升·25%]）：6861 超杀 206861 发出 3 次[强化消除]（66 点抵抗）后，6527 打同一 7272 的
# 核心非破击伤害由 1,756,602 精确降至 1,405,280 = 1/1.25（破击 167,200 不变，格挡/非格挡两态复现）⇒
#   ① [灵初被动] 不免疫 [强化消除]（tags=("灵初","负面") 正确）；
#   ② 抵抗 84 < 3×66：第 1 份扣 66 余 18 抵消，第 2 份 18 < 66 付不起 ⇒ 落地并移除 [伤害提升·25%]。
# 旧实现只调 1 次 _power_cost_branch，84 ≥ 66 直接把整条 3 份吞掉（与真机冲突）。
CHARGE_WISE_STATUSES = frozenset(("强化消除",))


def _apply_charge_wise_status(engine, effect, uid, ctx, source):
    """「N 次[强化消除]（抵抗之力按点）」：逐份独立付费判定，付不起的那份落地并触发一次移除效果。

    逐份循环里每次只付一次 M 点：付得起 ⇒ 该份被抵消、什么都不落；付不起 ⇒ 以 charges=1 落一份
    [强化消除]（触发一次「获得状态后」→ 词条移除一份状态），并**立刻清掉这一份已触发的实例**，
    避免在目标身上残留无用的 [强化消除]。N 份全部抵消时既不留状态、也不触发任何移除。
    """
    charges = effect.get("charges") or 1
    tags = effect.get("tags") or ()
    params = dict(effect.get("params") or {})
    landed = 0
    for _ in range(int(charges)):
        mode, fallback = _power_cost_branch(engine, effect["cost"], uid, source)
        if mode == "skip":
            continue                       # 这一份被抵抗之力抵消（或降级族 type=none）
        if mode == "replace":              # 降级族「换效果」：这一份不落，改执行 fallback.effects
            _apply_fallback_effects(engine, fallback, uid, ctx, source)
            continue
        if mode == "params":               # 降级族「换数值」：这一份按降级后的参数落
            params.update(fallback["params"])
        single = Status(effect["name"], source, stacks=1, max_stacks=effect.get("max_stacks"),
                        charges=1, duration=effect.get("duration"), tags=tags,
                        params=dict(params), shared_key=None)
        if effect.get("record_source") and ctx.get("owner") is not None:
            single.params["source_uid"] = ctx["owner"].uid
        engine.add_status(uid, single, source)
        landed += 1
        # 即时触发型状态（activate_on_gain）在 add_status 里已经跑完移除效果，实例本身没有后续作用：
        # 立刻清掉，避免残留（多份连发时也不会累积成同名多实例）。
        for instance in list(engine.statuses.get_all(uid, effect["name"])):
            engine.remove_status_instance(uid, instance, source)
    return landed


def _apply_fallback_effects(engine, fallback, uid, ctx, source):
    """降级族「换效果」：把 fallback.effects 施加到同一个目标（逐目标独立）。"""
    for nested in fallback["effects"]:
        apply_effect(engine, nested, [uid], ctx, source)


def _resolve(v, params):
    """把积木中的「$参数名」替换为绑定时的参数值。"""
    if _is_ref(v):
        return params[v[1:]]
    if isinstance(v, dict):
        return {k: _resolve(x, params) for k, x in v.items()}
    if isinstance(v, list):
        return [_resolve(x, params) for x in v]
    return v


def apply_effect(engine, effect, targets, ctx, source):
    effect = _resolve(effect, ctx.get("params") or {})
    counter_spec = effect.pop("value_from_counter", None)
    if counter_spec is not None:
        # 「按计数 × 系数填进某个数值字段」（如[天道封魔]按降低的倍率百分数结算）
        owner = ctx.get("owner")
        raw = engine.counter(owner.uid, counter_spec["name"]) if owner is not None else 0
        value = raw * counter_spec["factor"]
        if counter_spec.get("floor"):
            value = math.floor(value)
        if counter_spec["field"] == "params.value":
            effect.setdefault("params", {})["value"] = value
        else:
            effect[counter_spec["field"]] = value
    name = effect["effect"]
    if name in PLANNED:
        engine.unsupported("积木 %s 尚未实现" % name, source)
        return
    if name == "条件修正":
        owner = ctx.get("owner")
        for uid in targets:
            engine.add_conditional(uid, effect["key"], effect["value"], effect.get("when"),
                                   effect.get("unique"), source, by=owner.uid if owner else None,
                                   zone=effect.get("zone"))
    elif name == "无操作":
        return
    elif name == "分配状态":
        ordered = sorted((engine.units[uid] for uid in targets if uid in engine.units and engine.units[uid].alive),
                         key=lambda unit: (unit.slot, unit.uid))
        if not ordered:
            return
        params = dict(effect.get("params") or {})
        cost = effect.get("cost")
        if cost is not None:
            # 88 档「合计 3 次」的整句付费（主人 2026-11-14 裁定）：受击目标付一次，
            # 付得起 = 满效果；付不起 = fallback（这两处是「仅获得气势之种」⇔ 灵盾之种不落）。
            target = ctx.get("target")
            payer_uid = (target.uid if target is not None
                         and target.uid in engine.units and engine.units[target.uid].alive
                         else ordered[0].uid)
            mode, fallback = _power_cost_branch(engine, cost, payer_uid, source)
            if mode == "skip":
                return
            if mode == "replace":
                for nested in fallback["effects"]:
                    apply_effect(engine, nested, targets, ctx, source)
                return
            if mode == "params":
                params.update(fallback["params"])
        for index in range(effect["count"]):
            unit = ordered[index % len(ordered)]
            engine.add_status(unit.uid, Status(effect["name"], source, charges=effect.get("charges", 1),
                                               duration=effect.get("duration"), tags=effect.get("tags") or (),
                                               params=params), source)
    elif name == "复制状态汇总":
        owner = ctx.get("owner")
        if owner is None:
            return
        from .mods import status_mods
        statuses = engine.statuses.all(owner.uid)
        totals = status_mods(statuses)
        values = {"伤害提升": totals.get("伤害提升", 0), "受伤降低": totals.get("受伤减少", 0)}
        for uid in targets:
            for status_name in effect["names"]:
                value = min(effect["caps"].get(status_name, float("inf")), max(0, values.get(status_name, 0)))
                if value:
                    tags = ("灵初", "正面")
                    engine.add_status(uid, Status(status_name, source, tags=tags,
                                                  params={"value": value, "source_uid": owner.uid}), source)
    elif name == "借出暴击率":
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is None or actor is None or owner.uid == actor.uid or not engine.statuses.has(owner.uid, "金玉团子"):
            return
        value = max(0, (owner.panel.get("暴击率") or 0) + owner.mod("暴击率"))
        amount = min(effect["max"], value)
        if amount > 0:
            engine.add_bonus(owner.uid, "暴击率", -amount, "flat", source)
            engine.add_bonus(actor.uid, "暴击率", amount, "flat", source)
            engine.add_counter(actor.uid, "金玉借出暴击率", amount, source)
        engine.consume_status(owner.uid, "金玉团子", source)
    elif name == "献祭生命":
        owner = ctx.get("owner")
        if owner is None or not owner.alive or owner.hp <= 1:
            return
        before = owner.hp
        owner.hp = max(1, owner.hp - int(effect["value"]))
        engine._emit({"type": "效果", "effect": "献祭生命", "unit": owner.uid,
                      "before": before, "after": owner.hp, "source": source})
    elif name == "献祭生命为灵盾":
        # 「可献祭己阵拥有[A]的存活精灵的所有生命值，令己阵拥有[B]的存活精灵合计获得等量灵盾值」
        # （我自不动 6641 天命）：献祭不致死（沿用「献祭生命」口径，最低留 1 点）；「合计获得」按接收人数平分取整。
        team = ctx["team"]
        total = 0
        for unit in sorted(engine.units.values(), key=lambda x: (x.slot, x.uid)):
            if unit.team != team or not unit.alive or unit.hp <= 1:
                continue
            if not engine.statuses.has(unit.uid, effect["from_status"]):
                continue
            before = unit.hp
            unit.hp = 1
            total += before - 1
            engine._emit({"type": "效果", "effect": "献祭生命", "unit": unit.uid,
                          "before": before, "after": unit.hp, "source": source})
        if total <= 0:
            return
        receivers = [unit for unit in sorted(engine.units.values(), key=lambda x: (x.slot, x.uid))
                     if unit.team == team and unit.alive
                     and engine.statuses.has(unit.uid, effect["to_status"])]
        if not receivers:
            return
        share = total // len(receivers)
        for unit in receivers:
            if share > 0:
                engine.add_shield(unit.uid, share, source)
    elif name == "按数量加状态":
        # 「每有1位[X]存活，获得N次[Y]」/「敌阵每有1位无法行动的精灵就令自身获得1次[Y]」：
        # 按数量逐份发放（同名同值同来源的限时状态各存一份，汇总时相加）
        # count_no_action 自带阵营（「敌阵每有1位无法行动的精灵」），没有 side 时以它为准
        side = effect.get("side") or effect.get("count_no_action") or "己阵"
        team = ctx["team"] if side == "己阵" else 1 - ctx["team"]
        if effect.get("count_enemy_pending"):
            # 「敌阵每有1位与自身同横排且当前大回合未出手的精灵」（[最速之矛]）：
            # 未出手 = 仍留在持有者对方阵营的常规出手队列里（按持有者同横排筛选）
            owner, engine = ctx.get("owner"), ctx.get("engine")
            queue = list(getattr(engine.queue, "queues", {}).get(1 - ctx["team"], ())) \
                if engine is not None else []
            count = sum(1 for uid in queue if uid in engine.units
                        and engine.units[uid].alive and owner is not None
                        and engine.units[uid].slot % 3 == owner.slot % 3)
        elif "count_status" in effect:
            count = sum(1 for unit in engine.units.values()
                        if unit.team == team and unit.alive
                        and engine.statuses.has(unit.uid, effect["count_status"]))
        else:
            count = sum(1 for unit in engine.units.values()
                        if unit.team == team and unit.alive
                        and any(is_no_action_status(status) for status in engine.statuses.all(unit.uid)))
        if "cap" in effect:
            count = min(count, effect["cap"])
        for uid in targets:
            for _ in range(max(0, count)):
                cost = effect.get("cost")
                fallback = None
                if cost is not None:
                    # 每份各自付一次费（[最速之矛]每份各消耗 88 点[抵抗之力]）；
                    # 抵抗之力够时「令该效果无效」（与「加状态」积木同一口径），不够才发放。
                    # 带 fallback 的降级族（只有抵抗之力）付不起时按 fallback 降级，每份独立判定。
                    mode, fallback = _power_cost_branch(engine, cost, uid, source)
                    if mode == "skip":
                        continue
                    if mode == "replace":
                        _apply_fallback_effects(engine, fallback, uid, ctx, source)
                        continue
                params = dict(effect.get("params") or {})
                if fallback is not None:
                    # 降级族「换数值」：每份各自按降级参数发放（本积木没有别的派生赋值，
                    # 合并点与「加状态」的「派生之后最后覆盖」同一口径；审查 R2）。
                    params.update(fallback["params"])
                status = Status(effect["name"], source, charges=effect.get("charges"),
                                duration=None if effect.get("permanent") else effect.get("duration"),
                                tags=effect.get("tags") or (), params=params)
                engine.add_status(uid, status, source)
    elif name == "按次数触发":
        # 「累计受到N次…后」（[命运审判]、[女仆助力·茜茜]）：逐次累加，达到阈值时结算一次，
        # per_target 时计数名拼上目标 uid（每个目标各自累计）
        for uid in targets:
            key = effect["name"] + ("·" + uid if effect.get("per_target") else "")
            before = engine.counter(uid, key)
            if before >= effect["count"]:
                continue
            engine.add_counter(uid, key, 1, source)
            if before + 1 < effect["count"]:
                continue
            used_key = key + "·已触发"
            if engine.counter(uid, used_key) >= effect.get("max_triggers", 1):
                continue
            engine.add_counter(uid, used_key, 1, source, cap=effect.get("max_triggers", 1))
            for nested in effect["effects"]:
                apply_effect(engine, nested, [uid], ctx, source)
    elif name == "每种属性本回合一次":
        # 「每种神属性的精灵每个大回合可触发1次」（[奥秘灵力]）：按 (计数名, 属性编号) 记本回合已给标记，
        # 标记由积木「清回合标记」在大回合开始清空；首次给出时执行 effects
        for uid in targets:
            who = ctx.get(effect["element"])
            element = str(who.element) if who is not None and who.element is not None else None
            if element is None:
                engine.unsupported("事件单位没有属性，无法按神属性分组触发", source)
                continue
            key = "已给·%s·%s" % (effect["name"], element)
            if engine.counter(uid, key) > 0:
                continue
            engine.add_counter(uid, key, 1, source)
            for nested in effect["effects"]:
                apply_effect(engine, nested, [uid], ctx, source)
    elif name == "清回合标记":
        for key in list(engine.unit_counters):
            if key[1].startswith(effect["prefix"]):
                engine.unit_counters[key] = 0
    elif name == "消耗计数并吸收":
        # 「消耗所有[X]，每消耗1点就吸收敌阵N点通灵之魂」（[凛冬灵力]）：按当前点数逐点吸收
        resource = effect.get("resource", "通灵之魂")
        side = effect.get("side", "敌阵")
        target_team = ctx["team"] if side == "己阵" else 1 - ctx["team"]
        for uid in targets:
            points = engine.counter(uid, effect["name"])
            if points <= 0:
                continue
            engine.add_counter(uid, effect["name"], -points, source)
            for _ in range(points):
                current = engine.resources.get(target_team, {}).get(resource, {}).get("value", 0)
                if current <= 0:
                    break
                engine.change_resource(target_team, resource, -min(current, effect["per"]), source)
    elif name == "按攻击递减":
        # 「获得[X·8000]（攻击后，移除[X·2000]）」：每次攻击后按份递减数值，用尽时整份移除
        for uid in targets:
            values = list(engine.statuses.get_all(uid, effect["name"]))
            if not values:
                continue
            # 优先递减永久的那份（开战发放的大数值），限时的同名临时份不动
            status = next((item for item in values if item.duration is None), values[0])
            left = (status.params.get("value") or 0) - effect["value"]
            if left <= 0:
                engine.remove_status_instance(uid, status, source)
                continue
            status.params["value"] = left
            engine._emit({"type": "效果", "effect": "按攻击递减", "unit": uid, "name": effect["name"],
                          "value": left, "source": source})
    elif name == "按条件改属性":        # 「若敌阵的存活精灵中没有被自身克制的属性，则令自身变为克制敌阵存活精灵中极限战斗力最低1位的属性」
        # （灵初亚咪 7390 天命）：按来源面板选定目标属性后直接改写属性；
        # duration=出手 时由引擎在该次出手结束后变回（见 Engine._restore_pending_elements）
        for uid in targets:
            unit = engine.units[uid]
            if effect.get("unless_restrained") and any(
                    other.team != unit.team and other.alive and engine.restraint_coef(unit, other, report=False) > 1
                    for other in engine.units.values()):
                continue                          # 敌阵存活精灵里已有被自身克制的属性：不变
            picked = _scope_unit(engine, unit, effect["scope"], effect.get("of", "双攻"))
            if picked is None or picked.element is None:
                continue
            original = unit.element
            engine.switch_to_restrain(uid, picked.uid, source)       # 在自身属性档内选最克制目标的属性
            if unit.element != original:
                engine.pending_element_restores.append(
                    {"uid": uid, "original": original, "duration": effect.get("duration", "出手"),
                     "source": source})
    elif name == "按计数改状态":
        # 「按计数 × 系数发放状态参数」（死令 7569：暴击率提升 = 累计份数 × 5%）
        key = effect.get("param_key", "value")
        for uid in targets:
            value = engine.counter(uid, effect["counter"]) * effect["factor"]
            engine.add_status(uid, Status(effect["name"], source, max_stacks=effect.get("max_stacks"),
                                          duration=effect.get("duration"),
                                          tags=effect.get("tags") or (),
                                          params={key: value}), source)
    elif name == "按持有份数毁灭":
        # 「x=目标持有的[X]次数*系数」（噩礼丝 7228）：按每个目标自己持有的份数折算倍率百分数，
        # 各结算 times 次毁灭伤害（份数为 0 时不结算）；缺战报伤害值时按引擎的本次预测伤害兜底
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("按持有份数毁灭缺少攻击者", source)
            return
        hit_value = ctx.get("event_damage")
        if hit_value is None:
            hit_value = getattr(engine, "last_predicted_damage", None)
        for uid in targets:
            status = engine.statuses.get(uid, effect["name"])
            stacks = 0 if status is None else (
                status.charges if status.charges is not None else status.stacks)
            amount = max(hit_value or 0, stacks * effect["factor"])
            if amount <= 0:
                engine.unsupported("%s 没有持有[%s]，也没有本次攻击伤害，无法结算毁灭伤害"
                                   % (uid, effect["name"]), source)
                continue
            for _ in range(effect.get("times", 1)):
                engine.destroy(owner.uid, uid, math.floor(amount), source)
    elif name == "创建回合资源":
        engine.team_round_effects.append({"team": ctx["team"], "resource": effect["resource"],
                                          "value": effect["value"], "turns": effect["turns"],
                                          "source": source})
    elif name == "付费后执行":
        for uid in targets:
            if engine.pay_power(uid, effect["kind"], effect["value"], source):
                for nested in effect["effects"]:
                    apply_effect(engine, nested, [uid], ctx, source)
    elif name == "随机选择执行":
        from .plugins import select
        if "chance" in effect and effect["chance"] < 1.0 and engine.judge.rng.random() >= effect["chance"]:
            return
        picked = select(effect["selector"], {}, ctx, engine.units)
        if picked:
            for nested in effect["effects"]:
                apply_effect(engine, nested, picked[:1], ctx, source)
    elif name == "转移同横排灵盾":
        hit = ctx.get("event_hit") or {}
        damage = max(0, ctx.get("event_damage") or 0)
        if damage <= 0 or hit.get("dodged"):
            return
        for uid in targets:
            target = engine.units[uid]
            marker = next((s for s in engine.statuses.get_all(uid, "擎天庇佑")
                           if s.params.get("source_uid") in engine.units), None)
            source_uid = marker.params.get("source_uid") if marker is not None else None
            owner = engine.units.get(source_uid)
            if (owner is None or not owner.alive or target.slot % 3 != owner.slot % 3):
                continue
            amount = min(damage, max(0, owner.shield))
            if amount:
                engine.lose_shield(owner.uid, amount, source)
            engine.add_shield(uid, amount, source)
    elif name == "结算气势之种":
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is not None and actor is not None and engine.statuses.has(owner.uid, "气势之种"):
            engine.add_status(actor.uid, Status("气势补给", source, tags=("灵初", "正面"),
                                                params={"value": 50}), source)
            engine.consume_status(owner.uid, "气势之种", source)
    elif name == "结算灵盾之种":
        # [灵盾之种] 原句「灵初负面，受到攻击后，令攻击者获得50万点灵盾值」（官方 EntryConfigXML）。
        # **真机零命中**（R2-A3 2026-11-27 取证）：803 份战报 / 113,777 条记录里没有任何一次
        # 50 万灵盾获得，连它的显示串 40152 都只在「4015 2」这类无关数字里出现过，即 206532 的
        # 「合计获得3次[气势之种]与[灵盾之种]」整条投放都没有兑现（语料里 206532 共 439 次释放、
        # 目标侧 0 条 40148/40152、0 条 50 万盾）。硬编码 500000 是**照原文推的数值**、不是观测值，
        # 每发一次都会给战报侧白送一笔不存在的灵盾（l3tg-e1-1/e1-2 各 7 条、l3tg-e2 14 条假失败）。
        # 保持积木注册（原文仍要能翻译），但不落数值、只把状态按受击消耗掉并记一条诊断——
        # 等真机观测到 50 万之后再按观测口径打开（见 docs/research 的 R2-A3 报告）。
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is not None and actor is not None and engine.statuses.has(owner.uid, "灵盾之种"):
            engine.unsupported(
                "[灵盾之种]「受到攻击后，令攻击者获得50万点灵盾值」真机零命中（803 份战报无一次 50 万"
                "灵盾获得、显示串 40152 也未出现），按原文数值结算会给战报白送灵盾，本次不落数值",
                source)
            engine.consume_status(owner.uid, "灵盾之种", source)
    elif name == "触发天权圣令":
        owner = ctx.get("owner")
        if owner is None:
            return
        for status in list(engine.statuses.get_all(owner.uid, "天权圣令")):
            if status.duration != {"unit": "对方完整回合", "left": 1}:
                continue
            contracts = [unit for unit in engine.units.values()
                         if unit.alive and (unit.spec.get("relation") or {}).get("kind") in ("契约", "召唤")
                         and (unit.spec.get("relation") or {}).get("owner") == owner.uid]
            if owner.shield > 0:
                for contract in contracts:
                    job = base_job(contract.spec.get("job"))
                    if job in ("神平衡", "神盾"):
                        base = engine.known_base_hp(owner.uid)
                        if base is not None:
                            engine.add_shield(contract.uid, math.floor(base * 0.5), source)
                    elif job in ("神速", "神攻"):
                        engine.grant_extra_action(contract.uid, "连携", source)
            engine.remove_status_instance(owner.uid, status, source)
    elif name == "强化倍率":
        # 「若自身有[免疫]，则强化至造成600%攻击伤害」：按原倍率与新倍率的差值加强本次出手（出手前钩子）；
        # add_rate 为负数时是降低（[天道封魔]「将自身的攻击倍率降低至100%」用「倍率封顶」）
        owner = ctx.get("owner")
        rate = effect["add_rate"] if "add_rate" in effect else (
            effect["from"]["multiplier"] - (ctx.get("skill") or {}).get("multiplier", 0))
        if owner is None or rate == 0:
            return
        owner.active_multiplier += rate
        if effect.get("counter"):
            engine.add_counter(owner.uid, effect["counter"], rate * 100, source)
        engine._emit({"type": "效果", "effect": "强化倍率", "unit": owner.uid, "value": rate,
                      "source": source})
    elif name == "倍率封顶":
        # 「攻击前，将自身的攻击倍率降低至100%」（[天道封魔]）：把本次出手每段倍率封顶到 cap，
        # 并把降低掉的百分数记进计数（供「按降低的倍率结算」的后续效果读取）
        owner = ctx.get("owner")
        skill = ctx.get("skill") or {}
        base = skill.get("multiplier")
        if owner is None or not isinstance(base, (int, float)) or isinstance(base, bool):
            return
        # 封顶按本次出手的实际倍率算：原倍率 + 永久提升（「超杀倍率永久提升」）+ 出手前已写入的强化倍率
        base = (base + engine.unit_counters[(owner.uid, "技能倍率提升·" + str(engine.current_kind))]
                + owner.active_multiplier)
        if base <= effect["cap"]:
            return
        rate = effect["cap"] - base
        owner.active_multiplier += rate
        if effect.get("counter"):
            engine.add_counter(owner.uid, effect["counter"], -rate * 100, source)
        engine._emit({"type": "效果", "effect": "倍率封顶", "unit": owner.uid, "value": rate,
                      "source": source})
    elif name == "概率执行":
        # 「有40%概率…，否则…」：按引擎随机数二选一；chance_if 成立时改用强化后的概率
        chance = effect["chance"]
        upgrade = effect.get("chance_if")
        if isinstance(upgrade, dict):
            from .plugins import matches
            if matches(upgrade.get("if") or {}, ctx):
                chance = upgrade["chance"]
        engine.roll_attempts += 1
        if engine.judge.rng.random() < chance:
            engine.roll_success += 1
            branch = effect["effects"]
        else:
            branch = effect.get("otherwise") or ()
        for nested in branch:
            apply_effect(engine, nested, targets, ctx, source)
    elif name == "改灵盾":
        # 「令自身拥有的灵盾值提升至200万点」：低于目标值才补到目标值，不降盾
        for uid in targets:
            unit = engine.units[uid]
            if unit.shield < effect["to"]:
                engine.add_shield(uid, effect["to"] - unit.shield, source)
    elif name == "移除格挡之力":
        for uid in targets:
            value = effect["value"]
            cap_name = effect.get("cap_name")
            if cap_name is not None:
                # 每大回合最多移除 N 点：用副本计数器记录本回合已移除额度
                remaining = value - engine.counter(uid, cap_name)
                if remaining <= 0:
                    engine.unsupported("本大回合的移除额度已用完", source)
                    continue
                value = min(value, remaining)
            removed = min(engine.counter(uid, "格挡之力"), value)
            engine.add_counter(uid, "格挡之力", -value, source)
            if cap_name is not None:
                engine.add_counter(uid, cap_name, removed, source)
    elif name == "移除阵营资源":
        # 「令敌阵移除[闪避灵力]（每个大回合最多移除N点）」：按敌阵当前值与本回合剩余额度取小
        for uid in targets:
            team = 1 - ctx["team"]
            current = engine.resources.get(team, {}).get(effect["resource"], {}).get("value", 0)
            if current <= 0:
                engine.unsupported("敌阵没有可移除的%s" % effect["resource"], source)
                continue
            value = effect["value"]
            cap_name = effect.get("cap_name")
            if cap_name is not None:
                key = "阵营·" + cap_name
                remaining = value - engine.counter(key, cap_name)
                if remaining <= 0:
                    engine.unsupported("本大回合的移除额度已用完", source)
                    continue
                value = min(value, remaining)
            removed = min(current, value)
            engine.change_resource(team, effect["resource"], -removed, source)
            if cap_name is not None:
                engine.add_counter(key, cap_name, removed, source)
    elif name == "结算危机信号":
        # [危机信号]：对敌阵与持有者同格子编号的存活精灵，按顺序做第一项能做的
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("危机信号没有持有者", source)
            return
        found = None
        for uid in targets:
            unit = engine.units[uid]
            if unit.team != owner.team and unit.slot == owner.slot:
                found = unit
                break
        if found is None:
            return
        for stat in list(engine.statuses.get_all(found.uid, "免疫")):
            if stat.shared_key is None and stat.duration is not None \
                    and stat.duration["unit"] == "受击" and stat.duration["left"] == 1:
                engine.remove_status_instance(found.uid, stat, source)
                engine.consume_status(owner.uid, "危机信号", source)
                return
        for stat in list(engine.statuses.get_all(found.uid, "免伤")):
            if stat.shared_key is None and stat.duration is not None \
                    and stat.duration["unit"] == "受击" and stat.duration["left"] == 1:
                engine.remove_status_instance(found.uid, stat, source)
                engine.consume_status(owner.uid, "危机信号", source)
                return
        points = engine.counter(found.uid, "格挡之力")
        if points > 0:
            engine.add_counter(found.uid, "格挡之力", -min(points, 400), source)
            engine.consume_status(owner.uid, "危机信号", source)
    elif name == "独立计时触发":
        # 「前N个大回合开始时各挂一份、每份持续M个完整回合」：逐份结算持有者身上的每个计时实例，
        # 每份各把 effects 应用一次，然后把该份的剩余份数减 1（用完移除）。
        # 计时实例不带 duration，由这里唯一负责倒计时，避免与状态的按回合计时重复递减。
        for uid in targets:
            for timer in list(engine.statuses.get_all(uid, effect["name"])):
                if effect.get("selector") is None:
                    picked = [uid]
                else:
                    from .plugins import select
                    picked = select(effect["selector"], {}, ctx, engine.units)
                # fire_at：只在该份计时经过的第几个完整回合（含获得它的那个）结算效果，其余回合只倒计时
                left_before = timer.params.get("独立计时的完整回合数", effect["turns"])
                elapsed = effect["turns"] - left_before + 1
                gate = effect.get("if")
                fired = "fire_at" not in effect or elapsed in effect["fire_at"]
                if fired and gate is not None:
                    from .plugins import matches
                    fired = matches(gate, ctx)
                if fired:
                    for sub in effect["effects"]:
                        if picked:
                            apply_effect(engine, sub, picked, ctx, source)
                turns = left_before - 1
                timer.params["独立计时的完整回合数"] = turns
                if turns <= 0:
                    engine.remove_status_instance(uid, timer, source)
                else:
                    engine._emit({"type": "状态", "unit": uid, "name": timer.name,
                                  "outcome": "独立计时", "left": turns, "source": source})
    elif name == "属性加成":
        for uid in targets:
            for stat in STAT_GROUPS[effect["stat"]]:
                engine.add_bonus(uid, stat, effect["value"], effect.get("mode", "flat"), source,
                                 unique=effect.get("unique"))
    elif name in ("伤害提升", "受伤减少"):
        for uid in targets:
            engine.add_bonus(uid, name, effect["value"], "flat", source, zone=effect.get("zone"))
    elif name == "最终减伤":
        for uid in targets:
            engine.add_final_down(uid, effect["value"], source)
    elif name == "暴伤提升":
        for uid in targets:
            engine.add_bonus(uid, name, effect["value"], "flat", source)
    elif name == "随机增伤":
        for uid in targets:
            engine.add_random_up(uid, effect["min"], effect["max"], source)
    elif name == "改气势":
        for uid in targets:
            cost = effect.get("cost")
            if cost is not None:
                if cost["kind"] != "抵抗之力":
                    raise PluginError("改气势的 cost 只支持抵抗之力")
                if engine.pay_power(uid, "抵抗之力", cost["value"], source):
                    continue
            delta = max(0, engine.rules["ult_threshold"] - engine.units[uid].vigour) if effect.get("to_full") else effect["value"]
            engine.change_vigour(uid, delta, source)
    elif name == "改阵营资源":
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        delta = effect["value"]
        if effect.get("value_from_action_multiplier"):
            # 「获得等于本次攻击伤害倍率的[X]」：读引擎只读字段（含技能倍率提升与出手前强化倍率），
            # 没有直接攻击的出手（辅助技等）记 0
            multiplier = getattr(engine, "current_action_multiplier", None)
            delta = 0 if multiplier is None else int(math.floor(round(multiplier * 100, 6)))
        if effect.get("halve_unless_element") is not None and delta > 0:
            owner = ctx.get("owner")
            element = str((owner.spec or {}).get("element")) if owner is not None else None
            if element != str(effect["halve_unless_element"]):
                delta = delta // 2
        holder_cap = effect.get("holder_cap")
        if holder_cap is not None and delta > 0:
            owner = ctx.get("owner")
            if owner is None:
                engine.unsupported("按持有者额度增加阵营资源时缺少持有者", source)
                return
            remaining = holder_cap["value"] - engine.counter(owner.uid, holder_cap["name"])
            delta = min(delta, max(0, remaining))
            if delta:
                engine.add_counter(owner.uid, holder_cap["name"], delta, source)
        if effect.get("per_target"):
            # 「每有1位攻击目标就降低敌阵N点通灵之魂」：按本次出手的目标数倍增
            delta = delta * len(set(ctx.get("targets") or ()))
        if effect.get("set"):
            before = engine.resources.get(team, {}).get(effect["resource"], {}).get("value", 0)
            delta -= before
        if not delta and (effect.get("value_from_action_multiplier") or effect.get("holder_cap")):
            # 新积木的 0 获得（辅助技、额度用完）不写 0 变化日志；旧写法照旧记录
            return
        engine.change_resource(team, effect["resource"], delta, source)
    elif name == "吸收阵营资源":
        enemy_team = 1 - ctx["team"]
        current = engine.resources.get(enemy_team, {}).get(effect["resource"], {}).get("value", 0)
        if "value_from_team_count" in effect:
            count_spec = effect["value_from_team_count"]
            count = sum(1 for unit in engine.units.values()
                        if unit.team == ctx["team"] and count_spec["tag"] in unit.tags
                        and (unit.alive or not count_spec["alive"]))
            value = min(count, count_spec["max"])
        else:
            value = effect["value"]
        amount = min(value, max(0, current))
        if amount:
            engine.change_resource(enemy_team, effect["resource"], -amount, source)
            engine.change_resource(ctx["team"], effect["resource"], amount, source)
    elif name == "按状态种类加阵营资源":
        owner, statuses = ctx.get("owner"), ctx.get("statuses")
        names = set()
        if owner is not None and statuses is not None:
            names = {status.name for status in statuses.all(owner.uid)
                     if set(effect["tags_all"]) <= status.tags
                     and (not effect["tags_any"] or set(effect["tags_any"]) & status.tags)}
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        if names:
            engine.change_resource(team, effect["resource"], len(names), source)
    elif name == "吸收":
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("场景插件的吸收效果没有持有者", source)
            return
        for uid in targets:
            target = engine.units[uid]
            if effect["what"] == "暴击率":
                current = (target.panel.get("暴击率") or 0) + target.mod("暴击率")
                amount = min(effect["max"], max(0, current))
                if amount:
                    engine.add_bonus(uid, "暴击率", -amount, "flat", source)
                    engine.add_bonus(owner.uid, "暴击率", amount, "flat", source)
            else:
                amount = min(effect["max"], engine.counter(uid, "格挡之力"))
                if amount:
                    engine.add_counter(uid, "格挡之力", -amount, source)
                    engine.add_counter(owner.uid, "格挡之力", amount, source)
    elif name == "按克制倍率降魂":
        # 2026-12-04 Wave 15（F2）：累计器现在存的是「技能倍率 × 克制 × 暴击 × 格挡」的浮点和
        # （各项都是 0.5 / 1.5 / 2.0 这类二进制可表示值的乘积，仍会出现 3.9999999999999996 一类的
        # 末位误差）。先 round 到 9 位再 floor，避免 6.0 被截成 5.999…→ 少算一整档。
        value = math.floor(round(engine.current_restrained_multiplier / effect["per"], 9))
        if value > 0:
            engine.change_resource(1 - ctx["team"], "通灵之魂", -value, source)
    elif name in ("百分比伤害", "毁灭伤害"):
        owner = ctx.get("owner")
        race_ids = effect.get("by_race") or effect.get("actor_race")
        if race_ids:
            # 「受到敌阵灵初噩礼丝120%双攻最大值的毁灭伤害」：伤害来源按指定本体的存活单位确定
            # （写 allow_dead_source 才允许退到已阵亡的同一本体单位，见 _unit_of_race）
            actor = _unit_of_race(engine, race_ids, ctx["team"],
                                  allow_dead=bool(effect.get("allow_dead_source")),
                                  enemy_only=bool(effect.get("enemy_only")))
            if actor is None:
                engine.unsupported("找不到本体 %s 的存活单位，无法结算毁灭伤害"
                                   % "、".join(str(r) for r in race_ids), source)
                return
            owner = actor
        if owner is None:
            engine.unsupported("场景插件的%s没有攻击者" % name, source)
            return
        # split_total 的分摊分母在整批结算前一次性快照存活目标数：
        # 既排除开结算前已阵亡的目标，也避免循环内前一位被打死后拉高后一位分到的倍率
        # （2026-11-20 L4 收官 A 组 U-split；回归锁 tests/sim/test_l4_closure.py）。
        split_alive_count = (sum(1 for u in targets if engine.units[u].alive)
                             if name == "毁灭伤害" and effect.get("split_total") else 0)
        for uid in targets:
            if name == "毁灭伤害":
                if "value_from_hit" in effect:
                    multiplier = (ctx.get("event_hit") or {}).get("multiplier")
                    if multiplier is None:
                        engine.unsupported("本次受击事件没有攻击倍率，无法计算毁灭伤害", source)
                        continue
                    amount = math.floor(multiplier * 100 * effect["value_from_hit"]["multiplier_pct"])
                    engine.destroy(owner.uid, uid, amount, source)
                elif "rate_of_hit" in effect or effect.get("value_of_hit"):
                    multiplier = (ctx.get("event_hit") or {}).get("multiplier")
                    if multiplier is None:
                        engine.unsupported("本次受击事件没有攻击倍率，无法计算毁灭伤害", source)
                        continue
                    if effect.get("value_of_hit") and "min_rate_of_hit" in effect:
                        # 「等于本次攻击伤害N%的毁灭伤害，且至少为本体攻击伤害倍率乘以M点」（[杀神戮魂]）：
                        # 本体倍率按百分数取（800% 取 800），两者取大；缺战报伤害值时只用倍率下限
                        base = ctx.get("event_damage")
                        if base is None:
                            base = getattr(engine, "last_predicted_damage", None)
                        low = multiplier * 100 * effect["min_rate_of_hit"]
                        amount = max(math.floor((base or 0) * (effect.get("rate_of_hit") or 0)), low)
                        engine.destroy(owner.uid, uid, math.floor(amount), source,
                                       notes=["本次攻击伤害 %s × %s%% 与倍率下限 %s 取大"
                                              % (base, (effect.get("rate_of_hit") or 0) * 100, low)])
                    elif effect.get("value_of_hit"):
                        if ctx.get("event_damage") is None:
                            engine.unsupported("本次受击事件没有伤害值，无法计算元素环链", source)
                            continue
                        engine.destroy(owner.uid, uid, max(ctx["event_damage"], multiplier * 100 * 10000), source)
                    else:
                        # 区分同插件里的固定倍率效果与受击倍率效果，来源仍保留完整插件ID。
                        hit_source = "受击倍率毁灭伤害·" + (source[3:] if source.startswith("插件 ") else source)
                        engine.destroy_rate(owner.uid, uid, multiplier * effect["rate_of_hit"], hit_source)
                elif "rate" in effect:
                    rate = effect["rate"]
                    if effect.get("split_total") and split_alive_count:
                        rate /= split_alive_count
                    engine.destroy_rate(owner.uid, uid, rate, source, of=effect.get("of", "双攻"))
                else:
                    engine.destroy(owner.uid, uid, effect["value"], source)
            else:
                engine.strike(owner.uid, uid, effect["multiplier"], source)
    elif name == "加状态":
        shared_key = (engine.new_shared_status_pool(source, effect["name"], effect["shared"],
                                                   unit=effect.get("shared_unit"))
                      if "shared" in effect else None)
        params_from_count = effect.get("params_from_count")
        count_value = None
        if params_from_count is not None:
            # 「持续x个敌阵完整回合；x=己阵拥有[免疫之力]的精灵数量」：发放时按阵营里存活且持有该状态的
            # 数量填写参数；数量为 0 时不发放（影月幽华 6989 超杀，待验证）
            team = ctx["team"] if params_from_count["side"] == "己阵" else 1 - ctx["team"]
            count_value = sum(1 for unit in engine.units.values()
                              if unit.team == team and unit.alive
                              and engine.statuses.has(unit.uid, params_from_count["status"]))
            if count_value <= 0:
                return
        for uid in targets:
            params = dict(effect.get("params") or {})
            if params_from_count is not None:
                params[params_from_count["field"]] = count_value
            boost = effect.get("slot_boost")
            if boost is not None and engine.units[uid].slot in boost["owner.slot_in"]:
                # 「若位于第N纵列，则强化至…」：持有者在该纵列的格子编号里就换成强化后的参数
                params.update(boost["params"])
            if effect.get("params_if"):
                from .plugins import matches
                for conditional in effect["params_if"]:
                    if matches(conditional["if"], ctx):
                        params.update(conditional["params"])
                        break
            if effect["name"] == "疗愈衰减":
                owner = ctx.get("owner")
                if effect.get("source_race"):
                    # 来源不是持有者本人（[冥翼诅咒]给同纵列精灵的[疗愈衰减·45%]按灵初艾希的面板生命算）
                    owner = _unit_of_race(engine, effect["source_race"], ctx["team"]) or owner
                base = engine.known_base_hp(owner.uid) if owner is not None else None
                if base is None:
                    engine.unsupported("效果来源没有基础生命值上限，无法计算疗愈衰减", source)
                    continue
                params["amount"] = math.floor(base * params["value"])
            elif effect["name"] == "死亡复生" and "base_hp" not in params:
                # 词条说明：恢复值 = 效果来源精灵基础生命值上限 × 比例；来源没有面板时沿用持有者自身（旧行为）
                owner = ctx.get("owner")
                base = engine.known_base_hp(owner.uid) if owner is not None else None
                if base is not None:
                    params["base_hp"] = base
            fallback = None
            cost = effect.get("cost")
            if (cost is not None and effect["name"] == "强化消除"
                    and (effect.get("charges") or 1) > 1):
                # 「N 次[强化消除]（目标可消耗 M 点[抵抗之力]令该效果无效）」：抵抗之力按点**逐份**判定，
                # 不能只判一次就把整条 N 份吞掉。见 _apply_charge_wise_status 的注释与真机证据。
                _apply_charge_wise_status(engine, effect, uid, ctx, source)
                continue
            if cost is not None:             # 强化之力：够才生效；抵抗之力：够则令效果无效
                mode, fallback = _power_cost_branch(engine, cost, uid, source)
                if mode == "skip":
                    continue                 # 二元族抵消 / 强化之力付不起 / 降级族 type=none
                if mode == "replace":        # 降级族「换效果」：原状态不落，改落 fallback.effects
                    _apply_fallback_effects(engine, fallback, uid, ctx, source)
                    continue
                # mode == "params"（降级族「换数值」）不在这里合并：params 还要经过
                # params_from_count / slot_boost / params_if / 疗愈衰减 amount / panel_param 等派生赋值，
                # 提前合并会被派生值静默覆盖（审查 R2）。合并点见下方「降级数值最后覆盖」。
            duration = effect.get("duration")
            upgrade = effect.get("upgrade")
            if upgrade is not None and engine.pay_power(uid, upgrade["kind"], upgrade["value"], source):
                duration = None
            if effect.get("permanent"):
                duration = None                  # 「永久获得[X]」：不写持续时间（[最速之矛]）
            panel_param = effect.get("panel_param")
            if panel_param is not None:
                owner = ctx.get("owner")
                value = owner.panel.get(panel_param["stat"]) if owner is not None else None
                if value is None:
                    engine.unsupported("效果来源没有%s面板，无法计算状态参数" % panel_param["stat"], source)
                    continue
                params["value"] = math.floor(value * panel_param["factor"])
            if fallback is not None:
                # 降级族「换数值」：所有派生赋值（params_from_count / slot_boost / params_if /
                # 疗愈衰减 amount / 死亡复生 base_hp / panel_param）都算完之后，再用 fallback.params
                # 覆盖满效果参数（只覆盖 fallback 里出现的键，其余一律继承满效果；审查 R2）。
                params.update(fallback["params"])
            status = Status(effect["name"], source, stacks=effect.get("stacks", 1),
                            max_stacks=effect.get("max_stacks"), charges=effect.get("charges"),
                            duration=duration, tags=effect.get("tags") or (), params=params,
                            shared_key=shared_key,
                            stack_duration=bool(effect.get("stack_duration")))
            if effect.get("record_source") and ctx.get("owner") is not None:
                status.params["source_uid"] = ctx["owner"].uid
            if effect.get("gain_counter"):
                params["gain_counter"] = effect["gain_counter"]
            outcome = engine.add_status(uid, status, source)
            if effect.get("gain_counter") and outcome != "immune":
                engine.add_counter(uid, effect["gain_counter"], 1, source)
        if shared_key is not None:
            engine.discard_empty_shared_status_pool(shared_key)
    elif name == "移除状态":
        for uid in targets:
            if effect.get("from_owner"):
                # 「令这4位精灵失去[伤害提升·40%]」：只移除效果来源（owner）发放的那几份。
                # Phase 3 batch1 补充：发放时没写 record_source（没有 params.source_uid）的状态，
                # 追加「status.source 与本次触发来源一致、且接收者就是持有者自己」这一条退路——
                # 7712/7704 的「出手开始，清除自身施加的[变身]」既不会误伤队友（uid 必须是 owner 自己），
                # 也不会误伤别的插件/敌方施加的同名状态（source 必须逐字相同）。
                owner = ctx.get("owner")
                if owner is None:
                    continue
                for status in [s for s in engine.statuses.get_all(uid, effect["name"])
                               if s.params.get("source_uid") == owner.uid
                               or (s.params.get("source_uid") is None
                                   and s.source == source and uid == owner.uid)]:
                    engine.remove_status_instance(uid, status, source)
                continue
            if effect.get("prefix"):
                for status_name in [s.name for s in engine.statuses.all(uid)
                                    if s.name.startswith(effect["name"])]:
                    engine.remove_status(uid, status_name, source)
                continue
            if "charges" in effect:
                # 只递减一份的次数（「经过N个敌阵完整回合后移除」）；次数用完时整份移除
                if not engine.statuses.consume(uid, effect["name"], effect["charges"]):
                    continue
            if "value" in effect:
                # 只移除参数值相同的状态实例（[强化消除]只认[受伤降低·10%]与[伤害提升·25%]），
                # 不同来源同值时取最早获得的那份
                target = next((s for s in engine.statuses.get_all(uid, effect["name"])
                               if s.params.get("value") == effect["value"]), None)
                if target is None:
                    continue
                engine.remove_status_instance(uid, target, source)
                continue
            engine.remove_status(uid, effect["name"], source)
    elif name == "按顺序移除状态":
        # 「移除[A]或[B]」：按顺序做第一项能做的，只移除一份
        for uid in targets:
            for option in effect["options"]:
                match = next((s for s in engine.statuses.get_all(uid, option["name"])
                              if "value" not in option or s.params.get("value") == option["value"]), None)
                if match is None:
                    continue
                engine.remove_status_instance(uid, match, source)
                break
    elif name == "有状态时":
        # 「…则移除…」：只有在目标单位仍持有该状态时才执行后续积木
        for uid in targets:
            if engine.statuses.has(uid, effect["name"]):
                for nested in effect["effects"]:
                    apply_effect(engine, nested, [uid], ctx, source)
    elif name == "条件执行":
        # 「（若<条件>，则…）」：条件按当前上下文判定，成立时才对同一批目标执行 effects
        from .plugins import matches
        # 条件不成立时执行 otherwise（「A 或 B」写成 if A … otherwise 条件执行 B，保证只结算一次）
        branch = effect["effects"] if matches(effect["if"], ctx) else (effect.get("otherwise") or ())
        for nested in branch:
            apply_effect(engine, nested, targets, ctx, source)
    elif name == "对选择器执行":
        # 换一个目标选择器执行嵌套积木（第 4 批 G3）：与所在触发器的目标互不影响
        from .plugins import select
        picked = select(effect["selector"], {}, ctx, engine.units)
        if not picked:
            return
        for nested in effect["effects"]:
            apply_effect(engine, nested, picked, ctx, source)
    elif name == "清空灵盾":
        for uid in targets:
            unit = engine.units[uid]
            if unit.shield > 0:
                amount = unit.shield
                engine.lose_shield(uid, amount, source)
    elif name == "衰减状态参数":
        # 「每5个己阵完整回合结束后，数值衰减20%，最低衰减至20%」（7720 天命）。
        # 计数存在**每个状态实例自己的 params** 里（_decay_turns），状态到期/被驱散即随状态消失。
        # 通灵立即回合（额外完整回合）不算「己阵完整回合」：与 psychic_runtime._is_immediate_turn 同一判定。
        if _is_immediate_turn(engine):
            return
        key = effect.get("param_key") or "value"
        every = effect.get("every_turns", 1)
        floor = effect["min"]
        # 只衰减指定来源的实例（可选）：7720 天命只削弱自己挂的那份[受伤降低·60%]，
        # 别处给的[受伤降低·30%]/[受伤降低·10%] 不该被它一起削（Phase 4 P1-2）。
        only_source = effect.get("source")
        for uid in targets:
            for status in engine.statuses.get_all(uid, effect["name"]):
                if only_source is not None and status.source != only_source:
                    continue
                params = status.params if isinstance(status.params, dict) else {}
                if not isinstance(status.params, dict):
                    status.params = params = {}
                turns = int(params.get("_decay_turns", 0)) + 1
                params["_decay_turns"] = turns
                if turns % every:
                    continue
                current = params.get(key, 0.0) or 0.0
                # 已经到（或低于）下限就不再往「max(floor, …)」里抬：否则外部给的更低数值
                # 会被这里**反向抬高**到 min（Phase 4 P1-2）
                if float(current) <= floor:
                    continue
                value = max(floor, round(float(current) - effect["step"], 10))
                if value == current:
                    continue
                params[key] = value
                engine._emit({"type": "效果", "effect": "衰减状态参数", "unit": uid,
                              "name": effect["name"], "key": key, "from": current, "to": value,
                              "turns": turns, "source": source})
    elif name in ("加灵盾", "回血"):
        healee = None
        if name == "回血" and effect.get("by_race"):
            # 「恢复灵初X 50% 基础生命值上限的生命值」：按指定本体的单位定位接收者与治疗基数；
            # revive=True 时允许选中已阵亡的指定本体并将其复活（2026-11-27 真机 v27-r2-a1/a2 实证：[光影轮回之门]
            # 敌阵修诺阵亡「否则」支先复活阵亡敌修诺至 50% 基础生命上限，再结算 100% 毁灭伤害）。
            healee = _unit_of_race(engine, effect["by_race"], ctx["team"],
                                   allow_dead=bool(effect.get("revive")),
                                   enemy_only=bool(effect.get("enemy_only")))
            if healee is None:
                engine.unsupported("找不到本体 %s 的%s单位，无法结算回血"
                                   % ("、".join(str(r) for r in effect["by_race"]),
                                      "可用" if effect.get("revive") else "存活"), source)
                return
            targets = [healee.uid]
        for uid in targets:
            if "value" in effect:
                amount = effect["value"]
            elif name == "回血" and "base_hp_rate_by_target_hp" in effect:
                unit = engine.units[uid]
                rates = effect["base_hp_rate_by_target_hp"]
                # 分档只看**被治疗者自己**的当前生命比例（与 base 无关：base 只决定「按谁的基础生命算量」）
                ratio = unit.hp / float(unit.max_hp) if unit.max_hp > 0 else 0
                rate = rates["at_or_below"] if ratio <= rates["threshold"] else rates["above"]
                # 2026-12-03 Wave12 Batch A：分档分支此前没读 `base`，与 base_hp_rate 分支口径不一致。
                # 原文「恢复**自身**X%基础生命值上限」（6501 爱心梦之队触发器 #2）要求按效果来源（owner）
                # 的基础生命；补上后与 base_hp_rate 分支同一套解析（base 缺省仍取被治疗者自己）。
                base_uid = uid
                based_on = effect.get("base")
                if based_on is not None:
                    base_unit = ctx.get(based_on)
                    if base_unit is None:
                        engine.unsupported("插件效果来源缺少单位（%s），无法计算回血" % based_on, source)
                        continue
                    base_uid = base_unit.uid
                base = engine.known_base_hp(base_uid)
                if base is None:
                    engine.unsupported("%s 没有基础生命值上限，无法计算回血" % base_uid, source)
                    continue
                amount = math.floor(base * rate)
            elif name == "加灵盾" and "value_from_hit" in effect:
                multiplier = (ctx.get("event_hit") or {}).get("multiplier")
                if multiplier is None:
                    engine.unsupported("本次受击事件没有攻击倍率，无法计算灵盾值", source)
                    continue
                amount = math.floor(multiplier * 100 * effect["value_from_hit"]["multiplier_pct"])
            elif name == "加灵盾" and "target_block_power" in effect:
                # 「x点灵盾值（x等于目标持有的[格挡之力]乘以5000）」：按每个目标当前的格挡之力计算
                amount = engine.counter(uid, "格挡之力") * effect["target_block_power"]
            elif name == "加灵盾" and "value_from_sacrifice" in effect:
                # 「献祭至多50%基础生命值上限的生命值，获得**3倍**灵盾值」（[爆浆魔能] 7698）：
                # 倍率乘同一触发器里「献祭至多比例生命」产出的实际献祭量
                sacrificed = ctx.get("sacrifice") or 0
                if sacrificed <= 0:
                    engine.unsupported("本次事件没有献祭量，无法计算灵盾值", source)
                    continue
                amount = int(round(sacrificed * effect["value_from_sacrifice"]))
            else:
                base_uid = uid
                based_on = effect.get("base")
                if based_on is not None:
                    base_unit = ctx.get(based_on)
                    if base_unit is None:
                        if based_on == "owner":
                            message = "插件效果来源缺少单位（owner），无法计算%s" % name
                        else:
                            message = "插件效果缺少单位（%s），无法计算%s" % (based_on, name)
                        engine.unsupported(message, source)
                        continue
                    base_uid = base_unit.uid
                base = engine.known_base_hp(base_uid)
                if base is None:
                    if based_on is not None:
                        engine.unsupported("效果来源 %s 没有基础生命值上限，无法计算%s" % (base_uid, name), source)
                    else:                    # 没有面板：开战生命上限含关卡加成，不能当基础生命
                        engine.unsupported("%s 没有基础生命值上限（无面板），无法计算%s" % (uid, name), source)
                    continue
                rate = effect["base_hp_rate"]
                if name == "加灵盾" and effect.get("split_total") and targets:
                    # 2026-12-07（7722 圣冕黄金龙尊失真修复）：官方「合计获得 X% 基础生命值上限的
                    # 灵盾值」是**整数百分比**分摊——先把 X 除以存活数取整成整数百分比，再乘基础生命：
                    # 每单位 = floor(基础生命 × floor(X×100 / 存活数) / 100)。
                    # 证据（7722 基础生命 4280289）：8 人 floor(350/8)=43% → 1840524
                    # （今日 bi_44868936126 第 1/2 大回合 ab_shps）、5 人 70% → 2996202（同场变身段）、
                    # 3 人 116% → 4965135（2026-12-04 A2/A3）、2 人 175% → 7490505（2026-12-04 A1）。
                    # 旧写法 floor(基础生命 × X / 存活数) 在 3 人及以上偏高（3 人 4993670，+0.57%），
                    # 与 2026-12-04 简报里记的「引擎口径缺口」是同一处。
                    unit_rate_pct = math.floor(rate * 100 / len(targets))
                    amount = math.floor(base * unit_rate_pct / 100)
                else:
                    amount = math.floor(base * rate)
            if name == "加灵盾":
                engine.add_shield(uid, amount, source)
            else:
                engine.heal(uid, amount, source, revive=effect.get("revive", False))
    elif name == "重新触发状态获得":
        for uid in targets:
            engine.refire_status_gain(uid, effect["name"])
    elif name == "加单位标签":
        for uid in targets:
            unit = engine.units[uid]
            unit.tags.add(effect["tag"])
            if effect["tag"] not in unit.spec["tags"]:
                unit.spec["tags"].append(effect["tag"])
            engine._emit({"type": "单位标签", "unit": uid, "tag": effect["tag"], "source": source})
    elif name == "增加强化之力上限":
        for uid in targets:
            unit = engine.units[uid]
            old_cap = unit.panel.get("强化之力") or 0
            new_cap = old_cap + effect["value"]
            unit.panel["强化之力"] = new_cap
            before = engine.powers.get((uid, "强化之力"), 0)
            after = min(new_cap, before + effect["value"])
            engine.powers[(uid, "强化之力")] = after
            engine._emit({"type": "力量上限", "unit": uid, "name": "强化之力", "before": before,
                          "after": after, "cap": new_cap, "source": source})
    elif name == "额外出手":
        times = effect.get("times", 1)
        for uid in targets:
            if effect["kind"] == "连携":
                # 连携按份数发放：状态上的「可触发次数」是获得量，按实际份数发放
                status = engine.statuses.get(uid, "连携")
                given = min(times, status.charges) if (
                    status is not None and status.charges is not None) else times
                engine.grant_extra_action(uid, "连携", source, times=max(1, int(given)))
                continue
            engine.grant_extra_action(uid, effect["kind"], source, times=times)
    elif name == "额外回合":
        for uid in targets:
            engine.grant_extra_turn(engine.units[uid].team, uid, effect["when"], source)
    elif name == "改计数":
        # unique_actor：「累计N位不同精灵」按行动者去重（同一阵营、同一计数名里同一位行动者只计一次）。
        # 2026-11-24 M4-5 G3：英雄技 307602「己阵累计4位不同精灵释放超杀后」——旧写法按次数累计，
        # 同一只精灵连放 4 次超杀也会触发，与原文的「4位不同精灵」不符。
        unique_actor = bool(effect.get("unique_actor"))
        actor = ctx.get("actor") if unique_actor else None
        if unique_actor and actor is None:
            engine.unsupported("「不同精灵」计数缺少行动者，无法计入", source)
            return
        actors = None
        if unique_actor:
            actors = engine.counter_actors.setdefault((ctx.get("team"), effect["name"]), set())
            if effect.get("set"):
                actors.clear()           # 计数被重置成指定值时，已计入的行动者名单一并清空
        for uid in targets:
            if actors is not None:
                if actor.uid in actors:
                    continue             # 同一位行动者只计一次
                actors.add(actor.uid)
            delta = effect["value"]
            panel_value = effect.get("panel_value")
            if panel_value is not None:
                owner = ctx.get("owner")
                value = owner.panel.get(panel_value["stat"]) if owner is not None else None
                if value is None:
                    engine.unsupported("效果来源没有%s面板，无法计算计数" % panel_value["stat"], source)
                    continue
                delta += math.floor(value * panel_value["factor"])
            if "value_from_hit" in effect:
                hit = ctx.get("event_hit") or {}
                multiplier = hit.get("multiplier")
                if effect["value_from_hit"] != "multiplier_pct" or multiplier is None:
                    engine.unsupported("本次受击事件没有攻击倍率，无法增加计数", source)
                    continue
                delta += multiplier * 100
            if effect.get("value_from_shield_loss"):
                # 「累计减少的灵盾值」（[钥启神光]）：按本次「灵盾减少」事件的实际减少量累加
                delta += max(0, ctx.get("event_shield_loss") or 0)
            if effect.get("value_from_destroy_event"):
                # 2026-12-04（H3b 闭环）：引擎在 destroy() 里补发「受到毁灭伤害」事件，
                # event_hit.multiplier = 本次毁灭的**技能倍率**（destroy_rate 透传）。官方
                # 「累计受到2000%倍率的…毁灭伤害」按技能文案倍率折算：rate × 100（100%+300% = 400）。
                # 定值毁灭没有倍率（rate=None）：按 0 安全跳过，不报 unsupported。
                rate = (ctx.get("event_hit") or {}).get("multiplier")
                if rate is not None:
                    delta += rate * 100
            if effect.get("value_from_destroy"):
                # 2026-12-03（A-2）：「攻击伤害与毁灭伤害」合计口径（307616 碧穹王誓）。
                # 毁灭伤害走 engine.destroy，不发「受击后」事件，本钩子拿不到它的倍率；
                # 引擎在 _note_destroy_points 里记了累计值，这里按「自上次读取以来的新增量」
                # 计入，避免同一笔毁灭在多次受击后里被重复累加。
                points = getattr(engine, "destroy_points", {}) or {}
                _tgt = ctx.get("target")
                row = points.get(getattr(_tgt, "uid", None)) or {}
                total = float(row.get("total_pct") or 0.0)
                consumed = float(row.get("consumed_pct") or 0.0)
                if total > consumed:
                    delta += total - consumed
                    row["consumed_pct"] = total
            if effect.get("set"):                # 设为指定值（例如大回合开始清空点数）
                delta = effect["value"] - engine.counter(uid, effect["name"])
            engine.add_counter(uid, effect["name"], delta, source, cap=effect.get("cap"))
    elif name == "累计伤害触发":
        if effect.get("damage") == "含灵盾":
            # 「单次 = 一段受击的伤害，含被灵盾吸收的部分」（盖西瑞[沉梦初醒]）
            points = int(round(max(0, ctx.get("event_damage") or 0)
                               + max(0, ctx.get("event_shield_loss") or 0)))
        else:
            multiplier = (ctx.get("event_hit") or {}).get("multiplier")
            if multiplier is None:
                engine.unsupported("本次受击事件没有攻击倍率，无法累计伤害", source)
                return
            points = int(round(multiplier * 100))
        for uid in targets:
            before = engine.counter(uid, effect["counter"])
            total = before + points
            if effect.get("reset_excess"):
                # 这类词条每次跨过阈值只结算一次，并清空累计值，不保留本段溢出。
                times = 1 if total >= effect["threshold"] else 0
                remainder = 0 if times else total
            else:
                times, remainder = divmod(total, effect["threshold"])
            if remainder != before:
                engine.add_counter(uid, effect["counter"], remainder - before, source)
            used_key = effect["counter"] + "·已触发"
            used = engine.counter(uid, used_key)
            times = min(times, max(0, effect["max_triggers"] - used))
            if times:
                engine.add_counter(uid, used_key, times, source, cap=effect["max_triggers"])
                for _ in range(times):
                    for nested in effect["effects"]:
                        apply_effect(engine, nested, [uid], ctx, source)
    elif name == "生命上限提升":
        for uid in targets:
            engine.raise_max_hp(uid, effect["rate"], source)
    elif name == "消耗状态":                    # 用掉 n 次（次数用完或没有次数的状态整份移除）
        targets = _consume_targets(effect, targets, ctx)
        for uid in targets:
            status = engine.statuses.get(uid, effect["name"])
            if status is None:
                continue
            n = effect.get("n", 1)
            if status.charges is None:
                # 没有「可触发次数」的状态按层数消耗（[同调灵力]这类点数状态）
                status.stacks -= n
                if status.stacks <= 0:
                    engine.remove_status_source(uid, effect["name"], status.source, source)
                else:
                    engine._emit({"type": "效果", "effect": "消耗状态", "unit": uid,
                                  "name": effect["name"], "stacks": status.stacks, "source": source})
                continue
            engine.consume_status(uid, effect["name"], source, n)
    elif name == "结算欣欣蒸荣":
        # 行动者身上的词条（欣欣蒸荣 / 圣庭之种）结算：效果来源存活则给 1 次连携，否则改为回 100 万生命（可复活）
        owner, actor = ctx.get("owner"), ctx.get("actor")
        if owner is None or actor is None:
            engine.unsupported("词条结算缺少持有者或行动者", source)
            return
        reward = owner
        if effect.get("target") == "caster":
            reward = engine.units.get((ctx.get("params") or {}).get("caster"))
            if reward is None:
                engine.unsupported("词条结算找不到效果来源（施放者）", source)
                return
        if reward.alive:
            engine.grant_extra_action(reward.uid, "连携", source)
        else:
            engine.heal(reward.uid, 1000000, source, revive=True)
        engine.consume_status(actor.uid, effect.get("name") or "欣欣蒸荣", source)
    elif name == "变为克制属性":                # 选中的单位变为克制事件目标（ctx target，默认）的属性
        of_key = effect.get("of", "target")
        other = ctx.get(of_key)
        if other is None:
            # 出手前若本次出手没有攻击目标（例如辅助技能或空目标战报记录），静默跳过不报 unsupported
            if of_key == "target" and ctx.get("actor") is not None and not engine.current_targets:
                return
            engine.unsupported("变为克制属性没有事件目标", source)
            return
        for uid in targets:
            original = engine.units[uid].element
            engine.switch_to_restrain(uid, other.uid, source)
            if effect.get("duration") and engine.units[uid].element != original:
                # 「变为克制…的属性（持续1次出手）」（[元素变化·进攻]）：该次出手结束后变回原属性
                engine.pending_element_restores.append(
                    {"uid": uid, "original": original, "duration": effect["duration"], "source": source})
    elif name == "创建伴生":                    # 开战创建伴生单位（克隆体、异灵，规格第二节）：targets 为持有者
        from .plugins import select as select_units
        for uid in targets:
            source_uid = None
            if effect["kind"] == "克隆":
                picked = select_units(effect.get("source") or "敌阵同横排首位", {}, ctx, engine.units)
                if not picked:
                    engine.unsupported("克隆没有可克隆的敌方精灵", source)
                    continue
                source_uid = picked[0]
            virtual = effect.get("virtual_contract")
            if isinstance(virtual, dict):        # {被克隆的种族: 虚拟契约种族}：只参与契约种族判断（克隆极 → 元素极 7396）
                source_unit = engine.units.get(source_uid)
                races = {str(race) for race in (source_unit.spec.get("race_id"), source_unit.spec.get("base_race_id"))
                         } if source_unit is not None else set()
                virtual = next((value for key, value in virtual.items() if str(key) in races), None)
            engine.create_companion(uid, effect["kind"], source_uid=source_uid, virtual_contract=virtual,
                                    source=source)
    elif name == "变身":                        # 「变身为某单位」（规格第三节）：targets 为持有者，source 选择器给出来源单位
        from .plugins import select as select_units
        dead = tuple(unit.uid for unit in engine.units.values() if not unit.alive)
        for uid in targets:
            picked = select_units(effect["source"], {}, ctx, engine.units, allow_dead=dead)
            if not picked:
                engine.unsupported("变身没有可用的来源单位", source)
                continue
            engine.begin_morph(uid, picked[0], effect.get("until", "大回合"), source)
    elif name == "异灵超杀":                    # [异灵超杀]：targets 为持有者（规格第二节 A2）
        for uid in targets:
            engine.grant_alien_ultimate(uid, source)
    # ---- 2026-11-23 · 20261120 批次（规格 §3.1 E1–E7）----
    elif name == "按消耗分档":
        # 「通灵时，根据消耗通灵之魂的数量获得额外效果：消耗6点及以上…；消耗12点及以上…」：
        # 一次通灵可能同时满足多档，**所有**满足的档都执行（顺序 = 声明顺序），不是「取最高档」
        consumed = ctx.get("psychic_consumed")
        if consumed is None:
            engine.unsupported("本次事件没有通灵消耗量，无法分档", source)
            return
        from .plugins import select as select_units
        for tier in effect["tiers"]:
            if consumed < tier["min"]:
                continue
            tier_targets = targets
            if tier.get("selector"):
                tier_targets = select_units(tier["selector"], {}, ctx, engine.units)
                if not tier_targets:
                    continue
            for nested in tier["effects"]:
                apply_effect(engine, nested, tier_targets, ctx, source)
    elif name == "下一次出手强化":
        # 给持有者挂一次性「下 1 次出手改写」：攻击骨架用 skill，出手前按 pre 授予状态。
        # 复用既有的[强化出手]状态与 Engine._reinforced_skill 口径（无目标时不消耗）。
        for uid in targets:
            params = {"skill": dict(effect["skill"])}
            if effect.get("pre"):
                params["pre"] = dict(effect["pre"])
            engine.add_status(uid, Status("强化出手", source, params=params, tags=("灵初", "正面")), source)
    elif name == "按空位数创建伴生":
        # 「在自身的下N个空位上释放分身」：先数己阵空位，创建 min(空位, n) 个克隆；没有空位时执行 fallback
        from .plugins import select as select_units
        for uid in targets:
            free = engine.free_slots(engine.units[uid].team)
            count = min(len(free), effect["n"])
            if count <= 0:
                for nested in effect.get("fallback") or ():
                    apply_effect(engine, nested, [uid], ctx, source)
                continue
            source_uid = None
            if effect.get("source"):
                picked = select_units(effect["source"], {}, ctx, engine.units)
                if not picked:
                    engine.unsupported("没有可克隆的精灵，无法释放分身", source)
                    continue
                source_uid = picked[0]
            engine.create_companions(uid, effect["kind"], count, source_uid=source_uid, source=source)
    elif name == "献祭至多比例生命":
        # 「可献祭自身至多50%基础生命值上限的生命值，获得3倍灵盾值」：保留至少 1 点生命，
        # 实际献祭量写回 ctx（供同一触发器里后续的「加灵盾 value_from_sacrifice」取用）
        for uid in targets:
            unit = engine.units[uid]
            if not unit.alive or unit.hp <= 1:
                ctx["sacrifice"] = 0
                continue
            base = engine.known_base_hp(uid)
            if base is None:
                engine.unsupported("%s 没有基础生命值上限，无法计算献祭量" % uid, source)
                ctx["sacrifice"] = 0
                continue
            want = math.floor(base * effect["max_rate"])
            amount = min(max(0, want), unit.hp - 1)
            if amount <= 0:
                ctx["sacrifice"] = 0
                continue
            before = unit.hp
            unit.hp = before - amount
            ctx["sacrifice"] = amount
            engine._emit({"type": "效果", "effect": "献祭生命", "unit": uid,
                          "before": before, "after": unit.hp, "source": source})
    elif name == "累计克制触发":
        # 「己阵精灵每累计令N%攻击伤害触发属性克制，就…」：按段累加本次攻击的倍率（amount 可显式给出），
        # 每跨过 threshold 结算一次；per_round 时每个大回合最多触发 1 次（计数随大回合清零）
        amount = effect.get("amount")
        if amount is None:
            multiplier = (ctx.get("event_hit") or {}).get("multiplier")
            if multiplier is None:
                engine.unsupported("本次事件没有攻击倍率，无法累计克制", source)
                return
            amount = multiplier
        for uid in targets:
            key = effect["counter"]
            used_key = key + "·已触发"
            if effect.get("per_round"):
                used_key += "·第%d回合" % engine.round
            used = engine.counter(uid, used_key)
            if used >= effect["max_triggers"]:
                continue
            before = engine.counter(uid, key)
            total = before + amount
            if total < effect["threshold"]:
                engine.add_counter(uid, key, amount, source)
                continue
            engine.add_counter(uid, key, -before, source)      # 结算后清零（不保留本段溢出）
            engine.add_counter(uid, used_key, 1, source, cap=effect["max_triggers"])
            for nested in effect["effects"]:
                apply_effect(engine, nested, [uid], ctx, source)
    elif name == "溅射伤害":
        # 「下1次攻击后，令目标身后1位精灵受到[溅射伤害·50%]」：不吃格挡与暴击的单段结算
        from .plugins import select as select_units
        picked = select_units(effect.get("selector") or "目标身后1位精灵", {}, ctx, engine.units)
        if not picked:
            return
        for uid in picked:
            engine.splash(targets[0] if targets else uid, uid, rate=effect.get("rate"),
                          value=effect.get("value"), source=source)
    elif name == "按战斗时间结算":
        # 「前N个大回合／每N个完整回合」的通用计时器：累计到 every 的整数倍时执行 effects，超过 turns 后停止
        side = effect.get("side") or "己阵"
        team = ctx["team"] if side == "己阵" else 1 - ctx["team"]
        turns = engine.team_turns.get(team, 0)
        if turns <= 0 or turns > effect["turns"] or turns % effect["every"] != 0:
            return
        for nested in effect["effects"]:
            apply_effect(engine, nested, targets, ctx, source)
    elif name == "奇迹持有":                    # 开战持有自己的专属奇迹（词条「X之奇迹」）
        for uid in targets:
            engine.grant_own_miracle(uid, effect["miracle"], source)
    elif name == "奇迹共缔":                    # [灵初·奇迹共缔]：专属奇迹进释放顺序表，并给己阵其他五王
        for uid in targets:
            engine.bond_miracle(uid, source)
    elif name == "改属性":                      # 永久改为指定神属性（英雄技 307266）
        for uid in targets:
            engine.change_element(uid, effect["element"], source)
    elif name == "变为被克制属性":
        by = ctx.get(effect.get("by", "actor"))
        if by is None:
            engine.unsupported("变为被克制属性缺少克制方", source)
            return
        for uid in targets:
            engine.switch_to_restrained(uid, by.uid, source, temporary=bool(effect.get("duration")))
    elif name == "变为己阵最高战力神攻属性":
        for uid in targets:
            unit = engine.units[uid]
            candidates = [u for u in engine.units.values() if u.team == unit.team and base_job(u.spec.get("job")) == "神攻"]
            candidates.sort(key=lambda u: (-(u.spec.get("power_max") or 0), u.slot, u.uid))
            if candidates and candidates[0].element is not None:
                engine.change_element(uid, candidates[0].element, source)
    elif name == "减层":
        for uid in _consume_targets(effect, targets, ctx):
            engine.reduce_status_stacks(uid, effect["name"], 1, source)
    elif name == "通灵控制状态":
        # [命运渺远]/[命运骤临]：由 psychic_runtime 负责相抵、叠加与「立刻通灵」；
        # turns_step/turns_min 按 stage 计数逐次递减（「首次3个完整回合，之后每次减1」）
        from . import psychic_runtime
        owner = ctx.get("owner")
        turns = None
        if "turns" in effect:
            stage = effect.get("stage")
            count = engine.counter(owner.uid, stage) if stage is not None and owner is not None else 0
            turns = effect["turns"] + effect.get("turns_step", 0) * count
            turns = max(effect.get("turns_min", 0), turns)
            if stage is not None and owner is not None:
                engine.add_counter(owner.uid, stage, 1, source)
        for uid in targets:
            psychic_runtime.install_control(engine, uid, effect["name"], source, turns=turns)
    elif name == "加力量":
        # 「获得N点[抵抗之力]」：加到本大回合的力量池（引擎每个大回合开始按面板重设）
        for uid in targets:
            before = engine.powers.get((uid, effect["kind"]), 0)
            engine.powers[(uid, effect["kind"])] = before + effect["value"]
            engine._emit({"type": "力量", "unit": uid, "name": effect["kind"], "before": before,
                          "after": engine.powers[(uid, effect["kind"])], "source": source})
    elif name == "按阵营资源减少":
        # 「根据己阵当前通灵之魂数量，降低敌阵等量通灵之魂」：按 from 阵营的当前值扣 side 阵营
        from_team = ctx["team"] if effect.get("from", "己阵") == "己阵" else 1 - ctx["team"]
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        amount = engine.resources.get(from_team, {}).get(effect["resource"], {}).get("value", 0)
        if amount > 0:
            engine.change_resource(team, effect["resource"], -amount, source)
    elif name == "提升技能倍率":
        # 「超杀的攻击伤害倍率永久提升300%」（炎龙侠 7004 天命）：把该单位该类技能的每段倍率永久加上 value
        # （400% → 700%），独立运行与重放的伤害预测都在 Engine._execute 里读取
        for uid in targets:
            engine.add_skill_multiplier(uid, effect["kind"], effect["value"], source)
