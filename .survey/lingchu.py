"""统计 176 只 [灵初] 精灵的技能号，检查客户端里有没有对应的「实现代码」。

用法：
    PYTHONUTF8=1 python .survey/lingchu.py

做法：
  1. 用 aoqi_client.extract 从缓存的 petdictionarydata / library/interfaces / battleconfig
     读出图鉴记录与技能表（不读 output/）；
  2. 取 orgName 以 [灵初] 开头的本体精灵，收集 SKILL_FIELDS 里的全部技能号；
  3. 检查这些技能号在客户端资源清单 / 配置表里出现在哪里：
     - battleconfig 的 SkillConfigXML（动画配置）有没有这一行；
     - 模块清单里有没有 battleaction/action<技能号>、battlebuffer/buffer<形如技能号>；
     - 有没有任何类名带这个号。

输出：.survey/灵初技能覆盖.json、.survey/灵初技能覆盖.md
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.extract import create_param_names, extract_pets, extract_skills  # noqa: E402
from aoqi_client.lingchu import SKILL_FIELDS, build_spirits  # noqa: E402
from aoqi_client.swf import binary_blobs  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
SKILL_XML = "mmo.battleconfig.data.SkillConfigXML__xmlClass"


def read(key):
    folder, name = os.path.dirname(key), os.path.basename(key)
    directory = os.path.join(CACHE, *folder.split("/")) if folder else CACHE
    best = None
    for entry in os.listdir(directory):
        if entry.startswith(name + "~") and entry.endswith(".swf"):
            ver = entry[len(name) + 1:-4]
            rank = (int(ver), ver) if ver.isdigit() else (-1, ver)
            if best is None or rank > best[0]:
                best = (rank, os.path.join(directory, entry))
    if best is None:
        raise SystemExit("缓存里没有 %s" % key)
    with open(best[1], "rb") as stream:
        return stream.read(), best[1]


def main():
    dict_swf, dict_path = read("pet/petdictionarydata")
    update_swf, update_path = read("pet/petdictionarydataupdate")
    interfaces_swf, _ = read("library/interfaces")
    battleconfig_swf, bc_path = read("battleconfig/battleconfig")

    param_names = create_param_names(interfaces_swf)
    pets = extract_pets(dict_swf, param_names)
    pets.update(extract_pets(update_swf, param_names))
    skills = extract_skills(battleconfig_swf)
    spirits = build_spirits(pets, skills)
    lingchu = [s for s in spirits if (s.get("name") or "").startswith("[灵初]")]
    print("图鉴 %d 条，其中 [灵初] %d 只；技能表 %d 条" % (len(pets), len(lingchu), len(skills)))

    # 客户端 SkillConfigXML 里的技能号（动画配置）
    raw = binary_blobs(battleconfig_swf)[SKILL_XML].decode("utf-8", "replace")
    anim_ids = set(re.findall(r'<s id="(\d+)"', raw))
    print("SkillConfigXML 行 %d" % len(anim_ids))

    # 模块清单里的 battleaction / battlebuffer 名字里的数字
    listing = json.load(open(os.path.join(SURVEY, "模块清单.json"), encoding="utf-8"))
    action_ids, buffer_ids = set(), set()
    for mod in listing["modules"]:
        base = mod["path"].rsplit("/", 1)[-1]
        match = re.match(r"^action(\d+)$", base)
        if match:
            action_ids.add(match.group(1))
        match = re.match(r"^buffer(\d+)$", base)
        if match:
            buffer_ids.add(match.group(1))
    print("battleaction/action<N> %d 个，battlebuffer/buffer<N> %d 个"
          % (len(action_ids), len(buffer_ids)))

    rows = []
    for spirit in sorted(lingchu, key=lambda s: int(s["race_id"])):
        for entry in spirit["skills"]:
            sid = str(entry["skill_id"])
            rows.append({
                "race_id": spirit["race_id"], "pet": spirit["name"],
                "field": entry["field"], "category": entry["category"],
                "skill_id": sid,
                "skill_name": entry["name"],
                "in_skillconfig_xml": sid in anim_ids,
                "in_battleaction": sid in action_ids,
                "in_battlebuffer": sid in buffer_ids,
            })

    total = len(rows)
    have_anim = [r for r in rows if r["in_skillconfig_xml"]]
    have_action = [r for r in rows if r["in_battleaction"]]
    summary = {
        "lingchu_pets": len(lingchu),
        "skill_rows": total,
        "pets_with_any_anim_row": len({r["race_id"] for r in have_anim}),
        "skill_in_skillconfig_xml": len(have_anim),
        "skill_in_battleaction": len(have_action),
        "dict_path": dict_path, "battleconfig_path": bc_path,    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    with open(os.path.join(SURVEY, "灵初技能覆盖.json"), "w", encoding="utf-8") as stream:
        json.dump({"summary": summary, "rows": rows}, stream, ensure_ascii=False, indent=1)

    lines = ["# [灵初] 精灵技能号在客户端里的落点", "",
             "由 `.survey/lingchu.py` 生成。`SkillConfigXML` = 技能的动画配置（battleconfig 内嵌）；",
             "`battleaction/action<N>` = 逐技能动作动画模块（模块清单里的独立 SWF）。", "",
             "| 指标 | 数量 |", "|---|---|",
             "| [灵初] 本体精灵 | %d |" % len(lingchu),
             "| 技能号条目（普攻/超杀/英雄技/…） | %d |" % total,
             "| 技能号出现在 SkillConfigXML（动画配置） | %d |" % len(have_anim),
             "| 技能号有独立 battleaction 模块 | %d |" % len(have_action),
             ""]
    lines.append("## 逐条明细（前 300 行）")
    lines.append("")
    lines.append("| raceId | 精灵 | 技能位 | 技能号 | 技能名 | SkillConfigXML | battleaction 模块 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in rows[:300]:
        lines.append("| %s | %s | %s | %s | %s | %s | %s |"
                     % (row["race_id"], row["pet"], row["field"], row["skill_id"],
                        (row["skill_name"] or "")[:24],
                        "有" if row["in_skillconfig_xml"] else "无",
                        "有" if row["in_battleaction"] else "无"))
    with open(os.path.join(SURVEY, "灵初技能覆盖.md"), "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    print("写出 灵初技能覆盖.json 与 灵初技能覆盖.md")


if __name__ == "__main__":
    main()
