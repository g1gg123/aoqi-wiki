"""把官方资源、背包导出和战报拼成开战初始化的预期值。

敌方：关卡布阵 ConfigureFormationDefines.FORMATION_DATAS[阵型ID] → 每只精灵的 strengthenId（养成模板）
      → IdealProductionContents.PET_CONFIGS[模板键] 的配方 → 面板；再叠加布阵 buff、天命技、英雄技。
我方：背包导出的最终面板（已含养成，不能重复叠加），再叠加天命技、英雄技。
"""
import json
import logging
import re

from aoqi_client.avm import evaluate_cinit
from aoqi_client.extract import (_classes, create_param_names, extract_almighty, extract_buffer_catalog,
                                 extract_carry_rows, extract_entries, extract_job_types, extract_pets,
                                 extract_restraint, extract_skill_desc, extract_skill_execute,
                                 extract_skills)
from aoqi_client.forms import load_form_conf
from aoqi_client.lingchu import clean_desc
from aoqi_client.panel import (PanelError, compute_panel, panel_from_codes, parse_base_stats,
                               progression_props, sacred_plans, sacred_props, template_codes, template_key)
from aoqi_client.progconfig import load_config
from aoqi_client import provenance as provenance_mod
from aoqi_client.swf import binary_blobs

from .initial import (COMPANION_NAMES, companion_hp_rate, hero_bonus, initial_state, legend_hp_rate,
                      parse_stage_buffs)

KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate", "battleconfig",
        "petbadgeservice", "astrolabeservice", "stargodservice", "sacredequipmentservice",
        "petdataservice", "idealpetservice", "configureformation", "formationservice",
        "multipleformpet", "arenav3service", "qualifyingcompetitionservice")
PETDATA_XML = "mmo.pet.dataservice.PetDataService__xmlClass"
_LOG = logging.getLogger(__name__)


def class_constants(swf_bytes, name):
    for abc, cname, cl in _classes(swf_bytes):
        if cname == name:
            return evaluate_cinit(abc, cl["cinit"])
    raise PanelError("资源中没有找到类 %s" % name)


def _optional_table(files, key, extractor, label, notes=None):
    """可选配置表：资源缺失或解析失败时明确诊断并返回 None，不静默当作已生效。

    notes 传入列表时追加一条 {status, reason}，供来源清单记录提取状态（规格 E1）。
    """
    if key not in files:
        _LOG.warning("%s 资源缺失（%s），该项未装配", label, key)
        if notes is not None:
            notes.append({"status": "资源缺失", "reason": "%s 资源缺失" % key})
        return None
    try:
        table = extractor(files[key])
        if notes is not None:
            notes.append({"status": "已提取", "reason": None, "rows": len(table)})
        return table
    except Exception as exc:                                   # noqa: BLE001
        _LOG.warning("%s 解析失败，该项未装配：%s", label, exc)
        if notes is not None:
            notes.append({"status": "解析失败", "reason": str(exc)})
        return None


def _arena_adjust_sources(files):
    """解析竞技场精灵平衡表；这是可选资源，缺失或解析失败时不影响其他来源。"""
    if "arenav3service" not in files:
        _LOG.warning("竞技场精灵平衡资源缺失，相关调整未装配")
        return []
    try:
        rows = class_constants(files["arenav3service"], "ArenaV3PetAdjustConfig")["PET_ADJUST_CONFIG"]
        if not isinstance(rows, list):
            raise PanelError("PET_ADJUST_CONFIG 不是列表")
        out = []
        for row in rows:
            if not isinstance(row, dict):
                raise PanelError("PET_ADJUST_CONFIG 中存在无效档位")
            name = str(row.get("tabName") or "")
            desc = str(row.get("tabDesc") or "")
            match = re.search(r"(\d+)万点", desc)
            value = None
            if match and "降低" in desc:
                value = -int(match.group(1)) * 10000
            elif match and "提升" in desc:
                value = int(match.group(1)) * 10000

            def pet_ids(raw):
                if raw in (None, ""):
                    return []
                values = raw if isinstance(raw, list) else str(raw).split("#")
                return [int(item) for item in values if str(item).strip()]

            out.append({"name": name, "desc": desc, "attack": pet_ids(row.get("attackPetIds")),
                        "defend": pet_ids(row.get("defendPetIds")), "value": value})
        return out
    except Exception as exc:
        _LOG.warning("竞技场精灵平衡资源解析失败，相关调整未装配：%s", exc)
        return []


def carry_from_rows(carry_rows, dictionary):
    """CarryConfigXML 行 + 图鉴 → `src["carry"]`（规格 2026-10-09 第三节）；没有表时返回 None。"""
    from .carry import build_carry

    return build_carry(carry_rows, dictionary)


def extract_formation_affixes(formationservice_swf, constants=None):
    """formationservice SWF → 阵型加成表 `{档位: {id, name, desc}}`（规格 2026-10-18 第三节）。

    来源是类常量 `FormationAffixAttributeConfig.defines`（10 个 Call，`args == [id, name, desc]`）；
    结构不认识时抛 `PanelError`，由 `_optional_table` 记 warning 并让表取 None。
    """
    from .arena_config import parse_formation_affixes

    define = (constants or class_constants)(formationservice_swf, "FormationAffixAttributeConfig")
    defines = define.get("defines") if isinstance(define, dict) else None
    if not isinstance(defines, (list, tuple)):
        raise PanelError("FormationAffixAttributeConfig.defines 不是列表")
    return parse_formation_affixes(defines)


