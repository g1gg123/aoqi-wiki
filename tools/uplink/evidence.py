# -*- coding: utf-8 -*-
"""离线证据生成脚本（T1 / T2 / T3 的可复现实验）。

用法（默认路径指向主仓库的只读缓存与抓包）：
    python tools/uplink/evidence.py             # 三部分全跑
    python tools/uplink/evidence.py capture     # T2：抓包里 ":ext_seq;" 的原始字节与两种 u29 对比
    python tools/uplink/evidence.py swf         # T1：反汇编 MsgSeq.next / getMyNextSeq / srand / rand
    python tools/uplink/evidence.py hash        # T3：全 SWF 搜 getHashCode 的引用点
    python tools/uplink/evidence.py trial       # T5：真实 126_1 样本的构造器核对

只读：不写任何东西、不联网。输出不含账号 id / 昵称 / 会话 GUID（只统计 AMF3 字节）。
"""
import glob
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _path in (ROOT, HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import abcx          # noqa: E402
import amf3          # noqa: E402
import codec         # noqa: E402
import seq as _seq   # noqa: E402
import trial_request as _trial               # noqa: E402
from aoqi_client import pcap, swf as _swf    # noqa: E402

# 本工作树在 主仓库/.worktree/<名字> 下，所以主仓库 = ROOT 往上两级
MAIN_ROOT = os.path.dirname(os.path.dirname(ROOT))
DEFAULT_SWF = os.path.join(
    MAIN_ROOT, "cache", "play", "library", "socketserver~2026031930345358.swf")
DEFAULT_CAPTURE_GLOB = os.path.join(MAIN_ROOT, "capture", "*.pcapng")

# 成员顺序调查（A）要用的 SWF
TRIAL_SWF = os.path.join(
    MAIN_ROOT, "cache", "play", "newactivityext", "newact20251121", "petusetrialv2",
    "petusetrialv2~2026093021560874.swf")
INTERFACES_SWF = os.path.join(
    MAIN_ROOT, "cache", "play", "library", "interfaces~2026093021560874.swf")

TARGET_METHODS = ("next", "hash")
TARGET_FUNCS = ("getMyNextSeq", "getHashCode", "encryptByteArray")


# ------------------------------ T2：抓包证据 ------------------------------

def _u29_shift7(b, i):
    """`tmp/re-uplink/amf3dec.py` 的 4 字节写法（最后一字节只取 7 位）。"""
    v = 0
    for _ in range(4):
        if i >= len(b):
            raise amf3.AmfError("U29 越界")
        c = b[i]
        i += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i
    raise amf3.AmfError("U29 超过 4 字节")


def _uplink_frames(path):
    data = open(path, "rb").read()
    for _key, stream in pcap.tcp_streams(data).items():
        if len(stream.data) < 8:
            continue
        try:
            frames = list(codec.iter_frames(stream.data))
        except codec.CodecError:
            continue
        if not frames or frames[0][2][0] not in (0, 1):
            continue
        if not (10000 <= int.from_bytes(frames[0][2][1:3], "big") <= 11000):
            continue
        yield frames


def capture_evidence(pattern=DEFAULT_CAPTURE_GLOB):
    print("=== T2：抓包里「:ext_seq;」成员的 AMF3 原始字节 ===")
    files = sorted(glob.glob(pattern))
    if not files:
        print("没找到抓包：%s" % pattern)
        return 1
    kinds = {"int": 0, "double": 0}
    lens = {}
    samples_int = []
    samples_double = []
    diff = {"error": 0, "different": 0}
    total = 0
    orig = amf3.u29_read
    for path in files:
        for frames in _uplink_frames(path):
            for _off, _pkt, payload in frames:
                try:
                    info = codec.parse_payload(payload)
                except codec.CodecError:
                    continue
                plain = info.get("params_plain")
                if plain is None:
                    continue
                total += 1
                pos = plain.find(b":ext_seq;")
                j = pos + len(b":ext_seq;")
                marker = plain[j]
                if marker == 0x04:
                    value, end = orig(plain, j + 1)
                    kinds["int"] += 1
                    n = end - j - 1
                    lens[n] = lens.get(n, 0) + 1
                    if len(samples_int) < 6:
                        samples_int.append((plain[j:end], value, n))
                elif marker == 0x05:
                    kinds["double"] += 1
                    if len(samples_double) < 6:
                        raw = plain[j:j + 9]
                        samples_double.append((raw, struct.unpack(">d", raw[1:])[0]))
                amf3.u29_read = _u29_shift7
                try:
                    node2, _end2 = amf3.decode(plain)
                    same = amf3.encode_tree(node2) == plain
                    err = None
                except Exception as exc:            # noqa: BLE001  统计用
                    same = False
                    err = type(exc).__name__
                amf3.u29_read = orig
                if not same:
                    if err is None:
                        diff["different"] += 1
                    else:
                        diff["error"] += 1
    print("内层参数明文 %d 条" % total)
    print("「:ext_seq;」类型标记：int(0x04) %d 条、double(0x05) %d 条"
          % (kinds["int"], kinds["double"]))
    print("int 形态的 U29 字节数分布：%s" % lens)
    for raw, value, n in samples_int:
        print("  int    %-14s 值=%-10d U29 字节=%d" % (raw.hex(" "), value, n))
    for raw, value in samples_double:
        print("  double %-26s 值=%r" % (raw.hex(" "), value))
    print("用 `amf3dec.py` 的 u29 写法解全部明文：解不出 %d 条、解出但字节不一致 %d 条"
          % (diff["error"], diff["different"]))
    print("结论：4 字节 U29 的最后一字节带满 8 位（例：04 80 e7 ff 78 = 3407736）；"
          "仓库 `aoqi_client/amf3.py::_Reader.u29` 的 (v<<8)|byte 与该规则一致，"
          "`tmp/re-uplink/amf3dec.py` 的写法在 4 字节分支少一位。")
    return 0


# ------------------------------ T1：反汇编证据 ------------------------------

def _find_class_block(data, cname):
    for block in _swf.abc_blocks(data):
        abc = abcx.AbcFile(block)
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) == cname:
                return abc, ins, cl
    return None, None, None


