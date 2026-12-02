# -*- coding: utf-8 -*-
"""龙枢王者·极（本体 race6362，皮肤经图鉴 groupRaceId 归一）的收魂子句。

逐字原文（官方技能表：普攻 106362、超杀 206362、天命 926362；同一原文也出现在输入的
`sources.unmodeled["1:3198"].clauses` 里）：

    超杀：出手后，令己阵生命值最低的2位精灵获得[复生·Ⅲ]（可触发3次），并获得2点通灵之魂
    天命：[恒灭之境]：每次获得通灵之魂前，减少1点通灵之魂

已实现（只这一条）：
- 「并获得 2 点通灵之魂」：6362 **自己**出手超杀后，给**己阵** +2 通灵之魂（`api.change_resource`）。
  时机用引擎的「出手结算后」（= 一次完整出手结束）。这与 `clauses.py` 对「出手后，并获得N点通灵之魂」
  的通用翻译口径一致（`when: 出手结算后` + `actor.is_owner` + `skill.kind: ultimate`），
  区别只在「整句因为 [复生·Ⅲ] 翻不出来」时仍能把 +2 结出来。

2026-12-02 补齐两条（真机包级实证，见文件尾「[复生·Ⅲ] / [时光回溯] 实现说明」）：
- 超杀「令己阵生命值最低的2位精灵获得[复生·Ⅲ]（可触发3次）」：已实现（即时回血/复活，
  恢复量 = 来源精灵 100% 生命值上限，整场至多 3 次）。
- 天命 3「大回合开始时，触发[时光回溯]（持续4个大回合）」：已实现（阵亡则按 [复生·Ⅲ] 复活，
  存活则 +50 气势，整场至多 4 次）。
两条原文同时出现在 6362 本体与皮肤 6363 上，因此放在本处理器里一起覆盖。
- 天命 [恒灭之境] 的**发放**：由英雄技 306362 插件（`plugins/hero/306362-恒灭终末.json`）负责，
  本处理器**不发放**、也不重复实现减免。减免是引擎既有能力：`change_resource` 按
  `engine.SOUL_GAIN_REDUCERS = ("恒灭之境",)` 在该阵营每次获得通灵之魂前先减当前层数（最低减到 0）。
  2026-11-05 用旧基线代码逐记录核对（regen 口径）：`f21-e13` 层 1 落在记录 #13、层 2 落在 #47；
  `f21-e14-e15` 层 1 落在 #17、层 2 落在 #63 —— 与战报玩家层 buff 220458 的显示记录**逐条相同**
  （证据见 `docs/research/2026-11-05-6362收魂-实现.md` §2）。若处理器在「开战」再发 1 层，会与插件
  重复、并把减免提前到第 1 条记录之前（战报 #8/#10 的 +3/+3 都是原值、没被减），所以**不发**。

判定口径：
- 只看持有者自己（`actor.uid == owner.uid`）的超杀；队友/敌阵超杀不加。
- 用 `api.current_kind == "ultimate"` 而不是比对技能号：重放按战报 `si` 决定类别，换技能/形态以后
  技能号会变而类别不变（与 `replay.py` 的 `kind` 判定同口径）。
- 「出手结算后」只在出手者仍存活时触发（`engine.execute` 的 `if u.alive or servant_action`），
  因此**出手途中阵亡**的那一次不发 +2（无战报样本，标未验证）。
- 持有者阵亡后不再触发：注册不带 `when_dead`（`fire()` 对亡者默认跳过）。

未确认项（不得当既定事实）：
- U1「出手后」的准确时点（气势变化之前还是之后）没有战报证据；按 `clauses.py` 既有口径取「出手结算后」。
- U2 出手途中阵亡不发 +2（引擎结构使然，无样本）。
- U3 变身/通灵形态下用别人的技能号出手时仍按「本次出手类别 = 超杀」发放（`current_kind` 口径）；
  这两场 6362 没有通灵技与形态，无样本。
- U4 +2 与其它收魂在同一条记录内的先后只影响魂条中间值；重放按战报播种魂数并逐笔对账，不受影响。

覆盖率口径：`HANDLER_COVERED_CLAUSES` **留空**。超杀句只实现了后半句（[复生·Ⅲ] 未实现），
子句粒度的 `HANDLER_COVERED_CLAUSES` 无法只登记「+2」；[恒灭之境] 由引擎 + 英雄技插件覆盖、
不是本处理器实现。两者都不写进已覆盖，宁可少报。
"""

