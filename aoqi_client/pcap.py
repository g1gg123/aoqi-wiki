"""读取 pcapng，按 TCP 序号重组各条流（兼容 pktmon 的重复包）。"""
import struct
from collections import OrderedDict

SHB = 0x0A0D0D0A
BYTE_ORDER_MAGIC = 0x1A2B3C4D


class PcapError(Exception):
    pass


class Stream(object):
    """一条单向 TCP 流。gaps 是没有任何包覆盖的区间 [start, end)，已用 0 填充。"""

    def __init__(self, key, data, gaps, first_ts):
        self.key = key            # (src, sport, dst, dport)
        self.data = data
        self.gaps = gaps
        self.first_ts = first_ts  # 第一个包的时间戳（秒）


def _tsresol(options):
    """IDB 选项里的 if_tsresol（代码 9），返回每秒的刻度数；缺省为微秒。"""
    i = 0
    while i + 4 <= len(options):
        code, length = struct.unpack_from("<HH", options, i)
        if code == 0:
            break
        if code == 9 and length >= 1:
            v = options[i + 4]
            return 2 ** (v & 0x7F) if v & 0x80 else 10 ** v
        i += 4 + length + (-length) % 4
    return 10 ** 6


def iter_packets(data):
    """逐个产出 (linktype, 时间戳秒, 链路层帧)。文件尾部截断时，已读到的包照常产出。"""
    if len(data) < 12 or struct.unpack_from("<I", data, 0)[0] != SHB:
        raise PcapError("不是 pcapng 文件（文件头不对）")
    if struct.unpack_from("<I", data, 8)[0] != BYTE_ORDER_MAGIC:
        raise PcapError("只支持小端字节序的 pcapng 文件")
    links = []
    i = 0
    while i + 12 <= len(data):
        btype, total = struct.unpack_from("<II", data, i)
        if total < 12 or i + total > len(data):
            break
        if btype == SHB:
            links = []
        elif btype == 1:
            linktype = struct.unpack_from("<H", data, i + 8)[0]
            links.append((linktype, _tsresol(data[i + 16:i + total - 4])))
        elif btype == 6:
            ifid, hi, lo, cap = struct.unpack_from("<IIII", data, i + 8)
            linktype, scale = links[ifid] if ifid < len(links) else (1, 10 ** 6)
            yield linktype, ((hi << 32) | lo) / float(scale), data[i + 28:i + 28 + cap]
        i += total


def _parse_tcp(linktype, frame):
    """返回 ((src, sport, dst, dport), seq, payload)；不是 IPv4/TCP 时返回 None。"""
    if linktype == 1:
        off, etype = 14, frame[12:14]
        if etype == b"\x81\x00":
            off, etype = 18, frame[16:18]
        if etype != b"\x08\x00":
            return None
    elif linktype in (101, 228):   # 裸 IP / 裸 IPv4
        off = 0
    else:
        return None
    if len(frame) < off + 20 or frame[off] >> 4 != 4 or frame[off + 9] != 6:
        return None
    ihl = (frame[off] & 15) * 4
    total = struct.unpack_from(">H", frame, off + 2)[0]
    t = off + ihl
    if len(frame) < t + 20:
        return None
    sport, dport, seq = struct.unpack_from(">HHI", frame, t)
    doff = (frame[t + 12] >> 4) * 4
    # pktmon 记录的大包（TSO）IP 总长可能为 0，此时以帧长为准；否则按总长去掉以太网填充
    end = min(off + total, len(frame)) if total else len(frame)
    src = ".".join(str(b) for b in frame[off + 12:off + 16])
    dst = ".".join(str(b) for b in frame[off + 16:off + 20])
    return (src, sport, dst, dport), seq, frame[t + doff:end]


def _assemble(key, segs, first_ts):
    first = next(iter(segs))
    rel = {}
    for s, p in segs.items():
        r = (s - first) & 0xFFFFFFFF
        if r >= 0x80000000:      # 比第一个包更早的序号（乱序到达）
            r -= 0x100000000
        rel[r] = p
    lo = min(rel)
    buf = bytearray()
    gaps = []
    for r in sorted(rel):
        pos = r - lo
        if pos > len(buf):
            gaps.append((len(buf), pos))
            buf += b"\x00" * (pos - len(buf))
        buf[pos:pos + len(rel[r])] = rel[r]
    return Stream(key, bytes(buf), gaps, first_ts)


def tcp_streams(data):
    """{(src, sport, dst, dport): Stream}，按首包出现顺序排列。"""
    segs = OrderedDict()
    first_ts = {}
    for linktype, ts, frame in iter_packets(data):
        parsed = _parse_tcp(linktype, frame)
        if not parsed or not parsed[2]:
            continue
        key, seq, payload = parsed
        m = segs.setdefault(key, OrderedDict())
        first_ts.setdefault(key, ts)
        if len(payload) > len(m.get(seq, b"")):   # 重复包只保留一份（取较长的）
            m[seq] = payload
    return OrderedDict((k, _assemble(k, m, first_ts[k])) for k, m in segs.items())


DEFAULT_GAME_PORTS = (8000, 8001)


def server_streams(data, port=8000):
    """源端口匹配 port（支持单个端口 int 或端口集合/元组，如 (8000, 8001)）的下行流列表。"""
    if isinstance(port, int):
        ports = (port,)
    else:
        ports = tuple(int(p) for p in port)
    return [s for k, s in tcp_streams(data).items() if k[1] in ports]
