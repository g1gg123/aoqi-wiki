# -*- coding: utf-8 -*-
"""Phase 1 候选生成器：模板库驱动（本人常用模板 + 高分守阵迁移），100% 合法才收。

两个来源
--------
- **来源 A（本人常用主力模板）**：外部文件（每行一个 `AQ…LEGEND` 阵型代码，或 JSON 数组/对象）
  或直接传入的代码列表。解不开、含未拥有精灵、结构非法的模板**逐条记录跳过原因**，不崩；
  能安全修复的（英雄技/通灵技/元能技换了授予者、皮肤号归本体）按背包修好再用。
- **来源 B（高分守阵迁移库）**：扫描 `capture/` 下全部已抓取的排位/竞技场守阵（约 184 条），
  抽阵容骨架（站位、契约/召唤、同格携带、英雄技、通灵技、元能技），对照 `output/roster.json`
  （皮肤按本体归并，优先最高战力实例）映射成我方阵容；缺 1–2 只时用同职责/同系/已拥有的本体替换，
  并自动补全能合法授予的英雄技/通灵技；元能技与契约关系只在合法时保留。

合法性门禁
----------
每套候选都要过 `lineup._validate_decoded_formation`（与 `pvp_input` 的**第一道**校验同一套规则：
图鉴编号、本体去重、6+1 / 5+1、授予者资格、契约/召唤/星轮配额、英雄技/通灵技/元素技合法…），
再过 `formation_code.decode(encode(x)) == x` 往返校验，最后按规范阵容签名去重。
"""
import json
import math
import os
import re

from aoqi_client.formation_code import (FormationCodeError, base_race_of, build_slots, decode,
                                        encode, game_encode, game_parse, independent_instance_ids,
                                        pets_by_base, race_info, to_game)

from . import lineup as lineup_mod

#: 三档预算（时间目标：fast 20–30 s、standard ≤2–2.5 min、deep 5–8 min）
#: Phase 2 起 fast 只粗筛 28 套（搜索再补 ~12 套定向变异），standard/deep 把精评提到 Top 20。
#: fast 档另外把回合上限压到 10（快筛口径：10 回合内没打完按「打满回合」计惩罚），
#: 这样 20 回合僵局那种「一场 3 s」的长尾不会把 20–30 s 的目标预算吃掉；standard/deep 用引擎默认 20。
PRESETS = {
    # fast（Round 2 / R2-B1 调优）：精评从 6 颗提到 8 颗——6 颗时 wilson 下界只有
    # 0/0.031/0.097/0.188/0.300/0.436/0.610/1.0 这几个离散值，3/6 与 4/6 一步就是 16.7pp，
    # 「精评运气好」的候选很容易被排到前面（Round 2 实测 ranked fast 有一条 3/6 含 1 场僵局
    # 的候选把 holdout 50% 的那套挤到第 4）；提到 8 颗后步长 0.0849，且 6 套 × 8 颗共 48 场
    # 与旧口径（6 套 × 6 颗 = 36 场）同一量级，本机实测 ranked 档总耗时反降（粗筛 18 套
    # 的 3 种子结果全部复用为精评的第一批）。
    # 再给 Top 4 套补 4 颗**搜索期之后**的定序种子：只影响排序，不进 holdout、不改展示集合，
    # 把「最强 3 套」的选择从 8 颗摊到 12 颗（Wilson 步长 2.5pp 量级）。
    # REC-3-3（2026-12-05）：fast 档回合上限 10 → 15。
    # 依据：引擎在打满回合时直接判挑战方负（`engine.py` 的 max_rounds 分支），而 `run_seeds`
    # 还会把 `max_round_hit` 记成一场僵局，于是「第 10 回合本来能赢」的候选被**双重扣分**
    # （判负 + 僵局惩罚），形成假僵局。真机 PVP 常见 12–15 回合分胜负，引擎默认是 20；
    # 15 是本机实测（改前粗筛 19.2 s / 改后 21 s 量级）与「不漏掉第 11–15 回合的胜利」的折中。
    "fast": {"max_candidates": 18, "coarse_seeds": 3, "fine_top_k": 6, "fine_seeds": 8,
             "max_rounds": 15, "refine_top_k": 4, "refine_seeds": 4, "refill_seeds": 2},
    "standard": {"max_candidates": 90, "coarse_seeds": 3, "fine_top_k": 20, "fine_seeds": 30,
                 "max_rounds": None, "refine_top_k": 5, "refine_seeds": 30, "refill_seeds": 2},
    "deep": {"max_candidates": 120, "coarse_seeds": 5, "fine_top_k": 20, "fine_seeds": 30,
             "max_rounds": None, "refine_top_k": 8, "refine_seeds": 30, "refill_seeds": 2},
}
PRESET_NAMES = ("fast", "standard", "deep")

#: 英雄技优先级（capture 里出现频率最高的前几条；没有采集数据时的兜底顺序）
HERO_PRIORITY = (307605, 307616, 307690, 307686, 307502, 307434)

#: 阵型代码里的格子编号 0–8、游戏默认阵型模板 id（与 `formation_code.GAME_DEFAULT_FORMATION_ID` 一致）
DEFAULT_FORMATION_ID = 17
SLOT_COUNT = 9

#: 允许的降级顺序（校验失败时逐项去掉可选部件再试）：(字段, 报错关键词, 人读标签, 要剔除的关联种类)
#: `links` 表示从候选阵容的 `links` 里挑出指定 `kind` 的关联去掉；其余字段直接清空。
REPAIR_ORDER = (
    ("transforms", ("元能技", "元素技", "赋能技", "幻元技", "转换技"), "元能技/幻元技", ()),
    ("links", ("携带",), "同格携带（神使/天觉/书灵）", ("神使",)),
    ("links", ("召唤表", "召唤关系"), "契约/召唤", ("契约", "召唤")),
    ("hero", ("英雄技",), "英雄技", ()),
)

_CODE_LINE = re.compile(r"^\s*(AQ[A-Za-z0-9+/=]+LEGEND)\s*$")


#: 本人模板补位保留席（REC-2-1，2026-12-05）：守阵迁移会把 `max_candidates` 占满，
#: 于是「欠编模板补位到 main_limit」这条路径在 fast 档上永远排不上（实测 squeeas 场
#: `underfull.template=8 / backfilled=0`，本人模板 0 套进池）。这里给模板补位留固定席位，
#: 在守阵迁移**之前**先补，保证「我常用的阵」不会因为守阵库够多而被整体挤掉。
TEMPLATE_BACKFILL_RESERVE = 2

#: R2-REC-2（2026-12-05）：高价值新核心注入的判据（全部只看**静态官方数据 + 守阵库统计**，
#: 不参与任何胜率计算）：我方已拥有、阶位 >= 7（灵初 SP 及以上）且在守阵库里高频出场
#: （出场率 >= 15% **或** 出场 >= 15 条守阵），但候选池里**一次都没出现**的本体，
#: 按「守阵出场次数 → 战力」降序补 1~2 套满编候选（放在候选列表最前，粗筛前块一定覆盖到）。
#: 现实例子：`7722 圣冕黄金·龙尊`（皮肤 7736）今日 184 条守阵里出场 39 次（21.2%），
#: 但「战报只赢过 1 场」这条来源约束会让它进不了候选池。
META_CORE_TIER = 7
META_CORE_MIN_COUNT = 15
META_CORE_MIN_RATE = 0.15
META_CORE_MAX_INJECT = 2
#: 候选池小于这个数时不注入（避免把 `max_candidates=1/2` 的极小预算场景挤掉正常候选）
META_CORE_MIN_POOL = 4
#: 单次注入最多尝试几个（格位 × 基础候选）组合：防止守阵库很大时在注入上耗掉候选生成预算
META_CORE_MAX_ATTEMPTS = 8
#: 每个核心自己的尝试上限（超出就换下一个核心，避免一个「换进去就不合法」的核心吃光全局配额）
META_CORE_ATTEMPTS_PER_CORE = 6
#: 为「稀缺核心」保留的代表数上限：只给最容易在截断/早停里丢掉的 1~2 个核心保代表，
#: 不能把所有含高阶核心的候选都算进前块（那会让分块早停失效）。
META_CORE_COVER_LIMIT = 2

def resolve_params(preset="standard", **overrides):
    """预算档位 + 单项覆写 → 参数 dict（非法值抛 ValueError，中文原因）。"""
    if preset not in PRESETS:
        raise ValueError("预算档位只能是：%s（收到 %r）" % ("、".join(PRESET_NAMES), preset))
    params = dict(PRESETS[preset])
    params["preset"] = preset
    params.setdefault("seed_base", 0)
    params.setdefault("top", 10)
    aliases = {"max_candidates": "max_candidates", "coarse_seeds": "coarse_seeds",
               "fine_top_k": "fine_top_k", "fine_seeds": "fine_seeds", "seed_base": "seed_base",
               "top": "top", "max_rounds": "max_rounds", "refine_top_k": "refine_top_k",
               "refine_seeds": "refine_seeds", "refill_seeds": "refill_seeds"}
    for key, target in aliases.items():
        value = overrides.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("%s 应为整数（收到 %r）" % (key, value))
        params[target] = value
    if params["max_candidates"] < 1:
        raise ValueError("max_candidates 至少为 1（收到 %d）" % params["max_candidates"])
    if params["coarse_seeds"] < 1:
        raise ValueError("coarse_seeds 至少为 1（收到 %d）" % params["coarse_seeds"])
    if params["fine_seeds"] < params["coarse_seeds"]:
        raise ValueError("fine_seeds（%d）不能小于 coarse_seeds（%d）"
                         % (params["fine_seeds"], params["coarse_seeds"]))
    if params["fine_top_k"] < 0:
        raise ValueError("fine_top_k 不能为负数（收到 %d）" % params["fine_top_k"])
    rounds = params.get("max_rounds")
    if rounds is not None and (isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1):
        raise ValueError("max_rounds 应为正整数或 None（收到 %r）" % (rounds,))
    for key in ("refine_top_k", "refine_seeds", "refill_seeds"):
        value = params.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            raise ValueError("%s 应为非负整数（收到 %r）" % (key, value))
    params["fine_top_k"] = min(params["fine_top_k"], params["max_candidates"])
    params["top"] = max(1, min(int(params["top"]), params["fine_top_k"] or 1))
    return params


def seeds_of(params):
    """两阶段种子：粗筛 `[base, base+coarse)`，精评只补 `[base+coarse, base+fine)`（互不重复）。"""
    base = int(params.get("seed_base") or 0)
    coarse = int(params["coarse_seeds"])
    fine = int(params["fine_seeds"])
    stage1 = list(range(base, base + coarse))
    stage2 = list(range(base + coarse, base + fine))
    return stage1, stage2


def seeds_refine(params):
    """定序补种子：只给精评 Top refine_top_k 套补 [base+fine, base+fine+refine)（默认空）。

    Phase 2 标准/深度档在精评之后再加这一轮，专门压低「Top 3 边界」的选择偏差：
    精评 20–30 种子里，真实胜率 0.88 的方案有一定概率报到 30/30，从而被误排到更强的模板前面；
    给 Top 5 再补 30 颗种子后，这类误判基本消失（实测见验收报告）。
    """
    base = int(params.get("seed_base") or 0)
    fine = int(params["fine_seeds"])
    count = int(params.get("refine_seeds") or 0)
    if count <= 0:
        return []
    return list(range(base + fine, base + fine + count))


#: 不确定性补种（REC-3-3，2026-12-05）：粗筛只有 3 颗种子时 `wilson_lower` 只有 4 个离散值，
#: 「1/3 或 2/3」这种高方差结果既可能是强阵被种子拖累、也可能是弱阵运气好。给这类**位于晋级
#: 边界附近**的候选补跑固定的几颗种子再定去留，显著降低 3 种子随机误杀强阵的概率。
#:
#: 硬约束（单测锁定）：
#: 1. 补种子**只来自 `seeds_refill()`**，与 worker 数完全无关（谁跑都一样）；
#: 2. 顺序固定：按 `(wilson_upper 降序, index 升序)` 取前 `REFILL_MAX` 套，绝不依赖池序；
#: 3. 补种子区间与 holdout **严格不交**（`recommend.seed_sets` 已保证搜索期区间不碰 holdout，
#:    这里再用 `refill_seeds` 的起点把区间推到 holdout 之前；有交集直接抛 ValueError）。
REFILL_TOP_RATIO = 0.5      # 「晋级边界附近」= 精评入选数 × 该比例（向上取整，至少 1 套）
REFILL_MAX = 6             # 单次补种最多几套（防止粗筛耗时翻倍）
REFILL_SEEDS = 2           # 每套补几颗种子


def seeds_refill(params):
    """不确定性补种的固定种子集：紧接搜索期区间之后，长度 `REFILL_SEEDS`。

    与 `seeds_of` 的粗筛/精评区间**不重叠**，且落在 `seed_base + fine + refine` 之后，
    因此不会与「精评补种子」混淆；调用方还要保证它与 holdout 不相交（见 `recommend`）。
    """
    base = int(params.get("seed_base") or 0)
    fine = int(params["fine_seeds"])
    refine = int(params.get("refine_seeds") or 0)
    raw = params.get("refill_seeds", REFILL_SEEDS)
    count = REFILL_SEEDS if raw is None else int(raw)
    if count <= 0:
        return []
    return list(range(base + fine + refine, base + fine + refine + count))


def refill_targets(rows, fine_top_k, ratio=REFILL_TOP_RATIO, limit=REFILL_MAX):
    """粗筛结果 → 需要补种的候选（确定性顺序，返回 row 列表）。

    入选条件：`0 < wins < total`（1/3 或 2/3 这类高方差边界）且位于晋级边界附近
    （按 `wilson_upper` 降序取前 `max(1, ceil(fine_top_k × ratio))` 套，再截到 `limit`）。
    完全确定的结果（全胜/全负）不补种——它们的 Wilson 下界已经不含运气成分。
    """
    valid = [row for row in (rows or ()) if (row.get("stats") or {}).get("valid")]
    border = [row for row in valid
              if 0 < int((row.get("stats") or {}).get("wins") or 0)
              < int((row.get("stats") or {}).get("total") or 0)]
    if not border:
        return []
    limit_k = max(0, int(fine_top_k or 0))
    if limit_k <= 0:
        return []                       # 没有精评席位就没有「晋级边界」，不补种
    quota = max(1, int(math.ceil(limit_k * float(ratio or 0.0))))
    border.sort(key=lambda row: (-float((row.get("stats") or {}).get("wilson_upper") or 0.0),
                                 int(row.get("index") or 0)))
    return border[:min(int(limit), quota)]


def merge_runs(existing, extra):
    """把补种的逐场结果并进已有结果：按 seed 去重（后到的覆盖），并按 seed 升序排列。

    去重是为了「同一颗种子不重复计场次」；排序保证 `aggregate_runs` 的输入顺序与
    「一次性跑完全部种子」时**逐字段相同**（排序稳定、不引入随机）。
    """
    by_seed = {}
    for row in list(existing or ()) + list(extra or ()):
        if not isinstance(row, dict):
            continue
        by_seed[int(row.get("seed") or 0)] = row
    return [by_seed[seed] for seed in sorted(by_seed)]

# ---------------------------------------------------------------- 阵型代码

def _free_link_slot(main_races, used_link_slots, owner_slot):
    """给「契约/召唤」找一个空着的独立格（0–8）：既不是主精灵格，也没被别的关联占用。

    优先顺序：主人格之后的格 → 主人格之前的格（0 号格优先被填满，与游戏九宫格从上到下一致）；
    同一个输入必然得到同一个格号，因此生成结果**确定可复现**。没有空位返回 None。
    """
    taken = set(main_races) | set(used_link_slots) | {owner_slot}
    for slot in list(range(int(owner_slot) + 1, SLOT_COUNT)) + list(range(0, int(owner_slot))):
        if slot not in taken:
            return slot
    return None


