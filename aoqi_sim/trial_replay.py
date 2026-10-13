"""试用回放：读战报、单位对号、构建输入、开战初值检查。"""
import copy
import json
import struct

from aoqi_client.battle_report import inspect_messages, inspect_pcap
from aoqi_client.pcap import PcapError

from .assemble import SPIRIT_COMPANIONS
from .companion import CompanionError, companion_spec, summon_spec
from .inputs import (_identify_aliens, _identify_clones, observation_fields,
                     skill_book_from_report, slot_from_xy)
from .lineup import _base_of, trial_input
from .model import normalize_input

PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
INITIAL_FIELDS = ("max_hp", "hp", "vigour", "shield", "element")


class TrialReplayError(ValueError):
    """试用回放错误（带中文明细列表）。"""

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = list(details or [])


def read_report(name, data, ports=(8000, 8001), skill_execute=None):
    """读取战报文件（pcapng 或 JSON），返回检查结果与可选场次列表。"""
    if isinstance(data, (bytes, bytearray)) and data.startswith(PCAPNG_MAGIC):
        inspection = None
        for port in ports:
            try:
                inspection = inspect_pcap(data, port=port, skill_execute=skill_execute)
            except (PcapError, Exception) as exc:
                return {"name": name, "error": str(exc), "inspection": None, "battles": []}
            if inspection.get("status") == "found":
                break
        else:
            ports_text = "、".join(str(p) for p in ports)
            return {
                "name": name,
                "error": "抓包里没有找到战报（已试端口 %s）" % ports_text,
                "inspection": inspection,
                "battles": [],
            }
    else:
        raw_bytes = bytes(data) if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8")
        if raw_bytes.startswith(b"\xef\xbb\xbf"):
            try:
                text = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                return {"name": name, "error": "文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）",
                        "inspection": None, "battles": []}
        elif raw_bytes.startswith(b"\xff\xfe") or raw_bytes.startswith(b"\xfe\xff"):
            try:
                text = raw_bytes.decode("utf-16")
            except UnicodeDecodeError:
                return {"name": name, "error": "文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）",
                        "inspection": None, "battles": []}
        else:
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return {"name": name, "error": "文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）",
                        "inspection": None, "battles": []}

        try:
            obj = json.loads(text)
        except Exception as exc:
            return {"name": name, "error": "不是合法的 JSON：%s" % exc, "inspection": None, "battles": []}

        messages = obj if isinstance(obj, list) else [obj]
        inspection = inspect_messages(messages, skill_execute=skill_execute)

    if inspection.get("status") != "found":
        return {"name": name, "error": "没有找到战报", "inspection": inspection, "battles": []}

    battles = []
    for idx, b in enumerate(inspection.get("battles") or [], 1):
        fighters = b.get("fighters") or []
        actions = b.get("actions") or []
        selectable = True
        reason = None
        if inspection.get("capture_complete") is False:
            selectable = False
            reason = "抓包不完整"
        elif not fighters or not actions:
            selectable = False
            reason = "战报缺少初始单位或行动记录"
        battles.append({
            "index": idx,
            "battle_id": b.get("battle_id"),
            "units": len(fighters),
            "records": len(actions),
            "selectable": selectable,
            "reason": reason,
        })

    return {"name": name, "error": None, "inspection": inspection, "battles": battles}


