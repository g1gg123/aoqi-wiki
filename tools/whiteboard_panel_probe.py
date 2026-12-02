"""白板面板探测：逐场试出白板精英（raceId 166645）的超攻/超防/生命，供 WHITEBOARD_PANELS 使用。

用法：python tools/whiteboard_panel_probe.py <代码目录> <输出目录> [--cases 名称,名称,...]
在主仓库目录运行（脚本按相对路径读 output/、cache/；第一个参数指向工作树代码，与
tools/regen_trial_inputs.py 相同）。

对每场：
1. 读旧输入，复用 tools/regen_trial_inputs.py 的 _affix/_generate/_plugin_args 拼参数
   （白板面板经 merge_unit_panels 并入旧输入的 unit_panels，与 regen 同一条链路）；
   试用时手动卸下的养成插件经 regen.override_args / regen.merge_plugin_args 一并带上
   （见 trial_regress_cases.TRIAL_PLUGIN_OVERRIDES），与 regen 完全同一套拼接。
2. 白板可能不止一只：「双秩序」这类场次两只白板分别在阵营 0 与阵营 1（uid 0:10001 与
   1:10001，fighter_id 相同）。探测按 uid（阵营 + fighter_id）分别认单位、分别统计样本：
   攻击取「该阵营这只白板作为来源」的掉血众数，生命取该阵营这只白板的 max_hp，防御候选
   按 target 是该 uid 的样本单独选值。生成输入时**所有**白板的候选面板一起写进去
   （同一次重放里两只白板用同一个防御候选），另一只白板有面板就不会再按「缺少面板」跳过，
   避免它的未建模状态干扰战况；两只白板的防御仍按各自目标的样本独立选值。
3. 攻击：白板作为来源时的掉血众数 d → 攻击 = (d − 1) × 20 − 3600（白板保底伤害
   floor(5% × (攻击 + 3600)) + 1 的反解）。没有出伤样本时记 100000 并写明「无出伤样本，按实验单默认」。
4. 生命：检查结果里该白板的 max_hp（取整）。
5. 防御候选：DEFENSE_CANDIDATES，逐个生成输入并重放，读 damage-samples.jsonl。
6. 只统计 target 是白板的样本：可比较（predicted 非 None 且无 skip）、逐点相等（|差| < 0.5）、
   含区间（同 tools/trial_regress.py 口径）。
7. 写 <输出目录>/whiteboard-probe.json 与 .md：每场每只白板一行，列出攻击及依据、生命、每个候选的
   逐点/含区间/可比较，以及按 choose_defense 的规则选出的防御或「未定」，另给「合并面板」清单。

选定规则（规格写死，见 choose_defense）：取「含区间」最多的候选，必须唯一最多、
含区间 ≥ 可比较的 80%、可比较 ≥ 5，否则记「未定」。不许猜，也不许用最接近的值顶上。
FIXED_DEFENSES 里的场次（10-05-siling、10-05-anmoyan）防御按规格固定 300 万（已有依据），
仍要跑探测确认；探测没唯一选中时状态记「未定（规格固定）」，采用值仍是规格固定的那个。
规格固定的值只对单白板场次生效（双白板场次没有这样的规格依据）。

写进 WHITEBOARD_PANELS 的落地口径（本轮不改 tools/regen_trial_inputs.py）：那张表每场只有一个
面板、生成时按默认 uid 1:10001 合并。所以单白板场次的结果可以直接抄进表里；双白板场次里
阵营 1 那只（1:10001）的「已定」结果可以抄进表（regen 会合并到 1:10001），阵营 0 那只的
结果只能记在探测报告与文档里，等 regen 支持「按 uid 给面板」再写表。探测报告里的
「合并面板」清单给的就是按 uid 分开的面板值，供下一步直接取用。
"""
import argparse
import collections
import concurrent.futures
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import regen_trial_inputs as regen  # noqa: E402
from trial_regress_cases import CASES  # noqa: E402

