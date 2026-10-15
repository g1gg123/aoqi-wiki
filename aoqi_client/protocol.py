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
import xml.etree.ElementTree as ET

# SkillDescConfigXML 的内嵌资源键（与 extract.py 一致）。这里复制常量而不导入 extract，
# 避免 extract ↔ protocol 的循环导入；extract.SKILL_DESC_XML 是同一字面量。
SKILL_DESC_XML = "mmo.battleconfig.data.SkillDescConfigXML__xmlClass"
# SkillEmbedEffectXML：带注释的文本配置，注释里有 `--` 连续短横（XML 注释不允许），
# 出处 docs/research/2026-10-10-技能实现代码调研.md（第 591 行）。本模块不提取它，
# 只把它登记成「有出处的既知坏数据规则」，说明这两处不合法 XML 属于它而不是 SkillDescConfigXML。
SKILL_EMBED_XML = "mmo.battleconfig.data.SkillEmbedEffectXML__xmlClass"

# 官方 skillBaseType → 引擎技能类别。只映射能确定是攻击骨架的两类；
# 「召唤技」「恢复技」不冒充普攻/超杀（规格 D1）。
OFFICIAL_SKILL_KINDS = {"普攻技": "normal", "超杀技": "ultimate", "超必杀技": "ultimate"}
# 官方 skillType → 规范化伤害类别；「超攻」「召唤」等不认定物理或魔法（规格 A1）
OFFICIAL_DAMAGE_KINDS = {"物攻": "physical", "魔攻": "magic",
                         "超物攻": "physical", "超魔攻": "magic"}
# 规范化枚举的中文名（报告与界面共用）
KIND_NAMES = {"normal": "普攻", "ultimate": "超杀", None: "未确定"}
DAMAGE_KIND_NAMES = {"physical": "物理", "magic": "魔法", None: "未知"}
# 官方分类里明确不是普攻/超杀基类的取值（召唤技、恢复技等），用于诊断而不是硬塞类别
NON_ATTACK_BASE_TYPES = ("召唤技", "恢复技")
# 客户端旧口径：技能号首位 1 = 普攻、2 = 超杀（待验证的启发式）
HEURISTIC_SKILL_KINDS = {"1": "normal", "2": "ultimate"}
SKILL_BASE_TYPES = ("普攻技", "超杀技", "超必杀技", "召唤技")
SKILL_TYPES = ("物攻", "魔攻", "超物攻", "超魔攻", "超攻", "召唤")
ATTACK_TYPES = ("近身", "远程")
FT_TYPES = ("伤害", "恢复", "治疗", "召唤", "BuffOnly")
# 官方 SkillExecuteXML 的 type：1 正常执行、2 技能受限（不能发出）
EXECUTE_TYPES = {1: "正常执行", 2: "技能受限（不能发出）"}
# 状态显示串的显示类型（BattleUtil.handleOneBuff）：0 清除、1 出现
DISPLAY_TYPES = {0: "清除", 1: "出现"}
# 已登记的坏数据修复规则：表名 → [(规则名, 说明, 出处)]。没有登记的坏 XML 一律报解析失败。
KNOWN_XML_REPAIRS = {
    SKILL_EMBED_XML: (
        ("strip_xml_comments", "去掉 XML 注释（注释里有 `--` 连续短横，标准解析器会拒绝）",
         "docs/research/2026-10-10-技能实现代码调研.md：注释里有 ----- 连续短横（XML 注释不允许 --）"),
    ),
}
SKILL_DESC_TABLE_NAME = "SkillDescConfigXML"
_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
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


