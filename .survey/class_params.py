"""建立「类名 → 构造函数参数名 + 所在资源」索引，供其他调研脚本查字段名。

用法：PYTHONUTF8=1 python .survey/class_params.py
输出：.survey/类参数.json
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcFile  # noqa: E402
from aoqi_client.swf import abc_blocks  # noqa: E402

CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "类参数.json")


def main():
    from inventory import latest_files
    index = {}
    for key, (path, _ver) in sorted(latest_files(CACHE).items()):
        with open(path, "rb") as stream:
            data = stream.read()
        try:
            blocks = abc_blocks(data)
        except Exception as exc:
            print("%s ABC 读取失败：%s" % (key, exc))
            continue
        for block in blocks:
            try:
                abc = AbcFile(block)
            except Exception:
                continue
            for ins, cl in zip(abc.instances, abc.classes):
                cname = abc.name(ins["name"])
                if not cname:
                    continue
                entry = index.setdefault(cname, {"资源": [], "构造参数": [], "方法": {}})
                if key not in entry["资源"]:
                    entry["资源"].append(key)
                for trait in cl["traits"] + ins["traits"]:
                    if "method" not in trait:
                        continue
                    names = abc.methods[trait["method"]]["param_names"]
                    if names:
                        entry["方法"][abc.name(trait["name"])] = names
                for index_name, method_index in (("cinit", cl["cinit"]), ("iinit", ins["iinit"])):
                    names = abc.methods[method_index]["param_names"] if method_index in abc.bodies else []
                    if names and not entry["构造参数"]:
                        entry["构造参数"] = names
                        entry["构造来源"] = index_name
        print("%-60s 累计类 %d" % (key, len(index)))
    with open(OUT, "w", encoding="utf-8") as stream:
        json.dump(index, stream, ensure_ascii=False, indent=1)
    print("写出 %s（%d 个类）" % (OUT, len(index)))


if __name__ == "__main__":
    main()