WHITEBOARD_RACE = 166645                      # 白板精英的 raceId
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
# 资源参数（`--offline-cache` / `--cache <目录>`）：透传给每次 `from-report` 生成，
# 不传时每个候选都会联网取资源，10 场 × 8 候选要跑很久。
RESOURCE_ARGS = []


# ----------------------------------------------------------------- 纯函数

def whole(value):
    """整数样的浮点归一成 int（战报里的生命有时写成 1000003632.0）；其余原样返回。"""
    if isinstance(value, float) and abs(value - round(value)) < 1e-6:
        return int(round(value))
    return value


def parse_uid(uid):
    """`0:10001` → (阵营 0, fighter_id 10001)；写法不对时抛 ValueError。"""
    try:
        team, fighter_id = str(uid).split(":")
        return int(team), int(fighter_id)
    except (TypeError, ValueError):
        raise ValueError("单位 uid 写法应为「阵营:单位ID」：%r" % (uid,))


def whiteboard_uids(inp):
    """输入里白板精英的 uid 列表（按阵营、fighter_id 排序）；一只都没有时抛 ValueError。

    一只（普通场次）与两只（双秩序：0:10001 与 1:10001）都要支持；每方最多一只由装配层
    （aoqi_sim.lineup）保证，这里只按实际存在的单位列，不重复做那项检查。
    """
    uids = sorted({unit["uid"] for unit in inp.get("units") or []
                   if unit.get("race_id") == WHITEBOARD_RACE}, key=parse_uid)
    if not uids:
        raise ValueError("输入里没有白板精英（raceId %d）" % WHITEBOARD_RACE)
    return uids


def whiteboard_hp(battle, uid):
    """检查结果里该 uid 白板的 max_hp（取整）；没有该单位时抛 ValueError。

    fighter_id 在两只白板的场次里会重复（0:10001 与 1:10001），所以按 (阵营, fighter_id) 找；
    检查结果里单位没有 team_id 时退化为只按 fighter_id（旧数据/合成数据）。
    """
    team, fighter_id = parse_uid(uid)
    for fighter in battle.get("fighters") or []:
        if fighter.get("fighter_id") != fighter_id:
            continue
        if fighter.get("team_id") is not None and fighter.get("team_id") != team:
            continue
        return int(round(fighter.get("max_hp")))
    raise ValueError("检查结果里没有单位 %s 的白板" % uid)


def _unit_key(entry):
    """检查结果里的单位键：(阵营, fighter_id)；两边白板 fighter_id 相同时靠阵营分开。

    team_id 缺失（旧数据/合成数据）时键是 (None, fighter_id)，只要读写两边都缺就能对上；
    一边有一边没有时对不上，掉血样本会少算（保守，不会把别处的掉血算到这只白板头上）。
    """
    fighter_id = entry.get("fighter_id")
    return None if fighter_id is None else (entry.get("team_id"), fighter_id)


def _damage_drops(battle, fighter_id, team_id=None):
    """该白板作为来源的掉血计数：同一单位在相邻记录里的 reported_hp 差值，跳过代表事件。

    team_id 不为 None 时按来源的阵营过滤：双秩序场次两边都是 fighter_id 10001，混在一起算会把
    两只白板的出伤加在一起。来源缺 team_id 时只能按 fighter_id 计（旧数据/合成数据）。
    目标快照按 (阵营, fighter_id) 记：两边白板 fighter_id 相同，只按 fighter_id 记会把两只的
    生命快照交叉相减，产生假的巨额掉血（f21 双秩序探测时实测到过）。
    """
    last = {}
    for fighter in battle.get("fighters") or []:
        key = _unit_key(fighter)
        if key is not None:
            last[key] = fighter.get("hp")
    drops = collections.Counter()
    for action in battle.get("actions") or []:
        targets = action.get("targets") or []
        source = action.get("source") or {}
        # 来源是这只白板、且阵营对得上（来源缺 team_id 时只能按 fighter_id 认）
        mine = (action.get("kind") != "representer_event"
                and source.get("fighter_id") == fighter_id
                and (team_id is None or source.get("team_id") in (None, team_id)))
        if mine:
            for target in targets:
                key = _unit_key(target)
                hp = target.get("reported_hp")
                if key is None or hp is None:
                    continue
                before = last.get(key)
                if before is not None and before - hp > 0:
                    drops[whole(before - hp)] += 1
        for target in targets:
            key = _unit_key(target)
            hp = target.get("reported_hp")
            if key is not None and hp is not None:
                last[key] = hp
    return drops


