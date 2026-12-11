"""输入来源 → BattleInput：战报、阵型代码 + 背包导出、保存的敌方阵容。"""
import copy
import json
import math
import os
import re

from aoqi_client.formation_code import FormationCodeError, build_slots, decode, pets_by_base, race_info
from aoqi_client.panel import PanelError, progression_props, template_key
from aoqi_client.protocol import legacy_kind_hint, skill_kind_fields, skill_owner

from .assemble import (INHERIT_CONTRACT, INHERIT_SKIP, LINGCHU_DREAM_TEAM, SPIRIT_COMPANIONS, assemble_unit,
                       companion_inherited_plugins, companion_plugins_for_copy)
from .companion import drop_clone_own_fields
from . import forms as forms_mod
from . import heroes
from .psychic_runtime import psychic_gaps
from .damage import clone_attack_kind, skill_multiplier
from .miracle import TEAM_RACES as MIRACLE_TEAM_RACES
from .model import (CONTRACT_KINDS, DEFAULT_SCENE, PANEL_KEYS, RELATIONS, counted_relation,
                    uid_of)
from .progression_plugins import progression_items
from .power_max import fill_power_max
from .skills import parse_skill
from .carry import carry_inherit, carry_kind, inherited_panel
from .sources import (_legend, _skill_desc, apply_swaps, enemy_panels, fill_max_vigour, hero_bonus,
                      panel_from_raw, team_heroes, template_panel)
from .transform import (SELF_ELEMENT_SKILL, element_skill_attribute, self_element_attribute,
                        self_element_skill_of, transform_skill, transform_type)


def slot_from_xy(x, y):
    """战报坐标 → 格子编号。用灵初路因加德第三阵核对：布阵 ps 第 n 项的单位坐标满足 n = y*3 + x。"""
    return int(y) * 3 + int(x)


def _first_int(value):
    try:
        return int(str(value).split(",")[0])
    except (TypeError, ValueError):
        return None


def _opponent_record(records, fighter_id):
    """按 int fighter_id 读取对手原始养成记录。"""
    try:
        fighter_id = int(fighter_id)
    except (TypeError, ValueError):
        return None
    record = records.get(fighter_id)
    if record is None:
        record = records.get(str(fighter_id))
    return record if isinstance(record, dict) else None


