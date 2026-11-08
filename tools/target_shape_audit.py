#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""多目标形态审计：把「引擎选出来的目标形态」与「真机战报的目标形态」逐条对照。

⚠ **条件口径（先读这一条）**：预测目标走引擎 `pick_targets`，但**状态来自重放同步、技能与 `count`
取重放执行**。所以本文给出的百分比是「**给定真机态 + 真机技能，引擎选目标与真机是否同形**」，
**不是**「引擎从开战独立模拟的选目标准确率」，**不能**与独立模拟准确率、胜负基准或门禁 `target`
模块的一致率混用/对账（依据：`docs/research/2026-11-07-广域打击排除口径-独立验证.md` §7.3）。

口径（与 docs/research/2026-11-07-多目标形态审计-工具与基线.md 一致）：

0. **`engine.count` 的来源（2026-11-08 第十五轮 R10）**：预测用的 `count` 取自重放执行时的技能对象，
   而它**可能是被 `[强化出手]` 替换后的值**（`Engine._reinforced_skill`，`engine.py:1276-1287`）——
   第十四轮 t6 实测 qiji2 的 207272 在输入技能表里 `count=1`、执行时 `count=2`。所以**别拿输入技能表
   直接对账**；`[强化出手]` 与 `[光之奇迹]`（`wide_attack` 的来源）两条插件都还是 `待验证` 建模。

1. 语料：`output/battle/*/battle-inspection.json`；每份检查结果里的每场战斗都审计。独立模拟输入
   默认取 `tmp/zhanyi/regen/<场次名>.json`（与检查结果同名的 regen 输入），缺输入标「不可比」。
2. 真机侧（`report_shape`）：只看 `kind == "fighter"` 的 `targets[]` 条目；`raw.isse` 为真的
   才算**有效目标**（`isse` 假 / 缺省的是惰性占位，不参与形态比较）。每个有效目标的段数 =
   `max(len(raw.tn.att_hps), len(raw.tn.att_shps))`；没有伤害段（闪避、免疫）按 1 段。
3. 引擎侧（`start_prediction` / `apply_wide_attack`）：对同一场跑 `aoqi_sim.replay.replay()`，
   把战报逐条同步到引擎，然后在 `Engine._execute` 入口（主选目标之前、`出手前` 钩子之前，
   出手者/技能/站位/状态都已被重放同步）按 `Engine._execute` 的选目标路径算主选目标：
   `pick_targets(count)` 拿自然目标（`natural_out`），再按 `[灵力迷惑]` 改写。随后包一层
   `Engine.fire`：`出手前` 钩子跑完后再读 `[广域打击]` 状态补选 `extra_count` 位
   （exclude 用自然目标，第十三轮 F1）——**这一步必须在钩子之后**，因为 `[广域打击]` 是
   `出手前` 才挂上的状态（光之奇迹 207266 等），在入口读永远读不到。预测不写回引擎，
   预测调用 `pick_targets` 时会临时替换随机数状态（`judge.rng.getstate/setstate`），
   不让审计改变重放自身的判定序列；随后照常执行战报目标的结算。
   这样量的就是**选目标层**本身：站位、状态、生死、气势都由战报同步，不掺独立模拟的漂移
   （反过来说，它也因此**不是**独立模拟口径——见文件头的「条件口径」）。
4. 形态归一：预测 = 引擎返回的 uid 列表（同一 uid 出现几次就是几段）；真机 = 有效目标按战报
   顺序展开成的 uid 列表（一条 3 段的目标展开成 3 个相同 uid）。
5. 分类（`classify_shape`，先看目标位集合、再看每位段数）：
   - 一致：uid → 段数 映射完全相同；
   - 并段一致：目标位集合相同、总段数相同，只是段数在目标位之间分配得不同（并段口径）；
   - 段数不同：目标位集合相同、总段数不同（**段数模型层**，不是选目标层）；
   - 目标位多 / 目标位少：去重后的目标位数比真机多 / 少；
   - 目标位换位：目标位数相同、但目标位集合不同；
   - **`辅助技目标`（技能侧辅助判据）**：真机侧「全部有效目标都在**己方**（与出手者同队）且
     都没有 `att_hps`（没有攻击伤害段）」+ 技能侧「official `ft == "BuffOnly"` **或** 引擎骨架的
     `no_attack`」。这类出手**本来就不打敌方**（纯辅助/治疗），引擎 `no_attack` 预测为空是对的，
     真机显示的是被辅助/治疗的队友 ⇒ **单列一类、不进分母**（`positions_agree` 仍记 False，只用于
     偏差清单展示）。案例：`qiji+yisa #37`（207435 龙神 7434 纯辅助超杀，治疗 1,019,094、无
     `att_hps`；有效目标是己方 `1:3375`、被治疗的 `1:3253` 是 `isse=false`、未计入）。技能侧为什么
     要加 `no_attack`：**形态技复制导致 `ft` 不可观测**——形态技的技能对象是从基技复制的，
     `official_ft` 仍是基技的值（207435 实测继承 207434 的「伤害」）⇒ 只查 `ft` 会漏掉它；**全语料
     1 条走 `no_attack`**（`official_ft == "BuffOnly"` 这一支 0 命中）。**运维纪律（F3）**：改
     `no_attack` 覆盖面必须重跑审计基线——该标志来自待验证插件 7434 圣剑形态
     （`plugins/spirits/S/7434-圣剑形态.json`），它的建模状态一变，`support` 条数与分母会静默移动；
   - 技能号不同：引擎实际执行的技能号与战报 `skill_id` 不同（重放替换技等）。**展示名读作
     「重放替换技不同」**（报告里仍用这个内部键，测试锁着它）；它**实测恒 0**，只反映重放内替换，
     **发现不了**引擎自己选错技能；
   - 不可比：这一条没法复现（缺输入、单位不在输入、记录没执行、`ses == -1` 服务端未执行等），
     原因写在 `reason`。
