"""试用回放：读战报、单位对号、构建输入、开战初值检查。"""
import copy
import csv
import datetime
import io
import json
import os
import re
import secrets
import shutil
import struct
import subprocess

from aoqi_client.battle_report import inspect_messages, inspect_pcap
from aoqi_client.pcap import PcapError

from . import replay as replay_mod
from .assemble import SPIRIT_COMPANIONS
from .companion import CompanionError, companion_spec, summon_spec
from .inputs import (_identify_aliens, _identify_clones, observation_fields,
                     skill_book_from_report, slot_from_xy)
from .lineup import LineupError, _base_of, trial_input
from .model import normalize_input

PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
INITIAL_FIELDS = ("max_hp", "hp", "vigour", "shield", "element")
# 首字符不许是「_」：列表跳过 _ 开头的目录（_staging 暂存）
NAME_RE = re.compile(r"^[一-龥A-Za-z0-9-][一-龥A-Za-z0-9_-]{0,59}$")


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

    # 2b. 战报用过的非图鉴技能（通灵、形态、皮肤）要在装配前写入技能簿，其子句才会翻译成插件：
    #     有技能簿时带上它重新构建一次（与 from-report 同口径），再对号一次保持映射一致
    book = skill_book_from_report(src, battle, {uid: f["race_id"] for uid, f in match["fighters"].items()})
    lineup_books = {old_uid: book[rep_uid] for old_uid, rep_uid in match["mapping"].items() if book.get(rep_uid)}
    if lineup_books:
        inp, warnings = trial_input(src, l_side, r_side, "精灵试用", presets, plugins,
                                    handler_races=handler_races, summon_pairs=summon_pairs,
                                    skill_books=lineup_books)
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

    # 7. 技能簿补充（伴生单位等装配后才出现的单位在这里补）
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


class Context(object):
    """试用回放执行上下文容器。"""

    def __init__(self, src=None, plugins=None, presets=None, handler_races=(),
                 summon_pairs=None, handlers=None, replay=None, code_version=None):
        self.src = src
        self.plugins = plugins
        self.presets = presets
        self.handler_races = handler_races
        self.summon_pairs = summon_pairs
        self.handlers = handlers
        self.replay = replay or replay_mod.replay
        self.code_version = code_version


def git_version(program_dir, runner=subprocess.run):
    """获取代码版本（commit, dirty, reason）。"""
    try:
        r1 = runner(["git", "rev-parse", "HEAD"], cwd=program_dir,
                    capture_output=True, text=True, timeout=5)
        if r1.returncode != 0:
            return {"commit": None, "dirty": None, "reason": "取不到代码版本：%s" % (r1.stderr or "").strip()}
        r2 = runner(["git", "status", "--porcelain"], cwd=program_dir,
                    capture_output=True, text=True, timeout=5)
        if r2.returncode != 0:
            return {"commit": None, "dirty": None, "reason": "取不到代码版本：%s" % (r2.stderr or "").strip()}
        return {
            "commit": r1.stdout.strip(),
            "dirty": bool(r2.stdout.strip()),
            "reason": None,
        }
    except Exception as e:
        return {"commit": None, "dirty": None, "reason": "取不到代码版本：%s" % e}


def damage_totals(samples):
    """伤害样本 → [逐点相等, 样本数, 逐点相等或落在区间]，口径同 tools/trial_regress.py。"""
    ok = cnt = fit = 0
    for s in samples:
        if s.get("predicted") is None or s.get("skip"):
            continue
        cnt += 1
        exact = abs(s["actual"] - s["predicted"]) < 0.5
        ok += exact
        rng = s.get("range")
        if exact or (rng is not None and rng[0] <= s["actual"] <= rng[1]):
            fit += 1
    return [ok, cnt, fit]


def _skill_execute_of(ctx):
    """从执行上下文取 SkillExecuteXML 小表。

    表由 `aoqi_sim/sources.py` 读成 `src["skill_execute"]`，这里只做「有没有表」的判断：
    `ctx.src` 不是 dict（传错对象、或将来换成别的容器）时按**没有表**处理，
    不抛 `AttributeError` —— 缺表只是 ses 少一层解释，不该让整场研究跑失败。
    """
    src = getattr(ctx, "src", None)
    return src.get("skill_execute") if isinstance(src, dict) else None


