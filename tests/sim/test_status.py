import json

import pytest

from aoqi_sim.status import DURATION_UNITS, TAGS, Status, StatusBook, StatusError


def test_add_and_query():
    book = StatusBook()
    assert book.add("0:1", Status("受伤降低", "词条", params={"value": 0.3})) == ("added", "受伤降低")
    assert book.has("0:1", "受伤降低") and not book.has("0:2", "受伤降低")
    assert book.get("0:1", "受伤降低").params == {"value": 0.3}
    assert book.stacks("0:1", "受伤降低") == 1 and book.stacks("0:1", "无") == 0
    assert book.names("0:1") == ["受伤降低"]


def test_add_same_name_merges():
    book = StatusBook()
    book.add("u", Status("无极灵力", "a", stacks=2, max_stacks=6, charges=1,
                         duration={"unit": "出手", "left": 1}))
    out = book.add("u", Status("无极灵力", "b", stacks=5, charges=2,
                              duration={"unit": "出手", "left": 3}, params={"x": 1}))
    assert out == ("stacked", "无极灵力")
    s = book.get("u", "无极灵力")
    assert (s.stacks, s.charges, s.duration, s.params) == (6, 3, {"unit": "出手", "left": 3}, {"x": 1})
    assert book.names("u") == ["无极灵力"]


def test_merge_with_unlimited_and_permanent():
    book = StatusBook()
    book.add("u", Status("x", "a", charges=None, duration=None))
    book.add("u", Status("x", "b", charges=2, duration={"unit": "大回合", "left": 1}))
    s = book.get("u", "x")
    assert s.charges is None and s.duration is None


def test_immunity_by_tag_group():
    book = StatusBook()
    book.add("u", Status("灵初被动", "词条", params={"immune_tags": [["初级", "负面"], ["控制"]]}))
    assert book.add("u", Status("中毒", "a", tags=("初级", "负面"))) == ("immune", "灵初被动")
    assert book.add("u", Status("灵力枷锁", "a", tags=("灵初", "负面", "控制"))) == ("immune", "灵初被动")
    assert book.add("u", Status("诅咒", "a", tags=("高级", "负面"))) == ("added", "诅咒")
    assert not book.has("u", "中毒")


def test_consume_charges():
    book = StatusBook()
    book.add("u", Status("死亡复生", "a", charges=2))
    assert book.consume("u", "死亡复生") is False and book.get("u", "死亡复生").charges == 1
    assert book.consume("u", "死亡复生") is True and not book.has("u", "死亡复生")
    book.add("u", Status("永久", "a"))
    assert book.consume("u", "永久") is False and book.has("u", "永久")
    assert book.consume("u", "不存在") is False


def test_tick_by_unit():
    book = StatusBook()
    book.add("u", Status("a", "s", duration={"unit": "完整回合", "left": 2}))
    book.add("u", Status("b", "s", duration={"unit": "大回合", "left": 1}))
    book.add("u", Status("c", "s", duration={"unit": "完整回合", "left": 1}))
    assert book.tick("u", "完整回合") == ["c"]
    assert book.get("u", "a").duration["left"] == 1 and book.has("u", "b")
    assert book.tick("u", "完整回合") == ["a"]
    assert book.tick("u", "大回合") == ["b"] and book.names("u") == []
    assert book.tick("没有的单位", "出手") == []


def test_remove_and_clear():
    book = StatusBook()
    book.add("u", Status("a", "s"))
    book.add("u", Status("b", "s"))
    assert book.remove("u", "a").name == "a" and book.remove("u", "a") is None
    book.clear("u")
    assert book.names("u") == []


def test_to_dict():
    s = Status("x", "src", tags=("负面", "初级"), duration={"unit": "受击", "left": 1})
    assert s.to_dict() == {"name": "x", "source": "src", "stacks": 1, "max_stacks": None,
                           "charges": None, "duration": {"unit": "受击", "left": 1},
                           "tags": ["初级", "负面"], "params": {}}
    assert json.loads(json.dumps(s.to_dict())) == s.to_dict()
    assert isinstance(s.tags, frozenset)
    assert DURATION_UNITS == ("大回合", "出手", "完整回合", "对方完整回合", "双方完整回合", "受击", "受到攻击")
    assert TAGS == ("正面", "负面", "初级", "高级", "控制", "灵初")


@pytest.mark.parametrize("kwargs", [
    {"name": ""}, {"name": None}, {"name": 1}, {"stacks": 0}, {"stacks": True},
    {"stacks": 1.5}, {"max_stacks": 0}, {"max_stacks": True}, {"charges": 0}, {"charges": True},
    {"duration": {"unit": "秒", "left": 1}}, {"duration": {"unit": "出手", "left": 0}},
    {"duration": {"unit": "出手", "left": True}}, {"duration": {"unit": "出手"}},
    {"duration": []}, {"tags": ("未知",)}, {"tags": (1,)}, {"tags": (["控制"],)},
    {"tags": 1}, {"params": []},
])
def test_invalid_status(kwargs):
    args = dict({"name": "x", "source": "s"}, **kwargs)
    with pytest.raises(StatusError):
        Status(**args)


def test_merge_replaces_cap_and_duration_and_updates_params():
    book = StatusBook()
    book.add("u", Status("x", "a", stacks=3, max_stacks=6, charges=2,
                         duration={"unit": "出手", "left": 5}, params={"keep": 1, "replace": 2}))
    book.add("u", Status("x", "b", stacks=2, max_stacks=4,
                         duration={"unit": "受击", "left": 1}, params={"replace": 3}))
    s = book.get("u", "x")
    assert (s.stacks, s.max_stacks, s.charges) == (4, 4, None)
    assert s.duration == {"unit": "受击", "left": 1}
    assert s.params == {"keep": 1, "replace": 3}
    book.add("u", Status("x", "c"))
    assert s.duration is None


def test_order_and_unit_isolation():
    book = StatusBook()
    for name in ("a", "b"):
        book.add("u", Status(name, "s", charges=2, duration={"unit": "出手", "left": 1}))
    book.add("v", Status("a", "s", charges=2, duration={"unit": "出手", "left": 1}))
    assert book.tick("u", "出手") == ["a", "b"]
    assert book.get("v", "a").duration["left"] == 1
    assert book.consume("v", "a", 3) is True
    book.clear("不存在")


def test_mutable_inputs_and_exports_are_independent():
    duration = {"unit": "出手", "left": 2}
    params = {"nested": [1]}
    s = Status("x", "s", duration=duration, params=params)
    duration["left"] = 9
    params["nested"].append(2)
    assert s.duration["left"] == 2 and s.params == {"nested": [1]}
    book = StatusBook()
    book.add("u", s)
    book.tick("u", "出手")
    assert s.duration["left"] == 2
    exported = s.to_dict()
    exported["duration"]["left"] = 9
    exported["params"]["nested"].append(2)
    assert s.duration["left"] == 2 and s.params == {"nested": [1]}
