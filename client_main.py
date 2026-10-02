"""解析奥奇传说客户端资源，导出 [灵初] 本体精灵的技能表（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.export import write_json, write_xlsx
from aoqi_client.extract import (ExtractError, create_param_names, extract_buffer_names, extract_entries,
                                 extract_pets, extract_skills)
from aoqi_client.lingchu import build_spirits, collect_entries, load_overrides, missing_skills
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.swf import SwfError

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate", "battleconfig")


def run(downloader, out_dir, overrides_path, log=print):
    try:
        res = fetch_all(downloader, log=log, keys=KEYS)
    except (FetchError, ResourceError) as e:
        log("资源下载失败：%s" % e)
        return 1

    try:
        names = create_param_names(res.files["interfaces"])
        pets = extract_pets(res.files["petdictionarydata"], names)
        pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        skills = extract_skills(res.files["battleconfig"])
        entry_defs = extract_entries(res.files["battleconfig"])
        buffer_names = extract_buffer_names(res.files["battleconfig"])
        overrides = load_overrides(overrides_path)
        spirits = build_spirits(pets, skills, overrides)
    except (SwfError, AbcError, AvmError, ExtractError, ValueError) as e:
        log("解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1
    log("图鉴记录 %d 条，技能 %d 个，词条说明 %d 条，名称修正 %d 条" % (
        len(pets), len(skills), len(entry_defs), len(overrides)))
    if not spirits:
        log("警告：没有筛选出任何 [灵初] 本体，资源结构可能已变化")
        return 1
    warnings = missing_skills(spirits)
    entries, entry_warnings = collect_entries(spirits, entry_defs, buffer_names)

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "lingchu.json")
    xlsx_path = os.path.join(out_dir, "lingchu.xlsx")
    write_json(json_path, spirits, res.version, warnings, entries=entries, entry_warnings=entry_warnings)
    code = 0
    try:
        write_xlsx(xlsx_path, spirits, entries=entries)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        code = 1

    forms = len({s["name"] for s in spirits if s["form"]})
    fixed = sum(1 for s in spirits for k in s["skills"] if k["overridden"])
    log("完成：%d 条 [灵初] 本体（%d 个名字，同名多形态 %d 组），人工修正 %d 处，未找到技能 %d 个" % (
        len(spirits), len({s["name"] for s in spirits}), forms, fixed, len(warnings)))
    for w in warnings:
        log("  未找到技能 %s（%s %s）" % (w["skill_id"], w["name"], w["field"]))
    log("词条：%d 个（含递归展开），缺少说明 %d 个" % (len(entries), len(entry_warnings)))
    for w in entry_warnings:
        log("  词条 [%s]：%s（引用：%s）" % (w["entry"], w["reason"], "、".join(w["skill_ids"] + w["entries"])))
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
    p.add_argument("--overrides", default=os.path.join(HERE, "overrides.json"),
                   help="手动名称修正表（默认为程序目录下的 overrides.json）")
    a = p.parse_args(argv)
    try:
        return run(Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out, a.overrides)
    except Exception as e:  # 兜底：资源结构变化等意外情况，给出可读提示而不是堆栈
        print("内部错误：%s: %s（可尝试加 --refresh 重新下载；如仍失败，说明资源结构可能已变化）"
              % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
