# -*- coding: utf-8 -*-
"""AMF3 编解码（按 Adobe AMF3 规范实现，只依赖标准库）。

与仓库 `aoqi_client/amf3.py` 的差别：
1. 本文件按规范完整处理 U29 的 4 字节分支（第 4 字节贡献低 8 位，见 `u29`）；
2. 提供「保留原始结构的树」（`Node`）：解码时记录成员顺序、int/double 之分、
   字符串/对象/traits 引用用的是内联还是引用下标，因此 `encode_tree` 能逐字节重建
   抓包里的原始明文（主要用于离线验证）；
3. 提供普通 Python 对象的编码器 `encode`（dict 按插入顺序写成员，字符串与 traits
   按规范去重）。

规范依据（Adobe《Action Message Format -- AMF 3》）：U29 最多 4 字节，
1 字节放 7 位、2 字节 14 位、3 字节 21 位、4 字节 28 位（第 1~3 字节各 7 位、第 4 字节 8 位）。
"""
import struct


class AmfError(Exception):
    """AMF3 编解码错误。"""


# ------------------------------ U29 ------------------------------

def u29_read(b, i):
    """读一个 U29，返回 (值, 新偏移)。"""
    v = 0
    for _ in range(3):
        if i >= len(b):
            raise AmfError("U29 越界 @%d" % i)
        c = b[i]
        i += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i
    if i >= len(b):
        raise AmfError("U29 越界 @%d" % i)
    return (v << 8) | b[i], i + 1


def u29_write(v):
    """写一个 U29（正整数，0 <= v < 2^29）。"""
    if v < 0:
        raise AmfError("U29 不能为负：%d" % v)
    if v < 0x80:
        return bytes([v])
    if v < 0x4000:
        return bytes([0x80 | (v >> 7), v & 0x7F])
    if v < 0x200000:
        return bytes([0x80 | (v >> 14), 0x80 | ((v >> 7) & 0x7F), v & 0x7F])
    if v < (1 << 29):
        return bytes([0x80 | (v >> 22), 0x80 | ((v >> 15) & 0x7F),
                      0x80 | ((v >> 8) & 0x7F), v & 0xFF])
    raise AmfError("U29 超出 29 位：%d" % v)


def int_write(v):
    """AMF3 整数（0x04）：把有符号 32 位值折成 U29。"""
    v &= 0xFFFFFFFF
    if v >= 0x80000000:
        v -= 0x100000000
    if v < 0:
        v += 1 << 29
    if not (0 <= v < (1 << 29)):
        raise AmfError("整数超出 AMF3 范围：%d" % v)
    return b"\x04" + u29_write(v)


def int_read(v):
    """把 U29 还原成有符号整数（29 位补码）。"""
    return v - (1 << 29) if v & (1 << 28) else v


# ------------------------------ 树节点 ------------------------------

class Node(object):
    """AMF3 值的结构树节点，保留「怎么写的」信息，便于逐字节重建。

    kind 取值：
        null / undefined / bool / int / double / string / byteseq / xmldoc / date /
        array / object / strref / objref
    引用类节点（strref/objref）只有 index。
    """

    __slots__ = ("kind", "value", "assoc", "items", "class_name", "sealed", "dynamic",
                 "externalizable", "index", "trait_index", "key_names")

    def __init__(self, kind, value=None):
        self.kind = kind
        self.value = value
        self.assoc = []
        self.items = []
        self.class_name = None      # (是否内联, 字符串或引用下标)
        self.sealed = []            # [(名字是否内联, 名字或下标)]
        self.dynamic = False
        self.externalizable = False
        self.index = None
        self.trait_index = None
        self.key_names = []

    def to_python(self):
        """转成普通 Python 值（对象 → dict，数组 → {_assoc, _list}）。"""
        if self.kind in ("null", "undefined"):
            return None
        if self.kind in ("bool", "int", "double", "string", "byteseq", "xmldoc", "date"):
            return self.value
        if self.kind == "strref":
            return self.value
        if self.kind == "objref":
            return None
        if self.kind == "array":
            if self.assoc:
                return {"_assoc": dict((k[1], v.to_python()) for k, v in self.assoc),
                        "_list": [v.to_python() for v in self.items]}
            return [v.to_python() for v in self.items]
        if self.kind in ("object", "object_traitref"):
            names = self.key_names or [k[1] for k, _v in self.items]
            return dict((names[i], v.to_python()) for i, (_k, v) in enumerate(self.items))
        raise AmfError("未知节点类型 %r" % (self.kind,))

    def __repr__(self):
        return "<Node %s %r>" % (self.kind, self.value)


