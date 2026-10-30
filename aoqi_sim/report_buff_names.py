# -*- coding: utf-8 -*-
"""战报 buffId → 引擎状态名对照表，以及候选生成（L3-1 后续）。

战报里的状态用官方 buffId 与官方名（如「通用-连携储备-计数」），引擎用自己的状态名。
``state_timeline.normalize_status_name`` 按本模块的 :data:`BUFF_ENGINE_NAMES` 把 buffId
直接换成引擎名，让两边的区间能按同一名称配对。

三个字典
--------
- :data:`BUFF_ENGINE_NAMES`：buffId → 引擎状态名。只收有共现证据（同一单位、开始记录号
  相同或相差 1）的条目；每条的依据写在 :data:`EVIDENCE` 里（配对场次数、共现比例、
  示例、名称或说明依据）。已在 ``status.REPORT_BUFF_IDS`` 里的不重复收。
- :data:`ENGINE_ONLY`：引擎内部状态，战报里没有对应显示；只列名与理由。
- :data:`REPORT_ONLY`：战报里只是显示、标记或引擎未建模的 buffId；值 = (分类, 理由)，
  分类取「纯显示」或「引擎未建模」。这两个字典不参与归一，只在报告里用。

候选生成
--------
:func:`candidates` 对多场时间线按「同一单位、开始记录号相同（允许 ±1）」配对，给出每个
战报 buffId 的候选引擎名与证据，以及只在引擎出现的状态名。:func:`render_markdown`
输出人读报告。只用开始记录号匹配，不比结束记录。
"""
from .state_timeline import BATTLE_START, _as_int, _start_mark, normalize_status_name

# 每个候选 buffId 最多留几个命中示例
EXAMPLE_LIMIT = 3
# 每个 buffId 最多列几个候选引擎名
TOP_LIMIT = 3

# 战报 buffId → 引擎状态名。多个 buffId 可以对到同一个引擎名。
# 依据见 EVIDENCE；已在 REPORT_BUFF_IDS 里的不用重复。
BUFF_ENGINE_NAMES = {
    # 官方名直接含引擎名，且区间开始记录 4/4 相同（都是开战 0 → 战斗结束）
    41683: "决战之敌",
    # 官方名含引擎名；候选 top1 是「灵初被动」（开战都挂上、按名字排前），top2「解神印记」5/5 完全一致
    42522: "解神印记",
}

# 引擎内部状态，战报里没有对应显示：状态名 → 理由
ENGINE_ONLY = {
    "灵初被动": "引擎开战被动标记（天命/词条入口），战报没有同名状态；效果分散在各机制里",
    "待发连携": "引擎内部的待发额外出手标记；战报只显示给予/获得提示（如「通用-令其他精灵获得[连携]2」），没有同名状态",
    "固伤提升": "引擎伤害词条状态；战报用「战神-战意-计数美术控制-N」等计数动画表示，没有同名状态",
    "生命补给": "引擎回血词条状态；战报没有同名状态（奇迹队只显示光环名）",
    "暴击率提升": "引擎词条状态；战报没有同名状态",
    "暴伤提升": "引擎词条状态；战报没有同名状态",
    "闪避率提升": "引擎词条状态；战报显示「通用-受击获得闪避（全阵）」等来源提示，没有同名状态",
    "战意激增": "引擎倍率状态；战报显示「奇迹团队BUFF…」等光环名，没有同名状态",
    "受伤降低": "引擎词条状态；战报没有同名状态",
    "异灵超杀": "引擎异灵标记；战报没有同名状态",
    "免疫": "引擎免疫状态；战报没有同名状态（只有免疫结果）",
    "无视格挡": "引擎词条状态；战报没有同名状态",
    "龙魂兑换": "引擎内部标记；战报没有同名状态",
    "秩序灵力": "引擎资源标记；战报没有同名状态",
    "免疫气势降低": "引擎词条状态；战报没有同名状态",
    "瞬杀": "引擎词条状态；战报没有同名状态",
    "暴击蓄力": "引擎词条状态；战报没有同名状态",
    "伤害提升": "引擎词条状态；战报没有同名状态",
    "龙尊权能": "引擎开战权能标记；战报没有同名状态",
    "固伤降低": "引擎词条状态；战报没有同名状态",
    "死亡复生": "引擎复活标记；战报没有同名状态（战报用「无敌复活」等提示，见 REPORT_ONLY）",
    "变身": "引擎变身标记；战报没有同名状态（变身由模型与技能体现）",
    "待施疗愈衰减": "引擎内部标记；战报没有同名状态",
    "变身契约": "引擎内部标记；战报没有同名状态",
    "广域打击": "引擎词条状态；战报没有同名状态",
    "抢占先机": "引擎内部标记；战报没有同名状态",
    "坚固防御": "引擎词条状态；战报没有同名状态",
    "全伤提升": "引擎词条状态；战报没有同名状态",
    "强化出手": "引擎内部标记；战报没有同名状态",
    "元素变化·进攻": "引擎内部标记；战报没有同名状态",
}

