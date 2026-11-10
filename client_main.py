"""解析奥奇传说客户端资源，导出 [灵初] 本体精灵的技能表（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client import provenance as provenance_mod
from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.export import write_json, write_xlsx
from aoqi_client.extract import (ExtractError, create_param_names, extract_buffer_names, extract_entries,
                                 extract_pets, extract_skill_desc_report, extract_skill_execute,
                                 extract_skills)
from aoqi_client.lingchu import build_spirits, collect_entries, load_overrides, missing_skills
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all, offline_fetch
from aoqi_client.swf import SwfError

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate", "battleconfig")


def run(downloader, out_dir, overrides_path, log=print, offline_cache=False, start=None):
    try:
        if offline_cache:
            # 离线：只读本地缓存，不联网取 start.xml（回归与验收用）
            res = offline_fetch(downloader.cache_dir, log=log, keys=KEYS, start=start)
        else:
            res = fetch_all(downloader, log=log, keys=KEYS)
    except (FetchError, ResourceError) as e:
        log("资源下载失败：%s" % e)
        return 1

    repairs = []
    try:
        names = create_param_names(res.files["interfaces"])
        pets = extract_pets(res.files["petdictionarydata"], names)
        pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        skills = extract_skills(res.files["battleconfig"])
        entry_defs = extract_entries(res.files["battleconfig"], repairs)
        buffer_names = extract_buffer_names(res.files["battleconfig"], repairs)
        overrides = load_overrides(overrides_path)
    except (SwfError, AbcError, AvmError, ExtractError, ValueError) as e:
        log("解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1

    # 官方技能分类表是可选的：缺表/坏表时照常导出，但要把兜底来源写清楚（规格 A1、U08）
    skill_class, skill_raw, class_status, class_note = None, {}, "未提取", None
    class_diagnostics, class_repairs = [], []
    try:
        report = extract_skill_desc_report(res.files["battleconfig"])
        skill_class, skill_raw = report["rows"], report["raw_rows"]
        class_diagnostics, class_repairs = report["diagnostics"], report["repairs"]
        class_status, class_note = "已提取", report["source"]
    except ExtractError as e:
        class_note = str(e)
        log("警告：官方技能分类表（SkillDescConfigXML）未提取：%s；"
            "图鉴导出按旧口径（无官方分类，类别来源写「技能号首位启发式」或「类别未确定」）" % e)
    repairs += class_repairs

    try:
        spirits = build_spirits(pets, skills, overrides, skill_class=skill_class,
                                skill_raw=skill_raw)
    except (ValueError, KeyError) as e:
        log("解析失败：%s" % e)
        return 1
    log("图鉴记录 %d 条，技能 %d 个，词条说明 %d 条，名称修正 %d 条，官方分类 %s" % (
        len(pets), len(skills), len(entry_defs), len(overrides),
        ("%d 行" % len(skill_class)) if skill_class else "缺表（按旧口径导出）"))
    if not spirits:
        log("警告：没有筛选出任何 [灵初] 本体，资源结构可能已变化")
        return 1
    warnings = missing_skills(spirits)
    entries, entry_warnings = collect_entries(spirits, entry_defs, buffer_names)

    # 来源清单：资源版本选择依据 + 指纹，加本次实际读取的表与提取状态
    tables = [
        provenance_mod.table_record("PetDictionaryDataItem", "已提取",
                                    resource_key="petdictionarydata+petdictionarydataupdate",
                                    rows=len(pets)),
        provenance_mod.table_record("SkillConfigSimple*.MAP", "已提取",
                                    resource_key="battleconfig", rows=len(skills)),
        provenance_mod.table_record("SkillDescConfigXML", class_status,
                                    symbol="mmo.battleconfig.data.SkillDescConfigXML__xmlClass",
                                    resource_key="battleconfig",
                                    rows=len(skill_class) if skill_class else None,
                                    diagnostics=class_diagnostics, repairs=class_repairs,
                                    note=class_note),
        provenance_mod.table_record("EntryConfigXML", "已提取",
                                    symbol="mmo.battleconfig.data.EntryConfigXML__xmlClass",
                                    resource_key="battleconfig", rows=len(entry_defs)),
        provenance_mod.table_record("BufferDescConfigXML", "已提取",
                                    symbol="mmo.battleconfig.data.BufferDescConfigXML__xmlClass",
                                    resource_key="battleconfig", rows=len(buffer_names)),
    ]
    try:
        execute = extract_skill_execute(res.files["battleconfig"], repairs)
        tables.append(provenance_mod.table_record(
            "SkillExecuteXML", "已提取",
            symbol="mmo.battleconfig.data.SkillExecuteXML__xmlClass",
            resource_key="battleconfig", rows=len(execute)))
    except ExtractError as e:
        tables.append(provenance_mod.table_record(
            "SkillExecuteXML", "解析失败",
            symbol="mmo.battleconfig.data.SkillExecuteXML__xmlClass",
            resource_key="battleconfig", note=str(e)))
    snapshot = dict(res.provenance or provenance_mod.snapshot([], []))
    snapshot["manifest_version"] = res.version
    snapshot["tables"] = list(snapshot.get("tables") or []) + tables
    snapshot["repairs"] = list(repairs)

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "lingchu.json")
    xlsx_path = os.path.join(out_dir, "lingchu.xlsx")
    write_json(json_path, spirits, res.version, warnings, entries=entries,
               entry_warnings=entry_warnings, provenance=snapshot)
    provenance_path = os.path.join(out_dir, "lingchu-provenance.json")
    with open(provenance_path, "w", encoding="utf-8") as f:
        f.write(provenance_mod.dumps(snapshot))
    provenance_md = os.path.join(out_dir, "lingchu-provenance.md")
    with open(provenance_md, "w", encoding="utf-8") as f:
        f.write(provenance_mod.summarize(snapshot))
    code = 0
    try:
        write_xlsx(xlsx_path, spirits, entries=entries)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        code = 1

    forms = len({s["name"] for s in spirits if s["form"]})
    fixed = sum(1 for s in spirits for k in s["skills"] if k["overridden"])
    conflicted = sum(1 for s in spirits for k in s["skills"] if k.get("slot_conflict"))
    log("完成：%d 条 [灵初] 本体（%d 个名字，同名多形态 %d 组），人工修正 %d 处，未找到技能 %d 个，"
        "技能位与官方分类矛盾 %d 处" % (
            len(spirits), len({s["name"] for s in spirits}), forms, fixed, len(warnings), conflicted))
    for w in warnings:
        log("  未找到技能 %s（%s %s）" % (w["skill_id"], w["name"], w["field"]))
    log("词条：%d 个（含递归展开），缺少说明 %d 个" % (len(entries), len(entry_warnings)))
    for w in entry_warnings:
        log("  词条 [%s]：%s（引用：%s）" % (w["entry"], w["reason"], "、".join(w["skill_ids"] + w["entries"])))
    for item in repairs:
        log("  已知坏数据修复：%s 规则 %s 共 %d 处" % (item["table"], item["rule"], item["count"]))
    for note in class_diagnostics:
        log("  官方分类：%s" % note)
    log("来源清单：%s（摘要 %s）" % (provenance_path, provenance_md))
    log("输出：%s%s" % (json_path, "" if code else "，" + xlsx_path))
    return code


def main(argv=None):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="解析奥奇传说客户端资源，导出 [灵初] 精灵技能表")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    p.add_argument("--out", default="output", help="输出目录")
    p.add_argument("--cache", default="cache", help="缓存目录")
    p.add_argument("--offline-cache", action="store_true",
                   help="只读本地缓存读官方资源（不联网取 start.xml）；离线回归与验收用")
    p.add_argument("--start",
                   help="离线模式显式指定 start.xml（缓存里有多份且内容不同时才需要）")
    p.add_argument("--overrides", default=os.path.join(HERE, "overrides.json"),
                   help="手动名称修正表（默认为程序目录下的 overrides.json）")
    a = p.parse_args(argv)
    try:
        return run(Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out, a.overrides,
                   offline_cache=a.offline_cache, start=a.start)
    except Exception as e:  # 兜底：资源结构变化等意外情况，给出可读提示而不是堆栈
        print("内部错误：%s: %s（可尝试加 --refresh 重新下载；如仍失败，说明资源结构可能已变化）"
              % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
