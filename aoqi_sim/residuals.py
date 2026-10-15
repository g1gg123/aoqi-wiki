"""伤害残差归类：把一次试用回归的伤害样本分成「逐点相等 / 落在区间 / 跳过 / 不一致」，
再把不一致按残差特征归类、把跳过按原因与出手方/受击方归组，供下一批实验排期。

纯函数模块：不读写文件、不打印；命令行入口见 tools/damage_residuals.py。

统计口径与 aoqi_sim.trial_replay.damage_totals 一致：
跳过 = skip 非空或 predicted 为 None；逐点相等 = abs(actual - predicted) < 0.5；
落在区间 = 不逐点相等且 actual 落在 range 内；其余为不一致。
样本字段缺失一律按 None 处理，不抛异常。
"""
import os

# 第 4 类（固定系数）的候选系数：规格给的原始表去重、按数值排序，排除 1.0
RATIO_FACTORS = (0.25, 0.4, 0.5, 0.6, 0.7, 0.76, 0.8, 0.9, 0.95,
                 1.05, 1.1, 1.2, 1.25, 1.3, 1.3125, 1.4, 1.5, 2.0, 3.0)

# 类别：(键, 中文名)。顺序即判定优先级，取第一个命中
CATEGORIES = (
    ("self_hit", "自己打自己"),
    ("rounding", "取整误差"),
    ("break_multiple", "倍率整数倍差"),
    ("ratio_factor", "固定系数"),
    ("round_amount", "整额差"),
    ("range_near", "区间附近"),
    ("unexplained", "未解释"),
)
CATEGORY_NAMES = dict(CATEGORIES)

EXACT_TOLERANCE = 0.5        # 逐点相等的容差
RATIO_TOLERANCE = 0.002      # 固定系数允许的比值偏差
RANGE_MARGIN_RATIO = 0.05    # 「区间附近」允许越界的比例（相对区间宽度）
MAX_EXAMPLES = 3             # 每个不一致组最多记几个示例
MAX_SKIP_CASES = 10          # 跳过组最多列几个场次


# ----------------------------------------------------------------- 小工具

