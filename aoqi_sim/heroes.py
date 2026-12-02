# -*- coding: utf-8 -*-
"""英雄技「技能效果」的通用装配：插件登记、开战阵容条件、授予者与装配期静态检查。

规格 `docs/research/2026-10-20-通用缺口第3批实现规格.md` 第一节（H1）。

插件文件放在 `plugins/hero/<技能号>-<名称>.json`，和普通插件走同一套校验（`plugins.load_plugin`），
顶层多一个 `hero` 字段：

    "hero": {
      "skill_id": 307605,               # 英雄技技能号，注册表的键
      "text": "…技能效果原文…",          # 从「技能效果：」后面截起，去掉 <br> 与 font 标签
      "requires": {…开战阵容条件…},      # H1-3，全部条件取「且」；空对象 = 始终成立
      "start_checks": [{"selector": …, "reason": …}]   # 可选：装配期静态检查（如身前没有格子）
    }

实际效果写在普通 `triggers` 里。按规格 H1 推荐的第二种做法：插件**只挂到英雄技授予者一人**身上，
需要覆盖授予者死亡后的效果写 `allow_dead_owner`；这样整场每个效果只结算一次，不依赖「己阵所有精灵」
或授予者是否死亡。三个已由 `inputs.py` 专用函数建模的英雄技（哆啦、女娲、诺亚）不重复登记插件。
"""
import json
import re
from pathlib import Path

from aoqi_client.formation_code import base_race_of

from .jobs import BASE_JOBS, base_job, element_name, hero_grantor
from .model import (CONTRACT_KINDS, COUNTED_CONTRACT_KINDS as MODEL_COUNTED_CONTRACT_KINDS,
                    counted_relation)
from .plugins import GOD_ELEMENTS, PluginError, load_plugin

# 插件目录与 `assemble.build_spirit_registry` 一样固定为程序目录下的 plugins/hero
HERO_DIR = Path(__file__).resolve().parent.parent / "plugins" / "hero"

# 三个已有函数负责的英雄技：不重复走插件，也不计入未建模清单
BUILTIN_HERO_SKILLS = (306486, 306643, 307266)

# 只登记、不建模的技能效果原因（H5：官方词条表里没有[恒灭之境]的说明）。
# 2026-10-26 恒灭之境实现之后，306362 已有插件 plugins/hero/306362-恒灭终末.json，表暂为空；
# 保留这个名字给之后仍未建模的英雄技用（inputs._unmodeled_hero_skill 会在这里查原因）。
UNMODELED_HERO_SKILLS = {}

# start_checks 支持的静态选择器：装配期没有引擎，只能算静态位置关系
STATIC_CHECK_SELECTORS = ("自身身前相邻1位精灵",)

# 「己阵使用神盾、神攻精灵大于等于N位」（音织 6722 英雄技 306722，2026-11-12）：按基础职业求和，
# 口径与 job_count_gte 相同（只数上阵主精灵 + 契约精灵，属性/职业取开战时的值）
REQUIRE_KEYS = ("element_count_gte", "element_kinds_gte", "job_count_gte", "base_job_kinds_gte",
                "job_sum_gte",
                # 2026-11-23 · 20261120 批次（规格 §3.6 H1/H2）
                # 「女性精灵 ≥5」（英雄技 307056/307090）
                "sex_count_gte",
                # 「神属性种类 ≥3」（英雄技 307342/307616/307690），用 counts["element_kinds"]
                "element_kinds_any_gte")

# 英雄技开战条件的计数对象（F 系列 S1，2026-10-21；用户对 E12 的回答）：
#   计入：上阵主精灵 + 契约精灵（战报「契约」与阵型代码「召唤」，见 model.CONTRACT_KINDS）；
#   不计：神使、书灵（不产生战斗单位）、异灵、克隆体、天觉（type=8 召唤，内部关系种类是「天觉契约」）。
# 天觉没有证据，按「不计」处理并在 excluded 里写「待验证」。
# 2026-12-02 Wave4：常量已上提到 model（词条谓词 plugins.team.god_element* 与英雄技共用同一口径），
# 这里保留同名再导出，外部引用不受影响。
COUNTED_CONTRACT_KINDS = MODEL_COUNTED_CONTRACT_KINDS

# 英雄技授予者允许的独立关联身份；天觉虽然属于 CONTRACT_KINDS，但不能授予
GRANTER_CONTRACT_KINDS = ("契约", "召唤")

