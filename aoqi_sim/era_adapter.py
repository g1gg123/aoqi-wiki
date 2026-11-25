# -*- coding: utf-8 -*-
"""时代适配器（EraAdapter）：aoqi_client → aoqi_sim 的版本化输入边界。

为什么需要
==========
Engine 只认标准 BattleInput（aoqi_sim/model.py 的 normalize_input 契约）。但上游有两类形状
完全不同的数据：

1. **aoqi_client 侧的原始精灵配置 / 养成摘要**（抓包、背包导出、图鉴条目）：字段是客户端口径
   （raceId / hp / atk / def / pos …），没有 uid、skills、scene；
2. **下一代玩法的自定义极简输入**：例如 {"sides": [[{...}], [{...}]]} 这种「两队精灵」结构。

把「怎么读外部数据」塞进 Engine，会让微内核重新长满分支；所以这里立一道**版本化边界**：
EraAdapter 负责把外部输入归约成标准 BattleInput，Engine 只认标准形状。这也正是
docs/research/2026-11-25-引擎解耦重构与换代快速构建指南.md 第四章「换代 4 步」的输入侧配套。

四条不变量
==========
1. **不原地改**：adapt_unit 先 copy.deepcopy，调用方传进来的 dict 一个字节都不动；
2. **幂等**：已经是标准 unit dict 时只补缺省字段、规整类型，重复调用结果相同；
3. **版本化**：适配器自带 schema_version；输入若带 era_schema_version / schema_version，
   超前版本直接 InputError，旧版本按兼容处理并进告警列表；
4. **可定位**：硬错误一律 InputError（中文、带位置），非致命可疑配置进 list[str] 告警。

挂载与查表
==========
EraPack.adapter 可为 None（默认，100% 向后兼容）：此时 get_era_adapter() 回退构造
通用 EraAdapter(era_id=pack.id)。内置两个例子：

- LINGCHU_ERA.adapter = LingchuAdapter()：灵初标准输入 + 客户端原始字段/养成摘要归约；
- example_next 的 EraPack.adapter = ExampleNextAdapter()：极简 sides/fighters 结构。

用法
====
>>> from aoqi_sim.era_adapter import get_era_adapter
>>> adapter = get_era_adapter("lingchu")
>>> battle_input = adapter.adapt_battle_input(raw, context={})   # context 收到 warnings
>>> engine = Engine(battle_input, {})                            # 直接可跑
"""
import copy

from .era import default_era_id, get_era
from .model import PANEL_KEYS, InputError, normalize_input, uid_of

# 适配器当前的 schema 版本：输入里声明的版本不能超前于它
SCHEMA_VERSION = 1
# 输入里可以出现的版本键（两个都认；同时出现且不一致视为硬错误）
ERA_SCHEMA_KEYS = ("era_schema_version", "schema_version")
# 标准 BattleInput 的顶层键（其余键只告警，不阻断：normalize_input 会原样保留未知顶层键）
TOP_LEVEL_KEYS = frozenset(("version", "era", "units", "heroes", "scene", "sources",
                            "era_schema_version", "schema_version"))
# 标准 unit dict 的必填键（与 model._check_unit 的必填集合一致）
UNIT_REQUIRED_KEYS = ("uid", "team", "fighter_id", "race_id", "name", "slot", "skills")
# 标准 unit dict 的可选键与缺省值（与 model._check_unit 的 setdefault 集合一致）
UNIT_OPTIONAL_DEFAULTS = (("element", None), ("panel", None), ("relation", None), ("plugins", []),
                          ("handlers", []), ("tags", []), ("initial", None), ("job", None),
                          ("base_hp", None), ("skill_book", {}), ("psychic", None))
