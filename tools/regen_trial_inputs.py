"""用当前代码重新生成试用回归的战斗输入，并沿用旧输入里的白板面板与手工增减的养成插件。

用法：python tools/regen_trial_inputs.py <代码目录> <新输入目录>
      [--cases <用例 JSON>] [--skip-missing] [--offline-cache] [--cache <官方缓存目录>]
在主仓库目录下运行（读主仓库的 output/、cache/）。生成后：
    python tools/trial_regress.py <代码目录> <输出目录> --inputs <新输入目录> [--cases <用例 JSON>]

旧输入（tools/trial_regress.py 的 CASES）是当时的装配结果，插件与子句翻译的后续改动不会进入它们。
本脚本按旧输入 scene.formation_affix 还原 --affix、sources.unit_panels 还原 --unit-panel、sources.formation_code.code 还原 --code；旧输入里养成插件（星神:/元魂:/星轮:）与
重新装配结果的差异视为当时用 --unit-plugin 手工增减，补成同样的参数后再生成一次。

**「手工增减」的判据（2026-11-09 第十八轮 H10 起，顺序写死）**：
1. 旧输入 `sources.unit_plugins` 自己记下的 `{uid, op, plugin}` 最优先——记了 remove 就照旧删、
   记了 add 就照旧加（10-05-anmoyan 末炎、10-05-siling 死令的 `星神:诛敌不息` 就在这一条上）；
2. 否则看该单位是否**重识别**（`reidentified_units`：旧输入 `sources.trial_template` 没有该单位、
   或模板号与本次装配不同）——是就**两个方向都不猜**，把新装配的养成插件保留（天觉 7573/7580
   的 `星神:气贯星河`/`星神:神圣守护` 因此不再被当成手工删除；这一条会让这部分输入的读数换代）；
3. 都不是 ⇒ 仍按「旧输入缺的当手工删、多出的当手工加」补参数（旧行为不变）。
`regen-report.json` 每场的 `reidentified` 记下第 2 条命中的单位与模板号（旧 → 新）。

场次在 trial_regress_cases.WHITEBOARD_PANELS 里时，白板精英的面板由那里的数值提供（合并进
旧输入的 unit_panels，同一 uid 的字段以它为准，其他 uid 原样保留），供 tools/whiteboard_panel_probe.py 探测后补齐。
场次在 trial_regress_cases.TRIAL_PLUGIN_OVERRIDES 里时（试用时手动卸下的养成插件，如冥皇与末炎的
诛敌不息），那些 `--unit-plugin` 项放进 base_args 与第一次装配一起传，并与 `_plugin_args` 的手工插件参数
合并去重（override_args / merge_plugin_args）；两边冲突时以覆盖表为准并打印提示。
tools/whiteboard_panel_probe.py 复用 override_args / merge_plugin_args，走同一套参数拼接。

`--cases <用例 JSON>`：改用外部用例清单（`[{"name","input","inspection","battle"}, …]`，
可由 `tools/remap_inspections.py` 生成），用于「从原始 br 重新映射 inspection」后的回归；覆盖表按名称同样生效。
`--skip-missing`：旧输入或检查结果不存在的场次跳过（`regen-report.json` 里记 `{"skipped": "缺少数据"}`，
并打印「跳过（缺少数据） <名称>」）；不带时行为不变。2026-10-18 重建后仍有场次缺数据，
见 docs/research/2026-10-18-试用回归重建规格.md。
`--offline-cache`：只读 `--cache` 指向的本地缓存读官方资源，不联网。
`--no-refill-template-stargods`：回退到 2026-11-09 之前的口径（重识别单位缺的养成插件仍按
「试用时手工删过」补成删除参数）——补回前后的 A/B 就靠它，不用改代码。
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from trial_regress_cases import CASES, TRIAL_PLUGIN_OVERRIDES, WHITEBOARD_PANELS  # noqa: E402

PROGRESSION_PREFIXES = ("星神:", "元魂:", "星轮:")
WHITEBOARD_UID = "1:10001"                    # 战报里的白板精英（阵营 1、fighter_id 10001）
_PLUGIN_ARG = re.compile(r"^(\d+:\d+)=(-)?(.+)$")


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


def parse_plugin_arg(spec):
    """`阵营:单位ID=插件ID`（加）或 `阵营:单位ID=-插件ID`（去）→ (uid, op, 插件ID)。"""
    match = _PLUGIN_ARG.match((spec or "").strip())
    if not match:
        raise ValueError("--unit-plugin 写法应为「阵营:单位ID=[-]插件ID」：%s" % spec)
    return match.group(1), ("remove" if match.group(2) else "add"), match.group(3)


def plugin_args(specs):
    """项列表 → `--unit-plugin` 参数对列表。"""
    args = []
    for spec in specs or ():
        args += ["--unit-plugin", spec]
    return args


def split_plugin_args(args):
    """`--unit-plugin <项>` 参数对列表 → 项列表；不是成对写法时抛 ValueError。"""
    if len(args) % 2:
        raise ValueError("--unit-plugin 参数应为「--unit-plugin 项」成对出现：%r" % (list(args),))
    specs = []
    for index in range(0, len(args), 2):
        if args[index] != "--unit-plugin":
            raise ValueError("--unit-plugin 参数应为「--unit-plugin 项」成对出现：%r" % (list(args),))
        specs.append(args[index + 1])
    return specs


def override_args(name):
    """TRIAL_PLUGIN_OVERRIDES 里该场次的项 → --unit-plugin 参数；没有该场次时返回空列表。"""
    return plugin_args(TRIAL_PLUGIN_OVERRIDES.get(name) or ())


def merge_plugin_args(overrides, extra):
    """覆盖表参数与手工插件参数合并去重 → (合并后的参数列表, 提示列表)。

    同一 uid、同一插件的增减不能互相抵消或重复：同一 (uid, 插件) 只留一条。
    冲突（一边要加、一边要去）时以覆盖表为准，并把被否掉的那一项写成提示。
    """
    merged = split_plugin_args(overrides)
    ops = {}
    for spec in merged:
        uid, op, pid = parse_plugin_arg(spec)
        ops[(uid, pid)] = op
    notes = []
    for spec in split_plugin_args(extra):
        uid, op, pid = parse_plugin_arg(spec)
        if (uid, pid) in ops:
            if ops[(uid, pid)] != op:
                notes.append("单位 %s 的插件 %s：手工增减要「%s」，覆盖表要「%s」，按覆盖表取" % (
                    uid, pid, "加上" if op == "add" else "去掉",
                    "加上" if ops[(uid, pid)] == "add" else "去掉"))
            continue
        ops[(uid, pid)] = op
        merged.append(spec)
    return plugin_args(merged), notes


def panel_args(panels):
    """面板清单 → --unit-panel 参数（与旧输入的 sources.unit_panels 同一写法）。"""
    args = []
    for item in panels or []:
        fields = ",".join("%s=%s" % (k, v) for k, v in item["panel"].items())
        args += ["--unit-panel", "%s=%s" % (item["uid"], fields)]
    return args


def merge_unit_panels(old_panels, uid, panel):
    """把白板面板并入旧输入的 unit_panels → 新列表（不改动入参）。

    同一个 uid 的字段以 panel 为准，其他 uid 原样保留；旧列表里没有该 uid 时追加到末尾。
    apply_unit_panels 会把 sources.unit_panels 整个替换成本次传入的列表，所以合并后只传一次，
    不能让同一 uid 出现两条互相覆盖的记录。
    """
    merged = []
    found = False
    for item in old_panels or []:
        record = {"uid": item["uid"], "panel": dict(item.get("panel") or {})}
        if item["uid"] == uid:
            record["panel"].update(panel)
            found = True
        merged.append(record)
    if not found:
        merged.append({"uid": uid, "panel": dict(panel)})
    return merged


def _panel_args(old, panel, whiteboard_uid=WHITEBOARD_UID):
    """本次生成的 --unit-panel：旧输入的面板 + 该场的白板面板（同一 uid 合并成一条）。

    panel 为 None（该场次没有白板面板）时只还原旧输入的面板。
    """
    panels = (old.get("sources") or {}).get("unit_panels") or []
    if panel:
        panels = merge_unit_panels(panels, whiteboard_uid, panel)
    return panel_args(panels)


def _plugin_args(old, new, refill_template_stargods=True):
    """旧输入相对新装配多出/缺少的养成插件 → --unit-plugin 参数。

    **旧输入自己记下的手工增减优先**（`sources.unit_plugins`，`{uid, op, plugin}`）：
    记了 `remove` 就照旧删、记了 `add` 就照旧加——这是「试用时手工改过」的直接证据。

    **重识别单位不再猜手工增减**（2026-11-09 第十八轮 H10）：该单位在旧输入里
    `sources.trial_template` 没有记录、或模板号与本次装配不同时，视为「当时没识别 / 模板换代」，
    旧输入缺的模板星神（如天觉 7573/7580 的 `星神:气贯星河`、`星神:神圣守护`）是**装配换代**
    的结果，不是试用时手工删的 ⇒ 两个方向都不生成参数，差异只进 `regen-report.json` 的
    `reidentified`。判据见 `reidentified_units`；没有命中这两条的单位行为完全不变。

    `refill_template_stargods=False`（命令行 `--no-refill-template-stargods`）恢复 2026-11-09 之前
    的口径：重识别单位也按「旧输入缺的当手工删」补成删除参数。回退时读数回到补回前（见交付说明）。
    """
    args = []
    recorded = unit_plugin_ops(old)
    reidentified = reidentified_units(old, new) if refill_template_stargods else {}
    new_units = {u["uid"]: u for u in new.get("units") or []}
    for unit in old.get("units") or []:
        fresh = new_units.get(unit["uid"])
        if fresh is None:
            continue
        uid = unit["uid"]
        old_ids, new_ids = _ids(unit), _ids(fresh)
        for pid in sorted(old_ids - new_ids):
            if not (pid and pid.startswith(PROGRESSION_PREFIXES)):
                continue
            if recorded.get((uid, pid)) == "add":
                args += ["--unit-plugin", "%s=%s" % (uid, pid)]
            elif uid in reidentified:
                continue
            else:
                args += ["--unit-plugin", "%s=%s" % (uid, pid)]
        for pid in sorted(new_ids - old_ids):
            if not (pid and pid.startswith(PROGRESSION_PREFIXES)):
                continue
            if recorded.get((uid, pid)) == "remove":
                args += ["--unit-plugin", "%s=-%s" % (uid, pid)]
            elif uid in reidentified:
                continue
            else:
                args += ["--unit-plugin", "%s=-%s" % (uid, pid)]
    return args


def unit_plugin_ops(data):
    """旧输入里记下的手工养成插件操作 → {(uid, 插件ID): "add"|"remove"}（纯函数）。

    `sources.unit_plugins` 是 `--unit-plugin` 应用后的记账；缺这个键（早期输入或没手工改过）
    时返回空字典。只认带 `uid`/`plugin` 的字典项，`op` 不是 add/remove 的忽略。
    """
    out = {}
    for item in ((data.get("sources") or {}).get("unit_plugins") or []):
        if not isinstance(item, dict):
            continue
        uid, plugin, op = item.get("uid"), item.get("plugin"), item.get("op")
        if not uid or not plugin or op not in ("add", "remove"):
            continue
        out[(uid, plugin)] = op
    return out


def unit_templates(data):
    """输入里 `sources.trial_template` 的单位 → 模板号（没有该记账时为空字典）。

    `sources.trial_template` 由 `aoqi_sim/inputs.py` 在按养成模板重建单位时写，键是单位 uid，
    `template` 是当时选中的模板号（2/3/5）。旧输入缺这个键，说明当时该单位没走到模板装配。
    """
    out = {}
    for uid, item in ((data.get("sources") or {}).get("trial_template") or {}).items():
        if isinstance(item, dict):
            out[uid] = item.get("template")
    return out


def reidentified_units(old, new):
    """「旧输入里识别/模板变了」的单位 → {uid: [旧模板号, 新模板号]}（纯函数）。

    判据只用输入自己的记账（不读产品代码、不改产品）：
      1. 旧输入**没有**该单位的 `sources.trial_template` 记录、新装配有 ⇒ 当时没识别/没定模板；
      2. 两边都有但模板号不同 ⇒ 模板换代（如天觉模板 5 → 3）。
    这两种情况下旧输入缺的养成插件属于装配换代，不能当「试用时手工删除」补回去
    （历史缺口：7573 拿到正确面板却没有 `星神:气贯星河`/`星神:神圣守护`，7580 自 2026-10-21 同样缺）。
    """
    old_templates, new_templates = unit_templates(old), unit_templates(new)
    uid_order = [unit["uid"] for unit in old.get("units") or []]
    uid_order += [unit["uid"] for unit in new.get("units") or [] if unit["uid"] not in uid_order]
    changed = {}
    for uid in uid_order:
        before, after = old_templates.get(uid), new_templates.get(uid)
        if after is None:
            continue
        if before is None or before != after:
            changed[uid] = [before, after]
    return changed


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
    # --skip-missing：旧输入或检查结果不存在的场次跳过（重建后仍有没恢复的场次）
    skip_missing = "--skip-missing" in argv
    # --no-refill-template-stargods：回退到 2026-11-09 之前的「插件补回」口径（重识别单位也按手工删处理）
    refill = "--no-refill-template-stargods" not in argv
    os.makedirs(out_root, exist_ok=True)
    report = {}
    for name, inp, insp, n in cases:
        if skip_missing and not (os.path.exists(inp) and os.path.exists(insp)):
            report[name] = {"skipped": "缺少数据"}
            print("跳过（缺少数据）", name)
            continue
        old = json.load(open(inp, encoding="utf-8"))
        out = os.path.join(out_root, name + ".json")
        overrides = override_args(name)
        base_args = (["--affix", _affix(old)] + _panel_args(old, WHITEBOARD_PANELS.get(name))
                     + resource_args)
        formation = ((old.get("sources") or {}).get("formation_code") or {}).get("code")
        if formation:                             # 阵型代码提供赋能目标、英雄技、生效通灵技（战报不记录）
            base_args += ["--code", formation]
        try:
            # 覆盖表（试用时手动卸下的养成插件）放进第一次装配：不带它的话，_plugin_args 会把
            # 旧输入多出的那个插件当成「当时手工加上」，第二次装配又补回来。
            new = _generate(code, insp, n, out, base_args + overrides)
            plugin_args = _plugin_args(old, new, refill_template_stargods=refill)
            merged, notes = merge_plugin_args(overrides, plugin_args)
            for note in notes:
                print("提示", name, note)
            if plugin_args:
                new = _generate(code, insp, n, out, base_args + merged)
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
        report[name] = {"override_args": overrides, "unit_plugin_args": plugin_args,
                        "merged_plugin_args": merged, "override_notes": notes, "plugin_diff": diff,
                        # 第十八轮 H10：这些单位是「重识别 / 模板换代」，养成插件差异不猜手工增减
                        "reidentified": reidentified_units(old, new),
                        "refill_template_stargods": refill}
        print(name, "覆盖表", len(overrides) // 2, "处；手工养成插件", len(plugin_args) // 2,
              "处；插件差异单位", len(diff))
    json.dump(report, open(os.path.join(out_root, "regen-report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
