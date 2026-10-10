# -*- coding: utf-8 -*-
"""客户端协议口径的共享解析函数（战报字段、状态显示串、技能分类与技能号归属）。

本模块只做「客户端怎么读这个字段」的忠实解析，不推断服务端规则：
- 官方出处见 docs/research/2026-10-10-异灵克隆变身客户端代码调研.md 与
  docs/research/2026-10-10-技能实现代码调研.md（含 Claude 验收更正）；
- 客户端读取路径：`FighterInfo.parseServerResponce`、`SkillNumUnitTransform`、
  `SkillNumUnitTransformAttr`、`BattleUtil.handleOneBuff`、`SkillDefine.getRaceIdBySkillId`。
- 所有函数都是纯函数，不读文件、不联网、不访问 capture/ 与 output/。
"""
import re

# SkillDescConfigXML 的内嵌资源键（与 extract.py 一致）。这里复制常量而不导入 extract，
# 避免 extract ↔ protocol 的循环导入；extract.SKILL_DESC_XML 是同一字面量。
SKILL_DESC_XML = "mmo.battleconfig.data.SkillDescConfigXML__xmlClass"

# 官方 skillBaseType → 引擎技能类别。只映射能确定是攻击骨架的两类；
# 「召唤技」「恢复技」不冒充普攻/超杀（规格 D1）。
OFFICIAL_SKILL_KINDS = {"普攻技": "normal", "超杀技": "ultimate", "超必杀技": "ultimate"}
# 官方分类里明确不是普攻/超杀基类的取值（召唤技、恢复技等），用于诊断而不是硬塞类别
NON_ATTACK_BASE_TYPES = ("召唤技", "恢复技")
# 客户端旧口径：技能号首位 1 = 普攻、2 = 超杀（待验证的启发式）
HEURISTIC_SKILL_KINDS = {"1": "normal", "2": "ultimate"}
SKILL_BASE_TYPES = ("普攻技", "超杀技", "超必杀技", "召唤技")
SKILL_TYPES = ("物攻", "魔攻", "超物攻", "超魔攻", "超攻", "召唤")
ATTACK_TYPES = ("近身", "远程")
FT_TYPES = ("伤害", "恢复", "治疗", "召唤", "BuffOnly")
# 六位技能号取前六位再取模；更长的编号截断后取模（SkillDefine.getRaceIdBySkillId）
SKILL_RACE_DIGITS = 6
SKILL_RACE_MOD = 10000
_UINT = re.compile(r"^[0-9]+$")
_SIGNED_INT = re.compile(r"^[+-]?[0-9]+$")
_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")


class SkillDescError(ValueError):
    """SkillDescConfigXML 缺失或解析失败（不能静默当作官方分类已生效）。"""


def _camel(name):
    return _CAMEL.sub("_", name).lower()


def _has(obj, key):
    """客户端用 hasOwnProperty 判断字段是否存在（缺失与显式 false 必须能区分）。"""
    return isinstance(obj, dict) and key in obj


def parse_int_list(value):
    """客户端 SplitUtil.splitToInt(s, ',') 的忠实翻译。

    返回 (值列表, 诊断列表)：合法空值（None/""）得到 []；非法项不进入列表并给出诊断，
    与客户端「切出来转不成整数就是 NaN」不同，这里宁可少给数也不猜。
    """
    if value is None or value == "":
        return [], []
    if isinstance(value, bool):
        return [], ["%r 不是逗号分隔的整数列表" % value]
    if isinstance(value, int):
        return [value], []
    if not isinstance(value, str):
        return [], ["%r 不是逗号分隔的整数列表" % value]
    values, problems = [], []
    for part in value.split(","):
        part = part.strip()
        if part == "":
            continue
        if not _SIGNED_INT.match(part):
            problems.append("逗号分隔列表中的 %r 不是整数" % part)
            continue
        values.append(int(part))
    return values, problems


