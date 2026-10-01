# 客户端图鉴数据解析器 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 解析奥奇传说官方服务器上的 SWF 资源，提取全部 `[灵初]` 本体精灵的名字与技能表，输出 JSON + Excel，并支持手动名称修正。

**Architecture:** 纯 Python 管线，分 5 步：

1. `resources`：读 `start.xml` 和版本清单，算出最新文件名，下载并缓存；
2. `swf`：解压 SWF，取出 ABC 代码块；
3. `abc`：解析 ABC；
4. `avm`：只支持字面量构造的栈求值器，执行静态初始化方法，还原数据；
5. `extract` 抽取图鉴和技能 → `lingchu` 筛选与组装 → `export` 输出。

解析、求值、筛选都是纯函数；网络层通过注入 session、sleep、clock 来测试。

**Tech Stack:** Python 3.8 标准库（lzma、zlib、struct、xml.etree、html）、requests、openpyxl、pytest

**Spec:** `docs/superpowers/specs/2026-10-01-client-data-parser-design.md`

## Global Constraints

- 兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match` 语句，不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律使用简体中文。
- 资源根地址固定为 `https://aoqi.100bt.com/play/`，文件名格式为 `<路径>~<版本>.swf`；入口是 `start~<毫秒时间戳>.xml`。
- 只读官方服务器上的静态资源：不读本机客户端缓存，不连游戏服务器。
- 灵初本体的判定条件：`orgName` 以 `[灵初]` 开头，且 `canSeeinBook` 为 1，且 `groupRaceId` 为 0、`"0"`、空串或 `None`。
- 技能字段的顺序与分类固定为：

  | 字段 | 分类 |
  |---|---|
  | norSkillNo | 普通技 |
  | ultSkillNo | 超杀技 |
  | ultSuperSkillNo | 超级超杀技 |
  | heroSkillNo | 英雄技 |
  | transformSkillNo | 元素技 |
  | psychicsSkillNo | 通灵技 |
  | yuanLiSkillNo | 元力技 |
  | dragonJobSkillNo | 龙职技 |
  | largeSkillNo | 大招 |
  | legendSkillNo | 神运技 |

- 查不到的技能，技能名记为 `未找到`。同名形态的标注格式为 `同名第N形态`。
- 网络请求：默认间隔 0.5s，`timeout=15`，失败后按 1s、2s、4s 退避重试 3 次，原子写入缓存；`start.xml` 永不缓存。
- 输出到 `output/lingchu.json` 和 `output/lingchu.xlsx`；名称修正表默认是项目根目录的 `overrides.json`。
- 所有命令都在 `C:\Users\86198\Desktop\alx\aoqi-wiki` 目录下运行。

## Review Focus

1. 资源文件被截断或损坏（下载中断，或 CDN 返回 200 但内容是错误页）时，应输出可读的中文报错并以退出码 1 结束，不能抛出原始异常堆栈（Task 8 测试）。
2. `start.xml` 带 UTF-8 BOM 或前导空白时，应能正常解析（Task 5 测试）。
3. 用记事本保存的 `overrides.json` 带 BOM 时，应能正常读取（Task 6 测试）。
4. 技能字段值是字符串 `"0"`、数字字符串或整数 `0` 时，应正确判断为空或取出 ID，不能把 `"0"` 当成技能 ID 去查（Task 6 测试）。
5. `lingchu.xlsx` 正被 Excel 打开时，JSON 仍要写出，提示关闭 Excel，退出码为 1（Task 8 测试）。

---

## File Structure

| 文件 | 职责 |
|---|---|
| `requirements.txt` | 依赖：requests、openpyxl、pytest |
| `aoqi_client/__init__.py` | 包标记（空文件） |
| `aoqi_client/swf.py` | `SwfError`、`decompress`、`iter_tags`、`abc_blocks`、`binary_blobs` |
| `aoqi_client/abc.py` | `AbcError`、`Reader`、`AbcFile` |
| `aoqi_client/avm.py` | `AvmError`、`OPS`、`Ref`、`Call`、`disassemble`、`evaluate_cinit` |
| `aoqi_client/extract.py` | `ExtractError`、`create_param_names`、`extract_pets`、`extract_skills` |
| `aoqi_client/resources.py` | `BASE`、`NEEDED`、`ResourceError`、`FetchError`、`Resources`、`parse_start`、`parse_versiondata`、`resolve`、`Downloader`、`fetch_all` |
| `aoqi_client/lingchu.py` | `SKILL_FIELDS`、`NOT_FOUND`、`is_lingchu_main`、`clean_desc`、`split_name`、`load_overrides`、`build_spirits`、`missing_skills` |
| `aoqi_client/export.py` | `write_json`、`write_xlsx` |
| `client_main.py` | `run(downloader, out_dir, overrides_path, log)`、`main(argv)` |
| `overrides.json` | 名称修正表，初始内容 `{"207605": {"name": "自致血誓"}}` |
| `tests/__init__.py`、`tests/client/__init__.py` | 包标记 |
| `tests/client/build.py` | 测试辅助：构造最小 SWF / ABC / 字节码 |
| `tests/client/fixtures/` | 真实夹具：`interfaces.swf`、`battleconfig.swf`、`petdictionarydataupdate.swf` |
| `tests/client/test_*.py` | 各模块测试 |

---

### Task 1: SWF 容器解析

**Files:**
- Create: `requirements.txt`, `aoqi_client/__init__.py`, `aoqi_client/swf.py`, `tests/__init__.py`, `tests/client/__init__.py`, `tests/client/build.py`, `tests/client/test_swf.py`
- Create（复制探查期间下载的真实文件）: `tests/client/fixtures/interfaces.swf`, `tests/client/fixtures/battleconfig.swf`, `tests/client/fixtures/petdictionarydataupdate.swf`

**Interfaces:**
- Produces:
  - `class SwfError(Exception)`
  - `decompress(data: bytes) -> bytes`：返回去掉 8 字节文件头后的主体
  - `iter_tags(body: bytes) -> Iterator[Tuple[int, bytes]]`
  - `abc_blocks(data: bytes) -> List[bytes]`：参数是完整的 SWF 文件字节
  - `binary_blobs(data: bytes) -> Dict[str, bytes]`
  - 测试辅助 `tests/client/build.py`：`tag(code, payload) -> bytes`、`make_swf(tags, sig=b"FWS") -> bytes`、`symbol_class(pairs) -> bytes`、`binary_data(char_id, data) -> bytes`、`do_abc(abc_bytes) -> bytes`

- [ ] **Step 1: 建骨架、复制夹具**

`requirements.txt`：
```
requests>=2.24
openpyxl>=3.0
pytest>=8.0
```

`aoqi_client/__init__.py`、`tests/__init__.py`、`tests/client/__init__.py` 都是空文件。

```bash
mkdir -p tests/client/fixtures
S="C:/Users/86198/AppData/Local/Temp/claude/C--Users-86198-Desktop-alx-aoqi-wiki/d2534dc9-71f8-44e4-86a3-0b90132e4b69/scratchpad/swf"
cp "$S/interfaces~2026093021560874.swf" tests/client/fixtures/interfaces.swf
cp "$S/battleconfig~260930372598462.swf" tests/client/fixtures/battleconfig.swf
cp "$S/petdictionarydataupdate~2026093021560874.swf" tests/client/fixtures/petdictionarydataupdate.swf
```

- [ ] **Step 2: 写测试辅助 `tests/client/build.py`**

```python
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
```

- [ ] **Step 3: 编写失败测试 `tests/client/test_swf.py`**

```python
import os

import pytest

from aoqi_client.swf import SwfError, abc_blocks, binary_blobs, decompress, iter_tags
from tests.client.build import binary_data, do_abc, make_swf, symbol_class, tag

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def tags_of(data):
    return [(c, p) for c, p in iter_tags(decompress(data))]


@pytest.mark.parametrize("sig", [b"FWS", b"CWS", b"ZWS"])
def test_decompress_all_signatures(sig):
    swf = make_swf([tag(9, b"\x01\x02\x03")], sig=sig)
    assert tags_of(swf) == [(9, b"\x01\x02\x03"), (0, b"")]


def test_long_tag():
    payload = bytes(range(200))
    assert tags_of(make_swf([tag(87, payload)]))[0] == (87, payload)


def test_unknown_signature():
    with pytest.raises(SwfError):
        decompress(b"XYZ\x0a\x10\x00\x00\x00abcdefgh")


def test_too_short_or_corrupt():
    with pytest.raises(SwfError):
        decompress(b"CW")
    with pytest.raises(SwfError):
        decompress(b"CWS\x0a\x20\x00\x00\x00" + b"\x00" * 10)


def test_abc_blocks_and_binary_blobs():
    swf = make_swf([do_abc(b"ABC1"), tag(72, b"ABC2"),
                    binary_data(1, b"<xml/>"), symbol_class([(1, "pkg.Doc_cls")])])
    assert abc_blocks(swf) == [b"ABC1", b"ABC2"]
    assert binary_blobs(swf) == {"pkg.Doc_cls": b"<xml/>"}


def test_binary_blob_without_symbol_uses_id():
    assert binary_blobs(make_swf([binary_data(5, b"x")])) == {"5": b"x"}


def test_real_zws_fixture():
    with open(os.path.join(FIX, "petdictionarydataupdate.swf"), "rb") as f:
        data = f.read()
    assert data[:3] == b"ZWS"
    body = decompress(data)
    assert len(body) == 144236
    assert len(abc_blocks(data)) == 1
```

