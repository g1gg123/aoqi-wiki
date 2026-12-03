"""自动装配：按技能描述、raceId 与养成编码给单位挂上词条插件、专属处理器、养成插件和子句翻译插件，
并列出未建模的子句与词条。"""
import copy
import json
import logging
from pathlib import Path
import re

from . import miracle as miracle_rules
from .clauses import (LIFE_MAX_UP_PATTERN, is_position_option_clause, is_position_option_tail,
                      make_status_effect, translate_partial)
from .plugins import PluginError, load_plugin
from .skills import PARAM_SCALE, entry_refs, parse_param, split_clauses

_HITS = re.compile(r"\[免疫\][^）]*?持续(\d+)次受击")
_WAR_GOD_UPGRADE = re.compile(r"强化至持续(\d+)次受击")
# 「若己阵使用灵初战神」（影月 6989 的[免疫]词条强化）：本体 6984 灵初雷，以及与之共用天命技 926984 的
# 6986 逆时空·殛战神女、皮肤 7433 夕辉映影·雷（三者同一天命技，按本体 raceId 常量判断）
WAR_GOD_RACES = (6984, 6986, 7433)
# 「优先攻击隐身状态的精灵」（女娲 6643 天命）/「优先攻击敌阵带有[X]的精灵」（撼空龙皇 7257 天命）：
# 装配时写进该单位的普攻与超杀骨架，作为选目标偏好
_STEALTH_PREFERENCE = re.compile(r"^优先攻击隐身状态的精灵$")
_STATUS_PREFERENCE = re.compile(r"^优先攻击敌阵带有\[([^\]]+)\]的精灵")
_PREFERENCE_SKILLS = ("normal", "ultimate")
_DRAGON = "[龙尊觉醒]"
_DAMAGE_REDUCTION_ALIAS = re.compile(r"^受伤降低(\d+(?:\.\d+)?%)$")
_BLOCK_POWER = re.compile(r"(\d+)点\[格挡之力\]")
# 「拥有」句里方括号之外可能还写着效果（7605「拥有[坚固防御·200]、生命值与生命上限提升200%」）。
# 早先只按 entry_refs 挂词条就 continue，方括号外的文字既不翻译也不进未建模（静默吞句）。
# 下面这几个模式用于把方括号外的剩余文字剥出来再决定：生命上限提升 / 无方括号属性提升 / 未建模。
_OWN_ENTRY = re.compile(r"\[[^\]]*\]")
_OWN_COUNT_BEFORE_ENTRY = re.compile(r"(\d+)(次|层|点)\s*(?=\[)")
_OWN_PARENTHETICAL = re.compile(r"[（(][^）)]*[）)]")
# 「拥有」句括号里夹着**数值/回合演化语义**时不能当纯说明剥掉（E10 假绿根治）：7698/7720 一类写法
# 「拥有[受伤降低·60%]（每5个己阵完整回合结束后，数值衰减20%，最低衰减至20%）」里的括号是效果本体，
# 剥掉就等于把「衰减」静默丢掉。这里只留判定用的白名单关键词，命中即整段括号保留进 remainder。
#
# 精细化说明（2026-11-27 全库核对）：规格列出的「持续」如果单独成词会把「拥有[免疫]（持续1次受击）」
# 这类**纯时长说明**也算成演化括号——全库 7529/7516/7238/7228/7210/6996/6989 共 7 只会因此从「已覆盖」
# 掉成「部分」，属于误报。所以「持续」只在同时带演化语义（叠加 / 回合数 / 衰减 / 最低…至）时才算，
# 独立的「持续N个大回合 / N次受击」仍按纯时长说明剥离（与改动前逐位一致）。
_OWN_EVOLVING_PARENTHETICAL = re.compile(r"衰减|每\d+个[^（）]*回合|最低[^（）]*至|最高[^（）]*至|叠加|上限|回合数|解除")
# 「拥有」句的 remainder 若已被精灵插件的 register 覆盖（原文逐字出现在登记里），只跳过未建模告警，
# 词条与「免疫气势降低」的自动装配照旧（规格 §2.7）。
_OWN_REMAINDER_SKIP_WARN = re.compile(r"\s+")
_OWN_IMMUNE_POWER = re.compile(r"免疫气势降低效果?")
_OWN_CONNECTORS_EDGE = re.compile(r"^[、，与和及]+|[、，与和及]+$")
_OWN_LIFE_MAX_UP = re.compile(LIFE_MAX_UP_PATTERN)
_SKILL_PREFIX = re.compile(r"^(?:普攻|超杀|天命)：")
_LOG = logging.getLogger(__name__)
SPIRIT_REQUIREMENTS = {}
# 精灵插件声明的伴生单位（本体 raceId → {"kind", "virtual_contract"}），由 build_spirit_registry 填入
SPIRIT_COMPANIONS = {}
# 异灵从本体继承的插件：养成插件（星神/元魂/星轮）与天命词条（如秩序的[固伤提升·1200]）；本体自己的精灵插件、
# 技能子句与[异灵超杀]不继承。精灵试用 trial-35：异灵与秩序破击率相同（1.94）、带[固伤提升·1200]、
# 每击随机增伤的波动范围与秩序（星神[诛敌不息]）一致。
# 2026-11-06（第九轮 t20 判读，`2026-11-05-异灵受击回气-判读.md` §6）：[灵初被动] 也不继承——异灵不是灵初，
# 实测异灵 7356 打满气势目标照样 +50（灵初本体 7355 是 0，64 条 0 反例）；同一张表也用于 inputs 里异灵模板
# skills/plugins 的整份深拷贝（`companion_plugin_skipped`），否则模板自带的「拥有[灵初被动]」仍会生效。
_COMPANION_INHERIT_PREFIXES = ("星神:", "元魂:", "星轮:", "词条:")
_COMPANION_INHERIT_SKIP = frozenset(("词条:异灵超杀", "词条:灵初被动"))


def _plugin_id(item):
    """插件项（字符串 ID 或 {"id": …, …} 字典）→ 插件 ID（其它形态返回 None）。"""
    return item if isinstance(item, str) else (item or {}).get("id")


def companion_plugin_skipped(plugin_id):
    """伴生单位（异灵）整份拷贝时要跳过的插件：与继承用的是同一张跳过表。"""
    return isinstance(plugin_id, str) and plugin_id in _COMPANION_INHERIT_SKIP


def companion_plugins_for_copy(plugins):
    """异灵模板 skills/plugins 整份深拷贝用的插件清单：去掉跳过表里的项（深拷贝，不共享入参）。"""
    return [copy.deepcopy(item) for item in plugins or ()
            if not companion_plugin_skipped(_plugin_id(item))]


def companion_inherited_plugins(owner_plugins, existing=()):
    """异灵从本体继承的插件项（深拷贝）；已有同 ID 的不重复。"""
    have = {_plugin_id(item) for item in existing or ()}
    out = []
    for item in owner_plugins or ():
        pid = _plugin_id(item)
        if (not isinstance(pid, str) or pid in have or companion_plugin_skipped(pid)
                or not pid.startswith(_COMPANION_INHERIT_PREFIXES)):
            continue
        have.add(pid)
        out.append(copy.deepcopy(item))
    return out

