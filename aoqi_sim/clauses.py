"""技能子句翻译器：把固定句式的子句翻成插件触发器（设计见 docs/superpowers/specs/2026-10-03-clause-translator-design.md）。

只翻译能确定含义的写法：子句中任何一部分不认识，整条返回 None，留在「未建模」里，不猜测。
翻译结果一律标为「待验证」。
"""
import re
import copy

from .skills import PARAM_SCALE, parse_param
from .jobs import BASE_JOBS
from .mods import ULTIMATE_COUNTER
from .status import VALUE_KEYED

# 「出手后」映射到引擎的「出手结算后」：基础气势（超杀清零）与「持续N次出手」的递减都在「出手后」钩子之后，
# 技能文字里的出手后效果应在它们之后生效（与雷 race6986 的处理一致）。
# 「通灵后」由重放识别出通灵事件后触发引擎时机「通灵」（见 aoqi_sim/replay.py 的 psychic_events）。
_TIMINGS = (
    (re.compile(r"^首次死亡后$"), "首次死亡"),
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
    ("令灵初正理获得", "自身"),
    ("灵初金玉获得", "自身"),
    ("令自身与自身存活的契约精灵获得", "自身及契约精灵"),
    ("令身前相邻站位的女性精灵获得", "身前相邻女性"),
    ("令敌阵同横排双攻最大值最高的1位精灵获得", "敌阵同横排双攻最高"),
    ("令目标同横排生命上限最低且存活的1位精灵获得", "目标同横排生命上限最低1位"),
    ("令自身同横排生命值上限最高的1位存活精灵获得", "自身同横排生命值上限最高1位"),
    ("令自身的赋能目标获得", "赋能目标"),
    ("令其获得", "赋能目标"),
    ("令敌阵下1位出手的精灵获得", "敌阵下1位出手"),
    ("令敌阵与自身站位相同的精灵获得", "敌阵与自身同站位"),
    ("令敌阵首位精灵获得", "敌阵首位"),
    ("令目标所在横排双攻最大值最高的1位精灵获得", "目标所在横排双攻最高1位"),
    ("令目标同横排气势最高的1位存活精灵获得", "目标同横排气势最高1位"),
    ("令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得", "同横排双防最大值最低其他1位"),
    ("令敌阵使用的精灵中存活且极限战斗力最低的1位获得", "敌阵存活极限战斗力最低1位"),
    ("令己阵生命值上限最高的2位精灵获得", "己阵生命值上限最高2位"),
    ("令自身与同横排生命值最低1位其他精灵获得", "自身与己阵同行生命值最低其他1位"),
    ("令己阵各横排首位精灵获得", "己阵各横排首位"),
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
    return selector, None


def _trigger_target(when, cond, selector, effects):
    target, filt = _target_filter(selector)
    trigger = {"when": when, "if": dict(cond), "target": target, "do": effects}
    if filt is not None:
        trigger["filter"] = filt
    return trigger


_HEAL = re.compile(
    r"^恢复(?:自身)?(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值|"
    r"基础生命(?:值)?上限(\d+(?:\.\d+)?)%的生命值)$")
_LOWEST_HEALTH_HEAL = re.compile(
    r"^令己阵生命值最低的([1-9])位(?:存活|（包含死亡精灵）)?精灵恢复自身"
    r"(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的生命值|基础生命(?:值)?上限(\d+(?:\.\d+)?)%的生命值)$")
_LOWEST_HEALTH_SHIELD = re.compile(
    r"^令己阵生命值最低的([1-9])位(?:存活)?精灵获得自身(\d+(?:\.\d+)?)%基础生命值上限的灵盾值$")
_SHIELD = re.compile(
    r"^(?:获得)?(?:自身)?(?:(\d+(?:\.\d+)?)%基础生命(?:值)?上限的灵盾(?:值)?|"
    r"基础生命值上限(\d+(?:\.\d+)?)%的灵盾(?:值)?)$")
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
    r"^令(?P<subject>目标与目标身后且相邻1位精灵|目标|自身|%s)(?:降低|减少)气势(?P<value>\d+)点$" %
    "|".join(re.escape(subject) for subject, _ in _ENEMY_ROW_SUBJECTS))
_LOWER_VIGOUR_SELECTORS = dict(_ENEMY_ROW_SUBJECTS + (("目标与目标身后且相邻1位精灵", "目标与身后相邻1位"),))
_VIGOUR = re.compile(r"^(?:(\d+)点气势|气势(\d+)点)$")
_PSYCHIC_SOUL_GAIN = re.compile(r"^(\d+)点通灵之魂$")
_DODGE_SOUL_GAIN = re.compile(r"^(?:令己阵)?获得(\d+)点\[闪避灵力\]$")
_PSYCHIC_SOUL_LOSS = re.compile(r"^降低敌阵(\d+)点通灵之魂$")
_PSYCHIC_SOUL_ABSORB = re.compile(r"^吸收敌阵(\d+)点通灵之魂$")
_ENTRY = re.compile(r"^(?:(\d+)次)?\[([^\]·]+)(?:·([^\]]+))?\]$")
# 「获得暴击率永久提升20%」：特殊属性提升有时不写方括号（究 927319 第 4 条），「永久」写在属性名之后
_BARE_STAT = re.compile(r"^([\u4e00-\u9fa5]+?提升)(?:永久)?(\d+(?:\.\d+)?)%$")
_PANEL_FULL_DAMAGE = re.compile(
    r"^进入战斗时，获得x点\[全伤提升\]（x等于自身(暴击率|格挡率)乘以(388|288)）$")