def run_study(base_dir, name, sources, left, right, swap, ctx, parent=None, now=None):
    """执行试用回放并保存为研究目录。"""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise TrialReplayError("研究名只允许中文、字母、数字、-、_（1–60 个字符，不能以 _ 开头）")

    target_name = name
    suffix = 2
    while os.path.exists(os.path.join(base_dir, target_name)):
        target_name = "%s-%d" % (name, suffix)
        suffix += 1

    tmp_name = ".tmp-%s-%s" % (target_name, secrets.token_hex(4))
    tmp_dir = os.path.join(base_dir, tmp_name)
    os.makedirs(tmp_dir, exist_ok=True)

    try:
        battles_dir = os.path.join(tmp_dir, "battles")
        os.makedirs(battles_dir, exist_ok=True)
        study_battles = []
        successful_results = []
        failed_battles = []
        all_samples = []
        regress_totals = {}

        for idx, src_item in enumerate(sources, 1):
            src_file = src_item.get("file")
            b = src_item.get("battle") or {}
            bid = str(b.get("battle_id") or "b%d" % idx)
            safe_bid = re.sub(r"[^0-9A-Za-z_.-]", "_", bid)
            b_dir_name = "%02d-%s" % (idx, safe_bid)
            b_full_dir = os.path.join(battles_dir, b_dir_name)
            os.makedirs(b_full_dir, exist_ok=True)

            try:
                inp, match, _w = build_input(
                    ctx.src, left, right, b, ctx.presets, ctx.plugins,
                    handler_races=ctx.handler_races, summon_pairs=ctx.summon_pairs, swap=swap
                )
            except (TrialReplayError, LineupError) as exc:
                details = getattr(exc, "details", None)
                if details:
                    prefixed = ["第 %d 场：%s" % (idx, d) for d in details]
                else:
                    prefixed = ["第 %d 场：%s" % (idx, str(exc))]
                raise TrialReplayError(str(exc), prefixed)

            insp_data = {"status": "found", "capture_complete": True, "battles": [b]}
            with open(os.path.join(b_full_dir, "inspection.json"), "w", encoding="utf-8") as f:
                json.dump(insp_data, f, ensure_ascii=False, indent=1)
            with open(os.path.join(b_full_dir, "input.json"), "w", encoding="utf-8") as f:
                json.dump(inp, f, ensure_ascii=False, indent=1)

            replay_fn = getattr(ctx, "replay", None) or replay_mod.replay
            # SkillExecuteXML 小表就在 ctx.src 里（sources.py 读成 src["skill_execute"]）：
            # 传进去后协议诊断的 ses 才能翻成官方返回码说明；缺表时照旧只保留原码。
            try:
                res = replay_fn(inp, b, ctx.plugins, handlers=getattr(ctx, "handlers", None),
                                skill_execute=_skill_execute_of(ctx))
                res["checks"].append(initial_check(inp, b))
                res["input"] = "input.json"
                res["inspection"] = "inspection.json"
                with open(os.path.join(b_full_dir, "replay.json"), "w", encoding="utf-8") as f:
                    json.dump(res, f, ensure_ascii=False, indent=1)
                for s in res.get("damage_samples") or []:
                    s_copy = dict(s)
                    s_copy["battle_dir"] = b_dir_name
                    all_samples.append(s_copy)
                successful_results.append(res)
                regress_totals[b_dir_name] = damage_totals(res.get("damage_samples") or [])
                study_battles.append({
                    "dir": b_dir_name,
                    "battle_id": b.get("battle_id"),
                    "file": src_file,
                    "status": "完成",
                    "error": None,
                    "match": match["rows"],
                })
            except Exception as exc:
                err_str = "%s: %s" % (type(exc).__name__, exc)
                failed_battles.append({"battle_dir": b_dir_name, "error": err_str})
                study_battles.append({
                    "dir": b_dir_name,
                    "battle_id": b.get("battle_id"),
                    "file": src_file,
                    "status": "运行失败",
                    "error": err_str,
                    "match": match["rows"],
                })

        if successful_results:
            summary = replay_mod.summarize(successful_results)
        else:
            summary = {"battles": [], "checks": [], "unexplained_count": 0}

        sum_checked = sum(c.get("checked", 0) for r in successful_results
                          for c in r.get("checks", []) if c.get("key") == "initial")
        sum_matched = sum(c.get("matched", 0) for r in successful_results
                          for c in r.get("checks", []) if c.get("key") == "initial")
        merged_skipped = {}
        for r in successful_results:
            for c in r.get("checks", []):
                if c.get("key") == "initial":
                    for k, v in c.get("skipped", {}).items():
                        merged_skipped[k] = merged_skipped.get(k, 0) + v
        initial_summary = {
            "key": "initial",
            "name": "开战初值",
            "checked": sum_checked,
            "matched": sum_matched,
            "skipped": merged_skipped,
        }
        summary["checks"].append(initial_summary)
        summary["failed"] = failed_battles
        with open(os.path.join(tmp_dir, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)

        # 回归格式（同 tools/trial_regress.py）：汇总页与对比页据此显示伤害逐点相等与含区间
        with open(os.path.join(battles_dir, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(regress_totals, f, ensure_ascii=False, indent=0)

        with open(os.path.join(tmp_dir, "damage-samples.jsonl"), "w", encoding="utf-8") as f:
            for s in all_samples:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")

        code_ver = ctx.code_version() if callable(getattr(ctx, "code_version", None)) else None
        created_time = now or datetime.datetime.now().isoformat()
        study_data = {
            "version": 1,
            "name": target_name,
            "path": target_name,
            "created": created_time,
            "code": code_ver,
            "left": left,
            "right": right,
            "swap": swap,
            "scene": "精灵试用",
            "parent": parent,
            "battles": study_battles,
        }
        with open(os.path.join(tmp_dir, "study.json"), "w", encoding="utf-8") as f:
            json.dump(study_data, f, ensure_ascii=False, indent=1)

        final_dir = os.path.join(base_dir, target_name)
        os.rename(tmp_dir, final_dir)
        return study_data
    except Exception:
        if os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def rerun_study(base_dir, study_name, mode, ctx, name, left=None, right=None, swap=None):
    """根据已有研究重跑回放。"""
    study_file = os.path.join(base_dir, study_name, "study.json")
    if not os.path.isfile(study_file):
        raise TrialReplayError("找不到原研究：%s" % study_name)
    with open(study_file, encoding="utf-8") as f:
        old_study = json.load(f)

    if mode == "code":
        use_left = old_study["left"]
        use_right = old_study["right"]
        use_swap = old_study["swap"]
    elif mode == "lineup":
        use_left = left if left is not None else old_study["left"]
        use_right = right if right is not None else old_study["right"]
        use_swap = swap if swap is not None else old_study["swap"]
    else:
        raise TrialReplayError("未知的重跑模式：%s" % mode)

    sources = []
    for b in old_study.get("battles") or []:
        b_dir = b["dir"]
        insp_file = os.path.join(base_dir, study_name, "battles", b_dir, "inspection.json")
        if not os.path.isfile(insp_file):
            raise TrialReplayError("原研究缺少战报检查文件：%s" % insp_file)
        with open(insp_file, encoding="utf-8") as f:
            insp = json.load(f)
        battles = insp.get("battles") or []
        if not battles:
            raise TrialReplayError("原检查文件里没有战报：%s" % insp_file)
        sources.append({"file": b.get("file"), "battle": battles[0]})

    return run_study(base_dir, name, sources, use_left, use_right, use_swap, ctx, parent=study_name)


def list_studies(base_dir):
    """列出目录下的所有试用回放研究，按创建时间倒序。"""
    if not os.path.isdir(base_dir):
        return []
    studies = []
    for name in os.listdir(base_dir):
        if name.startswith(".") or name.startswith("_"):
            continue
        s_dir = os.path.join(base_dir, name)
        if not os.path.isdir(s_dir):
            continue
        study_file = os.path.join(s_dir, "study.json")
        if not os.path.isfile(study_file):
            continue
        try:
            with open(study_file, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        rate = None
        summary_file = os.path.join(s_dir, "summary.json")
        if os.path.isfile(summary_file):
            try:
                with open(summary_file, encoding="utf-8") as f:
                    sum_data = json.load(f)
                total_checked = sum(c.get("checked", 0) for c in sum_data.get("checks", []))
                total_matched = sum(c.get("matched", 0) for c in sum_data.get("checks", []))
                rate = {"matched": total_matched, "checked": total_checked}
            except Exception:
                rate = None
        battles_list = data.get("battles") or []
        failed_cnt = sum(1 for b in battles_list if b.get("status") == "运行失败")
        studies.append({
            "name": data.get("name") or name,
            "created": data.get("created"),
            "battles": len(battles_list),
            "failed": failed_cnt,
            "code": data.get("code"),
            "parent": data.get("parent"),
            "rate": rate,
        })
    studies.sort(key=lambda s: str(s.get("created") or ""), reverse=True)
    return studies


def load_samples(study_dir):
    """读取指定研究目录下的伤害样本列表。"""
    samples_file = os.path.join(study_dir, "damage-samples.jsonl")
    if not os.path.isfile(samples_file):
        return []
    samples = []
    with open(samples_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                samples.append(json.loads(line))
    return samples


def filter_samples(samples, actor=None, target=None, skill=None, result=None, crit=None, block=None):
    """筛选伤害样本。"""
    out = []
    for s in samples:
        if actor is not None and actor != "" and s.get("actor") != actor:
            continue
        if target is not None and target != "" and s.get("target") != target:
            continue
        if skill is not None and skill != "" and str(s.get("skill_id")) != str(skill):
            continue
        if result is not None and result != "":
            is_skip = s.get("skip") is not None
            act = s.get("actual")
            pred = s.get("predicted")
            if result == "match":
                if is_skip or pred != act:
                    continue
            elif result == "mismatch":
                if is_skip or pred == act:
                    continue
            elif result == "skip":
                if not is_skip:
                    continue
        if crit is not None and crit != "":
            expected_crit = True if crit == "1" else False if crit == "0" else None
            if expected_crit is not None and bool(s.get("critical")) != expected_crit:
                continue
        if block is not None and block != "":
            expected_block = True if block == "1" else False if block == "0" else None
            if expected_block is not None and bool(s.get("block")) != expected_block:
                continue
        out.append(s)
    return out


BASE_CSV_HEADERS = [
    "场次", "记录号", "大回合", "攻方", "攻方种族", "受击方", "受击方种族",
    "技能", "技能类别", "段号", "段数", "暴击", "格挡", "截断",
    "战报值", "预测值", "比值", "差值", "区间下限", "区间上限",
    "跳过原因", "备注"
]


def _csv_cell(val):
    if val is None:
        return ""
    if isinstance(val, bool):
        return "是" if val else "否"
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def samples_csv(samples):
    """将伤害样本导出为带 BOM 的 CSV 字符串。"""
    component_keys = sorted(set(
        k for s in samples
        if isinstance(s.get("components"), dict)
        for k in s["components"].keys()
    ))
    headers = BASE_CSV_HEADERS + ["乘区:%s" % k for k in component_keys]
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(headers)

    for s in samples:
        actual = s.get("actual")
        predicted = s.get("predicted")

        if predicted is None or predicted == 0 or actual is None:
            ratio_str = ""
        else:
            ratio_str = "%.4f" % (float(actual) / float(predicted))

        if predicted is None or actual is None:
            diff_val = ""
        else:
            diff_val = actual - predicted

        rng = s.get("range")
        lower = rng[0] if isinstance(rng, (list, tuple)) and len(rng) > 0 else ""
        upper = rng[1] if isinstance(rng, (list, tuple)) and len(rng) > 1 else ""

        notes = s.get("notes") or []
        notes_str = "；".join(str(n) for n in notes) if notes else ""

        row = [
            _csv_cell(s.get("battle_dir")),
            _csv_cell(s.get("action_index")),
            _csv_cell(s.get("round")),
            _csv_cell(s.get("actor_name") or s.get("actor")),
            _csv_cell(s.get("actor_race")),
            _csv_cell(s.get("target_name") or s.get("target")),
            _csv_cell(s.get("target_race")),
            _csv_cell(s.get("skill_id")),
            _csv_cell(s.get("skill_kind")),
            _csv_cell(s.get("segment")),
            _csv_cell(s.get("segments")),
            _csv_cell(s.get("critical")),
            _csv_cell(s.get("block")),
            _csv_cell(s.get("capped")),
            _csv_cell(actual),
            _csv_cell(predicted),
            ratio_str,
            _csv_cell(diff_val),
            _csv_cell(lower),
            _csv_cell(upper),
            _csv_cell(s.get("skip")),
            notes_str,
        ]

        comps = s.get("components") if isinstance(s.get("components"), dict) else {}
        for k in component_keys:
            row.append(_csv_cell(comps.get(k)))

        writer.writerow(row)

    return "\ufeff" + output.getvalue()


def samples_jsonl(samples):
    """将伤害样本导出为 JSONL 字符串。"""
    lines = [json.dumps(s, ensure_ascii=False) for s in samples]
    return "\n".join(lines) + ("\n" if lines else "")
