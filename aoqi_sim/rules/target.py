"""单体选目标（待研究）。

格子编号 = y*3 + x（战报坐标）；横排为 x = slot % 3，纵深为 y = slot // 3。
首版假设：优先攻击同横排中纵深最浅的单位；同排没有时，按横排距离、横排编号、纵深依次选。
技能选目标规则「横排最后、身后相邻、战力最高/最低、优先隐身、优先克制、生命值最少、优先状态」全部待验证。
"""

# pick_by_rule 能处理的 target_rule.kind（第 2 批 E1）：输入校验的白名单
# `model.TARGET_RULE_KINDS` 必须覆盖这里（有测试从本常量反查白名单，防止再漏登）。
# 第 4 批 G5-1：改成从 pick_by_rule 源码反查（`kind == "…"` 与 `kind in (…)` 里的字面量），
# 不再手写常量；新增 kind 忘了写实现分支时，`TARGET_RULE_KINDS` 的完整性测试会变红。
def implemented_kinds(func=None):
    """读出 pick_by_rule 源码里的全部 kind 字面量（用于白名单一致性测试）。"""
    import inspect
    import re as _re
    source = inspect.getsource(func if func is not None else pick_by_rule)
    kinds = set(_re.findall(r'kind\s*==\s*"([^"]+)"', source))
    for group in _re.findall(r"kind\s+in\s*\(([^)]*)\)", source, _re.S):
        kinds.update(_re.findall(r'"([^"]+)"', group))
    return tuple(sorted(kinds))


# 按极限战斗力选目标、但候选全部缺 power_max 时的统一提示（第 2 批 F3）；
# 同一场同一条只报一次（去重在 Engine.report_power_fallback）
POWER_MAX_FALLBACK_HINT = "按极限战斗力选目标时候选缺少极限战斗力，退回按格子顺序"
# 试用的白板精英（raceId 166645）极限战斗力固定为 14186（用户 2026-10-06 确认，E 系列 F，2026-10-21）。
# 按极限战斗力选目标时，已知战力不超过这个白板固定值的单位视为「低于所有缺战力的真实精灵」——
# 白板战力已知、真实精灵在试用战报里没有极限战斗力，否则白板会被当成最高战力选中（e3 第 6 条）。
WHITEBOARD_POWER_MAX = 14186
# 部分候选缺极限战斗力、且能用白板阈值把已知单位排到最低时的提示（同一场只报一次）
POWER_MAX_WHITEBOARD_HINT = "按极限战斗力选目标时部分候选缺少极限战斗力，已知战力不超过白板的按低于缺战力单位处理"


