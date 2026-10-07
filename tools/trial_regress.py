"""全部试用回归：逐场 replay，统计伤害逐点相等的段数（66 场）。

基线（2026-10-07，含 trial-28～32 共 82 场）：重新生成的输入（--inputs）2339/2759（前 75 场仍 2302/2639；通用翻译第 1 批后 D 场 31→37）；旧的固定输入 2254/2601。
固定输入是当时的装配结果，插件与子句翻译的改动不会进入；验收插件/翻译类改动必须先跑
tools/regen_trial_inputs.py 再用 --inputs。

用法：python tools/trial_regress.py <代码目录（通常是 .）> <输出目录> [--inputs <新输入目录>]
在主仓库目录下运行（用主仓库的 output/、cache/、roster）。
"""
import json, os, subprocess, sys

code = os.path.abspath(sys.argv[1])
out_root = os.path.abspath(sys.argv[2])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from trial_regress_cases import CASES  # noqa: E402

# --inputs <目录>：改用 regen_trial_inputs.py 重新生成的输入（<目录>/<名称>.json），插件与翻译的改动才会进入回归
inputs_dir = None
if "--inputs" in sys.argv:
    inputs_dir = os.path.abspath(sys.argv[sys.argv.index("--inputs") + 1])

total_ok = total = 0
fails = []
per = {}
for name, inp, insp, n in CASES:
    if inputs_dir is not None:
        inp = os.path.join(inputs_dir, name + ".json")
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
