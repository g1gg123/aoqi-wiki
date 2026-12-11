"""插件：一组触发器 + 元数据。一个关卡、一套 PVP 加成、一个技能、一颗星神、一个词条各是一个插件文件。

触发器：{"when": 时机, "if": {条件}, "target": 选择器, "filter": {筛选}, "do": [积木], "limit": 次数限制}
条件与选择器中的「己阵/敌阵」相对于插件绑定的阵营：单位插件绑定到该单位所在阵营，场景插件由
scene.plugins 指定阵营。
"""
import copy
import json
import os
import re

from .effects import NEEDS_TARGET, PluginError, validate_effect
from .jobs import BASE_JOBS, base_job, has_job_code, job_codes
from .miracle import MIRACLE_NAMES
from .model import CONTRACT_KINDS, COUNTED_CONTRACT_KINDS, RELATIONS, counted_relation
from .query import query_units, validate_query
from .rules.target import POWER_MAX_FALLBACK_HINT, POWER_MAX_WHITEBOARD_HINT, WHITEBOARD_POWER_MAX
from .status import DURATION_UNITS, PER_ACTION, REPORT_BUFF_IDS, TRANSFORMED_STATUSES, is_no_action_status

TIMINGS = ("开战", "大回合开始", "完整回合开始", "出手前", "攻击前", "受击", "受击后", "闪避后", "获得无法行动", "获得状态后",
           "击杀", "首次死亡", "出手后", "出手结算后", "完整回合结束", "完整回合结束后", "大回合结束", "通灵", "回血后",
           # 「灵盾减少」：灵盾被攻击吸收或被其他效果扣减时触发（[钥启神光]按累计减少量结算）
           "灵盾减少",
           # 「出手开始」：每次出手开始、决定段序之前（[灵初·奇迹共缔]的首次出手前，见 Engine.prepare_action）
           "出手开始",
           # 「奇迹连打结束」：一串奇迹连打（超杀拆成的多段）全部结束后，含中途死亡中止（见 Engine._execute_miracle_chain）
           "奇迹连打结束",
           # ---- 2026-11-23 · 20261120 批次（规格 §3.5，W1/W2/W3）----
           # 「己阵精灵死亡后」：任一己阵单位死亡（与「首次死亡」分开：「首次」只发一次，这条每次死亡都发）。
           # 上下文：event.side = 死亡方阵营、target = 死者（见 Engine._apply_damage）。
           "己阵精灵死亡后",
           # 「攻击后」：每**段**攻击结算之后（「攻击后若触发暴击…」「攻击后若目标生命值没有减少…」
           # 「攻击后有N%概率…」），见 Engine.strike 的两个出口。
           "攻击后",
           # 「受到毁灭伤害」：每次毁灭伤害结算之后（Engine.destroy 在 _note_destroy_points 之后、
           # _check_end 之前发）。上下文 actor/target/event_damage，另带 event_hit.multiplier =
           # 技能倍率（destroy_rate 透传；定值毁灭为 None）。这里**不发「受击后」**：既有 50 个
           # 「受击后」插件与 value_from_destroy 一律零变化（2026-12-04 H3b 闭环）。
           "受到毁灭伤害",
           # 「免疫触发后」：本次攻击被 [免疫] 吃掉之后（「每合计令N%攻击伤害触发免疫」）
           "免疫触发后")
# 神属性（神草、神水、神火、神暗、神光、神灵、神无极、神幻），与 psychic.ELEMENTS 一致；
# 神幻编号 28 与 battleconfig 的 RaceTypeConfigXML 克制表一致（2026-10-08 核实）
GOD_ELEMENTS = frozenset(("21", "22", "23", "24", "25", "26", "27", "28"))
def counted_lineup_unit(unit):
    """「己阵使用…精灵」条件的计数对象：上阵主精灵 + 独立占格的契约/召唤精灵。

    口径与英雄技开战条件同一份（`model.COUNTED_CONTRACT_KINDS`，F 系列 S1 用户回答）：
    神使（同格）、书灵（不产生战斗单位）、异灵、克隆体、天觉契约都不计入。

    2026-12-02 Wave4 修正：此前 `team.god_element*` 三个谓词写死 `relation is None`，把契约精灵
    排除在外，与英雄技条件分裂。战报铁证 bi_44723076993 / bi_44723024834（敌方阵容
    6407/6887/7120(契约)/6677/7115 = 神光 5 只）：真机 7662 第 2 次及以后的每次通灵都是
    「先扣 18 魂、同一记录再 +6 魂」，+6 只可能来自天命 [造化归一] 的「后续通灵时，获得6点通灵之魂」
    ⇒ 该天命在真机里是生效的；引擎只数到 4 只、条件失败，全队因此丢掉 [元素共鸣]（伤害提升 40%、
    受伤降低 30%）与后续每次通灵 +6 魂两重收益。
    """
    relation = unit.spec.get("relation") or {}
    return counted_relation(relation)


# 神属性名 → 图鉴属性编号（选择器「己阵随机N位<属性列表>」按名字解析时用；psychic.ELEMENTS 也已含神幻，
# 2026-11-02 t5 补齐，两处编号必须一致）
ELEMENT_CODES = {"神草": "21", "神水": "22", "神火": "23", "神暗": "24", "神光": "25",
                 "神灵": "26", "神无极": "27", "神幻": "28"}
# 用户 2026-10-07 确认：「神运或灵初终湮神」只指本体 raceId 7580，皮肤通过 base_race_id 匹配。
TERMINAL_GOD_RACES = frozenset((7580,))
# [幻奏迷心]效果 3 的伤害来源「敌阵灵初香颂」：本体 raceId 7210（皮肤按 base_race_id 归一）
_SCENT_RACES = frozenset((7210,))
ROUND_SKILL_COUNTER = "本大回合技能%d出手次数"   # 引擎每次出手按技能号累加，大回合开始清零
# 受到过一次直接攻击（含被闪避、被免疫的段）的标记：引擎在每段攻击结算前记一次（「己阵精灵受到攻击后」）
ATTACKED_COUNTER = "已受到攻击"
# 每个大回合内受到的攻击段数（含被闪避、被免疫的段），引擎在每个大回合开始时清零：
# 供「攻击目标在完整回合内受到攻击次数大于等于N次」（[生灵赐福]）判定（引擎的「完整回合」是一次单位行动，
# 按大回合清零才等价于「当前回合内受到的攻击次数」，见 Engine.begin_round，待验证）
ROUND_ATTACKED_COUNTER = "完整回合内受到攻击次数"
# 累计减少的灵盾值：由「灵盾减少」时机的词条插件累加（[钥启神光]每 300 万点结算一次）；
# 引擎只发事件，不在这里重复计数
SHIELD_LOSS_COUNTER = "累计减少灵盾值"
_LOWEST_HEALTH_SELECTOR = re.compile(r"^己阵(存活)?生命值最低([1-9])位$")
# 「令己阵同纵列精灵中生命值最低的N位恢复…」（果宝战神 7690 超杀）：同纵列（slot // 3）里生命最低的 N 位
_SAME_COLUMN_LOWEST_SELECTOR = re.compile(r"^己阵(存活)?同纵列生命值最低([1-9])位$")
_ENEMY_BLOCK_POWER_SELECTOR = re.compile(r"^敌阵格挡之力最多([1-9])位$")
# 「选择己阵拥有[格挡之力]最多且大于等于N点的M位精灵」（音织 6722 英雄技 306722）：
# 先按格挡之力点数降序（并列按格子、uid），只保留点数 ≥ 阈值者，再取前 M 位
_OWN_BLOCK_POWER_SELECTOR = re.compile(r"^己阵格挡之力最多且大于等于(\d+)点([1-9])位$")
_ROW_VIGOUR_SELECTOR = re.compile(r"^目标同横排气势最高([1-9])位$")
_ROW_DEFENSE_SELECTOR = re.compile(r"^同横排双防最大值最低其他([1-9])位$")
# 「己阵站位最后的4位神平衡精灵(不包括自身)」（阿洛伊斯 6618 天命）：纵深从大到小取 N 位，
# 职业可省（省掉时不限职业），「其他」= 原句的「(不包括自身)」
_OWN_BACK_SELECTOR = re.compile(r"^己阵站位最后([1-9])位(?:(神速|神攻|神平衡|神盾))?(其他)?精灵$")
# 「敌阵站位最后2位存活精灵」（7744 离阳龙魄）：敌方存活按格子编号从大到小取，不限主体种类
_ENEMY_BACK_SELECTOR = re.compile(r"^敌阵站位最后([1-9])位存活精灵$")
# 「己阵站位最前的2位神速精灵」（第 3 批 H6 破天道魂断归墟）：纵深 slot // 3 从大到小…
# 反过来取：纵深小者优先，同纵深取格子编号小者
_OWN_FRONT_SELECTOR = re.compile(r"^己阵站位最前([1-9])位(?:(神速|神攻|神平衡|神盾))?(其他)?精灵$")
# 「己阵气势最高且站位最后1位」（法纳斯 6890/6898 通灵：「通灵后，令己阵气势最高且站位最后的1位精灵
# 获得[连携]」）。后缀「不含自身」把本次发放的持有者（通灵师自己）排除出候选池——战报铁证见
# docs/research/2026-12-02-Wave5-PVP冲刺与额外出手深化报告.md 靶点 3：精灵试用 trial-30（2 人队）
# 里 20 条「通灵授予的[连携]」额外出手，期望的出手者 20/20 全是 0:3282（月影王 6913），引擎却 20/20
# 全归给 0:3279（法纳斯自己）；3 人队的 trial-30-fns+ng、trial-28-c/28-d、trial-31-nocontract
# 在加上这个后缀后逐条不变（0 退步）。
_HIGHEST_VIGOUR_LAST_SELECTOR = re.compile(r"^己阵气势最高且站位最后1位(不含自身)?$")
# 「己阵生命值最低2位优先神盾神平衡精灵」（第 3 批 H2 万血之冠）：先在指定职业里按当前生命升序取，
# 不足再从其余精灵里补；沿用「己阵生命值最低N位」含死亡单位的口径
_LOWEST_HEALTH_PRIORITY_SELECTOR = re.compile(
    r"^己阵生命值最低([1-9])位优先((?:神盾|神平衡|神速|神攻)+)精灵$")
# 「拥有[葬神不息]的所有精灵」（我自不动 6641 天命）：双方全部持有该状态的状态持有者
_STATUS_HOLDER_SELECTOR = re.compile(r"^拥有\[([^\]]+)\]的所有精灵$")
# 「己阵生命值上限最高1位且死亡的精灵」（以撒 7006 超杀）：只取已死亡单位
_DEAD_HIGHEST_HP_SELECTOR = re.compile(r"^己阵死亡生命值上限最高([1-9])位$")
# 「令拥有[命尽无常]的存活精灵中拥有[连携储备]较少的1位获得…」（葬神不息）
_STATUS_LEAST_SELECTOR = re.compile(
    r"^己阵拥有\[([^\]]+)\]的存活精灵中拥有\[([^\]]+)\]较少的([1-9])位$")
# 「敌阵随机6位精灵…（优先选择没有无法行动状态的精灵）」（湮灭龙息）：优先组用随机，不足再补其余
_ENEMY_RANDOM_PRIORITY_SELECTOR = re.compile(r"^敌阵随机([1-9])位优先无无法行动$")
# 「敌阵随机1位精灵」（愚者冒险、炎统之力等）：静态清单里只有「敌阵随机4位」，其余数量按这条展开
_ENEMY_RANDOM_SELECTOR = re.compile(r"^敌阵随机([1-9])位$")
# 「己阵随机2位神草神水神火神无极精灵」（灵初天鹰守域 7616 超杀）：己阵存活且属性在列表里的单位，
# 含持有者自己；属性按当前属性（元素技变色之后）。属性名按 ELEMENT_CODES 解析，认不出的属性名拒绝加载。
_OWN_RANDOM_ELEMENT_SELECTOR = re.compile(
    r"^己阵随机([1-9])位((?:%s)+)$" % "|".join(
        sorted(ELEMENT_CODES, key=len, reverse=True)))
# 「令攻击目标中站位最后的2位获得…」（圣冠之力）
_ATTACK_TARGET_BACK_SELECTOR = re.compile(r"^攻击目标中站位最后([1-9])位$")
# 「令目标所在横排随机2位存活精灵获得…」（湮灭龙怒）
_TARGET_ROW_RANDOM_SELECTOR = re.compile(r"^目标所在横排随机([1-9])位存活精灵$")
# 「同横排双防最大值最低的其他2位」（霰雪等）：与「己阵站位最后…其他精灵」同口径，但只按双防排序
_SAME_ROW_DEFENSE_SELECTOR = re.compile(r"^同横排双防最大值最低其他([1-9])位$")
# 「敌阵与自身同横排站位最前的1位/最后的1位」（梵天、香颂等天命）
_ENEMY_SAME_ROW_EDGE_SELECTOR = re.compile(r"^敌阵与自身同横排站位(最前|最后)的([1-9])位$")
# 「敌阵与自身同纵列的存活精灵」（龙尊、艾希等）：「其他」= 排除持有者自己
_ENEMY_SAME_COLUMN_SELECTOR = re.compile(r"^敌阵与自身同纵列(其他)?的?存活精灵$")
# 「己阵与自身相同神属性的1位精灵（优先选择身前精灵）」（恋人 7255 天命）
_SAME_ELEMENT_ADJACENT_SELECTOR = re.compile(r"^己阵与自身同神属性优先身前的([1-9])位$")
# 「敌阵生命值上限最高的存活精灵」
_ENEMY_HIGHEST_HP_SELECTOR = re.compile(r"^敌阵生命值上限最高的?([1-9])位存活精灵$")
# Phase 3 batch1（2026-11-27）E5：「敌阵生命值最高1位精灵」——按**当前 hp** 降序（不是生命值上限）。
# 原文见 7720 一类「令敌阵生命值最高1位精灵…」写法；并列按 (格子, uid) 升序。
_ENEMY_HIGHEST_CURRENT_HP_SELECTOR = re.compile(r"^敌阵生命值最高的?([1-9])位(?:存活)?精灵$")
# Phase 3 batch1 E6：「己阵与自身相邻的随机1位处于变身状态的存活精灵」（7712/7704 天命的[连携]对象）。
# 「相邻」= 正交四邻域（同横排左右、同纵列前后，不含对角）；「变身状态」沿用仓库既有三类口径
# （变身 / 变身契约 / 龙形态，见 psychic_runtime._is_transformed）。随机抽取走引擎确定性 RNG（_random_pick）。
_OWN_ADJACENT_TRANSFORMED_SELECTOR = re.compile(r"^己阵与自身相邻的?随机([1-9])位处于变身状态的存活精灵$")
# 「处于变身状态」的状态名统一从 aoqi_sim.status.TRANSFORMED_STATUSES 导入（见文件顶部）
# 「令自身与[爱侣]精灵获得…」（恋人 7255 超杀）：[X] 为状态名，选持有者与该状态的己方存活持有者
_SELF_AND_STATUS_HOLDERS = re.compile(r"^自身及持有\[([^\]]+)\]的存活精灵$")
# 「己阵存活带[灵初奇迹团队]生命值上限最高1位」（阿瑞斯的灵之奇迹）：先按标签筛存活单位，再取生命上限最高的 N 位
_TAG_HIGHEST_HP_SELECTOR = re.compile(r"^己阵存活带\[([^\]]+)\]生命值上限最高([1-9])位$")
# 「己阵死亡且气势满带[灵初奇迹团队]站位最前1位」（龙炎的炽煌不熄）：先按标签与死亡、气势筛，再取站位最前的 N 位
_DEAD_FULL_VIGOUR_FRONT_SELECTOR = re.compile(r"^己阵死亡且气势满带\[([^\]]+)\]站位最前([1-9])位$")
SELECTORS = ("自身", "行动者", "目标", "己阵全体", "敌阵全体", "己阵神速", "己阵神攻",
             "自身神使", "敌阵站位最前1位", "敌阵站位最前1位所在横排",
             "己阵站位最前", "己阵事件目标以外随机3位", "敌阵随机4位",
             "敌阵与目标同属性生命上限最高2位其他", "目标同阵营其他元素环链", "全场元素环链",
             "己阵神平衡", "己阵神盾", "敌阵所有精灵", "目标神攻", "目标非神攻", "攻击目标全体",
             "自身契约精灵", "自身神平衡或神盾契约精灵", "自身神速或神攻契约精灵",
             "自身及神平衡或神盾契约精灵", "自身身后存活精灵") + tuple(
                 selector % n for selector in ("己阵生命值最低%d位", "己阵存活生命值最低%d位",
                                                "敌阵生命值最低%d位", "己阵生命值上限最高%d位")
                 for n in range(1, 10)) + (
                     "己阵各横排首位", "己阵各横排末位", "敌阵同横排首位", "敌阵同横排末位",
                     "敌阵同横排全体",
                     "己阵同横排和同纵列", "己阵气势最高神攻", "己阵优先神攻极限战斗力最高1位", "自身及契约精灵",
                     "敌阵气势最高1位", "己阵神平衡或神盾通灵师", "己阵神攻或神速通灵师",
                     "己阵其他存活极限战斗力最低1位", "己阵其他存活极限战斗力最高1位",
                     "敌阵极限战斗力最高神攻或神速优先", "己阵气势最高且站位最后1位",
                     "己阵气势最高且站位最后1位不含自身",
                     "施放者", "敌阵与施放者同格", "己阵随机2位神攻", "敌阵双攻最高",
                     "目标同横排存活单位", "攻击目标所在横排存活单位",
                     "敌阵首位", "目标与身后相邻1位", "敌阵同横排站位靠前2位",
                     "目标所在横排双攻最高1位", "自身与己阵同行生命值最低其他1位",
                     "敌阵与自身同站位",
                     "攻击者同横排首位", "敌阵神通灵师", "身前相邻女性", "敌阵同横排双攻最高",
                     "目标同横排生命上限最低1位", "自身同横排生命值上限最高1位",
                     "赋能目标", "敌阵下1位出手", "己阵同神属性", "目标同纵列所有存活",
                     "敌阵存活极限战斗力最低1位",
                     "自身身后随机1位存活精灵",
                     "己阵存活终湮神", "自身横排最前神速", "己阵生命比例不高于自身随机1位其他存活精灵",
                     "目标同格子编号", "己阵存活持有者", "身前女性目标",
                     "己阵生效通灵师", "敌阵生效通灵师", "己阵已受到攻击的存活单位",
                     "自身及契约精灵生命比例较低1位",
                     "敌阵存活极限战斗力最高1位", "敌阵各横排首位",
                     "己阵下1位神火光幻存活精灵", "己阵下1位神草灵水存活精灵",
                     "己阵下1位神暗无极存活精灵", "己阵各横排首位其他存活精灵",
                     "敌阵与自身同站位否则目标",
                     # 第 2 批 C2 新增
                     "双方全体", "己阵与自身同神属性优先身前1位", "己阵下1位出手的神攻精灵",
                     "拥有者及契约精灵", "敌阵灵初香颂",
                     "己阵上1位出手的精灵", "自身同纵列其他存活", "目标同横排生命上限最高1位",
                     "自身及身前1位存活精灵", "敌阵同横排最前和最后",
                     "行动者同横排末位", "敌阵本大回合未出手1位", "自身及持有[X]的存活精灵",
                     "自身身后神攻1位", "敌阵同横排最前和最后",
                     "敌阵与自身站位相同的精灵",
                     "自身同横排使用的精灵中双防最大值最低的其他1位精灵",
                     # 第 3 批 D1 新增
                     "自身与己阵下1位相同神属性存活精灵", "自身神平衡契约精灵", "自身神攻契约精灵",
                     # 通用缺口第 3 批（H1-4）：英雄技授予者与「身前相邻1位」
                     "英雄技授予者", "自身身前相邻1位精灵")
SELECTORS = SELECTORS + tuple("目标同横排气势最高%d位" % n for n in range(1, 10)) + tuple(
    "同横排双防最大值最低其他%d位" % n for n in range(1, 10))
# 第 5 批（最后五只）新增：伴生单位（克隆体、异灵）、变身的来源与下一位站位、星冕之力的同横排格挡之力
SELECTORS = SELECTORS + ("己阵克隆体", "克隆体或自身", "克隆对象存活", "己阵气势最高1位",
                         "敌阵同横排末位神攻神速或目标", "己阵下1位存活精灵", "敌阵同横排格挡之力最多1位")
# 秩序异灵修正（2026-10-09）：持有者的伴生异灵（恒规秩序龙尊 7355；与「自身神使」一样可选中生命为 0 的异灵）
SELECTORS = SELECTORS + ("自身异灵", "自身天觉契约精灵")
# 通用缺口第 4 批（G2）：「状态给予者」= 发放当前这份状态的单位（状态.giver），已死亡时选不到人
SELECTORS = SELECTORS + ("状态给予者",)
# ---- 2026-11-23 · 20261120 批次（规格 §3.3 S1–S11 + 另需 4 个，共 15 个）----
# 全部只改名字与选取口径，不改引擎其它选择器；「横排」按既有坐标 x = slot % 3（见 rules/target.py）。
SELECTORS = SELECTORS + (
    # S1「令双方获得…」（潘多拉 7618 天命「令灵初王者阿瑞斯与自身获得[女仆助力·潘多拉]」）
    "自身与己阵灵初王者阿瑞斯",
    # S2「己阵所有神幻精灵」（正义 7684 超杀 400 格挡之力）：己阵存活、当前属性 == 28
    "己阵神幻精灵",
    # S3「自身同横排的其他1位神幻、神无极精灵（优先选择站位最前的）」（诺雅 7692 超杀）
    "自身同横排其他1位神幻或神无极",
    # S4「生命值最低的1位灵初龙脉梵天」（梵天 7686 治疗）：己阵 base_race_id == 7686 的存活单位
    "己阵生命值最低1位灵初龙脉梵天",
    # B1「令生命值最低的1位灵初王者龙恢复…」（龙尊 7666 超杀 207666）：己阵本体 7666 的存活单位，
    # 与上面的梵天同族；原文「灵初王者龙」= [灵初]至高王者·龙尊（7666），分身同 raceId，皮肤按本体归一
    "己阵生命值最低1位灵初王者龙",
    # S5「下1位存活的灵初王者龙」（龙尊 7666 的[王者之刃]转让）：己阵本体 7666 的存活单位里按 (slot, uid) 取「下一位」
    "己阵下1位存活灵初王者龙",
    # S6「己阵所有神幻精灵」的元素版（元素技）：配 filter {"element": "28"} 使用
    "己阵指定神属性精灵",
    # S7「1位死亡的神幻精灵」（幻月绽星）：己阵 alive == False 且属性 28，按 (slot, uid) 取 1
    "己阵死亡神幻精灵1位",
    # S8「己阵各横排站位最前的女性精灵」（英雄技 307056）：按 x = slot % 3 分组取最前
    "己阵各横排站位最前的女性精灵",
    # S9「站位最前的3位存活神平衡精灵」（英雄技 306553）
    "己阵站位最前的3位存活神平衡精灵",
    # S10「己阵首位神通灵师」（英雄技 307006）：己阵存活通灵师里 slot 最小
    "己阵首位神通灵师",
    # S11「己阵第1纵列的所有精灵」（英雄技 306916）：slot // 3 == 0 的己阵存活单位
    "己阵第1纵列所有精灵",
    # 另需 4 个（规格 §3.3 末段并入）
    # 「己阵极限战斗力最高的2位精灵」（英雄技 307217）
    "己阵极限战斗力最高的2位精灵",
    # 「自身同横排双攻最大值最高1位」（英雄技 307690 的[果宝七星剑]接收方）
    "自身同横排双攻最大值最高1位",
    # 「目标身后1位精灵」（[溅射伤害]的默认目标）：同 x、y + 1
    "目标身后1位精灵",
    # 「己阵气势最高1位灵初龙脉梵天」（英雄技 307686）
    "己阵气势最高1位灵初龙脉梵天",
    # 「己阵首位灵初王者诺雅」（英雄技 307056 的[浮光回响]）：本体 raceId 7056，按 (slot, uid) 取第 1 位，
    # **包含死亡单位**（诺雅已死亡时改为回血 100 万并复活，见 tier2 的 dead_revive_fallback）
    "己阵首位灵初王者诺雅",
)
_DYNAMIC_SELECTORS = tuple(re.compile(pattern) for pattern in (
    (r"^己阵(存活)?生命值最低([1-9])位$", r"^敌阵生命值最低([1-9])位$",
     r"^己阵生命值上限最高([1-9])位$", r"^目标同横排生命上限最低([1-9])位$",
     # 第 2 批 C2 新增的动态选择器
     r"^敌阵生命值上限最高([1-9])位存活精灵$")))


