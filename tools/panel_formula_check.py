# -*- coding: utf-8 -*-
"""离线面板用例对照（规格 C / U11 / U12）：读显式用例文件或内置固定手算用例。

用法（只读输入，结果写到 `--out`）：

    # 1. 不传 --cases：跑内置固定手算用例（基线 + U11-A + U11-B）
    python tools/panel_formula_check.py --out tmp/panel-check

    # 2. 传显式用例文件
    python tools/panel_formula_check.py --cases tests/client/panel_cases/u11_ultra_magic_and_speed.json `
        --out tmp/panel-check

用例文件形如：

    {"cases": [{"name": "…", "level": 100, "growth": 1.0,
                "stats": {"生命种族": 1000, …}, "gifts": {"生命": 100, …},
                "equip": {"生命": 5000, …}, "props": {"生命率": 0.2, "全属性率": 0.1, …}}]}

输入诊断规则（缺条件只报诊断，绝不生成看起来相等的默认假数据）：

- `stats`/`gifts` 必须给全十个属性（六项面板属性 + 四项成本属性）；缺哪一项就点哪一项，
  不用 0 顶替；
- `equip`/`props` 必须出现，可以是空对象 `{}`：把「没写装备」当成「没有装备」会让两侧
  缺同一项、结果假性相等，所以按必填缺失报诊断；
- 有用例缺条件时**不给它生成任何结果**：JSON 里该用例只有 `diagnostics`，`variants` 为空。

输出（`--out` 目录）：`panel-formula-check.json` 与 `panel-formula-check.md`，
用例按名称稳定排序（同名保持输入顺序），JSON 可序列化、可直接比较两次运行。

退出码：0 全部用例都生成了结果；1 用例文件读不了或结构不对；2 有用例缺条件（已给诊断）。
本工具只读输入、只调用 `aoqi_client.panel_check`，**不改动 `aoqi_client/panel.py` 的业务公式**。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aoqi_client.panel_check import (DIFFERENCE_NOTES, NAMED_VARIANTS,  # noqa: E402
                                     REQUIRED_CASE_FIELDS, ROUNDING_NOTE, SOURCE_LAYERS,
                                     UNCONFIRMED_NOTES, case_report, hand_cases,
                                     ledger_rows, report_summary)

JSON_NAME = "panel-formula-check.json"
MARKDOWN_NAME = "panel-formula-check.md"
# 状态说明：JSON/Markdown 与终端共用同一套词
STATUS_NOTES = {
    "ok": "条件齐全，已生成结果",
    "invalid_input": "缺必填条件：只给输入诊断，未生成结果",
}


def load_cases(path):
    """读显式面板用例文件，返回 (用例列表, 说明)。

    结构不对时抛 ValueError（中文说明缺什么），由调用方转成明确报错；
    这里不做任何兜底，也不会替用例补条件。
    """
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if isinstance(data, dict):
        if "cases" not in data:
            raise ValueError("用例文件顶层是对象，但没有 cases 数组（形如 {\"cases\": [...]}）")
        cases = data["cases"]
    elif isinstance(data, list):
        cases = data
    else:
        raise ValueError("用例文件必须是对象（含 cases 数组）或数组，实际是 %s"
                         % type(data).__name__)
    if not isinstance(cases, list):
        raise ValueError("cases 必须是数组，实际是 %s" % type(cases).__name__)
    return cases


def _sorted_reports(cases):
    """逐组生成报告，并按用例名稳定排序（同名保持输入顺序）。"""
    reports = []
    for index, case in enumerate(cases):
        report = case_report(case, list(NAMED_VARIANTS))
        report["index"] = index
        report["original_name"] = (case or {}).get("name") if isinstance(case, dict) else None
        reports.append(report)
    return sorted(reports, key=lambda item: item["case"])


def build_report(cases, cases_file=None):
    """完整的可序列化报告：来源分层、结构化差异项、逐用例结果与汇总。"""
    reports = _sorted_reports(cases)
    return {"tool": "panel_formula_check", "schema_version": 1,
            "case_source": "外部用例文件" if cases_file else "内置固定手算用例",
            "cases_file": cases_file,
            "implementation": "aoqi_client/panel.py 的 compute_panel（本工具不改业务公式）",
            "source_layers": {key: dict(value) for key, value in SOURCE_LAYERS.items()},
            "ledger": ledger_rows(),
            "difference_notes": dict(DIFFERENCE_NOTES),
            "rounding_note": ROUNDING_NOTE,
            "unconfirmed": list(UNCONFIRMED_NOTES),
            "report_variants": list(NAMED_VARIANTS),
            "status_notes": dict(STATUS_NOTES),
            "required_case_fields": list(REQUIRED_CASE_FIELDS),
            "cases": reports,
            "summary": report_summary(reports)}


def _cell(value):
    """Markdown 单元格：空值写成「—」，避免表格里出现空洞。"""
    if value is None or value == "":
        return "—"
    return str(value)


def _input_line(name, values):
    if not values:
        return "- %s：空对象 {}" % name
    return "- %s：%s" % (name, "、".join("%s=%s" % (key, values[key]) for key in sorted(values)))


def _case_markdown(report):
    lines = ["### 用例：%s" % report["case"], ""]
    lines.append("- 状态：%s（%s）" % (report["status"], STATUS_NOTES.get(report["status"], "未知")))
    inputs = report["inputs"] or {}
    lines.append("- 等级 level：%s；成长 growth：%s" % (_cell(inputs.get("level")),
                                                        _cell(inputs.get("growth"))))
    lines.extend([_input_line("种族 stats", inputs.get("stats")),
                  _input_line("个体 gifts", inputs.get("gifts")),
                  _input_line("装备 equip", inputs.get("equip")),
                  _input_line("定值/率 props", inputs.get("props"))])
    for warning in report["input_warnings"]:
        lines.append("- 输入提醒 %s：%s" % (warning["field"], warning["reason"]))
    lines.append("")
    if report["status"] != "ok":
        lines.append("未生成结果，输入诊断如下：")
        lines.append("")
        lines.append("| 字段 | 为什么不生成结果 |")
        lines.append("|---|---|")
        for item in report["diagnostics"]:
            lines.append("| `%s` | %s |" % (item["field"], item["reason"]))
        lines.append("")
        return lines
    lines.append("各口径（原始表达式 / 速查表 / 实现对照）：")
    lines.append("")
    lines.append("| 口径 | 来源层 | 公式级差异 | 只有取整差异 | 覆盖缺口 |")
    lines.append("|---|---|---|---|---|")
    for name in NAMED_VARIANTS:
        item = report["variants"][name]
        lines.append("| %s | %s | %s | %s | %s |" % (
            name, item["source_label"],
            "、".join(item["formula_differences"]) or "无",
            "、".join(item["rounding_only"]) or "无",
            "、".join(item["uncovered"]) or "无"))
    lines.append("")
    main_name = "速查表简写 + 全属性率"
    lines.append("逐字段（%s；结构化差异项见上表「结构化差异项」）：" % main_name)
    lines.append("")
    lines.append("| 字段 | 实现字段 | 官方直译 | 取整 | 实现 | 差异 | 依据 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in report["variants"][main_name]["rows"]:
        lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            row["field"], _cell(row["impl_field"]), row["official"], row["official_floor"],
            _cell(row["impl"]), row["difference"], row["basis"]))
    lines.append("")
    check = report["hand_expected"]
    if check:
        lines.append("手算期望核对（手算值由人按算式算出，口径：%s）：" % check["variant"])
        lines.append("")
        lines.append("| 字段 | 手算期望 | 官方直译 | 一致 | 算式 |")
        lines.append("|---|---|---|---|---|")
        for row in check["rows"]:
            lines.append("| %s | %s | %s | %s | %s |" % (
                row["field"], row["hand_expected"], _cell(row["official"]),
                "是" if row["matches"] else "否", _cell(row["formula"])))
        lines.append("")
        if check["mismatched"]:
            lines.append("**手算期望对不上的字段：%s**" % "、".join(check["mismatched"]))
            lines.append("")
    else:
        lines.append("本用例没有写手算期望（`hand_expected` 可选；外部用例文件不需要它）。")
        lines.append("")
    return lines


def render_markdown(report):
    """报告 → Markdown（结构固定、用例按名称稳定排序）。"""
    lines = ["# 面板公式对照（离线）", "",
             "- 用例来源：%s" % report["case_source"]]
    if report.get("cases_file"):
        lines.append("- 用例文件：`%s`" % report["cases_file"])
    lines.append("- 实现：%s" % report["implementation"])
    lines.append("- 口径：%s" % "、".join(report["report_variants"]))
    lines.append("")
    lines.append("## 一、来源分层（原始表达式 / 速查表 / 实现三者分清）")
    lines.append("")
    lines.append("| 来源键 | 层级 | 说明 | 公式依据 | 该层假设 | 官方验证通过 | 实现对照假设 |")
    lines.append("|---|---|---|---|---|---|---|")
    for key, info in report["source_layers"].items():
        lines.append("| `%s` | %s | %s | %s | %s | %s | %s |" % (
            key, info["layer"], info["label"], info["basis"], info["assumption"],
            "是" if info["official_verified"] else "否（未验证）",
            "是" if info["implementation_assumption"] else "否"))
    lines.append("")
    lines.append("## 二、结构化差异项（30L/20L、装备项、全属性率、防御装备、除法前后）")
    lines.append("")
    lines.append("| 字段 | 实现字段 | 等级项 | 装备项 | 率范围 | 除法位置 | 未确认项 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in report["ledger"]:
        lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            row["field"], _cell(row["impl_field"]), _cell(row["level_term"]),
            _cell(row["equip_term"]), _cell(row["rate_scope"]), _cell(row["divide_position"]),
            "、".join(row["unconfirmed_terms"]) or "无"))
    lines.append("")
    lines.append("差异分类：" + "；".join("%s＝%s" % (key, value)
                                          for key, value in report["difference_notes"].items()))
    lines.append("")
    lines.append("## 三、逐组用例")
    lines.append("")
    for case in report["cases"]:
        lines.extend(_case_markdown(case))
    lines.append("## 四、汇总")
    lines.append("")
    summary = report["summary"]
    lines.append("- 用例 %d 组：条件齐全 %d，缺条件 %d"
                 % (summary["cases"], summary["valid"], summary["invalid_input"]))
    lines.append("- 公式级差异 %d 处（用例 × 口径）：" % len(summary["formula_difference"]))
    for item in summary["formula_difference"]:
        lines.append("  - %s（%s）：%s" % (item["case"], item["variant"], "、".join(item["fields"])))
    lines.append("- 只有取整差异 %d 处（用例 × 口径）：" % len(summary["rounding_only"]))
    for item in summary["rounding_only"]:
        lines.append("  - %s（%s）：%s" % (item["case"], item["variant"], "、".join(item["fields"])))
    lines.append("- 覆盖缺口（实现不产出）：%s" % "、".join(summary["uncovered_fields"]))
    if summary["hand_expected_mismatch"]:
        lines.append("- 手算期望对不上：%s" % "；".join(
            "%s（%s）%s" % (item["case"], item["variant"], "、".join(item["fields"]))
            for item in summary["hand_expected_mismatch"]))
    if summary["diagnostics"]:
        lines.append("- 输入诊断：")
        for item in summary["diagnostics"]:
            for diag in item["items"]:
                lines.append("  - %s：%s —— %s" % (item["case"], diag["field"], diag["reason"]))
    lines.append("")
    lines.append("## 五、未确认事项")
    lines.append("")
    for note in report["unconfirmed"]:
        lines.append("- %s" % note)
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    """命令行入口：返回退出码（0 全部生成结果 / 1 用例文件读不了 / 2 有用例缺条件）。"""
    parser = argparse.ArgumentParser(description="离线面板用例对照（官方直译 vs aoqi_client/panel.py）")
    parser.add_argument("--cases", help="面板用例 JSON 文件（形如 {\"cases\": [...]}）；"
                                        "不传则跑内置固定手算用例")
    parser.add_argument("--out", required=True, help="输出目录")
    args = parser.parse_args(argv)

    if args.cases:
        try:
            cases = load_cases(args.cases)
        except (OSError, ValueError) as error:
            print("用例文件读取失败：%s" % error, file=sys.stderr)
            return 1
    else:
        cases = hand_cases()

    report = build_report(cases, os.path.abspath(args.cases) if args.cases else None)
    os.makedirs(args.out, exist_ok=True)
    json_path = os.path.join(args.out, JSON_NAME)
    markdown_path = os.path.join(args.out, MARKDOWN_NAME)
    with open(json_path, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    with open(markdown_path, "w", encoding="utf-8") as stream:
        stream.write(render_markdown(report))

    summary = report["summary"]
    print("用例来源：%s（%d 组）" % (report["case_source"], summary["cases"]))
    print("条件齐全 %d 组，缺条件 %d 组" % (summary["valid"], summary["invalid_input"]))
    for item in summary["formula_difference"]:
        print("  公式级差异：%s（%s）→ %s" % (item["case"], item["variant"],
                                              "、".join(item["fields"])))
    for item in summary["rounding_only"]:
        print("  只有取整差异：%s（%s）→ %s" % (item["case"], item["variant"],
                                                "、".join(item["fields"])))
    print("  覆盖缺口：%s" % "、".join(summary["uncovered_fields"]))
    for item in summary["diagnostics"]:
        for diag in item["items"]:
            print("  输入诊断：%s：%s —— %s" % (item["case"], diag["field"], diag["reason"]))
    print("JSON：%s" % json_path)
    print("Markdown：%s" % markdown_path)
    return 2 if summary["invalid_input"] else 0


if __name__ == "__main__":
    sys.exit(main())
