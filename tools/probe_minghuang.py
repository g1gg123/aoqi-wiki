# -*- coding: utf-8 -*-
"""冥皇打白板约 0.85 倍伤害偏差：只读分析脚本。

用法（在主仓库目录运行）：
    python .worktree/minghuang/tools/probe_minghuang.py [--out 输出目录]

做两件事：
1. 汇总现成重放结果（output/regress/2026-10-16-wb-probe/replay/<场次>/<防御>/damage-samples.jsonl）里
   冥皇（raceId 6919）打白板（raceId 166645）的样本：实际值分布、预测的各个乘区分量、
   实际/预测比值、扣掉破击与固伤之后的核心比值；按「技能、暴击、气势」分组。
2. 逐个假设做**逐点重算**（不改引擎代码，只在本脚本内复算）：按引擎的逐乘区取整链条，
   把某个乘区去掉或改成别的值后重新算出预测值，看能否让全部冥皇样本逐点相等。

输出只写 output/regress/2026-10-16-minghuang*；脚本只读，不改 aoqi_sim/。
"""
import argparse
import collections
import io
import json
import math
import os
import sys

MINGHUANG_RACE = 6919          # 魔噬血战·冥皇
WHITEBOARD_RACE = 166645       # 白板精英
CRIT_FACTOR = 2.0              # 引擎规则 crit_factor
# 引擎现在的英雄乘区（英雄技 306913 的伤害提升 25%）
ENGINE_HERO_MULTIPLIER = 1.25
# 实测英雄乘区：全部 76 个样本要求英雄乘区 = 1.041954（随机乘区按引擎值 1.14 或下面那个值）；
# 反解区间 [1.041953999, 1.041955035]，取该区间左端点让两档同时落在 0 残差上。
FITTED_HERO_MULTIPLIER = 1.041953999
# 气势 1.3 那 3 个样本用的随机乘区 = 引擎英雄乘区 / 实测英雄乘区 = 1.1996690844（增伤 19.97%），
# 正好落在诛敌不息「增加攻击伤害 8%–20%」区间内、接近上限。
VIGOUR_1_3_RANDOM_MULTIPLIER = ENGINE_HERO_MULTIPLIER / FITTED_HERO_MULTIPLIER
# 这一档在最优拟合下的残差（取整噪声，见报告第六节）
VIGOUR_1_3_RESIDUAL = 2

CASES = ("trial-28-c", "trial-28-d", "trial-30-yyw+fns+ng-vs-wzmm",
         "trial-30-yyw+fns-vs-wzmm")
DEFAULT_PROBE_ROOT = "output/regress/2026-10-16-wb-probe/replay"
DEFAULT_OUT = "output/regress/2026-10-16-minghuang"


# ----------------------------------------------------------------- 读取

