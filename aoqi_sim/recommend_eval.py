# -*- coding: utf-8 -*-
"""Phase 1 评估底座：敌方装配缓存 + 纯内存跑批 + 多进程 Worker 池 + Wilson 排序。

口径（与 `lineup.pvp_input(...)` + `engine.Engine(...).run()` 严格一致）
------------------------------------------------------------------
`lineup.pvp_input` 每次调用都会把敌方侧重新装配一遍（实测约 0.2–0.3 s），本模块把它拆成两半：

1. `DefenderCache` 在**每个进程里只做一次**敌方侧装配：
   `lineup.lineup_from_opponent`（对手消息 → 敌方单位/技能/阵型）→ 星轮配额校验
   → `inputs._assemble`（敌方插件与处理器）→ 生效通灵技归一。
   缓存对象只读，每场由 `inputs.from_formation` 自己 `copy.deepcopy` 敌方单位，
   所以**不会**出现跨场/跨候选状态污染。
2. `build_input(cache, code, affix)` 每个候选跑一次，镜像 `lineup.pvp_input` 的其余步骤
   （我方合法性 → 场景 → 排位防御之力 → `from_formation` → 人数校验 → `fill_initial` → sources），
   产出的战斗输入与 `pvp_input` 同口径；`tests/sim/test_p1_recommend.py` 逐场对比胜负/回合/存活。

性能相关约定
------------
- 战斗输入只在内存里传递，**不写** `battle-*.json` 之类的磁盘文件；
- 每场只保留轻量统计（胜负、回合、存活、不支持机制计数、异常信息），不保存事件日志；
- Worker 池用 `spawn`（Windows 默认）：initializer 是模块级函数，参数全部可 pickle；
  资源（官方资源、插件库、场景预设、背包、敌方缓存）由**每个 Worker 自己**加载一次，
  绝不把十几 MB 的 `src` 跨进程传递。
"""
import copy
import glob
import hashlib
import json
import math
import os
import pickle
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

from aoqi_client.formation_code import decode, encode
from aoqi_client.resources import NEEDED, Downloader, fetch_all, offline_fetch

from . import lineup as lineup_mod
from .engine import Engine
from .handlers import load_handlers
from .inputs import _assemble, from_formation, hero_entry
from .lineup import (ENTRY_PREFIXES, LineupError, _apply_defense_buff, _scene_for, _summon_pairs,
                     fill_initial, lineup_from_opponent, normalize_active_psychic)
from .paiwei_buffs import defense_buff_name
from .plugins import load_dir
from .presets import load_presets
from .scheme import astrolabe_quota_from_code
from .sources import KEYS, load_sources

# ---------------------------------------------------------------- 常量

#: Wilson 95% 置信区间的 z 值（标准正态双尾 0.05，与常规统计表一致）
WILSON_Z = 1.959963984540054

#: 稳定性惩罚系数：四项都写进结果的 `stability_penalty` 分项，排名透明可查。
#:
#: Round 2（2026-11-26）量纲重标定——**所有非致命惩罚改成「以一场胜场为尺子」**：
#: 排序主键是 Wilson 下界的差，胜负每多赢一场带来的下界增量在 6 颗种子时约 0.09–0.11、
#: 在 30–96 颗时只有 0.010–0.033。旧口径把惩罚写死成「满额」（僵局满额 0.6、不支持满额 0.5），
#: 于是 6 种子里 1 场偶发僵局（0.6 × 1/6 = 0.100）会压过一场真实胜负（约 0.09），
#: 而大约束样本（30 颗）里 1 场僵局只值 0.020，量纲又变成「一场抵三场」——同一惩罚在不同
#: 样本量下含义完全不同，这才是 ranked fast 掉出排序的直接原因（见 Round 2 调研）。
#:
#: 现在的口径：非致命项 `惩罚值 = 场胜率等价量 × one_win_step(total)`，即
#: - 僵局（max_round）：**1 场**偶发僵局 = 0.8 场胜率（严格小于 1 场胜负）；
#:   一半场次打满 = 0.8 × 总场次的一半，封顶 16 场（`MAX_ROUND_CAP_WINS`）；
#: - 不支持机制（unsupported）：场均 1 条 = 0.4 场胜率（严格小于 1 场胜负），
#:   封顶 4 场（`UNSUPPORTED_CAP_WINS`，约等于场均 10 条）；
#: - 报错（error）与刷分（runaway）是硬护栏，保持旧口径的绝对满额（与样本量无关）：
#:   报错 1/20 场 = 0.2、刷分 1/2 场 = 0.75，仍然强于任何非致命项。
#:
#: `one_win_step(total)` 是「总场次 +1 但胜场不变」的 Wilson 下界损失——它随样本量单调变小，
#: 正是「不同种子数下同一惩罚的量纲」；`total <= 0` 时退回 1 颗种子的步长（0.2065），
#: 保证只有 `stability_penalty(stats)`（没有 total）的调用方也有确定的有限值。
MAX_ROUND_WINS_PER_RUN = 0.8   # 1 场打满回合 = 0.8 场胜率（严格小于 1 场胜负）
MAX_ROUND_CAP_WINS = 16.0      # 僵局惩罚封顶 16 场胜率（20 场及以上的僵局不再加倍）
UNSUPPORTED_WINS_PER_AVG = 0.4  # 场均每 1 条不支持机制 = 0.4 场胜率（严格小于 1 场胜负）
UNSUPPORTED_CAP_WINS = 4.0     # 不支持机制惩罚封顶 4 场胜率（场均 10 条以上不再加倍）

#: REC-3-2（2026-12-05）：速度/先手临界风险。
#:
#: 为什么要有这一项：今天 7 场实战里我方与敌方全队速度只差 +11～+165，`bi_44822651087` 掉一只
#: 单位就从 +46 变成 −1421、先手当场翻转；而旧的 `rank_score` 只有 Wilson 下界减四项稳定性
#: 惩罚，`first_side_rate` 只是第 5 级 tie-break——**胜率接近时先手余量不足的阵容不会掉分**。
#:
#: 量纲：与其它非致命项一样「以一场胜率为尺子」，但它是**战术微调**而非缺陷，所以上限压得
#: 很小：`SPEED_BORDERLINE_MAX / one_win_step(30)` ≈ 0.27 场胜负（6 颗种子下约 0.15 场）。
#: 线性衰减：margin = 0 时满额、margin ≥ SPEED_SAFE_MARGIN 时归零，负 margin（已经后手）
#: 不再额外扣（那种情况 Wilson 会自己反映出来，重复惩罚会压死候选）。
SPEED_SAFE_MARGIN = 80.0        # 全队速度差 ≥ 80 视为先手安全（与报告口径一致）
SPEED_BORDERLINE_MAX = 0.04     # borderline 区间（0 ≤ margin < 80）的惩罚上限
SPEED_RISK_SAFE = "safe"
SPEED_RISK_BORDERLINE = "borderline"
SPEED_RISK_BEHIND = "behind"

#: 报错与刷分是「硬护栏」，保持旧口径（与样本量无关的绝对满额），不改动：
#: 报错每 1% 场次 = 0.04、刷分每 1% 场次 = 0.015，且都只在真的出现时才非零。
ERROR_PENALTY = 4.0            # 单场报错比例（errors / total）：强惩罚
RUNAWAY_PENALTY = 1.5          # 刷分比例满额（与历史读数逐位一致）

#: **防团灭尾风险**（wipe_risk，2026-12-09）：把「模拟自己演出来过的被团灭局」计入惩罚。
#:
#: 依据（2026-12-09 真实战报诊断）：`bi_44885164545`（雨谙）与 `bi_44902333528`（星舞月影）
#: 两场实战败局的主候选都是「模拟胜率 96.7%、`worst_alive == 0`」——模拟器自己都跑出过被
#: 团灭的一局，排序却把它当第 1/第 5 名。反向对照 `bi_44884877335` / `bi_44885229436`
#: 两场胜局的主候选 `worst_alive == 6`，判对。这是本次诊断里信噪比最高的一条。
#:
#: 口径：
#: - `wipe_hits` = 非报错场次里「`alive == 0` 且 `winner != 0`（我方判负）」的场次数；
#: - 每 1 次团灭 = `WIPE_WINS_PER_HIT` 场胜率，封顶 `WIPE_CAP_WINS` 场；
#: - **没有任何一场带 `alive` 证据时严格为 0**（不拿「缺数据」冒充「不会团灭」，也不反向误罚）；
#: - 全胜局（`wipe_hits == 0`）严格为 0，缺 `alive` 的桩数据零扰动。
#:
#: 为什么是 0.5 场/次：它必须**小于一场真实胜负**（否则会压过胜率主信号），又要足以让
#: 「96.7% + 团灭过」排到「96.7% + 没团灭」之后。30 颗种子下一次团灭约合 0.9 个 Wilson
#: 百分点的量级，正好落在「胜率接近时才翻转排序」的区间。
WIPE_WINS_PER_HIT = 0.5        # 每 1 次模拟团灭 = 0.5 场胜率
WIPE_CAP_WINS = 2.0            # 团灭惩罚封顶 2 场胜率（4 次以上不再加倍）

#: **破阵进度塑造分**（anti-draw，2026-12-08）：给「打满 20 回合平局」的 0 胜高原注入方向。
#:
#: 痛点：主流守阵普遍偏肉/高盾，拿守阵微调出来的攻阵极易陷入「盾打盾 -> 打满回合平局
#: （攻方判负）」，此时全部候选 win_rate=0、wilson_lower=0，进化算法完全没有梯度信号，
#: 只能靠 signature 字典序乱排。
#:
#: 口径（**只看已有的终局快照，零额外仿真开销**）：
#: - `enemy_kill_rate` = 敌方阵亡单位数 / 敌方总单位数（[0,1]，攻方胜时 1.0）；
#: - `enemy_hp_dealt_rate` = 敌方已损失血量 / 敌方初始总血量上限（[0,1]，攻方胜时 1.0）；
#: - `progress_score = 0.6 * enemy_kill_rate + 0.4 * enemy_hp_dealt_rate`（缺失时 None）。
#:
#: 塑造分**只是微小平滑梯度**，永远撼动不了胜负主信号：
#: `shaping_bonus = min(PROGRESS_SHAPING_CAP, PROGRESS_SHAPING_RATIO * one_win_step) *
#: (1 - win_rate) * progress_score`，恒 `< 0.5 * one_win_step`（见 `progress_shaping_bonus`），
#: 且 `win_rate == 1.0` 时严格为 0。
PROGRESS_KILL_WEIGHT = 0.6     # 击杀权重（破阵进度里「打死几只」比「掉多少血」更硬）
PROGRESS_HP_WEIGHT = 0.4       # 掉血权重
PROGRESS_SHAPING_CAP = 0.04    # 塑造分绝对上限（约 0.4 场胜负/30 颗种子量级）
PROGRESS_SHAPING_RATIO = 0.4   # 塑造分相对 one_win_step 的比例（严格 < 0.5）

#: 兼容旧名（Phase 2 常量）：新口径下 max_round / unsupported 的上限改由
#: 「场胜率等价量 × one_win_step」决定，这两个旧满额值不再参与计算，只保留常量名给
#: 外部脚本与文档引用（不要拿它们做判断）。
UNSUPPORTED_REF = 6.0          # 旧口径：场均不重复条数达到该值即按满额计
UNSUPPORTED_PENALTY = 0.5      # 旧口径满额（仅兼容，不参与计算）
MAX_ROUND_PENALTY = 0.6        # 旧口径满额（仅兼容，不参与计算）

#: 「机制叠加刷分（reward hacking）」诊断阈值，**按真机标定**。
#:
#: 2026-11-25 用 tmp/zhanyi 的 95 场真实战报重放（fixed 口径、8526 个出手样本）统计：
#: 「单个完整回合内同一只精灵的最多出手数」实测上界是 **5**（10 场），从未出现 6 次及以上
#: （分布 1×46、2×23、3×14、4×2、5×10）。另统计「单方单个大回合的完整回合数」实测最高 15
#: （new-10-13-jlsy-1，6986 的[战神不息]），所以回合数本身在真机里可以很大，**不单独判红**，只作佐证输出。
#:
#: 背景：推荐器曾用「本体 6984+6645+6631+6988+7094+7213+7217」打守阵「虎民」时给出假 100% 胜率，
#: 日志里单只 6655 次元在**一个完整回合内出手 9 次**——远超真机 5 次的上界。
#: 阈值取「严格大于真机上界」，既有真机依据，也不会误伤 5 次以内的正常连携/连续出手。
RUNAWAY_ACTIONS_PER_TURN = 5
DEFAULT_SCENE = "排位赛"
#: 本仓库的默认路径（`program_dir` 缺省时按本文件位置推仓库根）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- Wilson 区间

def wilson_interval(wins, total, z=WILSON_Z):
    """精确 Wilson 得分区间（score interval），返回 (lower, upper)。

    `total <= 0` 时返回 (0.0, 0.0)（没有样本就没有区间，不抛异常）。
    `wins` 会被夹到 [0, total]（防御性：调用方传错也不产生负数下界）。
    """
    total = int(total or 0)
    if total <= 0:
        return 0.0, 0.0
    wins = min(max(int(wins or 0), 0), total)
    z2 = float(z) * float(z)
    # 边界解析解：0/N 的下界与 N/N 的上界都正好是 0 / 1（不做浮点减法，避免 5.5e-17 这类噪声）
    if wins == 0:
        return 0.0, z2 / (total + z2)
    if wins == total:
        return 1.0 - z2 / (total + z2), 1.0
    p = float(wins) / float(total)
    denom = 1.0 + z2 / total
    centre = (p + z2 / (2.0 * total)) / denom
    margin = float(z) * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total) / denom
    lower = max(0.0, centre - margin)
    upper = min(1.0, centre + margin)
    return lower, upper


def _mean(values):
    values = [v for v in values if isinstance(v, (int, float))]
    return (sum(values) / float(len(values))) if values else None


# ---------------------------------------------------------------- 破阵进度（anti-draw 梯度）

def enemy_progress_of(final, units, winner=None):
    """终局快照 -> `(enemy_kill_rate, enemy_hp_dealt_rate)`（拿不到时对应项为 None）。

    只读**已有的** `Engine.run()['final']`，不做任何额外仿真，所以是零开销字段：

    - `enemy_kill_rate` = 敌方阵亡单位数 / 敌方单位总数（按终局快照里的 team 归属统计；
      不可受击伴生（异灵/神使，`_non_living_kinds`）**不进分母**——它们打不死，
      进分母只会把破阵进度系统性拉低，与引擎 `_check_end` 的存活口径对齐）
    - `enemy_hp_dealt_rate` = 敌方已损失血量 / 敌方初始总血量上限。初始上限优先读输入单位
      的 `initial.max_hp`，缺失时退回终局快照的 `max_hp`（引擎的 `max_hp` 会随「生命上限
      提升」变化，此时用输入端的静态上限才是「初始总血量」的真口径）。

    **攻方胜时两项都直接给 1.0**（敌方被打光，口径不需要再从快照反推）。
    快照缺失（单测桩数据 / 引擎没有 units）时返回 `(None, None)`，绝不拿 0 冒充。
    """
    # 攻方胜：敌方必然被打光，进度直接满分（不依赖快照是否完整）
    if winner == 0:
        return 1.0, 1.0
    if not isinstance(final, dict) or not final:
        return None, None
    non_living = _non_living_kinds()
    # 敌方阵营号：输入单位里 team != 0 的那一边（默认 1）。
    enemy_team = 1
    totals = {}
    for unit in units or ():
        if not isinstance(unit, dict):
            continue
        uid = unit.get("uid")
        if uid is None:
            continue
        team = _as_int(unit.get("team"))
        if team is not None and team != 0:
            enemy_team = int(team)
        totals[str(uid)] = unit
    total = 0
    killed = 0
    max_hp_sum = 0.0
    lost_sum = 0.0
    hp_seen = 0
    for uid, snapshot in final.items():
        if not isinstance(snapshot, dict):
            continue
        source = totals.get(str(uid)) or {}
        team = _as_int(source.get("team"))
        if team is None:
            # 终局快照里的 uid 形如 "1:7532"；没有输入单位可比对时按前缀判阵营。
            team = _team_of_uid(uid)
        if team is None or int(team) == 0:
            continue
        if int(team) != int(enemy_team):
            continue
        # 不可受击伴生（异灵/神使）不进统计：source 缺失时按 uid 的 `#异灵` 后缀兜底识别。
        if _is_non_living_unit(source, uid, non_living):
            continue
        total += 1
        if not snapshot.get("alive"):
            killed += 1
        # 初始总血量上限：输入端的 initial.max_hp 优先（静态、不受战中提升影响）
        initial = source.get("initial") if isinstance(source.get("initial"), dict) else {}
        base = _as_count(initial.get("max_hp")) if initial else 0.0
        if base <= 0:
            base = _as_count(snapshot.get("max_hp"))
        hp = snapshot.get("hp")
        if base > 0 and isinstance(hp, (int, float)) and not isinstance(hp, bool):
            max_hp_sum += float(base)
            lost_sum += max(0.0, float(base) - float(hp))
            hp_seen += 1
    if total <= 0:
        return None, None
    kill_rate = min(1.0, max(0.0, float(killed) / float(total)))
    if hp_seen <= 0 or max_hp_sum <= 0:
        return round(kill_rate, 9), None
    hp_rate = min(1.0, max(0.0, lost_sum / max_hp_sum))
    return round(kill_rate, 9), round(hp_rate, 9)


def _non_living_kinds(inp=None):
    """不可受击伴生类型（异灵/神使）名单，默认时代口径 `('异灵', '神使')`。

    与引擎胜负判定同源：`engine.Engine._check_end` 用的就是 `self.era.non_living_kinds`
    （`era.EraPack` 默认 `("异灵", "神使")`，灵初/新世代时代包同值）。`inp` 给了战斗输入
    时按输入顶层 `era` 解析时代包（与引擎 `Engine.__init__` 同口径：缺省 `lingchu`），
    解析失败退回默认名单，绝不抛异常拖垮跑批。
    """
    era_id = None
    if isinstance(inp, dict):
        era_id = inp.get("era")
    try:
        from .era import default_era_id, get_era

        pack = get_era(era_id or default_era_id())
        kinds = tuple(pack.non_living_kinds or ())
    except Exception:                                      # noqa: BLE001 - 名单解析失败退回默认口径
        kinds = ("异灵", "神使")
    return kinds if kinds else ("异灵", "神使")