def code_from_lineup(mains, links=(), hero=None, psychic=None, transforms=(), affix=0,
                     formation_id=DEFAULT_FORMATION_ID, version=0):
    """阵容规格 → (游戏可导入阵型代码, 解码结构)。

    严格走 `aoqi_client.formation_code.to_game` + `game_encode`（复刻游戏客户端导出算法）：
    - 顶层键顺序固定为 `v, ps, sc, a, i`；
    - `mains`：`[{"slot": 0–8, "race": 本体 raceId}]`（每个格一只主精灵）；
    - `links`：`[{"kind": "契约"|"召唤"|"神使", "owner_slot": 格, "slot": 格, "race": 本体}]`，
      契约/召唤统一写 `ar=1`（`GAME_LINK_SUMMON`）并写在主人的 `a` 里、不单独占 `ps` 条目；
      神使与主人同格并写 `ar=2`（`GAME_LINK_CARRY`）；游戏端缺 `ar` 会直接报「阵型代码有误，导入失败」；
    - `transforms`：`[{"skill_id": 元能技号, "slot": 目标/施放者格, "index": 幻元技属性下标}]`，
      每个位置项写齐整数 `p` 与 `i`（未指定 `index` 时按 `0`）；
    - `sc` 写齐 `h{i}`、`p{i}`、`ts{s[]}`。
    """
    # 主精灵按格号去重（同一格号重复给出时以后者为准，与游戏端「后出现的覆盖」一致），
    # 并单独记下「这些格号是主精灵」——后面分配关联格号时**绝不允许占用它们**。
    main_races = {}
    for item in mains or ():
        slot = int(item["slot"])
        if not 0 <= slot < SLOT_COUNT:
            raise ValueError("站位格号应为 0–8：%r" % (slot,))
        main_races[slot] = int(item["race"])
    entries = dict((slot, {"p": slot, "r": race}) for slot, race in main_races.items())
    # 有效主精灵格号：调用方把「契约/召唤精灵」也列进 mains 时（同一本体重复出现），
    # 官方写法是不占 ps 条目，因此这里把它从主精灵集合里剔除并记账（绝不静默丢别的主精灵）。
    dropped_slots = set()
    used_link_slots = set()
    for item in links or ():
        owner_slot = int(item["owner_slot"])
        slot = int(item["slot"])
        if not 0 <= owner_slot < SLOT_COUNT or not 0 <= slot < SLOT_COUNT:
            raise ValueError("关联格号应为 0–8：owner=%r slot=%r" % (owner_slot, slot))
        owner = entries.get(owner_slot)
        if owner is None:
            continue                       # 主人不在阵里：这条关联没有落点，丢掉
        if "a" in owner:
            continue                       # 一个主人只能挂一个关联（阵型代码格式限制）
        race = int(item["race"])
        kind = item.get("kind") or "契约"
        if kind == "神使":
            owner["ar"] = 2
            owner["a"] = {"p": owner_slot, "r": race}
            continue
        # ---- 契约 / 召唤：a.p 是它自己站的那一格，**必须是空着的独立格** ----
        target = slot
        occupied = main_races.get(target)
        must_move = (target == owner_slot                  # ① 与主人同格：这是 P0 丢主精灵的根因
                     or target in used_link_slots           # ② 已被另一条关联占用
                     or (occupied is not None and occupied != race))   # ③ 被别的主精灵占着
        if must_move:
            free = _free_link_slot(main_races, used_link_slots, owner_slot)
            if free is None:
                raise ValueError(
                    "%d 号格的%s %s 找不到空闲格（主人第 %d 格，主精灵占 %s，关联已占 %s）："
                    "宁可不生成这套阵型，也绝不静默丢掉一只主精灵"
                    % (owner_slot + 1, kind, race, owner_slot + 1,
                       "、".join("%d" % (slot + 1) for slot in sorted(main_races)) or "无",
                       "、".join("%d" % (slot + 1) for slot in sorted(used_link_slots)) or "无"))
            target = free
        elif occupied is not None and occupied == race and target != owner_slot:
            # 调用方把这只契约精灵也当主精灵列了一遍（同一本体重复）：官方写法不占 ps 条目。
            # 这里丢掉的是**同一本体的重复身份**，不是另一只主精灵，因此不计入有效主精灵数。
            entries.pop(target, None)
            dropped_slots.add(target)
        used_link_slots.add(target)
        owner["ar"] = 1                    # 游戏 SpreadPet.R_SUMMON=1（契约与召唤都必须带 ar=1）
        owner["a"] = {"p": target, "r": race}
    ps = [entries[slot] for slot in sorted(entries)]
    # ---- 硬不变量：编码后的主精灵数必须等于「有效主精灵数」----
    expected = len(main_races) - len(dropped_slots)
    if len(ps) != expected:
        raise ValueError("阵型代码主精灵数不符：期望 %d 只、实际 %d 只（格号冲突会静默丢主精灵，"
                         "已中止生成）" % (expected, len(ps)))
    sc = {}
    if hero:
        sc["h"] = {"i": int(hero)}
    if psychic:
        sc["p"] = {"i": int(psychic)}
    if transforms:
        items = []
        for item in transforms:
            targets = []
            if item.get("slot") is not None:
                index = item.get("index")
                targets.append({"p": int(item["slot"]),
                                "i": int(index) if index is not None else 0})
            items.append({"s": targets, "i": int(item["skill_id"])})
        sc["ts"] = {"s": items}
    raw = {"v": int(version), "a": int(affix), "i": int(formation_id), "ps": ps}
    if sc:
        raw["sc"] = sc
    obj, _warnings = to_game(raw, formation_id=int(formation_id), affix=int(affix))
    return game_encode(obj), obj


def signature_of(decoded):
    """规范化阵容签名（阵型加成 + 站位 + 关联 + 英雄技 + 通灵技 + 元能技；不含 `v/i`）。

    Phase 2（P1-4）：首位纳入阵型加成 `a`。旧口径不含 `a`，「同阵不同加成」会被误判成同一套
    而丢掉一个搜索维度；现在评估用几档加成，候选代码就是几档，签名必须能区分。
    """
    parts = ["a%d" % (_as_int(decoded.get("a")) or 0)]
    ps = decoded.get("ps") if isinstance(decoded.get("ps"), list) else []
    for entry in sorted(ps, key=lambda item: item.get("p", -1) if isinstance(item, dict) else -1):
        if not isinstance(entry, dict):
            continue
        parts.append("p%s:%s" % (entry.get("p"), entry.get("r")))
        link = entry.get("a")
        if isinstance(link, dict):
            parts.append("a%s>%s:%s:%s" % (entry.get("p"), link.get("p"), link.get("r"),
                                           entry.get("ar")))
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    for key in ("h", "p"):
        item = sc.get(key) if isinstance(sc.get(key), dict) else {}
        if item.get("i"):
            parts.append("%s:%s" % (key, item["i"]))
    specs = ((sc.get("ts") or {}).get("s") or []) if isinstance(sc.get("ts"), dict) else []
    for entry in specs:
        if isinstance(entry, dict):
            parts.append("t:%s:%s" % (entry.get("i"), json.dumps(entry.get("s"),
                                                                 ensure_ascii=False, sort_keys=True)))
    return "|".join(parts)


def roundtrip_ok(code):
    """`decode(encode(x)) == x` 且通过游戏客户端官方导入解析器 `game_parse` 校验。"""
    try:
        decoded = decode(code)
        if encode(decoded) != code:
            return False
        checked = game_parse(code)
        return bool(checked.get("ok"))
    except (FormationCodeError, ValueError, KeyError, TypeError):
        return False


def normalize_races(decoded, base_of):
    """把代码里的皮肤 raceId 一律归到本体（背包按本体认领实例），返回新的解码结构。"""
    out = {"v": decoded.get("v", 0), "a": decoded.get("a", 0), "i": decoded.get("i", 0), "ps": []}
    for entry in decoded.get("ps") or ():
        if not isinstance(entry, dict):
            continue
        race = base_of(entry.get("r"))
        if race is None:
            continue
        item = {"p": entry.get("p"), "r": race}
        link = entry.get("a")
        if isinstance(link, dict):
            child = base_of(link.get("r"))
            if child is not None:
                item["a"] = {"p": link.get("p"), "r": child}
                if entry.get("ar") is not None:
                    item["ar"] = entry.get("ar")
        out["ps"].append(item)
    sc = decoded.get("sc")
    if isinstance(sc, dict):
        out["sc"] = json.loads(json.dumps(sc))
    return out


# ---------------------------------------------------------------- 阵容勘察

def roster_maps(src, roster):
    """(图鉴索引, 本体 → 背包精灵列表, raceId → 本体, 本体 → 图鉴记录)。"""
    info, by_base, base_of, bases, _full = roster_maps_full(src, roster)
    return info, by_base, base_of, bases


def roster_maps_full(src, roster):
    """同 roster_maps，但多返回一份原始图鉴记录映射：本体 → dictionary 里的完整记录。

    Phase 2（P0-2）：race_info() 只保留 name/quality/base/sex 四个键，而替换评分需要
    attributes（属性）、job（职业）与 orgName（名称）。这里从 src["dictionary"] 直接取原始
    记录，按本体归并（皮肤与本体同源，取本体那份）。
    """
    dictionary = src.get("dictionary") or {}
    info = race_info(dictionary)
    by_base = pets_by_base(list((roster or {}).get("pets") or []), info)

    def base_of(race):
        try:
            race = int(race)
        except (TypeError, ValueError):
            return None
        record = info.get(race)
        return record["base"] if isinstance(record, dict) else race

    bases = {}
    for race, record in info.items():
        bases.setdefault(record["base"], record)
    full = {}
    for race, record in info.items():
        base = record["base"]
        if base in full:
            continue
        raw = dictionary.get(str(base)) or dictionary.get(str(race))
        if not isinstance(raw, dict):
            raw = {}
        full[base] = {"attributes": raw.get("attributes"),
                      "job": raw.get("job"),
                      "orgName": raw.get("orgName") or record.get("name") or str(base),
                      "name": record.get("name") or raw.get("orgName") or str(base),
                      "quality": record.get("quality"),
                      "base": base}
    return info, by_base, base_of, bases, full


def _code_link_slot(decoded, owner_slot, race):
    """阵型代码里 `owner_slot` 这一格关联精灵自己站的那一格（`a.p`）。

    优先匹配同一主人格且 raceId 一致的那条 `a`；raceId 对不上时（皮肤/本体差异）退回该主人的
    第一条 `a`。没有关联、`a.p` 不是合法格号时返回 None（交给调用方按实例格号兜底）。
    """
    entries = decoded.get("ps") if isinstance(decoded, dict) else None
    if not isinstance(entries, list):
        return None
    fallback = None
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("p") != owner_slot:
            continue
        link = entry.get("a")
        if not isinstance(link, dict):
            continue
        slot = link.get("p")
        if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot < SLOT_COUNT:
            continue
        if fallback is None:
            fallback = slot
        try:
            if int(link.get("r")) == int(race):
                return slot
        except (TypeError, ValueError):
            continue
    return fallback


def inspect_code(src, roster, decoded, info, by_base):
    """按**实际解析出的背包实例**给出一份可读阵容（mains/links/实际 raceId/英雄技候选）。

    复刻 `from_formation` 的实例认领口径（`build_slots` + `independent_instance_ids`），
    但用**已经算好的** `info/by_base`，不重复 `race_info`（那是 60 ms 级开销）。
    """
    try:
        slots, warnings = build_slots(decoded, by_base, info,
                                      independent_instance_ids(decoded, info, by_base))
    except (FormationCodeError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "errors": ["阵型结构无法解析：%s" % exc], "mains": [], "links": [],
                "entries": [], "links_detail": [], "granted": {}, "all_skills": {}, "warnings": []}
    mains, links, entries, links_detail = [], [], [], []
    for slot in slots:
        pet = slot.get("pet")
        if pet is None:
            continue
        entry = {"p": slot["slot"], "r": pet["race_id"], "base": slot.get("base_race_id"),
                 "name": pet.get("name"), "instance_id": pet.get("instance_id")}
        main = True
        for owner_slot, _kind in slot.get("link_owners") or ():
            if owner_slot != slot["slot"]:
                main = False
        if main:
            entries.append({"p": slot["slot"], "r": pet["race_id"]})
            mains.append(entry)
    for slot in slots:
        pet, link_pet = slot.get("pet"), slot.get("link_pet")
        if pet is None or link_pet is None or not slot.get("link_type"):
            continue
        owner = {"p": slot["slot"], "r": pet["race_id"], "base": slot.get("base_race_id")}
        # **契约/召唤精灵站在哪一格以阵型代码为准**（`a.p`），不能用背包实例的格子号覆盖：
        # 实例格号来自背包排列，经常正好等于主人格号；一旦回写就会让 code_from_lineup 误判
        # 「契约与主人同格」，进而把主人自己 pop 掉（2026-12-05 P0 实测 12/12 条候选只剩 5 主）。
        # 只有代码里没有合法 `a.p`、或它与主人格号冲突时，才退回实例格号（交给 code_from_lineup 重映射）。
        code_slot = _code_link_slot(decoded, slot["slot"], link_pet.get("race_id"))
        fallback = link_pet.get("slot", slot["slot"])
        if code_slot is None or (code_slot == slot["slot"] and fallback != slot["slot"]):
            code_slot = fallback if code_slot is None else code_slot
        linked = {"p": code_slot, "r": link_pet["race_id"],
                  "base": info.get(int(link_pet["race_id"]), {}).get("base") or link_pet["race_id"],
                  "name": link_pet.get("name"), "instance_id": link_pet.get("instance_id")}
        links.append({"kind": slot["link_type"], "owner": owner, "linked": linked})
        links_detail.append((owner, dict(linked, p=slot["slot"]), slot["link_type"]))
        entries.append({"p": slot["slot"], "r": pet["race_id"]})
        if slot["link_type"] != "神使":
            entries.append({"p": linked["p"], "r": linked["r"]})
    granted, all_skills = lineup_mod.hero_candidates(
        src, lineup_mod.hero_grantor_entries(entries, links_detail))
    return {"ok": True, "mains": mains, "links": links, "entries": entries,
            "links_detail": links_detail, "granted": granted, "all_skills": all_skills,
            "warnings": warnings}


def _psychic_of(src, race):
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    value = pet.get("psychicsSkillNo")
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value or None


def _pick_psychic(src, inspected, preferred=None, banned=()):
    """通灵技：优先沿用模板/守阵的号（本方有对应通灵师且未禁用时），否则用阵里第一个未禁用号。"""
    banned = set()
    for value in banned or ():
        try:
            banned.add(int(value))
        except (TypeError, ValueError):
            continue
    own = []
    for item in inspected.get("mains") or ():
        race = item.get("r", item.get("race"))
        skill = _psychic_of(src, race)
        if skill and skill not in own and skill not in banned:
            own.append(skill)
    if preferred and preferred in own:
        return preferred, []
    if own:
        if preferred and preferred in banned:
            return own[0], ["通灵技 %s 在禁用名单（banned_psychics）里，改用 %s" % (preferred, own[0])]
        return own[0], ([] if not preferred else ["模板通灵技 %s 本方没有对应通灵师，改用 %s"
                                                 % (preferred, own[0])])
    if preferred and preferred in banned:
        return None, ["通灵技 %s 在禁用名单（banned_psychics）里，已去掉" % preferred]
    return None, ([] if not preferred else ["模板通灵技 %s 本方没有通灵师，已去掉" % preferred])


# ---------------------------------------------------------------- 守阵骨架

def capture_templates(capture_dir, capture_name=None, scene_name=None, mode=None):
    """扫描 `capture/` 的守阵 → 模板列表（按模式/编队容量匹配优先，再按名次）。

    未指定 scene_name / mode 时保持历史口径（名次优先、排位在前）；
    指定模式/场景时：同场景 > 同编队容量（如 排位 6+1 ↔ 经典 6+1）> 小容量场景（如 传奇 5+1），
    避免排位赛/经典竞技场 6+1 推荐被 5+1 传奇竞技场模板挤占候选席位。
    """
    from . import arena

    data = arena.load(capture_dir, name=capture_name)
    target_scene = scene_name
    if not target_scene and mode not in (None, ""):
        from . import arena_config
        target_scene = arena_config.scene_of_mode(mode)
    target_main, _target_link = scene_limits(target_scene, mode=mode)
    out = []
    for task_index, task in enumerate(data["tasks"]):
        for defend in task["defends"]:
            out.append({"task": task["key"], "task_name": task["name"], "scene": task["scene"],
                        "kind": task["kind"], "task_index": task_index,
                        "uid": defend.get("uid"), "name": defend.get("name"),
                        "rank": defend.get("rank"), "buff_id": defend.get("buff_id"),
                        "formation": defend.get("formation") or {},
                        "pets": [record for record in (defend.get("pets") or ())
                                 if isinstance(record, dict)]})
    out.sort(key=lambda item: _template_order(item, target_scene=target_scene,
                                              target_main=target_main))
    return out, {"files": len(data.get("files") or ()), "warnings": list(data.get("warnings") or ())}


def _template_order(item, target_scene=None, target_main=None):
    rank = item.get("rank")
    base = (0 if item.get("rank") is not None else 1,
            int(rank) if rank is not None else 10 ** 6,
            0 if item.get("kind") == "paiwei" else 1,
            str(item.get("uid")))
    if not target_scene and target_main is None:
        return base
    item_scene = item.get("scene")
    item_main, _item_link = scene_limits(item_scene)
    if target_scene and item_scene == target_scene:
        tier = 0
    elif target_main is not None and item_main is not None and item_main >= target_main:
        tier = 1
    else:
        tier = 2
    return (tier,) + base