def extract_qc_buffs(qualifying_swf, constants=None):
    """qualifyingcompetitionservice SWF → 排位防御之力表 `{id: {id, name, desc, handler}}`。

    来源是类常量 `QCBuffConfig.BUFF_DETAIL`（普通对象列表，规格 2026-10-26 第 6.1 节）；
    结构不认识时抛 `PanelError`，由 `_optional_table` 记 warning 并让表取 None。
    """
    from .arena_config import parse_qc_buffs

    define = (constants or class_constants)(qualifying_swf, "QCBuffConfig")
    rows = define.get("BUFF_DETAIL") if isinstance(define, dict) else None
    if not isinstance(rows, (list, tuple)):
        raise PanelError("QCBuffConfig.BUFF_DETAIL 不是列表")
    return parse_qc_buffs(rows)


def load_sources(files, provenance=None):
    """files 为 resources.fetch_all(keys=KEYS) 的结果（或同结构的离线字典）。

    provenance 为 `resources.fetch_all` 的 `Resources.provenance`（可选）：传了就把各表的
    提取状态追加进去，并在返回值里写 `src["provenance"]`，供输入 sources 与导出复用；
    不传时行为与以前一致，只是没有来源清单（旧调用者与合成 src 不受影响）。
    """
    interfaces = files["interfaces"]
    names = create_param_names(interfaces)
    dictionary = extract_pets(files["petdictionarydata"], names)
    dictionary.update(extract_pets(files["petdictionarydataupdate"], names))
    blobs = binary_blobs(files["petdataservice"])
    if PETDATA_XML not in blobs:
        raise PanelError("PetDataService 中没有精灵基础数据")
    se = files["sacredequipmentservice"]
    arena_adjust = _arena_adjust_sources(files)
    class_notes, execute_notes = [], []
    skill_class = _optional_table(files, "battleconfig", extract_skill_desc,
                                  "官方技能分类表 SkillDescConfigXML", class_notes)
    skill_execute = _optional_table(files, "battleconfig", extract_skill_execute,
                                    "技能执行返回码表 SkillExecuteXML", execute_notes)
    buffer_notes = []
    buffer_catalog = _optional_table(files, "battleconfig", extract_buffer_catalog,
                                     "官方状态表 BufferDescConfigXML/BufferConfigXML", buffer_notes)
    entries_notes = []
    # 官方词条说明表（battleconfig 内嵌 EntryConfigXML，规格 2026-10-19 第 2 节）：
    # {词条名: {"desc", "type"}}；可选表，缺表或解析失败时为空表（前端按「词条表不可用」降级，不伪造说明）
    entries = _optional_table(files, "battleconfig", extract_entries,
                              "官方词条说明 EntryConfigXML", entries_notes)
    skills = extract_skills(files["battleconfig"])
    job_notes, carry_notes = [], []
    job_types = _optional_table(files, "battleconfig", extract_job_types,
                                "官方职业表 JobTypeConfigXML", job_notes)
    carry_rows = _optional_table(files, "battleconfig", extract_carry_rows,
                                 "官方携带关系表 CarryConfigXML", carry_notes)
    almighty_notes = []
    almighty = _optional_table(files, "battleconfig", extract_almighty,
                              "龙尊专属技能表 AlmightyConfigXML", almighty_notes)
    transform_notes = []
    from .transform import load_transform_skills
    # 用**既有**的 `class_constants` 取 `TransformSkillConfig.DATA`（规格 2026-10-12 第 2 节）
    transform_skills = load_transform_skills(files, transform_notes, constants=class_constants)
    affix_notes = []
    # 官方阵型加成表（FormationAffixAttributeConfig.defines，规格 2026-10-18 第 3 节）；
    # 同样是可选表：资源缺失或解析失败记 warning、值为 None，不得回退写死的文字
    formation_affixes = _optional_table(files, "formationservice", extract_formation_affixes,
                                        "官方阵型加成表 FormationAffixAttributeConfig", affix_notes)
    form_notes = []
    # 官方形态表（MultipleFormPetConfig.FORM_CONF）：哪些 raceId 是同一只精灵的不同形态
    # （我自不休四形态、双生龙尊、解神、弥梦离、正理…）。可选表：缺失/解析失败时为 []。
    form_groups = _optional_table(files, "multipleformpet", load_form_conf,
                                  "官方形态表 MultipleFormPetConfig", form_notes) or []
    qc_notes = []
    # 官方排位防御之力表（QCBuffConfig.BUFF_DETAIL，规格 2026-10-26 第 6.1 节）；
    # 可选表：资源缺失或解析失败记 warning、值为 None，不得回退写死的文字
    qc_buffs = _optional_table(files, "qualifyingcompetitionservice", extract_qc_buffs,
                               "官方排位防御之力表 QCBuffConfig", qc_notes)
    tables = [
        provenance_mod.table_record("PetDictionaryDataItem", "已提取",
                                    resource_key="petdictionarydata+petdictionarydataupdate",
                                    rows=len(dictionary)),
        provenance_mod.table_record("SkillConfigSimple*.MAP", "已提取",
                                    resource_key="battleconfig", rows=len(skills)),
        provenance_mod.table_record("JobTypeConfigXML", job_notes[0]["status"] if job_notes
                                    else "未读取", symbol="mmo.battleconfig.data.JobTypeConfigXML__xmlClass",
                                    resource_key="battleconfig",
                                    rows=(job_notes[0].get("rows") if job_notes else None),
                                    note=(job_notes[0].get("reason") if job_notes else None)),
        provenance_mod.table_record("CarryConfigXML", carry_notes[0]["status"] if carry_notes
                                    else "未读取", symbol="mmo.battleconfig.data.CarryConfigXML__xmlClass",
                                    resource_key="battleconfig",
                                    rows=(carry_notes[0].get("rows") if carry_notes else None),
                                    note=(carry_notes[0].get("reason") if carry_notes else None)),
        provenance_mod.table_record("SkillDescConfigXML", class_notes[0]["status"] if class_notes
                                    else "未读取", symbol="mmo.battleconfig.data.SkillDescConfigXML__xmlClass",
                                    resource_key="battleconfig",
                                    rows=(class_notes[0].get("rows") if class_notes else None),
                                    note=(class_notes[0].get("reason") if class_notes else None)),
        provenance_mod.table_record("SkillExecuteXML", execute_notes[0]["status"] if execute_notes
                                    else "未读取", symbol="mmo.battleconfig.data.SkillExecuteXML__xmlClass",
                                    resource_key="battleconfig",
                                    rows=(execute_notes[0].get("rows") if execute_notes else None),
                                    note=(execute_notes[0].get("reason") if execute_notes else None)),
    ]
    snapshot = None
    tables.append(provenance_mod.table_record("AlmightyConfigXML", almighty_notes[0]["status"] if almighty_notes
                    else "未读取", symbol="mmo.battleconfig.data.AlmightyConfigXML__xmlClass",
                    resource_key="battleconfig", rows=(almighty_notes[0].get("rows") if almighty_notes else None),
                    note=(almighty_notes[0].get("reason") if almighty_notes else None)))
    tables.append(provenance_mod.table_record("TransformSkillConfig", transform_notes[0]["status"] if transform_notes
                    else "未读取", symbol="TransformSkillConfig",
                    resource_key="formationservice",
                    rows=(transform_notes[0].get("rows") if transform_notes else None),
                    note=(transform_notes[0].get("reason") if transform_notes else None)))
    tables.append(provenance_mod.table_record("BufferDescConfigXML/BufferConfigXML",
                    buffer_notes[0]["status"] if buffer_notes
                    else "未读取", symbol="mmo.battleconfig.data.BufferDescConfigXML__xmlClass+BufferConfigXML__xmlClass",
                    resource_key="battleconfig",
                    rows=(buffer_notes[0].get("rows") if buffer_notes else None),
                    note=(buffer_notes[0].get("reason") if buffer_notes else None)))
    tables.append(provenance_mod.table_record("FormationAffixAttributeConfig", affix_notes[0]["status"] if affix_notes
                    else "未读取", symbol="FormationAffixAttributeConfig",
                    resource_key="formationservice",
                    rows=(affix_notes[0].get("rows") if affix_notes else None),
                    note=(affix_notes[0].get("reason") if affix_notes else None)))
    tables.append(provenance_mod.table_record("MultipleFormPetConfig", form_notes[0]["status"] if form_notes
                    else "未读取", symbol="MultipleFormPetConfig",
                    resource_key="multipleformpet",
                    rows=(form_notes[0].get("rows") if form_notes else None),
                    note=(form_notes[0].get("reason") if form_notes else None)))
    tables.append(provenance_mod.table_record("QCBuffConfig", qc_notes[0]["status"] if qc_notes
                    else "未读取", symbol="QCBuffConfig",
                    resource_key="qualifyingcompetitionservice",
                    rows=(qc_notes[0].get("rows") if qc_notes else None),
                    note=(qc_notes[0].get("reason") if qc_notes else None)))
    tables.append(provenance_mod.table_record("EntryConfigXML", entries_notes[0]["status"] if entries_notes
                    else "未读取", symbol="mmo.battleconfig.data.EntryConfigXML__xmlClass",
                    resource_key="battleconfig",
                    rows=(entries_notes[0].get("rows") if entries_notes else None),
                    note=(entries_notes[0].get("reason") if entries_notes else None)))
    power_notes = []
    # 图鉴极限战斗力（养成模板 2）的查表数据（规格 2026-10-27 第 3.2 节）：可选表，
    # 资源缺失或解析失败时值为 None（按战力选人的规则退回原回退逻辑），不影响其他来源
    try:
        from .power_max import build_power_tables

        power_tables = build_power_tables(files)
        power_notes.append({"status": "已提取", "reason": None,
                            "rows": len(power_tables.get("basic") or {})})
    except Exception as exc:                                   # noqa: BLE001 - 可选表，失败不影响整体
        _LOG.warning("图鉴极限战斗力表解析失败，按战力选人的规则退回原回退逻辑：%s", exc)
        power_notes.append({"status": "解析失败", "reason": str(exc)})
        power_tables = None
    tables.append(provenance_mod.table_record(
        "Sgsv3Config/PetBadgeConfig/BasicZhanDouLi", power_notes[0]["status"],
        symbol="Sgsv3Config+PetBadgeConfig+PetDataService__xmlClass",
        resource_key="stargodservice+petbadgeservice+petdataservice",
        rows=power_notes[0].get("rows"), note=power_notes[0].get("reason")))
    if provenance is not None:
        snapshot = dict(provenance)
        snapshot["tables"] = list(snapshot.get("tables") or []) + tables
    dictionary_by_id = {str(p.get("raceId") or k): p for k, p in dictionary.items()}
    try:
        from aoqi_client.summon import build_atlas, load_power_coeffs

        summon_atlas = build_atlas(load_power_coeffs(files["petdataservice"]), dictionary_by_id)
    except Exception as exc:                                   # noqa: BLE001 - 召唤表是可选来源
        _LOG.warning("召唤契约表 SummonConfig.POWER_COEFFS 解析失败，契约合法性检查将跳过：%s", exc)
        summon_atlas = None
    return {
        "dictionary": dictionary_by_id,
        # 图鉴极限战斗力（养成模板 2）的查表数据（规格 2026-10-27 第 3.2 节）：
        # {"basic", "stargod", "badge", "badge_head", "star_plans", "stage_plans", "notes"}；
        # 缺表时为 None（按战力选人的规则退回原回退逻辑，不按 0 或猜测值顶上）
        "power_tables": power_tables,
        "skills": skills,
        # 官方职业表（JobTypeConfigXML）：职业名称与物魔类型的唯一来源；缺表时为 None
        "job_types": job_types,
        # 官方携带关系（CarryConfigXML，规格 2026-10-09 第三节）；缺表时为 None（表示「无法确认」）
        "carry": carry_from_rows(carry_rows, dictionary_by_id),
        "almighty": almighty,
        # 官方转换技配置（TransformSkillConfig，规格 2026-10-12 第 2 节）：
        # {技能号: {id, name, desc, type, effects, attributes}}；缺表时为 None（不得回退写死的表）
        "transform_skills": transform_skills,
        # 官方阵型加成表（FormationAffixAttributeConfig.defines，规格 2026-10-18 第 3 节）：
        # {档位(int): {id, name, desc}}；缺表时为 None（不得回退写死的文字）
        "formation_affixes": formation_affixes,
        # 官方形态表（MultipleFormPetConfig.FORM_CONF）：[[raceId, ...], ...]，
        # 同组 raceId 是同一只精灵的不同形态（布阵页选形态、同组按同一本体去重）；缺表时为 []
        "form_groups": form_groups,
        # 官方排位防御之力表（QCBuffConfig.BUFF_DETAIL，规格 2026-10-26 第 6.1 节）：
        # {id(int): {id, name, desc, handler}}；缺表时为 None（不得回退写死的文字）
        "qc_buffs": qc_buffs,
        # 召唤契约表 SummonConfig.POWER_COEFFS（{summoners: {主人本体: {契约本体: 系数}}}）
        "summon_coeffs": summon_atlas,
        "restraint": extract_restraint(files["battleconfig"]),
        # 官方技能分类（SkillDescConfigXML 六字段）；缺表时为 None，调用方回退旧启发式并记来源
        "skill_class": skill_class,
        # 服务器技能执行返回码（SkillExecuteXML，解释战报 rl[].ses）；缺表时为 None
        "skill_execute": skill_execute,
        # 官方状态表（BufferDescConfigXML/BufferConfigXML 合并字典，规格 2026-10-14 第 4.3 节）；缺表时为 None
        "buffer_catalog": buffer_catalog,
        # 官方词条说明表 EntryConfigXML（{词条名: {desc, type}}，规格 2026-10-19 第 2 节）；
        # 缺表或解析失败时为空表（调用方据此写「官方词条表不可用」，不伪造说明）
        "entries": entries or {},
        # 配置来源清单（schema/版本依据/指纹/表提取状态）；没有传入 provenance 时为 None
        "provenance": snapshot,
        "cfg": load_config(files),
        "base": parse_base_stats(blobs[PETDATA_XML].decode("utf-8", "replace"),
                                 class_constants(interfaces, "PetDataBaseStats")["PROPS"]),
        "gift_names": class_constants(interfaces, "PetGift")["PROPS"],
        "equip_names": class_constants(interfaces, "EquipmentEffectPropertType")["NAMES"],
        "star_plans": sacred_plans(class_constants(se, "SE_StarUpgradeConfig")["UPDAGE_STAR_UPGRADE_PLANS"]),
        "stage_plans": sacred_plans(class_constants(se, "SE_StageUpgradeConfig")["UPDAGE_STAGE_UPGRADE_PLANS"]),
        "ideals": class_constants(files["idealpetservice"], "IdealProductionContents"),
        "formations": class_constants(files["configureformation"], "ConfigureFormationDefines")["FORMATION_DATAS"],
        "arena_adjust": arena_adjust,
    }


