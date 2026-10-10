"""把调研用到的官方配置证据一次性抽出来，写到 .survey/证据.md（只读缓存，不改项目）。

用法：
    PYTHONUTF8=1 python .survey/evidence.py

输入：C:/Users/86198/Desktop/alx/aoqi-wiki/cache/play/（只读；play/ 是重复副本，忽略）
输出：.survey/证据.md（每条都带 SWF 文件名 + 类名/内嵌数据名，便于报告引用）

依赖 .survey/inventory.py（latest_files）与 .survey/probe_raw.py（load_props 等）。
"""
import collections
import json
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcFile  # noqa: E402
from aoqi_client.avm import AvmError, Call, Ref, evaluate_cinit  # noqa: E402
from aoqi_client.extract import create_param_names, extract_pets  # noqa: E402
from aoqi_client.swf import abc_blocks, binary_blobs  # noqa: E402

CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "证据.md")
BATTLECONFIG = "battleconfig/battleconfig"
INTERFACES = "library/interfaces"
FORMATION = "formation/formationservice"
CONFIGURE = "configureformation/configureformation"

_FILES = {}


def rel_path(key):
    from inventory import latest_files
    files = latest_files(CACHE)
    if key in files:
        return files[key][0]
    for name, (path, _ver) in files.items():
        if name.endswith("/" + key):
            return path
    raise SystemExit("没有这个资源键：%s" % key)


def read(key):
    if key not in _FILES:
        path = rel_path(key)
        with open(path, "rb") as stream:
            _FILES[key] = (path, stream.read())
    return _FILES[key]


def file_name(key):
    return os.path.basename(read(key)[0])


def xml_rows(key, blob, symbol=None):
    """内嵌 XML 的全部 <s> 行（Element 列表）。symbol 缺省为 mmo.battleconfig.data.<blob>__xmlClass。"""
    data = read(key)[1]
    symbol = symbol or "mmo.battleconfig.data.%s__xmlClass" % blob
    raw = binary_blobs(data)[symbol].decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
    return list(ET.fromstring(raw).iter("s"))


def xml_node(key, blob, tag):
    data = read(key)[1]
    symbol = "mmo.battleconfig.data.%s__xmlClass" % blob
    raw = binary_blobs(data)[symbol].decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
    return ET.fromstring(raw).find(tag)


def plain(value, depth=0):
    if isinstance(value, Call):
        return {"__call__": value.name, "args": [plain(a, depth + 1) for a in value.args]}
    if isinstance(value, Ref):
        return "__ref__:%s" % value.name
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v, depth + 1) for v in value]
    return value


def load_props(key, cls_name):
    """类常量（cinit 可求值）；找不到或求值失败时返回 {"__error__": ...}。"""
    data = read(key)[1]
    for block in abc_blocks(data):
        try:
            abc = AbcFile(block)
        except Exception:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            try:
                return plain(evaluate_cinit(abc, cl["cinit"]))
            except AvmError as exc:
                return {"__error__": str(exc)}
    return {"__error__": "没有找到类 %s" % cls_name}


_PARAMS = None


def ctor_params(cls_name):
    """类参数.json 里登记的构造参数名（.survey/class_params.py 生成）。"""
    global _PARAMS
    if _PARAMS is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "类参数.json")
        with open(path, encoding="utf-8") as stream:
            _PARAMS = json.load(stream)
    return (_PARAMS.get(cls_name) or {}).get("构造参数") or []


def rows_of(key, cls_name, field):
    """常量里的构造调用列表 → 按构造参数名展开的字典列表。"""
    props = load_props(key, cls_name)
    values = props.get(field) if isinstance(props, dict) else None
    row_class, params = None, []
    for item in values or []:
        if isinstance(item, dict) and item.get("__call__"):
            row_class = item["__call__"]
            params = ctor_params(row_class)
            break
    out = []
    for item in values or []:
        args = item.get("args") if isinstance(item, dict) else None
        if args is None:
            out.append(item)
        elif params and len(params) == len(args):
            out.append(dict(zip(params, args)))
        else:
            out.append({"参数名数": len(params), "参数数": len(args), "参数": args})
    return row_class, params, out


def dictionary():
    """图鉴全部记录：{raceId: 记录}。"""
    names = create_param_names(read(INTERFACES)[1])
    pets = extract_pets(read("pet/petdictionarydata")[1], names)
    pets.update(extract_pets(read("pet/petdictionarydataupdate")[1], names))
    out = {}
    for rec in pets.values():
        try:
            out[int(rec["raceId"])] = rec
        except (KeyError, TypeError, ValueError):
            continue
    return out


def skill_desc_table():
    """SkillDescConfigXML：{技能号: 属性字典}。"""
    return {x.get("id"): x.attrib for x in xml_rows(BATTLECONFIG, "SkillDescConfigXML")}


def entry_table():
    """EntryConfigXML：{词条名: 属性字典}。"""
    return {(x.get("n") or "").strip(): x.attrib for x in xml_rows(BATTLECONFIG, "EntryConfigXML")}


