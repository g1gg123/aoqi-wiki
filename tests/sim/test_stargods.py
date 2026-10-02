"""星神编码 → 星神插件 ID 的单元测试（全部为合成数据）。"""
from aoqi_sim.stargods import parse_stargods, stargod_plugin_ids

CFG = {66: {"name": "气贯星河", "levels": {}}, 69: {"name": "天煞孤星", "levels": {}},
       80: {"name": "万变红星", "levels": {}}}
PLUGINS = {"星神:气贯星河"}


def test_parse_stargods_reads_first_number_of_each_slot():
    assert parse_stargods("71:8:71#66:8:66#70:8:70") == [71, 66, 70]


def test_parse_stargods_takes_selected_star_in_variable_slot():
    # 槽位类型 80 是万变红星格：第一个数就是该格选定的星神，不是槽位类型
    assert parse_stargods("89:8:80") == [89]
    assert parse_stargods("89:8:79") == [89]


def test_parse_stargods_dedupes_in_order():
    assert parse_stargods("69:8:69#66:8:66#69:8:80") == [69, 66]


def test_parse_stargods_skips_none_empty_and_bad_slots():
    assert parse_stargods(None) == [] and parse_stargods("") == []
    assert parse_stargods("坏槽") == []
    assert parse_stargods("66:8:66#坏槽#70:8#66:8:66:8#:8:8") == [66]


def test_stargod_plugin_ids_splits_modeled_and_unmodeled():
    ids, missing = stargod_plugin_ids("66:8:66#69:8:69", CFG, PLUGINS)
    assert ids == ["星神:气贯星河"] and missing == ["天煞孤星"]


def test_stargod_plugin_ids_unknown_number():
    # 配置里查不到编号时只记名，不能静默丢弃
    assert stargod_plugin_ids("999:8:999", CFG, set()) == ([], ["星神#999"])
    assert stargod_plugin_ids("66:8:66", {66: {"levels": {}}}, PLUGINS) == ([], ["星神#66"])


def test_stargod_plugin_ids_accepts_str_keys():
    cfg = {"66": {"name": "气贯星河", "levels": {}}}
    assert stargod_plugin_ids("66:8:66", cfg, PLUGINS) == (["星神:气贯星河"], [])


def test_stargod_plugin_ids_without_code():
    assert stargod_plugin_ids(None, CFG, PLUGINS) == ([], [])
    assert stargod_plugin_ids("", CFG, PLUGINS) == ([], [])
    assert stargod_plugin_ids("坏槽", {}, PLUGINS) == ([], [])