_PANEL_BLOCK_POWER = re.compile(r"^(?:获得)?x点\[格挡之力\]（x等于自身(暴击率|格挡率)乘以(\d+)）$")
_LIFE_MAX_UP = re.compile(r"^(?:获得)?生命值和生命上限提升(\d+(?:\.\d+)?)%$")
_DAMAGE_STATUSES = frozenset(("伤害提升", "伤害降低", "受伤降低", "受伤提升", "暴伤提升", "斗志昂扬",
                              "固伤提升", "固伤降低", "全伤提升"))
_EXTRA = ("连击", "二段连击", "连携")
# 状态名 → (标签, 参数名, 参数写法)；参数写法：pct 百分数、num 数值、any 百分数或定值、None 不带参数
_STATUSES = {
    "伤害提升": (("灵初", "正面"), "value", "pct"),
    "伤害降低": (("灵初", "负面"), "value", "pct"),
    "受伤降低": (("灵初", "正面"), "value", "pct"),
    "受伤提升": (("灵初", "负面"), "value", "pct"),
    "暴伤提升": (("灵初", "正面"), "value", "pct"),
    "暴击率提升": (("灵初", "正面"), "value", "pct"),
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
}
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
_LIMIT_ROUND = re.compile(r"^每个大回合(?:可触发|仅触发)(\d+)次$")
_LIMIT_BATTLE = re.compile(r"^(?:可触发|仅触发)(\d+)次$")
_LIMIT_TEXT = re.compile(r"(?:可触发|仅触发)\d+次")
_SHARED_COUNT = re.compile(r"^全阵共享(\d+)次$")
_PERMANENT = "永久"
_STRENGTHEN_ANY = re.compile(r"需消耗(?:目标)?(\d+)点\[强化之力\]，否则失效")
_STRENGTHEN_UPGRADE = re.compile(r"可消耗(\d+)点\[强化之力\]强化至永久生效")
_RESIST = re.compile(r"^目标可消耗(\d+)点\[抵抗之力\]令该效果无效$")
_PAREN = re.compile(r"（([^（）]*)）")
_PROB_INSTANT_ATTACK = re.compile(
    r"^出手前，有(\d+(?:\.\d+)?)%概率获得\[瞬杀\]（持续1次攻击(?:）)?$")
_PROB_INSTANT_SELF = re.compile(
    r"^(出手前，.*?)(?:并)?有(\d+(?:\.\d+)?)%概率令自身获得\[瞬杀\]（持续1次出手）$")


def _probability_instant(clause, source):
    """只识别已确认的两种概率瞬杀句式，返回规范化原句与概率。"""
    if source not in ("normal", "ultimate"):
        return None
    match = _PROB_INSTANT_ATTACK.match(clause)
    if match is not None:
        chance = float(match.group(1)) / 100
        normalized = "出手前，获得[瞬杀·3999999]（持续1次攻击）"
    else:
        match = _PROB_INSTANT_SELF.match(clause)
        if match is None:
            return None
        chance = float(match.group(2)) / 100
        normalized = match.group(1) + "令自身获得[瞬杀·3999999]（持续1次出手）"
    if not 0 <= chance <= 1:
        return None
    return normalized, chance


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
    m = _STRENGTHEN_ANY.search(text)             # 「需消耗…，否则失效」本身带逗号，先整体取出
    if m is not None:
        out.append(("cost", {"kind": "强化之力", "value": int(m.group(1))}))
        text = text[:m.start()] + text[m.end():]
    m = _STRENGTHEN_UPGRADE.search(text)
    if m is not None:
        out.append(("upgrade", {"kind": "强化之力", "value": int(m.group(1))}))
        text = text[:m.start()] + text[m.end():]
    if re.match(r"^若己阵所有带有\[因缘果报\]的精灵都死亡，则强化至100%$", text.strip()):
        out.append(("unknown", text.strip()))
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
        if item == _PERMANENT:
            out.append(("permanent", None))
            continue
        if item == "自身生命值低于生命值上限的50%时移除":
            out.append(("ignored_concentration_condition", item))
            continue
        if item == "每位精灵仅触发1次":
            # 「首次死亡」钩子本身按单位只触发一次。
            out.append(("per_dead_unit_once", None))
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
            if scope is not None:
                limit["whole"] = True            # 「上述所有效果…」：限制整段子句的全部效果
            out.append(("limit", limit))
    return out


