# -*- coding: utf-8 -*-
"""兰德斯（本体 race6248，皮肤 6250/6252/6254）神运天命 926248 的[潮汐之力]。

逐字原文（客户端 SkillConfigSimple9999.as:1523-1526，`SkillConfigSimple9999.as` 由
`aoqi_sim/sources._skill_desc` 读取；`output/lingchu.json` 不含 6248/6249）：

    1.免疫初级负面效果，受到的反弹伤害降为0；攻击满气势的目标，不会增加目标气势；
    2.受伤减少60%；
    3.拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]；
    [潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗1点[潮汐之力]变身为无极神虾
    （下1次出手前解除）并获得80万点灵盾值；

已实现（核心批，规格 `docs/research/2026-11-02-兰德斯6248神运天命-实施规格.md` §2.1 C1–C8 + P1）：
- 开战 1 点[潮汐之力]；持有者**自己**每次通灵 +1 点（队友/敌阵通灵不加）。
- 己阵精灵（含持有者本人）**受击前**、未处于变身状态、且充能 ≥1 时，消耗恰好 1 点、挂
  `变身` 状态（引擎既有 `engine.MORPH_STATUS`）、获得 80 万点灵盾（引擎在扣盾扣血之前发
  「受击」钩子，本次命中即可吃盾）、属性切成 27 神无极。
- 该单位**下一次出手开始**（`prepare_action`，早于 `miracle_plan`／选目标／伤害结算）解除本处理器
  发放的那一份 `变身` 并恢复原属性（详见下方 D2/D3/D4）。
- 常驻「受伤减少 60%」：`add_bonus(..., "flat", unique=...)`，不是限时状态。
- 免疫初级负面效果：`Status(params={"immune_tags": [["初级","负面"],["控制"]]})`，由
  `status.StatusBook._immune_by` 读取状态参数生效（不需要词条插件，也不改 plugins/）。

有意省略：**不变换虾的技能**。理由三条（规格 §2.2）：
1. 实测持有者从不在变身状态下出手——两场含 6248 的战报里 10 次变身，解除都发生在持有者自己那条
   记录、技能前（`o=1`），其余是变身后再没出手 ⇒ 变身窗口与「该单位出手」不重叠，换技能无可观测效果；
2. 虾的两个技能号 104856/204856 在官方技能表里描述为「？？」，无法建模；
3. 引擎换技能只有 `set_skill`（永久改 `spec["skills"]`）与 `begin_morph`（要求来源单位真实存在，
   而潮汐之力的虾是外部形态、场上没有这只单位）两条路，风险都大于收益。
故**不 `set_skill`、不 `begin_morph`、不改 `race_id`、不新增图鉴 race**；战报里的外观
`cr=6375`（队友）/`cr=4856`（6248 本人）只作为协议观察字段，引擎侧不留外观。

空操作（引擎里没有对应机制，只在文档里记，不写代码）：
「受到的反弹伤害降为0」（引擎无反弹机制）、「攻击满气势的目标，不会增加目标气势」（目标不会因被
攻击获得气势）。

6249（无极神虾）形态的普攻 106249／超杀 206249 子句（2026-11-25 P2 补齐，证据见
`docs/research/2026-11-03-6249复生连携-U3U5证据.md`）：

    出手后，令己阵随机1位死亡精灵获得[复生·Ⅲ]，令与自身相邻的随机1位处于变身状态的精灵获得
    双攻提升20%（持续1个大回合）与[连携]（所有效果普攻超杀合计可触发8次）

- [复生·Ⅲ]：己阵随机 1 位**已阵亡**精灵**立刻**复活，恢复量 = 效果来源（6249）的 100% 生命值上限，
  并解除它的「无法回血」（术语原文「解除无法回血效果，并恢复一定生命值（恢复数值等于效果来源精灵的
  100%生命值上限）」）。直接证据 2 次：`f21-e14-e15` #53 复活 7573、#69 复活 7580，恢复量都恰好
  822044 = 6249 的开战生命上限（≠ 被复活者自己的上限）。
- [连携]：与 6249 **正交相邻**（同纵深列差 1，或同列纵深差 1；**对角不算**）的随机 1 位处于变身状态
  （`变身`/`变身契约`/`龙形态`）的己阵精灵获得 1 次[连携]（引擎 `grant_extra_action` 的
  [待发连携]，由 `_trigger_links` 在本次出手结算后立刻排一次额外出手）。直接证据 9 次：e13 #46/#55/
  #61/#64、e14 #53/#60/#69/#80/#82，下一条记录都是 7580 的额外出手；只有对角候选的 5 次一次都没给。
- 顺序：同一「出手结算后」里**先复生、后连携**（e14 #69：出手瞬间 7580 已死，本条先复活它、再把它
  选为连携目标）。
- 上限：「所有效果普攻超杀合计可触发8次」按原文实现为单位计数器，只有真的发出效果才计 1 次
  （**未验证**：语料里每场最多 4/5 次，从未触到上限）。

仍有意不实现（无任何可观测证据，不得猜着上线）：
- 「双攻提升20%（持续1个大回合）」：显示串全库 0 命中（40117 从不出现）、数值段不序列化属性加成、
  伤害比值被龙形态等未建模机制淹没（实际/预测 0.48～2.2 倍，无稳定 +20% 信号）。整场只报一次
  `unsupported`；**整条形态技能子句因此继续留在输入的未建模清单里**，不写进
  `HANDLER_COVERED_CLAUSES` 做数字美容。

设计决定：
- D2 解除时机用「出手开始」而不是「出手前」：`prepare_action` 早于 `miracle_plan()`，否则变身中的
  单位放超杀会因 `statuses.has(MORPH_STATUS)` 而漏拆奇迹段。
- D3 属性恢复只在当前属性仍是 27 时回写：变身期间属性被别的机制改写时不覆盖，记一条 `unsupported`。
- D4 与规格 §3.2 的一处差异：`出手开始` 的解除回调带 `when_dead=True`。它只做清理、不发放任何效果，
  若跟随「持有者阵亡就跳过」会让队友身上的 `变身` 永久残留（一直给 806248 送 +2/+1）。规格 U7 约束的
  是「阵亡后不再变身/不再耗点」，对应的是 `受击` 钩子的 `when_dead=False`，此处不受影响。

未确认项（按规格 §4.2 标注，不得当既定事实）：
- U6 通灵形态 6249 期间「每次通灵 +1」照发（6249 的 `legendSkillNo` 也是 926248；战报记录 57 的
  6249 形态变身可作间接佐证）——**推断**。
- U7 持有者阵亡后不再变身、不再耗点（`受击` 不挂 `when_dead`）——95 场两场里 6248 未阵亡，无差异。
- U9 「变身」不随死亡清除（引擎 `DEATH_CLEARED_STATUSES` 只清 `连携储备`/`隐身`）。
- U10 被闪避/免疫的段也触发潮汐（引擎「受击」在闪避路径同样触发，按字面「受到攻击」落地）。
- 非攻击来源的伤害（毁灭/间接）不走「受击」钩子 ⇒ 不触发潮汐。

属性 27 的来源：战报 f21-e13 记录 #8/#57 两条潮汐变身记录的 `ca`（战报里的结算属性）都是 27（神无极），
队友变 `cr=6375`、6248 本人变 `cr=4856`，两者 `cn=104856 / cu=204856 / ca=27` 完全相同
（取证见 `docs/research/2026-11-02-兰德斯6248神运天命-建模取证.md` §1.3）。
"""
from ..status import TRANSFORMED_STATUSES as TRANSFORM_NAMES
from ..status import Status

