"""反汇编任意模块、任意类、任意方法（在 .survey/ctor.py 的基础上扩展）。

用法：
    PYTHONUTF8=1 python .survey/asm.py classes <模块键> [正则]
    PYTHONUTF8=1 python .survey/asm.py class   <模块键> <类名>
    PYTHONUTF8=1 python .survey/asm.py method  <模块键> <类名> <方法名>
    PYTHONUTF8=1 python .survey/asm.py strings <模块键> [正则]
    PYTHONUTF8=1 python .survey/asm.py cinit   <模块键> <类名>
    PYTHONUTF8=1 python .survey/asm.py search  <正则> [--modules m1,m2] [--limit 60]
        —— 全模块搜索「类名 / 方法名 / 字符串池」命中正则的条目
    PYTHONUTF8=1 python .survey/asm.py arith   <模块键> <类名> <方法名>
        —— 统计方法体里的算术/调用指令数，判断是不是真在算

模块键 = cache/play 下的相对路径（去掉版本号），例如 battle/battle、library/interfaces。
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcError, AbcFile  # noqa: E402
from aoqi_client.avm import AvmError, disassemble, evaluate_cinit  # noqa: E402
from aoqi_client.swf import SwfError, abc_blocks  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
ARITH_OPS = ("add", "subtract", "multiply", "divide", "modulo", "negate", "increment",
             "decrement", "inclocal", "declocal", "add_i", "subtract_i", "multiply_i",
             "negate_i", "increment_i", "decrement_i", "inclocal_i", "declocal_i",
             "bitand", "bitor", "bitxor", "lshift", "rshift", "urshift",
             "lessthan", "greaterthan", "equals", "iflt", "ifgt", "ifle", "ifge", "ifeq", "ifne",
             "convert_i", "convert_d", "convert_s", "convert_b", "convert_u",
             "coerce", "coerce_a", "coerce_s", "coerce_i", "coerce_d")


def latest_files(root):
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


def module_path(key, cache=CACHE):
    files = latest_files(cache)
    if key in files:
        return files[key][0]
    raise SystemExit("没有这个模块键：%s" % key)


def load(key, cache=CACHE):
    """返回 [(AbcFile, ...)]。"""
    data = open(module_path(key, cache), "rb").read()
    out = []
    for block in abc_blocks(data):
        try:
            out.append(AbcFile(block))
        except AbcError:
            continue
    return out


def arg_text(abc, op, args):
    if op == "pushstring":
        return repr(abc.strings[args[0]])
    if op == "pushint":
        return repr(abc.ints[args[0]])
    if op == "pushuint":
        return repr(abc.uints[args[0]])
    if op == "pushdouble":
        return repr(abc.doubles[args[0]])
    if op in ("getproperty", "setproperty", "initproperty", "getlex", "findproperty",
              "findpropstrict", "getsuper", "setsuper", "getslot", "setslot",
              "callproperty", "callproplex", "constructprop", "getlocal", "setlocal"):
        if op in ("getlocal", "setlocal"):
            return str(args[0])
        return abc.name(args[0]) if args else ""
    return " ".join(str(a) for a in args)


def find_class(abcs, cls_name):
    for abc in abcs:
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) == cls_name:
                return abc, ins, cl
    return None, None, None


def trait_rows(abc, ins):
    rows = []
    for trait in ins["traits"]:
        kind = trait["kind"]
        rows.append({"name": abc.name(trait["name"]), "kind": kind,
                     "method": trait.get("method"),
                     "type": abc.name(trait.get("type", 0)) if trait.get("type") else ""})
    return rows


KIND_NAME = {0: "slot", 1: "method", 2: "getter", 3: "setter", 4: "class", 5: "function", 6: "const"}


def cmd_classes(args):
    abcs = load(args.key, args.cache)
    pat = re.compile(args.pattern, re.I) if args.pattern else None
    names = []
    for abc in abcs:
        for ins in abc.instances:
            name = abc.name(ins["name"])
            if name and (pat is None or pat.search(name)):
                names.append(name)
    for name in sorted(set(names)):
        print(name)
    print("---- %d 个类（%d 个 ABC 块）" % (len(set(names)), len(abcs)))


def cmd_class(args):
    abcs = load(args.key, args.cache)
    abc, ins, cl = find_class(abcs, args.cls)
    if abc is None:
        raise SystemExit("没找到类 %s" % args.cls)
    print("== %s（%s）" % (args.cls, args.key))
    print("实例构造 iinit=%s，静态构造 cinit=%s" % (ins["iinit"], cl["cinit"]))
    print("traits：")
    for row in trait_rows(abc, ins):
        print("  %-8s %-40s method=%s type=%s"
              % (KIND_NAME.get(row["kind"], row["kind"]), row["name"], row["method"], row["type"]))
    print("类 traits：")
    for row in trait_rows(abc, {"traits": cl["traits"]}):
        print("  %-8s %-40s method=%s" % (KIND_NAME.get(row["kind"], row["kind"]), row["name"], row["method"]))


def _disasm(abc, method_index, limit):
    code = abc.bodies.get(method_index)
    if code is None:
        print("  （没有方法体，可能是接口/原生方法）")
        return []
    rows = []
    try:
        for pos, op, margs in disassemble(code)[:limit]:
            rows.append((pos, op, margs))
    except AvmError as exc:
        print("  反汇编中断：%s" % exc)
    return rows


def cmd_method(args):
    abcs = load(args.key, args.cache)
    abc, ins, cl = find_class(abcs, args.cls)
    if abc is None:
        raise SystemExit("没找到类 %s" % args.cls)
    target = None
    for trait in list(ins["traits"]) + list(cl["traits"]):
        if abc.name(trait["name"]) == args.method and trait.get("method") is not None:
            target = trait["method"]
            break
    if target is None:
        raise SystemExit("类 %s 里没有方法 %s" % (args.cls, args.method))
    rows = _disasm(abc, target, args.limit)
    print("== %s::%s（方法 %d，%d 条指令）" % (args.cls, args.method, target, len(rows)))
    for pos, op, margs in rows:
        print("%6d  %-18s %s" % (pos, op, arg_text(abc, op, margs)))


def cmd_cinit(args):
    abcs = load(args.key, args.cache)
    abc, ins, cl = find_class(abcs, args.cls)
    if abc is None:
        raise SystemExit("没找到类 %s" % args.cls)
    try:
        props = evaluate_cinit(abc, cl["cinit"])
    except Exception as exc:
        raise SystemExit("cinit 求值失败：%s: %s" % (type(exc).__name__, exc))
    print(json.dumps(_plain(props), ensure_ascii=False, indent=1)[:20000])


def _plain(value):
    """把 Call/Ref 之类不可序列化的对象降级成字符串。"""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (int, float, bool, str)) or value is None:
        return value
    return repr(value)


def cmd_strings(args):
    abcs = load(args.key, args.cache)
    pat = re.compile(args.pattern) if args.pattern else None
    seen = set()
    for abc in abcs:
        for text in abc.strings:
            if not text or text in seen:
                continue
            if pat is None or pat.search(text):
                seen.add(text)
                print(text[:300])
    print("---- %d 条" % len(seen))


def cmd_search(args):
    pat = re.compile(args.pattern, re.I)
    keys = args.modules.split(",") if args.modules else None
    result = json.load(open(os.path.join(SURVEY, "技能代码清单.json"), encoding="utf-8"))
    shown = 0
    for key in sorted(result):
        if keys and key not in keys:
            continue
        item = result[key]
        for kind in ("classes", "methods", "skill_id_strings"):
            for text in item.get(kind, []):
                if pat.search(text):
                    print("[%s] %-10s %s" % (key, kind, text[:200]))
                    shown += 1
                    if shown >= args.limit:
                        print("---- 到上限 %d 条" % args.limit)
                        return
        for word, samples in (item.get("keyword_hits") or {}).items():
            for text in samples:
                if pat.search(text):
                    print("[%s] 字符串池%s %s" % (key, word, text[:200]))
                    shown += 1
                    if shown >= args.limit:
                        print("---- 到上限 %d 条" % args.limit)
                        return
    print("---- 共 %d 条" % shown)


def cmd_arith(args):
    abcs = load(args.key, args.cache)
    abc, ins, cl = find_class(abcs, args.cls)
    if abc is None:
        raise SystemExit("没找到类 %s" % args.cls)
    rows = []
    for trait in list(ins["traits"]) + list(cl["traits"]):
        if trait.get("method") is None:
            continue
        name = abc.name(trait["name"]) or "(cinit/iinit)"
        if args.method and name != args.method:
            continue
        code = abc.bodies.get(trait["method"])
        if code is None:
            continue
        try:
            ops = disassemble(code)
        except AvmError as exc:
            rows.append((name, -1, -1, "反汇编中断：%s" % exc))
            continue
        counts = {}
        for _pos, op, _a in ops:
            counts[op] = counts.get(op, 0) + 1
        arith = sum(v for k, v in counts.items() if k in ARITH_OPS)
        calls = sum(v for k, v in counts.items() if k.startswith("call"))
        gets = sum(v for k, v in counts.items() if k in ("getproperty", "getlex", "getsuper"))
        rows.append((name, len(ops), arith, "算术 %d，调用 %d，取属性 %d" % (arith, calls, gets)))
    for name, n, arith, note in rows:
        print("  %-44s 指令 %-6s %s" % (name, n, note))


def cmd_grepstr(args):
    """在全部已下载模块的完整字符串池里搜正则（不是只搜样本）。"""
    pat = re.compile(args.pattern)
    record = json.load(open(os.path.join(SURVEY, "下载记录.json"), encoding="utf-8"))
    keys = sorted(record.get("modules", {}))
    if args.modules:
        want = set(args.modules.split(","))
        keys = [k for k in keys if k in want]
    shown = 0
    hits_by_module = {}
    for key in keys:
        try:
            abcs = load(key, args.cache)
        except Exception:
            continue
        for abc in abcs:
            for text in abc.strings:
                if text and pat.search(text):
                    hits_by_module.setdefault(key, set()).add(text[:200])
    for key in sorted(hits_by_module):
        for text in sorted(hits_by_module[key]):
            print("[%s] %s" % (key, text))
            shown += 1
    print("---- 命中 %d 条，涉及 %d 个模块" % (shown, len(hits_by_module)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", default=CACHE)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("classes"); p.add_argument("key"); p.add_argument("pattern", nargs="?")
    p.set_defaults(func=cmd_classes)
    p = sub.add_parser("class"); p.add_argument("key"); p.add_argument("cls")
    p.set_defaults(func=cmd_class)
    p = sub.add_parser("method"); p.add_argument("key"); p.add_argument("cls"); p.add_argument("method")
    p.add_argument("--limit", type=int, default=4000)
    p.set_defaults(func=cmd_method)
    p = sub.add_parser("strings"); p.add_argument("key"); p.add_argument("pattern", nargs="?")
    p.set_defaults(func=cmd_strings)
    p = sub.add_parser("cinit"); p.add_argument("key"); p.add_argument("cls")
    p.set_defaults(func=cmd_cinit)
    p = sub.add_parser("search"); p.add_argument("pattern")
    p.add_argument("--modules"); p.add_argument("--limit", type=int, default=60)
    p.set_defaults(func=cmd_search)
    p = sub.add_parser("arith"); p.add_argument("key"); p.add_argument("cls")
    p.add_argument("method", nargs="?")
    p.set_defaults(func=cmd_arith)
    p = sub.add_parser("grepstr"); p.add_argument("pattern"); p.add_argument("--modules")
    p.set_defaults(func=cmd_grepstr)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