def _status_effect(name, arg, charges, notes, selector):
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
    elif name != "集中" and arg is not None:
        raise _Reject("%s 不应带参数" % name)
    if name in ("死亡复生", "连携储备", "暴击蓄力", "回气储备"):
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
            if name in ("气势之种", "灵盾之种", "八卦迷阵") and duration["unit"] == "受击":
                continue
            if duration["unit"] == "出手" and name in ("免疫", "免伤", "闪避率提升"):
                duration = dict(duration, unit="受到攻击")
            if side is not None:
                allied = (selector == "自身" or selector.startswith("己阵")
                          or selector.startswith("自身"))
                enemy = selector in ("目标", "目标神攻", "目标非神攻", "攻击目标全体", "敌阵所有精灵",
                                     "敌阵同横排首位", "敌阵同横排末位", "敌阵同横排双攻最高",
                                     "敌阵下1位出手", "目标同横排生命上限最低1位", "行动者")
                if not allied and not enemy:
                    raise _Reject("完整回合的计数方与对象阵营不明确")
                if (side == "己阵") != allied:
                    # 计数方与状态持有者不是同一阵营（例如给自己挂「持续2个敌阵完整回合」）：按对方完整回合递减
                    duration = dict(duration, unit="对方完整回合")
            effect["duration"] = duration
        elif kind_ == "cost":
            effect["cost"] = value
        elif kind_ == "upgrade":
            effect["upgrade"] = value
        elif kind_ == "stack":
            effect.pop("max_stacks")
    if shared_notes:
        shared_count = shared_notes[0]
        if shared_count is None:
            duration = effect.get("duration")
            if duration is None or duration["unit"] not in ("受击", "受到攻击"):
                raise _Reject("全阵共享受击次数需要受击持续次数")
            shared_count = duration["left"]
        effect["shared"] = shared_count
    if name in ("气势之种", "灵盾之种", "八卦迷阵"):
        effect["charges"] = charges or 1
        effect.pop("duration", None)
    if "upgrade" in effect and "duration" not in effect:
        raise _Reject("强化至永久生效需要持续时间")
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


def _object(obj, selector, notes):
    """一个宾语 → 积木。"""
    obj = re.sub(r"^(?:并)?获得", "", obj.strip())
    if obj.startswith("令自身"):
        obj = obj[len("令自身"):].strip()
    m = _ENTRY.match(obj)
    if m:
        charges, name, arg = (int(m.group(1)) if m.group(1) else None), m.group(2), m.group(3)
        if name in ("焚寂之力", "曼陀罗尖啸"):
            if arg is not None or any(kind not in ("limit", "duration") for kind, _ in notes):
                raise _Reject(name)
            converted = _status_effect("暴伤提升", "100%", None, (), selector)
            converted["duration"] = {"unit": "出手", "left": 1}
            return converted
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
            return _status_effect(name, arg, charges, notes, selector)
    else:
        m = _BARE_STAT.match(obj)                # 「获得暴击率永久提升20%」：不写方括号的属性提升
        if m is not None:
            name = _status_name(m.group(1))
            if name is not None:
                stat_notes = list(notes)
                if "永久" in m.group(1):
                    stat_notes.append(("permanent_gain", None))
                return _status_effect(name, m.group(2) + "%", None, stat_notes, selector)
    non_limit = [(kind, value) for kind, value in notes if kind != "limit"]
    shield_supplement = (_SHIELD.match(obj) is not None
                         and (selector == "自身" or selector.startswith("自身与己阵"))
                         and non_limit
                         and all(kind == "unknown" and value.startswith("首次触发时额外")
                                 for kind, value in non_limit))
    if non_limit and not shield_supplement:
        raise _Reject("说明不适用于 %s" % obj)
    m = re.match(r"^(\d+)点\[格挡之力\]$", obj)
    if m:
        return {"effect": "改计数", "name": "格挡之力", "value": int(m.group(1))}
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
    if m and (selector == "自身" or selector.startswith("自身与己阵")):
        unknown = [value for kind, value in notes if kind == "unknown"]
        if unknown and not all(value.startswith("首次触发时额外") for value in unknown):
            raise _Reject("灵盾的补充说明未建模")
        if any(kind not in ("limit", "unknown") for kind, _ in notes):
            raise _Reject("灵盾说明无法识别")
        effect = {"effect": "加灵盾", "base_hp_rate": float(m.group(1) or m.group(2)) / 100}
        if selector.startswith("自身与己阵"):
            effect["base"] = "owner"
        return effect
    raise _Reject(obj)


