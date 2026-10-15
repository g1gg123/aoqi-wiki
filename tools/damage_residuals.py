"""伤害残差归类：读一次试用回归的输出目录，把伤害样本分类、按残差归类并归组。

用法：python tools/damage_residuals.py <回归输出目录> [--out <目录>] [--top N]
输入：<回归输出目录>/<场次>/damage-samples.jsonl（每行一个 JSON 样本）。
输出：<out>/damage-residuals.json 与 <out>/damage-residuals.md（先写临时文件再 os.replace），
      终端打印一行总数与每个类别一行「中文名 数量」。
`--out` 缺省为回归输出目录；`--top` 只影响 Markdown，JSON 永远完整。
逻辑在 aoqi_sim/residuals.py（纯函数，不读写文件、不打印）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from aoqi_sim import residuals  # noqa: E402

SAMPLES_NAME = "damage-samples.jsonl"


def read_cases(root):
    """读回归输出目录 → (entries, cases, missing_cases, bad_lines)。

    entries 是 (场次名, 样本) 列表（场次名升序、场内按文件顺序）；
    cases 是有样本文件的场次，missing_cases 是缺该文件的场次；
    bad_lines 记解析失败或不是对象的行（场次、行号、原因），出错只记录、不中断。
    """
    names = sorted(name for name in os.listdir(root)
                   if os.path.isdir(os.path.join(root, name)))
    entries, cases, missing, bad_lines = [], [], [], []
    for name in names:
        path = os.path.join(root, name, SAMPLES_NAME)
        if not os.path.isfile(path):
            missing.append(name)
            continue
        cases.append(name)
        with open(path, encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    sample = json.loads(line)
                except ValueError as exc:
                    bad_lines.append({"case": name, "line": lineno,
                                      "reason": "JSON 解析失败：%s" % exc})
                    continue
                if not isinstance(sample, dict):
                    bad_lines.append({"case": name, "line": lineno, "reason": "不是 JSON 对象"})
                    continue
                entries.append((name, sample))
    return entries, cases, missing, bad_lines


def _write_text(path, text):
    """先写同目录的临时文件再替换，失败时不覆盖旧结果。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main(argv=None):
    """命令行入口；argv 为 None 时取 sys.argv[1:]。返回退出码（0 成功、1 失败）。"""
    parser = argparse.ArgumentParser(
        description="伤害残差归类：把一次试用回归的伤害样本分类、按残差归类并归组")
    parser.add_argument("root", help="回归输出目录（每场一个子目录）")
    parser.add_argument("--out", default=None, help="输出目录，缺省为回归输出目录")
    parser.add_argument("--top", type=int, default=10,
                        help="Markdown 每个类别最多列多少组，缺省 10（JSON 永远完整）")
    args = parser.parse_args(argv)

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        sys.stderr.write("找不到回归输出目录：%s\n" % root)
        return 1
    out_dir = os.path.abspath(args.out) if args.out else root
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as exc:
        sys.stderr.write("建不了输出目录 %s：%s\n" % (out_dir, exc))
        return 1

    entries, cases, missing_cases, bad_lines = read_cases(root)
    report = residuals.build_report(entries, cases, missing_cases, bad_lines, root)
    json_path = os.path.join(out_dir, "damage-residuals.json")
    md_path = os.path.join(out_dir, "damage-residuals.md")
    try:
        _write_text(json_path, json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        _write_text(md_path, residuals.render_markdown(report, args.top))
    except OSError as exc:
        sys.stderr.write("写不了输出文件：%s\n" % exc)
        return 1

    totals = report["totals"]
    print("场次 %d，样本 %d，跳过 %d，逐点相等 %d，落在区间 %d，不一致 %d，已检验 %d，拟合 %d"
          % (report["cases"], totals["samples"], totals["skipped"], totals["exact"],
             totals["in_range"], totals["mismatch"], totals["checked"], totals["fit"]))
    if missing_cases:
        print("缺少样本文件的场次 %d 个：%s" % (len(missing_cases), "、".join(missing_cases)))
    if bad_lines:
        print("读不了的行 %d 条（场次与行号见 JSON 的 bad_lines）" % len(bad_lines))
    for key, name in residuals.CATEGORIES:
        print("%s %d" % (name, report["categories"][key]["count"]))
    print("已写 %s" % json_path)
    print("已写 %s" % md_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
