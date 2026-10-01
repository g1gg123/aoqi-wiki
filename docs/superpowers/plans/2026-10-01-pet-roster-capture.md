# 精灵养成抓包解析与阵型代码解读（第一期）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 pktmon 被动抓包，读取使用者本人账号背包精灵的养成后最终属性；解读阵型代码并匹配到背包精灵；输出 `output/roster.json` 和 `output/roster.xlsx`。

**Architecture:** 纯 Python 管线：

1. `capture` 调用 pktmon 抓包，得到 pcapng；
2. `pcap` 重组服务器端口 8000 的下行 TCP 流；
3. `gamemsg` 切帧、解 AMF3，取最后一条 `2_1_10`，把 `pl` 转成精灵记录；
4. 用现有的 `resources` / `extract` 解析图鉴，得到皮肤 → 本体的对应关系；
5. `formation_code` 解码阵型代码并匹配精灵；
6. `roster_export` 输出 JSON 和 Excel；
7. `roster_main.py` 是命令行入口。

所有解析都是纯函数。抓包的命令执行器、管理员检查、下载器都可以注入，方便测试。

**Tech Stack:** Python 3.8 标准库（struct、base64、re、subprocess、ctypes）、openpyxl、pytest。不新增依赖。

**Spec:** `docs/superpowers/specs/2026-10-01-pet-roster-capture-design.md`

## Global Constraints

- 兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match` 语句，不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律使用简体中文。
- 不新增第三方依赖（`requirements.txt` 不变）。
- 只被动读取下行数据：不向游戏服务器发送任何数据，不解析上行。
- 游戏端口固定为 `8000`；pktmon 过滤器名为 `AOQI`；抓包必须带 `--pkt-size 0`。
- 精灵数据的命令号为 `2_1_10`，取**最后一条**。
- `fp` 的 12 项顺序：生命、物攻、物防、魔攻、魔防、超攻、超防、速度、超物攻、超物防、超魔攻、超魔防。
- `fep` 的 6 项顺序：暴击、防暴、命中、闪避、破击、格挡。
- 阵型代码格式为 `AQ` + Base64 + `LEGEND`；`ar` 缺省 = 契约，`1` = 召唤，`2` = 神使。
- 界面位置：第 r 行第 c 列（从 0 开始）对应格子编号 `(2-c)*3 + r`。
- **不提交任何真实抓包**：`capture/` 已在 `.gitignore` 中，测试只用合成数据。
- 每个任务完成后运行全部测试：`python -m pytest -q`，必须全部通过。

## Review Focus

- 同一次抓包里重新登录了两次，出现两条 `2_1_10`：应取最后一条。Task 3 的 `test_find_pet_list_takes_last` 覆盖。
- 阵型代码复制时带了首尾空格或换行，或者丢了末尾的 `=`：应照常解析。Task 4 的 `test_decode_code2_key_order_varies` 和 `test_decode_without_padding_and_negative` 覆盖。
- 抓包等待期间按了 Ctrl+C：必须执行 `pktmon stop`，不能让系统一直挂着抓包。Task 5 的 `test_stop_runs_on_interrupt` 覆盖。
- 精灵数据之前有丢包（缺口被填了 0）：应提示重新抓包，而不是输出错误的数值。Task 3 的 `test_find_pet_list_gap_before_is_fatal` 覆盖。
- 输出时 Excel 文件正被打开：JSON 照常写出，退出码为 1。Task 8 的 `test_run_xlsx_locked_keeps_json` 覆盖。

---

### Task 1: AMF3 解码器与测试辅助代码

**Files:**
- Create: `tests/client/netbuild.py`（AMF3 编码器、帧、pcapng 构造器，后续任务的测试共用）
- Create: `aoqi_client/amf3.py`
- Test: `tests/client/test_amf3.py`

**Interfaces:**
- Produces: `aoqi_client.amf3.decode(data: bytes, offset: int = 0) -> (value, end_offset)`；`Amf3Error(Exception)`。
  - 值的类型：None、bool、int、float、str、bytes（bytearray 类型）、list；对象为 dict，有类名时带 `_class` 键；带关联部分的数组为 `{"_assoc": dict, "_list": list}`。
- Produces（测试辅助）：`tests.client.netbuild` 中的 `amf3(v) -> bytes`、`frame(body, flag=1) -> bytes`、`POLICY: bytes`、`pcapng(frames, linktype=1, ts_us=...) -> bytes`、`ether(packet)`、`ip_tcp(src, dst, sport, dport, seq, payload)`、`server_segments(data, size, seq=1000, ...) -> List[bytes]`、`_block(btype, body)`。

- [ ] **Step 1: 写测试辅助代码 `tests/client/netbuild.py`**

```python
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


def pcapng(frames, linktype=1, ts_us=1790863110000000):
    """frames：链路层帧列表；时间戳为微秒，逐包加 1。"""
    out = _block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    out += _block(1, struct.pack("<HHI", linktype, 0, 0))
    for n, f in enumerate(frames):
        t = ts_us + n
        out += _block(6, struct.pack("<IIIII", 0, t >> 32, t & 0xFFFFFFFF, len(f), len(f)) + f)
    return out


def server_segments(data, size, seq=1000, server="111.231.140.105", client="192.168.3.8"):
    """把下行字节按 size 切成以太网帧，返回帧列表（按顺序）。"""
    out = []
    for i in range(0, len(data), size):
        out.append(ether(ip_tcp(server, client, 8000, 63527, (seq + i) & 0xFFFFFFFF, data[i:i + size])))
    return out
```

- [ ] **Step 2: 写失败的测试 `tests/client/test_amf3.py`**

```python
import struct

import pytest

from aoqi_client.amf3 import Amf3Error, decode
from tests.client.netbuild import amf3


def test_scalars():
    assert decode(b"\x01")[0] is None
    assert decode(b"\x02")[0] is False
    assert decode(b"\x03")[0] is True
    assert decode(b"\x05" + struct.pack(">d", 4461586.0))[0] == 4461586.0
    assert decode(amf3("雍华绮羽·女帝"))[0] == "雍华绮羽·女帝"


@pytest.mark.parametrize("n", [0, 1, 127, 128, 16383, 16384, 2097151, 2097152, (1 << 28) - 1,
                               -1, -128, -(1 << 28)])
def test_integer_boundaries(n):
    assert decode(amf3(n))[0] == n


def test_returns_end_offset():
    data = amf3("ab") + b"\xff"
    assert decode(data) == ("ab", 4)
    assert decode(b"\x00" + amf3(5), offset=1) == (5, 3)


def test_object_with_string_and_traits_refs():
    msg = {"_cmd": "2_1_10", "pl": [{"id": 2102, "n": "甲", "fp": "1#2"},
                                    {"id": 1420, "n": "甲", "fp": "3#4"}]}
    data = amf3(msg)
    assert data.count("甲".encode("utf-8")) == 1      # 第二次是字符串引用
    assert decode(data)[0] == msg


def test_dynamic_object():
    # 0x0b = 内联对象 + 内联 traits + 动态，0 个 sealed 成员
    data = b"\x0a\x0b\x01" + b"\x03k" + b"\x04\x07" + b"\x01"
    assert decode(data)[0] == {"k": 7}


def test_object_reference():
    # 外层数组两个元素：同一个对象，第二次用对象引用（下标 1，因为下标 0 是数组本身）
    inner = b"\x0a\x13\x01\x03a" + b"\x04\x01"
    data = b"\x09\x05\x01" + inner + b"\x0a\x02"
    v = decode(data)[0]
    assert v == [{"a": 1}, {"a": 1}] and v[0] is v[1]


def test_array_with_associative_part():
    data = b"\x09\x03" + b"\x03k\x04\x02" + b"\x01" + b"\x04\x09"
    assert decode(data)[0] == {"_assoc": {"k": 2}, "_list": [9]}


def test_bytearray_and_xml():
    assert decode(b"\x0c\x07abc")[0] == b"abc"
    assert decode(b"\x0b\x05<a")[0] == "<a"


def test_class_name_kept():
    data = b"\x0a\x13" + b"\x05Pt" + b"\x03x" + b"\x04\x01"
    assert decode(data)[0] == {"_class": "Pt", "x": 1}


def test_unknown_marker():
    with pytest.raises(Amf3Error, match="0x11"):
        decode(b"\x11")


def test_externalizable_rejected():
    with pytest.raises(Amf3Error, match="externalizable"):
        decode(b"\x0a\x07\x05Ex")


def test_truncated():
    with pytest.raises(Amf3Error, match="意外结束"):
        decode(amf3("abcdef")[:4])


def test_bad_reference():
    with pytest.raises(Amf3Error, match="引用"):
        decode(b"\x06\x04")
```

- [ ] **Step 3: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_amf3.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.amf3'`

- [ ] **Step 4: 实现 `aoqi_client/amf3.py`**

