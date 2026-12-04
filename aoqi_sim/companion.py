"""伴生单位（克隆、异灵、天觉契约）的单位定义：引擎开战创建与试用回放对号共用。"""
import copy

from .assemble import companion_inherited_plugins
from .damage import clone_attack_kind


class CompanionError(ValueError):
    """伴生单位定义无法生成（中文原因）。"""


# 克隆体不继承的「本体专属」字段：官方原文只说克隆复制**普攻、超杀、天命**（6777 造物铸生·以撒），
# 超级英雄生命（almighty）、天觉模板与召唤（summon）、龙形态技能（form_skills）、书灵效果（book_*）、
# 通灵技（psychic）都属于被克隆者自己的专属能力，克隆体不该带走——否则克隆终湮神会自己召唤天觉、
# 自己加超级英雄生命（第 1 批 T2）。待验证：真实战报里克隆体是否确实没有这些痕迹。
# E 系列第 2 轮（2026-10-21）：`from-report` 直接以战报单位建克隆体，原先没有走这份清理，克隆 7580
# 仍会自己进入龙形态、拿[抢占先机]并召唤天觉（e11-b 0:3386 气势/灵盾差异）。清理抽成
# `drop_clone_own_fields`，两条构造路径共用。
_CLONE_DROPPED_FIELDS = ("almighty", "summon", "book_effects", "book_race", "book_uid",
                         "book_spec", "form_skills", "psychic")


def drop_clone_own_fields(template):
    """去掉克隆体不该继承的本体专属字段（原地修改并返回 template）。"""
    for field in _CLONE_DROPPED_FIELDS:
        template.pop(field, None)
    return template


def companion_spec(owner_spec, kind, uid, slot, source_spec=None, virtual_contract=None):
    """生成克隆/异灵的单位定义（深拷贝，不改入参）。"""
    if kind == "克隆":
        if not isinstance(source_spec, dict):
            raise CompanionError("克隆没有可克隆的精灵")
        template = copy.deepcopy(source_spec)
        # 继承契约复制来的插件（「继承:」前缀）属于契约精灵的天命，克隆体没有该契约，不带过去；
        # 英雄技插件（「英雄技:」前缀）属于上阵的那一位授予者，克隆体不是授予者，带过去会让
        # 整场英雄技按份数重复结算（7686 释放分身后降魂翻倍，2026-11-23 定案）。
        template["plugins"] = [item for item in template.get("plugins") or []
                               if not (item if isinstance(item, str) else item["id"]).startswith(
                                   ("继承:", "英雄技:"))]
        # 只复制普攻、超杀、天命（含技能子句与词条插件）；本体专属能力随下面这些字段一起丢掉
        drop_clone_own_fields(template)
        template["name"] = owner_spec.get("name") or template.get("name")
        # 攻击类型跟随被克隆者，数值取持有者面板对应的攻击（精灵试用 trial-35）
        kind_of_source = clone_attack_kind(source_spec)
        if kind_of_source is not None:
            template["attack_kind"] = kind_of_source
    elif kind == "异灵":
        template = owner_spec.get("companion")
        if not isinstance(template, dict):
            raise CompanionError("%s 没有异灵模板，无法创建异灵" % owner_spec.get("uid"))
        template = copy.deepcopy(template)
    else:
        raise CompanionError("未知的伴生单位类型 %s" % kind)
    relation = {"kind": kind, "owner": owner_spec["uid"]}
    if source_spec is not None and kind == "克隆":
        relation["source"] = source_spec["uid"]
    template.update({"uid": uid, "team": owner_spec["team"], "fighter_id": uid, "slot": slot,
                     "panel": copy.deepcopy(owner_spec.get("panel")), "relation": relation,
                     "initial": None, "handlers": []})
    if kind == "异灵":
        # 异灵 raceId = **本体 raceId + 1**（皮肤按皮肤算）。官方图鉴：7355→7356（灵初秩序追击者）、
        # 6855→6856（正序执律·秩序追击者）、7355 的皮肤 7381→7382（鹤隐异灵，skills = 7381 的 +1）。
        # 装配侧的 `assemble._alien_companion` 按 base_race + 1 算，7381 会拿到 7356（基础版异灵），
        # 与战报里的真实单位（7382）不是一个 raceId；伴生创建这一层按本体 raceId 纠正，
        # 保证「战报已有异灵」与「引擎自建异灵」是同一个身份（B3 去重与对号都依赖它）。
        owner_race = owner_spec.get("race_id")
        if isinstance(owner_race, int) and not isinstance(owner_race, bool) and owner_race > 0:
            template["race_id"] = owner_race + 1
        template["base_race_id"] = owner_spec.get("base_race_id") or template.get("base_race_id")
        template["panel_source"] = "异灵复制本体面板（生命与本体相同，trial-34-zx6855）"
        # 基础职业：异灵模板是从本体图鉴抄出来的，模板自己没有 job 字段；缺了就继承本体，
        # 否则 7403 这类 `actor.base_job_in` 条件永远不成立（Wave 16 P0-3，Phase 1 §3.1）。
        if not template.get("job") and owner_spec.get("job"):
            template["job"] = owner_spec.get("job")
        # 继承本体的养成插件与天命词条（精灵试用 trial-35）
        template["plugins"] = list(template.get("plugins") or []) + companion_inherited_plugins(
            owner_spec.get("plugins"), template.get("plugins"))
        template["element"] = owner_spec.get("element")
        template["tags"] = list(dict.fromkeys(list(template.get("tags") or []) + ["异灵"]))
    if virtual_contract is not None:
        template["virtual_contract"] = int(virtual_contract)
    return template


def summon_spec(owner_spec, uid, slot):
    """天觉契约的单位定义（深拷贝主人的独立模板）。"""
    template = owner_spec.get("summon")
    if not isinstance(template, dict):
        raise CompanionError("缺少天觉独立模板，无法召唤")
    template = copy.deepcopy(template)
    template.update({"uid": uid, "slot": slot, "team": owner_spec["team"],
                     "relation": {"kind": "天觉契约", "owner": owner_spec["uid"]},
                     "_summon_hero_applied": True})
    return template
