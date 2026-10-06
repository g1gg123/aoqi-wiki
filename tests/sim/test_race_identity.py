"""皮肤本体 raceId 与单位自身性别的合成数据回归测试。"""

from aoqi_sim.inputs import _assemble
from tests.sim.simbuild import make_unit


def test_assemble_uses_root_race_and_skin_sex():
    src = {"dictionary": {
        "6986": {"raceId": 6986, "groupRaceId": 6984, "sex": 0},
        "6984": {"raceId": 6984, "groupRaceId": 0, "sex": 1},
    }}
    unit = make_unit(0, 1, 0, race_id=6986)

    _assemble(src, [unit], (), ())

    assert unit["base_race_id"] == 6984
    assert unit["sex"] == "女"
