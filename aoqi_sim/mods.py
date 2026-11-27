"""状态与条件携带的属性修正：限时的增减伤状态随状态到期失效，读取时按状态汇总。

状态的 params.value 是词条参数（如 [受伤降低·30%] → 0.3），修正值 = value × 层数；
同名状态的合计先截到官方词条写明的上限，再加到对应修正项。上限是否与英雄技、常驻加成
合并计算尚未验证（见 rules.RULE_STATUS「状态修正」）。

面板属性的百分比状态（如「双防提升」）由 `engine.UnitState.stat` 按比例读入；
特殊属性的百分比状态（如「暴击率提升」）由 `rules.judge` 的 `_p` 读入。

「条件修正」（积木「条件修正」，见 rules.RULE_STATUS「条件修正」）是整场挂在单位上、
按本次结算的条件决定是否生效的修正项，不会累加（`engine.add_conditional`）。
"""
from .jobs import BASE_JOBS, base_job

# 条件修正允许的修正项：攻击方（伤害提升、伤害降低、暴伤提升、暴击率、命中率、破击率）在
# `Engine._predict` 与 `rules.judge` 里读取，受击方（受伤减少、受伤提升、格挡率、防暴率、闪避率）同理。
# 「无视防御」是攻击方的比例（核心伤害里受击方有效防御 ×(1−比例)），
# 「无视格挡」是攻击方的开关（本次攻击不做格挡判定、也不消耗[格挡之力]）（撼空龙皇 7257 天命）。
MOD_KEYS = ("伤害提升", "伤害降低", "暴伤提升", "暴击率", "命中率", "破击率",
            "受伤减少", "受伤提升", "格挡率", "防暴率", "闪避率", "无视防御", "无视格挡")
# 条件修正的 when 支持的条件；不支持的键在加载插件时报错（effects.validate_effect）
WHEN_KEYS = ("self.hp_full", "skill.kind", "target.base_job", "target.status", "multi_target", "first_ultimate",
             "extra_action", "same_element", "same_base_job", "restraint.outgoing", "restraint.incoming")
WHEN_TRUE_KEYS = ("self.hp_full", "multi_target", "first_ultimate", "extra_action",
                  "same_element", "same_base_job")
ULTIMATE_COUNTER = "本场超杀次数"        # 首次超杀（first_ultimate）用的整场计数

# 状态名 → ((修正项, 符号), ...)
STATUS_MODS = {
    "伤害提升": (("伤害提升", 1),),
    "伤害降低": (("伤害降低", 1),),
    "受伤降低": (("受伤减少", 1),),
    # 20261120 官方新写法[受伤减少·60%]（7698 天命）：与[受伤降低]同一修正项（待验证）
    "受伤减少": (("受伤减少", 1),),
    # 「防暴率提升60%」（7698 天命）：特殊属性提升，按百分数加到防暴率
    "防暴率提升": (("防暴率", 1),),
    "受伤提升": (("受伤提升", 1),),
    "暴伤提升": (("暴伤提升", 1),),
    "暴击率提升": (("暴击率", 1),),
    "元素活化": (("伤害提升", 1), ("受伤减少", 1)),
    # 双防提升与元素活化不同：修正项写的是面板属性，`UnitState.stat` 按比例（rate）读入
    "双防提升": (("超物防", 1), ("超魔防", 1)),
    # 通用缺口第 3 批（[凰临印记]）：受击后防暴率降低 30%（最多 3 层）；死亡时同纵列获得 60%（持续 2 次受击）
    "凰临印记·防暴降低": (("防暴率", -1),),
    "凰临印记·余威": (("防暴率", -1),),
    # 2026-11-20 L4 收官 G6：最新灵初 7692 超杀「出手前，令目标获得防暴率降低80%」的状态名，
    # 原缺口会让该状态静默不生效（`status_mods` 查不到就跳过）。回归锁见 tests/sim/test_l4_closure.py。
    "防暴率降低": (("防暴率", -1),),
    # Phase 3 batch1（2026-11-27）：7720 超杀「令自身获得[倒悬之诗]（持续6个敌阵完整回合）」，
    # 效果 = 防暴率 +100%（取 params.value，未写时按 1.0）。做成**状态绑定**而不是开战插件：
    # 这份状态只在超杀出手后才挂上，6 个敌阵完整回合到期或被驱散后必须自动失效。
    "倒悬之诗": (("防暴率", 1),),
}
# 状态没有写 params.value 时的缺省修正值（只有明确「不带参数也是一个值」的状态才登记，
# 其余状态仍按「params.value 缺省 = 0」的老口径，不改变既有语义）。
DEFAULT_VALUES = {"倒悬之诗": 1.0}
# 固定状态修正值。[斗志昂扬]不在这里：它的效果是「完整回合结束后获得[伤害提升·20%]与[受伤降低·10%]」，
# 由词条插件 plugins/entries/斗志昂扬.json 发放，状态本身不直接提供修正（否则会重复计算）
FIXED_VALUES = {"元素活化": 0.1}
CAPS = {"伤害提升": 1.5, "伤害降低": 0.6, "受伤降低": 0.6, "受伤减少": 0.6,
        "受伤提升": 1.5}   # 官方词条说明中的上限（[受伤减少]沿用[受伤降低]的 60%，待验证）