def buffer_desc_table():
    """BufferDescConfigXML：{buff id: 属性字典}。"""
    return {x.get("id"): x.attrib for x in xml_rows(BATTLECONFIG, "BufferDescConfigXML")}


def _dump(value, limit=6000):
    text = json.dumps(value, ensure_ascii=False, indent=1)
    return text if len(text) <= limit else text[:limit] + "\n…（截断，共 %d 字符）" % len(text)


SECTIONS = []


def section(title, note=None):
    def wrap(fn):
        SECTIONS.append((title, note, fn))
        return fn
    return wrap


# ---------------------------------------------------------------- 阵型加成
@section("阵型加成 10 选 1（FormationAffixAttributeConfig）")
def sec_affix(out):
    cls, params, rows = rows_of(FORMATION, "FormationAffixAttributeConfig", "defines")
    out.append("出处：`%s` → 类常量 `FormationAffixAttributeConfig.defines`"
               % file_name(FORMATION))
    out.append("行类 `%s`，构造参数名（.survey/类参数.json）：%s" % (cls, params))
    out.append("")
    out.append("| id | _name | _desc（原文） |")
    out.append("|---|---|---|")
    for row in rows:
        out.append("| %s | %r | %s |" % (row.get(0), row.get(1), row.get(2)))
    out.append("")
    out.append("原始结构（前 2 行）：")
    out.append("```json")
    out.append(_dump(load_props(FORMATION, "FormationAffixAttributeConfig")["defines"][:2], 1200))
    out.append("```")
    out.append("")
    out.append("反汇编 `FormationAffixAttribute` 构造函数得到的字段顺序（.survey/ctor.py）：")
    out.append("```")
    out.append("_id ← 参数1，_name ← 参数2，_desc ← 参数3")
    out.append("```")


# ------------------------------------------------------- 属性阈值奖励（苏灵）
@section("属性阈值奖励（LingChuSkillSulingConfig / SulingEffectDefine）")
def sec_suling(out):
    cls, params, rows = rows_of(FORMATION, "LingChuSkillSulingConfig", "DEFINES")
    out.append("出处：`%s` → 类常量 `LingChuSkillSulingConfig`" % file_name(FORMATION))
    out.append("行类 `%s`，构造参数名：%s" % (cls, params))
    out.append("")
    if rows and isinstance(rows[0], dict):
        row = rows[0]
        out.append("`SulingEffectDefine.KEYS` = %s" % json.dumps(
            load_props(INTERFACES, "SulingEffectDefine")["KEYS"], ensure_ascii=False))
        out.append("`SulingEffectDefine.CN_KEYS` = %s" % json.dumps(
            load_props(INTERFACES, "SulingEffectDefine")["CN_KEYS"], ensure_ascii=False))
        out.append("")
        out.append("唯一一行的各字段原文：")
        out.append("")
        for key, value in row.items():
            out.append("- `%s` = %s" % (key, json.dumps(value, ensure_ascii=False)))
    out.append("")
    out.append("`RULE_STRS`（6 条，前 5 条为空）：")
    for i, item in enumerate(load_props(FORMATION, "LingChuSkillSulingConfig")["RULE_STRS"]):
        out.append("- [%d] %s" % (i, json.dumps(item, ensure_ascii=False)))
    out.append("")
    out.append("说明：`getDescByValue(key, value)` 的实现是「数 `_threshold[key]` 里 ≤ value 的个数 n，"
               "取 `_effect[key][n-1]`，再把 `#Vn#` 换成 `ceil(calcAttribute(_effectCaculte[key][n-1], value) * 100)`」"
               "（反汇编 `SulingEffectDefine.iinit` 与 `getDescByValue`，见 .survey/ctor.py）；"
               "构造函数按 `构造参数名` 逐个 split('|') 存进 `_threshold`/`_effect`/`_effectCaculte`/`_noTrigger`。")


