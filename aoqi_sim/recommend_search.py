# -*- coding: utf-8 -*-
"""Phase 2：启发式局部搜索与对策优化（在 Phase 1 模板库候选之上做定向变异）。

做四件事
--------
1. **三个搜索算子**（每步变异都先过轻量合法性预筛 + 规范代码去重，100% 合法才送评估）：
   - position_swap：9 宫格站位微调（同排换位 / 跨排换位 / 移至空格；同步维护 links 携带与
     transforms 目标格指向），并按守阵特征做定向启发式（敌方高威胁横排 / 首位对位、
     bi=24 强敌限制下「极限战斗力最高 2 位」的分散）；
   - counter_sub：单卡对策替换（保留核心骨架，替换 1–2 个灵活位；对策池由离线技能/词条文本自动标注）；
   - skill_switch：技能与属性切换（英雄技 sc.h、通灵技 sc.p、元素/赋能技目标格 sc.ts、
     幻元技自选属性下标 i）；
2. **精英交叉** crossover：两个高分父代的站位骨架 / 灵活位 / 技能配置融合；
3. **对策池**：扫描 output/roster.json（按本体归并皮肤取最强实例）+ 官方技能表与词条表文本，
   自动标注 dispel / immunity / anti_stealth / shield_break / flex_meta 并缓存一次；
4. **遥测**：每个算子的 generated / valid / deduped / rejected、有效候选数、耗时与对策池摘要。

口径（与引擎逐格一致）
----------------------
- 格位编号 0–8；**横排** = slot % 3（aoqi_sim.rules.target.row_of），纵深 = slot // 3
  （第 1 纵列 = 格子 0/1/2，见 clauses.py 口径）；
- bi=24 的削弱对象是**我方**：`scene:强敌限制`（2026-11-27 新版，scene_paiwei._strong_enemy_round_start）
  只挂在守方（阵营 1），`_enemy_board_units` 取 api.units(1 - api.team) = 我方开战单位，
  再选其中极限战斗力最高的 2 位作「解除条件监控对象」；减益本身按大回合对敌阵**全员**施加
  （双攻各 −150000、暴击率 −0.6），监控的 2 位都出手后解除。所以这里的启发式（按横排收敛
  极限战斗力、避免主力集中在同一排）只是**近似代价**——旧版「只削 1 排」已不再成立，
  真正受影响的是战力最高的 2 位；算子 1 的排序仍沿用按排汇总的口径（近似，不改变引擎）；
- 我方极限战斗力取背包 power_max（与 inputs._assemble 写进单位 power_max 的同一来源）；
  守方单位若缺 power_max，按图鉴口径 power_max.dictionary_power_max 补（与 fill_power_max 同源）。

红线（与 Phase 1 同一套，不新增口径）
-------------------------------------
搜索只产出**合法阵型代码**，不参与胜率承诺；排序仍由 recommend_eval 的
「Wilson 95% 置信下界 − 三项稳定性惩罚」决定。
"""
import copy
import math

from . import recommend_candidates as cand_mod
from . import lineup as lineup_mod
from .combat_math import first_element_part
from .jobs import hero_grantor
from .power_max import dictionary_power_max
from .rules.target import depth_of, row_of
from .transform import SELF_ELEMENT_SKILL, transform_skill

#: 9 宫格与横排数（横排 = slot % 3，见模块文档）
SLOT_COUNT = 9
ROW_COUNT = 3

#: 算子名（报告与遥测的键，按演示顺序；affix_switch 排最后，只在三档都留了配额时启用）
OPERATORS = ("position_swap", "counter_sub", "skill_switch", "crossover", "affix_switch",
             "speed_boost", "hero_guard")

#: 算子中文名（终端与报告用）
OPERATOR_LABELS = {"position_swap": "站位微调", "counter_sub": "对策替换",
                   "speed_boost": "抢先手换人", "hero_guard": "英雄技授予者护位",
                   "skill_switch": "技能切换", "crossover": "精英交叉",
                   "affix_switch": "阵型加成切换"}

#: 三档搜索预算：rounds = 局部搜索轮数；elites = 每轮参战精英数；
#: operators = 该档每轮各算子**总**配额（跨精英合计，不是每个精英各一份）。
#: R2-B3：affix_switch 的配额刻意压得很小——fast 档本身只有 18 候选 + 3 种子粗筛，
#: 一股脑塞进几十个 affix 变体会把原本的好候选挤出精评（Round 2 探针 A 的教训）。
#: fast 只给 1 个精英试 2 档、standard 2 个、deep 4 个，总计新增评估量 < 5% 候选数。
SEARCH_PRESETS = {
    # 2026-12-03（B-4）：新增 speed_boost（抢先手换人）与 hero_guard（英雄技授予者护位）。
    # 两者都是**条件触发型**算子（后手才出 / 授予者在前排才出），多数守阵下产出 0 套，
    # 因此给出的配额很小，对 fast 档耗时的实际影响可忽略；standard/deep 各给 4–6 套。
    # R2-REC-2（2026-12-05）：fast 档 `counter_sub` 从 0 提到 2 —— 只用这 2 个配额做**定向**
    # 替换：优先把「我方拥有 + 阶位 >= 7 + 守阵库高频出场」但精英阵没带的核心本体换进来
    # （见 `SearchContext.priority_cores`）。实测 2 套候选只增加约 1–2 s，远小于它带来的
    # 覆盖度收益（否则高价值新核心永远进不了 fast 档的候选池）。
    "fast": {"rounds": 1, "elites": 4,
             "operators": {"position_swap": 8, "counter_sub": 2, "skill_switch": 0,
                           "crossover": 0, "affix_switch": 1,
                           "speed_boost": 2, "hero_guard": 2}},
    "standard": {"rounds": 1, "elites": 8,
                 "operators": {"position_swap": 16, "counter_sub": 12, "skill_switch": 10,
                               "crossover": 0, "affix_switch": 4,
                               "speed_boost": 6, "hero_guard": 4}},
    "deep": {"rounds": 3, "elites": 10,
             "operators": {"position_swap": 18, "counter_sub": 14, "skill_switch": 12,
                           "crossover": 10, "affix_switch": 6,
                           "speed_boost": 6, "hero_guard": 6}},
}

#: REC-3-4（2026-12-05）：`affix_switch` 在 fast 档也要覆盖**前 2 名精英**，
#: 每个精英试「关键档位」（按 `affix_order` 排序后的前 N 档），并在报告里给出
#: `affix_sensitivity`（同阵容不同档位的胜率极差），证明这一维度真的被评估过。
AFFIX_ELITES = {"fast": 2, "standard": 2, "deep": 4}

#: 每个精英试几档（fast 档只有 1 个运营商配额，所以这里只是「关键档位」上限）。
AFFIX_LEVELS_PER_ELITE = {"fast": 2, "standard": 2, "deep": 2}

#: 合法阵型加成档位（官方 `FormationAffixAttributeConfig` 的 0–9；只读静态表，绝不编造编号）。
AFFIX_RANGE = tuple(range(10))

#: 对策标签（顺序即兜底优先级）
#:
#: R3-2（2026-12-05）：新增三类针对高难守阵（尤其排位 `buff_id=26 繁花成阵` 的续航/回复/
#: 护盾/高防，以及 22 战意强化、24 强敌限制）的对策标签：anti_heal（禁疗/降回复）、
#: burst（高爆发/真伤/毁灭伤害）、soul_drain（降魂/吸魂）。`flex_meta` 必须保持最后一位
#: ——`counter_priorities()` 的兜底顺序与 CLI 展示都按它收尾。
COUNTER_TAGS = ("dispel", "immunity", "anti_stealth", "shield_break",
                "anti_heal", "burst", "soul_drain", "flex_meta")
COUNTER_TAG_NAMES = {"dispel": "驱散/净化", "immunity": "免疫/霸体", "anti_stealth": "反隐/显形",
                     "shield_break": "破盾/穿透", "anti_heal": "禁疗/降回复",
                     "burst": "高爆发/真伤", "soul_drain": "降魂/吸魂",
                     "flex_meta": "通用强力位"}

#: 对策标签的关键词规则：(必须出现的词, 同时需要的限定词 或 ())
#: 文案来自官方技能表 src["skills"] 与词条表 src["entries"]（离线）。
TAG_RULES = {
    "dispel": (("清除", ("增益", "状态", "效果")),
               ("解除", ("异常", "控制", "负面", "无法", "状态", "限制")),
               ("净化", ()), ("驱散", ())),
    "immunity": (("免疫", ()), ("霸体", ()), ("免控", ()), ("异常免疫", ())),
    "anti_stealth": (("优先攻击隐身", ()), ("反隐", ()), ("显形", ()), ("破隐", ()),
                     ("无视隐身", ()), ("优先攻击", ("隐身",))),
    "shield_break": (("无视格挡", ()), ("无视护盾", ()), ("无视灵盾", ()), ("破盾", ()),
                     ("穿透", ()), ("固伤", ()), ("真伤", ()), ("毁灭伤害", ())),
    # R3-2：破「续航/回复/护盾/高防」类守阵（26 繁花成阵的典型特征）
    "anti_heal": (("禁疗", ()), ("无法回血", ()), ("不能回血", ()), ("禁止回复", ()),
                  ("疗愈衰减", ()),
                  ("回复效果", ("降低", "无效", "减少")),
                  ("治疗", ("降低", "无效", "减少")),
                  ("回血", ("降低", "无效", "减少"))),
    # R3-2：高爆发/无视防御的真实伤害类（22 战意强化、24 强敌限制下靠它抢先突破）
    "burst": (("毁灭伤害", ()), ("真实伤害", ()), ("无视防御", ()),
              ("暴击伤害", ("提升", "增加")),
              ("伤害提升", ("100%", "120%", "150%", "200%", "250%", "300%")),
              ("额外伤害", ("目标最大生命", "生命上限"))),
    # R3-2：削对方通灵之魂，专门拆「通灵/复生/续航」链条
    "soul_drain": (("降魂", ()), ("吸取", ("通灵之魂", "魂")),
                   ("扣除", ("通灵之魂",)), ("减少", ("通灵之魂",))),
}

#: 我方单位技能号来源字段（官方图鉴记录；缺省 0 表示没有该技能）
SKILL_FIELDS = ("norSkillNo", "ultSkillNo", "ultSuperSkillNo", "heroSkillNo", "psychicsSkillNo",
                "legendSkillNo", "dragonJobSkillNo", "largeSkillNo", "yuanLiSkillNo",
                "transformSkillNo")

#: 敌方特征判定用的文本关键词（只做「有没有」的粗判，决定对策标签优先级）
#: R3-2：新增 heal（续航/回复）与 revive（复生/复活）两类——26 繁花成阵与大量排位守阵
#: 的核心威胁就是「打不死/一直回」，必须让 counter_sub 优先选禁疗与降魂。
ENEMY_FEATURE_WORDS = {"stealth": ("隐身",), "shield": ("灵盾", "护盾"),
                       "buff": ("增益", "提升", "免疫"),
                       "control": ("控制", "负面", "无法行动", "封印", "眩晕"),
                       "heal": ("回复", "治疗", "续航", "生命恢复", "回血"),
                       "revive": ("复生", "复活")}