```python
"""AMF3 解码（只读，覆盖游戏下行消息用到的全部类型）。"""
import struct


class Amf3Error(Exception):
    pass


class _Reader(object):
    def __init__(self, data, pos):
        self.b = data
        self.i = pos
        self.strs = []
        self.objs = []
        self.traits = []

    def byte(self):
        if self.i >= len(self.b):
            raise Amf3Error("数据在偏移 %d 处意外结束" % self.i)
        v = self.b[self.i]
        self.i += 1
        return v

    def take(self, n):
        if self.i + n > len(self.b):
            raise Amf3Error("数据在偏移 %d 处意外结束（还需要 %d 字节）" % (self.i, n))
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u29(self):
        v = 0
        for _ in range(3):
            c = self.byte()
            v = (v << 7) | (c & 0x7F)
            if not c & 0x80:
                return v
        return (v << 8) | self.byte()

    def ref(self, table, idx, what):
        if idx >= len(table):
            raise Amf3Error("%s引用越界（下标 %d）@%d" % (what, idx, self.i))
        return table[idx]

    def string(self):
        r = self.u29()
        if not r & 1:
            return self.ref(self.strs, r >> 1, "字符串")
        n = r >> 1
        if n == 0:
            return ""
        s = self.take(n).decode("utf-8", "replace")
        self.strs.append(s)
        return s

    def value(self):
        pos = self.i
        m = self.byte()
        if m in (0x00, 0x01):
            return None
        if m == 0x02:
            return False
        if m == 0x03:
            return True
        if m == 0x04:
            v = self.u29()
            return v - (1 << 29) if v & (1 << 28) else v
        if m == 0x05:
            return struct.unpack(">d", self.take(8))[0]
        if m == 0x06:
            return self.string()
        if m in (0x07, 0x0B, 0x0C):   # xml-doc / xml / bytearray
            r = self.u29()
            if not r & 1:
                return self.ref(self.objs, r >> 1, "对象")
            raw = self.take(r >> 1)
            v = raw if m == 0x0C else raw.decode("utf-8", "replace")
            self.objs.append(v)
            return v
        if m == 0x08:                  # date
            r = self.u29()
            if not r & 1:
                return self.ref(self.objs, r >> 1, "对象")
            v = struct.unpack(">d", self.take(8))[0]
            self.objs.append(v)
            return v
        if m == 0x09:
            return self.array()
        if m == 0x0A:
            return self.object()
        raise Amf3Error("未知的 AMF3 类型标记 0x%02x @%d" % (m, pos))

    def array(self):
        r = self.u29()
        if not r & 1:
            return self.ref(self.objs, r >> 1, "对象")
        slot = len(self.objs)
        self.objs.append(None)
        assoc = {}
        while True:
            k = self.string()
            if k == "":
                break
            assoc[k] = self.value()
        dense = []
        result = {"_assoc": assoc, "_list": dense} if assoc else dense
        self.objs[slot] = result
        for _ in range(r >> 1):
            dense.append(self.value())
        return result

    def object(self):
        r = self.u29()
        if not r & 1:
            return self.ref(self.objs, r >> 1, "对象")
        if not r & 2:
            cname, dynamic, names = self.ref(self.traits, r >> 2, "traits ")
        elif r & 4:
            raise Amf3Error("不支持 externalizable 对象 @%d" % self.i)
        else:
            dynamic = bool(r & 8)
            cname = self.string()
            names = [self.string() for _ in range(r >> 4)]
            self.traits.append((cname, dynamic, names))
        obj = {}
        self.objs.append(obj)
        if cname:
            obj["_class"] = cname
        for k in names:
            obj[k] = self.value()
        if dynamic:
            while True:
                k = self.string()
                if k == "":
                    break
                obj[k] = self.value()
        return obj


def decode(data, offset=0):
    """从 offset 处解码一个 AMF3 值，返回 (值, 结束偏移)。"""
    r = _Reader(data, offset)
    return r.value(), r.i
```

- [ ] **Step 5: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_amf3.py -q`
Expected: 24 passed

- [ ] **Step 6: 运行全部测试并提交**

```bash
python -m pytest -q
git add tests/client/netbuild.py tests/client/test_amf3.py aoqi_client/amf3.py
git commit -m "feat: AMF3 解码器"
```

---

### Task 2: pcapng 读取与 TCP 流重组

**Files:**
- Create: `aoqi_client/pcap.py`
- Test: `tests/client/test_pcap.py`

**Interfaces:**
- Consumes: `tests.client.netbuild` 中的 `_block`、`ether`、`ip_tcp`、`pcapng`、`server_segments`（Task 1）。
- Produces:
  - `PcapError(Exception)`；
  - `Stream`：属性 `key`（(src, sport, dst, dport)）、`data: bytes`、`gaps: List[(start, end)]`、`first_ts: float`，构造函数为 `Stream(key, data, gaps, first_ts)`；
  - `iter_packets(data) -> Iterator[(linktype, ts_seconds, frame)]`；
  - `tcp_streams(data) -> OrderedDict[key, Stream]`；
  - `server_streams(data, port=8000) -> List[Stream]`。

- [ ] **Step 1: 写失败的测试 `tests/client/test_pcap.py`**

```python
import struct

import pytest

from aoqi_client.pcap import PcapError, iter_packets, server_streams, tcp_streams
from tests.client.netbuild import _block, ether, ip_tcp, pcapng, server_segments

DATA = bytes(range(256)) * 4


def test_iter_packets_linktype_and_timestamp():
    f = ether(ip_tcp("1.2.3.4", "5.6.7.8", 8000, 1, 0, b"x"))
    pk = list(iter_packets(pcapng([f], ts_us=1500000)))
    assert pk == [(1, 1.5, f)]


def test_iter_packets_tsresol_option():
    # IDB 带 if_tsresol=9（纳秒）
    opts = struct.pack("<HHB3x", 9, 1, 9) + struct.pack("<HH", 0, 0)
    data = _block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    data += _block(1, struct.pack("<HHI", 1, 0, 0) + opts)
    data += _block(6, struct.pack("<IIIII", 0, 0, 2000000000, 1, 1) + b"z")
    assert list(iter_packets(data)) == [(1, 2.0, b"z")]


def test_bad_header():
    with pytest.raises(PcapError, match="pcapng"):
        list(iter_packets(b"\xd4\xc3\xb2\xa1" + b"\x00" * 20))


def test_truncated_tail_keeps_earlier_packets():
    f = ether(ip_tcp("1.2.3.4", "5.6.7.8", 8000, 1, 0, b"x"))
    data = pcapng([f, f])
    assert len(list(iter_packets(data[:-10]))) == 1


def test_reassemble_in_order():
    s = server_streams(pcapng(server_segments(DATA, 100)))
    assert len(s) == 1 and s[0].data == DATA and s[0].gaps == []
    assert s[0].key == ("111.231.140.105", 8000, "192.168.3.8", 63527)
    assert s[0].first_ts == pytest.approx(1790863110.0)


def test_duplicates_and_out_of_order():
    segs = server_segments(DATA, 100)
    frames = [segs[2], segs[0], segs[0], segs[1], segs[2]] + segs[3:] + [segs[5]]
    s = server_streams(pcapng(frames))[0]
    assert s.data == DATA and s.gaps == []


def test_gap_recorded_and_zero_filled():
    segs = server_segments(DATA, 100)
    del segs[3]
    s = server_streams(pcapng(segs))[0]
    assert s.gaps == [(300, 400)]
    assert s.data[300:400] == b"\x00" * 100 and s.data[400:] == DATA[400:]


def test_sequence_wraparound():
    s = server_streams(pcapng(server_segments(DATA, 100, seq=0xFFFFFF00)))[0]
    assert s.data == DATA


def test_raw_ip_linktype_and_vlan():
    raw = ip_tcp("111.231.140.105", "10.0.0.2", 8000, 5, 7, b"abc")
    assert server_streams(pcapng([raw], linktype=101))[0].data == b"abc"
    vlan = b"\x00" * 12 + b"\x81\x00\x00\x01\x08\x00" + raw
    assert server_streams(pcapng([vlan]))[0].data == b"abc"


def test_ethernet_padding_ignored():
    f = ether(ip_tcp("111.231.140.105", "10.0.0.2", 8000, 5, 7, b"ab")) + b"\x00" * 6
    assert server_streams(pcapng([f]))[0].data == b"ab"


def test_upstream_and_other_ports_filtered():
    up = ether(ip_tcp("192.168.3.8", "111.231.140.105", 63527, 8000, 1, b"up"))
    other = ether(ip_tcp("1.1.1.1", "192.168.3.8", 443, 2, 1, b"tls"))
    down = ether(ip_tcp("111.231.140.105", "192.168.3.8", 8000, 63527, 1, b"down"))
    data = pcapng([up, other, down])
    assert len(tcp_streams(data)) == 3
    assert [s.data for s in server_streams(data)] == [b"down"]
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_pcap.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.pcap'`

- [ ] **Step 3: 实现 `aoqi_client/pcap.py`**

```python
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


def server_streams(data, port=8000):
    """源端口为 port 的下行流列表。"""
    return [s for k, s in tcp_streams(data).items() if k[1] == port]
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_pcap.py -q`
Expected: 11 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/pcap.py tests/client/test_pcap.py
git commit -m "feat: pcapng 读取与 TCP 流重组"
```

---

### Task 3: 游戏消息切帧与精灵记录

**Files:**
- Create: `aoqi_client/gamemsg.py`
- Test: `tests/client/test_gamemsg.py`

**Interfaces:**
- Consumes: `aoqi_client.amf3.decode` / `Amf3Error`（Task 1）；`aoqi_client.pcap.Stream`（Task 2）；测试辅助 `POLICY`、`frame`。
- Produces:
  - `MessageError(Exception)`；
  - `iter_frames(data) -> Iterator[(start_offset, flag, body)]`；
  - `decode_messages(stream) -> ([(start, end, msg)], warnings)`；
  - `find_pet_list(streams) -> (pl: list, warnings: List[str])`；
  - `parse_pet(raw) -> (pet: dict, warnings: List[str])`。`pet` 的键为 `instance_id, name, race_id, level, power, power_max, hp, speed, super_phy_atk, super_phy_def, super_mag_atk, super_mag_def, fp_all, crit, anti_crit, hit, evade, strike, block, stargod, astrolabe, shenjue, badge, raw`。

- [ ] **Step 1: 写失败的测试 `tests/client/test_gamemsg.py`**

```python
import pytest

from aoqi_client.gamemsg import (MessageError, decode_messages, find_pet_list, iter_frames,
                                 parse_pet)
from aoqi_client.pcap import Stream
from tests.client.netbuild import POLICY, frame

FP = "4461586#5040#0#6264#0#7559#0#1490#170856#480715#938921#543486"
FEP = "0.97#2.18#2.34#0.40#0.38#1.58"
RAW = {"id": 2102, "n": "雍华绮羽·女帝", "r": 6982, "lv": 120, "zdl": 31750, "xzdl": 30400,
       "fp": FP, "fep": FEP, "sgs": "66:8:66#65:8:65", "astrolabe": "0:1|1:1#357:1:1",
       "shenjue": "1042#1#12|8:7", "badge": "615:7#403:1|616:7#404:1"}


def pet_list(*pets):
    return {"_cmd": "2_1_10", "pl": list(pets), "ppc": str(len(pets))}


def stream(data, gaps=None):
    return Stream(("s", 8000, "c", 1), data, gaps or [], 0.0)


def test_iter_frames_skips_policy_and_flag0():
    data = POLICY + frame(b"N3\x00\x00raw", flag=0) + frame({"_cmd": "logOK"})
    fr = list(iter_frames(data))
    assert [(f, b[:2]) for _, f, b in fr] == [(0, b"N3"), (1, b"\n\x13")]
    assert fr[0][0] == len(POLICY)


def test_iter_frames_without_policy_and_truncated_tail():
    data = frame({"_cmd": "a"}) + frame({"_cmd": "b"})[:-3]
    assert len(list(iter_frames(data))) == 1


