"""养成方案（P08）：六套方案、官方槽位结构、预设入口与结构化校验。

一份方案是**完整养成配置快照**：星神槽、天迹星轮段、元魂槽，以及界面上保留可见的源兽神觉
（`sacred`，沿用模板里的编码，不开放编辑）。方案只描述装备了什么；面板与战斗插件仍由
`panel_from_codes` 与 `progression_plugins.progression_items` 从编码产生，两者共用同一条链路，
所以「预览」和「实际运行」不会出现两套算法。

槽位与互斥来自官方配置，不按截图硬编码：
- 星神槽数取图鉴 `stargodSlotMaxLevel`（灵初记录 233 只是 8，15 只白板是 0）；
  等级上限取星神自己的等级表（`Sgsv3Config` 的 `<l level=…>`），8 级为满级；
- 天迹星轮位置取图鉴 `astrolabeDefine`（`核心|连结#星灵#星灵…`），核心与连结各 1 个、
  星灵若干；`AstrolabeConfig` 的 `locatedTypeId` 0=核心、1=连结、2=星灵；
- 元魂槽的通用元魂与专属元魂两类沿用 `decode_badge` 的既有口径（专属第二段 0 = 未激活）。

颜色分类（截图里的红色/金色星神）在本轮缓存里**没有找到直接字段**：
`Sgsv3Config` 的 `<s>` 只有 defineId/name/pinYinChain/supplyExp，颜色在客户端类
`IdealPetEraTemplate` 的 `create(...)` 调用里（`ast.mjs` 的 AVM 求值器只支持字面量，
这些常量当前求不出值）。因此颜色一律标「未分类」并保留配置证据路径，**不按名字猜**；
界面仍可按名称、等级、效果筛选，卸下与装备不受影响。
"""
from aoqi_client.panel import template_key
from aoqi_client.progression import (decode_astrolabe, decode_badge, decode_stargod, encode_astrolabe,
                                     encode_badge, encode_stargod)

SCHEME_COUNT = 6                       # 每个上阵单位 6 套方案
SCHEME_KEYS = ("stargod", "astrolabe", "badge", "sacred")
UNCLASSIFIED_COLOR = "未分类"
# 官方「万变」星神：79 万变金星、80 万变红星（`HypoPetTermStargod.DEFAULT_C_GOLD/RED`）。
# 它们在编码里只作第三段（原星神），实际生效的是目标星神。
WANDER_STARGOD_IDS = (79, 80)

# 用户按游戏星神面板截图指定（2026-10-12）；62 圣魔魂、65 神圣魔魂是截图里 61/71 的魔攻版，按同理补入
RED_SELECTABLE_STARGOD_IDS = (
    65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 80, 81, 84, 86, 89, 92,
)
GOLD_SELECTABLE_STARGOD_IDS = (
    33, 34, 35, 45, 49, 51, 52, 54, 61, 62, 63, 64, 79, 85, 87, 88, 91,
)
PURPLE_SELECTABLE_STARGOD_IDS = (
    23, 24,
)
SELECTABLE_STARGOD_IDS = frozenset(
    RED_SELECTABLE_STARGOD_IDS + GOLD_SELECTABLE_STARGOD_IDS + PURPLE_SELECTABLE_STARGOD_IDS
)

# 官方预设入口：名称 → IdealProductionContents.SET 的模板号
# 仅保留「完美」「超完美」（模板 2/3），官方名称从 SET 取（完美极品、超完美极品）。
PRESET_TEMPLATES = {
    "完美": 2,
    "超完美": 3,
}


class SchemeError(ValueError):
    """养成方案不合法；details 是逐条中文原因。"""

    def __init__(self, message, details=None):
        ValueError.__init__(self, message)
        self.details = list(details or [message])


def official_presets(src, race_id=None):
    """官方预设入口：返回 [{key, template_id, name, contains, available, reason}]。

    名称与说明直接取 `IdealProductionContents.SET`（官方表）；给了 race_id 时按该精灵的模板键
    判断配方是否存在，没有配方就 `available=False` 并说明原因，不猜数值、不用别的模板凑。
    """
    sets = ((src.get("ideals") or {}).get("SET") or {})
    configs = ((src.get("ideals") or {}).get("PET_CONFIGS") or {})
    out = []
    for key, template_id in PRESET_TEMPLATES.items():
        item = sets.get(str(template_id)) or {}
        entry = {"key": key, "template_id": template_id,
                 "name": item.get("name") or ("项目模板 %d" % template_id),
                 "contains": item.get("contains") or "", "available": None, "reason": None}
        if race_id is not None:
            key_text = template_key(int(race_id), src.get("dictionary") or {})
            recipe = configs.get(key_text)
            if recipe is None:
                entry.update({"available": False, "reason": "该精灵（模板键 %s）没有养成模板配方" % key_text})
            else:
                entry.update({"available": True, "reason": None})
        out.append(entry)
    return out


def preset_codes(src, race_id, template_id, wildcard_converted=True):
    """官方预设的养成编码（复用 `sources.template_panel`，与试用模板 5 同一条链路）。"""
    from .sources import template_panel

    template = template_panel(src, race_id, template_id, wildcard_converted=wildcard_converted)
    if template.get("panel") is None:
        raise SchemeError("；".join(template.get("warnings") or ["没有养成模板配方"]))
    return template


def _dictionary_pet(src, race_id):
    return (src.get("dictionary") or {}).get(str(int(race_id))) or {}


def _stargod_table(entry, cfg):
    """星神配置项（支持 int 与 str 键）。"""
    table = getattr(cfg, "stargod", None) or {}
    return table.get(entry) or table.get(str(entry)) or {}


def _astrolabe_table(entry, cfg):
    table = getattr(cfg, "astrolabe", None) or {}
    return table.get(entry) or table.get(str(entry)) or {}