def skeleton_of(template):
    """守阵 → 阵容骨架：`{mains, contracts, carries, hero, psychic, transforms, affix}`。

    关系来源：`sepi`（主人的契约/召唤精灵实例 id）与 `srpi`（契约精灵指向主人），
    同格携带用 `cepi`（主人指向同格附属记录）。契约/召唤精灵**不**进 `mains`。
    """
    cf = template.get("formation") or {}
    pets = {}
    for record in template.get("pets") or ():
        instance = _as_int(record.get("id"))
        if instance is not None:
            pets[instance] = record
    ids = []
    for token in str(cf.get("ps") or "").split("#"):
        ids.append(_as_int(token) or 0)
    if len(ids) != SLOT_COUNT:
        return None, ["站位 ps 不是 9 项"]
    slot_of = dict((rid, slot) for slot, rid in enumerate(ids) if rid)
    mains, contracts, carries = [], [], []
    for slot, rid in enumerate(ids):
        if not rid:
            continue
        record = pets.get(rid)
        if record is None:
            continue
        race = _as_int(record.get("r"))
        if race is None:
            continue
        if _is_link_of(record, pets):
            continue                                   # 契约/召唤精灵不单独当主精灵
        mains.append({"slot": slot, "race": race, "instance": rid})
    for slot, rid in enumerate(ids):
        owner = pets.get(rid) or {}
        child = _as_int(owner.get("sepi"))
        if child is None or child == rid:
            continue
        record = pets.get(child) or {}
        race = _as_int(record.get("r"))
        child_slot = slot_of.get(child)
        if race is None or child_slot is None:
            continue
        contracts.append({"owner_slot": slot, "slot": child_slot, "race": race,
                          "owner_instance": rid, "instance": child})
    for slot, rid in enumerate(ids):
        owner = pets.get(rid) or {}
        carry = _as_int(owner.get("cepi"))
        if carry is None or carry == rid:
            continue
        record = pets.get(carry) or {}
        race = _as_int(record.get("r"))
        if race is None:
            continue
        carries.append({"owner_slot": slot, "slot": slot, "race": race,
                        "owner_instance": rid, "instance": carry})
    transforms = []
    for segment in lineup_mod._parse_transform_segments(cf.get("tsd") or ""):
        skill_id = segment.get("skill_id")
        if not isinstance(skill_id, int):
            continue
        picks = segment.get("entries") or []
        first = picks[0] if picks else {}
        instance = first.get("key")
        slot = slot_of.get(instance) if instance is not None else None
        item = {"skill_id": skill_id, "slot": slot}
        if first.get("index") is not None:
            item["index"] = first.get("index")
        transforms.append(item)
    hero = _as_int(cf.get("hs"))
    psychic = _as_int(cf.get("pcs"))
    skeleton = {"mains": mains, "contracts": contracts, "carries": carries,
                "hero": hero or None, "psychic": psychic or None,
                "transforms": transforms,
                "affix": _as_int(cf.get("addpi")) or 0,
                "source": template}
    return skeleton, []


def _is_link_of(record, pets):
    """这条记录是不是别人的契约/召唤精灵（有 `srpi` 指向阵内主人）。"""
    owner = _as_int(record.get("srpi"))
    return owner is not None and owner in pets and owner != _as_int(record.get("id"))


def _number(value):
    """宽松取数值（bool / None / 非数字返回 None；R2-REC-2 注入路径用）。"""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _as_int(value):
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


# ---------------------------------------------------------------- 形态/机制画像（R2-B3）

#: 官方图鉴 `quality` 字段 → 阶位分（只认客观取值；空串与未收录一律 0）
QUALITY_TIERS = {"SP": 5, "SSS": 4, "SS": 3, "S": 2, "A": 1}

#: `sign` 里**不是时代**的词（队友/外观/活动标签）。时代词只从「名称前缀命中 + 本表之外」里取。
SIGN_NON_ERA = frozenset((
    "皮肤", "BOSS", "BOSS宠", "精英", "神职", "超神", "神属", "传说", "天启", "启元",
    "七星神", "六星神", "五星神", "元魂觉醒", "双形态", "携同技", "吞噬技", "奥奇",
))
#: 外观/活动类名称前缀（`[炫彩]`、`[典藏]`…）：它们**不是时代系列**，不进时代分档表。
SKIN_MARKS = frozenset(("炫彩", "典藏", "圣品", "绝品", "精品", "珍品", "良品", "限定", "典藏版"))

#: 时代标记 → 阶位分（代码常量）。**改名/新增系列时不需要改这里**：
#: `_era_tiers(src)` 会从图鉴 `sign` 字段里动态补新词（见该函数说明）。
ERA_TIERS = {"灵初": 3, "神运": 2, "星迹": 1}

#: 图鉴里查不到 / 记录不完整时的**兜底画像**（REC-2-3，2026-12-05）。
#:
#: 背景：12-04 新精灵 `7722 [灵初]圣冕黄金·龙尊` 在旧口径下如果图鉴记录不全就会返回全 0
#: 空画像，`_substitute` 的机制/阶位两项恒 0，替换退化成「只有属性 + 职业首字 + 战力」。
#: 现在的兜底口径**只用图鉴里真实存在的字段**（`job` / `attributes` / `quality` / `sign`），
#: 不编造任何机制标签；拿不到任何字段时仍返回全 0（与旧口径一致，不谎报）。
FALLBACK_JOB_TIER = {"英雄": 1, "召唤": 1, "龙": 1}


#: `_era_tiers` 的记忆化缓存（`{(id(dictionary), 条目数): 时代表}`；`_ref` 抓住对象本体）。
_ERA_TIER_CACHE = {}

def _era_tiers(src=None):
    """时代标记 → 阶位分：**代码常量 + 图鉴 `sign` 字段动态推导**（REC-2-3）。

    旧实现只有写死的 `ERA_TIERS = {"灵初": 3, "神运": 2, "星迹": 1}`：官方一改系列名（或新增
    一代）就整代漏判。现在额外扫描 `<dictionary>[*].sign`（逗号分隔，形如
    `神职,超神,神属,传说,天启,启元,星迹,神运,灵初,七星神,元魂觉醒`），把**新出现的时代词**
    追加进表：已知词的档位不变，未知词按「出现次序倒序」排在已知最低档之后（越新档位越高）。
    返回一份新的 dict（不改模块级常量），同一份 `src` 结果确定。
    """
    table = dict(ERA_TIERS)
    dictionary = (src or {}).get("dictionary") if isinstance(src, dict) else None
    if not isinstance(dictionary, dict):
        return table
    # 记忆化：结果只依赖图鉴内容，按 `(dictionary 对象, 条目数)` 缓存。
    # 不做这一步的话，每只精灵的画像都要全表扫一遍 orgName（9856 条 × 数十只 = 秒级开销）。
    cache_key = (id(dictionary), len(dictionary))
    cached = _ERA_TIER_CACHE.get(cache_key)
    if cached is not None:
        _ERA_TIER_CACHE["_ref"] = dictionary              # 抓住对象本体，避免 id 复用错配
        return dict(cached)
    # 候选时代词：**名称前缀里出现过、但不在 ERA_TIERS 里**的词才是「新时代」。
    # 这样「灵初梦之队 / 灵初暗黑 / 星迹女帝」这类队伍标签天然被排除（它们从没当过名前缀），
    # 而官方真出了 `[神启]`/`[星辉]` 这种新前缀时能自动认出来，不需要改代码。
    prefixes = {}
    for record in dictionary.values():
        if not isinstance(record, dict):
            continue
        match = _ERA_MARK.match(str(record.get("orgName") or ""))
        if not match:
            continue
        token = match.group(1).strip()
        if not token or token in table or token in SIGN_NON_ERA:
            continue
        prefixes[token] = prefixes.get(token, 0) + 1
    # 只认「像时代系列」的前缀：外观/活动标签（[炫彩]、[典藏]…）数量少且不带时代词素。
    # 判据：① 前缀长度 ≤ 3；② 该前缀在至少 2 条记录里出现；③ 不与外观词表冲突。
    base = min(table.values()) if table else 0
    step = 0
    for token in sorted(prefixes, key=lambda item: (-prefixes[item], item)):
        if len(token) > 3 or prefixes[token] < 2 or token in SKIN_MARKS:
            continue
        step += 1
        table[token] = max(0, base - step)
    if len(_ERA_TIER_CACHE) > 8:
        _ERA_TIER_CACHE.clear()
    _ERA_TIER_CACHE[cache_key] = dict(table)
    _ERA_TIER_CACHE["_ref"] = dictionary
    return table

_ERA_MARK = re.compile(r"^\s*\[([^\]]+)\]")

#: 核心机制职能标签 → 提取规则 `{标签: ((必须命中的词, 需要同时出现的限定词或 []), …)}`。
#: **只从该精灵自身的官方技能文本里提取**（`src["skills"]` 的 name+desc，含词条展开），
#: 不读任何对局结果、不写死精灵 ID 白名单。
MECHANISM_RULES = {
    "通灵": (("通灵", ()),),
    "先机": (("抢占先机", ()),),
    "复生": (("死亡复生", ()), ("复生", ()), ("复活", ())),
    "灵盾": (("灵盾", ()), ("护盾", ())),
    "援护": (("援护", ()), ("承伤", ())),
    "驱散": (("驱散", ()), ("清除", ("增益", "状态", "效果", "异常", "负面")),
             ("解除", ("异常", "控制", "负面", "无法", "限制", "状态"))),
    "免疫": (("免疫", ()), ("免控", ()), ("霸体", ())),
    "连击": (("额外出手", ()), ("连击", ()), ("连续出手", ())),
    "变身": (("变身", ()), ("龙形态", ()), ("化身", ())),
    "毁灭": (("毁灭", ()),),
    "固伤": (("固伤", ()), ("真伤", ())),
    "减伤": (("受伤降低", ()), ("减伤", ()), ("格挡", ())),
}

#: 机制标签全集（顺序即报告展示顺序）；`英雄技` 由 `heroSkillNo` 客观字段判定，不进规则表。
MECHANISM_TAGS = ("通灵", "先机", "复生", "灵盾", "援护", "驱散", "免疫", "连击",
                  "变身", "毁灭", "固伤", "减伤", "英雄技")

#: 该项技能号字段（与 recommend_search.SKILL_FIELDS 同源；这里只用于机制文本提取）
PROFILE_SKILL_FIELDS = ("norSkillNo", "ultSkillNo", "ultSuperSkillNo", "heroSkillNo",
                        "psychicsSkillNo", "legendSkillNo", "dragonJobSkillNo",
                        "largeSkillNo", "yuanLiSkillNo", "transformSkillNo")

#: 机制重叠分权重：目标与候选的机制标签 Jaccard × 该权重（上限 2.5，严格小于同属性 4.0）
MECHANISM_WEIGHT = 2.5

#: 阶位对齐权重：升级温和加分（每档 0.6、封顶 1.8），降阶惩罚（每档 0.9、封顶 3.0）。
#: 降阶惩罚上限 3.0 仍小于「同属性 4.0」，保证结构信号（属性/职业）继续压过阶位信号。
TIER_UP_WEIGHT = 0.6
TIER_UP_CAP = 1.8
TIER_DOWN_WEIGHT = 0.9
TIER_DOWN_CAP = 3.0


def _era_of(name, tiers=None):
    """官方名称 → 时代标记（`[灵初]` 等）；没有标记或标记不在表里返回空串。

    `tiers` 是 `_era_tiers(src)` 的结果（含从 `sign` 动态推导出来的新词）；缺省用模块常量。
    """
    table = tiers if isinstance(tiers, dict) else ERA_TIERS
    match = _ERA_MARK.match(str(name or ""))
    if not match:
        return ""
    mark = match.group(1).strip()
    return mark if mark in table else ""


def _skill_text_of(src, race):
    """一个精灵（含皮肤归并）自身全部官方技能文本 → 一段文本（技能表 name+desc + 词条展开）。

    与 `recommend_search.skill_texts` 同口径但彼此独立（避免候选层反向依赖搜索层）：
    皮肤记录自己的技能号优先，缺失再看 `groupRaceId` 本体；描述里出现的 `[词条]`
    再追加词条原文，这样「免疫初级负面效果」这类写在词条里的机制也能命中。
    """
    dictionary = (src or {}).get("dictionary") or {}
    pet = dictionary.get(str(race)) or {}
    base = _as_int(pet.get("groupRaceId")) or _as_int(race)
    group = dictionary.get(str(base)) or {}
    skills = (src or {}).get("skills") or {}
    parts = []
    for field in PROFILE_SKILL_FIELDS:
        for record in (pet, group):
            skill_id = _as_int(record.get(field))
            if not skill_id:
                continue
            item = skills.get(str(skill_id)) or {}
            parts.append(str(item.get("name") or ""))
            parts.append(str(item.get("desc") or ""))
    text = " ".join(parts)
    entries = (src or {}).get("entries") or {}
    if entries and "[" in text:
        for name, item in entries.items():
            if not isinstance(item, dict):
                continue
            if ("[" + str(name) + "]") in text:
                text += " " + str(item.get("desc") or "")
    return text


def _tag_hits(text, rules=None):
    """技能文本 → 命中的机制标签列表（按 MECHANISM_TAGS 顺序，去重、确定性）。"""
    rules = rules if rules is not None else MECHANISM_RULES
    out = []
    for tag in MECHANISM_TAGS:
        for rule in rules.get(tag) or ():
            word = rule[0]
            qualifiers = rule[1] if len(rule) > 1 else ()
            if word not in text:
                continue
            if qualifiers and not any(qual in text for qual in qualifiers):
                continue
            out.append(tag)
            break
    return out


def _unit_profile_version(src):
    """资源版本标识：图鉴 / 技能表 / 词条表的**对象身份 + 条目数**。

    只用于让 `_unit_profile_cache` 在「同一个 `src` 被替换成另一份资源」时失效；
    对象身份（id）与条目数一起用即可区分，且计算是 O(1)，不扫表。
    """
    parts = []
    for key in ("dictionary", "skills", "entries"):
        table = src.get(key)
        if isinstance(table, dict):
            parts.append("%s:%d:%d" % (key, id(table), len(table)))
        else:
            parts.append("%s:-" % key)
    return "|".join(parts)

def _build_profile(src, race):
    """本体 → 只读静态画像（`tier`/`tags`/`quality`/`era`/`name`）。

    REC-2-3（2026-12-05）：图鉴记录不完整时**不再返回全 0 空画像**，而是用图鉴里真实存在的
    字段（`quality` / `sign` / `job` / `attributes`）构造非零兜底画像并标 `profile_fallback=True`；
    一个字段都拿不到时仍是全 0 画像（不谎报），但也会标 fallback 供报告区分。
    时代标记同时认「名称前缀」与「`sign` 字段」（见 `_era_tiers`）。
    """
    dictionary = (src or {}).get("dictionary") or {}
    pet = dictionary.get(str(race)) or {}
    base = _as_int(pet.get("groupRaceId")) or _as_int(race)
    group = dictionary.get(str(base)) or pet
    quality = str(group.get("quality") or pet.get("quality") or "").strip()
    name = str(group.get("orgName") or pet.get("orgName") or "")
    tiers = _era_tiers(src)
    era = _era_of(name, tiers)
    fallback = False
    if not era:
        era = _era_from_sign(group, tiers) or _era_from_sign(pet, tiers) or ""
        fallback = bool(era)
    tier = int(QUALITY_TIERS.get(quality, 0)) + int(tiers.get(era, 0))
    # 兜底：品质/时代都拿不到时，用官方 `job`（职业名含「英雄/召唤/龙」）给一个最小非零阶位，
    # 保证「新系列精灵」不会因为图鉴命名规则变化就被打成 0 阶（那会让替换评分整项失效）。
    if tier <= 0:
        job = str(group.get("job") or pet.get("job") or "")
        for prefix, value in FALLBACK_JOB_TIER.items():
            if prefix in job:
                tier = value
                fallback = True
                break
        if tier <= 0 and (job or group.get("attributes") or pet.get("attributes")):
            # 有 job/attributes 但认不出时代与品质：给最低非零阶位（1）。
            # 这比「0 阶」诚实——0 会让 `_tier_score` 完全失效；1 至少保住「不是最低档」
            # 的语义，且仍然远低于任何已知时代（星迹=1 已是已知最低，这里只用来区分「有记录」）。
            tier = 1
            fallback = True
    text = _skill_text_of(src, race)
    tags = _tag_hits(text)
    if _as_int(group.get("heroSkillNo")) or _as_int(pet.get("heroSkillNo")):
        tags.append("英雄技")
    if not tags and text:
        fallback = True
    if not isinstance(group, dict) or not group:
        fallback = True
    return {"race": base, "name": name, "quality": quality, "era": era, "tier": tier,
            "tags": tuple(sorted(tags)), "text_chars": len(text),
            "profile_fallback": fallback}


def _era_from_sign(record, tiers):
    """`sign` 字段（逗号分隔的时代/系列标记）→ 档位最高的那个已知时代词。

    官方 `sign` 形如 `神职,超神,神属,传说,天启,启元,星迹,神运,灵初,七星神,元魂觉醒`；
    名称前缀写错了（或新系列没加前缀）时，这里仍能认出时代。队伍/外观类标签
    （灵初梦之队、灵初暗黑、皮肤）不在 `tiers` 里，会被自动跳过。
    """
    if not isinstance(record, dict) or not isinstance(tiers, dict):
        return ""
    found = ""
    best = -1
    for token in str(record.get("sign") or "").split(","):
        token = token.strip()
        if not token or token not in tiers or token in SIGN_NON_ERA:
            continue
        value = int(tiers.get(token) or 0)
        if value > best:
            best, found = value, token
    return found