# 战报里只是显示、标记或引擎未建模的 buffId：buffId → (分类, 理由)
REPORT_ONLY = {
    # ---- 复核后不收的「建议入表」条目（详见 tmp/报告.md 第 5 节） ----
    500073: ("引擎未建模", "隐藏占位，对应元魂觉醒增伤（docs/research/2026-10-05 第 68 行）；引擎按养成插件改伤害，没有同名状态"),
    500074: ("引擎未建模", "隐藏占位，对应元魂觉醒减伤；引擎按养成插件改伤害，没有同名状态"),
    40325: ("纯显示", "奇迹[影]的受击闪避提示；引擎[闪避率提升]有 130 条区间、战报这条只有 51 条，不是一一对应"),
    41698: ("纯显示", "战神额外回合的美术提示，不是引擎状态"),
    # 奇迹团队光环与计数：与[战意激增]/[广域打击]/[生命补给]同一事件，但区间长度不同，不并入
    17105: ("纯显示", "奇迹团队光环（帝释天）；与[战意激增]同记录、区间 70/70 一致，但它是奇迹触发提示，且 17118 是同一显示的第二个 id"),
    17118: ("纯显示", "奇迹团队光环（帝释天）的第二个显示 id，区间与 17105 完全相同"),
    17112: ("纯显示", "奇迹团队光环；区间 (47,51) 等比[战意激增] (47,47) 长，不是同一状态"),
    17113: ("纯显示", "同 17112：奇迹团队光环显示"),
    17260: ("纯显示", "奇迹团队回气势提示；区间比[战意激增]长，不是同一状态"),
    17258: ("纯显示", "奇迹团队额外超杀次数提示（5 次）"),
    17256: ("纯显示", "奇迹团队额外超杀次数提示（3 次）"),
    17114: ("纯显示", "奇迹团队额外超杀次数提示（2 次）"),
    17257: ("纯显示", "奇迹团队额外超杀次数提示（4 次）"),
    17106: ("纯显示", "奇迹团队光环（帝释天）显示，不是引擎状态"),
    17110: ("纯显示", "奇迹团队光环（龙炎）显示，不是引擎状态"),
    17102: ("纯显示", "奇迹团队光环（阿瑞斯）显示，不是引擎状态"),
    17111: ("纯显示", "奇迹团队光环显示，不是引擎状态"),
    17098: ("纯显示", "奇迹团队光环（诺亚）显示，不是引擎状态"),
    17094: ("纯显示", "奇迹团队光环（修尔）显示，不是引擎状态"),
    17109: ("纯显示", "奇迹团队光环（龙炎）显示，不是引擎状态"),
    17119: ("纯显示", "奇迹团队光环（龙炎）显示，不是引擎状态"),
    17101: ("纯显示", "奇迹团队光环（阿瑞斯）显示，不是引擎状态"),
    17117: ("纯显示", "奇迹团队光环（阿瑞斯）显示，不是引擎状态"),
    17093: ("纯显示", "奇迹团队光环（修尔）显示，不是引擎状态"),
    17097: ("纯显示", "奇迹团队光环（诺亚）显示，不是引擎状态"),
    17115: ("纯显示", "奇迹团队光环（修尔）显示，不是引擎状态"),
    17116: ("纯显示", "奇迹团队光环（诺亚）显示，不是引擎状态"),
    17092: ("纯显示", "奇迹团队光环（修尔）显示，不是引擎状态"),
    17096: ("纯显示", "奇迹团队光环（诺亚）显示，不是引擎状态"),
    17100: ("纯显示", "奇迹团队光环（阿瑞斯）显示，不是引擎状态"),
    17104: ("纯显示", "奇迹团队光环（帝释天）显示，不是引擎状态"),
    17108: ("纯显示", "奇迹团队光环（龙炎）显示，不是引擎状态"),
    # ---- 战神[战意]层数计数 ----
    41725: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41726: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41727: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41728: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41729: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41730: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41731: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41732: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    41733: ("纯显示", "战神[战意]层数计数动画；引擎[固伤提升]是逐击伤害词条，不是层数状态"),
    # ---- 其他大区间显示 buff ----
    6767: ("纯显示", "通灵兽额外出手提示；引擎用额外出手队列与[待发连携]，没有同名状态"),
    11969: ("引擎未建模", "星龙王变身加气势提示；星龙王不是灵初精灵，引擎未建模该机制"),
    # ---- 「无对应」前 30（按区间数） ----
    200076: ("纯显示", "回合开始时灵初精灵恢复气势（前置）提示；引擎把效果并进[灵初被动]，没有单独状态"),
    200077: ("纯显示", "回合开始时灵初精灵恢复气势提示；引擎把效果并进[灵初被动]，没有单独状态"),
    11983: ("引擎未建模", "天启次元龙（非灵初）传说技，引擎未建模该精灵"),
    11986: ("引擎未建模", "天启次元龙（非灵初）超杀增伤，引擎未建模该精灵"),
    42425: ("纯显示", "灵初诺雅通灵云动画"),
    42426: ("纯显示", "灵初诺雅通灵聚光动画"),
    5334: ("引擎未建模", "混沌次元神力判断标记，非灵初精灵未建模"),
    5347: ("引擎未建模", "混沌次元神力判断标记，非灵初精灵未建模"),
    14448: ("引擎未建模", "光次（非灵初）被动，引擎未建模该精灵"),
    200047: ("纯显示", "回合开始前召唤契约兽的提示；引擎直接创建单位，没有状态"),
    200163: ("纯显示", "停止转换的全局控制延后触发标记"),
    42620: ("纯显示", "路因加德通灵动画"),
    200162: ("纯显示", "停止转换的全局控制待触发标记"),
    31331: ("引擎未建模", "奥秘之力层数（非灵初机制），引擎未建模"),
    14463: ("引擎未建模", "光次（非灵初）超杀，引擎未建模该精灵"),
    6785: ("纯显示", "无敌复活的提示；引擎用[死亡复生]标记复活结果，没有同名状态"),
    14451: ("引擎未建模", "光次（非灵初）被动，引擎未建模该精灵"),
    32260: ("纯显示", "神运吞天通灵云动画"),
    32261: ("纯显示", "神运吞天通灵聚光动画"),
    31539: ("纯显示", "神运希望 1 个希望祈愿动画"),
    10737: ("引擎未建模", "神启预研吸通灵标记，非灵初精灵未建模"),
    10805: ("纯显示", "昆吾技能提示，不是引擎状态"),
    12338: ("引擎未建模", "究（非灵初）被动提示，引擎未建模该精灵"),
    31332: ("引擎未建模", "奥秘之力层数（非灵初机制），引擎未建模"),
    41410: ("纯显示", "灵初薄伽丘吞噬神力层数动画"),
    9310: ("引擎未建模", "传说银光毁灭神（非灵初），引擎未建模该精灵"),
    11145: ("引擎未建模", "天启 BOSS 克星通用 buff，引擎未建模该机制"),
    11879: ("引擎未建模", "BOSS 克星专属源兽，引擎未建模该机制"),
    11880: ("引擎未建模", "BOSS 克星专属源兽，引擎未建模该机制"),
    13329: ("引擎未建模", "天启西施（非灵初）被动，引擎未建模该精灵"),
    17477: ("引擎未建模", "新时代传说技 buff，引擎未建模该机制"),
    17478: ("引擎未建模", "新时代传说技 buff，引擎未建模该机制"),
    17515: ("引擎未建模", "新时代传说技 buff，引擎未建模该机制"),
}

