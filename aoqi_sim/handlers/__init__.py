"""专属处理器：每只精灵一个模块，按 raceId 注册，只通过 HandlerAPI 调用引擎的通用能力。

模块约定：RACE_IDS = (raceId, ...)；register(api) 中用 api.on(时机, 回调) 登记，回调签名 fn(api, ctx)。
需要覆盖皮肤的本体可以把本体 raceId 写进 BASE_RACE_IDS：单位的 base_race_id（图鉴 groupRaceId 归一）
命中它时，用本体注册的回调处理该皮肤。
"""
import importlib
import pkgutil
from typing import Optional

from ..plugins import TIMINGS
from ..query import query_units


def load_handlers():
    reg = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if not info.name.startswith("race_"):
            continue
        mod = importlib.import_module("%s.%s" % (__name__, info.name))
        for rid in mod.RACE_IDS:
            if rid in reg:
                raise ValueError("处理器 raceId %d 重复" % rid)
            reg[rid] = mod
    return reg


def handler_for(spec, registry):
    """单位输入 → 处理器模块：先按自身 race_id，再按 BASE_RACE_IDS 里登记的本体 raceId。"""
    mod = registry.get(spec["race_id"])
    if mod is not None:
        return mod
    base = spec.get("base_race_id")
    if base is not None and base != spec["race_id"]:
        for candidate in registry.values():
            if base in (getattr(candidate, "BASE_RACE_IDS", ()) or ()):
                return candidate
    return None


def load_scene_handlers():
    """场景处理器单独注册，避免改变单位处理器的加载行为。"""
    reg = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if not info.name.startswith("scene_"):
            continue
        mod = importlib.import_module("%s.%s" % (__name__, info.name))
        for sid in mod.SCENE_IDS:
            if sid in reg:
                raise ValueError("场景处理器 ID %s 重复" % sid)
            reg[sid] = mod
    return reg


