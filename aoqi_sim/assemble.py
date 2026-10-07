"""自动装配：按技能描述、raceId 与养成编码给单位挂上词条插件、专属处理器、养成插件和子句翻译插件，
并列出未建模的子句与词条。"""
import logging
import re

from .clauses import make_status_effect, translate_partial
from .skills import PARAM_SCALE, entry_refs, parse_param, split_clauses

_HITS = re.compile(r"\[免疫\][^）]*?持续(\d+)次受击")
_DRAGON = "[龙尊觉醒]"
_DAMAGE_REDUCTION_ALIAS = re.compile(r"^受伤降低(\d+(?:\.\d+)?%)$")
_BLOCK_POWER = re.compile(r"(\d+)点\[格挡之力\]")
_SKILL_PREFIX = re.compile(r"^(?:普攻|超杀|天命)：")
_LOG = logging.getLogger(__name__)

# 契约关系与契约精灵单位来自战报和阵型，召唤动作由引擎处理，不生成插件或记入未建模清单。
ENGINE_CLAUSES = (
    re.compile(r"^进入战斗时，携同1位神使进入战斗$"),
    re.compile(r"^若携带契约精灵，则在进入战斗时召唤契约精灵$"),
)

# 专属插件仅覆盖通用翻译器不能安全表达的少数句式；原文用于装配时精确去重。
SPIRIT_PLUGINS = {
    6718: [("精灵:6718:尤列尔", "天命：首次出手前，若自身暴击率≥200%，则获得[暴伤提升·200%]（持续1次出手）")],
    6862: [("精灵:6862:正理", "超杀：出手前，根据[轮回灵力]的层数获得额外效果：\n"
                         "2层以上：令攻击目标永久获得[受伤提升·20%]（目标可消耗33点[抵抗之力]令该效果无效）")],
    # 本体 7042（[灵初]星航·无限未来）及实际使用对应技能号的皮肤，共用倾心永恋的第2次出手加成
    7042: [("精灵:7108:倾心永恋", "第2次及以上：获得[伤害提升·100%]（持续1次出手）")],
}
for _jiu_base in (5327, 5328, 5330, 5332, 5334, 5336, 5340, 5349,
                  5700, 6710, 7301, 7302, 7315, 7319):
    SPIRIT_PLUGINS[_jiu_base] = [("精灵:5327:究", "天命：攻击前与受到攻击前，变为克制目标的属性")]
# 本体 7319（[灵初]血弑残阳·究）：第 4 条天命「通灵后，恢复…」由 clauses.py 的「通灵」时机 + [暴击率提升] 翻译，
# 完整出手克制倍率降魂由精灵插件实现；两项只追加到究本体，不影响同名天命的其他本体。
SPIRIT_PLUGINS[7319].append(
    ("精灵:7319:克制降魂", "完整出手后，每造成200%属性克制的攻击伤害，就降低敌阵1点通灵之魂"))
# 本体 7390（[灵初]奥秘栖心·小亚咪）：超杀出手前的[疗愈衰减·45%]实测一次挂两份（见插件说明）
SPIRIT_PLUGINS[7390] = [("精灵:7390:小亚咪", "出手前，令目标获得[疗愈衰减·45%]")]
SPIRIT_PLUGINS[6764] = [
    ("精灵:6764:薄伽丘", "吞噬自身书灵获得3点[吞噬灵力]，并获得[噬神灵界]"),
    ("精灵:6764:骸笔成界", "若自身有[龙尊权能]状态，则额外获得[骸笔成界]（持续2个敌阵完整回合，可触发3次）")]
# SP 批次（技能建模第 3 轮）：精灵插件覆盖翻译器表达不了的专属词条与句式
SPIRIT_PLUGINS[7238] = [
    ("精灵:7238:天刑罪裁", "出手后，若自身有[龙尊权能]状态，则令敌阵气势最高的1位精灵受到自身300%双攻最大值的毁灭伤害，"
                        "并获得[免伤]（持续1次受击，可触发3次）"),
    ("精灵:7238:天刑罪裁", "若自身有[龙尊权能]状态，则每个大回合开始时获得[抢占先机]与3点[罪裁灵力]")]