SOURCE = "处理器 兰德斯 race6248"
RACE_IDS = (6248,)
BASE_RACE_IDS = (6248,)                      # 皮肤 6250/6252/6254（图鉴 groupRaceId 6248）经 handler_for 回退
TRANSLATE_SKILLS = True                      # 天命由本处理器实现；技能子句照常交给通用翻译（6249 的整句翻不出来，
                                             # 复生/连携改由下面的「出手结算后」按形态技能号在运行时结算）
# 处理器真正实现了的原文（逐字来自 coverage 的审计清单，见实施说明 §4.3）。排除项与只做了一半的子句
# （「免疫初级负面效果，受到的反弹伤害降为0」里的反弹、「[潮汐之力]…变身为无极神虾」里的虾技能）不进这里，
# 让它们继续留在审计清单里，不给覆盖率做数字美容。
HANDLER_COVERED_CLAUSES = (
    "拥有1次[潮汐之力]，每次通灵后获得1次[潮汐之力]",
    "[潮汐之力]：己阵精灵受到攻击前，若未处于变身状态，则消耗1点[潮汐之力]变身为无极神虾"
    "（下1次出手前解除）并获得80万点灵盾值",
    "受伤减少60%",
    # 2026-11-25 P2：6249 形态的[复生·Ⅲ]与[连携]已按术语原文实现（术语定义这两句逐字登记为已覆盖）
    "[复生·Ⅲ]：解除无法回血效果，并恢复一定生命值（恢复数值等于效果来源精灵的100%生命值上限）",
    "[连携]：在己阵精灵出手后，立刻出手1次",
)

