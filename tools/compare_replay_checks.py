"""对比两次 tools/trial_regress.py 输出目录里每场 replay.json 的各检查模块一致数，只打印有变化的。

用法：python tools/compare_replay_checks.py <旧输出目录> <新输出目录>
"""
import json, os, sys
a_root, b_root = sys.argv[1], sys.argv[2]
for name in sorted(os.listdir(a_root)):
    pa, pb = os.path.join(a_root, name, "replay.json"), os.path.join(b_root, name, "replay.json")
    if not (os.path.exists(pa) and os.path.exists(pb)):
        continue
    ca = {c["name"]: c for c in json.load(open(pa, encoding="utf-8"))["checks"]}; cb = {c["name"]: c for c in json.load(open(pb, encoding="utf-8"))["checks"]}
    for key in ca:
        x, y = ca[key], cb.get(key, {})
        if (x.get("matched"), x.get("checked")) != (y.get("matched"), y.get("checked")):
            print(name, key, "%s/%s → %s/%s" % (x.get("matched"), x.get("checked"), y.get("matched"), y.get("checked")))