SPIRIT_PLUGINS[6645] = [
    ("精灵:6645:御界次元", "连续出手2次"),
    ("精灵:6645:御界次元", "连续出手3次")]
SPIRIT_PLUGINS[7170] = [
    ("精灵:7170:超星龙息", "若自身有[龙尊权能]状态，则额外获得1次[超星龙息]")]
SPIRIT_PLUGINS[7403] = [
    ("精灵:7403:奈非利塔", "出手后，若自身有[龙尊权能]状态，则获得自身200%基础生命值上限的灵盾值、400点[格挡之力]、"
                        "获得[集中·全体]（自身灵盾值归0时移除），并令己阵获得[虚构神域]（上述所有效果可触发3次）"),
    ("精灵:7403:奈非利塔", "进入战斗时，若自身有[龙尊权能]状态，则获得[虚构灵力]（持续3个大回合），"
                        "且前3个大回合开始前，获得自身200%基础生命上限的灵盾值")]
for _wozibuxiu in (6576, 6581, 6586, 6591):
    SPIRIT_PLUGINS[_wozibuxiu] = [("精灵:6576:我自不休", "出手前，若自身有[龙尊权能]状态，则变为克制首位攻击目标的属性")]
    SPIRIT_PLUGINS[_wozibuxiu].append(("精灵:6576:气运纵横", "进入战斗时，获得[气运纵横]"))
SPIRIT_PLUGINS[6586].append((
    "精灵:6586:命运辅助",
    "出手后，令己阵神平衡或神盾的神通灵师获得自身100%基础生命值上限的灵盾值，"
    "令己阵神攻或神速的神通灵师获得[全伤提升·6600]（持续1次完整出手）"))
# 7237 天刑圣裁·龙尊：超杀特殊条件与天命拆分出的三条圣裁灵力子句。
SPIRIT_PLUGINS[7237] = [
    ("精灵:7237:圣裁灵力", "若自身有[龙尊权能]状态且己阵拥有的[圣裁灵力]大于等于6点，则令极限战斗力最高的1位其他存活精灵获得1次[连携]与1次[回气储备]"),
    ("精灵:7237:圣裁灵力", "进入战斗时，若自身有[龙尊权能]状态，则令己阵使用的所有精灵获得以下效果：\n"
                        "每个大回合首次出手后，获得1点[圣裁灵力]，然后根据己阵拥有[圣裁灵力]的点数触发效果：\n"
                        "拥有1~4点：获得2点通灵之魂"),
    ("精灵:7237:圣裁灵力", "拥有5~6点：令极限战斗力最低的1位其他存活精灵获得1次[连携]"),
    ("精灵:7237:圣裁灵力", "（[圣裁灵力]点数将在每个大回合开始时清空）")]
# 7545/7546 圣意解神：超杀的专属片段交插件，其余死亡复生交子句翻译器。
_jieshen_ultimate = "若自身有[龙尊权能]状态，则额外获得[二段连击]并吸收敌阵3点通灵之魂"
_jieshen_legend = ("进入战斗时，若自身有[龙尊权能]状态，则令自身获得[隐身]（持续3个大回合）与[解神掌控]，"
                    "令敌阵极限战斗力最高1位神攻或神速精灵（若没有神攻或神速精灵则选择其他职业）获得[解神印记]")
for _jieshen_base in (7545, 7546):
    SPIRIT_PLUGINS[_jieshen_base] = [
        ("精灵:7545:解神", _jieshen_ultimate),
        ("精灵:7545:解神", _jieshen_legend)]
# 本体 7573（[灵初]终湮魔誓·路因加德）：开战条件「己阵使用了另一只灵初路因加德」与「恢复生命值后」时机
SPIRIT_PLUGINS[7573] = [
    ("精灵:7573:路因加德", "进入战斗时，若己阵使用了灵初路因加德，则获得以下效果：\n"
                         "获得生命与生命上限提升100%，获得[集中·全体]（持续2个敌阵完整回合）"),
    ("精灵:7573:路因加德", "自身恢复生命值后，获得[集中·全体]（持续2个敌阵完整回合）")]