def _badge_table(entry, cfg):
    table = getattr(cfg, "badge", None) or {}
    return table.get(entry) or table.get(str(entry)) or {}


def stargod_slots(src, race_id, cfg):
    """星神槽位：返回 [{index, max_level, color}]，数量取图鉴 `stargodSlotMaxLevel`。"""
    pet = _dictionary_pet(src, race_id)
    try:
        count = int(pet.get("stargodSlotMaxLevel") or 0)
    except (TypeError, ValueError):
        count = 0
    max_level = 8
    return [{"index": i, "max_level": max_level, "color": UNCLASSIFIED_COLOR} for i in range(max(0, count))]


def stargod_entries(cfg):
    """星神可选条目：编号、名称、可用等级、各级效果与 props、颜色（含依据）。

    颜色来自 `stargod_color.classify`（官方品质证据，缺依据的标「未分类」并给 reason），
    **不按名字猜**。等级上限取该星神自己的等级表的最大值。
    """
    from .stargod_color import classify

    out = []
    for did, item in sorted((getattr(cfg, "stargod", None) or {}).items(), key=lambda x: int(x[0])):
        levels = item.get("levels") or {}
        available = sorted(int(x) for x in levels if str(x).lstrip("-").isdigit())
        top = levels.get(max(available)) if available else {}
        color = classify(did, item.get("name"))
        out.append({"id": int(did), "name": item.get("name") or "星神#%s" % did,
                    "levels": available, "max_level": max(available) if available else None,
                    "desc": (top or {}).get("desc") or "", "props": (top or {}).get("props") or "",
                    "color": color["color"], "quality": color["quality"],
                    "color_reason": color["reason"],
                    "selectable": bool(int(did) in SELECTABLE_STARGOD_IDS)})
    return out


def astrolabe_entries(cfg):
    """天迹星轮可选条目：编号、名称、位置类型、基础与闪烁效果、是否专属。

    `exclusive` 以配置的 `exclusive` 字段为准，缺该字段时按 `kind == 专属星灵` 推断
    （合成配置桩常只给 kind）。
    """
    out = []
    for did, item in sorted((getattr(cfg, "astrolabe", None) or {}).items(), key=lambda x: int(x[0])):
        kind = item.get("kind") or ""
        exclusive = item.get("exclusive")
        if exclusive is None:
            exclusive = kind == "专属星灵"
        out.append({"id": int(did), "name": item.get("name") or "星灵#%s" % did,
                    "kind": kind, "slot_role": {"核心": "核心", "连结": "连结"}.get(kind, "星灵"),
                    "basic": item.get("basic") or "", "twinkle_desc": item.get("twinkle_desc") or "",
                    "twinkle_props": item.get("twinkle_props") or "",
                    "exclusive": bool(exclusive), "all_signs": item.get("all_signs") or ""})
    return out


def badge_entries(cfg):
    """元魂可选条目：编号、名称、通用/专属、各等级效果。

    分类沿用 `progression_catalog._badge_entries` 的既有口径：有分等级效果的是**通用**元魂
    （`type=0` 且名称以「夯实基础/锤炼技巧」结尾属灵初时代通用）；只有顶层效果/属性、
    没有等级表的是**专属**元魂唤醒。
    """
    from .progression_catalog import LINGCHU_BADGE_SUFFIXES

    out = []
    for did, item in sorted((getattr(cfg, "badge", None) or {}).items(), key=lambda x: int(x[0])):
        levels = item.get("levels") or {}
        available = sorted(int(x) for x in levels if str(x).lstrip("-").isdigit())
        top = levels.get(max(available)) if available else None
        name = item.get("name") or "元魂#%s" % did
        generic = bool(available) and (item.get("type") in (0, None) or name.endswith(LINGCHU_BADGE_SUFFIXES))
        out.append({"id": int(did), "name": name, "kind": "通用" if generic else "专属",
                    "levels": available, "max_level": max(available) if available else None,
                    "effect": (top or {}).get("effect") or item.get("effect") or "",
                    "props": (top or {}).get("props") or item.get("props") or "",
                    "type": item.get("type")})
    return out


def astrolabe_slots(src, race_id, cfg):
    """天迹星轮位置：由图鉴 `astrolabeDefine` 解析出核心、连结与星灵位置。

    每段是「位置 = 一段编码」，段内 `#` 分隔的多个编号里：**第一个是「按推荐装配时该位置放什么」，
    后面的是这个位置允许的其它编号**（万变/通用槽）。所以：
    - `kind` 是该位置**推荐**星灵的分类（核心/连结/星灵/专属星灵），直接取配置；
    - `slot_role` 是位置本身的作用（核心/连结/星灵），由推荐星灵的 `locatedTypeId` 得出；
    - `allowed` 是该位置允许装配的编号列表（含推荐编号），校验按它做。
    """
    pet = _dictionary_pet(src, race_id)
    raw = str(pet.get("astrolabeDefine") or "").strip()
    if not raw:
        return []
    out = []
    for n, segment in enumerate(raw.split("|")):
        if not segment:
            continue
        ids = []
        for part in segment.split("#"):
            head = part.split(":")[0].strip()
            if head.lstrip("-").isdigit():
                ids.append(int(head))
        if not ids:
            continue
        item = _astrolabe_table(ids[0], cfg)
        if not item:
            continue
        kind = item.get("kind") or ("核心" if n == 0 else "连结" if n == 1 else "星灵")
        role = {"核心": "核心", "连结": "连结"}.get(kind, "星灵")
        exclusive = item.get("exclusive")
        if exclusive is None:
            exclusive = kind == "专属星灵"
        allows = []
        for did in ids:
            other = _astrolabe_table(did, cfg) or {}
            allows.append({"define_id": did, "name": other.get("name") or "",
                           "exclusive": bool(other.get("exclusive")) if other.get("exclusive") is not None
                           else (other.get("kind") == "专属星灵")})
        out.append({"index": n, "kind": kind, "slot_role": role, "define_id": ids[0],
                    "name": item.get("name") or "",
                    "kind_source": "配置 locatedTypeId" if item.get("located_type_id") is not None else "按位置推定",
                    "mutable": len(ids) > 1, "allowed": list(ids), "allows": allows,
                    "exclusive": bool(exclusive), "all_signs": item.get("all_signs") or "",
                    "battle_power": item.get("battle_power")})
    return out


