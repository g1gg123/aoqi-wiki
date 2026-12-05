"""养成条目清单：把星神、天迹星轮、元魂的每一条目按效果分类，保证没有条目被静默遗漏。

分类规则（`source` 为「星神」「星灵」「元魂」）：
- 无效果：碎片、星元、万变金星、万变红星这类只有分解价值或只描述装备位置的条目（显式名单）。
- 面板：效果文字只描述面板属性，且这些属性已经由 props 计入面板（`aoqi_client/panel.py`）。
  判定不是看 props 是否为空，而是看文字的每个子句是否都能对应到 props 里的一个属性：
  破尽天下的文字是「降低对手格挡率:40%」而 props 是「破击率+0.40」，也属于这一类。
- 战斗效果：文字含面板以外的效果，即 props 为空而文字非空，或文字里还有对不上面板属性的子句。

面板条目**不做插件**（否则会和面板重复计入），只在清单里标记；战斗效果条目在 `plugin` 里给出
插件 ID（已建模）或 None（未建模，`reason` 说明原因）。
"""
import re

# 进程内版本化缓存（R2-SIM-3，2026-12-05）：`catalog()` 每次调用都要把 badge/astrolabe/stargod
# 三张表逐条走一遍文字分类（真实资源 20016 条 `_entry`、287 万次 `str.startswith`），单次约 0.12 s；
# 而它**只依赖 (cfg 的三张表, 已建模插件 ID 集合)**，与具体精灵/编码无关 —— 一次 `build_input`
# 会按单位数调用 16 次，推荐器一次粗筛就是十几秒白烧。
#
# 这里做纯字典查询的进程内缓存：键 = (三张表的对象身份与条目数, 插件 ID 排序元组)，命中时返回
# **同一条只读列表**（调用方不许原地改；单测 test_r2_sim_20261205 锁住「缓存开/关两条路径的
# `pvp_input` 产物与战斗结果逐字段相同」，并锁住「调用方改返回值不会污染缓存」）。
# 用「对象身份 + 条目数」而不是资源版本号：换资源（重新 load_sources）会换掉 `cfg` 对象，
# 缓存自然失效；测试桩用的临时表对象也各算各的。
_CATALOG_CACHE = {}
#: 缓存上限：只留最近若干个资源对象，防止测试里反复构造临时 cfg 把内存顶满。
_CATALOG_CACHE_LIMIT = 8


def clear_catalog_cache():
    """清空 `catalog()` 的进程内缓存（换资源 / 测试隔离用）。"""
    _CATALOG_CACHE.clear()


def _table_signature(cfg, name):
    """配置表的 (对象身份, 条目数)：换资源换对象、临时表各算各的。"""
    table = getattr(cfg, name, None)
    if not isinstance(table, dict):
        return (None, 0)
    return (id(table), len(table))


def _catalog_key(cfg, plugin_ids):
    """缓存键：三张表的身份签名 + 插件 ID 排序元组（插件库换了要重算 modeled 判定）。"""
    if plugin_ids is None:
        plugins = None
    elif isinstance(plugin_ids, dict):
        plugins = tuple(sorted(plugin_ids))
    else:
        plugins = tuple(sorted(str(x) for x in plugin_ids))
    return (_table_signature(cfg, "stargod"), _table_signature(cfg, "astrolabe"),
            _table_signature(cfg, "badge"), plugins)


CATEGORIES = ("面板", "战斗效果", "无效果", "BOSS 专用", "灵初前")

# 灵初时代以前的养成条目暂不建模（用户约定）：天迹星轮只做「星灵·」前缀（灵初时代），
# 「星运·」是神运时代、「星迹·」是星迹时代；元魂只做专属元魂觉醒（type=1）与灵初时代的通用元魂。
LINGCHU_STAR_PREFIX = "星灵·"
# 例外：旧时代星灵里灵初阵容仍常用的（神运时空、绝驭时空·龙尊带星运·神盾克星），按灵初时代处理
KEPT_OLD_STARS = ("星运·神盾克星",)
LINGCHU_BADGE_SUFFIXES = ("夯实基础", "锤炼技巧")
PRE_LINGCHU_REASON = "灵初时代以前的条目（星迹/星运时代星灵、旧通用元魂），暂不建模，不计入未建模的战斗效果数"
# 灵初时代通用元魂「锤炼技巧」：文字里的「[抵抗之力]+N点」不带动词，按文字判不出纯面板，
# 但 props 已列全全部属性（含抵抗之力、强化之力），整条按面板处理。
PANEL_BADGE_SUFFIX = "锤炼技巧"
# 旧专属元魂觉醒（编号 23–246，如女帝觉醒2）是「伤害/减伤+3%」，神运时代起是 5%：3% 的按灵初前处理
OLD_AWAKEN = re.compile(r"(伤害|减伤)\+3%")