# ------------------------------------------------------------------ 词条
@section("词条原文与上限（EntryConfigXML）")
def sec_entry(out):
    rows = xml_rows(BATTLECONFIG, "EntryConfigXML")
    table = entry_table()
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.EntryConfigXML__xmlClass`，共 %d 条"
               % (file_name(BATTLECONFIG), len(rows)))
    out.append("（项目已用：`aoqi_client/extract.py` 的 `ENTRY_XML`/`extract_entries`）")
    out.append("")
    out.append("关键条目的原文（t=2 通用、t=1 专属）：")
    out.append("")
    for name in ("伤害提升", "受伤降低", "强化受伤降低", "格挡之力", "免疫之力", "闪避灵力",
                 "强化之力", "抵抗之力", "龙尊觉醒", "灵初被动", "灵初时代", "无视格挡", "暴击乏力"):
        row = table.get(name)
        if row is None:
            out.append("- **%s**：没有" % name)
            continue
        out.append("- **%s**（t=%s）：%s" % (name, row.get("t"), (row.get("d") or "").replace("\n", " ")))
    out.append("")
    out.append("全部 %d 条词条名：" % len(rows))
    out.append("")
    out.append("、".join(sorted(table)))


# -------------------------------------------------------------- 技能类别
@section("技能类别（SkillDescConfigXML）")
def sec_skilldesc(out):
    rows = xml_rows(BATTLECONFIG, "SkillDescConfigXML")
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.SkillDescConfigXML__xmlClass`，共 %d 行"
               % (file_name(BATTLECONFIG), len(rows)))
    out.append("字段：%s" % "、".join(sorted(rows[0].attrib)))
    out.append("")
    for key in ("skillBaseType", "skillType", "attackType", "ft", "bossSkill"):
        counts = collections.Counter(x.get(key) for x in rows)
        out.append("- `%s`：%s" % (key, "、".join("%s×%d" % kv for kv in counts.most_common(12))))
    out.append("")
    out.append("样例（前 3 行）：")
    for x in rows[:3]:
        out.append("- %s" % json.dumps(x.attrib, ensure_ascii=False))
    out.append("")
    table = {x.get("id"): x.attrib for x in rows}
    out.append("与本项目相关的技能号：")
    out.append("")
    for sid in ("107581", "207581", "107580", "207580", "116645", "216645", "306486", "506496", "927580"):
        out.append("- %s → %s" % (sid, json.dumps(table.get(sid), ensure_ascii=False)))
    out.append("")
    pets = dictionary()
    total = miss = 0
    mismatch = []
    for rec in pets.values():
        for field, kind in (("norSkillNo", "普攻技"), ("ultSkillNo", "超杀技"),
                            ("ultSuperSkillNo", "超必杀技")):
            sid = rec.get(field)
            if not sid:
                continue
            total += 1
            row = table.get(str(sid))
            if row is None:
                miss += 1
                continue
            if row["skillBaseType"] != kind:
                mismatch.append((int(rec["raceId"]), field, sid, row["skillBaseType"], kind))
    out.append("覆盖核对：图鉴里 norSkillNo/ultSkillNo/ultSuperSkillNo 共 %d 个技能号，"
               "SkillDescConfigXML 缺 %d 个；类别与字段名默认含义不一致的有 %d 个（前 10）："
               % (total, miss, len(mismatch)))
    for item in mismatch[:10]:
        out.append("- raceId %s 的 %s = %s：表里是「%s」，字段名约定是「%s」" % item)


# ---------------------------------------------------------- 通灵形态 raceId
@section("通灵形态 raceId（PsychicsSkillConfig.psychicsCalledPetRaceId）")
def sec_psychics(out):
    cls, params, rows = rows_of(FORMATION, "PsychicsSkillConfig", "defines")
    out.append("出处：`%s` → 类常量 `PsychicsSkillConfig.defines`，共 %d 行" % (file_name(FORMATION), len(rows)))
    out.append("行类 `%s`，构造参数名：%s" % (cls, params))
    out.append("")
    out.append("前 3 行：")
    for row in rows[:3]:
        out.append("- %s" % json.dumps(row, ensure_ascii=False))
    out.append("")
    out.append("`cls` 分布：%s" % json.dumps(
        collections.Counter(r.get("cls") for r in rows if isinstance(r, dict)).most_common(10),
        ensure_ascii=False))
    out.append("`clsParams` 非空的行：%s" % json.dumps(
        [r for r in rows if isinstance(r, dict) and r.get("clsParams")][:6], ensure_ascii=False))
    out.append("")
    pets = dictionary()
    by_skill = {r["id"]: r for r in rows if isinstance(r, dict) and "id" in r}
    stat = collections.Counter()
    diffs = collections.Counter()
    samples = []
    for rec in pets.values():
        sid = rec.get("psychicsSkillNo")
        if not sid:
            continue
        row = by_skill.get(sid)
        if row is None:
            stat["通灵技不在配置里"] += 1
            continue
        stat["总数"] += 1
        rid = int(rec["raceId"])
        called = row.get("psychicsCalledPetRaceId")
        diffs[called - rid if isinstance(called, int) else "非整数"] += 1
        if called == rid + 1:
            stat["called == raceId + 1"] += 1
        if rid >= 7000 and len(samples) < 24:
            samples.append((rid, called, sid, rec.get("groupRaceId"), rec.get("orgName")))
    out.append("图鉴里带 psychicsSkillNo 的精灵：%s" % json.dumps(stat, ensure_ascii=False))
    out.append("`psychicsCalledPetRaceId − raceId` 分布：%s" % json.dumps(
        diffs.most_common(12), ensure_ascii=False))
    out.append("")
    out.append("灵初时代（raceId ≥ 7000）样例（raceId, psci, 通灵技号, groupRaceId, 名称）：")
    for item in samples:
        out.append("- %s" % json.dumps(item, ensure_ascii=False))


