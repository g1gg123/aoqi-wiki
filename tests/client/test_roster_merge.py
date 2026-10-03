import json

import pytest

from aoqi_client.roster_merge import MergeError, load_previous, merge_history, merge_pets


def test_merge_keeps_order_updates_and_appends():
    old = [{"instance_id": 1, "power": 1}, {"instance_id": 2, "power": 2, "last_seen": "旧2"},
           {"instance_id": 1, "power": 9}]
    new = [{"instance_id": 3, "power": 3}, {"instance_id": 1, "power": 10}]
    merged, st = merge_pets(old, new, "新", old_seen_at="旧")
    assert [(p["instance_id"], p["power"], p["last_seen"]) for p in merged] == [
        (1, 10, "新"), (2, 2, "旧2"), (3, 3, "新")]
    assert st == {"added": 1, "updated": 1, "kept": 1}
    assert "last_seen" not in old[0]                                   # 不改动输入


def test_load_previous(tmp_path):
    assert load_previous(str(tmp_path / "无.json")) is None
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    with pytest.raises(MergeError):
        load_previous(str(bad))
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"pets": [{"instance_id": 1}]}), encoding="utf-8")
    assert load_previous(str(ok))["pets"] == [{"instance_id": 1}]


def test_merge_history():
    assert merge_history(None) == []
    assert merge_history({"source": "a", "captured_at": "t", "count": 3}) == [
        {"source": "a", "captured_at": "t", "count": 3}]
    assert merge_history({"history": [{"source": "x"}], "source": "a"}) == [{"source": "x"}]
