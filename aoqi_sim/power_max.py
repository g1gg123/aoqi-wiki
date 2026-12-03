# -*- coding: utf-8 -*-
"""图鉴极限战斗力（养成模板 2）。

口径（规格 `docs/research/2026-10-27-图鉴极限战斗力-规格.md`）：客户端 `petcollectionv4` 的
`Pcv4Util.calMaxBattlePower(raceId)` = `IIdealPetService.getHypotheticalPetBySetId(raceId, 2).petBuild.battlePower`，
即**养成模板 2「完美极品」的假想精灵**的战斗力。服务器背包记录的 `xzdl` 与它相等（背包 156 只里 155 只逐位相等，
唯一的 5157 星迹·极用到源兽和传说石，本模块不实现）。

公式（客户端 `PetBuild.battlePower`）：

    极限战斗力 = 等级项 + 星神 + 元魂 + 星轮 + 源兽神觉

只补「图鉴口径」，并按三级优先级兜底（绝不覆盖更高优先级来源）：

1. 显式 `xzdl` / `power_max`（实采或输入配置）→ 原样保留；
2. 图鉴模板 2 计算结果（本模块）→ `power_max_source = {"kind": "图鉴模板2", …}`；
3. 仅当 1、2 都拿不到时，用单宠当前战力 `zdl` 代理 → `power_max_source = {"kind": "zdl代理", …}`
   （条件与依据见 `docs/research/2026-12-02-Wave3-Stage4输入卫生与门禁清零报告.md` §1.6）。
"""
import re
import xml.etree.ElementTree as ET

from aoqi_client.panel import PanelError, template_codes, template_key
from aoqi_client.swf import binary_blobs

from .jobs import pet_jobs
from .sources import PETDATA_XML, class_constants

TEMPLATE_ID = 2                                   # 图鉴极限战斗力用的养成模板（完美极品）
# `zdl` 代理兜底（第 3 级，Wave 3 §1.6 的可选后续项）：只在「显式 xzdl 与图鉴计算都不可用」时启用。
ZDL_SOURCE_KIND = "zdl代理"
ZDL_FIELD = "zdl"
ZDL_NOTE = ("单宠当前战力（抓包 cl[].zdl / 背包 raw.zdl）代理极限战斗力："
            "仅在缺 xzdl 且图鉴模板 2 算不出时兜底；排序口径弱于图鉴口径（Wave 3 §1.6）")
DEFAULT_STARGOD_LEVEL = 6                         # stargodSlotMaxLevel 为 0 或缺失时星神按 6 级
ATTACK_GIFTS = {"物": "超物攻", "魔": "超魔攻"}    # 攻击类型 → 只算这一项超攻天赋
FIXED_GIFTS = ("生命", "速度", "超物防", "超魔防")
ASTROLABE_TWINKLE_NEED = 3                        # 全盘闪耀数达到这个数再加固定值
ASTROLABE_TWINKLE_BONUS = 150
SKIP_RELATIONS = ("克隆", "异灵")                  # 克隆面板取以撒、异灵不参与按战力选人，都不补图鉴值
PART_KEYS = ("level", "stargod", "badge", "astrolabe", "sacred")
REQUIRED_SOURCES = (("power_tables", "官方极限战斗力表"), ("ideals", "理想养成配置"),
                    ("gift_names", "天赋名称表"), ("dictionary", "图鉴"),
                    ("base", "精灵基础属性"), ("cfg", "养成配置"))
_ATTR = re.compile(r'([\w:-]+)="([^"]*)"')
_PETDATA_TAG = re.compile(r"<petdata\b[^>]*>")
_S_TAG = re.compile(r"<s\b([^>]*)>(.*?)</s>", re.S)
_L_TAG = re.compile(r"<l\b([^>]*)>")


class PowerTableError(Exception):
    """极限战斗力查表数据无法从官方资源里读出来。"""


