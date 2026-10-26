"""测试辅助：构造 AMF3 字节、游戏下行帧与最小 pcapng。"""
import struct

POLICY = (b'<cross-domain-policy><allow-access-from domain="*" to-ports="*"/>'
          b'</cross-domain-policy>\x00')


def u29(n):
    """AMF3 变长整数（调用方保证 0 <= n < 2**29）。"""
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return bytes([(n >> 7) | 0x80, n & 0x7F])
    if n < 0x200000:
        return bytes([(n >> 14) | 0x80, ((n >> 7) & 0x7F) | 0x80, n & 0x7F])
    return bytes([(n >> 22) | 0x80, ((n >> 15) & 0x7F) | 0x80, ((n >> 8) & 0x7F) | 0x80, n & 0xFF])


class Amf3Writer(object):
    """测试用的 AMF3 编码器：会复用字符串与 traits 引用，不产生对象引用。"""

    def __init__(self):
        self.strs = {}
        self.traits = {}
        self.out = bytearray()

    def string(self, s):
        if s == "":
            self.out += b"\x01"
        elif s in self.strs:
            self.out += u29(self.strs[s] << 1)
        else:
            self.strs[s] = len(self.strs)
            b = s.encode("utf-8")
            self.out += u29((len(b) << 1) | 1) + b

    def value(self, v):
        if v is None:
            self.out += b"\x01"
        elif v is False:
            self.out += b"\x02"
        elif v is True:
            self.out += b"\x03"
        elif isinstance(v, int) and -(1 << 28) <= v < (1 << 28):
            self.out += b"\x04" + u29(v & 0x1FFFFFFF)
        elif isinstance(v, (int, float)):
            self.out += b"\x05" + struct.pack(">d", v)
        elif isinstance(v, str):
            self.out += b"\x06"
            self.string(v)
        elif isinstance(v, list):
            self.out += b"\x09" + u29((len(v) << 1) | 1) + b"\x01"
            for x in v:
                self.value(x)
        elif isinstance(v, dict):
            keys = tuple(v)
            self.out += b"\x0a"
            if keys in self.traits:
                self.out += u29((self.traits[keys] << 2) | 1)
            else:
                self.traits[keys] = len(self.traits)
                self.out += u29((len(keys) << 4) | 3)   # sealed、内联 traits
                self.string("")                          # 匿名类
                for k in keys:
                    self.string(k)
            for k in keys:
                self.value(v[k])
        else:
            raise TypeError(v)


def amf3(v):
    w = Amf3Writer()
    w.value(v)
    return bytes(w.out)


def frame(body, flag=1):
    """一帧：4 字节大端长度 + 1 字节标志 + 消息体；body 为 dict 时按 AMF3 编码。"""
    payload = bytes([flag]) + (amf3(body) if isinstance(body, dict) else body)
    return struct.pack(">I", len(payload)) + payload


def _block(btype, body):
    pad = (-len(body)) % 4
    total = 12 + len(body) + pad
    return struct.pack("<II", btype, total) + body + b"\x00" * pad + struct.pack("<I", total)


def ip_tcp(src, dst, sport, dport, seq, payload):
    tcp = struct.pack(">HHIIBBHHH", sport, dport, seq, 0, 5 << 4, 0x18, 65535, 0, 0)
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp) + len(payload), 0, 0, 64, 6, 0,
                     bytes(int(x) for x in src.split(".")), bytes(int(x) for x in dst.split(".")))
    return ip + tcp + payload


def ether(packet):
    return b"\x00" * 12 + b"\x08\x00" + packet


def pcapng(frames, linktype=1, ts_us=1790863110000000, ts_us_list=None):
    """frames：链路层帧列表；时间戳为微秒，默认逐包加 1。

    给了 `ts_us_list`（与 frames 等长的微秒列表）就逐包用它——测试「不同到达时间」用；
    不给时行为与以前完全一致。
    """
    out = _block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    out += _block(1, struct.pack("<HHI", linktype, 0, 0))
    for n, f in enumerate(frames):
        t = ts_us_list[n] if ts_us_list is not None else ts_us + n
        out += _block(6, struct.pack("<IIIII", 0, t >> 32, t & 0xFFFFFFFF, len(f), len(f)) + f)
    return out


def server_segments(data, size, seq=1000, server="111.231.140.105", client="192.168.3.8"):
    """把下行字节按 size 切成以太网帧，返回帧列表（按顺序）。"""
    out = []
    for i in range(0, len(data), size):
        out.append(ether(ip_tcp(server, client, 8000, 63527, (seq + i) & 0xFFFFFFFF, data[i:i + size])))
    return out
