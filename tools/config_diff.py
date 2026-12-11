# -*- coding: utf-8 -*-
"""离线配置快照与差异工具（规格 E3）。

用法（只读输入，结果写到 --out）：

    # 1. 从两个版本的 battleconfig SWF 各做一份快照
    python tools/config_diff.py snapshot --battleconfig <旧 battleconfig.swf> --label 旧 --out tmp/snap-a.json
    python tools/config_diff.py snapshot --battleconfig <新 battleconfig.swf> --label 新 --out tmp/snap-b.json

    # 2. 稳定比较（相同快照输出零差异；时间戳与本地路径不计业务差异）
    python tools/config_diff.py diff --a tmp/snap-a.json --b tmp/snap-b.json --out tmp/diff

    # 3. 图鉴表也可以（`--kind dictionary`，可多份 SWF 合并成一份快照）
    python tools/config_diff.py snapshot --kind dictionary \
        --dictionary-swf <petdictionarydata.swf> --out tmp/dict-base.json
    python tools/config_diff.py snapshot --kind dictionary \
        --dictionary-swf <petdictionarydata.swf> --dictionary-swf <petdictionarydataupdate.swf> \
        --out tmp/dict-updated.json

默认（`--kind battleconfig`）只快照本项目实际消费的两张表（SkillDescConfigXML、SkillExecuteXML）；
加 `--all-tables` 再收录 EntryConfigXML、BufferDescConfigXML 与 SkillConfigSimple（技能文案表，
抓老精灵平衡性文案修订；旧快照没有这张表时 diff 会优雅跳过并提示）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aoqi_client import provenance as provenance_mod  # noqa: E402
from aoqi_client import snapshot as snapshot_mod  # noqa: E402
from aoqi_client.extract import (BUFFER_DESC_XML, ENTRY_XML, ExtractError,  # noqa: E402
                                 SKILL_DESC_XML, SKILL_EXECUTE_XML, _xml_root,
                                 create_param_names, extract_pets, extract_skills,
                                 extract_skill_desc_report, extract_skill_execute_report)
from aoqi_client.lingchu import clean_desc  # noqa: E402

# 图鉴快照里保留的规范化字段（原始记录整条留在 raw 里）
DICTIONARY_FIELDS = ("raceId", "orgName", "name", "job", "quality", "canSeeinBook", "groupRaceId",
                     "norSkillNo", "ultSkillNo", "heroSkillNo", "psychicsSkillNo",
                     "transformSkillNo", "legendSkillNo")


def _read_swf(path):
    with open(path, "rb") as stream:
        return stream.read()


def entries_snapshot(swf_bytes):
    """EntryConfigXML → 行快照（原始属性 + 规范化的说明/类型）。"""
    rows = {}
    for node in _xml_root(swf_bytes, ENTRY_XML).iter("s"):
        name = (node.get("n") or "").strip()
        if not name:
            continue
        attrs = dict(node.attrib)
        rows[name] = {"raw": attrs,
                      "normalized": {"desc": clean_desc(node.get("d")),
                                     "type": (node.get("t") or "").strip()}}
    return snapshot_mod.table_snapshot(rows, note="词条说明表（原文经 clean_desc 规范化）")


def buffer_snapshot(swf_bytes):
    """BufferDescConfigXML → 行快照（原始属性 + 规范化名称与说明）。"""
    rows = {}
    for node in _xml_root(swf_bytes, BUFFER_DESC_XML).iter("s"):
        raw_id = (node.get("id") or "").strip()
        if not raw_id:
            continue
        attrs = dict(node.attrib)
        rows[raw_id] = {"raw": attrs,
                        "normalized": {"name": node.get("nm"), "desc": clean_desc(node.get("beffect"))}}
    return snapshot_mod.table_snapshot(rows, note="状态名称/说明表")


def skill_simple_snapshot(swf_bytes):
    """SkillConfigSimple（技能文案表）→ 行快照：raw 原文 + normalized（name 原样、desc 经 clean_desc）。

    这张表能抓到老精灵的平衡性文案修订（如 7704/7712 通灵形态技能删[集中·全体]、灵盾比例变更），
    是 SkillDescConfigXML（只有技能属性、无文案）看不到的信号；纳入 --all-tables。
    """
    skills = extract_skills(swf_bytes)
    rows = {}
    for sid, item in skills.items():
        rows[str(sid)] = {"raw": dict(item),
                          "normalized": {"name": item.get("name"),
                                         "desc": clean_desc(item.get("desc"))}}
    return snapshot_mod.table_snapshot(rows, note="技能文案表 SkillConfigSimple（name/desc）")


def dictionary_snapshot(swf_paths, interfaces=None):
    """PetDictionaryDataItem 快照：原始记录整条 + 规范化字段（可多份 SWF 合并，后读的覆盖先读的）。

    `interfaces` 显式给出 interfaces SWF 时按它读字段名；不传时按缓存目录布局自动找。
    """
    pets, source_files, names = {}, [], None
    for path in swf_paths:
        data = _read_swf(path)
        source_files.append({"file": os.path.basename(path), "path": os.path.abspath(path),
                             "sha256": provenance_mod.sha256(data), "size": len(data)})
        if names is None:
            names = create_param_names(_read_swf(interfaces)) if interfaces else _param_names(path)
        pets.update(extract_pets(data, names))
    rows = {}
    for key, pet in pets.items():
        race_id = str(pet.get("raceId") or key)
        rows[race_id] = {"raw": dict(pet),
                         "normalized": {field: pet.get(field) for field in DICTIONARY_FIELDS
                                        if field in pet}}
    table = snapshot_mod.table_snapshot(rows, note="图鉴记录（原始整条 + 规范化字段）")
    return table, source_files


def _param_names(swf_path):
    """从同缓存目录的 interfaces 资源读 PetDictionaryDataItem.create 的参数名。"""
    path = os.path.abspath(swf_path)
    for _ in range(6):
        path = os.path.dirname(path)
        candidate = os.path.join(path, "library")
        if os.path.isdir(candidate):
            files = sorted(f for f in os.listdir(candidate) if f.startswith("interfaces~"))
            if files:
                return create_param_names(_read_swf(os.path.join(candidate, files[0])))
    raise SystemExit("找不到 interfaces 资源，无法读出图鉴字段名：%s" % swf_path)


def build_snapshot_from_swf(path, label=None, all_tables=False):
    """battleconfig SWF → 快照文档（含资源版本、SHA-256 与各表行快照）。"""
    data = _read_swf(path)
    tables = {}
    class_report = extract_skill_desc_report(data)
    tables["SkillDescConfigXML"] = snapshot_mod.skill_table_snapshot(class_report)
    repairs = []
    try:
        rows = extract_skill_execute_report(data, repairs)
        tables["SkillExecuteXML"] = snapshot_mod.table_snapshot(rows, repairs=repairs,
                                                                note="服务器技能执行返回码表")
    except ExtractError as exc:
        tables["SkillExecuteXML"] = snapshot_mod.table_snapshot({}, note="提取失败：%s" % exc)
    if all_tables:
        tables["EntryConfigXML"] = entries_snapshot(data)
        tables["BufferDescConfigXML"] = buffer_snapshot(data)
        try:
            tables["SkillConfigSimple"] = skill_simple_snapshot(data)
        except ExtractError as exc:
            tables["SkillConfigSimple"] = snapshot_mod.table_snapshot(
                {}, note="提取失败：%s" % exc)
    # 版本只写「文件名推断」的依据：离线 SWF 没有版本清单，不用 mtime 当已确认版本
    version, basis = provenance_mod.version_from_filename(path)
    source = {
        "label": label,
        "path": os.path.abspath(path),
        "file": os.path.basename(path),
        "version": version,
        "version_basis": basis,
        "sha256": provenance_mod.sha256(data),
        "size": len(data),
    }
    note = ("离线快照：版本按文件名推断；SkillDescConfigXML 由标准 XML 解析（%s）"
            % class_report.get("source"))
    return snapshot_mod.build_snapshot(tables, source=source, note=note)


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=1, sort_keys=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线配置快照与稳定差异（只读输入）")
    sub = parser.add_subparsers(dest="command", required=True)

    snap = sub.add_parser("snapshot", help="从 SWF 生成配置快照 JSON")
    snap.add_argument("--kind", choices=("battleconfig", "dictionary"), default="battleconfig",
                      help="battleconfig：内嵌配置表；dictionary：图鉴记录")
    snap.add_argument("--battleconfig", help="battleconfig SWF 路径（--kind battleconfig 必填，只读）")
    snap.add_argument("--dictionary-swf", action="append", default=[],
                      help="图鉴 SWF 路径（--kind dictionary 必填，可重复，合并成一份快照）")
    snap.add_argument("--interfaces", help="interfaces SWF 路径（--kind dictionary 可选；"
                                           "不传时按缓存目录布局自动找）")
    snap.add_argument("--label", help="快照名称（如「旧」「新」），只用于展示")
    snap.add_argument("--all-tables", action="store_true",
                      help="额外收录 EntryConfigXML 与 BufferDescConfigXML")
    snap.add_argument("--out", required=True, help="快照 JSON 路径")

    diff = sub.add_parser("diff", help="比较两个快照 JSON")
    diff.add_argument("--a", required=True, help="快照 A（旧）")
    diff.add_argument("--b", required=True, help="快照 B（新）")
    diff.add_argument("--out", required=True, help="输出目录（写 config-diff.json/.md）")
    diff.add_argument("--limit", type=int, default=200, help="Markdown 里每类最多列几行")
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        if args.kind == "dictionary":
            if not args.dictionary_swf:
                print("快照失败：--kind dictionary 需要 --dictionary-swf")
                return 1
            table, files = dictionary_snapshot(args.dictionary_swf, args.interfaces)
            version, basis = provenance_mod.version_from_filename(args.dictionary_swf[0])
            source = {"label": args.label, "files": files, "version": version,
                      "version_basis": basis}
            snap_data = snapshot_mod.build_snapshot(
                {"PetDictionaryDataItem": table}, source=source,
                note="离线快照：图鉴记录（多份 SWF 合并，后读的覆盖先读的）；版本按文件名推断")
        else:
            if not args.battleconfig:
                print("快照失败：--kind battleconfig 需要 --battleconfig")
                return 1
            try:
                snap_data = build_snapshot_from_swf(args.battleconfig, args.label, args.all_tables)
            except ExtractError as exc:
                print("快照失败：%s" % exc)
                return 1
        _write_json(args.out, snap_data)
        print("快照：%s（表 %d 张：%s）" % (
            args.out, len(snap_data["tables"]),
            "、".join("%s %d 行" % (name, table["count"])
                      for name, table in sorted(snap_data["tables"].items()))))
        return 0

    with open(args.a, encoding="utf-8-sig") as stream:
        snap_a = json.load(stream)
    with open(args.b, encoding="utf-8-sig") as stream:
        snap_b = json.load(stream)
    result = snapshot_mod.diff_snapshots(snap_a, snap_b)
    os.makedirs(args.out, exist_ok=True)
    json_path = os.path.join(args.out, "config-diff.json")
    md_path = os.path.join(args.out, "config-diff.md")
    _write_json(json_path, result)
    with open(md_path, "w", encoding="utf-8") as stream:
        stream.write(snapshot_mod.render_diff(result, limit=args.limit))
    if result["identical"]:
        print("零差异（%s）" % json_path)
    else:
        print("合计：新增 %d、删除 %d、字段变更 %d：%s" % (
            result["totals"]["added"], result["totals"]["removed"], result["totals"]["changed"],
            json_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
