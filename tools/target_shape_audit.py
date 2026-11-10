#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""多目标形态审计：把「引擎选出来的目标形态」与「真机战报的目标形态」逐条对照。

⚠ **条件口径（先读这一条）**：预测目标走引擎 `pick_targets`，但**状态来自重放同步、技能与 `count`
取重放执行**。所以本文给出的百分比是「**给定真机态 + 真机技能，引擎选目标与真机是否同形**」，
**不是**「引擎从开战独立模拟的选目标准确率」，**不能**与独立模拟准确率、胜负基准或门禁 `target`
模块的一致率混用/对账（依据：`docs/research/2026-11-07-广域打击排除口径-独立验证.md` §7.3）。

🆕 **独立口径（2026-11-09 第十八轮 H15，`--independent`）**：另有一条**从 `trial_input` 独立开跑**
的路径——`run_independent_input()` 只做 `Engine(input, plugins).run()`（批量入口是 `run_independent()`），
**不重放、不读 `replay.json`、不把战报状态同步进引擎、不替换技能与 `count`**；它记录的是**引擎自己**
选的技能、`count` 与目标列表（`Engine.current_targets`，含 `[广域打击]` 补选与 `[集中]` 改写后的
最终结果）。与战报记录的对齐口径见 §8；两条口径的差异按「**技能与 count 差异 / 同步态差异 /
真实机制差异**」三分类对账（`compare_independent()`），**独立口径的分母只会更小、百分比只会更低，
两者不能互相替代**。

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

8. **独立口径（`--independent`，2026-11-09 第十八轮 H15）**：
   - 引擎侧：`run_independent()` 对同一份 `trial_input` 只调 `Engine(...).run()`。开头状态取输入的
     `units[].initial`/`panel`，之后**全部由引擎自己推进**；**不 import/调用 `replay()`**，不装
     `report_status_record`，不把战报的目标、判定、伤害、气势灌进引擎。每个出手在 `Engine._execute`
     入口记下引擎**自己**的上下文（技能号、`count`、敌阵存活集合、`[集中]` 持有者、出手者是否存活），
     出手返回后记下 `Engine.current_targets`（＝引擎最终目标列表，含 `[广域打击]` 补选与 `[集中]`
     改写），它就是独立口径的「预测形态」。
   - 真机侧：与条件口径完全相同的 `report_shape`（`kind == "fighter"` + `isse` 真 + 段数）。
   - 对齐（`align_independent`，纯函数）：按战报技能记录顺序扫描，在引擎出手序列里从上次配对的
     下一条起找**第一个「同一大回合（`reported_round_number` == 引擎 `round`）且同一出手者」**的
     出手；找不到 ⇒ 该记录「不可比」，原因写「独立模拟在该大回合没有该单位的出手」。中间被跳过的
     引擎出手计入 `extra_actions`（引擎自己多打的），**不影响分母**。
   - 分类：沿用 §5 的 `classify_shape`（同一 `AGREED`/分母口径、同样的「辅助技目标」单列规则）。
   - 两类差异对账（`compare_independent`，纯函数，输入是两份审计的 `records`）：只在**至少一侧
     不一致**的记录上分三类，顺序固定——
     ① **技能与 count 差异**：两侧执行的技能号或 `count` 不同（独立侧是引擎自己选的，条件侧是
        重放执行的，`[强化出手]` 等会改 `count`）；
     ② **同步态差异**：技能与 `count` 相同，但出手前的状态摘要不同（`[集中]` 持有者集合、敌阵
        存活集合、出手者死活）——即条件口径的「真机态」与引擎自己走出来的态不一样；
     ③ **真实机制差异**：技能、`count`、状态摘要全同，形态仍不同 ⇒ 属选目标规则层（`[集中]`
        改写/并段、默认目标、`[广域打击]` 覆盖等）。
   - **不能读成准确率**：独立口径把「引擎选技能 / 气势 / 生死漂移」也算进来，分母与条件口径不同，
     两者逐场对账只说明**差多少、差在哪一层**，不能互相替代（见文件头 ⚠ 与交付说明 §限制）。

用法：
    python tools/target_shape_audit.py --out tmp/round13/audit
    python tools/target_shape_audit.py --battle new-10-07-zx+暗天 --verbose
    python tools/target_shape_audit.py --independent --out %TEMP%\\r18t\\audit_indep
    python tools/target_shape_audit.py --independent --out <dir> --compare-condition <条件口径 audit.json>