class HandlerAPI(object):
    """引擎的受限外观：处理器只能通过这里读写战斗状态。"""

    _PASS = ("add_status", "consume_status", "remove_status", "remove_status_source", "status_source",
             "counter", "add_counter", "add_shield", "heal", "has_status", "reduce_status_stacks",
             "strike", "destroy", "destroy_rate", "change_vigour", "change_resource", "grant_extra_action", "grant_extra_turn",
             "force_next_turn", "unsupported", "base_hp", "add_bonus", "remove_bonus", "set_skill",
             "revive", "change_element", "pay_power", "report_power_fallback")

    def __init__(self, engine, owner_uid, team=None):
        self._engine, self.owner_uid = engine, owner_uid
        self.team = engine.units[owner_uid].team if owner_uid is not None else team
        self.callbacks = {}
        for name in self._PASS:
            setattr(self, name, getattr(engine, name))

    def random(self):
        return self._engine.judge.rng.random()

    def end_battle(self, winner, reason):
        return self._engine.end_battle(winner, reason)

    def on(self, timing, fn, when_dead=False):
        if timing not in TIMINGS:
            raise ValueError("未知时机 %s" % timing)
        self.callbacks.setdefault(timing, []).append((fn, when_dead))

    def turn_actors(self, team):
        return list(self._engine.turn_actors[team])

    def has_immediate_turn(self):
        """是否已有立即开始的额外完整回合（只读）。"""
        return bool(self._engine.queue.immediate)

    def turn_number(self, team):
        return self._engine.queue.turns[team]

    @property
    def round(self):
        return self._engine.round

    @property
    def era(self):
        """当前世代（平行轨道 Track B 的 `Engine.era`）；引擎还没合并时安全返回 None。"""
        return getattr(self._engine, "era", None)

    @property
    def current_kind(self):
        return self._engine.current_kind

    @property
    def current_targets(self):
        """本次出手已选中的目标 uid（只读副本）。"""
        return list(self._engine.current_targets)

    def unit(self, uid):
        return self._engine.units[uid]

    def skill_role(self, uid, skill_id):
        """按单位输入中的技能编号返回天命、普攻或超杀角色。"""
        wanted = _skill_number(skill_id)
        if wanted is None:
            return None
        spec = self._engine.units[uid].spec
        skills = spec.get("skills") or {}
        for role in ("normal", "ultimate", "legend"):
            skill = skills.get(role)
            if not isinstance(skill, dict):
                continue
            if _skill_number(skill.get("id")) == wanted:
                return role
        return None

    def resource(self, team, name):
        return self._engine.resources.get(team, {}).get(name, {}).get("value", 0)

    def unit_resource(self, uid, name, default=0.0):
        """读取单位资源；Track B 的 `Engine.unit_resource` 尚未合并时返回 default。"""
        getter = getattr(self._engine, "unit_resource", None)
        if getter is None:
            return default
        return getter(uid, name, default)

    def set_unit_resource(self, uid, name, value, *, reason=None):
        """设置单位资源；引擎未提供接口时静默跳过（并行开发期间的兼容垫片）。"""
        setter = getattr(self._engine, "set_unit_resource", None)
        if setter is None:
            return None
        if reason is None:
            return setter(uid, name, value)
        return setter(uid, name, value, reason=reason)

    def add_unit_resource(self, uid, name, delta, *, reason=None):
        """增减单位资源；引擎未提供接口时静默跳过（并行开发期间的兼容垫片）。"""
        adder = getattr(self._engine, "add_unit_resource", None)
        if adder is None:
            return None
        if reason is None:
            return adder(uid, name, delta)
        return adder(uid, name, delta, reason=reason)

    # ---- 阵营级时代资源（Track C 补齐 §3.8 遗留项）----
    # 与 Engine.team_resource / set_team_resource / add_team_resource 签名逐字对齐；
    # 每一处都用 hasattr/getattr 安全守卫，老引擎（或只实现单位级的引擎）缺少对应方法时
    # 读返回 default、写与增减静默返回 None，处理器不需要再写 api._engine 穿透或自己兜底。
    def team_resource(self, team: int, key: str, default: float = 0.0):
        """读取阵营资源；Track B 的 `Engine.team_resource` 尚未合并时返回 default。"""
        getter = getattr(self._engine, "team_resource", None)
        if getter is None:
            return default
        return getter(team, key, default)

    def set_team_resource(self, team: int, key: str, value: float, *, reason: Optional[str] = None):
        """设置阵营资源（按时代声明裁剪并记事件）；引擎未提供接口时静默跳过。"""
        setter = getattr(self._engine, "set_team_resource", None)
        if setter is None:
            return None
        if reason is None:
            return setter(team, key, value)
        return setter(team, key, value, reason=reason)

    def add_team_resource(self, team: int, key: str, delta: float, *, reason: Optional[str] = None):
        """增减阵营资源，返回增量后的值；引擎未提供接口时静默跳过（返回 None）。"""
        adder = getattr(self._engine, "add_team_resource", None)
        if adder is None:
            return None
        if reason is None:
            return adder(team, key, delta)
        return adder(team, key, delta, reason=reason)

    def units(self, team=None, alive=True):
        """按 (阵营, 格子, uid) 排序的单位列表（只读使用）；team 为 None 时取双方，alive 为 True 时只取存活单位。"""
        out = [u for u in self._engine.units.values()
               if (team is None or u.team == team) and (not alive or u.alive)]
        return sorted(out, key=lambda u: (u.team, u.slot, u.uid))

    def query(self, spec, *, actor_uid=None, event=None):
        """按组合式查询 DSL（见 aoqi_sim/query.py）选目标，返回 uid 列表。

        `actor_uid` 用于在不修改调用方 event 的前提下补充`actor`上下文（`anchor`/`exclude`
        里的 "actor" 随之生效）：内部复制一份 event 再写入，调用方的 dict 不会被改动。
        """
        payload = event
        if actor_uid is not None:
            payload = dict(event) if isinstance(event, dict) else {}
            payload["actor"] = self._engine.units.get(actor_uid)
        return query_units(self._engine, self.owner_uid, self.team, spec, event=payload)

    def rule(self, key):
        """当前生效的规则项（只读），例如 ult_threshold。"""
        return self._engine.rules[key]

    def hero(self, team):
        """阵营的英雄技输入（只读副本），没有时为 None。"""
        hero = (self._engine.input["heroes"] or {}).get(str(team))
        return dict(hero) if hero else None

    def has_status(self, uid, name):
        return self._engine.statuses.has(uid, name)

    def status(self, uid, name):
        return self._engine.statuses.get(uid, name)

    def statuses(self, uid, name):
        """按名称读取单位身上的全部同名状态（只读副本）。"""
        return self._engine.statuses.get_all(uid, name)

    def extend_status(self, uid, name, source, turns=1, unit="完整回合"):
        """把指定来源的状态实例延长 turns 个 unit（[多职协同]的延长效果；已到期的不恢复）。

        返回是否真的延长：状态不存在或已到期时返回 False；计法不是 unit 时抛 ValueError。
        这是「薄包装」——引擎没有通用的延长接口，这里只改这一份状态的剩余次数并记一条日志。
        """
        status = self._engine.statuses.get_source(uid, name, source)
        if status is None or status.duration is None:
            return False
        if status.duration["unit"] != unit:
            raise ValueError("状态 %s 的计法是 %s，不能用 %s 延长"
                             % (name, status.duration["unit"], unit))
        status.duration["left"] += turns
        self._engine._emit({"type": "效果", "effect": "延长状态", "unit": uid, "name": name,
                            "duration_unit": unit, "left": status.duration["left"], "source": source})
        return True


def _skill_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
