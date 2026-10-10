"""全局扫描：找出「真在算数」的类/方法，以及引用技能号又带算术的方法。

用法：
    PYTHONUTF8=1 python .survey/calcscan.py [--workers 4]

判定思路：客户端的战斗表现代码里极少有乘除；真正的伤害/状态结算会出现
multiply / divide / subtract 等算术指令，并且常伴随 pushdouble 常量或
「伤害」「倍率」这类字符串。本脚本按类汇总算术指令数，按模块输出排行。

输出：.survey/计算类扫描.json、.survey/计算类扫描.md
"""
import argparse
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcError, AbcFile  # noqa: E402
from aoqi_client.avm import AvmError, disassemble  # noqa: E402
from aoqi_client.swf import SwfError, abc_blocks  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"

MUL = ("multiply", "multiply_i", "divide", "modulo")
SUB = ("subtract", "subtract_i")
ADD = ("add", "add_i", "increment", "increment_i", "inclocal", "inclocal_i")
CMP = ("lessthan", "greaterthan", "iflt", "ifgt", "ifle", "ifge", "ifeq", "ifne",
       "equals", "strictlyequals")
NUMERIC_KEYWORDS = ("伤害", "倍率", "暴击", "格挡", "闪避", "破击", "结算", "防御", "攻击",
                    "生命", "气势", "预演", "模拟", "命中", "减免", "加成", "公式")
SKILL_ID_RE = re.compile(r"^[1289]\d{5}$")


def analyse(path):
    """单个 SWF：按类汇总算术指令。"""
    with open(path, "rb") as stream:
        data = stream.read()
    out = []
    try:
        blocks = abc_blocks(data)
    except SwfError:
        return out
    for block in blocks:
        try:
            abc = AbcFile(block)
        except AbcError:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            cname = abc.name(ins["name"])
            if not cname:
                continue
            counts = {"ins": 0, "mul": 0, "sub": 0, "add": 0, "cmp": 0, "pushnum": 0,
                      "call": 0, "getprop": 0, "setprop": 0}
            strings, numbers, skill_ids, methods = set(), set(), set(), 0
            for trait in list(ins["traits"]) + list(cl["traits"]):
                idx = trait.get("method")
                if idx is None:
                    continue
                code = abc.bodies.get(idx)
                if code is None:
                    continue
                methods += 1
                tname = abc.name(trait["name"])
                try:
                    ops = disassemble(code)
                except AvmError:
                    continue
                counts["ins"] += len(ops)
                for _pos, op, margs in ops:
                    if op in MUL:
                        counts["mul"] += 1
                    elif op in SUB:
                        counts["sub"] += 1
                    elif op in ADD:
                        counts["add"] += 1
                    elif op in CMP:
                        counts["cmp"] += 1
                    elif op == "pushstring":
                        text = abc.strings[margs[0]]
                        if text:
                            strings.add(text[:80])
                            if SKILL_ID_RE.match(text):
                                skill_ids.add(text)
                    elif op in ("pushint", "pushuint"):
                        counts["pushnum"] += 1
                        numbers.add(abc.ints[margs[0]] if op == "pushint" else abc.uints[margs[0]])
                    elif op == "pushdouble":
                        counts["pushnum"] += 1
                        numbers.add(abc.doubles[margs[0]])
                    elif op.startswith("call"):
                        counts["call"] += 1
                    elif op in ("getproperty", "getlex", "getsuper"):
                        counts["getprop"] += 1
                    elif op in ("setproperty", "initproperty"):
                        counts["setprop"] += 1
            keyword_hits = sorted({s for s in strings if any(w in s for w in NUMERIC_KEYWORDS)})
            out.append({"class": cname, "methods": methods, "counts": counts,
                        "skill_ids": sorted(skill_ids),
                        "numbers": sorted(numbers)[:40],
                        "keyword_strings": keyword_hits[:20],
                        "sample_strings": sorted(m for m in strings if not m.isdigit())[:30]})
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--cache", default=CACHE)
    args = parser.parse_args()

    census = json.load(open(os.path.join(SURVEY, "技能代码清单.json"), encoding="utf-8"))
    tasks = [(k, os.path.join(args.cache, *("%s~%s.swf" % (k, v["version"])).split("/")))
             for k, v in census.items() if "error" not in v and v.get("class_count")]
    tasks = [(k, p) for k, p in tasks if os.path.exists(p)]
    print("扫描 %d 个模块" % len(tasks))

    result = {}
    # 说明：本机沙箱禁止子进程命名管道，ProcessPoolExecutor 不可用，改为顺序扫描。
    for index, (key, path) in enumerate(tasks, 1):
        result[key] = analyse(path)
        if index % 20 == 0:
            print("  已扫描 %d/%d" % (index, len(tasks)))

    with open(os.path.join(SURVEY, "计算类扫描.json"), "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1)

    # 排行：带中文战斗关键字、或乘除较多的类
    ranked = []
    for key, rows in result.items():
        for row in rows:
            c = row["counts"]
            score = c["mul"] * 3 + c["sub"] * 2 + len(row["keyword_strings"]) * 5
            if row["keyword_strings"] or c["mul"] >= 8:
                ranked.append((score, key, row))
    ranked.sort(key=lambda item: -item[0])
    lines = ["# 计算类扫描（哪些类里真的在做算术）", "",
             "由 `.survey/calcscan.py` 生成。分数 = 乘法×3 + 减法×2 + 战斗关键字字符串×5。", "",
             "| 分数 | 模块 | 类 | 方法 | 乘 | 除/模 | 减 | 加 | 比较 | 数字常量 | 关键字字符串 | 技能号 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for score, key, row in ranked[:400]:
        c = row["counts"]
        lines.append("| %d | `%s` | `%s` | %d | %d | %d | %d | %d | %d | %d | %s | %s |"
                     % (score, key, row["class"], row["methods"], c["mul"], 0, c["sub"], c["add"],
                        c["cmp"], c["pushnum"],
                        "、".join(row["keyword_strings"][:4]) or "",
                        "、".join(row["skill_ids"][:4]) or ""))
    with open(os.path.join(SURVEY, "计算类扫描.md"), "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    print("写出 计算类扫描.json 与 计算类扫描.md；候选 %d 个类" % len(ranked))


if __name__ == "__main__":
    main()