def badge_slots(src, race_id, cfg):
    """元魂槽位：从图鉴 `recBadgeIdStr` 解析（`通用#专属|通用#专属` 的编号列表）。"""
    pet = _dictionary_pet(src, race_id)
    raw = str(pet.get("recBadgeIdStr") or "").strip()
    if not raw:
        return []
    out = []
    for n, slot in enumerate(raw.split("|")):
        ids = [x for x in slot.split("#") if x.strip().isdigit()]
        entry = {"index": n, "generic": None, "exclusive": None, "generic_max_level": None}
        if ids:
            did = int(ids[0])
            item = _badge_table(did, cfg)
            levels = sorted(int(x) for x in (item.get("levels") or {}) if str(x).isdigit())
            entry["generic"] = did
            entry["generic_max_level"] = levels[-1] if levels else None
        if len(ids) > 1:
            entry["exclusive"] = int(ids[1])
        out.append(entry)
    return out


def empty_scheme():
    """空方案：三个结构都为 None，表示沿用当前（模板/背包）对应来源。"""
    return {"stargod": None, "astrolabe": None, "badge": None, "sacred": None}


def normalize_scheme(value):
    """把外部方案规范化；未知字段保留（前端不丢数据），只校验结构。"""
    if value is None:
        return empty_scheme()
    if not isinstance(value, dict):
        raise SchemeError("养成方案应为对象：%r" % (value,))
    out = empty_scheme()
    out.update(value)
    return out


def normalize_schemes(value):
    """六套方案列表 → 定长 6 项（缺的补空方案，多余的忽略）。"""
    if value is None:
        return [empty_scheme() for _ in range(SCHEME_COUNT)]
    if not isinstance(value, list):
        raise SchemeError("方案列表应为数组：%r" % (value,))
    out = [normalize_scheme(x) for x in value[:SCHEME_COUNT]]
    while len(out) < SCHEME_COUNT:
        out.append(empty_scheme())
    return out


def scheme_of(extra, index):
    """从 extras 里取指定序号的方案；序号越界或没有设置时返回空方案。"""
    schemes = normalize_schemes((extra or {}).get("schemes"))
    try:
        number = int(index or 0)
    except (TypeError, ValueError):
        number = 0
    if not 0 <= number < SCHEME_COUNT:
        raise SchemeError("方案序号应为 0–%d：%r" % (SCHEME_COUNT - 1, index))
    return schemes[number]


def active_index(extra):
    """当前方案序号（缺字段按 0，兼容旧存档）。"""
    try:
        return int((extra or {}).get("scheme") or 0)
    except (TypeError, ValueError):
        return 0


# 万变星神只能变成同品质的星神：79 万变金星 → 金星，80 万变红星 → 红星（HypoPetTermStargod.DEFAULT_C_GOLD/RED）
WANDER_TARGET_COLORS = {79: "金", 80: "红"}

# ---------------------------------------------------------------- 星轮闪耀上限（用户 2026-10-12 确认的产品规则）
#
# 每只精灵、每套独立方案：**闪耀的星灵（普通＋专属）≤ 3**。装备数量不设上限——每个星灵位置
# 最多 1 颗（既有规则保留），所以最多 = 星灵位置数（典型 5 个）；未闪耀的星灵不占名额、点亮也不占
# 名额，闪耀则必须点亮（`闪耀=1 且 点亮=0` 一律拒绝；真实背包 714 条星灵记录里 0 例外）。
# 核心（编号 0）与连结（编号 1）是**基座**：始终计入面板，由方案编码出的星轮会自动补齐基座
# （见 `normalize_astrolabe_bases`），基础来源（模板 5／背包原始编码）不改写。
# 位置数量（图鉴 astrolabeDefine 的段数）与这个名额无关：段数可以超过 3，名额仍是 3，
# 所以不能把编码数组截成前几段。
ASTROLABE_TWINKLE_LIMIT = 3
# 旧名保留为别名（调用点不必逐个改名；语义已按闪耀口径）
ASTROLABE_STAR_LIMIT = ASTROLABE_TWINKLE_LIMIT
ASTROLABE_QUOTA_PREFIX = "星灵配额："
# 基座类型：这两个 kind 不是星灵（官方 locatedTypeId 0=核心、1=连结），始终计入面板
ASTROLABE_BASE_KINDS = ("核心", "连结")
# 基座的官方编号：0 星迹·核心、1 星迹·连结（astrolabe_slots 的 define_id 同口径）
ASTROLABE_BASE_IDS = {"核心": 0, "连结": 1}


def segments_from_astrolabe_code(code, cfg):
    """星轮编码 → 按**原始位置**分组的结构化段（空段保留位置，后面的段不前移）。"""
    if not code:
        return []
    items, _warnings = decode_astrolabe(code, cfg)
    groups = {}
    for item in items:
        groups.setdefault(item["segment"], []).append(
            {"id": item["id"], "lit": item["lit"], "twinkle": item["twinkle"]})
    if not groups:
        return []
    return [groups.get(k, []) for k in range(1, max(groups) + 1)]


