"""测试辅助：构造最小 SWF、ABC 与 AVM2 字节码。"""
import lzma
import struct
import zlib


def tag(code, payload):
    """编码一个 SWF 标签；长度 >= 63 时使用长格式。"""
    if len(payload) < 63:
        return struct.pack("<H", (code << 6) | len(payload)) + payload
    return struct.pack("<HI", (code << 6) | 0x3F, len(payload)) + payload


def make_swf(tags, sig=b"FWS"):
    """RECT 取 nbits=0（1 字节），帧率与帧数各 2 字节，最后补 End 标签。"""
    body = b"\x00" + b"\x00\x18\x01\x00" + b"".join(tags) + tag(0, b"")
    length = len(body) + 8
    if sig == b"FWS":
        return b"FWS\x0a" + struct.pack("<I", length) + body
    if sig == b"CWS":
        return b"CWS\x0a" + struct.pack("<I", length) + zlib.compress(body)
    if sig == b"ZWS":
        alone = lzma.compress(body, format=lzma.FORMAT_ALONE)
        props, data = alone[:5], alone[13:]
        return b"ZWS\x0d" + struct.pack("<II", length, len(data)) + props + data
    raise ValueError(sig)


def symbol_class(pairs):
    out = struct.pack("<H", len(pairs))
    for char_id, name in pairs:
        out += struct.pack("<H", char_id) + name.encode("utf-8") + b"\x00"
    return tag(76, out)


def binary_data(char_id, data):
    return tag(87, struct.pack("<HI", char_id, 0) + data)


def do_abc(abc_bytes, name=b"frame1"):
    return tag(82, struct.pack("<I", 1) + name + b"\x00" + abc_bytes)


def u30(n):
    n &= 0xFFFFFFFF
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def build_abc(strings, names, code, ints=(), param_names=None):
    """构造只含一个方法（下标 0）及其方法体的 ABC。

    strings：字符串常量（下标从 1 开始）；names：作为 QName 名字的字符串下标列表，
    第 i 个 QName 的 multiname 下标为 i+1；param_names：方法参数名的字符串下标列表。
    """
    out = struct.pack("<HH", 16, 46)
    out += u30(len(ints) + 1) + b"".join(u30(i) for i in ints) if ints else u30(0)
    out += u30(0) + u30(0)  # uint、double 常量池为空
    out += u30(len(strings) + 1)
    for s in strings:
        raw = s.encode("utf-8")
        out += u30(len(raw)) + raw
    out += u30(2) + b"\x16" + u30(0)  # 1 个包命名空间
    out += u30(0)  # ns_set
    out += u30(len(names) + 1)
    for si in names:
        out += b"\x07" + u30(1) + u30(si)
    pn = param_names or []
    out += u30(1) + u30(len(pn)) + u30(0) + b"".join(u30(0) for _ in pn) + u30(0)
    out += bytes([0x80 if pn else 0]) + b"".join(u30(i) for i in pn)
    out += u30(0) + u30(0) + u30(0)  # metadata、class、script 均为空
    out += u30(1) + u30(0) + u30(10) + u30(1) + u30(0) + u30(1) + u30(len(code)) + code
    out += u30(0) + u30(0)
    return out


def asm(*instructions):
    """把 (操作名, 参数...) 编码成字节码；参数按 OPS 中的格式编码。"""
    from aoqi_client.avm import OPS
    by_name = {name: (code, fmt) for code, (name, fmt) in OPS.items()}
    out = bytearray()
    for ins in instructions:
        name, args = ins[0], ins[1:]
        code, fmt = by_name[name]
        out.append(code)
        for f, a in zip(fmt, args):
            if f == "u":
                out += u30(a)
            elif f == "b":
                out.append(a & 0xFF)
            elif f == "s":
                out += (a & 0xFFFFFF).to_bytes(3, "little")
    return bytes(out)