- [ ] **Step 4: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_swf.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.swf'`

- [ ] **Step 5: 实现 `aoqi_client/swf.py`**

```python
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
            end = payload.index(b"\x00", 4)
            out.append(payload[end + 1:])
        elif code == 72:
            out.append(payload)
    return out


def binary_blobs(data):
    """DefineBinaryData（87）的内容，键为 SymbolClass（76）登记的类名。"""
    blobs, names = {}, {}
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
    return {names.get(i, str(i)): b for i, b in blobs.items()}
```

- [ ] **Step 6: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_swf.py -v`
Expected: 全部 PASS

- [ ] **Step 7: 提交**

```bash
git add requirements.txt aoqi_client tests
git commit -m "feat: SWF 容器解析（FWS/CWS/ZWS）"
```

---

### Task 2: ABC 文件解析

**Files:**
- Create: `aoqi_client/abc.py`, `tests/client/test_abc.py`

**Interfaces:**
- Consumes: `tests/client/build.py` 中的 `build_abc`、`u30`
- Produces:
  - `class AbcError(Exception)`
  - `Reader(data)`：方法 `u8`、`u16`、`s24`、`u30`、`s32`、`d64`、`take(n)`，属性 `pos`
  - `AbcFile(data)`，属性：
    - `ints`、`uints`、`doubles`、`strings`（下标 0 为缺省值）；
    - `multinames`；
    - `methods`：`[{"param_count", "param_names"}]`；
    - `instances`：`[{"name", "iinit", "traits"}]`；
    - `classes`：`[{"cinit", "traits"}]`；
    - `bodies`：`{方法下标: bytes}`；
    - trait 为 dict，键有 `name`、`kind`，按类型另有 `method`、`slot`、`class`、`type`、`vindex`、`vkind`。
  - `AbcFile.name(mn_index) -> str`

- [ ] **Step 1: 编写失败测试 `tests/client/test_abc.py`**

```python
import pytest

from aoqi_client.abc import AbcError, AbcFile, Reader
from tests.client.build import build_abc, u30


def test_reader_varints():
    r = Reader(u30(5) + u30(300) + u30(0xFFFFFFFF))
    assert r.u30() == 5 and r.u30() == 300
    assert r.s32() == -1


def test_parse_minimal_abc():
    data = build_abc(["create", "raceId", "orgName"], names=[1],
                     code=b"\xd0\x30\x47", ints=[7, 300], param_names=[2, 3])
    abc = AbcFile(data)
    assert abc.strings == [None, "create", "raceId", "orgName"]
    assert abc.ints == [0, 7, 300]
    assert abc.name(1) == "create"
    assert abc.name(0) == ""
    assert abc.methods[0]["param_count"] == 2
    assert abc.methods[0]["param_names"] == ["raceId", "orgName"]
    assert abc.bodies[0] == b"\xd0\x30\x47"
    assert abc.instances == [] and abc.classes == []


