"""反汇编某个类的构造函数（iinit/cinit），还原「参数 → 属性名」的赋值顺序。

用途：官方配置的行数据是 `new 行类(a, b, c)` 形式的构造调用，AVM2 里往往没有
参数名（param_names 为空），只能靠反汇编构造函数看形如
    getlocal_0 / getlocal_1 / setproperty xxx
的赋值，推断每个位置对应哪个字段。

用法：
    PYTHONUTF8=1 python .survey/ctor.py <资源键> <类名>
资源键见 .survey/probe_raw.py 的 TARGETS（也可用完整相对路径）。
输出：print 到 stdout。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcFile  # noqa: E402
from aoqi_client.avm import AvmError, disassemble  # noqa: E402
from aoqi_client.swf import abc_blocks  # noqa: E402

CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"


def resource_path(key):
    """资源键 → 缓存里的绝对路径（取版本号最大的同名文件）。"""
    from inventory import latest_files
    files = latest_files(CACHE)
    if key in files:
        return files[key][0]
    for name, (path, _ver) in files.items():
        if name.endswith("/" + key) or name == key:
            return path
    raise SystemExit("没有这个资源键：%s；可选：%s" % (key, "、".join(sorted(files))[:2000]))


def _arg_text(abc, op, args):
    if op == "pushstring":
        return repr(abc.strings[args[0]])
    if op == "pushint":
        return repr(abc.ints[args[0]])
    if op == "pushuint":
        return repr(abc.uints[args[0]])
    if op == "pushdouble":
        return repr(abc.doubles[args[0]])
    if op in ("getproperty", "setproperty", "initproperty", "getlex", "findproperty",
              "findpropstrict", "getlocal", "setlocal"):
        return abc.name(args[0]) if op not in ("getlocal", "setlocal") else str(args[0])
    return " ".join(str(a) for a in args)


def show(rel_key, cls_name):
    path = resource_path(rel_key)
    data = open(path, "rb").read()
    for block in abc_blocks(data):
        try:
            abc = AbcFile(block)
        except Exception:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            for label, index in (("iinit（实例构造）", ins["iinit"]), ("cinit（静态初始化）", cl["cinit"])):
                code = abc.bodies.get(index)
                if code is None:
                    print("== %s %s：没有方法体" % (cls_name, label))
                    continue
                print("== %s %s（%d 字节）" % (cls_name, label, len(code)))
                try:
                    for pos, op, args in disassemble(code)[:4000]:
                        print("%6d  %-16s %s" % (pos, op, _arg_text(abc, op, args)))
                except AvmError as exc:
                    print("  反汇编中断：%s" % exc)
                print()
            return
    print("没有找到类 %s（%s）" % (cls_name, path))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    show(sys.argv[1], sys.argv[2])