def _dump_method(abc, name, mi):
    code = abc.bodies.get(mi)
    print("---- %s（方法号 %d）----" % (name, mi))
    if code is None:
        print("  <无方法体>")
        return
    for line in abcx.disassemble(code):
        print("  " + abcx.fmt(abc, line))


def swf_evidence(path=DEFAULT_SWF):
    print("=== T1：生成器的字节码依据 ===")
    if not os.path.exists(path):
        print("没找到 SWF：%s" % path)
        return 1
    data = open(path, "rb").read()
    for cname in ("SocketServerClient", "MsgSeq", "SeqLoader", "DefaultMsgSeq"):
        abc, ins, cl = _find_class_block(data, cname)
        if abc is None:
            print("没找到类 %s" % cname)
            continue
        for mname in TARGET_METHODS + ("genPacketNum", "onComplete", "onLoaderDeq", "initialize"):
            mi = abcx.find_method(abc, cname, mname)
            if mi is not None:
                _dump_method(abc, "%s.%s" % (cname, mname), mi)
    # 包级函数（在 flascc 运行时那个 ABC 块里）
    for block in _swf.abc_blocks(data):
        abc = abcx.AbcFile(block)
        found = {}
        for script in abc.scripts:
            for t in script["traits"]:
                name = abc.name(t["name"])
                if "method" in t and (name in TARGET_FUNCS
                                      or name in ("F_srand", "F_rand", "F___unnamed_2")):
                    found[name] = t["method"]
        if not found:
            continue
        for name in sorted(found):
            _dump_method(abc, "@%s" % name, found[name])
        break
    return 0


