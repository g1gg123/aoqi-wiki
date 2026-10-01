"""SWF 容器：解压（FWS/CWS/ZWS）与标签遍历。"""
import lzma
import struct
import zlib


class SwfError(Exception):
    pass


def decompress(data):
    """返回去掉 8 字节文件头后的 SWF 主体（从 RECT 开始）。"""
    if len(data) < 8:
        raise SwfError("文件太短，不是 SWF")
    sig = data[:3]
    length = struct.unpack_from("<I", data, 4)[0]
    if sig == b"FWS":
        return data[8:]
    if sig == b"CWS":
        try:
            return zlib.decompress(data[8:])
        except zlib.error as e:
            raise SwfError("zlib 解压失败：%s" % e)
    if sig == b"ZWS":
        if len(data) < 17:
            raise SwfError("ZWS 文件头不完整")
        # ZWS 的 LZMA 流没有结束标记：用"未知长度"方式解压，再按文件头长度截断
        props = data[12:17]
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
        try:
            return dec.decompress(props + b"\xff" * 8 + data[17:], max_length=length - 8)
        except lzma.LZMAError as e:
            raise SwfError("LZMA 解压失败：%s" % e)
    raise SwfError("未知的 SWF 签名：%r" % sig)


def iter_tags(body):
    """跳过 RECT、帧率、帧数，逐个产出 (标签码, 内容)，遇到 End 标签结束。"""
    if not body:
        raise SwfError("SWF 主体为空")
    nbits = body[0] >> 3
    p = (5 + nbits * 4 + 7) // 8 + 4
    while p + 2 <= len(body):
        h = struct.unpack_from("<H", body, p)[0]
        p += 2
        code, length = h >> 6, h & 0x3F
        if length == 0x3F:
            if p + 4 > len(body):
                raise SwfError("标签长度字段被截断")
            length = struct.unpack_from("<I", body, p)[0]
            p += 4
        if p + length > len(body):
            raise SwfError("标签 %d 内容被截断" % code)
        yield code, body[p:p + length]
        p += length
        if code == 0:
            return


def abc_blocks(data):
    """取出所有 DoABC（82，带 flags 与名字）和 DoABC1（72）中的 ABC 字节。"""
    out = []
    for code, payload in iter_tags(decompress(data)):
        if code == 82:
            end = payload.find(b"\x00", 4)
            if end < 0:
                raise SwfError("DoABC 标签的名字缺少结尾空字节")
            out.append(payload[end + 1:])
        elif code == 72:
            out.append(payload)
    return out


def binary_blobs(data):
    """DefineBinaryData（87）的内容，键为 SymbolClass（76）登记的类名。"""
    blobs, names = {}, {}
    try:
        _collect_blobs(data, blobs, names)
    except (ValueError, struct.error) as e:
        raise SwfError("SymbolClass/DefineBinaryData 标签残缺：%s" % e)
    return {names.get(i, str(i)): b for i, b in blobs.items()}


def _collect_blobs(data, blobs, names):
    for code, payload in iter_tags(decompress(data)):
        if code == 87:
            blobs[struct.unpack_from("<H", payload, 0)[0]] = payload[6:]
        elif code == 76:
            count = struct.unpack_from("<H", payload, 0)[0]
            p = 2
            for _ in range(count):
                char_id = struct.unpack_from("<H", payload, p)[0]
                end = payload.index(b"\x00", p + 2)
                names[char_id] = payload[p + 2:end].decode("utf-8", "replace")
                p = end + 1
