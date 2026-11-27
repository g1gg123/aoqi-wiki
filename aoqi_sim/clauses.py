"""技能子句翻译器：把固定句式的子句翻成插件触发器（设计见 docs/superpowers/specs/2026-10-03-clause-translator-design.md）。

只翻译能确定含义的写法：子句中任何一部分不认识，整条返回 None，留在「未建模」里，不猜测。
翻译结果一律标为「待验证」。
"""
import re
import copy

from .skills import PARAM_SCALE, parse_param
from .stat import FALLBACK_NONE, FALLBACK_PARAMS, FALLBACK_REPLACE
from .jobs import BASE_JOBS
from .mods import ULTIMATE_COUNTER
from .status import ACCUMULATE_DURATION_STATUSES, PER_ACTION, REMOVE_ON_UNBLOCKED_HIT, VALUE_KEYED

# 「出手后」映射到引擎的「出手结算后」：基础气势（超杀清零）与「持续N次出手」的递减都在「出手后」钩子之后，
# 技能文字里的出手后效果应在它们之后生效（与雷 race6986 的处理一致）。
# 「通灵后」由重放识别出通灵事件后触发引擎时机「通灵」（见 aoqi_sim/replay.py 的 psychic_events）。
_TIMINGS = (
    (re.compile(r"^首次死亡后$"), "首次死亡"),
    # 「攻击或受到攻击后」（[凛冬灵力]）：持有者出手后与受到攻击后各触发一次
    (re.compile(r"^攻击或受到攻击后$"), "受击后"),
    (re.compile(r"^敌阵精灵出手后或死亡后$"), "出手结算后"),
    # 「每个大回合开始时触发（持续3个大回合）」（噩礼丝 7228 天命）：大回合开始时机 + round.lte
    (re.compile(r"^己阵神速精灵触发闪避后$"), "闪避后"),
    (re.compile(r"^每个大回合开始时触发（持续(\d+)个大回合）$"), "大回合开始"),
    (re.compile(r"^首次受到攻击后$"), "受击后"),
    (re.compile(r"^自身首次出手后$"), "出手结算后"),
    (re.compile(r"^首次出手前$"), "出手前"),
    (re.compile(r"^己阵精灵触发暴击后$"), "受击后"),
    (re.compile(r"^敌阵同横排的精灵都死亡时$"), "首次死亡"),
    (re.compile(r"^恢复生命值后或获得\[灵力枷锁\]后$"), "回血后"),
    (re.compile(r"^攻击后或受到攻击后$"), "受击后"),
    (re.compile(r"^累计释放(\d+)次超杀后$"), "出手结算后"),
    (re.compile(r"^第(\d+)、(\d+)个大回合开始时$"), "大回合开始"),
    (re.compile(r"^攻击前$"), "攻击前"),
    (re.compile(r"^受到攻击前$"), "攻击前"),
    (re.compile(r"^完整出手后$"), "出手结算后"),
    (re.compile(r"^己阵完整回合结束后$"), "完整回合结束后"),
    (re.compile(r"^首次通灵时$"), "通灵"),
    (re.compile(r"^后续通灵时$"), "通灵"),
    (re.compile(r"^通灵时$"), "通灵"),
    (re.compile(r"^释放超杀后$"), "出手结算后"),
    (re.compile(r"^通灵后$"), "通灵"),
    (re.compile(r"^出手后$"), "出手结算后"),
    (re.compile(r"^出手前$"), "出手前"),
    (re.compile(r"^受到攻击后$"), "受击后"),
    (re.compile(r"^受到伤害后$"), "受击后"),
    (re.compile(r"^攻击后$"), "受击后"),
    (re.compile(r"^攻击属性克制的目标后$"), "受击后"),
    (re.compile(r"^首次受到伤害后$"), "受击后"),
    (re.compile(r"^己阵与敌阵精灵死亡后$"), "首次死亡"),
    (re.compile(r"^完整回合结束后$"), "完整回合结束后"),
    (re.compile(r"^进入战斗时$"), "开战"),
    (re.compile(r"^大回合开始时$"), "大回合开始"),
    (re.compile(r"^每个大回合开始时$"), "大回合开始"),
    (re.compile(r"^击杀目标后$"), "击杀"),
    (re.compile(r"^前(\d+)个大回合开始时$"), "大回合开始"),
    (re.compile(r"^第(\d+)个大回合开始时$"), "大回合开始"),
)
# 主语 + 动词 → 选择器
_SUBJECTS = (
    ("灵初白骑士获得", "自身"),
    ("令灵初正理获得", "自身"),
    # ---- 第 2 批 C2 新增（注意：这几条要在通用「令自身与自身的契约精灵获得」之前，先到先匹配）----
    ("令自身与自身存活的契约精灵获得", "自身及契约精灵"),
    ("令敌阵同横排站位最前和最后的精灵分别获得", "敌阵同横排最前和最后"),
    ("令敌阵同横排所有精灵获得", "敌阵同横排全体"),
    ("令自身和相邻1位精灵（优先选择身前精灵）获得", "自身及身前1位存活精灵"),
    ("令与自身相邻且相同神属性的1位精灵（优先先择身前精灵）获得", "己阵与自身同神属性优先身前1位"),
    ("令己阵下1位出手的神攻精灵获得", "己阵下1位出手的神攻精灵"),
    ("令攻击目标所在横排所有精灵合计获得", "目标同横排存活单位"),
    ("令敌阵生命值上限最高的存活精灵获得", "敌阵生命值上限最高1位存活精灵"),
    ("令敌阵同横排的首位存活精灵获得", "敌阵同横排首位"),
    ("令己阵所有神攻精灵获得", "己阵神攻"),
    ("并令身后最前1位神攻精灵获得", "自身身后神攻1位"),
    ("令身后最前1位神攻精灵获得", "自身身后神攻1位"),
    ("令己阵所有神攻精灵获得", "己阵神攻"),
    ("灵初王者超神获得", "自身"),
    ("令灵初王者超神获得", "自身"),
    ("灵初亚咪获得", "自身"),
    ("令灵初恋人获得", "自身"),
    ("令灵初梵天获得", "自身"),
    ("令灵初噩礼丝获得", "自身"),
    ("灵初噩礼丝获得", "自身"),
    ("灵初金玉获得", "自身"),
    ("令自身与自身存活的契约精灵获得", "自身及契约精灵"),
    ("令身前相邻站位的女性精灵获得", "身前相邻女性"),
    ("令敌阵同横排双攻最大值最高的1位精灵获得", "敌阵同横排双攻最高"),
    ("令目标同横排生命上限最低且存活的1位精灵获得", "目标同横排生命上限最低1位"),
    ("令自身同横排生命值上限最高的1位存活精灵获得", "自身同横排生命值上限最高1位"),
    ("令自身的赋能目标获得", "赋能目标"),
    ("令其获得", "赋能目标"),
    ("令敌阵下1位出手的精灵获得", "敌阵下1位出手"),
    ("令自身所在横排站位最前的神速精灵获得", "自身横排最前神速"),
    ("令己阵存活终湮神获得", "己阵存活终湮神"),
    ("令敌阵与自身站位相同的精灵获得", "敌阵与自身同站位"),
    ("令敌阵与自身同站位的精灵获得", "敌阵与自身同站位"),
    ("令敌阵首位精灵获得", "敌阵首位"),
    ("令目标所在横排双攻最大值最高的1位精灵获得", "目标所在横排双攻最高1位"),
    ("令目标同横排气势最高的1位存活精灵获得", "目标同横排气势最高1位"),
    ("令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得", "同横排双防最大值最低其他1位"),
    ("令敌阵使用的精灵中存活且极限战斗力最低的1位获得", "敌阵存活极限战斗力最低1位"),
    ("令己阵生命值上限最高的1位精灵获得", "己阵生命值上限最高1位"),
    ("令自身与同横排生命值最低1位其他精灵获得", "自身与己阵同行生命值最低其他1位"),
    ("令己阵各横排首位精灵获得", "己阵各横排首位"),
    ("令己阵各横排首位的其他存活精灵获得", "己阵各横排首位其他存活精灵"),
    ("令己阵各横排末位精灵获得", "己阵各横排末位"),
    ("令敌阵同横排站位最前的1位精灵获得", "敌阵同横排首位"),
    ("令敌阵同横排的首位精灵获得", "敌阵同横排首位"),
    ("令敌阵与自身同横排的首位精灵获得", "敌阵同横排首位"),
    ("令敌阵同横排首位精灵获得", "敌阵同横排首位"),
    ("令敌阵同横排站位最后的1位精灵获得", "敌阵同横排末位"),
    ("令敌阵同横排的末位精灵获得", "敌阵同横排末位"),
    ("令敌阵与自身同横排的末位精灵获得", "敌阵同横排末位"),
    ("令敌阵同横排末位精灵获得", "敌阵同横排末位"),
    ("令己阵与自身同横排和同纵列的精灵获得", "己阵同横排和同纵列"),
    ("令自身与自身的契约精灵获得", "自身及契约精灵"),
    ("令自身及神平衡或神盾契约精灵获得", "自身及神平衡或神盾契约精灵"),
    ("令自身与自身的神平衡或神盾契约精灵获得", "自身及神平衡或神盾契约精灵"),
    ("令自身的神平衡或神盾契约精灵获得", "自身神平衡或神盾契约精灵"),
    ("令自身的神速或神攻契约精灵获得", "自身神速或神攻契约精灵"),
    # 第 3 批 D1：并列写法把职业顺序写反（光明王 6833 天命「神盾或神平衡职业的契约精灵」）
    ("令自身的神盾或神平衡契约精灵获得", "自身神平衡或神盾契约精灵"),
    ("令自身的神攻或神速契约精灵获得", "自身神速或神攻契约精灵"),
    ("令自身与己阵下1位相同神属性的存活精灵获得", "自身与己阵下1位相同神属性存活精灵"),
    ("令自身的契约精灵获得", "自身契约精灵"),
    ("令自身的契约精灵永久获得", "自身契约精灵"),
    ("令自身契约精灵获得", "自身契约精灵"),
    ("令己阵所有神速精灵获得", "己阵神速"), ("令己阵所有神攻精灵获得", "己阵神攻"),
    ("令己阵所有神平衡精灵获得", "己阵神平衡"), ("令己阵所有神盾精灵获得", "己阵神盾"),
    ("令敌阵神通灵师获得", "敌阵神通灵师"),
    ("令敌阵所有精灵获得", "敌阵所有精灵"), ("令敌阵全体精灵获得", "敌阵所有精灵"),
    ("令己阵所有存活精灵获得", "己阵全体"), ("令己阵所有精灵获得", "己阵全体"),
    ("令契约精灵获得", "自身契约精灵"), ("自身获得", "自身"),
    ("令己阵全体精灵获得", "己阵全体"),
    ("令己阵全阵女性精灵获得", "己阵女性目标"),
    ("令己阵女性精灵获得", "己阵女性目标"),
    ("令所有攻击目标获得", "攻击目标全体"),
    ("令所有攻击目标永久获得", "攻击目标全体"),
    ("令自身身后的存活精灵获得", "自身身后存活精灵"),
    ("令非神攻目标获得", "目标非神攻"), ("令神攻目标获得", "目标神攻"),
    ("令攻击目标永久获得", "目标"), ("令目标永久获得", "目标"),
    ("令自身永久获得", "自身"),
    ("令攻击目标获得", "目标"), ("令受击者获得", "目标"), ("令目标获得", "目标"),
    ("令自身获得", "自身"), ("获得", "自身"),
)


def _target_filter(selector):
    """把自然语言选择器映射到既有目标选择器与筛选条件。"""
    if selector == "己阵女性目标":
        return "己阵全体", {"sex": "女"}
    if selector == "己阵各横排首位其他存活精灵":
        # 「令己阵各横排首位的其他存活精灵获得…」（妮卡 6780 天命）：选择器本身就排除持有者
        return "己阵各横排首位其他存活精灵", None
    return selector, None


def _trigger_target(when, cond, selector, effects):
    target, filt = _target_filter(selector)
    trigger = {"when": when, "if": dict(cond), "target": target, "do": effects}
    if filt is not None:
        trigger["filter"] = filt
    return trigger


# 20261120 起官方出现「恢复其X%基础生命值上限的生命值」（6656/6799/7012/7237 等），与「恢复自身X%」同义
_HEAL = re.compile(
    r"^恢复(?:自身|其)?(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值|"
    r"基础生命(?:值)?上限(\d+(?:\.\d+)?)%的生命值)$")
# 「令己阵生命值比例少于等于灵初生神的随机1位其他精灵恢复自身X%基础生命值上限的生命值」（希里欧斯 7110）
_ROW_RATIO_HEAL = re.compile(
    r"^令己阵生命值比例(?:少于等于|不大于|不高于)灵初生神的随机([1-9])位其他精灵"
    r"恢复(?:自身|其)?(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值$")
_LOWEST_HEALTH_HEAL = re.compile(
    r"^令己阵生命值最低的([1-9])位(?:存活|（包含死亡精灵）)?精灵恢复(?:自身|其)"
    r"(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值|基础生命(?:值)?上限(\d+(?:\.\d+)?)%的生命值)$")
# 「令己阵同纵列精灵中生命值最低的2位恢复自身50%基础生命值上限的生命值」（果宝战神 7690 超杀）：
# 范围是同纵列（slot // 3 相同）里生命最低的 N 位；没写「包含死亡精灵」时不复活
_COLUMN_LOWEST_HEAL = re.compile(
    r"^令己阵同纵列精灵中生命值最低的([1-9])位(?:存活|（包含死亡精灵）)?(?:精灵)?恢复(?:自身|其)"
    r"(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值|基础生命(?:值)?上限(\d+(?:\.\d+)?)%的生命值)$")
_LOWEST_HEALTH_SHIELD = re.compile(
    r"^令己阵生命值最低的([1-9])位(?:存活)?精灵获得自身(\d+(?:\.\d+)?)%基础生命值上限的灵盾值$")
_SHIELD = re.compile(
    r"^(?:获得)?(?:自身)?(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的灵盾(?:值)?|"
    r"基础生命值上限(\d+(?:\.\d+)?)%的灵盾(?:值)?)$")
# 「获得100万点灵盾」（光明王 6833 天命给神盾/神平衡契约精灵）：定值灵盾
_FLAT_SHIELD = re.compile(r"^(?:获得)?(\d+(?:\.\d+)?)(万)?点灵盾(?:值)?$")
# 「x点灵盾值（x等于目标持有的[格挡之力]乘以5000）」：按每个目标当前的格挡之力换算（拉斐尔 7012）
_SHIELD_FROM_BLOCK = re.compile(
    r"^(?:并)?(?:获得)?x点灵盾值（x等于目标持有的\[格挡之力\]乘以(\d+)(?:；[^（）]*)?）$")
# 「获得自身N%基础生命值上限的灵盾值、[集中·X]与[Y]（上述所有效果可触发N次）」：并列宾语各自带说明
_PARALLEL_SELF_ENTRY = re.compile(
    r"^(?P<shield>获得(?:自身)?(?:\d+(?:\.\d+)?)%基础生命(?:值)?上限的灵盾值?)"
    r"(?P<sep>、|与)(?P<middle>\[[^\]]+\])（(?P<middle_note>[^（）]*)）"
    r"(?P<sep2>、|与)(?P<last>\[[^\]]+\])（(?P<last_note>[^（）]*)）$")
# 「获得[集中·全体]与[Y]（持续3个敌阵完整回合，可触发3次）」：份额限制同时限制获得次数
_PARALLEL_ENTRY_LIMIT = re.compile(
    r"^(?P<first>\[[^\]]+\])(?P<sep>、|与)(?P<last>\[[^\]]+\])（(?P<note>[^（）]*)）$")
_ALLY_LOWEST_SHIELD = re.compile(
    r"^令己阵生命值最低的([1-9])位(存活)?精灵获得自身(\d+(?:\.\d+)?)%基础生命值上限的灵盾值$")
_ALLY_HIGHEST_SHIELD = re.compile(
    r"^令己阵生命值上限最高的([1-9])位精灵获得自身(\d+(?:\.\d+)?)%基础生命值上限的灵盾值$")
_COND_SELF_HEAL = re.compile(
    r"^若此时生命值(?:小于等于|不高于)生命上限的(\d+(?:\.\d+)?)%，则恢复自身"
    r"(\d+(?:\.\d+)?)%基础生命值上限的生命值$")
_COND_SELF_SHIELD = re.compile(r"^否则获得(\d+(?:\.\d+)?)%基础生命值上限的灵盾值$")
# 「令己阵随机2位神草、神水、神火、神无极精灵获得1次[连携储备]」（灵初天鹰守域 7616 超杀）：
# 随机选人的对象写成「己阵随机N位<属性列表>精灵」，属性用「、」分隔、至少 1 个；
# 翻成选择器「己阵随机2位神草神水神火神无极」（属性名直接连写，见 plugins._OWN_RANDOM_ELEMENT_SELECTOR）
_OWN_RANDOM_ELEMENTS_OBJECT = re.compile(r"^(?:并)?令己阵随机([1-9])位(.+?)精灵获得")
# 「令自身拥有的灵盾值提升至200万点」：把现有灵盾补到目标值（不足才补）
_SHIELD_RAISE = re.compile(r"^令自身拥有的灵盾值提升至(\d+(?:\.\d+)?)(万)?点$")
_DAMAGE_EVENT = re.compile(r"^单次(不少于|大于等于)(\d+(?:\.\d+)?)万的攻击伤害$")
# 「若灵初生神位于第1纵列，则强化至持续6个敌阵完整回合」：站位强化持续时间的说明
_COLUMN_BOOST = re.compile(r"若灵初生神位于第([1-9])纵列，则强化至持续(\d+)个(己阵|敌阵)完整回合")
_PAREN_START = re.compile(r"（")
# [沉梦初醒]的计时份数：状态本身带 4 次（每次敌阵完整回合结束递减一份）
CHENMENG_CHARGES = 4
# [危机信号]天命没写次数时的默认份数（塔梨 7346 的实际写法都带「5次」）
CRISIS_CHARGES = 5
_COND_ACTION = re.compile(r"^(?P<condition>若.+?)，则(?P<action>(?:(?!，否则).)+)(?:，否则(?P<else>.+))?$")
_COND_EXTRA = re.compile(r"^若(?P<condition>.+?)，则额外令(?P<subject>.+?)获得(?P<gain>\[[^\]]+\])$")
# 「存活的<名字>获得…」：选择器取「己阵全体」并加上持有者存活条件
_ALIVE_OBJ = re.compile(r"^存活的(\S+?)获得(\S.*)$")
# 「（若<条件>，则强化至造成N%攻击伤害）」：超杀的条件倍率强化（以世 6996）
_BOOST_ATTACK = re.compile(r"强化至(?:造成)?(?P<rate>\d+(?:\.\d+)?)%攻击伤害")
_BOOST_CLAUSE = re.compile(r"^(?P<prefix>.*?)若(?P<condition>[^，；]*)，则强化至(?:造成)?"
                           r"(?P<rate>\d+(?:\.\d+)?)%攻击伤害(?P<tail>.*)$")
# 攻击句正文（用于判断倍率强化的括号是否挂在伤害句末尾）
_ATTACK_BODY = re.compile(r"^.*?造成\d+(?:\.\d+)?%(?:攻击)?伤害$")
_DESTROY_RATE = re.compile(
    r"^令(?:敌阵生命值最少的(?P<lowest>[1-9])位精灵受到|"
    r"(?P<row>目标同横排所有存活精灵|攻击目标所在横排精灵)合计受到|目标受到)"
    r"自身(?P<rate>\d+(?:\.\d+)?)%双攻最大值的毁灭伤害$")
_DEATH_COUNTER_GAIN = re.compile(r"^(?:令灵初正理|令自身)获得(\d+)点\[轮回灵力\]$")
_ENEMY_ROW_SUBJECTS = (
    ("敌阵拥有[格挡之力]最多的2位精灵", "敌阵格挡之力最多2位"),
    ("敌阵同横排站位靠前的2位精灵", "敌阵同横排站位靠前2位"),
    ("敌阵同横排站位最前的1位精灵", "敌阵同横排首位"),
    ("敌阵同横排的首位精灵", "敌阵同横排首位"),
    ("敌阵与自身同横排的首位精灵", "敌阵同横排首位"),
    ("敌阵同横排首位精灵", "敌阵同横排首位"),
    ("敌阵同横排站位最后的1位精灵", "敌阵同横排末位"),
    ("敌阵同横排的末位精灵", "敌阵同横排末位"),
    ("敌阵与自身同横排的末位精灵", "敌阵同横排末位"),
    ("敌阵同横排末位精灵", "敌阵同横排末位"),
)
_LOWER_BLOCK_POWER = re.compile(
    r"^(?:令(?P<subject>目标|自身|%s)(?:降低|减少)(?:\[格挡之力\](?P<value_a>\d+)点|"
    r"(?P<value_b>\d+)点\[格挡之力\])|移除攻击目标(?P<remove>\d+)点\[格挡之力\])$" %
    "|".join(re.escape(subject) for subject, _ in _ENEMY_ROW_SUBJECTS))
_LOWER_BLOCK_POWER_SELECTORS = dict(_ENEMY_ROW_SUBJECTS)
_LOWER_VIGOUR = re.compile(
    r"^令(?P<subject>目标与目标身后且相邻1位精灵|攻击目标|目标|自身|%s)(?:降低|减少)气势(?P<value>\d+)点$" %
    "|".join(re.escape(subject) for subject, _ in _ENEMY_ROW_SUBJECTS))
_LOWER_VIGOUR_SELECTORS = dict(_ENEMY_ROW_SUBJECTS + (
    ("目标与目标身后且相邻1位精灵", "目标与身后相邻1位"), ("攻击目标", "目标")))
_VIGOUR = re.compile(r"^(?:(\d+)点气势|气势(\d+)点)$")
_PSYCHIC_SOUL_GAIN = re.compile(r"^(\d+)点通灵之魂$")
_DODGE_SOUL_GAIN = re.compile(r"^(?:令己阵)?获得(\d+)点\[闪避灵力\]$")
_PSYCHIC_SOUL_LOSS = re.compile(r"^降低敌阵(\d+)点通灵之魂$")
# 「完整出手后，吸收3点通灵之魂」（我自不动 6641 天命）：20261120 起官方省掉了「敌阵」二字
_PSYCHIC_SOUL_ABSORB = re.compile(r"^吸收(?:敌阵)?(\d+)点通灵之魂$")
# 「每有1位攻击目标就降低敌阵2点通灵之魂」（女皇 6845 超杀）
_PSYCHIC_SOUL_PER_TARGET = re.compile(r"^每有1位攻击目标就降低敌阵(\d+)点通灵之魂$")
# 「令自身与自身的契约精灵中生命比例较低的1位（包含死亡精灵）恢复自身X%基础生命值上限的生命值」（夏因 6561）
_CONTRACT_LOW_HEAL = re.compile(
    r"^令自身与自身的契约精灵中生命比例较低的([1-9])位恢复(?:自身|其)?"
    r"(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值$")
# 「令己阵站位最后的4位神平衡精灵(不包括自身)消耗88点[强化之力]获得[伤害提升·40%]」（阿洛伊斯 6618 天命）
_CONSUME_BACK_GAIN = re.compile(
    r"^(?:令)?己阵站位最后的([1-9])位(神速|神攻|神平衡|神盾)精灵"
    r"消耗(\d+)点\[强化之力\]获得(\[[^\]]+\])$")
# 「且在下1次自身生命值比例低于30%时」（阿洛伊斯 6618 天命）
_LOW_HP_ONCE = re.compile(r"^且?在下1次自身生命值比例低于(\d+(?:\.\d+)?)%时$")
# 「前6个己阵完整回合结束后，…」（熊猫 6621 天命）：前 N 个己阵完整回合内生效，
# 翻译成「己阵完整回合结束后」再给每条触发器加 event.team_turns_lte
_PRE_TEAM_TURNS = re.compile(r"^前([1-9]\d*)个己阵完整回合结束后，")
# 「令这4位神平衡精灵失去[伤害提升·40%]」（阿洛伊斯 6618 天命）
_LOSE_BACK_STATUS = re.compile(
    r"^令这([1-9])位(神速|神攻|神平衡|神盾)精灵失去(\[[^\]]+\])$")
# 「令拥有[葬神不息]的所有精灵获得…」（我自不动 6641 天命）
_HOLDERS_ALL = re.compile(r"^令拥有\[([^\]]+)\]的所有精灵获得(.+)$")
_ENTRY = re.compile(r"^(?:(\d+)(次|层))?\[([^\]·]+)(?:·([^\]]+))?\]$")
# 「获得暴击率永久提升20%」：特殊属性提升有时不写方括号（究 927319 第 4 条），「永久」写在属性名之后
_PANEL_SPECIAL_STATS = ("暴击率", "破击率", "命中率", "闪避率", "格挡率", "防暴率")
_BARE_STAT = re.compile(r"^([\u4e00-\u9fa5]+?提升)(?:永久)?(\d+(?:\.\d+)?)%$")
_PANEL_FULL_DAMAGE = re.compile(
    r"^进入战斗时，获得x点\[全伤提升\]（x等于自身(暴击率|格挡率)乘以(388|288)）$")
_PANEL_BLOCK_POWER = re.compile(r"^(?:获得)?x点\[格挡之力\]（x等于自身(暴击率|格挡率)乘以(\d+)）$")
# 官方「生命值与生命上限提升N%」有四种写法（与 initial._LEGEND_HP 同一套）：
# 「生命值和生命上限」「生命值和生命值上限」「生命值与生命上限」「生命和生命值上限」。
# 「拥有」句里方括号外的这段文字也用同一个模式（assemble 里 search，不锚定整句）。
LIFE_MAX_UP_PATTERN = r"生命值?[和与]生命值?上限提升(\d+(?:\.\d+)?)%"
_LIFE_MAX_UP = re.compile(r"^(?:获得)?" + LIFE_MAX_UP_PATTERN + r"$")
_DAMAGE_STATUSES = frozenset(("伤害提升", "伤害降低", "受伤降低", "受伤提升", "暴伤提升", "斗志昂扬",
                              "固伤提升", "固伤降低", "全伤提升"))
_EXTRA = ("连击", "二段连击", "连携")
# 状态名 → (标签, 参数名, 参数写法)；参数写法：pct 百分数、num 数值、any 百分数或定值、None 不带参数
_STATUSES = {
    "伤害提升": (("灵初", "正面"), "value", "pct"),
    "伤害降低": (("灵初", "负面"), "value", "pct"),
    "受伤降低": (("灵初", "正面"), "value", "pct"),
    # 20261120 起官方把[受伤降低]写成[受伤减少·60%]（7698 天命），与[受伤降低]同一修正项（待验证）
    "受伤减少": (("灵初", "正面"), "value", "pct"),
    "受伤提升": (("灵初", "负面"), "value", "pct"),
    "暴伤提升": (("灵初", "正面"), "value", "pct"),
    "暴击率提升": (("灵初", "正面"), "value", "pct"),
    # 「防暴率提升60%」（7698 天命）：特殊属性提升，参数按百分数
    "防暴率提升": (("灵初", "正面"), "value", "pct"),
    "闪避率提升": (("正面",), "value", "pct"),
    "免伤": (("正面",), None, None),
    "斗志昂扬": (("灵初", "正面"), None, None),
    "回气储备": (("灵初", "正面"), None, None),
    "气势补给": (("灵初", "正面"), "value", "any"),
    "气势之种": (("灵初", "负面"), None, None),
    "灵盾之种": (("灵初", "负面"), None, None),
    "金玉团子": (("灵初", "正面"), None, None),
    "八卦迷阵": (("灵初", "正面"), None, None),
    "天权圣令": (("灵初", "正面"), None, None),
    "擎天庇佑": (("灵初", "正面"), None, None),
    "苍芜灵力": (("灵初", "正面"), None, None),
    "轮回跃境": (("灵初", "正面"), None, None),
    "轮回止境": (("灵初", "负面"), None, None),
    "连携储备": (("灵初", "正面"), None, None),
    "连携": (("灵初", "正面"), None, None),
    "生命补给": (("灵初", "正面"), "value", "any"),
    "超杀封印": (("灵初", "负面"), None, None),
    "无视格挡": (("正面",), None, None),
    "元素活化": (("正面",), None, None),
    "固伤提升": (("灵初", "正面"), "value", "num"),
    "固伤降低": (("灵初", "正面"), "value", "num"),
    "全伤提升": (("灵初", "正面"), "value", "num"),
    "瞬杀": ((), "value", "num"),
    "战意激增": (("灵初", "正面"), "value", "pct"),
    "坚固防御": (("正面",), "value", "num"),
    "免疫": (("正面",), None, None),
    "免疫之力": (("正面",), None, None),      # 玄皇「进入战斗时，获得800点[格挡之力]与[免疫之力]」
    "隐身": (("正面",), None, None),
    "战略闪避": (("正面",), None, None),
    "联袂闪避": (("正面",), None, None),
    "灵力枷锁": (("灵初", "负面"), None, None),
    "灵力迷惑": (("灵初", "负面"), None, None),
    # 「获得[热血焚火]…与[灵力枷锁]（降级括号）」的并列句：第一个效果是敌方负面状态，
    # 只有带 cost/fallback 的第二个效果是本轮目标；单独写「获得[热血焚火]」仍按未知状态拒绝
    # （tests/sim/test_clauses.py 的旧锁）。
    "热血焚火": (("灵初", "负面"), None, None),
    "死亡复生": (("正面",), "hp_rate", "pct"),
    "疗愈衰减": (("灵初", "负面"), "value", "pct"),
    "逆克制不减伤": (("灵初", "正面"), None, None),
    "终湮灵力": (("正面",), None, None),      # 攻击不触发格挡、闪避、免疫、免伤（引擎按状态名处理）
    "次元锋刃": (("正面",), None, None),      # 攻击神速、神攻时不触发格挡（引擎按状态名处理）
    "御界次元": (("正面",), None, None),      # 敌阵精灵死亡后的暴击率与连携储备由精灵插件 精灵:6645:御界次元 实现
    "暴击蓄力": (("灵初", "正面"), "value", "pct"),
    "广域打击": (("正面",), "value", "num"),
    "元素共鸣": (("正面",), None, None),
    "星月同辉": (("灵初", "正面"), None, None),
    "星月异彩": (("灵初", "正面"), None, None),
    "创始合一": (("灵初", "正面"), None, None),
    "创始开初": (("灵初", "正面"), None, None),
    # 第九轮 P1（2026-11-05）：造化归一 / 造化万象 / 断恶之刃 三只官方词条的效果由
    # plugins/entries/ 的同名词条实现；这里只登记名称与标签，让「进入战斗时，若…则获得[造化归一]」与
    # 纯词条引用「[断恶之刃]」能翻译成「加状态」并由 activate_on_gain 在获得状态时绑定词条插件。
    # 7618 的[女仆助力·潘多拉]不登记（灵初王者阿瑞斯的身份待主人确认，见覆盖率审计 §5 P2-1）。
    "造化归一": (("灵初", "正面"), None, None),
    "造化万象": (("灵初", "正面"), None, None),
    "断恶之刃": (("灵初", "正面"), None, None),
    # 本批（A2）新增的专用状态：多数由 plugins/entries 或精灵插件实现，这里只登记名称与参数写法
    "沉梦初醒": (("灵初", "正面"), None, None),
    "终答智慧": (("灵初", "正面"), None, None),
    "净邪断魄": (("灵初", "正面"), None, None),
    "圣庭之种": (("灵初", "正面"), None, None),
    "色彩同调": (("灵初", "正面"), None, None),
    "同调灵力": (("灵初", "正面"), None, None),
    "执辉圣骑": (("灵初", "正面"), None, None),
    "无极灵力": (("灵初", "正面"), None, None),
    "净穹灵力": (("灵初", "正面"), None, None),
    "危机信号": (("灵初", "正面"), None, None),
    # 「前N个大回合各挂一份、持续N个完整回合」的写法用的独立计时状态（元素极 7396）
    "无极灵力·计时": (("灵初", "正面"), None, None),
    # 本批（B）新增的专用状态：效果由 plugins/entries 或精灵插件实现，这里只登记名称与参数写法
    "魔术变幻": (("灵初", "正面"), None, None),
    "月相轮转": (("灵初", "正面"), None, None),
    "强化消除": (("灵初", "负面"), None, None),
    "铁驭征伐": (("灵初", "正面"), None, None),
    "孤灯寻秘": (("灵初", "正面"), None, None),
    "血冠之力": (("灵初", "正面"), None, None),
    "信仰之力": (("灵初", "正面"), None, None),
    "命运领域·空": (("灵初", "正面"), None, None),
    "命运领域·诛": (("灵初", "正面"), None, None),
    "命运领域·降": (("灵初", "正面"), None, None),
    "命运领域·劫": (("灵初", "正面"), None, None),
    # ---- 第 2 批 C1（20 只）新增的专用状态：效果由 plugins/entries 或精灵插件实现 ----
    "愚者冒险": (("灵初", "正面"), None, None),
    "狩猎专精": (("灵初", "正面"), None, None),
    "天兔猎鹰": (("灵初", "正面"), None, None),
    "力量试炼": (("灵初", "正面"), None, None),
    "葬神不息": (("灵初", "正面"), None, None),
    "命尽无常": (("灵初", "正面"), None, None),
    "守护骑士": (("灵初", "正面"), None, None),
    "炎统之力": (("灵初", "正面"), None, None),
    "迷魇缚茧": (("灵初", "正面"), None, None),
    "渡劫金丹": (("灵初", "正面"), None, None),
    "回春仙丹": (("灵初", "正面"), None, None),
    "斩神使命": (("灵初", "正面"), None, None),
    "极光盾": (("灵初", "正面"), None, None),
    "湮灭龙息": (("灵初", "正面"), None, None),
    "湮灭龙怒": (("灵初", "正面"), None, None),
    "天道封魔": (("灵初", "正面"), None, None),
    "圣冠之力": (("灵初", "正面"), None, None),
    # ---- 第 2 批 C2（20 只）新增的专用状态：效果由 plugins/entries 或精灵插件实现 ----
    "莲座祝福": (("灵初", "正面"), None, None),
    "神风聚灵": (("灵初", "正面"), None, None),
    "女仆助力·茜茜": (("灵初", "正面"), None, None),
    "命运审判": (("灵初", "负面"), None, None),
    "幻奏迷心": (("灵初", "负面"), None, None),
    "暴击乏力": (("灵初", "负面"), "value", "pct"),
    "最速之矛": (("灵初", "正面"), None, None),
    "奇迹天穹": (("灵初", "正面"), None, None),
    "圣火助力": (("灵初", "正面"), None, None),
    "奥秘灵力": (("灵初", "正面"), None, None),
    "冥翼诅咒": (("灵初", "负面"), None, None),
    "天虹幻渊": (("灵初", "正面"), None, None),
    "爱侣": (("灵初", "正面"), None, None),
    "杀神戮魂": (("灵初", "正面"), None, None),
    "凛冬灵力": (("灵初", "正面"), None, None),
    "惊霆雷涌": (("灵初", "负面"), None, None),
    "群星闪避": (("灵初", "正面"), None, None),
    "莲座业火·待发": (("灵初", "正面"), None, None),
    "命运之轮": (("灵初", "正面"), None, None),
    # ---- 第 3 批 D1（8 只）新增的专用状态：效果由 plugins/entries 或精灵插件实现 ----
    "抢占先机": (("灵初", "正面"), None, None),     # 引擎已有：大回合开始时立刻普攻 1 次
    "强化受伤降低": (("灵初", "正面"), None, None),  # 毁灭减伤读取持有者[受伤降低]，不自带倍率
    "钥启神光": (("灵初", "正面"), None, None),     # 词条 plugins/entries/钥启神光.json（按累计减少灵盾值结算）
    "影月幽华": (("灵初", "正面"), None, None),     # 词条 plugins/entries/影月幽华.json（每份独立计时）
    "龙威断业": (("灵初", "正面"), None, None),     # 词条 plugins/entries/龙威断业.json（每份独立计时）
    "焚烬封魔": (("灵初", "正面"), None, None),     # 词条 plugins/entries/焚烬封魔.json
    "断业标记": (("灵初", "负面"), None, None),     # 死亡即解除（加状态参数 remove_on_death）
    # ---- 通用缺口第 3 批（英雄技技能效果）新增的专用状态：效果由 plugins/hero 或 plugins/entries 实现 ----
    "血冠眷属": (("灵初", "正面"), None, None),       # 词条 plugins/entries/血冠眷属.json（出手后获得[血冠灵力]）
    "万血之冠": (("灵初", "正面"), None, None),       # 词条 plugins/entries/万血之冠.json（完整回合结束后消耗回血）
    "凰临印记": (("灵初", "负面"), None, None),       # 词条 plugins/entries/凰临印记.json（受击/死亡降防暴率）
    "凰临待发": (("灵初", "正面"), None, None),       # 内部标记：英雄技 307517 下一次出手前发放[凰临印记]
    "凰临印记·防暴降低": (("灵初", "负面"), "value", "pct"),
    "凰临印记·余威": (("灵初", "负面"), "value", "pct"),
    # 排位防御之力 id 25（2026-10-27）：标记状态，无数值，效果由场景处理器 scene:多职协同 实现
    "多职协同": (("灵初", "正面"), None, None),
    # ---- Phase 3 batch1（2026-11-27）：7720 超杀「获得[倒悬之诗]（持续6个敌阵完整回合）」 ----
    # 效果由 mods.STATUS_MODS 的「防暴率 +100%（params.value，缺省 1.0）」随状态生命周期生效/失效。
    "倒悬之诗": (("灵初", "正面"), None, None),
    # ---- 20261120 增量（M1）：只登记名称与参数写法，词条效果留给后续批次 ----
    # [爆浆魔能]（7698 天命）与[光影轮回之门]（7700 天命）目前只有官方名称、没有词条说明，
    # 由后续批次补上词条插件；这里只保证通用句式能翻译成「加状态」（不挂词条、不进 ENTRY_ON_GAIN）
    "爆浆魔能": (("灵初", "正面"), None, None),
    # 7700 插件用 tags ["灵初","负面"] 发放（官方词条是受击惩罚类标记）；这里与插件保持一致，
    # 否则自动翻译出来的那份会是「正面」，同一状态两种标签对账时会对不上（Phase 4 P1-1）。
    "光影轮回之门": (("灵初", "负面"), None, None),
}
# 这些词条状态本身永久（原句的持续时间只修饰同句的其他状态，白骑士 7188 的[净邪断魄]）
PERMANENT_ENTRY_STATUSES = frozenset(("净邪断魄",))
# 到期型状态「同源重挂累加持续回合」的白名单（实现见 status.StatusBook.add，常量本体已迁到 status.py）；
# 这类状态的「可触发N次」修饰的是效果被触发 N 次、每次各发一份（3 份并行、各持 N 个完整回合），
# 不能翻成 limit.per_battle —— 那会把状态在第 N 次后永久掐掉，之后的受击不再结算。
# M3（R2-A1）：这里只**导入复用**（见文件顶部 from .status import），不再重复定义。
# 这些状态原句写「持续N次攻击」时，含义是「由词条在攻击后自行移除」，不按出手时长递减：
# [焚烬封魔]（炎龙侠 7004）在持有者出手前把倍率封顶，攻击后逐个目标结算毁灭伤害，整次出手结算后移除（1 次攻击 = 1 次出手）
_ATTACK_SCOPED_STATUSES = frozenset(("焚烬封魔",))
# 「获得N点[X]」/「获得N次[X]」里，X 用单位计数器表示（效果由词条插件按计数读取）
_POINT_ENTRIES = frozenset(("神风聚灵", "圣火助力"))
# 「前N个大回合开始时各挂一份、每份持续N个完整回合」写法里，每份挂的就是状态本身、
# 由该状态的词条插件在效果期间的每个完整回合结束后触发效果（元素极 7396 的[无极灵力]）；
# 第 3 批 D1 的 [影月幽华]、[龙威断业] 也按同一写法：获得时改挂 <名>·计时 的独立计时实例
INSTANCE_STATUSES = frozenset(("无极灵力", "影月幽华", "龙威断业"))
_STACKABLE = "可叠加"
_DURATIONS = (
    (re.compile(r"^持续(\d+)个大回合$"), "大回合", None),
    (re.compile(r"^持续(\d+)次完整出手$"), "出手", None),
    (re.compile(r"^持续(\d+)次出手$"), "出手", None),
    (re.compile(r"^持续(\d+)次攻击$"), "出手", None),
    (re.compile(r"^持续(\d+)次受击$"), "受击", None),
    (re.compile(r"^持续(\d+)个完整回合$"), "完整回合", None),
    (re.compile(r"^持续(\d+)个己阵完整回合$"), "完整回合", "己阵"),
    (re.compile(r"^持续(\d+)个敌阵完整回合$"), "完整回合", "敌阵"),
)
_LIMIT_WHOLE = re.compile(r"^(?:上述(?:所有)?|所有)效果(.+)$")   # 限制整段子句
# 「每个大回合可成功触发2次」（修诺 7700 天命）：只有概率判定成功时才计入额度
_LIMIT_ROUND = re.compile(r"^每个大回合(?:可成功触发|可触发|仅触发)(\d+)次$")
_LIMIT_BATTLE = re.compile(r"^(?:可触发|仅触发)(\d+)次$")
_LIMIT_TEXT = re.compile(r"(?:可成功触发|可触发|仅触发)\d+次")
_SHARED_COUNT = re.compile(r"^全阵共享(\d+)次$")
# 「可触发N次」的次数在 A2 批次里用于多个对象各自计数：把份数读进 limit_self 供积木使用
_LIMIT_SELF = re.compile(r"^(?:可触发|仅触发)(\d+)次$")
_FIRST_GAIN_COUNT = re.compile(r"^首次获得(\d+)次$")
# 「x等于目标持有的[格挡之力]乘以N」：数值写法本身记录在积木里，注解只标记可识别
_BLOCK_POWER_FORMULA = re.compile(r"^x等于目标持有的\[格挡之力\]乘以\d+$")
_PERMANENT = "永久"
# 上一次 _segment 的宾语是否写了「存活的…」（只有 1 位持有者时按「持有者存活」条件处理）
_SEGMENT_ALIVE_OWNER = False
# 「<精灵名>存活」「契约精灵是<精灵名>」这类按名字写的条件 → 本体 raceId（第 2 批 C2 常量，2026-10-08 规格）；
# 只用于条件解析，不按 raceId 特判效果。
_SPIRIT_RACES = {
    "灵初王者龙炎": (7148,),                        # 燎狮王者·龙炎（元素技名「灵初王者龙炎转化技」）
    "灵初风神": (7155,),                            # 彷徨之风·泽非尔
    "灵初奇迹五王": (7266, 7268, 7269, 7271, 7272),  # 奇迹光衍·诺亚、黯影·修尔、炽煌·龙炎、星枢·帝释天、繁森·阿瑞斯
    "灵初香颂": (7210,),
    "灵初亚咪": (7390,),
    "灵初力量": (7337,),
    "灵初噩礼丝": (7228,),
    "灵初恋人": (7255,),
    "灵初金玉": (6547,),
    "灵初药郎": (6995,),
    "灵初青云": (7094,),
    "灵初女娲": (6643,),
}
# 天命无时机条件句里承接前半段「进入战斗时」的动作写法（四只我自不休的[命运领域]）
_IMPLICIT_OPEN_EXTRA = re.compile(r"^额外获得\[[^\]]+\]$")
_STRENGTHEN_ANY = re.compile(r"需消耗(?:目标)?(\d+)点\[强化之力\]，否则失效")
_STRENGTHEN_UPGRADE = re.compile(r"可消耗(\d+)点\[强化之力\]强化至永久生效")
_RESIST = re.compile(r"^目标可消耗(\d+)点\[抵抗之力\]令该效果无效$")
# 降级族（「消耗 N 点，效果降低时变为 X / 否则效果数值变为 Y / 效果降低时失效」，契约 §2.1 的 21 处）：
# 词法不同、语义同族（付不起 ⇒ 降一档）。必须**按资源名分流**——「效果降低时失效」两族共用
# （强化之力 8 处 + 抵抗之力 2 处），这里的正则一律写 [抵抗之力]，强化之力那条不碰（契约 §3.3）。
_RESIST_DEGRADE = re.compile(
    r"(?:对每位目标)?消耗(?P<value>\d+)点\[抵抗之力\][，,]"
    r"(?P<branch>效果降低时变为|否则效果数值变为)(?P<target>[^，；]*)"
    # 「…降低气势100点；可触发3次」：次数写在同一个括号里、位于降级效果之后。
    r"(?:[；;]\s*(?P<trigger_count>可触发|仅触发)(?P<count>\d+)次)?")
