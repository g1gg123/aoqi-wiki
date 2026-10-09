"""试用模拟器：同一份战斗输入按不同种子批量运行，并汇总胜负与单位统计。"""
import copy

from .engine import Engine


def _mean(values):
    return round(sum(values) / len(values), 4) if values else None


def _companions(inp, results):
    """运行中由插件生成的伴生单位（异灵、克隆体）：不在输入里，从日志「伴生」事件补出名称与阵营。"""
    names = {u["uid"]: u.get("name") for u in inp["units"]}
    found = {}
    for result in results:
        for e in result.get("log") or []:
            uid = e.get("unit")
            if e.get("type") == "伴生" and uid and uid not in names and uid not in found:
                owner = names.get(e.get("owner"), e.get("owner"))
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
        out.append({"uid": uid, "name": unit.get("name"), "team": unit["team"],
                    "alive_rate": _mean(alive), "avg_damage_dealt": _mean(dealt),
                    "avg_damage_taken": _mean(taken), "avg_actions": _mean(actions),
                    "avg_death_round": _mean(deaths)})
    return out


def run_batch(inp, plugins, n, seed, on_battle=None):
    """跑 n 场（第 i 场种子 seed+i）；单场异常记 error，不影响其他场。"""
    battles, results = [], []
    wins = [0, 0]
    unsupported_by_unit = {}
    for i in range(n):
        one = copy.deepcopy(inp)
        one.setdefault("scene", {})["seed"] = seed + i
        row = {"i": i, "seed": seed + i, "winner": None, "reason": None, "rounds": None,
               "alive": None, "unsupported": 0, "error": None}
        result = None
        try:
            result = Engine(one, plugins).run()
        except Exception as e:                    # 单场失败不影响其他场（规格第三节）
            row["error"] = "运行失败：%s：%s" % (type(e).__name__, e)
        if result is not None:
            results.append(result)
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
               "unsupported_by_unit": unsupported_by_unit}
    return {"summary": summary, "units": summarize_units(inp, results), "battles": battles}