def _number(value):
    """极限战斗力等字段：能转成数值（int 或 float）时返回，否则 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return None


def skill_entry(src, sid):
    """技能 ID（可能是逗号分隔的列表，取第一个）→ 技能条目；倍率读不出时为 None。

    常规技能位与 `skill_book` 走**同一个分类入口**（`skill_kind_fields`）：条目带官方六字段、
    规范化类别、近身/远程、物理/魔法/未知与逐项来源。分类只作元数据，不产生倍率或目标规则。
    """
    sid = None if sid in (None, "", 0, "0") else _first_int(sid)
    if sid is None:
        return {"id": None, "multiplier": None, "count": 1, "clauses": []}
    desc = _skill_desc(src, sid)
    fields = skill_kind_fields(sid, src.get("skill_class"), legacy_kind_hint(sid))
    parsed = parse_skill(desc, fields)
    attack = parsed["attack"] or {}
    # 骨架倍率优先：主攻击子句已解析出倍率时就用它，只有骨架缺失（None）才回退
    # damage.skill_multiplier(desc)（后者对含「合计」的文案一律返回 None）。
    # no_attack 的辅助技不预测伤害：骨架里的 0.0 只是「不攻击」占位，entry 保持未知（旧行为 None）。
    multiplier = attack.get("multiplier") if attack else None
    if attack.get("no_attack"):
        multiplier = None
    if multiplier is None and not attack.get("no_attack"):
        multiplier = skill_multiplier(desc)
    entry = {"id": sid, "multiplier": multiplier,
             "count": attack.get("count", 1), "clauses": parsed["clauses"]}
    if "split_total" in attack:
        # 合计倍率：引擎按实际受击目标数平分；multiplier 记满目标时每个目标的倍率。
        # skill_multiplier 对「合计」仍返回 None（damage_check 不知道实际目标数，照旧跳过）
        entry["multiplier"] = attack["multiplier"]
        entry["split_total"] = attack["split_total"]
    if "target_rule" in attack:
        entry["target_rule"] = dict(attack["target_rule"])
    if "rest_multiplier" in attack:              # 首位目标与其他目标倍率不同
        entry["multiplier"] = attack["multiplier"]
        entry["rest_multiplier"] = attack["rest_multiplier"]
    if parsed.get("alter") is not None:          # 「异灵：」之后的原文属于伴生的异灵（装配时生成异灵模板）
        entry["alter"] = parsed["alter"]
    if parsed.get("class_note"):
        entry["class_note"] = parsed["class_note"]
    entry.update(fields)
    return entry


def skill_book_from_report(src, battle, owner_race=None, known_owners=None):
    """按单位收集战报实际技能，去重并保留首次出现顺序。

    kind_hint 优先取官方 SkillDescConfigXML 的 skillBaseType，缺表或表里没有该技能时回退
    技能号首位启发式（kind_source 说明来源）；官方类别是「召唤技/恢复技」这类非攻击基类时
    kind_hint 为 None，不冒充普攻/超杀（T09）。kind_conflict 标记两种口径不一致。

    `owner_race` 是 {uid: 单位当前 raceId}，只作为**执行者种族**记录（`executor_race`）：
    变身、克隆、借用技能时「该单位执行了这个技能」不构成技能归属证据，因此它不再被当成
    权威来源传给 `skill_owner`。真正的权威归属走 `known_owners`（{uid: raceId}，来自配置或
    既有机制），`skill_owner` 的 `existing` 参数仍保留给历史调用者。
    """
    book = {}
    owner_race = owner_race or {}
    known_owners = known_owners or {}
    for action in battle.get("actions") or []:
        source = action.get("source")
        sid = action.get("skill_id")
        if action.get("kind") != "skill" or not source or sid is None:
            continue
        uid = uid_of(source["team_id"], source["fighter_id"])
        entries = book.setdefault(uid, {})
        key = str(sid)
        if key not in entries:
            entry = skill_entry(src, sid)
            entry.update(skill_kind_fields(sid, src.get("skill_class"), legacy_kind_hint(sid)))
            entry["executor_race"] = _first_int(owner_race.get(uid))
            entry["skill_owner"] = skill_owner(src, sid, existing=known_owners.get(uid),
                                               executor_race=owner_race.get(uid))
            entries[key] = entry
    return book


def _progression_codes(record, keys=("sgs", "badge", "astrolabe")):
    """背包原始记录 → 三类养成编码（星神 / 元魂 / 天迹星轮）；缺项写 None。"""
    if not record:
        return None
    return {"stargod": record.get("sgs"), "astrolabe": record.get("astrolabe"), "badge": record.get("badge")}


def _direct_psychic_form(src, race_id, pet):
    """按 raceId + 1 查找天命技相同、没有通灵技且含普攻和超杀的形态。"""
    form_pet = (src.get("dictionary") or {}).get(str(_race_number(race_id) + 1))
    if (not isinstance(form_pet, dict) or form_pet.get("legendSkillNo") != pet.get("legendSkillNo")
            or form_pet.get("psychicsSkillNo") not in (None, "", 0, "0")):
        return None
    out = {"race_id": _race_number(race_id) + 1}
    for kind, field in (("normal", "norSkillNo"), ("ultimate", "ultSkillNo")):
        if form_pet.get(field) in (None, "", 0, "0"):
            return None
        out[kind] = skill_entry(src, form_pet.get(field))
    return out


def _psychic_skill_number(pet):
    skill_id = _first_int(pet.get("psychicsSkillNo")) if isinstance(pet, dict) else None
    return None if skill_id in (None, 0) else skill_id


def _psychic_form_with_shared_skill(src, race_id, pet):
    """先按原规则查找，再查找持有相同通灵技且自身符合原规则的记录。"""
    form = _direct_psychic_form(src, race_id, pet)
    if form is not None:
        return form
    skill_id = _psychic_skill_number(pet)
    if skill_id is None:
        return None
    dictionary = src.get("dictionary") or {}
    race_id = _race_number(race_id)
    for key, candidate in dictionary.items():
        # 天命技也要相同：7413 与暗黑 6471 共用通灵技，但天命技不同（927413/926471），不能借用暗黑的形态
        if (not isinstance(candidate, dict) or _psychic_skill_number(candidate) != skill_id
                or candidate.get("legendSkillNo") != pet.get("legendSkillNo")):
            continue
        candidate_race = _race_number(candidate.get("raceId", key))
        if candidate_race == race_id:
            continue
        form = _direct_psychic_form(src, candidate_race, candidate)
        if form is not None:
            return form
    return None


def psychic_form(src, race_id, pet):
    """查找通灵形态：依次按原规则、共用通灵技、本体记录回退。"""
    form = _psychic_form_with_shared_skill(src, race_id, pet)
    if form is not None:
        return form
    dictionary = src.get("dictionary") or {}
    base_race = _race_number(pet.get("groupRaceId")) if isinstance(pet, dict) else None
    if base_race in (None, 0):
        return None
    base_pet = dictionary.get(str(base_race))
    if not isinstance(base_pet, dict):
        return None
    return _psychic_form_with_shared_skill(src, base_race, base_pet)


def _attach_psychic(src, unit, pet):
    """有通灵技的单位挂 unit["psychic"]（通用通灵管理器读取），返回未建模的说明（「通灵技：…」）。"""
    skill_id = pet.get("psychicsSkillNo")
    if skill_id in (None, "", 0, "0"):
        return []
    skill_id = _first_int(skill_id)
    desc = _skill_desc(src, skill_id)
    spec, out = psychic_gaps(desc)
    if spec is None:
        return out or ["通灵技：%s" % skill_id]
    form = psychic_form(src, unit["race_id"], pet)
    unit["psychic"] = {"skill_id": skill_id, "spec": spec, "form": form}
    if form is None:
        out.append("通灵技：通灵形态（raceId+1）不符合规律，通灵时不换技能")
    return out


def carried_units(units):
    """战斗单位及其尚未登场的独立召唤模板。"""
    out = list(units)
    for unit in units:
        if isinstance(unit.get("summon"), dict):
            out.extend(carried_units([unit["summon"]]))
    return out


def attach_carry(src, owner, linked, kind):
    """按官方类型挂携带资料，返回关联是否占初始战斗单位。

    天觉召唤额外写 `carry_inherit`（官方说明里的百分比）与缺失面板的兜底：官方原文的「自身」指
    召唤兽自己（证据见 carry.carry_inherit），所以**模板自带面板时一律不动**；只有模板完全没有面板
    （手工输入、旧输入、拿不到养成）时才按比例复制主人面板，避免召唤兽变成「0 血 0 防」。
    """
    if kind == "天觉召唤":
        linked["relation"] = {"kind": "天觉契约", "owner": owner["uid"]}
        linked["slot"] = None
        inherit = carry_inherit(src, owner.get("race_id"), linked.get("race_id"))
        if inherit:
            linked["carry_inherit"] = inherit
            if linked.get("panel") is None and owner.get("panel") is not None:
                linked["panel"] = inherited_panel(owner["panel"], inherit)
                linked["panel_source"] = "主人面板按官方携带配置比例继承（模板缺面板时的兜底）"
        owner["summon"] = linked
        return False
    if kind == "书灵":
        owner["book_race"] = linked["race_id"]
        owner["book_uid"] = linked["uid"]
        owner["book_spec"] = linked
        owner["book_effects"] = [row.get("desc") or "" for row in src.get("carry") or []
                                 if row.get("type") == "书灵"
                                 and owner["race_id"] in row.get("carriers", [])
                                 and linked["race_id"] in row.get("carried", [])]
        return False
    linked["relation"] = {"kind": kind, "owner": owner["uid"]}
    return True


def _attach_almighty(src, unit):
    """龙尊原文与对应皮肤的龙形态技能。"""
    if (unit.get("relation") or {}).get("kind") == "克隆":
        # 克隆体只复制普攻、超杀与天命：超级英雄/天觉召唤/龙形态都是被克隆者自己的专属能力，
        # 不能因为 raceId 是 7580 就在装配阶段重新挂上（E 系列第 2 轮 R3：e11-b 0:3386）
        return
    almighty = (src.get("almighty") or {}).get(unit["race_id"])
    if almighty is None:
        almighty = (src.get("almighty") or {}).get(str(unit["race_id"]))
    if not almighty or unit.get("base_race_id") != 7580:
        return
    unit["almighty"] = copy.deepcopy(almighty)
    pet = (src.get("dictionary") or {}).get(str(almighty.get("form"))) or {}
    unit["form_skills"] = {"normal": skill_entry(src, pet.get("norSkillNo")),
                           "ultimate": skill_entry(src, pet.get("ultSkillNo"))}


def _assemble(src, units, entry_ids, handler_races, progressions=None, plugins=None):
    """给每个单位挂词条/养成插件与专属处理器，返回 {uid: 未建模清单}。

    progressions 为 {uid: {"stargod", "astrolabe", "badge"} 三类编码}；src 没有 cfg 时当作没有养成数据。
    未建模的养成条目按「星神：<名称>（N级）」追加到该单位的 entries，与词条一起进入 sources.unmodeled。
    敌方关卡单位的养成编码来自布阵模板，与我方一样交给养成插件解码器。
    """
    units = carried_units(units)
    # 灵初被动满气势（r29）：从图鉴 `ultSuperSkillNo` 自动派生 150 档；显式 max_vigour 优先。
    # 100 档不设字段，由 Engine._max_vigour 回退 ult_threshold=100。
    fill_max_vigour(src, units)
    # 图鉴极限战斗力（模板 2）：缺 power_max 的单位按种族补（克隆/异灵跳过，已有值不覆盖）；
    # 必须在按战力选人的规则之前写好，结果由调用方汇总进 sources.power_max
    power_max_sources = fill_power_max(src, units)
    codes = progressions or {}
    cfg = src.get("cfg")
    out = {}
    handler_aliases = []
    race_infos = _report_race_info(src)
    race_bases = {race_id: info["base"] for race_id, info in race_infos.items()}

    def base_of(race_id):
        race_id = _race_number(race_id)
        return race_bases.get(race_id, race_id)

    def texts_of(race_id):
        pet = (src.get("dictionary") or {}).get(str(_race_number(race_id)))
        if not isinstance(pet, dict):
            return None
        texts = []
        for field in ("legendSkillNo", "norSkillNo", "ultSkillNo"):
            skill_id = pet.get(field)
            if skill_id in (None, "", 0, "0"):
                return None
            text = _skill_desc(src, skill_id)
            if not text:
                return None
            texts.append(text)
        return tuple(texts)

    for u in units:
        if (u.get("relation") or {}).get("kind") == "异灵":
            continue                             # 异灵的技能与插件来自本体的「异灵：」原文，见下面第二遍
        pet = (src.get("dictionary") or {}).get(str(u["race_id"])) or {}
        race_id = _race_number(u["race_id"])
        info = race_infos.get(race_id)
        u["base_race_id"] = race_bases.get(race_id, race_id)
        _attach_almighty(src, u)
        u["sex"] = info["sex"] if info is not None else None
        u["job"] = pet.get("job")
        # 形态（自由切换）：官方 FORM_CONF 同组的形态名，供结果页/实验单区分同名形态
        u["form"] = forms_mod.form_label(race_id, src.get("form_groups") or [])
        legend_skill_id = pet.get("legendSkillNo")
        if legend_skill_id not in (None, "", 0, "0"):
            u.setdefault("skills", {})["legend"] = skill_entry(src, legend_skill_id)
        items, unmodeled = [], []
        if cfg is not None:
            items, unmodeled, _w = progression_items(codes.get(u["uid"]), cfg, plugins)
        # 先挂 psychic：通灵形态的普攻/超杀子句由 assemble_unit 一并装配（第 2 批 A）。
        psychic_notes = _attach_psychic(src, u, pet)
        # 审计模式：每个单位一份独立的未审计清单（不能跨单位累积），有真处理器时再持久化三个字段
        audit_handlers = []
        r = assemble_unit(u, _skill_desc(src, pet.get("legendSkillNo")), entry_ids, handler_races, items,
                          texts_of=texts_of, base_of=base_of, handler_aliases=handler_aliases,
                          audit_handlers=audit_handlers)
        r["clauses"].extend(psychic_notes)
        companion = u.get("companion")
        if isinstance(companion, dict) and not companion.get("job"):
            # 伴生模板（异灵/克隆）的技能走本体「异灵：」原文，但基础职业只在图鉴里，模板自己不会带过来：
            # 先按模板 raceId、再按本体 raceId + 1 回查图鉴，兜底用本体职业（Wave 16 P0-3）。
            dictionary = src.get("dictionary") or {}
            owner_race = _race_number(u.get("race_id"))
            candidates = [companion.get("race_id")]
            if isinstance(owner_race, int) and not isinstance(owner_race, bool):
                candidates.append(owner_race + 1)
            for race_id in candidates:
                pet_of_companion = (dictionary.get(str(_race_number(race_id)))
                                    if race_id is not None else None)
                if isinstance(pet_of_companion, dict) and pet_of_companion.get("job"):
                    companion["job"] = pet_of_companion.get("job")
                    break
            if not companion.get("job"):
                companion["job"] = u.get("job")
        out[u["uid"]] = {"race_id": u["race_id"], "name": u["name"], "clauses": r["clauses"],
                         "entries": list(r["entries"]) + unmodeled}
        if r.get("handler_race_id") is not None:
            # 只有实际挂上处理器的单位才写（非处理器单位不写空字段，避免无关输入膨胀）
            out[u["uid"]].update({
                "handler_race_id": r["handler_race_id"],
                "handler_covered": list(r.get("handler_covered") or []),
                "handler_unaudited": list(r.get("handler_unaudited") or []),
            })
    for u in units:
        if (u.get("relation") or {}).get("kind") != "异灵":
            continue
        owner = next((o for o in units if o["uid"] == u["relation"].get("owner")), None)
        template = (owner or {}).get("companion")
        if not u.get("job"):
            # 第一遍对异灵在赋值 job 之前就 continue，所以异灵的 job 一直是 None；图鉴里异灵本体是有
            # 职业的（7356 灵初秩序追击者 / 7380 鹤隐异灵 / 6856 正序执律 = 21）。按异灵自己的 raceId
            # 回查图鉴，兜底用模板职业与本体职业（Wave 16 P0-3；Phase 1 §3.1 根因一）。
            pet_of_alien = (src.get("dictionary") or {}).get(str(_race_number(u.get("race_id")))) or {}
            if not isinstance(pet_of_alien, dict):
                pet_of_alien = {}
            u["job"] = (pet_of_alien.get("job") or (template or {}).get("job")
                        or (owner or {}).get("job"))
        if template is None:
            out[u["uid"]] = {"race_id": u["race_id"], "name": u["name"], "clauses": [], "entries": []}
            continue
        u["skills"] = copy.deepcopy(template["skills"])
        # 模板自带的插件也要过「异灵不继承」这张表（与 assemble.companion_inherited_plugins 同一张）：
        # [灵初被动] 不复制给异灵（第九轮 t20 判读，`2026-11-05-异灵受击回气-判读.md` §6）
        u["plugins"] = companion_plugins_for_copy(template["plugins"])
        u["plugins"].extend(companion_inherited_plugins(owner.get("plugins"), u["plugins"]))
        u["tags"] = list(dict.fromkeys(list(u.get("tags") or []) + ["异灵"]))
        out[u["uid"]] = {"race_id": u["race_id"], "name": u["name"], "clauses": [], "entries": []}
    for u in units:
        _inherit_contract(u, units, plugins or {}, out)
        _inherit_servant_legend3(u, units, plugins or {}, out)
    return _AssemblyResult(out, handler_aliases, power_max_sources)


def _inherit_servant_legend3(unit, units, library, out):
    """夏因以龙尊标签近似开战权能，继承战力不超过30000的神使第3项天命。"""
    if 7078 not in (unit.get("race_id"), unit.get("base_race_id")) or "龙尊" not in unit.get("tags", ()):
        return
    for servant in units:
        if servant.get("relation") != {"kind": "神使", "owner": unit["uid"]}:
            continue
        entries = out[unit["uid"]]["entries"]
        power = servant.get("power_max")
        if power is None:
            entries.append("神使 %s 缺少极限战斗力，按满足≤30000继承条件处理（待验证）" % servant["uid"])
        elif power > 30000:
            continue
        pid = "子句:%s:legend:3" % servant["race_id"]
        found = False
        for item in servant.get("plugins") or []:
            if not isinstance(item, dict) or item.get("id") != pid:
                continue
            body = item.get("plugin") or library.get(pid)
            if body is None:
                continue
            copy = json.loads(json.dumps(body, ensure_ascii=False))
            new_id = "继承神使:%s:%s" % (servant["uid"], pid)
            copy.update(id=new_id, name="继承神使·%s" % body.get("name", pid), status="待验证",
                        note="复制神使第3项天命；装配时以龙尊标签近似龙尊权能（待验证）")
            copy["source"] = dict(copy.get("source") or {}, inherited_from=servant["uid"])
            copy["triggers"] = [{k: v for k, v in t.items() if v is not None} for t in copy["triggers"]]
            entry = {"id": new_id, "plugin": copy}
            if item.get("params"):
                entry["params"] = dict(item["params"])
            if not any(isinstance(p, dict) and p.get("id") == new_id for p in unit["plugins"]):
                unit["plugins"].append(entry)
            found = True
        if not found:
            entries.append("神使第3项天命未建模：%s（%s）" % (servant["uid"], pid))


_SKILL_CONDITIONS = ("skill.kind", "skill.id")
_INHERITED_PREFIXES = ("词条:", "子句:", "精灵:")


def _inherit_contract(unit, units, library, out):
    """极 7532 这类「获得契约精灵的神运技效果」「变身为契约精灵」：把契约精灵的插件复制到本体上。

    不看技能的触发器（天命、词条）原样继承；看技能类别/技能号的触发器（契约的普攻、超杀子句）
    加条件 owner.transformed=true，只在本体「变身为契约精灵」的那次出手生效。灵初被动不重复挂，
    契约的专属处理器无法复制，记入未建模。
    """
    names = INHERIT_CONTRACT.get(unit.get("base_race_id"))
    if not names:
        return
    contract = next((c for c in units if (c.get("relation") or {}).get("kind") in CONTRACT_KINDS
                     and c["relation"].get("owner") == unit["uid"]), None)
    if contract is None or not ({contract.get("race_id"), contract.get("base_race_id")} & set(names)):
        return
    # 装配可能对同一批单位跑两遍（PVP 里 `pvp_input` 先给右阵补极限战斗力、`from_formation` 再带着右阵
    # 重装一次），本函数只做「追加」；不按 ID 去重会让敌方极（7532 系）的契约天命/超杀子句整份复制两遍，
    # 实战里表现为开战灵盾、生命补给、变身超杀全部翻倍（2026-11-29 16 场真实 PVP：1:2737 开战灵盾
    # 引擎 8,513,732 = 2 × 4,256,866，战报只有 4,256,866）。与 `_inherit_servant_legend3` 同一写法。
    existing = {item if isinstance(item, str) else item.get("id")
                for item in unit.get("plugins") or []
                if isinstance(item, str) or (isinstance(item, dict) and item.get("id"))}
    for item in contract.get("plugins") or []:
        pid = item if isinstance(item, str) else item["id"]
        # 只继承技能与天命：词条、子句翻译、精灵插件；星神/元魂/星轮/元素技是契约自己的养成与阵容效果
        if pid == "词条:灵初被动" or pid in INHERIT_SKIP or not pid.startswith(_INHERITED_PREFIXES):
            continue
        body = item.get("plugin") if isinstance(item, dict) else None
        if body is None:
            body = library.get(pid)
        if body is None:
            out[unit["uid"]]["entries"].append("继承契约插件 %s（插件库中没有）" % pid)
            continue
        triggers = []
        for trigger in body["triggers"]:
            # 插件库里的插件已规范化（无限制时 limit 为 None），内联插件要按原始格式写
            copy = {k: v for k, v in json.loads(json.dumps(trigger)).items() if v is not None}
            if any(key in (copy.get("if") or {}) for key in _SKILL_CONDITIONS):
                copy["if"] = dict(copy.get("if") or {}, **{"owner.transformed": True})
            triggers.append(copy)
        new_id = "继承:%s:%s" % (contract["uid"], pid)
        plugin = {"id": new_id, "name": "继承契约·%s" % body.get("name", pid), "status": "待验证",
                  "source": dict(body.get("source") or {}, inherited_from=contract["uid"]),
                  "note": "从契约精灵 %s 复制：天命原样继承，技能触发器只在变身出手时生效" % contract["uid"],
                  "triggers": triggers}
        if body.get("params"):
            plugin["params"] = dict(body["params"])
        if new_id in existing:
            continue                               # 同一契约插件已经继承过（重复装配不得再追加）
        entry = {"id": new_id, "plugin": plugin}
        if isinstance(item, dict) and item.get("params"):
            entry["params"] = dict(item["params"])
        unit["plugins"].append(entry)
        existing.add(new_id)
    for handler in contract.get("handlers") or []:
        out[unit["uid"]]["entries"].append("继承契约专属处理器 %s（未实现）" % handler)


class _AssemblyResult(dict):
    """保留原字典接口，并携带供 sources 顶层输出的处理器别名清单与极限战斗力汇总。"""

    def __init__(self, values, handler_aliases, power_max=None):
        dict.__init__(self, values)
        self.handler_aliases = list(handler_aliases)
        # 图鉴极限战斗力（模板 2）的补值明细 {uid: detail}，由调用方写进 sources.power_max
        self.power_max = dict(power_max or {})


def hero_entry(src, sid):
    if not sid:
        return None
    bonus = hero_bonus(_skill_desc(src, sid))
    if bonus is None:
        return {"skill_id": int(sid), "stats": 0, "hp": 0, "damage_up": None, "damage_taken_down": None,
                "parsed": False}
    return {"skill_id": int(sid), "stats": bonus["stats"], "hp": bonus["hp"], "damage_up": bonus["damage_up"],
            "damage_taken_down": bonus["damage_taken_down"], "parsed": True}


def _panel_keys(panel):
    return {k: panel[k] for k in PANEL_KEYS if k in panel}


def _report_race_info(src):
    """规范战报图鉴记录，并按 race_info 生成 raceId 索引。"""
    records = {}
    for race_id, record in (src.get("dictionary") or {}).items():
        if isinstance(record, dict):
            normalized = dict(record)
            normalized["raceId"] = race_id
            records[str(race_id)] = normalized
    return race_info(records)


def _report_race_bases(src):
    """战报匹配用 raceId → 根本体 raceId 映射。"""
    return {race_id: info["base"] for race_id, info in _report_race_info(src).items()}


def _race_number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _same_race(first, second):
    return _race_number(first) == _race_number(second)


def _same_base_race(first, second, race_bases):
    first_id, second_id = _race_number(first), _race_number(second)
    first_base = race_bases.get(first_id, first_id)
    second_base = race_bases.get(second_id, second_id)
    return first_base == second_base


def _record_race(record):
    """养成记录里的 raceId（`r`）；没有或无法转换时返回 None。"""
    if not isinstance(record, dict):
        return None
    value = record.get("r")
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# 战报的 fighter_id 是**实例号**，背包/对手记录也按实例号索引；两边撞号时旧实现整份照抄了
# 另一只精灵的养成面板（2026-11-25 战报 11-25-13-22：0:2209 是 raceId 7574 逆时空·终湮灵，
# 背包 2209 是 5895 寂灭无生·法纳斯，生命 37,240 被当成 1181 万血单位的面板）。所以按实例号
# 取面板之前必须确认「这就是同一只精灵」，只允许下面四类官方关系，其余一律拒配。
def _compatible_race(src, report_race, record_race, race_bases=None):
    """战报 raceId 与养成记录 raceId 是否属于同一只精灵 → (是否兼容, 中文依据/原因)。

    兼容判定只用官方数据，不猜：
    1. 同一 raceId；
    2. 同一本体：沿官方 `groupRaceId` 链归到同一个根（皮肤 / 灵初版 / 炫彩版）；
    3. 官方形态组：`MultipleFormPetConfig.FORM_CONF`（`src["form_groups"]`）同组，自由切换形态；
    4. 通灵形态：两者的通灵技与天命技都相同且通灵技非空（通灵师本体与通灵形态）。
    记录里没有 raceId（旧数据、白板）时按「无法判定」放行，返回 `(True, None)`。
    """
    report, record = _race_number(report_race), _race_number(record_race)
    if not isinstance(report, int) or not isinstance(record, int):
        return True, None
    if report == record:
        return True, None
    bases = race_bases if race_bases is not None else _report_race_bases(src)
    if bases.get(report, report) == bases.get(record, record):
        return True, "同一本体（groupRaceId 归并皮肤/灵初版）"
    from .forms import form_identity
    groups = (src or {}).get("form_groups")
    identity = form_identity(report, groups)
    if identity is not None and identity == form_identity(record, groups):
        return True, "官方形态组（MultipleFormPetConfig）"
    first, second = _dictionary_pet(src, report) or {}, _dictionary_pet(src, record) or {}
    psychic = _psychic_skill_number(first)
    if (psychic is not None and psychic == _psychic_skill_number(second)
            and first.get("legendSkillNo") == second.get("legendSkillNo")):
        return True, "同一通灵技与天命技（通灵形态）"
    return False, "raceId %d 与 %d 不是同一只精灵" % (report, record)


def _dictionary_pet(src, race_id):
    """图鉴记录；编号无效或查不到时返回 None（不猜）。"""
    try:
        number = int(race_id)
    except (TypeError, ValueError):
        return None
    pet = ((src or {}).get("dictionary") or {}).get(str(number))
    return pet if isinstance(pet, dict) else None


def _dictionary_pet_with_base(src, race_id, base_race_id=None):
    """图鉴记录，缺皮肤时按本体兜底 → (pet, fallback_from)。

    2026-12-03（离线滞后防御）：`race_id` 不在离线图鉴里（典型是缓存 `start~*.xml` 过期、
    新皮肤没被收录），但 `base_race_id` 在图鉴里时，回退用本体的图鉴元数据（职业/属性/技能等）。
    返回的 `fallback_from` 是真发生兜底时的原 `race_id`（否则 None），供调用方追加明确 warning。
    本体也查不到时退化成 `(None, None)`，绝不抛错——图鉴缺项不应让整只单位消失。
    """
    pet = _dictionary_pet(src, race_id)
    if pet is not None:
        return pet, None
    if base_race_id is None:
        return None, None
    base_pet = _dictionary_pet(src, base_race_id)
    if base_pet is None:
        return None, None
    try:
        return base_pet, int(race_id)
    except (TypeError, ValueError):
        return base_pet, None


def _dictionary_element(src, race_id):
    pet = _dictionary_pet(src, race_id) or {}
    element = pet.get("attributes")
    return None if element in (None, "", "0", 0) else element


def _dictionary_element_with_base(src, race_id, base_race_id=None):
    """属性；缺皮肤时按本体兜底 → (element | None, fallback_from | None)。

    与 `_dictionary_pet_with_base` 同一口径：只在「皮肤查不到、本体查得到」时回退，
    并如实回报被兜底的原 raceId，供调用方写中文 warning。
    """
    pet, fallback = _dictionary_pet_with_base(src, race_id, base_race_id)
    element = (pet or {}).get("attributes")
    if element in (None, "", "0", 0):
        return None, None
    return element, fallback


def _stage_defense_plugin(uid, amount):
    """关卡 40130：开战时把固定双防降低落到单位状态。"""
    plugin_id = "stage:40130:%s" % uid
    return {"id": plugin_id, "plugin": {
        "id": plugin_id, "name": "关卡双防降低定值", "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身", "do": [
            {"effect": "属性加成", "stat": "超物防", "value": -amount},
            {"effect": "属性加成", "stat": "超魔防", "value": -amount},
        ]}],
    }}


def _arena_adjust_plugin(uid, amount):
    """竞技场精灵平衡调整：开战时给单位四项攻防属性增加定值。"""
    plugin_id = "arena:adjust:%s" % uid
    return {"id": plugin_id, "plugin": {
        "id": plugin_id, "name": "竞技场平衡调整", "status": "待验证",
        "triggers": [{"when": "开战", "target": "自身", "do": [
            {"effect": "属性加成", "stat": "超物攻", "value": amount},
            {"effect": "属性加成", "stat": "超魔攻", "value": amount},
            {"effect": "属性加成", "stat": "超物防", "value": amount},
            {"effect": "属性加成", "stat": "超魔防", "value": amount},
        ]}],
    }}


def _arena_adjust_plugins(src, units, scene, warnings, battle=None):
    """只在场景开启 arena_adjust 时套用（竞技场预设开启，排位赛不开启）；战报路径顺便与 bfs 开战状态核对。"""
    if not scene.get("arena_adjust"):
        return []

    source_tiers = src.get("arena_adjust") or []
    dictionary_records = {}
    for race_key, record in (src.get("dictionary") or {}).items():
        if isinstance(record, dict):
            normalized = dict(record)
            normalized["raceId"] = race_key
            dictionary_records[str(race_key)] = normalized
    dictionary_info = race_info(dictionary_records)
    members_by_team = {}
    base_by_uid = {}
    for unit in units:
        team = int(unit["team"])
        members_by_team.setdefault(team, []).append(unit)
        try:
            race_id = int(unit.get("race_id"))
        except (TypeError, ValueError):
            race_id = None
        base_by_uid[unit["uid"]] = dictionary_info.get(race_id, {}).get("base", race_id)

    amounts = {unit["uid"]: 0 for unit in units}
    tier_names = {unit["uid"]: [] for unit in units}
    challenger = int(scene.get("challenger", 0))
    team_tiers = {"削弱", "加强"}
    self_tiers = {"小幅削弱", "小幅加强"}
    for tier in source_tiers:
        name = tier.get("name") if isinstance(tier, dict) else None
        desc = tier.get("desc", "") if isinstance(tier, dict) else ""
        value = tier.get("value") if isinstance(tier, dict) else None
        if value is None:
            warnings.append("竞技场平衡调整「%s」的 tabDesc 无法解析，已跳过：%s" % (name or "未知档位", desc))
            continue
        if name not in team_tiers and name not in self_tiers:
            warnings.append("竞技场平衡调整档位「%s」无法识别，已跳过" % (name or "未知档位"))
            continue
        try:
            value = int(value)
            attack_ids = set(int(race) for race in tier.get("attack") or [])
            defend_ids = set(int(race) for race in tier.get("defend") or [])
        except (TypeError, ValueError):
            warnings.append("竞技场平衡调整「%s」的名单或数值无法解析，已跳过" % name)
            continue

        for team, members in members_by_team.items():
            pet_ids = attack_ids if team == challenger else defend_ids
            matching = [unit for unit in members if base_by_uid.get(unit["uid"]) in pet_ids]
            if not matching:
                continue
            if name in team_tiers:
                for unit in members:
                    amounts[unit["uid"]] += value * len(matching)
                    if name not in tier_names[unit["uid"]]:
                        tier_names[unit["uid"]].append(name)
            else:
                for unit in matching:
                    amounts[unit["uid"]] += value
                    if name not in tier_names[unit["uid"]]:
                        tier_names[unit["uid"]].append(name)

    result = []
    for unit in units:
        uid = unit["uid"]
        amount = amounts[uid]
        if not amount:
            continue
        unit.setdefault("plugins", []).append(_arena_adjust_plugin(uid, amount))
        result.append({"uid": uid, "value": amount, "tiers": tier_names[uid]})

    if battle is not None:
        report_raws = {}
        for fighter in battle.get("fighters") or []:
            report_raws[(str(fighter.get("team_id")), str(fighter.get("fighter_id")))] = fighter.get("raw") or {}
        for unit in units:
            raw = report_raws.get((str(unit["team"]), str(unit["fighter_id"])), {})
            bfs = str(raw.get("bfs") or "")
            codes = {code.strip() for code in bfs.split(",") if code.strip()}
            amount = amounts[unit["uid"]]
            has_reduction = {"40128", "40130"}.issubset(codes)
            has_increase = {"40116", "40118"}.issubset(codes)
            mismatch = ((amount < 0 and not has_reduction) or
                        (amount >= 0 and bool(codes.intersection(("40128", "40130")))) or
                        (amount > 0 and not has_increase))
            if mismatch:
                warnings.append("竞技场平衡调整与战报开战状态不一致：队 %s 单位 %s（%s）预测 %s，战报 bfs %s"
                                % (unit["team"], unit["fighter_id"], unit.get("name") or "", amount, bfs))
    return result


ELEMENT_SKILLS = {
    # 2026-11-24 裁定「全阵 = 敌我双方」维持不变（2026-12-05 SIM-3.1 只改挂载的附加状态，见
    # _mount_element_plugins：跨队单位只继承[元素活化]，不继承带「状态给予者」的[至元御寰]）。
    507396: {"element": "27", "target": "全阵神无极", "scope": "all", "name": "灵初元素极转换技",
              "text": "1.将1位精灵的属性变为神无极；\n2.令全阵神无极精灵获得[元素活化]，并获得[至元御寰]（持续3个大回合）",
              "extra_statuses": (("元素活化", None, None),
                                 ("至元御寰", {"unit": "大回合", "left": 3}, None))},
    507517: {"element": "25", "target": "己阵神光", "name": "灵初王诺转换技",
               "text": "1.将1位精灵的属性变为神光；\n2.进入战斗时，令己阵所有神光精灵获得[元素活化]"},
    507495: {"element": "25", "target": "己阵神光", "name": "灵初启元素技",
               "text": "1.将1位精灵的属性变为神光；\n2.进入战斗时，令己阵所有神光精灵获得[元素活化]"},
    507395: {"element": "25", "target": "己阵神光", "name": "灵初白起元素技",
               "text": "1.将1位精灵的属性变为神光；\n2.进入战斗时，令己阵所有神光精灵获得自身25%基础生命值上限的灵盾值与[元素活化]"},
    507549: {"element": "23", "target": "己阵神火", "name": "灵初路西法元素技",
               "text": "1.将1位精灵的属性变为神火；\n2.进入战斗时，令己阵所有神火精灵获得[元素活化]；若己阵一横排使用的神火精灵数量大于等于2位，则令敌阵同横排首位精灵获得[受伤提升·80%]（目标可消耗176点[抵抗之力]令该效果无效）"},
    507148: {"element": "23", "target": "全阵神火", "scope": "all", "name": "灵初王者龙炎转化技",
               "text": "1.将一只精灵的属性变为神火；\n2.令全阵神火精灵获得元素活化：伤害提升10%，受伤减少10%"},
    507516: {"element": "26", "target": "己阵神灵", "name": "灵初乾坤元素技",
               "text": "1.将1位精灵的属性变为神灵；\n2.进入战斗时，令己阵所有神灵精灵获得[免疫]（持续1次受击）与[元素活化]"},
    507006: {"element": "26", "target": "己阵神灵", "name": "灵初王者以撒转化技",
               "text": "1.将1位精灵的属性变为神灵；\n2.令己阵所有神灵精灵获得元素活化：伤害提升10%，受伤减少10%"},
    506909: {"element": "24", "target": "己阵神暗", "name": "灵初王者修尔转换技",
               "text": "1.将1位精灵的属性变为神暗；\n2.令己阵所有神暗精灵获得元素活化：伤害提升10%，受伤减少10%"},
    505972: {"element": "21", "target": "全阵神草", "scope": "all", "name": "神运王者阿瑞斯元素技",
               "text": "1.将一只精灵的属性变为神草；\n2.令全阵神草精灵获得元素活化：伤害提升10%，受伤减少10%"},
    # 2026-12-02 Wave7：传说法典（2026-11-27 资源）里 506260 = 「王者帝释天元素技」，
    # TransformSkillConfig type 0、效果串 ARR_RACE_TYPE:22:ALL:（属性 22 神水）。
    # 与 505972/507148 同一形态（全阵同属性获得[元素活化] 10%/10%，由 mods 的固定值提供），
    # 不需要 plugins/element 专属插件。真机证据见 bi_44757670354：1:3090（6584，图鉴属性 25 神光）
    # 开战 attr 已是 22 神水，第一步改属性为铁证；第二步[元素活化]无逐效果 ±0 证据（战报里全库
    # 没有 30368「神运用-元素活化效果」状态），故本条只是按官方原文补齐，状态仍为「待验证」。
    506260: {"element": "22", "target": "全阵神水", "scope": "all", "name": "王者帝释天元素技",
               "text": "1.将一只精灵的属性变为神水；\n2.令全阵神水精灵获得元素活化：伤害提升10%，受伤减少10%"},
    507616: {"element": "21", "target": "己阵神草", "name": "灵初王者阿瑞斯元素技",
              "text": "1.将1位精灵的属性变为神草；\n2.进入战斗时，令己阵所有神草精灵获得[元素活化]"},
    # 2026-12-11 周五更新（7748 凛矢天骥·帝释天元素技）：第 2 段由专用插件 plugins/element/507748 实现
    507748: {"element": "22", "target": "己阵神水", "name": "灵初王者帝释天元素技",
             "text": "1.将1位精灵的属性变为神水；\n2.进入战斗时，令己阵所有神水精灵获得[元素活化]"},
    # 2026-11-23 · 20261120 版官方原文（F19）：效果见 plugins/element/507688-卡拉.json、507692-诺雅.json
    507688: {"element": "28", "target": "己阵神幻", "name": "灵初卡拉元素技",
               "text": "1.将1位精灵的属性变为神幻；\n2.进入战斗时，令己阵所有神幻精灵获得[元素活化]；"
                       "若己阵一横排使用的神幻精灵数量大于等于3位，则令敌阵同横排首位精灵降低气势100点"
                       "（目标可消耗165点[抵抗之力]令该效果无效）"},
    507692: {"element": "28", "target": "己阵神幻", "name": "灵初诺雅元素技",
               "text": "1.将1位精灵的属性变为神幻；\n2.进入战斗时，令己阵所有神幻精灵获得[元素活化]与[幻月绽星]"},
    # 2026-11-24（灵初侧补齐）：507788 的持有者 7788 未进 output/lingchu.json（canSeeinBook=0），
    # 但官方 skills 表原文完整，按通用神光元素技登记（与 507495/507517 同形）。
    507788: {"element": "25", "target": "己阵神光", "name": "灵初启元素技",
                "text": "1.将1位精灵的属性变为神光；\n2.进入战斗时，令己阵所有神光精灵获得[元素活化]"},
}

# 2026-11-23 · 20261120 批次（F19）：「2.」段由插件实现的元素技技能号。
# 插件文件 plugins/element/<skill_id>-*.json，id 固定「元素技:<skill_id>」；本模块只负责
# 「1.」段改属性，效果交给插件（元素技:<id> 挂到施放者一份；找不到施放者时回落为每个匹配属性的己方单位各一份）。
ELEMENT_PLUGIN_SKILLS = frozenset((507688, 507692, 507395, 507516, 507549, 507748))
ELEMENT_EMPOWERMENT_SKILLS = frozenset((506917, 507011, 506919, 506861, 506699, 506694, 506496,
                                       # 2026-11-23（F19）：507096 奈非利塔「选择己阵1位精灵，令其获得[意驭虚形]」
                                       507096,
                                       # 2026-11-24（灵初侧补齐）：以下 6 条的持有者都是 canSeeinBook=0 的
                                       # 未公开/旧版灵初精灵（6951/7417/7421/7424/7432），原文取自官方 skills 表，
                                       # 效果与已登记的 506699/506694/506496/506861 同形（507432 另有旧版词条）。
                                       506951, 507417, 506960, 507421, 507424, 507432))
# 2026-11-23（F19）：507096 已由 plugins/element/507096-奈非利塔.json 实现，不再记未建模
UNMODELED_ELEMENT_SKILLS = {}
# 互斥提示：同一只精灵不能同时被元素技改属性又用幻元技改属性（客户端后设置的清掉前一个）
SELF_ELEMENT_CONFLICT = "同一精灵不能同时被元素技与幻元技改属性"
# 幻元技 / 元素技 改属性后的生效时机说明（写进状态来源与元数据，便于核对）
ELEMENT_TRANSFORM_NOTE = ("先结算全部改属性（元素技目标 + 幻元技），再按最终属性挂[元素活化]；"
                          "与客户端「先全部 transformEffect 再生效」一致，待试用验证")


def observation_fields(mapped):
    """战报初始单位（battle_report 的 fighters 记录）→ 观察元数据。

    只放「客户端观察到什么」：头像、原始身份、身份标记、初始技能号、属性组、初始 buffId、灵盾。
    这些是观察，不是引擎规则：不据此构造面板属性，也不据此改变队列、目标资格或速度（规格 A2、B2）。
    """
    observed = {
        "face_id": mapped.get("face_id"),
        "original_race_id": mapped.get("original_race_id"),
        "original_face_id": mapped.get("original_face_id"),
        "original_race_present": mapped.get("original_race_present"),
        "original_face_present": mapped.get("original_face_present"),
        "shield": mapped.get("shield"),
        "shield_present": mapped.get("shield_present"),
        "ias": (mapped.get("identity_flags") or {}).get("ias"),
        "ibs": (mapped.get("identity_flags") or {}).get("ibs"),
        "ics": (mapped.get("identity_flags") or {}).get("ics"),
        "is": (mapped.get("identity_flags") or {}).get("is"),
        "identity_flag_names": dict(mapped.get("identity_flag_names") or {}),
        "normal_skill_id": mapped.get("normal_skill_id"),
        "unique_skill_ids": mapped.get("unique_skill_ids"),
        "super_unique_skill_id": mapped.get("super_unique_skill_id"),
        "race_type_ids": mapped.get("race_type_ids"),
        "initial_buff_ids": mapped.get("initial_buff_ids"),
        "level": mapped.get("level"),
        "is_chaser": mapped.get("is_chaser"),
        "note": "观察元数据：供诊断与重放同步；不参与引擎规则，不据此构造面板属性",
    }
    return observed


def _element_skill_plugin(skill_id, uid, skill, giver=None):
    """给匹配属性的单位挂整场[元素活化]；未实现的同技效果保留在插件说明中。

    giver 是施放这件元素技的单位 uid（阵型代码路径有）：给触发器的效果主体（状态 giver）用，
    使「发放这份[至元御寰]的单位」是元素极本身，而不是各自获得状态的单位（第 4 批 G2）。
    """
    plugin_id = "元素技:%s:%s" % (skill_id, uid)
    original = skill["text"]
    note = original
    if skill.get("unmodeled"):
        note += "；未建模：" + skill["unmodeled"]
    effects = [{"effect": "加状态", "name": "元素活化"}]
    extra = skill.get("extra_statuses") or ()
    if extra:
        # 「令全阵神无极精灵获得[元素活化]，并获得[至元御寰]（持续3个大回合）」（元素极 507396）
        effects = []
        for name, duration, extra_unmodeled in extra:
            if extra_unmodeled:
                note += "；未建模：" + extra_unmodeled
            effect = {"effect": "加状态", "name": name}
            if duration is not None:
                effect["duration"] = dict(duration)
            effects.append(effect)
    trigger = {"when": "开战", "target": "自身", "do": effects}
    if giver is not None:
        trigger["giver"] = giver
    return {"id": plugin_id, "plugin": {
        "id": plugin_id, "name": "元素活化", "status": "待验证",
        "source": {"kind": "官方元能技", "skill_id": skill_id, "text": original}, "note": note,
        "triggers": [trigger],
    }}


def _element_skill_name(src, skill_id):
    """从官方技能配置读元能技名称；测试桩或旧配置缺少时使用通用名称。"""
    item = (src.get("skills") or {}).get(str(skill_id)) or {}
    return item.get("name") or ELEMENT_SKILLS.get(skill_id, {}).get("name") or "未知"


def _warn_element_skill_unmodeled(skill_id, skill, warnings):
    omission = skill.get("unmodeled")
    if omission:
        warning = "元能技 %s 的%s未建模" % (skill_id, omission)
        if warning not in warnings:
            warnings.append(warning)


# ---------------------------------------------------------------- 转换技（元素技 / 赋能技 / 幻元技）
#
# 官方 `TransformSkillConfig` 的 `type` 决定走哪条分支：0 元素技、1 赋能技、2 幻元技（`aoqi_sim/transform.py`）。
# **不按段的位置猜类型**：阵型代码 `ts.s` 与对手 `tsd` 都按技能号查表。
# 结算顺序：先完成所有改属性（元素技目标 + 幻元技），再按**最终属性**挂[元素活化]等元素技插件
# （客户端是先全部 transformEffect 再生效；口径待试用验证）。


def _int_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 元素技插件统一挂载（三条路径共用）
#
# 三条装配路径（阵型代码 / 战报 tsd 与 --element-skill / PVP 右阵）都只做**第一遍改属性**，
# 把「技能号 + 施放者 + 目标 + 阵营」记成 cast；等双方单位全部就绪、并且都过了第一遍之后，
# 再统一调用 `_mount_element_plugins` 做**第二遍挂载**（2026-11-24 主人裁定）：
# 这样「全阵」才能看到对方单位，也保证对方变色后的最终属性已经生效。


def element_skill_scope(skill):
    """元素技作用域：显式 scope 优先；旧数据没有 scope 时按 target 前缀「全阵」推断。"""
    scope = (skill or {}).get("scope")
    if scope in ("team", "all"):
        return scope
    return "all" if str((skill or {}).get("target") or "").startswith("全阵") else "team"


def _warn_once(warnings, text):
    if warnings is not None and text not in warnings:
        warnings.append(text)


def infer_element_caster(units, skill_id, team):
    """技能号 → 施放者 uid（官方约定：授予者本体 raceId = 技能号 − 500000）。

    只认同一阵营、按本体 raceId 匹配（皮肤经 base_race_id 归一）；优先主精灵、再按格子编号。
    找不到时返回 None —— 调用方按 G3 记 warning 并跳过需要施放者的插件，不抛 InputError。
    """
    number = _int_or_none(skill_id)
    if number is None or number < 500000:
        return None
    base = number - 500000
    candidates = []
    for unit in units or ():
        if unit.get("team") != team:
            continue
        if base not in (unit.get("race_id"), unit.get("base_race_id")):
            continue
        candidates.append(unit)
    if not candidates:
        return None

    def rank(unit):
        relation = unit.get("relation") or {}
        return (bool(relation), unit.get("slot", 9), str(unit.get("uid")))

    return sorted(candidates, key=rank)[0].get("uid")


def _attach_element_plugin(unit, skill_id, caster_uid):
    """给单位挂一条元素技/赋能技插件（按插件 ID 去重）；返回是否真的新挂。"""
    plugin_id = "元素技:%s" % skill_id
    plugins = unit.setdefault("plugins", [])
    for item in plugins:
        existing = item.get("id") if isinstance(item, dict) else item
        if existing == plugin_id:
            return False
    plugins.append({"id": plugin_id, "params": {"caster": caster_uid}})
    return True


def element_casts_from_segments(segments, team, by_slot=None, by_instance=None):
    """转换技分段 → 待挂载 cast 列表（只取第一条 entry 作为目标，与既有 tsd 口径一致）。"""
    casts = []
    for segment in segments or ():
        if not isinstance(segment, dict):
            continue
        skill_id = _int_or_none(segment.get("skill_id"))
        if skill_id is None:
            continue
        target_uid = None
        entries = segment.get("entries") or []
        if entries:
            key = entries[0].get("key")
            unit = by_slot.get(key) if by_slot else None
            if unit is None and by_instance:
                unit = by_instance.get(key)
            if isinstance(unit, dict):
                target_uid = unit.get("uid")
        casts.append({"skill_id": skill_id, "team": team, "target_uid": target_uid,
                      "caster_uid": None})
    return casts


def _mount_element_plugins(src, units, casts, warnings):
    """第二遍：按 cast 列表挂元素技 / 赋能技插件。

    - 赋能技（type 1）：挂到 cast 记录的**目标单位**；目标或施放者缺失时 warning + 跳过（G3）；
    - 专用元素技（ELEMENT_PLUGIN_SKILLS）：挂到施放者一份；施放者缺失时 warning + 跳过（G3）；
    - 通用元素技：按作用域 team/all，给当前属性匹配的单位各挂一份 `[元素活化]`（含 extra_statuses）；
      双方同时携带同一个「全阵」技能时按 (单位, 技能号) 去重，给予者优先取本单位施放者。
    """
    if not casts:
        return
    by_uid = {unit.get("uid"): unit for unit in units or ()}
    by_skill = {}
    for cast in casts:
        skill_id = _int_or_none(cast.get("skill_id"))
        if skill_id is None:
            continue
        entry = dict(cast)
        entry["skill_id"] = skill_id
        if entry.get("caster_uid") is None:
            entry["caster_uid"] = infer_element_caster(units, skill_id, entry.get("team"))
        by_skill.setdefault(skill_id, []).append(entry)
    mounted = set()
    for skill_id in sorted(by_skill):
        skill_casts = by_skill[skill_id]
        skill = ELEMENT_SKILLS.get(skill_id)
        if skill_id in ELEMENT_EMPOWERMENT_SKILLS:
            for cast in skill_casts:
                target = by_uid.get(cast.get("target_uid"))
                caster_uid = cast.get("caster_uid")
                if target is None:
                    _warn_once(warnings, "赋能技 %s 没有可用的目标单位，本次跳过" % skill_id)
                    continue
                if caster_uid is None:
                    _warn_once(warnings, "赋能技 %s 找不到在场的施放者，本次跳过" % skill_id)
                    continue
                _attach_element_plugin(target, skill_id, caster_uid)
            continue
        if skill_id in ELEMENT_PLUGIN_SKILLS:
            for cast in skill_casts:
                caster_uid = cast.get("caster_uid")
                if caster_uid is not None and caster_uid in by_uid:
                    _attach_element_plugin(by_uid[caster_uid], skill_id, caster_uid)
                    continue
                # 授予者不在场：保留 M3 S2 的回落口径（每只匹配属性的本单位各挂一份，caster=自己），
                # 否则整队会「装配成功但完全没有效果」；连回落目标都没有时才 warning + 跳过。
                wanted = str((ELEMENT_SKILLS.get(skill_id) or {}).get("element"))
                holders = [unit for unit in (units or ())
                           if unit.get("team") == cast.get("team")
                           and str(unit.get("element")) == wanted]
                if not holders:
                    _warn_once(warnings, "元素技 %s 找不到在场的施放者，本次跳过" % skill_id)
                    continue
                for unit in holders:
                    _attach_element_plugin(unit, skill_id, unit["uid"])
            continue
        if skill is None:
            continue                       # 未建模类型 0：属性已在第一遍改过，告警由调用方记
        scope = element_skill_scope(skill)
        wanted = str(skill.get("element"))
        for unit in sorted(units or (), key=lambda u: (u.get("team", 0), u.get("slot", 9),
                                                       str(u.get("uid")))):
            if str(unit.get("element")) != wanted:
                continue
            own = next((c for c in skill_casts if c.get("team") == unit.get("team")), None)
            if scope == "team" and own is None:
                continue
            chosen = own or skill_casts[0]
            key = (unit.get("uid"), skill_id)
            if key in mounted:
                continue
            # 2026-12-05（SIM-3.1）：「全阵」的跨队挂载保留（2026-11-24 裁定），但只继承
            # [元素活化] 这类无主属性；带「状态给予者」的附加状态（507396 的[至元御寰]）必须是
            # **本方**施放者发的，否则敌阵单位每次大回合首次出手都会给我方元素极 +1 层，第 6 层
            # 提前一个己阵完整回合（bi_44823716180 锁到真实正常出手的 1:1566；bi_44823275013 锁到
            # 1:2445）。双证消融：跨队不继承[至元御寰]后，5013 的锁 {1:2422, 1:1554} 与真实逐个相同。
            cross_team = chosen.get("team") != unit.get("team")
            mount_skill = skill
            if cross_team and skill.get("extra_statuses"):
                mount_skill = dict(skill, extra_statuses=(),
                                   text=(skill.get("text") or "") + "\n（跨队挂载：只保留[元素活化]，不继承[至元御寰]）")
            plugin = _element_skill_plugin(skill_id, unit.get("uid"), mount_skill,
                                           giver=None if cross_team else chosen.get("caster_uid"))
            plugins = unit.setdefault("plugins", [])
            if not any(isinstance(item, dict) and item.get("id") == plugin["id"] for item in plugins):
                plugins.append(plugin)
            mounted.add(key)


def _race_info_of(src):
    """`race_info(src["dictionary"])`；图鉴缺失时返回空表（只影响按本体兜底的展示口径）。"""
    try:
        return race_info(src.get("dictionary") or {})
    except Exception:                                          # noqa: BLE001 - 只用于兜底，失败不影响建模
        return {}


def _units_by_instance(units, team=None):
    """实例 id（战报/对手消息里的 `id`）→ 单位；用于对手 `tsd` 的键。"""
    out = {}
    for unit in units or ():
        if team is not None and unit.get("team") != team:
            continue
        iid = _int_or_none(unit.get("instance_id", unit.get("fighter_id")))
        if iid is not None:
            out.setdefault(iid, unit)
    return out


def _race_for_element(unit, race_info_by_id):
    """改属性要用的**实际** raceId；查不到本体时退回自身 raceId（不猜）。"""
    base = _unit_base_race(unit, race_info_by_id)
    return unit.get("race_id") if base is None else base


def _warn_unknown_transform(warnings, skill_id, kind):
    warning = "%s %s 不在官方转换技配置里" % (kind, skill_id)
    if warning not in warnings:
        warnings.append(warning)


def _apply_self_element(src, skill_id, caster, index_raw, warnings, where, race_info_by_id=None,
                        overrides=None, record=None):
    """幻元技一条：校验施放者与下标，改单位开战属性；返回 `(是否改了属性, 记录或 None)`。

    - 技能号查不到、或该单位的 `transformSkillNo` 不是同一个技能 → 中文警告并跳过（不改属性）；
    - 下标越界或缺失 → 中文警告并跳过；
    - `where(unit)` 给出「x 号格」这类位置描述；`overrides` 记录每个单位最后一次改属性的来源，
      元素技与幻元技同指一只时按**后出现**的那条为准（客户端「后设置的清掉前一个」）。
    """
    where_text = where(caster)
    item = transform_skill(src, skill_id)
    if item is None or item.get("type") != SELF_ELEMENT_SKILL:
        _warn_unknown_transform(warnings, skill_id, "幻元技")
        return False, None
    if caster is None:
        warning = "幻元技 %s 的施放者 %s对应不上本方单位" % (skill_id, where_text)
        if warning not in warnings:
            warnings.append(warning)
        return False, None
    holder = self_element_skill_of(src, _race_for_element(caster, race_info_by_id))
    if holder is None or holder.get("id") != skill_id:
        warning = "幻元技 %s 的施放者 %s不是持有该幻元技的精灵，未改属性" % (skill_id, where_text)
        if warning not in warnings:
            warnings.append(warning)
        return False, None
    index = _int_or_none(index_raw)
    if index is None or index < 0 or index >= len(item.get("attributes") or []):
        warning = "幻元技 %s 所选属性下标 %s 不在配置列表里，未改属性" % (skill_id, index_raw)
        if warning not in warnings:
            warnings.append(warning)
        return False, None
    element = self_element_attribute(src, skill_id, index)
    if element is None:
        warning = "幻元技 %s 所选属性下标 %s 不在配置列表里，未改属性" % (skill_id, index_raw)
        if warning not in warnings:
            warnings.append(warning)
        return False, None
    element_text = str(element)
    if overrides is not None and caster.get("uid") in overrides and overrides[caster["uid"]] != "幻元技":
        warning = "幻元技 %s：%s，以本条为准" % (skill_id, SELF_ELEMENT_CONFLICT)
        if warning not in warnings:
            warnings.append(warning)
    caster["element"] = element_text
    if overrides is not None:
        overrides[caster["uid"]] = "幻元技"
    if record is not None:
        record.update({"caster_uid": caster.get("uid"), "index": index, "element": element_text})
    return True, {"skill_id": item["id"], "name": item.get("name"),
                  "caster_uid": caster.get("uid"), "index": index, "element": element_text}


def _parse_transform_segments(raw):
    """转换技字符串 → `[{skill_id, entries: [{key, index}]}]`（按原顺序）。

    格式（官方 `TransformSkillInfo.toString` / `FormationBase.transformSkillToString`）：
    `技能号&键:下标#键:下标`，多段用 `$` 连接（先元素技/赋能技、后幻元技；空段表示没有）。
    **键的含义按调用方上下文解释**：阵型代码 `ts.s` 的 `p` 是格号，`cf.tsd` 的键是精灵实例 id。
    """
    out = []
    for segment in str(raw or "").split("$"):
        segment = segment.strip()
        if not segment:
            continue
        head, _sep, rest = segment.partition("&")
        skill_id = _int_or_none(head)
        if skill_id is None:
            out.append({"skill_id": head, "entries": []})
            continue
        entries = []
        for chunk in rest.split("#"):
            chunk = chunk.strip()
            if not chunk:
                continue
            key_text, _colon, index_text = chunk.partition(":")
            entries.append({"key": _int_or_none(key_text),
                            "raw_key": key_text.strip(),
                            "index": _int_or_none(index_text)})
        out.append({"skill_id": skill_id, "entries": entries})
    return out


def _apply_transform_string(src, raw, units, warnings, team, metadata=None,
                            race_info_by_id=None, by_slot=None, by_instance=None, overrides=None):
    """对手 `cf.tsd` / 布阵 `transformSkill` / 阵型代码 `ts.s` → 逐段按**类型**分流并改开战属性。

    - 技能号在官方配置里且 `type == 2` → 幻元技分支（键是施放者格号或实例 id）；
    - 其余交给调用方既有的元素技/赋能技分支（这里只返回 `element_segments`）。
    - `metadata` 传入时写 `self_element_skills`（真正生效的那几条）。

    返回 `{"element_segments": [...], "self_element_segments": [...]}`。
    """
    element_segments, self_segments, ops = [], [], []
    by_slot = by_slot or {}
    by_instance = by_instance if by_instance is not None else {}
    for segment in _parse_transform_segments(raw):
        skill_id = segment["skill_id"]
        if transform_type(src, skill_id) == SELF_ELEMENT_SKILL:
            for entry in segment["entries"]:
                caster = None
                where_text = ""
                if entry["key"] is not None and entry["key"] in by_slot:
                    caster = by_slot[entry["key"]]
                    where_text = "%d 号格" % entry["key"]
                elif entry["key"] is not None:
                    caster = by_instance.get(entry["key"])
                    where_text = ("%d 号格" % (caster["slot"] + 1)) if (caster and caster.get("slot") is not None) else ("精灵实例 %s" % entry["raw_key"])
                if self_segments:
                    warnings.append("一阵只能有一个幻元技生效，已忽略 %s（%s）" %
                                    (skill_id, where_text or "未知格"))
                    continue
                record = {"skill_id": skill_id, "name": None, "caster_uid": None,
                          "index": None, "element": None}
                changed, info = _apply_self_element(
                    src, skill_id, caster, entry["index"], warnings,
                    where=lambda unit: where_text or "未知格",
                    race_info_by_id=race_info_by_id, overrides=overrides, record=record)
                if changed:
                    record["name"] = (info or {}).get("name")
                    self_segments.append(record)
                    ops.append({"uid": caster.get("uid"), "element": record["element"]})
            continue
        element_segments.append({"skill_id": skill_id, "entries": list(segment["entries"])})
    if metadata is not None:
        if self_segments:
            metadata["self_element_skills"] = list(metadata.get("self_element_skills") or []) + self_segments
        if ops:
            metadata["element_transforms"] = list(metadata.get("element_transforms") or []) + ops
            metadata["element_transform_note"] = ELEMENT_TRANSFORM_NOTE
    return {"element_segments": element_segments, "self_element_segments": self_segments}


def _self_element_observed(src, units, race_info_by_id, observed_elements=None):
    """`from-report` 的观察诊断：战报属性 ≠ 图鉴属性、且战报属性在该单位幻元技的可选列表里。

    **只记录，不参与引擎规则**（重放照旧用 `cts[].attr`，见规格 2026-10-12 第 0.4 节）。
    `observed_elements` 是应用转换技**之前**的战报属性（uid → 属性）；不传时用单位当前属性。
    单位同时可能是元素技目标时写「来源不唯一」。
    """
    out = []
    observed_elements = observed_elements if observed_elements is not None else {}
    for unit in units or ():
        item = self_element_skill_of(src, _race_for_element(unit, race_info_by_id))
        if item is None:
            continue
        pet = _dictionary_pet(src, _race_for_element(unit, race_info_by_id))
        original = str((pet or {}).get("attributes") or "")
        seen = observed_elements.get(unit.get("uid"), unit.get("element"))
        observed = str(seen if seen is not None else "")
        if not original or observed == original:
            continue
        attributes = [str(x) for x in item.get("attributes") or []]
        if observed not in attributes:
            continue
        other_skill = _unit_element_skill_number(unit)
        out.append({"uid": unit.get("uid"), "skill_id": item["id"], "from": original,
                    "to": observed, "index": attributes.index(observed),
                    "source_ambiguous": other_skill is not None,
                    "note": "观察诊断：战报属性已是幻元技变换后的属性，重放不据此再改一次"})
    return out


def _unit_element_skill_number(unit):
    """单位自带的元素技/赋能技编号（观察记录里用于判断「来源不唯一」）；没有则 None。"""
    for item in unit.get("plugins") or ():
        plugin_id = item.get("id") if isinstance(item, dict) else item
        if isinstance(plugin_id, str) and plugin_id.startswith("元素技:"):
            number = _int_or_none(plugin_id.split(":")[1])
            if number is not None:
                return number
    return None


def _formation_occupants(decoded):
    """读取阵型代码里的主体与关联精灵，关联精灵也占一个可选中的格子。"""
    entries = decoded.get("ps")
    if not isinstance(entries, list):
        raise FormationCodeError("阵型代码里没有站位数组 ps")
    occupants = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise FormationCodeError("阵型代码第 %d 个站位不是对象" % (index + 1))
        for linked, data in ((False, entry), (True, entry.get("a"))):
            if data is None:
                continue
            if not isinstance(data, dict):
                raise FormationCodeError("阵型代码第 %d 个关联精灵不是对象" % (index + 1))
            slot, race = data.get("p"), data.get("r")
            if not isinstance(slot, int) or isinstance(slot, bool) or not 0 <= slot <= 8:
                raise FormationCodeError("阵型代码第 %d 个精灵的格子编号不在 0–8 之间" % (index + 1))
            if not isinstance(race, int) or isinstance(race, bool):
                raise FormationCodeError("阵型代码第 %d 个精灵缺少本体 raceId" % (index + 1))
            occupants.append({"slot": slot, "base_race_id": race, "linked": linked,
                              "order": index * 2 + int(linked),
                              # 关联条目的主人 raceId（用于判断天觉召唤/书灵：这两类不会出现在单位列表里）
                              "owner_race": entry.get("r") if linked else None})
    return occupants


def _is_created_by_engine(src, occupant):
    """阵型代码里的这个关联条目是否由引擎开战时创建（天觉召唤）或根本不建单位（书灵）。

    这两类本来就不在试用/PVP 的单位列表里，配对不上是正常的，不该报「对应不上我方单位」（T6）。
    """
    if not occupant.get("linked") or occupant.get("owner_race") is None:
        return False
    kind = carry_kind(src, occupant["owner_race"], occupant["base_race_id"])
    return kind in ("天觉召唤", "书灵")


def _unit_base_race(unit, race_info_by_id=None):
    race = _race_number(unit.get("base_race_id"))
    if race is not None:
        return race
    race = _race_number(unit.get("race_id"))
    info = (race_info_by_id or {}).get(race)
    return info["base"] if info is not None else race


def _record_formation_unmodeled(unmodeled, items):
    """把阵型代码未建模项并入现有的按单位整理的覆盖清单。"""
    for item in items:
        uid, race, label = item["uid"], item["race_id"], item["label"]
        row = unmodeled.get(uid) if uid is not None else None
        if row is None:
            if uid is None:
                row = unmodeled.setdefault("formation_code", {"kind": "formation_code", "items": []})
                record = {"skill_id": item["skill_id"], "race_id": race, "text": label}
                if record not in row["items"]:
                    row["items"].append(record)
                continue
            row = {"race_id": race if race is not None else 0,
                   "name": item.get("unit_name") or "阵型代码元素技", "clauses": [], "entries": []}
            unmodeled[uid] = row
        if label not in row["entries"]:
            row["entries"].append(label)


def normalize_active_psychic(src, psychic_skill, units, team=0, race_info_by_id=None):
    """生效通灵技号归一（T11）：阵型代码写的是皮肤号时，改成本阵营实际能绑定的通灵技号。

    阵型代码 `sc.p.i` 可能是**皮肤**的通灵技号（守阵里 7566 闪耀一刻·昆吾 → 807566），而上阵单位
    按本体装配（单位的通灵技号是 807560）。`Engine._bind_psychics` 严格比对技能号，不等就静默跳过，
    结果整场 0 次通灵（收魂、通灵形态、灵盾/复活、队伍效果全丢）。

    归一顺序：
    ① 本阵营已配对单位里有人自己的通灵技号（按它**自己的** raceId 取图鉴 `psychicsSkillNo`）就是它
      → 原样使用；
    ② 用 `protocol.dictionary_skill_index` 找出哪些 raceId 的通灵技是这个号，把它们归到本体；
       若本阵营**恰好一只**已配对单位的本体在其中、且该单位自己的通灵技号非 0 → 改用那个号；
    ③ 仍找不到 → 返回原值，并给出「在本阵营找不到对应的通灵师」的构建警告（引擎另报 unsupported）。

    返回 (实际写进 `scene.active_psychic` 的号, [中文警告])。
    """
    value = _first_int(psychic_skill)
    if value is None:
        return psychic_skill, []
    dictionary = src.get("dictionary") or {}
    info = race_info_by_id if race_info_by_id is not None else race_info(dictionary)

    def base_of(race):
        race = _race_number(race)
        entry = info.get(race) if isinstance(race, int) else None
        return entry["base"] if entry is not None else race

    own = []                                        # [(单位, 该单位自己的通灵技号或 None)]
    for unit in units or ():
        if not isinstance(unit, dict) or unit.get("team") != team:
            continue
        pet = dictionary.get(str(_race_number(unit.get("race_id"))))
        skill = _psychic_skill_number(pet) if isinstance(pet, dict) else None
        own.append((unit, skill))
    if any(skill == value for _unit, skill in own):
        return psychic_skill, []                    # ① 代码的号本来就是某只单位自己的通灵技号
    from aoqi_client.protocol import dictionary_skill_index
    index = dictionary_skill_index(dictionary, fields=("psychicsSkillNo",))
    bases = {}                                      # 本体 → 拥有这个通灵技号的 raceId 列表
    for item in index.get(str(value)) or ():
        race = _race_number(item.get("race_id"))
        if not isinstance(race, int):
            continue
        bases.setdefault(base_of(race), []).append(race)
    matched = [(unit, skill, base_of(unit.get("race_id"))) for unit, skill in own
               if skill and base_of(unit.get("race_id")) in bases]
    if len(matched) == 1:                           # ② 唯一一只同本体的已配对单位
        _unit, skill, base = matched[0]
        skin = next((race for race in bases.get(base, ()) if race != base), None)
        if skin is not None:
            warning = ("生效通灵技 %d 属于皮肤 %d，已按本体 %d 的通灵技 %d 绑定"
                       % (value, skin, base, skill))
        else:
            warning = ("生效通灵技 %d 与本体 %d 同源，已按该单位的通灵技 %d 绑定"
                       % (value, base, skill))
        return skill, [warning]
    # ③ 找不到唯一可绑定的通灵师：原样写回，由引擎结算时报 unsupported
    return psychic_skill, ["生效通灵技 %d 在本阵营找不到对应的通灵师" % value]


def _apply_formation_code(src, raw_code, decoded, units, warnings, scene=None, report_units=False, team=0,
                           defer_plugins=False):
    """共用阵型格子映射与 ts 分流：第一遍改属性并记 cast，第二遍统一挂元素技/赋能技插件。

    team 指定按哪一方的单位配对（默认我方 0）：生效通灵技写进该阵营。
    `defer_plugins=True` 时**不在这里挂插件**，把 cast 放进返回值的 `element_casts`，
    由调用方在双方第一遍都完成、单位合并之后统一调用 `_mount_element_plugins`（跨队「全阵」用）。
    """
    race_info_by_id = race_info(src.get("dictionary") or {})
    occupants = _formation_occupants(decoded)
    code_by_base, units_by_base = {}, {}
    for occupant in occupants:
        code_by_base.setdefault(occupant["base_race_id"], []).append(occupant)
    for unit in units:
        if unit.get("team") != team:
            continue
        base = _unit_base_race(unit, race_info_by_id)
        if base is not None:
            units_by_base.setdefault(base, []).append(unit)
    for group in code_by_base.values():
        group.sort(key=lambda item: (item["slot"], item["linked"], item["order"]))
    for group in units_by_base.values():
        group.sort(key=lambda unit: (unit.get("slot", 9), str(unit.get("uid", ""))))

    location_name = "战报单位" if report_units else "我方单位"
    matched = []
    for base in sorted(set(code_by_base) | set(units_by_base)):
        code_group = code_by_base.get(base, [])
        unit_group = units_by_base.get(base, [])
        if len(code_group) > 1 or len(unit_group) > 1:
            # 只在两边数量不一致、真的对不上人时提示（下面两条会把缺的那几位逐条写出来）；
            # 数量相等时配对完全由位置决定，是确定结果，不再当警告（e2e 的 strict 会把警告当失败）。
            if code_group and unit_group and len(code_group) != len(unit_group):
                warnings.append("本体 %s 有多只且数量不一致，已按代码格子顺序与%s slot 顺序依次配对" %
                                (base, location_name))
        for occupant, unit in zip(code_group, unit_group):
            occupant["uid"] = unit["uid"]
            occupant["unit"] = unit
            matched.append(occupant)
        for occupant in code_group[len(unit_group):]:
            if _is_created_by_engine(src, occupant):
                continue                    # 天觉由引擎开战时创建、书灵不建单位：本来就不在单位列表里
            warnings.append("代码格 %d 的本体 %s 对应不上%s" %
                            (occupant["slot"], base, location_name))
        for unit in unit_group[len(code_group):]:
            warnings.append("%s %s 本体 %s 对应不上阵型代码" % (location_name, unit["uid"], base))

    by_slot = {}
    by_base = {}
    for occupant in matched:
        by_slot.setdefault(occupant["slot"], []).append(occupant)
        by_base.setdefault(occupant["base_race_id"], []).append(occupant)
    for group in by_slot.values():
        group.sort(key=lambda item: (item["linked"], item["order"]))
    for group in by_base.values():
        group.sort(key=lambda item: (item["slot"], item["linked"], item["order"]))

    sc_part = decoded.get("sc") or {}
    hero = sc_part.get("h") if isinstance(sc_part, dict) else None
    psychic = sc_part.get("p") if isinstance(sc_part, dict) else None
    hero_skill = hero.get("i") if isinstance(hero, dict) else None
    psychic_skill = psychic.get("i") if isinstance(psychic, dict) else None
    hero_skill = None if hero_skill in (-1, 0, "-1", "0") else hero_skill
    psychic_skill = None if psychic_skill in (-1, 0, "-1", "0") else psychic_skill
    metadata = {"code": raw_code, "hero_skill": hero_skill, "psychic_skill": psychic_skill,
                "element_skills": []}
    if psychic_skill is not None:
        # 代码里的通灵技号可能是**皮肤**的通灵技号，而单位按本体装配：先归一到本阵营实际能绑定的号，
        # 否则 `Engine._bind_psychics` 比对不等就静默跳过，整场 0 次通灵（T11）。
        # metadata 里代码原值照旧留在 psychic_skill，归一后的值另存 psychic_skill_bound。
        bound, psychic_warnings = normalize_active_psychic(
            src, psychic_skill, [occupant["unit"] for occupant in matched], team, race_info_by_id)
        metadata["psychic_skill_bound"] = bound
        if scene is not None:
            scene.setdefault("active_psychic", {"0": None, "1": None})[str(team)] = bound
        for warning in psychic_warnings:
            if warning not in warnings:
                warnings.append(warning)

    element_skills, self_element_skills, unmodeled = [], [], []
    ts_part = sc_part.get("ts") if isinstance(sc_part, dict) else None
    specs = ts_part.get("s") if isinstance(ts_part, dict) else []
    if specs is None:
        specs = []
    if not isinstance(specs, list):
        raise FormationCodeError("阵型代码里的元素技列表 ts.s 格式不对")
    # 第一遍：分流并立刻完成**所有**改属性（元素技目标 + 幻元技）；[元素活化] 等插件留到第二遍按最终属性挂。
    caster_offsets = {}
    transform_ops = []
    element_casts = []
    role_of = {}
    for entry in specs:
        if not isinstance(entry, dict):
            warnings.append("元素技条目不是对象，未建模")
            continue
        raw_skill_id = entry.get("i")
        try:
            skill_id = int(raw_skill_id)
        except (TypeError, ValueError):
            skill_id = None
        selected = entry.get("s") or []
        first = selected[0] if isinstance(selected, list) and selected and isinstance(selected[0], dict) else {}
        slot_value = first.get("p")
        target_slot = slot_value if isinstance(slot_value, int) and not isinstance(slot_value, bool) \
            and 0 <= slot_value <= 8 else None
        index = first.get("i")

        # 幻元技（官方类型 2）：`p` 是**施放者自己**所在格，`i` 是所选属性下标。
        # 只认明确带下标的那一条：客户端写幻元技时 `s[0]` 一定有 `i`（下标可以为 0）。
        if skill_id is not None and transform_type(src, skill_id) == SELF_ELEMENT_SKILL:
            if self_element_skills:
                where_str = ("%d 号格" % (target_slot + 1)) if target_slot is not None else "未知格"
                warnings.append("一阵只能有一个幻元技生效，已忽略 %s（%s）" % (skill_id, where_str))
                continue
            if "i" not in first:
                continue
            record = {"skill_id": skill_id, "name": None, "caster_uid": None, "index": None, "element": None}
            target_occupants = by_slot.get(target_slot, []) if target_slot is not None else []
            caster_unit = target_occupants[0]["unit"] if target_occupants else None
            changed, info = _apply_self_element(
                src, skill_id, caster_unit, index, warnings,
                where=lambda unit: ("%d 号格" % target_slot) if target_slot is not None else "未知格",
                race_info_by_id=race_info_by_id, overrides=role_of, record=record)
            if changed and caster_unit is not None:
                record["name"] = (info or {}).get("name")
                self_element_skills.append(record)
                transform_ops.append({"uid": caster_unit["uid"], "element": record["element"]})
            continue

        target_occupants = by_slot.get(target_slot, []) if target_slot is not None else []
        target_uid = target_occupants[0]["uid"] if target_occupants else None
        if target_uid is None and skill_id is not None:
            warnings.append("元素技 %s 选择的代码格 %s 对应不上我方单位" %
                            (skill_id, target_slot if target_slot is not None else "未知"))
        metadata["element_skills"].append({"skill_id": skill_id if skill_id is not None else raw_skill_id,
                                           "caster_uid": None, "target_uid": target_uid})
        slots = [target_slot] if target_slot is not None else []
        element_skills.append({"skill_id": skill_id if skill_id is not None else raw_skill_id, "slots": slots})
        if skill_id is None:
            warning = "元素技 %s 未建模" % raw_skill_id
            if warning not in warnings:
                warnings.append(warning)
            target_unit = next((unit for unit in units if unit.get("uid") == target_uid), None)
            unmodeled.append({"uid": target_uid, "race_id": None, "skill_id": 0,
                              "label": warning, "unit_name": target_unit.get("name") if target_unit else None})
            continue

        caster_uid = None
        source_base = skill_id - 500000 if skill_id >= 500000 else None
        caster_candidates = by_base.get(source_base, []) if source_base is not None else []
        if caster_candidates:
            offset = caster_offsets.get(source_base, 0)
            caster = caster_candidates[min(offset, len(caster_candidates) - 1)]
            caster_offsets[source_base] = offset + 1
            caster_uid = caster["uid"]
        metadata["element_skills"][-1]["caster_uid"] = caster_uid

        if skill_id in ELEMENT_SKILLS:
            skill = ELEMENT_SKILLS[skill_id]
            _warn_element_skill_unmodeled(skill_id, skill, warnings)
            official_elem = element_skill_attribute(src, skill_id)
            if official_elem is not None:
                if str(skill.get("element")) != str(official_elem):
                    warnings.append("元素技 %s 内置属性 %s 与官方配置 %s 不一致，按官方配置"
                                    % (skill_id, skill.get("element"), official_elem))
                effective_elem = official_elem
            else:
                effective_elem = skill["element"]
            if target_uid is not None:
                target_unit = next(unit for unit in units if unit["uid"] == target_uid)
                if target_unit["uid"] in role_of and role_of[target_unit["uid"]] != "元素技":
                    warning = "元素技 %s：%s，以本条为准" % (skill_id, SELF_ELEMENT_CONFLICT)
                    if warning not in warnings:
                        warnings.append(warning)
                target_unit["element"] = effective_elem
                role_of[target_unit["uid"]] = "元素技"
                transform_ops.append({"uid": target_unit["uid"], "element": effective_elem})
            element_casts.append({"skill_id": skill_id, "team": team, "target_uid": target_uid,
                                  "caster_uid": caster_uid})
            continue

        # 赋能技（type 1）：第一遍只记 cast（目标 + 施放者），第二遍统一挂插件。
        # 施放者 / 目标缺失时由 _mount_element_plugins 记 warning + 跳过（G3），不再写
        # params.caster=None 让引擎 _params 抛 InputError 崩掉整场。
        if skill_id in ELEMENT_EMPOWERMENT_SKILLS:
            element_casts.append({"skill_id": skill_id, "team": team, "target_uid": target_uid,
                                  "caster_uid": caster_uid})
            continue

        # 未建模的类型 0 元素技：不在 ELEMENT_SKILLS 里、但官方转换技配置给出了转换属性时，
        # 至少按官方属性改目标单位属性（与已知元素技同一段逻辑）；不挂[元素活化]等插件，
        # 照旧写一条未建模记录（规格 A3）。
        official_elem = element_skill_attribute(src, skill_id)
        if official_elem is not None:
            if target_uid is not None:
                target_unit = next(unit for unit in units if unit["uid"] == target_uid)
                if target_unit["uid"] in role_of and role_of[target_unit["uid"]] != "元素技":
                    warning = "元素技 %s：%s，以本条为准" % (skill_id, SELF_ELEMENT_CONFLICT)
                    if warning not in warnings:
                        warnings.append(warning)
                target_unit["element"] = official_elem
                role_of[target_unit["uid"]] = "元素技"
                transform_ops.append({"uid": target_unit["uid"], "element": official_elem})
            warning = "元素技 %s 只按官方配置改属性，其余效果未建模" % skill_id
            if warning not in warnings:
                warnings.append(warning)
            unmodeled_uid = caster_uid or target_uid
            unmodeled_unit = next((unit for unit in units if unit.get("uid") == unmodeled_uid), None)
            unmodeled.append({"uid": unmodeled_uid, "race_id": source_base, "skill_id": skill_id,
                              "label": warning,
                              "unit_name": unmodeled_unit.get("name") if unmodeled_unit else None})
            continue

        reason = UNMODELED_ELEMENT_SKILLS.get(skill_id)
        warning = "元素技 %s 未建模%s" % (skill_id, "：" + reason if reason else "")
        if warning not in warnings:
            warnings.append(warning)
        unmodeled_uid = caster_uid or target_uid
        unmodeled_unit = next((unit for unit in units if unit.get("uid") == unmodeled_uid), None)
        unmodeled.append({"uid": unmodeled_uid, "race_id": source_base, "skill_id": skill_id,
                          "label": warning, "unit_name": unmodeled_unit.get("name") if unmodeled_unit else None})

    # 第二遍：单侧调用时立刻挂；多阵营装配（defer_plugins=True）由调用方在合并后统一挂。
    if not defer_plugins:
        _mount_element_plugins(src, units, element_casts, warnings)
    if transform_ops:
        metadata["element_transforms"] = transform_ops
        metadata["element_transform_note"] = ELEMENT_TRANSFORM_NOTE
    if self_element_skills:
        # 只记**真正生效**的幻元技条目；没有幻元技时不写这个键（旧断言与旧输入结构不受影响）
        metadata["self_element_skills"] = self_element_skills
    return {"formation_code": metadata, "element_skills": element_skills,
            "self_element_skills": self_element_skills, "unmodeled": unmodeled,
            "element_casts": element_casts}


def _element_activation_skills(src, element_skill_rows):
    """元素技条目 → [(技能号, 技能定义, 施放者 uid 或 None)]，供第二遍按最终属性挂[元素活化]。

    施放者（caster_uid）用于第 4 批 G2 的元素技「给予者」：同一次元素技给全阵挂状态时，
    状态 giver 应是施放这件元素技的精灵，而不是各自获得状态的单位。阵型代码路径能给出施放者格；
    战报路径（`--element-skill`）不记录施放者，按 None 处理。
    """
    out, index_of = [], {}
    for row in element_skill_rows or ():
        skill_id = row.get("skill_id")
        skill = ELEMENT_SKILLS.get(skill_id)
        if skill is None:
            continue
        if skill_id in index_of:
            place = index_of[skill_id]
            if out[place][2] is None and row.get("caster_uid") is not None:
                out[place] = (out[place][0], out[place][1], row.get("caster_uid"))
            continue
        index_of[skill_id] = len(out)
        out.append((skill_id, skill, row.get("caster_uid")))
    return out



def _add_dora_dream_hero_skill(skill_id, units, team=0):
    """阵型选择哆啦英雄技且上阵至少五位梦之队成员时，给站位最后两位发放效果。

    返回结果摘要（不是这个技能时返回 None）。第 3 批起阵营由调用方传入，敌方同样生效。
    """
    if skill_id != 306486:
        return None
    members = [unit for unit in units if unit.get("team") == team
               and unit.get("base_race_id", unit.get("race_id")) in LINGCHU_DREAM_TEAM]
    if len(members) < 5:
        return {"active": False, "reason": "灵初梦之队精灵 %d 位，少于 5 位" % len(members),
                "counts": {"members": len(members)}}
    recipients = sorted(members, key=lambda unit: (unit["slot"] // 3, unit["slot"] % 3,
                                                    str(unit.get("uid", ""))))[-2:]
    text = "己阵使用灵初梦之队精灵大于等于5只时触发：进入战斗时，己阵站位最后的2位灵初梦之队精灵获得[幻梦成真]"
    for unit in recipients:
        plugin_id = "英雄技:306486:灵初梦之队"
        plugin = {"id": plugin_id, "name": "哆啦英雄技", "status": "待验证",
                  "source": {"kind": "英雄技", "skill_id": 306486, "text": text},
                  "note": "按上阵成员数量与 slot 的纵深、横排顺序选人",
                  "triggers": [{"when": "开战", "target": "自身", "do": [
                      {"effect": "加状态", "name": "幻梦成真", "max_stacks": 1,
                       "tags": ["正面", "灵初"]}]}]}
        item = {"id": plugin_id, "plugin": plugin}
        if not any((existing.get("id") if isinstance(existing, dict) else existing) == plugin_id
                   for existing in unit.setdefault("plugins", [])):
            unit["plugins"].append(item)
    return {"active": True, "reason": "", "counts": {"members": len(members)},
            "recipients": [unit.get("uid") for unit in recipients]}


# 灵初女娲英雄技 306643：「己阵使用神草、神无极精灵大于等于4位时触发：己阵获得3次[生灵赐福]」。
# 神草 21、神无极 27（官方神属性编号，见 CLAUDE.md）；「己阵获得3次」是全阵共享的阵营资源池。
WEAVER_HERO_SKILL = 306643
WEAVER_HERO_ELEMENTS = ("21", "27")
WEAVER_HERO_REQUIRED = 4
WEAVER_CHARGES = 3
WEAVER_POOL = "生灵赐福"
WEAVER_FIXED_DAMAGE = 5000          # [生灵赐福]触发时给攻击者的[固伤提升·5000]（持续1次攻击）


def _add_weaver_hero_skill(skill_id, units, team=0):
    """阵型选择女娲英雄技 306643、且己阵使用单位（含契约/召唤）里神草+神无极合计 ≥ 4 位时：

    己阵获得 3 次[生灵赐福]（用阵营资源表示全阵共享的次数池）。池由第一位上阵单位在开战时发放一次；
    每个上阵单位各挂一条「攻击前」触发器：本次攻击目标在本完整回合内已受到攻击 ≥ 2 次时消耗 1 次，
    令攻击者获得[固伤提升·5000]（持续1次攻击），并给攻击者挂一份[生灵赐福]标记状态——
    女娲天命的「己阵精灵触发[生灵赐福]后…」按「获得状态后 + 事件状态名」接住这次触发（待验证）。
    第 3 批起阵营由调用方传入，敌方同样生效。
    """
    if skill_id != WEAVER_HERO_SKILL:
        return None
    # 2026-12-02 Wave6：官方原文是「己阵使用…精灵」，与英雄技开战条件同一口径
    # （上阵主精灵 + 契约/召唤，排除神使/克隆/异灵/天觉）；此前只数 relation is None 的主精灵。
    members = [unit for unit in units
               if unit.get("team") == team and counted_relation(unit.get("relation"))]
    matched = sum(1 for unit in members if str(unit.get("element")) in WEAVER_HERO_ELEMENTS)
    if matched < WEAVER_HERO_REQUIRED:
        return {"active": False,
                "reason": "神草、神无极精灵 %d 位，少于 %d 位" % (matched, WEAVER_HERO_REQUIRED),
                "counts": {"members": matched}}
    text = "己阵使用神草、神无极精灵大于等于4位时触发：己阵获得3次[生灵赐福]"
    for index, unit in enumerate(members):
        plugins = []
        if index == 0:
            plugins.append({
                "id": "英雄技:306643:生灵赐福池", "name": "女娲英雄技", "status": "待验证",
                "source": {"kind": "英雄技", "skill_id": WEAVER_HERO_SKILL, "text": text},
                "note": "开战给己阵发放 %d 次[生灵赐福]（阵营资源池，全阵共享）；只有第一位上阵单位发放一次"
                        % WEAVER_CHARGES,
                "triggers": [{"when": "开战", "target": "自身", "do": [
                    {"effect": "改阵营资源", "resource": WEAVER_POOL, "value": WEAVER_CHARGES,
                     "side": "己阵"}]}]})
        plugins.append({
            "id": "英雄技:306643:生灵赐福消耗", "name": "女娲英雄技", "status": "待验证",
            "source": {"kind": "英雄技", "skill_id": WEAVER_HERO_SKILL, "text": text},
            "note": "己阵任一精灵攻击前，若本次攻击目标在完整回合内受到攻击次数大于等于2次，"
                    "消耗 1 次[生灵赐福]（阵营资源）令攻击者获得[固伤提升·%d]（持续1次攻击）；待验证"
                    % WEAVER_FIXED_DAMAGE,
            "triggers": [{"when": "攻击前",
                          "if": {"actor.is_owner": True,
                                 "team.resource_gte": {"name": WEAVER_POOL, "value": 1},
                                 "target.attacked_round_gte": 2},
                          "target": "自身", "do": [
                              {"effect": "改阵营资源", "resource": WEAVER_POOL, "value": -1,
                               "side": "己阵"},
                              {"effect": "加状态", "name": "固伤提升", "tags": ["灵初", "正面"],
                               "params": {"value": WEAVER_FIXED_DAMAGE},
                               "duration": {"unit": "出手", "left": 1}},
                              {"effect": "加状态", "name": WEAVER_POOL, "tags": ["灵初", "正面"],
                               "charges": 1, "duration": {"unit": "受击", "left": 1}}]}]})
        for plugin in plugins:
            item = {"id": plugin["id"], "plugin": plugin}
            if not any((existing.get("id") if isinstance(existing, dict) else existing) == plugin["id"]
                       for existing in unit.setdefault("plugins", [])):
                unit["plugins"].append(item)
    return {"active": True, "reason": "", "counts": {"members": matched}}


# 灵初诺亚英雄技 307266「光辉圣仪」：「己阵使用灵初奇迹团队精灵大于等于5位时触发：进入战斗时，己阵所有灵初奇迹团队精灵
# 永久变为神无极属性，并获得220点[强化之力]」（规格第三节）。上阵人数按本体计，契约精灵也算（规格「含契约」）。
NOAH_HERO_SKILL = 307266
NOAH_HERO_REQUIRED = 5
NOAH_HERO_ELEMENT = "27"               # 神无极（官方属性编号，见 CLAUDE.md）
NOAH_HERO_POWER = 220


def _add_noah_hero_skill(skill_id, units, team=0):
    """阵型选择诺亚英雄技 307266、且己阵上阵的灵初奇迹团队精灵（含契约，按本体）≥ 5 位时：
    每位团队成员开战时永久变为神无极，并获得 220 点[强化之力]（实现为「增加强化之力上限」：面板上限与当前值同时 +220，
    引擎每个大回合按面板恢复强化之力，所以这笔加成整场有效，待验证）。
    第 3 批起阵营由调用方传入，敌方同样生效。
    """
    if skill_id != NOAH_HERO_SKILL:
        return None
    base_of = lambda unit: unit.get("base_race_id", unit.get("race_id"))
    members = [unit for unit in units if unit.get("team") == team and base_of(unit) in MIRACLE_TEAM_RACES]
    if len(members) < NOAH_HERO_REQUIRED:
        return {"active": False,
                "reason": "灵初奇迹团队精灵 %d 位，少于 %d 位" % (len(members), NOAH_HERO_REQUIRED),
                "counts": {"members": len(members)}}
    text = "己阵使用灵初奇迹团队精灵大于等于5位时触发：进入战斗时，己阵所有灵初奇迹团队精灵永久变为神无极属性，并获得220点[强化之力]"
    for unit in members:
        plugin_id = "英雄技:307266:奇迹团队"
        plugin = {"id": plugin_id, "name": "诺亚英雄技", "status": "待验证",
                  "source": {"kind": "英雄技", "skill_id": NOAH_HERO_SKILL, "text": text},
                  "note": "开战把己阵灵初奇迹团队精灵永久变为神无极，并获得 %d 点强化之力（待验证）" % NOAH_HERO_POWER,
                  "triggers": [{"when": "开战", "target": "自身", "do": [
                      {"effect": "改属性", "element": NOAH_HERO_ELEMENT},
                      {"effect": "增加强化之力上限", "value": NOAH_HERO_POWER}]}]}
        if not any((existing.get("id") if isinstance(existing, dict) else existing) == plugin_id
                   for existing in unit.setdefault("plugins", [])):
            unit["plugins"].append({"id": plugin_id, "plugin": plugin})
    return {"active": True, "reason": "", "counts": {"members": len(members)}}


def _apply_hero_plugin(plugin, units, team, src, warnings):
    """把 `plugins/hero/` 的插件挂到英雄技授予者身上，返回 sources.hero_skill 摘要（H1-3/H1-4）。"""
    hero = plugin["hero"]
    skill_id = hero["skill_id"]
    name = heroes.hero_skill_name(src, skill_id) if src is not None else plugin["name"]
    text = (heroes.hero_skill_text(src, skill_id) if src is not None else None) or hero["text"]
    info = {"skill_id": skill_id, "name": name, "text": text, "plugin": plugin["id"]}
    # 插件 note 里的口径与「未建模 / 推定」清单原样带进 sources.hero_skill，评审与账本按它核对
    if plugin.get("note"):
        info["note"] = plugin["note"]
    if text != hero["text"]:
        warnings.append("英雄技 %d「%s」的当前原文与插件登记不一致，效果按插件实现（差异需重核）"
                        % (skill_id, name))
    result = heroes.evaluate_requires(hero["requires"], units, team)
    info.update({"active": result["active"], "counts": result["counts"]})
    if not result["active"]:
        info["reason"] = result["reason"]
        return info
    granters = heroes.find_hero_granters(src, units, team, skill_id)
    if not granters:
        info["active"] = False
        info["reason"] = "本阵营没有授予英雄技 %d 的主精灵或独立契约/召唤精灵" % skill_id
        return info
    granter = granters[0]
    if len(granters) > 1:
        warnings.append("英雄技 %d 有 %d 位授予者（%s），取格子编号最小的 %s"
                        % (skill_id, len(granters),
                           "、".join(str(unit.get("uid")) for unit in granters), granter.get("uid")))
    # 标记授予者：选择器「英雄技授予者」与条件 owner.is_hero_granter 读这个字段
    granter["hero_granter_skill"] = skill_id
    item = {"id": plugin["id"], "plugin": plugin}
    if not any((existing.get("id") if isinstance(existing, dict) else existing) == plugin["id"]
               for existing in granter.setdefault("plugins", [])):
        granter["plugins"].append(item)
    info["granter"] = granter.get("uid")
    notes = heroes.start_check_notes(plugin, granter, units)
    if notes:
        info["skipped"] = notes
    return info


def _unmodeled_hero_skill(skill_id, src):
    """没有插件、也没有专用函数时，原文含「技能效果」段就登记未建模（H1-2.3）。"""
    if src is None:
        return None
    text = heroes.hero_skill_text(src, skill_id)
    if not text:
        return None
    return {"kind": "英雄技技能效果", "skill_id": skill_id,
            "name": heroes.hero_skill_name(src, skill_id), "text": text,
            "reason": heroes.UNMODELED_HERO_SKILLS.get(skill_id, "未建模")}


def _add_hero_skill_effects(skill_id, units, team=None, src=None, warnings=None):
    """英雄技「技能效果」的通用入口（第 3 批 H1）：插件登记 → 三个专用函数 → 未建模清单。

    `team` 是该英雄技所属阵营（缺省 0，兼容旧调用）；`src` 是官方资源（读技能原文用）；`warnings` 收集中文警告。
    返回摘要（供调用方写进 `sources.hero_skill`）；`unmodeled` 子项需要调用方并入 `sources.unmodeled`。
    """
    warnings = warnings if warnings is not None else []
    sid = _first_int(skill_id)
    if not sid or sid <= 0:
        return None
    team = 0 if team is None else team
    plugin = heroes.HERO_PLUGINS.get(sid)
    if plugin is not None:
        return _apply_hero_plugin(plugin, units, team, src, warnings)
    for func in (_add_dora_dream_hero_skill, _add_weaver_hero_skill, _add_noah_hero_skill):
        info = func(sid, units, team)
        if info is not None:
            info.setdefault("skill_id", sid)
            info.setdefault("name", heroes.hero_skill_name(src, sid) if src is not None else str(sid))
            info.setdefault("text", heroes.hero_skill_text(src, sid) if src is not None else None)
            return info
    name = heroes.hero_skill_name(src, sid) if src is not None else str(sid)
    item = ((src.get("skills") or {}).get(str(sid))) if src is not None else None
    if not (isinstance(item, dict) and item.get("desc")):
        # 原文拿不到：不能猜有没有技能效果段，只写 warning 口径的摘要
        return {"skill_id": sid, "name": name, "active": False,
                "reason": "技能原文不可用，无法判断是否有技能效果"}
    if heroes.hero_effect_text(item["desc"]) is None:
        # 只有「属性效果」段：属性效果已由 initial.hero_bonus 计入，不算未建模（H1-2.3）
        return {"skill_id": sid, "name": name, "active": False,
                "reason": "原文没有技能效果段（只有属性效果）"}
    row = _unmodeled_hero_skill(sid, src)
    if row is None:
        return {"skill_id": sid, "name": name, "active": False,
                "reason": "技能原文不可用，无法判断是否有技能效果"}
    return {"skill_id": sid, "name": row["name"], "active": False,
            "reason": "技能效果未建模", "unmodeled": row}


def _record_hero_skill(info, hero_sources, unmodeled, team):
    """`_add_hero_skill_effects` 的返回值 → `sources.hero_skill[str(team)]`，未建模项并入 `sources.unmodeled`。"""
    if not info:
        return
    hero_sources[str(team)] = {key: value for key, value in info.items() if key != "unmodeled"}
    row = info.get("unmodeled")
    if row:
        unmodeled["hero_skill:%d" % row["skill_id"]] = row


def _scene(scene):
    sc = copy.deepcopy(DEFAULT_SCENE)
    sc.update(scene or {})
    return sc


def _infer_active_psychics(units, scene, warnings):
    """阵型代码缺少生效通灵技时，仅在该阵营恰好有一位通灵师时推定。"""
    active = scene.setdefault("active_psychic", {"0": None, "1": None})
    for team in (0, 1):
        key = str(team)
        if active.get(key) is not None:
            continue
        psychics = [unit.get("psychic") for unit in units
                    if unit.get("team") == team and isinstance(unit.get("psychic"), dict)]
        if len(psychics) == 1:
            skill_id = _first_int(psychics[0].get("skill_id"))
            if skill_id is not None:
                active[key] = skill_id
                warnings.append("阵营%d没有阵型代码，生效通灵技按唯一通灵师推定为 %d" % (team, skill_id))
        elif len(psychics) > 1:
            warnings.append("阵营%d有多位通灵师且没有阵型代码，生效通灵技未知" % team)


def identity_summary(units, warnings):
    """身份标记的汇总观察（规格 B1）：只记录与诊断，不据此编造 owner/source。

    客户端标记的真实含义按 2026-10-10 验收更正：`ias` 真 = 克隆体；`ias` 假而 `ibs` 真 =
    开战后登场（天觉一类）；`ics` 真 = 契约/召唤精灵；异灵没有标记位。
    `ibs` 的客户端命名不等于完整机制语义，所以这里不做「ibs 真一律天觉」的全局规则。
    """
    summary = {"clone": [], "appeared_after_start": [], "contract_or_summon": [],
               "unflagged_pairs": [], "by_team": {"0": {}, "1": {}}}
    for unit in units:
        observation = unit.get("observation") or {}
        team = str(unit.get("team"))
        bucket = summary["by_team"].setdefault(team, {})
        for key in ("ias", "ibs", "ics", "is"):
            if observation.get(key) is True:
                bucket[key] = bucket.get(key, 0) + 1
        if observation.get("ias") is True:
            summary["clone"].append(unit["uid"])
        elif observation.get("ibs") is True:
            summary["appeared_after_start"].append(unit["uid"])
        if observation.get("ics") is True:
            summary["contract_or_summon"].append(unit["uid"])
        relation = unit.get("relation") or {}
        if observation.get("ibs") is True and observation.get("ias") is not True \
                and relation.get("kind") not in ("克隆",):
            # 只记录「开战后登场」的观察；归属仍由契约/召唤配置与已有机制决定
            summary["unflagged_pairs"].append({"uid": unit["uid"], "relation": relation.get("kind")})
    ambiguous = [unit["uid"] for unit in units if unit.get("clone_source_ambiguous")]
    summary["ambiguous_clone_sources"] = ambiguous
    for uid in ambiguous:
        warnings.append("单位 %s 的克隆来源无法唯一确定，已记在 sources.identity.ambiguous_clone_sources" % uid)
    return summary


def _vigour(unit):
    return (unit.get("initial") or {}).get("vigour") or 0


SUMMON_CHANGE_TYPES = (3, 5)          # 官方 SkillNumUnitType：3=SUMMON、5=SELF_REPLICATION


def _summon_records(battle, fighters_by_team, warnings=None):
    """登场记录引用已有单位；以显式阵营和所属数值记录定位，不推断克隆契约关系。"""
    events, seen = [], set()
    def note(message):
        if warnings is not None:
            warnings.append(message)
    for frame in ((battle.get("raw") or {}).get("fr") or []):
        for record in frame.get("rl") or []:
            if not isinstance(record, dict):
                continue
            contexts = [(record.get("cti"), record.get("cci"), record.get("cn") or {})]
            for target in (record.get("trl") or []) + (record.get("prl") or []):
                if isinstance(target, dict):
                    contexts.append((target.get("tti"), target.get("tci"), target.get("tn") or {}))
            for holder_team, holder, numbers in contexts:
                for change in numbers.get("rl") or []:
                    if not isinstance(change, dict) or change.get("t") not in SUMMON_CHANGE_TYPES:
                        continue
                    ci = _first_int(change.get("ci"))
                    target_team = change.get("ti", holder_team)
                    candidates = []
                    for (team, fid), target in fighters_by_team.items():
                        if fid != str(ci) or (target_team is not None and team != target_team):
                            continue
                        owner_team = holder_team if holder_team is not None else team
                        owner = fighters_by_team.get((owner_team, str(_first_int(holder))))
                        if owner is not None:
                            candidates.append((owner, target))
                    if len(candidates) != 1:
                        note("登场事件（t=%s）引用的单位 %s 不在战报初始单位里或归属不唯一，保留记录但不创建单位"
                             % (change["t"], ci))
                        continue
                    owner, target = candidates[0]
                    key = (owner["uid"], target["uid"])
                    if key in seen:
                        continue
                    seen.add(key)
                    events.append((owner["uid"], target, {"t": change["t"], "holder": holder,
                                  "ci": ci, "ti": target_team, "timing": change.get("o")}))
    return events


# 官方图鉴里「异灵」记录的特征（7356 灵初秩序追击者 / 6856 正序执律·秩序追击者 / 7382 鹤隐异灵）：
# canSeeinBook = 0（不进图鉴的从属单位）、raceId = 本体 raceId + 1、组内归属本体（7356/7382 的
# groupRaceId 都是 7355，6856 是它自己）。神使没有这些特征（神使是玩家自己的精灵，图鉴可见）。
ALIEN_RACE_OFFSET = 1


def _hidden_race(src, race):
    """官方图鉴里是否「不进图鉴的从属单位」（`canSeeinBook` 为假）；查不到记录时返回 None。"""
    pet = _dictionary_pet(src, race)
    if pet is None:
        return None
    value = pet.get("canSeeinBook")
    if value in (None, ""):
        return None
    return str(value).strip() in ("0", "False", "false")


def _declares_alien_text(src, unit):
    """官方原文是否声明了「异灵」机制（技能子句含「异灵：」或天命含「创造异灵」）。

    `unit["skills"]` 的普攻/超杀条目已经带 `alter`（`skills.parse_skill` 拆出的「异灵：」部分），
    天命的「创造异灵」在大回合开始时由本体插件结算，这里只读原文、不据此改机制。
    """
    skills = unit.get("skills") or {}
    if any(isinstance(skills.get(kind), dict) and skills[kind].get("alter")
           for kind in ("normal", "ultimate")):
        return True
    try:
        legend_id, _rate = _legend(src, _race_number(unit.get("race_id")))
    except (KeyError, TypeError, ValueError):
        return False
    text = _skill_desc(src, legend_id) or ""
    return "创造异灵" in text


def _alien_owner_base(src, race_bases, owner):
    """本体 raceId：优先用装配时已算好的 `base_race_id`，其次官方 groupRaceId 归并，最后退回 raceId。

    `_identify_aliens` 在 `_assemble` 之前执行，此时 `base_race_id` 还没写进单位（皮肤 7381 的
    本体 7355 只在图鉴里），旧实现因此永远查不到 `SPIRIT_COMPANIONS`，把 7382 误判成神使。
    """
    base = _race_number(owner.get("base_race_id"))
    if isinstance(base, int) and base:
        return base
    race = _race_number(owner.get("race_id"))
    if not isinstance(race, int):
        return race
    if race_bases:
        return race_bases.get(race, race)
    return race


def _identify_aliens(units, warnings, src=None, race_bases=None):
    """声明了「异灵」机制的本体的异灵：同格、种族号为本体 +1、图鉴 CanSeeinBook 为假的未关联单位。

    先于同格神使推断认出，否则会被当成神使。技能与插件在 _assemble 第二遍改用本体的异灵模板。

    两种识别依据（任一成立即可，都不针对单只精灵）：
    - 精灵插件声明了 `companion: 异灵`（秩序 6855、恒规秩序龙尊 7355）；
    - 官方原文声明了「异灵」机制（技能含「异灵：」子句或天命写「创造异灵」），同时官方图鉴
      把候选单位标成 `canSeeinBook = 0` 的从属记录——这条让没有插件的新精灵也能认出，且不会把
      玩家自己的精灵（图鉴可见）误判成异灵。
    候选还必须是同阵营同格、自身尚无关联、raceId 正好是本体 +1（`ALIEN_RACE_OFFSET`）。
    """
    from .forms import form_identity
    groups = (src or {}).get("form_groups")
    for owner in units:
        base = _alien_owner_base(src, race_bases, owner)
        companion = SPIRIT_COMPANIONS.get(base) or SPIRIT_COMPANIONS.get(_race_number(owner.get("race_id")))
        declared_by_plugin = bool(companion and companion.get("kind") == "异灵")
        declared_by_text = bool(src) and _declares_alien_text(src, owner)
        if not (declared_by_plugin or declared_by_text):
            continue
        owner_race = _race_number(owner.get("race_id"))
        if not isinstance(owner_race, int):
            continue
        for u in units:
            if (u is owner or u["team"] != owner["team"] or u["slot"] != owner["slot"]
                    or u.get("relation") is not None):
                continue
            race = _race_number(u.get("race_id"))
            if not isinstance(race, int) or race != owner_race + ALIEN_RACE_OFFSET:
                continue
            hidden = _hidden_race(src, race) if src else None
            if hidden is False:
                continue                    # 图鉴可见 = 玩家自己的精灵（神使/契约），不是异灵
            if hidden is None and not declared_by_plugin:
                continue                    # 没有官方图鉴证据时只认插件声明的本体
            if hidden is None and form_identity(race, groups) is not None:
                continue                    # 官方形态组成员不是异灵（形态切换用同一株本体）
            u["relation"] = {"kind": "异灵", "owner": owner["uid"]}
            if hidden is None:
                basis = "插件声明的异灵，图鉴缺少该 raceId 记录"
            elif declared_by_plugin:
                basis = "插件声明的异灵 + 图鉴 canSeeinBook=0"
            else:
                basis = "官方原文「异灵」+ 图鉴 canSeeinBook=0"
            warnings.append("队 %d 单位 %s（%s）为 %s 的异灵（同格、raceId %d = 本体 %d + 1，%s；待验证）"
                            % (u["team"], u["fighter_id"], u.get("name"), owner["uid"],
                               race, owner_race, basis))


def _fill_summon_panels(src, units, warnings):
    """天觉召唤单位完全没有面板时的回退：按官方携带配置的比例复制主人面板。

    官方说明「唤梦之湮，召唤终湮灵出战，终湮灵拥有自身100%全属性和血量」里的**「自身」是召唤兽自己**
    （证据见 `carry.carry_inherit`：被召唤的 7573 = 2 ×（它自己的面板 + 5 万），换成主人面板对不上；
    11-25-13-22 的两个天觉反推 panel_hp 4,685,897 / 4,182,450，同样远离主人面板 3,700,128 / 2,913,044），
    所以召唤兽**自己的**养成记录（背包 `cppl`、对手阵容记录、养成模板）永远优先；只有在它一份面板都
    拿不到、而主人有面板时才走这里，并在诊断里标明这是「缺失回退、待验证」，不冒充官方继承口径。

    返回 `{uid: {"owner", "stats_rate", "hp_rate", "source"}}`，写进 `sources.summon_panels`。
    """
    units_by_uid = {unit["uid"]: unit for unit in units}
    out = {}
    for unit in units:
        relation = unit.get("relation") or {}
        if relation.get("kind") != "天觉契约" or unit.get("panel") is not None:
            continue
        owner = units_by_uid.get(relation.get("owner"))
        if owner is None or owner.get("panel") is None:
            continue
        inherit = carry_inherit(src, owner.get("race_id"), unit.get("race_id"))
        if inherit is None:
            continue
        unit["panel"] = inherited_panel(owner["panel"], inherit)
        unit["carry_inherit"] = inherit
        unit["panel_source"] = "主人面板按官方携带配置比例继承（召唤兽自己没有养成记录时的回退）"
        warnings.append("队 %d 单位 %s（%s）没有自己的养成记录，按官方携带配置「拥有自身%d%%全属性和血量」"
                        "复制主人 %s 的面板；官方「自身」指召唤兽自己，这里只是缺失回退（待验证）"
                        % (unit["team"], unit["uid"], unit.get("name") or "",
                           int(round(inherit.get("stats_rate", 1.0) * 100)), owner["uid"]))
        out[unit["uid"]] = {"owner": owner["uid"], "stats_rate": inherit.get("stats_rate"),
                            "hp_rate": inherit.get("hp_rate"), "source": inherit.get("source"),
                            "basis": "官方携带配置继承比例（召唤兽缺面板时的回退，待验证）"}
    return out


def _clone_flag(unit, key):
    """单位观察元数据里的身份标记；没有观察元数据时返回 None 表示缺失。"""
    observation = unit.get("observation")
    if not isinstance(observation, dict) or key not in observation:
        return None
    return observation.get(key)


def _identify_clones(units, warnings, linked_units):
    """克隆体（规格第二节 A1 / 2026-10-10 客户端调研第三节）：与己阵某位精灵同名、种族号不同的未关联单位，
    克隆的是同横排最前的敌方同种族精灵。

    持有者由精灵插件声明的伴生种类（SPIRIT_COMPANIONS）判断；克隆体的面板取持有者的（生命、双攻、双防、破击率等），
    虚拟契约按声明的映射（克隆极 → 元素极 7396）。

    身份标记口径（客户端读 `cts[].ias`）：
    - 显式 `ias=True`：视为克隆身份候选，即使名称变化也不能漏识别（名称/种族兜底同时成立时优先记为标记识别）；
    - 显式 `ias=False`：不触发名称／raceId 兜底；
    - `ias` 缺失：沿用旧启发式，来源记为「旧数据推断」。
    多个候选来源无法唯一确定时给出可追溯警告，并记在 `clone_source_ambiguous`；已有 relation 不覆盖。
    """
    for owner in units:
        companion = SPIRIT_COMPANIONS.get(_race_number(owner.get("base_race_id", owner.get("race_id"))))
        if not companion or companion.get("kind") != "克隆":
            continue
        for clone in units:
            if (clone is owner or clone["team"] != owner["team"] or clone.get("relation") is not None):
                continue
            name_matches = clone.get("name") == owner.get("name")
            race_differs = _race_number(clone.get("race_id")) != _race_number(owner.get("race_id"))
            flagged = _clone_flag(clone, "ias")
            if flagged is True:
                identity_source = "客户端 ias=true"
            elif flagged is False:
                # 显式 false：明确不是克隆，不再用名称／raceId 兜底（规格 B1）
                if name_matches and race_differs:
                    warnings.append("队 %d 单位 %s（%s）与 %s 同名但 ias=false，不按克隆处理"
                                    % (clone["team"], clone["fighter_id"], clone.get("name"), owner["uid"]))
                continue
            elif name_matches and race_differs:
                identity_source = "旧数据推断（战报没有 ias 字段）"
            else:
                continue
            possible_owners = [u for u in units if u is not clone and u["team"] == clone["team"]
                               and (SPIRIT_COMPANIONS.get(_race_number(u.get("base_race_id", u.get("race_id")))) or {}).get("kind") == "克隆"
                               and (_clone_flag(clone, "ias") is True or
                                    (u.get("name") == clone.get("name") and _race_number(u.get("race_id")) != _race_number(clone.get("race_id"))))]
            if len(possible_owners) != 1:
                clone["clone_source_ambiguous"] = True
                clone.setdefault("observation", {})["unresolved_clone"] = True
                warnings.append("单位 %s 的克隆主人不唯一，候选 %s；不按遍历顺序绑定"
                                % (clone["uid"], "、".join(u["uid"] for u in possible_owners)))
                continue
            enemies = [e for e in units if e["team"] != clone["team"]
                       and _race_number(e.get("race_id")) == _race_number(clone.get("race_id"))]
            same_row = [e for e in enemies if e["slot"] % 3 == owner["slot"] % 3] or enemies
            front = min((e["slot"] // 3 for e in same_row), default=None)
            nearest = [e for e in same_row if e["slot"] // 3 == front] if front is not None else []
            if len(nearest) > 1:
                clone["clone_source_ambiguous"] = True
                clone.setdefault("observation", {})["unresolved_clone"] = True
                warnings.append("单位 %s 的克隆来源不唯一，候选 %s；不绑定任意来源"
                                % (clone["uid"], "、".join(e["uid"] for e in nearest)))
                continue
            source = nearest[0] if nearest else None
            relation = {"kind": "克隆", "owner": owner["uid"]}
            clone["clone_source_ambiguous"] = len(nearest) > 1
            if source is not None:
                relation["source"] = source["uid"]
            clone["relation"] = relation
            # 克隆体只复制普攻、超杀、天命：本体专属字段（超级英雄生命、天觉召唤、龙形态技能、书灵、
            # 通灵技）在 from-report 路径同样要去掉，否则克隆 7580 会自己进入龙形态（E 系列第 2 轮
            # e11-b 0:3386：气势 120、灵盾基数取错）。
            drop_clone_own_fields(clone)
            observation = clone.setdefault("observation", {})
            observation["clone_identity_source"] = identity_source
            if owner.get("panel") is not None:
                clone["panel"] = copy.deepcopy(owner["panel"])
            if source is not None:
                # 攻击类型跟随被克隆者，数值取持有者面板里对应的那项攻击（精灵试用 trial-35：克隆物理的阿特拉斯时
                # 用以撒超物攻打对方物防，4 种情况逐点相等；克隆魔法的盖西瑞时用以撒超魔攻）
                kind = clone_attack_kind(source)
                if kind is not None:
                    clone["attack_kind"] = kind
            virtual = {str(k): int(v) for k, v in (companion.get("virtual_contract") or {}).items()}
            if source is not None and str(_race_number(source.get("race_id"))) in virtual:
                clone["virtual_contract"] = virtual[str(_race_number(source.get("race_id")))]
            clone["tags"] = list(dict.fromkeys(list(clone.get("tags") or []) + ["克隆"]))
            linked_units.append({"uid": clone["uid"], "kind": "克隆", "record_id": None,
                                 "owner": owner["uid"],
                                 "source": source["uid"] if source is not None else None,
                                 "identity_source": identity_source,
                                 "source_ambiguous": len(nearest) > 1})
            warnings.append("队 %d 单位 %s（%s）为 %s 的克隆体（%s），克隆 %s（面板取本体，属性待验证）"
                            % (clone["team"], clone["fighter_id"], clone.get("name"), owner["uid"],
                               identity_source, source["uid"] if source is not None else "无"))

    # 2026-11-30 真机实证（stage2a 2a-2-306553-four-balanced-1，bi=44723650510）：
    # 7666/7682（至高王者·龙尊）等通过「按空位数创建伴生 kind=克隆 source=自身」产生的自身分身，
    # 不在 SPIRIT_COMPANIONS 登记表里，但战报 cts[] 显式带 ias=True 且与同队唯一非 ias 同本体单位共享 base_race_id。
    # 此前漏标 relation.kind="克隆" 会导致 heroes.counted_units 把 2 个分身当成主精灵计入英雄技开战条件
    # （2a-2 实测 4 主神平衡 + 2 克隆不触发 306553，引擎此前误算 6 >= 5 触发）。
    for clone in units:
        if clone.get("relation") is not None or _clone_flag(clone, "ias") is not True:
            continue
        clone_base = _race_number(clone.get("base_race_id", clone.get("race_id")))
        if clone_base is None:
            continue
        same_base_owners = [
            u for u in units
            if u is not clone and u["team"] == clone["team"]
            and u.get("relation") is None
            and _clone_flag(u, "ias") is not True
            and _race_number(u.get("base_race_id", u.get("race_id"))) == clone_base
        ]
        if len(same_base_owners) != 1:
            continue
        owner = same_base_owners[0]
        clone["relation"] = {"kind": "克隆", "owner": owner["uid"], "source": owner["uid"]}
        drop_clone_own_fields(clone)
        observation = clone.setdefault("observation", {})
        observation["clone_identity_source"] = "客户端 ias=true（同本体分身）"
        if owner.get("panel") is not None:
            clone["panel"] = copy.deepcopy(owner["panel"])
        clone["tags"] = list(dict.fromkeys(list(clone.get("tags") or []) + ["克隆"]))
        linked_units.append({"uid": clone["uid"], "kind": "克隆", "record_id": None,
                             "owner": owner["uid"], "source": owner["uid"],
                             "identity_source": "客户端 ias=true（同本体分身）",
                             "source_ambiguous": False})
        warnings.append("队 %d 单位 %s（%s）为 %s 的同本体克隆体（客户端 ias=true），不计入英雄技/全阵速度"
                        % (clone["team"], clone["fighter_id"], clone.get("name"), owner["uid"]))



def sync_clone_panels(units):
    """克隆体的面板取本体：关系识别时先复制了一份本体面板，试用模板识别随后会按战报开战生命
    重建本体面板，这里把克隆体的面板换成最终值。

    否则灵盾/伤害基数还是识别前的旧面板（E 系列第 2 轮 R3：e11-b 0:3386 灵盾 2,515,110
    = floor(0.6 × 4,191,850)，旧面板算出 2,364,954）。"""
    units_by_uid = {unit["uid"]: unit for unit in units}
    for unit in units:
        relation = unit.get("relation") or {}
        if relation.get("kind") != "克隆":
            continue
        owner = units_by_uid.get(relation.get("owner"))
        if owner is not None and owner.get("panel") is not None:
            unit["panel"] = copy.deepcopy(owner["panel"])


def _infer_relations(units, warnings, src=None):
    """未明确关联的同格单位按初始气势推断主体，其余归为神使。

    主体取起始气势最高者（并列时取先出现者）；同格超过两个单位时同样处理，不报错。
    给了 src 时先查官方携带配置：组内一只是另一只的「神使/书灵」候选时，主人是主体（E 系列
    「e5 队列初始化」：右阵 7078 与 6862 同格且没有身份标记，7078 携同 6862，战报只有 7078
    在常规队列里；只按气势会并列取先出现者，把 7078 误判成神使）。
    """
    from .carry import carry_kind
    groups = {}
    for u in units:
        if u.get("relation") is not None or _clone_flag(u, "ias") is True or (u.get("observation") or {}).get("unresolved_clone"):
            continue
        groups.setdefault((u["team"], u["slot"]), []).append(u)
    for (team, slot), group in sorted(groups.items()):
        if len(group) < 2:
            continue
        main, carried_by_official = None, False
        if src is not None:
            for owner in sorted(group, key=lambda unit: (unit.get("slot", 0), unit.get("uid", ""))):
                if any(carry_kind(src, owner.get("race_id"), other.get("race_id")) in ("神使", "书灵")
                       for other in group if other is not owner):
                    main, carried_by_official = owner, True
                    break
        if main is None:
            main = group[0]
            for u in group[1:]:
                if _vigour(u) > _vigour(main):
                    main = u
        for u in group:
            if u is main or u.get("relation") is not None:
                continue
            u["relation"] = {"kind": "神使", "owner": main["uid"]}
            warnings.append("队 %d 的 %d 号格有多个单位，战报不含关联信息，按%s推断 %s 为 %s 的神使（待验证）"
                            % (team, slot, "官方携带配置" if carried_by_official else "同格起始气势",
                               u["uid"], main["uid"]))


# ---------------------------------------------------------------- 试用养成模板逐只识别（E 系列 A，2026-10-21）


def _trial_companion(unit):
    """试用模板识别不参与的单位：白板、克隆体、异灵（没有自己的养成模板）。

    **天觉契约自 2026-11-06 起参与**（第九轮 t21 判读 `2026-11-05-7580缺口-判读.md` §8：旧假设「天觉没有
    养成模板」被推翻——实战 7573 是模板 3，超物防 481,788 / 超物攻 982,685），见 `_summon_detected`。
    """
    relation_kind = (unit.get("relation") or {}).get("kind")
    if relation_kind in ("克隆", "异灵") or "克隆" in (unit.get("tags") or ()):
        return True
    if _clone_flag(unit, "ias") is True:
        return True
    from .engine import WHITEBOARD_RACES
    return _race_number(unit.get("race_id")) in WHITEBOARD_RACES


def _trial_super_hp(src, units):
    """超级英雄（7580 系）给本方的生命定值；克隆体不继承超级英雄效果（E11），按克隆关系排除。"""
    from .carry_runtime import hero_hp_value
    out = {0: 0, 1: 0}
    for unit in units:
        if (unit.get("relation") or {}).get("kind") == "克隆" or _clone_flag(unit, "ias") is True:
            continue
        race = unit.get("race_id")
        try:
            base = int(template_key(race, src.get("dictionary") or {}))
        except (TypeError, ValueError):
            continue
        if base != 7580:
            continue
        meta = (src.get("almighty") or {}).get(race) or unit.get("almighty")
        amount = hero_hp_value(meta)
        if amount:
            out[unit["team"]] = amount
    return out


def _trial_legend_rates(src, units, race_bases):
    """每个单位的开战天命生命上限比例；7573 的「己阵使用灵初路因加德则 +100%」按同阵判断。

    与 `lineup.fill_initial` 的 7573 特例同一口径（这里只是提前算出来供模板识别用）。
    **天觉契约除外**：它的「生命与生命上限提升100%」在实测里是最后一步的翻倍（10,640,896 =
    2 × (floor(4,216,359 × 1.25) + 50,000)，第九轮 t21 §8），由 `detect_trial_templates` 的 ×2 口径处理；
    在这里再加一次会重复加倍（且先后顺序也会让取整对不上）。
    """
    rates = {}
    for unit in units:
        try:
            rates[unit["uid"]] = _legend(src, unit.get("race_id"))[1]
        except (KeyError, TypeError, ValueError):
            rates[unit["uid"]] = 0.0
    for unit in units:
        race = _race_number(unit.get("race_id"))
        base = race_bases.get(race, race)
        if base != 7573:
            continue
        if (unit.get("relation") or {}).get("kind") == "天觉契约":
            continue                          # 天觉的生命翻倍由 detect_trial_templates 的 ×2 处理
        if not any(other is not unit and race_bases.get(_race_number(other.get("race_id")),
                                                        _race_number(other.get("race_id"))) in (7573, 7580)
                   for other in units):
            continue
        text = _skill_desc(src, _legend(src, 7573)[0]) or ""
        if "若己阵使用了灵初路因加德" not in text:
            continue
        match = re.search(r"生命值?[和与]生命值?上限提升(\d+)%", text)
        if match:
            rates[unit["uid"]] = rates.get(unit["uid"], 0.0) + int(match.group(1)) / 100.0
    # 极 7532「携带五王/龙脉五王作为契约精灵时获得契约精灵的神运技效果」会把契约天命的
    # 「拥有…生命值与生命上限提升」也继承过来（e10-a：7532 契约 6790 有 +200%，开战 15,173,696 =
    # 模板 3 面板 4,046,319 ×3 ×1.25），模板识别要按继承后的天命比例算。
    units_by_uid = {unit["uid"]: unit for unit in units}
    for unit in units:
        base = race_bases.get(_race_number(unit.get("race_id")), _race_number(unit.get("race_id")))
        inherited = INHERIT_CONTRACT.get(base)
        if not inherited:
            continue
        for contract in units:
            relation = contract.get("relation") or {}
            if relation.get("owner") != unit["uid"] or relation.get("kind") not in ("契约", "召唤"):
                continue
            contract_base = race_bases.get(_race_number(contract.get("race_id")),
                                           _race_number(contract.get("race_id")))
            if contract_base not in inherited:
                continue
            rates[unit["uid"]] = rates.get(unit["uid"], 0.0) + _legend(src, contract.get("race_id"))[1]
    return rates


def _trial_book_rates(src, units):
    """书灵生命上限倍率：按 fill_initial 口径，取本单位神使携带的书灵本体对。"""
    from .initial import companion_hp_rate
    dictionary = src.get("dictionary") or {}
    rates = {}
    for unit in units:
        for other in units:
            relation = other.get("relation") or {}
            if relation.get("kind") != "神使" or relation.get("owner") != unit["uid"]:
                continue
            try:
                rates[unit["uid"]] = companion_hp_rate(
                    int(template_key(unit.get("race_id"), dictionary)),
                    int(template_key(other.get("race_id"), dictionary)))
            except (TypeError, ValueError):
                rates[unit["uid"]] = 0.0
    return rates


def _summon_halved_hp(max_hp):
    """天觉契约的战报开战生命上限 → 折半后交给与其它单位相同的模板反解。

    天觉的「生命与生命上限提升100%」实测是**最后一步**的翻倍：7573 的
    10,640,896 = 2 × (floor(4,216,359 × 1.25) + 50,000)（第九轮 t21 判读 §8，`initial.max_hp` 来自战报）。
    把战报上限折半就回到普通单位的公式口径（模板开战生命 ×1 = floor(面板生命×1.25) + 超级英雄定值）。
    奇数理论上不该出现，折半后用浮点交给 `detect_trial_template`（逐位比不中时按「都不符」处理）。
    """
    try:
        value = int(max_hp)
    except (TypeError, ValueError):
        return max_hp
    return value // 2 if value % 2 == 0 else value / 2.0


def _summon_warning(unit, candidates):
    """天觉契约反解不出模板时的告警：候选值已按 ×2 折算，报告里写清口径。"""
    return ("试用天觉契约单位 %s（%s）开战生命 %s 反解不出养成模板（模板5→%s，模板3→%s，模板2→%s，"
            "候选值已按天觉「生命与生命上限提升100%%」×2 折算），同场主人模板也未知，面板按模板 5，"
            "灵盾与伤害可能失真"
            % (unit.get("fighter_id"), unit.get("name") or "",
               (unit.get("initial") or {}).get("max_hp"), candidates.get("5"),
               candidates.get("3"), candidates.get("2")))


def detect_trial_templates(src, battle, units, progressions, trial_units, warnings, unit_templates=None):
    """试用模式按战报开战生命逐只识别养成模板，并重建面板与养成编码（E 系列 A，2026-10-21）。

    识别口径见 `sources.detect_trial_template`。白板、克隆体、异灵不参与（它们没有自己的养成模板）；
    **天觉契约参与**（2026-11-06，第九轮 t21 判读 §8：旧假设「天觉没有养成模板」被推翻——实战 7573
    是模板 3，超物防 481,788 / 超物攻 982,685，旧实现让它落到模板 5 兜底）。
    天觉按关系种类（`relation.kind == 天觉契约`）逐只认出来，识别顺序：
      1. 自身战报开战生命反解：把上限折半（天觉的生命是最后一步 ×2，见 `_summon_halved_hp`）、
         天命比例置 0，再走与其它单位完全相同的 `detect_trial_template`；
      2. 反解不出时退回**同场主人**的模板号（契约关系兜底；只跟模板号，不跟主人的 drop_stargod——
         主人手动卸下的星神只属于主人，f21-e13 的 7580 卸了 70:8 而 7573 是全套）；
      3. 都没有时仍用模板 5（与旧行为一致）。
    识别结果写回 `progressions`（装配插件按最终模板）与 `trial_units`，返回
    `{uid: {"template", "basis", "candidates"}}`；`unit_templates` 是命令行 `--unit-template`
    强制指定的 {uid: 模板号}，优先于自动识别。
    """
    from .sources import detect_trial_template, trial_template_panel
    heroes = {team: hero_entry(src, sid) for team, sid in team_heroes(battle).items()}
    super_hp = _trial_super_hp(src, units)
    race_bases = _report_race_bases(src)
    legend_rates = _trial_legend_rates(src, units, race_bases)
    book_rates = _trial_book_rates(src, units)
    forced = unit_templates or {}
    detected_all = {}

    def context_for(unit, legend_rate):
        hero = heroes.get(unit["team"]) or {}
        return {"legend_rate": legend_rate,
                "hero_hp": int(hero.get("hp") or 0),
                "hero_stats": int(hero.get("stats") or 0),
                "super_hp": super_hp.get(unit["team"], 0),
                "book_rate": book_rates.get(unit["uid"], 0.0),
                "reported_hp": (unit.get("initial") or {}).get("hp")}

    def template_known(uid):
        """该单位是否真的反解出了模板（「都不符」是兜底，不能当关系判据）。"""
        detected = detected_all.get(uid) or {}
        return bool(detected) and not str(detected.get("basis") or "").startswith("都不符")

    def apply(unit, detected, summon=False):
        """把识别结果写回面板、养成编码与 trial_units；命令行指定优先。"""
        forced_template = forced.get(unit["uid"])
        if forced_template is not None:
            detected = {"template": forced_template, "basis": "命令行指定",
                        "candidates": detected.get("candidates") or {}}
        template_id = detected["template"]
        drop_stargod = detected.get("drop_stargod")
        if template_id != 5 or drop_stargod:
            template_info = trial_template_panel(src, unit.get("race_id"), template_id,
                                                 drop_stargod=drop_stargod)
            if template_info.get("panel") is not None:
                unit["panel"] = _panel_keys(template_info["panel"])
                progressions[unit["uid"]] = template_info.get("codes") or {}
                trial_units[unit["uid"]] = template_info.get("template_key") or trial_units.get(unit["uid"])
                warnings.extend("试用单位 %s：%s" % (unit.get("fighter_id"), warning)
                                for warning in template_info.get("warnings") or [])
        if str(detected["basis"]).startswith("都不符"):
            if summon:
                warnings.append(_summon_warning(unit, detected.get("candidates") or {}))
            else:
                candidates = detected.get("candidates") or {}
                warnings.append(
                    "试用单位 %s（%s）开战生命 %s 与已实现模板都不符（模板5→%s，模板3→%s，模板2→%s），"
                    "面板按模板 5，灵盾与伤害可能失真"
                    % (unit.get("fighter_id"), unit.get("name") or "",
                       (unit.get("initial") or {}).get("max_hp"), candidates.get("5"),
                       candidates.get("3"), candidates.get("2")))
        detected_all[unit["uid"]] = detected
        return detected

    for unit in units:
        if (unit.get("initial") or {}).get("max_hp") is None:
            continue
        if _trial_companion(unit):
            continue
        if (unit.get("relation") or {}).get("kind") == "天觉契约":
            continue                                    # 天觉走下面 ×2 口径的那一遍，不按普通公式反解
        try:
            base_template = trial_template_panel(src, unit.get("race_id"), 5)
        except (KeyError, PanelError, TypeError, ValueError):
            continue
        if base_template.get("panel") is None:
            continue                                    # 无模板 5 的单位沿用既有「没有养成模板 5」告警
        try:
            detected = detect_trial_template(src, unit.get("race_id"),
                                             (unit.get("initial") or {}).get("max_hp"),
                                             context_for(unit, legend_rates.get(unit["uid"], 0.0)))
        except (KeyError, PanelError, TypeError, ValueError) as exc:
            warnings.append("试用单位 %s（%s）养成模板识别失败，面板按模板 5：%s"
                            % (unit.get("fighter_id"), unit.get("name") or "", exc))
            continue
        apply(unit, detected)
    # 天觉契约（7573 等）：自身开战生命反解（×2 口径）→ 同场主人模板兜底 → 模板 5
    for unit in units:
        if (unit.get("relation") or {}).get("kind") != "天觉契约":
            continue
        if (unit.get("initial") or {}).get("max_hp") is None:
            continue
        try:
            base_template = trial_template_panel(src, unit.get("race_id"), 5)
        except (KeyError, PanelError, TypeError, ValueError):
            continue
        if base_template.get("panel") is None:
            continue
        try:
            detected = detect_trial_template(src, unit.get("race_id"),
                                             _summon_halved_hp((unit.get("initial") or {}).get("max_hp")),
                                             context_for(unit, 0.0))
        except (KeyError, PanelError, TypeError, ValueError) as exc:
            warnings.append("试用天觉契约单位 %s（%s）养成模板识别失败，面板按模板 5：%s"
                            % (unit.get("fighter_id"), unit.get("name") or "", exc))
            continue
        # 反解出来的候选值是折半口径，报告与告警统一换成 ×2 后的开战生命
        candidates = {key: (value * 2 if isinstance(value, int) and not isinstance(value, bool) else value)
                      for key, value in (detected.get("candidates") or {}).items()}
        detected = dict(detected, candidates=candidates)
        owner_uid = (unit.get("relation") or {}).get("owner")
        if str(detected.get("basis") or "").startswith("都不符"):
            if template_known(owner_uid):
                detected = {"template": detected_all[owner_uid]["template"],
                            "basis": "随同场主人养成模板（天觉契约）",
                            "candidates": candidates, "owner": owner_uid, "summon": True}
        else:
            detected = dict(detected, basis=detected["basis"] + "（天觉契约 ×2）", summon=True)
        apply(unit, detected, summon=True)
    return detected_all


def dragon_revive_base_hp(battle, units):
    """从战报 R2/R3 的龙化复活记录里取「基础生命值上限」（B10）。

    官方原文（7588/7580 通灵技）：「第2、3个大回合开始时…恢复自身100%基础生命值上限的生命值，
    …并令自身的天觉契约精灵恢复其100%基础生命值上限的生命值」。死亡后这条结算表现为
    「原地复活、生命等于基础生命值上限」，四组真实战报逐位吻合：

    - 7588 `1:2288`：开战 3,013,044 → R2 复活 2,913,044（= 面板生命）；
    - 7574 `1:2332`：开战 10,556,126 → R2 复活 4,132,451（= 面板生命）；
    - 7580 `0:3384`：开战 3,203,519 → R2 复活 3,153,519（= 面板生命）；
    - 7573 `1:10002`：开战 8,029,272 → R2 复活 3,964,636（= 面板生命）。

    所以把战报里的复活读数直接当 `base_hp`（`known_base_hp` 的面板优先，其次才是它），
    独立模拟的龙化复活血量才正确；战报没有这条读数时什么都不写（不猜）。只认
    「前一读数 = 0、本读数 > 0、且所在大回合是 2 或 3」的形态，避免把普通回血/复生误当基础生命。
    返回 `{uid: {"hp", "record", "round"}}`。
    """
    dragon_units = set()
    for unit in units:
        almighty = unit.get("almighty") or {}
        relation = unit.get("relation") or {}
        if almighty.get("psychic") or relation.get("kind") == "天觉契约":
            dragon_units.add(unit.get("uid"))
    series = {}
    for action in battle.get("actions") or []:
        record = action.get("index")
        rnd = action.get("reported_round_number")
        for target in action.get("targets") or []:
            if target.get("kind") != "fighter":
                continue
            uid = uid_of(target.get("team_id"), target.get("fighter_id"))
            hp = target.get("reported_hp")
            if uid not in dragon_units or hp is None:
                continue
            series.setdefault(uid, []).append((record if record is not None else 0, rnd, hp))
    out = {}
    for uid, rows in series.items():
        prev_zero = False
        for record, rnd, hp in rows:
            if hp == 0:
                prev_zero = True
                continue
            if prev_zero and isinstance(rnd, int) and rnd in (2, 3):
                out[uid] = {"hp": hp, "record": record, "round": rnd}
                break
            prev_zero = False
    return out

def from_report(src, battle, raws, swaps=(), formation_id=None, enemy_panel_overrides=None, scene=None,
                entry_ids=(), handler_races=(), plugins=None, own_element_skills=(), opponent=None, trial=False,
                formation_code=None, unit_templates=None):
    """战报 → BattleInput。开战值（生命、气势、灵盾）直接取自战报；面板：我方按背包编码重算（可替换星神），
    敌方依次取布阵模板（formation_id）、对手原始记录和用户提供的面板，都没有时为 None。契约关系来自我方sppl、敌方sepi，
    其余同格多个单位按起始气势推断（见 _infer_relations）。

    我方单位在 raws 中有原始记录时，取极限战斗力（xzdl）与三类养成编码；敌方单位从布阵模板或对手原始记录取编码，
    两方都用于自动装配养成插件。敌方元能技按战报中的改后属性挂[元素活化]；战报不记录我方元能技，
    own_element_skills 可指定一个或多个技能号，为我方匹配属性的单位挂[元素活化]；formation_code 可额外提供
    阵型代码，以代码格子配对我方单位，并分流元能技与赋能技。

    敌方转换技（布阵 `transformSkill` / 对手 `tsd`）按 `$` 拆段、逐段查官方 `TransformSkillConfig` 的 `type`
    分流：类型 2 是幻元技，键是**精灵实例 id**（布阵 `pets[].id` = 战报 fighter_id），按 3.1 的规则改开战属性；
    其余段仍是元素技（属性转换 + [元素活化]）。战报初始属性已是最终属性，观察诊断只记录不再改一次。
    """
    decoded_formation = decode(formation_code) if formation_code is not None else None
    warnings = []
    trial_units = {}
    whiteboard_races = ()
    whiteboard_power_max = 0
    if trial:
        from .engine import WHITEBOARD_RACES
        from .rules.target import WHITEBOARD_POWER_MAX
        whiteboard_races = WHITEBOARD_RACES
        whiteboard_power_max = WHITEBOARD_POWER_MAX
        if (raws or swaps or opponent or formation_id not in (None, "") or enemy_panel_overrides):
            warnings.append("试用模式忽略背包/对手/布阵面板来源")
        raws = {}
        opponent = None
        formation_id = None
        enemy_panel_overrides = None
    enemies, formation_info = {}, {}
    if formation_id:
        enemies, formation_info, w = enemy_panels(src, formation_id)
        warnings += w
        if not isinstance(formation_info, dict) or "transformSkill" not in formation_info:
            formation_info = (src.get("formations") or {}).get(str(formation_id)) or {}
    elif isinstance(opponent, dict):
        opponent_cf = opponent.get("cf") if isinstance(opponent.get("cf"), dict) else {}
        if opponent_cf.get("tsd") not in (None, "", 0, "0"):
            formation_info = {"transformSkill": opponent_cf.get("tsd")}
    transform = formation_info.get("transformSkill") if isinstance(formation_info, dict) else None
    element_segments = []
    opponent_skill_id = None
    if transform not in (None, "", 0, "0"):
        for segment in _parse_transform_segments(transform):
            if transform_type(src, segment["skill_id"]) == SELF_ELEMENT_SKILL:
                continue                                       # 幻元技段在下面按实例 id 处理
            element_segments.append(segment)
        first = element_segments[0] if element_segments else None
        if first is not None:
            transform_id = first["skill_id"]
            if opponent and not formation_id:
                opponent_skill_id = transform_id
            enemy_skill = ELEMENT_SKILLS.get(transform_id) if isinstance(transform_id, int) else None
            if enemy_skill is None:
                warnings.append("元能技 %s %s 未建模" % (transform_id, _element_skill_name(src, transform_id)))
            else:
                _warn_element_skill_unmodeled(transform_id, enemy_skill, warnings)
    own_skill_ids = []
    for skill_id in own_element_skills or ():
        try:
            skill_id = int(skill_id)
        except (TypeError, ValueError):
            warnings.append("元能技 %s 未建模" % skill_id)
            continue
        if skill_id not in own_skill_ids:
            own_skill_ids.append(skill_id)
    if not own_skill_ids and decoded_formation is None:
        warnings.append("我方元能技未提供（战报不记录），如有请用 --element-skill 指定")
    element_skill_sources = []
    for skill_id in own_skill_ids:
        element_skill_sources.append({"skill_id": skill_id, "slots": []})
        skill = ELEMENT_SKILLS.get(skill_id)
        if skill is None:
            warnings.append("元能技 %s 未建模" % skill_id)
        else:
            _warn_element_skill_unmodeled(skill_id, skill, warnings)
    overrides = enemy_panel_overrides or {}
    opponent = opponent if isinstance(opponent, dict) else None
    opponent_records = opponent.get("records") if opponent and isinstance(opponent.get("records"), dict) else {}
    contract_candidates = {0: [], 1: []}
    for record in raws.values() if isinstance(raws, dict) else ():
        if isinstance(record, dict) and isinstance(record.get("cppl"), dict):
            contract_candidates[0].append({"record": record["cppl"], "owner": record.get("id"), "used": False})
    matched_opponent_record_ids = set()
    for fighter in battle.get("fighters") or []:
        if fighter.get("team_id") == 1:
            record = _opponent_record(opponent_records, fighter.get("fighter_id"))
            if record is not None:
                matched_opponent_record_ids.add(id(record))
    for record in opponent_records.values():
        if not isinstance(record, dict):
            continue
        if isinstance(record.get("cppl"), dict):
            contract_candidates[1].append({"record": record["cppl"], "owner": record.get("id"), "used": False})
        if id(record) not in matched_opponent_record_ids:
            contract_candidates[1].append({"record": record, "owner": None, "used": False})
    race_bases = _report_race_bases(src)
    opponent_cf = opponent.get("cf") if opponent and isinstance(opponent.get("cf"), dict) else {}
    addpi = opponent_cf.get("addpi")
    opponent_affix = addpi if type(addpi) is int and 0 <= addpi <= 9 else None
    opponent_matched, opponent_unmatched = [], []
    for fighter in battle.get("fighters") or []:
        if fighter.get("team_id") != 1:
            continue
        fid = fighter.get("fighter_id")
        try:
            normalized_fid = int(fid)
        except (TypeError, ValueError):
            normalized_fid = fid
        if normalized_fid in opponent_records:
            opponent_matched.append(normalized_fid)
        else:
            opponent_unmatched.append(normalized_fid)
    units, progressions, linked_units = [], {}, []
    # 按实例号取面板被 raceId 校验拒掉的单位（机型可读诊断，随输入写进 sources.panel_rejects）
    panel_rejects = []
    book = skill_book_from_report(src, battle, {uid_of(f["team_id"], f["fighter_id"]): f.get("race_id")
                                                for f in battle.get("fighters") or []})
    for f in battle.get("fighters") or []:
        team, fid = f["team_id"], f["fighter_id"]
        raw = f.get("raw") or {}
        record, panel, panel_reject = None, None, None
        uid = uid_of(team, fid)
        if trial:
            race = f.get("race_id")
            try:
                # 试用的「完美」养成不把万变金星变成推荐星神
                template = template_panel(src, race, 5, wildcard_converted=False)
                trial_units[uid] = template["template_key"]
                progressions[uid] = template.get("codes") or {}
                if template.get("panel") is None:
                    warnings.append("试用单位 %s（%s）没有养成模板 5" % (fid, f.get("name") or ""))
                else:
                    panel = _panel_keys(template["panel"])
                    warnings += ["试用单位 %s：%s" % (fid, warning)
                                 for warning in template.get("warnings") or []]
            except (KeyError, PanelError, TypeError, ValueError):
                trial_units[uid] = template_key(race, src.get("dictionary") or {})
                warnings.append("试用单位 %s（%s）没有养成模板 5" % (fid, f.get("name") or ""))
        elif team == 0 and fid in raws:
            candidate = apply_swaps(raws[fid], swaps)
            accepted, reason = _compatible_race(src, f.get("race_id"), _record_race(candidate), race_bases)
            if accepted:
                record = candidate
                p, w = panel_from_raw(src, record)
                warnings += ["我方 %s：%s" % (fid, x) for x in w]
                panel = _panel_keys(p)
            else:
                panel_reject = {"uid": uid, "team": team, "fighter_id": fid, "source": "背包",
                                "report_race": _race_number(f.get("race_id")),
                                "record_race": _record_race(candidate), "reason": reason}
        elif team == 1 and fid in enemies:
            enemy_info = enemies[fid]
            accepted, reason = _compatible_race(src, f.get("race_id"), enemy_info.get("race_id"), race_bases)
            if accepted:
                panel = _panel_keys(enemy_info["panel"])
            else:
                panel_reject = {"uid": uid, "team": team, "fighter_id": fid, "source": "布阵模板",
                                "report_race": _race_number(f.get("race_id")),
                                "record_race": _race_number(enemy_info.get("race_id")), "reason": reason}
        elif team == 1:
            opponent_record = _opponent_record(opponent_records, fid)
            if opponent_record is not None:
                accepted, reason = _compatible_race(src, f.get("race_id"), _record_race(opponent_record),
                                                    race_bases)
                if accepted:
                    record = opponent_record
                    p, w = panel_from_raw(src, record)
                    warnings += ["敌方 %s：%s" % (fid, x) for x in w]
                    panel = _panel_keys(p)
                else:
                    panel_reject = {"uid": uid, "team": team, "fighter_id": fid, "source": "对手阵容记录",
                                    "report_race": _race_number(f.get("race_id")),
                                    "record_race": _record_race(opponent_record), "reason": reason}
            if panel is None and str(fid) in overrides:
                panel = dict(overrides[str(fid)])
        if panel_reject is not None:
            panel_rejects.append(panel_reject)
            warnings.append("队 %d 单位 %s（%s）的战报 raceId %s 与%s的实例记录 raceId %s 不是同一只精灵，"
                            "不采用它的面板（%s）；继续按关系或模板回退"
                            % (team, uid, f.get("name") or "", panel_reject["report_race"],
                               panel_reject["source"], panel_reject["record_race"], panel_reject["reason"]))
        contract_candidate = None
        if panel is None and team in contract_candidates:
            candidates = [candidate for candidate in contract_candidates[team] if not candidate["used"]]
            exact_candidates = [candidate for candidate in candidates
                                if _same_race(candidate["record"].get("r"), f.get("race_id"))]
            if exact_candidates:
                matching_candidates = exact_candidates
            else:
                matching_candidates = [candidate for candidate in candidates
                                       if _same_base_race(candidate["record"].get("r"), f.get("race_id"), race_bases)]
            if len(matching_candidates) == 1:
                contract_candidate = matching_candidates[0]
                contract_candidate["used"] = True
                record = contract_candidate["record"]
                p, w = panel_from_raw(src, record)
                warnings += ["契约兽 %s：%s" % (fid, warning) for warning in w]
                panel = _panel_keys(p)
                warnings.append("队 %d 单位 %s（%s）按天觉契约兽记录 %s 装配面板（主体 %s）"
                                % (team, fid, f.get("name"), record.get("id"), contract_candidate["owner"]))
            elif len(matching_candidates) > 1:
                candidate_ids = ", ".join(str(candidate["record"].get("id"))
                                          for candidate in matching_candidates)
                warnings.append("队 %d 单位 %s（%s）匹配到多条天觉契约兽记录，候选 id：%s"
                                % (team, fid, f.get("name"), candidate_ids))
        unit = {
            "uid": uid, "team": team, "fighter_id": fid, "race_id": f.get("race_id"),
            "element": raw.get("attr") or None,
            "name": f.get("name") or "", "slot": slot_from_xy(f["position"]["x"], f["position"]["y"]),
            "panel": panel,
            "skills": {"normal": skill_entry(src, raw.get("nskill")), "ultimate": skill_entry(src, raw.get("uskills"))},
            "relation": None, "plugins": [], "tags": [],
            "initial": {"max_hp": f.get("max_hp"), "hp": f.get("hp"), "vigour": f.get("vigour"),
                        "shield": raw.get("shp") or 0},
            # 观察元数据：身份标记、头像、原始身份、初始技能／属性、初始 buffId（不参与引擎规则）
            "observation": observation_fields(f),
        }
        # 满气势档位：战报 raw.suskill 是实战超必杀技号（4450/5025 = 204450/205025），
        # 优先于图鉴字段；显式 f.max_vigour 再优先。100 档不写字段，由 _max_vigour 回退 100。
        explicit_vigour = _number(f.get("max_vigour"))
        if explicit_vigour is not None and explicit_vigour > 0:
            unit["max_vigour"] = int(explicit_vigour)
        else:
            suskill = _first_int(raw.get("suskill"))
            if suskill is not None and suskill > 0:
                unit["max_vigour"] = 150
        if contract_candidate is not None:
            unit["tags"].append("天觉契约兽")
            linked_units.append({"uid": unit["uid"], "kind": "天觉契约兽",
                                 "record_id": record.get("id"), "owner": contract_candidate["owner"]})
        if trial and _race_number(f.get("race_id")) in whiteboard_races:
            # 试用白板精英的极限战斗力固定为 14186（用户 2026-10-06 确认；E 系列 F，2026-10-21）。
            # 按极限战斗力选目标的技能（如 7546 天命给敌阵战力最高的神攻/神速发[解神印记]）不再退回按格子选。
            unit["power_max"] = whiteboard_power_max
        if team == 1 and fid in enemies:
            reduction = (enemies[fid].get("stage") or {}).get("双防降低定值")
            if reduction:
                unit["plugins"].append(_stage_defense_plugin(unit["uid"], reduction))
        catalog_ids = (unit["skills"]["normal"]["id"], unit["skills"]["ultimate"]["id"])
        unit["skill_book"] = {k: v for k, v in book.get(unit["uid"], {}).items() if int(k) not in catalog_ids}
        if record is not None:
            power_max = _number(record.get("xzdl"))
            if power_max is not None:
                unit["power_max"] = power_max
            else:
                # 三级兜底的第 3 级通道：显式 xzdl 缺失时把单宠当前战力 zdl 透传给
                # `fill_power_max`（仅当图鉴模板 2 也算不出时才启用）。已有 xzdl 的输入逐字节不变。
                zdl = _number(record.get("zdl"))
                if zdl is not None and zdl > 0:
                    unit["zdl"] = zdl
            progressions[unit["uid"]] = _progression_codes(record)
        elif team == 1 and fid in enemies:
            progressions[unit["uid"]] = enemies[fid].get("codes") or {}
        units.append(unit)
    # 敌方转换技：按 `$` 拆段后逐段按类型分流（幻元技改开战属性；元素技在第二遍按最终属性挂[元素活化]）。
    # 战报 `cts[].attr` 已经是最终属性，这里的观察诊断只记录、不再改一次（规格 2026-10-12 第 0.4 节）。
    transform_metadata = None
    race_info_by_id = _race_info_of(src)
    # 应用任何转换技**之前**的战报属性（`cts[].attr`），供幻元技观察诊断比对
    observed_elements = {u["uid"]: u.get("element") for u in units}
    enemy_element_casts = []
    if transform not in (None, "", 0, "0"):
        transform_metadata = {}
        instance_map = _units_by_instance([u for u in units if u["team"] == 1])
        _apply_transform_string(src, transform, units, warnings, 1, metadata=transform_metadata,
                                race_info_by_id=race_info_by_id, by_instance=instance_map)
        # 第二遍挂载推迟到 _assemble 之后（与阵型代码路径同一入口），这里只记 cast。
        enemy_element_casts = element_casts_from_segments(element_segments, 1, by_instance=instance_map)
    own_element_casts = [{"skill_id": skill_id, "team": 0, "target_uid": None, "caster_uid": None}
                         for skill_id in own_skill_ids]
    contracts = []
    fighters_by_team = {(u["team"], str(u["fighter_id"])): u for u in units}
    for owner in units:
        records = raws if owner["team"] == 0 else opponent_records
        record = _opponent_record(records, owner["fighter_id"])
        if record is None:
            continue
        sppl = record.get("sppl")
        contract_id = sppl.get("id") if owner["team"] == 0 and isinstance(sppl, dict) else None
        if owner["team"] == 1:
            contract_id = record.get("sepi")
        if contract_id is None or str(contract_id) == "-1":
            continue
        contract = fighters_by_team.get((owner["team"], str(contract_id)))
        if contract is None:
            warnings.append("队 %d 单位 %s 的契约精灵 %s 不在战报中"
                            % (owner["team"], owner["fighter_id"], contract_id))
            continue
        contract["relation"] = {"kind": "契约", "owner": owner["uid"]}
        contracts.append({"owner": owner["uid"], "contract": contract["uid"]})
    for owner_uid, contract, event in _summon_records(battle, fighters_by_team, warnings):
        # t=5 是克隆登场，不是契约关系证据；显式克隆也不能被 t=3 抢先设为契约。
        if event["t"] == 5 or _clone_flag(contract, "ias") is True:
            contract.setdefault("observation", {})["appearance_event"] = dict(event, owner=owner_uid)
            continue
        if contract.get("relation") is None:      # 保留既有 t=3 契约识别兼容路径
            contract["relation"] = {"kind": "契约", "owner": owner_uid}
            contracts.append({"owner": owner_uid, "contract": contract["uid"]})
            observation = contract.setdefault("observation", {})
            observation["summon_event"] = {"t": event["t"], "owner": owner_uid,
                                           "timing": event["timing"]}
    # 官方精确配对识别独立登场的天觉；书灵只给主人挂效果。
    for owner in list(units):
        records = raws if owner["team"] == 0 else opponent_records
        record = _opponent_record(records, owner["fighter_id"]) or {}
        carried_record = record.get("cppl")
        if not isinstance(carried_record, dict):
            candidate_id = record.get("cepi")
            carried_record = _opponent_record(records, candidate_id) if candidate_id is not None else None
        if isinstance(carried_record, dict):
            race = _race_number(carried_record.get("r"))
            if carry_kind(src, owner["race_id"], race) == "书灵":
                attach_carry(src, owner, {"uid": uid_of(owner["team"], carried_record.get("id") or 0),
                                        "race_id": race}, "书灵")
        for linked in units:
            if linked is owner or linked["team"] != owner["team"]:
                continue
            if _clone_flag(linked, "ias") is True:
                continue                         # 客户端明确克隆标记优先于开战后登场标记
            if carry_kind(src, owner["race_id"], linked["race_id"]) != "天觉召唤":
                continue
            relation = linked.get("relation") or {}
            relation_owner = relation.get("owner")
            if relation and (relation.get("kind") not in ("契约", "天觉契约")
                             or relation_owner != owner["uid"]):
                continue                         # 不抢占已有其他单位建立的关系
            linked_evidence = any(item.get("uid") == linked["uid"]
                                  and item.get("owner") in (owner["uid"], owner["fighter_id"])
                                  for item in linked_units)
            if relation_owner == owner["uid"] or linked_evidence or _clone_flag(linked, "ibs") is True:
                linked["relation"] = {"kind": "天觉契约", "owner": owner["uid"]}
    _identify_aliens(units, warnings, src, race_bases)
    _identify_clones(units, warnings, linked_units)
    _infer_relations(units, warnings, src)     # 克隆体的面板取本体，须先于下面的「没有面板」告警
    if decoded_formation is not None:
        for entry in decoded_formation.get("ps") or []:
            linked_entry = entry.get("a") or {}
            if entry.get("ar") != 2 or carry_kind(src, entry.get("r"), linked_entry.get("r")) != "书灵":
                continue
            owner = next((u for u in units if u["team"] == 0 and u["slot"] == entry.get("p")
                          and u["race_id"] == entry.get("r")), None)
            if owner is not None:
                attach_carry(src, owner, {"uid": uid_of(0, 200 + entry["p"]),
                                        "race_id": linked_entry["r"]}, "书灵")
    units_by_uid = {unit["uid"]: unit for unit in units}
    for unit in units:
        relation = unit.get("relation") or {}
        kind = relation.get("kind")
        # 异灵（秩序 6855）没有养成模板，试用模式下同样复制本体面板（生命与本体相同，trial-34-zx6855）
        if trial and kind != "异灵":
            continue
        owner = units_by_uid.get(relation.get("owner")) if kind in ("神使", "异灵") else None
        if unit["panel"] is not None or owner is None or owner["panel"] is None:
            continue
        if kind != "异灵" and not _same_base_race(unit.get("race_id"), owner.get("race_id"), race_bases):
            continue
        unit["panel"] = copy.deepcopy(owner["panel"])
        unit["tags"].append("异灵")
        warnings.append("队 %d 单位 %s（%s）为 %s 的异灵，复制本体面板（生命已核对，攻防待验证）"
                        % (unit["team"], unit["fighter_id"], unit.get("name"), owner["uid"]))
        linked_units.append({"uid": unit["uid"], "kind": "异灵", "record_id": None, "owner": owner["uid"]})
    # 天觉召唤缺面板的回退（试用模式不参与：试用按战报开战生命反解自己的养成模板，见 detect_trial_templates）
    summon_panels = {} if trial else _fill_summon_panels(src, units, warnings)
    # 试用养成模板逐只识别（E 系列 A，2026-10-21）：必须在关系识别（克隆/异灵/天觉）之后、装配插件之前，
    # 因为模板换了面板与养成编码（星神/元魂/星轮插件）都要跟着换。
    trial_template_sources = None
    if trial:
        trial_template_sources = detect_trial_templates(src, battle, units, progressions, trial_units,
                                                       warnings, unit_templates=unit_templates)
        sync_clone_panels(units)
    for unit in units:
        if unit["panel"] is None:
            warnings.append("队 %d 单位 %s（%s）没有面板，涉及它的伤害将标记为不支持"
                            % (unit["team"], unit["fighter_id"], unit.get("name")))
    battle_scene = _scene(scene)
    formation_result = None
    if decoded_formation is not None:
        formation_result = _apply_formation_code(src, formation_code, decoded_formation, units, warnings,
                                                 scene=battle_scene, report_units=True, defer_plugins=True)
        element_skill_sources.extend(formation_result["element_skills"])
    arena_adjust_sources = _arena_adjust_plugins(src, units, battle_scene, warnings, battle=battle)
    assembled = _assemble(src, units, entry_ids, handler_races, progressions, plugins)
    # 第二遍：双方第一遍都已完成、单位也装配完（含 base_race_id），统一挂元素技 / 赋能技插件。
    formation_element_casts = formation_result["element_casts"] if formation_result is not None else []
    _mount_element_plugins(src, units, formation_element_casts + own_element_casts
                           + enemy_element_casts, warnings)
    # 英雄技「技能效果」（第 3 批 H1）：双方阵营都走通用入口。我方优先用阵型代码选中的技能号，
    # 没有阵型代码时用战报 or.team[].players[].hs；敌方一律用战报的 hs（战报是唯一来源）。
    battle_heroes = team_heroes(battle)
    hero_sources, hero_unmodeled = {}, {}
    for team in (0, 1):
        sid = battle_heroes.get(team)
        if formation_result is not None and team == 0:
            sid = formation_result["formation_code"].get("hero_skill") or sid
        elif team == 1 and not sid and formation_id and isinstance(formation_info, dict):
            # 战报没带敌方英雄技号时退回布阵配置的 heroSkill（官方配置，不是猜），并写 warning
            sid = _first_int(formation_info.get("heroSkill"))
            if sid:
                warnings.append("战报没有敌方英雄技号，按布阵配置 heroSkill %d 处理" % sid)
        info = _add_hero_skill_effects(sid, units, team=team, src=src, warnings=warnings)
        _record_hero_skill(info, hero_sources, hero_unmodeled, team)
    _infer_active_psychics(units, battle_scene, warnings)
    unmodeled = dict(assembled)
    unmodeled.update(hero_unmodeled)
    if formation_result is not None:
        _record_formation_unmodeled(unmodeled, formation_result["unmodeled"])
    handler_aliases = list(getattr(assembled, "handler_aliases", ()))
    power_max_sources = dict(getattr(assembled, "power_max", {}))
    identity = identity_summary(units, warnings)
    heroes = {"0": None, "1": None}
    for team, sid in team_heroes(battle).items():
        heroes[str(team)] = hero_entry(src, sid)
    battle_scene["restraint"] = src.get("restraint")
    result = {"version": 1, "units": units, "heroes": heroes, "scene": battle_scene,
            "sources": {"kind": "trial" if trial else "report", "battle_id": battle.get("battle_id"),
                        "formation_id": None if trial else formation_id,
                        "element_skills": element_skill_sources, "arena_adjust": arena_adjust_sources,
                        "opponent": {"uid": opponent.get("uid") if opponent else None,
                                     "name": opponent.get("name") if opponent else None,
                                     "matched": opponent_matched if opponent else [],
                                     "unmatched": opponent_unmatched if opponent else [],
                                     "affix": opponent_affix, "element_skill": opponent_skill_id},
                        "linked_units": linked_units, "contracts": contracts,
                        "identity": identity,
                        "handler_aliases": handler_aliases,
                        "power_max": power_max_sources,
                        "note": "契约关系按原始记录建立；其余同格多个单位按起始气势推断："
                                "气势最高者为主体，其余为神使（待验证）", "unmodeled": unmodeled}}
    if hero_sources:
        result["sources"]["hero_skill"] = hero_sources
    if panel_rejects:
        # 按实例号取面板被 raceId 校验拒掉的单位：uid、战报 raceId、记录 raceId、来源与原因
        result["sources"]["panel_rejects"] = panel_rejects
    if summon_panels:
        # 天觉召唤走到「主人面板回退」的单位（官方「自身」=召唤兽自己，这里只是缺面板时的兜底）
        result["sources"]["summon_panels"] = summon_panels
    if formation_result is not None:
        result["sources"]["formation_code"] = formation_result["formation_code"]
    # 幻元技观察诊断：单位持有幻元技、战报属性 ≠ 图鉴属性、且战报属性在可选列表里时逐条记录
    observed = _self_element_observed(src, units, race_info_by_id, observed_elements)
    if observed:
        result["sources"]["self_element_observed"] = observed
    if transform_metadata:
        result["sources"]["enemy_transform"] = transform_metadata
    if trial:
        result["sources"]["trial"] = {"template_id": 5, "units": trial_units}
        if trial_template_sources:
            result["sources"]["trial_template"] = trial_template_sources
    if src.get("provenance"):
        # 线上 fetch 的真实 Resources 来源清单（版本选择依据、指纹、表提取状态）随输入留档
        result["sources"]["provenance"] = copy.deepcopy(src["provenance"])
    # B10：R2/R3 龙化复活读数 → base_hp（没有面板的单位靠它算「100% 基础生命值上限」）
    revives = dragon_revive_base_hp(battle, units)
    for unit in units:
        entry = revives.get(unit.get("uid"))
        if entry is None or (unit.get("panel") or {}).get("生命"):
            continue
        unit["base_hp"] = entry["hp"]
        unit["base_hp_source"] = "战报 R%d 龙化复活值（B10）" % entry["round"]
    if revives:
        result["sources"]["dragon_revive"] = {
            uid: dict(entry, note="R2/R3 龙化复活读数，写入 base_hp（独立模拟用）")
            for uid, entry in sorted(revives.items())}
    # B9：cts 外单位（战报 trl 里有、开场快照没登记）随输入留档，不装配、不猜面板
    unknown_units = battle.get("unknown_report_units") or []
    if unknown_units:
        result["sources"]["unknown_report_units"] = copy.deepcopy(unknown_units)
        warnings.append("战报有 %d 个 cts 外单位（%s），不装配进输入；重放按「不在输入中」跳过同步"
                        % (len(unknown_units),
                           "、".join(str(item.get("uid")) for item in unknown_units)))
    return result, warnings


def lineup_from_input(inp):
    """从战斗输入中取出敌方阵容（队伍 1），用于同一关反复推演。"""
    return {"version": 1, "units": [copy.deepcopy(u) for u in inp["units"] if u["team"] == 1],
            "hero": copy.deepcopy(inp["heroes"].get("1")), "sources": copy.deepcopy(inp.get("sources", {}))}


def save_lineup(path, lineup):
    """写出敌方阵容；父目录不存在时自动建立。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(lineup, stream, ensure_ascii=False, indent=2)