# ------------------------------ 解码 ------------------------------

class Reader(object):
    """AMF3 解码器：产出 Node 树，同时维护三张引用表。"""

    def __init__(self, data, pos=0):
        self.b = data
        self.i = pos
        self.strs = []
        self.objs = []
        self.traits = []

    def byte(self):
        if self.i >= len(self.b):
            raise AmfError("数据在偏移 %d 处意外结束" % self.i)
        v = self.b[self.i]
        self.i += 1
        return v

    def take(self, n):
        if self.i + n > len(self.b):
            raise AmfError("数据在偏移 %d 处意外结束（还差 %d 字节）" % (self.i, n - (len(self.b) - self.i)))
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u29(self):
        v, self.i = u29_read(self.b, self.i)
        return v

    def _string_slot(self, add=True):
        """读一个 U29S；内联返回 ("inline", str)，引用返回 ("ref", 下标)。

        `add=True` 时进字符串引用表。实测 Flash 只把「字符串值 / 动态成员名 / 数组关联键」
        放进表里，**类名与 traits 密封成员名不进**（见报告 T2 节：真实 126_1 帧里
        引用下标 2 指向 "sq"，只有按此规则才对得上）。
        """
        r = self.u29()
        if not r & 1:
            return ("ref", r >> 1)
        n = r >> 1
        s = self.take(n).decode("utf-8", "replace")
        if add:
            self.strs.append(s)
        return ("inline", s)

    def _string_value(self, pos):
        r = self.u29()
        if not r & 1:
            idx = r >> 1
            if idx >= len(self.strs):
                raise AmfError("字符串引用越界 %d @%d" % (idx, pos))
            node = Node("strref")
            node.index = idx
            node.value = self.strs[idx]
            return node
        n = r >> 1
        s = self.take(n).decode("utf-8", "replace")
        node = Node("string", s)
        self.strs.append(s)
        return node

    def value(self):
        pos = self.i
        m = self.byte()
        if m == 0x00:
            return Node("undefined")
        if m == 0x01:
            return Node("null")
        if m == 0x02:
            return Node("bool", False)
        if m == 0x03:
            return Node("bool", True)
        if m == 0x04:
            node = Node("int")
            node.value = int_read(self.u29())
            return node
        if m == 0x05:
            return Node("double", struct.unpack(">d", self.take(8))[0])
        if m == 0x06:
            return self._string_value(pos)
        if m == 0x07:
            # XMLDocument：U29（bit0 内联） + UTF-8 字节
            r = self.u29()
            if not r & 1:
                idx = r >> 1
                if idx >= len(self.objs):
                    raise AmfError("XMLDocument 引用越界 %d @%d" % (idx, pos))
                node = Node("objref", 0x07)
                node.index = idx
                return node
            n = r >> 1
            node = Node("xmldoc", self.take(n).decode("utf-8", "replace"))
            self.objs.append(node.value)
            return node
        if m == 0x08:
            r = self.u29()
            if not r & 1:
                idx = r >> 1
                if idx >= len(self.objs):
                    raise AmfError("Date 引用越界 %d @%d" % (idx, pos))
                node = Node("objref", 0x08)
                node.index = idx
                return node
            node = Node("date", struct.unpack(">d", self.take(8))[0])
            self.objs.append(node.value)
            return node
        if m == 0x09:
            return self.array(pos)
        if m == 0x0A:
            return self.obj(pos)
        if m == 0x0B:
            # XML：U29（bit0 内联） + UTF-8 字节
            r = self.u29()
            if not r & 1:
                idx = r >> 1
                if idx >= len(self.objs):
                    raise AmfError("XML 引用越界 %d @%d" % (idx, pos))
                node = Node("objref", 0x0B)
                node.index = idx
                return node
            n = r >> 1
            node = Node("xmldoc", self.take(n).decode("utf-8", "replace"))
            self.objs.append(node.value)
            return node
        if m == 0x0C:
            r = self.u29()
            if not r & 1:
                idx = r >> 1
                if idx >= len(self.objs):
                    raise AmfError("ByteArray 引用越界 %d @%d" % (idx, pos))
                node = Node("objref", 0x0C)
                node.index = idx
                return node
            n = r >> 1
            node = Node("byteseq", self.take(n))
            self.objs.append(node.value)
            return node
        if m in (0x0D, 0x0E, 0x0F, 0x10):
            raise AmfError("暂不支持 Vector 类型（标记 0x%02x）@%d" % (m, pos))
        if m == 0x11:
            raise AmfError("暂不支持 Dictionary 类型（标记 0x11）@%d" % pos)
        raise AmfError("未知 AMF3 类型标记 0x%02x @%d" % (m, pos))

    def array(self, pos):
        r = self.u29()
        if not r & 1:
            idx = r >> 1
            if idx >= len(self.objs):
                raise AmfError("数组引用越界 %d @%d" % (idx, pos))
            node = Node("objref", 0x09)
            node.index = idx
            return node
        node = Node("array")
        node.index = len(self.objs)
        self.objs.append(None)      # 占位，支持自引用
        count = r >> 1
        while True:
            k = self.u29()
            if k == 1:              # 空字符串 → 关联部分结束
                break
            if not k & 1:
                idx2 = k >> 1
                if idx2 >= len(self.strs):
                    raise AmfError("关联键引用越界 %d @%d" % (idx2, self.i))
                node.assoc.append((("ref", idx2), self.value()))
                node.key_names.append(self.strs[idx2])
                continue
            n = k >> 1
            key = self.take(n).decode("utf-8", "replace")
            self.strs.append(key)
            node.assoc.append((("inline", key), self.value()))
            node.key_names.append(key)
        for _ in range(count):
            node.items.append(self.value())
        self.objs[node.index] = node
        return node

    def obj(self, pos):
        r = self.u29()
        if not r & 1:
            idx = r >> 1
            if idx >= len(self.objs):
                raise AmfError("对象引用越界 %d @%d" % (idx, pos))
            node = Node("objref", 0x0A)
            node.index = idx
            return node
        node = Node("object")
        node.index = len(self.objs)
        self.objs.append(None)
        node.dynamic = bool(r & 8)
        node.externalizable = bool(r & 4)
        sealed_count = r >> 4
        sealed_names = []
        if r & 2:
            node.class_name = self._string_slot(add=False)
            for _ in range(sealed_count):
                node.sealed.append(self._string_slot(add=False))
            self.traits.append((node.class_name, tuple(node.sealed), node.dynamic, node.externalizable))
            sealed_names = node.sealed
        else:
            tidx = r >> 2
            if tidx >= len(self.traits):
                raise AmfError("traits 引用越界 %d @%d" % (tidx, pos))
            node.class_name, node.sealed, node.dynamic, node.externalizable = self.traits[tidx]
            node.kind = "object_traitref"
            node.trait_index = tidx
            sealed_names = node.sealed
        if node.externalizable:
            raise AmfError("暂不支持 externalizable 对象 @%d" % pos)
        for _ in range(len(sealed_names)):
            slot = sealed_names[_]
            node.key_names.append(slot[1] if slot[0] == "inline" else self.strs[slot[1]])
            node.items.append((slot, self.value()))
        if node.dynamic:
            while True:
                r2 = self.u29()
                if r2 == 1:
                    break
                if r2 & 1:
                    n2 = r2 >> 1
                    key = self.take(n2).decode("utf-8", "replace")
                    self.strs.append(key)
                    slot = ("inline", key)
                else:
                    idx2 = r2 >> 1
                    if idx2 >= len(self.strs):
                        raise AmfError("动态成员名引用越界 %d @%d" % (idx2, self.i))
                    slot = ("ref", idx2)
                node.key_names.append(slot[1] if slot[0] == "inline" else self.strs[slot[1]])
                node.items.append((slot, self.value()))
        self.objs[node.index] = node
        return node

    def decode(self):
        return self.value()