# BOSS 专用星灵（克星·*）：攻击 BOSS、伤害上限与 BOSS 负面相关，本仓库的对战场景里没有 BOSS 标记，
# 整类不做插件，也不计入未建模的战斗效果数。
BOSS_PREFIX = "克星·"
BOSS_REASON = "BOSS 专用（攻击 BOSS、伤害上限与 BOSS 负面相关），不计入未建模的战斗效果数"

# 无效果的显式名单：碎片与星元只能分解，万变金星/万变红星只是「变成任意星神」的装备位置，
# 具体变成哪颗星神由编码的第一个数给出（见 `stargods.parse_stargods`），条目本身没有战斗意义。
NO_EFFECT_NAMES = ("小碎片", "中碎片", "大碎片", "迷你星元", "小星元", "大星元", "无敌星元", "周年满级星元",
                   "超级星元", "勇者星元", "微灵星元", "万变金星", "万变红星")

# 面板属性词 → 该属性在 props 里的键名。文字用「双攻」等简称，props 用具体属性名；
# 命中率/破击率等特殊属性也由 props 计入面板，所以同样算面板属性。
ATTR_KEYS = {
    "超物攻": ("超物攻", "超物攻率"), "超魔攻": ("超魔攻", "超魔攻率"),
    "超物防": ("超物防", "超物防率"), "超魔防": ("超魔防", "超魔防率"),
    "物攻": ("物攻", "物攻率"), "魔攻": ("魔攻", "魔攻率"),
    "物防": ("物防", "物防率"), "魔防": ("魔防", "魔防率"),
    "超攻": ("超攻", "超攻率"), "超防": ("超防", "超防率"),
    "起始气势": ("起始气势",), "速度": ("速度",),
    "生命值上限": ("生命", "生命率"), "生命值": ("生命", "生命率"),
    "生命": ("生命", "生命率"), "血量": ("生命", "生命率"),
    "双攻": ("超物攻", "超魔攻", "超物攻率", "超魔攻率"),
    "双防": ("超物防", "超魔防", "超物防率", "超魔防率"),
    "四项": ("超物攻", "超魔攻", "超物防", "超魔防"),
    "全属性率": ("超物攻", "超魔攻", "超物防", "超魔防", "生命", "生命率"),
    "全属性": ("超物攻", "超魔攻", "超物防", "超魔防", "生命", "生命率"),
    "暴击率": ("暴击率",), "防暴率": ("防暴率",), "防止被暴击率": ("防暴率",),
    "命中率": ("命中率",), "闪避率": ("闪避率",), "闪避": ("闪避率",),
    "破击率": ("破击率",), "格挡率": ("格挡率",), "格挡": ("格挡率",), "速度": ("速度",),
    # 文字说「降低对手格挡率」而 props 是破击率：game 内部把对手的格挡率降低 40% 记为
    # 自身破击率 +0.40，两者是同一件事（见 stargodservice 的 27 破尽天下 / 52 斗破苍穹）。
    "对手格挡率": ("破击率",),
    "起始气势": ("起始气势",), "强化之力装备": ("强化之力装备",), "强化之力": ("强化之力", "强化之力装备"),
    "抵抗之力装备": ("抵抗之力装备",), "抵抗之力": ("抵抗之力", "抵抗之力装备"),
}
_VERBS = ("增加", "提升", "降低", "减少", "提高")
_SPLIT = re.compile(r"[，,；;。]")          # 不按「、」分句：并列属性要合起来看
_JOIN = re.compile(r"[，,、和与及]")        # 子句内部的并列项
# 可以和后面的属性共用一个数值的属性词：「超物防和超魔防:18%」。其余属性词后面没有数值时，
# 认为这个子句不是纯属性（如「双防与生命值上限:10%」「血量每减少10%」）。
_JOINABLE = ("超物攻", "超魔攻", "超物防", "超魔防", "物攻", "魔攻", "物防", "魔防", "生命值上限",
             "生命值", "生命", "双攻", "双防", "四项", "全属性")