def _skill_desc(src, sid):
    item = src["skills"].get(str(sid)) if sid not in (None, "", 0, "0") else None
    return clean_desc(item["desc"]) if item else ""


def _legend(src, race_id):
    pet = src["dictionary"].get(str(race_id)) or {}
    sid = pet.get("legendSkillNo")
    return sid, legend_hp_rate(_skill_desc(src, sid))


def panel_from_codes_compat(codes, base, src):
    """兼容星迹等无源兽神觉（sacred=''）模板配方：无神觉时源兽装备加成按 0 计。

    这是 `panel_from_codes` 的唯一兼容入口：`template_panel` / `trial_template_panel` 与
    `lineup._rebuild_panel` 都必须走这里，避免「模板面板能算、布阵重算又抛 PanelError」。
    """
    if not str(codes.get("sacred") or "").strip():
        props, warnings = progression_props(codes["stargod"], codes["badge"], codes["astrolabe"], src["cfg"])
        equip = {name: 0.0 for name in src.get("equip_names") or ()}
        panel = compute_panel(codes["level"], base["growth"], base["stats"], codes["gifts"], equip, props)
        return panel, warnings
    return panel_from_codes(codes, base, src["cfg"], src.get("star_plans"), src.get("stage_plans"),
                            src.get("equip_names"))


