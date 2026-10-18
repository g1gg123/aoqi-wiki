"""全部试用回归：逐场 replay，统计伤害逐点相等的段数（66 场）。

基线（2026-10-09，89 场，8da0b69）：--inputs 2550/3406（不含 trial-35 六场 2368/2902）。
「逐点相等或落在随机增伤区间」3325/3406（区间与中值同口径之后）。
旧基线（2026-10-07，含 trial-28～32 共 82 场）：重新生成的输入（--inputs）2339/2759（前 75 场仍 2302/2639；通用翻译第 1 批后 D 场 31→37）；旧的固定输入 2254/2601。
固定输入是当时的装配结果，插件与子句翻译的改动不会进入；验收插件/翻译类改动必须先跑
tools/regen_trial_inputs.py 再用 --inputs。

用法：python tools/trial_regress.py <代码目录（通常是 .）> <输出目录> [--inputs <新输入目录>] [--cases <用例 JSON>]
     [--skip-missing]
在主仓库目录下运行（用主仓库的 output/、cache/、roster）。
`--cases` 可换成外部用例清单（`[{"name","input","inspection","battle"}, …]`），
配合 `tools/remap_inspections.py` + `tools/regen_trial_inputs.py --cases` 做「原始 br 重新映射」回归。
`--skip-missing`：某场的输入（用 `--inputs` 时指新输入）或检查结果不存在时，打印
「跳过（缺少数据） <名称>」并跳过，不算失败；最后汇总行之后再打印「跳过 N 场」，跳过的场次不写进
summary.json。不带这个参数时行为与以前完全一样（2026-10-18 重建后仍有场次缺数据，见
docs/research/2026-10-18-试用回归重建规格.md）。
"""
import json, os, subprocess, sys

code = os.path.abspath(sys.argv[1])
out_root = os.path.abspath(sys.argv[2])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from trial_regress_cases import CASES  # noqa: E402
from regen_trial_inputs import load_cases  # noqa: E402

# --inputs <目录>：改用 regen_trial_inputs.py 重新生成的输入（<目录>/<名称>.json），插件与翻译的改动才会进入回归
inputs_dir = None
if "--inputs" in sys.argv:
    inputs_dir = os.path.abspath(sys.argv[sys.argv.index("--inputs") + 1])
cases = load_cases(sys.argv[sys.argv.index("--cases") + 1]) if "--cases" in sys.argv else CASES
# --skip-missing：缺数据的场次跳过（重建后 output/battle、output/sim 里仍有没恢复的场次）
skip_missing = "--skip-missing" in sys.argv

total_ok = total = total_fit = 0
fails = []
per = {}
skipped = 0
for name, inp, insp, n in cases:
    if inputs_dir is not None:
        inp = os.path.join(inputs_dir, name + ".json")
    if skip_missing and not (os.path.exists(inp) and os.path.exists(insp)):
        skipped += 1
        print("跳过（缺少数据）", name)
        continue
    out = os.path.join(out_root, name)
    cmd = [sys.executable, os.path.join(code, "battle_sim_main.py"), "replay", "--input", inp,
           "--inspection", insp, "--battle", str(n), "--out", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    path = os.path.join(out, "damage-samples.jsonl")
    if r.returncode != 0 or not os.path.exists(path):
        fails.append((name, r.returncode, (r.stderr or r.stdout)[-300:]))
        continue
    ok = cnt = fit = 0
    for line in open(path, encoding="utf-8"):
        s = json.loads(line)
        if s.get("predicted") is None or s.get("skip"):
            continue
        cnt += 1
        exact = abs(s["actual"] - s["predicted"]) < 0.5
        if exact:
            ok += 1
        # 带随机增伤的样本：落在预测区间内（含端点）也算对上
        rng = s.get("range")
        if exact or (rng is not None and rng[0] <= s["actual"] <= rng[1]):
            fit += 1
    per[name] = (ok, cnt, fit)
    total_ok += ok
    total_fit += fit
    total += cnt
print("场次", len(per), "/", len(cases), "逐点相等", total_ok, "/", total, "逐点相等或落在区间", total_fit, "/", total)
for f in fails:
    print("失败", f)
if skip_missing:
    print("跳过 %d 场" % skipped)
json.dump(per, open(os.path.join(out_root, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