def normalize_astrolabe_bases(segments, src=None, race_id=None, cfg=None):
    """给**方案编码出的**星轮补齐核心／连结基座（规格 §1.2）。

    - 核心位置写 `0:1`、每个连结位置写 `1:1`；该位置已有基座时把点亮强制为 1（不新增、不重复）；
    - 星灵原样保留（含第二段点亮与第三段闪耀标记），并排在基座之后（官方编码顺序）；
    - 位置结构只取图鉴 `astrolabeDefine`；拿不到位置信息时**原样返回**，不猜段数、不硬编码；
    - 只处理基座，所以「卸下全部星灵」（`scheme.astrolabe = []`）会得到「只剩基座」的编码，
      而不是空编码；基础来源（模板 5／背包原始编码）不经这个函数，保持原样。
    """
    if segments is None:
        return None
    rows = [[item for item in (seg or []) if item] for seg in segments]
    if src is None or race_id is None or cfg is None:
        return rows
    slots = astrolabe_slots(src, race_id, cfg)
    if not slots:
        return rows
    for pos, slot in enumerate(slots):
        role = slot.get("slot_role")
        if role not in ASTROLABE_BASE_KINDS:
            continue
        while len(rows) <= pos:
            rows.append([])
        bases, stars = [], []
        for item in rows[pos]:
            kind = (_astrolabe_table(item.get("id"), cfg).get("kind") or "")
            if kind in ASTROLABE_BASE_KINDS:
                bases.append({"id": int(item.get("id") or 0), "lit": True})
            else:
                stars.append(item)
        if not bases:
            bases = [{"id": ASTROLABE_BASE_IDS[role], "lit": True}]
        rows[pos] = bases + stars
    return rows


def astrolabe_stars(segments, src=None, race_id=None, cfg=None):
    """按真实位置列出星轮段里的每一个条目，并标出它是否占**闪耀**名额。

    - 核心／连结基座：`base=True`、`counted=False`（位置与编码原样保留）；
    - 星灵／专属星灵：`counted = twinkled`（官方编码第三段 = 1 才算闪耀；两段写法按**未闪耀**
      处理，点亮照旧看第二段）；
    - 配置里查不到的编号：`known=False`，闪耀标记**原样**计数——不能因为「认不出来」就少算。
    """
    slots = astrolabe_slots(src, race_id, cfg) if (src is not None and race_id is not None) else []
    out = []
    for pos, seg in enumerate(segments or []):
        slot = slots[pos] if pos < len(slots) else None
        for index, item in enumerate(seg or []):
            if not item:
                continue
            did = int(item.get("id") or 0)
            entry = _astrolabe_table(did, cfg)
            kind = entry.get("kind") or ""
            base = kind in ASTROLABE_BASE_KINDS
            exclusive = entry.get("exclusive")
            if exclusive is None:
                exclusive = kind == "专属星灵"          # 与 astrolabe_entries 同一口径
            exclusive = bool(exclusive)
            lit = bool(item.get("lit"))
            twinkle = item.get("twinkle")
            # 两段写法（twinkle 为 None，只在旧方案或基座里出现）按未闪耀处理；
            # 基座不是星灵，永远不占闪耀名额。
            twinkled = bool(twinkle) if (twinkle is not None and not base) else False
            out.append({"position": pos, "index": index, "id": did,
                        "name": entry.get("name") or "",
                        "kind": kind or ("星灵" if entry else "未知"),
                        "position_name": (slot or {}).get("kind") or ("位置 %d" % (pos + 1)),
                        "slot_role": (slot or {}).get("slot_role") or ("核心" if pos == 0 else "星灵"),
                        "base": base, "counted": twinkled, "exclusive": exclusive,
                        "lit": lit, "twinkle": twinkle, "twinkled": twinkled,
                        "active": twinkled, "known": bool(entry)})
    return out


def astrolabe_quota_message(twinkled, limit=None):
    """超限时的中文原因（同时给出可操作的下一步）。"""
    cap = ASTROLABE_TWINKLE_LIMIT if limit is None else int(limit)
    return ("%s闪耀星灵 %d/%d，超过上限：请取消闪耀到 %d 颗以内（取消闪耀不会卸下星灵）"
            % (ASTROLABE_QUOTA_PREFIX, twinkled, cap, cap))


def astrolabe_quota(segments, src=None, race_id=None, cfg=None, where=None):
    """星轮配额统计：闪耀数量、装备数量与位置数（纯函数，预览与校验共用）。

    返回 `limit`/`used`/`twinkle`/`equipped`/`positions`/`normal`/`exclusive`/`over`/
    `draft`/`stars`/`bases`/`errors`；`where` 是错误前缀（沿用既有写法）。
    """
    stars = astrolabe_stars(segments, src, race_id, cfg)
    twinkles = [x for x in stars if x["counted"]]
    equipped = [x for x in stars if not x["base"]]
    normal = [x for x in twinkles if not x["exclusive"]]
    exclusive = [x for x in twinkles if x["exclusive"]]
    unknown = [x for x in stars if not x["known"]]
    unlit = [x for x in twinkles if not x["lit"]]
    over = len(twinkles) > ASTROLABE_TWINKLE_LIMIT
    errors = []
    if over:
        message = astrolabe_quota_message(len(twinkles))
        errors.append(("%s%s" % (where, message)) if where else message)
    for item in unlit:
        errors.append("%s星灵「%s」（%d，位置 %d）闪耀但没有点亮：闪耀必须点亮（可以取消闪耀或改回点亮）"
                      % (("%s" % where) if where else "", item["name"] or item["id"], item["id"],
                         item["position"] + 1))
    if unknown:
        errors.append("%s无法识别的星轮编号：%s（闪耀标记按原样计数，不能当成基座绕过）"
                      % (("%s" % where) if where else "",
                         "、".join(str(x["id"]) for x in unknown)))
    slots = astrolabe_slots(src, race_id, cfg) if (src is not None and race_id is not None) else []
    positions = len([x for x in slots if x.get("slot_role") != "核心"]) if slots else None
    return {"limit": ASTROLABE_TWINKLE_LIMIT, "used": len(twinkles), "twinkle": len(twinkles),
            "equipped": len(equipped), "positions": positions,
            "normal": len(normal), "exclusive": len(exclusive), "over": over,
            "draft": bool(over or unlit or unknown), "stars": stars,
            "bases": [x for x in stars if x["base"]], "errors": errors}


