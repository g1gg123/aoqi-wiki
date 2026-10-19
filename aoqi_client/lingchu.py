"""灵初本体筛选、技能组装、描述清洗与手动名称修正。"""
import html
import json
import os
import re
from collections import defaultdict

from aoqi_client.protocol import legacy_kind_hint, skill_class_name, skill_kind_fields

LINGCHU_PREFIX = "[灵初]"
NOT_FOUND = "未找到"
SKILL_FIELDS = [
    ("norSkillNo", "普通技"),
    ("ultSkillNo", "超杀技"),
    ("ultSuperSkillNo", "超级超杀技"),
    ("heroSkillNo", "英雄技"),
    ("transformSkillNo", "元素技"),
    ("psychicsSkillNo", "通灵技"),
    ("yuanLiSkillNo", "元力技"),
    ("dragonJobSkillNo", "龙职技"),
    ("largeSkillNo", "大招"),
    ("legendSkillNo", "神运技"),
]
# 技能位 → 官方 skillBaseType 的期望值。只对普攻/超杀两个攻击位判「技能位与官方分类矛盾」，
# 其他技能位（英雄技、通灵技…）本来就不是普攻/超杀基类，不据此判冲突。
SLOT_EXPECTED_BASE = {
    "普通技": ("普攻技",),
    "超杀技": ("超杀技", "超必杀技"),
    "超级超杀技": ("超杀技", "超必杀技"),
}
# 技能出口径：人工修正表提供名字/文案时，与官方原始配置分开记，不冒充官方分类
NAME_SOURCE_OFFICIAL = "官方配置"
NAME_SOURCE_MANUAL = "人工修正"


def _empty(v):
    return v is None or str(v).strip() in ("", "0")


def is_lingchu_main(pet):
    """[灵初] 前缀 + 图鉴可见 + 不是皮肤（groupRaceId 为空）。"""
    return (str(pet.get("orgName") or "").startswith(LINGCHU_PREFIX)
            and str(pet.get("canSeeinBook")) == "1"
            and _empty(pet.get("groupRaceId")))


def clean_desc(s):
    """<br> 转换行，去掉其余标签，再反转义 HTML 实体。"""
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(s), flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def split_name(name):
    base = name[len(LINGCHU_PREFIX):] if name.startswith(LINGCHU_PREFIX) else name
    if "·" in base:
        title, spirit = base.split("·", 1)
        return title, spirit
    return "", base


