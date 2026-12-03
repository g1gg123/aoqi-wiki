"""试用模拟器：同一份战斗输入按不同种子批量运行，并汇总胜负与单位统计。

P09：`summary["speed"]` 给出每方全阵速度与贡献明细，口径与引擎判先手时一致
（`aoqi_sim/engine.py` 的 `begin_round`：只累加 relation.kind 为「主体」的存活单位面板速度，
契约／召唤精灵、神使、异灵、克隆都不参与）。求和复用 `aoqi_sim/lineup.py` 的 `team_speed_detail`
（由 Lead 维护的同一口径函数），取不到时用同一谓词就地兜底并在 `basis` 里注明来源。
"""
import copy

from .engine import Engine
from .era import default_era_id

# 与 lineup.TEAM_SPEED_KINDS 一致（导入失败时的兜底常量；2026-11-29 起克隆不计）
SPEED_KINDS = (None,)
SPEED_NOTE = ("与先手计算同一口径：只计主体（契约／召唤精灵、神使、异灵、克隆都不参与），"
              "取第 1 个大回合开始时的存活状态；这是开战总速度，大回合中的单体速度变化不影响它。"
              "缺面板速度的单位引擎按 0 计入先手，统计单列为 unknown，不能据此宣称确定先手。")


def _mean(values):
    return round(sum(values) / len(values), 4) if values else None


def _display_name(unit):
    """单位统计里的显示名：多形态精灵带上形态名（如「无尽天命·我自不休（空）」），否则同名形态分不清。"""
    name = unit.get("name") or ""
    form = unit.get("form")
    return (name + "（" + str(form) + "）") if name and form else name


def _companions(inp, results):
    """运行中由插件生成的伴生单位（异灵、克隆体）：不在输入里，从日志「伴生」事件补出名称与阵营。"""
    names = {u["uid"]: u.get("name") for u in inp["units"]}
    templates = {u["uid"]: u.get("summon") for u in inp["units"] if u.get("summon")}
    found = {}
    for result in results:
        for e in result.get("log") or []:
            uid = e.get("unit")
            if e.get("type") == "伴生" and uid and uid not in names and uid not in found:
                owner = names.get(e.get("owner"), e.get("owner"))
                if e.get("kind") == "天觉契约":
                    owner = (templates.get(e.get("owner")) or {}).get("name") or owner
                found[uid] = {"uid": uid, "team": int(str(uid).split(":")[0]),
                              "name": "%s（%s）" % (owner, e.get("kind") or "伴生")}
    return list(found.values())


def summarize_units(inp, results):
    """按成功场次平均：输出、承伤、出手次数、存活率、死亡回合；伴生单位排在输入单位之后。"""
    out = []
    for unit in list(inp["units"]) + _companions(inp, results):
        uid = unit["uid"]
        dealt, taken, actions, alive, deaths = [], [], [], [], []
        for result in results:
            d = t = a = 0
            death = None
            for e in result.get("log") or []:
                kind = e.get("type")
                if kind == "伤害":
                    if e.get("actor") == uid:
                        d += e.get("value") or 0
                    if e.get("target") == uid:
                        t += e.get("value") or 0
                elif kind == "出手" and e.get("actor") == uid:
                    a += 1
                elif kind == "死亡" and e.get("unit") == uid and death is None:
                    death = e.get("round")
            dealt.append(d)
            taken.append(t)
            actions.append(a)
            alive.append(1.0 if (result.get("final") or {}).get(uid, {}).get("alive") else 0.0)
            if death is not None:
                deaths.append(death)
        out.append({"uid": uid, "name": _display_name(unit), "team": unit["team"],
                    "alive_rate": _mean(alive), "avg_damage_dealt": _mean(dealt),
                    "avg_damage_taken": _mean(taken), "avg_actions": _mean(actions),
                    "avg_death_round": _mean(deaths)})
    return out


