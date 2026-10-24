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
import trial_request as _trial               # noqa: E402
from aoqi_client import pcap, swf as _swf    # noqa: E402

# 本工作树在 主仓库/.worktree/<名字> 下，所以主仓库 = ROOT 往上两级
MAIN_ROOT = os.path.dirname(os.path.dirname(ROOT))
DEFAULT_SWF = os.path.join(
    MAIN_ROOT, "cache", "play", "library", "socketserver~2026031930345358.swf")
DEFAULT_CAPTURE_GLOB = os.path.join(MAIN_ROOT, "capture", "*.pcapng")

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
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