_DESC_KEYS = ("source", "id", "name", "category", "plugin", "reason", "effect", "props")


def _text(v):
    return v if isinstance(v, str) else ""


def _has_value(part, name):
    """属性词后面是否跟着数值：'超魔防:18%' 是，'超物防'（与后面的属性共用一个值）不是。"""
    rest = part[len(name):].lstrip("率值")
    return rest[:1] in ("+", "-", "＋", ":", "：") or rest[:1].isdigit()


def _forced_none(part):
    """属性词后面跟着另一个属性词却没有数值：说明是拿不准的写法（如「双防与生命值上限:10%」）。"""
    for name in ATTR_KEYS:
        if not part.startswith(name):
            continue
        rest = part[len(name):].lstrip("率值")
        if rest and any(k in rest for k in ATTR_KEYS):
            return True
    return False


def _clause_attrs(clause):
    """子句里的面板属性词；不是「一组属性 + 数值」时返回 None。

    「超物攻、超魔攻+6000」「提升超物防和超魔防:18%」「增加起始气势:80」「[抵抗之力]+84点」都算；
    「首次受到攻击时」「每次受击降低5%」「召唤兽生命+15000点」「双防与生命值上限:10%」都不算
    （对不上面板属性，或写法拿不准）。
    """
    text = clause.strip().strip("（）()").replace("[", "").replace("]", "").strip()
    for verb in _VERBS:
        if text.startswith(verb):
            text = text[len(verb):]
            break
    names, bare = [], []
    # 并列项：「增加双攻、双防与生命值上限:10%」里只有最后一项带数值，前面几项与它共用一个数值。
    for part in [p.strip() for p in _JOIN.split(text) if p.strip()]:
        for verb in _VERBS:                  # 动词可能落在并列项里
            if part.startswith(verb):
                part = part[len(verb):]
                break
        if not part:
            continue
        if _forced_none(part):
            return None
        for name in sorted(ATTR_KEYS, key=len, reverse=True):
            if not part.startswith(name):
                continue
            if _has_value(part, name):
                names.append(name)
                break
            if name in _JOINABLE:            # 与后面共用一个数值的属性，如「超物防和超魔防:18%」
                bare.append(name)
                break
    if not names or (bare and len(names) != 1):
        # 必须恰好一组带数值的属性；并列但没有数值的属性只有在「共用同一个数值」时才成立
        return None
    return names + bare


def _keys_of(clause):
    return _clause_attrs(clause) or []


def _panel_only(desc, props):
    """文字是否只描述面板属性、且这些属性都已由 props 计入。返回 (结论, 说明)。"""
    text = _text(desc).strip().rstrip("。")
    if not text:
        return True, "无效果文字"
    used = set()
    for clause in _SPLIT.split(text):
        clause = clause.strip()
        if not clause:
            continue
        names = _clause_attrs(clause)
        if names is None:
            return False, "文字含面板以外的子句：%s" % clause
        used.update(names)
    if not props:
        return False, "文字描述了面板属性但 props 为空（可能未计入面板）"
    for name in used:
        if not any(k in props for k in ATTR_KEYS[name]):
            return False, "文字里的「%s」没有对应的 props（未计入面板）" % name
    return True, "面板属性"


def _extra_in_props(desc, props):
    """props 里有、但文字没提到的属性：说明这条还有文字之外的面板效果，不能当纯面板。"""
    text = _text(desc).strip().rstrip("。")
    named = set()
    for clause in _SPLIT.split(text):
        for name in _keys_of(clause):
            named.update(ATTR_KEYS[name])
    return sorted(k for k in (props or {}) if k not in named)


def _plugin_id(source, name):
    return "%s:%s" % (source, name)


# 同一套效果在配置里有多条条目（专属元魂按角色各一条、专属星灵按精灵各一条），文案完全相同。
# 下面这张表把「效果原文」指向共用的规范插件，避免为每条重复写一个 JSON；条目在清单里的
# plugin 仍然写成它自己名字对应的 ID，并靠 `shared` 指向规范插件，便于看出哪些条目共用一份实现。
SHARED_PLUGINS = {
    # 专属元魂觉醒的增伤/减伤（神运时代起的编号 255 以后都是 5%）：数值按条目原文解析
    # （progression_plugins._PARSE），后半句的速度已由 props 计入面板。
    "伤害+5%，速度+10": "元魂:觉醒增伤",
    "减伤+5%，速度+10": "元魂:觉醒减伤",
}