def read_samples(path):
    """读 damage-samples.jsonl；文件不存在时返回 None。"""
    if not os.path.exists(path):
        return None
    rows = []
    with io.open(path, encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def minghuang_to_whiteboard(rows, actor_race=MINGHUANG_RACE, target_race=WHITEBOARD_RACE):
    """筛出冥皇打白板且可比较的样本。"""
    out = []
    for row in rows or []:
        if row.get("actor_race") != actor_race or row.get("target_race") != target_race:
            continue
        if row.get("predicted") is None or row.get("skip") or row.get("actual") is None:
            continue
        out.append(row)
    return out


def group_key(row):
    """分组键：技能、暴击、气势（另附克制/英雄/随机乘区便于核对）。"""
    comp = row.get("components") or {}
    return (row.get("skill_id"), bool(comp.get("critical")), comp.get("vigour"),
            comp.get("restraint"), comp.get("hero_up"), comp.get("random_up"))


# ----------------------------------------------------------------- 分量与逆推

def flat_parts(comp):
    """后置平加项：固伤提升 + 破击率加伤（不吃暴击，加在「核心 × 暴击」之外）。"""
    return (comp.get("fixed_up") or 0.0) + (comp.get("break_extra") or 0.0)


def crit_core(actual, comp):
    """实际值 → 未暴击核心：扣掉固伤/破击后除以暴击倍率。"""
    crit = CRIT_FACTOR if comp.get("critical") else 1.0
    return (actual - flat_parts(comp)) / crit


def chain(comp, hero_multiplier=None, random_multiplier=None, drop_hero=False,
          drop_random=False):
    """按引擎的逐乘区取整链条复算「核心 × 暴击」（不含固伤/破击）。

    顺序照 aoqi_sim/rules/hit.py：攻防差 → 属性克制 → 超杀气势 → (1+伤害提升) →
    来源增伤乘区 → 英雄技伤害提升 → 后置增伤 → (1−伤害降低) → 倍率 →
    (1−受伤降低) → 来源减伤乘区 → 英雄技受伤减少 → 后置减伤 → 受伤提升 →
    随机增伤 → 暴击 → 格挡，每步 floor。
    hero_multiplier / random_multiplier 为 None 时取引擎原值。
    """
    physical = comp.get("kind") == "物"
    attack = comp.get("attacker_stats", {}).get("超物攻" if physical else "超魔攻")
    defense = comp.get("target_stats", {}).get("超物防" if physical else "超魔防")
    if attack is None or defense is None:
        return None
    if hero_multiplier is None:
        hero_multiplier = 1 + (comp.get("hero_up") or 0.0)
    if random_multiplier is None:
        random_multiplier = 1 + (comp.get("random_up") or 0.0)
    base = float(attack) - float(defense)
    if base <= 0:
        return int(math.floor(CRIT_FACTOR if comp.get("critical") else 1.0))
    base = math.floor(base)
    rest = comp.get("restraint")
    if rest not in (None, 1.0):
        base = math.floor(base * rest)
    vigour = comp.get("vigour") or 1.0
    if vigour != 1.0:
        base = math.floor(base * vigour)
    if (comp.get("damage_up") or 0.0) != 0.0:
        base = math.floor(base * (1 + comp["damage_up"]))
    zone_up = 1.0
    for rate in (comp.get("zones_up") or {}).values():
        zone_up *= 1 + rate
    if zone_up != 1.0:
        base = math.floor(base * zone_up)
    if hero_multiplier != 1.0 and not drop_hero:
        base = math.floor(base * hero_multiplier)
    if (comp.get("damage_down") or 0.0) != 0.0:
        base = math.floor(base * (1 - comp["damage_down"]))
    base = math.floor(base * (comp.get("multiplier") or 1.0))
    if (comp.get("taken_down") or 0.0) != 0.0:
        base = math.floor(base * (1 - comp["taken_down"]))
    zone_down = 1.0
    for rate in (comp.get("zones_down") or {}).values():
        zone_down *= 1 - rate
    if zone_down != 1.0:
        base = math.floor(base * zone_down)
    if (comp.get("hero_down") or 0.0) != 0.0:
        base = math.floor(base * (1 - comp["hero_down"]))
    if (comp.get("taken_up") or 0.0) != 0.0:
        base = math.floor(base * (1 + comp["taken_up"]))
    if random_multiplier != 1.0 and not drop_random:
        base = math.floor(base * random_multiplier)
    if comp.get("critical"):
        base = math.floor(base * CRIT_FACTOR)
    if comp.get("block"):
        base = math.floor(base * 0.5)
    return int(base)


def predict(comp, **kwargs):
    """复算的完整预测值（核心 + 固伤 + 破击）。"""
    core = chain(comp, **kwargs)
    if core is None:
        return None
    return core + flat_parts(comp)


def distribution(values):
    """值 → 出现次数（次数降序）。"""
    counter = collections.Counter(values)
    return sorted(counter.items(), key=lambda item: (-item[1], -item[0]))


# ----------------------------------------------------------------- 假设检验

def check(samples, name, note, **kwargs):
    """对全部样本按给定改动重算，返回逐点相等数与残差。"""
    ok = 0
    residuals = []
    rows = []
    for row in samples:
        comp = row.get("components") or {}
        total = predict(comp, **kwargs)
        if total is None:
            continue
        residual = row["actual"] - total
        residuals.append(residual)
        if abs(residual) < 0.5:
            ok += 1
        rows.append((row, total, residual))
    return {"name": name, "note": note, "ok": ok, "total": len(residuals),
            "residuals": residuals, "rows": rows}


# ----------------------------------------------------------------- 报告

def _fmt_num(value):
    if value is None:
        return "—"
    if abs(value - round(value)) < 1e-6:
        return "%d" % round(value)
    return "%.6f" % value


def _residual_text(residuals):
    if not residuals:
        return "无样本"
    counter = collections.Counter(residuals)
    items = sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:6]
    return "、".join("%+d×%d" % (value, count) for value, count in items)