# ------------------------------ T3：getHashCode 调用点 ------------------------------

def hash_evidence(path=DEFAULT_SWF):
    print("=== T3：getHashCode / hash / sessionId 的引用点 ===")
    if not os.path.exists(path):
        print("没找到 SWF：%s" % path)
        return 1
    data = open(path, "rb").read()
    names = ("getHashCode", "hash", "sessionId", "___unnamed_2")
    hits = 0
    for block in _swf.abc_blocks(data):
        abc = abcx.AbcFile(block)
        for mi, code in abc.bodies.items():
            try:
                ins = abcx.disassemble(code)
            except Exception:               # noqa: BLE001  未知操作码就跳过
                continue
            for pos, op, args in ins:
                if op not in ("callproperty", "callpropvoid", "getproperty",
                              "findpropstrict", "findproperty", "getlex"):
                    continue
                if not args:
                    continue
                name = abc.name(args[0])
                if name in names:
                    print("  方法号 %-5d @%-6d %-14s %s" % (mi, pos, op, name))
                    hits += 1
    print("合计 %d 处引用（`MsgSeq.hash` 是 MsgSeq 自己的方法，不是包级 getHashCode）" % hits)
    return 0


# ------------------------------ A：成员顺序证据 ------------------------------

# 客户端代码里的写入顺序（`abc_dump.py` 反汇编复核，见 order_evidence 第 2 段）
WRITE_ORDER_TOP = ("ta", "tb", ":ext_seq;")     # ta/tb 由 tryFight 写，:ext_seq; 由 socket 层最后注入
WRITE_ORDER_SIDE = ("id", "lv", "ps", "hs", "pcs", "tsd", "addpi", "bfs", "sq", "cs")
WRITE_ORDER_PET = ("id", "ri", "es", "csg", "as", "smi", "sci", "cci")


def _canon(node, skip_names=()):
    """对象内容指纹（值语义，忽略成员顺序；整数/浮点形态归一）。

    `skip_names` 里的成员不参与指纹（比较跨会话反例时要去掉 `:ext_seq;`，
    因为每次请求的 seq 本来就不同）。
    """
    if node.kind in ("object", "object_traitref"):
        items = []
        for i, (_slot, val) in enumerate(node.items):
            name = node.key_names[i]
            if name in skip_names:
                continue
            items.append((name, _canon(val, skip_names)))
        return ("obj", tuple(sorted(items)))
    if node.kind == "array":
        return ("arr", tuple(_canon(v, skip_names) for v in node.items))
    if node.kind == "strref":
        return ("str", node.value)
    v = node.to_python()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return (node.kind, v)


def _collect_objects(node, path, out):
    """递归收集 (路径, 实际顺序)；路径形如 `$`、`$.ta`、`$.ta.cs[3]`。"""
    if node.kind in ("object", "object_traitref"):
        if node.key_names:
            out.append({"path": path, "keys": tuple(node.key_names),
                        "canon": _canon(node),
                        "canon_wo_seq": _canon(node, (":ext_seq;",))})
        for i, (_slot, val) in enumerate(node.items):
            _collect_objects(val, path + "." + node.key_names[i], out)
    elif node.kind == "array":
        for i, val in enumerate(node.items):
            _collect_objects(val, path + "[%d]" % i, out)


def _object_kind(path, cmd):
    """按路径给对象归类：top / side / pet / other（只有 `126_1` 有这三种已知类别）。"""
    if cmd != _trial.CMD_TRIAL_FIGHT:
        return "other"
    if path == "$":
        return "top"
    parts = path.split(".")
    if len(parts) == 2 and parts[1] in ("ta", "tb"):
        return "side"
    if len(parts) == 3 and parts[1] in ("ta", "tb") and parts[2].startswith("cs["):
        return "pet"
    return "other"