def whiteboard_attack(battle, uid, default=DEFAULT_ATTACK):
    """该 uid 白板的攻击 → (攻击, 依据说明, 掉血分布 dict)。

    白板每段伤害保底 floor(5% × (攻击 + 3600)) + 1，反解攻击 = (掉血 − 1) × 20 − 3600；
    取掉血众数。没有出伤样本（或反解不出正数）时按实验单默认，并在依据里写明。
    双白板场次按阵营过滤来源（见 _damage_drops），不会把另一只白板的出伤算进来。
    """
    team_id, fighter_id = parse_uid(uid)
    drops = _damage_drops(battle, fighter_id, team_id)
    if not drops:
        return default, "无出伤样本，按实验单默认 %d" % default, {}
    damage, count = drops.most_common(1)[0]
    attack = (damage - 1) * 20 - 3600
    if attack <= 0:
        return (default, "出伤众数 %s 反解出攻击 %s（非正数），按实验单默认 %d" % (damage, attack, default),
                {str(k): v for k, v in drops.items()})
    return (attack, "白板出伤众数 %s×%d（=(%s−1)×20−3600）" % (damage, count, damage),
            {str(k): v for k, v in drops.items()})


def merged_unit_panels(old, panels):
    """旧输入的 unit_panels + 本次要写的白板面板 → 新列表（每个 uid 一条）。

    panels 是 {uid: {字段: 值}}，按 uid 分别合并（同一 uid 的字段以本次为准，其他 uid 原样保留）。
    双白板场次两只都要写，否则另一只仍按「缺少面板」跳过，会改变战况。
    """
    merged = list(((old.get("sources") or {}).get("unit_panels") or []))
    for uid in sorted(panels or {}, key=parse_uid):
        merged = regen.merge_unit_panels(merged, uid, panels[uid])
    return merged


