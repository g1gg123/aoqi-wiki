"""深入抽取官方配置：先探结构，再定证据。

用法：PYTHONUTF8=1 python .survey/probe_raw.py <目标> [字段]
目标见 TARGETS。结果打印到 stdout（JSON）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aoqi_client.abc import AbcFile  # noqa: E402
from aoqi_client.avm import AvmError, Call, Ref, evaluate_cinit  # noqa: E402
from aoqi_client.swf import abc_blocks, binary_blobs  # noqa: E402

CACHE = r"C:\Users\86198\Desktop\alx\aoqi-wiki\cache\play"
TARGETS = {
    "affix": ("formation/formationservice~2026093021560874.swf", "FormationAffixAttributeConfig"),
    "suling": ("formation/formationservice~2026093021560874.swf", "LingChuSkillSulingConfig"),
    "psychics": ("formation/formationservice~2026093021560874.swf", "PsychicsSkillConfig"),
    "legend": ("formation/formationservice~2026093021560874.swf", "LegendSkillConfig"),
    "hero": ("formation/formationservice~2026093021560874.swf", "HeroSkillConfig"),
    "teambuff": ("formation/formationservice~2026093021560874.swf", "FormationTeamBuffConfig"),
    "transform": ("formation/formationservice~2026093021560874.swf", "TransformSkillConfig"),
    "qcbuff": ("qualifyingcompetition/qualifyingcompetitionservice~2026091776736973.swf", "QCBuffConfig"),
    "petadjust": ("arenav3/arenav3service~2026091011614836.swf", "ArenaV3PetAdjustConfig"),
    "luandou": ("arenav3/arenav3service~2026091011614836.swf", "ArenaV3LuanDouConfig"),
    "interfaces": ("library/interfaces~2026093021560874.swf", "PetDataBaseStats"),
    "battle": ("battle/battle~2026081364897007.swf", "BattleConfig"),
    "battleconfig": ("battleconfig/battleconfig~260930372598462.swf", None),
    "petdict": ("pet/petdictionarydata~2026073181080477.swf", None),
    "petdictupdate": ("pet/petdictionarydataupdate~2026093021560874.swf", None),
    "petdata": ("pet/petdataservice~2026093021560874.swf", None),
    "configureformation": ("configureformation/configureformation~2026093021560874.swf", None),
    "summonservice": ("summon/summonservice~2025061999178002.swf", None),
    "petbadge": ("petbadge/petbadgeservice~2026082767617311.swf", None),
}


def xml_rows(rel_key, blob_name, filters, limit=20):
    """读内嵌 XML，按属性过滤，打印匹配行的属性字典。filters 形如 ['n=连携', 'id=200141']。"""
    import xml.etree.ElementTree as ET
    from aoqi_client.swf import binary_blobs
    rel = TARGETS[rel_key][0]
    with open(os.path.join(CACHE, rel), "rb") as stream:
        data = stream.read()
    blobs = binary_blobs(data)
    blob = None
    for name, value in blobs.items():
        if blob_name in name:
            blob = value
            break
    if blob is None:
        return {"错误": "没有找到内嵌数据 %s" % blob_name, "可用的": list(blobs)}
    root = ET.fromstring(blob.decode("utf-8", "replace").lstrip("\ufeff \r\n\t"))
    conds = []
    for item in filters:
        key, _, value = item.partition("=")
        conds.append((key, value))
    rows, total = [], 0
    for node in root.iter():
        if not node.attrib:
            continue
        if conds and not all(node.get(k) == v for k, v in conds):
            continue
        total += 1
        if len(rows) < limit:
            rows.append({"标签": node.tag, "属性": dict(node.attrib),
                         "文本": (node.text or "").strip()[:200]})
    return {"根": root.tag, "匹配行数": total, "行": rows}


def plain(value, depth=0):
    if isinstance(value, Call):
        return {"__call__": value.name,
                "args": [plain(v, depth + 1) for v in value.args]}
    if isinstance(value, Ref):
        return "__ref__:%s" % value.name
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v, depth + 1) for v in value]
    return value


def load_props(rel, cls_name):
    with open(os.path.join(CACHE, rel), "rb") as stream:
        data = stream.read()
    for block in abc_blocks(data):
        try:
            abc = AbcFile(block)
        except Exception:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            try:
                return plain(evaluate_cinit(abc, cl["cinit"]))
            except AvmError as exc:
                return {"error": str(exc)}
    return {"error": "没有找到类 %s" % cls_name}


def params_of(rel, cls_name):
    """列出某类所有方法的参数名（AVM2 的 param_names）。"""
    with open(os.path.join(CACHE, rel), "rb") as stream:
        data = stream.read()
    out = []
    for block in abc_blocks(data):
        try:
            abc = AbcFile(block)
        except Exception:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            for trait in cl["traits"] + ins["traits"]:
                if "method" not in trait:
                    continue
                method = abc.methods[trait["method"]]
                name = abc.name(trait["name"])
                if method["param_names"]:
                    out.append({"方法": name, "参数": method["param_names"]})
            for index in (cl["cinit"], ins["iinit"]):
                if index in abc.bodies:
                    method = abc.methods[index]
                    if method["param_names"]:
                        out.append({"方法": "<构造>", "参数": method["param_names"]})
    return out


def find_class(cls_name):
    """在全部缓存 SWF 里找某个类，返回所在资源与各方法参数名。"""
    from inventory import latest_files
    hits = []
    for key, (path, _ver) in sorted(latest_files(CACHE).items()):
        with open(path, "rb") as stream:
            data = stream.read()
        try:
            blocks = abc_blocks(data)
        except Exception:
            continue
        for block in blocks:
            try:
                abc = AbcFile(block)
            except Exception:
                continue
            for ins, cl in zip(abc.instances, abc.classes):
                if abc.name(ins["name"]) != cls_name:
                    continue
                entry = {"资源": key, "方法": []}
                for trait in cl["traits"] + ins["traits"]:
                    if "method" not in trait:
                        continue
                    method = abc.methods[trait["method"]]
                    entry["方法"].append({"名": abc.name(trait["name"]),
                                          "参数": method["param_names"]})
                for index in (cl["cinit"], ins["iinit"]):
                    if index in abc.bodies and abc.methods[index]["param_names"]:
                        entry["方法"].append({"名": "<构造>",
                                              "参数": abc.methods[index]["param_names"]})
                hits.append(entry)
    return hits


def disassemble_method(rel, cls_name, method_name, limit=400):
    """反汇编某类的某个方法，pushstring 直接解析成字符串。"""
    from aoqi_client.avm import disassemble
    with open(os.path.join(CACHE, rel), "rb") as stream:
        data = stream.read()
    for block in abc_blocks(data):
        try:
            abc = AbcFile(block)
        except Exception:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            for trait in cl["traits"] + ins["traits"]:
                if "method" not in trait or abc.name(trait["name"]) != method_name:
                    continue
                code = abc.bodies.get(trait["method"])
                if code is None:
                    return ["方法没有方法体"]
                out = []
                for pos, op, args in disassemble(code):
                    if op in ("pushstring", "debugfile"):
                        out.append("%4d %-16s %r" % (pos, op, abc.strings[args[0]]))
                    elif op == "pushint":
                        out.append("%4d %-16s %r" % (pos, op, abc.ints[args[0]]))
                    elif op == "pushdouble":
                        out.append("%4d %-16s %r" % (pos, op, abc.doubles[args[0]]))
                    elif op in ("getproperty", "getlex", "findpropstrict", "findproperty"):
                        out.append("%4d %-16s %s" % (pos, op, abc.name(args[0])))
                    else:
                        out.append("%4d %-16s %s" % (pos, op, args or ""))
                    if len(out) >= limit:
                        out.append("…（截断）")
                        break
                return out
    return ["没有找到 %s.%s" % (cls_name, method_name)]


def ctor_params(rel, cls_name):
    """某类构造函数的参数名（查 .survey/类参数.json 索引）。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "类参数.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as stream:
            index = json.load(stream)
        entry = index.get(cls_name) or {}
        if entry.get("构造参数"):
            return entry["构造参数"]
    hits = find_class_in(rel, cls_name)
    for hit in hits:
        for method in hit["方法"]:
            if method["名"] == "<构造>" and method["参数"]:
                return method["参数"]
    return []