_RESIST_DEGRADE_FAIL = re.compile(
    r"(?:对每位目标)?消耗(?P<value>\d+)点\[抵抗之力\][，,]效果降低时失效")
_DEGRADE_PERCENT = re.compile(r"^(?P<percent>\d+(?:\.\d+)?)%$")
_DEGRADE_LOWER_VIGOUR = re.compile(r"^降低气势(?P<value>\d+)点$")
_DEGRADE_ENTRY = re.compile(r"^(?:仅)?(?:获得)?(?P<token>\[[^\]]+\])(?:（(?P<note>[^（）]*)）)?$")
_PAREN = re.compile(r"（([^（）]*)）")
_PROB_INSTANT_ATTACK = re.compile(
    r"^出手前，有(\d+(?:\.\d+)?)%概率获得\[瞬杀\]（持续1次攻击）?$")
_PROB_INSTANT_SELF = re.compile(
    r"^(出手前，.*?)(?:并)?有(\d+(?:\.\d+)?)%概率令自身获得\[瞬杀\]（持续1次出手）$")
# 「（…；若<条件>，则触发概率提升至N%）」：概率瞬杀句式的条件提升写法
_PROB_INSTANT_BOOST = re.compile(
    r"（(?P<body>.+?)；若(?P<condition>.+?)，则触发概率提升至(?P<boost>\d+(?:\.\d+)?)%）")
# 「（若<条件>，则强化至造成N%攻击伤害）」：超杀的条件倍率强化（以世 6996）
_BOOST_ATTACK = re.compile(r"若(?P<condition>[^，；]*)，则强化至造成(?P<rate>\d+(?:\.\d+)?)%攻击伤害")
# 当前正在翻译的技能倍率（出手前的「强化至」按它与强化后倍率的差值加强本次出手）
_CURRENT_MULTIPLIER = 0.0


def _column_slots(column):
    """0 基纵列编号 → 该纵列的格子编号（用户 2026-10-08 确认：格子 1/2/3 是最靠近敌方的第 1 纵列，
    第 N 纵列 = 纵深 slot // 3 == N−1，所以第 1 纵列是格子 0/1/2、第 2 纵列是 3/4/5、第 3 纵列是 6/7/8）。"""
    return [3 * column, 3 * column + 1, 3 * column + 2]


def _probability_instant(clause, source):
    """只识别已确认的两种概率瞬杀句式，返回 (规范化原句, 概率[, 提高概率的条件])。"""
    if source not in ("normal", "ultimate"):
        return None
    condition, chance, text = None, None, clause
    boost = _PROB_INSTANT_BOOST.search(clause)
    if boost is not None:
        # 「（…；若己阵没有使用男性精灵，则触发概率提升至100%）」：条件满足时用提高后的概率；
        # 原文里的概率写的就是提高后的值，因此基础概率要先把提高值还原成占位再解析
        text = clause[:boost.start()] + "（" + boost.group("body") + "）"
        condition = boost.group("condition")
        boosted_value = boost.group("boost")
        chance = None
        base_match = _PROB_INSTANT_ATTACK.match(text.replace(boosted_value + "%", "base%"))
        if base_match is not None:
            chance = float(base_match.group(1)) / 100
            text = text.replace(boosted_value + "%", "%.10g%%" % (chance * 100))
    match = _PROB_INSTANT_ATTACK.match(text)
    if match is not None:
        if chance is None:
            chance = float(match.group(1)) / 100
        normalized = "出手前，获得[瞬杀·3999999]（持续1次攻击）"
    else:
        match = _PROB_INSTANT_SELF.match(text)
        if match is None:
            return None
        if chance is None:
            chance = float(match.group(2)) / 100
        normalized = match.group(1) + "令自身获得[瞬杀·3999999]（持续1次出手）"
    if not 0 <= chance <= 1:
        return None
    return (normalized, chance, condition) if condition is not None else (normalized, chance)


class _Reject(Exception):
    """子句中有不认识的部分。"""


def _split_top(text, seps):
    """在括号外按分隔符切分。"""
    parts, buf, depth = [], [], 0
    for ch in text:
        if ch == "（":
            depth += 1
        elif ch == "）":
            depth -= 1
        if depth == 0 and ch in seps:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p for p in parts if p]


def _parentheticals(text):
    """取出括号内文字，支持说明中再嵌套括号。"""
    found, depth, buf = [], 0, []
    for ch in text:
        if ch in "（(":
            if depth:
                buf.append(ch)
            depth += 1
        elif ch in "）)" and depth:
            depth -= 1
            if depth:
                buf.append(ch)
            else:
                found.append("".join(buf))
                buf = []
        elif depth:
            buf.append(ch)
    return found


def _strip_parentheticals(text):
    """去掉完整括号说明，保留正文；支持括号嵌套。"""
    out, depth = [], 0
    for ch in text:
        if ch in "（(":
            depth += 1
        elif ch in "）)" and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return "".join(out)


def _annotations(text, allow_unknown=False):
    """一段括号说明 → [(类别, 值)]；包含时长、次数限制和全阵共享次数。"""
    out = []
    # 「[集中·全体]（受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]）」（女帝通灵形态）：
    # 只给这一份状态挂一个参数，由引擎在受击后检查；括号里的逗号不能按普通说明拆开。
    if re.match(r"^受到攻击后，若没有触发格挡或免疫，则移除\[集中·全体\]$", text.strip()):
        out.append(("remove_on_unblocked_hit", None))
        return out
    m = _STRENGTHEN_ANY.search(text)             # 「需消耗…，否则失效」本身带逗号，先整体取出
    if m is not None:
        out.append(("cost", {"kind": "强化之力", "value": int(m.group(1))}))
        text = text[:m.start()] + text[m.end():]
    m = _STRENGTHEN_UPGRADE.search(text)
    if m is not None:
        out.append(("upgrade", {"kind": "强化之力", "value": int(m.group(1))}))
        text = text[:m.start()] + text[m.end():]
    # 降级族三种措辞（契约 §2.2 要点 3）：与二元族共用同一个 cost 出口，多带一个 fallback 子键
    m = _RESIST_DEGRADE.search(text)
    if m is not None:
        out.append(("cost", {"kind": "抵抗之力", "value": int(m.group("value")),
                             "fallback": _degrade_fallback(m.group("branch"), m.group("target"))}))
        if m.group("count") is not None:
            # 次数写在降级括号内、紧跟降级效果，只约束这一条状态；用独立类别避免被
            # 「同一片段里还有无次数限制的并列动作」当成整句次数。
            out.append(("local_limit", {"per_battle": int(m.group("count"))}))
        text = text[:m.start()] + text[m.end():]
    m = _RESIST_DEGRADE_FAIL.search(text)
    if m is not None:
        out.append(("cost", {"kind": "抵抗之力", "value": int(m.group("value")),
                             "fallback": {"type": FALLBACK_NONE}}))
        text = text[:m.start()] + text[m.end():]
    if re.match(r"^上述所有效果仅触发1次；若敌阵与自身同站位的精灵存活，则改为令该精灵获得上述效果$",
                text.strip()):
        # 「（上述所有效果仅触发1次；若敌阵与自身同站位的精灵存活，则改为令该精灵获得上述效果）」（嬴政 6692 超杀）：
        # 整段效果只触发 1 次；对象改为「敌阵与自身同站位否则目标」（同站位有存活敌人时用它，否则用攻击目标）
        out.append(("limit", {"per_battle": 1, "whole": True}))
        out.append(("alt_same_slot", True))
        return out
    if re.match(r"^若己阵所有带有\[因缘果报\]的精灵都死亡，则强化至100%$", text.strip()):
        # 「条件改参数」：条件成立时把本次获得的[暴击蓄力]参数换成强化值（满月 6789）
        rate = float(re.search(r"强化至(\d+(?:\.\d+)?)%", text).group(1)) / 100
        out.append(("params_if", {"if": {"team.status_all_dead": "因缘果报"},
                                  "params": {"value": rate}}))
        return out
    column_boost = _COLUMN_BOOST.search(text)
    if column_boost is not None:
        # 站位条件：0 基纵列编号 = 纵深（slot // 3），格子编号见 _column_slots
        out.append(("column_boost", {"column": int(column_boost.group(1)) - 1,
                                     "left": int(column_boost.group(2)),
                                     "side": column_boost.group(3)}))
        text = text[:column_boost.start()] + text[column_boost.end():]
        if not text.strip("；;，, "):
            return out
    for item in re.split(r"[，；]", text):
        item = item.strip()
        if not item:
            continue
        shared_count = _SHARED_COUNT.match(item)
        if shared_count is not None:
            out.append(("shared", int(shared_count.group(1))))
            continue
        if item == "全阵共享受击次数":
            out.append(("shared", None))
            continue
        if item == _STACKABLE:
            out.append(("stack", True))
            continue
        if item == "可叠加回合数":
            # 「获得[爆浆魔能]（持续3个己阵完整回合，可叠加回合数；…）」（7698 超杀）：
            # 同名重新获得时把剩余回合数相加（由 StatusBook.add 按 stack_duration 处理）
            out.append(("stack_duration", True))
            continue
        if item == "下1次死亡后解除":
            # 「（下1次死亡后解除）」的标记（[断业标记] 7257）：由引擎在单位死亡时移除
            out.append(("remove_on_death", None))
            continue
        if item == _PERMANENT:
            out.append(("permanent", None))
            continue
        if item == "自身生命值低于生命值上限的50%时移除":
            out.append(("ignored_concentration_condition", item))
            continue
        if item == "死亡时移除":
            # [集中·全体]（死亡时移除）（嬴政 6692）：死亡本身就会让状态失效，按无条件的集中处理
            out.append(("ignored_concentration_condition", item))
            continue
        if _BLOCK_POWER_FORMULA.match(item):
            out.append(("block_power_formula", item))
            continue
        if _DAMAGE_EVENT.match(item) or item.startswith("获得后经过"):
            out.append(("ignored_condition", item))
            continue
        if item == "不计算全阵共享的[免疫]":
            out.append(("unshared", True))
            continue
        if item == "共享触发次数":
            # 「获得2次[X]（共享触发次数）」：多次获得的词条共用一个次数池（末炎 7136 的[莲座祝福]）
            out.append(("shared_pool", True))
            continue
        if item == "优先选择身前精灵":
            out.append(("ignored_condition", item))
            continue
        if item in ("若敌阵带有无法行动状态的精灵数量大于等于2，则令恢复生命值的比例提升至100%",):
            out.append(("ignored_condition", item))
            continue
        if item == "攻击后，移除[固伤提升·2000]":
            # 「获得[固伤提升·8000]（攻击后，移除[固伤提升·2000]）」（斗战胜佛 7537 天命）：
            # 数值按每次攻击递减，由积木「按攻击递减」结算
            out.append(("attack_decay", 2000))
            continue
        if item.startswith(("若自身是天觉契约兽", "则该效果不生效")):
            # 天觉者身份条件未建模：按「不生效」记录，由 note 说明假设（阿里阿德涅 7607）
            out.append(("ignored_condition", item))
            continue
        if item == "优先选择没有无法行动状态的精灵":
            out.append(("ignored_condition", item))
            continue
        if item == "当前大回合已出手的精灵无法触发该效果":
            out.append(("ignored_condition", item))
            continue
        first_gain = _FIRST_GAIN_COUNT.match(item)
        if first_gain is not None:
            out.append(("first_gain_count", int(first_gain.group(1))))
            continue
        if item == "首次出手后，令灵初卡雅获得1次[连携]（若灵初卡雅阵亡则改为令其恢复100万点生命）":
            out.append(("after_gain", item))
            continue
        if item == "获得后经过4个敌阵完整回合" or re.match(r"^持有者累计受到\d+次单次.*的伤害", item):
            out.append(("ignored_condition", item))
            continue
        if item.startswith("若卡雅已死亡"):
            out.append(("ignored_condition", item))
            continue
        if item == "单次 = 一段受击的伤害，含被灵盾吸收的部分":
            out.append(("damage_segment_note", item))
            continue
        if item == "每位精灵仅触发1次":
            # 「首次死亡」钩子本身按单位只触发一次。
            out.append(("per_dead_unit_once", None))
            continue
        if item in ("且无法被变身精灵使用", "无法被变身精灵使用"):
            # 「（…且无法被变身精灵使用）」（6658 超杀、6496 超杀）：整段效果只在持有者**不在**变身状态时触发。
            # 变身状态 = [变身]（6658 变身为敌阵单位）或 [变身契约]（极 7532 变身为契约精灵），
            # 由引擎条件 owner.morphed 判定（F 系列 S2，2026-10-21；f4-c #8/#18/#30，待验证）。
            # 这里不写进该宾语的说明（说明只描述单个状态），收集起来由 _translate 收尾时加到整句所有触发器上。
            _NOT_MORPHED_BLOCKS.append(True)
            continue
        whole_action = re.match(r"^上述效果每次完整出手仅触发(\d+)次$", item)
        if whole_action is not None:
            # 「（上述效果每次完整出手仅触发1次）」（究 7302/7320 通灵形态）：整句的两个条件分支共用
            # 「每次完整出手 1 次」的额度；per_action 用出手序号计，跨出手不累计（第 4 批 G1-3）
            out.append(("limit", {PER_ACTION: int(whole_action.group(1)), "whole": True}))
            continue
        for pattern, unit, side in _DURATIONS:
            m = pattern.match(item)
            if m:
                out.append(("duration", ({"unit": unit, "left": int(m.group(1))}, side)))
                break
        else:
            scope = _LIMIT_WHOLE.match(item)
            m = _LIMIT_ROUND.match(item if scope is None else scope.group(1)) or _LIMIT_BATTLE.match(
                item if scope is None else scope.group(1))
            if m is None:
                m2 = _RESIST.match(item)
                if m2 is None:
                    if allow_unknown:
                        out.append(("unknown", item))
                        continue
                    raise _Reject(item)
                out.append(("cost", {"kind": "抵抗之力", "value": int(m2.group(1))}))
                continue
            limit = {"per_round" if m.re is _LIMIT_ROUND else "per_battle": int(m.group(1))}
            if m.re is _LIMIT_ROUND and "成功" in item:
                # 「每个大回合可成功触发N次」：概率判定失败不消耗额度（Engine.fire 的 success 限额）
                limit["success"] = True
            if scope is not None:
                limit["whole"] = True            # 「上述所有效果…」：限制整段子句的全部效果
            out.append(("limit", limit))
    return out


def _timer_trigger(timer_name, side, effects, selector=None):
    """独立计时实例的结算触发器：每个对应完整回合结束后逐份应用 effects（多份各触发一次）。

    selector 是原句里效果对象的选择器（如「己阵生命比例不高于自身随机1位其他存活精灵」），
    每份结算时重新选人；缺省时效果作用在计时实例的持有者身上。
    """
    effect = {"effect": "独立计时触发", "name": timer_name, "turns": 1,
              "effects": [dict(item) for item in effects]}
    if selector is not None:
        effect["selector"] = selector
    return {"when": "完整回合结束后",
            "if": {"event.side": side, "owner.alive": True, "owner.status": timer_name},
            "target": "自身", "do": [effect]}


def _split_paren_boost(text):
    """攻击子句末尾括号里的倍率强化：返回 (正文, 条件, 强化后倍率) 或 None。

    官方原文把强化写在伤害句的括号里：「攻击1位精灵，造成400%攻击伤害（若自身有[免疫]（不计算全阵共享的[免疫]），则强化至造成600%攻击伤害）；」
    """
    at = text.find("（")
    if at < 0:
        return None
    body, note = text[:at].strip(), text[at:].strip()
    note = note.rstrip("；;，, ")
    while note.startswith("（") and note.endswith("）"):
        note = note[1:-1].strip().rstrip("；;，, ")   # 说明本身就是整段括号，去掉最外层再展开嵌套
    flat = _strip_parentheticals(note).strip().strip("；;，, ")
    match = _BOOST_CLAUSE.match(flat)
    if match is None:
        return None
    stripped = _strip_parentheticals(body).strip().strip("；;，, ")
    if stripped and _ATTACK_BODY.match(stripped) is None:
        return None                       # 括号不在攻击句末尾（还有别的正文），不按倍率强化处理
    return body, match.group("condition").strip(), float(match.group("rate")) / 100


def _boost_plugin(condition, rate, source, skill_id, plugin_id, clause, origin, entry_name=None):
    """条件成立时把本次出手的攻击倍率改为强化后的倍率（独立运行与重放共用）。"""
    true_if, _false_if = _conditional_conditions(condition)
    for key in true_if:
        if key not in ("owner.status", "owner.status_unshared", "owner.has_contract",
                       "owner.status_charges_lte", "team.status_all_dead",
                       "enemy.no_action_count_gte", "owner.counter_eq"):
            raise _Reject("倍率强化的条件 %s 未建模" % key)
    add_rate = rate - _CURRENT_MULTIPLIER
    if add_rate <= 0:
        raise _Reject("强化后的攻击倍率不高于原倍率")
    trigger_if = {"actor.is_owner": True}
    trigger_if.update(true_if)
    if "owner.status" in true_if:
        trigger_if["owner.status_unshared"] = true_if["owner.status"]
    timing = "出手结算后" if source == "legend" else "出手前"
    if skill_id is not None:
        trigger_if["skill.id"] = skill_id
    elif source in ("normal", "ultimate"):
        trigger_if["skill.kind"] = source
    do = [{"effect": "强化倍率", "from": {"multiplier": _CURRENT_MULTIPLIER},
           "add_rate": round(add_rate, 9)}]
    if entry_name is not None and entry_name in _STATUSES:
        # 条件描述跟在条目自身的括号里（以世 6996 的[免疫]说明）：按条目安装
        do = [{"effect": "有状态时", "name": entry_name, "effects": do}]
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": "条件成立时把本次出手的攻击倍率改为强化后的倍率（独立运行与重放的伤害预测都用改后的倍率；待验证）",
            "triggers": [{"when": timing, "if": trigger_if, "target": "自身", "do": do}]}


def _translate_boost_clause(clause, source, plugin_id, origin, skill_id, leftovers=None):
    """「（若<条件>，则强化至造成N%攻击伤害）」：条件成立时改本次出手的倍率（待验证）。"""
    if _CURRENT_MULTIPLIER <= 0 or source not in ("normal", "ultimate", "legend"):
        return None
    text = clause.strip()
    if text.count("强化至") != 1:
        return None                       # 多个强化写法不在本句式范围
    flat = _strip_parentheticals(text).strip()
    match = _BOOST_CLAUSE.match(flat)
    if match is None:
        return None
    entry = _ENTRY.match(text)
    return _boost_plugin(match.group("condition").strip(),
                         float(match.group("rate")) / 100, source, skill_id, plugin_id, clause,
                         origin, entry.group(3) if entry is not None else None)


def _split_conditional_text(text):
    """「若<条件>，则<动作>（，否则<动作>）」→ (条件, 动作, 否则动作或 None)。"""
    if not text.startswith("若"):
        return None
    split_then = _find_top_separator(text, "，则")
    if split_then is None:
        return None
    condition = text[len("若"):split_then].strip()
    branches = text[split_then + len("，则"):]
    split_else = _find_top_separator(branches, "，否则")
    if split_else is None:
        return condition, branches.strip(), None
    return condition, branches[:split_else].strip(), branches[split_else + len("，否则"):].strip()


def _split_middle_note(text):
    """把正文中间第一处最外层括号里的说明分离出来，返回 (去掉说明的正文, 说明或 None)。"""
    start = text.find("（")
    if start < 0:
        return text, None
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "（":
            depth += 1
        elif text[index] == "）":
            depth -= 1
            if depth == 0:
                body = (text[:start] + text[index + 1:]).strip()
                return body, text[start + 1:index].strip()
    return text, None


def _split_round_head(text):
    """「第N/前N个大回合开始时（，获得以下效果：）」→ (N, 去掉这段前缀的正文, 是否「第N个」)。"""
    match = re.match(r"^(第|前)(\d+)个大回合开始时，", text)
    if match is None:
        return None
    rest = text[match.end():]
    rest = re.sub(r"^获得以下效果[：:]\s*", "", rest)
    return int(match.group(2)), rest, match.group(1) == "第"


def _cumulative_hit_status(name, hits):
    """「拥有N次[危机信号]」：开战即持有 N 次的状态，由词条插件在受击后结算。"""
    if name != "危机信号":
        return None
    return {"effect": "加状态", "name": name, "tags": ["灵初", "正面"], "max_stacks": 1,
            "charges": max(1, int(hits))}


def _resolve_duration_side(duration, side, selector):
    """把「持续N个己阵/敌阵完整回合」的计数方换算成状态自身的倒计时单位。

    常规路径与并列宾语快路径（`_entry_effect_with_note`）共用这一份口径：
    - `side` 为 None（原文只写「持续N个完整回合」）时原样返回；
    - 状态持有方按选择器判断（「自身」「己阵…」「自身…」算己方；目标类选择器算敌方）；
    - 计数方与持有方不是同一阵营时改按「对方完整回合」递减（例如给自己挂「持续2个敌阵完整回合」）；
    - 选择器既不是己方也不是敌方时抛 `_Reject`（计数方不明确，不猜）。
    """
    if side is None:
        return duration
    allied = (selector == "自身" or selector.startswith("己阵")
              or selector.startswith("自身"))
    enemy = selector in ("目标", "目标神攻", "目标非神攻", "攻击目标全体", "敌阵所有精灵",
                         "敌阵同横排首位", "敌阵同横排末位", "敌阵同横排双攻最高",
                         "敌阵下1位出手", "目标同横排生命上限最低1位", "行动者")
    if not allied and not enemy:
        raise _Reject("完整回合的计数方与对象阵营不明确")
    if (side == "己阵") != allied:
        return dict(duration, unit="对方完整回合")
    return duration


def _status_effect(name, arg, charges, notes, selector, stacks=None):
    if name == "集中":
        if arg not in ("全体", "横向", "纵向"):
            raise _Reject("集中范围无法识别")
        status_name, tags, key, kind = "集中·" + arg, ("正面",), None, None
    else:
        spec = _STATUSES.get(name)
        if spec is None:
            raise _Reject(name)
        status_name = name
        tags, key, kind = spec
    effect = {"effect": "加状态", "name": status_name, "tags": list(tags), "max_stacks": 1}
    shared_notes = [value for kind_, value in notes if kind_ == "shared"]
    if len(shared_notes) > 1:
        raise _Reject("全阵共享次数重复")
    if key is not None:
        value = parse_param(arg) if arg is not None else None
        if kind == "any":
            if value is None or value <= 0:
                raise _Reject("%s 的参数 %s" % (name, arg))
            effect["params"] = {"rate": value} if "%" in arg else {"value": value}
        elif name == "瞬杀" and arg is None:
            pass
        elif value is None or (kind == "pct" and "%" not in arg) or (kind == "num" and "%" in arg):
            raise _Reject("%s 的参数 %s" % (name, arg))
        else:
            effect["params"] = {key: value * PARAM_SCALE.get(name, 1)}
    elif key is None and name != "集中" and arg is not None:
        raise _Reject("%s 不应带参数" % name)
    if name == "连携":
        # 「获得N次[连携]」：按份数记录获得量，词条插件凑齐后一次性发放 N 次待发连携
        effect["charges"] = charges or 1
        effect["duration"] = {"unit": "受击", "left": 1}
    elif stacks is not None:
        # 「N层[X]」：按层数记录，逐层累加（[无极灵力]每层单独获得）
        effect["stacks"] = stacks
    elif name in ("死亡复生", "连携储备", "暴击蓄力", "回气储备", "连携"):
        # 这些效果按次数储存；暴击蓄力每次完整出手最多消耗一层。
        effect["charges"] = charges or 1
    elif charges is not None:
        effect["charges"] = charges
    if name in ("气势之种", "灵盾之种", "八卦迷阵"):
        # 受击后钩子在受击时长递减之后运行，这几种一次性词条用次数表示，确保最后一次受击仍能结算。
        effect["charges"] = charges or 1
        effect.pop("duration", None)
    if name == "天权圣令":
        # 词条本身的两次计时独立于持有者其他天权圣令。
        effect["duration"] = {"unit": "对方完整回合", "left": 2}
    for kind_, value in notes:
        if kind_ in ("permanent", "permanent_gain"):
            # 永久效果不写 duration 字段；加状态积木的校验只接受合法时长字典。
            effect.pop("duration", None)
            if kind_ == "permanent_gain" and name in VALUE_KEYED:
                # trial-14 白骑士同源反复施加永久[受伤提升]会叠层；无上限状态才能由 StatusBook 累加层数。
                effect.pop("max_stacks", None)
        elif kind_ == "duration":
            duration, side = value
            if name in _ATTACK_SCOPED_STATUSES:
                continue                     # 「持续1次攻击」由词条在攻击后移除，不写时长
            if name in ("气势之种", "灵盾之种", "八卦迷阵") and duration["unit"] == "受击":
                continue
            if duration["unit"] == "出手" and name in ("免疫", "免伤", "闪避率提升"):
                duration = dict(duration, unit="受到攻击")
            effect["duration"] = _resolve_duration_side(duration, side, selector)
        elif kind_ == "cost":
            effect["cost"] = value
        elif kind_ == "params_if":
            # 「（若<条件>，则强化至N%）」：条件成立时替换本次状态发放的参数（满月 6789 的[暴击蓄力]）
            effect.setdefault("params_if", []).append(dict(value))
        elif kind_ == "upgrade":
            effect["upgrade"] = value
        elif kind_ == "stack":
            effect.pop("max_stacks")
        elif kind_ == "stack_duration":
            effect["stack_duration"] = True
        elif kind_ == "remove_on_death":
            effect.setdefault("params", {})["remove_on_death"] = True
    if shared_notes:
        shared_count = shared_notes[0]
        if shared_count is None:
            duration = effect.get("duration")
            if duration is None or duration["unit"] not in ("受击", "受到攻击"):
                raise _Reject("全阵共享受击次数需要受击持续次数")
            shared_count = duration["left"]
        effect["shared"] = shared_count
    if any(kind_ == "remove_on_unblocked_hit" for kind_, _ in notes):
        # 「受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]」：只给本次发放的这份状态加参数，
        # 由引擎在受击后检查（第 4 批 G1-1；闪避沿用引擎口径算一次受击）
        effect.setdefault("params", {})[REMOVE_ON_UNBLOCKED_HIT] = True
    if any(kind_ == "shared_pool" for kind_, _ in notes):
        # 「（共享触发次数）」：多次获得的词条共用一个次数池，池的次数 = 本次获得的次数（末炎 7136）
        effect["shared"] = effect.get("charges") or 1
    if name in ("气势之种", "灵盾之种", "八卦迷阵"):
        effect["charges"] = charges or 1
        effect.pop("duration", None)
    for kind_, value in notes:
        if kind_ == "first_gain_count":
            # 「（首次获得1次）」：把获得次数记进计数器，供词条插件判断「获得后的首次出手」
            effect["gain_counter"] = "获得·" + status_name
            effect["charges"] = value
    if "upgrade" in effect and "duration" not in effect:
        raise _Reject("强化至永久生效需要持续时间")
    if (name in INSTANCE_STATUSES and effect.get("duration") is not None
            and effect["duration"]["unit"] in ("完整回合", "对方完整回合")):
        # 「持续N个己阵/敌阵完整回合、每份各自生效」的写法：改挂 <名>·计时 的独立计时实例（每份分存），
        # 由该状态的词条插件在对应完整回合结束后逐份结算（第 3 批 D1 的[影月幽华]、[龙威断业]）
        effect["params"] = {"独立计时的完整回合数": effect["duration"]["left"]}
        effect["name"] = effect["name"] + "·计时"
        effect.pop("duration", None)
    return effect