def parse_display_buff(text):
    """状态显示串 `显示类型_buffId_…` → {display_type, buff_id, parts}。

    出处：`BattleUtil.handleOneBuff` 对首项 `split('_')`，[0] 是显示类型（0=清除、1=出现）、
    [1] 是 buffId，其余段保留。只用于已确认的显示串字段（bd_bfs/ad_bfs 一类），
    初始 bfs 与普通整数 buff 列表保持自己的格式，不要用本函数解析（规格 E）。
    """
    if not isinstance(text, str) or text == "":
        return None
    parts = text.split("_")
    display_type = int(parts[0].strip()) if _UINT.match(parts[0].strip()) else None
    buff_id = None
    if len(parts) >= 2 and _SIGNED_INT.match(parts[1].strip()):
        buff_id = int(parts[1].strip())
    return {"display_type": display_type, "buff_id": buff_id, "parts": parts,
            "raw": text, "display_flag": flag_of(display_type)}


def flag_of(value, _raw=False):
    """布尔/0/1 标记 → True/False；缺失或无法识别时 None（不用 bool('0') 这类错误转换）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    return None


def flag_field(raw, key):
    """读一个标记字段：返回 (值, 诊断)。字段缺失为 None，显式 false 为 False，显式 0 为 False。"""
    if not _has(raw, key):
        return None, None
    value = raw[key]
    parsed = flag_of(value)
    if parsed is None:
        return None, "字段 %s 的值 %r 不是布尔或 0/1，保留原值但不当作标记" % (key, value)
    return parsed, None


def identity_flags(raw):
    """`ias/ibs/ics/is` 四项身份标记 → (flags, 诊断)。每项缺失为 None，显式 false 为 False。

    客户端命名（`FighterInfo.parseServerResponce`）：
    `ics`→`_bSummoned`、`is`→`_bSummonedCallOut`、`ias`→`_bSelfReplication`、
    `ibs`→`_bSelfReplicationCalledOut`。客户端命名不等于完整机制语义，只作观察记录（规格第 3、4 条）。
    """
    flags, diagnostics = {}, []
    for key in ("ias", "ibs", "ics", "is"):
        value, note = flag_field(raw, key)
        flags[key] = value
        if note:
            diagnostics.append(note)
    return flags, diagnostics


def effective_super_skill(unique_raw, super_raw):
    """t=1 的有效超杀技能号 → (skill_id, 诊断)。

    客户端：`_nUniqueSkillId = splitToInt(cu, ',')[0]`，随后
    `uniqueSkill = uniqueSkillId == 0 ? int(superUniqueSkillId) : int(uniqueSkillId)`。
    所以 `cu` 取第一项，为 0 时回退 `scu`；缺失/非法给诊断，不退回旧原始字符串。
    """
    diagnostics = []
    values, problems = parse_int_list(unique_raw) if unique_raw is not None else ([], [])
    diagnostics += ["cu：%s" % x for x in problems]
    if unique_raw is None:
        diagnostics.append("cu 缺失：有效超杀按 scu 处理")
    # 必须读取原始第一个位置；过滤非法列表项后取第一项会误把第二个技能选中。
    first_raw = unique_raw.split(",")[0].strip() if isinstance(unique_raw, str) else unique_raw
    if first_raw not in (None, "") and _int_or_none(first_raw) is None:
        return None, diagnostics + ["cu 首项非法：有效超杀无法确定，不使用后续项"]
    first = _int_or_none(first_raw)
    if first is not None and first < 0:
        return None, diagnostics + ["cu 首项为负数：有效超杀无法确定"]
    if first is None:
        first = 0
    if first != 0:
        return first, diagnostics
    super_values, problems = parse_int_list(super_raw) if super_raw is not None else ([], [])
    diagnostics += ["scu：%s" % x for x in problems]
    if super_raw is None:
        diagnostics.append("scu 缺失：有效超杀无法确定")
    if super_values:
        return super_values[0], diagnostics
    return None, diagnostics


def change_timing(value):
    """变化记录的 `o`（时机）：1=技能前、2=技能后；缺失或未知返回 None（不能默认技能前）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value in (1, 2) else None


