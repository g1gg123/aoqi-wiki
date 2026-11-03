"""白板面板探测：逐场试出白板精英（raceId 166645）的超攻/超防/生命，供 WHITEBOARD_PANELS 使用。

用法：python tools/whiteboard_panel_probe.py <代码目录> <输出目录> [--cases 名称,名称,...]
在主仓库目录运行（脚本按相对路径读 output/、cache/；第一个参数指向工作树代码，与
tools/regen_trial_inputs.py 相同）。

对每场：
1. 读旧输入，复用 tools/regen_trial_inputs.py 的 _affix/_panel_args/_generate/_plugin_args 拼参数
   （白板面板经 merge_unit_panels 并入旧输入的 unit_panels，与 regen 同一条链路）；
   试用时手动卸下的养成插件经 regen.override_args / regen.merge_plugin_args 一并带上
   （见 trial_regress_cases.TRIAL_PLUGIN_OVERRIDES），与 regen 完全同一套拼接。
2. 攻击：白板作为来源时的掉血众数 d → 攻击 = (d − 1) × 20 − 3600（白板保底伤害
   floor(5% × (攻击 + 3600)) + 1 的反解）。没有出伤样本时记 100000 并写明「无出伤样本，按实验单默认」。
3. 生命：检查结果里白板的 max_hp（取整）。
4. 防御候选：DEFENSE_CANDIDATES，逐个生成输入并重放，读 damage-samples.jsonl。
5. 只统计 target 是白板的样本：可比较（predicted 非 None 且无 skip）、逐点相等（|差| < 0.5）、
   含区间（同 tools/trial_regress.py 口径）。
6. 写 <输出目录>/whiteboard-probe.json 与 .md：每场一行，列出攻击及依据、生命、每个候选的
   逐点/含区间/可比较，以及按 choose_defense 的规则选出的防御或「未定」。

选定规则（规格写死，见 choose_defense）：取「含区间」最多的候选，必须唯一最多、
含区间 ≥ 可比较的 80%、可比较 ≥ 5，否则记「未定」。不许猜，也不许用最接近的值顶上。
FIXED_DEFENSES 里的场次（10-05-siling、10-05-anmoyan）防御按规格固定 300 万（已有依据），
仍要跑探测确认；探测没唯一选中时状态记「未定（规格固定）」，采用值仍是规格固定的那个。
"""
import argparse
import collections
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import regen_trial_inputs as regen  # noqa: E402
from trial_regress_cases import CASES  # noqa: E402

WHITEBOARD_RACE = 166645                      # 白板精英的 raceId
WHITEBOARD_UID = "1:10001"                    # 战报里的白板单位（阵营 1、fighter_id 10001）
DEFAULT_ATTACK = 100000                       # 没有出伤样本时按实验单默认（攻击调到最低）
DEFENSE_CANDIDATES = (100000, 150000, 200000, 300000, 500000, 1000000, 2000000, 3000000)
MIN_COMPARABLE = 5                            # 选定防御要求的最少可比较样本数
MIN_FIT_RATIO = 0.8                           # 选定防御要求的「含区间 / 可比较」下限
EXACT_TOLERANCE = 0.5                         # 逐点相等的容差（同 tools/trial_regress.py）
# 规格正文写「18 场」，逐项列出的是这 17 场；默认场次按逐项列出的名字取。
DEFAULT_CASES = ("10-05-siling", "10-05-anmoyan", "trial-28-b", "trial-28-c", "trial-28-d",
                 "trial-29-qycy", "trial-29-wzmm", "trial-30-yyw+fns-vs-wzmm",
                 "trial-30-yyw+fns+ng-vs-wzmm", "trial-31-nocontract", "trial-32-A", "trial-32-A2",
                 "trial-32-B1", "trial-32-B2", "trial-32-C1", "trial-32-C2", "trial-32-D")
# 防御已有依据、规格固定 300 万的场次（我方打白板恒为核心 1：854001/854002、1320003）；
# 仍要跑探测确认 300 万被选中，没被唯一选中就记「未定（规格固定）」并在报告写明。
FIXED_DEFENSES = {"10-05-siling": 3000000, "10-05-anmoyan": 3000000}