def make_status_effect(name, arg=None, clause=None):
    """按状态表生成自身状态积木，供「拥有[X]」词条装配复用；生成不了时返回 None。

    clause 是原句：紧跟在该词条后的括号说明（持续时间等）与前面的「N次」照子句翻译的规则读入，
    没有说明时是永久状态；说明里有认不出的内容（例如附带阵容条件）时返回 None。
    """
    charges, notes = None, ()
    if clause:
        token = "[%s]" % (name if arg is None else "%s·%s" % (name, arg))
        at = clause.find(token)
        if at >= 0:
            m = re.search(r"(\d+)次$", clause[:at])
            if m is not None:
                charges = int(m.group(1))
            m = re.match(r"（([^（）]*)）", clause[at + len(token):])
            if m is not None:
                try:
                    notes = _annotations(m.group(1))
                except _Reject:
                    return None
                if any(kind not in ("duration", "permanent") for kind, _ in notes):
                    return None              # 次数限制、消耗等不是「拥有」状态本身的属性，不猜
    try:
        return _status_effect(name, arg, charges, notes, "自身")
    except _Reject:
        return None


def _status_name(text):
    """「暴击率永久提升」这类写法 → 状态名；「永久」夹在属性名与「提升」之间时逐个试掉。"""
    for name in (text, text.replace("永久", "")):
        if name in _STATUSES:
            return name
    return None


def _object(obj, selector, notes, raw=None):
    """一个宾语 → 积木；raw 是含括号说明的原文（有的写法要连括号一起看）。"""
    obj = re.sub(r"^(?:并)?获得", "", obj.strip())
    if obj.startswith("令自身"):
        obj = obj[len("令自身"):].strip()
    block_shield = _SHIELD_FROM_BLOCK.match((raw or obj).strip())
    if block_shield is not None:
        if any(kind not in ("limit", "block_power_formula") for kind, _ in notes):
            raise _Reject("格挡之力换算灵盾的说明")
        return {"effect": "加灵盾", "target_block_power": int(block_shield.group(1))}
    m = _ENTRY.match(obj)
    if m:
        charges, name, arg = (int(m.group(1)) if m.group(1) else None), m.group(3), m.group(4)
        stacks = charges if m.group(2) == "层" else None
        full = name if arg is None else "%s·%s" % (name, arg)
        if arg is not None and name not in _STATUSES and full in _STATUSES:
            # 状态名自身带「·」的（[命运领域·空]）：整名匹配状态表，不拆成「名·参数」
            name, arg = full, None
        if name == "热血焚火" and selector == "自身":
            # 它是给敌方横排首位的负面状态；单独给自身的写法仍按未知状态留在未建模里，
            # 不改变 tests/sim/test_clauses.py 既有的拒绝锁。
            raise _Reject(name)
        if name in _POINT_ENTRIES:
            # 用点数表示的状态（[神风聚灵]/[圣火助力]）：记成单位计数器，由词条插件按计数读取
            return {"effect": "改计数", "name": name, "value": charges or 1}
        if name in ("焚寂之力", "曼陀罗尖啸"):
            if arg is not None or any(kind not in ("limit", "duration") for kind, _ in notes):
                raise _Reject(name)
            converted = _status_effect("暴伤提升", "100%", None, (), selector)
            converted["duration"] = {"unit": "出手", "left": 1}
            return converted
        if name == "连携":
            if arg is not None:
                raise _Reject(name)
            effect = {"effect": "额外出手", "kind": name}
            if charges is not None:
                effect["times"] = charges
            return effect
        if name in _EXTRA:
            optional_recharge = (name == "连携" and all(
                kind == "limit" or (kind == "unknown" and value.startswith((
                    "有40%概率额外获得", "未获得则下次获得概率增加至100%"))) for kind, value in notes))
            if arg is not None or (any(k != "limit" for k, _ in notes) and not optional_recharge):
                raise _Reject(name)
            effect = {"effect": "额外出手", "kind": name}
            if charges is not None:
                effect["times"] = charges
            return effect
        if name in _STATUSES or name == "集中":
            unknown = [value for kind, value in notes if kind == "unknown"]
            charge_upgrade_is_optional = (name == "暴击蓄力" and unknown
                                          and all(value.startswith("若己阵所有带有[因缘果报]")
                                                  for value in unknown))
            if unknown and not charge_upgrade_is_optional:
                raise _Reject("状态的括号说明未建模")
            ignored = [value for kind, value in notes if kind == "ignored_concentration_condition"]
            if ignored and not (name == "集中" and arg == "全体"):
                raise _Reject("集中状态的移除说明无法识别")
            if name == "沉梦初醒" and charges is None:
                # [沉梦初醒]本身带 4 次计时（每次敌阵完整回合结束递减一份，用完即移除）
                charges = CHENMENG_CHARGES
            if name == "危机信号" and charges is None:
                # 天命「拥有5次[危机信号]」这类写法都会带次数；没带时按词条默认 5 次
                charges = CRISIS_CHARGES
            if name == "危机信号":
                # 把「N次」写进状态参数，词条插件按持有者状态结算
                effect = _cumulative_hit_status(name, charges)
                if effect is None:
                    raise _Reject(name)
                return effect
            effect = _status_effect(name, arg, charges, notes, selector, stacks)
            if name == "圣庭之种":
                # 「（首次获得1次）」：词条插件按获得次数判断「获得后的首次出手」；
                # 状态本身不按出手时长递减（由词条插件在那次出手结算后移除）
                effect["gain_counter"] = "获得·" + name
                effect["duration"] = {"unit": "受击", "left": 99}
            return effect
    else:
        m = _BARE_STAT.match(obj)                # 「获得暴击率永久提升20%」：不写方括号的属性提升
        if m is not None:
            name = _status_name(m.group(1))
            if name is not None:
                stat_notes = list(notes)
                if "永久" in m.group(1):
                    stat_notes.append(("permanent_gain", None))
                stat = name[:-2] if name.endswith("提升") else None
                if stat in _PANEL_SPECIAL_STATS and not any(
                        kind in ("duration", "charges") for kind, _ in notes):
                    # S8（F 系列，用户确认 F1）：原文没写持续时间的特殊属性提升是永久面板提升，
                    # 每次获得都累加（7580「前3个大回合开始时，获得暴击率提升10%」第 3 大回合起共 +30%）
                    return {"effect": "属性加成", "stat": stat, "value": parse_param(m.group(2) + "%")}
                return _status_effect(name, m.group(2) + "%", None, stat_notes, selector)
    non_limit = [(kind, value) for kind, value in notes if kind != "limit"]
    block_power_shield = (_SHIELD_FROM_BLOCK.match((raw or obj).strip()) is not None
                          and all(kind in ("limit", "block_power_formula")
                                  for kind, _ in non_limit))
    shield_supplement = (_SHIELD.match(obj) is not None
                         and (selector == "自身" or selector == "己阵存活持有者"
                              or selector.startswith("自身与己阵"))
                         and non_limit
                         and all(kind == "unknown" and value.startswith("首次触发时额外")
                                 for kind, value in non_limit))
    # 「获得[N]次[X]（共享触发次数）」：只有「共享次数」说明时不阻挡翻译（末炎 7136 的[莲座祝福]）
    shared_pool_note = any(kind == "shared_pool" for kind, _ in non_limit)
    if shared_pool_note and all(kind in ("duration", "permanent", "shared_pool", "limit")
                                for kind, _ in non_limit):
        non_limit = []
    if non_limit and not shield_supplement and not block_power_shield:
        raise _Reject("说明不适用于 %s" % obj)
    attack_up = re.match(r"^双攻提升(\d+(?:\.\d+)?)(万?)点$", obj)
    if attack_up is not None:
        # 「获得双攻提升20万点」：开战后加到双攻战斗属性上，不改面板（隐士 7411）
        value = float(attack_up.group(1)) * (10000 if attack_up.group(2) else 1)
        return {"effect": "属性加成", "stat": "双攻", "value": int(value), "mode": "flat"}
    m = re.match(r"^(\d+)点\[格挡之力\]$", obj)
    if m:
        return {"effect": "改计数", "name": "格挡之力", "value": int(m.group(1))}
    m = re.match(r"^(\d+)点\[闪避灵力\]$", obj)
    if m:
        # 「获得1次[迷魇缚茧]和300点[闪避灵力]」（维蕾塔 6940 超杀）：加到己阵的阵营资源
        return {"effect": "改阵营资源", "resource": "闪避灵力", "value": int(m.group(1)), "side": "己阵"}
    m = re.match(r"^(\d+)点\[([^\]]+)\]$", obj)
    if m:
        # 「获得2点[神风聚灵]」这类点数：没有专门积木的状态统一记成单位计数器
        # （[神风聚灵]由词条插件按计数读取；[格挡之力]另有专门积木，不走这里）
        name = m.group(2)
        if name in _POINT_ENTRIES:
            return {"effect": "改计数", "name": name, "value": int(m.group(1))}
    m = re.match(r"^(\d+)点\[(通灵之魂|格挡之力)\]$", obj)
    if m:
        return {"effect": "改计数", "name": m.group(2), "value": int(m.group(1))}
    m = _VIGOUR.match(obj)
    if m:
        return {"effect": "改气势", "value": int(m.group(1) or m.group(2))}
    m = _PSYCHIC_SOUL_GAIN.match(obj)
    if m:
        return {"effect": "改阵营资源", "resource": "通灵之魂", "value": int(m.group(1)), "side": "己阵"}
    m = _HEAL.match(obj)
    if m and (selector == "自身" or selector.startswith("自身与己阵")):
        effect = {"effect": "回血", "base_hp_rate": float(m.group(1) or m.group(2)) / 100}
        if selector.startswith("自身与己阵"):
            effect["base"] = "owner"
        return effect
    m = _SHIELD.match(obj)
    if m and (selector in ("自身", "己阵存活持有者", "自身身后神攻1位")
              or selector.startswith("自身与己阵")):
        unknown = [value for kind, value in notes if kind == "unknown"]
        if unknown and not all(value.startswith("首次触发时额外") for value in unknown):
            raise _Reject("灵盾的补充说明未建模")
        if any(kind not in ("limit", "unknown") for kind, _ in notes):
            raise _Reject("灵盾说明无法识别")
        effect = {"effect": "加灵盾", "base_hp_rate": float(m.group(1) or m.group(2)) / 100}
        if selector.startswith("自身与己阵") or selector == "自身身后神攻1位":
            effect["base"] = "owner"             # 「自身N%基础生命值上限」按施放者面板生命计
        return effect
    flat_shield = _FLAT_SHIELD.match(obj)
    if flat_shield is not None:
        # 「获得100万点灵盾」（光明王 6833 天命给神盾/神平衡契约精灵）：定值灵盾，不按基础生命比例
        if any(kind not in ("limit", "permanent") for kind, _ in notes):
            raise _Reject("定值灵盾的说明无法识别")
        return {"effect": "加灵盾",
                "value": int(float(flat_shield.group(1)) * (10000 if flat_shield.group(2) else 1))}
    raise _Reject(obj)


def _extra_action_token(token):
    """「N次[连携]」→ 额外出手积木（与 _object 对[连携]的口径一致）；不是[连携]时抛 _Reject。"""
    match = _ENTRY.match(token)
    if match is None or match.group(3) != "连携" or match.group(4) is not None:
        raise _Reject(token)
    effect = {"effect": "额外出手", "kind": "连携"}
    if match.group(1):
        effect["times"] = int(match.group(1))
    return effect


def _degrade_effect(target):
    """降级后落的那一条效果（换效果形态）：「降低气势100点」或「[超杀封印]」。

    原文只改效果本身，没重写时长（契约 §5.2 N6）⇒ 这里只认原文写出来的时长；原文没写时不写
    duration（与「下方同一句的满效果」各自独立，属待验证假设）。
    """
    text = target.strip()
    lower = _DEGRADE_LOWER_VIGOUR.match(text)
    if lower is not None:
        return {"effect": "改气势", "value": -int(lower.group("value"))}
    entry = _DEGRADE_ENTRY.match(text)
    if entry is None:
        raise _Reject(target)
    effect = _entry_token_effect(entry.group("token"))
    note = entry.group("note")
    if note:
        for kind, value in _annotations(note):
            if kind == "duration":
                effect["duration"] = value[0]
            else:
                raise _Reject(note)
    return effect


def _degrade_fallback(branch, target):
    """降级族括号 → cost.fallback（三形态，契约 §4.2）。认不出时整句留未建模。"""
    if branch == "效果降低时失效":
        return {"type": FALLBACK_NONE}
    if branch == "否则效果数值变为":
        # 「否则效果数值变为20%」：同一个状态、参数变小（44 档两处）；其余字段继承满效果
        percent = _DEGRADE_PERCENT.match(target.strip())
        if percent is None:
            raise _Reject(target)
        return {"type": FALLBACK_PARAMS, "params": {"value": float(percent.group("percent")) / 100}}
    return {"type": FALLBACK_REPLACE, "effects": [_degrade_effect(target)]}


def _entry_token_effect(token, selector="自身"):
    """「[名·参数]」→ 加状态积木（沿用状态表的参数写法）。认不出时抛 _Reject。"""
    match = _ENTRY.match(token)
    if match is None:
        raise _Reject(token)
    charges = int(match.group(1)) if match.group(1) else None
    name, arg = match.group(3), match.group(4)
    stacks = charges if match.group(2) == "层" else None
    full = name if arg is None else "%s·%s" % (name, arg)
    if arg is not None and name not in _STATUSES and full in _STATUSES:
        name, arg = full, None
    if name not in _STATUSES and name != "集中":
        raise _Reject(token)
    return _status_effect(name, arg, charges, (), selector, stacks)


def _segment(seg, timing, leftovers=None, carry=None):
    """一个动作片段（逗号分隔）→ (选择器, 积木列表, 触发限制列表, 是否需要持有者存活)。"""
    seg = seg.strip()
    # 「神速或神攻职业的契约精灵」（光明王 6833 天命）：去掉多写的「职业的」，按既有契约选择器处理
    seg = seg.replace("职业的契约精灵", "契约精灵")
    conjunction = seg.startswith("并") or seg.startswith("且")
    if seg.startswith("并"):
        seg = seg[1:]
    carried = None
    if seg.startswith("令其") and carry is not None:
        # 「令其…」承接前一段点名的对象（以撒 7006 超杀：「然后优先选择己阵…死亡的精灵，令其恢复…」）；
        # 没有承接对象时仍按既有的「令其获得」→ 赋能目标 处理
        carried = carry
        seg = seg[len("令其"):]
    inherited = None
    if conjunction and not seg.startswith("令") and carry in (
            "目标", "攻击目标全体", "目标神攻", "目标非神攻", "行动者", "敌阵与自身同站位"):
        # 「…，并永久获得[X]」：承接前一段的目标类对象（嬴政 6692 超杀「令目标获得…，并永久获得…」）；
        # 自带主语的「并令自身获得…」不承接（炼金 6506 超杀）
        inherited = carry

    def direct_psychic_action(text):
        action = _strip_parentheticals(text).strip()
        absorb = _PSYCHIC_SOUL_ABSORB.match(action)
        reduction = _PSYCHIC_SOUL_LOSS.match(action)
        per_target = _PSYCHIC_SOUL_PER_TARGET.match(action)
        if absorb is None and reduction is None and per_target is None:
            return None
        notes = []
        for paren in _parentheticals(text):
            notes.extend(_annotations(paren))
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("通灵之魂动作的说明")
        if per_target is not None:
            # 「每有1位攻击目标就降低敌阵N点通灵之魂」（女皇 6845 超杀）：按本次出手的目标数倍增
            effect = {"effect": "改阵营资源", "resource": "通灵之魂",
                      "value": -int(per_target.group(1)), "side": "敌阵", "per_target": True}
            return "自身", [effect], [value for kind, value in notes if kind == "limit"], False
        if absorb is not None:
            value = int(absorb.group(1))
            effects = [
                {"effect": "改阵营资源", "resource": "通灵之魂", "value": -value, "side": "敌阵"},
                {"effect": "改阵营资源", "resource": "通灵之魂", "value": value, "side": "己阵"},
            ]
            return "自身", effects, [value for kind, value in notes if kind == "limit"], False
        if reduction is not None:
            effect = {"effect": "改阵营资源", "resource": "通灵之魂",
                      "value": -int(reduction.group(1)), "side": "敌阵"}
            return "自身", [effect], [value for kind, value in notes if kind == "limit"], False
        return None

    parallel = _split_top(seg, "、")
    if len(parallel) > 1 and any(
            _PSYCHIC_SOUL_ABSORB.match(_strip_parentheticals(part).strip())
            or _PSYCHIC_SOUL_LOSS.match(_strip_parentheticals(part).strip()) for part in parallel):
        parsed = [direct_psychic_action(part) or _segment(part, timing) for part in parallel]
        selector = parsed[0][0]
        if any(item[0] != selector for item in parsed):
            raise _Reject("并列动作对象不一致")
        return selector, [effect for item in parsed for effect in item[1]], \
            [limit for item in parsed for limit in item[2]], False

    direct = direct_psychic_action(seg)
    if direct is not None:
        return direct
    dodge_gain = _DODGE_SOUL_GAIN.match(_strip_parentheticals(seg).strip())
    if dodge_gain is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("闪避灵力动作的说明")
        return "自身", [{"effect": "改阵营资源", "resource": "闪避灵力",
                         "value": int(dodge_gain.group(1)), "side": "己阵"}], \
            [value for kind, value in notes if kind == "limit"], False
    death_gain = _DEATH_COUNTER_GAIN.match(_strip_parentheticals(seg).strip())
    if death_gain is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        if any(kind != "per_dead_unit_once" for kind, _ in notes):
            raise _Reject("首次死亡计数的说明无法识别")
        return "自身", [{"effect": "改计数", "name": "轮回灵力", "value": int(death_gain.group(1))}], [], False
    panel_block = _PANEL_BLOCK_POWER.match(seg.strip())
    if panel_block is not None:
        return "自身", [{"effect": "改计数", "name": "格挡之力", "value": 0,
                         "panel_value": {"stat": panel_block.group(1),
                                         "factor": int(panel_block.group(2))}}], [], False
    shield_raise = _SHIELD_RAISE.match(_strip_parentheticals(seg).strip())
    if shield_raise is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        if any(kind not in ("ignored_condition", "limit") for kind, _ in notes):
            raise _Reject("灵盾提升的说明")
        value = int(shield_raise.group(1)) * (10000 if shield_raise.group(2) else 1)
        return "自身", [{"effect": "改灵盾", "to": value}], \
            [value for kind, value in notes if kind == "limit"], False
    destroy_rate = _DESTROY_RATE.match(_strip_parentheticals(seg).strip())
    if destroy_rate is not None:
        if timing not in ("出手结算后", "受击后"):
            raise _Reject("双攻最大值毁灭伤害的时机")
        if destroy_rate.group("lowest"):
            selector = "敌阵生命值最低%s位" % destroy_rate.group("lowest")
            split_total = False
        elif destroy_rate.group("row"):
            selector = "目标同横排存活单位"
            split_total = True
        else:
            selector, split_total = "目标", False
        effect = {"effect": "毁灭伤害", "rate": float(destroy_rate.group("rate")) / 100}
        if split_total:
            effect["split_total"] = True
        if timing in ("受到攻击前", "首次受到攻击后", "受到攻击后") and selector == "目标":
            selector = "行动者"
        return selector, [effect], [], False
    bracket_at = seg.find("[")
    verb = seg if bracket_at < 0 else seg[:bracket_at]
    permanent_at = verb.find("永久获得")
    permanent_gain = permanent_at >= 0
    if permanent_gain:
        seg = seg[:permanent_at] + "获得" + seg[permanent_at + len("永久获得"):]
    raw_heal_text = _strip_parentheticals(seg).strip()
    heal_text = raw_heal_text
    if heal_text.startswith("令自身"):
        heal_text = heal_text[len("令自身"):].strip()
    # 「令自身与[爱侣]精灵获得自身50%基础生命值上限的灵盾值（可触发3次）」（恋人 7255 超杀）：
    # 对象写成「[状态名]精灵」时按选择器「自身及持有该状态的存活精灵」处理
    status_ally = re.match(r"^(?:令自身|自身)与\[(?P<status>[^\]]+)\]精灵获得(?P<rest>.+)$", raw_heal_text)
    if status_ally is not None:
        shield = _SHIELD.match(_strip_parentheticals(status_ally.group("rest")).strip())
        if shield is None:
            raise _Reject("状态持有者灵盾")
        notes = []
        for paren in _parentheticals(seg):
            notes += _annotations(paren)
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("状态持有者灵盾的说明")
        effect = {"effect": "加灵盾", "base": "owner",
                  "base_hp_rate": float(shield.group(1) or shield.group(2)) / 100}
        return "自身及持有[%s]的存活精灵" % status_ally.group("status"), [effect], \
            [value for kind, value in notes if kind == "limit"], False
    consume_gain = _CONSUME_BACK_GAIN.match(heal_text)
    if consume_gain is not None:
        # 「令己阵站位最后的4位神平衡精灵(不包括自身)消耗88点[强化之力]获得[伤害提升·40%]」（阿洛伊斯 6618 天命）：
        # 每位各自付 88 点强化之力，不够的那位不获得；记录来源，供同句后半段「失去」按来源移除
        if not any("不包括自身" in paren for paren in _parentheticals(seg)):
            raise _Reject("「不包括自身」说明缺失")
        selector = "己阵站位最后%s位%s其他精灵" % (consume_gain.group(1), consume_gain.group(2))
        effect = _entry_token_effect(consume_gain.group(4), selector)
        effect["cost"] = {"kind": "强化之力", "value": int(consume_gain.group(3))}
        effect["record_source"] = True
        return selector, [effect], [], False
    lose_status = _LOSE_BACK_STATUS.match(heal_text)
    if lose_status is not None:
        # 「令这4位神平衡精灵失去[伤害提升·40%]」（阿洛伊斯 6618 天命）：按来源移除本效果发出去的那几份
        token = _ENTRY.match(lose_status.group(3))
        if token is None:
            raise _Reject(lose_status.group(3))
        return ("己阵站位最后%s位%s其他精灵" % (lose_status.group(1), lose_status.group(2)),
                [{"effect": "移除状态", "name": token.group(3), "from_owner": True}], [], False)
    contract_heal = _CONTRACT_LOW_HEAL.match(raw_heal_text)
    if contract_heal is not None:
        # 「令自身与自身的契约精灵中生命比例较低的1位（包含死亡精灵）恢复…」（夏因 6561 超杀/天命）：
        # 候选是持有者与它的契约/召唤单位（含已死亡），治疗量按被治疗者自己的面板生命（通用口径）
        parens = list(_parentheticals(seg))
        if "包含死亡精灵" not in parens:
            raise _Reject("契约精灵回血需要「包含死亡精灵」说明")
        notes = []
        for paren in parens:
            if paren == "包含死亡精灵":
                continue
            notes += _annotations(paren)
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("契约精灵回血的说明")
        effect = {"effect": "回血", "base_hp_rate": float(contract_heal.group(2)) / 100, "revive": True}
        return "自身及契约精灵生命比例较低1位", [effect], \
            [value for kind, value in notes if kind == "limit"], False
    m = _HEAL.match(heal_text)
    if m:
        notes = []
        for paren in _parentheticals(seg):
            notes += _annotations(paren, allow_unknown=leftovers is not None)
        limits = [value for kind, value in notes if kind == "limit"]
        ignored_scaling = [value for kind, value in notes
                           if kind == "unknown" and (value.startswith("每使用1位女性精灵就令该数值提升")
                                                      or value.startswith("上限100%"))]
        if any(kind != "limit" and value not in ignored_scaling for kind, value in notes):
            raise _Reject("回血说明")
        effect = {"effect": "回血", "base_hp_rate": float(m.group(1) or m.group(2)) / 100}
        selector = "自身"
        if carried is not None:
            # 「令其恢复…」：对象是上一段点名的那位；点名条件是「（且）死亡的精灵」，因此治疗可复活
            selector = carried
            if carried.startswith("己阵死亡"):
                effect["revive"] = True
        return selector, [effect], limits, False
    life_up = _LIFE_MAX_UP.match(_strip_parentheticals(seg).strip())
    if life_up is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren, allow_unknown=leftovers is not None))
        limits = [value for kind, value in notes if kind == "limit"]
        ignored_scaling = [value for kind, value in notes
                           if kind == "unknown" and (value.startswith("每使用1位女性精灵就令该数值提升")
                                                      or value.startswith("上限100%"))]
        if any(kind != "limit" and value not in ignored_scaling for kind, value in notes):
            raise _Reject("生命上限提升说明")
        return "自身", [{"effect": "生命上限提升", "rate": float(life_up.group(1)) / 100}], limits, False
    lowest_heal = _LOWEST_HEALTH_HEAL.match(heal_text)
    lowest_shield = _LOWEST_HEALTH_SHIELD.match(heal_text)
    if lowest_heal is not None or lowest_shield is not None:
        notes = []
        allow_dead_annotation = (lowest_heal is not None
                                 and "包含死亡精灵" in _parentheticals(seg)
                                 and "存活" not in heal_text)
        for paren in _parentheticals(seg):
            if allow_dead_annotation and paren == "包含死亡精灵":
                continue
            notes += _annotations(paren)
        limits = [value for kind, value in notes if kind == "limit"]
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("己阵生命值最低目标的回血或灵盾说明")
        match = lowest_heal or lowest_shield
        if lowest_heal is not None:
            rate = lowest_heal.group(2) or lowest_heal.group(3)
            living_only = "存活" in heal_text
            selector = "己阵存活生命值最低%s位" % match.group(1) if living_only else (
                "己阵生命值最低%s位" % match.group(1))
            effect = {"effect": "回血", "base_hp_rate": float(rate) / 100}
            if not living_only:
                effect["revive"] = True
        else:
            selector = "己阵存活生命值最低%s位" % match.group(1)
            effect = {"effect": "加灵盾", "base_hp_rate": float(lowest_shield.group(2)) / 100}
        return selector, [effect], limits, False
    column_heal = _COLUMN_LOWEST_HEAL.match(heal_text)
    if column_heal is not None:
        # 「令己阵同纵列精灵中生命值最低的2位恢复自身50%基础生命值上限的生命值」（7690 超杀）：
        # 同纵列里当前生命最低的 N 位；没写「包含死亡精灵」时不复活
        notes = []
        allow_dead_annotation = "包含死亡精灵" in _parentheticals(seg)
        for paren in _parentheticals(seg):
            if allow_dead_annotation and paren == "包含死亡精灵":
                continue
            notes += _annotations(paren)
        limits = [value for kind, value in notes if kind == "limit"]
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("己阵同纵列生命值最低目标的回血说明")
        rate = column_heal.group(2) or column_heal.group(3)
        effect = {"effect": "回血", "base_hp_rate": float(rate) / 100}
        if allow_dead_annotation:
            selector = "己阵同纵列生命值最低%s位" % column_heal.group(1)
            effect["revive"] = True
        else:
            selector = "己阵存活同纵列生命值最低%s位" % column_heal.group(1)
        return selector, [effect], limits, False
    ratio_heal = _ROW_RATIO_HEAL.match(_strip_parentheticals(seg).strip())
    if ratio_heal is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        if any(kind not in ("limit", "ignored_condition") for kind, _ in notes):
            raise _Reject("生命比例治疗的说明")
        return ("己阵生命比例不高于自身随机%s位其他存活精灵" % ratio_heal.group(1),
                [{"effect": "回血", "base_hp_rate": float(ratio_heal.group(2)) / 100}],
                [value for kind, value in notes if kind == "limit"], False)
    lower_block = _LOWER_BLOCK_POWER.match(_strip_parentheticals(seg).strip())
    if lower_block is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("降低格挡之力的说明")
        value = int(lower_block.group("value_a") or lower_block.group("value_b")
                    or lower_block.group("remove"))
        subject = lower_block.group("subject") or "目标"
        selector = _LOWER_BLOCK_POWER_SELECTORS.get(subject, subject)
        if selector == "目标" and timing in ("受到攻击前", "首次受到攻击后", "受到攻击后"):
            selector = "行动者"
        if selector == "目标" and timing not in ("出手前", "出手结算后", "攻击前"):
            raise _Reject("只有出手前或出手后有目标")
        return selector, [{"effect": "改计数", "name": "格挡之力", "value": -value}], \
            [value for kind, value in notes if kind == "limit"], False
    lower_vigour = _LOWER_VIGOUR.match(_strip_parentheticals(seg).strip())
    if lower_vigour is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        effect = {"effect": "改气势", "value": -int(lower_vigour.group("value"))}
        limits = []
        for kind, value in notes:
            if kind == "limit":
                limits.append(value)
            elif kind == "cost" and value.get("kind") == "抵抗之力":
                effect["cost"] = value
            else:
                raise _Reject("降低气势的说明")
        subject = lower_vigour.group("subject")
        selector = _LOWER_VIGOUR_SELECTORS.get(subject, subject)
        if selector == "目标" and timing in ("受到攻击前", "首次受到攻击后", "受到攻击后"):
            selector = "行动者"
        if selector == "目标" and timing not in ("出手前", "出手结算后", "攻击前", "受击后"):
            raise _Reject("只有出手前或出手后有目标")
        return selector, [effect], limits, False
    row_vigour = re.match(r"^令目标同横排气势最高的([1-9])位存活精灵获得", seg)
    row_defense = re.match(r"^令自身同横排使用的精灵中双防最大值最低的其他([1-9])位精灵获得", seg)
    own_random = _OWN_RANDOM_ELEMENTS_OBJECT.match(seg)
    own_random_selector = (_random_element_selector(own_random.group(1), own_random.group(2))
                           if own_random is not None else None)
    holders_all = _HOLDERS_ALL.match(_strip_parentheticals(seg).strip())
    if inherited is not None:
        selector = inherited
        rest = re.sub(r"^(?:永久)?获得", "", seg).strip()
    elif holders_all is not None:
        # 「令拥有[X]的所有精灵获得…」（我自不动 6641 天命）：双方全部持有该状态的单位
        selector = "拥有[%s]的所有精灵" % holders_all.group(1)
        rest = holders_all.group(2)
    elif own_random_selector is not None:
        # 「令己阵随机2位神草、神水、神火、神无极精灵获得…」（灵初天鹰守域 7616 超杀）
        selector = own_random_selector
        rest = seg[own_random.end():]
    elif row_vigour is not None:
        selector = "目标同横排气势最高%s位" % row_vigour.group(1)
        rest = seg[row_vigour.end():]
    elif row_defense is not None:
        selector = "同横排双防最大值最低其他%s位" % row_defense.group(1)
        rest = seg[row_defense.end():]
    else:
        named = re.match(r"^(?:令)?己阵生命值上限最高的?([1-9])位精灵获得", seg)
        enemy_named = re.match(r"^(?:令)?敌阵生命值上限最高(?:的)?([1-9])位存活精灵获得", seg)
        if named is not None:
            selector = "己阵生命值上限最高%s位" % named.group(1)
            rest = seg[named.end():]
        elif enemy_named is not None:
            # 「令敌阵生命值上限最高1位存活精灵获得[X]」（撼空龙皇 7257 超杀）
            selector = "敌阵生命值上限最高%s位存活精灵" % enemy_named.group(1)
            rest = seg[enemy_named.end():]
        elif re.match(r"^令己阵生命值比例(?:少于等于|不大于|不高于)灵初生神的随机[1-9]位其他精灵恢复",
                      seg) is not None:
            selector = "己阵生命比例不高于自身随机1位其他存活精灵"
            rest = re.sub(r"^令己阵生命值比例(?:少于等于|不大于|不高于)灵初生神的随机[1-9]位其他精灵",
                          "", seg)
        elif re.match(r"^(?:并)?令敌阵随机[1-9]位(?:存活)?精灵获得", seg) is not None:
            # 「出手后，令敌阵随机1位存活精灵获得[灵力枷锁]…」（次元龙 6847 天命）：
            # 随机选人沿用选择器「敌阵随机N位」（候选默认只含存活敌人）
            enemy_random = re.match(r"^(?:并)?令敌阵随机([1-9])位(?:存活)?精灵获得(?P<rest>.+)$", seg)
            selector = "敌阵随机%s位" % enemy_random.group(1)
            rest = enemy_random.group("rest")
        elif _ALIVE_OBJ.match(seg) is not None:
            # 「存活的<名字>获得…」：只有 1 位持有者时按「己阵存活持有者 + 持有者存活」处理（元素极 7396）
            selector = "己阵存活持有者"
            rest = _ALIVE_OBJ.match(seg).group(2)
        else:
            for prefix, selector in _SUBJECTS:
                if seg.startswith(prefix):
                    rest = seg[len(prefix):]
                    break
            else:
                raise _Reject(seg)
    if selector == "目标" and timing in ("受到攻击前", "首次受到攻击后", "受到攻击后"):
        selector = "行动者"
    # 「存活的<名字>获得…」等价于给持有者加「存活」条件（选择器己阵存活持有者）
    alive_owner = selector == "己阵存活持有者"
    if selector in ("目标", "目标神攻", "目标非神攻", "攻击目标全体") and timing not in (
            "出手前", "出手结算后", "攻击前"):
        raise _Reject("只有出手前或出手后有目标")
    explicit = []                                # 与 effects 对应：该宾语是否紧跟自己的括号说明
    effects, limits, part_leftovers = [], [], []
    # 「获得[A]和[B]（说明）」：第二个状态省略了「获得」时补回来（梵天 7185 天命）
    rest = re.sub(r"(?<=])([和、])(?=\[[^\]]+\]（)", r"\1获得", rest)
    parts = _split_top(rest, "与、和")
    shared_notes = []
    if len(parts) > 1 and _parentheticals(parts[-1]):
        for paren in _parentheticals(parts[-1]):
            try:
                shared_notes.extend(_annotations(paren, allow_unknown=leftovers is not None))
            except _Reject:
                shared_notes = []
                break
    for index, part in enumerate(parts):
        notes = []
        if permanent_gain:
            notes.append(("permanent_gain", None))
        own_notes = []
        for paren in _parentheticals(part):
            own_notes += _annotations(paren, allow_unknown=leftovers is not None)
        notes.extend(own_notes)
        obj = _strip_parentheticals(part).strip()
        status_match = _ENTRY.match(obj)
        status_name = status_match.group(3) if status_match is not None else None
        is_status = status_name is not None and (status_name in _STATUSES or status_name == "集中")
        # 末尾括号里的次数限制适用于前面的宾语（「…与…（上述所有效果每个大回合可触发3次）」）：
        # 前面的宾语只有自身状态与「永久」时共用该限制，自带其他说明或不是状态时不猜。
        if (index < len(parts) - 1 and is_status
                and any(kind == "limit" for kind, _ in shared_notes)):
            if all(kind in ("duration", "permanent") for kind, _ in own_notes):
                notes.extend(shared_notes)
        # 末尾括号只写持续时间时，它属于前面没有自带说明的状态宾语；相邻状态都能翻译时，各自保留该持续时间。
        elif (index < len(parts) - 1 and is_status
                and shared_notes and not own_notes
                and all(kind in ("duration", "permanent") for kind, _ in shared_notes)):
            notes.extend(shared_notes)
        try:
            effect = _object(obj, selector, notes, part.strip())
        except _Reject:
            if leftovers is None:
                raise
            part_leftovers.append(part.strip())  # 部分翻译：这个宾语留作未建模
            continue
        optional_recharge_notes = (effect.get("effect") == "额外出手" and effect.get("kind") == "连携"
                                   and all(kind == "limit" or (kind == "unknown" and value.startswith((
                                       "有40%概率额外获得", "未获得则下次获得概率增加至100%")))
                                           for kind, value in notes))
        if not optional_recharge_notes:
            part_leftovers.extend(value for kind, value in notes if kind == "unknown")
        limits += [v for k, v in notes if k == "limit"]
        limits += [dict(v, _local=True) for k, v in notes if k == "local_limit"]
        effects.append(effect)
        explicit.append(bool(_parentheticals(part)))
    # 末尾次数说明跟在未知状态后时，仍适用于同组内已翻译的效果。
    inherited_limits = [value for kind, value in shared_notes if kind == "limit"]
    for value in inherited_limits:
        if value not in limits and effects:
            limits.append(value)
    if not effects:
        raise _Reject("片段内没有可翻译的宾语")
    if timing in ("受击后", "攻击前", "受到攻击前") and any(
            effect.get("effect") == "额外出手" for effect in effects):
        raise _Reject("受击时机不支持额外出手")
    if leftovers is not None:
        leftovers.extend(part_leftovers)
    # 片段末尾的括号说明属于片段内全部宾语（如「获得[A]与[B]（持续1个大回合）」）已随最后一个宾语处理；
    # 前面的宾语没有带说明时，状态持续时间不确定，拒绝翻译
    if len(effects) > 1:
        last = effects[-1]
        for e, own in zip(effects[:-1], explicit[:-1]):
            if own:                              # 宾语紧跟自己的括号说明（女帝「获得[集中·全体]（持续1次受击）与[免疫之力]」），归属明确
                continue
            if e["effect"] == "加状态" and last["effect"] == "加状态" and e.get("duration") != last.get("duration"):
                raise _Reject("并列状态的持续时间不明确")
    # 「获得[A]和[B]（持续N…）」：末尾的持续时间只修饰 A、B 里「本来按次数生效」的那个（[隐身]），
    # [净邪断魄]这类词条状态是永久的（官方写法与白骑士 7188 一致，它本身只触发 1 次）。
    if any(effect.get("effect") == "加状态" and effect.get("name") in PERMANENT_ENTRY_STATUSES
           for effect in effects):
        for effect in effects:
            if effect.get("effect") == "加状态" and effect.get("name") in PERMANENT_ENTRY_STATUSES:
                effect.pop("duration", None)
    # 「获得[A]与[B]（持续N个敌阵完整回合，可触发3次）」里的「可触发3次」修饰的是**超杀后效果**每次
    # 各发一份状态（3 份并行、各持 N 个完整回合），不是「1 份状态最多被触发 3 次」⇒ 这类整句不能再
    # 生成 limit.per_battle，否则 3 次超杀后状态永久消失，后续受击不再结算。
    # 只对 ACCUMULATE_DURATION_STATUSES 白名单内的纯状态宾语生效（当前口径见 status.StatusBook.add 的
    # 累加分支），其余句式（灵盾/资源/额外出手等）行为不变。
    if limits and effects and all(
            effect.get("effect") == "加状态" and effect.get("duration") is not None
            and effect.get("name") in ACCUMULATE_DURATION_STATUSES for effect in effects):
        limits = [value for value in limits if "per_battle" not in value or value.get("per_round")]
    return selector, effects, limits, alive_owner


