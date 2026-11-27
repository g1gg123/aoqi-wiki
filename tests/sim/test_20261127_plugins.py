# -*- coding: utf-8 -*-
"""Phase 3 batch2（2026-11-27）：新增/重写插件的装配回归锁。

对应规格 4.4.1：三份词条插件（倒悬之诗 / 果宝七星剑 / 光影轮回之门）与四份精灵插件
（7700 修诺 / 7712 兰德斯 / 7704 兰德斯 / 7720 倒吊人）必须
① 通过 `load_dir` 的结构校验；② status 一律「待验证」；
③ 在本体与其皮肤上只挂 1 份、不产生「新旧双发」的重复子句、没有未建模子句与词条。
"""
import json
from pathlib import Path

import pytest

from aoqi_sim.assemble import assemble_unit
from aoqi_sim.plugins import load_dir

ROOT = Path(__file__).resolve().parents[2]
PLUGINS = ROOT / "plugins"
LINGCHU = ROOT / "output" / "lingchu.json"

# 本批新建/重写/更新的 7 个插件（路径 → 插件 ID）
NEW_PLUGINS = {
    "plugins/entries/倒悬之诗.json": "词条:倒悬之诗",
    "plugins/entries/果宝七星剑.json": "词条:果宝七星剑",
    "plugins/entries/光影轮回之门.json": "词条:光影轮回之门",
    "plugins/spirits/SSS/7700-修诺.json": "精灵:7700:双曜神临",
    "plugins/spirits/SS/7712-兰德斯.json": "精灵:7712:怒海神临",
    "plugins/spirits/S/7704-兰德斯.json": "精灵:7704:怒海君临",
    "plugins/spirits/A/7720-倒吊人.json": "精灵:7720:倒吊人",
}

# 本体 → 皮肤（规格 4.4.1：皮肤按 base_race_id 归到本体后仍只挂 1 份插件）
BASE_OF = {7700: 7700, 7701: 7700, 7704: 7704, 7706: 7704,
           7712: 7712, 7714: 7712, 7716: 7712, 7718: 7712, 7720: 7720}
SPIRIT_PLUGIN = {7700: "精灵:7700:双曜神临", 7704: "精灵:7704:怒海君临",
                 7712: "精灵:7712:怒海神临", 7720: "精灵:7720:倒吊人"}


@pytest.fixture(scope="module")
def plugin_dirs():
    return (load_dir(str(PLUGINS / "entries")), load_dir(str(PLUGINS / "spirits")))


@pytest.fixture(scope="module")
def entry_ids(plugin_dirs):
    """与 `battle_sim_main._assembly` 同一口径（词条 + 养成插件都在 plugins/ 下）。"""
    all_plugins = load_dir(str(PLUGINS))
    return {key for key in all_plugins if key.startswith(("词条:", "星神:", "星灵:", "元魂:"))}


@pytest.fixture(scope="module")
def handler_races():
    from aoqi_sim.handlers import load_handlers
    return set(load_handlers())


@pytest.fixture(scope="module")
def legends():
    """20261127 快照里四只本体的神运技原文（缺快照文件时整组跳过）。"""
    if not LINGCHU.exists():
        pytest.skip("没有 output/lingchu.json（数据文件不入库）")
    data = json.loads(LINGCHU.read_text(encoding="utf-8-sig"))
    out = {}
    for spirit in data["spirits"]:
        race = int(spirit["race_id"])
        if race in SPIRIT_PLUGIN:
            out[race] = {item["category"]: item["desc"] for item in spirit["skills"]
                         if isinstance(item, dict)}
    assert set(out) == set(SPIRIT_PLUGIN), sorted(out)
    return out


# ---- 1. 结构校验与状态 ----

def test_plugin_directories_validate(plugin_dirs):
    entries, spirits = plugin_dirs
    assert len(entries) > 100, len(entries)
    assert len(spirits) > 50, len(spirits)
    for plugin_id in ("词条:倒悬之诗", "词条:果宝七星剑", "词条:光影轮回之门"):
        assert plugin_id in entries, plugin_id
    for plugin_id in SPIRIT_PLUGIN.values():
        assert plugin_id in spirits, plugin_id


EXPECTED_STATUS = {
    "plugins/entries/倒悬之诗.json": "实战验证",
    "plugins/entries/果宝七星剑.json": "实战验证",
    "plugins/entries/光影轮回之门.json": "实战验证",
    "plugins/spirits/SSS/7700-修诺.json": "实战验证",
    "plugins/spirits/SS/7712-兰德斯.json": "实战验证",
    "plugins/spirits/S/7704-兰德斯.json": "实战验证",
    "plugins/spirits/A/7720-倒吊人.json": "实战验证",
}


@pytest.mark.parametrize("path,plugin_id", sorted(NEW_PLUGINS.items()))
def test_new_plugin_status_and_schema(path, plugin_id):
    data = json.loads((ROOT / path).read_text(encoding="utf-8-sig"))
    assert data["id"] == plugin_id
    assert data["name"] and data["status"] == EXPECTED_STATUS[path]
    assert data["triggers"], path
    assert data["source"].get("kind") in ("官方词条", "技能子句"), data["source"]
    if "/entries/" in path:
        # 三份词条都是「获得时才生效」的动态状态
        assert data.get("activate_on_gain") is True, path
    else:
        # 精灵插件必须逐字登记原文，否则 assemble 会再自动翻译一份同效果子句
        assert data["register"], path
        for row in data["register"]:
            assert row["text"] and row["races"]