def find_class_in(rel, cls_name):
    with open(os.path.join(CACHE, rel), "rb") as stream:
        data = stream.read()
    out = []
    for block in abc_blocks(data):
        try:
            abc = AbcFile(block)
        except Exception:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            entry = {"资源": rel, "方法": []}
            for trait in cl["traits"] + ins["traits"]:
                if "method" not in trait:
                    continue
                method = abc.methods[trait["method"]]
                entry["方法"].append({"名": abc.name(trait["name"]), "参数": method["param_names"]})
            for index in (cl["cinit"], ins["iinit"]):
                if index in abc.bodies and abc.methods[index]["param_names"]:
                    entry["方法"].append({"名": "<构造>", "参数": abc.methods[index]["param_names"]})
            out.append(entry)
    return out


def rows_of(rel_key, cls_name, list_key):
    """把常量里的一串构造调用按构造参数名展开成字典列表（行类名取自 __call__）。"""
    rel = TARGETS[rel_key][0]
    props = load_props(rel, cls_name)
    values = props.get(list_key) if isinstance(props, dict) else None
    row_class = None
    for item in values or []:
        if isinstance(item, dict) and item.get("__call__"):
            row_class = item["__call__"]
            break
    params = ctor_params(rel, row_class) if row_class else []
    out = []
    for item in values or []:
        args = item.get("args") if isinstance(item, dict) else None
        if args is None:
            out.append(item)
            continue
        if params and len(params) == len(args):
            out.append({name: value for name, value in zip(params, args)})
        else:
            out.append({"参数名数": len(params), "参数数": len(args), "参数": args})
    return {"行类": row_class, "参数名": params, "行数": len(out), "行": out}