# BUFF_ENGINE_NAMES 的依据：buffId → {engine, exact, near, ratio, cases, examples, why}。
# examples 最多 3 条，每条 [场次, 单位, 记录号]（开战记 0）。
EVIDENCE = {
    41683: {"engine": "决战之敌", "exact": 4, "near": 0, "ratio": 1.0, "cases": 4,
            "examples": [["new-10-05-雷(无诛敌)-vs-白板(300w防)", "1:10001", 0],
                         ["new-10-07-青年秩序", "1:3347", 0],
                         ["new-10-13-jlsy-1", "0:3362", 0]],
            "why": "官方名「战神-决战之敌」直接含引擎名；4/4 区间开始记录相同（都是开战 0），"
                   "结束记录也都到战斗结束；引擎侧由处理器 race6986 发放[决战之敌]"},
    42522: {"engine": "解神印记", "exact": 5, "near": 0, "ratio": 1.0, "cases": 5,
            "examples": [["new-10-07-青年秩序", "1:3308", 0],
                         ["e21-e3", "1:3385", 0],
                         ["e21-e11-a", "0:3389", 0]],
            "why": "官方名「灵初解神-解神印记」含引擎名；候选 top1 是「灵初被动」（开战都挂上，"
                   "命中数并列时按名字排在前），top2「解神印记」5/5 区间完全一致（开战 0 → 战斗结束）"},
}