def _segment(seg, timing, leftovers=None):
    """一个动作片段（逗号分隔）→ (选择器, 积木列表, 触发限制列表)。"""
    seg = seg.strip()
    if seg.startswith("并"):
        seg = seg[1:]

    def direct_psychic_action(text):
        action = _strip_parentheticals(text).strip()
        absorb = _PSYCHIC_SOUL_ABSORB.match(action)
        reduction = _PSYCHIC_SOUL_LOSS.match(action)
        if absorb is None and reduction is None:
            return None
        notes = []
        for paren in _parentheticals(text):
            notes.extend(_annotations(paren))
        if any(kind != "limit" for kind, _ in notes):
            raise _Reject("通灵之魂动作的说明")
        if absorb is not None:
            value = int(absorb.group(1))
            effects = [
                {"effect": "改阵营资源", "resource": "通灵之魂", "value": -value, "side": "敌阵"},
                {"effect": "改阵营资源", "resource": "通灵之魂", "value": value, "side": "己阵"},
            ]
            return "自身", effects, [value for kind, value in notes if kind == "limit"]
        if reduction is not None:
            effect = {"effect": "改阵营资源", "resource": "通灵之魂",
                      "value": -int(reduction.group(1)), "side": "敌阵"}
            return "自身", [effect], [value for kind, value in notes if kind == "limit"]
        return None

    parallel = _split_top(seg, "、")
    if len(parallel) > 1 and any(
            _PSYCHIC_SOUL_ABSORB.match(_strip_parentheticals(part).strip())
            or _PSYCHIC_SOUL_LOSS.match(_strip_parentheticals(part).strip()) for part in parallel):
        parsed = [direct_psychic_action(part) or _segment(part, timing) for part in parallel]
        selector = parsed[0][0]
        if any(item[0] != selector for item in parsed):
            raise _Reject("并列动作对象不一致")
        return selector, [effect for _, effects, _ in parsed for effect in effects], \
            [limit for _, _, limits in parsed for limit in limits]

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
            [value for kind, value in notes if kind == "limit"]
    death_gain = _DEATH_COUNTER_GAIN.match(_strip_parentheticals(seg).strip())
    if death_gain is not None:
        notes = []
        for paren in _parentheticals(seg):
            notes.extend(_annotations(paren))
        if any(kind != "per_dead_unit_once" for kind, _ in notes):
            raise _Reject("首次死亡计数的说明无法识别")
        return "自身", [{"effect": "改计数", "name": "轮回灵力", "value": int(death_gain.group(1))}], []
    panel_block = _PANEL_BLOCK_POWER.match(seg.strip())
    if panel_block is not None:
        return "自身", [{"effect": "改计数", "name": "格挡之力", "value": 0,
                         "panel_value": {"stat": panel_block.group(1),
                                         "factor": int(panel_block.group(2))}}], []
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
        return selector, [effect], []
    bracket_at = seg.find("[")
    verb = seg if bracket_at < 0 else seg[:bracket_at]
    permanent_at = verb.find("永久获得")
    permanent_gain = permanent_at >= 0
    if permanent_gain:
        seg = seg[:permanent_at] + "获得" + seg[permanent_at + len("永久获得"):]
    heal_text = _strip_parentheticals(seg).strip()
    if heal_text.startswith("令自身"):
        heal_text = heal_text[len("令自身"):].strip()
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
        return "自身", [{"effect": "回血", "base_hp_rate": float(m.group(1) or m.group(2)) / 100}], limits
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
        return "自身", [{"effect": "生命上限提升", "rate": float(life_up.group(1)) / 100}], limits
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
        return selector, [effect], limits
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
            [value for kind, value in notes if kind == "limit"]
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
        return selector, [effect], limits
    row_vigour = re.match(r"^令目标同横排气势最高的([1-9])位存活精灵获得", seg)
    row_defense = re.match(r"^令自身同横排使用的精灵中双防最大值最低的其他([1-9])位精灵获得", seg)
    if row_vigour is not None:
        selector = "目标同横排气势最高%s位" % row_vigour.group(1)
        rest = seg[row_vigour.end():]
    elif row_defense is not None:
        selector = "同横排双防最大值最低其他%s位" % row_defense.group(1)
        rest = seg[row_defense.end():]
    else:
        for prefix, selector in _SUBJECTS:
            if seg.startswith(prefix):
                rest = seg[len(prefix):]
                break
        else:
            raise _Reject(seg)
    if selector == "目标" and timing in ("受到攻击前", "首次受到攻击后", "受到攻击后"):
        selector = "行动者"
    if selector in ("目标", "目标神攻", "目标非神攻", "攻击目标全体") and timing not in (
            "出手前", "出手结算后", "攻击前"):
        raise _Reject("只有出手前或出手后有目标")
    explicit = []                                # 与 effects 对应：该宾语是否紧跟自己的括号说明
    effects, limits, part_leftovers = [], [], []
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
        for paren in _parentheticals(part):
            notes += _annotations(paren, allow_unknown=leftovers is not None)
        obj = _strip_parentheticals(part).strip()
        status_match = _ENTRY.match(obj)
        # 末尾括号里的次数限制适用于前面的宾语（「…与…（上述所有效果每个大回合可触发3次）」）：
        # 前面的宾语只有自身状态与「永久」时共用该限制，自带其他说明或不是状态时不猜。
        if (index < len(parts) - 1 and status_match and status_match.group(2) in _STATUSES
                and any(kind == "limit" for kind, _ in shared_notes)):
            own_notes = []
            for paren in _parentheticals(part):
                own_notes += _annotations(paren, allow_unknown=leftovers is not None)
            if all(kind in ("duration", "permanent") for kind, _ in own_notes):
                notes.extend(shared_notes)
        # 末尾括号只写持续时间时，它属于前面没有自带说明的状态宾语；相邻状态都能翻译时，各自保留该持续时间。
        elif (index < len(parts) - 1 and status_match and status_match.group(2) in _STATUSES
                and not _parentheticals(part) and shared_notes
                and all(kind == "duration" for kind, _ in shared_notes)):
            notes.extend(shared_notes)
        try:
            effect = _object(obj, selector, notes)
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
    return selector, effects, limits


# 部分翻译只在正文（去掉括号说明后）没有整体条件时进行：条件会约束全部动作，丢掉一部分就改变了含义
_WHOLE_CONDITIONS = re.compile(r"若|则|概率|根据|每|否则|直到|期间")
_SCOPED_CONDITIONS = re.compile(r"概率|根据|每|直到|期间")
_OPTIONAL_TEAM_DODGE = re.compile(r"^(?:并)?令己阵在每个己阵完整回合结束后获得\d+点\[闪避灵力\]")


