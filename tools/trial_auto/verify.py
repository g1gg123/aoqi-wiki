# -*- coding: utf-8 -*-
"""战报核对：一场是否「成功」的唯一依据（纯函数）。

修复规格 `docs/superpowers/specs/2026-10-25-精灵试用自动跑批修复-design.md` 4.2 节：
用 `formation_code.game_parse` 解码左右两段代码得到预期阵容，与战报初始单位逐只比对；
再核对英雄技（能核对时）与白板开战生命。界面像素探针只用于「等到某个界面」，
**不参与成功判定**。

本模块不读文件、不加载资源：raceId→本体的映射由调用方注入（`base_of`），
所以可以完全用合成数据测试。
"""
from aoqi_client.formation_code import game_parse
from aoqi_sim.engine import WHITEBOARD_RACES
from aoqi_sim.inputs import slot_from_xy
from aoqi_sim.sources import team_heroes

# 游戏阵型代码里的关联类型：2 = 携带/神使（与主人同格）；其余按独立单位（契约/召唤）处理
LINK_CARRY = 2
ROLE_NAMES = {"main": "主精灵", "link": "契约/召唤精灵", "attach": "同格附属"}
# 白板开战生命 = 设定值 + 实测加成（已知实测 +3632～+5608）；超出这个窗口说明数值被重置或声明写错
WHITEBOARD_HP_BONUS_MAX = 10000