# ------------------------------------------------------- 神话/英雄技结构化
@section("英雄技结构化字段（HeroSkillConfig / HeroSkillDefine）")
def sec_hero(out):
    cls, params, rows = rows_of(FORMATION, "HeroSkillConfig", "defines")
    out.append("出处：`%s` → 类常量 `HeroSkillConfig.defines`，共 %d 行" % (file_name(FORMATION), len(rows)))
    out.append("行类 `%s`，构造参数名：%s" % (cls, params))
    out.append("")
    by_id = {r["id"]: r for r in rows if isinstance(r, dict) and "id" in r}
    for sid in (306486, 307266, 306643):
        out.append("- %s → %s" % (sid, json.dumps(by_id.get(sid), ensure_ascii=False)))
    out.append("")
    for key in ("type", "cls", "preCls", "isShow", "preIncludeSummonPet"):
        counts = collections.Counter(str(r.get(key)) for r in rows if isinstance(r, dict))
        out.append("- `%s` 分布（前 8）：%s" % (key, json.dumps(counts.most_common(8), ensure_ascii=False)))
    out.append("")
    out.append("`HeroSkillEffectHelper.EFFECT_CLS`（`cls` → 效果类）：%s" % json.dumps(
        load_props(FORMATION, "HeroSkillEffectHelper").get("EFFECT_CLS"), ensure_ascii=False))


# --------------------------------------------------------------- 传说技
@section("传说技配置（LegendSkillConfig / LegendSkillDefine）")
def sec_legend(out):
    cls, params, rows = rows_of(FORMATION, "LegendSkillConfig", "DEFINES")
    out.append("出处：`%s` → 类常量 `LegendSkillConfig.DEFINES`，共 %d 行" % (file_name(FORMATION), len(rows)))
    out.append("行类 `%s`，构造参数名：%s" % (cls, params))
    out.append("")
    out.append("前 2 行：%s" % json.dumps(rows[:2], ensure_ascii=False))
    out.append("")
    ids = sorted({r["id"] for r in rows if isinstance(r, dict) and "id" in r})
    out.append("id 范围 %s–%s（共 %d 个不同 id）。核对：id 902642 ↔ 图鉴 raceId 2642 = %s"
               % (ids[0], ids[-1], len(ids), (dictionary().get(2642) or {}).get("orgName")))
    out.append("")
    out.append("注意：灵初精灵的图鉴 `legendSkillNo` 是 92xxxx（920000 + raceId），"
               "不在 `LegendSkillConfig` 里，要在 `SkillConfigSimple*` 的 MAP 里按技能号取原文；"
               "核对 7580 → legendSkillNo %s" % (dictionary().get(7580) or {}).get("legendSkillNo"))


# ------------------------------------------------------------- 队伍 buff
@section("阵型队伍 buff（FormationTeamBuffConfig）")
def sec_teambuff(out):
    cls, params, rows = rows_of(FORMATION, "FormationTeamBuffConfig", "buffs")
    out.append("出处：`%s` → 类常量 `FormationTeamBuffConfig.buffs`，共 %d 项"
               % (file_name(FORMATION), len(rows)))
    out.append("行类 `%s`，构造参数名：%s" % (cls, params))
    out.append("")
    out.append("原始结构（前 2 项）：")
    out.append("```json")
    out.append(_dump(load_props(FORMATION, "FormationTeamBuffConfig")["buffs"], 1500))
    out.append("```")
    out.append("")
    out.append("全部 buffName：")
    names = []
    for item in rows:
        data = item.get("value") if isinstance(item, dict) else None
        node = data if isinstance(data, dict) else item
        if isinstance(node, dict) and node.get("__call__"):
            args = node.get("args") or []
            names.append(args[1] if len(args) > 1 else "?")
    out.append("、".join(str(n) for n in names))


# ------------------------------------------------------------------ 元素技
@section("元素技 / 赋能技 / 转化技（TransformSkillConfig）")
def sec_transform(out):
    rows = load_props(FORMATION, "TransformSkillConfig")
    data = rows.get("DATA") or {}
    out.append("出处：`%s` → 类常量 `TransformSkillConfig`（DATA %d 条、EFFECT、TARGET）"
               % (file_name(FORMATION), len(data)))
    out.append("")
    for sid in ("506496", "507396", "507517", "502737"):
        out.append("- %s → %s" % (sid, json.dumps(data.get(sid), ensure_ascii=False)))
    out.append("")
    out.append("`EFFECT` = %s" % json.dumps(rows.get("EFFECT"), ensure_ascii=False))
    out.append("`TARGET` = %s" % json.dumps(rows.get("TARGET"), ensure_ascii=False))
    out.append("")
    kinds = collections.Counter()
    for item in data.values():
        args = (item or {}).get("args") or []
        effect = args[4] if len(args) > 4 else []
        kinds[effect[0].split(":")[0] if effect else "（空）"] += 1
    out.append("效果类型分布（`args[4][0]` 的第一段）：%s" % json.dumps(kinds.most_common(), ensure_ascii=False))
    out.append("")
    out.append("目标写法样例（`args[5]`）：%s" % json.dumps(
        [(k, (v.get("args") or [None, None, None, None, None, None])[5])
         for k, v in list(data.items())[:4]], ensure_ascii=False))