def _business_rows(pattern):
    """把抓包里全部业务帧的动态对象整理成行：会话 / 命令 / 对象类别 / 实际顺序 / 内容。"""
    rows = []
    captures = []
    for path in sorted(glob.glob(pattern)):
        name = os.path.basename(path)
        session = "?"
        for frames in _uplink_frames(path):
            nums = [pn for _o, pn, _p in frames]
            if len(nums) >= 2:
                try:
                    session = "S%d" % _seq.solve_packet_const(nums)
                except ValueError:
                    session = name
            for off, _pkt, payload in frames:
                try:
                    info = codec.parse_payload(payload)
                except codec.CodecError:
                    continue
                if info.get("cmdNo") != codec.CMD_XTREQ:
                    continue
                tree, end = amf3.decode(info["params_plain"])
                if end != len(info["params_plain"]):
                    continue
                objects = []
                _collect_objects(tree, "$", objects)
                for obj in objects:
                    obj.update({"cap": name, "session": session,
                                "cmd": info["cmd"],
                                "kind": _object_kind(obj["path"], info["cmd"])})
                    rows.append(obj)
        captures.append((name, session))
    return rows, captures


def _write_order_from_bytecode(swf_path, class_name, method_name, names):
    """从方法体里按出现顺序抽出「pushstring 字段名 → setproperty」写入的字段名。

    只是证据脚本：模式是「pushstring '字段名' … 若干表达式 … setproperty MultinameL」，
    参数里同一个 pushstring 到 setproperty 之间不会再有别的字段名 pushstring。
    """
    if not os.path.exists(swf_path):
        return None
    data = open(swf_path, "rb").read()
    for block in _swf.abc_blocks(data):
        abc = abcx.AbcFile(block)
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != class_name:
                continue
            mi = abcx.find_method(abc, class_name, method_name)
            if mi is None:
                continue
            code = abc.bodies.get(mi)
            if code is None:
                continue
            ins_list = abcx.disassemble(code)
            out = []
            for i, (pos, op, args) in enumerate(ins_list):
                if op != "pushstring" or not args:
                    continue
                try:
                    s = abc.strings[args[0]]
                except (IndexError, TypeError):
                    continue
                if s not in names:
                    continue
                for j in range(i + 1, min(i + 20, len(ins_list))):
                    op2, args2 = ins_list[j][1], ins_list[j][2]
                    if op2 == "pushstring" and args2:
                        try:
                            s2 = abc.strings[args2[0]]
                        except (IndexError, TypeError):
                            break
                        if s2 in names:
                            break
                    if op2 in ("setproperty", "initproperty"):
                        out.append(s)
                        break
            return out
    return None


def _serialization_path_evidence(path):
    """确认序列化走的是 Flash 原生 `ByteArray.writeObject`（`ExMsgCodec` 的 XML 分支是死的）。"""
    result = {"isxml_false": None, "write_object_call": None, "ext_seq_then_write": None}
    if not os.path.exists(path):
        return result
    data = open(path, "rb").read()
    for block in _swf.abc_blocks(data):
        abc = abcx.AbcFile(block)
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != "ExMsgCodec":
                continue
            for mi in (cl["cinit"],):
                code = abc.bodies.get(mi)
                if code is None:
                    continue
                ops = [op for _p, op, _a in abcx.disassemble(code)]
                result["isxml_false"] = ("pushfalse" in ops and "setproperty" in ops)
            mi = abcx.find_method(abc, "ExMsgCodec", "writeObject")
            if mi is not None and abc.bodies.get(mi):
                ops = [op for _p, op, _a in abcx.disassemble(abc.bodies[mi])]
                result["write_object_call"] = "callproperty" in ops
    for block in _swf.abc_blocks(data):
        abc = abcx.AbcFile(block)
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != "BinaryMsgWriter":
                continue
            mi = abcx.find_method(abc, "BinaryMsgWriter", "sendXtMessage")
            if mi is None or not abc.bodies.get(mi):
                continue
            lines = abcx.disassemble(abc.bodies[mi])
            texts = [abcx.fmt(abc, ln) for ln in lines]
            joined = "\n".join(texts)
            result["ext_seq_then_write"] = (":ext_seq;" in joined
                                            and "writeObject" in joined)
    return result


