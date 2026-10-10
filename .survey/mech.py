"""读客户端 ActionScript 字节码：列类 / 列方法 / 反汇编 / 按字符串常量反查。

战斗在服务端结算，客户端只回放战报，所以本次调研靠「哪个类哪个方法读了哪个字段」下结论。

用法（先 cd 到工作树根目录，PYTHONUTF8=1）：
    python .survey/mech.py classes <资源键> [名字子串]        列类名（可过滤）
    python .survey/mech.py traits  <资源键> <类名>            列字段与方法签名
    python .survey/mech.py methods <资源键> <类名>            列方法体大小（找大方法）
    python .survey/mech.py dis     <资源键> <类名> <方法名> [起始] [条数]   反汇编一个方法
    python .survey/mech.py cls     <资源键> <类名> [方法名子串]             反汇编该类全部（或匹配）方法
    python .survey/mech.py strref  <资源键> <子串> [上限]     哪些类的哪些方法引用了含该子串的字符串
    python .survey/mech.py numref  <资源键> <整数> [上限]     哪些类的方法里出现该整数常量

资源键是 cache/play 下的相对路径（去掉 ~版本号.swf），例如 battle/battle。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcFile, Reader  # noqa: E402
from aoqi_client.avm import OPS, AvmError, disassemble  # noqa: E402
from aoqi_client.swf import abc_blocks  # noqa: E402

CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
_OPNAME = ("getproperty", "setproperty", "initproperty", "deleteproperty", "getsuper", "setsuper",
           "getlex", "findproperty", "findpropstrict", "callproperty", "callproplex", "callsuper",
           "callsupervoid", "callpropvoid", "getdescendants", "coerce", "istype", "astype",
           "constructprop", "getslot", "setslot", "newfunction", "newclass", "newcatch")

# avm.OPS 里没有 debug/debugline/debugfile（0xef/0xf0/0xf1），遇到就抛 AvmError。
# 自己的反汇编器把这三个当注释跳过，其余指令仍严格照 avm.OPS 解（不改 aoqi_client）。
_DEBUG_OPS = {0xEF: "debug", 0xF0: "debugline", 0xF1: "debugfile"}


def disassemble_tolerant(code):
    """同 avm.disassemble，但跳过 debug/debugline/debugfile 并记下来。"""
    r = Reader(code)
    out = []
    while r.pos < len(code):
        pos = r.pos
        op = r.u8()
        if op in _DEBUG_OPS:
            name = _DEBUG_OPS[op]
            if op == 0xEF:
                kind = r.u8()
                index = r.u30()
                reg = r.u8()
                extra = r.u30()
                out.append((pos, name, [kind, index, reg, extra]))
            else:
                out.append((pos, name, [r.u30()]))
            continue
        if op not in OPS:
            raise AvmError("未知操作码 0x%02x @%d" % (op, pos))
        name, fmt = OPS[op]
        args = []
        if fmt == "S":
            args.append(r.s24())
            n = r.u30()
            args += [r.s24() for _ in range(n + 1)]
        else:
            for f in fmt:
                args.append(r.u30() if f == "u" else r.s24() if f == "s" else r.u8())
        out.append((pos, name, args))
    return out


def resource_path(key):
    from inventory import latest_files
    files = latest_files(CACHE)
    if key in files:
        return files[key][0]
    for name, (path, _ver) in files.items():
        if name.endswith("/" + key) or name == key:
            return path
    raise SystemExit("没有这个资源键：%s\n可选：%s" % (key, "、".join(sorted(files))))


def load(key):
    path = resource_path(key)
    with open(path, "rb") as stream:
        data = stream.read()
    out = []
    for block in abc_blocks(data):
        try:
            out.append(AbcFile(block))
        except Exception as exc:  # ABC 损坏时跳过该块
            print("（第 %d 个 ABC 块解析失败：%s）" % (len(out), exc))
    return path, out


def classes(key, needle=""):
    path, abcs = load(key)
    names = []
    for abc in abcs:
        for ins in abc.instances:
            name = abc.name(ins["name"])
            if name and (not needle or needle in name):
                names.append(name)
    print("%s：%d 个类（ABC 块 %d）" % (os.path.basename(path), len(names), len(abcs)))
    for name in sorted(set(names)):
        print("  " + name)


def _find(abc, cls_name):
    for ins, cl in zip(abc.instances, abc.classes):
        if abc.name(ins["name"]) == cls_name:
            return ins, cl
    return None, None


def methods_of(abc, cls_name):
    """[(方法名, 方法体长度 或 None, 方法索引, 来源)]，按名字排序。"""
    ins, cl = _find(abc, cls_name)
    if ins is None:
        return None
    out = []
    for label, traits in (("实例", ins["traits"]), ("类", cl["traits"])):
        for trait in traits:
            if "method" not in trait:
                continue
            name = abc.name(trait["name"]) or "<匿名>"
            body = abc.bodies.get(trait["method"])
            out.append((name, None if body is None else len(body), trait["method"], label))
    for label, index in (("构造 iinit", ins["iinit"]), ("构造 cinit", cl["cinit"])):
        body = abc.bodies.get(index)
        out.append((label, None if body is None else len(body), index, "构造"))
    out.sort(key=lambda item: (-(item[1] or 0), item[0]))
    return ins, cl, out


def traits(key, cls_name):
    path, abcs = load(key)
    for abc in abcs:
        ins, cl = _find(abc, cls_name)
        if ins is None:
            continue
        print("== %s（%s）" % (cls_name, os.path.basename(path)))
        for label, items in (("实例字段", ins["traits"]), ("类字段", cl["traits"])):
            fields = [t for t in items if t["kind"] in (0, 6)]
            if fields:
                print("  %s：" % label)
                for t in fields:
                    print("    %-28s 类型 %s" % (abc.name(t["name"]), abc.name(t.get("type", 0)) or "?"))
        print("  接口：%s" % "、".join(abc.name(i) for i in (ins.get("interfaces") or [])))
        _, _, ms = methods_of(abc, cls_name)
        print("  方法（按方法体大小）：")
        for name, size, index, src in ms:
            print("    %-34s %-8s %s" % (name, "-" if size is None else size, src))
        return
    print("没有找到类 %s（%s）" % (cls_name, os.path.basename(path)))


def _fmt(abc, op, args):
    if op == "pushstring":
        return repr(abc.strings[args[0]])
    if op == "pushint":
        return repr(abc.ints[args[0]])
    if op == "pushuint":
        return repr(abc.uints[args[0]])
    if op == "pushdouble":
        return repr(abc.doubles[args[0]])
    if op in ("getlocal", "setlocal", "getlocal0", "getlocal1", "getlocal2", "getlocal3",
              "setlocal0", "setlocal1", "setlocal2", "setlocal3"):
        return " ".join(str(a) for a in args)
    if op in _OPNAME:
        name = abc.name(args[0]) if args else ""
        rest = " ".join(str(a) for a in args[1:])
        return ("%s %s" % (name, rest)).strip()
    return " ".join(str(a) for a in args)


def dis(key, cls_name, method_name=None, start=0, count=400):
    path, abcs = load(key)
    for abc in abcs:
        ins, cl = _find(abc, cls_name)
        if ins is None:
            continue
        _, _, ms = methods_of(abc, cls_name)
        for name, size, index, src in ms:
            if method_name is not None and name != method_name:
                continue
            body = abc.bodies.get(index)
            print("===== %s.%s（%s，方法体 %s 字节）" % (cls_name, name, src,
                                                        "-" if body is None else len(body)))
            if body is None:
                continue
            try:
                ops = disassemble_tolerant(body)
            except AvmError as exc:
                print("  反汇编中断：%s" % exc)
                continue
            print("  参数名：%s" % (abc.methods[index]["param_names"] or "（无）"))
            for pos, op, args in ops[start:start + count]:
                print("%7d  %-18s %s" % (pos, op, _fmt(abc, op, args)))
            if start + count < len(ops):
                print("  …（共 %d 条指令，已显示 %d–%d）" % (len(ops), start, start + count))
            print()
        return
    print("没有找到类 %s（%s）" % (cls_name, os.path.basename(path)))


def strref(key, needle, limit=60):
    """哪些类的哪些方法引用了含 needle 的字符串常量。"""
    path, abcs = load(key)
    hits = []
    for abc in abcs:
        index_by_string = {}
        for i, text in enumerate(abc.strings):
            if text and needle in text:
                index_by_string[i] = text
        if not index_by_string:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            cls_name = abc.name(ins["name"]) or "<匿名类>"
            for label, traits in (("实例", ins["traits"]), ("类", cl["traits"])):
                for trait in traits:
                    if "method" not in trait:
                        continue
                    body = abc.bodies.get(trait["method"])
                    if body is None:
                        continue
                    found = _strings_in(abc, body, index_by_string)
                    if found:
                        hits.append((cls_name, abc.name(trait["name"]) or "<匿名>", found))
            for label, index in (("iinit", ins["iinit"]), ("cinit", cl["cinit"])):
                body = abc.bodies.get(index)
                if body is None:
                    continue
                found = _strings_in(abc, body, index_by_string)
                if found:
                    hits.append((cls_name, label, found))
    print("%s：含「%s」的字符串 %d 个，命中 %d 处" % (os.path.basename(path), needle,
                                                    _count_strings(abcs, needle), len(hits)))
    for cls_name, method, found in hits[:limit]:
        print("  %-34s %-30s %s" % (cls_name, method, " ｜ ".join(repr(t)[:60] for t in found[:3])))
    if len(hits) > limit:
        print("  …（还有 %d 处）" % (len(hits) - limit))


def _count_strings(abcs, needle):
    seen = set()
    for abc in abcs:
        for text in abc.strings:
            if text and needle in text:
                seen.add(text)
    return len(seen)


def _strings_in(abc, body, index_by_string):
    out = []
    try:
        ops = disassemble_tolerant(body)
    except AvmError:
        return out
    for _pos, op, args in ops:
        if op == "pushstring" and args[0] in index_by_string:
            text = index_by_string[args[0]]
            if text not in out:
                out.append(text)
    return out


def propref(key, needle, limit=80):
    """哪些类的哪些方法引用了名字含 needle 的**属性/方法名**（multiname，不是 pushstring）。"""
    path, abcs = load(key)
    hits = []
    for abc in abcs:
        want = set()
        for i in range(len(abc.multinames)):
            name = abc.name(i)
            if name and needle in name:
                want.add(i)
        if not want:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            cls_name = abc.name(ins["name"]) or "<匿名类>"
            items = [(t, abc.name(t["name"]), t.get("method"))
                     for t in list(ins["traits"]) + list(cl["traits"]) if "method" in t]
            items.append((None, "iinit", ins["iinit"]))
            items.append((None, "cinit", cl["cinit"]))
            for _t, mname, index in items:
                body = abc.bodies.get(index)
                if body is None:
                    continue
                found = _props_in(abc, body, want)
                if found:
                    hits.append((cls_name, mname or "<匿名>", found))
    print("%s：名字含「%s」的属性/方法名 %d 个，命中 %d 个方法"
          % (os.path.basename(path), needle, _count_multinames(abcs, needle), len(hits)))
    for cls_name, method, found in hits[:limit]:
        print("  %-34s %-30s %s" % (cls_name, method, " ｜ ".join(sorted(set(found))[:6])))
    if len(hits) > limit:
        print("  …（还有 %d 处）" % (len(hits) - limit))


def _count_multinames(abcs, needle):
    seen = set()
    for abc in abcs:
        for i in range(len(abc.multinames)):
            name = abc.name(i)
            if name and needle in name:
                seen.add(name)
    return len(seen)


def _props_in(abc, body, want):
    out = []
    try:
        ops = disassemble_tolerant(body)
    except AvmError:
        return out
    for _pos, op, args in ops:
        if op in _OPNAME and args and args[0] in want:
            name = abc.name(args[0])
            if name not in out:
                out.append(name)
    return out


def numref(key, value, limit=60):
    path, abcs = load(key)
    hits = []
    for abc in abcs:
        idx = {i for i, v in enumerate(abc.ints) if v == value}
        idx |= {i for i, v in enumerate(abc.uints) if v == value}
        didx = {i for i, v in enumerate(abc.doubles) if v == value}
        if not idx and not didx:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            cls_name = abc.name(ins["name"]) or "<匿名类>"
            for label, traits in (("实例", ins["traits"]), ("类", cl["traits"])):
                for trait in traits:
                    if "method" not in trait:
                        continue
                    body = abc.bodies.get(trait["method"])
                    if body is None:
                        continue
                    if _has_number(abc, body, idx, didx):
                        hits.append((cls_name, abc.name(trait["name"]) or "<匿名>"))
    print("%s：常量 %s 命中 %d 个方法" % (os.path.basename(path), value, len(hits)))
    for cls_name, method in hits[:limit]:
        print("  %-34s %s" % (cls_name, method))
    if len(hits) > limit:
        print("  …（还有 %d 处）" % (len(hits) - limit))


def _has_number(abc, body, idx, didx):
    try:
        ops = disassemble_tolerant(body)
    except AvmError:
        return False
    for _pos, op, args in ops:
        if op in ("pushint", "pushuint") and args[0] in idx:
            return True
        if op == "pushdouble" and args[0] in didx:
            return True
    return False


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    cmd, key = sys.argv[1], sys.argv[2]
    rest = sys.argv[3:]
    if cmd == "classes":
        classes(key, rest[0] if rest else "")
    elif cmd == "traits":
        traits(key, rest[0])
    elif cmd == "methods":
        path, abcs = load(key)
        for abc in abcs:
            got = methods_of(abc, rest[0])
            if got:
                ins, cl, ms = got
                print("== %s（%s）" % (rest[0], os.path.basename(path)))
                for name, size, index, src in ms:
                    print("  %-34s %-8s %s" % (name, "-" if size is None else size, src))
                return
        print("没有找到类 %s" % rest[0])
    elif cmd == "dis":
        dis(key, rest[0], rest[1] if len(rest) > 1 else None,
            int(rest[2]) if len(rest) > 2 else 0, int(rest[3]) if len(rest) > 3 else 400)
    elif cmd == "cls":
        path, abcs = load(key)
        for abc in abcs:
            got = methods_of(abc, rest[0])
            if not got:
                continue
            ins, cl, ms = got
            needle = rest[1] if len(rest) > 1 else None
            for name, size, index, src in ms:
                if needle and needle not in name:
                    continue
                dis(key, rest[0], name)
            return
        print("没有找到类 %s" % rest[0])
    elif cmd == "strref":
        strref(key, rest[0], int(rest[1]) if len(rest) > 1 else 60)
    elif cmd == "propref":
        propref(key, rest[0], int(rest[1]) if len(rest) > 1 else 80)
    elif cmd == "numref":
        numref(key, int(rest[0]), int(rest[1]) if len(rest) > 1 else 60)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