# ------------------------------ 树编码 ------------------------------

def _emit_string_slot(slot, strs, add=True):
    """写一个 U29S（内联字符串或引用）；`add=True` 时把内联字符串记进字符串表。"""
    flag, val = slot
    if flag == "ref":
        return u29_write(val << 1)
    if add:
        strs.append(val)
    raw = val.encode("utf-8")
    return u29_write((len(raw) << 1) | 1) + raw


def encode_tree(node):
    """把 Node 树重新编码成 AMF3 字节（按记录的内联/引用方式）。"""
    strs = []
    objs = []
    out = bytearray()

    def emit(n):
        if n.kind == "undefined":
            out.append(0x00)
        elif n.kind == "null":
            out.append(0x01)
        elif n.kind == "bool":
            out.append(0x03 if n.value else 0x02)
        elif n.kind == "int":
            out.extend(int_write(n.value))
        elif n.kind == "double":
            out.append(0x05)
            out.extend(struct.pack(">d", n.value))
        elif n.kind == "string":
            out.append(0x06)
            out.extend(_emit_string_slot(("inline", n.value), strs))
        elif n.kind == "strref":
            out.append(0x06)
            out.extend(u29_write(n.index << 1))
        elif n.kind == "xmldoc":
            out.append(0x0B)
            raw = n.value.encode("utf-8")
            out.extend(u29_write((len(raw) << 1) | 1))
            out.extend(raw)
            objs.append(n.value)
        elif n.kind == "date":
            out.append(0x08)
            out.extend(u29_write(1))
            out.extend(struct.pack(">d", n.value))
            objs.append(n.value)
        elif n.kind == "byteseq":
            out.append(0x0C)
            out.extend(u29_write((len(n.value) << 1) | 1))
            out.extend(n.value)
            objs.append(n.value)
        elif n.kind == "array":
            objs.append(n)
            out.append(0x09)
            out.extend(u29_write((len(n.items) << 1) | 1))
            for slot, val in n.assoc:
                out.extend(_emit_string_slot(slot, strs))
                emit(val)
            out.extend(u29_write(1))
            for val in n.items:
                emit(val)
        elif n.kind == "objref":
            out.append(n.value)
            out.extend(u29_write(n.index << 1))
        elif n.kind == "object":
            objs.append(n)
            out.append(0x0A)
            head = 1 | (2 if n.class_name is not None else 0) | (8 if n.dynamic else 0)
            head |= len(n.sealed) << 4
            if n.class_name is None:
                raise AmfError("traits 引用对象必须用 object_traitref 表示")
            out.extend(u29_write(head))
            out.extend(_emit_string_slot(n.class_name, strs, add=False))
            for slot in n.sealed:
                out.extend(_emit_string_slot(slot, strs, add=False))
            for _, val in n.items[:len(n.sealed)]:
                emit(val)
            if n.dynamic:
                for slot, val in n.items[len(n.sealed):]:
                    out.extend(_emit_string_slot(slot, strs))
                    emit(val)
                out.extend(u29_write(1))
        elif n.kind == "object_traitref":
            objs.append(n)
            out.append(0x0A)
            # traits 引用：bit0=1、bit1=0，traits 下标 <<2
            out.extend(u29_write((n.trait_index << 2) | 1))
            for _, val in n.items[:len(n.sealed)]:
                emit(val)
            if n.dynamic:
                for slot, val in n.items[len(n.sealed):]:
                    out.extend(_emit_string_slot(slot, strs))
                    emit(val)
                out.extend(u29_write(1))
        else:
            raise AmfError("未知节点类型 %r" % (n.kind,))

    emit(node)
    return bytes(out)