def unit_profile(src, race):
    """单只精灵的形态/机制画像（只读官方静态数据，按 `src` 缓存，避免重复解析）。

    返回 `{race, name, quality, era, tier, tags}`；资源缺失或结构异常时返回全 0/空画像，
    绝不抛异常（替换评分不能因为图鉴缺一只就崩）。
    """
    empty = {"race": race, "name": str(race), "quality": "", "era": "", "tier": 0,
             "tags": (), "text_chars": 0, "profile_fallback": False}
    if not isinstance(src, dict):
        return empty
    # REC-4-1：画像缓存挂在 `src["_unit_profile_cache"]` 上，**带资源版本标识**。
    # 版本号由 `_unit_profile_version` 算（图鉴/技能/词条的对象身份 + 条目数）：
    # 同一个 `src` 换了一份 dictionary（例如测试里替换资源）时会自动失效，不会读到脏画像。
    cache = src.get("_unit_profile_cache")
    if not isinstance(cache, dict):
        cache = {}
        src["_unit_profile_cache"] = cache
    # 缓存本身按 `(版本, race)` 两段键存放：`cache[0]` 是版本标识，其余键是 race 字符串。
    # 版本变了就整份换成新 dict（旧画像自然失效），不会与 race 字符串键混淆。
    version = _unit_profile_version(src)
    if cache.get("_version") != version:
        cache = {}
        cache["_version"] = version
        src["_unit_profile_cache"] = cache
    key = str(race)
    profile = cache.get(key)
    if profile is None:
        try:
            profile = _build_profile(src, race)
        except (KeyError, TypeError, ValueError):
            profile = dict(empty)
        cache[key] = profile
    return profile


def _tag_overlap(left, right):
    """两组机制标签的 Jaccard；任一侧为空时返回 0.0（「都没有标签」不等于「完全匹配」）。"""
    left = set(left or ())
    right = set(right or ())
    if not left or not right:
        return 0.0
    return float(len(left & right)) / float(len(left | right))


def _tier_score(target_tier, candidate_tier):
    """阶位对齐分：目标无阶位信息时恒 0（保持旧口径）；升级温和加分、降阶按档惩罚。"""
    target_tier = int(target_tier or 0)
    candidate_tier = int(candidate_tier or 0)
    if target_tier <= 0:
        return 0.0
    if candidate_tier >= target_tier:
        return min(TIER_UP_CAP, TIER_UP_WEIGHT * float(candidate_tier - target_tier))
    gap = target_tier - candidate_tier
    return -min(TIER_DOWN_CAP, TIER_DOWN_WEIGHT * float(gap))


# ---------------------------------------------------------------- 迁移 / 替换

def _record_of(bases, race):
    record = bases.get(race)
    if isinstance(record, dict):
        return record
    return {}


def _substitute(bases, by_base, used, target_race, allowed, full=None, power_of=None,
                protected=(), src=None):
    """缺失本体的安全替换：同属性(+4)、同职业大类(+2)、机制重叠(0~2.5)、阶位对齐(±)、战力(0~3)。

    Phase 2（P0-2）：旧实现从 race_info() 取 attributes/job，而 race_info 只保留
    name/quality/base/sex 四个键 ⇒ 两项评分恒为 0，实际退化成「战力最高」。现在改从
    full（roster_maps_full 的原始图鉴记录）取；战力改用调用方统一的 power_of（power_max 优先），
    并压缩到 0~3，避免「战力」压过「属性/职业」这两项结构信号。

    R2-B3（形态/机制感知）：再叠加两项**纯静态官方数据**信号（`src` 给定时才启用，缺省行为零变化）：

    - 机制职能重叠 `MECHANISM_WEIGHT × Jaccard(目标tags, 候选tags)`（0~2.5）：避免拿「没有核心机制」
      的精灵顶替高阶关键功能位（冻结/驱散/复生/护盾/通灵各有各的职能）；
    - 阶位对齐 `_tier_score`（升级 +0.6/档、封顶 +1.8；降阶 −0.9/档、封顶 −3.0）：避免拿低时代/
      低品质形态顶替高阶关键位，但不禁止（降阶惩罚上限 3.0 < 同属性 4.0，结构信号仍占先）。
    """
    target = _record_of(full if full is not None else bases, target_race)
    target_element = str(target.get("attributes") or "").strip()
    target_job = str(target.get("job") or "").strip()[:1]
    target_profile = unit_profile(src, target_race) if src is not None else None
    powers = {}
    for base in by_base:
        if base in used or base not in allowed or base in protected:
            continue
        if callable(power_of):
            try:
                powers[base] = float(power_of(base) or 0.0)
            except (TypeError, ValueError):
                powers[base] = 0.0
        else:
            pets = by_base.get(base) or []
            values = [pet.get("power_max") or pet.get("power") or 0 for pet in pets]
            powers[base] = float(max(values) if values else 0.0)
    if not powers:
        return None
    # REC-4-1：画像只给**真正进了替换池**的候选算（`powers` 的键），不再扫全图鉴。
    # 旧实现遍历 `full` 里全部 ~9800 个本体，但评分循环只用到 `powers` 的键，
    # 因此这条改动零行为变化，只是把无用的 9000 多次画像换成了有缓存命中的几十次。
    profiles = {}
    if src is not None:
        for race in sorted(powers):
            profiles[race] = unit_profile(src, race)
    max_power = max(powers.values()) or 1.0
    best, best_key = None, None
    for base in sorted(powers):
        record = _record_of(full if full is not None else bases, base)
        element = str(record.get("attributes") or "").strip()
        job = str(record.get("job") or "").strip()[:1]
        score = 0.0
        if target_element and element and element == target_element:
            score += 4.0
        if target_job and job and job == target_job:
            score += 2.0
        if target_profile is not None:
            candidate_profile = profiles.get(base) or unit_profile(src, base)
            score += MECHANISM_WEIGHT * _tag_overlap(target_profile.get("tags"),
                                                     candidate_profile.get("tags"))
            score += _tier_score(target_profile.get("tier"), candidate_profile.get("tier"))
        score += 3.0 * (powers[base] / max_power)
        key = (round(score, 6), round(powers[base], 6), -base)
        if best_key is None or key > best_key:
            best, best_key = base, key
    return best


def substitute_reason(bases, target_race, replacement, full=None, src=None):
    """替换理由（可观测、写进 notes）：属性/职业/机制/阶位/战力逐项对齐情况。

    只读静态官方数据，返回人读中文串（不含任何对局结果）；调用方把它拼进替换摘要里，
    **不改既有 JSON 字段的形状**（notes 本来就是字符串列表）。
    """
    target = _record_of(full if full is not None else bases, target_race)
    picked = _record_of(full if full is not None else bases, replacement)
    parts = []
    target_element = str(target.get("attributes") or "").strip()
    picked_element = str(picked.get("attributes") or "").strip()
    if target_element and picked_element:
        parts.append("同属性" if target_element == picked_element else "异属性")
    target_job = str(target.get("job") or "").strip()[:1]
    picked_job = str(picked.get("job") or "").strip()[:1]
    if target_job and picked_job:
        parts.append("同职业" if target_job == picked_job else "异职业")
    if src is not None:
        target_profile = unit_profile(src, target_race)
        picked_profile = unit_profile(src, replacement)
        shared = sorted(set(target_profile.get("tags") or ()) & set(picked_profile.get("tags") or ()))
        parts.append("机制重叠 %s" % ("、".join(shared) if shared else "无"))
        parts.append("阶位 %d→%d" % (int(target_profile.get("tier") or 0),
                                    int(picked_profile.get("tier") or 0)))
    return "；".join(parts)


def _note_migration_gap(stats, skeleton, by_base, base_of):
    """记账守阵迁移失败时「我方缺哪些本体」（REC-2-2，只读统计，不进排序）。

    旧口径迁移失败只留一句 `source_b=0`，看不出是「守阵整只都没有」还是「替换池没料」。
    这里把缺的主精灵本体逐个记进 `stats["migration_missing_bases"]`（`{本体: 次数}`），
    并在 `stats["migration_skipped"]` 累加失败次数。
    """
    missing = stats.setdefault("migration_missing_bases", {})
    stats["migration_skipped"] = int(stats.get("migration_skipped") or 0) + 1
    for item in (skeleton or {}).get("mains") or ():
        base = None
        try:
            base = base_of(item.get("race")) if callable(base_of) else item.get("race")
        except (TypeError, ValueError):
            base = item.get("race")
        try:
            base = int(base)
        except (TypeError, ValueError):
            continue
        if base in (by_base or {}):
            continue
        missing[base] = missing.get(base, 0) + 1

def lineup_from_skeleton(src, roster, skeleton, info=None, by_base=None, base_of=None, bases=None,
                         allow_substitute=True, hero_priority=HERO_PRIORITY, mode=None, bans=None,
                         full=None, power_of=None):
    """守阵骨架 → 我方阵容规格（{mains, links, hero, psychic, transforms}）；无解时返回原因。

    Phase 4：bans 里的本体/精灵不参与迁移（视同「没有这只」，由安全替换池补位，替换池也排除禁用）。
    Phase 2（P0-2）：替换评分接通图鉴属性/职业；主精灵 seat_used 与神使 carry_used 拆成两套，
    与引擎 lineup._seat_duplicate_errors「独立单位 ↔ 同格神使允许同本体共存」同源。
    """
    from . import arena_config

    _mode, _rule, _bans = lineup_mod._resolve_mode(mode, bans)
    if info is None:
        info, by_base, base_of, bases, full = roster_maps_full(src, roster)
    elif full is None:
        _i, _b, _bo, _bs, full = roster_maps_full(src, roster)
        info, by_base, base_of, bases = info, by_base, base_of or _bo, bases
    if power_of is None:
        power_of = _owned_power_of(by_base, base_of)
    banned_ids = arena_config.expand_banned_species(_bans, base_of)
    blocked = set(base for base in by_base
                  if arena_config.species_is_banned(base, banned_ids, base_of))
    allowed_bases = set(by_base) - blocked
    # 主精灵与独立占格的契约/召唤共用一套「独立单位」去重；同格神使单独一套（引擎口径允许两组同本体共存）
    seat_used, carry_used = set(), set()
    used = seat_used
    notes, missing = [], []
    if blocked:
        notes.append("禁用名单：%d 只本体不参与迁移" % len(blocked))
    mains = []
    for item in skeleton.get("mains") or ():
        base = base_of(item["race"])
        if base is not None and base in allowed_bases and base not in seat_used:
            mains.append({"slot": item["slot"], "race": base})
            seat_used.add(base)
        else:
            missing.append(item)
    # REC-2-4：接通 `_substitute` 的 `protected` 死参——先算出阵容核心位（英雄技授予者 /
    # 生效通灵师 / 元能技施放者），替换池里一律排除它们，防止「补一只缺的」把核心联动换掉。
    protected = protected_bases(src, {"mains": mains, "links": [], "hero": skeleton.get("hero"),
                                      "psychic": skeleton.get("psychic"),
                                      "transforms": skeleton.get("transforms")},
                                info=info, base_of=base_of, by_base=by_base)
    substitutions = 0
    for item in missing:
        base = base_of(item["race"]) if allow_substitute else None
        replacement = None
        if allow_substitute:
            replacement = _substitute(bases, by_base, seat_used, base or item["race"], allowed_bases,
                                      full=full, power_of=power_of, src=src,
                                      protected=protected)
        if replacement is None:
            return None, ["缺少本体 %s 且找不到可用替换" % (base or item["race"])]
        seat_used.add(replacement)
        mains.append({"slot": item["slot"], "race": replacement})
        notes.append("%d 号格：%s → 替换为 %s"
                      % (item["slot"] + 1, _name_of(full or bases, base or item["race"]),
                         _name_of(full or bases, replacement)))
        # R2-B3：替换理由可观测（属性/职业/机制重叠/阶位对齐），不改既有 notes 结构
        reason = substitute_reason(bases, base or item["race"], replacement, full=full, src=src)
        if reason:
            notes.append("  替换依据（%s）：%s" % (_name_of(full or bases, replacement), reason))
        substitutions += 1
    links = []
    summoners = ((src.get("summon_coeffs") or {}).get("summoners") or {})
    for item in skeleton.get("contracts") or ():
        owner_base = _base_on_slot(mains, item["owner_slot"])
        child_base = base_of(item["race"])
        if owner_base is None:
            continue
        if child_base in seat_used and child_base != owner_base:
            notes.append("%d 号格的契约精灵 %s 与队内本体重复，已去掉"
                          % (item["slot"] + 1, _name_of(full or bases, child_base)))
            continue
        chosen = None
        if child_base is not None and child_base in allowed_bases \
                and owner_base in summoners and child_base in summoners[owner_base] \
                and child_base not in seat_used:
            chosen = child_base
        elif allow_substitute:
            for candidate in sorted((summoners.get(owner_base) or {}), key=str):
                if candidate in allowed_bases and candidate not in seat_used:
                    chosen = candidate
                    notes.append("%d 号格：契约关系 %s → %s 不在召唤表或已被禁用，改为 %s"
                                  % (item["slot"] + 1, _name_of(full or bases, owner_base),
                                     _name_of(full or bases, child_base),
                                     _name_of(full or bases, candidate)))
                    break
        if chosen is None:
            notes.append("%d 号格的契约/召唤精灵 %s 保留不了（召唤表里没有合法配对），已去掉"
                          % (item["slot"] + 1, _name_of(full or bases, child_base)))
            continue
        seat_used.add(chosen)
        links.append({"kind": "契约", "owner_slot": item["owner_slot"], "slot": item["slot"],
                      "race": chosen})
    for item in skeleton.get("carries") or ():
        owner_base = _base_on_slot(mains, item["owner_slot"])
        child_base = base_of(item["race"])
        if owner_base is None or child_base is None:
            continue
        if child_base not in allowed_bases:
            notes.append("%d 号格的同格附属 %s 在禁用名单里，已去掉"
                          % (item["slot"] + 1, _name_of(full or bases, child_base)))
            continue
        # 同格神使只与「其他神使」去重；可与主精灵/契约召唤同本体（引擎口径）
        if child_base in carry_used:
            notes.append("%d 号格的同格附属 %s 与队内另一只神使本体重复，已去掉"
                          % (item["slot"] + 1, _name_of(full or bases, child_base)))
            continue
        carry_used.add(child_base)
        links.append({"kind": "神使", "owner_slot": item["owner_slot"], "slot": item["slot"],
                      "race": child_base})
    granted = _granted_for(src, mains, links)
    banned_heroes = set(_bans.banned_heroes)
    hero = skeleton.get("hero")
    chosen_hero = None
    if hero and hero in granted and hero not in banned_heroes:
        chosen_hero = hero
    else:
        chosen_hero = _first_priority(dict((key, value) for key, value in granted.items()
                                           if key not in banned_heroes), hero_priority)
        if hero and hero in banned_heroes and chosen_hero is not None:
            notes.append("英雄技 %s 在禁用名单（banned_heroes）里，改用 %s" % (hero, chosen_hero))
        elif hero and chosen_hero is not None:
            notes.append("英雄技 %s 本方授予不了，改用 %s" % (hero, chosen_hero))
    psychic, psychic_notes = _pick_psychic(src, {"mains": mains}, skeleton.get("psychic"),
                                           banned=_bans.banned_psychics)
    notes.extend(psychic_notes)
    lineup = {"mains": mains, "links": links, "hero": chosen_hero, "psychic": psychic,
              "transforms": list(skeleton.get("transforms") or ())}
    return lineup, notes


def _base_on_slot(mains, slot):
    for item in mains or ():
        if item.get("slot") == slot:
            return item.get("race")
    return None


def _name_of(bases, race):
    """本体 → 展示名：优先原始图鉴记录的 orgName（roster_maps_full 的 full），退回 name/编号。"""
    record = _record_of(bases, race)
    return record.get("orgName") or record.get("name") or str(race)


def protected_bases(src, lineup, info=None, base_of=None, by_base=None):
    """阵容里**必须保护的核心位** → 本体 raceId 集合（REC-2-4，2026-12-05）。

    三类核心联动都由「谁在场」决定，一旦被替换就整段失效：

    1. **英雄技授予者**：`hero_candidates` 判定的可授予者（通常只有 1–2 只），换了英雄技就没了；
    2. **生效通灵师**：带 `psychicsSkillNo` 的精灵，通灵技绑定在它身上；
    3. **元能技（元素/赋能/幻元）施放者**：`transforms` 里 `slot` 指向的那一格的原型。

    `_substitute` 的 `protected` 参数一直是**死参**（三处调用都没传），这里把它接通：
    被保护的本体绝不进替换池。找不到对应本体时只是少保护一个，绝不抛错。
    """
    out = set()
    info = info if isinstance(info, dict) else {}
    by_base = by_base if isinstance(by_base, dict) else {}

    def _base(race):
        try:
            if callable(base_of):
                value = base_of(race)
                return int(value) if value is not None else None
            return int(race)
        except (TypeError, ValueError):
            return None

    mains = list((lineup or {}).get("mains") or ())
    hero = (lineup or {}).get("hero")
    if hero:
        try:
            entries = [{"p": item.get("slot"), "r": item.get("race")} for item in mains]
            granted, _all_skills = lineup_mod.hero_candidates(
                src, lineup_mod.hero_grantor_entries(entries))
            for entry in granted.get(int(hero)) or ():
                slot = _slot_of_where(entry)
                if slot is None:
                    continue
                for item in mains:
                    if item.get("slot") == slot:
                        base = _base(item.get("race"))
                        if base is not None:
                            out.add(base)
        except (KeyError, TypeError, ValueError):
            pass
    try:
        psychic = int((lineup or {}).get("psychic") or 0)
    except (TypeError, ValueError):
        psychic = 0
    if psychic:
        for item in mains:
            if _psychic_of(src, item.get("race")) == psychic:
                base = _base(item.get("race"))
                if base is not None:
                    out.add(base)
    for item in (lineup or {}).get("transforms") or ():
        slot = item.get("slot")
        if slot is None:
            continue
        for main in mains:
            if main.get("slot") == slot:
                base = _base(main.get("race"))
                if base is not None:
                    out.add(base)
    return out