SOURCE = "处理器 龙枢王者·极 race6362"
RACE_IDS = (6362,)
BASE_RACE_IDS = (6362,)                      # 皮肤（图鉴 groupRaceId 6362）经 handler_for 回退到本处理器
TRANSLATE_SKILLS = True                      # 只负责天命与自己的超杀收魂；普攻/技能簿子句仍交给通用翻译
HANDLER_COVERED_CLAUSES = ()                 # 见文件头「覆盖率口径」：没有一句是完整实现的

SOUL_GAIN = 2                                # 「并获得2点通灵之魂」
REVIVE_LIMIT = 3                             # 超杀「（可触发3次）」
REVIVE_TARGETS = 2                           # 「己阵生命值最低的2位精灵」
TRACE_ROUNDS = 4                             # [时光回溯]「持续4个大回合」
TRACE_VIGOUR = 50                            # 「否则获得气势50点」
REVIVE_TIMES = "超杀复生次数"                  # 计数器：已用掉几次「可触发3次」
TRACE_TIMES = "时光回溯次数"                   # 计数器：[时光回溯]已触发几次
NO_HEAL = "无法回血"


def register(api):
    api.on("出手结算后", on_action_settled)
    api.on("大回合开始", on_round_start, when_dead=True)


def on_action_settled(api, ctx):
    """超杀「出手后，令己阵生命值最低的2位精灵获得[复生·Ⅲ]（可触发3次），并获得2点通灵之魂」。"""
    owner, actor = ctx.get("owner"), ctx.get("actor")
    if owner is None or actor is None or actor.uid != owner.uid:
        return                                   # 只算持有者自己的超杀（队友/敌阵超杀不加）
    if api.current_kind != "ultimate":
        return                                   # 非超杀不加
    api.change_resource(api.team, "通灵之魂", SOUL_GAIN, SOURCE)
    # [复生·Ⅲ]（可触发3次）：整场至多 3 次；每次取存活己阵里生命值最低的 2 位，即时结算治疗。
    # 真机直证 bi_44723024834 #126（6363 用 206363）：1:6887 与 1:7115 各 +746222，
    # 746222 = 6363 当场生命值上限；两个人当时都是**存活**单位 ⇒ 是即时回血，不是挂「死亡复生」状态。
    if api.counter(owner.uid, REVIVE_TIMES) >= REVIVE_LIMIT:
        return
    targets = _lowest(api, owner, REVIVE_TARGETS)
    if not targets:
        return
    amount = _source_max_hp(api, owner.uid)
    for uid in targets:
        _revive(api, uid, amount)
    api.add_counter(owner.uid, REVIVE_TIMES, 1, SOURCE, cap=REVIVE_LIMIT)


def on_round_start(api, ctx):
    """天命 3「大回合开始时，触发[时光回溯]（持续4个大回合）」：阵亡则[复生·Ⅲ]，否则 +50 气势。

    真机直证（bi_44723024834，玩家层 `ebi=200062`「神运诺亚复活buff」= 时光回溯结算位，
    单位身上 `30012`「神运用-时光回溯标记与美术」= 标记）：#8 R1 开始存活 +50 气势（130→180）；
    #55 R2 开始已阵亡 → 复活到 746222（同时清 3 份 30012）；#106 R3 开始存活 +50 气势（180→230）。
    """
    owner = ctx.get("owner")
    if owner is None:
        return
    if api.counter(owner.uid, TRACE_TIMES) >= TRACE_ROUNDS:
        return                                   # 「持续4个大回合」
    api.add_counter(owner.uid, TRACE_TIMES, 1, SOURCE, cap=TRACE_ROUNDS)
    if owner.alive:
        api.change_vigour(owner.uid, TRACE_VIGOUR, SOURCE)
    else:
        _revive(api, owner.uid, _source_max_hp(api, owner.uid))


def _revive(api, uid, amount):
    """[复生·Ⅲ]：先解除[无法回血]，再按来源精灵的 100% 生命值上限恢复（已阵亡则复活）。"""
    api.remove_status(uid, NO_HEAL, SOURCE)
    api.heal(uid, amount, SOURCE, True)


def _source_max_hp(api, uid):
    """恢复量 = 效果来源精灵的 100% **生命值上限**（原文没有「基础」两字，取运行时 max_hp）。"""
    unit = api.unit(uid)
    return int(unit.max_hp or 0)


def _lowest(api, owner, count):
    """己阵存活单位里生命值最低的 count 位（同值按格子、uid 稳定排序）。"""
    alive = [unit for unit in api.units(team=owner.team, alive=True)]
    alive.sort(key=lambda unit: (unit.hp, unit.slot, unit.uid))
    return [unit.uid for unit in alive[:count]]
