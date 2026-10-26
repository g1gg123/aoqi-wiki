# -*- coding: utf-8 -*-
"""精灵试用自动跑批工具（`tools/trial_auto/`）的单元测试。

只测纯函数与注入编排：批次解析、代码预检、`run_one`/`run_batch`（假依赖）、
填代码的参数校验、界面占位常量。**不碰真实游戏 / 网络 / pktmon**：
点击、抓包、解析、睡眠、删除文件一律换成假的；真机链路留给后续里程碑。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_client.formation_code import game_encode          # noqa: E402
from tools.trial_auto import batch as batch_mod             # noqa: E402
from tools.trial_auto import paste, precheck, runner, ui_trial  # noqa: E402
from tools.trial_auto import run_batch as run_batch_mod     # noqa: E402
from tools.trial_auto import system as system_mod           # noqa: E402


# ---------------------------------------------------------------- 测试数据
def _code(races=(6400, 6401)):
    """用官方编码器造一串合法阵型代码（`game_parse` 必然 ok）。"""
    pets = [{"p": index * 2, "r": race} for index, race in enumerate(races)]
    return game_encode({"v": 0, "ps": pets, "i": 17, "a": 0})


def _experiment(name="trial-a", repeat=1, **overrides):
    """一条规范化后的实验（`run_one` 接受的就是这个形状）。"""
    exp = {
        "name": name,
        "left_code": _code(),
        "right_code": _code((6402,)),
        "note": "备注",
        "repeat": repeat,
    }
    exp.update(overrides)
    return exp


def _batch_obj(names=("trial-a",), **overrides):
    """原始批次对象（还没经过 `parse_batch`）。"""
    obj = {
        "name": "测试批次",
        "experiments": [{"name": name, "left_code": _code(), "right_code": _code((6402,))}
                        for name in names],
    }
    obj.update(overrides)
    return obj


# ---------------------------------------------------------------- 合成战报（核对用）
def _fighter(team, fid, race, slot, max_hp=1000000):
    """一个战报初始单位（`battle_report` 映射后的形状，只给核对用到的字段）。"""
    return {"team_id": team, "fighter_id": fid, "race_id": race, "max_hp": max_hp,
            "position": {"x": slot % 3, "y": slot // 3},
            "identity_flags": {"ias": None, "ibs": None, "ics": None, "is": None}}


def _team_raw():
    """战报玩家层（英雄技字段留空，核对时记「无法核对」）。"""
    return {"or": {"team": [{"id": 1, "players": [{}]}, {"id": 2, "players": [{}]}]}}


def _matching_fighters():
    """与 `_experiment()` 的左右代码一致的战报单位：左 6400@0、6401@2；右 6402@0。"""
    return [_fighter(1, 1, 6400, 0), _fighter(1, 2, 6401, 2), _fighter(2, 1, 6402, 0)]


def _battle_payload(fighters=None):
    fighters = _matching_fighters() if fighters is None else fighters
    return {"fighters": fighters, "raw": _team_raw()}


def _parse_payload(battle=None, selectable=True, capture_complete=True, extra_battles=0):
    """一份能让核对通过（或按参数失败）的假解析结果（`runner.parse_status` 的形状）。"""
    battle = _battle_payload() if battle is None else battle
    battles = [{"index": 1, "selectable": selectable}]
    battles.extend({"index": index + 2, "selectable": True} for index in range(extra_battles))
    return {"status": "found",
            "inspection": {"status": "found", "capture_complete": capture_complete,
                           "battles": [battle]},
            "battles": battles}


def _raiser(exc):
    """返回一个「调用即抛指定异常」的函数（给假依赖用）。"""

    def _raise(*_args, **_kwargs):
        raise exc

    return _raise


# ---------------------------------------------------------------- 假依赖
class FakeClicker(object):
    def __init__(self):
        self.clicks = []

    def click(self, x, y):
        self.clicks.append((x, y))


class FakeDeps(object):
    """假依赖：记录所有调用；个别行为可用构造参数覆盖。"""

    def __init__(self, **overrides):
        self.calls = []
        self.clicker = FakeClicker()
        self.setup_ok = True
        self.paste_fail_sides = set()
        self.import_ok_results = []      # 非空时按调用次序取，取完回到 True
        # 修复规格 2026-10-25 之后：默认解析结果要能通过战报核对（found + 1 场可选中 + 阵型一致）
        self.parse_result = _parse_payload()
        self.parse_behavior = None       # callable(name, data, ports) -> dict
        self.state_results = {}          # 状态名 -> bool，缺省 True
        self.raw_path = os.path.join("raw", "fake-1.pcapng")
        self.capture_bytes = b"\x0a\x0d\x0d\x0a fake pcapng"
        self.discarded = []
        self.logs = []
        self.sleeps = []
        # 修复规格 2026-10-25 之后新增的依赖：本体映射必需；锁屏/清场可选（None = 不注入）
        self.base_of = lambda race: race
        self.desktop_locked = None
        self.recover = None
        for key, value in overrides.items():
            setattr(self, key, value)

    # -- 记录辅助 ----------------------------------------------------------
    def _record(self, name, *args):
        self.calls.append((name,) + args)

    def _called(self, name):
        return any(call[0] == name for call in self.calls)

    def _count(self, name):
        return sum(1 for call in self.calls if call[0] == name)

    # -- 依赖接口 ----------------------------------------------------------
    def goto_trial_setup(self):
        self._record("goto_trial_setup")
        return self.setup_ok

    def paste_import(self, side, code):
        self._record("paste_import", side, code)
        return side not in self.paste_fail_sides

    def import_ok(self):
        self._record("import_ok")
        if self.import_ok_results:
            return self.import_ok_results.pop(0)
        return True

    def start_capture(self, ports):
        self._record("start_capture", list(ports))
        return self.raw_path

    def stop_capture(self):
        self._record("stop_capture")
        return self.capture_bytes

    def parse(self, name, data, ports):
        self._record("parse", name, data, tuple(ports))
        if self.parse_behavior is not None:
            return self.parse_behavior(name, data, ports)
        return self.parse_result

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def wait_state(self, name, timeout):
        self._record("wait_state", name, timeout)
        return self.state_results.get(name, True)

    def log(self, message):
        self.logs.append(message)

    def discard_raw(self, path):
        self._record("discard_raw", path)
        self.discarded.append(path)

    def should_abort(self):
        return False


# ================================================================ batch
def test_parse_batch_fills_defaults_and_normalizes():
    parsed = batch_mod.parse_batch(_batch_obj(name=" 批次甲 "))
    assert parsed["name"] == "批次甲"
    assert parsed["ports"] == [8000, 8001]
    experiment = parsed["experiments"][0]
    assert experiment["name"] == "trial-a"
    assert experiment["note"] == ""
    assert experiment["repeat"] == 1
    # 两端空白会被去掉（防止从文本里复制时带进来）
    assert parsed["experiments"][0]["left_code"].endswith("LEGEND")


def test_parse_batch_keeps_custom_ports_and_repeat():
    parsed = batch_mod.parse_batch(_batch_obj(ports=[8002, 8003]))
    assert parsed["ports"] == [8002, 8003]
    experiment = batch_mod.parse_batch({
        "name": "自定义",
        "experiments": [{"name": "trial-a", "left_code": _code(), "right_code": _code(),
                         "note": "看随机分布", "repeat": 3}],
    })["experiments"][0]
    assert experiment["repeat"] == 3
    assert experiment["note"] == "看随机分布"


@pytest.mark.parametrize("name", [None, "", "   ", 3, ["trial-a"]])
def test_parse_batch_requires_non_empty_name(name):
    obj = _batch_obj()
    if name is None:
        obj.pop("name")
    else:
        obj["name"] = name
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "name" in str(info.value)


@pytest.mark.parametrize("experiments", [None, [], "trial-a", {}])
def test_parse_batch_requires_non_empty_experiments(experiments):
    obj = _batch_obj()
    if experiments is None:
        obj.pop("experiments")
    else:
        obj["experiments"] = experiments
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "experiments" in str(info.value)


@pytest.mark.parametrize("bad_name", ["_trial-a", "有 空格", "a" * 61])
def test_parse_batch_rejects_bad_experiment_name(bad_name):
    obj = _batch_obj()
    obj["experiments"][0]["name"] = bad_name
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    message = str(info.value)
    assert "第 1 条" in message and "name" in message


def test_parse_batch_rejects_experiment_not_object():
    obj = _batch_obj()
    obj["experiments"][0] = "trial-a"
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "第 1 条" in str(info.value)


@pytest.mark.parametrize("field_name", ["left_code", "right_code"])
def test_parse_batch_requires_codes(field_name):
    obj = _batch_obj()
    obj["experiments"][0].pop(field_name)
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "第 1 条" in str(info.value) and field_name in str(info.value)

    obj = _batch_obj()
    obj["experiments"][0][field_name] = "   "
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "不能为空" in str(info.value)


@pytest.mark.parametrize("repeat", [0, -1, 1.5, "2", True, None])
def test_parse_batch_rejects_bad_repeat(repeat):
    obj = _batch_obj()
    obj["experiments"][0]["repeat"] = repeat
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "repeat" in str(info.value)


def test_parse_batch_rejects_bad_note():
    obj = _batch_obj()
    obj["experiments"][0]["note"] = 5
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "note" in str(info.value)


@pytest.mark.parametrize("ports", [[], "8000", [8000, "8001"], [0], [70000], [True]])
def test_parse_batch_rejects_bad_ports(ports):
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(_batch_obj(ports=ports))
    assert "ports" in str(info.value)


def test_parse_batch_rejects_duplicate_names():
    obj = _batch_obj(names=("trial-a", "trial-a"))
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "重名" in str(info.value)


def test_load_batch_reads_file(tmp_path):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(_batch_obj(), ensure_ascii=False), encoding="utf-8")
    loaded = batch_mod.load_batch(str(path))
    assert loaded == batch_mod.parse_batch(_batch_obj())


def test_load_batch_reports_bad_json_and_missing_file(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{不是 JSON", encoding="utf-8")
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.load_batch(str(bad))
    assert "JSON" in str(info.value)
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.load_batch(str(tmp_path / "nope.json"))
    assert "读不了" in str(info.value)


def test_load_batch_reports_non_utf8_encoding(tmp_path):
    # GBK 批次是用户最常见的坑：必须变成中文 BatchError，不能漏成 UnicodeDecodeError
    path = tmp_path / "gbk.json"
    path.write_bytes('{"name": "中文批次"}'.encode("gbk"))
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.load_batch(str(path))
    assert "UTF-8" in str(info.value)
    # 截断的 UTF-8 同样按编码错误处理
    broken = tmp_path / "broken.json"
    broken.write_bytes(b'{"name": "\xe4\xb8')
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.load_batch(str(broken))
    assert "UTF-8" in str(info.value)


def test_parse_batch_rejects_repeat_artifact_collision():
    # `trial-a` repeat=2 会产出 trial-a-1 / trial-a-2，不能和另一条实验名撞车
    obj = _batch_obj(names=("trial-a", "trial-a-1"))
    obj["experiments"][0]["repeat"] = 2
    with pytest.raises(batch_mod.BatchError) as info:
        batch_mod.parse_batch(obj)
    assert "冲突" in str(info.value)


# ================================================================ batch（修复规格 2026-10-25 之后）
WB = {"生命": 1000000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 200000, "超魔防": 200000}


def _wb_code():  # 右阵一只白板
    return game_encode({"v": 0, "ps": [{"p": 4, "r": 166645}], "i": 17, "a": 0})


def _affix_code(affix, races=(6400, 6401)):
    pets = [{"p": index * 2, "r": race} for index, race in enumerate(races)]
    return game_encode({"v": 0, "ps": pets, "i": 17, "a": affix})


def test_whiteboard_required_when_code_has_whiteboard():
    obj = _batch_obj()
    obj["experiments"][0]["right_code"] = _wb_code()
    with pytest.raises(batch_mod.BatchError, match="whiteboard"):
        batch_mod.parse_batch(obj)


def test_whiteboard_parsed_and_manual_setup_default():
    obj = _batch_obj(whiteboard=dict(WB))
    obj["experiments"][0]["right_code"] = _wb_code()
    out = batch_mod.parse_batch(obj)
    assert out["whiteboard"] == WB and out["manual_setup"] == ""


@pytest.mark.parametrize("key,value",
                         [("生命", 9999999), ("超物防", 3000001), ("超魔攻", True), ("超物攻", 1.5)])
def test_whiteboard_out_of_range_or_bad_type(key, value):
    wb = dict(WB)
    wb[key] = value
    with pytest.raises(batch_mod.BatchError, match=key):
        batch_mod.parse_batch(_batch_obj(whiteboard=wb))


def test_whiteboard_missing_or_extra_key():
    wb = dict(WB)
    del wb["超魔防"]
    with pytest.raises(batch_mod.BatchError, match="超魔防"):
        batch_mod.parse_batch(_batch_obj(whiteboard=wb))
    wb = dict(WB)
    wb["速度"] = 1
    with pytest.raises(batch_mod.BatchError, match="速度"):
        batch_mod.parse_batch(_batch_obj(whiteboard=wb))


def test_manual_setup_must_be_string():
    with pytest.raises(batch_mod.BatchError, match="manual_setup"):
        batch_mod.parse_batch(_batch_obj(manual_setup=["x"]))


def test_adjacent_invisible_only_difference_rejected():
    obj = {"name": "b", "experiments": [
        {"name": "x1", "left_code": _affix_code(3), "right_code": _code((6402,))},
        {"name": "x2", "left_code": _affix_code(6), "right_code": _code((6402,))}]}
    with pytest.raises(batch_mod.BatchError, match="x1.*x2|x2.*x1"):
        batch_mod.parse_batch(obj)


def test_invisible_difference_separated_by_visible_change_ok():
    obj = {"name": "b", "experiments": [
        {"name": "x1", "left_code": _affix_code(3), "right_code": _code((6402,))},
        {"name": "y", "left_code": _affix_code(3, (6500,)), "right_code": _code((6402,))},
        {"name": "x2", "left_code": _affix_code(6), "right_code": _code((6402,))}]}
    assert len(batch_mod.parse_batch(obj)["experiments"]) == 3


def test_repeat_same_code_not_rejected():
    obj = {"name": "b", "experiments": [
        {"name": "x1", "left_code": _affix_code(3), "right_code": _code((6402,)), "repeat": 3}]}
    assert batch_mod.parse_batch(obj)["experiments"][0]["repeat"] == 3


def test_execution_order_expands_repeat():
    exps = [{"name": "a", "repeat": 2}, {"name": "b", "repeat": 1}]
    assert [(e["name"], i) for e, i in batch_mod.execution_order(exps)] == [("a", 1), ("a", 2), ("b", 1)]


# ================================================================ precheck
def test_precheck_code_accepts_valid_code():
    result = precheck.precheck_code(_code())
    assert result == {"ok": True, "errors": [], "warnings": []}


def test_precheck_code_rejects_invalid_code():
    result = precheck.precheck_code("AQ这不是阵型代码LEGEND")
    assert result["ok"] is False
    assert result["errors"]
    assert isinstance(result["warnings"], list)


def test_precheck_experiment_marks_which_side():
    checked = precheck.precheck_experiment({"left_code": _code(), "right_code": "坏代码"})
    assert checked["ok"] is False
    assert checked["left"]["ok"] is True
    assert checked["right"]["ok"] is False
    assert any(message.startswith("对手：") for message in checked["errors"])
    assert not any(message.startswith("我方：") for message in checked["errors"])


def test_precheck_experiment_missing_codes():
    checked = precheck.precheck_experiment({})
    assert checked["ok"] is False
    joined = "；".join(checked["errors"])
    assert "我方：" in joined and "对手：" in joined


def test_precheck_experiment_both_ok():
    checked = precheck.precheck_experiment({"left_code": _code(), "right_code": _code((6403,))})
    assert checked["ok"] is True
    assert checked["errors"] == []


# ================================================================ runner 单场
def test_parse_status_reads_top_level_and_inspection():
    assert runner.parse_status({"status": "found"}) == "found"
    assert runner.parse_status({"inspection": {"status": "incomplete_capture"}}) \
        == "incomplete_capture"
    assert runner.parse_status({"error": "抓包里没有找到战报"}) == "error"
    assert runner.parse_status(None) == "error"
    assert runner.parse_status({}) == "nothing"


def test_default_parse_wraps_read_report_and_adds_status():
    # 真实 read_report 没有顶层 status；默认解析要补上，且失败原因能透传
    result = runner.default_parse("trial-default", "这不是战报".encode("utf-8"), (8000,))
    assert isinstance(result, dict)
    assert result["status"] in ("error", "nothing")
    assert "inspection" in result and "battles" in result


def test_run_one_accepts_real_read_report_shape(tmp_path):
    # 修复规格 2026-10-25 之后：真实 read_report 没有顶层 status；成功还要战报核对通过
    payload = _parse_payload()
    payload.pop("status")
    deps = FakeDeps(parse_result=payload)
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "found"
    assert result["runs"][0]["battles"] == 1
    assert result["failure_kind"] is None
    assert (tmp_path / "trial-a.json").exists()


def test_run_one_success_writes_inspection_and_discards_raw(tmp_path):
    deps = FakeDeps()
    exp = _experiment()
    result = runner.run_one(exp, [8000], deps, str(tmp_path))

    assert result["status"] == "found"
    artifact = tmp_path / "trial-a.json"
    assert result["file"] == str(artifact)
    assert json.loads(artifact.read_text(encoding="utf-8")) == deps.parse_result["inspection"]
    assert result["files"] == [str(artifact)]
    assert result["runs"][0]["status"] == "found"
    # 修复规格 2026-10-25 之后：核对通过才有 failure_kind=None、才记核对结果
    assert result["runs"][0]["failure_kind"] is None
    assert result["runs"][0]["verify"]["ok"] is True
    assert result["runs"][0]["orientation"]["left_team"] == 1
    # 成功场删原始包
    assert deps.discarded == [deps.raw_path]
    assert deps.raw_path not in result["raw"]
    # 双方代码都导入过（左右侧不能错配），且先导航、后抓包、最后才点开打
    assert ("paste_import", "left", exp["left_code"]) in deps.calls
    assert ("paste_import", "right", exp["right_code"]) in deps.calls
    call_names = [call[0] for call in deps.calls]
    assert call_names.index("goto_trial_setup") < call_names.index("paste_import")
    assert call_names.index("paste_import") < call_names.index("start_capture")
    assert deps.clicker.clicks[-1] == tuple(ui_trial.START_BATTLE)


def test_run_one_import_check_failure_skips_capture(tmp_path):
    deps = FakeDeps(import_ok_results=[False])
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert "导入" in result["reason"]
    assert result["failure_kind"] == "other"
    assert not deps._called("start_capture")
    assert not deps._called("stop_capture")
    assert result["file"] is None and result["raw"] == []


def test_run_one_paste_failure_skips_capture(tmp_path):
    deps = FakeDeps(paste_fail_sides={"right"})
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "导入" in result["reason"] and "对手" in result["reason"]
    assert not deps._called("start_capture")


def test_run_one_parse_nothing_keeps_raw(tmp_path):
    deps = FakeDeps(parse_result={"status": "nothing",
                                  "inspection": {"status": "nothing"},
                                  "error": "抓包里没有找到战报"})
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "没有找到战报" in result["reason"]
    assert result["raw"] == [deps.raw_path]
    assert result["raw_kept"] is True
    assert result["runs"][0]["raw_kept"] is True
    assert deps.discarded == []
    assert not (tmp_path / "trial-a.json").exists()


def test_run_one_precheck_failure_does_not_touch_game(tmp_path):
    deps = FakeDeps()
    result = runner.run_one(_experiment(right_code="不是代码"), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert "代码非法" in result["reason"]
    assert deps.calls == []
    assert deps.clicker.clicks == []


def test_run_one_repeat_numbers_artifacts(tmp_path):
    deps = FakeDeps()
    result = runner.run_one(_experiment(repeat=2), [8001], deps, str(tmp_path))

    assert result["status"] == "found"
    assert [run["name"] for run in result["runs"]] == ["trial-a-1", "trial-a-2"]
    assert result["files"] == [str(tmp_path / "trial-a-1.json"),
                               str(tmp_path / "trial-a-2.json")]
    for path in result["files"]:
        assert os.path.isfile(path)
    assert deps._count("parse") == 2
    assert deps._count("start_capture") == 2
    assert deps.discarded == [deps.raw_path, deps.raw_path]


def test_run_one_keep_raw_keeps_success_capture(tmp_path):
    deps = FakeDeps()
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path), keep_raw=True)

    assert result["status"] == "found"
    assert deps.discarded == []
    assert result["raw"] == [deps.raw_path]
    assert result["raw_kept"] is True
    assert result["runs"][0]["raw_kept"] is True


def test_run_one_parse_exception_is_isolated(tmp_path):
    deps = FakeDeps(parse=_raiser(RuntimeError("假解析崩溃")))
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert "运行异常" in result["reason"] and "假解析崩溃" in result["reason"]
    # 抓包起来了就要收尾停掉，原始包保留
    assert deps._called("stop_capture")
    assert result["raw"] == [deps.raw_path]


def test_run_one_accepts_plain_dict_deps(tmp_path):
    fake = FakeDeps()
    deps = {
        "clicker": fake.clicker,
        "paste_import": fake.paste_import,
        "import_ok": fake.import_ok,
        "start_capture": fake.start_capture,
        "stop_capture": fake.stop_capture,
        "wait_state": fake.wait_state,
        "discard_raw": fake.discard_raw,
        "parse": fake.parse,
        "sleep": fake.sleep,
        "log": fake.log,
        "base_of": fake.base_of,
    }
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "found"
    assert fake.discarded == [fake.raw_path]


def test_run_one_aborted_keeps_raw_and_stops_capture(tmp_path):
    deps = FakeDeps(sleep=_raiser(runner.Aborted("检测到 ESC")))
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["reason"].startswith("已中止")
    assert result["failure_kind"] == "aborted"
    assert deps._called("stop_capture")
    assert result["raw"] == [deps.raw_path]
    assert deps.discarded == []


def test_run_one_esc_stops_remaining_repeat_runs(tmp_path):
    # 第 1 场在等短窗口时按 ESC：后两场不能再抓包/开打
    deps = FakeDeps(sleep=_raiser(runner.Aborted("检测到 ESC")))
    result = runner.run_one(_experiment(repeat=3), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["aborted"] is True
    assert result["reason"].startswith("已中止")
    assert deps._count("start_capture") == 1
    assert len(result["runs"]) == 1
    assert result["runs"][0]["aborted"] is True


def test_run_one_discard_failure_keeps_found_result(tmp_path):
    # 删原始包失败只警告、不影响战报可用性（删包前后顺序避免「成功但异常」）
    deps = FakeDeps(discard_raw=_raiser(OSError("假删除失败")))
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "found"
    assert result["reason"] is None
    assert result["raw"] == [deps.raw_path]
    assert result["raw_kept"] is True
    assert any("删除原始包失败" in message for message in deps.logs)


def test_run_one_without_navigation_dep_still_waits_for_setup(tmp_path):
    deps = FakeDeps(goto_trial_setup=None)
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "found"
    assert ("wait_state", ui_trial.STATE_TRIAL_SETUP, runner.TRIAL_SETUP_TIMEOUT) in deps.calls


def test_run_one_setup_state_timeout_marks_failed(tmp_path):
    deps = FakeDeps(state_results={ui_trial.STATE_TRIAL_SETUP: False})
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "摆阵" in result["reason"]
    assert not deps._called("paste_import")


def test_run_one_setup_failure_marks_failed(tmp_path):
    deps = FakeDeps(setup_ok=False)
    result = runner.run_one(_experiment(), [8000], deps, str(tmp_path))

    assert result["status"] == "failed"
    assert result["failure_kind"] == "other"
    assert "摆阵" in result["reason"]
    assert not deps._called("paste_import")


# ================================================================ runner 批跑（修复规格 2026-10-25 之后）
def _write_three_experiment_batch(names=("trial-a", "trial-b", "trial-c")):
    return batch_mod.parse_batch(_batch_obj(names=names))


def _mismatch_payload():
    """战报阵容与默认实验代码不一致：左 0 号格是 6401 而不是 6400。"""
    return _parse_payload(battle=_battle_payload(
        [_fighter(1, 1, 6401, 0), _fighter(1, 2, 6401, 2), _fighter(2, 1, 6402, 0)]))


def _nothing_payload():
    return {"status": "nothing", "inspection": {"status": "nothing"},
            "error": "抓包里没有找到战报"}


def test_run_batch_isolates_exception_and_writes_manifest(tmp_path):
    batch = _write_three_experiment_batch()

    def parse(name, data, ports):
        if name == "trial-b":
            raise RuntimeError("假解析崩溃")
        return _parse_payload()

    deps = FakeDeps(parse=parse)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert [run["status"] for run in outcome["results"]] == ["found", "failed", "found"]
    # 只有 1 场「其他失败」，不触发连续 2 场停批
    assert outcome["stopped"] is False
    assert outcome["stop_reason"] is None
    assert outcome["unrun"] == []
    assert "运行异常" in outcome["results"][1]["reason"] and "假解析崩溃" in outcome["results"][1]["reason"]
    assert (tmp_path / "trial-a.json").exists()
    assert (tmp_path / "trial-c.json").exists()
    assert not (tmp_path / "trial-b.json").exists()

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["batch"] == "测试批次"
    assert manifest["ports"] == [8000, 8001]
    assert manifest["stopped"] is False
    assert manifest["counts"] == {"found": 2, "failed": 1, "unrun": 0}
    assert len(manifest["experiments"]) == 3
    assert [entry["name"] for entry in manifest["experiments"]] == \
        ["trial-a", "trial-b", "trial-c"]
    for entry in manifest["experiments"]:
        for key in ("name", "left_code", "right_code", "note", "status",
                    "started_at", "finished_at", "runs"):
            assert key in entry
    assert manifest["experiments"][0]["status"] == "found"
    assert manifest["experiments"][0]["file"]
    assert manifest["experiments"][1]["status"] == "failed"
    assert "运行异常" in manifest["experiments"][1]["reason"]
    assert manifest["experiments"][2]["status"] == "found"


def test_run_batch_all_success_manifest(tmp_path):
    batch = _write_three_experiment_batch(names=("trial-a", "trial-b"))
    batch["ports"] = [8002]
    deps = FakeDeps()
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert [run["status"] for run in outcome["results"]] == ["found", "found"]
    assert outcome["stopped"] is False
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["ports"] == [8002]
    files = [entry["file"] for entry in manifest["experiments"]]
    assert files == [str(tmp_path / "trial-a.json"), str(tmp_path / "trial-b.json")]


def test_run_batch_manifest_records_repeat_artifacts(tmp_path):
    # 修复规格 2026-10-25 之后：右阵代码要与合成战报一致，成功才成立
    batch = batch_mod.parse_batch({
        "name": "重复批次",
        "experiments": [{"name": "trial-a", "left_code": _code(), "right_code": _code((6402,)),
                         "repeat": 2}],
    })
    outcome = runner.run_batch(batch, FakeDeps(), str(tmp_path))

    assert outcome["results"][0]["status"] == "found"
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest["experiments"][0]
    assert entry["repeat"] == 2
    assert entry["files"] == [str(tmp_path / "trial-a-1.json"),
                              str(tmp_path / "trial-a-2.json")]
    assert [run["name"] for run in entry["runs"]] == ["trial-a-1", "trial-a-2"]


def test_run_batch_isolates_single_run_exception(tmp_path, monkeypatch):
    # 修复规格 2026-10-25 之后：run_batch 直接驱动 _run_single；外层异常也要隔离成该场失败
    batch = _write_three_experiment_batch()
    original = runner._run_single

    def fake_run_single(exp, ports, deps, out_dir, artifact, index, keep_raw, whiteboard=None,
                        **kwargs):
        # 2026-10-26 之后 `_run_single` 多了停抓包/跳过战斗参数：这里用 **kwargs 原样透传，
        # 断言不变（本测试只验证外层异常隔离，不关心新参数）
        if exp.get("name") == "trial-b":
            raise RuntimeError("假外层异常")
        return original(exp, ports, deps, out_dir, artifact, index, keep_raw, whiteboard,
                        **kwargs)

    monkeypatch.setattr(runner, "_run_single", fake_run_single)
    deps = FakeDeps()
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert [run["status"] for run in outcome["results"]] == ["found", "failed", "found"]
    assert "运行异常" in outcome["results"][1]["reason"] and "假外层异常" in outcome["results"][1]["reason"]
    assert (tmp_path / "trial-a.json").exists() and (tmp_path / "trial-c.json").exists()
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["experiments"]) == 3
    assert manifest["experiments"][1]["status"] == "failed"


def test_run_batch_stops_early_on_run_aborted(tmp_path):
    # 单场被 ESC 中止时，批次不再跑后面的场次
    batch = _write_three_experiment_batch()
    deps = FakeDeps(sleep=_raiser(runner.Aborted("检测到 ESC")))
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert len(outcome["results"]) == 1
    assert outcome["results"][0]["aborted"] is True
    assert outcome["results"][0]["failure_kind"] == "aborted"
    assert outcome["stopped"] is True
    assert "已中止" in outcome["stop_reason"]
    assert outcome["unrun"] == [{"name": "trial-b", "index": 1},
                                {"name": "trial-c", "index": 1}]
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["aborted"] is True
    assert manifest["stopped"] is True
    assert manifest["counts"] == {"found": 0, "failed": 1, "unrun": 2}


def test_run_batch_stops_early_on_abort(tmp_path):
    batch = _write_three_experiment_batch()
    counter = {"count": 0}

    def should_abort():
        counter["count"] += 1
        return counter["count"] > 1

    deps = FakeDeps(should_abort=should_abort)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert len(outcome["results"]) == 1
    assert outcome["results"][0]["name"] == "trial-a"
    assert outcome["stopped"] is True
    assert "ESC" in outcome["stop_reason"]
    assert outcome["unrun"] == [{"name": "trial-b", "index": 1},
                                {"name": "trial-c", "index": 1}]
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["aborted"] is True


def test_run_batch_requires_parsed_batch(tmp_path):
    with pytest.raises(TypeError):
        runner.run_batch(None, FakeDeps(), str(tmp_path))


# ---------------------------------------------------------------- Task 3：核对后才算成功、失败分类、停批
def test_found_but_mismatch_is_failure_and_keeps_raw(tmp_path):
    # 「found 即成功」作废：阵容对不上就失败、保留原始包、不写产物
    batch = _write_three_experiment_batch(names=("trial-a",))
    deps = FakeDeps(parse_result=_mismatch_payload())
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    run = outcome["results"][0]
    assert run["status"] != "found"
    assert run["failure_kind"] == "mismatch"
    assert deps.discarded == []
    assert run["raw"] == deps.raw_path and run["raw_kept"] is True
    assert not (tmp_path / "trial-a.json").exists()
    assert any("号格" in problem for problem in run["verify"]["problems"])


def test_two_battles_in_capture_is_other_failure(tmp_path):
    batch = _write_three_experiment_batch(names=("trial-a",))
    deps = FakeDeps(parse_result=_parse_payload(extra_battles=1))
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["results"][0]["failure_kind"] == "other"
    assert "一场" in outcome["results"][0]["reason"]


def test_incomplete_capture_is_other_failure(tmp_path):
    batch = _write_three_experiment_batch(names=("trial-a",))
    deps = FakeDeps(parse_result=_parse_payload(capture_complete=False))
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["results"][0]["failure_kind"] == "other"
    assert "抓包不完整" in outcome["results"][0]["reason"]


def test_inspection_without_battle_is_other_failure(tmp_path):
    # 检查结果里没有战报对象是解析问题，不是阵容错配：按「其他失败」计、不立即停批
    batch = _write_three_experiment_batch(names=("trial-a",))
    payload = _parse_payload()
    payload["inspection"]["battles"] = []
    deps = FakeDeps(parse_result=payload)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["results"][0]["failure_kind"] == "other"
    assert outcome["stopped"] is False


def test_manifest_aborted_only_for_esc(tmp_path):
    # 错配停批写 stopped，不写 aborted（aborted 只表示 ESC 中止）
    batch = _write_three_experiment_batch()
    deps = FakeDeps(parse_result=_mismatch_payload())
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["stopped"] is True
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["stopped"] is True
    assert manifest["aborted"] is False


def test_battle_enter_wait_fail_stops_game(tmp_path):
    # 等「进入战斗」失败时立即判失败：停抓包、保留原始包、不再解析
    batch = _write_three_experiment_batch(names=("trial-a",))
    deps = FakeDeps(state_results={ui_trial.STATE_BATTLE_RUNNING: False})
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    run = outcome["results"][0]
    assert run["failure_kind"] == "other"
    assert "进入战斗" in run["reason"]
    assert not deps._called("parse")
    assert deps._called("stop_capture")
    assert run["raw"] == deps.raw_path


def test_mismatch_stops_batch_immediately(tmp_path):
    batch = _write_three_experiment_batch()
    calls = {"recover": 0}

    def recover():
        calls["recover"] += 1
        return True

    def parse(name, data, ports):
        if name == "trial-a":
            return _mismatch_payload()
        return _parse_payload()

    deps = FakeDeps(parse=parse, recover=recover)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["stopped"] is True
    assert "trial-a" in outcome["stop_reason"] and "核对不通过" in outcome["stop_reason"]
    assert len(outcome["results"]) == 1
    assert outcome["unrun"] == [{"name": "trial-b", "index": 1},
                                {"name": "trial-c", "index": 1}]
    assert calls["recover"] == 1
    # 清场成功要落进清单（规格 4.4：回不去要写明，回去也要记）
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["recover"] is True


def test_recover_failure_recorded_in_manifest(tmp_path):
    # 规格 4.4：停批清场回不去时在清单里写明（recover=False）
    batch = _write_three_experiment_batch(names=("trial-a",))
    outcome = runner.run_batch(batch, FakeDeps(parse_result=_mismatch_payload(),
                                               recover=lambda: False), str(tmp_path))

    assert outcome["stopped"] is True
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["recover"] is False
    assert manifest["stopped"] is True


def test_two_consecutive_other_failures_stop(tmp_path):
    batch = _write_three_experiment_batch()

    def parse(name, data, ports):
        if name == "trial-c":
            return _parse_payload()
        return _nothing_payload()

    deps = FakeDeps(parse=parse)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["stopped"] is True
    assert "连续 2 场" in outcome["stop_reason"]
    assert len(outcome["results"]) == 2
    assert outcome["unrun"] == [{"name": "trial-c", "index": 1}]


def test_success_resets_consecutive_counter(tmp_path):
    batch = _write_three_experiment_batch(names=("trial-a", "trial-b", "trial-c", "trial-d"))

    def parse(name, data, ports):
        if name in ("trial-b", "trial-d"):
            return _parse_payload()
        return _nothing_payload()

    deps = FakeDeps(parse=parse)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["stopped"] is False
    assert [run["failure_kind"] for run in outcome["results"]] == \
        ["other", None, "other", None]
    assert outcome["unrun"] == []


def test_precheck_failure_not_counted(tmp_path):
    # 修复规格 2026-10-25 之后：预检不合法的实验不进游戏、不算「连续其他失败」
    batch = batch_mod.parse_batch({
        "name": "预检批次",
        "experiments": [
            {"name": "trial-a", "left_code": _code(), "right_code": "坏代码"},
            {"name": "trial-b", "left_code": _code(), "right_code": _code((6402,))},
            {"name": "trial-c", "left_code": _code(), "right_code": _code((6402,))},
        ],
    })

    def parse(name, data, ports):
        if name == "trial-b":
            return _nothing_payload()
        return _parse_payload()

    deps = FakeDeps(parse=parse)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["stopped"] is False
    assert [run["failure_kind"] for run in outcome["results"]] == ["other", "other", None]
    assert "代码非法" in outcome["results"][0]["reason"]
    # 第 1 条预检失败不进游戏；后两条正常进游戏
    assert deps.clicker.clicks


def test_mismatch_mid_repeat_stops_and_lists_unrun(tmp_path):
    # 修复规格 2026-10-25 之后：右阵代码要与合成战报一致，第 1 场才会成功
    batch = batch_mod.parse_batch({
        "name": "重复批次",
        "experiments": [{"name": "trial-a", "left_code": _code(), "right_code": _code((6402,)),
                         "repeat": 3}],
    })
    counter = {"count": 0}

    def parse(name, data, ports):
        counter["count"] += 1
        if counter["count"] == 2:
            return _mismatch_payload()
        return _parse_payload()

    outcome = runner.run_batch(batch, FakeDeps(parse=parse), str(tmp_path))

    assert (tmp_path / "trial-a-1.json").exists()
    assert outcome["stopped"] is True
    assert outcome["results"][1]["failure_kind"] == "mismatch"
    assert outcome["unrun"] == [{"name": "trial-a", "index": 3}]


def test_locked_desktop_stops_before_game(tmp_path):
    batch = _write_three_experiment_batch()
    deps = FakeDeps(desktop_locked=lambda: True)
    outcome = runner.run_batch(batch, deps, str(tmp_path))

    assert outcome["stopped"] is True
    assert "锁定" in outcome["stop_reason"]
    assert outcome["results"] == []
    assert outcome["unrun"] == [{"name": "trial-a", "index": 1},
                                {"name": "trial-b", "index": 1},
                                {"name": "trial-c", "index": 1}]
    assert not deps._called("goto_trial_setup")
    assert not deps._called("paste_import")
    # 停批后未执行的实验在清单里状态写「未执行」
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert [entry["status"] for entry in manifest["experiments"]] == ["unrun"] * 3
    assert [entry["status_text"] for entry in manifest["experiments"]] == ["未执行"] * 3
    assert manifest["stop_reason"] == outcome["stop_reason"]
    # 没有提供 recover 时清单写 null（而不是假装清场成功）
    assert manifest["recover"] is None


def test_manifest_has_new_fields(tmp_path):
    batch = batch_mod.parse_batch(_batch_obj(names=("trial-a",), whiteboard=dict(WB),
                                             manual_setup="冥皇卸诛敌不息"))
    outcome = runner.run_batch(batch, FakeDeps(), str(tmp_path))

    assert outcome["stopped"] is False
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    for key in ("whiteboard", "manual_setup", "stopped", "stop_reason", "counts",
                "unrun", "resources_version", "strategy"):
        assert key in manifest
    assert manifest["whiteboard"] == WB
    assert manifest["manual_setup"] == "冥皇卸诛敌不息"
    assert manifest["stopped"] is False
    assert manifest["stop_reason"] is None
    assert manifest["counts"] == {"found": 1, "failed": 0, "unrun": 0}
    assert manifest["unrun"] == []
    run = manifest["experiments"][0]["runs"][0]
    for key in ("failure_kind", "verify", "orientation", "raw"):
        assert key in run
    assert run["failure_kind"] is None and run["orientation"]["left_team"] == 1


# ================================================================ paste（只测参数校验）
def test_paste_defines_three_strategies():
    assert paste.STRATEGIES == ("post_ctrl_v", "wm_char", "foreground_ctrl_v")
    assert paste.VK_CONTROL == 0x11
    assert paste.WM_KEYDOWN == 0x0100 and paste.WM_KEYUP == 0x0101
    assert paste.WM_CHAR == 0x0102


def test_paste_rejects_non_string_clipboard_content():
    for value in (None, 123, b"AQ"):
        with pytest.raises(paste.PasteError) as info:
            paste.set_clipboard_text(value)
        assert "字符串" in str(info.value)


def test_paste_rejects_bad_arguments_before_os_calls():
    with pytest.raises(paste.PasteError):
        paste.import_code(1, (0, 0), "", paste.STRATEGY_POST_CTRL_V)
    with pytest.raises(paste.PasteError) as info:
        paste.import_code(1, (0, 0), "AQ…LEGEND", "不存在的策略")
    assert "粘贴策略" in str(info.value)
    with pytest.raises(paste.PasteError) as info:
        paste.import_code(1, (99999, 0), "AQ…LEGEND", paste.STRATEGY_FOREGROUND_CTRL_V)
    assert "客户区" in str(info.value)


# ================================================================ ui_trial（占位常量）
def test_trial_viewport_matches_expected_size():
    assert ui_trial.VIEWPORT == (960, 560)
    ui_trial.require_trial_viewport((960, 560))
    with pytest.raises(Exception) as info:
        ui_trial.require_trial_viewport((1024, 768))
    assert "960×560" in str(info.value)


def test_trial_coordinates_calibrated_after_m0():
    # M0 真机校准之后（2026-10-26）：坐标都是视口内的真实值，探针文件含全部必需状态
    # 2026-10-26 起 `BATTLE_SKIP`（战斗中「跳过」）是**可选**坐标、M2 才现场校准，
    # 占位不算未校准（`calibration_missing()` 会跳过 `_OPTIONAL_COORDINATES`），所以这里跳过它。
    for name in ui_trial._COORDINATE_NAMES:
        if name in ui_trial._OPTIONAL_COORDINATES:
            continue
        point = getattr(ui_trial, name)
        assert isinstance(point, tuple) and len(point) == 2
        assert all(isinstance(value, int) for value in point)
        assert point != ui_trial.PLACEHOLDER
        assert 0 <= point[0] < 960 and 0 <= point[1] < 560
    assert ui_trial.calibration_missing() == []
    assert ui_trial.is_calibrated() is True
    # 可选坐标也要真的登记在名单与中文标签里（否则现场校准找不到它）
    assert "BATTLE_SKIP" in ui_trial._COORDINATE_NAMES
    assert "BATTLE_SKIP" in ui_trial._COORDINATE_LABELS


def test_trial_calibration_missing_when_probes_absent(tmp_path, monkeypatch):
    # 探针文件读不到时必须报出缺项（run_batch.py 靠它拒绝真机跑批）
    monkeypatch.setattr(ui_trial, "STATE_PROBES", dict(ui_trial.STATE_PROBES))
    ui_trial.load_state_probes(str(tmp_path / "missing.json"))
    missing = ui_trial.calibration_missing()
    for state in ui_trial.REQUIRED_STATES:
        assert any(state in item for item in missing)
    monkeypatch.setattr(ui_trial, "START_BATTLE", ui_trial.PLACEHOLDER)
    assert any("START_BATTLE" in item for item in ui_trial.calibration_missing())
    ui_trial.load_state_probes()


def _pixels(width, height, fill, spots=None):
    """BGRA 自上而下像素；`spots` 为 {(x, y): (r, g, b)} 单点改色。"""
    data = bytearray()
    for _ in range(width * height):
        data.extend((fill[2], fill[1], fill[0], 255))
    for (x, y), (red, green, blue) in (spots or {}).items():
        index = (y * width + x) * 4
        data[index:index + 3] = bytes((blue, green, red))
    return width, height, bytes(data)


def test_match_state_allows_only_one_miss(monkeypatch):
    # M0 交叉验证：按「命中 4 点即算」会把导入框误判成导入失败，默认门槛改为最多错 1 点
    points = [(x, 5, (200, 0, 0), 36, 1) for x in range(1, 9)]
    monkeypatch.setattr(ui_trial, "STATE_PROBES", {"probe": points})
    red = {(x, 5): (200, 0, 0) for x in range(1, 9)}
    seven = dict(red)
    seven.pop((1, 5))
    six = dict(seven)
    six.pop((2, 5))
    for spots, expected in ((red, True), (seven, True), (six, False)):
        pixels = _pixels(10, 10, (0, 0, 0), spots)
        assert ui_trial.match_state(None, "probe", pixels=pixels, offset=(0, 0)) is expected
    assert ui_trial.match_state(None, "nothing", pixels=_pixels(10, 10, (0, 0, 0)),
                                offset=(0, 0)) is None


def test_match_state_uses_block_average(monkeypatch):
    monkeypatch.setattr(ui_trial, "STATE_PROBES", {"probe": [(5, 5, (100, 100, 100), 10, 3)]})
    # 3×3 块里一个噪点不影响平均色太多；整块不同才判不像
    noisy = _pixels(10, 10, (100, 100, 100), {(5, 5): (130, 100, 100)})
    assert ui_trial.match_state(None, "probe", pixels=noisy, offset=(0, 0)) is True
    other = _pixels(10, 10, (0, 0, 0))
    assert ui_trial.match_state(None, "probe", pixels=other, offset=(0, 0)) is False


def _fake_states(monkeypatch, sequence):
    states = list(sequence)

    def current_state(_hwnd, *_args, **_kwargs):
        return states.pop(0) if len(states) > 1 else states[0]

    monkeypatch.setattr(ui_trial, "current_state", current_state)


def test_return_to_setup_steps_back_from_result(monkeypatch):
    _fake_states(monkeypatch, [ui_trial.STATE_BATTLE_RUNNING, ui_trial.STATE_BATTLE_END,
                               ui_trial.STATE_RESULT, ui_trial.STATE_TRIAL_SETUP])
    clicker = FakeClicker()
    assert ui_trial.return_to_setup(None, clicker, timeout=5, sleep=lambda _s: None) is True
    # 战斗中只等不点；战斗结束框、结算面板各点一次确定
    assert clicker.clicks == [ui_trial.BATTLE_END_OK, ui_trial.RESULT_OK]


def test_return_to_setup_closes_import_dialogs(monkeypatch):
    _fake_states(monkeypatch, [ui_trial.STATE_IMPORT_FAILED, ui_trial.STATE_IMPORT_DIALOG,
                               ui_trial.STATE_LINEUP, ui_trial.STATE_TRIAL_SETUP])
    clicker = FakeClicker()
    assert ui_trial.return_to_setup(None, clicker, timeout=5, sleep=lambda _s: None) is True
    assert clicker.clicks == [ui_trial.IMPORT_FAILED_OK, ui_trial.IMPORT_DIALOG_CLOSE,
                              ui_trial.LINEUP_CLOSE]


def test_return_to_setup_hall_raises(monkeypatch):
    _fake_states(monkeypatch, [ui_trial.STATE_HALL])
    with pytest.raises(ui_trial.LeftTrial):
        ui_trial.return_to_setup(None, FakeClicker(), timeout=5, sleep=lambda _s: None)


def test_return_to_setup_transient_hall_is_not_left_trial(monkeypatch):
    # M2 实测：VS 加载过渡里会有一次轮询被认成大厅；只闪一次不算退到大厅
    _fake_states(monkeypatch, [ui_trial.STATE_HALL, None, ui_trial.STATE_BATTLE_RUNNING,
                               ui_trial.STATE_TRIAL_SETUP])
    clicker = FakeClicker()
    assert ui_trial.return_to_setup(None, clicker, timeout=5, sleep=lambda _s: None) is True
    assert clicker.clicks == []


def test_return_to_setup_unknown_screen_times_out_without_clicking(monkeypatch):
    _fake_states(monkeypatch, [None])
    clicker = FakeClicker()
    assert ui_trial.return_to_setup(None, clicker, timeout=0.05, poll=0.01,
                                    sleep=lambda _s: None) is False
    assert clicker.clicks == []


def test_recover_after_abort_reports_hall(monkeypatch):
    _fake_states(monkeypatch, [ui_trial.STATE_HALL])
    lines = []
    assert ui_trial.recover_after_abort(None, FakeClicker(), log=lines.append, timeout=5) is False
    assert any("大厅" in line for line in lines)


def test_left_trial_stops_batch_immediately(tmp_path):
    # 退到大厅（goto 抛 LeftTrial）：本场失败类型 lost，立即停批，后面的实验列入未执行
    batch = _write_three_experiment_batch()

    def goto():
        raise ui_trial.LeftTrial("游戏界面退到了大厅")

    deps = FakeDeps(goto_trial_setup=goto)
    outcome = runner.run_batch(batch, deps, str(tmp_path))
    assert outcome["results"][0]["failure_kind"] == "lost"
    assert outcome["stopped"] is True
    assert "大厅" in outcome["stop_reason"]
    assert outcome["unrun"] == [{"name": "trial-b", "index": 1},
                                {"name": "trial-c", "index": 1}]
    assert not deps._called("paste_import")


# ================================================================ run_batch 入口（修复规格 2026-10-25 之后）
def test_make_base_of_follows_group_chain():
    src = {"dictionary": {"7317": {"raceId": 7317, "groupRaceId": 7315},
                          "7315": {"raceId": 7315, "groupRaceId": 7301},
                          "7301": {"raceId": 7301, "groupRaceId": 0}}}
    assert run_batch_mod.make_base_of(src)(7317) == 7301


def test_confirm_setup_prints_whiteboard_and_reminder():
    lines = []
    ok = run_batch_mod.confirm_setup({"whiteboard": WB, "manual_setup": "冥皇卸诛敌不息"},
                                     input_fn=lambda _prompt: "", print_fn=lines.append)
    text = "\n".join(lines)
    assert ok and "1000000000" in text                       # 数值原样打印
    assert "冥皇卸诛敌不息" in text and "上一批的手动养成改动" in text
    assert "确认游戏里的实际状态与上面一致" in text


def test_confirm_setup_q_cancels():
    assert run_batch_mod.confirm_setup({"whiteboard": None, "manual_setup": ""},
                                       input_fn=lambda _prompt: "q",
                                       print_fn=lambda _line: None) is False
    lines = []
    run_batch_mod.confirm_setup({"whiteboard": None, "manual_setup": ""},
                                input_fn=lambda _prompt: "", print_fn=lines.append)
    text = "\n".join(lines)
    assert "本批不含白板" in text and "无" in text


def test_summary_lines_lists_failures_and_unrun():
    outcome = {"results": [{"name": "x1", "status": "found", "reason": None},
                           {"name": "x2", "status": "failed",
                            "failure_kind": "mismatch",
                            "reason": "左阵 4 号格：预期 7580，战报 无"}],
               "stopped": True, "stop_reason": "x2 阵容错配",
               "unrun": [{"name": "x3", "index": 1}]}
    text = "\n".join(run_batch_mod.summary_lines(outcome))
    assert "停批" in text and "x2 阵容错配" in text and "x3" in text
    assert "成功 1 场" in text and "失败 1 场" in text and "未执行 1 场" in text


def test_summary_lines_output_dir():
    outcome = {"results": [], "stopped": False, "stop_reason": None, "unrun": []}
    text = "\n".join(run_batch_mod.summary_lines(outcome, "output/精灵试用/auto/x"))
    assert "产物目录" in text and "output/精灵试用/auto/x" in text
    assert "没有停批" in text


def test_dry_run_does_not_load_resources(monkeypatch, tmp_path):
    def _boom(*_args, **_kwargs):
        raise AssertionError("--dry-run 不应加载官方资源")

    monkeypatch.setattr(run_batch_mod, "fetch_all", _boom)
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(_batch_obj(), ensure_ascii=False), encoding="utf-8")
    code = run_batch_mod.main(["--batch", str(path), "--out", str(tmp_path / "out"),
                               "--dry-run"])
    assert code == 0


def test_system_helpers_return_bool_and_never_raise():
    # 防睡眠/锁屏检测的封装：本机是否有窗口都不该抛异常；返回布尔供 runner 判定
    assert isinstance(system_mod.keep_awake(), bool)
    assert isinstance(system_mod.allow_sleep(), bool)
    assert isinstance(system_mod.desktop_locked(), bool)


def test_cache_default_is_repo_root_cache():
    # 默认与 roster_main.py 等入口共用仓库根下的 cache/，避免首次运行重新联网下载全部资源
    expected = os.path.join(ROOT, "cache")
    assert run_batch_mod._build_parser().parse_args(["--batch", "x.json", "--out", "o"]).cache \
        == expected
    assert run_batch_mod._resolve_cache(None) == expected
    assert run_batch_mod._resolve_cache("cache") == os.path.abspath(expected)


def test_clicker_refreshes_stale_target(monkeypatch):
    """目标子窗口失效时，Clicker 按顶层窗口重新找 CEF 窗口再投递（2026-10-26 批次 1 卡死）。"""
    from tools.arena_rank import ui as arena_ui
    posted = []
    monkeypatch.setattr(arena_ui, "background_activate", lambda _h: None)
    monkeypatch.setattr(arena_ui, "find_cef_target", lambda top: 222)

    class _User32(object):
        def IsWindow(self, h):
            return h == 222

        def PostMessageW(self, h, *_a):
            posted.append(h)
            return 1

    monkeypatch.setattr(arena_ui, "user32", _User32())
    clicker = arena_ui.Clicker(111, top=999)
    clicker.click(10, 10, settle=0)
    assert clicker.target == 222
    assert set(posted) == {222}
    # 不给顶层窗口时保持旧行为
    plain = arena_ui.Clicker(111)
    assert plain.refresh() == 111