def is_registered_selector(selector):
    """检查插件可用的静态选择器和按数量展开的动态选择器。"""
    return isinstance(selector, str) and (selector in SELECTORS or any(
        pattern.fullmatch(selector) is not None
        for pattern in (_ENEMY_BLOCK_POWER_SELECTOR, _OWN_BLOCK_POWER_SELECTOR,
                        _ROW_VIGOUR_SELECTOR, _ROW_DEFENSE_SELECTOR,
                        _OWN_BACK_SELECTOR, _OWN_FRONT_SELECTOR, _LOWEST_HEALTH_PRIORITY_SELECTOR,
                        _STATUS_HOLDER_SELECTOR, _DEAD_HIGHEST_HP_SELECTOR,
                        _ENEMY_RANDOM_PRIORITY_SELECTOR, _ATTACK_TARGET_BACK_SELECTOR,
                        _TARGET_ROW_RANDOM_SELECTOR, _STATUS_LEAST_SELECTOR,
                        _ENEMY_RANDOM_SELECTOR, _SAME_ROW_DEFENSE_SELECTOR,
                        _ENEMY_SAME_ROW_EDGE_SELECTOR, _ENEMY_SAME_COLUMN_SELECTOR,
                        _SAME_ELEMENT_ADJACENT_SELECTOR, _ENEMY_HIGHEST_HP_SELECTOR,
                        _SELF_AND_STATUS_HOLDERS, _TAG_HIGHEST_HP_SELECTOR,
                        _DEAD_FULL_VIGOUR_FRONT_SELECTOR, _OWN_RANDOM_ELEMENT_SELECTOR,
                        _ENEMY_BACK_SELECTOR,
                        _SAME_COLUMN_LOWEST_SELECTOR,
                        _ENEMY_HIGHEST_CURRENT_HP_SELECTOR, _OWN_ADJACENT_TRANSFORMED_SELECTOR,
                        _HIGHEST_VIGOUR_LAST_SELECTOR)
        + _DYNAMIC_SELECTORS))
CONDITIONS = ("actor.side", "target.side", "event.side", "actor.tag", "target.tag", "actor.is_owner",
              "actor.is_owner_or_servant", "actor.is_servant", "target.not_restrained",
              "owner_vs_actor.restrained", "owner_vs_actor.not_restrained", "event.multiplier_gte",
              "target.is_owner", "round.gte", "round.lte", "skill.kind", "skill.id", "actor.hp_full",
              "target.base_job_in", "target.base_job_not_in", "owner.status", "owner.no_status",
              "target.status", "owner.has_contract", "owner.crit_rate_gte", "owner.hp_rate_gte",
              "owner.slot_in", "owner.slot_not_in", "enemy.same_row_count_gte", "event.damage_positive",
              "target.status_in",
              "actor.sex", "target.sex", "owner.sex", "owner.team_sex_count_gte",
              "owner.status_stacks_gte",
              "owner.actions_round_gte", "owner.actions_round_eq", "owner.base_crit_gte",
              "owner.psychic_nth",
              "event.team_turns_mod", "target.status_tags",
              "event.psychic_consumed_gte", "owner.psychic_total_gte",
              "target.restrained",
              "scene.pvp",
              "team.dead_count_gte", "team.dead_count_lt", "owner.resist_power_gte", "owner.counter_eq", "team.has_other_race",
              "owner.contract_race_in", "actor.first_element_ult_round", "owner.transformed",
              "actor.transformed",
              "owner.counter_gte", "owner.counter_lt", "target.alive", "owner.hp_shield_base_gte",
              "actor.base_job_in", "actor.status", "owner.hp_shield_base_lt",
              "actor.first_action_round", "team.resource_between",
              "event.immune", "event.dodged", "event.restraint_lt", "event.restraint_lte", "event.hp_unchanged",
              "event.target_count_gte", "owner.actions_turn_gte", "owner.is_contract_of_caster",
              "owner.shield_gt0", "target.power_gte_owner_plus", "team.active_psychic_in",
              "team.alive_lt_enemy", "enemy.has_dead", "team.job_count_cmp", "event.blocked", "event.crit",
              "owner.target_same_row", "owner.front_adjacent_female", "team.god_element_kinds_gte",
              "enemy.dead_count_lte", "enemy.dead_count_gt", "enemy.any_status", "enemy.same_row_all_dead",
              "owner.hp_full", "owner.is_servant", "targets.any_shield", "target.has_shield", "owner.element_target_alive",
              "enemy.no_action_count_gte", "owner.first_action_battle", "team.same_god_element_gte",
              "team.god_elements_each_and_max_lte", "team.alive_god_element_kinds_gte",
              "event.vigour_before_gte", "event.status", "owner.tag", "owner.not_tag",
              "team.tagged_status_all", "owner.status_duration_left", "owner.status_unshared",
              "owner.team_sex_count_lte", "owner.team_same_element_count_gte", "team.actions_gte",
              "target.race_in", "owner.race_in", "team.psychic_count_lte_enemy")
CONDITIONS = CONDITIONS + ("owner.alive", "owner.hp_gt")
# 音织 6722 英雄技 306722（2026-11-12）：事件阵营在当前大回合内已完成第几个自己阵营的完整回合
CONDITIONS = CONDITIONS + ("event.team_turns_in",)
# 熊猫 6621 天命（2026-11-20 新文本）：「前N个己阵完整回合结束后，…」= 事件阵营的完整回合数 ≤ N
CONDITIONS = CONDITIONS + ("event.team_turns_lte",)
# 夏因 6561 天命（U3）：「包含死亡精灵」的契约条件 —— 死亡的契约精灵也算持有契约；
# 与 owner.has_contract（只认存活契约）分开，后者语义保持不变
CONDITIONS = CONDITIONS + ("owner.has_contract_or_dead",)
# 第 2 批 C1 新增：站位/状态持有者/资源阈值等条件
CONDITIONS = CONDITIONS + ("owner.hp_rate_lt", "event.distinct_index_eq", "event.distinct_index_gte",
                           "team.status_all_dead", "team.resource_gte", "enemy.same_slot_alive",
                           "enemy.no_action_count_lte", "owner.status_charges_lte", "scene.elite_hunt",
                           "owner.element_in", "event.multiplier_lt")
# 第 2 批 C2 新增：本回合未出手、敌我合计属性种类、职业编号、同排/同列等条件
CONDITIONS = CONDITIONS + ("actor.pending_action", "target.pending_action", "owner.same_row_dead", "owner.same_column_dead",
                           "owner.jobs_in", "owner.same_element_race", "both_sides.row_element_kinds_gte",
                           "both_sides.row_god_element_kinds_gte", "any_race_alive",
                           "enemy.race_alive", "enemy.race_not_alive",
                           "owner.team_no_status", "owner.team_has_status",
                           "target.hp_rate_gte_owner", "target.element_in", "actor.same_element_race",
                           "actor.element_in", "owner.row_speed_gt_enemy", "enemy.same_row_status")
# 第 3 批 D1 新增：己阵上阵单位里的本体 raceId（含契约）、事件目标在本完整回合内受到的攻击段数
CONDITIONS = CONDITIONS + ("team.race_in", "team.no_race_in", "target.attacked_round_gte")
# 第 4 批（奇迹五王）新增：奇迹连打当前段的奇迹名与额外效果次数 c；己阵已死亡且气势满的标签单位数
CONDITIONS = CONDITIONS + ("skill.miracle", "miracle.extra_eq", "miracle.extra_gte",
                           "team.dead_tagged_full_vigour_gte")
# 第 5 批（最后五只）新增：当前出手是否处于奇迹连打的某一段（false 表示普通出手，整串段共用的效果在串外结算）
CONDITIONS = CONDITIONS + ("miracle.active",)
# 第 5 批新增：持有者处于「变身为某单位」、行动者不是某类伴生单位、持有者的极限战斗力是同种族最高、
# 敌阵同横排的格挡之力最多者的数量阈值（星冕之力「若不足400点」）
CONDITIONS = CONDITIONS + ("owner.relation_kind_not",
                           "owner.morphed", "actor.relation_kind_not", "owner.top_power_same_race",
                           "enemy.row_block_power_max_gte", "enemy.row_block_power_max_lt")
# Wave12 Batch A（2026-12-03）：
# · owner.relation_kind —— 与 owner.relation_kind_not 对称的正向判定（支持单字符串或列表）；
#   [凛冬灵力]「若自身是天觉契约兽，则削弱至吸收1点通灵之魂」用它分档（关系种类只有 「天觉契约」
#   一种，carry.py 的 type=8 是携带类型名「天觉召唤」，两者不是同一个字符串）。
# · owner.contracts_hp_full —— 属于 owner 的契约/召唤单位（model.CONTRACT_KINDS，含天觉契约）
#   至少 1 只且**全部**存活满血时为 True（[断恶之刃]「自身与自身的契约精灵都满血」）。
CONDITIONS = CONDITIONS + ("owner.relation_kind", "owner.contracts_hp_full")
# 2026-12-04（周五 7740）：持有者的**存活契约精灵**里是否至少有 1 位处于变身状态（只读）。
# 7740 超杀「若自身的契约精灵处于变身状态，则令其获得1次[回气储备]」；变身名单沿用
# status.TRANSFORMED_STATUSES 这一份单一事实来源（与 owner.transformed 读实时状态时同一口径）。
CONDITIONS = CONDITIONS + ("contract.transformed",)
# 秩序异灵修正（2026-10-09）：行动者是某个持有者的异灵、或是持有者本人与其异灵（不改 actor.is_servant 的含义）
CONDITIONS = CONDITIONS + ("actor.is_alien", "actor.is_owner_or_alien")
# 通用缺口第 3 批（H1-4）：插件持有者是否为本阵营授予了这个英雄技的主精灵（见 heroes.find_hero_granters）
CONDITIONS = CONDITIONS + ("owner.is_hero_granter",)
# 2026-10-26 恒灭之境（英雄技 306362）：敌阵阵营资源的数值区间。层数存在敌阵（1 - 插件绑定阵营）的资源里，
# 用来判断「最多 2 层、满 2 层不再挂」；己阵资源的同款条件已有 team.resource_between
CONDITIONS = CONDITIONS + ("enemy.resource_between",)
# ---- 2026-11-23 · 20261120 批次（规格 §3.4 C1–C5）----
# C1「非属性克制」= 本次攻击的克制系数不 > 1（含 1.0 与 < 1.0；只看克制系数，不看伤害是否被削）
CONDITIONS = CONDITIONS + ("event.restraint_not_gt",)
# C2「若消耗气势达到200」（龙尊 7666 超杀治疗强化）：读出手开始时的气势（Engine.current_vigour_before）
CONDITIONS = CONDITIONS + ("owner.vigour_gte",)
# 同族的「否则」半边：与 owner.vigour_gte 成对使用，落地原文「强化至」的**互斥分档**（同一时机只走一档；
# 见 tests/sim/test_m2_spirits.py 与 2026-11-23-M2七只-独立审查.md R1）
CONDITIONS = CONDITIONS + ("owner.vigour_lt",)
# C3「己阵通灵次数大于敌阵」（英雄技 307006 的[因果魔心])
CONDITIONS = CONDITIONS + ("team.psychic_count_gt_enemy",)
# C4「出手目标里未被免疫/闪避/格挡的目标数 ≥ N」（英雄技 306840 的[时渊之力]）
CONDITIONS = CONDITIONS + ("event.effective_target_count_gte",)
# C5「己阵某横排指定神属性数量 ≥ N」（元素技 507688/507549）：{element: 属性编号, n: 正整数[, axis]}
CONDITIONS = CONDITIONS + ("team.row_element_count_gte",)
# 2026-11-24 · M4-5 G1：英雄技 306553 [裂空炎狱]「若**自身同横排所有精灵都存活**，则强化至200%」。
# 语义：持有者自身存活，且己阵同横轴（x = slot % 3，B1/B2/B3 待主人裁定前一律如此）没有阵亡单位。
# 与 enemy.same_row_all_dead（敌阵同横排全灭）互为镜像；轴不进插件字段，裁定后只改这里。
CONDITIONS = CONDITIONS + ("owner.same_row_all_alive",)
# Phase 3 batch1（2026-11-27）：持有者是否已化身为**通灵形态**（官方「化身为通灵形态」，
# 由 psychic_runtime 首次通灵时的 change_race(source="通灵形态") 登记，见 Engine.psychic_formificates）。
CONDITIONS = CONDITIONS + ("owner.in_psychic_form",)
MORPH_STATUS = "变身"                              # 「变身为某单位」的状态名（见 Engine.begin_morph）
TRANSFORM_STATUS = "变身契约"                     # 「变身为契约精灵（持续1次完整出手）」，见 Engine.execute
# 伴生单位（克隆、异灵、天觉契约）不是玩家布置的单位：涉及「己阵单位」口径的条件（如
# owner.top_power_same_race 的同种族战力比较）要排除它们，否则克隆体会把本体挤下去（第 1 批 T2）
COMPANION_RELATION_KINDS = frozenset(("克隆", "异灵", "天觉契约"))
# 关联类型（unit.spec["relation"]["kind"]）的全集：与 model.RELATIONS 同一份。
# 注意与「携带类型」区分：carry.py 的 type=8 携带类型叫「天觉召唤」，它创建的单位
# relation.kind 是「天觉契约」（见 inputs.attach_carry / companion.summon_spec）。
RELATION_KIND_NAMES = RELATIONS


def _relation_kind_value_ok(value, key):
    """relation_kind / relation_kind_not 的取值校验：单个关联类型名，或非空的关联类型名列表。

    2026-12-03 Wave12 Batch A 起兼容列表（旧插件只写单个字符串，语义与行为完全不变）。
    """
    if isinstance(value, str):
        return value in RELATION_KIND_NAMES
    if isinstance(value, (list, tuple)):
        return bool(value) and all(isinstance(item, str) and item in RELATION_KIND_NAMES
                                   for item in value)
    return False


def _relation_kind_matches(unit, want, negate=False):
    """单位的关系种类是否命中 want（单名或名单）；negate 时取反。缺关系数据按「不是」处理。"""
    kind = (unit.spec.get("relation") or {}).get("kind") if unit is not None else None
    wanted = (want,) if isinstance(want, str) else tuple(want)
    hit = kind in wanted
    return (not hit) if negate else hit
FILTERS = ("tag", "not_tag", "target.base_job", "sex", "no_status", "status_from_owner",
           "hp_rate_lte", "hp_rate_gt", "race_in", "job_code_in",
           # 2026-11-23（规格 §3.3/§2.20）：按当前神属性筛（元素技变色之后）；element_not =
           # 「所有**其他**精灵」（英雄技 307342 的「令所有其他精灵获得[诸道同寂]」）；
           # no_action_status = 只保留带「无法行动类」状态的单位（英雄技 307131「敌阵所有带有
           # 无法行动的存活精灵」，无法行动判定沿用 status.is_no_action_status）
           "element", "element_not", "no_action_status",
           # 「alive」：选完目标后再按存活筛（true = 只要存活，false = 只要已死亡）
           "alive")
STATUSES = ("文档确认", "实战验证", "待验证")
_PLUGIN_KEYS = ("id", "name", "status", "source", "triggers", "note", "params", "register", "requires",
                "activate_on_gain",
                # 精灵插件声明本体会带来的伴生单位（克隆体）：{"kind": "克隆", "virtual_contract": {"7532": 7396}}
                "companion",
                # 英雄技「技能效果」插件的登记段（第 3 批 H1）：{skill_id, text, requires, start_checks}
                "hero",
                # 大回合开始「回满气势」的恢复目标加成（E 系列第 2 轮 R1）：数值或 "$参数名"，
                # 只在持有者带[灵初被动]时并入回满目标（见 Engine.begin_round）
                "restore_vigour_bonus")
_TRIGGER_KEYS = ("when", "if", "target", "filter", "do", "limit", "allow_dead_owner", "pay",
                 # 第 4 批 G2：显式指定效果主体（状态 giver），不给时沿用插件持有者
                 "giver")


