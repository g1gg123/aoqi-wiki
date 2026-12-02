# -*- coding: utf-8 -*-
"""`tools/regen_trial_inputs.py` 的口径层测试。

只测纯函数（参数拼接、插件差异、面板合并、重识别判据）：**不跑 `battle_sim_main.py`、
不读官方资源、不碰真实语料**。真实 regen 与四套试用基线见
`docs/research/2026-11-09-第十八轮-工具离线项-实现说明.md`。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import regen_trial_inputs as regen          # noqa: E402


def _unit(uid, plugins=()):
    return {"uid": uid, "name": "单位 " + uid, "plugins": list(plugins)}


def _input(units, templates=None, panels=None, ops=None):
    """最小输入骨架：units + sources.trial_template / unit_panels / unit_plugins。"""
    sources = {}
    if templates is not None:
        sources["trial_template"] = {uid: {"template": number} for uid, number in templates.items()}
    if panels is not None:
        sources["unit_panels"] = panels
    if ops is not None:
        sources["unit_plugins"] = [{"uid": uid, "op": op, "plugin": plugin}
                                   for uid, op, plugin in ops]
    return {"units": units, "sources": sources}


# ---------------------------------------------------------------------------
# 重识别判据（2026-11-09 第十八轮 H10）
# ---------------------------------------------------------------------------

def test_unit_templates_reads_template_number_and_skips_malformed():
    data = _input([], templates={"0:3389": 3})
    data["sources"]["trial_template"]["1:9"] = "坏数据"
    assert regen.unit_templates(data) == {"0:3389": 3}


def test_reidentified_when_old_input_had_no_template_record():
    """旧输入没记账、新装配有 ⇒ 当时没识别（天觉 7573 在第十轮之前就是这种）。"""
    old = _input([_unit("0:3389")], templates={})
    new = _input([_unit("0:3389")], templates={"0:3389": 3})
    assert regen.reidentified_units(old, new) == {"0:3389": [None, 3]}


def test_reidentified_when_template_number_changed():
    old = _input([_unit("0:3384")], templates={"0:3384": 5})
    new = _input([_unit("0:3384")], templates={"0:3384": 3})
    assert regen.reidentified_units(old, new) == {"0:3384": [5, 3]}


def test_not_reidentified_when_template_stable_or_missing_on_new_side():
    """模板号相同、或新装配没有模板记账（不是按模板装配的单位）⇒ 不算重识别。"""
    old = _input([_unit("0:1"), _unit("0:2")], templates={"0:1": 3})
    new = _input([_unit("0:1"), _unit("0:2")], templates={"0:1": 3})
    assert regen.reidentified_units(old, new) == {}
    old2 = _input([_unit("0:2")], templates={"0:2": 3})
    new2 = _input([_unit("0:2")], templates={})
    assert regen.reidentified_units(old2, new2) == {}


# ---------------------------------------------------------------------------
# `_plugin_args`：手工增减 vs 装配换代
# ---------------------------------------------------------------------------

def test_plugin_args_keeps_removing_extra_plugin_for_stable_unit():
    """模板没变的单位：新装配多出的养成插件仍按「试用时手工删过」补成删除参数（旧行为锁）。"""
    old = _input([_unit("0:1", ["星神:诛敌不息"])], templates={"0:1": 3})
    new = _input([_unit("0:1", ["星神:诛敌不息", "星神:神圣守护"])], templates={"0:1": 3})
    assert regen._plugin_args(old, new) == ["--unit-plugin", "0:1=-星神:神圣守护"]


def test_plugin_args_keeps_adding_plugin_missing_in_new_assembly():
    """模板没变的单位：新装配少的养成插件仍补成「加上」参数（旧行为锁）。"""
    old = _input([_unit("0:1", ["星神:气贯星河"])], templates={"0:1": 3})
    new = _input([_unit("0:1")], templates={"0:1": 3})
    assert regen._plugin_args(old, new) == ["--unit-plugin", "0:1=星神:气贯星河"]


def test_plugin_args_does_not_strip_template_stargods_of_reidentified_unit():
    """H10 的核心锁：重识别单位两个方向都不猜 ⇒ 模板星神留在新装配里。

    对应真实缺口：7573 换成模板 3 后新装配有 `星神:气贯星河`/`星神:神圣守护`，
    旧输入没有 ⇒ 旧版工具会生成两条 `-星神:…` 把它们删掉。
    """
    old = _input([_unit("0:3389")], templates={})
    new = _input([_unit("0:3389", ["星神:气贯星河", "星神:神圣守护"])], templates={"0:3389": 3})
    assert regen._plugin_args(old, new) == []
    # 反方向同样不补：重识别单位在新装配里少的插件不当「手工加过」
    old2 = _input([_unit("0:3389", ["星神:气贯星河"])], templates={"0:3389": 5})
    new2 = _input([_unit("0:3389")], templates={"0:3389": 3})
    assert regen._plugin_args(old2, new2) == []


def test_unit_plugin_ops_reads_only_valid_records():
    data = _input([], ops=[("0:3306", "remove", "星神:诛敌不息"), ("0:1", "add", "星神:气贯星河")])
    data["sources"]["unit_plugins"].append({"uid": "0:2", "op": "坏", "plugin": "星神:x"})
    data["sources"]["unit_plugins"].append("坏数据")
    assert regen.unit_plugin_ops(data) == {("0:3306", "星神:诛敌不息"): "remove",
                                           ("0:1", "星神:气贯星河"): "add"}
    assert regen.unit_plugin_ops({}) == {}


def test_recorded_manual_removal_wins_even_for_reidentified_unit():
    """旧输入自己记了 remove ⇒ 照旧删，**不因重识别而放过**。

    对应真实场次 `10-05-anmoyan`（末炎 0:3306）与 `10-05-siling`（死令 0:3382）：
    这两个输入整体没有 `trial_template` 记账（2026-10-05 装配），旧版工具靠差异推出
    `-星神:诛敌不息`；若只按「重识别就不猜」处理，会把用户手工卸下的诛敌不息装回去。
    """
    old = _input([_unit("0:3306")], templates={},
                 ops=[("0:3306", "remove", "星神:诛敌不息")])
    new = _input([_unit("0:3306", ["星神:诛敌不息", "星神:气贯星河"])], templates={"0:3306": 3})
    # 记过 remove 的照旧删；没记过的气贯星河仍按「重识别」保留
    assert regen._plugin_args(old, new) == ["--unit-plugin", "0:3306=-星神:诛敌不息"]


def test_recorded_manual_add_wins_even_for_reidentified_unit():
    old = _input([_unit("0:1", ["星神:气贯星河"])], templates={},
                 ops=[("0:1", "add", "星神:气贯星河")])
    new = _input([_unit("0:1")], templates={"0:1": 3})
    assert regen._plugin_args(old, new) == ["--unit-plugin", "0:1=星神:气贯星河"]


def test_plugin_args_rollback_flag_restores_old_behaviour():
    """`refill_template_stargods=False`（命令行 `--no-refill-template-stargods`）＝补回前的口径。"""
    old = _input([_unit("0:3389")], templates={})
    new = _input([_unit("0:3389", ["星神:气贯星河", "星神:神圣守护"])], templates={"0:3389": 3})
    assert regen._plugin_args(old, new, refill_template_stargods=False) == [
        "--unit-plugin", "0:3389=-星神:气贯星河",
        "--unit-plugin", "0:3389=-星神:神圣守护"]
    # 旧输入记过的手工增减仍然优先（回退只影响「没记账的重识别单位」）
    old2 = _input([_unit("0:1")], templates={}, ops=[("0:1", "remove", "星神:诛敌不息")])
    new2 = _input([_unit("0:1", ["星神:诛敌不息"])], templates={"0:1": 3})
    assert regen._plugin_args(old2, new2, refill_template_stargods=False) == [
        "--unit-plugin", "0:1=-星神:诛敌不息"]


def test_plugin_args_ignores_non_progression_plugins():
    """不是 星神:/元魂:/星轮: 前缀的插件不生成参数（精灵技能插件不是养成插件）。"""
    old = _input([_unit("0:1")], templates={"0:1": 3})
    new = _input([_unit("0:1", ["精灵:7573:路因加德"])], templates={"0:1": 3})
    assert regen._plugin_args(old, new) == []


def test_plugin_args_skips_unit_missing_on_new_side():
    old = _input([_unit("0:9", ["星神:气贯星河"])], templates={"0:9": 3})
    new = _input([_unit("0:1")], templates={"0:1": 3})
    assert regen._plugin_args(old, new) == []


def test_plugin_args_combines_both_directions_across_units():
    """多单位时参数顺序稳定（按单位出现顺序、插件名排序），可复跑。"""
    old = _input([_unit("0:1", ["星神:诛敌不息"]), _unit("0:2")],
                 templates={"0:1": 3, "0:2": 5})
    new = _input([_unit("0:1", ["星神:诛敌不息", "星神:神圣守护"]), _unit("0:2", ["星神:气贯星河"])],
                 templates={"0:1": 3, "0:2": 5})
    assert regen._plugin_args(old, new) == [
        "--unit-plugin", "0:1=-星神:神圣守护",
        "--unit-plugin", "0:2=-星神:气贯星河"]


# ---------------------------------------------------------------------------
# 参数拼接与覆盖表（既有口径，一起锁住）
# ---------------------------------------------------------------------------

def test_override_args_and_merge_prefers_override():
    overrides = regen.override_args("f21-f3-c")
    assert overrides == ["--unit-plugin", "0:3384=-星神:气贯星河",
                         "--unit-plugin", "1:3384=-星神:气贯星河"]
    merged, notes = regen.merge_plugin_args(overrides, ["--unit-plugin", "0:3384=星神:气贯星河"])
    assert merged == overrides
    assert notes and "覆盖表" in notes[0]


def test_merge_plugin_args_dedupes_same_direction():
    merged, notes = regen.merge_plugin_args(["--unit-plugin", "0:1=星神:气贯星河"],
                                            ["--unit-plugin", "0:1=星神:气贯星河"])
    assert merged == ["--unit-plugin", "0:1=星神:气贯星河"]
    assert notes == []


def test_merge_unit_panels_overrides_same_uid_and_keeps_others():
    old = [{"uid": "1:10001", "panel": {"超物攻": 1, "生命": 2}},
           {"uid": "0:1", "panel": {"超物攻": 9}}]
    merged = regen.merge_unit_panels(old, "1:10001", {"超物攻": 100000})
    assert merged == [{"uid": "1:10001", "panel": {"超物攻": 100000, "生命": 2}},
                      {"uid": "0:1", "panel": {"超物攻": 9}}]
    assert old[0]["panel"]["超物攻"] == 1          # 不改入参


def test_parse_plugin_arg_and_errors():
    assert regen.parse_plugin_arg("0:3384=-星神:气贯星河") == ("0:3384", "remove", "星神:气贯星河")
    assert regen.parse_plugin_arg("1:3384=星神:气贯星河") == ("1:3384", "add", "星神:气贯星河")
    with pytest.raises(ValueError):
        regen.parse_plugin_arg("坏写法")
    with pytest.raises(ValueError):
        regen.split_plugin_args(["--unit-plugin", "0:1=星神:x", "多余"])


def test_affix_reads_my_side_only():
    assert regen._affix({"scene": {"formation_affix": {"0": 8, "1": 3}}}) == "8"
    assert regen._affix({}) == "0"


# ---------------------------------------------------------------------------
# 阵型加成还原（Wave3 Stage 4.2）：旧输入丢档时用试用记录里的阵型代码补
# ---------------------------------------------------------------------------

def _code(affix):
    from aoqi_client.formation_code import encode

    return encode({"v": 0, "ps": [{"p": 4, "r": 7395}],
                   "sc": {"h": {"i": 0}, "p": {"i": 0}}, "a": affix, "i": 17})


def test_affix_args_uses_manifest_codes_when_old_input_lost_affix(tmp_path):
    """l3tg-a1-1/2 的现场形状：旧输入 `{"0": null, "1": 0}`，manifest 两侧都是 1 档。"""
    inspection = tmp_path / "l3-next-b1-rest2" / "l3tg-a1-1.json"
    inspection.parent.mkdir()
    inspection.write_text("{}", encoding="utf-8")
    (inspection.parent / "manifest.json").write_text(json.dumps({"experiments": [
        {"name": "l3tg-a1", "left_code": _code(1), "right_code": _code(1),
         "runs": [{"name": "l3tg-a1-1"}, {"name": "l3tg-a1-2"}]}]}, ensure_ascii=False),
        encoding="utf-8")
    old = {"scene": {"formation_affix": {"0": None, "1": 0}}}
    args, detail = regen.affix_args(old, "l3tg-a1-2", str(inspection))
    assert args == ["--affix", "1", "--right-affix", "1"]
    assert detail["left"] == 1 and detail["right"] == 1
    assert detail["left_source"] == detail["right_source"] == "试用记录"
    assert detail["evidence"] == "manifest"


def test_affix_args_uses_batch_sheet_for_left_zero_right_one(tmp_path, monkeypatch):
    """l3w1n-7056 的形状：批次单里左 0 右 1（没有 manifest 时按实验名前缀取）。"""
    monkeypatch.setattr(regen, "TRIAL_BATCH_DIR", str(tmp_path))
    monkeypatch.setattr(regen, "_TRIAL_BATCH_CACHE", None)
    (tmp_path / "2026-10-31-l3-next-w1-7056.json").write_text(json.dumps({"experiments": [
        {"name": "l3w1n-7056", "left_code": _code(0), "right_code": _code(1)}]}),
        encoding="utf-8")
    args, detail = regen.affix_args(
        {"scene": {"formation_affix": {"0": None, "1": 0}}}, "l3w1n-7056-1", None)
    assert args == ["--affix", "0", "--right-affix", "1"]
    assert detail["right_source"] == "试用记录" and detail["evidence"] == "batch"


def test_affix_args_keeps_explicit_nonzero_old_affix(tmp_path):
    """旧输入自己写死的非 0 档位（显式配置）不被记录覆盖。"""
    args, detail = regen.affix_args(
        {"scene": {"formation_affix": {"0": 8, "1": 0}}}, "没有记录的场次", None)
    assert args == ["--affix", "8"]
    assert detail["left_source"] == "旧输入"


def test_affix_args_without_evidence_keeps_zero_and_no_right_affix():
    """68 场历史口径：没有记录、旧输入是 0 ⇒ 只传 `--affix 0`（不写右阵加成）。"""
    args, detail = regen.affix_args(
        {"scene": {"formation_affix": {"0": 0, "1": 0}}}, "f21-e13", None)
    assert args == ["--affix", "0"]
    assert detail == {"left": 0, "left_source": "默认", "right": 0,
                      "right_source": "默认", "evidence": None, "evidence_file": None}