# 共用同一个上限的状态名 → 上限组（2026-11-23 M1-I1 缺陷 2）。[受伤降低] 与 [受伤减少] 写进同一个修正项
# 「受伤减少」，各自按 60% 截断会把 60%+60% 叠到 1.2（30%+60% → 0.9），受击方减伤超过 100% 后
# 1000 万的直接伤害直接变 0。改为同一组先相加、再按组上限截断一次；不在表里的状态仍按自己的名字截断
# （[元素活化] 的 10% 不属于这 60%，与上表口径一致）。
CAP_GROUPS = {"受伤降低": "受伤减少", "受伤减少": "受伤减少"}
# 独立乘区的状态：状态名 → 乘区；插件「加状态」的 params.zone 也可以单独指定（如 107043 的「技能增伤」）。
# 只在规则 source_zones=mul 时分开，add 模式照旧并入普通修正
STATUS_ZONES = {"元素活化": "元素活化"}
# 来源乘区只承载这两项（`Engine._source_zone_components` 的 3 元组契约 `(zones_up, zones_down, factor)`
# 就按它们定义）：攻方的「伤害提升」逐乘区相乘、受方的「受伤减少」逐乘区相乘。
# 其余修正项即使状态带了 params.zone 也不进乘区、照常并入普通修正——否则 `status_mods(zoned=True)`
# 会把它从 flat 里剔掉而无处可用（静默丢失）。2026-11-20 L4 收官 B 组 G1 复核：现有语料 zone 只挂
# 这两项（`plugins/spirits/SSS/7108-倾心永恋.json` 的伤害提升、`plugins/badges/觉醒{增,减}伤.json` 的
# 伤害提升/受伤减少），返回字段与 `factor` 逐位不变。
ZONE_MOD_KEYS = ("伤害提升", "受伤减少")
# 后置乘区：攻方在英雄技增伤之后、受击方在英雄技受伤减少之后（精灵试用 trial-22：[元素活化]增伤 112 段、
# 107043「第2次及以上」加成 23 段唯一位置；减伤一侧在倍率与暴击之间都对得上，按对称放）。其余乘区（元魂觉醒）不变
LATE_ZONES = ("元素活化", "技能增伤")


def zone_of(status):
    """状态所属的独立乘区；普通状态返回 None。

    只有 `ZONE_MOD_KEYS` 里的修正项才会被分到乘区：其余修正项即使状态带了 params.zone，也留在普通修正里
    （2026-11-20 L4 收官 G1），避免 `status_mods(zoned=True)` 剔掉它却无人使用。
    """
    zone = (status.params or {}).get("zone") or STATUS_ZONES.get(status.name)
    if not zone:
        return None
    spec = STATUS_MODS.get(status.name)
    if spec is not None and not any(key in ZONE_MOD_KEYS for key, _sign in spec):
        return None
    return zone


def status_mods(statuses, zoned=False):
    """一组状态 → {修正项: 合计值}。同名状态（可能有多份不同数值）先按上限组合计，再按词条上限截断。

    上限组见 `CAP_GROUPS`：[受伤降低] 与 [受伤减少] 共享 60% 上限，两者相加后只截一次（各截一次会叠到
    1.2）。其余状态仍按自己的名字截断。zoned=True 时跳过属于独立乘区的状态（由 status_zone_mods 汇总）。
    """
    per_name = {}
    for s in statuses:
        if zoned and zone_of(s):
            continue
        spec = STATUS_MODS.get(s.name)
        if spec is None:
            continue
        cap_name = CAP_GROUPS.get(s.name, s.name)
        fixed = FIXED_VALUES.get(s.name)
        for key, sign in spec:
            if fixed is not None:
                raw = fixed.get(key, 0.0) if isinstance(fixed, dict) else fixed
            elif (s.params or {}).get("value") is not None:
                raw = s.params["value"]
            else:
                # 状态没写参数时的缺省修正（[倒悬之诗] 不带参数也是 +100% 防暴率）；
                # 未登记的状态仍是 0，与既有口径一致。
                raw = DEFAULT_VALUES.get(s.name, 0.0)
            value = raw * s.stacks
            per_name[(cap_name, key, sign)] = per_name.get((cap_name, key, sign), 0.0) + value
    out = {}
    for (name, key, sign), value in per_name.items():
        cap = CAPS.get(name)
        if cap is not None:
            value = min(value, cap)
        out[key] = out.get(key, 0.0) + sign * value
    return out