def match_units(src, units, battle):
    """布阵单位 ↔ 战报单位对号。"""
    fighters_map = {}
    report_stubs = []
    for f in battle.get("fighters") or []:
        team_id = f.get("team_id")
        fighter_id = f.get("fighter_id")
        report_uid = "%d:%s" % (team_id, fighter_id)
        pos = f.get("position") or {}
        slot = slot_from_xy(pos.get("x", 0), pos.get("y", 0))
        race = int(f.get("race_id"))
        base = _base_of(src, race)
        flags = f.get("identity_flags") or {}
        name = f.get("name")
        stub = {
            "report_uid": report_uid,
            "team": team_id,
            "slot": slot,
            "race": race,
            "base": base,
            "flags": flags,
            "name": name,
            "fighter": f,
            "paired": False,
            "excluded": False,
        }
        report_stubs.append(stub)
        fighters_map[report_uid] = f

    lineup_list = []
    for u in sorted(units, key=lambda x: str(x.get("uid"))):
        relation = u.get("relation")
        if relation is None:
            role = "main"
        elif isinstance(relation, dict) and relation.get("kind") in ("契约", "召唤"):
            role = "link"
        elif isinstance(relation, dict) and relation.get("kind") == "神使":
            role = "servant"
        else:
            role = (relation.get("kind") if isinstance(relation, dict) else None) or "main"
        race = int(u.get("race_id"))
        base = _base_of(src, race)
        lineup_list.append({
            "uid": str(u.get("uid")),
            "team": int(u.get("team")),
            "slot": int(u.get("slot")),
            "race": race,
            "base": base,
            "role": role,
            "name": u.get("name"),
            "unit": u,
            "matched_stub": None,
        })

    rows = []
    problems = []
    mapping = {}

    for L in lineup_list:
        candidates = [c for c in report_stubs
                      if not c["paired"] and not c["excluded"]
                      and c["team"] == L["team"] and c["slot"] == L["slot"]]
        exact = [c for c in candidates if c["race"] == L["race"]]
        if len(exact) == 1:
            matched = exact[0]
        elif len(exact) > 1:
            reason = "同格存在多个同种族单位"
            rows.append({
                "status": "冲突", "team": L["team"], "slot": L["slot"],
                "lineup_uid": L["uid"], "report_uid": exact[0]["report_uid"],
                "lineup_race": L["race"], "report_race": exact[0]["race"],
                "name": L["name"] or exact[0]["name"], "role": L["role"], "reason": reason,
            })
            for c in exact:
                c["excluded"] = True
            problems.append("队 %d %d 号格：布阵 %s（%s）与战报存在多个同种族单位冲突" %
                            (L["team"], L["slot"], L["name"], L["race"]))
            continue
        else:
            same = [c for c in candidates
                    if c["base"] == L["base"] and c["flags"].get("ias") is not True and c["flags"].get("ibs") is not True]
            if len(same) == 1:
                matched = same[0]
            elif len(same) > 1:
                reason = "同格存在多个同本体单位"
                rows.append({
                    "status": "冲突", "team": L["team"], "slot": L["slot"],
                    "lineup_uid": L["uid"], "report_uid": same[0]["report_uid"],
                    "lineup_race": L["race"], "report_race": same[0]["race"],
                    "name": L["name"] or same[0]["name"], "role": L["role"], "reason": reason,
                })
                for c in same:
                    c["excluded"] = True
                problems.append("队 %d %d 号格：布阵 %s（%s）与战报存在多个同本体单位冲突" %
                                (L["team"], L["slot"], L["name"], L["race"]))
                continue
            else:
                other_slot = [c for c in report_stubs
                              if not c["paired"] and not c["excluded"]
                              and c["team"] == L["team"] and c["base"] == L["base"]]
                if other_slot:
                    target_stub = other_slot[0]
                    target_stub["excluded"] = True
                    reason = "格子不同（布阵 %d 号格，战报 %d 号格）" % (L["slot"], target_stub["slot"])
                    rows.append({
                        "status": "冲突", "team": L["team"], "slot": L["slot"],
                        "lineup_uid": L["uid"], "report_uid": target_stub["report_uid"],
                        "lineup_race": L["race"], "report_race": target_stub["race"],
                        "name": L["name"] or target_stub["name"], "role": L["role"], "reason": reason,
                    })
                    problems.append("队 %d %d 号格：布阵 %s（%s）与战报 %s（%s）冲突（%s）" %
                                    (L["team"], L["slot"], L["name"], L["race"],
                                     target_stub["name"], target_stub["race"], reason))
                    continue
                else:
                    reason = "战报缺少对应单位"
                    rows.append({
                        "status": "缺少", "team": L["team"], "slot": L["slot"],
                        "lineup_uid": L["uid"], "report_uid": None,
                        "lineup_race": L["race"], "report_race": None,
                        "name": L["name"], "role": L["role"], "reason": reason,
                    })
                    problems.append("队 %d %d 号格：布阵 %s（%s）在战报里没有对应单位" %
                                    (L["team"], L["slot"], L["name"], L["race"]))
                    continue

        ics_flag = matched["flags"].get("ics")
        if L["role"] == "link" and ics_flag is False:
            matched["paired"] = True
            reason = "角色不同"
            rows.append({
                "status": "冲突", "team": L["team"], "slot": L["slot"],
                "lineup_uid": L["uid"], "report_uid": matched["report_uid"],
                "lineup_race": L["race"], "report_race": matched["race"],
                "name": L["name"] or matched["name"], "role": L["role"], "reason": reason,
            })
            problems.append("队 %d %d 号格：布阵 %s（%s）与战报 %s（%s）角色不同" %
                            (L["team"], L["slot"], L["name"], L["race"], matched["name"], matched["race"]))
        elif L["role"] == "main" and ics_flag is True:
            matched["paired"] = True
            reason = "角色不同"
            rows.append({
                "status": "冲突", "team": L["team"], "slot": L["slot"],
                "lineup_uid": L["uid"], "report_uid": matched["report_uid"],
                "lineup_race": L["race"], "report_race": matched["race"],
                "name": L["name"] or matched["name"], "role": L["role"], "reason": reason,
            })
            problems.append("队 %d %d 号格：布阵 %s（%s）与战报 %s（%s）角色不同" %
                            (L["team"], L["slot"], L["name"], L["race"], matched["name"], matched["race"]))
        else:
            matched["paired"] = True
            L["matched_stub"] = matched
            mapping[L["uid"]] = matched["report_uid"]
            rows.append({
                "status": "一致", "team": L["team"], "slot": L["slot"],
                "lineup_uid": L["uid"], "report_uid": matched["report_uid"],
                "lineup_race": L["race"], "report_race": matched["race"],
                "name": L["name"] or matched["name"], "role": L["role"], "reason": None,
            })

    unpaired_stubs = [c for c in report_stubs if not c["paired"] and not c["excluded"]]
    stubs = []
    for L in lineup_list:
        if L["matched_stub"] is not None:
            stubs.append({
                "uid": L["matched_stub"]["report_uid"],
                "team": L["team"],
                "slot": L["slot"],
                "race_id": L["race"],
                "base_race_id": L["base"],
                "name": L["matched_stub"]["name"],
                "relation": None,
                "skills": L["unit"].get("skills"),
                "panel": L["unit"].get("panel"),
                "observation": {},
            })
    for stub in unpaired_stubs:
        stubs.append({
            "uid": stub["report_uid"],
            "team": stub["team"],
            "slot": stub["slot"],
            "race_id": stub["race"],
            "base_race_id": stub["base"],
            "fighter_id": stub["fighter"].get("fighter_id"),
            "name": stub["name"],
            "relation": None,
            "observation": observation_fields(stub["fighter"]),
        })

    companion_warnings = []
    linked_units = []
    _identify_aliens(stubs, companion_warnings)
    _identify_clones(stubs, companion_warnings, linked_units)

    stubs_by_uid = {s["uid"]: s for s in stubs}
    companions = []

    for stub in unpaired_stubs:
        s_entry = stubs_by_uid.get(stub["report_uid"])
        if s_entry is None:
            continue
        if s_entry.get("clone_source_ambiguous"):
            stub["excluded"] = True
            reason = "克隆来源或主人不唯一"
            rows.append({
                "status": "冲突", "team": stub["team"], "slot": stub["slot"],
                "lineup_uid": None, "report_uid": stub["report_uid"],
                "lineup_race": None, "report_race": stub["race"],
                "name": stub["name"], "role": None, "reason": reason,
            })
            problems.append("队 %d %d 号格：战报克隆体 %s（%s）来源或主人不唯一" %
                            (stub["team"], stub["slot"], stub["name"], stub["race"]))
        elif s_entry.get("relation") is not None and s_entry["relation"].get("kind") in ("异灵", "克隆"):
            stub["paired"] = True
            rel = s_entry["relation"]
            kind = rel["kind"]
            owner = rel.get("owner")
            source = rel.get("source")
            vc = s_entry.get("virtual_contract")
            companions.append({
                "report_uid": stub["report_uid"],
                "kind": kind,
                "owner": owner,
                "source": source,
                "virtual_contract": vc,
            })
            rows.append({
                "status": "伴生", "team": stub["team"], "slot": stub["slot"],
                "lineup_uid": None, "report_uid": stub["report_uid"],
                "lineup_race": None, "report_race": stub["race"],
                "name": stub["name"], "role": "companion", "reason": None,
            })
        elif stub["flags"].get("ibs") is True:
            candidates_O = []
            for L in lineup_list:
                if L["matched_stub"] is not None and L["team"] == stub["team"]:
                    summon = L["unit"].get("summon")
                    if isinstance(summon, dict):
                        summon_base = _base_of(src, summon.get("race_id"))
                        if summon_base == stub["base"]:
                            candidates_O.append(L)
            if len(candidates_O) == 1:
                O = candidates_O[0]
                stub["paired"] = True
                companions.append({
                    "report_uid": stub["report_uid"],
                    "kind": "天觉契约",
                    "owner": O["matched_stub"]["report_uid"],
                    "source": None,
                    "virtual_contract": None,
                })
                rows.append({
                    "status": "伴生", "team": stub["team"], "slot": stub["slot"],
                    "lineup_uid": None, "report_uid": stub["report_uid"],
                    "lineup_race": None, "report_race": stub["race"],
                    "name": stub["name"], "role": "companion", "reason": None,
                })
            elif len(candidates_O) > 1:
                stub["excluded"] = True
                reason = "天觉主人不唯一"
                rows.append({
                    "status": "冲突", "team": stub["team"], "slot": stub["slot"],
                    "lineup_uid": None, "report_uid": stub["report_uid"],
                    "lineup_race": None, "report_race": stub["race"],
                    "name": stub["name"], "role": None, "reason": reason,
                })
                problems.append("队 %d %d 号格：战报天觉单位 %s（%s）主人不唯一" %
                                (stub["team"], stub["slot"], stub["name"], stub["race"]))

    for stub in report_stubs:
        if not stub["paired"] and not stub["excluded"]:
            reason = "布阵缺少对应单位"
            rows.append({
                "status": "多余", "team": stub["team"], "slot": stub["slot"],
                "lineup_uid": None, "report_uid": stub["report_uid"],
                "lineup_race": None, "report_race": stub["race"],
                "name": stub["name"], "role": None, "reason": reason,
            })
            problems.append("队 %d %d 号格：战报 %s（%s）在布阵里没有对应单位" %
                            (stub["team"], stub["slot"], stub["name"], stub["race"]))

    return {
        "rows": rows,
        "problems": problems,
        "mapping": mapping,
        "companions": companions,
        "fighters": fighters_map,
    }


