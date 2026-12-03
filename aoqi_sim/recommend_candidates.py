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
    "fast": {"max_candidates": 18, "coarse_seeds": 3, "fine_top_k": 6, "fine_seeds": 8,
             "max_rounds": 10, "refine_top_k": 4, "refine_seeds": 4},
    "standard": {"max_candidates": 90, "coarse_seeds": 3, "fine_top_k": 20, "fine_seeds": 30,
                 "max_rounds": None, "refine_top_k": 5, "refine_seeds": 30},
    "deep": {"max_candidates": 120, "coarse_seeds": 5, "fine_top_k": 20, "fine_seeds": 30,
             "max_rounds": None, "refine_top_k": 8, "refine_seeds": 30},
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
               "refine_seeds": "refine_seeds"}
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
    for key in ("refine_top_k", "refine_seeds"):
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


# ---------------------------------------------------------------- 阵型代码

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
    entries = {}
    for item in mains or ():
        slot = int(item["slot"])
        if not 0 <= slot < SLOT_COUNT:
            raise ValueError("站位格号应为 0–8：%r" % (slot,))
        entries[slot] = {"p": slot, "r": int(item["race"])}
    for item in links or ():
        owner_slot = int(item["owner_slot"])
        slot = int(item["slot"])
        owner = entries.get(owner_slot)
        if owner is None:
            continue                       # 主人不在阵里：这条关联没有落点，丢掉
        if "a" in owner:
            continue                       # 一个主人只能挂一个关联（阵型代码格式限制）
        kind = item.get("kind") or "契约"
        if kind == "神使":
            owner["ar"] = 2
            owner["a"] = {"p": owner_slot, "r": int(item["race"])}
        else:
            if slot in entries:
                entries.pop(slot)          # 契约/召唤精灵不单独占 ps 条目（官方写法）
            owner["ar"] = 1                # 游戏 SpreadPet.R_SUMMON=1（契约与召唤都必须带 ar=1）
            owner["a"] = {"p": slot, "r": int(item["race"])}
    ps = [entries[slot] for slot in sorted(entries)]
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
        linked = {"p": link_pet.get("slot", slot["slot"]), "r": link_pet["race_id"],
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

#: 官方名称里的**时代标记** → 阶位分。`[炫彩]` 是外观（皮肤）标记，不计阶位。
ERA_TIERS = {"灵初": 3, "神运": 2, "星迹": 1}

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


def _era_of(name):
    """官方名称 → 时代标记（`[灵初]` 等）；没有标记或标记不在表里返回空串。"""
    match = _ERA_MARK.match(str(name or ""))
    if not match:
        return ""
    mark = match.group(1).strip()
    return mark if mark in ERA_TIERS else ""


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


def _build_profile(src, race):
    """本体 → 只读静态画像（`tier`/`tags`/`quality`/`era`/`name`）。"""
    dictionary = (src or {}).get("dictionary") or {}
    pet = dictionary.get(str(race)) or {}
    base = _as_int(pet.get("groupRaceId")) or _as_int(race)
    group = dictionary.get(str(base)) or pet
    quality = str(group.get("quality") or pet.get("quality") or "").strip()
    name = str(group.get("orgName") or pet.get("orgName") or "")
    era = _era_of(name)
    tier = int(QUALITY_TIERS.get(quality, 0)) + int(ERA_TIERS.get(era, 0))
    text = _skill_text_of(src, race)
    tags = _tag_hits(text)
    if _as_int(group.get("heroSkillNo")) or _as_int(pet.get("heroSkillNo")):
        tags.append("英雄技")
    return {"race": base, "name": name, "quality": quality, "era": era, "tier": tier,
            "tags": tuple(sorted(tags)), "text_chars": len(text)}


def unit_profile(src, race):
    """单只精灵的形态/机制画像（只读官方静态数据，按 `src` 缓存，避免重复解析）。

    返回 `{race, name, quality, era, tier, tags}`；资源缺失或结构异常时返回全 0/空画像，
    绝不抛异常（替换评分不能因为图鉴缺一只就崩）。
    """
    empty = {"race": race, "name": str(race), "quality": "", "era": "", "tier": 0,
             "tags": (), "text_chars": 0}
    if not isinstance(src, dict):
        return empty
    cache = src.get("_unit_profile_cache")
    if not isinstance(cache, dict):
        cache = {}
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
    profiles = {}
    if src is not None:
        for race in sorted(full if full is not None else ()):  # 只在替换池上算，确定性且省时
            profiles[race] = unit_profile(src, race)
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
    substitutions = 0
    for item in missing:
        base = base_of(item["race"]) if allow_substitute else None
        replacement = None
        if allow_substitute:
            replacement = _substitute(bases, by_base, seat_used, base or item["race"], allowed_bases,
                                      full=full, power_of=power_of, src=src)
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
    kept = []
    for item in current.get("mains") or ():
        base = base_of(item.get("race"))
        if base is not None and base in blocked:
            slot = item.get("slot", -1)
            replacement = _substitute(full or bases, by_base, used, base, allowed,
                                      full=full, power_of=power_of)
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
                    require_full=False, affix=None):
    """阵容规格 → (阵型代码, 解码结构, notes, errors, 修复后的阵容)；逐个去掉可选部件直到通过门禁。

    Phase 4：给 mode 时按模式上阵上限裁剪（传奇 5+1 先裁到 5 主），并按禁用名单剔除/替换
    banned_species（含皮肤归并）、切换 banned_heroes / banned_psychics；返回的候选 100% 过
    带模式与禁选的合法性门禁。修复顺序见 REPAIR_ORDER。

    Phase 2：require_full=True 时要求**满编**（主精灵数 == 规则上限），欠编直接判不合法；
    affix 给定时写进阵型代码的 a 字段（评估口径与交付口径一致）。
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
    maps = None
    full = None
    info = by_base = bases = None
    if ((_rule is not None and len(current["mains"]) > _rule.main_limit)
            or not _bans.is_empty() or require_full):
        info, by_base, base_of_fn, bases, full = roster_maps_full(src, roster)
        base_of = base_of or base_of_fn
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


def generate_candidates(src, roster, capture_dir=None, opponent=None, template_codes=(),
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
            code, final, notes, errors, _repaired = validate_lineup(src, roster, lineup, base_of,
                                                                     mode=_mode, bans=_bans,
                                                                     power_of=power_of,
                                                                     require_full=True,
                                                                     affix=code_affix)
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
                           meta, notes, affix=code_affix))
            log("%s 已收（%s）" % (label, "有修复" if notes else "原样可用"))

    # ---- 来源 B：高分守阵迁移 ----------------------------------------
    underfull_capture = []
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
                skip(notes[0] if notes else "守阵无法迁移")
                continue
            stats["substitutions"] += sum(1 for note in notes if "替换为" in note)
            lineup = trim_lineup(lineup, main_limit, link_limit, notes, power_of=power_of)
            if len(lineup["mains"]) < min_mains:
                skip("迁移后的主精灵不足 %d 只" % min_mains)
                continue
            code, final, repair_notes, errors, _repaired = validate_lineup(
                src, roster, lineup, base_of, mode=_mode, bans=_bans, power_of=power_of,
                require_full=True, affix=code_affix)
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
                              notes, affix=code_affix)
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
            code, final, repair_notes, errors, _repaired = validate_lineup(
                src, roster, filled, base_of, mode=_mode, bans=_bans, power_of=power_of,
                require_full=True, affix=code_affix)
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
    return candidates, stats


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
                                  full=full, power_of=power_of, src=src)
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