# 兼容 r28 文档/外部脚本对旧私有名的引用；新代码统一调用公开名。
_panel_from_codes_compat = panel_from_codes_compat


def _int_value(value):
    """图鉴字段宽松转整数；缺失、布尔、空串与非数字返回 None（不把缺失当成 0）。"""
    if value is None or isinstance(value, bool) or value == "":
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text.split(",")[0])
    except (TypeError, ValueError):
        try:
            return int(float(text.split(",")[0]))
        except (TypeError, ValueError):
            return None


def dictionary_max_vigour(src, race_id):
    """图鉴 `ultSuperSkillNo` → 目标自身满气势（150/100/None）。

    客户端 `PetDictionaryDataItem.maxPower` 的 getter 是
    `ultSuperSkillNo > 0 ? 150 : 100`；字段本身存在且为 0 时就是 100 档，不能拿本体覆盖。
    只有皮肤记录**缺失该字段**（None/空串）时才沿 `groupRaceId` 找本体，和客户端读同一条记录
    的语义保持一致；字段显式为 0 不回溯，避免把 100 档皮肤误升级成 150。
    """
    dictionary = (src or {}).get("dictionary") or {}
    race = _int_value(race_id)
    seen = set()
    while race is not None and race not in seen:
        seen.add(race)
        pet = dictionary.get(str(race)) or dictionary.get(race)
        if not isinstance(pet, dict):
            return None
        if "ultSuperSkillNo" in pet and pet.get("ultSuperSkillNo") not in (None, ""):
            return 150 if (_int_value(pet.get("ultSuperSkillNo")) or 0) > 0 else 100
        group = _int_value(pet.get("groupRaceId"))
        if group in (None, 0) or group == race:
            return None
        race = group
    return None