def _slot_of_where(text):
    """授予者描述串「3 号格 星光入怀·路因加德」→ 格号（0 基）；解析不出返回 None。"""
    match = re.match(r"^\s*(\d+)\s*号格", str(text or ""))
    return int(match.group(1)) if match else None

def _granted_for(src, mains, links):
    """按骨架里的**本体**粗算英雄技授予者（真伪留给 `_validate_decoded_formation` 复核）。"""
    entries = [{"p": item["slot"], "r": item["race"]} for item in mains or ()]
    detail = []
    for item in links or ():
        if item["kind"] not in lineup_mod.GRANTER_CONTRACT_KINDS:
            continue
        owner_race = _base_on_slot(mains, item["owner_slot"])
        detail.append(({"p": item["owner_slot"], "r": owner_race},
                       {"p": item["slot"], "r": item["race"]}, item["kind"]))
    empty = {"granted": {}, "all_skills": {}}
    try:
        granted, _all_skills = lineup_mod.hero_candidates(
            src, lineup_mod.hero_grantor_entries(entries, detail))
    except (KeyError, TypeError, ValueError):
        return empty["granted"]
    return granted


def _first_priority(granted, priority):
    for skill in priority or ():
        if skill in granted:
            return skill
    for skill in sorted(granted or ()):
        return skill
    return None


# ---------------------------------------------------------------- 校验与修复

def scene_limits(scene_name=None, mode=None):
    """场景（或模式）的上阵上限 → (主精灵上限, 契约/召唤上限)；未知返回 (None, None)。

    Phase 4：给 mode 时以模式规则为准（arena_legend = 5+1，main_limit 严格 5）。
    """
    from . import arena_config

    text = None
    if mode not in (None, ""):
        text = arena_config.get_mode_rule(mode, bans=arena_config.EMPTY_BANS).lineup
    elif scene_name:
        text = lineup_mod.SCENE_LINEUPS.get(scene_name)
    if not text:
        return None, None
    main_limit, link_limit = (int(x) for x in str(text).split("+"))
    return main_limit, link_limit


def trim_lineup(lineup, main_limit=None, link_limit=None, notes=None, power_of=None):
    """按场景上限裁阵容（守阵迁移时 6 主也可能被搬进 5+1 的传奇竞技场）。

    主精灵默认按格号保留前 N 只；给了 power_of 时改为**保留战力最高的 N 只**（仍按原格号顺序输出），
    避免把最强主力裁掉。被裁掉的主人的关联（契约/召唤/神使）一并去掉；关联再按上限截断。
    """
    notes = notes if notes is not None else []
    mains = sorted(lineup.get("mains") or (), key=lambda item: item.get("slot", 0))
    if main_limit is not None and len(mains) > main_limit:
        if callable(power_of):
            keep = sorted(mains, key=lambda item: (-float(power_of(item.get("race")) or 0.0),
                                                   item.get("slot", 0)))[:main_limit]
            kept_slots = set(item.get("slot") for item in keep)
            dropped = [item for item in mains if item.get("slot") not in kept_slots]
            mains = [item for item in mains if item.get("slot") in kept_slots]
        else:
            dropped = mains[main_limit:]
            mains = mains[:main_limit]
        notes.append("按场景上限只保留 %d 只主精灵（去掉 %s）"
                      % (main_limit, "、".join("%d 号格" % (item["slot"] + 1) for item in dropped)))
    kept = set(item.get("slot") for item in mains)
    links = [item for item in (lineup.get("links") or ())
             if item.get("owner_slot") in kept]
    if len(links) != len(lineup.get("links") or ()):
        notes.append("关联的主人不在了，已去掉对应契约/携带")
    if link_limit is not None:
        # 神使（同格携带）不占契约/召唤配额（与 _count_errors / recommend_eval 口径一致）
        non_carries = [item for item in links if item.get("kind") != "神使"]
        if len(non_carries) > link_limit:
            notes.append("按场景上限只保留 %d 个契约/召唤（去掉 %d 个）"
                          % (link_limit, len(non_carries) - link_limit))
            kept_ids = set(id(item) for item in non_carries[:link_limit])
            links = [item for item in links
                     if item.get("kind") == "神使" or id(item) in kept_ids]
    return dict(lineup, mains=mains, links=links)


def lineup_of_code(decoded):
    """阵型代码解码结构 → 与 `code_from_lineup` 对称的阵容规格。

    候选阵容元数据一律由它从**最终代码**反推：修复（剔除元能技/携带/契约/英雄技）之后，
    元数据与代码必然一致，不会残留旧字段。
    """
    mains, links = [], []
    for entry in decoded.get("ps") or ():
        if not isinstance(entry, dict) or not isinstance(entry.get("p"), int):
            continue
        mains.append({"slot": entry["p"], "race": entry.get("r")})
        link = entry.get("a")
        if not isinstance(link, dict):
            continue
        ar = entry.get("ar")
        kind = "神使" if ar == 2 else ("召唤" if ar == 1 else "契约")
        links.append({"kind": kind, "owner_slot": entry["p"], "slot": link.get("p"),
                      "race": link.get("r")})
    mains.sort(key=lambda item: item["slot"])
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    hero = (_as_int((sc.get("h") or {}).get("i")) or None) if isinstance(sc.get("h"), dict) else None
    psychic = (_as_int((sc.get("p") or {}).get("i")) or None) if isinstance(sc.get("p"), dict) else None
    transforms = []
    specs = ((sc.get("ts") or {}).get("s") or ()) if isinstance(sc.get("ts"), dict) else ()
    for entry in specs:
        if not isinstance(entry, dict):
            continue
        skill = _as_int(entry.get("i"))
        if skill is None:
            continue
        selected = entry.get("s") if isinstance(entry.get("s"), list) else []
        first = selected[0] if selected and isinstance(selected[0], dict) else {}
        item = {"skill_id": skill, "slot": first.get("p")}
        if first.get("i") is not None:
            item["index"] = first.get("i")
        transforms.append(item)
    return {"mains": mains, "links": links, "hero": hero, "psychic": psychic,
            "transforms": transforms}




def _main_count(decoded):
    """解码结构里的主精灵数（`ps` 条目数）。"""
    ps = decoded.get("ps") if isinstance(decoded, dict) else None
    return len(ps) if isinstance(ps, list) else 0


def effective_main_count(mains, links=()):
    """调用方给的「主精灵规格」里真正会进 `ps` 的主精灵数（供不变量对照）。

    口径与 `code_from_lineup` 一致：同一格号重复给只算 1 只；契约/召唤精灵不占 `ps` 条目，
    所以当某条契约/召唤的格号正好等于某只主精灵格号、本体也相同时，那只主精灵的重复身份
    不计入（这是官方写法要求，不是静默丢单位）。这里**只做记账**，格号冲突由
    `code_from_lineup` 自行重映射或抛 ValueError。
    """
    slots = {}
    for item in mains or ():
        try:
            slot = int(item["slot"])
            race = int(item["race"])
        except (KeyError, TypeError, ValueError):
            continue
        slots[slot] = race
    returned = set()
    for item in links or ():
        kind = item.get("kind") or "契约"
        if kind == "神使":
            continue
        try:
            slot = int(item["slot"])
            race = int(item["race"])
        except (KeyError, TypeError, ValueError):
            continue
        if slots.get(slot) == race:
            returned.add(slot)
    return max(0, len(slots) - len(returned))


def _count_errors(decoded, rule):
    """模式上阵上限硬校验（主精灵 <= main_limit、契约/召唤 <= link_limit）。"""
    if rule is None:
        return []
    plan = lineup_of_code(decoded)
    mains = len(plan.get("mains") or ())
    links = len([item for item in plan.get("links") or ()
                 if item.get("kind") != "神使"])
    errors = []
    if mains > rule.main_limit:
        errors.append("%s：主精灵最多 %d 只（现有 %d 只）"
                      % (rule.label, rule.main_limit, mains))
    if links > rule.link_limit:
        errors.append("%s：契约/召唤精灵最多 %d 只（现有 %d 只）"
                      % (rule.label, rule.link_limit, links))
    return errors


def _sanitize_bans(src, current, bans, base_of, by_base, bases, notes, full=None, power_of=None):
    """把禁用名单从阵容规格里剔除/替换（就地修改 current，并在 notes 写中文原因）。"""
    from . import arena_config

    if bans.is_empty():
        return
    banned_ids = arena_config.expand_banned_species(bans, base_of)
    blocked = set(base for base in by_base
                  if arena_config.species_is_banned(base, banned_ids, base_of))
    if not blocked:
        return
    allowed = set(by_base) - blocked
    used = set()
    for item in current.get("links") or ():
        base = base_of(item.get("race"))
        if base is not None and item.get("kind") != "神使":
            used.add(base)
    # 先占住**不会被禁用**的存活本体：替换是原地发生的，若只累计「已处理过的前序格位」，
    # 1 号格的禁用位可能换成 5 号格里的同一本体 → 生成代码后必然报「本体重复上阵」
    # （2026-12-02 真实背包下 [6874, 7580, 7573, 7648, 7666, 6984] 禁用 6874 时命中）。
    for item in current.get("mains") or ():
        base = base_of(item.get("race"))
        if base is not None and base not in blocked:
            used.add(base)
    # REC-2-4：禁用名单替换也要避开核心位（英雄技授予者/通灵师/元能技施放者）
    protected = protected_bases(src, current, base_of=base_of, by_base=by_base)
    kept = []
    for item in current.get("mains") or ():
        base = base_of(item.get("race"))
        if base is not None and base in blocked:
            slot = item.get("slot", -1)
            replacement = _substitute(full or bases, by_base, used, base, allowed,
                                      full=full, power_of=power_of, src=src,
                                      protected=protected)
            if replacement is None:
                notes.append("禁用名单：%d 号格 %s 没有可用替换，已去掉"
                              % (slot + 1, _name_of(full or bases, base)))
                continue
            notes.append("禁用名单：%d 号格 %s 替换为 %s"
                          % (slot + 1, _name_of(full or bases, base),
                             _name_of(full or bases, replacement)))
            item = dict(item, race=replacement)
            base = replacement
        used.add(base)
        kept.append(item)
    current["mains"] = kept
    links = []
    for item in current.get("links") or ():
        base = base_of(item.get("race"))
        if base is not None and base in blocked:
            notes.append("禁用名单：%d 号格的%s %s 已去掉"
                          % (item.get("slot", -1) + 1, item.get("kind") or "关联",
                             _name_of(bases, base)))
            continue
        links.append(item)
    current["links"] = links
    banned_heroes = set(bans.banned_heroes)
    if current.get("hero") in banned_heroes:
        granted = _granted_for(src, current.get("mains") or (), current.get("links") or ())
        usable = dict((key, value) for key, value in (granted or {}).items()
                      if key not in banned_heroes)
        replacement = _first_priority(usable, HERO_PRIORITY)
        notes.append("禁用名单：英雄技 %s 已%s"
                      % (current.get("hero"),
                         ("改为 %s" % replacement) if replacement else "去掉（队内没有可用授予者）"))
        current["hero"] = replacement
    if current.get("psychic") in set(bans.banned_psychics):
        psychic, psychic_notes = _pick_psychic(src, {"mains": current.get("mains") or ()},
                                               None, banned=bans.banned_psychics)
        current["psychic"] = psychic
        notes.extend(psychic_notes)


def _owned_power_of(by_base, base_of=None):
    """本体 → 背包最强实例战力（power_max 优先；缺时退回 power）。"""
    powers = {}
    for base, pets in (by_base or {}).items():
        values = []
        for pet in pets or ():
            value = pet.get("power_max") or pet.get("power")
            try:
                value = float(value)
            except (TypeError, ValueError):
                value = 0.0
            values.append(value)
        powers[base] = max(values) if values else 0.0

    def power_of(race):
        try:
            power = powers.get(int(race))
        except (TypeError, ValueError):
            return 0.0
        if power is None and callable(base_of):
            try:
                power = powers.get(int(base_of(race)))
            except (TypeError, ValueError):
                power = None
        return float(power or 0.0)

    return power_of


def validate_lineup(src, roster, lineup, base_of=None, mode=None, bans=None, power_of=None,
                    require_full=False, affix=None, maps=None):
    """阵容规格 → (阵型代码, 解码结构, notes, errors, 修复后的阵容)；逐个去掉可选部件直到通过门禁。

    Phase 4：给 mode 时按模式上阵上限裁剪（传奇 5+1 先裁到 5 主），并按禁用名单剔除/替换
    banned_species（含皮肤归并）、切换 banned_heroes / banned_psychics；返回的候选 100% 过
    带模式与禁选的合法性门禁。修复顺序见 REPAIR_ORDER。

    Phase 2：require_full=True 时要求**满编**（主精灵数 == 规则上限），欠编直接判不合法；
    affix 给定时写进阵型代码的 a 字段（评估口径与交付口径一致）。

    REC-4-1（2026-12-05，零漂移性能优化）：`maps` 可以接收调用方**已经建好**的
    `(info, by_base, base_of, bases, full)`（`roster_maps_full` 的返回值）。候选生成热路径
    上每套候选都要过这一层校验，而 `roster_maps_full` 每次约 30 ms；复用后不再重复重建。
    传 None 时行为与旧实现逐位相同（自己建一份）。
    """
    from . import arena_config

    _mode, _rule, _bans = lineup_mod._resolve_mode(mode, bans)
    current = {"mains": list(lineup.get("mains") or ()),
               "links": list(lineup.get("links") or ()),
               "hero": lineup.get("hero"), "psychic": lineup.get("psychic"),
               "transforms": list(lineup.get("transforms") or ())}
    if not current["mains"]:
        return None, None, [], ["阵里没有主精灵"], current
    notes = []
    info = by_base = bases = None
    full = None
    preset_maps = maps if isinstance(maps, (tuple, list)) and len(maps) == 5 else None
    need_maps = ((_rule is not None and len(current["mains"]) > _rule.main_limit)
                 or not _bans.is_empty() or require_full)
    if need_maps:
        if preset_maps is not None:
            info, by_base, base_of_fn, bases, full = preset_maps
        else:
            info, by_base, base_of_fn, bases, full = roster_maps_full(src, roster)
        base_of = base_of or base_of_fn
    elif preset_maps is not None:
        # 不需要裁剪/禁选时可能用到 full（例如替换理由），但绝不重复建图鉴索引
        full = preset_maps[4]
        base_of = base_of or preset_maps[2]
    if _rule is not None:
        if power_of is None and by_base is not None:
            power_of = _owned_power_of(by_base, base_of)
        trimmed = trim_lineup(current, _rule.main_limit, _rule.link_limit, notes,
                              power_of=power_of)
        current.update({"mains": trimmed["mains"], "links": trimmed["links"]})
    if not _bans.is_empty():
        _sanitize_bans(src, current, _bans, base_of, by_base, bases, notes,
                       full=full, power_of=power_of)
        if not current["mains"]:
            return None, None, notes, ["禁用名单把主精灵全部剔除了"], current
    if require_full and _rule is not None and len(current["mains"]) < _rule.main_limit:
        return None, None, notes, [
            "%s：主精灵不足 %d/%d（要求满编）"
            % (_rule.label, len(current["mains"]), _rule.main_limit)], current
    for _round in range(len(REPAIR_ORDER) + 1):
        try:
            code, decoded = code_from_lineup(current["mains"], current["links"], current["hero"],
                                             current["psychic"], current["transforms"],
                                             affix=0 if affix is None else int(affix))
        except (ValueError, FormationCodeError) as exc:
            return None, None, notes, ["阵型代码生成失败：%s" % exc], current
        if not roundtrip_ok(code):
            return None, None, notes, ["阵型代码往返校验失败（encode→decode 不一致）"], current
        errors = lineup_mod._validate_decoded_formation(src, code, roster, None, warnings=notes,
                                                        mode=_mode, bans=_bans)
        errors += _count_errors(decoded, _rule)
        # REC-1 硬不变量：编码后的主精灵数**不得少于**输入的有效主精灵数。
        # 少一只就是「静默丢单位」——宁可把这套判不合法（候选生成阶段跳过它），也绝不收下残阵。
        expected_mains = effective_main_count(current["mains"], current["links"])
        encoded_mains = _main_count(decoded)
        if encoded_mains < expected_mains:
            errors.append("阵型代码丢了主精灵：输入有效主精灵 %d 只，编码后只有 %d 只"
                          % (expected_mains, encoded_mains))
        if not errors:
            return code, decoded, notes, [], current
        text = "；".join(str(item) for item in errors)
        dropped = False
        for field, keywords, label, kinds in REPAIR_ORDER:
            if not any(keyword in text for keyword in keywords):
                continue
            if field == "links":
                remaining = [item for item in current["links"] if item.get("kind") not in kinds]
                if len(remaining) == len(current["links"]):
                    continue          # 这一种类没有可去掉的关联：看下一条规则（不能误判成「已修复」）
                current["links"] = remaining
            else:
                if not current.get(field):
                    continue
                current[field] = [] if field == "transforms" else None
            notes.append("已去掉%s：%s" % (label, errors[0]))
            dropped = True
            break
        if not dropped:
            return None, None, notes, list(errors), current
    return None, None, notes, ["校验多轮仍不通过"], current