def _has_power(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def row_of(slot):
    return slot % 3


def depth_of(slot):
    return slot // 3


def pick_single(attacker_slot, enemies):
    """enemies：[(uid, slot)]，只含可被攻击的存活单位。没有时返回 None。"""
    if not enemies:
        return None
    r = row_of(attacker_slot)
    return min(enemies, key=lambda e: (abs(row_of(e[1]) - r), row_of(e[1]), depth_of(e[1]), e[0]))[0]


def _visible_or_all(enemies, hidden, allow_hidden_fallback):
    """可见单位优先；没有可见单位时按 `allow_hidden_fallback` 决定要不要退回全部候选（含隐身）。

    2026-11-04（t24，第二批试用 B4b + t20 §9.4）：多目标技能**开选前**只要还有可见单位，后续目标位
    就不许再退回选隐身（战报里空位写成同队惰性条目，`r7-b4-pair-1/2` #8）。只有「开选前全员隐身」
    才保留旧口径（`r7-b4-solo` 那两条合法回退）。
    """
    visible = [enemy for enemy in enemies if enemy[0] not in hidden]
    return visible or (list(enemies) if allow_hidden_fallback else [])


def _focus_scopes(focus):
    """把 focus 统一成 {uid: 全体/横向/纵向}；传集合/列表时一律按「全体」处理（与旧行为一致）。"""
    return focus if isinstance(focus, dict) else {uid: "全体" for uid in (focus or ())}


def _redirect(slot, candidates, scopes, base_uid):
    """[集中] 的改写本体：把已经定下来的 base_uid 按持有者的 scope 改写一次。

    「全体」先于 base 生效（多个全体持有者时按 pick_single 取最靠近攻击者横排的一位）；
    「横向/纵向」看 base 与持有者是否同一横排（slot % 3）/同一纵列（slot // 3）。
    没有命中时原样返回 base_uid。candidates 是已按隐身口径过滤好的候选集。
    """
    focused = [enemy for enemy in candidates if scopes.get(enemy[0]) == "全体"]
    if focused:
        return pick_single(slot, focused)
    base_slot = next(s for uid, s in candidates if uid == base_uid)
    for uid, s in candidates:
        scope = scopes.get(uid)
        if (scope == "横向" and row_of(s) == row_of(base_slot)) or (
                scope == "纵向" and depth_of(s) == depth_of(base_slot)):
            return uid
    return base_uid


def pick_with_status(slot, enemies, focus, hidden, base_uid=None, allow_hidden_fallback=True):
    """focus：带[集中]的单位。集合按「全体」处理；字典 {uid: 全体/横向/纵向} 时，
    横向只改写默认目标与持有者同一横排（slot % 3）的攻击，纵向只改写同一纵列（slot // 3）的攻击。
    allow_hidden_fallback=False：可见单位为空时返回 None——多目标技能的后续目标位不回退选隐身。"""
    candidates = _visible_or_all(enemies, hidden, allow_hidden_fallback)
    if not candidates:
        return None
    scopes = _focus_scopes(focus)
    focused = [enemy for enemy in candidates if scopes.get(enemy[0]) == "全体"]
    if focused:
        return pick_single(slot, focused)
    base = base_uid if base_uid is not None and any(uid == base_uid for uid, _ in candidates) else (
        pick_single(slot, candidates))
    if base is None:
        return None
    return _redirect(slot, candidates, scopes, base)


def apply_focus(slot, enemies, focus, hidden, base_uid, allow_hidden_fallback=True):
    """把**已经定下来的**自然目标 `base_uid` 按 [集中] 改写一次（多目标技能逐位改写用）。

    与 `pick_with_status` 的改写段同口径（「全体」优先、多个持有者按 `pick_single` 取一位），
    但 base 由调用方给定，本函数不重新挑人。按 scope 分两种口径（2026-11-07 t5 的 F2，已与实现对齐）：

    * 「全体」：**无条件改写**——不看 base 在不在候选集里，直接把这一位改到最近的持有者。
      因此自然目标是[隐身]单位（技能规则「优先隐身」选出来的）时，全体照样把它改走。
    * 「横向/纵向」：**先看 base 在不在候选集里**——不在（例如自然目标是[隐身]单位、候选集里
      却有可见单位；或 `allow_hidden_fallback=False` 且敌阵全员隐身 ⇒ 候选集为空）就
      **原样返回 `base_uid`**，绝不换成别的单位；在则按 base 与持有者是否同横排/同纵列改写。
    * 没有 [集中] 持有者命中时是恒等映射（返回 `base_uid`）。
    """
    candidates = _visible_or_all(enemies, hidden, allow_hidden_fallback)
    if not candidates:
        return base_uid
    scopes = _focus_scopes(focus)
    focused = [enemy for enemy in candidates if scopes.get(enemy[0]) == "全体"]
    if focused:
        return pick_single(slot, focused)
    if not any(uid == base_uid for uid, _ in candidates):
        return base_uid
    return _redirect(slot, candidates, scopes, base_uid)


def pick_rest_random(enemies, hidden, rng, count, exclude=(), allow_hidden_fallback=True):
    """多目标技能的**第 2..N 位**：在「剩余可攻击候选」里等概率、无放回随机抽（2026-11-14 第二十三轮）。

    首位目标由调用方按已有规则解出（默认单体规则 / 技能 target_rule / 解神早退），这里只负责其余位。

    * `enemies`：[(uid, slot)]，只含**可被攻击的存活敌方**（调用方已按 `Engine._attackable` 剔除异灵）；
    * `hidden`：[隐身] uids；`rng`：随机源由调用方传入——引擎传 `self.judge.rng`（与暴击/格挡/闪避
      共用同一个 `random.Random`），本模块**不自己开 random 实例**，也不 import engine；
    * `exclude`：已经选走的单位 = 首位目标 + 调用方的排除集（[广域打击] 补选传的是自然目标，F1 口径）。

    口径四步（`RULE_STATUS`「多目标第2..N位选目标」）：
    ① 候选 = 全部可攻击存活敌方 − `exclude`；
    ② [隐身] 沿用多目标分支既有口径（`_visible_or_all`）：开选前还有可见单位时不退回选隐身，
       开选前全员隐身才允许从全部候选里抽；
    ③ 候选**先按 (slot, uid) 排序**再 `rng.sample`（与 `plugins._random_pick` 同一口径，同 seed 可复现）；
    ④ 抽中的位再按 (slot, uid) 排回，同一个组合的位序稳定（不随抽样过程抖动）。

    返回 uid 列表；候选为空（或 `count <= 0`）返回 `[]`，此时**不消耗随机数**。
    """
    taken = set(exclude or ())
    pool = sorted((enemy for enemy in enemies if enemy[0] not in taken), key=lambda e: (e[1], e[0]))
    pool = _visible_or_all(pool, hidden or set(), allow_hidden_fallback)
    if count <= 0 or not pool:
        return []
    picked = rng.sample(pool, min(count, len(pool)))
    return [uid for uid, _slot in sorted(picked, key=lambda e: (e[1], e[0]))]


def pick_by_rule(rule, attacker_slot, enemies, focus, hidden, power, restrained, health=None, marked=None,
                 no_action=None, report_unsupported=None, allow_hidden_fallback=True):
    """按技能目标规则选一个敌方单位；所有规则均待验证。

    health：{uid: 当前生命}，供「生命值最少N位」按当前生命升序选人；
    marked：带指定状态的敌方 uid 集合，供「优先状态」优先选人（两个规则都还是待验证）；
    no_action：带无法行动类状态的敌方 uid 集合，供「可行动优先」跳过（黯轨 7152 普攻/超杀，规格第三节 B2）；
    report_unsupported：按极限战斗力排序、候选全部缺 power_max 时回调一次统一提示（第 2 批 F3），
    没有这个回调时行为不变。
    """
    if not enemies:                          # 没有可选的敌方存活单位（如多段选目标时已全部选过）：不选
        return None
    focus = focus or set()
    hidden = hidden or set()
    power = power or {}
    restrained = restrained or set()
    health = health or {}
    marked = marked or set()
    no_action = no_action or set()
    kind = rule.get("kind") if isinstance(rule, dict) else None
    if kind == "生命值最少":
        # 「攻击生命值最少的N位存活精灵」（正理 6862 超杀）：敌方存活且可被攻击的单位按当前生命升序，
        # 同值按格子编号（slot）小者优先；[隐身]跳过（全部隐身时按既有口径退回全部候选）、[集中]照常改目标。
        candidates = _visible_or_all(enemies, hidden, allow_hidden_fallback)
        if not candidates:
            return None
        if any(not isinstance(health.get(uid), (int, float)) or isinstance(health.get(uid), bool)
               for uid, slot in candidates):
            return None
        base = min(candidates, key=lambda e: (health[e[0]], e[1], e[0]))[0]
        return pick_with_status(attacker_slot, enemies, focus, hidden, base_uid=base,
                                allow_hidden_fallback=allow_hidden_fallback)
    if kind == "可行动优先":
        # 「优先攻击1位可以行动的精灵」：敌方存活且没有无法行动类状态的单位优先，同样跳过[隐身]（全部隐身时退回全部）；
        # [集中]照常改目标；没有可行动的单位时退回普通选目标（待验证）
        candidates = [enemy for enemy in enemies if enemy[0] not in no_action]
        pool = [enemy for enemy in candidates if enemy[0] not in hidden] or (
            candidates if allow_hidden_fallback else [])
        if not pool:
            return pick_with_status(attacker_slot, enemies, focus, hidden,
                                    allow_hidden_fallback=allow_hidden_fallback)
        base = pick_single(attacker_slot, pool)
        return pick_with_status(attacker_slot, enemies, focus, hidden, base_uid=base,
                                allow_hidden_fallback=allow_hidden_fallback)
    if kind == "优先状态":
        # 2026-11-18 真机实证（7257 2/2）：窗口内 [集中] 改写优先于优先状态；窗口外走规则。
        # 2026-11-20 官方 [隐身] 词条口径：非全员隐身时先排除隐身单位，不越过隐身打标记目标。
        visible_pool = _visible_or_all(enemies, hidden, allow_hidden_fallback)
        candidates = [enemy for enemy in visible_pool if enemy[0] in marked]
        if candidates:
            chosen = pick_single(attacker_slot, candidates)
            return apply_focus(attacker_slot, enemies, focus, hidden, chosen,
                               allow_hidden_fallback=allow_hidden_fallback)
        return pick_with_status(
            attacker_slot, enemies, focus, hidden, allow_hidden_fallback=allow_hidden_fallback)
    if kind == "各横排首位":
        for row in range(3):
            candidates = [enemy for enemy in enemies
                          if row_of(enemy[1]) == row and enemy[0] not in hidden]
            if candidates:
                front = min(candidates, key=lambda e: (depth_of(e[1]), e[0]))
                return pick_with_status(attacker_slot, enemies, focus, hidden, base_uid=front[0],
                                        allow_hidden_fallback=allow_hidden_fallback)
        return None
    base = pick_with_status(attacker_slot, enemies, focus, hidden,
                            allow_hidden_fallback=allow_hidden_fallback)
    if base is None:
        return None
    base_slot = next(slot for uid, slot in enemies if uid == base)
    if kind == "目标及相邻":
        # 「攻击目标及目标相邻的2位精灵」（潘多拉 7618）：第一目标是默认攻击目标（[集中]照常改写）；
        # 相邻目标由 Engine.pick_targets 一并随机选好。这里只返回第一目标，供单目标路径使用。
        return base
    if kind == "目标与敌阵最后":
        # 「攻击目标与敌阵最后1位精灵」（诺雅通灵形态 7448/7472）：第一目标是默认攻击目标
        # （[集中]照常改写这一位）；第二目标「敌阵最后」由 Engine.pick_targets 一并算好，
        # 两者是同一位时只攻击 1 位。这里只返回第一目标，供单目标路径（重放预测）使用。
        return base
    if kind == "敌阵最后":
        # 「攻击敌阵最后1位精灵」（眠月王者诺雅 7056 普攻/超杀）：敌方存活单位中纵深最大的一位，
        # 同纵深取格子编号（slot）最大；[隐身]跳过、[集中]照常改目标（都交给 pick_with_status）。
        candidates = _visible_or_all(enemies, hidden, allow_hidden_fallback)
        if not candidates:
            return None
        deepest = max(depth_of(enemy[1]) for enemy in candidates)
        pool = [enemy for enemy in candidates if depth_of(enemy[1]) == deepest]
        base = min(pool, key=lambda e: (-e[1], e[0]))[0]
        return pick_with_status(attacker_slot, enemies, focus, hidden, base_uid=base,
                                allow_hidden_fallback=allow_hidden_fallback)
    if kind == "横排最后":
        # 2026-11-20 官方描述口径统一（集中⑤ 末位追击与横排最后）：
        # 先无视 [集中] 按自然默认目标确定横排、在可见候选中取纵深最大（同纵深 uid 最小）的 1 位，
        # 再对该自然目标套用 apply_focus 改写，确保 count=1 与 count>=2 优先级完全一致（集中改写优先）。
        natural = pick_with_status(attacker_slot, enemies, {}, hidden,
                                   allow_hidden_fallback=allow_hidden_fallback)
        if natural is None:
            return None
        natural_slot = next(slot for uid, slot in enemies if uid == natural)
        row_enemies = [enemy for enemy in enemies if row_of(enemy[1]) == row_of(natural_slot)]
        candidates = _visible_or_all(row_enemies, hidden, allow_hidden_fallback)
        chosen = min(candidates, key=lambda e: (-depth_of(e[1]), e[0]))[0] if candidates else natural
        return apply_focus(attacker_slot, enemies, focus, hidden, chosen,
                           allow_hidden_fallback=allow_hidden_fallback)
    if kind == "身后相邻":
        depth = depth_of(base_slot) + 1
        candidates = [enemy for enemy in enemies
                      if row_of(enemy[1]) == row_of(base_slot) and depth_of(enemy[1]) == depth]
        return min(candidates, key=lambda e: e[0])[0] if candidates else base
    if kind in ("纵列", "横排"):
        # 「攻击1纵列精灵」/「攻击1横排N位精灵」的**单目标**路径（重放 `target` 检查、
        # `Engine.pick_targets` 的 `count <= 1` 与解神早退位）：自然范围由**不含 [集中]** 的自然首选
        # 决定，再对这个自然行首/列首套一次 [集中] 改写——与 `Engine.pick_targets` 的两阶段同序
        # （`ignore_focus` 取自然首选 → 该行/列前 count 位 → 逐位 `apply_focus`）。
        # 旧写法先用**已被 [集中] 改写**的 base 定行/列、再取行首/列首，等于把集中持有者又换回
        # 同行/同列的首格（2026-11-11 第二十一轮 t6：`new-10-05-尼莫妮vs女帝` target 模块 65→60；
        # 无 [集中] 时两种写法逐位相同）。
        natural = pick_with_status(attacker_slot, enemies, {}, hidden,
                                   allow_hidden_fallback=allow_hidden_fallback)
        if natural is None:
            return None
        natural_slot = next(slot for uid, slot in enemies if uid == natural)
        same_line = ((lambda slot: depth_of(slot) == depth_of(natural_slot)) if kind == "纵列"
                     else (lambda slot: row_of(slot) == row_of(natural_slot)))
        candidates = [enemy for enemy in enemies if same_line(enemy[1])]
        front = min(candidates, key=lambda e: (e[1], e[0]))[0] if candidates else natural
        return apply_focus(attacker_slot, enemies, focus, hidden, front,
                           allow_hidden_fallback=allow_hidden_fallback)
    if kind in ("战力最高", "战力最低"):
        candidates = _visible_or_all(enemies, hidden, allow_hidden_fallback)
        if not candidates:
            return None
        if any(not _has_power(power.get(uid)) for uid, slot in candidates):
            missing = [(uid, slot) for uid, slot in candidates if not _has_power(power.get(uid))]
            known = [(uid, slot) for uid, slot in candidates if _has_power(power.get(uid))]
            whiteboard_level = [(uid, slot) for uid, slot in known
                                if power[uid] <= WHITEBOARD_POWER_MAX]
            if known and missing and whiteboard_level:
                # E 系列 F（2026-10-21）：白板战力已知 14186、真实精灵缺战力。已知战力不超过白板固定值
                # 的单位视为低于所有缺战力的真实精灵——战力最高时跳过它们，战力最低时优先选它们；
                # 同一档内按格子顺序（原来的回退口径）。
                if report_unsupported is not None:
                    report_unsupported(POWER_MAX_WHITEBOARD_HINT)
                pool = (missing if kind == "战力最高" else whiteboard_level)
                base = min(pool, key=lambda e: (e[1], e[0]))[0]
                return pick_with_status(attacker_slot, enemies, focus, hidden, base_uid=base,
                                        allow_hidden_fallback=allow_hidden_fallback)
            if known and missing and report_unsupported is not None:
                # 部分候选缺极限战斗力、又不能按白板阈值比较：退回按格子顺序（旧行为），由调用方提示
                return None
            if report_unsupported is not None and not known:
                # 候选全部缺极限战斗力：统一提示一次，选人结果不变（退回默认的按格子顺序）
                report_unsupported(POWER_MAX_FALLBACK_HINT)
            return None
        # [集中]照常改目标（用户 2026-10-27 确认：炽狱狂神·龙炎 6567 按战力最高选人，
        # 敌阵有[集中·全体]的终湮魔誓 7573 / 女帝 6964 时改打带[集中]的一位）
        if kind == "战力最高":
            base = min(candidates, key=lambda e: (-power[e[0]], e[1], e[0]))[0]
        else:
            base = min(candidates, key=lambda e: (power[e[0]], e[1], e[0]))[0]
        return pick_with_status(attacker_slot, enemies, focus, hidden, base_uid=base,
                                allow_hidden_fallback=allow_hidden_fallback)
    if kind == "优先隐身":
        # 2026-11-19 真机实证（7346 2/2 窗口内 + 2/2 窗口外）：窗口内 [集中] 改写赢，窗口外优先打隐身。
        # 用 apply_focus 而非 pick_with_status，确保无 [集中] 时不因 base 在 hidden 中而被改掉。
        candidates = [enemy for enemy in enemies if enemy[0] in hidden]
        if candidates:
            chosen = pick_single(attacker_slot, candidates)
            return apply_focus(attacker_slot, enemies, focus, hidden, chosen,
                               allow_hidden_fallback=allow_hidden_fallback)
        return base
    if kind == "优先克制":
        # 2026-11-19 真机实证（7390 3/3 窗口内 + 4/4 窗口外）：窗口内 [集中] 改写赢，窗口外优先打克制。
        # 2026-11-20 官方 [隐身] 词条口径：非全员隐身时先排除隐身单位，不越过隐身打克制目标。
        visible_pool = _visible_or_all(enemies, hidden, allow_hidden_fallback)
        candidates = [enemy for enemy in visible_pool if enemy[0] in restrained]
        if candidates:
            chosen = pick_single(attacker_slot, candidates)
            return apply_focus(attacker_slot, enemies, focus, hidden, chosen,
                               allow_hidden_fallback=allow_hidden_fallback)
        return base
    return base


# 从 pick_by_rule 源码反查的实现清单（见文件头注释；第 4 批 G5-1）
IMPLEMENTED_KINDS = implemented_kinds()