# 标准 unit dict 认得的全部键（未知键只告警）
UNIT_KNOWN_KEYS = frozenset(UNIT_REQUIRED_KEYS).union(
    key for key, _default in UNIT_OPTIONAL_DEFAULTS).union(
    ("sex", "summon", "almighty", "form_skills", "attack_kind", "form", "base_race_id",
     "power_max", "power_max_source", "source", "notes"))

# 外部原始字段别名表（子类可覆盖/扩展；顺序即优先级）
UNIT_ALIASES = {
    "fighter_id": ("fighter_id", "fid", "instance_id", "id", "精灵ID"),
    "race_id": ("race_id", "raceId", "race", "raceid", "id", "种族ID", "图鉴ID"),
    "name": ("name", "nick_name", "nickname", "名称", "精灵名", "皮肤名"),
    "team": ("team", "side", "阵营"),
    "slot": ("slot", "pos", "position", "位置"),
    "element": ("element", "属性"),
    "uid": ("uid",),
}
# 外部面板字段别名表（键必须是 model.PANEL_KEYS 之一）
PANEL_ALIASES = {
    "生命": "生命", "hp": "生命", "HP": "生命", "health": "生命", "max_hp": "生命", "最大生命": "生命",
    "超物攻": "超物攻", "atk": "超物攻", "attack": "超物攻", "物攻": "超物攻",
    "超魔攻": "超魔攻", "matk": "超魔攻", "magic_attack": "超魔攻", "魔攻": "超魔攻",
    "超物防": "超物防", "def": "超物防", "defense": "超物防", "物防": "超物防",
    "超魔防": "超魔防", "mdef": "超魔防", "magic_defense": "超魔防", "魔防": "超魔防",
    "速度": "速度", "speed": "速度", "spd": "速度",
    "起始气势": "起始气势", "vigour": "起始气势", "气势": "起始气势",
    "暴击率": "暴击率", "防暴率": "防暴率", "命中率": "命中率", "闪避率": "闪避率",
    "破击率": "破击率", "格挡率": "格挡率",
}
# 原始配置里没有面板时补 0 的比例类字段（缺它们不影响判定，但 detail 视图会缺列）
PANEL_ZERO_KEYS = ("暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率")