# ---------------------------------------------------------------- 候选汇总

def _candidate(code, decoded, source, label, meta, notes, affix=None):
    """候选（阵容元数据一律由最终代码反推，保证 `lineup` 与 `code` 不会打架）。"""
    return {"code": code, "signature": signature_of(decoded), "affix": affix,
            "source": source, "label": label, "meta": dict(meta or {}),
            "lineup": lineup_of_code(decoded),
            "warnings": list(notes or ()), "roundtrip_ok": roundtrip_ok(code),
            "decoded": decoded}


def _generate_candidates_impl(src, roster, capture_dir=None, opponent=None, template_codes=(),
                        max_candidates=100, allow_substitute=True, include_capture=True,
                        include_templates=True, hero_priority=HERO_PRIORITY, log=None,
                        scene_name=None, min_mains=3, mode=None, bans=None, affix=None,
                        benchmark_dir=None, benchmark_codes=None):
    """生成候选（来源 A + 来源 B 合并去重），返回 (候选列表, 统计)。

    `opponent` 不给时先看 `capture_dir` 里有哪些守阵；`scene_name` 给定时按该场景的上阵上限
    裁阵容（例如传奇竞技场 5+1，6 主守阵搬过来要裁到 5 主）；`min_mains` 之下的守阵（残局/坏抓包）不当模板。

    Phase 4：给 mode 时按模式规则（含 5+1 主力上限）与禁用名单生成；所有产出候选都过
    带模式+禁选的 `lineup` 硬校验（banned_species 剔除/安全替换、banned_heroes/psychics 切换）。

    Phase 2（P1-3/P1-4）：`affix` 写进阵型代码的 a 字段（评估口径 = 交付口径）；来源 A/B 统一
    要求满编（`require_full`）；欠编阵容进 `underfull_*` 并尽可能补位，绝不静默收下残阵。
    """
    from . import arena_config

    _mode, _rule, _bans = lineup_mod._resolve_mode(mode, bans)
    if _rule is not None:
        if scene_name in (None, ""):
            scene_name = _rule.scene
        elif scene_name != _rule.scene:
            raise ValueError("模式与场景不一致：%s 对应「%s」，收到「%s」"
                             % (_rule.label, _rule.scene, scene_name))
    main_limit, link_limit = scene_limits(scene_name, mode=_mode)
    log = log or (lambda *_args, **_kwargs: None)
    info, by_base, base_of, bases, full = roster_maps_full(src, roster)
    stats = {"templates_seen": 0, "source_a": 0, "source_b": 0, "source_benchmark": 0, "skipped": 0,
             "skipped_reasons": {}, "deduped": 0, "truncated": False, "substitutions": 0,
             "repairs": 0, "capture": {}, "warnings": [],
             "underfull": {"capture": 0, "template": 0, "backfilled": 0},
             "mode": _mode, "bans": _bans.to_dict()}
    power_of = _owned_power_of(by_base, base_of)
    # REC-4-1：把已经建好的图鉴索引/背包映射交给 validate_lineup 复用，
    # 每套候选因此省掉一次 roster_maps_full（约 30 ms × 候选数）。
    cand_maps = (info, by_base, base_of, bases, full)
    candidates, seen = [], set()
    code_affix = 0 if affix is None else int(affix)

    def skip(reason):
        stats["skipped"] += 1
        key = str(reason).split("：", 1)[0][:40]
        stats["skipped_reasons"][key] = stats["skipped_reasons"].get(key, 0) + 1

    def add(candidate):
        if candidate["signature"] in seen:
            stats["deduped"] += 1
            return False
        seen.add(candidate["signature"])
        candidates.append(candidate)
        return True

    # ---- 来源 C：真实 PVP 战报里的我方胜阵（可选，接在来源 A 之前）----
    # 只做「把战报胜阵并入模板列表」这一件事：后续满编/合法性/去重全部复用来源 A 的同一套
    # 校验路径，因此不会绕过任何既有红线（模式/禁选/本体不重复/满编）。
    benchmark_seen = 0
    if benchmark_dir or benchmark_codes:
        if benchmark_codes is None:
            benchmark_codes = benchmark_template_codes(benchmark_dir, scene_name=scene_name,
                                                       mode=_mode, warnings=stats["warnings"])
        benchmark_list = list(benchmark_codes or ())
        benchmark_seen = len(benchmark_list)
        merged, seen_codes = [], set()
        for code, _label in benchmark_list:
            if code in seen_codes:
                continue
            seen_codes.add(code)
            merged.append(code)
        for code in template_codes or ():
            if code not in seen_codes:
                seen_codes.add(code)
                merged.append(code)
        template_codes = merged
        stats["templates_seen"] += 0           # 真实计数器在下面的循环里按 len(template_codes) 起
        stats["benchmark_seen"] = benchmark_seen

    # ---- 来源 A：本人常用模板（含并入的来源 C 战报胜阵）-----------------
    # benchmark_labels：code → 「战报胜阵 bi_xxxx」，命中即把候选 source 标成 benchmark，
    # 便于报告区分「用户自己的模板」与「真实打过的胜阵」。
    benchmark_labels = dict((code, label) for code, label in (benchmark_codes or ()))
    underfull_templates = []
    if include_templates:
        for index, raw_code in enumerate(template_codes or ()):
            stats["templates_seen"] += 1
            is_benchmark = str(raw_code) in benchmark_labels
            try:
                decoded = decode(str(raw_code))
            except (FormationCodeError, ValueError) as exc:
                skip("阵型代码无法解析：%s" % exc)
                continue
            decoded = normalize_races(decoded, base_of)
            inspected = inspect_code(src, roster, decoded, info, by_base)
            if not inspected["ok"]:
                skip("阵型结构与背包对不上：%s" % (inspected["errors"][0] if inspected["errors"] else ""))
                continue
            if not inspected["mains"]:
                skip("阵型代码里没有我方拥有的主精灵")
                continue
            lineup = _lineup_from_decoded(decoded, inspected, src, hero_priority)
            lineup_notes = []
            lineup = trim_lineup(lineup, main_limit, link_limit, lineup_notes,
                                 power_of=power_of)
            if len(lineup["mains"]) < min_mains:
                skip("模板主精灵不足 %d 只" % min_mains)
                continue
            if main_limit is not None and len(lineup["mains"]) < main_limit:
                # 欠编模板先排队，满编候选不足时再补位（绝不静默收下残阵）
                underfull_templates.append((dict(lineup), index, raw_code,
                                            lineup_notes + ["模板缺编 %d/%d"
                                                            % (len(lineup["mains"]),
                                                               main_limit)]))
                stats["underfull"]["template"] += 1
                skip("模板主精灵不足 %d/%d（缺编）" % (len(lineup["mains"]), main_limit))
                continue
            # REC-3-4（2026-12-05）：来源 A/C 的**每条码保留自己解码出的 a 档位**（不再静默改成
            # 评估全局 affix）。`code_affix` 只有在调用方显式给了 affix 时才是整数，那时一律照用。
            source_affix = code_affix if affix is not None else (decoded.get("a") or 0)
            code, final, notes, errors, _repaired = validate_lineup(src, roster, lineup, base_of,
                                                                     mode=_mode, bans=_bans,
                                                                     power_of=power_of,
                                                                     require_full=True,
                                                                     affix=source_affix,
                                                                     maps=cand_maps)
            notes = lineup_notes + notes
            if code is None:
                skip("模板不合法：%s" % (errors[0] if errors else ""))
                continue
            label = (benchmark_labels[str(raw_code)] if is_benchmark
                     else "模板 %d" % (index + 1))
            meta = {"code": str(raw_code), "index": index}
            if is_benchmark:
                meta["benchmark"] = True
                stats["source_benchmark"] += 1
            else:
                stats["source_a"] += 1
            stats["repairs"] += 1 if notes else 0
            add(_candidate(code, final, "benchmark" if is_benchmark else "template", label,
                           meta, notes, affix=source_affix))
            if is_benchmark:
                stats.setdefault("benchmark_affixes", {})[label] = source_affix
            log("%s 已收（%s）" % (label, "有修复" if notes else "原样可用"))

    # ---- 欠编模板优先补位（REC-2-1）-----------------------------------
    # 旧口径把模板补位放在**守阵迁移之后**，而守阵迁移通常一上来就把 max_candidates 占满，
    # 于是「本人模板缺编 → 补到满编」这条路径在 fast 档永远排不上（实测 squeeas 场
    # `underfull.template=8 / backfilled=0`）。这里先给模板留 `TEMPLATE_BACKFILL_RESERVE` 席，
    # 补到场景 `main_limit`（经典/排位 6、传奇 5）——不是止步于 5 只。
    template_reserve = int(TEMPLATE_BACKFILL_RESERVE)
    if underfull_templates and main_limit is not None and template_reserve > 0:
        for plan, _idx, _raw, base_notes in list(underfull_templates):
            if template_reserve <= 0 or len(candidates) >= max_candidates:
                break
            filled, fill_notes = backfill_lineup(plan, full, by_base, base_of, main_limit,
                                                 power_of=power_of, src=src)
            if filled is None or len(filled["mains"]) < main_limit:
                continue
            code, final, repair_notes, errors, _repaired = validate_lineup(
                src, roster, filled, base_of, mode=_mode, bans=_bans, power_of=power_of,
                require_full=True, affix=code_affix, maps=cand_maps)
            if code is None:
                continue
            notes = list(base_notes) + list(fill_notes) + list(repair_notes or ())
            if not add(_candidate(code, final, "template", "模板补位",
                                   {"code": None, "index": None, "backfilled": True}, notes,
                                   affix=code_affix)):
                continue
            underfull_templates.remove((plan, _idx, _raw, base_notes))
            stats["underfull"]["backfilled"] += 1
            stats["source_a"] += 1
            template_reserve -= 1
            log("模板补位 已收（补到 %d 主）" % main_limit)

    # ---- 来源 B：高分守阵迁移 ----------------------------------------
    underfull_capture = []
    templates = []
    if include_capture and capture_dir:
        templates, capture_stats = capture_templates(capture_dir, scene_name=scene_name, mode=_mode)
        stats["capture"] = capture_stats
        stats["templates_seen"] += len(templates)
        hero_freq = _hero_frequency(templates)
        priority = list(hero_priority) + [skill for skill in hero_freq if skill not in hero_priority]
        for template in templates:
            skeleton, problems = skeleton_of(template)
            if skeleton is None:
                skip("守阵骨架解析失败：%s" % (problems[0] if problems else ""))
                continue
            lineup, notes = lineup_from_skeleton(src, roster, skeleton, info, by_base, base_of, bases,
                                                 allow_substitute=allow_substitute,
                                                 hero_priority=priority, mode=_mode, bans=_bans,
                                                 full=full, power_of=power_of)
            if lineup is None:
                # REC-2-2：守阵迁移失败要能解释「我方没有哪些本体」（旧口径只有一个 source_b=0）
                _note_migration_gap(stats, skeleton, by_base, base_of)
                skip(notes[0] if notes else "守阵无法迁移")
                continue
            stats["substitutions"] += sum(1 for note in notes if "替换为" in note)
            lineup = trim_lineup(lineup, main_limit, link_limit, notes, power_of=power_of)
            if len(lineup["mains"]) < min_mains:
                skip("迁移后的主精灵不足 %d 只" % min_mains)
                continue
            # REC-3-4：守阵迁移保留**守阵自身**的阵型加成（Skeleton.affix = 守阵 addpi），
            # 与来源 A 的「保留原码 a」同一条口径；显式 affix 时才统一覆写。
            source_affix = (code_affix if affix is not None
                            else int(skeleton.get("affix") or 0))
            code, final, repair_notes, errors, _repaired = validate_lineup(
                src, roster, lineup, base_of, mode=_mode, bans=_bans, power_of=power_of,
                require_full=True, affix=source_affix, maps=cand_maps)
            # R2-REC-2（2026-12-05）：`require_full` 在**没有模式规则**（mode=None，例如 CLI 只给
            # `--scene`）时不会生效——`validate_lineup` 只在 `_rule is not None` 时校验满编。
            # 于是排位守阵迁移出 3 主 / 5 主也能静默进池（实测 NessAyy 场 `main_counts`
            # 出现 `{'3': 1, '5': 1, '6': 16}`）。这里按**场景**上限补一道门禁：
            # 欠编一律走 underfull 补位（有席才补），绝不静默收下残阵。
            # 注意：满编要读 `_repaired`（validate_lineup 第 5 个返回值 = 修复后的阵容规格），
            # `final` 是**解码结构**（有 `ps` 没有 `mains`），拿它数主精灵会恒为 0。
            if (code is not None and main_limit is not None
                    and len((_repaired or {}).get("mains") or ()) < int(main_limit)):
                underfull_capture.append((dict(lineup), notes + list(repair_notes or ()),
                                          template, ["迁移后主精灵 %d/%d（欠编）"
                                                     % (len((_repaired or {}).get("mains") or ()),
                                                        main_limit)]))
                stats["underfull"]["capture"] += 1
                skip("迁移后缺编 %d/%d"
                     % (len((_repaired or {}).get("mains") or ()), main_limit))
                continue
            if code is None:
                if main_limit is not None and len(lineup["mains"]) < main_limit:
                    underfull_capture.append((dict(lineup), notes + list(repair_notes or ()),
                                              template, errors))
                    stats["underfull"]["capture"] += 1
                    skip("迁移后缺编 %d/%d" % (len(lineup["mains"]), main_limit))
                    continue
                skip("迁移后不合法：%s" % (errors[0] if errors else ""))
                continue
            notes = notes + repair_notes
            label = "%s 第%s名 %s" % (template["task_name"],
                                       template["rank"] if template["rank"] is not None else "?",
                                       template["name"] or template["uid"])
            cand = _candidate(code, final, "capture", label,
                              {"task": template["task"], "uid": template["uid"],
                               "name": template["name"], "rank": template["rank"],
                               "buff_id": template["buff_id"], "affix": skeleton.get("affix")},
                              notes, affix=source_affix)
            stats["source_b"] += 1
            stats["repairs"] += 1 if repair_notes else 0
            add(cand)
            if len(candidates) >= max_candidates:
                break                              # 已经够数：不再扫后面的守阵（结果与全扫后截断一致）

    # ---- 欠编补位：满编候选不足时才用（显式补到 main_limit，绝不静默收下残阵）----
    if len(candidates) < max_candidates and main_limit is not None:
        pending = ([(plan, notes, None, None, "template") for plan, _idx, _raw, notes
                    in underfull_templates]
                   + [(plan, notes, template, _errors, "capture")
                      for plan, notes, template, _errors in underfull_capture])
        for plan, base_notes, template, _errors, kind in pending:
            if len(candidates) >= max_candidates:
                break
            filled, fill_notes = backfill_lineup(plan, full, by_base, base_of, main_limit,
                                                 power_of=power_of, src=src)
            if filled is None or len(filled["mains"]) < main_limit:
                continue
            label = ("模板补位" if kind == "template"
                     else "%s 第%s名 %s（补位）" % (template["task_name"],
                                                   template["rank"]
                                                   if template["rank"] is not None else "?",
                                                   template["name"] or template["uid"]))
            notes = list(base_notes) + list(fill_notes)
            # 补位是「原来不合法/缺编的残阵」，档位按本次评估口径（显式 affix 或 0）；
            # 来源 A/B 的满编候选各自保留原码/守阵档位，见上面两处 source_affix。
            code, final, repair_notes, errors, _repaired = validate_lineup(
                src, roster, filled, base_of, mode=_mode, bans=_bans, power_of=power_of,
                require_full=True, affix=code_affix, maps=cand_maps)
            if code is None:
                skip("补位后仍不合法：%s" % (errors[0] if errors else ""))
                continue
            notes = notes + list(repair_notes or ())
            meta = ({"code": None, "index": None, "backfilled": True} if kind == "template"
                    else {"task": template["task"], "uid": template["uid"],
                          "name": template["name"], "rank": template["rank"],
                          "buff_id": template["buff_id"], "backfilled": True})
            if add(_candidate(code, final, kind if kind == "capture" else "template",
                              label, meta, notes, affix=code_affix)):
                stats["underfull"]["backfilled"] += 1
                if kind == "template":
                    stats["source_a"] += 1
                else:
                    stats["source_b"] += 1


    # ---- 高价值新核心注入（R2-REC-2）-----------------------------------
    # 只做静态统计：我方已拥有 + 阶位 >= 7 + 守阵库高频出场（>=15 条或 >=15%）+ 候选池 0 次出现。
    # 命中就派 1~2 套满编候选，**插在候选列表最前**（粗筛前块一定覆盖到，不会被早停跳过）；
    # 满编与 protected 保护由 `inject_core_candidates` 内的硬校验兜住。
    meta_core_info = {"enabled": False, "injected": 0, "attempts": 0, "cores": [],
                      "base_races": [], "labels": [], "total_defends": len(templates or ()),
                      "thresholds": {"tier": META_CORE_TIER, "count": META_CORE_MIN_COUNT,
                                       "rate": META_CORE_MIN_RATE},
                      "eligible": [], "missing": []}
    core_frequency = {}
    if templates and len(candidates) >= META_CORE_MIN_POOL and main_limit:
        core_frequency, total_defends = capture_core_frequency(templates, base_of)
        cores, core_scan = high_value_cores(
            src, roster, templates, candidates, base_of=base_of, by_base=by_base, bans=_bans,
            frequency=core_frequency, total_defends=total_defends)
        meta_core_info.update({"enabled": True, "total_defends": int(total_defends),
                               "eligible": core_scan.get("eligible") or [],
                               "missing": core_scan.get("missing") or [],
                               "thresholds": core_scan.get("thresholds") or
                                               meta_core_info["thresholds"]})
        if cores:
            injected, inject_info = inject_core_candidates(
                src, roster, candidates, cores, base_of=base_of, by_base=by_base, full=full,
                power_of=power_of, main_limit=main_limit, hero_priority=hero_priority,
                affix=(code_affix if affix is not None else None), mode=_mode, bans=_bans,
                maps=cand_maps)
            meta_core_info.update(inject_info)
            if injected:
                candidates = injected + candidates
                log("高价值新核心注入 %d 套：%s" % (len(injected),
                                                    "、".join(item["label"] for item in injected)))
        # R2-REC-2（2026-12-05）：**覆盖保护**。截断（`candidates[:max_candidates]`）发生在后面，
        # 旧口径下注入把生力军插到最前，反而可能把「原本已经含有高价值核心」的那几套挤出 18 席
        # ——实测 CLI 带战报胜阵入池时 squeeas / bmz易 的 `7722` 覆盖从 4/1 掉到 **0/0**。
        # 这里按「**稀缺度**」挑代表：某个合格核心在候选池里只出现 1~2 套时最容易被挤掉，
        # 优先给它保一个代表（`meta.core_cover`，粗筛前块据此保护，不会被早停裁掉）。
        # 只挑 `META_CORE_COVER_LIMIT` 个，绝不能把所有含高阶核心的候选都标上——那会让
        # 「前块保护」覆盖整个候选池，早停彻底失效（实测粗筛从 9/18 退回 18/18）。
        eligible_set = set(int(race) for race in (meta_core_info.get("eligible") or ()))
        if eligible_set and candidates:
            positions = {}
            for position, candidate in enumerate(candidates):
                if (candidate.get("meta") or {}).get("meta_core"):
                    continue                      # 注入候选本身就带着核心，不重复标记
                for race in sorted(eligible_set & _lineup_bases(
                        candidate.get("lineup") or {}, base_of)):
                    positions.setdefault(race, []).append(position)
            ranked = sorted(positions.items(),
                            key=lambda item: (len(item[1]),
                                              -int(core_frequency.get(item[0]) or 0),
                                              item[0]))
            for race, slots in ranked[:META_CORE_COVER_LIMIT]:
                candidate = candidates[slots[0]]
                meta = dict(candidate.get("meta") or {})
                covered = list(meta.get("core_cover") or [])
                if race not in covered:
                    covered.append(race)
                meta["core_cover"] = covered
                candidate["meta"] = meta
            # 真正的保护 = **重排**：注入候选 → 带核心覆盖的候选 → 其余（保持原顺序）。
            # 只标 meta 不重排没有意义——截断取的是列表前 `max_candidates` 个。
            injected_rows = [item for item in candidates
                             if (item.get("meta") or {}).get("meta_core")]
            covered_rows = [item for item in candidates
                            if (item.get("meta") or {}).get("core_cover")
                            and not (item.get("meta") or {}).get("meta_core")]
            others = [item for item in candidates
                      if not (item.get("meta") or {}).get("core_cover")
                      and not (item.get("meta") or {}).get("meta_core")]
            candidates = injected_rows + covered_rows + others
            meta_core_info["cover_cores"] = [race for race, _slots
                                             in ranked[:META_CORE_COVER_LIMIT]]
            meta_core_info["cover_counts"] = dict(
                (str(race), len(slots)) for race, slots in ranked[:META_CORE_COVER_LIMIT])
    stats["meta_core_injected"] = int(meta_core_info.get("injected") or 0)
    stats["meta_core"] = dict(meta_core_info, cores=[int(item) for item in meta_core_info["cores"]],
                              base_races=[int(item) for item in meta_core_info["base_races"]])
    # 守阵库出场频次（局部搜索 `counter_sub` 用它挑「高频但精英阵没带」的核心本体）
    stats["core_frequency"] = dict((str(key), int(value))
                                   for key, value in sorted(core_frequency.items()))
    # ---- 截断 ---------------------------------------------------------
    if len(candidates) > max_candidates:
        stats["truncated"] = True
        candidates = candidates[:max_candidates]
    stats["count"] = len(candidates)
    stats["by_source"] = {}
    for candidate in candidates:
        stats["by_source"][candidate["source"]] = stats["by_source"].get(candidate["source"], 0) + 1
    stats["hero_skills"] = _counting(candidate["lineup"]["hero"] for candidate in candidates)
    stats["psychic_skills"] = _counting(candidate["lineup"]["psychic"] for candidate in candidates)
    stats["warnings"] = list(stats.get("capture", {}).get("warnings") or ())
    # REC-2-2：守阵迁移明细（跳过次数 + 缺哪些本体），便于报告解释 source_b 的读数
    stats.setdefault("migration_missing_bases", {})
    stats["migration_skipped"] = int(stats.get("migration_skipped") or 0)
    stats["source_b_count"] = int(stats.get("source_b") or 0)
    # REC-1：交付候选的主精灵数分布（`0/12 条 5 主` 这类回归一眼可见）
    main_counts = {}
    for candidate in candidates:
        count = len((candidate.get("lineup") or {}).get("mains") or ())
        main_counts[count] = main_counts.get(count, 0) + 1
    stats["main_counts"] = dict((str(key), value) for key, value in sorted(main_counts.items()))
    return candidates, stats