def run_batch(inp, plugins, n, seed, on_battle=None):
    """跑 n 场（第 i 场种子 seed+i）；单场异常记 error，不影响其他场。

    返回体另带 `first_log`：**第一场成功运行**的引擎事件流（只取引用，不复制、不额外占内存）。
    归因（`pvp_calibration.engine_predict` → `first_skill_divergence`）靠它与真实战报按
    (actor, si) 对齐；没有它错判场只能降级成 no_battle_log（Wave 11C Stage 4.3）。
    """
    battles, results = [], []
    first_log = None
    wins = [0, 0]
    unsupported_by_unit = {}
    speed_used = None                              # (明细, 先手方, 场次序号, 取值时机, 来源)
    for i in range(n):
        one = copy.deepcopy(inp)
        one.setdefault("scene", {})["seed"] = seed + i
        row = {"i": i, "seed": seed + i, "winner": None, "reason": None, "rounds": None,
               "alive": None, "unsupported": 0, "error": None}
        result = None
        captured = {}
        try:
            engine = Engine(one, plugins)
            # 在全阵速度判先手的那一刻取明细（存活状态与先手判定完全一致）
            original = engine.begin_round

            def capture(n, _engine=engine, _box=captured, _orig=original):
                out = _orig(n)
                if n == 1 and "detail" not in _box:
                    try:
                        _box["detail"], _box["basis"] = speed_detail_of(_engine)
                        _box["first_team"] = _engine.first_team
                        _box["phase"] = "第 1 个大回合开始（先手判定时）"
                    except Exception as e:         # 统计失败不能影响战斗本身
                        _box["error"] = "全阵速度明细失败：%s：%s" % (type(e).__name__, e)
                return out

            engine.begin_round = capture
            result = engine.run()
            if "detail" not in captured:
                try:
                    captured["detail"], captured["basis"] = speed_detail_of(engine)
                    captured["first_team"] = engine.first_team
                    captured["phase"] = "运行结束（未能在先手判定时取到明细）"
                except Exception as e:
                    captured["error"] = "全阵速度明细失败：%s：%s" % (type(e).__name__, e)
        except Exception as e:                    # 单场失败不影响其他场（规格第三节）
            row["error"] = "运行失败：%s：%s" % (type(e).__name__, e)
        if speed_used is None and captured.get("detail"):
            speed_used = (captured["detail"], captured.get("first_team"), i,
                          captured.get("phase"), captured.get("basis"))
        if result is not None:
            results.append(result)
            if first_log is None:
                first_log = result.get("log")
            final = result.get("final") or {}
            row.update({"winner": result["winner"], "reason": result["reason"], "rounds": result["rounds"],
                        "alive": [sum(1 for u in one["units"] if u["team"] == t and final.get(u["uid"], {}).get("alive"))
                                  for t in (0, 1)],
                        "unsupported": len(result.get("unsupported") or [])})
            if result["winner"] in (0, 1):
                wins[result["winner"]] += 1
            for item in result.get("unsupported") or []:
                key = str(item.get("message", "")).split(" ", 1)[0]
                unsupported_by_unit[key] = unsupported_by_unit.get(key, 0) + 1
        battles.append(row)
        if on_battle is not None:
            on_battle(i, result, row["error"])
    ok = [b for b in battles if b["error"] is None]
    summary = {"wins": wins, "avg_rounds": _mean([b["rounds"] for b in ok]),
               "avg_alive": [_mean([b["alive"][t] for b in ok]) for t in (0, 1)],
               "failed": n - len(ok), "unsupported_total": sum(b["unsupported"] for b in ok),
               "unsupported_by_unit": unsupported_by_unit,
               "speed": speed_summary(speed_used, n, len(ok)),
               # 时代包 ID（Track C 无破坏透出）：缺省回退 lingchu，既有字段名与类型全部不变
               "era": inp.get("era") or default_era_id()}
    return {"summary": summary, "units": summarize_units(inp, results), "battles": battles,
            "first_log": first_log}


# ---------------------------------------------------------------- P09 全阵速度

def _speed_of(unit):
    """单位面板速度；没有该字段返回 None（不是 0）。"""
    if hasattr(unit, "speed"):
        return unit.speed
    panel = unit.get("panel") if isinstance(unit, dict) else getattr(unit, "panel", None)
    return (panel or {}).get("速度")