def _find_top_separator(text, separator):
    """查找不在括号说明内的分隔文字。"""
    depth = 0
    for i, ch in enumerate(text):
        if depth == 0 and text.startswith(separator, i):
            return i
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
    return None


def _conditional_conditions(text):
    """条件文本 → (成立条件, 否则条件或 None)。"""
    true_if, false_if, atoms = {}, {}, []
    each_elements, max_same_element = None, None
    for atom in text.split("且"):
        atom = atom.strip().strip("，,")
        if not atom:
            raise _Reject("空条件")
        row_count = re.match(r"^敌阵同横排存在(\d+)位精灵$", atom)
        hp_rate = re.match(r"^自身当前生命值(?:比例)?大于等于(\d+(?:\.\d+)?)%$", atom)
        dead_count = re.match(r"^己阵死亡的精灵数量大于等于(\d+)位$", atom)
        own_dead_count = re.match(r"^己阵死亡精灵数大于等于(\d+)$", atom)
        enemy_dead_lte = re.match(r"^敌阵死亡精灵数量小于等于(\d+)位$", atom)
        god_kinds = re.match(r"^己阵使用精灵的神属性种类大于等于(\d+)种$", atom)
        no_action_count = re.match(r"^敌阵带有无法行动状态的精灵数量大于等于(\d+)$", atom)
        enemy_status = re.match(r"^敌阵存在有\[([^\]]+)\]的存活精灵$", atom)
        target_count = re.match(r"^攻击(\d+)位不同的目标$", atom)
        resist = re.match(r"^自身拥有的\[抵抗之力\]大于等于(\d+)点$", atom)
        base_crit = re.match(r"^自身基础暴击率大于等于(\d+(?:\.\d+)?)%$", atom)
        resource_lte = re.match(r"^己阵\[([^\]]+)\]小于等于(\d+)点$", atom)
        same_element = re.match(r"^己阵使用(.+?)精灵中相同神属性精灵数量大于等于(\d+)位$", atom)
        elements_each = re.match(r"^己阵使用(.+?)精灵分别至少1位$", atom)
        same_element_lte = re.match(r"^相同神属性精灵数量小于等于(\d+)位$", atom)
        alive_god_kinds = re.match(r"^己阵存活精灵中，包含(.+?)的神属性种类大于等于(\d+)种$", atom)
        if elements_each is not None:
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
            key, value, inverse = "enemy.no_action_count_gte", int(no_action_count.group(1)), None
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
        elif resource_lte:
            key, value, inverse = "team.resource_between", {
                "name": resource_lte.group(1), "min": 0, "max": int(resource_lte.group(2))}, None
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
        elif atom == "攻击男性精灵":
            key, value, inverse = "target.sex", "男", "target.sex"
        elif atom == "触发闪避":
            key, value, inverse = "event.dodged", True, None
        elif atom == "触发免疫":
            key, value, inverse = "event.immune", True, None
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
                elif atom in ("携带契约精灵", "自身携带契约精灵"):
                    key, value, inverse = "owner.has_contract", True, "owner.has_contract"
                else:
                    raise _Reject(atom)
        if key in true_if and true_if[key] != value:
            raise _Reject("同一条件无法重复表示")
        true_if[key] = value
        if inverse is not None:
            inverse_value = (not value) if key in (
                "owner.has_contract", "actor.hp_full", "owner.hp_full", "owner.front_adjacent_female",
                "targets.any_shield") else value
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
    return true_if, false_if


def _god_element_codes(text):
    """神属性名称列表 → 与开战属性一致的数字字符串。"""
    from .psychic import ELEMENTS

    names = text.split("、")
    if not names or any(name not in ELEMENTS for name in names) or len(set(names)) != len(names):
        return None
    return [ELEMENTS[name] for name in names]


def _conditional_action(action, timing, cond, leftovers=None):
    """一个条件分支的动作 → 按不同对象生成一个或多个触发器。"""
    action = action.strip()
    approximate_third = re.match(r"^在攻击第3位目标前", action)
    if approximate_third is not None:
        action = action[approximate_third.end():].lstrip("，, ")
    if action.startswith("额外"):
        action = action[len("额外"):].lstrip()
    if not action:
        raise _Reject("空动作")
    triggers, limits, bare, part_leftovers = [], [], False, []
    for seg in _split_top(action, "，,"):
        try:
            part_selector, part_effects, part_limits = _segment(seg, timing, part_leftovers)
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
        if approximate_third is not None:
            leftovers.append("在攻击第3位目标前（按出手前处理）")
    if unique:
        if len(triggers) > 1:
            raise _Reject("多个对象共享触发限制")
        triggers[0]["limit"] = unique[0]
    return triggers


def _conditional_triggers(body, timing, cond, leftovers=None, allow_hit_result=False):
    """识别受支持的「若…则…，否则…」句式。"""
    if not body.startswith("若"):
        raise _Reject("不是条件句")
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
    true_cond, false_cond = _conditional_conditions(condition_text)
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
    return branch_triggers