# ------------------------------------------------------ 布阵额外字段
@section("布阵配置的额外字段（ConfigureFormationDefines.FORMATION_DATAS）")
def sec_formation(out):
    rows = load_props(CONFIGURE, "ConfigureFormationDefines")["FORMATION_DATAS"]
    out.append("出处：`%s` → 类常量 `ConfigureFormationDefines.FORMATION_DATAS`，共 %d 个布阵"
               % (file_name(CONFIGURE), len(rows)))
    out.append("")
    top = collections.Counter()
    pet_keys = collections.Counter()
    for value in rows.values():
        if not isinstance(value, dict):
            continue
        top.update(value.keys())
        for pet in value.get("pets") or []:
            if isinstance(pet, dict):
                pet_keys.update(pet.keys())
    out.append("- 布阵顶层字段出现次数：%s" % json.dumps(top.most_common(), ensure_ascii=False))
    out.append("- `pets[]` 字段出现次数：%s" % json.dumps(pet_keys.most_common(), ensure_ascii=False))
    out.append("")
    extra = collections.Counter()
    samples = []
    for key, value in rows.items():
        for pet in (value.get("pets") or []) if isinstance(value, dict) else []:
            if isinstance(pet, dict) and pet.get("extraProperty"):
                extra[pet["extraProperty"]] += 1
                if len(samples) < 6:
                    samples.append({"布阵": key, "精灵": pet.get("n"), "extraProperty": pet["extraProperty"]})
    out.append("- `extraProperty` 不同取值 %d 种，样例：" % len(extra))
    for item in samples:
        out.append("  - %s" % json.dumps(item, ensure_ascii=False))
    out.append("- 最高频取值（前 6）：")
    for text, count in extra.most_common(6):
        out.append("  - ×%d `%s`" % (count, text))
    out.append("")
    maxhp = [{"布阵": k, "精灵": p.get("n"), "maxHp": p.get("maxHp")}
             for k, v in rows.items() if isinstance(v, dict)
             for p in (v.get("pets") or []) if isinstance(p, dict) and p.get("maxHp")]
    out.append("- `maxHp` 共 %d 条，样例：%s" % (len(maxhp), json.dumps(maxhp[:4], ensure_ascii=False)))
    tfs = collections.Counter(v.get("transformSkill") for v in rows.values()
                              if isinstance(v, dict) and v.get("transformSkill"))
    out.append("- 布阵级 `transformSkill` 取值 %d 种，前 5：%s"
               % (len(tfs), json.dumps(tfs.most_common(5), ensure_ascii=False)))
    ts = [{"布阵": k, "精灵": p.get("n"), "ts": p.get("ts")}
          for k, v in rows.items() if isinstance(v, dict)
          for p in (v.get("pets") or []) if isinstance(p, dict) and p.get("ts")]
    out.append("- 精灵级 `ts` 共 %d 条，样例：%s" % (len(ts), json.dumps(ts[:4], ensure_ascii=False)))


# --------------------------------------------------------- 排位赛 / 竞技场
@section("排位赛守阵规则（QCBuffConfig.BUFF_DETAIL）")
def sec_qc(out):
    props = load_props("qualifyingcompetition/qualifyingcompetitionservice", "QCBuffConfig")
    rows = props.get("BUFF_DETAIL") or []
    out.append("出处：`%s` → 类常量 `QCBuffConfig.BUFF_DETAIL`，共 %d 条"
               % (file_name("qualifyingcompetition/qualifyingcompetitionservice"), len(rows)))
    out.append("字段：id、name、describe、handler")
    out.append("")
    out.append("| id | name | describe（原文） | handler |")
    out.append("|---|---|---|---|")
    for row in rows:
        out.append("| %s | %s | %s | %s |" % (row.get("id"), row.get("name"),
                                              row.get("describe"), row.get("handler")))


@section("竞技场空间加成（AreanSpaceBuffConfig / ArenaV2SpaceBuffConfig）")
def sec_arena(out):
    for key, cls in (("arena/arenaservice", "AreanSpaceBuffConfig"),
                     ("arenav2/arenav2service", "ArenaV2SpaceBuffConfig")):
        infos = load_props(key, cls).get("infos") or {}
        out.append("出处：`%s` → 类常量 `%s.infos`，共 %d 项"
                   % (file_name(key), cls, len(infos)))
        out.append("行类 `%s`，构造参数名：%s" % ("ArenaSpaceBuff", ctor_params("ArenaSpaceBuff")))
        out.append("")
        out.append("| id | name | descs |")
        out.append("|---|---|---|")
        for _k, item in infos.items():
            args = (item or {}).get("args") or []
            if len(args) >= 3:
                out.append("| %s | %s | %s |" % (args[0], args[1], "；".join(args[2])))
        out.append("")


@section("竞技场精灵平衡表（ArenaV3PetAdjustConfig）")
def sec_adjust(out):
    props = load_props("arenav3/arenav3service", "ArenaV3PetAdjustConfig")
    out.append("出处：`%s` → 类常量 `ArenaV3PetAdjustConfig.PET_ADJUST_CONFIG`"
               % file_name("arenav3/arenav3service"))
    out.append("（项目已用：`aoqi_sim/sources.py` 的 `_arena_adjust_sources`）")
    out.append("")
    out.append(_dump(props.get("PET_ADJUST_CONFIG"), 3000))


