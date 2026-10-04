"""皮肤本体 raceId 与单位自身性别的合成数据回归测试。"""

from aoqi_sim.inputs import _assemble
from aoqi_sim.handlers.race_7534 import RACE_IDS as JI_RACES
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


def test_skin_of_ji_owner_enters_contract_inheritance_branch():
    src = {"dictionary": {
        "9001": {"raceId": 9001, "groupRaceId": 7535, "sex": 1},
        "7535": {"raceId": 7535, "groupRaceId": 0, "sex": 1},
        "7397": {"raceId": 7397, "legendSkillNo": 927397},
    }, "skills": {"927397": {"desc": "拥有[受伤降低·40%]；进入战斗时，获得[全伤提升·10]；变成巨龙"}}}
    owner = make_unit(1, 9, 0, race_id=9001)
    contract = make_unit(1, 10, 1, race_id=7397,
                         relation={"kind": "契约", "owner": owner["uid"]})

    unmodeled = _assemble(src, [owner, contract], (), ())

    assert owner["race_id"] not in JI_RACES
    assert owner["base_race_id"] in JI_RACES
    assert any("继承自契约精灵天命" in text and "变成巨龙" in text
               for text in unmodeled[owner["uid"]]["clauses"])