# 部分翻译只在正文（去掉括号说明后）没有整体条件时进行：条件会约束全部动作，丢掉一部分就改变了含义
_WHOLE_CONDITIONS = re.compile(r"若|则|概率|根据|每|否则|直到|期间")
_SCOPED_CONDITIONS = re.compile(r"概率|根据|每|直到|期间")
_OPTIONAL_TEAM_DODGE = re.compile(r"^(?:并)?令己阵在每个己阵完整回合结束后获得\d+点\[闪避灵力\]")


def _find_top_separator(text, separator):
    """查找不在括号说明或方括号状态名内的分隔文字。"""
    depth, brackets = 0, 0
    for i, ch in enumerate(text):
        if depth == 0 and brackets == 0 and text.startswith(separator, i):
            return i
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        elif ch == "[":
            brackets += 1
        elif ch == "]":
            brackets = max(0, brackets - 1)
    return None


def _conditional_conditions(text, allow_unknown=False):
    """条件文本 → (成立条件, 否则条件或 None)。

    allow_unknown=True 时返回第三个元素：认不出的条件原文列表（调用方决定是否只翻动作并在 note 里说明）。
    """
    true_if, false_if, atoms = {}, {}, []
    unknown_conditions = []
    each_elements, max_same_element = None, None
    for atom in text.split("且"):
        atom = atom.strip().strip("，,")
        if not atom:
            raise _Reject("空条件")
        row_count = re.match(r"^敌阵同横排存在(\d+)位精灵$", atom)
        hp_rate = re.match(r"^自身当前生命值(?:比例)?大于等于(\d+(?:\.\d+)?)%$", atom)
        owner_alive = atom == "自身存活"
        dead_count = re.match(r"^己阵死亡的精灵数量大于等于(\d+)位$", atom)
        own_dead_count = re.match(r"^己阵死亡精灵数大于等于(\d+)$", atom)
        enemy_dead_lte = re.match(r"^敌阵死亡精灵数量小于等于(\d+)位$", atom)
        god_kinds = re.match(r"^己阵使用精灵的神属性种类大于等于(\d+)种$", atom)
        same_element_count = re.match(
            r"^己阵使用与自身相同神属性的其他精灵数量大于等于(\d+)位$", atom)
        no_action_count = re.match(r"^敌阵带有无法行动状态的精灵数量大于等于(\d+)$", atom)
        resource_gte = re.match(r"^己阵拥有的\[([^\]]+)\]大于等于(\d+)点$", atom)
        status_all_dead = re.match(r"^己阵所有带有\[([^\]]+)\]的精灵都死亡$", atom)
        charges_out = re.match(r"^自身\[([^\]]+)\]次数耗尽$", atom)
        same_slot_alive = atom == "敌阵与自身同站位的精灵存活"
        enemy_status = re.match(r"^敌阵存在有\[([^\]]+)\]的存活精灵$", atom)
        target_count = re.match(r"^攻击(\d+)位不同的目标$", atom)
        resist = re.match(r"^自身拥有的\[抵抗之力\]大于等于(\d+)点$", atom)
        block_power = re.match(r"^自身拥有的\[格挡之力\]大于等于(\d+)点$", atom)
        slot_column = re.match(r"^自身在第([1-9])纵列$", atom)
        base_crit = re.match(r"^自身基础暴击率大于等于(\d+(?:\.\d+)?)%$", atom)
        resource_lte = re.match(r"^己阵\[([^\]]+)\]小于等于(\d+)点$", atom)
        contract_race = re.match(r"^契约精灵是([^，]+)$", atom)
        row_element_kinds = re.match(r"^所在横排双方使用的所有精灵属性种类大于等于(\d+)种$", atom)
        row_god_kinds = re.match(r"^双方阵型同横排使用的精灵神属性种类大于等于(\d+)种$", atom)
        row_speed_gt = atom == "己阵同横排存活精灵的速度之和大于敌阵同横排存活精灵的速度之和"
        enemy_row_status = re.match(r"^敌阵同横排存在拥有\[([^\]]+)\]的精灵$", atom)
        enemy_row_status_alive = re.match(r"^敌阵同横排存在拥有\[([^\]]+)\]的存活精灵$", atom)
        alive_race = re.match(r"^([\u4e00-\u9fa5]+)存活$", atom)
        same_element = re.match(r"^己阵使用(.+?)精灵中相同神属性精灵数量大于等于(\d+)位$", atom)
        elements_each = re.match(r"^己阵使用(.+?)精灵分别至少1位$", atom)
        same_element_lte = re.match(r"^相同神属性精灵数量小于等于(\d+)位$", atom)
        alive_god_kinds = re.match(r"^己阵存活精灵中，包含(.+?)的神属性种类大于等于(\d+)种$", atom)
        if god_kinds is not None:
            pass
        elif elements_each is not None:
            each_elements = _god_element_codes(elements_each.group(1))
            if each_elements is None:
                raise _Reject(atom)
            continue
        if same_element_lte is not None:
            max_same_element = int(same_element_lte.group(1))
            continue
        if dead_count:
            key, value, inverse = "team.dead_count_gte", int(dead_count.group(1)), "team.dead_count_lt"
        elif own_dead_count:
            key, value, inverse = "team.dead_count_gte", int(own_dead_count.group(1)), "team.dead_count_lt"
        elif enemy_dead_lte:
            key, value, inverse = "enemy.dead_count_lte", int(enemy_dead_lte.group(1)), "enemy.dead_count_gt"
        elif god_kinds:
            key, value, inverse = "team.god_element_kinds_gte", int(god_kinds.group(1)), None
        elif same_element_count:
            key, value, inverse = ("owner.team_same_element_count_gte",
                                   int(same_element_count.group(1)), None)
        elif same_element:
            elements = _god_element_codes(same_element.group(1))
            if elements is None:
                raise _Reject(atom)
            key, value, inverse = "team.same_god_element_gte", {
                "elements": elements, "value": int(same_element.group(2))}, None
        elif alive_god_kinds:
            elements = _god_element_codes(alive_god_kinds.group(1))
            if elements is None:
                raise _Reject(atom)
            key, value, inverse = "team.alive_god_element_kinds_gte", {
                "elements": elements, "value": int(alive_god_kinds.group(2))}, None
        elif no_action_count:
            key, value, inverse = "enemy.no_action_count_gte", int(no_action_count.group(1)), \
                "enemy.no_action_count_lte"
        elif resource_gte:
            key, value, inverse = "team.resource_gte", {
                "name": resource_gte.group(1), "value": int(resource_gte.group(2))}, None
        elif status_all_dead:
            key, value, inverse = "team.status_all_dead", status_all_dead.group(1), None
        elif charges_out:
            key, value, inverse = "owner.status_charges_lte", {
                "name": charges_out.group(1), "value": 0}, None
        elif same_slot_alive:
            key, value, inverse = "enemy.same_slot_alive", True, "enemy.same_slot_alive"
        elif enemy_status:
            key, value, inverse = "enemy.any_status", enemy_status.group(1), None
        elif target_count:
            key, value, inverse = "event.target_count_gte", int(target_count.group(1)), None
        elif atom == "自身身前相邻站位有使用女性精灵":
            key, value, inverse = "owner.front_adjacent_female", True, "owner.front_adjacent_female"
        elif base_crit:
            key, value, inverse = "owner.base_crit_gte", float(base_crit.group(1)) / 100, None
        elif resist:
            key, value, inverse = "owner.resist_power_gte", int(resist.group(1)), None
        elif block_power:
            # 「若自身拥有的[格挡之力]大于等于400点，则获得[瞬杀]」（神龙 7261 超杀）：
            # 追加时把点数记在单位计数器「格挡之力」上
            key, value, inverse = "owner.counter_gte", {
                "name": "格挡之力", "value": int(block_power.group(1))}, None
        elif slot_column:
            # 「若自身在第1纵列，则…，否则…」（神魔无极·修诺 7700 超杀）：0 基纵列 = 纵深 slot // 3，
            # 第 N 纵列的格子编号见 _column_slots；反面用 owner.slot_not_in
            key, value, inverse = "owner.slot_in", _column_slots(int(slot_column.group(1)) - 1), \
                "owner.slot_not_in"
        elif resource_lte:
            key, value, inverse = "team.resource_between", {
                "name": resource_lte.group(1), "min": 0, "max": int(resource_lte.group(2))}, None
        elif contract_race is not None and contract_race.group(1) in _SPIRIT_RACES:
            # 「若契约精灵是灵初奇迹五王」（蜜蕊可 7274/7282 超杀）：按契约单位本体 raceId 判断
            key, value, inverse = "owner.contract_race_in", list(_SPIRIT_RACES[contract_race.group(1)]), None
        elif row_element_kinds:
            key, value, inverse = "both_sides.row_element_kinds_gte", int(row_element_kinds.group(1)), None
        elif row_god_kinds:
            key, value, inverse = "both_sides.row_god_element_kinds_gte", int(row_god_kinds.group(1)), None
        elif row_speed_gt:
            key, value, inverse = "owner.row_speed_gt_enemy", True, None
        elif enemy_row_status is not None:
            # 「敌阵同横排存在拥有[X]的精灵」（死令 7569 天命）：开战时按存活单位判定
            key, value, inverse = "enemy.same_row_status", enemy_row_status.group(1), None
        elif enemy_row_status_alive is not None:
            key, value, inverse = "enemy.same_row_status", enemy_row_status_alive.group(1), None
        elif alive_race is not None and alive_race.group(1) in _SPIRIT_RACES:
            # 「若灵初风神存活」（泽非尔 7155 天命）：该本体在场上（任一存活单位）才成立
            key, value, inverse = "any_race_alive", list(_SPIRIT_RACES[alive_race.group(1)]), None
        elif atom == "己阵没有拥有[集中]的存活精灵":
            key, value, inverse = "owner.team_no_status", "集中", "owner.team_has_status"
        elif row_count:
            key, value, inverse = "enemy.same_row_count_gte", int(row_count.group(1)), None
        elif atom == "自身满血":
            # 保留旧句式既有的插件条件结构；新句式使用明确的 owner 条件。
            key, value, inverse = "actor.hp_full", True, "actor.hp_full"
        elif atom == "自身生命值为满":
            key, value, inverse = "owner.hp_full", True, "owner.hp_full"
        elif atom == "自身不是神使":
            key, value, inverse = "owner.is_servant", False, None
        elif atom == "自身的赋能目标存活":
            key, value, inverse = "owner.element_target_alive", True, None
        elif atom == "攻击目标中有任意目标拥有灵盾值":
            key, value, inverse = "targets.any_shield", True, "targets.any_shield"
        elif atom == "目标拥有灵盾值":
            key, value, inverse = "target.has_shield", True, "target.has_shield"
        elif atom == "目标没有灵盾值":
            key, value, inverse = "target.has_shield", False, "target.has_shield"
        elif atom == "攻击男性精灵":
            key, value, inverse = "target.sex", "男", "target.sex"
        elif atom == "触发闪避":
            key, value, inverse = "event.dodged", True, None
        elif atom == "触发免疫":
            key, value, inverse = "event.immune", True, None
        elif owner_alive:
            key, value, inverse = "owner.alive", True, None
        elif hp_rate:
            key, value, inverse = "owner.hp_rate_gte", float(hp_rate.group(1)) / 100, None
        elif atom.startswith("攻击") and atom.endswith("精灵"):
            jobs = [job.strip() for job in re.split(r"[或、]", atom[len("攻击"):-len("精灵")])]
            if not jobs or any(job not in BASE_JOBS for job in jobs):
                raise _Reject(atom)
            key, value, inverse = "target.base_job_in", jobs, "target.base_job_not_in"
        else:
            # 连击、连携等不带「状态」时指额外出手，不按状态条件翻译。
            m = re.match(r"^自身(?:有|拥有)\[([^\]·]+)\](状态)?$", atom)
            if m and (m.group(2) is not None or m.group(1) not in _EXTRA):
                key, value, inverse = "owner.status", m.group(1), "owner.no_status"
            else:
                m = re.match(r"^目标有\[([^\]·]+)\]状态$", atom)
                if m:
                    key, value, inverse = "target.status", m.group(1), None
                elif atom == "携带契约精灵" or atom == "自身携带契约精灵":
                    key, value, inverse = "owner.has_contract", True, "owner.has_contract"
                elif re.match(r"^己阵使用女性精灵大于等于(\d+)位$", atom):
                    key, value, inverse = "owner.team_sex_count_gte", {
                        "sex": "女",
                        "count": int(atom[len("己阵使用女性精灵大于等于"):-1])}, None
                elif atom == "己阵没有使用男性精灵":
                    key, value, inverse = "owner.team_sex_count_lte", {"sex": "男", "count": 0}, None
                elif re.match(r"^己阵使用神攻职业精灵数量少于等于(\d+)位$", atom):
                    # 「神攻职业人数 ≤ N」：right 写数字 N
                    key, value, inverse = "team.job_count_cmp", {
                        "left": ["神攻"], "op": "lte",
                        "right": int(atom[len("己阵使用神攻职业精灵数量少于等于"):-1])}, None
                else:
                    if allow_unknown:
                        # 条件里认不出的原子：只在明确允许时放行，由调用方并入 note 说明
                        unknown_conditions.append(atom)
                        continue
                    raise _Reject(atom)
        if key in true_if and true_if[key] != value:
            raise _Reject("同一条件无法重复表示")
        true_if[key] = value
        if inverse is not None:
            inverse_value = (not value) if key in (
                "owner.has_contract", "actor.hp_full", "owner.hp_full", "owner.front_adjacent_female",
                "targets.any_shield", "target.has_shield", "enemy.same_slot_alive") else value
            if key == "enemy.no_action_count_gte":
                # 「数量大于等于N」的反面是「数量小于等于 N-1」
                inverse_value = max(0, int(value) - 1)
            if key == "target.sex":
                inverse_value = "女" if value == "男" else "男"
            if inverse in false_if and false_if[inverse] != inverse_value:
                raise _Reject("同一条件无法重复表示")
            false_if[inverse] = inverse_value
        atoms.append((key, value))
    if each_elements is not None or max_same_element is not None:
        if each_elements is None or max_same_element is None:
            raise _Reject("相同神属性数量条件不完整")
        true_if["team.god_elements_each_and_max_lte"] = {
            "elements": each_elements, "max": max_same_element}
        atoms.append(("team.god_elements_each_and_max_lte", true_if[
            "team.god_elements_each_and_max_lte"]))
    # 多个「且」的否则是逻辑「或」，当前插件条件只能表示「且」，不能安全地取反。
    if len(set((key, repr(value)) for key, value in atoms)) != 1:
        false_if = None
    elif not false_if:                           # 条件没有可用的反面写法：否则分支不翻译（否则会无条件触发）
        false_if = None
    elif any(key == "target.status" for key, _ in atoms):
        false_if = None
    if allow_unknown:
        return true_if, false_if, unknown_conditions
    return true_if, false_if


def _god_element_codes(text):
    """神属性名称列表 → 与开战属性一致的数字字符串。"""
    from .psychic import ELEMENTS

    names = text.split("、")
    if not names or any(name not in ELEMENTS for name in names) or len(set(names)) != len(names):
        return None
    return [ELEMENTS[name] for name in names]


def _random_element_selector(count_text, names_text):
    """「2」「神草、神水、神火、神无极」→ 选择器「己阵随机2位神草神水神火神无极」。

    属性名按官方神属性表核对（含神幻 28），认不出的返回 None（交给后面的通用流程，不整句拒绝）。
    「存活」可写在属性名前后（「神草、神水的存活精灵」），不参与匹配。
    """
    from .plugins import ELEMENT_CODES

    names = []
    for part in names_text.split("、"):
        part = part.strip()
        if part.startswith("存活"):
            part = part[len("存活"):]
        if part.endswith("存活"):
            part = part[:-len("存活")]
        if part not in ELEMENT_CODES:
            return None
        names.append(part)
    if not names:
        return None
    return "己阵随机%s位%s" % (count_text, "".join(names))


def _conditional_action(action, timing, cond, leftovers=None):
    """一个条件分支的动作 → 按不同对象生成一个或多个触发器。"""
    action = action.strip()
    target_before = re.match(r"^在攻击第(\d+)位目标前", action)
    if target_before is not None:
        # 「在攻击第N位目标前」：按本次出手里第 N 个不同目标的第一段「攻击前」结算（星格 6802 超杀）；
        # 已经打到第 N 位就说明「攻击N位不同的目标」成立，原来的目标数条件不再需要
        action = action[target_before.end():].lstrip("，, ")
        timing = "攻击前"
        cond = dict(cond)
        cond.pop("event.target_count_gte", None)
        cond["event.distinct_index_eq"] = int(target_before.group(1))
    if action.startswith("额外"):
        action = action[len("额外"):].lstrip()
    if not action:
        raise _Reject("空动作")
    triggers, limits, bare, part_leftovers = [], [], False, []
    for seg in _split_top(action, "，,"):
        try:
            part_selector, part_effects, part_limits, _alive = _segment(seg, timing, part_leftovers)
        except _Reject:
            if leftovers is None:
                raise
            part_leftovers.append(seg.strip())
            continue
        target, filt = _target_filter(part_selector)
        if (triggers and triggers[-1]["target"] == target
                and triggers[-1].get("filter") == filt):
            triggers[-1]["do"].extend(part_effects)
        else:
            triggers.append(_trigger_target(timing, cond, part_selector, part_effects))
        if part_limits:
            limits.extend(part_limits)
        else:
            bare = True
    unique = []
    for item in limits:
        if item not in unique:
            unique.append(item)
    if len(unique) > 1 or (unique and bare):
        raise _Reject("触发限制不一致")
    if not triggers:
        raise _Reject("条件分支内没有可翻译的动作")
    if leftovers is not None:
        leftovers.extend(part_leftovers)
    if unique:
        if len(triggers) > 1:
            raise _Reject("多个对象共享触发限制")
        triggers[0]["limit"] = unique[0]
    return triggers


def _conditional_triggers(body, timing, cond, leftovers=None, allow_hit_result=False):
    """识别受支持的「若…则…，否则…」句式；允许前面带「进入战斗时，」这类时机前缀。"""
    prefix = re.match(r"^(?:进入战斗时，|出手前，|出手后，)(?=若)", body)
    if prefix is not None:
        body = body[prefix.end():]
        if timing == "开战":
            timing = "开战"
    if not body.startswith("若"):
        raise _Reject("不是条件句")
    # 「若<条件>，则…」的动作里带时机（元素极 7396 天命）时交给正文处理
    if re.match(r"^(?:前|第)\d+个大回合开始时[，,]", body):
        raise _Reject("时机写在条件动作里")
    split_then = _find_top_separator(body, "，则")
    if split_then is None:
        split_then = _find_top_separator(body, "，")
        if split_then is None:
            raise _Reject("条件句缺少动作")
    condition_text = body[len("若"):split_then].strip()
    marker = "，则" if body.startswith("，则", split_then) else "，"
    branches = body[split_then + len(marker):].strip()
    split_else = _find_top_separator(branches, "，否则")
    if split_else is None:
        then_action, else_action = branches, None
    else:
        then_action = branches[:split_else].strip()
        else_action = branches[split_else + len("，否则"):].strip()
    true_cond, false_cond, unknown_cond = _conditional_conditions(condition_text, allow_unknown=True)
    # 认不出的条件：只有白名单里明确「条件未建模但动作可翻译」的写法才放行（第 2 批 C2），
    # 其余仍然整条不翻译（未知条件不能当成恒成立）。
    unmodeled_conditions = []
    if unknown_cond:
        if else_action is not None or any(
                atom not in _UNMODELED_CONDITION_ATOMS for atom in unknown_cond):
            raise _Reject("条件 %s 未建模" % "；".join(unknown_cond))
        unmodeled_conditions = list(unknown_cond)
    if not allow_hit_result and any(key in ("event.dodged", "event.immune") for key in true_cond):
        raise _Reject("触发闪避或免疫的条件只支持受到攻击后")
    if else_action is not None and any(key == "target.status" for key in true_cond):
        raise _Reject("目标状态条件不支持否则")
    then_if = dict(cond)
    then_if.update(true_cond)
    if false_cond is not None:
        else_if = dict(cond)
        else_if.update(false_cond)
    else:
        else_if = None
    branch_triggers, branch_leftovers = [], []
    try:
        branch_triggers.extend(_conditional_action(then_action, timing, then_if, branch_leftovers))
    except _Reject:
        branch_leftovers.append("则" + then_action)
    if else_action is not None:
        if else_if is None:
            branch_leftovers.append("否则" + else_action)
        else:
            try:
                branch_triggers.extend(_conditional_action(else_action, timing, else_if, branch_leftovers))
            except _Reject:
                branch_leftovers.append("否则" + else_action)
    if not branch_triggers:
        raise _Reject("没有可翻译的条件分支")
    # 「上述所有效果可触发N次」写在最后一个分支末尾，管的是整句：各分支共用同一个计数（limit.group）
    whole = [dict(t["limit"]) for t in branch_triggers if t.get("limit") and t["limit"].get("whole")]
    if whole:
        if any(x != whole[0] for x in whole):
            raise _Reject("整句次数限制与分支不一致")
        shared = dict(whole[0], group="上述所有效果")
        shared.pop("whole")
        for trigger in branch_triggers:
            if trigger.get("limit") and not trigger["limit"].get("whole"):
                raise _Reject("分支自带次数限制")
            trigger["limit"] = dict(shared)
    if leftovers is not None:
        leftovers.extend(branch_leftovers)
    if unmodeled_conditions:
        # 认不出的条件只翻动作：把条件原文登记在触发器上，由 _finish_triggers 收尾时写进 note
        for trigger in branch_triggers:
            trigger["__unmodeled_conditions__"] = list(unmodeled_conditions)
        _CONDITION_NOTES.extend(unmodeled_conditions)
    return branch_triggers


def _translate_probability_instant(clause, source, plugin_id, origin, skill_id, leftovers=None):
    """翻译指定概率瞬杀句式；返回 (是否命中句式, 插件)。"""
    parsed = _probability_instant(clause, source)
    if parsed is None:
        return False, None
    normalized, chance = parsed[0], parsed[1]
    condition = parsed[2] if len(parsed) > 2 else None
    try:
        plugin = _translate(normalized, source, plugin_id, origin, skill_id, leftovers)
    except _Reject:
        return True, None
    if plugin is None:
        return True, None
    conditions = []
    if condition is not None:
        try:
            conditions, _false = _conditional_conditions(condition)
        except _Reject:
            return True, None
    found = False
    for trigger in plugin["triggers"]:
        for effect in trigger["do"]:
            if effect.get("effect") == "加状态" and effect.get("name") == "瞬杀":
                effect["charges"] = 1
                effect.setdefault("params", {})["chance"] = chance
                found = True
    if not found:
        return True, None
    if conditions:
        # 「若己阵没有使用男性精灵，则触发概率提升至100%」：条件满足时替换本次概率
        for trigger in plugin["triggers"]:
            for effect in trigger.get("do", ()):
                if effect.get("effect") == "加状态" and effect.get("name") == "瞬杀" \
                        and effect.get("params", {}).get("chance") == chance:
                    effect["params"]["chance_if"] = {"if": dict(conditions), "chance": 1.0}
    plugin["source"]["text"] = clause
    plugin["note"] += "；瞬杀触发概率为 %.1f%%" % (chance * 100)
    if condition is not None:
        plugin["note"] += "；条件「%s」满足时提升至 100%%（待验证）" % condition
    return True, plugin


def _translate_cumulative_damage_clause(clause, source, plugin_id, origin):
    pattern = re.compile(
        r"^自身受到攻击后，每累计令(\d+(?:\.\d+)?)%攻击伤害触发格挡，获得\[曼陀罗尖啸\]"
        r"（持续1次攻击）、暴击率永久提升(\d+(?:\.\d+)?)%（上述所有效果可触发(\d+)次）$")
    match = pattern.match(clause.strip())
    if match is None or source != "legend":
        return None
    threshold, crit, limit = float(match.group(1)), float(match.group(2)) / 100, int(match.group(3))
    effects = [
        {"effect": "加状态", "name": "暴伤提升", "tags": ["灵初", "正面"], "max_stacks": 1,
         "params": {"value": 1.0}, "duration": {"unit": "出手", "left": 1}},
        {"effect": "加状态", "name": "暴击率提升", "tags": ["灵初", "正面"],
         "params": {"value": crit}},
    ]
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": "只累计持有者成功格挡的受击段倍率百分数；每满阈值触发一次效果，单段超额可连续触发，最多触发%d次；不模拟额外格挡判定" % limit,
            "triggers": [{"when": "受击后", "if": {"target.is_owner": True, "event.blocked": True}, "target": "自身",
                          "do": [{"effect": "累计伤害触发", "counter": "曼陀罗累计", "threshold": int(threshold),
                                  "max_triggers": limit, "effects": effects}]}]}


def _finalize_batch2_triggers(triggers, head, text, round_pair=None):
    """落实本批需要跨时机或特殊计数口径的触发器形状。"""
    if head == "首次死亡后":
        for trigger in triggers:
            trigger.setdefault("limit", {})["per_battle"] = 1
            for effect in trigger["do"]:
                if effect.get("effect") == "回血":
                    effect["revive"] = True
    elif head == "首次受到攻击后":
        for trigger in triggers:
            trigger.setdefault("limit", {})["per_battle"] = 1
    elif head == "己阵精灵触发暴击后":
        for trigger in triggers:
            limit = trigger.setdefault("limit", {})
            limit.update({"per_battle": 1, "per_actor": True})
    elif round_pair is not None:
        first, second = int(round_pair.group(1)), int(round_pair.group(2))
        result = []
        for round_number in (first, second):
            for trigger in triggers:
                item = copy.deepcopy(trigger)
                item.setdefault("if", {}).update({"round.gte": round_number,
                                                   "round.lte": round_number})
                result.append(item)
        triggers[:] = result
    if head == "攻击后或受到攻击后":
        result = []
        for trigger in triggers:
            attack = copy.deepcopy(trigger)
            attack["limit"] = dict(attack.get("limit") or {}, per_round=2,
                                   group="攻击后或受到攻击后", group_mode="same_event")
            result.append(attack)
            received = copy.deepcopy(trigger)
            received["if"] = dict(received.get("if") or {})
            received["if"].pop("actor.is_owner", None)
            received["if"].pop("skill.kind", None)
            received["if"]["target.is_owner"] = True
            if received.get("target") == "目标":
                received["target"] = "行动者"
            received["limit"] = dict(received.get("limit") or {}, per_round=2,
                                      group="攻击后或受到攻击后", group_mode="same_event")
            result.append(received)
        triggers[:] = result
    elif head == "恢复生命值后或获得[灵力枷锁]后":
        result = []
        for trigger in triggers:
            recovery = copy.deepcopy(trigger)
            if recovery.get("limit") is not None:
                # 两个时机共用同一份次数上限（原文「可触发N次」）；没有次数说明时不建 limit
                recovery["limit"] = dict(recovery["limit"], group="恢复生命值或获得灵力枷锁")
            result.append(recovery)
            lock = copy.deepcopy(trigger)
            lock["when"] = "获得无法行动"
            # 原文点名[灵力枷锁]：只在这一种无法行动状态获得时触发（第 2 批 D，[无法行动]不触发）
            lock["if"] = dict(lock.get("if") or {}, **{"event.status": "灵力枷锁"})
            if lock.get("limit") is not None:
                lock["limit"] = dict(lock["limit"], group="恢复生命值或获得灵力枷锁")
            result.append(lock)
        triggers[:] = result
    if "每使用1位女性精灵" in text:
        # 按题面允许先只采用基础值；注记要明确动态上阵人数未纳入。
        return "女性精灵数量带来的数值提升未建模，按基础数值处理"
    if "有40%概率额外获得1次[回气储备]" in text:
        # 「有40%概率额外获得1次[回气储备]，未获得则下次获得概率增加至100%」（6874 天命）：
        # 用单位计数器当保底档位——计数 0 时 40%、计数 ≥1 时 100%；获得后计数清零，没获得时置 1。
        # 概率走引擎随机数（judge.rng），同种子可复现；「可触发N次」是整条（连携 + 概率回气储备）共用的额度。
        counter = "回气储备加成"
        reserve = {"effect": "加状态", "name": "回气储备", "tags": ["灵初", "正面"],
                   "charges": 1, "max_stacks": 1}
        reset = {"effect": "改计数", "name": counter, "value": 0, "set": True}
        fallback = {"effect": "改计数", "name": counter, "value": 1, "set": True}
        add_once = [dict(reserve), dict(reset)]
        effect = {"effect": "条件执行",
                  "if": {"owner.counter_gte": {"name": counter, "value": 1}},
                  "effects": add_once,
                  "otherwise": [{"effect": "概率执行", "chance": 0.4,
                                 "effects": [dict(reserve), dict(reset)],
                                 "otherwise": [dict(fallback)]}]}
        added = False
        for trigger in triggers:
            if any(item.get("effect") == "额外出手" and item.get("kind") == "连携"
                   for item in trigger.get("do") or ()):
                trigger["do"].append(dict(effect))
                added = True
        if added:
            return ("额外获得[回气储备]按 40% 概率结算、未获得时下次必得（计数器保底）；"
                    "概率结果不对照战报（重放沿用引擎随机数，可能与战报差 1 次[回气储备]）；待验证")
    return None


def _normalize_clause(clause, source):
    """去掉契约精灵由引擎处理的召唤动作，保留携带契约精灵条件与后续效果。"""
    if source != "legend":
        return clause
    match = re.match(r"^若携带契约精灵，则在进入战斗时召唤契约精灵，并(.+)$", clause.strip())
    if match is None:
        return clause
    return "进入战斗时，若携带契约精灵，则" + match.group(1)


def translate_partial(clause, source, plugin_id, origin=None, *, skill_id=None, multiplier=None):
    """能翻译的片段与宾语组成插件，不认识的留下：返回 (插件或 None, [未翻译的片段原文])。

    片段（逗号分隔）或并列宾语（与、和）不认识时单独留下，其余照常翻译；
    时机、整体条件或次数限制不明确时整条不翻译，返回 (None, [原文])。
    multiplier 是所属技能的攻击倍率，供「强化至造成N%攻击伤害」计算差值。
    """
    global _CURRENT_MULTIPLIER
    previous_multiplier = _CURRENT_MULTIPLIER
    _CURRENT_MULTIPLIER = float(multiplier or 0.0)
    del _CONDITION_NOTES[:]
    del _NOT_MORPHED_BLOCKS[:]
    try:
        plugin, rest = _translate_partial(clause, source, plugin_id, origin, skill_id=skill_id)
        if plugin is not None and _CONDITION_NOTES:
            plugin["note"] += "；条件「%s」未建模，按无条件成立处理（待验证）" % "且".join(
                dict.fromkeys(_CONDITION_NOTES))
        return plugin, rest
    finally:
        _CURRENT_MULTIPLIER = previous_multiplier


# 当前正在翻译的插件上「未建模条件」的说明（condition.allow_unknown 收集后由 translate_partial 写进 note）
_CONDITION_NOTES = []
# 当前正在翻译的句子里「无法被变身精灵使用」的出现（_annotations 收集，_translate 收尾时
# 给整句所有触发器加 owner.morphed=false；F 系列 S2，2026-10-21）
_NOT_MORPHED_BLOCKS = []
# 允许「条件未建模、只翻动作」的条件原文（第 2 批 C2；其余未知条件仍然整条不翻译）
_UNMODELED_CONDITION_ATOMS = (r"^所在横排双方使用的所有精灵属性种类大于等于\d+种$",)


def _parallel_entry_note(text):
    """「[A]（说明A）<分隔>[B]（说明B）」→ (A 的 token, 说明A, B 的 token, 说明B) 或 None。

    在括号外找分隔符「」和「、」；第二项的说明一直取到最外层括号结束（说明里可能还带嵌套括号，
    也可能整份说明本身写成两层括号）。
    """
    split = _find_top_separator(text, "和")
    if split is None:
        split = _find_top_separator(text, "、")
    if split is None:
        return None
    left, right = text[:split].strip(), text[split + 1:].strip()
    left_match = re.match(r"^(?P<token>\[[^\]]+\])(?P<note>（.*）)?$", left, re.S)
    right_match = re.match(r"^(?P<token>\[[^\]]+\])(?P<note>（.*）)?$", right, re.S)
    if left_match is None or right_match is None:
        return None
    left_note = (left_match.group("note") or "（）")[1:-1].strip()
    right_note = (right_match.group("note") or "（）")[1:-1].strip()
    while right_note.startswith("（") and right_note.endswith("）"):
        right_note = right_note[1:-1].strip()
    return left_match.group("token"), left_note, right_match.group("token"), right_note