# 本体 7211（[灵初]欢悦之神·乐蒂）：按神属性计数的[乐颂灵愿]
SPIRIT_PLUGINS[7211] = [
    ("精灵:7211:乐颂灵愿", "己阵每种神属性精灵每个大回合首次释放超杀后，令灵初乐蒂获得1点[乐颂灵愿]")]
# 本体 7397（[灵初]辉金龙皇·阿瑞斯）：圣盾形态、[集中·横向]与「优先神攻」选人（精灵试用 longhuangars+神攻-vs-vspl）
SPIRIT_PLUGINS[7397] = [
    ("精灵:7397:圣盾形态", "圣盾形态：辅助己阵气势最高的神攻精灵，令其获得自身50%基础生命值上限的灵盾值"),
    ("精灵:7397:阿瑞斯", "出手后，优先令己阵极限战斗力最高1位神攻精灵恢复自身50%基础生命值上限的生命值，"
                       "并获得1次[死亡复生·50%]与1次[连携储备]（上述所有效果可触发3次）"),
    ("精灵:7397:圣盾形态", "圣盾形态：辅助己阵气势最高的神攻精灵，令其获得自身150%基础生命值上限的灵盾值"),
    ("精灵:7397:阿瑞斯", "出手后，变身为圣盾形态（持续1个大回合），获得[集中·横向]（持续1个大回合）、"
                       "自身75%基础生命值上限的灵盾值与1次[生命补给·50%]"
                       "（上述所有效果每个大回合可触发1次，共可触发3次）")]
# 本体 7532（[灵初]万始归终·极）：按契约精灵分档的生命补给、灵盾与变身（变身见 Engine.skill_for）
SPIRIT_PLUGINS[7532] = [
    ("精灵:7532:极", "出手后，若自身携带灵初五王、灵初龙脉五王作为契约精灵，则变身为契约精灵（持续1次完整出手），"
                   "获得自身100%基础生命值上限的灵盾值、1次[连携]、1次[回气储备]（上述所有效果可触发3次）"),
    ("精灵:7532:极", "若自身携带灵初元素师极、灵初王者极作为契约精灵，则获得自身200%基础生命值上限的灵盾值（可触发3次）"),
    ("精灵:7532:极", "进入战斗时，若自身携带灵初五王、灵初龙脉五王作为契约精灵，则令自身获得契约精灵的神运技效果，"
                   "并在前3个大回合开始时，令自身与自身的契约精灵获得1次[生命补给·25%]"),
    ("精灵:7532:极", "若自身携带灵初元素师极、灵初王者极作为契约精灵，则在前3个大回合开始时，"
                   "令自身与自身的契约精灵获得1次[生命补给·75%]")]
