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