# 哈希桶假说要试的候选（都只是「试一试」，不是事实依据）
_HASH_CANDIDATES = {
    "java31/utf16": lambda s: _hash_java16(s),
    "java31/utf8": lambda s: _hash_java8(s),
    "fnv1a/utf8": lambda s: _hash_fnv1a(s),
    "djb2/utf8": lambda s: _hash_djb2(s),
    "sdbm/utf8": lambda s: _hash_sdbm(s),
}


def _hash_java16(s):
    h = 0
    for ch in s:
        h = (31 * h + ord(ch)) & 0xFFFFFFFF
    return h


def _hash_java8(s):
    h = 0
    for b in s.encode("utf-8"):
        h = (31 * h + b) & 0xFFFFFFFF
    return h


def _hash_fnv1a(s):
    h = 0x811C9DC5
    for b in s.encode("utf-8"):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def _hash_djb2(s):
    h = 5381
    for b in s.encode("utf-8"):
        h = ((h * 33) + b) & 0xFFFFFFFF
    return h


def _hash_sdbm(s):
    h = 0
    for b in s.encode("utf-8"):
        h = (b + (h << 6) + (h << 16) - h) & 0xFFFFFFFF
    return h


def _insertion_order(kind, keys):
    base = {"top": WRITE_ORDER_TOP, "side": WRITE_ORDER_SIDE,
            "pet": WRITE_ORDER_PET}.get(kind)
    if base is None:
        return None
    return [k for k in base if k in keys]


def _predict_hash_order(keys, hash_fn, capacity, salt, ascending, insertion):
    ins = dict((k, i) for i, k in enumerate(insertion))
    buckets = dict((k, (hash_fn(k) + salt) % capacity) for k in keys)
    if ascending:
        return sorted(keys, key=lambda k: (buckets[k], ins.get(k, 999)))
    return sorted(keys, key=lambda k: (-buckets[k], ins.get(k, 999)))


def _hash_fit(rows):
    """在「>=3 个成员、且知道官方写入顺序」的对象上试哈希桶模型，返回最佳几组。"""
    sample = []
    for row in rows:
        if len(row["keys"]) < 3:
            continue
        insertion = _insertion_order(row["kind"], row["keys"])
        if insertion is None:
            continue
        sample.append((tuple(row["keys"]), insertion))
    scores = []
    for hname, hfn in _HASH_CANDIDATES.items():
        for capacity in (2, 4, 8, 16, 32, 64, 128):
            for salt in range(capacity):
                for ascending in (True, False):
                    hit = 0
                    for keys, insertion in sample:
                        if tuple(_predict_hash_order(keys, hfn, capacity, salt,
                                                     ascending, insertion)) == keys:
                            hit += 1
                    scores.append((hit, hname, capacity, salt, ascending))
    scores.sort(reverse=True)
    return sample, scores