def generate_candidates(src, roster, capture_dir=None, opponent=None, template_codes=(),
                        max_candidates=100, allow_substitute=True, include_capture=True,
                        include_templates=True, hero_priority=HERO_PRIORITY, log=None,
                        scene_name=None, min_mains=3, mode=None, bans=None, affix=None,
                        benchmark_dir=None, benchmark_codes=None):
    """候选生成入口（阶段二 A1）：全程包在 `memoized_registry()` 里。"""
    from . import recommend_eval as _eval_mod
    with _eval_mod.memoized_registry():
        return _generate_candidates_impl(
            src, roster, capture_dir=capture_dir, opponent=opponent,
            template_codes=template_codes, max_candidates=max_candidates,
            allow_substitute=allow_substitute, include_capture=include_capture,
            include_templates=include_templates, hero_priority=hero_priority, log=log,
            scene_name=scene_name, min_mains=min_mains, mode=mode, bans=bans, affix=affix,
            benchmark_dir=benchmark_dir, benchmark_codes=benchmark_codes)


def backfill_lineup(plan, full, by_base, base_of, main_limit, power_of=None, src=None):
    """欠编阵容 → 补到 main_limit 只主精灵（返回新规格与中文说明；补不齐返回 None）。

    Phase 2（P1-3）：只挑**未上阵且不与既有本体冲突**的可用本体，评分与 `_substitute` 同源
    （同属性 +4 / 同职业首字 +2 / 归一化战力 0~3），确定性排序；不改动任何 pocket 之外的字段。
    """
    if not main_limit or int(main_limit) <= 0:
        return None, []
    mains = [dict(item) for item in (plan.get("mains") or ())]
    notes = []
    used = set()
    for item in mains:
        base = base_of(item.get("race"))
        if base is not None:
            used.add(base)
    # M5（Round 2）：契约/召唤/同格携带的本体也并进 used——补位时挑到「已经在契约里」的本体，
    # 会撞上本体去重与契约冲突的硬校验，白白浪费一次补位机会（甚至补不满）。
    for link in (plan.get("links") or ()):
        base = base_of(link.get("race"))
        if base is not None:
            used.add(base)
    allowed = set(by_base or ()) - used
    occupied = set(int(item["slot"]) for item in mains if item.get("slot") is not None)
    free_slots = [slot for slot in range(SLOT_COUNT) if slot not in occupied]
    if not free_slots:
        return None, ["没有空位可以补位"]
    # REC-2-4：补位同样避开核心位（英雄技授予者 / 生效通灵师 / 元能技施放者）。
    # 这里的 core（hero/psychic/transforms）来自原 plan，与 `mains` 一起判定谁是核心。
    protected = protected_bases(src, {"mains": mains, "links": plan.get("links") or (),
                                      "hero": plan.get("hero"), "psychic": plan.get("psychic"),
                                      "transforms": plan.get("transforms") or ()},
                                base_of=base_of, by_base=by_base)
    guard = 0
    while len(mains) < int(main_limit) and allowed:
        guard += 1
        if guard > SLOT_COUNT + 1:
            break
        # 目标属性按「已上阵本体的属性众数」推断，缺失时退回战力最高
        counts = {}
        for item in mains:
            record = _record_of(full or {}, base_of(item.get("race")))
            element = str(record.get("attributes") or "").strip()
            if element:
                counts[element] = counts.get(element, 0) + 1
        probe_race = None
        if counts:
            popular = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            for race, record in (full or {}).items():
                if str(record.get("attributes") or "").strip() == popular:
                    probe_race = race
                    break
        replacement = _substitute(full or {}, by_base, used, probe_race, allowed,
                                  full=full, power_of=power_of, src=src,
                                  protected=protected)
        if replacement is None:
            break
        slot = free_slots.pop(0)
        mains.append({"slot": slot, "race": replacement})
        used.add(replacement)
        allowed.discard(replacement)
        notes.append("补位：%d 号格补入 %s" % (slot + 1, _name_of(full or {}, replacement)))
    if len(mains) < int(main_limit):
        return None, notes + ["可用本体不足，补不到 %d 只" % int(main_limit)]
    return {"mains": mains, "links": list(plan.get("links") or ()),
            "hero": plan.get("hero"), "psychic": plan.get("psychic"),
            "transforms": list(plan.get("transforms") or ())}, notes



def capture_core_frequency(templates, base_of=None):
    """守阵模板列表 → `({本体: 出场守阵数}, 守阵总数)`（R2-REC-2，只读统计，不参与胜率）。

    「出场」= 该守阵的精灵记录里出现过这个本体（主精灵 / 契约 / 召唤 / 同格携带都算；
    皮肤按 `base_of` 归并到本体）。**同一守阵同一本体只记 1 次**，与
    `arena.appearance_stats` 的出场率口径一致，但不依赖 `arena` 模块（纯函数，便于单测）。
    """
    counts = {}
    total = 0
    for template in templates or ():
        total += 1
        bases = set()
        for record in (template or {}).get("pets") or ():
            if not isinstance(record, dict):
                continue
            race = _as_int(record.get("r"))
            if race is None:
                continue
            base = base_of(race) if callable(base_of) else race
            base = _as_int(base)
            if base is not None:
                bases.add(base)
        for base in bases:
            counts[base] = counts.get(base, 0) + 1
    return counts, total


def _lineup_bases(lineup, base_of=None):
    """阵容规格（主精灵 + 契约/召唤/同格携带）→ 本体集合（皮肤按 `base_of` 归并）。"""
    out = set()
    for key in ("mains", "links"):
        for item in (lineup or {}).get(key) or ():
            race = _as_int((item or {}).get("race"))
            if race is None:
                continue
            base = base_of(race) if callable(base_of) else race
            base = _as_int(base)
            if base is not None:
                out.add(base)
    return out


def high_value_cores(src, roster, templates, candidates, base_of=None, by_base=None, bans=None,
                     frequency=None, total_defends=None, min_tier=META_CORE_TIER,
                     min_count=META_CORE_MIN_COUNT, min_rate=META_CORE_MIN_RATE):
    """**高价值新核心**候选本体：已拥有 + 高阶 + 守阵高频出场 + 当前候选池 0 次出现。

    R2-REC-2（2026-12-05）：第二轮调研发现 `7722 圣冕黄金·龙尊`（皮肤 7736）已在背包、
    `tier=8` SP 灵初、今日 184 条守阵出场 39 次（21.2%），但因为「战报只赢过 1 场」这条
    「只收胜阵」的来源约束，它进不了候选池。这里只做**静态统计**（官方图鉴 + 守阵库），
    把这类「守阵环境里已经是主流、我方也有」的本体找出来交给注入路径：

    - `tier >= min_tier`（默认 7 = 灵初 SSS 及以上，见 `unit_profile` 的阶位口径）；
    - 守阵出场 `count >= min_count` **或** 出场率 `count / total >= min_rate`；
    - 我方 `by_base` 里有它（皮肤归并后仍算拥有）；
    - **不在**候选池任何一套的阵容里（主精灵与关联都算）；不在禁选名单里。

    返回 `(cores, info)`：`cores` 按（出场次数降序、战力降序、本体升序）确定性排序，
    每项 `{race, name, tier, count, rate, power, quality, era}`；`info` 是报告用的记账。
    """
    from . import arena_config

    info = {"owned": len(by_base or {}), "total_defends": int(total_defends or 0),
            "thresholds": {"tier": int(min_tier), "count": int(min_count),
                             "rate": float(min_rate)},
            "eligible": [], "missing": [], "present": [], "frequency": {}}
    if frequency is None:
        frequency, total = capture_core_frequency(templates, base_of)
        info["total_defends"] = int(total or 0)
    else:
        frequency = dict(frequency or {})
        info["total_defends"] = int(total_defends or info["total_defends"] or 0)
    total = info["total_defends"]
    banned = arena_config.normalize_bans(bans)
    banned_ids = arena_config.expand_banned_species(banned, base_of)
    present = set()
    for candidate in candidates or ():
        present |= _lineup_bases(candidate.get("lineup") or {}, base_of)
    info["present"] = sorted(present)
    cores, eligible = [], []
    for base in sorted(frequency):
        count = int(frequency[base] or 0)
        if count < int(min_count) and (not total or float(count) / total < float(min_rate)):
            continue
        if base not in (by_base or {}):
            continue
        if arena_config.species_is_banned(base, banned_ids, base_of):
            continue
        profile = unit_profile(src, base)
        if int(profile.get("tier") or 0) < int(min_tier):
            continue
        power = 0.0
        for pet in by_base.get(base) or ():
            value = _number(pet.get("power_max")) or _number(pet.get("power")) or 0.0
            power = max(power, float(value))
        item = {"race": base, "name": profile.get("name") or str(base),
                "tier": int(profile.get("tier") or 0), "quality": profile.get("quality"),
                "era": profile.get("era"), "count": count,
                "rate": (float(count) / total) if total else 0.0, "power": round(power, 3)}
        eligible.append(item)
        if base not in present:
            cores.append(item)
    eligible.sort(key=lambda item: (-item["count"], -item["power"], item["race"]))
    cores.sort(key=lambda item: (-item["count"], -item["power"], item["race"]))
    info["eligible"] = [item["race"] for item in eligible]
    info["missing"] = [item["race"] for item in cores]
    info["frequency"] = dict((str(key), int(value)) for key, value in sorted(frequency.items()))
    return cores, info

def refresh_lineup_grants(src, plan, hero_priority=None, banned_heroes=(), banned_psychics=()):
    """阵容变动后重挑英雄技/通灵技（能沿用就沿用；不能沿用换队内第一个合法且未禁用项）。

    与 `recommend_search.SearchContext.refresh_grants` 同口径（同样的 `_granted_for` /
    `hero_candidates` / `psychicsSkillNo` 来源），只是不依赖 `SearchContext` 的实例状态——
    候选生成阶段（R2-REC-2 核心注入）也用它，避免两条路径对「谁还能授予英雄技」判断漂移。
    """
    hero_priority = tuple(hero_priority or HERO_PRIORITY)
    banned_heroes = set(value for value in (_as_int(item) for item in banned_heroes or ())
                        if value is not None)
    banned_psychics = set(value for value in (_as_int(item) for item in banned_psychics or ())
                          if value is not None)
    mains = [dict(item) for item in (plan.get("mains") or ())]
    links = [dict(item) for item in (plan.get("links") or ())]
    granted = _granted_for(src, mains, links)
    available = dict((skill, slots) for skill, slots in (granted or {}).items()
                     if skill not in banned_heroes)
    hero = _as_int(plan.get("hero"))
    if hero not in available:
        hero = _first_priority(available, hero_priority)
    psychic = _as_int(plan.get("psychic"))
    own = []
    for item in mains:
        skill = _psychic_of(src, item.get("race"))
        if skill and skill not in own and skill not in banned_psychics:
            own.append(skill)
    if psychic is None or psychic in banned_psychics or psychic not in own:
        psychic = own[0] if own else None
    return {"mains": mains, "links": links, "hero": hero, "psychic": psychic,
            "transforms": [dict(item) for item in (plan.get("transforms") or ())]}