def _entry_effect_with_note(token, note, selector="自身"):
    """「[X]（说明）」→ 加状态积木：说明取持续时间、抵抗之力与次数限制。

    [X] 不在子句状态表里时，按同一套写法生成状态积木（对齐 assemble.make_status_effect 的口径）。
    """
    try:
        effect = _entry_token_effect(token, selector)
    except _Reject:
        match = _ENTRY.match(token)
        if match is None:
            raise
        charges = int(match.group(1)) if match.group(1) else None
        name, arg = match.group(3), match.group(4)
        full = name if arg is None else "%s·%s" % (name, arg)
        if arg is not None and name not in _STATUSES and full in _STATUSES:
            name, arg = full, None
        effect = {"effect": "加状态", "name": name, "tags": ["灵初", "正面"], "max_stacks": 1}
        if arg is not None:
            value = parse_param(arg)
            if value is None:
                raise _Reject(token)
            effect["params"] = {"value": value * PARAM_SCALE.get(name, 1)}
        elif charges is not None:
            effect["charges"] = charges
    for kind, value in _annotations(note):
        if kind == "duration":
            # `value` 是 ({"unit", "left"}, side)：原文「持续N个己阵/敌阵完整回合」的计数方要按
            # 发放对象的阵营换算（与常规路径共用 _resolve_duration_side，E3 修复）。
            effect["duration"] = _resolve_duration_side(value[0], value[1], selector)
        elif kind == "cost":
            effect["cost"] = value
        elif kind == "limit":
            effect["charges"] = value["per_battle"]
            effect.pop("duration", None)
        else:
            raise _Reject(note)
    return effect


def _merge_conditional_extra(plugin, leftovers):
    """把「若<条件>」+「则额外获得<状态>（说明）」两条未翻译片段并回同一时机的触发器。

    只认这两条片段、且额外动作自己不带次数限制与另一个对象；认不出时原样返回，不吞掉未翻译内容。
    「额外」承接同句前半段的时机（如熊猫 6621 的「前6个己阵完整回合结束后，…，若自身满血，则额外获得…」）。
    """
    if plugin is None or len(leftovers or ()) != 2 or not plugin.get("triggers"):
        return leftovers
    extra_if = re.match(r"^若(?P<condition>.+)$", leftovers[0].strip())
    extra_gain = re.match(r"^则额外获得(?P<obj>.+)$", leftovers[1].strip())
    if extra_if is None or extra_gain is None:
        return leftovers
    template = plugin["triggers"][-1]
    try:
        true_if, _false_if = _conditional_conditions(extra_if.group("condition"))
        selector, effects, limits, _alive = _segment("获得" + extra_gain.group("obj"),
                                                     template["when"])
    except _Reject:
        return leftovers
    if not true_if or not effects or limits:
        return leftovers
    trigger = {"when": template["when"], "if": dict(template.get("if") or {}, **true_if),
               "target": selector, "do": effects}
    if template.get("filter"):
        trigger["filter"] = dict(template["filter"])
    if template.get("limit"):
        trigger["limit"] = dict(template["limit"])
    plugin["triggers"].append(trigger)
    plugin["note"] += "；「若%s，则额外获得」承接同一时机单独结算" % extra_if.group("condition")
    return []


def _is_note(text):
    """一段括号说明是否是可识别的说明（用于判断该括号属于哪一个动作）。"""
    try:
        _annotations(text)
        return True
    except _Reject:
        return False


def _translate_partial(clause, source, plugin_id, origin=None, *, skill_id=None):
    original_clause = clause
    clause = _normalize_clause(clause, source)
    # 「…，然后令…」「…，若…，则…」：条件或追加动作跟在收尾片段之后时，先把它并进同一句再拆
    condition_split = _find_top_separator(clause, "，")
    while condition_split is not None:
        tail = clause[condition_split + 1:]
        if not re.match(r"^若[^，；]*则", tail):
            condition_split = clause.find("，", condition_split + 1)
            if condition_split < 0:
                condition_split = None
            continue
        inner = re.search(r"则", tail)
        clause = clause[:condition_split + 1] + tail[:inner.start()] + "，" + tail[inner.start():]
        break
    # 「出手后，获得[免疫]（持续1次受击，可触发3次）,并令…」（梵天 7185 超杀）这类写法：
    # 说明写在正文中间、后面还接着并列动作时，把这份说明并到后续片段上再按常规流程拆句
    if "，" in clause:
        head, _sep, body = clause.partition("，")
        body_flat, note = _split_middle_note(body)
        if note is not None and body_flat != body and note:
            # 说明紧跟在正文第一个动作后面时（以「（」开头），把「（可触发N次）」并入该动作再拆句
            if body.startswith("（") and re.search(r"(?:可触发|仅触发)\d+次", note):
                action, _comma, rest = body_flat.partition("，")
                limits = "，".join(re.findall(r"（(?:可触发|仅触发)\d+次）", note))
                body = ("%s（%s），%s" % (action, limits.strip("（）") or note, rest) if rest
                        else "%s（%s）" % (action, limits.strip("（）") or note))
                clause = head + "，" + body
            else:
                # 说明写在头部动作后面时（「出手后，获得[X]（…），并令…」），把说明挂回该动作
                head_flat, head_note = _split_middle_note(head)
                if head_note is None or head_flat == head:
                    # 头部只有时机（出手前/出手后…），说明属于后面的正文动作：保持不变
                    pass
                elif re.match(r"^(?:并)?令", body_flat.strip()) and _is_note(head_note):
                    clause = "%s（%s），%s" % (head_flat, head_note, body_flat.strip())
                else:
                    # 说明跟在带「N次」的宾语后面、后面还有并列动作时，把它并进后面的片段再拆句
                    tail = re.split(r"，(?=并)", body, maxsplit=1)
                    if len(tail) == 2 and re.search(r"(?:可触发|仅触发)\d+次", note):
                        # tail[0] 里还留着这份说明，拼回去时要去掉，避免重复一层括号
                        clause = "%s，%s（%s），%s" % (head, tail[0].replace("（%s）" % note, ""),
                                                     note, tail[1])    # 「令敌阵与自身站位相同的精灵获得[A]（说明A）、[B]（说明B）」（嬴政 6692 天命）：
    # 两项说明各自归属，按同一个时机与对象生成触发器
    if "、" in clause or "和" in clause:
        subject, sep, objects = clause.rpartition("获得")
        parallel = _parallel_entry_note(objects) if sep else None
        if parallel is not None:
            left_token, left_note, right_token, right_note = parallel
            # 「（需消耗目标N点[强化之力]，否则失效）」这类整条动作共用的付费说明由专门句式处理，
            # 不走「各自带说明」的并列路径；两项都没有说明时也交回通用流程
            if "否则失效" in clause or not (left_note or right_note):
                parallel = None
        if parallel is not None:
            prefix = subject.rpartition("令")[2] if "令" in subject else ""
            try:
                # 说明里的「持续N个己阵/敌阵完整回合」按**发放对象**（prefix）的阵营换算
                # （E3：并列宾语各自的括号说明也要走 _resolve_duration_side）
                left_effect = _entry_effect_with_note(left_token, left_note, prefix or "自身")
                right_effect = _entry_effect_with_note(right_token, right_note, prefix or "自身")
            except _Reject:
                left_effect = right_effect = None
            timing = "开战" if clause.startswith("进入战斗时") else "出手结算后"
            # E2：并列宾语快路径必须保留外层已解析的前置条件（「若自身拥有[竞技专精]状态，则…」），
            # 再按技能类别补 actor.is_owner / skill.kind。快路径在 _translate_partial 里位于
            # 「若…，则…」条件句之前，cond 一定是 _translate_raw 解析出来的空字典，这里显式从
            # clause 的条件头补回，保证与常规路径同一份条件口径。
            trigger_cond = {}
            conditional = re.match(r"^[^，]*(?:，[^，若]*)?，若(?P<condition>.+?)，则", clause)
            if conditional is not None:
                condition_text = conditional.group("condition").strip()
                true_if, _false_if = _conditional_conditions(condition_text)
                trigger_cond.update(true_if)
            elif _strip_parentheticals(clause).find("若") >= 0:
                # 句子里出现「若」却认不出完整的「若<条件>，则」：条件归属无法确定，
                # 宁可整条不翻译，也不能把条件丢掉当成无条件成立（E2 的反向保护）。
                raise _Reject("并列宾语的整句条件无法确定")
            if source in ("normal", "ultimate"):
                trigger_cond["actor.is_owner"] = True
                trigger_cond["skill.kind"] = source
            if left_effect is not None and right_effect is not None and prefix:
                plugin = _batch1_plugin(
                    clause, plugin_id, origin, source,
                    "并列宾语各自带说明：前一项的括号只修饰前一项、后一项的括号只修饰后一项；待验证",
                    [{"when": timing, "if": dict(trigger_cond), "target": prefix,
                      "do": [left_effect, right_effect]}])
                plugin["source"]["text"] = original_clause
                return plugin, []
    leftovers = []
    matched, plugin = _translate_probability_instant(
        clause, source, plugin_id, origin, skill_id, leftovers)
    if matched:
        if plugin is not None:
            plugin["source"]["text"] = original_clause
        return (plugin, leftovers) if plugin is not None else (None, [original_clause])
    # 伤害句末尾括号里的倍率强化（以世 6996）：「攻击…造成400%攻击伤害（若…则强化至造成600%攻击伤害）」
    boost = _split_paren_boost(_normalize_clause(clause, source)) \
        if 0 < _CURRENT_MULTIPLIER and clause.count("强化至") == 1 else None
    if boost is not None:
        body, condition, rate = boost
        try:
            plugin = _boost_plugin(condition, rate, source, skill_id, plugin_id, clause, origin)
        except _Reject:
            return None, [original_clause]
        # 括号外的正文（伤害句本身）不计入未建模清单：倍率已由强化积木改写
        plugin["source"]["text"] = original_clause
        plugin["note"] += "；伤害句正文的倍率按强化后的值计算"
        return plugin, []
    if _WHOLE_CONDITIONS.search(_strip_parentheticals(clause)):
        leftovers = []
        try:
            plugin = _translate(clause, source, plugin_id, origin, skill_id, leftovers)
        except _Reject:
            return None, [original_clause]
        if "上述所有效果" in clause and leftovers and not any(
                trigger.get("limit") for trigger in plugin.get("triggers", ())):
            return None, [original_clause]
        leftovers = _merge_conditional_extra(plugin, leftovers)
        # 剩下的片段里还有修饰其他片段的整体条件（概率、每…、根据…、直到…、期间…）时，
        # 已翻译的部分可能也受它约束，整条放弃；只有独立的「若…则…」分支可以单独留下。
        if any(_SCOPED_CONDITIONS.search(_strip_parentheticals(x))
               and not _OPTIONAL_TEAM_DODGE.match(_strip_parentheticals(x).strip()) for x in leftovers):
            return None, [original_clause]
        if leftovers:
            plugin["note"] += "；部分翻译，未翻译：%s" % "；".join(leftovers)
        plugin["source"]["text"] = original_clause
        return plugin, leftovers
    leftovers = []
    try:
        plugin = _translate(clause, source, plugin_id, origin, skill_id, leftovers)
    except _Reject:
        return None, [original_clause]
    if "上述所有效果" in clause and leftovers and not any(
            trigger.get("limit") for trigger in plugin.get("triggers", ())):
        return None, [original_clause]
    leftovers = _merge_conditional_extra(plugin, leftovers)
    if any(_LIMIT_TEXT.search(x) for x in leftovers) and not any(
            trigger.get("limit") for trigger in plugin.get("triggers", ())):
        # 未翻译项自己的次数说明无法限制其他已翻译动作；有已解析限制的片段各自计数。
        first_known = None
        for match in re.finditer(r"\[([^\]·]+)(?:·([^\]]+))?\]", clause):
            name = match.group(1)
            if name in _STATUSES or name in _EXTRA or name == "格挡之力":
                first_known = match.start() if first_known is None else min(first_known, match.start())
        limit_match = _LIMIT_TEXT.search(clause)
        if first_known is None or (limit_match is not None and limit_match.start() > first_known):
            return None, [original_clause]
    if leftovers:
        plugin["note"] += "；部分翻译，未翻译：%s" % "；".join(leftovers)
    plugin["source"]["text"] = original_clause
    return plugin, leftovers


def translate(clause, source, plugin_id, origin=None, *, skill_id=None, multiplier=None):
    """一条子句（不带「普攻：」等前缀）→ 插件 dict，翻译不了返回 None。

    source：normal / ultimate / legend，普攻与超杀的「出手前/出手后」只在对应技能出手时触发。
    skill_id：技能簿技能只按技能 ID 翻译出手时机，其他时机不翻译。
    multiplier：所属技能的攻击倍率（「强化至造成N%攻击伤害」用）。
    """
    global _CURRENT_MULTIPLIER
    previous_multiplier = _CURRENT_MULTIPLIER
    _CURRENT_MULTIPLIER = float(multiplier or 0.0)
    del _NOT_MORPHED_BLOCKS[:]
    try:
        return _translate_full(clause, source, plugin_id, origin, skill_id=skill_id)
    finally:
        _CURRENT_MULTIPLIER = previous_multiplier


def _translate_full(clause, source, plugin_id, origin=None, *, skill_id=None):
    original_clause = clause
    clause = _normalize_clause(clause, source)
    matched, plugin = _translate_probability_instant(clause, source, plugin_id, origin, skill_id)
    if matched:
        if plugin is not None:
            plugin["source"]["text"] = original_clause
        return plugin
    try:
        plugin = _translate(clause, source, plugin_id, origin, skill_id)
    except _Reject:
        return None
    plugin["source"]["text"] = original_clause
    return plugin


def _translate_action_tier(clause, source, plugin_id, origin, leftovers):
    """翻译一个带表头上下文的出手次数或计数分档（表头后可跟多行档位）。"""
    match = re.match(
        r"^(?P<timing>出手前|出手后)，(?:(?P<condition>若.+?，则))?"
        r"根据当前大回合(?P<count>释放超杀|出手)的次数获得额外效果：\s*\n(?P<lines>.+)$",
        clause.strip(), re.S)
    layer = None
    if match is None:
        match = re.match(
            r"^(?P<timing>出手前|出手后)，根据\[(?P<layer>[^\]]+)\]的层数获得额外效果："
            r"\s*\n(?P<lines>.+)$", clause.strip(), re.S)
        if match is None:
            return None
        layer = match.group("layer")
    timing = "出手结算后" if match.group("timing") == "出手后" else "出手前"
    kind = match.groupdict().get("count")
    condition = match.groupdict().get("condition")
    shared_if = {}
    if condition:
        true_if, _ = _conditional_conditions(condition[1:-2].strip())
        shared_if.update(true_if)
    triggers = []
    lines = [line.strip() for line in match.group("lines").splitlines() if line.strip()]
    for line in lines:
        # 「第N次：…」「第N次及以上：…」「N层以上：…」；末尾的冒号（含全角）不属于动作
        exact = re.match(r"^第(\d+)次[：:](.+)$", line)
        threshold = re.match(r"^第(\d+)次及(?:以上|以后)[：:](.+)$", line)
        stack_threshold = re.match(r"^(\d+)层以上[：:](.+)$", line)
        if exact is not None and kind == "释放超杀":
            n, action = int(exact.group(1)), exact.group(2).strip()
            count_if = {"owner.actions_round_eq": {"eq": n, "skill_kind": "ultimate"}}
        elif exact is not None and kind == "出手":
            n, action = int(exact.group(1)), exact.group(2).strip()
            count_if = {"owner.actions_round_eq": n}
        elif threshold is not None and kind is not None:
            n, action = int(threshold.group(1)), threshold.group(2).strip()
            count_if = {"owner.actions_round_gte": {"gte": n, "skill_kind":
                                                    "ultimate" if kind == "释放超杀" else "all"}}
        elif exact is not None:
            n, action = int(exact.group(1)), exact.group(2).strip()
            count_if = {"owner.actions_round_eq": n}
        elif threshold is not None:
            n, action = int(threshold.group(1)), threshold.group(2).strip()
            count_if = {"owner.actions_round_gte": {"gte": n, "skill_kind": "all"}}
        elif stack_threshold is not None and layer is not None:
            n, action = int(stack_threshold.group(1)), stack_threshold.group(2).strip()
            if layer in _STATUSES:
                count_if = {"owner.status_stacks_gte": {"name": layer, "stacks": n}}
            else:
                count_if = {"owner.counter_gte": {"name": layer, "value": n}}
        else:
            return None                          # 有认不出的档位行：整段交给部分翻译
        line_timing = timing
        action = action.rstrip("：:")
        explicit_timing = re.match(r"^出手(前|后)，(.+)$", action)
        if explicit_timing:
            line_timing = "出手结算后" if explicit_timing.group(1) == "后" else "出手前"
            action = explicit_timing.group(2).strip()
        cond = {"actor.is_owner": True}
        cond.update(count_if)
        cond.update(shared_if)
        if kind in ("释放超杀", "出手") and source in ("normal", "ultimate"):
            cond["skill.kind"] = source
        try:
            selector, effects, limits, _alive = _segment(action, line_timing, leftovers)
        except _Reject:
            if leftovers is not None:
                leftovers.append(action)
                return None
            raise
        if not effects:
            if leftovers is not None:
                leftovers.append(action)
                return None
            raise _Reject("分档中没有可翻译的动作")
        unique_limits = []
        for item in limits:
            if item not in unique_limits:
                unique_limits.append(item)
        if len(unique_limits) > 1 or (unique_limits and not isinstance(unique_limits[0], dict)):
            raise _Reject("分档触发限制不一致")
        trigger = _trigger_target(line_timing, cond, selector, effects)
        if unique_limits:
            trigger["limit"] = unique_limits[0]
        triggers.append(trigger)
    if not triggers:
        return None
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": "按本大回合出手次数或持有者计数判断分档效果；各档原文用分号隔开，"
                    "其后带自己时机头的分句按独立子句处理（另一种读法是它属于上一档，待验证）",
            "triggers": triggers}


def _translate_raw_c2(text, source, plugin_id, origin, skill_id, leftovers=None):
    """第 2 批 C2 里需要整句形状的特殊写法；认不出时返回 None，交回通用流程。"""
    # 「进入战斗时，若己阵首位极限战斗力 > 敌阵首位，则…200 档降级…，否则…100 档改气势…」：
    # 100 档的 `改气势 + cost` 方向相反、不可建模，因此只取 200 档动作；首位战力比较条件目前
    # 没有通用条件键，按既有「条件未建模、只翻动作」口径在 note 明示。不按技能号特判：
    # 所有同形文本共用这条规则。
    first_power = re.match(
        r"^进入战斗时，若己阵使用的首位精灵的极限战斗力大于敌阵使用的首位精灵，则"
        r"(?P<then>.+?)，否则(?P<else>.+)$", text, re.S)
    if first_power is not None:
        else_action = first_power.group("else").strip()
        unmodeled_else = re.match(
            r"^令敌阵首位精灵降低气势100点（消耗\d+点\[抵抗之力\]，效果降低时失效）$",
            else_action)
        if unmodeled_else is not None:
            try:
                selector, effects, limits, _alive = _segment(first_power.group("then").strip(), "开战")
            except _Reject:
                return None
            if effects and not limits:
                return _batch1_plugin(
                    text, plugin_id, origin, source,
                    "首位极限战斗力比较条件未建模，按无条件成立处理（待验证）；"
                    "100 档「降低气势100点 + 抵抗之力」不可建模，不生成 cost/fallback",
                    [{"when": "开战", "target": selector, "do": effects}])
            return None
    # 「…，令自身下1次受到攻击后令目标受到自身N%双攻最大值的毁灭伤害」（末炎 7136 超杀）：
    # 整句里前一段是「令目标受到…」的直接毁灭伤害，后一段是延迟触发，拆成两条
    delayed = re.search(r"，(?=令自身下1次受到攻击后令目标受到自身(\d+(?:\.\d+)?)%双攻最大值的毁灭伤害$)",
                        text)
    if delayed is not None:
        head = _translate_raw(text[:delayed.start()], source, plugin_id, origin, skill_id)
        tail = _translate_raw(text[delayed.end():], source, plugin_id, origin, skill_id)
        if head is not None and tail is not None:
            head["triggers"].extend(tail["triggers"])
            head["note"] += "；「，令自身下1次受到攻击后…」另起一条待发标记与受击后触发器"
            return head
    # 「获得2次[X]（共享触发次数）」：多次获得的词条共用一个次数池（末炎 7136 天命）
    shared = re.match(r"^获得(?P<count>\d+)次(?P<gain>\[[^\]]+\])（共享触发次数）$", text)
    if shared is not None:
        effect = _entry_token_effect(shared.group("gain"))
        effect["charges"] = int(shared.group("count"))
        effect["shared"] = int(shared.group("count"))
        condition = {"actor.is_owner": True}
        if source in ("normal", "ultimate"):
            condition["skill.kind"] = source
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "多次获得共用一个次数池（原句「共享触发次数」），任一持有者触发时扣整个池 1 次；待验证",
            [{"when": "开战" if source == "legend" else "出手结算后", "if": condition,
              "target": "自身", "do": [effect]}])
    # 「令自身与自身的契约精灵获得2次[X]（共享触发次数）」（末炎 7136 天命）：
    # 对象是持有者与它的契约/召唤单位，「共享触发次数」给出共用的次数池
    contract_share = re.match(
        r"^进入战斗时，(?P<subject>自身与自身的契约精灵|自身的契约精灵)获得(?P<count>\d+)次"
        r"(?P<gain>\[[^\]]+\])（共享触发次数）$", text)
    if contract_share is not None:
        effect = _entry_token_effect(contract_share.group("gain"))
        effect["charges"] = int(contract_share.group("count"))
        effect["shared"] = int(contract_share.group("count"))
        selector = ("自身及契约精灵" if contract_share.group("subject") == "自身与自身的契约精灵"
                    else "自身契约精灵")
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "开战时给持有者与其契约/召唤单位各挂 %s 次，「共享触发次数」= 这些份共用一个次数池"
            "（任一持有者触发时扣整个池 1 次）；待验证" % contract_share.group("count"),
            [{"when": "开战", "target": selector, "do": [effect]}])
    # 「若己阵使用了灵初王者龙炎，则令双方获得[女仆助力·茜茜]（持续1个大回合）」（茜茜 7156 天命）
    use_ally = _USE_ALLY_CLAUSE.match(text)
    if use_ally is not None:
        races = _spirit_races(use_ally.group("name"))
        gain = _split_middle_note(use_ally.group("gain"))
        effect = _entry_token_effect(_strip_parentheticals(gain[0]).strip())
        # 「令双方获得」的对象是「持有者本人 + 条件里点名的那只」（各一份）：
        # 主语名认得出就按本体常量，否则（「双方」）按正在装配的这只精灵
        subject = re.search(r"令(?P<who>[^，。]*?)获得", text)
        owner_races = _spirit_races(subject.group("who")) if subject is not None else None
        if not owner_races:
            owner_races = _race_of_plugin(origin) or _race_of_plugin(plugin_id)
        if races is not None and effect is not None:
            notes = _annotations(gain[1]) if gain[1] is not None else []
            for kind, value in notes:
                if kind == "duration":
                    effect["duration"] = value[0]
                elif kind != "permanent":
                    raise _Reject("双方获得的说明")
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "己阵上阵单位里有本体 %s 时，持有者与它各得一份（王者那份只是标记，效果只挂在原句主语那份上）；待验证"
                % "、".join(str(r) for r in races),
                [{"when": "开战", "if": {"team.has_other_race": list(races)},
                  "target": "双方全体",
                  "filter": {"race_in": sorted(set(races) | set(owner_races or ()))},
                  "do": [effect]}])
    # 「…，若契约精灵是灵初奇迹五王，则额外令其获得1次[回气储备]（需消耗目标220点[强化之力]，否则失效）」
    contract_boost = re.search(r"，若契约精灵是(?P<name>[^，]+)，则额外令其(?P<action>.+)$", text, re.S)
    if contract_boost is not None:
        races = _spirit_races(contract_boost.group("name"))
        action = contract_boost.group("action")
        subject_phrase = text[:contract_boost.start()].split("，")[0].rstrip("，")
        if races is not None:
            # 「令自身的契约精灵获得[连携]，若契约精灵是灵初奇迹五王，则额外令其获得1次[回气储备]（…）」：
            # 前半句「获得[连携]」无条件，后半句额外项只在契约本体命中时结算（两条触发器）
            head, sep, first_object = subject_phrase.rpartition("获得")
            head = head if sep else subject_phrase
            action_head, action_sep, action_object = action.rpartition("获得")
            del action_head
            first_object, action_object = first_object.strip(), action_object.strip()
            try:
                _selector, base_effects, base_limits, _alive = _segment(
                    head + "获得" + first_object, "出手结算后") if sep and first_object else (None, None, None, None)
                _selector, extra_effects, extra_limits, _alive = _segment(
                    head + "获得" + action_object, "出手结算后") if action_sep and action_object else (
                        None, None, None, None)
            except _Reject:
                base_effects = extra_effects = None
            if base_effects and extra_effects:
                condition = {"actor.is_owner": True}
                if source in ("normal", "ultimate"):
                    condition["skill.kind"] = source
                # 前半句「令自身的契约精灵获得[连携]」无条件；后半句「若契约精灵是…则额外…」才要契约本体条件
                triggers = [
                    {"when": "出手结算后", "if": dict(condition), "target": "自身契约精灵",
                     "do": base_effects},
                    {"when": "出手结算后",
                     "if": dict(condition, **{"owner.contract_race_in": list(races)}),
                     "target": "自身契约精灵", "do": extra_effects}]
                for trigger, limits in zip(triggers, (base_limits, extra_limits)):
                    if limits:
                        trigger["limit"] = dict((k, v) for k, v in limits[0].items() if k != "whole")
                return _batch1_plugin(
                    text, plugin_id, origin, source,
                    "契约精灵无条件获得前半句的效果；契约单位本体是 %s（灵初奇迹五王）时再额外结算「%s」"
                    "（「需消耗目标220点[强化之力]，否则失效」按目标自己的强化之力判定）；待验证"
                    % ("、".join(str(r) for r in races), action),
                    triggers)
    # 「若双方阵型同横排使用的精灵神属性种类大于等于5种，则额外获得3次[天虹幻渊]」（神龙 7261 天命）
    extra_kinds = re.match(
        r"^若双方阵型同横排使用的精灵神属性种类大于等于(\d+)种，则额外获得(?P<count>\d+)次"
        r"(?P<gain>\[[^\]]+\])$", text)
    if extra_kinds is not None:
        effect = _entry_token_effect(extra_kinds.group("gain"))
        effect["charges"] = int(extra_kinds.group("count"))
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "与同句前半段的「前3个大回合开始时」共用触发时机：该大回合满足神属性种类条件时额外挂 %s 次；待验证"
            % extra_kinds.group("count"),
            [{"when": "大回合开始", "if": {"round.lte": 3,
                                           "both_sides.row_god_element_kinds_gte": int(extra_kinds.group(1))},
              "target": "自身", "do": [effect]}])
    # 「若自身携带契约精灵，则在首个大回合开始时获得[奇迹天穹]」（蜜蕊可 7274/7282 天命）
    contract_open = re.match(
        r"^若(?:自身)?携带契约精灵，则在(首个|前(\d+)个)大回合开始时获得(?P<gain>\[[^\]]+\])$", text)
    if contract_open is not None:
        effect = _entry_token_effect(contract_open.group("gain"))
        limit = 1 if contract_open.group(1) == "首个" else int(contract_open.group(2))
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "持有契约精灵时，第 1%s 个大回合开始各获得一次（共 %d 份）；待验证"
            % ("／前 %d" % limit if limit > 1 else "", limit),
            [{"when": "大回合开始", "if": {"round.lte": limit, "owner.has_contract": True},
              "target": "自身", "do": [effect]}])
    # 「进入战斗时，获得[固伤提升·8000]（攻击后，移除[固伤提升·2000]）」（斗战胜佛 7537 天命）
    decay = re.match(r"^进入战斗时，获得(?P<gain>\[[^\]]+\])（攻击后，移除"
                     r"\[(?P<name>[^\]·]+)·(?P<step>\d+)\]）$", text)
    if decay is not None:
        effect = _entry_token_effect(decay.group("gain"))
        effect["permanent"] = True
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "开战发放一份；持有者每次攻击结算后把数值按 %s 递减，降到 0 时整份移除；待验证" % decay.group("step"),
            [{"when": "开战", "target": "自身", "do": [effect]},
             {"when": "受击后", "if": {"actor.is_owner": True, "owner.status": decay.group("name")},
              "target": "自身", "do": [
                  {"effect": "按攻击递减", "name": decay.group("name"),
                   "value": int(decay.group("step"))}]}])
    # 「己阵完整回合结束时，获得暴击率提升5%（持续1次完整出手；可叠加，至多提升100%）」（死令 7569 天命）
    crit_gain = re.match(r"^己阵完整回合结束时，获得暴击率提升(\d+(?:\.\d+)?)%"
                         r"（持续(\d+)次完整出手；可叠加，至多提升(\d+(?:\.\d+)?)%）$", text)
    if crit_gain is not None:
        each = float(crit_gain.group(1)) / 100
        cap = float(crit_gain.group(3)) / 100
        limit = int(round(cap / each))
        counter = "死令暴击累加"
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "每个己阵完整回合结束时计数 +1（上限 %d 份）；此时先移除旧的那份[暴击率提升]、"
            "再按计数 × %s%% 重新发放（持续 1 次完整出手，所以只按当前累计值生效）；"
            "持有者每次完整出手结算后（带着这份暴击率提升出手）移除它并把计数清零，之后的己阵完整回合结束再从 0 累加；待验证"
            % (limit, crit_gain.group(1)),
            [{"when": "完整回合结束后", "if": {"event.side": "己阵", "owner.alive": True},
              "target": "自身", "do": [{"effect": "移除状态", "name": "暴击率提升"}]},
             {"when": "完整回合结束后", "if": {"event.side": "己阵", "owner.alive": True},
              "target": "自身", "do": [{"effect": "改计数", "name": counter, "value": 1,
                                        "cap": limit}]},
             {"when": "完整回合结束后", "if": {"event.side": "己阵", "owner.alive": True,
                                               "owner.counter_gte": {"name": counter, "value": 1}},
              "target": "自身", "do": [
                  {"effect": "按计数改状态", "name": "暴击率提升", "counter": counter,
                   "factor": each, "tags": ["灵初", "正面"], "max_stacks": 1,
                   "duration": {"unit": "出手", "left": 1}, "param_key": "value"}]},
             {"when": "出手结算后", "if": {"actor.is_owner": True},
              "target": "自身", "do": [{"effect": "改计数", "name": counter, "value": 0, "set": True},
                                       {"effect": "移除状态", "name": "暴击率提升"}]}])
    # 「出手后，若自身拥有[竞技专精]状态，则第2、4个己阵完整回合结束后，令自身获得1次[连携]」（命运之轮 7529 超杀）
    turn_pair = re.match(r"^(?:出手后，)?若自身拥有\[(?P<status>[^\]]+)\]状态，则第(?P<first>\d+)、"
                         r"(?P<second>\d+)个己阵完整回合结束后，令自身获得(?P<gain>\d+次\[[^\]]+\])$", text)
    if turn_pair is not None:
        effect = _extra_action_token(turn_pair.group("gain"))
        turns = sorted({int(turn_pair.group("first")), int(turn_pair.group("second"))})
        timer = "命运轮转·计时"
        # 每次超杀各挂一份独立计时（·计时 状态每份分存）：获得它的这个己阵完整回合算第 1 个，
        # 之后每个己阵完整回合结束时由「独立计时触发」逐份倒计时，经过第 2、4 个时各给 1 次[连携]
        triggers = [
            {"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate",
                                          "owner.status": turn_pair.group("status")},
             "target": "自身", "do": [{"effect": "加状态", "name": timer, "tags": ["灵初", "正面"],
                                       "stacks": 1, "params": {"独立计时的完整回合数": turns[-1]}}]},
            {"when": "完整回合结束后",
             "if": {"event.side": "己阵", "owner.alive": True, "owner.status": timer},
             "target": "自身", "do": [
                 {"effect": "独立计时触发", "name": timer, "turns": turns[-1], "fire_at": turns,
                  "effects": [dict(effect)]}]}]
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "每次超杀（持有该状态）各挂一份独立计时；获得它的己阵完整回合算第 1 个，之后每个己阵完整回合结束时"
            "逐份倒计时，经过第 %s 个己阵完整回合结束时各给 1 次[连携]（多次超杀各自独立）；待验证"
            % "、".join(str(x) for x in turns), triggers)
    # 「进入战斗时，若自身拥有[竞技专精]状态，则获得[命运之轮]」（命运之轮 7529 天命）
    arena_gain = re.match(r"^进入战斗时，若自身拥有\[(?P<status>[^\]]+)\]状态，则获得"
                          r"(?P<gain>\[[^\]]+\])$", text, re.S)
    if arena_gain is not None:
        effect = _entry_token_effect(arena_gain.group("gain"))
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "开战时只有已持有该状态（scene.pvp 的[竞技模式]发放）才获得；待验证",
            [{"when": "开战", "if": {"owner.status": arena_gain.group("status")},
              "target": "自身", "do": [effect]}])
    # 「出手后，获得[免疫]（持续1次受击，可触发3次）,并令目标所在横排站位最后的精灵下次出手前获得[暴击乏力·100%]」
    immune_debuff = re.match(
        r"^出手后，(?:获得(?P<immunity>\[[^\]]+\])（(?P<immune_note>[^（）]*)）,?并令"
        r"(?P<subject>[^（）]+?)(?P<gain>\[[^\]]+\]))$", text)
    if immune_debuff is not None and immune_debuff.group("immunity") == "[免疫]":
        notes = _annotations(immune_debuff.group("immune_note"))
        effect = _entry_token_effect(immune_debuff.group("immunity"))
        for kind, value in notes:
            if kind == "duration":
                effect["duration"] = value[0]
            elif kind == "limit":
                effect["charges"] = value["per_battle"]
                effect.pop("duration", None)
            else:
                raise _Reject("免疫的说明")
        subject_selector = "行动者同横排末位"
        if "目标所在横排站位最后" not in immune_debuff.group("subject"):
            raise _Reject(immune_debuff.group("subject"))
        debuff = _entry_token_effect(immune_debuff.group("gain"))
        debuff["duration"] = {"unit": "出手", "left": 1}
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "两段并列：自身获得可触发 %d 次的[免疫]（持续 1 次受击）；受击目标所在横排站位最末的存活精灵"
            "下次出手前获得该状态（该状态的降暴击由其词条在出手前结算，持续 1 次完整出手）；待验证"
            % effect.get("charges", 1),
            [{"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": "自身", "do": [effect]},
             {"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": subject_selector, "do": [debuff]}])
    # 「第3次攻击后，令目标获得[X]（…）」（斗战胜佛 7537 天命）：动作自带目标，按受击段逐个计数；
    # 说明可能被 _split_middle_note 摘到句尾，这里两处都试
    nth_attack = re.match(r"^第(\d+)次攻击后，(?P<action>.+)$", text, re.S)
    if nth_attack is not None:
        action = nth_attack.group("action")
        effect = note = None
        with_note = re.match(r"^令(?P<subject>\S+?)获得(?P<gain>\[[^\]]+\])（(?P<note>[^（）]*)）$",
                             action)
        if with_note is not None and with_note.group("subject") in ("目标", "受击者", "攻击目标"):
            effect = _entry_token_effect(with_note.group("gain"))
            note = with_note.group("note")
        else:
            stripped, trailing = _split_middle_note(action)
            head = re.match(r"^令(?P<subject>\S+?)获得(?P<gain>\[[^\]]+\])$", stripped)
            if head is not None and trailing is not None                     and head.group("subject") in ("目标", "受击者", "攻击目标"):
                effect = _entry_token_effect(head.group("gain"))
                note = trailing
        if effect is not None:
            for kind, value in _annotations(note):
                if kind == "duration":
                    effect["duration"] = value[0]
                elif kind == "cost":
                    effect["cost"] = value
                else:
                    raise _Reject("第N次攻击后状态的说明")
            count = int(nth_attack.group(1))
            # 持有者每次攻击（按受击目标逐个）计 1 次，整场第 N 次时对本次受击目标结算一次，之后不再触发
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "持有者整场第 %d 次攻击（按受击目标逐个计数）结算后，对本次受击目标触发一次，之后不再触发；待验证"
                % count,
                [{"when": "受击后", "if": {"actor.is_owner": True}, "target": "自身", "do": [
                    {"effect": "按次数触发", "name": "第%d次攻击" % count, "count": count,
                     "max_triggers": 1, "effects": [
                         {"effect": "随机选择执行", "selector": "目标", "effects": [effect]}]}]}])
    # 「则额外获得M次[X]」：条件写在同句上一段的收尾片段（神龙 7261 天命）
    then_extra = re.match(r"^则额外获得(?P<count>\d+)次(?P<gain>\[[^\]]+\])$", text)
    if then_extra is not None:
        effect = _entry_token_effect(then_extra.group("gain"))
        effect["charges"] = int(then_extra.group("count"))
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "承接上一段的「前3个大回合开始时」与「双方阵型同横排使用的精灵神属性种类大于等于5种」条件；待验证",
            [{"when": "大回合开始",
              "if": {"round.lte": 3, "both_sides.row_god_element_kinds_gte": 5},
              "target": "自身", "do": [effect]}])
    # 「前3个大回合开始时，获得800点[格挡之力]，若双方阵型同横排使用的精灵神属性种类大于等于5种，
    # 则额外获得3次[天虹幻渊]」（神龙 7261 天命）：条件与追加动作在同一条里，先切出「，则」之后的部分
    kinds_then = re.match(
        r"^(?P<opening>前(?P<rounds>\d+)个大回合开始时，)(?P<body>.+?)，则额外获得"
        r"(?P<count>\d+)次(?P<gain>\[[^\]]+\])$", text, re.S)
    if kinds_then is not None:
        rounds = int(kinds_then.group("rounds"))
        body = kinds_then.group("body")
        # 同句里的条件写成「，若<条件>」：它约束的是追加动作，正文里先去掉
        body_base = re.split(r"，(?=若)", body)[0]
        base = _translate_raw(kinds_then.group("opening") + body_base, source, plugin_id, origin,
                              skill_id)
        if base is not None:
            effect = _entry_token_effect(kinds_then.group("gain"))
            effect["charges"] = int(kinds_then.group("count"))
            # 前半段（份数、点数）无条件发放；条件只约束「额外获得」的那一项
            base["triggers"].append(
                {"when": "大回合开始", "if": {"round.lte": rounds,
                                              "both_sides.row_god_element_kinds_gte": 5},
                 "target": "自身", "do": [effect]})
            base["note"] += "；「，则额外获得」承接同句条件：神属性种类大于等于 5 种时额外挂 %s 次[%s]" % (
                kinds_then.group("count"), kinds_then.group("gain").strip("[]"))
            return base
    # 「敌阵精灵出手后或死亡后，灵初亚咪获得1层[X]（每种神属性的精灵每个大回合可触发1次）」（亚咪 7390 天命）
    either = _EITHER_TIMING.match(text)
    if either is not None:
        layer = _LAYER_GAIN.match(either.group("action"))
        gain = _entry_token_effect(layer.group("gain")) if layer is not None else None
        if layer is not None and gain is not None \
                and "每种神属性的精灵每个大回合可触发1次" in layer.group("note"):
            name = layer.group("gain").strip("[]")
            count = int(layer.group("count"))
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "敌阵精灵出手后与敌阵精灵死亡后各得 1 层；「每种神属性的精灵每个大回合可触发1次」按 "
                "(计数名, 属性编号) 记本回合已给标记、大回合开始清空标记；层数在每个大回合开始时清空；待验证",
                [{"when": "出手结算后", "if": {"actor.side": "敌阵", "owner.alive": True},
                  "target": "自身", "do": [
                      {"effect": "每种属性本回合一次", "name": name, "element": "actor",
                       "effects": [{"effect": "改计数", "name": name, "value": count}]}]},
                 {"when": "首次死亡", "if": {"target.side": "敌阵", "owner.alive": True},
                  "target": "自身", "do": [
                      {"effect": "每种属性本回合一次", "name": name, "element": "target",
                       "effects": [{"effect": "改计数", "name": name, "value": count}]}]},
                 {"when": "大回合开始", "if": {"round.gte": 2}, "target": "自身", "do": [
                     {"effect": "清回合标记", "prefix": "已给·" + name},
                     {"effect": "改计数", "name": name, "value": 0, "set": True}]}])    # 「若敌阵的存活精灵中没有被自身克制的属性，则令自身变为克制敌阵存活精灵中极限战斗力最低1位的属性（持续1次出手）」
    switch = _NO_RESTRAINED_SWITCH.match(text)
    if switch is not None and switch.group("condition") == "敌阵的存活精灵中没有被自身克制的属性":
        condition = {"actor.is_owner": True}
        if source in ("normal", "ultimate"):
            condition["skill.kind"] = source
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "出手前判定：敌阵存活单位里没有本方属性克制（克制系数 > 1）的目标时，把自己改成「能克制极限战斗力最低的 1 位"
            "敌阵存活单位的属性」（自身属性档内取最克制者），持续 1 次出手（出手结束后变回原属性）；待验证",
            [{"when": "出手前", "if": condition, "target": "自身", "do": [
                {"effect": "按条件改属性", "scope": "克制敌阵存活极限战斗力最低1位的属性",
                 "unless_restrained": True, "duration": "出手"}]}])
    # 「己阵神速精灵触发闪避后，令灵初王者超神获得1次[连携]（每个大回合仅触发1次）」（王者超神 7225 天命）
    dodge_link = re.match(r"^己阵神速精灵触发闪避后，令(?P<subject>[^，]+?)获得"
                          r"(?P<gain>\d+次\[[^\]]+\])（每个大回合仅触发1次）$", text)
    if dodge_link is not None:
        effect = _extra_action_token(dodge_link.group("gain"))
        effect["times"] = int(re.match(r"^(\d+)次", dodge_link.group("gain")).group(1))
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "己阵神速精灵触发闪避时，给原句点名的单位 1 次[连携]；每个大回合最多 1 次；待验证",
            [{"when": "闪避后", "if": {"target.side": "己阵", "target.base_job_in": ["神速"]},
              "target": "自身", "limit": {"per_round": 1}, "do": [effect]}])
    # 「己阵完整回合结束后，若自身存活，获得1点[X]（每个大回合可触发6次）」（阿里阿德涅 7607 天命）
    winter = re.match(r"^己阵完整回合结束后，若自身存活，获得(\d+)点(?P<gain>\[[^\]]+\])"
                      r"（每个大回合可触发(\d+)次）$", text)
    if winter is not None:
        name = winter.group("gain").strip("[]")
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "每个己阵完整回合结束时按存活判定 +%s 点（用单位计数器表示），每个大回合最多触发 %s 次；待验证"
            % (winter.group(1), winter.group(3)),
            [{"when": "完整回合结束后", "if": {"event.side": "己阵", "owner.alive": True},
              "target": "自身", "limit": {"per_round": int(winter.group(3))}, "do": [
                  {"effect": "改计数", "name": name, "value": int(winter.group(1))}]}])
    # 「出手后，令攻击目标所在横排所有精灵合计获得3次[X]，然后令目标受到1次自身x%双攻最大值的毁灭伤害（x=目标持有的[X]次数*100）」
    # （噩礼丝 7228 超杀）：先按人数平分份数，再按各自持有的份数结算毁灭伤害
    hold_destroy = re.match(
        r"^出手后，令攻击目标所在横排所有精灵合计获得(\d+)次(?P<gain>\[[^\]]+\])，然后令目标受到"
        r"(\d+)次自身x%双攻最大值的毁灭伤害（x=目标持有的(?P<hold>\[[^\]]+\])次数\*(\d+)）$", text)
    if hold_destroy is not None:
        name = hold_destroy.group("gain").strip("[]")
        hold_name = hold_destroy.group("hold").strip("[]")
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "出手后给目标横排全员轮流发放 %s 次「%s」；随后按本次攻击目标各自持有的「%s」份数 × %s 作为倍率百分数，"
            "各结算 %s 次双攻最大值毁灭伤害；待验证"
            % (hold_destroy.group(1), name, hold_name, hold_destroy.group(5),
               hold_destroy.group(3)),
            [{"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": "目标同横排存活单位", "do": [
                  {"effect": "分配状态", "name": name, "count": int(hold_destroy.group(1)),
                   "charges": 1, "tags": ["灵初", "负面"]}]},
             {"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": "攻击目标全体", "do": [
                  {"effect": "按持有份数毁灭", "name": hold_name,
                   "factor": int(hold_destroy.group(5)), "times": int(hold_destroy.group(3))}]}])
    # 「敌阵每有1位无法行动的精灵就令自身获得1次[X]（至多提升M点；持续…）」（龙尊 7134 超杀）
    # 已在 _EVERY_NO_ACTION_GAIN 处理
    # 「令拥有[X]的所有精灵获得[X]（部分未翻译）」「3次[X]（部分未翻译）」这类整句宾语
    # 「出手后，获得1次[群星闪避]，并令自身和相邻1位精灵（优先选择身前精灵）获得[生命补给·30%]（上述所有效果仅触发3次）」
    # （王者超神 7225 超杀）：「获得1次[X]」是双方共用的写法，按[连携]同口径发放
    star_dodge = re.match(r"^出手后，获得1次(?P<gain>\[[^\]]+\])，并令(?P<subject>.+?)获得"
                          r"(?P<second>\[[^\]]+\])（上述所有效果仅触发3次）$", text)
    if star_dodge is not None:
        first = _entry_token_effect(star_dodge.group("gain"))
        second = _entry_token_effect(star_dodge.group("second"))
        if first is not None and second is not None and star_dodge.group("subject") == \
                "自身和相邻1位精灵（优先选择身前精灵）":
            first["charges"] = 1
            second["duration"] = {"unit": "大回合", "left": 1}
            # 「上述所有效果仅触发3次」：两条触发器共用同一个次数（同一事件内只记一次）
            shared_limit = {"per_battle": 3, "group": "超杀上述所有效果", "group_mode": "same_event"}
            condition = {"actor.is_owner": True, "skill.kind": "ultimate"}
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "两项效果共用「仅触发 3 次」的次数限制；[群星闪避]给自身，[生命补给·30%]给自身与相邻 1 位精灵"
                "（优先身前）并在下 1 个大回合开始时按面板生命回血；待验证",
                [{"when": "出手结算后", "if": dict(condition), "target": "自身",
                  "limit": dict(shared_limit), "do": [first]},
                 {"when": "出手结算后", "if": dict(condition), "target": "自身及身前1位存活精灵",
                  "limit": dict(shared_limit), "do": [second]}])
    # 「并令受击者获得[灵力迷惑]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效；若自身是天觉契约兽，则该效果不生效）」
    # 「并令受击者获得[灵力迷惑]（持续1次出手，目标可消耗264点[抵抗之力]令该效果无效）」：
    # 动作片段自身以「并」开头（阿里阿德涅 7607 超杀）
    confuse_stripped, confuse_note = _split_middle_note(text)
    confuse = re.match(r"^(?:并)?令受击者获得(?P<gain>\[[^\]]+\])$", confuse_stripped)
    if confuse is not None and confuse_note is not None:
        effect = _entry_token_effect(confuse.group("gain"))
        for kind, value in _annotations(confuse_note):
            if kind == "duration":
                effect["duration"] = value[0]
            elif kind == "cost":
                effect["cost"] = value
            elif kind != "ignored_condition":
                raise _Reject("受击者状态的说明")
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "「若自身是天觉契约兽，则该效果不生效」的天觉者身份未建模，按对任何目标都生效处理（假设）；待验证",
            [{"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": "攻击目标全体", "do": [effect]}])
    # 「出手后，令自身与同横排生命值最低1位其他精灵获得自身N%基础生命值上限的灵盾值、M点[格挡之力]（可触发3次）」（神龙 7261 超杀）
    self_row_shield = re.match(
        r"^出手后，令自身与同横排生命值最低1位其他精灵获得自身(?P<rate>\d+(?:\.\d+)?)%"
        r"基础生命值上限的灵盾值、(?P<block>\d+)点\[格挡之力\]（可触发(?P<count>\d+)次）$", text)
    if self_row_shield is not None:
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "灵盾按施放者面板生命计算，灵盾与格挡之力共用「可触发 N 次」的次数限制；待验证",
            [{"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": "自身与己阵同行生命值最低其他1位", "limit": {
                  "per_battle": int(self_row_shield.group("count"))},
              "do": [{"effect": "加灵盾", "base": "owner",
                      "base_hp_rate": float(self_row_shield.group("rate")) / 100},
                     {"effect": "改计数", "name": "格挡之力",
                      "value": int(self_row_shield.group("block"))}]}])
    # 「出手后，令己阵生命值最低的1位精灵恢复自身N%基础生命值上限的生命值（可触发3次）」（蜜蕊可 7274/7282 超杀）：
    # 在通用最低生命回血的基础上改成「治疗量按施放者面板生命」（assemble.HEAL_BY_CASTER 口径）
    contract_heal = re.match(
        r"^出手后，令己阵生命值最低的(\d+)位精灵恢复自身(?P<rate>\d+(?:\.\d+)?)%"
        r"基础生命值上限的生命值（可触发(?P<count>\d+)次）$", text)
    if contract_heal is not None and origin and origin.startswith("子句:") \
            and origin.split(":")[1] in ("7274", "7282"):
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "每次超杀各触发一次、整场最多 N 次；治疗量按施放者面板生命"
            "（蜜蕊可 7274/7282 的 assemble.HEAL_BY_CASTER 口径）；待验证",
            [{"when": "出手结算后", "if": {"actor.is_owner": True, "skill.kind": "ultimate"},
              "target": "己阵生命值最低%s位" % contract_heal.group(1),
              "limit": {"per_battle": int(contract_heal.group("count"))},
              "do": [{"effect": "回血", "base": "owner",
                      "base_hp_rate": float(contract_heal.group("rate")) / 100, "revive": True}]}])
    # 「进入战斗时，令己阵所有神攻精灵获得[X·N]（需消耗目标100点[强化之力]，否则失效）」（阿里阿德涅 7607 天命）
    all_job_gain = re.match(
        r"^进入战斗时，令己阵所有(?P<job>神速|神攻|神平衡|神盾)精灵获得(?P<gain>\[[^\]]+\])"
        r"（需消耗目标(?P<cost>\d+)点\[强化之力\]，否则失效）$", text)
    if all_job_gain is not None:
        effect = _entry_token_effect(all_job_gain.group("gain"))
        effect["cost"] = {"kind": "强化之力", "value": int(all_job_gain.group("cost"))}
        effect["permanent"] = True
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "开战时给己阵所有该职业的存活单位发放；每位各自消耗强化之力，不够的那位不获得；待验证",
            [{"when": "开战", "target": "己阵全体",
              "filter": {"target.base_job": all_job_gain.group("job")}, "do": [effect]}])