"""

import argparse
import copy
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


def state_summary(engine, unit):
    """出手前的状态摘要（两类口径都记它，用于对账时区分「同步态差异」）。

    只放**能影响选目标**的三件：`[集中]` 持有者（含范围）、敌阵存活集合、出手者是否存活。
    刻意不记生命/气势/其他状态——那些差异会间接影响生死，但不构成「选目标层」的直接证据；
    要更细的诊断请另开工具，不要在这里悄悄加字段（会改变对账的三分类口径）。
    全部用 list（不是 tuple）：条件口径与独立口径可能一边来自 JSON、一边在内存里，
    tuple/list 混用会让 `state_summary_equal` 误判成「不同」。
    """
    return {
        "focus": ["%s(%s)" % (item["uid"], item["scope"])
                  for item in sorted(focus_holders(engine, unit), key=lambda x: x["uid"])],
        "alive_enemies": sorted(enemy.uid for enemy in engine.units.values()
                                if enemy.team != unit.team and enemy.alive),
        "actor_alive": bool(getattr(unit, "alive", True)),
    }


def state_focus_uids(state):
    """状态摘要里的 `[集中]` 持有者 uid 列表（`uid(范围)` → `uid`）。"""
    return [text.split("(")[0] for text in (state or {}).get("focus") or []]


def state_summary_equal(left, right):
    """两份状态摘要是否等价（缺字段按不同处理：缺＝不可比，不按相同算）。"""
    if not left or not right:
        return False
    return (list(left.get("focus") or []) == list(right.get("focus") or [])
            and list(left.get("alive_enemies") or []) == list(right.get("alive_enemies") or [])
            and bool(left.get("actor_alive")) == bool(right.get("actor_alive")))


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
    """审计一份检查结果（一场战斗），返回审计记录列表。

    **条件口径**：走 `replay()` 把战报逐条同步进引擎，只在 `Engine._execute` 入口重算选目标。
    `replay` 在这里**惰性导入**：独立口径（`--independent`）从不调用本函数，模块被导入时
    不会拉起重放依赖（测试用 AST + 屏蔽 import 两种方式核查）。
    """
    from aoqi_sim.replay import replay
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
        # 出手前的状态摘要（第十八轮 H15）：与独立口径 `run_independent` 记同一组字段，
        # 供 `compare_independent` 区分「同步态差异 / 真实机制差异」。
        state = state_summary(self, u)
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
                    "state": dict(state, alive_enemies=list(state["alive_enemies"])),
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
            base["engine_state"] = item.get("state")      # 第十八轮 H15：出手前状态摘要
            base["engine_skill_id"] = item.get("skill_id")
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
# 独立口径（2026-11-09 第十八轮 H15）：从 trial_input 独立开跑，不读重放同步态
# ---------------------------------------------------------------------------
#
# 与上面「条件口径」的分工：
#   - 条件口径（`audit_battle`）：`replay()` 把战报逐条同步进引擎，预测只在出手瞬间重算选目标；
#     它回答「给定真机态 + 真机技能，选目标层是否同形」。
#   - 独立口径（本节）：只用 `trial_input` + 插件，`Engine(...).run()` 自己走完；出手序列、技能、
#     `count`、状态全部是引擎自己的。它回答「从开战独立模拟，选目标与真机的形态差多少」。
# 本节的所有函数**都不 import / 不调用 `replay()`**（测试用 AST 与「屏蔽 aoqi_sim.replay 导入」
# 两种方式核查；`audit_battle` 里的 `replay` 是函数内惰性导入）。

INDEPENDENT_UNMATCHED = "独立模拟未走到（同一大回合里没有该单位的出手）"
DIFF_SKILL = "技能与 count 差异"
DIFF_STATE = "同步态差异"
DIFF_MECHANISM = "真实机制差异"
DIFF_KINDS = (DIFF_SKILL, DIFF_STATE, DIFF_MECHANISM)
COMPARE_SAME = "两侧一致"
COMPARE_UNCOMPARABLE = "不可比"


def actor_uid(record):
    """战报记录的出手者 uid（`队伍:fighter_id`），与输入 `units[].uid` 同一写法。"""
    source = record.get("source") or {}
    team, fighter = source.get("team_id"), source.get("fighter_id")
    if team is None or fighter is None:
        return None
    return "%s:%s" % (team, fighter)


def skill_is_buff_only_action(action):
    """独立口径的技能侧辅助判据（字段名与 `skill_is_buff_only` 的输入对齐）。"""
    return skill_is_buff_only({"official_ft": action.get("official_ft"),
                               "skill_no_attack": action.get("no_attack")})


def _independent_base(record):
    """一条独立口径记录的公共字段（与条件口径 `_join` 的 base 同结构，便于对账）。"""
    return {
        "battle": "",
        "record": record.get("index"),
        "skill_id": record.get("skill_id"),
        "round": record.get("reported_round_number"),
        "actor": (record.get("source") or {}).get("fighter_id"),
        "team": (record.get("source") or {}).get("team_id"),
        "actor_uid": actor_uid(record),
        "from_normal_queue": bool(record.get("from_normal_queue")),
        "real_shape": report_shape(record),
        "real_inert": report_inert_count(record),
        "category": "不可比",
        "layer": "",
        "reason": "",
        "mode": "independent",
    }


def align_independent(records, actions):
    """战报技能记录 ↔ 引擎独立出手 的有序对齐 + 分类（纯函数）。

    对齐规则（写死，报告里要照抄）：按战报技能记录顺序扫描，在引擎出手序列里从**上次配对的
    下一条**起找第一个「同一大回合（`reported_round_number` == 引擎 `round`）且同一出手者」的
    出手；找不到 ⇒ 不可比（`INDEPENDENT_UNMATCHED`）。被跳过的引擎出手计入 `extra_actions`
    （引擎自己多打的），不占分母。`ses == -1` 的记录按条件口径同一纪律直接记不可比、不配对手。
    """
    rows = []
    pointer = 0
    extra_actions = 0
    for record in records:
        if record.get("kind") != "skill":
            continue
        base = _independent_base(record)
        if _is_skipped(record):
            base["reason"] = "ses == -1：服务端没有执行这条技能（真机没有有效目标）"
            rows.append(base)
            continue
        actor, round_no = base["actor_uid"], base["round"]
        match, skipped_here = None, 0
        for offset in range(pointer, len(actions)):
            action = actions[offset]
            action_round = action.get("round")
            if round_no is not None and action_round is not None:
                if action_round > round_no:
                    break
                if action_round < round_no:
                    skipped_here += 1
                    continue
            if action.get("actor") != actor:
                skipped_here += 1
                continue
            match = offset
            break
        if match is None:
            base["reason"] = INDEPENDENT_UNMATCHED
            rows.append(base)
            continue
        extra_actions += skipped_here
        pointer = match + 1
        action = actions[match]
        base["engine"] = {"count": action.get("count"),
                          "no_attack": bool(action.get("no_attack")),
                          "focus": state_focus_uids(action.get("state")),
                          "wide_present": bool(action.get("wide_present")),
                          "wide_attack": action.get("wide_attack"),
                          "repeat": action.get("repeat")}
        base["engine_state"] = action.get("state")
        base["engine_skill_id"] = action.get("skill_id")
        base["predicted"] = list(action.get("targets") or [])
        base["extra_action_skips"] = skipped_here
        engine_skill = action.get("skill_id")
        if engine_skill != record.get("skill_id"):
            base["category"] = "技能号不同"
            base["layer"] = LAYERS["技能号不同"]
            base["reason"] = "引擎独立开跑执行 %s、战报 %s" % (engine_skill, record.get("skill_id"))
            rows.append(base)
            continue
        result = classify_shape(base["predicted"], base["real_shape"])
        base.update(result)
        base["hint"] = shape_hint(base["category"], base["predicted"], base["real_shape"],
                                  base["real_inert"])
        if buff_only_support(record, base["team"]) and skill_is_buff_only_action(action):
            base["category"] = SUPPORT_CATEGORY
            base["layer"] = LAYERS[SUPPORT_CATEGORY]
            base["hint"] = shape_hint(SUPPORT_CATEGORY, base["predicted"], base["real_shape"],
                                      base["real_inert"])
        rows.append(base)
    return rows, extra_actions


def run_independent_input(battle_input, plugins, seed=None, max_rounds=None, max_events=None):
    """真正独立地开跑一份战斗输入：`Engine(...).run()`，不重放、不同步战报。

    返回 `{"actions": [...], "seed", "rounds", "winner", "reason", "error", "events"}`；
    每个 action 记引擎**自己**的 `round`/出手者/技能号/`count`/出手前状态摘要/最终目标列表
    （`Engine.current_targets`，含 `[广域打击]` 补选与 `[集中]` 改写）。
    单场引擎异常（事件上限等）只记 `error`，不抛给调用方。
    """
    data = copy.deepcopy(battle_input)
    scene = data.setdefault("scene", {})
    if seed is not None:
        scene["seed"] = int(seed)
    if max_rounds is not None:
        scene["max_rounds"] = max(int(scene.get("max_rounds") or 0), int(max_rounds))
    actions = []
    original_execute = Engine._execute

    def recording_execute(self, u, kind, skill, targets=None, judgments=None, applied=None,
                          from_queue=False, extra=None, target_count=None):
        frame = {"actor": u.uid, "skill_id": skill.get("id"), "kind": kind,
                 "count": skill.get("count", 1), "repeat": skill.get("repeat") or 1,
                 "no_attack": bool(skill.get("no_attack")),
                 "official_ft": skill.get("official_ft") or
                                (skill.get("skill_class") or {}).get("ft"),
                 "round": self.round, "turn": self.turn,
                 "from_queue": bool(from_queue), "extra": extra,
                 # 独立口径的自查位：judgments/applied 只有重放会传值（战报判定/实际扣除），
                 # 独立开跑应当恒 False；`audit-independent.json` 的 `runs` 与测试都读它。
                 "from_replay": judgments is not None or applied is not None,
                 "state": state_summary(self, u),
                 "targets": [], "target_count": None,
                 "wide_present": False, "wide_attack": None}
        actions.append(frame)
        try:
            return original_execute(self, u, kind, skill, targets=targets, judgments=judgments,
                                    applied=applied, from_queue=from_queue, extra=extra,
                                    target_count=target_count)
        finally:
            final = list(getattr(self, "current_targets", []) or [])
            frame["targets"] = final
            frame["target_count"] = getattr(self, "current_target_count", None)
            # [广域打击] 分组代理：最终目标数超过 count ⇒ 补选过（独立口径不重算补选位数）
            beyond = len(final) - int(frame["count"] or 0)
            frame["wide_attack"] = beyond if beyond > 0 and not frame["no_attack"] else None
            frame["wide_present"] = frame["wide_attack"] is not None

    error, result, engine = None, {}, None
    Engine._execute = recording_execute
    try:
        try:
            engine = Engine(data, plugins) if max_events is None \
                else Engine(data, plugins, max_events=int(max_events))
            result = engine.run()
        finally:
            Engine._execute = original_execute
    except Exception as exc:                     # 单场跑崩（事件上限等）不拖整轮
        error = "%s: %s" % (type(exc).__name__, exc)
    events = len(result.get("log") or []) if result else len(getattr(engine, "log", []) or [])
    return {"actions": actions, "seed": scene.get("seed"), "rounds": result.get("rounds"),
            "winner": result.get("winner"), "reason": result.get("reason"),
            "error": error, "events": events}


def audit_battle_independent(inspection_path, input_path, plugins, battle_index=0, seed=None,
                             battle_input=None, run=None, max_rounds=None, max_events=None):
    """独立口径审计一场：引擎从 `trial_input` 独立开跑，与战报记录逐条对齐分类。"""
    inspection = json.loads(Path(inspection_path).read_text(encoding="utf-8-sig"))
    battles = inspection.get("battles") or []
    if battle_index >= len(battles):
        raise ValueError("检查结果里没有第 %d 场" % (battle_index + 1))
    battle = load_battle(str(inspection_path), battle_index + 1)
    if battle_input is None:
        battle_input = json.loads(Path(input_path).read_text(encoding="utf-8-sig"))
    if run is None:
        run = run_independent_input(battle_input, plugins, seed=seed, max_rounds=max_rounds,
                                    max_events=max_events)
    records = [record for record in battle.get("actions") or [] if record.get("kind") == "skill"]
    rows, extra_actions = align_independent(records, run["actions"])
    return rows, dict(run, extra_actions=extra_actions, records=len(records))


def compare_independent(independent_rows, conditional_rows):
    """两条口径逐条对账 → (明细, 汇总)；只在至少一侧不一致的记录上分三类（纯函数）。

    分类顺序写死（报告要照抄）：
    1. **技能与 count 差异**：独立侧执行的技能号 ≠ 战报技能号，或独立 `count` ≠ 条件口径
       （＝重放执行）的 `count`；
    2. **同步态差异**：技能与 `count` 相同，但出手前状态摘要（`[集中]` 持有者 / 敌阵存活集合 /
       出手者死活）不同；
    3. **真实机制差异**：三者全同、形态仍不同 ⇒ 选目标规则层（`[集中]` 改写并段、默认目标、
       `[广域打击]` 覆盖等）。
    """
    conditional = {}
    for row in conditional_rows or []:
        conditional[(row.get("battle"), row.get("record"))] = row
    detail = []
    counts = Counter()
    for row in independent_rows or []:
        key = (row.get("battle"), row.get("record"))
        cond = conditional.get(key)
        item = {"battle": row.get("battle"), "record": row.get("record"),
                "skill_id": row.get("skill_id"),
                "independent_category": row.get("category"),
                "conditional_category": (cond or {}).get("category"),
                "independent_skill": row.get("engine_skill_id"),
                "conditional_skill": (cond or {}).get("engine_skill_id"),
                "independent_count": (row.get("engine") or {}).get("count"),
                "conditional_count": ((cond or {}).get("engine") or {}).get("count"),
                "kind": ""}
        if cond is None:
            item["kind"] = "条件口径缺少该记录"
        elif row.get("category") == "不可比" or cond.get("category") == "不可比":
            item["kind"] = COMPARE_UNCOMPARABLE
        elif row.get("category") in AGREED and cond.get("category") in AGREED:
            item["kind"] = COMPARE_SAME
        elif (row.get("engine_skill_id") != row.get("skill_id")
              or item["independent_count"] != item["conditional_count"]):
            item["kind"] = DIFF_SKILL
            item["skill_reason"] = ("技能号不同" if row.get("engine_skill_id") != row.get("skill_id")
                                    else "count 不同")
        elif not state_summary_equal(row.get("engine_state"), cond.get("engine_state")):
            item["kind"] = DIFF_STATE
        else:
            item["kind"] = DIFF_MECHANISM
        if item["kind"] not in (COMPARE_SAME, COMPARE_UNCOMPARABLE, "条件口径缺少该记录"):
            # 形态变化方向：条件口径（近似「给定真机态」）一致、独立口径不一致 ⇒ 独立侧退步；
            # 两侧都不一致但分类相同 ⇒ 同错不同落点（随机数/状态细节）；反过来只有 1 条量级。
            mine = row.get("category") in AGREED
            other = cond.get("category") in AGREED
            item["agreement_change"] = ("条件一致→独立不一致" if other and not mine
                                        else "两侧同分类" if other == mine
                                        else "独立一致→条件不一致")
        counts[item["kind"]] += 1
        detail.append(item)
    change = Counter(item.get("agreement_change") for item in detail
                     if item.get("agreement_change"))
    skill_reason = Counter(item.get("skill_reason") for item in detail if item.get("skill_reason"))
    summary = {"total": len(detail), "counts": dict(counts),
               "kinds": {name: counts.get(name, 0) for name in
                         (COMPARE_SAME, DIFF_SKILL, DIFF_STATE, DIFF_MECHANISM,
                          COMPARE_UNCOMPARABLE, "条件口径缺少该记录")},
               "agreement_change": dict(change), "skill_reason": dict(skill_reason)}
    return detail, summary


def independent_battle_table(independent_rows, conditional_rows=None):
    """逐场：独立口径 分子/分母 + 条件口径同场读数（有对账数据时）。"""
    def bucket(rows):
        table = OrderedDict()
        for row in rows or []:
            item = table.setdefault(row.get("battle"), {"total": 0, "comparable": 0,
                                                        "agree": 0, "positions": 0,
                                                        "uncomparable": 0, "support": 0})
            item["total"] += 1
            if row.get("category") == "不可比":
                item["uncomparable"] += 1
                continue
            if row.get("category") == SUPPORT_CATEGORY:
                item["support"] += 1
                continue
            item["comparable"] += 1
            if row.get("category") in AGREED:
                item["agree"] += 1
            if row.get("positions_agree"):
                item["positions"] += 1
        return table
    mine = bucket(independent_rows)
    other = bucket(conditional_rows)
    out = []
    for battle in sorted(mine):
        item = mine[battle]
        cond = other.get(battle) or {}
        out.append({
            "battle": battle,
            "total": item["total"], "comparable": item["comparable"],
            "agree": item["agree"], "positions": item["positions"],
            "uncomparable": item["uncomparable"], "support": item["support"],
            "position_rate": round(100.0 * item["positions"] / item["comparable"], 2)
            if item["comparable"] else None,
            "shape_rate": round(100.0 * item["agree"] / item["comparable"], 2)
            if item["comparable"] else None,
            "conditional_comparable": cond.get("comparable"),
            "conditional_positions": cond.get("positions"),
            "conditional_agree": cond.get("agree"),
            "delta_positions": (item["positions"] - cond["positions"]) if cond.get("comparable") else None,
            "delta_agree": (item["agree"] - cond["agree"]) if cond.get("comparable") else None,
        })
    return out


def render_independent_markdown(report):
    """独立口径审计的 Markdown 摘要（含三条口径对账与逐场表）。"""
    summary = report["summary"]
    lines = ["# 多目标形态审计（独立口径：从 `trial_input` 独立开跑）", "",
             "语料：`%s`（%d 场 / %d 条战报技能记录）；输入：`%s`" % (
                 report["corpus"], report["battles"], summary["total"], report["inputs"]), "",
             "> 口径：`Engine(input, plugins).run()` 自己走完，**不重放、不读 `replay.json` 的同步态、"
             "不替换技能与 `count`**；对齐规则与三分类见工具文件头 §8。**本表不是条件口径的替代**，"
             "两者逐场对账只说明差多少、差在哪一层。", "",
             "## 总一致率（独立口径）", "",
             "- **目标位一致率（选目标层）**：%d/%d = **%.2f%%**" % (
                 summary["position_agree"], summary["comparable"],
                 rate(summary, "position_agree")),
             "- **形态完全一致率（含段数口径）**：%d/%d = **%.2f%%**" % (
                 summary["agree"], summary["comparable"], rate(summary)),
             "- 其中逐位一致 %d、并段一致 %d；不可比 %d（独立模拟未走到 %d 条 / 服务端未执行 %d 条）；"
             "辅助技目标 %d（单列不进分母）" % (
                 summary["consistent"], summary["merged"], summary["uncomparable"],
                 (summary.get("reasons") or {}).get(INDEPENDENT_UNMATCHED, 0),
                 (summary.get("reasons") or {}).get(
                     "ses == -1：服务端没有执行这条技能（真机没有有效目标）", 0),
                 summary.get("support", 0)), "",
             "## 分类计数", "", "| 分类 | 层 | 条数 |", "| --- | --- | --- |"]
    for name in CATEGORIES:
        lines.append("| %s | %s | %d |" % (name, LAYERS.get(name) or "—",
                                           summary["counts"].get(name, 0)))
    compare = report.get("compare") or {}
    if compare:
        counts = compare.get("kinds") or {}
        lines += ["", "## 与条件口径逐条对账（三分类）", "",
                  "| 差异类型 | 条数 |", "| --- | --- |",
                  "| 两侧一致 | %d |" % counts.get(COMPARE_SAME, 0),
                  "| 技能与 count 差异 | %d |" % counts.get(DIFF_SKILL, 0),
                  "| 同步态差异 | %d |" % counts.get(DIFF_STATE, 0),
                  "| 真实机制差异 | %d |" % counts.get(DIFF_MECHANISM, 0),
                  "| 不可比 | %d |" % counts.get(COMPARE_UNCOMPARABLE, 0),
                  "", "变化方向：%s" % "，".join(
                      "%s %d" % (key, value)
                      for key, value in (compare.get("agreement_change") or {}).items()),
                  "", "技能差异细分：%s" % "，".join(
                      "%s %d" % (key, value)
                      for key, value in (compare.get("skill_reason") or {}).items()),
                  "", "条件口径读数（同一次运行）：目标位一致 %s/%s、形态一致 %s/%s" % (
                      compare.get("conditional_positions"), compare.get("conditional_comparable"),
                      compare.get("conditional_agree"), compare.get("conditional_comparable"))]
    lines += ["", "## 逐场对账", "",
              "| 场次 | 独立 可比较 | 独立 目标位一致 | 独立 形态一致 | 条件 可比较 | 条件 目标位一致 | Δ目标位 | Δ形态 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in report.get("battle_table") or []:
        lines.append("| %s | %d | %d | %d | %s | %s | %s | %s |" % (
            row["battle"], row["comparable"], row["positions"], row["agree"],
            row.get("conditional_comparable", "—"), row.get("conditional_positions", "—"),
            row.get("delta_positions", "—"), row.get("delta_agree", "—")))
    runs = report.get("runs") or {}
    if runs:
        errors = [name for name, item in runs.items() if item.get("error")]
        lines += ["", "## 独立开跑状态", "",
                  "- 场次 %d；引擎异常 %d 场%s" % (
                      len(runs), len(errors),
                      ("（%s）" % "，".join(errors)) if errors else ""),
                  "- 引擎自己多出的出手（未占用分母）：%d 条" % sum(
                      item.get("extra_actions") or 0 for item in runs.values())]
    deviations = report.get("deviations") or []
    if deviations:
        lines += ["", "## 独立口径偏差清单（前 %d 条 / 共 %d 条）" % (
            len(deviations), report.get("deviation_total", len(deviations))), "",
                  "| 场次 | 记录 | 技能 | 分类 | 引擎目标位/段数 | 真机目标位/段数 | 线索 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for record in deviations:
            lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                record.get("battle"), record.get("record"), record.get("skill_id"),
                record["category"],
                _shape_text(record.get("positions", {}).get("predicted"),
                            record.get("segments", {}).get("predicted")),
                _shape_text(record.get("positions", {}).get("real"),
                            record.get("segments", {}).get("real")),
                record.get("hint") or record.get("reason") or ""))
    return "\n".join(lines) + "\n"


def run_independent(battles_root=DEFAULT_BATTLES, inputs_root=DEFAULT_INPUTS,
                    plugins_root=DEFAULT_PLUGINS, out=DEFAULT_OUT, names=None, top=30,
                    verbose=False, seed=None, compare_condition=None, max_rounds=None,
                    max_events=None):
    """独立口径批量审计（`--independent`）；`compare_condition` 给条件口径 audit.json 时做三分类对账。"""
    battles_root, inputs_root = Path(battles_root), Path(inputs_root)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    plugins = load_dir(str(plugins_root))
    all_records, battle_notes, runs = [], [], OrderedDict()
    dirs = _battle_dirs(battles_root, names)
    for number, directory in enumerate(dirs, 1):
        inspection_path = directory / "battle-inspection.json"
        input_path = inputs_root / (directory.name + ".json")
        if not input_path.is_file():
            battle_notes.append({"battle": directory.name,
                                 "reason": "缺少独立模拟输入 %s" % input_path})
            continue
        try:
            rows, run_info = audit_battle_independent(inspection_path, input_path, plugins,
                                                      seed=seed, max_rounds=max_rounds,
                                                      max_events=max_events)
        except Exception as error:                     # 单场隔离：一场崩不拖累整轮
            battle_notes.append({"battle": directory.name,
                                 "reason": "%s: %s" % (type(error).__name__, error)})
            if verbose:
                print("[%d/%d] %s：%s" % (number, len(dirs), directory.name, error))
            continue
        for row in rows:
            row["battle"] = directory.name
        all_records.extend(rows)
        runs[directory.name] = {key: run_info.get(key) for key in
                                ("seed", "rounds", "winner", "reason", "error", "events",
                                 "extra_actions", "records")}
        if verbose:
            print("[%d/%d] %s：引擎出手 %d 次 / 战报 %d 条 / 对齐后记录 %d 条" % (
                number, len(dirs), directory.name, len(run_info.get("actions") or []),
                run_info.get("records"), len(rows)))
    summary = summarize(all_records)
    reasons = Counter(row.get("reason") or "未写明" for row in all_records
                      if row["category"] == "不可比")
    summary["reasons"] = dict(reasons)
    deviations = sorted((row for row in all_records if row["category"] not in AGREED),
                        key=deviation_sort_key)
    report = {
        "mode": "independent",
        "corpus": str(battles_root), "inputs": str(inputs_root),
        "battles": len({row["battle"] for row in all_records}),
        "summary": summary,
        "battle_table": independent_battle_table(all_records),
        "deviations": deviations[:top], "deviation_total": len(deviations),
        "notes": battle_notes, "runs": dict(runs), "records": all_records,
    }
    compare = None
    if compare_condition:
        conditional = json.loads(Path(compare_condition).read_text(encoding="utf-8-sig"))
        detail, compare_summary = compare_independent(all_records, conditional.get("records"))
        cond_summary = conditional.get("summary") or {}
        compare_summary["conditional_comparable"] = cond_summary.get("comparable")
        compare_summary["conditional_positions"] = cond_summary.get("position_agree")
        compare_summary["conditional_agree"] = cond_summary.get("agree")
        report["battle_table"] = independent_battle_table(all_records, conditional.get("records"))
        compare = {"source": str(compare_condition), "summary": compare_summary,
                   "detail": detail}
        report["compare"] = compare_summary
    (out / "audit-independent.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "audit-independent.md").write_text(render_independent_markdown(report), encoding="utf-8")
    if compare is not None:
        (out / "audit-compare.json").write_text(
            json.dumps(compare, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print("独立口径审计：%d 场 / %d 条战报技能记录" % (report["battles"], summary["total"]))
    print("可比较 %d 条；目标位一致 %d（%.2f%%）；形态完全一致 %d（%.2f%%）" % (
        summary["comparable"], summary["position_agree"], rate(summary, "position_agree"),
        summary["agree"], rate(summary)))
    print("分类：%s" % "，".join("%s %d" % (name, summary["counts"][name]) for name in CATEGORIES))
    if reasons:
        print("不可比原因：%s" % "，".join("%s×%d" % (key, value)
                                          for key, value in reasons.most_common(5)))
    if compare is not None:
        kinds = compare["summary"]["kinds"]
        print("与条件口径对账：两侧一致 %d；技能与 count 差异 %d；同步态差异 %d；真实机制差异 %d；不可比 %d" % (
            kinds[COMPARE_SAME], kinds[DIFF_SKILL], kinds[DIFF_STATE], kinds[DIFF_MECHANISM],
            kinds[COMPARE_UNCOMPARABLE]))
    print("输出：%s" % (out / "audit-independent.json"))
    return report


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
                    "对比真机战报；不可当独立模拟/胜率基准的准确率。"
                    "`--independent` 换成独立口径（从 trial_input 独立开跑，不读同步态）")
    parser.add_argument("--battles", default=str(DEFAULT_BATTLES), help="检查结果根目录")
    parser.add_argument("--inputs", default=str(DEFAULT_INPUTS),
                        help="独立模拟输入目录（按场次名对应 .json）")
    parser.add_argument("--plugins", default=str(DEFAULT_PLUGINS), help="插件目录")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录（写 audit.json / audit.md）")
    parser.add_argument("--battle", action="append", default=None, help="只审计这些场次（可重复）")
    parser.add_argument("--top", type=int, default=30, help="偏差清单条数（默认 30）")
    parser.add_argument("--verbose", action="store_true", help="打印每场进度")
    parser.add_argument("--independent", action="store_true",
                        help="独立口径：从 trial_input 独立开跑（不重放、不读同步态），"
                             "写 audit-independent.json / .md")
    parser.add_argument("--seed", type=int, default=None,
                        help="独立口径的随机种子（默认沿用输入 scene.seed）")
    parser.add_argument("--max-rounds", type=int, default=None,
                        help="独立口径的大回合上限（默认沿用输入 scene.max_rounds；"
                             "语料里多为 20，而真机有打到 50+ 大回合的场次，覆盖率会因此下降）")
    parser.add_argument("--max-events", type=int, default=None,
                        help="独立口径的引擎事件上限（默认沿用 aoqi_sim.engine.MAX_EVENTS=20000；"
                             "打满大回合的白板场次会超限抛 SimulationError，给个更大的值就能跑完）")
    parser.add_argument("--compare-condition", default=None,
                        help="条件口径的 audit.json；给了就做「技能与 count / 同步态 / 真实机制」三分类对账")
    args = parser.parse_args(argv)
    if args.independent:
        run_independent(args.battles, args.inputs, args.plugins, args.out, args.battle, args.top,
                        args.verbose, args.seed, args.compare_condition, args.max_rounds,
                        args.max_events)
        return 0
    if args.compare_condition:
        parser.error("--compare-condition 只与 --independent 一起用（条件口径自身不需要对账）")
    run(args.battles, args.inputs, args.plugins, args.out, args.battle, args.top, args.verbose)
    return 0


if __name__ == "__main__":
    sys.exit(main())