def timing_name(timing):
    return {1: "技能前", 2: "技能后"}.get(timing)


def normalize_transform(raw):
    """t=1（SkillNumUnitTransform）→ 规范化字段 + 诊断。

    客户端把 `or` 与 `of` 都写进 `orgFaceId`（`of` 后写覆盖 `or`），`orgRaceId` 从不赋值，
    所以这里不声称 `or` 是原始 raceId，只保留两项原值与来源（规格 C1）。
    """
    diagnostics = []
    timing = change_timing(raw.get("o"))
    if raw.get("o") is not None and timing is None:
        diagnostics.append("o 的值 %r 不是 1 或 2，时机按「未确认」处理" % (raw.get("o"),))
    origin_face = None
    origin_source = None
    for key in ("or", "of"):
        value = raw.get(key)
        if value in (None, ""):
            continue
        parsed, problems = parse_int_list(value)
        diagnostics += ["%s：%s" % (key, x) for x in problems]
        if parsed and isinstance(parsed[0], int):
            origin_face, origin_source = parsed[0], key
    race_ids, problems = parse_int_list(raw.get("ca"))
    diagnostics += ["ca：%s" % x for x in problems]
    super_skill, skill_diagnostics = effective_super_skill(raw.get("cu"), raw.get("scu"))
    diagnostics += skill_diagnostics
    unique_values, problems = parse_int_list(raw.get("cu")) if raw.get("cu") is not None else ([], [])
    return {
        "t": 1, "timing": timing, "timing_name": timing_name(timing),
        "changeset": raw.get("changeset"),
        "race_id": _int_or_none(raw.get("cr")),
        "face_id": _int_or_none(raw.get("cf")),
        "normal_skill_id": _int_or_none(raw.get("cn")),
        "unique_skill_id": _int_or_none(raw.get("cu").split(",")[0]) if isinstance(raw.get("cu"), str) else _int_or_none(raw.get("cu")),
        "unique_skill_all": unique_values,
        "super_unique_skill_id": _int_or_none(raw.get("scu")),
        "effective_super_skill_id": super_skill,
        "race_type_ids": race_ids,
        "original_face_id": origin_face, "original_face_source": origin_source,
        "original_race_id": None,
        "origin_note": "客户端把 or/of 都写进 orgFaceId，orgRaceId 从不赋值；or 不是原始 raceId",
        "diagnostics": diagnostics,
    }


def normalize_transform_attr(raw):
    """t=6（SkillNumUnitTransformAttr）→ 规范化字段 + 诊断：只改属性组，不动种族/头像/技能。"""
    race_ids, problems = parse_int_list(raw.get("ca"))
    timing = change_timing(raw.get("o"))
    diagnostics = ["ca：%s" % x for x in problems]
    if raw.get("o") is not None and timing is None:
        diagnostics.append("o 的值 %r 不是 1 或 2，时机按「未确认」处理" % (raw.get("o"),))
    return {"t": 6, "timing": timing, "timing_name": timing_name(timing),
            "changeset": raw.get("changeset"), "race_type_ids": race_ids,
            "diagnostics": diagnostics}


def normalize_change(number, changeset):
    """t=3/5（登场事件）→ 规范化字段 + 诊断：引用既有单位，客户端从不新建单位。"""
    timing = change_timing(number.get("o"))
    fighter_id = _int_or_none(number.get("ci"))
    team_id = _int_or_none(number.get("ti"))
    diagnostics = []
    if number.get("ci") is None:
        diagnostics.append("登场事件缺少 ci（被引用单位），无法定位单位")
    elif fighter_id is None:
        diagnostics.append("登场事件的 ci=%r 不是整数" % (number.get("ci"),))
    if number.get("o") is not None and timing is None:
        diagnostics.append("o 的值 %r 不是 1 或 2，时机按「未确认」处理" % (number.get("o"),))
    return {"t": number.get("t"), "timing": timing, "timing_name": timing_name(timing),
            "changeset": changeset, "fighter_id": fighter_id, "team_id": team_id,
            "player_name": number.get("pn"), "diagnostics": diagnostics}


