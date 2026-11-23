# -*- coding: utf-8 -*-
"""灵初 E2E 测试的会话级夹具：离线官方资源、插件库、灵初表与真实装配/对局入口。

资源只来自本地缓存（`offline_fetch`），不联网、不启动游戏客户端、不抓包。
"""
import pytest

from aoqi_client import resources as client_resources
from aoqi_sim import sources
from aoqi_sim.handlers import load_handlers
from aoqi_sim.plugins import load_dir

from tests.e2e_lingchu import helpers


@pytest.fixture(scope="session")
def offline_res():
    """离线读取官方资源（start.xml 覆盖 + 版本清单都在缓存里）。"""
    try:
        return client_resources.offline_fetch(helpers.CACHE_DIR, log=lambda *args: None)
    except Exception as exc:                                  # noqa: BLE001 - 记为失败而非错误
        pytest.fail("离线官方资源读取失败：%s: %s" % (type(exc).__name__, exc), pytrace=False)


@pytest.fixture(scope="session")
def src(offline_res):
    """官方资源解析结果（图鉴、技能原文、词条表、龙尊表、属性克制表…）。"""
    try:
        return sources.load_sources(offline_res.files)
    except Exception as exc:                                  # noqa: BLE001
        pytest.fail("官方资源解析失败：%s: %s" % (type(exc).__name__, exc), pytrace=False)


@pytest.fixture(scope="session")
def plugins():
    """插件目录（词条、精灵专属插件、英雄技插件…）。"""
    try:
        return load_dir(helpers.PLUGINS_DIR)
    except Exception as exc:                                  # noqa: BLE001
        pytest.fail("插件目录读取失败：%s: %s" % (type(exc).__name__, exc), pytrace=False)


@pytest.fixture(scope="session")
def entry_ids(plugins):
    """词条 / 养成插件 ID（与 `battle_sim_main._assembly` 同一口径）。"""
    return helpers.entry_ids_of(plugins)


@pytest.fixture(scope="session")
def handler_races():
    """有专属处理器的 raceId 集合。"""
    return set(load_handlers())


@pytest.fixture(scope="session")
def lingchu_catalog():
    """`output/lingchu.json` 快照。"""
    try:
        return helpers.load_lingchu()
    except Exception as exc:                                  # noqa: BLE001
        pytest.fail("灵初表读取失败：%s: %s" % (type(exc).__name__, exc), pytrace=False)


@pytest.fixture(scope="session")
def lingchu_races(lingchu_catalog):
    """{raceId: 灵初条目}。"""
    return helpers.lingchu_race_map(lingchu_catalog)


@pytest.fixture(scope="session")
def restraint(src):
    """官方属性克制表（`scene.restraint`）。"""
    return src.get("restraint")


@pytest.fixture(scope="session")
def make_unit(src, entry_ids, handler_races):
    """`build_lingchu_unit` 的夹具包装：`make_unit(6686, slot=0, errors=errors)`。

    helper 的 strict 默认 True：构造问题（原文缺失 / 装配异常 / 通灵技备注）直接以
    AssertionError 失败；需要显式检查 errors 的测试传 strict=False 并自己断言 errors。
    其余关键字参数（slot / uid / element / panel_extra / errors / strict …）原样透传。
    """
    def factory(race_id, **kwargs):
        return helpers.build_lingchu_unit(src, entry_ids, handler_races, race_id, **kwargs)
    return factory


@pytest.fixture(scope="session")
def end_turn():
    """`helpers.end_turn`：结算一方完整回合（完整回合结束钩子与完整回合计时）。"""
    return helpers.end_turn


@pytest.fixture(scope="session")
def end_round():
    """`helpers.end_round`：结算一个大回合（大回合结束钩子与「大回合」计时）。"""
    return helpers.end_round


@pytest.fixture(scope="session")
def play_round():
    """`helpers.play_round`：按引擎自身的回合队列完整跑一个大回合。"""
    return helpers.play_round


@pytest.fixture(scope="session")
def make_dummy():
    """`build_dummy_unit` 的夹具包装。"""
    def factory(**kwargs):
        return helpers.build_dummy_unit(**kwargs)
    return factory


@pytest.fixture(scope="session")
def make_battle(restraint):
    """构造战斗输入；默认带上官方属性克制表（`restraint=None` 可关掉）。"""
    def factory(units, heroes=None, restraint_table=True, **scene):
        table = restraint if restraint_table else None
        return helpers.build_battle(units, heroes=heroes, restraint=table, **scene)
    return factory


@pytest.fixture(scope="session")
def play(plugins):
    """跑完整一场对局（含不变量断言）。"""
    def factory(battle, invariants=True):
        return helpers.run_battle(battle, plugins, invariants=invariants)
    return factory


@pytest.fixture(scope="session")
def open_battle(plugins):
    """只跑到开战（`Engine.begin()`），供逐次出手 / 分大回合定点验证。"""
    def factory(battle):
        return helpers.start_battle(battle, plugins)
    return factory