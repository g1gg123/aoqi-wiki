"""灵初本体筛选、技能组装、描述清洗与手动名称修正。"""
import html
import json
import os
import re
from collections import defaultdict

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


def _lookup(term, entries):
    """技能中的写法 → (基础词条, 参数)。依次尝试：完整名称、「名称·参数」、名称后直接跟数值。"""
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


def _skills_of(pet, skills, overrides):
    out = []
    for field, category in SKILL_FIELDS:
        value = pet.get(field)
        if _empty(value):
            continue
        sid = str(value).strip()
        found = skills.get(sid)
        item = {
            "category": category,
            "field": field,
            "skill_id": sid,
            "name": (found.get("name") or NOT_FOUND) if found else NOT_FOUND,
            "desc": clean_desc(found.get("desc")) if found else "",
            "overridden": False,
        }
        fix = overrides.get(sid)
        if fix:
            if "name" in fix:
                item["name"] = fix["name"]
            if "desc" in fix:
                item["desc"] = fix["desc"]
            item["overridden"] = True
        item["entries"] = referenced_terms(item["desc"])
        out.append(item)
    return out


def _race_id(pet):
    try:
        return int(pet.get("raceId"))
    except (TypeError, ValueError):
        raise ValueError("图鉴记录 %s 的 raceId 无效：%r" % (pet.get("orgName"), pet.get("raceId")))


def build_spirits(pets, skills, overrides=None):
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
            "skills": _skills_of(p, skills, overrides),
        })
    return spirits


def missing_skills(spirits):
    return [{"race_id": s["race_id"], "name": s["name"], "field": k["field"], "skill_id": k["skill_id"]}
            for s in spirits for k in s["skills"] if k["name"] == NOT_FOUND]
