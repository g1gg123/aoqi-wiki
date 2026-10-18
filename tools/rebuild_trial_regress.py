"""按重建清单重新生成试用回归的检查结果与战斗输入。

用法：python tools/rebuild_trial_regress.py <代码目录> [--root <数据根目录，默认当前目录>]
      [--only 名称1,名称2] [--group 基线|新增] [--force] [--offline-cache]
      [--cache <官方缓存目录>] [--report <报告路径>]

2026-10-18 清理 tmp/ 时误删了 output/battle、output/sim、output/regress，89 场试用回归的旧输入与
检查结果随之丢失（见 docs/research/2026-10-18-试用回归重建规格.md）。原始抓包已不在，只剩
output/精灵试用/ 下 My 登录器保存的战报 JSON；本脚本按 tools/trial_rebuild_sources.py 的清单逐场：

    python <代码目录>/battle_report_main.py --json <source> --out <检查结果所在目录>   → inspection
    python <代码目录>/battle_sim_main.py from-report --trial --inspection … --out …    → input

面板（清单 panels + trial_regress_cases.WHITEBOARD_PANELS 按场次名取）、试用时手动增减的养成插件
（trial_regress_cases.TRIAL_PLUGIN_OVERRIDES）与资源参数都与 tools/regen_trial_inputs.py 同一套拼法，
面板合并复用它的 merge_unit_panels / panel_args。

清单里 source 为 None 的场次只检查检查结果与输入是否都还在（原样保留／缺少数据），不生成任何东西；
source 不存在记「源缺失」；生成失败记「检查结果失败」／「输入失败」（失败时删掉半成品输入）。
只写检查结果、输入与报告这三类路径。报告默认写到 <root>/output/regress/rebuild-report.json；
有失败类状态时退出码为 1，否则为 0。

`--only` 与 `--group` 用来在真机缺数据时只补一部分场次；`--force` 用于已有结果也要按当前代码重跑。
`--offline-cache`、`--cache` 原样透传给 battle_sim_main.py。
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import regen_trial_inputs  # noqa: E402
import trial_regress_cases  # noqa: E402
from trial_rebuild_sources import SOURCES  # noqa: E402

WHITEBOARD_UID = regen_trial_inputs.WHITEBOARD_UID   # 战报里的白板精英（阵营 1、fighter_id 10001）
DEFAULT_REPORT = os.path.join("output", "regress", "rebuild-report.json")
TRIES = 3            # 本机 Python 偶发进程内异常（同一命令重跑即正常，原因未查明），最多试 3 次
ERROR_TAIL = 400     # 失败时记 stderr 末尾的字数
FAIL_STATUSES = ("检查结果失败", "输入失败")


def default_runner(cmd):
    """默认执行器：用 subprocess.run 起真实子进程 → (退出码, stdout, stderr)。"""
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout, done.stderr


def _resolve(root, path):
    """清单里的相对路径按 root 解析；已是绝对路径时原样返回。"""
    return os.path.normpath(os.path.join(root, path))


def _tail(text):
    return (text or "")[-ERROR_TAIL:]


def _run(runner, cmd, commands):
    """执行一条命令并记进 commands；退出码非 0 时最多重试到 3 次（照 regen_trial_inputs._generate）。"""
    result = (1, "", "")
    for _ in range(TRIES):
        commands.append(list(cmd))
        result = runner(cmd)
        if result[0] == 0:
            break
    return result


def _is_int(text):
    try:
        int(text)
    except ValueError:
        return False
    return True


def parse_panels(specs):
    """清单里的面板项（`阵营:单位ID=字段=数值,…`）→ [{"uid", "panel"}]，同一 uid 的多项合并。

    写法与 battle_sim_main.py 的 --unit-panel 一致（tools/regen_trial_inputs.py 还原旧输入时也用它）。
    """
    records = []
    by_uid = {}
    for spec in specs or ():
        uid, _, fields = str(spec).partition("=")
        uid = uid.strip()
        if not uid or not fields.strip():
            raise ValueError("面板项写法应为「阵营:单位ID=字段=数值,…」：%s" % spec)
        panel = {}
        for item in fields.split(","):
            key, _, value = item.partition("=")
            key, value = key.strip(), value.strip()
            if not key or not value:
                raise ValueError("面板项写法应为「阵营:单位ID=字段=数值,…」：%s" % spec)
            panel[key] = int(value) if _is_int(value) else value
        if uid not in by_uid:
            by_uid[uid] = {"uid": uid, "panel": {}}
            records.append(by_uid[uid])
        by_uid[uid]["panel"].update(panel)
    return records


def unit_panel_args(entry):
    """本场的 --unit-panel 参数：清单 panels + 该场白板面板（同一 uid 合并成一条）。

    白板面板按场次名取 trial_regress_cases.WHITEBOARD_PANELS（调用时查表，便于测试替换）。
    """
    panels = parse_panels(entry.get("panels"))
    whiteboard = trial_regress_cases.WHITEBOARD_PANELS.get(entry["name"])
    if whiteboard:
        panels = regen_trial_inputs.merge_unit_panels(panels, WHITEBOARD_UID, whiteboard)
    return regen_trial_inputs.panel_args(panels)


def inspection_command(code, source, inspection):
    """检查结果命令：`.pcapng` 结尾的源用 --pcap，其他一律 --json；--out 给检查结果所在目录。"""
    flag = "--pcap" if str(source).lower().endswith(".pcapng") else "--json"
    return [sys.executable, os.path.join(code, "battle_report_main.py"), flag, source,
            "--out", os.path.dirname(inspection)]


def input_command(code, entry, inspection, input_path, resource_args=()):
    """战斗输入命令：from-report --trial，附阵型加成、阵型代码、面板、覆盖表插件与资源参数。"""
    args = [sys.executable, os.path.join(code, "battle_sim_main.py"), "from-report",
            "--inspection", inspection, "--battle", str(entry.get("battle") or 1),
            "--trial", "--out", input_path, "--affix", str(entry.get("affix") or 0)]
    if entry.get("code"):
        args += ["--code", entry["code"]]
    args += unit_panel_args(entry)
    args += regen_trial_inputs.override_args(entry["name"])
    args += list(resource_args)
    return args


def _rebuild_one(entry, code, root, runner, force, resource_args):
    """重建一场 → 结果记录 {name, group, status, commands, error}。"""
    inspection = _resolve(root, entry["inspection"])
    input_path = _resolve(root, entry["input"])
    record = {"name": entry["name"], "group": entry.get("group"), "status": None,
              "commands": [], "error": None}
    source = entry.get("source")
    # 1. 检查结果与输入都还在：只核对，不生成任何东西
    if source is None:
        record["status"] = "原样保留" if os.path.exists(inspection) and os.path.exists(input_path) \
            else "缺少数据"
        return record
    # 2. 幸存战报本身不在
    source_path = _resolve(root, source)
    if not os.path.exists(source_path):
        record["status"] = "源缺失"
        return record
    had_inspection, had_input = os.path.exists(inspection), os.path.exists(input_path)
    # 3. 检查结果
    if force or not had_inspection:
        os.makedirs(os.path.dirname(inspection) or root, exist_ok=True)
        rc, out, err = _run(runner, inspection_command(code, source_path, inspection),
                            record["commands"])
        if rc != 0 or not os.path.exists(inspection):
            # battle_report_main 退出码非 0 时也可能已写出检查结果（抓包不完整等）；
            # 本次新写的删掉，免得下次不带 --force 重跑时被当成有效结果
            if not had_inspection and os.path.exists(inspection):
                os.remove(inspection)
            record["status"] = "检查结果失败"
            record["error"] = _tail(err or out)
            return record
    # 4. 战斗输入
    if force or not os.path.exists(input_path):
        os.makedirs(os.path.dirname(input_path) or root, exist_ok=True)
        rc, out, err = _run(runner, input_command(code, entry, inspection, input_path, resource_args),
                            record["commands"])
        if rc != 0 or not os.path.exists(input_path):
            # 半成品输入留着会被当成新输入重放（regen_trial_inputs.py 的先例），失败一律删掉
            if os.path.exists(input_path):
                os.remove(input_path)
            record["status"] = "输入失败"
            record["error"] = _tail(err or out)
            return record
    if not force and had_inspection and had_input:
        record["status"] = "已存在"
    elif not force and (had_inspection or had_input):
        record["status"] = "已补齐"
    else:
        record["status"] = "已生成"
    return record


def rebuild(entries, code, root, runner, force=False, resource_args=()):
    """按清单逐场重建 → 结果列表（每项 {name, group, status, commands, error}）。

    runner(cmd) -> (退出码, stdout, stderr)；测试时注入假实现，默认用 subprocess.run。
    所有路径相对 root 解析；只写检查结果、输入与报告这三类路径。
    """
    code = os.path.abspath(code)
    root = os.path.abspath(root)
    return [_rebuild_one(entry, code, root, runner, force, tuple(resource_args))
            for entry in entries]


def select_entries(entries, only=None, group=None):
    """按 --only（逗号分隔的场次名）与 --group 过滤清单。"""
    wanted = None
    if only:
        wanted = {item.strip() for item in only.split(",") if item.strip()}
    selected = []
    for entry in entries:
        if wanted is not None and entry["name"] not in wanted:
            continue
        if group and entry.get("group") != group:
            continue
        selected.append(entry)
    return selected


def count_statuses(results):
    """结果列表 → {状态: 数量}。"""
    counts = {}
    for record in results:
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    return counts


def write_report(path, results):
    """写报告 JSON（generated_at / cases / counts）；目录不存在时先建。"""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    report = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "cases": results, "counts": count_statuses(results)}
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=1)
    return report


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="按 tools/trial_rebuild_sources.py 的清单重建试用回归的检查结果与战斗输入")
    parser.add_argument("code", help="代码目录（含 battle_report_main.py 与 battle_sim_main.py，通常是仓库根目录）")
    parser.add_argument("--root", default=".", help="数据根目录：清单里的相对路径按它解析，默认当前目录")
    parser.add_argument("--only", help="只处理这些场次（逗号分隔的场次名，同 --group 一起用时取交集）")
    parser.add_argument("--group", choices=("基线", "新增"),
                        help="只处理这一组：基线（原 89 场）或新增（原不在回归里的幸存战报）")
    parser.add_argument("--force", action="store_true",
                        help="检查结果或输入已存在时也重新生成（默认跳过已存在的）")
    parser.add_argument("--offline-cache", action="store_true",
                        help="只读本地缓存读官方资源、不联网（原样透传给 battle_sim_main.py）")
    parser.add_argument("--cache", help="官方资源缓存目录（原样透传给 battle_sim_main.py）")
    parser.add_argument("--report",
                        help="报告路径，默认 <root>/output/regress/rebuild-report.json（相对路径也按 --root 解析）")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    code = os.path.abspath(args.code)
    root = os.path.abspath(args.root)
    resource_args = []
    if args.offline_cache:
        resource_args.append("--offline-cache")
    if args.cache:
        resource_args += ["--cache", args.cache]
    entries = select_entries(SOURCES, only=args.only, group=args.group)
    results = rebuild(entries, code, root, default_runner, force=args.force,
                      resource_args=resource_args)
    for record in results:
        line = "%-28s %s" % (record["name"], record["status"])
        if record["error"]:
            line += "：%s" % record["error"].replace("\n", " ").strip()
        print(line)
    counts = count_statuses(results)
    print("合计 %d 场：%s" % (len(results), "，".join("%s %d" % (key, counts[key])
                                                    for key in sorted(counts))))
    # 报告路径与清单里的路径同一口径：相对路径按 root 解析
    report_path = _resolve(root, args.report) if args.report else os.path.join(root, DEFAULT_REPORT)
    write_report(report_path, results)
    print("报告：%s" % report_path)
    failed = [record["name"] for record in results if record["status"] in FAIL_STATUSES]
    if failed:
        print("失败 %d 场：%s" % (len(failed), "、".join(failed)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