# 被排除的关联种类 → 中文原因（写进 sources.hero_skill[team].counts.excluded）
_EXCLUDED_REASONS = {
    "神使": "神使不计入英雄技开战条件",
    "异灵": "异灵不计入英雄技开战条件",
    "克隆": "克隆体不计入英雄技开战条件",
    "天觉契约": "天觉（type=8 召唤）不计入英雄技开战条件，待验证",
}

_SKILL_EFFECT = re.compile(r"技能效果：")


def hero_effect_text(desc):
    """英雄技原文 → 「技能效果」段正文（去掉 `<br>`、`<font>` 等标签）；没有该段时返回 None。"""
    text = desc or ""
    match = _SKILL_EFFECT.search(text)
    if match is None:
        return None
    body = re.sub(r"<[^>]*>", "", text[match.end():])
    return body.strip() or None


def _check_elements(value, where):
    if not isinstance(value, dict) or set(value) != {"elements", "n"}:
        raise PluginError("%s 应为 {elements: 神属性编号列表, n: 正整数}" % where)
    elements = value["elements"]
    if not (isinstance(elements, list) and elements
            and all(isinstance(item, str) and item in GOD_ELEMENTS for item in elements)
            and len(set(elements)) == len(elements)):
        raise PluginError("%s：elements 应为不重复的神属性编号字符串（%s）"
                          % (where, "、".join(sorted(GOD_ELEMENTS))))
    n = value["n"]
    if not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
        raise PluginError("%s：n 应为正整数" % where)
    return {"elements": list(elements), "n": n}


def check_requires(requires, where="hero.requires"):
    """校验并规范化开战阵容条件（H1-3）：元素数量、元素种类、职业数量、基础职业种类。"""
    if requires is None:
        return {}
    if not isinstance(requires, dict):
        raise PluginError("%s 应为对象" % where)
    unknown = sorted(set(requires) - set(REQUIRE_KEYS))
    if unknown:
        raise PluginError("%s 有未知条件：%s（可用：%s）" % (where, "、".join(unknown), "、".join(REQUIRE_KEYS)))
    out = {}
    for key in REQUIRE_KEYS:
        if key not in requires:
            continue
        value = requires[key]
        if key in ("element_count_gte", "element_kinds_gte"):
            out[key] = _check_elements(value, "%s.%s" % (where, key))
        elif key == "job_count_gte":
            if not (isinstance(value, dict) and set(value) == {"jobs"}
                    and isinstance(value["jobs"], dict) and value["jobs"]):
                raise PluginError("%s.job_count_gte 应为 {jobs: {基础职业名: 正整数}}" % where)
            jobs = value["jobs"]
            unknown_jobs = sorted(set(jobs) - set(BASE_JOBS))
            if unknown_jobs:
                raise PluginError("%s.job_count_gte：未知基础职业 %s（可用：%s）"
                                  % (where, "、".join(unknown_jobs), "、".join(BASE_JOBS)))
            for job, n in jobs.items():
                if not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
                    raise PluginError("%s.job_count_gte：%s 的数量应为正整数" % (where, job))
            out[key] = {"jobs": dict(jobs)}
        elif key == "job_sum_gte":              # {jobs: {基础职业名: 权重}, n: 正整数}
            if not (isinstance(value, dict) and set(value) == {"jobs", "n"}
                    and isinstance(value["jobs"], dict) and value["jobs"]
                    and isinstance(value["n"], int) and not isinstance(value["n"], bool)
                    and value["n"] >= 1):
                raise PluginError("%s.job_sum_gte 应为 {jobs: {基础职业名: 正整数}, n: 正整数}" % where)
            unknown_jobs = sorted(set(value["jobs"]) - set(BASE_JOBS))
            if unknown_jobs:
                raise PluginError("%s.job_sum_gte：未知基础职业 %s（可用：%s）"
                                  % (where, "、".join(unknown_jobs), "、".join(BASE_JOBS)))
            for job, weight in value["jobs"].items():
                if not (isinstance(weight, int) and not isinstance(weight, bool) and weight >= 1):
                    raise PluginError("%s.job_sum_gte：%s 的权重应为正整数" % (where, job))
            out[key] = {"jobs": dict(value["jobs"]), "n": value["n"]}
        elif key == "sex_count_gte":            # {sex: 女/男, n: 正整数}
            if not (isinstance(value, dict) and set(value) == {"sex", "n"}
                    and value["sex"] in ("女", "男")
                    and isinstance(value["n"], int) and not isinstance(value["n"], bool)
                    and value["n"] >= 1):
                raise PluginError("%s.sex_count_gte 应为 {sex: 女/男, n: 正整数}" % where)
            out[key] = {"sex": value["sex"], "n": value["n"]}
        else:                                   # base_job_kinds_gte / element_kinds_any_gte
            if not (isinstance(value, int) and not isinstance(value, bool) and value >= 1):
                raise PluginError("%s.%s 应为正整数" % (where, key))
            out[key] = value
    return out