def order_evidence(pattern=DEFAULT_CAPTURE_GLOB):
    """A 节证据：成员顺序的抓包统计 + 字节码写入顺序 + 哈希桶假说拟合。"""
    print("=== A：成员顺序证据 ===")
    files = sorted(glob.glob(pattern))
    if not files:
        print("没找到抓包：%s" % pattern)
        return 1
    rows, captures = _business_rows(pattern)
    sessions = {}
    for name, session in captures:
        sessions.setdefault(session, []).append(name)
    print("抓包 %d 份、会话 %d 个、动态对象 %d 个"
          % (len(files), len(sessions), len(rows)))
    print("  会话构成：%s" % "; ".join(
        "%s(%d 份)" % (s, len(names)) for s, names in sorted(sessions.items())))

    # ---- 1) 会话内稳定性 ----
    by_combo = {}
    for row in rows:
        key = (row["session"], row["cmd"], frozenset(row["keys"]))
        by_combo.setdefault(key, {}).setdefault(tuple(row["keys"]), 0)
        by_combo[key][tuple(row["keys"])] += 1
    conflict = [(k, v) for k, v in by_combo.items() if len(v) > 1]
    print("\n【1】同一会话内「命令 + 键集合 → 成员顺序」是否唯一")
    print("  组合数=%d，出现多种顺序的组合=%d" % (len(by_combo), len(conflict)))
    for (session, cmd, keyset), variants in conflict[:5]:
        print("    ! %s %s %s → %r" % (session, cmd, sorted(keyset), variants))

    # 数组里的对象：同键集合在不同下标处顺序是否变化
    by_pos = {}
    for row in rows:
        if "[" not in row["path"]:
            continue
        index = int(row["path"].rsplit("[", 1)[1].rstrip("]"))
        key = (row["session"], row["cmd"], frozenset(row["keys"]))
        by_pos.setdefault(key, {}).setdefault(index, set()).add(tuple(row["keys"]))
    pos_multi = 0
    for _key, posmap in by_pos.items():
        all_orders = set()
        for orders in posmap.values():
            all_orders.update(orders)
        if len(all_orders) > 1:
            pos_multi += 1
    print("  数组里的对象：同 (会话, 命令, 键集合) 在不同下标出现多种顺序的组合=%d"
          % pos_multi)
    ext_pos = {}
    for row in rows:
        if row["path"] == "$" and ":ext_seq;" in row["keys"]:
            index = row["keys"].index(":ext_seq;")
            ext_pos[index] = ext_pos.get(index, 0) + 1
    print("  `:ext_seq;` 在顶层对象里的位置分布（0 起）：%s"
          % "、".join("第%d位 %d 帧" % (i + 1, n)
                     for i, n in sorted(ext_pos.items())))

    # ---- 2) 跨会话差异（含内容相同的反例） ----
    by_keyset = {}
    for row in rows:
        entry = by_keyset.setdefault(frozenset(row["keys"]), {})
        session = entry.setdefault(row["session"], {"orders": set(), "by_canon": {}})
        session["orders"].add(tuple(row["keys"]))
        session["by_canon"].setdefault(row["canon_wo_seq"], set()).add(
            tuple(row["keys"]))
    print("\n【2】同一键集合在不同会话里的顺序")
    shared = 0
    different = 0
    counterexamples = 0
    for keyset, sess in sorted(by_keyset.items(), key=lambda kv: -len(kv[1])):
        if len(sess) < 2:
            continue
        shared += 1
        orders = dict((s, tuple(sorted(data["orders"])[0])) for s, data in sess.items())
        if len(set(orders.values())) > 1:
            different += 1
            print("  键集合 %s" % sorted(keyset))
            for session in sorted(orders):
                print("    %-8s %r" % (session, orders[session]))
            # 同一内容指纹在不同会话里是否出现了不同顺序（真正的内容相同反例）
            canon_orders = {}
            for session, data in sess.items():
                for canon, variants in data["by_canon"].items():
                    canon_orders.setdefault(canon, {}).setdefault(
                        tuple(sorted(variants)[0]), set()).add(session)
            for canon, order_sessions in canon_orders.items():
                if len(order_sessions) < 2:
                    continue
                counterexamples += 1
                print("    内容相同、顺序不同（反例）：")
                for order, sessions in sorted(order_sessions.items()):
                    print("      顺序 %r ← 会话 %s" % (order, ", ".join(sorted(sessions))))
                break
    print("  出现在 >=2 个会话的键集合=%d，其中跨会话顺序不同=%d，"
          "「内容相同顺序不同」的反例=%d" % (shared, different, counterexamples))

    # ---- 3) 与客户端写入顺序对比 ----
    print("\n【3】序列化顺序 vs 客户端 setProperty 写入顺序")
    for kind, order_name in (("top", "顶层"), ("side", "一侧"), ("pet", "每只精灵")):
        same = total = 0
        example = None
        for row in rows:
            if row["kind"] != kind:
                continue
            insertion = _insertion_order(kind, row["keys"])
            if not insertion:
                continue
            total += 1
            if tuple(row["keys"]) == tuple(insertion):
                same += 1
            elif example is None:
                example = (row["cmd"], tuple(row["keys"]), tuple(insertion))
        print("  %s：%d 个对象，序列化顺序 = 官方写入顺序的 %d 个，不同 %d 个"
              % (order_name, total, same, total - same))
        if example is not None:
            print("    例（%s）：实际 %r ≠ 写入 %r" % example)

    # ---- 4) 哈希桶假说拟合 ----
    print("\n【4】哈希桶枚举假说的拟合（>=3 个成员且知道官方写入顺序的对象）")
    sample, scores = _hash_fit(rows)
    if not sample:
        print("  样本为空（没有 >=3 个成员的已知类别对象）")
    else:
        print("  样本=%d 个对象；试了 %d 种哈希 × 桶数 2..128 × 盐 × 升降序"
              % (len(sample), len(_HASH_CANDIDATES)))
        for hit, hname, capacity, salt, ascending in scores[:3]:
            print("    全样本最佳：%-12s C=%-3d salt=%-3d %s → %d/%d = %.1f%%"
                  % (hname, capacity, salt, "升序" if ascending else "降序",
                     hit, len(sample), 100.0 * hit / len(sample)))
        # 分会话各自拟合（若同一会话内是同一张哈希表，至少应该能各自复现 100%）
        by_session = {}
        for row in rows:
            by_session.setdefault(row["session"], []).append(row)
        print("  分会话拟合（同一会话内顺序稳定，若假说成立应能各自复现 100%）：")
        for session in sorted(by_session):
            sess_sample, sess_scores = _hash_fit(by_session[session])
            if not sess_sample:
                continue
            hit = sess_scores[0][0]
            print("    %-8s 样本=%-3d 最佳=%d/%d = %.1f%%（%s C=%d salt=%d %s）"
                  % (session, len(sess_sample), hit, len(sess_sample),
                     100.0 * hit / len(sess_sample), sess_scores[0][1],
                     sess_scores[0][2], sess_scores[0][3],
                     "升序" if sess_scores[0][4] else "降序"))
        best = scores[0][0] if scores else 0
        if best < len(sample):
            print("  没有任何候选能复现全部对象；跨会话那组同内容不同序更是任何")
            print("  「键集合 + 内容」函数都解释不了的 → 假说未证实，不作事实依据")

    # ---- 5) 字节码：写入顺序与序列化路径 ----
    print("\n【5】字节码复核（只读 SWF，不联网）")
    checks = (
        (INTERFACES_SWF, "FormationBase", "toServerObj",
         ("id", "lv", "ps", "hs", "pcs", "tsd", "addpi"),
         "FormationBase.toServerObj 写入 id/lv/ps/hs/pcs/tsd/addpi"),
        (TRIAL_SWF, "PUTSide", "toFightObject", ("bfs", "sq", "cs"),
         "PUTSide.toFightObject 最后写 bfs/sq/cs"),
        (TRIAL_SWF, "PUTPetCommon", "toFightObject",
         ("id", "ri", "es", "csg", "as", "smi", "sci", "cci"),
         "PUTPetCommon.toFightObject 写入 id/ri/es/csg/as/smi/sci/cci"),
    )
    for swf_path, cname, mname, expected, title in checks:
        got = _write_order_from_bytecode(swf_path, cname, mname,
                                        set(expected) | {":ext_seq;"})
        if got is None:
            print("  %s：SWF 或方法缺失，跳过（%s %s）"
                  % (title, os.path.basename(swf_path), mname))
            continue
        want = [k for k in expected if k in got]
        print("  %s：字节码顺序 %r（%s）"
              % (title, got, "与预期一致" if got == want else "与预期不一致，需人工看"))
    path_info = _serialization_path_evidence(DEFAULT_SWF)
    print("  序列化路径：ExMsgCodec.cinit 把 isXml 写死 false=%r；"
          "ExMsgCodec.writeObject 里有 callproperty=%r；sendXtMessage 里"
          "先注入 :ext_seq; 再调 writeObject=%r"
          % (path_info["isxml_false"], path_info["write_object_call"],
             path_info["ext_seq_then_write"]))
    print("  → 业务参数就是 Flash 原生 `ByteArray.writeObject` 写出的 AMF3；")
    print("    AVM2 动态属性的存储/枚举实现不在 SWF 字节码里（在 Flash 运行时），")
    print("    所以哈希函数与桶布局**无法**从本机字节码确证。")

    print("\n【结论】成员顺序不是插入顺序、也不是「键集合 + 内容」的纯函数：")
    print("  · 同一会话内对同一 (命令, 键集合) 稳定（上面【1】冲突数应为 0）；")
    print("  · 跨会话会变，且有内容相同、顺序不同的反例（上面【2】）；")
    print("  · 任何候选哈希桶模型都复现不了全部对象（上面【4】）。")
    print("  因此**不能离线从阵容描述算出顺序**；逐字节构造必须给一条同一会话的")
    print("  样板帧（`member_order.order_from_real`），详见报告「成员顺序」一节。")
    return 0