# ------------------------------ 普通对象编码 ------------------------------

def encode(obj):
    """把普通 Python 值编码成 AMF3（成员顺序 = dict 插入顺序，字符串与 traits 去重）。"""
    state = {"strs": {}, "traits": {}, "objs": []}
    out = bytearray()

    def write_string_slot(s):
        idx = state["strs"].get(s)
        if idx is not None:
            out.extend(u29_write(idx << 1))
            return
        state["strs"][s] = len(state["strs"])
        raw = s.encode("utf-8")
        out.extend(u29_write((len(raw) << 1) | 1))
        out.extend(raw)

    def emit(v):
        if v is None:
            out.append(0x01)
            return
        if v is True or v is False:
            out.append(0x03 if v else 0x02)
            return
        if isinstance(v, int):
            out.extend(int_write(v))
            return
        if isinstance(v, float):
            out.append(0x05)
            out.extend(struct.pack(">d", v))
            return
        if isinstance(v, str):
            out.append(0x06)
            write_string_slot(v)
            return
        if isinstance(v, (bytes, bytearray)):
            out.append(0x0C)
            out.extend(u29_write((len(v) << 1) | 1))
            out.extend(v)
            state["objs"].append(("bytes", v))
            return
        if isinstance(v, (list, tuple)):
            out.append(0x09)
            out.extend(u29_write((len(v) << 1) | 1))
            out.extend(u29_write(1))
            state["objs"].append(("array", v))
            for item in v:
                emit(item)
            return
        if isinstance(v, dict):
            # 匿名动态对象的 traits 只由「类名 + 密封成员名 + dynamic」决定，
            # 动态成员名不参与 traits 定义（Flash 里这类对象共用一个 traits）
            key = ("object", "", (), True)
            if key in state["traits"]:
                # traits 引用：仍然是动态对象，成员照写
                out.append(0x0A)
                out.extend(u29_write((state["traits"][key] << 2) | 1))
                for k, val in v.items():
                    write_string_slot(k)
                    emit(val)
                out.extend(u29_write(1))
                state["objs"].append(("object", v))
                return
            state["traits"][key] = len(state["traits"])
            out.append(0x0A)
            out.extend(u29_write(1 | 2 | 8))     # 内联对象 + 内联 traits + dynamic
            out.extend(u29_write(1))             # 空类名（不进字符串表）
            for k, val in v.items():             # 动态成员按「名字、值」交替写
                write_string_slot(k)
                emit(val)
            out.extend(u29_write(1))             # 动态成员结束
            state["objs"].append(("object", v))
            return
        raise AmfError("不支持编码的 Python 类型 %r" % (type(v),))

    emit(obj)
    return bytes(out)


# ------------------------------ 对外接口 ------------------------------

def decode(data, pos=0):
    """解码一个 AMF3 值，返回 (Node 树, 结束偏移)。"""
    r = Reader(data, pos)
    return r.decode(), r.i


def loads(data, pos=0):
    """解码一个 AMF3 值，返回 (普通 Python 值, 结束偏移)。"""
    node, end = decode(data, pos)
    return node.to_python(), end


def decode_tree(data, pos=0):
    """解码成节点树（保留 st/ref 信息）。"""
    return decode(data, pos)


def dumps(obj):
    """编码一个普通 Python 值。"""
    return encode(obj)