def _number(value):
    """取数值字段；None、布尔、字符串等一律返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _int_like(value):
    """整数样的浮点归一成 int，避免 0.0000001 的误差影响取模判断。"""
    if isinstance(value, float) and abs(value - round(value)) < 1e-6:
        return int(round(value))
    return value


def _range_of(sample):
    """随机增伤区间；缺失或格式不对时返回 None。"""
    rng = sample.get("range")
    if not isinstance(rng, (list, tuple)) or len(rng) < 2:
        return None
    low, high = _number(rng[0]), _number(rng[1])
    if low is None or high is None:
        return None
    return [low, high]


def _notes_of(sample, limit=None):
    """notes 前 limit 条；缺失返回空列表，字符串按一条处理。"""
    notes = sample.get("notes")
    if isinstance(notes, (list, tuple)):
        items = [str(x) for x in notes]
    elif notes is None:
        items = []
    else:
        items = [str(notes)]
    return items[:limit] if limit is not None else items


def _format(value, digits=4):
    """报告文字里的数字：整数去掉小数点，其余保留 digits 位后去掉尾零。"""
    if value is None:
        return "无"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return (("%%.%df" % digits) % value).rstrip("0").rstrip(".")
    return str(value)


def _out_num(value, digits=None):
    """输出用数字：整数样浮点写成 int，其余按 digits 四舍五入（缺省 6 位）。"""
    if value is None:
        return None
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        return round(value, 6 if digits is None else digits)
    return value


def _text(value):
    """排序与表格用文本；None 写成空串。"""
    return "" if value is None else str(value)


def _cell(value):
    """Markdown 表格单元：`|` 换成 `/`，None 写成「无」。"""
    if value is None:
        return "无"
    return str(value).replace("|", "/")


def _join_names(names, empty="无"):
    """场次名列表 → 顿号连接文本。"""
    names = list(names or [])
    return "、".join(_text(x) for x in names) if names else empty


# ------------------------------------------------------------- 样本口径

def skip_reason(sample):
    """跳过原因：skip 非空用它，否则 predicted 为 None 记「无预测值」；不跳过返回 None。

    actual 缺失（战报没有实际伤害）时记「无实际伤害」——规格没写这种样本，
    这里只是为了不抛异常，真实回归数据不会出现。
    """
    skip = sample.get("skip")
    if skip:
        return skip if isinstance(skip, str) else str(skip)
    if _number(sample.get("predicted")) is None:
        return "无预测值"
    if _number(sample.get("actual")) is None:
        return "无实际伤害"
    return None


def sample_status(sample):
    """样本状态："skip" / "exact"（逐点相等）/ "in_range"（落在区间）/ "mismatch"（不一致）。"""
    if skip_reason(sample) is not None:
        return "skip"
    actual = _number(sample.get("actual"))
    predicted = _number(sample.get("predicted"))
    if abs(actual - predicted) < EXACT_TOLERANCE:
        return "exact"
    rng = _range_of(sample)
    if rng is not None and rng[0] <= actual <= rng[1]:
        return "in_range"
    return "mismatch"


def nearest_factor(ratio):
    """与比值最接近的固定系数及差距 [f, abs(ratio - f)]；ratio 为 None 时返回 None。"""
    if ratio is None:
        return None
    best = None
    for factor in RATIO_FACTORS:
        gap = abs(ratio - factor)
        if best is None or gap < best[1]:
            best = [factor, gap]
    return [best[0], round(best[1], 6)]


def sample_metrics(sample):
    """残差特征：diff、ratio、pct（倍率百分数）、diff_over_pct、nearest_factor。"""
    actual = _number(sample.get("actual"))
    predicted = _number(sample.get("predicted"))
    diff = None if actual is None or predicted is None else actual - predicted
    ratio = None
    if actual is not None and predicted:
        ratio = actual / predicted
    components = sample.get("components")
    multiplier = _number(components.get("multiplier")) if isinstance(components, dict) else None
    pct = None if multiplier is None else int(round(multiplier * 100))
    diff_over_pct = None
    if pct and diff is not None:
        diff_over_pct = round(diff / pct, 4)
    return {"diff": diff, "ratio": ratio, "pct": pct,
            "diff_over_pct": diff_over_pct, "nearest_factor": nearest_factor(ratio)}


def classify(sample):
    """不一致样本归类 → (类别键, 中文说明)。按规格表从上到下取第一个命中。"""
    metrics = sample_metrics(sample)
    diff, ratio, pct = metrics["diff"], metrics["ratio"], metrics["pct"]
    actual = _number(sample.get("actual"))
    actor, target = sample.get("actor"), sample.get("target")

    if actor is not None and target is not None and actor == target:
        return "self_hit", "出手方与受击方相同（反弹、混乱或来源记错）"
    if diff is not None and abs(diff) <= 3:
        return "rounding", "差 %s" % _format(diff)
    if pct is not None and pct > 0 and diff:
        d = _int_like(diff)
        if d % pct == 0 and 1 <= abs(d) // pct <= 5:
            k = abs(d) // pct
            return "break_multiple", ("差 %s = 倍率百分数 %d × %d（k=%d），疑似破击加伤单精度取整"
                                      % (_format(diff), pct, k, k))
    if ratio is not None:
        near = metrics["nearest_factor"]
        if near is not None and near[1] <= RATIO_TOLERANCE:
            candidates = [f for f in RATIO_FACTORS if abs(ratio - f) <= 0.01]
            return "ratio_factor", "实际/预测 ≈ %s（候选：%s）" % (
                _format(near[0]), "、".join(_format(f) for f in candidates))
    d = None if diff is None else _int_like(diff)
    if d is not None and abs(d) >= 1000 and d % 1000 == 0:
        return "round_amount", "差 %s（整千），疑似未建模固伤/瞬杀/毁灭伤害" % _format(diff)
    rng = _range_of(sample)
    if rng is not None and actual is not None:
        if actual < rng[0]:
            outside = rng[0] - actual
        elif actual > rng[1]:
            outside = actual - rng[1]
        else:
            outside = 0
        width = rng[1] - rng[0]
        if outside <= width * RANGE_MARGIN_RATIO:
            return "range_near", "在区间外 %s（区间宽 %s）" % (_format(outside), _format(width))
    return "unexplained", "差 %s，比值 %s" % (_format(diff), _format(ratio))


# ----------------------------------------------------------------- 汇总

def totals(entries):
    """样本数、跳过、逐点相等、落在区间、不一致，以及 checked（非跳过）与 fit（相等或区间）。"""
    out = {"samples": 0, "skipped": 0, "exact": 0, "in_range": 0, "mismatch": 0,
           "checked": 0, "fit": 0}
    for _case, sample in entries:
        out["samples"] += 1
        status = sample_status(sample)
        if status == "skip":
            out["skipped"] += 1
            continue
        out["checked"] += 1
        if status == "exact":
            out["exact"] += 1
        elif status == "in_range":
            out["in_range"] += 1
        else:
            out["mismatch"] += 1
        if status == "exact" or status == "in_range":
            out["fit"] += 1
    return out


def skip_reason_counts(entries):
    """跳过原因 → 样本数（按数量降序、原因升序）。"""
    counts = {}
    for _case, sample in entries:
        reason = skip_reason(sample)
        if reason is None:
            continue
        counts[reason] = counts.get(reason, 0) + 1
    return {reason: counts[reason] for reason in sorted(counts, key=lambda r: (-counts[r], r))}


def per_case(entries):
    """场次 → {exact, checked, fit, mismatch, skipped}（场次名升序）。"""
    out = {}
    for case, sample in entries:
        if case not in out:
            out[case] = {"exact": 0, "checked": 0, "fit": 0, "mismatch": 0, "skipped": 0}
        row = out[case]
        status = sample_status(sample)
        if status == "skip":
            row["skipped"] += 1
            continue
        row["checked"] += 1
        if status == "exact":
            row["exact"] += 1
        elif status == "mismatch":
            row["mismatch"] += 1
        if status == "exact" or status == "in_range":
            row["fit"] += 1
    return {case: out[case] for case in sorted(out)}


def _example(case, sample, metrics):
    """不一致组里的一个示例（notes 只留前 3 条，另带两个辅助字段）。"""
    return {"case": case, "round": sample.get("round"),
            "action_index": sample.get("action_index"), "segment": sample.get("segment"),
            "actual": sample.get("actual"), "predicted": sample.get("predicted"),
            "diff": _out_num(metrics["diff"]), "ratio": _out_num(metrics["ratio"], 4),
            "diff_over_pct": metrics["diff_over_pct"],
            "nearest_factor": metrics["nearest_factor"],
            "notes": _notes_of(sample, MAX_EXAMPLES)}


def mismatch_samples(entries):
    """每个不一致样本一条记录（含 diff_over_pct 与 nearest_factor，供人工判断）。"""
    out = []
    for case, sample in entries:
        if sample_status(sample) != "mismatch":
            continue
        key, reason = classify(sample)
        metrics = sample_metrics(sample)
        out.append({"case": case, "category": key, "category_name": CATEGORY_NAMES[key],
                    "reason": reason,
                    "actor": sample.get("actor"), "actor_name": sample.get("actor_name"),
                    "target": sample.get("target"), "target_name": sample.get("target_name"),
                    "skill_id": sample.get("skill_id"), "skill_kind": sample.get("skill_kind"),
                    "round": sample.get("round"), "action_index": sample.get("action_index"),
                    "segment": sample.get("segment"), "actual": sample.get("actual"),
                    "predicted": sample.get("predicted"),
                    "critical": sample.get("critical"), "block": sample.get("block"),
                    "notes": _notes_of(sample, MAX_EXAMPLES),
                    "diff": _out_num(metrics["diff"]), "ratio": _out_num(metrics["ratio"], 4),
                    "diff_over_pct": metrics["diff_over_pct"],
                    "nearest_factor": metrics["nearest_factor"]})
    return out


def mismatch_categories(entries):
    """7 个类别 → {name, count, groups}；组按样本数降序、出手方名升序。"""
    buckets = {}
    for case, sample in entries:
        if sample_status(sample) != "mismatch":
            continue
        key = classify(sample)[0]
        metrics = sample_metrics(sample)
        group_key = (key, _text(sample.get("actor_name")), _text(sample.get("target_name")),
                     _text(sample.get("skill_id")))
        group = buckets.get(group_key)
        if group is None:
            group = buckets[group_key] = {
                "key": key, "actor": sample.get("actor_name"), "target": sample.get("target_name"),
                "skill_id": sample.get("skill_id"), "count": 0, "case_set": set(), "cases": [],
                "diffs": [], "ratios": [], "critical": 0, "block": 0, "examples": []}
        group["count"] += 1
        if case not in group["case_set"]:
            group["case_set"].add(case)
            group["cases"].append(case)
        if metrics["diff"] is not None:
            group["diffs"].append(metrics["diff"])
        if metrics["ratio"] is not None:
            group["ratios"].append(metrics["ratio"])
        if sample.get("critical"):
            group["critical"] += 1
        if sample.get("block"):
            group["block"] += 1
        if len(group["examples"]) < MAX_EXAMPLES:
            group["examples"].append(_example(case, sample, metrics))

    out = {}
    for key, name in CATEGORIES:
        groups = [g for g in buckets.values() if g["key"] == key]
        groups.sort(key=lambda g: (-g["count"], _text(g["actor"]), _text(g["target"]),
                                   _text(g["skill_id"])))
        out[key] = {"name": name, "count": sum(g["count"] for g in groups),
                    "groups": [{"actor": g["actor"], "target": g["target"],
                                "skill_id": g["skill_id"], "count": g["count"],
                                "cases": sorted(g["cases"]),
                                "diff_min": _out_num(min(g["diffs"]) if g["diffs"] else None),
                                "diff_max": _out_num(max(g["diffs"]) if g["diffs"] else None),
                                "ratio_min": _out_num(min(g["ratios"]) if g["ratios"] else None, 4),
                                "ratio_max": _out_num(max(g["ratios"]) if g["ratios"] else None, 4),
                                "critical": g["critical"], "block": g["block"],
                                "examples": g["examples"]} for g in groups]}
    return out


def skip_groups(entries):
    """跳过原因 → [出手方 → 受击方] 组；每组样本数与涉及场次（最多 10 个 + 总场次数）。"""
    buckets = {}
    for case, sample in entries:
        reason = skip_reason(sample)
        if reason is None:
            continue
        group_key = (reason, _text(sample.get("actor_name")), _text(sample.get("target_name")))
        group = buckets.get(group_key)
        if group is None:
            group = buckets[group_key] = {"actor": sample.get("actor_name"),
                                          "target": sample.get("target_name"),
                                          "count": 0, "case_set": set()}
        group["count"] += 1
        group["case_set"].add(case)

    out = {}
    for (reason, actor, target), group in buckets.items():
        out.setdefault(reason, []).append(group)
    result = {}
    for reason in sorted(out, key=lambda r: (-sum(g["count"] for g in out[r]), r)):
        groups = sorted(out[reason], key=lambda g: (-g["count"], _text(g["actor"]), _text(g["target"])))
        result[reason] = [{"actor": g["actor"], "target": g["target"], "count": g["count"],
                           "cases": sorted(g["case_set"])[:MAX_SKIP_CASES],
                           "case_count": len(g["case_set"])} for g in groups]
    return result


def build_report(entries, cases, missing_cases, bad_lines, root):
    """汇总成 JSON 报告（结构见规格；bad_lines 记坏行所在的场次与行号，
    mismatches 是每个不一致样本一条记录、带 diff_over_pct 与 nearest_factor）。"""
    return {"root": os.path.abspath(root), "cases": len(list(cases)),
            "missing_cases": list(missing_cases), "bad_lines": list(bad_lines),
            "totals": totals(entries), "skip_reasons": skip_reason_counts(entries),
            "categories": mismatch_categories(entries), "skip_groups": skip_groups(entries),
            "per_case": per_case(entries), "mismatches": mismatch_samples(entries)}


# ------------------------------------------------------------- Markdown

def _table(lines, header, rows):
    """写一张 Markdown 表；单元里的 `|` 已由 _cell 换掉。"""
    lines.append("| " + " | ".join(_cell(x) for x in header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")
    for row in rows:
        lines.append("| " + " | ".join(_cell(x) for x in row) + " |")
    lines.append("")


def _num_range(low, high):
    """差值/比值范围：两端相同只写一个。"""
    if low is None and high is None:
        return "无"
    if low == high:
        return _format(low)
    return "%s ~ %s" % (_format(low), _format(high))


def render_markdown(report, top=10):
    """报告 → Markdown；每个类别最多列 top 组（JSON 永远完整）。"""
    totals_row = report.get("totals") or {}
    lines = ["# 伤害残差归类", ""]
    lines.append("- 回归输出目录：%s" % _text(report.get("root")))
    lines.append("- 场次：%s（缺少样本文件的场次：%s）"
                 % (_text(report.get("cases")), _join_names(report.get("missing_cases"))))
    bad_lines = report.get("bad_lines") or []
    if bad_lines:
        lines.append("- 读不了的行：%s" % "、".join(
            "%s 第 %s 行" % (_text(b.get("case")), _text(b.get("line"))) for b in bad_lines))
    lines.append("")

    lines.append("## 总表")
    lines.append("")
    _table(lines, ["指标", "数量"],
           [["样本", totals_row.get("samples", 0)],
            ["跳过", totals_row.get("skipped", 0)],
            ["逐点相等", totals_row.get("exact", 0)],
            ["落在区间", totals_row.get("in_range", 0)],
            ["不一致", totals_row.get("mismatch", 0)],
            ["已检验（非跳过）", totals_row.get("checked", 0)],
            ["逐点相等或落在区间", totals_row.get("fit", 0)]])

    lines.append("## 跳过原因")
    lines.append("")
    reasons = report.get("skip_reasons") or {}
    if reasons:
        _table(lines, ["跳过原因", "数量"], [[r, reasons[r]] for r in reasons])
    else:
        lines.append("（无）")
        lines.append("")

    for key, name in CATEGORIES:
        category = (report.get("categories") or {}).get(key) or {}
        groups = category.get("groups") or []
        lines.append("## %s（%s）" % (name, key))
        lines.append("")
        lines.append("样本数 %s。" % _text(category.get("count", 0)))
        lines.append("")
        if not groups:
            lines.append("（无）")
            lines.append("")
            continue
        shown = groups[:top] if top and top > 0 else groups
        rows = [[_text(g.get("actor")), _text(g.get("target")), _text(g.get("skill_id")),
                 g.get("count", 0), _join_names(g.get("cases")),
                 _num_range(g.get("diff_min"), g.get("diff_max")),
                 _num_range(g.get("ratio_min"), g.get("ratio_max")),
                 "暴击 %s / 格挡 %s" % (g.get("critical", 0), g.get("block", 0))]
                for g in shown]
        _table(lines, ["出手方", "受击方", "技能号", "样本数", "场次", "差值范围", "比值范围",
                       "暴击/格挡数"], rows)
        if len(shown) < len(groups):
            lines.append("（共 %d 组，此处只列前 %d 组；完整分组见 JSON）" % (len(groups), len(shown)))
            lines.append("")

    lines.append("## 跳过样本归组")
    lines.append("")
    groups_by_reason = report.get("skip_groups") or {}
    rows = []
    for reason in groups_by_reason:
        for g in groups_by_reason[reason]:
            rows.append([reason, _text(g.get("actor")), _text(g.get("target")), g.get("count", 0),
                         g.get("case_count", 0), _join_names(g.get("cases"))])
    if rows:
        _table(lines, ["跳过原因", "出手方", "受击方", "样本数", "场次数", "涉及场次"], rows)
    else:
        lines.append("（无）")
        lines.append("")
    return "\n".join(lines) + "\n"
