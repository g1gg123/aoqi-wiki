"""试用模拟器：布阵（阵型代码结构 + 附加项）→ 战斗输入；对手阵容消息 → 敌方单位；校验。

一方阵容 Side = {"formation": 阵型代码解码结构（ps、sc）, "extras": {"p<格>"/"a<格>": {...}},
"affix": 0–9, "scene_plugins_off": [...], "scene_plugins_add": [...], "pvp": None 或 {...}}。
设计见 docs/superpowers/specs/2026-10-09-trial-simulator-design.md 第三、五节；
第五点产品优化的数据契约（extras 的 schemes/scheme/panel_override/plugins）见
docs/2026-10-10-第五点-接口契约.md 第 2 节。

统一有效值顺序（严格）：
    基础来源（试用模板 5／PVP 背包）→ 当前养成方案替换其对应来源 → 面板覆盖 → 战斗插件装配。
面板只算一次、插件只装配一次；阵型加成与场景临时效果仍由引擎按既有时机应用。
"""
import logging
import math
import re

from aoqi_client.formation_code import (FormationCodeError, base_race_of, build_slots, decode,
                                        encode, pets_by_base, race_info)
from aoqi_client.panel import template_key
from aoqi_client.summon import base_race

from .carry import MODELED_KINDS, carry_kind, owner_has_carry, carry_support_reason, book_effects_for
from .engine import WHITEBOARD_RACES
from . import forms as forms_mod
from .handlers import load_scene_handlers
from .heroes import GRANTER_CONTRACT_KINDS
from .initial import BASE_VIGOUR, companion_hp_rate, initial_state
from .inputs import (ELEMENT_EMPOWERMENT_SKILLS, ELEMENT_SKILLS, SELF_ELEMENT_CONFLICT,
                     _add_hero_skill_effects, _apply_formation_code,
                     _apply_self_element, _assemble, _dictionary_element,
                     _infer_active_psychics, _mount_element_plugins, _number, _panel_keys,
                     _parse_transform_segments, _progression_codes, _record_hero_skill, _scene,
                     apply_unit_plugins, from_formation,
                     hero_entry, normalize_active_psychic, skill_entry)
from .inputs import attach_carry, carried_units
from .jobs import hero_grantor, job_codes, pet_jobs, summoner_rank
from .model import PANEL_KEYS, InputError, normalize_input, uid_of
from .paiwei_buffs import defense_buff_scene
from .presets import PresetError, build_scene
from .scheme import (SCHEME_COUNT, SCHEME_KEYS, SchemeError, active_index, astrolabe_quota,
                     astrolabe_quota_from_code, normalize_scheme,
                     normalize_schemes, scheme_codes, validate_astrolabe_code, validate_scheme)
from .sources import (_legend, _skill_desc, dictionary_max_vigour, panel_from_codes_compat,
                      panel_from_raw, template_panel)
from .transform import (SELF_ELEMENT_SKILL, element_skill_attribute, element_skill_of,
                        self_element_skill_ids, self_element_skill_of, transform_skill,
                        transform_type)

_LOG = logging.getLogger(__name__)

# [灵初]御界次元·龙尊（白板精英），图鉴 job 32 → 魔法、属性 27；raceId 只在引擎侧定义一份
WHITEBOARD_RACE = WHITEBOARD_RACES[0]
WHITEBOARD_HP_BASE = 5544                 # 开战生命 = 设定值 + 5544（实测 3632～5608 浮动，原因未明）
WHITEBOARD_RANGES = {"生命": (10000000, 1000000000), "超物攻": (100000, 3000000), "超魔攻": (100000, 3000000),
                     "超物防": (100000, 3000000), "超魔防": (100000, 3000000)}
LINK_KINDS = {None: "契约", 1: "召唤", 2: "神使"}
SIDE_NAMES = {0: "左阵", 1: "右阵"}
# 面板覆盖只接受这些字段；强化之力/抵抗之力是定值整数（P06），其余是有限非负数值
OVERRIDE_KEYS = tuple(PANEL_KEYS)
OVERRIDE_INT_KEYS = ("强化之力", "抵抗之力")
EXTRA_KEYS = ("whiteboard", "plugins_add", "plugins_remove", "plugins", "panel_override",
              "schemes", "scheme", "scheme_names")
ROLE_NAMES = {None: "主精灵", "main": "主精灵", "link": "契约/召唤精灵", "servant": "神使", "clone": "克隆"}
# 单位插件允许的前缀（养成条目与词条、精灵/子句内联插件）；`场景:` 只能作为场景开关
UNIT_PLUGIN_PREFIXES = ("词条:", "星神:", "星灵:", "元魂:", "精灵:", "子句:")
# 全阵速度（先手判定）计入的 relation 种类：只计主体；契约/召唤、神使、异灵、克隆都不计。
# 2026-11-29 真实 PVP 复核（16 场、32 个阵营）：战报玩家层 `sp` = 主体面板速度和，**克隆不计**——
# 引擎原口径把克隆（如 7682 的 2 只 1540）算进去，32 组里 7 组先手被翻转；按「只计主体」重算后
# 32/32 与 `sp` 相差 ≤2（面板速度取整残差）。详见
# docs/research/2026-11-29-真实PVP错判深挖与高杠杆Bug修复.md
TEAM_SPEED_KINDS = (None,)


class LineupError(ValueError):
    """布阵不合法；details 是逐条中文原因。"""

    def __init__(self, message, details=None):
        ValueError.__init__(self, message)
        self.details = list(details or [message])


# 装配后的空阵营硬校验（Phase 0）：两方至少各有 1 个有效单位，否则在装配期就报中文原因，
# 不等引擎 normalize_input 抛「阵营 N 没有单位」才发现（PVP 批量跑时那样会白跑一整轮）。
EMPTY_TEAM_NAMES = {0: "左阵（阵营 0）", 1: "右阵（阵营 1）"}


def _empty_team_errors(units, warnings, kind="pvp"):
    """装配完成后检查 team 0/1 是否为空；返回中文错误列表（两方都空时各一条）。

    `units` 可以是完整战斗输入的 `units` 或装配中间的单位列表；`warnings` 用来判断
    「空」是不是因为精灵不在背包/对手消息缺记录而被跳过（不能只写「为空」）。
    `kind` 决定措辞：`pvp`（PVP 装配）与 `trial`（试用布阵）。
    """
    errors = []
    hints = list(warnings or [])
    for team in (0, 1):
        if any(isinstance(unit, dict) and unit.get("team") == team for unit in units or []):
            continue
        name = EMPTY_TEAM_NAMES[team]
        if team == 0:
            skipped = [text for text in hints if "未拥有，已跳过" in text]
            no_instance = [text for text in hints if "背包里没有可用实例" in text]
            if skipped or no_instance:
                reason = ("阵型里的精灵全部不在我方背包里（%d 只已跳过）"
                          % (len(skipped) + len(no_instance)))
            elif kind == "trial":
                reason = "试用布阵里没有任何可用精灵"
            else:
                reason = "阵型代码里没有可用的上阵精灵（所有格位都是空的或未选中）"
        elif kind == "trial":
            reason = "试用布阵里没有任何可用精灵"
        else:
            missing = [text for text in hints
                       if "不在消息里，已跳过" in text or "不在站位里" in text]
            invalid = [text for text in hints if "不是合法的实例编号" in text]
            if missing:
                reason = "对手守阵消息里有 %d 只精灵缺少记录，已全部跳过" % len(missing)
            elif invalid:
                reason = "对手守阵的站位里有 %d 个非法格位（空位只允许 0 / -1）" % len(invalid)
            else:
                reason = "对手守阵的站位里没有任何精灵（ps 全是 0 / -1 空位）"
        errors.append("%s装配后没有任何有效单位：%s" % (name, reason))
    return errors


def _raise_if_empty(units, warnings, where="PVP", kind="pvp"):
    """双方有效单位数均须 >= 1；否则抛 `LineupError`（中文、逐条原因，接口按 400 返回）。"""
    errors = _empty_team_errors(units, warnings, kind=kind)
    if errors:
        raise LineupError("%s装配失败：%s" % (where, "；".join(errors)), errors)


def _int_or_none(value):
    number = _number(value)
    if number is None or number in (-1, 0):
        return None
    return int(number)


def _opponent_skill_id(record, field, pet, fallback_field):
    """对手记录技能号：缺省/空值时按实际皮肤图鉴回退，明确记录优先。"""
    value = record.get(field)
    if value in (None, "", 0, "0"):
        return pet.get(fallback_field)
    return value


def _opponent_unit(src, record, slot, warnings):
    p, w = panel_from_raw(src, record)
    warnings += ["对手 %s：%s" % (record.get("id"), x) for x in w]
    race = int(record["r"])
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    unit = {"uid": uid_of(1, int(record["id"])), "team": 1, "fighter_id": int(record["id"]), "race_id": race,
            "element": _dictionary_element(src, race), "name": pet.get("orgName") or record.get("n") or "",
            "slot": slot, "panel": _panel_keys(p),
            "skills": {
                "normal": skill_entry(src, _opponent_skill_id(record, "ns", pet, "norSkillNo")),
                "ultimate": skill_entry(src, _opponent_skill_id(record, "us", pet, "ultSkillNo")),
            },
            "relation": None, "plugins": [], "tags": [], "initial": None}
    # 极限战斗力三级兜底通道（Wave 11C Stage 4.1）：显式 xzdl > 图鉴模板 2 > zdl代理 > None。
    # 真实对手抓包（16_24_F / 16_6_2）cl[] 里 100% 带 zdl、0% 带 xzdl，透传给 fill_power_max 兜底。
    power_max = _number(record.get("xzdl"))
    if power_max is not None and power_max > 0:
        unit["power_max"] = power_max
    else:
        zdl = _number(record.get("zdl"))
        if zdl is not None and zdl > 0:
            unit["zdl"] = zdl
    # 对手面板双攻相等时同样补官方职业攻击类型（真实排行榜守阵里 7629/7535/7536 等约 9.9% 单位命中）
    _fill_attack_kind(src, unit)
    return unit


def lineup_from_opponent(src, opponent):
    """对手阵容消息（opponents_from_* 的一项）→ (formation, units, progressions, extra, warnings)。"""
    cf = opponent.get("cf") or {}
    records = opponent.get("records") or {}
    try:
        ids = [int(x) for x in str(cf.get("ps") or "").split("#")]
    except ValueError:
        raise LineupError("对手站位 ps 格式不对：%r" % cf.get("ps"))
    if len(ids) != 9:
        raise LineupError("对手站位 ps 应为 9 项，实际 %d 项" % len(ids))
    warnings, units, progressions, by_id = [], [], {}, {}
    for slot, rid in enumerate(ids):
        # `cf.ps` 用 0 或 -1 表示空位：两者都是官方合法的占位符，不是「记录缺失」，
        # 逐格告警只会制造无害噪音（真实抓包里 `-1` 空位约占全部解析告警的 18.5%）。
        if rid in (0, -1):
            continue
        if rid < 0:
            # 只放过 -1；其他负数仍然报出来，不能借「空位」名义吞掉异常格位
            warnings.append("对手 %d 号格的精灵记录 %d 不是合法的实例编号（空位只允许 0 或 -1），已跳过"
                            % (slot, rid))
            continue
        record = records.get(rid)
        if record is None:
            warnings.append("对手 %d 号格的精灵记录 %d 不在消息里，已跳过" % (slot, rid))
            continue
        unit = _opponent_unit(src, record, slot, warnings)
        units.append(unit)
        by_id[rid] = unit
        progressions[unit["uid"]] = _progression_codes(record)
    entries = {}
    for rid, unit in list(by_id.items()):
        entries[rid] = {"p": unit["slot"], "r": unit["race_id"]}
    for rid, owner in list(by_id.items()):
        record = records[rid]
        contract = _int_or_none(record.get("sepi"))
        if contract is not None:
            linked = by_id.get(contract)
            if linked is None:
                warnings.append("对手精灵 %d 的契约精灵 %d 不在站位里" % (rid, contract))
            else:
                linked["relation"] = {"kind": "契约", "owner": owner["uid"]}
        companion = _int_or_none(record.get("cepi"))
        if companion is not None:
            crec = records.get(companion)
            if crec is None:
                warnings.append("对手精灵 %d 的附属精灵 %d 不在消息里" % (rid, companion))
            else:
                unit = by_id.get(companion) or _opponent_unit(src, crec, owner["slot"], warnings)
                kind = carry_kind(src, owner["race_id"], unit["race_id"])
                if "carry" not in src:
                    kind = "神使"             # 旧输入资源没有携带表时保留既有兼容路径
                if kind is None:
                    warnings.append("对手精灵 %d 不能携带 %d（不在官方携带配置）" % (rid, unit["race_id"]))
                    continue
                if attach_carry(src, owner, unit, kind):
                    if unit not in units:
                        units.append(unit)
                elif unit in units:
                    units.remove(unit)
                    entries.pop(companion, None)
                progressions[unit["uid"]] = _progression_codes(crec)
                entries[rid].update({"ar": 2, "a": {"p": owner["slot"], "r": unit["race_id"]}})
    sc = {}
    hero = _int_or_none(cf.get("hs"))
    psychic = _int_or_none(cf.get("pcs"))
    if hero is not None:
        sc["h"] = {"i": hero}
    if psychic is not None:
        sc["p"] = {"i": psychic}
    element = None
    element_casts = []
    self_element = None
    self_elements = []
    tsd = str(cf.get("tsd") or "")
    if tsd:
        # 按 `$` 拆段、逐段查官方 `TransformSkillConfig.type` 分流（**不按段的位置猜类型**）：
        # 类型 2 幻元技的键是精灵实例 id（`cf.ps` 里的 id），值 = 所选属性下标；其余段仍是元素技/赋能技
        # （键的含义沿用既有实现，本轮不改）。空段跳过：`"$507560&1317:0"` 的前一段为空 = 没有元素技。
        overrides = {}
        for segment in _parse_transform_segments(tsd):
            skill_id = segment["skill_id"]
            picks = segment["entries"]
            if transform_type(src, skill_id) == SELF_ELEMENT_SKILL:
                for entry in picks:
                    caster = by_id.get(entry["key"]) if entry["key"] is not None else None
                    if caster is None:
                        warnings.append("对手幻元技 %s 的精灵实例 %s 不在阵容里，未改属性"
                                        % (skill_id, entry["raw_key"]))
                        continue
                    if self_elements:
                        where_str = ("%d 号格" % (caster["slot"] + 1)) if caster.get("slot") is not None else ("精灵实例 %s" % entry.get("raw_key"))
                        warnings.append("一阵只能有一个幻元技生效，已忽略 %s（%s）" % (skill_id, where_str))
                        continue
                    record = {"skill_id": skill_id, "instance_id": entry["key"], "caster_uid": caster["uid"],
                              "index": None, "element": None}
                    changed, _info = _apply_self_element(
                        src, skill_id, caster, entry["index"], warnings,
                        where=lambda unit, text=entry["raw_key"]: "精灵实例 %s" % text,
                        overrides=overrides, record=record)
                    if changed:
                        self_elements.append(record)
                        if self_element is None:
                            self_element = record
                        if element is not None and element[1] == caster["uid"]:
                            # 同一只精灵不能同时被元素技与幻元技改属性：按**后出现**的那条为准
                            warning = "对手幻元技 %s：%s，以本条为准" % (skill_id, SELF_ELEMENT_CONFLICT)
                            if warning not in warnings:
                                warnings.append(warning)
                            element = None
                continue
            if element is not None:
                continue                       # 元素技/赋能技只取第一段（既有口径不变）
            if not isinstance(skill_id, int):
                warnings.append("对手元能技 tsd 格式不认识：%s" % tsd)
                continue
            target = by_id.get(picks[0]["key"]) if picks and picks[0]["key"] is not None else None
            element = (skill_id, target["uid"] if target else None)
            # 第二遍（元素技插件 / 赋能技）推迟到 pvp_input 的 from_formation 统一入口：
            # 那里敌我双方第一遍都已完成、base_race_id 也已装配，跨队「全阵」才看得到对方单位。
            element_casts.append({"skill_id": skill_id, "team": 1,
                                  "target_uid": target["uid"] if target else None,
                                  "caster_uid": None})
            # 第一遍改属性：元素技段在这里就把目标变成所选属性（幻元技段已经在上面改过自己）。
            # [元素活化] 等插件由 pvp_input 在**装配后**按最终属性挂（两遍顺序与阵型代码一致）。
            skill = ELEMENT_SKILLS.get(skill_id)
            official_elem = element_skill_attribute(src, skill_id)
            # 已知元素技按官方属性改属性；**未建模的类型 0 元素技**（不在 ELEMENT_SKILLS 里）也按官方
            # 属性改属性，只是不挂[元素活化]等插件（规格 A3，与阵型代码同一口径）。
            if target is not None and (skill is not None or official_elem is not None):
                if overrides.get(target["uid"]) == "幻元技":
                    warning = "对手元素技 %s：%s，以本条为准" % (skill_id, SELF_ELEMENT_CONFLICT)
                    if warning not in warnings:
                        warnings.append(warning)
                if official_elem is not None:
                    if skill is not None and str(skill.get("element")) != str(official_elem):
                        warnings.append("元素技 %s 内置属性 %s 与官方配置 %s 不一致，按官方配置"
                                        % (skill_id, skill.get("element"), official_elem))
                    effective_elem = official_elem
                else:
                    effective_elem = skill["element"]
                target["element"] = effective_elem
                overrides[target["uid"]] = "元素技"
                if skill is None:
                    warning = "对手元能技 %s 只按官方配置改属性，其余效果未建模" % skill_id
                    if warning not in warnings:
                        warnings.append(warning)
    addpi = cf.get("addpi")
    # 2026-12-03：非法 addpi 仍退化为 0（保持既有行为），但不再静默——战报/抓包里的加成档位
    # 读不到时，双方差一个档位的面板差会被误当成引擎偏差，必须让调用方看见。
    if addpi is not None and not (type(addpi) is int and 0 <= addpi <= 9):
        warning = ("对手阵型加成 addpi=%r 不是 0–9 的整数，已按 0 处理"
                   "（该场双方面板可能少算一档加成）" % (addpi,))
        if warning not in warnings:
            warnings.append(warning)
    extra = {"affix": addpi if type(addpi) is int and 0 <= addpi <= 9 else 0,
             "hero_skill": hero, "psychic_skill": psychic, "element_skill": element,
             "element_casts": element_casts,
             # 对手幻元技摘要，供 PVP 敌方卡片显示「昆吾 幻元：神草」
             "self_element": self_element,
             "self_elements": self_elements}
    formation = {"ps": [entries[rid] for rid in ids if rid in entries], "sc": sc}
    return formation, units, progressions, extra, warnings