def parse_segments(text):
    """客户端逗号分隔段转整数列表。

    返回 (段列表, 诊断列表)。空串或 None 返回 ([], [])。
    非整数项在段列表中保留为 None 并生成诊断 note。
    """
    if text is None or text == "":
        return [], []
    if isinstance(text, bool):
        return [None], ["%r 不是逗号分隔的整数列表" % (text,)]
    if isinstance(text, int):
        return [text], []
    if not isinstance(text, str):
        return [None], ["%r 不是逗号分隔的整数列表" % (text,)]
    parts = text.split(",")
    values = []
    notes = []
    for idx, part in enumerate(parts):
        s = part.strip()
        if not s:
            values.append(None)
            notes.append("第 %d 段为空" % (idx + 1))
            continue
        if _SIGNED_INT.match(s):
            values.append(int(s))
        else:
            values.append(None)
            notes.append("第 %d 段 %r 不是整数" % (idx + 1, part))
    return values, notes


def parse_display_buff(text):
    """状态显示串 `显示类型_buffId_…` → {display_type, buff_id, parts, changeset, changeset_note}。

    出处：`BattleUtil.handleOneBuff` 对首项 `split('_')`，[0] 是显示类型（0=清除、1=出现）、
    [1] 是 buffId，[2] 是变化批次号（changeSetId，`SkillNumResult.calcChangeSetIds`）。
    只用于已确认的显示串字段（bd_bfs/ad_bfs 一类），初始 bfs 与普通整数 buff 列表保持自己的格式，
    不要用本函数解析（规格 E）。
    """
    if not isinstance(text, str) or text == "":
        return None
    parts = text.split("_")
    display_type = int(parts[0].strip()) if _UINT.match(parts[0].strip()) else None
    buff_id = None
    if len(parts) >= 2 and _SIGNED_INT.match(parts[1].strip()):
        buff_id = int(parts[1].strip())
    changeset = None
    changeset_note = None
    if len(parts) >= 3:
        p2 = parts[2].strip()
        if _UINT.match(p2):
            changeset = int(p2)
        else:
            changeset_note = "第 3 段 %r 不是非负整数变化批次号" % parts[2]
    else:
        changeset_note = "缺少第 3 段（变化批次号）"
    return {"display_type": display_type, "buff_id": buff_id, "parts": parts,
            "changeset": changeset, "changeset_note": changeset_note,
            "rest": list(parts[2:]), "raw": text, "display_flag": flag_of(display_type),
            "display_type_name": DISPLAY_TYPES.get(display_type, "未知显示类型"),
            "display_type_known": display_type in DISPLAY_TYPES}


def parse_buffer_effect(text):
    """数值效果 `buffId_数值_批次号` → {buff_id, value, changeset, raw}。

    buffId 为 -1 时记 no_source=True；段数不对返回带 error 的字典，不抛异常。
    """
    if not isinstance(text, str) or text == "":
        return None
    parts = text.split("_")
    if len(parts) != 3:
        return {"raw": text, "error": "数值效果段数错误（应为 3 段，实为 %d 段）" % len(parts),
                "buff_id": None, "value": None, "changeset": None, "no_source": False}
    p0, p1, p2 = parts[0].strip(), parts[1].strip(), parts[2].strip()
    buff_id = int(p0) if _SIGNED_INT.match(p0) else None
    value = int(p1) if _SIGNED_INT.match(p1) else None
    changeset = int(p2) if _UINT.match(p2) else None
    problems = []
    if buff_id is None:
        problems.append("buffId %r 不是整数" % parts[0])
    if value is None:
        problems.append("数值 %r 不是整数" % parts[1])
    if changeset is None:
        problems.append("批次号 %r 不是非负整数" % parts[2])
    error = "；".join(problems) if problems else None
    return {"buff_id": buff_id, "value": value, "changeset": changeset,
            "no_source": (buff_id == -1), "raw": text, "error": error}


