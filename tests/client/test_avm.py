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


def test_constant_pool_index_out_of_range():
    # 审查 Important #1：常量池下标越界给出 AvmError
    with pytest.raises(AvmError):
        run(("pushstring", 99), ("returnvoid",))
    with pytest.raises(AvmError):
        run(("pushint", 5), ("returnvoid",))
