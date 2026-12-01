# -*- coding: utf-8 -*-
"""阵型代码合法性预检（纯函数薄封装）。

进游戏前先用 `formation_code.game_parse`（复刻官方导入检查）过一遍，挡掉明显
非法代码、减少无效场次。**不重写解析逻辑**，只把结果整理成预检需要的字段。

2026-11-29 新增三条**游戏硬规则**（离线、不需要图鉴，任何 `--dry-run` / 真跑必拦）：

1. 单阵主精灵最多 6 只（`MAX_MAIN_PETS`）；契约/召唤精灵写在召唤者的 `a` 里，
   不再单独占一条 `ps`；
2. 白板精英 `166645` 每侧最多 1 只（游戏 `PET_ELITE` 只有 `id=10001` 一条）；
3. 同侧不允许同一 `raceId` 重复独立站位（`ar=2` 同格携带不算独立站位）。
"""
from aoqi_client.formation_code import game_parse

MAX_MAIN_PETS = 6
WHITEBOARD_RACE = 166645
MAX_WHITEBOARD_ELITES = 1
LINK_SUMMON = 1


def _race_id(value):
    """`r` 字段 → int；不是 int（含 bool）返回 None。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _slot_text(slot):
    """格子号的中文写法；非法格号写 `?`（非法代码本身由 game_parse 报）。"""
    if isinstance(slot, bool) or not isinstance(slot, int):
        return "?"
    return str(slot)


def independent_entries(obj):
    """本侧所有**独立占格**精灵：`[(格子, raceId, 条目)]`。

    - `ps` 每一项都占自己的格子；
    - `ar == 1`（召唤/契约）的关联精灵也占自己的格子，且 `a.p` 与主人不同时单独计入；
    - `ar == 2`（携带/神使，与主人同格）不单独占格，不计入。
    """
    entries = []
    if not isinstance(obj, dict):
        return entries
    for entry in obj.get("ps") or []:
        if not isinstance(entry, dict):
            continue
        owner_slot = entry.get("p")
        if isinstance(owner_slot, bool) or not isinstance(owner_slot, int):
            owner_slot = None
        entries.append((owner_slot, entry.get("r"), entry))
        link = entry.get("a")
        if not isinstance(link, dict) or entry.get("ar") != LINK_SUMMON:
            continue
        if link.get("p") == entry.get("p"):
            continue
        link_slot = link.get("p")
        if isinstance(link_slot, bool) or not isinstance(link_slot, int):
            link_slot = owner_slot
        entries.append((link_slot, link.get("r"), link))
    return entries


def _whiteboard_count(obj):
    """`ps` 与嵌套 `a` 里白板 `166645` 的出现次数（含同格携带）。"""
    count = 0
    for entry in obj.get("ps") or []:
        if not isinstance(entry, dict):
            continue
        if _race_id(entry.get("r")) == WHITEBOARD_RACE:
            count += 1
        link = entry.get("a")
        if isinstance(link, dict) and _race_id(link.get("r")) == WHITEBOARD_RACE:
            count += 1
    return count


def _formation_rule_errors(obj):
    """游戏硬规则 1–3（不需要图鉴）：返回中文错误列表。"""
    errors = []
    main_pets = obj.get("ps") or []
    if len(main_pets) > MAX_MAIN_PETS:
        errors.append("主精灵数量为 %d 只，超过单阵上限 %d 只"
                      "（契约/召唤精灵应写在召唤者的 a 里而非单列 ps），游戏无法导入"
                      % (len(main_pets), MAX_MAIN_PETS))
    whiteboards = _whiteboard_count(obj)
    if whiteboards > MAX_WHITEBOARD_ELITES:
        errors.append("白板精英（%d）出现 %d 只，但精灵试用每侧最多只能上阵 %d 只白板，游戏无法导入"
                      % (WHITEBOARD_RACE, whiteboards, MAX_WHITEBOARD_ELITES))
    slots_by_race = {}
    for slot, race, _entry in independent_entries(obj):
        race = _race_id(race)
        if race is None or race == WHITEBOARD_RACE:   # 白板已由规则 2 报，不重复报
            continue
        slots_by_race.setdefault(race, []).append(slot)
    for race, slots in sorted(slots_by_race.items()):
        if len(slots) >= 2:
            errors.append("同侧重复上阵精灵 %d（格子 %s），游戏不允许同精灵重复站位"
                          % (race, "、".join(_slot_text(slot) for slot in slots)))
    return errors


def precheck_code(code):
    """一条阵型代码 → `{"ok": bool, "errors": [...], "warnings": [...]}`。

    `errors` 非空就表示游戏会拒绝导入（「阵型代码有误，导入失败」/「已过期」）；
    `warnings` 不影响导入，但和官方预期不一致，建议先看一眼。

    `game_parse` 通过后还会查三条不需要图鉴的游戏硬规则（主精灵上限、白板数量、
    同侧重复精灵）；命中任意一条同样返回 `ok=False`。
    """
    result = game_parse(code)
    errors = list(result.get("errors") or [])
    warnings = list(result.get("warnings") or [])
    obj = result.get("object")
    if result.get("ok") and isinstance(obj, dict):
        errors.extend(_formation_rule_errors(obj))
    return {
        "ok": bool(result.get("ok")) and not errors,
        "errors": errors,
        "warnings": warnings,
    }


def _side_errors(label, result):
    """把一侧的 errors 加上「我方/对手」前缀；没有 errors 也给一条兜底原因。"""
    if result.get("errors"):
        return ["%s：%s" % (label, message) for message in result["errors"]]
    return ["%s：阵型代码不合法（未给出具体原因）" % label]


def precheck_experiment(exp):
    """一条实验的左右两串代码各预检一次，返回两边结果与总体 ok。

    返回 `{"ok", "left", "right", "errors"}`：`errors` 是带「我方/对手」前缀的
    中文原因，可以直接拼进失败原因或打印。
    """
    exp = exp if isinstance(exp, dict) else {}
    left = precheck_code(exp.get("left_code"))
    right = precheck_code(exp.get("right_code"))
    errors = []
    if not left["ok"]:
        errors.extend(_side_errors("我方", left))
    if not right["ok"]:
        errors.extend(_side_errors("对手", right))
    return {"ok": left["ok"] and right["ok"], "left": left, "right": right, "errors": errors}
