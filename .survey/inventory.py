"""清点官方 SWF 缓存里的内嵌数据、类常量与中文关键字（只读）。

用法：
    PYTHONUTF8=1 python .survey/inventory.py

输入：C:/Users/86198/Desktop/alx/aoqi-wiki/cache/play/（只读；cache/play/play/ 是重复副本，忽略）
输出：.survey/清单.json（完整数据）与 .survey/清单.md（人读摘要）

同名资源有多个版本时取版本号最大的那个。
"""
import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcError, AbcFile  # noqa: E402
from aoqi_client.avm import AvmError, evaluate_cinit  # noqa: E402
from aoqi_client.swf import SwfError, abc_blocks, binary_blobs, decompress  # noqa: E402

DEFAULT_CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
# 任务说明第 3 节列出的关键字，另加几个本次调研要用的
KEYWORDS = ["配置", "Config", "加成", "阵型", "龙尊", "权能", "暴击", "格挡", "闪避", "破击",
            "通灵", "之力", "召唤", "神使", "书灵", "极限战斗力", "苏灵", "平衡", "免疫"]
VERSION_RE = re.compile(r"^(?P<name>.+)~(?P<ver>[^~]+)\.swf$")


def latest_files(root):
    """{相对路径（去掉版本号）: 最新版本文件}；跳过 play/ 重复副本。"""
    chosen = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        if rel_dir == "play" or rel_dir.startswith("play/"):
            continue  # 重复副本
        for name in filenames:
            if not name.endswith(".swf"):
                continue
            match = VERSION_RE.match(name)
            if not match:
                continue
            key = "%s/%s" % (rel_dir, match.group("name")) if rel_dir != "." else match.group("name")
            ver = match.group("ver")
            rank = (int(ver), ver) if ver.isdigit() else (-1, ver)
            if key not in chosen or rank > chosen[key][0]:
                chosen[key] = (rank, os.path.join(dirpath, name), ver)
    return {k: (v[1], v[2]) for k, v in chosen.items()}


def _xml_summary(text):
    """内嵌 XML 的根节点、子节点标签、属性名集合与行数。"""
    root = ET.fromstring(text.lstrip("\ufeff \r\n\t"))
    tags = {}
    for node in root.iter():
        item = tags.setdefault(node.tag, {"count": 0, "attrs": set()})
        item["count"] += 1
        item["attrs"].update(node.attrib.keys())
    children = {}
    for child in root:
        children[child.tag] = children.get(child.tag, 0) + 1
    return {
        "root": root.tag,
        "root_attrs": sorted(root.attrib.keys()),
        "children": children,
        "tags": {k: {"count": v["count"], "attrs": sorted(v["attrs"])} for k, v in sorted(tags.items())},
        "rows": max(children.values()) if children else 0,
    }


def _short(value, depth=0):
    """把常量值压成简短描述。"""
    if isinstance(value, dict):
        if depth >= 1:
            return {"__dict__": len(value)}
        return {str(k): _short(v, depth + 1) for k, v in list(value.items())[:200]}
    if isinstance(value, list):
        if depth >= 1:
            return ["__list__", len(value)]
        return [_short(v, depth + 1) for v in value[:200]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:120]


def blob_inventory(data):
    """内嵌数据（DefineBinaryData）的清单。"""
    out = []
    try:
        blobs = binary_blobs(data)
    except SwfError as exc:
        return [{"error": "内嵌数据读取失败：%s" % exc}]
    for name, blob in sorted(blobs.items()):
        item = {"name": name, "size": len(blob)}
        text = blob.decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
        if text[:1] == "<":
            try:
                item.update(_xml_summary(text))
                item["kind"] = "xml"
            except ET.ParseError as exc:
                item["kind"] = "xml 解析失败：%s" % exc
        else:
            item["kind"] = "二进制"
            item["head"] = repr(blob[:24])
        out.append(item)
    return out


def constant_inventory(data, max_body=400000):
    """类常量（cinit 可求值）的清单。"""
    out, errors = [], []
    try:
        blocks = abc_blocks(data)
    except SwfError as exc:
        return [{"error": "ABC 读取失败：%s" % exc}], []
    for index, block in enumerate(blocks):
        try:
            abc = AbcFile(block)
        except AbcError as exc:
            errors.append("第 %d 个 ABC 块解析失败：%s" % (index, exc))
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            cname = abc.name(ins["name"])
            body = abc.bodies.get(cl["cinit"])
            if body is None:
                continue
            if len(body) > max_body:
                out.append({"class": cname, "skip": "cinit 过大（%d 字节）" % len(body)})
                continue
            try:
                props = evaluate_cinit(abc, cl["cinit"])
            except (AvmError, AbcError, IndexError, KeyError, TypeError, ValueError, AttributeError) as exc:
                errors.append("%s：%s" % (cname, exc))
                continue
            if not props:
                continue
            out.append({"class": cname, "keys": _short(props),
                        "size": len(json.dumps(_short(props), ensure_ascii=False))})
    return out, errors