def _check_start_checks(checks, where="hero.start_checks"):
    if checks is None:
        return []
    if not isinstance(checks, list):
        raise PluginError("%s 应为列表" % where)
    out = []
    for index, item in enumerate(checks):
        label = "%s[%d]" % (where, index)
        if not isinstance(item, dict) or set(item) != {"selector", "reason"}:
            raise PluginError("%s 应为 {selector: 选择器, reason: 中文原因}" % label)
        selector, reason = item["selector"], item["reason"]
        if selector not in STATIC_CHECK_SELECTORS:
            raise PluginError("%s：装配期静态选择器只支持 %s"
                              % (label, "、".join(STATIC_CHECK_SELECTORS)))
        if not (isinstance(reason, str) and reason):
            raise PluginError("%s：reason 应为非空字符串" % label)
        out.append({"selector": selector, "reason": reason})
    return out


def check_hero_section(hero, where="hero"):
    """校验插件顶层的 `hero` 段并补齐默认值。"""
    if not isinstance(hero, dict):
        raise PluginError("%s 应为对象" % where)
    unknown = sorted(set(hero) - {"skill_id", "text", "requires", "start_checks"})
    if unknown:
        raise PluginError("%s 有未知字段：%s（可用：skill_id、text、requires、start_checks）"
                          % (where, "、".join(unknown)))
    skill_id = hero.get("skill_id")
    if not (isinstance(skill_id, int) and not isinstance(skill_id, bool) and skill_id >= 1):
        raise PluginError("%s.skill_id 应为正整数" % where)
    text = hero.get("text")
    if not (isinstance(text, str) and text):
        raise PluginError("%s.text 应为非空字符串" % where)
    return {"skill_id": skill_id, "text": text,
            "requires": check_requires(hero.get("requires"), "%s.requires" % where),
            "start_checks": _check_start_checks(hero.get("start_checks"), "%s.start_checks" % where)}


