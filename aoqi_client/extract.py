"""从 SWF 中抽取图鉴记录与技能表。"""
from aoqi_client.abc import AbcFile
from aoqi_client.avm import Call, Ref, evaluate_cinit
from aoqi_client.swf import abc_blocks


class ExtractError(Exception):
    pass


def _classes(swf_bytes):
    """逐个产出 (AbcFile, 类名, class_info)。"""
    for data in abc_blocks(swf_bytes):
        abc = AbcFile(data)
        for ins, cl in zip(abc.instances, abc.classes):
            yield abc, abc.name(ins["name"]), cl


def _plain(v):
    return None if isinstance(v, (Call, Ref)) else v


def create_param_names(interfaces_swf):
    """PetDictionaryDataItem.create 的参数名，即图鉴记录的字段名。"""
    for abc, cname, cl in _classes(interfaces_swf):
        if cname != "PetDictionaryDataItem":
            continue
        for t in cl["traits"]:
            if "method" in t and abc.name(t["name"]) == "create":
                names = abc.methods[t["method"]]["param_names"]
                if names:
                    return names
    raise ExtractError("找不到 PetDictionaryDataItem.create 的参数名")


def extract_pets(dict_swf, param_names):
    """收集形如 {键: PetDictionaryDataItem.create(...)} 的图鉴记录。"""
    pets = {}
    for abc, _, cl in _classes(dict_swf):
        for value in evaluate_cinit(abc, cl["cinit"]).values():
            if not isinstance(value, dict):
                continue
            for key, call in value.items():
                if (isinstance(call, Call) and call.name == "create"
                        and len(call.args) == len(param_names)):
                    pets[str(key)] = {n: _plain(a) for n, a in zip(param_names, call.args)}
    return pets


def extract_skills(battleconfig_swf):
    """合并所有 SkillConfigSimple* 类的 MAP：{技能ID: {name, desc}}。"""
    skills = {}
    for abc, cname, cl in _classes(battleconfig_swf):
        if not cname.startswith("SkillConfigSimple"):
            continue
        table = evaluate_cinit(abc, cl["cinit"]).get("MAP")
        if not isinstance(table, dict):
            continue
        for sid, item in table.items():
            if isinstance(item, dict):
                skills[str(sid)] = {"name": _plain(item.get("name")), "desc": _plain(item.get("desc"))}
    if not skills:
        raise ExtractError("没有找到技能表（SkillConfigSimple*.MAP）")
    return skills
