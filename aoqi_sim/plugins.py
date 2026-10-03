"""插件：一组触发器 + 元数据。一个关卡、一套 PVP 加成、一个技能、一颗星神、一个词条各是一个插件文件。

触发器：{"when": 时机, "if": {条件}, "target": 选择器, "filter": {筛选}, "do": [积木], "limit": 次数限制}
条件与选择器中的「己阵/敌阵」相对于插件绑定的阵营：单位插件绑定到该单位所在阵营，场景插件由
scene.plugins 指定阵营。
"""
import json
import os

from .effects import NEEDS_TARGET, PluginError, validate_effect
from .jobs import BASE_JOBS, base_job

TIMINGS = ("开战", "大回合开始", "出手前", "受击", "受击后", "击杀", "首次死亡", "出手后", "出手结算后",
           "完整回合结束", "完整回合结束后", "大回合结束")
SELECTORS = ("自身", "行动者", "目标", "己阵全体", "敌阵全体")
CONDITIONS = ("actor.side", "target.side", "event.side", "actor.tag", "target.tag", "actor.is_owner",
              "target.is_owner", "round.gte", "round.lte", "skill.kind", "skill.id", "actor.hp_full",
              "target.base_job_in", "target.base_job_not_in", "owner.status", "owner.no_status",
              "target.status", "owner.has_contract", "scene.pvp")
FILTERS = ("tag", "not_tag", "target.base_job")
STATUSES = ("文档确认", "实战验证", "待验证")
_PLUGIN_KEYS = ("id", "name", "status", "source", "triggers", "note", "params")
_TRIGGER_KEYS = ("when", "if", "target", "filter", "do", "limit")