def panel_args_for(old, panels):
    """旧输入的 unit_panels + 本次要写的白板面板 → --unit-panel 参数（每个 uid 一条）。"""
    return regen.panel_args(merged_unit_panels(old, panels))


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
    """读 damage-samples.jsonl，只统计 target 是该 uid 的样本 → {"checked", "exact", "fit"}。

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


def _whiteboard_case(old, battle):
    """该场每只白板的基础信息 {uid: {...}}：攻击（含依据）、生命（含依据）、候选空表。"""
    whiteboards = {}
    for uid in whiteboard_uids(old):
        attack, attack_basis, drops = whiteboard_attack(battle, uid)
        hp = whiteboard_hp(battle, uid)
        whiteboards[uid] = {"uid": uid, "attack": attack, "attack_basis": attack_basis,
                            "drops": drops, "hp": hp, "hp_basis": "检查结果 max_hp=%d" % hp,
                            "candidates": [], "probe_defense": None, "status": "未定",
                            "adopted_defense": None, "fixed_defense": None, "reason": ""}
    return whiteboards


def _candidate_panels(whiteboards, candidate):
    """本次重放要写的面板：每只白板都用同一个防御候选（各自攻击/生命不同）。"""
    return dict((uid, {"超物攻": info["attack"], "超魔攻": info["attack"],
                       "超物防": candidate, "超魔防": candidate, "生命": info["hp"]})
                for uid, info in whiteboards.items())


def _probe_candidate(name, code, out_root, case, old, whiteboards, candidate):
    """一个防御候选：写输入 → 重放 → 返回该候选下每只白板的样本计数。

    候选之间互不依赖（输入/重放目录都带候选值），`probe_case` 可并发跑。
    """
    _name, inp_path, insp_path, battle_no = case
    panels = _candidate_panels(whiteboards, candidate)
    unit_panels = merged_unit_panels(old, panels)
    inp_out = os.path.join(out_root, "inputs", "%s-%d.json" % (name, candidate))
    affix_arguments, _affix_detail = regen.affix_args(old, name, insp_path)
    args = affix_arguments + regen.panel_args(unit_panels) + list(RESOURCE_ARGS)
    formation = ((old.get("sources") or {}).get("formation_code") or {}).get("code")
    if formation:                                 # 阵型代码提供赋能目标、英雄技、生效通灵技（战报不记录）
        args += ["--code", formation]
    new = regen._generate(code, insp_path, battle_no, inp_out, args + overrides_for(name))
    plugin_args = regen._plugin_args(old, new)
    merged_args, notes = regen.merge_plugin_args(overrides_for(name), plugin_args)
    for note in notes:
        print("%s 提示：%s" % (name, note))
    if plugin_args:                               # 与 regen 相同：手工增减的养成插件再生成一次
        new = regen._generate(code, insp_path, battle_no, inp_out, args + merged_args)
    rep_out = os.path.join(out_root, "replay", name, str(candidate))
    samples = _replay(code, inp_out, insp_path, battle_no, rep_out)
    return unit_panels, dict((uid, count_samples(samples, uid)) for uid in whiteboards)


def overrides_for(name):
    """试用时手动卸下的养成插件（冥皇/末炎的诛敌不息）→ `--unit-plugin` 参数。"""
    return regen.override_args(name)


def probe_case(name, code, out_root, case, jobs=1):
    """探测一场；单只或多只白板都按 uid 分别统计 → 报告字典。"""
    _name, inp_path, insp_path, battle_no = case
    with open(inp_path, encoding="utf-8") as stream:
        old = json.load(stream)
    with open(insp_path, encoding="utf-8-sig") as stream:
        battle = json.load(stream)["battles"][battle_no - 1]
    whiteboards = _whiteboard_case(old, battle)
    uids = list(whiteboards)
    in_dir = os.path.join(out_root, "inputs")
    os.makedirs(in_dir, exist_ok=True)
    unit_panels = []
    results = {}
    jobs = max(1, int(jobs or 1))
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = dict((pool.submit(_probe_candidate, name, code, out_root, case, old, whiteboards,
                                    candidate), candidate)
                       for candidate in DEFENSE_CANDIDATES)
        for future in concurrent.futures.as_completed(futures):
            candidate = futures[future]
            unit_panels, counts = future.result()
            results[candidate] = (unit_panels, counts)
    unit_panels = results[DEFENSE_CANDIDATES[-1]][0]  # 报告里的面板取最后一个候选（与旧口径一致）
    for candidate in DEFENSE_CANDIDATES:          # 报告按候选值排序，不受并发完成顺序影响
        counts_by_uid = results[candidate][1]
        for uid in uids:
            counts = counts_by_uid[uid]
            whiteboards[uid]["candidates"].append({
                "defense": candidate, "exact": counts["exact"], "fit": counts["fit"],
                "checked": counts["checked"],
                "input": os.path.join(in_dir, "%s-%d.json" % (name, candidate)),
                "replay": os.path.join(out_root, "replay", name, str(candidate))})
            print("%s %s 候选防御 %d：逐点 %d / 含区间 %d / 可比较 %d"
                  % (name, uid, candidate, counts["exact"], counts["fit"], counts["checked"]))
    for uid in uids:
        info = whiteboards[uid]
        chosen = choose_defense(info["candidates"])
        # 规格固定防御只对单白板场次生效（双白板场次没有这样的依据）
        fixed = FIXED_DEFENSES.get(name) if len(uids) == 1 else None
        adopted, status, reason = chosen["defense"], chosen["status"], chosen["reason"]
        if fixed is not None and adopted != fixed:
            status = "未定（规格固定）"
            reason = ("规格固定 %d（已有依据：我方打白板恒为核心 1：854001/854002、1320003）；"
                      "探测未唯一选中：%s" % (fixed, chosen["reason"]))
            adopted = fixed
        info.update({"probe_defense": chosen["defense"], "status": status,
                     "adopted_defense": adopted, "fixed_defense": fixed, "reason": reason})
        print("%s %s → %s，探测选定 %s，采用 %s（%s）"
              % (name, uid, status, chosen["defense"], adopted, reason))
    base = {"name": name, "whiteboards": [whiteboards[uid] for uid in uids],
            "unit_panels": unit_panels}
    # 单只白板的场次保留旧的顶层字段，旧报告/脚本照旧能读
    if len(uids) == 1:
        info = whiteboards[uids[0]]
        base.update(dict((key, info[key]) for key in (
            "uid", "attack", "attack_basis", "drops", "hp", "hp_basis", "candidates",
            "probe_defense", "status", "adopted_defense", "fixed_defense", "reason")))
    # 合并面板：只列探测「已定」的白板，未定的不写（宁可留空也不猜）
    base["panels"] = {}
    for uid, info in whiteboards.items():
        base["panels"][uid] = None if info["status"] != "已定" else {
            "超物攻": info["attack"], "超魔攻": info["attack"],
            "超物防": info["adopted_defense"], "超魔防": info["adopted_defense"],
            "生命": info["hp"]}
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


def _panel_text(panel):
    """面板字典 → 「字段=值,…」一行（方便直接抄进 WHITEBOARD_PANELS）。"""
    if not panel:
        return "—"
    return ",".join("%s=%s" % (key, panel[key]) for key in
                    ("超物攻", "超魔攻", "超物防", "超魔防", "生命"))


def render_markdown(report):
    """报告字典 → Markdown。"""
    lines = ["# 白板面板探测", ""]
    lines.append("- 代码目录：%s" % report.get("code_root"))
    lines.append("- 输出目录：%s" % report.get("out_root"))
    lines.append("- 防御候选：%s" % "、".join(_wan(x) for x in report.get("defense_candidates") or []))
    lines.append("- 选定规则：含区间最多的候选，需唯一最多、可比较 ≥ %d、含区间 ≥ 可比较的 %.0f%%；"
                 "否则记「未定」，不猜值。" % (MIN_COMPARABLE, MIN_FIT_RATIO * 100))
    lines.append("- 规格固定防御的场次：%s（没被唯一选中时状态记「未定（规格固定）」，采用值仍是规格那个；"
                 "只对单白板场次生效）。"
                 % "、".join("%s=%s" % (k, v) for k, v in sorted(FIXED_DEFENSES.items())))
    lines.append("- 多白板：按 uid（阵营 + fighter_id）分别统计；生成输入时所有白板一起写同一个防御候选。")
    lines.append("")
    header = ["场次", "白板 uid", "攻击", "攻击依据", "生命"]
    header += [_wan(x) for x in report.get("defense_candidates") or []]
    header += ["探测选定", "状态", "采用防御", "说明"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")
    for case in report.get("cases") or []:
        infos = case.get("whiteboards") or [case]      # 兼容只有顶层字段的旧报告
        for info in infos:
            cells = [_cell(row) for row in info.get("candidates") or []]
            probe_defense = info.get("probe_defense")
            adopted = info.get("adopted_defense")
            line = [case.get("name"), info.get("uid", "—"), str(info.get("attack")),
                    info.get("attack_basis"), str(info.get("hp"))]
            line += cells + ["未定" if probe_defense is None else str(probe_defense), info.get("status"),
                             "未定" if adopted is None else str(adopted), info.get("reason")]
            lines.append("| " + " | ".join(str(x).replace("|", "/") for x in line) + " |")
    lines.append("")
    lines.append("单元格为「逐点 / 含区间 / 可比较」；「采用防御」就是写入 WHITEBOARD_PANELS 的值，"
                 "「未定」表示不写入。")
    lines.append("")
    lines.append("## 合并面板")
    lines.append("")
    lines.append("只列探测「已定」的白板；空表示未定、不写值。单白板场次直接抄进 "
                 "`WHITEBOARD_PANELS[场次]`；双白板场次里 `1:10001` 那一项可以抄（regen 按默认 uid 合并），"
                 "`0:10001` 需要 regen 支持按 uid 给面板后才能落表。")
    lines.append("")
    lines.append("| 场次 | uid | 面板 |")
    lines.append("| --- | --- | --- |")
    for case in report.get("cases") or []:
        panels = case.get("panels") or {}
        for uid in sorted(panels, key=parse_uid):
            lines.append("| %s | %s | %s |" % (
                case.get("name"), uid, _panel_text(panels.get(uid))))
    lines.append("")
    lines.append("## 逐场明细")
    lines.append("")
    for case in report.get("cases") or []:
        lines.append("### %s" % case.get("name"))
        lines.append("")
        if len(case.get("whiteboards") or []) > 1:
            lines.append("- 白板只数：%d（按 uid 分别统计）" % len(case["whiteboards"]))
            lines.append("")
        for info in case.get("whiteboards") or [case]:
            lines.append("#### %s" % info.get("uid", "—"))
            lines.append("")
            lines.append("- 攻击：%s ｜ 依据：%s" % (info.get("attack"), info.get("attack_basis")))
            if info.get("drops"):
                lines.append("- 掉血分布：%s" % "、".join(
                    "%s×%s" % (k, v) for k, v in info["drops"].items()))
            lines.append("- 生命：%s ｜ 依据：%s" % (info.get("hp"), info.get("hp_basis")))
            lines.append("- 探测选定：%s ｜ 状态：%s ｜ 采用防御：%s"
                         % (info.get("probe_defense"), info.get("status"), info.get("adopted_defense")))
            lines.append("- 说明：%s" % info.get("reason"))
            lines.append("")
            lines.append("| 候选防御 | 逐点 | 含区间 | 可比较 | 说明 |")
            lines.append("| --- | --- | --- | --- | --- |")
            for row in info.get("candidates") or []:
                note = "（采用）" if row["defense"] == info.get("adopted_defense") else "—"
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
    global RESOURCE_ARGS
    parser = argparse.ArgumentParser(description="白板面板探测：逐场试出白板的超攻/超防/生命")
    parser.add_argument("code", help="代码目录（工作树，含 battle_sim_main.py）")
    parser.add_argument("out", help="输出目录")
    parser.add_argument("--cases", default=None, help="逗号分隔的场次名，缺省为规格列出的 17 场")
    parser.add_argument("--offline-cache", action="store_true",
                        help="只用本地缓存读官方资源，不联网（透传给每次 from-report）")
    parser.add_argument("--cache", default=None, help="官方资源缓存目录（配合 --offline-cache）")
    parser.add_argument("--jobs", type=int, default=1,
                        help="同一场里并发生成/重放的候选数（默认 1；并发时请同时加 --offline-cache，"
                             "避免多个进程同时下载资源缓存）")
    args = parser.parse_args(argv)

    code = os.path.abspath(args.code)
    out_root = os.path.abspath(args.out)
    RESOURCE_ARGS = []
    if args.offline_cache:
        RESOURCE_ARGS.append("--offline-cache")
    if args.cache:
        RESOURCE_ARGS += ["--cache", os.path.abspath(args.cache)]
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
            cases.append(probe_case(name, code, out_root, by_name[name], jobs=args.jobs))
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
        for info in case.get("whiteboards") or [case]:
            print("%s %s：%s，采用 %s" % (
                case["name"], info.get("uid", "—"), info["status"], info.get("adopted_defense")))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