def astrolabe_quota_from_code(code, src=None, race_id=None, cfg=None, where=None):
    """最终生效的星轮编码 → 配额统计；编码非空但解析不出时**不当作 0 颗**放行。"""
    if not code:
        return astrolabe_quota([], src, race_id, cfg, where=where)
    segments = segments_from_astrolabe_code(code, cfg)
    quota = astrolabe_quota(segments, src, race_id, cfg, where=where)
    if not segments:
        quota["unparsed"] = True
        quota["errors"] = list(quota["errors"]) + [
            "%s星轮编码无法解析（%r）：不能按 0 颗星灵放行，请修正编码或卸下全部星灵"
            % (("%s" % where) if where else "", code)]
    return quota


def astrolabe_allowed(src, race_id, cfg):
    """按位置给出**实际许可**的星灵编号（前端候选过滤与后端校验共用同一份规则）。

    - 核心位置：不可编辑（只放星迹·核心）；
    - 连结位置：配置里的推荐 + 任一官方非专属星灵（模板 5 把星灵换了位置，配置段里的编号不是许可）；
    - 星灵／专属星灵位置：配置里该段的允许集合（专属只认该精灵自己的）。
    """
    slots = astrolabe_slots(src, race_id, cfg)
    link_pool = sorted(int(did) for did, item in (getattr(cfg, "astrolabe", None) or {}).items()
                       if item.get("kind") == "星灵" and not item.get("exclusive"))
    out = []
    for slot in slots:
        role = slot.get("slot_role")
        allowed = list(slot.get("allowed") or [])
        if role == "连结":
            allowed = sorted(set(allowed) | set(link_pool))
            note = "连结位置允许任意官方非专属星灵（配置里的编号只是推荐）"
        elif role == "核心":
            note = "核心位置只放星迹·核心，不能装星灵"
        else:
            note = "只认该精灵自己的专属星灵" if slot.get("exclusive") else "配置 astrolabeDefine 允许的星灵"
        out.append({"index": slot.get("index"), "name": slot.get("name"),
                    "kind": slot.get("kind"), "slot_role": role,
                    "editable": role != "核心", "allowed": allowed, "note": note,
                    "exclusive": bool(slot.get("exclusive")), "define_id": slot.get("define_id")})
    return out


def validate_astrolabe_code(code, src, race_id, cfg, where=None):
    """继承来源的最终编码与编辑方案使用同一套位置、重复和配额规则。"""
    quota = astrolabe_quota_from_code(code, src, race_id, cfg, where=where)
    if quota.get("unparsed"):
        return quota["errors"]
    errors = []
    _validate_astrolabe(segments_from_astrolabe_code(code, cfg), src, race_id, cfg, errors)
    return [("%s：%s" % (where, message)) if where else message for message in errors]


def _validate_stargod(slots, race_id, cfg, errors):
    """星神槽：编号、等级（按**生效目标**的等级表）、万变颜色。

    两种写法（目标在 id / 目标在 star_id）先归一成官方编码口径（id = 目标、star_id = 原星神）再校验，
    所以 `{id:79, star_id:66}` 与 `{id:66, star_id:79}` 走同一套判定。颜色只采信 `stargod_color` 的
    官方编号证据：目标品质未分类时明确报「品质未知」，不按名字猜。
    """
    from .stargod_color import classify

    for pos, raw_slot in enumerate(slots or []):
        if not raw_slot:
            continue
        slot = _normalize_stargod_slot(raw_slot)
        did = int(slot.get("id") or 0)
        if did == 0:
            continue
        item = _stargod_table(did, cfg)
        if not item:
            errors.append("星神槽 %d：配置里没有星神 %d" % (pos + 1, did))
            continue
        levels = item.get("levels") or {}
        level = int(slot.get("level") or 0)
        if str(level) not in [str(x) for x in levels]:
            errors.append("星神槽 %d：%s 没有 %d 级" % (pos + 1, item.get("name") or did, level))
        star_id = int(slot.get("star_id") or did)
        if star_id == did:
            continue
        if star_id not in WANDER_STARGOD_IDS:
            errors.append("星神槽 %d：第三段原星神只能是万变金星 79 或万变红星 80，实际 %d" % (pos + 1, star_id))
            continue
        if did in WANDER_STARGOD_IDS:
            errors.append("星神槽 %d：万变星神不能以另一个万变星神为目标" % (pos + 1))
            continue
        want = WANDER_TARGET_COLORS[star_id]
        wander = "万变金星 79" if star_id == 79 else "万变红星 80"
        color = classify(did, item.get("name"))
        if color["quality"] is None:
            errors.append("星神槽 %d：%s（%d）的品质未知（%s），无法确认能否由%s变成"
                          % (pos + 1, item.get("name") or did, did, color["reason"], wander))
        elif color["color"] != want:
            errors.append("星神槽 %d：%s 只能变成%s星神，%s（%d）是%s"
                          % (pos + 1, wander, want, item.get("name") or did, did, color["color"]))