def _translate_raw(clause, source, plugin_id, origin, skill_id, leftovers=None):
    text = clause.strip()
    # 「前N个己阵完整回合结束后，…」：按「己阵完整回合结束后」翻译，再给每条触发器加「完整回合数 ≤ N」
    pre_team_turns = _PRE_TEAM_TURNS.match(text)
    if pre_team_turns is not None:
        window = int(pre_team_turns.group(1))
        plugin = _translate_raw("己阵完整回合结束后，" + text[pre_team_turns.end():],
                                source, plugin_id, origin, skill_id, leftovers)
        if plugin is not None:
            for trigger in plugin["triggers"]:
                trigger.setdefault("if", {})["event.team_turns_lte"] = window
            plugin["note"] += "；前 %d 个己阵完整回合内生效" % window
        return plugin
    # 「令自身的神速或神攻职业的契约精灵获得[隐身]（持续1个大回合）、神盾或神平衡职业的契约精灵获得100万点灵盾」
    # （光明王 6833 天命）：去掉多写的「职业的」，给并列项补上「令自身的」主语，并把该顿号改成逗号，
    # 让两段各自按自己的契约精灵职业选对象
    if "契约精灵获得" in text:
        text = text.replace("职业的契约精灵", "契约精灵")
        text = re.sub(r"、(?=(?:令自身)?(?:神速|神攻|神平衡|神盾|神草|神水|神火|神暗|神光|神灵|神无极|神幻)"
                      r"[^、，]{0,8}契约精灵获得)", "、令自身的", text)
        text = re.sub(r"、(?=令自身的[^、，]{0,10}契约精灵获得)", "，", text)
    status_gain = re.match(r"^获得\[([^\]]+)\]后，(.+)$", text, re.S)
    if status_gain is not None:
        name, action = status_gain.group(1), status_gain.group(2).strip()
        if action.startswith("令自身"):
            action = action[len("令自身"):]
        elif action.startswith("自身"):
            action = action[len("自身"):]
        try:
            selector, effects, limits, _alive = _segment(action, "获得状态后", leftovers)
        except _Reject:
            effects, limits = [], []
            selector = None
        if effects:
            if len(limits) > 1:
                raise _Reject("获得状态后的触发限制冲突")
            trigger = {"when": "获得状态后", "if": {"event.status": name, "target.is_owner": True},
                       "target": selector, "do": effects}
            if limits:
                trigger["limit"] = limits[0]
            return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                    "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                    "note": "状态实际挂上后触发；按事件状态名与持有者匹配",
                    "triggers": [trigger]}
    cumulative = _translate_cumulative_damage_clause(text, source, plugin_id, origin)
    if cumulative is not None:
        return cumulative
    tier = _translate_action_tier(text, source, plugin_id, origin, leftovers)
    if tier is not None:
        return tier
    if source == "legend":
        tier = re.match(
            r"^通灵时，根据消耗通灵之魂的数量获得额外效果：\s*\n消耗(\d+)点及以上：(.+)$",
            text, re.S)
        if tier is not None:
            threshold, action = int(tier.group(1)), tier.group(2).strip()
            if action.startswith("自身获得"):
                action = "令" + action
            try:
                selector, effects, limits, _alive = _segment(action, "通灵")
                if limits or not effects:
                    raise _Reject("通灵消耗分档的动作说明")
            except _Reject:
                raise
            return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                    "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                    "note": "按本次通灵消耗量判断分档效果",
                    "triggers": [{"when": "通灵",
                                  "if": {"actor.is_owner": True,
                                         "event.psychic_consumed_gte": threshold},
                                  "target": selector, "do": effects}]}
        cumulative = re.match(r"^通灵累计消耗(\d+)点通灵之魂后，(.+)$", text)
        if cumulative is not None:
            threshold, action = int(cumulative.group(1)), cumulative.group(2).strip()
            try:
                selector, effects, limits, _alive = _segment(action, "通灵")
                if limits or not effects:
                    raise _Reject("通灵累计消耗的动作说明")
            except _Reject:
                raise
            return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                    "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                    "note": "通灵累计消耗达到阈值后触发一次，状态按永久效果处理",
                    "triggers": [{"when": "通灵",
                                  "if": {"actor.is_owner": True,
                                         "owner.psychic_total_gte": threshold},
                                  "target": selector, "do": effects,
                                  "limit": {"per_battle": 1}}]}
    if "\n" in text and leftovers is not None:
        lines = text.splitlines()
        leftovers.extend(line.strip() for line in lines[1:] if line.strip())
        text = lines[0].strip()
    # 「第N个大回合开始时，<动作>」（白起 7395 这类把获得时机写在正文里的写法）：
    # 先按「大回合开始时」翻译正文，再补上回合号条件
    nested_head = re.match(r"^第(\d+)个大回合开始时，(\S.*)$", text, re.S)
    if nested_head is not None and "\n" not in nested_head.group(2) \
            and "：" not in nested_head.group(2):
        plugin = _translate_raw("大回合开始时，" + nested_head.group(2),
                                source, plugin_id, origin, skill_id, leftovers)
        if plugin is not None:
            n = int(nested_head.group(1))
            for item in plugin["triggers"]:
                item.setdefault("if", {}).update({"round.gte": n, "round.lte": n})
        return plugin
    if "\n" in text or "：" in text:
        raise _Reject("多段子句")
    # 「令自身下1次受到攻击后令目标受到自身400%双攻最大值的毁灭伤害」（末炎 7136 超杀）：
    # 这一句没有逗号分隔的时机，整句自带时机，先按它处理
    pending_row = re.match(
        r"^(?:出手后，)?令自身下1次受到攻击后令目标受到自身(\d+(?:\.\d+)?)%双攻最大值的毁灭伤害$", text)
    if pending_row is not None:
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "出手后给自身挂一份待发标记；自身下 1 次受到攻击时，令该次攻击的行动者受到自身 %s%% 双攻最大值的毁灭伤害，"
            "随后移除标记（只一次）；待验证" % pending_row.group(1),
            [{"when": "出手结算后", "if": {"actor.is_owner": True, "owner.alive": True},
              "target": "自身", "do": [
                  {"effect": "加状态", "name": "莲座业火·待发", "tags": ["灵初", "正面"],
                   "max_stacks": 1}]},
             {"when": "受击后", "if": {"target.is_owner": True, "owner.status": "莲座业火·待发"},
              "target": "行动者", "do": [
                  {"effect": "毁灭伤害", "rate": float(pending_row.group(1)) / 100}]},
             {"when": "受击后", "if": {"target.is_owner": True, "owner.status": "莲座业火·待发"},
              "target": "自身", "do": [
                  {"effect": "移除状态", "name": "莲座业火·待发"}]}])
    contract_open = re.match(r"^若(.+?)，则(?:在)?进入战斗时(.+)$", text) if source == "legend" else None
    if contract_open:
        condition, action = contract_open.group(1).strip(), contract_open.group(2).strip()
        true_if, _ = _conditional_conditions(condition)
        triggers = _conditional_action(action, "开战", true_if, leftovers)
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "带条件的开战效果逐段翻译，召唤等未支持效果保留未建模",
                "triggers": triggers}
    if source == "legend" and text.startswith("若"):
        separator = _find_top_separator(text, "，则")
        if separator is not None:
            condition = text[1:separator].strip()
            action = text[separator + len("，则"):].strip()
            try:
                true_if, _ = _conditional_conditions(condition)
            except _Reject:
                true_if = None
            if true_if:
                if set(true_if) & {"team.same_god_element_gte", "team.god_elements_each_and_max_lte"}:
                    triggers = _conditional_action(action, "开战", true_if, leftovers)
                    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                            "note": "无时机的天命条件按进入战斗时翻译",
                            "triggers": triggers}
                if _IMPLICIT_OPEN_EXTRA.match(action):
                    # 「若<条件>，则额外获得[X]」：整条天命句没有自己的时机，「额外」承接同句前半段的
                    # 「进入战斗时」（如「进入战斗时，获得[气运纵横]；若自身有[龙尊权能]状态，则额外获得[命运领域·空]」）。
                    # 没有「额外」二字、时机不明确的条件句按原规则不翻译。
                    try:
                        triggers = _conditional_action(action, "开战", true_if, leftovers)
                    except _Reject:
                        triggers = []
                    if triggers:
                        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                                "note": "无时机的天命条件按进入战斗时翻译",
                                "triggers": triggers}
                # 「若携带契约精灵，则获得[X]（持续…）」（天蛮王 6603 天命）：没有自己的时机，
                # 按同句开头的「进入战斗时」处理（前面补上时机再走通用翻译；「额外获得」另有承接分支）
                if (condition in ("携带契约精灵", "自身携带契约精灵") and action.startswith("获得")
                        and _find_top_separator(action, "，") is None
                        and not action.startswith("额外")):
                    return _translate_raw("进入战斗时，" + text, source, plugin_id, origin, skill_id,
                                          leftovers)
                # 「若<条件>，则<时机>，<动作>」：动作自带时机时逐条触发，并把条件并进每条触发器的条件
                # （夏因 6561 天命：「若携带契约精灵，则在每4个己阵完整回合结束后，令…」）
                if _find_top_separator(action, "，") is not None:
                    try:
                        timed_plugin = _translate_raw(action, source, plugin_id, origin, skill_id,
                                                      leftovers)
                    except _Reject:
                        timed_plugin = None
                    if timed_plugin is not None:
                        for trigger in timed_plugin["triggers"]:
                            merged = dict(true_if)
                            merged.update(trigger.get("if") or {})
                            trigger["if"] = merged
                        timed_plugin["note"] += "；条件「%s」成立时才触发" % condition
                        return timed_plugin
    if source == "legend" and text in (
            "攻击逆属性克制的目标时，伤害不会减少", "攻击非属性克制的目标伤害不会减少"):
        effect = _status_effect("逆克制不减伤", None, None, (), "自身")
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "克制系数低于1时按1计，不影响高于1的系数",
                "triggers": [{"when": "开战", "target": "自身", "do": [effect]}]}
    panel_match = _PANEL_FULL_DAMAGE.match(text) if source == "legend" else None
    if panel_match:
        stat, factor = panel_match.group(1), int(panel_match.group(2))
        effect = {"effect": "加状态", "name": "全伤提升", "tags": ["灵初", "正面"],
                  "max_stacks": 1, "panel_param": {"stat": stat, "factor": factor}}
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "开战时按自身面板属性乘以系数后向下取整赋予全伤提升",
                "triggers": [{"when": "开战", "target": "自身", "do": [effect]}]}
    if (source in ("normal", "ultimate") and text.startswith("若")
            and _find_top_separator(text, "，则") is not None):
        # 无明确时机的条件子句沿用原子句所在技能的出手前时机。
        # 先按完整「若…，则…」识别，避免把条件内的逗号误当成时机分隔。
        implicit_condition_timing = "出手结算后" if "赋能目标存活" in text else "出手前"
        head, sep, body = ("出手后" if implicit_condition_timing == "出手结算后" else "出手前"), "，", text
    else:
        head, sep, body = text.partition("，")
    implicit_condition_timing = None
    if not sep:
        if source in ("normal", "ultimate") and text.startswith("若"):
            implicit_condition_timing = "出手结算后" if "赋能目标存活" in text else "出手前"
            head = "出手后" if implicit_condition_timing == "出手结算后" else "出手前"
            body, sep = text, "，"
        life_up = _LIFE_MAX_UP.match(_strip_parentheticals(text).strip()) if source == "legend" else None
        if life_up is not None:
            try:
                selector, effects, limits, _alive = _segment(text, "开战", leftovers)
            except _Reject:
                raise _Reject("生命上限提升无法解析")
            trigger = {"when": "开战", "target": selector, "do": effects}
            if limits:
                if len(limits) != 1:
                    raise _Reject("生命上限提升次数限制冲突")
                trigger["limit"] = dict((key, value) for key, value in limits[0].items() if key != "whole")
            return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                    "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                    "note": "无时机的天命生命值和生命上限提升按开战时生效处理",
                    "triggers": [trigger]}
    if not sep:
        if source == "legend" and text.startswith("获得"):
            try:
                selector, effects, limits, _alive = _segment(text, "开战", leftovers)
            except _Reject:
                raise _Reject("无时机的天命句不是伤害状态直授")
            if effects and not limits and all(
                    effect["effect"] == "加状态" and effect["name"] in _DAMAGE_STATUSES
                    for effect in effects):
                return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                        "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                        "note": "无时机的天命伤害状态按开战时获得、整场生效处理",
                        "triggers": [{"when": "开战", "target": selector, "do": effects}]}
        raise _Reject("没有时机")
    if body.startswith("若") and "双攻最大值的毁灭伤害" in body:
        raise _Reject("带条件的双攻最大值毁灭伤害选人规则未知")
    # 「令自身下1次受到攻击后令目标受到自身400%双攻最大值的毁灭伤害」（末炎 7136 超杀）：
    # 先给持有者挂一个待发标记，受到攻击时按标记令攻击者（本次受击的原目标）受到毁灭伤害
    # 「令自身下1次受到攻击后令目标受到自身400%双攻最大值的毁灭伤害」（末炎 7136 超杀）：
    # 先给持有者挂一个待发标记，受到攻击时按标记令攻击者（本次受击的原目标）受到毁灭伤害
    pending_row = re.match(r"^令自身下1次受到攻击后令目标受到自身(\d+(?:\.\d+)?)%双攻最大值的毁灭伤害$",
                           body)
    if pending_row is not None:
        condition = dict(cond)
        condition["target.is_owner"] = True
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "出手后给自身挂一份待发标记；自身下 1 次受到攻击时，令该次攻击的行动者受到自身 %s%% 双攻最大值的毁灭伤害，"
            "随后移除标记（只一次）；待验证" % pending_row.group(1),
            [{"when": when, "if": dict(cond), "target": "自身", "do": [
                {"effect": "加状态", "name": "莲座业火·待发", "tags": ["灵初", "正面"], "max_stacks": 1}]},
             {"when": "受击后", "if": condition, "target": "行动者", "do": [
                {"effect": "毁灭伤害", "rate": float(pending_row.group(1)) / 100},
                {"effect": "移除状态", "name": "莲座业火·待发"}]}])
    if head.startswith("在") and (
            any(pattern.match(head[1:]) for pattern, _ in _TIMINGS)
            or re.match(r"^(?:己阵)?完整回合结束后（持续\d+个完整回合）$", head[1:])
            or re.match(r"^每[1-9]\d*个己阵完整回合结束后$", head[1:])
            or head[1:] in ("攻击后或受到攻击后", "恢复生命值后或获得[灵力枷锁]后")
            or re.match(r"^累计释放\d+次超杀后$", head[1:])
            or re.match(r"^第\d+、\d+个大回合开始时$", head[1:])):
        # 「在每4个己阵完整回合结束后，…」（夏因 6561 天命）：「在」不属于时机本身
        head = head[1:]
    attack_or_received = head == "攻击后或受到攻击后"
    recover_or_lock = head == "恢复生命值后或获得[灵力枷锁]后"
    # 「获得[灵力枷锁]后」「获得[无法行动]后」（第 2 批 D）：只认原文点名的那一种无法行动状态。
    # 引擎「获得无法行动」事件带本次获得的状态名（Engine.add_status → event_status），
    # 不能像旧实现那样把任何无法行动状态（[无法行动]、无 action 参数的状态）都当成[灵力枷锁]。
    no_action_gain = re.match(r"^获得\[?(灵力枷锁|无法行动)\]?后$", head)
    cumulative_ult = re.match(r"^累计释放(\d+)次超杀后$", head)
    round_pair = re.match(r"^第(\d+)、(\d+)个大回合开始时$", head)
    low_hp_once = _LOW_HP_ONCE.match(head)
    attack_jobs = None
    complete_head = re.match(r"^(己阵)?完整回合结束后（持续(\d+)个完整回合）$", head)
    team_turn_mod = re.match(r"^每([1-9]\d*)个己阵完整回合结束后$", head)
    if attack_or_received:
        when, m = "受击后", None
    elif recover_or_lock:
        when, m = "回血后", None
    elif no_action_gain is not None:
        when, m = "获得无法行动", None
    elif cumulative_ult is not None:
        when, m = "出手结算后", None
    elif round_pair is not None:
        when, m = "大回合开始", None
    elif complete_head:
        when, m = "完整回合结束后", None
    elif team_turn_mod is not None:
        when, m = "完整回合结束后", None
    elif low_hp_once is not None:
        # 「且在下1次自身生命值比例低于30%时，…」（阿洛伊斯 6618 天命）：受伤结算后判定，只触发 1 次
        when, m = "受击后", None
    elif head == "攻击带有灵初负面的精灵后":
        when = "出手结算后" if "双攻最大值的毁灭伤害" in body else "受击后"
        m = None
    else:
        for pattern, when in _TIMINGS:
            m = pattern.match(head)
            if m:
                break
        else:
            if head == "攻击后" and "双攻最大值的毁灭伤害" in body:
                when, m = "出手结算后", None
            else:
                m = re.match(r"^攻击((?:神速|神攻|神平衡|神盾)(?:[、或](?:神速|神攻|神平衡|神盾))*)精灵前$", head)
                if m is None:
                    # 「第N/前N个大回合开始时，获得以下效果：…」：时机写在正文里（白起 7395、元素极 7396）
                    opening = re.match(r"^((?:前|第)\d+个大回合开始时)，(?:获得以下效果[：:]\s*)?(?P<rest>.+)$",
                                       body, re.S)
                    if opening is not None:
                        trigger = _translate_raw("%s，%s" % (opening.group(1), opening.group("rest")),
                                                 source, plugin_id, origin, skill_id, leftovers)
                        if trigger is None:
                            raise _Reject("第N个大回合动作无法翻译")
                        return trigger
                    raise _Reject(head)
                attack_jobs = [job for job in re.split(r"[或、]", m.group(1)) if job]
                when, m = "出手前", None
    protection_timing = head if head in ("受到攻击前", "首次受到攻击后", "受到攻击后") else when
    if head == "攻击后" and "双攻最大值的毁灭伤害" in body:
        # 已支持的毁灭伤害旧句式仍按出手结算时机处理；普通「攻击后」映射为受击后。
        when, m = "出手结算后", None
        protection_timing = when
    per_attacker_once = head == "己阵精灵触发暴击后" and "每位精灵仅触发1次" in body
    if per_attacker_once:
        body = body.replace("（每位精灵仅触发1次）", "")
    if body.startswith("就"):
        body = body[1:].lstrip()
    cond = {}
    if skill_id is not None and (when not in ("出手前", "攻击前", "出手结算后")
                                 or head == "受到攻击前"):
        raise _Reject("技能簿子句只支持出手时机")
    if when in ("出手前", "出手结算后", "通灵") or (when == "攻击前" and head == "攻击前"):
        # 「通灵后」的效果只属于通灵的那只精灵：行动者必须是插件持有者（与出手时机同一口径）
        cond["actor.is_owner"] = True
        if when != "通灵" and skill_id is not None:
            cond["skill.id"] = skill_id
        elif (when != "通灵" and source in ("normal", "ultimate")
              and head not in ("完整出手后", "攻击前")):
            cond["skill.kind"] = source
    if head == "释放超杀后":
        cond["skill.kind"] = "ultimate"
    if head == "攻击前":
        cond["actor.is_owner"] = True
    elif head == "受到攻击前":
        cond["target.is_owner"] = True
    elif head == "首次死亡后":
        cond["target.is_owner"] = True
    elif head == "首次受到攻击后":
        cond["target.is_owner"] = True
    elif head in ("自身首次出手后", "首次出手前"):
        cond["actor.is_owner"] = True
        cond["owner.first_action_battle"] = True
    elif head == "己阵精灵触发暴击后":
        cond["actor.side"] = "己阵"
        cond["event.crit"] = True
    elif head == "己阵神速精灵触发闪避后":
        # 「己阵神速精灵触发闪避后，令…获得1次[连携]」（王者超神 7225 天命）：闪避者必须是己阵神速
        cond["target.side"] = "己阵"
        cond["target.base_job_in"] = ["神速"]
    elif head == "敌阵同横排的精灵都死亡时":
        cond["enemy.same_row_all_dead"] = True
    elif recover_or_lock:
        cond["target.is_owner"] = True
    elif no_action_gain is not None:
        # 原文点名了哪种无法行动状态：按「获得无法行动」事件带的状态名过滤（获得状态后的 [灵力枷锁] 由
        # _finalize_batch2_triggers 拆出的那条触发器负责）
        cond["target.is_owner"] = True
        cond["event.status"] = no_action_gain.group(1)
    elif attack_or_received:
        cond["actor.is_owner"] = True
        if source in ("normal", "ultimate"):
            cond["skill.kind"] = source
    elif cumulative_ult is not None:
        cond["actor.is_owner"] = True
        cond["owner.counter_eq"] = {"name": ULTIMATE_COUNTER, "value": int(cumulative_ult.group(1))}
    elif head == "完整出手后":
        cond["actor.is_owner"] = True
    elif head == "己阵完整回合结束后":
        cond["event.side"] = "己阵"
    elif team_turn_mod is not None:
        cond["event.side"] = "己阵"
        cond["event.team_turns_mod"] = int(team_turn_mod.group(1))
    elif low_hp_once is not None:
        cond["target.is_owner"] = True
        cond["owner.hp_rate_lt"] = float(low_hp_once.group(1)) / 100
    elif head == "首次通灵时":
        cond["actor.is_owner"] = True
        cond["owner.psychic_nth"] = {"eq": 1}
    elif head == "后续通灵时":
        cond["actor.is_owner"] = True
        cond["owner.psychic_nth"] = {"gte": 2}
    elif head == "首次受到伤害后":
        cond["target.is_owner"] = True
        cond["event.damage_positive"] = True
    elif head == "击杀目标后":                     # 引擎「击杀」时机：行动者是击杀者、目标是刚死亡的单位
        cond["actor.is_owner"] = True
    elif head == "受到攻击后":
        cond["target.is_owner"] = True
    elif head == "受到伤害后":
        cond["target.is_owner"] = True
        cond["event.damage_positive"] = True
    elif head in ("攻击后", "攻击属性克制的目标后"):
        cond["actor.is_owner"] = True
        if source in ("normal", "ultimate"):
            cond["skill.kind"] = source
        if head == "攻击属性克制的目标后":
            cond["target.restrained"] = True
    elif head == "攻击带有灵初负面的精灵后":
        cond["actor.is_owner"] = True
        cond["target.status_tags"] = ["灵初", "负面"]
        if source in ("normal", "ultimate"):
            cond["skill.kind"] = source
    if complete_head:
        if complete_head.group(1):
            cond["actor.is_owner"] = True
        cond["round.lte"] = int(complete_head.group(2))
    if attack_jobs is not None:
        cond["target.base_job_in"] = attack_jobs
    elif m is not None and m.groups():
        n = int(m.group(1))
        cond["round.lte"] = n
        if head.startswith("第"):
            cond["round.gte"] = n
    triggers = []
    if body.startswith("若"):
        conditional = _conditional_triggers(body, protection_timing, cond, leftovers,
                                            allow_hit_result=head == "受到攻击后")
        for trigger in conditional:
            if trigger.get("when") != "攻击前":
                # 「在攻击第N位目标前」的条件动作自带时机，不能被外层的出手时机覆盖
                trigger["when"] = when
        note = _finalize_batch2_triggers(conditional, head, text, round_pair)
        return _finish_triggers(plugin_id, origin, source, clause, conditional, note)
    # 「有N%概率<动作>（…；每个大回合可成功触发K次）」（修诺 7700 天命）：翻译成「概率执行」积木，
    # 括号里的「若击杀目标，则强化至100%」换成 chance_if，「可成功触发」换成 limit.success（失败不计额度）。
    probability = re.match(r"^有(?P<chance>\d+(?:\.\d+)?)%概率(?P<rest>.+)$", body)
    if probability is not None:
        rest, probability_note = _split_middle_note(probability.group("rest"))
        chance = float(probability.group("chance")) / 100
        boost_if, boost_chance, success_limit = None, None, None
        for item in (re.split(r"[；;]", probability_note or "") if probability_note else []):
            item = item.strip()
            if not item:
                continue
            kill_boost = re.match(r"^若击杀目标，则强化至(\d+(?:\.\d+)?)%$", item)
            if kill_boost is not None:
                # 「若击杀目标」：受击后事件里目标已阵亡 = 本次攻击击杀，概率强化到 100%
                boost_if = {"target.alive": False}
                boost_chance = float(kill_boost.group(1)) / 100
                continue
            limited = _LIMIT_ROUND.match(item)
            if limited is not None:
                success_limit = {"per_round": int(limited.group(1))}
                if "成功" in item:
                    success_limit["success"] = True
                continue
            raise _Reject("概率动作的括号说明")
        # 「攻击后」映射到受击后；子句切分只允许出手类时机带「目标」，解析时按出手结算处理，触发器仍用 when
        parse_timing = "出手结算后" if when == "受击后" else protection_timing
        selector, effects, limits, _alive = _segment(rest.strip(), parse_timing, leftovers)
        if not effects or limits:
            raise _Reject("概率动作的说明")
        rolled = {"effect": "概率执行", "chance": chance, "effects": effects}
        if boost_if is not None:
            rolled["chance_if"] = {"if": boost_if, "chance": boost_chance}
        trigger = {"when": when, "if": dict(cond), "target": selector, "do": [rolled]}
        if success_limit is not None:
            trigger["limit"] = success_limit
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "按引擎随机数判定概率；概率失败不消耗「可成功触发」额度（待验证）",
                "triggers": [trigger]}
    # 「…，若<条件>，则额外令<对象><效果>」（记忆 6917 超杀、光明王 6833 天命）：前半段照常按同一时机结算，
    # 额外的对象另起一条带条件的同时机触发器；效果不只限「获得[X]」（也可以是「减少N点[格挡之力]」等）
    extra_conditional = None
    if "，则额外令" in body:
        extra_match = re.match(
            r"^(?P<prefix>.+)，若(?P<condition>[^，；]*)，则额外令(?P<action>.+)$", body)
        if extra_match is not None:
            extra_conditional = extra_match
            body = extra_match.group("prefix")
    # 「每受到N%攻击伤害，就<动作>」（维蕾塔 6940 天命）：按累计受击倍率逐次触发
    cumulative_gain = re.match(r"^每受到(\d+(?:\.\d+)?)%攻击伤害，就(?P<action>.+)$", body)
    if cumulative_gain is not None:
        threshold = float(cumulative_gain.group(1))
        try:
            selector, effects, limits, _alive = _segment(cumulative_gain.group("action"),
                                                         protection_timing, leftovers)
        except _Reject:
            selector = effects = limits = None
        if effects and not limits:
            trigger_cond = dict(cond)
            trigger_cond.setdefault("target.is_owner", True)
            return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                    "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                    "note": "按累计受到的攻击倍率百分数触发：每满 %g%% 结算一次（单段超额可连续触发，不保留上限）"
                            "；待验证" % threshold,
                    "triggers": [{"when": when, "if": trigger_cond, "target": selector, "do": [
                        {"effect": "累计伤害触发", "counter": "累计受击倍率·%d" % int(threshold),
                         "threshold": int(threshold), "max_triggers": 9999, "effects": effects}]}]}
    parts = []                                   # [(片段原文, 选择器, 积木, 次数限制)]
    action_segments = []
    for segment in _split_top(body, "，"):
        parallel = _split_top(segment, "、")
        if len(parallel) > 1 and all(re.match(r"^(?:并)?(?:令|获得|恢复|移除)", item.strip())
                                      for item in parallel):
            inherited_prefix = None
            for index, item in enumerate(parallel):
                item = item.strip()
                if index and inherited_prefix and item.startswith("获得"):
                    item = inherited_prefix + item[len("获得"):]
                action_segments.append(item)
                if index == 0:
                    lower_vigour = _LOWER_VIGOUR.match(_strip_parentheticals(item).strip())
                    if lower_vigour is not None:
                        inherited_prefix = "令%s获得" % lower_vigour.group("subject")
        else:
            parallel = _split_top(segment, "与")
            if len(parallel) > 1 and all(_SHIELD.match(_strip_parentheticals(item).strip()) is not None
                                         for item in parallel[1:]):
                # 「…获得[A]（…）与自身N%基础生命值上限的灵盾值」：并列宾语里第二项省略了动词（夕 7410 天命）
                action_segments.append(parallel[0].strip())
                # 并列的灵盾项沿用前一项的对象（「令身后最前1位神攻精灵获得[A]与自身N%…灵盾值」两项都给它）
                subject = re.match(r"^((?:并)?令[^获]+?)获得", parallel[0].strip())
                head = subject.group(1) if subject is not None else ""
                action_segments.extend((head + "获得" + item.strip()) for item in parallel[1:])
            else:
                action_segments.append(segment)
    alt_same_slot = False
    carried_selector = None
    for seg in action_segments:
        pick_dead = re.match(r"^然后优先选择己阵生命值上限最高([1-9])位且死亡的精灵$", seg.strip())
        if pick_dead is not None:
            # 「然后优先选择己阵生命值上限最高1位且死亡的精灵，令其恢复…」（以撒 7006 超杀）：
            # 这一段只点名义上的对象，效果在后面的「令其…」里
            carried_selector = "己阵死亡生命值上限最高%s位" % pick_dead.group(1)
            continue
        try:
            selector, effects, seg_limits, _alive = _segment(seg, protection_timing, leftovers,
                                                             carry=carried_selector)
        except _Reject:
            if leftovers is None:
                raise
            leftovers.append(seg.strip())
            continue
        if "上述所有效果仅触发1次；若敌阵与自身同站位的精灵存活" in seg:
            # 原句写明「改为令该精灵获得上述效果」：整段对象改成「同站位否则目标」
            alt_same_slot = True
        carried_selector = selector
        parts.append((seg.strip(), selector, effects, seg_limits))
    whole_limit = {}
    for _, _, _, seg_limits in parts:
        for item in seg_limits:
            if item.get("whole"):
                for key, value in item.items():
                    if key == "whole":
                        continue
                    if key in whole_limit and whole_limit[key] != value:
                        raise _Reject("整体效果的触发限制冲突")
                    whole_limit[key] = value
    local_soul = []
    all_local_limits = [item for _, _, _, seg_limits in parts for item in seg_limits
                        if not item.get("whole")]
    # 括号内紧跟降级效果写出的次数只约束这一条；只有“全部局部次数都显式限定在本片段”时，
    # 才允许同一句里还有不带次数的并列动作（否则仍按范围不明确拒绝）。
    local_scoped = (any(item.get("_local") for item in all_local_limits)
                    and not any(not item.get("_local") for item in all_local_limits))
    local_limits = [dict((key, value) for key, value in item.items() if key not in ("whole", "_local"))
                    for item in all_local_limits]
    local_unique = []
    for item in local_limits:
        if item not in local_unique:
            local_unique.append(item)
    bare = sum(1 for _, _, _, seg_limits in parts if not seg_limits)
    if not whole_limit and len(local_unique) > 1:
        raise _Reject("触发限制范围不明确")
    if not whole_limit and len(local_unique) == 1 and bare and not local_scoped:
        # 次数限制只管紧跟它的那段效果（通灵师第一批口径，待验证）：没写次数、只改通灵之魂的片段
        # 单独成一个不带限制的触发器，其余片段仍按下面的保守规则处理
        local_soul = [item for item in parts if not item[3] and item[2] and all(
            effect.get("resource") == "通灵之魂" for effect in item[2])]
        parts = [item for item in parts if item not in local_soul]
        bare = sum(1 for _, _, _, seg_limits in parts if not seg_limits)
    if not whole_limit and local_unique and bare and leftovers is None and not local_scoped:
        raise _Reject("触发限制范围不明确")
    for _, selector, effects, seg_limits in parts:
        target, filt = _target_filter(selector)
        actual_limit = dict(whole_limit)
        for item in seg_limits:
            for key, value in item.items():
                if key in ("whole", "_local"):
                    continue
                if key in actual_limit and actual_limit[key] != value:
                    raise _Reject("整体与片段的触发限制冲突")
                actual_limit[key] = value
        if head == "受到攻击前" and whole_limit and len(parts) > 1:
            actual_limit.update({"group": "受到攻击前上述效果", "group_mode": "same_event"})
        if not actual_limit:
            actual_limit = None
        if (triggers and triggers[-1]["target"] == target
                and triggers[-1].get("filter") == filt
                and triggers[-1].get("limit") == actual_limit):
            triggers[-1]["do"] += effects
        else:
            item = _trigger_target(when, cond, selector, effects)
            if actual_limit:
                item["limit"] = actual_limit
            triggers.append(item)
    if not triggers:
        raise _Reject("没有动作")
    if alt_same_slot:
        for trigger in triggers:
            if trigger["target"] == "目标":
                trigger["target"] = "敌阵与自身同站位否则目标"
    if extra_conditional is not None:
        # 「若<条件>，则额外令<对象><效果>」：条件并进同时机的额外触发器（前半段不受条件影响）
        try:
            extra_if, _extra_else = _conditional_conditions(extra_conditional.group("condition"))
            extra_selector, extra_effects, extra_limits, _alive = _segment(
                "令" + extra_conditional.group("action"), protection_timing, leftovers)
        except _Reject:
            extra_effects = None
        if extra_effects:
            extra_trigger = _trigger_target(when, dict(cond, **extra_if), extra_selector, extra_effects)
            if extra_limits:
                extra_trigger["limit"] = extra_limits[0]
            triggers.append(extra_trigger)
    if head == "首次受到伤害后":
        if len(triggers) != 1:
            raise _Reject("首次受到伤害后的次数限制只能用于一个对象")
        triggers[0].setdefault("limit", {})["per_battle"] = 1
    if per_attacker_once:
        for trigger in triggers:
            trigger.setdefault("limit", {}).update({"per_battle": 1, "per_actor": True})
    if low_hp_once is not None:
        for trigger in triggers:
            trigger.setdefault("limit", {})["per_battle"] = 1
    note = _finalize_batch2_triggers(triggers, head, text, round_pair)
    for seg, selector, effects, _ in local_soul:
        triggers.append({"when": when, "if": dict(cond), "target": selector, "do": effects})
    return _finish_triggers(plugin_id, origin, source, clause, triggers, note)


