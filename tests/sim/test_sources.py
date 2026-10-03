"""书灵（被吞噬的伙伴精灵）的识别：布阵 cepi 与背包 acps/cppl（合成数据，字段取自真实样本）。"""
from aoqi_sim.sources import _companion_from_formation, _companion_from_roster


def test_formation_cepi_points_to_book_spirit():
    pets = {3: {"id": 3, "r": 6765, "cepi": 4}, 4: {"id": 4, "r": 7389}}
    assert _companion_from_formation(pets[3], pets) == 7389
    assert _companion_from_formation(pets[4], pets) is None
    assert _companion_from_formation({"id": 5, "cepi": 9}, pets) is None


def test_roster_cppl_matches_acps_by_id():
    raw = {"acps": [{"r": 6761, "id": 1925, "fr": 6761}, {"r": 7346, "id": 2153, "fr": 7346}],
           "cppl": {"id": 2153, "zdl": 29500}}
    assert _companion_from_roster(raw) == 7346
    assert _companion_from_roster({"acps": raw["acps"]}) is None
    assert _companion_from_roster({"cppl": {"id": 1}, "acps": []}) is None
    assert _companion_from_roster({}) is None