# SP 第三批：原句取自 parse_skill/split_clauses 的拆分结果。
SPIRIT_PLUGINS.setdefault(7355, []).extend([
    ('精灵:7355:秩序', '异灵：攻击1位精灵，造成200%攻击伤害'),
    ('精灵:7355:秩序', '出手前，若自身有[龙尊权能]状态，则令自身获得2点[秩序龙魂]与1次[秩序灵力]，令异灵获得1次[秩序灵力]'),
    ('精灵:7355:秩序', '异灵：攻击1位精灵，造成400%攻击伤害'),
    ('精灵:7355:秩序', '若自身有[龙尊权能]状态，则进入战斗时，创造异灵加入战斗，并在大回合开始时获得2点[秩序龙魂]，令异灵获得1次[秩序灵力]'),
    ('精灵:7355:秩序', '出手后，降低敌阵3点通灵之魂'),
])
SPIRIT_PLUGINS.setdefault(7170, []).extend([
    ('精灵:7170:超星龙息', '进入战斗时，若自身有[龙尊权能]状态，则召唤[超级龙神]助战（持续3个大回合）'),
])
SPIRIT_PLUGINS.setdefault(7078, []).extend([
    ('精灵:7078:夏因', '若自身有[龙尊权能]状态，则额外令自身的神使恢复满气势并获得[连携]'),
    ('精灵:7078:夏因', '若自身有[龙尊权能]状态，则额外释放[希望领域]，并获得自身极限战斗力小于等于30000的灵初神使的第3项天命效果'),
])
SPIRIT_PLUGINS.setdefault(7264, []).extend([
    ('精灵:7264:斐希司', '出手后，若自身有[龙尊权能]状态，则令自身获得1次[元素火种]（可触发3次）、[集中·全体]（持续2个敌阵完整回合），并令目标获得1层[元素环链]，令敌阵与目标相同神属性且生命上限最高2位其他精灵获得1层[元素环链]'),
    ('精灵:7264:斐希司', '若自身有[龙尊权能]状态，则进入战斗时，令自身永久变为己阵使用的极限战斗力最高1位神攻精灵的神属性，并在前3个大回合开始时获得3次[元素之心]、1次[元素火种]、[集中·全体]（持续2个敌阵完整回合）'),
])
# 灵初五王与灵初龙脉五王（用户提供，图鉴与技能配置里都没有标记）
LINGCHU_FIVE_KINGS = (6874, 7295, 6924, 7297, 6567, 6807, 6790, 6958, 7299, 6658, 6805, 7257, 7397)
# 本体 → 可继承其神运技（天命）效果、并在变身时使用其技能的契约精灵名单（inputs._inherit_contract）
INHERIT_CONTRACT = {7532: LINGCHU_FIVE_KINGS}
# 继承时跳过的契约插件：阿瑞斯圣盾形态辅助只属于阿瑞斯本体形态 7398（trial-27 B1/A1：极变身为 7397、无辅助灵盾）
INHERIT_SKIP = frozenset(("精灵:7397:圣盾形态",))
_LOVE_BASE = 7042
_LOVE_SKILLS = frozenset((107109, 207109, 107043, 207043))
# 精灵试用 trial-23：蜜蕊可的「恢复自身X%」按施放者基础生命，坎德尔按被治疗者，两者文字相同。
HEAL_BY_CASTER = frozenset((7274, 7282))


def _apply_caster_base_to_lowest_health_effects(plugin, base_race):
    """蜜蕊可按来源精灵的基础生命计算最低生命目标的治疗与灵盾。"""
    if base_race not in HEAL_BY_CASTER:
        return plugin
    for trigger in plugin.get("triggers", ()):
        target = trigger.get("target") or ""
        if not target.startswith(("己阵生命值最低", "己阵存活生命值最低")):
            continue
        for effect in trigger.get("do", ()):
            if effect.get("effect") in ("回血", "加灵盾"):
                effect["base"] = "owner"
    return plugin

# 这些词条由 Engine.begin 根据龙尊标签与极限战力统一发放权能状态。
ENGINE_ENTRIES = frozenset(("龙尊觉醒",))

# 机制需要当前插件选择器不具备的分段、动态目标或战斗队列判定，本任务保留未建模并给出原因。
UNMODELED_ENTRIES = {
    "奇迹连打": "需要按奇迹种类拆分超杀阶段并处理首段、末段与专属奇迹的额外效果。",
    "灵初·奇迹共缔": "需要在首次出手或首次死亡后筛选己阵奇迹五王，并按持有者发放专属奇迹。",
    "光之奇迹": "专属奇迹效果依赖多段超杀阶段与奇迹状态映射，当前未建模。",
    "影之奇迹": "专属奇迹效果依赖多段超杀阶段与奇迹状态映射，当前未建模。",
    "星之奇迹": "专属奇迹效果依赖多段超杀阶段与奇迹状态映射，当前未建模。",
    "灵之奇迹": "专属奇迹效果依赖多段超杀阶段与奇迹状态映射，当前未建模。",
    "炎之奇迹": "专属奇迹效果依赖多段超杀阶段与奇迹状态映射，当前未建模。",
    "危机信号": "需要按站位找到敌方目标，再依次判断并移除多个可用效果。",
    "最速之矛": "需要读取本回合敌方同横排未出手队列、动态指定攻击目标并处理抵抗之力。",
    "连携": "需要把连携发给极限战力最低的其他存活精灵，当前选择器不能按战力动态选目标。",
    "免疫": "同句含有己阵使用灵初战神时延长免疫次数的队伍条件，现有词条条件无法判断己阵是否含指定精灵。",
    "吞噬灵力": "[尘渊新界]与封印移除未建模",
}