# ----------------------------------------------------------------- 纯函数

def whole(value):
    """整数样的浮点归一成 int（战报里的生命有时写成 1000003632.0）；其余原样返回。"""
    if isinstance(value, float) and abs(value - round(value)) < 1e-6:
        return int(round(value))
    return value


def whiteboard_uid(inp):
    """旧输入里白板精英的单位 uid；不是恰好一只时抛 ValueError。"""
    units = [unit for unit in inp.get("units") or [] if unit.get("race_id") == WHITEBOARD_RACE]
    if len(units) != 1:
        raise ValueError("输入里白板精英（raceId %d）有 %d 只，无法确定探测对象" % (WHITEBOARD_RACE, len(units)))
    return units[0]["uid"]


def whiteboard_hp(battle, fighter_id):
    """检查结果里白板的 max_hp（取整）；没有该单位时抛 ValueError。"""
    for fighter in battle.get("fighters") or []:
        if fighter.get("fighter_id") == fighter_id:
            return int(round(fighter.get("max_hp")))
    raise ValueError("检查结果里没有 fighter_id %s 的白板单位" % fighter_id)


def _damage_drops(battle, fighter_id):
    """白板作为来源的掉血计数：同一单位在相邻记录里的 reported_hp 差值，跳过代表事件。"""
    last = {}
    for fighter in battle.get("fighters") or []:
        if fighter.get("fighter_id") is not None:
            last[fighter["fighter_id"]] = fighter.get("hp")
    drops = collections.Counter()
    for action in battle.get("actions") or []:
        targets = action.get("targets") or []
        source = action.get("source") or {}
        if action.get("kind") != "representer_event" and source.get("fighter_id") == fighter_id:
            for target in targets:
                tid, hp = target.get("fighter_id"), target.get("reported_hp")
                if tid is None or hp is None:
                    continue
                before = last.get(tid)
                if before is not None and before - hp > 0:
                    drops[whole(before - hp)] += 1
        for target in targets:
            tid, hp = target.get("fighter_id"), target.get("reported_hp")
            if tid is not None and hp is not None:
                last[tid] = hp
    return drops


def whiteboard_attack(battle, fighter_id, default=DEFAULT_ATTACK):
    """白板攻击 → (攻击, 依据说明, 掉血分布 dict)。

    白板每段伤害保底 floor(5% × (攻击 + 3600)) + 1，反解攻击 = (掉血 − 1) × 20 − 3600；
    取掉血众数。没有出伤样本（或反解不出正数）时按实验单默认，并在依据里写明。
    """
    drops = _damage_drops(battle, fighter_id)
    if not drops:
        return default, "无出伤样本，按实验单默认 %d" % default, {}
    damage, count = drops.most_common(1)[0]
    attack = (damage - 1) * 20 - 3600
    if attack <= 0:
        return (default, "出伤众数 %s 反解出攻击 %s（非正数），按实验单默认 %d" % (damage, attack, default),
                {str(k): v for k, v in drops.items()})
    return (attack, "白板出伤众数 %s×%d（=(%s−1)×20−3600）" % (damage, count, damage),
            {str(k): v for k, v in drops.items()})