def _translate_probability_instant(clause, source, plugin_id, origin, skill_id, leftovers=None):
    """翻译指定概率瞬杀句式；返回 (是否命中句式, 插件)。"""
    parsed = _probability_instant(clause, source)
    if parsed is None:
        return False, None
    normalized, chance = parsed
    try:
        plugin = _translate(normalized, source, plugin_id, origin, skill_id, leftovers)
    except _Reject:
        return True, None
    if plugin is None:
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
    plugin["source"]["text"] = clause
    plugin["note"] += "；瞬杀触发概率为 %.1f%%" % (chance * 100)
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
            recovery["limit"] = dict(recovery.get("limit") or {},
                                     group="恢复生命值或获得灵力枷锁")
            result.append(recovery)
            lock = copy.deepcopy(trigger)
            lock["when"] = "获得无法行动"
            lock["limit"] = dict(lock.get("limit") or {},
                                 group="恢复生命值或获得灵力枷锁")
            result.append(lock)
        triggers[:] = result
    if "每使用1位女性精灵" in text:
        # 按题面允许先只采用基础值；注记要明确动态上阵人数未纳入。
        return "女性精灵数量带来的数值提升未建模，按基础数值处理"
    if "有40%概率额外获得1次[回气储备]" in text:
        return "额外获得回气储备的概率及失败后概率递增未建模，仅翻译连携"
    if "攻击第3位目标前" in text:
        return "在攻击第3位目标前按出手前处理"
    return None


def _normalize_clause(clause, source):
    """去掉契约精灵由引擎处理的召唤动作，保留携带契约精灵条件与后续效果。"""
    if source != "legend":
        return clause
    match = re.match(r"^若携带契约精灵，则在进入战斗时召唤契约精灵，并(.+)$", clause.strip())
    if match is None:
        return clause
    return "进入战斗时，若携带契约精灵，则" + match.group(1)


def translate_partial(clause, source, plugin_id, origin=None, *, skill_id=None):
    """能翻译的片段与宾语组成插件，不认识的留下：返回 (插件或 None, [未翻译的片段原文])。

    片段（逗号分隔）或并列宾语（与、和）不认识时单独留下，其余照常翻译；
    时机、整体条件或次数限制不明确时整条不翻译，返回 (None, [原文])。
    """
    original_clause = clause
    clause = _normalize_clause(clause, source)
    leftovers = []
    matched, plugin = _translate_probability_instant(
        clause, source, plugin_id, origin, skill_id, leftovers)
    if matched:
        if plugin is not None:
            plugin["source"]["text"] = original_clause
        return (plugin, leftovers) if plugin is not None else (None, [original_clause])
    if _WHOLE_CONDITIONS.search(_strip_parentheticals(clause)):
        leftovers = []
        try:
            plugin = _translate(clause, source, plugin_id, origin, skill_id, leftovers)
        except _Reject:
            return None, [original_clause]
        if "上述所有效果" in clause and leftovers and not any(
                trigger.get("limit") for trigger in plugin.get("triggers", ())):
            return None, [original_clause]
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


def translate(clause, source, plugin_id, origin=None, *, skill_id=None):
    """一条子句（不带「普攻：」等前缀）→ 插件 dict，翻译不了返回 None。

    source：normal / ultimate / legend，普攻与超杀的「出手前/出手后」只在对应技能出手时触发。
    skill_id：技能簿技能只按技能 ID 翻译出手时机，其他时机不翻译。
    """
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
    """翻译一个带表头上下文的出手次数或计数分档。"""
    match = re.match(
        r"^(?P<timing>出手前|出手后)，(?:(?P<condition>若.+?，则))?"
        r"根据当前大回合(?P<count>释放超杀|出手)的次数获得额外效果：\s*\n(?P<line>.+)$",
        clause.strip(), re.S)
    layer = None
    if match is None:
        match = re.match(
            r"^(?P<timing>出手前|出手后)，根据\[(?P<layer>[^\]]+)\]的层数获得额外效果："
            r"\s*\n(?P<line>.+)$", clause.strip(), re.S)
        if match is None:
            return None
        layer = match.group("layer")
    line = match.group("line").strip()
    exact = re.match(r"^第(\d+)次：(.+)$", line)
    threshold = re.match(r"^第(\d+)次及(?:以上|以后)：(.+)$", line)
    stack_threshold = re.match(r"^(\d+)层以上：(.+)$", line)
    if exact:
        n, action = int(exact.group(1)), exact.group(2).strip()
        count_if = {"owner.actions_round_eq": n}
        if match.groupdict().get("count") == "释放超杀":
            count_if["owner.actions_round_eq"] = {"eq": n, "skill_kind": "ultimate"}
    elif threshold:
        n, action = int(threshold.group(1)), threshold.group(2).strip()
        count_if = {"owner.actions_round_gte": {"gte": n, "skill_kind":
                                                  "ultimate" if match.groupdict().get("count") == "释放超杀"
                                                  else "all"}}
    elif stack_threshold and layer is not None:
        n, action = int(stack_threshold.group(1)), stack_threshold.group(2).strip()
        if layer in _STATUSES:
            count_if = {"owner.status_stacks_gte": {"name": layer, "stacks": n}}
        else:
            count_if = {"owner.counter_gte": {"name": layer, "value": n}}
    else:
        return None

    timing = "出手结算后" if match.group("timing") == "出手后" else "出手前"
    explicit_timing = re.match(r"^出手(前|后)，(.+)$", action)
    if explicit_timing:
        timing = "出手结算后" if explicit_timing.group(1) == "后" else "出手前"
        action = explicit_timing.group(2).strip()
    cond = {"actor.is_owner": True}
    cond.update(count_if)
    if match.groupdict().get("count") in ("释放超杀", "出手"):
        if source in ("normal", "ultimate"):
            cond["skill.kind"] = source
    condition = match.groupdict().get("condition")
    if condition:
        true_if, _ = _conditional_conditions(condition[1:-2].strip())
        cond.update(true_if)
    try:
        selector, effects, limits = _segment(action, timing, leftovers)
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
    if len(limits) > 1 or (limits and not isinstance(limits[0], dict)):
        raise _Reject("分档触发限制不一致")
    trigger = _trigger_target(timing, cond, selector, effects)
    if limits:
        trigger["limit"] = limits[0]
    return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
            "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
            "note": "按本大回合出手次数或持有者计数判断分档效果",
            "triggers": [trigger]}