def _base_handler_races():
    """声明了 BASE_RACE_IDS 的处理器所覆盖的本体 raceId；其余处理器只按 raceId 精确匹配（皮肤技能号可能不同）。"""
    global _BASE_HANDLER_RACES
    if _BASE_HANDLER_RACES is None:
        from .handlers import load_handlers
        _BASE_HANDLER_RACES = frozenset(b for mod in set(load_handlers().values())
                                        for b in getattr(mod, "BASE_RACE_IDS", ()))
    return _BASE_HANDLER_RACES


_BASE_HANDLER_RACES = None


def sibling_handler_race(race_id, base_race_id, handler_races, texts_of, base_of=None):
    """同本体的处理器与单位三段技能原文都相同时，返回最小处理器 raceId。

    base_of 用于读取候选处理器 raceId 的图鉴本体；缺省时仅将处理器自身 raceId
    视为本体。装配入口会传入由 race_info 生成的归一本体查询。
    """
    race_id = _race_number(race_id)
    base_race_id = _race_number(base_race_id)
    candidates = []
    for candidate in handler_races or ():
        candidate = _race_number(candidate)
        if candidate is None or candidate == race_id:
            continue
        candidate_base = _race_number(base_of(candidate)) if base_of else candidate
        if candidate_base == base_race_id:
            candidates.append(candidate)
    candidates = sorted(set(candidates))
    if not candidates or not callable(texts_of):
        return None

    def normalized_texts(race):
        try:
            texts = texts_of(race)
        except (KeyError, TypeError, ValueError):
            return None
        if not isinstance(texts, (tuple, list)) or len(texts) != 3:
            return None
        if any(not isinstance(text, str) for text in texts):
            return None
        return tuple(text.strip() for text in texts)

    unit_texts = normalized_texts(race_id)
    if unit_texts is None:
        return None
    matches = [candidate for candidate in candidates if normalized_texts(candidate) == unit_texts]
    if not matches:
        return None
    if len(matches) > 1:
        _LOG.warning("单位 %s 有多个同本体处理器原文一致，取 %s", race_id, matches[0])
    return matches[0]


def _race_number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _handler_translates_skills(race_id):
    from .handlers import load_handlers
    return bool(getattr(load_handlers().get(race_id), "TRANSLATE_SKILLS", False))


def _handler_translate_clauses(race_id):
    from .handlers import load_handlers
    return tuple(getattr(load_handlers().get(race_id), "TRANSLATE_CLAUSES", ()))


def _attach(unit, item):
    if item not in unit["plugins"]:
        unit["plugins"].append(item)


def _attach_inline_entry(unit, name, effect, note):
    """把一个精确可表达的开战词条生成为内联插件。"""
    pid = "词条:" + name
    plugin = {"id": pid, "name": name, "status": "待验证",
              "source": {"kind": "官方词条", "name": name}, "note": note,
              "triggers": [{"when": "开战", "target": "自身", "do": [effect]}]}
    _attach(unit, {"id": pid, "plugin": plugin})


def _clause_text(text):
    """去掉公开子句数据使用的技能类型前缀，用于与精灵插件原文匹配。"""
    return _SKILL_PREFIX.sub("", (text or "").strip(), count=1)


