"""清点已下载 SWF 的 ABC 类/方法、内嵌数据、字符串池，并按关键字定位候选。

用法：
    PYTHONUTF8=1 python .survey/census.py

输入：主仓库 cache/play/ 下已下载的 SWF（以 .survey/下载记录.json 为准，也可全量扫描）。
输出：.survey/技能代码清单.json（完整）、.survey/技能代码清单.md（人读摘要）。
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcError, AbcFile  # noqa: E402
from aoqi_client.swf import SwfError, abc_blocks, binary_blobs, decompress  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"

# 任务说明第 3 节的关键字
EN_KEYWORDS = ["Skill", "Buff", "Damage", "Hurt", "Attack", "Calc", "Formula", "Simulat",
               "Predict", "Preview", "Fight", "Battle", "Logic", "Effect", "Executor",
               "Handler", "Trigger"]
CN_KEYWORDS = ["伤害", "暴击", "格挡", "倍率", "出手", "结算", "预演", "模拟"]
# 技能号形态的数字：6 位、首位 1/2/8/9（普攻 1xxxxx、超杀 2xxxxx、9xxxxx、8xxxxx）
SKILL_ID_RE = re.compile(r"^[1289]\d{5}$")
# 类名里带 skill/action 号：Skill123456、Action123456
CLASS_ID_RE = re.compile(r"(?i)\b(skill|action|buffer|buff|effect)(\d{5,7})\b")


def latest_files(root):
    """{相对键: (路径, 版本)}；同名取版本号最大。"""
    chosen = {}
    pattern = re.compile(r"^(?P<name>.+)~(?P<ver>[^~]+)\.swf$")
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            match = pattern.match(name)
            if not match:
                continue
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace("\\", "/")
            rel_dir = os.path.dirname(rel)
            key = "%s/%s" % (rel_dir, match.group("name")) if rel_dir else match.group("name")
            ver = match.group("ver")
            rank = (int(ver), ver) if ver.isdigit() else (-1, ver)
            if key not in chosen or rank > chosen[key][0]:
                chosen[key] = (rank, os.path.join(dirpath, name), ver)
    return {k: (v[1], v[2]) for k, v in chosen.items()}


def scan(path):
    """单个 SWF 的清点结果。"""
    with open(path, "rb") as stream:
        data = stream.read()
    out = {"path": path, "bytes": len(data)}
    try:
        blobs = binary_blobs(data)
        out["blobs"] = [{"name": n, "size": len(b)} for n, b in sorted(blobs.items())]
    except SwfError as exc:
        out["blobs"] = []
        out["blob_error"] = str(exc)

    classes, methods, strings = [], [], []
    abc_errors = []
    try:
        blocks = abc_blocks(data)
    except SwfError as exc:
        blocks = []
        abc_errors.append("ABC 读取失败：%s" % exc)
    for block in blocks:
        try:
            abc = AbcFile(block)
        except AbcError as exc:
            abc_errors.append(str(exc))
            continue
        for ins in abc.instances:
            cname = abc.name(ins["name"])
            if cname:
                classes.append(cname)
            for trait in ins["traits"]:
                tname = abc.name(trait["name"])
                if tname and trait["kind"] in (1, 2, 3, 5):
                    methods.append("%s::%s" % (cname, tname))
        for text in abc.strings:
            if text:
                strings.append(text)
    out["class_count"] = len(classes)
    out["method_count"] = len(methods)
    out["string_count"] = len(strings)
    out["abc_errors"] = abc_errors[:10]

    # 关键字命中
    kw_hits = {}
    for word in EN_KEYWORDS + CN_KEYWORDS:
        samples = []
        for text in strings:
            if word in text:
                samples.append(text[:120])
                if len(samples) >= 8:
                    break
        if samples:
            kw_hits[word] = samples
    out["keyword_hits"] = kw_hits
    out["keyword_classes"] = [c for c in classes
                              if any(w.lower() in c.lower() for w in EN_KEYWORDS)]
    out["keyword_methods"] = [m for m in methods
                              if any(w.lower() in m.lower() for w in EN_KEYWORDS)]
    # 技能号形态的字符串与类名
    out["skill_id_strings"] = sorted({s for s in strings if SKILL_ID_RE.match(s)})
    out["class_id_names"] = sorted({m.group(0) for c in classes for m in [CLASS_ID_RE.search(c)] if m})
    out["classes"] = classes
    out["methods"] = methods
    return out


def main():
    record = {}
    record_path = os.path.join(SURVEY, "下载记录.json")
    if os.path.exists(record_path):
        with open(record_path, encoding="utf-8") as stream:
            record = json.load(stream)
    files = latest_files(CACHE)
    wanted = sorted(record.get("modules", {})) or sorted(files)
    # 只要非重复副本（cache/play/play/ 是历史副本，latest_files 里键不带 play/ 前缀）
    todo = [(k, files[k]) for k in wanted if k in files and not k.startswith("play/")]

    result = {}
    for index, (key, (path, ver)) in enumerate(todo, 1):
        try:
            item = scan(path)
        except Exception as exc:  # 单个文件失败不中断
            item = {"path": path, "error": "%s: %s" % (type(exc).__name__, exc)}
        item["version"] = ver
        item["key"] = key
        result[key] = item
        if index % 40 == 0:
            print("  已清点 %d/%d" % (index, len(todo)))

    with open(os.path.join(SURVEY, "技能代码清单.json"), "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1)
    write_markdown(result)
    print("清点 %d 个模块，写出 技能代码清单.json 与 技能代码清单.md" % len(result))


def write_markdown(result):
    lines = ["# 官方 SWF 技能代码清单", "",
             "由 `.survey/census.py` 生成。输入：`cache/play/` 下已下载的官方模块。",
             "「候选类」= 类名或方法名命中 Skill/Buff/Damage/Hurt/Attack/Calc/Formula/Simulat/Predict/",
             "Preview/Fight/Battle/Logic/Effect/Executor/Handler/Trigger 的类。", ""]
    lines.append("| 模块 | 版本 | 字节 | 类 | 方法 | 字符串 | 内嵌数据 | 候选类 | 技能号形态字符串 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for key in sorted(result):
        item = result[key]
        if "error" in item:
            lines.append("| `%s` | %s | - | - | - | - | - | - | - |" % (key, item.get("version", "?")))
            continue
        lines.append("| `%s` | %s | %d | %d | %d | %d | %d | %d | %d |"
                     % (key, item["version"], item["bytes"], item["class_count"],
                        item["method_count"], item["string_count"], len(item["blobs"]),
                        len(item["keyword_classes"]), len(item["skill_id_strings"])))
    lines.append("")
    # 汇总候选类
    lines.append("## 候选类（跨模块去重，只列名字里带强关键词的）")
    lines.append("")
    strong = ("skill", "buff", "damage", "hurt", "calc", "formula", "simulat", "predict",
              "preview", "battle", "fight", "logic", "executor")
    seen = {}
    for key in sorted(result):
        item = result[key]
        for cname in item.get("keyword_classes", []):
            low = cname.lower()
            if any(w in low for w in strong):
                seen.setdefault(cname, []).append(key)
    lines.append("共 %d 个候选类。" % len(seen))
    lines.append("")
    lines.append("| 类名 | 出现在 |")
    lines.append("|---|---|")
    for cname in sorted(seen):
        lines.append("| `%s` | %s |" % (cname, "、".join(seen[cname][:4])))
    lines.append("")
    with open(os.path.join(SURVEY, "技能代码清单.md"), "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