# 契约关系与契约精灵单位来自战报和阵型，召唤动作由引擎处理，不生成插件或记入未建模清单。
ENGINE_CLAUSES = (
    re.compile(r"^进入战斗时，携同1位神使进入战斗$"),
    re.compile(r"^若携带契约精灵，则在进入战斗时召唤契约精灵$"),
)

def _spirit_plugins_root(path=None):
    """精灵插件目录：显式路径优先，否则固定为程序目录下的 plugins/spirits。"""
    return Path(path) if path is not None else Path(__file__).resolve().parent.parent / "plugins" / "spirits"


def _scan_spirit_registry(root):
    """扫一遍精灵插件目录 → (原句表, 仅按子句挂载的集合, 依赖表, 伴生表)；不改模块级注册表。"""
    entries = {}
    on_clause = set()
    seen = set()
    requirements = {}
    companions = {}
    for full in sorted(root.rglob("*.json")):
        relative = full.relative_to(root).as_posix()
        try:
            with full.open(encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            raise PluginError("插件 %s 读取失败：%s" % (full, exc))
        plugin = load_plugin(data, str(full))
        pid = plugin["id"]
        requirements[pid] = list(plugin.get("requires") or [])
        if plugin.get("companion"):
            for entry in plugin["register"]:
                for race in entry["races"]:
                    companions[race] = dict(plugin["companion"])
        if pid in seen:
            raise PluginError("插件 ID %s 重复：%s" % (pid, full))
        seen.add(pid)
        for index, entry in enumerate(plugin["register"]):
            if entry["attach"] == "on_clause":
                on_clause.add(pid)
            for race in entry["races"]:
                entries.setdefault(race, []).append(
                    ((entry["order"], relative, index), (pid, entry["text"])))
    return ({race: [pair for key, pair in sorted(items, key=lambda item: item[0])]
             for race, items in entries.items()}, on_clause, requirements, companions)


def build_spirit_registry(path=None):
    """从精灵插件登记生成原句表与仅按子句挂载的插件集合。

    不给 path 时（模块导入那一次）顺带就地更新 SPIRIT_REQUIREMENTS / SPIRIT_COMPANIONS；
    给了 path（测试里的临时目录、热重载）只返回结果，不动模块级注册表。
    """
    plugins, on_clause, requirements, companions = _scan_spirit_registry(
        _spirit_plugins_root(path))
    if path is None:
        SPIRIT_REQUIREMENTS.clear()
        SPIRIT_REQUIREMENTS.update(requirements)
        SPIRIT_COMPANIONS.clear()
        SPIRIT_COMPANIONS.update(companions)
    return plugins, on_clause


def reload_spirit_registries(path=None):
    """热重载精灵插件注册表：新精灵/新命中的插件立刻生效，不用重启网页服务。

    - `SPIRIT_PLUGINS` / `ON_CLAUSE_PLUGINS` 重新赋值（装配时一律按模块属性读，换引用没问题）；
    - `SPIRIT_REQUIREMENTS` / `SPIRIT_COMPANIONS` **就地 clear() + update()**：inputs、trial_replay
      在 import 时已经拿走了这两个 dict 的引用，换引用会让它们一直看旧内容；
    - 置 `_BASE_HANDLER_RACES = None`：处理器新增 BASE_RACE_IDS 后，下次装配重新算。
    path 给了就用它（测试里的临时 plugins/spirits），否则按默认布局；返回各表条数（写日志用）。
    """
    global SPIRIT_PLUGINS, ON_CLAUSE_PLUGINS, _BASE_HANDLER_RACES
    plugins, on_clause, requirements, companions = _scan_spirit_registry(
        _spirit_plugins_root(path))
    SPIRIT_PLUGINS, ON_CLAUSE_PLUGINS = plugins, on_clause
    SPIRIT_REQUIREMENTS.clear()
    SPIRIT_REQUIREMENTS.update(requirements)
    SPIRIT_COMPANIONS.clear()
    SPIRIT_COMPANIONS.update(companions)
    _BASE_HANDLER_RACES = None
    return {"plugins": len(plugins), "on_clause": len(on_clause),
            "requirements": len(requirements), "companions": len(companions)}


# 专属插件仅覆盖通用翻译器不能安全表达的少数句式；原文用于装配时精确去重。
SPIRIT_PLUGINS, ON_CLAUSE_PLUGINS = build_spirit_registry()
# 灵初五王与灵初龙脉五王（用户提供，图鉴与技能配置里都没有标记）
LINGCHU_FIVE_KINGS = (6874, 7295, 6924, 7297, 6567, 6807, 6790, 6958, 7299, 6658, 6805, 7257, 7397)
# 灵初梦之队按本体 raceId 识别，皮肤由 base_race_id 归一。
LINGCHU_DREAM_TEAM = (6471, 6496, 6501, 6510, 6506, 6491, 6486)
# 本体 → 可继承其神运技（天命）效果、并在变身时使用其技能的契约精灵名单（inputs._inherit_contract）
INHERIT_CONTRACT = {7532: LINGCHU_FIVE_KINGS}
# 继承时跳过的契约插件：阿瑞斯圣盾形态辅助只属于阿瑞斯本体形态 7398（trial-27 B1/A1：极变身为 7397、无辅助灵盾）
INHERIT_SKIP = frozenset(("精灵:7397:圣盾形态",))
_LOVE_BASE = 7042
_LOVE_SKILLS = frozenset((107109, 207109, 107043, 207043))
# 精灵试用 trial-23：蜜蕊可的「恢复自身X%」按施放者基础生命，坎德尔按被治疗者，两者文字相同。
# 果宝战神 7690 的「恢复自身X%」同样按施放者基础生命（官方原文写「自身」，非被治疗者）
HEAL_BY_CASTER = frozenset((7274, 7282, 7690))
ENTRY_STATUS_NAMES = frozenset(("星月同辉", "星月异彩", "创始合一", "创始开初"))
# 「拥有N次[X]」里的 N 是状态自身份数（开战即持有）的词条；其余词条的 N 是触发次数
ENTRY_CHARGE_STATUSES = frozenset(("危机信号",))
CRISIS_CHARGES = 5                    # 天命没写次数时按词条默认份数（clauses.CRISIS_CHARGES 同值）
# 内联发放这些状态时还要挂上它们的「获得后」词条插件，负责把状态转成实际效果
ENTRY_ON_GAIN_STATUSES = frozenset(("色彩同调", "同调灵力", "执辉圣骑", "无极灵力",
                                    "净穹灵力", "净邪断魄", "沉梦初醒", "终答智慧", "至元御寰",
                                    "魔术变幻", "月相轮转", "强化消除", "铁驭征伐", "孤灯寻秘",
                                    "命运领域·空", "命运领域·诛", "命运领域·降", "命运领域·劫",
                                    # 第 2 批 C1：内联发放这些状态时同样要挂上它们的词条插件
                                    "愚者冒险", "天兔猎鹰", "力量试炼", "守护骑士", "渡劫金丹",
                                    "回春仙丹", "迷魇缚茧", "炎统之力", "斩神使命", "极光盾",
                                    "湮灭龙息", "湮灭龙怒", "天道封魔", "圣冠之力",
                                    # 第 2 批 C2：内联发放这些状态时同样要挂上它们的词条插件
                                    "莲座祝福", "神风聚灵", "女仆助力·茜茜", "命运审判", "幻奏迷心",
                                    "最速之矛", "奇迹天穹", "圣火助力", "奥秘灵力", "冥翼诅咒",
                                    "天虹幻渊", "爱侣", "杀神戮魂", "凛冬灵力",
                                    "暴击乏力", "惊霆雷涌", "命运之轮", "奥秘灵力", "群星闪避",
                                    # 第 3 批 D1：内联发放这些状态时同样要挂上它们的词条插件
                                    "焚烬封魔", "钥启神光",
                                    # Wave12 Batch A（2026-12-03）：[和鸣之力] 由英雄技 306722 授予，
                                    # 内联发放时必须挂上 plugins/entries/和鸣之力.json（受击后消耗并扣敌阵 2 魂）
                                    "和鸣之力"))
# 独立计时状态的名后缀（「前N个大回合各挂一份」用）：挂插件时按前缀找词条
ENTRY_TIMER_SUFFIX = "·计时"


def _apply_caster_base_to_lowest_health_effects(plugin, base_race):
    """蜜蕊可按来源精灵的基础生命计算最低生命目标的治疗与灵盾。"""
    if base_race not in HEAL_BY_CASTER:
        return plugin
    for trigger in plugin.get("triggers", ()):
        target = trigger.get("target") or ""
        if not target.startswith(("己阵生命值最低", "己阵存活生命值最低",
                                  "己阵存活同纵列生命值最低", "己阵同纵列生命值最低")):
            continue
        for effect in trigger.get("do", ()):
            if effect.get("effect") in ("回血", "加灵盾"):
                effect["base"] = "owner"
    return plugin

# 这些词条由 Engine.begin 根据龙尊标签与极限战力统一发放权能状态。
# 其余词条（含本批新增的 12 个）一律走正常装配：`plugins/entries/` 里有插件就挂上。
ENGINE_ENTRIES = frozenset(("龙尊觉醒",))

# 机制需要当前插件选择器不具备的分段、动态目标或战斗队列判定，本任务保留未建模并给出原因。
UNMODELED_ENTRIES = {
    "吞噬灵力": "[尘渊新界]与封印移除未建模",
}

# E11（Phase 3 batch1）：引擎**内置机制名**白名单——它们没有 plugins/entries 插件、也不在
# clauses 的状态表里，但语义由引擎/处理器/精灵插件自身实现（或由子句合法生成），
# 非「拥有」句里引用它们是合法的，不能当成未知词条。
# 全库 193 只逐条核对（2026-11-27）：这张表 + clauses 的 _STATUSES + plugins/entries + 连击类，
# 恰好让「未建模词条」保持为空；表外新增名会立刻落进 unmodeled["entries"]。
ENGINE_BUILTIN_ENTRIES = frozenset((
    # [集中·全体/横向/纵向]：clauses 的内部状态名（基础名「集中」），由引擎改写攻击目标实现
    "集中", "集中·全体", "集中·横向", "集中·纵向",
    # 引擎原生内置状态：由引擎自己挂/读，没有词条插件也不需要（规格 §2.7 明确列出）
    "无法回血", "变身", "变身契约", "龙形态", "免疫气势降低",
    # 通灵 / 龙尊 / 阵营资源类
    "轮回灵力", "气运纵横", "龙尊权能", "圣裁灵力", "罪裁灵力", "乐颂灵愿", "幽忆灵力",
    "秩序龙魂", "秩序灵力", "元素火种", "元素环链", "元素之心", "战意", "战神领域", "战神不息",
    "决战之敌", "生灵赐福", "解神掌控", "解神印记", "意驭虚形", "希望领域", "玄皇之力", "冥皇之力",
    "元皇之力", "界皇之力", "虚构神域", "虚构灵力", "骸笔成界", "噬神灵界",
    # 2026-12-03 Wave12 Batch A：「和鸣之力」已有 plugins/entries 词条插件（由 306722 授予、按受击后消费），
    # 不再是「没有插件、语义由处理器实现」的内置名——留在白名单会把未建模清单里的它静默吞掉，
    # 也会让装配跳过这条词条。
    "超星龙息", "超级龙神", "超级蓄能", "永久气势补给", "爱心泉涌", "无限幻梦", "因缘果报",
    # 「女仆助力」系列：由对应精灵插件按名字发放/消费（洛世琦 7523、伊丽莎白 6933）
    "女仆助力·洛世琦", "女仆助力·伊丽莎白",
))


def _base_handler_races():
    """声明了 BASE_RACE_IDS 的处理器所覆盖的本体 raceId；其余处理器只按 raceId 精确匹配（皮肤技能号可能不同）。"""
    global _BASE_HANDLER_RACES
    if _BASE_HANDLER_RACES is None:
        from .handlers import load_handlers
        _BASE_HANDLER_RACES = frozenset(b for mod in set(load_handlers().values())
                                        for b in getattr(mod, "BASE_RACE_IDS", ()))
    return _BASE_HANDLER_RACES


_BASE_HANDLER_RACES = None


def base_handler_race(base_race_id, handler_races):
    """本体 raceId → 声明了该本体 BASE_RACE_IDS 的处理器给自己注册的 raceId（没有则 None）。

    只在本体 raceId **自身没有注册处理器**时由装配使用：6248/6362/7560 这类处理器
    把自己也写进了 RACE_IDS，它们走的是精确命中分支，不会落到这里。
    """
    base = _race_number(base_race_id)
    if not isinstance(base, int):
        return None
    from .handlers import load_handlers
    registry = load_handlers()
    for candidate in sorted(set(handler_races or ())):
        mod = registry.get(candidate)
        if mod is None or base not in (getattr(mod, "BASE_RACE_IDS", ()) or ()):
            continue
        if base in getattr(mod, "RACE_IDS", ()):
            continue                                  # 本体自己已注册：交给精确命中分支
        return _race_number(candidate)
    return None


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
        # 同一处理器模块声明了多个 RACE_IDS（如 race_6986 的 6986 与 7433）时实际指向同一实现，
        # 不存在歧义，避免在多线程/多进程模拟时反复刷屏告警。
        from .handlers import load_handlers
        handlers = load_handlers()
        distinct = {handlers[m] for m in matches if m in handlers}
        if not (all(m in handlers for m in matches) and len(distinct) == 1):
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


def _handler_covered_clauses(race_id):
    """处理器已经实现了同样效果、由装配处登记为「已由处理器覆盖」的原句。

    这些原句既不生成子句插件（避免与处理器重复发放），也不计入未建模清单。
    """
    from .handlers import load_handlers
    return tuple(getattr(load_handlers().get(race_id), "HANDLER_COVERED_CLAUSES", ()))


def _attach(unit, item):
    if item not in unit["plugins"]:
        unit["plugins"].append(item)


def _attach_spirit(unit, plugin_id):
    """挂载精灵插件及其声明的通用依赖插件。"""
    _attach(unit, plugin_id)
    for dependency in SPIRIT_REQUIREMENTS.get(plugin_id, ()):
        _attach(unit, dependency)


def _attach_inline_entry(unit, name, effect, note):
    """把一个精确可表达的开战词条生成为内联插件。"""
    pid = "词条:" + name
    plugin = {"id": pid, "name": name, "status": "待验证",
              "source": {"kind": "官方词条", "name": name}, "note": note,
              "triggers": [{"when": "开战", "target": "自身", "do": [effect]}]}
    _attach(unit, {"id": pid, "plugin": plugin})


def _war_god_immunity_entry(clause, hits):
    """「拥有[免疫]（持续N次受击；若己阵使用灵初战神，则强化至持续M次受击）」的条件词条。

    己阵上阵单位（含契约）里有灵初战神（本体 6984，或共用天命技 926984 的 6986/7433）时免疫取强化值，
    否则取原值；两条互斥的开战触发器各发一次（影月 6989 天命；待验证）。
    """
    upgraded = _WAR_GOD_UPGRADE.search(clause)
    strong = int(upgraded.group(1)) if upgraded is not None else hits

    def gain(count):
        return {"effect": "加状态", "name": "免疫", "tags": ["正面"],
                "duration": {"unit": "受击", "left": count}}

    return {"id": "词条:免疫", "name": "免疫", "status": "待验证",
            "source": {"kind": "官方词条", "name": "免疫"},
            "note": "开战时按己阵是否使用灵初战神（本体 %s）决定免疫次数：有则 %d 次、无则 %d 次（待验证）"
                    % ("、".join(str(race) for race in WAR_GOD_RACES), strong, hits),
            "triggers": [
                {"when": "开战", "if": {"team.race_in": list(WAR_GOD_RACES)}, "target": "自身",
                 "do": [gain(strong)]},
                {"when": "开战", "if": {"team.no_race_in": list(WAR_GOD_RACES)}, "target": "自身",
                 "do": [gain(hits)]}]}


def _apply_target_preference(unit, rule):
    """把选目标偏好写进该单位的普攻与超杀骨架；技能已有其他 target_rule 时不覆盖。"""
    for kind in _PREFERENCE_SKILLS:
        skill = (unit.get("skills") or {}).get(kind)
        if isinstance(skill, dict) and not skill.get("target_rule"):
            skill["target_rule"] = dict(rule)


def _clause_text(text):
    """去掉公开子句数据使用的技能类型前缀，用于与精灵插件原文匹配。"""
    return _SKILL_PREFIX.sub("", (text or "").strip(), count=1)


def _entry_known(name, entry_ids):
    """词条基础名是否「已知」：词条插件 / 引擎内置状态表 / 引擎内置机制名 / 额外出手类。

    E11（Phase 3 batch1）：非「拥有」句里出现 `[词条名]` 时用它判断要不要落进未建模清单。
    只读判定，不改任何装配结果。
    """
    from .clauses import _EXTRA, _STATUSES
    from .effects import EXTRA_KINDS

    if "词条:" + name in entry_ids:
        return True
    return name in _STATUSES or name in ENGINE_BUILTIN_ENTRIES or name in _EXTRA or name in EXTRA_KINDS


def _unknown_entry_refs(clause):
    """非「拥有」句里的 `[词条名]`（基础名 = 去掉 `·参数`）→ 原文出现顺序的名单。"""
    out = []
    for match in re.finditer(r"\[([^\]]+)\]", clause or ""):
        name = match.group(1).split("·")[0]
        if name and name not in out:
            out.append(name)
    return out


def _own_clause_remainder(clause):
    """「拥有…」子句去掉方括号词条后剩下的文字（判断方括号外还有没有别的效果）。

    剥离规则：去掉 `[...]`、紧贴方括号的份数前缀（N次/N点/N层）、**纯说明性**括号、「免疫气势降低效果」
    与首尾连接词。返回剩余文字（可能为空串）。

    E10（Phase 3 batch1）：含数值/回合演化语义的括号（衰减、每N个…回合、最低/最高…至、叠加、上限、回合数、解除）
    **绝不剥离**——它们是效果本体（7720「拥有[受伤降低·60%]（每5个己阵完整回合结束后，数值衰减20%，
    最低衰减至20%）」），剥掉就等于把「衰减」静默丢掉。
    单独的「持续N个大回合 / N次受击」是纯时长说明，仍按说明剥离（全库 7 只据此保持「已覆盖」，零误报）。
    """
    body = clause[len("拥有"):]
    body = _OWN_COUNT_BEFORE_ENTRY.sub("", body)
    kept = []

    def keep_evolving(match):
        text = match.group(0)
        if _OWN_EVOLVING_PARENTHETICAL.search(text):
            kept.append(text)
            return " \x00%d\x00 " % (len(kept) - 1)
        return ""

    body = _OWN_PARENTHETICAL.sub(keep_evolving, body)
    body = _OWN_ENTRY.sub("", body)
    body = _OWN_IMMUNE_POWER.sub("", body)
    body = _OWN_CONNECTORS_EDGE.sub("", body.strip())
    for index, text in enumerate(kept):
        body = body.replace("\x00%d\x00" % index, text[1:-1])
    return _OWN_CONNECTORS_EDGE.sub("", body.strip())


def _split_own_remainder(remainder):
    """「拥有」句的剩余文字 → (生命上限提升比例或 None, 还要继续处理的文字)。"""
    match = _OWN_LIFE_MAX_UP.search(remainder)
    if match is None:
        return None, _OWN_CONNECTORS_EDGE.sub("", remainder.strip())
    rate = float(match.group(1)) / 100
    left = remainder[:match.start()] + remainder[match.end():]
    return rate, _OWN_CONNECTORS_EDGE.sub("", left.strip())


# 出手次数/层数分档表头与档位行（第 1 批就有的两种写法；处理器审计也按它们过滤表头）
_TIER_HEADER_RE = re.compile(
    r"^(?:出手前|出手后)，(?:若.+?，则)?根据(?:当前大回合(?:释放超杀|出手)的次数|"
    r"\[[^\]]+\]的层数)获得额外效果：$")
_TIER_LINE_RE = re.compile(r"^(?:第\d+次(?:及以上|及以后)?|\d+层以上)：")
# 处理器单位的天命「拥有」分支照常挂词条；只有非「拥有」的子句会被处理器整体跳过，需要审计
_OWN_TIER_HEADER = re.compile(r"^拥有[^：\[]*：")


def _is_auditable_legend_clause(clause, covered=()):
    """处理器单位里「既没被处理器覆盖、也没有被翻译」的可执行天命子句（第 2 批 F1）。

    只用于 coverage 的「处理器覆盖未审计」一栏，不影响建模状态统计：
    - 引擎自己实现的（ENGINE_CLAUSES）、处理器声明已覆盖的（HANDLER_COVERED_CLAUSES）不算；
    - 选目标偏好已由装配写进技能骨架，不算；
    - 分档表头只是上下文（不是可执行动作），不算；档位行算（它们是具体效果）。
    """
    text = _clause_text(clause)
    if any(pattern.fullmatch(text) for pattern in ENGINE_CLAUSES):
        return False
    if any(item in (text, clause) for item in covered):
        return False
    stripped = clause.strip()
    if _TIER_HEADER_RE.match(stripped):
        return False
    if is_position_option_tail(clause):
        return False
    if _STEALTH_PREFERENCE.match(stripped) or _STATUS_PREFERENCE.match(stripped):
        return False
    return True


def assemble_unit(unit, legend_desc, entry_ids, handler_races, progression_items_list=(),
                  texts_of=None, base_of=None, handler_aliases=None, audit_handlers=None):
    """天命技 + 词条库 + 养成插件清单 → 就地挂插件、处理器与标签，返回未建模的子句与词条。

    audit_handlers：传入列表时，有专属处理器的单位里既没被处理器覆盖、也没被翻译的可执行天命子句
    会追加进这个列表（coverage 的「处理器覆盖未审计」一栏用；不影响建模状态统计）。

    progression_items_list 是调用方按背包星神/星灵/元魂编码查好的插件项（字符串或
    {"id", "params"}，只含已建模的），重复项只挂一次。
    """
    unit.setdefault("plugins", [])
    unit.setdefault("handlers", [])
    unit.setdefault("tags", [])
    # 词条库可以是集合，也可以是 load_dir 返回的「ID → 插件」字典：统一按 ID 判断
    entry_ids = set(entry_ids.keys()) if isinstance(entry_ids, dict) else set(entry_ids)
    base_race = unit.get("base_race_id", unit.get("race_id"))
    if base_race in LINGCHU_DREAM_TEAM and "灵初梦之队" not in unit["tags"]:
        unit["tags"].append("灵初梦之队")
    if base_race in miracle_rules.TEAM_RACES and miracle_rules.TEAM_TAG not in unit["tags"]:
        unit["tags"].append(miracle_rules.TEAM_TAG)
    # 灵初奇迹五王：五种奇迹的效果插件都挂上（只在 skill.miracle 命中的那一段生效），超杀子句由奇迹机制覆盖
    is_king = base_race in miracle_rules.KING_RACES
    if is_king:
        for pid in miracle_rules.PLUGIN_IDS:
            _attach(unit, pid)
    if _DRAGON in (legend_desc or "") and "龙尊" not in unit["tags"] \
            and (unit.get("relation") or {}).get("kind") != "异灵":
        # 异灵不参与龙尊（2026-10-09 秩序异灵修正规格 A5）：不打「龙尊」标签，也就分不到[龙尊权能]
        unit["tags"].append("龙尊")
    attached_ids = {item if isinstance(item, str) else item.get("id") for item in unit["plugins"]}
    for item in progression_items_list:
        pid = item if isinstance(item, str) else item.get("id")
        if pid not in attached_ids:
            _attach(unit, item)
            attached_ids.add(pid)
    clauses, entries, translated = [], [], []
    companion = _alien_companion(unit, entry_ids, handler_races, clauses, entries,
                                 registered=SPIRIT_PLUGINS.get(base_race, ()))
    if companion is not None:
        unit["companion"] = companion
    spirit_plugins = SPIRIT_PLUGINS.get(base_race, ())
    if base_race == _LOVE_BASE:                  # 本体或皮肤实际使用覆盖技能时才挂（不看本体归属）
        skills = list(unit["skills"].values()) + list((unit.get("skill_book") or {}).values())
        if any(skill.get("id") in _LOVE_SKILLS for skill in skills):
            _attach_spirit(unit, spirit_plugins[0][0])
    race_id = unit.get("race_id")
    handled_race = race_id if race_id in handler_races else None
    if handled_race is None and base_race in handler_races and base_race in _base_handler_races():
        handled_race = base_race                 # 处理器声明了 BASE_RACE_IDS：同本体的皮肤也用它
    base_alias = None
    if handled_race is None and base_race in _base_handler_races() and base_race not in handler_races:
        # 本体 raceId 自身**没有注册处理器**、但某个处理器把本体写进了 BASE_RACE_IDS 时，
        # 用它注册的那个 raceId 处理该单位（R2-A1：6984 族 → handler:6986）。
        # 6248/6362/7560 这些「本体本身已注册」的处理器永远不会命中这一条，
        # 既有装配结果与 alias 记录逐位不变。
        base_alias = base_handler_race(base_race, handler_races)
        if base_alias is not None:
            handled_race = base_alias
    if handled_race is None:
        alias = sibling_handler_race(race_id, base_race, handler_races, texts_of, base_of)
        if alias is not None:
            handled_race = alias
            if handler_aliases is not None:
                handler_aliases.append({"uid": unit.get("uid"), "race_id": race_id,
                                        "handler_race": alias, "reason": "同本体技能原文一致"})
    if base_alias is not None and handler_aliases is not None:
        handler_aliases.append({"uid": unit.get("uid"), "race_id": race_id,
                                "handler_race": base_alias, "reason": "同本体（BASE_RACE_IDS）"})
    handled = handled_race is not None
    # 处理器声明 TRANSLATE_SKILLS 时只负责天命，普攻/超杀/技能簿子句照常翻译（如昆吾的「出手后，获得[连击]」）
    translate_skills = handled and _handler_translates_skills(handled_race)
    handler_translate_clauses = _handler_translate_clauses(handled_race) if handled else ()
    handler_covered_clauses = _handler_covered_clauses(handled_race) if handled else ()
    if handled:
        unit["handlers"] = ["handler:%d" % handled_race]
    elif spirit_plugins and base_race != _LOVE_BASE:
        # 有专属插件又没有专属处理器的本体：按本体挂插件，覆盖的原文在 take() 里不再进未建模清单
        for spirit_id, _original in spirit_plugins:
            if spirit_id in ON_CLAUSE_PLUGINS:
                continue                  # 只在实际出现克制降魂子句时附加，避免究的通灵子句混挂该效果
            _attach_spirit(unit, spirit_id)

    def covered_by_register(text):
        """这段原文是否已被该精灵的插件 register 覆盖（E10：只用于跳过未建模告警，不影响装配）。"""
        flat = _OWN_REMAINDER_SKIP_WARN.sub("", text or "")
        if not flat:
            return False
        for _spirit_id, original in spirit_plugins:
            if not original:
                continue
            original_flat = _OWN_REMAINDER_SKIP_WARN.sub("", original)
            if flat in original_flat or _clause_text(original) == _clause_text(text):
                return True
        return False

    def take(label, source, n, clause, translation_clause=None, strict_translation_clause=False,
             multiplier=None, pid_tag=None, skill_id=None):
        """能翻译的子句挂内联插件；处理器仅放行明确交给翻译器的原句。

        pid_tag：插件 ID 里加一段标签（通灵形态技能用 psychic_form，见下面的形态技能循环）。
        skill_id：本条子句所属的技能号。给了它以后，出手时机的触发器带 `skill.id` 条件，只在这个
        技能出手时生效（技能簿子句与通灵形态技能都这样）；没给时普攻/超杀按技能类别触发。
        """
        source_clause = clause
        if translation_clause is not None:
            clause = translation_clause
        if source in ("normal", "ultimate", "legend") and any(
                pattern.fullmatch(_clause_text(source_clause)) for pattern in ENGINE_CLAUSES):
            return
        if any(covered in (_clause_text(source_clause), source_clause)
               for covered in handler_covered_clauses):
            return                            # 处理器已实现同样效果：不重复发放，也不计入未建模
        if not handled or translate_skills or source_clause in handler_translate_clauses:
            skill_of_source = unit["skills"].get(source, {}).get("id")
            effective_skill_id = skill_id if skill_id is not None else skill_of_source
            if base_race == _LOVE_BASE and effective_skill_id in _LOVE_SKILLS:
                clause = _love_remainder(clause)
                if not clause:
                    return
            for spirit_id, original in spirit_plugins:
                if (_clause_text(original) == _clause_text(source_clause)
                        or _clause_text(original) == _clause_text(clause)):
                    _attach_spirit(unit, spirit_id)
                    return
                if original in source_clause or original in clause:
                    _attach_spirit(unit, spirit_id)
                    source_clause = source_clause.replace(original, "", 1).strip("，,；; ")
                    clause = clause.replace(original, "", 1).strip("，,；; ")
                    break
            if pid_tag:
                pid = "子句:%s:%s:%s:%d" % (unit.get("race_id"), pid_tag, source, n)
            else:
                pid = "子句:%s:%s:%d" % (unit.get("race_id"), source, n)
            plugin, rest = translate_partial(clause, source, pid, multiplier=multiplier,
                                             skill_id=skill_id)
            if strict_translation_clause and rest:
                plugin = None                 # 分档动作只接受整档翻译，未翻译项保留原始天命子句
            if plugin is not None:
                if translation_clause is not None:
                    plugin["source"]["text"] = source_clause
                plugin = _apply_caster_base_to_lowest_health_effects(plugin, base_race)
                for trigger in plugin.get("triggers", ()):
                    for effect in trigger.get("do", ()):
                        # 内联发这些状态时必须挂上它们的词条插件：
                        # 「获得后」类（[连携]、[色彩同调]）靠插件把状态转成实际效果，
                        # 独立计时（<状态名>·计时）靠插件在每个完整回合结束后逐份结算；
                        # 不带插件的状态（[免疫]等）由对应词条自己处理参数，这里不额外挂。
                        if effect.get("effect") != "加状态":
                            # 「获得N次[X]」用单位计数器表示的点数状态（[圣火助力]等）也可能是
                            # 「获得后」类词条，这里一并按名字挂上
                            names = [effect.get("name")] if effect.get("effect") == "改计数" else []
                        else:
                            names = [effect["name"]]
                        for name in names:
                            with_timer = name.endswith(ENTRY_TIMER_SUFFIX)
                            candidate = name[:-len(ENTRY_TIMER_SUFFIX)] if with_timer else name
                            if not (with_timer or name in ENTRY_STATUS_NAMES
                                    or effect.get("gain_counter") or name in ENTRY_ON_GAIN_STATUSES):
                                continue
                            entry_id = "词条:" + candidate
                            if entry_id in entry_ids:
                                _attach(unit, entry_id)
                translated.append({"id": pid, "plugin": plugin})
                clauses.extend("%s：%s（部分未翻译）" % (label, x) for x in rest)
                return
        # E11（Phase 3 batch1）：非「拥有」句里引用、却既没有词条插件也没有引擎内置实现的
        # [词条名]，必须进未建模清单——否则「整句没翻译」只说明句子没翻，「词条缺失」会被隐藏。
        # 有专属处理器的单位不在这里重复报：它们的未建模子句走「clauses + handler_unaudited」两条既有通道，
        # 词条覆盖属于处理器自己的契约（6362 的 [复生·Ⅲ] 就是「处理器有意不实现、整句留在未建模」的例子）。
        if not handled:
            for name in _unknown_entry_refs(source_clause):
                if not _entry_known(name, entry_ids) and name not in entries:
                    entries.append(name)
        clauses.append("%s：%s" % (label, source_clause))

    tier_header_re = _TIER_HEADER_RE
    tier_line_re = _TIER_LINE_RE

    def translate_skill(kind, label, skill, pid_tag=None, skill_id=None, shared_texts=None,
                        unrestricted_texts=None):
        """翻译一个技能位的普攻/超杀子句（本体技能与通灵形态技能共用同一套规则）。

        pid_tag/skill_id 见 take()：通灵形态技能用 `子句:<raceId>:psychic_form_<kind>:<序号>`，
        并且只在该形态技能号出手时触发。shared_texts 里的原文（与本体同类技能逐字相同）不再重复挂插件。
        unrestricted_texts：给了 skill_id 时，这些原文仍按技能类别触发、不加 skill.id 条件（本体与形态共用的子句）。
        """
        if not isinstance(skill, dict):
            return
        tier_header = None
        clauses_of_skill = skill.get("clauses") or []
        for n, c in enumerate(clauses_of_skill, 1):
            if kind == "ultimate" and is_king:
                continue                        # 奇迹五王的超杀由奇迹机制覆盖（[奇迹连打]分段 + 奇迹插件），不再逐句翻译
            # 旧输入没有分类字段，仍按原技能位装配；显式未知/非攻击类别不能套用该位的攻击触发器。
            if ("kind_hint" in skill and skill["kind_hint"] is None
                    and ("skill_class" not in skill or skill["skill_class"] is not None)):
                clauses.append("%s：%s（不按普攻/超杀翻译：%s）"
                               % (label, c, skill.get("kind_source") or "类别未确定"))
                continue
            if shared_texts is not None and _clause_text(c) in shared_texts:
                # 形态技能与本体同类技能的子句逐字相同：不重复挂插件。本体那条插件按技能类别
                # （skill.kind）判定，通灵形态技能替换进来以后类别不变，所以本体那条在形态出手时照常触发；
                # 若再挂一条带 skill.id 的形态插件，同一次出手会结算两次。
                continue
            translation_clause = None
            lines = c.splitlines()
            if len(lines) > 1 and tier_header_re.match(lines[0].strip()):
                tier_header = lines[0].strip()
            elif tier_header_re.match(c.strip()):
                tier_header = c.strip()
                continue                        # 分档表头只提供上下文，不是可执行子句
            elif tier_header and tier_line_re.match(c.strip()):
                translation_clause = tier_header + "\n" + c.strip()
            else:
                tier_header = None
            if (translation_clause is None and c.startswith("若") and n > 1
                    and clauses_of_skill[n - 2].startswith("出手后，")):
                # 官方原文「出手后，A；若X，则B」：分号后没有时机头的条件句仍属于「出手后」，补回时机头再翻译
                # （用户 2026-10-08 确认统一按出手后处理）
                translation_clause = "出手后，" + c
            # 战斗输入的技能条目带顶层 multiplier；覆盖统计直接用 parse_skill 结果，倍率在 attack 下
            multiplier = skill.get("multiplier") or (skill.get("attack") or {}).get("multiplier")
            clause_skill_id = skill_id
            if unrestricted_texts is not None and _clause_text(c) in unrestricted_texts:
                clause_skill_id = None
            take(label, kind, n, c, translation_clause=translation_clause, multiplier=multiplier,
                 pid_tag=pid_tag, skill_id=clause_skill_id)

    own_clause_texts = {}
    for kind in ("normal", "ultimate"):
        own_clause_texts[kind] = {_clause_text(c) for c in
                                  ((unit["skills"].get(kind) or {}).get("clauses") or [])}
    # 通灵形态技能的普攻/超杀原文也要装配（通灵后 psychic_runtime 用 set_skill 换成这两个技能）。
    # 形态数据由 inputs._attach_psychic 写进 unit["psychic"]["form"]（本体 raceId+1 的技能条目），
    # inputs._assemble 先挂 psychic 再装配。
    psychic = unit.get("psychic") if isinstance(unit.get("psychic"), dict) else None
    form = psychic.get("form") if psychic is not None else None
    form = form if isinstance(form, dict) else None
    # 战报用过的形态技能已在技能簿里，由下面的技能簿循环按 skill.id 翻译；形态循环再翻一遍会让
    # 同一次出手结算两次（第 2 批验收：trial-28-d 闪避灵力 +700 两次）。
    book_ids = {str(entry.get("id")) for entry in (unit.get("skill_book") or {}).values()
                if isinstance(entry, dict)}
    form_skills = {}
    for kind in ("normal", "ultimate"):
        form_skill = (form or {}).get(kind)
        if isinstance(form_skill, dict):
            form_skills[kind] = form_skill
    for kind, label in (("normal", "普攻"), ("ultimate", "超杀")):
        own = unit["skills"][kind]
        form_skill = form_skills.get(kind)
        if form_skill is None or not isinstance(own, dict) or own.get("id") is None:
            translate_skill(kind, label, own)
            continue
        # 有通灵形态时，本体子句只在本体技能号出手时触发：形态技能替换进来以后技能类别不变，
        # 按类别触发的本体子句会在形态出手时误触发。与形态逐字相同、且形态不由技能簿负责的子句
        # 才保持按类别触发（一份插件同时覆盖本体与形态）。
        form_texts = {_clause_text(c) for c in (form_skill.get("clauses") or [])}
        shared = form_texts if str(form_skill.get("id")) not in book_ids else set()
        translate_skill(kind, label, own, skill_id=own.get("id"), unrestricted_texts=shared)
    for kind, label in (("normal", "通灵形态普攻"), ("ultimate", "通灵形态超杀")):
        form_skill = form_skills.get(kind)
        if form_skill is None or str(form_skill.get("id")) in book_ids:
            continue
        translate_skill(kind, label, form_skill, pid_tag="psychic_form",
                        skill_id=form_skill.get("id"), shared_texts=own_clause_texts[kind])

    for entry in (unit.get("skill_book") or {}).values():
        # 官方类别是「召唤技／恢复技」这类非攻击基类，或类别未确定（kind_hint 为 None）时，
        # 不能默认按普攻翻译（旧实现写的是 entry.get("kind_hint") or "normal"）。
        # 保留未建模子句与原因；重放侧对这些技能同样记「其他技能」、不做技能预测，两边口径一致。
        book_kind = entry.get("kind_hint", "normal")
        for n, clause in enumerate(entry.get("clauses") or [], 1):
            if book_kind is None:
                clauses.append("技能%s：%s（不按普攻/超杀翻译：%s）"
                               % (entry["id"], clause,
                                  entry.get("kind_source") or "类别未确定"))
                continue
            if not handled or translate_skills:
                if base_race == _LOVE_BASE and entry["id"] in _LOVE_SKILLS:
                    clause = _love_remainder(clause)
                    if not clause:
                        continue
                pid = "子句:%s:%s:%d" % (unit.get("race_id"), entry["id"], n)
                plugin, rest = translate_partial(clause, book_kind, pid, skill_id=entry["id"])
                if plugin is not None:
                    plugin = _apply_caster_base_to_lowest_health_effects(plugin, base_race)
                    translated.append({"id": pid, "plugin": plugin})
                    clauses.extend("技能%s：%s（部分未翻译）" % (entry["id"], x) for x in rest)
                    continue
            clauses.append("技能%s：%s" % (entry["id"], clause))
    psychic_tier_context = False
    action_tier_context = None
    position_option_seen = False
    for n, clause in enumerate(split_clauses(legend_desc), 1):
        translation_clause = None
        strict_translation_clause = False
        if psychic_tier_context and re.match(r"^消耗\d+点及以上：", clause):
            translation_clause = "通灵时，根据消耗通灵之魂的数量获得额外效果：\n" + clause
            strict_translation_clause = True
        if "根据消耗通灵之魂的数量获得额外效果" in clause:
            psychic_tier_context = True
        elif tier_header_re.match(clause.strip()):
            action_tier_context = clause.strip()
            continue                            # 分档表头只提供上下文，不是可执行子句
        elif action_tier_context and tier_line_re.match(clause.strip()):
            translation_clause = action_tier_context + "\n" + clause.strip()
        elif not psychic_tier_context:
            action_tier_context = None
        # 选目标偏好：「优先攻击隐身状态的精灵」「优先攻击敌阵带有[X]的精灵」写进普攻与超杀骨架
        stealth_preference = _STEALTH_PREFERENCE.match(clause.strip()) is not None
        status_preference = _STATUS_PREFERENCE.match(clause.strip())
        if stealth_preference:
            _apply_target_preference(unit, {"kind": "优先隐身"})
        elif status_preference is not None:
            _apply_target_preference(unit, {"kind": "优先状态", "status": status_preference.group(1)})
        if stealth_preference:
            continue                            # 这条没有时机，效果已由 target_rule 表达
        # 站位选项：「第N纵列：<动作>」由各自的第 1／第 2 大回合触发器覆盖，
        # 末尾的「第2个大回合开始时，获得上述效果中未获得的选项」不再单独生成触发器
        if is_position_option_tail(clause):
            if position_option_seen:
                continue
        elif is_position_option_clause(clause):
            position_option_seen = True
        # 「拥有[X]」句式才按词条装配；「拥有5~6点：…」这类分档行（带冒号）照常翻译
        if not clause.startswith("拥有") or _OWN_TIER_HEADER.match(clause):
            if not handled or clause in handler_translate_clauses:
                take("天命", "legend", n, clause, translation_clause=translation_clause,
                     strict_translation_clause=strict_translation_clause)
            elif audit_handlers is not None and _is_auditable_legend_clause(
                    clause, handler_covered_clauses):
                # 有专属处理器的单位：天命子句既不翻译也不进未建模（汇总 §二-25）。只列进审计清单，
                # 不改「已覆盖/部分/未建模」的统计口径。
                audit_handlers.append(clause)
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
                if "若己阵使用灵初战神" in clause:
                    # 队伍条件（己阵是否使用灵初战神）改成开战时的两条互斥触发器
                    _attach(unit, {"id": pid, "plugin": _war_god_immunity_entry(clause, int(m.group(1)))})
                else:
                    _attach(unit, {"id": pid, "params": {"hits": int(m.group(1))}})
            elif pid in entry_ids and arg is not None:
                value = parse_param(arg)
                if value is None:
                    entries.append(full_name)
                    continue
                _attach(unit, {"id": pid, "params": {"value": value * PARAM_SCALE.get(name, 1)}})
            elif pid in entry_ids:
                # 「拥有N次[X]」里的 N 是状态自身份数时（[危机信号]），把份数作为插件参数传下去：
                # 插件在开战时机按参数挂上 N 次的状态，光挂插件文件会按默认值发放。
                if name in ENTRY_CHARGE_STATUSES:
                    m = _HITS.search(clause)
                    hits = int(m.group(1)) if m is not None else CRISIS_CHARGES
                    _attach(unit, {"id": pid, "params": {"hits": hits}})
                else:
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
        # 「拥有」句方括号之外的文字：早先挂完词条就结束，方括号外的效果被静默丢弃
        # （7605「拥有[坚固防御·200]、生命值与生命上限提升200%」的生命上限提升进不了实战）。
        remainder = _own_clause_remainder(clause)
        if remainder:
            life_rate, rest = _split_own_remainder(remainder)
            if life_rate is not None:
                pid = "子句:%s:legend:%d" % (unit.get("race_id"), n)
                if rest:                     # 同一句还要交给 take() 时，换个 id 免得与其插件重名
                    pid += ":生命"
                _attach(unit, {"id": pid, "plugin": {
                    "id": pid, "name": "子句翻译", "status": "待验证",
                    "source": {"kind": "技能子句", "text": clause, "skill": "legend"},
                    "note": "「拥有」句方括号外的「生命值和生命上限提升」按开战生效处理（官方四种写法）",
                    "triggers": [{"when": "开战", "target": "自身",
                                  "do": [{"effect": "生命上限提升", "rate": life_rate}]}]}})
            if rest:
                # 无方括号的特殊属性提升（「拥有暴击率提升10%」）：按「进入战斗时获得」走 clauses.py 的
                # _BARE_STAT 路径；翻译不了时 take() 会原文进未建模清单，不再静默丢弃。
                #
                # E10（Phase 3 batch1）：数值/回合演化括号（「每5个己阵完整回合结束后，数值衰减20%，
                # 最低衰减至20%」）翻译不了时**必须**进未建模清单——它不再是「已知无害的说明」。
                # 允许精灵插件的 register 覆盖它（原文逐字出现在登记里时只跳过告警，词条与
                # 「免疫气势降低」的装配照旧）。
                if covered_by_register(rest):
                    continue
                take("天命", "legend", n, clause, translation_clause="进入战斗时，获得" + rest)
    for item in translated:                      # 子句插件排在词条插件之后，同一时机先结算常驻词条
        _attach(unit, item)
    result = {"clauses": clauses, "entries": entries}
    if audit_handlers is not None:
        # 审计模式：带上本次实际选中的处理器编号与它逐字覆盖的原句（规格 2026-11-03-6248可审计目录 §4.1）。
        # 不传 audit_handlers 的旧调用路径仍只返回 clauses 与 entries，输入文件结构不变。
        result.update({
            "handler_race_id": handled_race,
            "handler_covered": list(handler_covered_clauses),
            "handler_unaudited": list(audit_handlers),
        })
    return result


def _alien_companion(unit, entry_ids, handler_races, clauses, entries, registered=()):
    """「异灵：」原文得出的异灵模板（规格第二节 A2）：异灵与本体同格，技能号为本体技能号 +1，种族号为本体 +1。

    异灵的普攻、超杀骨架与子句按「异灵：」之后的原文装配（子句插件挂在异灵上）；本体的子句里已不含这些原文。
    本体的精灵插件登记（register）已覆盖的原文不再翻成异灵的子句插件：那一条由本体的插件结算
    （恒规秩序龙尊 7355 的异灵「出手后，降低敌阵3点通灵之魂」由 精灵:7355:秩序 处理），否则会降两次魂。
    返回模板字典（不含单位 uid、阵营与格子，由引擎开战时补全），没有异灵原文时返回 None。
    """
    skills = unit.get("skills") or {}
    alters = {kind: (skills.get(kind) or {}).get("alter") for kind in ("normal", "ultimate")}
    if not any(alters.values()):
        return None
    covered = {_clause_text(text) for _pid, text in registered if text}
    base_race = unit.get("base_race_id", unit.get("race_id"))
    race = int(base_race) + 1
    template = {"uid": "%s#异灵" % unit.get("uid"), "team": unit.get("team"), "fighter_id": "异灵",
                "race_id": race, "base_race_id": race, "name": "异灵", "slot": None, "tags": ["异灵"],
                "plugins": [], "skills": {}, "relation": None, "initial": None, "panel": None}
    for kind in ("normal", "ultimate"):
        owner_skill = skills.get(kind) or {}
        alter = alters[kind] or {"attack": None, "clauses": []}
        skill = {key: copy.deepcopy(value) for key, value in (alter.get("attack") or {}).items()}
        skill["id"] = (owner_skill.get("id") or 0) + 1 if isinstance(owner_skill.get("id"), int) else None
        skill["clauses"] = [clause for clause in (alter.get("clauses") or [])
                            if _clause_text(clause) not in covered]
        template["skills"][kind] = skill
    companion_unit = {"uid": template["uid"], "team": template["team"], "race_id": race, "base_race_id": race,
                      "skills": template["skills"], "plugins": [], "tags": ["异灵"]}
    result = assemble_unit(companion_unit, "", entry_ids, handler_races)
    clauses.extend("异灵：%s" % clause for clause in result["clauses"])
    entries.extend(result["entries"])
    # 模板自带的插件也要过「异灵不继承」这张表：异灵原文里若写了「拥有[灵初被动]」，引擎会把异灵当灵初
    # （2026-11-06，第九轮 t20：异灵 7356 打满气势目标应 +50，实测 64 条 0 反例）。
    template["plugins"] = companion_plugins_for_copy(companion_unit["plugins"])
    return template


def _love_remainder(clause):
    """移除插件覆盖的分支；技能簿单独成条时整条消耗，连写时仅留未覆盖原文。"""
    return clause.replace(SPIRIT_PLUGINS[_LOVE_BASE][0][1], "").strip("；;，, \n")