@section("竞技场乱斗 / 布阵限制（ArenaV3LuanDouConfig、FormationDiverseConfig）")
def sec_misc_formation(out):
    out.append("- `ArenaV3LuanDouConfig`（`%s`）：%s" % (
        file_name("arenav3/arenav3service"),
        json.dumps(load_props("arenav3/arenav3service", "ArenaV3LuanDouConfig"), ensure_ascii=False)))
    out.append("- `FormationDiverseConfig`（`%s`）：%s" % (
        file_name(FORMATION), json.dumps(load_props(FORMATION, "FormationDiverseConfig"), ensure_ascii=False)))
    out.append("- `FormationAdvancedConfig`：%s" % json.dumps(
        load_props(FORMATION, "FormationAdvancedConfig"), ensure_ascii=False))
    out.append("- `FormationConsts`（`%s`）：%s" % (
        file_name(INTERFACES), json.dumps(load_props(INTERFACES, "FormationConsts"), ensure_ascii=False)))


# ------------------------------------------------------------ 携带/龙尊
@section("携带配置与龙尊专属技能（CarryConfigXML / AlmightyConfigXML）")
def sec_carry(out):
    rows = xml_rows(BATTLECONFIG, "CarryConfigXML")
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.CarryConfigXML__xmlClass`，共 %d 条"
               % (file_name(BATTLECONFIG), len(rows)))
    out.append("字段：%s" % "、".join(sorted(rows[0].attrib)))
    types = collections.Counter(x.get("type") for x in rows)
    out.append("`type` 分布：%s" % json.dumps(types.most_common(), ensure_ascii=False))
    out.append("`CarryDefine`（`%s`）：%s" % (
        file_name(INTERFACES), json.dumps(load_props(INTERFACES, "CarryDefine"), ensure_ascii=False)))
    out.append("")
    out.append("灵初相关条目（`c` 含 7xxx 的）：")
    for x in rows:
        if any(part.startswith("7") for part in (x.get("c") or "").split("#")):
            out.append("- %s" % json.dumps(x.attrib, ensure_ascii=False))
    out.append("")
    rows = xml_rows(BATTLECONFIG, "AlmightyConfigXML")
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.AlmightyConfigXML__xmlClass`，共 %d 条"
               % (file_name(BATTLECONFIG), len(rows)))
    out.append("字段：`id`（raceId）、`hn`/`hd`（超级英雄技）、`sn`/`sd`（召唤技）、"
               "`pn`/`pd`（通灵技）、`psci`（形态 raceId）")
    out.append("")
    out.append("| id | psci | sn | sd | pn | pd |")
    out.append("|---|---|---|---|---|---|")
    for x in rows:
        out.append("| %s | %s | %s | %s | %s | %s |" % (
            x.get("id"), x.get("psci"), x.get("sn"), x.get("sd"), x.get("pn"), x.get("pd")))