# 职业编号十位 → 攻击类型（2x 物理、3x 魔法，见 jobs.FALLBACK_JOB_NAMES：21「物理神速」/31「魔法神速」）。
# 注意它与官方 JobTypeConfigXML 的 type 取值语义**不同**（type: 1/3 物理、2/4 魔法），
# 所以只在官方职业表缺席（测试桩、旧资源）时用作兜底。
_ATTACK_KIND_OF_JOB_TENS = {"2": "物", "3": "魔"}


def _attack_kind_of(pet, job_types=None):
    """图鉴记录 → 「物」/「魔」/None。

    优先用官方 JobTypeConfigXML 的 type（经 `jobs.pet_jobs` 逐编号取第一个可判值）：覆盖
    1–6 单编号、13/14/15 龙骑·世界BOSS、16 神职BOSS、17–20 赋能师/五行师、40–43 天觉者/幻元师
    这些旧实现（取 `job` 首字符按 {2:物,3:魔}）全部落 None 的档位。
    官方表缺席时逐编号退回**编号十位**映射（2x→物、3x→魔；比旧实现多看后续编号），
    仍判不出返回 None（不猜）。
    """
    job = (pet or {}).get("job")
    if job_types:
        kind = pet_jobs(job, job_types)["attack"]
        if kind in ("物", "魔"):
            return kind
    for code in job_codes(job):
        kind = _ATTACK_KIND_OF_JOB_TENS.get(str(code % 100)[:1])
        if kind is not None:
            return kind
    return None


def _panel_attack_kind(panel):
    """面板双攻能判出物/魔时返回它；双攻相等或缺失时返回 None（交给图鉴职业补）。"""
    if not isinstance(panel, dict):
        return None
    physical, magical = panel.get("超物攻"), panel.get("超魔攻")
    if physical is None or magical is None or physical == magical:
        return None
    return "物" if physical > magical else "魔"


def _fill_attack_kind(src, unit):
    """面板判不出攻击类型时按图鉴官方职业补齐 `attack_kind`。

    **只在面板双攻相等（或缺失）时补**：面板能判的 389 只单位仍走 `damage.attack_kind` 的
    「较高者为准」口径，既有结果逐位不变（95 场实测：面板判定与官方职业判定 385 一致 / 4 不一致，
    那 4 只必须保持面板口径）。补的是 `combat_math.predict_with_conditions` 里
    「`attack_kind` 缺失 → 判不出伤害类型 → 整段伤害不结算」的那一类。
    """
    if unit.get("attack_kind") in ("物", "魔"):
        return
    if _panel_attack_kind(unit.get("panel")) is not None:
        return
    race = unit.get("race_id")
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    kind = _attack_kind_of(pet, src.get("job_types"))
    if kind in ("物", "魔"):
        unit["attack_kind"] = kind