# ------------------------------------------------------------------ 小工具
def _start_record(interval):
    """区间开始位置的记录号：开战按 0 算；没有开始位置或记录号不是整数时 None。"""
    if not isinstance(interval, dict):
        return None
    mark = _start_mark(interval.get("start"))
    if mark == BATTLE_START:
        return 0
    if isinstance(mark, int) and not isinstance(mark, bool):
        return mark
    return None


def _catalog_entry(catalog, buff_id):
    """官方状态表里的一条；查不到时 None（同时接受字符串键与整数键）。"""
    if not isinstance(catalog, dict):
        return None
    entry = catalog.get(str(buff_id))
    if not isinstance(entry, dict):
        entry = catalog.get(buff_id)
    return entry if isinstance(entry, dict) else None


def _catalog_text(entry, key):
    """状态表条目里的非空字符串字段；没有时 None。"""
    if not isinstance(entry, dict):
        return None
    value = entry.get(key)
    if isinstance(value, str) and value:
        return value
    return None


def _name_hint(engine_name, official_name, desc):
    """引擎名是否出现在官方名或说明里（字符串包含即可）。"""
    for text in (official_name, desc):
        if isinstance(text, str) and text and engine_name in text:
            return True
    return False


def _add_unique(items, value, limit):
    """往列表里加不重复的值，最多 ``limit`` 个（``limit`` 为 None 表示不限）。"""
    if value in items:
        return
    if limit is not None and len(items) >= limit:
        return
    items.append(value)


def _hit_stats():
    """一个（buffId, 引擎名）配对的累计：exact/near 计数、场次、示例。"""
    return {"exact": 0, "near": 0, "cases": [], "examples": []}


# ------------------------------------------------------------------ 候选
def _scan_pair(report_tl, sim_tl, case_name, report_stats, engine_stats, report_names):
    """扫一场：统计引擎区间与战报归一后的名称，并把战报区间与同一单位的引擎区间按开始记录号配对。"""
    sim_units = (sim_tl or {}).get("units") or {}
    engine_by_unit = {}
    for unit_key, unit in sim_units.items():
        entries = engine_by_unit.setdefault(unit_key, [])
        statuses = (unit or {}).get("statuses") or []
        for status in statuses:
            name = status.get("name")
            if not isinstance(name, str) or not name:
                continue
            for interval in status.get("intervals") or []:
                start = _start_record(interval)
                entries.append((name, start))
                stats = engine_stats.get(name)
                if stats is None:
                    stats = engine_stats[name] = {"intervals": 0, "cases": [], "examples": []}
                stats["intervals"] += 1
                _add_unique(stats["cases"], case_name, None)
                _add_unique(stats["examples"], [case_name, unit_key, start], EXAMPLE_LIMIT)

    report_units = (report_tl or {}).get("units") or {}
    for unit_key, unit in report_units.items():
        entries = engine_by_unit.get(unit_key) or []
        for status in (unit or {}).get("statuses") or []:
            buff_id = _as_int(status.get("buff_id"))
            if buff_id is None:
                continue
            stats = report_stats.get(buff_id)
            if stats is None:
                stats = report_stats[buff_id] = {"intervals": 0, "name": None, "hits": {}}
            name = status.get("name")
            if stats["name"] is None and isinstance(name, str) and name:
                stats["name"] = name
            normalized = normalize_status_name(name, buff_id)
            if isinstance(normalized, str) and normalized:
                _add_unique(report_names, normalized, None)
            for interval in status.get("intervals") or []:
                stats["intervals"] += 1
                start = _start_record(interval)
                if start is None:
                    continue
                for engine_name, engine_start in entries:
                    if engine_start is None:
                        continue
                    delta = engine_start - start
                    if delta == 0:
                        kind = "exact"
                    elif -1 <= delta <= 1:
                        kind = "near"
                    else:
                        continue
                    hit = stats["hits"].get(engine_name)
                    if hit is None:
                        hit = stats["hits"][engine_name] = _hit_stats()
                    hit[kind] += 1
                    _add_unique(hit["cases"], case_name, None)
                    _add_unique(hit["examples"], [case_name, unit_key, start], EXAMPLE_LIMIT)


