# -*- coding: utf-8 -*-
"""SeqLoader：从 socketserver 资源 SWF 的 Pixel Bender 核心里取出 `MsgSeq` 的 num1..num4。

背景（详见 `docs/research/2026-10-24-里程碑3-只读上线请求-报告.md`）：

* 客户端的 `MsgSeq` 构造时 `new SeqLoader()` → `load()`：把一段 Flash 内嵌的
  **Pixel Bender 字节码**（不是 AGAL/AGALMiniAssembler）交给 `Shader`，用 10×10 的纯色
  BitmapData 渲染（`ShaderJob`），再把结果 ByteArray 的前 4 个 `readFloat()` 交给 `int()`，
  得到 `num1..num4`（见 socketserver SWF 里 `SeqLoader.load/onComplete` 的反汇编）。
* 这段字节码以 `DefineBinaryData` 存在 SWF 里，SymbolClass 名
  `mmo.socketserver.SeqLoader_renderClass`；内容是 Flash IDE 的「NewFilter」默认模板：
  16 字节前导 + 4 条「写输出通道立即数」指令。每条 8 字节：
  `0x32`、2 字节操作数、通道掩码（0x80/0x40/0x20/0x10 = R/G/B/A）、4 字节大端 IEEE754 float。
  例：`32 01 00 80 40 00 00 00` = 给 R 通道写 2.0。
* 输出 Buffer 只由这四条立即数写入、输入像素不参与（代码总长恰好等于「前导 + 4×8」，
  没有任何空间留给运算/分支），所以 **num1..num4 是资源里的固定常量，与账号、会话无关**。
  从本机缓存资源解出的是 **2 / 653 / 471 / 1**；其中 num1=2、num4=1 与 12 份抓包 647 帧
  反解值一致，num2=653、num3=471 与登录响应 id + 会话 GUID 算出的每会话常量逐值对得上
  （证据命令：`python tools/uplink/evidence.py session`）。
* 本模块只读 `cache/play/library/socketserver~*.swf`（不联网、不写任何文件），
  解析失败一律抛中文 `SeqLoaderError`，不做任何猜测/回退。

Python 3.8 兼容；纯标准库。
"""
import glob
import math
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))       # 工作树根（tools/uplink 往上两级）


class SeqLoaderError(Exception):
    """SeqLoader 资源解析失败（中文原因，便于直接展示给使用者）。"""


# Pixel Bender 字节码（.pbj）文件头：实测 0xA5 + 版本 1（u32 LE）
PBJ_MAGIC = b"\xa5\x01\x00\x00\x00"
# SymbolClass 里登记的内嵌数据类名
RENDER_CLASS = "mmo.socketserver.SeqLoader_renderClass"
# 4 条输出通道写指令的通道掩码，顺序就是 num1..num4 的顺序（R/G/B/A）
CHANNEL_MASKS = (0x80, 0x40, 0x20, 0x10)
# 从真实抓包独立反解出的 num1 / num4（12 份抓包、647 帧一致）
OBSERVED_NUM1 = 2
OBSERVED_NUM4 = 1
# 每条输出写指令的长度：opcode(1) + 操作数(2) + 通道掩码(1) + float(4)
STORE_SIZE = 8
# 前导 16 字节：两份缓存里的 pbj 样本（socketserver / util）只有第 2、第 14 字节不同，
# 与各自声明的输入/输出数量有关；这里只校验不会变的骨架。
_PROLOGUE = re.compile(
    rb"\x30.\x00\xf1\x00\x00\x10\x00\x1d\x01\x00\xf3.\x00\x1b\x00", re.S)


