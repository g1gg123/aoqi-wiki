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