def test_iter_frames_stops_at_zero_length():
    data = frame({"_cmd": "a"}) + b"\x00" * 50 + frame({"_cmd": "b"})
    assert len(list(iter_frames(data))) == 1


def test_decode_messages_skips_broken_frame():
    bad = b"\x0a\x13\x01\x03a\x11"            # 未知标记
    data = POLICY + frame({"_cmd": "x"}) + frame(bad) + frame({"_cmd": "y"})
    msgs, warnings = decode_messages(stream(data))
    assert [m["_cmd"] for _, _, m in msgs] == ["x", "y"]
    assert len(warnings) == 1 and "第 1 帧" in warnings[0]


def test_decode_messages_broken_pet_list_is_fatal():
    # 两个 sealed 成员 _cmd、pl；pl 的值是未知标记 0x11
    bad = b"\x0a\x23\x01\x09_cmd\x05pl\x06\x0d2_1_10\x11"
    with pytest.raises(MessageError, match="精灵数据"):
        decode_messages(stream(frame(bad)))


def test_find_pet_list_takes_last():
    s1 = stream(POLICY + frame(pet_list({"id": 1})))
    s2 = stream(POLICY + frame({"_cmd": "x"}) + frame(pet_list({"id": 2})))
    pl, warnings = find_pet_list([s1, s2])
    assert pl == [{"id": 2}] and warnings == []


def test_find_pet_list_missing():
    with pytest.raises(MessageError, match="重新登录"):
        find_pet_list([stream(POLICY + frame({"_cmd": "x"}))])
    with pytest.raises(MessageError, match="重新登录"):
        find_pet_list([])


def test_find_pet_list_gap_before_is_fatal():
    head = POLICY + frame({"_cmd": "x"})
    data = head + frame(pet_list({"id": 1}))
    with pytest.raises(MessageError, match="不完整"):
        find_pet_list([stream(data, gaps=[(len(POLICY), len(POLICY) + 3)])])


def test_find_pet_list_gap_after_is_ignored():
    data = POLICY + frame(pet_list({"id": 1}))
    pl, _ = find_pet_list([stream(data + b"\x00" * 10, gaps=[(len(data), len(data) + 10)])])
    assert pl == [{"id": 1}]


def test_find_pet_list_bad_pl():
    with pytest.raises(MessageError, match="格式"):
        find_pet_list([stream(frame({"_cmd": "2_1_10", "pl": "x"}))])


def test_parse_pet_fields():
    pet, warnings = parse_pet(RAW)
    assert warnings == []
    assert (pet["instance_id"], pet["name"], pet["race_id"], pet["level"]) == (2102, "雍华绮羽·女帝", 6982, 120)
    assert (pet["power"], pet["power_max"]) == (31750, 30400)
    assert (pet["hp"], pet["speed"]) == (4461586, 1490)
    assert (pet["super_phy_atk"], pet["super_phy_def"], pet["super_mag_atk"], pet["super_mag_def"]) == \
        (170856, 480715, 938921, 543486)
    assert pet["fp_all"]["物攻"] == 5040 and len(pet["fp_all"]) == 12
    assert (pet["crit"], pet["anti_crit"], pet["hit"], pet["evade"], pet["strike"], pet["block"]) == \
        (0.97, 2.18, 2.34, 0.40, 0.38, 1.58)
    assert pet["stargod"] == "66:8:66#65:8:65" and pet["badge"] == "615:7#403:1|616:7#404:1"
    assert pet["raw"] is RAW


def test_parse_pet_missing_or_bad_fields():
    raw = dict(RAW, fp="1#2#3", fep=None)
    del raw["sgs"]
    pet, warnings = parse_pet(raw)
    assert pet["hp"] is None and pet["fp_all"] is None and pet["crit"] is None
    assert pet["stargod"] == ""
    assert len(warnings) == 2 and "fp" in warnings[0] and "fep" in warnings[1]


def test_parse_pet_float_strings():
    pet, _ = parse_pet(dict(RAW, fp=FP.replace("1490", "1490.0")))
    assert pet["speed"] == 1490 and isinstance(pet["speed"], int)
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_gamemsg.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.gamemsg'`

- [ ] **Step 3: 实现 `aoqi_client/gamemsg.py`**

```python
"""游戏长连接下行消息：切帧、AMF3 解码，以及精灵列表（2_1_10）的字段映射。"""
import struct

from aoqi_client.amf3 import Amf3Error, decode

PET_LIST_CMD = "2_1_10"
# fp 的 12 项，顺序同客户端 PetBattlePropertyType
FP_NAMES = ["生命", "物攻", "物防", "魔攻", "魔防", "超攻", "超防", "速度",
            "超物攻", "超物防", "超魔攻", "超魔防"]
FP_FIELDS = [("hp", 0), ("speed", 7), ("super_phy_atk", 8), ("super_phy_def", 9),
             ("super_mag_atk", 10), ("super_mag_def", 11)]
# fep 的 6 项：暴击、防暴、命中、闪避、破击、格挡
FEP_FIELDS = ["crit", "anti_crit", "hit", "evade", "strike", "block"]
RAW_TEXT_FIELDS = [("stargod", "sgs"), ("astrolabe", "astrolabe"), ("shenjue", "shenjue"),
                   ("badge", "badge")]


class MessageError(Exception):
    pass


def iter_frames(data):
    """逐个产出 (帧起始偏移, 标志, 消息体)。开头的跨域策略文本（以 \\0 结尾）会被跳过。"""
    i = 0
    if data[:1] == b"<":
        end = data.find(b"\x00")
        if end < 0:
            return
        i = end + 1
    while i + 5 <= len(data):
        n = struct.unpack_from(">I", data, i)[0]
        if n == 0 or i + 4 + n > len(data):
            return
        yield i, data[i + 4], data[i + 5:i + 4 + n]
        i += 4 + n


def decode_messages(stream):
    """解码标志为 1 的帧，返回 ([(起始偏移, 结束偏移, 消息)], warnings)。

    单帧解码失败只记 warning；但失败的帧若是精灵列表，直接抛 MessageError。
    """
    out, warnings = [], []
    for n, (pos, flag, body) in enumerate(iter_frames(stream.data)):
        if flag != 1:
            continue
        try:
            msg, _ = decode(body)
        except Amf3Error as e:
            if PET_LIST_CMD.encode("ascii") in body:
                raise MessageError("精灵数据解码失败：%s（请重新抓包）" % e)
            warnings.append("第 %d 帧（偏移 %d）解码失败：%s" % (n, pos, e))
            continue
        out.append((pos, pos + 4 + len(body) + 1, msg))
    return out, warnings


def find_pet_list(streams):
    """在所有下行流中取最后一条 2_1_10 的 pl，返回 (pl, warnings)。"""
    found = None
    warnings = []
    for s in streams:
        msgs, w = decode_messages(s)
        warnings += w
        for start, end, msg in msgs:
            if isinstance(msg, dict) and msg.get("_cmd") == PET_LIST_CMD:
                found = (s, end, msg)
    if found is None:
        raise MessageError("没有抓到精灵数据：请在抓包开始后重新登录游戏")
    s, end, msg = found
    if any(gs < end for gs, _ in s.gaps):
        raise MessageError("抓包不完整（精灵数据之前有丢包），请重新抓包")
    pl = msg.get("pl")
    if not isinstance(pl, list):
        raise MessageError("精灵数据格式不对：pl 不是数组")
    return pl, warnings


def _split(raw, key, n, conv):
    s = raw.get(key)
    if s is None or s == "":
        return None
    parts = str(s).split("#")
    if len(parts) != n:
        return None
    try:
        return [conv(x) for x in parts]
    except ValueError:
        return None


def parse_pet(raw):
    """把服务器的一条精灵记录转成输出字段，返回 (记录, warnings)。"""
    pet = {"instance_id": raw.get("id"), "name": raw.get("n", ""), "race_id": raw.get("r"),
           "level": raw.get("lv"), "power": raw.get("zdl"), "power_max": raw.get("xzdl")}
    warnings = []
    who = "%s（实例 %s）" % (pet["name"], pet["instance_id"])
    fp = _split(raw, "fp", 12, lambda x: int(float(x)))
    if fp is None:
        warnings.append("精灵 %s 的 fp 字段缺失或格式不对：%r" % (who, raw.get("fp")))
    for name, idx in FP_FIELDS:
        pet[name] = fp[idx] if fp else None
    pet["fp_all"] = dict(zip(FP_NAMES, fp)) if fp else None
    fep = _split(raw, "fep", 6, float)
    if fep is None:
        warnings.append("精灵 %s 的 fep 字段缺失或格式不对：%r" % (who, raw.get("fep")))
    for i, name in enumerate(FEP_FIELDS):
        pet[name] = fep[i] if fep else None
    for name, key in RAW_TEXT_FIELDS:
        v = raw.get(key)
        pet[name] = "" if v is None else str(v)
    pet["raw"] = raw
    return pet, warnings
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_gamemsg.py -q`
Expected: 13 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/gamemsg.py tests/client/test_gamemsg.py
git commit -m "feat: 游戏下行消息切帧与精灵记录解析"
```

---

### Task 4: 阵型代码解码与精灵匹配

**Files:**
- Create: `aoqi_client/formation_code.py`
- Test: `tests/client/test_formation_code.py`

**Interfaces:**
- Consumes: 无（纯函数；图鉴记录的格式同 `aoqi_client.extract.extract_pets` 的输出：`{key: {"raceId", "orgName", "groupRaceId", "quality", ...}}`）。
- Produces:
  - `FormationCodeError(Exception)`；`LINK_TYPES`；
  - `decode(code: str) -> dict`；
  - `slot_of(row, col) -> int`、`ui_pos(slot) -> (row, col)`，都从 0 开始；
  - `race_info(dict_pets) -> {raceId(int): {"name", "quality", "base"}}`；
  - `pets_by_base(pets, info) -> {本体raceId: [pet, ...]}`；pet 至少要有 `race_id`、`power`、`name`、`instance_id`；
  - `build_slots(decoded, by_base, info) -> (slots, warnings)`。`slots` 是 9 个 dict，键为 `slot, row, col`（row、col 从 1 开始）、`base_race_id, base_name, pet, link_type, link_base_race_id, link_name, link_pet, notes`。

- [ ] **Step 1: 写失败的测试 `tests/client/test_formation_code.py`**

（`CODE1` 和 `CODE2` 是使用者给的两串真实阵型代码。）

```python
import base64

import pytest

from aoqi_client.formation_code import (FormationCodeError, build_slots, decode, pets_by_base,
                                        race_info, slot_of, ui_pos)