def _is_non_living_unit(unit, uid=None, non_living=()):
    """该单位是不是不可计存活/进度的伴生（异灵/神使）。

    主判据：输入单位的 `relation.kind` 命中 `non_living`（与引擎 `_check_end` 的
    `u.spec.get("relation")` 同一字段）。`unit` 缺失时退回 uid 形态：形如
    `1:200#异灵` 的伴生条目（引擎给异灵伴生用的 uid 后缀），只认 `#异灵` 后缀，
    其它形态（如 `#神使` 并不存在）不猜。
    """
    if isinstance(unit, dict):
        relation = unit.get("relation")
        if isinstance(relation, dict) and relation.get("kind") in (non_living or ()):
            return True
    return str(uid or "").rstrip().endswith("#异灵")


def _team_of_uid(uid):
    """`"1:7532"` / `"1:200#异灵"` -> 阵营号（解析不出时 None）。"""
    text = str(uid or "")
    head = text.split(":", 1)[0].strip()
    if head.lstrip("-").isdigit():
        return int(head)
    return None


def progress_score_of(kill_rate, hp_rate):
    """`0.6 * 击杀率 + 0.4 * 掉血率`；两项都缺时返回 None。

    单项缺失时按另一项归一（不拿 0 冒充「一点没打到」）：只有击杀信息就用击杀率，
    只有血量信息就用掉血率。
    """
    kill = (kill_rate if isinstance(kill_rate, (int, float))
            and not isinstance(kill_rate, bool) else None)
    hp = (hp_rate if isinstance(hp_rate, (int, float))
          and not isinstance(hp_rate, bool) else None)
    if kill is None and hp is None:
        return None
    if kill is None:
        return round(min(1.0, max(0.0, float(hp))), 9)
    if hp is None:
        return round(min(1.0, max(0.0, float(kill))), 9)
    value = (PROGRESS_KILL_WEIGHT * float(kill) + PROGRESS_HP_WEIGHT * float(hp))
    return round(min(1.0, max(0.0, value)), 9)


def progress_shaping_bonus(win_rate, progress_score, total=0):
    """破阵进度塑造分（**严格** `< 0.5 * one_win_step`，`win_rate == 1.0` 时为 0）。

    口径：`min(PROGRESS_SHAPING_CAP, PROGRESS_SHAPING_RATIO * one_win_step(total)) *
    (1 - win_rate) * progress_score`。三条不变量（都有单测锁）：

    1. **任何有 1 胜的阵永远严格优于 0 胜阵**：bonus 上限 < 0.5 * one_win_step，而
       「多 1 胜」在同样样本量下带来的 Wilson 下界增量恰好是 one_win_step；
    2. `win_rate == 1.0`（或 progress_score 缺失）时恒 0——饱和局不加分，排序口径不变；
    3. 只在「全 0 胜平局高原」里提供方向：击杀 5 只打残 85% 血拖平的阵，明明白白排在
       「0 击杀刮痧拖平」前面。
    """
    rate = (win_rate if isinstance(win_rate, (int, float))
            and not isinstance(win_rate, bool) else 0.0)
    score = (progress_score if isinstance(progress_score, (int, float))
             and not isinstance(progress_score, bool) else None)
    if score is None or score <= 0.0:
        return 0.0
    rate = min(1.0, max(0.0, float(rate)))
    if rate >= 1.0:
        return 0.0
    step = one_win_step(total)
    cap = min(float(PROGRESS_SHAPING_CAP), float(PROGRESS_SHAPING_RATIO) * float(step))
    # 再夹一次「严格小于半个胜场」：one_win_step 极小时 CAP 会接管，这里保证硬不变量
    cap = min(cap, 0.49 * float(step)) if step > 0 else 0.0
    return round(max(0.0, cap * (1.0 - rate) * min(1.0, float(score))), 9)


# ---------------------------------------------------------------- 统计与排序

def aggregate_runs(runs, speed_margin=None):
    """逐场轻量结果 → 一份统计（胜率、Wilson、回合、存活、不支持、异常）。

    `win_rate` 的分母是**全部场次** `total`（含报错场次），与 `wilson_interval(wins, total)`
    同口径；报错场次另由 `errors` 与稳定性惩罚体现，不会被当成胜利。

    REC-3-2（2026-12-05）：`speed_margin` 是**候选级**的全队速度差（我方 − 敌方，开战口径，
    默认取 `lineup.team_speed_detail` 的 total）。逐场结果里也带同名键（`run_seeds` 写入，
    正常情况下每场都一样）；逐场值优先，全部缺失时退回这里传进来的候选级数值。
    传 None 且逐场也没有时，`speed_margin` 恒 None、速度惩罚恒 0——**默认零行为变化**。
    """
    runs = list(runs or ())
    post_speed_margin = speed_margin
    total = len(runs)
    ok = [row for row in runs if not row.get("error")]
    errors = total - len(ok)
    wins = sum(1 for row in ok if row.get("winner") == 0)
    losses = sum(1 for row in ok if row.get("winner") == 1)
    win_rate = (float(wins) / total) if total else 0.0
    lower, upper = wilson_interval(wins, total)
    max_round_hits = sum(1 for row in ok if row.get("max_round_hit"))
    # 机制叠加刷分（reward hacking）：单完整回合内同一只精灵出手数越过真机上界的场次
    runaway_runs = sum(1 for row in ok if row.get("runaway"))
    unsupported_unique = sum(int(row.get("unsupported_unique") or 0) for row in ok)
    stats = {
        "total": total, "valid": len(ok), "errors": errors,
        "wins": wins, "losses": losses, "win_rate": win_rate,
        "wilson_lower": lower, "wilson_upper": upper,
        "avg_rounds": _mean([row.get("rounds") for row in ok]),
        "max_round_hits": max_round_hits,
        "max_round_rate": (float(max_round_hits) / len(ok)) if ok else 0.0,
        "avg_alive": _mean([row.get("alive") for row in ok]),
        "unsupported_total": sum(int(row.get("unsupported") or 0) for row in ok),
        "unsupported_unique": unsupported_unique,
        "unsupported_avg": (float(unsupported_unique) / len(ok)) if ok else 0.0,
        "error_notes": [row["error"] for row in runs if row.get("error")][:5],
        "unsupported_samples": _unsupported_samples(ok),
        "seeds": [row.get("seed") for row in runs],
        # 刷分诊断（2026-11-25）：阈值见 RUNAWAY_ACTIONS_PER_TURN 的真机标定说明
        "runaway_runs": runaway_runs,
        "runaway_rate": (float(runaway_runs) / len(ok)) if ok else 0.0,
        "max_actions_per_turn": max((int(row.get("max_actions_per_turn") or 0) for row in ok), default=0),
        "max_turns_per_round": max((int(row.get("max_turns_per_round") or 0) for row in ok), default=0),
        "max_psychic_per_round": max((int(row.get("max_psychic_per_round") or 0) for row in ok), default=0),
    }
    # 单回合出手余量（Phase 2 修复 2，2026-12-09）：把「离刷分阈值还差几次出手」写成显式字段，
    # 让报告/经验池直接看得到余量，而不用反推 `RUNAWAY_ACTIONS_PER_TURN - max_actions_per_turn`。
    # 阈值本身**不改**（RUNAWAY_ACTIONS_PER_TURN = 5，保护 ML 清洗管线）。
    stats["runaway_headroom"] = int(RUNAWAY_ACTIONS_PER_TURN - stats["max_actions_per_turn"])
    # 2026-12-03（B-3）：四项鲁棒性指标，全部从**已有**场次结果直接算，不额外跑模拟。
    # - worst_alive：非报错场次里的最低我方存活数（防团灭下限；越大越稳）
    # - worst_rounds：非报错场次里的最大回合数（最差拖局风险；越小越干脆）
    # - first_side_rate：我方拿到首大回合先手的比例（拿不到信息时 None）
    # - win_rate_std：样本胜率的抽样标准差 sqrt(p(1-p)/n)，供报告展示稳定性
    alive_values = [row.get("alive") for row in ok if isinstance(row.get("alive"), (int, float))]
    round_values = [row.get("rounds") for row in ok if isinstance(row.get("rounds"), (int, float))]
    # 注意：不能用 `flag in (0, True)` 判「我方先手」——Python 里 `1 == True`，会把
    # first_side=1（敌方先手）也算成我方先手。这里显式区分 bool 与 int。
    first_flags = [row.get("first_side") for row in ok
                   if isinstance(row.get("first_side"), (int, bool))
                   and not isinstance(row.get("first_side"), float)]
    own_first = [flag for flag in first_flags
                 if flag is True or (isinstance(flag, int) and not isinstance(flag, bool)
                                     and flag == 0)]
    # REC-3-2（2026-12-05）：全队速度差（我方 − 敌方，开战口径）与先手风险标签。
    # 全部来自 run_seeds 写进逐场结果的 speed_margin；拿不到（老结果/缺面板）时恒 None，
    # 此时 stability_penalty 的速度项为 0（不凭空扣分）。
    margin_values = [row.get("speed_margin") for row in ok
                     if isinstance(row.get("speed_margin"), (int, float))
                     and not isinstance(row.get("speed_margin"), bool)]
    if margin_values:
        stats["speed_margin"] = float(sum(margin_values)) / float(len(margin_values))
        stats["speed_margin_matched"] = len(margin_values)
    else:
        stats["speed_margin"] = post_speed_margin
        stats["speed_margin_matched"] = 0
    stats["speed_risk"] = speed_risk_of(stats.get("speed_margin"))
    stats["worst_alive"] = min(alive_values) if alive_values else None
    stats["worst_rounds"] = max(round_values) if round_values else None
    # 防团灭尾风险（2026-12-09）：非报错场次里「我方全灭且判负」的场次数。
    # 口径严格区分「缺证据」与「没团灭」：没有任何一场带 `alive` 时
    # `wipe_hits = 0` 且 `wipe_rate = None`（绝不用 0 冒充「确认没团灭」），
    # 分母是**有 alive 样本的场次数**而不是总场次（报错场次没有终局快照）。
    wipe_hits = sum(1 for row in ok
                    if isinstance(row.get("alive"), (int, float))
                    and not isinstance(row.get("alive"), bool)
                    and row.get("alive") == 0
                    and row.get("winner") is not None
                    and row.get("winner") != 0)
    stats["wipe_hits"] = int(wipe_hits)
    stats["wipe_rate"] = (float(wipe_hits) / float(len(alive_values))) if alive_values else None
    stats["first_side_rate"] = (float(len(own_first)) / len(first_flags)) if first_flags else None
    rate = float(win_rate) if total else 0.0
    stats["win_rate_std"] = math.sqrt(rate * (1.0 - rate) / total) if total > 1 else 0.0
    # 破阵进度（anti-draw，2026-12-08）：只从逐场结果里已有的 `enemy_kill_rate` /
    # `enemy_hp_dealt_rate` 求均值，**不额外跑任何仿真**。三项都可能是 None（缺终局快照），
    # 此时 `progress_score` 恒 None，绝不拿 0 冒充「一点没打到」。
    kill_values = [row.get("enemy_kill_rate") for row in ok
                   if isinstance(row.get("enemy_kill_rate"), (int, float))
                   and not isinstance(row.get("enemy_kill_rate"), bool)]
    hp_values = [row.get("enemy_hp_dealt_rate") for row in ok
                 if isinstance(row.get("enemy_hp_dealt_rate"), (int, float))
                 and not isinstance(row.get("enemy_hp_dealt_rate"), bool)]
    stats["avg_enemy_kill_rate"] = _mean(kill_values)
    stats["avg_enemy_hp_dealt_rate"] = _mean(hp_values)
    stats["progress_score"] = progress_score_of(stats["avg_enemy_kill_rate"],
                                               stats["avg_enemy_hp_dealt_rate"])
    stats["progress_matched"] = len(kill_values) + len(hp_values)
    # 破阵进度塑造分：严格 < 0.5 * one_win_step，且 win_rate == 1.0 时恒 0。
    # 它**不计入 rank_score**（等式 `rank_score = wilson_lower - stability_penalty.total`
    # 保持不变），只作为进化目标里的微小平滑梯度与排序的安全 tie-breaker。
    stats["shaping_bonus"] = progress_shaping_bonus(win_rate, stats["progress_score"], total)
    stats["stability_penalty"] = stability_penalty(stats)
    stats["rank_score"] = rank_score(stats)
    return stats


def _unsupported_samples(ok):
    out = []
    for row in ok:
        for text in row.get("unsupported_samples") or ():
            if text not in out:
                out.append(text)
            if len(out) >= 5:
                return out
    return out


def one_win_step(total):
    """「总场次 +1 但胜场不变」时 Wilson 下界的损失——一次**胜负**在本样本量下的量纲。

    Round 2（2026-11-26）新增：所有非致命惩罚都改成以它为尺子，避免「6 颗种子下 1 场僵局
    压过一场真实胜负、30 颗种子下同一条惩罚又变成三场」这种随样本量漂移的量纲。

    - total <= 0 退回 1 颗种子的步长（0.206549），没有场次信息时也有确定值；
    - total == 1 只有 0/1 两个胜场（步长一样），按 1 颗种子算；
    - 其余按「中间胜场数」取 (w, total) 与 (w-1, total) 的 Wilson 下界差，w = total // 2。
    """
    total = int(total or 0)
    if total <= 1:
        return wilson_interval(1, 1)[0] - wilson_interval(0, 1)[0]
    wins = total // 2
    return (wilson_interval(wins, total)[0]
            - wilson_interval(max(0, wins - 1), total)[0])