TIDE = "潮汐之力"
TIDE_MAX = 99                                # 层数上限只防溢出；95 场实际最多 7 点
MORPH = "变身"                               # 必须用引擎名：psychic_runtime._is_transformed 只认三类
MORPH_KIND = "潮汐之力"                      # 只解除本处理器挂的那一份（配合 source 双重限定）
MORPH_ELEMENT = "27"                         # 无极神虾的结算属性（战报 ca=27）
SHIELD = 800000                              # 「获得80万点灵盾值」
TAKEN_REDUCTION = 0.6                        # 「2.受伤减少60%」，常驻
IMMUNE = "神运天命·免疫初级"
IMMUNE_TAGS = (("初级", "负面"), ("控制",))    # 与 plugins/entries/灵初被动.json 同一标签口径
# 「处于变身状态」统一从 aoqi_sim.status.TRANSFORMED_STATUSES 导入（alias TRANSFORM_NAMES）

# ---- 6249（无极神虾）形态的普攻 106249／超杀 206249 ----
FORM_SKILL_IDS = (106249, 206249)             # 第一次通灵后 psychic_runtime.set_skill 换上的两个技能号
COMBO_TERM = "连携"
NO_HEAL = "无法回血"                           # [复生·Ⅲ] 的「解除无法回血效果」
FORM_TRIGGER_COUNTER = "6249效果触发"           # 「所有效果普攻超杀合计可触发8次」
FORM_TRIGGER_LIMIT = 8
FORM_NOT_MODELED = "6249双攻未建模提示"         # 整场只报一次的计数器名


def register(api):
    api.on("开战", on_start)
    api.on("通灵", on_psychic, when_dead=True)     # 通灵师阵亡仍通灵（研究口径），充能照发（U7 只约束受击侧）
    api.on("受击", on_hit)                        # 引擎在扣灵盾、扣生命之前发这个钩子
    api.on("出手开始", on_action_start, when_dead=True)   # 只做清理，见 D4
    api.on("出手结算后", on_action_settled)        # 6249 形态的[复生·Ⅲ]与[连携]


def on_start(api, ctx):
    """开战：1 点[潮汐之力]、常驻受伤减少 60%、免疫初级负面。"""
    owner = ctx["owner"]
    if owner is None or not _is_owner(owner):
        return
    if not api.has_status(owner.uid, TIDE):
        api.add_status(owner.uid, _tide(), SOURCE)
    # 「2.受伤减少60%」：天命原文无时限 ⇒ 常驻定值；unique 保证同一单位只加一次
    api.add_bonus(owner.uid, "受伤减少", TAKEN_REDUCTION, "flat", SOURCE, unique="兰德斯6248受伤减少")
    if not api.has_status(owner.uid, IMMUNE):
        api.add_status(owner.uid, _immune(), SOURCE)


def on_psychic(api, ctx):
    """「每次通灵后获得1次[潮汐之力]」：只算持有者自己的通灵（通灵形态 6249 期间照发，U6 推断）。"""
    owner, actor = ctx.get("owner"), ctx.get("actor")
    if owner is None or actor is None or actor.uid != owner.uid or not _is_owner(owner):
        return
    api.add_status(owner.uid, _tide(), SOURCE)


