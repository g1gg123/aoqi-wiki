"""战报重放查看器的数据层：路径校验、扫描回归目录、汇总、对比、读单场重放。

全部是纯函数（只读文件），不依赖 HTTP；webserver.py 把 URL 转到这里。
"""
import json
import os

SCAN_DEPTH = 5                                   # 扫描目录的最大深度
SKIP_DIRS = ("inputs",)                          # 回归的重建输入目录，不含 replay.json，跳过以省时间


class WebDataError(ValueError):
    """请求参数不合法（越界路径等），对应 HTTP 400。"""


def resolve(root, rel):
    """把相对 root 的路径转成绝对路径；拒绝空路径、绝对路径、含 .. 的路径和越界路径。"""
    if not isinstance(rel, str) or not rel.strip():
        raise WebDataError("路径不能为空")
    text = rel.replace("\\", "/")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise WebDataError("只接受相对路径：%s" % rel)
    if ".." in text.split("/"):
        raise WebDataError("路径不能包含 ..：%s" % rel)
    base = os.path.realpath(root)
    full = os.path.realpath(os.path.join(base, *[p for p in text.split("/") if p]))
    if full != base and not full.startswith(base + os.sep):
        raise WebDataError("路径越界：%s" % rel)
    return full


def _rel(root, path):
    return os.path.relpath(path, os.path.realpath(root)).replace(os.sep, "/")


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _summary_totals(run_dir):
    """读 tools/trial_regress.py 写的 summary.json：{场次: [逐点相等, 样本数(, 含区间)]}。"""
    path = os.path.join(run_dir, "summary.json")
    if not os.path.exists(path):
        return None, None, None
    data = _read_json(path)
    exact = sum(v[0] for v in data.values())
    total = sum(v[1] for v in data.values())
    fit = sum(v[2] for v in data.values()) if all(len(v) >= 3 for v in data.values()) else None
    return exact, total, fit


def _case_dirs(run_dir):
    """回归目录下含 replay.json 的直接子目录名，按名称排序。"""
    return sorted(name for name in os.listdir(run_dir)
                  if os.path.isfile(os.path.join(run_dir, name, "replay.json")))


def list_runs(root):
    """扫描 root：回归目录（子目录含 replay.json）与单份重放（自身含 replay.json），各按修改时间倒序。"""
    base = os.path.realpath(root)
    regressions, replays = [], []
    for current, dirs, files in os.walk(base):
        depth = 0 if current == base else _rel(base, current).count("/") + 1
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS) if depth < SCAN_DEPTH else []
        if "replay.json" in files:
            continue
        cases = _case_dirs(current)
        has_summary = os.path.exists(os.path.join(current, "summary.json"))
        if (has_summary and cases) or len(cases) >= 2:
            exact, total, fit = _summary_totals(current)
            regressions.append({"path": _rel(base, current), "mtime": os.path.getmtime(current),
                                "cases": len(cases), "exact": exact, "total": total, "fit": fit})
    for current, dirs, files in os.walk(base):
        depth = 0 if current == base else _rel(base, current).count("/") + 1
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS) if depth < SCAN_DEPTH else []
        parent_summary = os.path.exists(os.path.join(os.path.dirname(current), "summary.json"))
        if "replay.json" in files and not parent_summary:
            replays.append({"path": _rel(base, current),
                            "mtime": os.path.getmtime(os.path.join(current, "replay.json"))})
    regressions.sort(key=lambda r: -r["mtime"])
    replays.sort(key=lambda r: -r["mtime"])
    return {"regressions": regressions, "replays": replays}


def _load_case_checks(run_dir):
    """读每场 replay.json 的 checks；读失败的场次进 errors。"""
    cases, errors = {}, {}
    for name in _case_dirs(run_dir):
        try:
            data = _read_json(os.path.join(run_dir, name, "replay.json"))
            checks = data["checks"]
            if not isinstance(checks, list):
                raise ValueError("checks 不是列表")
            cases[name] = checks
        except (OSError, ValueError, KeyError, TypeError) as e:
            errors[name] = "读取失败：%s" % e
    return cases, errors


def summarize_run(run_dir):
    """一次回归：各模块在全部场次的一致/检验，按失分降序；另给场次 × 模块矩阵与伤害总数。"""
    cases, errors = _load_case_checks(run_dir)
    modules, matrix = {}, {}
    for name, checks in cases.items():
        row = matrix.setdefault(name, {})
        for c in checks:
            key = c.get("key") or c["name"]
            m = modules.setdefault(key, {"key": key, "name": c["name"], "matched": 0, "checked": 0, "worst": []})
            matched, checked = c.get("matched") or 0, c.get("checked") or 0
            m["matched"] += matched
            m["checked"] += checked
            row[key] = [matched, checked]
            if checked > matched:
                m["worst"].append({"case": name, "matched": matched, "checked": checked, "lost": checked - matched})
    for m in modules.values():
        m["lost"] = m["checked"] - m["matched"]
        m["rate"] = round(m["matched"] / m["checked"], 4) if m["checked"] else None
        m["worst"].sort(key=lambda x: -x["lost"])
    ordered = sorted(modules.values(), key=lambda m: -m["lost"])   # sorted 稳定：同失分保留首次出现顺序
    exact, total, fit = _summary_totals(run_dir)
    return {"cases": sorted(cases), "modules": ordered, "matrix": matrix,
            "totals": {"exact": exact, "total": total, "fit": fit}, "errors": errors}