def _shared_of(effect):
    """效果原文 → 共用插件 ID；文案里的等级后缀（专属元魂的「（7级）」）先去掉。"""
    text = _text(effect).strip()
    text = re.sub(r"（\d+级）$", "", text)
    return SHARED_PLUGINS.get(text)


# 仍未建模的战斗效果条目 → 原因（写在清单的 reason 里，说明缺什么）。键是插件的规范 ID。
NOT_MODELED = {}


def _modeled(pid, plugin_ids):
    """plugin_ids 可以是插件 ID 集合，也可以是 `load_dir` 的 {插件ID: 插件}。"""
    if plugin_ids is None:
        return False
    if isinstance(plugin_ids, dict):
        return pid in plugin_ids
    return pid in plugin_ids


def _entry(source, did, name, effect, props, plugin_ids, forced=None):
    pid = _plugin_id(source, name)
    shared = _shared_of(effect)
    modeled = _modeled(pid, plugin_ids) or _modeled(shared, plugin_ids)
    if name in NO_EFFECT_NAMES:
        category, reason = "无效果", "碎片/星元/万变格，没有战斗效果"
    elif source == "星灵" and name.startswith(BOSS_PREFIX):
        category, reason = "BOSS 专用", BOSS_REASON
    elif forced is not None:
        category, reason = forced
    else:
        only, why = _panel_only(effect, props)
        if only and source != "星灵":
            # 星灵只登记闪烁属性（twinkleProps），基础属性 basicBuff 没有 props；文字没提到的
            # props 不能说明还有别的效果，所以星灵不做这项核对。
            extra = _extra_in_props(effect, props)
            if extra:
                only, why = False, "props 里的 %s 没有写在文字里" % "、".join(extra)
        if only:
            category, reason = "面板", why
        elif modeled:
            category, reason = "战斗效果", ""
        else:
            # 未建模的条目：能写明缺什么时用 NOT_MODELED 的原因，否则用分类的原因
            category, reason = "战斗效果", NOT_MODELED.get(pid) or why
    return {"source": source, "id": did, "name": name, "category": category,
            "plugin": pid if (category == "战斗效果" and modeled) else None,
            "shared": shared if (category == "战斗效果" and modeled and shared != pid) else None,
            "reason": reason, "effect": _text(effect), "props": dict(props or {})}


def _props(code):
    from aoqi_client.progression import parse_props

    return parse_props(code)


def _table(cfg, name):
    """配置表；cfg 缺这张表（测试桩常见的残缺对象）时按空表处理。"""
    table = getattr(cfg, name, None)
    return table if isinstance(table, dict) else {}


def _stargod_entries(cfg, plugin_ids):
    out = []
    for did, item in _table(cfg, "stargod").items():
        levels = item.get("levels") or {}
        lv = levels.get(8) or (list(levels.values())[0] if levels else {})
        out.append(_entry("星神", did, item.get("name") or "星神#%s" % did,
                          lv.get("desc"), _props(lv.get("props")), plugin_ids))
    return out


def _astrolabe_entries(cfg, plugin_ids):
    out = []
    for did, item in _table(cfg, "astrolabe").items():
        name = item.get("name") or "星灵#%s" % did
        # 星迹核心/连结只有基础属性（basicBuff），已经计入面板；它们没有闪烁效果，
        # 而 twinkleProps 里写的也是核心属性，不能拿它去核对 basicBuff 文字。
        core = item.get("kind") in ("核心", "连结")
        if core:
            forced = ("面板", "核心/连结只有基础属性，已计入面板")
        elif (not name.startswith(LINGCHU_STAR_PREFIX) and not name.startswith(BOSS_PREFIX)
              and name not in KEPT_OLD_STARS):
            forced = ("灵初前", PRE_LINGCHU_REASON)
        else:
            forced = None
        out.append(_entry("星灵", did, name,
                          item.get("basic") if core else item.get("twinkle_desc"),
                          _props(item.get("twinkle_props")), plugin_ids, forced))
    return out