def display_buff_note(entry):
    """状态显示串的一句话说明（界面与日志共用）：未知显示类型照录，不默默当出现。"""
    if not isinstance(entry, dict):
        return "不是状态显示串"
    name = entry.get("display_type_name") or "未知显示类型"
    if not entry.get("display_type_known"):
        name = "未知显示类型：%r" % (entry.get("raw") or "").split("_")[0]
    buff_id = entry.get("buff_id")
    return "%s（buffId=%s，其余段 %s）" % (name, "未解析" if buff_id is None else buff_id,
                                          entry.get("rest") or "无")


def explain_execute_code(code, table=None):
    """战报 rl[].ses（服务器技能执行返回码）→ 可读解释 + 来源。

    table 是 `SkillExecuteXML` 的快照（{返回码字符串: {name, effect_id, type}}）；没有表时
    仍然保留原码并说明表缺失。合法但未登记的码与非法值都不猜含义（规格 D1）：
    - 非法值：bool、容器、非数字字符串等 → `legal=False`，保留原值；
    - 合法未登记：整数或数字字符串但表里没有 → `known=False`，保留原值。
    """
    out = {"code": code, "name": None, "effect_id": None, "type": None, "type_name": None,
           "legal": None, "known": False, "source": None}
    if isinstance(code, bool) or code is None or isinstance(code, (list, dict, tuple)):
        out["legal"] = False
        out["source"] = "非法值：不是整数或数字字符串，保留原值"
        return out
    if isinstance(code, int):
        key = str(code)
    elif isinstance(code, str):
        key = code.strip()
    else:
        out["legal"] = False
        out["source"] = "非法值：%r 不是整数或数字字符串，保留原值" % (code,)
        return out
    if _SIGNED_INT.match(key) is None:
        out["legal"] = False
        out["source"] = "非法值：%r 不是十进制整数，保留原值" % (code,)
        return out
    out["legal"] = True
    if not isinstance(table, dict):
        out["source"] = "缺少 SkillExecuteXML 小表：只保留原码，不猜含义"
        return out
    row = table.get(key)
    if row is None:
        out["source"] = "SkillExecuteXML 里没有登记该返回码：未知返回码 %s" % key
        return out
    out.update(name=row.get("name"), effect_id=row.get("effect_id"), type=row.get("type"),
               type_name=EXECUTE_TYPES.get(row.get("type")), known=True,
               source="SkillExecuteXML（服务器技能执行返回码表）")
    return out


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


def skill_owner(src, skill_id, existing=None, executor_race=None, config_source=None):
    """技能号 → 图鉴归属（候选 raceId）；是 `skill_ownership` 的兼容入口。

    返回 {skill_id, candidate_race_id, owned, source, note}：来源已明确（existing 给出且有效）
    时不覆盖；候选必须能在图鉴里找到记录，否则 owned 为 False 并给出诊断。
    `existing` 只表示**权威归属**：执行者当前种族不是归属证据，要单独走 `executor_race`。
    """
    dictionary = (src or {}).get("dictionary") or {}
    table = (src or {}).get("skill_class")
    info = skill_ownership(skill_id, table, dictionary, executor_race=executor_race,
                           config_source=config_source, existing=existing)
    note = info.get("note")
    if note is None and info.get("basis"):
        note = "依据：%s" % info["basis"]
    return {"skill_id": skill_id, "candidate_race_id": info["candidate_race_id"],
            "owned": info["owned"], "source": info["source"], "note": note,
            "ambiguous": info["ambiguous"], "executor_race": info["executor_race"]}


def _in_dictionary(src, race_id):
    dictionary = (src or {}).get("dictionary") or {}
    return str(race_id) in dictionary or race_id in dictionary


# 图鉴里可能写技能号的技能位（与 lingchu.SKILL_FIELDS 同源；这里只列字段名，避免反向依赖）
SKILL_SLOT_FIELDS = ("norSkillNo", "ultSkillNo", "ultSuperSkillNo", "heroSkillNo",
                     "transformSkillNo", "psychicsSkillNo", "yuanLiSkillNo",
                     "dragonJobSkillNo", "largeSkillNo", "legendSkillNo")
