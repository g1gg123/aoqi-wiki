"""汇总一次 tools/trial_regress.py 输出：各检查模块在全部场次的「一致/检验」，按失分（检验 − 一致）排序。

用法：python tools/regress_summary.py <回归输出目录> [--top N]
输出：终端表格，另写 <回归输出目录>/module-summary.json。
每个模块列出失分最多的 N 场（默认 5），作为排期依据：失分最多的模块先修。
逻辑在 aoqi_sim/webdata.summarize_run（查看器共用）。
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from aoqi_sim.webdata import summarize_run  # noqa: E402


def main():
    root = os.path.abspath(sys.argv[1])
    top = int(sys.argv[sys.argv.index("--top") + 1]) if "--top" in sys.argv else 5
    s = summarize_run(root)
    print("场次", len(s["cases"]))
    print("%-16s %8s %8s %6s %7s" % ("模块", "一致", "检验", "失分", "一致率"))
    for m in s["modules"]:
        rate = "-" if m["rate"] is None else "%.1f%%" % (m["rate"] * 100)
        print("%-16s %8d %8d %6d %7s" % (m["name"], m["matched"], m["checked"], m["lost"], rate))
    print()
    for m in s["modules"]:
        if not m["lost"]:
            continue
        worst = "，".join("%s %d/%d" % (c["case"], c["matched"], c["checked"]) for c in m["worst"][:top])
        print("%s 失分最多：%s" % (m["name"], worst))
    out = {"cases": len(s["cases"]), "order": [m["name"] for m in s["modules"]],
           "modules": {m["name"]: {"key": m["key"], "matched": m["matched"], "checked": m["checked"],
                                   "cases": m["worst"], "lost": m["lost"], "rate": m["rate"]}
                       for m in s["modules"]}}
    with open(os.path.join(root, "module-summary.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
