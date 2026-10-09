"""对比两次 tools/trial_regress.py 输出目录里每场 replay.json 的各检查模块一致数，只打印有变化的。

用法：python tools/compare_replay_checks.py <旧输出目录> <新输出目录>
逻辑在 aoqi_sim/webdata.compare_runs（查看器共用）。
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from aoqi_sim.webdata import compare_runs  # noqa: E402


def main(argv=None):
    a_root, b_root = (argv or sys.argv[1:])[:2]
    result = compare_runs(os.path.abspath(a_root), os.path.abspath(b_root))
    for item in sorted(result["changes"], key=lambda x: (x["case"], x["key"])):
        if item["a"] is None:
            continue
        b = item["b"] or [None, None]
        print(item["case"], item["name"], "%s/%s → %s/%s" % (item["a"][0], item["a"][1], b[0], b[1]))


if __name__ == "__main__":
    main()
