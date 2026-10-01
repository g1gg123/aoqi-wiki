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