def swap_main_slot(plan, slot, target, base_of=None):
    """把 `slot` 号格的主精灵换成本体 `target`，同时清掉与它绑定的关联与自身幻元技。

    与 `recommend_search.SearchContext.replace_unit` 的清理口径一致：原主人名下的契约/召唤/
    神使一并去掉（否则会触发「本体去重」硬校验）、新本体若与某个关联重复也一起去掉、
    指向该格的元能技段去掉。**不加位、不删其它格** ⇒ 主精灵数不变（满编不变量）。
    """
    target = int(target)
    out = {"mains": [], "links": [], "hero": plan.get("hero"),
           "psychic": plan.get("psychic"), "transforms": []}
    for item in plan.get("mains") or ():
        race = int(item["race"])
        if int(item["slot"]) == int(slot):
            race = target
        out["mains"].append({"slot": int(item["slot"]), "race": race})
    for item in plan.get("links") or ():
        if int(item.get("owner_slot")) == int(slot):
            continue
        base = _as_int(base_of(item.get("race"))) if callable(base_of) else _as_int(item.get("race"))
        if base == target:
            continue
        out["links"].append(dict(item))
    for item in plan.get("transforms") or ():
        if _as_int(item.get("slot")) == int(slot):
            continue
        out["transforms"].append(dict(item))
    return out


def _slot_preference(plan, target, full=None, base_of=None, protected=(), power_of=None):
    """可替换的主精灵格位（确定性顺序）：先同属性、再战力低、再格号小。

    只保留**非 protected** 位：英雄技授予者 / 生效通灵师 / 元能技施放者绝不替换
    （`protected_bases` 与 `_substitute` 用的是同一份判据）。
    """
    target_element = ""
    if full:
        target_element = str(_record_of(full, target).get("attributes") or "").strip()
    scored = []
    for item in plan.get("mains") or ():
        slot = int(item["slot"])
        base = _as_int(base_of(item.get("race"))) if callable(base_of) else _as_int(item.get("race"))
        if base is None or base in protected:
            continue
        element = ""
        if full:
            element = str(_record_of(full, base).get("attributes") or "").strip()
        same = 0 if (target_element and element == target_element) else 1
        power = 0.0
        if callable(power_of):
            power = float(power_of(base) or 0.0)
        scored.append((same, power, slot))
    scored.sort()
    return [item[2] for item in scored]

def inject_core_candidates(src, roster, candidates, cores, base_of=None, by_base=None,
                           full=None, power_of=None, main_limit=None, hero_priority=None,
                           affix=None, mode=None, bans=None, maps=None,
                           limit=META_CORE_MAX_INJECT):
    """高价值核心 → 从**靠前的满编候选**派生 1~`limit` 套含该核心的合法满编候选。

    R2-REC-2（2026-12-05）的双路径之一（另一条在局部搜索的 `counter_sub`）。硬约束：

    1. **满编不变量**：派生结果的主精灵数必须仍等于 `main_limit`（`validate_lineup(require_full=)`
       之外这里再显式复核一次，任何少一只的结果直接丢弃）；
    2. **protected 保护**：英雄技授予者 / 生效通灵师 / 元能技施放者所在格**绝不替换**
       （`_slot_preference` 已经把它们的本体排除在候选格之外）；
    3. **确定性**：基础候选按（本人模板/战报胜阵优先，其次列表顺序）、格位按（同属性、
       战力低、格号小）排序，同样的输入必然得到同一批代码；
    4. 派生失败（校验不通过 / 与既有候选重复）就换下一个格位、下一套基础候选，绝不伪造。

    每个核心最多试 `META_CORE_ATTEMPTS_PER_CORE` 个（基础候选 × 格位）组合，全局最多
    `META_CORE_MAX_ATTEMPTS` 次——避免某一个「换进去就不合法」的核心把尝试次数吃光，
    后面的核心（例如 `7722`）连一次机会都没有。

    返回 `(injected, info)`：`injected` 按注入顺序（调用方放在候选列表最前，粗筛前块必覆盖），
    `info` = `{enabled, injected, attempts, cores, base_races, labels, failed}`。
    """
    _mode, _rule, _bans = lineup_mod._resolve_mode(mode, bans)
    limit = max(0, int(limit or 0))
    info = {"enabled": bool(limit and cores and main_limit), "injected": 0, "attempts": 0,
            "cores": [], "base_races": [], "labels": [], "failed": []}
    if not info["enabled"]:
        return [], info
    main_limit = int(main_limit)
    ordered = []
    for position, item in enumerate(candidates or ()):
        lineup = (item or {}).get("lineup") or {}
        if len(lineup.get("mains") or ()) < main_limit:
            continue
        rank = 0 if item.get("source") in ("benchmark", "template") else 1
        ordered.append((rank, position, item))
    ordered.sort(key=lambda row: (row[0], row[1]))
    pool = [row[2] for row in ordered]
    seen = set(item.get("signature") for item in (candidates or ()) if item.get("signature"))
    injected = []
    for core in cores or ():
        if info["injected"] >= limit or info["attempts"] >= META_CORE_MAX_ATTEMPTS:
            break
        target = _as_int(core.get("race"))
        if target is None:
            continue
        made = None
        spend = 0
        for base in pool:
            if made is not None or spend >= META_CORE_ATTEMPTS_PER_CORE:
                break
            if info["attempts"] >= META_CORE_MAX_ATTEMPTS:
                break
            lineup = base.get("lineup") or {}
            if target in _lineup_bases(lineup, base_of):
                continue
            plan = {"mains": [{"slot": int(item["slot"]), "race": int(item["race"])}
                              for item in lineup.get("mains") or ()],
                    "links": [dict(item) for item in lineup.get("links") or ()],
                    "hero": lineup.get("hero"), "psychic": lineup.get("psychic"),
                    "transforms": [dict(item) for item in lineup.get("transforms") or ()]}
            protected = protected_bases(src, plan, base_of=base_of, by_base=by_base)
            slots = _slot_preference(plan, target, full=full, base_of=base_of,
                                     protected=protected, power_of=power_of)
            base_affix = base.get("affix") if base.get("affix") is not None else affix
            for slot in slots:
                if (made is not None or spend >= META_CORE_ATTEMPTS_PER_CORE
                        or info["attempts"] >= META_CORE_MAX_ATTEMPTS):
                    break
                info["attempts"] += 1
                spend += 1
                moved = swap_main_slot(plan, slot, target, base_of=base_of)
                moved = refresh_lineup_grants(src, moved, hero_priority=hero_priority,
                                              banned_heroes=_bans.banned_heroes,
                                              banned_psychics=_bans.banned_psychics)
                try:
                    code, decoded_out, notes, errors, repaired = validate_lineup(
                        src, roster, moved, base_of, mode=_mode, bans=_bans,
                        power_of=power_of, require_full=True, affix=base_affix, maps=maps)
                except (KeyError, TypeError, ValueError):
                    continue
                if code is None or decoded_out is None:
                    continue
                # 硬不变量复核（注意：`decoded_out` 是**解码结构**，满编要看修复后的阵容）：
                # 满编 + 目标核心真的在阵上 + 不是既有候选的重复。
                final_lineup = repaired or {}
                if len(final_lineup.get("mains") or ()) != main_limit:
                    continue
                if target not in _lineup_bases(final_lineup, base_of):
                    continue
                signature = signature_of(decoded_out)
                if signature in seen:
                    continue
                meta = {"meta_core": True, "injected_core": target,
                        "injected_core_name": core.get("name"),
                        "injected_core_count": core.get("count"),
                        "injected_core_rate": core.get("rate"),
                        "base_label": base.get("label"), "base_code": base.get("code"),
                        "slot": int(slot), "attempts": spend}
                label = "新核心注入 %s（源自 %s）" % (core.get("name") or target,
                                                     base.get("label") or "候选")
                candidate = _candidate(code, decoded_out, base.get("source") or "capture", label,
                                       meta, list(notes), affix=base_affix)
                seen.add(signature)
                made = candidate
                break
        if made is None:
            info["failed"].append(target)
            continue
        injected.append(made)
        info["injected"] += 1
        info["cores"].append(target)
        info["base_races"].append(target)
        info["labels"].append(made["label"])
    return injected, info


def _counting(values):
    out = {}
    for value in values:
        if value is None:
            continue
        out[str(value)] = out.get(str(value), 0) + 1
    return out


def _hero_frequency(templates):
    """守阵里英雄技的出现次数（高频优先，用于迁移时挑选可授予的英雄技）。"""
    out = {}
    for template in templates or ():
        hero = _as_int((template.get("formation") or {}).get("hs"))
        if hero:
            out[hero] = out.get(hero, 0) + 1
    return out


def _lineup_from_decoded(decoded, inspected, src, hero_priority):
    """来源 A 的代码 → 阵容规格（沿用代码里的英雄技/通灵技/元能技，失败时由 repair 去掉）。"""
    mains = [{"slot": item["p"], "race": item["base"] or item["r"]} for item in inspected["mains"]]
    links = []
    for item in inspected["links"]:
        links.append({"kind": item["kind"], "owner_slot": item["owner"]["p"],
                      "slot": item["linked"]["p"], "race": item["linked"]["base"]})
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    hero = _as_int((sc.get("h") or {}).get("i"))
    psychic = _as_int((sc.get("p") or {}).get("i"))
    transforms = []
    for entry in ((sc.get("ts") or {}).get("s") or ()):
        if not isinstance(entry, dict):
            continue
        skill = _as_int(entry.get("i"))
        if skill is None:
            continue
        selected = entry.get("s") if isinstance(entry.get("s"), list) else []
        first = selected[0] if selected and isinstance(selected[0], dict) else {}
        item = {"skill_id": skill, "slot": first.get("p")}
        if first.get("i") is not None:
            item["index"] = first.get("i")
        transforms.append(item)
    if hero is None or hero not in (inspected.get("granted") or {}):
        granted = inspected.get("granted") or {}
        hero = hero if hero in granted else _first_priority(granted, hero_priority)
    psychic, _notes = _pick_psychic(src, inspected, psychic)
    return {"mains": mains, "links": links, "hero": hero, "psychic": psychic,
            "transforms": transforms}


#: 战报基准目录里「我方胜阵」的默认场景映射（index.json 的 scene 字段 → 推荐场景名）
BENCHMARK_SCENE_NAMES = {"arena": "经典竞技场", "legend": "传奇竞技场", "rank": "排位赛"}


def benchmark_template_codes(benchmark_dir=None, scene_name=None, mode=None, limit=None,
                             warnings=None):
    """真实 PVP 战报里的**我方胜阵** → 阵型代码列表（来源 C）。

    读取 `<benchmark_dir>/index.json` 与各 `battles/<record_key>/record.json`，只收同时满足：

    1. `calibration_ready` 为真（守阵/胜负/攻阵码齐备，不是半截记录）；
    2. `actual_winner` == `own_team_id`（该场**我方实际获胜**——输了的那套阵不该进候选池）；
    3. `attacker_formation_code` 非空且 `decode`/`encode` 往返通过（与 `load_template_codes`
       同一道合法性口径）。

    `scene_name` 给定时只收同场景；`mode` 给定时用 `scene_of_mode` 换算（传奇竞技场 5+1 等）。
    结果按 `created_at` **倒序去重**（同一套阵只留最新一次获胜的记录）。返回 `[(code, label)]`，
    `label` 形如 `战报胜阵 bi_44772349431`，供候选 `meta` 追溯来源。

    目录不存在或 `index.json` 读不了时返回空列表（**不抛错**：战报库是可选增强来源，
    没有它时推荐器仍应按模板库 + 守阵迁移正常工作）。
    """
    from aoqi_client import formation_code as _fc  # 延迟导入：本模块顶层不依赖客户端包

    root = os.path.abspath(benchmark_dir or "")
    if not root or not os.path.isdir(root):
        return []
    index_path = os.path.join(root, "index.json")
    if not os.path.isfile(index_path):
        return []
    try:
        with open(index_path, encoding="utf-8-sig") as stream:
            index = json.load(stream)
    except (OSError, ValueError) as exc:
        if warnings is not None:
            warnings.append("战报基准索引读取失败，已跳过来源 C：%s（%s）" % (index_path, exc))
        return []
    entries = index.get("entries")
    if not isinstance(entries, dict):
        return []
    target_scene = scene_name
    if mode not in (None, ""):
        try:
            from . import arena_config
            rule = arena_config.get_mode_rule(mode, bans=arena_config.EMPTY_BANS)
            target_scene = rule.scene or target_scene
        except Exception:                                       # noqa: BLE001 - 模式解析失败不阻断
            pass
    picked = []
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        item_key = entry.get("record_key") or key
        if not entry.get("calibration_ready"):
            continue
        # index.json 只有 `winner`（己方视角：0 = 我方胜、1 = 敌方胜），没有 `actual_winner`；
        # 两者在 record.json 里同值，这里两种键都认，取到即用。
        winner = entry.get("actual_winner")
        if winner is None:
            winner = entry.get("winner")
        own = entry.get("own_team_id")
        if winner is None or own is None or winner != own:
            continue
        if target_scene:
            scene = BENCHMARK_SCENE_NAMES.get(entry.get("scene") or "")
            if scene is not None and scene != target_scene:
                continue
        record_path = os.path.join(root, "battles", str(entry.get("record_key") or key),
                                   "record.json")
        # 索引里**不写**阵型码（它是采集产物，只在 record.json 里），所以以 record.json 为准；
        # 索引里万一带了同名字段则优先用它，保持兼容。
        code = entry.get("attacker_formation_code")
        if not code and os.path.isfile(record_path):
            try:
                with open(record_path, encoding="utf-8-sig") as stream:
                    code = (json.load(stream) or {}).get("attacker_formation_code")
            except (OSError, ValueError):
                code = None
        if not isinstance(code, str) or not code.strip():
            continue
        code = code.strip()
        # 战报反编出来的代码**没有顶层 `v`**（战报不携带版本号），直接 `game_parse` 会被判
        # 「阵型代码有误」而全军覆没。正确做法：`decode` 读出阵容规格后按官方导出口径
        # **重建一份规范代码**，再走 `roundtrip_ok`（decode↔encode 往返 + game_parse 双校验）。
        # 这样既保住「游戏认这份代码」，又不会因为缺 `v` 误杀全部真实胜阵。
        try:
            decoded = _fc.decode(code)
            lineup = lineup_of_code(decoded)
            code, decoded = code_from_lineup(
                lineup.get("mains") or (), lineup.get("links") or (), lineup.get("hero"),
                lineup.get("psychic"), lineup.get("transforms") or (),
                affix=decoded.get("a") or 0, formation_id=decoded.get("i") or None)
        except Exception as exc:                                # noqa: BLE001
            if warnings is not None:
                warnings.append("战报胜阵 %s 的阵型代码无法重建，已跳过：%s" % (item_key, exc))
            continue
        try:
            if not roundtrip_ok(code):
                continue
        except Exception:                                       # noqa: BLE001
            continue
        picked.append({"key": item_key, "code": code,
                       "created_at": entry.get("created_at") or "",
                       "scene": entry.get("scene"), "decoded": decoded})
    # 采集时间倒序（字符串 ISO 时间可直接比较）；同 code 只留最新
    picked.sort(key=lambda item: (item["created_at"], item["key"]), reverse=True)
    out, seen = [], set()
    for item in picked:
        if item["code"] in seen:
            continue
        seen.add(item["code"])
        out.append((item["code"], "战报胜阵 %s" % item["key"]))
        if limit is not None and len(out) >= int(limit):
            break
    return out


def load_template_codes(path=None, codes=(), warnings=None):
    """读来源 A 的自定义模板：命令行列表 + 文件（每行一个代码，或 JSON 数组/对象）。

    返回 (代码列表, 错误列表)；文件不存在抛 ValueError。
    """
    out = [str(item).strip() for item in codes or () if str(item).strip()]
    if path:
        if not os.path.isfile(path):
            raise ValueError("找不到阵型代码文件：%s" % path)
        with open(path, encoding="utf-8-sig") as stream:
            text = stream.read()
        stripped = text.strip()
        if stripped.startswith("[") or stripped.startswith("{"):
            try:
                data = json.loads(stripped)
            except ValueError as exc:
                raise ValueError("阵型代码文件 JSON 解析失败：%s" % exc)
            found = []
            _collect_codes(data, found)
            out.extend(found)
        else:
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                match = _CODE_LINE.match(line)
                if match:
                    out.append(match.group(1))
                elif warnings is not None:
                    warnings.append("跳过无法识别的行：%s" % line[:40])
    return out, []


def _collect_codes(node, out):
    """从 JSON 结构里递归收集 `AQ…LEGEND` 代码（也认 `{"code": ...}` 与 `{"ps": [...]}` 规格）。"""
    if isinstance(node, str):
        text = node.strip()
        if text.startswith("AQ") and text.endswith("LEGEND"):
            out.append(text)
        return
    if isinstance(node, list):
        for item in node:
            _collect_codes(item, out)
        return
    if isinstance(node, dict):
        for key in ("code", "formation_code", "codes", "templates"):
            if key in node:
                _collect_codes(node[key], out)
                return
        if isinstance(node.get("ps"), list):
            try:
                out.append(encode(node))
            except (FormationCodeError, ValueError):
                pass
            return
        for value in node.values():
            if isinstance(value, (list, dict, str)):
                _collect_codes(value, out)
