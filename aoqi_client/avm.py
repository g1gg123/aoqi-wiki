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
    try:
        return _run(abc, abc.bodies[method_index])
    except IndexError as e:
        raise AvmError("常量池下标越界：%s" % e)


def _run(abc, code):
    props, st = {}, []
    for pos, op, args in disassemble(code):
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