def _validate_astrolabe(segments, src, race_id, cfg, errors):
    """星轮校验：位置数量、每个位置**最多一个星灵**（核心/连结基座不占名额）、编号与重复。

    位置结构与允许集合都来自图鉴 `astrolabeDefine`。实测口径：`astrolabeDefine` 的每一段是一个
    位置，段内编号 = 该位置的基座（如 `1` 星迹·连结）或星灵/专属星灵；编码里一个位置形如
    `0:1`（只核心）、`1:1#357:1:1`（基座 + 一个星灵）、`420:1:1`（专属星灵）。
    所以**一个位置最多一个星灵、最多一个基座**；同段无限重复曾经能通过（星灵 F09 生命率 +400%；
    核心/连结 R05 全属性率 +300%/+75%），这里按「段内星灵数 ≤ 1」「段内基座数 ≤ 1」「核心位置不装星灵、
    整个星轮只有 1 个核心」「跨位置不得重复同一个星灵」拒绝。真实模板（核心 | 连结+星灵 ×4 | 专属星灵）照常通过。
    缺 `astrolabeDefine` 时退化为「编号存在 + 段内星灵 ≤ 1 + 不重复」。
    """
    slots = astrolabe_slots(src, race_id, cfg)
    limit = len(slots) if slots else None
    seen = {}
    core_pos = None
    # 连结位置的星灵：astrolabeDefine 每段写的只是推荐，不是许可。全图鉴模板 5 里 97 份把连结星灵换了位置，
    # 炎龙侠 7004 还装了推荐之外的星灵·格挡 355，所以连结位置许可「连结基座 + 任一官方非专属星灵」
    # （配置 kind=星灵，即 locatedTypeId=2）；专属星灵位置仍只认该精灵自己的推荐专属；跨位置不得重复。
    link_pool = {int(did) for did, item in (getattr(cfg, "astrolabe", None) or {}).items()
                 if item.get("kind") == "星灵" and not item.get("exclusive")}
    for pos, seg in enumerate(segments or []):
        items = [item for item in (seg or []) if item]
        bases = []
        slot = slots[pos] if slots and pos < len(slots) else None
        if limit is not None and pos >= limit:
            errors.append("星轮位置 %d：该精灵的星轮只有 %d 个位置（图鉴 astrolabeDefine）" % (pos + 1, limit))
            continue
        allowed = set(slot["allowed"]) if slot else None
        if slot and slot.get("slot_role") == "连结":
            allowed |= link_pool
        stars = []
        for item in items:
            did = int(item.get("id") or 0)
            # 编号 0 是星迹·核心（官方 defineId=0），必须照常校验，不能当空槽跳过
            entry = _astrolabe_table(did, cfg)
            if not entry:
                errors.append("星轮位置 %d：配置里没有星灵 %d" % (pos + 1, did))
                continue
            if allowed is not None and did not in allowed:
                errors.append("星轮位置 %d（%s）：%s 不属于该位置（图鉴 astrolabeDefine 允许：%s）"
                              % (pos + 1, slot.get("slot_role") or slot.get("kind"),
                                 entry.get("name") or did,
                                 "、".join(str(x) for x in slot["allowed"]) or "无"))
                continue
            # 段内编号是「基座 + 星灵」的组合：基座（核心/连结）单独计数，每个位置最多 1 个
            if (entry.get("kind") or "") in ("核心", "连结"):
                bases.append((did, entry))
                continue
            stars.append((did, entry))
        if len(bases) > 1:
            errors.append("星轮位置 %d：同一位置最多 1 个基座（核心或连结），实际 %d 个（%s）"
                          % (pos + 1, len(bases), "、".join(str(d) for d, _e in bases)))
            continue
        is_core = bool(bases) and bases[0][1].get("kind") == "核心"
        if is_core and stars:
            errors.append("星轮位置 %d：核心位置只放星迹·核心，不能再装星灵" % (pos + 1))
            continue
        if is_core:
            if core_pos is not None:
                errors.append("星轮位置 %d：星迹·核心已在位置 %d，整个星轮只有 1 个核心"
                              % (pos + 1, core_pos + 1))
                continue
            core_pos = pos
        if len(stars) > 1:
            errors.append("星轮位置 %d：同一位置最多装 1 个星灵，实际 %d 个（%s）"
                          % (pos + 1, len(stars), "、".join(str(d) for d, _e in stars)))
            continue
        for did, entry in stars:
            if did in seen:
                errors.append("星灵 %s（%d）已在星轮位置 %d，不能在不同位置重复装"
                              % (entry.get("name") or did, did, seen[did] + 1))
            else:
                seen[did] = pos
    # 用户 2026-10-12 确认的产品规则：闪耀的星灵 ≤ 3、闪耀必须点亮；装备数量不设上限。
    # 位置错误（越界/重复/专属不符）照常逐条报，配额单独统计，不被前一条 `continue` 吞掉。
    errors += astrolabe_quota(segments, src, race_id, cfg)["errors"]


def _badge_allowed(slot_config, key):
    """该槽的推荐编号集合；`badge_slots` 给的是单个编号（`generic`/`exclusive`），也兼容列表。"""
    value = (slot_config or {}).get(key)
    if value is None:
        return set()
    if isinstance(value, int):
        return {value}
    return set(value)