def _unit_skeleton(src, entry, team, fid, panel):
    race = int(entry["r"])
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    unit = {"uid": uid_of(team, fid), "team": team, "fighter_id": fid, "race_id": race,
            "element": _dictionary_element(src, race), "name": pet.get("orgName") or str(race),
            "slot": entry["p"], "panel": panel,
            "skills": {"normal": skill_entry(src, pet.get("norSkillNo")),
                       "ultimate": skill_entry(src, pet.get("ultSkillNo"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}
    # 满气势档位在单位骨架阶段就按图鉴确定，预览与运行读同一份；100 档不写字段。
    if dictionary_max_vigour(src, race) == 150:
        unit["max_vigour"] = 150
    # 面板双攻相等（常见于养成模板 5 的白板/同攻单位）时补官方职业攻击类型：
    # 否则引擎按「双攻相等判不出类型」整段跳过伤害（unsupported 暴涨、回合数被拉长）。
    _fill_attack_kind(src, unit)
    return unit


def _whiteboard_unit(src, entry, extra, team, fid, hero, errors=None):
    """白板精英：面板除「强化/抵抗/起始气势」外全 0，开战生命 = 设定值 + 5544 + 英雄技定值。

    覆盖（`extras.<key>.panel_override`）在这里参与计算，且**支持的字段必须真的生效**：
    - `生命`：白板语义是「设定的开战生命基数」（面板生命固定记 0，见 WHITEBOARD_RANGES 注释），
      覆盖会进 `initial.max_hp`；
    - `强化之力`/`抵抗之力`：**必须**写进面板，引擎按面板值恢复力量池、插件按它判定消耗；
    - `起始气势`：写进面板，并按 `50 + 起始气势` 算开战气势（引擎的 BASE_VIGOUR）。
    不在白板支持范围（`WHITEBOARD_RANGES + 强化/抵抗 + 起始气势`）的字段一律拒绝，见 `_panel_override_raw`。
    """
    override, messages = _panel_override_raw(extra or {}, entry["r"], "%d 号格白板" % entry["p"])
    if messages and errors is not None:
        errors += messages
    data = dict((extra or {}).get("whiteboard") or {})
    for key, value in override.items():
        data[key] = value
    panel = dict((k, 0) for k in PANEL_KEYS)
    for key in WHITEBOARD_RANGES:
        panel[key] = data.get(key)
    for key in OVERRIDE_INT_KEYS + ("起始气势",):
        if key in override:
            panel[key] = override[key]
    pet = (src.get("dictionary") or {}).get(str(entry["r"])) or {}
    hp = int(data.get("生命") or 0) + WHITEBOARD_HP_BASE + int((hero or {}).get("hp") or 0)
    panel["生命"] = 0                              # 开战生命直接写 initial；面板生命只作「基础生命」用，白板记 0
    unit = _unit_skeleton(src, entry, team, fid, panel)
    unit["element"] = str(data.get("element") or pet.get("attributes") or "27")
    unit["attack_kind"] = data.get("attack_kind") or _attack_kind_of(pet, src.get("job_types"))
    vigour = BASE_VIGOUR + int(panel.get("起始气势") or 0)
    unit["initial"] = {"max_hp": hp, "hp": hp, "vigour": vigour, "shield": 0,
                       "computed": True, "runtime_max_hp": hp, "runtime_hp": hp}
    if override:
        unit["panel_override"] = dict(override)
        unit["panel_source"] = dict((k, "手工覆盖") for k in override)
    return unit


def _template_unit(src, entry, team, fid, errors, where):
    template = template_panel(src, entry["r"], 5, wildcard_converted=False)
    if template.get("panel") is None:
        errors.append("%s raceId %s 没有养成模板 5" % (where, entry["r"]))
        return None, None
    unit = _unit_skeleton(src, entry, team, fid, _panel_keys(template["panel"]))
    unit["trial_template"] = template["template_key"]
    unit["_template_warnings"] = ["%s：%s" % (where, w) for w in template.get("warnings") or []]
    return unit, template.get("codes") or {}


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _base_of(src, race):
    """raceId → 本体 raceId（沿图鉴 groupRaceId 链；查不到时用自身）。"""
    records = {}
    for key, rec in (src.get("dictionary") or {}).items():
        if isinstance(rec, dict):
            try:
                records[int(rec.get("raceId") or key)] = rec
            except (TypeError, ValueError):
                continue
    return base_race_of(records, int(race))


def _identity_of(src, race):
    """raceId → 「同一只」身份键：先沿 groupRaceId 归皮肤，再归官方形态组（`FORM_CONF`）。

    只用于**同身份组去重**：皮肤、背包实例与同一只精灵的不同形态都算同一本体，不能靠换 raceId 绕过。
    模板/面板/专属槽位仍按各自 raceId（形态各有自己的技能与种族值，不能混用本体）。
    """
    base = _base_of(src, race)
    identity = forms_mod.form_identity(base, src.get("form_groups") or [])
    return identity if identity is not None else base




# ---------------------------------------------------------------- 模式与禁选（Phase 4）

def _resolve_mode(mode=None, bans=None, mode_rule=None):
    """归一 (模式键, ModeRule, BanList)；三者都可省略，省略时不做任何模式限制。

    注意：这里**不读持久化禁选文件**（合法性校验必须可复现）；调用方要默认配置就先把
    arena_config.get_mode_bans() 的结果显式传进来。
    """
    from . import arena_config

    rule = mode_rule if isinstance(mode_rule, arena_config.ModeRule) else None
    key = arena_config.normalize_mode(mode) if mode not in (None, "") else (
        rule.mode if rule is not None else None)
    if key is not None and (rule is None or rule.mode != key):
        explicit = arena_config.normalize_bans(bans)
        rule = arena_config.get_mode_rule(key, bans=explicit)
    if rule is not None:
        ban = arena_config.normalize_bans(bans) if bans is not None else rule.bans
    else:
        ban = arena_config.normalize_bans(bans)
    return key, rule, ban


def _mode_limits(rule, lineup=None):
    """模式 + 显式 lineup 文本 → (主精灵上限, 契约/召唤上限)；两者都取更严格的一侧。"""
    main_limit, link_limit = (9, 9) if lineup is None else (int(x) for x in str(lineup).split("+"))
    if rule is not None:
        main_limit = min(main_limit, rule.main_limit)
        link_limit = min(link_limit, rule.link_limit)
    return main_limit, link_limit


def _base_lookup(src):
    """一次建索引的 raceId → 本体（只给禁用名单这种逐只循环用，避免每只重扫图鉴）。"""
    records = {}
    for key, rec in (src.get("dictionary") or {}).items():
        if not isinstance(rec, dict):
            continue
        try:
            records[int(rec.get("raceId") or key)] = rec
        except (TypeError, ValueError):
            continue
    cache = {}

    def base_of(race):
        try:
            race = int(race)
        except (TypeError, ValueError):
            return race
        if race not in cache:
            cache[race] = base_race_of(records, race)
        return cache[race]

    return base_of


def _formation_races(formation):
    """阵型 → [(raceId, 中文位置)]，主精灵与契约/召唤/神使都算（用于禁用名单检查）。"""
    out = []
    for entry in (formation or {}).get("ps") or ():
        if not isinstance(entry, dict):
            continue
        slot = entry.get("p")
        where = ("%d 号格主精灵" % (slot + 1)) if isinstance(slot, int) else "主精灵"
        if isinstance(entry.get("r"), int):
            out.append((entry["r"], where))
        link = entry.get("a")
        if isinstance(link, dict) and isinstance(link.get("r"), int):
            link_slot = link.get("p")
            out.append((link["r"], ("%d 号格关联精灵" % (link_slot + 1))
                        if isinstance(link_slot, int) else "关联精灵"))
    return out


def _ban_errors(src, formation, name, bans):
    """禁用名单 → 中文错误列表（空即未命中）。

    - banned_species：本体/精灵 ID；**皮肤与本体互相归并**（禁用本体则皮肤也被拦，
      禁用皮肤则其本体与同本体形态也被拦）；
    - banned_heroes：阵型 sc.h.i 命中的英雄技；
    - banned_psychics：阵型 sc.p.i 命中的通灵技。
    """
    from . import arena_config

    item = arena_config.normalize_bans(bans)
    if item.is_empty():
        return []
    errors = []
    base_of = _base_lookup(src)
    banned_ids = arena_config.expand_banned_species(item, base_of)
    seen = set()
    for race, where in _formation_races(formation):
        if race in seen:
            continue
        seen.add(race)
        if not arena_config.species_is_banned(race, banned_ids, base_of):
            continue
        pet = _pet_of(src, race) or {}
        base = base_of(race)
        base_pet = _pet_of(src, base) or {}
        label = pet.get("orgName") or base_pet.get("orgName") or str(race)
        note = ""
        if base != race:
            note = "（本体 %s）" % (base_pet.get("orgName") or str(base))
        errors.append("%s %s：%s（raceId %d）在禁用名单（banned_species）里%s"
                      % (name, where, label, race, note))
    sc = (formation or {}).get("sc") if isinstance(formation, dict) else None
    sc = sc if isinstance(sc, dict) else {}
    hero = (sc.get("h") or {}).get("i") if isinstance(sc.get("h"), dict) else None
    if isinstance(hero, int) and not isinstance(hero, bool) and hero in item.banned_heroes:
        errors.append("%s：英雄技 %d 在禁用名单（banned_heroes）里" % (name, hero))
    psychic = (sc.get("p") or {}).get("i") if isinstance(sc.get("p"), dict) else None
    if isinstance(psychic, int) and not isinstance(psychic, bool) \
            and psychic in item.banned_psychics:
        errors.append("%s：通灵技 %d 在禁用名单（banned_psychics）里" % (name, psychic))
    return errors


def check_panel_override(override, where):
    """面板覆盖校验；返回 (清洗后的覆盖, 中文错误列表)。

    规则（P06）：只接受已知面板字段；`强化之力`/`抵抗之力` 必须是有限非负整数（P07 显示整数）；
    其余字段是有限非负数值。拒绝布尔、负数、非整数、NaN/Infinity 与错误字段；空 dict 表示清除覆盖。
    """
    errors = []
    if override is None:
        return {}, errors
    if not isinstance(override, dict):
        return {}, ["%s的面板覆盖应为对象（字段→数值）" % where]
    clean = {}
    for key, value in override.items():
        if key not in OVERRIDE_KEYS:
            errors.append("%s的面板覆盖字段 %r 不是面板字段（合法：%s）" % (where, key, "、".join(OVERRIDE_KEYS)))
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append("%s的%s覆盖值应为数值（可用 0；空表示清除覆盖）" % (where, key))
            continue
        if not math.isfinite(value):
            errors.append("%s的%s覆盖值必须是有限数值" % (where, key))
            continue
        if value < 0:
            errors.append("%s的%s覆盖值不能为负数" % (where, key))
            continue
        if key in OVERRIDE_INT_KEYS and not float(value).is_integer():
            errors.append("%s的%s覆盖值应为整数（强化/抵抗是定值）" % (where, key))
            continue
        clean[key] = int(value) if float(value).is_integer() else float(value)
    return clean, errors


def apply_panel_override(panel, override):
    """面板覆盖：直接替换对应字段（不叠加到计算值），并返回来源说明。"""
    out = dict(panel or {})
    for key, value in (override or {}).items():
        out[key] = value
    return out


def _panel_override_of(extras, key, src, race):
    """单个格子的覆盖：白板只允许明确支持的字段（沿用原白板范围）。"""
    raw = (extras.get(key) or {}).get("panel_override") or {}
    if not raw:
        return {}, []
    if int(race) == WHITEBOARD_RACE:
        allowed = set(WHITEBOARD_RANGES) | set(OVERRIDE_INT_KEYS) | {"起始气势"}
        bad = sorted(k for k in raw if k not in allowed)
        if bad:
            return {}, ["白板精英的面板覆盖只支持 %s（收到 %s）"
                        % ("、".join(sorted(allowed)), "、".join(bad))]
    return check_panel_override(raw, "面板覆盖")


def check_scheme(extra, src, race, cfg, where):
    """单个格子的六套方案校验；返回 (方案列表, 当前序号, 阻断错误, 草稿诊断)。

    用户 2026-10-12 的闪耀上限口径：**只有当前方案**的问题阻断构建（预览/保存/运行），
    其余方案各自独立计数、可以留作**超限草稿**（规格 §1.5「各方案分别合法」；草稿诊断放在返回值
    第 4 项，由界面提示「方案 N 是超限草稿」）。
    """
    errors, drafts = [], []
    try:
        schemes = normalize_schemes((extra or {}).get("schemes"))
    except SchemeError as e:
        return [], 0, ["%s：%s" % (where, e)], []
    index = active_index(extra or {})
    if not 0 <= index < SCHEME_COUNT:
        errors.append("%s：当前方案序号 %d 超出 1–%d" % (where, index + 1, SCHEME_COUNT))
        index = 0
    if race is not None and cfg is not None:
        for n, scheme in enumerate(schemes):
            for message in validate_scheme(scheme, src, race, cfg):
                line = "%s 方案 %d：%s" % (where, n + 1, message)
                if n == index:
                    errors.append(line)
                else:
                    drafts.append(line)
    return schemes, index, errors, drafts


def _rebuild_panel(src, race, codes, where, errors, warnings):
    """按最终养成编码重算面板；没有基础数据/编码时返回 None 并记原因。"""
    base = (src.get("base") or {}).get(int(race))
    if base is None:
        errors.append("%s raceId %s 没有基础数据，无法按当前养成方案重算面板" % (where, race))
        return None
    panel, w = panel_from_codes_compat(codes, base, src)
    warnings += ["%s：%s" % (where, x) for x in w]
    return panel


def unit_build(src, key, extra, race, codes, where=""):
    """单个单位（主精灵或关联精灵）→ (最终编码, info)；不合法时抛 LineupError。

    `key` 是该单位的 extras 键（`p<格>` 或 `a<格>`），`codes` 是基础来源的养成编码
    （模板 5 或背包；白板为 None）。`info`：
        {"panel": 基础面板, "overridden": 覆盖后面板, "override": 清洗后的覆盖,
         "panel_source": {字段: 来源}, "plugins": 手动插件清单, "schemes": 六套方案,
         "scheme": 当前序号, "scheme_used": 本方案替换的来源或 None, "unmodeled": [...]}
    未建模名由装配阶段补充；插件清单的库内校验由调用方（side_build）做。
    """
    where = where or "%s" % key
    errors, warnings = [], []
    scheme, scheme_used, drafts = normalize_scheme(None), None, []
    if codes is not None:
        schemes, index, messages, drafts = check_scheme(extra, src, race, src.get("cfg"), where)
        errors += messages
        scheme = schemes[index] if schemes else normalize_scheme(None)
        used = dict((k, scheme[k]) for k in SCHEME_KEYS if scheme.get(k) is not None)
        if used:
            codes = scheme_codes(scheme, codes, src, race, src.get("cfg"))
            scheme_used = used
        # 星轮闪耀上限（闪耀 ≤ 3、闪耀必须点亮）对**最终生效编码**生效：默认模板、背包与「沿用基础
        # 来源」都不能绕过；方案自己给了 astrolabe 时由 validate_scheme 报过，这里不重复报。
        if codes is not None and scheme.get("astrolabe") is None:
            errors += validate_astrolabe_code(codes.get("astrolabe"), src, race, src.get("cfg"),
                                              where="%s（沿用基础来源的星灵）" % where)
    override, messages = _panel_override_raw(extra, race, where)
    errors += messages
    if errors:
        raise LineupError("；".join(errors), errors)
    # 基础面板与覆盖后面板都要算出来：只要**有方案或覆盖**就按最终编码重算面板（不能只在有方案时算，
    # 否则「只给 panel_override」会被静默丢弃，预览与运行不一致）。
    panel = None
    if codes is not None:
        panel = _rebuild_panel(src, race, codes, where, errors, warnings)
        if errors:
            raise LineupError("；".join(errors), errors)
    source = dict((k, "手工覆盖") for k in override)
    return codes, {"key": key, "panel": panel, "overridden": apply_panel_override(panel, override)
                   if panel is not None else None, "override": override, "panel_source": source,
                   "schemes": normalize_schemes((extra or {}).get("schemes")),
                   "scheme": active_index(extra or {}), "scheme_used": scheme_used,
                   "scheme_drafts": drafts,
                   "unmodeled": [], "warnings": warnings}


def _panel_override_raw(extra, race, where):
    """单个单位的覆盖清洗；白板只允许**明确支持并且真的生效**的字段。

    白板支持集合 = `WHITEBOARD_RANGES`（攻防与开战生命基数）+「强化之力」「抵抗之力」+「起始气势」；
    表内其余字段（速度、暴击率…）一律拒绝——不能一边记「手工覆盖」一边不消费（Codex 验收 F07）。
    """
    raw = (extra or {}).get("panel_override") or {}
    if not raw:
        return {}, []
    if race is not None and int(race) == WHITEBOARD_RACE:
        allowed = set(WHITEBOARD_RANGES) | set(OVERRIDE_INT_KEYS) | {"起始气势"}
        bad = sorted(k for k in raw if k not in allowed)
        if bad:
            return {}, ["%s：白板精英的面板覆盖只支持 %s（收到 %s）"
                        % (where, "、".join(sorted(allowed)), "、".join(bad))]
        clean, messages = check_panel_override(raw, where)
        if messages:
            return {}, messages
        return clean, []
    return check_panel_override(raw, where)


def _is_scene_plugin(pid):
    """场景插件的 id 前缀：插件库与预设用 `scene.`（如 `scene.shenyunsiling-4`），兼容旧写法 `场景:`。

    「场景开关」与「单位插件」两处校验必须用同一个判定，否则会出现「库里选得到、校验说不存在」的错配。
    """
    return pid.startswith("scene.") or pid.startswith("场景:")


def _plugin_specs_of(extra, where, plugins, errors):
    """extras[key].plugins（P01 单位增减插件的最终清单）：去重、查库、种类校验。

    单位插件只能是养成类（`词条:`/`星神:`/`星灵:`/`元魂:` 等已建模条目），**不能**把场景插件
    当单位插件加：场景插件走 `scene_plugins_add`。非法 ID、错误种类、不存在都报中文错误。
    """
    value = (extra or {}).get("plugins") or []
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        errors.append("%s的 plugins 应为插件 ID 字符串数组" % where)
        return []
    seen, out = set(), []
    for pid in value:
        if pid in seen:
            continue
        seen.add(pid)
        if _is_scene_plugin(pid):
            errors.append("%s 的插件 %s 不是养成插件（场景插件前缀是 `scene.`），不能作为单位插件"
                          "（单位插件只支持 %s 开头的养成/词条插件）"
                          % (where, pid, "／".join(UNIT_PLUGIN_PREFIXES)))
            continue
        if plugins is not None and pid not in plugins:
            errors.append("%s 的插件 %s 不在插件库里" % (where, pid))
            continue
        out.append(pid)
    return out


def _check_unit_plugin_id(pid, where, field, plugins, errors):
    """单位插件的增减（`plugins_add`/`plugins_remove`）也要做种类与存在性校验。"""
    if _is_scene_plugin(pid):
        errors.append("%s 的 %s 里的 %s 不是养成插件（场景插件前缀是 `scene.`），不能作为单位插件"
                      "（单位插件只支持 %s 开头的养成/词条插件）"
                      % (where, field, pid, "／".join(UNIT_PLUGIN_PREFIXES)))
        return
    if plugins is not None and pid not in plugins:
        errors.append("%s 的 %s 里的插件 %s 不在插件库里" % (where, field, pid))


def side_units(src, side, team, plugins=None):
    """一方阵容 → (单位列表, 养成编码 {uid: codes}, warnings)；不合法时抛 LineupError（逐格列出）。"""
    units, progressions, warnings, _info = side_build(src, side, team, plugins)
    return units, progressions, warnings


def side_build(src, side, team, plugins=None):
    """一方阵容 → (单位列表, 养成编码, warnings, info)；统一有效值入口（P06/P08）。

    info 以 uid 为键，见 `unit_build`。方案只替换对应来源、覆盖直接替换面板值（不叠加），
    手动插件清单在装配前先做库内校验。
    """
    dictionary = src.get("dictionary") or {}
    formation = side.get("formation") or {}
    extras = side.get("extras") or {}
    hero_sid = _int_or_none(((formation.get("sc") or {}).get("h") or {}).get("i"))
    hero = hero_entry(src, hero_sid) if hero_sid else None
    units, progressions, warnings, errors, info = [], {}, [], [], {}
    pending = []                                   # (主精灵 entry, 关联 entry, 关联种类)
    for entry in formation.get("ps") or []:
        pending.append((entry, None, None))
        if isinstance(entry.get("a"), dict):
            kind = LINK_KINDS.get(entry.get("ar"), "契约")
            if entry.get("ar") == 2:
                kind = carry_kind(src, entry.get("r"), entry["a"].get("r"))
                if "carry" not in src:
                    kind = "神使"
                if kind is None:
                    errors.append("%s %s 号格：不能携带该精灵（不在官方携带配置）" % (SIDE_NAMES[team], entry["p"]))
                    continue
            pending.append((entry["a"], entry, kind))
    owners, templates = {}, {}
    for entry, owner_entry, kind in pending:
        linked = owner_entry is not None
        fid = (200 if linked else 100) + int(entry["p"])
        key = ("a%d" if linked else "p%d") % entry["p"]
        where = "%s %s 号格单位（%s）" % (SIDE_NAMES[team], entry["p"], ROLE_NAMES.get("link" if linked else None))
        extra = extras.get(key) or {}
        if str(entry.get("r")) not in dictionary:
            errors.append("%s：raceId %s 不在图鉴" % (where, entry.get("r")))
            continue
        codes = None
        if int(entry["r"]) == WHITEBOARD_RACE:
            unit = _whiteboard_unit(src, entry, extra, team, fid, hero, errors)
            override = dict(unit.get("panel_override") or {})
            built = {"key": key, "panel": unit.get("panel"), "overridden": unit.get("panel"),
                     "override": override,
                     "panel_source": dict(unit.get("panel_source") or {}),
                     "schemes": normalize_schemes(extra.get("schemes")),
                     "scheme": active_index(extra), "scheme_used": None, "unmodeled": [],
                     "warnings": []}
        else:
            unit, codes = _template_unit(src, entry, team, fid, errors, where)
            if unit is None:
                continue
            progressions[unit["uid"]] = codes
            warnings += unit.pop("_template_warnings", [])      # 模板面板的解析警告（与 from_report --trial 一致）
            try:
                codes, built = unit_build(src, key, extra, entry["r"], codes, where)
            except LineupError as e:
                errors += e.details
                continue
            progressions[unit["uid"]] = codes
            warnings += built.get("warnings") or []
            if built.get("panel") is not None:
                unit["panel"] = _panel_keys(built["panel"])
            if built.get("overridden") is not None:
                unit["panel"] = _panel_keys(built["overridden"])
            if built.get("override"):
                # 空 dict 表示清除覆盖；来源逐字段标注，保证预览与运行读到同一份面板
                unit["panel_source"] = dict(built["panel_source"])
                unit["panel_override"] = dict(built["override"])
        for pid in _plugin_specs_of(extra, where, plugins, errors):
            unit.setdefault("plugins", []).append(pid)
        visible = True
        if linked:
            owner = owners.get(id(owner_entry))
            if owner is not None:
                visible = attach_carry(src, owner, unit, kind)
                built.update({"carry_kind": kind, "owner_uid": owner["uid"], "unit": unit})
        else:
            owners[id(entry)] = unit
        templates[unit["uid"]] = built
        if not linked or visible:
            units.append(unit)
    if errors:
        raise LineupError("；".join(errors), errors)
    fill_initial(src, units, hero)
    return units, progressions, warnings, templates


def fill_initial(src, units, hero):
    """补计算开战值与执行基值，并区别于战报快照。

    显示值含常驻天命、书灵、英雄技和防暴率；runtime 基值只含面板生命，
    computed 允许条件开战插件继续结算，英雄定值与防暴率由 defer_hp 元数据延后处理。
    定值生命按实测顺序拆开：英雄技 5 万参与防暴率 ×1.25，超级英雄（龙尊）5 万在乘完之后再加
    （post_rate_hp；bi_44822489160 五只单位逐只精确到个位）。
    天觉模板同样保留自己的面板和养成；超级英雄由引擎按时序加入。
    hero 是该阵营的 hero_entry（可为 None）；units 只放同一阵营的单位。
    """
    dictionary = src.get("dictionary") or {}
    all_units = carried_units(units)
    from .carry_runtime import hero_hp_value
    super_hp = 0
    for owner in units:
        if _base_of(src, owner["race_id"]) != 7580:
            continue
        meta = (src.get("almighty") or {}).get(owner["race_id"]) or owner.get("almighty")
        amount = hero_hp_value(meta)
        if amount is not None:
            super_hp = amount
            break
    for unit in all_units:
        initial = unit.get("initial")
        if unit["race_id"] == WHITEBOARD_RACE and initial and initial.get("computed"):
            # 白板基数含自己的5544与普通英雄，不是战报快照；超级英雄只加在展示值。
            previous = initial.get("display_super_hp", 0)
            initial["max_hp"] += super_hp - previous
            initial["hp"] += super_hp - previous
            initial["display_super_hp"] = super_hp
            continue
        if unit.get("initial") is not None or not (unit.get("panel") or {}).get("生命"):
            continue                               # 白板等已写开战状态；没有面板的交给引擎报告
        _legend_id, legend_rate = _legend(src, unit["race_id"])
        # 该条件生命来自已登记的7573天命原文，展示同样采用实际阵容判断。
        if _base_of(src, unit["race_id"]) == 7573 and any(
                other is not unit and _base_of(src, other["race_id"]) in (7573, 7580) for other in units):
            text = _skill_desc(src, _legend_id)
            if "若己阵使用了灵初路因加德" in text:
                rate = re.search(r"生命值?[和与]生命值?上限提升(\d+)%", text)
                if rate:
                    legend_rate += int(rate.group(1)) / 100.0
        book_rate = 0.0
        if unit.get("book_race") is not None:
            book_rate = (book_effects_for(src, unit["race_id"], unit["book_race"]) or {}).get("hp_rate", 0.0)
        for other in units:
            rel = other.get("relation") or {}
            if rel.get("kind") == "神使" and rel.get("owner") == unit["uid"]:
                book_rate = companion_hp_rate(int(template_key(unit["race_id"], dictionary)),
                                              int(template_key(other["race_id"], dictionary)))
        # 2026-12-05（SIM-1）：超级英雄（7580）的定值生命**不参与**防暴率 ×1.25，必须在相乘之后
        # 再加（bi_44822489160 五只单位逐只精确到个位；旧写法把它和英雄技定值合并后一起乘，
        # 防暴率 ≥200% 的单位每只多 12,500）。天觉模板沿用旧口径：它把两类定值都并进面板。
        hero_hp = int((hero or {}).get("hp") or 0)
        hp_bonus = hero_hp
        post_rate_hp = super_hp
        display_panel = dict(unit["panel"])
        if (unit.get("relation") or {}).get("kind") == "天觉契约":
            display_panel["生命"] += hero_hp + super_hp
            hp_bonus = 0
            post_rate_hp = 0
        state = initial_state(display_panel, 0.0, legend_rate, hp_bonus,
                              int((hero or {}).get("stats") or 0), book_rate=book_rate,
                              post_rate_hp=post_rate_hp)
        runtime_hp = math.floor(unit["panel"]["生命"])
        anti_crit_rate = 0.25 if (unit["panel"].get("防暴率") or 0) >= 2.0 - 1e-9 else 0.0
        unit["initial"] = {"max_hp": state["max_hp"], "hp": state["hp"], "vigour": state["vigour"], "shield": 0,
                           "computed": True, "runtime_max_hp": runtime_hp, "runtime_hp": runtime_hp,
                           "defer_hp": True, "hero_hp": int((hero or {}).get("hp") or 0),
                           "anti_crit_hp_rate": anti_crit_rate}


SCENE_LINEUPS = {"精灵试用": None, "排位赛": "6+1", "经典竞技场": "6+1", "传奇竞技场": "5+1"}


def _is_slot(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 8


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _unselected(value):
    """`sc.h.i`/`sc.p.i` 的 -1（或 0）= 未选择（规格 2026-10-09 第三节第 5 条）。"""
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value in (-1, 0))


def _pet_of(src, race):
    return (src.get("dictionary") or {}).get(str(race)) or {}


def _grantor_link(entry):
    """formation.ps 的一项 → (主人, 关联精灵, 关系种类)；畸形返回 None。"""
    ar = entry.get("ar")
    if ar is not None and (isinstance(ar, bool) or ar not in (0, 1, 2)):
        return None
    linked = entry.get("a")
    if not isinstance(linked, dict) or not _is_slot(linked.get("p")):
        return None
    race = linked.get("r")
    if isinstance(race, bool) or not isinstance(race, int):
        return None
    return (entry, linked, LINK_KINDS.get(ar) or "契约")


def hero_grantor_entries(entries, links=None):
    """主条目 + 可授予的独立契约/召唤；缺省 links 时从 formation.ps 的 a/ar 展开。

    只收结构合法的关联（`ar` 为 None/0/1/2、`a` 是对象、格号合法、raceId 是整数）：
    导入数据可能有畸形关联，跳过即可，既不能崩，也不能让它冒充授予者。
    """
    entries = [entry for entry in (entries or ()) if isinstance(entry, dict)]
    if links is None:
        links = []
        for entry in entries:
            item = _grantor_link(entry)
            if item is not None:
                links.append(item)
    out = list(entries)
    for _owner, linked, kind in links:
        if kind not in GRANTER_CONTRACT_KINDS or not isinstance(linked, dict):
            continue
        if not _is_slot(linked.get("p")):
            continue
        race = linked.get("r")
        if isinstance(race, bool) or not isinstance(race, int):
            continue
        item = dict(linked)
        item["relation_kind"] = kind
        out.append(item)
    return out


def hero_candidates(src, team_entries):
    """本方主精灵与独立契约/召唤精灵中「具有官方超级英雄职业成分且有非零英雄技」的单位
    → {技能号: [授予说明]}（P03）。

    返回 (候选, 无资格集合)：候选里的键是合法英雄技号，值是授予者描述列表（按技能号去重）；
    同技能多个授予者只列一次。皮肤按本体的英雄技解析（灵初皮肤 `heroSkillNo` 常为 0，
    真正带英雄技的是本体记录），但**单位保留自己的 race_id**。
    """
    job_types = src.get("job_types")
    granted, all_skills = {}, {}
    for entry in team_entries:
        relation_kind = entry.get("relation_kind")
        if relation_kind is not None and relation_kind not in GRANTER_CONTRACT_KINDS:
            continue
        race = entry.get("r")
        pet = _pet_of(src, race)
        base_pet = _pet_of(src, _base_of(src, race))
        skill = pet.get("heroSkillNo") or base_pet.get("heroSkillNo") or 0
        try:
            skill = int(skill)
        except (TypeError, ValueError):
            skill = 0
        job = pet.get("job") or base_pet.get("job")
        where = "%d 号格 %s" % (entry.get("p", -1), pet.get("orgName") or base_pet.get("orgName") or race)
        if skill:
            all_skills.setdefault(skill, []).append(where)
        ok, _why = hero_grantor(job, skill, job_types)
        if ok and where not in granted.setdefault(skill, []):
            granted[skill].append(where)
    return granted, all_skills


def summoner_report(src):
    """有官方召唤关系的主体 → {本体 raceId: {"rank", "has_relation", "is_summoner"}}（P10）。"""
    out = {}
    for owner, row in ((src.get("summon_coeffs") or {}).get("summoners") or {}).items():
        pet = _pet_of(src, owner)
        rank = summoner_rank(pet.get("job"), src.get("job_types"))
        out[int(owner)] = {"rank": 0 if rank == 0 else 1, "has_relation": bool(row),
                           "is_summoner": rank == 0}
    return out


def _validate_side_entries(src, side, team, errors, plugins):
    """结构化校验（P02/P03/P06/P08/P10/P11）：
    按身份分组去重、英雄技资格、召唤契约、携带关系、养成方案、面板覆盖、附加项与插件合法性。
    返回 (主精灵 entry 列表, 关联 entry 列表)，供上层复用。
    """
    name = SIDE_NAMES[team]
    dictionary = src.get("dictionary") or {}
    formation = (side.get("formation") or {}) if isinstance(side, dict) else {}
    extras = (side.get("extras") or {}) if isinstance(side, dict) else {}
    entries, links = [], []
    for entry in formation.get("ps") or []:
        if not isinstance(entry, dict) or not _is_slot(entry.get("p")) or not isinstance(entry.get("r"), int):
            continue
        entries.append(entry)
        if isinstance(entry.get("a"), dict) and _is_slot(entry["a"].get("p")) \
                and isinstance(entry["a"].get("r"), int):
            links.append((entry, entry["a"], LINK_KINDS.get(entry.get("ar")) or "契约"))

    # 1) 按**身份分组**（base_race）归一去重：独立占格单位之间、真实神使之间各自去重，
    #    两组之间允许同本体共存（规格第 3 节）。「神使」须 ar=2、同格且官方类型为神使；
    #    `ar=2` 却写了别的格（畸形/导入数据）实际会独立占格，按独立单位计入并另报结构错误。
    #    seats 每项 = (格号, raceId, 位置说明, 身份组, extras 键)；
    #    extras 键的口径：主精灵与同格神使都是 p<格>，独立占格的契约/召唤是 a<自己的格>。
    seats = []
    for entry in entries:
        # 格号对外一律 1 基（内部 p 是 0 基）
        seats.append((entry["p"], entry["r"], "%d 号格主精灵" % (entry["p"] + 1), "独立", "p%d" % entry["p"]))
    for entry, a, kind in links:
        same_cell = (entry.get("ar") == 2 and a["p"] == entry["p"]
                     and carry_kind(src, entry["r"], a["r"]) == "神使")
        if entry.get("ar") == 2 and a["p"] != entry["p"]:
            errors.append("%s %d 号格的神使应与主人同格，记录写的是 %d 号格（会当成独立占格单位处理）"
                          % (name, entry["p"] + 1, a["p"] + 1))
        seats.append((a["p"], a["r"],
                      "%d 号格%s精灵（%d 号格的关联）" % (a["p"] + 1, kind, entry["p"] + 1),
                      "神使" if same_cell else "独立", "a%d" % a["p"]))
    errors += _seat_duplicate_errors(src, name, seats)
    by_base = {}
    for slot, race, where, _group, key in seats:
        base = _base_of(src, race)
        by_base.setdefault(base, []).append({"slot": slot, "race": race, "where": where, "key": key,
                                             "name": _pet_of(src, race).get("orgName") or str(race)})

    # 2) 每方最多一只白板精英，包括关联位置（去重后仍要按本体计数）
    whiteboards = [it for items in by_base.values() for it in items if it["race"] == WHITEBOARD_RACE]
    if len(whiteboards) > 1:
        errors.append("%s：白板精英每方最多 1 只（现有 %d 只：%s）"
                      % (name, len(whiteboards), "、".join(x["where"] for x in whiteboards)))

    # 3) 英雄技资格（P03）：必须由本方主精灵或独立契约/召唤精灵中具有官方超级英雄职业成分
    #    且有非零英雄技者授予
    hero_sid = ((formation.get("sc") or {}).get("h") or {}).get("i")
    errors += _hero_errors(src, hero_grantor_entries(entries, links), hero_sid, name)

    # 4) 关联合法性：契约/召唤按召唤表；携带（ar=2）按 CarryConfigXML 精确匹配
    errors += _relation_errors(src, entries, links, name)

    # 5) 附加项：字段结构、面板覆盖、养成方案、插件清单
    keys = set(it["key"] for items in by_base.values() for it in items)
    cfg = src.get("cfg")
    for key, extra in (extras or {}).items():
        if key not in keys:
            errors.append("%s：附加项 %s 对应的格子没有精灵" % (name, key))
            continue
        if not isinstance(extra, dict):
            errors.append("%s：附加项 %s 应为对象" % (name, key))
            continue
        unknown = sorted(set(extra) - set(EXTRA_KEYS))
        if unknown:
            errors.append("%s %s 的附加项字段 %s 不认识（合法：%s）"
                          % (name, key, "、".join(unknown), "、".join(EXTRA_KEYS)))
        for field in ("plugins_add", "plugins_remove"):
            value = extra.get(field, [])
            if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
                errors.append("%s %s 的 %s 应为字符串列表" % (name, key, field))
                continue
            for pid in value:
                _check_unit_plugin_id(pid, "%s %s" % (name, key), field, plugins, errors)
        race = next((it["race"] for items in by_base.values() for it in items if it["key"] == key), None)
        if race is not None:
            _clean, messages = _panel_override_raw(extra, race, "%s %s" % (name, key))
            errors += messages
            _schemes, _index, messages, _drafts = check_scheme(extra, src, race, cfg,
                                                              "%s %s" % (name, key))
            errors += messages
        _plugin_specs_of(extra, "%s %s" % (name, key), plugins, errors)

    # 6) 场景插件开关（P01/P02）：同项去重、不存在的 ID 与错误种类报中文错误
    for field in ("scene_plugins_add", "scene_plugins_off"):
        value = (side.get(field) if isinstance(side, dict) else None) or []
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            errors.append("%s：%s 应为插件 ID 字符串数组" % (name, field))
            continue
        seen = set()
        for pid in value:
            if pid in seen:
                errors.append("%s：%s 里的插件 %s 重复" % (name, field, pid))
                continue
            seen.add(pid)
            if plugins is not None and pid not in plugins:
                errors.append("%s：%s 里的插件 %s 不存在（场景开关只支持场景插件：%s）"
                              % (name, field, pid,
                                 "、".join(sorted(k for k in plugins if _is_scene_plugin(k))) or "无"))
            elif plugins is not None and not _is_scene_plugin(pid):
                errors.append("%s：%s 里的 %s 不是场景插件（场景插件前缀是 `scene.`）" % (name, field, pid))
    return entries, links


def _hero_errors(src, entries, hero_sid, name):
    """英雄技资格错误（试用与 PVP 共用同一套判定）。"""
    if _unselected(hero_sid):
        return []
    granted, all_skills = hero_candidates(src, entries)
    try:
        hero_sid = int(hero_sid)
    except (TypeError, ValueError):
        return ["%s：英雄技号 %r 不是整数" % (name, hero_sid)]
    if hero_sid in granted:
        return []
    if hero_sid in all_skills:
        return ["%s：英雄技 %d 的精灵 %s 没有官方超级英雄职业成分，不能授予英雄技"
                % (name, hero_sid, "、".join(all_skills[hero_sid]))]
    return ["%s：英雄技 %d 没有对应的上阵超级英雄（候选：%s）"
            % (name, hero_sid,
               "、".join("%d（%s）" % (k, "、".join(v)) for k, v in sorted(granted.items())) or "无")]


def _relation_errors(src, entries, links, name, warnings=None):
    """关联关系合法性（试用与 PVP 共用）：`ar=2` 按 CarryConfigXML；契约/召唤按召唤表。

    召唤表整张不可用（`None`/空）时**跳过该项**并往 `warnings` 记「关系未知」——不能因为读不到配置
    就把合法阵容判成非法；表已加载时它就是完整的官方证据：主人没有行、或行里没有该契约都要拒绝。
    `links` 里的 raceId 必须是**实际实例**的 raceId（PVP 我方是背包实例，不是代码里的本体号）。
    """
    errors = []
    for entry, a, kind in links:
        owner_race, linked_race = entry["r"], a["r"]
        if entry.get("ar") == 2:
            found = carry_kind(src, owner_race, linked_race)
            if found is None:
                errors.append("%s %d 号格：%s 不能携带 %s（不在官方携带配置 CarryConfigXML）"
                              % (name, entry["p"], owner_race, linked_race))
            elif found not in MODELED_KINDS:
                errors.append("%s %d 号格：%s 携带 %s 的官方类型是「%s」，本轮还没建模（只能作为%s上场）"
                              % (name, entry["p"], owner_race, linked_race, found, "、".join(MODELED_KINDS)))
            elif found in ("天觉召唤", "书灵"):
                reason = carry_support_reason(src, owner_race, linked_race)
                if reason:
                    errors.append("%s %d 号格：%s" % (name, entry["p"], reason))
            continue
        summoners = ((src.get("summon_coeffs") or {}).get("summoners") or {})
        if not summoners:
            if warnings is not None:
                warnings.append("%s %d 号格：召唤表 SummonConfig 不可用，%s 与 %s 的%s关系未知（未校验）"
                                % (name, entry["p"], owner_race, linked_race, kind))
            continue
        owner_base = _base_of(src, owner_race)
        if owner_base not in summoners:
            # 召唤表已完整加载（正系数配对都在里面）却没有这位主人的行 = 官方没有给它任何召唤关系
            errors.append("%s %d 号格：%s 在召唤表里没有任何召唤关系，不能%s %s（不在召唤表 SummonConfig）"
                          % (name, entry["p"], owner_race, kind, linked_race))
            continue
        if _base_of(src, linked_race) not in summoners[owner_base]:
            errors.append("%s %d 号格：%s 的召唤表里没有 %s，不能%s（不在召唤表 SummonConfig）"
                          % (name, entry["p"], owner_race, linked_race, kind))
    return errors


def _formation_slots(src, decoded, roster, instance_choice=None):
    """阵型代码 + 背包（含 `instance_choice`）→ build_slots 的 9 个格子。

    与 `from_formation` 共用实例分配口径；背包实例不足时保留冲突供校验诊断。
    """
    from aoqi_client.formation_code import build_slots, independent_instance_ids

    info = race_info(src.get("dictionary") or {})
    pets = list((roster or {}).get("pets") or [])
    by_base = pets_by_base(pets, info)
    for base, iid in (instance_choice or {}).items():
        chosen = [p for p in pets if p["instance_id"] == iid]
        if chosen:
            by_base[int(base)] = chosen
    slots, _warnings = build_slots(decoded, by_base, info, independent_instance_ids(decoded, info, by_base))
    return slots


def actual_formation(src, decoded, roster, instance_choice=None):
    """按**实际解析出的背包实例**列出我方主精灵与关联（`from_formation` 真正会上场的单位）。

    返回 (主精灵 entries, 关联 links)：
    - 主精灵：有实例、且不是被其他格关联进来的独立占格契约/召唤精灵（同格神使不影响主人身份）；
    - 关联：主人与关联精灵**都有实例**时才建立（与 `from_formation` 一致），raceId 一律取实例自身的
      raceId（皮肤保留皮肤号），携带资格据此按 CarryConfigXML 精确匹配，不用本体号代替。
    entries 里的每项带 `iid`；links 是 `(主人 entry, 关联 entry, 关系)`，关联 entry 的 `p` 是它实际占的格。
    """
    slots = _formation_slots(src, decoded, roster, instance_choice)
    ar_of = {e.get("p"): e.get("ar") for e in decoded.get("ps") or [] if isinstance(e, dict)}
    slot_of_instance = {s["pet"]["instance_id"]: s["slot"] for s in slots if s["pet"] is not None}
    entries, links = [], []
    for s in slots:
        if s["pet"] is None:
            continue
        called_by_other = [o for o, _k in (s.get("link_owners") or []) if o != s["slot"]]
        if not called_by_other:
            entries.append({"p": s["slot"], "r": s["pet"]["race_id"], "iid": s["pet"]["instance_id"]})
    for s in slots:
        if not s.get("link_type") or s.get("link_pet") is None or s["pet"] is None:
            continue
        link_pet = s["link_pet"]
        owner = {"p": s["slot"], "r": s["pet"]["race_id"], "iid": s["pet"]["instance_id"],
                 "ar": ar_of.get(s["slot"])}
        linked = {"p": slot_of_instance.get(link_pet["instance_id"], s["slot"]), "r": link_pet["race_id"],
                  "iid": link_pet["instance_id"]}
        links.append((owner, linked, s["link_type"]))
    return entries, links


def _seat_duplicate_errors(src, name, seats):
    """同身份组内按本体去重；组间（独立单位 ↔ 同格神使）允许同本体共存。

    `seats` 是 `(格号, raceId, 位置说明, 身份组)`；身份组 `独立` = 主精灵与独立占格的契约/召唤精灵，
    `神使` = 与主人同格且官方携带类型确认为神使的单位；天觉召唤/书灵仍参与原本体去重。
    规格第 3 节：独立占格单位之间仍按本体去重，真实神使之间仍按本体去重，两组之间允许共存；
    皮肤与多实例都归到本体，不能靠 raceId 不同绕过组内限制。
    同一只精灵的**不同形态**（官方 `MultipleFormPetConfig.FORM_CONF` 同组）也算同一本体。
    """
    errors = []
    groups = {}
    for seat in seats:
        slot, race, where, group = seat[:4]           # extras 键等附加项不参与去重
        groups.setdefault(group, {}).setdefault(_identity_of(src, race), []).append({"slot": slot, "where": where})
    for group in sorted(groups):
        for base, items in sorted(groups[group].items()):
            if len(items) < 2:
                continue
            first = items[0]
            for item in items[1:]:
                errors.append("%s：本体 %s 重复上阵——%s，%s 不能再上"
                              "（每方每个身份下同一本体只能上一只；皮肤、背包实例与同一只的不同形态都算同一本体）"
                              % (name, base, first["where"], item["where"]))
    return errors


def _instance_reuse_errors(src, decoded, slots, name):
    """同一背包实例被两个不同身份引用时拒绝（规格第 3 节最后一段）。

    校验和构建共用实例避让分配；背包不足时仍可能退回已占实例，必须阻止两个身份落成同一 uid。
    判定口径：
    - 主精灵与独立占格的契约/召唤：实例按**自己占的格**登记（独立关联记 `a.p`，它与该格主站位
      是同一只、同一个身份），同一个实例落在**两个不同的格**才是撞车；
    - 与主人同格的携带单位：不能复用任何独立单位的实例，包括主人自身。
    """
    slots_by_instance = {}
    for s in slots:
        if s.get("base_race_id") is None:
            continue
        pet = s.get("pet") or {}
        if pet.get("instance_id") is not None:
            slots_by_instance.setdefault(pet["instance_id"], set()).add(s["slot"])
    carry = []                                        # (主人格, 实例ID) 同格携带单位
    for e in decoded.get("ps") or []:
        if not isinstance(e, dict) or not isinstance(e.get("a"), dict):
            continue
        p = e.get("p")
        if not isinstance(p, int) or not 0 <= p <= 8:
            continue
        link = slots[p].get("link_pet") or {}
        iid = link.get("instance_id")
        if iid is None or not slots[p].get("link_type"):
            continue
        ap = e["a"].get("p")
        if ap == p:
            carry.append((p, iid))
        else:
            # 独立占格的关联精灵站在 a.p（缺失按主人格兜底，畸形结构另有报错）
            slots_by_instance.setdefault(iid, set()).add(ap if isinstance(ap, int) else p)
    errors = []
    for iid, at in sorted(slots_by_instance.items(), key=lambda kv: str(kv[0])):
        if len(at) < 2:
            continue
        errors.append("%s：同一个背包实例 %s 被 %s 同时当作两个身份（实例只能解析出一个身份）："
                      "同一本体在本方既作独立占格单位又作携带单位时，需要背包里有两只，"
                      "并确保「PVP 实例选择」未把该本体限制为单只实例"
                      % (name, iid, "、".join("%d 号格" % (x + 1) for x in sorted(at))))
    # 同格携带单位与主人也必须拥有不同的 uid。
    for p, iid in carry:
        others = sorted(slots_by_instance.get(iid) or set())
        if not others:
            continue
        errors.append("%s：%d 号格的携带单位与 %d 号格用了同一个背包实例 %s（实例只能解析出一个身份）："
                      "同一本体在本方既作独立占格单位又作携带单位时，需要背包里有两只，"
                      "并确保「PVP 实例选择」未把该本体限制为单只实例" % (name, p + 1, others[0] + 1, iid))
    carry_owners = {}
    for p, iid in carry:
        carry_owners.setdefault(iid, set()).add(p)
    for iid, owners in carry_owners.items():
        if len(owners) > 1:
            errors.append("%s：多个主人携带了同一个背包实例 %s（实例只能解析出一个身份）" % (name, iid))
    return errors


def _validate_decoded_formation(src, code, roster, instance_choice=None, name="左阵", warnings=None,
                                extras=None, mode=None, bans=None, mode_rule=None):
    """**按实际阵型代码 + 背包**校验 PVP 我方：英雄技资格、携带/召唤关系、本体去重、白板数量。

    与 `validate_side` 是同一套判定，区别只是数据来源：PVP 我方没有请求里的 `formation.ps`，
    站位由阵型代码 + 背包（含 `instance_choice`）决定。英雄技资格与关联关系都按**最终解析出的实例**
    判定：授予者可以是主精灵，也可以是**实际建立**的独立契约/召唤精灵（未拥有、未建立关系的不能授予；
    皮肤主人按皮肤自己的 raceId 查携带配置）。返回中文错误列表（空即通过）。

    `extras`（左阵 Side 的附加项）给出时，星轮闪耀上限按「背包实例的星轮编码 → 当前方案的 astrolabe
    替换」这条**最终生效**链路检查（方案没给 astrolabe 时就是背包来源，不能绕过）。
    """
    try:
        decoded = decode(code)
    except FormationCodeError as e:
        return ["%s：阵型代码无法解析：%s" % (name, e)]
    _mode, _rule, _bans = _resolve_mode(mode, bans, mode_rule)
    dictionary = src.get("dictionary") or {}
    errors = []
    # 代码里的编号必须在图鉴：伪造的编号解析不出实例，不检查就会绕过一切校验
    errors += _occupancy_errors(decoded, 0, name=name)
    for entry in decoded.get("ps") or []:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("r"), int) and str(entry["r"]) not in dictionary:
            errors.append("%s %s 号格：raceId %s 不在图鉴" % (name, entry.get("p"), entry["r"]))
        a = entry.get("a")
        if isinstance(a, dict) and isinstance(a.get("r"), int) and str(a["r"]) not in dictionary:
            errors.append("%s %s 号格：关联精灵 raceId %s 不在图鉴" % (name, entry.get("p"), a["r"]))
    entries, links = actual_formation(src, decoded, roster, instance_choice)
    seats, seen = [], set()
    for e in entries:
        seats.append((e["p"], e["r"], "%d 号格主精灵" % (e["p"] + 1), "独立"))
        seen.add(e["iid"])
    for _owner, linked, kind in links:
        if linked["iid"] in seen:
            continue
        seen.add(linked["iid"])
        actual_kind = carry_kind(src, _owner["r"], linked["r"]) if _owner.get("ar") == 2 else kind
        seats.append((linked["p"], linked["r"], "%d 号格%s精灵" % (linked["p"] + 1, kind),
                      "神使" if actual_kind == "神使" else "独立"))
    errors += _seat_duplicate_errors(src, name, seats)
    errors += _instance_reuse_errors(src, decoded, _formation_slots(src, decoded, roster, instance_choice), name)
    whiteboards = [x for x in seats if x[1] == WHITEBOARD_RACE]
    if len(whiteboards) > 1:
        errors.append("%s：白板精英每方最多 1 只（现有 %d 只）" % (name, len(whiteboards)))
    errors += _hero_errors(src, hero_grantor_entries(entries, links),
                           ((decoded.get("sc") or {}).get("h") or {}).get("i"), name)
    errors += _relation_errors(src, entries, links, name, warnings)
    # 主人或关联精灵未拥有时实际不会建立关系，但代码本身声明的组合仍要合法（伪造组合不能因「未拥有」放行）；
    # 这里只能用代码里的本体号，已经按实例校验过的格不再重复检查。
    formed = {owner["p"] for owner, _linked, _kind in links}
    code_links = []
    for entry in decoded.get("ps") or []:
        a = entry.get("a") if isinstance(entry, dict) else None
        if not isinstance(a, dict) or not isinstance(a.get("r"), int) or not isinstance(entry.get("r"), int) \
                or entry.get("p") in formed or str(a["r"]) not in dictionary:
            continue
        code_links.append((entry, a, LINK_KINDS.get(entry.get("ar")) or "契约"))
    errors += _relation_errors(src, entries, code_links, name, warnings)
    errors += _pvp_astrolabe_quota_errors(src, roster, instance_choice, decoded, extras, name)
    # 幻元技：按**实际解析出的背包实例**校验施放者与下标（皮肤按皮肤自己的 transformSkillNo，不按本体猜）
    mains = {e["p"]: {"r": e["r"]} for e in entries}
    side = {"formation": {"ps": decoded.get("ps"), "sc": decoded.get("sc")}}
    transform_errors, _found = _side_transform_errors(
        src, side, name, mains, self_element_skill_ids(src), warnings=warnings,
        casters=_transform_casters(mains, links, src))
    errors += transform_errors
    if not _bans.is_empty():
        # 禁用名单按**实际解析出的实例 raceId** 归并（皮肤按本体一起拦），代码里的伪造组合也照拦
        errors += _ban_errors(src, decoded, name, _bans)
    return errors


def _pvp_astrolabe_quota_errors(src, roster, instance_choice, decoded, extras, name):
    """PVP 我方每只上阵单位的星轮闪耀上限（按背包实例的**最终生效**编码算）。

    方案给了 `astrolabe` 时以方案为准（`validate_pvp_left` 的方案校验已经覆盖），这里只补
    「沿用背包来源」的情况：默认背包、导入代码、localStorage 都不能绕过闪耀上限（规格 §1.3/§1.5）。
    """
    extras = extras if isinstance(extras, dict) else {}
    pets = {p.get("instance_id"): p for p in ((roster or {}).get("pets") or [])
            if isinstance(p, dict) and p.get("instance_id") is not None}
    roles = unit_roles(src, encode(decoded), roster, instance_choice)
    errors, checked = [], set()
    for key, role in roles.items():
        iid = role.get("instance_id")
        pet = pets.get(iid)
        if not isinstance(pet, dict):
            continue
        if iid in checked:
            continue
        checked.add(iid)
        # 独立关联精灵可能同时有 pN/aN 别名，按实际传入的别名取附加项；
        # 主人与同格神使各自绑定自己的实例，不能混用附加项。
        keys = [k for k, value in roles.items() if value.get("instance_id") == iid]
        extra = next((extras[k] for k in keys if k in extras), {}) or {}
        if not isinstance(extra, dict):
            continue  # 附加项结构错误由 validate_pvp_left 给出中文原因。
        try:
            schemes = normalize_schemes(extra.get("schemes"))
            index = active_index(extra)
        except (SchemeError, TypeError, ValueError):
            continue                                   # 方案结构本身的问题由 check_scheme 报
        scheme = schemes[index] if 0 <= index < len(schemes) else normalize_scheme(None)
        if scheme.get("astrolabe") is not None:
            continue
        code = (pet.get("raw") or {}).get("astrolabe")
        where = "%s %d 号格 %s（背包来源的星灵）" % (name, role["slot"], pet.get("race_id"))
        errors += validate_astrolabe_code(code, src, pet.get("race_id"),
                                          src.get("cfg"), where=where)
    return errors


def _transform_entries(side):
    """Side 的 `formation.sc.ts.s` → 条目列表（结构不对时返回 None，由调用方按既有校验报错）。"""
    formation = side.get("formation") if isinstance(side, dict) else None
    sc = (formation or {}).get("sc")
    ts = sc.get("ts") if isinstance(sc, dict) else None
    specs = ts.get("s") if isinstance(ts, dict) else None
    if specs is None:
        return []
    return specs if isinstance(specs, list) else None


def _entry_slot(entry):
    """转换技条目选中的格子编号；不是 0–8 的整数时返回 None。"""
    selected = entry.get("s") if isinstance(entry, dict) else None
    first = selected[0] if isinstance(selected, list) and selected and isinstance(selected[0], dict) else {}
    slot = first.get("p")
    return slot if _is_slot(slot) else None


def _transform_casters(mains, links, src=None):
    """主精灵 + **独立占格的契约/召唤精灵** → {格号: {"p": 格号, "r": raceId}}，供转换技授予/施放校验。

    神使与主人同格、不占自己的格，不进施放者池；`ar=2` 却写了别的格的结构错误按独立占格处理
    （与 `_validate_side_entries` 的 seats 口径一致）。契约兽的元能技/幻元技/英雄技都可用（主人口径 2026-11-16）。
    """
    out = {}
    for slot, occupant in (mains or {}).items():
        if isinstance(occupant, dict) and occupant.get("r") is not None:
            out[slot] = {"p": slot, "r": occupant.get("r")}
    for item in links or ():
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        entry, linked = item[0], item[1]
        if not isinstance(linked, dict) or not _is_slot(linked.get("p")) \
                or isinstance(linked.get("r"), bool) or not isinstance(linked.get("r"), int):
            continue
        same_cell = (entry.get("ar") == 2 and linked.get("p") == entry.get("p")
                     and carry_kind(src, entry.get("r"), linked.get("r")) == "神使")
        if same_cell:
            continue
        out.setdefault(linked["p"], {"p": linked["p"], "r": linked["r"]})
    return out


def _side_transform_errors(src, side, name, mains, self_skill_ids, warnings=None, casters=None):
    """转换技条目校验（试用与 PVP 我方都是**拒绝**，不是警告）。

    `mains` 是主精灵（键为格号）；`casters` 缺省时等于 `mains`，给出时应包含**主精灵与独立占格的
    契约/召唤精灵**——元能技的施放者（元素师/赋能师）与幻元技的施放者（幻元师）都可以是契约兽
    （主人 2026-11-16 口径：契约兽的元能技、幻元技、英雄技都可用）。主精灵优先（契约兽自己占格，
    与主人不同格，实际不会撞）。

    规则：
    - 元能技（元素技/赋能技，非幻元技）：必须被本方某只上阵主精灵或独立契约/召唤精灵按实际 raceId 的
      element_skill_of 持有；否则拒绝。转换技配置表不可用时不能判定：只给警告，不拒绝。
    - 幻元技：`p` 必须是本方主精灵或独立契约/召唤精灵所在格（幻元技的 `p` 是施放者自己），且该格精灵按
      实际 raceId 的 `transformSkillNo` 恰好持有这个幻元技；
    - 幻元技：同一施放者格至多一条，出现两条则拒绝（「幻元技施放者 N 号格重复」）；
    - 幻元技：`i` 必须是配置可选属性列表里的下标；
    - 同一只精灵不能同时被元素技与幻元技改属性（元素技目标格 ∩ 幻元技施放者格 = 空）。

    返回 (错误列表, 幻元技技能号集合)。`self_skill_ids` 是后端给的幻元技技能号集合。
    """
    specs = _transform_entries(side)
    if specs is None:
        return ["%s：阵型代码里的元素技列表 ts.s 格式不对" % name], set()
    # 授予者/施放者池：缺省只有主精灵；上层给出 casters 时还包含**独立占格的契约/召唤精灵**
    # （契约兽可以是元素师/赋能师/幻元师，主人口径 2026-11-16）。主精灵优先，同格只留一个。
    pool = {}
    for slot, occupant in (mains or {}).items():
        if isinstance(occupant, dict) and occupant.get("r") is not None:
            pool[slot] = occupant
    for slot, occupant in (casters or {}).items():
        if slot in pool or not isinstance(occupant, dict) or occupant.get("r") is None:
            continue
        pool[slot] = occupant
    errors, found = [], set()
    element_slots, self_slots = set(), set()
    transform_skills = (src or {}).get("transform_skills")
    warned_missing_cfg = False
    self_entries = [
        entry for entry in specs
        if isinstance(entry, dict)
        and not isinstance(entry.get("i"), bool)
        and isinstance(entry.get("i"), int)
        and entry.get("i") in self_skill_ids
    ]
    if len(self_entries) > 1:
        grid_items = []
        for entry in self_entries:
            slot = _entry_slot(entry)
            if slot is not None:
                grid_items.append((slot + 1, "%d 号格" % (slot + 1)))
            else:
                selected = entry.get("s") if isinstance(entry, dict) else None
                first = selected[0] if isinstance(selected, list) and selected and isinstance(selected[0], dict) else {}
                p = first.get("p")
                if isinstance(p, int) and not isinstance(p, bool):
                    grid_items.append((p + 1, "%d 号格" % (p + 1)))
                else:
                    grid_items.append((999, "未知格"))
        grid_items.sort(key=lambda x: x[0])
        grids_str = "、".join(t for _, t in grid_items)
        errors.append("%s：一阵只能有一个幻元技生效（现有 %d 条：%s）" % (name, len(self_entries), grids_str))
    for entry in specs:
        if not isinstance(entry, dict):
            errors.append("%s：元素技条目不是对象" % name)
            continue
        skill_id = entry.get("i")
        if isinstance(skill_id, bool) or not isinstance(skill_id, int):
            continue
        slot = _entry_slot(entry)
        if skill_id not in self_skill_ids:
            if slot is not None:
                element_slots.add(slot)
            if not transform_skills:
                if not warned_missing_cfg:
                    warned_missing_cfg = True
                    warn_msg = "%s：转换技配置不可用，无法校验元能技施放者" % name
                    if warnings is not None and warn_msg not in warnings:
                        warnings.append(warn_msg)
                    _LOG.warning("%s：转换技配置不可用，无法校验元能技施放者", name)
                continue
            has_holder = any(
                (element_skill_of(src, occupant.get("r")) or {}).get("id") == skill_id
                for occupant in pool.values()
            )
            if not has_holder:
                errors.append("%s：元能技 %s 需要上阵持有它的元素师（本方上阵主精灵与契约/召唤精灵里都没有）"
                              % (name, skill_id))
            continue
        found.add(skill_id)
        item = transform_skill(src, skill_id)
        if item is None or item.get("type") != SELF_ELEMENT_SKILL:
            errors.append("%s：幻元技 %s 不在官方转换技配置里" % (name, skill_id))
            continue
        if slot is None:
            errors.append("%s：幻元技 %s 的施放者格子编号应为 0–8 的整数" % (name, skill_id))
            continue
        self_slots.add(slot)
        selected = entry.get("s")
        first = selected[0] if selected and isinstance(selected[0], dict) else {}
        if "i" not in first:
            errors.append("%s：幻元技 %s 缺少所选属性下标" % (name, skill_id))
            continue
        occupant = pool.get(slot)
        if occupant is None:
            errors.append("%s：幻元技 %s 的施放者 %d 号格没有主精灵或契约/召唤精灵"
                          % (name, skill_id, slot + 1))
            continue
        index = first.get("i")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0 \
                or index >= len(item.get("attributes") or []):
            errors.append("%s：幻元技 %s 所选属性下标 %s 不在配置列表里" % (name, skill_id, index))
            continue
        holder = self_element_skill_of(src, occupant.get("r"))
        if holder is None or holder.get("id") != skill_id:
            errors.append("%s：幻元技 %s 的施放者 %d 号格不是持有该幻元技的精灵"
                          % (name, skill_id, slot + 1))
    for slot in sorted(element_slots & self_slots):
        errors.append("%s：%s（%d 号格既是元素技目标又是幻元技施放者）"
                      % (name, SELF_ELEMENT_CONFLICT, slot + 1))
    return errors, found


def _occupancy_errors(formation, team, lineup=None, name=None):
    """按占格位置计数；我方最多七人，PVE 敌方九人，重复声明的关联格只计一次。"""
    occupied = set()
    for entry in (formation or {}).get("ps") or []:
        if not isinstance(entry, dict):
            continue
        if _is_slot(entry.get("p")):
            occupied.add(entry["p"])
        a = entry.get("a")
        if isinstance(a, dict) and _is_slot(a.get("p")):
            if entry.get("ar") != 2 or a["p"] != entry.get("p"):
                occupied.add(a["p"])
    limit = 7 if team == 0 or lineup else 9
    if len(occupied) > limit:
        return ["%s：最多上阵 %d 人（主精灵与契约/召唤精灵合计；现有 %d 人）"
                % (name or SIDE_NAMES[team], limit, len(occupied))]
    return []


def validate_side(src, side, team, lineup=None, summon_pairs=None, plugins=None, warnings=None,
                  mode=None, bans=None, mode_rule=None):
    """一方阵容的结构、白板、人数、关系、资格与养成合法性检查；返回中文错误列表（空即通过）。

    Phase 4：传 mode（arena_classic / arena_legend / ranked）时按该模式的上阵上限与禁用名单
    硬校验（传奇 5+1 决不允许 6 主力）；三者省略时行为与旧版本逐字相同。
    """
    name = SIDE_NAMES[team]
    errors = []
    _mode, _rule, _bans = _resolve_mode(mode, bans, mode_rule)
    formation = side.get("formation") if isinstance(side, dict) else None
    ps = (formation or {}).get("ps")
    if not isinstance(ps, list):
        return ["%s：缺少站位列表 formation.ps" % name]
    errors += _occupancy_errors(formation, team, lineup)
    dictionary = src.get("dictionary") or {}
    mains, links, keys, whiteboards = {}, [], set(), []
    for entry in ps:
        if not isinstance(entry, dict) or not _is_slot(entry.get("p")) or not isinstance(entry.get("r"), int):
            errors.append("%s：站位 %r 的格子编号应为 0–8 的整数、raceId 应为整数" % (name, entry))
            continue
        if entry["p"] in mains:
            errors.append("%s %d 号格重复放了主精灵" % (name, entry["p"]))
        mains[entry["p"]] = entry
        keys.add("p%d" % entry["p"])
        if entry["r"] == WHITEBOARD_RACE:
            whiteboards.append("p%d" % entry["p"])
        a = entry.get("a")
        if a is not None:
            if not isinstance(a, dict) or not _is_slot(a.get("p")) or not isinstance(a.get("r"), int):
                errors.append("%s %d 号格的关联精灵格式不对：%r" % (name, entry["p"], a))
                continue
            kind = LINK_KINDS.get(entry.get("ar"))
            if kind is None:
                errors.append("%s %d 号格的关联类型 ar=%r 未知" % (name, entry["p"], entry.get("ar")))
                continue
            links.append((entry, a, kind))
            keys.add("a%d" % a["p"])
            if a["r"] == WHITEBOARD_RACE:
                whiteboards.append("a%d" % a["p"])
    for entry, a, kind in links:
        if kind != "神使" and a["p"] in mains:
            errors.append("%s %d 号格已有主精灵，不能再放 %d 号格的%s精灵" % (name, a["p"], entry["p"], kind))
    extras = side.get("extras") or {}
    for key in extras:
        if key not in keys:
            errors.append("%s：附加项 %s 对应的格子没有精灵" % (name, key))
        elif not isinstance(extras[key], dict):
            errors.append("%s：附加项 %s 应为对象" % (name, key))
        else:
            for field in ("plugins_add", "plugins_remove"):
                value = extras[key].get(field, [])
                if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                    errors.append("%s %s 的 %s 应为字符串列表" % (name, key, field))
    if len(whiteboards) > 1:
        errors.append("%s：白板精英每方最多 1 只（现有 %d 只）" % (name, len(whiteboards)))
    for key in whiteboards:
        data = (extras.get(key) or {}).get("whiteboard")
        where = "%s %s 号格白板" % (name, key[1:])
        if not isinstance(data, dict):
            errors.append("%s缺少面板设置" % where)
            continue
        for field, (low, high) in WHITEBOARD_RANGES.items():
            value = data.get(field)
            if not _is_num(value):
                errors.append("%s的%s应为数值" % (where, field))
            elif not low <= value <= high:
                errors.append("%s的%s应在 %d～%d 之间（现为 %s）" % (where, field, low, high, value))
        if data.get("attack_kind") not in (None, "物", "魔"):
            errors.append("%s的攻击类型只能是 物 或 魔" % where)
        element = data.get("element")
        if element is not None and not (isinstance(element, str) and element.isdigit()):
            errors.append("%s的属性编号应为数字字符串" % where)
    main_limit, link_limit = _mode_limits(_rule, lineup)
    contract_links = [x for x in links if x[2] != "神使"]
    if len(mains) > main_limit:
        errors.append("%s：主精灵最多 %d 只（现有 %d 只）" % (name, main_limit, len(mains)))
    if len(contract_links) > link_limit:
        errors.append("%s：契约/召唤精灵最多 %d 只（现有 %d 只）" % (name, link_limit, len(contract_links)))
    if summon_pairs is not None:
        for entry, a, kind in contract_links:
            pair = (base_race(entry["r"], dictionary), base_race(a["r"], dictionary))
            if pair not in summon_pairs:
                errors.append("%s %d 号格：%s 不能%s %s（不在召唤表）" % (name, entry["p"], entry["r"], kind, a["r"]))
    affix = side.get("affix", 0)
    if not (isinstance(affix, int) and not isinstance(affix, bool) and 0 <= affix <= 9):
        errors.append("%s：阵型加成应为 0–9 的整数" % name)
    # 幻元技与元能技条目（按官方类型判定）：非法一律**拒绝**（试用与 PVP 我方同口径）
    # 元能技授予者与幻元技施放者可以是主精灵，也可以是**独立占格的契约/召唤精灵**（主人口径 2026-11-16）
    transform_errors, _found = _side_transform_errors(src, side, name, mains, self_element_skill_ids(src),
                                                      warnings=warnings,
                                                      casters=_transform_casters(mains, links, src))
    errors += transform_errors
    # ---- 第五点新增：结构性校验（本体去重、英雄技资格、携带关系、方案、覆盖、插件）----
    _validate_side_entries(src, side, team, errors, plugins)
    if not _bans.is_empty():
        errors += _ban_errors(src, formation, name, _bans)
    return errors


def team_speed(units):
    """全阵速度（先手判定口径）：relation kind ∈ TEAM_SPEED_KINDS 且存活的单位速度求和（P09）。

    与 `engine.begin_round` 的先手求和同一谓词：只计主体，契约/召唤兽、神使、异灵与克隆都不计。
    克隆不计是 2026-11-29 的 16 场真实 PVP 复核结论（战报玩家层 `sp` 不含克隆）。
    返回 {阵营: 合计}；缺失/非数值的速度按 0 累加，未知明细见 `team_speed_detail`。
    """
    out = {}
    for team in (0, 1):
        out[team] = sum(_speed_of(u) or 0 for u in units
                        if u.get("team") == team and _counts_for_speed(u))
    return out


def team_speed_detail(units):
    """全阵速度明细：{阵营: {"total", "contributors", "unknown"}}（P09）。

    `contributors` 是参与先手的单位与各自贡献；`unknown` 是缺速度或面板速度不是有限数值的单位
    （记为未知并给中文原因，**不用 0 冒充**，也不计入 `total`）。
    """
    out = {}
    for team in (0, 1):
        contributors, unknown = [], []
        total = 0
        for unit in sorted((u for u in units if u.get("team") == team), key=lambda u: (u.get("slot") or 0, u.get("uid") or "")):
            relation = (unit.get("relation") or {}).get("kind")
            if not (unit.get("alive", True) and relation in TEAM_SPEED_KINDS):
                continue
            speed = _speed_of(unit)
            item = {"uid": unit.get("uid"), "name": unit.get("name"), "slot": unit.get("slot"),
                    "relation": relation, "speed": speed}
            if speed is None:
                item["reason"] = "缺少面板速度" if not (unit.get("panel") or {}) else "面板速度不是有限数值"
                unknown.append(item)
            else:
                total += speed
                contributors.append(item)
        out[team] = {"total": total, "contributors": contributors, "unknown": unknown}
    return out


def _speed_of(unit):
    value = (unit.get("panel") or {}).get("速度")
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return value


def _counts_for_speed(unit):
    return (unit.get("relation") or {}).get("kind") in TEAM_SPEED_KINDS and bool(unit.get("alive", True))



ENTRY_PREFIXES = ("词条:", "星神:", "星灵:", "元魂:")


# ---------------------------------------------------------------- 阵型加成档位（affix）解析
#
# 口径（2026-12-07）：阵型代码（AQ…LEGEND）**顶层**的 a 就是阵型加成档位 addpi（0–9）。
# 攻击方的档位绝不能默认偷用守阵的 addpi，所以三个入口统一走下面这套优先级：
#
#   1) 调用方**显式**给出的档位（affix 参数或 left_spec["affix"]）；
#   2) 否则攻方阵型代码顶层的合法 a；
#   3) 否则 0（无加成）。
#
# 「显式」必须按**键是否存在**判定，不能拿「值等于 0」当没给：_side_of 会补默认 0，
# 那样会把「用户手选 0 档」误判成「没给」而回头去读代码。
AFFIX_SOURCES = ("explicit", "code", "default")


def affix_from_formation(formation):
    """阵型代码**解码结果**的顶层 a → 0–9 的 int；缺失/非法返回 None（不抛）。

    只接受 type(value) is int（bool 是 int 的子类，必须挡掉）且 0–9。
    供已经解好码的调用方（推荐器候选、求解器基因）复用，避免把同一段代码再解一遍。
    """
    if not isinstance(formation, dict):
        return None
    value = formation.get("a")
    if type(value) is not int or not 0 <= value <= 9:
        return None
    return value


def affix_from_code(code):
    """阵型代码顶层 a → 0–9 的 int；没有、非法或解码失败一律 None（**不抛异常**）。"""
    if not isinstance(code, str) or not code.strip():
        return None
    try:
        decoded = decode(code)
    except Exception:                                  # noqa: BLE001 - 解码失败只当「读不到档位」
        return None
    return affix_from_formation(decoded)


def resolve_left_affix(explicit=None, code=None, formation=None):
    """攻方阵型加成 → (档位 0–9, 来源 'explicit'/'code'/'default')。

    优先级严格为「显式 > 攻方阵型代码顶层 a > 0」。explicit 可以是 int，也可以是
    left_spec["affix"]；非法显式值（bool、越界、非整数）**不静默吞掉**——那属于调用方
    漏了校验，这里直接抛 LineupError，避免又变回「悄悄按 0 算」。
    formation 已给出时不再解析 code（避免把同一段代码解两遍）。
    """
    if explicit is not None:
        if isinstance(explicit, bool) or not isinstance(explicit, int) or not 0 <= explicit <= 9:
            raise LineupError("阵型加成应为 0–9 的整数（收到 %r）" % (explicit,))
        return int(explicit), "explicit"
    from_code = affix_from_formation(formation) if formation is not None else affix_from_code(code)
    if from_code is not None:
        return from_code, "code"
    return 0, "default"


def explicit_affix(spec):
    """left_spec 里**显式**写了 affix 就返回它，没写返回 None（按「键存在」判定，不看值）。"""
    if isinstance(spec, dict) and "affix" in spec:
        return spec.get("affix")
    return None


def _hero_id(side):
    return _int_or_none((((side.get("formation") or {}).get("sc") or {}).get("h") or {}).get("i"))


def _scene_for(scene_name, presets, left, right, plugins):
    """场景名 + 双方阵容 → (场景, warnings)；场景插件按各方的开关增删，阵型加成写进 scene。"""
    if scene_name == "精灵试用":
        preset = None
    elif scene_name in (presets or {}):
        preset = presets[scene_name]
    else:
        raise LineupError("未知场景：%s（可用：精灵试用、%s）" % (scene_name, "、".join(sorted(presets or {}))))
    extra = [(str(t), pid) for t, s in ((0, left), (1, right)) for pid in s.get("scene_plugins_add") or []]
    try:
        scene, warnings = build_scene(preset, extra, [], known_plugins=plugins)
    except PresetError as e:
        raise LineupError("场景 %s 不可用：%s" % (scene_name, e))
    scene = dict(scene or {})
    for t, s in ((0, left), (1, right)):
        off = set(s.get("scene_plugins_off") or [])
        team_plugins = scene.setdefault("plugins", {}).setdefault(str(t), [])
        scene["plugins"][str(t)] = [p for p in team_plugins if p not in off]
    scene["formation_affix"] = {"0": left.get("affix", 0), "1": right.get("affix", 0)}
    return _scene(scene), warnings


def _plugin_specs(side, team):
    specs = []
    for key, extra in (side.get("extras") or {}).items():
        fid = (200 if key.startswith("a") else 100) + int(key[1:])
        uid = uid_of(team, fid)
        specs += [{"uid": uid, "op": "remove", "plugin": p} for p in extra.get("plugins_remove") or []]
        specs += [{"uid": uid, "op": "add", "plugin": p} for p in extra.get("plugins_add") or []]
    return specs


def _code_of(side):
    try:
        return encode((side.get("formation") or {}))
    except FormationCodeError:
        return None


def trial_input(src, left, right, scene_name, presets, plugins, handler_races=(), summon_pairs=None,
                skill_books=None):
    """试用布阵（双方都手摆，模板 5）→ (战斗输入, warnings)；不合法时抛 LineupError。

    `skill_books`：{单位 uid: 技能簿}（试用回放从战报取的非图鉴技能），装配插件前写入，技能簿子句才会翻译。"""
    lineup_text = SCENE_LINEUPS.get(scene_name)
    if scene_name != "精灵试用" and scene_name in (presets or {}):
        lineup_text = (presets[scene_name].get("scene") or {}).get("lineup") or lineup_text
    pairs = summon_pairs if summon_pairs is not None else _summon_pairs(src)
    preset = (presets or {}).get(scene_name) or {}
    is_pvp = scene_name in PVP_SCENES or (preset.get("scene") or {}).get("pvp") is True
    lineup_warnings = []
    errors = (validate_side(src, left, 0, lineup_text, pairs, warnings=lineup_warnings)
              + validate_side(src, right, 1, lineup_text if is_pvp else None, pairs, warnings=lineup_warnings))
    if errors:
        raise LineupError("布阵不合法", errors)
    scene, warnings = _scene_for(scene_name, presets, left, right, plugins)
    warnings += lineup_warnings
    units, progressions = [], {}
    errors = []
    for team, s in ((0, left), (1, right)):
        try:
            u, p, w, _info = side_build(src, s, team, plugins)
        except LineupError as e:
            errors += e.details
            continue
        units += u
        progressions.update(p)
        warnings += w
    if errors:
        raise LineupError("布阵不合法", errors)
    codes = {}
    formation_results = []
    for team, s in ((0, left), (1, right)):
        codes[str(team)] = _code_of(s)
        formation_results.append(_apply_formation_code(
            src, codes[str(team)], s["formation"], units, warnings, scene=scene, team=team,
            defer_plugins=True))
    for u in units:
        book = (skill_books or {}).get(u["uid"])
        if book:
            skills = u.get("skills") or {}
            catalog = {skills[k]["id"] for k in ("normal", "ultimate")
                       if isinstance(skills.get(k), dict) and skills[k].get("id") is not None}
            u["skill_book"] = {k: v for k, v in book.items() if int(k) not in catalog}
    entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
    assembled = _assemble(src, units, entry_ids, handler_races, progressions, plugins)
    # 第二遍：双方第一遍都已完成（含对方变色），统一挂元素技 / 赋能技插件（跨队「全阵」在这里生效）。
    trial_element_casts = []
    for result in formation_results:
        trial_element_casts.extend(result["element_casts"])
    _mount_element_plugins(src, units, trial_element_casts, warnings)
    # 英雄技「技能效果」（第 3 批 H1）：按阵营分别传入，双方都走通用入口
    hero_sources, hero_unmodeled = {}, {}
    for team, s in ((0, left), (1, right)):
        info = _add_hero_skill_effects(_hero_id(s), units, team=team, src=src, warnings=warnings)
        _record_hero_skill(info, hero_sources, hero_unmodeled, team)
    _infer_active_psychics(units, scene, warnings)
    unmodeled = dict(assembled)
    unmodeled.update(hero_unmodeled)
    hero_field = {"0": hero_entry(src, _hero_id(left)), "1": hero_entry(src, _hero_id(right))}
    sources = {"kind": "trial_lineup", "scene_name": scene_name, "trial": {"template_id": 5},
               "formation_codes": codes, "unmodeled": unmodeled,
               "power_max": dict(getattr(assembled, "power_max", {}))}
    if hero_sources:
        sources["hero_skill"] = hero_sources
    inp = {"version": 1, "units": units, "heroes": hero_field, "scene": scene, "sources": sources}
    # 空阵营前置硬校验（Phase 0）：双方都要至少 1 个有效单位；否则在这里就报中文原因，
    # 不再交给 normalize_input 抛「阵营 N 没有单位」（那样试用到开战才发现、PVP 会白跑批量）。
    _raise_if_empty(units, warnings, where="试用布阵", kind="trial")
    scene["restraint"] = src.get("restraint")
    try:
        apply_unit_plugins(inp, _plugin_specs(left, 0) + _plugin_specs(right, 1), plugins)
    except ValueError as e:
        raise LineupError(str(e))
    try:
        normalize_input(inp)
    except InputError as e:
        raise LineupError("战斗输入不合法：%s" % e)
    return inp, warnings


PVP_SCENES = ("排位赛", "经典竞技场", "传奇竞技场")


def _summon_pairs(src):
    """`src["summon_coeffs"]` → {(主人本体, 契约本体)}；召唤表不可用时 None（跳过该项检查）。"""
    atlas = src.get("summon_coeffs") or {}
    summoners = atlas.get("summoners") or {}
    if not summoners:
        return None
    return {(int(owner), int(contract)) for owner, row in summoners.items() for contract in row}


def _empty_side(affix=0):
    return {"formation": {"ps": [], "sc": {}}, "extras": {}, "affix": affix,
            "scene_plugins_off": [], "scene_plugins_add": []}


def _side_of(spec, affix=0):
    """把外部传入的一方设置收敛成 Side（缺字段按旧版本默认）。"""
    if not isinstance(spec, dict):
        return _empty_side(affix)
    out = _empty_side(spec.get("affix", affix))
    out["formation"] = spec.get("formation") if isinstance(spec.get("formation"), dict) else {"ps": [], "sc": {}}
    out["extras"] = spec.get("extras") if isinstance(spec.get("extras"), dict) else {}
    out["affix"] = spec.get("affix", affix)
    for field in ("scene_plugins_off", "scene_plugins_add"):
        value = spec.get(field)
        out[field] = [x for x in value if isinstance(x, str)] if isinstance(value, list) else []
    return out


# extras 的角色前缀：`p<格>` 是主精灵，`a<格>` 是关联精灵（契约/召唤/神使/克隆/异灵）
ROLE_PREFIXES = {"main": "p", "link": "a", "servant": "a", "clone": "a", "alien": "a", None: "p"}


def validate_pvp_left(src, spec, code, roster, plugins, instance_choice=None):
    """PVP 左阵校验：affix、场景插件开关、extras 的键与角色、方案、覆盖、插件清单。

    PVP 我方的站位不在请求里（它由阵型代码 + 背包决定），所以 extras 的合法性以 **`unit_roles` 解析出的
    实际格位与实例**为准（`p<格>` 主精灵、`a<格>` 关联精灵），不按试用的 `100+格/200+格` 推断。
    返回 (角色表, 中文错误列表)。
    """
    spec = _side_of(spec, 0)
    errors = []
    affix = spec.get("affix", 0)
    if not (isinstance(affix, int) and not isinstance(affix, bool) and 0 <= affix <= 9):
        errors.append("左阵：阵型加成应为 0–9 的整数")
    try:
        roles = unit_roles(src, code, roster, instance_choice)
    except (ValueError, FormationCodeError) as e:
        return {}, ["左阵：无法解析我方阵型代码与背包：%s" % e]

    def check_switches(field):
        value = spec.get(field) or []
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            errors.append("左阵：%s 应为插件 ID 字符串数组" % field)
            return
        seen = set()
        for pid in value:
            if pid in seen:
                errors.append("左阵：%s 里的插件 %s 重复" % (field, pid))
                continue
            seen.add(pid)
            if plugins is not None and pid not in plugins:
                errors.append("左阵：%s 里的插件 %s 不存在（场景开关只支持场景插件：%s）"
                              % (field, pid, "、".join(sorted(k for k in plugins if _is_scene_plugin(k))) or "无"))
            elif plugins is not None and not _is_scene_plugin(pid):
                errors.append("左阵：%s 里的 %s 不是场景插件（场景插件前缀是 `scene.`）" % (field, pid))

    for field in ("scene_plugins_add", "scene_plugins_off"):
        check_switches(field)
    extras = spec.get("extras") or {}
    if not isinstance(extras, dict):
        errors.append("左阵：extras 应为对象")
        extras = {}
    seen_instances = {}
    for key, extra in extras.items():
        if not isinstance(extra, dict):
            errors.append("左阵：附加项 %s 应为对象" % key)
            continue
        role = roles.get(key)
        if role is None:
            errors.append("左阵：附加项 %s 不对应任何格位（可用：%s）"
                          % (key, "、".join(sorted(roles)) or "无"))
            continue
        if role.get("uid") is None:
            errors.append("左阵：附加项 %s 的精灵不可用：%s" % (key, role.get("reason") or "未知原因"))
            continue
        iid = role["instance_id"]
        if iid in seen_instances:
            errors.append("左阵：实例 %s 被附加项 %s 与 %s 同时引用（同一实例只能由一格引用）"
                          % (iid, seen_instances[iid], key))
        seen_instances[iid] = key
        unknown = sorted(set(extra) - set(EXTRA_KEYS))
        if unknown:
            errors.append("左阵 %s 的附加项字段 %s 不认识（合法：%s）"
                          % (key, "、".join(unknown), "、".join(EXTRA_KEYS)))
        race = role.get("race_id")
        if race is not None:
            _clean, messages = _panel_override_raw(extra, race, "左阵 %s" % key)
            errors += messages
            _s, _i, messages, _drafts = check_scheme(extra, src, race, src.get("cfg"), "左阵 %s" % key)
            errors += messages
        for field in ("plugins_add", "plugins_remove"):
            value = extra.get(field, [])
            if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
                errors.append("左阵 %s 的 %s 应为字符串列表" % (key, field))
                continue
            for pid in value:
                _check_unit_plugin_id(pid, "左阵 %s" % key, field, plugins, errors)
        _plugin_specs_of(extra, "左阵 %s" % key, plugins, errors)
    return roles, errors


def unit_roles(src, code, roster, instance_choice=None):
    """阵型代码 + 背包 → `{extras键: (team, uid, 角色)}`（P01/P03/P05 的位置引用解析）。

    键的口径与试用侧一致（`p<格>` / `a<格>`），但 uid 按**阵型与实例选择**解析成 PVP 实际的
    `0:<实例ID>`，禁止套用试用的 `100+格 / 200+格`。某格没有精灵或有多个候选时给出 `None` 并在
    `reason` 里说明，调用方据此报中文错误。
    """
    slots = _formation_slots(src, decode(code), roster, instance_choice)
    out = {}
    linked_slots = {}
    for s in slots:
        pet_id = (s.get("pet") or {}).get("instance_id")
        race_id = (s.get("pet") or {}).get("race_id")
        owners = s.get("link_owners") or []
        entry = {"team": 0, "uid": uid_of(0, pet_id) if pet_id else None,
                 "instance_id": pet_id, "role": "main", "race_id": race_id, "slot": s["slot"],
                 # 关联格（召唤/契约/神使）额外标记：extras 的 `a<格>` 与 `p<格>` 都落到同一个实例
                 "link_roles": sorted({k for _o, k in owners}) if owners else [],
                 "owner_slots": sorted({o for o, _k in owners}) if owners else [],
                 "reason": None if pet_id else "该格没有可用精灵（未拥有或未指定实例）"}
        if owners:
            entry["role"] = "main"
            entry["kind"] = entry["link_roles"][0] if len(entry["link_roles"]) == 1 else None
            entry["owner_slot"] = entry["owner_slots"][0] if len(entry["owner_slots"]) == 1 else None
            if not pet_id:
                entry["reason"] = "该格是 %s 的关联精灵，但背包里没有可用实例（未拥有或未指定实例）" % (
                    "、".join("%d 号格" % (o + 1) for o in entry["owner_slots"]))
        out["p%d" % s["slot"]] = entry
        # 关联精灵的 extras 键是它**自己占的格**（契约/召唤占独立格，神使与主人同格），
        # 所以键必须按 link_pet 实际落在哪个格来建，不能一律套主人的格号。
        if s.get("link_type") and s.get("link_pet") is not None:
            link_pet = s["link_pet"]
            kind = s["link_type"]
            if kind == "神使" and s.get("pet") is not None:
                kind = carry_kind(src, s["pet"]["race_id"], link_pet["race_id"]) or kind
            linked_slots.setdefault(link_pet["instance_id"], {"slot": None, "kind": kind,
                                                              "owner_slot": s["slot"],
                                                              "race_id": link_pet.get("race_id")})
    for s in slots:
        pet_id = (s.get("pet") or {}).get("instance_id")
        if pet_id in linked_slots:
            linked_slots[pet_id]["slot"] = s["slot"]
    for instance_id, info_ in linked_slots.items():
        slot = info_["slot"]
        if slot is None:
            # 与主人同格的神使：link_pet 不进自己的格子，仍由主人格承载
            slot = info_["owner_slot"]
        key = "a%d" % slot
        owner_pet = None
        for s in slots:
            if s["slot"] == info_["owner_slot"]:
                owner_pet = (s.get("pet") or {}).get("instance_id")
        # 关联条目同样带实例自身的 raceId：pN/aN 指同一实例时养成槽位、等级、专属与覆盖校验必须一致
        out[key] = {"team": 0, "uid": uid_of(0, instance_id), "instance_id": instance_id,
                    "race_id": info_["race_id"],
                    "role": "link", "kind": info_["kind"], "slot": slot,
                    "owner_slot": info_["owner_slot"],
                    "owner_uid": uid_of(0, owner_pet) if owner_pet else None,
                    "owner_instance_id": owner_pet, "reason": None}
    return out


def extras_by_instance(src, left_spec, roles, plugins=None):
    """把左阵的 `extras`（`p<格>`/`a<格>`）解析成按**实例 ID** 的附加项，供 `from_formation` 消费。

    返回 (按实例的 extras, 要额外应用的插件规格, 中文错误列表)。同一实例被引用多次时报错（已在上层
    校验过，这里再挡一次）；未知键、不可用格位、插件不在库里一律拒绝，不静默改到别的单位。
    """
    errors, out, specs = [], {}, []
    extras = (left_spec or {}).get("extras") or {}
    known_plugins = plugins or {}
    for key, extra in extras.items():
        if not isinstance(extra, dict):
            errors.append("左阵：附加项 %s 应为对象" % key)
            continue
        role = (roles or {}).get(key)
        if role is None:
            errors.append("左阵：附加项 %s 不对应任何格位" % key)
            continue
        if role.get("uid") is None:
            errors.append("左阵：附加项 %s 的精灵不可用：%s" % (key, role.get("reason") or "未知原因"))
            continue
        iid = role["instance_id"]
        if iid in out:
            errors.append("左阵：实例 %s 被附加项 %s 与 %s 同时引用" % (iid, out[iid]["_key"], key))
        out[iid] = {"_key": key, "schemes": extra.get("schemes"), "scheme": extra.get("scheme"),
                    "panel_override": extra.get("panel_override")}
        for pid in _plugin_specs_of(extra, "左阵 %s" % key, known_plugins, errors):
            specs.append({"uid": role["uid"], "op": "add", "plugin": pid})
        for pid in extra.get("plugins_remove") or []:
            specs.append({"uid": role["uid"], "op": "remove", "plugin": pid})
        for pid in extra.get("plugins_add") or []:
            specs.append({"uid": role["uid"], "op": "add", "plugin": pid})
    return out, specs, errors


def _apply_defense_buff(src, scene, opponent, scene_name, warnings):
    """排位赛：按守阵记录的防御之力（`16_6_2` 顶层 `bi`）给防守方只挂一条场景处理器。

    其他 PVP 场景（竞技场）没有这个概念，忽略对手消息里的 `defense_buff`，也不警告。
    返回写进 `sources.defense_buff["1"]` 的来源记录（非排位赛返回 None）。
    """
    if scene_name != "排位赛":
        return None
    buff_id = opponent.get("defense_buff") if isinstance(opponent, dict) else None
    handlers, record, notes = defense_buff_scene(buff_id, 1, (src or {}).get("qc_buffs"))
    known = set(load_scene_handlers())
    unknown = [handler for handler in handlers if handler not in known]
    if unknown:
        # 对照表与处理器的注册不一致属于实现错误，直接报出来而不是静默丢掉规则
        raise LineupError("排位防御之力的场景处理器没有注册：%s" % "、".join(unknown))
    teams = scene.setdefault("handlers", {}).setdefault("1", [])
    for handler in handlers:
        if handler not in teams:                  # 与 --scene-handler 追加的同一路径去重
            teams.append(handler)
    for note in notes:
        if note not in warnings:
            warnings.append(note)
    return record


def _calib_int(value):
    """宽松转 int（bool / 非数字返回 None）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip('-').isdigit():
            return int(text)
    return None


def _slot_of_fighter(fighter):
    """战报 fighter → 格子编号：优先显式 slot，其次 position(x, y)（与 inputs.slot_from_xy 同口径）。"""
    slot = _calib_int(fighter.get('slot'))
    if slot is not None:
        return slot
    position = fighter.get('position')
    if isinstance(position, dict):
        x, y = _calib_int(position.get('x')), _calib_int(position.get('y'))
        if x is not None and y is not None:
            return y * 3 + x
    return None


def _real_fighters_of(battle):
    """真实战报 → 开战 fighters 列表（顶层或 battles[0]，与 pvp_calibration 同口径）。"""
    if not isinstance(battle, dict):
        return []
    fighters = battle.get('fighters')
    if isinstance(fighters, list):
        return fighters
    rows = battle.get('battles')
    if isinstance(rows, list):
        for item in rows:
            if isinstance(item, dict) and isinstance(item.get('fighters'), list):
                return item['fighters']
    return []


# ---------------------------------------------------------------- 战报初值校准（R2-SIM-1，2026-12-05）
#: 开战生命校准的触发阈值：预测值与战报真实值的相对偏差超过它才校准（1%）。
PANEL_CALIBRATION_TOLERANCE = 0.01


def report_opening_hp(battle, base_of=None, team=0):
    """真实战报 → {(base_race_id, slot): 开战 max_hp}（只收指定阵营、排除伴生单位）。

    `base_of` 是 `pvp_calibration.base_of_mapping` 那种 `{raceId: 本体 raceId}`；缺省时退回原始 raceId。
    排除 `ias`（克隆体）与 `ibs`（开战后登场的天觉/克隆）：它们不在「开战快照」里，开战 max_hp 不是
    主人实时结算的那一份，用它校准会算错。同时带 `slot` 键的扁平字典也一并给出（`slot` 唯一时才收）。
    """
    rows = {}
    fighters = _real_fighters_of(battle)
    for fighter in fighters:
        if not isinstance(fighter, dict):
            continue
        if _calib_int(fighter.get('team_id')) != team:
            continue
        raw = fighter.get('raw') if isinstance(fighter.get('raw'), dict) else {}
        if raw.get('ias') or raw.get('ibs'):
            continue
        race = _calib_int(fighter.get('race_id'))
        if race is None:
            race = _calib_int(fighter.get('raceId'))
        hp = fighter.get('max_hp')
        if hp is None:
            hp = fighter.get('maxHp')
        try:
            hp = int(round(float(hp)))
        except (TypeError, ValueError):
            continue
        if race is None or hp <= 0:
            continue
        slot = _slot_of_fighter(fighter)
        base = (base_of or {}).get(race, race)
        if slot is None:
            rows[race] = hp
        else:
            rows[(base, slot)] = hp
    return rows


def _base_map(src):
    """`src` → `{raceId: 本体 raceId}`（一次性建索引，供战报初值校准的 (本体, 格子) 匹配）。"""
    dictionary = src.get("dictionary") if isinstance(src, dict) else None
    if not isinstance(dictionary, dict):
        return {}
    records, out = {}, {}
    for key, rec in dictionary.items():
        if not isinstance(rec, dict):
            continue
        try:
            records[int(rec.get("raceId") or key)] = rec
        except (TypeError, ValueError):
            continue
    for race in records:
        out[race] = base_race_of(records, race)
    return out


def calibrate_opening_hp(units, real_hp, base_of=None, tolerance=PANEL_CALIBRATION_TOLERANCE):
    """按战报真实开战生命校准我方单位（R2-SIM-1，2026-12-05）；返回 `sources.panel_calibrated` 明细。

    `real_hp` 是 `report_opening_hp(...)` 那种 `{(base_race_id, slot): max_hp}`（也接受只有 slot 的
    `{slot: max_hp}`）。只处理**我方（team 0）主精灵**，并按 (本体, 格子) 匹配；偏差 ≤ tolerance 的不动。

    关键点：**不能只改 `initial` 的显示值**。带 `defer_hp=True` 的单位进入战斗时，`UnitState` 取的是
    `initial.runtime_max_hp/runtime_hp`（面板生命），随后 `carry_runtime.after_opening` 再叠加英雄技定值
    → 防暴率 ×1.25 → 超级英雄定值；`initial.max_hp` 只是展示值。所以这里把
    `initial.max_hp / initial.hp`（展示）与 `initial.runtime_max_hp / initial.runtime_hp`（运行时基值）
    一起换成战报真值，并置 `calibrated_hp` 标记；`carry_runtime.after_opening` 看到标记就跳过全部
    生命结算，保证第 1 回合真的 `unit.max_hp == unit.hp == 战报真实 max_hp`。不碰 `unit.panel`。
    """
    out = []
    if not real_hp:
        return out
    by_slot = {}
    for key, value in (real_hp or {}).items():
        if isinstance(key, tuple) and len(key) == 2:
            by_slot.setdefault(key[1], []).append((key[0], value))
        elif isinstance(key, int) and not isinstance(key, bool):
            by_slot.setdefault(key, []).append((None, value))
    for unit in units or ():
        if not isinstance(unit, dict) or unit.get('team') != 0:
            continue
        relation = unit.get('relation') or {}
        if relation.get('kind') in ('神使', '异灵', '天觉契约', '克隆'):
            continue                                   # 伴生单位不在开战快照里，不能拿战报校准
        slot = unit.get('slot')
        candidates = by_slot.get(slot) or []
        if not candidates:
            continue
        race = _calib_int(unit.get('race_id'))
        # 可接受的本体编号：装配时写好的 base_race_id（最权威）优先，其次按图鉴映射，最后退回 race_id。
        bases = []
        mapped = (base_of or {}).get(race) if race is not None else None
        for candidate in (_calib_int(unit.get('base_race_id')), mapped, race):
            if candidate is not None and candidate not in bases:
                bases.append(candidate)
        picked = None
        for key_base, value in candidates:
            if key_base is None or key_base in bases:
                picked = value
                break
        if picked is None:
            continue
        base = bases[0] if bases else None
        if picked is None:
            continue
        initial = unit.get('initial')
        if not isinstance(initial, dict):
            continue
        sim_hp = initial.get('max_hp')
        if not isinstance(sim_hp, (int, float)) or isinstance(sim_hp, bool) or sim_hp <= 0:
            continue
        ratio = picked / float(sim_hp)
        if abs(ratio - 1.0) <= tolerance:
            continue                                   # 偏差 ≤1%：不校准，保持原样
        initial['max_hp'] = int(picked)
        initial['hp'] = int(picked)
        if initial.get('runtime_max_hp') is not None:
            initial['runtime_max_hp'] = int(picked)
        if initial.get('runtime_hp') is not None:
            initial['runtime_hp'] = int(picked)
        # 运行时标记：carry_runtime.after_opening 见到它就不再叠加英雄/防暴率/超级英雄生命
        initial['calibrated_hp'] = int(picked)
        out.append({'slot': slot, 'race': race, 'base_race': base,
                    'sim_hp': int(sim_hp), 'real_hp': int(picked), 'ratio': round(ratio, 6)})
    return out


def pvp_input(src, code, roster, opponent, scene_name, presets, plugins, instance_choice=None,
              handler_races=(), left_extras=None, left_spec=None, mode=None, bans=None,
              mode_rule=None, unowned_policy="drop", calibrate_from_report=None,
              report_units=None):
    """PVP：我方阵型代码 + 背包，敌方对手阵容消息 → (战斗输入, warnings, 敌方 formation)。

    `left_spec` 是左阵 Side（`affix`/`scene_plugins_off`/`scene_plugins_add`/`extras`）：
    阵型加成写进 `scene.formation_affix`、场景开关按左阵解释、extras 按阵型与实例选择映射到实际 uid。
    不传 `left_spec` 时行为与旧版本完全一致（affix=0、无场景开关）；`left_extras`（旧形态）继续支持。

    `unowned_policy` 透传给 `inputs.from_formation`：默认 `"drop"`（推荐器等旧调用不变），
    `"template"` 时背包快照里没有的精灵按官方图鉴 + 养成模板 5 降级装配（战报校准/诊断用）。

    `calibrate_from_report`（R2-SIM-1，2026-12-05）默认 `None` = **零行为变化**：推荐器、试用模拟器
    与既有测试都不传它。传入 `{(本体 raceId, 格子): 战报真实开战 max_hp}`（或只带格子的
    `{格子: max_hp}`）时，逐只比对装配后的开战生命，偏差 > 1% 的按真值精确校准，明细写进
    `sources.panel_calibrated`；只作用于我方（阵营 0），不碰 `unit.panel` 的攻防属性，
    并同时改 `initial` 的展示值与运行时基值（见 `calibrate_opening_hp`）。

    `report_units`（Phase 2 修复 1，2026-12-09）默认 `None` = **零行为变化**：真实 PVP
    重放/校准链路把战报单位表（`battle["fighters"]`）传进来，装配期按
    `(阵营, 本体 raceId, 出现序号)` 把天觉/伴生 uid 换成战报 uid，明细写进
    `sources.report_uid_remap`；推荐器/试用模拟器不传，编号体系保持原样。
    """
    _mode, _rule, _bans = _resolve_mode(mode, bans, mode_rule)
    if _rule is not None:
        if scene_name in (None, ""):
            scene_name = _rule.scene
        elif scene_name != _rule.scene:
            raise LineupError("模式与场景不一致：%s 对应「%s」，收到「%s」"
                              % (_rule.label, _rule.scene, scene_name))
    if scene_name not in PVP_SCENES:
        raise LineupError("PVP 场景只能是：%s" % "、".join(PVP_SCENES))
    # 我方合法性必须按**实际阵型代码 + 背包**校验（与左阵 extras 无关）：英雄技资格、携带/召唤关系、
    # 本体去重、白板数量。`left_spec` 缺失时也要跑——旧调用同样不能绕过。
    relation_warnings = []
    spec = _side_of(left_spec, 0) if left_spec is not None else None
    decoded_errors = _validate_decoded_formation(src, code, roster, instance_choice,
                                                 warnings=relation_warnings,
                                                 extras=(spec or {}).get("extras"),
                                                 mode=_mode, bans=_bans)
    if decoded_errors:
        raise LineupError("左阵不合法", decoded_errors)
    roles = None
    if spec is not None:
        # extras 的合法性按 unit_roles 解析出的实际格位与实例校验（不能按试用的 100+格/200+格 推断）。
        roles, errors = validate_pvp_left(src, spec, code, roster, plugins, instance_choice)
        if errors:
            raise LineupError("左阵不合法", errors)
    formation, enemy, progressions, extra, warnings = lineup_from_opponent(src, opponent)
    enemy_errors = []
    for unit in enemy:
        astro_code = (progressions.get(unit["uid"]) or {}).get("astrolabe")
        if astro_code:
            # 抓包保持只读；真实存在的装备仍须满足模拟配额，无编码不臆造装备。
            where = "右阵 %s（抓包来源的星灵）" % unit["uid"]
            enemy_errors += astrolabe_quota_from_code(
                astro_code, src, unit.get("race_id"), src.get("cfg"), where=where)["errors"]
    if enemy_errors:
        raise LineupError("右阵星灵配置不合法", enemy_errors)
    entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
    # 对手元能技：改属性在 `lineup_from_opponent` 里按 tsd 段完成（元素技 + 幻元技）；
    # 第二遍挂载连同我方一起交给 from_formation 的统一入口（跨队「全阵」才看得到对方单位）。
    enemy_assembled = _assemble(src, enemy, entry_ids, handler_races, progressions, plugins)
    enemy_power_max = dict(getattr(enemy_assembled, "power_max", {}))
    skill_id = (extra["element_skill"] or (None, None))[0]
    skill = ELEMENT_SKILLS.get(skill_id) if skill_id is not None else None
    if skill_id is not None and skill is None and skill_id not in ELEMENT_EMPOWERMENT_SKILLS:
        # 未建模的类型 0 元素技：属性已在 `lineup_from_opponent` 里按官方配置改过，这里只补警告文字
        # （不重复改属性、也不挂插件）；找不到官方属性的照旧写「未建模」（规格 A3）。
        if element_skill_attribute(src, skill_id) is not None:
            warning = "对手元能技 %s 只按官方配置改属性，其余效果未建模" % skill_id
        else:
            warning = "对手元能技 %s 未建模" % skill_id
        if warning not in warnings:
            warnings.append(warning)
    # 攻方阵型加成（2026-12-07）：优先级严格为「显式 > 攻方阵型代码顶层 a > 0」。
    # 旧实现只看 left_spec['affix']、left_spec 为 None 时写死 0，**完全不读阵型代码的 a**，
    # 导致校准/复盘时攻方档位永远是 0。这里先按「键是否存在」判显式，再回落到代码。
    left_affix, left_affix_source = resolve_left_affix(
        explicit=explicit_affix(left_spec), formation=None, code=code)
    left = dict(spec) if spec is not None else {"scene_plugins_off": [], "scene_plugins_add": []}
    left["affix"] = left_affix
    right = {"affix": extra["affix"], "scene_plugins_off": [], "scene_plugins_add": []}
    scene, scene_warnings = _scene_for(scene_name, presets, left, right, plugins)
    warnings = scene_warnings + relation_warnings + warnings
    # 排位防御之力（2026-10-27）：防守方按守阵玩家选的 buff_id 只挂一条，来源记录写进 sources
    defense_buff_record = _apply_defense_buff(src, scene, opponent, scene_name, warnings)
    if extra["psychic_skill"] is not None:
        # 对手记录的生效通灵技号同样可能是皮肤号：按右阵实际单位归一到能绑定的号（与阵型代码同一套）
        bound, psychic_warnings = normalize_active_psychic(src, extra["psychic_skill"], enemy, team=1)
        scene.setdefault("active_psychic", {"0": None, "1": None})["1"] = bound
        for warning in psychic_warnings:
            if warning not in warnings:
                warnings.append(warning)
    enemy_lineup = {"version": 1, "units": enemy, "hero": hero_entry(src, extra["hero_skill"]),
                    "sources": {"kind": "opponent", "uid": opponent.get("uid"), "name": opponent.get("name")}}
    roles, roster_extras, specs = roles, None, []
    if spec is not None:
        roster_extras, specs, messages = extras_by_instance(src, spec, roles, plugins)
        if messages:
            raise LineupError("左阵附加项不合法", messages)
    panel_info = {}
    try:
        inp, w = from_formation(src, code, roster, enemy_lineup, instance_choice, scene=scene,
                                entry_ids=entry_ids, handler_races=handler_races, plugins=plugins,
                                extras=roster_extras, panel_info=panel_info,
                                element_casts=extra.get("element_casts") or (),
                                unowned_policy=unowned_policy, report_units=report_units)
    except (ValueError, FormationCodeError) as e:
        raise LineupError("我方阵型代码或背包无法使用：%s" % e)
    warnings += w
    # 空阵营前置硬校验（Phase 0）：先查「有没有单位」，再查人数上限；
    # 我方精灵全不在背包时 from_formation 只会逐只警告并返回空列表，必须在这里拦住。
    _raise_if_empty(inp["units"], warnings, where="PVP", kind="pvp")
    # PVP 双方按实际解析单位检查人数及场景限制，不能用代码或抓包导入绕过。
    lineup_text = scene.get("lineup") or SCENE_LINEUPS.get(scene_name)
    main_limit, link_limit = (int(x) for x in lineup_text.split("+"))
    count_errors = []
    for team in (0, 1):
        independent = [u for u in inp["units"] if u["team"] == team
                       and (u.get("relation") or {}).get("kind") in (None, "契约", "召唤")]
        mains = [u for u in independent if not u.get("relation")]
        links = [u for u in independent if u.get("relation")]
        if len(independent) > 7:
            count_errors.append("%s：最多上阵 7 人（主精灵与契约/召唤精灵合计；现有 %d 人）"
                                % (SIDE_NAMES[team], len(independent)))
        if len(mains) > main_limit:
            count_errors.append("%s：主精灵最多 %d 只（现有 %d 只）" % (SIDE_NAMES[team], main_limit, len(mains)))
        if len(links) > link_limit:
            count_errors.append("%s：契约/召唤精灵最多 %d 只（现有 %d 只）"
                                % (SIDE_NAMES[team], link_limit, len(links)))
    if count_errors:
        raise LineupError("PVP 布阵不合法", count_errors)
    for team in (0, 1):                            # from_formation 不写开战状态，补上天命与防暴率生命加成
        fill_initial(src, [u for u in inp["units"] if u["team"] == team], inp["heroes"].get(str(team)))
    # R2-SIM-1（2026-12-05）：战报初值校准必须在 fill_initial **之后**做 —— 那里才把
    # defer_hp / runtime_* / hero_hp / anti_crit_hp_rate 写完，校准要一并改掉运行时基值。
    calibrated = []
    if calibrate_from_report:
        calibrated = calibrate_opening_hp(inp["units"], calibrate_from_report,
                                           base_of=_base_map(src))
    for uid, item in (left_extras or {}).items():
        specs += [{"uid": uid, "op": "remove", "plugin": p} for p in item.get("plugins_remove") or []]
        specs += [{"uid": uid, "op": "add", "plugin": p} for p in item.get("plugins_add") or []]
    if specs:
        try:
            apply_unit_plugins(inp, specs, plugins)
        except ValueError as e:
            raise LineupError(str(e))
    sources = inp.setdefault("sources", {})
    if calibrate_from_report:
        # 无论是否真的命中，都留一条记录：报告里能看出「本场带了战报校准」以及命中了哪几只。
        sources["panel_calibrated"] = calibrated
    if defense_buff_record is not None:
        # 排位赛：防守方（阵营 1）的防御之力来源记录；未建模的 id 只记记录 + 警告，不进 sources.unmodeled
        sources["defense_buff"] = {"1": defense_buff_record}
    sources["left_spec"] = {"affix": left.get("affix", 0),
                            "affix_source": left_affix_source,
                            "scene_plugins_off": list(left.get("scene_plugins_off") or []),
                            "scene_plugins_add": list(left.get("scene_plugins_add") or []),
                            "extras": sorted((left.get("extras") or {}).keys()),
                            "unit_roles": roles, "panel_info": panel_info}
    # 图鉴极限战斗力（模板 2）：右阵在 from_formation 之前已经装配过一遍，两边的补值明细合并留档
    merged_power_max = dict(enemy_power_max)
    merged_power_max.update(sources.get("power_max") or {})
    sources["power_max"] = merged_power_max
    return inp, warnings, formation