CODE1 = ("AQe3YwcHNbe3Awcjc0MDN9e3AycjY0OTZ9e3Azcjc1ODBhcjJhe3Azcjc1NzN9fXtwNHI2NTAxfXtwNXI2NDcxfXtw"
         "NnI2NTA2YXIxYXtwOHI2NDg2fX1dc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW3twNGkwfV1pNTA2NDk2"
         "fV19fWExaTE3fQ==LEGEND")
CODE2 = ("AQe3Ywc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW11pNTA2NDk2fV19fXBzW3twMGFyMnI2NzY0YXtwMH"
         "I3MzQ2fX17cDJyNjQ5Nn17cDNhcjJyNzA3OGF7cDNyNjg2Mn19e3A0YXIycjc1ODBhe3A0cjc1NzN9fXtwNXI2NDcx"
         "fXtwNnI2NTA2YXtwOHI2NDg2fX1dYTFpMTd9LEGEND")


def code_of(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def test_decode_code1():
    d = decode(CODE1)
    assert d["v"] == 0 and d["a"] == 1 and d["i"] == 17
    assert [(e["p"], e["r"]) for e in d["ps"]] == [(0, 7403), (2, 6496), (3, 7580), (4, 6501),
                                                    (5, 6471), (6, 6506)]
    assert d["ps"][2]["ar"] == 2 and d["ps"][2]["a"] == {"p": 3, "r": 7573}
    assert d["ps"][5]["ar"] == 1 and d["ps"][5]["a"] == {"p": 8, "r": 6486}
    assert d["sc"] == {"h": {"i": 306486}, "p": {"i": 806477},
                       "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}}


def test_decode_code2_key_order_varies():
    d = decode("  " + CODE2 + "\n")
    e = {x["p"]: x for x in d["ps"]}
    assert e[3] == {"p": 3, "ar": 2, "r": 7078, "a": {"p": 3, "r": 6862}}
    assert e[6] == {"p": 6, "r": 6506, "a": {"p": 8, "r": 6486}}
    assert d["sc"]["ts"]["s"][0]["s"] == []


def test_decode_without_padding_and_negative():
    code = code_of("{x-5y[1{}]}")
    assert decode(code.replace("=", "")) == {"x": -5, "y": [1, {}]}


@pytest.mark.parametrize("code, msg", [
    ("", "AQ 开头"),
    ("XX" + CODE1[2:], "AQ 开头"),
    (CODE1[:-6], "LEGEND 结尾"),
    ("AQ@@@@LEGEND", "Base64"),
    (code_of("{p0r}"), "第 5 个字符处应为数字、{ 或 \\["),
    (code_of("{p0r1"), "第 6 个字符处应为键名或 }，实际是 已到结尾"),
    (code_of("{P0}"), "第 2 个字符处应为键名或 }，实际是 'P'"),
    (code_of("{p0}x"), "第 5 个字符处应为结尾"),
    (code_of("[1"), "应为\\]"),
    (code_of("5"), "不是对象"),
])
def test_decode_errors(code, msg):
    with pytest.raises(FormationCodeError, match=msg):
        decode(code)


def test_ui_pos_matches_game_layout():
    assert slot_of(0, 0) == 6 and slot_of(0, 2) == 0 and slot_of(2, 1) == 5
    for n in range(9):
        assert slot_of(*ui_pos(n)) == n


INFO = race_info({
    "a": {"raceId": 7403, "orgName": "[灵初]虚构神权·奈非利塔", "groupRaceId": 0, "quality": "SP"},
    "b": {"raceId": 7405, "orgName": "慵懒浮梦·奈非利塔", "groupRaceId": "7403", "quality": "x"},
    "c": {"raceId": 6496, "orgName": "[灵初]追梦引航·王者", "groupRaceId": None, "quality": "S"},
    "d": {"raceId": 6499, "orgName": "罪犯克星·王者", "groupRaceId": 6496},
    "e": {"raceId": 6506, "orgName": "[灵初]坚毅磐心·炼金", "groupRaceId": 0},
    "f": {"raceId": 6486, "orgName": "[灵初]极睿知渊·哆啦", "groupRaceId": 0},
    "g": {"raceId": 6489, "orgName": "宅宅天堂·哆啦", "groupRaceId": 6486},
    "h": {"raceId": 7580, "orgName": "[灵初]断界终湮·路因加德", "groupRaceId": 0},
    "i": {"raceId": 7573, "orgName": "[灵初]终湮魔誓·路因加德", "groupRaceId": 0},
    "j": {"raceId": "bad"},
})


def pet(iid, name, rid, power=100):
    return {"instance_id": iid, "name": name, "race_id": rid, "power": power}


PETS = [pet(1, "慵懒浮梦·奈非利塔", 7405), pet(2, "罪犯克星·王者", 6499), pet(3, "宅宅天堂·哆啦", 6489),
        pet(4, "[灵初]终湮魔誓·路因加德", 7573), pet(5, "神秘", 9999)]


def test_race_info():
    assert INFO[7405] == {"name": "慵懒浮梦·奈非利塔", "quality": "x", "base": 7403}
    assert INFO[6496]["base"] == 6496 and INFO[6499]["quality"] == ""
    assert len(INFO) == 9


def test_pets_by_base():
    g = pets_by_base(PETS, INFO)
    assert [p["instance_id"] for p in g[7403]] == [1]
    assert [p["instance_id"] for p in g[9999]] == [5]       # 图鉴里没有：以自身为本体


def build(text, pets=PETS):
    return build_slots(decode(code_of(text)), pets_by_base(pets, INFO), INFO)


def test_build_slots_basic_and_unowned():
    slots, w = build("{ps[{p0r7403}{p2r6496}{p6r6506}]}")
    assert len(slots) == 9 and w == []
    s0 = slots[0]
    assert (s0["row"], s0["col"], s0["base_name"], s0["pet"]["name"]) == (1, 3, "[灵初]虚构神权·奈非利塔",
                                                                         "慵懒浮梦·奈非利塔")
    assert slots[6]["pet"] is None and slots[6]["notes"] == ["未拥有"]
    assert slots[1]["base_race_id"] is None and slots[1]["notes"] == []


def test_build_slots_shenshi_same_slot():
    slots, w = build("{ps[{p3ar2r7580a{p3r7573}}]}")
    s = slots[3]
    assert (s["link_type"], s["link_name"], s["link_pet"]["instance_id"]) == ("神使", "[灵初]终湮魔誓·路因加德", 4)
    assert s["pet"] is None and w == []
    assert sum(1 for x in slots if x["base_race_id"]) == 1          # 神使不另占一格


def test_build_slots_summon_and_contract_other_slot():
    slots, _ = build("{ps[{p6r6506ar1a{p8r6486}}]}")
    assert slots[6]["link_type"] == "召唤" and slots[6]["link_pet"]["name"] == "宅宅天堂·哆啦"
    assert slots[8]["pet"]["name"] == "宅宅天堂·哆啦" and slots[8]["notes"] == ["由 6 号格召唤"]
    slots, _ = build("{ps[{p8r6486}{p6r6506a{p8r6486}}]}")
    assert slots[6]["link_type"] == "契约" and slots[8]["notes"] == ["契约于 6 号格"]


def test_build_slots_link_before_owner_in_array():
    # 关联精灵所在格子的主站位出现在数组更后面，也不应报冲突
    slots, w = build("{ps[{p6r6506ar1a{p8r6486}}{p8r6486}]}")
    assert w == [] and slots[8]["notes"] == ["由 6 号格召唤"]


def test_build_slots_conflict_and_unknown_ar():
    slots, w = build("{ps[{p8r6496}{p6r6506ar7a{p8r6486}}]}")
    assert slots[6]["link_type"] == "未知(7)"
    assert any("ar=7" in x for x in w) and any("8 号格站的是 6496" in x for x in w)
    assert slots[8]["notes"] == ["未知(7)：关联于 6 号格"]


def test_build_slots_multiple_candidates_and_unknown_race():
    pets = PETS + [pet(9, "[灵初]虚构神权·奈非利塔", 7403, power=500)]
    slots, w = build("{ps[{p0r7403}{p1r1234}]}", pets)
    assert slots[0]["pet"]["instance_id"] == 9
    assert slots[0]["notes"] == ["另有候选：慵懒浮梦·奈非利塔(1)"]
    assert slots[1]["base_name"] == "未知" and any("1234" in x for x in w)


def test_build_slots_duplicate_slot():
    slots, w = build("{ps[{p0r6496}{p0r7403}]}")
    assert slots[0]["base_race_id"] == 7403 and slots[0]["notes"] == []
    assert any("重复" in x for x in w)


@pytest.mark.parametrize("text, msg", [
    ("{v0}", "没有站位数组"),
    ("{ps[{p9r1}]}", "不在 0–8"),
    ("{ps[{r1}]}", "不在 0–8"),
    ("{ps[{p1}]}", "缺少本体"),
    ("{ps[{p1r6506a{p11r1}}]}", "关联精灵的格子编号"),
])
def test_build_slots_bad_structure(text, msg):
    with pytest.raises(FormationCodeError, match=msg):
        build(text)


def test_real_code_end_to_end():
    slots, w = build_slots(decode(CODE1), pets_by_base(PETS, INFO), INFO)
    assert slots[2]["pet"]["name"] == "罪犯克星·王者"
    assert slots[3]["link_type"] == "神使"
    assert slots[6]["link_type"] == "召唤" and slots[6]["pet"] is None
    assert slots[8]["pet"]["name"] == "宅宅天堂·哆啦" and slots[8]["notes"] == ["由 6 号格召唤"]
    assert [s["slot"] for s in slots if s["base_race_id"] is None] == [1, 7]
    assert any("6501" in x for x in w)          # INFO 里没有 6501 / 6471
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_formation_code.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.formation_code'`

- [ ] **Step 3: 实现 `aoqi_client/formation_code.py`**

```python
"""阵型代码（AQ + Base64(紧凑文本) + LEGEND）的解码，以及与背包精灵的匹配。"""
import base64
import binascii
import re

PREFIX, SUFFIX = "AQ", "LEGEND"
LINK_TYPES = {None: "契约", 1: "召唤", 2: "神使"}
_KEY = re.compile(r"[a-z]+")
_NUM = re.compile(r"-?[0-9]+")


class FormationCodeError(Exception):
    pass


class _Parser(object):
    """值 := 整数 | {(键 值)*} | [值*]；键 := [a-z]+。"""

    def __init__(self, text):
        self.t = text
        self.i = 0

    def fail(self, expect):
        got = repr(self.t[self.i]) if self.i < len(self.t) else "已到结尾"
        raise FormationCodeError("解码后的第 %d 个字符处应为%s，实际是 %s" % (self.i + 1, expect, got))

    def parse(self):
        v = self.value()
        if self.i != len(self.t):
            self.fail("结尾")
        return v

    def value(self):
        c = self.t[self.i:self.i + 1]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        m = _NUM.match(self.t, self.i)
        if not m:
            self.fail("数字、{ 或 [")
        self.i = m.end()
        return int(m.group())

    def obj(self):
        self.i += 1
        out = {}
        while True:
            if self.t[self.i:self.i + 1] == "}":
                self.i += 1
                return out
            m = _KEY.match(self.t, self.i)
            if not m:
                self.fail("键名或 }")
            self.i = m.end()
            out[m.group()] = self.value()

    def arr(self):
        self.i += 1
        out = []
        while True:
            if self.t[self.i:self.i + 1] == "]":
                self.i += 1
                return out
            if self.i >= len(self.t):
                self.fail("]")
            out.append(self.value())


def decode(code):
    """阵型代码 → 解析后的 dict。格式不对时抛 FormationCodeError。"""
    s = (code or "").strip()
    if len(s) <= len(PREFIX) + len(SUFFIX) or not s.startswith(PREFIX) or not s.endswith(SUFFIX):
        raise FormationCodeError("阵型代码应以 AQ 开头、LEGEND 结尾")
    body = s[len(PREFIX):-len(SUFFIX)]
    body += "=" * (-len(body) % 4)
    try:
        text = base64.b64decode(body, validate=True).decode("ascii")
    except (binascii.Error, ValueError) as e:
        raise FormationCodeError("阵型代码的 Base64 部分无法解码：%s" % e)
    value = _Parser(text).parse()
    if not isinstance(value, dict):
        raise FormationCodeError("阵型代码解码后不是对象")
    return value


def slot_of(row, col):
    """游戏界面第 row 行第 col 列（从 0 开始）对应的格子编号。"""
    return (2 - col) * 3 + row


def ui_pos(slot):
    """格子编号 → 界面 (行, 列)，从 0 开始。"""
    return slot % 3, 2 - slot // 3


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def race_info(dict_pets):
    """图鉴记录 → {raceId: {"name", "quality", "base"}}，base 为本体 raceId。"""
    out = {}
    for rec in dict_pets.values():
        rid = _int(rec.get("raceId"))
        if not rid:
            continue
        group = _int(rec.get("groupRaceId"))
        out[rid] = {"name": str(rec.get("orgName") or ""), "quality": str(rec.get("quality") or ""),
                    "base": group or rid}
    return out


def pets_by_base(pets, info):
    """按本体 raceId 归组背包精灵；图鉴里查不到的精灵以自身 raceId 为本体。"""
    out = {}
    for p in pets:
        rid = p["race_id"]
        base = info[rid]["base"] if rid in info else rid
        out.setdefault(base, []).append(p)
    return out


def _match(base, by_base):
    """返回 (精灵或 None, 备注)。多只候选时取战斗力最高的。"""
    cands = sorted(by_base.get(base, []), key=lambda p: p.get("power") or 0, reverse=True)
    if not cands:
        return None, "未拥有"
    if len(cands) == 1:
        return cands[0], ""
    return cands[0], "另有候选：" + "、".join("%s(%s)" % (c["name"], c["instance_id"]) for c in cands[1:])


def _new_slot(n):
    row, col = ui_pos(n)
    return {"slot": n, "row": row + 1, "col": col + 1, "base_race_id": None, "base_name": "",
            "pet": None, "link_type": "", "link_base_race_id": None, "link_name": "",
            "link_pet": None, "notes": []}


def _base_name(base, info, warnings):
    if base not in info:
        warnings.append("图鉴里查不到 raceId %d" % base)
        return "未知"
    return info[base]["name"]


def _fill(slot, base, by_base, info, warnings):
    slot["base_race_id"] = base
    slot["base_name"] = _base_name(base, info, warnings)
    slot["pet"], note = _match(base, by_base)
    if note:
        slot["notes"].append(note)


def _pos(entry, where):
    p = entry.get("p") if isinstance(entry, dict) else None
    if not isinstance(p, int) or not 0 <= p <= 8:
        raise FormationCodeError("%s的格子编号 %r 不在 0–8 之间" % (where, p))
    r = entry.get("r")
    if not isinstance(r, int):
        raise FormationCodeError("%s缺少本体 raceId（r）" % where)
    return p


def build_slots(decoded, by_base, info):
    """返回 (9 个格子, warnings)。先放所有主精灵，再处理关联精灵（a / ar）。"""
    entries = decoded.get("ps")
    if not isinstance(entries, list):
        raise FormationCodeError("阵型代码里没有站位数组 ps")
    warnings = []
    slots = [_new_slot(n) for n in range(9)]
    for e in entries:
        p = _pos(e, "站位")
        if slots[p]["base_race_id"] is not None:
            warnings.append("%d 号格重复出现，以后出现的为准" % p)
            slots[p]["notes"] = []
        _fill(slots[p], e["r"], by_base, info, warnings)
    for e in entries:
        a = e.get("a")
        if a is None:
            continue
        p = e["p"]
        ap = _pos(a, "%d 号格的关联精灵" % p)
        ar = e.get("ar")
        kind = LINK_TYPES.get(ar)
        if kind is None:
            kind = "未知(%s)" % ar
            warnings.append("%d 号格的关联类型 ar=%s 未知" % (p, ar))
        owner = slots[p]
        owner["link_type"] = kind
        owner["link_base_race_id"] = a["r"]
        owner["link_name"] = _base_name(a["r"], info, warnings)
        owner["link_pet"], _ = _match(a["r"], by_base)
        if ap == p:
            continue
        target = slots[ap]
        if target["base_race_id"] is None:
            _fill(target, a["r"], by_base, info, warnings)
        elif target["base_race_id"] != a["r"]:
            warnings.append("%d 号格的关联精灵是 %d，但 %d 号格站的是 %d"
                            % (p, a["r"], ap, target["base_race_id"]))
        if ar == 1:
            target["notes"].append("由 %d 号格召唤" % p)
        elif ar is None:
            target["notes"].append("契约于 %d 号格" % p)
        else:
            target["notes"].append("%s：关联于 %d 号格" % (kind, p))
    return slots, warnings
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_formation_code.py -q`
Expected: 29 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/formation_code.py tests/client/test_formation_code.py
git commit -m "feat: 阵型代码解码、界面位置换算与背包精灵匹配"
```

---

### Task 5: pktmon 抓包控制

**Files:**
- Create: `aoqi_client/capture.py`
- Test: `tests/client/test_capture.py`

**Interfaces:**
- Produces:
  - `CaptureError(Exception)`；
  - `is_admin() -> bool`；
  - `default_wait()`；
  - `run_capture(out_dir, wait=default_wait, runner=subprocess.run, port=8000, log=print, now=None) -> str`，返回 pcapng 的绝对路径，文件名为 `roster-YYYYMMDD-HHMMSS.pcapng`。
  - `runner(args, stdout=..., stderr=...)` 返回的对象要有 `returncode` 和 `stdout`（bytes）。

- [ ] **Step 1: 写失败的测试 `tests/client/test_capture.py`**

```python
import datetime
import os

import pytest

from aoqi_client.capture import CaptureError, is_admin, run_capture

NOW = datetime.datetime(2026, 10, 1, 22, 5, 9)


class Result:
    def __init__(self, code=0, out=b""):
        self.returncode, self.stdout = code, out


class Runner:
    def __init__(self, fail=None, missing=False):
        self.calls, self.fail, self.missing = [], fail, missing

    def __call__(self, args, **kw):
        self.calls.append(args[1])
        if self.missing:
            raise FileNotFoundError(args[0])
        if args[1] == self.fail:
            return Result(5, "拒绝访问".encode("gbk"))
        return Result()


def test_command_sequence(tmp_path):
    r, waited = Runner(), []
    path = run_capture(str(tmp_path / "cap"), wait=lambda: waited.append(1), runner=r,
                       log=lambda s: None, now=NOW)
    assert r.calls == ["filter", "filter", "start", "stop", "etl2pcap"]
    assert waited == [1]
    assert path == os.path.abspath(str(tmp_path / "cap" / "roster-20261001-220509.pcapng"))
    assert (tmp_path / "cap").is_dir()


def test_full_arguments(tmp_path):
    seen = []
    run_capture(str(tmp_path), wait=lambda: None, log=lambda s: None, now=NOW,
                runner=lambda args, **kw: seen.append(args) or Result())
    etl = os.path.abspath(str(tmp_path / "roster-20261001-220509.etl"))
    assert seen[0] == ["pktmon", "filter", "remove"]
    assert seen[1] == ["pktmon", "filter", "add", "AOQI", "-p", "8000"]
    assert seen[2] == ["pktmon", "start", "--capture", "--pkt-size", "0", "-f", etl]
    assert seen[4] == ["pktmon", "etl2pcap", etl, "-o", etl[:-4] + ".pcapng"]


def test_stop_runs_on_interrupt(tmp_path):
    r = Runner()

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_capture(str(tmp_path), wait=interrupted, runner=r, log=lambda s: None)
    assert r.calls == ["filter", "filter", "start", "stop"]


def test_command_failure(tmp_path):
    with pytest.raises(CaptureError, match="pktmon start"):
        run_capture(str(tmp_path), wait=lambda: None, runner=Runner(fail="start"), log=lambda s: None)


def test_pktmon_missing(tmp_path):
    with pytest.raises(CaptureError, match="找不到 pktmon"):
        run_capture(str(tmp_path), wait=lambda: None, runner=Runner(missing=True), log=lambda s: None)


def test_is_admin_returns_bool():
    assert is_admin() in (True, False)
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_capture.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.capture'`

- [ ] **Step 3: 实现 `aoqi_client/capture.py`**

```python
"""调用 Windows 自带的 pktmon 抓取游戏端口的流量，并转成 pcapng。"""
import datetime
import locale
import os
import subprocess


class CaptureError(Exception):
    pass


def is_admin():
    """当前进程是否有管理员权限；非 Windows 平台返回 False。"""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def default_wait():
    input("请现在重新登录游戏（或刷新游戏页面），进入游戏后按回车……")


def _run(runner, args):
    try:
        r = runner(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        raise CaptureError("找不到 pktmon，需要 Windows 10 1809 及以上版本")
    if r.returncode != 0:
        out = (r.stdout or b"").decode(locale.getpreferredencoding(False), "replace").strip()
        raise CaptureError("命令执行失败（返回码 %d）：%s\n%s" % (r.returncode, " ".join(args), out))
    return r


def run_capture(out_dir, wait=default_wait, runner=subprocess.run, port=8000, log=print, now=None):
    """抓包直到 wait() 返回，返回 pcapng 的路径。出错或中断时也会停止抓包。"""
    os.makedirs(out_dir, exist_ok=True)
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    etl = os.path.abspath(os.path.join(out_dir, "roster-%s.etl" % stamp))
    pcap = etl[:-len(".etl")] + ".pcapng"
    _run(runner, ["pktmon", "filter", "remove"])
    _run(runner, ["pktmon", "filter", "add", "AOQI", "-p", str(port)])
    _run(runner, ["pktmon", "start", "--capture", "--pkt-size", "0", "-f", etl])
    log("已开始抓包（端口 %d）" % port)
    try:
        wait()
    finally:
        _run(runner, ["pktmon", "stop"])
        log("已停止抓包")
    _run(runner, ["pktmon", "etl2pcap", etl, "-o", pcap])
    return pcap
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_capture.py -q`
Expected: 6 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/capture.py tests/client/test_capture.py
git commit -m "feat: pktmon 抓包控制"
```

---

### Task 6: `fetch_all` 只下载指定资源

**Files:**
- Modify: `aoqi_client/resources.py`（`fetch_all` 函数，约第 123–135 行）
- Test: `tests/client/test_resources.py`（在 `test_non_swf_200_response_is_not_cached` 之前插入一条新用例）

**Interfaces:**
- Produces: `fetch_all(downloader, now_ms=None, log=print, keys=None) -> Resources`。`keys` 为 `NEEDED` 中键名的集合，只下载这些；为 None 时行为不变。

- [ ] **Step 1: 写失败的测试**

在 `tests/client/test_resources.py` 里 `def test_non_swf_200_response_is_not_cached` 之前插入下面的用例（该文件已有的 `FakeDownloader` 会把每次调用记在 `calls` 里，元素是 `(url, cache)`）：

```python
def test_fetch_all_only_requested_keys():
    fd = FakeDownloader({
        "start~": START.encode("utf-8"),
        "versiondata~20260930468207480.swf": versiondata_swf(),
        "library/interfaces~11": b"I", "pet/petdictionarydata~22": b"P",
        "pet/petdictionarydataupdate~33": b"U",
    })
    res = fetch_all(fd, now_ms=1, log=lambda s: None,
                    keys=("interfaces", "petdictionarydata", "petdictionarydataupdate"))
    assert res.files == {"interfaces": b"I", "petdictionarydata": b"P", "petdictionarydataupdate": b"U"}
    assert not any("battleconfig" in url for url, _ in fd.calls)
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_resources.py::test_fetch_all_only_requested_keys -q`
Expected: FAIL，报 `TypeError: fetch_all() got an unexpected keyword argument 'keys'`

- [ ] **Step 3: 修改 `fetch_all`**

把函数签名和文档字符串：

```python
def fetch_all(downloader, now_ms=None, log=print):
    """按 start.xml → versiondata → 各资源 的顺序下载，返回 Resources。"""
```

改为：

```python
def fetch_all(downloader, now_ms=None, log=print, keys=None):
    """按 start.xml → versiondata → 各资源 的顺序下载，返回 Resources。

    keys 为 NEEDED 中的键名列表，只下载这些资源；为 None 时全部下载。
    """
```

再把循环开头：

```python
    for key, path in NEEDED.items():
        urls[key] = resolve(path, overrides, manifest)
```

改为：

```python
    for key, path in NEEDED.items():
        if keys is not None and key not in keys:
            continue
        urls[key] = resolve(path, overrides, manifest)
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_resources.py -q`
Expected: 13 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/resources.py tests/client/test_resources.py
git commit -m "feat: fetch_all 支持只下载指定资源"
```

---

### Task 7: JSON 与 Excel 导出

**Files:**
- Create: `aoqi_client/roster_export.py`
- Test: `tests/client/test_roster_export.py`

**Interfaces:**
- Consumes:
  - `aoqi_client.export._fill_sheet(ws, header, rows, widths, wrap_col=None)` 和 `_safe(v)`（现有代码）；
  - `aoqi_client.formation_code.slot_of` / `ui_pos`（Task 4）；
  - pet dict（Task 3 的 `parse_pet` 输出，加上 Task 8 中 `enrich` 补上的 `base_race_id`、`base_name`、`quality`）；
  - slot dict（Task 4 的 `build_slots` 输出）。
- Produces:
  - `write_json(path, pets, slots, code, decoded, version, source, captured_at, warnings, now=None)`，其中 `slots` 为 None 时，`formation` 写成 null；
  - `write_xlsx(path, pets, slots=None)`。sheet 为「精灵属性」；有 `slots` 时再加「阵型站位」「阵型网格」。

- [ ] **Step 1: 写失败的测试 `tests/client/test_roster_export.py`**

```python
import datetime
import json

from openpyxl import load_workbook

from aoqi_client.formation_code import ui_pos
from aoqi_client.roster_export import write_json, write_xlsx


def pet(iid, name, power, hp=1000, speed=100):
    return {"instance_id": iid, "name": name, "race_id": 6982, "base_race_id": 6974, "base_name": "本体",
            "quality": "SS", "level": 120, "power": power, "power_max": power - 100, "hp": hp,
            "speed": speed, "super_phy_atk": 1, "super_phy_def": 2, "super_mag_atk": 3,
            "super_mag_def": 4, "crit": 0.97, "anti_crit": 2.18, "hit": 2.34, "evade": 0.4,
            "strike": 0.38, "block": 1.58, "stargod": "66:8:66", "astrolabe": "0:1",
            "shenjue": "1042#1#12|8:7", "badge": "615:7", "fp_all": {"生命": hp},
            "raw": {"id": iid, "blob": b"\x01\x02"}}


A = pet(2102, "雍华绮羽·女帝", 31750, hp=4461586, speed=1490)
B = pet(1420, "罪犯克星·王者\x07", 31050)


def slot(n, base=None, p=None, link_type="", link_pet=None, link_name="", notes=None):
    row, col = ui_pos(n)
    return {"slot": n, "row": row + 1, "col": col + 1, "base_race_id": base,
            "base_name": "本体%s" % base if base else "", "pet": p, "link_type": link_type,
            "link_base_race_id": 1 if link_type else None, "link_name": link_name,
            "link_pet": link_pet, "notes": notes or []}


SLOTS = [slot(0, 6974, A, "神使", None, "[灵初]使者"), slot(1), slot(2, 6496, B),
         slot(3, 7580, None, notes=["未拥有"]), slot(4), slot(5),
         slot(6, 6506, A, "召唤", B), slot(7), slot(8, 6486, B, notes=["由 6 号格召唤"])]


def test_write_json_with_formation(tmp_path):
    p = tmp_path / "roster.json"
    write_json(str(p), [A, B], SLOTS, "AQxLEGEND", {"ps": []}, "2026", "cap.pcapng", 1790863108.5,
               ["w1"], now=datetime.datetime(2026, 10, 1, 22, 0, 0))
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["count"] == 2 and d["resource_version"] == "2026" and d["source"] == "cap.pcapng"
    assert d["generated_at"] == "2026-10-01T22:00:00"
    assert d["captured_at"] == datetime.datetime.fromtimestamp(1790863108.5).isoformat(timespec="seconds")
    assert d["pets"][0]["hp"] == 4461586 and d["pets"][0]["raw"]["blob"] == "0102"
    f = d["formation"]
    assert f["code"] == "AQxLEGEND" and f["decoded"] == {"ps": []}
    assert f["slots"][0]["pet"] == {"instance_id": 2102, "name": "雍华绮羽·女帝"}
    assert f["slots"][6]["link_pet"] == {"instance_id": 1420, "name": "罪犯克星·王者\x07"}
    assert d["warnings"] == ["w1"]


def test_write_json_without_formation(tmp_path):
    p = tmp_path / "roster.json"
    write_json(str(p), [A], None, None, None, "v", "x", None, [])
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["formation"] is None and d["captured_at"] is None


def test_write_xlsx_pets_only(tmp_path):
    p = tmp_path / "roster.xlsx"
    write_xlsx(str(p), [A, B])
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵属性"]
    ws = wb["精灵属性"]
    header = [c.value for c in ws[1]]
    assert header[:3] == ["实例ID", "名字", "raceId"] and header[-1] == "元魂" and len(header) == 25
    row = {h: c for h, c in zip(header, ws[2])}
    assert row["生命"].value == 4461586 and row["速度"].value == 1490
    assert row["暴击率"].value == 0.97 and row["暴击率"].number_format == "0%"
    assert ws["B3"].value == "罪犯克星·王者"              # 控制字符已清除
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    assert ws.max_row == 3


def test_write_xlsx_formation_sheets(tmp_path):
    p = tmp_path / "roster.xlsx"
    write_xlsx(str(p), [A, B], SLOTS)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵属性", "阵型站位", "阵型网格"]
    ws = wb["阵型站位"]
    assert ws.max_row == 10
    header = [c.value for c in ws[1]]
    rows = [{h: c.value for h, c in zip(header, r)} for r in ws.iter_rows(min_row=2)]
    assert rows[0]["界面位置"] == "第1行第3列" and rows[0]["关联类型"] == "神使"
    assert rows[0]["关联精灵"] == "[灵初]使者（未拥有）" and rows[0]["生命"] == 4461586
    assert rows[1]["精灵"] == "空" and rows[3]["精灵"] == "未拥有" and rows[3]["备注"] == "未拥有"
    assert rows[6]["关联精灵"] == "罪犯克星·王者"
    grid = wb["阵型网格"]
    assert grid["A1"].value.startswith("雍华绮羽·女帝\n生命 4461586\n速度 1490")   # 6 号格在左上角
    assert "召唤：罪犯克星·王者" in grid["A1"].value
    assert grid["C1"].value.endswith("神使：[灵初]使者（未拥有）")              # 0 号格在右上角
    assert grid["B1"].value == "本体7580（未拥有）"                             # 3 号格
    assert grid["B2"].value == "空"                                             # 4 号格
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_roster_export.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.roster_export'`

- [ ] **Step 3: 实现 `aoqi_client/roster_export.py`**

```python
"""把背包精灵属性与阵型站位写成 JSON 与 Excel。"""
import datetime
import json

from openpyxl import Workbook
from openpyxl.styles import Alignment

from aoqi_client.export import _fill_sheet, _safe
from aoqi_client.formation_code import slot_of

PET_COLUMNS = [
    ("实例ID", "instance_id", 8), ("名字", "name", 26), ("raceId", "race_id", 8),
    ("本体raceId", "base_race_id", 10), ("本体名", "base_name", 26), ("品质", "quality", 6),
    ("等级", "level", 6), ("战斗力", "power", 9), ("极限战斗力", "power_max", 10),
    ("生命", "hp", 10), ("速度", "speed", 7), ("超物攻", "super_phy_atk", 9),
    ("超物防", "super_phy_def", 9), ("超魔攻", "super_mag_atk", 9), ("超魔防", "super_mag_def", 9),
    ("暴击率", "crit", 8), ("防暴率", "anti_crit", 8), ("命中率", "hit", 8), ("闪避率", "evade", 8),
    ("破击率", "strike", 8), ("格挡率", "block", 8),
    ("星神", "stargod", 30), ("天迹星轮", "astrolabe", 30), ("源兽神觉", "shenjue", 16),
    ("元魂", "badge", 24),
]
PERCENT_KEYS = {"crit", "anti_crit", "hit", "evade", "strike", "block"}
SLOT_STATS = [("战斗力", "power"), ("生命", "hp"), ("速度", "speed"), ("超物攻", "super_phy_atk"),
              ("超物防", "super_phy_def"), ("超魔攻", "super_mag_atk"), ("超魔防", "super_mag_def")]


def _bytes_to_hex(v):
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    raise TypeError(repr(v))


def _brief(pet):
    return {"instance_id": pet["instance_id"], "name": pet["name"]} if pet else None


def _slot_json(s):
    out = dict(s)
    out["pet"] = _brief(s["pet"])
    out["link_pet"] = _brief(s["link_pet"])
    return out


def write_json(path, pets, slots, code, decoded, version, source, captured_at, warnings, now=None):
    now = now or datetime.datetime.now()
    data = {
        "source": source,
        "captured_at": (datetime.datetime.fromtimestamp(captured_at).isoformat(timespec="seconds")
                        if captured_at is not None else None),
        "generated_at": now.isoformat(timespec="seconds"),
        "resource_version": version,
        "count": len(pets),
        "pets": pets,
        "formation": None if slots is None else {
            "code": code, "decoded": decoded, "slots": [_slot_json(s) for s in slots]},
        "warnings": warnings,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=_bytes_to_hex)


def _pet_name(s):
    if s["base_race_id"] is None:
        return "空"
    return s["pet"]["name"] if s["pet"] else "未拥有"


def _link_text(s):
    if not s["link_type"]:
        return ""
    if s["link_pet"]:
        return s["link_pet"]["name"]
    return "%s（未拥有）" % s["link_name"]


def _slot_row(s):
    pet = s["pet"] or {}
    return ([s["slot"], "第%d行第%d列" % (s["row"], s["col"]),
             s["base_race_id"] if s["base_race_id"] is not None else "", s["base_name"], _pet_name(s),
             pet.get("instance_id", ""), s["link_type"], _link_text(s), "；".join(s["notes"])]
            + [pet.get(k, "") for _, k in SLOT_STATS])


def _grid_text(s):
    if s["base_race_id"] is None:
        return "空"
    if s["pet"]:
        lines = [s["pet"]["name"], "生命 %s" % s["pet"].get("hp"), "速度 %s" % s["pet"].get("speed")]
    else:
        lines = ["%s（未拥有）" % s["base_name"]]
    if s["link_type"]:
        lines.append("%s：%s" % (s["link_type"], _link_text(s)))
    return "\n".join(lines)


def write_xlsx(path, pets, slots=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "精灵属性"
    _fill_sheet(ws, [c[0] for c in PET_COLUMNS],
                [[p.get(k) for _, k, _ in PET_COLUMNS] for p in pets],
                widths=[c[2] for c in PET_COLUMNS])
    for idx, (_, key, _) in enumerate(PET_COLUMNS, 1):
        if key in PERCENT_KEYS:
            for (cell,) in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
                cell.number_format = "0%"
    if slots is not None:
        _fill_sheet(wb.create_sheet("阵型站位"),
                    ["格子", "界面位置", "本体raceId", "本体名", "精灵", "实例ID", "关联类型", "关联精灵",
                     "备注"] + [t for t, _ in SLOT_STATS],
                    [_slot_row(s) for s in slots],
                    widths=[6, 12, 10, 26, 26, 8, 8, 26, 30, 9, 10, 7, 9, 9, 9, 9])
        grid = wb.create_sheet("阵型网格")
        by_slot = {s["slot"]: s for s in slots}
        for r in range(3):
            grid.row_dimensions[r + 1].height = 75
            for c in range(3):
                cell = grid.cell(row=r + 1, column=c + 1, value=_safe(_grid_text(by_slot[slot_of(r, c)])))
                cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        for col in "ABC":
            grid.column_dimensions[col].width = 30
    wb.save(path)
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_roster_export.py -q`
Expected: 4 passed

- [ ] **Step 5: 运行全部测试并提交**

```bash
python -m pytest -q
git add aoqi_client/roster_export.py tests/client/test_roster_export.py
git commit -m "feat: 精灵属性与阵型站位的 JSON / Excel 导出"
```

---

### Task 8: 命令行入口与真实运行验证

**Files:**
- Create: `roster_main.py`
- Test: `tests/client/test_roster_main.py`

**Interfaces:**
- Consumes: 前面所有任务的接口，以及现有的 `create_param_names`、`extract_pets`、`Downloader`、`FetchError`、`ResourceError`、`SwfError`、`AbcError`、`AvmError`、`ExtractError`。
- Produces:
  - `load_pets(pcap_path) -> (pets, warnings, captured_at)`；
  - `enrich(pets, info, warnings)`；
  - `run(pcap_path, code, downloader, out_dir, log=print) -> int`；
  - `main(argv=None, admin=is_admin, capture=run_capture) -> int`。

- [ ] **Step 1: 写失败的测试 `tests/client/test_roster_main.py`**

（图鉴用仓库已有的夹具 `interfaces.swf` 和 `petdictionarydataupdate.swf`。其中 7606「月下玫瑰·薇斯佩拉」是皮肤，本体是 7605「[灵初]万血之冠·薇斯佩拉」，品质「至臻」。）

```python
import base64
import json
import os

import pytest

import roster_main as app
from aoqi_client.capture import CaptureError
from aoqi_client.resources import FetchError
from tests.client.build import binary_data, make_swf, symbol_class
from tests.client.netbuild import POLICY, frame, pcapng, server_segments

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
START = b"<r><v>1</v><u></u></r>"
MANIFEST = make_swf([binary_data(1, b'<version><f n="library/interfaces" v="2"/>'
                                    b'<f n="pet/petdictionarydata" v="3"/>'
                                    b'<f n="pet/petdictionarydataupdate" v="4"/></version>'),
                     symbol_class([(1, "DocClass_cls")])])
FP = "4461586#5040#0#6264#0#7559#0#1490#170856#480715#938921#543486"


def read(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


def code_of(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


class FakeDownloader:
    def __init__(self, table):
        self.table, self.calls = table, []

    def get_bytes(self, url, cache=True):
        self.calls.append(url)
        for key, value in self.table.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise FetchError("没有 " + url)


@pytest.fixture(scope="module")
def table():
    upd = read("petdictionarydataupdate.swf")
    return {"start~": START, "versiondata~1.swf": MANIFEST, "library/interfaces~2": read("interfaces.swf"),
            "pet/petdictionarydata~3": upd, "pet/petdictionarydataupdate~4": upd}


def raw_pet(iid, name, rid, zdl, fp=FP):
    return {"id": iid, "n": name, "r": rid, "lv": 120, "zdl": zdl, "xzdl": zdl - 1000, "fp": fp,
            "fep": "0.97#2.18#2.34#0.40#0.38#1.58", "sgs": "", "astrolabe": "", "shenjue": "", "badge": ""}


def write_pcap(tmp_path, pets):
    data = POLICY + frame({"_cmd": "logOK"}) + frame({"_cmd": "2_1_10", "pl": pets})
    p = tmp_path / "cap.pcapng"
    p.write_bytes(pcapng(server_segments(data, 700)))
    return str(p)


PETS = [raw_pet(1, "月下玫瑰·薇斯佩拉", 7606, 30000), raw_pet(2, "神秘精灵", 99999, 31000)]


def test_run_end_to_end(tmp_path, table):
    logs = []
    pcap = write_pcap(tmp_path, PETS)
    code = code_of("{ps[{p0ar2r7605a{p0r7605}}{p4r12345}]}")
    out = tmp_path / "out"
    fd = FakeDownloader(table)
    assert app.run(pcap, code, fd, str(out), log=logs.append) == 0
    d = json.loads((out / "roster.json").read_text(encoding="utf-8"))
    assert [p["instance_id"] for p in d["pets"]] == [2, 1]               # 按战斗力降序
    rose = d["pets"][1]
    assert (rose["base_race_id"], rose["base_name"], rose["quality"]) == (7605, "[灵初]万血之冠·薇斯佩拉", "至臻")
    assert rose["hp"] == 4461586 and rose["speed"] == 1490
    slots = d["formation"]["slots"]
    assert slots[0]["pet"]["name"] == "月下玫瑰·薇斯佩拉" and slots[0]["link_type"] == "神使"
    assert slots[4]["pet"] is None
    assert any("99999" in w for w in d["warnings"]) and any("12345" in w for w in d["warnings"])
    assert (out / "roster.xlsx").exists()
    assert any("阵型 2 格（已匹配 1，未拥有 1）" in line for line in logs)
    assert fd.calls and not any("battleconfig" in url for url in fd.calls)


def test_run_without_code(tmp_path, table):
    pcap = write_pcap(tmp_path, PETS)
    assert app.run(pcap, None, FakeDownloader(table), str(tmp_path), log=lambda s: None) == 0
    d = json.loads((tmp_path / "roster.json").read_text(encoding="utf-8"))
    assert d["formation"] is None


def test_run_bad_code(tmp_path, table):
    logs = []
    assert app.run("不存在.pcapng", "AQxx", FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("阵型代码有误" in line for line in logs)


def test_run_missing_pcap(tmp_path, table):
    logs = []
    assert app.run(str(tmp_path / "无.pcapng"), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("读取抓包失败" in line for line in logs)


def test_run_no_pet_list(tmp_path, table):
    p = tmp_path / "c.pcapng"
    p.write_bytes(pcapng(server_segments(POLICY + frame({"_cmd": "x"}), 500)))
    logs = []
    assert app.run(str(p), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("重新登录" in line for line in logs)


def test_run_download_failure(tmp_path, table):
    t = dict(table)
    t["start~"] = FetchError("断网")
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(t), str(tmp_path), log=logs.append) == 1
    assert any("资源下载失败" in line for line in logs)


def test_run_corrupt_dictionary(tmp_path, table):
    t = dict(table)
    t["library/interfaces~2"] = table["library/interfaces~2"][:3000]
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(t), str(tmp_path), log=logs.append) == 1
    assert any("--refresh" in line for line in logs)


def test_run_bad_slot_structure(tmp_path, table):
    logs = []
    code = code_of("{ps[{p9r7605}]}")
    assert app.run(write_pcap(tmp_path, PETS), code, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert any("0–8" in line for line in logs)


def test_run_xlsx_locked_keeps_json(tmp_path, table, monkeypatch):
    def locked(*a, **k):
        raise PermissionError("被占用")
    monkeypatch.setattr(app, "write_xlsx", locked)
    logs = []
    assert app.run(write_pcap(tmp_path, PETS), None, FakeDownloader(table), str(tmp_path), log=logs.append) == 1
    assert (tmp_path / "roster.json").exists() and any("关闭" in line for line in logs)


def test_main_requires_admin_without_pcap(capsys):
    assert app.main([], admin=lambda: False) == 1
    assert "管理员" in capsys.readouterr().out


def test_main_bad_code_fails_before_capture(capsys):
    called = []
    assert app.main(["--code", "坏代码"], admin=lambda: True, capture=lambda d: called.append(d)) == 1
    assert called == [] and "阵型代码有误" in capsys.readouterr().out


def test_main_captures_then_runs(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out: seen.update(pcap=pcap, out=out) or 0)
    assert app.main(["--capture-dir", "cap", "--out", "o"], admin=lambda: True,
                    capture=lambda d: os.path.join(d, "x.pcapng")) == 0
    assert seen == {"pcap": os.path.join("cap", "x.pcapng"), "out": "o"}
    assert "--pcap" in capsys.readouterr().out


def test_main_capture_error(capsys):
    def fail(d):
        raise CaptureError("拒绝访问")
    assert app.main([], admin=lambda: True, capture=fail) == 1
    assert "抓包失败：拒绝访问" in capsys.readouterr().out


def test_main_pcap_skips_admin_check(monkeypatch):
    monkeypatch.setattr(app, "run", lambda pcap, code, d, out: 0)
    assert app.main(["--pcap", "a.pcapng"], admin=lambda: False) == 0


def test_main_keyboard_interrupt(capsys):
    def interrupted(d):
        raise KeyboardInterrupt
    assert app.main([], admin=lambda: True, capture=interrupted) == 1
    assert "已取消" in capsys.readouterr().out


def test_main_catches_unexpected_errors(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("意外")
    monkeypatch.setattr(app, "run", boom)
    assert app.main(["--pcap", "a"]) == 1
    out = capsys.readouterr().out
    assert "内部错误" in out and "Traceback" not in out
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_roster_main.py -q`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'roster_main'`

- [ ] **Step 3: 实现 `roster_main.py`**

```python
"""抓包读取背包精灵的养成属性，并解读阵型代码（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.capture import CaptureError, is_admin, run_capture
from aoqi_client.extract import ExtractError, create_param_names, extract_pets
from aoqi_client.formation_code import (FormationCodeError, build_slots, decode, pets_by_base,
                                        race_info)
from aoqi_client.gamemsg import MessageError, find_pet_list, parse_pet
from aoqi_client.pcap import PcapError, server_streams
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.roster_export import write_json, write_xlsx
from aoqi_client.swf import SwfError

DICT_KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate")


def load_pets(pcap_path):
    """返回 (精灵记录列表, warnings, 首包时间戳)。"""
    with open(pcap_path, "rb") as f:
        data = f.read()
    streams = server_streams(data)
    pl, warnings = find_pet_list(streams)
    pets = []
    for raw in pl:
        p, w = parse_pet(raw)
        pets.append(p)
        warnings += w
    stamps = [s.first_ts for s in streams if s.first_ts is not None]
    return pets, warnings, (min(stamps) if stamps else None)


def enrich(pets, info, warnings):
    """补上本体 raceId、本体名、品质。"""
    for p in pets:
        i = info.get(p["race_id"])
        if i is None:
            warnings.append("图鉴里查不到精灵 %s 的 raceId %s" % (p["name"], p["race_id"]))
            i = {"base": p["race_id"], "quality": ""}
        p["base_race_id"] = i["base"]
        p["base_name"] = info.get(i["base"], {}).get("name", "未知")
        p["quality"] = i["quality"]


def run(pcap_path, code, downloader, out_dir, log=print):
    decoded = None
    if code:
        try:
            decoded = decode(code)
        except FormationCodeError as e:
            log("阵型代码有误：%s" % e)
            return 1
    try:
        pets, warnings, captured_at = load_pets(pcap_path)
    except (OSError, PcapError, MessageError) as e:
        log("读取抓包失败：%s" % e)
        return 1
    try:
        res = fetch_all(downloader, log=log, keys=DICT_KEYS)
    except (FetchError, ResourceError) as e:
        log("资源下载失败：%s" % e)
        return 1
    try:
        names = create_param_names(res.files["interfaces"])
        dict_pets = extract_pets(res.files["petdictionarydata"], names)
        dict_pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
    except (SwfError, AbcError, AvmError, ExtractError) as e:
        log("图鉴解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1

    info = race_info(dict_pets)
    enrich(pets, info, warnings)
    pets.sort(key=lambda p: p.get("power") or 0, reverse=True)
    slots = None
    if decoded is not None:
        try:
            slots, w = build_slots(decoded, pets_by_base(pets, info), info)
        except FormationCodeError as e:
            log("阵型代码有误：%s" % e)
            return 1
        warnings += w

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "roster.json")
    xlsx_path = os.path.join(out_dir, "roster.xlsx")
    write_json(json_path, pets, slots, code, decoded, res.version, pcap_path, captured_at, warnings)
    result = 0
    try:
        write_xlsx(xlsx_path, pets, slots)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        result = 1

    summary = "完成：背包精灵 %d 只" % len(pets)
    if slots is not None:
        used = [s for s in slots if s["base_race_id"] is not None]
        summary += "，阵型 %d 格（已匹配 %d，未拥有 %d）" % (
            len(used), sum(1 for s in used if s["pet"]), sum(1 for s in used if not s["pet"]))
    log(summary + "，警告 %d 条" % len(warnings))
    for w in warnings:
        log("  " + w)
    log("输出：%s%s" % (json_path, "" if result else "，" + xlsx_path))
    return result


def main(argv=None, admin=is_admin, capture=run_capture):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="抓包读取奥奇传说背包精灵的养成属性，并解读阵型代码")
    p.add_argument("--code", help="阵型代码（AQ 开头、LEGEND 结尾）")
    p.add_argument("--pcap", help="读取已有的 pcapng 抓包文件；不传则自动抓包（需要管理员权限）")
    p.add_argument("--out", default="output", help="输出目录")
    p.add_argument("--cache", default="cache", help="资源缓存目录")
    p.add_argument("--capture-dir", default="capture", help="自动抓包时抓包文件的保存目录")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    a = p.parse_args(argv)
    try:
        if a.code:
            try:
                decode(a.code)
            except FormationCodeError as e:   # 尽早报错，不用等抓包
                print("阵型代码有误：%s" % e)
                return 1
        pcap = a.pcap
        if not pcap:
            if not admin():
                print("抓包需要管理员权限，请用管理员 PowerShell 运行，或用 --pcap 读取已有文件")
                return 1
            try:
                pcap = capture(a.capture_dir)
            except CaptureError as e:
                print("抓包失败：%s" % e)
                return 1
            print("抓包文件：%s（下次可用 --pcap 直接解析）" % pcap)
        return run(pcap, a.code, Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out)
    except KeyboardInterrupt:
        print("已取消")
        return 1
    except Exception as e:  # 兜底：给出可读提示而不是堆栈
        print("内部错误：%s: %s（可尝试加 --refresh 重新下载资源；如仍失败，请重新抓包）"
              % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_roster_main.py -q`
Expected: 16 passed

- [ ] **Step 5: 运行全部测试**

Run: `python -m pytest -q`
Expected: 165 passed

- [ ] **Step 6: 用真实抓包验证（手动；`capture/pets.pcapng` 是使用者本机的文件，不在仓库里）**

Run:

```bash
python roster_main.py --pcap capture/pets.pcapng --code "AQe3YwcHNbe3Awcjc0MDN9e3AycjY0OTZ9e3Azcjc1ODBhcjJhe3Azcjc1NzN9fXtwNHI2NTAxfXtwNXI2NDcxfXtwNnI2NTA2YXIxYXtwOHI2NDg2fX1dc2N7aHtpMzA2NDg2fXB7aTgwNjQ3N310c3tzW3tzW3twNGkwfV1pNTA2NDk2fV19fWExaTE3fQ==LEGEND"
```

Expected:
- 输出 `完成：背包精灵 84 只，阵型 7 格（已匹配 7，未拥有 0），警告 0 条`；
- `output/roster.json` 里雍华绮羽·女帝：`hp` 4461586、`speed` 1490、`super_mag_atk` 938921、`crit` 0.97、`block` 1.58；
- 罪犯克星·王者：`power` 31050、`power_max` 29700；
- 2 号格匹配罪犯克星·王者；3 号格 `link_type` 为「神使」；6 号格为「召唤」；8 号格备注为「由 6 号格召唤」；
- 「阵型网格」sheet 左上角 A1 是合成秘药·炼金，和游戏界面一致。

如果 `capture/pets.pcapng` 不存在，就以管理员身份运行 `python roster_main.py --code "<同上>"`，按提示重新登录游戏后按回车，再核对同样的数值。

- [ ] **Step 7: 提交**

```bash
git add roster_main.py tests/client/test_roster_main.py
git commit -m "feat: 精灵养成抓包解析命令行入口"
```