def choose_defense(rows, min_comparable=MIN_COMPARABLE, min_ratio=MIN_FIT_RATIO):
    """候选结果 → {"defense", "status", "reason"}；status 是「已定」或「未定」。

    rows：[{"defense": 候选值, "exact": 逐点, "fit": 含区间, "checked": 可比较}, …]。
    规则（规格写死）：取「含区间」最多的候选，必须唯一最多、可比较 ≥ min_comparable、
    含区间 ≥ 可比较 × min_ratio；否则记「未定」并写明原因（并列、样本太少、比例不够）。
    不许猜，也不许用最接近的值顶上。
    """
    rows = list(rows or [])
    if not rows:
        return {"defense": None, "status": "未定", "reason": "没有候选"}
    if not any(row.get("checked") for row in rows):
        return {"defense": None, "status": "未定", "reason": "没有可比较样本（候选都没命中白板受击样本）"}
    best = max(row.get("fit", 0) for row in rows)
    winners = [row for row in rows if row.get("fit", 0) == best]
    if len(winners) != 1:
        return {"defense": None, "status": "未定",
                "reason": "并列：%s 的「含区间」都是 %d" % (
                    "、".join(str(row.get("defense")) for row in winners), best)}
    top = winners[0]
    checked, fit = top.get("checked", 0), top.get("fit", 0)
    if checked < min_comparable:
        return {"defense": None, "status": "未定",
                "reason": "样本太少：可比较 %d < %d" % (checked, min_comparable)}
    if fit < checked * min_ratio:
        return {"defense": None, "status": "未定",
                "reason": "比例不够：含区间 %d/%d = %.1f%% < %.0f%%" % (
                    fit, checked, 100.0 * fit / checked, 100.0 * min_ratio)}
    return {"defense": top.get("defense"), "status": "已定",
            "reason": "唯一最高：含区间 %d/%d = %.1f%%" % (fit, checked, 100.0 * fit / checked)}


def count_samples(path, uid):
    """读 damage-samples.jsonl，只统计 target 是白板的样本 → {"checked", "exact", "fit"}。

    可比较 = predicted 非 None 且无 skip（actual 缺失的样本按不可比较跳过，真实数据不会出现）。
    """
    counts = {"checked": 0, "exact": 0, "fit": 0}
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            sample = json.loads(line)
            if sample.get("target") != uid:
                continue
            if sample.get("predicted") is None or sample.get("skip") or sample.get("actual") is None:
                continue
            counts["checked"] += 1
            if abs(sample["actual"] - sample["predicted"]) < EXACT_TOLERANCE:
                counts["exact"] += 1
                counts["fit"] += 1
                continue
            rng = sample.get("range")
            if rng is not None and rng[0] <= sample["actual"] <= rng[1]:
                counts["fit"] += 1
    return counts


# ----------------------------------------------------------------- 单场探测