def _translate_raw(clause, source, plugin_id, origin, skill_id, leftovers=None):
    text = clause.strip()
    status_gain = re.match(r"^获得\[([^\]]+)\]后，(.+)$", text, re.S)
    if status_gain is not None:
        name, action = status_gain.group(1), status_gain.group(2).strip()
        if action.startswith("令自身"):
            action = action[len("令自身"):]
        elif action.startswith("自身"):
            action = action[len("自身"):]
        try:
            selector, effects, limits = _segment(action, "获得状态后", leftovers)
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
    if source == "legend" and text == (
            "第1个大回合开始时，根据自身的站位获得额外效果：\n"
            "第1或第2纵列：获得[受伤降低·30%]与600点[格挡之力]"):
        status = _status_effect("受伤降低", "30%", None, (), "自身")
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "首回合开始时，第一、第二纵列按0基索引站位获得受伤降低",
                "triggers": [{"when": "大回合开始",
                              "if": {"round.gte": 1, "round.lte": 1, "owner.slot_in": [0, 1, 3, 4, 6, 7]},
                              "target": "自身",
                              "do": [status, {"effect": "改计数", "name": "格挡之力", "value": 600}]}]}
    if source == "legend":
        tier = re.match(
            r"^通灵时，根据消耗通灵之魂的数量获得额外效果：\s*\n消耗(\d+)点及以上：(.+)$",
            text, re.S)
        if tier is not None:
            threshold, action = int(tier.group(1)), tier.group(2).strip()
            if action.startswith("自身获得"):
                action = "令" + action
            try:
                selector, effects, limits = _segment(action, "通灵")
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
                selector, effects, limits = _segment(action, "通灵")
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
    if "\n" in text or "：" in text:
        raise _Reject("多段子句")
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
            try:
                true_if, _ = _conditional_conditions(condition)
            except _Reject:
                true_if = {}
            if set(true_if) & {"team.same_god_element_gte", "team.god_elements_each_and_max_lte"}:
                action = text[separator + len("，则"):].strip()
                triggers = _conditional_action(action, "开战", true_if, leftovers)
                return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                        "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                        "note": "无时机的天命条件按进入战斗时翻译",
                        "triggers": triggers}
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
                selector, effects, limits = _segment(text, "开战", leftovers)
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
                selector, effects, limits = _segment(text, "开战", leftovers)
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
    attack_or_received = head == "攻击后或受到攻击后"
    recover_or_lock = head == "恢复生命值后或获得[灵力枷锁]后"
    cumulative_ult = re.match(r"^累计释放(\d+)次超杀后$", head)
    round_pair = re.match(r"^第(\d+)、(\d+)个大回合开始时$", head)
    attack_jobs = None
    complete_head = re.match(r"^(己阵)?完整回合结束后（持续(\d+)个完整回合）$", head)
    team_turn_mod = re.match(r"^每([1-9]\d*)个己阵完整回合结束后$", head)
    if attack_or_received:
        when, m = "受击后", None
    elif recover_or_lock:
        when, m = "回血后", None
    elif cumulative_ult is not None:
        when, m = "出手结算后", None
    elif round_pair is not None:
        when, m = "大回合开始", None
    elif complete_head:
        when, m = "完整回合结束后", None
    elif team_turn_mod is not None:
        when, m = "完整回合结束后", None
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
    elif head == "敌阵同横排的精灵都死亡时":
        cond["enemy.same_row_all_dead"] = True
    elif recover_or_lock:
        cond["target.is_owner"] = True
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
            trigger["when"] = when
        note = _finalize_batch2_triggers(conditional, head, text, round_pair)
        return {"id": plugin_id, "name": "子句翻译", "status": "待验证",
                "source": {"kind": "技能子句", "text": clause, "skill": origin or source},
                "note": "由 aoqi_sim/clauses.py 自动翻译" + ("；" + note if note else ""),
                "triggers": conditional}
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
            action_segments.append(segment)
    for seg in action_segments:
        try:
            selector, effects, seg_limits = _segment(seg, protection_timing, leftovers)
        except _Reject:
            if leftovers is None:
                raise
            leftovers.append(seg.strip())
            continue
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
    local_limits = [dict((key, value) for key, value in item.items() if key != "whole")
                    for _, _, _, seg_limits in parts for item in seg_limits if not item.get("whole")]
    local_unique = []
    for item in local_limits:
        if item not in local_unique:
            local_unique.append(item)
    bare = sum(1 for _, _, _, seg_limits in parts if not seg_limits)
    if not whole_limit and len(local_unique) > 1:
        raise _Reject("触发限制范围不明确")
    if not whole_limit and len(local_unique) == 1 and bare:
        # 次数限制只管紧跟它的那段效果（通灵师第一批口径，待验证）：没写次数、只改通灵之魂的片段
        # 单独成一个不带限制的触发器，其余片段仍按下面的保守规则处理
        local_soul = [item for item in parts if not item[3] and item[2] and all(
            effect.get("resource") == "通灵之魂" for effect in item[2])]
        parts = [item for item in parts if item not in local_soul]
        bare = sum(1 for _, _, _, seg_limits in parts if not seg_limits)
    if not whole_limit and local_unique and bare and leftovers is None:
        raise _Reject("触发限制范围不明确")
    for _, selector, effects, seg_limits in parts:
        target, filt = _target_filter(selector)
        actual_limit = dict(whole_limit)
        for item in seg_limits:
            for key, value in item.items():
                if key == "whole":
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
    if head == "首次受到伤害后":
        if len(triggers) != 1:
            raise _Reject("首次受到伤害后的次数限制只能用于一个对象")
        triggers[0].setdefault("limit", {})["per_battle"] = 1
    if per_attacker_once:
        for trigger in triggers:
            trigger.setdefault("limit", {}).update({"per_battle": 1, "per_actor": True})
    note = _finalize_batch2_triggers(triggers, head, text, round_pair)
    for seg, selector, effects, _ in local_soul:
        triggers.append({"when": when, "if": dict(cond), "target": selector, "do": effects})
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