def assemble_unit(unit, legend_desc, entry_ids, handler_races, progression_items_list=(),
                  texts_of=None, base_of=None, handler_aliases=None):
    """天命技 + 词条库 + 养成插件清单 → 就地挂插件、处理器与标签，返回未建模的子句与词条。

    progression_items_list 是调用方按背包星神/星灵/元魂编码查好的插件项（字符串或
    {"id", "params"}，只含已建模的），重复项只挂一次。
    """
    unit.setdefault("plugins", [])
    unit.setdefault("handlers", [])
    unit.setdefault("tags", [])
    if _DRAGON in (legend_desc or "") and "龙尊" not in unit["tags"]:
        unit["tags"].append("龙尊")
    attached_ids = {item if isinstance(item, str) else item.get("id") for item in unit["plugins"]}
    for item in progression_items_list:
        pid = item if isinstance(item, str) else item.get("id")
        if pid not in attached_ids:
            _attach(unit, item)
            attached_ids.add(pid)
    clauses, entries, translated = [], [], []
    base_race = unit.get("base_race_id", unit.get("race_id"))
    spirit_plugins = SPIRIT_PLUGINS.get(base_race, ())
    if base_race == _LOVE_BASE:                  # 本体或皮肤实际使用覆盖技能时才挂（不看本体归属）
        skills = list(unit["skills"].values()) + list((unit.get("skill_book") or {}).values())
        if any(skill.get("id") in _LOVE_SKILLS for skill in skills):
            _attach(unit, spirit_plugins[0][0])
    race_id = unit.get("race_id")
    handled_race = race_id if race_id in handler_races else None
    if handled_race is None and base_race in handler_races and base_race in _base_handler_races():
        handled_race = base_race                 # 处理器声明了 BASE_RACE_IDS：同本体的皮肤也用它
    if handled_race is None:
        alias = sibling_handler_race(race_id, base_race, handler_races, texts_of, base_of)
        if alias is not None:
            handled_race = alias
            if handler_aliases is not None:
                handler_aliases.append({"uid": unit.get("uid"), "race_id": race_id,
                                        "handler_race": alias, "reason": "同本体技能原文一致"})
    handled = handled_race is not None
    # 处理器声明 TRANSLATE_SKILLS 时只负责天命，普攻/超杀/技能簿子句照常翻译（如昆吾的「出手后，获得[连击]」）
    translate_skills = handled and _handler_translates_skills(handled_race)
    handler_translate_clauses = _handler_translate_clauses(handled_race) if handled else ()
    if handled:
        unit["handlers"] = ["handler:%d" % handled_race]
    elif spirit_plugins and base_race != _LOVE_BASE:
        # 有专属插件又没有专属处理器的本体：按本体挂插件，覆盖的原文在 take() 里不再进未建模清单
        for spirit_id, _original in spirit_plugins:
            if spirit_id == "精灵:7319:克制降魂":
                continue                  # 只在实际出现克制降魂子句时附加，避免究的通灵子句混挂该效果
            _attach(unit, spirit_id)

    def take(label, source, n, clause, translation_clause=None):
        """能翻译的子句挂内联插件；处理器仅放行明确交给翻译器的原句。"""
        source_clause = clause
        if translation_clause is not None:
            clause = translation_clause
        if source in ("normal", "ultimate", "legend") and any(
                pattern.fullmatch(_clause_text(source_clause)) for pattern in ENGINE_CLAUSES):
            return
        if not handled or translate_skills or source_clause in handler_translate_clauses:
            if base_race == _LOVE_BASE and unit["skills"].get(source, {}).get("id") in _LOVE_SKILLS:
                clause = _love_remainder(clause)
                if not clause:
                    return
            for spirit_id, original in spirit_plugins:
                if _clause_text(original) == _clause_text(clause):
                    _attach(unit, spirit_id)
                    return
                if original in clause:
                    _attach(unit, spirit_id)
                    clause = clause.replace(original, "", 1).strip("，,；; ")
                    break
            pid = "子句:%s:%s:%d" % (unit.get("race_id"), source, n)
            plugin, rest = translate_partial(clause, source, pid)
            if translation_clause is not None and rest:
                plugin = None                 # 分档动作只接受整档翻译，未翻译项保留原始天命子句
            if plugin is not None:
                if translation_clause is not None:
                    plugin["source"]["text"] = source_clause
                plugin = _apply_caster_base_to_lowest_health_effects(plugin, base_race)
                translated.append({"id": pid, "plugin": plugin})
                clauses.extend("%s：%s（部分未翻译）" % (label, x) for x in rest)
                return
        clauses.append("%s：%s" % (label, source_clause))

    for kind, label in (("normal", "普攻"), ("ultimate", "超杀")):
        for n, c in enumerate(unit["skills"][kind].get("clauses") or [], 1):
            take(label, kind, n, c)
    for entry in (unit.get("skill_book") or {}).values():
        for n, clause in enumerate(entry.get("clauses") or [], 1):
            if not handled or translate_skills:
                if base_race == _LOVE_BASE and entry["id"] in _LOVE_SKILLS:
                    clause = _love_remainder(clause)
                    if not clause:
                        continue
                pid = "子句:%s:%s:%d" % (unit.get("race_id"), entry["id"], n)
                plugin, rest = translate_partial(clause, entry.get("kind_hint") or "normal", pid,
                                                 skill_id=entry["id"])
                if plugin is not None:
                    plugin = _apply_caster_base_to_lowest_health_effects(plugin, base_race)
                    translated.append({"id": pid, "plugin": plugin})
                    clauses.extend("技能%s：%s（部分未翻译）" % (entry["id"], x) for x in rest)
                    continue
            clauses.append("技能%s：%s" % (entry["id"], clause))
    psychic_tier_context = False
    for n, clause in enumerate(split_clauses(legend_desc), 1):
        translation_clause = None
        if psychic_tier_context and re.match(r"^消耗\d+点及以上：", clause):
            translation_clause = "通灵时，根据消耗通灵之魂的数量获得额外效果：\n" + clause
        if "根据消耗通灵之魂的数量获得额外效果" in clause:
            psychic_tier_context = True
        if not clause.startswith("拥有"):
            if not handled or clause in handler_translate_clauses:
                take("天命", "legend", n, clause, translation_clause=translation_clause)
            continue
        if "免疫气势降低" in clause and "词条:免疫气势降低" in entry_ids:
            _attach(unit, "词条:免疫气势降低")
        for name, arg in entry_refs(clause):
            alias = _DAMAGE_REDUCTION_ALIAS.match(name)
            if alias:
                name, arg = "受伤降低", alias.group(1)
            full_name = name if arg is None else "%s·%s" % (name, arg)
            if name in ENGINE_ENTRIES:
                continue
            if name == "格挡之力":
                match = _BLOCK_POWER.search(clause)
                if match is None:
                    entries.append(full_name)
                else:
                    _attach_inline_entry(unit, name,
                                         {"effect": "改计数", "name": "格挡之力", "value": int(match.group(1))},
                                         "拥有子句直接赋予的格挡之力点数")
                continue
            pid = "词条:" + name
            if pid in entry_ids and name == "免疫":
                m = _HITS.search(clause)
                if m is None:
                    entries.append(full_name)
                    continue
                _attach(unit, {"id": pid, "params": {"hits": int(m.group(1))}})
                if "若己阵使用灵初战神" in clause:
                    entries.append(full_name)
            elif pid in entry_ids and arg is not None:
                value = parse_param(arg)
                if value is None:
                    entries.append(full_name)
                    continue
                _attach(unit, {"id": pid, "params": {"value": value * PARAM_SCALE.get(name, 1)}})
            elif pid in entry_ids:
                _attach(unit, pid)
            elif arg is not None:
                effect = make_status_effect(name, arg, clause)
                if effect is None:
                    entries.append(full_name)
                    continue
                _attach_inline_entry(unit, name, effect, "按 clauses.py 状态表生成状态（持续时间与次数取原句括号说明，没有说明时永久）")
            else:
                effect = make_status_effect(name, None, clause)
                if effect is None:
                    entries.append(full_name)
                    continue
                _attach_inline_entry(unit, name, effect, "按 clauses.py 状态表生成状态（持续时间与次数取原句括号说明，没有说明时永久）")
    for item in translated:                      # 子句插件排在词条插件之后，同一时机先结算常驻词条
        _attach(unit, item)
    return {"clauses": clauses, "entries": entries}


def _love_remainder(clause):
    """移除插件覆盖的分支；技能簿单独成条时整条消耗，连写时仅留未覆盖原文。"""
    return clause.replace(SPIRIT_PLUGINS[_LOVE_BASE][0][1], "").strip("；;，, \n")