def normalize_change_record(number):
    """一条变化记录 → normalized（在 kind/raw/path 之外新增；未知 t 保持 unknown）。"""
    kind = change_kind(number.get("t"))
    if kind == "transform":
        normalized = normalize_transform(number)
    elif kind == "transform_attr":
        normalized = normalize_transform_attr(number)
    elif kind in ("summon", "self_replication"):
        normalized = normalize_change(number, number.get("changeset"))
    else:
        timing = change_timing(number.get("o"))
        normalized = {"t": number.get("t"), "timing": timing, "timing_name": timing_name(timing),
                      "changeset": number.get("changeset"), "diagnostics": []}
    normalized["kind"] = kind
    return normalized


CHANGE_KINDS = {1: "transform", 2: "value_update", 3: "summon", 4: "buff_state_change",
                5: "self_replication", 6: "transform_attr", 100: "buff_adding",
                101: "buff_layers_change"}


def change_kind(t):
    """官方 SkillNumUnitType 常量 → 名称；未知值保持 unknown。"""
    return CHANGE_KINDS.get(t, "unknown") if not isinstance(t, bool) else "unknown"


def _int_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if _SIGNED_INT.match(text):
            return int(text)
    return None


def skill_race_candidate(skill_id):
    """普通技能的 raceId 归属候选：`int(str(skill_id)[:6]) % 10000`。

    出处：`SkillDefine.getRaceIdBySkillId`（字节码 `substr(0,6)` 后 `% 10000`）。
    只接受合法正整数编号：bool、浮点、含非数字的字符串一律返回 None（规格 D2）。
    七位编号先截断再取模（1075809 → 7580），不是整串取模（那样会得到 5809）。
    """
    if isinstance(skill_id, bool):
        return None
    if isinstance(skill_id, int):
        if skill_id <= 0:
            return None
        text = str(skill_id)
    elif isinstance(skill_id, str):
        text = skill_id.strip()
        if not _UINT.match(text):
            return None
        if int(text) <= 0:
            return None
    else:
        return None
    return int(text[:SKILL_RACE_DIGITS]) % SKILL_RACE_MOD


def skill_owner(src, skill_id, existing=None):
    """技能号 → 图鉴归属（候选 raceId）。

    返回 {skill_id, candidate_race_id, owned, source, note}：来源已明确（existing 给出且有效）
    时不覆盖；候选必须能在图鉴里找到记录，否则 owned 为 False 并给出诊断（规格 D2）。
    """
    out = {"skill_id": skill_id, "candidate_race_id": None, "owned": False,
           "source": None, "note": None}
    current = _int_or_none(existing)
    if current is not None and current <= 0:
        current = None
    if current is not None:
        out.update(candidate_race_id=current, source="既有来源", note="已有明确来源，不按技能号换算覆盖")
        out["owned"] = _in_dictionary(src, current)
        return out
    candidate = skill_race_candidate(skill_id)
    if candidate is None:
        out["note"] = "技能号 %r 不是合法正整数编号，无法换算归属" % (skill_id,)
        return out
    out["candidate_race_id"] = candidate
    out["source"] = "技能号换算"
    if not _in_dictionary(src, candidate):
        out["note"] = "换算出的 candidate raceId %d 在图鉴里没有记录，不作为归属" % candidate
        return out
    out["owned"] = True
    return out


def _in_dictionary(src, race_id):
    dictionary = (src or {}).get("dictionary") or {}
    return str(race_id) in dictionary or race_id in dictionary