def fill_max_vigour(src, units):
    """给缺少显式 `max_vigour` 的单位补 150 档（100 档保持不设，由引擎回退 100）。

    只补 `ultSuperSkillNo > 0` 的单位；显式值优先（重放/手工输入可以覆盖图鉴推导）。
    """
    for unit in units:
        if not isinstance(unit, dict) or unit.get("max_vigour") is not None:
            continue
        value = dictionary_max_vigour(src, unit.get("race_id"))
        if value == 150:
            unit["max_vigour"] = 150


def template_panel(src, race_id, strengthen_id=5, wildcard_converted=True):
    """按精灵养成模板计算面板，并返回模板键、编码和属性解析警告。

    wildcard_converted 见 template_codes：精灵试用传 False（万变金星不变成推荐星神）。
    """
    race = int(race_id)
    key = template_key(race, src["dictionary"])
    recipe = (src.get("ideals") or {}).get("PET_CONFIGS", {}).get(key)
    if recipe is None:
        return {"race_id": race, "template_key": key, "template_id": strengthen_id,
                "codes": None, "panel": None,
                "warnings": ["raceId %s（模板键 %s）没有养成模板配方" % (race, key)]}
    codes = template_codes(recipe, strengthen_id, src["gift_names"], wildcard_converted)
    if race not in src["base"]:
        return {"race_id": race, "template_key": key, "template_id": strengthen_id,
                "codes": codes, "panel": None, "warnings": ["raceId %s 没有基础数据" % race]}
    panel, warnings = panel_from_codes_compat(codes, src["base"][race], src)
    return {"race_id": race, "template_key": key, "template_id": strengthen_id,
            "codes": codes, "panel": panel, "warnings": warnings}


# 试用模式逐只识别养成模板的尝试顺序（模板 2 与 5 在「万变金星不转换」口径下常常完全相同，按 5→3→2 优先）
TRIAL_TEMPLATE_ORDER = (5, 3, 2)
TRIAL_TEMPLATE_NOTE = ("依次试模板 5、3、2；允许的差值是 0 或正好等于本方英雄技的生命定值；"
                       "都不命中时仍用模板 5")


def trial_template_panel(src, race, template_id, drop_stargod=None):
    """试用单位按指定模板算面板：与既有试用口径一致，万变金星不转换（wildcard_converted=False）。

    drop_stargod 是模板星神编码里的一段（如 "70:8"）：试用时手动卸下的那颗星神，去掉后重算面板。
    """
    info = template_panel(src, race, template_id, wildcard_converted=False)
    if not drop_stargod or not info.get("codes"):
        return info
    codes = dict(info["codes"])
    parts = [part for part in (codes.get("stargod") or "").split("#") if part]
    if drop_stargod not in parts:
        raise PanelError("模板 %s 的星神里没有 %s" % (template_id, drop_stargod))
    parts.remove(drop_stargod)
    codes["stargod"] = "#".join(parts)
    race = int(race)
    panel, warnings = panel_from_codes_compat(codes, src["base"][race], src)
    return dict(info, codes=codes, panel=panel, warnings=warnings, drop_stargod=drop_stargod)