def _exclusive_family(configured, cfg):
    """该精灵可用的专属元魂集合：与图鉴推荐专属元魂**同激活材料**（`materialStrToActivate`）的全部专属元魂。

    官方配置里同一精灵的几条专属元魂共用同一激活材料（秩序 461–464 都是 `4:1406:1`），推荐的只是其中
    两条；模板 5 可以装同族的另外两条（秩序 463/464）。推荐专属缺激活材料字段（合成配置）时退回推荐编号本身。
    返回 (集合, 依据说明)。
    """
    recommended = set()
    for slot in configured or []:
        recommended |= _badge_allowed(slot, "exclusive")
    materials = set()
    for did in recommended:
        material = (_badge_table(did, cfg) or {}).get("material")
        if material:
            materials.add(material)
    family = set(recommended)
    if materials:
        for did, item in (getattr(cfg, "badge", None) or {}).items():
            if item.get("material") in materials and _is_exclusive_badge(item, cfg, int(did)):
                family.add(int(did))
    return family, ("与推荐专属元魂同激活材料 materialStrToActivate" if materials
                    else "图鉴 recBadgeIdStr 推荐编号")


def _validate_badge(slots, cfg, errors, src=None, race_id=None):
    """元魂校验：槽位数量、编号/等级/类别、专属绑定与重复。

    槽数来自图鉴 `recBadgeIdStr`（`通用#专属|…`）；里面的编号只是**推荐**，不是唯一许可（R06：超能推荐
    611/612 而模板 5 装 609/610，秩序推荐专属 461/462 而模板装 463/464）。许可集合按官方类别与归属：
    - 通用位置：官方 `type=0` 的通用元魂（全图鉴推荐与模板里两个槽都出现过各类通用元魂，没有逐槽限制）；
    - 专属位置：`type=1` 且与该精灵推荐专属元魂同激活材料（`_exclusive_family`）；推荐里没有专属就不能装；
    - 槽数不超过图鉴槽数，同一元魂不能重复装备（F08：20 个 616 曾把强化/抵抗堆到 2000/1680）。
    """
    configured = badge_slots(src, race_id, cfg) if (src is not None and race_id is not None) else []
    family, family_basis = _exclusive_family(configured, cfg)
    if configured and len(slots or []) > len(configured):
        errors.append("元魂槽最多 %d 个（图鉴 recBadgeIdStr），实际 %d 个"
                      % (len(configured), len(slots)))
    seen = {}
    for pos, slot in enumerate(slots or []):
        if not slot:
            continue
        did = int(slot.get("id") or 0)
        if did:
            item = _badge_table(did, cfg)
            if not item:
                errors.append("元魂槽 %d：配置里没有元魂 %d" % (pos + 1, did))
            else:
                if _is_exclusive_badge(item, cfg, did):
                    errors.append("元魂槽 %d：%s 是专属元魂，只能放在专属位置（不能当通用元魂）"
                                  % (pos + 1, item.get("name") or did))
                levels = [str(x) for x in (item.get("levels") or {})]
                if levels and str(int(slot.get("level") or 0)) not in levels:
                    errors.append("元魂槽 %d：%s 没有 %d 级" % (pos + 1, item.get("name") or did,
                                                              int(slot.get("level") or 0)))
                if did in seen:
                    errors.append("元魂 %s（%d）已在元魂槽 %d，不能重复装备"
                                  % (item.get("name") or did, did, seen[did] + 1))
                else:
                    seen[did] = pos
        ex = int(slot.get("exclusive_id") or 0)
        if ex:
            item = _badge_table(ex, cfg)
            if not item:
                errors.append("元魂槽 %d：配置里没有专属元魂 %d" % (pos + 1, ex))
            else:
                if not _is_exclusive_badge(item, cfg, ex):
                    errors.append("元魂槽 %d：%s 是通用元魂，不能放进专属位置" % (pos + 1, item.get("name") or ex))
                elif configured and not family:
                    errors.append("元魂槽 %d：该精灵没有专属元魂（图鉴 recBadgeIdStr 没有推荐专属），不能装 %s"
                                  % (pos + 1, item.get("name") or ex))
                elif configured and ex not in family:
                    errors.append("元魂槽 %d：%s（%d）不是该精灵的专属元魂（可装：%s；依据：%s）"
                                  % (pos + 1, item.get("name") or ex, ex,
                                     "、".join(str(x) for x in sorted(family)), family_basis))
                if ex in seen:
                    errors.append("专属元魂 %s（%d）已在元魂槽 %d，不能重复装备"
                                  % (item.get("name") or ex, ex, seen[ex] + 1))
                else:
                    seen[ex] = pos


def _is_exclusive_badge(item, cfg, did):
    """配置里的元魂是通用还是专属。

    官方 `PetBadgeConfig` 的 `type` 就是判据（离线缓存实测：652 条里 type=0 的 37 条全部有等级表、
    type=1 的 615 条全部没有等级表）：`type=1` 是专属元魂唤醒、`type=0` 是通用元魂。
    `type` 缺失时才退回 `progression_catalog` 的既有口径（有等级表 = 通用）。
    """
    kind = item.get("type")
    if kind is not None:
        return int(kind) != 0
    levels = item.get("levels") or {}
    return not any(str(x).lstrip("-").isdigit() for x in levels)


def validate_scheme(scheme, src, race_id, cfg):
    """方案合法性：槽位数量、编号存在、等级存在、专属绑定；返回中文错误列表（空即通过）。

    星轮按 `normalize_astrolabe_bases` 补齐基座后再校验（核心／连结固定计入面板，用户不能卸下），
    所以「卸下全部星灵」得到的「只有基座」方案照常合法。
    """
    errors = []
    scheme = normalize_scheme(scheme)
    slots = stargod_slots(src, race_id, cfg)
    stargod = scheme.get("stargod")
    if stargod is not None:
        if not isinstance(stargod, list):
            errors.append("星神槽应为数组：%r" % (stargod,))
        else:
            if slots and len(stargod) > len(slots):
                errors.append("星神槽最多 %d 个（图鉴 stargodSlotMaxLevel），实际 %d 个"
                              % (len(slots), len(stargod)))
            if not slots and any(stargod):
                errors.append("该精灵的星神槽上限为 0，不能装备星神")
            _validate_stargod(stargod, race_id, cfg, errors)
    astrolabe = scheme.get("astrolabe")
    if astrolabe is not None:
        if not isinstance(astrolabe, list):
            errors.append("星轮应为数组：%r" % (astrolabe,))
        else:
            _validate_astrolabe(normalize_astrolabe_bases(astrolabe, src, race_id, cfg),
                                src, race_id, cfg, errors)
    badge = scheme.get("badge")
    if badge is not None:
        if not isinstance(badge, list):
            errors.append("元魂槽应为数组：%r" % (badge,))
        else:
            _validate_badge(badge, cfg, errors, src=src, race_id=race_id)
    return errors