def extract_skill_desc(swf_bytes):
    """battleconfig 内嵌 `SkillDescConfigXML` → {技能号: 六个字段}。

    官方字段：id、attackType、bossSkill、ft、skillBaseType、skillType（技能分类，不是文案）。
    表缺失或一条都解析不出时抛 SkillDescError，不静默当作官方分类已生效。
    """
    from aoqi_client.swf import binary_blobs
    blob = binary_blobs(swf_bytes).get(SKILL_DESC_XML)
    if blob is None:
        raise SkillDescError("资源中没有内嵌配置 %s" % SKILL_DESC_XML)
    return parse_skill_desc_xml(blob.decode("utf-8", "replace"))


def parse_skill_desc_xml(text):
    """SkillDescConfigXML 文本 → {技能号: 六字段}；用正则读行，避开两处已知的不合法 XML。"""
    rows = {}
    for match in re.finditer(r"<s\b[^>]*/>", text or ""):
        row = match.group(0)
        attrs = dict(re.findall(r'([A-Za-z_][\w]*)\s*=\s*"([^"]*)"', row))
        raw_id = attrs.get("id")
        if raw_id is None or not _UINT.match(raw_id.strip()):
            continue
        boss_raw = attrs.get("bossSkill")
        rows[raw_id.strip()] = {
            "id": int(raw_id.strip()),
            "attackType": attrs.get("attackType"),
            "bossSkill": int(boss_raw) if boss_raw is not None and _UINT.match(boss_raw.strip()) else None,
            "ft": attrs.get("ft"),
            "skillBaseType": attrs.get("skillBaseType"),
            "skillType": attrs.get("skillType"),
        }
    if not rows:
        raise SkillDescError("SkillDescConfigXML 里没有解析出任何技能分类行")
    return rows


def classify_skill(table, skill_id):
    """官方分类查询：找不到返回 None（缺表时调用方回退旧启发式）。"""
    if not isinstance(table, dict):
        return None
    row = table.get(str(skill_id))
    return row if isinstance(row, dict) else None


def resolve_skill_kind(skill_id, official, legacy_hint):
    """技能类别 → (kind, source, conflict)。

    - 官方 skillBaseType 已知能映射普攻/超杀时优先于技能号首位启发式（T09）；
    - 「召唤技」「恢复技」等不冒充普攻/超杀：kind 为 None，legacy_hint 也不再兜底；
    - 缺表或表里没有该技能时沿用旧启发式，来源标为旧数据推断；
    - 返回的 kind 为 None 表示类别未确定（调用方不得套用别人的骨架）。
    """
    base = (official or {}).get("skillBaseType")
    official_kind = OFFICIAL_SKILL_KINDS.get(base)
    if official_kind is not None:
        conflict = legacy_hint is not None and legacy_hint != official_kind
        return official_kind, "官方 skillBaseType=%s" % base, conflict
    if base is not None:
        return None, "官方 skillBaseType=%s（不是普攻/超杀基类）" % base, False
    if legacy_hint is not None:
        return legacy_hint, "技能号首位启发式（官方分类里没有该技能）", False
    return None, "类别未确定", False


def skill_kind_fields(skill_id, skill_class, legacy_hint):
    """技能簿条目上的类别字段（kind_hint 沿用旧字段名，参数说明来源与冲突）。"""
    official = classify_skill(skill_class, skill_id)
    kind, source, conflict = resolve_skill_kind(skill_id, official, legacy_hint)
    return {"kind_hint": kind, "kind_source": source, "kind_conflict": conflict,
            "skill_class": official}


def legacy_kind_hint(skill_id):
    """旧口径：技能号十进制字符串首位 1→普攻、2→超杀，其余 None（待验证的启发式）。"""
    text = str(skill_id)
    return HEURISTIC_SKILL_KINDS.get(text[0]) if text else None


def skill_class_name(skill_class):
    """分类摘要（用于报告与诊断）：`普攻技/远程/超物攻/伤害`。"""
    if not isinstance(skill_class, dict):
        return None
    parts = [skill_class.get("skillBaseType"), skill_class.get("attackType"),
             skill_class.get("skillType"), skill_class.get("ft")]
    parts = [str(x) for x in parts if x not in (None, "")]
    return "/".join(parts) if parts else None