#: 每类对策池最多保留的本体数（抽样空间上限）
POOL_LIMIT = 40

#: R2-REC-2（2026-12-05）：fast 档 `counter_sub` 里**定向核心替换**的配额上限。
#: 这 2 个配额只用来把「我方拥有 + 阶位 >= 7 + 守阵库高频出场」的核心本体换进精英阵；
#: 用满之后才回到原来的「对策标签轮转」逻辑。standard/deep 不走这条捷径（配额本来就够）。
CORE_SUB_QUOTA = 2


def _int(value):
    """宽松转整数（bool / None / 非数字返回 None）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _candidate_speed_risk(value):
    """候选/行 → `speed_risk`（优先 `stats.speed_risk`，退化到 `speed_margin` 现算）。

    与 `recommend_eval.SPEED_SAFE_MARGIN` / `SPEED_RISK_BORDERLINE` 同源：这里只借用
    `speed_risk_of` 这一个纯函数，不复制阈值常量，保证「saturated 模式只给 borderline
    精英出抢先手变体」的判据与排序/报告完全一致。
    """
    if not isinstance(value, dict):
        return None
    risk = value.get("speed_risk")
    if risk:
        return risk
    stats = value.get("stats") or {}
    if stats.get("speed_risk"):
        return stats["speed_risk"]
    margin = stats.get("speed_margin")
    if margin is None:
        margin = value.get("speed_margin")
    if isinstance(margin, bool) or not isinstance(margin, (int, float)):
        return None
    from .recommend_eval import speed_risk_of

    return speed_risk_of(float(margin))


#: M1（R2-B3）：复合属性查表键的解析直接复用 `combat_math.first_element_part`，
#: 不在本模块维护第二份实现——两处判据一旦漂移，搜索期属性排序与引擎克制结算就会不同源。
#: 保留同名别名以兼容既有外部/单测引用（`_first_element_part is first_element_part`）。
_first_element_part = first_element_part


def element_key(value):
    """任意属性取值 → `restraint.coeffs` 的**单值查表键**（字符串，缺失时为空串）。

    `combat_math.first_element_part` 的口径是「字符串才拆逗号、其余原样返回」，所以这里先做
    轻量规整（None → 空串、其他类型 → `str().strip()`），再交给同一个函数拆首成分。
    这样既保持与引擎完全同源，又让 `_attribute_order` 的键是稳定的字符串（旧口径：
    `None → ""`、`23 → "23"`、`" 27 " → "27"`、`"10023, 23" → "10023"`）。
    """
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    part = first_element_part(text)
    return str(part or "").strip()


#: R3-2（2026-12-05）：难度自适应搜索模式。
#:
#: 背景：fast 档原来对任何守阵都用同一套配额（skill_switch=0 / crossover=0 / counter_sub=2），
#: 遇到高难守阵（如排位榜 1 NessAyy 的 buff_id=26 繁花成阵）时最高模拟胜率只有 0.30、
#: Top1 holdout 0%；而饱和守阵（squeeas / bmz易，全员 100%）又会白跑一堆冗余换人。
#: 现在按粗筛结果分三档：
#:
#: - hard：最高胜率 < ADAPTIVE_HARD_WIN_RATE（0.50）→ fast 档激活轻量定向
#:   skill_switch(4) / crossover(2)，counter_sub 从 2 提到 4（多出来的 2 个配额只用于
#:   针对敌方机制与场景 buff_id 的克制标签）；第 1 轮严格提升才触发第 2 轮爬山；
#: - saturated：粗筛早停已触发且「全胜且干净」候选 >= ADAPTIVE_SATURATED_ALL_WIN（4）
#:   → 精简配额：跳过冗余换人（counter_sub/skill_switch/crossover/hero_guard = 0），
#:   只保留 position_swap 提存活/降回合、affix_switch 探敏感度、以及**仅对
#:   speed_risk == "borderline" 的精英**触发 speed_boost；
#: - normal：其余情形，沿用当前标准配额（逐字段零行为变化）。
ADAPTIVE_MODES = ("hard", "normal", "saturated")
ADAPTIVE_HARD_WIN_RATE = 0.50
ADAPTIVE_SATURATED_ALL_WIN = 4
ADAPTIVE_HARD_OVERRIDES = {"skill_switch": 4, "crossover": 2, "counter_sub": 4}
ADAPTIVE_SATURATED_OVERRIDES = {"counter_sub": 0, "skill_switch": 0, "crossover": 0,
                                "hero_guard": 0, "speed_boost": 2}
#: hard 模式第 1 轮后严格提升才允许第 2 轮（fast 档上限 2 轮，不提升立刻停）。
ADAPTIVE_HARD_MAX_ROUNDS = 2
#: hard 模式第 2 轮的配额缩放系数。
#:
#: **实测定案：保持 1.0（不缩额）**。2026-12-05 在排位榜 1 `NessAyy`（`buff_id=26`）上
#: 做过 A/B：第 2 轮半额（`0.5`）虽然把局部搜索从 31.4 s 压到 23.2 s、总耗时 107.3 → 101.3 s，
#: 但 Top1 holdout 从 **40% 掉回 0%**（`top=[0.083, 0.083, 0.083, 0.0, 0.3, 0.1]`），
#: 与关闭自适应（0%）持平——说明破阵提升完全来自第 2 轮的**全额**定向变异。
#: 因此这里保留 1.0，第 2 轮沿用第 1 轮配额；「不提升即停」仍是硬护栏（不提升不会跑第 2 轮）。
ADAPTIVE_HARD_ROUND2_SCALE = 1.0


def adaptive_mode_of(rows, coarse_info=None, preset="fast"):
    """当前评估结果 → `(模式, 证据 dict)`；纯函数、确定性。

    判据顺序（先饱和后困难）：

    1. `saturated`：粗筛早停触发 且 全胜且干净候选 >= `ADAPTIVE_SATURATED_ALL_WIN`；
    2. `hard`：最高模拟胜率 < `ADAPTIVE_HARD_WIN_RATE`；
    3. `normal`：其余。

    证据里带阈值与实际读数，报告与单测都能直接复核「为什么判成这一档」。
    """
    info = coarse_info or {}
    rates = []
    for row in rows or ():
        stats = (row or {}).get("stats") or {}
        if not stats.get("valid"):
            continue
        value = stats.get("win_rate")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            rates.append(float(value))
    best = max(rates) if rates else 0.0
    all_win = int(info.get("coarse_all_win") or 0)
    early = bool(info.get("coarse_early_stop_triggered"))
    evidence = {"preset": preset, "best_win_rate": best,
                "coarse_all_win": all_win,
                "coarse_early_stop_triggered": early,
                "hard_threshold": ADAPTIVE_HARD_WIN_RATE,
                "saturated_all_win_threshold": ADAPTIVE_SATURATED_ALL_WIN,
                "rule": ("早停触发且全胜候选 >= %d 判 saturated；否则最高胜率 < %.2f 判 hard；"
                         "其余 normal" % (ADAPTIVE_SATURATED_ALL_WIN, ADAPTIVE_HARD_WIN_RATE))}
    if early and all_win >= ADAPTIVE_SATURATED_ALL_WIN:
        return "saturated", evidence
    if best < ADAPTIVE_HARD_WIN_RATE - 1e-9:
        return "hard", evidence
    return "normal", evidence


def adaptive_budget(mode, preset="fast", search_params=None):
    """模式 → `(算子配额覆写 dict, 轮数上限)`。

    只对 `fast` 档应用覆写：standard/deep 本来就有 skill_switch/crossover 配额，再改会破坏
    既有预算口径（任务书也只要求 fast 档激活）。其它档返回空覆写与原轮数，行为零变化。
    """
    params = search_params or {}
    rounds = int(params.get("rounds") or 1)
    if str(preset) != "fast":
        return {}, rounds
    if mode == "hard":
        return dict(ADAPTIVE_HARD_OVERRIDES), max(rounds, ADAPTIVE_HARD_MAX_ROUNDS)
    if mode == "saturated":
        return dict(ADAPTIVE_SATURATED_OVERRIDES), max(1, rounds)
    return {}, rounds


def merge_search_budget(base, overrides=None):
    """算子配额合并：以基础预算为底，覆写只改指定键（其它算子配额原样保留）。"""
    merged = dict(base or {})
    for key, value in (overrides or {}).items():
        if key in OPERATORS:
            merged[key] = int(value)
    return merged


def round_budget(budget, round_index, scale=ADAPTIVE_HARD_ROUND2_SCALE):
    """某一轮的**实际**算子配额：第 0 轮原样；第 1 轮起按 `scale` 缩小（至少 1 个）。

    R3-2「第 2 轮爬山精修」：第 1 轮已经做过全局定向探索，第 2 轮只在前 1 轮最优附近再推一把。
    只对**原本配额 > 0** 的算子保留「至少 1」——原本被关掉的算子（例如 saturated 模式的
    counter_sub=0）绝不会因为缩额而被重新打开。
    """
    budget = dict(budget or {})
    if int(round_index or 0) <= 0:
        return budget
    scale = float(scale or 0.0)
    if scale <= 0.0 or scale >= 1.0:
        return budget
    out = {}
    for key, value in budget.items():
        try:
            quota = int(value)
        except (TypeError, ValueError):
            out[key] = value
            continue
        if quota <= 0:
            out[key] = 0
            continue
        out[key] = max(1, int(math.ceil(quota * scale)))
    return out


def search_preset(name="standard", **overrides):
    """三档搜索预算 + 单项覆写 → dict（非法档位抛 ValueError，中文原因）。"""
    if name not in SEARCH_PRESETS:
        raise ValueError("搜索预算档位只能是：%s（收到 %r）" % ("、".join(SEARCH_PRESETS), name))
    preset = copy.deepcopy(SEARCH_PRESETS[name])
    preset["preset"] = name
    rounds = overrides.get("rounds")
    if rounds is not None:
        if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 0:
            raise ValueError("搜索轮数应为非负整数（收到 %r）" % (rounds,))
        preset["rounds"] = rounds
    elites = overrides.get("elites")
    if elites is not None:
        if isinstance(elites, bool) or not isinstance(elites, int) or elites < 1:
            raise ValueError("每轮精英数应为正整数（收到 %r）" % (elites,))
        preset["elites"] = elites
    operators = overrides.get("operators")
    if operators:
        merged = dict(preset["operators"])
        for key, value in operators.items():
            if key not in OPERATORS:
                raise ValueError("未知搜索算子 %r（可选：%s）" % (key, "、".join(OPERATORS)))
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("%s 的配额应为非负整数（收到 %r）" % (key, value))
            merged[key] = value
        preset["operators"] = merged
    return preset


# ---------------------------------------------------------------- 阵容骨架助手（纯函数）

def plan_of(lineup):
    """lineup 元数据 → 可变异的最小阵容规格（deep copy，不改入参）。

    结构：{mains: [{slot, race}], links: [{kind, owner_slot, slot, race}], hero, psychic,
    transforms}（与 recommend_candidates.code_from_lineup 的入参同构）。
    """
    lineup = lineup or {}
    mains = []
    for item in lineup.get("mains") or ():
        slot = _int(item.get("slot"))
        race = _int(item.get("race"))
        if slot is None or race is None:
            continue
        mains.append({"slot": slot, "race": race})
    links = []
    for item in lineup.get("links") or ():
        owner = _int(item.get("owner_slot"))
        slot = _int(item.get("slot"))
        race = _int(item.get("race"))
        if owner is None or slot is None or race is None:
            continue
        links.append({"kind": item.get("kind") or "契约", "owner_slot": owner, "slot": slot,
                      "race": race})
    transforms = []
    for item in lineup.get("transforms") or ():
        skill = _int(item.get("skill_id"))
        if skill is None:
            continue
        entry = {"skill_id": skill, "slot": _int(item.get("slot"))}
        if item.get("index") is not None:
            entry["index"] = _int(item.get("index"))
        transforms.append(entry)
    return {"mains": sorted(mains, key=lambda it: it["slot"]),
            "links": sorted(links, key=lambda it: (it["owner_slot"], it["kind"])),
            "hero": _int(lineup.get("hero")), "psychic": _int(lineup.get("psychic")),
            "transforms": transforms}


def main_slots(plan):
    return sorted(int(item["slot"]) for item in plan.get("mains") or ())


def main_race_of(plan, slot):
    for item in plan.get("mains") or ():
        if int(item["slot"]) == int(slot):
            return _int(item.get("race"))
    return None


def occupied_slots(plan):
    """阵里被占用的格子：主精灵的格 + 契约/召唤/神使的 a.p 格（神使与主人同格）。"""
    out = set(main_slots(plan))
    for item in plan.get("links") or ():
        owner = _int(item.get("owner_slot"))
        slot = _int(item.get("slot"))
        if (item.get("kind") or "契约") == "神使":
            if owner is not None:
                out.add(owner)
        elif slot is not None:
            out.add(slot)
    return out


def start_units(plan):
    """开战就在场的单位（主精灵 + 契约/召唤 + 神使），与 bi=24 的计数口径一致。

    bi=24（scene_paiwei._enemy_board_units）把主精灵、契约/召唤与神使都算进「最高战力 2 位」的
    候选；异灵/克隆/天觉这类开战后才出现的不算（搜索只处理阵型代码里的这些格子，正好同口径）。
    """
    units = []
    for item in plan.get("mains") or ():
        units.append({"slot": int(item["slot"]), "race": _int(item["race"]), "kind": "main"})
    for item in plan.get("links") or ():
        kind = item.get("kind") or "契约"
        slot = _int(item.get("slot"))
        owner = _int(item.get("owner_slot"))
        units.append({"slot": owner if kind == "神使" and owner is not None else slot,
                      "race": _int(item.get("race")), "kind": kind})
    return [unit for unit in units if unit["slot"] is not None and unit["race"] is not None]


def row_totals(plan, powers, rows=ROW_COUNT):
    """按横排 = slot % 3（引擎口径）汇总极限战斗力；缺战力按 0 计（与 24 号处理器的取战力口径一致）。"""
    totals = dict((row, 0.0) for row in range(rows))
    for unit in start_units(plan):
        totals[row_of(unit["slot"])] += float(powers.get(unit["race"]) or 0.0)
    return totals


def _row_value(mapping, row):
    """从 row → 值 的映射里取值（兼容 int 键与 JSON 化后的 str 键）。"""
    mapping = mapping or {}
    if row in mapping:
        return mapping[row]
    return mapping.get(str(row)) or 0.0


def strongest_row(totals):
    """和最高的横排；并列取横排编号小的（守阵威胁特征与旧版 24 的横排口径一致）。

    注：2026-11-27 的新版 24 已不再「选最高 1 排」——改为敌阵全员双减、我方最高战力 2 位
    出手后解除，所以这里只服务于 enemy_features 的横排威胁描述与算子 1 的近似代价。
    """
    return min(totals, key=lambda row: (-totals[row], row))


# ---------------------------------------------------------------- 对策池

def skill_texts(src, race):
    """一个本体（按图鉴记录）全部技能与词条文本 → 一段文本（离线技能表 + 词条表）。

    技能号来源：图鉴记录的 SKILL_FIELDS；文本取 src["skills"]（官方技能表）的 name + desc，
    再把描述里出现的 [词条] 名称换成词条原文（src["entries"]），这样「免疫初级负面效果」
    这类写在词条里的机制也能命中。皮肤记录自己的技能号优先，缺失再看 groupRaceId 本体。
    """
    dictionary = (src or {}).get("dictionary") or {}
    pet = dictionary.get(str(race)) or {}
    base = dictionary.get(str(pet.get("groupRaceId") or 0)) or {}
    parts = []
    for field in SKILL_FIELDS:
        for record in (pet, base):
            skill_id = _int(record.get(field))
            if not skill_id:
                continue
            item = (src.get("skills") or {}).get(str(skill_id)) or {}
            parts.append(str(item.get("name") or ""))
            parts.append(str(item.get("desc") or ""))
    text = " ".join(parts)
    entries = (src or {}).get("entries") or {}
    if entries and "[" in text:
        for name, item in entries.items():
            if not isinstance(item, dict):
                continue
            if "[" + str(name) + "]" in text:
                text += " " + str(item.get("desc") or "")
    return text


def match_tags(text):
    """文本 → 命中的对策标签列表（按 COUNTER_TAGS 顺序，去重）。"""
    hits = []
    for tag in COUNTER_TAGS:
        if tag == "flex_meta":
            continue
        for word, qualifiers in TAG_RULES.get(tag) or ():
            if word not in text:
                continue
            if qualifiers and not any(qual in text for qual in qualifiers):
                continue
            hits.append(tag)
            break
    return hits


def build_counter_pool(src, roster, frequency=None, base_of=None, bans=None):
    """背包（按本体归并皮肤、取最强实例）→ 五类对策池（含每类摘要）。

    frequency：可选 {本体: 权重}，给 flex_meta 加「高频强力位」偏好（守阵出现次数等）。
    Phase 4：bans 里的本体（含皮肤归并）不进任何对策池 —— 单卡替换绝不产出被禁精灵。
    Phase 2（P0-2）：名称改用原始图鉴记录的 orgName（旧口径 race_info 的 name 也来自 orgName，
    这里显式走 roster_maps_full 的 full，替换提示里才能出现真名而不是编号）。
    返回 {"units": {tag: [unit…]}, "summary": {…}}；unit = {race, name, power, base, tags}；
    每类按 (frequency, power) 降序，最多保留 POOL_LIMIT 只。
    """
    from . import arena_config

    info, by_base, base_of_fn, bases, full = cand_mod.roster_maps_full(src, roster)
    base_of = base_of or base_of_fn
    item = arena_config.normalize_bans(bans)
    banned_ids = arena_config.expand_banned_species(item, base_of)
    frequency = frequency or {}
    units = []
    for base in sorted(by_base):
        if arena_config.species_is_banned(base, banned_ids, base_of):
            continue
        pets = by_base.get(base) or []
        power = max([_number(pet.get("power_max")) or _number(pet.get("power")) or 0.0
                     for pet in pets] or [0.0])
        name = ((full or {}).get(base) or {}).get("orgName") \
            or (bases.get(base) or {}).get("name") or str(base)
        units.append({"race": base, "name": name, "power": float(power),
                      "tags": match_tags(skill_texts(src, base)),
                      "frequency": float(frequency.get(base) or 0.0)})
    pool = dict((tag, []) for tag in COUNTER_TAGS)
    for unit in units:
        for tag in unit["tags"]:
            pool[tag].append(unit)
    pool["flex_meta"] = list(units)
    for tag in COUNTER_TAGS:
        pool[tag] = sorted(pool[tag], key=lambda item: (-item["frequency"], -item["power"],
                                                       item["race"]))[:POOL_LIMIT]
    summary = {"tags": dict((tag, len(pool[tag])) for tag in COUNTER_TAGS),
               "units": len(units),
               "rules": dict((tag, [word for word, _q in (TAG_RULES.get(tag) or ())])
                             for tag in COUNTER_TAGS if tag != "flex_meta"),
               "source": "官方技能表 src[skills] + 词条表 src[entries]（离线）",
               "frequency": "守阵出现频率 + 本体极限战斗力"}
    return {"units": pool, "summary": summary}


# ---------------------------------------------------------------- 守阵特征

def enemy_features(src, cache, base_of=None):
    """守阵 → 搜索用特征：横排分布/威胁、属性、防御之力、可用对策标签优先级。

    - row_threat：各横排（slot % 3）守方单位极限战斗力之和，判断「哪些横排压力大」；
    - depth_front：各横排首列（slot // 3 == 0）的守方战力之和，判断「首位点杀压力」；
    - stealth/shield/buff/control：守方技能/词条文本里有没有对应机制，决定对策标签优先级。
    """
    opponent = getattr(cache, "opponent", None) or {}
    buff = _int(opponent.get("defense_buff"))
    units = list(getattr(cache, "enemy_units", ()) or ())
    base_of = base_of or (lambda race: race)
    rows = dict((row, 0) for row in range(ROW_COUNT))
    row_threat = dict((row, 0.0) for row in range(ROW_COUNT))
    depth_front = dict((row, 0.0) for row in range(ROW_COUNT))
    elements = {}
    tags = {"stealth": False, "shield": buff == 22, "buff": False, "control": False,
            "heal": False, "revive": False}
    total = 0.0
    for unit in units:
        slot = _int(unit.get("slot"))
        race = _int(unit.get("race_id"))
        if slot is None or race is None:
            continue
        power = _number(unit.get("power_max"))
        if power is None:
            try:
                power = dictionary_power_max(src, race)[0]
            except Exception:                          # noqa: BLE001 - 特征分析失败不拖垮搜索
                power = None
        power = float(power or 0.0)
        total += power
        row = row_of(slot)
        rows[row] += 1
        row_threat[row] += power
        if depth_of(slot) == 0:
            depth_front[row] += power
        element = str(unit.get("element") or "")
        if element:
            elements[element] = elements.get(element, 0) + 1
        text = skill_texts(src, base_of(race))
        for key, words in ENEMY_FEATURE_WORDS.items():
            if any(word in text for word in words):
                tags[key] = True
    return {"defense_buff": buff, "unit_count": len(units), "total_power": round(total, 3),
            "rows": dict(rows), "row_threat": dict((row, round(value, 3))
                                                   for row, value in row_threat.items()),
            "depth_front": dict((row, round(value, 3))
                                for row, value in depth_front.items()),
            "elements": dict(sorted(elements.items())), "tags": tags,
            "strongest_row": strongest_row(row_threat) if total else 0}


def counter_priorities(features):
    """守阵特征 → 对策标签优先级（守方有对应机制才排前面，最后固定带通用位）。"""
    tags = features.get("tags") or {}
    buff = features.get("defense_buff")
    ordered = []
    # R3-2：先按「守阵真实威胁」排——26 繁花成阵 = 续航/回复/护盾/高防，所以禁疗与高爆发
    # 排最前；22 战意强化靠破盾；24 强敌限制削我方双攻，靠高爆发+免疫抢节奏。
    if tags.get("heal") or buff == 26:
        ordered.append("anti_heal")
    if tags.get("stealth"):
        ordered.append("anti_stealth")
    if tags.get("shield") or buff == 22:
        ordered.append("shield_break")
    if tags.get("buff"):
        ordered.append("dispel")
    if tags.get("control"):
        ordered.append("immunity")
    if buff in (26, 22, 24):
        ordered.append("burst")
    if tags.get("revive") or buff == 26:
        ordered.append("soul_drain")
    for tag in COUNTER_TAGS:
        if tag not in ordered:
            ordered.append(tag)
    return ordered

# ---------------------------------------------------------------- 搜索上下文

class SearchContext(object):
    """一次推荐内的搜索状态：背包/战力/对策池/守阵特征/已见代码 + 每个算子的遥测。

    生命周期与一次 recommend() 相同；register() 先登记 Phase 1 模板候选，保证搜索不会
    产出与模板重复的代码；candidate_of() 是唯一的「合法性预筛 + 去重」出口。
    """

    def __init__(self, src, roster, scene_name=None, cache=None, hero_priority=None,
                 counter_pool=None, frequency=None, frequency_total=None, log=None,
                 mode=None, bans=None):
        from . import arena_config

        self.mode, self.mode_rule, self.bans = lineup_mod._resolve_mode(mode, bans)
        self.src = src
        self.roster = roster
        self.scene_name = scene_name or (self.mode_rule.scene if self.mode_rule else None)
        self.cache = cache
        self.log = log or (lambda *_args, **_kwargs: None)
        (self.info, self.by_base, self.base_of, self.bases,
         self.full) = cand_mod.roster_maps_full(src, roster)
        self.banned_species = arena_config.expand_banned_species(self.bans, self.base_of)
        self.hero_priority = tuple(hero_priority or cand_mod.HERO_PRIORITY)
        self.powers = self._owned_powers()
        self.main_limit, self.link_limit = cand_mod.scene_limits(self.scene_name,
                                                                 mode=self.mode)
        self.self_element_ids = self._self_element_skill_ids()
        self.enemy = enemy_features(src, cache, base_of=self.base_of)
        self.pool = counter_pool or build_counter_pool(src, roster, frequency=frequency,
                                                      base_of=self.base_of, bans=self.bans)
        # R2-REC-2：守阵库出场频次（本体 → 守阵出场条数）与该库的总守阵数。
        # 由候选生成阶段算好后经 recommend() 传进来（`candidates.core_frequency` /
        # `candidates.meta_core.total_defends`），搜索不再自己扫一遍 capture/。
        self.frequency = dict(frequency or {})
        self.frequency_total = int(frequency_total or 0)
        self._priority_cores_cache = None
        self.counter_priorities = counter_priorities(self.enemy)
        # R2-B3：affix 搜索开关——`affix_lock` 是把用户/调用方**显式锁定**的阵型加成；
        # 锁定时 affix_switch 算子一律不产出（尊重 --affix K 的语义，绝不擅自改用户的档位）。
        self.affix_lock = None
        self.seen_signatures = set()
        self.seen_codes = set()
        self.affix_variants = []
        self.stats = dict((op, {"generated": 0, "valid": 0, "deduped": 0, "rejected": 0})
                          for op in OPERATORS)
        self.generated = 0
        self.valid = 0
        self.deduped = 0
        self.rejected = 0
        self.seconds = 0.0
        self.rounds = 0
        self.per_round = []
        self.notes = []
        self.search_preset_name = None
        # R3-2：难度自适应模式（由 recommend() 在粗筛后写入；None = 未启用自适应）
        self.adaptive_mode = None
        self.adaptive_evidence = {}
        # R3-2（saturated）：speed_boost 只对 speed_risk == "borderline" 的精英触发
        self.speed_boost_only_borderline = False
        # R3-3：真实战报引导——{code: {"real_wins", "real_losses", "guided"}}
        self.real_guidance = {}
        self.real_guided_parents = []

    # ---- 基础信息 ------------------------------------------------------
    def _owned_powers(self):
        """本体 → 极限战斗力（背包 power_max；缺时退回 power）。"""
        powers = {}
        for base, pets in (self.by_base or {}).items():
            values = []
            for pet in pets:
                value = _number(pet.get("power_max"))
                if value is None:
                    value = _number(pet.get("power"))
                if value is not None:
                    values.append(float(value))
            powers[base] = max(values) if values else 0.0
        return powers

    def _self_element_skill_ids(self):
        table = (self.src or {}).get("transform_skills") or {}
        out = set()
        for skill_id, item in table.items():
            if isinstance(item, dict) and item.get("type") == SELF_ELEMENT_SKILL:
                number = _int(item.get("id", skill_id))
                if number is not None:
                    out.add(number)
        return out

    def power_of(self, race):
        return float(self.powers.get(self.base_of(race), 0.0) or 0.0)

    def is_self_element(self, skill_id):
        return _int(skill_id) in self.self_element_ids

    def name_of(self, race):
        record = (self.bases or {}).get(self.base_of(race)) or {}
        if record.get("name"):
            return record["name"]
        return ((self.src.get("dictionary") or {}).get(str(race)) or {}).get("orgName") or str(race)

    def hero_skill_of(self, race):
        dictionary = self.src.get("dictionary") or {}
        pet = dictionary.get(str(race)) or {}
        base_pet = dictionary.get(str(self.base_of(race))) or {}
        skill = _int(pet.get("heroSkillNo")) or _int(base_pet.get("heroSkillNo")) or 0
        if not skill:
            return None
        job = pet.get("job") or base_pet.get("job")
        ok, _why = hero_grantor(job, skill, self.src.get("job_types"))
        return skill if ok else None

    def psychic_of(self, race):
        dictionary = self.src.get("dictionary") or {}
        pet = dictionary.get(str(race)) or {}
        base_pet = dictionary.get(str(self.base_of(race))) or {}
        return _int(pet.get("psychicsSkillNo")) or _int(base_pet.get("psychicsSkillNo")) or None

    def team_psychics(self, plan):
        banned = set(self.bans.banned_psychics)
        out = []
        for unit in start_units(plan):
            skill = self.psychic_of(unit["race"])
            if skill and skill not in out and skill not in banned:
                out.append(skill)
        return out

    def hero_grantors(self, plan):
        """{英雄技: [授予者格…]}（主精灵 + 独立占格的契约/召唤，与 hero_candidates 同口径）。"""
        out = {}
        for unit in start_units(plan):
            if unit["kind"] not in ("main", "契约", "召唤"):
                continue
            skill = self.hero_skill_of(unit["race"])
            if skill:
                out.setdefault(skill, []).append(unit["slot"])
        return dict((skill, sorted(set(slots))) for skill, slots in out.items())

    # ---- 合法性预筛 + 去重 ---------------------------------------------
    def register(self, candidate):
        """登记一个已存在的候选（Phase 1 模板），保证搜索不重复产出同一套阵容。"""
        signature = candidate.get("signature")
        if signature:
            self.seen_signatures.add(signature)
        code = candidate.get("code")
        if code:
            self.seen_codes.add(code)

    def candidate_of(self, plan, operator, parent=None, note="", extra_meta=None,
                      affix=None):
        """变异方案 → 合法候选（不过门禁/重复时返回 None，并如实累计遥测）。

        R2-B3：`affix` 显式给出时（affix_switch 算子）就用它写进阵型代码的 a 字段；
        缺省时沿用父候选的档位（`position_swap` 等既有算子行为一字不变）。
        """
        stats = self.stats.setdefault(operator, {"generated": 0, "valid": 0, "deduped": 0,
                                                "rejected": 0})
        stats["generated"] += 1
        self.generated += 1
        parent_affix = parent.get("affix") if isinstance(parent, dict) else None
        target_affix = parent_affix if affix is None else affix
        try:
            code, decoded, notes, errors, _repaired = cand_mod.validate_lineup(
                self.src, self.roster, plan, mode=self.mode, bans=self.bans,
                power_of=self.power_of, affix=target_affix)
        except Exception as exc:                       # noqa: BLE001 - 单步变异失败不能拖垮搜索
            stats["rejected"] += 1
            self.rejected += 1
            self.log("搜索：%s 变异被拒（%s）" % (OPERATOR_LABELS.get(operator, operator), exc))
            return None
        if code is None:
            stats["rejected"] += 1
            self.rejected += 1
            if errors:
                self.log("搜索：%s 变异不合法（%s）" % (OPERATOR_LABELS.get(operator, operator),
                                                    errors[0]))
            return None
        stats["valid"] += 1
        self.valid += 1
        signature = cand_mod.signature_of(decoded)
        if signature in self.seen_signatures or code in self.seen_codes:
            stats["deduped"] += 1
            self.deduped += 1
            return None
        self.seen_signatures.add(signature)
        self.seen_codes.add(code)
        label = "%s·%s" % (OPERATOR_LABELS.get(operator, operator), note or "变异")
        meta = {"operator": operator, "operator_label": OPERATOR_LABELS.get(operator, operator),
                "parent_code": parent.get("code") if parent else None,
                "parent_label": parent.get("label") if parent else None,
                "mutation_note": note}
        if affix is not None:
            meta["affix_from"] = (0 if parent_affix is None else int(parent_affix))
            meta["affix_to"] = int(affix)
        if extra_meta:
            meta.update(extra_meta)
        return {"code": code, "signature": signature,
                "affix": 0 if target_affix is None else int(target_affix), "source": "search",
                "label": label, "meta": meta, "lineup": cand_mod.lineup_of_code(decoded),
                "warnings": list(notes), "roundtrip_ok": True, "decoded": decoded,
                "operator": operator, "parent_code": meta["parent_code"],
                "mutation_note": note}

    # ---- 启发式代价 ----------------------------------------------------
    def position_cost(self, plan):
        """站位方案 → 可比代价元组（越小越好）。

        - bi=24（强敌限制）：代价 = 战力之和最高那一排里核心单位的战力之和（第一项）、该排总战力
          （第二项）→ 越小 = 主力越分散 / 由非核心承压。**注意**：2026-11-27 的新版 24 是「敌阵
          全员双减、我方最高战力 2 位出手后解除」，按横排汇总只是近似口径，引擎行为不以它为准；
        - 其他守阵：代价 = 核心单位所在横排的敌方威胁（row_threat，第一项）与首列威胁
          （depth_front，第二项）的归一化和 → 越小 = 主力避开高威胁横排与首位对位。
        """
        core = self.core_slots(plan)
        units = start_units(plan)
        if self.enemy.get("defense_buff") == 24:
            totals = row_totals(plan, dict((unit["race"], self.power_of(unit["race"]))
                                          for unit in units))
            row = strongest_row(totals)
            hit = [unit for unit in units if row_of(unit["slot"]) == row]
            core_power = sum(self.power_of(unit["race"]) for unit in hit
                             if unit["kind"] == "main" and unit["slot"] in core)
            return (round(core_power, 3), round(totals[row], 3), row)
        threat = self.enemy.get("row_threat") or {}
        front = self.enemy.get("depth_front") or {}
        total = sum(threat.values()) or 1.0
        exposure = front_exposure = 0.0
        for unit in units:
            if unit["kind"] != "main" or unit["slot"] not in core:
                continue
            row = row_of(unit["slot"])
            exposure += float(_row_value(threat, row))
            if depth_of(unit["slot"]) == 0:
                front_exposure += float(_row_value(front, row))
        return (round(exposure / total, 6), round(front_exposure / total, 6), 0)

    def core_slots(self, plan):
        """核心骨架 = 英雄技授予者 + 通灵师 + 幻元技施放者 + 战力最高 2 只主精灵（去重后限量）。"""
        mains = list(plan.get("mains") or ())
        ordered = []
        hero = _int(plan.get("hero"))
        if hero:
            slots = self.hero_grantors(plan).get(hero) or []
            if slots:
                ordered.append(slots[0])
        psychic = _int(plan.get("psychic"))
        if psychic:
            for unit in start_units(plan):
                if unit["kind"] == "main" and self.psychic_of(unit["race"]) == psychic:
                    ordered.append(unit["slot"])
                    break
        for item in plan.get("transforms") or ():
            if self.is_self_element(item.get("skill_id")) and _int(item.get("slot")) is not None:
                ordered.append(_int(item.get("slot")))
                break
        for item in sorted(mains, key=lambda it: (-self.power_of(it["race"]), it["slot"])):
            ordered.append(item["slot"])
        core = []
        for slot in ordered:
            if slot is None or slot in core:
                continue
            core.append(slot)
        limit = self.main_limit or len(mains) or 6
        cap = max(1, min(4, int(limit) - 1))
        return set(core[:cap])

    # ---- 算子 1：9 宫格站位微调 ----------------------------------------
    def move_unit(self, plan, from_slot, to_slot):
        """把主精灵从 from_slot 换/移到 to_slot，同步维护 links 与 transforms（返回新方案）。"""
        from_slot, to_slot = int(from_slot), int(to_slot)
        if from_slot == to_slot:
            return None
        out = copy.deepcopy(plan)
        slots = dict((int(item["slot"]), int(item["race"])) for item in out.get("mains") or ())
        if from_slot not in slots:
            return None
        race = slots.pop(from_slot)
        if to_slot in slots:
            other = slots.pop(to_slot)
            slots[to_slot] = race
            slots[from_slot] = other
        else:
            slots[to_slot] = race
        out["mains"] = [{"slot": slot, "race": slots[slot]} for slot in sorted(slots)]
        links = []
        for item in out.get("links") or ():
            item = dict(item)
            kind = item.get("kind") or "契约"
            if item.get("owner_slot") == from_slot:
                item["owner_slot"] = to_slot
                if kind == "神使":
                    item["slot"] = to_slot
            elif item.get("owner_slot") == to_slot:
                item["owner_slot"] = from_slot
                if kind == "神使":
                    item["slot"] = from_slot
            links.append(item)
        out["links"] = links
        transforms = []
        for item in out.get("transforms") or ():
            item = dict(item)
            slot = _int(item.get("slot"))
            if slot == from_slot:
                item["slot"] = to_slot
            elif slot == to_slot:
                item["slot"] = from_slot
            transforms.append(item)
        out["transforms"] = transforms
        return out

    def position_swap_plans(self, plan, limit):
        """按代价升序给出换位方案（同排换位、跨排换位、移至空格）；不劣于原方案的才入选。"""
        if limit <= 0:
            return []
        base_cost = self.position_cost(plan)
        slots = main_slots(plan)
        occupied = occupied_slots(plan)
        proposals = []
        for index, first in enumerate(slots):
            for second in slots[index + 1:]:
                moved = self.move_unit(plan, first, second)
                if moved is None:
                    continue
                cost = self.position_cost(moved)
                if cost <= base_cost:
                    proposals.append((cost, (first, second), moved,
                                      "%d↔%d 号格换位" % (first + 1, second + 1)))
        for first in slots:
            for target in range(SLOT_COUNT):
                if target in occupied:
                    continue
                moved = self.move_unit(plan, first, target)
                if moved is None:
                    continue
                cost = self.position_cost(moved)
                if cost <= base_cost:
                    proposals.append((cost, (first, target), moved,
                                      "%d→%d 号格移空位" % (first + 1, target + 1)))
        proposals.sort(key=lambda item: (item[0], item[1]))
        return [(item[2], item[3]) for item in proposals[:limit]]

    # ---- 算子 2：单卡对策替换 ------------------------------------------
    def replace_unit(self, plan, slot, base):
        """把一个主精灵换成 base，去掉它名下的关联/幻元技，并重挑英雄技与通灵技。"""
        slot = int(slot)
        old_race = main_race_of(plan, slot)
        out = copy.deepcopy(plan)
        out["mains"] = [{"slot": int(item["slot"]),
                         "race": int(base) if int(item["slot"]) == slot else int(item["race"])}
                        for item in out.get("mains") or ()]
        links = []
        for item in out.get("links") or ():
            if int(item["owner_slot"]) == slot:
                continue                       # 原主人的契约/召唤/神使一并去掉
            if self.base_of(item["race"]) == base:
                continue                       # 新本体与关联精灵重复（本体去重）
            links.append(item)
        out["links"] = links
        out["transforms"] = [item for item in out.get("transforms") or ()
                             if not (self.is_self_element(item.get("skill_id"))
                                     and _int(item.get("slot")) == slot)]
        self.refresh_grants(out)
        return out, old_race

    def refresh_grants(self, plan):
        """阵容变动后重挑英雄技/通灵技：能沿用就沿用，不能沿用换队内首个合法且未禁用的。"""
        banned_heroes = set(self.bans.banned_heroes)
        granted = cand_mod._granted_for(self.src, plan.get("mains") or (),
                                        plan.get("links") or ())
        granted = dict((skill, slots) for skill, slots in (granted or {}).items()
                       if skill not in banned_heroes)
        if _int(plan.get("hero")) not in granted:
            plan["hero"] = cand_mod._first_priority(granted, self.hero_priority)
        own = self.team_psychics(plan)
        if _int(plan.get("psychic")) not in own:
            plan["psychic"] = own[0] if own else None
        return plan

    # ---- 算子 6：抢先手换人（speed_boost）------------------------------
    def _race_speed(self, race):
        """本体开战速度（优先取背包实际养成速度，其次回退图鉴/mock 的 speed；查不到返回 0）。

        只用于**搜索期的启发式排序**，不进引擎、不改任何战斗判定——引擎自己的先手是按
        存活主体速度求和现算的（见 `engine.py:710-716`），这里只是提前估一下方向。
        """
        base = self.base_of(race)
        pets = (self.by_base or {}).get(base) or []
        if pets:
            # 与 build_slots 同口径：同一本体有多只时按战斗力最高的实例取面板速度
            best = max(pets, key=lambda p: float(_number(p.get("power")) or 0.0))
            value = _number(best.get("speed"))
            if value is None:
                value = _number((best.get("fp_all") or {}).get("速度"))
            if value is not None and value > 0:
                return float(value)
        dictionary = self.src.get("dictionary") or {}
        for key in (str(base), str(race)):
            pet = dictionary.get(key) or {}
            value = _number(pet.get("speed"))
            if value:
                return float(value)
        return 0.0

    def team_speed(self, plan):
        """上阵独立单位（主精灵 + 契约/召唤，不含神使）的速度和 —— 与引擎先手口径同源。"""
        total = 0.0
        for item in plan.get("mains") or ():
            total += self._race_speed(item.get("race"))
        for item in plan.get("links") or ():
            if (item.get("kind") or "契约") == "神使":
                continue                       # 神使与主人同格，不单独计速
            total += self._race_speed(item.get("race"))
        return total

    def enemy_speed(self):
        total = 0.0
        enemy_units = (self.enemy.get("units")
                       or getattr(self.cache, "enemy_units", None) or ())
        for unit in enemy_units:
            if not isinstance(unit, dict):
                continue
            relation = unit.get("relation") or {}
            if relation.get("kind") not in (None, "契约", "召唤"):
                continue
            value = _number(unit.get("speed"))
            if value is None:
                value = _number((unit.get("panel") or {}).get("速度"))
            if value is None:
                value = self._race_speed(unit.get("race_id") or unit.get("race"))
            total += float(value or 0.0)
        return total

    def speed_gap(self, plan):
        """(own_speed, enemy_speed, delta)；delta = own − enemy，> 0 表示我方抢先手。"""
        own = self.team_speed(plan)
        enemy = self.enemy_speed()
        return own, enemy, own - enemy

    def speed_boost_plans(self, plan, limit, window=600.0):
        """后手且差距可追时，定向换入高速单位抢回先手。

        2026-12-03（B-4-1）：5 场真实 PVP 里 `sp` 差 8~38 点就决定整场先手（`team_speeds`
        实测 9340 vs 9311 / 9340 vs 9302），而旧算子没有任何「换速度」的搜索维度。
        这里只在 **delta <= 0 且 |delta| <= window** 时出手：差太多时单卡换人也追不上，
        白白浪费评估预算。
        """
        if limit <= 0:
            return []
        own, enemy, delta = self.speed_gap(plan)
        if own <= 0 or enemy <= 0:
            return []
        if delta > 0 or -delta > float(window):
            return []
        slots = main_slots(plan)
        if not slots:
            return []
        current = dict((slot, main_race_of(plan, slot)) for slot in slots)
        used_bases = set(self.base_of(race) for race in current.values() if race)
        flexible = [slot for slot in slots if slot not in set(self.core_slots(plan))]
        candidates = flexible or slots
        need = -delta + 1.0                        # 至少反超 1 点
        proposals = []
        for slot in candidates:
            old_race = current.get(slot)
            old_speed = self._race_speed(old_race) if old_race else 0.0
            for base, pets in (self.by_base or {}).items():
                if base in used_bases:
                    continue                       # 本体去重
                if base in self.banned_species:
                    continue                 # 显式禁选（已按本体归并）
                gain = self._race_speed(base) - old_speed
                if gain < need:
                    continue
                moved, _old = self.replace_unit(plan, slot, base)
                proposals.append((gain, slot, base, moved,
                                  "%d 号格 %s→%s（速度 +%.0f，追平先手）"
                                  % (slot + 1, self.name_of(old_race or base),
                                     self.name_of(base), gain)))
        proposals.sort(key=lambda item: (item[0], item[1], item[2]))
        return [(item[3], item[4]) for item in proposals[:limit]]

    # ---- 算子 7：英雄技授予者护位（hero_guard）-------------------------
    def hero_grantor_slots(self, plan):
        """当前生效英雄技的授予者所在格位列表（可能多位都能授予）。"""
        hero = _int(plan.get("hero"))
        if not hero:
            return []
        out = []
        for item in plan.get("mains") or ():
            slot = _int(item.get("slot"))
            race = _int(item.get("race"))
            if slot is None or race is None:
                continue
            if self.hero_skill_of(race) == hero:
                out.append(slot)
        return out

    def hero_guard_plans(self, plan, limit):
        """把英雄技授予者从「高危前排」换到安全的非核心格位。

        2026-12-03（B-4-2）：`307616 碧穹王誓` 这类「大回合内累计受伤后给全阵 [伤害提升·60%]」
        的光环，授予者活得越久收益越大；而旧 `position_swap` 只按「守阵威胁代价」排序，
        没有「保护光环」这个目标。这里只看**前排（slot // 3 == 0）**的授予者。
        """
        if limit <= 0:
            return []
        grantors = [slot for slot in self.hero_grantor_slots(plan) if slot // 3 == 0]
        if not grantors:
            return []
        core = set(self.core_slots(plan))
        slots = main_slots(plan)
        # 备选落点：后排（slot//3 >= 1）、非核心、已被主精灵占用（换位即可）
        safe = [slot for slot in slots
                if slot // 3 >= 1 and slot not in core and slot not in grantors]
        if not safe:
            return []
        proposals = []
        for grantor in grantors:
            depth_front = self.enemy.get("depth_front") or {}
            row = row_of(grantor)
            threat = float(depth_front.get(row, depth_front.get(str(row), 0)) or 0)
            for target in safe:
                moved = self.move_unit(plan, grantor, target)
                if moved is None:
                    continue
                proposals.append(((-threat, grantor, target), moved,
                                  "英雄技授予者 %d→%d 号格（移出首列，保护光环）"
                                  % (grantor + 1, target + 1)))
        proposals.sort(key=lambda item: item[0])
        return [(item[1], item[2]) for item in proposals[:limit]]

    def priority_cores(self):
        """高价值核心的**有序候选**（fast 档 `counter_sub` 定向替换的优先名单）。

        R2-REC-2 第二路径：判据与候选生成的 `recommend_candidates.high_value_cores` 同源
        （同一组常量 `META_CORE_TIER` / `META_CORE_MIN_COUNT` / `META_CORE_MIN_RATE`，
        同一个 `unit_profile` 阶位口径）：我方拥有 + 阶位 >= META_CORE_TIER + 守阵库高频出场。
        区别只是候选生成按「整池有没有」判，这里按「**这一套**精英阵有没有」判——所以同一批
        核心可以按精英逐套补进去（已带的精英自动跳过）。

        排序：守阵出场次数降序 → 战力降序 → 本体升序（确定性）。结果缓存一次（与精英无关）。
        """
        if self._priority_cores_cache is not None:
            return list(self._priority_cores_cache)
        total = int(self.frequency_total or 0)
        min_count = int(cand_mod.META_CORE_MIN_COUNT)
        min_rate = float(cand_mod.META_CORE_MIN_RATE)
        items = []
        for key, count in (self.frequency or {}).items():
            base = _int(key)
            if base is None or base not in (self.by_base or {}):
                continue
            if base in self.banned_species:
                continue
            count = int(count or 0)
            if count < min_count and (not total or float(count) / total < min_rate):
                continue
            profile = cand_mod.unit_profile(self.src, base)
            if int(profile.get("tier") or 0) < int(cand_mod.META_CORE_TIER):
                continue
            items.append((count, self.power_of(base), base, profile.get("name") or str(base)))
        items.sort(key=lambda item: (-item[0], -item[1], item[2]))
        self._priority_cores_cache = [(item[2], item[3], item[0]) for item in items]
        return list(self._priority_cores_cache)

    def counter_sub_plans(self, plan, limit):
        """按对策优先级轮转生成替换方案（保留核心骨架，只动灵活位）。

        R2-REC-2（2026-12-05）：fast 档先拿最多 `CORE_SUB_QUOTA` 个配额做**定向核心替换**
        （把高频高价值的核心本体换进精英阵），剩余配额再走原来的标签轮转；standard/deep
        完全不进这条快捷路径（配额本来就够，行为与旧口径逐位一致）。
        """
        if limit <= 0:
            return []
        core = self.core_slots(plan)
        mains = list(plan.get("mains") or ())
        flexible = [item["slot"] for item in mains if item["slot"] not in core]
        if not flexible:
            return []
        used = set(self.base_of(item["race"]) for item in start_units(plan))
        flexible.sort(key=lambda slot: (self.power_of(main_race_of(plan, slot) or 0), slot))
        proposals = []
        core_quota = min(int(limit), CORE_SUB_QUOTA) if self.preset_name() == "fast" else 0
        for base, name, count in self.priority_cores():
            if core_quota <= 0:
                break
            if base in used or base in self.banned_species:
                continue
            for slot in flexible:
                old = main_race_of(plan, slot)
                if old is None or self.base_of(old) == base:
                    continue
                moved, _old = self.replace_unit(plan, slot, base)
                note = "%d 号格 %s→%s（守阵高频核心 %d 次）" % (slot + 1, self.name_of(old),
                                                                 name, count)
                proposals.append(("core_sub", moved, note))
                used.add(base)
                core_quota -= 1
                break
        remaining = int(limit) - len(proposals)
        if remaining <= 0:
            return [(item[1], item[2]) for item in proposals[:limit]]
        per_tag = max(1, int(math.ceil(float(remaining) / max(1, len(self.counter_priorities)))))
        for tag in self.counter_priorities:
            picked = 0
            for unit in self.pool["units"].get(tag) or ():
                if picked >= per_tag or len(proposals) >= limit * 3:
                    break
                base = unit["race"]
                if base in used or base in self.banned_species:
                    continue
                for slot in flexible:
                    if picked >= per_tag:
                        break
                    old = main_race_of(plan, slot)
                    if old is None or self.base_of(old) == base:
                        continue
                    moved, _old = self.replace_unit(plan, slot, base)
                    note = "%d 号格 %s→%s（%s）" % (slot + 1, self.name_of(old),
                                                   self.name_of(base),
                                                   COUNTER_TAG_NAMES.get(tag, tag))
                    proposals.append((tag, moved, note))
                    picked += 1
                    break
        return [(item[1], item[2]) for item in proposals[:limit]]

    # ---- 算子 3：技能与属性切换 ----------------------------------------
    def _element_target_slots(self, plan):
        """元素技/赋能技可以指向的合法目标格：被占用的格子，且不是幻元技施放者格。"""
        self_casters = set(_int(item.get("slot")) for item in plan.get("transforms") or ()
                           if self.is_self_element(item.get("skill_id")))
        return sorted(slot for slot in occupied_slots(plan) if slot not in self_casters)

    def _team_element_skills(self, plan):
        """队内可用的元素技/赋能技技能号（持有者必须是本方上阵单位，与校验同口径）。"""
        out = []
        dictionary = self.src.get("dictionary") or {}
        for unit in start_units(plan):
            if unit["kind"] not in ("main", "契约", "召唤"):
                continue
            record = dictionary.get(str(unit["race"])) or {}
            skill_id = _int(record.get("transformSkillNo"))
            if not skill_id or skill_id in out:
                continue
            item = transform_skill(self.src, skill_id)
            if item is None or item.get("type") not in (0, 1):
                continue
            out.append(skill_id)
        return out

    def _attribute_order(self, attributes):
        """幻元技属性下标的优先顺序：先按「对守阵属性更占优」排，再按下标升序。

        Phase 2（C1）：复合属性（如 `"10023,23"`）先拆首成分再查克制表——旧口径直接拿整串查
        `restraint.coeffs`，查不到就静默按 1.0（无克制）估算，等于把复合属性当普通属性。
        与 engine-opt 的 P0-1 同源：只在**查表键**上拆段，属性本身原样保留。
        """
        coeffs = ((self.src.get("restraint") or {}).get("coeffs") or {})
        elements = [element_key(item) for item in (self.enemy.get("elements") or {})]
        elements = [item for item in elements if item]
        scores = {}
        for index, attribute in enumerate(attributes or ()):
            key = element_key(attribute)
            attack = defense = 0.0
            for element in elements:
                attack += float(((coeffs.get(key) or {}).get(element)) or 1.0)
                defense += float(((coeffs.get(element) or {}).get(key)) or 1.0)
            scores[index] = round(attack - defense, 6)
        return sorted(range(len(attributes or ())),
                      key=lambda index: (-scores.get(index, 0.0), index))

    def skill_switch_plans(self, plan, limit):
        """英雄技 / 通灵技 / 元素技目标格 / 幻元技属性下标 / 队内其他元素技（轮转凑满 limit）。"""
        if limit <= 0:
            return []
        kinds = [self._hero_variants(plan), self._psychic_variants(plan),
                 self._element_target_variants(plan), self._self_element_variants(plan),
                 self._element_skill_variants(plan)]
        picked = []
        index = 0
        while len(picked) < limit and any(index < len(kind) for kind in kinds):
            for kind in kinds:
                if index < len(kind) and len(picked) < limit:
                    picked.append(kind[index])
            index += 1
        return picked

    def _hero_variants(self, plan):
        banned = set(self.bans.banned_heroes)
        granted = cand_mod._granted_for(self.src, plan.get("mains") or (),
                                        plan.get("links") or ())
        out = []
        for skill in sorted(granted or ()):
            if skill in banned:
                continue
            if skill == _int(plan.get("hero")):
                continue
            moved = copy.deepcopy(plan)
            moved["hero"] = skill
            out.append((moved, "英雄技→%s" % skill))
        return out

    def _psychic_variants(self, plan):
        out = []
        for skill in self.team_psychics(plan):
            if skill == _int(plan.get("psychic")):
                continue
            moved = copy.deepcopy(plan)
            moved["psychic"] = skill
            out.append((moved, "通灵技→%s" % skill))
        return out

    def _element_target_variants(self, plan):
        out = []
        targets = self._element_target_slots(plan)
        for index, item in enumerate(plan.get("transforms") or ()):
            if self.is_self_element(item.get("skill_id")):
                continue
            current = _int(item.get("slot"))
            for slot in targets:
                if slot == current:
                    continue
                moved = copy.deepcopy(plan)
                moved["transforms"][index]["slot"] = slot
                out.append((moved, "元素技 %s 目标→%d 号格" % (item.get("skill_id"), slot + 1)))
        return out

    def _self_element_variants(self, plan):
        out = []
        for index, item in enumerate(plan.get("transforms") or ()):
            skill_id = _int(item.get("skill_id"))
            if not self.is_self_element(skill_id):
                continue
            item_skill = transform_skill(self.src, skill_id)
            attributes = list((item_skill or {}).get("attributes") or ())
            for position in self._attribute_order(attributes):
                if position == _int(item.get("index")):
                    continue
                moved = copy.deepcopy(plan)
                moved["transforms"][index]["index"] = position
                out.append((moved, "幻元技 %s 属性→%s（下标 %d）"
                            % (skill_id, attributes[position], position)))
        return out

    def _element_skill_variants(self, plan):
        """把当前元素技/赋能技换成队内另一只元素师/赋能师的技能（目标格沿用第一个合法格）。"""
        out = []
        current = set(_int(item.get("skill_id")) for item in plan.get("transforms") or ()
                      if not self.is_self_element(item.get("skill_id")))
        targets = self._element_target_slots(plan)
        if not targets:
            return out
        target = targets[0]
        for skill in self._team_element_skills(plan):
            if skill in current:
                continue
            moved = copy.deepcopy(plan)
            moved["transforms"] = [item for item in moved.get("transforms") or ()
                                   if self.is_self_element(item.get("skill_id"))]
            moved["transforms"].append({"skill_id": skill, "slot": target})
            out.append((moved, "元素技→%s" % skill))
        return out

    # ---- 算子 4：精英交叉 ----------------------------------------------
    def crossover_plans(self, base_plan, other_plan, limit):
        """父代 A（base_plan）× 父代 B（other_plan）→ 三种融合方案。"""
        if limit <= 0:
            return []
        out = []
        for factory, note in ((self._arrangement_crossover, "A 本体 × B 排布"),
                              (self._skill_crossover, "A 骨架 × B 技能"),
                              (self._flexible_crossover, "A 骨架 × B 灵活位")):
            moved = factory(base_plan, other_plan)
            if moved is not None:
                out.append((moved, note))
        return out[:limit]

    def _arrangement_crossover(self, base_plan, other_plan):
        """同一批本体重新排布：按 B 的格位摆放 A 的单位（B 没有的按 A 顺序填剩余空格）。"""
        base_by_slot = dict((int(item["slot"]), int(item["race"]))
                            for item in base_plan.get("mains") or ())
        if len(base_by_slot) < 2:
            return None
        other_slot_of = dict((self.base_of(item["race"]), int(item["slot"]))
                             for item in other_plan.get("mains") or ())
        free = set(range(SLOT_COUNT))
        assigned, used = {}, set()
        for slot in sorted(base_by_slot):
            target = other_slot_of.get(self.base_of(base_by_slot[slot]))
            if target is not None and target not in used:
                assigned[slot] = target
                used.add(target)
                free.discard(target)
        for slot in sorted(base_by_slot):
            if slot in assigned:
                continue
            if not free:
                return None
            target = min(free)
            assigned[slot] = target
            used.add(target)
            free.discard(target)
        if all(assigned[slot] == slot for slot in base_by_slot):
            return None                        # 与父代 A 排布完全相同：没有交叉意义
        moved = copy.deepcopy(base_plan)
        moved["mains"] = sorted([{"slot": assigned[slot], "race": base_by_slot[slot]}
                                 for slot in base_by_slot], key=lambda item: item["slot"])
        main_cells = set(assigned.values())
        links = []
        for item in base_plan.get("links") or ():
            owner_slot = int(item["owner_slot"])
            if owner_slot not in base_by_slot:
                continue
            kind = item.get("kind") or "契约"
            child_slot = assigned[owner_slot] if kind == "神使" else int(item["slot"])
            if kind != "神使" and child_slot in main_cells:
                continue                       # 关联格被主精灵占了：这一条去掉
            links.append({"kind": kind, "owner_slot": assigned[owner_slot],
                          "slot": child_slot, "race": item["race"]})
        moved["links"] = links
        transforms = []
        for item in base_plan.get("transforms") or ():
            item = dict(item)
            slot = _int(item.get("slot"))
            if slot in assigned:
                item["slot"] = assigned[slot]
            transforms.append(item)
        moved["transforms"] = transforms
        self.refresh_grants(moved)
        return moved

    def _skill_crossover(self, base_plan, other_plan):
        """A 的站位/本体 + B 的英雄技/通灵技/转换技（合法性由预筛兜底）。"""
        if not other_plan.get("hero") and not other_plan.get("psychic") \
                and not other_plan.get("transforms"):
            return None
        moved = copy.deepcopy(base_plan)
        moved["hero"] = _int(other_plan.get("hero")) or moved.get("hero")
        moved["psychic"] = _int(other_plan.get("psychic")) or moved.get("psychic")
        moved["transforms"] = copy.deepcopy(other_plan.get("transforms") or [])
        self.refresh_grants(moved)
        return moved

    def _flexible_crossover(self, base_plan, other_plan):
        """A 的站位骨架 + B 的同格位本体（只换 A 的灵活位，本体不重复）。"""
        core = self.core_slots(base_plan)
        other_by_slot = dict((int(item["slot"]), int(item["race"]))
                             for item in other_plan.get("mains") or ())
        used = set(self.base_of(item["race"]) for item in base_plan.get("mains") or ())
        replaced, mains = set(), []
        for item in base_plan.get("mains") or ():
            slot = int(item["slot"])
            race = int(item["race"])
            candidate = other_by_slot.get(slot)
            if slot not in core and candidate is not None:
                base = self.base_of(candidate)
                if base not in used and base != self.base_of(race):
                    used.add(base)
                    replaced.add(slot)
                    race = base
            mains.append({"slot": slot, "race": race})
        if not replaced:
            return None
        moved = copy.deepcopy(base_plan)
        moved["mains"] = mains
        main_bases = set(self.base_of(item["race"]) for item in mains)
        links = []
        for item in base_plan.get("links") or ():
            if int(item["owner_slot"]) in replaced:
                continue                       # 新精灵不一定能带原关联，由预筛兜底
            if self.base_of(item["race"]) in main_bases:
                continue                       # 与主精灵本体重复
            links.append(dict(item))
        moved["links"] = links
        self.refresh_grants(moved)
        return moved

    # ---- 算子 5：阵型加成（affix）切换 ---------------------------------
    def affix_switch_plans(self, plan, limit, current=None, lock=None, order=None):
        """同一套阵容只换阵型加成 → 若干 (plan, note, affix) 方案（保留站位/关联/技能一字不动）。

        - **显式锁定尊重**：`lock` 不为 None（用户 --affix K / 调用方写死档位）时一律返回 []，
          绝不擅自改用户指定的档位；
        - `current` 是父候选当前的档位（缺省按 0）；
        - `order` 是候选档位顺序（缺省 AFFIX_RANGE 去掉当前档），已按「对守阵属性的克制收益」排好序，
          由调用方（propose）从 SearchContext 的守阵特征算出来，保证确定性；
        - 只产出**合法档位**（0–9，官方 FormationAffixAttributeConfig 口径），绝不编造编号。
        """
        if limit <= 0 or lock is not None:
            return []
        current = 0 if current is None else int(current)
        candidates = [int(value) for value in (order if order is not None else AFFIX_RANGE)
                      if int(value) in AFFIX_RANGE and int(value) != current]
        out = []
        for affix in candidates[:max(0, int(limit))]:
            out.append((copy.deepcopy(plan), "阵型加成 %d→%d" % (current, affix), affix))
        return out

    def affix_order(self, plan=None):
        """候选档位的**确定性优先顺序**：先按「对守阵属性更占优」，再按官方档位升序。

        口径与 `_attribute_order` 同源（读 `restraint.coeffs` 的属性克制系数 × 官方
        `formation_affixes` 的加成描述）：攻击向档位（超物攻/超魔攻/暴击/破击）在己方属性
        克制守阵属性时优先，防御向档位（超防/防暴/格挡/闪避/命中/抵抗）在守阵属性克制己方时优先；
        没有任何克制信息时退化成纯档位升序（`AFFIX_RANGE`），不引入随机性。
        """
        coeffs = ((self.src.get("restraint") or {}).get("coeffs") or {})
        enemy_elements = [element_key(item) for item in (self.enemy.get("elements") or {})]
        enemy_elements = [item for item in enemy_elements if item]
        own_elements = self._own_elements(plan)
        attack = defense = 0.0
        for mine in own_elements:
            for theirs in enemy_elements:
                attack += float(((coeffs.get(mine) or {}).get(theirs)) or 1.0)
                defense += float(((coeffs.get(theirs) or {}).get(mine)) or 1.0)
        tags = self.enemy.get("tags") or {}
        # 官方档位语义（FormationAffixAttributeConfig.desc）：1 超物攻 / 2 超魔攻 / 4 暴击 / 8 破击 偏攻，
        # 3 双防 / 5 防暴 / 9 格挡 / 7 闪避 偏守，6 命中+抵抗 视守方是否有闪避/护盾，0 无加成排最后。
        score = {}
        aggro = attack >= defense
        for affix in AFFIX_RANGE:
            value = 0.0
            if affix in (1, 2, 4, 8):
                value += 2.0 if aggro else 0.5
            elif affix in (3, 5, 7, 9):
                value += 2.0 if not aggro else 0.5
            elif affix == 6:
                value += 1.5 if tags.get("stealth") else 0.5
            else:
                value += 0.0
            score[affix] = round(value, 6)
        # 当前生效档位本身没有意义（要探索的是「别的档」）：调用方会把它从顺序里剔掉
        return sorted(AFFIX_RANGE, key=lambda affix: (-score.get(affix, 0.0), affix))

    def _own_elements(self, plan):
        """我方阵容的属性集合（按图鉴 attributes 首成分，缺省为空）——只用于 affix 顺序估算。"""
        dictionary = self.src.get("dictionary") or {}
        out = []
        for unit in start_units(plan):
            record = dictionary.get(str(unit["race"])) or {}
            key = element_key(record.get("attributes"))
            if key and key not in out:
                out.append(key)
        if not out:
            out = [element_key(item) for item in (self.enemy.get("elements") or {})][:1]
        return [item for item in out if item]

    # ---- 一轮提案 ------------------------------------------------------
    def _affix_switch_round(self, plans, quota, sink):
        """affix_switch 的每轮执行：只给排序最靠前的少数精英派生档位变体（防挤爆粗筛）。

        返回 (produced, parents)；`self.affix_variants` 记下每一条「1→2 档」变体，
        供报告统计「最终推荐里出现了几条由 affix 搜索产出的变体」。
        """
        if quota <= 0 or not plans:
            return 0, 0
        limit = int(AFFIX_ELITES.get(self.preset_name(), AFFIX_ELITES["standard"]))
        produced = 0
        parents = 0
        for candidate, plan in plans[:max(1, limit)]:
            if produced >= quota:
                break
            current = candidate.get("affix")
            current = 0 if current is None else int(current)
            order = [value for value in self.affix_order(plan) if value != current]
            moves = self.affix_switch_plans(plan, quota - produced, current=current,
                                            lock=self.affix_lock, order=order)
            got = 0
            for moved, note, affix in moves:
                built = self.candidate_of(moved, "affix_switch", candidate, note, affix=affix)
                if built is None:
                    continue
                sink.append(built)
                self.affix_variants.append({"code": built["code"], "affix": affix,
                                            "from": current, "parent_code": candidate.get("code"),
                                            "label": built.get("label")})
                got += 1
                produced += 1
                if produced >= quota:
                    break
            if got:
                parents += 1
        return produced, parents

    def preset_name(self):
        """当前搜索档位名（预算里的 `preset`；缺省按 standard 口径）。"""
        return str(getattr(self, "search_preset_name", None) or "standard")

    def _round_robin(self, streams, quota, operator, sink=None):
        """轮转消费多个精英的方案流：每个精英轮流出 1 套，直到配额用满或全部流枯竭。

        Phase 2 复审修复点：旧实现把整份剩余配额一次塞给第一套精英，search_elites>1 时
        多精英池会退化成「只变异 Elite #1」（独立探针实测 8 套变异 100% 同一父代）。
        现在先给每个精英各生成一份候选池，再按精英顺序轮流取，保证只要某个精英还能产出，
        就不会被别的精英挤掉配额。
        """
        produced = 0
        parents = set()
        streams = [(candidate, list(plans)) for candidate, plans in streams]
        while produced < quota and any(plans for _candidate, plans in streams):
            progressed = False
            for candidate, plans in streams:
                if not plans:
                    continue
                if produced >= quota:
                    break
                moved, note = plans.pop(0)
                progressed = True
                built = self.candidate_of(moved, operator, candidate, note)
                if built is not None:
                    if sink is not None:
                        sink.append(built)
                    parents.add(str(candidate.get("code") or candidate.get("label")))
                    produced += 1
            if not progressed:
                break
        return produced, len(parents)

    def propose(self, elites, round_index=0, budget=None):
        """对精英集合做一轮变异，返回合法去重后的新候选（按算子配额，多精英轮转）。

    R3-2：`speed_boost_only_borderline=True`（saturated 模式）时只对临界先手的精英出抢先手
    变体；R3-3：父代命中「同守阵实战败阵」时记进 `real_guided_parents`（可审计）。
        """
        budget = dict(budget or {})
        candidates = []
        plans = []
        # 精英行上的 speed_risk 与真实战报标记（candidate 本身不带 stats，所以先按 code 建表）
        speed_risks = {}
        for row in elites or ():
            candidate = row.get("candidate") or row
            plan = plan_of(candidate.get("lineup"))
            code = candidate.get("code")
            if code:
                speed_risks[code] = (_candidate_speed_risk(row)
                                     or _candidate_speed_risk(candidate))
                guidance = self.real_guidance.get(code) or {}
                if guidance.get("guided") and code not in self.real_guided_parents:
                    self.real_guided_parents.append(code)
            if plan.get("mains"):
                plans.append((candidate, plan))
        for operator in OPERATORS:
            quota = int(budget.get(operator) or 0)
            if quota <= 0 or not plans:
                continue
            produced = 0
            parents = 0
            if operator == "position_swap":
                streams = [(candidate, self.position_swap_plans(plan, quota))
                           for candidate, plan in plans]
                produced, parents = self._round_robin(streams, quota, operator, candidates)
            elif operator == "counter_sub":
                streams = [(candidate, self.counter_sub_plans(plan, quota))
                           for candidate, plan in plans]
                produced, parents = self._round_robin(streams, quota, operator, candidates)
            elif operator == "skill_switch":
                streams = [(candidate, self.skill_switch_plans(plan, quota))
                           for candidate, plan in plans]
                produced, parents = self._round_robin(streams, quota, operator, candidates)
            elif operator == "crossover":
                streams = []
                for index, (first_candidate, first_plan) in enumerate(plans):
                    moves = []
                    for second_candidate, second_plan in plans[index + 1:]:
                        for moved, note in self.crossover_plans(first_plan, second_plan,
                                                                quota):
                            moves.append((moved, "%s×%s %s"
                                          % (first_candidate.get("label") or "A",
                                             second_candidate.get("label") or "B", note)))
                    if moves:
                        streams.append((first_candidate, moves))
                produced, parents = self._round_robin(streams, quota, operator, candidates)
            elif operator == "speed_boost":
                eligible = plans
                if self.speed_boost_only_borderline:
                    eligible = [(candidate, plan) for candidate, plan in plans
                                if speed_risks.get(candidate.get("code")) == "borderline"]
                    self.notes.append("抢先手换人：saturated 模式只对 borderline 精英触发"
                                      "（候选 %d / 合格 %d）" % (len(plans), len(eligible)))
                streams = [(candidate, self.speed_boost_plans(plan, quota))
                           for candidate, plan in eligible]
                produced, parents = self._round_robin(streams, quota, operator, candidates)
            elif operator == "hero_guard":
                streams = [(candidate, self.hero_guard_plans(plan, quota))
                           for candidate, plan in plans]
                produced, parents = self._round_robin(streams, quota, operator, candidates)
            elif operator == "affix_switch":
                produced, parents = self._affix_switch_round(plans, quota, candidates)
            # 遥测里记下「本轮该算子实际由几个不同精英产出过候选」
            self.per_round.append({"round": round_index, "operator": operator,
                                   "produced": produced, "parents": parents})
            if operator == "affix_switch" and produced:
                self.notes.append("阵型加成切换产出 %d 套（精英 %d）" % (produced, parents))
            elif operator == "speed_boost" and produced:
                self.notes.append("抢先手换人产出 %d 套（精英 %d）" % (produced, parents))
            elif operator == "hero_guard" and produced:
                self.notes.append("英雄技授予者护位产出 %d 套（精英 %d）" % (produced, parents))
        self.rounds = max(self.rounds, round_index + 1)
        return candidates

    # ---- 遥测 ----------------------------------------------------------
    def summary(self, seconds=None):
        """报告用摘要：每算子 generated/valid/deduped/rejected + 总计 + 对策池/守阵特征。"""
        if seconds is not None:
            self.seconds = float(seconds)
        operators = {}
        for operator in OPERATORS:
            stats = dict(self.stats.get(operator) or {})
            for key in ("generated", "valid", "deduped", "rejected"):
                stats.setdefault(key, 0)
            stats["label"] = OPERATOR_LABELS.get(operator, operator)
            operators[operator] = stats
        return {"enabled": True, "rounds": self.rounds, "operators": operators,
                "total_generated": self.generated, "total_valid": self.valid,
                "total_deduped": self.deduped, "total_rejected": self.rejected,
                "search_seconds": round(self.seconds, 3),
                "counter_pool_summary": dict(self.pool.get("summary") or {}),
                "counter_priorities": list(self.counter_priorities),
                "enemy_features": dict((key, self.enemy.get(key)) for key in
                                       ("defense_buff", "unit_count", "row_threat",
                                        "depth_front", "rows", "elements", "tags",
                                        "strongest_row")),
                "mode": self.mode, "bans": self.bans.to_dict(),
                "main_limit": self.main_limit, "link_limit": self.link_limit,
                "per_round": list(self.per_round),
                # R2-B3：affix 搜索遥测（只加不减；默认关闭时计数恒 0）
                "affix_search": {"enabled": self.affix_lock is None,
                                 "locked_affix": self.affix_lock,
                                 "variants": len(self.affix_variants)},
                "affix_variants": [dict(item) for item in self.affix_variants],
                # R2-REC-2：fast 档定向核心替换的优先名单（守阵高频 + 高阶 + 我方拥有），
                # 与 `core_sub` 的实际产出一起构成「新核心进没进搜索」的可审计证据
                "priority_cores": [{"race": race, "name": name, "count": count}
                                   for race, name, count in self.priority_cores()],
                "core_sub_quota": CORE_SUB_QUOTA if self.preset_name() == "fast" else 0,
                # R3-2：难度自适应模式的判定证据（None = 未启用 adaptive_search）
                "adaptive_mode": self.adaptive_mode,
                "adaptive_evidence": dict(self.adaptive_evidence),
                "speed_boost_only_borderline": bool(self.speed_boost_only_borderline),
                # R3-3：真实战报引导——父代命中「同守阵实战败阵」的 code 列表
                "real_guided_parents": list(self.real_guided_parents),
                "real_guidance": dict((code, dict(item)) for code, item in
                                      (self.real_guidance or {}).items())}


def affix_sensitivity(rows, variants=None, min_levels=2):
    """同阵容不同阵型加成的**胜率极差**（REC-3-4，报告用；只读已评估结果）。

    `rows` 是评估后的行（含 `stats.win_rate` 与 `candidate.affix`）；`variants` 是
    `SearchContext.affix_variants`（每条带 `parent_code`/`affix`）。按**父代代码**分组：
    同一父代下至少有 `min_levels` 个不同档位被评估过时，极差 = max(win_rate) − min(win_rate)。

    返回 `{"levels": 组数, "max_gap": 极差, "groups": [...], "note": 中文说明}`；
    没有足够样本时 `max_gap` 为 None（报告如实写「未测出」）。
    """
    by_parent = {}
    meta = {}
    for item in variants or ():
        code = item.get("code")
        if code:
            meta[code] = (item.get("parent_code"), item.get("affix"))
    for row in rows or ():
        stats = row.get("stats") or {}
        if not stats.get("valid"):
            continue
        code = row.get("code")
        affix = row.get("affix")
        parent = (row.get("parent_code") or (meta.get(code) or (None, None))[0]
                  or row.get("signature") or code)
        if affix is None:
            continue
        bucket = by_parent.setdefault(str(parent), {})
        bucket[int(affix)] = float(stats.get("win_rate") or 0.0)
    groups = []
    for parent in sorted(by_parent):
        levels = by_parent[parent]
        if len(levels) < int(min_levels or 2):
            continue
        rates = sorted(levels.values())
        groups.append({"parent": parent, "levels": sorted(levels),
                       "rates": [levels[key] for key in sorted(levels)],
                       "gap": rates[-1] - rates[0]})
    gaps = [item["gap"] for item in groups]
    out = {"levels": len(groups), "max_gap": (max(gaps) if gaps else None),
           "groups": groups}
    if gaps:
        out["note"] = ("同一阵容换阵型加成后胜率极差 %.1f%%（%d 组样本）"
                       % (100.0 * max(gaps), len(gaps)))
    else:
        out["note"] = "本次没有评到「同一阵容 ≥%d 个不同档位」，档位敏感度未测出" \
                       % int(min_levels or 2)
    return out

def set_search_preset(context, preset):
    """把预算档位名记到搜索上下文（affix_switch 的精英上限按档位取）。"""
    if context is not None:
        context.search_preset_name = str(preset or "standard")
    return context


def propose_round(context, elites, round_index=0, budget=None):
    """便捷入口：一轮提案（recommend 与单测共用同一条代码路径）。"""
    return context.propose(elites, round_index=round_index, budget=budget)