def _rewrite_obj(val, replacements):
    """递归替换对象中的字符串（值或键）：s == target 或 s.startswith(target + '#') 时替换前缀。"""
    if isinstance(val, dict):
        out = {}
        for k, v in val.items():
            new_k = _rewrite_obj(k, replacements) if isinstance(k, str) else k
            out[new_k] = _rewrite_obj(v, replacements)
        return out
    elif isinstance(val, list):
        return [_rewrite_obj(item, replacements) for item in val]
    elif isinstance(val, tuple):
        return tuple(_rewrite_obj(item, replacements) for item in val)
    elif isinstance(val, str):
        for target, repl in replacements:
            if val == target:
                return repl
            if val.startswith(target + "#"):
                return repl + val[len(target):]
        return val
    else:
        return val


def build_input(src, left, right, battle, presets, plugins, handler_races=(), summon_pairs=None, swap=False):
    """构建试用重放战斗输入、改写编号、注入战报初值。"""
    # 1. 交换与构建
    if swap:
        l_side, r_side = right, left
    else:
        l_side, r_side = left, right
    inp, warnings = trial_input(src, l_side, r_side, "精灵试用", presets, plugins,
                                handler_races=handler_races, summon_pairs=summon_pairs)

    # 2. 对号检查
    match = match_units(src, inp["units"], battle)
    if match["problems"]:
        raise TrialReplayError("布阵与战报对不上", match["problems"])

    # 3. 记下开战预测（按战报 uid 索引）
    predicted = {}
    units_by_old_uid = {u["uid"]: u for u in inp["units"]}
    for old_uid, rep_uid in match["mapping"].items():
        u = units_by_old_uid.get(old_uid)
        if u is not None:
            initial = u.get("initial")
            if isinstance(initial, dict):
                pred = {k: initial.get(k) for k in ("max_hp", "hp", "vigour", "shield")}
            else:
                pred = {k: None for k in ("max_hp", "hp", "vigour", "shield")}
            pred["element"] = u.get("element")
            predicted[rep_uid] = pred

    # 4. 两阶段改写编号
    placeholders = [("\u0000tr%d" % i, old_uid, rep_uid)
                    for i, (old_uid, rep_uid) in enumerate(sorted(match["mapping"].items()))]
    p1 = [(old_uid, ph) for ph, old_uid, rep_uid in placeholders]
    p1.sort(key=lambda x: len(x[0]), reverse=True)
    p2 = [(ph, rep_uid) for ph, old_uid, rep_uid in placeholders]
    p2.sort(key=lambda x: len(x[0]), reverse=True)

    inp = _rewrite_obj(inp, p1)
    inp = _rewrite_obj(inp, p2)

    for u in inp["units"]:
        if u["uid"] in match["fighters"]:
            u["fighter_id"] = match["fighters"][u["uid"]]["fighter_id"]

    # 5. 伴生单位追加
    units_by_uid = {u["uid"]: u for u in inp["units"]}
    for comp in match["companions"]:
        rep_uid = comp["report_uid"]
        kind = comp["kind"]
        owner_uid = comp["owner"]
        source_uid = comp.get("source")
        vc = comp.get("virtual_contract")
        owner_spec = units_by_uid.get(owner_uid)
        if owner_spec is None:
            raise TrialReplayError("伴生单位 %s 找不到主人 %s" % (rep_uid, owner_uid))
        f = match["fighters"].get(rep_uid)
        pos = (f.get("position") or {}) if f else {}
        slot = slot_from_xy(pos.get("x", 0), pos.get("y", 0))

        if kind == "克隆":
            source_spec = units_by_uid.get(source_uid) if source_uid is not None else None
            if source_spec is None:
                raise TrialReplayError("克隆单位 %s 找不到被克隆来源 %s" % (rep_uid, source_uid))
            try:
                c_spec = companion_spec(owner_spec, kind, rep_uid, slot,
                                        source_spec=source_spec, virtual_contract=vc)
            except CompanionError as e:
                raise TrialReplayError(str(e))
        elif kind == "异灵":
            try:
                c_spec = companion_spec(owner_spec, kind, rep_uid, slot,
                                        source_spec=None, virtual_contract=vc)
            except CompanionError as e:
                raise TrialReplayError(str(e))
        elif kind == "天觉契约":
            try:
                c_spec = summon_spec(owner_spec, rep_uid, slot)
            except CompanionError as e:
                raise TrialReplayError(str(e))
        else:
            raise TrialReplayError("未知的伴生单位类型 %s" % kind)

        if f is not None:
            c_spec["fighter_id"] = f["fighter_id"]
            c_spec["race_id"] = int(f["race_id"])
            c_spec["name"] = f.get("name") or c_spec.get("name")
        inp["units"].append(c_spec)
        units_by_uid[rep_uid] = c_spec

    # 6. 每个单位（含伴生）：注入战报初始值与观察元数据
    for u in inp["units"]:
        f = match["fighters"].get(u["uid"])
        if f is not None:
            u["initial"] = {
                "max_hp": f.get("max_hp"),
                "hp": f.get("hp"),
                "vigour": f.get("vigour"),
                "shield": (f.get("raw") or {}).get("shp") or 0,
            }
            u["observation"] = observation_fields(f)

    # 7. 技能簿补充
    book = skill_book_from_report(src, battle, {uid: f["race_id"] for uid, f in match["fighters"].items()})
    for u in inp["units"]:
        skills = u.get("skills") or {}
        catalog = {skills[k]["id"] for k in ("normal", "ultimate")
                   if isinstance(skills.get(k), dict) and skills[k].get("id") is not None}
        extra = {k: v for k, v in book.get(u["uid"], {}).items() if int(k) not in catalog}
        u["skill_book"] = dict(u.get("skill_book") or {}, **extra)

    # 8. 试用回放来源信息与规范化
    match_rows_in_inp = _rewrite_obj(copy.deepcopy(match["rows"]), p1)
    match_rows_in_inp = _rewrite_obj(match_rows_in_inp, p2)
    inp.setdefault("sources", {})["trial_replay"] = {
        "initial_predicted": predicted,
        "match": match_rows_in_inp,
        "swap": swap,
        "battle_id": battle.get("battle_id"),
    }
    inp, norm_warnings = normalize_input(inp)
    return (inp, match, list(warnings) + list(norm_warnings))


