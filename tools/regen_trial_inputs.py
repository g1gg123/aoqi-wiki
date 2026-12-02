"""用当前代码重新生成试用回归的战斗输入，并沿用旧输入里的白板面板与手工增减的养成插件。

用法：python tools/regen_trial_inputs.py <代码目录> <新输入目录>
      [--cases <用例 JSON>] [--skip-missing] [--offline-cache] [--cache <官方缓存目录>]
在主仓库目录下运行（读主仓库的 output/、cache/）。生成后：
    python tools/trial_regress.py <代码目录> <输出目录> --inputs <新输入目录> [--cases <用例 JSON>]

旧输入（tools/trial_regress.py 的 CASES）是当时的装配结果，插件与子句翻译的后续改动不会进入它们。
本脚本按旧输入 scene.formation_affix 还原 --affix、sources.unit_panels 还原 --unit-panel、sources.formation_code.code 还原 --code；旧输入里养成插件（星神:/元魂:/星轮:）与
重新装配结果的差异视为当时用 --unit-plugin 手工增减，补成同样的参数后再生成一次。

**阵型加成（2026-12-02，Wave3 Stage 4.2）**：`--affix` 不再只看旧输入的 `scene.formation_affix`。
试用记录（检查结果同目录的 `manifest.json`，或 `docs/research/trial-batches/*.json` 的批次单）里
的 `left_code`/`right_code` 是**当时真正导入游戏的阵型代码**，顶层 `a` 就是阵型加成档位；
l3* 27 场旧输入写成 `null`/`0`（重建管线没带 `--affix`），而记录里两侧是 1（l3w1n-7056 左 0 右 1）。
优先用记录还原左右两侧（旧输入某一侧是非 0 整数＝显式配置时尊重旧输入），没有记录时行为不变。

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
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from trial_regress_cases import CASES, TRIAL_PLUGIN_OVERRIDES, WHITEBOARD_PANELS  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:                     # 供 `from aoqi_client...` 解阵型代码（脚本以 tools/ 为 sys.path[0]）
    sys.path.insert(0, ROOT)
from aoqi_client.formation_code import decode  # noqa: E402

PROGRESSION_PREFIXES = ("星神:", "元魂:", "星轮:")
WHITEBOARD_UID = "1:10001"                    # 战报里的白板精英（阵营 1、fighter_id 10001）
_PLUGIN_ARG = re.compile(r"^(\d+:\d+)=(-)?(.+)$")
TRIAL_BATCH_DIR = os.path.join(ROOT, "docs", "research", "trial-batches")
_TRIAL_BATCH_CACHE = None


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


def _explicit_affix(value):
    """旧输入里的**显式**阵型加成：0–9 的非 0 整数（bool 与 None 都不算）。"""
    return type(value) is int and 0 < value <= 9


def _code_affix(code):
    """阵型代码顶层 `a`（阵型加成档位 0–9）→ int；没有代码/解不开/非法时 None（不猜）。"""
    if not code:
        return None
    try:
        value = decode(str(code)).get("a")
    except Exception:                                  # 坏代码由后续生成步骤报，这里只按「没有」处理
        return None
    return value if type(value) is int and 0 <= value <= 9 else None


def _affix_pair(left_code, right_code):
    """左/右阵型代码 → {"0": 左加成, "1": 右加成}（各自可能为 None）。"""
    return {"0": _code_affix(left_code), "1": _code_affix(right_code)}


def _manifest_affixes(name, inspection):
    """检查结果同目录的 `manifest.json`（trial_auto 逐场记录）→ ({"0","1"}, 文件) 或 None。

    manifest 的 `experiments[].runs[].name` 就是场次名（如 `l3tg-a1-1`），`left_code`/`right_code`
    是那一场真正导入游戏的阵型；同一实验名下的多条 run 共用同一对代码。
    """
    if not inspection:
        return None
    path = os.path.join(os.path.dirname(os.path.abspath(inspection)), "manifest.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return None
    for experiment in data.get("experiments") or ():
        if not isinstance(experiment, dict):
            continue
        names = [experiment.get("name")]
        names += [run.get("name") for run in experiment.get("runs") or () if isinstance(run, dict)]
        if name not in names:
            continue
        pair = _affix_pair(experiment.get("left_code"), experiment.get("right_code"))
        if pair["0"] is None and pair["1"] is None:
            continue
        return pair, path
    return None


def _trial_batch_index():
    """`docs/research/trial-batches/*.json` 的实验清单 → [(实验名, 文件, 实验字典)]（只读一次）。"""
    global _TRIAL_BATCH_CACHE
    if _TRIAL_BATCH_CACHE is not None:
        return _TRIAL_BATCH_CACHE
    entries = []
    for path in sorted(glob.glob(os.path.join(TRIAL_BATCH_DIR, "*.json"))):
        try:
            with open(path, encoding="utf-8") as stream:
                data = json.load(stream)
        except (OSError, ValueError):
            continue
        for experiment in data.get("experiments") or ():
            if isinstance(experiment, dict) and experiment.get("name"):
                entries.append((str(experiment["name"]), path, experiment))
    _TRIAL_BATCH_CACHE = entries
    return entries


def _trial_batch_affixes(name):
    """批次单里「实验名是场次名前缀」的那一条 → ({"0","1"}, 文件) 或 None（最长前缀优先）。

    批次单记的是实验级代码（`l3w1n-7056`、`l3ss4-w4on`），场次名在其后加 `-1/-2`；
    后缀必须是空、`-` 或数字，避免 `l3ss4-w4on-probe` 之类误配。
    """
    best = None
    for experiment_name, path, experiment in _trial_batch_index():
        if not name.startswith(experiment_name):
            continue
        rest = name[len(experiment_name):]
        if rest and rest[0] not in "-0123456789":
            continue
        if best is None or len(experiment_name) > len(best[0]):
            best = (experiment_name, path, experiment)
    if best is None:
        return None
    pair = _affix_pair(best[2].get("left_code"), best[2].get("right_code"))
    if pair["0"] is None and pair["1"] is None:
        return None
    return pair, best[1]


def trial_affixes(name, inspection=None):
    """该场试用**真正使用**的阵型加成 → ({"0","1"}, 证据) 或 None；没有记录时不猜。

    证据顺序：① 检查结果同目录的 manifest（逐场记录，最精确）；② 批次单（实验名前缀）。
    """
    found = _manifest_affixes(name, inspection)
    if found is not None:
        return found[0], {"kind": "manifest", "file": found[1]}
    found = _trial_batch_affixes(name)
    if found is not None:
        return found[0], {"kind": "batch", "file": found[1]}
    return None


def affix_args(old, name=None, inspection=None):
    """本次生成要带的阵型加成参数 → (`--affix` / `--right-affix` 参数列表, 明细)。

    旧输入某一侧是**非 0 整数**（显式配置）时尊重旧输入；否则用试用记录里的阵型代码还原。
    右阵加成只有在拿到记录时才写（旧行为不传 `--right-affix`，保持 68 场历史口径不变）。
    明细写进 `regen-report.json`，便于逐场审计（左右各自来源）。
    """
    scene = (old.get("scene") or {}).get("formation_affix")
    scene = scene if isinstance(scene, dict) else {}
    old_left, old_right = scene.get("0"), scene.get("1")
    found = trial_affixes(name, inspection) if name else None
    pair, evidence = (found if found is not None else ({}, None))
    left_source = right_source = "旧输入"
    left = old_left if _explicit_affix(old_left) else None
    right = old_right if _explicit_affix(old_right) else None
    if pair.get("0") is not None and left is None:
        left, left_source = pair["0"], "试用记录"
    if pair.get("1") is not None and right is None:
        right, right_source = pair["1"], "试用记录"
    if left is None:
        left, left_source = 0, "默认"
    if right is None:
        right, right_source = 0, "默认"
    args = ["--affix", str(left)]
    if right:
        args += ["--right-affix", str(right)]
    detail = {"left": left, "left_source": left_source,
              "right": right, "right_source": right_source,
              "evidence": (evidence or {}).get("kind"),
              "evidence_file": (evidence or {}).get("file")}
    return args, detail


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
        affix_arguments, affix_detail = affix_args(old, name, insp)
        base_args = (affix_arguments + _panel_args(old, WHITEBOARD_PANELS.get(name))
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
                        # Wave3 Stage 4.2：左右阵型加成与来源（旧输入 / 试用记录 / 默认）
                        "affix": affix_detail,
                        "refill_template_stargods": refill}
        print(name, "覆盖表", len(overrides) // 2, "处；手工养成插件", len(plugin_args) // 2,
              "处；插件差异单位", len(diff), "；阵型加成", affix_detail["left"], "/",
              affix_detail["right"], "(", affix_detail["left_source"], "/",
              affix_detail["right_source"], ")")
    json.dump(report, open(os.path.join(out_root, "regen-report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