def load_lineup(path):
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("units"), list):
        raise ValueError("敌方阵容文件格式不对：%s" % path)
    if any(not isinstance(u, dict) or u.get("team") != 1 for u in data["units"]):
        raise ValueError("敌方阵容只能包含队伍 1 的单位：%s" % path)
    return data


PANEL_FROM_ROSTER = {"生命": "hp", "速度": "speed", "超物攻": "super_phy_atk", "超魔攻": "super_mag_atk",
                     "超物防": "super_phy_def", "超魔防": "super_mag_def", "暴击率": "crit", "防暴率": "anti_crit",
                     "命中率": "hit", "闪避率": "evade", "破击率": "strike", "格挡率": "block",
                     "强化之力": "strengthen_power", "抵抗之力": "resist_power"}


def _roster_unit(src, pet, slot, warnings, extra=None, cfg_out=None):
    """背包导出的一只精灵 → 我方单位。面板直接用服务器最终面板（已含养成），起始气势从养成编码重算。

    养成编码解码的警告按「我方 <实例ID>：…」追加到 warnings，避免未知养成被当成起始气势 0。
    背包记录里的极限战斗力（power_max）为数值时一并写入，供按极限战力选人的规则使用；
    星神编码不在单位里落地，由 from_formation 收集后交给 _assemble。

    `extra` 是该单位的附加项（`side.extras["p<格>"]`）：给了并且带 `schemes`/`scheme` 时，
    先按当前方案替换三类养成编码再重算面板（P08）；带 `panel_override` 时再覆盖对应字段（P06）。
    有效值顺序与试用侧一致：基础（背包）→ 当前养成方案替换 → 面板覆盖。
    `cfg_out` 传入 dict 时写入 `{"codes", "panel", "panel_source", "override", "scheme_used"}` 供预览复用。
    """
    raw = dict(pet.get("raw") or {})
    codes = {"stargod": raw.get("sgs"), "astrolabe": raw.get("astrolabe"), "badge": raw.get("badge")}
    panel_source, scheme_used, override = {}, None, {}
    if extra:
        from .scheme import active_index, normalize_schemes, scheme_codes

        schemes = normalize_schemes(extra.get("schemes"))
        index = active_index(extra)
        if 0 <= index < len(schemes):
            used = dict((k, schemes[index][k]) for k in ("stargod", "astrolabe", "badge")
                        if schemes[index].get(k) is not None)
            if used:
                codes = scheme_codes(schemes[index], codes, src, pet.get("race_id"), src.get("cfg"))
                scheme_used = used
        raw = dict(raw, sgs=codes["stargod"], astrolabe=codes["astrolabe"], badge=codes["badge"])
        override = dict(extra.get("panel_override") or {})
    props, w = progression_props(raw.get("sgs"), raw.get("badge"), raw.get("astrolabe"), src["cfg"])
    warnings += ["我方 %s：%s" % (pet["instance_id"], x) for x in w]
    panel = None
    if scheme_used:
        try:
            panel, w2 = panel_from_raw(src, raw)
            warnings += ["我方 %s：%s" % (pet["instance_id"], x) for x in w2]
            panel_source["来源"] = "当前养成方案"
        except PanelError as e:
            warnings.append("我方 %s：按当前养成方案重算面板失败，仍用背包面板：%s" % (pet["instance_id"], e))
            panel = None
    if panel is None:
        panel = {k: pet.get(v) for k, v in PANEL_FROM_ROSTER.items()}
        if not scheme_used:
            panel_source["来源"] = "背包"
    panel["起始气势"] = props.get("起始气势", 0.0)
    for key, value in override.items():
        if key in PANEL_KEYS:
            panel[key] = value
            panel_source[key] = "手工覆盖"
    # 2026-12-03（离线滞后防御）：图鉴缺该皮肤时按 base_race_id 兜底取属性，并写明确 warning，
    # 绝不因为「离线图鉴少一条」就让整只单位消失或抛错。
    element, fallback_from = _dictionary_element_with_base(
        src, pet["race_id"], pet.get("base_race_id"))
    if element is None:
        element = _dictionary_element(src, pet["race_id"])
    if fallback_from is not None:
        warnings.append("离线图鉴缺少皮肤 #%s，已按本体 #%s 兜底；建议刷新本地 start.xml 缓存"
                        % (fallback_from, pet.get("base_race_id")))
    unit = {"uid": uid_of(0, pet["instance_id"]), "team": 0, "fighter_id": pet["instance_id"],
            "race_id": pet["race_id"], "element": element,
            "name": pet.get("name") or "", "slot": slot, "panel": {k: panel.get(k) for k in PANEL_KEYS},
            "skills": {"normal": skill_entry(src, raw.get("ns")), "ultimate": skill_entry(src, raw.get("us"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}
    if panel_source:
        unit["panel_source"] = panel_source
    if override:
        unit["panel_override"] = dict(override)
    if cfg_out is not None:
        cfg_out.update({"codes": codes, "panel": unit["panel"], "panel_source": panel_source,
                        "override": override, "scheme_used": scheme_used})
    power_max = _number(pet.get("power_max"))
    if power_max is not None:
        unit["power_max"] = power_max
    else:
        # 三级兜底的第 3 级通道（背包路径）：没有 power_max（xzdl）时把单宠当前战力透传给
        # `fill_power_max`。背包导出的 `power` 与 `raw.zdl` 在本机 169/169 逐位相等，
        # 但只认 raw.zdl（不拿导出层派生值冒充原始字段）。
        zdl = _number((pet.get("raw") or {}).get("zdl"))
        if zdl is not None and zdl > 0:
            unit["zdl"] = zdl
    # E1 闭环（R2-A1）：我方 PVP 背包单位与对手/模板路径**同源**补攻击类型。
    # 面板双攻相等（常见于 7629 问道无生·极 一类「双攻同值」强卡）时，引擎按「双攻相等判不出
    # 伤害类型」整段跳过伤害、并把「attack_kind 缺失」写进 unsupported；这里按图鉴官方职业补齐。
    # 延迟导入避免模块顶层循环（lineup 依赖 inputs）。
    from .lineup import _fill_attack_kind
    _fill_attack_kind(src, unit)
    return unit




# ---------------------------------------------------------------- 战报 uid 对号（Phase 2 修复 1）
#
# 2026-12-09 取证：32 场真实 PVP 的 `queue_init` 只有 13/116，103 条失配里 82.5% 是
# 「输入侧天觉/伴生 uid 与战报 uid 字面不同」——战报里天觉召唤是服务器下发的独立 uid
# （如 `0:2213`），而输入装配用的是背包携带记录 id（`cppl.id`，如 `0:2203`）。两者是
# **同一只精灵、两套编号体系**；引擎与队列实现（`engine.py`，含 RUNAWAY_ACTIONS_PER_TURN）
# 完全不用改，只需在输入侧把编号对上。
#
# 匹配键严格为 `(阵营, 本体 raceId（沿 groupRaceId 到根）, 出现序号)`：天觉 `summon.slot`
# 恒为 None，**绝不能用 slot**（Phase 1 结论）。`report_units=None` 时整段不执行——推荐器、
# 试用模拟器与 95 场固定输入的装配/重放行为逐位不变。
_REPORT_TEAM_KEYS = ("team", "team_id", "teamId")
_REPORT_FIGHTER_KEYS = ("fighter_id", "fighterId", "fid", "uid", "id")
_REPORT_RACE_KEYS = ("race_id", "raceId", "race", "r")


def _report_uid_pair(value):
    """`"0:2213"` / `2213` / `"2213"` → (队伍号或 None, 单位号或 None)。"""
    text = str(value).strip()
    if ":" in text:
        head, _, tail = text.partition(":")
        return _first_int(head), _first_int(tail)
    return None, _first_int(text)


def _report_unit_row(item):
    """战报单位一行 → `{"team", "fighter_id", "race_id", "uid"}`；认不出就返回 None（不猜）。"""
    if isinstance(item, (list, tuple)):
        if len(item) < 3:
            return None
        team, fighter_id, race_id = (_first_int(part) for part in item[:3])
        if team not in (0, 1) or fighter_id is None or race_id is None or race_id <= 0:
            return None
        return {"team": team, "fighter_id": fighter_id, "race_id": race_id,
                "uid": uid_of(team, fighter_id)}
    if not isinstance(item, dict):
        return None
    team = fighter_id = race_id = None
    for key in _REPORT_TEAM_KEYS:
        if key in item and item.get(key) is not None:
            team = _first_int(item.get(key))
            break
    for key in _REPORT_FIGHTER_KEYS:
        if key not in item or item.get(key) is None:
            continue
        if key == "uid":
            prefix, value = _report_uid_pair(item.get(key))
            if team is None:
                team = prefix
            if value is not None:
                fighter_id = value
                break
            continue
        fighter_id = _first_int(item.get(key))
        if fighter_id is not None:
            break
    for key in _REPORT_RACE_KEYS:
        if key in item and item.get(key) is not None:
            race_id = _first_int(item.get(key))
            if race_id is not None:
                break
    if team not in (0, 1) or fighter_id is None or race_id is None or race_id <= 0:
        return None
    return {"team": team, "fighter_id": fighter_id, "race_id": race_id,
            "uid": uid_of(team, fighter_id)}


def _normalize_report_units(report_units):
    """战报单位来源 → 归一列表（保留**战报出现顺序**）。

    接受：`fighters` 表（dict 行）、`(阵营, 单位号, raceId)` 元组、`{"0:2213": raceId}`
    形式的战报队列单位表，以及带 `fighters`/`units` 键的容器对象。认不出的行直接跳过。
    """
    items = report_units
    if isinstance(items, dict):
        inner = items.get("fighters")
        if inner is None:
            inner = items.get("units")
        if inner is None:
            # 战报队列单位表：{uid: raceId}（或 {uid: {"race_id": ...}}）
            rows = []
            for key, value in items.items():
                team, fighter_id = _report_uid_pair(key)
                if team not in (0, 1) or fighter_id is None:
                    continue
                race_id = None
                if isinstance(value, dict):
                    for name in _REPORT_RACE_KEYS:
                        if value.get(name) is not None:
                            race_id = _first_int(value.get(name))
                            break
                else:
                    race_id = _first_int(value)
                if race_id is None or race_id <= 0:
                    continue
                rows.append({"team": team, "fighter_id": fighter_id,
                             "race_id": race_id, "uid": uid_of(team, fighter_id)})
            return rows
        items = inner
    rows = []
    for item in items or ():
        row = _report_unit_row(item)
        if row is not None:
            rows.append(row)
    return rows


def _iter_carried_units(units):
    """遍历单位与它们的嵌套召唤模板（只读）。"""
    for unit in units or ():
        if not isinstance(unit, dict):
            continue
        yield unit
        summon = unit.get("summon")
        if isinstance(summon, dict):
            for nested in _iter_carried_units([summon]):
                yield nested


class _ReportCarryMatcher(object):
    """把输入侧「天觉/伴生」uid 对到战报 uid（`(阵营, 本体 raceId, 出现序号)`）。

    战报里已经能在输入中找到的 uid（主精灵等）**不是对号目标**，构造时排除；每命中一次按
    出现顺序消费一个，绝不重复分配。`applied` 记逐条明细，供 `sources.report_uid_remap`
    与报告追溯（`old` → `new`）。
    """

    def __init__(self, src, report_units, existing_units=()):
        from .lineup import _base_lookup

        self._base_of = _base_lookup(src)
        taken = {unit.get("uid") for unit in _iter_carried_units(existing_units)}
        self.available = {}
        for row in _normalize_report_units(report_units):
            if row["uid"] in taken:
                continue
            key = (row["team"], self._base_of(row["race_id"]))
            self.available.setdefault(key, []).append(row)
        self.cursor = {}
        self.applied = []
        self.assigned = set()

    def match(self, team, race):
        """取该 (阵营, 本体) 下一个还没用过的战报单位；没有就返回 None（调用方回退原 uid）。"""
        try:
            team, race = int(team), int(race)
        except (TypeError, ValueError):
            return None
        key = (team, self._base_of(race))
        bucket = self.available.get(key) or []
        index = self.cursor.get(key, 0)
        if index >= len(bucket):
            return None
        row = bucket[index]
        self.cursor[key] = index + 1
        self.assigned.add(row["uid"])
        return row

    def record(self, hit, old_uid, race):
        self.applied.append({"uid": hit["uid"], "from": old_uid, "team": hit["team"],
                             "fighter_id": hit["fighter_id"], "race_id": race,
                             "report_race_id": hit["race_id"]})


def _apply_report_uid(unit, hit, progressions):
    """把一只单位（或其嵌套召唤模板）的 uid/fighter_id 换成战报值，并搬移养成编码。"""
    old = unit.get("uid")
    new = hit["uid"]
    if not new or old == new:
        return None
    if old in progressions:
        progressions[new] = progressions.pop(old)
    unit["uid"] = new
    unit["fighter_id"] = hit["fighter_id"]
    return old


def _remap_report_carries(matcher, units, progressions):
    """把还没对号的伴生/天觉召唤 uid 换成战报 uid（`matcher` 为 None 时零行为）。"""
    if matcher is None:
        return
    for unit in units or ():
        if not isinstance(unit, dict) or unit.get("uid") in matcher.assigned:
            continue
        relation = unit.get("relation") or {}
        if relation.get("kind") == "天觉契约":
            hit = matcher.match(unit.get("team"), unit.get("race_id"))
            if hit is not None:
                old = _apply_report_uid(unit, hit, progressions)
                matcher.record(hit, old, unit.get("race_id"))
            continue
        summon = unit.get("summon")
        if isinstance(summon, dict) and summon.get("uid") not in matcher.assigned:
            hit = matcher.match(unit.get("team"), summon.get("race_id"))
            if hit is not None:
                old = _apply_report_uid(summon, hit, progressions)
                matcher.record(hit, old, summon.get("race_id"))


def _restore_cppl_carries(src, placed, pet_of_instance, units, progressions, warnings,
                          report_units=None, matcher=None):
    """从背包记录 raw.cppl 忠实恢复我方「天觉召唤」（B1，Phase 2 实证）。

    战报反编的攻阵码只写主精灵、不携带 `sc.p`/天觉模板，而服务器背包记录里 `raw.cppl` 是
    「当前选中的携带精灵」的完整养成记录（与 `2_1_R`/`2_1_S` 同源）。对 `carry_kind == "天觉召唤"`
    的配对按官方携带表建独立模板并挂到主人身上；书灵等其它类型**一律不动**（保持最小风险）。
    阵型代码里显式写了 `a`（ar=2 同格携带）的主人已由上面的关联循环处理，这里跳过、不覆盖。

    Phase 2 实证：`output/roster.json` 的 `2207`(7588 星光入怀·路因加德) 的 `raw.cppl.r = 7574`，
    装配后 `0:2203 (7574)` 的 `base_hp = 4,635,897` 与 `bi_44722972598` 逐位 ±0 一致。

    `report_units`（Phase 2 修复 1，默认 `None` = 零行为变化）：战报单位表/队列单位表。
    传入时按 `(0, 本体 raceId, 出现序号)` 把恢复出来的天觉召唤 uid 换成战报 uid
    （背包记录 id `cppl.id` 与服务器 uid 是两套编号）；`matcher` 是同一次装配共享的
    对号器（`from_formation` 传入，敌方伴生也用它），不传就按本函数的单位表自建一个。
    """
    if not isinstance(placed, dict) or not placed:
        return
    from .lineup import _fill_attack_kind, _opponent_skill_id, _panel_keys

    if matcher is None and report_units is not None:
        matcher = _ReportCarryMatcher(src, report_units, units)
    for owner in list(placed.values()):
        if not isinstance(owner, dict) or owner.get("team") != 0:
            continue
        if owner.get("summon") or (owner.get("relation") or {}).get("kind"):
            continue                                   # 阵型代码显式携带优先，不覆盖
        pet = pet_of_instance.get(owner.get("fighter_id"))
        if pet is None:
            continue
        cppl = (pet.get("raw") or {}).get("cppl")
        if not isinstance(cppl, dict):
            continue
        race = _first_int(cppl.get("r"))
        if not race or race <= 0:
            continue
        if carry_kind(src, owner.get("race_id"), race) != "天觉召唤":
            continue                                   # 书灵/神使等不动
        fighter_id = _first_int(cppl.get("id")) or (pet.get("instance_id") or 0) + 100000
        uid = uid_of(0, fighter_id)
        old_uid = uid
        hit = matcher.match(0, race) if matcher is not None else None
        if hit is not None:
            # 战报 uid 对号（Phase 2 修复 1）：背包携带记录 id 与服务器 uid 不是同一套编号
            fighter_id, uid = hit["fighter_id"], hit["uid"]
        if uid in {u.get("uid") for u in units if isinstance(u, dict)}:
            warnings.append("我方 %s：天觉召唤实例 %s 与阵型单位冲突，已跳过" % (owner["uid"], fighter_id))
            continue
        panel = None
        try:
            raw_panel, panel_warnings = panel_from_raw(src, cppl)
            panel = _panel_keys(raw_panel)
            warnings += ["我方 %s（天觉召唤 %s）：%s" % (owner["uid"], fighter_id, x)
                         for x in panel_warnings]
        except Exception as e:                          # 缺 cfg / 编码不全：安全回退，交给 attach_carry 兜底
            warnings.append("我方 %s：天觉召唤 %s 的面板按背包记录算不出来（%s），已留空由携带配置兜底"
                            % (owner["uid"], fighter_id, e))
        dictionary_pet = (src.get("dictionary") or {}).get(str(race)) or {}
        linked = {"uid": uid, "team": 0, "fighter_id": fighter_id, "race_id": race,
                  "element": _dictionary_element(src, race),
                  "name": dictionary_pet.get("orgName") or cppl.get("n") or "",
                  "slot": None, "panel": panel,
                  "skills": {
                      "normal": skill_entry(src, _opponent_skill_id(cppl, "ns", dictionary_pet, "norSkillNo")),
                      "ultimate": skill_entry(src, _opponent_skill_id(cppl, "us", dictionary_pet, "ultSkillNo")),
                  },
                  "relation": None, "plugins": [], "tags": [], "initial": None}
        _fill_attack_kind(src, linked)
        # attach_carry 对天觉召唤返回 False ＝「不占初始战斗单位」（由引擎开战创建），不是失败。
        attach_carry(src, owner, linked, "天觉召唤")
        progressions[uid] = _progression_codes(cppl)
        if hit is not None:
            matcher.record(hit, old_uid, race)
        warnings.append("我方 %s：按背包记录 raw.cppl 恢复天觉召唤 %s（race %d）"
                        % (owner["uid"], uid, race))


# ================================================================ 未拥有格子的降级装配（SIM-2）
#
# 背包快照（output/roster.json）常常早于战报：12-04 新精灵 7722 在 11-29 的背包里根本没有实例，
# 旧行为是「整只跳过」，于是整队少一只主精灵、全队速度从 7669 跌到 6201、先手直接翻转
# （bi_44822651087）。这里按官方图鉴 + 养成模板 5 降级装配：保留格号/技能/关联关系，
# 面板取模板 5（不是真实养成，只在报告里标明），默认策略仍是旧行为 "drop"。
UNOWNED_POLICIES = ("drop", "template")
UNOWNED_TEMPLATE_ID = 5
# 降级单位的合成实例号：从 800 万起顺延，避开真实背包实例（本机最大 2234）。
UNOWNED_INSTANCE_BASE = 8000000


def _normalize_unowned_policy(value):
    """unowned_policy 归一：只接受 drop / template；None 与空串按 drop（旧行为）。"""
    policy = "drop" if value in (None, "") else str(value).strip()
    if policy not in UNOWNED_POLICIES:
        raise ValueError("unowned_policy 只能是 %s（收到 %r）" % ("、".join(UNOWNED_POLICIES), value))
    return policy


def _unowned_race_base(src, race):
    """raceId → 模板配方键（皮肤/形态归到本体）；非整数原样返回。"""
    try:
        value = int(race)
    except (TypeError, ValueError):
        return race
    try:
        return int(template_key(value, src.get("dictionary") or {}))
    except (TypeError, ValueError):
        return value


def _next_unowned_instance_id(used):
    """合成实例号：从 800 万起顺延，保证本次输入内唯一（真实背包实例最大只到四位数）。"""
    value = UNOWNED_INSTANCE_BASE
    while value in used:
        value += 1
    used.add(value)
    return value


def _linked_slot_of(slots, owner):
    """关联精灵自己的格号：同格携带就是主人格；独立占格取那个同本体的格子。"""
    for other in slots:
        if other is owner:
            continue
        if other.get("base_race_id") == owner.get("link_base_race_id") and other.get("pet") is not None:
            return other["slot"]
    return owner["slot"]


def _unowned_pet(race, base_race, slot, instance_id, name):
    """未拥有格子 → 合成「背包记录」：只带装配需要的身份字段，raw 为空（没有真实养成）。"""
    return {"instance_id": int(instance_id), "race_id": int(race), "base_race_id": int(base_race),
            "name": name or "", "power": None, "raw": {}, "slot": int(slot), "unowned": True}


def _unowned_template_unit(src, race, slot, fighter_id, warnings, where):
    """官方图鉴 + 养成模板 5 → 降级战斗单位；模板不可用时返回 (None, None)。

    目标若是皮肤，模板面板先按本体算（template_panel 的组键就是本体），图鉴里缺皮肤记录时
    再整体退回本体，绝不因为「背包没有」就让整只单位消失。
    """
    from .lineup import _unit_skeleton

    base = _unowned_race_base(src, race)
    template = template_panel(src, race, UNOWNED_TEMPLATE_ID, wildcard_converted=False)
    if template.get("panel") is None and base != int(race):
        fallback = template_panel(src, base, UNOWNED_TEMPLATE_ID, wildcard_converted=False)
        if fallback.get("panel") is not None:
            warnings.append("%s：图鉴缺 %s 的模板面板，按本体 %s 的模板 5 降级" % (where, race, base))
            template = fallback
    if template.get("panel") is None:
        warnings.append("%s：%s 未拥有，且图鉴里没有可用的养成模板 5，无法降级装配（仍按旧行为跳过）"
                        % (where, race))
        return None, None
    for note in template.get("warnings") or []:
        warnings.append("%s：%s" % (where, note))
    unit = _unit_skeleton(src, {"p": slot, "r": int(race)}, 0, fighter_id, _panel_keys(template["panel"]))
    if unit.get("element") is None:
        unit["element"] = _dictionary_element(src, base)
    unit["panel_source"] = {"来源": "未拥有·按养成模板 %d 降级装配" % UNOWNED_TEMPLATE_ID}
    unit["unowned_degraded"] = True
    return unit, template.get("codes") or {}

def from_formation(src, code, roster, lineup, instance_choice=None, scene=None, entry_ids=(), handler_races=(),
                   plugins=None, extras=None, panel_info=None, element_casts=(), unowned_policy="drop",
                   report_units=None):
    """阵型代码 + 背包导出 + 敌方阵容 → BattleInput。

    站位、关联关系、英雄技来自阵型代码；面板来自背包。同一本体有多只时默认取战斗力最高者，
    instance_choice={本体raceId: 实例ID} 可指定，指定的实例必须属于该本体（经图鉴 groupRaceId 归一），
    否则抛 ValueError。阵型代码中的 sc.ts 元能技按所选格改写我方属性并挂[元素活化]，赋能技为所选单位挂插件；
    sc.h、sc.p 与原始代码记入 sources.formation_code，生效通灵技记入 scene.active_psychic。
    我方三类养成编码（星神/星轮/元魂）取自背包记录；敌方已保存的插件保留，并按插件 ID 避免重复装配。

    `extras` 是 PVP 我方按**实例 ID**给出的附加项（`{实例ID: {"schemes"/"scheme"/"panel_override"/"plugins"}}`，
    第五点 P06/P08）：方案替换对应来源、覆盖替换面板字段，与试用侧同一顺序；`panel_info` 传入 dict 时
    写入每个实例的最终面板与插件明细，供 `/api/unit-preview` 复用同一构建结果。

    `unowned_policy` 只影响「阵型代码里的精灵不在背包快照里」这一种情况：默认 `"drop"`（旧行为：
    警告并跳过，推荐器「不能上阵未拥有精灵」依赖它）；`"template"` 时按官方图鉴 + 养成模板 5
    降级装配，保留格号/速度/技能与关联契约/神使，并把结构化记录写进 `sources.unowned_degraded`
    （战报校准/PVP 诊断用；bi_44822651087 因此不再丢 7722、先手不再翻转）。

    `report_units`（Phase 2 修复 1，默认 `None` = 零行为变化）：战报单位表（`battle["fighters"]`）
    或战报队列单位表（`{uid: raceId}`）。传入时把双方天觉/伴生单位的 uid 按
    `(阵营, 本体 raceId, 出现序号)` 对到战报 uid，明细写进 `sources.report_uid_remap`。
    """
    policy = _normalize_unowned_policy(unowned_policy)
    decoded = decode(code)
    info = race_info(src["dictionary"])
    pets = list(roster.get("pets") or [])
    by_base = pets_by_base(pets, info)
    # 未拥有降级装配用的合成实例号池（真实背包实例号一个都不碰）
    used_instance_ids = {p.get("instance_id") for p in pets if p.get("instance_id") is not None}
    # `instance_choice` 只对**阵型里真的用到的本体**生效（键是皮肤归一后的本体 raceId）。
    # 编辑页换人/换形态后可能留下旧本体的选择：那些键直接忽略，不能因为一条陈旧映射
    # 就把整份阵型判死（否则每次单位预览都会报「背包里实例 X 的本体是 Y，不是 Z」）。
    used_bases = set()
    for entry in decoded.get("ps") or []:
        for race in (entry.get("r"), (entry.get("a") or {}).get("r")):
            if race in (None, "", 0, -1, "0", "-1"):
                continue
            item = info.get(int(race)) or {}
            used_bases.add(item.get("base") or int(race))
    for base, iid in (instance_choice or {}).items():
        base = int(base)
        if base not in used_bases:
            continue
        chosen = [p for p in pets if p["instance_id"] == iid]
        if not chosen:
            from .lineup import LineupError
            raise LineupError("背包里没有实例 %s" % iid)
        if chosen[0] not in by_base.get(base, []):
            actual = [b for b, group in by_base.items() if chosen[0] in group]
            # 布阵/输入问题：用 LineupError（ValueError 子类）抛，接口按 400 + 真实原因返回
            # （延迟导入：lineup 依赖本模块，不能在模块级互相 import）
            from .lineup import LineupError
            raise LineupError("背包里实例 %s 的本体是 %s，不是 %s" % (iid, actual[0] if actual else "未知", base))
        by_base[base] = chosen
    # 独立占格单位（主精灵 + 独立契约/召唤）先认领背包实例，携带单位改挑同一本体的另一只：
    # 同一个实体在本方最多当**一个**单位（规格第 3 节），否则两个身份会落成同一个 uid。
    from aoqi_client.formation_code import independent_instance_ids

    avoid = independent_instance_ids(decoded, info, by_base)
    slots, warnings = build_slots(decoded, by_base, info, avoid)
    units, placed, progressions = [], {}, {}
    pet_of_instance = {}                             # 实例ID → 背包记录（cppl 天觉恢复要用）
    unowned_degraded = []                            # 未拥有、按模板 5 降级的结构化记录（SIM-2）

    def take_progression(pet, unit, detail=None):
        """把单位最终生效的三类养成编码交给装配：**必须用 `_roster_unit` 返回的最终 codes**。

        直接用背包原始 `raw` 会让「当前方案显式卸空某来源」失效（例如星神卸成 `''`，装配仍按原背包
        装回 `星神:气贯星河`）。`detail` 是 `build_one` 给出的最终编码与面板明细。
        """
        final = (detail or {}).get("codes")
        if not final:
            raw = pet.get("raw") or {}
            final = {"stargod": pet.get("stargod") or raw.get("sgs"),
                     "astrolabe": raw.get("astrolabe"), "badge": raw.get("badge")}
        progressions[unit["uid"]] = {"stargod": final.get("stargod"), "astrolabe": final.get("astrolabe"),
                                     "badge": final.get("badge")}

    def build_one(pet, slot):
        """按实例 ID 取附加项；返回 (单位, 预览明细)。未拥有的降级记录走模板 5 分支。"""
        extra = (extras or {}).get(pet["instance_id"])
        detail = {}
        if pet.get("unowned"):
            unit, codes = _unowned_template_unit(src, pet["race_id"], slot, pet["instance_id"],
                                                 warnings, "%d 号格" % slot)
            detail.update({"codes": codes, "panel": (unit or {}).get("panel"),
                           "panel_source": dict((unit or {}).get("panel_source") or {}),
                           "override": {}, "scheme_used": None, "extras": extra, "unowned": True})
            if unit is not None:
                pet_of_instance[pet["instance_id"]] = pet
            return unit, detail
        unit = _roster_unit(src, pet, slot, warnings, extra=extra, cfg_out=detail)
        detail["extras"] = extra
        pet_of_instance[pet["instance_id"]] = pet
        return unit, detail

    for s in slots:
        for note in s["notes"]:
            if note.startswith("另有候选"):
                warnings.append("%d 号格 %s：%s" % (s["slot"], s["base_name"], note))
        if s["base_race_id"] is None:
            continue
        if s["pet"] is None:
            if policy != "template":
                warnings.append("%d 号格的 %s 未拥有，已跳过" % (s["slot"], s["base_name"]))
                continue
            synthetic = _unowned_pet(s["base_race_id"],
                                     _unowned_race_base(src, s["base_race_id"]), s["slot"],
                                     _next_unowned_instance_id(used_instance_ids), s["base_name"])
            s["pet"] = synthetic
        if s["pet"]["instance_id"] in placed:
            continue
        unit, detail = build_one(s["pet"], s["slot"])
        if unit is None:
            if s["pet"].get("unowned"):
                s["pet"] = None                 # 模板不可用：退回旧行为，别让关联循环拿到空位
            continue
        if s["pet"].get("unowned"):
            unowned_degraded.append({"slot": s["slot"], "race": int(s["base_race_id"]),
                                    "base_race": int(s["pet"]["base_race_id"]),
                                    "name": s["base_name"],
                                    "reason": "背包快照里没有该精灵，已按养成模板 5 降级装配"})
            warnings.append("%d 号格的 %s 未拥有，已按模板 5 降级装配（面板不是真实养成）"
                            % (s["slot"], s["base_name"]))
        units.append(unit)
        placed[s["pet"]["instance_id"]] = unit
        take_progression(s["pet"], unit, detail)
        if panel_info is not None:
            panel_info[s["pet"]["instance_id"]] = detail
    for s in slots:
        if not s["link_type"] or s["pet"] is None:
            continue
        if s["link_pet"] is None:
            if policy != "template" or s["link_base_race_id"] is None:
                continue
            link_slot = _linked_slot_of(slots, s)
            s["link_pet"] = _unowned_pet(int(s["link_base_race_id"]),
                                        _unowned_race_base(src, s["link_base_race_id"]), link_slot,
                                        _next_unowned_instance_id(used_instance_ids), s["link_name"])
            warnings.append("%d 号格的关联精灵 %s 未拥有，已按模板 5 降级装配（面板不是真实养成）"
                            % (s["slot"], s["link_name"]))
            unowned_degraded.append({"slot": link_slot, "race": int(s["link_base_race_id"]),
                                    "base_race": int(s["link_pet"]["base_race_id"]),
                                    "name": s["link_name"],
                                    "reason": "关联精灵未拥有，已按养成模板 5 降级装配"})
        kind = s["link_type"]
        if kind == "神使":
            kind = carry_kind(src, s["pet"]["race_id"], s["link_pet"]["race_id"])
            if "carry" not in src:
                kind = "神使"
            if kind is None:
                warnings.append("%d 号格的附属不在官方携带配置，已忽略" % s["slot"])
                continue
        if kind not in RELATIONS and kind not in ("天觉召唤", "书灵"):
            warnings.append("%d 号格的关联类型 %s 未知，未建立关联" % (s["slot"], s["link_type"]))
            continue
        owner = placed[s["pet"]["instance_id"]]
        linked = placed.get(s["link_pet"]["instance_id"])
        if linked is None:                    # 与主体同格的关联精灵（神使）
            link_slot = s["link_pet"].get("slot") if s["link_pet"].get("unowned") else s["slot"]
            linked, detail = build_one(s["link_pet"], link_slot if link_slot is not None else s["slot"])
            if linked is None:
                s["link_pet"] = None         # 模板不可用：退回旧行为（不建立关联）
                continue
            units.append(linked)
            placed[s["link_pet"]["instance_id"]] = linked
            take_progression(s["link_pet"], linked, detail)
            if panel_info is not None:
                panel_info[s["link_pet"]["instance_id"]] = detail
        if not attach_carry(src, owner, linked, kind):
            units.remove(linked)
    # 战报 uid 对号（Phase 2 修复 1）：对号器在装配前建一次，我方 cppl 天觉与敌方伴生共用，
    # 避免同一只战报单位被分配两次；`report_units=None` 时为 None，后续全部跳过（零行为变化）。
    carry_matcher = (_ReportCarryMatcher(src, report_units, units + list(lineup.get("units") or ()))
                     if report_units is not None else None)
    _restore_cppl_carries(src, placed, pet_of_instance, units, progressions, warnings,
                          report_units=report_units, matcher=carry_matcher)
    battle_scene = _scene(scene)
    # 第一遍只改属性并记 cast（defer_plugins），第二遍等敌我单位合并、装配完 base_race_id 后统一挂。
    formation_result = _apply_formation_code(src, code, decoded, units, warnings, scene=battle_scene,
                                             defer_plugins=True)
    sc_part = decoded.get("sc") or {}
    hero_sid = formation_result["formation_code"]["hero_skill"]
    enemy = [copy.deepcopy(u) for u in lineup["units"]]
    for unit in enemy:
        if "element" not in unit:
            unit["element"] = _dictionary_element(src, unit.get("race_id"))
    # 敌方伴生/天觉召唤（以及阵型代码里显式写的天觉）也要对号：敌方单位这里是深拷贝，
    # 必须在对号之后再交给 _assemble，否则进度编码会挂在旧 uid 上。
    if carry_matcher is not None:
        _remap_report_carries(carry_matcher, units + enemy, progressions)
        if carry_matcher.applied:
            warnings.append("战报 uid 对号：%d 个天觉/伴生单位改用战报 uid（%s）"
                            % (len(carry_matcher.applied),
                               "、".join("%s→%s" % (item["from"], item["uid"])
                                         for item in carry_matcher.applied[:6])))
    arena_adjust_sources = _arena_adjust_plugins(src, units + enemy, battle_scene, warnings)
    assembled = _assemble(src, units + enemy, entry_ids, handler_races, progressions, plugins)
    # 第二遍：我方阵型代码 + 外部（PVP 右阵 tsd）的 cast 一起挂；此时敌我双方第一遍都已完成。
    _mount_element_plugins(src, units + enemy,
                           list(formation_result.get("element_casts") or ()) + list(element_casts),
                           warnings)
    # 英雄技「技能效果」（第 3 批 H1）：我方用阵型代码选中的技能号，敌方用对手阵容消息 cf.hs
    # （`lineup_from_opponent` 已存进敌方阵容的 hero 条目）。拿不到敌方英雄技号时只留摘要为空，不猜。
    hero_sources, hero_unmodeled = {}, {}
    own_info = _add_hero_skill_effects(formation_result["formation_code"].get("hero_skill"),
                                       units, team=0, src=src, warnings=warnings)
    _record_hero_skill(own_info, hero_sources, hero_unmodeled, 0)
    enemy_hero = lineup.get("hero") if isinstance(lineup.get("hero"), dict) else None
    enemy_info = _add_hero_skill_effects((enemy_hero or {}).get("skill_id"),
                                         enemy, team=1, src=src, warnings=warnings)
    _record_hero_skill(enemy_info, hero_sources, hero_unmodeled, 1)
    _infer_active_psychics(units + enemy, battle_scene, warnings)
    unmodeled = dict(assembled)
    unmodeled.update(hero_unmodeled)
    _record_formation_unmodeled(unmodeled, formation_result["unmodeled"])
    handler_aliases = list(getattr(assembled, "handler_aliases", ()))
    power_max_sources = dict(getattr(assembled, "power_max", {}))
    battle_scene["restraint"] = src.get("restraint")
    sources = {"kind": "formation_code", "formation_index": decoded.get("i"), "extra": sc_part.get("p"),
               "element_skills": formation_result["element_skills"],
               "formation_code": formation_result["formation_code"],
               "arena_adjust": arena_adjust_sources,
               "enemy": copy.deepcopy(lineup.get("sources", {})), "unmodeled": unmodeled,
               "handler_aliases": handler_aliases, "power_max": power_max_sources}
    if carry_matcher is not None and carry_matcher.applied:
        # 战报 uid 对号明细（Phase 2 修复 1）：报告与诊断可逐条核对「哪只从哪个编号换成哪个」
        sources["report_uid_remap"] = [dict(item) for item in carry_matcher.applied]
    if hero_sources:
        sources["hero_skill"] = hero_sources
    if unowned_degraded:
        # 未拥有降级装配的结构化记录（SIM-2）：报告与 pvp_calibration 诊断按它单列
        sources["unowned_degraded"] = unowned_degraded
    return {"version": 1, "units": units + enemy,
            "heroes": {"0": hero_entry(src, hero_sid), "1": copy.deepcopy(lineup.get("hero"))},
            "scene": battle_scene, "sources": sources}, warnings


_UNIT_PLUGIN = re.compile(r"^(\d+:\d+)=(-?)(.+)$")


def parse_unit_plugin(text):
    """「单位UID=插件ID」加插件，「单位UID=-插件ID」去掉插件；UID 形如 1:3264（阵营:单位ID）。"""
    m = _UNIT_PLUGIN.match(str(text).replace(" ", ""))
    if not m or not m.group(3).strip("-"):
        raise ValueError("单位插件写法应为 阵营:单位ID=插件ID（去掉写成 =-插件ID）：%s" % text)
    return {"uid": m.group(1), "op": "remove" if m.group(2) else "add", "plugin": m.group(3)}


def _plugin_id(item):
    return item.get("id") if isinstance(item, dict) else item


def apply_unit_plugins(inp, specs, library):
    """按 parse_unit_plugin 的结果给单位加/去插件（试用界面手动改的星神、星轮等抓包拿不到，由用户提供）。

    单位不存在、插件库里没有要加的插件、要去的插件没挂、要加的插件已经挂了，都直接报错，
    不静默跳过；只加面板的星神不是插件，不能用这种方式改。改动记在 sources.unit_plugins。
    """
    units = {unit["uid"]: unit for unit in carried_units(inp.get("units") or [])}
    for owner in inp.get("units") or []:
        if isinstance(owner.get("book_spec"), dict):
            units[owner["book_spec"]["uid"]] = owner["book_spec"]
    for spec in specs:
        unit = units.get(spec["uid"])
        if unit is None:
            raise ValueError("战斗输入里没有单位 %s（可用：%s）" % (spec["uid"], "、".join(units)))
        plugins = unit.setdefault("plugins", [])
        ids = [_plugin_id(item) for item in plugins]
        if spec["op"] == "add":
            if spec["plugin"] not in library:
                raise ValueError("插件库里没有 %s（只加面板的星神不是插件）" % spec["plugin"])
            if spec["plugin"] in ids:
                raise ValueError("单位 %s 已经挂了 %s" % (spec["uid"], spec["plugin"]))
            plugins.append(spec["plugin"])
        else:
            if spec["plugin"] not in ids:
                raise ValueError("单位 %s 没有挂插件 %s（现有：%s）"
                                 % (spec["uid"], spec["plugin"], "、".join(map(str, ids)) or "无"))
            plugins.pop(ids.index(spec["plugin"]))
    inp.setdefault("sources", {})["unit_plugins"] = list(specs)
    return inp


_UNIT_TEMPLATE = re.compile(r"^(\d+:\d+)=(\d+)$")
# 试用养成模板识别/命令行指定只支持这些已实现模板（模板 1/4/7 的列语义已查清但面板来源未建模，见报告）
SUPPORTED_TRIAL_TEMPLATES = (2, 3, 5)


def parse_unit_template(text):
    """「阵营:单位ID=模板号」→ {uid, template}；只接受已实现的模板 2/3/5。"""
    match = _UNIT_TEMPLATE.match(str(text).replace(" ", ""))
    if not match:
        raise ValueError("单位养成模板写法应为 阵营:单位ID=模板号：%s" % text)
    template = int(match.group(2))
    if template not in SUPPORTED_TRIAL_TEMPLATES:
        raise ValueError("暂不支持养成模板 %d（目前支持 %s）：%s"
                         % (template, "、".join(str(x) for x in SUPPORTED_TRIAL_TEMPLATES), text))
    return {"uid": match.group(1), "template": template}


_UNIT_PANEL = re.compile(r"^(\d+:\d+)=(.+)$")


def parse_unit_panel(text):
    """解析「阵营:单位ID=字段=数值,...」面板覆盖项。"""
    raw = str(text)
    normalized = re.sub(r"\s+", "", raw)
    match = _UNIT_PANEL.match(normalized)
    if not match:
        raise ValueError("单位面板写法应为 阵营:单位ID=字段=数值,字段=数值,...：%s" % text)
    panel = {}
    for item in match.group(2).split(","):
        pair = item.split("=")
        if len(pair) != 2 or not pair[0] or not pair[1]:
            raise ValueError("单位面板写法应为 阵营:单位ID=字段=数值,字段=数值,...：%s" % text)
        key, raw_value = pair
        if key not in PANEL_KEYS:
            raise ValueError("未知面板字段 %s，合法字段：%s" % (key, "、".join(PANEL_KEYS)))
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            raise ValueError("面板字段 %s 的数值无法解析：%s" % (key, raw_value))
        if not math.isfinite(value):
            raise ValueError("面板字段 %s 的数值必须是有限数值：%s" % (key, raw_value))
        if value < 0:
            raise ValueError("面板字段 %s 不能为负数：%s" % (key, raw_value))
        panel[key] = int(value) if value.is_integer() else value
    return {"uid": match.group(1), "panel": panel}


def apply_unit_panels(inp, specs):
    """按 parse_unit_panel 的结果覆盖单位面板；原面板缺失时未指定字段补零。"""
    units = {unit["uid"]: unit for unit in inp.get("units") or []}
    for spec in specs:
        unit = units.get(spec["uid"])
        if unit is None:
            raise ValueError("战斗输入里没有单位 %s（可用：%s）" % (spec["uid"], "、".join(units)))
        panel = unit.get("panel")
        if panel is None:
            panel = dict((key, 0) for key in PANEL_KEYS)
            unit["panel"] = panel
        panel.update(spec["panel"])
    inp.setdefault("sources", {})["unit_panels"] = list(specs)
    return inp