# ------------------------------------------------------------ 召唤配置
@section("召唤 / 契约（SummonConfigXML、SummonConfig.POWER_COEFFS）")
def sec_summon(out):
    rows = xml_rows(BATTLECONFIG, "SummonConfigXML")
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.SummonConfigXML__xmlClass`，共 %d 条"
               % (file_name(BATTLECONFIG), len(rows)))
    out.append("字段：%s" % "、".join(sorted(rows[0].attrib)))
    out.append("")
    out.append("灵初相关条目（`s` 或 `sed` 以 7 开头）前 8 条：")
    shown = 0
    for x in rows:
        if str(x.get("s") or "").startswith("7") and shown < 8:
            out.append("- %s" % json.dumps(x.attrib, ensure_ascii=False)[:400])
            shown += 1
    out.append("")
    hidden = xml_rows(BATTLECONFIG, None,
                      "mmo.battleconfig.data.SummonConfigXML__hideConfigXmlClass")
    out.append("隐藏表 `SummonConfigXML__hideConfigXmlClass` %d 条：" % len(hidden))
    for x in hidden:
        out.append("- %s" % json.dumps(x.attrib, ensure_ascii=False)[:400])
    out.append("")
    coeffs = load_props("pet/petdataservice", "SummonConfig").get("POWER_COEFFS") or {}
    out.append("`petdataservice` 的 `SummonConfig.POWER_COEFFS` 共 %d 项（项目已用：`aoqi_client/summon.py`）"
               % len(coeffs))
    out.append("样例：%s" % json.dumps(list(coeffs.items())[:5], ensure_ascii=False))


# --------------------------------------------------------- 状态表
@section("状态表（BufferDescConfigXML / BufferConfigXML / BufferExecuteXML）")
def sec_buffer(out):
    desc = xml_rows(BATTLECONFIG, "BufferDescConfigXML")
    out.append("`BufferDescConfigXML`（`%s`）共 %d 行，字段：%s"
               % (file_name(BATTLECONFIG), len(desc), "、".join(sorted(desc[0].attrib))))
    for key in ("beffect", "bhs", "mess"):
        non_empty = [x for x in desc if (x.get(key) or "").strip()]
        out.append("- `%s` 非空 %d 行；样例：%s" % (
            key, len(non_empty),
            json.dumps([x.attrib for x in non_empty[:2]], ensure_ascii=False)))
    out.append("")
    keywords = ("灵初正面", "灵初负面", "强化之力", "抵抗之力", "免疫之力", "闪避灵力",
                "伤害提升上限", "受伤降低上限", "格挡之力")
    for word in keywords:
        hit = [x for x in desc if word in (x.get("nm") or "")]
        out.append("- 名称含「%s」的 %d 行：%s" % (
            word, len(hit), json.dumps([{"id": x.get("id"), "nm": x.get("nm")} for x in hit[:6]],
                                       ensure_ascii=False)))
    out.append("")
    buf = xml_rows(BATTLECONFIG, "BufferConfigXML")
    out.append("`BufferConfigXML`（`%s`）共 %d 行，字段：%s；样例：%s"
               % (file_name(BATTLECONFIG), len(buf), "、".join(sorted(buf[0].attrib)),
                  json.dumps(buf[0].attrib, ensure_ascii=False)))
    maps = list(xml_node(BATTLECONFIG, "BufferConfigXML", "pfmap").iter("m"))
    out.append("- `<pfmap>` 下 `<m>` 共 %d 条（字段 raceId、buffId），前 5：%s"
               % (len(maps), json.dumps([x.attrib for x in maps[:5]], ensure_ascii=False)))
    execs = xml_rows(BATTLECONFIG, "BufferExecuteXML")
    out.append("")
    out.append("`BufferExecuteXML`（`%s`）共 %d 行，字段：%s；样例：%s"
               % (file_name(BATTLECONFIG), len(execs), "、".join(sorted(execs[0].attrib)),
                  json.dumps([x.attrib for x in execs[:3]], ensure_ascii=False)))


# ------------------------------------------------------ 战斗常量（battle.swf）
@section("战斗常量（battle.swf 的 BufferConsts 等）")
def sec_battle(out):
    key = "battle/battle"
    for cls in ("BufferConsts", "SkillNumUnitType", "SkillPlayOrderType"):
        out.append("- `%s`（`%s`）：%s" % (cls, file_name(key),
                                          json.dumps(load_props(key, cls), ensure_ascii=False)))
    out.append("")
    desc = buffer_desc_table()
    out.append("`BufferConsts.Ignore_Att_Restraint_BuffIds`（无视属性克制的 buff id）在 "
               "`BufferDescConfigXML` 里的名字：")
    for bid in (4467, 5257, 5655):
        row = desc.get(str(bid))
        out.append("- %s → %s" % (bid, json.dumps(row, ensure_ascii=False)))
    out.append("")
    out.append("接口常量（`%s`）：" % file_name(INTERFACES))
    for cls in ("SkillResultKeys", "SkillTypes", "SkillNumUnitTiming", "SkillNumResult",
                "ComputableBattleProperty", "FormationConsts", "RaceTypePriority",
                "FormationGridType", "CarryDefine", "TransformSkillType"):
        out.append("- `%s`：%s" % (cls, json.dumps(load_props(INTERFACES, cls), ensure_ascii=False)[:800]))


# ---------------------------------------------------------- 属性克制
@section("属性克制（RaceTypeConfigXML）")
def sec_restraint(out):
    root = ET.fromstring(binary_blobs(read(BATTLECONFIG)[1])[
        "mmo.battleconfig.data.RaceTypeConfigXML__xmlClass"].decode("utf-8", "replace")
        .lstrip("\ufeff \r\n\t"))
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.RaceTypeConfigXML__xmlClass`"
               % file_name(BATTLECONFIG))
    out.append("（项目已用：`aoqi_client/extract.py` 的 `extract_restraint`）")
    out.append("")
    out.append("- `<restraint_coefficient>`：%s" % json.dumps(
        [x.attrib for x in root.find("restraint_coefficient")], ensure_ascii=False))
    race = list(root.find("race_type"))
    out.append("- `<race_type>` 共 %d 条，前 3：%s" % (
        len(race), json.dumps([x.attrib for x in race[:3]], ensure_ascii=False)))
    out.append("- `<map>` 共 %d 条" % len(list(root.find("map"))))


# ---------------------------------------------------------- 幻化/阈值
@section("其他阈值型配置（HuanConfigXML「寰力量」等）")
def sec_huan(out):
    rows = xml_rows(BATTLECONFIG, "HuanConfigXML")
    out.append("`HuanConfigXML`（`%s`）共 %d 行，字段：%s"
               % (file_name(BATTLECONFIG), len(rows), "、".join(sorted(rows[0].attrib))))
    out.append("")
    out.append("| id | name | ttte | vtte | tip |")
    out.append("|---|---|---|---|---|")
    for x in rows:
        out.append("| %s | %s | %s | %s | %s |" % (x.get("id"), x.get("name"), x.get("ttte"),
                                                   x.get("vtte"), x.get("tip")))
    out.append("")
    job = xml_rows(BATTLECONFIG, "JobTypeConfigXML")
    out.append("`JobTypeConfigXML`（`%s`）共 %d 行，字段：%s；前 5 行：%s"
               % (file_name(BATTLECONFIG), len(job), "、".join(sorted(job[0].attrib)),
                  json.dumps([x.attrib for x in job[:5]], ensure_ascii=False)))