def _totals(run_dir):
    exact, total, fit = _summary_totals(run_dir)
    return {"exact": exact, "total": total, "fit": fit}


def _rate_of(pair):
    return pair[0] / pair[1] if pair and pair[1] else None


def compare_runs(a_dir, b_dir):
    """两次回归逐场、逐模块对比，只列一致数或检验数有变化的项；退步排在前面。"""
    a_cases, _ = _load_case_checks(a_dir)
    b_cases, _ = _load_case_checks(b_dir)
    changes = []
    for case in sorted(set(a_cases) & set(b_cases)):
        a_map = {(c.get("key") or c["name"]): c for c in a_cases[case]}
        b_map = {(c.get("key") or c["name"]): c for c in b_cases[case]}
        for key in list(a_map) + [k for k in b_map if k not in a_map]:
            x, y = a_map.get(key), b_map.get(key)
            pa = [x.get("matched") or 0, x.get("checked") or 0] if x else None
            pb = [y.get("matched") or 0, y.get("checked") or 0] if y else None
            if (pa or [0, 0]) == (pb or [0, 0]):        # 一边没有该模块、另一边 0/0 不算变化（新增模块时会刷屏）
                continue
            changes.append({"case": case, "key": key, "name": (y or x)["name"], "a": pa, "b": pb})

    def order(item):
        ra, rb = _rate_of(item["a"]), _rate_of(item["b"])
        worse = ra is not None and rb is not None and rb < ra
        diff = abs((item["b"] or [0])[0] - (item["a"] or [0])[0])
        return (0 if worse else 1, -diff, item["case"], item["key"])

    changes.sort(key=order)
    return {"a": _totals(a_dir), "b": _totals(b_dir), "changes": changes,
            "only_a": sorted(set(a_cases) - set(b_cases)), "only_b": sorted(set(b_cases) - set(a_cases))}


UNIT_FIELDS = ("uid", "team", "fighter_id", "race_id", "name", "slot", "element", "relation", "tags", "initial")


def _inside(root, path):
    base = os.path.realpath(root)
    full = os.path.realpath(path)
    return full == base or full.startswith(base + os.sep)


def _find_input(root, replay_dir, program_dir, ref):
    """找 replay.json 的 input 文件；返回 (路径, 错误原因)。"""
    if not ref:
        return None, "重放结果没有记录输入文件，九宫格无法显示开战状态"
    # 相对路径依次试：replay.json 所在目录、程序目录、数据根目录的上一级（命令行里常写 output/… 这种相对仓库根的路径）
    candidates = [ref] if os.path.isabs(ref) else [os.path.join(replay_dir, ref), os.path.join(program_dir, ref),
                                                   os.path.join(os.path.dirname(os.path.realpath(root)), ref)]
    for path in candidates:
        if os.path.isfile(path):
            if not _inside(root, path):
                return None, "输入文件不在查看器根目录内：%s" % ref
            return path, None
    return None, "找不到输入文件：%s" % ref


def load_replay(root, replay_dir, program_dir):
    """单场 replay.json 原样返回，另加 units（输入文件中的单位静态信息）与 units_error。"""
    data = _read_json(os.path.join(replay_dir, "replay.json"))
    path, error = _find_input(root, replay_dir, program_dir, data.get("input"))
    units = None
    team_sides = None
    if path is not None:
        try:
            inp = _read_json(path)
            team_sides = _team_sides(inp)
            raw = inp.get("units") or []
            units = []
            for u in raw:
                item = {k: u.get(k) for k in UNIT_FIELDS}
                item["max_hp"] = (u.get("panel") or {}).get("生命")
                units.append(item)
        except (OSError, ValueError, AttributeError) as e:
            units, error = None, "输入文件读取失败：%s" % e
    data["units"], data["units_error"] = units, error
    if team_sides:
        data["team_sides"] = team_sides
    _backfill_attack(data, replay_dir, root, program_dir)
    _backfill_turns(data, replay_dir, root, program_dir)
    return data


def _find_inspection(root, replay_dir, program_dir, ref):
    """找 replay.json 的 inspection 文件；返回 (路径, 错误原因)。"""
    if not ref:
        return None, "重放结果没有记录战报检查文件"
    candidates = [ref] if os.path.isabs(ref) else [os.path.join(replay_dir, ref), os.path.join(program_dir, ref),
                                                   os.path.join(os.path.dirname(os.path.realpath(root)), ref)]
    for path in candidates:
        if os.path.isfile(path):
            if not _inside(root, path):
                return None, "战报检查文件不在查看器根目录内：%s" % ref
            return path, None
    return None, "找不到战报检查文件：%s" % ref