# 自走棋的 `% 10000` 是另一上下文：项目没有自走棋入口，也没有可验证的类别判断
AUTO_CHESS_NOTE = ("自走棋（% 10000 分支）未接入/不适用：项目没有自走棋入口，"
                   "报告里的 getOrigSkillId 属推断，普通战斗换算不改成猜测分支")


def dictionary_skill_index(dictionary, fields=None):
    """一次遍历图鉴 → {技能号字符串: [{"race_id", "field"}, …]}。

    同一技能号可能被多只精灵、多个技能位共用：索引里**全部保留**并按 (raceId, field) 排序，
    这样归属判断不依赖字典的遍历顺序，也不会「任选一个主人」。
    """
    index = {}
    for race_key, pet in (dictionary or {}).items():
        if not isinstance(pet, dict):
            continue
        race_id = _int_or_none(pet.get("raceId", race_key))
        for field in (fields or SKILL_SLOT_FIELDS):
            raw = pet.get(field)
            if raw in (None, "", 0, "0"):
                continue
            found = set()
            for part in str(raw).split(","):
                parsed = _int_or_none(part.strip())
                if parsed is not None:
                    found.add(str(parsed))
            whole = _int_or_none(raw)
            if whole is not None:
                found.add(str(whole))
            for key in found:
                index.setdefault(key, []).append({"race_id": race_id, "field": field})
    for key, items in index.items():
        index[key] = sorted(items, key=lambda item: (item["race_id"] is None, item["race_id"] or 0,
                                                     item["field"]))
    return index


def dictionary_skill_races(dictionary, skill_id, fields=None, index=None):
    """图鉴里哪个 raceId 的哪个技能位写了这个技能号 → 有序列表 [{race_id, field}]。"""
    if index is None:
        index = dictionary_skill_index(dictionary, fields)
    return list(index.get(str(skill_id)) or [])


def skill_ownership(skill_id, table=None, dictionary=None, executor_race=None,
                    config_source=None, existing=None, slot_fields=None, associations=None):
    """技能号归属：明确区分**执行单位种族**与**技能归属候选**（规格 B）。

    - `executor_race` 只是「哪个单位执行了此技能」，**不构成归属证据**；单独记录，绝不当作
      `existing` 传给内部换算（变身、克隆、借用技能时执行者当前种族与技能来源无关）。
    - 已知归属只来自三处：调用方给出的权威来源（`existing`）、明确配置来源（`config_source`）、
      或图鉴里该技能号的技能位关联（`associations`）。
    - 同一技能号有多个图鉴关联时 `ambiguous=True`，`candidate_race_id` 留空，不按遍历顺序任选主人。
    - 都没有时退回「技能号换算 + 图鉴存在校验」的候选，`owned` 只表示候选在图鉴里有记录，
      **不证明技能可用或触发条件**。
    """
    out = {"skill_id": skill_id, "candidate_race_id": None, "candidates": [], "owned": False,
           "source": None, "basis": None, "executor_race": _int_or_none(executor_race),
           "executor_is_ownership_evidence": False, "associations": [],
           "ambiguous": False, "legal_id": False,
           "context": "normal", "context_note": AUTO_CHESS_NOTE, "note": None}
    candidate = skill_race_candidate(skill_id)
    if candidate is None:
        out["note"] = "技能号 %r 不是合法正整数编号，无法换算归属" % (skill_id,)
        return out
    out["legal_id"] = True
    if associations is None:
        associations = dictionary_skill_races(dictionary, skill_id, slot_fields)
    out["associations"] = list(associations)
    known = _int_or_none(existing)
    if known is not None and known > 0:
        owned = _in_dictionary({"dictionary": dictionary}, known)
        out.update(candidate_race_id=known, candidates=[known], owned=owned,
                   source="既有来源", basis="调用方给出的权威归属",
                   note="已有明确来源，不按技能号换算覆盖")
        if not owned and dictionary:
            out["note"] += "；该 raceId 在图鉴里没有记录"
        return out
    if config_source is not None:
        out.update(source="明确配置来源", basis=str(config_source),
                   note="配置来源提供的归属；仍需图鉴或机制证据支持可用性")
        return out
    races = []
    for item in associations:
        if item["race_id"] is not None and item["race_id"] not in races:
            races.append(item["race_id"])
    if races:
        out["candidates"] = list(races)
        out["source"] = "图鉴技能位关联"
        out["basis"] = "、".join("raceId %s 的 %s" % (r["race_id"], r["field"]) for r in associations)
        if len(races) == 1:
            out["candidate_race_id"] = races[0]
            out["owned"] = True
        else:
            out["ambiguous"] = True
            out["note"] = "同一技能号有 %d 个图鉴关联（%s），不按遍历顺序任选主人" % (
                len(races), "、".join(str(r) for r in races))
        return out
    out["candidate_race_id"] = candidate
    out["candidates"] = [candidate]
    out["source"] = "技能号换算"
    out["basis"] = "int(str(skillId)[:6]) %% 10000 = %d" % candidate
    if not _in_dictionary({"dictionary": dictionary}, candidate):
        out["note"] = "换算出的 candidate raceId %d 在图鉴里没有记录，不作为归属" % candidate
        out["owned"] = False
        return out
    out["owned"] = True
    return out