6. 两层指标（`summary`）：
   - **目标位一致率**：只看去重后的目标位集合（`positions_agree`），是「选目标层」的主指标；
   - **形态完全一致率**：uid → 段数 映射相同（一致 + 并段一致），含段数口径。
   - 两条指标的分母都是 `comparable` = 去掉「不可比」**与**「辅助技目标」后的条数。
7. 分组：是否落在 `[集中]` 窗口内（出手时敌阵有存活单位带 `集中*` 状态）、
   技能是否带 `[广域打击]`（`出手前` 钩子跑完后持有者拿到 `广域打击` 状态）、以及是否常规出手。

用法：
    python tools/target_shape_audit.py --out tmp/round13/audit
    python tools/target_shape_audit.py --battle new-10-07-zx+暗天 --verbose
"""

import argparse
import json
import sys
import traceback
from collections import Counter, OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aoqi_sim.engine import Engine                        # noqa: E402
from aoqi_sim.plugins import load_dir                    # noqa: E402
from aoqi_sim.replay import replay                       # noqa: E402
from aoqi_sim.sources import load_battle                 # noqa: E402
from aoqi_sim.status import WIDE_ATTACK_STATUS           # noqa: E402

DEFAULT_BATTLES = ROOT / "output" / "battle"
DEFAULT_INPUTS = ROOT / "tmp" / "zhanyi" / "regen"
DEFAULT_PLUGINS = ROOT / "plugins"
DEFAULT_OUT = ROOT / "tmp" / "round13" / "audit"

# 分类顺序（报告与偏差清单按这个顺序排）
# 「辅助技目标」= 2026-11-08 第十五轮新增：技能侧辅助判据（official `ft` 或引擎 `no_attack`）打己方
# （不进分母，见文件头 §5）。
SUPPORT_CATEGORY = "辅助技目标"
CATEGORIES = ("一致", "并段一致", "目标位多", "目标位少", "目标位换位", SUPPORT_CATEGORY,
              "段数不同", "技能号不同", "不可比")
AGREED = ("一致", "并段一致")
# 不进分母的分类：不可比（没法复现）+ 辅助技目标（本来就不打敌方，引擎 no_attack 预测为空是对的）
NOT_COMPARABLE = ("不可比", SUPPORT_CATEGORY)
# 分类所属的层：选目标层（目标位集合）/ 段数层（每位多少段）/ 前置层（技能都没对上）
LAYERS = {
    "一致": "选目标层",
    "并段一致": "选目标层",
    "目标位多": "选目标层",
    "目标位少": "选目标层",
    "目标位换位": "选目标层",
    SUPPORT_CATEGORY: "",          # 单列一类，不属于选目标层/段数层（同「不可比」不进层分布）
    "段数不同": "段数层",
    "技能号不同": "前置层",
    "不可比": "",
}


# ---------------------------------------------------------------------------
# 纯函数层（口径）：不依赖引擎，测试直接打这里
# ---------------------------------------------------------------------------

def _num_count(value):
    """战报数值字段的段数：列表按长度，逗号串按段数，单值算 1 段，缺省 0。

    真机协议把每段伤害写成逗号串（`tn.att_hps = "-3549580,-3664250"`），
    不能整串当 1 段，否则「段数」维度永远恒为 1。
    """
    if value is None:
        return 0
    if isinstance(value, (list, tuple)):
        return len(value)
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",")]
        return len([part for part in parts if part])
    return 1


def target_segments(target):
    """真机 target 的段数与是否有效：有效 = `isse` 真（真正受击）。"""
    tn = ((target.get("raw") or {}).get("tn") or {})
    segments = max(_num_count(tn.get("att_hps")), _num_count(tn.get("att_shps")))
    effective = (target.get("raw") or {}).get("isse") is True
    if segments <= 0 and effective:
        segments = 1          # 闪避 / 免疫：战报没给伤害段，按 1 段处理
    return effective, segments


def report_shape(record):
    """真机侧形态：[{uid, segments}]，只含有 `isse` 真的 fighter 目标，按战报顺序。"""
    shape = []
    for target in record.get("targets") or []:
        if target.get("kind", "fighter") != "fighter":
            continue
        fighter_id = target.get("fighter_id")
        if fighter_id is None:
            continue
        effective, segments = target_segments(target)
        if not effective or segments <= 0:
            continue
        shape.append({"uid": "%s:%s" % (target.get("team_id"), fighter_id),
                      "segments": int(segments)})
    return shape


def report_inert_count(record):
    """惰性占位的条数（`isse` 假 / 无段的 fighter 目标），只用于报告说明。"""
    count = 0
    for target in record.get("targets") or []:
        if target.get("kind", "fighter") != "fighter":
            continue
        effective, segments = target_segments(target)
        if not effective or segments <= 0:
            count += 1
    return count


def buff_only_support(record, actor_team):
    """真机侧判据（`辅助技目标`）：这条记录的**全部有效目标都在己方**、且都**没有 `att_hps`**。

    技能侧辅助判据（official `ft=BuffOnly` 或引擎 `no_attack`）命中的纯辅助/治疗技能本来就不打敌方：
    战报里的「目标」是被辅助/治疗的队友，引擎 `no_attack` 预测为空**是对的**，不该记成「目标位少」。
    案例 `qiji+yisa #37`（207435 龙神 7434 纯辅助超杀，治疗 1,019,094）：有效目标是己方 `1:3375`
    （只有 `ahp`），被治疗的 `1:3253` 是 `isse=false`、未计入。

    「有效目标」的口径与 `report_shape` 完全一致（`kind == "fighter"` + `fighter_id` 非空 +
    `isse` 真 + 有段数）；`att_hps` 按 `_num_count` 判有没有段（`"0,0,0"` 也算有攻击段）。
    """
    targets = []
    for target in record.get("targets") or []:
        if target.get("kind", "fighter") != "fighter":
            continue
        if target.get("fighter_id") is None:
            continue
        effective, segments = target_segments(target)
        if not effective or segments <= 0:
            continue
        tn = ((target.get("raw") or {}).get("tn") or {})
        targets.append((target.get("team_id"), _num_count(tn.get("att_hps"))))
    if not targets:
        return False
    return all(team == actor_team and not att_hps for team, att_hps in targets)


def skill_is_buff_only(item):
    """技能侧判据：official `ft == "BuffOnly"`，或引擎骨架的 `no_attack`。

    形态技（`form_skill_offset`）的技能对象是从**基技**复制的，`official_ft` / `skill_class.ft`
    仍是基技的值（207435 实测继承 207434 的「伤害」）⇒ 形态技复制导致 `ft` 不可观测，只查 `ft`
    会漏掉它；引擎的 `no_attack` 才是 BuffOnly/纯辅助在引擎里的落点（`Engine.skill_for` 的形态分支）。
    全语料 1 条命中、走的是 `no_attack`（`official_ft == "BuffOnly"` 这一支 0 命中）。
    """
    if not item:
        return False
    if item.get("official_ft") == "BuffOnly":
        return True
    return item.get("skill_no_attack") is True


def expand(shape):
    """[{uid, segments}] → uid 列表（同一 uid 展开成 segments 个）。"""
    out = []
    for entry in shape:
        out.extend([entry["uid"]] * int(entry.get("segments") or 0))
    return out


def _distinct(expanded):
    """有序去重 + 每位次数。"""
    ordered = []
    counts = OrderedDict()
    for uid in expanded:
        if uid not in counts:
            ordered.append(uid)
            counts[uid] = 0
        counts[uid] += 1
    return ordered, counts


def classify_shape(predicted, real):
    """预测（uid 列表）与真机（[{uid, segments}]）→ 分类结果。

    返回 {category, predicted, real, positions, segments, positions_agree, segments_agree}：
    `predicted`/`real` 是展开后的 uid 列表，`positions`/`segments` 是去重后的目标位与段数。
    """
    pred_list = list(predicted or [])
    real_list = expand(real or [])
    pred_positions, pred_counts = _distinct(pred_list)
    real_positions, real_counts = _distinct(real_list)
    pred_map, real_map = dict(pred_counts), dict(real_counts)
    same_positions = set(pred_positions) == set(real_positions)
    result = {
        "predicted": pred_list,
        "real": real_list,
        "positions": {"predicted": pred_positions, "real": real_positions},
        "segments": {"predicted": pred_map, "real": real_map},
        "positions_agree": same_positions,
        "segments_agree": pred_map == real_map,
    }
    if pred_map == real_map:
        result["category"] = "一致"
    elif same_positions:
        if sum(pred_map.values()) == sum(real_map.values()):
            result["category"] = "并段一致"       # 段数在目标位之间重新分配
        else:
            result["category"] = "段数不同"       # 总段数不同：段数模型层
    elif len(pred_positions) > len(real_positions):
        result["category"] = "目标位多"
    elif len(pred_positions) < len(real_positions):
        result["category"] = "目标位少"
    else:
        result["category"] = "目标位换位"
    result["layer"] = LAYERS[result["category"]]
    return result


def shape_hint(category, predicted, real, real_inert=0):
    """给偏差一条可读的线索（只做提示，不改分类）。"""
    pred_list = list(predicted or [])
    real_list = expand(real or [])
    pred_positions, pred_counts = _distinct(pred_list)
    real_positions, real_counts = _distinct(real_list)
    if category in AGREED:
        return ""
    if category == SUPPORT_CATEGORY:
        return ("技能侧辅助判据（official `ft=BuffOnly` 或引擎骨架 `no_attack`）：真机有效目标全在己方"
                "且没有 `att_hps`（没有攻击伤害段），引擎 `no_attack` 预测为空是对的 ⇒ 单列、不进分母")
    if category == "段数不同":
        if len(real_positions) == 1 and sum(real_counts.values()) >= 2:
            return "真机单目标 %d 段、引擎 %d 段（多段命中口径）" % (
                sum(real_counts.values()), sum(pred_counts.values()))
        if len(pred_positions) == 1 and sum(pred_counts.values()) >= 2:
            return "引擎单目标 %d 段、真机 %d 段（多段命中口径）" % (
                sum(pred_counts.values()), sum(real_counts.values()))
        return "总段数 %d vs %d" % (sum(pred_counts.values()), sum(real_counts.values()))
    if category in ("目标位多", "目标位少"):
        if not real_positions:
            return "真机没有有效目标（%d 个惰性占位）" % real_inert
        if not pred_positions:
            return "引擎预测为空（no_attack / 无可选目标）"
        if len(real_positions) == 1 and sum(real_counts.values()) >= 2:
            return "真机单目标 %d 段、引擎 %d 个目标位（单目标多段 / 段数模型）" % (
                sum(real_counts.values()), len(pred_positions))
        extra = [uid for uid in pred_positions if uid not in set(real_positions)]
        missing = [uid for uid in real_positions if uid not in set(pred_positions)]
        pieces = []
        if extra:
            pieces.append("引擎多出 %s" % ",".join(extra))
        if missing:
            pieces.append("引擎少了 %s" % ",".join(missing))
        return "；".join(pieces)
    if category == "目标位换位":
        return "位数相同但目标不同"
    return ""


def focus_holders(engine, unit):
    """出手时敌阵存活单位里的 [集中] 持有者（引擎状态口径）。"""
    holders = []
    for enemy in engine.units.values():
        if enemy.team == unit.team or not enemy.alive:
            continue
        for name in engine.statuses.names(enemy.uid):
            if name.startswith("集中"):
                scope = name.partition("·")[2]
                holders.append({"uid": enemy.uid,
                                "scope": scope if scope in ("横向", "纵向") else "全体"})
                break
    return holders


def _rng_snapshot(engine):
    """预测调用 `pick_targets` 可能消费随机数（「目标及相邻」抽签）；先存状态，预测后还原。"""
    try:
        return engine.judge.rng.getstate()
    except Exception:                              # 没有随机数源的假引擎（测试）
        return None


def _rng_restore(engine, state):
    if state is None:
        return
    try:
        engine.judge.rng.setstate(state)
    except Exception:
        pass


def start_prediction(engine, unit, skill):
    """在 `Engine._execute` 入口算主选目标（与引擎 1516–1526 行同路径）。

    返回上下文 dict：`targets` 是当前预测（会被 `apply_wide_attack` 追加），
    `selected` 是 [灵力迷惑] 改写前的主选目标，`natural` 是自然目标（[集中] 改写前）。
    """
    count = skill.get("count", 1)
    info = {"count": count,
            "no_attack": bool(skill.get("no_attack")),
            "focus": focus_holders(engine, unit),
            "wide_attack": None,      # 补选位数（来自 [广域打击] 状态参数）
            "wide_present": False}    # 出手前钩子后是否拿到 [广域打击]（分组口径）
    state = _rng_snapshot(engine)
    natural_out = []
    try:
        if info["no_attack"]:
            targets = []
        else:
            targets = list(engine.pick_targets(unit, skill, count, report=False,
                                               natural_out=natural_out) or [])
    finally:
        _rng_restore(engine, state)
    natural = tuple(natural_out) if natural_out else tuple(targets)
    selected = list(targets)                       # [灵力迷惑] 等出手前改写前的主选目标
    if targets and engine.statuses.has(unit.uid, "灵力迷惑"):
        # 独立运行时把本次出手原定的每个目标逐个替换成持有者；保留目标数量与多段结算。
        targets = [unit.uid] * len(targets)
    return {"unit": unit, "skill": skill, "info": info, "selected": selected,
            "natural": natural, "targets": targets, "wide_done": False}


def apply_wide_attack(engine, context):
    """`出手前` 钩子跑完后按 [广域打击] 补选（与引擎 1534–1544 行同路径）。

    `[广域打击]` 是 `出手前` 才挂上的状态（光之奇迹 207266 等），必须在钩子之后读。
    exclude 用**自然目标**（[集中] 改写前；第十三轮 F1）；[灵力迷惑] 等出手前改写
    导致最终目标与主选目标不同时退回旧口径（exclude 用最终目标）。
    """
    if context.get("wide_done"):
        return context
    context["wide_done"] = True
    info, unit, skill = context["info"], context["unit"], context["skill"]
    wide = engine.statuses.get(unit.uid, WIDE_ATTACK_STATUS)
    if wide is None:
        return context
    info["wide_present"] = True
    if skill.get("no_attack") or info.get("count", 1) <= 1:
        return context
    extra_count = (wide.params or {}).get("value", 0)
    info["wide_attack"] = extra_count
    if not (isinstance(extra_count, int) and not isinstance(extra_count, bool) and extra_count > 0):
        return context
    # F1 的排除集口径落点：自然目标与最终目标不同（[集中] 把多位并到同一持有者）时用自然目标，
    # 否则两者逐位相同、用哪个都一样；[灵力迷惑] 改写后 targets != selected 时退回最终目标。
    use_natural = context["targets"] == context["selected"]
    context["info"]["natural_rewritten"] = tuple(context["natural"]) != tuple(context["selected"])
    context["info"]["wide_exclude"] = "natural" if use_natural else "targets"
    exclude = context["natural"] if use_natural else tuple(context["targets"])
    state = _rng_snapshot(engine)
    try:
        extra = engine.pick_targets(unit, skill, extra_count, report=False, exclude=exclude) or []
    finally:
        _rng_restore(engine, state)
    context["targets"] = list(context["targets"]) + list(extra)
    return context


def predict_shape(engine, unit, skill):
    """一次算完的便捷入口（`出手前` 状态已存在时等价；审计主流程用两个阶段）。

    返回 (uid 列表, 说明)：说明里有 count / no_attack / focus 持有者 / 广域打击补选位数。
    """
    context = start_prediction(engine, unit, skill)
    apply_wide_attack(engine, context)
    return list(context["targets"]), context["info"]


def group_of(record):
    """一条审计记录的分组：集中窗口 × 广域打击 × 常规出手。"""
    info = record.get("engine") or {}
    wide = info.get("wide_present") or info.get("wide_attack")
    return {
        "focus": "窗口内" if info.get("focus") else "窗口外",
        "wide": "带[广域打击]" if wide else "不带[广域打击]",
        "queue": "常规出手" if record.get("from_normal_queue") else "额外出手",
    }


def summarize(records):
    """按分类与分组汇总（纯函数，报告与终端都用它）。

    分母 `comparable` 去掉「不可比」**与**「辅助技目标」（2026-11-08 第十五轮）——后者是技能侧
    辅助判据（official `ft=BuffOnly` 或引擎 `no_attack`）打己方，引擎 `no_attack` 预测为空是对的，
    不该记成选目标偏差。
    """
    counts = Counter(record["category"] for record in records)
    comparable = [record for record in records if record["category"] not in NOT_COMPARABLE]
    agree = [record for record in comparable if record["category"] in AGREED]
    positions = [record for record in comparable if record.get("positions_agree")]
    groups = OrderedDict()
    for record in comparable:
        for key, value in group_of(record).items():
            bucket = groups.setdefault(key, OrderedDict())
            item = bucket.setdefault(value, {"total": 0, "agree": 0, "positions": 0,
                                             "counts": Counter()})
            item["total"] += 1
            item["counts"][record["category"]] += 1
            if record["category"] in AGREED:
                item["agree"] += 1
            if record.get("positions_agree"):
                item["positions"] += 1
    layers = Counter(record.get("layer") or "" for record in comparable)
    return {
        "total": len(records),
        "comparable": len(comparable),
        "agree": len(agree),
        "position_agree": len(positions),
        "consistent": counts.get("一致", 0),
        "merged": counts.get("并段一致", 0),
        "uncomparable": counts.get("不可比", 0),
        "support": counts.get(SUPPORT_CATEGORY, 0),
        "counts": {name: counts.get(name, 0) for name in CATEGORIES},
        "layers": {name: layers.get(name, 0) for name in ("选目标层", "段数层", "前置层")},
        "groups": OrderedDict((key, OrderedDict(
            (value, {"total": item["total"], "agree": item["agree"],
                     "positions": item["positions"], "counts": dict(item["counts"])})
            for value, item in bucket.items()))
            for key, bucket in groups.items()),
    }


def rate(summary, key="agree"):
    if not summary["comparable"]:
        return 0.0
    return 100.0 * summary[key] / summary["comparable"]


def deviation_sort_key(record):
    """偏差清单排序：先按分类严重度，再按场次/记录号（稳定、可复跑）。"""
    order = {name: index for index, name in enumerate(CATEGORIES)}
    return (order.get(record["category"], len(CATEGORIES)), record.get("battle", ""),
            record.get("record") or 0)


def render_markdown(report):
    """审计结果的 Markdown 摘要。"""
    summary = report["summary"]
    lines = ["# 多目标形态审计", "",
             "语料：`%s`（%d 场，%d 条出手记录）；输入：`%s`" % (
                 report["corpus"], report["battles"], summary["total"], report["inputs"]),
             "",
             "> ⚠ **`engine.count` 可能是被 `[强化出手]` 替换后的值**（`Engine._reinforced_skill`，"
             "`engine.py:1276-1287`）：第十四轮 t6 实测 qiji2 的 207272 输入 `count=1`、执行时 `count=2`。"
             "引用本表的 `count` 前先用重放执行侧确认（`[强化出手]` / `[光之奇迹]` 两条插件都还是"
             "「待验证」建模）。", "",
             "## 总一致率", "",
             "- **目标位一致率（选目标层）**：%d/%d = **%.2f%%**" % (
                 summary["position_agree"], summary["comparable"],
                 rate(summary, "position_agree")),
             "- **形态完全一致率（含段数口径）**：%d/%d = **%.2f%%**" % (
                 summary["agree"], summary["comparable"], rate(summary)),
             "- 其中逐位一致 %d 条、并段一致 %d 条；单列不进分母 %d 条（`辅助技目标`：技能侧辅助判据 "
             "official `ft=BuffOnly` 或引擎 `no_attack`（形态技复制导致 `ft` 不可观测，全语料 1 条走 "
             "`no_attack`）、真机有效目标全在己方且无 `att_hps`）；不可比 %d 条" % (
                 summary["consistent"], summary["merged"], summary.get("support", 0),
                 summary["uncomparable"]), "",
             "## 分类计数", "", "| 分类 | 层 | 条数 |", "| --- | --- | --- |"]
    for name in CATEGORIES:
        lines.append("| %s | %s | %d |" % (name, LAYERS.get(name) or "—",
                                           summary["counts"].get(name, 0)))
    lines += ["", "层分布（可比较 %d 条）：%s" % (
        summary["comparable"], "，".join("%s %d" % (key, value)
                                         for key, value in summary["layers"].items())), "",
              "## 分组", "", "| 分组 | 取值 | 可比较 | 目标位一致 | 位一致率 | 形态一致 | 形态一致率 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for key, bucket in summary["groups"].items():
        for value, item in bucket.items():
            total = item["total"] or 1
            lines.append("| %s | %s | %d | %d | %.2f%% | %d | %.2f%% |" % (
                key, value, item["total"], item["positions"],
                100.0 * item["positions"] / total, item["agree"], 100.0 * item["agree"] / total))
    reasons = summary.get("reasons") or {}
    if reasons:
        lines += ["", "## 不可比原因", "", "| 原因 | 条数 |", "| --- | --- |"]
        for reason, count in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append("| %s | %d |" % (reason, count))
    deviations = report.get("deviations") or []
    lines += ["", "## 偏差清单（前 %d 条 / 共 %d 条）" % (
        len(deviations), report.get("deviation_total", len(deviations))), "",
              "| 场次 | 记录 | 技能 | 分类 | 引擎目标位/段数 | 真机目标位/段数 | 分组 | 线索 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for record in deviations:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            record.get("battle"), record.get("record"), record.get("skill_id"),
            record["category"],
            _shape_text(record.get("positions", {}).get("predicted"),
                        record.get("segments", {}).get("predicted")),
            _shape_text(record.get("positions", {}).get("real"),
                        record.get("segments", {}).get("real")),
            "%s/%s" % (group_of(record)["focus"], group_of(record)["wide"]),
            record.get("hint") or record.get("reason") or ""))
    return "\n".join(lines) + "\n"


def _shape_text(positions, segments):
    if not positions:
        return "（空）"
    return " ".join("%s×%d" % (uid, (segments or {}).get(uid, 0)) for uid in positions)


# ---------------------------------------------------------------------------
# 引擎侧：重放同步态 + 出手瞬间重算选目标
# ---------------------------------------------------------------------------

def audit_battle(inspection_path, input_path, plugins, battle_index=0):
    """审计一份检查结果（一场战斗），返回审计记录列表。"""
    inspection = json.loads(Path(inspection_path).read_text(encoding="utf-8-sig"))
    battles = inspection.get("battles") or []
    if battle_index >= len(battles):
        raise ValueError("检查结果里没有第 %d 场" % (battle_index + 1))
    battle = load_battle(str(inspection_path), battle_index + 1)
    battle_input = json.loads(Path(input_path).read_text(encoding="utf-8-sig"))

    captured = []
    stack = []                                 # 当前出手的预测上下文（嵌套时取最内层）
    original_execute = Engine._execute
    original_fire = Engine.fire

    def recording_execute(self, u, kind, skill, targets=None, judgments=None, applied=None,
                          from_queue=False, extra=None, target_count=None):
        record_index = getattr(self, "report_status_record", None)
        context, error = None, None
        try:
            context = start_prediction(self, u, skill)
        except Exception as exc:               # 单条预测失败不拖整场
            error = "%s: %s" % (type(exc).__name__, exc)
        stack.append(context)
        try:
            return original_execute(self, u, kind, skill, targets=targets, judgments=judgments,
                                    applied=applied, from_queue=from_queue, extra=extra,
                                    target_count=target_count)
        finally:
            stack.pop()
            item = {"record": record_index, "kind": kind, "skill_id": skill.get("id"),
                    # 技能侧判据（第十五轮 `辅助技目标`）：ft 的官方值 + 引擎骨架的 no_attack
                    "official_ft": skill.get("official_ft") or
                                   (skill.get("skill_class") or {}).get("ft"),
                    "skill_no_attack": bool(skill.get("no_attack")),
                    "engine": context["info"] if context is not None else None,
                    "predicted": list(context["targets"]) if context is not None else None,
                    "actor": u.uid, "actor_race": u.spec.get("race_id"),
                    "from_normal_queue": bool(from_queue), "extra": extra}
            if error is not None:
                item["error"] = error
            captured.append(item)

    def recording_fire(self, timing, *args, **kwargs):
        result = original_fire(self, timing, *args, **kwargs)
        if timing == "出手前" and stack:
            context = stack[-1]
            if context is not None:
                actor = kwargs.get("actor", args[0] if args else None)
                if actor is context["unit"]:
                    try:
                        apply_wide_attack(self, context)
                    except Exception as exc:   # 补选失败：保留主选目标，记下原因
                        context["info"]["wide_error"] = "%s: %s" % (type(exc).__name__, exc)
        return result

    Engine._execute = recording_execute
    Engine.fire = recording_fire
    try:
        replay(battle_input, battle, plugins)
    finally:
        Engine._execute = original_execute
        Engine.fire = original_fire
    return _join(battle, captured)


def _is_skipped(record):
    """服务端明确没执行这条技能：`execute_code == -1`（`skill_execute.code` 同）。"""
    if record.get("execute_code") == -1:
        return True
    return ((record.get("skill_execute") or {}).get("code")) == -1


def _join(battle, captured):
    """把出手瞬间抓到的预测按记录号并到战报记录上，逐条分类。"""
    records = battle.get("actions") or []
    by_index = {}
    for item in captured:
        index = item.get("record")
        if index is None:
            continue
        by_index.setdefault(index, []).append(item)
    rows = []
    for record in records:
        if record.get("kind") != "skill":
            continue
        index = record.get("index")
        base = {
            "battle": battle.get("battle_id") or "",
            "record": index,
            "skill_id": record.get("skill_id"),
            "round": record.get("reported_round_number"),
            "actor": (record.get("source") or {}).get("fighter_id"),
            "team": (record.get("source") or {}).get("team_id"),
            "from_normal_queue": bool(record.get("from_normal_queue")),
            "real_shape": report_shape(record),
            "real_inert": report_inert_count(record),
            "category": "不可比",
            "layer": "",
            "reason": "",
        }
        items = by_index.get(index) or []
        item = items[0] if items else None
        if item is not None:
            base["engine"] = item.get("engine")
            base["predicted"] = item.get("predicted")
        if _is_skipped(record):
            base["reason"] = "ses == -1：服务端没有执行这条技能（真机没有有效目标）"
            rows.append(base)
            continue
        if not items:
            base["reason"] = "这条记录没有执行（出手者已死亡 / 无法行动 / 重放跳过）"
            rows.append(base)
            continue
        if len(items) > 1:
            base["reason"] = "同一记录执行了 %d 次（奇迹连打等），只取第一次" % len(items)
        if item.get("error"):
            base["reason"] = "预测失败：%s" % item["error"]
            rows.append(base)
            continue
        engine_skill = item.get("skill_id")
        if engine_skill != record.get("skill_id"):
            base["category"] = "技能号不同"
            base["layer"] = LAYERS["技能号不同"]
            base["reason"] = "引擎执行 %s、战报 %s" % (engine_skill, record.get("skill_id"))
            rows.append(base)
            continue
        result = classify_shape(item.get("predicted"), base["real_shape"])
        base.update(result)
        base["hint"] = shape_hint(base["category"], item.get("predicted"), base["real_shape"],
                                  base["real_inert"])
        # 第十五轮：技能侧辅助判据（official `ft=BuffOnly` 或引擎 `no_attack`）打己方
        # ⇒ 单列一类、不进分母（见 `buff_only_support`）
        if buff_only_support(record, base["team"]) and skill_is_buff_only(item):
            base["category"] = SUPPORT_CATEGORY
            base["layer"] = LAYERS[SUPPORT_CATEGORY]
            base["hint"] = shape_hint(SUPPORT_CATEGORY, item.get("predicted"), base["real_shape"],
                                      base["real_inert"])
        rows.append(base)
    return rows


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

def _battle_dirs(root, names=None):
    root = Path(root)
    dirs = sorted(path for path in root.iterdir() if (path / "battle-inspection.json").is_file())
    if names:
        wanted = set(names)
        dirs = [path for path in dirs if path.name in wanted]
    return dirs


def battle_summary(records):
    """按场次汇总（Markdown 与 JSON 都用）。"""
    table = OrderedDict()
    for record in records:
        item = table.setdefault(record["battle"], {"total": 0, "comparable": 0,
                                                   "agree": 0, "positions": 0,
                                                   "uncomparable": 0, "support": 0})
        item["total"] += 1
        if record["category"] == "不可比":
            item["uncomparable"] += 1
            continue
        if record["category"] == SUPPORT_CATEGORY:      # 第十五轮：辅助技目标单列、不进分母
            item["support"] += 1
            continue
        item["comparable"] += 1
        if record["category"] in AGREED:
            item["agree"] += 1
        if record.get("positions_agree"):
            item["positions"] += 1
    out = []
    for battle, item in table.items():
        comparable = item["comparable"]
        out.append({
            "battle": battle,
            "total": item["total"],
            "comparable": comparable,
            "agree": item["agree"],
            "positions": item["positions"],
            "uncomparable": item["uncomparable"],
            "support": item["support"],
            "position_rate": round(100.0 * item["positions"] / comparable, 2) if comparable else None,
            "shape_rate": round(100.0 * item["agree"] / comparable, 2) if comparable else None,
        })
    out.sort(key=lambda row: (row["position_rate"] if row["position_rate"] is not None else 999,
                              row["battle"]))
    return out


def run(battles_root=DEFAULT_BATTLES, inputs_root=DEFAULT_INPUTS, plugins_root=DEFAULT_PLUGINS,
        out=DEFAULT_OUT, names=None, top=30, verbose=False):
    battles_root, inputs_root = Path(battles_root), Path(inputs_root)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    plugins = load_dir(str(plugins_root))
    all_records, battle_notes = [], []
    dirs = _battle_dirs(battles_root, names)
    for number, directory in enumerate(dirs, 1):
        inspection_path = directory / "battle-inspection.json"
        input_path = inputs_root / (directory.name + ".json")
        if not input_path.is_file():
            battle_notes.append({"battle": directory.name,
                                 "reason": "缺少独立模拟输入 %s" % input_path})
            if verbose:
                print("[%d/%d] %s：缺少输入" % (number, len(dirs), directory.name))
            continue
        try:
            rows = audit_battle(inspection_path, input_path, plugins)
        except Exception as error:                     # 单场隔离：一场崩不拖累整轮
            battle_notes.append({"battle": directory.name,
                                 "reason": "%s: %s" % (type(error).__name__, error)})
            if verbose:
                print("[%d/%d] %s：%s" % (number, len(dirs), directory.name, error))
                traceback.print_exc()
            continue
        for row in rows:
            row["battle"] = directory.name
        all_records.extend(rows)
        if verbose:
            print("[%d/%d] %s：%d 条技能记录" % (number, len(dirs), directory.name, len(rows)))

    summary = summarize(all_records)
    reasons = Counter(row.get("reason") or "未写明" for row in all_records
                      if row["category"] == "不可比")
    summary["reasons"] = dict(reasons)
    deviations = sorted((row for row in all_records if row["category"] not in AGREED),
                        key=deviation_sort_key)
    report = {
        "corpus": str(battles_root),
        "inputs": str(inputs_root),
        "battles": len({row["battle"] for row in all_records}),
        "summary": summary,
        "battle_table": battle_summary(all_records),
        "deviations": deviations[:top],
        "deviation_total": len(deviations),
        "notes": battle_notes,
        "records": all_records,
    }
    (out / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                                    encoding="utf-8")
    (out / "audit.md").write_text(render_markdown(report), encoding="utf-8")

    print("多目标形态审计：%d 场 / %d 条技能记录" % (report["battles"], summary["total"]))
    print("可比较 %d 条；目标位一致 %d（%.2f%%）；形态完全一致 %d（%.2f%%）" % (
        summary["comparable"], summary["position_agree"], rate(summary, "position_agree"),
        summary["agree"], rate(summary)))
    print("分类：%s" % "，".join("%s %d" % (name, summary["counts"][name]) for name in CATEGORIES))
    if reasons:
        print("不可比原因：%s" % "，".join("%s×%d" % (key, value)
                                          for key, value in reasons.most_common(5)))
    for record in report["deviations"][:10]:
        print("  %s #%s %s：%s（引擎 %s / 真机 %s）%s" % (
            record.get("battle"), record.get("record"), record.get("skill_id"),
            record["category"],
            _shape_text(record.get("positions", {}).get("predicted"),
                        record.get("segments", {}).get("predicted")),
            _shape_text(record.get("positions", {}).get("real"),
                        record.get("segments", {}).get("real")),
            ("　" + record["hint"]) if record.get("hint") else ""))
    print("输出：%s" % (out / "audit.json"))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="多目标形态审计：条件口径（真机态由重放同步 + 真机技能，出手瞬间重算选目标）"
                    "对比真机战报；不可当独立模拟/胜率基准的准确率")
    parser.add_argument("--battles", default=str(DEFAULT_BATTLES), help="检查结果根目录")
    parser.add_argument("--inputs", default=str(DEFAULT_INPUTS),
                        help="独立模拟输入目录（按场次名对应 .json）")
    parser.add_argument("--plugins", default=str(DEFAULT_PLUGINS), help="插件目录")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录（写 audit.json / audit.md）")
    parser.add_argument("--battle", action="append", default=None, help="只审计这些场次（可重复）")
    parser.add_argument("--top", type=int, default=30, help="偏差清单条数（默认 30）")
    parser.add_argument("--verbose", action="store_true", help="打印每场进度")
    args = parser.parse_args(argv)
    run(args.battles, args.inputs, args.plugins, args.out, args.battle, args.top, args.verbose)
    return 0


if __name__ == "__main__":
    sys.exit(main())