def xml_find(rel_key, blob_name, needle, limit=5):
    """在内嵌 XML 的原始文本里找子串，返回上下文。"""
    from aoqi_client.swf import binary_blobs
    rel = TARGETS[rel_key][0]
    with open(os.path.join(CACHE, rel), "rb") as stream:
        data = stream.read()
    blobs = binary_blobs(data)
    for name, value in blobs.items():
        if blob_name not in name:
            continue
        text = value.decode("utf-8", "replace")
        out, start = [], 0
        while len(out) < limit:
            index = text.find(needle, start)
            if index < 0:
                break
            out.append(text[max(0, index - 200):index + len(needle) + 200])
            start = index + 1
        return {"内嵌": name, "命中": len(out), "片段": out}
    return {"错误": "没有找到内嵌数据 %s" % blob_name}


def string_find(needle, limit=12):
    """在全部缓存 SWF 的 ABC 字符串池里找子串，返回资源 → 样本。"""
    from inventory import latest_files
    out = {}
    for key, (path, _ver) in sorted(latest_files(CACHE).items()):
        with open(path, "rb") as stream:
            data = stream.read()
        try:
            blocks = abc_blocks(data)
        except Exception:
            continue
        hits = []
        for block in blocks:
            try:
                abc = AbcFile(block)
            except Exception:
                continue
            for text in abc.strings:
                if text and needle in text and len(hits) < limit:
                    hits.append(text[:200])
        if hits:
            out[key] = hits
    return out


def call_find(row_class, rel_keys=None, limit=5):
    """在全部（或指定）SWF 的可求值类常量里找构造 row_class 的位置。"""
    from inventory import latest_files
    files = latest_files(CACHE)
    out = []
    for key, (path, _ver) in sorted(files.items()):
        if rel_keys and key not in rel_keys:
            continue
        with open(path, "rb") as stream:
            data = stream.read()
        try:
            blocks = abc_blocks(data)
        except Exception:
            continue
        for block in blocks:
            try:
                abc = AbcFile(block)
            except Exception:
                continue
            for ins, cl in zip(abc.instances, abc.classes):
                body = abc.bodies.get(cl["cinit"])
                if body is None or len(body) > 400000:
                    continue
                try:
                    props = plain(evaluate_cinit(abc, cl["cinit"]))
                except Exception:
                    continue
                hits = []

                def walk(node, path_text):
                    if len(hits) >= limit:
                        return
                    if isinstance(node, dict):
                        if node.get("__call__") == row_class:
                            hits.append({"路径": path_text, "参数": node.get("args")})
                            return
                        for k, v in node.items():
                            walk(v, "%s.%s" % (path_text, k))
                    elif isinstance(node, list):
                        for i, v in enumerate(node):
                            walk(v, "%s[%d]" % (path_text, i))

                walk(props, abc.name(ins["name"]))
                if hits:
                    out.append({"资源": key, "类": abc.name(ins["name"]), "命中": hits})
    return out


def main():
    name = sys.argv[1]
    if name.startswith("callfind:"):
        parts = name.split(":")
        keys = parts[2].split(",") if len(parts) > 2 and parts[2] else None
        print(json.dumps(call_find(parts[1], keys), ensure_ascii=False, indent=1)[:20000])
        return
    if name.startswith("strfind:"):
        print(json.dumps(string_find(name.split(":", 1)[1]), ensure_ascii=False, indent=1)[:20000])
        return
    if name.startswith("xmlfind:"):
        parts = name.split(":", 3)
        print(json.dumps(xml_find(parts[1], parts[2], parts[3]), ensure_ascii=False, indent=1)[:20000])
        return
    if name.startswith("xml:"):
        parts = name.split(":")
        print(json.dumps(xml_rows(parts[1], parts[2], parts[3:]), ensure_ascii=False, indent=1)[:20000])
        return
    if name.startswith("rows:"):
        _, rel_key, cls_name, list_key = name.split(":", 3)
        print(json.dumps(rows_of(rel_key, cls_name, list_key), ensure_ascii=False, indent=1))
        return
    if name.startswith("dis:"):
        _, rel_key, cls_name, method_name = name.split(":", 3)
        print("\n".join(disassemble_method(TARGETS[rel_key][0], cls_name, method_name)))
        return
    if name.startswith("find:"):
        print(json.dumps(find_class(name.split(":", 1)[1]), ensure_ascii=False, indent=1))
        return
    if name.startswith("params:"):
        _, rel_key, cls_name = name.split(":")
        rel = TARGETS[rel_key][0]
        print(json.dumps(params_of(rel, cls_name), ensure_ascii=False, indent=1))
        return
    rel, cls_name = TARGETS[name]
    props = load_props(rel, cls_name)
    if len(sys.argv) > 2:
        for key in sys.argv[2:]:
            props = props.get(key) if isinstance(props, dict) else None
    text = json.dumps(props, ensure_ascii=False, indent=1)
    print(text[:20000])
    print("... 共 %d 字符" % len(text))


if __name__ == "__main__":
    main()