def test_truncated_abc_raises():
    data = build_abc(["a"], names=[1], code=b"\x47")
    with pytest.raises(AbcError):
        AbcFile(data[:len(data) // 2])
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_abc.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.abc'`

- [ ] **Step 3: 实现 `aoqi_client/abc.py`**

```python
"""AVM2 ABC 文件解析：常量池、方法、类与方法体。"""
import struct


class AbcError(Exception):
    pass


class Reader:
    def __init__(self, data, pos=0):
        self.data = data
        self.pos = pos

    def take(self, n):
        if self.pos + n > len(self.data):
            raise IndexError("读取越界")
        v = self.data[self.pos:self.pos + n]
        self.pos += n
        return v

    def u8(self):
        return self.take(1)[0]

    def u16(self):
        return struct.unpack("<H", self.take(2))[0]

    def s24(self):
        return int.from_bytes(self.take(3), "little", signed=True)

    def u30(self):
        result = 0
        for i in range(5):
            b = self.u8()
            result |= (b & 0x7F) << (7 * i)
            if not b & 0x80:
                break
        return result & 0xFFFFFFFF

    def s32(self):
        v = self.u30()
        return v - (1 << 32) if v & 0x80000000 else v

    def d64(self):
        return struct.unpack("<d", self.take(8))[0]


class AbcFile:
    def __init__(self, data):
        try:
            self._parse(Reader(data))
        except (IndexError, struct.error) as e:
            raise AbcError("ABC 数据损坏：%s" % e)

    def _pool(self, r, read, default):
        n = r.u30()
        return [default] + [read() for _ in range(max(n - 1, 0))]

    def _parse(self, r):
        r.u16()
        r.u16()
        self.ints = self._pool(r, r.s32, 0)
        self.uints = self._pool(r, r.u30, 0)
        self.doubles = self._pool(r, r.d64, float("nan"))
        self.strings = self._pool(r, lambda: r.take(r.u30()).decode("utf-8", "replace"), None)
        self.namespaces = self._pool(r, lambda: (r.u8(), r.u30()), None)
        self.nssets = self._pool(r, lambda: [r.u30() for _ in range(r.u30())], None)
        self.multinames = self._pool(r, lambda: self._multiname(r), None)

        self.methods = []
        for _ in range(r.u30()):
            pc = r.u30()
            r.u30()  # 返回类型
            for _ in range(pc):
                r.u30()  # 参数类型
            r.u30()  # 方法名
            flags = r.u8()
            if flags & 0x08:  # HAS_OPTIONAL
                for _ in range(r.u30()):
                    r.u30()
                    r.u8()
            names = []
            if flags & 0x80:  # HAS_PARAM_NAMES
                names = [self.strings[r.u30()] for _ in range(pc)]
            self.methods.append({"param_count": pc, "param_names": names})

        for _ in range(r.u30()):  # metadata
            r.u30()
            for _ in range(r.u30() * 2):
                r.u30()

        count = r.u30()
        self.instances = []
        for _ in range(count):
            name = r.u30()
            r.u30()  # 父类
            flags = r.u8()
            if flags & 0x08:  # CONSTANT_ClassProtectedNs
                r.u30()
            for _ in range(r.u30()):  # 接口
                r.u30()
            iinit = r.u30()
            self.instances.append({"name": name, "iinit": iinit, "traits": self._traits(r)})
        self.classes = []
        for _ in range(count):
            cinit = r.u30()
            self.classes.append({"cinit": cinit, "traits": self._traits(r)})

        for _ in range(r.u30()):  # script
            r.u30()
            self._traits(r)

        self.bodies = {}
        for _ in range(r.u30()):
            method = r.u30()
            for _ in range(4):  # max_stack、local_count、init_scope_depth、max_scope_depth
                r.u30()
            code = r.take(r.u30())
            for _ in range(r.u30() * 5):  # 异常表
                r.u30()
            self._traits(r)
            self.bodies[method] = code

    def _multiname(self, r):
        kind = r.u8()
        if kind in (0x07, 0x0D):
            return ("QName", r.u30(), r.u30())
        if kind in (0x0F, 0x10):
            return ("RTQName", r.u30())
        if kind in (0x11, 0x12):
            return ("RTQNameL",)
        if kind in (0x09, 0x0E):
            return ("Multiname", r.u30(), r.u30())
        if kind in (0x1B, 0x1C):
            return ("MultinameL", r.u30())
        if kind == 0x1D:
            base = r.u30()
            return ("TypeName", base, [r.u30() for _ in range(r.u30())])
        raise AbcError("未知的 multiname 类型 0x%02x" % kind)

    def _traits(self, r):
        out = []
        for _ in range(r.u30()):
            t = {"name": r.u30()}
            kind = r.u8()
            k = kind & 0x0F
            t["kind"] = k
            if k in (0, 6):  # Slot / Const
                t["slot"] = r.u30()
                t["type"] = r.u30()
                t["vindex"] = r.u30()
                if t["vindex"]:
                    t["vkind"] = r.u8()
            elif k == 4:  # Class
                t["slot"] = r.u30()
                t["class"] = r.u30()
            elif k in (1, 2, 3, 5):  # Method / Getter / Setter / Function
                r.u30()
                t["method"] = r.u30()
            else:
                raise AbcError("未知的 trait 类型 %d" % k)
            if kind & 0x40:  # ATTR_Metadata
                for _ in range(r.u30()):
                    r.u30()
            out.append(t)
        return out

    def name(self, index):
        """multiname 的本地名；无法静态确定时返回空串。"""
        if not index or index >= len(self.multinames):
            return ""
        m = self.multinames[index]
        if m[0] == "QName":
            return self.strings[m[2]] or ""
        if m[0] in ("Multiname", "RTQName"):
            return self.strings[m[1]] or ""
        return ""
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_abc.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add aoqi_client/abc.py tests/client/test_abc.py
git commit -m "feat: ABC 文件解析"
```

---

### Task 3: 反汇编与字面量栈求值

**Files:**
- Create: `aoqi_client/avm.py`, `tests/client/test_avm.py`

**Interfaces:**
- Consumes: `AbcFile`（`ints`、`uints`、`doubles`、`strings`、`name()`、`bodies`）；测试辅助 `build_abc`、`asm`
- Produces:
  - `class AvmError(Exception)`
  - `OPS: Dict[int, Tuple[str, str]]`：操作码 → (名字, 操作数格式)；格式字符 `u`=u30、`s`=s24、`b`=u8、`S`=lookupswitch
  - `Ref(name)`：外部引用，按 `name` 判等
  - `Call(target, name, args)`：方法调用结果，按三个字段判等
  - `disassemble(code: bytes) -> List[Tuple[int, str, list]]`
  - `evaluate_cinit(abc: AbcFile, method_index: int) -> Dict[str, Any]`

- [ ] **Step 1: 编写失败测试 `tests/client/test_avm.py`**

```python
import pytest

from aoqi_client.abc import AbcFile
from aoqi_client.avm import AvmError, Call, Ref, disassemble, evaluate_cinit
from tests.client.build import asm, build_abc

# 字符串下标：1=X 2=a 3=C 4=D 5=Item 6=create 7=x
STRINGS = ["X", "a", "C", "D", "Item", "create", "x"]
# multiname 下标：1=X 2=C 3=D 4=Item 5=create
NAMES = [1, 3, 4, 5, 6]


def run(*ins, ints=()):
    abc = AbcFile(build_abc(STRINGS, NAMES, asm(*ins), ints=ints))
    return evaluate_cinit(abc, 0)


def test_newobject_and_initproperty():
    props = run(("getlocal0",), ("pushscope",),
                ("findproperty", 1), ("pushstring", 2), ("pushbyte", 5), ("newobject", 1),
                ("initproperty", 1), ("returnvoid",))
    assert props == {"X": {"a": 5}}


def test_dup_newarray_and_signed_immediates():
    props = run(("findproperty", 1), ("pushbyte", 255), ("dup",), ("pushshort", 0xFFFF),
                ("pushshort", 300), ("pushint", 1), ("newarray", 5), ("initproperty", 1),
                ("returnvoid",), ints=[123456])
    assert props == {"X": [-1, -1, -1, 300, 123456]}


def test_getlex_reads_earlier_constant():
    props = run(("findproperty", 2), ("pushstring", 7), ("initproperty", 2),
                ("findproperty", 3), ("getlex", 2), ("initproperty", 3), ("returnvoid",))
    assert props["D"] == "x"


def test_callproperty_builds_call():
    props = run(("findproperty", 3), ("getlex", 4), ("pushbyte", 1), ("pushnull",),
                ("callproperty", 5, 2), ("initproperty", 3), ("returnvoid",))
    assert props["D"] == Call(Ref("Item"), "create", [1, None])


def test_unsupported_instruction_raises():
    with pytest.raises(AvmError, match="add"):
        run(("pushbyte", 1), ("pushbyte", 2), ("add",), ("returnvoid",))


def test_stack_underflow_raises():
    with pytest.raises(AvmError):
        run(("pop",), ("returnvoid",))


def test_disassemble_unknown_opcode():
    with pytest.raises(AvmError, match="0xff"):
        disassemble(b"\x47\xff")


def test_disassemble_truncated():
    with pytest.raises(AvmError):
        disassemble(b"\x2c")  # pushstring 缺操作数


def test_missing_body():
    abc = AbcFile(build_abc(STRINGS, NAMES, b"\x47"))
    with pytest.raises(AvmError):
        evaluate_cinit(abc, 9)
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_avm.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.avm'`

- [ ] **Step 3: 实现 `aoqi_client/avm.py`**

```python
"""AVM2 反汇编，以及只支持字面量构造的静态初始化求值器。"""
from aoqi_client.abc import Reader


class AvmError(Exception):
    pass


# 操作码 -> (名字, 操作数格式)；u=u30, s=s24, b=u8, S=lookupswitch
OPS = {
    0x01: ("bkpt", ""), 0x02: ("nop", ""), 0x03: ("throw", ""), 0x04: ("getsuper", "u"),
    0x05: ("setsuper", "u"), 0x06: ("dxns", "u"), 0x07: ("dxnslate", ""), 0x08: ("kill", "u"),
    0x09: ("label", ""), 0x0C: ("ifnlt", "s"), 0x0D: ("ifnle", "s"), 0x0E: ("ifngt", "s"),
    0x0F: ("ifnge", "s"), 0x10: ("jump", "s"), 0x11: ("iftrue", "s"), 0x12: ("iffalse", "s"),
    0x13: ("ifeq", "s"), 0x14: ("ifne", "s"), 0x15: ("iflt", "s"), 0x16: ("ifle", "s"),
    0x17: ("ifgt", "s"), 0x18: ("ifge", "s"), 0x19: ("ifstricteq", "s"), 0x1A: ("ifstrictne", "s"),
    0x1B: ("lookupswitch", "S"), 0x1C: ("pushwith", ""), 0x1D: ("popscope", ""),
    0x1E: ("nextname", ""), 0x1F: ("hasnext", ""), 0x20: ("pushnull", ""),
    0x21: ("pushundefined", ""), 0x23: ("nextvalue", ""), 0x24: ("pushbyte", "b"),
    0x25: ("pushshort", "u"), 0x26: ("pushtrue", ""), 0x27: ("pushfalse", ""), 0x28: ("pushnan", ""),
    0x29: ("pop", ""), 0x2A: ("dup", ""), 0x2B: ("swap", ""), 0x2C: ("pushstring", "u"),
    0x2D: ("pushint", "u"), 0x2E: ("pushuint", "u"), 0x2F: ("pushdouble", "u"),
    0x30: ("pushscope", ""), 0x31: ("pushnamespace", "u"), 0x32: ("hasnext2", "uu"),
    0x40: ("newfunction", "u"), 0x41: ("call", "u"), 0x42: ("construct", "u"),
    0x43: ("callmethod", "uu"), 0x44: ("callstatic", "uu"), 0x45: ("callsuper", "uu"),
    0x46: ("callproperty", "uu"), 0x47: ("returnvoid", ""), 0x48: ("returnvalue", ""),
    0x49: ("constructsuper", "u"), 0x4A: ("constructprop", "uu"), 0x4C: ("callproplex", "uu"),
    0x4E: ("callsupervoid", "uu"), 0x4F: ("callpropvoid", "uu"), 0x53: ("applytype", "u"),
    0x55: ("newobject", "u"), 0x56: ("newarray", "u"), 0x57: ("newactivation", ""),
    0x58: ("newclass", "u"), 0x59: ("getdescendants", "u"), 0x5A: ("newcatch", "u"),
    0x5D: ("findpropstrict", "u"), 0x5E: ("findproperty", "u"), 0x5F: ("finddef", "u"),
    0x60: ("getlex", "u"), 0x61: ("setproperty", "u"), 0x62: ("getlocal", "u"),
    0x63: ("setlocal", "u"), 0x64: ("getglobalscope", ""), 0x65: ("getscopeobject", "b"),
    0x66: ("getproperty", "u"), 0x68: ("initproperty", "u"), 0x6A: ("deleteproperty", "u"),
    0x6C: ("getslot", "u"), 0x6D: ("setslot", "u"), 0x6E: ("getglobalslot", "u"),
    0x6F: ("setglobalslot", "u"), 0x70: ("convert_s", ""), 0x71: ("esc_xelem", ""),
    0x72: ("esc_xattr", ""), 0x73: ("convert_i", ""), 0x74: ("convert_u", ""),
    0x75: ("convert_d", ""), 0x76: ("convert_b", ""), 0x77: ("convert_o", ""),
    0x78: ("checkfilter", ""), 0x80: ("coerce", "u"), 0x81: ("coerce_b", ""), 0x82: ("coerce_a", ""),
    0x83: ("coerce_i", ""), 0x84: ("coerce_d", ""), 0x85: ("coerce_s", ""), 0x86: ("astype", "u"),
    0x87: ("astypelate", ""), 0x88: ("coerce_u", ""), 0x89: ("coerce_o", ""), 0x90: ("negate", ""),
    0x91: ("increment", ""), 0x92: ("inclocal", "u"), 0x93: ("decrement", ""),
    0x94: ("declocal", "u"), 0x95: ("typeof", ""), 0x96: ("not", ""), 0x97: ("bitnot", ""),
    0xA0: ("add", ""), 0xA1: ("subtract", ""), 0xA2: ("multiply", ""), 0xA3: ("divide", ""),
    0xA4: ("modulo", ""), 0xA5: ("lshift", ""), 0xA6: ("rshift", ""), 0xA7: ("urshift", ""),
    0xA8: ("bitand", ""), 0xA9: ("bitor", ""), 0xAA: ("bitxor", ""), 0xAB: ("equals", ""),
    0xAC: ("strictequals", ""), 0xAD: ("lessthan", ""), 0xAE: ("lessequals", ""),
    0xAF: ("greaterthan", ""), 0xB0: ("greaterequals", ""), 0xB1: ("instanceof", ""),
    0xB2: ("istype", "u"), 0xB3: ("istypelate", ""), 0xB4: ("in", ""), 0xC0: ("increment_i", ""),
    0xC1: ("decrement_i", ""), 0xC2: ("inclocal_i", "u"), 0xC3: ("declocal_i", "u"),
    0xC4: ("negate_i", ""), 0xC5: ("add_i", ""), 0xC6: ("subtract_i", ""), 0xC7: ("multiply_i", ""),
    0xD0: ("getlocal0", ""), 0xD1: ("getlocal1", ""), 0xD2: ("getlocal2", ""),
    0xD3: ("getlocal3", ""), 0xD4: ("setlocal0", ""), 0xD5: ("setlocal1", ""),
    0xD6: ("setlocal2", ""), 0xD7: ("setlocal3", ""), 0xEF: ("debug", "bubu"),
    0xF0: ("debugline", "u"), 0xF1: ("debugfile", "u"), 0xF2: ("bkptline", "u"),
    0xF3: ("timestamp", ""),
}

# 不改变栈上值、可直接跳过的指令
_PASSTHROUGH = {"coerce", "coerce_a", "coerce_b", "coerce_d", "coerce_i", "coerce_o", "coerce_s",
                "coerce_u", "convert_b", "convert_d", "convert_i", "convert_o", "convert_s",
                "convert_u", "debug", "debugline", "debugfile", "label", "nop", "popscope"}


class Ref:
    """getlex/getproperty 得到的外部引用（类或未知常量）。"""
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return isinstance(other, Ref) and other.name == self.name

    def __hash__(self):
        return hash(("Ref", self.name))

    def __repr__(self):
        return "Ref(%r)" % self.name


class Call:
    """方法调用的符号结果，如 PetDictionaryDataItem.create(...)。"""
    __slots__ = ("target", "name", "args")

    def __init__(self, target, name, args):
        self.target, self.name, self.args = target, name, args

    def __eq__(self, other):
        return (isinstance(other, Call) and other.target == self.target
                and other.name == self.name and other.args == self.args)

    def __repr__(self):
        return "Call(%r, %r, %d 个参数)" % (self.target, self.name, len(self.args))


_SCOPE = Ref("<作用域>")


def disassemble(code):
    r = Reader(code)
    out = []
    try:
        while r.pos < len(code):
            pos = r.pos
            op = r.u8()
            if op not in OPS:
                raise AvmError("未知操作码 0x%02x @%d" % (op, pos))
            name, fmt = OPS[op]
            args = []
            if fmt == "S":
                args.append(r.s24())
                n = r.u30()
                args += [r.s24() for _ in range(n + 1)]
            else:
                for f in fmt:
                    args.append(r.u30() if f == "u" else r.s24() if f == "s" else r.u8())
            out.append((pos, name, args))
    except IndexError:
        raise AvmError("字节码被截断 @%d" % r.pos)
    return out


def _popn(st, n, pos):
    if n > len(st):
        raise AvmError("栈下溢 @%d" % pos)
    if n == 0:
        return []
    items = st[-n:]
    del st[-n:]
    return items


def evaluate_cinit(abc, method_index):
    """模拟执行静态初始化方法，返回 initproperty/setproperty 到作用域上的属性。"""
    if method_index not in abc.bodies:
        raise AvmError("方法 %d 没有方法体" % method_index)
    props, st = {}, []
    for pos, op, args in disassemble(abc.bodies[method_index]):
        if op == "pushstring":
            st.append(abc.strings[args[0]])
        elif op == "pushbyte":
            v = args[0]
            st.append(v - 256 if v > 127 else v)
        elif op == "pushshort":
            v = args[0] & 0xFFFF
            st.append(v - 65536 if v >= 32768 else v)
        elif op == "pushint":
            st.append(abc.ints[args[0]])
        elif op == "pushuint":
            st.append(abc.uints[args[0]])
        elif op == "pushdouble":
            st.append(abc.doubles[args[0]])
        elif op == "pushtrue":
            st.append(True)
        elif op == "pushfalse":
            st.append(False)
        elif op in ("pushnull", "pushundefined"):
            st.append(None)
        elif op == "pushnan":
            st.append(float("nan"))
        elif op == "dup":
            st.append(_popn(st, 1, pos)[0])
            st.append(st[-1])
        elif op == "pop":
            _popn(st, 1, pos)
        elif op == "swap":
            a, b = _popn(st, 2, pos)
            st += [b, a]
        elif op in ("findproperty", "findpropstrict"):
            st.append(_SCOPE)
        elif op == "getlex":
            name = abc.name(args[0])
            st.append(props[name] if name in props else Ref(name))
        elif op == "getproperty":
            obj = _popn(st, 1, pos)[0]
            name = abc.name(args[0])
            if obj is _SCOPE:
                st.append(props[name] if name in props else Ref(name))
            else:
                st.append(Ref("%s.%s" % (getattr(obj, "name", "?"), name)))
        elif op in ("initproperty", "setproperty"):
            obj, value = _popn(st, 2, pos)
            name = abc.name(args[0])
            if obj is _SCOPE:
                props[name] = value
            elif isinstance(obj, dict):
                obj[name] = value
        elif op == "newobject":
            items = _popn(st, 2 * args[0], pos)
            st.append({str(items[i]): items[i + 1] for i in range(0, len(items), 2)})
        elif op == "newarray":
            st.append(_popn(st, args[0], pos))
        elif op in ("callproperty", "callproplex", "constructprop", "callpropvoid"):
            call_args = _popn(st, args[1], pos)
            target = _popn(st, 1, pos)[0]
            if op != "callpropvoid":
                st.append(Call(target, abc.name(args[0]), call_args))
        elif op == "getlocal0":
            st.append(Ref("this"))
        elif op == "pushscope":
            _popn(st, 1, pos)
        elif op in _PASSTHROUGH:
            pass
        elif op == "returnvoid":
            break
        else:
            raise AvmError("不支持的指令 %s @%d" % (op, pos))
    return props
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_avm.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add aoqi_client/avm.py tests/client/test_avm.py
git commit -m "feat: AVM2 反汇编与字面量栈求值"
```

---

### Task 4: 图鉴与技能抽取

**Files:**
- Create: `aoqi_client/extract.py`, `tests/client/test_extract.py`

**Interfaces:**
- Consumes: `abc_blocks`（swf）、`AbcFile`（abc）、`evaluate_cinit`、`Call`、`Ref`（avm）
- Produces:
  - `class ExtractError(Exception)`
  - `create_param_names(interfaces_swf: bytes) -> List[str]`
  - `extract_pets(dict_swf: bytes, param_names: List[str]) -> Dict[str, dict]`：键为图鉴键（字符串），值为 `{参数名: 值}`；值里不会出现 `Call` 或 `Ref`
  - `extract_skills(battleconfig_swf: bytes) -> Dict[str, dict]`：`{技能ID字符串: {"name", "desc"}}`

- [ ] **Step 1: 编写失败测试 `tests/client/test_extract.py`**

```python
import os

import pytest

from aoqi_client.avm import Call, Ref
from aoqi_client.extract import (ExtractError, create_param_names, extract_pets,
                                 extract_skills)

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def read(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def names():
    return create_param_names(read("interfaces.swf"))


@pytest.fixture(scope="module")
def pets(names):
    return extract_pets(read("petdictionarydataupdate.swf"), names)


@pytest.fixture(scope="module")
def skills():
    return extract_skills(read("battleconfig.swf"))


def test_param_names(names):
    assert len(names) == 67
    assert names[0] == "raceId" and names[1] == "orgName"
    assert names[14] == "norSkillNo" and names[45] == "skinFusion"


def test_extract_pets(pets):
    assert len(pets) == 330
    p = pets["7605"]
    assert p["orgName"] == "[灵初]万血之冠·薇斯佩拉"
    assert p["raceId"] == 7605 and p["canSeeinBook"] == 1 and p["groupRaceId"] == 0
    assert p["norSkillNo"] == 107605 and p["legendSkillNo"] == 927605
    assert p["birthPlace"] == "灵初薇斯佩拉挑战获得"
    assert pets["7606"]["groupRaceId"] == 7605  # 皮肤指向本体


def test_pets_have_no_symbolic_values(pets):
    for p in pets.values():
        for v in p.values():
            assert not isinstance(v, (Call, Ref))


def test_extract_skills(skills):
    assert len(skills) > 20000
    assert skills["107605"]["name"] == "荆冠敕令"
    assert skills["207605"]["name"] == "白玫血誓"
    assert skills["927605"]["desc"].startswith("1.拥有[灵初被动]")


def test_wrong_files_raise():
    with pytest.raises(ExtractError):
        create_param_names(read("petdictionarydataupdate.swf"))
    with pytest.raises(ExtractError):
        extract_skills(read("petdictionarydataupdate.swf"))
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_extract.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.extract'`

- [ ] **Step 3: 实现 `aoqi_client/extract.py`**

```python
"""从 SWF 中抽取图鉴记录与技能表。"""
from aoqi_client.abc import AbcFile
from aoqi_client.avm import Call, Ref, evaluate_cinit
from aoqi_client.swf import abc_blocks


class ExtractError(Exception):
    pass


def _classes(swf_bytes):
    """逐个产出 (AbcFile, 类名, class_info)。"""
    for data in abc_blocks(swf_bytes):
        abc = AbcFile(data)
        for ins, cl in zip(abc.instances, abc.classes):
            yield abc, abc.name(ins["name"]), cl


def _plain(v):
    return None if isinstance(v, (Call, Ref)) else v


def create_param_names(interfaces_swf):
    """PetDictionaryDataItem.create 的参数名，即图鉴记录的字段名。"""
    for abc, cname, cl in _classes(interfaces_swf):
        if cname != "PetDictionaryDataItem":
            continue
        for t in cl["traits"]:
            if "method" in t and abc.name(t["name"]) == "create":
                names = abc.methods[t["method"]]["param_names"]
                if names:
                    return names
    raise ExtractError("找不到 PetDictionaryDataItem.create 的参数名")


def extract_pets(dict_swf, param_names):
    """收集形如 {键: PetDictionaryDataItem.create(...)} 的图鉴记录。"""
    pets = {}
    for abc, _, cl in _classes(dict_swf):
        for value in evaluate_cinit(abc, cl["cinit"]).values():
            if not isinstance(value, dict):
                continue
            for key, call in value.items():
                if (isinstance(call, Call) and call.name == "create"
                        and len(call.args) == len(param_names)):
                    pets[str(key)] = {n: _plain(a) for n, a in zip(param_names, call.args)}
    return pets


def extract_skills(battleconfig_swf):
    """合并所有 SkillConfigSimple* 类的 MAP：{技能ID: {name, desc}}。"""
    skills = {}
    for abc, cname, cl in _classes(battleconfig_swf):
        if not cname.startswith("SkillConfigSimple"):
            continue
        table = evaluate_cinit(abc, cl["cinit"]).get("MAP")
        if not isinstance(table, dict):
            continue
        for sid, item in table.items():
            if isinstance(item, dict):
                skills[str(sid)] = {"name": _plain(item.get("name")), "desc": _plain(item.get("desc"))}
    if not skills:
        raise ExtractError("没有找到技能表（SkillConfigSimple*.MAP）")
    return skills
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_extract.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add aoqi_client/extract.py tests/client/test_extract.py
git commit -m "feat: 图鉴记录与技能表抽取"
```

---

### Task 5: 资源版本解析与下载

**Files:**
- Create: `aoqi_client/resources.py`, `tests/client/test_resources.py`

**Interfaces:**
- Consumes: `binary_blobs`（swf）；测试辅助 `make_swf`、`binary_data`、`symbol_class`
- Produces:
  - `BASE = "https://aoqi.100bt.com/play/"`
  - `NEEDED = {"interfaces": "library/interfaces", "petdictionarydata": "pet/petdictionarydata", "petdictionarydataupdate": "pet/petdictionarydataupdate", "battleconfig": "battleconfig/battleconfig"}`
  - `class ResourceError(Exception)`、`class FetchError(Exception)`
  - `Resources(files: Dict[str, bytes], version: str, urls: Dict[str, str])`（namedtuple）
  - `parse_start(text: str) -> Tuple[str, Dict[str, str]]`
  - `parse_versiondata(swf_bytes: bytes) -> Dict[str, str]`
  - `resolve(path, overrides, manifest) -> str`：返回完整 URL
  - `Downloader(cache_dir, delay=0.5, retries=3, refresh=False, session=None, sleep=time.sleep, clock=time.monotonic)`，方法 `get_bytes(url, cache=True) -> bytes`
  - `fetch_all(downloader, now_ms=None, log=print) -> Resources`

- [ ] **Step 1: 编写失败测试 `tests/client/test_resources.py`**

```python
import pytest
import requests

from aoqi_client.resources import (BASE, Downloader, FetchError, ResourceError, fetch_all,
                                   parse_start, parse_versiondata, resolve)
from tests.client.build import binary_data, make_swf, symbol_class

START = """\ufeff
<r><t>open</t><v>20260930468207480</v><m />
<u><f n="battleconfig/battleconfig" v="260930372598462" /><f n="skin/a1" v="9" /></u></r>"""

MANIFEST_XML = ('\ufeff<?xml version="1.0" encoding="utf-8"?>\n<version releaseDate="20260930">'
                '<f n="library/interfaces" v="11" s="1"/><f n="pet/petdictionarydata" v="22"/>'
                '<f n="pet/petdictionarydataupdate" v="33"/><f n="battleconfig/battleconfig" v="44"/>'
                '</version>')


def versiondata_swf():
    return make_swf([binary_data(1, MANIFEST_XML.encode("utf-8")),
                     symbol_class([(1, "mmo.versiondata.DocClass_cls")])], sig=b"CWS")


def test_parse_start_with_bom_and_whitespace():
    # Review Focus 2
    v, overrides = parse_start(START)
    assert v == "20260930468207480"
    assert overrides == {"battleconfig/battleconfig": "260930372598462", "skin/a1": "9"}


def test_parse_start_missing_version():
    with pytest.raises(ResourceError):
        parse_start("<r><u/></r>")
    with pytest.raises(ResourceError):
        parse_start("不是 XML")


def test_parse_versiondata():
    m = parse_versiondata(versiondata_swf())
    assert m["library/interfaces"] == "11" and m["battleconfig/battleconfig"] == "44"


def test_parse_versiondata_without_manifest():
    with pytest.raises(ResourceError):
        parse_versiondata(make_swf([binary_data(1, b"<other/>")]))


def test_resolve_prefers_override():
    m = {"battleconfig/battleconfig": "44", "pet/petdictionarydata": "22"}
    o = {"battleconfig/battleconfig": "260930372598462"}
    assert resolve("battleconfig/battleconfig", o, m) == BASE + "battleconfig/battleconfig~260930372598462.swf"
    assert resolve("pet/petdictionarydata", o, m) == BASE + "pet/petdictionarydata~22.swf"
    with pytest.raises(ResourceError):
        resolve("library/nothing", o, m)


class Resp:
    def __init__(self, status, content):
        self.status_code, self.content = status, content


class Session:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Clock:
    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s

    def clock(self):
        return self.now


def make(tmp_path, results, **kw):
    c, s = Clock(), Session(results)
    return Downloader(str(tmp_path), session=s, sleep=c.sleep, clock=c.clock, **kw), s, c


def test_downloader_caches_by_url_path(tmp_path):
    d, s, _ = make(tmp_path, [Resp(200, b"SWF")])
    url = BASE + "pet/petdictionarydata~22.swf"
    assert d.get_bytes(url) == b"SWF"
    assert (tmp_path / "play" / "pet" / "petdictionarydata~22.swf").read_bytes() == b"SWF"
    assert d.get_bytes(url) == b"SWF" and len(s.calls) == 1


def test_downloader_no_cache_flag(tmp_path):
    d, s, _ = make(tmp_path, [Resp(200, b"a"), Resp(200, b"b")])
    url = BASE + "start~1.xml"
    assert d.get_bytes(url, cache=False) == b"a"
    assert d.get_bytes(url, cache=False) == b"b"
    assert not list(tmp_path.rglob("*.xml"))


def test_downloader_retry_and_give_up(tmp_path):
    d, s, c = make(tmp_path, [requests.ConnectionError("断"), Resp(404, b"")] + [requests.Timeout("慢")] * 2, delay=0)
    with pytest.raises(FetchError):
        d.get_bytes(BASE + "x~1.swf")
    assert len(s.calls) == 4
    assert [x for x in c.sleeps if x >= 1] == [1, 2, 4]
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_downloader_refresh(tmp_path):
    f = tmp_path / "play" / "x~1.swf"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"old")
    d, _, _ = make(tmp_path, [Resp(200, b"new")], refresh=True)
    assert d.get_bytes(BASE + "x~1.swf") == b"new"


class FakeDownloader:
    def __init__(self, table):
        self.table, self.calls = table, []

    def get_bytes(self, url, cache=True):
        self.calls.append((url, cache))
        for key, value in self.table.items():
            if key in url:
                return value
        raise FetchError("没有 " + url)


def test_fetch_all():
    fd = FakeDownloader({
        "start~": START.encode("utf-8"),
        "versiondata~20260930468207480.swf": versiondata_swf(),
        "library/interfaces~11": b"I", "pet/petdictionarydata~22": b"P",
        "pet/petdictionarydataupdate~33": b"U", "battleconfig/battleconfig~260930372598462": b"B",
    })
    res = fetch_all(fd, now_ms=1234, log=lambda s: None)
    assert res.files == {"interfaces": b"I", "petdictionarydata": b"P",
                         "petdictionarydataupdate": b"U", "battleconfig": b"B"}
    assert res.version == "20260930468207480"
    assert fd.calls[0] == (BASE + "start~1234.xml", False)
    assert res.urls["battleconfig"].endswith("battleconfig~260930372598462.swf")
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_resources.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.resources'`

- [ ] **Step 3: 实现 `aoqi_client/resources.py`**

```python
"""资源版本解析（start.xml + versiondata）与带缓存的下载器。"""
import os
import time
import xml.etree.ElementTree as ET
from collections import namedtuple
from urllib.parse import urlparse

import requests

from aoqi_client.swf import SwfError, binary_blobs

BASE = "https://aoqi.100bt.com/play/"
NEEDED = {
    "interfaces": "library/interfaces",
    "petdictionarydata": "pet/petdictionarydata",
    "petdictionarydataupdate": "pet/petdictionarydataupdate",
    "battleconfig": "battleconfig/battleconfig",
}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

Resources = namedtuple("Resources", "files version urls")


class ResourceError(Exception):
    pass


class FetchError(Exception):
    pass


def parse_start(text):
    """返回 (版本清单版本号, 热更新覆盖表 {路径: 版本})。"""
    try:
        root = ET.fromstring(text.lstrip("\ufeff \r\n\t"))
    except ET.ParseError as e:
        raise ResourceError("start.xml 不是有效的 XML：%s" % e)
    version = (root.findtext("v") or "").strip()
    if not version:
        raise ResourceError("start.xml 缺少 <v> 版本号")
    overrides = {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    return version, overrides


def parse_versiondata(swf_bytes):
    """从 versiondata SWF 内嵌的 <version> XML 读出 {路径: 版本}。"""
    try:
        blobs = binary_blobs(swf_bytes)
    except SwfError as e:
        raise ResourceError("版本清单 SWF 损坏：%s" % e)
    for blob in blobs.values():
        text = blob.decode("utf-8", "replace").lstrip("\ufeff")
        if "<version" not in text[:300]:
            continue
        try:
            root = ET.fromstring(text)
        except ET.ParseError as e:
            raise ResourceError("版本清单 XML 无效：%s" % e)
        return {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    raise ResourceError("版本清单 SWF 中没有 <version> 数据")


def resolve(path, overrides, manifest):
    version = overrides.get(path) or manifest.get(path)
    if not version:
        raise ResourceError("版本清单中找不到资源 %s" % path)
    return "%s%s~%s.swf" % (BASE, path, version)


class Downloader:
    def __init__(self, cache_dir, delay=0.5, retries=3, refresh=False,
                 session=None, sleep=time.sleep, clock=time.monotonic):
        self.cache_dir = cache_dir
        self.delay = delay
        self.retries = retries
        self.refresh = refresh
        self.session = session or requests.Session()
        self.sleep = sleep
        self.clock = clock
        self._last = None

    def get_bytes(self, url, cache=True):
        path = os.path.join(self.cache_dir, *urlparse(url).path.strip("/").split("/"))
        if cache and not self.refresh and os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        data = self._download(url)
        if cache:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"  # 先写临时文件再替换，避免残缺缓存
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        return data

    def _download(self, url):
        last_err = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(2 ** (attempt - 1))  # 1s、2s、4s
            self._throttle()
            try:
                r = self.session.get(url, timeout=15, headers={"User-Agent": UA})
                if r.status_code != 200:
                    raise FetchError("HTTP %d" % r.status_code)
                return r.content
            except (requests.RequestException, FetchError) as e:
                last_err = e
        raise FetchError("%s 下载失败：%s" % (url, last_err))

    def _throttle(self):
        if self._last is not None:
            wait = self.delay - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()


def fetch_all(downloader, now_ms=None, log=print):
    """按 start.xml → versiondata → 各资源 的顺序下载，返回 Resources。"""
    stamp = now_ms if now_ms is not None else int(time.time() * 1000)
    start = downloader.get_bytes("%sstart~%d.xml" % (BASE, stamp), cache=False)
    version, overrides = parse_start(start.decode("utf-8", "replace"))
    log("资源版本：%s（热更新覆盖 %d 项）" % (version, len(overrides)))
    manifest = parse_versiondata(downloader.get_bytes("%sversiondata~%s.swf" % (BASE, version)))
    files, urls = {}, {}
    for key, path in NEEDED.items():
        urls[key] = resolve(path, overrides, manifest)
        log("下载 %s" % urls[key])
        files[key] = downloader.get_bytes(urls[key])
    return Resources(files, version, urls)
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_resources.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add aoqi_client/resources.py tests/client/test_resources.py
git commit -m "feat: 资源版本解析与下载缓存"
```

---

### Task 6: 灵初筛选、技能组装与名称修正

**Files:**
- Create: `aoqi_client/lingchu.py`, `tests/client/test_lingchu.py`

**Interfaces:**
- Consumes: `extract_pets` / `extract_skills` 的输出结构
- Produces:
  - `SKILL_FIELDS: List[Tuple[str, str]]`（顺序见 Global Constraints）、`NOT_FOUND = "未找到"`
  - `is_lingchu_main(pet: dict) -> bool`
  - `clean_desc(s) -> str`
  - `split_name(name) -> Tuple[str, str]`
  - `load_overrides(path) -> Dict[str, dict]`
  - `build_spirits(pets, skills, overrides=None) -> List[dict]`：按 raceId 降序；每条记录包含 `race_id`、`name`、`title`、`spirit`、`quality`、`obtain`、`desc`、`form`、`skills`；每个技能包含 `category`、`field`、`skill_id`、`name`、`desc`、`overridden`
  - `missing_skills(spirits) -> List[dict]`：`[{race_id, name, field, skill_id}]`

- [ ] **Step 1: 编写失败测试 `tests/client/test_lingchu.py`**

```python
import pytest

from aoqi_client.lingchu import (NOT_FOUND, build_spirits, clean_desc, is_lingchu_main,
                                 load_overrides, missing_skills, split_name)


def pet(rid, name, see=1, group=0, **skills):
    p = {"raceId": rid, "orgName": name, "canSeeinBook": see, "groupRaceId": group,
         "quality": "SSS", "birthPlace": "活动获得", "desc": "简介<br>第二行",
         "norSkillNo": 0, "ultSkillNo": 0, "ultSuperSkillNo": 0, "heroSkillNo": 0,
         "transformSkillNo": 0, "psychicsSkillNo": 0, "yuanLiSkillNo": 0,
         "dragonJobSkillNo": 0, "largeSkillNo": 0, "legendSkillNo": 0}
    p.update(skills)
    return p


SKILLS = {
    "107605": {"name": "荆冠敕令", "desc": "<font color='#00FFFF'>攻击1位精灵</font>"},
    "207605": {"name": "白玫血誓", "desc": "攻击&amp;出手"},
    "927605": {"name": "薇斯佩拉天命技", "desc": "1.拥有[灵初被动]；<br>2.拥有[坚固防御·200]"},
}


def test_is_lingchu_main():
    assert is_lingchu_main(pet(1, "[灵初]甲·乙"))
    assert is_lingchu_main(pet(1, "[灵初]甲·乙", group="0"))
    assert is_lingchu_main(pet(1, "[灵初]甲·乙", group=None))
    assert not is_lingchu_main(pet(1, "[灵初]甲·乙", see=0))      # 隐藏变体
    assert not is_lingchu_main(pet(1, "[灵初]甲·乙", group=7605))  # 皮肤
    assert not is_lingchu_main(pet(1, "月下玫瑰·薇斯佩拉"))
    assert not is_lingchu_main({"orgName": None})


def test_clean_desc():
    assert clean_desc("<font color='#00FFFF'>攻击</font><br>2.拥有&lt;x&gt;") == "攻击\n2.拥有<x>"
    assert clean_desc("a<BR/>b") == "a\nb"
    assert clean_desc(None) == ""


def test_split_name():
    assert split_name("[灵初]万血之冠·薇斯佩拉") == ("万血之冠", "薇斯佩拉")
    assert split_name("[灵初]无点号") == ("", "无点号")


def test_build_spirits_skills_and_order():
    pets = {
        "7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605, ultSkillNo=207605,
                    legendSkillNo=927605, yuanLiSkillNo=706799),
        "7606": pet(7606, "月下玫瑰·薇斯佩拉", group=7605, norSkillNo=107606),
        "100": pet(100, "[灵初]旧·精灵", norSkillNo="107605"),
    }
    out = build_spirits(pets, SKILLS)
    assert [s["race_id"] for s in out] == [7605, 100]
    s = out[0]
    assert (s["title"], s["spirit"], s["quality"], s["obtain"], s["desc"], s["form"]) == \
        ("万血之冠", "薇斯佩拉", "SSS", "活动获得", "简介\n第二行", "")
    assert [(k["category"], k["skill_id"], k["name"]) for k in s["skills"]] == [
        ("普通技", "107605", "荆冠敕令"), ("超杀技", "207605", "白玫血誓"),
        ("元力技", "706799", NOT_FOUND), ("神运技", "927605", "薇斯佩拉天命技")]
    assert s["skills"][0]["desc"] == "攻击1位精灵"
    assert s["skills"][1]["desc"] == "攻击&出手"
    assert s["skills"][2]["desc"] == ""
    assert out[1]["skills"][0]["skill_id"] == "107605"   # 数字字符串照常查询


def test_zero_like_values_are_empty():
    # Review Focus 4
    out = build_spirits({"1": pet(1, "[灵初]甲·乙", norSkillNo="0", ultSkillNo="",
                                  heroSkillNo=None, legendSkillNo=0)}, SKILLS)
    assert out[0]["skills"] == []


def test_forms_numbered_by_race_id():
    pets = {str(r): pet(r, "[灵初]无尽天命·我自不休") for r in (6591, 6576, 6586)}
    pets["1"] = pet(1, "[灵初]单独·精灵")
    out = {s["race_id"]: s["form"] for s in build_spirits(pets, SKILLS)}
    assert out == {6576: "同名第1形态", 6586: "同名第2形态", 6591: "同名第3形态", 1: ""}


def test_overrides_applied():
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", norSkillNo=107605, ultSkillNo=207605)}
    out = build_spirits(pets, SKILLS, {"207605": {"name": "自致血誓"}, "107605": {"desc": "改"}})
    k = out[0]["skills"]
    assert (k[0]["name"], k[0]["desc"], k[0]["overridden"]) == ("荆冠敕令", "改", True)
    assert (k[1]["name"], k[1]["desc"], k[1]["overridden"]) == ("自致血誓", "攻击&出手", True)


def test_missing_skills():
    pets = {"7605": pet(7605, "[灵初]万血之冠·薇斯佩拉", yuanLiSkillNo=706799)}
    assert missing_skills(build_spirits(pets, SKILLS)) == [
        {"race_id": 7605, "name": "[灵初]万血之冠·薇斯佩拉", "field": "yuanLiSkillNo", "skill_id": "706799"}]


def test_load_overrides(tmp_path):
    assert load_overrides(str(tmp_path / "无.json")) == {}
    p = tmp_path / "o.json"
    # Review Focus 3：记事本保存的 UTF-8 带 BOM
    p.write_bytes('{"207605": {"name": "自致血誓"}}'.encode("utf-8-sig"))
    assert load_overrides(str(p)) == {"207605": {"name": "自致血誓"}}
    p.write_text("{坏的", encoding="utf-8")
    with pytest.raises(ValueError, match="o.json"):
        load_overrides(str(p))
    p.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_overrides(str(p))
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_lingchu.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.lingchu'`

- [ ] **Step 3: 实现 `aoqi_client/lingchu.py`**

```python
"""灵初本体筛选、技能组装、描述清洗与手动名称修正。"""
import html
import json
import os
import re
from collections import defaultdict

LINGCHU_PREFIX = "[灵初]"
NOT_FOUND = "未找到"
SKILL_FIELDS = [
    ("norSkillNo", "普通技"),
    ("ultSkillNo", "超杀技"),
    ("ultSuperSkillNo", "超级超杀技"),
    ("heroSkillNo", "英雄技"),
    ("transformSkillNo", "元素技"),
    ("psychicsSkillNo", "通灵技"),
    ("yuanLiSkillNo", "元力技"),
    ("dragonJobSkillNo", "龙职技"),
    ("largeSkillNo", "大招"),
    ("legendSkillNo", "神运技"),
]


def _empty(v):
    return v is None or str(v).strip() in ("", "0")


def is_lingchu_main(pet):
    """[灵初] 前缀 + 图鉴可见 + 不是皮肤（groupRaceId 为空）。"""
    return (str(pet.get("orgName") or "").startswith(LINGCHU_PREFIX)
            and str(pet.get("canSeeinBook")) == "1"
            and _empty(pet.get("groupRaceId")))


def clean_desc(s):
    """<br> 转换行，去掉其余标签，再反转义 HTML 实体。"""
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(s), flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def split_name(name):
    base = name[len(LINGCHU_PREFIX):] if name.startswith(LINGCHU_PREFIX) else name
    if "·" in base:
        title, spirit = base.split("·", 1)
        return title, spirit
    return "", base


def load_overrides(path):
    """读取名称修正表 {技能ID: {name?, desc?}}；文件不存在时返回空表。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except ValueError as e:
        raise ValueError("名称修正表 %s 格式错误：%s" % (path, e))
    if not isinstance(data, dict):
        raise ValueError("名称修正表 %s 顶层必须是 JSON 对象" % path)
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def _skills_of(pet, skills, overrides):
    out = []
    for field, category in SKILL_FIELDS:
        value = pet.get(field)
        if _empty(value):
            continue
        sid = str(value).strip()
        found = skills.get(sid)
        item = {
            "category": category,
            "field": field,
            "skill_id": sid,
            "name": (found.get("name") or NOT_FOUND) if found else NOT_FOUND,
            "desc": clean_desc(found.get("desc")) if found else "",
            "overridden": False,
        }
        fix = overrides.get(sid)
        if fix:
            if "name" in fix:
                item["name"] = fix["name"]
            if "desc" in fix:
                item["desc"] = fix["desc"]
            item["overridden"] = True
        out.append(item)
    return out


def build_spirits(pets, skills, overrides=None):
    overrides = overrides or {}
    mains = [p for p in pets.values() if is_lingchu_main(p)]
    ids_by_name = defaultdict(list)
    for p in mains:
        ids_by_name[p["orgName"]].append(int(p["raceId"]))
    form_of = {}
    for ids in ids_by_name.values():
        if len(ids) > 1:
            for n, rid in enumerate(sorted(ids), 1):
                form_of[rid] = "同名第%d形态" % n

    spirits = []
    for p in sorted(mains, key=lambda x: -int(x["raceId"])):
        rid = int(p["raceId"])
        title, spirit = split_name(p["orgName"])
        spirits.append({
            "race_id": rid,
            "name": p["orgName"],
            "title": title,
            "spirit": spirit,
            "quality": p.get("quality") or "",
            "obtain": p.get("birthPlace") or "",
            "desc": clean_desc(p.get("desc")),
            "form": form_of.get(rid, ""),
            "skills": _skills_of(p, skills, overrides),
        })
    return spirits


def missing_skills(spirits):
    return [{"race_id": s["race_id"], "name": s["name"], "field": k["field"], "skill_id": k["skill_id"]}
            for s in spirits for k in s["skills"] if k["name"] == NOT_FOUND]
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_lingchu.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add aoqi_client/lingchu.py tests/client/test_lingchu.py
git commit -m "feat: 灵初本体筛选、技能组装与名称修正"
```

---

### Task 7: JSON 与 Excel 导出

**Files:**
- Create: `aoqi_client/export.py`, `tests/client/test_export.py`

**Interfaces:**
- Consumes: `build_spirits` 的输出结构
- Produces:
  - `SOURCE = "https://aoqi.100bt.com/play/"`
  - `write_json(path, spirits, version, warnings, now=None)`
  - `write_xlsx(path, spirits)`：两个 sheet，「精灵总览」和「技能表」

- [ ] **Step 1: 安装依赖，编写失败测试 `tests/client/test_export.py`**

```bash
pip install openpyxl
```

```python
import datetime
import json

from openpyxl import load_workbook

from aoqi_client.export import write_json, write_xlsx


def spirit(rid, name, skills, form=""):
    return {"race_id": rid, "name": name, "title": "甲", "spirit": "乙", "quality": "SSS",
            "obtain": "活动", "desc": "简介", "form": form, "skills": skills}


def skill(sid, name, overridden=False, desc="效果"):
    return {"category": "普通技", "field": "norSkillNo", "skill_id": sid, "name": name,
            "desc": desc, "overridden": overridden}


SPIRITS = [spirit(7605, "[灵初]万血之冠·薇斯佩拉", [skill("107605", "荆冠敕令"),
                                                  skill("207605", "自致血誓", True)]),
           spirit(6576, "[灵初]无尽天命·我自不休", [skill("106576", "x")], form="同名第1形态")]


def test_write_json(tmp_path):
    p = tmp_path / "lingchu.json"
    warnings = [{"race_id": 1, "name": "x", "field": "yuanLiSkillNo", "skill_id": "706799"}]
    write_json(str(p), SPIRITS, "20260930468207480", warnings, now=datetime.datetime(2026, 10, 1, 20, 0, 0))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["count"] == 2 and data["version"] == "20260930468207480"
    assert data["generated_at"] == "2026-10-01T20:00:00"
    assert data["warnings"] == warnings
    assert data["spirits"][0]["skills"][1]["name"] == "自致血誓"
    assert "薇斯佩拉" in p.read_text(encoding="utf-8")


def test_write_xlsx(tmp_path):
    p = tmp_path / "lingchu.xlsx"
    write_xlsx(str(p), SPIRITS)
    wb = load_workbook(str(p))
    assert wb.sheetnames == ["精灵总览", "技能表"]
    ov, sk = wb["精灵总览"], wb["技能表"]
    assert [c.value for c in ov[1]] == ["raceId", "名字", "称号", "精灵名", "品质", "形态", "获取方式", "技能数"]
    assert ov.max_row == 3 and ov["F3"].value == "同名第1形态" and ov["H2"].value == 2
    assert [c.value for c in sk[1]] == ["raceId", "名字", "序号", "分类", "技能ID", "技能名", "描述", "人工修正"]
    assert sk.max_row == 4
    assert sk["F3"].value == "自致血誓" and sk["H3"].value == "是" and sk["H2"].value in (None, "")
    assert ov.freeze_panes == "A2" and sk.freeze_panes == "A2"


def test_write_xlsx_strips_illegal_chars(tmp_path):
    p = tmp_path / "x.xlsx"
    write_xlsx(str(p), [spirit(1, "[灵初]坏\x07字", [skill("1", "技\x01", desc="a\x0bb")])])
    sk = load_workbook(str(p))["技能表"]
    assert sk["B2"].value == "[灵初]坏字" and sk["F2"].value == "技" and sk["G2"].value == "ab"
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_export.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'aoqi_client.export'`

- [ ] **Step 3: 实现 `aoqi_client/export.py`**

```python
"""把灵初精灵数据写成 JSON 与 Excel。"""
import datetime
import json

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

SOURCE = "https://aoqi.100bt.com/play/"


def write_json(path, spirits, version, warnings, now=None):
    now = now or datetime.datetime.now()
    data = {
        "source": SOURCE,
        "version": version,
        "generated_at": now.isoformat(timespec="seconds"),
        "count": len(spirits),
        "spirits": spirits,
        "warnings": warnings,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _safe(v):
    # Excel 不接受部分控制字符
    return ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v


def _fill_sheet(ws, header, rows, widths, wrap_col=None):
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([_safe(v) for v in row])
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if wrap_col:
        for (cell,) in ws.iter_rows(min_row=2, min_col=wrap_col, max_col=wrap_col):
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def write_xlsx(path, spirits):
    wb = Workbook()
    overview = wb.active
    overview.title = "精灵总览"
    _fill_sheet(
        overview,
        ["raceId", "名字", "称号", "精灵名", "品质", "形态", "获取方式", "技能数"],
        [[s["race_id"], s["name"], s["title"], s["spirit"], s["quality"], s["form"],
          s["obtain"], len(s["skills"])] for s in spirits],
        widths=[10, 30, 16, 14, 8, 14, 30, 8],
    )
    _fill_sheet(
        wb.create_sheet("技能表"),
        ["raceId", "名字", "序号", "分类", "技能ID", "技能名", "描述", "人工修正"],
        [[s["race_id"], s["name"], n, k["category"], k["skill_id"], k["name"], k["desc"],
          "是" if k["overridden"] else ""]
         for s in spirits for n, k in enumerate(s["skills"], 1)],
        widths=[10, 30, 6, 12, 10, 22, 100, 8],
        wrap_col=7,
    )
    wb.save(path)
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/client/test_export.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add aoqi_client/export.py tests/client/test_export.py
git commit -m "feat: JSON 与 Excel 导出"
```

---

### Task 8: 主流程、命令行与名称修正表

**Files:**
- Create: `client_main.py`, `overrides.json`, `tests/client/test_main.py`

**Interfaces:**
- Consumes: `fetch_all`、`Downloader`、`FetchError`、`ResourceError`（resources）；`SwfError`（swf）；`AbcError`（abc）；`AvmError`（avm）；`ExtractError`、`create_param_names`、`extract_pets`、`extract_skills`（extract）；`build_spirits`、`load_overrides`、`missing_skills`（lingchu）；`write_json`、`write_xlsx`（export）
- Produces:
  - `run(downloader, out_dir, overrides_path, log=print) -> int`：`downloader` 只需提供 `get_bytes(url, cache=True)`
  - `main(argv=None) -> int`

- [ ] **Step 1: 创建 `overrides.json`**

```json
{
  "207605": {"name": "自致血誓"}
}
```

- [ ] **Step 2: 编写失败测试 `tests/client/test_main.py`**

```python
import json
import os

import pytest

import client_main as app
from aoqi_client.resources import FetchError
from tests.client.build import binary_data, make_swf, symbol_class

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def read(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


START = b"<r><v>1</v><u><f n=\"battleconfig/battleconfig\" v=\"9\"/></u></r>"
MANIFEST = make_swf([binary_data(1, b'<version><f n="library/interfaces" v="2"/>'
                                    b'<f n="pet/petdictionarydata" v="3"/>'
                                    b'<f n="pet/petdictionarydataupdate" v="4"/></version>'),
                     symbol_class([(1, "DocClass_cls")])])


class FakeDownloader:
    def __init__(self, table):
        self.table = table

    def get_bytes(self, url, cache=True):
        for key, value in self.table.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise FetchError("没有 " + url)


@pytest.fixture(scope="module")
def table():
    upd = read("petdictionarydataupdate.swf")
    return {"start~": START, "versiondata~1.swf": MANIFEST,
            "library/interfaces~2": read("interfaces.swf"),
            "pet/petdictionarydata~3": upd,          # 基础表也用增量夹具代替
            "pet/petdictionarydataupdate~4": upd,
            "battleconfig/battleconfig~9": read("battleconfig.swf")}


def write_overrides(tmp_path):
    p = tmp_path / "overrides.json"
    p.write_text('{"207605": {"name": "自致血誓"}}', encoding="utf-8")
    return str(p)


def test_run_end_to_end(tmp_path, table):
    logs = []
    code = app.run(FakeDownloader(table), str(tmp_path / "out"), write_overrides(tmp_path), log=logs.append)
    assert code == 0
    data = json.loads((tmp_path / "out" / "lingchu.json").read_text(encoding="utf-8"))
    by_name = {s["name"]: s for s in data["spirits"]}
    assert "月下玫瑰·薇斯佩拉" not in by_name
    assert all(n.startswith("[灵初]") for n in by_name)
    w = by_name["[灵初]万血之冠·薇斯佩拉"]
    assert [(k["category"], k["name"]) for k in w["skills"]][:2] == [("普通技", "荆冠敕令"), ("超杀技", "自致血誓")]
    assert w["skills"][1]["overridden"] is True
    assert data["version"] == "1"
    assert (tmp_path / "out" / "lingchu.xlsx").exists()   # 输出目录不存在时自动创建
    assert any("完成" in line for line in logs)


def test_run_download_failure(tmp_path, table):
    t = dict(table)
    t["start~"] = FetchError("断网")
    logs = []
    assert app.run(FakeDownloader(t), str(tmp_path), "无.json", log=logs.append) == 1
    assert any("下载失败" in line for line in logs)


def test_run_corrupt_resource(tmp_path, table):
    # Review Focus 1：截断的资源给出可读报错
    t = dict(table)
    t["battleconfig/battleconfig~9"] = table["battleconfig/battleconfig~9"][:5000]
    logs = []
    assert app.run(FakeDownloader(t), str(tmp_path), "无.json", log=logs.append) == 1
    assert any("解析失败" in line for line in logs)


def test_run_bad_overrides(tmp_path, table):
    p = tmp_path / "o.json"
    p.write_text("{坏", encoding="utf-8")
    logs = []
    assert app.run(FakeDownloader(table), str(tmp_path / "out"), str(p), log=logs.append) == 1
    assert any("o.json" in line for line in logs)


def test_run_xlsx_locked_keeps_json(tmp_path, table, monkeypatch):
    # Review Focus 5
    def locked(*a, **k):
        raise PermissionError("被占用")
    monkeypatch.setattr(app, "write_xlsx", locked)
    logs = []
    assert app.run(FakeDownloader(table), str(tmp_path), "无.json", log=logs.append) == 1
    assert (tmp_path / "lingchu.json").exists()
    assert any("关闭" in line for line in logs)
```

- [ ] **Step 3: 运行测试，确认失败**

Run: `python -m pytest tests/client/test_main.py -v`
Expected: FAIL，报 `ModuleNotFoundError: No module named 'client_main'`

- [ ] **Step 4: 实现 `client_main.py`**

```python
"""解析奥奇传说客户端资源，导出 [灵初] 本体精灵的技能表（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.export import write_json, write_xlsx
from aoqi_client.extract import ExtractError, create_param_names, extract_pets, extract_skills
from aoqi_client.lingchu import build_spirits, load_overrides, missing_skills
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.swf import SwfError


def run(downloader, out_dir, overrides_path, log=print):
    try:
        res = fetch_all(downloader, log=log)
    except (FetchError, ResourceError) as e:
        log("资源下载失败：%s" % e)
        return 1

    try:
        names = create_param_names(res.files["interfaces"])
        pets = extract_pets(res.files["petdictionarydata"], names)
        pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        skills = extract_skills(res.files["battleconfig"])
        overrides = load_overrides(overrides_path)
    except (SwfError, AbcError, AvmError, ExtractError, ValueError) as e:
        log("解析失败：%s" % e)
        return 1
    log("图鉴记录 %d 条，技能 %d 个，名称修正 %d 条" % (len(pets), len(skills), len(overrides)))

    spirits = build_spirits(pets, skills, overrides)
    if not spirits:
        log("警告：没有筛选出任何 [灵初] 本体，资源结构可能已变化")
        return 1
    warnings = missing_skills(spirits)

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "lingchu.json")
    xlsx_path = os.path.join(out_dir, "lingchu.xlsx")
    write_json(json_path, spirits, res.version, warnings)
    code = 0
    try:
        write_xlsx(xlsx_path, spirits)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        code = 1

    forms = len({s["name"] for s in spirits if s["form"]})
    fixed = sum(1 for s in spirits for k in s["skills"] if k["overridden"])
    log("完成：%d 条 [灵初] 本体（%d 个名字，同名多形态 %d 组），人工修正 %d 处，未找到技能 %d 个" % (
        len(spirits), len({s["name"] for s in spirits}), forms, fixed, len(warnings)))
    for w in warnings:
        log("  未找到技能 %s（%s %s）" % (w["skill_id"], w["name"], w["field"]))
    log("输出：%s%s" % (json_path, "" if code else "，" + xlsx_path))
    return code


def main(argv=None):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="解析奥奇传说客户端资源，导出 [灵初] 精灵技能表")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    p.add_argument("--out", default="output", help="输出目录")
    p.add_argument("--cache", default="cache", help="缓存目录")
    p.add_argument("--overrides", default="overrides.json", help="手动名称修正表")
    a = p.parse_args(argv)
    return run(Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out, a.overrides)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: 运行全部测试，确认通过**

Run: `python -m pytest -v`
Expected: 全部 PASS（包括 Task 1–7 的测试）

- [ ] **Step 6: 提交**

```bash
git add client_main.py overrides.json tests/client/test_main.py
git commit -m "feat: 客户端解析主流程、命令行与名称修正表"
```

---

### Task 9: 真实资源运行验证

**Files:**
- 无代码改动（发现问题时回到对应 Task 修复，并补上测试）

- [ ] **Step 1: 真实运行**

Run: `python client_main.py`
Expected：
- 退出码 0；
- 汇总显示 176 条 [灵初] 本体、173 个名字、同名多形态 1 组、人工修正 1 处、未找到技能 2 个（2026-10-01 的数据）；
- 生成 `output/lingchu.json` 和 `output/lingchu.xlsx`。

- [ ] **Step 2: 抽查结果**

Run：
```bash
python -c "import json;d=json.load(open('output/lingchu.json',encoding='utf-8'));n={s['name']:s for s in d['spirits']};w=n['[灵初]万血之冠·薇斯佩拉'];print(d['count'],len(n));print([(k['category'],k['name']) for k in w['skills']]);print('[灵初]至元御寰·极' in n,'永夜君王·极' in n,'月下玫瑰·薇斯佩拉' in n);print([s['form'] for s in d['spirits'] if s['name']=='[灵初]无尽天命·我自不休'])"
```

Expected：
- `176 173`；
- 薇斯佩拉的技能为：普通技 荆冠敕令、超杀技 自致血誓、英雄技 王血不朽、神运技 薇斯佩拉天命技；
- `True False False`；
- 我自不休的 4 个形态标注齐全。

- [ ] **Step 3: 缓存二次运行**

Run: `python client_main.py`
Expected：除 `start.xml` 外全部命中缓存，几秒内完成，输出与第一次相同。

- [ ] **Step 4: 提交（若有修复）**

```bash
git status
```
