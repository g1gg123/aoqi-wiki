"""用当前代码重新生成试用回归的战斗输入，并沿用旧输入里的白板面板与手工增减的养成插件。

用法：python tools/regen_trial_inputs.py <代码目录> <新输入目录>
      [--cases <用例 JSON>] [--offline-cache] [--cache <官方缓存目录>]
在主仓库目录下运行（读主仓库的 output/、cache/）。生成后：
    python tools/trial_regress.py <代码目录> <输出目录> --inputs <新输入目录> [--cases <用例 JSON>]

旧输入（tools/trial_regress.py 的 CASES）是当时的装配结果，插件与子句翻译的后续改动不会进入它们。
本脚本按旧输入 scene.formation_affix 还原 --affix、sources.unit_panels 还原 --unit-panel、sources.formation_code.code 还原 --code；旧输入里养成插件（星神:/元魂:/星轮:）与
重新装配结果的差异视为当时用 --unit-plugin 手工增减，补成同样的参数后再生成一次。

`--cases <用例 JSON>`：改用外部用例清单（`[{"name","input","inspection","battle"}, …]`，
可由 `tools/remap_inspections.py` 生成），用于「从原始 br 重新映射 inspection」后的回归。
`--offline-cache`：只读 `--cache` 指向的本地缓存读官方资源，不联网。
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from trial_regress_cases import CASES  # noqa: E402

PROGRESSION_PREFIXES = ("星神:", "元魂:", "星轮:")


def load_cases(path):
    """用例清单 → [(名称, 旧输入, 检查结果, 场次)]；兼容字典与列表两种写法。"""
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    items = data.get("cases") if isinstance(data, dict) else data
    out = []
    for item in items or []:
        if isinstance(item, dict):
            out.append((item["name"], item["input"], item["inspection"], int(item.get("battle") or 1)))
        else:
            out.append(tuple(item))
    return out


def _ids(unit):
    return {p if isinstance(p, str) else p.get("id") for p in unit.get("plugins") or []}


def _panel_args(old):
    args = []
    for item in (old.get("sources") or {}).get("unit_panels") or []:
        fields = ",".join("%s=%s" % (k, v) for k, v in item["panel"].items())
        args += ["--unit-panel", "%s=%s" % (item["uid"], fields)]
    return args


def _plugin_args(old, new):
    """旧输入相对新装配多出/缺少的养成插件 → --unit-plugin 参数。"""
    args = []
    new_units = {u["uid"]: u for u in new.get("units") or []}
    for unit in old.get("units") or []:
        fresh = new_units.get(unit["uid"])
        if fresh is None:
            continue
        old_ids, new_ids = _ids(unit), _ids(fresh)
        for pid in sorted(old_ids - new_ids):
            if pid and pid.startswith(PROGRESSION_PREFIXES):
                args += ["--unit-plugin", "%s=%s" % (unit["uid"], pid)]
        for pid in sorted(new_ids - old_ids):
            if pid and pid.startswith(PROGRESSION_PREFIXES):
                args += ["--unit-plugin", "%s=-%s" % (unit["uid"], pid)]
    return args


def _affix(old):
    """旧输入我方（阵营 0）的阵型加成：scene.formation_affix 形如 {"0": 8, "1": 0}，没有时为 0。"""
    affix = ((old.get("scene") or {}).get("formation_affix") or {}).get("0")
    return str(affix or 0)


def _keep_active_psychic(old, new):
    """没有阵型代码时，沿用旧输入里手工指定的生效通灵技（多位通灵师的试用场次靠它）；有改动返回真。"""
    kept = ((old.get("scene") or {}).get("active_psychic") or {})
    fresh = new.setdefault("scene", {}).setdefault("active_psychic", {"0": None, "1": None})
    changed = False
    for team, skill in kept.items():
        if skill is not None and fresh.get(team) is None:
            fresh[team] = skill
            changed = True
    return changed


def _generate(code, insp, n, out, extra):
    cmd = [sys.executable, os.path.join(code, "battle_sim_main.py"), "from-report", "--inspection", insp,
           "--battle", str(n), "--trial", "--out", out] + extra
    # 本机 Python 偶发进程内异常（access violation、类型错乱，同一命令重跑即正常，原因未查明），最多试 3 次
    for _ in range(3):
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            return json.load(open(out, encoding="utf-8"))
    raise RuntimeError((r.stderr or r.stdout)[-400:])


def main():
    argv = sys.argv[1:]
    code = os.path.abspath(argv[0])
    out_root = os.path.abspath(argv[1])
    cases = CASES
    if "--cases" in argv:
        cases = load_cases(argv[argv.index("--cases") + 1])
    resource_args = []
    if "--offline-cache" in argv:
        resource_args.append("--offline-cache")
    if "--cache" in argv:
        resource_args += ["--cache", argv[argv.index("--cache") + 1]]
    os.makedirs(out_root, exist_ok=True)
    report = {}
    for name, inp, insp, n in cases:
        old = json.load(open(inp, encoding="utf-8"))
        out = os.path.join(out_root, name + ".json")
        base_args = ["--affix", _affix(old)] + _panel_args(old) + resource_args
        formation = ((old.get("sources") or {}).get("formation_code") or {}).get("code")
        if formation:                             # 阵型代码提供赋能目标、英雄技、生效通灵技（战报不记录）
            base_args += ["--code", formation]
        try:
            new = _generate(code, insp, n, out, base_args)
            plugin_args = _plugin_args(old, new)
            if plugin_args:
                new = _generate(code, insp, n, out, base_args + plugin_args)
        except RuntimeError as e:
            # 第二次装配（带手工养成插件）失败时，第一次装配写下的文件不含手工插件，留着会被当成新输入重放
            # （第五点复验：t3-5、trial-11-2 因此逐点相等大幅下降），失败一律删掉输出文件。
            if os.path.exists(out):
                os.remove(out)
            report[name] = {"error": str(e)}
            print("失败", name, str(e)[-200:])
            continue
        if not formation and _keep_active_psychic(old, new):
            json.dump(new, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        diff = {}
        new_units = {u["uid"]: u for u in new.get("units") or []}
        for unit in old.get("units") or []:
            fresh = new_units.get(unit["uid"])
            if fresh is None:
                diff[unit["uid"]] = "新输入缺少该单位"
                continue
            added, removed = sorted(_ids(fresh) - _ids(unit)), sorted(_ids(unit) - _ids(fresh))
            if added or removed:
                diff[unit["uid"]] = {"name": unit.get("name"), "新增": added, "去掉": removed}
        report[name] = {"unit_plugin_args": plugin_args, "plugin_diff": diff}
        print(name, "手工养成插件", len(plugin_args) // 2, "处；插件差异单位", len(diff))
    json.dump(report, open(os.path.join(out_root, "regen-report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