def load_plugin(data, where="插件"):
    if not isinstance(data, dict):
        raise PluginError("%s 应为对象" % where)
    for key in ("id", "name", "status", "triggers"):
        if key not in data:
            raise PluginError("%s 缺少 %s" % (where, key))
    extra = sorted(set(data) - set(_PLUGIN_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    for key in ("id", "name"):
        if not (isinstance(data[key], str) and data[key]):
            raise PluginError("%s：%s 应为非空字符串" % (where, key))
    if "source" in data and not isinstance(data["source"], dict):
        raise PluginError("%s：source 应为对象" % where)
    if "note" in data and not isinstance(data["note"], str):
        raise PluginError("%s：note 应为字符串" % where)
    params = data.get("params") or {}
    if not isinstance(params, dict) or not all(
            isinstance(k, str) and k and (v is None or (isinstance(v, (int, float)) and not isinstance(v, bool)))
            for k, v in params.items()):
        raise PluginError("%s：params 应为 {参数名: 默认数值或 null}" % where)
    if data["status"] not in STATUSES:
        raise PluginError("%s：status 应为 %s 之一" % (where, "、".join(STATUSES)))
    triggers = data["triggers"]
    if not isinstance(triggers, list) or not triggers:
        raise PluginError("%s：triggers 应为非空列表" % where)
    label = "%s（%s）" % (where, data["id"])
    return {"id": data["id"], "name": data["name"], "status": data["status"],
            "source": data.get("source") or {}, "params": dict(params),
            "triggers": [_check_trigger(t, "%s.triggers[%d]" % (label, n), params) for n, t in enumerate(triggers)]}


def _check_trigger(t, where, declared=()):
    if not isinstance(t, dict):
        raise PluginError("%s 应为对象" % where)
    extra = sorted(set(t) - set(_TRIGGER_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    if t.get("when") not in TIMINGS:
        raise PluginError("%s：未知时机 %r" % (where, t.get("when")))
    for key in ("if", "filter", "limit"):
        if key in t and not isinstance(t[key], dict):
            raise PluginError("%s：%s 应为对象" % (where, key))
    cond = t.get("if", {})
    for key, value in cond.items():
        if key not in CONDITIONS:
            raise PluginError("%s：未知条件 %s" % (where, key))
        if key in ("round.gte", "round.lte", "skill.id") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key == "skill.kind" and value not in ("normal", "ultimate"):
            raise PluginError("%s：条件 skill.kind 应为 normal 或 ultimate" % where)
        if key.endswith(".side") and value not in ("己阵", "敌阵"):
            raise PluginError("%s：条件 %s 应为己阵或敌阵" % (where, key))
        if key.endswith(".is_owner") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key.endswith(".tag") and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为标签名" % (where, key))
        if key == "actor.hp_full" and value is not True:
            raise PluginError("%s：条件 actor.hp_full 只能写 true（自身生命等于生命上限）" % where)
        if key == "scene.pvp" and not isinstance(value, bool):
            raise PluginError("%s：条件 scene.pvp 应为 true/false" % where)
        if key in ("target.base_job_in", "target.base_job_not_in"):
            if (not isinstance(value, list) or not value
                    or not all(isinstance(job, str) and job in BASE_JOBS for job in value)):
                raise PluginError("%s：条件 %s 应为基础职业名列表（%s）" %
                                  (where, key, "、".join(BASE_JOBS)))
        if key in ("owner.status", "owner.no_status", "target.status"):
            if not isinstance(value, str) or not value:
                raise PluginError("%s：条件 %s 应为非空状态名" % (where, key))
        if key == "owner.has_contract" and not isinstance(value, bool):
            raise PluginError("%s：条件 owner.has_contract 应为 true/false" % where)
    target = t.get("target")
    if target is not None and target not in SELECTORS:
        raise PluginError("%s：未知选择器 %r" % (where, target))
    filt = t.get("filter", {})
    for key, value in filt.items():
        ok = key in FILTERS and isinstance(value, str) and value
        if key == "target.base_job":
            ok = value in ("神速", "神攻", "神平衡", "神盾")
        if not ok:
            raise PluginError("%s：未知筛选 %s" % (where, key))
    do = t.get("do")
    if not isinstance(do, list) or not do:
        raise PluginError("%s：do 应为非空积木列表" % where)
    effects = [validate_effect(e, "%s.do[%d]" % (where, n), declared) for n, e in enumerate(do)]
    for e in effects:
        if e["effect"] in NEEDS_TARGET and target is None:
            raise PluginError("%s：积木 %s 需要 target" % (where, e["effect"]))
    limit = t.get("limit")
    if limit is not None:
        ok = (isinstance(limit, dict) and len(limit) == 1 and list(limit)[0] in ("per_battle", "per_round")
              and isinstance(list(limit.values())[0], int) and not isinstance(list(limit.values())[0], bool)
              and list(limit.values())[0] >= 1)
        if not ok:
            raise PluginError("%s：limit 应为 {per_battle: 正整数} 或 {per_round: 正整数}" % where)
    return {"when": t["when"], "if": dict(cond), "target": target, "filter": dict(filt), "do": effects,
            "limit": dict(limit) if limit else None}


def load_dir(path):
    """递归读取目录下全部 .json 插件，返回 {插件ID: 插件}。"""
    plugins = {}
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            full = os.path.join(root, name)
            try:
                with open(full, encoding="utf-8-sig") as stream:
                    data = json.load(stream)
            except (OSError, ValueError) as e:
                raise PluginError("插件 %s 读取失败：%s" % (full, e))
            p = load_plugin(data, full)
            if p["id"] in plugins:
                raise PluginError("插件 ID %s 重复：%s" % (p["id"], full))
            plugins[p["id"]] = p
    return plugins


def side_of(unit_team, binding_team):
    return "己阵" if unit_team == binding_team else "敌阵"


def matches(cond, ctx, report_unsupported=None):
    for key, want in cond.items():
        if key == "scene.pvp":
            if bool((ctx.get("scene") or {}).get("pvp", False)) != want:
                return False
            continue
        if key == "skill.id":
            if ctx.get("skill_id") != want:
                return False
            continue
        if key == "round.gte":
            if ctx.get("round", 0) < want:
                return False
            continue
        if key == "round.lte":
            if ctx.get("round", 0) > want:
                return False
            continue
        if key == "skill.kind":                  # 当前（最近一次）出手的技能类别
            if ctx.get("kind") != want:
                return False
            continue
        if key == "actor.hp_full":               # 自身生命等于生命上限（满血时类效果）
            who = ctx.get("actor") or ctx.get("owner")
            if who is None or want != (who.alive and who.hp >= who.max_hp):
                return False
            continue
        if key in ("target.base_job_in", "target.base_job_not_in"):
            target = ctx.get("target")
            job = base_job(target.spec.get("job")) if target is not None else None
            if job is None:
                if report_unsupported is not None:
                    report_unsupported("target.base_job", target, "事件目标的基础职业无法识别")
                return False
            if (job in want) != (key == "target.base_job_in"):
                return False
            continue
        if key in ("owner.status", "owner.no_status", "target.status"):
            who = ctx.get(key.split(".", 1)[0])
            statuses = ctx.get("statuses")
            if who is None or statuses is None:
                return False
            has_status = statuses.has(who.uid, want)
            if (key == "owner.no_status" and has_status) or (key != "owner.no_status" and not has_status):
                return False
            continue
        if key == "owner.has_contract":
            owner = ctx.get("owner")
            units = ctx.get("units")
            if owner is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            if not members or all(unit.spec.get("relation") is None for unit in members):
                if report_unsupported is not None:
                    report_unsupported("owner.has_contract", None, "缺少单位关系数据，无法判断契约精灵")
                return False
            has_contract = owner.alive and any(
                unit.alive and (unit.spec.get("relation") or {}).get("kind") == "契约"
                and unit.spec["relation"].get("owner") == owner.uid for unit in members)
            if has_contract != want:
                return False
            continue
        who, attr = key.split(".")
        if who == "event":
            team = ctx.get("event_team")
            if team is None or side_of(team, ctx["team"]) != want:
                return False
            continue
        unit = ctx.get(who)
        if unit is None:
            return False
        if attr == "side" and side_of(unit.team, ctx["team"]) != want:
            return False
        if attr == "tag" and want not in unit.tags:
            return False
        if attr == "is_owner":
            owner = ctx.get("owner")
            if (owner is not None and unit.uid == owner.uid) != want:
                return False
    return True


def select(selector, filt, ctx, units, allow_dead=()):
    """返回事件可用单位的 uid 列表；全体选择按 (格子, uid) 排序。

    默认只选存活单位。uid 出现在 allow_dead 里时，明确选择器（自身/行动者/目标）可以选中已死亡的单位
    （用于「击杀」「首次死亡」这类目标就是刚死亡单位的事件）；全体选择始终只含存活单位。
    """
    if selector is None:
        return []
    explicit = selector in ("自身", "行动者", "目标")
    if selector == "自身":
        picked = [ctx.get("owner")]
    elif selector == "行动者":
        picked = [ctx.get("actor")]
    elif selector == "目标":
        picked = [ctx.get("target")]
    else:
        mine = selector == "己阵全体"
        picked = sorted((u for u in units.values() if (u.team == ctx["team"]) == mine),
                        key=lambda u: (u.slot, u.uid))
    picked = [u for u in picked if u is not None and (u.alive or (explicit and u.uid in allow_dead))]
    if "tag" in filt:
        picked = [u for u in picked if filt["tag"] in u.tags]
    if "not_tag" in filt:
        picked = [u for u in picked if filt["not_tag"] not in u.tags]
    if "target.base_job" in filt:                # 官方基础职业（job 编号个位 1-4），见 jobs.base_job
        picked = [u for u in picked if base_job(u.spec.get("job")) == filt["target.base_job"]]
    return [u.uid for u in picked]