def _badge_entries(cfg, plugin_ids):
    out = []
    for did, item in _table(cfg, "badge").items():
        levels = item.get("levels") or {}
        top = max(levels, key=lambda x: int(x)) if levels else None
        lv = levels.get(top) if top is not None else None
        if lv is not None and (lv.get("effect") or "").strip():
            effect, props = lv["effect"], _props(lv.get("props"))   # 元魂：效果按最高等级
        else:                                                      # 专属元魂：效果与属性在顶层
            effect, props = item.get("effect"), _props(item.get("props"))
        name = item.get("name") or "元魂#%s" % did
        forced = None
        if ((item.get("type") == 0 and not name.endswith(LINGCHU_BADGE_SUFFIXES))
                or OLD_AWAKEN.match(_text(effect))):
            forced = ("灵初前", PRE_LINGCHU_REASON)
        elif name.endswith(PANEL_BADGE_SUFFIX) and props:
            forced = ("面板", "锤炼技巧的属性已由 props 计入面板")
        out.append(_entry("元魂", did, name, effect, props, plugin_ids, forced))
    return out


def catalog(cfg, plugin_ids):
    """列出全部养成条目并按效果分类（进程内版本化缓存，见 `clear_catalog_cache`）。

    cfg 是 `aoqi_client.progconfig.ProgConfig`（缺某张表时按空表处理）；plugin_ids 是已建模的
    插件 ID 集合或 `load_dir` 的结果（含「星神:」「星灵:」「元魂:」三个前缀）。
    返回按 (来源, 编号) 排序的列表。

    同一份资源 + 同一套插件库的重复调用直接返回**同一条缓存列表**（R2-SIM-3：`build_input` 里
    每个单位各调一次，真实资源上每次 0.12 s）。返回值只读：调用方要改就自己拷贝，
    缓存本体绝不被原地修改（`tests/sim/test_r2_sim_20261205.py` 双向锁住）。
    """
    key = _catalog_key(cfg, plugin_ids)
    tables = (getattr(cfg, "stargod", None), getattr(cfg, "astrolabe", None),
              getattr(cfg, "badge", None))
    cached = _CATALOG_CACHE.get(key)
    if (cached is not None and cached[0][0] is tables[0]
            and cached[0][1] is tables[1] and cached[0][2] is tables[2]):
        return cached[1]
    items = (_stargod_entries(cfg, plugin_ids) + _astrolabe_entries(cfg, plugin_ids)
             + _badge_entries(cfg, plugin_ids))
    order = {"星神": 0, "星灵": 1, "元魂": 2}
    items = sorted(items, key=lambda x: (order.get(x["source"], 9), str(x["id"])))
    if len(_CATALOG_CACHE) >= _CATALOG_CACHE_LIMIT:
        # 只留最近的若干个资源对象：测试里反复构造临时 cfg 时不至于无限增长
        _CATALOG_CACHE.clear()
    # 保存三张表对象引用（至多 _CATALOG_CACHE_LIMIT 组），防止临时 cfg 释放后 id() 复用误命中
    _CATALOG_CACHE[key] = (tables, items)
    return items


def summary(items):
    """按来源与分类统计条数，并统计已建模/未建模的战斗效果。"""
    counts, modeled, unmodeled = {}, {}, {}
    for it in items:
        counts.setdefault(it["source"], {}).setdefault(it["category"], 0)
        counts[it["source"]][it["category"]] += 1
        if it["category"] != "战斗效果":
            continue
        bucket = modeled if it["plugin"] else unmodeled
        name = it["name"] + ("（共用 %s）" % it["shared"] if it.get("shared") else "")
        bucket.setdefault(it["source"], []).append(name)
    return {"counts": counts, "modeled": modeled, "unmodeled": unmodeled,
            "total": len(items)}


def _names(items):
    """按名称去重但保持首次出现顺序，并统计同名的条数。"""
    out = []
    for name in items:
        if name not in out:
            out.append(name)
    dup = len(items) - len(out)
    return out, dup


def summary_text(items):
    s = summary(items)
    lines = ["养成条目清单：%d 条（面板已计入面板，不做插件）" % s["total"]]
    for source in ("星神", "星灵", "元魂"):
        counts = s["counts"].get(source) or {}
        if not counts:
            continue
        lines.append("%s：%s（战斗效果已建模 %d 条 / 未建模 %d 条）" % (
            source, "、".join("%s %d" % (k, counts[k]) for k in CATEGORIES if k in counts),
            len(s["modeled"].get(source) or []), len(s["unmodeled"].get(source) or [])))
    for source in ("星神", "星灵", "元魂"):
        names, dup = _names(s["unmodeled"].get(source) or [])
        if names:
            lines.append("未建模的%s战斗效果：%d 种（含同文案重复共 %d 条）：%s"
                         % (source, len(names), len(names) + dup, "、".join(names)))
    return "\n".join(lines) + "\n"