def _replay(code, inp, insp, battle_no, out):
    """跑 battle_sim_main.py replay，返回 damage-samples.jsonl 路径。"""
    cmd = [sys.executable, os.path.join(code, "battle_sim_main.py"), "replay",
           "--input", inp, "--inspection", insp, "--battle", str(battle_no), "--out", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    path = os.path.join(out, "damage-samples.jsonl")
    if r.returncode != 0 or not os.path.exists(path):
        raise RuntimeError("重放失败：%s" % ((r.stderr or r.stdout or "")[-400:]))
    return path


def probe_case(name, code, out_root, case):
    """探测一场：返回报告字典。case 是 (名称, 旧输入, 检查结果, 场次)。"""
    _name, inp_path, insp_path, battle_no = case
    with open(inp_path, encoding="utf-8") as stream:
        old = json.load(stream)
    with open(insp_path, encoding="utf-8-sig") as stream:
        battle = json.load(stream)["battles"][battle_no - 1]
    uid = whiteboard_uid(old)
    fighter_id = int(uid.split(":")[1])
    attack, attack_basis, drops = whiteboard_attack(battle, fighter_id)
    hp = whiteboard_hp(battle, fighter_id)
    base = {"name": name, "uid": uid, "attack": attack, "attack_basis": attack_basis,
            "drops": drops, "hp": hp, "hp_basis": "检查结果 max_hp=%d" % hp}
    in_dir = os.path.join(out_root, "inputs")
    rows = []
    for candidate in DEFENSE_CANDIDATES:
        panel = {"超物攻": attack, "超魔攻": attack, "超物防": candidate, "超魔防": candidate,
                 "生命": hp}
        inp_out = os.path.join(in_dir, "%s-%d.json" % (name, candidate))
        merged = regen.merge_unit_panels((old.get("sources") or {}).get("unit_panels") or [], uid, panel)
        overrides = regen.override_args(name)      # 试用时手动卸下的养成插件（冥皇/末炎的诛敌不息）
        # 白板在阵营 0 的场次（f21-f4-b）uid 是 0:10001，不能按 regen 的默认 1:10001 合并，否则生成阶段
        # 会报「战斗输入里没有单位 1:10001」。
        args = ["--affix", regen._affix(old)] + regen._panel_args(old, panel, whiteboard_uid=uid)
        formation = ((old.get("sources") or {}).get("formation_code") or {}).get("code")
        if formation:                             # 阵型代码提供赋能目标、英雄技、生效通灵技（战报不记录）
            args += ["--code", formation]
        new = regen._generate(code, insp_path, battle_no, inp_out, args + overrides)
        plugin_args = regen._plugin_args(old, new)
        merged_args, notes = regen.merge_plugin_args(overrides, plugin_args)
        for note in notes:
            print("%s 提示：%s" % (name, note))
        if plugin_args:                           # 与 regen 相同：手工增减的养成插件再生成一次
            new = regen._generate(code, insp_path, battle_no, inp_out, args + merged_args)
        rep_out = os.path.join(out_root, "replay", name, str(candidate))
        samples = _replay(code, inp_out, insp_path, battle_no, rep_out)
        counts = count_samples(samples, uid)
        rows.append({"defense": candidate, "exact": counts["exact"], "fit": counts["fit"],
                     "checked": counts["checked"], "input": inp_out, "replay": rep_out,
                     "unit_panels": merged, "override_args": overrides,
                     "unit_plugin_args": plugin_args})
        print("%s 候选防御 %d：逐点 %d / 含区间 %d / 可比较 %d"
              % (name, candidate, counts["exact"], counts["fit"], counts["checked"]))
    chosen = choose_defense(rows)
    fixed = FIXED_DEFENSES.get(name)
    adopted, status, reason = chosen["defense"], chosen["status"], chosen["reason"]
    if fixed is not None and adopted != fixed:
        status = "未定（规格固定）"
        reason = ("规格固定 %d（已有依据：我方打白板恒为核心 1：854001/854002、1320003）；"
                  "探测未唯一选中：%s" % (fixed, chosen["reason"]))
        adopted = fixed
    base.update({"candidates": rows, "probe_defense": chosen["defense"], "status": status,
                 "adopted_defense": adopted, "fixed_defense": fixed, "reason": reason})
    print("%s → %s，探测选定 %s，采用 %s（%s）"
          % (name, status, chosen["defense"], adopted, reason))
    return base


# ----------------------------------------------------------------- 报告

def _cell(row):
    """候选单元格：逐点/含区间/可比较。"""
    return "%d/%d/%d" % (row["exact"], row["fit"], row["checked"])


def _wan(value):
    """候选值写成「N万」；不是整万时原样写。"""
    if value % 10000 == 0:
        return "%d万" % (value // 10000)
    return str(value)


def render_markdown(report):
    """报告字典 → Markdown。"""
    lines = ["# 白板面板探测", ""]
    lines.append("- 代码目录：%s" % report.get("code_root"))
    lines.append("- 输出目录：%s" % report.get("out_root"))
    lines.append("- 防御候选：%s" % "、".join(_wan(x) for x in report.get("defense_candidates") or []))
    lines.append("- 选定规则：含区间最多的候选，需唯一最多、可比较 ≥ %d、含区间 ≥ 可比较的 %.0f%%；"
                 "否则记「未定」，不猜值。" % (MIN_COMPARABLE, MIN_FIT_RATIO * 100))
    lines.append("- 规格固定防御的场次：%s（没被唯一选中时状态记「未定（规格固定）」，采用值仍是规格那个）。"
                 % "、".join("%s=%s" % (k, v) for k, v in sorted(FIXED_DEFENSES.items())))
    lines.append("")
    header = ["场次", "攻击", "攻击依据", "生命"]
    header += [_wan(x) for x in report.get("defense_candidates") or []]
    header += ["探测选定", "状态", "采用防御", "说明"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")
    for case in report.get("cases") or []:
        cells = [_cell(row) for row in case.get("candidates") or []]
        probe_defense = case.get("probe_defense")
        adopted = case.get("adopted_defense")
        line = [case.get("name"), str(case.get("attack")), case.get("attack_basis"), str(case.get("hp"))]
        line += cells + ["未定" if probe_defense is None else str(probe_defense), case.get("status"),
                         "未定" if adopted is None else str(adopted), case.get("reason")]
        lines.append("| " + " | ".join(str(x).replace("|", "/") for x in line) + " |")
    lines.append("")
    lines.append("单元格为「逐点 / 含区间 / 可比较」；「采用防御」就是写入 WHITEBOARD_PANELS 的值，「未定」表示不写入。")
    lines.append("")
    lines.append("## 逐场明细")
    lines.append("")
    for case in report.get("cases") or []:
        lines.append("### %s" % case.get("name"))
        lines.append("")
        lines.append("- 白板单位：%s" % case.get("uid"))
        lines.append("- 攻击：%s ｜ 依据：%s" % (case.get("attack"), case.get("attack_basis")))
        if case.get("drops"):
            lines.append("- 掉血分布：%s" % "、".join("%s×%s" % (k, v) for k, v in case["drops"].items()))
        lines.append("- 生命：%s ｜ 依据：%s" % (case.get("hp"), case.get("hp_basis")))
        lines.append("- 探测选定：%s ｜ 状态：%s ｜ 采用防御：%s"
                     % (case.get("probe_defense"), case.get("status"), case.get("adopted_defense")))
        lines.append("- 说明：%s" % case.get("reason"))
        lines.append("")
        lines.append("| 候选防御 | 逐点 | 含区间 | 可比较 | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in case.get("candidates") or []:
            note = "（采用）" if row["defense"] == case.get("adopted_defense") else "—"
            lines.append("| %s | %d | %d | %d | %s |" % (
                row["defense"], row["exact"], row["fit"], row["checked"], note))
        lines.append("")
    if report.get("failures"):
        lines.append("## 失败场次")
        lines.append("")
        for item in report["failures"]:
            lines.append("- %s：%s" % (item.get("name"), item.get("error")))
        lines.append("")
    return "\n".join(lines) + "\n"


def _write_text(path, text):
    """先写同目录临时文件再替换，失败时不覆盖旧结果。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(tmp, path)


def main(argv=None):
    """命令行入口；返回退出码（0 成功、1 失败）。"""
    parser = argparse.ArgumentParser(description="白板面板探测：逐场试出白板的超攻/超防/生命")
    parser.add_argument("code", help="代码目录（工作树，含 battle_sim_main.py）")
    parser.add_argument("out", help="输出目录")
    parser.add_argument("--cases", default=None, help="逗号分隔的场次名，缺省为规格列出的 17 场")
    args = parser.parse_args(argv)

    code = os.path.abspath(args.code)
    out_root = os.path.abspath(args.out)
    names = [x.strip() for x in args.cases.split(",") if x.strip()] if args.cases else list(DEFAULT_CASES)
    by_name = dict((case[0], case) for case in CASES)
    unknown = [name for name in names if name not in by_name]
    if unknown:
        sys.stderr.write("用例清单里没有这些场次：%s\n" % "、".join(unknown))
        return 1
    os.makedirs(out_root, exist_ok=True)
    print("探测 %d 场：%s" % (len(names), "、".join(names)))
    cases = []
    failures = []
    for name in names:
        try:
            cases.append(probe_case(name, code, out_root, by_name[name]))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            failures.append({"name": name, "error": str(exc)})
            print("失败 %s：%s" % (name, exc))
    report = {"code_root": code, "out_root": out_root, "defense_candidates": list(DEFENSE_CANDIDATES),
              "rule": {"min_comparable": MIN_COMPARABLE, "min_fit_ratio": MIN_FIT_RATIO},
              "fixed_defenses": FIXED_DEFENSES, "cases": cases, "failures": failures}
    json_path = os.path.join(out_root, "whiteboard-probe.json")
    md_path = os.path.join(out_root, "whiteboard-probe.md")
    try:
        _write_text(json_path, json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        _write_text(md_path, render_markdown(report))
    except OSError as exc:
        sys.stderr.write("写不了输出文件：%s\n" % exc)
        return 1
    print("已写 %s" % json_path)
    print("已写 %s" % md_path)
    for case in cases:
        print("%s：%s，采用 %s" % (case["name"], case["status"], case["adopted_defense"]))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