# ------------------------------------------------------------ 未找到项
@section("状态编号词表（BufferDescConfigXML 的「通用-」名称，含关卡 buff 编号）")
def sec_buff_names(out):
    rows = xml_rows(BATTLECONFIG, "BufferDescConfigXML")
    by_id = {x.get("id"): x.attrib for x in rows}
    out.append("出处：`%s` → 内嵌 XML `mmo.battleconfig.data.BufferDescConfigXML__xmlClass`"
               % file_name(BATTLECONFIG))
    out.append("")
    out.append("项目 `aoqi_sim/initial.py` 的 `STAGE_BUFFS` 里写死的 4 个布阵 buff 编号，"
               "在官方表里的名称（只有名称，没有数值）：")
    out.append("")
    for bid in (40121, 40130, 40110, 40111, 40120, 40122):
        out.append("- %s → %s" % (bid, json.dumps(by_id.get(str(bid)), ensure_ascii=False)))
    out.append("")
    seg = [x.attrib for x in rows
           if (x.get("id") or "").lstrip("-").isdigit() and 40000 <= int(x.get("id")) <= 40260]
    out.append("40000–40260 段的全部 %d 条名称：" % len(seg))
    out.append("")
    out.append("、".join("%s %s" % (x.get("id"), x.get("nm")) for x in seg))
    out.append("")
    generic = [x.get("nm") for x in rows if (x.get("nm") or "").startswith("通用-")]
    out.append("名称以「通用-」开头的共 %d 条。" % len(generic))


@section("「没找到」项的搜索记录")
def sec_missing(out):
    facts = [
        ("白板精英 raceId 166645 的保底伤害「5%×(攻击+3600)+1」与开战生命 +5544",
         "在 battleconfig 的全部 21 个内嵌 XML、全部可求值类常量、全部 SWF 的 ABC 字符串池里搜"
         "「保底」「3600」「5544」；3600/5544 命中的都是无关文本（技能说明、物品 id、raceId 列表）。"
         "图鉴记录 166645（[灵初]御界次元·龙尊，sign=精英）没有任何数值字段；"
         "PetDataService 的基础数据里 166645 的 18 项种族值全为 0，growth=1.5。"),
        ("暴击倍率、格挡减伤、闪避判定的**数值**",
         "只在文字里出现（`SulingEffectDefine` 的 8 条属性说明与 `EntryConfigXML` 的词条说明）；"
         "battle.swf 与 battleconfig 里没有任何「暴击倍率/格挡系数/命中闪避公式」的数值表。"),
        ("状态的层数上限 / 持续时间 / 参数范围",
         "`BufferConfigXML`（34520 行）只有 id/did/pos/once/df/hd/nm/df 等显示与动画字段；"
         "`BufferDescConfigXML`（30339 行）只有 beffect/bhs/mess 名称与说明文本；"
         "`BufferExecuteXML`（459 行）的 initValue/maxValue 只出现在少量行，且样例行的这两个字段都为空。"),
        ("技能倍率与目标数",
         "`SkillConfigSimple*.MAP` 的行只有 name/desc；`SkillConfigXML`（18306 行）只有"
         " action/pos/effect/jump/shock 等表现字段；`SkillDescConfigXML` 只有"
         " skillBaseType/skillType/attackType/ft/bossSkill，没有倍率或目标数。"),
        ("通灵收魂规则与阈值",
         "`PsychicsSkillConfig`（732 行）只有 id/zhandouli1/zhandouli2/type/cls/clsParams/isShow/"
         "preCls/preClsParams/preIncludeSummonPet/psychicsCalledPetRaceId，没有收魂表；"
         "收魂规则只写在图鉴对应的天命/通灵技原文里。"),
        ("增减伤上限以外的状态上限（[格挡之力]上限、[暴击之力]等）",
         "`EntryConfigXML` 只给了[伤害提升]150%、[受伤降低]60% 两条上限；其余词条原文里没有「上限」字样。"),
    ]
    for title, body in facts:
        out.append("### %s" % title)
        out.append("")
        out.append(body)
        out.append("")


def main():
    lines = ["# 官方配置调研证据（自动生成）", "",
             "由 `.survey/evidence.py` 生成；输入是 `cache/play`（只读，取同名最大版本号，忽略 `play/` 副本）。",
             "每条都写明 SWF 文件名 + 类名或内嵌数据名。", ""]
    for title, note, fn in SECTIONS:
        lines.append("## %s" % title)
        lines.append("")
        if note:
            lines.append(note)
            lines.append("")
        body = []
        try:
            fn(body)
        except Exception as exc:  # 单个小节失败不影响其他小节
            body.append("（这一节抽取失败：%s: %s）" % (type(exc).__name__, exc))
        lines.extend(body)
        lines.append("")
    with open(OUT, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    print("写出 %s（%d 字节，%d 节）" % (OUT, os.path.getsize(OUT), len(SECTIONS)))


if __name__ == "__main__":
    main()