def load_overrides(path):
    """读取名称修正表 {技能ID: {name?, desc?}}；文件不存在时返回空表。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except ValueError as e:
        raise ValueError("名称修正表 %s 格式错误：%s" % (path, e))
    if not isinstance(data, dict):
        raise ValueError("名称修正表 %s 顶层必须是 JSON 对象" % path)
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


_TERM = re.compile(r"\[([^\[\]]+)\]")
_TRAILING_ARG = re.compile(r"^(.*?)(-?\d+(?:\.\d+)?%?)$")


def referenced_terms(text):
    """说明中方括号引用的词条（去重，保持出现顺序）。"""
    seen = []
    for t in _TERM.findall(text or ""):
        t = t.strip()
        if t and t not in seen:
            seen.append(t)
    return seen


def lookup_term(term, entries):
    """技能中的写法 → (基础词条, 参数)。依次尝试：完整名称、「名称·参数」、名称后直接跟数值。

    `lingchu._lookup` 是它的旧名别名（对外公开后仍保留旧名，规格 2026-10-19 第 2 节）。
    """
    if term in entries:
        return term, ""
    if "·" in term:
        base, arg = term.rsplit("·", 1)
        if base in entries:
            return base, arg
    m = _TRAILING_ARG.match(term)
    if m and m.group(1) in entries:
        return m.group(1), m.group(2)
    return None, None


_lookup = lookup_term


def collect_entries(spirits, entries, buffer_names=()):
    """汇总技能引用的词条并递归展开词条说明里再引用的词条。

    返回 (词条表, 警告)。词条表按首次出现排序：先是技能直接引用的，再是展开出的；
    带参数的词条把技能里写的参数代入说明中的 ARG。找不到说明的词条进入警告，不静默丢弃；
    只在状态说明表里出现名称的，标为「只有状态名称」。
    """
    table, missing, queue = {}, {}, []

    def visit(term, referrer, from_skill):
        base, arg = _lookup(term, entries)
        if base is None:
            item = missing.setdefault(term, {"entry": term, "skill_ids": [], "entries": []})
            bucket = item["skill_ids"] if from_skill else item["entries"]
            if referrer not in bucket:
                bucket.append(referrer)
            return
        if term not in table:
            d = entries[base]
            table[term] = {"base": base, "arg": arg, "type": d["type"],
                           "desc": d["desc"].replace("ARG", arg) if arg else d["desc"], "referenced_by": []}
            queue.append(term)
        if referrer != term and referrer not in table[term]["referenced_by"]:
            table[term]["referenced_by"].append(referrer)

    for s in spirits:
        for k in s["skills"]:
            for term in k.get("entries") or []:
                visit(term, k["skill_id"], True)
    while queue:
        term = queue.pop(0)
        for sub in referenced_terms(table[term]["desc"]):
            visit(sub, term, False)

    warnings = []
    for term, item in missing.items():
        known = any(term in n for n in buffer_names)
        item["reason"] = "只有状态名称，没有效果说明" if known else "没有词条说明"
        warnings.append(item)
    return table, warnings


def _skills_of(pet, skills, overrides, skill_class=None, skill_raw=None):
    """图鉴技能位 → 技能条目：保留既有 category/技能ID/原文/人工修正，并追加官方分类与来源。

    - 官方分类走与模拟器同一个入口（`protocol.skill_kind_fields`），六字段原值放 `official`，
      规范化结果放 `kind`/`kind_source`/`attack_range`/`damage_kind`；
    - `raw` 保留技能表里的原始行（含未知属性），`source_tables` 记来源表名；
    - 人工修正的名字/文案与官方原始配置分开记（`name_source`/`desc_source`），
      不得把人工修正冒充官方分类；
    - 官方分类与技能位矛盾时两者都保留，另记 `slot_conflict` 与说明，**不交换技能位**。
    """
    out = []
    for field, category in SKILL_FIELDS:
        value = pet.get(field)
        if _empty(value):
            continue
        sid = str(value).strip()
        found = skills.get(sid)
        fields = skill_kind_fields(sid, skill_class, legacy_kind_hint(sid))
        item = {
            "category": category,
            "field": field,
            "skill_id": sid,
            "name": (found.get("name") or NOT_FOUND) if found else NOT_FOUND,
            "desc": clean_desc(found.get("desc")) if found else "",
            "overridden": False,
            "name_source": NAME_SOURCE_OFFICIAL if found else "未找到",
            "desc_source": NAME_SOURCE_OFFICIAL if found else "未找到",
        }
        fix = overrides.get(sid)
        if fix:
            if "name" in fix:
                item["name"] = fix["name"]
                item["name_source"] = NAME_SOURCE_MANUAL
            if "desc" in fix:
                item["desc"] = fix["desc"]
                item["desc_source"] = NAME_SOURCE_MANUAL
            item["overridden"] = True
        item["entries"] = referenced_terms(item["desc"])
        # 官方分类与逐项来源（新列；旧键与旧表单不变）
        item.update({
            "official": fields.get("skill_class"),
            "official_source": fields.get("skill_class_source"),
            "official_class": skill_class_name(fields.get("skill_class")),
            "kind": fields.get("kind_hint"),
            "kind_source": fields.get("kind_source"),
            "kind_conflict": fields.get("kind_conflict", False),
            "legacy_kind": fields.get("legacy_kind"),
            "attack_range": fields.get("attack_range"),
            "attack_range_source": fields.get("attack_range_source"),
            "damage_kind": fields.get("damage_kind"),
            "damage_kind_source": fields.get("damage_kind_source"),
            "class_diagnostics": list(fields.get("class_diagnostics") or []),
        })
        # 原始字段（含官方表里的未知属性）与规范化字段分开存，便于热更新后比对
        item["raw"] = {"SkillConfigSimple": dict(found) if found else None}
        tables = ["SkillConfigSimple*.MAP"] if found else []
        if fields.get("skill_class") is not None:
            tables.append("SkillDescConfigXML")
            item["raw"]["SkillDescConfigXML"] = dict(
                (skill_raw or {}).get(sid) or {"attributes": dict(fields["skill_class"])})
        item["source_tables"] = tables
        expected = SLOT_EXPECTED_BASE.get(category)
        base = fields.get("skill_base_type")
        conflict = bool(expected and base and base not in expected)
        item["slot_expectation"] = list(expected) if expected else None
        item["slot_conflict"] = conflict
        if conflict:
            item["slot_conflict_note"] = (
                "技能位「%s」期望官方类别 %s，官方表写 %s：两者都保留，不交换技能位、不改写技能号"
                % (category, "/".join(expected), base))
        out.append(item)
    return out


def _race_id(pet):
    try:
        return int(pet.get("raceId"))
    except (TypeError, ValueError):
        raise ValueError("图鉴记录 %s 的 raceId 无效：%r" % (pet.get("orgName"), pet.get("raceId")))


def build_spirits(pets, skills, overrides=None, skill_class=None, skill_raw=None):
    overrides = overrides or {}
    mains = [p for p in pets.values() if is_lingchu_main(p)]
    ids_by_name = defaultdict(list)
    for p in mains:
        ids_by_name[p["orgName"]].append(_race_id(p))
    form_of = {}
    for ids in ids_by_name.values():
        if len(ids) > 1:
            for n, rid in enumerate(sorted(ids), 1):
                form_of[rid] = "同名第%d形态" % n

    spirits = []
    for p in sorted(mains, key=lambda x: -_race_id(x)):
        rid = _race_id(p)
        title, spirit = split_name(p["orgName"])
        spirits.append({
            "race_id": rid,
            "name": p["orgName"],
            "title": title,
            "spirit": spirit,
            "quality": p.get("quality") or "",
            "obtain": p.get("birthPlace") or "",
            "desc": clean_desc(p.get("desc")),
            "form": form_of.get(rid, ""),
            "skills": _skills_of(p, skills, overrides, skill_class, skill_raw),
        })
    return spirits


def missing_skills(spirits):
    return [{"race_id": s["race_id"], "name": s["name"], "field": k["field"], "skill_id": k["skill_id"]}
            for s in spirits for k in s["skills"] if k["name"] == NOT_FOUND]