def _stargod_name(src, part):
    """星神编码段 "70:8" → 星神名（查不到退回编码段本身）。"""
    try:
        entry = src["cfg"].stargod[int(part.split(":")[0])]
        return entry.get("name") or part
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return part


def trial_initial_max_hp(src, panel, legend_rate=0.0, hero_hp=0, hero_stats=0, super_hp=0, book_rate=0.0):
    """按 `fill_initial`/`initial.py` 同一套开战公式，由面板算单个单位的开战生命上限。

    顺序沿用 initial.initial_state：书灵 → 关卡（试用没有）→ 天命技 → 英雄技定值+超级英雄定值 →
    面板防暴率 ≥200% 时 ×1.25（向下取整）。**例外**：超级英雄（7580）的 5 万定值按实测加在
    ×1.25 之后（e8 敌阵 7532：5,057,898 + 50,000 = 5,107,898，而不是 (4,046,319+50,000)×1.25）；
    英雄技定值仍在 ×1.25 之前（同场 7532 我方：floor((4,046,319+50,000)×1.25) = 5,120,398）。
    hero_stats 只影响四项超属性，对生命上限无影响，这里仍然传入以保持与 fill_initial 同一口径。
    返回 int；面板缺少生命字段时返回 None。
    """
    if not isinstance(panel, dict) or not panel.get("生命"):
        return None
    state = initial_state(panel, 0.0, legend_rate, int(hero_hp or 0), int(hero_stats or 0),
                          book_rate=book_rate)
    return int(state["max_hp"]) + int(super_hp or 0)


def detect_trial_template(src, race, reported_max_hp, initial_ctx=None):
    """试用单位按开战生命上限逐只识别养成模板 → `{"template", "basis", "candidates"}`。

    E 系列（2026-10-21）：试用时每只精灵的养成模板不全是模板 5（战报逐只核对见
    `docs/research/2026-10-21-E系列试用结论与修复规格.md` 第三节 A）。依次试 TRIAL_TEMPLATE_ORDER
    里的模板，用与 fill_initial 同一套开战公式算出开战生命上限与战报值比：
    - 差值 0 → 命中；差值正好等于本方英雄技的生命定值 → 命中（basis 注明）；
    - 战报当前生命与生命上限不同时（上限被开战效果单独提高过，例如 e5 6567 面板 4,179,173 /
      上限 5,223,966 = 面板 ×1.25），max_hp 都不中时再拿当前生命比一次；
    - 多个命中按 5→3→2 的顺序取第一个；都不命中时仍用模板 5。
    initial_ctx 可选键：legend_rate、hero_hp、hero_stats、super_hp、book_rate、reported_hp。
    `candidates` 是 {模板号字符串: 该模板算出的开战生命上限}，供写报告与 warning。
    """
    ctx = dict(initial_ctx or {})
    candidates = {}
    for template_id in TRIAL_TEMPLATE_ORDER:
        try:
            panel = trial_template_panel(src, race, template_id)["panel"]
        except (KeyError, PanelError, TypeError, ValueError):
            panel = None
        value = trial_initial_max_hp(src, panel, ctx.get("legend_rate", 0.0), ctx.get("hero_hp", 0),
                                     ctx.get("hero_stats", 0), ctx.get("super_hp", 0),
                                     ctx.get("book_rate", 0.0))
        candidates[str(template_id)] = value
    allowed = {0}
    hero_hp = int(ctx.get("hero_hp") or 0)
    # 英雄技的生命定值与超级英雄（7580）的生命定值都是开战公式外加的整份定值；比对时允许它们的
    # 正负差（口径不统一时也能识别，例如灵盾 100% 基础生命按面板算、不含这两份定值）。
    super_hp = int(ctx.get("super_hp") or 0)
    for amount in (hero_hp, super_hp, hero_hp + super_hp):
        if amount:
            allowed.update((amount, -amount))
    reported = _number(reported_max_hp)
    for template_id in TRIAL_TEMPLATE_ORDER:
        value = candidates[str(template_id)]
        if value is None or reported is None:
            continue
        delta = reported - value
        if delta == 0:
            return {"template": template_id, "basis": "开战生命一致", "candidates": candidates}
        if delta in allowed:
            return {"template": template_id, "basis": "开战生命一致（含英雄技定值）",
                    "candidates": candidates}
    reported_hp = _number(ctx.get("reported_hp"))
    if reported_hp is not None and reported_hp != reported:
        for template_id in TRIAL_TEMPLATE_ORDER:
            value = candidates[str(template_id)]
            if value is not None and reported_hp - value in allowed:
                return {"template": template_id, "basis": "开战当前生命一致", "candidates": candidates}
    # 都不中时再试「某个模板卸下 1 颗星神」（用户试用时会手动卸星神；10-21 的 7580/7560 是模板 3
    # 卸下神圣命魂，开战生命逐位相等）。只在结果唯一时采用，多种卸法都能对上就不猜。
    if reported is not None:
        matches = []
        for template_id in TRIAL_TEMPLATE_ORDER:
            try:
                codes = trial_template_panel(src, race, template_id).get("codes") or {}
            except (KeyError, PanelError, TypeError, ValueError):
                continue
            for part in [p for p in (codes.get("stargod") or "").split("#") if p]:
                try:
                    panel = trial_template_panel(src, race, template_id, drop_stargod=part)["panel"]
                except (KeyError, PanelError, TypeError, ValueError):
                    continue
                value = trial_initial_max_hp(src, panel, ctx.get("legend_rate", 0.0), ctx.get("hero_hp", 0),
                                             ctx.get("hero_stats", 0), ctx.get("super_hp", 0),
                                             ctx.get("book_rate", 0.0))
                if value is not None and reported - value in allowed:
                    matches.append((template_id, part, value))
        if len(matches) == 1:
            template_id, part, _value = matches[0]
            return {"template": template_id, "drop_stargod": part, "candidates": candidates,
                    "basis": "开战生命一致（模板%s 卸下星神 %s）" % (template_id, _stargod_name(src, part))}
        if matches:
            candidates = dict(candidates, drop_matches=["模板%s 卸下 %s" % (t, _stargod_name(src, p))
                                                        for t, p, _ in matches])
    return {"template": 5, "basis": "都不符，按模板5", "candidates": candidates}


