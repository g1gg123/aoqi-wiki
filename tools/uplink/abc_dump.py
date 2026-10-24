# -*- coding: utf-8 -*-
"""AVM2 反汇编命令行入口（只读调研工具）。

在 `abcx.py`（从主仓库 tmp/re-uplink/abcx.py 复制）之上补两个子命令：
    dumpclass <类名>        打印 iinit / cinit / 全部方法的反汇编
    locals <类名> <方法名>   打印方法体 trait 表（局部变量名与槽号）

用法：
    python tools/uplink/abc_dump.py <swf> funcs [关键字]
    python tools/uplink/abc_dump.py <swf> classes [关键字]
    python tools/uplink/abc_dump.py <swf> dump <类名|@包级函数名> <方法名>
    python tools/uplink/abc_dump.py <swf> dumpclass <类名> [方法名关键字]
    python tools/uplink/abc_dump.py <swf> locals <类名> <方法名>
    python tools/uplink/abc_dump.py <swf> consts <类名>
    python tools/uplink/abc_dump.py <swf> strings [关键字]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import abcx  # noqa: E402
from aoqi_client import swf  # noqa: E402


class AbcFileWithBodyTraits(abcx.AbcFile):
    """额外记录每个方法体自己的 trait 表（局部变量名就写在这里）。"""

    def __init__(self, data):
        self.body_trait_log = []
        abcx.AbcFile.__init__(self, data)

    def _parse(self, r):
        # 复刻 abcx.AbcFile._parse，唯一区别是方法体 trait 存下来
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
            self.body_trait_log.append((method, self._traits(r)))
            self.bodies[method] = code


def iter_classes2(swf_bytes):
    for block in swf.abc_blocks(swf_bytes):
        abc = AbcFileWithBodyTraits(block)
        for ins, cl in zip(abc.instances, abc.classes):
            yield abc, abc.name(ins["name"]), ins, cl


def _dump_body(abc, name, mi, out):
    code = abc.bodies.get(mi)
    if code is None:
        out.append("  %-24s 无方法体" % name)
        return
    out.append("  ==== %s (方法号 %d) ====" % (name, mi))
    for line in abcx.disassemble(code):
        out.append("    " + abcx.fmt(abc, line))


def main(argv):
    if len(argv) < 2:
        sys.stdout.write(__doc__)
        return 2
    swf_path, cmd = argv[0], argv[1]
    words = [w.lower() for w in argv[2:]]
    data = open(swf_path, "rb").read()
    if cmd == "dumpclass":
        cname = argv[2]
        mfilter = argv[3].lower() if len(argv) > 3 else ""
        for abc, name, ins, cl in iter_classes2(data):
            if name != cname:
                continue
            out = ["类 %s" % cname]
            _dump_body(abc, "iinit", ins["iinit"], out)
            _dump_body(abc, "cinit", cl["cinit"], out)
            for t in list(ins["traits"]) + list(cl["traits"]):
                if "method" not in t:
                    continue
                mname = abc.name(t["name"])
                if mfilter and mfilter not in mname.lower():
                    continue
                _dump_body(abc, mname, t["method"], out)
            print("\n".join(out))
            return 0
        print("没找到类 %s" % cname)
        return 1
    if cmd == "locals":
        cname, mname = argv[2], argv[3]
        for abc, name, ins, cl in iter_classes2(data):
            if name != cname:
                continue
            mi = abcx.find_method(abc, cname, mname)
            if mi is None:
                print("类 %s 里没有方法 %s" % (cname, mname))
                return 1
            for i, (m, traits) in enumerate(abc.body_trait_log):
                if m != mi:
                    continue
                # 方法体 trait 的槽号是**方法体局部编号**：第一个通常是局部 1
                for slot, t in enumerate(traits, 1):
                    print("局部 %d: %s" % (slot, abc.name(t["name"])))
                return 0
            print("没找到方法体 trait")
            return 1
        print("没找到类 %s" % cname)
        return 1
    # 其余子命令沿用 abcx 原实现
    return abcx.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