# ---- 2. 装配：只挂 1 份、无重复子句、无未建模 ----

def _unit(race, base):
    return {"uid": "0:%d" % race, "race_id": race, "base_race_id": base,
            "skills": {"normal": {"id": 100, "multiplier": 1.0},
                       "ultimate": {"id": 200, "multiplier": 2.0}},
            "plugins": [], "handlers": [], "tags": []}


@pytest.mark.parametrize("race", sorted(BASE_OF))
def test_spirit_plugin_attaches_exactly_once(race, legends, entry_ids, handler_races):
    base = BASE_OF[race]
    unit = _unit(race, base)
    unmodeled = assemble_unit(unit, legends[base].get("神运技"), entry_ids, handler_races)
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert ids.count(SPIRIT_PLUGIN[base]) == 1, (race, ids)
    # 自动翻译的「子句」插件不再出现：说明 register 已经逐字命中，不会新旧双发
    # （7720 例外：它的超杀与开战子句本来就由 clauses.py 翻译，registered 的只有衰减括号）
    allowed = {"子句:7720:legend:3"} if base == 7720 else set()
    duplicated = [item for item in ids if item.startswith("子句:%d:" % base) and item not in allowed]
    assert duplicated == [], (race, duplicated)
    assert unmodeled["clauses"] == [], (race, unmodeled["clauses"])
    assert unmodeled["entries"] == [], (race, unmodeled["entries"])


def test_7720_ultimate_clause_still_translated_but_decay_is_registered(
        legends, entry_ids, handler_races):
    """7720 只登记衰减括号：超杀与开战子句照旧自动翻译，天命第 2 条的 remainder 不再进未建模。"""
    unit = _unit(7720, 7720)
    # 真实超杀子句（clauses.py 的输入），用来验证「子句照旧翻译」这一半没有被 register 吃掉
    unit["skills"]["ultimate"]["clauses"] = [
        "出手后，若自身拥有[竞技专精]状态，则令自身获得[集中·全体]（持续1个大回合）、"
        "[倒悬之诗]（持续6个敌阵完整回合）"]
    unmodeled = assemble_unit(unit, legends[7720]["神运技"], entry_ids, handler_races)
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert "子句:7720:ultimate:1" in ids, ids          # 倒悬之诗状态照旧由子句翻译发放
    assert "子句:7720:legend:3" in ids, ids            # 开战（竞技专精门控）照旧翻译
    assert "词条:受伤降低" in [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert [item for item in ids if item.startswith("子句:7720:legend:2")] == [], ids
    assert unmodeled == {"clauses": [], "entries": []}, unmodeled


def test_7700_registers_both_snapshots():
    """7700 同时登记 20261127 与 20261120 两版原文：旧资源缓存下也不会自动翻译第二份。"""
    data = json.loads((ROOT / "plugins/spirits/SSS/7700-修诺.json").read_text(encoding="utf-8-sig"))
    texts = [row["text"] for row in data["register"]]
    assert any("全伤提升·5000" in text for text in texts), texts
    assert any("全伤提升·2000" in text or "30%概率" in text for text in texts), texts
    assert any("每个大回合可触发3次" in text for text in texts), texts


# ---- 3. 通灵形态子句的 register（Phase 4 P0-1）----

FORM_CLAUSE = {
    7712: "出手后，令自身变身为无极神虾（下1次出手前解除），获得[集中·全体]（持续3个敌阵完整回合），"
          "获得自身50%基础生命值上限的灵盾值",
    7704: "出手后，令自身变身为无极神虾（下1次出手前解除），获得[集中·全体]（持续3个敌阵完整回合），"
          "获得自身25%基础生命值上限的灵盾值",
}
FORM_SKILLS = {7712: (107713, 207713), 7704: (107705, 207705)}
PSYCHIC_SKILL = {7712: 807712, 7704: 807704}
PLUGIN_PATH = {7712: "plugins/spirits/SS/7712-兰德斯.json",
               7704: "plugins/spirits/S/7704-兰德斯.json"}


def _form(race):
    """真实 20261127 通灵形态技能（107713/207713 与 107705/207705）的装配输入。"""
    normal_id, ultimate_id = FORM_SKILLS[race]
    clause = FORM_CLAUSE[race]
    return {"race_id": int(race) + 1,
            "normal": {"id": normal_id, "multiplier": 2.0, "clauses": [clause]},
            "ultimate": {"id": ultimate_id, "multiplier": 2.0, "clauses": [clause]}}


@pytest.mark.parametrize("race", sorted(FORM_CLAUSE))
def test_psychic_form_clause_is_registered(race, legends, entry_ids, handler_races):
    """通灵形态「出手后…」子句必须逐字登记：否则 assemble 会再翻一份，灵盾与[集中·全体]双发。"""
    unit = _unit(race, race)
    unit["psychic"] = {"skill_id": PSYCHIC_SKILL[race], "spec": {}, "form": _form(race)}
    unmodeled = assemble_unit(unit, legends[race]["神运技"], entry_ids, handler_races)
    ids = [item if isinstance(item, str) else item["id"] for item in unit["plugins"]]
    assert [item for item in ids if ":psychic_form_" in item] == [], (race, ids)
    assert unmodeled == {"clauses": [], "entries": []}, unmodeled
    # 判别力锚：register 里确实逐字写着这条形态原文（不是「恰好没翻译所以没子句」）
    data = json.loads((ROOT / PLUGIN_PATH[race]).read_text(encoding="utf-8-sig"))
    assert FORM_CLAUSE[race] in [row["text"] for row in data["register"]], race
