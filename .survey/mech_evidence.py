"""抽出本次调研引用的客户端字节码证据，写到 .survey/证据-机制.md（只读缓存，不改项目）。

用法：
    PYTHONUTF8=1 python .survey/mech_evidence.py

输入：C:/Users/86198/Desktop/alx/aoqi-wiki/cache/play/（只读；同名资源取版本号最大的那份）
输出：.survey/证据-机制.md

依赖 .survey/mech.py（load / methods_of / disassemble_tolerant / _fmt）与 .survey/inventory.py。
每条证据都写清「SWF + 类.方法」。同名类出现多次时用出现序号定位（mech_nth.py 的单方法版）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mech import _fmt, disassemble_tolerant, load  # noqa: E402
from aoqi_client.avm import AvmError, evaluate_cinit  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "证据-机制.md")
BATTLE = "battle/battle"
INTERFACES = "library/interfaces"
BATTLECONFIG = "battleconfig/battleconfig"

_CACHE = {}


def abcs_of(key):
    if key not in _CACHE:
        _CACHE[key] = load(key)
    return _CACHE[key]


def find(abc, cls_name, nth=1):
    seen = 0
    for ins, cl in zip(abc.instances, abc.classes):
        if abc.name(ins["name"]) != cls_name:
            continue
        seen += 1
        if seen == nth:
            return ins, cl
    return None, None


def find_in_section(key, cls_name, nth=1, method_name=None):
    """跨 ABC 块按「类名第 nth 次出现」定位。

    interfaces 等 SWF 有多个 ABC 块，同名类可能分别出现在不同块里（每个块各自从第 1 次开始数），
    所以出现次数必须跨块累计。method_name 给定时只返回带该方法体的块。
    """
    path, abcs = abcs_of(key)
    seen = 0
    for abc in abcs:
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) != cls_name:
                continue
            seen += 1
            if seen != nth:
                continue
            if method_name is None:
                return abc, ins, cl, None
            if method_name in ("iinit", "cinit", "构造 iinit", "构造 cinit"):
                index = ins["iinit"] if method_name.endswith("iinit") else cl["cinit"]
                return abc, ins, cl, abc.bodies.get(index)
            for trait in list(ins["traits"]) + list(cl["traits"]):
                if "method" in trait and abc.name(trait["name"]) == method_name:
                    return abc, ins, cl, abc.bodies.get(trait["method"])
            return abc, ins, cl, None
    return None, None, None, None


def body_of(abc, cls_name, method_name, nth=1):
    ins, cl = find(abc, cls_name, nth)
    if ins is None:
        return None
    for trait in list(ins["traits"]) + list(cl["traits"]):
        if "method" in trait and abc.name(trait["name"]) == method_name:
            return abc.bodies.get(trait["method"])
    return None


def dump_method(out, key, cls_name, method_name, nth=1, max_ops=400):
    """反汇编某个类的某个方法（跨 ABC 块按出现次数定位）。"""
    path = os.path.basename(abcs_of(key)[0])
    abc, _ins, _cl, body = find_in_section(key, cls_name, nth, method_name)
    out.append("### `%s.%s`（`%s`）" % (cls_name, method_name, path))
    out.append("")
    if body is None:
        out.append("没有找到（第 %d 次出现的 `%s` 没有这个方法体）" % (nth, cls_name))
        out.append("")
        return False
    out.append("```")
    try:
        ops = disassemble_tolerant(body)
        for pos, op, args in ops[:max_ops]:
            out.append("%7d  %-18s %s" % (pos, op, _fmt(abc, op, args)))
        if len(ops) > max_ops:
            out.append("…（共 %d 条指令，已显示前 %d 条）" % (len(ops), max_ops))
    except AvmError as exc:
        out.append("反汇编中断：%s" % exc)
    out.append("```")
    out.append("")
    return True


def dump_traits(out, key, cls_name, nth=1):
    path = os.path.basename(abcs_of(key)[0])
    abc, ins, cl, _ = find_in_section(key, cls_name, nth)
    if ins is None:
        out.append("### `%s`：没有找到" % cls_name)
        out.append("")
        return
    out.append("### `%s` 的字段（`%s`）" % (cls_name, path))
    out.append("")
    out.append("```")
    for trait in ins["traits"]:
        if trait["kind"] in (0, 6):
            out.append("  %-32s %s" % (abc.name(trait["name"]),
                                       abc.name(trait.get("type", 0)) or "?"))
    for trait in cl["traits"]:
        if trait["kind"] in (0, 6):
            out.append("  [类] %-27s %s" % (abc.name(trait["name"]),
                                            abc.name(trait.get("type", 0)) or "?"))
    out.append("```")
    out.append("")


def dump_constants(out, key, names):
    path, abcs = abcs_of(key)
    out.append("### 类常量（`%s`）" % os.path.basename(path))
    out.append("")
    out.append("```")
    for abc in abcs:
        for ins, cl in zip(abc.instances, abc.classes):
            if abc.name(ins["name"]) not in names:
                continue
            try:
                value = evaluate_cinit(abc, cl["cinit"])
            except Exception as exc:
                out.append("  %-22s 求值失败：%s" % (abc.name(ins["name"]), exc))
                continue
            out.append("  %-22s %s" % (abc.name(ins["name"]), value))
    out.append("```")
    out.append("")


def dump_string_hits(out, key, needle, limit=40):
    """某个 SWF 的字符串池里含 needle 的常量。"""
    path, abcs = abcs_of(key)
    seen = []
    for abc in abcs:
        for text in abc.strings:
            if text and needle in text and text not in seen:
                seen.append(text)
    out.append("- `%s` 里含「%s」的字符串 %d 个：%s"
               % (os.path.basename(path), needle, len(seen),
                  " ｜ ".join(repr(t) for t in seen[:limit])))


def dump_propref(out, key, needle, limit=30):
    """哪些类的哪些方法引用了名字含 needle 的属性/方法名。"""
    from mech import _OPNAME
    path, abcs = abcs_of(key)
    hits = []
    for abc in abcs:
        want = {i for i in range(len(abc.multinames))
                if abc.name(i) and needle in abc.name(i)}
        if not want:
            continue
        for ins, cl in zip(abc.instances, abc.classes):
            cls_name = abc.name(ins["name"]) or "<匿名类>"
            items = [(abc.name(t["name"]), t.get("method"))
                     for t in list(ins["traits"]) + list(cl["traits"]) if "method" in t]
            items.append(("iinit", ins["iinit"]))
            items.append(("cinit", cl["cinit"]))
            for mname, index in items:
                body = abc.bodies.get(index)
                if body is None:
                    continue
                try:
                    ops = disassemble_tolerant(body)
                except AvmError:
                    continue
                found = sorted({abc.name(a[0]) for _p, op, a in ops
                                if op in _OPNAME and a and a[0] in want})
                if found:
                    hits.append((cls_name, mname or "<匿名>", found))
    out.append("- `%s` 里引用含「%s」的属性名的方法 %d 个：" % (os.path.basename(path), needle, len(hits)))
    for cls_name, mname, found in hits[:limit]:
        out.append("  - `%s.%s`：%s" % (cls_name, mname, "、".join(found[:6])))
    if len(hits) > limit:
        out.append("  - …（还有 %d 个）" % (len(hits) - limit))


SECTIONS = []


def section(title):
    def wrap(fn):
        SECTIONS.append((title, fn))
        return fn
    return wrap


@section("一、变化类型常量与工厂（t → 类）")
def sec_types(out):
    dump_constants(out, INTERFACES, {"SkillNumUnitType", "RoundResult", "RepresentRoundResult",
                                     "SkillNumUnit", "SkillNumUnitTiming"})
    dump_method(out, INTERFACES, "SkillNumUnitFactory", "getSkillNumUnitTiming")


@section("二、变化记录（rl[]）的字段映射")
def sec_units(out):
    for cls in ("SkillNumUnit", "SkillNumUnitTiming"):
        dump_traits(out, INTERFACES, cls)
    dump_method(out, INTERFACES, "SkillNumUnit", "parseServerResponceBase")
    dump_method(out, INTERFACES, "SkillNumUnitTiming", "parseServerResponceTiming")
    for cls, method in (("SkillNumUnitTransform", "parseServerResponceTransform"),
                        ("SkillNumUnitTransformAttr", "parseServerResponceTransformAttr"),
                        ("SkillNumUnitReplication", "parseServerResponceTransform"),
                        ("SkillNumUnitSummon", "parseServerResponceTransform"),
                        ("SkillNumUnitValueUpdate", "parseServerResponceValueUpdate"),
                        ("SkillNumUnitBuffChangedState", "parseServerResponceValueUpdate"),
                        ("SkillNumUnitNothing", "parseServerResponceNothing")):
        dump_traits(out, INTERFACES, cls)
        dump_method(out, INTERFACES, cls, method)


@section("三、初始单位（cts[]）的字段映射：FighterInfo")
def sec_fighterinfo(out):
    dump_traits(out, INTERFACES, "FighterInfo")
    dump_method(out, INTERFACES, "FighterInfo", "parseServerResponce")
    dump_method(out, INTERFACES, "FighterInfo", "needShowSelfReplication")
    dump_method(out, INTERFACES, "FighterInfo", "getShowRaceIdWithOrigin")


@section("四、行动记录（fr[].rl[]）与目标记录（cn/tn）的字段映射")
def sec_round(out):
    dump_traits(out, INTERFACES, "BattleUnit")
    dump_traits(out, INTERFACES, "RoundResult")
    dump_traits(out, INTERFACES, "SkillResult")
    dump_traits(out, INTERFACES, "SkillNumResult")
    dump_traits(out, INTERFACES, "RoundQueue")
    dump_traits(out, INTERFACES, "BattleFlow")
    dump_method(out, INTERFACES, "BattleUnit", "parseServerResponce", max_ops=120)
    dump_method(out, INTERFACES, "RoundResult", "parseServerResponce")
    dump_method(out, INTERFACES, "RoundResult", "parseNormalRoundResult")
    dump_method(out, INTERFACES, "SkillResult", "parseServerResponce", max_ops=120)
    dump_method(out, INTERFACES, "SkillNumResult", "parseServerResponce", max_ops=180)
    dump_method(out, INTERFACES, "RoundQueue", "parseServerResponseNext")


@section("五、玩家/队伍层与 exchangedTeamId（队伍号 XOR）")
def sec_player(out):
    dump_traits(out, INTERFACES, "PlayerInfo")
    dump_traits(out, INTERFACES, "ShiftResult")
    dump_method(out, INTERFACES, "BattleInfo", "parseServerResponce", nth=2)
    dump_method(out, INTERFACES, "TeamInfo", "parseServerResponce", nth=2)
    dump_method(out, INTERFACES, "PlayerInfo", "parseServerResponce", max_ops=180)


@section("六、battle.swf：变化记录怎么被消费")
def sec_battle(out):
    dump_method(out, BATTLE, "BattleNumUnitUtil", "handleUnit")
    dump_method(out, BATTLE, "BattleNumUnitUtil", "handleReplicationChanged")
    dump_method(out, BATTLE, "BattleNumUnitUtil", "handleSummon")
    dump_method(out, BATTLE, "BattleNumUnitUtil", "handleChangeAvatar")
    dump_method(out, BATTLE, "BattleNumUnitUtil", "handleTransformAttr")
    dump_method(out, BATTLE, "BattleNumUnitUtil", "handleSummonPet", max_ops=80)


@section("七、battle.swf：头像、位置与召唤出场")
def sec_avatar(out):
    dump_method(out, BATTLE, "BattleFighter", "setupAvatar", max_ops=120)
    dump_method(out, BATTLE, "BattleFighter", "getCloneContent")
    dump_method(out, BATTLE, "BattleAvatar", "newAvatarAction")
    dump_method(out, BATTLE, "SetupFighterCommand", "getFighterPos")
    dump_method(out, BATTLE, "BattleUtil", "handleOneBuff", max_ops=60)


@section("八、battleconfig：召唤定义与换装名单")
def sec_battleconfig(out):
    for method in ("getSummonDefine", "getSummonerRaceIdArray", "getSummonedPetDefineArray",
                   "changeAvatarIds", "getPowerFullBuffId", "isSummonEffect", "getCarryDefine",
                   "getAlmightyDefine"):
        dump_method(out, BATTLECONFIG, "BattleConfig", method, max_ops=40)
    dump_method(out, BATTLECONFIG, "SummonConfigXML", "getSummonDefine")
    dump_method(out, BATTLECONFIG, "SummonConfigXML", "parseConfig")
    dump_method(out, BATTLECONFIG, "BattleChangeAvatarConfigXML", "parseConfig", max_ops=60)


@section("九、按名字反查：这些机制在客户端有没有专门分支")
def sec_search(out):
    for key in (BATTLE, INTERFACES):
        for needle in ("transform", "Replication", "Summon", "clone", "Clone", "alien",
                       "groupRaceId", "oRaceId", "oFaceId", "faceId", "changeset", "orrt"):
            dump_propref(out, key, needle, limit=12)
        out.append("")
    for key in (BATTLE, INTERFACES):
        for needle in ("clone", "Clone", "alien", "Alien", "异灵", "分身"):
            dump_string_hits(out, key, needle)
        out.append("")
    for value in (6855, 6856, 7355, 7356, 6777, 7580, 7581, 6658, 7152, 7434, 7435, 7397, 7398, 7532):
        out.append("- 常量 %d 在 `battle/battle` 与 `library/interfaces` 里%s"
                   % (value, "有" if _has_int(value) else "没有"))
    out.append("")


def _has_int(value):
    for key in (BATTLE, INTERFACES):
        _path, abcs = abcs_of(key)
        for abc in abcs:
            if value in abc.ints or value in abc.uints:
                return True
    return False


@section("十、报告里另外引用到的几处")
def sec_extra(out):
    dump_method(out, INTERFACES, "ShiftResult", "parseServerRespnoce", max_ops=90)
    dump_method(out, INTERFACES, "BattleUnit", "parseServerResponce", max_ops=180)
    dump_method(out, BATTLE, "SetupFighterCommand", "setupTeam", max_ops=340)
    dump_method(out, BATTLE, "BattleAvatar", "构造 cinit", max_ops=120)
    dump_method(out, BATTLE, "DownloadFighterCommand", "addActionFile", max_ops=90)
    dump_method(out, BATTLE, "SummonCommand", "initializeMacroCommand", max_ops=40)
    dump_method(out, BATTLE, "PlaySummonEffectCommand", "onEffectFrame", max_ops=90)
    dump_method(out, BATTLE, "BattleRepresenter", "setupAvatar", max_ops=90)
    out.append("`BattleChangeAvatarConfigXML` 的 `<s id>` 名单（`battleconfig` 内嵌 XML，14 个）：")
    out.append("")
    out.append("```")
    out.append("1091, 1194, 70851, 737, 805, 820, 833, 835, 842, 868, 869, 900, 971, 992")
    out.append("```")
    out.append("")
    out.append("`BufferDescConfigXML` 里与召唤特效有关的两条（`battleconfig` 内嵌 XML）：")
    out.append("")
    out.append("```")
    out.append("32343  专用-神运路因加德-进场召唤")
    out.append("32344  专用-神运路因加德-召唤特效   beffect=其他技能特效")
    out.append("```")
    out.append("")


def main():
    lines = ["# 客户端字节码证据（自动生成）", "",
             "由 `.survey/mech_evidence.py` 生成；输入是 `cache/play`（只读，取同名最大版本号）。",
             "每条都写明 SWF 文件名 + 类.方法。`getlocal N` 的 N 是寄存器号，不是字段。", ""]
    for title, fn in SECTIONS:
        lines.append("## %s" % title)
        lines.append("")
        body = []
        try:
            fn(body)
        except Exception as exc:
            body.append("（这一节抽取失败：%s: %s）" % (type(exc).__name__, exc))
        lines.extend(body)
        lines.append("")
    with open(OUT, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    print("写出 %s（%d 字节，%d 节）" % (OUT, os.path.getsize(OUT), len(SECTIONS)))


if __name__ == "__main__":
    main()
