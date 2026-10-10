"""列出官方资源服务器的全部模块路径与版本（start~*.xml + versiondata~*.swf）。

用法：
    PYTHONUTF8=1 python .survey/list_modules.py

只访问 https://aoqi.100bt.com/play/ 下的 start~<时间戳>.xml 与 versiondata~<版本>.swf，
下载走项目的 aoqi_client.resources.Downloader，缓存到主仓库 cache/（已 gitignore）。
输出：.survey/模块清单.json（全部模块 + 分类）、.survey/模块清单.md（人读摘要）。
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.resources import BASE, Downloader, parse_start, parse_versiondata  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache"

# 名字/路径里可能和战斗、技能、精灵、布阵、关卡、PVE、预演、模拟相关的关键词（小写匹配）
INTEREST = [
    "battle", "fight", "skill", "buff", "buffer", "damage", "hurt", "atk", "attack",
    "pet", "spirit", "race", "formation", "lineup", "team", "stage", "pve", "boss",
    "trial", "try", "simulat", "sim", "preview", "predict", "logic", "effect",
    "config", "data", "service", "interface", "common", "library", "war", "arena",
    "rank", "qualifying", "legend", "summon", "hero", "psychic", "soul", "power",
]
# 明确和「技能实现」相关的强关键词（命中即重点）
STRONG = ["battle", "fight", "skill", "buffer", "damage", "hurt", "simulat", "preview",
          "predict", "logic", "pve", "stage", "boss", "trial", "ai"]


def classify(path):
    low = path.lower()
    strong = sorted({w for w in STRONG if w in low})
    weak = sorted({w for w in INTEREST if w in low})
    return strong, weak


def main():
    os.makedirs(CACHE, exist_ok=True)
    downloader = Downloader(CACHE, delay=0.4, retries=2)
    stamp = int(time.time() * 1000)
    start = downloader.get_bytes("%sstart~%d.xml" % (BASE, stamp), cache=False)
    version, overrides = parse_start(start.decode("utf-8", "replace"))
    print("start.xml 版本清单版本：%s；热更新覆盖 %d 项" % (version, len(overrides)))
    vd = downloader.get_bytes("%sversiondata~%s.swf" % (BASE, version))
    manifest = parse_versiondata(vd)
    print("versiondata 模块数：%d" % len(manifest))

    rows = []
    for path in sorted(manifest):
        strong, weak = classify(path)
        rows.append({"path": path, "version": manifest[path],
                     "override": overrides.get(path),
                     "strong": strong, "weak": weak,
                     "url": "%s%s~%s.swf" % (BASE, path, manifest[path])})
    # 热更新覆盖表里有、版本清单里没有的项
    extra = sorted(set(overrides) - set(manifest))

    out = {"start_version": version, "start_stamp": stamp,
           "override_count": len(overrides), "module_count": len(manifest),
           "overrides": overrides, "override_only": extra, "modules": rows}
    json_path = os.path.join(SURVEY, "模块清单.json")
    with open(json_path, "w", encoding="utf-8") as stream:
        json.dump(out, stream, ensure_ascii=False, indent=1)

    lines = ["# 官方资源模块清单", "",
             "由 `.survey/list_modules.py` 生成。start.xml 版本清单版本 `%s`（%d 个模块，热更新覆盖 %d 项）。"
             % (version, len(manifest), len(overrides)), "",
             "「强」= 路径里命中 %s。" % "、".join(STRONG), ""]
    lines.append("| 模块路径 | 版本 | 强关键词 | 弱关键词 |")
    lines.append("|---|---|---|---|")
    for row in rows:
        lines.append("| `%s` | %s | %s | %s |"
                     % (row["path"], row["version"], "、".join(row["strong"]) or "",
                        "、".join(row["weak"]) or ""))
    if extra:
        lines += ["", "## 只在热更新覆盖表里的路径", ""] + ["- `%s` → %s" % (p, overrides[p]) for p in extra]
    md_path = os.path.join(SURVEY, "模块清单.md")
    with open(md_path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")

    print("强相关模块 %d 个：" % sum(1 for r in rows if r["strong"]))
    for row in rows:
        if row["strong"]:
            print("  %-70s %s" % (row["path"], row["version"]))
    print("写出 %s 与 %s" % (json_path, md_path))


if __name__ == "__main__":
    main()
