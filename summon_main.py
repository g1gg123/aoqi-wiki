"""解析官方资源，导出召唤图鉴：每位召唤师能召唤（契约）哪些精灵，以及每只精灵可被谁召唤。"""
import argparse
import json
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.extract import ExtractError, create_param_names, extract_pets
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.summon import build_atlas, load_power_coeffs, render_markdown
from aoqi_client.swf import SwfError

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate", "petdataservice")


def _write(path, text):
    """先写临时文件再替换，失败时不破坏旧结果。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    os.replace(tmp, path)


def run(downloader, md_path, json_path, log=print):
    try:
        res = fetch_all(downloader, log=log, keys=KEYS)
    except (FetchError, ResourceError) as e:
        log("资源下载失败：%s" % e)
        return 1
    try:
        names = create_param_names(res.files["interfaces"])
        pets = extract_pets(res.files["petdictionarydata"], names)
        pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        dictionary = {str(p.get("raceId") or k): p for k, p in pets.items()}
        raw = load_power_coeffs(res.files["petdataservice"])
        atlas = build_atlas(raw, dictionary)
    except (SwfError, AbcError, AvmError, ExtractError, ValueError) as e:
        log("解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1
    source = "PetDataService（资源版本 %s）" % res.version
    _write(md_path, render_markdown(atlas, dictionary, source))
    data = {"resource_version": res.version, "raw_count": atlas["raw_count"], "pair_count": atlas["pair_count"],
            "summoners": {str(m): {str(c): v for c, v in sorted(row.items())}
                          for m, row in sorted(atlas["summoners"].items())},
            "contracts": {str(c): {str(m): v for m, v in sorted(row.items())}
                          for c, row in sorted(atlas["contracts"].items())}}
    _write(json_path, json.dumps(data, ensure_ascii=False, indent=1))
    log("完成：原始配置 %d 条，召唤师 %d 位，契约精灵 %d 种；输出 %s、%s" % (
        atlas["raw_count"], len(atlas["summoners"]), len(atlas["contracts"]), md_path, json_path))
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="导出奥奇传说召唤图鉴（召唤师 → 可契约精灵）")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--cache", default="cache", help="缓存目录")
    p.add_argument("--md", default=os.path.join(HERE, "docs", "research", "召唤图鉴.md"), help="Markdown 输出路径")
    p.add_argument("--json", default=os.path.join("output", "summon.json"), help="JSON 输出路径")
    a = p.parse_args(argv)
    return run(Downloader(a.cache, refresh=a.refresh), a.md, a.json)


if __name__ == "__main__":
    sys.exit(main())