def scheme_codes(scheme, base_codes, src=None, race_id=None, cfg=None):
    """方案叠加到基础编码上：只替换方案里显式给出的来源，其余沿用基础（模板/背包）编码。

    星神/星轮/元魂用结构化字段重新组合成官方编码；`sacred` 沿用基础编码。
    星神槽支持两种等价写法（Codex 验收 F10）：
    - `{"id": 66, "level": 8, "star_id": 79}`（目标星神 = id，第三段 = 原星神）→ `66:8:79`；
    - `{"id": 79, "level": 8, "star_id": 66}`（原星神 = id，目标在 star_id）→ 也会归一成 `66:8:79`，
      与原背包/阵型代码的写法一致，避免把目标写在第三段导致实际无效果。

    给了 `src`/`race_id` 时，方案里的星轮先按 `normalize_astrolabe_bases` 补齐核心／连结基座
    （核心 0:1、连结 1:1，用户不能卸下）；**所有产出方案编码的路径都传这两个参数**，只有纯编码
    单元测试（不涉及位置结构）可以省略。基础来源的原始编码永远不改写。
    """
    codes = dict(base_codes or {})
    scheme = normalize_scheme(scheme)
    if scheme.get("stargod") is not None:
        codes["stargod"] = encode_stargod([_normalize_stargod_slot(x) for x in scheme["stargod"]])
    if scheme.get("astrolabe") is not None:
        segments = normalize_astrolabe_bases(scheme["astrolabe"], src, race_id,
                                             cfg if cfg is not None else (src or {}).get("cfg"))
        codes["astrolabe"] = encode_astrolabe(segments)
    if scheme.get("badge") is not None:
        codes["badge"] = encode_badge(scheme["badge"])
    return codes


def _normalize_stargod_slot(slot):
    """把「原星神 / 目标星神」两种写法统一成官方编码要求的 (did=目标, star_id=原星神)。

    官方编码 `did:level:star_id` 里 `did` 是**生效目标**、第三段是**原星神**（万变槽本身没有效果，
    见 `decode_stargod`/`progression_catalog`）。所以当 `id` 是万变星神（79 金 / 80 红）而
    `star_id` 指向真实星神时，两者对调，否则会编出 `79:8:66`（面板与战斗都拿不到效果）。
    """
    if not isinstance(slot, dict):
        return slot
    did = int(slot.get("id") or 0)
    if did not in WANDER_STARGOD_IDS or slot.get("star_id") is None:
        return slot
    target = int(slot.get("star_id") or 0)
    if not target or target in WANDER_STARGOD_IDS:
        return slot
    out = dict(slot)
    out["id"], out["star_id"] = target, did
    return out


def scheme_from_codes(src, race_id, codes, cfg, empty_as_unloaded=False):
    """当前养成编码 → 结构化方案（编辑界面回填用；解不出来的地方留 None，不猜）。

    槽位按编码里的**原始位置**回填（空槽留 None、空星轮位置留 []），不把后面的槽压到前面。
    `empty_as_unloaded=True` 时，codes 里显式为空串的来源回填成空数组（= 当前确实没装，另存后仍是卸空）；
    默认 False 保持「覆盖编码」口径（空串 = 沿用基础来源）。
    """
    out = empty_scheme()
    if empty_as_unloaded:
        for key in ("stargod", "astrolabe", "badge"):
            if key in (codes or {}) and codes.get(key) == "":
                out[key] = []
    dictionary = src.get("dictionary") or {}
    try:
        stargods, _w = decode_stargod(codes.get("stargod"), cfg)
    except Exception:                                   # noqa: BLE001 - 配置残缺时按空处理
        stargods = []
    if stargods:
        count = len(stargod_slots(src, race_id, cfg))
        slots = [None] * max(count, max(it["index"] for it in stargods))
        for it in stargods:
            slots[it["index"] - 1] = {"id": it["id"], "level": it["level"], "star_id": it["star_id"]}
        out["stargod"] = slots
    try:
        astrolabes, _w = decode_astrolabe(codes.get("astrolabe"), cfg)
    except Exception:                                   # noqa: BLE001
        astrolabes = []
    if astrolabes:
        groups = {}
        for it in astrolabes:
            groups.setdefault(it["segment"], []).append(
                {"id": it["id"], "lit": it["lit"], "twinkle": it["twinkle"]})
        out["astrolabe"] = [groups.get(k, []) for k in range(1, max(groups) + 1)]
    try:
        badges, _w = decode_badge(codes.get("badge"), cfg)
    except Exception:                                   # noqa: BLE001
        badges = []
    if badges:
        slots = {}
        for it in badges:
            entry = slots.setdefault(it["slot"], {"id": 0, "level": 0, "exclusive_id": 0,
                                                  "exclusive_active": False})
            if it["category"] == "元魂":
                entry["id"], entry["level"] = it["id"], it["level"]
            else:
                entry["exclusive_id"], entry["exclusive_active"] = it["id"], bool(it["active"])
        out["badge"] = [slots.get(k) for k in range(1, max(slots) + 1)]
    out["sacred"] = codes.get("sacred")
    return out