def _as_int(value):
    """整数或数字字符串 → int；其余（含 bool / None / 小数）返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == int(value):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text and (text.isdigit() or (text[:1] == "-" and text[1:].isdigit())):
            return int(text)
    return None


def _first_of(raw, names):
    """按优先级取第一个存在的字段值（None 视为不存在）。"""
    for name in names:
        value = raw.get(name)
        if value is not None:
            return value
    return None


def _note(context, message):
    """把非致命提示写进 context["warnings"]（context 不是 dict 时静默丢弃）。"""
    if isinstance(context, dict):
        context.setdefault("warnings", []).append(message)


class EraAdapter(object):
    """外部输入 → 标准 BattleInput 的通用版本化适配器（无状态，可复用）。"""

    # 适配器负责的时代包 ID（子类覆写）；实例化时可用 era_id= 覆盖
    era_id = ""
    # 适配器自身的 schema 版本
    schema_version = SCHEMA_VERSION
    # 外部字段别名表（子类可扩展）
    unit_aliases = UNIT_ALIASES
    panel_aliases = PANEL_ALIASES
    # 原始单位缺省属性（None 表示不补）
    default_element = None

    def __init__(self, era_id=None):
        if era_id is not None:
            if not isinstance(era_id, str) or not era_id.strip():
                raise InputError("EraAdapter.era_id 应为非空字符串")
            self.era_id = era_id.strip()
        elif not self.era_id:
            self.era_id = default_era_id()

    # ---------------------------------------------------------------- 单位

    def adapt_unit(self, raw_unit, *, context=None):
        """把一只精灵的外部原始配置/养成字典归约成标准 unit dict（不原地改入参）。

        已经是标准 unit dict 时走「补缺省字段 + 规整」的幂等分支；否则按别名表归约。
        非致命的丢弃/补齐会写进 context["warnings"]（context 为 dict 时）。
        """
        if not isinstance(raw_unit, dict):
            raise InputError("单位配置应为对象，收到 %s" % type(raw_unit).__name__)
        if self.is_standard_unit(raw_unit):
            return self._adapt_standard_unit(raw_unit)
        return self._reduce_raw_unit(raw_unit, context)

    def is_standard_unit(self, raw_unit):
        """是否已经是标准 unit dict（必填键齐全）。"""
        return isinstance(raw_unit, dict) and all(key in raw_unit for key in UNIT_REQUIRED_KEYS)

    def _adapt_standard_unit(self, raw_unit):
        out = copy.deepcopy(dict(raw_unit))
        for key, default in UNIT_OPTIONAL_DEFAULTS:
            if key not in out:
                out[key] = copy.deepcopy(default)
        return out

    def _reduce_raw_unit(self, raw_unit, context=None):
        team = _as_int(_first_of(raw_unit, self.unit_aliases["team"]))
        if team is None:
            team = _as_int((context or {}).get("team")) if isinstance(context, dict) else None
        team = 0 if team is None else team
        if team not in (0, 1):
            raise InputError("单位阵营 team 应为 0 或 1，收到 %r" % (team,))
        fighter_id = _as_int(_first_of(raw_unit, self.unit_aliases["fighter_id"]))
        race_raw = _first_of(raw_unit, self.unit_aliases["race_id"])
        race_id = race_raw if race_raw is not None else fighter_id
        if fighter_id is None:
            fighter_id = _as_int(race_raw)
        if fighter_id is None and race_id is None:
            raise InputError("单位配置缺少 fighter_id / id，无法归约")
        if race_id is None:
            race_id = fighter_id
        slot = _as_int(_first_of(raw_unit, self.unit_aliases["slot"]))
        slot = 0 if slot is None else slot
        name = _first_of(raw_unit, self.unit_aliases["name"])
        name = str(name) if name not in (None, "") else "单位%s" % (fighter_id,)
        uid = raw_unit.get("uid") or uid_of(team, fighter_id)
        out = {
            "uid": str(uid), "team": team, "fighter_id": fighter_id, "race_id": race_id,
            "name": name, "slot": slot,
            "panel": self.adapt_panel(raw_unit, context=context, where="单位 %s" % uid),
            "skills": self.adapt_skills(raw_unit, fighter_id),
        }
        for key, default in UNIT_OPTIONAL_DEFAULTS:
            if key in out:
                continue
            if key == "element":
                out[key] = self.default_element
            else:
                out[key] = copy.deepcopy(default)
        for key in ("tags", "plugins", "handlers"):
            if raw_unit.get(key) is not None:
                out[key] = copy.deepcopy(raw_unit[key])
        relation = self.adapt_relation(raw_unit, context=context)
        if relation is not None:
            out["relation"] = relation
        return out

    def adapt_relation(self, raw_unit, *, context=None):
        """原始配置里的关联关系：relation 为 dict 时原样深拷贝；字符串 + owner 时拼成标准形状。"""
        relation = raw_unit.get("relation")
        if isinstance(relation, dict):
            return copy.deepcopy(relation)
        if isinstance(relation, str) and relation:
            owner = raw_unit.get("owner") or raw_unit.get("owner_uid")
            if not isinstance(owner, str) or not owner:
                _note(context, "关联种类 %s 缺少 owner，已忽略" % relation)
                return None
            return {"kind": relation, "owner": owner}
        return None

    def adapt_panel(self, raw_unit, *, context=None, where="单位"):
        """面板归约：优先用显式 panel（只保留 model.PANEL_KEYS 里的键），否则按别名表收数值。"""
        panel = raw_unit.get("panel")
        out = {}
        if isinstance(panel, dict):
            unknown = sorted(set(panel) - set(PANEL_KEYS))
            if unknown:
                _note(context, "%s 的面板字段未登记，已忽略：%s" % (where, "、".join(unknown)))
            out.update({k: v for k, v in panel.items() if k in PANEL_KEYS})
        for alias, key in self.panel_aliases.items():
            if key in out:
                continue
            value = raw_unit.get(alias)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[key] = value
        if not out:
            return None
        for key in ("超物攻", "超魔攻"):
            peer = "超魔攻" if key == "超物攻" else "超物攻"
            if out.get(key) is None and out.get(peer) is not None:
                out[key] = max(1, int(float(out[peer]) // 2))
        if out.get("超魔防") is None and out.get("超物防") is not None:
            out["超魔防"] = out["超物防"]
        for key in PANEL_ZERO_KEYS:
            out.setdefault(key, 0.0)
        return out

    def adapt_skills(self, raw_unit, fighter_id):
        """技能归约：显式 skills 时逐项补 multiplier、保底 id；否则按 fighter_id 造一对演示技能。"""
        skills = raw_unit.get("skills")
        out = {}
        if isinstance(skills, dict):
            for kind in ("normal", "ultimate"):
                skill = skills.get(kind)
                if isinstance(skill, dict) and skill.get("id") is not None:
                    item = copy.deepcopy(skill)
                    item.setdefault("multiplier", 1.0)
                    out[kind] = item
        if out:
            return out
        base = _as_int(fighter_id) or 0
        return {"normal": {"id": 100000 + base, "multiplier": 1.0},
                "ultimate": {"id": 200000 + base, "multiplier": 2.0}}

    # ------------------------------------------------------------ 战斗输入

    def adapt_units(self, raw_input, *, context=None):
        """把 raw_input 里的单位列表逐只适配；外部结构请由具体时代的适配器先展开成 units。"""
        units = raw_input.get("units")
        if not isinstance(units, list) or not units:
            raise InputError("战斗输入缺少 units（非空列表）；"
                             "外部结构请由具体时代的适配器先展开成 units")
        return self._ensure_unique([self.adapt_unit(unit, context=context) for unit in units])

    def _ensure_unique(self, units, where="units"):
        """同一阵营内 uid 必须唯一：重复时给出比 normalize_input 更有指向性的中文提示。"""
        seen = set()
        for unit in units:
            uid = unit.get("uid")
            if uid in seen:
                raise InputError("%s 里 uid %s 重复：外部原始字段的 id 是实例号，"
                                 "同阵营多只请给不同 id，种族用 race/raceId" % (where, uid))
            seen.add(uid)
        return units

    def adapt_battle_input(self, raw_input, *, context=None):
        """外部输入 → 标准 BattleInput（已过 normalize_input 与 validate_input）。

        context 为 dict 时，会在其写入 "warnings"（告警列表）与 "era"（最终时代 ID），
        方便调用方在不改变返回契约的前提下拿到非致命提示。
        """
        if not isinstance(raw_input, dict):
            raise InputError("战斗输入应为 dict 形态的对象，收到 %s" % type(raw_input).__name__)
        data = dict(raw_input)                 # 浅拷贝：下面的 pop/set 都不碰调用方的 dict
        warnings = []
        declared_version = self._take_schema_version(data)
        era = self._take_era(data)
        data["version"] = _as_int(data.get("version")) or 1
        inner = dict(context) if isinstance(context, dict) else {}
        inner["warnings"] = []
        data["units"] = self.adapt_units(data, context=inner)
        warnings.extend(inner.get("warnings") or [])
        normalized, normal_warnings = normalize_input(data)
        warnings.extend(normal_warnings)
        normalized["era"] = era
        if declared_version is not None:
            normalized["era_schema_version"] = declared_version
        raw_sources = normalized.get("sources")
        if raw_sources is not None and not isinstance(raw_sources, dict):
            raise InputError("sources 应为对象")
        sources = dict(raw_sources or {})
        sources.setdefault("era_adapter", {"adapter": type(self).__name__, "era": era,
                                           "schema_version": self.schema_version})
        normalized["sources"] = sources
        warnings.extend(self.validate_input(normalized))
        if isinstance(context, dict):
            context["warnings"] = list(warnings)
            context["era"] = era
        return normalized

    def _take_schema_version(self, data):
        """校验并取出输入声明的 schema 版本；超前/非法版本抛 InputError。"""
        values = {}
        for key in ERA_SCHEMA_KEYS:
            if key in data:
                value = data.pop(key)
                if value is None:
                    continue
                values[key] = value
        if not values:
            return None
        for key, value in values.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise InputError("%s 应为整数 schema 版本，收到 %r" % (key, value))
        unique = set(values.values())
        if len(unique) > 1:
            raise InputError("schema_version 与 era_schema_version 不一致：%s"
                             % "、".join("%s=%s" % (k, values[k]) for k in ERA_SCHEMA_KEYS if k in values))
        version = unique.pop()
        self._check_version_number(version)
        return version

    def _check_version_number(self, version):
        if version > self.schema_version:
            raise InputError("输入 schema 版本 %d 超前于适配器 %s（当前 %d），请升级适配器"
                             % (version, type(self).__name__, self.schema_version))

    def _take_era(self, data):
        """校验并补全顶层 era；与适配器不一致时抛 InputError。"""
        era = data.pop("era", None)
        if era is None:
            return self.era_id
        if not isinstance(era, str):
            raise InputError("era 应为时代包 ID 字符串，收到 %s" % type(era).__name__)
        era = era.strip()
        if not era:
            raise InputError("era 不能为空字符串")
        if era != self.era_id:
            raise InputError("输入声明的 era=%s 与适配器 %s 不一致，请换用对应时代的适配器"
                             % (era, self.era_id))
        return era

    # --------------------------------------------------------------- 校验

    def validate_input(self, battle_input):
        """对适配后的输入做时代侧校验：硬错误抛 InputError，其余返回 list[str] 告警。"""
        if not isinstance(battle_input, dict):
            raise InputError("战斗输入应为对象，收到 %s" % type(battle_input).__name__)
        warnings = []
        era = battle_input.get("era")
        if era is None:
            warnings.append("输入未声明 era，按适配器时代 %s 处理" % self.era_id)
        else:
            if not isinstance(era, str) or not era.strip():
                raise InputError("era 应为非空字符串")
            era = era.strip()
            if era != self.era_id:
                raise InputError("输入 era=%s 与适配器时代 %s 不一致" % (era, self.era_id))
        version = battle_input.get("era_schema_version")
        if version is not None:
            if isinstance(version, bool) or not isinstance(version, int):
                raise InputError("era_schema_version 应为整数，收到 %r" % (version,))
            self._check_version_number(version)
            if version < self.schema_version:
                warnings.append("输入 schema 版本 %d 低于适配器 %d，按兼容口径处理"
                                % (version, self.schema_version))
        units = battle_input.get("units")
        if not isinstance(units, list) or not units:
            raise InputError("units 应为非空列表")
        teams = set()
        for n, unit in enumerate(units):
            where = "units[%d]" % n
            if not isinstance(unit, dict):
                raise InputError("%s 应为对象" % where)
            missing = [key for key in UNIT_REQUIRED_KEYS if key not in unit]
            if missing:
                raise InputError("%s 缺少 %s" % (where, "、".join(missing)))
            team = unit.get("team")
            if team not in (0, 1) or isinstance(team, bool):
                raise InputError("%s.team 应为 0 或 1" % where)
            teams.add(team)
            panel = unit.get("panel")
            if not isinstance(panel, dict) or not panel:
                warnings.append("%s（%s）没有面板，引擎只能靠 initial 开战" % (where, unit.get("uid")))
            unknown = sorted(set(unit) - UNIT_KNOWN_KEYS)
            if unknown:
                warnings.append("%s 含未登记字段（引擎忽略）：%s" % (where, "、".join(unknown)))
        for team in (0, 1):
            if team not in teams:
                raise InputError("阵营 %d 没有单位" % (team,))
        unknown_top = sorted(key for key in battle_input if key not in TOP_LEVEL_KEYS)
        if unknown_top:
            warnings.append("输入含未登记的顶层键（引擎忽略）：%s" % "、".join(unknown_top))
        warnings.extend(self.validate_era_specific(battle_input))
        return warnings

    def validate_era_specific(self, battle_input):
        """时代特有的额外校验（基类不做任何事，子类覆写并返回告警列表）。"""
        return []


class LingchuAdapter(EraAdapter):
    """灵初时代适配器：标准灵初 BattleInput + 客户端原始字段/养成摘要归约。

    灵初口径要点（见 aoqi_sim/eras/lingchu.py）：
    - 面板即「已含养成的最终面板」，所以养成摘要直接按面板字段读（hp/atk/def… 或中文键名）；
    - 上阵规则 6 主体 + 1 关联：超出时只告警（战报输入经常包含伴生/神使）；
    - 契约/召唤/天觉契约都算「关联单位」，同一 owner 下可有多只。
    """

    era_id = "lingchu"
    schema_version = 1
    default_element = None
    unit_aliases = dict(UNIT_ALIASES, **{
        "fighter_id": ("fighter_id", "fid", "instance_id", "id", "精灵ID", "实例ID"),
        "race_id": ("race_id", "raceId", "race", "raceid", "id", "种族ID", "图鉴ID", "本体ID"),
        "name": ("name", "nick_name", "nickname", "名称", "精灵名", "皮肤名"),
    })

    def adapt_unit(self, raw_unit, *, context=None):
        out = super(LingchuAdapter, self).adapt_unit(raw_unit, context=context)
        if out.get("base_race_id") is None and isinstance(raw_unit, dict):
            base = _as_int(_first_of(raw_unit, ("base_race_id", "groupRaceId", "本体raceId")))
            if base is not None:
                out["base_race_id"] = base
        return out

    def validate_era_specific(self, battle_input):
        warnings = []
        units = battle_input.get("units") or []
        by_team = {}
        for unit in units:
            by_team.setdefault(unit.get("team"), []).append(unit)
        for team in (0, 1):
            rows = by_team.get(team) or []
            mains = [u for u in rows if not u.get("relation")]
            related = [u for u in rows if u.get("relation")]
            if len(mains) > 6:
                warnings.append("阵营 %d 的主体单位有 %d 个，超过灵初上阵规则 6+1"
                                % (team, len(mains)))
            if len(related) > 1:
                kinds = sorted({(u.get("relation") or {}).get("kind") or "?" for u in related})
                warnings.append("阵营 %d 带 %d 只关联单位（%s）；灵初常见为 1 只契约精灵"
                                % (team, len(related), "、".join(kinds)))
            if not mains:
                warnings.append("阵营 %d 没有主体单位（只有关联单位）" % team)
            slots = {}
            for unit in mains:
                slots.setdefault(unit.get("slot"), []).append(unit.get("uid"))
            for slot, uids in sorted(slots.items(), key=lambda item: str(item[0])):
                if len(uids) > 1:
                    warnings.append("阵营 %d 的 %s 号格有多个主体单位：%s"
                                    % (team, slot, "、".join(str(uid) for uid in uids)))
        return warnings


EXAMPLE_NEXT_ERA_ID = "example_next"


class ExampleNextAdapter(EraAdapter):
    """示例新世代适配器：把极简 sides/fighters 结构归约成标准 BattleInput。

    极简 schema（示例，见 aoqi_sim/eras/template_next.py 的文档）：

        {
          "max_rounds": 10,                       # 可选，进 scene.max_rounds
          "sides": [                              # 或 "fighters": [{"side": 0, ...}, ...]
            [{"id": 9001, "name": "星织者", "hp": 90000, "atk": 1200, "def": 200, "pos": 0}],
            [{"id": 9002, "name": "暗星卫", "hp": 70000, "atk": 900,  "def": 200, "pos": 0}]
          ],
          "resources": {"0": {"领域值": 3}},        # 可选：转成 scene.resources
          "meta": {"来源": "前端试用页"}            # 可选：写进 sources.example_next
        }

    归约规则（都是「能跑通」所必需的缺省，不是玩法规则）：
    - 属性缺省 "21"，且 scene.restraint 补一张 {21: {21: 1.0}} 的克制表（避免「场景没有属性克制表」）；
    - 双攻相等时把超魔攻降为超物攻的一半，让引擎能判出物理攻击（否则整场记「不支持」）；
    - 生命/双防缺失直接报错（normalize_input 也会拦，这里提前给出中文位置）。
    """

    era_id = EXAMPLE_NEXT_ERA_ID
    schema_version = 1
    default_element = "21"
    unit_aliases = dict(UNIT_ALIASES, **{
        "fighter_id": ("fighter_id", "id", "fid"),
        "race_id": ("race_id", "raceId", "race", "id"),
    })

    def adapt_units(self, raw_input, *, context=None):
        if isinstance(raw_input.get("units"), list) and raw_input["units"]:
            return self._ensure_unique([self.adapt_unit(unit, context=context)
                                        for unit in raw_input["units"]])
        # sides / fighters 属于「极简输入」的语法糖：展开后从待规范化的 dict 里拿掉，
        # 否则 normalize_input 会把它们当未知顶层键保留下来（只告警，但会污染快照）。
        sides = raw_input.pop("sides", None)
        fighters = raw_input.pop("fighters", None)
        if sides is not None:
            return self._ensure_unique(self._adapt_sides(sides, context), where="sides")
        if isinstance(fighters, list) and fighters:
            out = []
            for index, fighter in enumerate(fighters):
                if not isinstance(fighter, dict):
                    raise InputError("fighters[%d] 应为对象" % index)
                inner = dict(context) if isinstance(context, dict) else {}
                inner["team"] = _as_int(fighter.get("side", fighter.get("team")))
                out.append(self.adapt_unit(fighter, context=inner))
            return self._ensure_unique(out, where="fighters")
        raise InputError("example_next 适配器需要 units、sides 或 fighters 之一")

    def _adapt_sides(self, sides, context):
        if isinstance(sides, dict):
            pairs = [(0, sides.get(0, sides.get("0"))), (1, sides.get(1, sides.get("1")))]
        elif isinstance(sides, (list, tuple)):
            if len(sides) != 2:
                raise InputError("sides 应为两队（长度 2），收到长度 %d" % len(sides))
            pairs = [(0, sides[0]), (1, sides[1])]
        else:
            raise InputError("sides 应为长度 2 的列表或有 0/1 键的对象")
        out = []
        for team, roster in pairs:
            if not isinstance(roster, (list, tuple)) or not roster:
                raise InputError("sides[%d] 应为非空精灵列表" % team)
            for index, fighter in enumerate(roster):
                if not isinstance(fighter, dict):
                    raise InputError("sides[%d][%d] 应为对象" % (team, index))
                inner = dict(context) if isinstance(context, dict) else {}
                inner["team"] = team
                out.append(self.adapt_unit(fighter, context=inner))
        return out

    def _reduce_raw_unit(self, raw_unit, context=None):
        out = super(ExampleNextAdapter, self)._reduce_raw_unit(raw_unit, context=context)
        panel = out.get("panel") or {}
        if not panel or panel.get("生命") is None:
            raise InputError("单位 %s 缺少生命（hp），示例世代必须有面板生命" % out.get("uid"))
        attack, magic = panel.get("超物攻"), panel.get("超魔攻")
        if attack is not None and magic is not None and float(attack) == float(magic):
            panel["超魔攻"] = max(1.0, float(attack) // 2)
        out["panel"] = panel
        out.setdefault("element", self.default_element)
        return out

    def adapt_battle_input(self, raw_input, *, context=None):
        if not isinstance(raw_input, dict):
            raise InputError("战斗输入应为 dict 形态的对象，收到 %s" % type(raw_input).__name__)
        data = dict(raw_input)
        extremes = {}
        for key in ("resources", "meta", "metadata", "max_rounds", "seed"):
            if key in data:
                extremes[key] = data.pop(key)
        adapted = super(ExampleNextAdapter, self).adapt_battle_input(data, context=context)
        scene = dict(adapted.get("scene") or {})
        if "max_rounds" in extremes and extremes["max_rounds"] is not None:
            rounds = _as_int(extremes["max_rounds"])
            if rounds is None or rounds < 1:
                raise InputError("max_rounds 应为正整数，收到 %r" % (extremes["max_rounds"],))
            scene["max_rounds"] = rounds
        if "seed" in extremes and extremes["seed"] is not None:
            seed = _as_int(extremes["seed"])
            if seed is None:
                raise InputError("seed 应为整数，收到 %r" % (extremes["seed"],))
            scene["seed"] = seed
        if scene.get("restraint") is None:
            scene["restraint"] = {"coeffs": {self.default_element: {self.default_element: 1.0}},
                                  "weak": 1.0, "strong": 1.0}
        # 新世代没有灵初的阵型加成表：缺省显式给 0 档，避免引擎记「阵型加成未提供」
        affixes = dict(scene.get("formation_affix") or {})
        for team in ("0", "1"):
            if affixes.get(team) is None:
                affixes[team] = 0
        scene["formation_affix"] = affixes
        if extremes.get("resources") is not None:
            scene["resources"] = self._scene_resources(extremes["resources"])
        adapted["scene"] = scene
        sources = dict(adapted.get("sources") or {})
        meta = extremes.get("meta", extremes.get("metadata"))
        if meta is not None:
            sources["example_next"] = {"meta": meta}
        adapted["sources"] = sources
        return adapted

    def _scene_resources(self, raw):
        """{阵营: {资源名: 数值或 {"value","max"}}} → scene.resources 的标准形状。"""
        if not isinstance(raw, dict):
            raise InputError("resources 应为对象，键为 0 或 1")
        out = {}
        for key, entry in raw.items():
            team = str(_as_int(key))
            if team not in ("0", "1"):
                raise InputError("resources 的键应为 0 或 1，收到 %r" % (key,))
            if not isinstance(entry, dict):
                raise InputError("resources.%s 应为对象" % team)
            row = {}
            for name, value in entry.items():
                if isinstance(value, dict):
                    row[name] = {"value": value.get("value"), "max": value.get("max")}
                else:
                    number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
                    if number is None:
                        raise InputError("resources.%s.%s 应为数值或 {value, max}" % (team, name))
                    row[name] = {"value": number, "max": None}
            out[team] = row
        return out


def get_era_adapter(era_id=None):
    """按时代 ID 取适配器：EraPack.adapter 优先，未挂时回退通用 EraAdapter(era_id=pack.id)。

    era_id 为 None/空串时取缺省时代（aoqi_sim.era.default_era_id()，即 "lingchu"）；
    未知时代仍按 get_era() 的口径抛 KeyError，不做静默回退。
    """
    if era_id is None or (isinstance(era_id, str) and not era_id.strip()):
        era_id = default_era_id()
    if isinstance(era_id, str):
        era_id = era_id.strip()
    pack = get_era(era_id)
    adapter = getattr(pack, "adapter", None)
    if adapter is not None:
        return adapter
    return EraAdapter(era_id=pack.id)