def _finish_triggers(plugin_id, origin, source, clause, triggers, note=None):
    """收尾：清掉触发器上的内部标记，并把「未建模条件」写进插件 note。"""
    unmodeled = []
    for trigger in triggers:
        for message in trigger.pop("__unmodeled_conditions__", ()):
            if message not in unmodeled:
                unmodeled.append(message)
    if unmodeled:
        note = (note + "；" if note else "") + "条件「%s」未建模，按无条件成立处理（待验证）" % "且".join(unmodeled)
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": "由 aoqi_sim/clauses.py 自动翻译" + ("；" + note if note else ""),
            "triggers": triggers}


def _batch1_plugin(clause, plugin_id, origin, source, note, triggers):
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": note, "triggers": triggers}


def _batch1_skill_condition(source, skill_id):
    cond = {"actor.is_owner": True}
    if skill_id is not None:
        cond["skill.id"] = skill_id
    elif source in ("normal", "ultimate"):
        cond["skill.kind"] = source
    return cond


# 926761/926956「…获得[擎天庇佑]和[伤害提升·40%]（需消耗目标220点[强化之力]，否则失效）」的**每状态**成本。
# 官方原文只写「消耗目标220点[强化之力]」，没说这 220 点是「一次覆盖两个状态」还是「每个状态各 220」。
#
# 2026-11-17 口径（**B 级推定 + 主人口径裁定**，不是「真机推出来的必然」；详见
# docs/research/2026-11-17-926761按状态计费-实现说明.md）：
#   - r30 本批（八场 = 施放者池 100/320 × 收件人池 320/100，output/11-17-manual/l1-926761-*.json）
#     **没有判别力**：没有任何一臂是「付款方池 ≥440」的正样本。
#   - 「每状态各计 220 ⇒ 两个状态合计 440」是**在「付款方 = 收件人」这个本身仍待裁定的前提下**、
#     对「320 池也没落」的**一种**解释；另两种解释**都未被排除**：
#       (ii) 施放者付，但施放者池 320 在战斗时未生效（D 臂面板显示 320 是主人确认的，但战报读不出版面；
#            B 臂没装凌波微步、是 A 的复制；八场 6761 的 maxHp 全 = 模板 3 的 4,216,359 ⇒ 这条既不能证明也不能否证）；
#      (iii) 原文括号里的「效果降低时失效」（本批没有该来源，但它同样能解释「一个都没落」）。
#   - 采用 440 的理由是**口径裁定**：① 主人拍板按这个解释做；② 它在上述前提下能解释「320 池也没落」；
#     ③ 与 6496 的「单一状态 110 点」（plugins/spirits/S/6496-王者梦之队.json）同向。
#   - 要升格成 A（真机确证）需要一臂「付款方池 ≥440、且状态真的落地」的**正样本**。
# **回退方式（两条数值等价，都是回到「一次 220 覆盖两个状态」）**：
#   ① 最省事的写法：把本常量 220 改成 110（atlas_cost = 110 × 2 = 220，总价自动回来）；
#   ② 或者保持常量 220、把下面的 atlas_cost 直接等于常量（即去掉 × 状态数）。
#   两种写法数值完全等价；改完重跑 tests/sim/test_l1_plugin_gaps.py 的 926761 形状锁与行为锁即可。
_ATLAS_POWER_COST_PER_STATE = 220


def _translate_batch1_clause(clause, source, plugin_id, origin, skill_id):
    """第一批新增的通用句式；按句式翻译，不依赖精灵 raceId。"""
    global _SEGMENT_ALIVE_OWNER
    text = clause.strip()
    # 普攻/超杀的条件句沿用所属技能的出手时机，只有天命（含「进入战斗时，」前缀）在这里按开战/回合处理
    conditional_text = text
    if source == "legend":
        prefix = re.match(r"^进入战斗时，(?=若)", text)
        if prefix is not None:
            conditional_text = text[prefix.end():]
    else:
        conditional_text = ""
    # 「若携带契约精灵，则在每N个己阵完整回合结束后，令自身与自身的契约精灵中生命比例较低的1位
    # （包含死亡精灵）恢复…，且自身每累计存活M个己阵完整回合，令自身的契约精灵获得1次[X]（可触发K次）」
    # （夏因 6561 天命，U3）：契约判定用 owner.has_contract_or_dead（死亡的契约精灵也保留契约关系），
    # 存活完整回合数改用单位计数器，每满 M 个触发一次、最多 K 次。
    four_turn = re.match(
        r"^若携带契约精灵，则在每(?P<mod>[1-9]\d*)个己阵完整回合结束后，"
        r"令自身与自身的契约精灵中生命比例较低的(?P<count>[1-9])位（包含死亡精灵）恢复(?:自身|其)"
        r"(?P<rate>\d+(?:\.\d+)?)%基础生命值上限的生命值（可触发(?P<heal_limit>\d+)次），"
        r"且自身每累计存活(?P<alive>[1-9]\d*)个己阵完整回合，令自身的契约精灵获得1次"
        r"\[(?P<status>[^\]]+)\]（可触发(?P<status_limit>\d+)次）$", text)
    if four_turn is not None:
        if int(four_turn.group("count")) != 1:
            raise _Reject("契约回血的候选位数")
        triggers = [
            {"when": "完整回合结束后",
             "if": {"event.side": "己阵", "event.team_turns_mod": int(four_turn.group("mod")),
                    "owner.has_contract_or_dead": True},
             "target": "自身及契约精灵生命比例较低1位",
             "limit": {"per_battle": int(four_turn.group("heal_limit"))},
             "do": [{"effect": "回血", "base_hp_rate": float(four_turn.group("rate")) / 100,
                     "revive": True}]},
            {"when": "完整回合结束后",
             "if": {"event.side": "己阵", "owner.alive": True, "owner.has_contract_or_dead": True},
             "target": "自身",
             "do": [{"effect": "改计数", "name": "存活完整回合", "value": 1}]},
        ]
        alive, status_limit = int(four_turn.group("alive")), int(four_turn.group("status_limit"))
        for index in range(1, status_limit + 1):
            triggers.append({
                "when": "完整回合结束后",
                "if": {"event.side": "己阵", "owner.alive": True, "owner.has_contract": True,
                       "owner.counter_eq": {"name": "存活完整回合", "value": alive * index}},
                "target": "自身契约精灵",
                "limit": {"per_battle": 1},
                "do": [{"effect": "加状态", "name": four_turn.group("status"), "charges": 1,
                        "tags": ["灵初", "正面"]}]})
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "携带契约时：每 %d 个己阵完整回合结束（累计）治疗持有者与契约精灵中生命比例较低者并复活契约；"
            "自身每累计存活 %d 个己阵完整回合（死亡不计数）给契约精灵 1 次[%s]，最多 %d 次"
            "（契约判定含死亡精灵，U3；待验证）"
            % (int(four_turn.group("mod")), alive, four_turn.group("status"), status_limit),
            triggers)
    # [危机信号]：持有 N 次，受到伤害后按顺序对敌阵同格单位做第一项能做的。
    # 这里不返回插件：天命「拥有N次[X]」统一由 assemble 走 make_status_effect 生成开战内联词条，
    # 由 plugins/entries/危机信号.json 的插件负责受击后结算。
    crisis = re.match(r"^拥有(\d+)次\[危机信号\]$", text)
    if crisis is not None:
        return None
    # 「每个大回合开始时立刻普攻1次（若在出手时机，星迹黑龙作为契约精灵未被召唤，则无法普攻）」
    # （星迹黑龙 4819 普攻 104819 被动 3；全量技能表实测只有 7 个「断罪神罚」技能号含这句，
    # 见 docs/research/2026-11-17-L0L1实现-插件翻译层说明.md §2）：官方词条与[抢占先机]同义，
    # 直接发该状态（引擎 Engine.begin_round 排立即回合、choose_kind 固定普攻并消耗 1 份）。
    # 括号里的「契约精灵未被召唤则无法普攻」是条件，不建模，只写进 note（待验证）。
    round_normal = re.match(r"^每个大回合开始时立刻普攻1次(（[^）]*）)?$", text)
    if round_normal is not None:
        condition = (round_normal.group(1) or "")[1:-1].strip()
        note = ("发[抢占先机]：大回合开始时立刻普攻 1 次（由 Engine.begin_round 排立即回合、"
                "choose_kind 固定普攻并消耗 1 份）")
        if condition:
            note += "；括号内条件「%s」未建模，按无条件成立处理（待验证）" % condition
        return _batch1_plugin(
            text, plugin_id, origin, source, note,
            [{"when": "大回合开始", "target": "自身",
              "do": [{"effect": "加状态", "name": "抢占先机", "tags": ["灵初", "正面"],
                      "max_stacks": 1}]}])
    # 「若<条件>，则令…获得[A]」（白骑士 7188：条件句里是「第1个大回合开始时」；
    # 也可带前置时机「进入战斗时，」（帝一鸣 7001 之外的 7188/7253 天命））
    conditional_entry = _split_conditional_text(conditional_text)
    if conditional_entry is not None and not re.match(r"^第\d+个大回合开始时，", conditional_entry[1]):
        # 「若…，则…」的通用条件句交给 _translate_raw（含「否则…」与各种条件）；
        # 这里只补条件分支内部另写时机（「第N个大回合开始时」）的写法（白骑士 7188）
        conditional_entry = None
    if conditional_entry is not None:
        condition_text, action, else_action = conditional_entry
        timing = None
        opening = re.match(r"^第(?P<from>\d+)个大回合开始时，(?P<rest>.+)$", action)
        if opening is not None and "获得以下效果" not in opening.group("rest"):
            timing = {"round.gte": int(opening.group("from")), "round.lte": int(opening.group("from"))}
            action = opening.group("rest")
        elif re.match(r"^第(?P<from>\d+)个大回合开始时，获得以下效果[：:]\s*(?P<rest>.+)$", action):
            opening = re.match(r"^第(?P<from>\d+)个大回合开始时，获得以下效果[：:]\s*(?P<rest>.+)$", action)
            timing = {"round.gte": int(opening.group("from")), "round.lte": int(opening.group("from"))}
            action = opening.group("rest")
        elif "第" in action:
            conditional_entry = None
        if conditional_entry is not None and "获得" in action:
            try:
                true_if, false_if = _conditional_conditions(condition_text)
                selector, effects, limits, _alive = _segment(action, "大回合开始" if timing else "开战")
                else_effects = None
                if else_action and false_if:
                    _else_selector, else_effects, else_limits, _alive = _segment(
                        else_action, "大回合开始" if timing else "开战")
                    if else_limits or _else_selector != selector:
                        else_effects = None
            except _Reject:
                true_if, false_if, selector, effects, limits, else_effects = (
                    None, None, None, None, None, None)
            if true_if and effects and not limits:
                condition = dict(true_if)
                if timing is not None:
                    condition.update(timing)
                if _alive:
                    condition["owner.alive"] = True
                branch = {"when": "大回合开始" if timing else "开战",
                          "if": condition, "target": selector, "do": effects}
                triggers = [branch]
                if else_effects is not None:
                    false_condition = dict(false_if) if false_if else None
                    if false_condition:
                        if timing is not None:
                            false_condition.update(timing)
                        triggers.append({"when": branch["when"], "if": false_condition,
                                         "target": selector, "do": else_effects})
                return _batch1_plugin(text, plugin_id, origin, source,
                                      "无时机的天命条件句按进入战斗时翻译（待验证）", triggers)
    # 「若<条件>，则额外令…获得[X]」（帝一鸣 7001 天命：额外令契约精灵获得[终答智慧]）；技能句沿用出手时机
    extra_entry = _COND_EXTRA.match(text) if source == "legend" else None
    if extra_entry is not None:
        try:
            true_if, _false_if = _conditional_conditions(extra_entry.group("condition"))
            selector, effects, limits, _alive = _segment("令%s获得%s" % (extra_entry.group("subject"),
                                                                 extra_entry.group("gain")), "开战")
        except _Reject:
            true_if, selector, effects, limits = None, None, None, None
        if true_if and effects and not limits:
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "无时机的天命条件句按进入战斗时翻译（待验证）",
                                  [{"when": "开战", "if": dict(true_if),
                                    "target": selector, "do": effects}])
    # 「若<条件>，则前N个大回合开始时获得以下效果：…（持续N个X完整回合；若…则强化至持续M个…）」：
    # 先收集条件、时机与持续时间（希里欧斯 7110 天命）
    if source == "legend" and text.startswith("若") and "获得以下效果" in text:
        head_text, note = _split_middle_note(text)
        header, _sep, action = head_text.partition("：")
        separator = _find_top_separator(header, "，则")
        opening = None
        if separator is not None:
            round_text = re.match(r"^第(?P<from>\d+)个大回合开始时获得以下效果$",
                                  header[separator + len("，则"):].strip().replace("前", "第", 1))
            if round_text is not None:
                condition_text = header[len("若"):separator].strip()
                if condition_text:
                    opening = {"condition": condition_text, "from": int(round_text.group("from")),
                               "action": action.strip()}
        notes = []
        if opening is not None and note is not None:
            try:
                notes = _annotations(note)
            except _Reject:
                notes = []
        durations = [value for kind, value in notes if kind == "duration"]
        ignored = [value for kind, value in notes if kind not in ("duration", "column_boost")]
        boosts = [value for kind, value in notes if kind == "column_boost"]
        if opening is not None and len(durations) == 1 and not ignored:
            duration, side = durations[0]
            if side is None:
                raise _Reject("前几个大回合的效果需要写明完整回合的计数方")
            try:
                true_if, _false_if = _conditional_conditions(opening["condition"])
                action = _strip_parentheticals(opening["action"]).strip()
                _action_head, _sep, action_body = action.partition("，")
                selector, effects, limits, _alive = _segment(action_body.strip() or action,
                                                     "完整回合结束后")
            except _Reject:
                true_if, selector, effects, limits = None, None, None, None
            if true_if and effects and not limits:
                if true_if.get("owner.team_sex_count_gte", {}).get("sex") != "女":
                    raise _Reject("前几个大回合的效果只支持女性精灵数量条件")
                n = int(opening["from"])
                enemy_side = side == "敌阵"
                # 每份挂一个独立计时实例（<状态名>·计时），每份各自按「对方完整回合」计时：
                # 效果期间每个对应完整回合结束后各执行一次同句里的效果（希里欧斯 7110 的回血
                # 因此不会重复）；计时实例本身不带 duration，由「独立计时触发」唯一负责倒计时。
                # 计时实例与效果各自独立：实例的名字用首个效果的名字（没有名字时用「效果」）
                first_name = effects[0].get("name")
                timer_name = (first_name if isinstance(first_name, str) and first_name
                              else "效果") + "·计时"
                base_turns = duration["left"]
                boost = boosts[0] if boosts else None
                slot_column = boost["column"] if boost else None
                condition = {"round.lte": n, "owner.alive": True}
                plugin = _batch1_plugin(
                    text, plugin_id, origin, source,
                    "前N个大回合开始时各挂一份「持续N个己阵/敌阵完整回合」的独立计时（[%s]），"
                    "每份在效果期间的每个%s完整回合结束后各触发一次同句里的效果"
                    "（多份各自触发、互不重复）%s（待验证）"
                    % (timer_name, "敌阵" if enemy_side else "己阵",
                       ("；第%d纵列（纵深%d，即最前排，对应格子编号 %s）额外挂一份加长计时"
                        % (slot_column + 1, slot_column,
                           "/".join(str(x) for x in _column_slots(slot_column))))
                       if boost else ""),
                    [{"when": "大回合开始",
                      "if": dict(true_if, **condition),
                      "target": "自身", "do": [
                          {"effect": "加状态", "name": timer_name, "tags": ["灵初", "正面"],
                           "stacks": 1, "slot_boost": (
                               {"params": {"独立计时的完整回合数": boost["left"]},
                                "owner.slot_in": _column_slots(slot_column)}
                               if boost else None),
                           "params": {"独立计时的完整回合数": base_turns},
                           "gain_counter": "获得·" + timer_name.rsplit("·", 1)[0]}]},
                     _timer_trigger(timer_name, side, effects, selector)])
                return plugin
    # 「第1/前N个大回合开始时，获得以下效果：…」（白骑士 7188、白起 7395）：时机与回合号写在正文里，
    # 这里只识别「第N个」形态（获得时机确定），「前N个」还要看后面是不是「持续N个完整回合」
    round_opening = _split_round_head(text)
    if round_opening is not None and round_opening[2]:
        n, rest, _exact_round = round_opening
        try:
            plugin = _translate_raw("第%d个大回合开始时，%s" % (n, rest),
                                    source, plugin_id, origin, skill_id)
        except _Reject:
            plugin = None
        if plugin is not None:
            for item in plugin["triggers"]:
                item.setdefault("if", {}).update({"round.gte": n, "round.lte": n})
            return plugin
    # 「前N个大回合开始时，获得以下效果：<动作>（持续N个己阵/敌阵完整回合）」（元素极 7396 天命）
    per_round = None
    opening = re.match(r"^前(?P<from>\d+)个大回合开始时，获得以下效果[：:]\s*(?P<action>.+)$",
                       text, re.S)
    if opening is not None:
        body, note = _split_middle_note(opening.group("action"))
        if note is not None:
            try:
                notes = _annotations(note)
            except _Reject:
                notes = []
            durations = [value for kind, value in notes if kind == "duration"]
            if len(durations) == 1 and len(notes) == 1:
                duration, side = durations[0]
                per_round = {"from": opening.group("from"), "action": body,
                             "left": duration["left"], "side": side}
    if per_round is not None:
        timing_head, _sep, timing_body = per_round["action"].strip().partition("，")
        per_round_timing = None
        for pattern, when_value in _TIMINGS:
            if pattern.match(timing_head):
                per_round_timing = when_value
                break
        if per_round_timing is not None:
            try:
                selector, effects, limits, alive_owner = _segment(timing_body.strip(),
                                                                  per_round_timing)
            except _Reject:
                selector, effects, limits, alive_owner = None, None, None, False
            if effects and not limits:
                if any(effect.get("effect") not in ("加状态", "加灵盾") for effect in effects):
                    raise _Reject("前N个大回合的效果只支持状态与灵盾")
                n = int(per_round["from"])
                duration = {"unit": "完整回合", "left": per_round["left"]}
                condition = {"round.lte": n}
                if alive_owner:
                    condition["owner.alive"] = True
                gain_status = (effects and effects[0].get("effect") == "加状态"
                               and effects[0]["name"] in INSTANCE_STATUSES)
                if gain_status:
                    # 「前N个大回合各挂一份、持续N个完整回合」的写法（元素极 7396 的[无极灵力]）：
                    # 每份挂一个独立的计时实例（<状态名>·计时，不带 duration），由该状态的词条插件
                    # 在效果期间的每个完整回合结束后逐份发放同句里后面的效果（层数与灵盾）。
                    # 计时实例与层数状态分开，否则多份计时会互相覆盖持续时间。
                    effect = {"effect": "加状态", "name": effects[0]["name"] + "·计时",
                              "tags": ["灵初", "正面"], "stacks": 1,
                              "params": {"独立计时的完整回合数": duration["left"]},
                              "gain_counter": "获得·" + effects[0]["name"]}
                    triggers = [{"when": "大回合开始", "if": condition, "target": selector,
                                 "do": [effect]}]
                else:
                    triggers = [{"when": "大回合开始", "if": condition,
                                 "target": selector, "do": [
                                     dict(effect, duration=dict(duration),
                                          tags=["灵初", "正面"])
                                     if effect.get("effect") == "加状态" else dict(effect)
                                     for effect in effects]}]
                return _batch1_plugin(text, plugin_id, origin, source,
                                      "前N个大回合开始时各挂一份效果；由状态自身按持续N个"
                                      "己阵/敌阵完整回合计时（待验证）", triggers)
    # 「（可触发N次；首次触发时额外令…）」：两次获得的写法（苍芜灵王 6790 类）
    first_extra = re.match(
        r"^(?:(?P<opening>前[1-9]\d*个大回合开始时)，(?:获得以下效果[：:]\s*)?)?"
        r"(?P<gain>(?:令自身|自身)?获得[^（）]+)(?P<note>（[^（）]*）)?"
        r"（可触发(?P<count>\d+)次；首次触发时额外(?P<extra>[^（）]+)）$", text)
    if first_extra is not None:
        if first_extra.group("note"):
            raise _Reject("持续时间的说明未建模")
        timing = "大回合开始" if first_extra.group("opening") else "出手结算后"
        cond = {} if first_extra.group("opening") else _batch1_skill_condition(source, skill_id)
        if first_extra.group("opening"):
            n = int(re.match(r"^前(\d+)个", first_extra.group("opening")).group(1))
            cond = {"round.gte": n, "round.lte": n}
        base = first_extra.group("gain")
        if base.startswith("获得"):
            base = "令自身" + base
        count = int(first_extra.group("count"))
        try:
            selector, effects, limits, _alive = _segment(base, timing)
            extra_selector, extra_effects, extra_limits, _alive = _segment(
                "令自身" + first_extra.group("extra"), timing)
        except _Reject:
            return None
        if limits or extra_limits or not effects or not extra_effects:
            return None
        return _batch1_plugin(text, plugin_id, origin, source,
                              "效果最多触发%d次；首次触发时额外结算一条同类效果（待验证）" % count,
                              [{"when": timing, "if": dict(cond), "target": selector,
                                "limit": {"per_battle": count}, "do": effects},
                               {"when": timing, "if": dict(cond), "target": extra_selector,
                                "limit": {"per_battle": 1}, "do": extra_effects}])
    if source == "ultimate":
        match = re.match(
            r"^出手前，令目标所在纵列所有存活精灵合计获得(\d+)次\[气势之种\]与\[灵盾之种\]"
            r"（分别持续1次受击"
            r"(?:[；;]\s*消耗(?P<cost>\d+)点\[抵抗之力\]\s*[，,]\s*"
            r"效果降低时变为仅获得\[气势之种\])?"
            r"）$", text)
        if match:
            count = int(match.group(1))
            shield = {"effect": "分配状态", "name": "灵盾之种", "count": count,
                      "charges": 1, "tags": ["灵初", "负面"]}
            if match.group("cost") is not None:
                # 88 点整句付一次，挂在会被裁掉的[灵盾之种]上：付不起时只留[气势之种]。
                shield["cost"] = {"kind": "抵抗之力", "value": int(match.group("cost")),
                                  "fallback": {"type": FALLBACK_NONE}}
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "按目标纵列从前到后轮流发放，每种状态各发%d次；每份受击后生效并消耗（待验证）" % count,
                                  [{"when": "出手前", "if": _batch1_skill_condition(source, skill_id),
                                    "target": "目标同纵列所有存活", "do": [
                                        {"effect": "分配状态", "name": "气势之种", "count": count,
                                         "charges": 1, "tags": ["灵初", "负面"]},
                                        shield]}])

        match = re.match(
            r"^出手后，令自身获得自身(\d+(?:\.\d+)?)%基础生命值上限的灵盾值"
            r"（可触发(\d+)次；首次触发时额外令己阵生命值最低的1位存活精灵获得自身"
            r"(\d+(?:\.\d+)?)%基础生命值上限的灵盾值）$", text)
        if match:
            own, extra, first = float(match.group(1)) / 100, int(match.group(2)), float(match.group(3)) / 100
            cond = _batch1_skill_condition(source, skill_id)
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "自身灵盾最多触发%d次；独立的首触发器给己阵当前生命最低存活者同样按施放者基础生命计算的灵盾（待验证）" % extra,
                                  [{"when": "出手结算后", "if": dict(cond), "target": "自身",
                                    "limit": {"per_battle": extra}, "do": [
                                        {"effect": "加灵盾", "base": "owner", "base_hp_rate": own}]},
                                   {"when": "出手结算后", "if": dict(cond),
                                    "target": "己阵存活生命值最低1位", "limit": {"per_battle": 1}, "do": [
                                        {"effect": "加灵盾", "base": "owner", "base_hp_rate": first}]}])

        match = re.match(
            r"^出手后，获得自身100%基础生命值上限的灵盾值（可触发3次）、"
            r"\[集中·全体\]（持续2个敌阵完整回合）、1次\[天权圣令\]$", text)
        if match:
            cond = _batch1_skill_condition(source, skill_id)
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "三项超杀效果分别处理：灵盾最多3次；全体集中和每份天权圣令独立计两个敌阵完整回合（待验证）",
                                  [{"when": "出手结算后", "if": dict(cond), "target": "自身",
                                    "limit": {"per_battle": 3}, "do": [
                                        {"effect": "加灵盾", "base": "owner", "base_hp_rate": 1.0}]},
                                   {"when": "出手结算后", "if": dict(cond), "target": "自身", "do": [
                                        {"effect": "加状态", "name": "集中·全体", "tags": ["正面"],
                                         "max_stacks": 1,
                                         "duration": {"unit": "对方完整回合", "left": 2}}]},
                                   {"when": "出手结算后", "if": dict(cond), "target": "自身", "do": [
                                        {"effect": "加状态", "name": "天权圣令", "tags": ["灵初", "正面"],
                                         "duration": {"unit": "对方完整回合", "left": 2}}]}])

        match = re.match(r"^出手后，获得1次\[苍芜灵力\]（可触发3次）$", text)
        if match:
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "每次超杀建立一份三次受击累计触发容量；累计达到600%倍率时发一次奖励并清零，不保留溢出（待验证）",
                                  [{"when": "出手结算后", "if": _batch1_skill_condition(source, skill_id),
                                    "target": "自身", "do": [
                                        {"effect": "加状态", "name": "苍芜灵力", "charges": 3,
                                         "tags": ["灵初", "正面"]}]}])

        match = re.match(
            r"^出手后，(?P<prior>.*?)(?:，)?(?:并)?令己阵在每个己阵完整回合结束后获得"
            r"(?P<value>\d+)点\[闪避灵力\]（持续3个完整回合，可触发3次）$", text)
        if match:
            triggers = []
            prior = match.group("prior").rstrip("，")
            if prior:
                prior_plugin = _translate_raw("出手后，" + prior, source, plugin_id, origin, skill_id)
                triggers.extend(prior_plugin["triggers"])
            triggers.append({"when": "出手结算后", "if": _batch1_skill_condition(source, skill_id),
                             "target": "自身", "limit": {"per_battle": 3}, "do": [
                                 {"effect": "创建回合资源", "resource": "闪避灵力",
                                  "value": int(match.group("value")), "turns": 3}]})
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "每次触发独立建立一个实例；己阵完整回合结束时加资源，持续3次，最多建立3个实例（待验证）",
                                  triggers)

    if source == "legend":
        match = re.match(
            r"^前3个大回合开始时，献祭自身50万点生命值令敌阵使用的精灵中存活且"
            r"极限战斗力最低的1位获得\[灵力枷锁\]（(?P<note>[^（）]*)）$", text)
        if match:
            notes = _annotations(match.group("note"))
            if not any(kind == "duration" for kind, _ in notes) \
                    or not any(kind == "cost" for kind, _ in notes):
                raise _Reject(match.group("note"))
            selector = "敌阵存活极限战斗力最低1位"
            effect = _status_effect("灵力枷锁", None, None, notes, selector)
            note = "前3个大回合开始时先献祭50万当前生命，最低保留1且不走伤害/灵盾；仅存活生命大于1时对敌阵power_max最低者施加枷锁（待验证）"
            cost = effect.get("cost") or {}
            if "fallback" in cost:
                note += "；抵抗之力不足时按降级族 fallback 处理（待验证）"
            return _batch1_plugin(text, plugin_id, origin, source, note,
                                  [{"when": "大回合开始", "if": {"round.lte": 3, "owner.hp_gt": 1},
                                    "target": selector, "do": [
                                        {"effect": "献祭生命", "value": 500000},
                                        effect]}])

        match = re.match(
            r"^进入战斗时，令自身获得自身100%基础生命值上限的灵盾值，令自身同横排使用的精灵中"
            r"双防最大值最低的其他1位精灵获得\[擎天庇佑\]和\[伤害提升·40%\]"
            r"（需消耗目标220点\[强化之力\]，否则失效）$", text)
        if match:
            # 两个状态各自计一次费 ⇒ 付款额 = 每状态 220 × 状态数（见 _ATLAS_POWER_COST_PER_STATE 的注释）
            atlas_effects = [
                {"effect": "加状态", "name": "擎天庇佑", "tags": ["灵初", "正面"],
                 "record_source": True},
                {"effect": "加状态", "name": "伤害提升", "tags": ["灵初", "正面"],
                  "params": {"value": 0.4}}]
            atlas_cost = _ATLAS_POWER_COST_PER_STATE * len(atlas_effects)
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "开战时双防按超物防、超魔防面板较大值排序；选中目标一次扣 %d 点"
                                  "强化之力（每个状态各 %d 点，共 %d 个状态）后同时获得两种状态、"
                                  "付不起则两个都不发，庇佑记录阿特拉斯来源"
                                  "（每状态各 %d = 合计 %d 属 **B 级推定 + 口径裁定**：r30 八场真机本批无判别力、"
                                  "在「付款方=收件人」前提下 320 池也没落，440 只是其中一种解释；"
                                  "「施放者付但 320 未生效」与「效果降低时失效」都未排除，待池 ≥440 正样本；"
                                  "见 docs/research/2026-11-17-926761按状态计费-实现说明.md）"
                                  % (atlas_cost, _ATLAS_POWER_COST_PER_STATE, len(atlas_effects),
                                     _ATLAS_POWER_COST_PER_STATE, atlas_cost),
                                  [{"when": "开战", "target": "自身", "do": [
                                      {"effect": "加灵盾", "base": "owner", "base_hp_rate": 1.0}]},
                                   {"when": "开战",
                                    "target": "自身同横排使用的精灵中双防最大值最低的其他1位精灵", "do": [
                                      {"effect": "付费后执行", "kind": "强化之力", "value": atlas_cost,
                                       "effects": atlas_effects}]}])

        match = re.match(
            r"^进入战斗时，令自身获得自身200%基础生命值上限的灵盾值，令自身同横排使用的精灵中"
            r"双防最大值最低的其他1位精灵获得自身100%基础生命值上限的灵盾值，防暴率提升200%"
            r"（持续1个大回合），\[伤害提升·40%\]（需消耗目标220点\[强化之力\]，否则失效）$", text)
        if match:
            # 20261120 新文本（926761 重构）：3 项目标效果共用**单次** 220 点强化之力付费，
            # 与旧文本的「每个状态各 220」不同（旧文本仍走上面的分支，保持不变）
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "开战时按双防最大值（超物防/超魔防较大值）给同横排其他 1 位队友发 100% 施放者基础生命的灵盾、"
                "200% 防暴率提升（持续 1 个大回合）与[伤害提升·40%]；三项共用**单次** 220 点强化之力，"
                "付不起则三项都不发（待验证）",
                [{"when": "开战", "target": "自身", "do": [
                    {"effect": "加灵盾", "base": "owner", "base_hp_rate": 2.0}]},
                 {"when": "开战",
                  "target": "自身同横排使用的精灵中双防最大值最低的其他1位精灵", "do": [
                      {"effect": "付费后执行", "kind": "强化之力", "value": 220, "effects": [
                          {"effect": "加灵盾", "base": "owner", "base_hp_rate": 1.0},
                          {"effect": "加状态", "name": "防暴率提升", "tags": ["灵初", "正面"],
                           "params": {"value": 2.0},
                           "duration": {"unit": "大回合", "left": 1}},
                          {"effect": "加状态", "name": "伤害提升", "tags": ["灵初", "正面"],
                           "params": {"value": 0.4}}]}]}])

        if text == "进入战斗时，令己阵所有精灵获得[轮回跃境]":
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "开战时给己阵存活单位发放；首次死亡收魂时由通灵师运行时结算该状态（待验证）",
                                  [{"when": "开战", "target": "己阵全体", "do": [
                                      {"effect": "加状态", "name": "轮回跃境", "tags": ["灵初", "正面"]}]}])

    if source == "ultimate" and text == "辅助己阵所有精灵，获得1次[暴击蓄力·40%]":
        return _batch1_plugin(text, plugin_id, origin, source,
                              "辅助超杀不做目标选择或伤害结算；出手前给己阵所有存活精灵各一份40%暴击蓄力（待验证）",
                              [{"when": "出手前", "if": _batch1_skill_condition(source, skill_id),
                                "target": "己阵全体", "do": [
                                    {"effect": "加状态", "name": "暴击蓄力", "charges": 1,
                                     "tags": ["灵初", "正面"], "params": {"value": 0.4}}]}])
    return None