def skill_ownership_index(table, dictionary, skill_ids=None, slot_fields=None):
    """技能归属检索索引：技能号、原分类、候选 raceId、是否在图鉴、依据、执行者/借用来源。

    不传 `skill_ids` 时用图鉴各技能位写到的技能号。图鉴关联只遍历一次，按技能号排序，
    结果是可序列化的列表；归属结果只说明「这个编号属于谁」，**不证明技能可用或触发条件**。
    """
    index = dictionary_skill_index(dictionary, slot_fields)
    ids = set()
    if skill_ids is not None:
        for value in skill_ids:
            parsed = _int_or_none(value)
            if parsed is not None:
                ids.add(parsed)
    else:
        for key in index:
            parsed = _int_or_none(key)
            if parsed is not None:
                ids.add(parsed)
    rows = []
    for skill_id in sorted(ids):
        info = skill_classification(skill_id, table, legacy_kind_hint(skill_id))
        own = skill_ownership(skill_id, table, dictionary, slot_fields=slot_fields,
                              associations=index.get(str(skill_id)) or [])
        rows.append({
            "skill_id": skill_id,
            "kind": info["kind"], "kind_source": info["kind_source"],
            "kind_conflict": info["kind_conflict"], "legacy_kind": info["legacy_kind"],
            "skill_class": info["official"], "skill_class_source": info["official_source"],
            "attack_range": info["attack_range"], "damage_kind": info["damage_kind"],
            "candidate_race_id": own["candidate_race_id"], "candidates": own["candidates"],
            "owned": own["owned"], "source": own["source"], "basis": own["basis"],
            "associations": own["associations"], "ambiguous": own["ambiguous"],
            "executor_race": own["executor_race"],
            "executor_is_ownership_evidence": own["executor_is_ownership_evidence"],
            "context": own["context"], "context_note": own["context_note"], "note": own["note"],
        })
    return rows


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
    """SkillDescConfigXML 文本 → {技能号: 六字段}；容错与修复说明见 parse_skill_desc_report。"""
    return parse_skill_desc_report(text)["rows"]


