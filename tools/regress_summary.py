"""汇总一次 tools/trial_regress.py 输出：各检查模块在全部场次的「一致/检验」，按失分（检验 − 一致）排序。

用法：python tools/regress_summary.py <回归输出目录> [--top N]
输出：终端表格，另写 <回归输出目录>/module-summary.json（供前端总览页使用）。
每个模块列出失分最多的 N 场（默认 5），作为排期依据：失分最多的模块先修。
"""
import json, os, sys


def load_cases(root):
    """读取每场的 replay.json，返回 {场次名: checks 列表}；缺文件的场次跳过。"""
    cases = {}
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name, "replay.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                cases[name] = json.load(f).get("checks") or []
    return cases


def summarize(cases):
    """按模块累计一致、检验与各场失分；模块顺序保留首次出现的顺序。"""
    modules = {}
    for name, checks in cases.items():
        for c in checks:
            m = modules.setdefault(c["name"], {"key": c.get("key"), "matched": 0, "checked": 0, "cases": []})
            matched, checked = c.get("matched") or 0, c.get("checked") or 0
            m["matched"] += matched
            m["checked"] += checked
            if checked > matched:
                m["cases"].append({"case": name, "matched": matched, "checked": checked, "lost": checked - matched})
    for m in modules.values():
        m["lost"] = m["checked"] - m["matched"]
        m["rate"] = round(m["matched"] / m["checked"], 4) if m["checked"] else None
        m["cases"].sort(key=lambda x: -x["lost"])
    return modules


def main():
    root = os.path.abspath(sys.argv[1])
    top = int(sys.argv[sys.argv.index("--top") + 1]) if "--top" in sys.argv else 5
    cases = load_cases(root)
    modules = summarize(cases)
    order = sorted(modules, key=lambda k: -modules[k]["lost"])
    print("场次", len(cases))
    print("%-16s %8s %8s %6s %7s" % ("模块", "一致", "检验", "失分", "一致率"))
    for k in order:
        m = modules[k]
        rate = "-" if m["rate"] is None else "%.1f%%" % (m["rate"] * 100)
        print("%-16s %8d %8d %6d %7s" % (k, m["matched"], m["checked"], m["lost"], rate))
    print()
    for k in order:
        m = modules[k]
        if not m["lost"]:
            continue
        worst = "，".join("%s %d/%d" % (c["case"], c["matched"], c["checked"]) for c in m["cases"][:top])
        print("%s 失分最多：%s" % (k, worst))
    out = {"cases": len(cases), "order": order, "modules": modules}
    with open(os.path.join(root, "module-summary.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