def _int(value):
    """宽松转整数：空串、None、布尔与非数字都返回 None（不把缺失当 0）。"""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def _number(value):
    """有限数值判定（拒绝布尔、NaN 与无穷），与 `model._num` 同口径。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return value == value and abs(value) != float("inf")


def _lookup(table, key):
    """按编号查表：同时容忍整数键与字符串键（JSON 往返后键会变成字符串）。"""
    if not isinstance(table, dict) or key is None:
        return None
    for candidate in (key, str(key)):
        try:
            if candidate in table:
                return table[candidate]
        except TypeError:                                     # 不可哈希的键（调用方传错类型）
            return None
    return None


def _detail(reason=None, **parts):
    """明细骨架：分项先按 0 占位，算到哪写到哪。"""
    detail = {"template": TEMPLATE_ID,
              "parts": {key: 0 for key in PART_KEYS},
              "attack": None, "attack_basis": None, "reason": reason}
    for key, value in parts.items():
        detail["parts"][key] = value
    return detail


# ---------------------------------------------------------------- 官方资源 → 查表数据

def _blob_text(swf_bytes, symbol, label, notes):
    """从 SWF 的内嵌数据（标签 87）里取 XML 文本；类名可以是完整名或片段。"""
    blobs = binary_blobs(swf_bytes)
    exact = blobs.get(symbol)
    if exact is None:
        names = sorted(name for name in blobs if symbol in name)
        if not names:
            raise PowerTableError("%s 中没有类名含 %s 的内嵌 XML" % (label, symbol))
        exact = blobs[names[0]]
    return exact.decode("utf-8", "replace")


def _parse_xml(text, label, notes):
    """标准 XML 解析；只有解析失败时才退回正则（退回原因记进 notes，不静默）。"""
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:                              # noqa: BLE001 - 只有解析失败才退回
        notes.append("%s 标准 XML 解析失败（%s），已退回正则解析" % (label, exc))
        return None


def _attrs(text):
    return dict(_ATTR.findall(text))


def _levels_of(nodes):
    """`<l level= battlePower=>` 节点序列 → {等级: 战斗力}。"""
    out = {}
    for node in nodes:
        level, power = _int(node.get("level")), _int(node.get("battlePower"))
        if level is None or power is None:
            continue
        out[level] = power
    return out


def _levels_of_text(body):
    """正则兜底：`<l …>` 属性串序列 → {等级: 战斗力}。"""
    out = {}
    for match in _L_TAG.finditer(body):
        attrs = _attrs(match.group(1))
        level, power = _int(attrs.get("level")), _int(attrs.get("battlePower"))
        if level is None or power is None:
            continue
        out[level] = power
    return out


def _basic_table(swf_bytes, notes):
    """PetDataService 内嵌 XML → {raceId: BasicZhanDouLi}（属性顺序不固定，按 XML 解析）。"""
    text = _blob_text(swf_bytes, PETDATA_XML, "PetDataService", notes)
    root = _parse_xml(text, "PetDataService", notes)
    out = {}
    if root is not None:
        for node in root.iter("petdata"):
            race, value = _int(node.get("RaceId")), _int(node.get("BasicZhanDouLi"))
            if race is None or value is None:
                continue
            out[race] = value
        return out
    for match in _PETDATA_TAG.finditer(text):
        attrs = _attrs(match.group(0))
        race, value = _int(attrs.get("RaceId")), _int(attrs.get("BasicZhanDouLi"))
        if race is None or value is None:
            continue
        out[race] = value
    return out


def _stargod_table(swf_bytes, notes):
    """stargodservice 内嵌 `Sgsv3Config` → {星神编号: {等级: 战斗力}}。"""
    text = _blob_text(swf_bytes, "Sgsv3Config", "stargodservice", notes)
    root = _parse_xml(text, "Sgsv3Config", notes)
    out = {}
    if root is not None:
        for node in root.iter("s"):
            define = _int(node.get("defineId"))
            if define is None:
                continue
            out[define] = _levels_of(node.iter("l"))
        return out
    for match in _S_TAG.finditer(text):
        define = _int(_attrs(match.group(1)).get("defineId"))
        if define is None:
            continue
        out[define] = _levels_of_text(match.group(2))
    return out


def _badge_tables(swf_bytes, notes):
    """petbadgeservice 内嵌 `PetBadgeConfig` → （{元魂编号: {等级: 战斗力}}, {元魂编号: 头部战斗力}）。

    头部战斗力写在 `<s defineId= battlePower=>` 上，只有专属元魂（`type=1`）才有，即编码第二段激活时加的那份。
    """
    text = _blob_text(swf_bytes, "PetBadgeConfig", "petbadgeservice", notes)
    root = _parse_xml(text, "PetBadgeConfig", notes)
    badge, heads = {}, {}
    if root is not None:
        for node in root.iter("s"):
            define = _int(node.get("defineId"))
            if define is None:
                continue
            badge[define] = _levels_of(node.iter("l"))
            head = _int(node.get("battlePower"))
            if head is not None:
                heads[define] = head
        return badge, heads
    for match in _S_TAG.finditer(text):
        attrs = _attrs(match.group(1))
        define = _int(attrs.get("defineId"))
        if define is None:
            continue
        badge[define] = _levels_of_text(match.group(2))
        head = _int(attrs.get("battlePower"))
        if head is not None:
            heads[define] = head
    return badge, heads


def build_power_tables(files, dictionary=None):
    """官方资源 → 极限战斗力要用的查表数据（规格第 3.1 节）。

    `dictionary` 是调用方传进来的图鉴索引（保留参数以便与规格签名一致）；计算只按 raceId 查基础战斗力，
    当前用不到它。结构不认识时抛 `PowerTableError`（中文原因），由 `sources.load_sources` 记成可选表失败。
    """
    for key, label in (("petdataservice", "PetDataService"), ("stargodservice", "stargodservice"),
                       ("petbadgeservice", "petbadgeservice"),
                       ("sacredequipmentservice", "sacredequipmentservice")):
        if key not in files:
            raise PowerTableError("极限战斗力表缺少资源 %s（%s）" % (key, label))
    notes = []
    basic = _basic_table(files["petdataservice"], notes)
    if not basic:
        raise PowerTableError("PetDataService 中没有 BasicZhanDouLi（基础战斗力）")
    stargod = _stargod_table(files["stargodservice"], notes)
    if not stargod:
        raise PowerTableError("stargodservice 中没有 Sgsv3Config 星神等级战斗力")
    badge, badge_head = _badge_tables(files["petbadgeservice"], notes)
    if not badge:
        raise PowerTableError("petbadgeservice 中没有 PetBadgeConfig 元魂等级战斗力")
    try:
        star_plans = class_constants(files["sacredequipmentservice"],
                                     "SE_StarUpgradeConfig")["UPDAGE_STAR_UPGRADE_PLANS"]
        stage_plans = class_constants(files["sacredequipmentservice"],
                                      "SE_StageUpgradeConfig")["UPDAGE_STAGE_UPGRADE_PLANS"]
    except (PanelError, KeyError, TypeError) as exc:
        raise PowerTableError("源兽神觉方案表无法读取：%s" % exc)
    return {"basic": basic, "stargod": stargod, "badge": badge, "badge_head": badge_head,
            "star_plans": star_plans, "stage_plans": stage_plans, "notes": notes}


# ---------------------------------------------------------------- 单个种族的极限战斗力

def _attack_type(src, pet, race):
    """攻击类型 → （「物」/「魔」或 None, 「职业」/「种族值兜底」或 None）。

    先用官方职业表按拆分后的职业编号判定（`pet_jobs` 内部逐个 `jobs.attack_kind`：图鉴 job 可能是
    「26-22」这种组合串，直接对整串调 `attack_kind` 会取到错误的十位）；取不到时退回比较种族值。
    """
    job = pet.get("job") if isinstance(pet, dict) else None
    if job not in (None, "", 0, "0") and src.get("job_types"):
        attack = pet_jobs(job, src["job_types"]).get("attack")
        if attack in ATTACK_GIFTS:
            return attack, "职业"
    record = (src.get("base") or {}).get(race)
    stats = record.get("stats") if isinstance(record, dict) else None
    if isinstance(stats, dict):
        physical, magical = stats.get("超物攻种族"), stats.get("超魔攻种族")
        if isinstance(physical, (int, float)) and isinstance(magical, (int, float)):
            return ("物" if physical >= magical else "魔"), "种族值兜底"
    return None, None


def _plan_power(plan, index):
    """源兽神觉方案 → 等级最高那一项的 `args[index]`（星级方案 args[2]、阶级方案 args[3]）。"""
    args = getattr(plan, "args", None)
    if not isinstance(args, (list, tuple)) or len(args) < 3:
        return None
    entries = args[2]
    if not isinstance(entries, (list, tuple)) or not entries:
        return None
    best = None
    for entry in entries:
        entry_args = getattr(entry, "args", None)
        if not isinstance(entry_args, (list, tuple)) or len(entry_args) <= index:
            continue
        level, power = _int(entry_args[0]), _int(entry_args[index])
        if level is None or power is None:
            continue
        if best is None or level > best[0]:
            best = (level, power)
    return None if best is None else best[1]


def _compute(src, race_id):
    """按模板 2 算一个种族 → （整数或 None, 明细）。"""
    detail = _detail()
    tables = src.get("power_tables")
    for key, label in REQUIRED_SOURCES:
        if not src.get(key):
            detail["reason"] = "缺少%s（%s）" % (label, key)
            return None, detail
    dictionary = src["dictionary"]
    race = _int(race_id)
    pet = dictionary.get(str(race_id)) or dictionary.get(str(race)) or {}
    recipe = (src["ideals"].get("PET_CONFIGS") or {}).get(template_key(race_id, dictionary))
    if not isinstance(recipe, (list, tuple)) or not recipe:
        detail["reason"] = "没有养成模板 2 的配方（raceId %s）" % race_id
        return None, detail
    if any(str(recipe[i] or "").strip() for i in (2, 3, 4)):
        detail["reason"] = "配方含源兽/传说石，尚未实现"
        return None, detail
    try:
        codes = template_codes(list(recipe), TEMPLATE_ID, src["gift_names"], True)
    except (PanelError, IndexError, KeyError, TypeError, ValueError) as exc:
        detail["reason"] = "养成模板 2 的配方无法解析：%s" % exc
        return None, detail

    # 1. 等级项 = int(等级 × (BasicZhanDouLi + 3 × 天赋和) / 200)
    basic = _lookup(tables.get("basic"), race)
    if basic is None:
        detail["reason"] = "图鉴没有 raceId %s 的 BasicZhanDouLi（基础战斗力）" % race_id
        return None, detail
    attack, basis = _attack_type(src, pet, race)
    detail["attack"], detail["attack_basis"] = ATTACK_GIFTS.get(attack), basis
    if attack is None:
        detail["reason"] = "无法判断 raceId %s 的攻击类型" % race_id
        return None, detail
    gifts = codes.get("gifts") or {}
    gift_sum = sum(int(gifts.get(name) or 0) for name in FIXED_GIFTS + (ATTACK_GIFTS[attack],))
    detail["parts"]["level"] = int(codes["level"] * (basic + 3 * gift_sum) / 200)

    # 2. 星神：等级一律按图鉴 stargodSlotMaxLevel（0 或缺失取 6），另加万变星神（配方第 6 列）
    slot_level = _int(pet.get("stargodSlotMaxLevel") if isinstance(pet, dict) else None) or DEFAULT_STARGOD_LEVEL
    star_gods = [item.strip() for item in str(codes.get("stargod") or "").split("#") if item.strip()]
    wildcard = str(recipe[6] or "").strip() if len(recipe) > 6 else ""
    if wildcard:
        star_gods.append(wildcard)
    stargod_total = 0
    for item in star_gods:
        define = _int(item.split(":")[0])
        power = _lookup(_lookup(tables.get("stargod"), define), slot_level)
        if power is None:
            detail["reason"] = "星神 %s 在表里没有 %s 级战斗力（raceId %s）" % (
                item.split(":")[0], slot_level, race_id)
            return None, detail
        stargod_total += power
    detail["parts"]["stargod"] = stargod_total

    # 3. 元魂：第一段一律取最高级；第二段两个数都非 0 时再加头部战斗力
    badge_total = 0
    for slot in str(codes.get("badge") or "").split("|"):
        slot = slot.strip()
        if not slot:
            continue
        segments = slot.split("#")
        define = _int(segments[0].split(":")[0])
        levels = _lookup(tables.get("badge"), define)
        power = levels[max(levels)] if isinstance(levels, dict) and levels else None
        if power is None:
            detail["reason"] = "元魂 %s 在表里没有等级战斗力（raceId %s）" % (define, race_id)
            return None, detail
        badge_total += power
        if len(segments) > 1:
            pairs = [_int(part) for part in segments[1].split(":")]
            head_id = pairs[0] if pairs else None
            activated = pairs[1] if len(pairs) > 1 else None
            if head_id and activated:
                head = _lookup(tables.get("badge_head"), head_id)
                if head is None:
                    detail["reason"] = "元魂 %s 在表里没有头部战斗力（raceId %s）" % (head_id, race_id)
                    return None, detail
                badge_total += head
    detail["parts"]["badge"] = badge_total

    # 4. 星轮：点亮加各星位战斗力，全盘闪耀数 ≥3 再加 150
    astrolabe = getattr(src["cfg"], "astrolabe", None)
    if not isinstance(astrolabe, dict) and isinstance(src["cfg"], dict):
        astrolabe = src["cfg"].get("astrolabe")
    if not isinstance(astrolabe, dict):
        detail["reason"] = "养成配置里没有星轮表（cfg.astrolabe）"
        return None, detail
    astro_total, twinkle = 0, 0
    for group in str(codes.get("astrolabe") or "").split("#"):
        for item in group.split("|"):
            item = item.strip()
            if not item:
                continue
            numbers = [_int(part) for part in item.split(":")]
            if not numbers or numbers[0] is None:
                continue
            if len(numbers) > 1 and numbers[1]:
                astro_total += (_lookup(astrolabe, numbers[0]) or {}).get("battle_power") or 0
            if len(numbers) > 2 and numbers[2]:
                twinkle += numbers[2]
    if twinkle >= ASTROLABE_TWINKLE_NEED:
        astro_total += ASTROLABE_TWINKLE_BONUS
    detail["parts"]["astrolabe"] = astro_total

    # 5. 源兽神觉：头段「源兽#星级方案#阶级方案」，两套方案各取等级最高那一项
    sacred = str(codes.get("sacred") or "").strip()
    sacred_total = 0
    if sacred:
        head = sacred.split("|")[0]
        segments = head.split("#")
        if len(segments) < 3:
            detail["reason"] = "源兽神觉编码无法识别：%s" % head
            return None, detail
        star_power = _plan_power(_lookup(tables.get("star_plans"), segments[1]), 2)
        stage_power = _plan_power(_lookup(tables.get("stage_plans"), segments[2]), 3)
        if star_power is None or stage_power is None:
            detail["reason"] = "源兽神觉方案 %s 在表里查不到（raceId %s）" % (head, race_id)
            return None, detail
        sacred_total = star_power + stage_power
    detail["parts"]["sacred"] = sacred_total

    detail["reason"] = None
    return sum(detail["parts"][key] for key in PART_KEYS), detail


def dictionary_power_max(src, race_id):
    """单个种族 → （极限战斗力或 None, 明细）；同一种族在同一个 `src` 里只算一次。"""
    if not isinstance(src, dict):
        return None, _detail("来源字典无效，无法计算图鉴极限战斗力")
    cache = src.get("_power_max_cache")
    if not isinstance(cache, dict):
        cache = {}
        src["_power_max_cache"] = cache
    key = str(race_id)
    if key in cache:
        return cache[key]
    value, detail = _compute(src, race_id)
    cache[key] = (value, detail)
    return value, detail


def zdl_proxy(unit, zdl=None):
    """单位上的单宠当前战力 `zdl` → 正整数；非法/非正/布尔一律 None（绝不臆造）。

    取值顺序（三级兜底的第 3 级，Wave 3 §1.6）：显式参数 `zdl` → 单位顶层 `zdl` → 单位 `raw.zdl`
    （抓包 `cl[]` 记录挂在原始记录下）。只接受能转成正整数的值：`None` / `0` / 负数 / `-1` /
    非数字字符串 / 布尔都不算数，交由调用方保持 `None`。
    """
    candidates = [zdl]
    if isinstance(unit, dict):
        candidates.append(unit.get(ZDL_FIELD))
        raw = unit.get("raw")
        if isinstance(raw, dict):
            candidates.append(raw.get(ZDL_FIELD))
    for candidate in candidates:
        value = _int(candidate)
        if value is not None and value > 0:
            return value
    return None


def _zdl_detail(zdl):
    """`zdl` 代理的明细骨架：与图鉴口径的 `_detail` 同结构，`parts` 全 0、代理值单列在 `proxy`。

    保持 `template` / `parts` / `reason` 三个键不缺席，方便调用方统一读取；
    代理值单独放在 `proxy`，不混进图鉴分项（`parts` 各键都为 0，一眼就能看出不是图鉴算出来的）。
    """
    detail = _detail()
    detail["proxy"] = int(zdl)
    detail["note"] = ZDL_NOTE
    return detail


def fill_power_max(src, units):
    """给缺 `power_max` 的单位补值 → {uid: 明细}（三级优先级，绝不覆盖更高优先级来源）。

    1. 显式 `xzdl` / `power_max`（实采或输入配置）→ 原样保留，本函数不碰；
    2. 图鉴模板 2（`dictionary_power_max`）→ 与既有逻辑、`power_max_source` 元数据完全一致；
    3. **新增兜底**：仅当 1、2 都拿不到（`None`）且单位上有正整数 `zdl` 时，回填 `power_max = int(zdl)`，
       并在 `power_max_source` 里显式标 `{"kind": "zdl代理", …}`；
    4. 全无时保持 `None`（只写一条 `power_max_source.reason`，不留半截数值）。

    克隆（面板取以撒）与异灵（不参与按战力选人）整只跳过，与既有口径一致。
    官方图鉴表不可用时**也会**走第 3 级兜底：只要单位上有 `zdl`，就不该退回 `None`。
    """
    if not isinstance(src, dict):
        src = {}
    summary = {}
    tables_ok = bool(src.get("power_tables"))
    for unit in units or ():
        if not isinstance(unit, dict):
            continue
        if ((unit.get("relation") or {}).get("kind")) in SKIP_RELATIONS:
            continue
        if _number(unit.get("power_max")):
            continue                                           # 第 1 级：显式来源，原样保留
        detail = None
        value = None
        if tables_ok:
            try:
                value, detail = dictionary_power_max(src, unit.get("race_id"))
            except Exception as exc:                           # noqa: BLE001 - 单只失败不影响整场装配
                value, detail = None, _detail("计算失败：%s: %s" % (type(exc).__name__, exc))
        if value is not None:
            unit["power_max"] = int(value)
            unit["power_max_source"] = {"kind": "图鉴模板2", "parts": dict(detail["parts"])}
        else:
            zdl = zdl_proxy(unit)
            if zdl is None:
                if not tables_ok:
                    # 官方表不可用 + 没有 zdl：与既有口径一致，整只不动（不写 reason，也不臆造 0）
                    continue
                unit["power_max_source"] = {"kind": "图鉴模板2",
                                            "reason": detail.get("reason") if isinstance(detail, dict)
                                            else "计算失败"}
            else:
                detail = _zdl_detail(zdl)
                unit["power_max"] = zdl
                unit["power_max_source"] = {"kind": ZDL_SOURCE_KIND, "proxy": zdl,
                                            "reason": None, "note": ZDL_NOTE}
        uid = unit.get("uid")
        if isinstance(uid, str):
            summary[uid] = detail if isinstance(detail, dict) else _detail()
    return summary