def _top_candidates(hits, total):
    """（引擎名 → 命中）→ 按命中数排的前 3 个候选，带 exact/near/ratio/场次/示例。"""
    top = []
    for engine_name, hit in hits.items():
        count = hit["exact"] + hit["near"]
        top.append({"name": engine_name,
                    "exact": hit["exact"], "near": hit["near"], "hits": count,
                    "ratio": (count / total) if total else 0.0,
                    "cases": len(hit["cases"]),
                    "examples": hit["examples"]})
    top.sort(key=lambda item: (-item["hits"], -item["exact"], item["name"]))
    return top[:TOP_LIMIT]


def _verdict(current_name, top, name_hint, min_count, min_ratio):
    """按规格给出 buffId 条目的结论。"""
    if not top:
        return "无对应"
    first = top[0]
    if current_name == first["name"]:
        return "已一致"
    second_hits = top[1]["hits"] if len(top) > 1 else 0
    dominated = second_hits == 0 or first["hits"] >= 3 * second_hits
    if (first["exact"] >= min_count and first["ratio"] >= min_ratio
            and first["cases"] >= 2 and (name_hint or dominated)):
        return "建议入表"
    return "待人工"


def candidates(pairs, catalog, min_count=3, min_ratio=0.8):
    """多场时间线 → 候选条目列表（战报 buffId 条目 + 只在引擎出现的状态名条目）。

    ``pairs`` 是 ``[(report_tl, sim_tl, case_name), …]``，``report_tl``/``sim_tl`` 是
    :func:`state_timeline.report_timeline` / :func:`state_timeline.sim_timeline` 的输出。

    配对口径：同一主体、开始记录号相同（``exact``）；允许相差 1（``near``，单独计数）。
    开战位置按记录号 0 算。``ratio`` = 命中数 ÷ 该 buffId 的区间总数。

    每条 buffId 条目带 ``buff_id``、``official_name``、``desc``、``report_intervals``、
    ``current_name``（当前 ``normalize_status_name`` 的结果）、``top``（前 3 个引擎名）、
    ``name_hint``（top1 引擎名是否出现在官方名或说明里）与 ``verdict``：

    - 「已一致」：``current_name`` 已等于 top1 引擎名。
    - 「建议入表」：top1 的 exact ≥ ``min_count``、ratio ≥ ``min_ratio``、场次 ≥ 2，
      并且 name_hint 为真或 top1 命中数 ≥ top2 的 3 倍（没有次选时视为满足）。
    - 「待人工」：其余有命中的。
    - 「无对应」：没有任何引擎区间命中。

    只在引擎出现、战报里没有同名状态（归一后）也没有入表的引擎状态名另出一条
    （``kind == "engine"``），带 ``name``、``sim_intervals``、``cases``、``examples``，
    ``verdict`` 为「仅引擎」。
    """
    report_stats = {}
    engine_stats = {}
    report_names = []
    for pair in pairs or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 3:
            continue
        report_tl, sim_tl, case_name = pair
        case = case_name if isinstance(case_name, str) else ""
        _scan_pair(report_tl, sim_tl, case, report_stats, engine_stats, report_names)

    entries = []
    for buff_id in sorted(report_stats):
        stats = report_stats[buff_id]
        table_entry = _catalog_entry(catalog, buff_id)
        official_name = _catalog_text(table_entry, "name") or stats["name"]
        desc = _catalog_text(table_entry, "desc")
        total = stats["intervals"]
        top = _top_candidates(stats["hits"], total)
        current_name = normalize_status_name(official_name, buff_id)
        hint = bool(top) and _name_hint(top[0]["name"], official_name, desc)
        entries.append({"kind": "report", "buff_id": buff_id,
                        "official_name": official_name, "desc": desc,
                        "report_intervals": total, "current_name": current_name,
                        "top": top, "name_hint": hint,
                        "verdict": _verdict(current_name, top, hint, min_count, min_ratio)})

    for name in sorted(engine_stats):
        if name in report_names or name in BUFF_ENGINE_NAMES.values():
            continue
        stats = engine_stats[name]
        entries.append({"kind": "engine", "name": name,
                        "sim_intervals": stats["intervals"], "cases": len(stats["cases"]),
                        "examples": stats["examples"], "verdict": "仅引擎"})
    return entries