def _as_count(value, fallback=0.0):
    """宽松转非负浮点（None/非数字退回 fallback）；惩罚分项都用它兜底，不抛异常。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return float(fallback)
    return max(0.0, float(value))


def speed_risk_of(margin):
    """全队速度差 → `"behind"` / `"borderline"` / `"safe"`（`None` 表示拿不到速度）。

    口径（REC-3-2）：`margin < 0` 后手；`0 ≤ margin < SPEED_SAFE_MARGIN` 临界；其余安全。
    margin 不是有限数值时返回 None——**绝不拿 0 冒充**（缺面板速度时不能凭空扣分）。
    """
    if isinstance(margin, bool) or not isinstance(margin, (int, float)):
        return None
    try:
        value = float(margin)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if value < 0:
        return SPEED_RISK_BEHIND
    if value < SPEED_SAFE_MARGIN:
        return SPEED_RISK_BORDERLINE
    return SPEED_RISK_SAFE


def speed_borderline_penalty(margin):
    """临界先手的风险折减（0 ~ SPEED_BORDERLINE_MAX，margin = 0 满额、线性衰减到 80 归零）。

    只在 `borderline` 区间非零：已经后手（behind）时返回 0（不重复惩罚），安全时也是 0。
    返回值是**绝对分**（0 ~ 0.04），直接计入 `stability_penalty["speed_borderline"]` 与 `total`；
    报告里另除以 `one_win_step(total)` 给出对应的等价场胜率。
    """
    if speed_risk_of(margin) != SPEED_RISK_BORDERLINE:
        return 0.0
    value = float(margin)
    return SPEED_BORDERLINE_MAX * (1.0 - value / SPEED_SAFE_MARGIN)


def stability_penalty(stats):
    """四项稳定性惩罚（分项透明）：报错比例、场均不支持机制、打满回合比例、机制叠加刷分比例。

    Round 2（2026-11-26）量纲重标定：四个分项的原值（error_rate / unsupported_rate /
    max_round_rate / runaway_rate）口径不变，但**系数改成以「一场胜率的 Wilson 增量」为尺子**
    （见文件头常量说明与 one_win_step）：

    - 报错：ERROR_PENALTY × error_rate（旧口径的绝对满额，1/20 场 = 0.2，硬护栏）；
    - 不支持机制：UNSUPPORTED_WINS_PER_AVG × unsupported_avg × one_win_step，场均 1 条
      = 0.4 场胜率（封顶 4 场）；旧口径「满额 0.5、6 条即满」会把 1 条就罚成 1.2 场胜负，
      在 E1 去重后（实测均条 ~0.6 且多为非致命项）明显过度压制胜率主信号；
    - 打满回合：MAX_ROUND_WINS_PER_RUN × max_round_hits × one_win_step，**1 场僵局
      = 0.8 场胜率**（封顶 16 场）；旧口径 6 种子里 1/6 场就是 0.100，直接压过一场真实胜负；
    - runaway：RUNAWAY_PENALTY × runaway_rate（旧口径的绝对满额，1/2 场 = 0.75 硬护栏），
      只在真的出现越界场次时非零，历史读数（0 触发）逐位不变。

    返回值保留原有键（四个 *_rate 与四个分项名、total），另加：
    - wins_equivalent：各分项折算成「几场胜率」（便于报告与单测直接读，不必反推公式）；
    - total_wins_equivalent：四项合计的场胜率；
    - one_win_step：本样本量下单场胜负的量纲（total <= 0 时是 1 颗种子的步长）。
    """
    total = int(stats.get("total") or 0)
    error_rate = (float(stats.get("errors") or 0) / total) if total else 0.0
    error_rate = min(1.0, max(0.0, error_rate))
    unsupported_avg = _as_count(stats.get("unsupported_avg"))
    unsupported = min(1.0, unsupported_avg / UNSUPPORTED_REF)
    max_round = min(1.0, _as_count(stats.get("max_round_rate")))
    max_round_hits = stats.get("max_round_hits")
    if isinstance(max_round_hits, bool) or not isinstance(max_round_hits, (int, float)):
        # 没有场次计数时按比例 × 总场次近似（旧口径只有比例，行为等价于按比例缩放）
        max_round_hits = max_round * total
    max_round_hits = max(0.0, float(max_round_hits))
    runaway = min(1.0, _as_count(stats.get("runaway_rate")))
    step = one_win_step(total)
    # 防团灭尾风险（2026-12-09）：wipe_hits 优先；只有比例时按「比例 × 总场次」推算；
    # 两者都拿不到（老结果 / 桩数据缺 alive 字段）时严格为 0——**不猜**。
    wipe_hits_value = stats.get("wipe_hits")
    wipe_rate_value = stats.get("wipe_rate")
    if isinstance(wipe_hits_value, (int, float)) and not isinstance(wipe_hits_value, bool):
        wipe_hits = max(0.0, float(wipe_hits_value))
    elif isinstance(wipe_rate_value, (int, float)) and not isinstance(wipe_rate_value, bool):
        wipe_hits = max(0.0, float(wipe_rate_value) * float(total))
    else:
        wipe_hits = 0.0
    # REC-3-2：速度临界风险（`speed_risk == "borderline"` 时非零，其余恒 0）。
    # 这是**新增的显式分项**：`stability_penalty["speed_borderline"]` 直接进 total，
    # `rank_score == wilson_lower − stability_penalty.total` 的等式因此天然保持成立。
    speed_margin = stats.get("speed_margin")
    speed_borderline = speed_borderline_penalty(speed_margin)
    # 防团灭尾风险（2026-12-09）：**必须真的抓到过团灭局**才计分。
    # `worst_alive is None` 且 `wipe_hits == 0` = 没有任何终局存活证据，严格 0（不猜）。
    worst_alive = stats.get("worst_alive")
    has_alive_evidence = (worst_alive is not None) or (wipe_hits > 0)
    wipe_risk_wins = (min(WIPE_CAP_WINS, WIPE_WINS_PER_HIT * wipe_hits)
                      if (wipe_hits > 0 and has_alive_evidence) else 0.0)
    wins_equivalent = {
        "unsupported": min(UNSUPPORTED_CAP_WINS, UNSUPPORTED_WINS_PER_AVG * unsupported_avg),
        "max_round": min(MAX_ROUND_CAP_WINS, MAX_ROUND_WINS_PER_RUN * max_round_hits),
        # 只用于报告换算：这一项对应的「等价场胜率」（penalty / step），不参与计算
        "speed_borderline": (speed_borderline / step) if step else 0.0,
        # 防团灭尾风险（等价场胜率）：0.5 场/次，封顶 2 场
        "wipe_risk": wipe_risk_wins,
    }
    parts = {
        "error_rate": error_rate,
        "unsupported_rate": unsupported,
        "max_round_rate": max_round,
        "runaway_rate": runaway,
        "one_win_step": step,
        "wins_equivalent": wins_equivalent,
        "total_wins_equivalent": sum(wins_equivalent.values()),
        # 硬护栏保持旧口径（绝对满额、与样本量无关）
        "error": ERROR_PENALTY * error_rate,
        "runaway": RUNAWAY_PENALTY * runaway,
        # 非致命项按「场胜率等价量 × 单场量纲」折算
        "unsupported": wins_equivalent["unsupported"] * step,
        "max_round": wins_equivalent["max_round"] * step,
        # REC-3-2：速度临界风险的显式分项（borderline 之外恒 0.0）。
        # 量纲说明：这一项是**绝对**分（0 ~ SPEED_BORDERLINE_MAX = 0.04），不随样本量缩放——
        # 它表达的是「先手余量不足」这一战术事实，与种子数无关；0.04 的绝对值在 8 颗种子时
        # 约合 0.47 场胜负、30 颗时约合 1.4 场，属于「胜率接近时才会改变排序」的轻度调整。
        "speed_borderline": speed_borderline,
        # 防团灭尾风险（2026-12-09）：**显式分项**，同样计入 total，
        # 因此 `rank_score == wilson_lower - stability_penalty.total` 的等式不变。
        # 量纲：`WIPE_WINS_PER_HIT × 团灭场次数 × one_win_step`（封顶 2 场胜率）。
        "wipe_risk": wipe_risk_wins * step,
        "wipe_hits": wipe_hits,
        "wipe_rate": (stats.get("wipe_rate")
                      if isinstance(stats.get("wipe_rate"), (int, float))
                      and not isinstance(stats.get("wipe_rate"), bool) else None),
        "speed_risk": speed_risk_of(speed_margin),
        "speed_margin": (float(speed_margin)
                         if isinstance(speed_margin, (int, float))
                         and not isinstance(speed_margin, bool) else None),
    }
    parts["total"] = (parts["error"] + parts["unsupported"] + parts["max_round"]
                      + parts["runaway"] + parts["speed_borderline"]
                      + parts["wipe_risk"])
    return parts


def rank_score(stats):
    """排序主键：Wilson 下界 − 稳定性惩罚。"""
    penalty = stats.get("stability_penalty") or stability_penalty(stats)
    return float(stats.get("wilson_lower") or 0.0) - float(penalty.get("total") or 0.0)


def _round(value, digits=9):
    return round(float(value), digits) if isinstance(value, (int, float)) else None


def sort_key(row, coarse_stage=False):
    """最终排序键（确定性）。

    主键 rank_score；次级依次 wilson_lower、win_rate、**first_side_rate（优先稳拿先手）**、
    **worst_alive（优先防团灭下限）**、-avg_rounds（回合越少越好）、avg_alive（存活越多越好）。
    全部取整到 9 位小数，避免浮点尾位让 workers=1 / >1 出现顺序抖动。
    没有有效场次的候选一律排最后。

    2026-12-03（B-3）：新增 first_side_rate / worst_alive 两级，位置在 win_rate 之后、
    回合/存活均值与 elite/signature 之前——专治「Top 候选同为 100% 胜率、Wilson 下界完全
    相同时只能靠 signature 字符串字典序排」的盲区。两项都拿不到时退化到原来的顺序。

    Phase 2（P0-1）：`coarse_stage=True` 时在 rank_score / wilson_lower **并列**的那一层优先用
    `wilson_upper`（降序）——粗筛只有 3 颗种子，wilson_lower 只有 4 个离散值，同等下界里「上界更高」
    的那套样本更少被 3 场运气撑起来，保留它比按回合数排序更稳。默认 False，精评与最终排序口径零变化。

    反平局（2026-12-08）：`progress_score` 作为**最末级的实质 tie-breaker**（speed_margin 之后、
    elite/signature 之前）参与 0 胜平局之间的排序。它**不进入 `rank_score`**
    （wilson_lower 减去 stability_penalty.total 的等式保持不变），也不会让任何 0 胜候选压过
    有真实胜场的候选（win_rate 大于 0 时该键恒 0，而前面的 win_rate 一级已经分出先后）。
    """
    stats = row.get("stats") or {}
    if not stats.get("valid"):
        # 列数与有效行保持一致（首元素 1 > 0 已决定排序，这里只是保持元组同构）
        return (1, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0.0, 0.0, 0.0, 0,
                str(row.get("signature") or ""))
    avg_rounds = stats.get("avg_rounds")
    avg_alive = stats.get("avg_alive")
    win_rate = float(stats.get("win_rate") or 0.0)
    # 有胜场时：赢越快（回合越少）越好；全败（win_rate==0）时：撑得越久（回合越多）越好，
    # 避免 1 回合被秒的残编阵反而靠更短 avg_rounds 排到满编阵前面。
    if avg_rounds is None:
        rounds_key = 1e9
    elif win_rate > 0.0:
        rounds_key = _round(avg_rounds, 6)
    else:
        rounds_key = -_round(avg_rounds, 6)
    # Phase 2 精英保留（Elitism）：上面的主/次键完全相等时，**纯模板/守阵迁移**的行排在搜索变异之前。
    # 只影响「同分」这一层，不会让搜索方案在任何可度量指标上占优的情况下被压下去。
    elite = 1 if row.get("source") == "search" else 0
    # 粗筛专用：rank_score / wilson_lower 并列时优先高上界；非粗筛期恒为 0.0，不影响任何排序
    coarse_tie = (-round(float(stats.get("wilson_upper") or 0.0), 9)) if coarse_stage else 0.0
    # 2026-12-03（B-3）：胜率持平时（尤其 Top 候选同为 100% 且 Wilson 下界完全相等）改用
    # **先手稳定性 / 防团灭下限** 分先后，彻底消除「同 100% 靠 signature 字符串字典序乱排」。
    # 取负数实现降序：first_side_rate 越高越前、worst_alive 越大越前。
    # 两项缺失（None）时给「最差哨兵」，保证它们永远排在确定有值的候选之后。
    first_side_rate = stats.get("first_side_rate")
    first_rate_key = -_round(first_side_rate, 6) if first_side_rate is not None else 2.0
    worst_alive = stats.get("worst_alive")
    worst_alive_key = -(_round(worst_alive, 6) if worst_alive is not None else -1e9)
    # 反平局（2026-12-08）：**只在 0 胜平局之间**用破阵进度分先后——
    # 「击杀 5 只打残 85% 血拖平」必须排在「0 击杀刮痧拖平」前面，给进化算法方向。
    # 有胜场（win_rate > 0）时恒为 0.0，**零行为变化**：胜负主信号永远压过进度分，
    # 绝不会让任何 0 胜候选在排序上压过有真实胜场的候选。
    progress = stats.get("progress_score")
    progress_key = (-_round(progress, 6) if (progress is not None and win_rate <= 0.0)
                    else 0.0)
    # Phase 2B（饱和局区分度）：今日 51% 的求解出现 `p=1.00`（wins == total）饱和，
    # 此时 rank_score / wilson_lower / win_rate 三项**全部并列**，排序只能靠后手。
    # 在最后一级（signature 之前）插入「速度裕度」优先键：同为 100% 全胜时，
    # 速度裕度越高 = 先手越稳、越不依赖后手翻盘，是真实的稳健性差异。
    # 缺 `speed_margin` 时给最差哨兵（不猜），保证有证据的排在没证据的前面。
    speed_margin = stats.get("speed_margin")
    speed_key = (-_round(speed_margin, 6) if isinstance(speed_margin, (int, float))
                 and not isinstance(speed_margin, bool) else 1e9)
    # 真实战报先验（2026-12-09 接线）：候选行带上 `effective_rank_score`（= 纯模拟
    # `rank_score` + 真实战报 `prior_delta`）时，**主键优先用它**；没有这个键时逐位等价于
    # 原来的 `row.get("rank_score", rank_score(stats))`（默认零行为变化）。
    # 纯模拟等式 `rank_score == wilson_lower - stability_penalty.total` 不受影响：
    # `rank_score` 字段本身仍只写纯模拟值，先验只进 `effective_rank_score`。
    primary = row.get("effective_rank_score")
    if isinstance(primary, bool) or not isinstance(primary, (int, float)):
        primary = row.get("rank_score", rank_score(stats))
    return (0,
            -_round(primary),
            -_round(stats.get("wilson_lower")),
            coarse_tie,
            -_round(win_rate),
            first_rate_key,
            worst_alive_key,
            rounds_key,
            -(_round(avg_alive, 6) if avg_alive is not None else -1e9),
            speed_key,
            progress_key,
            elite,
            str(row.get("signature") or ""))


def sort_rows(rows, coarse_stage=False):
    """按 sort_key 排序并写回 rank（1 起）；返回同一个列表（原地排序）。"""
    rows = list(rows or ())
    rows.sort(key=lambda row: sort_key(row, coarse_stage=coarse_stage))
    for index, row in enumerate(rows, 1):
        row["rank"] = index
    return rows


# ---------------------------------------------------------------- 真实战报先验（REC-3-1）

#: 真实战报先验的权重量纲（与 rank_score 同量纲：0.01 ≈ 1 个百分点胜率等价）。
#:
#: 依据：今日 squeeas 守阵上，模拟 100% 的 `bi_44823676439`（实战输）与模拟 100% 的
#: `bi_44823716180`（实战赢）**模拟分完全相同**——纯模拟排序里两者不可区分。把「同一守阵下
#: 这套阵的真实战绩」当先验，正是这种情形下唯一能提供方向的信息。幅度刻意压得很小：
#: 一条真实战报的信息量远小于 30 颗模拟种子，绝不能翻转「模拟差距明显」的排序。
PRIOR_GAIN = 0.05          # 同守阵有实战胜绩且无败绩：温和正向加权
PRIOR_LOSS = -0.12         # 同守阵 0 胜且有败绩：明确风险折减（实战已否证，最该压）
PRIOR_MIX_SCALE = 0.14     # 胜负兼有：按 Beta(1,1) 后验均值相对 0.5 的偏离收缩
#: 「阵容级匹配」（主精灵组合相同、**站位/技能与阵型可以不同**）打折，弱于精确匹配。
#: 真实战报反编常常缺 `sc.p`（通灵技）/`sc.ts`（元素技）/`a`（加成档位），此时同一套阵
#: 的 `signature` 与候选签名不一致——所以必须保留这一层兜底。
PRIOR_LINEUP_SCALE = 0.6
#: 「同站位级匹配」（`(格号, 主精灵本体)` 序列完全相同，**忽略** `sc.p`/`sc.ts`/`a` 这些
#: 战报常缺失的字段）打折：比 lineup 强（站位也对上了）、比 exact 弱（技能/档位不一定对）。
#: 2026-12-09 实测：`bi_44901913201` 与 `bi_44901946351` 的攻阵码缺 `sc.p`/`sc.ts`，
#: 只有 exact（逐字）与 lineup（5 本体）两层时，前者根本不命中、后者丢掉了站位证据。
PRIOR_FORMATION_SCALE = 0.85
PRIOR_MAX = 0.15           # 先验绝对值上限（任何情况下都不超过 0.15）


def _prior_of_counts(wins, losses):
    """(真实胜, 真实负) → 温和有界的先验增量（无记录恒 0.0）。

    三段式（REC-3-1 任务书口径）：
    - `wins > 0 且 losses == 0`：`+PRIOR_GAIN`（0.05）；
    - `wins == 0 且 losses > 0`：`PRIOR_LOSS`（−0.12）；
    - 胜负兼有：`PRIOR_MIX_SCALE × (Beta 后验均值 − 0.5)`，小幅调整（1 胜 1 负正好 0）。
    结果一律夹到 `[-PRIOR_MAX, +PRIOR_MAX]`。
    """
    wins = max(0, int(wins or 0))
    losses = max(0, int(losses or 0))
    if wins <= 0 and losses <= 0:
        return 0.0
    if wins > 0 and losses == 0:
        delta = PRIOR_GAIN
    elif wins == 0 and losses > 0:
        delta = PRIOR_LOSS
    else:
        mean = float(wins + 1) / float(wins + losses + 2)
        delta = PRIOR_MIX_SCALE * (mean - 0.5)
    return max(-PRIOR_MAX, min(PRIOR_MAX, delta))


def _feedback_bucket(store, key):
    bucket = store.get(key)
    if bucket is None:
        bucket = {"wins": 0, "losses": 0}
        store[key] = bucket
    return bucket


def load_real_feedback(benchmarks_dir=None, base_of=None, warnings=None):
    """`data/pvp_benchmarks` → 真实胜负先验表（只读聚合，绝不写回任何文件）。

    索引口径（键 = `(守阵 uid, 匹配键)`）：

    - `exact`：`(defender_uid, attacker_signature)` —— 同一守阵上**同一套阵**的真实战绩；
    - `lineup`：`(defender_uid, main_base_set)` —— 同一守阵上**同一组主精灵**（阵型不同）的战绩。

    `attacker_signature` 用 `recommend_candidates.signature_of`（与候选同一套规范化签名：
    阵型加成 + 站位 + 关联 + 英雄技/通灵技 + 元能技），`main_base_set` 是主精灵本体去重排序后
    拼成的 `,` 串。攻阵码一律先 `decode` + `normalize_races`（皮肤归本体）再算，与候选同口径。

    返回 `{"exact": {...}, "lineup": {...}, "meta": {...}}`；目录不存在 / 没有 index.json 时
    返回 None（**不抛错**：真实战报是可选增强来源，没有它时推荐器按纯模拟口径工作）。
    """
    root = os.path.abspath(benchmarks_dir or "")
    if (not root or not os.path.isdir(root)
            or not os.path.isfile(os.path.join(root, "index.json"))):
        return None
    from aoqi_client import formation_code as _fc
    from . import recommend_candidates as _cand

    try:
        with open(os.path.join(root, "index.json"), encoding="utf-8-sig") as stream:
            index = json.load(stream)
    except (OSError, ValueError) as exc:
        if warnings is not None:
            warnings.append("真实战报先验：index.json 读取失败，已跳过（%s）" % exc)
        return None
    entries = index.get("entries") if isinstance(index, dict) else None
    if not isinstance(entries, dict):
        return None
    exact, formation, lineup = {}, {}, {}
    counts = {"records": 0, "usable": 0, "skipped": 0}
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        counts["records"] += 1
        record_key = entry.get("record_key") or key
        folder = os.path.join(root, "battles", str(record_key))
        record = {}
        record_path = os.path.join(folder, "record.json")
        if os.path.isfile(record_path):
            try:
                with open(record_path, encoding="utf-8-sig") as stream:
                    record = json.load(stream) or {}
            except (OSError, ValueError):
                record = {}
        # ---- 胜负（己方视角）：actual_winner/winner 与 own_team_id 都必须有 ----
        winner = record.get("actual_winner", record.get("winner"))
        if winner is None:
            winner = entry.get("actual_winner", entry.get("winner"))
        own = record.get("own_team_id", entry.get("own_team_id"))
        if isinstance(winner, bool) or isinstance(own, bool):
            counts["skipped"] += 1
            continue
        if not isinstance(winner, int) or not isinstance(own, int):
            counts["skipped"] += 1
            continue
        won = (winner == own)
        # ---- 守阵 uid：defender.json 里最可靠；record.opponent.uid 常为 None ----
        uid = _defender_uid_of(folder, record, entry)
        if uid is None:
            counts["skipped"] += 1
            continue
        code = record.get("attacker_formation_code") or entry.get("attacker_formation_code")
        if not isinstance(code, str) or not code.strip():
            counts["skipped"] += 1
            continue
        parsed = _parse_feedback_code(_fc, _cand, code.strip(), base_of)
        if parsed is None:
            counts["skipped"] += 1
            continue
        signature, bases, formation_key = parsed
        counts["usable"] += 1
        # 三级索引同时记账：同一套阵会在 exact/formation/lineup 三层各留一条（匹配时按下标
        # 优先取最精确的那层，所以三层并存不会重复计分）。
        for store, sub_key in ((exact, signature), (formation, formation_key),
                                (lineup, bases)):
            if sub_key is None:
                continue
            bucket = _feedback_bucket(store, (uid, sub_key))
            bucket["wins" if won else "losses"] += 1
    total = sum(len(store) for store in (exact, formation, lineup))
    if total == 0:
        if warnings is not None:
            warnings.append("真实战报先验：目录里没有可用的攻阵码/守阵 uid（共 %d 条记录，"
                            "跳过 %d 条），本次按纯模拟口径排序"
                            % (counts["records"], counts["skipped"]))
        return None
    return {"exact": exact, "formation": formation, "lineup": lineup,
            "meta": dict(counts, dir=root, keys=total,
                         exact_keys=len(exact), formation_keys=len(formation),
                         lineup_keys=len(lineup))}


def _defender_uid_of(folder, record, entry):
    """战报 → 守阵 uid：优先 `battles/<key>/defender.json`，其次 record/索引里的对手字段。"""
    path = os.path.join(folder, "defender.json")
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8-sig") as stream:
                data = json.load(stream) or {}
        except (OSError, ValueError):
            data = {}
        uid = _as_int(data.get("uid"))
        if uid is not None:
            return uid
    for source in (record.get("opponent"), entry.get("opponent"),
                   record.get("defender_summary"), entry.get("defender_summary")):
        if isinstance(source, dict):
            uid = _as_int(source.get("uid"))
            if uid is not None:
                return uid
    return None


def formation_key_of(decoded, base_of=None):
    """解码阵型 → **站位级匹配键**：`(格号, 主精灵本体)` 按格号排序后拼成的 `;` 串。

    为什么需要这一层（2026-12-09 真实战报证据）：战报反编出来的攻阵码经常**缺 `sc.p`
    （通灵技）、`sc.ts`（元素技/赋能技）与 `a`（阵型加成档位）**——今日 3 场里有 2 场缺，
    于是同一套阵的 `signature` 与候选签名对不上（exact 层永远命不中），而 lineup 层又丢掉
    了「站位」这条最硬的证据（同 5 只本体、站位不同是完全不同的阵）。

    口径：`ps` 里的 `(p, 主精灵本体)` 二元组、按格号升序、`;` 连接；**不含**契约/召唤与
    神使的关联字段（`a`/`ar`），也不含 `sc`（那正是战报缺失的部分）。归并口径与候选一致
    （`normalize_races` 已在外层做过）。解不开 / 没有主精灵时返回 None。
    """
    slots = []
    for entry in (decoded or {}).get("ps") or ():
        if not isinstance(entry, dict):
            continue
        slot = _as_int(entry.get("p"))
        race = _as_int(entry.get("r"))
        if slot is None or race is None:
            continue
        base = base_of(race) if callable(base_of) else race
        base = _as_int(base)
        if base is None:
            continue
        slots.append((int(slot), int(base)))
    if not slots:
        return None
    slots.sort()
    return ";".join("%d:%d" % (slot, base) for slot, base in slots)


def _parse_feedback_code(module, cand, code, base_of):
    """战报攻阵码 → `(signature, main_base_set, formation_key)`；解不开时返回 None（跳过、不猜）。

    签名口径与候选完全一致：`normalize_races`（皮肤归本体）→ `signature_of`。
    `main_base_set` 只取 `ps` 里的主精灵本体（排序去重后拼成 `,` 串），不含契约/召唤与神使。
    `formation_key` 见 `formation_key_of`（站位级匹配键，忽略 `sc.p` / `sc.ts` / `a`）。
    """
    try:
        decoded = module.decode(code)
    except Exception:                                  # noqa: BLE001 - 解不开就跳过这条战报
        return None
    try:
        if callable(base_of):
            decoded = cand.normalize_races(decoded, base_of)
        signature = cand.signature_of(decoded)
        bases = []
        for entry in decoded.get("ps") or ():
            if not isinstance(entry, dict):
                continue
            race = _as_int(entry.get("r"))
            if race is None:
                continue
            base = base_of(race) if callable(base_of) else race
            base = _as_int(base)
            if base is not None and base not in bases:
                bases.append(base)
        bases.sort()
        return (signature, ",".join(str(value) for value in bases),
                formation_key_of(decoded, base_of))
    except (TypeError, ValueError, KeyError):
        return None


def feedback_for(code, defender_uid, table, base_of=None, cache=None):
    """候选阵型码 → 真实战报反馈 `{match, real_wins, real_losses, prior_delta}`。

    `table` 是 `load_real_feedback` 的返回值；表为 None / 守阵 uid 未知 / 没有匹配时返回
    `{"match": "none", "real_wins": 0, "real_losses": 0, "prior_delta": 0.0}`
    ——**未传 benchmarks_dir 时 prior_delta 恒为 0.0** 是硬契约（核对见
    `tests/sim/test_recommend_opt_20261205.py` 的 REC-3-1 组）。
    `cache`（可选 dict）按 `(code, uid)` 缓存解析结果，重复查询不重复 decode。
    """
    empty = {"match": "none", "real_wins": 0, "real_losses": 0, "prior_delta": 0.0}
    if not isinstance(table, dict) or defender_uid is None:
        return empty
    key = (code, _as_int(defender_uid))
    if isinstance(cache, dict) and key in cache:
        return dict(cache[key])
    from aoqi_client import formation_code as _fc
    from . import recommend_candidates as _cand

    parsed = _parse_feedback_code(_fc, _cand, code, base_of)
    if parsed is None:
        if isinstance(cache, dict):
            cache[key] = dict(empty)
        return empty
    signature, bases, formation_key = parsed
    uid = _as_int(defender_uid)
    # 三级匹配严格按「精确度」顺序取**第一个命中**：exact（逐字）> formation（同站位）
    # > lineup（同主精灵组合）。战报缺 `sc.p`/`sc.ts`/`a` 时 exact 必然失配，
    # formation 层仍能用「格号 + 本体」精确到站位，权重 0.85（略低于逐字一致）。
    for match, store, sub_key, scale in (
            ("exact", table.get("exact") or {}, signature, 1.0),
            ("formation", table.get("formation") or {}, formation_key,
             PRIOR_FORMATION_SCALE),
            ("lineup", table.get("lineup") or {}, bases, PRIOR_LINEUP_SCALE)):
        bucket = store.get((uid, sub_key))
        if not isinstance(bucket, dict):
            continue
        wins = max(0, int(bucket.get("wins") or 0))
        losses = max(0, int(bucket.get("losses") or 0))
        if wins == 0 and losses == 0:
            continue
        out = {"match": match, "real_wins": wins, "real_losses": losses,
               "prior_delta": round(_prior_of_counts(wins, losses) * scale, 6)}
        if isinstance(cache, dict):
            cache[key] = dict(out)
        return out
    if isinstance(cache, dict):
        cache[key] = dict(empty)
    return empty


def attach_real_feedback(rows, table, defender_uid=None, base_of=None, cache=None,
                        key_of=None, payload_of=None):
    """把真实战报先验**写进候选行**（就地）：`real_feedback` + `effective_rank_score`。

    这是「反馈闭环」的最后一公里（2026-12-09）：`load_real_feedback` 建表、`feedback_for`
    查表，两个函数此前在整仓**零调用**（死代码），模拟满分/实战败的阵容下一轮完全学不到。

    - `rows`：候选行（dict，至少带 `rank_score` 或由 `stats` 能算出纯模拟分）；
    - `table`：`load_real_feedback` 的返回值；None / 空表时**原样返回、零行为变化**；
    - `key_of(row)`：行 → 候选阵型代码（缺省读 `formation_code` / `code`）；
    - `payload_of(row)`：行 → 要写回去的那个 dict（缺省就是 row 本身）。

    写回的字段：
    - `real_feedback`：`{match, real_wins, real_losses, prior_delta}`；
    - `effective_rank_score`：`round(纯模拟 rank_score + prior_delta, 9)`；
    - `rank_score` **保持纯模拟**（`wilson_lower - stability_penalty.total` 的等式不变）。

    返回 `{"hits": ..., "matches": {...}, "records": ..., "table": ...}` 元信息（给报告用）。
    """
    meta = {"available": bool(isinstance(table, dict) and table), "hits": 0,
            "gain_hits": 0, "loss_hits": 0,
            "matches": {}, "prior_gain": 0.0, "prior_loss": 0.0, "dir": None}
    if not isinstance(table, dict) or not table:
        return meta
    meta["dir"] = (table.get("meta") or {}).get("dir")
    meta["records"] = (table.get("meta") or {}).get("records")
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        target = payload_of(row) if callable(payload_of) else row
        if not isinstance(target, dict):
            continue
        code = key_of(row) if callable(key_of) else (
            row.get("formation_code") or row.get("code"))
        if not isinstance(code, str) or not code.strip():
            target.setdefault("real_feedback", {"match": "none", "real_wins": 0,
                                                "real_losses": 0, "prior_delta": 0.0})
            continue
        info = feedback_for(code, defender_uid, table, base_of=base_of, cache=cache)
        target["real_feedback"] = dict(info)
        stats = row.get("stats") if isinstance(row.get("stats"), dict) else {}
        base = row.get("rank_score")
        if isinstance(base, bool) or not isinstance(base, (int, float)):
            base = rank_score(stats)
        delta = float(info.get("prior_delta") or 0.0)
        target["effective_rank_score"] = round(float(base) + delta, 9)
        if info.get("match") and info.get("match") != "none":
            meta["hits"] += 1
            bucket = meta["matches"]
            bucket[info["match"]] = bucket.get(info["match"], 0) + 1
            if delta > 0:
                meta["gain_hits"] += 1
                meta["prior_gain"] += delta
            elif delta < 0:
                meta["loss_hits"] += 1
                meta["prior_loss"] += delta
    meta["prior_gain"] = round(float(meta["prior_gain"]), 6)
    meta["prior_loss"] = round(float(meta["prior_loss"]), 6)
    return meta


def load_defender_battles(benchmarks_dir=None, defender_uid=None, base_of=None):
    """某个守阵 uid 的**全部真实对局明细**（R3-3 信任校验块用；只读，不写回任何文件）。

    与 `load_real_feedback` 的区别：那边聚合成「先验表」，这里保留逐场明细（对手攻阵码、
    胜负、解析后的签名），供 `real_benchmark_check` 统计「该守阵历史几胜几负」并逐套比对
    模拟胜率。目录不存在 / 没有 index.json / uid 未知 / 没有该守阵的对局时返回 None。
    """
    root = os.path.abspath(benchmarks_dir or "")
    uid = _as_int(defender_uid)
    if (not root or not os.path.isdir(root)
            or not os.path.isfile(os.path.join(root, "index.json")) or uid is None):
        return None
    from aoqi_client import formation_code as _fc
    from . import recommend_candidates as _cand

    try:
        with open(os.path.join(root, "index.json"), encoding="utf-8-sig") as stream:
            index = json.load(stream)
    except (OSError, ValueError):
        return None
    entries = index.get("entries") if isinstance(index, dict) else None
    if not isinstance(entries, dict):
        return None
    battles = []
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        record_key = entry.get("record_key") or key
        folder = os.path.join(root, "battles", str(record_key))
        record = {}
        record_path = os.path.join(folder, "record.json")
        if os.path.isfile(record_path):
            try:
                with open(record_path, encoding="utf-8-sig") as stream:
                    record = json.load(stream) or {}
            except (OSError, ValueError):
                record = {}
        if _defender_uid_of(folder, record, entry) != uid:
            continue
        winner = record.get("actual_winner", record.get("winner"))
        if winner is None:
            winner = entry.get("actual_winner", entry.get("winner"))
        own = record.get("own_team_id", entry.get("own_team_id"))
        if isinstance(winner, bool) or isinstance(own, bool):
            continue
        if not isinstance(winner, int) or not isinstance(own, int):
            continue
        code = record.get("attacker_formation_code") or entry.get("attacker_formation_code")
        parsed = _parse_feedback_code(_fc, _cand, (code or "").strip(), base_of)
        signature, bases, formation_key = parsed if parsed else (None, None, None)
        battles.append({"record_key": record_key, "won": bool(winner == own),
                        "signature": signature, "bases": bases,
                        "formation_key": formation_key,
                        "code": code if isinstance(code, str) else None})
    if not battles:
        return None
    wins = sum(1 for item in battles if item["won"])
    return {"defender_uid": uid, "battles": battles, "wins": wins,
            "losses": len(battles) - wins, "dir": root}

# ---------------------------------------------------------------- R3：上下文快照缓存

#: R3-1（2026-12-05）：磁盘上下文快照缓存的 schema 版本。
#:
#: 背景（本机 Python 3.8.6 实测）：离线冷加载一次约 4.6-5.0 s，其中 `load_sources` 解析
#: 15 个官方 SWF 占 4.9 s；`plugins` 0.11 s、`presets` 0.001 s、`load_handlers` 0.004 s、
#: `roster` 0.02 s。`workers>1` 时每个 worker 都要各自再解析一遍。把**纯静态官方解析结果**
#: 序列化成一份带版本指纹的磁盘快照后，主进程与 worker 都只需 `pickle.loads`
#: （20.7 MB / 约 0.17 s）。
#:
#: **只缓存官方静态解析结果**（src / plugins / presets / handler_races / summon_pairs）。
#: **绝不缓存 roster.json**：背包随抓包实时更新，必须每次从磁盘现读，否则会拿旧背包推荐。
#: 任何影响序列化结构的代码改动都要把这个常量 +1，旧快照自动失效。
CONTEXT_CACHE_SCHEMA = 1
#: 快照目录（相对 cache_dir；`cache/` 已在 .gitignore 里，不会污染 git status）。
CONTEXT_CACHE_DIRNAME = "sim-context-cache"
CONTEXT_CACHE_STEM = "context-snapshot"
#: 共享内存名称前缀（Windows 上是 CreateFileMapping 的命名对象，不能带反斜杠）。
SHM_NAME_PREFIX = "aoqi-r3-ctx"
#: 进程内共享内存序号（同一主进程多次建池时避免重名）。
_SHM_SEQ = {"value": 0}


def r3_timing_dir():
    """R3 插桩计时目录（临时目录下的 aoqi_r3；可用 AOQI_R3_TIMING_DIR 覆盖）。"""
    return os.path.abspath(os.environ.get("AOQI_R3_TIMING_DIR")
                           or os.path.join(tempfile.gettempdir(), "aoqi_r3"))


def r3_timing(**fields):
    """R3 插桩计时：仅在设置了 AOQI_R3_TIMING 时写一行 JSONL 到临时目录。

    绝不写仓库、绝不因为插桩失败影响主流程（任何异常都吞掉）。字段带 pid 与 ts，
    便于把主进程与各 worker 的加载窗口对齐看。
    """
    if not os.environ.get("AOQI_R3_TIMING"):
        return None
    record = dict(fields, pid=os.getpid(), ts=round(time.time(), 6))
    try:
        directory = r3_timing_dir()
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "timing-%d.jsonl" % os.getpid())
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    except Exception:                                  # noqa: BLE001 - 插桩绝不影响主流程
        return None
    return record


def context_cache_dir(cache_dir=None, program_dir=None, override=None):
    """上下文快照目录：显式 override > `<cache_dir>/sim-context-cache`。"""
    if override:
        return os.path.abspath(override)
    root = os.path.abspath(program_dir or ROOT)
    base = os.path.abspath(cache_dir or os.path.join(root, "cache"))
    return os.path.join(base, CONTEXT_CACHE_DIRNAME)


def context_cache_file(cache_dir=None, program_dir=None, override=None):
    """上下文快照文件（按 schema 版本分文件；schema 一变旧文件自然不再被读）。"""
    directory = context_cache_dir(cache_dir=cache_dir, program_dir=program_dir,
                                  override=override)
    return os.path.join(directory, "%s-v%d.pickle" % (CONTEXT_CACHE_STEM, CONTEXT_CACHE_SCHEMA))


def _stat_signature(paths):
    """一组文件 -> `[basename, size, mtime_ns]`（按路径排序；读不到的文件跳过）。"""
    out = []
    for path in sorted(set(paths)):
        try:
            info = os.stat(path)
        except OSError:
            continue
        out.append([os.path.basename(path), int(info.st_size),
                    int(getattr(info, "st_mtime_ns", 0) or 0)])
    return out


def _glob_signature(patterns):
    """一组 glob 模式 -> 命中文件的 (name, size, mtime_ns) 签名（多版本并存时全都要）。"""
    found = []
    for pattern in patterns:
        try:
            found.extend(glob.glob(pattern))
        except OSError:
            continue
    return _stat_signature(found)


def _tree_signature(directory, suffix=None):
    """目录树签名：`[(相对路径, size, mtime_ns)]`（插件/预设任一文件变化都会让它变）。"""
    out = []
    if not directory or not os.path.isdir(directory):
        return out
    for current, _dirs, names in os.walk(directory):
        for name in names:
            if suffix and not name.endswith(suffix):
                continue
            full = os.path.join(current, name)
            rel = os.path.relpath(full, directory).replace(os.sep, "/")
            try:
                info = os.stat(full)
            except OSError:
                continue
            out.append([rel, int(info.st_size), int(getattr(info, "st_mtime_ns", 0) or 0)])
    out.sort()
    return out

def context_fingerprint(cache_dir=None, program_dir=None, offline=True):
    """上下文快照的严格版本指纹 -> `(sha256 十六进制, 明细 dict)`。

    明细包含：

    1. `cache/play` 下与离线加载相关的全部 SWF/XML 文件（start.xml、versiondata、
       15 个 NEEDED 资源的**所有**缓存版本）的 `(name, size, mtime_ns)`；
    2. `plugins/` 下所有 `.json`（精灵插件声明）的 `(相对路径, size, mtime_ns)`；
    3. `presets/` 下所有文件的同名签名；
    4. 显式 `CONTEXT_CACHE_SCHEMA` 版本号、Python 主次版本与 offline 标志位。

    任一文件被替换、增删或改动 mtime 都会让指纹变化，从而自动失效重建。
    """
    root = os.path.abspath(program_dir or ROOT)
    cache = os.path.abspath(cache_dir or os.path.join(root, "cache"))
    play = os.path.join(cache, "play")
    patterns = [os.path.join(play, "start~*.xml"), os.path.join(play, "versiondata~*.swf")]
    for path in NEEDED.values():
        patterns.append(os.path.join(play, *path.split("/")) + "~*.swf")
    record = {"schema": CONTEXT_CACHE_SCHEMA,
              "python": list(sys.version_info[:2]),
              "offline": bool(offline),
              "resources": _glob_signature(patterns),
              "plugins": _tree_signature(os.path.join(root, "plugins"), suffix=".json"),
              "presets": _tree_signature(os.path.join(root, "presets"))}
    text = json.dumps(record, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), record


def _read_context_snapshot(path, fingerprint):
    """读快照；schema/指纹不符、文件损坏、反序列化异常都返回 None（静默回退）。"""
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as stream:
            data = pickle.load(stream)
    except Exception:                                  # noqa: BLE001 - 损坏/权限问题一律回退
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != CONTEXT_CACHE_SCHEMA:
        return None
    if data.get("fingerprint") != fingerprint:
        return None
    payload = data.get("payload")
    if not isinstance(payload, dict):
        return None
    if "src" not in payload or "handler_races" not in payload:
        return None
    return _payload_from_storage(payload)


def _write_context_snapshot(path, fingerprint, payload, log=None):
    """原子写快照（`.tmp` + `os.replace`）；任何失败都返回 False，绝不影响主流程。"""
    tmp = None
    try:
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        tmp = "%s.tmp-%d" % (path, os.getpid())
        record = {"schema": CONTEXT_CACHE_SCHEMA, "fingerprint": fingerprint,
                  "created_at": int(time.time()),
                  "python": list(sys.version_info[:2]),
                  "payload": _payload_for_storage(payload)}
        with open(tmp, "wb") as stream:
            pickle.dump(record, stream, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, path)
        return True
    except Exception as exc:                           # noqa: BLE001 - 写不了就下次再写
        if log is not None:
            try:
                log("上下文快照写入失败（不影响本次运行）：%s" % exc)
            except Exception:                          # noqa: BLE001
                pass
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def clear_disk_context_cache(cache_dir=None, program_dir=None, override=None, log=None):
    """删除磁盘上下文快照（返回被删的文件列表；不存在时返回空列表）。"""
    import shutil

    path = context_cache_file(cache_dir=cache_dir, program_dir=program_dir, override=override)
    removed = []
    try:
        directory = os.path.dirname(path)
        if os.path.isdir(directory):
            for name in os.listdir(directory):
                if not name.startswith(CONTEXT_CACHE_STEM):
                    continue
                full = os.path.join(directory, name)
                try:
                    os.remove(full)
                    removed.append(full)
                except OSError:
                    pass
    except OSError:
        return removed
    if removed:
        try:
            directory = os.path.dirname(path)
            if os.path.isdir(directory) and not os.listdir(directory):
                shutil.rmtree(directory, ignore_errors=True)
        except OSError:
            pass
        if log is not None:
            try:
                log("已清理上下文快照：%s"
                    % "、".join(os.path.basename(item) for item in removed))
            except Exception:                          # noqa: BLE001
                pass
    return removed


# ---------------------------------------------------------------- R3：共享内存分发

#: `ProgConfig` 是纯数据容器（badge/astrolabe/stargod/shenjue 四张 dict 表），但没有实现
#: `__eq__`：pickle 往返得到的是**内容相同的新实例**，直接 `==` 永远不相等。为了让
#: 「冷加载 / 磁盘快照 / 共享内存」三路载荷能逐字段严格比对，落盘/进共享内存时把它展开成
#: dict，恢复时再用同一个官方类重建（属性访问语义 100% 不变）。
_CFG_FIELDS = ("badge", "astrolabe", "stargod", "shenjue")


def _cfg_to_dict(value):
    """`ProgConfig` 实例 -> 四张表的 dict（已经是 dict/None 时原样返回）。"""
    if value is None or isinstance(value, dict):
        return value
    return dict((field, getattr(value, field, None)) for field in _CFG_FIELDS)


def _cfg_from_dict(value):
    """四张表的 dict -> `ProgConfig` 实例（结构不认识时原样返回，绝不抛错）。"""
    if not isinstance(value, dict) or not any(field in value for field in _CFG_FIELDS):
        return value
    try:
        from aoqi_client.progconfig import ProgConfig

        return ProgConfig(badge=value.get("badge") or {},
                          astrolabe=value.get("astrolabe") or {},
                          stargod=value.get("stargod") or {},
                          shenjue=value.get("shenjue") or {})
    except Exception:                                  # noqa: BLE001 - 结构不认识就原样返回
        return value


def _payload_for_storage(payload):
    """载荷 -> 可严格比较的纯数据形态（把 `src["cfg"]` 展开成 dict）。"""
    payload = dict(payload or {})
    src = payload.get("src")
    if isinstance(src, dict):
        src = dict(src)
        if "cfg" in src:
            src["cfg"] = _cfg_to_dict(src["cfg"])
        payload["src"] = src
    return payload


def _payload_from_storage(payload):
    """纯数据载荷 -> 运行时形态（把展开的 cfg 用 `ProgConfig` 重建）。"""
    payload = dict(payload or {})
    src = payload.get("src")
    if isinstance(src, dict):
        src = dict(src)
        if "cfg" in src:
            src["cfg"] = _cfg_from_dict(src["cfg"])
        payload["src"] = src
    return payload


def context_payload(context):
    """`load_context` 的返回值 -> 可跨进程分发的纯数据载荷。

    只取**官方静态解析结果**与背包（主进程刚读的新鲜副本）；刻意不含 `cache_dir` /
    `program_dir` 等路径字段——worker 侧会用自己 config 里的路径补齐（见
    `_complete_worker_context`），避免把父进程的相对路径语义带进子进程。
    """
    context = context or {}
    return _payload_for_storage({"src": context.get("src"),
                                "plugins": context.get("plugins"),
                                "presets": context.get("presets"),
                                "handler_races": context.get("handler_races"),
                                "summon_pairs": context.get("summon_pairs"),
                                "roster": context.get("roster")})


def share_context_to_memory(context, prefix=SHM_NAME_PREFIX):
    """把上下文载荷 pickle 一次写进共享内存 -> `(shm, info)`。

    `info = {"name": <共享内存名>, "size": <字节数>, "seconds": <序列化+写入耗时>}`；
    `multiprocessing.shared_memory` 不可用或任意异常时返回 `(None, None)`，调用方平滑
    降级回「worker 各自读磁盘快照」的旧路径。
    """
    started = time.perf_counter()
    try:
        from multiprocessing import shared_memory
    except Exception:                                  # noqa: BLE001 - 受限环境
        return None, None
    block = None
    try:
        payload = pickle.dumps(context_payload(context), protocol=pickle.HIGHEST_PROTOCOL)
        _SHM_SEQ["value"] += 1
        name = "%s-%d-%d" % (prefix, os.getpid(), _SHM_SEQ["value"])
        block = shared_memory.SharedMemory(create=True, size=len(payload), name=name)
        block.buf[:len(payload)] = payload
        info = {"name": block.name, "size": len(payload), "bytes": len(payload),
                "seconds": round(time.perf_counter() - started, 6)}
        return block, info
    except Exception:                                  # noqa: BLE001 - 降级到磁盘快照路径
        release_shared_memory(block)
        return None, None


def context_from_shared(info):
    """worker 侧：从主进程的共享内存块还原上下文载荷（只读，随后立即 close）。"""
    from multiprocessing import shared_memory

    name = (info or {}).get("name")
    size = int((info or {}).get("size") or 0)
    if not name or size <= 0:
        raise ValueError("共享内存信息不完整：%r" % (info,))
    block = shared_memory.SharedMemory(name=name, create=False)
    try:
        payload = bytes(block.buf[:size])
    finally:
        block.close()
    value = pickle.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("共享内存里的上下文不是对象")
    return _payload_from_storage(value)


def release_shared_memory(block):
    """安全释放（close + unlink）共享内存块；重复调用或已释放时静默返回。"""
    if block is None:
        return
    try:
        block.close()
    except Exception:                                  # noqa: BLE001
        pass
    try:
        block.unlink()
    except Exception:                                  # noqa: BLE001 - Windows 上重复 unlink 会抛
        pass


def _complete_worker_context(context, config, source):
    """worker 侧补齐从共享内存/快照恢复时缺失的路径字段，并校验必需键。"""
    context = dict(context or {})
    for key, value in (("cache_dir", config.get("cache_dir")),
                       ("program_dir", config.get("program_dir")),
                       ("roster_path", config.get("roster_path")),
                       ("offline", bool(config.get("offline", True))),
                       ("cache_warnings", []),
                       ("context_cache", {"enabled": False, "hit": False})):
        context.setdefault(key, value)
    context["context_source"] = source
    for key in ("src", "roster", "plugins", "presets", "handler_races"):
        if key not in context:
            raise RuntimeError("worker 上下文缺少 %s（来源 %s）" % (key, source))
    return context


# ---------------------------------------------------------------- 资源与守阵

def load_roster(path=None):
    """读背包导出 JSON（`output/roster.json`）；结构不对时抛 ValueError（中文原因）。"""
    path = path or os.path.join(ROOT, "output", "roster.json")
    if not os.path.isfile(path):
        raise ValueError("找不到背包导出：%s（先运行 roster_main.py 导出背包）" % path)
    try:
        with open(path, encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as exc:
        raise ValueError("背包导出读取失败：%s（%s）" % (path, exc))
    if not isinstance(data, dict) or not isinstance(data.get("pets"), list):
        raise ValueError("背包导出缺少 pets 列表：%s" % path)
    data = dict(data)
    data["pets"] = [pet for pet in data["pets"]
                    if isinstance(pet, dict) and pet.get("race_id") is not None]
    return data


#: 进程级资源缓存：相同（缓存目录、程序目录、背包、离线标志）只解析一次。
#: 官方资源解析约 6.6 s，测试与工具常连续加载多次；复用同一份只读资源既省时间，
#: 也避免同一进程里第二次解析 SWF（本机 Python 3.8 上偶发 AVM 解析抖动）。
_CONTEXT_CACHE = {}


def clear_context_cache():
    """清空进程级资源缓存（资源目录内容变化后由测试/工具调用）。"""
    _CONTEXT_CACHE.clear()


def load_context(cache_dir=None, program_dir=None, roster_path=None, offline=True, log=None,
                 reuse=True, use_context_cache=True, context_cache_override=None):
    """加载评估所需的全部常驻资源（每个进程一次）：官方资源、插件库、场景预设、背包、处理器表。

    offline=True（默认）只读本地缓存、不联网；offline=False 允许按官方清单联网刷新。
    reuse=True（默认）时同一进程内相同参数的调用复用已加载的只读资源（见 _CONTEXT_CACHE）；
    需要一份全新的资源对象时传 reuse=False。

    R3-1（2026-12-05）：use_context_cache=True（默认）且 offline=True 时，把**纯静态官方解析
    结果**（src/plugins/presets/handler_races/summon_pairs）写进带严格版本指纹的磁盘快照，
    下次直接反序列化（约 0.17 s vs 冷加载 4.6-5.0 s）。roster 每次都从磁盘现读，**不进快照**
    （背包随抓包实时更新）。快照损坏/指纹不符/写入失败都会静默回退到冷加载，绝不抛错。
    """
    root = os.path.abspath(program_dir or ROOT)
    cache = os.path.abspath(cache_dir or os.path.join(root, "cache"))
    roster_file = os.path.abspath(roster_path or os.path.join(root, "output", "roster.json"))
    cache_key = (cache, root, roster_file, bool(offline), bool(use_context_cache),
                 str(context_cache_override or os.environ.get("AOQI_CONTEXT_CACHE_DIR") or ""))
    if reuse:
        cached = _CONTEXT_CACHE.get(cache_key)
        if cached is not None:
            return dict(cached)
    log = log or (lambda *_args, **_kwargs: None)
    started = time.perf_counter()
    override = context_cache_override or os.environ.get("AOQI_CONTEXT_CACHE_DIR")
    snapshot = context_cache_file(cache_dir=cache, program_dir=root, override=override)
    cache_info = {"enabled": bool(use_context_cache and offline), "hit": False,
                  "path": snapshot, "schema": CONTEXT_CACHE_SCHEMA,
                  "override": bool(override)}
    payload = None
    fingerprint = None
    if cache_info["enabled"]:
        fingerprint = context_fingerprint(cache_dir=cache, program_dir=root,
                                         offline=offline)[0]
        read_started = time.perf_counter()
        payload = _read_context_snapshot(snapshot, fingerprint)
        cache_info["read_seconds"] = round(time.perf_counter() - read_started, 6)
        cache_info["hit"] = payload is not None
        r3_timing(stage="context_cache", hit=cache_info["hit"], path=snapshot,
                  fingerprint=(fingerprint or "")[:16], seconds=cache_info["read_seconds"])
    profile = {}
    if payload is None:
        phase = time.perf_counter()
        if offline:
            fetched = offline_fetch(cache, keys=KEYS, log=log)
        else:
            fetched = fetch_all(Downloader(cache), keys=KEYS, log=log)
        profile["fetch_seconds"] = round(time.perf_counter() - phase, 6)
        phase = time.perf_counter()
        src = load_sources(fetched.files, provenance=getattr(fetched, "provenance", None))
        profile["load_sources_seconds"] = round(time.perf_counter() - phase, 6)
        phase = time.perf_counter()
        plugins = load_dir(os.path.join(root, "plugins"))
        profile["plugins_seconds"] = round(time.perf_counter() - phase, 6)
        phase = time.perf_counter()
        presets = load_presets(os.path.join(root, "presets"))
        profile["presets_seconds"] = round(time.perf_counter() - phase, 6)
        phase = time.perf_counter()
        handler_races = set(load_handlers())
        profile["handlers_seconds"] = round(time.perf_counter() - phase, 6)
        payload = {"src": src, "plugins": plugins, "presets": presets,
                   "handler_races": handler_races, "summon_pairs": _summon_pairs(src)}
        if cache_info["enabled"]:
            phase = time.perf_counter()
            cache_info["written"] = bool(_write_context_snapshot(
                snapshot, fingerprint, payload, log=log))
            cache_info["write_seconds"] = round(time.perf_counter() - phase, 6)
    else:
        profile["pickle_seconds"] = cache_info.get("read_seconds")
    phase = time.perf_counter()
    roster = load_roster(roster_path or os.path.join(root, "output", "roster.json"))
    profile["roster_seconds"] = round(time.perf_counter() - phase, 6)
    src = payload["src"]
    # 2026-12-03（离线滞后防御）：离线跑在过期 `start~*.xml` 上时，背包里的新皮肤会在图鉴里
    # 查不到，进而让候选校验/装配「静默丢卡」。这里提前算一份可读清单，交给上层写进 warnings。
    cache_warnings = _cache_lag_warnings(src, roster, offline)
    load_seconds = time.perf_counter() - started
    context = {"src": src, "plugins": payload["plugins"], "presets": payload["presets"],
               "roster": roster, "handler_races": payload["handler_races"],
               "summon_pairs": payload.get("summon_pairs"),
               "cache_dir": cache, "program_dir": root, "roster_path": roster_path,
               "offline": bool(offline), "load_seconds": load_seconds,
               "cache_warnings": cache_warnings, "context_cache": cache_info,
               "load_profile": profile,
               "context_source": ("context-cache" if cache_info["hit"] else "cold")}
    r3_timing(stage="load_context", seconds=round(load_seconds, 4),
              cache_hit=cache_info["hit"], source=context["context_source"],
              profile=profile)
    if reuse:
        _CONTEXT_CACHE[cache_key] = dict(context)
    return context


def _cache_lag_warnings(src, roster, offline):
    """离线资源滞后提示 → 中文 warning 列表（无问题返回空列表）。

    只在 `offline=True` 且背包里确实有「图鉴查不到的 race_id」时报警：这就是本地
    `start~*.xml` 没刷新的典型症状（新皮肤/新精灵未被收录）。提示里点名具体编号，并写明
    建议动作，避免用户无感地跑在旧版本资源上而把误差归因到引擎。
    """
    if not offline:
        return []
    dictionary = (src or {}).get("dictionary") or {}
    missing = []
    for pet in (roster or {}).get("pets") or ():
        if not isinstance(pet, dict):
            continue
        race = pet.get("race_id")
        if race is None or str(race) in dictionary:
            continue
        base = pet.get("base_race_id")
        if base is not None and str(base) in dictionary:
            label = "%s（本体 #%s）" % (race, base)
        else:
            label = "%s（本体也缺）" % (race,)
        name = pet.get("name")
        if name:
            label = "%s %s" % (name, label)
        if label not in missing:
            missing.append(label)
    if not missing:
        return []
    head = "离线图鉴比背包旧：%d 个精灵编号查不到（%s）" % (
        len(missing), "、".join(missing[:6]) + ("…" if len(missing) > 6 else ""))
    return [head + "；已按本体元数据兜底，建议刷新本地 start.xml 缓存后重跑"]


def normalize_opponent(spec):
    """各种形态的守阵规格 → `lineup.pvp_input` 认的对手 dict（`{uid,name,cf,records,defense_buff?}`）。

    兼容三类来源（**防御之力一律保留，绝不静默丢掉**）：

    1. `arena.opponent_of()` / `opponents_from_messages()` 的输出：`{uid,name,cf,records}`；
    2. 原始抓包消息：`{"_cmd": "16_6_2"|"16_24_F"|"16_6_11", "p": {...}, "bi": 25}`
       （排位守阵的防御之力 `bi` 在**消息顶层**，与 `p` 并列）；
    3. 采集文件里的一条守阵：`{"uid","name","formation","pets","buff_id"}`。

    `defense_buff` 的取值顺序：`defense_buff` → `bi` → `buff_id` → 嵌套 `message/raw_msg` 里的同名键。
    `None` 表示「排位守阵但没记录」，键不存在表示「竞技场，没有这个概念」（与 `arena.opponent_of` 一致）。
    """
    if not isinstance(spec, dict):
        raise ValueError("守阵规格应为对象：%r" % (spec,))
    payload = spec
    raw_msg = spec.get("raw_msg")
    if not isinstance(raw_msg, dict):
        raw_msg = spec.get("message") if isinstance(spec.get("message"), dict) else None
    if raw_msg is not None:
        # 兼容 {uid, name, raw_msg:{_cmd, p, bi}} 这种「摘要 + 原始消息」的形态
        merged = normalize_opponent(raw_msg)
        for key in ("uid", "name"):
            if spec.get(key) is not None:
                merged[key] = spec[key]
        return _with_defense_buff(merged, spec, raw_msg)
    player = spec.get("p") if isinstance(spec.get("p"), dict) else spec
    formation = player.get("cf")
    if formation is None:
        formation = player.get("formation")
    if formation is None and payload is not player:
        formation = payload.get("cf") or payload.get("formation")
    records_in = player.get("cl")
    if records_in is None:
        records_in = player.get("records")
    if records_in is None:
        records_in = player.get("pets")
    if records_in is None and payload is not player:
        records_in = payload.get("cl") or payload.get("records") or payload.get("pets")
    uid = player.get("uid")
    if uid is None and payload is not player:
        uid = payload.get("uid")
    name = player.get("n")
    if not isinstance(name, str) or not name:
        name = player.get("name")
    if not isinstance(name, str) or not name:
        other = payload.get("name")
        name = other if isinstance(other, str) else ""
    opponent = {"uid": _as_int(uid), "name": name or "",
                "cf": dict(formation) if isinstance(formation, dict) else {},
                "records": _records_of(records_in)}
    return _with_defense_buff(opponent, spec, payload)


def _defense_buff_int(value):
    """`bi`/`defense_buff`/`buff_id` → 整数 id；缺失、null、**0** 与非整数值返回 None。

    与 `opponents._defense_buff_int`（Phase 0）逐条同口径：真实消息的 `bi` 常是字符串（"25"）
    或浮点（25.0）；**0 表示「没有防御之力」**，不能留着 0 去 `paiwei_buffs` 那里误报
    「防御之力 0 不是本赛季的防御之力」。
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value or None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text) or None
    return None