def keyword_inventory(data):
    """解压后字节里的 UTF-8 中文关键字，以及 ABC 字符串池里的命中样本。"""
    try:
        body = decompress(data)
    except SwfError as exc:
        return {"error": "解压失败：%s" % exc}, {}
    counts = {}
    for word in KEYWORDS:
        counts[word] = body.count(word.encode("utf-8"))
    samples = {word: [] for word in KEYWORDS}
    try:
        blocks = abc_blocks(data)
    except SwfError:
        blocks = []
    for block in blocks:
        try:
            abc = AbcFile(block)
        except AbcError:
            continue
        for text in abc.strings:
            if not text:
                continue
            for word in KEYWORDS:
                if word in text and len(samples[word]) < 12:
                    samples[word].append(text[:160])
    return counts, {k: v for k, v in samples.items() if v}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", default=DEFAULT_CACHE)
    parser.add_argument("--out", default=os.path.dirname(os.path.abspath(__file__)))
    args = parser.parse_args()

    files = latest_files(args.cache)
    result = {}
    for key in sorted(files):
        path, ver = files[key]
        with open(path, "rb") as stream:
            data = stream.read()
        blobs = blob_inventory(data)
        constants, errors = constant_inventory(data)
        counts, samples = keyword_inventory(data)
        result[key] = {"path": path, "version": ver, "bytes": len(data), "blobs": blobs,
                       "constants": constants, "constants_errors": errors[:50],
                       "keyword_counts": counts, "keyword_samples": samples}
        print("%-60s %8d 字节  内嵌 %2d  常量 %3d  错误 %2d"
              % (key, len(data), len(blobs), len(constants), len(errors)))

    json_path = os.path.join(args.out, "清单.json")
    with open(json_path, "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1)

    md = _markdown(result, files)
    md_path = os.path.join(args.out, "清单.md")
    with open(md_path, "w", encoding="utf-8") as stream:
        stream.write(md)
    print("写出 %s 与 %s" % (json_path, md_path))


def _markdown(result, files):
    lines = ["# 官方资源清点（cache/play）", "",
             "由 `.survey/inventory.py` 生成；同名资源取版本号最大的一份；`play/` 下是重复副本，已忽略。",
             "「内嵌」= DefineBinaryData（标签 87）的内容，「常量」= cinit 可静态求值的类。", ""]
    lines.append("| 资源 | 版本 | 字节 | 内嵌数据 | 可求值类常量 |")
    lines.append("|---|---|---|---|---|")
    for key in sorted(result):
        item = result[key]
        blob_names = "、".join(b.get("name", "?") for b in item["blobs"][:12])
        lines.append("| `%s` | %s | %d | %d（%s） | %d |"
                     % (key, item["version"], item["bytes"], len(item["blobs"]), blob_names,
                        len(item["constants"])))
    lines.append("")
    for key in sorted(result):
        item = result[key]
        lines.append("## %s（%s）" % (key, item["version"]))
        lines.append("")
        lines.append("文件：`%s`，%d 字节。" % (item["path"], item["bytes"]))
        lines.append("")
        lines.append("### 内嵌数据")
        lines.append("")
        if not item["blobs"]:
            lines.append("（无）")
        for blob in item["blobs"]:
            if "error" in blob:
                lines.append("- 读取失败：%s" % blob["error"])
                continue
            if blob.get("kind") == "xml":
                lines.append("- **%s**（%d 字节，XML）：根 `<%s>`，子节点 %s，行数 %d"
                             % (blob["name"], blob["size"], blob["root"],
                                json.dumps(blob["children"], ensure_ascii=False), blob["rows"]))
                for tag, info in list(blob["tags"].items())[:12]:
                    lines.append("  - `<%s>` × %d，属性：%s"
                                 % (tag, info["count"], "、".join(info["attrs"]) or "（无）"))
            else:
                lines.append("- **%s**（%d 字节，%s）" % (blob["name"], blob["size"], blob.get("kind")))
        lines.append("")
        lines.append("### 可求值类常量")
        lines.append("")
        if not item["constants"]:
            lines.append("（无）")
        for const in item["constants"]:
            if "skip" in const:
                lines.append("- `%s`：跳过（%s）" % (const["class"], const["skip"]))
                continue
            keys = const["keys"]
            brief = json.dumps(keys, ensure_ascii=False)
            lines.append("- `%s`：%s" % (const["class"], brief[:400] + ("…" if len(brief) > 400 else "")))
        if item["constants_errors"]:
            lines.append("")
            lines.append("求值失败的类（前 50 条）：")
            lines.append("")
            for err in item["constants_errors"]:
                lines.append("- %s" % err)
        lines.append("")
        lines.append("### 中文关键字（解压字节中的出现次数）")
        lines.append("")
        lines.append("、".join("%s×%d" % (k, v) for k, v in item["keyword_counts"].items()))
        for word, samples in (item.get("keyword_samples") or {}).items():
            lines.append("")
            lines.append("- 「%s」字符串池样本：%s" % (word, " ｜ ".join(samples[:6])))
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