def on_hit(api, ctx):
    """「己阵精灵受到攻击前，若未处于变身状态，则消耗1点…变身为无极神虾并获得80万点灵盾值」。"""
    owner, target = ctx.get("owner"), ctx.get("target")
    if owner is None or target is None or target.team != owner.team:
        return                                   # 只看己阵
    if any(api.has_status(target.uid, name) for name in TRANSFORM_NAMES):
        return                                   # 「若未处于变身状态」
    charge = api.status(owner.uid, TIDE)
    if charge is None or charge.stacks < 1:
        return                                   # 不能透支
    api.reduce_status_stacks(owner.uid, TIDE, 1, SOURCE)
    # 顺序：先扣充能 → 挂状态（806248 的「变身后 +3」在「获得状态后」立刻结算）→ 加盾（本次命中即可吃）→ 改属性
    origin = target.element
    api.add_status(target.uid, _morph(origin), SOURCE)
    api.add_shield(target.uid, SHIELD, SOURCE)
    if origin != MORPH_ELEMENT:
        api.change_element(target.uid, MORPH_ELEMENT, SOURCE)


def on_action_start(api, ctx):
    """「（下1次出手前解除）」：出手开始解除本处理器发放的变身并恢复原属性。

    只处理 `source == SOURCE` 且 `params.morph_kind == 潮汐之力` 的那一份，别处（如 6658 的
    `begin_morph`）的[变身]不动；解除对象不限于持有者本人（队友也会被潮汐变身）。
    """
    actor = ctx.get("actor")
    if actor is None:
        return
    status = api.status_source(actor.uid, MORPH, SOURCE)
    if status is None or status.params.get("morph_kind") != MORPH_KIND:
        return
    origin = status.params.get("origin_element")
    api.remove_status_source(actor.uid, MORPH, SOURCE, SOURCE)
    if origin is None:
        return
    current = api.unit(actor.uid).element
    if current != MORPH_ELEMENT:
        # D3：变身期间属性被别的机制改写，不覆盖（避免把别人的效果回滚），留一条诊断
        api.unsupported("%s 的潮汐变身期间属性已被其它机制改写为 %s，不恢复原属性 %s"
                        % (actor.uid, current, origin), SOURCE)
        return
    api.change_element(actor.uid, origin, SOURCE)


def on_action_settled(api, ctx):
    """6249 形态普攻/超杀「出手后，令己阵随机1位死亡精灵获得[复生·Ⅲ]，令与自身相邻的随机1位
    处于变身状态的精灵获得双攻提升20%（持续1个大回合）与[连携]」：**先复生、后连携**。

    只在 6248 自己（第一次通灵后技能号已换成 106249/206249）身上触发；6248 本体的普攻 106248／
    超杀 206248 没有这句（那两句的子句清单里 0 条形态子句）。
    """
    owner, actor = ctx.get("owner"), ctx.get("actor")
    if owner is None or actor is None or actor.uid != owner.uid:
        return                                   # 只算 6248 自己出手
    if not _is_owner(owner) or not _in_form(api, owner.uid, ctx.get("skill_id")):
        return                                   # 只有无极神虾形态才会用这两个技能号
    _report_unmodeled(api, owner)
    if api.counter(owner.uid, FORM_TRIGGER_COUNTER) >= FORM_TRIGGER_LIMIT:
        return                                   # 「所有效果普攻超杀合计可触发8次」（按原文，未验证）
    fired = False
    dead = [u for u in api.units(team=owner.team, alive=False) if not u.alive and u.uid != owner.uid]
    if dead:
        # [复生·Ⅲ]：己阵随机 1 位已阵亡精灵立刻复活，恢复量 = 效果来源（6249）的 100% 生命值上限
        target = _pick(api, dead).uid
        api.remove_status(target, NO_HEAL, SOURCE)          # 「解除无法回血效果」
        api.revive(target, _source_max_hp(api, owner.uid), SOURCE)
        fired = True
    candidates = [u for u in api.units(team=owner.team)
                  if u.uid != owner.uid and _orthogonal(owner.slot, u.slot)
                  and any(api.has_status(u.uid, name) for name in TRANSFORM_NAMES)]
    if candidates:
        # [连携]：「在己阵精灵出手后，立刻出手1次」——引擎的[待发连携]在本次出手结算后立刻排额外出手
        api.grant_extra_action(_pick(api, candidates).uid, COMBO_TERM, SOURCE)
        fired = True
    if fired:
        api.add_counter(owner.uid, FORM_TRIGGER_COUNTER, 1, SOURCE, cap=FORM_TRIGGER_LIMIT)