def parse_skill_desc_report(text, table=SKILL_DESC_XML):
    """SkillDescConfigXML 文本 → {rows, raw_rows, diagnostics, repairs, source, duplicate_ids}。

    解析顺序（规格 E2）：
    1. **优先标准 XML 解析**（`ET.fromstring`），天然支持单引号属性、非自闭合标签（`<s …></s>`）
       与未知属性；未知属性原样保留在 `raw_rows[*]["attributes"]` 里；
    2. 标准解析失败时只套用 `KNOWN_XML_REPAIRS` 里**有出处**的规则（目前只有 SkillEmbedEffectXML
       的注释含 `--`），每次修复都记录表名、规则、次数与片段；SkillDescConfigXML **没有**登记
       修复规则，因此它解析失败一律报错，不用全局正则吞错；
    3. 重复 id 有明确规则：保留首次出现的行，重复行计入 `duplicate_ids` 与诊断，不靠覆盖顺序冒充成功。
    """
    diagnostics, repairs = [], []
    source = "标准 XML 解析"
    body = (text or "").lstrip("\ufeff \r\n\t")
    if not body.strip():
        raise SkillDescError("%s 内容为空" % table)
    root = None
    try:
        root = ET.fromstring(body)
    except ET.ParseError as first:
        rules = KNOWN_XML_REPAIRS.get(table) or ()
        if not rules:
            raise SkillDescError("%s 不是有效的 XML：%s（没有登记的修复规则，不用正则吞错）"
                                 % (table, first))
        try:
            for rule, note, origin in rules:
                body, count, sample = _apply_xml_repair(rule, body)
                repairs.append({"table": table, "rule": rule, "count": count, "note": note,
                                "origin": origin, "sample": sample})
                diagnostics.append("%s：按既知坏数据规则 %s 修复 %d 处（%s）"
                                   % (table, rule, count, origin))
                if count:
                    source = "已登记修复规则 + 标准 XML 解析"
                root = ET.fromstring(body)
                break
        except ET.ParseError as second:
            raise SkillDescError("%s 修好后仍不是有效的 XML：%s（原错误：%s）"
                                 % (table, second, first))
    if root is None:
        raise SkillDescError("%s 没有解析出根节点" % table)
    rows, raw_rows, duplicates, seen = _skill_desc_rows(root)
    for key in duplicates:
        diagnostics.append("%s：技能号 %s 有重复行，按「保留首次出现的行」处理，重复行不覆盖"
                           % (table, key))
    if not rows:
        raise SkillDescError("%s 里没有解析出任何技能分类行" % table)
    return {"rows": rows, "raw_rows": raw_rows, "diagnostics": diagnostics, "repairs": repairs,
            "source": source, "duplicate_ids": duplicates, "table": table,
            "count": len(rows), "row_count": seen}


def _skill_desc_rows(root):
    """标准解析出的根节点 → (规范化六字段, 原始属性, 重复 id 列表, 出现的有效行数)。"""
    rows, raw_rows, duplicates, seen = {}, {}, [], 0
    for node in root.iter():
        if node.tag != "s":
            continue
        attrs = {k: v for k, v in node.attrib.items()}
        raw_id = (attrs.get("id") or "").strip()
        if not _UINT.match(raw_id):
            continue
        seen += 1
        key = str(int(raw_id))
        if key in rows:
            duplicates.append(key)
            continue
        boss_raw = attrs.get("bossSkill")
        rows[key] = {
            "id": int(key),
            "attackType": attrs.get("attackType"),
            "bossSkill": int(boss_raw) if boss_raw is not None and _UINT.match(boss_raw.strip())
            else None,
            "ft": attrs.get("ft"),
            "skillBaseType": attrs.get("skillBaseType"),
            "skillType": attrs.get("skillType"),
        }
        raw_rows[key] = {"attributes": attrs,
                         "unknown_attributes": sorted(set(attrs) - set(rows[key]))}
    return rows, raw_rows, duplicates, seen


def _apply_xml_repair(rule, body):
    """已登记的坏数据修复规则 → (修复后的文本, 次数, 片段)。未知规则名直接报错。"""
    if rule == "strip_xml_comments":
        matches = _XML_COMMENT.findall(body)
        # 片段取第一处真正违规的注释（正文里含 `--`），没有时退回第一处注释
        bad = [m for m in matches if "--" in m[4:-3]]
        sample = (bad or matches or [None])[0]
        return _XML_COMMENT.sub("", body), len(matches), (sample[:120] if sample else None)
    raise SkillDescError("未知的 XML 修复规则：%s" % rule)