def speed_detail_local(units, kinds=SPEED_KINDS):
    """兜底实现：与 engine.begin_round 先手求和同一谓词（relation.kind ∈ kinds 且存活）。"""
    out = {}
    for team in (0, 1):
        contributors, unknown = [], []
        total = 0
        for unit in sorted(units, key=lambda u: (int(_spec_of(u).get("team", 0)), _spec_of(u).get("slot") or 0,
                                                 str(_spec_of(u).get("uid")))):
            spec = _spec_of(unit)
            if int(spec.get("team", team)) != team:
                continue
            if not (unit.alive if hasattr(unit, "alive") else spec.get("alive", True)):
                continue
            kind = (spec.get("relation") or {}).get("kind")
            if kind not in kinds:
                continue
            speed = _speed_of(unit)
            if speed is None:
                unknown.append({"uid": spec.get("uid"), "name": spec.get("name"),
                                "reason": "面板没有「速度」字段（缺速度按 0 计入先手）"})
            else:
                total += speed
                contributors.append({"uid": spec.get("uid"), "name": spec.get("name"), "slot": spec.get("slot"),
                                     "relation": kind, "speed": speed})
        out[team] = {"total": total, "contributors": contributors, "unknown": unknown}
    return out


def _spec_of(unit):
    if isinstance(unit, dict):
        return unit
    return getattr(unit, "spec", {}) or {}


def _normalize_detail(raw):
    """校验 lineup.team_speed_detail 的返回形状；形状不对返回 None（改用本地兜底）。"""
    if not isinstance(raw, dict):
        return None
    out = {}
    for team in (0, 1):
        item = raw.get(team, raw.get(str(team)))
        if not isinstance(item, dict) or "total" not in item:
            return None
        out[team] = {"total": item.get("total"),
                     "contributors": item.get("contributors") or [],
                     "unknown": item.get("unknown") or []}
    return out


def speed_detail_of(engine):
    """从引擎实例取全阵速度明细，返回 (明细, 来源说明)。优先复用 lineup.team_speed_detail。

    `lineup.team_speed_detail` 收的是单位输入字典（team/relation/uid/name/slot/panel，alive 可选），
    这里用引擎当前的存活状态与**实时面板**（阵型加成／开战插件可能改过 panel）拼出来，
    保证与 `engine.begin_round` 判先手时读到的 `unit.speed` 一致。
    """
    specs = []
    for unit in engine.units.values():
        spec = dict(getattr(unit, "spec", {}) or {})
        spec["panel"] = getattr(unit, "panel", None) or spec.get("panel") or {}
        spec["alive"] = bool(getattr(unit, "alive", True))
        specs.append(spec)
    try:
        from .lineup import team_speed_detail        # 函数内导入：避免与 lineup 的潜在循环导入
    except ImportError:
        team_speed_detail = None
    if team_speed_detail is not None:
        try:
            detail = _normalize_detail(team_speed_detail(specs))
        except Exception:                            # 签名或形状不匹配时退回本地同一谓词，不影响统计
            detail = None
        if detail is not None:
            return detail, "lineup.team_speed_detail（与先手同一口径）"
    return speed_detail_local(list(engine.units.values())), "batch.speed_detail_local（与先手同一谓词的就地兜底）"


def speed_summary(used, n, ok_count):
    """summary["speed"]：每方全阵速度、主精灵贡献明细、未知贡献与先手方。"""
    if used is None:
        return {"available": False,
                "reason": "没有成功场次，取不到全阵速度明细" if ok_count == 0 else "运行中没有取到全阵速度明细",
                "note": SPEED_NOTE}
    detail, first_team, sample_i, phase, basis = used
    teams = {}
    for team in (0, 1):
        item = detail.get(team) or {}
        unknown = item.get("unknown") or []
        teams[str(team)] = {"total": item.get("total"), "contributors": item.get("contributors") or [],
                            "unknown": unknown, "complete": not unknown}
    return {"available": True, "basis": basis, "sample_i": sample_i, "phase": phase,
            "first_team": first_team, "teams": teams, "kinds": ["主体", "克隆"], "note": SPEED_NOTE}
