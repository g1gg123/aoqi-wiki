"""按「类名第 N 次出现」反汇编（同名类在 ABC 里可能出现多次，mech.py 只取第一个）。

用法：
    python .survey/mech_nth.py <资源键> <类名> [第几次(从1开始)] [方法名]
不给方法名时列出该次出现的字段与方法。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mech import _fmt, disassemble_tolerant, load  # noqa: E402
from aoqi_client.avm import AvmError  # noqa: E402


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    key, cls_name = sys.argv[1], sys.argv[2]
    nth = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    method = sys.argv[4] if len(sys.argv) > 4 else None
    path, abcs = load(key)
    seen = 0
    for abc in abcs:
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            seen += 1
            if seen != nth:
                continue
            print("== %s（第 %d 次出现，%s）" % (cls_name, nth, os.path.basename(path)))
            for t in ins["traits"]:
                if t["kind"] in (0, 6):
                    print("   字段 %-30s %s" % (abc.name(t["name"]), abc.name(t.get("type", 0))))
            items = [(abc.name(t["name"]), t["method"]) for t in list(ins["traits"]) + list(cl["traits"])
                     if "method" in t]
            items.append(("iinit", ins["iinit"]))
            items.append(("cinit", cl["cinit"]))
            for name, index in items:
                if method is not None and name != method:
                    continue
                body = abc.bodies.get(index)
                print("===== %s（%s，方法体 %s 字节）"
                      % (name, abc.methods[index]["param_names"] or "无参数名",
                         "-" if body is None else len(body)))
                if body is None:
                    continue
                try:
                    for pos, op, args in disassemble_tolerant(body):
                        print("%7d  %-18s %s" % (pos, op, _fmt(abc, op, args)))
                except AvmError as exc:
                    print("  反汇编中断：%s" % exc)
            return
    print("没有找到第 %d 个 %s" % (nth, cls_name))


if __name__ == "__main__":
    main()