def initial_check(inp, battle):
    """开战初值检查：比较模拟值（initial_predicted）与战报初始单位。"""
    trial_meta = (inp.get("sources") or {}).get("trial_replay") or {}
    predicted = trial_meta.get("initial_predicted") or {}
    fighters = {}
    for f in battle.get("fighters") or []:
        uid = "%s:%s" % (f.get("team_id"), f.get("fighter_id"))
        fighters[uid] = f

    checked = 0
    matched = 0
    skipped = {}
    differences = []

    for uid, pred_fields in predicted.items():
        f = fighters.get(uid)
        for field in INITIAL_FIELDS:
            pred_val = pred_fields.get(field)
            if f is None:
                exp_val = None
            elif field == "max_hp":
                exp_val = f.get("max_hp")
            elif field == "hp":
                exp_val = f.get("hp")
            elif field == "vigour":
                exp_val = f.get("vigour")
            elif field == "shield":
                exp_val = (f.get("raw") or {}).get("shp") or 0
            elif field == "element":
                exp_val = (f.get("raw") or {}).get("attr")
                if exp_val is not None:
                    exp_val = str(exp_val)
            else:
                exp_val = None

            if pred_val is None:
                skipped["模拟值缺失"] = skipped.get("模拟值缺失", 0) + 1
            elif exp_val is None:
                skipped["战报缺少该值"] = skipped.get("战报缺少该值", 0) + 1
            else:
                checked += 1
                if field == "element":
                    is_match = (str(pred_val) == str(exp_val))
                else:
                    is_match = (pred_val == exp_val)

                if is_match:
                    matched += 1
                else:
                    differences.append({
                        "unit": uid,
                        "field": field,
                        "expected": exp_val,
                        "predicted": pred_val,
                    })

    return {
        "key": "initial",
        "name": "开战初值",
        "checked": checked,
        "matched": matched,
        "skipped": skipped,
        "differences": differences,
    }