def _source_max_hp(api, uid):
    """[复生·Ⅲ] 的恢复量 = 效果来源精灵的 100% **生命值上限**（不是「基础生命值上限」）。

    术语原文没有「基础」两字；真机 e14 #53/#69 两次复生都恰好 822044 = 6249 的**开战生命上限**
    `initial.max_hp`（面板生命 722044 + 己阵英雄技 50000 + 超级英雄技 50000），若按面板生命只有
    722044、差 100000（B4 的同一笔加成）。所以取运行时 `unit.max_hp`。
    """
    unit = api.unit(uid)
    return int(unit.max_hp or 0)


def _report_unmodeled(api, owner):
    """「双攻提升20%（持续1个大回合）」未建模：整场只报一次，避免每条出手都刷诊断。"""
    if api.counter(owner.uid, FORM_NOT_MODELED):
        return
    api.add_counter(owner.uid, FORM_NOT_MODELED, 1, SOURCE)
    api.unsupported("6249 形态普攻/超杀「双攻提升20%（持续1个大回合）」未建模，"
                    "本处理器只结算[复生·Ⅲ]与[连携]", SOURCE)


def _in_form(api, uid, skill_id=None):
    """当前是否处于 6249（无极神虾）形态：本次技能号或单位已换上的普攻/超杀号是 106249/206249。

    psychic_runtime 第一次通灵时 set_skill 换成形态技能（永久），重放里战报的 si 也会给出形态号，
    两个来源都认。种族号（change_race 写成 6249）不作判据：形态与种族由同一步切换，但技能号才是
    「这一句挂在哪个技能上」的直接依据。
    """
    if _skill_number(skill_id) in FORM_SKILL_IDS:
        return True
    skills = api.unit(uid).spec.get("skills") or {}
    for kind in ("normal", "ultimate"):
        skill = skills.get(kind)
        if isinstance(skill, dict) and _skill_number(skill.get("id")) in FORM_SKILL_IDS:
            return True
    return False


def _orthogonal(slot, other):
    """正交相邻：同纵深（行）列差 1，或同列（列）纵深差 1。**对角不算**。

    战报 9 次连携全部给「同纵深、相邻列」的 7580；只有对角候选（7573 在 (2,2)）的 5 次一次都没给
    （docs/research/2026-11-03-6249复生连携-U3U5证据.md §3.2）。格子编号与本仓库既有口径一致：
    slot % 3 是横排、slot // 3 是纵深（plugins.py 的「身前相邻」「同纵深横排相邻」）。
    「身前/身后」无样本，按四邻域（正交）实现。
    """
    if not isinstance(slot, int) or not isinstance(other, int) or slot == other:
        return False
    same_row = slot // 3 == other // 3 and abs(slot % 3 - other % 3) == 1
    same_column = slot % 3 == other % 3 and abs(slot // 3 - other // 3) == 1
    return same_row or same_column


def _pick(api, items):
    """按引擎随机数从候选里取 1 个（「随机1位」；候选只有 1 个时不消耗随机数）。"""
    units = list(items)
    if len(units) == 1:
        return units[0]
    index = int(api.random() * len(units))
    return units[min(len(units) - 1, max(0, index))]


def _skill_number(value):
    """技能号归一成 int；布尔/空值/非数字一律 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_owner(owner):
    """本体 6248（含经 base_race_id 归一过来的皮肤）才处理。"""
    return (owner.spec.get("base_race_id") == RACE_IDS[0]
            or owner.spec.get("race_id") in RACE_IDS)


def _tide():
    return Status(TIDE, SOURCE, stacks=1, max_stacks=TIDE_MAX, tags=("正面",), params={})


def _morph(origin):
    return Status(MORPH, SOURCE, max_stacks=1, tags=(),
                  params={"morph_kind": MORPH_KIND, "origin_element": origin})


def _immune():
    return Status(IMMUNE, SOURCE, max_stacks=1, tags=("正面",),
                  params={"immune_tags": [list(group) for group in IMMUNE_TAGS]})