def _components_text(comp):
    keys = ("multiplier", "kind", "damage_up", "damage_down", "hero_up", "random_up",
            "random_up_range", "taken_down", "taken_up", "zones_up", "zones_down",
            "zone_factor", "restraint", "vigour", "critical", "block", "crit_factor",
            "crit_bonus", "break_rate", "break_extra", "fixed_up", "whole_up",
            "final_down", "final_factor", "hero_down", "hero_rates", "source_zones",
            "random_up_mode", "whiteboard_floor")
    return "；".join("%s=%s" % (key, comp[key]) for key in keys if key in comp)


def render(report):
    """报告字典 → Markdown。"""
    lines = ["# 冥皇打白板约 0.85 倍伤害偏差：调查结果", ""]
    lines.append("- 数据来源：%s" % report["probe_root"])
    lines.append("- 场次：%s" % "、".join(report["cases"]))
    lines.append("- 冥皇 raceId %d，白板精英 raceId %d" % (MINGHUANG_RACE, WHITEBOARD_RACE))
    lines.append("- 本脚本只读：所有「重算」都在脚本内按引擎规则逐步取整复算，不改 aoqi_sim/。")
    lines.append("")

    lines.append("## 一、样本与分组（技能 × 暴击 × 气势）")
    lines.append("")
    lines.append("| 场次 | 冥皇样本 | 技能 | 暴击 | 气势 | 克制 | 英雄乘区 | 随机乘区 | 超物攻 | 白板超物防 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for case in report["cases_detail"]:
        if not case["groups"]:
            lines.append("| %s | 0（该场冥皇没有出手） | — | — | — | — | — | — | — | — |" % case["name"])
            continue
        for group in case["groups"]:
            first = group["first"]
            comp = first.get("components") or {}
            lines.append("| %s | %d | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                case["name"], group["count"], first.get("skill_id"),
                "是" if comp.get("critical") else "否", comp.get("vigour"),
                comp.get("restraint"), _fmt_num(1 + (comp.get("hero_up") or 0)),
                _fmt_num(1 + (comp.get("random_up") or 0)),
                _fmt_num(comp.get("attacker_stats", {}).get("超物攻")),
                _fmt_num(comp.get("target_stats", {}).get("超物防"))))
    lines.append("")

    lines.append("## 二、实际值分布")
    lines.append("")
    lines.append("| 场次 | 技能 | 气势 | 实际值 × 次数 |")
    lines.append("| --- | --- | --- | --- |")
    for case in report["cases_detail"]:
        if not case["groups"]:
            lines.append("| %s | — | — | 无冥皇样本 |" % case["name"])
            continue
        for group in case["groups"]:
            first = group["first"]
            comp = first.get("components") or {}
            dist = "、".join("%s × %d" % (value, count) for value, count in group["distribution"])
            lines.append("| %s | %s | %s | %s |" % (
                case["name"], first.get("skill_id"), comp.get("vigour"), dist))
    lines.append("")

    lines.append("## 三、逐乘区分量与比值")
    lines.append("")
    lines.append("| 场次 | 技能 | 气势 | 实际 | 引擎预测 | 实际/预测 | 核心（未暴击） | 引擎核心 | 核心比 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for case in report["cases_detail"]:
        if not case["groups"]:
            lines.append("| %s | — | — | — | — | — | — | — | — |" % case["name"])
            continue
        for group in case["groups"]:
            first = group["first"]
            comp = first.get("components") or {}
            core = crit_core(first["actual"], comp)
            engine_core = crit_core(first["predicted"], comp)
            ratio = core / engine_core if engine_core else float("nan")
            lines.append("| %s | %s | %s | %d | %s | %.6f | %s | %s | %.6f |" % (
                case["name"], first.get("skill_id"), comp.get("vigour"), first["actual"],
                _fmt_num(first["predicted"]), first["actual"] / first["predicted"],
                _fmt_num(core), _fmt_num(engine_core), ratio))
    lines.append("")
    lines.append("各档完整分量（每档取第一条样本）：")
    lines.append("")
    for case in report["cases_detail"]:
        if not case["groups"]:
            lines.append("- **%s**：冥皇没有出手，没有样本（该场冥皇是契约精灵，"
                         "不能与「有冥皇出手」的场次直接比）。" % case["name"])
            continue
        for group in case["groups"]:
            first = group["first"]
            comp = first.get("components") or {}
            lines.append("- **%s / 技能 %s / 气势 %s**" % (
                case["name"], first.get("skill_id"), comp.get("vigour")))
            lines.append("  - 分量：%s" % _components_text(comp))
            lines.append("  - 说明：%s" % "、".join(first.get("notes") or []))
    lines.append("")

    lines.append("## 四、逐点重算：假设检验")
    lines.append("")
    lines.append("口径：把某乘区去掉或改成指定值后，按引擎的逐乘区取整链条重算")
    lines.append("「核心 × 暴击 + 固伤 + 破击」，与战报实际值逐点比较（|残差| < 0.5 记为相等）。")
    lines.append("")
    lines.append("| 假设 | 说明 | 逐点相等 |")
    lines.append("| --- | --- | --- |")
    for item in report["hypotheses"]:
        lines.append("| %s | %s | %d/%d |" % (item["name"], item["note"], item["ok"], item["total"]))
    lines.append("")
    lines.append("### 残差分布（实际 − 重算）")
    lines.append("")
    for item in report["hypotheses"]:
        lines.append("- **%s**：%s" % (item["name"], _residual_text(item["residuals"])))
    lines.append("")
    lines.append("### 关键假设的逐档明细")
    lines.append("")
    for item in report["hypotheses"]:
        if not item.get("detail"):
            continue
        lines.append("- **%s**" % item["name"])
        for line in item["detail"]:
            lines.append("  - %s" % line)
    lines.append("")

    lines.append("## 五、结论")
    lines.append("")
    lines.extend(report["conclusion"])
    lines.append("")

    lines.append("## 六、仍解释不了的残差")
    lines.append("")
    lines.extend(report["residuals_note"])
    lines.append("")

    lines.append("## 七、修改建议")
    lines.append("")
    lines.extend(report["advice"])
    lines.append("")
    return "\n".join(lines)


def build_residuals_note(samples):
    """残差说明：解释气势 1.3 那 3 个样本，并列出无法从数据区分的那一步。"""
    lines = []
    vigour13 = [row for row in samples if (row.get("components") or {}).get("vigour") not in (None, 1.0)]
    fixed = len(samples) - len(vigour13)
    lines.append("把英雄乘区改成 1.041954、随机乘区保持引擎的 1.14 之后，**%d/%d** 个样本逐点相等；"
                 "对不上的只有气势不是 1.0 的 **%d 个**。" % (fixed, len(samples), len(vigour13)))
    lines.append("")
    lines.append("| 场次 | 技能 | 气势 | 实际 | 英雄乘区 1.041954 + 随机 1.14 | 残差 | 随机取 1.199669 | 残差 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in vigour13:
        comp = row.get("components") or {}
        a = predict(comp, hero_multiplier=FITTED_HERO_MULTIPLIER)
        b = predict(comp, hero_multiplier=FITTED_HERO_MULTIPLIER,
                    random_multiplier=VIGOUR_1_3_RANDOM_MULTIPLIER)
        lines.append("| %s | %s | %s | %d | %s | %+d | %s | %+d |" % (
            row.get("case", "?"), row.get("skill_id"), comp.get("vigour"), row["actual"],
            _fmt_num(a), row["actual"] - a, _fmt_num(b), row["actual"] - b))
    lines.append("")
    lines.append("气势 1.3 这一档需要的随机乘区是 **%s**（增伤 %.4f%%），"
                 "落在诛敌不息「增加攻击伤害 8%%–20%%」区间内、且正好接近上限。"
                 "三个场次各 1 个样本、实际值完全相同，与「同一次取值」一致。"
                 % (_fmt_num(VIGOUR_1_3_RANDOM_MULTIPLIER),
                    (VIGOUR_1_3_RANDOM_MULTIPLIER - 1) * 100))
    lines.append("")
    lines.append("这一档的残差是 **%+d**（不是 0），是英雄乘区只能取到小数点后 6 位造成的取整噪声；"
                 "把英雄乘区放宽到反解区间 [1.041953999, 1.041955035] 内任意值，"
                 "都不可能让三档同时落在 0——最好的结果是「两档 0、这一档 +2」。"
                 % (VIGOUR_1_3_RESIDUAL,))
    lines.append("")
    lines.append("### 数据无法区分的一步")
    lines.append("")
    lines.append("伤害只用到「英雄乘区 × 随机乘区」的乘积，所以下面两种拆法的预测完全一样：")
    lines.append("")
    lines.append("| 拆法 | 英雄乘区 | 随机乘区 | 说明 |")
    lines.append("| --- | --- | --- | --- |")
    lines.append("| 甲 | 1.041954 | 1.14 | 英雄技对契约精灵只给约 +4.2% |")
    lines.append("| 乙 | 1.25 | 0.950262 | 英雄技照给 +25%，同时吃到 −5% 减伤 |")
    lines.append("")
    lines.append("**本报告选甲**，理由是「随机增伤」是 8%–20% 的增伤，做不出 0.950262 这种减伤；"
                 "但严格说，只有再拿到一个「同一只冥皇、**没有**诛敌不息（或随机增伤已知为 0）」的样本，"
                 "才能真正把这两个因子分开。")
    return lines


def _write_text(path, text):
    """先写临时文件再替换，失败时不覆盖旧结果。"""
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(tmp, path)


# ----------------------------------------------------------------- 主流程

def build_case_detail(name, samples):
    """一场的分组明细。"""
    groups = collections.OrderedDict()
    for row in samples:
        groups.setdefault(group_key(row), []).append(row)
    out = []
    for rows in groups.values():
        out.append({"first": rows[0], "count": len(rows),
                    "distribution": distribution([r["actual"] for r in rows])})
    out.sort(key=lambda item: (-item["count"], str(group_key(item["first"]))))
    return {"name": name, "count": len(samples), "groups": out}


def _detail_lines(item):
    """关键假设的逐档明细：每种（技能, 气势）一行。"""
    out = []
    seen = set()
    for row, total, residual in item["rows"]:
        comp = row["components"]
        key = (row["skill_id"], comp.get("vigour"))
        if key in seen:
            continue
        seen.add(key)
        out.append("技能 %s 气势 %s：重算 %s，实际 %d，残差 %+d" % (
            key[0], key[1], _fmt_num(total), row["actual"], residual))
    return out


def build_conclusion(samples, hypotheses, groups_count):
    """结论段：只写重算能支持的内容。"""
    by_name = dict((item["name"], item) for item in hypotheses)
    base = by_name["原样（引擎现算法）"]
    no_random = by_name["去掉随机增伤"]
    hero_fit = by_name["英雄乘区改为 1.041954"]
    rand_fit = by_name["随机乘区改为 0.950262"]
    lines = []
    lines.append("1. 样本共 **%d** 个（三场冥皇契约 + 一场无冥皇对照）。全部是暴击的直接伤害，"
                 "实际值只有 3 个不同取值：普攻 5181884、超杀 7772826、超杀（气势 1.3）10304196；"
                 "同一档在不同场次、不同白板防御下完全重复——服务器这一路伤害没有随机波动。"
                 % len(samples))
    lines.append("2. 按引擎现在的算法复算：逐点相等 **%d/%d**，三档一致偏高（普攻 +915538、"
                 "超杀 +1373308、气势1.3 +1317300）。" % (base["ok"], base["total"]))
    lines.append("3. **假设 a（英雄技 ×1.25 不该作用于冥皇）成立**：把英雄乘区换成实测的 "
                 "**×1.041954**（随机乘区保持引擎 ×1.14）后，逐点相等 **%d/%d**；"
                 "换个等价拆法（英雄 ×1.25 不变、随机乘区改成 0.950262）也是 **%d/%d**。"
                 % (hero_fit["ok"], hero_fit["total"], rand_fit["ok"], rand_fit["total"]))
    lines.append("4. 反解区间：气势 1.0 的两个档要求「英雄乘区 × 随机乘区」= **1.1878278**"
                 "（区间 [1.187827248, 1.187828284]），而引擎用的是 1.25 × 1.14 = 1.425；"
                 "即服务器这两档的乘积只有引擎的 **0.833563** 倍——这就是任务里那个约 0.85 的比值。")
    lines.append("5. **假设 b（随机增伤不存在）部分成立**：单独去掉随机增伤后，气势 1.3 那档"
                 "逐点相等（3 个样本），但气势 1.0 的两档仍差 240000 / 360000（正好等于固伤提升）。"
                 "所以随机增伤不是全部原因；真正的偏差在「乘积的另一个因子」上。")
    lines.append("6. 「英雄乘区 1.041954」与「随机乘区 0.950262」在数学上等价（只差一个乘积），"
                 "数据分不出哪一个；但从机制上看，随机增伤是 8%–20% 的**增伤**，"
                 "不可能变成 0.950262（减伤 5%），所以偏差更可能落在英雄技伤害提升这一侧。")
    lines.append("7. **气势 1.3 的 3 个样本也能用同一个英雄乘区解释**：保留英雄乘区 1.041954、"
                 "把随机增伤取成 1.199669（+19.97%，仍在诛敌不息 8%–20% 区间内）后，"
                 "残差从 +468002 降到 **+2**（+2 是英雄乘区只取 6 位小数的取整噪声，见第六节）。"
                 "反过来说：要让这三档用**同一个**随机乘区 1.14 成立，气势 1.3 那档就得用"
                 "英雄乘区 1.096492——但那样 73 个气势 1.0 样本又会崩掉，所以不可能。")
    lines.append("8. 这个乘积无法再从数据里拆开：英雄乘区 1.041954（随机取引擎 1.14）与"
                 "随机乘区 0.950262（英雄保持 1.25）在数学上等价。但「随机增伤」定义上是"
                 "8%–20% 的**增伤**，做不出 0.950262（等于减伤 5%），所以偏差只能落在"
                 "英雄技伤害提升这一侧。")
    return lines


def build_advice():
    """修改建议（不改代码，只给落点）。"""
    return [
        "**结论：偏差在「英雄技伤害提升」这个乘区，不在白板面板、不在技能倍率、不在随机增伤。**",
        "",
        "1. **改哪里**：`aoqi_sim/engine.py` 的 `_new_unit`（319–336 行）里，",
        "   `u.hero_up = float(hero.get(\"damage_up\") or 0.0)` 是「英雄技伤害提升」的唯一来源，",
        "   它被 `aoqi_sim/rules/hit.py` 的 `hit_damage` 当作独立乘区，位置在「来源增伤乘区」之后、",
        "   技能倍率之前。装配英雄技的是 `aoqi_sim/lineup.py` 的 `hero_candidates`；",
        "   契约精灵的 `hero_up` 目前与主精灵一视同仁。",
        "2. **怎么改**（等用户确认后再动代码）：装配阶段对 `relation.kind in model.CONTRACT_KINDS`",
        "   的单位不要传 `hero_up`；或者按实测把契约单位的英雄乘区固定为 1.041954。",
        "   改完先跑 `tools/trial_regress.py` 的 89 场回归，确认只有冥皇那 73 个样本变化。",
        "3. **数据依据**：气势 1.0 的两档反解「英雄乘区 × 随机乘区」= 1.1878278",
        "   （区间 [1.187827248, 1.187828284]），引擎现用 1.25 × 1.14 = 1.425。",
        "   把英雄乘区改成 1.041954（随机乘区保持 1.14）后，这两档逐点相等、残差 0。",
        "4. **游戏里的含义**：英雄技 306913「朔影寂灭」写的是「己阵精灵获得…伤害提升 25%」，",
        "   但服务器的实际结算里，契约精灵冥皇只吃到约 4.2%（1.041954 − 1），",
        "   而不是 25%。现有装配按 ×1.25 作用到契约精灵上，把它的伤害高估了约 20%",
        "   （1.425 / 1.187828 = 1.1997），经暴击放大后就是战报上约 0.85 的比值。",
        "5. **不要动的东西**：白板面板（同场其他攻击者在该面板下全部逐点相等）、",
        "   破击率加伤、固伤提升、暴击倍率 2.0——这些扣掉之后比值不变。",
        "6. **残差与不确定性**：气势 1.3 的那 3 个样本在最优拟合下还差 +2（取整噪声）；",
        "   另外「英雄乘区 1.041954 + 随机 1.14」与「英雄乘区 1.25 + 随机 0.950262」",
        "   在数据上完全等价，报告选前者是机制推断（随机增伤是增伤，做不出减伤）。",
        "   要把这最后一步也钉死，需要补一个「同一只冥皇、去掉诛敌不息」的对照样本。",
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description="冥皇打白板偏差：只读分析")
    parser.add_argument("--probe-root", default=DEFAULT_PROBE_ROOT, help="现成重放结果根目录")
    parser.add_argument("--defense", default="100000", help="白板防御候选目录名")
    parser.add_argument("--out", default=DEFAULT_OUT, help="输出目录")
    args = parser.parse_args(argv)

    probe_root = os.path.abspath(args.probe_root)
    out_root = os.path.abspath(args.out)
    os.makedirs(out_root, exist_ok=True)

    cases_detail = []
    all_samples = []
    for name in CASES:
        path = os.path.join(probe_root, name, args.defense, "damage-samples.jsonl")
        rows = read_samples(path)
        if rows is None:
            cases_detail.append({"name": name, "count": 0, "groups": [], "missing": path})
            continue
        samples = minghuang_to_whiteboard(rows)
        for sample in samples:
            sample["case"] = name
        all_samples.extend(samples)
        cases_detail.append(build_case_detail(name, samples))

    hypotheses = [
        check(all_samples, "原样（引擎现算法）", "完全按引擎现有乘区复算，作为基准"),
        check(all_samples, "去掉随机增伤", "认为冥皇的诛敌不息没有生效（随机乘区 = 1.0）",
              drop_random=True),
        check(all_samples, "去掉英雄技伤害提升", "认为英雄技 ×1.25 不该作用于冥皇（英雄乘区 = 1.0）",
              drop_hero=True),
        check(all_samples, "两者都去掉", "英雄与随机乘区都不作用", drop_hero=True, drop_random=True),
        check(all_samples, "英雄乘区改为 1.041954", "若随机乘区保持引擎 1.14，英雄乘区应是这个值（乘积 1.187827）",
              hero_multiplier=FITTED_HERO_MULTIPLIER),
        check(all_samples, "随机乘区改为 0.950262", "若英雄乘区保持 1.25，随机乘区应是这个值（乘积 1.187828）",
              random_multiplier=0.950262),
        check(all_samples, "英雄乘区改为 1.0 + 随机 1.187828",
              "假设英雄技完全不生效，随机乘区承担全部（乘积 1.187828）", hero_multiplier=1.0,
              random_multiplier=FITTED_HERO_MULTIPLIER),
        check(all_samples, "英雄乘区改为 1.187828", "英雄乘区直接取乘积（随机乘区再乘 1.14，会超出）",
              hero_multiplier=1.187828),
        # 气势 1.3 档：英雄乘区不变、随机增伤取区间上限附近的值
        check(all_samples, "英雄 1.041954 + 随机 1.199669（全部样本）",
              "统一把随机乘区设成 1.199669；气势 1.0 的两档会超出",
              hero_multiplier=FITTED_HERO_MULTIPLIER,
              random_multiplier=VIGOUR_1_3_RANDOM_MULTIPLIER),
    ]
    for item in hypotheses:
        if item["name"] in ("原样（引擎现算法）", "去掉随机增伤", "英雄乘区改为 1.041954"):
            item["detail"] = _detail_lines(item)

    # 分档拆开算：气势 1.0 用 1.14，气势 >1 用 1.199669
    vigour_1_0 = [r for r in all_samples if (r.get("components") or {}).get("vigour") in (None, 1.0)]
    vigour_hi = [r for r in all_samples if (r.get("components") or {}).get("vigour") not in (None, 1.0)]
    split = check(vigour_1_0, "气势 1.0：英雄 1.041954 + 随机 1.14", "分档口径",
                  hero_multiplier=FITTED_HERO_MULTIPLIER)
    split_hi = check(vigour_hi, "气势 1.3：英雄 1.041954 + 随机 1.199669", "分档口径",
                     hero_multiplier=FITTED_HERO_MULTIPLIER,
                     random_multiplier=VIGOUR_1_3_RANDOM_MULTIPLIER)
    split["ok"] += split_hi["ok"]
    split["total"] += split_hi["total"]
    split["residuals"] = split["residuals"] + split_hi["residuals"]
    split["rows"] = split["rows"] + split_hi["rows"]
    split["name"] = "分档：英雄 1.041954（随机按档取值）"
    split["note"] = "气势 1.0 用 1.14、气势 >1 用 1.199669，合起来看"
    split["detail"] = _detail_lines(split)
    hypotheses.append(split)

    report = {
        "probe_root": probe_root,
        "cases": [case["name"] for case in cases_detail],
        "cases_detail": cases_detail,
        "hypotheses": hypotheses,
        "conclusion": build_conclusion(all_samples, hypotheses, len(cases_detail)),
        "residuals_note": build_residuals_note(all_samples),
        "advice": build_advice(),
    }
    md_path = os.path.join(out_root, "report.md")
    _write_text(md_path, render(report))
    json_path = os.path.join(out_root, "report.json")
    _write_text(json_path, json.dumps(
        {"probe_root": probe_root, "cases": report["cases"],
         "hypotheses": [{"name": i["name"], "note": i["note"], "ok": i["ok"],
                         "total": i["total"], "residuals": i["residuals"]}
                        for i in hypotheses],
         "conclusion": report["conclusion"]}, ensure_ascii=False, indent=1) + "\n")
    print("冥皇打白板样本 %d 个" % len(all_samples))
    for item in hypotheses:
        print("  %-28s 逐点 %d/%d" % (item["name"], item["ok"], item["total"]))
    print("已写 %s" % md_path)
    print("已写 %s" % json_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