def build_hero_registry(path=None):
    """读取 `plugins/hero/` 下全部英雄技插件 → {技能号: 插件}（像 `assemble.SPIRIT_PLUGINS` 那样从 hero.skill_id 生成索引）。"""
    root = Path(path) if path is not None else HERO_DIR
    by_skill = {}
    if not root.is_dir():
        return by_skill
    for full in sorted(root.rglob("*.json")):
        try:
            with full.open(encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as exc:
            raise PluginError("英雄技插件 %s 读取失败：%s" % (full, exc))
        plugin = load_plugin(data, str(full))
        hero = plugin.get("hero")
        if hero is None:
            raise PluginError("英雄技插件 %s 缺少 hero 字段" % full)
        skill_id = hero["skill_id"]
        if skill_id in by_skill:
            raise PluginError("英雄技 %d 的插件重复：%s" % (skill_id, full))
        # load_plugin 的规范化结果不带 note；原文里的口径/未建模清单要进 sources.hero_skill，这里补回去
        if isinstance(data.get("note"), str) and data["note"]:
            plugin["note"] = data["note"]
        by_skill[skill_id] = plugin
    return by_skill


HERO_PLUGINS = build_hero_registry()


def reload_hero_registry(path=None):
    """热重载英雄技插件注册表（自动建模写出新的 plugins/hero/*.json 后立刻生效）。

    与 `assemble.reload_spirit_registries` 同一用法：给了 path 用它（测试里的临时目录），
    否则按默认布局；`HERO_PLUGINS` 整体换引用（模块内部与 `inputs.heroes.HERO_PLUGINS`
    都是按模块属性读，换引用没问题）。返回 {技能号: 插件}。
    """
    global HERO_PLUGINS
    HERO_PLUGINS = build_hero_registry(path)
    return HERO_PLUGINS


def hero_skill_name(src, skill_id):
    """英雄技名称：优先取当前资源技能表，其次插件名，最后技能号。"""
    item = ((src or {}).get("skills") or {}).get(str(skill_id))
    if isinstance(item, dict) and item.get("name"):
        return str(item["name"])
    plugin = HERO_PLUGINS.get(skill_id)
    if plugin is not None:
        return plugin["name"]
    return str(skill_id)


def hero_skill_text(src, skill_id):
    """英雄技「技能效果」原文：当前资源优先；资源里没有时用插件登记的原文。"""
    item = ((src or {}).get("skills") or {}).get(str(skill_id))
    if isinstance(item, dict):
        text = hero_effect_text(item.get("desc"))
        if text:
            return text
    plugin = HERO_PLUGINS.get(skill_id)
    return plugin["hero"]["text"] if plugin is not None else None


def _dictionary(src):
    out = {}
    for key, value in (((src or {}).get("dictionary")) or {}).items():
        try:
            out[int(key)] = value
        except (TypeError, ValueError):
            continue
    return out


def find_hero_granters(src, units, team, skill_id, job_types=None):
    """本阵营按 P03 规则授予该英雄技的主精灵与独立契约/召唤精灵，按格子编号升序。

    与 `lineup.hero_candidates` 同一口径：单位（或本体记录）的 `heroSkillNo` 等于该技能号，
    并且图鉴职业含官方超级英雄成分；皮肤按本体归。主精灵与独立占格的契约/召唤精灵可以授予；
    神使、书灵、天觉、异灵、克隆都不能授予。
    """
    dictionary = _dictionary(src)
    job_types = job_types if job_types is not None else (src or {}).get("job_types")
    picked = []
    for unit in units or ():
        if unit.get("team") != team:
            continue
        relation_kind = (unit.get("relation") or {}).get("kind")
        if relation_kind is not None and relation_kind not in GRANTER_CONTRACT_KINDS:
            continue
        race = unit.get("race_id")
        try:
            race = int(race)
        except (TypeError, ValueError):
            continue
        base = base_race_of(dictionary, race)
        pet = dictionary.get(race) or {}
        base_pet = dictionary.get(base) or {}
        value = pet.get("heroSkillNo") or base_pet.get("heroSkillNo") or 0
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 0
        job = pet.get("job") or base_pet.get("job")
        ok, _why = hero_grantor(job, value, job_types)
        if ok and value == skill_id:
            picked.append(unit)
    picked.sort(key=lambda unit: (unit.get("slot") if isinstance(unit.get("slot"), int) else 9,
                                  str(unit.get("uid", ""))))
    # 同一本体的「本体 + 皮肤」两个 raceId 的 heroSkillNo 相同（如 7690/7691 都是 307690）：
    # 它们是同一位精灵的两种外观，只算一位授予者（保留格子编号最小的那个），
    # 不能按「多授予者」告警或让皮肤再挂一份插件（否则整场效果结算两次）。
    deduped, seen = [], set()
    for unit in picked:
        race = unit.get("race_id")
        try:
            base = base_race_of(dictionary, int(race))
        except (TypeError, ValueError):
            base = None
        key = base if base is not None else unit.get("uid")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(unit)
    return deduped


def counted_units(units, team):
    """英雄技开战条件的计数对象（F 系列 S1）：上阵主精灵 + 契约精灵。

    返回 (counted, excluded)：`counted` 是被计入的单位列表，`excluded` 是被排除单位的
    `{"uid", "relation", "reason"}` 列表（按 uid 排序，便于在 sources 里核对）。
    神使、异灵、克隆体与天觉（`天觉契约`）都不计；书灵不创建战斗单位，不会出现在 units 里。
    """
    counted, excluded = [], []
    for unit in units or ():
        if unit.get("team") != team:
            continue
        relation = unit.get("relation") or {}
        kind = relation.get("kind")
        if counted_relation(relation):
            counted.append(unit)
            continue
        excluded.append({"uid": unit.get("uid"), "relation": kind,
                         "reason": _EXCLUDED_REASONS.get(kind, "关联单位「%s」不计入英雄技开战条件" % kind)})
    counted.sort(key=lambda unit: (unit.get("slot") if isinstance(unit.get("slot"), int) else 9,
                                   str(unit.get("uid", ""))))
    excluded.sort(key=lambda item: str(item.get("uid")))
    return counted, excluded


def evaluate_requires(requires, units, team):
    """开战阵容条件求值（H1-3）：返回 {active, reason, counts}。

    计数口径（F 系列 S1，2026-10-21；E12 用户回答）：对象是该阵营上阵主精灵 + 契约精灵
    （`relation.kind` 属于 `COUNTED_CONTRACT_KINDS`，即战报「契约」与阵型代码「召唤」）；
    神使、书灵、异灵、克隆体、天觉（type=8 召唤）都不计。属性按开战时的最终属性
    （元素技变色之后），职业按 `jobs.base_job` 的基础职业。
    `counts` 里给出 `counted_uids`（计入的 uid）与 `excluded`（被排除的 uid 与原因）。
    """
    requires = requires or {}
    counted, excluded = counted_units(units, team)
    mains = [unit for unit in counted if (unit.get("relation") or {}).get("kind") is None]
    contracts = [unit for unit in counted if (unit.get("relation") or {}).get("kind") is not None]
    elements = [str(unit.get("element")) for unit in counted if unit.get("element") not in (None, "")]
    jobs = [base_job(unit.get("job")) for unit in counted]
    base_jobs = sorted({job for job in jobs if job})
    counts = {"main_units": len(mains),
              "contract_units": len(contracts),
              "counted_units": len(counted),
              "counted_uids": [unit.get("uid") for unit in counted],
              "excluded": excluded,
              "elements": {code: elements.count(code) for code in sorted(set(elements))},
              "element_kinds": len({code for code in elements if code in GOD_ELEMENTS}),
              "jobs": {job: sum(1 for item in jobs if item == job) for job in BASE_JOBS},
              "base_job_kinds": len(base_jobs),
              "base_jobs": base_jobs,
              # 2026-11-23（规格 §3.6 H1）：按性别计数，与 counted_units 同一对象
              "sex": {sex: sum(1 for unit in counted if unit.get("sex") == sex) for sex in ("女", "男")}}
    reasons = []
    for key in REQUIRE_KEYS:
        if key not in requires:
            continue
        want = requires[key]
        if key in ("element_count_gte", "element_kinds_gte"):
            allowed = set(want["elements"])
            matched = [code for code in elements if code in allowed]
            kinds = sorted(set(matched))
            if key == "element_count_gte":
                if len(matched) < want["n"]:
                    reasons.append("属于%s的主精灵与契约精灵 %d 位，少于 %d 位"
                                   % ("、".join(element_name(code) or code for code in want["elements"]),
                                      len(matched), want["n"]))
            else:
                if len(kinds) < want["n"]:
                    reasons.append("%s 里只有 %d 种神属性（%s），少于 %d 种"
                                   % ("、".join(element_name(code) or code for code in want["elements"]),
                                      len(kinds), "、".join(element_name(code) or code for code in kinds) or "无",
                                      want["n"]))
        elif key == "sex_count_gte":
            got = counts["sex"].get(want["sex"], 0)
            if got < want["n"]:
                reasons.append("%s性精灵 %d 位，少于 %d 位" % (want["sex"], got, want["n"]))
        elif key == "element_kinds_any_gte":
            if counts["element_kinds"] < want:
                reasons.append("上阵主精灵与契约精灵只有 %d 种神属性，少于 %d 种"
                               % (counts["element_kinds"], want))
        elif key == "job_count_gte":
            for job in BASE_JOBS:
                need = want["jobs"].get(job)
                if need is None:
                    continue
                got = counts["jobs"][job]
                if got < need:
                    reasons.append("%s精灵 %d 位，少于 %d 位" % (job, got, need))
        elif key == "base_job_kinds_gte":
            if counts["base_job_kinds"] < want:
                reasons.append("上阵主精灵与契约精灵只有 %d 种基础职业（%s），少于 %d 种"
                               % (counts["base_job_kinds"], "、".join(base_jobs) or "无", want))
        elif key == "job_sum_gte":
            total = sum(counts["jobs"].get(job, 0) * weight for job, weight in want["jobs"].items())
            if total < want["n"]:
                reasons.append("%s精灵合计 %d 位，少于 %d 位"
                               % ("、".join(want["jobs"]), total, want["n"]))
    return {"active": not reasons, "reason": "；".join(reasons), "counts": counts}


def static_targets(selector, owner, units):
    """装配期静态选择器求值（只支持 `start_checks` 白名单里的位置关系）。"""
    if selector not in STATIC_CHECK_SELECTORS:
        raise PluginError("装配期静态选择器只支持 %s" % "、".join(STATIC_CHECK_SELECTORS))
    if owner is None:
        return []
    slot = owner.get("slot")
    if not isinstance(slot, int) or slot // 3 <= 0:
        return []
    front = slot - 3
    picked = [unit for unit in units or ()
              if unit.get("team") == owner.get("team") and unit.get("slot") == front]
    # 同一格可能有主精灵与神使：优先主精灵（relation 为空），其次按 uid 取第一个
    picked.sort(key=lambda unit: (unit.get("relation") is not None, str(unit.get("uid", ""))))
    return picked[:1]


def start_check_notes(plugin, granter, units):
    """装配期静态检查：返回不成立项的说明列表（供 sources.hero_skill 记录原因）。"""
    notes = []
    for check in (plugin.get("hero") or {}).get("start_checks") or ():
        if not static_targets(check["selector"], granter, units):
            notes.append({"selector": check["selector"], "reason": check["reason"]})
    return notes