def _backfill_attack(data, replay_dir, root, program_dir):
    """旧版 replay.json 的诊断记录补齐 attack 与 locate_hint。"""
    if not isinstance(data, dict):
        return
    diag = data.get("protocol_diagnostics")
    if not isinstance(diag, dict):
        return
    records = diag.get("records")
    if not records or not isinstance(records, list):
        return
    if any("attack" in r for r in records if isinstance(r, dict)):
        return

    path, error = _find_inspection(root, replay_dir, program_dir, data.get("inspection"))
    if path is None:
        data["attack_note"] = "旧版重放结果：攻击结算无法补齐（%s）" % error
        return

    try:
        insp = _read_json(path)
        battles = insp.get("battles") or []
        if not battles:
            data["attack_note"] = "旧版重放结果：攻击结算无法补齐（战报检查文件中没有战斗）"
            return
        battle = None
        battle_id = data.get("battle_id")
        if battle_id is not None:
            for b in battles:
                if isinstance(b, dict) and b.get("battle_id") == battle_id:
                    battle = b
                    break
        if battle is None:
            battle = battles[0]

        from aoqi_sim import replay
        actions = replay._diagnostic_actions(battle)
        psychics = replay.psychic_events(battle)
        act_by_index = {a.get("index"): a for a in actions if isinstance(a, dict) and a.get("index") is not None}

        for r in records:
            if not isinstance(r, dict):
                continue
            rec_idx = r.get("record")
            act = act_by_index.get(rec_idx)
            if act is not None:
                r["attack"] = replay._record_attack(act)
                if act.get("kind") == "representer_event":
                    r["locate_hint"] = "psychic_deferred" if rec_idx in psychics else "sync_only"
                else:
                    r["locate_hint"] = None
            else:
                r["attack"] = None
                if r.get("kind") == "representer_event":
                    r["locate_hint"] = "psychic_deferred" if rec_idx in psychics else "sync_only"
                else:
                    r["locate_hint"] = None
            if r.get("attack"):
                r["has_diagnostics"] = True

        data["attack_backfilled"] = True
    except Exception as e:
        data["attack_note"] = "旧版重放结果：攻击结算无法补齐（%s）" % e



def _backfill_turns(data, replay_dir, root, program_dir):
    """旧版 replay.json 的诊断记录补齐完整回合字段（round / player_round / regular）。

    与 `_backfill_attack` 找同一份 inspection.json，按 record ↔ actions[].index 对齐。
    只改响应，不写回文件；补不了时写 turns_note，前端退回逐条平铺显示。
    """
    if not isinstance(data, dict):
        return
    diag = data.get("protocol_diagnostics")
    if not isinstance(diag, dict):
        return
    records = diag.get("records")
    if not records or not isinstance(records, list):
        return
    if any("player_round" in r for r in records if isinstance(r, dict)):
        return

    path, error = _find_inspection(root, replay_dir, program_dir, data.get("inspection"))
    if path is None:
        data["turns_note"] = "旧版重放结果缺少完整回合字段，协议诊断按记录逐条显示（%s）" % error
        return

    try:
        insp = _read_json(path)
        battles = insp.get("battles") or []
        if not battles:
            data["turns_note"] = "旧版重放结果缺少完整回合字段，协议诊断按记录逐条显示（战报检查文件中没有战斗）"
            return
        battle = None
        battle_id = data.get("battle_id")
        if battle_id is not None:
            for b in battles:
                if isinstance(b, dict) and b.get("battle_id") == battle_id:
                    battle = b
                    break
        if battle is None:
            battle = battles[0]

        from aoqi_sim import replay
        actions = replay._diagnostic_actions(battle)
        act_by_index = {a.get("index"): a for a in actions if isinstance(a, dict) and a.get("index") is not None}

        filled = 0
        for r in records:
            if not isinstance(r, dict):
                continue
            act = act_by_index.get(r.get("record"))
            if act is None:
                continue
            r["round"] = act.get("reported_round_number")
            r["player_round"] = act.get("reported_player_round_number")
            r["regular"] = act.get("from_normal_queue")
            filled += 1
        if filled:
            data["turns_backfilled"] = True
        else:
            data["turns_note"] = "旧版重放结果缺少完整回合字段，协议诊断按记录逐条显示（战报检查文件里没有对应记录）"
    except Exception as e:
        data["turns_note"] = "旧版重放结果缺少完整回合字段，协议诊断按记录逐条显示（%s）" % e


def _team_sides(inp):
    """带左右阵来源信息的输入：战报队伍 → 左右阵：不交换时队 0 = 左阵、队 1 = 右阵，交换时相反。

    只认 `sources.trial_replay`（来源信息中写入的 swap 标记）；其他重放没有左右阵对应，返回 None。
    """
    info = ((inp.get("sources") or {}).get("trial_replay")) if isinstance(inp, dict) else None
    if not isinstance(info, dict):
        return None
    swap = info.get("swap") is True
    return {"0": "右阵" if swap else "左阵", "1": "左阵" if swap else "右阵"}
