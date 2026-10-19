# -*- coding: utf-8 -*-
"""技能词条表（`aoqi_sim.terms.term_table`）与单位预览的 terms 字段（合成数据，不读真实资源）。

规格：`docs/superpowers/specs/2026-10-19-技能词条高亮与元能技补全-design.md` 第 2 节。
"""
import io
import json
import os

from aoqi_sim.terms import term_table, TYPE_LABELS
from tests.sim.test_lineup import trial_src
from tests.sim.test_webserver import get, sim_server

# 合成词条表：结构照官方 `extract_entries`（{词条名: {"desc", "type"}}，type "2" 通用、"1" 专属）
ENTRIES = {
    "连携储备": {"desc": "储备1次[连携]次数", "type": "2"},
    "连携": {"desc": "与队友合力攻击", "type": "2"},
    "死亡复生": {"desc": "首次阵亡时以ARG生命复活", "type": "1"},
    "受伤降低": {"desc": "受到的伤害降低ARG", "type": "2"},
    "灵初被动": {"desc": "灵初专属被动", "type": "1"},
}
# 合成状态表：结构照官方 `extract_buffer_catalog`（{id: {name, desc, ...}}）
BUFFERS = {
    "40100": {"name": "生命补给", "desc": "回合开始时恢复<font color='#ff0000'>50%</font>生命，<br>#pet#获得护盾"},
    "40101": {"name": "生命补给", "desc": ""},        # 同名但说明为空：不采用
}


def test_完整名与参数代入():
    terms, missing = term_table(["造成伤害并获得[连携储备]"], ENTRIES)

    assert missing == []
    item = terms["连携储备"]
    assert item["text"] == "连携储备" and item["base"] == "连携储备" and item["arg"] == ""
    assert item["type"] == TYPE_LABELS["2"] == "通用" and item["source"] == "词条"
    assert item["desc"] == "储备1次[连携]次数" and item["refs"] == ["连携"]
    # 说明里再引用的词条递归展开
    assert terms["连携"]["desc"] == "与队友合力攻击" and terms["连携"]["refs"] == []

    # 「名称·参数」：ARG 代入，type 原值翻成中文标签
    terms, _ = term_table(["阵亡时触发[死亡复生·50%]"], ENTRIES)
    revived = terms["死亡复生·50%"]
    assert revived["base"] == "死亡复生" and revived["arg"] == "50%"
    assert revived["type"] == "专属" and revived["desc"] == "首次阵亡时以50%生命复活"


def test_数值后缀与缺失去重保序():
    terms, missing = term_table(["获得[受伤降低40%]与[查无此条]，再来一次[查无此条]"], ENTRIES)

    assert terms["受伤降低40%"]["base"] == "受伤降低"
    assert terms["受伤降低40%"]["arg"] == "40%"
    assert terms["受伤降低40%"]["desc"] == "受到的伤害降低40%"
    # 词条表里没有的写法进入 missing：去重保序，不伪造说明
    assert missing == ["查无此条"]
    assert "查无此条" not in terms


def test_状态表兜底并清洗标签():
    terms, missing = term_table(["回合开始[生命补给·50%]"], ENTRIES, BUFFERS)

    assert missing == []
    item = terms["生命补给·50%"]
    assert item["source"] == "状态" and item["type"] == "状态说明"
    assert item["base"] == "生命补给" and item["arg"] == "50%"
    # 去标签、保留换行、#pet# 换成「精灵」，同名取第一条非空说明
    assert item["desc"] == "回合开始时恢复50%生命，\n精灵获得护盾"
    assert item["refs"] == []


def test_递归展开引用与防环():
    entries = {
        "甲": {"desc": "获得[乙]效果", "type": "2"},
        "乙": {"desc": "又获得[甲]效果", "type": "2"},
        "丙": {"desc": "只有文字", "type": "1"},
    }
    terms, missing = term_table(["[甲][丙]"], entries)

    assert missing == []
    assert set(terms) == {"甲", "乙", "丙"}
    assert terms["甲"]["refs"] == ["乙"] and terms["乙"]["refs"] == ["甲"]   # 环不再往下展开


def test_深度上限截断递归():
    entries = {"层%d" % i: {"desc": "引用[层%d]" % (i + 1), "type": "2"} for i in range(6)}
    entries["层6"] = {"desc": "到底了", "type": "2"}

    shallow, _ = term_table(["[层1]"], entries, max_depth=2)
    assert set(shallow) == {"层1", "层2"}
    assert shallow["层2"]["refs"] == ["层3"]         # 引用照记，只是不再展开它的说明


def test_空输入与无词条表():
    assert term_table([], ENTRIES) == ({}, [])
    assert term_table([None, ""], ENTRIES) == ({}, [])
    terms, missing = term_table(["没有任何方括号"], {})
    assert terms == {} and missing == []


# ---------------------------------------------------------------- 接口

def preview_loader(desc, entries=None):
    """单位预览用的合成 src：图鉴 6982 的普攻文字带方括号词条。"""
    def loader():
        src = trial_src()
        src["dictionary"]["6982"]["norSkillNo"] = 100900
        src["skills"] = {"100900": {"name": "合成普攻", "desc": desc}}
        if entries is not None:
            src["entries"] = entries
        return src, {}
    return loader


def test_单位预览返回词条表与缺失列表(tmp_path):
    desc = "攻击目标并获得[连携储备]；[查无此条]"
    srv, base = sim_server(tmp_path, loader=preview_loader(desc, ENTRIES))
    try:
        status, _, body = get(base + "/api/unit-preview?race_id=6982")
        assert status == 200
        preview = json.loads(body)
        assert preview["skills"]["normal"]["desc"] == desc          # 旧字段不变
        assert preview["terms"]["连携储备"]["desc"] == "储备1次[连携]次数"
        assert preview["terms"]["连携"]["source"] == "词条"
        assert preview["terms_missing"] == ["查无此条"]
        assert "terms" not in preview["unknown_reasons"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_词条表不可用时写原因且不展开(tmp_path):
    srv, base = sim_server(tmp_path, loader=preview_loader("攻击目标并获得[连携储备]"))
    try:
        status, _, body = get(base + "/api/unit-preview?race_id=6982")
        assert status == 200
        preview = json.loads(body)
        assert preview["terms"] == {} and preview["terms_missing"] == []
        assert preview["unknown_reasons"]["terms"] == "官方词条表不可用，技能词条不能展开"
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 前端接线（静态）

def _read(*parts):
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with io.open(os.path.join(root, *parts), encoding="utf-8") as f:
        return f.read()


def test_前端词条高亮接线():
    unit = _read("web", "js", "sim", "unit.js")
    terms_js = _read("web", "js", "sim", "terms.js")
    css = _read("web", "app.css")

    assert 'from "./terms.js"' in unit and "termFragments" in unit
    assert 'class: "term missing"' in unit and "官方词条表里没有它的说明" in unit
    assert "term-pop" in unit and "← 返回" in unit and "Escape" in unit
    # 说明框与监听在面板重开时清掉
    assert "closeTermPop()" in unit
    assert "export function splitTerms" in terms_js and "export function termDetail" in terms_js
    assert ".term-pop" in css and ".term.missing" in css and "max-width: 420px" in css