def _translate_batch1_clause(clause, source, plugin_id, origin, skill_id):
    """第一批新增的通用句式；按句式翻译，不依赖精灵 raceId。"""
    text = clause.strip()
    if source == "ultimate":
        match = re.match(
            r"^出手前，令目标所在纵列所有存活精灵合计获得(\d+)次\[气势之种\]与\[灵盾之种\]"
            r"（分别持续1次受击）$", text)
        if match:
            count = int(match.group(1))
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "按目标纵列从前到后轮流发放，每种状态各发%d次；每份受击后生效并消耗（待验证）" % count,
                                  [{"when": "出手前", "if": _batch1_skill_condition(source, skill_id),
                                    "target": "目标同纵列所有存活", "do": [
                                        {"effect": "分配状态", "name": "气势之种", "count": count,
                                         "charges": 1, "tags": ["灵初", "负面"]},
                                        {"effect": "分配状态", "name": "灵盾之种", "count": count,
                                         "charges": 1, "tags": ["灵初", "负面"]}]}])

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
            r"极限战斗力最低的1位获得\[灵力枷锁\]（持续1次出手，目标可消耗264点"
            r"\[抵抗之力\]令该效果无效）$", text)
        if match:
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "前3个大回合开始时先献祭50万当前生命，最低保留1且不走伤害/灵盾；仅存活生命大于1时对敌阵power_max最低者施加枷锁（待验证）",
                                  [{"when": "大回合开始", "if": {"round.lte": 3, "owner.hp_gt": 1},
                                    "target": "敌阵存活极限战斗力最低1位", "do": [
                                        {"effect": "献祭生命", "value": 500000},
                                        {"effect": "加状态", "name": "灵力枷锁", "tags": ["灵初", "负面"],
                                         "duration": {"unit": "出手", "left": 1},
                                         "cost": {"kind": "抵抗之力", "value": 264}}]}])

        match = re.match(
            r"^进入战斗时，令自身获得自身100%基础生命值上限的灵盾值，令自身同横排使用的精灵中"
            r"双防最大值最低的其他1位精灵获得\[擎天庇佑\]和\[伤害提升·40%\]"
            r"（需消耗目标220点\[强化之力\]，否则失效）$", text)
        if match:
            return _batch1_plugin(text, plugin_id, origin, source,
                                  "开战时双防按超物防、超魔防面板较大值排序；选中目标一次扣220强化之力后同时获得两种状态，庇佑记录阿特拉斯来源（待验证）",
                                  [{"when": "开战", "target": "自身", "do": [
                                      {"effect": "加灵盾", "base": "owner", "base_hp_rate": 1.0}]},
                                   {"when": "开战", "target": "同横排双防最大值最低其他1位", "do": [
                                      {"effect": "付费后执行", "kind": "强化之力", "value": 220,
                                       "effects": [
                                           {"effect": "加状态", "name": "擎天庇佑", "tags": ["灵初", "正面"],
                                            "record_source": True},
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


def _translate(clause, source, plugin_id, origin, skill_id, leftovers=None):
    """翻译子句并附上本批明确忽略的状态说明。"""
    special = _translate_batch1_clause(clause, source, plugin_id, origin, skill_id)
    if special is not None:
        return special
    plugin = _translate_raw(clause, source, plugin_id, origin, skill_id, leftovers)
    if (plugin is not None and "[集中·全体]" in clause
            and "自身生命值低于生命值上限的50%时移除" in clause):
        plugin["note"] += "；[集中·全体]低生命移除条件未建模，按永久状态处理"
    return plugin