def classify_skill(table, skill_id):
    """官方分类查询：找不到返回 None（缺表时调用方回退旧启发式）。"""
    if not isinstance(table, dict):
        return None
    row = table.get(str(skill_id))
    return row if isinstance(row, dict) else None


def skill_classification(skill_id, table, legacy_hint=None):
    """官方分类的统一入口 → 规范化元数据（唯一出口，替换散落各处的单字段判断）。

    返回的每一项都带来源或缺失说明，但**不产生倍率、目标数或目标规则**：
    - `kind`：normal / ultimate / None（官方非攻击基类或类别未确定时为 None，不静默降成普攻）；
    - `attack_range`：近身 / 远程（官方 attackType）；
    - `damage_kind`：physical / magic / None（`skillType=超攻`、`召唤` 等不认定物魔）；
    - `official`：官方六字段原值，`official_source` 记表名，缺行时为 None；
    - `class_missing` / `class_unknown` / `class_conflicts` / `class_diagnostics`：缺失、未知枚举、
      与旧推断的冲突和逐项说明。
    配置缺表、缺行时保持旧输入行为（回退 `legacy_hint`），并把兜底来源写进 `kind_source`。
    """
    official = classify_skill(table, skill_id)
    diagnostics, missing, unknown, conflicts = [], [], [], []
    if official is None:
        if table is None:
            diagnostics.append("缺少 %s 分类表：按旧输入行为处理" % SKILL_DESC_TABLE_NAME)
        else:
            diagnostics.append("%s 里没有技能号 %s 的行：按旧输入行为处理"
                               % (SKILL_DESC_TABLE_NAME, skill_id))
    base = (official or {}).get("skillBaseType")
    skill_type = (official or {}).get("skillType")
    attack_type = (official or {}).get("attackType")
    ft = (official or {}).get("ft")
    boss_skill = (official or {}).get("bossSkill")
    if official is not None:
        if base is None:
            missing.append("skillBaseType")
        if skill_type is None:
            missing.append("skillType")
        if attack_type is None:
            missing.append("attackType")
        if ft is None:
            missing.append("ft")
        if boss_skill is None:
            missing.append("bossSkill")
        for name, value, allowed in (("skillBaseType", base, SKILL_BASE_TYPES),
                                     ("skillType", skill_type, SKILL_TYPES),
                                     ("attackType", attack_type, ATTACK_TYPES),
                                     ("ft", ft, FT_TYPES)):
            if value is not None and value not in allowed:
                unknown.append("%s=%s 不在已知取值 %s 内" % (name, value, list(allowed)))
        for note in missing:
            diagnostics.append("%s 第 %s 行缺少 %s" % (SKILL_DESC_TABLE_NAME, skill_id, note))
        for note in unknown:
            diagnostics.append("%s 第 %s 行：%s" % (SKILL_DESC_TABLE_NAME, skill_id, note))
    kind, kind_source, kind_conflict = resolve_skill_kind(skill_id, official, legacy_hint)
    if kind_conflict:
        conflicts.append("技能号首位启发式推断 %s，官方 skillBaseType=%s 采用 %s"
                         % (KIND_NAMES.get(legacy_hint), base, KIND_NAMES.get(kind)))
        diagnostics.append(conflicts[-1])
    damage_kind = OFFICIAL_DAMAGE_KINDS.get(skill_type) if skill_type is not None else None
    if skill_type is None:
        damage_source = "官方分类里没有该技能，未认定物理或魔法" if official is None \
            else "官方分类行缺少 skillType，未认定物理或魔法"
    elif damage_kind is None:
        damage_source = "官方 skillType=%s 不能认定物理或魔法" % skill_type
    else:
        damage_source = "官方 skillType=%s" % skill_type
    if attack_type is None:
        range_source = "官方分类里没有该技能，未认定近身或远程" if official is None \
            else "官方分类行缺少 attackType，未认定近身或远程"
    else:
        range_source = "官方 attackType=%s" % attack_type
    return {
        "skill_id": skill_id,
        "official": official,
        "official_source": SKILL_DESC_TABLE_NAME if official is not None else None,
        "table_present": table is not None,
        "kind": kind, "kind_source": kind_source, "kind_conflict": kind_conflict,
        "legacy_kind": legacy_hint,
        "attack_range": attack_type, "attack_range_source": range_source,
        "damage_kind": damage_kind, "damage_kind_source": damage_source,
        "ft": ft, "boss_skill": boss_skill, "skill_base_type": base, "skill_type": skill_type,
        "class_missing": missing, "class_unknown": unknown, "class_conflicts": conflicts,
        "class_diagnostics": diagnostics,
    }