class SeqConstants(object):
    """`SeqLoader` 渲染出的 4 个常量（num1..num4）及来源信息。"""

    __slots__ = ("num1", "num2", "num3", "num4", "swf", "blob_len", "masks")

    def __init__(self, num1, num2, num3, num4, swf=None, blob_len=None,
                 masks=CHANNEL_MASKS):
        self.num1 = int(num1)
        self.num2 = int(num2)
        self.num3 = int(num3)
        self.num4 = int(num4)
        self.swf = swf
        self.blob_len = blob_len
        self.masks = tuple(masks)

    def as_tuple(self):
        return (self.num1, self.num2, self.num3, self.num4)

    def __repr__(self):
        return "<SeqConstants num1=%d num2=%d num3=%d num4=%d>" % self.as_tuple()


def default_cache_library():
    """本机缓存里的 `cache/play/library`（主仓库只读）。

    工作树在 `<主仓库>/.worktree/<名>` 下：工作树根往上两级才是主仓库；
    若从主仓库直接跑则退回 `<仓库根>/cache/play/library`。
    """
    main_root = os.path.dirname(os.path.dirname(ROOT))
    candidates = [
        os.path.join(main_root, "cache", "play", "library"),
        os.path.join(ROOT, "cache", "play", "library"),
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    raise SeqLoaderError("找不到缓存目录 cache/play/library（试过：%s）"
                         % "、".join(candidates))


def find_session_swf(cache_library=None, swf_path=None):
    """定位 socketserver SWF。给了 `swf_path` 就直接用，否则取版本号最新的那份。"""
    if swf_path:
        if not os.path.isfile(swf_path):
            raise SeqLoaderError("指定的 SWF 不存在：%s" % swf_path)
        return swf_path
    library = cache_library or default_cache_library()
    paths = glob.glob(os.path.join(library, "socketserver~*.swf"))
    if not paths:
        raise SeqLoaderError("缓存目录里没有 socketserver~*.swf：%s" % library)

    def version_of(path):
        m = re.search(r"~(\d+)\.swf$", os.path.basename(path))
        return int(m.group(1)) if m else -1

    paths.sort(key=lambda p: (version_of(p), p))
    return paths[-1]


def load_render_blob(swf_path):
    """从 SWF 读出 `SeqLoader_renderClass` 的内嵌二进制（Pixel Bender 字节码）。"""
    try:
        from aoqi_client import swf as _swf
    except ImportError:                                  # 直接跑脚本时把仓库根放进 sys.path
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from aoqi_client import swf as _swf
    try:
        with open(swf_path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise SeqLoaderError("读不了 SWF：%s（%s）" % (swf_path, exc))
    try:
        blobs = _swf.binary_blobs(data)
    except _swf.SwfError as exc:
        raise SeqLoaderError("SWF 的 SymbolClass/DefineBinaryData 解析失败：%s" % exc)
    blob = blobs.get(RENDER_CLASS)
    if blob is None:
        raise SeqLoaderError("SWF 里没有内嵌数据类 %s（只有 %s）"
                             % (RENDER_CLASS, "、".join(sorted(blobs)) or "无"))
    return blob


def parse_filter_name(blob):
    """读 pbj 里的过滤器名（模板默认是 NewFilter）；结构不认识时返回 None。"""
    blob = bytes(blob)
    if len(blob) < 8 or blob[5] != 0xA4:
        return None
    length = struct.unpack_from("<H", blob, 6)[0]
    end = 8 + length
    if end > len(blob):
        return None
    return blob[8:end].decode("utf-8", "replace")


def _parse_store_records(data):
    """把「4 条输出通道立即数」解析成 [(掩码, 整数值)]；结构不符抛 SeqLoaderError。"""
    if not data or len(data) % STORE_SIZE:
        raise SeqLoaderError("代码段长度 %d 不是 %d 的整数倍，不是预期的纯立即数 shader"
                             % (len(data), STORE_SIZE))
    records = []
    for i in range(0, len(data), STORE_SIZE):
        rec = data[i:i + STORE_SIZE]
        if rec[0] != 0x32:
            raise SeqLoaderError("代码段第 %d 条的 opcode 是 0x%02X，不是写通道立即数（0x32）"
                                 % (i // STORE_SIZE + 1, rec[0]))
        mask = rec[3]
        value = struct.unpack(">f", rec[4:8])[0]
        if not math.isfinite(value):
            raise SeqLoaderError("第 %d 条的立即数不是有限 float" % (i // STORE_SIZE + 1))
        ivalue = int(round(value))
        if abs(value - ivalue) > 1e-6:
            raise SeqLoaderError("第 %d 条的立即数 %r 不是整数（客户端会 int() 截断，"
                                 "预期是精确整数）" % (i // STORE_SIZE + 1, value))
        if ivalue < 0 or ivalue > 0x7FFFFFFF:
            raise SeqLoaderError("第 %d 条的立即数 %d 超出 int32 范围"
                                 % (i // STORE_SIZE + 1, ivalue))
        records.append((mask, ivalue))
    return records


def parse_render_code(blob):
    """解析 pbj：定位前导与 4 条写通道指令，返回结构信息 dict。

    只接受「前导之后恰好 4 条、通道顺序为 R/G/B/A」的形状；其它形状一律报错，
    避免把别的 shader 误当成 SeqLoader。
    """
    blob = bytes(blob)
    if len(blob) < len(PBJ_MAGIC) + 16 + STORE_SIZE * 4:
        raise SeqLoaderError("内嵌 shader 只有 %d 字节，太短，不是 SeqLoader 的 pbj" % len(blob))
    if blob[:len(PBJ_MAGIC)] != PBJ_MAGIC:
        raise SeqLoaderError("内嵌数据不是 Pixel Bender 字节码（文件头 %s）"
                             % blob[:8].hex(" "))
    starts = [m.start() for m in _PROLOGUE.finditer(blob)]
    candidates = []
    for start in starts:
        rest = blob[start + 16:]
        if len(rest) != STORE_SIZE * 4:
            continue
        try:
            records = _parse_store_records(rest)
        except SeqLoaderError:
            continue
        candidates.append((start, records))
    if not candidates:
        raise SeqLoaderError("没有找到「16 字节前导 + 4 条通道立即数」的 SeqLoader 形状"
                             "（前导候选 %d 个）" % len(starts))
    if len(candidates) > 1:
        raise SeqLoaderError("找到 %d 个候选形状，无法唯一确定 SeqLoader" % len(candidates))
    start, records = candidates[0]
    masks = tuple(r[0] for r in records)
    if masks != CHANNEL_MASKS:
        raise SeqLoaderError("通道掩码顺序是 %s，预期 %s"
                             % (["0x%02X" % m for m in masks],
                                ["0x%02X" % m for m in CHANNEL_MASKS]))
    return {
        "filter": parse_filter_name(blob),
        "blob_len": len(blob),
        "code_offset": start,
        "code_len": len(blob) - start,
        "masks": masks,
        "values": tuple(r[1] for r in records),
    }


def extract_constants(blob):
    """从内嵌 shader 字节码直接算出 (num1, num2, num3, num4)。"""
    info = parse_render_code(blob)
    return tuple(info["values"])


def load_constants(swf_path=None, cache_library=None, check_observed=True):
    """读取缓存资源并返回 `SeqConstants`（默认核对真实抓包实测的 num1=2、num4=1）。"""
    path = find_session_swf(cache_library=cache_library, swf_path=swf_path)
    blob = load_render_blob(path)
    num1, num2, num3, num4 = extract_constants(blob)
    if check_observed:
        if num1 != OBSERVED_NUM1 or num4 != OBSERVED_NUM4:
            raise SeqLoaderError(
                "资源解出的 num1/num4 = %d/%d，与真实抓包实测的 %d/%d 不一致；"
                "客户端资源可能已更新，拒绝用未知常量上线"
                % (num1, num4, OBSERVED_NUM1, OBSERVED_NUM4))
    if num2 <= 0 or num3 <= 0:
        raise SeqLoaderError("num2/num3 不是正数（%d/%d），拒绝使用" % (num2, num3))
    return SeqConstants(num1, num2, num3, num4, swf=os.path.basename(path),
                        blob_len=len(blob))