def _with_defense_buff(opponent, *sources):
    """把防守方的防御之力补进对手 dict（键都不存在就保持不存在）。

    键优先级与 Phase 0 的 `opponents._defense_buff_of` 一致：`bi` > `defense_buff` > `buff_id`；
    取到的值统一过 `_defense_buff_int`（0 / "0" / 0.0 → None）。
    """
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in ("bi", "defense_buff", "buff_id"):
            if key not in source:
                continue
            out = dict(opponent)
            out["defense_buff"] = _defense_buff_int(source.get(key))
            return out
    return opponent


def _records_of(records):
    """`cl[]`（列表）或 `{实例id: 记录}`（对象）→ `{实例id: 记录}`；id 不是整数的跳过。"""
    out = {}
    if isinstance(records, dict):
        for key, record in records.items():
            if not isinstance(record, dict):
                continue
            instance = _as_int(record.get("id", key))
            if instance is not None:
                out[instance] = record
        return out
    for record in records or ():
        if not isinstance(record, dict):
            continue
        instance = _as_int(record.get("id"))
        if instance is not None:
            out[instance] = record
    return out


def _as_int(value):
    """宽松转 int（bool 与非数字返回 None），兼容采集文件里的浮点/字符串编号。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


# ---------------------------------------------------------------- 敌方装配缓存

def _raise_if_defender_empty(units, warnings):
    """右阵（阵营 1）装配后没有任何有效单位 → LineupError（文案复用 lineup 的 Phase 0 口径）。"""
    if any(isinstance(unit, dict) and unit.get("team") == 1 for unit in units or ()):
        return
    names = getattr(lineup_mod, "EMPTY_TEAM_NAMES", {1: "右阵（阵营 1）"})
    prefix = names.get(1, "右阵（阵营 1）")
    try:
        errors = [text for text in lineup_mod._empty_team_errors(units, warnings, kind="pvp")
                  if str(text).startswith(prefix)]
    except (AttributeError, TypeError, ValueError):
        errors = []
    if not errors:
        errors = ["%s装配后没有任何有效单位：对手守阵里没有可用的精灵记录" % prefix]
    raise LineupError("右阵装配失败：%s" % "；".join(errors), errors)


class DefenderCache(object):
    """一次装配、多次复用：敌方单位/技能/阵型与生效通灵技只算一次。

    缓存内容全部只读：`from_formation` 每次都会 `copy.deepcopy` 敌方单位，
    所以同一份缓存在多场、多候选之间串行复用不会污染（单测里连跑多场再回头重跑第 0 颗种子验证）。
    """

    def __init__(self, context, opponent, scene_name=DEFAULT_SCENE, mode=None):
        self.mode, rule, _bans = lineup_mod._resolve_mode(mode)
        if rule is not None:
            if scene_name in (None, ""):
                scene_name = rule.scene
            elif scene_name != rule.scene:
                raise ValueError("模式与场景不一致：%s 对应「%s」，收到「%s」"
                                 % (rule.label, rule.scene, scene_name))
        self.context = context
        self.opponent = opponent
        self.scene_name = scene_name or DEFAULT_SCENE
        src = context["src"]
        plugins = context["plugins"]
        started = time.perf_counter()
        formation, enemy, progressions, extra, warnings = lineup_from_opponent(src, opponent)
        errors = []
        for unit in enemy:
            astro_code = (progressions.get(unit["uid"]) or {}).get("astrolabe")
            if astro_code:
                errors += astrolabe_quota_from_code(
                    astro_code, src, unit.get("race_id"), src.get("cfg"),
                    where="右阵 %s（抓包来源的星灵）" % unit["uid"])["errors"]
        if errors:
            raise LineupError("右阵星灵配置不合法", errors)
        entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
        assembled = _assemble(src, enemy, entry_ids, context["handler_races"], progressions, plugins)
        # 空阵营前置硬校验（Phase 0 口径）：敌方一只都没装配出来时就报中文原因，
        # 不要等每个候选都跑完 pvp_input 的最后一道校验才发现（那样白烧一整轮算力）。
        _raise_if_defender_empty(enemy, warnings)
        self.enemy_units = enemy
        self.enemy_formation = formation
        self.extra = extra
        self.affix = extra.get("affix") or 0
        self.element_casts = list(extra.get("element_casts") or ())
        self.entry_ids = entry_ids
        self.enemy_power_max = dict(getattr(assembled, "power_max", {}) or {})
        self.warnings = list(warnings)
        # 2026-12-03（离线滞后防御）：资源滞后提示随守阵缓存一起透出（每次推荐的 warnings 都带上）。
        for text in context.get("cache_warnings") or ():
            if text not in self.warnings:
                self.warnings.append(text)
        skill_id = (extra.get("element_skill") or (None, None))[0]
        if skill_id is not None:
            skill = lineup_mod.ELEMENT_SKILLS.get(skill_id)
            if skill is None and skill_id not in lineup_mod.ELEMENT_EMPOWERMENT_SKILLS:
                if lineup_mod.element_skill_attribute(src, skill_id) is not None:
                    warning = "对手元能技 %s 只按官方配置改属性，其余效果未建模" % skill_id
                else:
                    warning = "对手元能技 %s 未建模" % skill_id
                if warning not in self.warnings:
                    self.warnings.append(warning)
        self.enemy_lineup = {"version": 1, "units": enemy,
                             "hero": hero_entry(src, extra.get("hero_skill")),
                             "sources": {"kind": "opponent", "uid": opponent.get("uid"),
                                         "name": opponent.get("name")}}
        self.psychic_bound = None
        if extra.get("psychic_skill") is not None:
            bound, psychic_warnings = normalize_active_psychic(
                src, extra.get("psychic_skill"), enemy, team=1)
            self.psychic_bound = bound
            for warning in psychic_warnings:
                if warning not in self.warnings:
                    self.warnings.append(warning)
        self.build_seconds = time.perf_counter() - started
        self.builds = 1

    def summary(self):
        """供报告用的守阵摘要（含场景与防御之力）。"""
        units = []
        for unit in self.enemy_units:
            units.append({"uid": unit["uid"], "name": unit.get("name"),
                          "race_id": unit.get("race_id"), "base_race_id": unit.get("base_race_id"),
                          "slot": unit.get("slot"),
                          "relation": copy.deepcopy(unit.get("relation"))})
        buff_id = self.opponent.get("defense_buff")
        try:
            buff_name = defense_buff_name((self.context.get("src") or {}).get("qc_buffs"), buff_id)
        except (ValueError, TypeError):
            buff_name = None
        return {"uid": self.opponent.get("uid"), "name": self.opponent.get("name"),
                "scene": self.scene_name, "mode": self.mode,
                "defense_buff": buff_id,
                "defense_buff_name": buff_name,
                "affix": self.affix, "unit_count": len(units), "units": units,
                "hero_skill": (self.extra or {}).get("hero_skill"),
                "psychic_skill": (self.extra or {}).get("psychic_skill"),
                "psychic_skill_bound": self.psychic_bound,
                "build_seconds": round(self.build_seconds, 4),
                "warnings": list(self.warnings)}


def build_input(cache, code, affix=None, mode=None, bans=None):
    """候选阵型代码 → (战斗输入, warnings)；与 `lineup.pvp_input(...)` 同口径（敌方走缓存）。

    Phase 4：mode/bans 缺省时沿用 `cache.mode` / 空名单；给定时按模式与禁用名单硬校验。
    整段装配包在 `memoized_registry()` 里：图鉴索引只重建一次（见该上下文管理器的说明）。
    """
    with memoized_registry():
        return _build_input(cache, code, affix, mode=mode, bans=bans)


def _build_input(cache, code, affix=None, mode=None, bans=None):
    """`build_input` 的实现体（不加记忆化，便于单测直接比对两种口径）。

    攻方阵型加成（2026-12-07 修 bug）：`affix` 为 None 时按**攻方阵型代码顶层 a** 取，取不到才是 0；
    绝不使用 `cache.affix`（那是**守阵**的 addpi）。守方（right）仍用 `cache.affix`，不受影响。
    `sources.left_spec.affix_source` 记录这个值的来源（explicit / code / zero）。

    唯一有意的差别：`sources.left_spec.unit_roles` 不填（那是给前端预览用的角色表，
    只影响 `sources` 报告字段，不影响战斗）。其余步骤逐步镜像 `pvp_input`：
    我方合法性 → 场景 → 排位防御之力 → `from_formation` → 人数校验 → `fill_initial` → sources。
    """
    context = cache.context
    src = context["src"]
    plugins = context["plugins"]
    presets = context["presets"]
    roster = context["roster"]
    scene_name = cache.scene_name
    effective_mode = mode if mode is not None else cache.mode
    _mode, _rule, _bans = lineup_mod._resolve_mode(effective_mode, bans)
    if _rule is not None and _rule.scene != scene_name:
        raise LineupError("模式与场景不一致：%s 对应「%s」，缓存场景是「%s」"
                          % (_rule.label, _rule.scene, scene_name))
    if scene_name not in lineup_mod.PVP_SCENES:
        raise LineupError("PVP 场景只能是：%s" % "、".join(lineup_mod.PVP_SCENES))
    # 攻方阵型加成（2026-12-07 修 bug）：优先级严格为「显式 affix > 攻方代码顶层 a > 0」。
    # 旧实现 affix 为 None 时拿 **cache.affix（守阵档位）** 当攻方档位——攻方绝不能默认偷用
    # 守阵 addpi；守方仍然用 cache.affix（right 那行不变）。
    left_affix, left_affix_source = lineup_mod.resolve_left_affix(
        explicit=None if affix is None else affix, code=code)
    # 报告口径：这里把「取不到档位、按 0 算」记成 'zero'（评估层旧称），
    # `lineup.pvp_input` 的同一字段用的是 'default'；两者都表示「代码里没有合法 a」。
    left_affix_source = "zero" if left_affix_source == "default" else left_affix_source
    relation_warnings = []
    errors = lineup_mod._validate_decoded_formation(src, code, roster, None,
                                                    warnings=relation_warnings, extras=None,
                                                    mode=_mode, bans=_bans)
    if errors:
        raise LineupError("左阵不合法", errors)
    warnings = relation_warnings + list(cache.warnings)
    left = {"affix": left_affix, "scene_plugins_off": [], "scene_plugins_add": []}
    right = {"affix": cache.affix, "scene_plugins_off": [], "scene_plugins_add": []}
    scene, scene_warnings = _scene_for(scene_name, presets, left, right, plugins)
    warnings = scene_warnings + warnings
    defense_buff_record = _apply_defense_buff(src, scene, cache.opponent, scene_name, warnings)
    if cache.psychic_bound is not None:
        scene.setdefault("active_psychic", {"0": None, "1": None})["1"] = cache.psychic_bound
    try:
        inp, extra_warnings = from_formation(
            src, code, roster, cache.enemy_lineup, None, scene=scene, entry_ids=cache.entry_ids,
            handler_races=context["handler_races"], plugins=plugins, extras=None, panel_info={},
            element_casts=cache.element_casts)
    except LineupError:
        raise
    except (ValueError, TypeError) as exc:
        raise LineupError("我方阵型代码或背包无法使用：%s" % exc)
    warnings += extra_warnings
    # 空阵营前置硬校验（Phase 0）：与 pvp_input 的**同一个调用**，我方精灵全不在背包时立刻拦住
    lineup_mod._raise_if_empty(inp["units"], warnings, where="PVP", kind="pvp")
    lineup_text = scene.get("lineup") or lineup_mod.SCENE_LINEUPS.get(scene_name)
    main_limit, link_limit = (int(x) for x in lineup_text.split("+"))
    count_errors = []
    for team in (0, 1):
        independent = [u for u in inp["units"] if u["team"] == team
                       and (u.get("relation") or {}).get("kind") in (None, "契约", "召唤")]
        mains = [u for u in independent if not u.get("relation")]
        links = [u for u in independent if u.get("relation")]
        if len(independent) > 7:
            count_errors.append("%s：最多上阵 7 人（主精灵与契约/召唤精灵合计；现有 %d 人）"
                                % (lineup_mod.SIDE_NAMES[team], len(independent)))
        if len(mains) > main_limit:
            count_errors.append("%s：主精灵最多 %d 只（现有 %d 只）"
                                % (lineup_mod.SIDE_NAMES[team], main_limit, len(mains)))
        if len(links) > link_limit:
            count_errors.append("%s：契约/召唤精灵最多 %d 只（现有 %d 只）"
                                % (lineup_mod.SIDE_NAMES[team], link_limit, len(links)))
    if count_errors:
        raise LineupError("PVP 布阵不合法", count_errors)
    for team in (0, 1):
        fill_initial(src, [u for u in inp["units"] if u["team"] == team],
                     inp["heroes"].get(str(team)))
    sources = inp.setdefault("sources", {})
    if defense_buff_record is not None:
        sources["defense_buff"] = {"1": defense_buff_record}
    sources["left_spec"] = {"affix": left.get("affix", 0), "affix_source": left_affix_source,
                            "scene_plugins_off": [],
                            "scene_plugins_add": [], "extras": [], "unit_roles": None,
                            "panel_info": {}}
    merged_power_max = dict(cache.enemy_power_max)
    merged_power_max.update(sources.get("power_max") or {})
    sources["power_max"] = merged_power_max
    return inp, warnings


# ---------------------------------------------------------------- 刷分（reward hacking）诊断

def scan_runaway(log, team=0):
    """从引擎事件日志里读出「机制叠加刷分」指标（默认只看挑战方 team=0）。

    返回 dict：

    - max_actions_per_turn：单个完整回合内、同一只精灵的最多出手次数（真机上界 5）；
    - max_turns_per_round：该阵营单个大回合拿到的完整回合数（真机上界 15，仅作佐证）；
    - max_psychic_per_round：该阵营单个大回合触发通灵的次数（真机上界 3，仅作佐证）；
    - runaway：max_actions_per_turn > RUNAWAY_ACTIONS_PER_TURN，即判定为机制叠加刷分。

    口径：引擎里一个「完整回合」是**一个出手位**（`TurnQueue.take_turn` 每次取一个单位），
    所以「一个完整回合内同一只精灵出手多次」只可能来自连携/连击/连续出手的额外出手叠加。
    日志为 None 或为空时全部返回 0（不抛异常，保持 run_seeds 的容错口径）。
    """
    out = {"max_actions_per_turn": 0, "max_turns_per_round": 0,
           "max_psychic_per_round": 0, "runaway": False}
    team = int(team)
    current = None
    actions = {}
    turns = {}
    psychics = {}
    for event in log or ():
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "完整回合开始":
            current = (event.get("round"), event.get("team"), event.get("team_turn"))
            key = (event.get("round"), event.get("team"))
            turns[key] = turns.get(key, 0) + 1
        elif kind == "出手" and current is not None:
            bucket = actions.setdefault(current, {})
            bucket[event.get("actor")] = bucket.get(event.get("actor"), 0) + 1
        elif kind == "通灵":
            key = (event.get("round"), event.get("team"))
            psychics[key] = psychics.get(key, 0) + 1
    for (round_no, turn_team, _turn), bucket in actions.items():
        if turn_team is None or int(turn_team) != team:
            continue
        if bucket:
            top = max(bucket.values())
            if top > out["max_actions_per_turn"]:
                out["max_actions_per_turn"] = int(top)
    out["max_turns_per_round"] = max((value for (round_no, turn_team), value in turns.items()
                                       if turn_team is not None and int(turn_team) == team), default=0)
    out["max_psychic_per_round"] = max((value for (round_no, turn_team), value in psychics.items()
                                         if turn_team is not None and int(turn_team) == team), default=0)
    out["runaway"] = out["max_actions_per_turn"] > RUNAWAY_ACTIONS_PER_TURN
    return out


# ---------------------------------------------------------------- 纯内存跑批

def input_speed_margin(inp):
    """战斗输入 → 开战全队速度差（我方 − 敌方）；拿不到时返回 None。

    口径**复用 `lineup.team_speed_detail`**（与引擎 `begin_round` 判先手同一谓词：只计主体，
    契约/召唤、神使、异灵与克隆都不计）；任一方的 `unknown` 非空（缺面板速度）时返回 None，
    绝不拿 0 冒充「速度相等」。
    """
    try:
        detail = lineup_mod.team_speed_detail(inp.get("units") or ())
    except (AttributeError, TypeError, ValueError):
        return None
    own = detail.get(0) or {}
    enemy = detail.get(1) or {}
    if own.get("unknown") or enemy.get("unknown"):
        return None
    return float(own.get("total") or 0.0) - float(enemy.get("total") or 0.0)


def run_seeds(inp, seeds, plugins, max_rounds=None):
    """同一份战斗输入按不同种子跑纯内存统计，返回逐场轻量结果（不含事件日志）。

    - 只改 `scene.seed`：`Engine.__init__` 会在 `model.normalize_input` 里整份 `deepcopy`，
      不会改回调用方传入的 dict（单测里连跑多场再回头重跑第 0 颗种子逐字段相等）；
    - 单场异常只记 `error`，不拖垮整批；
    - `max_round_hit`：打满回合上限（`reason == "回合上限"` 或 `rounds >= max_rounds`）；
    - REC-3-2：每场带 `speed_margin`（开战全队速度差，只读输入、与种子无关）。
    """
    scene = inp.get("scene") or {}
    limit = max_rounds if max_rounds is not None else scene.get("max_rounds")
    # 我方存活统计**排除不可受击伴生**（异灵/神使）：引擎判团灭时同样排除它们
    # （era.non_living_kinds），但旧口径把神使算进 alive —— 携神使阵容被全灭时
    # 神使恒 alive=True，worst_alive/wipe_rate 永远干净，彻底逃避 wipe_risk 惩罚
    # （2026-12-10 实测：7078 携 6862 神使垄断 13/14 推荐）。这里与 _check_end 同口径。
    non_living = _non_living_kinds(inp)
    my_uids = [u["uid"] for u in inp.get("units") or ()
               if int(u.get("team", 0)) == 0
               and not _is_non_living_unit(u, u.get("uid"), non_living)]
    margin = input_speed_margin(inp)
    runs = []
    for seed in seeds:
        row = {"seed": int(seed), "winner": None, "rounds": None, "reason": None, "alive": None,
               "unsupported": 0, "unsupported_unique": 0, "unsupported_samples": [],
               "max_round_hit": False, "error": None, "first_side": None,
               # REC-3-2：开战全队速度差（我方 − 敌方）；与种子无关，只读输入
               "speed_margin": margin,
               "max_actions_per_turn": 0, "max_turns_per_round": 0,
               "max_psychic_per_round": 0, "runaway": False,
               # 破阵进度（anti-draw，2026-12-08）：从终局快照直接读，零额外仿真开销。
               # 拿不到终局血量（单测桩数据）时安全填 None，绝不拿 0 冒充。
               "enemy_kill_rate": None, "enemy_hp_dealt_rate": None}
        try:
            inp["scene"]["seed"] = int(seed)
            result = Engine(inp, plugins).run()
            # 机制叠加刷分诊断：只扫日志、不改战斗，代价是一次线性遍历
            row.update(scan_runaway(result.get("log"), team=0))
            final = result.get("final") or {}
            row["winner"] = result.get("winner")
            row["rounds"] = result.get("rounds")
            row["reason"] = result.get("reason")
            row["alive"] = sum(1 for uid in my_uids if (final.get(uid) or {}).get("alive"))
            # 破阵进度：敌方阵亡比例 + 已损失血量比例（只读 final，不额外跑仿真）
            kill_rate, hp_rate = enemy_progress_of(final, inp.get("units"),
                                                   winner=result.get("winner"))
            row["enemy_kill_rate"] = kill_rate
            row["enemy_hp_dealt_rate"] = hp_rate
            # B-3：首个大回合先手方（0 = 我方先手）。引擎结果里没有就直接留 None，不猜。
            row["first_side"] = result.get("first_side")
            unsupported = result.get("unsupported") or ()
            samples = []
            for item in unsupported:
                text = item.get("message") if isinstance(item, dict) else str(item)
                text = str(text or "")
                if text and text not in samples:
                    samples.append(text)
            row["unsupported"] = len(unsupported)
            row["unsupported_unique"] = len(samples)
            row["unsupported_samples"] = samples[:3]
            row["max_round_hit"] = bool(result.get("reason") == "回合上限"
                                        or (limit is not None and (result.get("rounds") or 0) >= limit))
        except Exception as exc:                      # noqa: BLE001 - 单场失败不影响整批
            row["error"] = "%s：%s" % (type(exc).__name__, exc)
        runs.append(row)
    return runs



# ---------------------------------------------------------------- 图鉴索引记忆化

#: 记忆化缓存：`{"depth": 嵌套层数, "saved": 保存的原函数, "cache": {标签: {键: 值}}, "refs": {id: 对象}}`
_MEMO = {"depth": 0, "saved": None,
         "cache": {"race_info": {}, "base_of": {}, "identity_of": {}, "report_race_info": {}},
         "refs": {}}


def _remember(label, key, factory):
    """`(标签, 键)` 命中就复用；`_MEMO["refs"]` 抓住对象本体，避免 id 复用造成错配。"""
    cache = _MEMO["cache"][label]
    if key in cache:
        return cache[key]
    value = factory()
    cache[key] = value
    return value


def _memo_wrapped_race_info(original):
    def wrapper(dictionary, *args, **kwargs):
        if args or kwargs or not isinstance(dictionary, dict):
            return original(dictionary, *args, **kwargs)
        _MEMO["refs"][id(dictionary)] = dictionary
        return _remember("race_info", id(dictionary), lambda: original(dictionary))
    wrapper.__name__ = getattr(original, "__name__", "race_info")
    return wrapper


def _dict_of(src):
    dictionary = (src or {}).get("dictionary") if isinstance(src, dict) else None
    return dictionary if isinstance(dictionary, dict) else None


def _memo_wrapped_base_of(original):
    def wrapper(src, race):
        dictionary = _dict_of(src)
        if dictionary is None:
            return original(src, race)
        _MEMO["refs"][id(dictionary)] = dictionary
        key = (id(dictionary), race)
        return _remember("base_of", key, lambda: original(src, race))
    wrapper.__name__ = "_base_of"
    return wrapper


def _memo_wrapped_identity_of(original):
    def wrapper(src, race):
        dictionary = _dict_of(src)
        if dictionary is None:
            return original(src, race)
        groups = (src or {}).get("form_groups") or ()
        _MEMO["refs"][id(dictionary)] = dictionary
        _MEMO["refs"][id(groups)] = groups
        key = (id(dictionary), id(groups), race)
        return _remember("identity_of", key, lambda: original(src, race))
    wrapper.__name__ = "_identity_of"
    return wrapper


def _memo_wrapped_report_race_info(original):
    def wrapper(src, *args, **kwargs):
        dictionary = _dict_of(src)
        if dictionary is None or args or kwargs:
            return original(src, *args, **kwargs)
        _MEMO["refs"][id(dictionary)] = dictionary
        return _remember("report_race_info", id(dictionary), lambda: original(src))
    wrapper.__name__ = "_report_race_info"
    return wrapper


class memoized_registry(object):
    """评估期把 `lineup` / `inputs` 里几个「每次都重扫 9815 条图鉴」的纯函数记成一次。

    为什么需要：`lineup._base_of` 每次调用都从图鉴重建 raceId 索引（实测约 6 ms），
    `race_info`、`inputs._report_race_info` 各约 60 ms；一次候选的合法性校验会调用十几次
    `_base_of`、三次 `race_info`，光这里就多花 200 ms 以上（100 套候选 = 20 s 白烧）。

    这几个函数都是**只读 src 的纯函数**（同一个 src 下返回值恒等），所以只在本进程、只在这段
    评估代码里按对象身份记忆化，退出时原样还原；不改仓库文件、不改战斗口径、不跨进程。
    """

    LABELS = ("race_info", "base_of", "identity_of", "report_race_info")

    def __enter__(self):
        if _MEMO["depth"] == 0:
            from . import inputs as inputs_mod

            saved = []
            for module, name in ((lineup_mod, "race_info"), (inputs_mod, "race_info")):
                original = getattr(module, name)
                setattr(module, name, _memo_wrapped_race_info(original))
                saved.append((module, name, original))
            for name, factory in (("_base_of", _memo_wrapped_base_of),
                                  ("_identity_of", _memo_wrapped_identity_of)):
                original = getattr(lineup_mod, name)
                setattr(lineup_mod, name, factory(original))
                saved.append((lineup_mod, name, original))
            original = inputs_mod._report_race_info
            inputs_mod._report_race_info = _memo_wrapped_report_race_info(original)
            saved.append((inputs_mod, "_report_race_info", original))
            _MEMO["saved"] = saved
        _MEMO["depth"] += 1
        return self

    def __exit__(self, *_exc):
        _MEMO["depth"] -= 1
        if _MEMO["depth"] > 0:
            return False
        for module, name, original in _MEMO["saved"] or ():
            setattr(module, name, original)
        _MEMO["saved"] = None
        return False


# ---------------------------------------------------------------- Worker 池

#: 每个 Worker 进程的常驻状态（资源 + 敌方缓存 + 已装配的候选输入）
_WORKER = {}


def worker_config(cache_dir=None, program_dir=None, roster_path=None, opponent=None,
                  scene_name=DEFAULT_SCENE, affix=None, offline=True, mode=None, bans=None):
    """拼一份可 pickle 的 Worker 配置（只含路径、守阵规格与模式/禁选，绝不放 `src`）。"""
    ban = lineup_mod._resolve_mode(mode, bans)[2]
    return {"cache_dir": cache_dir, "program_dir": program_dir, "roster_path": roster_path,
            "offline": bool(offline), "opponent": opponent,
            "scene_name": scene_name, "affix": affix,
            "mode": mode, "bans": ban.to_dict()}


def worker_init(config):
    """Worker 进程初始化：**优先从共享内存**还原上下文，否则读磁盘快照/冷加载。

    R3-1（2026-12-05）：主进程若已把上下文写进共享内存（`config["shm"]`），这里只做
    `pickle.loads`（约 0.17 s / 20.7 MB），**不再重读磁盘与重解析 SWF**；共享内存不可用或
    反序列化失败时自动降级到 `load_context`（磁盘快照命中时约 0.2 s，冷加载约 4.6-5.0 s）。
    每个进程仍然只装配一次敌方（`DefenderCache`），资源与敌方装配次数照旧记账。
    """
    global _WORKER
    started = time.perf_counter()
    source = "cold"
    context = None
    shm_info = config.get("shm")
    if isinstance(shm_info, dict) and shm_info.get("name"):
        try:
            context = context_from_shared(shm_info)
            source = "shm"
        except Exception as exc:                       # noqa: BLE001 - 共享内存失效就回退
            context = None
            source = "shm-fallback"
            r3_timing(stage="worker_shm_failed", error="%s: %s" % (type(exc).__name__, exc))
    if context is None:
        try:
            context = load_context(cache_dir=config.get("cache_dir"),
                                   program_dir=config.get("program_dir"),
                                   roster_path=config.get("roster_path"),
                                   offline=config.get("offline", True))
            if source == "cold":
                source = str(context.get("context_source") or "cold")
        except Exception:                              # noqa: BLE001 - 冷加载失败要如实抛出
            raise
    context = _complete_worker_context(context, config, source)
    load_seconds = time.perf_counter() - started
    opponent = normalize_opponent(config["opponent"])
    cache = DefenderCache(context, opponent, config.get("scene_name") or DEFAULT_SCENE,
                          mode=config.get("mode"))
    _WORKER = {"context": context, "cache": cache, "inputs": {},
               "mode": config.get("mode"),
               "bans": lineup_mod._resolve_mode(config.get("mode"), config.get("bans"))[2],
               "stats": {"resource_loads": 1, "defender_builds": 1, "candidates_built": 0,
                         "seeds_run": 0, "pid": os.getpid(), "context_source": source,
                         "context_load_seconds": round(load_seconds, 4),
                         "init_seconds": round(time.perf_counter() - started, 4)}}
    r3_timing(stage="worker_init", source=source, seconds=round(load_seconds, 4),
              init_seconds=_WORKER["stats"]["init_seconds"])
    return _WORKER["stats"]


def prime_worker(context, cache, mode=None, bans=None):
    """就地登记已加载好的一份资源与敌方缓存（`workers=1` 时不重复加载 4 s 的资源）。"""
    global _WORKER
    _WORKER = {"context": context, "cache": cache, "inputs": {},
               "mode": mode if mode is not None else getattr(cache, "mode", None),
               "bans": lineup_mod._resolve_mode(mode, bans)[2],
               "stats": {"resource_loads": 0, "defender_builds": 0, "candidates_built": 0,
                         "seeds_run": 0, "pid": os.getpid(), "init_seconds": 0.0, "primed": True}}
    return _WORKER["stats"]


def worker_state():
    """当前 Worker 的常驻状态摘要（测试用：验证资源与敌方装配只在初始化时各做一次）。"""
    state = _WORKER.get("stats")
    return dict(state) if state else None


def worker_eval(job):
    """Worker 任务：一个候选的一批种子 → 逐场结果。

    `job = {"index", "code", "affix", "seeds"}`；返回 `{"index", "runs", "timings", "worker"}`。
    同一 Worker 里同一候选的装配结果会被复用（粗筛跑过的候选进精评时不再重复装配）。
    """
    if not _WORKER:
        raise RuntimeError("Worker 未初始化：请先调用 worker_init(config)")
    cache = _WORKER["cache"]
    inputs = _WORKER["inputs"]
    # 攻方档位（2026-12-07）：显式 > 攻方代码 a > 0，**不再**回落到 cache.affix（守阵档位）。
    # 缓存键用**解析出的生效值**，不再留 None 歧义：同一 Worker 里「没给」与「显式给代码档位」
    # 现在必然装配出同一份输入，键也必须相同，否则会白装配两遍。
    effective, _affix_source = lineup_mod.resolve_left_affix(
        explicit=job.get("affix"), code=job["code"])
    key = (job["code"], effective)
    started = time.perf_counter()
    seeds = list(job.get("seeds") or ())
    inp = inputs.get(key)
    build_seconds = 0.0
    error = None
    if inp is None:
        try:
            inp, _warnings = build_input(cache, job["code"], key[1],
                                         mode=_WORKER.get("mode"), bans=_WORKER.get("bans"))
        except Exception as exc:                      # noqa: BLE001 - 单套候选装配失败不能拖垮整批
            error = "装配失败：%s：%s" % (type(exc).__name__, exc)
        inputs[key] = inp
        if inp is not None:
            _WORKER["stats"]["candidates_built"] += 1
        build_seconds = time.perf_counter() - started
    if inp is None:
        return {"index": job["index"], "error": error,
                "runs": [{"seed": seed, "winner": None, "rounds": None, "reason": None,
                          "alive": None, "unsupported": 0, "unsupported_unique": 0,
                          "unsupported_samples": [], "max_round_hit": False, "error": error}
                         for seed in seeds],
                "timings": {"build_seconds": build_seconds, "run_seconds": 0.0},
                "worker": dict(_WORKER["stats"])}
    # 阶段二 A4：跨请求 LRU 命中则整批种子直接复用（逐场结果深拷贝返回，状态零串扰）。
    _lru_keys = [_sim_cache_key(cache, job["code"], key[1], s, job.get("max_rounds"), _WORKER.get("mode"), _WORKER.get("bans")) for s in seeds]
    _lru_vals = [_sim_cache_get(k) for k in _lru_keys]
    if seeds and all(v is not None for v in _lru_vals):
        return {"index": job["index"], "runs": _lru_vals, "timings": {"build_seconds": build_seconds, "run_seconds": 0.0}, "worker": dict(_WORKER["stats"]), "sim_cache_hit": True}
    run_started = time.perf_counter()
    # 任务级回合上限（Phase 2 fast 档快筛口径）：只临时改这份**已装配输入**的 scene.max_rounds，
    # 跑完立刻还原，所以同一 Worker 里同一候选进精评时仍是引擎默认口径。
    limit = job.get("max_rounds")
    scene = inp.get("scene") if isinstance(inp.get("scene"), dict) else {}
    saved = scene.get("max_rounds")
    if limit:
        scene["max_rounds"] = int(limit)
    try:
        runs = run_seeds(inp, seeds, cache.context["plugins"], max_rounds=limit)
    finally:
        if limit:
            if saved is None:
                scene.pop("max_rounds", None)
            else:
                scene["max_rounds"] = saved
    run_seconds = time.perf_counter() - run_started
    for _k, _v in zip(_lru_keys, runs):
        _sim_cache_put(_k, _v)
    _WORKER["stats"]["seeds_run"] += len(runs)
    return {"index": job["index"], "runs": runs,
            "timings": {"build_seconds": build_seconds, "run_seconds": run_seconds},
            "worker": dict(_WORKER["stats"])}


def worker_verify(job):
    """Worker 任务：对一套候选同时跑「完整 `pvp_input`」与「缓存装配」，逐场比对两条口径。

    返回 `{"index", "pvp_input_ok", "roundtrip_ok", "mismatch", "error", "build_seconds"}`；
    `mismatch` 为 None 表示胜负/回合/存活/`sources.defense_buff` 全部一致。
    """
    if not _WORKER:
        raise RuntimeError("Worker 未初始化：请先调用 worker_init(config)")
    cache = _WORKER["cache"]
    context = cache.context
    code = job["code"]
    affix = job.get("affix")
    started = time.perf_counter()
    # 攻方档位（2026-12-07）：显式 > 攻方代码 a > 0；旧实现在 affix 为 None 时偷用 cache.affix，
    # 会让「完整 pvp_input 口径」与「缓存装配口径」在攻方档位上一起错，复验反而看不出问题。
    effective, affix_source = lineup_mod.resolve_left_affix(explicit=affix, code=code)
    out = {"index": job["index"], "label": job.get("label"), "pvp_input_ok": False,
           "roundtrip_ok": roundtrip_ok(code), "mismatch": None, "error": None,
           "affix": effective, "affix_source": affix_source, "build_seconds": 0.0}
    # 作为**显式值**传给下游：不让 pvp_input 再走「读代码」的回落，两条口径才严格可比。
    left = {"affix": effective, "scene_plugins_off": [], "scene_plugins_add": []}
    try:
        full_inp, _warnings, _formation = lineup_mod.pvp_input(
            context["src"], code, context["roster"], cache.opponent, cache.scene_name,
            context["presets"], context["plugins"], None, context["handler_races"], left_spec=left,
            mode=_WORKER.get("mode"), bans=_WORKER.get("bans"))
    except Exception as exc:                          # noqa: BLE001 - 复验失败要如实记录
        out["error"] = "pvp_input 装配失败：%s：%s" % (type(exc).__name__, exc)
        return out
    out["pvp_input_ok"] = True
    try:
        with memoized_registry():
            # 显式传解析出的生效值（不是原始 affix=None）：让两条口径都按同一个档位装配。
            cached_inp, _warnings = _build_input(cache, code, effective,
                                                 mode=_WORKER.get("mode"),
                                                 bans=_WORKER.get("bans"))
    except Exception as exc:                          # noqa: BLE001
        out["error"] = "缓存装配失败：%s：%s" % (type(exc).__name__, exc)
        return out
    out["build_seconds"] = time.perf_counter() - started
    seeds = list(job.get("seeds") or ())
    full_runs = run_seeds(full_inp, seeds, context["plugins"])
    cached_runs = run_seeds(cached_inp, seeds, context["plugins"])
    for expected, actual in zip(full_runs, cached_runs):
        for key in ("seed", "winner", "rounds", "alive", "error"):
            if expected.get(key) != actual.get(key):
                out["mismatch"] = {"seed": expected.get("seed"), "field": key,
                                   "pvp_input": expected.get(key), "cached": actual.get(key)}
                return out
    if len(full_runs) != len(cached_runs):
        out["mismatch"] = {"field": "场次数", "pvp_input": len(full_runs),
                           "cached": len(cached_runs)}
        return out
    defense_full = (full_inp.get("sources") or {}).get("defense_buff")
    defense_cached = (cached_inp.get("sources") or {}).get("defense_buff")
    if defense_full != defense_cached:
        out["mismatch"] = {"field": "sources.defense_buff", "pvp_input": defense_full,
                           "cached": defense_cached}
    out["defense_buff"] = defense_full
    return out


def roundtrip_ok(code):
    """阵型代码 `decode(encode(x)) == x`（复验用；生成器里有同名实现，这里避免跨模块依赖）。"""
    try:
        return encode(decode(code)) == code
    except Exception:                                 # noqa: BLE001 - 解不开就是不合格
        return False


def _merge_runs_by_seed(existing, extra):
    """逐场结果按 `seed` 去重合并（升序）；同一颗种子后到的结果覆盖先到的。

    R3-1-4：旧实现是 `list.extend`，一旦同一候选在不同阶段被请求到同一颗种子（holdout 与
    模板/人工基线重叠时完全可能），同一场就会被计两次、胜率分母被悄悄放大。这里按 seed
    去重，既保住「复用不重复计场次」，也让合并顺序与「一次性跑完全部种子」逐字段一致。
    """
    by_seed = {}
    for row in list(existing or ()) + list(extra or ()):
        if not isinstance(row, dict):
            continue
        seed = row.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            continue
        by_seed[seed] = row
    if not by_seed:
        return list(existing or ())
    return [by_seed[seed] for seed in sorted(by_seed)]


class EvalPool(object):
    """**一次进程池、多阶段复用**：粗筛 → 搜索轮次 → 精评 → holdout → 人工基线 → 复验。

    与「每个阶段各开一次 JobRunner」的唯一区别是 **整条推荐流程只 spawn 一次 Worker**：
    每个 Worker 的资源加载（约 4–7 s）、敌方装配（约 0.3–0.5 s）与已装配候选输入跨阶段全部复用。
    实测本机（32 线程）16 个 Worker 冷启动约 16 s，若每个阶段各开一次会重复付 2–4 次。

    用法：
        with EvalPool(config, workers) as pool:
            pool.use_context(context, cache)
            pool.evaluate(jobs, stage="coarse")
            ...
            pool.run(verify_jobs, target=worker_verify)
    统计累积在 `replies`（index → 逐场结果），与 JobRunner 的逐场结果逐字段一致。
    """

    def __init__(self, config, workers=1):
        self.runner = JobRunner(config, workers)
        self.workers = self.runner.workers
        self.in_process = self.runner.in_process
        self.workers_seen = {}
        self.replies = {}
        self.stage_seconds = {}

    def prepare(self):
        """**提前**建进程池，不等第一批任务。

        R2-REC-1（2026-12-05）：旧口径下「主进程加载资源」与「每个 worker 各加载一次」是
        **串行**两段（主进程要先把候选算完才建池）。提前建池后两段完全重叠。
        R3-1（2026-12-05）：多进程路径在 `share_context()` 之后建池，worker 直接从共享内存
        还原上下文（约 0.17 s），不再各自重读磁盘/重解析 SWF；workers=1 时什么都不做。
        """
        return self.runner.prepare()

    def share_context(self, context):
        """把已加载的上下文交给 worker 池（多进程：共享内存；单进程：就地登记）。"""
        self.runner.share_context(context)
        return self

    def __enter__(self):
        self.runner.__enter__()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        self.runner.close()

    def use_context(self, context, cache, mode=None, bans=None):
        self.runner.use_context(context, cache, mode=mode, bans=bans)
        return self

    def run(self, jobs, target=None):
        """原样跑一批任务（返回 reply 列表；复验等需要 reply 级字段时用它）。"""
        return self.runner.run(list(jobs or ()), target=target)

    def evaluate(self, jobs, target=None, stage=None):
        """跑一批评估任务并**累积**逐场结果：返回 {index: reply}，结果留在 `replies` 里。"""
        jobs = list(jobs or ())
        started = time.perf_counter()
        replies = self.runner.run(jobs, target=target)
        if stage:
            self.stage_seconds[stage] = self.stage_seconds.get(stage, 0.0) + (
                time.perf_counter() - started)
        out = {}
        for reply in replies:
            index = reply.get("index")
            self._note_worker(reply.get("worker") or {})
            if reply.get("worker"):
                # R3-1：按 seed 去重合并——同一候选跨阶段重复请求同一颗种子时不会重复计场次。
                self.replies[index] = _merge_runs_by_seed(self.replies.get(index),
                                                          reply.get("runs"))
            out[index] = reply
        return out

    def runs_of(self, index):
        """某个候选跨阶段累计的逐场结果（粗筛 + 精评追加）。"""
        return list(self.replies.get(index) or ())

    def _note_worker(self, stats):
        pid = stats.get("pid") if isinstance(stats, dict) else None
        if pid is not None:
            self.workers_seen[pid] = dict(stats)

    def upsert_worker(self, stats):
        """把就地执行路径（workers=1）的 Worker 统计也记进来。"""
        self._note_worker(stats or {})

    def worker_summary(self):
        """报告用：Worker 进程数、资源加载次数、敌方装配次数、已装配候选数。"""
        seen = self.workers_seen
        return {"workers": self.workers, "worker_processes": len(seen) or 1,
                "resource_loads": sum(1 for item in seen.values() if item.get("resource_loads")),
                "defender_builds": sum(1 for item in seen.values() if item.get("defender_builds")),
                "candidates_built": sum(int(item.get("candidates_built") or 0)
                                        for item in seen.values()),
                # R2-REC-1：进程池**只建一次**的可审计证据（EvalPool 贯穿粗筛/搜索/精评/
                # 定序/holdout/基线/复验全部阶段复用，不再每阶段新建池）
                "pool_builds": int(self.runner.pool_builds),
                "pool_prepared": bool(self.runner.prepared),
                "in_process": bool(self.in_process),
                # R3-1：上下文加载 / 共享内存 / 进程池就绪的可审计证据
                "shm_enabled": bool(self.runner.shm_enabled),
                "shm_bytes": int((self.runner.shm_info or {}).get("bytes") or 0),
                "shm_seconds": float((self.runner.shm_info or {}).get("seconds") or 0.0),
                "pool_init_seconds": self.runner.first_result_seconds,
                "worker_init_seconds_max": max(
                    [float(item.get("init_seconds") or 0.0)
                     for item in seen.values()] or [0.0]),
                "context_sources": sorted(set(str(item.get("context_source") or "unknown")
                                             for item in seen.values())),
                # R3-1-4：holdout/基线/模板评估里重复 (code, affix, seed) 的复用场次数
                "memo_reused_seeds": int(self.runner.memo_seeds_reused),
                "stage_seconds": dict((key, round(value, 3))
                                      for key, value in self.stage_seconds.items())}


class JobRunner(object):
    """统一的跑批入口：`workers=1` 就地串行，`workers>1` 走 spawn 进程池（同一条代码路径）。

    两种模式的差别只有「谁来调 `worker_eval`」，因此相同候选 + 相同种子集必然得到**完全相同**的
    逐场结果（统计在父进程统一做，见 `aggregate_runs`）。
    """

    def __init__(self, config, workers=1):
        self.config = dict(config or {})
        self.workers = max(1, int(workers or 1))
        self._pool = None
        self.in_process = self.workers <= 1
        #: R2-REC-1：进程池实际创建次数。整条推荐流程必须**恰好 1 次**（0 = 就地串行或没跑过），
        #: 这个计数是「没有多余冷启动」的可审计证据（`evaluation.pool_builds`）。
        self.pool_builds = 0
        self.prepared = False
        #: R3-1：共享内存上下文（主进程持有句柄；close() 里 close+unlink，绝不泄漏命名段）。
        self._shm = None
        self.shm_info = None
        self.shm_enabled = False
        #: R3-1：从建池到**第一个结果返回**的墙钟（`evaluation.pool_init_seconds` 口径）。
        self._pool_started_at = None
        self.first_result_seconds = None
        #: R3-1-4：同一次推荐内 (code, affix, max_rounds, seed) → 逐场结果的复用索引。
        self._run_memo = {}
        self.memo_seeds_reused = 0
        self._lru_prefix = self._build_lru_prefix(self.config)

    @staticmethod
    def _build_lru_prefix(config):
        """主进程侧跨请求 LRU 缓存前缀（多进程下同样命中，不再局限子进程内存）。"""
        cfg = config or {}
        opp_raw = cfg.get("opponent")
        if not opp_raw:
            return None
        try:
            opp = normalize_opponent(opp_raw)
        except Exception:                              # noqa: BLE001
            opp = opp_raw if isinstance(opp_raw, dict) else {}
        try:
            enemy_sig = str(opp.get("uid") or "") + ":" + str(opp.get("defense_buff") or "") + ":" + hashlib.md5(
                json.dumps(opp.get("cf") or {}, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()[:12]
        except Exception:                              # noqa: BLE001
            return None
        try:
            bans_obj = lineup_mod._resolve_mode(cfg.get("mode"), cfg.get("bans"))[2]
            bans_sig = str(bans_obj.to_dict()) if hasattr(bans_obj, "to_dict") else str(bans_obj or "")
        except Exception:                              # noqa: BLE001
            bans_sig = str(cfg.get("bans") or "")
        scene_name = str(cfg.get("scene_name") or DEFAULT_SCENE)
        mode_str = str(cfg.get("mode") or "")
        return (SIM_CACHE_VERSION, enemy_sig, scene_name, mode_str, bans_sig)

    def _lru_key(self, base, seed):
        prefix = self._lru_prefix
        if prefix is None:
            return None
        code, effective, limit = base
        try:
            aff = int(effective or 0)
        except Exception:                              # noqa: BLE001
            aff = 0
        return (prefix[0], code, aff, prefix[1], 0, prefix[2], prefix[3], prefix[4],
                int(seed), None if limit is None else int(limit))

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        """关闭进程池并释放共享内存块（正常结束/异常中断/多次建池都必须能安全收尾）。"""
        if self._pool is not None:
            try:
                self._pool.shutdown(wait=True)
            except Exception:                          # noqa: BLE001 - 收尾不能抛
                pass
            self._pool = None
        if self._shm is not None:
            release_shared_memory(self._shm)
            self._shm = None
        self.shm_info = None
        self.shm_enabled = False

    def use_context(self, context, cache, mode=None, bans=None):
        """把父进程已经加载好的资源与敌方缓存交给就地执行路径（`workers=1` 时不重复加载）。"""
        if self.in_process:
            prime_worker(context, cache, mode=mode, bans=bans)
        return self

    def share_context(self, context):
        """把上下文写进共享内存供各 worker 还原（R3-1）。

        失败（shared_memory 不可用/序列化异常/内存不足）时静默降级：不设 `config["shm"]`，
        worker 走 `load_context`（磁盘快照命中时约 0.2 s）。
        `workers=1` 时不写共享内存（就地复用父进程对象）。
        """
        if self.in_process or self._shm is not None:
            return False
        block, info = share_context_to_memory(context)
        if block is None or not info:
            self.shm_enabled = False
            return False
        self._shm = block
        self.shm_info = dict(info)
        self.shm_enabled = True
        self.config["shm"] = dict(info)
        r3_timing(stage="shm_share", seconds=info.get("seconds"),
                  bytes=info.get("bytes"), name=info.get("name"))
        return True

    def prepare(self):
        """提前建池（R2-REC-1）：worker 在第一批任务到来前就开始还原上下文。

        只对多进程路径有效；`workers=1` 时返回 False（就地执行不需要池）。
        重复调用是幂等的（`_ensure_pool` 命中已建好的池，`pool_builds` 不会 +1）。
        """
        if self.in_process:
            return False
        self._ensure_pool()
        self.prepared = True
        return True

    def _ensure_pool(self):
        if self._pool is not None:
            return self._pool
        import multiprocessing

        context = multiprocessing.get_context("spawn")     # Windows 默认就是 spawn，写死保证跨平台一致
        self._pool_started_at = time.perf_counter()
        self._pool = ProcessPoolExecutor(max_workers=self.workers, mp_context=context,
                                         initializer=worker_init, initargs=(self.config,))
        self.pool_builds += 1
        return self._pool

    def run(self, jobs, target=None):
        """跑一批任务；`target` 默认 `worker_eval`（复验时传 `worker_verify`）。

        R3-1-4：`worker_eval` 路径带**逐场结果复用**——同一 `(code, affix, max_rounds)` 在
        同一颗种子上重复请求时直接返回上次的结果（holdout / 纯模板基线 / 人工基线之间高度重叠），
        只把真正缺失的种子发给 worker。`worker_verify` 不复用（它跑两种口径，语义不同）。
        """
        jobs = list(jobs or ())
        if not jobs:
            return []
        target = target or worker_eval
        if self.in_process:
            if not _WORKER:
                worker_init(self.config)
            if target is worker_eval:
                replies = self._run_memoized_inprocess(jobs)
            else:
                replies = [target(job) for job in jobs]
        elif target is worker_eval:
            replies = self._run_memoized(jobs)
        else:
            replies = list(self._ensure_pool().map(target, jobs, chunksize=1))
        if self.first_result_seconds is None and self._pool_started_at is not None:
            self.first_result_seconds = round(time.perf_counter() - self._pool_started_at, 4)
            r3_timing(stage="pool_first_result", seconds=self.first_result_seconds,
                      workers=self.workers, shm=self.shm_enabled)
        return replies

    @staticmethod
    def _job_memo_key(job):
        """逐场结果复用的键 = (代码, **生效**攻方档位, 回合上限)。

        2026-12-07：档位键不再留 None 歧义——`affix=None` 与「显式给出代码里的那个档位」
        装配出的输入逐字段相同（见 `_build_input` 的解析优先级），键也必须相同，否则同一套
        输入会在 holdout / 基线之间被重复跑一遍。解析失败时退回原值（让真正的报错发生在装配阶段）。
        """
        affix = job.get("affix")
        limit = job.get("max_rounds")
        try:
            effective, _source = lineup_mod.resolve_left_affix(
                explicit=affix, code=job.get("code"))
        except Exception:                            # noqa: BLE001 - 非法值交给装配阶段报中文错
            effective = affix
        return (job.get("code"), effective,
                None if limit is None else int(limit))

    def _run_memoized_inprocess(self, jobs):
        """就地执行路径的同一套逐场复用（workers=1 也享受 holdout/基线的复用收益）。

        与多进程路径共用 `_run_memo`：同一 `(code, affix, max_rounds, seed)` 只真正跑一次，
        返回结构与多进程路径一致（runs/timings/worker），statistics 与「全跑一遍」逐字段相同。
        """
        out = []
        for job in jobs:
            base = self._job_memo_key(job)
            seeds = [int(seed) for seed in (job.get("seeds") or ())]
            missing = [seed for seed in seeds if (base, seed) not in self._run_memo]
            reply = None
            if missing:
                request = dict(job)
                request["seeds"] = missing
                reply = worker_eval(request)
                fresh = {}
                for run in reply.get("runs") or ():
                    seed = run.get("seed")
                    if isinstance(seed, bool) or not isinstance(seed, int):
                        continue
                    fresh[seed] = run
                for seed in missing:
                    if seed in fresh:
                        self._run_memo[(base, seed)] = fresh[seed]
            runs = []
            for seed in seeds:
                cached = self._run_memo.get((base, seed))
                if cached is None:
                    continue
                runs.append(cached)
            self.memo_seeds_reused += max(0, len(seeds) - len(missing))
            worker_stats = dict(reply.get("worker") or {}) if reply else (
                worker_state() or {"pid": os.getpid(), "reused": True})
            timings = dict(reply.get("timings") or {}) if reply else {}
            timings.setdefault("build_seconds", 0.0)
            timings.setdefault("run_seconds", 0.0)
            # 装配失败时 worker 会把中文原因放在 reply["error"]，这里必须原样带回
            # （聚合/报告靠它统计「装配失败」而不是静默当成 0 胜）。
            item = {"index": job.get("index"), "runs": runs, "timings": timings,
                    "worker": worker_stats,
                    "reused_seeds": len(seeds) - len(missing)}
            error = (reply or {}).get("error")
            if error:
                item["error"] = error
            out.append(item)
        return out

    def _run_memoized(self, jobs):
        """按 `(code, affix, max_rounds, seed)` 复用逐场结果后，只把缺失种子发给 worker。

        返回值与直接 `pool.map(worker_eval, jobs)` 的逐条 reply **逐字段同构**
        （index/runs/timings/worker）；全命中时不发任务、`worker` 里带 reused 标记，
        仍然让 `EvalPool.evaluate` 把 runs 记进累计结果（否则复用路径会丢统计）。
        """
        plans = []
        requests = []
        for job in jobs:
            base = self._job_memo_key(job)
            seeds = [int(seed) for seed in (job.get("seeds") or ())]
            missing = []
            for seed in seeds:
                if (base, seed) in self._run_memo:
                    continue
                lkey = self._lru_key(base, seed)
                hit = _sim_cache_get(lkey) if lkey is not None else None
                if hit is not None:
                    self._run_memo[(base, seed)] = hit
                else:
                    missing.append(seed)
            plans.append((job, seeds, missing))
            if missing:
                request = dict(job)
                request["seeds"] = missing
                requests.append(request)
        replies = (list(self._ensure_pool().map(worker_eval, requests, chunksize=1))
                   if requests else [])
        fresh = {}
        fresh_replies = {}
        for reply in replies:
            fresh_replies[reply.get("index")] = reply
            for run in reply.get("runs") or ():
                seed = run.get("seed")
                if isinstance(seed, bool) or not isinstance(seed, int):
                    continue
                fresh[(reply.get("index"), seed)] = run
        out = []
        for job, seeds, missing in plans:
            base = self._job_memo_key(job)
            by_index = {}
            for seed in missing:
                run = fresh.get((job.get("index"), seed))
                if run is None:
                    continue
                self._run_memo[(base, seed)] = run
                if not run.get("error"):
                    lkey = self._lru_key(base, seed)
                    if lkey is not None:
                        _sim_cache_put(lkey, run)
                by_index[seed] = run
            runs = []
            for seed in seeds:
                cached = self._run_memo.get((base, seed))
                if cached is None:
                    continue
                if seed not in by_index:
                    self.memo_seeds_reused += 1
                runs.append(cached)
            # 保留**真实** worker 统计（pid/资源加载/已装配候选数）：全命中时没有新回包，
            # 用占位 worker 只为让 EvalPool.evaluate 仍把复用的逐场结果记进累计统计。
            source_reply = fresh_replies.get(job.get("index")) or {}
            worker_stats = source_reply.get("worker") or {"pid": None, "reused": True}
            timings = dict(source_reply.get("timings") or {})
            timings.setdefault("build_seconds", 0.0)
            timings.setdefault("run_seconds", 0.0)
            item = {"index": job.get("index"), "runs": runs,
                    "timings": timings, "worker": worker_stats,
                    "reused_seeds": len(seeds) - len(missing)}
            error = source_reply.get("error")
            if error:
                item["error"] = error
            out.append(item)
        return out


# ---------------------------------------------------------------- 跨请求模拟结果 LRU 缓存（阶段二 A4）
 
 #: 引擎语义签名版本：引擎/关键口径变更时递增，旧缓存键自动失效。
SIM_CACHE_VERSION = 1
SIM_CACHE_MAXSIZE = 20000
 
from collections import OrderedDict as _OrderedDict
 
_SIM_LRU = _OrderedDict()
_SIM_LRU_HITS = [0]
 
 
def _sim_cache_key(cache, code, affix, seed, max_rounds, mode, bans):
     try:
         enemy_affix = int(getattr(cache, 'affix', 0) or 0)
     except Exception:
         enemy_affix = 0
     enemy_sig = ''
     try:
         opp = getattr(cache, 'opponent', None) or {}
         enemy_sig = str(opp.get('uid') or '') + ':' + hashlib.md5(json.dumps(opp.get('cf') or {}, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:12]
     except Exception:
         enemy_sig = ''
     bans_sig = ''
     try:
         bans_sig = str(bans.to_dict()) if bans is not None and hasattr(bans, 'to_dict') else str(bans or '')
     except Exception:
         bans_sig = ''
     return (SIM_CACHE_VERSION, code, int(affix or 0), enemy_sig, enemy_affix,
             str(getattr(cache, 'scene_name', '') or ''), str(mode or ''), bans_sig,
             int(seed), None if max_rounds is None else int(max_rounds))
 
 
def _sim_cache_get(key):
     value = _SIM_LRU.get(key)
     if value is not None:
         _SIM_LRU.move_to_end(key)
         _SIM_LRU_HITS[0] += 1
         return copy.deepcopy(value)
     return None
 
 
def _sim_cache_put(key, value):
     _SIM_LRU[key] = copy.deepcopy(value)
     _SIM_LRU.move_to_end(key)
     while len(_SIM_LRU) > SIM_CACHE_MAXSIZE:
         _SIM_LRU.popitem(last=False)
 
 
def clear_sim_cache():
     _SIM_LRU.clear()
     _SIM_LRU_HITS[0] = 0
 
 
def sim_cache_info():
     return {'size': len(_SIM_LRU), 'maxsize': SIM_CACHE_MAXSIZE, 'hits': int(_SIM_LRU_HITS[0]), 'version': SIM_CACHE_VERSION}
