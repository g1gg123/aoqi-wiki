"""伤害残差归类工具（合成数据）。

只造 tmp_path 下的目录与 JSONL，不读真实回归输出。
统计口径一节用 aoqi_sim.residuals 自带的等价实现与硬编码期望对照。
"""
import json
import os

import pytest

from aoqi_sim import residuals
from tools import damage_residuals

CATEGORY_KEYS = [key for key, _ in residuals.CATEGORIES]


def sample(**kw):
    """合成一个伤害样本。"""
    s = {
        "actual": 100,
        "predicted": 100.0,
        "actor": "0:1",
        "actor_race": 7001,
        "actor_name": "甲",
        "target": "1:1",
        "target_race": 7002,
        "target_name": "乙",
        "skill_id": 1001,
        "skill_kind": "normal",
        "critical": False,
        "block": False,
        "round": 1,
        "action_index": 1,
        "segment": 0,
        "notes": [],
        "components": {"multiplier": 1.0},
        "skip": None,
    }
    s.update(kw)
    return s


def write_case(root, name, samples, bad_lines=()):
    """在 <root>/<name>/damage-samples.jsonl 写若干样本（可夹杂坏行）。"""
    path = root / name
    path.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(s, ensure_ascii=False) for s in samples]
    lines += list(bad_lines)
    (path / "damage-samples.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------- 类别与优先级

def test_ratio_factors_deduped_sorted_and_without_one():
    """系数表去重、按数值排序、排除 1.0。"""
    assert list(residuals.RATIO_FACTORS) == sorted(set(residuals.RATIO_FACTORS))
    assert 1.0 not in residuals.RATIO_FACTORS
    assert len(residuals.RATIO_FACTORS) == 19
    for f in (0.25, 0.76, 1.3125, 3.0):
        assert f in residuals.RATIO_FACTORS


def test_classify_hits_all_seven_categories():
    """7 个类别各命中一个样本，说明文字按规格。"""
    cases = [
        ("self_hit", sample(actor="0:1", target="0:1", actual=101, predicted=100.0, components=None)),
        ("rounding", sample(actual=103, predicted=100.0, components=None)),
        ("break_multiple", sample(actual=2200, predicted=1000.0, components={"multiplier": 4.0})),
        ("ratio_factor", sample(actual=105, predicted=100.0, components=None)),
        ("round_amount", sample(actual=11000, predicted=1000.0, components=None)),
        ("range_near", sample(actual=204, predicted=100.0, range=[100, 200], components=None)),
        ("unexplained", sample(actual=10000, predicted=3700.0, components=None)),
    ]
    got = {}
    for expected, s in cases:
        key, text = residuals.classify(s)
        assert key == expected, (expected, key, text)
        got[expected] = text
    assert sorted(got) == sorted(CATEGORY_KEYS)
    assert got["self_hit"] == "出手方与受击方相同（反弹、混乱或来源记错）"
    assert got["rounding"] == "差 3"
    assert "k=3" in got["break_multiple"] and "倍率百分数" in got["break_multiple"]
    assert "1.05" in got["ratio_factor"] and "候选" in got["ratio_factor"]
    assert got["round_amount"] == "差 10000（整千），疑似未建模固伤/瞬杀/毁灭伤害"
    assert got["range_near"] == "在区间外 4（区间宽 100）"
    assert got["unexplained"] == "差 6300，比值 2.7027"


def test_classify_priority_self_hit_before_rounding():
    """出手方与受击方相同且只差 1：先判自己打自己。"""
    key, _ = residuals.classify(sample(actor="0:9", target="0:9", actual=101,
                                       predicted=100.0, components=None))
    assert key == "self_hit"


def test_classify_priority_rounding_before_break_multiple():
    """差 3 同时是倍率百分数 3 的整数倍：取取整误差。"""
    key, text = residuals.classify(sample(actual=103, predicted=100.0,
                                          components={"multiplier": 0.03}))
    assert key == "rounding" and text == "差 3"


def test_classify_break_multiple_only_within_five_multiples():
    """k=6 超出 1~5，不算倍率整数倍差。"""
    key, _ = residuals.classify(sample(actual=1600, predicted=1000.0,
                                       components={"multiplier": 1.0}))
    assert key == "unexplained"


def test_sample_metrics_and_assist_fields():
    """辅助字段：diff_over_pct 保留 4 位、nearest_factor 取最接近的系数。"""
    m = residuals.sample_metrics(sample(actual=150, predicted=100.0,
                                        components={"multiplier": 2.0}))
    assert m["diff"] == 50
    assert m["ratio"] == pytest.approx(1.5)
    assert m["pct"] == 200
    assert m["diff_over_pct"] == 0.25
    assert m["nearest_factor"][0] == 1.5
    assert m["nearest_factor"][1] == pytest.approx(0.0)

    m = residuals.sample_metrics(sample(actual=147, predicted=100.0,
                                        components={"multiplier": 2.0}))
    assert m["ratio"] == pytest.approx(1.47)
    assert m["nearest_factor"][0] == 1.5
    assert m["nearest_factor"][1] == pytest.approx(0.03)
    assert m["diff_over_pct"] == 0.235


def test_sample_status_four_kinds():
    """四种样本状态：跳过 / 逐点相等 / 落在区间 / 不一致。"""
    assert residuals.sample_status({"actual": 1, "predicted": 1.0}) == "exact"
    assert residuals.sample_status({"actual": 1, "predicted": 1.4}) == "exact"
    assert residuals.sample_status({"actual": 5, "predicted": 1.0, "range": [4, 6]}) == "in_range"
    assert residuals.sample_status({"actual": 5, "predicted": 1.0}) == "mismatch"
    assert residuals.sample_status({"actual": 5, "predicted": None}) == "skip"
    assert residuals.sample_status({"actual": 5, "predicted": 1.0, "skip": "闪避"}) == "skip"
    assert residuals.skip_reason({"actual": 5, "predicted": None}) == "无预测值"
    assert residuals.skip_reason({"actual": 5, "predicted": 1.0, "skip": "缺少面板"}) == "缺少面板"
    assert residuals.skip_reason({"actual": 5, "predicted": 1.0}) is None


# ------------------------------------------------------------------ 统计口径

def test_totals_match_damage_totals():
    """逐点相等 / 样本数 / 逐点相等或落在区间 与等价口径硬编码期望一致（等价口径独立复算）。"""
    samples = [
        {"actual": 100, "predicted": 100.0},
        {"actual": 200, "predicted": 100.0, "range": [150, 250]},
        {"actual": 300, "predicted": 100.0},
        {"actual": 400, "predicted": 100.0, "skip": "缺少面板"},
        {"actual": 500, "predicted": None},
        {"actual": 100, "predicted": 100.4},
        {"actual": 100, "predicted": 200.0, "range": [300, 400]},
    ]
    entries = [("场次一", s) for s in samples]
    t = residuals.totals(entries)
    # 等价口径独立复算（原 damage_totals 已移除）：跳过 skip 非空或 predicted 为 None；
    # 逐点相等 abs(actual-predicted)<0.5；fit = exact 或 actual 落在 range 内
    ok = cnt = fit = 0
    for s in samples:
        if s.get("predicted") is None or s.get("skip"):
            continue
        cnt += 1
        exact = abs(s["actual"] - s["predicted"]) < 0.5
        ok += exact
        rng = s.get("range")
        if exact or (rng is not None and rng[0] <= s["actual"] <= rng[1]):
            fit += 1
    assert (t["exact"], t["checked"], t["fit"]) == (ok, cnt, fit)
    assert t["samples"] == 7
    assert t["skipped"] == 2
    assert t["in_range"] == 1
    assert t["mismatch"] == 2
    assert t["exact"] == 2 and t["checked"] == 5 and t["fit"] == 3
    assert residuals.skip_reason_counts(entries) == {"缺少面板": 1, "无预测值": 1}


def test_per_case_counts():
    """每场统计与总数加总一致。"""
    entries = [
        ("场次一", {"actual": 100, "predicted": 100.0}),
        ("场次一", {"actual": 300, "predicted": 100.0}),
        ("场次二", {"actual": 200, "predicted": 100.0, "range": [150, 250]}),
        ("场次二", {"actual": 400, "predicted": 100.0, "skip": "缺少面板"}),
    ]
    per = residuals.per_case(entries)
    assert per["场次一"] == {"exact": 1, "checked": 2, "fit": 1, "mismatch": 1, "skipped": 0}
    assert per["场次二"] == {"exact": 0, "checked": 1, "fit": 1, "mismatch": 0, "skipped": 1}
    assert sorted(per) == ["场次一", "场次二"]


def test_missing_fields_do_not_raise():
    """缺 components / range / multiplier / actual 都不抛异常。"""
    assert residuals.sample_status({}) == "skip"
    assert residuals.skip_reason({}) == "无预测值"
    assert residuals.skip_reason({"actual": None, "predicted": 100.0}) == "无实际伤害"
    assert residuals.sample_status({"actual": None, "predicted": 100.0}) == "skip"

    s = {"actual": 100, "predicted": 50.0}
    key, _ = residuals.classify(s)
    assert key in CATEGORY_KEYS
    m = residuals.sample_metrics(s)
    assert m["pct"] is None and m["diff_over_pct"] is None
    assert m["ratio"] == 2.0 and m["nearest_factor"][0] == 2.0

    zero = residuals.sample_metrics({"actual": 10, "predicted": 0.0})
    assert zero["ratio"] is None and zero["nearest_factor"] is None
    assert residuals.sample_metrics({"actual": 10, "predicted": 5.0, "range": "坏值"})["diff"] == 5

    # 非列表的 range 与字符串 notes 也不许抛异常
    key, text = residuals.classify({"actual": 10, "predicted": 5.0, "range": 3, "notes": "说明"})
    assert key == "ratio_factor" and text
    cats = residuals.mismatch_categories([("场次一", {"actual": 10, "predicted": 5.0, "notes": "说明"})])
    assert cats["ratio_factor"]["count"] == 1
    assert cats["ratio_factor"]["groups"][0]["examples"][0]["notes"] == ["说明"]


# ---------------------------------------------------------------------- 归组

def test_mismatch_groups_fields_and_examples():
    """不一致样本按 类别 → (出手方名, 受击方名, 技能号) 归组，示例最多 3 个。"""
    entries = [
        ("t1", sample(actual=101, predicted=100.0, components=None)),
        ("t2", sample(actual=102, predicted=100.0, components=None, critical=True)),
        ("t3", sample(actual=103, predicted=100.0, components=None)),
        ("t4", sample(actual=103, predicted=100.0, components=None)),
        ("t1", sample(actor="0:2", actor_name="丙", target="1:2", target_name="丁",
                      actual=11000, predicted=1000.0, components=None)),
        ("t2", sample(actual=100, predicted=100.0, skip="缺少面板")),
    ]
    cats = residuals.mismatch_categories(entries)
    assert sorted(cats) == sorted(CATEGORY_KEYS)
    assert cats["self_hit"]["count"] == 0 and cats["self_hit"]["groups"] == []
    assert cats["rounding"]["name"] == "取整误差"
    assert cats["rounding"]["count"] == 4
    g = cats["rounding"]["groups"][0]
    assert (g["actor"], g["target"], g["skill_id"]) == ("甲", "乙", 1001)
    assert g["count"] == 4
    assert g["cases"] == ["t1", "t2", "t3", "t4"]
    assert g["diff_min"] == 1 and g["diff_max"] == 3
    assert g["ratio_min"] == pytest.approx(1.01) and g["ratio_max"] == pytest.approx(1.03)
    assert g["critical"] == 1 and g["block"] == 0
    assert len(g["examples"]) == 3
    ex = g["examples"][0]
    assert ex["case"] == "t1" and ex["round"] == 1 and ex["action_index"] == 1
    assert ex["segment"] == 0 and ex["actual"] == 101 and ex["predicted"] == 100.0
    assert ex["diff"] == 1 and ex["ratio"] == pytest.approx(1.01) and ex["notes"] == []
    assert ex["diff_over_pct"] is None
    # 1.0 不在系数表里，所以比值 1.01 的最近系数是 1.05
    assert ex["nearest_factor"] == [1.05, pytest.approx(0.04)]

    assert cats["round_amount"]["count"] == 1
    g2 = cats["round_amount"]["groups"][0]
    assert (g2["actor"], g2["target"]) == ("丙", "丁")
    assert g2["diff_min"] == g2["diff_max"] == 10000
    assert g2["cases"] == ["t1"]


def test_mismatch_samples_have_assist_fields():
    """每个不一致样本都有 diff_over_pct 与 nearest_factor 两个辅助字段。"""
    entries = [
        ("场次一", sample(actual=105, predicted=100.0, components={"multiplier": 2.0})),
        ("场次一", sample(actual=147, predicted=100.0, components={"multiplier": 2.0},
                          notes=["甲", "乙", "丙", "丁"])),
        ("场次一", sample(actual=103, predicted=100.0, components={"multiplier": 1.0})),
        ("场次一", sample(actual=100, predicted=100.0, skip="缺少面板")),
    ]
    rows = residuals.mismatch_samples(entries)
    assert [r["category"] for r in rows] == ["ratio_factor", "unexplained", "rounding"]
    assert rows[0]["category_name"] == "固定系数" and rows[0]["reason"]
    assert rows[0]["diff"] == 5 and rows[0]["ratio"] == pytest.approx(1.05)
    assert rows[0]["diff_over_pct"] == 0.025
    assert rows[0]["nearest_factor"] == [1.05, pytest.approx(0.0)]
    assert rows[1]["diff_over_pct"] == 0.235
    assert rows[1]["nearest_factor"] == [1.5, pytest.approx(0.03)]
    assert rows[1]["notes"] == ["甲", "乙", "丙"] and rows[1]["case"] == "场次一"
    assert rows[2]["diff_over_pct"] == 0.03
    assert rows[2]["nearest_factor"] == [1.05, pytest.approx(0.02)]


def test_groups_sorted_by_count_then_actor():
    """组按样本数降序、再按出手方名升序。"""
    entries = [
        ("场次一", sample(actor_name="b", actual=101, predicted=100.0, components=None)),
        ("场次一", sample(actor_name="a", actual=101, predicted=100.0, components=None)),
        ("场次一", sample(actor_name="c", actual=101, predicted=100.0, components=None)),
        ("场次一", sample(actor_name="c", actual=101, predicted=100.0, components=None)),
    ]
    groups = residuals.mismatch_categories(entries)["rounding"]["groups"]
    assert [(g["actor"], g["count"]) for g in groups] == [("c", 2), ("a", 1), ("b", 1)]


def test_skip_groups_tree_and_case_list_limit():
    """跳过按 原因 → 出手方 → 受击方 归组，场次最多列 10 个另记总场次数。"""
    entries = []
    for i in range(12):
        entries.append(("场次%02d" % i, sample(actor_name="甲", target_name="乙",
                                               actual=100, predicted=100.0, skip="缺少面板")))
    entries.append(("场次00", sample(actor_name="甲", target_name="丙",
                                    actual=100, predicted=100.0, skip="缺少面板")))
    entries.append(("场次00", sample(actor_name="甲", target_name="乙",
                                    actual=100, predicted=None)))
    groups = residuals.skip_groups(entries)
    assert set(groups) == {"缺少面板", "无预测值"}
    top = groups["缺少面板"][0]
    assert (top["actor"], top["target"]) == ("甲", "乙")
    assert top["count"] == 12 and top["case_count"] == 12 and len(top["cases"]) == 10
    assert top["cases"] == sorted(top["cases"])
    assert groups["缺少面板"][1]["count"] == 1 and groups["缺少面板"][1]["target"] == "丙"
    assert (groups["无预测值"][0]["actor"], groups["无预测值"][0]["target"]) == ("甲", "乙")


def test_build_report_structure_and_markdown():
    """报告结构与 Markdown（含管道符替换与 top 截断）。"""
    entries = [
        ("场次一", sample(actor_name="甲|乙", actual=101, predicted=100.0, components=None)),
        ("场次二", sample(actor_name="丙", actual=101, predicted=100.0, components=None)),
        ("场次一", sample(actual=100, predicted=100.0, skip="缺少面板")),
        ("场次二", sample(actual=100, predicted=None)),
    ]
    report = residuals.build_report(entries, ["场次一", "场次二"], ["缺样本场次"],
                                    [{"case": "场次一", "line": 9, "reason": "JSON 解析失败"}], "相对目录")
    assert report["root"] == os.path.abspath("相对目录")
    assert report["cases"] == 2
    assert report["missing_cases"] == ["缺样本场次"]
    assert report["bad_lines"] == [{"case": "场次一", "line": 9, "reason": "JSON 解析失败"}]
    assert sorted(report["categories"]) == sorted(CATEGORY_KEYS)
    assert set(report["per_case"]["场次一"]) == {"exact", "checked", "fit", "mismatch", "skipped"}
    assert report["skip_reasons"] == {"缺少面板": 1, "无预测值": 1}
    assert report["totals"]["samples"] == 4 and report["totals"]["mismatch"] == 2
    assert len(report["mismatches"]) == 2
    for row in report["mismatches"]:
        assert row["diff_over_pct"] is None and row["nearest_factor"] is not None
        assert row["category"] == "rounding"

    md = residuals.render_markdown(report, top=1)
    assert md.startswith("# 伤害残差归类")
    for key, name in residuals.CATEGORIES:
        assert "## %s（%s）" % (name, key) in md
    assert "共 2 组" in md and "只列前 1 组" in md
    assert "（无）" in md
    assert "跳过样本归组" in md and "缺少面板" in md

    md_all = residuals.render_markdown(report, top=10)
    assert "甲/乙" in md_all and "甲|乙" not in md_all
    assert "丙" in md_all and "只列前 1 组" not in md_all


# -------------------------------------------------------------------- 读目录

def test_read_cases_missing_file_and_bad_lines(tmp_path):
    """缺 damage-samples.jsonl 的场次进 missing_cases；坏行进 bad_lines。"""
    root = tmp_path / "regress"
    write_case(root, "场次一", [sample(), sample(actual=300, predicted=100.0)],
               bad_lines=["", "{不是 JSON", "123"])
    (root / "缺样本的场次").mkdir(parents=True)
    (root / "summary.json").write_text("{}", encoding="utf-8")

    entries, cases, missing, bad_lines = damage_residuals.read_cases(str(root))
    assert cases == ["场次一"]
    assert missing == ["缺样本的场次"]
    assert len(entries) == 2 and entries[0][0] == "场次一"
    assert [b["line"] for b in bad_lines] == [4, 5]
    assert all(b["case"] == "场次一" for b in bad_lines)
    assert "JSON" in bad_lines[0]["reason"] and "对象" in bad_lines[1]["reason"]


def test_main_writes_json_and_markdown(tmp_path, capsys):
    """命令行：两场 + 一场缺样本文件，两个输出文件都能读回。"""
    root = tmp_path / "regress"
    write_case(root, "场次一", [
        sample(),
        sample(actual=103, predicted=100.0, components=None),
        sample(actual=100, predicted=100.0, skip="缺少面板"),
    ])
    write_case(root, "场次二", [
        sample(actual=200, predicted=100.0, range=[150, 250]),
        sample(actual=2200, predicted=1000.0, components={"multiplier": 4.0}),
    ])
    (root / "空场次").mkdir()
    out = tmp_path / "out"

    code = damage_residuals.main([str(root), "--out", str(out), "--top", "1"])
    assert code == 0
    json_path = out / "damage-residuals.json"
    md_path = out / "damage-residuals.md"
    assert json_path.is_file() and md_path.is_file()
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["cases"] == 2
    assert report["missing_cases"] == ["空场次"]
    assert len(report["categories"]) == 7
    assert sorted(report["categories"]) == sorted(CATEGORY_KEYS)
    assert report["totals"] == {"samples": 5, "skipped": 1, "exact": 1, "in_range": 1,
                                "mismatch": 2, "checked": 4, "fit": 2}
    assert report["categories"]["rounding"]["count"] == 1
    assert report["categories"]["break_multiple"]["count"] == 1
    assert report["skip_reasons"] == {"缺少面板": 1}
    assert sorted(report["per_case"]) == ["场次一", "场次二"]
    assert [m["category"] for m in report["mismatches"]] == ["rounding", "break_multiple"]
    assert [m["case"] for m in report["mismatches"]] == ["场次一", "场次二"]
    assert "# 伤害残差归类" in md_path.read_text(encoding="utf-8")
    printed = capsys.readouterr().out
    assert "样本 5" in printed and "跳过 1" in printed
    assert "取整误差 1" in printed and "倍率整数倍差 1" in printed and "未解释 0" in printed


def test_main_default_out_is_root(tmp_path, capsys):
    """--out 缺省写在回归输出目录里。"""
    root = tmp_path / "regress"
    write_case(root, "场次一", [sample()])
    assert damage_residuals.main([str(root)]) == 0
    assert (root / "damage-residuals.json").is_file()
    assert (root / "damage-residuals.md").is_file()
    capsys.readouterr()


def test_main_reports_missing_root(tmp_path, capsys):
    """目录不存在时报中文错误并返回 1。"""
    assert damage_residuals.main([str(tmp_path / "不存在")]) == 1
    assert "找不到" in capsys.readouterr().err