# ------------------------------------------------------------------ 文本
VERDICT_ORDER = ("建议入表", "待人工", "已一致", "无对应", "仅引擎")


def _interval_count(entry):
    """条目按区间数排序用的数：战报条目看区间总数，引擎条目看区间数。"""
    if entry.get("kind") == "engine":
        return _as_int(entry.get("sim_intervals")) or 0
    return _as_int(entry.get("report_intervals")) or 0


def _examples_text(examples):
    """示例列表 → 「场次 单位 #记录」；没有时「（无）」。"""
    parts = []
    for example in examples or []:
        if not isinstance(example, (list, tuple)) or len(example) != 3:
            continue
        case, unit, record = example
        parts.append("%s %s #%s" % (case, unit, "?" if record is None else record))
    return "；".join(parts) if parts else "（无）"


def _top_text(top):
    """候选引擎名的简表：前 3 个，每个带 exact/near/ratio/场次。"""
    parts = []
    for item in top or []:
        parts.append("「%s」exact %d、near %d、ratio %.2f、%d 场"
                     % (item["name"], item["exact"], item["near"], item["ratio"],
                        item["cases"]))
    return "；".join(parts) if parts else "（无）"


def _report_line(entry):
    """一个战报 buffId 条目的多行文本。"""
    name = entry.get("official_name") or "（名称未知）"
    lines = ["- **%s %s**（当前归一：%s；区间 %d）"
             % (entry.get("buff_id"), name, entry.get("current_name"),
                entry.get("report_intervals") or 0)]
    lines.append("  - 候选：%s" % _top_text(entry.get("top")))
    top = entry.get("top") or []
    if top:
        first = top[0]
        lines.append("  - top1 示例：%s" % _examples_text(first.get("examples")))
        hint = "是" if entry.get("name_hint") else "否"
        lines.append("  - 名称依据：引擎名出现在官方名或说明里？%s" % hint)
    else:
        lines.append("  - 没有任何引擎区间命中")
    if entry.get("desc"):
        lines.append("  - 说明：%s" % entry["desc"])
    return lines


def _engine_line(entry):
    """一个「仅引擎」条目的多行文本。"""
    return ["- **%s**（区间 %d、%d 场）"
            % (entry.get("name"), entry.get("sim_intervals") or 0, entry.get("cases") or 0),
            "  - 示例：%s" % _examples_text(entry.get("examples"))]


def render_markdown(result):
    """候选结果 → 人读 Markdown：按 verdict 分节，每节按区间数从多到少排。"""
    result = result or {}
    entries = [item for item in result.get("entries") or [] if isinstance(item, dict)]
    counts = {}
    for entry in entries:
        verdict = entry.get("verdict")
        counts[verdict] = counts.get(verdict, 0) + 1
    lines = ["# 战报 buffId → 引擎状态名候选", ""]
    lines.append("- 场次：%d（跳过 %d）" % (result.get("cases") or 0,
                                          len(result.get("skipped") or [])))
    lines.append("- 阈值：exact ≥ %s、ratio ≥ %s"
                 % (result.get("min_count"), result.get("min_ratio")))
    lines.append("- 条目：%s" % "、".join(
        "%s %d" % (verdict, counts.get(verdict, 0)) for verdict in VERDICT_ORDER))
    skipped = result.get("skipped") or []
    if skipped:
        lines.append("- 跳过场次：%s" % "、".join(
            "%s（%s）" % (item.get("case"), item.get("reason")) for item in skipped))
    for verdict in VERDICT_ORDER:
        group = [entry for entry in entries if entry.get("verdict") == verdict]
        group.sort(key=lambda item: (-_interval_count(item),
                                     item.get("buff_id") if item.get("kind") != "engine"
                                     else item.get("name")))
        lines.append("")
        lines.append("## %s（%d）" % (verdict, len(group)))
        lines.append("")
        if not group:
            lines.append("（无）")
            continue
        for entry in group:
            if entry.get("kind") == "engine":
                lines.extend(_engine_line(entry))
            else:
                lines.extend(_report_line(entry))
    return "\n".join(lines) + "\n"