# ------------------------------ T5：真实 126_1 核对 ------------------------------

def trial_evidence(pattern=DEFAULT_CAPTURE_GLOB):
    """把真实抓包里的 `126_1` 解出来 → 反向解析 → 重新构造，比较语义是否一致。

    只打印「第几条 / 左阵 / 右阵 / 是否一致」，不打印任何字段内容。
    """
    print("=== T5：真实 126_1 样本的构造器核对 ===")
    found = 0
    ok = 0
    for path in sorted(glob.glob(pattern)):
        for frames in _uplink_frames(path):
            for _off, _pkt, payload in frames:
                try:
                    info = codec.parse_payload(payload)
                except codec.CodecError:
                    continue
                if info.get("cmd") != _trial.CMD_TRIAL_FIGHT:
                    continue
                found += 1
                params = amf3.decode(info["params_plain"])[0].to_python()
                print("  第 %d 条：抓包=%s 帧偏移=%d 参数明文 %d 字节"
                      % (found, os.path.basename(path), _off, len(info["params_plain"])))
                try:
                    parsed = _trial.parse_126_1(params)
                    rebuilt = _trial.build_126_1(parsed["ta"], parsed["tb"])
                except _trial.TrialRequestError as exc:
                    print("    解析/构造失败：%s" % exc)
                    continue
                same = dict((side, rebuilt[side] == params[side]) for side in ("ta", "tb"))
                twice = _trial.parse_126_1(rebuilt) == parsed
                print("    语义一致：ta=%s tb=%s 二次往返=%s"
                      % (same["ta"], same["tb"], twice))
                if all(same.values()) and twice:
                    ok += 1
    print("真实 126_1 样本 %d 条，构造器语义一致 %d 条" % (found, ok))
    if found == 0:
        print("（本批抓包里没有 126_1；构造器只有合成数据测试）")
    return 0


def main(argv):
    cmd = argv[0] if argv else "all"
    if cmd in ("capture", "all"):
        capture_evidence()
    if cmd in ("swf", "all"):
        swf_evidence()
    if cmd in ("hash", "all"):
        hash_evidence()
    if cmd in ("trial", "all"):
        trial_evidence()
    if cmd in ("order", "all"):
        order_evidence()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