def load_plugin(data, where="插件"):
    if not isinstance(data, dict):
        raise PluginError("%s 应为对象" % where)
    for key in ("id", "name", "status", "triggers"):
        if key not in data:
            raise PluginError("%s 缺少 %s" % (where, key))
    extra = sorted(set(data) - set(_PLUGIN_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    for key in ("id", "name"):
        if not (isinstance(data[key], str) and data[key]):
            raise PluginError("%s：%s 应为非空字符串" % (where, key))
    if "source" in data and not isinstance(data["source"], dict):
        raise PluginError("%s：source 应为对象" % where)
    if "note" in data and not isinstance(data["note"], str):
        raise PluginError("%s：note 应为字符串" % where)
    if "activate_on_gain" in data and not isinstance(data["activate_on_gain"], bool):
        raise PluginError("%s：activate_on_gain 应为 true/false" % where)
    requires = data.get("requires", [])
    if not (isinstance(requires, list) and all(isinstance(pid, str) and pid for pid in requires)):
        raise PluginError("%s：requires 应为插件 ID 字符串列表" % where)
    params = data.get("params") or {}
    if not isinstance(params, dict) or not all(
            isinstance(k, str) and k and (
                v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
                or (k == "caster" and isinstance(v, str) and re.fullmatch(r"\d+:\d+", v) is not None))
            for k, v in params.items()):
        raise PluginError("%s：params 应为 {参数名: 默认数值、施放者 uid 或 null}" % where)
    if data["status"] not in STATUSES:
        raise PluginError("%s：status 应为 %s 之一" % (where, "、".join(STATUSES)))
    triggers = data["triggers"]
    if not isinstance(triggers, list) or not triggers:
        raise PluginError("%s：triggers 应为非空列表" % where)
    label = "%s（%s）" % (where, data["id"])
    result = {"id": data["id"], "name": data["name"], "status": data["status"],
              "source": data.get("source") or {}, "params": dict(params),
              "register": _check_register(data.get("register", []), "%s.register" % label),
              "triggers": [_check_trigger(t, "%s.triggers[%d]" % (label, n), params)
                           for n, t in enumerate(triggers)]}
    if "activate_on_gain" in data:
        result["activate_on_gain"] = data["activate_on_gain"]
    if "restore_vigour_bonus" in data:
        bonus = data["restore_vigour_bonus"]
        if isinstance(bonus, str):
            if not (bonus.startswith("$") and bonus[1:] in params):
                raise PluginError("%s：restore_vigour_bonus 的参数引用 %s 未在 params 里声明" % (label, bonus))
        elif not (isinstance(bonus, (int, float)) and not isinstance(bonus, bool)):
            raise PluginError("%s：restore_vigour_bonus 应为数值或 $参数名" % label)
        result["restore_vigour_bonus"] = bonus
    if "requires" in data:
        result["requires"] = list(requires)
    if "companion" in data:                      # 精灵插件声明的伴生种类（见 assemble.SPIRIT_COMPANIONS）
        if not (isinstance(data["companion"], dict) and isinstance(data["companion"].get("kind"), str)):
            raise PluginError("%s：companion 应为 {kind: 伴生种类}" % where)
        result["companion"] = dict(data["companion"])
    if "hero" in data:                           # 英雄技「技能效果」插件登记段（详细校验见 heroes.check_hero_section）
        hero = data["hero"]
        if not isinstance(hero, dict):
            raise PluginError("%s：hero 应为对象" % where)
        skill_id = hero.get("skill_id")
        if not (isinstance(skill_id, int) and not isinstance(skill_id, bool) and skill_id >= 1):
            raise PluginError("%s：hero.skill_id 应为正整数" % where)
        if not (isinstance(hero.get("text"), str) and hero["text"]):
            raise PluginError("%s：hero.text 应为非空字符串" % where)
        if "requires" in hero and not isinstance(hero["requires"], dict):
            raise PluginError("%s：hero.requires 应为对象" % where)
        if "start_checks" in hero and not isinstance(hero["start_checks"], list):
            raise PluginError("%s：hero.start_checks 应为列表" % where)
        result["hero"] = dict(hero)
    return result


def _check_register(entries, where):
    """校验精灵登记并补齐排序与挂载方式的默认值。"""
    if not isinstance(entries, list):
        raise PluginError("%s 应为列表" % where)
    result = []
    for index, entry in enumerate(entries):
        label = "%s[%d]" % (where, index)
        if not isinstance(entry, dict):
            raise PluginError("%s 应为对象" % label)
        races = entry.get("races")
        if not (isinstance(races, list) and races and all(
                isinstance(race, int) and not isinstance(race, bool) for race in races)):
            raise PluginError("%s：races 应为非空整数列表" % label)
        text = entry.get("text")
        if not (isinstance(text, str) and text):
            raise PluginError("%s：text 应为非空字符串" % label)
        order = entry.get("order", 0)
        if not (isinstance(order, int) and not isinstance(order, bool)):
            raise PluginError("%s：order 应为整数" % label)
        attach = entry.get("attach", "always")
        if attach not in ("always", "on_clause"):
            raise PluginError("%s：attach 应为 always 或 on_clause" % label)
        result.append({"races": list(races), "text": text, "order": order, "attach": attach})
    return result


def _check_trigger(t, where, declared=()):
    if not isinstance(t, dict):
        raise PluginError("%s 应为对象" % where)
    extra = sorted(set(t) - set(_TRIGGER_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    if t.get("when") not in TIMINGS:
        raise PluginError("%s：未知时机 %r" % (where, t.get("when")))
    for key in ("if", "filter", "limit"):
        # `load_plugin` 会把没写 limit 的触发器补成 None：重新校验已加载插件时要放行
        if key in t and t[key] is not None and not isinstance(t[key], dict):
            raise PluginError("%s：%s 应为对象" % (where, key))
    cond = t.get("if", {})
    for key, value in cond.items():
        if key not in CONDITIONS:
            raise PluginError("%s：未知条件 %s" % (where, key))
        if key in ("round.gte", "round.lte", "skill.id") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key == "owner.crit_rate_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.crit_rate_gte 应为非负数" % where)
        if key == "owner.base_crit_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.base_crit_gte 应为非负数" % where)
        if key == "owner.actions_round_gte" and not (
                (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
                or (isinstance(value, dict) and set(value) == {"gte", "skills"}
                    and isinstance(value["gte"], int) and not isinstance(value["gte"], bool)
                    and value["gte"] >= 0
                    and isinstance(value["skills"], list) and value["skills"]
                    and all(isinstance(s, int) and not isinstance(s, bool) and s >= 1
                            for s in value["skills"]))
                or (isinstance(value, dict) and set(value) == {"gte", "skill_kind"}
                    and isinstance(value["gte"], int) and not isinstance(value["gte"], bool)
                    and value["gte"] >= 0 and value["skill_kind"] in ("normal", "ultimate", "all"))):
            raise PluginError("%s：条件 owner.actions_round_gte 应为非负整数、{gte, skills} 或 {gte, skill_kind}" % where)
        if key == "owner.actions_round_eq" and not (
                (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
                or (isinstance(value, dict) and set(value) in (
                    frozenset(("eq", "skills")), frozenset(("eq", "skill_kind")))
                    and isinstance(value["eq"], int) and not isinstance(value["eq"], bool)
                    and value["eq"] >= 0
                    and (("skills" in value and isinstance(value["skills"], list) and value["skills"]
                          and all(isinstance(s, int) and not isinstance(s, bool) and s >= 1
                                  for s in value["skills"]))
                         or ("skill_kind" in value and value["skill_kind"] in ("normal", "ultimate"))))):
            raise PluginError("%s：条件 owner.actions_round_eq 应为非负整数或 {eq, skills/skill_kind}" % where)
        if key == "owner.actions_turn_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 owner.actions_turn_gte 应为正整数" % where)
        if key == "event.target_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 event.target_count_gte 应为正整数" % where)
        if key == "owner.is_contract_of_caster" and value is not True:
            raise PluginError("%s：条件 owner.is_contract_of_caster 只能写 true" % where)
        if key == "owner.psychic_nth" and not (
                (isinstance(value, int) and not isinstance(value, bool) and value >= 1)
                or (isinstance(value, dict) and len(value) == 1
                    and next(iter(value)) in ("gte", "eq")
                    and isinstance(next(iter(value.values())), int)
                    and not isinstance(next(iter(value.values())), bool)
                    and next(iter(value.values())) >= 1)):
            raise PluginError("%s：条件 owner.psychic_nth 应为正整数、{gte: 正整数} 或 {eq: 正整数}" % where)
        if key == "event.team_turns_mod" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 event.team_turns_mod 应为正整数" % where)
        if key == "event.team_turns_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in value)):
            raise PluginError("%s：条件 event.team_turns_in 应为正整数列表（如 [1, 3]）" % where)
        if key == "event.team_turns_lte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 event.team_turns_lte 应为正整数" % where)
        if key in ("event.psychic_consumed_gte", "owner.psychic_total_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key == "owner.hp_rate_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1):
            raise PluginError("%s：条件 owner.hp_rate_gte 应为0到1之间的比例" % where)
        if key in ("owner.slot_in", "owner.slot_not_in") and (
                not isinstance(value, list) or not value or any(
                    not isinstance(slot, int) or isinstance(slot, bool) or not 0 <= slot <= 8
                    for slot in value)):
            raise PluginError("%s：条件 %s 应为0到8之间的站位列表" % (where, key))
        if key == "enemy.same_row_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 enemy.same_row_count_gte 应为正整数" % where)
        if key in ("actor.sex", "target.sex", "owner.sex") and value not in ("女", "男"):
            raise PluginError("%s：条件 %s 应为女或男" % (where, key))
        if key == "owner.team_sex_count_gte" and not (
                isinstance(value, dict) and set(value) == {"sex", "count"}
                and value["sex"] in ("女", "男")
                and isinstance(value["count"], int) and not isinstance(value["count"], bool)
                and value["count"] >= 1):
            raise PluginError("%s：条件 owner.team_sex_count_gte 应为 {sex: 女或男, count: 正整数}" % where)
        if key == "event.damage_positive" and value is not True:
            raise PluginError("%s：条件 event.damage_positive 只能写 true" % where)
        if key in ("event.immune", "event.dodged", "event.hp_unchanged", "owner.shield_gt0") and value is not True:
            raise PluginError("%s：条件 %s 只能写 true" % (where, key))
        if key in ("event.restraint_lt", "event.restraint_lte") and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 %s 应为正数" % (where, key))
        if key == "target.power_gte_owner_plus" and not (
                isinstance(value, int) and not isinstance(value, bool)):
            raise PluginError("%s：条件 target.power_gte_owner_plus 应为整数" % where)
        if key in ("target.restrained", "target.not_restrained", "owner_vs_actor.restrained",
                   "owner_vs_actor.not_restrained", "actor.is_owner_or_servant",
                   "actor.is_owner_or_alien") and value is not True:
            raise PluginError("%s：条件 %s 只能写 true" % (where, key))
        if key == "owner.is_hero_granter" and value is not True:
            raise PluginError("%s：条件 owner.is_hero_granter 只能写 true" % where)
        if key in ("actor.is_servant", "actor.is_alien") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "event.multiplier_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 event.multiplier_gte 应为正数" % where)
        if key == "event.multiplier_lt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 event.multiplier_lt 应为正数" % where)
        if key == "skill.kind" and value not in ("normal", "ultimate"):
            raise PluginError("%s：条件 skill.kind 应为 normal 或 ultimate" % where)
        if key.endswith(".side") and value not in ("己阵", "敌阵"):
            raise PluginError("%s：条件 %s 应为己阵或敌阵" % (where, key))
        if key.endswith(".is_owner") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key.endswith(".tag") and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为标签名" % (where, key))
        if key == "actor.hp_full" and not isinstance(value, bool):
            raise PluginError("%s：条件 actor.hp_full 应为 true/false（自身生命是否等于生命上限）" % where)
        if key == "scene.pvp" and not isinstance(value, bool):
            raise PluginError("%s：条件 scene.pvp 应为 true/false" % where)
        if key in ("target.base_job_in", "target.base_job_not_in"):
            if (not isinstance(value, list) or not value
                    or not all(isinstance(job, str) and job in BASE_JOBS for job in value)):
                raise PluginError("%s：条件 %s 应为基础职业名列表（%s）" %
                                  (where, key, "、".join(BASE_JOBS)))
        if key == "actor.base_job_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(job, str) and job in BASE_JOBS for job in value)):
            raise PluginError("%s：条件 actor.base_job_in 应为基础职业名列表（%s）" %
                              (where, "、".join(BASE_JOBS)))
        if key in ("owner.status", "owner.no_status", "target.status", "actor.status",
                   "owner.status_unshared"):
            if not isinstance(value, str) or not value:
                raise PluginError("%s：条件 %s 应为非空状态名" % (where, key))
        if key == "owner.team_sex_count_lte" and not (
                isinstance(value, dict) and set(value) == {"sex", "count"}
                and value.get("sex") in ("男", "女")
                and isinstance(value.get("count"), int) and not isinstance(value["count"], bool)
                and value["count"] >= 0):
            raise PluginError("%s：条件 owner.team_sex_count_lte 应为 {sex: 男/女, count: 非负整数}" % where)
        if key == "owner.team_same_element_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 owner.team_same_element_count_gte 应为正整数" % where)
        if key == "team.actions_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 team.actions_gte 应为正整数" % where)
        if key == "target.status_in" and (not isinstance(value, list) or not value
                                           or not all(isinstance(status, str) and status for status in value)):
            raise PluginError("%s：条件 target.status_in 应为非空状态名列表" % where)
        if key == "target.status_tags" and (not isinstance(value, list) or not value
                                             or not all(isinstance(tag, str) and tag for tag in value)):
            raise PluginError("%s：条件 target.status_tags 应为非空标签名列表" % where)
        if key == "owner.status_stacks_gte" and not (
                isinstance(value, dict) and set(value) == {"name", "stacks"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["stacks"], int) and not isinstance(value["stacks"], bool)
                and value["stacks"] >= 1):
            raise PluginError("%s：条件 owner.status_stacks_gte 应为 {name: 状态名, stacks: 正整数}" % where)
        if key in ("owner.has_contract", "owner.has_contract_or_dead") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "contract.transformed" and not isinstance(value, bool):
            raise PluginError("%s：条件 contract.transformed 应为 true/false" % where)
        if key in ("team.dead_count_gte", "team.dead_count_lt") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key in ("enemy.dead_count_lte", "enemy.dead_count_gt") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 %s 应为非负整数" % (where, key))
        # ---- 2026-11-23 · 20261120 批次（规格 §3.4 C1–C5）----
        if key == "event.restraint_not_gt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 event.restraint_not_gt 应为非负的克制系数" % where)
        if key in ("owner.vigour_gte", "owner.vigour_lt") and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 %s 应为非负气势值" % (where, key))
        if key == "team.psychic_count_gt_enemy" and not isinstance(value, bool):
            raise PluginError("%s：条件 team.psychic_count_gt_enemy 应为 true/false" % where)
        if key == "event.effective_target_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 event.effective_target_count_gte 应为非负整数" % where)
        if key == "team.row_element_count_gte" and not (
                isinstance(value, dict) and set(value) <= {"element", "n", "axis"}
                and {"element", "n"} <= set(value)
                and value["element"] in GOD_ELEMENTS
                and isinstance(value["n"], int) and not isinstance(value["n"], bool) and value["n"] >= 1
                and value.get("axis", "x") in ("x", "y")):
            raise PluginError("%s：条件 team.row_element_count_gte 应为 "
                              "{element: 神属性编号, n: 正整数, axis?: x/y}" % where)
        if key in ("team.god_element_kinds_gte", "enemy.no_action_count_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key in ("team.same_god_element_gte", "team.alive_god_element_kinds_gte") and not (
                isinstance(value, dict) and set(value) == {"elements", "value"}
                and _valid_god_element_list(value["elements"])
                and isinstance(value["value"], int) and not isinstance(value["value"], bool)
                and value["value"] >= 1):
            raise PluginError("%s：条件 %s 应为 {elements: 神属性编号列表, value: 正整数}" % (where, key))
        if key == "team.god_elements_each_and_max_lte" and not (
                isinstance(value, dict) and set(value) == {"elements", "max"}
                and _valid_god_element_list(value["elements"])
                and isinstance(value["max"], int) and not isinstance(value["max"], bool)
                and value["max"] >= 1):
            raise PluginError("%s：条件 team.god_elements_each_and_max_lte 应为 {elements: 神属性编号列表, max: 正整数}" % where)
        if key == "event.vigour_before_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 event.vigour_before_gte 应为非负数" % where)
        if key == "event.status" and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 event.status 应为非空状态名" % where)
        if key in ("owner.tag", "owner.not_tag") and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为非空标签名" % (where, key))
        if key == "team.tagged_status_all" and not (
                isinstance(value, dict) and set(value) == {"tag", "status"}
                and all(isinstance(value.get(part), str) and value[part] for part in ("tag", "status"))):
            raise PluginError("%s：条件 team.tagged_status_all 应为 {tag: 标签名, status: 状态名}" % where)
        if key == "owner.status_duration_left" and not (
                isinstance(value, dict) and set(value) == {"name", "unit", "left"}
                and isinstance(value.get("name"), str) and value["name"]
                and value.get("unit") in DURATION_UNITS
                and isinstance(value.get("left"), int) and not isinstance(value["left"], bool)
                and value["left"] >= 1):
            raise PluginError("%s：条件 owner.status_duration_left 应为 {name, unit, left}" % where)
        if key == "enemy.any_status" and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 enemy.any_status 应为非空状态名" % where)
        if key in ("enemy.same_row_all_dead", "owner.front_adjacent_female", "owner.hp_full",
                   "owner.is_servant", "targets.any_shield", "target.has_shield", "owner.element_target_alive",
                   "owner.first_action_battle") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "owner.resist_power_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.resist_power_gte 应为非负数" % where)
        if key == "owner.counter_eq" and not (
                isinstance(value, dict) and set(value) == {"name", "value"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool) and value["value"] >= 0):
            raise PluginError("%s：条件 owner.counter_eq 应为 {name: 计数名, value: 非负整数}" % where)
        if key in ("team.has_other_race", "owner.contract_race_in", "target.race_in",
                   "owner.race_in") and (
                not isinstance(value, list) or not value
                or not all(isinstance(r, int) and not isinstance(r, bool) and r >= 1 for r in value)):
            raise PluginError("%s：条件 %s 应为 raceId 列表" % (where, key))
        if key == "team.psychic_count_lte_enemy" and value is not True:
            raise PluginError("%s：条件 team.psychic_count_lte_enemy 只能写 true" % where)
        if key == "actor.first_element_ult_round" and value is not True:
            raise PluginError("%s：条件 actor.first_element_ult_round 只能写 true" % where)
        if key in ("owner.counter_gte", "owner.counter_lt") and not (
                isinstance(value, dict) and set(value) == {"name", "value"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool) and value["value"] >= 1):
            raise PluginError("%s：条件 %s 应为 {name: 计数名, value: 正整数}" % (where, key))
        if key == "target.alive" and not isinstance(value, bool):
            raise PluginError("%s：条件 target.alive 应为 true/false" % where)
        if key == "owner.hp_shield_base_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 owner.hp_shield_base_gte 应为正数比例" % where)
        if key == "owner.hp_shield_base_lt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 owner.hp_shield_base_lt 应为正数比例" % where)
        if key == "actor.first_action_round" and value is not True:
            raise PluginError("%s：条件 actor.first_action_round 只能写 true" % where)
        if key == "team.resource_between" and not (
                isinstance(value, dict) and set(value) == {"name", "min", "max"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["min"], int) and not isinstance(value["min"], bool) and value["min"] >= 0
                and isinstance(value["max"], int) and not isinstance(value["max"], bool)
                and value["max"] >= value["min"]):
            raise PluginError("%s：条件 team.resource_between 应为 {name: 资源名, min/max: 非负整数且 min≤max}" % where)
        if key == "enemy.resource_between" and not (
                isinstance(value, dict) and set(value) == {"name", "min", "max"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["min"], int) and not isinstance(value["min"], bool) and value["min"] >= 0
                and isinstance(value["max"], int) and not isinstance(value["max"], bool)
                and value["max"] >= value["min"]):
            raise PluginError("%s：条件 enemy.resource_between 应为 {name: 资源名, min/max: 非负整数且 min≤max}" % where)
        if key == "owner.transformed" and not isinstance(value, bool):
            raise PluginError("%s：条件 owner.transformed 应为 true/false" % where)
        if key == "actor.transformed" and not isinstance(value, bool):
            raise PluginError("%s：条件 actor.transformed 应为 true/false" % where)
        if key == "team.active_psychic_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(skill_id, int) and not isinstance(skill_id, bool) and skill_id >= 1
                           for skill_id in value)):
            raise PluginError("%s：条件 team.active_psychic_in 应为正整数技能号列表" % where)
        if key in ("team.alive_lt_enemy", "enemy.has_dead") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "team.job_count_cmp" and not (
                isinstance(value, dict) and set(value) == {"left", "op", "right"}
                and value["op"] in ("gte", "lte", "lt")
                and isinstance(value["left"], list) and value["left"]
                and all(isinstance(job, str) and job in BASE_JOBS for job in value["left"])
                and len(set(value["left"])) == len(value["left"])
                and ((isinstance(value["right"], list) and value["right"]
                      and all(isinstance(job, str) and job in BASE_JOBS for job in value["right"])
                      and len(set(value["right"])) == len(value["right"]))
                     or (isinstance(value["right"], int) and not isinstance(value["right"], bool)
                         and value["right"] >= 0))):
            raise PluginError("%s：条件 team.job_count_cmp 应为 "
                              "{left: 职业列表, op: gte/lte/lt, right: 职业列表或非负整数}" % where)
        if key in ("event.blocked", "event.crit", "owner.target_same_row") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "owner.hp_gt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.hp_gt 应为非负数" % where)
        if key == "owner.hp_rate_lt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 1):
            raise PluginError("%s：条件 owner.hp_rate_lt 应为0到1之间的比例" % where)
        if key in ("event.distinct_index_eq", "event.distinct_index_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key == "team.status_all_dead" and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 team.status_all_dead 应为非空状态名" % where)
        if key == "team.resource_gte" and not (
                isinstance(value, dict) and set(value) == {"name", "value"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool)
                and value["value"] >= 0):
            raise PluginError("%s：条件 team.resource_gte 应为 {name: 资源名, value: 非负整数}" % where)
        if key == "scene.elite_hunt" and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key in ("owner.element_in", "actor.element_in") and (
                not isinstance(value, list) or not value
                or not all(isinstance(code, str) and code for code in value)):
            raise PluginError("%s：条件 %s 应为非空神属性编号字符串列表" % (where, key))
        if key == "enemy.no_action_count_lte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 enemy.no_action_count_lte 应为非负整数" % where)
        if key == "owner.status_charges_lte" and not (
                isinstance(value, dict) and set(value) == {"name", "value"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool)
                and value["value"] >= 0):
            raise PluginError("%s：条件 owner.status_charges_lte 应为 {name: 状态名, value: 非负整数}" % where)
        if key in ("actor.pending_action", "target.pending_action", "owner.same_row_dead", "owner.same_column_dead",
                   "owner.row_speed_gt_enemy", "owner.same_row_all_alive") \
                and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "enemy.same_row_status" and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 enemy.same_row_status 应为非空状态名" % where)
        if key == "owner.jobs_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(code, int) and not isinstance(code, bool) and code >= 1
                           for code in value)):
            raise PluginError("%s：条件 owner.jobs_in 应为正整数职业编号列表" % where)
        if key in ("owner.same_element_race", "actor.same_element_race", "owner.race_in",
                   "any_race_alive", "enemy.race_alive", "enemy.race_not_alive",
                   "team.race_in", "team.no_race_in") and (
                not isinstance(value, list) or not value
                or not all(isinstance(r, int) and not isinstance(r, bool) and r >= 1 for r in value)):
            raise PluginError("%s：条件 %s 应为 raceId 列表" % (where, key))
        if key == "skill.miracle" and not (isinstance(value, str) and value in MIRACLE_NAMES):
            raise PluginError("%s：条件 skill.miracle 应为奇迹名（%s）" % (where, "、".join(MIRACLE_NAMES)))
        if key in ("miracle.extra_eq", "miracle.extra_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 %s 应为非负整数" % (where, key))
        if key == "miracle.active" and not isinstance(value, bool):
            raise PluginError("%s：条件 miracle.active 应为布尔值" % where)
        if key in ("owner.morphed", "owner.top_power_same_race", "owner.in_psychic_form") \
                and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为布尔值" % (where, key))
        if key in ("actor.relation_kind_not", "owner.relation_kind_not",
                   "owner.relation_kind") and not _relation_kind_value_ok(value, key):
            raise PluginError("%s：条件 %s 应为关联类型或关联类型列表（%s）"
                              % (where, key, "、".join(RELATION_KIND_NAMES)))
        if key == "owner.contracts_hp_full" and not isinstance(value, bool):
            raise PluginError("%s：条件 owner.contracts_hp_full 应为 true/false" % where)
        if key in ("enemy.row_block_power_max_gte", "enemy.row_block_power_max_lt") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 %s 应为非负整数" % (where, key))
        if key == "team.dead_tagged_full_vigour_gte" and not (
                isinstance(value, dict) and set(value) == {"tag", "value"}
                and isinstance(value["tag"], str) and value["tag"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool)
                and value["value"] >= 1):
            raise PluginError("%s：条件 team.dead_tagged_full_vigour_gte 应为 {tag: 标签名, value: 正整数}" % where)
        if key == "target.attacked_round_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 target.attacked_round_gte 应为正整数" % where)
        if key in ("both_sides.row_element_kinds_gte", "both_sides.row_god_element_kinds_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key in ("owner.team_no_status", "owner.team_has_status") and not (
                isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为非空状态名" % (where, key))
        if key == "target.hp_rate_gte_owner" and value is not True:
            raise PluginError("%s：条件 target.hp_rate_gte_owner 只能写 true" % where)
        if key == "target.element_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(code, str) and code for code in value)):
            raise PluginError("%s：条件 target.element_in 应为非空神属性编号字符串列表" % where)
    if "allow_dead_owner" in t and not isinstance(t["allow_dead_owner"], bool):
        raise PluginError("%s：allow_dead_owner 应为 true/false" % where)
    if t.get("giver") is not None and not (
            isinstance(t["giver"], str) and re.fullmatch(r"\d+:\d+", t["giver"]) is not None):
        raise PluginError("%s：giver 应为形如「阵营:单位编号」的字符串或 null" % where)
    pay = t.get("pay")
    if pay is not None and not (
            isinstance(pay, dict) and set(pay) == {"kind", "value"}
            and pay.get("kind") == "强化之力"
            and isinstance(pay.get("value"), int) and not isinstance(pay["value"], bool)
            and pay["value"] >= 1):
        raise PluginError("%s：pay 应为 {kind: 强化之力, value: 正整数}" % where)
    target = t.get("target")
    if isinstance(target, dict):
        # 结构化查询选择器（见 query.py）：加载期硬校验，未知字段/非法枚举/非法 prefer 立即失败。
        # 深拷贝一份存进已加载插件，避免调用方后续改写原始配置（含嵌套的 prefer / 列表）。
        target = copy.deepcopy(target)
        try:
            validate_query(target)
        except ValueError as e:
            raise PluginError("%s：target 查询非法：%s" % (where, e))
    elif isinstance(target, str):
        # 「己阵随机N位<属性列表>精灵」：属性名必须来自官方神属性表，认不出的（如「神木」）拒绝加载，
        # 不能悄悄当成未知选择器放过
        element_random = re.fullmatch(r"^己阵随机[1-9]位(.+)精灵$", target)
        if element_random is not None and _OWN_RANDOM_ELEMENT_SELECTOR.fullmatch(target) is None:
            raise PluginError("%s：未知的神属性名 %r" % (where, element_random.group(1)))
    if target is not None and not isinstance(target, dict) and not is_registered_selector(target):
        raise PluginError("%s：未知选择器 %r" % (where, target))
    filt = t.get("filter", {})
    for key, value in filt.items():
        ok = key in FILTERS and ((isinstance(value, str) and value)
                                 or (key in ("hp_rate_lte", "hp_rate_gt")
                                     and isinstance(value, (int, float)) and not isinstance(value, bool)
                                     and 0 <= value <= 1))
        if key == "target.base_job":
            ok = value in ("神速", "神攻", "神平衡", "神盾")
        if key == "sex":
            ok = value in ("女", "男")
        if key == "race_in":
            ok = (isinstance(value, list) and value
                  and all(isinstance(r, int) and not isinstance(r, bool) and r >= 1 for r in value))
        if key == "job_code_in":
            ok = (isinstance(value, list) and value
                  and all(isinstance(c, int) and not isinstance(c, bool) and c >= 1 for c in value))
        if key in ("element", "element_not"):
            # 2026-11-23：按当前神属性筛（元素技变色之后），取 GOD_ELEMENTS 里的编号
            ok = isinstance(value, str) and value in GOD_ELEMENTS
        if key == "no_action_status":
            ok = value is True
        if key == "alive":
            ok = isinstance(value, bool)
        if not ok:
            raise PluginError("%s：未知筛选 %s" % (where, key))
    do = t.get("do")
    if not isinstance(do, list) or not do:
        raise PluginError("%s：do 应为非空积木列表" % where)
    effects = [validate_effect(e, "%s.do[%d]" % (where, n), declared) for n, e in enumerate(do)]
    for e in effects:
        if e["effect"] in NEEDS_TARGET and target is None:
            raise PluginError("%s：积木 %s 需要 target" % (where, e["effect"]))
    limit = t.get("limit")
    if limit is not None:
        # per_battle、per_round、per_turn、per_action 至少一项；
        # group 让同一插件里的多个触发器共用计数（「上述所有效果可触发6次」跨条件分支）
        caps = {k: v for k, v in limit.items()
                if k in ("per_battle", "per_round", "per_turn", PER_ACTION)} if isinstance(limit, dict) else {}
        ok = (isinstance(limit, dict) and caps and set(limit) <= {
                  "per_battle", "per_round", "per_turn", PER_ACTION, "group", "per_actor", "per_target",
                  "group_mode", "success"}
              and all(isinstance(v, int) and not isinstance(v, bool) and v >= 1 for v in caps.values())
              and ("per_actor" not in limit or limit["per_actor"] is True)
              and ("per_target" not in limit or limit["per_target"] is True)
              and ("success" not in limit or limit["success"] is True)
              and ("group_mode" not in limit or
                   (limit.get("group_mode") == "same_event" and isinstance(limit.get("group"), str)
                    and bool(limit.get("group"))))
              and (isinstance(limit.get("group"), str) and limit["group"] if "group" in limit else True))
        if not ok:
            raise PluginError("%s：limit 应为 per_battle/per_round/per_turn/per_action 正整数，"
                              "per_actor/per_target/success 只能与次数上限同写且为 true" % where)
    result = {"when": t["when"], "if": dict(cond), "target": target, "filter": dict(filt), "do": effects,
              "limit": dict(limit) if limit else None}
    if t.get("giver") is not None:
        result["giver"] = t["giver"]
    if pay is not None:
        result["pay"] = dict(pay)
    if t.get("allow_dead_owner"):
        result["allow_dead_owner"] = True
    return result


def load_dir(path):
    """递归读取目录下全部 .json 插件，返回 {插件ID: 插件}。"""
    plugins = {}
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            full = os.path.join(root, name)
            try:
                with open(full, encoding="utf-8-sig") as stream:
                    data = json.load(stream)
            except (OSError, ValueError) as e:
                raise PluginError("插件 %s 读取失败：%s" % (full, e))
            p = load_plugin(data, full)
            if p["id"] in plugins:
                raise PluginError("插件 ID %s 重复：%s" % (p["id"], full))
            plugins[p["id"]] = p
    return plugins


def side_of(unit_team, binding_team):
    return "己阵" if unit_team == binding_team else "敌阵"


def _valid_god_element_list(elements):
    return (isinstance(elements, list) and bool(elements)
            and all(isinstance(element, str) and element in GOD_ELEMENTS for element in elements)
            and len(set(elements)) == len(elements))


def _race_ids(unit):
    """单位的 raceId 与本体 raceId（皮肤按本体也能匹配）。"""
    spec = getattr(unit, "spec", None) or {}
    return {r for r in (spec.get("race_id"), spec.get("base_race_id")) if r is not None}


def _vigour_before(ctx):
    """本次出手开始时的气势（「若消耗气势达到200」口径，P7 推定）：引擎快照优先，其次事件值、持有者当前值。"""
    engine = ctx.get("engine")
    before = getattr(engine, "current_vigour_before", None) if engine is not None else None
    if before is None:
        before = ctx.get("event_vigour_before")
        if before is None:
            owner = ctx.get("owner")
            before = owner.vigour if owner is not None else None
    return before


def matches(cond, ctx, report_unsupported=None):
    for key, want in cond.items():
        if key == "event.status":
            if ctx.get("event_status") != want:
                return False
            continue
        if key == "event.immune":
            if not (ctx.get("event_hit") or {}).get("immune"):
                return False
            continue
        if key == "event.blocked":
            if bool((ctx.get("event_hit") or {}).get("block")) != want:
                return False
            continue
        if key == "event.crit":
            if bool((ctx.get("event_hit") or {}).get("critical")) != want:
                return False
            continue
        if key == "event.dodged":
            if not (ctx.get("event_hit") or {}).get("dodged"):
                return False
            continue
        if key in ("event.restraint_lt", "event.restraint_lte"):
            restraint = (ctx.get("event_hit") or {}).get("restraint")
            if restraint is None or not (restraint < want if key == "event.restraint_lt" else restraint <= want):
                return False
            continue
        if key == "event.hp_unchanged":
            if ctx.get("event_hp_loss") != 0:
                return False
            continue
        if key == "event.target_count_gte":
            if ctx.get("event_target_count", 0) < want:
                return False
            continue
        if key == "targets.any_shield":
            units = ctx.get("units") or {}
            targets = ctx.get("targets") or ([ctx.get("target")] if ctx.get("target") is not None else [])
            found = any((units.get(uid) if isinstance(uid, str) else uid) is not None
                        and (units.get(uid) if isinstance(uid, str) else uid).shield > 0
                        for uid in targets)
            if found != want:
                return False
            continue
        if key == "target.has_shield":
            units = ctx.get("units") or {}
            t = ctx.get("target")
            u = units.get(t) if isinstance(t, str) else t
            found = bool(u is not None and u.shield > 0)
            if found != want:
                return False
            continue
        if key == "owner.actions_turn_gte":
            owner, engine = ctx.get("owner"), ctx.get("engine")
            if owner is None or engine is None or engine.turn_actors[owner.team].count(owner.uid) < want:
                return False
            continue
        if key == "owner.is_contract_of_caster":
            owner = ctx.get("owner")
            relation = (owner.spec.get("relation") or {}) if owner is not None else {}
            if (owner is None or relation.get("owner") != (ctx.get("params") or {}).get("caster")
                    or relation.get("kind") not in CONTRACT_KINDS):
                return False
            continue
        if key == "owner.shield_gt0":
            owner = ctx.get("owner")
            if owner is None or owner.shield <= 0:
                return False
            continue
        if key == "target.power_gte_owner_plus":
            owner, target = ctx.get("owner"), ctx.get("target")
            owner_power = owner.spec.get("power_max") if owner is not None else None
            target_power = target.spec.get("power_max") if target is not None else None
            if owner_power is None or target_power is None or target_power < owner_power + want:
                return False
            continue
        if key == "team.active_psychic_in":
            active = (ctx.get("scene") or {}).get("active_psychic") or {}
            if active.get(str(ctx.get("team"))) not in want:
                return False
            continue
        if key == "team.alive_lt_enemy":
            units = ctx.get("units") or {}
            alive = sum(1 for unit in units.values() if unit.alive and unit.team == ctx.get("team"))
            enemy_alive = sum(1 for unit in units.values() if unit.alive and unit.team != ctx.get("team"))
            if (alive < enemy_alive) != want:
                return False
            continue
        if key == "enemy.has_dead":
            units = ctx.get("units") or {}
            has_dead = any(not unit.alive and unit.team != ctx.get("team") for unit in units.values())
            if has_dead != want:
                return False
            continue
        if key in ("team.dead_count_gte", "team.dead_count_lt"):   # 己阵（插件绑定阵营）已死亡单位数，含契约/神使
            units = ctx.get("units") or {}
            dead = sum(1 for u in units.values() if u.team == ctx["team"] and not u.alive)
            if (dead >= want) != (key == "team.dead_count_gte"):
                return False
            continue
        if key in ("enemy.dead_count_lte", "enemy.dead_count_gt"):
            units = ctx.get("units") or {}
            dead = sum(1 for unit in units.values() if unit.team != ctx["team"] and not unit.alive)
            if (dead <= want) != (key == "enemy.dead_count_lte"):
                return False
            continue
        if key == "team.god_element_kinds_gte":
            units = ctx.get("units") or {}
            elements = {str(unit.spec.get("element")) for unit in units.values()
                        if unit.team == ctx["team"] and counted_lineup_unit(unit)
                        and str(unit.spec.get("element")) in GOD_ELEMENTS}
            if len(elements) < want:
                return False
            continue
        if key == "team.same_god_element_gte":
            counts = {}
            wanted = set(want["elements"])
            for unit in (ctx.get("units") or {}).values():
                element = str(unit.spec.get("element"))
                if (unit.team == ctx["team"] and counted_lineup_unit(unit) and element in wanted):
                    counts[element] = counts.get(element, 0) + 1
            if max(counts.values() or [0]) < want["value"]:
                return False
            continue
        if key == "team.god_elements_each_and_max_lte":
            counts = {}
            wanted = set(want["elements"])
            for unit in (ctx.get("units") or {}).values():
                element = str(unit.spec.get("element"))
                if (unit.team == ctx["team"] and counted_lineup_unit(unit) and element in wanted):
                    counts[element] = counts.get(element, 0) + 1
            if len(counts) != len(wanted) or max(counts.values() or [0]) > want["max"]:
                return False
            continue
        if key == "team.alive_god_element_kinds_gte":
            wanted = set(want["elements"])
            elements = {str(unit.spec.get("element")) for unit in (ctx.get("units") or {}).values()
                        if unit.team == ctx["team"] and unit.alive and counted_lineup_unit(unit)
                        and str(unit.spec.get("element")) in wanted}
            if len(elements) < want["value"]:
                return False
            continue
        if key == "enemy.any_status":
            units, statuses = ctx.get("units") or {}, ctx.get("statuses")
            if statuses is None or not any(unit.team != ctx["team"] and unit.alive
                                           and statuses.has(unit.uid, want)
                                           for unit in units.values()):
                return False
            continue
        if key == "enemy.same_row_all_dead":
            owner, dead_target, units = ctx.get("owner"), ctx.get("target"), ctx.get("units") or {}
            if (owner is None or dead_target is None or dead_target.team == owner.team
                    or dead_target.slot % 3 != owner.slot % 3 or dead_target.alive
                    or any(unit.team != owner.team and unit.alive
                           and unit.slot % 3 == owner.slot % 3 for unit in units.values())):
                return False
            continue
        if key == "owner.same_row_all_alive":
            # 「若自身同横排所有精灵都存活」（英雄技 306553 [裂空炎狱] 的 200% 强化分支）：
            # 己阵同横轴（slot % 3）里没有阵亡单位，且持有者自己存活。镜像 enemy.same_row_all_dead。
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None:
                return False
            all_alive = owner.alive and not any(
                unit.team == owner.team and unit.slot % 3 == owner.slot % 3 and not unit.alive
                for unit in units.values())
            if all_alive != want:
                return False
            continue
        if key == "enemy.no_action_count_gte":
            units, statuses = ctx.get("units") or {}, ctx.get("statuses")
            if statuses is None:
                return False
            count = sum(1 for unit in units.values() if unit.team != ctx["team"] and unit.alive
                        and any(is_no_action_status(status) for status in statuses.all(unit.uid)))
            if count < want:
                return False
            continue
        if key == "owner.front_adjacent_female":
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None:
                return False
            found = any(unit.team == owner.team and unit.slot % 3 == owner.slot % 3
                        and unit.slot // 3 == owner.slot // 3 - 1 and unit.spec.get("sex") == "女"
                        for unit in units.values())
            if found != want:
                return False
            continue
        if key == "owner.hp_full":
            owner = ctx.get("owner")
            if owner is None or (owner.alive and owner.hp >= owner.max_hp) != want:
                return False
            continue
        if key == "owner.is_servant":
            owner = ctx.get("owner")
            if owner is None:
                return False
            relation = (owner.spec.get("relation") or {}) if owner is not None else {}
            if (relation.get("kind") == "神使") != want:
                return False
            continue
        if key == "owner.element_target_alive":
            owner, engine = ctx.get("owner"), ctx.get("engine")
            sources = engine.input.get("sources", {}) if engine is not None else {}
            code = sources.get("formation_code") or {}
            rows = code.get("element_skills") or []
            found = False
            if owner is not None:
                found = any(row.get("caster_uid") == owner.uid
                            and row.get("target_uid") in (engine.units if engine is not None else {})
                            and engine.units[row["target_uid"]].alive for row in rows)
            if found != want:
                return False
            continue
        if key == "owner.first_action_battle":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None:
                return False
            if (counters.get((owner.uid, "本场出手次数"), 0) == 1) != want:
                return False
            continue
        if key == "owner.alive":
            owner = ctx.get("owner")
            if owner is None or bool(owner.alive) != want:
                return False
            continue
        if key == "owner.is_hero_granter":
            # 组装输入时给授予者写的 hero_granter_skill（见 inputs._add_hero_skill_effects）
            owner = ctx.get("owner")
            if owner is None or not (owner.spec or {}).get("hero_granter_skill"):
                return False
            continue
        if key == "owner.hp_gt":
            owner = ctx.get("owner")
            if owner is None or owner.hp <= want:
                return False
            continue
        if key == "team.job_count_cmp":
            units = ctx.get("units") or {}
            roster = [u for u in units.values()
                      if u.team == ctx.get("team") and counted_lineup_unit(u)]
            counts = {job: sum(1 for u in roster if base_job(u.spec.get("job")) == job)
                      for job in BASE_JOBS}
            left = sum(counts[job] for job in want["left"])
            right = (sum(counts[job] for job in want["right"])
                     if isinstance(want["right"], list) else want["right"])
            op = want["op"]
            ok = {"gte": left >= right, "lte": left <= right, "lt": left < right}[op]
            if not ok:
                return False
            continue
        if key == "owner.target_same_row":
            owner, target = ctx.get("owner"), ctx.get("target")
            same_row = owner is not None and target is not None and owner.slot % 3 == target.slot % 3
            if same_row != want:
                return False
            continue
        if key == "team.resource_between":
            engine = ctx.get("engine")
            if engine is None:
                return False
            resource = engine.resources.get(ctx["team"], {}).get(want["name"], {})
            value = resource.get("value", 0)
            if not want["min"] <= value <= want["max"]:
                return False
            continue
        if key == "enemy.resource_between":      # 敌阵（相对插件绑定阵营）阵营资源的数值区间
            engine, team = ctx.get("engine"), ctx.get("team")
            if engine is None or team is None:
                return False
            value = engine.resources.get(1 - team, {}).get(want["name"], {}).get("value", 0)
            if not want["min"] <= value <= want["max"]:
                return False
            continue
        if key == "owner.resist_power_gte":      # 当前剩余的抵抗之力（开战时即面板值）
            owner, engine = ctx.get("owner"), ctx.get("engine")
            if owner is None or engine is None or engine.powers.get((owner.uid, "抵抗之力"), 0) < want:
                return False
            continue
        if key == "owner.counter_eq":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None or counters.get((owner.uid, want["name"]), 0) != want["value"]:
                return False
            continue
        if key == "team.has_other_race":         # 「己阵使用了X」：开战阵容（含已死亡）里除自身外有指定精灵
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if not any(u.team == ctx["team"] and (owner is None or u.uid != owner.uid)
                       and _race_ids(u) & set(want) for u in units.values()):
                return False
            continue
        if key == "target.race_in":              # 事件目标的本体在指定精灵之列（含皮肤，按本体归一对齐）
            target = ctx.get("target")
            if target is None or not (_race_ids(target) & set(want)):
                return False
            continue
        if key == "owner.race_in":               # 持有者自己的本体在指定精灵之列
            owner = ctx.get("owner")
            if owner is None or not (_race_ids(owner) & set(want)):
                return False
            continue
        # ---- 2026-11-23 · 20261120 批次（规格 §3.4 C1–C5）----
        if key == "event.restraint_not_gt":
            # 「受到**非属性克制**的攻击后」（卡拉 7688 天命第 3 条）：只看克制系数是否 > 1，
            # 不看伤害是否被削（tier2 的「被克制 + [逆克制不减伤] 仍算非克制」）
            restraint = (ctx.get("event_hit") or {}).get("restraint")
            if restraint is None or restraint > want:
                return False
            continue
        if key == "owner.vigour_gte":
            # 「若消耗气势达到200，则强化至恢复200%」（龙尊 7666 超杀）：读出手开始时的气势。
            # 【推定】官方没有「消耗量」字段，按出手开始时气势 ≥ N 判定（P7）。
            before = _vigour_before(ctx)
            if before is None or before < want:
                return False
            continue
        if key == "owner.vigour_lt":
            # 同族的「否则」半边（原文「强化至」= 互斥分档）：出手开始气势 < N 才走这一档，
            # 与 owner.vigour_gte 读同一个来源，避免两条触发器在同一次超杀里都结算
            before = _vigour_before(ctx)
            if before is None or before >= want:
                return False
            continue
        if key == "team.psychic_count_gt_enemy":     # 己阵累计通灵次数 > 敌阵（[因果魔心]）
            engine = ctx.get("engine")
            team = ctx.get("team")
            if engine is None or team is None:
                return False
            if (engine.team_psychic_count(team) > engine.team_psychic_count(1 - team)) is not want:
                return False
            continue
        if key == "event.effective_target_count_gte":
            # 「出手目标里未被免疫/闪避/格挡的目标数」（[时渊之力]的「若目标触发了免疫、闪避或格挡则不计入」）
            count = ctx.get("event_effective_target_count")
            if count is None or count < want:
                return False
            continue
        if key == "team.row_element_count_gte":
            # 「己阵一横排使用的<神属性>精灵数量 ≥ N」（元素技 507688/507549）：
            # 按 axis 分组（"x" → slot % 3，"y" → slot // 3），任一组内当前属性 == element 的存活单位数 ≥ n 即成立。
            # B1/B2/B3 裁定前默认 axis = "x"（= slot % 3，与既有「横排」口径一致）。
            units = ctx.get("units") or {}
            axis = want.get("axis", "x")
            groups = {}
            for unit in units.values():
                if unit.team != ctx.get("team") or not unit.alive:
                    continue
                if str(unit.element) != str(want["element"]):
                    continue
                key_group = (unit.slot % 3) if axis == "x" else (unit.slot // 3)
                groups[key_group] = groups.get(key_group, 0) + 1
            rows = sorted(row for row, count in groups.items() if count >= want["n"])
            if not rows:
                return False
            # 2026-11-23（M3 · G1a/G1b）：官方原文是「则令**敌阵同横排**首位精灵…」，这里的「同横排」
            # 指**达标的那一横排**，不是施放者所在横排。把达标排写进 ctx，交给同一次事件里
            # 「敌阵同横排首位 / 末位 / 全体」选择器按它取人（见 _target_row_index）。
            # 多排同时达标时原文未写取值顺序 ⇒【推定·待验证】：优先含持有者（施放者）的那一排，
            # 否则取 x 索引最小的达标排。
            ctx["row_element_rows"] = {"axis": axis, "element": str(want["element"]),
                                       "rows": rows, "n": want["n"]}
            continue
        if key == "team.psychic_count_lte_enemy":    # 0 < 己阵累计通灵次数 ≤ 敌阵累计通灵次数
            engine = ctx.get("engine")
            team = ctx.get("team")
            if engine is None or team is None:
                return False
            mine, theirs = engine.team_psychic_count(team), engine.team_psychic_count(1 - team)
            if not 0 < mine <= theirs:
                return False
            continue
        if key == "owner.contract_race_in":      # 自身的契约精灵（召唤）是指定精灵之一；克隆体的虚拟契约也算（规格第二节 A1）
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            virtual = owner.spec.get("virtual_contract") if owner is not None else None
            if owner is None or not (
                    (virtual is not None and int(virtual) in set(want))
                    or any((u.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                           and u.spec["relation"].get("owner") == owner.uid and _race_ids(u) & set(want)
                           for u in units.values())):
                return False
            continue
        if key == "owner.counter_gte":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None or counters.get((owner.uid, want["name"]), 0) < want["value"]:
                return False
            continue
        if key == "owner.counter_lt":             # 计数小于给定值（点数有上限的「之力」用它判断能否再获得）
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None or counters.get((owner.uid, want["name"]), 0) >= want["value"]:
                return False
            continue
        if key == "owner.hp_shield_base_gte":     # 持有者存活且 生命 + 灵盾 ≥ 比例 × 基础生命上限（面板生命）
            owner, engine = ctx.get("owner"), ctx.get("engine")
            base = engine.known_base_hp(owner.uid) if owner is not None and engine is not None else None
            if owner is None or not owner.alive or base is None or owner.hp + owner.shield < want * base:
                return False
            continue
        if key == "owner.hp_shield_base_lt":
            owner, engine = ctx.get("owner"), ctx.get("engine")
            base = engine.known_base_hp(owner.uid) if owner is not None and engine is not None else None
            if owner is None or not owner.alive or base is None or owner.hp + owner.shield >= want * base:
                return False
            continue
        if key == "target.alive":                # 事件目标此刻是否存活（「攻击后，若目标存活」）
            target = ctx.get("target")
            if target is None or bool(target.alive) != want:
                return False
            continue
        if key == "owner.transformed":           # 持有者正处于「变身为契约精灵」的那次出手
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None:
                return False
            engine = ctx.get("engine")
            snapshot = (engine.action_transformed.get(owner.uid)
                        if engine is not None and hasattr(engine, "action_transformed") else None)
            if snapshot is None:
                # 没有出手上下文（大回合开始、开战等时机）：仍读实时状态。
                # 2026-12-03 Wave12-B1：直接对齐单一事实来源 status.TRANSFORMED_STATUSES ——
                # 旧写法只查 [变身契约] 与 [龙形态]，漏了 [圣剑形态]（7434）/ [圣盾形态]（7397），
                # 也没有 [变身]（MORPH_STATUS）。注意 engine.py:1803-1804 的出手开始快照**有意排除**
                # MORPH_STATUS（6248 潮汐之力会在 prepare_action 里解除它），那份不动；无出手上下文时
                # 按名单原样认全部 5 种形态。
                actual = any(statuses.has(owner.uid, name) for name in TRANSFORMED_STATUSES)
            else:
                # 有出手上下文：读出手开始时的快照（第 2 批 C），同一次出手里后挂上的[变身契约]不算
                actual = snapshot
            if actual != want:
                return False
            continue
        if key == "actor.transformed":           # 出手者本大回合（出手开始快照）或当前是否处于变身状态（7748 英雄技 307748 用）
            actor, statuses = ctx.get("actor"), ctx.get("statuses")
            if actor is None or statuses is None:
                return False
            engine = ctx.get("engine")
            snapshot = (engine.action_transformed.get(actor.uid)
                        if engine is not None and hasattr(engine, "action_transformed") else None)
            if snapshot is None:
                actual = any(statuses.has(actor.uid, name) for name in TRANSFORMED_STATUSES)
            else:
                actual = snapshot
            if actual != want:
                return False
            continue
        if key == "actor.first_element_ult_round":   # 行动者是该阵营本大回合第一个放超杀的同种神属性精灵
            actor, engine = ctx.get("actor"), ctx.get("engine")
            if actor is None or engine is None or ctx.get("kind") != "ultimate":
                return False
            element = actor.element
            if element not in GOD_ELEMENTS or engine.round_element_ults.get((actor.team, element), 0) != 1:
                return False
            continue
        if key == "actor.first_action_round":
            actor, counters = ctx.get("actor"), ctx.get("unit_counters")
            if actor is None or counters is None or counters.get((actor.uid, "本大回合出手次数"), 0) != 1:
                return False
            continue
        if key in ("actor.is_owner_or_servant", "actor.is_servant", "actor.is_owner_or_alien", "actor.is_alien"):
            actor, owner = ctx.get("actor"), ctx.get("owner")
            if actor is None or owner is None:
                return False
            relation = actor.spec.get("relation") or {}
            servant = relation == {"kind": "神使", "owner": owner.uid}
            alien = relation.get("kind") == "异灵" and relation.get("owner") == owner.uid
            if key == "actor.is_servant":
                if servant != want:
                    return False
            elif key == "actor.is_alien":
                if alien != want:
                    return False
            elif key == "actor.is_owner_or_servant":
                if not (servant or actor.uid == owner.uid):
                    return False
            elif not (alien or actor.uid == owner.uid):
                return False
            continue
        if key == "event.multiplier_gte":
            multiplier = (ctx.get("event_hit") or {}).get("multiplier")
            if multiplier is None or multiplier < want:
                return False
            continue
        if key == "event.multiplier_lt":
            multiplier = (ctx.get("event_hit") or {}).get("multiplier")
            if multiplier is None or not multiplier < want:
                return False
            continue
        if key in ("target.restrained", "target.not_restrained", "owner_vs_actor.restrained",
                   "owner_vs_actor.not_restrained"):
            actor, target, engine = ctx.get("actor"), ctx.get("target"), ctx.get("engine")
            if key.startswith("owner_vs_actor."):
                actor, target = ctx.get("owner"), actor
            if actor is None or target is None or engine is None:
                return False
            restrained = engine.restraint_coef(actor, target, report=False, raw=True) > 1
            if restrained != key.endswith(".restrained"):
                return False
            continue
        if key == "owner.actions_round_gte":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None:
                return False
            if isinstance(want, dict) and "skills" in want:  # 只数本大回合用指定技能的出手
                done = sum(counters.get((owner.uid, ROUND_SKILL_COUNTER % sid), 0) for sid in want["skills"])
                if done < want["gte"]:
                    return False
            elif isinstance(want, dict):
                kind = want["skill_kind"]
                total = counters.get((owner.uid, "本大回合出手次数"), 0)
                ultimates = counters.get((owner.uid, "本大回合超杀次数"), 0)
                done = total if kind == "all" else (ultimates if kind == "ultimate" else total - ultimates)
                if (kind != "ultimate" and ctx.get("timing") == "出手前"
                        and ctx.get("actor") is owner
                        and (kind == "all" or ctx.get("kind") == "normal")):
                    done += 1
                if done < want["gte"]:
                    return False
            elif counters.get((owner.uid, "本大回合出手次数"), 0) < want:
                return False
            continue
        if key == "owner.actions_round_eq":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None:
                return False
            if isinstance(want, dict):
                expected = want["eq"]
                if "skills" in want:
                    done = sum(counters.get((owner.uid, ROUND_SKILL_COUNTER % sid), 0)
                               for sid in want["skills"])
                    if (ctx.get("timing") == "出手前" and ctx.get("actor") is owner
                            and ctx.get("skill_id") in want["skills"]):
                        done += 1
                else:
                    kind = want["skill_kind"]
                    if kind == "ultimate":
                        done = counters.get((owner.uid, "本大回合超杀次数"), 0)
                    else:
                        done = (counters.get((owner.uid, "本大回合出手次数"), 0)
                                - counters.get((owner.uid, "本大回合超杀次数"), 0))
                        if (ctx.get("timing") == "出手前" and ctx.get("actor") is owner
                                and ctx.get("kind") == "normal"):
                            done += 1
            else:
                expected = want
                done = counters.get((owner.uid, "本大回合出手次数"), 0)
                if ctx.get("timing") == "出手前" and ctx.get("actor") is owner:
                    done += 1
            if done != expected:
                return False
            continue
        if key == "owner.psychic_nth":           # 本队第几次通灵；本次「通灵」时机里已包含本次
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            nth = counters.get((owner.uid, "通灵次数"), 0) if owner is not None and counters else 0
            if isinstance(want, dict):
                if "eq" in want:
                    if nth != want["eq"]:
                        return False
                elif nth < want["gte"]:
                    return False
            elif nth < want:
                return False
            continue
        if key == "event.team_turns_mod":
            engine, event_team = ctx.get("engine"), ctx.get("event_team")
            if engine is None or event_team is None:
                return False
            if engine.team_turns.get(event_team, 0) % want != 0:
                return False
            continue
        if key == "event.team_turns_in":
            engine, event_team = ctx.get("engine"), ctx.get("event_team")
            if engine is None or event_team is None:
                return False
            nth = engine.round_team_turns.get(event_team, 0)
            if nth not in set(want):
                return False
            continue
        if key == "event.team_turns_lte":         # 该阵营整场累计的完整回合数 ≤ N（「前N个完整回合内生效」）
            engine, event_team = ctx.get("engine"), ctx.get("event_team")
            if engine is None or event_team is None:
                return False
            if engine.team_turns.get(event_team, 0) > want:
                return False
            continue
        if key == "event.psychic_consumed_gte":
            consumed = ctx.get("psychic_consumed")
            if consumed is None or consumed < want:
                return False
            continue
        if key == "team.tagged_status_all":
            units, statuses = ctx.get("units") or {}, ctx.get("statuses")
            tagged = [unit for unit in units.values()
                      if unit.team == ctx.get("team") and want["tag"] in unit.tags]
            if not tagged or statuses is None or any(
                    not statuses.has(unit.uid, want["status"]) for unit in tagged):
                return False
            continue
        if key == "event.vigour_before_gte":
            engine = ctx.get("engine")
            if engine is None or engine.current_vigour_before is None or engine.current_vigour_before < want:
                return False
            continue
        if key == "owner.psychic_total_gte":
            owner, total = ctx.get("owner"), ctx.get("psychic_total")
            if owner is None or total is None:
                return False
            if isinstance(total, dict):
                total = total.get(owner.team, 0)
            if total < want:
                return False
            continue
        if key == "scene.pvp":
            if bool((ctx.get("scene") or {}).get("pvp", False)) != want:
                return False
            continue
        if key == "owner.crit_rate_gte":
            owner = ctx.get("owner")
            if owner is None or (owner.panel.get("暴击率") or 0) < want:
                return False
            continue
        if key == "owner.base_crit_gte":
            owner = ctx.get("owner")
            if owner is None or (owner.panel.get("暴击率") or 0) < want:
                return False
            continue
        if key == "owner.hp_rate_gte":
            owner = ctx.get("owner")
            if owner is None or not owner.alive or owner.max_hp <= 0 or owner.hp / float(owner.max_hp) < want:
                return False
            continue
        if key == "owner.hp_rate_lt":
            owner = ctx.get("owner")
            if owner is None or not owner.alive or owner.max_hp <= 0 or owner.hp / float(owner.max_hp) >= want:
                return False
            continue
        if key in ("event.distinct_index_eq", "event.distinct_index_gte"):
            # 「在攻击第N位目标前」：本次出手已进入结算的不同目标序号（含当前这个）
            index = ctx.get("event_distinct_index")
            if index is None or (index != want if key.endswith("_eq") else index < want):
                return False
            continue
        if key == "team.status_all_dead":
            # 「己阵所有带有[X]的精灵都死亡」：持有过该状态的己阵单位（发放时记录）全部死亡，且至少 1 位
            engine, statuses = ctx.get("engine"), ctx.get("statuses")
            holders = getattr(engine, "status_holders", {}).get(ctx["team"], {}).get(want) if engine else None
            if not holders:
                return False
            if any(engine.units[uid].alive for uid in holders if uid in engine.units):
                return False
            continue
        if key == "team.resource_gte":
            engine = ctx.get("engine")
            team = ctx["team"]
            value = 0
            if engine is not None:
                value = engine.resources.get(team, {}).get(want["name"], {}).get("value", 0)
            if value < want["value"]:
                return False
            continue
        if key == "enemy.same_slot_alive":
            # 「敌阵与自身同站位的精灵存活」：按格子编号（slot）相同判断
            owner, units = ctx.get("owner"), ctx.get("units")
            alive = bool(owner is not None and units is not None and any(
                unit.alive and unit.team != owner.team and unit.slot == owner.slot
                for unit in units.values()))
            if alive != want:
                return False
            continue
        if key == "enemy.no_action_count_lte":
            units = ctx.get("units")
            statuses = ctx.get("statuses")
            count = 0
            if units is not None and statuses is not None:
                for unit in units.values():
                    if not unit.alive or unit.team == ctx["team"]:
                        continue
                    if any(is_no_action_status(status) for status in statuses.all(unit.uid)):
                        count += 1
            if count > want:
                return False
            continue
        if key == "owner.status_charges_lte":
            # 「自身[X]次数耗尽」：没有该状态或状态没有次数时按 0 计（用完了就没了）
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None:
                return False
            status = statuses.get(owner.uid, want["name"])
            charges = 0 if status is None or status.charges is None else status.charges
            if charges > want["value"]:
                return False
            continue
        if key == "scene.elite_hunt":
            scene = ctx.get("scene") or {}
            if bool(scene.get("elite_hunt")) != want:
                return False
            continue
        if key == "owner.element_in":
            owner = ctx.get("owner")
            if owner is None or str(owner.element) not in want:
                return False
            continue
        if key == "actor.element_in":
            actor = ctx.get("actor")
            if actor is None or str(actor.element) not in want:
                return False
            continue
        if key == "target.element_in":
            target = ctx.get("target")
            if target is None or str(target.element) not in want:
                return False
            continue
        if key in ("owner.team_no_status", "owner.team_has_status"):
            # 「己阵没有拥有[集中]的存活精灵」/「拥有[X]的存活精灵都死亡」这类整队状态条件；
            # [集中]写成[集中·全体]/[集中·横向]/[集中·纵向]，因此按名称前缀匹配
            owner, units, statuses = ctx.get("owner"), ctx.get("units"), ctx.get("statuses")
            if owner is None or units is None or statuses is None:
                return False
            found = any(unit.team == owner.team and unit.alive and any(
                status.name == want or status.name.startswith(want + "·")
                for status in statuses.all(unit.uid)) for unit in units.values())
            if found == (key == "owner.team_no_status"):
                return False
            continue
        if key == "target.hp_rate_gte_owner":
            # 「自身当前生命值大于等于50%」（泽非尔 7155 超杀，受击方视角改成 target）
            target = ctx.get("target")
            if target is None or not target.alive or target.max_hp <= 0 \
                    or target.hp / float(target.max_hp) < want:
                return False
            continue
        if key == "any_race_alive":
            # 「若灵初风神存活」（泽非尔 7155 天命）：场上任意存活单位是该本体
            units = ctx.get("units") or {}
            if not any(unit.alive and (_race_ids(unit) & set(want)) for unit in units.values()):
                return False
            continue
        if key in ("enemy.race_alive", "enemy.race_not_alive"):
            # 「若敌阵修诺存活」（[光影轮回之门]）：只检查**敌阵**（team != ctx["team"]）是否存在该本体存活单位，
            # 镜像战里己方修诺存活不会误判成「敌阵修诺存活」。
            units = ctx.get("units") or {}
            team = ctx.get("team")
            wanted = set(want)
            alive = any(unit.alive and unit.team != team and (_race_ids(unit) & wanted)
                        for unit in units.values())
            if (key == "enemy.race_alive") != alive:
                return False
            continue
        if key == "owner.row_speed_gt_enemy":
            # 「己阵同横排存活精灵的速度之和大于敌阵同横排存活精灵的速度之和」（噩礼丝 7228 天命）：
            # 2026-12-02 Wave6：原文「精灵」按「己阵使用…精灵」同一口径计数（含契约/召唤，
            # 排除神使/克隆/异灵/天觉），缺速度按 0 计
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None:
                return False
            mine = sum(u.speed or 0 for u in units.values() if u.team == owner.team and u.alive
                       and counted_lineup_unit(u)
                       and u.slot % 3 == owner.slot % 3)
            theirs = sum(u.speed or 0 for u in units.values() if u.team != owner.team and u.alive
                         and counted_lineup_unit(u)
                         and u.slot % 3 == owner.slot % 3)
            if (mine > theirs) != want:
                return False
            continue
        if key == "enemy.same_row_status":
            # 「敌阵同横排存在拥有[X]的精灵」（死令 7569 天命）：与持有者同横排的敌方存活单位里有该状态
            owner, units, statuses = ctx.get("owner"), ctx.get("units"), ctx.get("statuses")
            if owner is None or units is None or statuses is None:
                return False
            found = any(unit.team != owner.team and unit.alive and unit.slot % 3 == owner.slot % 3
                        and statuses.has(unit.uid, want) for unit in units.values())
            if not found:
                return False
            continue
        if key in ("actor.pending_action", "target.pending_action"):
            # 「本大回合尚未出手」：事件单位（行动者/事件目标）仍留在自己阵营的常规出手队列里
            # （[奇迹天穹]用 target：受击的己阵精灵本大回合还没出过手）
            who, engine = ctx.get(key.split(".")[0]), ctx.get("engine")
            if who is None or engine is None:
                return False
            pending = who.uid in list(getattr(engine.queue, "queues", {}).get(who.team, ()))
            if pending != want:
                return False
            continue
        if key in ("owner.same_row_dead", "owner.same_column_dead"):
            # 刚死亡的单位是否与持有者同横排（slot % 3）或同纵列（slot // 3）
            owner, dead = ctx.get("owner"), ctx.get("target")
            if owner is None or dead is None or dead.uid == owner.uid:
                return False
            same = (dead.slot % 3 == owner.slot % 3 if key == "owner.same_row_dead"
                    else dead.slot // 3 == owner.slot // 3)
            if same != want:
                return False
            continue
        if key == "owner.jobs_in":
            # 图鉴职业编号（composite 编号里任一段命中即算；神召唤师 26/36、超级英雄 29/39）
            owner = ctx.get("owner")
            if owner is None or not has_job_code(owner.spec.get("job"), set(want)):
                return False
            continue
        if key in ("team.race_in", "team.no_race_in"):
            # 「己阵使用灵初战神」（[免疫]词条强化）：上阵单位（含契约）里有指定本体的单位，
            # 或没有；team 取插件绑定阵营，race_in 按本体归一对齐（race_id 或 base_race_id 命中即算）
            units = ctx.get("units") or {}
            used = any(u.team == ctx["team"] and _race_ids(u) & set(want) for u in units.values())
            if used != (key == "team.race_in"):
                return False
            continue
        if key == "skill.miracle":               # 奇迹连打当前段的奇迹名（引擎在段执行时写入 ctx）
            if ctx.get("miracle") != want:
                return False
            continue
        if key in ("miracle.extra_eq", "miracle.extra_gte"):   # 当前段的额外效果次数 c（见 miracle.extra_count）
            extra = ctx.get("miracle_extra") or 0
            if (extra != want) if key == "miracle.extra_eq" else (extra < want):
                return False
            continue
        if key == "miracle.active":              # 当前出手是否在奇迹连打的某一段里（普通出手为 false）
            if (ctx.get("miracle") is not None) != want:
                return False
            continue
        if key == "owner.in_psychic_form":       # 持有者已化身为通灵形态（官方「化身为通灵形态」）
            # 权威标记由 Engine.change_race 的 source == "通灵形态" 登记（psychic_runtime 首次通灵时写），
            # 与形态切换完全同步；重放的「身份安全同步」不登记（那只是观察值，不代表机制已执行）。
            owner, engine = ctx.get("owner"), ctx.get("engine")
            if owner is None or engine is None:
                return False
            actual = bool(getattr(engine, "psychic_formificates", lambda uid: False)(owner.uid))
            if actual != want:
                return False
            continue
        if key == "owner.morphed":               # 持有者正处于「变身为某单位」（技能换成来源单位的）
            # F 系列 S2（2026-10-21）：[变身契约]（极 7532 变身为契约精灵）同样属于「变身状态」。
            # 证据 f4-c #8/#18/#30：极变身为契约 6658 后用 206658 出手，6658 超杀触发器里
            # 「无法被变身精灵使用」的效果没有触发（没有变身为白板、没有气势 +100 / [连携]），
            # 而 6658 天命「自身处于变身状态时」的属性跟随照常生效。只有 6658 插件用这个条件。
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None:
                return False
            morphed = (statuses.has(owner.uid, MORPH_STATUS)
                       or statuses.has(owner.uid, TRANSFORM_STATUS))
            if morphed != want:
                return False
            continue
        if key in ("actor.relation_kind_not", "owner.relation_kind_not"):
            # 行动者/持有者**自己**不是指定关联类型的单位（异灵不触发己阵出手的[异灵超杀]、
            # 克隆体不再放分身防递归）。2026-12-03 Wave12：want 兼容单字符串或关联类型列表，
            # 单字符串时与原实现（kind == want 即失败）逐字等价。
            who = ctx.get("actor") if key == "actor.relation_kind_not" else ctx.get("owner")
            if who is None or _relation_kind_matches(who, want):
                return False
            continue
        if key == "owner.relation_kind":        # 持有者**自己**是指定关联类型的单位（[凛冬灵力]的天觉契约兽分档）
            owner = ctx.get("owner")
            if owner is None or not _relation_kind_matches(owner, want):
                return False
            continue
        if key == "owner.contracts_hp_full":
            # 「自身与自身的契约精灵都满血」（[断恶之刃]）：属于 owner 的契约/召唤单位
            # （CONTRACT_KINDS：契约、召唤、天觉契约）**至少 1 只**且全部存活满血。
            # owner 自己是否满血由 owner.hp_full 单独判定，这里只看契约那一半。
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            contracts = [unit for unit in members
                         if (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                         and unit.spec["relation"].get("owner") == owner.uid]
            all_full = bool(contracts) and all(
                unit.alive and unit.hp >= unit.max_hp for unit in contracts)
            if all_full != want:
                return False
            continue
        if key == "owner.top_power_same_race":   # 持有者是己阵同种族单位中极限战斗力最高的一位（同值取先上阵者）
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None:
                return False
            # 伴生单位（克隆、异灵、天觉契约）不参与比较：克隆体带着被克隆者的 power_max 与面板，
            # 算进来会把本体判成「不是最高」，于是克隆体再克隆一次、占掉天觉要用的空位（第 1 批 T2）。
            peers = [u for u in units.values() if u.team == owner.team and u.alive
                     and _race_ids(u) & _race_ids(owner)
                     and (u.spec.get("relation") or {}).get("kind") not in COMPANION_RELATION_KINDS]
            top = min(peers, key=lambda u: (-(u.spec.get("power_max") or 0), u.slot, u.uid), default=owner)
            if (top is owner) != want:
                return False
            continue
        if key in ("enemy.row_block_power_max_gte", "enemy.row_block_power_max_lt"):
            # 敌阵与持有者同横排的存活单位中，[格挡之力]最多的一位的数值（没有这样的单位时为 0）
            owner, units, counters = ctx.get("owner"), ctx.get("units") or {}, ctx.get("unit_counters") or {}
            if owner is None:
                return False
            values = [counters.get((u.uid, "格挡之力"), 0) for u in units.values()
                      if u.team != owner.team and u.alive and u.slot % 3 == owner.slot % 3]
            most = max(values, default=0)
            ok = most >= want if key.endswith("_gte") else most < want
            if not ok:
                return False
            continue
        if key == "team.dead_tagged_full_vigour_gte":
            # 己阵已死亡且气势满（≥100）、带指定标签的单位数量不少于 value（[炽煌不熄]的触发条件）
            units, team = ctx.get("units") or {}, ctx.get("team")
            if team is None:
                return False
            count = sum(1 for u in units.values() if u.team == team and not u.alive
                        and u.vigour >= 100 and want["tag"] in u.tags)
            if count < want["value"]:
                return False
            continue
        if key == "target.attacked_round_gte":
            # 「攻击目标在完整回合内受到攻击次数大于等于N次」（[生灵赐福]）：引擎按单位记录、每个大回合开始清零
            target, counters = ctx.get("target"), ctx.get("unit_counters")
            if target is None or counters is None or counters.get(
                    (target.uid, ROUND_ATTACKED_COUNTER), 0) < want:
                return False
            continue
        if key == "owner.same_element_race":
            # 效果来源的持有者与场景里指定本体的单位神属性相同（[圣火助力]）；比较当前属性（战斗中可改）
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            element = str(owner.element) if owner is not None else None
            if owner is None or element not in GOD_ELEMENTS or not any(
                    _race_ids(unit) & set(want) and str(unit.element) == element
                    for unit in units.values()):
                return False
            continue
        if key == "actor.same_element_race":
            # 「若自身神属性与灵初力量相同」（[圣火助力]）：事件行动者与指定本体的单位同神属性
            actor, units = ctx.get("actor"), ctx.get("units") or {}
            element = str(actor.element) if actor is not None else None
            if actor is None or element not in GOD_ELEMENTS or not any(
                    _race_ids(unit) & set(want) and str(unit.element) == element
                    for unit in units.values()):
                return False
            continue
        if key in ("both_sides.row_element_kinds_gte", "both_sides.row_god_element_kinds_gte"):
            # 「所在横排双方使用的所有精灵属性（或神属性）种类大于等于N种」：持有者所在横排（slot % 3）
            # 里双方「使用」的精灵（含契约/召唤，排除神使/克隆/异灵/天觉），属性种类去重计数；
            # 神属性只数 GOD_ELEMENTS 里的
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None:
                return False
            god_only = key == "both_sides.row_god_element_kinds_gte"
            kinds = set()
            for unit in units.values():
                if unit.slot % 3 != owner.slot % 3 or not counted_lineup_unit(unit):
                    continue
                element = str(unit.element)
                if element and (not god_only or element in GOD_ELEMENTS):
                    kinds.add(element)
            if len(kinds) < want:
                return False
            continue
        if key == "owner.slot_in":
            owner = ctx.get("owner")
            if owner is None or owner.slot not in want:
                return False
            continue
        if key == "owner.slot_not_in":          # 「若自身在第N纵列，则…，否则…」的反面条件
            owner = ctx.get("owner")
            if owner is None or owner.slot in want:
                return False
            continue
        if key == "owner.team_sex_count_gte":
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None or units is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            # 「己阵使用女性精灵≥N」：与英雄技开战条件同一口径（含契约/召唤，排除神使/克隆/异灵/天觉）
            teammates = [unit for unit in members
                         if unit.team == owner.team and counted_lineup_unit(unit)]
            for unit in teammates:
                spec = getattr(unit, "spec", None)
                if not isinstance(spec, dict) or "sex" not in spec:
                    if report_unsupported is not None:
                        report_unsupported("owner.team_sex_count_gte", unit, "单位缺少性别数据，无法统计队伍性别数量")
                    return False
            # 按开战输入阵容统计，包含已阵亡单位（阵亡不影响「使用」口径）。
            count = sum(1 for unit in teammates if unit.spec.get("sex") == want["sex"])
            if count < want["count"]:
                return False
            continue
        if key == "enemy.same_row_count_gte":
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None or units is None:
                return False
            count = sum(1 for unit in units.values() if unit.alive and unit.team != owner.team
                        and unit.slot % 3 == owner.slot % 3)   # 横排 = slot % 3（格子编号 (2-c)*3+r）
            if count < want:
                return False
            continue
        if key == "event.damage_positive":
            if (ctx.get("event_damage") or 0) <= 0:
                return False
            continue
        if key == "skill.id":
            if ctx.get("skill_id") != want:
                return False
            continue
        if key == "round.gte":
            if ctx.get("round", 0) < want:
                return False
            continue
        if key == "round.lte":
            if ctx.get("round", 0) > want:
                return False
            continue
        if key == "skill.kind":                  # 当前（最近一次）出手的技能类别
            if ctx.get("kind") != want:
                return False
            continue
        if key == "actor.hp_full":               # 自身生命等于生命上限（满血时类效果）
            who = ctx.get("actor") or ctx.get("owner")
            if who is None or want != (who.alive and who.hp >= who.max_hp):
                return False
            continue
        if key in ("target.base_job_in", "target.base_job_not_in", "actor.base_job_in"):
            target = ctx.get("actor") if key == "actor.base_job_in" else ctx.get("target")
            job = base_job(target.spec.get("job")) if target is not None else None
            if job is None:
                if report_unsupported is not None:
                    condition = "actor.base_job_in" if key == "actor.base_job_in" else "target.base_job"
                    subject = "事件行动者" if key == "actor.base_job_in" else "事件目标"
                    report_unsupported(condition, target, "%s的基础职业无法识别" % subject)
                return False
            if (job in want) != (key != "target.base_job_not_in"):
                return False
            continue
        if key in ("owner.status", "owner.no_status", "target.status", "actor.status"):
            who = ctx.get(key.split(".", 1)[0])
            statuses = ctx.get("statuses")
            if who is None or statuses is None:
                return False
            has_status = statuses.has(who.uid, want)
            if (key == "owner.no_status" and has_status) or (key != "owner.no_status" and not has_status):
                return False
            continue
        if key == "owner.status_unshared":       # 有该状态，且不是全阵共享次数池发放的那份
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or not any(
                    status.shared_key is None for status in statuses.get_all(owner.uid, want)):
                return False
            continue
        if key == "owner.team_sex_count_lte":    # 己阵上阵单位中该性别数量小于等于 count
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None or units is None:
                return False
            count = sum(1 for unit in units.values() if unit.team == owner.team
                        and counted_lineup_unit(unit)
                        and unit.spec.get("sex") == want["sex"])
            if count > want["count"]:
                return False
            continue
        if key == "owner.team_same_element_count_gte":   # 己阵与持有者同神属性的其他上阵单位数
            owner, units = ctx.get("owner"), ctx.get("units")
            element = str(owner.spec.get("element")) if owner is not None else None
            if owner is None or units is None:
                return False
            count = sum(1 for unit in units.values() if unit.team == owner.team and unit.uid != owner.uid
                        and counted_lineup_unit(unit)
                        and str(unit.spec.get("element")) == element)
            if count < want:
                return False
            continue
        if key == "team.actions_gte":            # 己阵整场累计出手次数（含额外出手）
            engine = ctx.get("engine")
            if engine is None or engine.team_action_count(ctx["team"]) < want:
                return False
            continue
        if key == "target.status_in":
            target, statuses = ctx.get("target"), ctx.get("statuses")
            if target is None or statuses is None or not any(
                    statuses.has(target.uid, name) for name in want):
                return False
            continue
        if key == "target.status_tags":
            target, statuses = ctx.get("target"), ctx.get("statuses")
            if target is None or statuses is None or not any(
                    set(want) <= status.tags for status in statuses.all(target.uid)):
                return False
            continue
        if key == "owner.status_stacks_gte":
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or statuses.stacks(owner.uid, want["name"]) < want["stacks"]:
                return False
            continue
        if key == "owner.status_duration_left":
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or not any(
                    status.name == want["name"] and status.duration is not None
                    and status.duration.get("unit") == want["unit"]
                    and status.duration.get("left") == want["left"]
                    for status in statuses.all(owner.uid)):
                return False
            continue
        if key == "owner.has_contract":
            owner = ctx.get("owner")
            units = ctx.get("units")
            if owner is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            if not members or all(unit.spec.get("relation") is None for unit in members):
                if report_unsupported is not None:
                    report_unsupported("owner.has_contract", None, "缺少单位关系数据，无法判断契约精灵")
                return False
            has_contract = owner.alive and any(
                unit.alive and (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                and unit.spec["relation"].get("owner") == owner.uid for unit in members)
            if has_contract != want:
                return False
            continue
        if key == "owner.has_contract_or_dead":
            # 「包含死亡精灵」的契约条件：死亡的契约精灵也算（夏因 6561 每 4 个己阵完整回合复活契约）
            owner = ctx.get("owner")
            units = ctx.get("units")
            if owner is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            if not members or all(unit.spec.get("relation") is None for unit in members):
                if report_unsupported is not None:
                    report_unsupported("owner.has_contract_or_dead", None, "缺少单位关系数据，无法判断契约精灵")
                return False
            has_contract = owner.alive and any(
                (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                and unit.spec["relation"].get("owner") == owner.uid for unit in members)
            if has_contract != want:
                return False
            continue
        if key == "contract.transformed":
            # 2026-12-04：7740 超杀「若自身的契约精灵处于变身状态，则令其获得1次[回气储备]」。
            # 只读：持有者存在**存活**的契约/召唤单位（CONTRACT_KINDS，含天觉契约），且其中至少
            # 1 位处于变身状态（名单统一取 status.TRANSFORMED_STATUSES）。没有契约单位时恒为 False，
            # 与 owner.has_contract 的「存活」口径一致；阵亡的契约精灵不可能处于变身状态。
            owner, units, statuses = ctx.get("owner"), ctx.get("units"), ctx.get("statuses")
            if owner is None or units is None or statuses is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            contracts = [unit for unit in members if unit.alive
                         and (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                         and unit.spec["relation"].get("owner") == owner.uid]
            actual = any(statuses.has(unit.uid, name) for unit in contracts
                         for name in TRANSFORMED_STATUSES)
            if actual != want:
                return False
            continue
        if key in ("actor.sex", "target.sex", "owner.sex"):
            unit = ctx.get(key.split(".", 1)[0])
            if unit is None:
                return False
            spec = getattr(unit, "spec", None)
            if not isinstance(spec, dict) or "sex" not in spec:
                if report_unsupported is not None:
                    report_unsupported(key, unit, "单位缺少性别数据，无法判断性别条件")
                return False
            if spec.get("sex") != want:
                return False
            continue
        who, attr = key.split(".")
        if who == "event":
            team = ctx.get("event_team")
            if team is None or side_of(team, ctx["team"]) != want:
                return False
            continue
        if key == "owner.not_tag":
            owner = ctx.get("owner")
            if owner is None or want in owner.tags:
                return False
            continue
        unit = ctx.get(who)
        if unit is None:
            return False
        if attr == "side" and side_of(unit.team, ctx["team"]) != want:
            return False
        if attr == "tag" and want not in unit.tags:
            return False
        if attr == "is_owner":
            owner = ctx.get("owner")
            if (owner is not None and unit.uid == owner.uid) != want:
                return False
    return True


def _power_value(unit):
    """单位的极限战斗力；缺失或非数值（bool 也不算）时返回 None。"""
    value = unit.spec.get("power_max")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


def _report_power_missing(ctx):
    """按极限战斗力选目标、候选全部缺 power_max 时统一提示一次（第 2 批 F3）。

    去重与消息文本由 Engine.report_power_fallback 负责：同一场同一条只写一次；选人结果不变
    （缺战力数据时按原有规则/按 0 计，等价于按格子顺序）。
    """
    engine = ctx.get("engine") if isinstance(ctx, dict) else None
    if engine is None:
        return
    engine.report_power_fallback(POWER_MAX_FALLBACK_HINT)


def _report_power_whiteboard(ctx):
    """按白板固定值比较极限战斗力时提示一次（E 系列 F，2026-10-21；同一场同一条只写一次）。"""
    engine = ctx.get("engine") if isinstance(ctx, dict) else None
    if engine is None:
        return
    engine.report_power_fallback(POWER_MAX_WHITEBOARD_HINT)


def _whiteboard_power_order(pool, highest, ctx=None):
    """E 系列 F（2026-10-21）：部分候选缺极限战斗力、且存在「已知战力 ≤ 白板固定值」的单位时的排序。

    缺战力的真实精灵视为高于白板级已知战力（用「白板固定值 + 1」参与排序，同一档内按格子顺序）；
    已知战力高于白板固定值的单位仍按真实值比较。不满足「部分缺战力 + 存在白板级已知战力」时返回
    None，调用方保持原有口径（以免改变既有回归）。
    """
    missing = [u for u in pool if _power_value(u) is None]
    whiteboard = [u for u in pool if _power_value(u) is not None
                  and _power_value(u) <= WHITEBOARD_POWER_MAX]
    if not missing or not whiteboard:
        return None
    if ctx is not None:
        _report_power_whiteboard(ctx)

    def effective(unit):
        value = _power_value(unit)
        return WHITEBOARD_POWER_MAX + 1 if value is None else value

    return sorted(pool, key=lambda u: ((-effective(u) if highest else effective(u)), u.slot, u.uid))


def _element_codes_from_text(text):
    """「神草神水神火神无极」→ ["21", "22", "23", "27"]；含认不出的属性名时返回 None。"""
    codes, rest = [], text or ""
    names = sorted(ELEMENT_CODES, key=len, reverse=True)
    while rest:
        for name in names:
            if rest.startswith(name):
                codes.append(ELEMENT_CODES[name])
                rest = rest[len(name):]
                break
        else:
            return None
    return codes


def granted_status_of(trigger):
    """触发器「加状态」积木发放的状态名；一个触发器发多种状态时返回 None（无法判定给谁用）。

    随机选人按战报同步时要知道这次抽人是给哪个状态用的（见 `_random_pick`）。触发器的 do 里
    只有一个「加状态」名字时才认，其余情况照旧走引擎随机数。
    """
    names = set()
    for effect in trigger.get("do") or ():
        if isinstance(effect, dict) and effect.get("effect") == "加状态":
            name = effect.get("name")
            if isinstance(name, str) and name:
                names.add(name)
    return names.pop() if len(names) == 1 else None


def _report_random_sync_mismatch(ctx, status, reported, pool):
    """重放随机选人按战报同步时对不上的情况：记一条中文诊断，不抛错（选人结果仍取交集）。"""
    engine = ctx.get("engine") if isinstance(ctx, dict) else None
    if engine is None:
        return
    notes = getattr(engine, "report_status_sync_notes", None)
    if notes is None:
        return
    notes.append(
        "第 %s 条记录：[%s]战报显示 %d 位获得（%s），候选 %d 位（%s），按交集选人"
        % (getattr(engine, "report_status_record", None), status, len(reported),
           "、".join(reported) or "无", len(pool), "、".join(u.uid for u in pool) or "无"))


def _random_pick(ctx, candidates, count, status=None):
    """从候选里等概率、无放回抽 count 位（2026-10-27 随机选人统一口径）。

    三件事：
    1. 排除异灵：异灵不会被选为攻击目标（Engine._attackable），实测也不会被随机选人选中
       （big-1d-ares 30 次超杀 207616，同为神水的秩序异灵 6856 一次都没被选中）；克隆体、神使、
       天觉契约不排除。对其他随机选择器是推定，见 RULE_STATUS「随机选人」。
    2. 候选先按 (格子, uid) 排序再抽，同种子可复现。
    3. 重放按战报同步：status 在 status.REPORT_BUFF_IDS 里、且引擎挂上了战报获得者
       （engine.report_status_gains）时，直接返回「战报获得者 ∩ 候选」，不消耗引擎随机数，
       免得挪动后面随机增伤等随机序列。对不上时只取交集并记诊断，不抛错。

    status 省略时取 ctx["granted_status"]（引擎按触发器的「加状态」积木写进去）。
    """
    if status is None and isinstance(ctx, dict):
        status = ctx.get("granted_status")
    engine = ctx.get("engine") if isinstance(ctx, dict) else None
    pool = sorted((u for u in candidates if u is not None
                   and (u.spec.get("relation") or {}).get("kind") != "异灵"),
                  key=lambda u: (u.slot, u.uid))
    gains = getattr(engine, "report_status_gains", None) if engine is not None else None
    buff_id = REPORT_BUFF_IDS.get(status) if isinstance(status, str) else None
    reported = list(gains.get(buff_id) or ()) if buff_id is not None and gains is not None else []
    if reported:
        # 战报人数少于 N 是正常的：抽中的人早已持有该状态时没有「出现」显示（如阵亡后用不掉的克隆体）。
        # 只有战报获得者不在候选里才记诊断
        picked = [u for u in pool if u.uid in reported]
        if len(picked) != len(reported):
            _report_random_sync_mismatch(ctx, status, reported, pool)
        return picked
    # 本条记录战报里没有这个 buffId 的获得显示：可能是同名状态在别的精灵身上用另一个 buffId
    # （[神运]苍鹰掠空·阿瑞斯 5972 的连携储备显示为 31447，new-10-13-jlsy-1 #24），也可能两位都已持有。
    # 这时不能判成「没人获得」，照旧用引擎随机数
    if engine is None:
        return []
    return engine.judge.rng.sample(pool, min(count, len(pool)))


def _filter_picked(picked, filt, ctx):
    """按触发器 filter 过滤候选（字符串选择器与 dict target 共用的同一段逻辑）。

    从 select() 原样抽出：调用顺序、键名与判定口径完全不变；dict target 的
    query_units 结果作为候选列表经过这里，filter 不再被忽略。
    """
    if "tag" in filt:
        picked = [u for u in picked if filt["tag"] in u.tags]
    if "not_tag" in filt:
        picked = [u for u in picked if filt["not_tag"] not in u.tags]
    if "target.base_job" in filt:                # 官方基础职业（job 编号个位 1-4），见 jobs.base_job
        picked = [u for u in picked if base_job(u.spec.get("job")) == filt["target.base_job"]]
    if "sex" in filt:
        picked = [u for u in picked if u.spec.get("sex") == filt["sex"]]
    if "race_in" in filt:
        picked = [u for u in picked if _race_ids(u) & set(filt["race_in"])]
    if "element" in filt:                        # 按当前神属性筛（元素技变色之后）
        picked = [u for u in picked if str(u.element) == str(filt["element"])]
    if "element_not" in filt:                    # 「所有其他精灵」：当前神属性不等于指定值
        picked = [u for u in picked if str(u.element) != str(filt["element_not"])]
    if "alive" in filt:                          # 按存活状态筛（false = 只要已死亡的单位）
        picked = [u for u in picked if bool(u.alive) == bool(filt["alive"])]
    if filt.get("no_action_status"):             # 只保留带「无法行动类」状态的单位
        statuses = ctx.get("statuses")
        picked = [u for u in picked if statuses is not None
                  and any(is_no_action_status(status) for status in statuses.all(u.uid))]
    if "job_code_in" in filt:
        # 复合职业（如「38-31」）里任一段命中即算（图鉴 job 字段，见 jobs.job_codes）
        wanted = set(filt["job_code_in"])
        picked = [u for u in picked if wanted & set(job_codes(u.spec.get("job")))]
    if "no_status" in filt:
        statuses = ctx.get("statuses")
        picked = [u for u in picked if statuses is not None and not statuses.has(u.uid, filt["no_status"])]
    if "status_from_owner" in filt:
        owner, statuses = ctx.get("owner"), ctx.get("statuses")
        picked = [u for u in picked if owner is not None and statuses is not None and any(
            status.name == filt["status_from_owner"]
            and status.params.get("source_uid") == owner.uid for status in statuses.all(u.uid))]
    if "hp_rate_lte" in filt:
        picked = [u for u in picked if u.max_hp > 0 and u.hp / float(u.max_hp) <= filt["hp_rate_lte"]]
    if "hp_rate_gt" in filt:
        picked = [u for u in picked if u.max_hp > 0 and u.hp / float(u.max_hp) > filt["hp_rate_gt"]]
    return picked


def select(selector, filt, ctx, units, allow_dead=()):
    """返回事件可用单位的 uid 列表；全体选择按 (格子, uid) 排序。

    默认只选存活单位。uid 出现在 allow_dead 里时，明确选择器（自身/行动者/目标）可以选中已死亡的单位
    （用于「击杀」「首次死亡」这类目标就是刚死亡单位的事件）；全体选择始终只含存活单位。
    selector 也可以是 query.py 的结构化 dict：query_units 的结果作为候选，仍会经过同一个 filt 过滤。
    """
    if selector is None:
        return []
    if isinstance(selector, dict):
        # 结构化查询选择器：交给 query.query_units（事件上下文同时作为 actor/target 锚点来源）
        engine = ctx.get("engine") if isinstance(ctx, dict) else None
        owner = ctx.get("owner") if isinstance(ctx, dict) else None
        team = ctx.get("team") if isinstance(ctx, dict) else None
        owner_uid = getattr(owner, "uid", None) if owner is not None else None
        picked = [units[uid] for uid in
                  query_units(engine, owner_uid, team, selector,
                              event=ctx if isinstance(ctx, dict) else None)
                  if uid in units]
        # 查询结果作为候选，继续走与字符串选择器相同的 filter 过滤（同时声明 filter 时不再被忽略）
        return [u.uid for u in _filter_picked(picked, filt, ctx)]
    explicit = selector in ("自身", "行动者", "目标", "目标神攻", "目标非神攻")
    lowest_health = _LOWEST_HEALTH_SELECTOR.match(selector) if isinstance(selector, str) else None
    same_column_lowest = (_SAME_COLUMN_LOWEST_SELECTOR.match(selector)
                          if isinstance(selector, str) else None)
    if selector == "自身":
        picked = [ctx.get("owner")]
    elif selector == "行动者":
        picked = [ctx.get("actor")]
    elif selector == "目标":
        picked = [ctx.get("target")]
    elif selector in ("目标神攻", "目标非神攻"):
        target = ctx.get("target")
        job = base_job(target.spec.get("job")) if target is not None else None
        if job is None:
            picked = []
        elif (selector == "目标神攻") == (job == "神攻"):
            picked = [target]
        else:
            picked = []
    elif selector == "攻击目标全体":
        targets = ctx.get("targets") or ([ctx.get("target")] if ctx.get("target") is not None else [])
        picked = [units.get(uid) if isinstance(uid, str) else uid for uid in targets]
    elif selector == "自身神使":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.spec.get("relation") == {"kind": "神使", "owner": owner.uid}),
            key=lambda u: (u.slot, u.uid))
    elif selector in ("自身异灵", "自身天觉契约精灵"):
        owner = ctx.get("owner")
        kind = "异灵" if selector == "自身异灵" else "天觉契约"
        picked = [] if owner is None else sorted(
            (u for u in units.values() if (u.spec.get("relation") or {}).get("kind") == kind
             and (u.spec.get("relation") or {}).get("owner") == owner.uid),
            key=lambda u: (u.slot, u.uid))
    elif selector == "己阵同神属性":
        owner = ctx.get("owner")
        element = str(owner.spec.get("element")) if owner is not None else None
        picked = [] if element not in GOD_ELEMENTS else sorted(
            (u for u in units.values() if owner is not None and u.team == owner.team and u.alive
             and str(u.spec.get("element")) == element), key=lambda u: (u.slot, u.uid))
    elif selector == "己阵克隆体":                # 持有者的克隆体（存活的，见 Engine.create_companion）
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if (u.spec.get("relation") or {}).get("kind") == "克隆"
             and (u.spec.get("relation") or {}).get("owner") == owner.uid), key=lambda u: (u.slot, u.uid))
    elif selector == "克隆体或自身":              # 「令克隆体获得…（若克隆体死亡则改为令自身获得）」的对象
        owner = ctx.get("owner")
        clones = [] if owner is None else [
            u for u in sorted(units.values(), key=lambda x: (x.slot, x.uid))
            if u.alive and (u.spec.get("relation") or {}).get("kind") == "克隆"
            and (u.spec.get("relation") or {}).get("owner") == owner.uid]
        picked = clones[:1] or [owner]
    elif selector == "克隆对象存活":              # 克隆体的克隆对象（被克隆的敌方精灵）；已死亡时为空
        owner = ctx.get("owner")
        source_uid = (owner.spec.get("relation") or {}).get("source") if owner is not None else None
        source_unit = units.get(source_uid)
        picked = [source_unit] if source_unit is not None and source_unit.alive else []
    elif selector == "己阵气势最高1位":
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive),
                        key=lambda u: (-u.vigour, u.slot, u.uid))[:1]
    elif selector == "敌阵同横排末位神攻神速或目标":   # 变身对象（帝释天 6658）：同横排纵深最大的神攻/神速，没有则攻击目标
        owner, target = ctx.get("owner"), ctx.get("target")
        picked = []
        if owner is not None:
            candidates = [u for u in units.values() if u.team != owner.team and u.alive
                          and u.slot % 3 == owner.slot % 3 and base_job(u.spec.get("job")) in ("神攻", "神速")]
            if candidates:
                picked = [max(candidates, key=lambda u: (u.slot // 3, u.slot, u.uid))]
        if not picked and target is not None:
            picked = [target]
    elif selector == "己阵下1位存活精灵":          # 按格子编号往后找的下一位存活精灵，到末尾从头找（黯轨 7152 天命，待验证）
        owner = ctx.get("owner")
        picked = []
        if owner is not None:
            alive = sorted((u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid),
                           key=lambda u: (u.slot, u.uid))
            after = [u for u in alive if u.slot > owner.slot]
            picked = (after or alive)[:1]
    elif selector == "敌阵同横排格挡之力最多1位":   # 星冕之力：同横排 [格挡之力] 最多的一位（同值取格子编号小者）
        owner, counters = ctx.get("owner"), ctx.get("unit_counters") or {}
        picked = []
        if owner is not None:
            candidates = sorted((u for u in units.values() if u.team != owner.team and u.alive
                                 and u.slot % 3 == owner.slot % 3), key=lambda u: (u.slot, u.uid))
            picked = sorted(candidates, key=lambda u: (-counters.get((u.uid, "格挡之力"), 0), u.slot, u.uid))[:1]
    elif selector == "己阵站位最前":
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive),
                        key=lambda u: (u.slot // 3, u.slot % 3, u.uid))
    elif selector == "己阵事件目标以外随机3位":
        target = ctx.get("target")
        # 原文未限定存活状态；只排除刚获得标记的单位，随机范围包含阵亡队员。
        candidates = [u for u in units.values() if u.team == ctx["team"]
                      and (target is None or u.uid != target.uid)]
        picked = _random_pick(ctx, candidates, 3)
    elif selector == "敌阵随机4位":
        candidates = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = _random_pick(ctx, candidates, 4)
    elif selector in ("敌阵站位最前1位", "敌阵站位最前1位所在横排"):
        enemies = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                         key=lambda u: (u.slot // 3, u.slot % 3, u.uid))
        picked = enemies[:1]
        if picked and selector.endswith("所在横排"):
            row = picked[0].slot % 3
            picked = sorted((u for u in enemies if u.slot % 3 == row), key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵首位":
        enemies = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = sorted(enemies, key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "敌阵与自身同站位否则目标":        # 「若敌阵与自身同站位的精灵存活，则改为令该精灵获得上述效果」（嬴政 6692 超杀）：
        # 同格子编号的存活敌人优先，没有时退回本次攻击目标
        owner, target = ctx.get("owner"), ctx.get("target")
        picked = []
        if owner is not None:
            same = sorted((u for u in units.values() if u.alive and u.team != owner.team
                           and u.slot == owner.slot), key=lambda u: (u.slot, u.uid))
            picked = same or ([target] if target is not None else [])
    elif selector == "敌阵与自身同站位":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive and u.slot == owner.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector == "目标同横排存活单位" or selector == "攻击目标所在横排存活单位":
        target = ctx.get("target")
        picked = [] if target is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive
             and u.slot % 3 == target.slot % 3), key=lambda u: (u.slot, u.uid))
    elif selector == "目标与身后相邻1位":
        target = ctx.get("target")
        picked = []
        if target is not None:
            picked = [target] + sorted(
                (u for u in units.values() if u.team == target.team and u.alive
                 and u.slot % 3 == target.slot % 3 and u.slot // 3 == target.slot // 3 + 1),
                key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "敌阵同横排站位靠前2位":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive
             and u.slot % 3 == owner.slot % 3), key=lambda u: (u.slot // 3, u.slot, u.uid))[:2]
    elif selector == "身前相邻女性":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.spec.get("sex") == "女"
             and u.slot % 3 == owner.slot % 3 and u.slot // 3 == owner.slot // 3 - 1),
            key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵同横排双攻最高":
        owner = ctx.get("owner")
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team != owner.team and u.alive
                                               and u.slot % 3 == owner.slot % 3]
        picked = sorted(candidates,
                        key=lambda u: (-max((u.stat("超物攻") or 0, u.stat("超魔攻") or 0)), u.slot, u.uid))[:1]
    elif selector.startswith("目标同横排生命上限最低"):
        target = ctx.get("target")
        count = int(selector[len("目标同横排生命上限最低"):-1])
        candidates = [] if target is None else [u for u in units.values() if u.team == target.team and u.alive
                                                and u.slot % 3 == target.slot % 3]
        picked = sorted(candidates, key=lambda u: (u.max_hp, u.slot, u.uid))[:count]
    elif selector == "目标同横排生命上限最高1位":
        # 「令目标所在横排生命值上限最高的存活精灵受到…」（[杀神戮魂]）：与目标同横排的存活单位里生命上限最高
        target = ctx.get("target")
        candidates = [] if target is None else [u for u in units.values() if u.team == target.team and u.alive
                                                and u.slot % 3 == target.slot % 3]
        picked = sorted(candidates, key=lambda u: (-u.max_hp, u.slot, u.uid))[:1]
    elif selector == "自身同横排生命值上限最高1位":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.slot % 3 == owner.slot % 3), key=lambda u: (-u.max_hp, u.slot, u.uid))[:1]
    elif selector == "赋能目标":
        owner, engine = ctx.get("owner"), ctx.get("engine")
        sources = engine.input.get("sources", {}) if engine is not None else {}
        rows = ((sources.get("formation_code") or {}).get("element_skills") or [])
        row = next((item for item in rows if owner is not None and item.get("caster_uid") == owner.uid), None)
        target = units.get(row.get("target_uid")) if row is not None else None
        picked = [target] if target is not None else []
    elif selector == "敌阵下1位出手":
        # 「令敌阵下1位出手的精灵获得…」：下一位**真正会出手**的敌方。已持有[灵力枷锁]/[无法行动]的精灵
        # 这一次出手会被 `_skip_action` 整次取消、并不算「出手」，所以要跳过它们再看下一位：
        # 2026-11-25 直证——11-25-13-22 第 6 层发锁落到 record 28 的 1:1520；nmn-vs-sbn record 33 里
        # `207396` 超杀与第 6 层同时发锁，真机分别落在 record 34 的 1:3341 与 record 40 的 1:3252，
        # 旧写法把两把都压在同一位身上（该单位连跳两次、后面那一位反而没被拦）。
        owner, engine = ctx.get("owner"), ctx.get("engine")
        side = 1 - owner.team if owner is not None else 1 - ctx["team"]
        queue = engine.queue.queues[side] if engine is not None else []
        statuses = ctx.get("statuses") or (engine.statuses if engine is not None else None)
        alive = [uid for uid in queue if uid in units and units[uid].alive]
        picked = [units[uid] for uid in alive
                  if statuses is None or not any(is_no_action_status(status)
                                                 for status in statuses.all(uid))][:1]
        if not picked:                      # 全员都已被锁：退回队列首位，照旧发一份
            picked = [units[uid] for uid in alive][:1]
    elif selector == "目标所在横排双攻最高1位":
        target = ctx.get("target")
        candidates = [] if target is None else [
            u for u in units.values() if u.team != ctx["team"] and u.alive
            and u.slot % 3 == target.slot % 3]

        def row_attack(unit):
            values = [unit.stat(name) for name in ("超物攻", "超魔攻")]
            return max((value for value in values if value is not None), default=0)
        picked = sorted(candidates, key=lambda u: (-row_attack(u), u.slot, u.uid))[:1]
    elif selector == "自身与己阵同行生命值最低其他1位":
        owner = ctx.get("owner")
        picked = [] if owner is None else [owner] + sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
             and u.slot % 3 == owner.slot % 3), key=lambda u: (u.hp, u.slot, u.uid))[:1]
    elif selector.startswith("敌阵生命值最低"):
        count = int(selector[len("敌阵生命值最低"):-1])
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (u.hp, u.slot, u.uid))[:count]
    elif _ENEMY_BLOCK_POWER_SELECTOR.fullmatch(selector):
        count = int(_ENEMY_BLOCK_POWER_SELECTOR.fullmatch(selector).group(1))
        engine = ctx.get("engine")
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (-(engine.counter(u.uid, "格挡之力") if engine is not None else 0),
                                       u.slot, u.uid))[:count]
    elif _OWN_BLOCK_POWER_SELECTOR.fullmatch(selector):
        # 「己阵拥有[格挡之力]最多且大于等于N点的M位精灵」（音织 6722 英雄技 306722）：
        # 只在己阵存活单位里选，按格挡之力点数降序（并列按格子、uid），点数不足阈值的一律不选
        match = _OWN_BLOCK_POWER_SELECTOR.fullmatch(selector)
        threshold, count = int(match.group(1)), int(match.group(2))
        engine = ctx.get("engine")
        points = {u.uid: (engine.counter(u.uid, "格挡之力") if engine is not None else 0) for u in units.values()}
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and points[u.uid] >= threshold),
                        key=lambda u: (-points[u.uid], u.slot, u.uid))[:count]
    elif selector.startswith("己阵生命值上限最高"):
        count = int(selector[len("己阵生命值上限最高"):-1])
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive),
                        key=lambda u: (-u.max_hp, u.slot, u.uid))[:count]
    elif selector == "敌阵与目标同属性生命上限最高2位其他":
        target = ctx.get("target")
        picked = [] if target is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive
             and u.uid != target.uid and u.element == target.element),
            key=lambda u: (-u.max_hp, u.slot, u.uid))[:2]
    elif selector in ("目标同阵营其他元素环链", "全场元素环链"):
        target, statuses = ctx.get("target"), ctx.get("statuses")
        picked = sorted((u for u in units.values() if u.alive and statuses is not None
                         and statuses.has(u.uid, "元素环链")
                         and (selector == "全场元素环链" or (target is not None
                              and u.team == target.team and u.uid != target.uid))),
                        key=lambda u: (u.slot, u.uid))
    elif selector in ("自身契约精灵", "自身神平衡或神盾契约精灵", "自身神平衡契约精灵",
                      "自身神速或神攻契约精灵", "自身神攻契约精灵", "自身及神平衡或神盾契约精灵"):
        owner = ctx.get("owner")
        allowed_jobs = None
        include_owner = selector == "自身及神平衡或神盾契约精灵"
        if selector in ("自身神平衡或神盾契约精灵", "自身及神平衡或神盾契约精灵"):
            allowed_jobs = ("神平衡", "神盾")
        elif selector == "自身神平衡契约精灵":
            allowed_jobs = ("神平衡",)
        elif selector == "自身神速或神攻契约精灵":
            allowed_jobs = ("神速", "神攻")
        elif selector == "自身神攻契约精灵":
            allowed_jobs = ("神攻",)
        picked = [owner] if include_owner else []
        if owner is not None:
            picked.extend(unit for unit in units.values()
                          if (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                          and (unit.spec.get("relation") or {}).get("owner") == owner.uid
                          and (allowed_jobs is None or base_job(unit.spec.get("job")) in allowed_jobs))
    elif selector == "自身身后存活精灵":
        # 同一横排（slot % 3）里纵深（slot // 3）更大的己阵单位；「身后且相邻1位」另有写法，这里不限相邻
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.slot % 3 == owner.slot % 3
             and u.slot // 3 > owner.slot // 3), key=lambda u: (u.slot, u.uid))
    elif selector == "自身身后随机1位存活精灵":
        owner = ctx.get("owner")
        candidates = [] if owner is None else [
            u for u in units.values() if u.team == owner.team and u.alive
            and u.slot % 3 == owner.slot % 3 and u.slot // 3 > owner.slot // 3]
        picked = _random_pick(ctx, candidates, 1)
    elif selector == "己阵存活终湮神":
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and _race_ids(u) & TERMINAL_GOD_RACES), key=lambda u: (u.slot, u.uid))
    elif selector == "目标同纵列所有存活":
        # 「目标所在纵列」按项目的纵列口径：同一纵深（slot // 3）；横排是 slot % 3（用户 2026-10-08 确认）
        target = ctx.get("target")
        picked = [] if target is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive
             and u.slot // 3 == target.slot // 3), key=lambda u: (u.slot, u.uid))
    elif _ROW_VIGOUR_SELECTOR.fullmatch(selector):
        target = ctx.get("target")
        count = int(_ROW_VIGOUR_SELECTOR.fullmatch(selector).group(1))
        candidates = [] if target is None else [u for u in units.values()
                                                if u.team == target.team and u.alive
                                                and u.slot % 3 == target.slot % 3]
        picked = sorted(candidates, key=lambda u: (-u.vigour, u.slot, u.uid))[:count]
    elif _ROW_DEFENSE_SELECTOR.fullmatch(selector):
        owner = ctx.get("owner")
        count = int(_ROW_DEFENSE_SELECTOR.fullmatch(selector).group(1))
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team == owner.team and u.alive and u.uid != owner.uid
                                               and u.slot % 3 == owner.slot % 3]
        def double_defense(unit):
            return max(unit.stat("超物防") or 0, unit.stat("超魔防") or 0)
        picked = sorted(candidates, key=lambda u: (double_defense(u), u.slot, u.uid))[:count]
    elif selector == "己阵存活持有者":
        # 「存活的<名字>获得…」：效果对象就是持有者自己（存活时生效），与插件条件 owner.alive 配合
        owner = ctx.get("owner")
        picked = [owner] if owner is not None and owner.alive else []
    elif selector == "自身横排最前神速":
        # 「自身所在横排站位最前的神速精灵」：己方、同横排（slot % 3）、神速职业、存活、纵深最小；可以是自身
        owner = ctx.get("owner")
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team == owner.team and u.alive
                                               and u.slot % 3 == owner.slot % 3
                                               and base_job(u.spec.get("job")) == "神速"]
        chosen = min(candidates, key=lambda u: (u.slot // 3, u.slot, u.uid)) if candidates else None
        picked = [] if chosen is None else [chosen]
    elif selector == "己阵生命比例不高于自身随机1位其他存活精灵":
        # 「己阵生命值比例少于等于持有者的随机1位其他精灵」：按 当前生命/上限 比较，随机取 1 位
        owner = ctx.get("owner")
        ratio = (owner.hp / float(owner.max_hp)
                 if owner is not None and owner.alive and owner.max_hp > 0 else None)
        candidates = [] if ratio is None else [
            u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
            and u.max_hp > 0 and u.hp / float(u.max_hp) <= ratio]
        picked = _random_pick(ctx, candidates, 1)
    elif selector == "目标同格子编号":
        # 「敌阵与自身相同格子编号（slot）的存活精灵」，用于[危机信号]
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive and u.slot == owner.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector in ("己阵生效通灵师", "敌阵生效通灵师"):
        # 「己阵/敌阵生效通灵师」：引擎实际绑定通灵管理器的那一位（scene.active_psychic 选中的）；
        # 没有生效通灵师时不选任何人（四只我自不休的[命运领域]按它发放控制状态）。
        # **不按存活过滤**：官方通灵控制状态的原文只要求**发放者**存活（各词条的 `if` 里已写
        # `owner.alive`），接收方是「该队的通灵师」这个身份，阵亡后照样能收到——真机铁证
        # 11-25-13-22：0:2138 在记录 31 已阵亡，仍在这条记录拿到 `30183`[命运渺远]，之后 6 个
        # 己阵完整回合魂够 14 点却一次没通灵；带上存活过滤会让[诛命之力]的两次发放都落空。
        engine = ctx.get("engine")
        team = ctx["team"] if selector == "己阵生效通灵师" else 1 - ctx["team"]
        bound = getattr(engine, "bound_psychics", {}).get(team, ()) if engine is not None else ()
        picked = [units[uid] for uid in bound if uid in units]
    elif selector == "己阵已受到攻击的存活单位":
        # 「己阵所有已受到攻击的精灵」：引擎在每段直接攻击结算前记一次标记（含被闪避、被免疫的段）
        engine = ctx.get("engine")
        picked = sorted(
            (u for u in units.values() if u.team == ctx["team"] and u.alive
             and engine is not None and engine.counter(u.uid, ATTACKED_COUNTER) > 0),
            key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵存活极限战斗力最低1位":
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        ordered = _whiteboard_power_order(alive, highest=False, ctx=ctx)
        if ordered is not None:                 # E 系列 F：白板战力已知时按低于缺战力单位处理
            picked = ordered[:1]
        else:
            candidates = [u for u in alive if _power_value(u) is not None]
            if alive and not candidates:
                _report_power_missing(ctx)
            picked = sorted(candidates, key=lambda u: (u.spec["power_max"], u.slot, u.uid))[:1]
    elif selector in ("己阵各横排首位", "己阵各横排末位", "己阵各横排首位其他存活精灵"):
        # 「己阵各横排首位的其他存活精灵」：每个横排取纵深最小的存活队友，但先排除持有者自己
        # （先排除再取首位，否则持有者当前排时该横排会空掉）
        owner = ctx.get("owner")
        exclude_owner = selector == "己阵各横排首位其他存活精灵"
        picked = []
        if owner is not None:
            teammates = [u for u in units.values() if u.team == owner.team and u.alive
                         and (not exclude_owner or u.uid != owner.uid)]
            for row in range(3):
                in_row = [u for u in teammates if u.slot % 3 == row]
                chosen = _row_position(in_row, selector != "己阵各横排末位")
                if chosen is not None:
                    picked.append(chosen)
    elif selector in ("敌阵同横排首位", "敌阵同横排末位", "敌阵同横排全体"):
        owner = ctx.get("owner")
        if owner is None:
            picked = []
        else:
            row = _target_row_index(ctx, owner)
            in_row = sorted((u for u in units.values() if u.team != owner.team and u.alive
                             and u.slot % 3 == row), key=lambda u: (u.slot, u.uid))
            if selector == "敌阵同横排全体":
                # 「令敌阵同横排所有精灵获得…」（迷心咏叹·香颂 7210 天命）：与持有者同横排（slot % 3）的全部存活敌人
                picked = in_row
            else:
                chosen = _row_position(in_row, selector == "敌阵同横排首位")
                picked = [] if chosen is None else [chosen]
    elif selector == "己阵同横排和同纵列":
        # 与自身同横排（slot % 3）或同纵列（slot // 3）的己阵单位，含自身。精灵试用 ledi-vs-vspl：乐蒂两次超杀
        # 后自己复活两次、同横排尼莫妮也复活两次，都回乐蒂生命 × 40%；给自己的那份不出现在超杀 trl 里（trial-27 C1 因此误判过）
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team
             and (u.slot % 3 == owner.slot % 3 or u.slot // 3 == owner.slot // 3)), key=lambda u: (u.slot, u.uid))
    elif _HIGHEST_VIGOUR_LAST_SELECTOR.fullmatch(selector):
        # 「己阵气势最高且站位最后1位」：气势最高者；并列时取纵深（slot // 3）最大，再并列取 slot 最大，
        # 再并列取 uid 最大。后缀「不含自身」把本次发放的持有者排除出候选池（法纳斯 6890/6898 通灵，
        # 见 _HIGHEST_VIGOUR_LAST_SELECTOR 的证据注释）——不做这个排除时，并列 0 气势的 2 人队里
        # 会取到通灵师自己（trial-30 的 20 条额外出手全部归属错）。
        exclude_owner = _HIGHEST_VIGOUR_LAST_SELECTOR.fullmatch(selector).group(1) is not None
        owner = ctx.get("owner")
        allies = [u for u in units.values() if u.team == ctx["team"] and u.alive
                  and not (exclude_owner and owner is not None and u.uid == owner.uid)]
        picked = sorted(allies, key=lambda u: (u.vigour, u.slot // 3, u.slot, u.uid), reverse=True)[:1]
    elif _OWN_FRONT_SELECTOR.fullmatch(selector):
        # 「己阵站位最前的N位（职业）精灵」（第 3 批 H6）：纵深（slot // 3）从小到大，
        # 同纵深取格子编号小的；后缀「其他」= 排除插件持有者自己。
        # H1-4 口径：只取存活的主精灵（relation 为空），契约/召唤/神使/异灵/克隆都不参与
        owner = ctx.get("owner")
        match = _OWN_FRONT_SELECTOR.fullmatch(selector)
        count, job = int(match.group(1)), match.group(2)
        exclude_owner = match.group(3) is not None
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.spec.get("relation") is None
             and (not exclude_owner or u.uid != owner.uid)
             and (job is None or base_job(u.spec.get("job")) == job)),
            key=lambda u: (u.slot // 3, u.slot, u.uid))[:count]
    elif _LOWEST_HEALTH_PRIORITY_SELECTOR.fullmatch(selector):
        # 「己阵生命值最低N位优先（神盾、神平衡）精灵」（第 3 批 H2 万血之冠）：
        # 先在指定职业里按当前生命升序取，不足再从其余精灵补；含死亡单位（沿用「己阵生命值最低N位」口径）
        match = _LOWEST_HEALTH_PRIORITY_SELECTOR.fullmatch(selector)
        count = int(match.group(1))
        # 职业名长度不同（神盾 2 字、神平衡 3 字），按最长优先逐个抓，不能按固定长度切
        priority = re.findall(r"神平衡|神速|神攻|神盾", match.group(2))

        def health_order(unit):
            return (unit.hp if unit.alive else 0, unit.slot, unit.uid)
        candidates = [u for u in units.values() if u.team == ctx["team"]]
        picked = sorted((u for u in candidates if base_job(u.spec.get("job")) in priority),
                        key=health_order)[:count]
        if len(picked) < count:
            rest = sorted((u for u in candidates if u not in picked), key=health_order)
            picked += rest[:count - len(picked)]
    elif selector == "英雄技授予者":
        # 本阵营实际授予英雄技的主精灵（组装输入时写了 hero_granter_skill；多位时只有格子最小的一位被标记）
        picked = sorted((u for u in units.values() if u.team == ctx["team"]
                         and (u.spec or {}).get("hero_granter_skill")),
                        key=lambda u: (u.slot, u.uid))
    elif selector == "自身身前相邻1位精灵":
        # 「身前相邻」= 同横排（slot % 3 相同）、纵深 (slot // 3) 小 1 的格子里的己方存活精灵；
        # 该格为空或已死亡时选不到人，不做「横排相邻」兜底（第 3 批 H1-4）。
        # 同格有主精灵与神使时优先主精灵
        owner = ctx.get("owner")
        candidates = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.slot % 3 == owner.slot % 3 and u.slot // 3 == owner.slot // 3 - 1),
            key=lambda u: (u.spec.get("relation") is not None, u.slot, u.uid))
        picked = candidates[:1]
    elif _OWN_BACK_SELECTOR.fullmatch(selector):
        # 「己阵站位最后的N位（职业）精灵」：纵深（slot // 3）从大到小，同纵深取格子编号大的；
        # 后缀「其他」= 原句的「(不包括自身)」，排除插件持有者自己。
        # H1-4 口径：只取存活的主精灵（relation 为空）
        owner = ctx.get("owner")
        match = _OWN_BACK_SELECTOR.fullmatch(selector)
        count, job = int(match.group(1)), match.group(2)
        exclude_owner = match.group(3) is not None
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.spec.get("relation") is None
             and (not exclude_owner or u.uid != owner.uid)
             and (job is None or base_job(u.spec.get("job")) == job)),
            key=lambda u: (-(u.slot // 3), -u.slot, u.uid))[:count]
    elif _ENEMY_BACK_SELECTOR.fullmatch(selector):
        # 「敌阵站位最后的N位存活精灵」（7744 离阳龙魄）：按格子编号从大到小取存活敌方
        count = int(_ENEMY_BACK_SELECTOR.fullmatch(selector).group(1))
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (-u.slot, u.uid))[:count]
    elif _STATUS_HOLDER_SELECTOR.fullmatch(selector):
        # 「拥有[X]的所有精灵」：双方全部持有该状态的单位（含插件持有者自己）
        name = _STATUS_HOLDER_SELECTOR.fullmatch(selector).group(1)
        statuses = ctx.get("statuses")
        picked = sorted(
            (u for u in units.values() if statuses is not None and statuses.has(u.uid, name)),
            key=lambda u: (u.team, u.slot, u.uid))
    elif _TAG_HIGHEST_HP_SELECTOR.fullmatch(selector):
        # 「己阵存活带[X]生命值上限最高N位」：先按标签筛存活的己方单位，再按生命上限从大到小取 N 位
        match = _TAG_HIGHEST_HP_SELECTOR.fullmatch(selector)
        tag, count = match.group(1), int(match.group(2))
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive and tag in u.tags),
                        key=lambda u: (-u.max_hp, u.slot, u.uid))[:count]
    elif _DEAD_FULL_VIGOUR_FRONT_SELECTOR.fullmatch(selector):
        # 「己阵死亡且气势满带[X]站位最前N位」：已死亡、气势 ≥100、带标签的己方单位，按纵深、格子编号取站位最前的 N 位
        match = _DEAD_FULL_VIGOUR_FRONT_SELECTOR.fullmatch(selector)
        tag, count = match.group(1), int(match.group(2))
        picked = sorted((u for u in units.values()
                         if u.team == ctx["team"] and not u.alive and u.vigour >= 100 and tag in u.tags),
                        key=lambda u: (u.slot // 3, u.slot, u.uid))[:count]
    elif _DEAD_HIGHEST_HP_SELECTOR.fullmatch(selector):
        # 「己阵生命值上限最高N位且死亡的精灵」：只取已死亡单位，按生命上限从大到小
        count = int(_DEAD_HIGHEST_HP_SELECTOR.fullmatch(selector).group(1))
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and not u.alive),
                        key=lambda u: (-u.max_hp, u.slot, u.uid))[:count]
    elif selector == "敌阵存活极限战斗力最高1位":
        # 「敌阵极限战斗力最高1位精灵」：与「敌阵存活极限战斗力最低1位」同口径，缺战力数据的不参与
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        ordered = _whiteboard_power_order(alive, highest=True, ctx=ctx)
        if ordered is not None:
            picked = ordered[:1]
        else:
            candidates = [u for u in alive if _power_value(u) is not None]
            if alive and not candidates:
                _report_power_missing(ctx)
            picked = sorted(candidates, key=lambda u: (-u.spec["power_max"], u.slot, u.uid))[:1]
    elif selector == "敌阵各横排首位":
        # 「敌阵各横排站位最前的存活精灵」（[迷魇缚茧]）：每个横排取纵深最小的存活敌方
        candidates = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = []
        for row in range(3):
            in_row = [u for u in candidates if u.slot % 3 == row]
            chosen = _row_position(in_row, True)
            if chosen is not None:
                picked.append(chosen)
    elif selector in ("己阵下1位神火光幻存活精灵", "己阵下1位神草灵水存活精灵",
                      "己阵下1位神暗无极存活精灵"):
        # 「己阵下1位<神属性组>存活精灵」（帝皇侠 7009 超杀）：己方出手队列里下一个属于该组的存活单位。
        # 图鉴的神属性编号：神草21、神水22、神火23、神暗24、神光25、神灵26、神无极27；
        # 神幻在图鉴映射里没有编号，按 28 参与匹配（假定，待验证）。
        groups = {"己阵下1位神火光幻存活精灵": ("23", "25", "28"),
                  "己阵下1位神草灵水存活精灵": ("21", "26", "22"),
                  "己阵下1位神暗无极存活精灵": ("24", "27")}
        owner, engine = ctx.get("owner"), ctx.get("engine")
        codes = groups[selector]
        picked = []
        if owner is not None and engine is not None:
            queue = list(getattr(engine.queue, "queues", {}).get(owner.team, ()))
            for uid in queue:
                unit = units.get(uid)
                if unit is not None and unit.alive and str(unit.element) in codes:
                    picked = [unit]
                    break
    elif _ENEMY_RANDOM_SELECTOR.fullmatch(selector):
        # 「敌阵随机N位」：敌方存活里随机取 N 位（不足时全取）
        count = int(_ENEMY_RANDOM_SELECTOR.fullmatch(selector).group(1))
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = _random_pick(ctx, alive, count)
    elif _OWN_RANDOM_ELEMENT_SELECTOR.fullmatch(selector):
        # 「己阵随机2位神草、神水、神火、神无极精灵」（灵初天鹰守域 7616 超杀）：己阵属性在列表里的
        # 单位（含持有者自己），按当前属性判断（元素技变色之后）；候选不足 N 位时全取（待验证）。
        # 原文没写「存活」，**阵亡单位也是候选**（2026-10-27 回归战报：e21-e5 #36 已阵亡的路因加德、
        # e21-e11-a #7 已阵亡的以撒克隆体都获得了[连携储备]；之后每次超杀只显示 1 位获得，
        # 与「另一份落在早已持有、死后用不掉的克隆体身上」一致）
        match = _OWN_RANDOM_ELEMENT_SELECTOR.fullmatch(selector)
        count = int(match.group(1))
        codes = _element_codes_from_text(match.group(2)) or ()
        candidates = [u for u in units.values() if u.team == ctx["team"]
                      and str(u.element) in codes]
        picked = _random_pick(ctx, candidates, count)
    elif _STATUS_LEAST_SELECTOR.fullmatch(selector):
        # 「己阵拥有[A]的存活精灵中拥有[B]较少的N位」（[葬神不息]）：
        # 按 B 的当前可触发次数（没有 B 记 0）升序，并列按格子与 uid
        match = _STATUS_LEAST_SELECTOR.fullmatch(selector)
        first, second, count = match.group(1), match.group(2), int(match.group(3))
        statuses = ctx.get("statuses")

        def held_charges(unit):
            status = statuses.get(unit.uid, second) if statuses is not None else None
            if status is None:
                return 0
            return status.charges if status.charges is not None else status.stacks
        picked = [] if statuses is None else sorted(
            (u for u in units.values() if u.team == ctx["team"] and u.alive
             and statuses.has(u.uid, first)), key=lambda u: (held_charges(u), u.slot, u.uid))[:count]
    elif _ENEMY_RANDOM_PRIORITY_SELECTOR.fullmatch(selector):
        # 「敌阵随机N位精灵（优先选择没有无法行动状态的精灵）」（[湮灭龙息]）：
        # 先从没有无法行动状态的敌方存活里随机取，不足再按随机补其余
        count = int(_ENEMY_RANDOM_PRIORITY_SELECTOR.fullmatch(selector).group(1))
        statuses = ctx.get("statuses")
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        if statuses is None:
            picked = []
        else:
            free = [u for u in alive
                    if not any(is_no_action_status(s) for s in statuses.all(u.uid))]
            taken = [u for u in alive if u not in free]
            picked = _random_pick(ctx, free, count)
            rest = count - len(picked)
            if rest > 0:
                picked = picked + _random_pick(ctx, taken, rest)
    elif _ATTACK_TARGET_BACK_SELECTOR.fullmatch(selector):
        # 「攻击目标中站位最后的N位」（[圣冠之力] 4 点档）：本次出手的目标里纵深最大的 N 位
        count = int(_ATTACK_TARGET_BACK_SELECTOR.fullmatch(selector).group(1))
        targets = [units[uid] for uid in (ctx.get("targets") or ()) if uid in units]
        picked = sorted(targets, key=lambda u: (-(u.slot // 3), -u.slot, u.uid))[:count]
    elif _TARGET_ROW_RANDOM_SELECTOR.fullmatch(selector):
        # 「目标所在横排随机N位存活精灵」（[湮灭龙怒]）：与事件目标同横排的敌方存活里随机取 N 位
        count = int(_TARGET_ROW_RANDOM_SELECTOR.fullmatch(selector).group(1))
        target = ctx.get("target")
        candidates = [] if target is None else [
            u for u in units.values() if u.team != ctx["team"] and u.alive
            and u.slot % 3 == target.slot % 3]
        picked = _random_pick(ctx, candidates, count)
    elif selector == "自身及契约精灵生命比例较低1位":
        # 「自身与自身的契约精灵中生命比例较低的1位（包含死亡精灵）」：持有者 + 它的契约/召唤单位，
        # 按当前生命/生命上限升序（死亡按 0），并列时持有者优先、再按格子与 uid
        owner = ctx.get("owner")
        if owner is None:
            picked = []
        else:
            candidates = [owner] + [
                u for u in sorted(units.values(), key=lambda x: (x.slot, x.uid))
                if (u.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                and (u.spec.get("relation") or {}).get("owner") == owner.uid]
            picked = sorted(candidates, key=lambda u: (
                (u.hp / float(u.max_hp)) if u.alive and u.max_hp > 0 else 0.0,
                0 if u.uid == owner.uid else 1, u.slot, u.uid))[:1]
    elif selector == "敌阵气势最高1位":           # 并列按格子、uid
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = sorted(alive, key=lambda u: (-u.vigour, u.slot, u.uid))[:1]
    elif selector == "敌阵双攻最高":
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        def double_attack(unit):
            values = [unit.stat(name) for name in ("超物攻", "超魔攻")]
            return max((value for value in values if value is not None), default=0)
        picked = sorted(alive, key=lambda u: (-double_attack(u), u.slot, u.uid))[:1]
    elif selector == "攻击者同横排首位":
        actor = ctx.get("actor")
        row = actor.slot % 3 if actor is not None else None
        in_row = [u for u in units.values() if row is not None and u.team == actor.team
                  and u.alive and u.slot % 3 == row]
        chosen = _row_position(in_row, True)
        picked = [] if chosen is None else [chosen]
    elif selector == "敌阵神通灵师":
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive
                         and isinstance(u.spec.get("psychic"), dict) and bool(u.spec["psychic"])
                         and u.element in GOD_ELEMENTS), key=lambda u: (u.slot, u.uid))
    elif selector in ("己阵神平衡或神盾通灵师", "己阵神攻或神速通灵师"):
        owner = ctx.get("owner")
        allowed = ("神平衡", "神盾") if selector == "己阵神平衡或神盾通灵师" else ("神攻", "神速")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == ctx["team"] and u.alive
             and isinstance(u.spec.get("psychic"), dict) and bool(u.spec["psychic"])
             and base_job(u.spec.get("job")) in allowed), key=lambda u: (u.slot, u.uid))
    elif selector in ("己阵其他存活极限战斗力最低1位", "己阵其他存活极限战斗力最高1位"):
        actor = ctx.get("actor")
        excluded = actor.uid if actor is not None else getattr(ctx.get("owner"), "uid", None)
        candidates = [u for u in units.values() if u.team == ctx["team"] and u.alive and u.uid != excluded]

        reverse = selector.endswith("最高1位")
        ordered = _whiteboard_power_order(candidates, highest=reverse, ctx=ctx)
        if ordered is not None:
            picked = ordered[:1]

        def power(u):
            return _power_value(u) if _power_value(u) is not None else 0
        if ordered is None:
            if candidates and all(_power_value(u) is None for u in candidates):
                _report_power_missing(ctx)          # 候选全部缺极限战斗力：退回按格子（0 当量）
            picked = sorted(candidates, key=lambda u: ((-power(u) if reverse else power(u)), u.slot, u.uid))[:1]
    elif selector == "敌阵极限战斗力最高神攻或神速优先":
        if ctx.get("owner") is None:
            picked = []
        else:
            candidates = [u for u in units.values() if u.team != ctx["team"] and u.alive]
            preferred = [u for u in candidates if base_job(u.spec.get("job")) in ("神攻", "神速")]
            pool = preferred or candidates
            ordered = _whiteboard_power_order(pool, highest=True, ctx=ctx)
            if ordered is not None:
                picked = ordered[:1]
            else:
                def power(u):
                    return _power_value(u) if _power_value(u) is not None else 0
                if pool and all(_power_value(u) is None for u in pool):
                    _report_power_missing(ctx)      # 候选全部缺极限战斗力：退回按格子（0 当量）
                picked = sorted(pool, key=lambda u: (-power(u), u.slot, u.uid))[:1]
    elif selector == "己阵气势最高神攻":
        alive = [u for u in units.values() if u.team == ctx["team"] and u.alive
                 and base_job(u.spec.get("job")) == "神攻"]
        picked = sorted(alive, key=lambda u: (-u.vigour, u.slot, u.uid))[:1]
    elif selector == "施放者":
        caster_uid = (ctx.get("params") or {}).get("caster")
        picked = [units.get(caster_uid)]
    elif selector == "状态给予者":
        # 「发放这份状态的单位」（第 4 批 G2）：动态绑定 activate_on_gain 词条时，add_status 用
        # status.giver 填 caster 参数；给予者已死亡时选不到人（[无极灵力] 的效果针对存活的元素极）。
        caster_uid = (ctx.get("params") or {}).get("caster")
        giver = units.get(caster_uid) if isinstance(caster_uid, str) else None
        picked = [giver] if giver is not None and giver.alive else []
    elif selector == "敌阵与施放者同格":
        caster_uid = (ctx.get("params") or {}).get("caster")
        caster = units.get(caster_uid)
        picked = [] if caster is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive and u.slot == caster.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector == "己阵随机2位神攻":
        candidates = [u for u in units.values() if u.team == ctx["team"] and u.alive
                      and base_job(u.spec.get("job")) == "神攻"]
        picked = _random_pick(ctx, candidates, 2)
    elif selector == "己阵优先神攻极限战斗力最高1位":
        # 只在存活神攻里选；没有神攻时不选任何人（精灵试用 trial-27 B1：极与阿瑞斯都不是神攻，
        # 阿瑞斯超杀后谁也没获得[连携储备]）。缺极限战斗力的按 0 计、再按格子（待验证）；
        # 部分缺战力且存在白板级已知战力时按 E 系列 F 的白板规则排。
        attackers = [u for u in units.values() if u.team == ctx["team"] and u.alive
                     and base_job(u.spec.get("job")) == "神攻"]
        ordered = _whiteboard_power_order(attackers, highest=True, ctx=ctx)
        if ordered is not None:
            picked = ordered[:1]
        else:
            def power(u):
                return _power_value(u) if _power_value(u) is not None else 0
            if attackers and all(_power_value(u) is None for u in attackers):
                _report_power_missing(ctx)          # 候选全部缺极限战斗力：退回按格子（0 当量）
            picked = sorted(attackers, key=lambda u: (-power(u), u.slot, u.uid))[:1]
    elif selector == "自身及契约精灵":
        owner = ctx.get("owner")
        picked = [] if owner is None else [owner] + sorted(
            (u for u in units.values() if (u.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
             and u.spec["relation"].get("owner") == owner.uid), key=lambda u: (u.slot, u.uid))
    elif selector == "双方全体":
        # 「令双方获得[X]」：敌我双方全部存活单位（女仆助力·茜茜）
        picked = sorted(units.values(), key=lambda u: (u.team, u.slot, u.uid))
    elif selector == "自身及身前1位存活精灵":
        # 「令自身和相邻1位精灵（优先选择身前精灵）」（王者超神 7225 超杀）：先取同横排纵深 −1 的存活队友，
        # 没有则取同纵列上下相邻（同纵深、横排相差 1，即格子编号差 1）的存活队友，格子编号小者优先；都没有时只给自己
        owner = ctx.get("owner")
        picked = [owner] if owner is not None else []
        if owner is not None:
            front = sorted((u for u in units.values() if u.team == owner.team and u.alive
                            and u.slot % 3 == owner.slot % 3 and u.slot // 3 == owner.slot // 3 - 1),
                           key=lambda u: (u.slot, u.uid))[:1]
            if not front:
                front = sorted((u for u in units.values() if u.team == owner.team and u.alive
                                and u.slot // 3 == owner.slot // 3 and abs(u.slot - owner.slot) == 1),
                               key=lambda u: (u.slot, u.uid))[:1]
            picked.extend(front)
    elif selector == "敌阵同横排最前和最后":        # 「敌阵同横排站位最前和最后的精灵分别获得…」（香颂 7210 天命）：同横排取纵深最小与最大各 1 位
        owner = ctx.get("owner")
        picked = []
        if owner is not None:
            in_row = [u for u in units.values() if u.team != owner.team and u.alive
                      and u.slot % 3 == owner.slot % 3]
            for first in (True, False):
                chosen = _row_position(in_row, first)
                if chosen is not None and chosen not in picked:
                    picked.append(chosen)
    elif selector == "己阵与自身同神属性优先身前1位":
        picked = same_element_adjacent(ctx, units, 1)
    elif selector == "己阵下1位出手的神攻精灵":
        # 「己阵下1位出手的神攻精灵」（艾希 7505 超杀）：己方常规出手队列里下一个神攻单位
        owner, engine = ctx.get("owner"), ctx.get("engine")
        picked = []
        if owner is not None and engine is not None:
            for uid in list(getattr(engine.queue, "queues", {}).get(owner.team, ())):
                unit = units.get(uid)
                if unit is not None and unit.alive and base_job(unit.spec.get("job")) == "神攻":
                    picked = [unit]
                    break
    elif selector == "自身与己阵下1位相同神属性存活精灵":
        # 「令自身与己阵下1位相同神属性的存活精灵获得[焚烬封魔]」（炎龙侠 7004 超杀）：
        # 持有者 + 己方出手队列里下一个与持有者神属性相同的存活单位；找不到符合条件的队友时只给自己（待验证）
        owner, engine = ctx.get("owner"), ctx.get("engine")
        picked = [owner] if owner is not None else []
        if owner is not None and engine is not None and owner.element is not None:
            for uid in list(getattr(engine.queue, "queues", {}).get(owner.team, ())):
                unit = units.get(uid)
                if (unit is not None and unit.alive and unit.uid != owner.uid
                        and str(unit.element) == str(owner.element)):
                    picked = [owner, unit]
                    break
    elif selector == "拥有者及契约精灵":
        # 「令自身与自身的契约精灵获得[X]」（末炎 7136 天命）：持有者 + 它的契约/召唤单位（含已死亡）
        owner = ctx.get("owner")
        picked = [] if owner is None else [owner] + sorted(
            (u for u in units.values() if (u.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
             and (u.spec.get("relation") or {}).get("owner") == owner.uid), key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵灵初香颂":
        # 「敌阵灵初香颂」（[幻奏迷心]效果 3 的伤害来源）：敌方存活的该本体单位（皮肤按本体归一）
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive
                         and _race_ids(u) & _SCENT_RACES), key=lambda u: (u.slot, u.uid))
    elif _SAME_ELEMENT_ADJACENT_SELECTOR.fullmatch(selector):
        count = int(_SAME_ELEMENT_ADJACENT_SELECTOR.fullmatch(selector).group(1))
        picked = same_element_adjacent(ctx, units, count)
    elif selector == "己阵上1位出手的精灵":
        # 「己阵上1位出手的精灵」（[命运之轮]）：本方最近一次出手的其他单位（不含持有者自己）
        owner, engine = ctx.get("owner"), ctx.get("engine")
        picked = []
        if owner is not None and engine is not None:
            recent = [uid for uid in getattr(engine, "team_action_history", {}).get(owner.team, ())
                      if uid != owner.uid and uid in units]
            if recent:
                picked = [units[recent[-1]]]
    elif selector == "自身同纵列其他存活":
        # 「自身同纵列的其他精灵」（[冥翼诅咒]）：与持有者同一阵营、同纵深（slot // 3 相同，即同一纵列）的
        # 其他存活单位，横排不限；按格子编号排序
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.alive and u.uid != owner.uid and u.team == owner.team
             and u.slot // 3 == owner.slot // 3), key=lambda u: (u.slot, u.uid))
    elif _SELF_AND_STATUS_HOLDERS.fullmatch(selector):
        # 「令自身与[爱侣]精灵获得…」（恋人 7255 超杀）：持有者 + 己阵持有该状态的存活精灵（含自己时去重）
        name = _SELF_AND_STATUS_HOLDERS.fullmatch(selector).group(1)
        owner, statuses = ctx.get("owner"), ctx.get("statuses")
        picked = [owner] if owner is not None else []
        if owner is not None and statuses is not None:
            picked.extend(u for u in sorted(units.values(), key=lambda x: (x.slot, x.uid))
                          if u.team == owner.team and u.alive and u.uid != owner.uid
                          and statuses.has(u.uid, name))
    elif selector == "自身身后神攻1位":
        # 「令身后最前1位神攻精灵获得…」（夕 7410 天命）：与持有者同横排、纵深更大的己方神攻存活单位，
        # 取纵深最小（最靠前）的 1 位
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.slot % 3 == owner.slot % 3 and u.slot // 3 > owner.slot // 3
             and base_job(u.spec.get("job")) == "神攻"),
            key=lambda u: (u.slot // 3, u.slot, u.uid))[:1]
    elif selector == "自身同横排使用的精灵中双防最大值最低的其他1位精灵":
        # 「自身同横排使用的精灵中双防最大值最低的其他1位精灵」（阿特拉斯类写法）：
        # 与「同横排双防最大值最低其他N位」同一口径
        owner = ctx.get("owner")
        def row_defense_one(unit):
            return max(unit.stat("超物防") or 0, unit.stat("超魔防") or 0)
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
             and u.slot % 3 == owner.slot % 3), key=lambda u: (row_defense_one(u), u.slot, u.uid))[:1]
    elif selector == "敌阵与自身站位相同的精灵":
        # 「敌阵与自身站位相同的精灵」（[命运审判]的灵力枷锁对象，等同「敌阵与自身同站位」）
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive and u.slot == owner.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector == "行动者同横排末位":
        # 「令目标所在横排站位最后的精灵…」（梵天 7185 超杀）：「目标」是本次受击单位；取与该目标同阵营、
        # 同横排（slot % 3）的存活单位里纵深最大的 1 位。时机没有 target 时退回行动者/持有者。
        who = ctx.get("target") or ctx.get("actor") or ctx.get("owner")
        picked = []
        if who is not None:
            in_row = [u for u in units.values() if u.team == who.team and u.alive
                      and u.slot % 3 == who.slot % 3]
            chosen = _row_position(in_row, False)
            picked = [] if chosen is None else [chosen]
    elif selector == "敌阵本大回合未出手1位":
        # 「敌阵每有1位…当前大回合未出手的精灵」（[最速之矛]）：敌方常规队列里仍未出手的第 1 位
        engine = ctx.get("engine")
        picked = []
        if engine is not None:
            for uid in list(getattr(engine.queue, "queues", {}).get(1 - ctx["team"], ())):
                unit = units.get(uid)
                if unit is not None and unit.alive:
                    picked = [unit]
                    break
    elif _SAME_ROW_DEFENSE_SELECTOR.fullmatch(selector):
        # 「同横排双防最大值最低的其他N位」：与持有者同横排、按 max(超物防, 超魔防) 升序取 N 位（不含持有者）
        owner = ctx.get("owner")
        count = int(_SAME_ROW_DEFENSE_SELECTOR.fullmatch(selector).group(1))
        def row_defense(unit):
            return max(unit.stat("超物防") or 0, unit.stat("超魔防") or 0)
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
             and u.slot % 3 == owner.slot % 3), key=lambda u: (row_defense(u), u.slot, u.uid))[:count]
    elif _ENEMY_SAME_ROW_EDGE_SELECTOR.fullmatch(selector):
        # 「敌阵与自身同横排站位最前/最后的N位」：与持有者同横排的敌方存活单位，取纵深最小/最大
        match = _ENEMY_SAME_ROW_EDGE_SELECTOR.fullmatch(selector)
        edge, count = match.group(1), int(match.group(2))
        owner = ctx.get("owner")
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team != owner.team and u.alive
                                               and u.slot % 3 == owner.slot % 3]
        if edge == "最前":
            picked = sorted(candidates, key=lambda u: (u.slot // 3, u.slot, u.uid))[:count]
        else:
            picked = sorted(candidates, key=lambda u: (-(u.slot // 3), -u.slot, u.uid))[:count]
    elif _ENEMY_SAME_COLUMN_SELECTOR.fullmatch(selector):
        # 「敌阵与自身同纵列的存活精灵」：与持有者同纵列（slot // 3 相同）的敌方存活单位
        match = _ENEMY_SAME_COLUMN_SELECTOR.fullmatch(selector)
        exclude_owner = match.group(1) is not None
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive
             and u.slot // 3 == owner.slot // 3 and (not exclude_owner or u.uid != owner.uid)),
            key=lambda u: (u.slot, u.uid))
    # ---- 2026-11-23 · 20261120 批次（规格 §3.3，S1–S11 + 另需 4 个）----
    elif selector == "自身与己阵灵初王者阿瑞斯":
        # 「令灵初王者阿瑞斯与自身获得[女仆助力·潘多拉]」（潘多拉 7618 天命「令双方获得」）：
        # 持有者 + 己阵本体 7616 的单位（存活优先），最多 2 位
        owner = ctx.get("owner")
        picked = [] if owner is None else [owner]
        if owner is not None:
            mates = sorted((u for u in units.values() if u.team == owner.team and u.alive
                            and u.uid != owner.uid and _race_ids(u) & {7616}),
                           key=lambda u: (u.slot, u.uid))
            picked = ([owner] if owner.alive else []) + mates[:1]
    elif selector == "己阵神幻精灵":
        # 「令己阵所有神幻精灵获得400点[格挡之力]」（正义 7684 超杀）：当前属性 28（元素技变色之后）
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and str(u.element) == "28"), key=lambda u: (u.slot, u.uid))
    elif selector == "自身同横排其他1位神幻或神无极":
        # 「令自身同横排的其他1位神幻、神无极精灵（优先选择站位最前的）获得1次[连携]」（诺雅 7692 超杀）
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
             and u.slot % 3 == owner.slot % 3 and str(u.element) in ("28", "27")),
            key=lambda u: (u.slot // 3, u.slot, u.uid))[:1]
    elif selector == "己阵生命值最低1位灵初龙脉梵天":
        # 「令生命值最低的1位灵初龙脉梵天恢复…」（梵天 7686 超杀 307686）：本体 raceId 7686 的存活单位
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and _race_ids(u) & {7686}), key=lambda u: (u.hp, u.slot, u.uid))[:1]
    elif selector == "己阵生命值最低1位灵初王者龙":
        # 「令生命值最低的1位灵初王者龙恢复…」（龙尊 7666 超杀 207666）：本体 7666 的存活单位按当前
        # 生命升序取 1 位（分身同 raceId；「生命值最低」取当前生命值而非比例，与梵天 7686 同口径）
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and _race_ids(u) & {7666}), key=lambda u: (u.hp, u.slot, u.uid))[:1]
    elif selector == "己阵下1位存活灵初王者龙":
        # 「令下1位存活的灵初王者龙获得[隐身]」（[王者之刃]转让）：己阵本体 7666 的存活单位，
        # 按 (slot, uid) 排序取持有者之后的第 1 位，到末尾从头找（与「己阵下1位存活精灵」同一口径）
        owner = ctx.get("owner")
        dragons = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                          and _race_ids(u) & {7666}), key=lambda u: (u.slot, u.uid))
        picked = []
        if dragons:
            index = next((i for i, u in enumerate(dragons)
                          if owner is not None and u.uid == owner.uid), -1)
            picked = [dragons[(index + 1) % len(dragons)]]
    elif selector == "己阵指定神属性精灵":
        # 元素技「令己阵所有<神属性>精灵…」：按当前属性（元素技变色之后）筛，
        # 属性由 filter {"element": "28"} 给出（2026-11-23 与 element 约定）
        wanted = (filt or {}).get("element")
        if wanted is None:
            if ctx.get("engine") is not None:
                ctx["engine"].unsupported("选择器「己阵指定神属性精灵」缺少 filter.element", "元素技")
            picked = []
        else:
            picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                             and str(u.element) == str(wanted)), key=lambda u: (u.slot, u.uid))
    elif selector == "己阵死亡神幻精灵1位":
        # 「令1位死亡的神幻精灵恢复…」（[幻月绽星] 507692）：己阵已死亡、属性 28，按 (slot, uid) 取 1
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and not u.alive
                         and str(u.element) == "28"), key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "己阵各横排站位最前的女性精灵":
        # 「己阵各横排站位最前的女性精灵获得1次[浮光回响]」（英雄技 307056）：
        # 按 x = slot % 3 分组（B3 裁定前保持既有「横排」口径），每组取 (纵深, slot) 最小的女性存活单位
        best = {}
        for unit in units.values():
            if unit.team != ctx["team"] or not unit.alive or unit.spec.get("sex") != "女":
                continue
            row = unit.slot % 3
            current = best.get(row)
            if current is None or (unit.slot // 3, unit.slot, unit.uid) < (
                    current.slot // 3, current.slot, current.uid):
                best[row] = unit
        picked = sorted(best.values(), key=lambda u: (u.slot, u.uid))
    elif selector == "己阵站位最前的3位存活神平衡精灵":
        # 「站位最前的3位存活神平衡精灵获得1次[裂空炎狱]」（英雄技 306553）
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and base_job(u.spec.get("job")) == "神平衡"),
                        key=lambda u: (u.slot // 3, u.slot, u.uid))[:3]
    elif selector == "己阵首位神通灵师":
        # 「令己阵首位神通灵师获得400点[格挡之力]」（英雄技 307006）：己阵存活通灵师里 slot 最小
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and isinstance(u.spec.get("psychic"), dict) and bool(u.spec["psychic"])),
                        key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "己阵第1纵列所有精灵":
        # 「令己阵第1纵列的所有精灵获得[狂沙敕令]」（英雄技 306916）：slot // 3 == 0
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and u.slot // 3 == 0), key=lambda u: (u.slot, u.uid))
    elif selector == "己阵极限战斗力最高的2位精灵":
        # 「己阵极限战斗力最高的2位精灵分别获得1次[圣庭之种]」（英雄技 307217），含授予者自己
        candidates = [u for u in units.values() if u.team == ctx["team"] and u.alive]
        ordered = _whiteboard_power_order(candidates, highest=True, ctx=ctx)
        if ordered is None:
            if candidates and all(_power_value(u) is None for u in candidates):
                _report_power_missing(ctx)
            ordered = sorted(candidates, key=lambda u: (
                -(_power_value(u) if _power_value(u) is not None else 0), u.slot, u.uid))
        picked = ordered[:2]
    elif selector == "自身同横排双攻最大值最高1位":
        # 「己阵精灵恢复生命值后，令自身同横排精灵中双攻最大值最高1位获得[果宝七星剑]」（英雄技 307690）：
        # 2026-11-27 真机 3 场铁证（v27-d2-2 #015→#017、v27-r2-d-1 #028→#031、v27-r2-d-2 #026→#028）：
        # 「自身」指本次「回血后」的被治疗精灵（ctx["target"]），不是英雄技授予者 7690（ctx["owner"]）；
        # 无 target 时退回 owner。含被治疗者自己。
        anchor = ctx.get("target") or ctx.get("owner")
        def _pair_attack(unit):
            return max(unit.stat("超物攻") or 0, unit.stat("超魔攻") or 0)
        picked = [] if anchor is None else sorted(
            (u for u in units.values() if u.team == anchor.team and u.alive
             and u.slot % 3 == anchor.slot % 3),
            key=lambda u: (-_pair_attack(u), u.slot, u.uid))[:1]
    elif selector == "目标身后1位精灵":
        # 「令目标身后1位精灵受到[溅射伤害·50%]」（[果宝七星剑]）：同一横排、纵深 + 1 的那一格
        target = ctx.get("target")
        picked = []
        if target is not None and target.slot + 3 <= 8:
            behind = target.slot + 3
            candidates = [u for u in units.values() if u.team == target.team and u.alive
                          and u.slot == behind]
            picked = sorted(candidates, key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "己阵首位灵初王者诺雅":
        # 「令己阵首位灵初王者诺雅获得[连携]；若已死亡则改为恢复其 100 万点生命值」（[浮光回响]）
        picked = sorted((u for u in units.values() if u.team == ctx["team"]
                         and _race_ids(u) & {7056}), key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "己阵气势最高1位灵初龙脉梵天":
        # 「气势最高1位灵初龙脉梵天」（英雄技 307686）
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and _race_ids(u) & {7686}),
                        key=lambda u: (-u.vigour, u.slot, u.uid))[:1]
    elif _ENEMY_HIGHEST_HP_SELECTOR.fullmatch(selector):
        count = int(_ENEMY_HIGHEST_HP_SELECTOR.fullmatch(selector).group(1))
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (-u.max_hp, u.slot, u.uid))[:count]
    elif _ENEMY_HIGHEST_CURRENT_HP_SELECTOR.fullmatch(selector):
        # 「敌阵生命值最高N位精灵」：按**当前 hp**（不是生命值上限）降序；受伤后目标会切换
        count = int(_ENEMY_HIGHEST_CURRENT_HP_SELECTOR.fullmatch(selector).group(1))
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (-u.hp, u.slot, u.uid))[:count]
    elif _OWN_ADJACENT_TRANSFORMED_SELECTOR.fullmatch(selector):
        # 「己阵与自身相邻的随机N位处于变身状态的存活精灵」（7712/7704 天命）
        count = int(_OWN_ADJACENT_TRANSFORMED_SELECTOR.fullmatch(selector).group(1))
        owner = ctx.get("owner")
        picked = []
        if owner is not None:
            candidates = [u for u in units.values()
                          if u.team == owner.team and u.alive and u.uid != owner.uid
                          and abs((u.slot % 3) - (owner.slot % 3))
                          + abs((u.slot // 3) - (owner.slot // 3)) == 1
                          and any(ctx.get("statuses") is not None
                                  and ctx["statuses"].has(u.uid, name) for name in TRANSFORMED_STATUSES)]
            picked = _random_pick(ctx, candidates, count)
    elif lowest_health is not None:
        living_only = lowest_health.group(1) is not None
        count = int(lowest_health.group(2))
        candidates = (u for u in units.values() if u.team == ctx["team"] and (u.alive or not living_only))
        picked = sorted(candidates, key=lambda u: (u.hp if u.alive else 0, u.slot, u.uid))[:count]
    elif same_column_lowest is not None:
        # 「己阵同纵列精灵中生命值最低的N位」：与持有者同纵列（slot // 3）的己阵单位里按当前生命升序
        living_only = same_column_lowest.group(1) is not None
        count = int(same_column_lowest.group(2))
        owner = ctx.get("owner")
        candidates = [] if owner is None else [
            u for u in units.values() if u.team == owner.team
            and u.slot // 3 == owner.slot // 3 and (u.alive or not living_only)]
        picked = sorted(candidates, key=lambda u: (u.hp if u.alive else 0, u.slot, u.uid))[:count]
    else:
        mine = selector.startswith("己阵")
        picked = sorted((u for u in units.values() if (u.team == ctx["team"]) == mine),
                        key=lambda u: (u.slot, u.uid))
    include_dead = (selector in ("自身神使", "自身异灵", "自身天觉契约精灵", "己阵事件目标以外随机3位", "自身及契约精灵生命比例较低1位",
                                 "己阵死亡神幻精灵1位", "己阵首位灵初王者诺雅",
                                 # 「己阵/敌阵生效通灵师」是「该队通灵师」这个**身份**，不是场上存活单位：
                                 # 官方通灵控制状态原文只要求发放者存活（各词条 if 里写了 owner.alive），
                                 # 接收方阵亡照样能收到（11-25-13-22 记录 31：0:2138 已阵亡仍拿到
                                 # 30183[命运渺远]；带存活过滤会让[诛命之力]两次发放全落空）。
                                 "己阵生效通灵师", "敌阵生效通灵师")
                    or _DEAD_HIGHEST_HP_SELECTOR.fullmatch(selector) is not None
                    or _DEAD_FULL_VIGOUR_FRONT_SELECTOR.fullmatch(selector) is not None
                    or _LOWEST_HEALTH_PRIORITY_SELECTOR.fullmatch(selector) is not None
                    or _OWN_RANDOM_ELEMENT_SELECTOR.fullmatch(selector) is not None
                    or (lowest_health is not None and lowest_health.group(1) is None)
                    or (same_column_lowest is not None and same_column_lowest.group(1) is None))
    picked = [u for u in picked if u is not None and
              (u.alive or (explicit and u.uid in allow_dead) or include_dead)]
    picked = _filter_picked(picked, filt, ctx)
    team_job = {"己阵神速": "神速", "己阵神攻": "神攻", "己阵神平衡": "神平衡", "己阵神盾": "神盾"}.get(selector)
    if team_job is not None:
        picked = [u for u in picked if base_job(u.spec.get("job")) == team_job]
    if selector == "己阵站位最前":
        picked = picked[:1]
    return [u.uid for u in picked]


def _target_row_index(ctx, owner):
    """「敌阵同横排」取哪一横排：同一次事件里 team.row_element_count_gte 达标时，优先用**达标排**。

    官方原文（元素技 507688 / 507549）：「若己阵一横排使用的<神属性>精灵数量大于等于N位，
    则令**敌阵同横排**首位精灵…」——「同横排」指达标的那一横排（2026-11-23 M3 · G1a/G1b 纠正：
    此前一律取施放者所在横排，达标排 ≠ 施放者排时会打错人）。

    多排同时达标时原文没写取值顺序 ⇒【推定·待验证】：优先含持有者（施放者）的达标排，
    否则取 x 索引最小的达标排。ctx 里没有达标排信息（其余插件、y 轴、单独调用选择器）时
    保持旧口径：持有者所在横排。
    """
    fallback = owner.slot % 3
    info = ctx.get("row_element_rows")
    if not isinstance(info, dict) or info.get("axis") != "x":
        return fallback
    rows = [row for row in (info.get("rows") or ()) if isinstance(row, int)]
    if not rows:
        return fallback
    return fallback if fallback in rows else min(rows)


def _row_position(units, first):
    """取同一横排最前或最后的存活单位；同格时按 uid 升序取第一个。"""
    if not units:
        return None
    if first:
        return min(units, key=lambda unit: (unit.slot // 3, unit.uid))
    deepest = max(unit.slot // 3 for unit in units)
    return min((unit for unit in units if unit.slot // 3 == deepest), key=lambda unit: unit.uid)


def same_element_adjacent(ctx, units, count):
    """「与自身相邻且相同神属性的精灵（优先选择身前精灵）」：上下左右相邻的格子（同横排纵深 ±1，
    或同纵深横排 ±1）里神属性相同的己方存活单位；身前（同横排纵深 −1）优先，其余按格子编号排序。"""
    owner = ctx.get("owner")
    if owner is None:
        return []
    element = str(owner.element)
    front = owner.slot - 3 if owner.slot // 3 > 0 else None
    adjacent = {front}
    if owner.slot // 3 < 2:
        adjacent.add(owner.slot + 3)
    for step in (-1, 1):
        if 0 <= owner.slot + step and (owner.slot + step) // 3 == owner.slot // 3:
            adjacent.add(owner.slot + step)
    adjacent.discard(None)
    candidates = [u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
                  and u.slot in adjacent and str(u.element) == element]
    return sorted(candidates, key=lambda u: (u.slot != front, u.slot, u.uid))[:count]