def enhanced_destroy_reduction(statuses):
    """强化受伤降低扩展到毁灭的比例：仅取[受伤降低]本身，沿用其60%上限。

    官方 EntryConfigXML：x等于拥有者的[受伤降低]数值。英雄技、常驻减伤、元素活化均不属于x。
    攻击伤害已有普通受伤降低处理，不再追加第二次乘区。
    """
    statuses = list(statuses)
    if not any(status.name == "强化受伤降低" for status in statuses):
        return 0.0
    return max(0.0, status_mods(status for status in statuses if status.name == "受伤降低").get("受伤减少", 0.0))


def status_zone_mods(statuses):
    """属于独立乘区的状态 → {乘区: {修正项: 合计值}}。"""
    out = {}
    for s in statuses:
        zone = zone_of(s)
        if not zone:
            continue
        target = out.setdefault(zone, {})
        for key, value in status_mods([s]).items():
            target[key] = target.get(key, 0.0) + value
    return out


def _other_side(unit, ctx):
    """本次结算里该单位的对方：攻击方修正时是受击方，受击方修正时是攻击方。"""
    for mine, other in (("attacker", "defender"), ("defender", "attacker")):
        if ctx.get(mine) is unit:
            return ctx.get(other)
    return None


def _report_once(engine, tag, message, source):
    """同一条件只记一次「不支持」，避免每段攻击重复刷屏。"""
    if tag in engine.reported_conditions:
        return
    engine.reported_conditions.add(tag)
    engine.unsupported(message, source)


def _same_as_source(engine, item, unit, key):
    """同属 / 同职：被修正单位与效果来源单位（挂条件修正的插件持有者）比较。"""
    source = item.get("source") or "条件修正"
    other = engine.units.get(item.get("by"))
    if other is None:                        # 场景插件没有来源单位，团队同属/同职无从比较
        _report_once(engine, (key, unit.uid), "条件 %s 需要效果来源单位，这条修正没有来源，无法判定" % key,
                     source)
        return False
    if key == "same_element":
        mine, theirs = unit.element, other.element
        if mine is None or theirs is None:
            _report_once(engine, (key, unit.uid), "单位 %s 没有当前属性（element）字段，条件 %s 无法判定"
                         % (unit.uid, key), source)
            return False
        return mine == theirs
    mine, theirs = base_job(unit.spec.get("job")), base_job(other.spec.get("job"))
    if mine is None or theirs is None:
        _report_once(engine, (key, unit.uid),
                     "单位 %s 的基础职业读不出（job=%r），条件 %s 无法判定"
                     % (unit.uid if mine is None else other.uid,
                        unit.spec.get("job") if mine is None else other.spec.get("job"), key), source)
        return False
    return mine == theirs


def when_ok(engine, item, unit, ctx):
    """条件修正的 when 判定：全部条件满足才生效。"""
    for key, want in item["when"].items():
        if key == "self.hp_full":
            ok = unit.alive and unit.hp >= unit.max_hp
        elif key == "skill.kind":
            ok = ctx.get("kind") == want
        elif key == "multi_target":
            ok = (ctx.get("targets") or 0) > 1
        elif key == "first_ultimate":
            ok = (ctx.get("kind") == "ultimate"
                  and engine.counter(unit.uid, ULTIMATE_COUNTER) == 1)
        elif key == "extra_action":
            ok = not ctx.get("from_queue", True)
        elif key == "target.base_job":
            other = _other_side(unit, ctx)
            job = base_job(other.spec.get("job")) if other is not None else None
            if other is not None and job not in BASE_JOBS:
                _report_once(engine, (key, other.uid), "单位 %s 的基础职业读不出（job=%r），条件 %s 无法判定"
                             % (other.uid, other.spec.get("job"), key), item.get("source") or "条件修正")
            ok = job == want
        elif key == "target.status":
            # 「攻击带有[X]的精灵时…」（撼空龙皇 7257 天命）：本次结算的受击方持有该状态
            other = _other_side(unit, ctx)
            ok = other is not None and engine.statuses.has(other.uid, want)
        elif key == "restraint.outgoing":
            other = ctx.get("defender") if ctx.get("attacker") is unit else None
            ok = (other is not None and want == "neutral_or_favorable"
                  and engine.restraint_coef(unit, other) >= 1.0)
        elif key == "restraint.incoming":
            other = ctx.get("attacker") if ctx.get("defender") is unit else None
            ok = (other is not None and want == "neutral_or_unfavorable"
                  and engine.restraint_coef(other, unit) <= 1.0)
        else:                                # same_element / same_base_job
            ok = _same_as_source(engine, item, unit, key)
        if not ok:
            return False
    return True
