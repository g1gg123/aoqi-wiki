# -*- coding: utf-8 -*-
"""扩展版 ABC 解析：比 aoqi_client.abc 多保留 script（包级）traits，便于反查
包级函数（如 encryptByteArray / getMyNextSeq）与常量表；另外认识 flascc（Alchemy）
编译产物里的内存读写指令 li8/li16/li32/lf32/lf64/si8/si16/si32/sf32/sf64/sxi1/sxi8/sxi16。

本文件从主仓库 `tmp/re-uplink/abcx.py` 复制而来，只改了仓库根目录的定位方式与文档里的用法路径。
命令行入口见 `tools/uplink/abc_dump.py`（额外支持 dumpclass / locals）。

用法（作为库）：
    import abcx
    for abc, cname, ins, cl in abcx.iter_classes(swf_bytes): ...
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client import avm, swf


class AbcError(Exception):
    pass


# 仓库里的 avm.OPS 缺少内存直读直写指令（flascc/CModule 编译产物里常见）
EXTRA_OPS = {
    0x33: ("li8", ""), 0x34: ("li16", ""), 0x35: ("li32", ""),
    0x36: ("lf32", ""), 0x37: ("lf64", ""),
    0x38: ("si8", "u"), 0x39: ("si16", "u"), 0x3A: ("si32", ""),
    0x3B: ("sf32", ""), 0x3C: ("sf64", ""),
    0x3D: ("sxi1", ""), 0x3E: ("sxi8", ""), 0x3F: ("sxi16", ""),
}
OPS = dict(avm.OPS)
OPS.update(EXTRA_OPS)


def disassemble(code):
    """同 avm.disassemble，但认识 li8/si8 等内存指令。"""
    r = Reader(code)
    out = []
    while r.pos < len(code):
        pos = r.pos
        op = r.u8()
        if op not in OPS:
            raise AbcError("未知操作码 0x%02x @%d" % (op, pos))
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


class Reader:
    def __init__(self, data, pos=0):
        self.data = data
        self.pos = pos

    def take(self, n):
        if self.pos + n > len(self.data):
            raise IndexError("读取越界")
        v = self.data[self.pos:self.pos + n]
        self.pos += n
        return v

    def u8(self):
        return self.take(1)[0]

    def u16(self):
        return struct.unpack("<H", self.take(2))[0]

    def s24(self):
        return int.from_bytes(self.take(3), "little", signed=True)

    def u30(self):
        result = 0
        for i in range(5):
            b = self.u8()
            result |= (b & 0x7F) << (7 * i)
            if not b & 0x80:
                break
        return result & 0xFFFFFFFF

    def s32(self):
        v = self.u30()
        return v - (1 << 32) if v & 0x80000000 else v

    def d64(self):
        return struct.unpack("<d", self.take(8))[0]


class AbcFile(object):
    def __init__(self, data):
        self.data = data
        self._parse(Reader(data))

    def _pool(self, r, read, default):
        n = r.u30()
        return [default] + [read() for _ in range(max(n - 1, 0))]

    def _parse(self, r):
        r.u16()
        r.u16()
        self.ints = self._pool(r, r.s32, 0)
        self.uints = self._pool(r, r.u30, 0)
        self.doubles = self._pool(r, r.d64, float("nan"))
        self.strings = self._pool(r, lambda: r.take(r.u30()).decode("utf-8", "replace"), None)
        self.namespaces = self._pool(r, lambda: (r.u8(), r.u30()), None)
        self.nssets = self._pool(r, lambda: [r.u30() for _ in range(r.u30())], None)
        self.multinames = self._pool(r, lambda: self._multiname(r), None)

        self.methods = []
        for _ in range(r.u30()):
            pc = r.u30()
            r.u30()
            for _ in range(pc):
                r.u30()
            r.u30()
            flags = r.u8()
            if flags & 0x08:
                for _ in range(r.u30()):
                    r.u30()
                    r.u8()
            names = []
            if flags & 0x80:
                names = [self.strings[r.u30()] for _ in range(pc)]
            self.methods.append({"param_count": pc, "param_names": names})

        for _ in range(r.u30()):
            r.u30()
            for _ in range(r.u30() * 2):
                r.u30()

        count = r.u30()
        self.instances = []
        for _ in range(count):
            name = r.u30()
            r.u30()
            flags = r.u8()
            if flags & 0x08:
                r.u30()
            for _ in range(r.u30()):
                r.u30()
            iinit = r.u30()
            self.instances.append({"name": name, "iinit": iinit, "traits": self._traits(r)})
        self.classes = []
        for _ in range(count):
            cinit = r.u30()
            self.classes.append({"cinit": cinit, "traits": self._traits(r)})

        self.scripts = []
        for _ in range(r.u30()):
            init = r.u30()
            self.scripts.append({"init": init, "traits": self._traits(r)})

        self.bodies = {}
        for _ in range(r.u30()):
            method = r.u30()
            for _ in range(4):
                r.u30()
            code = r.take(r.u30())
            for _ in range(r.u30() * 5):
                r.u30()
            self._traits(r)
            self.bodies[method] = code

    def _multiname(self, r):
        kind = r.u8()
        if kind in (0x07, 0x0D):
            return ("QName", r.u30(), r.u30())
        if kind in (0x0F, 0x10):
            return ("RTQName", r.u30())
        if kind in (0x11, 0x12):
            return ("RTQNameL",)
        if kind in (0x09, 0x0E):
            return ("Multiname", r.u30(), r.u30())
        if kind in (0x1B, 0x1C):
            return ("MultinameL", r.u30())
        if kind == 0x1D:
            base = r.u30()
            return ("TypeName", base, [r.u30() for _ in range(r.u30())])
        raise AbcError("未知的 multiname 类型 0x%02x" % kind)

    def _traits(self, r):
        out = []
        for _ in range(r.u30()):
            t = {"name": r.u30()}
            kind = r.u8()
            k = kind & 0x0F
            t["kind"] = k
            if k in (0, 6):
                t["slot"] = r.u30()
                t["type"] = r.u30()
                t["vindex"] = r.u30()
                if t["vindex"]:
                    t["vkind"] = r.u8()
            elif k == 4:
                t["slot"] = r.u30()
                t["class"] = r.u30()
            elif k in (1, 2, 3, 5):
                r.u30()
                t["method"] = r.u30()
            else:
                raise AbcError("未知的 trait 类型 %d" % k)
            if kind & 0x40:
                for _ in range(r.u30()):
                    r.u30()
            out.append(t)
        return out

    def name(self, index):
        if not index or index >= len(self.multinames):
            return ""
        m = self.multinames[index]
        if m[0] == "QName":
            return self.strings[m[2]] or ""
        if m[0] in ("Multiname", "RTQName"):
            return self.strings[m[1]] or ""
        return ""

    def raw_name(self, index):
        if not index or index >= len(self.multinames):
            return "?"
        m = self.multinames[index]
        try:
            if m[0] == "QName":
                return "%s@%s" % (self.strings[m[2]], m[1])
            return "%s:%r" % (m[0], m[1:])
        except Exception:
            return repr(m)


def iter_classes(swf_bytes):
    for block in swf.abc_blocks(swf_bytes):
        abc = AbcFile(block)
        for ins, cl in zip(abc.instances, abc.classes):
            yield abc, abc.name(ins["name"]), ins, cl


def iter_funcs(swf_bytes):
    for block in swf.abc_blocks(swf_bytes):
        abc = AbcFile(block)
        for script in abc.scripts:
            for t in script["traits"]:
                if t["kind"] in (1, 5):
                    yield abc, abc.name(t["name"]), t["method"]


def fmt(abc, ins):
    op, args = ins[1], list(ins[2])
    # 注意：getslot/setslot 的操作数是**槽号**，不是 multiname 下标，不能拿去查名字
    if op in ("getslot", "setslot"):
        return "%4d  %-16s slot=%d" % (ins[0], op, args[0] if args else -1)
    named = {
        "getproperty", "setproperty", "initproperty", "callproperty", "callpropvoid",
        "callproplex", "constructprop", "getlex", "findpropstrict", "findproperty",
        "coerce", "astype", "istype", "getsuper", "setsuper",
        "deleteproperty", "callsuper", "callsupervoid", "constructsuper",
    }
    out = []
    if op in named and args:
        out.append("%s(%s)" % (args[0], abc.name(args[0]) or abc.raw_name(args[0])))
        out.extend(args[1:])
    elif op == "pushstring" and args:
        out.append(repr(abc.strings[args[0]]))
    elif op in ("pushint",) and args:
        out.append(str(abc.ints[args[0]]))
    elif op in ("pushuint",) and args:
        out.append(str(abc.uints[args[0]]))
    elif op == "pushdouble" and args:
        out.append(repr(abc.doubles[args[0]]))
    else:
        out.extend(args)
    return "%4d  %-16s %s" % (ins[0], op, " ".join(str(x) for x in out))


def find_method(abc, cname, mname):
    for ins, cl in zip(abc.instances, abc.classes):
        if abc.name(ins["name"]) != cname:
            continue
        for t in list(ins["traits"]) + list(cl["traits"]):
            if abc.name(t["name"]) == mname and "method" in t:
                return t["method"]
        return None
    return None


def main(argv):
    swf_path, cmd = argv[0], argv[1]
    words = [w.lower() for w in argv[2:]]
    data = open(swf_path, "rb").read()
    if cmd == "classes":
        for abc, cname, ins, cl in iter_classes(data):
            if words and not any(w in cname.lower() for w in words):
                continue
            print("类 %s" % (cname or "<匿名>"))
            for t in list(ins["traits"]) + list(cl["traits"]):
                n = abc.name(t["name"])
                if words and not any(w in n.lower() for w in words):
                    continue
                print("    %s kind=%d" % (n, t["kind"]))
    elif cmd == "funcs":
        for abc, fname, mi in iter_funcs(data):
            if words and not any(w in fname.lower() for w in words):
                continue
            m = abc.methods[mi]
            print("函数 %s (参数 %d: %s)" % (fname, m["param_count"], m["param_names"]))
            code = abc.bodies.get(mi)
            if code is None:
                print("    <无方法体>")
                continue
            for line in disassemble(code):
                print("    " + fmt(abc, line))
    elif cmd == "dump":
        cname = argv[2]
        mname = argv[3] if len(argv) > 3 else ""
        if cname.startswith("@"):
            for abc, fname, mi in iter_funcs(data):
                if fname == cname[1:]:
                    for line in disassemble(abc.bodies[mi]):
                        print(fmt(abc, line))
                    return 0
            print("没找到包级函数 %s" % cname[1:])
            return 1
        for abc, cname2, ins, cl in iter_classes(data):
            if cname2 != cname:
                continue
            mi = find_method(abc, cname, mname)
            if mi is None:
                print("类 %s 里没有方法 %s" % (cname, mname))
                return 1
            code = abc.bodies.get(mi)
            if code is None:
                print("无方法体")
                return 1
            for line in disassemble(code):
                print(fmt(abc, line))
            return 0
        print("没找到类 %s" % cname)
        return 1
    elif cmd == "consts":
        cname = argv[2]
        for abc, cname2, ins, cl in iter_classes(data):
            if cname2 != cname:
                continue
            try:
                vals = avm.evaluate_cinit(abc, cl["cinit"])
            except Exception as e:
                print("求值失败：%s" % e)
                return 1
            for k, v in vals.items():
                print("%s = %r" % (k, v))
            return 0
        print("没找到类 %s" % cname)
        return 1
    elif cmd == "strings":
        seen = set()
        for abc, cname, ins, cl in iter_classes(data):
            for s in abc.strings:
                if not s or s in seen:
                    continue
                if words and not any(w in s.lower() for w in words):
                    continue
                seen.add(s)
                print(s)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