def _number(value):
    """战报数值 → int/float；缺失或非数值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def enemy_panels(src, formation_id):
    """返回 ({单位ID: 敌方单位信息}, 布阵其余字段, warnings)。"""
    formation = src["formations"].get(str(formation_id))
    if not isinstance(formation, dict):
        raise PanelError("没有阵型 %s 的布阵配置" % formation_id)
    units, warnings = {}, []
    by_id = {int(p["id"]): p for p in formation.get("pets") or [] if "id" in p}
    for pet in formation.get("pets") or []:
        race = int(pet["r"])
        template = template_panel(src, race, pet.get("strengthenId"))
        if template["codes"] is None:
            raise PanelError("raceId %s（模板键 %s）没有养成模板配方"
                             % (race, template["template_key"]))
        if template["panel"] is None:
            raise PanelError("raceId %s 没有基础数据" % race)
        key = template["template_key"]
        warnings += ["敌方 %s：%s" % (race, x) for x in template["warnings"]]
        stage, unknown = parse_stage_buffs(pet.get("buff"))
        units[int(pet["id"])] = {"race_id": race, "name": pet.get("n"), "template_key": key,
                                 "template_id": template["template_id"], "codes": template["codes"],
                                 "panel": template["panel"],
                                 "stage": stage, "unknown_buffs": unknown,
                                 "contract": {k: pet[k] for k in ("sepi", "srpi") if k in pet},
                                 "companion_race": _companion_from_formation(pet, by_id)}
    rest = {k: v for k, v in formation.items() if k != "pets"}
    return units, rest, warnings


def _companion_from_formation(pet, by_id):
    """布阵的 cepi 指向同一布阵中作为书灵的精灵 id（不上场），返回它的 raceId。"""
    other = by_id.get(int(pet["cepi"])) if pet.get("cepi") not in (None, "") else None
    return int(other["r"]) if other else None


def _companion_from_roster(raw):
    """背包原始记录：acps 是可选书灵列表，cppl 是当前选中书灵的完整数据（按 id 对应），返回其 raceId。"""
    chosen = raw.get("cppl")
    if not isinstance(chosen, dict) or chosen.get("id") in (None, ""):
        return None
    for item in raw.get("acps") or []:
        if isinstance(item, dict) and str(item.get("id")) == str(chosen["id"]):
            return int(item.get("r") or item.get("fr"))
    return None


def own_panels(src, roster):
    """背包导出 → {实例ID: 我方单位信息}。起始气势从养成编码重算（背包导出没有单独字段）。"""
    units = {}
    for p in roster.get("pets") or []:
        raw = p.get("raw") or {}
        props, _ = progression_props(raw.get("sgs"), raw.get("badge"), raw.get("astrolabe"), src["cfg"])
        panel = {"生命": p["hp"], "速度": p["speed"], "超物攻": p["super_phy_atk"], "超魔攻": p["super_mag_atk"],
                 "超物防": p["super_phy_def"], "超魔防": p["super_mag_def"], "防暴率": p.get("anti_crit") or 0.0,
                 "起始气势": props.get("起始气势", 0.0)}
        units[int(p["instance_id"])] = {"race_id": p["race_id"], "name": p.get("name"), "panel": panel,
                                        "stage": {}, "unknown_buffs": [],
                                        "companion_race": _companion_from_roster(raw)}
    return units


def apply_swaps(raw, swaps):
    """swaps: [(实例ID, 原星神片段, 新星神片段)]，返回替换后的原始记录副本（不修改输入）。"""
    out = dict(raw)
    for iid, old, new in swaps:
        if int(raw.get("id", -1)) != iid:
            continue
        parts = (out.get("sgs") or "").split("#")
        if old not in parts:
            raise PanelError("实例 %s 的星神编码中没有 %s：%s" % (iid, old, out.get("sgs")))
        parts[parts.index(old)] = new
        out["sgs"] = "#".join(parts)
    return out


def panel_from_raw(src, raw):
    """背包/对手原始记录（含 sgs/badge/astrolabe/shenjue/ip/lv/r）→ 面板。用于替换星神后的重算。

    源兽神觉按官方口径「缺省即没有」：真实守阵消息里低等级精灵的 `shenjue` 就是 `null`
    （2026-11-30 抓包 `roster-20261130-123542.pcapng` 里 uid 162571123 的 4 只 1 级精灵全部为 null），
    与 `aoqi_client.progression.decode_shenjue` 的「空串 / 编号 0 / 0#0#0|0:0 = 没有源兽」一致，
    此时不计源兽神觉加成；只有**非空且编号非 0**的编码解析失败才按「养成编码不完整」报错。
    """
    props, warnings = progression_props(raw.get("sgs"), raw.get("badge"), raw.get("astrolabe"), src["cfg"])
    try:
        sacred = raw.get("shenjue")
        if sacred in (None, ""):
            equip = {}
        else:
            head, levels = str(sacred).split("|")
            if head.split("#")[0] in ("0", ""):
                equip = {}                       # 编号 0 = 没有源兽（与 decode_shenjue 同口径）
            else:
                star_level, stage_level = [int(x) for x in levels.split(":")]
                equip = sacred_props(head, star_level, stage_level, src["star_plans"],
                                     src["stage_plans"], src["equip_names"])
        gifts = dict(zip(src["gift_names"], [float(x) for x in str(raw["ip"]).split("#")]))
        base = src["base"][int(raw["r"])]
        level = int(raw["lv"])
    except (KeyError, ValueError, AttributeError, TypeError):
        raise PanelError("实例 %s 的养成编码不完整" % raw.get("id"))
    return compute_panel(level, base["growth"], base["stats"], gifts, equip, props), warnings


def pets_from_messages(messages):
    """从下行消息中收集精灵原始记录：2_1_10 的 pl，以及 2_1_1 的 pl[].sppl。后出现的覆盖先出现的。"""
    pets = {}
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        for item in msg.get("pl") or []:
            if not isinstance(item, dict):
                continue
            rec = item.get("sppl") if msg.get("_cmd") == "2_1_1" else item
            if isinstance(rec, dict) and "fp" in rec and "id" in rec:
                pets[int(rec["id"])] = rec
    return pets


def team_heroes(battle):
    """战报 or.team[].players[].hs → {队伍ID: 英雄技ID}。"""
    heroes = {}
    for team in ((battle.get("raw") or {}).get("or") or {}).get("team") or []:
        for player in team.get("players") or []:
            if player.get("hs"):
                heroes[team.get("id")] = int(player["hs"])
    return heroes


def expected_initial(src, battle, roster, formation_id):
    """返回 (expected, context)。我方为队伍 0，敌方为队伍 1（PVE 战报中玩家 type 0/1）。"""
    enemies, formation, warnings = enemy_panels(src, formation_id)
    # 背包里只取本场上阵的单位（战报单位 ID 即背包实例 ID）
    present = {f["fighter_id"] for f in battle.get("fighters") or [] if f.get("team_id") == 0}
    own = {k: v for k, v in own_panels(src, roster).items() if k in present}
    heroes = team_heroes(battle)
    hero_info = {}
    for team, sid in heroes.items():
        bonus = hero_bonus(_skill_desc(src, sid))
        if bonus is None:
            warnings.append("队伍 %s 的英雄技 %s 读不出属性效果" % (team, sid))
        hero_info[team] = {"skill_id": sid, "bonus": bonus}
    if formation.get("heroSkill") and heroes.get(1) and int(formation["heroSkill"]) != heroes[1]:
        warnings.append("布阵配置的英雄技 %s 与战报 %s 不一致" % (formation["heroSkill"], heroes[1]))
    expected, units = {}, {}
    for team, pool in ((0, own), (1, enemies)):
        bonus = (hero_info.get(team) or {}).get("bonus") or {}
        for fid, unit in pool.items():
            legend_id, legend_rate = _legend(src, unit["race_id"])
            companion = unit.get("companion_race")
            companion_base = int(template_key(companion, src["dictionary"])) if companion else None
            book_rate = companion_hp_rate(int(template_key(unit["race_id"], src["dictionary"])), companion_base)
            state = initial_state(unit["panel"], unit["stage"].get("生命上限率", 0.0), legend_rate,
                                  bonus.get("hp", 0), bonus.get("stats", 0), book_rate=book_rate)
            notes = []
            if legend_rate:
                notes.append("天命技 %s：生命 +%d%%" % (legend_id, round(legend_rate * 100)))
            if book_rate:
                notes.append("书灵 %s：生命 +%d%%" % (COMPANION_NAMES.get(companion_base, companion),
                                                    round(book_rate * 100)))
            if unit["unknown_buffs"]:
                notes.append("未登记的布阵 buff：%s" % "#".join(unit["unknown_buffs"]))
            state["notes"] = notes
            expected[(team, fid)] = state
            units[(team, fid)] = dict(unit, legend_skill=legend_id, legend_hp_rate=legend_rate, initial=state)
    return expected, {"formation_id": formation_id, "formation": formation, "heroes": hero_info,
                      "units": units, "warnings": warnings}


def load_battle(path, number=1):
    with open(path, encoding="utf-8-sig") as stream:
        inspection = json.load(stream)
    if inspection.get("status") != "found" or inspection.get("capture_complete") is False:
        raise ValueError("检查结果没有完整战报（status=%r）" % inspection.get("status"))
    battles = inspection.get("battles") or []
    if not 1 <= number <= len(battles):
        raise ValueError("没有第 %d 份战报" % number)
    return battles[number - 1]
