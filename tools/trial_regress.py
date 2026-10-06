"""全部试用回归：逐场 replay，统计伤害逐点相等的段数（基线 2239/2579，66 场）。

用法：python tools/trial_regress.py <代码目录（通常是 .）> <输出目录>
在主仓库目录下运行（用主仓库的 output/、cache/、roster）。
"""
import json, os, subprocess, sys

code = os.path.abspath(sys.argv[1])
out_root = os.path.abspath(sys.argv[2])
CASES = []
for n in range(1, 12):
    CASES.append(("t3-%d" % n, "output/sim/t3/in-%d.json" % n, "output/battle/trial-3/battle-inspection.json", n))
for n in range(1, 7):
    CASES.append(("t4-%d" % n, "output/sim/t4/in-%d.json" % n, "output/battle/trial-4/battle-inspection.json", n))
for trial, count in ((11, 8), (12, 8), (13, 1), (14, 4), (15, 2), (16, 2), (17, 3), (18, 4), (19, 3), (21, 11)):
    for n in range(1, count + 1):
        CASES.append(("trial-%d-%d" % (trial, n), "output/sim/trial-%d/in-%d.json" % (trial, n),
                      "output/battle/trial-%d/battle-inspection.json" % trial, n))
for name in ("anmoyan", "siling", "weilai"):
    base = "output/精灵试用/10-05/inspect-%s" % name
    CASES.append(("10-05-" + name, base + "/input.json", base + "/battle-inspection.json", 1))

total_ok = total = 0
fails = []
per = {}
for name, inp, insp, n in CASES:
    out = os.path.join(out_root, name)
    cmd = [sys.executable, os.path.join(code, "battle_sim_main.py"), "replay", "--input", inp,
           "--inspection", insp, "--battle", str(n), "--out", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    path = os.path.join(out, "damage-samples.jsonl")
    if r.returncode != 0 or not os.path.exists(path):
        fails.append((name, r.returncode, (r.stderr or r.stdout)[-300:]))
        continue
    ok = cnt = 0
    for line in open(path, encoding="utf-8"):
        s = json.loads(line)
        if s.get("predicted") is None or s.get("skip"):
            continue
        cnt += 1
        if abs(s["actual"] - s["predicted"]) < 0.5:
            ok += 1
    per[name] = (ok, cnt)
    total_ok += ok
    total += cnt
print("场次", len(per), "/", len(CASES), "逐点相等", total_ok, "/", total)
for f in fails:
    print("失败", f)
json.dump(per, open(os.path.join(out_root, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