def _int_or_none(value):
    """整数、整数值的浮点数或整数字符串 → int；布尔、空值、其他类型 → None。

    M3 实测（2026-10-26）：战报经 AMF3 解码后大数值是浮点（白板开战生命 1000004539.0），
    不认浮点会把「有值」误判成「战报没有开战生命上限」。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


def _slot_of(entry, default=0):
    """阵型代码里的格子编号（缺省按 0 号格，与官方导入一致）。"""
    slot = entry.get("p")
    if isinstance(slot, int) and not isinstance(slot, bool):
        return int(slot)
    return int(default)


def _fighter_slot(fighter):
    """战报单位的格子编号；缺坐标时返回 None。"""
    position = fighter.get("position")
    if not isinstance(position, dict):
        return None
    x, y = _int_or_none(position.get("x")), _int_or_none(position.get("y"))
    if x is None or y is None:
        return None
    return slot_from_xy(x, y)


def _flags(fighter):
    flags = fighter.get("identity_flags")
    return flags if isinstance(flags, dict) else {}


def _flag_true(fighter, key):
    return _flags(fighter).get(key) is True


def _base_of_race(base_of, race):
    """本体 raceId；映射缺失/异常时退回 race 自身（不把皮肤误当成另一只）。"""
    try:
        value = base_of(race)
    except Exception:  # noqa: BLE001 映射是注入的，坏映射不该让核对崩掉
        return race
    value = _int_or_none(value)
    return race if value is None else value


def expected_side(code):
    """一段阵型代码的预期阵容 → `{"units": [{"slot", "race", "role"}], "hero": int 或 None}`。

    `role`：`main` 主精灵、`link` 独立契约/召唤精灵（占自己的格子）、`attach` 同格附属
    （slot 记主人的格子）。英雄技取 `sc.h.i`；`None`/`-1`/`0`（含字符串形式）表示没有。
    """
    parsed = game_parse(code)
    obj = parsed.get("object") if isinstance(parsed, dict) else None
    units = []
    hero = None
    if isinstance(obj, dict):
        entries = obj.get("ps")
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            slot = _slot_of(entry)
            race = _int_or_none(entry.get("r"))
            if race is None:
                continue
            units.append({"slot": slot, "race": race, "role": "main"})
            link = entry.get("a")
            if not isinstance(link, dict):
                continue
            link_race = _int_or_none(link.get("r"))
            if link_race is None:
                continue
            if entry.get("ar") == LINK_CARRY:
                units.append({"slot": slot, "race": link_race, "role": "attach"})
            else:
                units.append({"slot": _slot_of(link, default=slot),
                              "race": link_race, "role": "link"})
        combo = obj.get("sc")
        if isinstance(combo, dict):
            hero_item = combo.get("h")
            if isinstance(hero_item, dict):
                hero_id = _int_or_none(hero_item.get("i"))
                if hero_id not in (None, 0, -1):
                    hero = hero_id
    return {"units": units, "hero": hero}


# ---------------------------------------------------------------- 单侧核对
def _find_report_unit(fighters, team_indices, unit, matched, base_of):
    """在战报该阵营里找与预期单位对应的那一个：先同格同 race，再同格同一本体。"""
    exact = None
    by_base = None
    for index in team_indices:
        if index in matched:
            continue
        fighter = fighters[index]
        if _fighter_slot(fighter) != unit["slot"]:
            continue
        race = _int_or_none(fighter.get("race_id"))
        if race is None:
            continue
        if race == unit["race"]:
            if exact is None:
                exact = index
        elif _base_of_race(base_of, race) == _base_of_race(base_of, unit["race"]):
            if by_base is None:
                by_base = index
    return exact if exact is not None else by_base


def _match_attach(fighters, team_indices, unit, matched, base_of, label):
    """同格附属：有同本体单位即算出现；不是开战后登场（ibs）时还要求同格。

    返回 `(已配上的下标或 None, 说明, 问题)`：完全没出现只写说明（书灵不建战斗单位）。
    """
    candidates = []
    for index in team_indices:
        if index in matched:
            continue
        race = _int_or_none(fighters[index].get("race_id"))
        if race is None:
            continue
        if (race == unit["race"]
                or _base_of_race(base_of, race) == _base_of_race(base_of, unit["race"])):
            candidates.append(index)
    if not candidates:
        return None, ("%s %d 号格的同格附属（raceId %d）战报里没有："
                      "书灵等不建战斗单位，只记说明" % (label, unit["slot"], unit["race"])), None
    later = [index for index in candidates if _flag_true(fighters[index], "ibs")]
    if later:
        # 天觉等开战后登场在最大空格：只核对种族存在，不核对格子
        return later[0], None, None
    same_slot = [index for index in candidates if _fighter_slot(fighters[index]) == unit["slot"]]
    if same_slot:
        return same_slot[0], None, None
    moved = candidates[0]
    return None, None, ("%s %d 号格：预期同格附属 raceId %d，战报在 %s 号格（且不是开战后登场）"
                        % (label, unit["slot"], unit["race"], _fighter_slot(fighters[moved])))


def _is_alien_companion(slot, race, matched_main):
    """异灵：与某个已配上的主精灵同格、race 号 = 该主精灵战报 race + 1（没有身份标记位）。"""
    if slot is None or race is None:
        return False
    for main_slot, main_race in matched_main:
        if main_slot == slot and main_race is not None and race == main_race + 1:
            return True
    return False


def _check_side(fighters, team, side, matched, base_of, heroes, label, manual_contract=False):
    """核对一侧（把该侧预期单位与战报里该阵营的单位配对），返回问题与说明。"""
    problems = []
    notes = []
    team_indices = [index for index, fighter in enumerate(fighters)
                    if fighter.get("team_id") == team]
    matched_main = []
    for unit in side["units"]:
        if unit["role"] == "attach":
            continue
        index = _find_report_unit(fighters, team_indices, unit, matched, base_of)
        if index is None:
            if unit["role"] == "link" and manual_contract:
                notes.append("%s %d 号格：已声明手选契约兽，跳过代码里的契约/召唤精灵（raceId %d）核对"
                             % (label, unit["slot"], unit["race"]))
                continue
            problems.append("%s %d 号格：预期 %s（raceId %d），战报 无"
                            % (label, unit["slot"], ROLE_NAMES[unit["role"]], unit["race"]))
            continue
        matched.add(index)
        if unit["role"] == "link" and _flags(fighters[index]).get("ics") is False:
            # 2026-10-26 b1-ji-right-1：代码写了契约，游戏却把龙炎当独立精灵上阵（ics 假、
            # 极整场没变身），种族对得上、旧核对放过了；契约标记显式为假就判不一致
            problems.append("%s %d 号格：预期契约/召唤精灵 raceId %d，战报里它不是契约（ics 假）"
                            % (label, unit["slot"], unit["race"]))
        if unit["role"] == "main":
            matched_main.append((unit["slot"], _int_or_none(fighters[index].get("race_id"))))
    for unit in side["units"]:
        if unit["role"] != "attach":
            continue
        index, note, problem = _match_attach(fighters, team_indices, unit, matched, base_of, label)
        if note:
            notes.append(note)
        if problem:
            problems.append(problem)
        if index is not None:
            matched.add(index)
    # 战报该阵营多出来的单位：只允许已知伴生类型（启用手选契约兽时放行 ics=true 的契约/召唤单位）
    for index in team_indices:
        if index in matched:
            continue
        fighter = fighters[index]
        if _flag_true(fighter, "ias"):
            continue                       # 以撒克隆体
        if _flag_true(fighter, "ibs"):
            continue                       # 开战后登场（克隆、天觉）
        slot = _fighter_slot(fighter)
        race = _int_or_none(fighter.get("race_id"))
        if manual_contract and _flag_true(fighter, "ics"):
            notes.append("%s手选契约兽：战报 %s 号格 raceId %s（ics=true）" % (label, slot, race))
            continue
        if _is_alien_companion(slot, race, matched_main):
            continue                       # 秩序异灵（同格、本体 + 1）
        problems.append("%s多出战报里没有的单位：raceId %s（%s 号格）" % (label, race, slot))
    hero = side.get("hero")
    reported = heroes.get(team)
    if hero is None:
        # 代码没写英雄技而战报带了：多半是上一场的英雄技没被导入覆盖，会改面板与伤害
        if reported not in (None, 0, -1):
            problems.append("%s英雄技不一致：代码没有英雄技，战报 %d" % (label, reported))
    else:
        if reported is None:
            notes.append("%s英雄技 %d 无法核对：战报该阵营没有 hs" % (label, hero))
        elif reported in (0, -1):
            problems.append("%s英雄技不一致：预期 %d，战报没有英雄技" % (label, hero))
        elif reported != hero:
            problems.append("%s英雄技不一致：预期 %d，战报 %d" % (label, hero, reported))
    return problems, notes


def _check_sides(fighters, left_team, right_team, expected, base_of, battle,
                 manual_contract_sides=None):
    """按一个朝向核对双方；返回 `{"ok", "problems", "notes"}`。"""
    heroes = team_heroes(battle) if isinstance(battle, dict) else {}
    manual_sides = set(manual_contract_sides or ())
    matched = set()
    problems, notes = [], []
    for side_key, label, team, side in (("left", "左阵", left_team, expected["left"]),
                                        ("right", "右阵", right_team, expected["right"])):
        side_problems, side_notes = _check_side(
            fighters, team, side, matched, base_of, heroes, label,
            manual_contract=(side_key in manual_sides))
        problems.extend(side_problems)
        notes.extend(side_notes)
    return {"ok": not problems, "problems": problems, "notes": notes}


# ---------------------------------------------------------------- 白板开战生命
def _check_whiteboard(fighters, whiteboard, hero_hp=None, teams=None, hero_skill_hp=None):
    """白板开战生命核对：`定值 + 英雄技生命 <= 战报开战生命 - 声明生命 <= 定值 + 英雄技生命 + 10000`。

    `hero_hp` 是调用方注入的 `callable(fighters) -> {team_id: 生命定值}`（见
    `run_batch.whiteboard_hero_hp`：定值由官方 `src["almighty"]` 原文经
    `carry_runtime.hero_hp_value` 解析，校验器不写死数值）。只有 `teams`
    （**已经核对通过的那个朝向**的两个阵营）参与：没确认朝向、或解析不出定值时按 0 算，
    保持原来的严格判定。浮动窗口 0–10000 与其它检测一概不动。

    `hero_skill_hp` 是 `{"left": N, "right": M}`：该场代码声明的**英雄技**属性效果里的
    「生命值提升 N 点」（2026-11-04 B1：7266 英雄技 307266 给己阵精灵 +50000，同阵白板也吃，
    战报 1000054474 = 10 亿 + 50000 + 4474 浮动）。核对时按朝向把对应一侧的加成加进预期。

    多只白板（2026-11-12 t17）：批次 JSON 只有一份**批次级**「生命」声明，而每格白板在游戏里
    各自有一套滑条设定，逐只硬套必然误判（n4-d-41439 就因此停批）。所以白板单位多于 1 只、且
    朝向已确认时改判：只要有一只落在窗口内就算通过，其余只进 rows 并在 notes 里写明「未核对」；
    一只都不在窗口内才失败，并把逐只的差异都列进 problems（不掩盖真实的重置/写错）。单只场次与
    「朝向未确认」仍走原来的逐只严格判定，逐位不变。返回值因此是 (rows, problems, notes)。
    """
    rows = []
    problems = []
    notes = []
    declared = _int_or_none(whiteboard.get("生命"))
    if declared is None:
        return rows, ["批次白板声明缺少「生命」，无法核对白板开战生命"], notes
    bonus_by_team = {}
    if callable(hero_hp) and teams:
        try:
            bonus_by_team = hero_hp(fighters) or {}
        except Exception:  # noqa: BLE001 注入的解析器坏掉时按无加成处理，不能因此误判通过
            bonus_by_team = {}
    checked = []          # [(row, 是否落在窗口内, 不符说明或 None)]，顺序同战报单位
    for fighter in fighters:
        race = _int_or_none(fighter.get("race_id"))
        if race is None or race not in WHITEBOARD_RACES:
            continue
        team = fighter.get("team_id")
        slot = _fighter_slot(fighter)
        max_hp = _int_or_none(fighter.get("max_hp"))
        bonus = _int_or_none(bonus_by_team.get(team)) if team in (teams or ()) else 0
        bonus = bonus if bonus and bonus > 0 else 0
        skill_bonus = 0
        if teams and isinstance(hero_skill_hp, dict):
            side = "left" if team == teams[0] else "right"
            raw = _int_or_none(hero_skill_hp.get(side))
            skill_bonus = raw if raw and raw > 0 else 0
        total_bonus = bonus + skill_bonus
        row = {"team": team, "slot": slot, "max_hp": max_hp, "declared": declared,
               "hero_hp": bonus, "hero_skill_hp": skill_bonus, "diff": None}
        if max_hp is None:
            checked.append((row, False,
                            "白板（%s 阵营 %s 号格）战报没有开战生命上限，无法核对白板声明"
                            % (team, slot)))
            continue
        diff = max_hp - declared
        row["diff"] = diff
        if total_bonus <= diff <= total_bonus + WHITEBOARD_HP_BONUS_MAX:
            checked.append((row, True, None))
            continue
        parts = []
        if bonus:
            parts.append("超级英雄生命定值 +%d" % bonus)
        if skill_bonus:
            parts.append("英雄技属性生命 +%d" % skill_bonus)
        extra = ("（含同阵 %s）" % "、".join(parts)) if parts else ""
        checked.append((row, False,
                        "白板开战生命不符：%s 阵营 %s 号格 战报 %d，声明生命 %d%s"
                        "（差 %d，应在 %d–%d，说明白板数值被重置或声明写错）"
                        % (team, slot, max_hp, declared, extra, diff,
                           total_bonus, total_bonus + WHITEBOARD_HP_BONUS_MAX)))
    rows = [item[0] for item in checked]
    # 单只白板 / 朝向未确认：逐只严格核对，与旧行为逐位相同（teams 为空时加成按 0，多白板也照旧硬核）
    if len(checked) <= 1 or not teams:
        problems = [text for _row, _inside, text in checked if text]
        return rows, problems, notes
    # 多只白板（lineup 禁止同侧多格，实际只会两侧各 1 只）：批次 JSON 只有一份**批次级**「生命」
    # 声明，硬套到每一只必然误判（2026-11-12 t17 定位、n4-d-41439 停批）。只要有一只落在窗口内就
    # 算通过，其余只进 rows 并在 notes 里写明未核对；一只都不在窗口内才失败，并逐只列出差异。
    inside = [item[0] for item in checked if item[1]]
    outside = [item[0] for item in checked if not item[1]]
    inside_desc = "、".join("%s 阵营 %s 号格" % (row["team"], row["slot"]) for row in inside)
    outside_desc = "、".join("%s 阵营 %s 号格" % (row["team"], row["slot"]) for row in outside)
    if not inside:
        problems = [text for _row, _inside, text in checked if text]
        notes.append("多白板场（%d 只）：没有一只落在声明窗口内，逐只列出差异"
                     "（批次只有一份「生命」声明，这一场说明白板数值被重置或声明写错）"
                     % len(checked))
        return rows, problems, notes
    if outside:
        notes.append("多白板场（%d 只）：%s 在声明窗口内 ⇒ 通过；%s 未核对"
                     "（批次只有一份「生命」声明，多白板时按窗口内的那一只判定）"
                     % (len(checked), inside_desc, outside_desc))
    else:
        notes.append("多白板场（%d 只）：%s 都在声明窗口内 ⇒ 通过"
                     % (len(checked), inside_desc))
    return rows, problems, notes


# ---------------------------------------------------------------- 对外入口
def _result(ok, kind, left_team, uncertain, problems, notes, whiteboard=None):
    return {"ok": ok, "kind": kind,
            "orientation": {"left_team": left_team, "uncertain": uncertain},
            "problems": list(problems or []), "notes": list(notes or []),
            "whiteboard": list(whiteboard or [])}


def verify_battle(battle, left_code, right_code, base_of, whiteboard=None, hero_hp=None,
                  hero_skill_hp=None, manual_contract_sides=None):
    """核对一场战报与左右两段代码是否一致。

    返回 `{"ok", "kind", "orientation", "problems", "notes", "whiteboard"}`：

    - `ok`：阵容（与英雄技、白板开战生命）全部通过才为真；
    - `kind`：`None` 通过、`"mismatch"` 阵容/英雄技不一致、`"whiteboard"` 白板开战生命不符；
    - `orientation`：`{"left_team": 左阵对应的战报阵营ID, "uncertain": 两种朝向都对得上}`；
    - `problems`：逐条中文原因（逐格写「左阵 4 号格：预期 …，战报 …」）；
    - `notes`：不影响结果的说明（如「英雄技无法核对」）；
    - `whiteboard`：白板单位的战报开战生命与声明生命之差，以及计入的同阵官方生命定值。

    `base_of` 是 `callable(raceId) -> 本体 raceId`，由调用方注入（批次启动时加载官方图鉴）。
    `hero_hp` 是 `callable(fighters) -> {team_id: 官方超级英雄生命定值}`（可省）：
    只在**朝向核对通过之后**、只对那个朝向的两个阵营计入白板开战生命预期
    （`aoqi_sim.inputs._trial_super_hp` 同一口径，解析实现见 `run_batch.whiteboard_hero_hp`）。
    `hero_skill_hp` 是 `{"left": N, "right": M}`：该场代码声明的英雄技属性效果里的
    「生命值提升 N 点」（实现见 `run_batch.hero_skill_hp`），按朝向计入同阵白板（2026-11-04）。
    """
    if not isinstance(battle, dict):
        return _result(False, "mismatch", None, False, ["战报结构不是对象，无法核对"], [])
    fighters = [fighter for fighter in (battle.get("fighters") or [])
                if isinstance(fighter, dict)]
    expected = {"left": expected_side(left_code), "right": expected_side(right_code)}
    teams = []
    for fighter in fighters:
        team = fighter.get("team_id")
        if team not in teams:
            teams.append(team)
    if len(teams) != 2:
        return _result(False, "mismatch", None, False,
                       ["战报里有 %d 个阵营（预期恰好 2 个）：%s"
                        % (len(teams), "、".join(str(team) for team in teams))], [])
    candidates = []
    for left_team, right_team in ((teams[0], teams[1]), (teams[1], teams[0])):
        checked = _check_sides(fighters, left_team, right_team, expected, base_of, battle,
                               manual_contract_sides=manual_contract_sides)
        candidates.append((left_team, right_team, checked))
    passing = [item for item in candidates if item[2]["ok"]]
    if passing:
        left_team, right_team, checked = passing[0]
        result = _result(True, None, left_team, len(passing) > 1, [], checked["notes"])
        if whiteboard is not None:
            # 只把**已核对通过的那个朝向**的两支阵营的官方生命定值计进去
            rows, problems, board_notes = _check_whiteboard(
                fighters, whiteboard, hero_hp=hero_hp,
                teams=(left_team, right_team), hero_skill_hp=hero_skill_hp)
            result["whiteboard"] = rows
            result["notes"].extend(board_notes)
            if problems:
                result["ok"] = False
                result["kind"] = "whiteboard"
                result["problems"] = problems
        return result
    # 两种朝向都对不上：取不一致项更少的那种朝向的明细（便于用户对照）
    left_team, _right_team, best = min(candidates, key=lambda item: len(item[2]["problems"]))
    return _result(False, "mismatch", left_team, False, best["problems"], best["notes"])
