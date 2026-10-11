"""龙尊专属配置及书灵原文解析：避免猜形态或写死倍率。"""
import xml.etree.ElementTree as ET

import pytest

from aoqi_client import extract
from aoqi_sim.carry import book_effects_for, build_carry


def test_almighty_exact_skin_and_original_text(monkeypatch):
    xml = '<root><s id="7580" hd="基础效果：己阵精灵增加生命50000点" sd="唤梦之湮" pd="第2、3个大回合开始时" psci="7581"/><s id="7588" psci="7589"/></root>'
    monkeypatch.setattr(extract, "_xml_root", lambda *args: ET.fromstring(xml))
    rows = extract.extract_almighty(b"")
    assert rows[7580]["form"] == 7581 and rows[7588]["form"] == 7589
    assert "50000" in rows[7580]["hero"]
    assert rows[7580]["summon"] == "唤梦之湮"


def test_almighty_missing_rows_are_not_silent(monkeypatch):
    monkeypatch.setattr(extract, "_xml_root", lambda *args: ET.fromstring("<root/>"))
    with pytest.raises(extract.ExtractError):
        extract.extract_almighty(b"")


def test_book_official_effects_and_exact_pair():
    src = {"carry": build_carry([
        {"c": "6764", "ced": "7346", "type": "16", "sdes": "令灵初薄伽丘获得生命值与生命上限提升50%，并获得[强化受伤降低]"},
        {"c": "6764", "ced": "6761", "type": "16", "sdes": "令灵初薄伽丘每个大回合开始时获得400点[格挡之力]"},
    ], {})}
    assert book_effects_for(src, 6764, 7346)["hp_rate"] == .5
    assert book_effects_for(src, 6764, 7346)["enhanced_reduction"] is True
    assert book_effects_for(src, 6764, 7346)["unsupported"] == []
    assert book_effects_for(src, 6764, 6761)["block_per_round"] == 400
    assert book_effects_for(src, 6765, 7346) is None
