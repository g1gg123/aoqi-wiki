"""抵抗之力阈值表（11 档，二元族 / 降级族分列）与降级族（fallback）词汇表 —— 纯数据。

依据：`docs/research/2026-11-12-抵抗之力降级族-fallback契约.md` §3.1（A 级：官方技能表
`SkillConfigSimple9999.as` 逐子句自计，合计 193 处 = 二元族 172 + 降级族 21）。

口径要点（契约 §3.1 / §3.2）：
- 阈值是**查表常数**，由**发放该效果的那条技能原文**决定，不是全局常数；
- 二元族（「目标可消耗 N 点[抵抗之力]令该效果无效」）只在 33/66/88/165/176/264 六档出现；
- 降级族（「消耗 N 点，效果降低时变为 X / 否则效果数值变为 Y / 效果降低时失效」）只在
  12/44/88/100/132/176/200 七档出现（88 与 176 两档两族共用）；
- **本模块不写任何技能号**：档位是数据，不是特判（契约 §7 硬要求）。
"""
from collections import OrderedDict

# 11 档阈值（二元族 ∪ 降级族），升序
RESIST_POWER_TIERS = (12, 33, 44, 66, 88, 100, 132, 165, 176, 200, 264)

FAMILY_BINARY = "binary"        # 二元族：付得起 ⇒ 令该效果无效
FAMILY_DEGRADE = "degrade"      # 降级族：付不起 ⇒ 换效果 / 换数值 / 失效
FAMILIES = (FAMILY_BINARY, FAMILY_DEGRADE)

# 每档的处数（按「子句内的措辞」计，同一技能多处提及各计一次）
TIER_COUNTS = OrderedDict([
    (FAMILY_BINARY, {33: 6, 66: 12, 88: 19, 165: 65, 176: 10, 264: 60}),      # 合计 172
    (FAMILY_DEGRADE, {12: 1, 44: 2, 88: 4, 100: 2, 132: 3, 176: 2, 200: 7}),   # 合计 21
])

# 降级族三形态（cost.fallback.type）：换效果 / 换数值 / 失效（契约 §4.2）
FALLBACK_REPLACE = "replace"    # 换成另一条效果积木（可以是状态，也可以不是，如「降低气势100点」）
FALLBACK_PARAMS = "params"      # 同一个状态、参数变小（duration/permanent/charges 一律继承满效果）
FALLBACK_NONE = "none"          # 失效：什么都不落
FALLBACK_TYPES = (FALLBACK_REPLACE, FALLBACK_PARAMS, FALLBACK_NONE)

# 只有抵抗之力有降级族原文（21 处全部是抵抗之力）；强化之力的「付不起 ⇒ 失效」是另一族语义
# （契约 §3.3：强化之力失效族 33 处、升级族 10 处），方向相反，**不许**挂 fallback。
FALLBACK_KINDS = ("抵抗之力",)

# 降级族的方向：付不起（抵抗之力 < 阈值）⇒ 降级；付得起 ⇒ 满效果照常落下（契约 §2.1 表头
# 「满效果（付得起）」与 §5.2 的 N1）。方向只写在 effects._power_cost_branch 里，
# 本模块不留开关常量（审查 R5：未接线的常量比没有更糟）。
# 真机若证明方向相反（付得起 ⇒ 降级），改 aoqi_sim/effects.py 的 _power_cost_branch 两行 + 测试。


def tier_counts(family):
    """某一族的分档处数（dict：阈值 → 处数）。"""
    try:
        return dict(TIER_COUNTS[family])
    except KeyError:
        raise ValueError("未知族 %r，应为 %s 之一" % (family, "/".join(FAMILIES))) from None


def family_total(family):
    """某一族的总处数（二元族 172 / 降级族 21）。"""
    return sum(tier_counts(family).values())


def families_of(tier):
    """某档出现在哪些族（88 / 176 两族共用，其余各属一族）。"""
    return tuple(family for family in FAMILIES if tier in TIER_COUNTS[family])


def is_resist_tier(value):
    """是否为 11 档之一（用于校验写进 cost 的阈值，不做技能号特判）。"""
    return isinstance(value, int) and not isinstance(value, bool) and value in RESIST_POWER_TIERS


def tier_table():
    """11 档 × 两族的对照表：[(阈值, 二元族处数, 降级族处数)]，按阈值升序。"""
    return [(tier, TIER_COUNTS[FAMILY_BINARY].get(tier, 0), TIER_COUNTS[FAMILY_DEGRADE].get(tier, 0))
            for tier in RESIST_POWER_TIERS]