def resolve_skill_kind(skill_id, official, legacy_hint):
    """技能类别 → (kind, source, conflict)。

    - 官方 skillBaseType 已知能映射普攻/超杀时优先于技能号首位启发式（T09）；
    - 「召唤技」「恢复技」等不冒充普攻/超杀：kind 为 None，legacy_hint 也不再兜底；
    - 缺表或表里没有该技能时沿用旧启发式，来源标为旧数据推断；
    - 官方表里有这一行但缺 skillBaseType 时算「缺字段」，同样回退旧启发式并写清原因；
    - 返回的 kind 为 None 表示类别未确定（调用方不得套用别人的骨架）。
    """
    base = (official or {}).get("skillBaseType") if isinstance(official, dict) else None
    if official is not None and base is None:
        if legacy_hint is not None:
            return legacy_hint, "技能号首位启发式（官方分类行缺少 skillBaseType）", False
        return None, "官方分类行缺少 skillBaseType，类别未确定", False
    if base is not None:
        official_kind = OFFICIAL_SKILL_KINDS.get(base)
        if official_kind is not None:
            conflict = legacy_hint is not None and legacy_hint != official_kind
            return official_kind, "官方 skillBaseType=%s" % base, conflict
        return None, "官方 skillBaseType=%s（不是普攻/超杀基类）" % base, False
    if legacy_hint is not None:
        return legacy_hint, "技能号首位启发式（官方分类里没有该技能）", False
    return None, "类别未确定", False


def skill_kind_fields(skill_id, skill_class, legacy_hint):
    """技能簿／图鉴技能条目上的分类字段（kind_hint 沿用旧字段名，参数说明来源与冲突）。

    在旧四键（kind_hint / kind_source / kind_conflict / skill_class）之外新增
    attack_range、damage_kind、legacy_kind、skill_class_source 与逐项诊断，
    让常规技能与 skill_book 走同一个分类入口（规格 A2）。
    """
    info = skill_classification(skill_id, skill_class, legacy_hint)
    out = {"kind_hint": info["kind"], "kind_source": info["kind_source"],
           "kind_conflict": info["kind_conflict"], "skill_class": info["official"]}
    out.update({
        "skill_class_source": info["official_source"],
        "legacy_kind": info["legacy_kind"],
        "attack_range": info["attack_range"],
        "attack_range_source": info["attack_range_source"],
        "damage_kind": info["damage_kind"],
        "damage_kind_source": info["damage_kind_source"],
        "skill_base_type": info["skill_base_type"],
        "official_skill_type": info["skill_type"],
        "official_ft": info["ft"],
        "official_boss_skill": info["boss_skill"],
        "class_missing": info["class_missing"],
        "class_unknown": info["class_unknown"],
        "class_diagnostics": info["class_diagnostics"],
    })
    return out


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