def _count_gain_note(note, param_value):
    """「（至多提升N点；持续…）」→ (份数上限, 持续时间)；认不出时抛 _Reject。"""
    cap, duration = None, None
    for item in re.split(r"[，；]", note or ""):
        item = item.strip()
        if not item:
            continue
        boost = re.match(r"^至多提升(\d+(?:\.\d+)?)点$", item)
        if boost is not None and param_value:
            cap = int(float(boost.group(1)) // param_value)
            continue
        for pattern, unit, side in _DURATIONS:
            m = pattern.match(item)
            if m:
                duration = {"unit": unit, "left": int(m.group(1))}
                break
        else:
            raise _Reject(item)
    return cap, duration


def _count_gain_effect(token, note):
    """「N次[X·参数]（至多提升M点；持续…）」→ 按数量逐份发放的积木参数。"""
    base = _entry_token_effect(token)
    param_value = (base.get("params") or {}).get("value")
    cap, duration = _count_gain_note(note, param_value)
    effect = {"effect": "按数量加状态", "name": base["name"]}
    if "tags" in base:
        effect["tags"] = base["tags"]
    if "params" in base:
        effect["params"] = base["params"]
    if duration is not None:
        effect["duration"] = duration
    if cap is not None:
        effect["cap"] = cap
    return effect


# 「在竞技场、排位赛和玩家pk等竞技玩法中，令自身获得[竞技专精]状态」（愚者 6482）等场景专属状态：
# 与词条[竞技模式]同口径，只在对应场景字段为 true 时开战发放（试用、PVE、PVP 各自取用）。
_SCENE_MODE_CLAUSES = (
    (re.compile(r"^在竞技场、排位赛和玩家pk等竞技玩法中，令自身获得\[竞技专精\]状态$"),
     "pvp", "竞技专精", "竞技场、排位赛和玩家pk等竞技玩法"),
    (re.compile(r"^在精英狩猎等精英玩法中，令自身获得\[狩猎专精\]状态$"),
     "elite_hunt", "狩猎专精", "精英狩猎等精英玩法"),
)
# 「（灵初妮卡）每次出手前，每有1位[X]存活，获得N次[Y]（持续…）」（妮卡 6780 天命）
_EVERY_STATUS_GAIN = re.compile(
    r"^(?:\S*?)每次出手前，每有1位\[(?P<status>[^\]]+)\]存活，(?:令自身)?获得(?P<gain>\[[^\]]+\])"
    r"(?:（(?P<note>[^（）]*)）)?$")
# 「敌阵每有1位无法行动的精灵就令自身获得1次[X]（至多提升M点；持续…）」（龙尊 7134 超杀）
_EVERY_NO_ACTION_GAIN = re.compile(
    r"^(?:出手前，)?敌阵每有1位无法行动的精灵就令自身获得(?:1次)?(?P<gain>\[[^\]]+\])"
    r"(?:（(?P<note>[^（）]*)）)?$")


def _translate_batch2_clause(clause, source, plugin_id, origin, skill_id):
    """第 2 批 C1 新增的通用句式；按句式翻译，不依赖精灵 raceId。"""
    text = clause.strip()
    for pattern, field, status, label in _SCENE_MODE_CLAUSES:
        if pattern.match(text):
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "与词条[竞技模式]同口径：只在 scene.%s 为 true 的%s中开战发放[%s]（试用、PVE 与 PVP 不发；待验证）"
                % (field, label, status),
                [{"when": "开战", "if": {"scene." + field: True}, "target": "自身",
                  "do": [{"effect": "加状态", "name": status, "tags": ["灵初", "正面"]}]}])
    every_status = _EVERY_STATUS_GAIN.match(text)
    if every_status is not None:
        # 「每有1位[X]存活，获得N次[Y]」：每次出手前按存活持有者数量逐份发放（妮卡 6780 天命）
        effect = _count_gain_effect(every_status.group("gain"), every_status.group("note"))
        effect["count_status"] = every_status.group("status")
        cond = {"actor.is_owner": True}
        if source in ("normal", "ultimate"):
            cond["skill.kind"] = source
        return _batch1_plugin(text, plugin_id, origin, source,
                              "每次出手前按己阵存活且持有[%s]的数量逐份发放（同值限时状态各存一份、汇总相加；待验证）"
                              % every_status.group("status"),
                              [{"when": "出手前", "if": cond, "target": "自身", "do": [effect]}])
    every_no_action = _EVERY_NO_ACTION_GAIN.match(text)
    if every_no_action is not None:
        # 「敌阵每有1位无法行动的精灵就令自身获得1次[X]（至多提升M点）」（龙尊 7134 超杀）
        effect = _count_gain_effect(every_no_action.group("gain"), every_no_action.group("note"))
        effect["count_no_action"] = "敌阵"
        cond = {"actor.is_owner": True}
        if source in ("normal", "ultimate"):
            cond["skill.kind"] = source
        return _batch1_plugin(text, plugin_id, origin, source,
                              "出手前按敌阵存活且带有无法行动状态的数量逐份发放（份数取「至多提升」换算的上限；待验证）",
                              [{"when": "出手前", "if": cond, "target": "自身", "do": [effect]}])
    return _translate_batch3_clause(clause, source, plugin_id, origin, skill_id)


# ---- 第 2 批 C2 新增句式 ----
# 正文里的精灵名 → 本体 raceId（只用于条件与选择器，不按 raceId 特判效果）
def _spirit_races(name):
    return _SPIRIT_RACES.get(name)


def _race_of_plugin(plugin_id):
    """「子句:<raceId>:<技能类别>:<序号>」→ (raceId,)；认不出时返回 None。"""
    if not isinstance(plugin_id, str):
        return None
    parts = plugin_id.split(":")
    if len(parts) < 3 or parts[0] != "子句":
        return None
    try:
        return (int(parts[1]),)
    except ValueError:
        return None


# 「若己阵使用了灵初王者龙炎，则令双方获得[女仆助力·茜茜]（持续1个大回合）」（茜茜 7156 天命）
_USE_ALLY_CLAUSE = re.compile(r"^(?:进入战斗时，)?若己阵使用了(?P<name>[^，]+)，则令双方获得(?P<gain>.+)$")
# 「若契约精灵是灵初奇迹五王，则额外令其获得1次[回气储备]（需消耗目标220点[强化之力]，否则失效）」
_CONTRACT_RACE_BOOST = re.compile(r"^若契约精灵是(?P<name>[^，]+)，则额外(?P<action>.+)$")
# 「己阵存活的神召唤师、超级英雄、灵初金玉、灵初药郎、灵初青云获得[X]」（满月 6789 天命）
_ALIVE_JOBS_GAIN = re.compile(r"^令己阵存活的(?P<names>.+?)获得(?P<gain>.+)$")
# 「灵初亚咪获得1层[奥秘灵力]」（同一支句里两条时机用「或」并列）
_EITHER_TIMING = re.compile(r"^(?P<first>敌阵精灵出手后)或(?P<second>死亡后)，(?P<action>.+)$")
# 「灵初亚咪获得N层[X]（每种神属性的精灵每个大回合可触发1次）」
_LAYER_GAIN = re.compile(r"^(?:\S*?)获得(?P<count>\d+)层(?P<gain>\[[^\]]+\])"
                         r"（(?P<note>[^（）]*)）$")
# 「出手前，若敌阵的存活精灵中没有被自身克制的属性，则令自身变为克制敌阵存活精灵中极限战斗力最低1位的属性（持续1次出手）」
_NO_RESTRAINED_SWITCH = re.compile(
    r"^出手前，若(?P<condition>[^，]+)，则令自身变为(?P<target>[^（）]+)"
    r"（持续(?P<left>\d+)次出手）$")
# 「灵初妮卡每次出手前，每有1位[守护骑士]存活，获得…」的精灵名前缀
_EVERY_ACTOR_PREFIX = re.compile(r"^\S*?每次出手前，")
# 「（灵初妮卡）每次出手前」句里「获得[固伤提升·2000]（持续1次出手）」的份数上限
# 「1次[冥翼诅咒]（部分未翻译）」这类只写获得的片段
_GAIN_ONLY = re.compile(r"^(?P<count>\d+次|(?P<layers>\d+)层)?(?P<gain>\[[^\]]+\])$")


def _job_or_race_effect(names, gain):
    """「己阵存活的神召唤师、超级英雄、灵初金玉、灵初药郎、灵初青云」→ (选择器, 附加条件)。

    神召唤师、超级英雄按图鉴职业编号识别（26/36、29/39，见 CLAUDE.md「官方职业与属性编号」）；
    金玉 6547、药郎 6995、青云 7094 按本体 raceId 常量（规格 2026-10-08 指定）。
    """
    jobs, races, labels = [], [], []
    for piece in names.split("、"):
        piece = piece.strip()
        races_of = _spirit_races(piece)
        if races_of is not None:
            races.extend(races_of)
            labels.append(piece)
        elif piece == "神召唤师":
            jobs.extend((26, 36))
            labels.append(piece)
        elif piece == "超级英雄":
            jobs.extend((29, 39))
            labels.append(piece)
        else:
            return None, None, None
    return {"jobs": sorted(set(jobs)), "races": sorted(set(races))}, labels, names


def _translate_batch3_clause(clause, source, plugin_id, origin, skill_id):
    """第 2 批 C2 的通用句式统一走 `_translate_raw_c2`（见 `_translate` 开头的分派）。"""
    return _translate_raw_c2(clause.strip(), source, plugin_id, origin, skill_id)


# ---- 第 3 批 D1（8 只）新增句式 ----
# 「己阵精灵触发[生灵赐福]后，存活的灵初女娲获得[隐身]（持续2个完整回合，可叠加）」（女娲 6643 天命）：
# 消耗[生灵赐福]的精灵会一并获得一份同名标记状态，这里用「获得状态后 + 事件状态名」接住那次触发
_TRIGGER_GAIN = re.compile(
    r"^(?P<side>己阵|敌阵)精灵触发(?:(?P<times>\d+)次)?\[(?P<status>[^\]]+)\]后，"
    r"(?:令)?存活的(?P<name>\S+?)获得(?P<gain>(?:\d+次)?\[[^\]]+\])"
    r"(?:（(?P<note>[^（）]*)）)?$")
# 「出手后，令自身同横排生命值上限最高的1位存活精灵获得[影月幽华]
# （持续x个敌阵完整回合；x=己阵拥有[免疫之力]的精灵数量）」（影月 6989 超杀 / 天命）
_YINGYUE_GAIN = re.compile(
    r"^(?P<timing>出手后|前(?P<rounds>\d+)个大回合开始时)，"
    r"令自身同横排生命值上限最高的(?P<count>[1-9])位存活精灵获得(?P<gain>\[[^\]]+\])"
    r"（持续(?P<left>x|\d+)个(?P<side>己阵|敌阵)完整回合"
    r"(?:；x=(?P<from_side>己阵|敌阵)拥有\[(?P<from_status>[^\]]+)\]的精灵数量)?）$")
# 「优先攻击敌阵带有[X]的精灵，攻击带有[X]的精灵时无视其N%防御且不会触发格挡」（撼空龙皇 7257 天命）
_TARGET_STATUS_DAMAGE = re.compile(
    r"^优先攻击敌阵带有\[(?P<status>[^\]]+)\]的精灵，攻击带有\[(?P=status)\]的精灵时"
    r"无视其(?P<rate>\d+(?:\.\d+)?)%防御且不会触发格挡$")
# 「出手前，令敌阵生命值上限最高N位存活精灵获得[X]（下1次死亡后解除）」（撼空龙皇 7257 超杀）
_ENEMY_HP_MARK = re.compile(
    r"^出手前，令敌阵生命值上限最高(?P<count>[1-9])位存活精灵获得(?P<gain>\[[^\]]+\])"
    r"（下1次死亡后解除）$")
# 站位选项：第N纵列生效的选项（第 1 或第 2 纵列、第 3 纵列），第 2 个大回合获得另一个选项
# 原文写法是「第1或第2纵列」，两处都带「第」
_POSITION_OPTION_HEAD = re.compile(
    r"^第1个大回合开始时，根据自身的站位获得额外效果：\n"
    r"第(?P<cols>[1-9](?:或第?[1-9])*)纵列：(?P<action>.+)$")
_POSITION_OPTION_LINE = re.compile(r"^第(?P<cols>[1-9](?:或第?[1-9])*)纵列：(?P<action>.+)$")
# 「第2个大回合开始时，获得上述效果中未获得的选项」：效果已由上面各选项句的「第 2 大回合」触发器实现
_POSITION_OPTION_TAIL = "第2个大回合开始时，获得上述效果中未获得的选项"


def _position_columns(text):
    """「1或第2」这类纵列写法 → 纵列编号列表（两处「第」可有可无）。"""
    return [int(part) for part in re.findall(r"[1-9]", text)]


def _position_slots(columns):
    """纵列编号列表 → 格子编号列表（第 N 纵列 = 纵深 N−1，格子 3(N−1)…3(N−1)+2）。"""
    slots = []
    for column in columns:
        slots.extend(_column_slots(column - 1))
    return slots


def is_position_option_clause(text):
    """「第N纵列：<动作>」这类站位选项句（含带表头的那一条），供装配处识别同组写法。"""
    text = (text or "").strip()
    return _POSITION_OPTION_HEAD.match(text) is not None or _POSITION_OPTION_LINE.match(text) is not None


def is_position_option_tail(text):
    """「第2个大回合开始时，获得上述效果中未获得的选项」：效果已由各选项句的第 2 回合触发器实现。"""
    return (text or "").strip() == _POSITION_OPTION_TAIL


def _position_option_effects(action):
    """站位选项的动作 → (选择器, 积木列表)；认不出时抛 _Reject。"""
    boost = re.match(r"^超杀的攻击伤害倍率永久提升(\d+(?:\.\d+)?)%$", action)
    if boost is not None:
        # 「超杀的攻击伤害倍率永久提升300%」（炎龙侠 7004 天命第 3 纵列）：每段倍率永久 +300 个百分点
        return "自身", [{"effect": "提升技能倍率", "kind": "ultimate",
                         "value": float(boost.group(1)) / 100}]
    selector, effects, limits, _alive = _segment(action, "大回合开始")
    if limits or not effects:
        raise _Reject("站位选项的动作说明")
    return selector, effects


def _position_option_plugin(text, columns, action, plugin_id, origin, source):
    """「第N纵列：<动作>」→ 第 1 大回合按纵列生效、第 2 大回合按未列出的纵列生效（另一个选项）。

    官方原文在同一条天命里写「第1个大回合开始时，根据自身的站位获得额外效果：第1或第2纵列：A；
    第3纵列：B；第2个大回合开始时，获得上述效果中未获得的选项」，两句话各自给出同一个「第 2 大回合」
    触发器，合起来正好覆盖两个选项（炎龙侠 7004 天命，待验证）。
    """
    try:
        selector, effects = _position_option_effects(action)
    except _Reject:
        return None
    if any(column not in (1, 2, 3) for column in columns):
        raise _Reject("站位选项的纵列编号")
    own_slots = _position_slots(columns)
    other_slots = _position_slots([column for column in (1, 2, 3) if column not in columns])
    triggers = []
    for round_number, slots in ((1, own_slots), (2, other_slots)):
        if round_number == 2 and not slots:
            continue
        triggers.append({"when": "大回合开始",
                         "if": {"round.gte": round_number, "round.lte": round_number,
                                "owner.slot_in": slots},
                         "target": selector, "do": [dict(effect) for effect in effects]})
    return _batch1_plugin(
        text, plugin_id, origin, source,
        "按 0 基纵列编号（第 N 纵列 = 纵深 N−1，格子 %s）判定：第 1 大回合满足纵列条件时生效，"
        "第 2 大回合获得未列出的那个选项（只取与上式互补的格子编号 %s）（待验证）"
        % ("/".join(str(slot) for slot in own_slots), "/".join(str(slot) for slot in other_slots)),
        triggers)


def _translate_batch4_clause(clause, source, plugin_id, origin, skill_id):
    """第 3 批 D1 新增句式；按句式翻译，不依赖精灵 raceId。"""
    text = clause.strip()
    # ---- 站位选项（炎龙侠 7004 天命）----
    head = _POSITION_OPTION_HEAD.match(text)
    if head is not None:
        columns = _position_columns(head.group("cols"))
        plugin = _position_option_plugin(text, columns, head.group("action"), plugin_id, origin, source)
        if plugin is not None:
            return plugin
    elif _POSITION_OPTION_LINE.match(text) is not None and source == "legend":
        line = _POSITION_OPTION_LINE.match(text)
        columns = _position_columns(line.group("cols"))
        plugin = _position_option_plugin(text, columns, line.group("action"), plugin_id,
                                         origin, source)
        if plugin is not None:
            return plugin
    # ---- 撼空龙皇 7257 天命：攻击带有[断业标记]的精灵时无视防御且不触发格挡 ----
    status_damage = _TARGET_STATUS_DAMAGE.match(text)
    if status_damage is not None and source == "legend":
        status = status_damage.group("status")
        rate = float(status_damage.group("rate")) / 100
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "开战挂两条条件修正：攻击目标是带有[%s]的精灵时，核心伤害里受击方有效防御 ×(1−%g)，"
            "且本次攻击不做格挡判定、不消耗[格挡之力]（选目标偏好由装配处写成 target_rule「优先状态」）（待验证）"
            % (status, rate),
            [{"when": "开战", "target": "自身", "do": [
                {"effect": "条件修正", "key": "无视防御", "value": rate,
                 "when": {"target.status": status}},
                {"effect": "条件修正", "key": "无视格挡", "value": 1.0,
                 "when": {"target.status": status}}]}])
    # ---- 撼空龙皇 7257 超杀：出手前给敌阵生命上限最高的 N 位挂「死亡即解除」的标记 ----
    hp_mark = _ENEMY_HP_MARK.match(text)
    if hp_mark is not None:
        effect = _entry_token_effect(hp_mark.group("gain"))
        effect.setdefault("params", {})["remove_on_death"] = True
        condition = {"actor.is_owner": True}
        if source in ("normal", "ultimate"):
            condition["skill.kind"] = source
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "出手前给敌阵生命值上限最高的 %s 位存活单位挂一份「下 1 次死亡后解除」的标记（引擎在单位死亡时移除）；"
            "引擎先选目标再触发「出手前」，本次出手的攻击目标不会因为这个新标记改变（保持引擎现有顺序，待验证）"
            % hp_mark.group("count"),
            [{"when": "出手前", "if": condition,
              "target": "敌阵生命值上限最高%s位存活精灵" % hp_mark.group("count"),
              "do": [effect]}])
    # ---- 影月 6989：同横排生命值上限最高的 1 位获得[影月幽华]（独立计时实例）----
    yingyue = _YINGYUE_GAIN.match(text)
    if yingyue is not None:
        timer = yingyue.group("gain").strip("[]") + "·计时"
        effect = {"effect": "加状态", "name": timer, "tags": ["灵初", "正面"], "stacks": 1}
        if yingyue.group("left") == "x":
            if yingyue.group("from_status") is None:
                raise _Reject("持续时间的 x 没有说明来源")
            # 「x=己阵拥有[免疫之力]的精灵数量」：发放时按己阵存活且持有该状态的数量填参数，0 时不发
            effect["params_from_count"] = {"status": yingyue.group("from_status"),
                                           "field": "独立计时的完整回合数",
                                           "side": yingyue.group("from_side")}
        else:
            effect["params"] = {"独立计时的完整回合数": int(yingyue.group("left"))}
        selector = "自身同横排生命值上限最高%s位" % yingyue.group("count")
        if yingyue.group("timing") == "出手后":
            condition = {"actor.is_owner": True}
            if source in ("normal", "ultimate"):
                condition["skill.kind"] = source
            when = "出手结算后"
            note = "出手后给同横排生命上限最高的 1 位存活单位挂一份独立计时实例（[%s]），" % timer
        else:
            when = "大回合开始"
            condition = {"round.lte": int(yingyue.group("rounds"))}
            note = "前 %s 个大回合开始时各挂一份独立计时实例（[%s]），" % (yingyue.group("rounds"), timer)
        note += "每份在持有者的每个%s完整回合结束后由词条插件逐份结算并倒计时（待验证）" % yingyue.group("side")
        if yingyue.group("from_status") is not None:
            note += "；「x=己阵拥有[%s]的精灵数量」在发放时计算，数量为 0 时不发放（待验证）" % (
                yingyue.group("from_status"))
        return _batch1_plugin(text, plugin_id, origin, source, note,
                              [{"when": when, "if": condition, "target": selector, "do": [effect]}])
    # ---- 女娲 6643：己阵精灵触发[生灵赐福]后的反应 ----
    trigger_gain = _TRIGGER_GAIN.match(text)
    if trigger_gain is not None and trigger_gain.group("status") == "生灵赐福":
        side = trigger_gain.group("side")
        gain = trigger_gain.group("gain")
        # 「存活的灵初女娲」：原句按名字点名，按本体 raceId 常量加一条 owner.race_in 条件
        # （契约继承时插件会被复制到契约精灵身上，靠这条条件仍然只认本体自己）
        condition = {"event.status": "生灵赐福", "target.side": side}
        races = _spirit_races(trigger_gain.group("name"))
        if races:
            condition["owner.race_in"] = list(races)
        if trigger_gain.group("times") is not None:
            # 「己阵精灵触发3次[生灵赐福]后，存活的灵初女娲获得2次[连携]」：累计 3 次触发、整场一次
            times = int(trigger_gain.group("times"))
            effect = _extra_action_token(gain)
            return _batch1_plugin(
                text, plugin_id, origin, source,
                "每有一位%s精灵触发[生灵赐福]就累计 1 次（按事件状态名接住那次触发），"
                "累计满 %d 次时给持有者 %s（整场一次）（待验证）"
                % (side, times, gain),
                [{"when": "获得状态后", "if": dict(condition),
                  "target": "己阵存活持有者", "do": [
                      {"effect": "按次数触发", "name": "生灵赐福触发", "count": times,
                       "max_triggers": 1, "effects": [effect]}]}])
        # 「存活的灵初女娲获得[隐身]（持续2个完整回合，可叠加）」：每次触发立即获得一份[隐身]，
        # 持续 2 个完整回合（双方完整回合都计）；「可叠加」= 每份各自计时，多份时持续到最晚到期的那份
        note = trigger_gain.group("note") or ""
        if "可叠加" not in note or "完整回合" not in note:
            raise _Reject("触发后获得状态的说明")
        turns = int(re.search(r"持续(\d+)个完整回合", note).group(1))
        name = gain.strip("[]")
        return _batch1_plugin(
            text, plugin_id, origin, source,
            "每有一位%s精灵触发[生灵赐福]，持有者立即获得一份[%s]，持续 %d 个完整回合（双方完整回合都计）；"
            "多份各自计时（待验证）" % (side, name, turns),
            [{"when": "获得状态后", "if": dict(condition),
              "target": "己阵存活持有者", "do": [
                  {"effect": "加状态", "name": name, "tags": ["正面"],
                   "duration": {"unit": "双方完整回合", "left": turns}}]}])
    return None


# 「出手前，令自身…获得[X]（持续1次攻击）」：X 的词条在「出手前」封顶倍率，但单位开战已静态绑定该词条，
# 本次出手前钩子里词条先于发放它的子句结算、看不到刚获得的状态。发放给自身时在同一子句里补一条
# 立即生效的触发器（与词条用同一个「本次出手已检查」标记互斥，谁先结算谁生效）：
# [焚烬封魔]（炎龙侠 7004 超杀「焚烬封魔矢」）因此作用于发放它的这次超杀本身（待验证）
_ATTACK_SCOPED_IMMEDIATE = {
    "焚烬封魔": ("焚烬本次出手", [
        {"effect": "改计数", "name": "焚烬降低倍率", "value": 0, "set": True},
        {"effect": "倍率封顶", "cap": 1.0, "counter": "焚烬降低倍率"},
        {"effect": "改计数", "name": "焚烬本次出手", "value": 1, "set": True}]),
}


def _attach_attack_scoped_immediate(plugin):
    if not plugin:
        return plugin
    extra, names = [], set()
    for trig in plugin.get("triggers") or []:
        if trig.get("when") != "出手前" or not str(trig.get("target", "")).startswith("自身"):
            continue
        for effect in trig.get("do") or []:
            spec = _ATTACK_SCOPED_IMMEDIATE.get(effect.get("name")) if effect.get("effect") == "加状态" else None
            if spec is None:
                continue
            marker, effects = spec
            names.add(effect["name"])
            condition = dict(trig.get("if") or {})
            condition["owner.counter_lt"] = {"name": marker, "value": 1}
            extra.append({"when": "出手前", "if": condition, "target": "自身",
                          "do": [dict(item) for item in effects]})
    if extra:
        plugin["triggers"] = list(plugin["triggers"]) + extra
        plugin["note"] = plugin.get("note", "") + "；发放给自身的[%s]立即作用于本次出手（待验证）" % "、".join(sorted(names))
    return plugin


def _translate(clause, source, plugin_id, origin, skill_id, leftovers=None):
    """翻译子句；发放「持续1次攻击」类状态给自身时补上本次出手立即生效的触发器。"""
    plugin = _translate_inner(clause, source, plugin_id, origin, skill_id, leftovers)
    if plugin is not None and _NOT_MORPHED_BLOCKS:
        # 「无法被变身精灵使用」：整句的全部触发器都加「持有者不在变身状态」的条件（F 系列 S2）。
        del _NOT_MORPHED_BLOCKS[:]
        for trigger in plugin["triggers"]:
            trigger.setdefault("if", {})["owner.morphed"] = False
        plugin["note"] = (plugin.get("note") or "") + \
            "；「无法被变身精灵使用」按持有者处于变身状态（[变身]或[变身契约]）时不触发（F 系列 S2，待验证）"
    return _attach_attack_scoped_immediate(plugin)


def _translate_inner(clause, source, plugin_id, origin, skill_id, leftovers=None):
    """翻译子句并附上本批明确忽略的状态说明。"""
    special = _translate_batch4_clause(clause.strip(), source, plugin_id, origin, skill_id)
    if special is not None:
        return special
    special = _translate_raw_c2(clause.strip(), source, plugin_id, origin, skill_id, leftovers)
    if special is not None:
        return special
    special = _translate_batch1_clause(clause, source, plugin_id, origin, skill_id)
    if special is not None:
        return special
    special = _translate_batch2_clause(clause, source, plugin_id, origin, skill_id)
    if special is not None:
        return special
    boost = _translate_boost_clause(clause, source, plugin_id, origin, skill_id, leftovers)
    if boost is not None:
        return boost
    plugin = _translate_raw(clause, source, plugin_id, origin, skill_id, leftovers)
    if (plugin is not None and "[集中·全体]" in clause
            and "自身生命值低于生命值上限的50%时移除" in clause):
        plugin["note"] += "；[集中·全体]低生命移除条件未建模，按永久状态处理"
    return plugin
